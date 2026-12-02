"""edge_engine — sintesi di un chunk con Microsoft Edge TTS (F1d, 2026-10-10; prima in tts_split).

`generate_chunk_mp3` (async): testo -> MP3 via edge-tts con retry/backoff
(`_edge_tts_call`), timeout per chiamata (`ABM_EDGE_TTS_TIMEOUT`), rilevamento
dell'output troncato dalla sola dimensione del file e silenzio esplicito quando
tutti i tentativi falliscono. I tentativi si alternano fra i due endpoint
websocket (`_edge_endpoints`, `ABM_EDGE_TTS_ENDPOINT` sceglie il primo).
NoAudioReceived ha piu' tentativi degli altri
errori; poi una voce Multilingual ripiega su una standard della stessa lingua,
una standard su una voce della stessa locale, prima del silenzio
(`_fallback_voice`). Ogni tentativo e ogni esito finale vanno a
`edge_health`, che allerta l'admin se il tasso di errore supera la soglia.
Le voci Multilingual passano frase per frase
(`tts_split._split_sentences_for_tts`) e i pezzi vengono concatenati.
`synthesize_preview` (sincrona) e' la stessa sintesi per l'anteprima voce, con
un tempo totale e un timeout per tentativo piu' corti e l'MP3 scritto solo se
ha audio.

Dipende da `tts_split` (solo splitting, chiamato qualificato cosi' i test che
lo sostituiscono continuano a vederlo), `text_reflow` (`_sanitize_tts_text`),
`audio_utils` (silenzio e concat MP3), `retry_util`, `slot_gate` (tetto delle
chiamate in volo, `ABM_EDGE_MAX_INFLIGHT`), `edge_tts`.
"""
import asyncio
import contextvars
import os
import re
import tempfile
import threading
import time
import unicodedata

import edge_tts
import edge_tts.communicate as _edge_communicate
import edge_tts.constants as _edge_constants
from edge_tts.constants import TRUSTED_CLIENT_TOKEN
from edge_tts.exceptions import ConnectionClosedBeforeAudio, NoAudioReceived

import edge_health
import retry_util as _retry
from slot_gate import SlotGate
import tts_split
from audio_utils import _concatenate_mp3, _generate_silence_mp3
from env_utils import env_float, env_int, env_str
from fileio import atomic_produce
from text_reflow import _sanitize_tts_text, uzbek_cyrillic_to_latin
from voice_utils import rate_speed_factor as _rate_speed_factor_vu

# Endpoint websocket di edge-tts. Dal 10/10/2026 speech.platform.bing.com
# (legacy) rispondeva 403 a ~1 richiesta su 4 (issue upstream
# rany2/edge-tts#490), risolto da edge-tts 7.3.0 (token Sec-MS-GEC v2).
# api.msedgeservices.com limita i burst con 429. 22/10/2026: sul legacy alcune
# voci arrivano a velocita' di parlato (timeout a 120 s sui chunk da 2000
# caratteri) o senza audio (en-US-EmmaNeural), mentre msedgeservices le serve in
# pochi secondi. Ogni tentativo ripetuto va quindi sull'altro endpoint: un 429
# di msedgeservices si ritenta sul legacy, un legacy lento su msedgeservices.
# `ABM_EDGE_TTS_ENDPOINT` sceglie il primo (vuoto -> msedgeservices, `legacy`);
# un URL `wss://` completo resta l'unico, senza alternanza.
_EDGE_WSS_MSEDGE = ("wss://api.msedgeservices.com/tts/cognitiveservices/websocket/v1"
                    "?Ocp-Apim-Subscription-Key=" + TRUSTED_CLIENT_TOKEN)
_EDGE_WSS_LEGACY = _edge_constants.WSS_URL


def _edge_endpoints(setting):
    """Endpoint (nome, URL) nell'ordine dei tentativi per `ABM_EDGE_TTS_ENDPOINT`."""
    s = (setting or "").strip()
    if s.lower().startswith("wss://"):
        return [("custom", s)]
    msedge, legacy = ("msedge", _EDGE_WSS_MSEDGE), ("legacy", _EDGE_WSS_LEGACY)
    return [legacy, msedge] if s.lower() == "legacy" else [msedge, legacy]


def _edge_wss_url(setting):
    """URL websocket del primo tentativo (vuoto -> msedgeservices)."""
    return _edge_endpoints(setting)[0][1]


# URL del tentativo in corso: ogni connessione vede quello del proprio
# tentativo anche con piu' job in parallelo nello stesso processo.
_edge_wss_ctx = contextvars.ContextVar("edge_wss_url", default=None)


class _EdgeWssUrl:
    """Sostituto di `edge_tts.communicate.WSS_URL`, che la libreria formatta in
    una f-string a ogni connessione: rende l'URL del tentativo in corso o, fuori
    da un tentativo, quello di `ABM_EDGE_TTS_ENDPOINT` letto in quel momento."""

    def __str__(self):
        return _edge_wss_ctx.get() or _edge_wss_url(env_str("ABM_EDGE_TTS_ENDPOINT"))

    def __format__(self, spec):
        return format(str(self), spec)


_edge_communicate.WSS_URL = _EdgeWssUrl()

# Timeout (secondi) per una singola chiamata edge-tts. edge-tts non applica
# receive_timeout alla websocket (ws_connect senza timeout in aiohttp): su
# connessione half-open save() resterebbe sospeso per sempre, bloccando il
# thread del job senza errori (incidente 2026-06-11). Il timeout trasforma
# l'hang in TimeoutError, gestito dal retry/fallback di _edge_tts_call.
EDGE_TTS_CHUNK_TIMEOUT = env_int("ABM_EDGE_TTS_TIMEOUT", 120)

# Timeout del singolo tentativo quando chi chiama ha un tempo suo piu' corto
# dei 120 s del job (l'anteprima: vedi `synthesize_preview`). None = quello del job.
_edge_attempt_timeout_ctx = contextvars.ContextVar("edge_attempt_timeout", default=None)

