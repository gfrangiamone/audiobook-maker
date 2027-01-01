"""Fish Audio S3 Pro — motore premium a chunk diretto (collaudo dal 15/12/2026).

Due canali (`ABM_FISH_BACKEND`, elenco separato da virgole, `_BACKEND_CALLS`):
- `openrouter`: `POST /api/v1/audio/speech`, modello `fish-audio/s3-pro:free`
  (gratuito durante la promozione, 20 richieste al minuto e 1000 al giorno
  per account);
- `fish`: l'API diretta (`POST https://api.fish.audio/v1/tts`, header
  `model: s3-pro-free`, lo stesso modello a 0 $ sotto un limite d'uso equo
  non dichiarato, 5 richieste contemporanee per account; chiave in
  `ABM_FISH_API_KEY`), riferimento inline in MessagePack: in JSON il campione
  in base64 viene rifiutato. Piu' chiavi (account diversi) separate da
  virgola: ogni chiave e' un canale a se' (`fish`, `fish2`, ...) coi suoi 5
  posti e la sua quota (`_direct_channels`).
  `ABM_FISH_DIRECT_MODEL` e' un elenco in ordine di preferenza
  (`direct_models`): in produzione `s3-pro-free,s3-pro`, cioe' il gratuito e,
  se non risponde o da' errore, lo stesso chunk su quello a credito (15 $ per
  milione di byte UTF-8). Lo stesso se il gratuito legge troppo piano
  (`free_min_speed`): si paga solo finche' e' carico, e ogni
  `free_slow_pause_s` lo si riprova. Il costo vero si conta chiamata per chiamata col
  modello che l'ha servita (`usage` nel risultato di `synthesize`). Il
  gratuito finisce con `ABM_FISH_FREE_UNTIL` (31/12/2026): oltre, il servizio
  prenderebbe il nome per uno sconosciuto e leggerebbe con `s3-pro`
  fatturando, percio' da quel giorno non lo si chiama piu'.
  Il catalogo gratuito non paga mai S3 Pro: con `ABM_FISH_FREE_ONLY` i nomi a
  pagamento si ignorano e si legge solo finche' il resoconto di Fish prova che
  il modello costa zero (`fish_billing`). In produzione i libri proseguono, ma
  se il gratuito comincia a costare parte una email (`fish_free_watch`).
Con piu' canali ogni chunk prende quello meno carico; un canale a quota
finita (fino a mezzanotte UTC) o fuori uso (`ABM_FISH_CHANNEL_COOLDOWN_S`)
passa la mano agli altri senza consumare tentativi. Chunk, prezzi, voci e
pipeline non sanno quale canale ha letto.

Collaudo del 15/12/2026 (memoria `project_fish_s3pro_eval`):
- la voce di default cambia da una richiesta all'altra: la voce si fissa a
  ogni chiamata col campione di riferimento (`input_references`, campione +
  trascrizione), mai col solo `voice`;
- il servizio spezza da se' il testo e condiziona ogni pezzo sul precedente:
  48.000 caratteri in una chiamata sono 57 minuti stabili (volume, F0, pause,
  timbro), quindi il chunk e' un blocco di frasi da ~3000 caratteri
  (`chunk_max_chars`), non la frase breve di VoxCPM;
- PCM s16le mono a 44,1 kHz (`SAMPLE_RATE`), velocita' nativa (`speed`) solo
  sui modelli a credito: dal 25/12/2026 il gratuito risponde 400 a
  `prosody.speed` e la velocita' si applica al PCM ricevuto (`_native_speed`).
  Lo stesso per Drama 3, il cui server ricampiona e sposterebbe il tono;
- il testo fra quadre non viene letto (e' una direzione di regia): le quadre
  che arrivano fin qui le ha volute l'utente e diventano tonde;
- l'italiano non e' fra le lingue normalizzate: numeri e romani li legge come
  scritti (la normalizzazione generica di `text_reflow` resta a monte).

Le voci sono quelle inventate del catalogo VoxCPM nate dai campioni di Gemini
3.8 Flash TTS (`provenance.corpus == "gemini-voice-design"`): il campione
intero e la sua trascrizione, non il prefisso che usa VoxCPM ne' le sue clip.
Id `fish:s3pro:<locale>/<Nome>`, stesso `<locale>/<Nome>` del catalogo.

Voci campionate dagli utenti (`fish:mine:<token>`): lo stesso record e lo
stesso campione delle voci campionate di VoxCPM (`voice_clone`), letti con la
frase guidata come trascrizione e alla velocita' scelta dal proprietario. Il
campione dell'utente parte verso il servizio a ogni richiesta: l'uso e' dietro
un interruttore suo (`ABM_FISH_CLONES`, default spento).

Fish Audio Drama 3 in proprio (modello `drama3`, voci `fish:drama3:<ll-CC>/<Nome>`,
stessi campioni di `s3pro`): solo per il catalogo gratuito, spec della console
§6 e §10. Un server SGLang-Omni (`POST <url>/v1/audio/speech`, campione inline
in base64 con `media_type` e trascrizione, risposta WAV) dietro l'inoltro della
console, che aggiunge il token del pod. Senza `ABM_FISH_SELFHOSTED_URL` le
voci `fish:drama3:` sono invisibili e rifiutate: la licenza vieta di usare il
modello per il servizio, e l'unita' di produzione non la imposta mai. L'unica
eccezione, decisa dall'utente il 22/12/2026 a suo rischio, e' il ripiego
d'emergenza dei libri (`drama3` in `ABM_FISH_DIRECT_MODEL`): sta in
`fish_emergency`, che passa qui `drama_post`. Le anteprime chiamano
`synthesize` senza, quindi non lo raggiungono mai. Chunk da 700 caratteri (il server
genera al piu' ~74 s di audio a richiesta), 64 richieste insieme
(`ABM_FISH_DRAMA3_CONCURRENCY`), un canale suo fuori da quelli di S3 Pro:
niente quota del giorno, niente limite al minuto; un 503 (pod non pronto) si
aspetta come un limite, senza consumare tentativi.

Listino a milioni di BYTE UTF-8 del testo letto, come fattura Fish
(`ABM_FISH_RATE_EUR_PER_MCHAR`, default 32,5 EUR: circa 2,5 volte il costo in
ogni lingua e alfabeto), con soglia di gratuita', importo minimo e tetto del
libro gratuito; a tariffa 0 il motore e' gratuito, per collaudo e catalogo. In
produzione il modello resta spento (`ABM_S3PRO_ENABLE`, default spento in
`voice_utils._MODEL_DEFAULT_OFF`).
"""
import base64
import contextlib
import datetime
import os
import subprocess
import threading
import time

import drama3_pod
from env_utils import env_bool, env_float, env_int, env_str
import ffmpeg_tools
import fileio
import fish_billing
import fish_free_watch
import gemini_transport as _transport
import pricing_common as _pricing
import ratelimit
import retry_util as _retry
import voxcpm_catalog
from monthly_ledger import JsonDoc
from slot_gate import ArrivalLine, SlotGate
from text_reflow import spoken_title_prefix
from voice_utils import (FISH_VOICE_PREFIX, is_cloned_voice, is_fish_voice,
                         premium_model_enabled, rate_speed_factor)

import requests

MODEL_ID = "s3pro"
# Nome per l'utente: mai il provider (regola dei testi utente).
MODEL_LABEL = "ABM TTS (studio) [PREMIUM+]"
SAMPLE_RATE = 44100
CHANNELS = 1
VOICE_CORPUS = "gemini-voice-design"
OR_MODEL_DEFAULT = "fish-audio/s3-pro:free"
DIRECT_API_URL = "https://api.fish.audio/v1/tts"
DIRECT_MODEL_DEFAULT = "s3-pro-free"
# Ultimo giorno (UTC) del modello gratuito nell'annuncio del 02/12/2026.
FREE_UNTIL_DEFAULT = "2026-12-31"
BACKENDS = ("openrouter", "fish")
# Drama 3 in proprio (solo catalogo, vedi docstring).
DRAMA3_MODEL_ID = "drama3"
DRAMA3_MODEL_LABEL = "ABM TTS (drama)"
MODELS = (MODEL_ID, DRAMA3_MODEL_ID)
DRAMA3_CHANNEL = "drama3"
DRAMA3_CHUNK_CHARS = 700
# Costo per milione di caratteri a GPU piena (misura del 18/12/2026). Avvio e
# attesa del pod stanno nell'audit dei pod.
DRAMA3_COST_USD_PER_MCHAR = 1.24
_DRAMA3_CHUNK_MIN = 300
# Con 64 richieste sul server una da 700 caratteri dura ~75 s.
_DRAMA3_TIMEOUT_S = 600
# Ritmo di lettura misurato: ~14 caratteri per secondo d'audio. L'audio al
# tetto dei token del server (1600 frame, ~74 s) e' un chunk troncato.
_DRAMA3_MAX_CHARS_PER_SEC = 30.0
_DRAMA3_MIN_CHARS_PER_SEC = 4.0
_DRAMA3_TOKEN_CAP_S = 72.0
# Guasti di fila del modello gratuito (5xx, timeout, audio vuoto) prima di
# metterlo in pausa: uno isolato costa solo il suo chunk su quello a credito.
_FREE_FAILS_TO_PAUSE = 3
# Attesa oltre la quale la fila dei chunk si segnala nei log, e distanza
# minima fra due segnalazioni dello stesso tipo.
_LONG_WAIT_S = 300
# Quota del tempo dell'anteprima tenuta da parte per il modello a credito: senza,
# un gratuito che non risponde la consumerebbe tutta.
_PREVIEW_PAID_SHARE = 3
# Sotto questo tempo residuo l'anteprima non ritenta sull'altro modello.
_PREVIEW_MIN_LEFT_S = 8
# Il 429 di troppe chiamate insieme vale per tutto l'account: cambiare modello
# non serve, si aspetta.
_DIRECT_BUSY_CODE = "concurrency_exceeded"
# Codice nostro: il gratuito legge sotto `free_min_speed()`.
_TOO_SLOW_CODE = "too_slow"
# Secondi concessi prima di giudicarne la velocita'. Il 30/12/2026, carico,
# dava il primo audio dopo 48 s (quello a credito dopo 2-4): chi parte tardi non
# e' per forza lento a leggere, e lo scopre la sonda (`_probing`).
_FREE_SLOW_GRACE_S = 30
# Secondi di lettura, dal primo audio, prima di poterla chiudere per il passo.
_PACE_LEAD_S = 10
# Secondi di lettura prima di dire che il gratuito legge bene, o d'audio se il
# chunk finisce prima. Il 01/01/2027 dava ~25 s d'audio di scatto e poi quasi si
# fermava (30 s d'audio in un minuto): giudicato dopo 10 s, sembrava veloce.
_PACE_PROOF_S = 60
# Messaggi del canale diretto che dicono "per oggi basta", non "aspetta".
_DIRECT_DAILY_MARKS = ("daily", "per day", "quota", "fair use", "fair-use")

