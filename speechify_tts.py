"""Speechify Simba 3.5 TTS — engine PREMIUM multilingua.

Modello unico `simba-3.5` (dal 01/12/2026; prima `simba-3.2`, solo inglese).
Config via env: `ABM_SPEECHIFY_*` per il servizio (chiave, concorrenza,
chunk, soglia), `ABM_SIMBA35_*` per il modello (interruttore, tariffa, costo).
Catalogo voci da `speechify_voices.json` (`build_catalog` lo ricava dalla
`GET /v1/voices`), listino a tariffa per carattere come VoxCPM, gate di
concorrenza globale (limite abbonamento).

Anti-import-circolare: nessun import di audiobook_app.
"""

import base64
import io
import os
import re
import threading
import wave

from env_utils import env_bool as _b, env_float as _f, env_int as _i, env_str
import fileio
from i18n import norm_lang as _norm_lang
import pricing_common as _pricing
import retry_util as _retry
from slot_gate import SlotGate

# Interruttore per modello (ABM_SIMBA35_ENABLE, default abilitato).
# voice_utils e' modulo foglia: nessun rischio di import circolare.
from voice_utils import premium_model_enabled as _premium_model_enabled
from voice_utils import (SPEECHIFY_VOICE_PREFIX, is_speechify_voice as _is_speechify_voice,
                         parse_rate_pct as _parse_rate_pct)

# === Gate di concorrenza globale (limite abbonamento) =======================
# Un permesso per chiamata API. Ogni synthesize acquisisce/rilascia uno slot;
# l'invariante `active <= max_concurrency()` vale su tutti i job/client del
# processo. max_concurrency() e' riletto a ogni acquire (reload runtime).

_gate = SlotGate(lambda: max_concurrency())


def _reset_gate_for_test():
    """Reset dello stato del gate (solo test)."""
    _gate.reset()


def acquire_slot(timeout=None):
    """Acquisisce un permesso globale, bloccando finche' `active < N`.

    Returns True se acquisito, False su timeout. timeout=None => attesa
    indefinita (admission gating trasparente).
    """
    return _gate.acquire(timeout=timeout)


def release_slot():
    """Rilascia un permesso globale e sveglia un eventuale waiter."""
    _gate.release()


def active_slots():
    return _gate.active()


def free_slots():
    return _gate.free()


def slot(timeout=None):
    """Context manager: acquisisce uno slot per la durata del blocco."""
    return _gate.slot(timeout=timeout, what="Speechify concurrency slot")


MODEL_ID = "simba-3.5"
MODEL_LABEL = "Speechify.AI Simba 3.5"

# Accettate (HTTP 200) dall'API ma senza effetto da Simba 3: la prova del
# 01/12/2026 ha dato audio identico byte per byte con e senza il tag.
EMOTIONS = [
    "angry", "cheerful", "sad", "terrified", "relaxed", "fearful",
    "surprised", "calm", "assertive", "energetic", "warm", "direct", "bright",
]

# === Catalogo voci ===========================================================
# Le 48 lingue di simba-3.5, con i codici di `i18n.norm_lang` dei locali delle
# voci Speechify ('nb' per il norvegese, 'fil' per il tagalog).
SUPPORTED_LANGS = frozenset((
    "ar be bn bs my ca zh hr cs da nl en fi fr ka de el gu he hi hu id it ja "
    "kk ko la ms mr nb fa pl pt ro ru sr sk sl es sv fil ta te th tr uk ur vi").split())
# Una lingua entra nel catalogo solo con almeno 2 voci femminili e 2 maschili,
# e ne espone al massimo 6 per genere (decisione 01/12/2026).
CATALOG_MIN_PER_GENDER = 2
CATALOG_MAX_PER_GENDER = 6
_GENDERS = {"female": "Female", "male": "Male"}
# L'id finisce dentro `speechify:<modello>:<id>`: niente ':' ne' spazi.
_VOICE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_CATALOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "speechify_voices.json")
_catalog_lock = threading.Lock()
_catalog_cache = (None, None, (), {})  # path, mtime, voci, indice per id