# Tetto alle chiamate edge-tts in volo su tutto il processo. edge-tts e' un
# servizio non ufficiale e tutte le richieste partono da un IP: il tetto tiene
# il carico verso Microsoft prevedibile anche se crescono gli utenti, al costo
# di job gratuiti piu' lenti quando e' pieno. Ogni job chiama in sequenza,
# quindi le chiamate in volo sono i job edge attivi: 1-17/10/2026 mediana 27,
# p99 49, massimo 64 (stima per eccesso). 0 = nessun tetto. Riletto a ogni
# chiamata. Ogni _EDGE_INFLIGHT_REPORT_SEC il log riporta picco e attese.
def edge_max_inflight():
    return env_int("ABM_EDGE_MAX_INFLIGHT", 64, floor=0)


_edge_gate = SlotGate(edge_max_inflight)
_EDGE_INFLIGHT_REPORT_SEC = 600
_EDGE_GATE_POLL_SEC = 0.05
_edge_report_lock = threading.Lock()
_edge_report_at = [time.monotonic()]


async def _edge_slot_acquire():
    """Prende un permesso del tetto senza bloccare il loop del job."""
    while not _edge_gate.acquire(timeout=0):
        await asyncio.sleep(_EDGE_GATE_POLL_SEC)


def _edge_slot_release():
    _edge_gate.release()
    now = time.monotonic()
    with _edge_report_lock:
        if now - _edge_report_at[0] < _EDGE_INFLIGHT_REPORT_SEC:
            return
        _edge_report_at[0] = now
    peak, waits, wait_sec = _edge_gate.take_stats()
    cap = edge_max_inflight()
    print(f"[edge] in volo: picco {peak}/{cap or 'nessun tetto'} negli ultimi "
          f"{_EDGE_INFLIGHT_REPORT_SEC // 60} min, {waits} attese "
          f"({wait_sec:.0f} s in tutto)")

# --- Sanity-check output edge-tts (anti-troncamento silenzioso) --------------
# edge-tts/Azure a volte chiude lo stream WebSocket a meta' e communicate.save()
# ritorna SENZA sollevare eccezione lasciando un MP3 valido ma incompleto: la
# coda del testo sparisce senza alcun errore loggato (stessa famiglia dell'hang
# websocket, incidente 2026-06). Nessun controllo lo intercettava -> testo
# saltato a meta' capitolo, failed_chunks=0, job COMPLETE (incidente
# fuGEZzhdnswI1_P7m6xMVw, "L'Eternel Adolescent", cap. 10 troncato).
#
# Rilevazione a COSTO ZERO dalla dimensione del file: l'output edge-tts e' CBR
# 48 kbps mono (audio-24khz-48kbitrate-mono-mp3), quindi durata_sec = bytes/6000
# (verificato empiricamente: bytes/s = 6000.0 esatto su piu' campioni). Se la
# durata stimata e' sotto il minimo fisico per quel numero di caratteri, il file
# e' troncato -> il caller lo tratta come fallimento e ritenta con connessione
# nuova. Niente ffprobe: il path Multilingual fa molte micro-chiamate per frase.
_EDGE_MP3_BYTES_PER_SEC = 6000            # 48 kbps CBR / 8 bit
# Tetto ultra-conservativo di velocita' di lettura (char/s a rate 0%). Il parlato
# reale edge-tts sta ~20-22 char/s (misurato); 40 lascia ~2x di margine -> un MP3
# "piu' corto di cosi'" NON puo' contenere tutto il testo (zero falsi positivi
# per tutte le lingue alfabetiche; CJK legge ancor meno char/s -> sempre sotto).
_EDGE_MAX_CHARS_PER_SEC = 40
# Sotto questa soglia di caratteri la durata e' dominata da pause/overhead
# (attacco/coda, respiro): niente check, la varianza darebbe falsi positivi.
_EDGE_SANITY_MIN_CHARS = 40
# Un carattere ripetuto ("Nooooo...", "!!!!", "......") la voce lo legge come uno
# solo, al piu' allungato: nel minimo atteso conta una volta. 22/10/2026: un chunk
# di 219 caratteri "Nooo..." dava ~2,2 s, scartato come troncato a ogni tentativo
# e consegnato come silenzio.
_EDGE_REPEAT_RUN = re.compile(r"(.)\1{2,}", re.I | re.S)
# Lingue delle voci edge che non leggono in alfabeto latino: per queste il
# minimo atteso resta su tutto il testo (comportamento di sempre). Le altre
# voci saltano in silenzio le lettere di un'altra scrittura, e contarle nel
# minimo scartava come troncato un audio completo. 23/11/2026, job
# qXWq4GrabV2rqXgjrSozBQ: slide in amarico (ge'ez) + inglese lette da
# en-US-GuyNeural, 1702 caratteri -> 40,4 s di inglese, sotto il minimo di
# 42,5 s: silenzio consegnato a ogni tentativo e in due job, con l'email che
# parlava di un problema temporaneo del servizio.
_EDGE_NON_LATIN_LANGS = frozenset({
    "am", "ar", "as", "be", "bg", "bn", "el", "fa", "gu", "he", "hi", "hy", "iu",
    "ja", "ka", "kk", "km", "kn", "ko", "ky", "lo", "mk", "ml", "mn", "mr", "my",
    "ne", "or", "pa", "ps", "ru", "sd", "si", "sr", "ta", "te", "tg", "th", "ti",
    "uk", "ur", "wuu", "yue", "zh",
})
_EDGE_WS_RUN = re.compile(r"\s+")


def _edge_readable_char(c):
    """True se una voce in alfabeto latino pronuncia (o tace legittimamente
    come pausa) il carattere: lettere e segni latini, e ogni non-lettera."""
    cat = unicodedata.category(c)
    if cat[0] not in "LM":
        return True
    name = unicodedata.name(c, "")
    return name.startswith(("LATIN", "COMBINING"))