CHUNK_MAX_CHARS = 3000
_CHUNK_MIN_CHARS = 500
_CHUNK_CEIL_CHARS = 10000

# Fish fattura a byte UTF-8 (15 $/M byte sul canale a pagamento) e il listino
# fa lo stesso: 32,5 EUR sono circa 2,5 volte il costo (decisione dell'utente
# del 20/12/2026, misure in md_files/STUDIO_COSTI_S3PRO.md). Contare i
# caratteri vendeva sotto costo giapponese, bengali, tailandese e tamil.
_COST_USD_PER_MCHAR_PAID = 15.0
_RATE_EUR_PER_MCHAR = 32.5
# Byte per carattere misurati nello stesso studio, solo per il tetto del libro
# gratuito (`free_max_chars`), che conosce i caratteri ma non il testo. Le
# lingue latine stanno fra 1,0 e 1,1.
_LANG_BYTES_PER_CHAR = {"zh": 3.0, "ja": 3.0, "ko": 2.4, "th": 2.9, "ta": 2.75, "bn": 2.65, "hi": 2.5,
                        "el": 1.9, "ru": 1.8, "uk": 1.8, "bg": 1.8, "ar": 1.8, "fa": 1.8, "he": 1.8,
                        "vi": 1.35}

# Tempo massimo di una chiamata: ~0,11 x la durata dell'audio da sola, il
# doppio con 8 chiamate in parallelo; qui c'e' ancora un margine di 3x.
_TIMEOUT_MIN_S = 90
_TIMEOUT_S_PER_CHAR = 0.05
# Controllo di plausibilita' sulla durata: l'italiano scorre a 14-15
# caratteri al secondo, il cinese a ~4. Fuori da questi limiti l'audio e'
# troncato o fuori controllo e il chunk si rifa'.
_MIN_CHARS_FOR_CHECK = 200
_MAX_CHARS_PER_SEC = 45.0
_MIN_CHARS_PER_SEC = 2.0
_RUNAWAY_GRACE_S = 30.0
# Riferimenti codificati tenuti in memoria (~1,3 MB l'uno in base64).
_REF_CACHE_MAX = 16
_TRANSCRIPT_MAX_CHARS = 10000

_gate = SlotGate(lambda: max_concurrency())
# Chi aspetta un posto, in ordine di arrivo: solo il primo della fila cerca il
# canale. Senza, un chunk nuovo prendeva il posto appena libero prima di chi
# lo ricontrollava ogni mezzo secondo, che restava fermo per ore (30/12/2026).
_line = ArrivalLine()
_wait_log_lock = threading.Lock()
_wait_logged = {}
# Posti per canale, dentro quelli del processo: OpenRouter non ha un tetto
# suo (lo regola il limite al minuto), l'API diretta si' (per account).
_channel_gates = {"openrouter": SlotGate(lambda: 0),
                  "fish": SlotGate(lambda: direct_concurrency())}
_drama3_gate = SlotGate(lambda: drama3_concurrency())
_gates_lock = threading.Lock()
_rpm_lock = threading.Lock()
_rpm_hits = []
_ref_lock = threading.Lock()
_ref_cache = {}
_quota_lock = threading.Lock()
# canale, o "canale/modello" -> (fino a quando e' fuori, "quota" | "down")
_dead = {}
# "canale/modello" gratuito -> guasti di fila (`_FREE_FAILS_TO_PAUSE`)
_free_fails = {}
# "canale/modello" gratuito -> thread della lettura che fa da sonda
_probes = {}
# "canale/modello" gratuiti messi in pausa e non ancora tornati a leggere bene
_free_doubt = set()
# "canale/modello" gratuito -> (quando, dopo quanti secondi e' partita l'ultima
# lettura buona)
_free_starts = {}
# modello gratuito -> `fish_billing.ProofBook` (solo con `free_only()`)
_proofs_lock = threading.Lock()
_proofs = {}


class FishUnavailable(RuntimeError):
    """Motore non utilizzabile: chiave assente, modello o voce spariti, quota
    del giorno finita, limite al minuto che non si sblocca. Il job fallisce
    col rimborso invece di consegnare chunk muti.

    `outage`: il servizio e' fuori per tutti (non per questa voce o questo
    testo). Lo portano anche i `RuntimeError` di `synthesize` nati da un errore
    di trasporto; lo leggono `fish_emergency` e `preview_error`."""

    outage = True


class FishVoiceUnavailable(FishUnavailable):
    """Manca la voce, o il suo campione e' rifiutato: il servizio c'e'."""

    outage = False


class FishQuotaExhausted(FishUnavailable):
    """Richieste del giorno (UTC) del canale gratuito finite o insufficienti."""


class FishFatalError(RuntimeError):
    """Chunk rifiutato senza rimedio (contenuto non accettato dal provider)."""


class _FishRetry(Exception):
    """Tentativo da rifare: rete, 5xx, audio vuoto o di durata implausibile."""


class _FishSwitch(_FishRetry):
    """Il canale o il modello usato e' fuori per oggi o per un po': il chunk
    si rifa' subito su un altro, senza consumare tentativi."""


class _FishLimited(Exception):
    """429 del limite al minuto: si aspetta senza consumare tentativi."""

    def __init__(self, message, wait_s):
        super().__init__(message)
        self.wait_s = wait_s


# --- configurazione ----------------------------------------------------------

def backends():
    """Canali della sintesi in ordine di preferenza (`ABM_FISH_BACKEND`,
    elenco separato da virgole fra `BACKENDS`); nomi ignoti scartati,
    `openrouter` se non ne resta nessuno."""
    raw = (env_str("ABM_FISH_BACKEND", "openrouter") or "").lower()
    names = [n.strip() for n in raw.split(",")]
    out = list(dict.fromkeys(n for n in names if n in BACKENDS))
    out = out or ["openrouter"]
    # `fish` vale per tutte le chiavi dell'API diretta, nello stesso punto.
    expanded = []
    for n in out:
        expanded.extend(_direct_channels() if n == "fish" else [n])
    return expanded


def _direct_keys():
    """Chiavi dell'API diretta (`ABM_FISH_API_KEY`, separate da virgola,
    una per account), senza doppioni e senza vuoti."""
    raw = env_str("ABM_FISH_API_KEY") or ""
    return list(dict.fromkeys(k.strip() for k in raw.split(",") if k.strip()))


def _direct_channels():
    """I canali dell'API diretta: `fish` per la prima chiave, `fish2`,
    `fish3`... per le altre (almeno `fish`, anche senza chiave)."""
    n = max(1, len(_direct_keys()))
    return ["fish"] + [f"fish{i}" for i in range(2, n + 1)]


def _direct_index(channel):
    """Indice della chiave di un canale diretto (`fish` 0, `fish2` 1, ...)."""
    return 0 if channel == "fish" else int(channel[4:]) - 1


def _gate_for(channel):
    """Posti del canale; quelli delle chiavi in piu' nascono al primo uso."""
    gate = _channel_gates.get(channel)
    if gate is None:
        with _gates_lock:
            gate = _channel_gates.setdefault(channel, SlotGate(lambda: direct_concurrency()))
    return gate


def backend():
    """Il canale preferito (il primo di `backends()`)."""
    return backends()[0]


def free_only():
    """Solo modelli gratuiti (`ABM_FISH_FREE_ONLY`, istanza del catalogo): un
    nome a pagamento nelle altre variabili si ignora, e sull'API diretta si
    legge solo finche' il resoconto di Fish prova che `s3-pro-free` costa zero
    (`fish_billing`)."""
    return env_bool("ABM_FISH_FREE_ONLY", False)


def no_gaps():
    """Un chunk non letto ferma il libro invece di diventare silenzio
    (`ABM_FISH_NO_GAPS`, istanza del catalogo): il libro si rifa' con un altro
    motore o fallisce, inutile pagare la lettura del resto."""
    return env_bool("ABM_FISH_NO_GAPS", False)


def or_model():
    """Slug del modello su OpenRouter (`ABM_FISH_OR_MODEL`)."""
    slug = env_str("ABM_FISH_OR_MODEL", OR_MODEL_DEFAULT) or OR_MODEL_DEFAULT
    return OR_MODEL_DEFAULT if free_only() and not _model_free(slug) else slug


def _today(now=None):
    """Il giorno UTC di `now` (epoch), o di adesso."""
    now = time.time() if now is None else now
    return datetime.datetime.fromtimestamp(now, datetime.timezone.utc).date()


def _free_ended(now=None):
    """True se i modelli `-free` dell'API diretta sono finiti: passato
    `ABM_FISH_FREE_UNTIL` (AAAA-MM-GG UTC, compreso; `never` = senza fine).
    Una data illeggibile vale il default: mai un costo contato zero."""
    raw = env_str("ABM_FISH_FREE_UNTIL", FREE_UNTIL_DEFAULT).lower()
    if raw == "never":
        return False
    try:
        last = datetime.date.fromisoformat(raw)
    except ValueError:
        last = datetime.date.fromisoformat(FREE_UNTIL_DEFAULT)
    return _today(now) > last


def _model_chain(preview=False):
    """I nomi di `ABM_FISH_DIRECT_MODEL` (libri) o di `ABM_FISH_PREVIEW_MODEL`
    (anteprime; assente = la catena dei libri), senza doppioni."""
    raw = env_str("ABM_FISH_DIRECT_MODEL", DIRECT_MODEL_DEFAULT)
    if preview:
        raw = env_str("ABM_FISH_PREVIEW_MODEL") or raw
    return list(dict.fromkeys(n.strip() for n in raw.split(",") if n.strip()))


def emergency_enabled():
    """`drama3` nella catena dei libri: a canali Fish fuori uso i blocchi li
    legge il pod in proprio (`fish_emergency`), sempre per ultimo ovunque sia
    scritto. Mai con `free_only()`: il catalogo ha il suo ripiego."""
    return DRAMA3_MODEL_ID in _model_chain() and not free_only()


def emergency_only():
    """`ABM_FISH_DIRECT_MODEL=drama3`, da solo: i libri vanno subito al pod
    senza provare i canali Fish (collaudo del ripiego), le anteprime restano
    sui modelli di `ABM_FISH_PREVIEW_MODEL`."""
    return emergency_enabled() and _model_chain() == [DRAMA3_MODEL_ID]


def direct_models(now=None, preview=False):
    """Modelli dell'API diretta in ordine di preferenza (`_model_chain`, header
    `model`), senza quelli gratuiti quando sono finiti; vuoto se non ne resta
    nessuno. `drama3` non e' un modello dell'API: Fish fattura come `s3-pro` i
    nomi che non riconosce, quindi si toglie sempre."""
    names = [n for n in _model_chain(preview) if n != DRAMA3_MODEL_ID]
    if free_only():
        names = [n for n in names if _model_free(n)]
    if _free_ended(now):
        names = [n for n in names if not _model_free(n)]
    return names