def catalog_path():
    return _CATALOG_FILE


# Gruppi di tag che descrivono il carattere della voce (timbre:soft,
# style:gentle, ...): sono le indicazioni che aiutano l'utente a scegliere.
# Lo stile, piu' raro e piu' parlante, viene prima del timbro.
_DESCRIPTOR_TAGS = ("timbre:", "style:")
# Al massimo due tratti accanto al nome della voce (es. «Léa · elegante,
# morbida»): oltre diventa una riga illeggibile nella combo.
CATALOG_MAX_TRAITS = 2
_TRAIT_RE = re.compile(r"^[a-z][a-z-]{0,31}$")


def _traits(voice):
    """Tratti della voce dai tag API: stili poi timbri, in ordine alfabetico
    dentro il gruppo (il catalogo rigenerato non cambia per l'ordine dei tag),
    al massimo `CATALOG_MAX_TRAITS`."""
    tags = voice.get("tags") or []
    out = []
    for prefix in ("style:", "timbre:"):
        for value in sorted(t[len(prefix):] for t in tags
                            if isinstance(t, str) and t.startswith(prefix)):
            if _TRAIT_RE.match(value) and value not in out:
                out.append(value)
    return out[:CATALOG_MAX_TRAITS]


def _rank(voice):
    """Ordine di scelta dentro un genere: prima le voci descritte (timbro e
    stile, poi uno dei due; decisione 01/12/2026), poi la scelta dello staff
    Speechify per il locale, poi le voci etichettate per audiolibri, poi
    l'id."""
    tags = set(voice.get("tags") or [])
    descr_rank = 2 - sum(1 for p in _DESCRIPTOR_TAGS if any(t.startswith(p) for t in tags))
    tag_rank = (0 if "use-case:audiobook-long-form" in tags
                else 1 if "use-case:audiobook" in tags else 2)
    return (descr_rank, voice.get("staff_pick_rank") or 999, tag_rank, voice.get("id") or "")


def _name_from_id(voice_id):
    """'harper_32' -> 'Harper', 'benedetta-agent' -> 'Benedetta'."""
    base = re.sub(r"(_\d+|-agent)$", "", voice_id or "")
    return base.replace("_", " ").replace("-", " ").strip().title()


def build_catalog(raw_voices, generated=""):
    """Catalogo da `GET /v1/voices` (lista di voci dell'API): solo voci
    condivise su `MODEL_ID`, lingue di `SUPPORTED_LANGS` con almeno
    `CATALOG_MIN_PER_GENDER` voci per genere, al massimo
    `CATALOG_MAX_PER_GENDER` per genere scelte con `_rank`."""
    by_lang = {}
    for v in raw_voices or []:
        if not isinstance(v, dict) or v.get("type") == "personal":
            continue
        if not any(isinstance(m, dict) and m.get("name") == MODEL_ID for m in v.get("models") or []):
            continue
        gender = _GENDERS.get(str(v.get("gender") or "").lower())
        lang = _norm_lang(v.get("locale") or "")
        if gender and lang in SUPPORTED_LANGS and _VOICE_ID_RE.match(str(v.get("id") or "")):
            by_lang.setdefault(lang, {}).setdefault(gender, []).append(v)
    out = []
    for lang in sorted(by_lang):
        groups = by_lang[lang]
        if any(len(groups.get(g, ())) < CATALOG_MIN_PER_GENDER for g in _GENDERS.values()):
            continue
        for gender in _GENDERS.values():
            for v in sorted(groups[gender], key=_rank)[:CATALOG_MAX_PER_GENDER]:
                rec = {"id": v["id"],
                       "name": (v.get("display_name") or "").strip() or _name_from_id(v["id"]),
                       "locale": v["locale"], "lang": lang, "gender": gender}
                traits = _traits(v)
                if traits:
                    rec["traits"] = traits
                out.append(rec)
    return {"model": MODEL_ID, "generated": generated, "voices": out}