def _edge_spoken_text(text, voice):
    """Il testo che la voce leggera' davvero, per il minimo anti-troncamento.

    Voci latine (non Multilingual): tolte le lettere delle altre scritture,
    che la voce salta senza audio, e compattati gli spazi rimasti fra le
    parole tolte. Voci in altre scritture, Multilingual o voce ignota: il
    testo intero, come prima."""
    v = voice or ""
    lang = v.split("-", 1)[0].lower()
    if not lang or lang in _EDGE_NON_LATIN_LANGS or "multilingual" in v.lower():
        return text
    return _EDGE_WS_RUN.sub(" ", "".join(c for c in text if _edge_readable_char(c)))


def _rate_speed_factor(rate):
    """Fattore di velocita' dal parametro rate edge-tts ("+10%" -> 1.10).

    A rate alto l'MP3 e' legittimamente piu' corto: scala la soglia
    anti-troncamento in proporzione per non generare falsi positivi. Clamp a
    0.25 per evitare divisioni instabili su rate estremi.
    """
    return _rate_speed_factor_vu(rate, floor=0.25)


def _edge_output_looks_truncated(output_path, text, rate="+0%", voice=None):
    """True se l'MP3 edge-tts e' troppo corto per contenere `text` completo.

    Confronta la durata stimata dal file (CBR 48 kbps -> bytes/6000) con il
    minimo fisico per quel numero di caratteri alla massima velocita' plausibile
    (scalata per il rate). Conservativo: rifiuta solo file palesemente
    incompleti. File assente/illeggibile => considerato troncato. Le ripetizioni
    di un carattere contano una volta sola; con `voice` latina, le lettere di
    altre scritture non contano (vedi `_edge_spoken_text`).
    """
    spoken = _edge_spoken_text((text or "").strip(), voice).strip()
    n = len(_EDGE_REPEAT_RUN.sub(r"\1", spoken))
    if n < _EDGE_SANITY_MIN_CHARS:
        return False
    try:
        size = os.path.getsize(output_path)
    except OSError:
        return True
    est_sec = size / _EDGE_MP3_BYTES_PER_SEC
    min_sec = n / (_EDGE_MAX_CHARS_PER_SEC * _rate_speed_factor(rate))
    return est_sec < min_sec


class _EdgeTruncated(Exception):
    """L'MP3 di edge-tts e' arrivato troncato: si ritenta come un errore."""


# msedgeservices limita i burst con 429 (issue #490): ritentando sullo stesso
# endpoint la pausa standard da 1-2 s non basta a farlo rientrare.
_EDGE_429_WAIT = 3.0

# 16/10/2026: NoAudioReceived intermittente lato Microsoft su intere lingue
# (cs-CZ 1-5 risposte su 10, ru-RU a tratti, en-US ~10%), con voci standard:
# tre tentativi a 1-2 s di distanza lasciavano in silenzio centinaia di chunk
# all'ora. Su NoAudioReceived i tentativi salgono a _EDGE_NOAUDIO_ATTEMPTS,
# con attesa esponenziale fino a _EDGE_NOAUDIO_WAIT_CAP secondi.
_EDGE_NOAUDIO_ATTEMPTS = 6
_EDGE_NOAUDIO_WAIT_CAP = 8.0


def _edge_is_429(exc):
    return getattr(exc, "status", None) == 429


# edge-tts 7.4.1 (29/11/2026) distingue una connessione chiusa da Microsoft
# prima dell'audio (`ConnectionClosedBeforeAudio`, sottoclasse di
# NoAudioReceived) dalla richiesta finita senza audio (`NoAudioReceived` vero:
# la voce non legge quel testo o non e' servita). Prima entrambe arrivavano
# come NoAudioReceived: 26/10-02/12/2026 11-19 mila al giorno sul legacy, e
# 500 chunk muti al giorno dal 30/11. Prova del 02/12 dal PC locale: sul
# legacy ru-RU-DmitryNeural chiude (1006) 8 richieste su 8, msedge la serve.
# La chiusura dipende da voce ed endpoint: ritentare sullo stesso endpoint
# (i `max_retries` della libreria) costa connessioni e secondi senza
# recuperare, quindi la libreria non ritenta e ogni tentativo nostro passa
# all'altro endpoint. Il controllo delle voci fuori elenco spegne una voce
# solo sul NoAudioReceived vero.
_EDGE_LIB_RETRIES = 0


def _edge_voice_gave_no_audio(exc):
    return isinstance(exc, NoAudioReceived) and not isinstance(exc, ConnectionClosedBeforeAudio)


def _edge_error_text(exc):
    """Errore per il log dei tentativi: per le eccezioni di edge-tts tipo e
    close code (il messaggio intero porta un URL e due righe di consigli)."""
    if hasattr(exc, "received"):
        code = getattr(exc, "close_code", None)
        return type(exc).__name__ + (f" (close {code})" if code is not None else "")
    return str(exc) or type(exc).__name__


def _edge_retry_wait(attempt, exc):
    # Con due endpoint il tentativo dopo un 429 va sull'altro: niente pausa lunga.
    if (_edge_is_429(exc)
            and len(_edge_endpoints(env_str("ABM_EDGE_TTS_ENDPOINT"))) == 1):
        return _EDGE_429_WAIT * (attempt + 1)
    if isinstance(exc, NoAudioReceived):
        return _retry.backoff(attempt, base=1.0, cap=_EDGE_NOAUDIO_WAIT_CAP)
    return _retry.backoff(attempt, base=1.0)