def free_targets():
    """(chiave, modello gratuito) dell'API diretta in uso, da tenere d'occhio
    nel resoconto (`fish_free_watch`). Vuoto con `free_only()`: li' ogni
    lettura ha gia' la sua prova."""
    if free_only() or not any(c != "openrouter" for c in backends()):
        return []
    names = dict.fromkeys(n for n in direct_models() + direct_models(preview=True) if _model_free(n))
    return [(key, n) for key in _direct_keys() for n in names]


def _model_free(model):
    """Modello a costo zero: `:free` su OpenRouter, `-free` sull'API diretta."""
    return model.endswith((":free", "-free"))


def _native_speed(model, speed):
    """La velocita' da chiedere a `model`; quando e' 1.0 il passo lo da'
    `synthesize` sul PCM. Il gratuito rifiuta (HTTP 400) ogni altro valore, il
    server di Drama 3 lo ottiene ricampionando: la voce cambierebbe tono."""
    return 1.0 if _model_free(model) or model == DRAMA3_CHANNEL else speed


def _channel_models(channel, now=None, preview=False):
    return [or_model()] if channel == "openrouter" else direct_models(now, preview)


def direct_concurrency():
    """Chiamate simultanee sull'API diretta (`ABM_FISH_DIRECT_CONCURRENCY`):
    il piano a consumo ne concede 5 per account, chiavi comprese. Floor a 1."""
    return max(1, env_int("ABM_FISH_DIRECT_CONCURRENCY", 5))


def channel_cooldown_s():
    """Quanto resta fuori un canale fuori uso (chiave rifiutata, 402, modello
    sparito) quando ce n'e' un altro a cui passare la mano."""
    return max(60, env_int("ABM_FISH_CHANNEL_COOLDOWN_S", 900))


def free_pause_s():
    """Pausa del modello gratuito che rifiuta o non risponde, quando dietro ce
    n'e' uno a credito (`ABM_FISH_FREE_PAUSE_S`): corta, perche' intanto si
    paga; finita, il primo chunk lo riprova."""
    return max(30, env_int("ABM_FISH_FREE_PAUSE_S", 300))


def free_min_speed():
    """Secondi di audio al secondo sotto i quali il modello gratuito e' troppo
    lento e il chunk passa a quello a credito, se c'e'
    (`ABM_FISH_FREE_MIN_SPEED`, 0 = si aspetta sempre). In audio e non in
    caratteri, cosi' vale per ogni alfabeto. Misure: gratuito scarico 2-4,
    carico 0,4 (30/12/2026), a credito 5."""
    return max(0.0, env_float("ABM_FISH_FREE_MIN_SPEED", 1.5))


def free_slow_pause_s():
    """Pausa del modello gratuito troppo lento (`ABM_FISH_FREE_SLOW_PAUSE_S`):
    finita, lo riprova un chunk solo, la sonda."""
    return max(60, env_int("ABM_FISH_FREE_SLOW_PAUSE_S", 900))


def free_probe_s():
    """Quanto la sonda aspetta il primo audio del modello gratuito
    (`ABM_FISH_FREE_PROBE_S`); gli altri chunk `_FREE_SLOW_GRACE_S`, che e'
    anche il minimo."""
    return max(_FREE_SLOW_GRACE_S, env_int("ABM_FISH_FREE_PROBE_S", 90))


def _channel_free(channel):
    return all(_model_free(m) for m in _channel_models(channel))


def is_free_channel():
    """True se tutti i modelli di tutti i canali sono gratuiti (`:free` su
    OpenRouter, `-free` sull'API diretta): costo zero."""
    return not emergency_only() and all(_channel_free(c) for c in backends())


def _channel_configured(channel, preview=False):
    """Canale con chiave e modelli per i libri, o per le anteprime (`preview`).
    Con `emergency_only()` i libri non ne hanno nessuno."""
    if emergency_only() and not preview:
        return False
    if channel == "openrouter":
        return bool(env_str("ABM_OPENROUTER_API_KEY"))
    return _direct_index(channel) < len(_direct_keys()) and bool(direct_models(preview=preview))


def _configured_channels(preview=False):
    return [c for c in backends() if _channel_configured(c, preview)]


def _backend_configured():
    return bool(_configured_channels())


def voices():
    """I record del catalogo VoxCPM con campione Gemini (vedi docstring)."""
    return [r for r in voxcpm_catalog.voices() if r.get("corpus") == VOICE_CORPUS]


def is_available(voice=None):
    """True se il backend ha la chiave e il catalogo ha almeno una voce; per
    una voce Drama 3, se il server in proprio e' configurato. Con
    `emergency_only()`, se il pod puo' leggere (le voci campionate solo con
    `emergency_clones_enabled()`)."""
    if is_drama3_voice(voice):
        return drama3_available()
    if emergency_only():
        if is_cloned_voice(voice) and not emergency_clones_enabled():
            return False
        return not drama3_pod.MANAGER.refusal() and bool(voices())
    return _backend_configured() and bool(voices())


def selfhosted_url():
    """Base del server Drama 3 in proprio (`ABM_FISH_SELFHOSTED_URL`), senza
    la barra finale; "" se assente: modello spento."""
    return (env_str("ABM_FISH_SELFHOSTED_URL") or "").strip().rstrip("/")


def _selfhosted_token():
    return (env_str("ABM_FISH_SELFHOSTED_TOKEN") or "").strip()


def drama3_concurrency():
    """Richieste simultanee verso il server Drama 3 (la GPU satura a 64)."""
    return max(1, env_int("ABM_FISH_DRAMA3_CONCURRENCY", 64))


def drama3_available():
    """Drama 3 utilizzabile: server configurato, interruttore del modello non
    spento, voci col campione Gemini nel catalogo."""
    return bool(selfhosted_url()) and premium_model_enabled(DRAMA3_MODEL_ID) and bool(voices())


def is_drama3_voice(voice_id):
    return isinstance(voice_id, str) and voice_id.startswith(f"{FISH_VOICE_PREFIX}{DRAMA3_MODEL_ID}:")


def model_label(voice_id=None):
    """Nome del modello della voce come nel selettore."""
    return DRAMA3_MODEL_LABEL if is_drama3_voice(voice_id) else MODEL_LABEL


def workers_for(voice_id=None):
    """Chunk di un libro in parallelo: Drama 3 ha un server tutto suo."""
    if is_drama3_voice(voice_id):
        return drama3_concurrency()
    return max(1, min(per_job_concurrency(), max_concurrency()))


def model_enabled():
    """Interruttore del modello (`ABM_S3PRO_ENABLE`, default spento)."""
    return premium_model_enabled(MODEL_ID)


def is_offered():
    """True se le voci vanno mostrate e accettate dagli ingressi HTTP."""
    return model_enabled() and is_available()


def clones_enabled():
    """Interruttore delle voci campionate sullo studio (`ABM_FISH_CLONES`,
    default spento): il campione dell'utente parte verso il servizio a ogni
    richiesta, cosa che il consenso dato per VoxCPM non copre."""
    return env_bool("ABM_FISH_CLONES", False)


def emergency_clones_enabled():
    """Il pod d'emergenza legge anche le voci campionate
    (`ABM_FISH_EMERGENCY_CLONES`, default spento, e solo con
    `clones_enabled()`): il campione dell'utente finisce su un server a
    noleggio, che informativa e consenso devono coprire."""
    return env_bool("ABM_FISH_EMERGENCY_CLONES", False) and clones_enabled()


def clones_offered():
    """True se lo studio offre le voci campionate: modello offerto,
    interruttore acceso, feature delle voci campionate attiva. Con
    `emergency_only()` solo se le legge il pod."""
    if emergency_only() and not emergency_clones_enabled():
        return False
    if not (clones_enabled() and is_offered()):
        return False
    import voice_clone      # import qui: lo store serve solo per queste voci
    return voice_clone.enabled()


def max_concurrency():
    """Chiamate simultanee su tutto il processo. Floor a 1."""
    return max(1, env_int("ABM_FISH_MAX_CONCURRENCY", 8))


def per_job_concurrency():
    """Chiamate simultanee per singolo job. Floor a 1."""
    return max(1, env_int("ABM_FISH_PER_JOB_CONCURRENCY", 8))


def rpm_limit():
    """Richieste al minuto su tutto il processo (`ABM_FISH_RPM`, 0 = nessun
    limite). Il canale gratuito ne concede 20 per account: 18 lascia margine."""
    return max(0, env_int("ABM_FISH_RPM", 18))


def attempts():
    """Tentativi per gli errori del chunk (rete, 5xx, audio implausibile)."""
    return max(1, env_int("ABM_FISH_ATTEMPTS", 5))


def limited_wait_s():
    """Quanto un chunk aspetta che il limite al minuto si sblocchi prima di
    dare il motore per indisponibile."""
    return max(60, env_int("ABM_FISH_LIMITED_WAIT_S", 1800))


def preview_timeout_sec():
    """Tetto dell'anteprima contestuale, chiamata compresa: oltre, il client
    (che aspetta 5 s in piu') riceve un 504 invece di uno spinner infinito."""
    return max(15, env_int("ABM_FISH_PREVIEW_TIMEOUT_S", 45))


def preview_cap_limits():
    """Tetto delle anteprime per client, come `(finestra_s, massimo)` in
    ordine di finestra: quello di Gemini (`ABM_FISH_PREVIEW_CAP` in
    `ABM_FISH_PREVIEW_WINDOW_SEC`) e uno al giorno, perche' ogni anteprima
    consuma la quota giornaliera dell'account. Un massimo <= 0 toglie il suo."""
    limits = []
    cap, win = env_int("ABM_FISH_PREVIEW_CAP", 3), env_int("ABM_FISH_PREVIEW_WINDOW_SEC", 300)
    if cap > 0 and win > 0:
        limits.append((win, cap))
    day = env_int("ABM_FISH_PREVIEW_CAP_PER_DAY", 30)
    if day > 0:
        limits.append((86400, day))
    return tuple(sorted(limits))


def free_slots():
    """Posti liberi per un libro che parte: 0 anche se c'e' gia' chi aspetta."""
    return 0 if _line.waiting() else _gate.free()


def slot(timeout=None):
    return _gate.slot(timeout=timeout, what="Fish concurrency slot")