def _valid_record(rec):
    traits = rec.get("traits", []) if isinstance(rec, dict) else None
    return (isinstance(rec, dict) and bool(_VOICE_ID_RE.match(str(rec.get("id") or "")))
            and rec.get("gender") in _GENDERS.values() and bool(rec.get("locale"))
            and bool(rec.get("lang")) and bool(rec.get("name"))
            and isinstance(traits, list) and len(traits) <= CATALOG_MAX_TRAITS
            and all(isinstance(t, str) and _TRAIT_RE.match(t) for t in traits))


def _catalog():
    """(voci, indice per id) da `catalog_path()`, riletti se il file cambia."""
    global _catalog_cache
    path = catalog_path()
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = None
    with _catalog_lock:
        if _catalog_cache[:2] != (path, mtime):
            data = fileio.load_json(path, {}, on_error=lambda e: print(
                f"[speechify_tts] catalogo voci non leggibile ({path}): {e}"))
            recs = tuple(r for r in data.get("voices") or [] if _valid_record(r))
            _catalog_cache = (path, mtime, recs, {r["id"]: r for r in recs})
        return _catalog_cache[2], _catalog_cache[3]


def voices():
    """Le voci del catalogo: dict con id, name, locale, lang, gender e,
    se Speechify li dichiara, traits (stile e timbro)."""
    return _catalog()[0]


def _voice_name(voice):
    """Id Speechify da un voice id ABM ('speechify:simba-3.5:harper_32') o
    gia' nudo ('harper_32')."""
    return str(voice or "").rsplit(":", 1)[-1]


def _record(voice):
    return _catalog()[1].get(_voice_name(voice))


API_BASE = "https://api.speechify.ai"
SPEECH_ENDPOINT = "/v1/audio/speech"   # non-streaming: JSON con audio_data base64
STREAM_ENDPOINT = "/v1/audio/stream"   # streaming: corpo audio grezzo (no JSON)

# Limite hard dell'endpoint: 2000 caratteri parlati per richiesta, altrimenti
# HTTP 400 validation_failed (prova 01/12/2026: 400 a 2100 caratteri cinesi).
# Dal 09/10/2026 i tag SSML non contano piu'.
ENDPOINT_MAX_INPUT_CHARS = 2000
# Riserva nata quando i tag di build_ssml contavano (<speak> + <prosody
# rate="..."> + <speechify:style emotion="...">, ~102 char): resta come
# margine. Il testo del chunk non deve mai eccedere ENDPOINT - riserva.
_SSML_OVERHEAD_RESERVE = 150
# Cap massimo di sicurezza sul testo: garantisce input SSML < 2000 anche con i
# tag peggiori. E' anche il tetto a cui viene clampato l'override via env.
SAFE_MAX_CHUNK_CHARS = ENDPOINT_MAX_INPUT_CHARS - _SSML_OVERHEAD_RESERVE  # 1850
# Default del cap testo/chunk (override via ABM_SPEECHIFY_CHUNK_CHARS).
CHUNK_MAX_CHARS = 1800  # cap sotto il limite ~2000 char/richiesta dell'endpoint
_CHUNK_MIN_CHARS = 200  # floor: sotto questo il TTS perde contesto/qualita'
# Tetto per lingua: il limite dell'endpoint e' in caratteri, ma un ideogramma
# dura molto piu' di una lettera latina (prova 01/12/2026: zh 4,9 car/s, ja
# 6,7, ko 7,1, latine ~18). A 1800 caratteri un chunk cinese era 6 minuti di
# audio, 34 MB di WAV e 31 s di risposta; questi tetti lo riportano ai ~95 s
# di un chunk latino. Override: ABM_SPEECHIFY_CHUNK_CHARS_<LANG>.
_CHUNK_CHARS_BY_LANG = {"zh": 500, "ja": 650, "ko": 700}