# 22/10/2026: dalle 11:44 msedgeservices ha rifiutato con 429 quasi ogni
# connessione per oltre un quarto d'ora, con 2 connessioni aperte su 40: non
# dipende dalla concorrenza ne' dal nostro IP (alle 15:41 un IP senza traffico,
# una richiesta ogni 20 s, riceveva 429 come il server). L'alternanza riportava il terzo
# tentativo su un endpoint che rifiutava, e un errore isolato del legacy
# diventava un chunk muto (66 in un'ora). Dopo un 429 l'endpoint resta in pausa
# per `_edge_429_pause_sec()` su tutto il processo: i tentativi vanno sull'altro
# e, finche' ce n'e' uno libero, il 429 (rifiuto all'apertura, nessun audio) non
# consuma un tentativo. Finita la pausa, il primo chunk che ci arriva lo riprova.
# 26/10-09/11/2026: di giorno msedge rifiuta con 429 una richiesta su quattro
# circa (da un PC senza traffico 7 su 24), 20-55 volte l'ora. Con 60 s di pausa
# restava fermo quasi tutta l'ora e i ritentativi tornavano sul legacy, che a
# tratti non da' audio: 100-640 chunk muti al giorno, quasi zero di notte, quando
# i 429 mancano e il ritentativo su msedge li recupera. La pausa breve tiene
# msedge disponibile per i ritentativi; il 429 resta gratuito.
def _edge_429_pause_sec():
    """Secondi di pausa di un endpoint dopo un 429 (`ABM_EDGE_429_PAUSE_SEC`)."""
    return env_float("ABM_EDGE_429_PAUSE_SEC", 10.0, floor=0.0)


_edge_paused_until = {}
_edge_pause_lock = threading.Lock()


def _edge_paused(name):
    return _edge_paused_until.get(name, 0.0) > time.monotonic()


def _edge_pause(name):
    """Mette in pausa l'endpoint `name` dopo un 429; lo annuncia se non lo era."""
    now = time.monotonic()
    pause = _edge_429_pause_sec()
    with _edge_pause_lock:
        was_paused = _edge_paused_until.get(name, 0.0) > now
        _edge_paused_until[name] = now + pause
    if not was_paused:
        print(f"[edge] {name} in pausa per {pause:.0f} s dopo un 429: "
              f"i tentativi vanno sull'altro endpoint")


def _edge_pick_endpoint(endpoints, attempt):
    """Endpoint del tentativo: a rotazione, saltando quelli in pausa per un 429."""
    first = endpoints[attempt % len(endpoints)]
    if not _edge_paused(first[0]):
        return first
    return next((ep for ep in endpoints if not _edge_paused(ep[0])), first)


# --- Ripiego per le voci Multilingual che Microsoft non serve ----------------
# 16/10/2026: pt-BR-ThalitaMultilingualNeural (3/3) e
# de-DE-SeraphinaMultilingualNeural (2/3) rispondono NoAudioReceived anche a
# richieste isolate, mentre le altre 26 voci provate da prod passano: il 2% dei
# chunk finiva in silenzio. Esauriti i tentativi con NoAudioReceived su una voce
# Multilingual, il testo si ritenta con una voce standard della stessa lingua
# e dello stesso genere. La voce resta "rotta" per _EDGE_BROKEN_VOICE_SEC: le
# frasi successive del libro vanno subito al ripiego, senza tre tentativi persi
# ciascuna e senza alternare le due voci frase per frase.
# Stesso giorno, verso opposto: le voci standard cs-CZ e ru-RU senza audio per
# gran parte delle richieste, mentre le Multilingual leggevano lo stesso testo
# ceco 6/6. Una voce standard rotta ripiega prima sulla stessa locale.
# 15-17/10/2026, 263.618 chunk edge: il 98% dei silenzi in 9 voci (en-US-Emma
# 18,6%, sk-SK-Lukas 34,7%, ru-RU-Dmitry 5,8%, cs-CZ-Vlasta 18%), mentre le
# sorelle della stessa locale erano a 0 (Viktoria 0/1008, Svetlana 0/4663):
# niente legame con lunghezza dei chunk o ritmo delle richieste.
_EDGE_BROKEN_VOICE_SEC = 900
# Catalogo voci fallito: non si riscarica prima di questi secondi.
_EDGE_CATALOG_RETRY_SEC = 300

_fallback_lock = threading.Lock()
_broken_voices = {}             # voce Multilingual -> epoch fino a cui e' rotta
_voice_catalog = None           # lista di dict di edge_tts.list_voices()
_catalog_failed_at = 0.0


async def _edge_voice_catalog():
    """Catalogo voci edge-tts, scaricato una volta per processo ([] se non
    raggiungibile), con le voci fuori elenco ancora vive (`with_unlisted`)."""
    global _voice_catalog, _catalog_failed_at
    # `with_unlisted` prende _fallback_lock (non rientrante): mai sotto il lock.
    with _fallback_lock:
        cached = _voice_catalog
        failed_recently = time.time() - _catalog_failed_at < _EDGE_CATALOG_RETRY_SEC
    if cached is not None:
        return with_unlisted(cached)
    if failed_recently:
        return []
    try:
        voices = await asyncio.wait_for(edge_tts.list_voices(), timeout=EDGE_TTS_CHUNK_TIMEOUT)
    except Exception as e:  # noqa: BLE001 - senza catalogo niente ripiego: resta il silenzio
        print(f"[tts] catalogo voci edge-tts non disponibile: {e}")
        with _fallback_lock:
            _catalog_failed_at = time.time()
        return []
    with _fallback_lock:
        _voice_catalog = list(voices or [])
        cached = _voice_catalog
    return with_unlisted(cached)