def chunk_max_chars(language=None, voice=None):
    """Cap caratteri/chunk (`ABM_FISH_CHUNK_CHARS`); Drama 3 il suo
    (`ABM_FISH_DRAMA3_CHUNK_CHARS`, mai oltre 700)."""
    if is_drama3_voice(voice):
        val = env_int("ABM_FISH_DRAMA3_CHUNK_CHARS", DRAMA3_CHUNK_CHARS)
        return max(_DRAMA3_CHUNK_MIN, min(DRAMA3_CHUNK_CHARS, val))
    val = env_int("ABM_FISH_CHUNK_CHARS", CHUNK_MAX_CHARS)
    return max(_CHUNK_MIN_CHARS, min(_CHUNK_CEIL_CHARS, val))


# --- listino ------------------------------------------------------------------

def rate_eur_per_mchar():
    """Tariffa all'utente in EUR per milione di BYTE UTF-8 del testo letto;
    0 = gratuito (collaudo e catalogo)."""
    return max(0.0, env_float("ABM_FISH_RATE_EUR_PER_MCHAR", _RATE_EUR_PER_MCHAR))


def cost_usd_per_mchar():
    """Costo del provider per milione di byte UTF-8 PREVISTO: zero se ogni
    modello e' gratuito, altrimenti quello a credito anche quando il primo
    della fila e' gratuito (il costo massimo del libro). Alimenta stime e
    margine atteso, mai il prezzo; il costo vero e' `usage_cost_usd`."""
    if emergency_only():
        return DRAMA3_COST_USD_PER_MCHAR
    return 0.0 if is_free_channel() else paid_cost_usd_per_mchar()


def paid_cost_usd_per_mchar():
    """Tariffa del modello a credito (`ABM_FISH_COST_USD_PER_MCHAR`), in
    dollari per milione di byte UTF-8, anche quando si usa quello gratuito: la
    console del catalogo la mostra accanto allo 0."""
    return max(0.0, env_float("ABM_FISH_COST_USD_PER_MCHAR", _COST_USD_PER_MCHAR_PAID))


def _utf8_len(text):
    """Byte UTF-8 di `text`; un surrogato spaiato conta 1 e non solleva."""
    return len(text.encode("utf-8", "replace"))


def _note_usage(usage, model, text):
    """Aggiunge a `usage` ({modello: {calls, chars, bytes, cost_usd}}) una
    chiamata servita da `model`: si fatturano i byte UTF-8 del testo, anche
    quando l'audio poi si scarta. Campione e trascrizione non si pagano."""
    n_bytes = _utf8_len(text)
    rate = 0.0 if _model_free(model) or model == DRAMA3_MODEL_ID else paid_cost_usd_per_mchar()
    row = usage.setdefault(model, {"calls": 0, "chars": 0, "bytes": 0, "cost_usd": 0.0})
    row["calls"] += 1
    row["chars"] += len(text)
    row["bytes"] += n_bytes
    row["cost_usd"] = round(row["cost_usd"] + n_bytes * rate / 1e6, 9)


def usage_cost_usd(usage):
    """Costo in dollari di un `usage` (risultato di `synthesize`, o somma)."""
    return sum(float(r.get("cost_usd") or 0.0) for r in (usage or {}).values())


def price_units(actual, chars):
    """Byte UTF-8 da mettere a listino per `chars` caratteri gia' letti dal
    job: il rapporto byte/carattere e' quello delle chiamate servite
    (`actual["by_model"]`), quindi del testo vero e non della lingua scelta
    nella pagina. Senza misure un byte a carattere."""
    rows = list(((actual or {}).get("by_model") or {}).values())
    sent = sum(int(r.get("chars") or 0) for r in rows)
    return round(chars * sum(int(r.get("bytes") or 0) for r in rows) / sent) if sent > 0 else chars


def free_threshold_eur():
    return env_float("ABM_FISH_FREE_THRESHOLD_EUR", 0.50)


def min_price_eur():
    """Importo minimo di un ordine (`free_quota.decision`): sta sopra la
    soglia di gratuita' perche' a 0,50 EUR la quota fissa di PayPal (0,34)
    mangerebbe il margine."""
    return max(0.0, env_float("ABM_FISH_MIN_COST_EUR", 1.00))


def free_max_chars(language=None):
    """Caratteri del libro oltre i quali non e' mai gratuito (0 = nessun
    tetto): il tetto vale per un testo latino e si divide per i byte di un
    carattere della lingua. A tariffa 0 nessun tetto: tutto e' gratuito per
    definizione."""
    if rate_eur_per_mchar() <= 0:
        return 0
    cap = max(0, env_int("ABM_FISH_FREE_MAX_CHARS", 100000))
    return int(cap / _LANG_BYTES_PER_CHAR.get((language or "")[:2].lower(), 1.0))


def compute_user_price_eur(n_bytes, language=None, voice=None):
    """Prezzo per `n_bytes` byte UTF-8 di testo (`price_units`, o i
    `bytes_total` della stima), stesse chiavi di `voxcpm_tts`: qui `chars`
    sono i byte. Lingua e voce non contano."""
    return _pricing.char_rate_price(n_bytes, rate_eur_per_mchar(), cost_usd_per_mchar(),
                                    free_threshold_eur())


def estimate_book_cost(chapters, language="it", strip_round=True, strip_square=True):
    """Stima di prezzo e costo sui byte UTF-8 del testo letto (corpo + titolo
    parlato): gli stessi che Fish fatturera'."""
    chars_per_chapter, chars_total, texts = _pricing.billable_chars(
        chapters, spoken_title_prefix, strip_round=strip_round, strip_square=strip_square)
    bytes_total = sum(_utf8_len(t) for t in texts)
    price = compute_user_price_eur(bytes_total)
    return {
        "chars_total": chars_total,
        "chars_per_chapter": chars_per_chapter,
        "bytes_total": bytes_total,
        "cost_usd": price["cost_usd"],
        "list_price_eur": price["list_price_eur"],
        "user_price_eur": price["user_price_eur"],
        "is_free": price["is_free"],
        "language": language,
        "model_key": MODEL_ID,
        "model_label": MODEL_LABEL,
    }


# --- voci ---------------------------------------------------------------------

def voice_id_for(rec, model_key=MODEL_ID):
    """Id Fish di un record del catalogo."""
    return f"{FISH_VOICE_PREFIX}{model_key}:{rec['locale']}/{rec['name']}"


def parse_voice_id(voice_id):
    """('s3pro', 'it-IT', 'Alessia') da 'fish:s3pro:it-IT/Alessia' (o 'drama3');
    ValueError altrimenti."""
    if not is_fish_voice(voice_id):
        raise ValueError(f"Invalid Fish voice ID: {voice_id!r}")
    model_key, _, ref = voice_id[len(FISH_VOICE_PREFIX):].partition(":")
    locale, _, name = ref.partition("/")
    if model_key not in MODELS or len(locale) != 5 or locale[2] != "-" or not name:
        raise ValueError(f"Invalid Fish voice ID: {voice_id!r} "
                         f"(expected 'fish:{MODEL_ID}:<ll-CC>/<Nome>')")
    return model_key, locale, name


def voice_language(voice_id):
    """Lingua a due lettere della voce ('it' da 'fish:s3pro:it-IT/Alessia')."""
    return parse_voice_id(voice_id)[1][:2].lower()


def voice_record(voice_id):
    """Il record del catalogo della voce, o quello della voce campionata
    (`_clone_record`); ValueError se l'id e' malformato o la voce non c'e'
    (piu') fra quelle con campione Gemini."""
    if is_cloned_voice(voice_id):
        return _clone_record(voice_id)
    _, locale, name = parse_voice_id(voice_id)
    for rec in voices():
        if rec["locale"] == locale and rec["name"] == name:
            return rec
    raise ValueError(f"voce non presente nel catalogo: {locale}/{name}")


# Nome della voce campionata nei risultati: il token e' un segreto.
CLONE_VOICE_NAME = "user-voice"


def _clone_record(voice_id):
    """Record di una voce campionata (`fish:mine:<token>`): campione locale
    (scaricato da R2 se serve), frase guidata letta dall'utente, velocita'
    scelta dal proprietario. ValueError se le voci campionate sono spente
    sullo studio o la voce non e' piu' utilizzabile; `SampleUnavailable` di
    voice_clone (R2 irraggiungibile) passa: il chunk fallisce e si rifa'."""
    if not clones_enabled():
        raise ValueError("voci campionate non attive sul modello studio")
    import voice_clone
    r = voice_clone.resolve(voice_id)          # VoiceGone e' un ValueError
    return {"id": voice_id, "clone_id": r["id"], "name": CLONE_VOICE_NAME,
            "lang": r["lang"], "locale": r["locale"], "clone": True,
            "wav_path": r["wav_path"], "transcript": r["prompt_text"],
            "speed": float(voice_clone.speed_for_voice_id(voice_id))}


def get_voices():
    """Catalogo per l'UI: {codice lingua: [entry, ...]}, vuoto se i modelli
    sono spenti; le voci Drama 3 solo col server in proprio configurato.
    L'ascolto e' il campione Gemini (`sample_url` della voce VoxCPM gemella):
    le clip dimostrative sono rese da VoxCPM e qui mentirebbero."""
    models = [(m, label) for m, label, on in ((MODEL_ID, MODEL_LABEL, is_offered()),
                                              (DRAMA3_MODEL_ID, DRAMA3_MODEL_LABEL, drama3_available()))
              if on]
    out = {}
    for rec in voices() if models else []:
        for model_key, label in models:
            out.setdefault(rec["lang"], []).append(_voice_entry(rec, model_key, label))
    for entries in out.values():
        entries.sort(key=lambda e: (e["model_key"] != MODEL_ID, e["gender"], e["name"]))
    return out


def _voice_entry(rec, model_key, label):
    return {
            "id": voice_id_for(rec, model_key),
            "name": voxcpm_catalog._display_name(rec),
            "locale": rec["locale"],
            "engine": "fish",
            "model_key": model_key,
            "model_label": label,
            "gender": rec["gender"],
            "gender_icon": "\U0001f469" if rec["gender"] == "Female" else "\U0001f468",
            "persona": rec["persona"],
            "persona_role": rec["role"],
            "sample_url": voxcpm_catalog._sample_url(rec["id"]),
            "demos": [],
    }


def _encode_reference(path, codec="flac"):
    """(base64, formato) del campione mono a 44,1 kHz: FLAC (meta' del WAV,
    senza perdita) o WAV (`codec="wav"`, Drama 3: il server lo legge senza
    decoder); il WAV originale se ffmpeg fallisce."""
    args = ["-c:a", "flac"] if codec == "flac" else ["-c:a", "pcm_s16le"]
    with ffmpeg_tools.temp_wav(suffix=f".{codec}") as tmp:
        try:
            r = ffmpeg_tools.run_ffmpeg(["-i", path, "-ac", "1", "-ar", str(SAMPLE_RATE),
                                         *args, tmp], timeout=120)
            if r.returncode == 0 and os.path.getsize(tmp) > 0:
                with open(tmp, "rb") as fh:
                    return base64.b64encode(fh.read()).decode("ascii"), codec
            print(f"[fish] {codec} del campione fallito, uso il WAV: {(r.stderr or '')[-200:]}")
        except (OSError, RuntimeError, subprocess.SubprocessError) as e:
            print(f"[fish] {codec} del campione fallito, uso il WAV: {e}")
    with open(path, "rb") as fh:
        return base64.b64encode(fh.read()).decode("ascii"), "wav"