def api_key():
    return env_str("ABM_SPEECHIFY_API_KEY")


def rate_eur_per_mchar():
    """Tariffa di listino all'utente, EUR per milione di caratteri: decisione
    commerciale scollegata dal costo, come per VoxCPM. 0 = non configurata,
    e il motore non compare (`is_available`)."""
    return max(0.0, _f("ABM_SIMBA35_RATE_EUR_PER_MCHAR", 0.0))


def cost_usd_per_mchar():
    """Costo Speechify per milione di caratteri fatturati: listino Starter di
    simba-3.5 dal 22/11/2026. Alimenta solo audit e margine, mai il prezzo."""
    return max(0.0, _f("ABM_SIMBA35_COST_USD_PER_MCHAR", 15.0))


def is_available():
    """True sse chiave API, tariffa di listino e catalogo voci ci sono tutti:
    un libro a prezzo non deciso e' peggio di un motore non offerto."""
    return bool(api_key()) and rate_eur_per_mchar() > 0 and bool(voices())


def max_concurrency():
    """Concorrenza API globale (limite abbonamento). Floor a 1."""
    return max(1, _i("ABM_SPEECHIFY_MAX_CONCURRENCY", 3))


def per_job_concurrency():
    """Chiamate API simultanee per singolo job. Floor a 1."""
    return max(1, _i("ABM_SPEECHIFY_PER_JOB_CONCURRENCY", 1))


def free_threshold_eur():
    return _f("ABM_SPEECHIFY_FREE_THRESHOLD_EUR", 0.50)


def use_stream_api():
    """True se usare l'endpoint di streaming (STREAM_ENDPOINT) invece del
    non-streaming (SPEECH_ENDPOINT). Override via ABM_SPEECHIFY_USE_STREAM.

    Default False (endpoint /v1/audio/speech, comportamento storico). Con lo
    streaming il corpo della risposta e' audio grezzo (nessun wrapper JSON /
    base64): synthesize richiede comunque audio_format=wav e ne estrae il PCM.
    """
    return _b("ABM_SPEECHIFY_USE_STREAM", False)


def chunk_max_chars(language=None, voice_id=None):
    """Cap caratteri/chunk sul testo per la lingua letta: quella della voce
    se `voice_id` e' nel catalogo, altrimenti `language` (del libro).

    Precedenza: ABM_SPEECHIFY_CHUNK_CHARS_<LANG>, poi `_CHUNK_CHARS_BY_LANG`,
    poi ABM_SPEECHIFY_CHUNK_CHARS, poi CHUNK_MAX_CHARS. Clampato a
    [_CHUNK_MIN_CHARS, SAFE_MAX_CHUNK_CHARS]: il tetto tiene il testo sotto il
    limite hard di ENDPOINT_MAX_INPUT_CHARS (2000) dell'endpoint, evitando
    l'HTTP 400 che silenzierebbe il chunk.
    """
    lang = voice_language(voice_id) or _norm_lang(language)
    val = _i(f"ABM_SPEECHIFY_CHUNK_CHARS_{lang.upper()}", 0) if lang else 0
    if val <= 0:
        val = _CHUNK_CHARS_BY_LANG.get(lang) or _i("ABM_SPEECHIFY_CHUNK_CHARS", CHUNK_MAX_CHARS)
    return max(_CHUNK_MIN_CHARS, min(SAFE_MAX_CHUNK_CHARS, val))


# Cambio condiviso con Gemini (stessa env per non divergere sui prezzi).
usd_eur_rate = _pricing.usd_eur_rate


def voice_locale(voice):
    """Locale della voce ('it-IT'), da id ABM o nudo; None se ignota."""
    rec = _record(voice)
    return rec["locale"] if rec else None


def voice_language(voice):
    """Lingua a due lettere della voce ('it'), "" se ignota."""
    rec = _record(voice)
    return rec["lang"] if rec else ""


def _gender_icon(gender):
    return "♀" if gender == "Female" else "♂"  # ♀ / ♂