# --- Voci tolte dall'elenco di Microsoft ma ancora servite -------------------
# 02/12/2026: `list_voices()` non elenca piu' le voci storiche di fr-FR e de-DE
# (al loro posto Yves/Yvette e Christoph/Tanja), ma tutte e undici
# sintetizzano ancora. Feedback di un utente francese: «remettre les voix de
# Rémi et Vivienne». Le si rimette in catalogo finche' rispondono: un
# controllo ogni `ABM_EDGE_UNLISTED_PROBE_HOURS` ore (48) le prova con una
# frase e toglie quelle che non danno audio; una voce tornata a rispondere
# rientra. Solo NoAudioReceived a ogni tentativo conta come voce spenta: un
# 403/429/timeout e' della rete e lascia lo stato com'era. I libri gia' in
# corso su una voce spenta passano al ripiego (`_fallback_voice`).
# `ABM_EDGE_UNLISTED_VOICES=0` le toglie tutte senza toccare il codice.
_UNLISTED_VOICES = (
    # (locale, nome, genere, multilingual)
    ("fr-FR", "Denise", "Female", False),
    ("fr-FR", "Eloise", "Female", False),
    ("fr-FR", "Henri", "Male", False),
    ("fr-FR", "Remy", "Male", True),
    ("fr-FR", "Vivienne", "Female", True),
    ("de-DE", "Amala", "Female", False),
    ("de-DE", "Conrad", "Male", False),
    ("de-DE", "Katja", "Female", False),
    ("de-DE", "Killian", "Male", False),
    ("de-DE", "Florian", "Male", True),
    ("de-DE", "Seraphina", "Female", True),
)
_UNLISTED_LOCALE_NAMES = {"fr-FR": "French (France)", "de-DE": "German (Germany)"}
_UNLISTED_PROBE_TEXT = {"fr": "Bonjour, ceci est un essai de voix.",
                        "de": "Guten Tag, dies ist ein Stimmtest."}
_UNLISTED_PROBE_ATTEMPTS = 3
_unlisted_dead = set()          # ShortName delle voci fuori elenco spente


def _unlisted_record(locale, name, gender, multilingual):
    """Record nella forma di `edge_tts.list_voices()`."""
    stem = name + ("Multilingual" if multilingual else "")
    return {
        "Name": f"Microsoft Server Speech Text to Speech Voice ({locale}, {stem}Neural)",
        "ShortName": f"{locale}-{stem}Neural",
        "Gender": gender,
        "Locale": locale,
        "LocaleName": _UNLISTED_LOCALE_NAMES.get(locale, locale),
        "FriendlyName": (f"Microsoft {stem} Online (Natural) - "
                         f"{_UNLISTED_LOCALE_NAMES.get(locale, locale)}"),
        "Status": "GA",
    }


def _unlisted_enabled():
    return env_str("ABM_EDGE_UNLISTED_VOICES", "1") != "0"


def unlisted_probe_sec():
    """Intervallo fra due controlli delle voci fuori elenco; 0 = nessun controllo."""
    return max(0, env_int("ABM_EDGE_UNLISTED_PROBE_HOURS", 48)) * 3600


def with_unlisted(voices):
    """`voices` (lista di `list_voices()`) piu' le voci fuori elenco ancora
    vive che non ci sono gia'. Una copia: la lista ricevuta non si tocca."""
    out = list(voices or [])
    if not _unlisted_enabled():
        return out
    have = {v.get("ShortName") for v in out}
    with _fallback_lock:
        dead = set(_unlisted_dead)
    for rec in _UNLISTED_VOICES:
        v = _unlisted_record(*rec)
        if v["ShortName"] not in have and v["ShortName"] not in dead:
            out.append(v)
    return out


async def _probe_voice(voice, text):
    """True se la voce da' audio, False se Microsoft non la serve
    (NoAudioReceived a ogni tentativo), None se la rete non ha risposto."""
    no_audio = 0
    rete = None
    for _ in range(_UNLISTED_PROBE_ATTEMPTS):
        try:
            got = 0
            stream = edge_tts.Communicate(text, voice).stream()
            async for chunk in stream:
                if chunk.get("type") == "audio":
                    got += len(chunk.get("data") or b"")
            if got:
                return True
            no_audio += 1
        except Exception as e:  # noqa: BLE001 - rete: non dice nulla sulla voce
            if _edge_voice_gave_no_audio(e):
                no_audio += 1
            else:
                rete = e
    if no_audio == _UNLISTED_PROBE_ATTEMPTS:
        return False
    if rete is not None:
        print(f"[tts] controllo {voice}: rete non disponibile ({rete})", flush=True)
    return None


async def probe_unlisted():
    """Prova le voci fuori elenco e aggiorna quelle spente. Ritorna
    (spente, tornate): le voci cambiate di stato in questo giro."""
    spente, tornate = [], []
    for rec in _UNLISTED_VOICES:
        voice = _unlisted_record(*rec)["ShortName"]
        try:
            alive = await asyncio.wait_for(
                _probe_voice(voice, _UNLISTED_PROBE_TEXT[rec[0][:2]]),
                timeout=EDGE_TTS_CHUNK_TIMEOUT * _UNLISTED_PROBE_ATTEMPTS)
        except asyncio.TimeoutError:
            alive = None
        with _fallback_lock:
            if alive is False and voice not in _unlisted_dead:
                _unlisted_dead.add(voice)
                spente.append(voice)
            elif alive is True and voice in _unlisted_dead:
                _unlisted_dead.discard(voice)
                tornate.append(voice)
    return spente, tornate


def start_unlisted_probe(on_change, first_delay_sec=300):
    """Thread daemon che lancia `probe_unlisted` dopo `first_delay_sec` e poi
    ogni `unlisted_probe_sec()`; `on_change()` quando una voce cambia stato
    (la app ci invalida la cache di /api/voices)."""
    if not _unlisted_enabled() or unlisted_probe_sec() <= 0:
        return

    # Event.wait e non time.sleep: un test che spegne time.sleep non deve
    # trasformare il thread in un giro a vuoto sulla rete.
    _attesa = threading.Event()

    def _run():
        _attesa.wait(first_delay_sec)
        while True:
            try:
                spente, tornate = asyncio.run(probe_unlisted())
                if spente or tornate:
                    print(f"[tts] voci fuori elenco: spente {spente or '-'}, "
                          f"tornate {tornate or '-'}", flush=True)
                    on_change()
                else:
                    print(f"[tts] voci fuori elenco: nessun cambio "
                          f"({len(_UNLISTED_VOICES) - len(_unlisted_dead)} vive)", flush=True)
            except Exception as e:  # noqa: BLE001 - il controllo dopo ci riprova
                print(f"[tts] controllo voci fuori elenco non riuscito: {e}", flush=True)
            _attesa.wait(max(unlisted_probe_sec(), 3600))

    threading.Thread(target=_run, daemon=True, name="edge-unlisted-probe").start()