def reference_for(rec, codec="flac"):
    """Campione codificato e trascrizione della voce, in cache per file e
    codifica. La voce campionata porta il suo campione (`wav_path`): l'mtime
    cambia quando voice_clone lo ripulisce, e la cache si rinnova."""
    path = rec.get("wav_path") or voxcpm_catalog.sample_path(rec["id"])
    mtime = os.path.getmtime(path)
    key = (rec["id"], codec)
    with _ref_lock:
        hit = _ref_cache.get(key)
        if hit and hit["mtime"] == mtime:
            return hit
    data, fmt = _encode_reference(path, codec)
    ref = {"mtime": mtime, "data": data, "format": fmt,
           "transcript": (rec.get("transcript") or "")[:_TRANSCRIPT_MAX_CHARS]}
    with _ref_lock:
        _ref_cache[key] = ref
        while len(_ref_cache) > _REF_CACHE_MAX:
            _ref_cache.pop(next(iter(_ref_cache)))
    return ref


def _prune_previews(doc):
    """Via i client che non hanno colpi nella finestra piu' lunga."""
    limits = preview_cap_limits()
    longest = max((w for w, _ in limits), default=0)
    now = time.time()
    for key in [k for k, hits in doc.items()
                if not isinstance(hits, list) or not any(now - t < longest for t in hits)]:
        del doc[key]


_previews = JsonDoc(lambda: fileio.data_path("fish_tts_previews.json"), prune=_prune_previews)


def preview_cap_block(client_id, now=None):
    """None se il client puo' chiedere un'anteprima, altrimenti
    {used, cap, reset_in_seconds} del tetto che la blocca (forma della
    risposta 429 di Gemini, che il client sa gia' mostrare). Non conta."""
    limits = preview_cap_limits()
    if not limits:
        return None
    now = time.time() if now is None else now
    hits = _previews.read().get(client_id) or []
    ok, retry, idx, hits = ratelimit.window_check(hits, limits, now, record=False)
    if ok:
        return None
    win, cap = limits[idx]
    return {"used": sum(1 for t in hits if now - t < win), "cap": cap,
            "reset_in_seconds": int(retry)}


def record_preview(client_id, now=None):
    """Conta un'anteprima generata (le risposte dalla cache non contano)."""
    if not preview_cap_limits():
        return
    with _previews.mutate() as doc:
        ratelimit.window_record(doc, client_id, now)


def _reset_for_test():
    """Azzera gate, limitatore, cache e blocco di quota (solo test)."""
    _gate.reset()
    _drama3_gate.reset()
    for gate in _channel_gates.values():
        gate.reset()
    with _wait_log_lock:
        _wait_logged.clear()
    with _rpm_lock:
        _rpm_hits.clear()
    with _ref_lock:
        _ref_cache.clear()
    with _quota_lock:
        _dead.clear()
        _free_fails.clear()
        _probes.clear()
        _free_doubt.clear()
        _free_starts.clear()
    with _proofs_lock:
        _proofs.clear()


# --- quota e limiti ------------------------------------------------------------

def _next_utc_midnight(now):
    day = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).date()
    nxt = datetime.datetime.combine(day + datetime.timedelta(days=1), datetime.time(),
                                    tzinfo=datetime.timezone.utc)
    return nxt.timestamp()


def _mark_dead(channel, until, reason):
    with _quota_lock:
        prev = _dead.get(channel)
        if prev is None or prev[0] < until:
            _dead[channel] = (until, reason)


def _mark_quota_dead(now=None, channel="openrouter"):
    """Quota del giorno del canale finita: niente chiamate fino alla mezzanotte UTC."""
    now = time.time() if now is None else now
    _mark_dead(channel, _next_utc_midnight(now), "quota")


def _channel_dead(channel, now=None):
    """True se il canale (o la voce "canale/modello") e' segnato fuori."""
    now = time.time() if now is None else now
    with _quota_lock:
        hit = _dead.get(channel)
        return hit is not None and now < hit[0]


def _alive_models(channel, now=None, preview=False):
    """Modelli del canale non in pausa, in ordine di preferenza."""
    return [m for m in _channel_models(channel, now, preview) if not _channel_dead(f"{channel}/{m}", now)]


def _alive_channels(now=None, preview=False):
    """Canali configurati e non fuori, con almeno un modello utilizzabile,
    nell'ordine di `backends()`."""
    return [c for c in _configured_channels(preview)
            if not _channel_dead(c, now) and _alive_models(c, now, preview)]


def _paid_behind(channel, model, preview=False):
    """Il modello a credito pronto dietro `model` gratuito, None se non c'e'."""
    if not _model_free(model):
        return None
    return next((m for m in _alive_models(channel, preview=preview) if not _model_free(m)), None)


def _note_free_failure(channel, model, pause_s=0):
    """Guasto del modello gratuito con uno a credito dietro: pausa subito, di
    `pause_s` secondi, se rifiuta o e' troppo lento; di `free_pause_s()` dopo
    `_FREE_FAILS_TO_PAUSE` guasti di fila se non risponde."""
    key = f"{channel}/{model}"
    with _quota_lock:
        _free_fails[key] = _free_fails.get(key, 0) + 1
        if not pause_s and _free_fails[key] >= _FREE_FAILS_TO_PAUSE:
            pause_s = free_pause_s()
        if pause_s:
            _free_fails[key] = 0
            _free_doubt.add(key)
    if pause_s:
        _mark_dead(key, time.time() + pause_s, "down")
        print(f"[fish] {model} in pausa per {pause_s} s")


def _free_ok(channel, model):
    with _quota_lock:
        _free_fails.pop(f"{channel}/{model}", None)


@contextlib.contextmanager
def _probing(channel, model):
    """Il modello con cui un libro legge il chunk. Con uno a credito dietro, una
    sola lettura alla volta fa da sonda del gratuito: aspetta il primo audio
    fino a `free_probe_s()` mentre le altre, passati `_FREE_SLOW_GRACE_S`,
    vanno avanti a credito. Dopo una pausa lo riprova solo la sonda, finche'
    una lettura non va bene (`_free_reads_well`)."""
    paid = _paid_behind(channel, model)
    if paid is None or free_min_speed() <= 0:
        yield model
        return
    key, me = f"{channel}/{model}", threading.get_ident()
    with _quota_lock:
        probe = _probes.setdefault(key, me) == me
        doubt = key in _free_doubt
    try:
        yield model if probe or not doubt else paid
    finally:
        if probe:
            with _quota_lock:
                _probes.pop(key, None)


def _start_patience_s(channel, model):
    """Quanto questa lettura aspetta il primo audio del gratuito: la sonda
    `free_probe_s()`, le altre `_FREE_SLOW_GRACE_S`, o il doppio di quanto ci ha
    messo l'ultima lettura buona, se e' recente: un gratuito che parte tardi ma
    legge bene non va chiuso a ogni chunk."""
    key = f"{channel}/{model}"
    with _quota_lock:
        if _probes.get(key) == threading.get_ident():
            return free_probe_s()
        at, first = _free_starts.get(key, (0, 0))
    if time.time() - at > free_slow_pause_s():
        first = 0
    return min(free_probe_s(), max(_FREE_SLOW_GRACE_S, 2 * first))


def _free_reads_well(channel, model, first_s, pace):
    """Il gratuito legge a passo buono: la pausa finisce subito e tornano a
    usarlo tutti i chunk. Nei log restano ritardo e passo, per tarare i limiti."""
    key = f"{channel}/{model}"
    with _quota_lock:
        back = key in _free_doubt
        _free_doubt.discard(key)
        _free_starts[key] = (time.time(), first_s)
        if back:
            _dead.pop(key, None)
    if back or _wait_log_due("passo del gratuito"):
        print(f"[fish] {model} legge bene{', di nuovo per tutti' if back else ''}: "
              f"primo audio dopo {first_s:.0f} s, poi {pace:.1f} s di audio al secondo")


def _good_since(channel, model, since):
    """True se dopo `since` il gratuito ha letto bene un altro chunk."""
    with _quota_lock:
        return _free_starts.get(f"{channel}/{model}", (0, 0))[0] >= since


def _resume_free(channel):
    """Il modello a credito e' fuori uso: la pausa di quelli gratuiti non ha
    piu' senso, meglio aspettare loro che fermare il libro."""
    with _quota_lock:
        for m in direct_models():
            if _model_free(m):
                _dead.pop(f"{channel}/{m}", None)


def _quota_dead(now=None, preview=False):
    """True se nessun canale configurato e' utilizzabile."""
    return bool(_configured_channels(preview)) and not _alive_channels(now, preview)


def _all_dead_error():
    """L'eccezione quando nessun canale e' utilizzabile: quota se almeno uno
    e' fuori per la quota del giorno, indisponibile altrimenti."""
    with _quota_lock:
        reasons = {r for _, r in _dead.values()}
    if "quota" in reasons:
        return FishQuotaExhausted("daily free-model requests exhausted until 00:00 UTC")
    return FishUnavailable("no Fish channel available")


def _rpm_try(clock=time.time):
    """Prende un posto nella finestra di 60 s di `rpm_limit()` se c'e'."""
    cap = rpm_limit()
    if cap <= 0:
        return True
    with _rpm_lock:
        ok, _, _, hits = ratelimit.window_check(_rpm_hits, ((60, cap),), clock())
        _rpm_hits[:] = hits
    return ok


def _wait_log_due(kind):
    """True se una segnalazione di tipo `kind` non e' uscita da poco."""
    with _wait_log_lock:
        return ratelimit.throttle_ok(_wait_logged, kind, _LONG_WAIT_S)


def _note_queue(waited_s):
    """Segnala nei log una fila lunga: `waited_s` e' l'attesa del primo."""
    if waited_s < _LONG_WAIT_S or not _wait_log_due("fila"):
        return
    busy = ", ".join(f"{ch} {_gate_for(ch).active()}/{_gate_for(ch).limit() or 'senza tetto'}"
                     for ch in _configured_channels())
    print(f"[fish] fila lunga: {_line.waiting()} chunk in attesa, il primo da {int(waited_s)} s; "
          f"chiamate in volo: {busy}")


@contextlib.contextmanager
def _seat(ticket, sleep, clock):
    """Il canale di una chiamata di un libro, col posto nel processo e sul
    canale tenuti per la durata del blocco. Si assegnano in ordine di arrivo."""
    since = clock()
    with contextlib.ExitStack() as held:
        with _line.turn(ticket):
            _note_queue(clock() - since)
            held.enter_context(slot())
            ch = _take_channel(sleep, on_wait=lambda: _note_queue(clock() - since))
            held.callback(_gate_for(ch).release)
        yield ch