def display_name(voice):
    """Nome per l'UI dal catalogo ('Benedetta' per benedetta-agent); per una
    voce uscita dal catalogo, ricavato dall'id. Il modello e' gia' indicato
    dal selettore Modello, quindi il nome voce non lo ripete."""
    rec = _record(voice)
    return rec["name"] if rec else _name_from_id(_voice_name(voice))


def model_enabled():
    """True se il modello Speechify e' abilitato (ABM_SIMBA35_ENABLE).

    Default abilitato: serve un valore esplicitamente falso per spegnerlo.
    Il gate vale su catalogo e ingressi HTTP; la sintesi dei job gia' avviati
    o in recovery non ne risente.
    """
    return _premium_model_enabled(MODEL_ID)


def get_voices(ui_lang="en"):
    """Catalogo voci per l'UI, per lingua del catalogo.

    Returns: {"it": [voice_entry, ...], ...} — Female prima, poi Male
    (coerente col combo Edge). Ogni entry porta id
    `speechify:simba-3.5:<voiceId>` e la locale della voce (l'accento).
    Vuoto ({}) se il modello e' spento via ABM_SIMBA35_ENABLE=false.
    """
    if not model_enabled():
        return {}
    out = {}
    for v in sorted(voices(), key=lambda r: (r["lang"], 0 if r["gender"] == "Female" else 1,
                                             r["name"].lower(), r["id"])):
        out.setdefault(v["lang"], []).append({
            "id": f"{SPEECHIFY_VOICE_PREFIX}{MODEL_ID}:{v['id']}",
            "name": v["name"],
            "locale": v["locale"],
            "engine": "speechify",
            "model_key": MODEL_ID,
            "model_label": MODEL_LABEL,
            "gender": v["gender"],
            "gender_icon": _gender_icon(v["gender"]),
            # Chiavi inglesi (soft, gentle, ...): la SPA le traduce con
            # `trait_<chiave>` e ripiega sulla chiave stessa.
            "traits": list(v.get("traits") or []),
        })
    return out


def parse_voice_id(voice_id):
    """Estrae (model_key, voice_name, locale) da 'speechify:simba-3.5:harper_32'.

    Raises ValueError se formato non valido, modello != simba-3.5 o voce
    fuori dal catalogo.
    """
    if not _is_speechify_voice(voice_id):
        raise ValueError(f"Invalid Speechify voice ID: {voice_id!r}")
    parts = voice_id.split(":")
    if len(parts) != 3:
        raise ValueError(f"Invalid Speechify voice ID: {voice_id!r} (expected 'speechify:<model>:<voice>')")
    _, model_key, voice_name = parts
    if model_key != MODEL_ID:
        raise ValueError(f"Unknown Speechify model: {model_key!r} (only {MODEL_ID!r})")
    rec = _record(voice_name)
    if rec is None:
        raise ValueError(f"Unknown Speechify voice: {voice_name!r}")
    return model_key, voice_name, rec["locale"]


def compute_user_price_eur(chars, language=None):
    """Prezzo di listino per `chars` caratteri: tariffa diretta EUR/Mchar.

    Nessun fattore lingua, a differenza di VoxCPM: Speechify fattura un
    carattere per codepoint in ogni lingua, e il prezzo segue il costo, per
    cui un'ora di audio cinese (4,9 car/s) costa circa un quarto di un'ora
    italiana (~18 car/s). Decisione 01/12/2026. `language` resta per la
    firma comune dei motori a caratteri.
    """
    return _pricing.char_rate_price(chars, rate_eur_per_mchar(), cost_usd_per_mchar(),
                                    free_threshold_eur())


def _is_retryable(status_code):
    """Status HTTP ritentabile: 429 o 5xx (retry_util.is_transient_http)."""
    return _retry.is_transient_http(status_code, none_is_transient=False)


class SpeechifyUnavailable(RuntimeError):
    """TTS Speechify non disponibile (API key mancante)."""