def _pick_standard_voice(voice, catalog):
    """Voce standard (non Multilingual) per sostituire `voice`, o None.

    Ordine: stesso nome senza "Multilingual" (en-US-AvaMultilingualNeural ->
    en-US-AvaNeural), poi stessa locale e stesso genere, poi stessa locale."""
    by_name = {v.get("ShortName"): v for v in catalog}
    same = by_name.get(voice.replace("MultilingualNeural", "Neural"))
    if same is not None and not tts_split._is_multilingual_voice(same["ShortName"]):
        return same["ShortName"]
    orig = by_name.get(voice) or {}
    locale = orig.get("Locale") or "-".join(voice.split("-")[:2])
    cands = sorted((v for v in catalog
                    if v.get("Locale") == locale
                    and not tts_split._is_multilingual_voice(v.get("ShortName"))),
                   key=lambda v: v.get("ShortName") or "")
    gender = orig.get("Gender")
    for v in cands:
        if v.get("Gender") == gender:
            return v["ShortName"]
    return cands[0]["ShortName"] if cands else None


def _pick_standard_replacement(voice, catalog):
    """Voce non segnata rotta per sostituire la standard `voice`, o None.

    Ordine: stessa locale (Multilingual o standard), poi Multilingual della
    stessa lingua, poi Multilingual en-US, poi qualunque Multilingual. Dentro
    la stessa locale prima lo stesso genere, e a parita' la Multilingual. Una
    standard sana della stessa locale batte una Multilingual di un'altra: la
    Multilingual deve indovinare la lingua, la madrelingua no (sk, cs, ru, el
    non hanno Multilingual)."""
    by_name = {v.get("ShortName"): v for v in catalog}
    orig = by_name.get(voice) or {}
    locale = orig.get("Locale") or "-".join(voice.split("-")[:2])
    lang = locale.split("-")[0]
    gender = orig.get("Gender")

    def _rank(v):
        loc = v.get("Locale") or ""
        group = (0 if loc == locale else 1 if loc.split("-")[0] == lang
                 else 2 if loc == "en-US" else 3)
        return (group, v.get("Gender") != gender,
                not tts_split._is_multilingual_voice(v.get("ShortName")),
                v.get("ShortName") or "")

    cands = [v for v in catalog
             if v.get("ShortName") != voice
             and not _voice_is_broken(v.get("ShortName"))
             and (tts_split._is_multilingual_voice(v.get("ShortName"))
                  or v.get("Locale") == locale)]
    return min(cands, key=_rank)["ShortName"] if cands else None


def _voice_is_broken(voice, now=None):
    now = time.time() if now is None else now
    with _fallback_lock:
        return _broken_voices.get(voice, 0.0) > now


def _mark_voice_broken(voice, now=None):
    now = time.time() if now is None else now
    with _fallback_lock:
        _broken_voices[voice] = now + _EDGE_BROKEN_VOICE_SEC
        for v in [v for v, until in _broken_voices.items() if until <= now]:
            del _broken_voices[v]


async def _fallback_voice(voice, last_error):
    """Voce con cui ritentare dopo un fallimento, o None.

    Multilingual -> standard della stessa lingua, standard -> stessa locale
    (`_pick_standard_replacement`). Solo se la voce e' gia' segnata rotta o
    i tentativi sono finiti con NoAudioReceived (un 403/429/timeout non
    dipende dalla voce: cambiarla non servirebbe)."""
    # Anche ConnectionClosedBeforeAudio (sottoclasse): il legacy la da' a ogni
    # richiesta per alcune voci (ru-RU-DmitryNeural 8 su 8 il 02/12/2026) e
    # il ripiego e' quello che salva il chunk quando msedge e' in 429.
    if not (isinstance(last_error, NoAudioReceived) or _voice_is_broken(voice)):
        return None
    catalog = await _edge_voice_catalog()
    if tts_split._is_multilingual_voice(voice):
        return _pick_standard_voice(voice, catalog)
    return _pick_standard_replacement(voice, catalog)


# --- Interruzione anticipata di un job che non produce audio -----------------
# 02/11/2026: un libro uzbeko in cirillico e' andato in silenzio a ogni chunk.
# Ogni chunk consumava 12 tentativi (voce e ripiego) e due giri di ripasso:
# circa 75 minuti per job prima del rimborso, rilanciato tre volte
# dall'utente, con l'allerta admin fatta scattare da quel solo libro. Se i
# primi `ABM_EDGE_EARLY_ABORT_CHUNKS` chunk del job sono tutti falliti mentre
# edge-tts serve gli altri (`edge_health.service_ok`), il problema e' del
# libro o della voce e il job si chiude subito. Con un guasto del servizio
# (fallisce tutto) si va avanti: il ripasso a fine job puo' ancora
# recuperare i chunk.
def early_abort_chunks():
    """Chunk iniziali tutti falliti oltre i quali il job si interrompe (0 = mai)."""
    return env_int("ABM_EDGE_EARLY_ABORT_CHUNKS", 8, floor=0)


def should_abort_job(failed, processed):
    """True se i `processed` chunk processati sono tutti falliti, sono almeno
    `early_abort_chunks()` e edge-tts funziona per gli altri job."""
    n = early_abort_chunks()
    return bool(n) and processed >= n and failed >= processed and edge_health.service_ok()