def _take_channel(sleep=time.sleep, clock=time.time, on_wait=None):
    """Sceglie il canale di una chiamata e ne prende il posto (da rilasciare
    in `_channel_gates`): il meno carico fra quelli vivi (a parita' l'ordine
    di `backends()`), OpenRouter solo se il limite al minuto lo consente.
    Aspetta se sono tutti pieni, chiamando `on_wait` a ogni giro. I libri ci
    arrivano uno alla volta da `_seat`."""
    while True:
        alive = _alive_channels()
        if not alive:
            raise _all_dead_error()
        for ch in sorted(alive, key=lambda c: _gate_for(c).active()):
            gate = _gate_for(ch)
            if not gate.acquire(timeout=0):
                continue
            if ch == "openrouter" and not _rpm_try(clock):
                gate.release()
                continue
            return ch
        if on_wait is not None:
            on_wait()
        sleep(0.5)


def _rpm_note(clock=time.time):
    """Conta nella finestra al minuto una chiamata che non fa la fila
    (anteprima): i libri in corso ne tengono conto, lei non li aspetta."""
    with _rpm_lock:
        _rpm_hits.append(clock())


def preflight(n_calls, voice=None):
    """Prima della pre-sintesi: sul canale gratuito le richieste rimaste oggi
    devono bastare per i `n_calls` chunk da fare. FishQuotaExhausted se non
    bastano; un controllo che fallisce non blocca il libro. Drama 3 non ha
    quote."""
    if n_calls <= 0 or is_drama3_voice(voice):
        return
    if _quota_dead():
        raise _all_dead_error()
    # Contano solo le richieste di OpenRouter: l'API diretta non ne dichiara
    # un numero, e con lei viva il libro parte comunque.
    alive = _alive_channels()
    if alive != ["openrouter"] or not _channel_free("openrouter"):
        return
    try:
        left = _transport.openrouter_free_requests_left()
    except _transport.TransportError as e:
        print(f"[fish] richieste del giorno non verificabili: {e}")
        return
    if left is not None and left < n_calls:
        raise FishQuotaExhausted(
            f"daily free-model requests left: {left}, chunks to synthesize: {n_calls}")


# --- sintesi ------------------------------------------------------------------

def prepare_text(text):
    """Testo per il modello: le quadre diventano tonde, altrimenti il loro
    contenuto sarebbe preso per una direzione di regia e taciuto."""
    return (text or "").replace("[", "(").replace("]", ")")


def _timeout_s(text):
    return max(_TIMEOUT_MIN_S, len(text) * _TIMEOUT_S_PER_CHAR)


def _call_openrouter(text, ref, speed, timeout_s, model):
    """(pcm, sample_rate) da OpenRouter; `TransportError` su errore."""
    extra = {
        "input_references": [
            {"type": "input_audio", "input_audio": {"data": ref["data"], "format": ref["format"]}},
        ],
        # L'endpoint dichiara di non addestrare sui dati: la richiesta lo
        # esige. Zero data retention non c'e' (con `zdr` il routing fallisce).
        "provider": {"data_collection": "deny"},
    }
    if ref.get("transcript"):
        extra["input_references"].append({"type": "text", "text": ref["transcript"]})
    if abs(speed - 1.0) > 1e-3:
        extra["speed"] = round(speed, 3)
    out = _transport.openrouter_call(
        final_text=text, voice_name=None, model_key=MODEL_ID, model_id=model,
        timeout_ms=int(timeout_s * 1000), temperature=None, extra=extra)
    return out["pcm"], out.get("sample_rate") or SAMPLE_RATE


def _direct_error(resp):
    """`TransportError` di una risposta non 200 dell'API diretta, coi `kind`
    del trasporto OpenRouter."""
    status = resp.status_code
    try:
        message = str(resp.json().get("message") or "")
    except Exception:
        message = (getattr(resp, "text", "") or "")[:200]
    TE = _transport.TransportError
    code = str(resp.headers.get("x-fish-error-code") or "").lower()
    if status == 429:
        if code != _DIRECT_BUSY_CODE and any(m in message.lower() for m in _DIRECT_DAILY_MARKS):
            return TE(f"Fish quota esaurita: {message}", kind="quota_daily", http_status=status)
        if "concurren" in message.lower():
            code = _DIRECT_BUSY_CODE
        return TE(f"Fish rate limit: {message}", kind="rate_limited", http_status=status,
                  provider_code=code or None,
                  retry_after_sec=_retry.parse_retry_after(resp.headers.get("Retry-After")))
    if status == 402:
        return TE(f"Fish rifiuta per credito (HTTP 402): {message}", kind="backend_down",
                  http_status=status)
    if status in (401, 403, 404):
        return TE(f"Fish rifiuta chiave o modello (HTTP {status}): {message}", kind="fatal",
                  http_status=status)
    if status == 400 and "reference" in message.lower():
        return TE(f"Fish rifiuta il campione: {message}", kind="fatal", http_status=status)
    return TE(f"Fish HTTP {status}: {message}", kind="retryable", http_status=status)


def _too_slow(audio_s, elapsed, first_s=None):
    start = "" if first_s is None else f", il primo dopo {first_s:.0f} s"
    return _transport.TransportError(f"troppo lento: {audio_s:.0f} s di audio in {elapsed:.0f} s{start}",
                                     kind="retryable", provider_code=_TOO_SLOW_CODE)


def _post_watched(data, headers, min_speed, start_s=0, on_pace=None):
    """Come la chiamata di `_post_direct`, ma legge l'audio man mano e la
    chiude se il primo non arriva in `start_s` secondi (mai meno di
    `_FREE_SLOW_GRACE_S`), o se poi resta sotto `min_speed` secondi di audio al
    secondo: chi e' lento si vede in fretta, non alla fine del chunk (otto
    minuti il 30/12/2026). `on_pace(primo_audio_s, passo)`, una volta, quando
    la lettura va svelta da `_PACE_PROOF_S`; un chunk finito prima la chiama
    solo se ha almeno altrettanti secondi d'audio: uno corto sta tutto nello
    scatto iniziale e non prova niente."""
    started, pcm, first = time.monotonic(), bytearray(), None
    start_s = max(_FREE_SLOW_GRACE_S, start_s)

    def _audio_s():
        return len(pcm) / float(SAMPLE_RATE * 2 * CHANNELS)

    try:
        with requests.post(DIRECT_API_URL, data=data, headers=headers, stream=True,
                           timeout=(_FREE_SLOW_GRACE_S, start_s)) as resp:
            if resp.status_code != 200:
                raise _direct_error(resp)
            for block in resp.iter_content(65536):
                pcm += block
                elapsed = time.monotonic() - started
                if first is None:
                    first = elapsed
                # Il ritardo del primo audio non conta come lentezza.
                judged = elapsed - max(_FREE_SLOW_GRACE_S, first + _PACE_LEAD_S)
                if first > start_s or _audio_s() < judged * min_speed:
                    raise _too_slow(_audio_s(), elapsed, first)
                reading = elapsed - first
                if on_pace and reading >= _PACE_PROOF_S and _audio_s() >= reading * min_speed:
                    on_pace(first, _audio_s() / reading)
                    on_pace = None
    except requests.ConnectTimeout:
        raise
    except (requests.Timeout, requests.ConnectionError) as e:
        # Troppo senza audio. A lettura iniziata `requests` lo solleva
        # come ConnectionError: una connessione caduta resta un guasto di rete.
        if not isinstance(e, requests.Timeout) and "timed out" not in str(e).lower():
            raise
        raise _too_slow(_audio_s(), time.monotonic() - started, first) from e
    if on_pace and _audio_s() >= _PACE_PROOF_S:
        pace = _audio_s() / max(1.0, time.monotonic() - started - first)
        if pace >= min_speed:
            on_pace(first, pace)
    return bytes(pcm)


def _post_direct(body, key, model, timeout_s, min_speed=0.0, start_s=0, on_pace=None):
    """Contenuto della risposta 200 dell'API diretta, `TransportError`
    altrimenti. La chiave non compare mai in un messaggio. `min_speed` > 0:
    la chiamata si chiude se l'audio tarda o arriva piu' piano
    (`_post_watched`, con `start_s` e `on_pace`)."""
    import msgpack  # solo su questo canale
    if free_only() and not _model_free(model):
        raise _transport.TransportError(f"modello a pagamento {model} rifiutato (ABM_FISH_FREE_ONLY)",
                                        kind="fatal")
    headers = {"Authorization": f"Bearer {key}", "model": model,
               "Content-Type": "application/msgpack"}
    data = msgpack.packb(body, use_bin_type=True)
    try:
        if min_speed > 0:
            return _post_watched(data, headers, min_speed, start_s, on_pace)
        resp = requests.post(DIRECT_API_URL, data=data, headers=headers, timeout=timeout_s)
    except requests.Timeout as e:
        raise _transport.TransportError("timeout verso Fish", kind="retryable") from e
    except requests.RequestException as e:
        raise _transport.TransportError(f"errore di rete verso Fish: {type(e).__name__}",
                                        kind="retryable") from e
    if resp.status_code != 200:
        raise _direct_error(resp)
    return resp.content


def _prove_free(model, key):
    """Con `free_only()`: lascia passare la chiamata solo se il resoconto
    dell'account prova che `model` e' gratuito. Account non leggibile: vale
    la fine annunciata del gratuito, qualunque cosa dica `ABM_FISH_FREE_UNTIL`."""
    with _proofs_lock:
        book = _proofs.get(model)
        if book is None:
            book = _proofs[model] = fish_billing.ProofBook(
                model, lambda k: _post_direct({"text": "Ciao.", "format": "pcm", "sample_rate": SAMPLE_RATE},
                                              k, model, _TIMEOUT_MIN_S))
    TE = _transport.TransportError
    try:
        book.ensure(key, _direct_keys())
    except fish_billing.NotFree as e:
        raise TE(f"{model} non piu' gratuito: {e}", kind="fatal") from e
    except fish_billing.NotReadable as e:
        if _today() > datetime.date.fromisoformat(FREE_UNTIL_DEFAULT):
            raise TE(f"gratuita' di {model} non verificabile: {e}", kind="fatal") from e
    except fish_billing.UsageError as e:
        raise TE(f"gratuita' di {model} non verificata: {e}", kind="retryable") from e