class SpeechifyFatalError(RuntimeError):
    """Errore non ritentabile (4xx diverso da 429, es. SSML invalido).

    Il wrapper di chunk NON deve ritentare: ogni tentativo e' una chiamata
    API a vuoto con esito identico.
    """
    pass


def build_ssml(text, emotion=None, rate="+0%"):
    """Costruisce l'SSML con emozione (se valida) e rate (se != +0%)."""
    inner = text
    if rate and rate not in ("+0%", "0%", "+0", 0):
        pct = _parse_rate_pct(rate, default=None)
        if pct is not None and int(pct) != 0:
            inner = f'<prosody rate="{int(pct):+d}%">{inner}</prosody>'
    emo = (emotion or "").strip().lower()
    if emo and emo in EMOTIONS:
        inner = f'<speechify:style emotion="{emo}">{inner}</speechify:style>'
    return f'<speak>{inner}</speak>'


def _wav_bytes_to_pcm(wav_bytes):
    """Estrae PCM raw + (sample_rate, channels) leggendo l'header WAV.

    L'header e' riletto dinamicamente (mai assunto 48kHz).
    """
    with _wave_open(io.BytesIO(wav_bytes)) as w:
        channels = w.getnchannels()
        rate = w.getframerate()
        frames = w.readframes(w.getnframes())
    return frames, rate, channels


def _wave_open(fileobj):
    return wave.open(fileobj, "rb")


def _retry_after_seconds(resp, attempt):
    """Secondi da attendere: header Retry-After se presente, altrimenti backoff."""
    ra = resp.headers.get("Retry-After") if resp is not None else None
    secs = _retry.parse_retry_after(ra)
    return secs if secs is not None else _retry.backoff(attempt, cap=30.0)


class _SpeechifyRetry(Exception):
    """Tentativo da rifare: risposta 429/5xx (porta la response per
    Retry-After) oppure errore di rete (`resp` None, backoff)."""

    def __init__(self, resp, detail=""):
        super().__init__(f"HTTP {resp.status_code}" if resp is not None else detail)
        self.resp = resp


# Errori di trasporto ritentabili dentro `synthesize`: i tipi di `requests`
# se il pacchetto c'e', altrimenti i timeout/errori socket della stdlib.
try:
    import requests as _requests
    _NET_ERRORS = (_requests.RequestException, TimeoutError, ConnectionError)
except ImportError:  # pragma: no cover
    _NET_ERRORS = (TimeoutError, ConnectionError, OSError)