def _has_speakable(text):
    """Almeno una lettera o cifra: "." o "· · ·" non producono audio e
    fallirebbero a ogni tentativo (e segnerebbero rotta una voce sana)."""
    return any(ch.isalnum() for ch in text)


async def _edge_tts_call(text, voice, rate, output_path, max_retries=3):
    """Chiamata edge-tts per un testo, con ripiego di voce e silenzio finale.

    Prova `voice` con retry (`_edge_tts_attempts`); se Microsoft non la serve
    (NoAudioReceived a ogni tentativo) ritenta con la voce di ripiego
    (`_fallback_voice`: Multilingual <-> standard). Una voce gia' segnata
    rotta va subito al ripiego. Se fallisce anche quello, silenzio esplicito e
    False. Ogni chiamata conta una volta in `edge_health.record_call`.
    """
    if not _has_speakable(text):
        _generate_silence_mp3(output_path, duration_sec=1)
        return True
    last_error = None
    skip_original = _voice_is_broken(voice)
    if not skip_original:
        ok, last_error = await _edge_tts_attempts(text, voice, rate, output_path, max_retries)
        if ok:
            edge_health.record_call(True)
            return True
    fallback = await _fallback_voice(voice, last_error)
    if fallback and not _voice_is_broken(voice):
        print(f"[tts] voce {voice} senza audio: ripiego su {fallback} "
              f"per {_EDGE_BROKEN_VOICE_SEC} s")
        _mark_voice_broken(voice)
    # voce segnata rotta ma catalogo irraggiungibile: si riprova la voce originale
    target = fallback or (voice if skip_original else None)
    if target:
        ok, last_error = await _edge_tts_attempts(text, target, rate, output_path, max_retries)
        if ok:
            edge_health.record_call(True)
            return True
    print(f"[tts] WARNING: all {max_retries} attempts failed "
          f"({len(text)} chars). Last: {_edge_error_text(last_error) if last_error else None}")
    edge_health.record_call(False)
    _generate_silence_mp3(output_path, duration_sec=1)
    return False


async def _edge_tts_attempts(text, voice, rate, output_path, max_retries=3):
    """Tentativi edge-tts con retry/backoff esponenziale: ritorna (ok, ultimo errore).

    Oltre alle eccezioni, tratta come fallimento anche un output MP3 TRONCATO:
    save() puo' ritornare senza errore mentre lo stream Azure si e' chiuso a
    meta', lasciando un file valido ma incompleto (coda del testo persa, nessun
    log). In quel caso ritenta con una connessione nuova. Il controllo e' a costo
    zero (dimensione file vs lunghezza testo, vedi `_edge_output_looks_truncated`)
    quindi si applica anche alle micro-chiamate per frase del path Multilingual.

    In caso di fallimento totale ritorna (False, errore) e `_edge_tts_call`
    scrive il silenzio: cosi' un troncamento persistente diventa un failed_chunk
    contato + silenzio esplicito, non testo mancante nascosto (che passava
    inosservato con failed_chunks=0 e job COMPLETE).
    """
    snippet = text[:60].replace('\n', ' ')
    # Ogni tentativo ripetuto passa all'endpoint successivo (vedi _edge_endpoints),
    # saltando quelli in pausa per un 429 (vedi _edge_429_pause_sec).
    endpoints = _edge_endpoints(env_str("ABM_EDGE_TTS_ENDPOINT"))
    used = {}

    def _endpoint(attempt):
        if attempt not in used:
            used[attempt] = _edge_pick_endpoint(endpoints, attempt)
        return used[attempt]

    async def _synth(attempt):
        name, url = _endpoint(attempt)
        communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate,
                                           max_retries=_EDGE_LIB_RETRIES)
        # Il permesso copre la sola connessione: le pause fra i tentativi
        # non tengono occupato il tetto.
        await _edge_slot_acquire()
        token = _edge_wss_ctx.set(url)
        try:
            await asyncio.wait_for(
                communicate.save(output_path),
                timeout=_edge_attempt_timeout_ctx.get() or EDGE_TTS_CHUNK_TIMEOUT,
            )
        finally:
            _edge_wss_ctx.reset(token)
            _edge_slot_release()
        if _edge_output_looks_truncated(output_path, text, rate, voice):
            try:
                size = os.path.getsize(output_path)
            except OSError:
                size = 0
            print(f"[tts] Attempt {attempt+1}/{max_retries} TRUNCATED output [{name}] "
                  f"({len(text)} chars -> {size}B ~{size/_EDGE_MP3_BYTES_PER_SEC:.1f}s: "
                  f"\"{snippet}...\"): retry")
            raise _EdgeTruncated("truncated_output (stream chiuso a meta')")
        return True

    async def _once(attempt):
        try:
            ok = await _synth(attempt)
        except _EdgeTruncated:
            edge_health.record_attempt("truncated")
            raise
        except Exception as e:  # noqa: BLE001 - contato e rilanciato al retry
            if _edge_is_429(e) and len(endpoints) > 1:
                _edge_pause(_endpoint(attempt)[0])
            edge_health.record_attempt(edge_health.error_signature(e))
            raise
        edge_health.record_attempt()
        return ok

    # NoAudioReceived ha tentativi in piu' (vedi _EDGE_NOAUDIO_ATTEMPTS); gli
    # altri errori si fermano a max_retries. Un 429 seguito da un endpoint
    # libero non conta.
    attempts = max(max_retries, _EDGE_NOAUDIO_ATTEMPTS)
    done = [0]
    free = [0]

    async def _counted(attempt):
        done[0] = attempt + 1
        return await _once(attempt)

    def _retryable(e):
        if (_edge_is_429(e) and len(endpoints) > 1
                and any(not _edge_paused(name) for name, _ in endpoints)):
            free[0] += 1
            return True
        return isinstance(e, NoAudioReceived) or done[0] - free[0] < max_retries

    def _failed(attempt, e):
        # TimeoutError ha il messaggio vuoto: se ne stampa il tipo.
        print(f"[tts] Attempt {attempt+1}/{attempts} failed "
              f"({len(text)} chars: \"{snippet}...\"): "
              f"[{_endpoint(attempt)[0]}] {_edge_error_text(e)}")

    def _log(attempt, e, _wait):
        if not isinstance(e, _EdgeTruncated):
            _failed(attempt, e)

    try:
        await _retry.retry_call_async(_counted, attempts=attempts, is_retryable=_retryable,
                                      wait=_edge_retry_wait, on_retry=_log)
        return True, None
    except Exception as e:      # noqa: BLE001 - esauriti i tentativi: decide il chiamante
        if isinstance(e, _EdgeTruncated):
            return False, str(e)
        _failed(done[0] - 1, e)
        return False, e