def _call_direct(text, ref, speed, timeout_s, model, key_index=0):
    """(pcm, sample_rate) dall'API diretta con `model` e la chiave `key_index`;
    `TransportError` su errore."""
    keys = _direct_keys()
    key = keys[key_index] if key_index < len(keys) else ""
    if not key:
        raise _transport.TransportError("canale Fish diretto non configurato "
                                        "(ABM_FISH_API_KEY assente)", kind="fatal")
    body = {"text": text, "format": "pcm", "sample_rate": SAMPLE_RATE,
            "references": [{"audio": base64.b64decode(ref["data"]),
                            "text": ref.get("transcript") or ""}]}
    if abs(speed - 1.0) > 1e-3:
        body["prosody"] = {"speed": round(speed, 3)}
    if free_only():
        _prove_free(model, key)
    # Senza un modello a credito dietro (catalogo, credito finito) si aspetta.
    channel, watched = _direct_channels()[key_index], ()
    if _paid_behind(channel, model):
        # L'anteprima ha meno tempo di quanto aspetterebbe un libro.
        watched = (free_min_speed(), min(timeout_s, _start_patience_s(channel, model)),
                   lambda first, pace: _free_reads_well(channel, model, first, pace))
    started = time.monotonic()
    pcm = _post_direct(body, key, model, timeout_s, *watched)
    if pcm and _model_free(model):
        fish_free_watch.note(key, model, _utf8_len(text), started)
    return pcm, SAMPLE_RATE


def _selfhosted_error(resp):
    """`TransportError` di una risposta non 200 del server Drama 3 (o
    dell'inoltro della console): 503 e 429 si aspettano senza consumare
    tentativi (pod in avvio o saturo), 410 (la console non accende piu' un
    pod), chiave e campione rifiutati sono fatali, il resto si ritenta."""
    status = resp.status_code
    message = (getattr(resp, "text", "") or "")[:200]
    TE = _transport.TransportError
    if status in (429, 502, 503, 504):
        return TE(f"Drama 3 non pronto (HTTP {status}): {message}", kind="rate_limited",
                  http_status=status,
                  retry_after_sec=_retry.parse_retry_after(resp.headers.get("Retry-After")) or 20)
    if status == 410:
        # La console non accendera' un pod per questo libro: inutile aspettare.
        return TE(f"Drama 3 non disponibile: {message}", kind="fatal", http_status=status)
    if status in (401, 403, 404):
        return TE(f"Drama 3 rifiuta token o percorso (HTTP {status}): {message}", kind="fatal",
                  http_status=status)
    if status == 400 and "reference" in message.lower():
        return TE(f"Drama 3 rifiuta il campione: {message}", kind="fatal", http_status=status)
    return TE(f"Drama 3 HTTP {status}: {message}", kind="retryable", http_status=status)


def _wav_pcm(content):
    """(pcm s16le mono, sample_rate) da una risposta WAV; TransportError
    ritentabile se non lo e'."""
    import io
    import wave
    try:
        with wave.open(io.BytesIO(content)) as w:
            if w.getsampwidth() != 2 or w.getnchannels() != 1:
                raise ValueError(f"{w.getnchannels()} canali a {8 * w.getsampwidth()} bit")
            return w.readframes(w.getnframes()), w.getframerate()
    except (wave.Error, EOFError, ValueError) as e:
        raise _transport.TransportError(f"Drama 3: risposta non WAV mono 16 bit ({e})",
                                        kind="retryable") from e


def _call_selfhosted(text, ref, timeout_s, post=None):
    """(pcm, sample_rate) dal server Drama 3 in proprio; `TransportError` su
    errore, sempre a velocita' normale (`_native_speed`). `post(corpo,
    timeout)` sostituisce la chiamata HTTP all'URL configurato (pod
    d'emergenza). Il token, se c'e', non compare mai in un messaggio."""
    url = selfhosted_url()
    if not url and post is None:
        raise _transport.TransportError("canale Drama 3 non configurato "
                                        "(ABM_FISH_SELFHOSTED_URL assente)", kind="fatal")
    body = {"input": text, "response_format": "wav",
            "references": [{"data": ref["data"], "media_type": f"audio/{ref['format']}",
                            "text": ref.get("transcript") or ""}]}
    headers = {"Content-Type": "application/json"}
    token = _selfhosted_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        resp = (post(body, timeout_s) if post is not None else
                requests.post(f"{url}/v1/audio/speech", json=body, headers=headers, timeout=timeout_s))
    except requests.Timeout as e:
        raise _transport.TransportError("timeout verso Drama 3", kind="retryable") from e
    except requests.RequestException as e:
        raise _transport.TransportError(f"errore di rete verso Drama 3: {type(e).__name__}",
                                        kind="retryable") from e
    if resp.status_code != 200:
        raise _selfhosted_error(resp)
    return _wav_pcm(resp.content)


# Un backend: (testo, riferimento, velocita', timeout, modello) -> (pcm,
# sample_rate), `gemini_transport.TransportError` sugli errori (stessi `kind`).
_BACKEND_CALLS = {"openrouter": _call_openrouter, "fish": _call_direct}


def _backend_call(channel):
    """La funzione del canale: le chiavi dirette in piu' usano `_call_direct`
    con il loro indice."""
    fn = _BACKEND_CALLS.get(channel)
    if fn is not None:
        return fn
    idx = _direct_index(channel)
    return lambda text, ref, speed, timeout_s, model: _call_direct(
        text, ref, speed, timeout_s, model, key_index=idx)


def _check_duration(n_chars, n_bytes, drama=False):
    """Messaggio d'errore se la durata non torna coi caratteri, None se va.
    Drama 3 ha soglie sue e il tetto dei token del server."""
    seconds = n_bytes / float(SAMPLE_RATE * 2 * CHANNELS)
    max_cps, min_cps = ((_DRAMA3_MAX_CHARS_PER_SEC, _DRAMA3_MIN_CHARS_PER_SEC) if drama
                        else (_MAX_CHARS_PER_SEC, _MIN_CHARS_PER_SEC))
    if n_chars >= _MIN_CHARS_FOR_CHECK and seconds < n_chars / max_cps:
        return f"audio troppo corto: {seconds:.1f} s per {n_chars} caratteri"
    if seconds > n_chars / min_cps + _RUNAWAY_GRACE_S:
        return f"audio troppo lungo: {seconds:.1f} s per {n_chars} caratteri"
    if drama and seconds >= _DRAMA3_TOKEN_CAP_S:
        return f"audio al tetto dei token del server ({seconds:.1f} s): chunk troncato"
    return None


def _resample(pcm, rate, output_path):
    """Porta il PCM a `SAMPLE_RATE` se il provider ne ha mandato un altro."""
    with ffmpeg_tools.temp_wav(suffix=".pcm") as src:
        with open(src, "wb") as fh:
            fh.write(pcm)
        if not ffmpeg_tools.pcm_transcode(src, output_path, out_rate=SAMPLE_RATE, in_rate=rate,
                                          tag="fish resample"):
            raise _FishRetry(f"ricampionamento da {rate} Hz fallito")
    with open(output_path, "rb") as fh:
        return fh.read()