def synthesize(text, voice_id, output_path, emotion=None, rate="+0%",
               max_attempts=3, session=None):
    """Sintetizza `text` in PCM raw 16-bit mono via Speechify Simba 3.5.

    Scrive PCM in output_path. Ogni chiamata HTTP passa dal gate globale
    (invariante concorrenza). Ritorna dict con success/bytes_written/
    sample_rate/channels/billable_chars/voice_name.

    Raises:
        SpeechifyUnavailable se API key mancante.
        RuntimeError su 4xx non-429 (fail-fast) o dopo esaurimento retry.
        ValueError se voice_id invalido.
    """
    if not is_available():
        raise SpeechifyUnavailable("Speechify TTS not available (check ABM_SPEECHIFY_API_KEY)")
    model_key, voice_name, locale = parse_voice_id(voice_id)

    if session is None:
        import requests
        session = requests.Session()

    ssml = build_ssml(text, emotion=emotion, rate=rate)
    payload = {
        "input": ssml,
        "voice_id": voice_name,
        "model": MODEL_ID,
        "language": locale,
        "audio_format": "wav",
    }
    headers = {
        "Authorization": f"Bearer {api_key()}",
        "Content-Type": "application/json",
    }
    use_stream = use_stream_api()
    url = API_BASE + (STREAM_ENDPOINT if use_stream else SPEECH_ENDPOINT)

    def _once(attempt):
        try:
            with slot():  # gate globale: un permesso per l'intera chiamata
                resp = session.post(url, json=payload, headers=headers,
                                    timeout=120, stream=use_stream)
                # In streaming il corpo si scarica solo all'accesso: consumalo
                # DENTRO lo slot cosi' la call occupa il permesso per header +
                # download audio (invariante di concorrenza).
                raw_body = resp.content if (use_stream and resp.status_code == 200) else None
        except _NET_ERRORS as e:
            # Rete (timeout di lettura, connessione caduta): si ritenta qui,
            # nello stesso budget dei 429/5xx. Il wrapper di chunk non
            # ritenta piu' (prima 3 x 3 = 9 chiamate per chunk).
            raise _SpeechifyRetry(None, f"{type(e).__name__}: {e}") from e
        if resp.status_code == 200:
            if use_stream:
                # Streaming: il corpo E' l'audio WAV grezzo (audio_format=wav),
                # nessun wrapper JSON/base64. billable_characters_count non e'
                # disponibile qui: fallback a len(text) (serve solo al reconcile;
                # il costo e' gia' riservato sui caratteri di input).
                wav_bytes = raw_body or b""
                billable_chars = len(text)
            else:
                data = resp.json()
                wav_b64 = data.get("audio_data") or ""
                wav_bytes = base64.b64decode(wav_b64)
                # Billable chars parsing: fallback robusto a len(text) su missing/null/non-numeric
                billable_chars = len(text)
                try:
                    val = data.get("billable_characters_count")
                    if val is not None:
                        billable_chars = int(val)
                except (ValueError, TypeError):
                    pass  # fallback a len(text)
            pcm, rate_hz, channels = _wav_bytes_to_pcm(wav_bytes)
            with open(output_path, "wb") as fp:
                fp.write(pcm)
            return {
                "success": True,
                "bytes_written": len(pcm),
                "sample_rate": rate_hz,
                "channels": channels,
                "billable_chars": billable_chars,
                "voice_name": voice_name,
            }
        if not _is_retryable(resp.status_code):
            raise SpeechifyFatalError(f"Speechify HTTP {resp.status_code} (fatal): {getattr(resp, 'text', '')[:200]}")
        raise _SpeechifyRetry(resp)

    try:
        return _retry.retry_call(_once, attempts=max_attempts,
                                 is_retryable=lambda e: isinstance(e, _SpeechifyRetry),
                                 wait=lambda attempt, e: _retry_after_seconds(e.resp, attempt))
    except _SpeechifyRetry as e:
        raise RuntimeError(f"Speechify synthesis failed after {max_attempts} attempts: {e}") from (
            e.__cause__ if e.resp is None else None)


def estimate_book_cost(chapters, language="", strip_round=True, strip_square=True):
    """Stima costo end-to-end sui caratteri letti (corpo + titolo parlato
    di ogni capitolo, `pricing_common.billable_text`: dal 2026-10-09 come
    VoxCPM; prima i titoli non erano fatturati).

    Args:
        chapters: lista di oggetti con attributo `.text` (e `.title`).
        language: lingua del libro, riportata nella stima (il prezzo non ne
            dipende, vedi `compute_user_price_eur`).
        strip_round, strip_square: testo tra parentesi tolto dal piano, e
            quindi dal prezzo (`text_reflow.paren_strip_flags`).
    """
    from text_reflow import spoken_title_prefix

    chars_per_chapter, chars_total, _ = _pricing.billable_chars(
        chapters, spoken_title_prefix, strip_round=strip_round, strip_square=strip_square)
    price = compute_user_price_eur(chars_total, language)
    return {
        "chars_total": chars_total,
        "chars_per_chapter": chars_per_chapter,
        "cost_usd": price["cost_usd"],
        "user_price_eur": price["user_price_eur"],
        "list_price_eur": price["list_price_eur"],
        "is_free": price["is_free"],
        "language": language,
        "model_key": MODEL_ID,
        "model_label": MODEL_LABEL,
    }