async def generate_chunk_mp3(text, voice, rate, output_path, max_retries=3):
    """Genera MP3 da testo via edge-tts con retry e fallback.

    Per le voci *Multilingual* (es. it-IT-GiuseppeMultilingualNeural) il motore
    Azure fa auto-detection della lingua per clausola e può "sbandare" su testi
    monolingua. Mitigazione: spezza in frasi e sintetizza una per volta.
    I singoli MP3 vengono poi concatenati nel file finale.
    """
    clean = _sanitize_tts_text(text)
    if clean is None:
        _generate_silence_mp3(output_path, duration_sec=1)
        return
    # Le voci uz-UZ leggono solo l'uzbeko latino (vedi text_reflow._UZ_CYR_LAT)
    if (voice or "").startswith("uz-"):
        clean = uzbek_cyrillic_to_latin(clean)

    # Percorso "split-per-frase" per le voci Multilingual, anche quando lo e'
    # solo il ripiego di una voce standard rotta (`_fallback_voice`)
    speaking = voice
    if not tts_split._is_multilingual_voice(voice) and _voice_is_broken(voice):
        speaking = await _fallback_voice(voice, None) or voice
    if tts_split._is_multilingual_voice(speaking):
        sentences = tts_split._split_sentences_for_tts(clean)
        if len(sentences) >= 2:
            tmpdir = tempfile.mkdtemp(prefix="abmtts_")
            try:
                parts = []
                any_failed = False
                for i, sent in enumerate(sentences):
                    part_path = os.path.join(tmpdir, f"s{i:04d}.mp3")
                    ok = await _edge_tts_call(sent, voice, rate, part_path, max_retries=max_retries)
                    if not ok:
                        any_failed = True
                    parts.append(part_path)
                _concatenate_mp3(parts, output_path)
                if any_failed:
                    return False
                return True
            finally:
                try:
                    for f in os.listdir(tmpdir):
                        try:
                            os.remove(os.path.join(tmpdir, f))
                        except OSError:
                            pass
                    os.rmdir(tmpdir)
                except OSError:
                    pass
        # fallthrough: singola frase → chiamata unica

    # Percorso standard: chiamata singola con retry
    ok = await _edge_tts_call(clean, voice, rate, output_path, max_retries=max_retries)
    return ok if ok is False else None


# --- Anteprima voce (/api/preview_audio) -------------------------------------
# Fino al 13/11/2026 l'anteprima chiamava edge-tts a mano: un tentativo solo,
# sull'endpoint di `ABM_EDGE_TTS_ENDPOINT` (in prod il legacy, che risponde
# NoAudioReceived a centinaia di richieste l'ora), senza alternanza, ripiego ne'
# controllo del troncamento, e con l'MP3 scritto direttamente nel file della
# cache. Ogni NoAudioReceived diventava una 500, ogni legacy lento una 504 allo
# scadere dei 30 s. Ora passa da `generate_chunk_mp3` come i chunk dei job, con
# un tempo totale e un timeout per tentativo da anteprima.
def preview_budget_sec():
    """Tempo massimo di un'anteprima edge (`ABM_EDGE_PREVIEW_TIMEOUT`)."""
    return env_float("ABM_EDGE_PREVIEW_TIMEOUT", 45.0, floor=5.0)


def preview_attempt_timeout_sec():
    """Timeout di un tentativo dell'anteprima (`ABM_EDGE_PREVIEW_ATTEMPT_TIMEOUT`):
    abbastanza corto da lasciare tempo a un secondo tentativo sull'altro
    endpoint quando il primo arriva a velocita' di parlato."""
    return env_float("ABM_EDGE_PREVIEW_ATTEMPT_TIMEOUT", 15.0, floor=1.0)


class EdgePreviewFailed(Exception):
    """Nessun tentativo (ripiego di voce compreso) ha dato audio."""


def synthesize_preview(text, voice, rate, output_path):
    """MP3 di anteprima in `output_path`, sintetizzato come un chunk di un job
    (`generate_chunk_mp3`) ma entro `preview_budget_sec()` secondi.

    `output_path` nasce solo se c'e' audio (`atomic_produce`): il secondo di
    silenzio con cui `_edge_tts_call` chiude i fallimenti, un MP3 a meta' o due
    richieste uguali in parallelo non finiscono nella cache dell'anteprima.
    Solleva `TimeoutError` oltre il budget, `EdgePreviewFailed` se edge-tts
    non ha dato audio. Sincrona: usa un loop asyncio suo."""
    budget = preview_budget_sec()

    def _produce(tmp):
        loop = asyncio.new_event_loop()
        token = _edge_attempt_timeout_ctx.set(preview_attempt_timeout_sec())
        try:
            res = loop.run_until_complete(asyncio.wait_for(
                generate_chunk_mp3(text, voice, rate, tmp), timeout=budget))
        except asyncio.TimeoutError as e:
            raise TimeoutError(f"anteprima edge oltre {budget:.0f} s") from e
        finally:
            _edge_attempt_timeout_ctx.reset(token)
            loop.close()
        if res is False:
            raise EdgePreviewFailed(f"edge-tts senza audio per {voice}")
        return True

    atomic_produce(output_path, _produce)