def synthesize(text, voice_id, output_path, emotion=None, rate="+0%", max_attempts=None,
               sleep=None, clock=None, preview=False, drama_post=None, bail=None):
    """Sintetizza `text` con la voce `voice_id` e scrive il PCM in `output_path`.

    Ritorna dict success/bytes_written/sample_rate/channels/billable_chars/
    voice_name/channel/model/usage. `emotion` e' ignorata; `rate` ("+10%")
    diventa la velocita' nativa del modello (0,5-2,0), o uno stiramento del PCM
    sul modello gratuito, che non ce l'ha (se ffmpeg fallisce il chunk resta a
    velocita' normale). `usage` conta per
    modello TUTTE le chiamate servite per il chunk, anche quelle con l'audio
    scartato (`_note_usage`); sugli errori e' l'attributo `usage`
    dell'eccezione, se qualcosa e' stato servito.

    Con un modello a credito dietro quello gratuito (`direct_models`), un
    errore, un timeout, una lettura troppo lenta (`free_min_speed`) o una
    risposta senza audio del gratuito rifanno il chunk
    su quello a credito senza consumare tentativi; un audio di durata
    implausibile lo si rifa' una volta sul gratuito (il modello e' lo stesso).

    Limiti separati: `max_attempts` errori del chunk (rete, 5xx, audio
    vuoto o implausibile), `limited_wait_s()` di 429 al minuto, che non
    consuma tentativi. `preview=True` (anteprima contestuale): niente fila
    sui posti dei libri ne' sul limite al minuto, timeout di
    `preview_timeout_sec()`, modelli di `ABM_FISH_PREVIEW_MODEL`, un 429 e' un
    fallimento immediato.

    Solo per `fish_emergency`: `drama_post` legge il testo (al piu'
    `DRAMA3_CHUNK_CHARS`) su Drama 3 con la voce di S3 Pro. `bail()` vero (canali
    dichiarati fuori uso, libro annullato) prima
    di un tentativo ferma il chunk con FishUnavailable. Raises
    FishUnavailable (chiave, modello o voce
    assenti, quota del giorno, limite che non si sblocca), FishFatalError
    (contenuto rifiutato), RuntimeError a tentativi esauriti.
    """
    drama = is_drama3_voice(voice_id) or drama_post is not None
    # Coi libri solo sul pod l'anteprima ha comunque i suoi canali.
    ready = _configured_channels(True) and voices() if preview and not drama else is_available(voice_id)
    if drama_post is None and not ready:
        raise FishUnavailable("Fish Drama 3 not available (check ABM_FISH_SELFHOSTED_URL and catalog)"
                              if drama else "Fish S3 not available "
                              "(check ABM_OPENROUTER_API_KEY / ABM_FISH_API_KEY, "
                              "ABM_FISH_DIRECT_MODEL / ABM_FISH_FREE_UNTIL and catalog)")
    try:
        rec = voice_record(voice_id)
    except ValueError as e:
        raise FishVoiceUnavailable(f"Fish voice not available: {e}") from e
    if not drama and _quota_dead(preview=preview):
        raise _all_dead_error()
    try:
        ref = reference_for(rec, "wav") if drama else reference_for(rec)
    except (OSError, ValueError) as e:
        # Campione sparito o fuori dal catalogo: ogni chunk fallirebbe uguale.
        raise FishVoiceUnavailable(f"Fish voice sample not available: {e}") from e
    prepared = prepare_text(text)
    # La velocita' scelta dal proprietario della voce campionata si somma a
    # quella del libro, come in VoxCPM (`voxcpm_tts.passo_di_voce`).
    speed = min(2.0, max(0.5, rate_speed_factor(rate) * float(rec.get("speed") or 1.0)))
    tries = max_attempts or attempts()
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    seen = {"errors": 0, "limited_since": None, "skip_free": False}
    # Un numero per chunk, non per tentativo: chi riprova non riparte dal fondo.
    ticket = _line.ticket()
    usage = {}
    started = clock()

    def _left():
        """Secondi che restano all'anteprima."""
        return preview_timeout_sec() - int(clock() - started)

    def _pick_model(ch):
        """Modello della chiamata: il primo vivo, quello a credito se il chunk
        viene da un guasto del gratuito."""
        models = _alive_models(ch, preview=preview) or _channel_models(ch, preview=preview)
        if not models:
            raise FishUnavailable("no Fish model available")
        return (seen["skip_free"] and _paid_behind(ch, models[0], preview)) or models[0]

    def _chunk_error(detail):
        seen["errors"] += 1
        if seen["errors"] >= tries:
            return RuntimeError(f"Fish synthesis failed after {tries} attempts: {detail}")
        return _FishRetry(detail)

    def _transport_error(e, detail=""):
        """`_chunk_error` di un errore di trasporto: a tentativi esauriti dice
        che e' il servizio a mancare, non il testo a essere rifiutato."""
        exc = _chunk_error(detail or str(e))
        exc.outage = e.http_status != 400
        return exc

    def _unavailable(e):
        """Rifiuto permanente: un 400 riguarda il campione, il resto tutti."""
        return (FishVoiceUnavailable if e.http_status == 400 else FishUnavailable)(str(e))

    def _limited(e):
        if preview:
            return _transport_error(e, f"rate limited: {e}")
        if seen["limited_since"] is None:
            seen["limited_since"] = clock()
        elapsed = clock() - seen["limited_since"]
        if elapsed > limited_wait_s():
            return FishUnavailable(f"Fish rate limited for {int(elapsed)} s: {e}")
        wait_s = e.retry_after_sec or 20
        if _wait_log_due("limite"):
            print(f"[fish] limite di chiamate, chunk fermo da {int(elapsed)} s, riprovo fra {wait_s} s: {e}")
        return _FishLimited(str(e), wait_s)

    def _check_bail():
        if bail is not None and bail():
            raise FishUnavailable("chunk no longer needed (book cancelled or channels declared down)")

    def _call(where):
        if drama:
            # Canale suo: niente quote ne' limite al minuto, i posti del server.
            where["ch"] = where["model"] = DRAMA3_CHANNEL
            if preview:
                return _call_selfhosted(prepared, ref, preview_timeout_sec())
            with _drama3_gate.slot(what="Drama 3 slot"):
                return _call_selfhosted(prepared, ref, _DRAMA3_TIMEOUT_S, drama_post)
        if preview:
            # Niente fila: il canale vivo meno carico, contato nel limite al minuto.
            alive = _alive_channels(preview=True)
            if not alive:
                raise _all_dead_error()
            where["ch"] = ch = min(alive, key=lambda c: _gate_for(c).active())
            if ch == "openrouter":
                _rpm_note()
            model = _pick_model(ch)
            where.update(model=model, since=time.time())
            left = _left()
            if _paid_behind(ch, model, preview):
                left -= left // _PREVIEW_PAID_SHARE
            return _backend_call(ch)(prepared, ref, _native_speed(model, speed),
                                     max(1, min(_timeout_s(prepared), left)), model)
        with _seat(ticket, sleep, clock) as ch:
            # La fila puo' durare ore: chi non serve piu' lascia il posto.
            _check_bail()
            where["ch"] = ch
            with _probing(ch, _pick_model(ch)) as model:
                where.update(model=model, since=time.time())
                return _backend_call(ch)(prepared, ref, _native_speed(model, speed),
                                         _timeout_s(prepared), model)

    def _switch_or(e, exc, until, reason, ch, model):
        """Il canale `ch` e' fuori fino a `until`: un altro vivo rifa' il
        chunk subito (`_FishSwitch`), altrimenti `exc`. L'anteprima mette in
        pausa solo il suo modello: la catena dei libri puo' averne altri."""
        if preview:
            _mark_dead(f"{ch}/{model}", time.time() + free_pause_s(), "down")
        else:
            _mark_dead(ch, until, reason)
        if _alive_channels(preview=preview):
            print(f"[fish] canale {ch} fuori ({reason}), passo a un altro: {e}")
            return _FishSwitch(str(e))
        return exc

    def _to_paid(ch, model, detail, pause_s=0):
        """Il gratuito ha fallito e dietro c'e' il modello a credito: conta il
        guasto e ritorna l'eccezione che ci ripassa il chunk; None se il
        passaggio non c'e' o all'anteprima non resta tempo."""
        paid = _paid_behind(ch, model, preview)
        if paid is None:
            return None
        _note_free_failure(ch, model, pause_s)
        if preview and _left() < _PREVIEW_MIN_LEFT_S:
            return None
        seen["skip_free"] = True
        print(f"[fish] {model} non ha letto il chunk, passo a {paid}: {detail}")
        return _FishSwitch(detail)

    def _free_error(e, ch, model, since):
        """`_to_paid` per un errore di trasporto. Restano fuori quelli che il
        modello a credito darebbe uguali: troppe chiamate insieme (l'account e'
        lo stesso), chiave rifiutata, campione rifiutato."""
        if e.kind == "content_rejected" or e.http_status in (400, 401) \
                or e.provider_code == _DIRECT_BUSY_CODE:
            return None
        slow = e.provider_code == _TOO_SLOW_CODE
        if slow and _good_since(ch, model, since):
            # Un altro chunk, intanto, legge bene: a credito va solo questo.
            return _to_paid(ch, model, str(e))
        return _to_paid(ch, model, str(e), pause_s=free_slow_pause_s() if slow
                        else free_pause_s() if e.kind != "retryable" else 0)

    def _paid_error(e, ch, model):
        """Modello a credito rifiutato (credito finito, modello assente) con
        uno gratuito in fila: fuori per un po', il chunk torna al gratuito
        consumando un tentativo. None se non e' questo il caso."""
        free = [m for m in _channel_models(ch, preview=preview) if _model_free(m)]
        if _model_free(model) or not free or e.kind not in ("backend_down", "fatal") \
                or e.http_status in (400, 401):
            return None
        _mark_dead(f"{ch}/{model}", time.time() + channel_cooldown_s(), "down")
        _resume_free(ch)
        print(f"[fish] {model} fuori per {channel_cooldown_s()} s, resta {free[0]}: {e}")
        return _transport_error(e)

    def _once(_attempt):
        where = {}
        _check_bail()
        try:
            pcm, sr = _call(where)
        except _transport.TransportError as e:
            ch = where.get("ch", backend())
            if not drama:
                other = (_free_error(e, ch, where["model"], where["since"])
                         or _paid_error(e, ch, where["model"]))
                seen["skip_free"] = isinstance(other, _FishSwitch)
                if other is not None:
                    raise other from e
            if drama:
                if e.kind == "rate_limited":
                    raise _limited(e) from e
                if e.kind in ("backend_down", "fatal"):
                    raise _unavailable(e) from e
                raise _transport_error(e) from e
            if e.kind == "quota_daily":
                raise _switch_or(e, FishQuotaExhausted(str(e)), _next_utc_midnight(time.time()),
                                 "quota", ch, where["model"]) from e
            if e.kind in ("backend_down", "fatal"):
                others = [c for c in _alive_channels(preview=preview) if c != ch]
                if not others:
                    raise _unavailable(e) from e
                raise _switch_or(e, _unavailable(e), time.time() + channel_cooldown_s(),
                                 "down", ch, where["model"]) from e
            if e.kind == "content_rejected":
                raise FishFatalError(str(e)) from e
            if e.kind == "rate_limited":
                raise _limited(e) from e
            raise _transport_error(e) from e
        ch, model = where["ch"], where["model"]
        seen["limited_since"] = None
        seen["skip_free"] = False
        _note_usage(usage, model, prepared)
        if not pcm:
            raise _to_paid(ch, model, "risposta senza audio") or _chunk_error("risposta senza audio")
        _free_ok(ch, model)
        if sr != SAMPLE_RATE:
            pcm = _resample(pcm, sr, output_path)
        problem = _check_duration(len(prepared), len(pcm), drama=drama)
        if problem:
            # Il modello e' lo stesso: prima si rifa' sul gratuito, dal secondo
            # audio fuori misura in poi si prova quello a credito.
            seen["skip_free"] = seen["errors"] >= 1
            raise _chunk_error(problem)
        with open(output_path, "wb") as fh:
            fh.write(pcm)
        n_bytes = len(pcm)
        if _native_speed(model, speed) != speed and ffmpeg_tools.pcm_apply_tempo(
                output_path, speed, SAMPLE_RATE, tag="fish speed"):
            # La durata dell'audio (marker, audit) si legge dai byte scritti.
            n_bytes = os.path.getsize(output_path)
        return {
            "success": True,
            "bytes_written": n_bytes,
            "sample_rate": SAMPLE_RATE,
            "channels": CHANNELS,
            "billable_chars": len(prepared),
            "voice_name": rec["name"],
            "channel": ch,
            "model": model,
            "usage": usage,
        }

    def _wait(_attempt, e):
        if isinstance(e, _FishSwitch):
            return 0
        if isinstance(e, _FishLimited):
            return e.wait_s
        return _retry.backoff(max(0, seen["errors"] - 1), base=5.0, cap=60.0)

    # I limiti veri li tiene `_once`; questo e' solo un tetto alle iterazioni.
    calls = tries + limited_wait_s() // 5 + 1
    try:
        return _retry.retry_call(
            _once, attempts=calls, is_retryable=lambda e: isinstance(e, (_FishRetry, _FishLimited)),
            wait=_wait, sleep=sleep)
    except Exception as e:
        if isinstance(e, _FishLimited):
            exc = FishUnavailable(f"Fish rate limited: {e}")
        elif isinstance(e, _FishRetry):
            exc = RuntimeError(f"Fish synthesis failed after {tries} attempts: {e}")
        else:
            exc = e
        if usage:
            exc.usage = usage
        if exc is e:
            raise
        raise exc from e


def preview_error(exc, can_generate=False):
    """(payload, status HTTP) di un'anteprima fallita. Testi senza provider,
    con i `code` che il client gia' distingue per le altre voci PREMIUM.
    `preview_unavailable`: nessun modello delle anteprime risponde;
    `can_generate` dice se la generazione del libro ha ancora un ripiego."""
    if isinstance(exc, TimeoutError) or getattr(exc, "outage", False):
        return {"error": ("Il servizio di anteprima non e` disponibile in questo momento. "
                          + ("Puoi comunque provare ad avviare la generazione." if can_generate
                             else "Riprova piu` tardi o seleziona un modello differente.")),
                "code": "preview_unavailable", "can_generate": bool(can_generate)}, 503
    if isinstance(exc, FishUnavailable):
        return {"error": ("Il modello voci PREMIUM non e` disponibile in questo momento. "
                          "Riprova piu` tardi o seleziona un modello differente."),
                "code": "unavailable"}, 503
    return {"error": ("Il servizio voci non ha prodotto audio. Riprova tra "
                      "qualche secondo o scegli un'altra voce."),
            "code": "tts_failed"}, 502
