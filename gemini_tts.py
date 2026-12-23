"""
gemini_tts.py — Gemini Flash TTS integration (3.1 "PREMIUM", 3.8 "PREMIUM+").

Backends: Vertex AI (service account), API key (AI Studio) and Cloudflare AI
Gateway; the model catalogue in GEMINI_MODELS says which ones each model may
use (flash38: API key only). Output is PCM 24kHz mono 16-bit (flash38 answers
WAV, unwrapped by _extract_audio_pcm).

Scope: synthesis + pricing + usage tracking + preview cap + availability.
"""

import array
import functools
import io
import os
import sys
import pricing_common as _pricing
import retry_util as _retry
from i18n import norm_lang as _norm_lang
from jsonl_audit import MonthlyJsonl as _MonthlyJsonl
from monthly_ledger import JsonDoc as _JsonDoc
from env_utils import env_bool as _b, env_float as _f, env_int as _i, env_str
import re
import json
import math
import time
import wave
import threading
from datetime import datetime, timezone
from pathlib import Path

# Predicato voce PREMIUM Gemini: definizione unica in voice_utils (modulo foglia).
from voice_utils import is_gemini_voice as _is_gemini_voice
from voice_utils import parse_rate_pct as _parse_rate_pct, rate_step as _rate_step
# Interruttore per modello (ABM_<MODELLO>_ENABLE, default abilitato).
from voice_utils import premium_model_enabled as _premium_model_enabled
# Primitivo condiviso di scrittura JSON atomica (tmp + fsync + os.replace).
# NB: set_admin_disabled (kill-switch) NON lo usa di proposito: ha un proprio
# protocollo write+verifica+retry (hardening incidente 2026-06).
from fileio import atomic_write_json as _atomic_write_json, write_json_safe as _write_json_safe
from gemini_transport import TransportError
import gemini_transport as _transport
import tts_backend_state as _backend_state
import gemini_availability as _availability

# Audio output constants
#
# Rate baseline char/sec per lingua. Ricavati dall'audit reale
# (`gemini_cost_audit_2026-{06,07,08}.jsonl`, 256 job completati): mediana di
# `chars_total / audio_seconds_actual` per lingua. Servono a due cose:
#   1. fallback quando il log empirico non ha abbastanza campioni;
#   2. ancora per il clamp di `get_empirical_rate` (vedi RATE_CLAMP_*).
# La velocita` di lettura dipende molto dalla lingua (zh ~4 char/sec contro
# ~14 delle lingue latine): un unico numero globale sbagliava di 3.5x sul
# cinese. Il modello invece e` irrilevante: sui 256 job spiega lo 0.4% della
# varianza del rate, quindi non entra in nessuna chiave.
LANG_BASELINE_RATE = {
    "it": 14.6,   # n=54
    "de": 14.4,   # n=75
    "es": 14.3,   # n=19
    "fr": 13.9,   # n=3
    "en": 13.4,   # n=93
    "tr": 13.0,   # n=4
    # Scritture CJK: un carattere vale una sillaba o piu`, quindi il rate e`
    # un terzo di quello latino. Senza voce propria ricadevano sui 13.9 globali
    # e il clamp (x0.75) non lasciava scendere il rate empirico sotto 10.4:
    # il job E0d9F_TgsgtdRSwhm1HIMg (ja, 122k car.) e` durato 6h13' contro
    # le 2h25' stimate, prezzo 5,45 EUR contro 13,76 dovuti.
    "zh": 4.0,    # n=3; audit giu-ott 2026: mediana 4.20 su n=9
    "ja": 5.4,    # n=1 job, 290 chunk: 5.46 sul totale, p10-p90 4.92-6.01
    # Nessun job reale: hangul sillabico con spazi fra le parole, stimato per
    # difetto (prezzo semmai alto) finche` il rate log non ha campioni propri.
    "ko": 6.0,
    # Scritture non latine sotto la mediana globale (audit mag-ott 2026, car/s
    # riportati a velocita' 0). Sui 13.9 globali il listino quotava audio piu'
    # corto del reale: il job FYFw2hBi5thGL0ijcGCw7g (th, 2.8k car.) e` durato
    # +27% del preventivo ed e` uscito gratis sopra soglia. Campioni pochi:
    # valori arrotondati per difetto (prezzo semmai alto), da ricalibrare.
    "th": 11.4,   # n=2: 10.97 / 11.81
    "uk": 11.3,   # n=2
    "ru": 11.9,   # n=1
    "bn": 8.5,    # n=1: 8.55
}

# Mediana globale su tutte le lingue: default per quelle senza dati propri.
# NB: era 15 fino ad agosto 2026, valore mai misurato; i job reali danno 13.9.
CHARS_PER_AUDIO_SECOND = 13.9

# Il rate empirico non puo` allontanarsi dal baseline della lingua oltre questi
# fattori. Sui job reali il rapporto rate/baseline sta fra 0.85 e 1.34 (p10/p90),
# quindi la banda copre la variabilita` legittima e taglia solo le derive.
# Incidente 2026-08: con finestra di 20 campioni il rate en/flash31 era sceso a
# 12.53 (0.94x) senza clamp, gonfiando del 20% il preventivo di un audiolibro.
RATE_CLAMP_LOW = 0.75
RATE_CLAMP_HIGH = 1.35


def baseline_rate(language=None):
    """Rate char/sec di riferimento per la lingua (mai None, mai <=0)."""
    lang = (language or "")[:2].lower()
    return LANG_BASELINE_RATE.get(lang, CHARS_PER_AUDIO_SECOND)

def _audio_tokens_per_second(model_key=None):
    """Token audio output per secondo, per modello.

    Cerca ABM_GEMINI_AUDIO_TOKENS_PER_SECOND_<MODEL>; fallback a
    ABM_GEMINI_AUDIO_TOKENS_PER_SECOND; default per modello dal campo
    audio_tokens_per_second del catalogo.
    """
    if model_key and model_key in GEMINI_MODELS:
        suffix = model_key.upper().replace("-", "")
        per_model = _f(f"ABM_GEMINI_AUDIO_TOKENS_PER_SECOND_{suffix}", 0.0)
        if per_model:
            return per_model
    global_val = _f("ABM_GEMINI_AUDIO_TOKENS_PER_SECOND", 0.0)
    if global_val:
        return global_val
    # Misurati sull'audit reale (giu-ago 2026, 256 job): output_tokens_actual /
    # audio_seconds_actual vale esattamente 25.0 per flash31 (122 job su 168
    # esattamente a 25.0, gli altri sopra solo per token bruciati dai chunk
    # ritentati). Il vecchio default flash31=29 sovrastimava il costo Google
    # del 16%: e` la causa principale del margine realizzato al 37% contro
    # il 15% a target.
    m = GEMINI_MODELS.get(model_key) if model_key else None
    return float(m["audio_tokens_per_second"]) if m else 25.0
AUDIO_SAMPLE_RATE = 24000
AUDIO_CHANNELS = 1
AUDIO_SAMPLE_WIDTH_BYTES = 2

# Per-language token ratios (chars per token): la tabella sta in
# pricing_common, condivisa col prezzo della traduzione.
CHARS_PER_TOKEN_BY_LANG = _pricing.CHARS_PER_TOKEN_BY_LANG

# Chunk piccoli (default 700 char) per stabilita` acustica e prosodia uniforme.
# Lo strumento richiede Gemini Tier 2/3 (RPD elevato), quindi il costo aggiuntivo
# in numero di richieste e` accettabile in cambio di un audio piu` naturale.
# Override globale: ABM_GEMINI_CHUNK_CHARS. Override per-lingua:
# ABM_GEMINI_MAX_CHUNK_CHARS_<LANG_UPPER> (vince sempre).
DEFAULT_CHUNK_CHARS = _i("ABM_GEMINI_CHUNK_CHARS", 700)

# Target QUALITA` (soft) sui byte UTF-8 del TESTO PURO da sintetizzare
# (esclusi i prefissi style/rate, che sono direttive di prompt e non audio).
# Sopra questa soglia Gemini TTS tende a degradare acusticamente, ma la
# chiamata API non fallisce -- synthesize() logga solo un warning.
MAX_BYTES_PER_CALL = _i("ABM_GEMINI_MAX_BYTES_PER_CALL", 8000)

# Hard cap API sul PAYLOAD TOTALE (testo + prefissi style + prefix rate).
# E` il limite tecnico oltre il quale Gemini TTS rifiuta la chiamata. Distinto
# da MAX_BYTES_PER_CALL: quest'ultimo e` un target qualita` sul solo testo,
# mentre API_HARD_BYTES_CAP protegge dall'overshoot complessivo della call.
API_HARD_BYTES_CAP = _i("ABM_GEMINI_API_HARD_BYTES_CAP", 8000)



def _model_env_suffix(model_key):
    return "".join(c for c in str(model_key or "") if c.isalnum()).upper()


# Default region Vertex (override via env in _resolve_location).
# flash31 preview solo su us-central1.
_DEFAULT_VERTEX_LOCATION_FLASH31 = "us-central1"

# Ogni ramo "per modello" legge da qui: aggiungere un modello significa
# aggiungere una voce, non cercare gli `if model_key == ...` sparsi.
#   env_prefix               -> ABM_GEMINI_<prefix>_{INPUT,OUTPUT}_USD_PER_MTOK / _EUR_PER_AUDIO_HOUR
#   eur_per_audio_hour_default -> listino utente €/ora di audio (vedi eur_per_audio_hour)
#   audio_tokens_per_second  -> default di _audio_tokens_per_second
#   default_rpm / default_rpd-> 0 = nessun limite locale
#   http_timeout_ms          -> timeout HTTP della singola chiamata
#   preview_timeout_sec      -> wrapper server dell'anteprima (client = +5 s)
#   backends_allowed         -> None = qualunque; tupla = solo questi backend, in
#                               ordine di preferenza (il selettore globale non vale)
#   mark_unavailable_on_fatal-> un errore fatale nasconde il modello (cooldown)
#   google_breaker           -> il breaker sorveglia anche API key e Vertex
#   chunk_fallback_model     -> modello che rilegge un chunk rifiutato, e che
#                               sostituisce questo quando ogni suo backend e' giu'
GEMINI_MODELS = {
    "flash31": {
        "id": "gemini-3.1-flash-tts-preview",
        "id_vertex": "gemini-3.1-flash-tts-preview",
        # Verificato il 26/08/2026: 30/30 voci sintetizzate, enum voci
        # coincidente con GEMINI_VOICE_NAMES (spec §10.1).
        "id_cloudflare": "google/gemini-3.1-flash-tts",
        # Tariffe Cloudflare al lordo della commissione di ricarica, che viene
        # applicata a parte da `_cf_effective`: qui stanno i numeri di listino.
        "cf_input_usd_per_mtok": _f("ABM_GEMINI_31FLASH_CF_INPUT_USD_PER_MTOK", 0.75),
        "cf_output_usd_per_mtok": _f("ABM_GEMINI_31FLASH_CF_OUTPUT_USD_PER_MTOK", 12.00),
        # OpenRouter (probe 12/10/2026): solo Vertex us-central1 a listino
        # Google, piu' caro di Cloudflare del 67%: qui e' solo il ripiego del
        # breaker al posto di Vertex (niente IVA, niente service account).
        "id_openrouter": "google/gemini-3.1-flash-tts-preview",
        "or_input_usd_per_mtok": _f("ABM_GEMINI_31FLASH_OR_INPUT_USD_PER_MTOK", 1.00),
        "or_output_usd_per_mtok": _f("ABM_GEMINI_31FLASH_OR_OUTPUT_USD_PER_MTOK", 20.00),
        "location_vertex": _DEFAULT_VERTEX_LOCATION_FLASH31,
        "label": "Gemini 3.1 Flash TTS",
        "env_prefix": "31FLASH",
        "input_usd_per_mtok": _f("ABM_GEMINI_31FLASH_INPUT_USD_PER_MTOK", 1.00),
        "output_usd_per_mtok": _f("ABM_GEMINI_31FLASH_OUTPUT_USD_PER_MTOK", 20.00),
        # Listino all'utente, EUR per ora di audio stimata (vedi
        # compute_user_price_eur). Fissato il 12/10/2026 al prezzo che la vecchia
        # catena costo+margine+PayPal produceva in produzione (env: share
        # Cloudflare 25%, margine 25%, PayPal 5,5% + 0,05): 11,12 EUR per 5 h.
        "eur_per_audio_hour_default": 2.22,
        "audio_tokens_per_second": 25.0,
        "default_rpm": 0,
        "default_rpd": 0,
        "http_timeout_ms": 60000,
        "preview_timeout_sec": 65,
        "backends_allowed": None,
        # Destinazione del breaker quando il backend primario cade: la prima
        # pronta vince (vedi _fallback_target).
        "fallback_backends": ("openrouter", "vertex"),
        "mark_unavailable_on_fatal": False,
        "google_breaker": False,
    },
    # Catena (decisione del 20/12/2026): API Gemini, poi Vertex, poi flash31 al
    # suo posto finche' uno dei due non risponde di nuovo. OpenRouter e' fuori:
    # instrada sugli stessi due canali Google. Cloudflare lo ospita dal
    # 12/2026 ma senza campo stile. Vertex: 404 al progetto il 27/09/2026 su
    # us-central1, GA dal 28/10/2026 su `global`, `us` ed `eu`. Audio WAV
    # (RIFF) invece di PCM grezzo: vedi _extract_audio_pcm.
    # Limiti Tier 3: 1K RPM, 1M TPM, RPD illimitato; a ~1.200 token per chunk
    # da 450 caratteri il TPM morde a ~830 RPM, da cui 800.
    "flash38": {
        "id": "gemini-3.8-flash-tts",
        "id_vertex": "gemini-3.8-flash-tts",
        "id_cloudflare": None,
        "cf_input_usd_per_mtok": None,
        "cf_output_usd_per_mtok": None,
        "id_openrouter": None,
        "or_input_usd_per_mtok": None,
        "or_output_usd_per_mtok": None,
        "location_vertex": "global",
        "label": "Gemini 3.8 TTS [PREMIUM+]",
        "env_prefix": "38FLASH",
        # Listino Google 2027 (non quello promozionale 2026), solo per la
        # contabilita' del costo: il prezzo utente e' fisso e non ne dipende.
        "input_usd_per_mtok": _f("ABM_GEMINI_38FLASH_INPUT_USD_PER_MTOK", 1.00),
        "output_usd_per_mtok": _f("ABM_GEMINI_38FLASH_OUTPUT_USD_PER_MTOK", 18.00),
        # Idem, dall'env di produzione (margine 40%, 32 tok/s): 16,27 EUR per 5 h.
        "eur_per_audio_hour_default": 3.25,
        # 25,0 tok/s misurati su OpenRouter su un libro intero in prod il
        # 12/10/2026 (job s97lO, 1.924 s di audio, 48.073 token fatturati) e
        # su ogni chunk corto (identico a flash31). Il 31,9 precedente (test
        # Beren, 27/09/2026, API Gemini) sovrastimava il costo del 28%.
        "audio_tokens_per_second": 25.0,
        "default_rpm": 800,
        "default_rpd": 0,
        "http_timeout_ms": 40000,
        "preview_timeout_sec": 45,
        "backends_allowed": ("apikey", "vertex"),
        "fallback_backends": ("vertex", "apikey"),
        "mark_unavailable_on_fatal": True,
        "google_breaker": True,
        # Il 3.8 tratta ogni parte di testo come trascrizione letterale: il
        # blocco "[style: ...]" nel testo veniva letto (job UGk7l5kB, 5 chunk
        # su 24), in una parte separata faceva rileggere il chunk due volte
        # (job iuyIVrUf, 02/10/2026: 4 su 8 al test). Lo stile va nel campo
        # speech_metadata.style della parte (0 su 8). Vedi _transport_contents.
        "style_as_speech_metadata": True,
        # Chunk con i retry esauriti (risposta vuota, 5xx, timeout): stessa
        # voce su questo modello, poi edge-tts (tts_split). Lo stesso modello
        # prende il posto del 3.8 quando API key e Vertex sono entrambi giu'.
        "chunk_fallback_model": "flash31",
    },
}

# === Backend resolver (Vertex vs API key vs Cloudflare) ======================
# Cache per modello: il backend viene risolto al primo uso di quel modello e
# congelato, per evitare flip-flop se un task cambia env fra due chiamate.
# Muta solo per via esplicita, tramite `_set_backend` (failover del breaker).
# Reset esplicito (per test): `gemini_tts._BACKEND = {}`.
# Valori: "vertex" | "apikey" | "cloudflare" | "openrouter" | False (DISABLED).
# Chiave usata quando il chiamante non specifica il modello: quel percorso
# non puo' selezionare Cloudflare, che e' sempre una scelta per modello.
_BACKEND_DEFAULT_KEY = "_default"
_BACKEND = {}
_BACKEND_LOCK = threading.Lock()

_VALID_BACKENDS = ("vertex", "apikey", "cloudflare", "openrouter")
# Backend "esterni" prepagati, sempre sorvegliati dal circuit breaker quando
# sono il primario: un guasto li fa cadere sul ripiego del modello
# (`fallback_backends`), e il rientro passa dalla sonda. Le quote RPM/RPD del
# progetto Google non li riguardano. I canali Google sono sorvegliati solo per
# i modelli con `google_breaker` (vedi breaker_watches).
_EXTERNAL_BACKENDS = ("cloudflare", "openrouter")

# Prefisso della causa di trip per backend caduto: dalla causa persistita si
# risale a chi e' caduto, anche se nel frattempo la configurazione e' cambiata.
_TRIP_PREFIX = {"cloudflare": "cf", "openrouter": "or", "apikey": "ak",
                "vertex": "vx"}


def _set_backend(model_key, backend):
    """Forza il backend attivo di un modello. Usato dal failover.

    Non tocca l'ambiente: e' una decisione di runtime, e sopravvive solo per la
    vita del processo. La persistenza dello stato di trip e' responsabilita' di
    `tts_backend_state`.
    """
    if backend not in _VALID_BACKENDS and backend is not False:
        raise ValueError(f"backend sconosciuto: {backend!r}")
    with _BACKEND_LOCK:
        _BACKEND[model_key or _BACKEND_DEFAULT_KEY] = backend
    print(f"[gemini-tts] Backend di {model_key} impostato su {backend}")


def _vertex_ready():
    """True se il backend Vertex e' configurato e utilizzabile.

    Unico posto in cui si decide la prontezza di Vertex (rilievo M2, fix
    finale): `_resolve_backend` e `_trip_to_vertex` la interrogano entrambi.
    Prima erano due copie della stessa regola e sono divergite — il failover
    forzava Vertex senza controllo e finiva in `KeyError` dentro `_get_client`
    dove la spec §4.4 p.4 chiede `GeminiUnavailable`.
    """
    project = env_str("ABM_GCP_PROJECT_ID")
    creds = env_str("ABM_GOOGLE_CREDENTIALS_FILE")
    return bool(project) and bool(creds) and os.path.isfile(creds)


def _openrouter_ready(model_key=None):
    """True se OpenRouter e' configurato (chiave) e ospita il modello."""
    if not env_str("ABM_OPENROUTER_API_KEY"):
        return False
    if model_key is None:
        return False
    return bool((GEMINI_MODELS.get(model_key) or {}).get("id_openrouter"))


def _backend_ready(backend, model_key):
    """Prontezza di un backend per un modello, decisa in un solo posto."""
    if backend == "vertex":
        return _vertex_ready()
    if backend == "apikey":
        return bool(env_str("ABM_GEMINI_API_KEY"))
    if backend == "openrouter":
        return _openrouter_ready(model_key)
    if backend == "cloudflare":
        return (bool(env_str("ABM_CF_ACCOUNT_ID"))
                and bool(env_str("ABM_CF_API_TOKEN"))
                and bool((GEMINI_MODELS.get(model_key) or {}).get("id_cloudflare")))
    return False


def trip_backend(reason):
    """Backend caduto secondo la causa di trip (`or_backend_down` ->
    "openrouter"), None se la causa non ne nomina uno (fail-safe)."""
    prefix = str(reason or "").partition("_")[0]
    return next((b for b, p in _TRIP_PREFIX.items() if p == prefix), None)


def _down_backends(model_key):
    """Backend che il breaker ha escluso per il modello (insieme vuoto = nessuno).

    Un trip senza causa misurata (stato illeggibile) vale per il primario
    prepagato; per i canali Google no: li' si resta, e un guasto vero li fa
    scattare comunque.
    """
    st = _backend_state.state(model_key)
    if not st.get("tripped_at"):
        return set()
    down = set(st.get("also_down") or ())
    first = trip_backend(st.get("trip_reason"))
    primary = configured_primary_backend(model_key)
    if first is None and primary in _EXTERNAL_BACKENDS:
        first = primary
    return down | ({first} if first else set())


def _fallback_target(model_key, failed=None):
    """Backend su cui cade il modello quando il breaker scatta.

    Primo di `fallback_backends` (catalogo; default Vertex) che sia pronto e
    non sia gia' caduto (`failed`, o quelli del trip in corso), altrimenti
    False: il modello resta disabilitato invece di finire su un backend senza
    credenziali o di rimbalzare su quello appena abbandonato.
    """
    m = GEMINI_MODELS.get(model_key) or {}
    down = _down_backends(model_key) | {failed}
    for b in m.get("fallback_backends") or ("vertex",):
        if b not in down and _backend_ready(b, model_key):
            return b
    return False


def _ready_substitute(model_key):
    """Modello che puo' prendere il posto di `model_key`, o None."""
    fb = (GEMINI_MODELS.get(model_key) or {}).get("chunk_fallback_model")
    if fb and _resolve_backend(fb) is not None and not model_unavailable(fb):
        return fb
    return None


def active_substitute(model_key):
    """Modello che ORA legge al posto di `model_key` perche' ogni suo backend
    e' giu', o None. Lo dice lo stato del breaker, quindi vale anche dopo un
    riavvio; finisce quando una sonda riguadagna un backend."""
    if not _backend_state.state(model_key).get("substitute"):
        return None
    return _ready_substitute(model_key)


def _google_breaker(model_key):
    return bool((GEMINI_MODELS.get(model_key) or {}).get("google_breaker"))


def primary_is_watched(model_key):
    """True se il primario CONFIGURATO del modello e' sorvegliato dal breaker
    (sonda di rientro, pannello admin). Solo configurazione, nessuno stato."""
    return (configured_primary_backend(model_key) in _EXTERNAL_BACKENDS
            or _google_breaker(model_key))


def breaker_watches(model_key, backend):
    """True se un guasto di `backend` deve spostare ORA il modello altrove.

    Cloudflare e OpenRouter da primari sempre, anche senza ripiego pronto (il
    modello si ferma, l'admin lo sa). I canali Google (solo `google_breaker`)
    e qualunque backend su cui il modello e' gia' caduto solo se resta
    un'altra strada, backend o modello sostituto: l'ultima rimasta segue i
    tentativi ordinari e, se il guasto e' permanente, ferma il job con rimborso.
    """
    if backend in _EXTERNAL_BACKENDS:
        if not _down_backends(model_key) - {backend}:
            return True
    elif not _google_breaker(model_key):
        return False
    return bool(_fallback_target(model_key, failed=backend)
                or _ready_substitute(model_key))


def _breaker_verdict(backend, te, *, long_wait):
    """Peso di un TransportError per il breaker: "down" (il backend e' fuori
    uso), "count" (un fallimento da contare), None (non riguarda il backend).

    `long_wait`: il provider chiede un'attesa oltre il tetto configurato.
    Sui canali Google credito, chiave, credenziali e quota giornaliera arrivano
    come `fatal`/`quota_daily`: ritentarli li' non serve, un altro canale si'.
    Una risposta vuota e' un difetto del chunk e resta al ripiego di chunk.
    """
    if te.kind == "backend_down":
        return "down"
    if backend not in _EXTERNAL_BACKENDS:
        if te.kind in ("fatal", "quota_daily") or (
                te.kind == "rate_limited" and long_wait):
            return "down"
        if isinstance(te.__cause__, GeminiEmptyResponse):
            return None
    return "count" if te.kind in ("retryable", "rate_limited") else None


def configured_primary_backend(model_key):
    """Backend scelto dalla CONFIGURAZIONE per il modello (env per modello,
    poi selettore globale), senza guardare cache o breaker.

    Un modello con `backends_allowed` ignora il selettore globale e i valori
    non ammessi (`ABM_GEMINI_BACKEND_FLASH38=openrouter`, l'assetto fino al
    20/12/2026): senza una scelta valida vale il primo canale ammesso pronto.
    """
    per_model = ""
    if model_key is not None:
        per_model = env_str(f"ABM_GEMINI_BACKEND_{_model_env_suffix(model_key)}").lower()
    allowed = (GEMINI_MODELS.get(model_key) or {}).get("backends_allowed")
    if not allowed:
        return per_model or env_str("ABM_GEMINI_BACKEND", "auto").lower()
    if per_model in allowed:
        return per_model
    return next((b for b in allowed if _backend_ready(b, model_key)), allowed[0])


def _resolve_allowed(key):
    """Backend di un modello con `backends_allowed`: il primario se e' pronto e
    non e' caduto, poi il ripiego. Con tutti i canali caduti ritorna comunque
    il primario: lo usa solo chi non trova un sostituto (`active_substitute`)."""
    primary = configured_primary_backend(key)
    ready = _backend_ready(primary, key)
    if ready and primary not in _down_backends(key):
        return primary
    return _fallback_target(key, failed=primary) or (primary if ready else False)


def _resolve_backend(model_key=None):
    """Risolve quale backend Gemini usare per un modello.

    Returns:
        "vertex" | "apikey" | "cloudflare" | "openrouter" | None (None = TTS
        disabilitato).

    Logica:
    - ABM_GEMINI_BACKEND=vertex: richiede ABM_GCP_PROJECT_ID +
      ABM_GOOGLE_CREDENTIALS_FILE leggibile. Se mancano -> DISABLED.
    - ABM_GEMINI_BACKEND=apikey: richiede ABM_GEMINI_API_KEY.
    - ABM_GEMINI_BACKEND=cloudflare: richiede ABM_CF_ACCOUNT_ID +
      ABM_CF_API_TOKEN, E che il modello abbia un `id_cloudflare`. Un modello
      non ospitato su Cloudflare ricade su Vertex, non va in errore.
    - ABM_GEMINI_BACKEND=openrouter: richiede ABM_OPENROUTER_API_KEY e che
      il modello abbia un `id_openrouter`; altrimenti ricade su Vertex come
      per Cloudflare.
    - ABM_GEMINI_BACKEND unset o "auto": Vertex se la config e' completa,
      altrimenti API key se presente, altrimenti DISABLED. **auto non seleziona
      mai Cloudflare ne' OpenRouter**: quei backend sono solo opt-in espliciti.

    Precedenza sul breaker: se `tts_backend_state.is_tripped(model_key)` e'
    True, tutto quanto sopra viene bypassato e si forza il ripiego del modello
    (`_fallback_target`: Vertex di default, None se non e' pronto) — anche
    subito dopo un riavvio del processo, quando `_BACKEND` e' vuoto ma lo
    stato del breaker e' sopravvissuto su disco.

    Un modello con `backends_allowed` (flash38) segue `_resolve_allowed`: il
    selettore globale non lo riguarda e un trip esclude solo i backend che
    nomina, quindi nemmeno il fail-safe (`tts_backend_state._FAIL_SAFE`, stato
    illeggibile al boot) lo porta fuori dai suoi canali.
    """
    key = model_key or _BACKEND_DEFAULT_KEY
    cached = _BACKEND.get(key)
    if cached is not None:
        return cached if cached else None
    with _BACKEND_LOCK:
        cached = _BACKEND.get(key)
        if cached is not None:
            return cached if cached else None

        if (GEMINI_MODELS.get(key) or {}).get("backends_allowed"):
            resolved = _BACKEND[key] = _resolve_allowed(key)
            print(f"[gemini-tts] Backend resolved ({key}): {resolved or 'nessuno'}")
            return resolved or None

        # Override per modello prima del selettore globale.
        per_model = ""
        if model_key is not None:
            per_model = env_str(f"ABM_GEMINI_BACKEND_{_model_env_suffix(model_key)}").lower()
        choice = per_model or env_str("ABM_GEMINI_BACKEND", "auto").lower()
        api_key = env_str("ABM_GEMINI_API_KEY")
        cf_account = env_str("ABM_CF_ACCOUNT_ID")
        cf_token = env_str("ABM_CF_API_TOKEN")

        vertex_ready = _vertex_ready()
        apikey_ready = bool(api_key)
        model_on_cf = bool((GEMINI_MODELS.get(key) or {}).get("id_cloudflare"))
        cf_ready = bool(cf_account) and bool(cf_token) and model_on_cf

        # Rilievo B1 (fix-1): il breaker persiste su disco (tts_backend_state)
        # precisamente perche' un riavvio del processo non possa rimettere un
        # modello scattato su Cloudflare. _BACKEND invece e' solo in-process e
        # riparte vuoto ad OGNI avvio (deploy, crash-restart, systemctl
        # restart: eventi di routine, non rari) - senza questo controllo la
        # prima risoluzione post-riavvio rivalutava da zero ABM_GEMINI_BACKEND
        # e un modello gia' marcato scattato tornava silenziosamente su
        # Cloudflare. is_tripped() legge la cache in-memory di
        # tts_backend_state (popolata da init() all'avvio, non dal disco ad
        # ogni chiamata): sicuro da interrogare per ogni chunk sul percorso
        # caldo. Bypassa la scelta ABM_GEMINI_BACKEND di proposito: un trip
        # vale per QUALSIASI configurazione finche' non arriva un reset
        # esplicito (rientro manuale, mai automatico).
        if model_key is not None and _backend_state.is_tripped(model_key):
            resolved = _fallback_target(key)
            _BACKEND[key] = resolved
            if resolved:
                print(f"[gemini-tts] Backend di {key} forzato su {resolved} "
                      f"(breaker gia' scattato, stato persistito)")
            return resolved if resolved else None

        if choice == "vertex":
            resolved = "vertex" if vertex_ready else False
        elif choice == "apikey":
            resolved = "apikey" if apikey_ready else False
        elif choice == "openrouter":
            if _openrouter_ready(key):
                resolved = "openrouter"
            elif (GEMINI_MODELS.get(key) or {}).get("id_openrouter"):
                # Chiave assente: errore di configurazione, non un motivo
                # per usare Vertex di nascosto (come per Cloudflare).
                resolved = False
            elif vertex_ready:
                resolved = "vertex"
            else:
                resolved = False
        elif choice == "cloudflare":
            if cf_ready:
                resolved = "cloudflare"
            elif model_on_cf:
                # Credenziali Cloudflare assenti: e' un errore di
                # configurazione, non un motivo per usare Vertex di nascosto.
                resolved = False
            elif vertex_ready:
                # Il modello non e' ospitato su Cloudflare: Vertex e' la scelta
                # corretta, non un ripiego.
                resolved = "vertex"
            else:
                resolved = False
        else:  # auto / sconosciuto
            if vertex_ready:
                resolved = "vertex"
            elif apikey_ready:
                resolved = "apikey"
            else:
                resolved = False

        _BACKEND[key] = resolved
        if resolved:
            print(f"[gemini-tts] Backend resolved ({key}): {resolved}")
        return resolved if resolved else None


def _vertex_project():
    return env_str("ABM_GCP_PROJECT_ID")


def _resolve_model_id(model_key, backend=None):
    """Restituisce il model ID giusto per il backend corrente (o per `backend`).

    Vertex usa nomi GA (`gemini-2.5-flash-tts`) mentre API key usa i nomi
    legacy `-preview-tts`. Per `flash31` il nome combacia (preview su entrambi).
    Il batch (gemini_batch) passa `backend="apikey"`: gira solo sull'API key,
    qualunque sia il canale sincrono del modello.
    """
    if model_key not in GEMINI_MODELS:
        raise ValueError(f"Unknown Gemini model: {model_key!r}")
    m = GEMINI_MODELS[model_key]
    # model_key deve viaggiare fino a _resolve_backend: la cache e la logica
    # cloudflare sono per-modello (id_cloudflare, model_on_cf). Risolvere qui
    # senza model_key congelerebbe la decisione sotto _BACKEND_DEFAULT_KEY,
    # che non puo' mai vedere Cloudflare (rilievo task-7).
    backend = backend or _resolve_backend(model_key)
    if backend == "vertex":
        return m["id_vertex"]
    return m["id"]


def _resolve_location(model_key):
    """Restituisce la region Vertex configurata per il modello.

    Non controlla il backend attivo: il chiamante deve usare questo valore solo
    quando _resolve_backend() == "vertex" (per il backend apikey la region non
    si applica).

    Override env per-modello: ABM_VERTEX_LOCATION_FLASH31 / _FLASH38.
    Default: vedi GEMINI_MODELS[...]['location_vertex'].
    """
    if model_key not in GEMINI_MODELS:
        raise ValueError(f"Unknown Gemini model: {model_key!r}")
    env_key = f"ABM_VERTEX_LOCATION_{model_key.upper()}"
    override = env_str(env_key)
    if override:
        return override
    return GEMINI_MODELS[model_key]["location_vertex"]


# === Failover automatico Cloudflare -> Vertex (circuit breaker) ============

# Callback invocata una sola volta, al primo scatto del breaker. Il piano
# gemello (Fase 6) ci aggancia l'email all'admin; qui resta un gancio nudo per
# non far dipendere gemini_tts da email_service.
_backend_switch_notifier = None


def set_backend_switch_notifier(fn):
    """Registra la callback di trip: fn(model_key, reason, detail, job_id)."""
    global _backend_switch_notifier
    _backend_switch_notifier = fn


# === Stato "modello non disponibile" (canale unico senza failover) =========

_model_unavailable_notifier = None


def set_model_unavailable_notifier(fn):
    """fn(model_key, detail, job_id): chiamata una volta per apertura dello
    stato non disponibile (non a ogni chunk fallito)."""
    global _model_unavailable_notifier
    _model_unavailable_notifier = fn


def model_unavailable(model_key):
    return _availability.is_unavailable(model_key)


def offered_model_keys():
    """Modelli da mostrare ORA: abilitati, con un canale risolto, non indisponibili.

    Distinto da enabled_model_keys (solo interruttore env): il catalogo voci
    e' in cache per tutto il processo e si filtra qui a ogni richiesta.
    """
    return [k for k in enabled_model_keys()
            if _resolve_backend(k) is not None and not _availability.is_unavailable(k)]


# Callback del RIENTRO: invocata quando una sonda riesce e il modello torna
# su Cloudflare. Speculare a quella di switch e tenuta separata per lo stesso
# motivo: dice il contrario, e chi legge l'oggetto dell'email deve capirlo
# dalla prima riga.
_backend_return_notifier = None


def set_backend_return_notifier(fn):
    """Registra la callback di rientro: fn(model_key, attempts, down_seconds)."""
    global _backend_return_notifier
    _backend_return_notifier = fn


# Callback del PRE-allarme sul credito Cloudflare: invocata (al piu' una
# volta per soglia, vedi `_maybe_alert_credit`) mentre il backend e' ancora
# sano, cioe' finche' c'e' tempo per ricaricare. Distinta dalla callback di
# switch qui sopra, che parla di un guasto gia' avvenuto. Gancio nudo per lo
# stesso motivo: gemini_tts non deve dipendere da email_service.
_credit_alert_notifier = None


def set_credit_alert_notifier(fn):
    """Registra la callback di pre-allarme credito: fn(model_key, credit_left_usd)."""
    global _credit_alert_notifier
    _credit_alert_notifier = fn


def _maybe_alert_credit(model_key):
    """Pre-allarme sul credito Cloudflare, da chiamare DOPO ogni `add_spend`.

    Il credito AI Gateway e' prepagato e non leggibile via API: l'unico
    momento in cui il residuo stimato cambia e' subito dopo un addebito sul
    ledger, quindi e' li' che va guardato. Senza questo controllo l'allarme
    partirebbe solo da `_trip_to_vertex`, cioe' a credito gia' finito e
    failover gia' avvenuto: un post-allarme, non un pre-allarme.

    L'ordine dei due controlli non e' arbitrario. `claim_credit_alert()` e'
    un check-and-set atomico che CONSUMA l'unico allarme disponibile:
    chiamarlo senza un notifier registrato lo brucerebbe in silenzio, e
    nessuna email partirebbe mai. Per questo il notifier si verifica prima.

    Non solleva mai per conto proprio nulla che il chiamante non protegga:
    il ledger e l'allarme sono contabilita' e osservabilita', mai motivo per
    far fallire una sintesi gia' riuscita.
    """
    if _credit_alert_notifier is None:
        return
    if not _backend_state.claim_credit_alert():
        return
    _credit_alert_notifier(model_key, _backend_state.credit_left_usd())


# === Sentinella del credito OpenRouter ======================================
# OpenRouter ha la ricarica automatica sotto una soglia (pannello del
# fornitore, sotto i 10 al 05/11/2026): un pre-allarme "credito basso" alla
# Cloudflare sarebbe rumore. La sentinella scatta sotto ABM_OR_CREDIT_ALERT_USD,
# da tenere SOTTO la soglia di ricarica: se il saldo ci arriva, la ricarica
# doveva gia' essere avvenuta e non e' avvenuta (carta rifiutata, 3DS), e i 402
# veri sono vicini. Il saldo si legge via API dal sorvegliante della sonda,
# mai dal percorso di sintesi. Una email per discesa: si riarma quando il saldo
# torna sopra soglia. Stato in un documento singolo a dimensione fissa (nessuna
# retention da applicare), persistito perche' un deploy non la rimandi.
_or_credit_notifier = None
_or_credit_next_at = 0.0
_or_credit_doc = _JsonDoc(lambda: _data_dir / "openrouter_credit.json")


def set_or_credit_alert_notifier(fn):
    """Registra la callback della sentinella: fn(credit_left_usd, threshold_usd)."""
    global _or_credit_notifier
    _or_credit_notifier = fn


def _or_credit_check_sec():
    """Cadenza della lettura del saldo (0 = sentinella spenta)."""
    return _i("ABM_OR_CREDIT_CHECK_SEC", 900, floor=0)


def _or_credit_alert_usd():
    return _f("ABM_OR_CREDIT_ALERT_USD", 5.0, floor=0.0)


def check_openrouter_credit(now=None):
    """Legge il saldo OpenRouter se e' ora e, sotto soglia, avvisa l'admin.

    Returns:
        il saldo in USD, o None se non letto (sentinella spenta, non ancora
        dovuta, nessun modello su OpenRouter, lettura fallita).
    """
    global _or_credit_next_at
    every = _or_credit_check_sec()
    if every <= 0 or _data_dir is None:
        return None
    if not any(_model_may_use_openrouter(k) for k in GEMINI_MODELS):
        return None
    now = time.time() if now is None else now
    if now < _or_credit_next_at:
        return None
    _or_credit_next_at = now + every
    try:
        left = _transport.openrouter_credit_left()
    except TransportError as e:
        print(f"[gemini-tts] saldo OpenRouter non letto (non-fatale): {e}")
        return None
    threshold = _or_credit_alert_usd()
    with _or_credit_doc.mutate() as d:
        alerted = bool(d.get("alerted"))
        d["left_usd"] = round(left, 4)
        d["checked_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        # Notifier verificato prima di marcare: senza, l'allarme si
        # brucerebbe in silenzio (stessa regola di `_maybe_alert_credit`).
        fire = (left < threshold and not alerted
                and _or_credit_notifier is not None)
        if fire:
            d["alerted"] = True
        elif alerted and left >= threshold:
            d["alerted"] = False
            print(f"[gemini-tts] saldo OpenRouter di nuovo sopra soglia: "
                  f"{left:.2f} USD (soglia {threshold:.2f}), sentinella riarmata")
    if fire:
        print(f"[gemini-tts] saldo OpenRouter sotto soglia: {left:.2f} USD "
              f"(soglia {threshold:.2f}): ricarica automatica non avvenuta?")
        _or_credit_notifier(left, threshold)
    return left


def _cf_trip_failures():
    try:
        return max(1, _i("ABM_CF_TRIP_FAILURES", 3))
    except (TypeError, ValueError):
        return 3


# === Sonda di rientro su Cloudflare =========================================
# Il rientro automatico e' ammissibile solo perche' non passa MAI da un job
# vero: la sonda sintetizza due parole in background, senza alcun utente
# collegato, e butta via l'audio. Una sonda fallita costa una richiesta HTTP
# rifiutata; un job vero rimandato su un backend ancora guasto costerebbe un
# audiolibro, ed e' esattamente la ragione per cui i job non riprovano mai
# Cloudflare da soli.

# Cause di trip che meritano una sonda. E' una whitelist, non una blacklist:
# `state_file_unreadable` e `state_entry_corrupt` sono i trip "virtuali" del
# fail-safe, cioe' uno stato che non sappiamo leggere, e riarmarli da soli
# sarebbe precisamente il ripristino silenzioso che il fail-safe esiste per
# impedire. Solo un guasto MISURATO di Cloudflare si puo' misurare di nuovo.
_CF_PROBE_REASONS = tuple(f"{p}_{why}" for p in _TRIP_PREFIX.values()
                          for why in ("backend_down", "consecutive_failures"))

# Testo della sonda: corto e neutro. Corto perche' la spesa e' reale e va
# tenuta a un'inezia; neutro perche' un testo che il filtro contenuti potesse
# rifiutare farebbe fallire la sonda per un motivo che non ha nulla a che
# vedere con la salute del backend.
_CF_PROBE_TEXT = "Test."
_CF_PROBE_VOICE = "Zephyr"


def _cf_probe_enabled():
    val = env_str("ABM_CF_PROBE_ENABLE", "1").lower()
    return val not in ("0", "false", "no", "off")


def _cf_probe_first_sec():
    """Attesa prima della PRIMA sonda dopo un trip (default 15 minuti).

    Era mezz'ora. Dimezzata il 21/09/2026 perche' il prezzo della sonda si e'
    rivelato molto piu' basso di quanto l'intervallo originale presupponesse:
    `_CF_PROBE_TEXT` e' una parola, l'addebito e' una frazione di centesimo, e
    una sonda fallita per timeout non viene nemmeno registrata dal gateway.
    Il costo vero del failover sta dall'altra parte - ogni mezz'ora in piu' su
    Vertex e' margine azzerato su tutti i job PREMIUM di quella finestra -
    quindi ricontrollare il doppio delle volte si ripaga alla prima mezz'ora
    guadagnata.
    """
    try:
        return max(60, _i("ABM_CF_PROBE_FIRST_SEC", 900))
    except (TypeError, ValueError):
        return 900


def _cf_probe_max_sec():
    """Tetto del raddoppio (default 3 ore). Un backend giu' da giorni va
    ricontrollato lo stesso, ma a un ritmo che costa una manciata di
    richieste rifiutate al giorno, non una ogni quarto d'ora per sempre.

    Era 6 ore, dimezzato insieme a `_cf_probe_first_sec` (21/09/2026) e per la
    stessa ragione: al tetto vecchio un guasto notturno poteva tenere spento
    il backend economico fino al mattino dopo pur essendo rientrato da ore.
    Il tetto nuovo costa al massimo otto sonde al giorno."""
    try:
        return max(60, _i("ABM_CF_PROBE_MAX_SEC", 10800))
    except (TypeError, ValueError):
        return 10800


def _cf_probe_timeout_ms():
    """Timeout della sola sonda. Mai piu' severo di quello di produzione.

    L'idea originale era una sonda piu' corta - nessun utente aspetta questo
    audio - ma cosi' scritta si e' rivelata una trappola: il 19/09/2026 il
    breaker di flash31 e' rimasto giu' perche' la sonda a 15s bocciava un
    gateway che serviva le stesse richieste in 12-22s. Una sonda piu' stretta
    della produzione non misura la salute del backend, misura se stessa: puo'
    dire "ancora giu'" su un backend che in produzione funzionerebbe, e il
    raddoppio dell'intervallo trasforma quel falso negativo in ore di Vertex.
    Il valore configurato resta un tetto desiderato, ma il pavimento e'
    `_cf_timeout_ms()`: la sonda ha almeno lo stesso margine del traffico
    vero, altrimenti il suo verdetto non e' trasferibile.
    """
    try:
        wanted = max(1000, _i("ABM_CF_PROBE_TIMEOUT_MS", 15000))
    except (TypeError, ValueError):
        wanted = 15000
    return max(wanted, _cf_timeout_ms())


def _cf_probe_eligible(model_key, *, manual=False):
    """(ammissibile, motivo) per una sonda su questo modello.

    Tutte le condizioni si ricontrollano a ogni giro, non si congelano al
    trip: la configurazione puo' cambiare fra un appuntamento e l'altro (un
    deploy che toglie le credenziali Cloudflare, un `ABM_GEMINI_BACKEND`
    riportato a `vertex` di proposito), e continuare a bussare su un backend
    che nessuna sintesi userebbe piu' e' spesa e rumore puri.

    `manual=True` e' la sonda chiesta a mano dalla console e salta due sole
    condizioni, quelle che descrivono il RITMO automatico e non la salute del
    backend: l'interruttore `ABM_CF_PROBE_ENABLE` (spegnerlo significa "non
    bussare da solo", non "vietato misurare") e la whitelist delle cause
    sondabili (il fail-safe non si riarma da solo, ma un admin che guarda lo
    stato puo' chiedergli una misura). Restano tutte le altre: senza
    credenziali, con un modello che Cloudflare non ospita o senza un trip da
    riguadagnare la sonda manuale non misurerebbe nulla. Il paragone giusto
    non e' con "non fare niente" ma con il pulsante di rientro accanto, che
    rimette il traffico vero su un backend non misurato: una sonda manuale e'
    sempre la meno rischiosa delle due.
    """
    if not manual and not _cf_probe_enabled():
        return False, "rientro automatico disattivato (ABM_CF_PROBE_ENABLE=0)"
    primary = configured_primary_backend(model_key)
    if not primary_is_watched(model_key):
        return False, (f"ABM_GEMINI_BACKEND={primary!r}: la sintesi non userebbe "
                       f"un backend sorvegliato dal breaker")
    if primary == "cloudflare" and not (
            env_str("ABM_CF_ACCOUNT_ID")
            and env_str("ABM_CF_API_TOKEN")):
        return False, "credenziali Cloudflare assenti"
    if primary == "openrouter" and not env_str("ABM_OPENROUTER_API_KEY"):
        return False, "chiave OpenRouter assente"
    if primary == "cloudflare" and not (GEMINI_MODELS.get(model_key) or {}).get("id_cloudflare"):
        return False, f"{model_key} non e' ospitato su Cloudflare"
    if primary == "openrouter" and not (GEMINI_MODELS.get(model_key) or {}).get("id_openrouter"):
        return False, f"{model_key} non e' ospitato su OpenRouter"
    if primary not in _EXTERNAL_BACKENDS and not _probe_targets(model_key):
        return False, f"credenziali Google assenti per {primary!r}"
    st = _backend_state.state(model_key)
    if not st.get("tripped_at"):
        return False, "nessun trip da riguadagnare"
    if not manual and st.get("trip_reason") not in _CF_PROBE_REASONS:
        return False, f"causa di trip non sondabile: {st.get('trip_reason')!r}"
    return True, ""


def _probe_targets(model_key):
    """Backend da misurare in una sonda: il primario e, se il modello e'
    sostituito da un altro, anche i suoi ripieghi caduti (basta che uno
    risponda per lasciare il sostituto)."""
    targets = [configured_primary_backend(model_key)]
    if _backend_state.state(model_key).get("substitute"):
        m = GEMINI_MODELS.get(model_key) or {}
        targets += [b for b in m.get("fallback_backends") or () if b not in targets]
    return [b for b in targets if _backend_ready(b, model_key)]


def _probe_call(model_key, backend):
    """Due parole su `backend`, audio buttato. Ritorna (pcm, None) oppure
    (None, motivo). Non solleva: gira in un thread di servizio."""
    try:
        out = _transport_for(backend)(
            final_text=_CF_PROBE_TEXT,
            voice_name=_CF_PROBE_VOICE,
            model_key=model_key,
            model_id=_external_model_id(model_key, backend),
            timeout_ms=_cf_probe_timeout_ms(),
            temperature=None,
        )
    except TransportError as te:
        # `content_rejected` su un testo nostro di due parole non e' un
        # guasto del backend, e dice comunque che il backend RISPONDE: la
        # richiesta e' arrivata fino al filtro contenuti. Trattarlo come
        # fallimento rimanderebbe il rientro di ore per il motivo sbagliato,
        # quindi vale come successo di raggiungibilita'.
        if te.kind == "content_rejected":
            print(f"[gemini-tts] sonda {model_key}: contenuto rifiutato ma "
                  f"backend raggiungibile, vale come rientro")
            return b"", None
        return None, str(te)[:200]
    except Exception as e:
        return None, f"{type(e).__name__}: {str(e)[:160]}"
    pcm = (out or {}).get("pcm") or b""
    return (pcm, None) if pcm else (None, "risposta senza audio")


def _probe_failed(model_key, detail, started, *, manual=False):
    """Registra una sonda fallita annotando quanto e' durata e con che tetto.

    Il motivo nudo ("timeout verso Cloudflare") non basta a decidere se il
    backend e' giu' o se e' la sonda a essere tarata troppo stretta: servono
    il tempo effettivamente speso e il timeout in vigore. Ritorna sempre
    "failed" cosi' che i chiamanti restino una riga sola.
    """
    elapsed = max(0.0, time.time() - started)
    budget = _cf_probe_timeout_ms() / 1000.0
    marca = " [manuale]" if manual else ""
    _backend_state.record_probe_failure(
        model_key,
        f"{detail} (dopo {elapsed:.1f}s, timeout {budget:.0f}s){marca}",
        # Con il modello sostituito l'utente sente un'altra voce: si ricontrolla
        # al primo intervallo, senza raddoppiare.
        max_delay_sec=(_cf_probe_first_sec()
                       if _backend_state.state(model_key).get("substitute")
                       else _cf_probe_max_sec()),
        keep_schedule=manual)
    return "failed"


def probe_cloudflare(model_key, *, manual=False):
    """Un tentativo di rientro su Cloudflare. Non solleva mai.

    La chiama il thread di sorveglianza quando `tts_backend_state.probe_due`
    dice che l'appuntamento e' scaduto. Bypassa `_resolve_backend` di
    proposito - quello risponde "vertex" proprio perche' il breaker e'
    scattato - e parla direttamente all'adapter Cloudflare: e' l'unico punto
    del codice autorizzato a farlo, ed e' sicuro solo perche' l'audio
    prodotto viene buttato via invece che consegnato a qualcuno.

    `manual=True` e' la stessa misura chiesta a mano dalla console admin
    (`action="probe"`), con due differenze, entrambe perche' un click non e'
    una scadenza: l'ammissibilita' salta le condizioni che descrivono il
    ritmo automatico (vedi `_cf_probe_eligible`) e un fallimento NON allunga
    l'appuntamento automatico. Senza la seconda, l'admin che controlla il
    backend piu' spesso lo farebbe ricontrollare piu' di rado, e bastavano
    pochi click per spingere la sonda automatica al tetto.

    Una sonda manuale non ammissibile non disarma nulla: il "disarmo" e' la
    risposta giusta per un appuntamento automatico che non ha piu' senso
    tenere, ma toglierlo perche' un admin ha premuto un pulsante mentre la
    configurazione era in mezzo a un deploy spegnerebbe il rientro
    automatico per sempre, in silenzio.

    Returns:
        "returned"  sonda riuscita, breaker resettato, modello su Cloudflare
        "failed"    sonda fallita, appuntamento raddoppiato (invariato se manuale)
        "partial"   primario ancora giu', ma un ripiego risponde di nuovo: il
                    modello lascia il sostituto, il trip resta
        "deferred"  non eseguita ora, appuntamento rimandato invariato
        "disarmed"  non piu' applicabile, sonda disarmata (il trip resta)
        "skipped"   sonda manuale non ammissibile, nulla toccato
    """
    ok, why = _cf_probe_eligible(model_key, manual=manual)
    if not ok:
        if manual:
            print(f"[gemini-tts] sonda manuale {model_key} non eseguita: {why}")
            return "skipped"
        _backend_state.clear_probe(model_key)
        print(f"[gemini-tts] sonda di rientro {model_key} disarmata: {why}")
        return "disarmed"

    # Credito dichiarato sotto soglia: una sonda direbbe solo cio' che gia'
    # sappiamo (il 402 arriverebbe comunque) e il rientro non dipende da noi
    # ma da una ricarica. Rimandata SENZA contarla come fallimento: allungare
    # il backoff durante un'attesa in cui non abbiamo misurato nulla
    # spingerebbe l'intervallo al tetto proprio mentre l'admin ricarica.
    # Solo per Cloudflare: il ledger e' il suo credito, e un suo residuo basso
    # non dice nulla di OpenRouter o dell'API key.
    primary = configured_primary_backend(model_key)
    try:
        if (primary == "cloudflare"
                and _backend_state.credit_check_enabled()
                and _backend_state.declared_balance_usd() > 0
                and _backend_state.credit_left_usd()
                <= _backend_state.credit_alert_threshold_usd()):
            _backend_state.defer_probe(model_key)
            print(f"[gemini-tts] sonda di rientro {model_key} rimandata: "
                  f"credito stimato sotto soglia, serve una ricarica")
            return "deferred"
    except Exception as e:
        # La contabilita' del credito e' osservabilita', non un cancello: se
        # si rompe, la sonda va fatta lo stesso, non saltata per sempre.
        print(f"[gemini-tts] sonda {model_key}: controllo credito fallito "
              f"(non-fatale): {e}")

    started = time.time()
    recovered, pcm, errors = None, b"", []
    for backend in _probe_targets(model_key) or [primary]:
        pcm, why = _probe_call(model_key, backend)
        if why is None:
            recovered = backend
            break
        errors.append((backend, why))
    if recovered != primary:
        detail = (errors[0][1] if len(errors) == 1
                  else "; ".join(f"{b}: {w[:90]}" for b, w in errors))
        if recovered is None:
            return _probe_failed(model_key, detail or "nessun canale pronto",
                                 started, manual=manual)
        _backend_state.backend_recovered(model_key, recovered)
        with _BACKEND_LOCK:
            _BACKEND.pop(model_key, None)
        _notify_return(model_key, _backend_state.probe_info(model_key)["attempts"],
                       _down_seconds(model_key), backend=recovered)
        _probe_failed(model_key, detail, started, manual=manual)
        return "partial"
    if not pcm:
        # Contenuto rifiutato: il backend risponde, nulla da addebitare.
        return _finish_cf_return(model_key, started)

    # La sonda e' audio vero prodotto da Cloudflare: si paga, quindi si
    # addebita. Un rientro che non passasse dal ledger farebbe divergere in
    # silenzio il residuo stimato dal saldo reale, ed e' proprio il numero su
    # cui si decide se ricaricare. Stessa derivazione di `synthesize`, perche'
    # Cloudflare non restituisce i token.
    try:
        secs = len(pcm) / float(AUDIO_SAMPLE_RATE * AUDIO_SAMPLE_WIDTH_BYTES
                                * AUDIO_CHANNELS)
        if primary == "cloudflare":
            # Il ledger locale e' quello del credito Cloudflare: OpenRouter
            # espone il saldo via API e non passa di qui.
            spesa = actual_cost_breakdown(
                estimate_input_tokens(_CF_PROBE_TEXT),
                int(round(secs * _audio_tokens_per_second(model_key))),
                model_key, "cloudflare")
            _backend_state.add_spend(model_key, spesa["total_usd"])
    except Exception as e:
        print(f"[gemini-tts] sonda {model_key}: addebito a ledger fallito "
              f"(non-fatale): {e}")

    return _finish_cf_return(model_key, started)


def _down_seconds(model_key):
    """Da quanto dura il trip in corso, None se non ricostruibile."""
    try:
        tripped = _backend_state.state(model_key).get("tripped_at") or ""
        if tripped:
            t0 = datetime.strptime(tripped, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=timezone.utc)
            return max(0.0, time.time() - t0.timestamp())
    except (ValueError, TypeError, OverflowError):
        pass
    return None


def _finish_cf_return(model_key, started_at):
    """Chiude un rientro riuscito: reset del breaker, invalidazione della
    cache in-process, notifica all'admin.

    La cache `_BACKEND` si svuota per TUTTI i modelli noti e con `pop`, mai
    scrivendoci un valore: e' la stessa disciplina del rientro manuale da
    console. Un `_set_backend(model_key, "cloudflare")` qui scavalcherebbe
    `_resolve_backend`, cioe' la configurazione dichiarata e la presenza di
    `id_cloudflare`, inchiodando su Cloudflare anche un modello che
    Cloudflare non ospita.

    Le misure per l'email si leggono PRIMA del reset: dopo, `tripped_at` e i
    contatori della sonda non esistono piu'.
    """
    info = _backend_state.probe_info(model_key)
    giu_da = _down_seconds(model_key)

    _backend_state.reset(model_key)
    with _BACKEND_LOCK:
        for noto in GEMINI_MODELS:
            _BACKEND.pop(noto, None)
        _BACKEND.pop(_BACKEND_DEFAULT_KEY, None)
    print(f"[gemini-tts] RIENTRO {model_key} su "
          f"{configured_primary_backend(model_key)}: sonda riuscita in "
          f"{time.time() - started_at:.1f}s dopo {info['attempts']} tentativi "
          f"falliti")

    _notify_return(model_key, info["attempts"], giu_da)
    return "returned"


def _notify_return(model_key, attempts, down_seconds, **partial):
    """Avvisa l'admin del rientro. `backend=` solo se il rientro e' parziale:
    su un ripiego, con il primario ancora giu'."""
    if _backend_return_notifier is None:
        return
    try:
        _backend_return_notifier(model_key, attempts, down_seconds, **partial)
    except Exception as e:
        # Come per la notifica di switch: il rientro e' gia' avvenuto,
        # l'email e' un di piu', ma un fallimento silenzioso no.
        print(f"[gemini-tts] ATTENZIONE: notifica di rientro fallita per "
              f"model_key={model_key}: {e}")


def _transport_for(backend):
    """Adapter di trasporto corrispondente al backend risolto.

    I canali Google ricevono il backend esplicito, mai riletto dalla cache: la
    sonda misura un canale mentre il modello gira su un altro, e un thread puo'
    spostarlo fra la scelta del backend e la creazione del client.
    """
    if backend == "cloudflare":
        return _transport.cloudflare_call
    if backend == "openrouter":
        return _transport.openrouter_call
    return functools.partial(_vertex_transport_call, backend=backend)


def _external_model_id(model_key, backend):
    """Id del modello presso il backend che esegue la chiamata."""
    m = GEMINI_MODELS[model_key]
    if backend == "cloudflare":
        return m.get("id_cloudflare")
    if backend == "openrouter":
        return m.get("id_openrouter")
    return _resolve_model_id(model_key, backend)


def _or_timeout_ms(model_key):
    """Timeout HTTP verso OpenRouter: mai sotto quello del modello.

    Probe 12/10/2026: 8-20 s per chunk da 300-450 caratteri, 63 s per 4000.
    """
    return max(_i("ABM_OR_TIMEOUT_MS", 60000), _http_timeout_ms(model_key))


def _or_429_pause_sec():
    """Pausa sul primo 429 in una chiamata (0 = spenta): OpenRouter, e i
    canali Google quando sono sorvegliati dal breaker.

    Job mudQVE2U287ipdYWV4jLcw (22/10/2026 20:12): tre 429 sullo stesso chunk
    in 7 s, senza Retry-After, con il backoff di 2 e 4 s, hanno fatto scattare
    il breaker e spostato flash38 sull'API key per i 16 minuti della sonda,
    per un limite gia' passato. Il primo 429 si aspetta e non conta: conta
    solo il 429 che persiste dopo la pausa.
    """
    return _f("ABM_OR_429_PAUSE_SEC", 60.0, floor=0.0)


def _trip_to_fallback(model_key, *, reason, detail, job_id):
    """Fa scattare il breaker e sposta il modello sul suo ripiego
    (`fallback_backends` del catalogo: Vertex di default, OpenRouter per
    flash31). Se cade anche il ripiego si passa al successivo e, finiti i
    backend, al modello sostituto (`chunk_fallback_model`): il trip su disco
    resta il primo, gli altri si aggiungono (`trip_next`).

    L'email parte solo al primo chiamante per ogni backend caduto: con piu'
    job in corso N thread scoprono l'avaria insieme, e `trip()`/`trip_next()`
    sono idempotenti sotto lock.

    Raises:
        GeminiUnavailable: se non resta nulla di pronto (spec §4.4 p.4). Il
            trip e' comunque persistito e la notifica comunque inviata PRIMA
            di sollevare: e' proprio il caso in cui l'admin deve sapere che
            il backend e' caduto e che non c'e' rete di sicurezza sotto.
    """
    # Prontezza decisa in un solo posto, la stessa che usa _resolve_backend:
    # il percorso di emergenza e' il momento peggiore per divergere.
    failed = trip_backend(reason)
    already = _down_backends(model_key)
    target = _fallback_target(model_key, failed=failed)
    substitute = None if target else _ready_substitute(model_key)
    first = _backend_state.trip(model_key, reason=reason, detail=detail,
                                job_id=job_id, active=target or "vertex",
                                substitute=substitute)
    if not first and failed and failed not in already:
        first = _backend_state.trip_next(
            model_key, failed, detail=detail, substitute=substitute,
            active=target or failed)
    ready = bool(target or substitute)
    if target:
        _set_backend(model_key, target)
    else:
        # Nessun altro backend: con un sostituto la cache si svuota e decide
        # `active_substitute`; senza, il modello resta disabilitato invece di
        # essere marcato "vertex" e finire in un KeyError dentro _get_client.
        with _BACKEND_LOCK:
            if substitute:
                _BACKEND.pop(model_key, None)
            else:
                _BACKEND[model_key or _BACKEND_DEFAULT_KEY] = False
        print(f"[gemini-tts] {model_key}: nessun altro backend pronto, "
              + (f"si passa al modello {substitute}" if substitute else "DISABILITATO"))

    if first:
        # Appuntamento per il rientro, fissato una sola volta (`first`): con
        # N thread che scoprono l'avaria insieme, ri-armare a ogni scatto
        # rimanderebbe la prima sonda a ogni chiamata. Solo le cause
        # MISURATE sono sondabili (vedi `_CF_PROBE_REASONS`); per le altre
        # non si arma nulla e il rientro resta quello manuale da console.
        #
        # Va PRIMA della notifica, non dopo: l'email di switch annuncia
        # all'admin quando cadra' la prima sonda, e lo legge dallo stato
        # persistito. Armare dopo la manderebbe a dire "nessuna sonda".
        if _cf_probe_enabled() and reason in _CF_PROBE_REASONS:
            fra = _cf_probe_first_sec()
            _backend_state.schedule_probe(model_key, fra)
            print(f"[gemini-tts] rientro automatico di {model_key} armato: "
                  f"prima sonda fra {fra}s")

    if first and _backend_switch_notifier is not None:
        # `notified` deve riflettere che il tentativo c'e' stato, non che sia
        # andato a buon fine (rilievo minor, fix-1): un notifier che fallisce
        # non deve lasciare lo stato persistito com se nessuno avesse mai
        # provato ad avvisare l'admin. Per questo mark_notified() e' fuori
        # dal try che protegge la sola chiamata al notifier.
        try:
            _backend_switch_notifier(model_key, reason, detail, job_id)
        except Exception as e:
            # Un guasto nella notifica non deve fermare il job: il failover
            # e' gia' avvenuto, l'email e' un di piu'. Ma va loggato in modo
            # visibile: un'email admin che fallisce silenziosamente e'
            # proprio il caso in cui l'osservabilita' conta di piu'.
            print(f"[gemini-tts] ATTENZIONE: notifica di switch backend "
                  f"fallita per model_key={model_key}: {e}")
        _backend_state.mark_notified(model_key)

    if not ready:
        raise GeminiUnavailable(
            f"Backend primario fuori uso per {model_key} ({reason}) e nessun "
            f"ripiego configurato: nessun backend Gemini disponibile")


# Nome storico, usato dai test e dai commenti: resta come alias.
_trip_to_vertex = _trip_to_fallback


USD_EUR_RATE = _pricing.usd_eur_rate()
# Commissioni PayPal: non entrano piu' nel prezzo Gemini (il listino €/ora le
# comprende). Restano per il calcolo della fee nell'audit admin e per Speechify.
PAYPAL_FIXED_FEE_EUR = _f("ABM_GEMINI_PAYPAL_FIXED_FEE_EUR", 0.34)
PAYPAL_PERCENT_FEE = _f("ABM_GEMINI_PAYPAL_PERCENT_FEE", 3.4)
FREE_THRESHOLD_EUR = _f("ABM_GEMINI_FREE_THRESHOLD_EUR", 0.50)
PREVIEW_CAP_PER_DAY = int(_f("ABM_GEMINI_PREVIEW_CAP_PER_DAY", 3))
PREVIEW_WINDOW_SECONDS = int(_f("ABM_GEMINI_PREVIEW_WINDOW_SEC", 300))

# === Rate limiting & retry tuning (Tier 1 friendly) =========================
# Free tier defaults qui sotto sono prudenti; alza i valori se hai billing
# attivo (vedi .env.gemini.tier1.example). I valori vengono letti a ogni call
# (no caching) per supportare reload a runtime durante test.

# Max attempts e backoff
SYNTH_MAX_ATTEMPTS_DEFAULT = 3

# Throttle RPM (millisecondi minimi fra due chiamate consecutive per modello).
# Precedenza: ABM_GEMINI_RPM_<KEY> (>0) -> ABM_GEMINI_MIN_INTERVAL_<KEY>_MS
# (alias storico) -> default_rpm del catalogo. 0 = nessun throttle.
def _min_interval_ms(model_key):
    sfx = _model_env_suffix(model_key)
    rpm = _i(f"ABM_GEMINI_RPM_{sfx}", 0)
    if rpm > 0:
        return int(math.ceil(60000.0 / rpm))
    if env_str(f"ABM_GEMINI_MIN_INTERVAL_{sfx}_MS"):
        return _i(f"ABM_GEMINI_MIN_INTERVAL_{sfx}_MS", 0)
    default_rpm = int((GEMINI_MODELS.get(model_key) or {}).get("default_rpm", 0) or 0)
    return int(math.ceil(60000.0 / default_rpm)) if default_rpm > 0 else 0


# RPD safety cap per modello. 0 = nessun cap locale.
def _rpd_cap(model_key):
    default = int((GEMINI_MODELS.get(model_key) or {}).get("default_rpd", 0) or 0)
    return _i(f"ABM_GEMINI_RPD_{_model_env_suffix(model_key)}", default)


def _rpd_safety_reserve():
    return _i("ABM_GEMINI_RPD_SAFETY_RESERVE", 0)


# Retry policy
def _synth_max_attempts():
    return _i("ABM_GEMINI_SYNTH_MAX_ATTEMPTS", SYNTH_MAX_ATTEMPTS_DEFAULT)


def _retry_honor_delay():
    return _b("ABM_GEMINI_RETRY_HONOR_DELAY", True)


def _retry_max_wait_sec():
    return _i("ABM_GEMINI_RETRY_MAX_WAIT_SEC", 60)


def _abort_on_daily_quota():
    # Free tier: True (inutile riprovare se retry è ore). Tier 1: False.
    return _b("ABM_GEMINI_ABORT_ON_QUOTA", True)


# === Quality tuning =========================================================
# Lo strumento e` pensato per Gemini Tier 2/3 (RPD elevato): privilegiamo
# stabilita` acustica e prosodia uniforme rispetto al numero di richieste.
# Defaults: temperature 0.75 (riduce deriva metallica sui chunk lunghi),
# gap 250 ms tra chunk consecutivi (respiro naturale al confine). Ogni
# parametro e` override-abile via env dedicata.
def _temperature():
    """Temperature passata al GenerateContentConfig. Default 0.75.
    Override: ABM_GEMINI_TEMPERATURE (float, accetta virgola decimale)."""
    return _f("ABM_GEMINI_TEMPERATURE", 0.75)


def _silence_max_gap_sec():
    """Tratto muto massimo (s) tollerato dentro un audio Gemini. Default 8.0.
    Override: ABM_GEMINI_SILENCE_MAX_GAP_SEC; 0 disattiva lo scarto.

    Nessuna pausa di lettura supera pochi secondi: un tratto piu' lungo e' il
    difetto di flash38 a temperatura bassa (voce per ~1,5 s, poi silenzio
    fino al limite di token), non una pausa."""
    return _f("ABM_GEMINI_SILENCE_MAX_GAP_SEC", 8.0, floor=0.0)


def _silence_min_voiced_ratio():
    """Quota minima di audio udibile. Default 0.25.
    Override: ABM_GEMINI_SILENCE_MIN_VOICED (0-1, accetta virgola)."""
    return _f("ABM_GEMINI_SILENCE_MIN_VOICED", 0.25, floor=0.0, ceil=1.0)


# Finestra da 100 ms udibile se il picco supera ~-30 dBFS: la voce letta sta
# ben sopra, il fruscio di fondo del modello ben sotto.
_SILENCE_WINDOW_SEC = 0.1
_SILENCE_PEAK = 1000
# Sotto questa durata il profilo non e' significativo (un titolo breve).
_SILENCE_MIN_AUDIO_SEC = 3.0


def silence_profile(pcm):
    """(durata_s, quota_udibile, tratto_muto_max_s) di un PCM 16 bit mono."""
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    if sys.byteorder == "big":
        samples.byteswap()
    n = len(samples)
    if not n:
        return 0.0, 0.0, 0.0
    win = int(AUDIO_SAMPLE_RATE * _SILENCE_WINDOW_SEC)
    voiced = run = longest = windows = 0
    for i in range(0, n, win):
        part = samples[i:i + win]
        windows += 1
        if max(part) > _SILENCE_PEAK or -min(part) > _SILENCE_PEAK:
            voiced += 1
            run = 0
        else:
            run += 1
            longest = max(longest, run)
    return (n / float(AUDIO_SAMPLE_RATE), voiced / float(windows),
            longest * _SILENCE_WINDOW_SEC)


def mostly_silent_reason(pcm):
    """Motivo dello scarto se l'audio e' (quasi) muto, altrimenti None."""
    max_gap = _silence_max_gap_sec()
    if max_gap <= 0:
        return None
    dur, voiced, gap = silence_profile(pcm)
    if dur < _SILENCE_MIN_AUDIO_SEC:
        return None
    if gap >= max_gap:
        return f"silent gap {gap:.1f}s in {dur:.1f}s of audio"
    if voiced < _silence_min_voiced_ratio():
        return f"only {voiced:.0%} audible in {dur:.1f}s of audio"
    return None


def inter_chunk_gap_ms():
    """Silenzio (ms) inserito tra chunk PCM consecutivi in concatenazione.
    Default 100. Override: ABM_GEMINI_INTER_CHUNK_GAP_MS (intero >= 0).

    NB: i chunk Gemini hanno trailing silence naturale variabile (50-1500 ms).
    Il trim trailing-silence (vedi trim_tail_ms()) li normalizza prima della
    concat, quindi un gap basso (100 ms) e' sufficiente come respiro acustico.
    Storicamente era 250 ms: causava pause percepibili di "qualche secondo"
    quando si sommava al trailing residuo non trimmato."""
    return max(0, _i("ABM_GEMINI_INTER_CHUNK_GAP_MS", 100))


def trim_tail_ms():
    """Cap massimo (ms) di silenzio finale da rimuovere a ogni PCM chunk Gemini.
    Default 800. Override: ABM_GEMINI_TRIM_TAIL_MS (intero >= 0). 0 = disabilita."""
    return max(0, _i("ABM_GEMINI_TRIM_TAIL_MS", 800))


def trim_tail_threshold():
    """Soglia ampiezza (0-32767) sotto cui un sample int16 e' considerato silenzio.
    Default 200 (≈ -44 dB). Override: ABM_GEMINI_TRIM_TAIL_THRESHOLD."""
    return max(0, min(32767, _i("ABM_GEMINI_TRIM_TAIL_THRESHOLD", 200)))


class GeminiQuotaExhausted(RuntimeError):
    """Sollevata quando l'errore 429 è daily-quota e ABORT_ON_QUOTA è True,
    oppure quando il cap RPD locale è raggiunto. Il chiamante può intercettare
    per sospendere il job invece di silenziare il chunk."""

    def __init__(self, message, retry_after_sec=None, reason="quota"):
        super().__init__(message)
        self.retry_after_sec = retry_after_sec
        self.reason = reason


class GeminiUnavailable(RuntimeError):
    """Sollevata da synthesize() quando is_available() è False (kill-switch
    attivo o capability assente). È un errore locale, istantaneo e permanente
    per il processo: il chiamante NON deve silenziare il chunk e proseguire
    (incidente 2026-06: 1905/1905 chunk silenziati in 1s su un job recuperato
    al boot con kill-switch stantio), deve abortire il job (failed + refund).
    Sottoclasse di RuntimeError per retro-compatibilità con i caller che
    intercettavano il vecchio RuntimeError."""

# Direttive di velocita` in linguaggio naturale (Gemini comprende molto meglio
# linguaggio naturale di tag come [slow]/[fast]). 7 step coprono la corsa del
# slider UI (-30% .. +30% a passi di 10%).
_GEMINI_RATE_DIRECTIVES = {
    -3: "Read this text very slowly, with deliberate, measured pacing and long pauses between sentences.",
    -2: "Read this text slowly, taking your time and articulating clearly.",
    -1: "Read this text at a slightly relaxed, slower than normal pace.",
     0: "",
     1: "Read this text at a slightly brisk pace, a bit faster than normal.",
     2: "Read this text at a quick, energetic pace.",
     3: "Read this text very quickly, with rapid pacing and minimal pauses.",
}

GEMINI_VOICE_NAMES = [
    "Achernar", "Achird", "Algenib", "Algieba", "Alnilam",
    "Aoede", "Autonoe", "Callirrhoe", "Charon", "Despina",
    "Enceladus", "Erinome", "Fenrir", "Gacrux", "Iapetus",
    "Kore", "Laomedeia", "Leda", "Orus", "Pulcherrima",
    "Puck", "Rasalgethi", "Sadachbia", "Sadaltager", "Schedar",
    "Sulafat", "Umbriel", "Vindemiatrix", "Zephyr", "Zubenelgenubi",
]

# Gender ufficiale Google per le voci Gemini TTS (Female / Male).
# Fonte: doc Google AI Studio - elenco voci Gemini 2.5/3.1 Flash TTS.
GEMINI_VOICE_GENDER = {
    "Achernar":     "Female",
    "Achird":       "Male",
    "Algenib":      "Male",
    "Algieba":      "Male",
    "Alnilam":      "Male",
    "Aoede":        "Female",
    "Autonoe":      "Female",
    "Callirrhoe":   "Female",
    "Charon":       "Male",
    "Despina":      "Female",
    "Enceladus":    "Male",
    "Erinome":      "Female",
    "Fenrir":       "Male",
    "Gacrux":       "Female",
    "Iapetus":      "Male",
    "Kore":         "Female",
    "Laomedeia":    "Female",
    "Leda":         "Female",
    "Orus":         "Male",
    "Pulcherrima":  "Female",
    "Puck":         "Male",
    "Rasalgethi":   "Male",
    "Sadachbia":    "Male",
    "Sadaltager":   "Male",
    "Schedar":      "Male",
    "Sulafat":      "Female",
    "Umbriel":      "Male",
    "Vindemiatrix": "Female",
    "Zephyr":       "Female",
    "Zubenelgenubi": "Male",
}


def _gender_icon(gender):
    """Icona unicode per gender (allineata con catalogo Edge)."""
    if gender == "Female":
        return "♀"  # ♀
    if gender == "Male":
        return "♂"  # ♂
    return ""


def eur_per_audio_hour(model_key):
    """Listino all'utente: EUR per ora di audio stimata, per modello.

    Decisione commerciale (12/10/2026), non una derivata del costo: la tariffa
    comprende gia' commissioni PayPal e margine, e non cambia quando cambia
    il backend che esegue o il listino del fornitore. Override:
    ABM_GEMINI_<PREFIX>_EUR_PER_AUDIO_HOUR.
    """
    m = GEMINI_MODELS.get(model_key)
    if m is None:
        raise ValueError(f"Unknown model_key: {model_key}")
    val = _f(f"ABM_GEMINI_{m['env_prefix']}_EUR_PER_AUDIO_HOUR",
             m["eur_per_audio_hour_default"])
    return val if val > 0 else m["eur_per_audio_hour_default"]


def list_chars_per_second(language=None):
    """Caratteri al secondo con cui il LISTINO converte il testo in ore di audio.

    Tabella fissa per lingua (LANG_BASELINE_RATE, misurata sui job reali) con
    override ABM_GEMINI_CHARS_PER_SEC_<LANG>: stesso libro, stesso prezzo,
    sempre. Il rate empirico del log (get_empirical_rate) non entra nel
    prezzo: serve alla stima del costo provider e alla calibrazione di questa
    tabella, che si aggiorna a mano dall'audit (recalc-params).
    """
    lang = (language or "")[:2].lower()
    base = baseline_rate(lang)
    if not lang:
        return base
    val = _f(f"ABM_GEMINI_CHARS_PER_SEC_{lang.upper()}", base)
    return val if val > 0 else base


def speed_factor(rate_pct=0):
    """Fattore di velocita' dallo slider: -20% -> 0.8 (audio piu' lungo)."""
    rp = max(-50, min(50, int(_parse_rate_pct(rate_pct))))
    return max(0.5, 1.0 + (rp / 100.0))


def list_audio_seconds(text, language=None, rate_pct=0):
    """Secondi di audio su cui si calcola il PREZZO: tabella fissa per lingua,
    scalata dalla velocita' scelta. Deterministica."""
    norm = _normalize_text(text)
    if not norm:
        return 0.0
    return len(norm) / list_chars_per_second(language) / speed_factor(rate_pct)


def _cf_topup_fee():
    """Commissione pagata per comprare il credito AI Gateway.

    Si paga comprando il credito, non spendendolo: il saldo cala dell'addebito
    nudo, il costo per noi e' l'addebito piu' questa commissione.
    """
    return _f("ABM_CF_CREDIT_TOPUP_FEE", 0.05)


def _cf_effective(rate):
    """Tariffa Cloudflare comprensiva della commissione di ricarica."""
    return rate * (1.0 + _cf_topup_fee())


def _model_may_use_cloudflare(model_key):
    """True se la CONFIGURAZIONE permette a questo modello di girare su Cloudflare.

    Guarda la configurazione, non il backend attivo ne' lo stato del breaker:
    serve a sapere quali backend possono addebitare un job (riserva di budget
    nel caso peggiore), non chi sta eseguendo adesso.
    """
    if configured_primary_backend(model_key) != "cloudflare":
        return False
    m = GEMINI_MODELS.get(model_key) or {}
    return bool(m.get("id_cloudflare")) and m.get("cf_output_usd_per_mtok") is not None


def _or_topup_fee():
    """Commissione sull'acquisto del credito OpenRouter (5,5% via Stripe,
    minimo $0.80). Come per Cloudflare: si paga comprando, non spendendo."""
    return _f("ABM_OR_CREDIT_TOPUP_FEE", 0.055)


def _or_effective(rate):
    """Tariffa OpenRouter comprensiva della commissione di ricarica."""
    return rate * (1.0 + _or_topup_fee())


def _model_may_use_openrouter(model_key):
    """True se la configurazione puo' far girare il modello su OpenRouter:
    come primario, o come ripiego del breaker (chiave presente)."""
    m = GEMINI_MODELS.get(model_key) or {}
    if not m.get("id_openrouter") or m.get("or_output_usd_per_mtok") is None:
        return False
    if configured_primary_backend(model_key) == "openrouter":
        return True
    return ("openrouter" in (m.get("fallback_backends") or ())
            and _openrouter_ready(model_key))


# IVA 22% come costo non detraibile: la fatturano Vertex e l'API key (Google
# Ireland), non Cloudflare. Le env di costo sono il listino netto e l'IVA si
# somma qui. Solo contabilita': il prezzo all'utente non ne dipende.
# Sintesi in batch sull'API key (gemini_batch, solo catalogo): stessa fattura
# Google, a meta' listino ("Batch API usage is priced at 50% of the standard
# interactive API cost", listino Gemini API, 05/11/2026).
BATCH_BACKEND = "apikey-batch"
_BATCH_PRICE_FACTOR = 0.5

_VAT_BACKENDS = ("vertex", "apikey", BATCH_BACKEND)


def vat_percent():
    return max(0.0, _f("ABM_GEMINI_VAT_PERCENT", 22.0))


def or_vat_percent():
    """IVA/sales tax sull'acquisto del credito OpenRouter, in percentuale.

    Dal 16/10/2026 OpenRouter (Stripe Tax) addebita una tassa sulla ricarica,
    calcolata su credito + commissione: dalla ricevuta, `tassa / (credito +
    service fee) x 100` (100 $ + 5,50 $ di fee -> 5,28 $ = 5,0%, ricevuta del
    16/10/2026, da cui il default). Da riallineare se la fattura cambia.
    """
    return max(0.0, _f("ABM_OR_CREDIT_VAT_PERCENT", 5.0))


def _vat_factor(backend):
    """Moltiplicatore IVA del backend. None = backend non risolto: si assume
    un backend Google (caso peggiore per il costo). OpenRouter ha la sua
    aliquota (tassa sulla ricarica, applicata sopra la commissione); Cloudflare
    nessuna."""
    if backend is None or backend in _VAT_BACKENDS:
        return 1.0 + vat_percent() / 100.0
    if backend == "openrouter":
        return 1.0 + or_vat_percent() / 100.0
    return 1.0


def _net_rates(model_key, backend):
    """(input, output) USD/Mtok REALMENTE sostenute dal backend che ha eseguito.

    Tariffe nette, senza IVA. Contabilita', mai prezzo: e' l'unico numero con
    cui ha senso riconciliare la spesa e misurare il margine vero.
    """
    if model_key not in GEMINI_MODELS:
        raise ValueError(f"Unknown model_key: {model_key}")
    m = GEMINI_MODELS[model_key]
    if backend == "cloudflare" and m.get("cf_output_usd_per_mtok") is not None:
        return (_cf_effective(m["cf_input_usd_per_mtok"]),
                _cf_effective(m["cf_output_usd_per_mtok"]))
    if backend == "openrouter" and m.get("or_output_usd_per_mtok") is not None:
        return (_or_effective(m["or_input_usd_per_mtok"]),
                _or_effective(m["or_output_usd_per_mtok"]))
    if backend == BATCH_BACKEND:
        return (m["input_usd_per_mtok"] * _BATCH_PRICE_FACTOR,
                m["output_usd_per_mtok"] * _BATCH_PRICE_FACTOR)
    return m["input_usd_per_mtok"], m["output_usd_per_mtok"]


def actual_rates(model_key, backend):
    """(input, output) USD/Mtok REALMENTE sostenute, IVA inclusa dove dovuta.

    Serve alla contabilita', non al listino: e' l'unico numero con cui ha senso
    riconciliare la spesa e misurare il margine vero.
    """
    n_in, n_out = _net_rates(model_key, backend)
    f = _vat_factor(backend)
    return n_in * f, n_out * f


def parse_voice_id(voice_id):
    """Estrae (model_key, model_full_id, voice_name) da 'gemini:flash31:Zephyr'.

    Raises ValueError se formato non valido, modello sconosciuto o voce sconosciuta.
    """
    if not _is_gemini_voice(voice_id):
        raise ValueError(f"Invalid Gemini voice ID format: {voice_id!r}")
    parts = voice_id.split(":")
    if len(parts) != 3:
        raise ValueError(f"Invalid Gemini voice ID format: {voice_id!r} (expected 'gemini:<model>:<voice>')")
    _, model_key, voice_name = parts
    if model_key not in GEMINI_MODELS:
        raise ValueError(f"Unknown Gemini model: {model_key!r} (allowed: {list(GEMINI_MODELS.keys())})")
    if voice_name not in GEMINI_VOICE_NAMES:
        raise ValueError(f"Unknown Gemini voice: {voice_name!r}")
    return model_key, _resolve_model_id(model_key), voice_name


# Lingue ufficialmente supportate da Gemini TTS (Google AI Studio docs):
# 24 locali ufficiali + zh-CN legacy (presente da prima della formalizzazione
# del catalogo Google; mantenuto perche` empiricamente funziona).
# Fonte: https://ai.google.dev/gemini-api/docs/speech-generation#languages
SUPPORTED_UI_LANGUAGES = [
    "it", "en", "fr", "es", "de", "pt", "nl", "pl", "ro", "tr",
    "ru", "uk", "ja", "ko", "zh",
    "hi", "ar", "bn", "mr", "ta", "te", "th", "id", "vi",
]
_LANG_LOCALE = {
    "it": "it-IT", "en": "en-US", "fr": "fr-FR", "es": "es-ES",
    "de": "de-DE", "pt": "pt-BR", "nl": "nl-NL", "pl": "pl-PL",
    "ro": "ro-RO", "tr": "tr-TR",
    "ru": "ru-RU", "uk": "uk-UA",
    "ja": "ja-JP", "ko": "ko-KR", "zh": "zh-CN",
    "hi": "hi-IN", "ar": "ar-EG", "bn": "bn-BD", "mr": "mr-IN",
    "ta": "ta-IN", "te": "te-IN", "th": "th-TH",
    "id": "id-ID", "vi": "vi-VN",
}

# Nome lingua leggibile (in inglese) per la direttiva di accento. Gemini TTS
# comprende meglio direttive in linguaggio naturale: indicare la lingua per nome
# ancora l'accento ed evita che chunk diversi (ogni chiamata e' stateless) vengano
# letti con varianti regionali differenti. Le lingue dell'ultima riga non sono in
# SUPPORTED_UI_LANGUAGES ma Gemini le legge (inserto dei libri gratuiti,
# free_intro): senza nome il ceco usciva letto da slovacco (10/11/2026).
LANG_DISPLAY_NAME = {
    "it": "Italian", "en": "English", "fr": "French", "es": "Spanish",
    "de": "German", "pt": "Portuguese", "nl": "Dutch", "pl": "Polish",
    "ro": "Romanian", "tr": "Turkish", "ru": "Russian", "uk": "Ukrainian",
    "ja": "Japanese", "ko": "Korean", "zh": "Chinese", "hi": "Hindi",
    "ar": "Arabic", "bn": "Bengali", "mr": "Marathi", "ta": "Tamil",
    "te": "Telugu", "th": "Thai", "id": "Indonesian", "vi": "Vietnamese",
    "cs": "Czech", "sv": "Swedish", "da": "Danish", "nb": "Norwegian Bokmål",
    "fi": "Finnish", "el": "Greek", "hu": "Hungarian", "he": "Hebrew",
    "ca": "Catalan", "bg": "Bulgarian",
}

# Catalogo varianti di accento per lingua. Solo le lingue con varianti regionali
# rilevanti hanno piu` di una voce qui (e quindi il selettore UI). Tutte le altre
# vengono comunque ancorate al loro nome lingua (vedi build_accent_directive) per
# eliminare la deriva di accento tra chunk. Ogni entry: (code, descrizione naturale
# inglese per il prompt). Il PRIMO elemento e' il default della lingua.
#
# NB: il frontend (static/js/app/preview.js, _ACCENT_CATALOG) replica le coppie
# lingua->codici per popolare il dropdown. Mantenere i due elenchi allineati.
ACCENT_VARIANTS = {
    "en": [
        ("us", "American English (United States accent)"),
        ("gb", "British English (United Kingdom accent)"),
        ("au", "Australian English"),
        ("in", "Indian English"),
    ],
    "es": [
        ("es", "European Spanish (Castilian, from Spain)"),
        ("419", "Latin American Spanish"),
    ],
    "pt": [
        ("br", "Brazilian Portuguese"),
        ("pt", "European Portuguese (from Portugal)"),
    ],
    "fr": [
        ("fr", "French from France (Metropolitan French)"),
        ("ca", "Canadian French"),
    ],
    "zh": [
        ("cn", "Mandarin Chinese with a Mainland China accent"),
        ("tw", "Mandarin Chinese with a Taiwan accent"),
    ],
    "de": [
        ("de", "Standard German (Hochdeutsch, from Germany)"),
        ("at", "Austrian German"),
        ("ch", "Swiss German accent"),
    ],
    "ar": [
        ("eg", "Egyptian Arabic"),
        ("sa", "Modern Standard Arabic"),
        ("ae", "Gulf Arabic"),
    ],
}


def accent_options(language):
    """Lista [(code, descrizione)] delle varianti di accento per la lingua.

    Restituisce [] per lingue mono-variante (nessun selettore UI). Usato dal
    frontend/diagnostica per sapere se mostrare il dropdown accento.
    """
    lang = _norm_lang(language)
    return list(ACCENT_VARIANTS.get(lang, []))


def default_accent_code(language):
    """Codice accento di default per la lingua (primo del catalogo), o None."""
    opts = accent_options(language)
    return opts[0][0] if opts else None


def build_accent_directive(language, accent_code=None):
    """Direttiva naturale che ancora l'accento di lettura per la lingua data.

    Prefissata (in synthesize) dentro il blocco [style: ...] a OGNI chunk, cosi`
    tutti i chunk condividono lo stesso accento (senza, ogni chiamata stateless
    sceglie una variante regionale diversa -> deriva udibile tra i chunk).

    Per le lingue del catalogo ACCENT_VARIANTS usa la variante richiesta (o il
    default se `accent_code` e' assente/non valido). Per le lingue mono-variante
    note ancora al nome lingua. Restituisce '' per lingue sconosciute (nessun
    ancoraggio possibile).
    """
    lang = _norm_lang(language)
    opts = ACCENT_VARIANTS.get(lang)
    if opts:
        valid = {c: d for c, d in opts}
        code = (accent_code or "").strip().lower()
        if code not in valid:
            code = opts[0][0]  # default lingua
        return f"Read in {valid[code]}, keeping one consistent accent throughout."
    name = LANG_DISPLAY_NAME.get(lang)
    if name:
        return f"Read in {name}, keeping one consistent accent throughout."
    return ""


def model_enabled(model_key):
    """True se il modello Gemini e' abilitato (ABM_<MODELLO>_ENABLE)."""
    return _premium_model_enabled(model_key)


def enabled_model_keys():
    """Model key Gemini attualmente offerti, nell'ordine di GEMINI_MODELS.

    Un modello spento resta pienamente funzionante lato sintesi/accounting
    (job gia' pagati o in recovery proseguono): sparisce solo dal catalogo e
    dagli ingressi HTTP.
    """
    return [k for k in GEMINI_MODELS if model_enabled(k)]


def get_voices():
    """Catalogo voci Gemini per lingua.

    Le voci Gemini sono multilingue: ogni voce appare sotto ogni lingua UI
    supportata. 30 voci x 2 modelli = 60 entry per lingua.

    I modelli disattivati via `ABM_<MODELLO>_ENABLE=false` non compaiono nel
    catalogo (vedi enabled_model_keys()).

    Returns:
        dict {lang_code: [voice_entry, ...]}
    """
    out = {}
    # Ordina: prima tutte le Female, poi tutte le Male (per coerenza con
    # l'optgroup label="♀|♂" del combo Edge).
    sorted_names = sorted(
        GEMINI_VOICE_NAMES,
        key=lambda n: (0 if GEMINI_VOICE_GENDER.get(n) == "Female" else 1, n),
    )
    enabled = enabled_model_keys()
    for lang in SUPPORTED_UI_LANGUAGES:
        locale = _LANG_LOCALE.get(lang, lang)
        lang_voices = []
        for model_key, model_info in GEMINI_MODELS.items():
            # Modello spento dall'admin via ABM_<MODELLO>_ENABLE=false: fuori
            # dal catalogo, quindi invisibile nella UI e in /api/voices.
            if model_key not in enabled:
                continue
            for voice_name in sorted_names:
                gender = GEMINI_VOICE_GENDER.get(voice_name, "")
                lang_voices.append({
                    "id": f"gemini:{model_key}:{voice_name}",
                    "name": f"{voice_name} ({model_info['label']})",
                    "locale": locale,
                    "engine": "gemini",
                    "model_key": model_key,
                    "model_label": model_info["label"],
                    "gender": gender,
                    "gender_icon": _gender_icon(gender),
                })
        out[lang] = lang_voices
    return out


def _normalize_text(text):
    """Collassa whitespace/newline a singolo spazio e fa strip.

    Necessario perche` len(text) viene usato come proxy del numero di caratteri
    "parlati": senza questa normalizzazione, formattazione (newline tra paragrafi,
    indentazione) gonfia il conteggio e disallinea le stime durata/costo dalle
    stime word-count.
    """
    if not text:
        return ""
    return re.sub(r'\s+', ' ', text).strip()


def estimate_input_tokens(text, language="it"):
    """Stima token input dal testo. Usa CHARS_PER_TOKEN_BY_LANG."""
    norm = _normalize_text(text)
    if not norm:
        return 0
    ratio = CHARS_PER_TOKEN_BY_LANG.get(language, CHARS_PER_TOKEN_BY_LANG["default"])
    return int(len(norm) / ratio)


def _rate_pct_to_step(rate_pct):
    """Converte percentuale (-30..+30) o stringa ('+10%') a step intero [-3, +3].
    Alias di `voice_utils.rate_step` (nome storico usato da audit e test)."""
    return _rate_step(rate_pct)


def estimate_audio_seconds(text, language=None, model_key=None, rate_pct=0, voice=None):
    """Stima durata audio in secondi a una data velocita`.

    Strategia:
      1. Recupera un rate empirico "baseline" (rate_step=0) per (lang, model)
         con fallback a tier-2/3. Questo evita che il rate-step richiesto
         non abbia campioni e produca un risultato invariato rispetto al
         cursore velocità.
      2. Applica il fattore di velocita' (`speed_factor`, lo stesso del
         listino), cosi' la stima e' monotonica rispetto allo slider.
    Fallback finale: baseline_rate(language) — il rate mediano misurato per
    quella lingua, non piu` una costante unica.
    Il testo viene normalizzato per coerenza con il conteggio dei sample.
    """
    norm = _normalize_text(text)
    if not norm:
        return 0.0
    rate = None
    if language is not None:
        try:
            # rate_step=0 (baseline): la scalatura su rate_pct la applichiamo
            # esplicitamente sotto per garantire monotonia con lo slider.
            rate = get_empirical_rate(language, model_key, rate_step=0, voice=voice)
        except Exception:
            rate = None
    if not rate or rate <= 0:
        rate = baseline_rate(language)
    return len(norm) / rate / speed_factor(rate_pct)


def estimate_output_tokens(text, language=None, model_key=None, rate_pct=0, voice=None):
    """Stima token audio output. tok/s per-model x secondi stimati."""
    tok_per_sec = _audio_tokens_per_second(model_key)
    return int(estimate_audio_seconds(text, language=language, model_key=model_key,
                                      rate_pct=rate_pct, voice=voice) * tok_per_sec)


def _breakdown(input_tokens, output_tokens, in_rate, out_rate):
    input_usd = input_tokens * in_rate / 1_000_000
    output_usd = output_tokens * out_rate / 1_000_000
    total_usd = input_usd + output_usd
    return {
        "input_usd": input_usd,
        "output_usd": output_usd,
        "total_usd": total_usd,
        "total_eur": total_usd * USD_EUR_RATE,
    }


def actual_cost_breakdown(input_tokens, output_tokens, model_key, backend):
    """Costo REALMENTE sostenuto dal backend che ha eseguito, IVA inclusa.

    `total_eur` e' lordo; `net_eur` e `vat_eur` lo scompongono per l'audit
    admin. Non usarlo mai per il prezzo, e non esporre mai `vat_eur` agli utenti.
    """
    if model_key not in GEMINI_MODELS:
        raise ValueError(f"Unknown model_key: {model_key}")
    in_rate, out_rate = actual_rates(model_key, backend)
    bd = _breakdown(input_tokens, output_tokens, in_rate, out_rate)
    f = _vat_factor(backend)
    bd["net_eur"] = bd["total_eur"] / f
    bd["vat_eur"] = bd["total_eur"] - bd["net_eur"]
    return bd


def worst_case_rates(model_key):
    """(input, output) USD/Mtok piu' cari fra i backend abilitati per la config.

    Per la riserva di budget in preflight (guardia operativa di spesa, non
    prezzo utente): se il modello e' configurato su Cloudflare, un trip del
    circuit breaker a meta' job sposta l'esecuzione su Vertex, il cui costo
    reale puo' superare il listino misto (D1 tiene il listino fisso, il costo
    reale no). Riservare sul listino sottostimerebbe il cap in quello
    scenario; qui si riserva sul MASSIMO fra i backend che la configurazione
    corrente puo' effettivamente usare, mai sul backend risolto in quel
    momento o sullo stato del breaker (quello e' runtime, questo e' capacita'
    di spesa nel caso peggiore).
    """
    if model_key not in GEMINI_MODELS:
        raise ValueError(f"Unknown model_key: {model_key}")
    w_in, w_out = actual_rates(model_key, "vertex")
    if _model_may_use_cloudflare(model_key):
        c_in, c_out = actual_rates(model_key, "cloudflare")
        w_in, w_out = max(w_in, c_in), max(w_out, c_out)
    if _model_may_use_openrouter(model_key):
        o_in, o_out = actual_rates(model_key, "openrouter")
        w_in, w_out = max(w_in, o_in), max(w_out, o_out)
    return w_in, w_out


def worst_case_cost_breakdown(input_tokens, output_tokens, model_key):
    """Costo nel caso peggiore fra i backend abilitati per la config corrente.

    Ingresso della riserva di budget preflight e della stima di costo
    (`estimate_book_cost["google_cost_eur"]`), mai del prezzo all'utente.
    """
    in_rate, out_rate = worst_case_rates(model_key)
    return _breakdown(input_tokens, output_tokens, in_rate, out_rate)


def compute_user_price_eur(audio_seconds, model_key):
    """Prezzo all'utente per `audio_seconds` secondi di audio (stimati o reali).

        list_price = round(ore * eur_per_audio_hour(model), 2)

    Tariffa fissa per ora di audio, decisa commercialmente e indipendente dal
    costo provider (come VoxCPM): commissioni PayPal e margine sono gia'
    dentro. Sotto FREE_THRESHOLD_EUR il job e' gratis (`user_price_eur` = 0,
    `is_free` = True); `list_price_eur` resta il valore pieno per la quota
    gratuita e l'audit.
    """
    try:
        secs = float(audio_seconds or 0.0)
    except (TypeError, ValueError):
        secs = 0.0
    if secs < 0:
        raise ValueError("audio_seconds must be >= 0")
    if model_key not in GEMINI_MODELS:
        raise ValueError(f"Unknown model_key: {model_key}")
    rate = eur_per_audio_hour(model_key)
    hours = secs / 3600.0
    list_price = round(hours * rate, 2)
    is_free = list_price < FREE_THRESHOLD_EUR
    return {
        "audio_seconds": round(secs, 2),
        "audio_hours": round(hours, 4),
        "eur_per_audio_hour": rate,
        "list_price_eur": list_price,
        "user_price_eur": 0.0 if is_free else list_price,
        "is_free": is_free,
        "free_threshold_eur": FREE_THRESHOLD_EUR,
    }


def estimate_book_cost(chapters, voice_id, language="it", rate_pct=0, strip_round=True, strip_square=True):
    """Stima prezzo e costo della generazione audio di un libro.

    Due stime distinte, per due usi distinti:
      - PREZZO: `audio_seconds_est` dalla tabella fissa car/s per lingua
        (list_audio_seconds) scalata dalla velocita'; `user_price_eur` =
        tariffa €/ora del modello. Deterministico.
      - COSTO provider (`google_cost_eur`, budget e allarmi, mai mostrato):
        secondi dal rate empirico del log (`audio_seconds_cost_est`), token
        audio per modello, tariffa del backend piu' caro abilitato.

    Args:
        chapters: lista di oggetti con attributo `.text` (es. Chapter dataclass).
        voice_id: deve iniziare con 'gemini:'.
        language: ISO 639-1 (it/en/fr/es/de/zh/hi/...). Default 'it'.
        strip_round, strip_square: testo tra parentesi tolto dal piano, e
            quindi dal prezzo (`text_reflow.paren_strip_flags`).
    """
    model_key, _, voice_name = parse_voice_id(voice_id)

    # Caratteri letti e fatturati: titolo parlato + corpo, normalizzati per
    # capitolo (whitespace/newline non gonfiano il conteggio). Dal 2026-10-09
    # i titoli entrano anche qui, come su VoxCPM: contano nei token stimati
    # e quindi nel prezzo (pricing_common.billable_text).
    from text_reflow import spoken_title_prefix
    chars_per_chapter, chars_total, normalized_parts = _pricing.billable_chars(
        chapters, spoken_title_prefix, normalize=_normalize_text,
        strip_round=strip_round, strip_square=strip_square)

    combined = " ".join(normalized_parts)
    audio_seconds = list_audio_seconds(combined, language=language, rate_pct=rate_pct)
    price = compute_user_price_eur(audio_seconds, model_key)

    input_tokens = estimate_input_tokens(combined, language)
    cost_seconds = estimate_audio_seconds(combined, language=language, model_key=model_key,
                                          rate_pct=rate_pct, voice=voice_name)
    output_tokens = estimate_output_tokens(combined, language=language, model_key=model_key,
                                           rate_pct=rate_pct, voice=voice_name)
    breakdown = worst_case_cost_breakdown(input_tokens, output_tokens, model_key)

    return {
        "chars_total": chars_total,
        "chars_per_chapter": chars_per_chapter,
        "input_tokens_est": input_tokens,
        "audio_seconds_est": audio_seconds,
        "audio_seconds_cost_est": cost_seconds,
        "output_tokens_est": output_tokens,
        "google_cost_eur": breakdown["total_eur"],
        "google_cost_breakdown": breakdown,
        "eur_per_audio_hour": price["eur_per_audio_hour"],
        "user_price_eur": price["user_price_eur"],
        "list_price_eur": price["list_price_eur"],
        "is_free": price["is_free"],
        "estimated_audio_minutes": audio_seconds / 60.0,
        "model_key": model_key,
        "model_label": GEMINI_MODELS[model_key]["label"],
        "language": language,
        "voice": voice_name,
        "rate_pct": rate_pct,
        "rate_step": _rate_pct_to_step(rate_pct),
    }


# ===========================================================================
# Budget guard — pre-flight job vs cap di spesa (€/giorno e €/job).
# Pensato per Tier 1: in free tier il guard primario è RPD (vedi _check_rpd_cap).
# ===========================================================================

class GeminiBudgetExceeded(RuntimeError):
    """Sollevata quando un nuovo job supererebbe il budget. Il chiamante deve
    intercettare e restituire un messaggio "riprova al reset di mezzanotte UTC"
    o "supera budget per-job, riduci selezione capitoli"."""

    def __init__(self, message, scope, estimated_eur, cap_eur, used_eur=None):
        super().__init__(message)
        self.scope = scope          # 'per_job' | 'daily'
        self.estimated_eur = estimated_eur
        self.cap_eur = cap_eur
        self.used_eur = used_eur


def _daily_budget_eur():
    return _f("ABM_GEMINI_DAILY_BUDGET_EUR", 0.0)  # 0 = disabilitato


def _per_job_budget_eur():
    return _f("ABM_GEMINI_PER_JOB_BUDGET_EUR", 0.0)  # 0 = disabilitato


def _budget_alert_pct():
    return _i("ABM_GEMINI_BUDGET_ALERT_PCT", 80)


def _budget_hard_stop():
    return _b("ABM_GEMINI_BUDGET_HARD_STOP", True)


# -- Atomic budget reservation -----------------------------------------------
# Concurrency: preflight_budget_check legge get_daily_spent_eur() dal JSONL
# audit, ma il cost viene scritto solo a fine job. Due job concorrenti vedono
# lo stesso "spent" e possono entrambi passare preflight superando il cap
# combinato. La reservation in-memory chiude la finestra di race.
import threading as _threading_budget
_active_reservations: dict = {}            # job_id -> reserved_eur
_reservations_lock = _threading_budget.Lock()


def reserve_budget(job_id, estimated_cost_eur):
    """Atomicamente verifica + riserva budget per un job. Solleva
    GeminiBudgetExceeded se il cap verrebbe sforato considerando lo speso
    odierno + le reservation attive di altri job.

    Idempotente per job_id: chiamata ripetuta aggiorna senza sommare.
    """
    if estimated_cost_eur is None or estimated_cost_eur < 0:
        return
    daily = _daily_budget_eur()
    if daily <= 0:
        return  # cap disabilitato, niente da riservare
    hard = _budget_hard_stop()
    with _reservations_lock:
        spent = get_daily_spent_eur()
        # Escludi la reservation di questo stesso job (idempotenza)
        other_reserved = sum(
            float(v or 0) for k, v in _active_reservations.items() if k != job_id
        )
        projected = spent + other_reserved + estimated_cost_eur
        if projected > daily:
            if hard:
                raise GeminiBudgetExceeded(
                    f"Job would push daily spend to {projected:.2f} EUR "
                    f"(cap {daily:.2f} EUR, spent {spent:.2f} EUR, "
                    f"reserved by others {other_reserved:.2f} EUR)",
                    scope="daily",
                    estimated_eur=estimated_cost_eur,
                    cap_eur=daily,
                    used_eur=spent,
                )
            # soft mode: registra comunque per visibilità
        _active_reservations[job_id] = float(estimated_cost_eur)


def release_reservation(job_id):
    """Rilascia la reservation di un job (chiamare a fine job, dopo che il
    cost è stato scritto nel JSONL audit, oppure su cancel/refund)."""
    with _reservations_lock:
        _active_reservations.pop(job_id, None)


def get_daily_spent_eur():
    """Spesa Google del giorno corrente in EUR (UTC). Aggrega l'audit log
    gemini_cost_audit_YYYY-MM.jsonl filtrando per data odierna. Cade su 0
    se il file non esiste / non leggibile (graceful)."""
    if _data_dir is None:
        return 0.0
    today_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    try:
        return sum(float(rec.get("google_cost_eur_actual", 0.0) or 0.0)
                   for rec in _cost_audit.iter(month=_current_month(),
                                               date_from=today_iso, date_to=today_iso))
    except Exception as e:
        print(f"[gemini-tts] get_daily_spent_eur failed: {e}")
        return 0.0


def preflight_budget_check(estimated_cost_eur):
    """Verifica che un job da `estimated_cost_eur` EUR possa partire.

    Solleva GeminiBudgetExceeded(scope='per_job') se sopra il cap singolo,
    GeminiBudgetExceeded(scope='daily') se sommato allo speso di oggi supera
    il cap giornaliero. Se `BUDGET_HARD_STOP` è False, fa solo un log warning
    e NON blocca (utile in dev/admin con cap conservativi per allarmi).
    """
    if estimated_cost_eur is None or estimated_cost_eur < 0:
        return {"ok": True, "warning": None}
    per_job = _per_job_budget_eur()
    daily = _daily_budget_eur()
    spent = get_daily_spent_eur() if daily > 0 else 0.0
    alert_pct = _budget_alert_pct()
    hard = _budget_hard_stop()
    warning = None

    # Per-job
    if per_job > 0 and estimated_cost_eur > per_job:
        msg = (f"Job estimated cost {estimated_cost_eur:.2f} € exceeds "
               f"per-job cap {per_job:.2f} €")
        if hard:
            raise GeminiBudgetExceeded(msg, scope="per_job",
                                       estimated_eur=estimated_cost_eur,
                                       cap_eur=per_job)
        warning = msg

    # Daily
    if daily > 0:
        projected = spent + estimated_cost_eur
        if projected > daily:
            msg = (f"Job would push daily spend to {projected:.2f} € (cap {daily:.2f} €, "
                   f"already spent {spent:.2f} €)")
            if hard:
                raise GeminiBudgetExceeded(msg, scope="daily",
                                           estimated_eur=estimated_cost_eur,
                                           cap_eur=daily, used_eur=spent)
            warning = msg
        elif projected > daily * alert_pct / 100.0:
            warning = (f"[alert] Daily spend will reach "
                       f"{projected:.2f}/{daily:.2f} € ({projected/daily*100:.0f}%)")
            print(f"[gemini-tts] {warning}")

    return {"ok": True, "warning": warning, "spent_eur": spent,
            "estimated_eur": estimated_cost_eur,
            "daily_cap_eur": daily, "per_job_cap_eur": per_job}


def check_text_byte_size(text):
    """Verifica che il testo stia nel target QUALITA` MAX_BYTES_PER_CALL (UTF-8).

    NB: MAX_BYTES_PER_CALL e` un target QUALITA` soft sul TESTO PURO (oltre
    quella soglia Gemini TTS degrada acusticamente), NON un hard cap API.
    L'hard cap API sul payload completo (testo + prefissi) e` API_HARD_BYTES_CAP.
    Chi chiama decide se trattare ok=False come errore o solo come warning.

    Returns:
        (ok: bool, size_bytes: int)
    """
    if not text:
        return True, 0
    size = len(text.encode("utf-8"))
    return size <= MAX_BYTES_PER_CALL, size


def get_max_chunk_chars(language):
    """Max chars per chunk per la lingua data.

    Default: DEFAULT_CHUNK_CHARS (700) — chunk piccoli per stabilita` acustica.
    Override per-lingua ABM_GEMINI_MAX_CHUNK_CHARS_<LANG_UPPER> ha precedenza
    sull'override globale ABM_GEMINI_CHUNK_CHARS.
    """
    if language:
        env_specific = _i(f"ABM_GEMINI_MAX_CHUNK_CHARS_{language.upper()}", 0)
        if env_specific:
            return env_specific
    return DEFAULT_CHUNK_CHARS


_data_dir = None
# Lettore dell'audit dei costi (stesso file di gemini_cost_audit) sulla
# cartella iniettata da configure(), non su ABM_DATA_DIR.
_cost_audit = _MonthlyJsonl("gemini_cost_audit", lambda: _data_dir)
_usage_file_path = None
_usage_lock = threading.Lock()
_usage_cache = None


def init(data_dir):
    """Inizializza il modulo con la directory dati persistente."""
    global _data_dir, _usage_file_path, _usage_cache, _preview_file_path, _preview_cache
    global _rpd_file_path, _rpd_cache, _admin_state_path
    _data_dir = Path(data_dir)
    _data_dir.mkdir(parents=True, exist_ok=True)
    _usage_file_path = _data_dir / "gemini_tts_usage.json"
    _usage_cache = None
    _preview_file_path = None
    _preview_cache = None
    _rpd_file_path = _data_dir / "gemini_tts_rpd.json"
    _rpd_cache = None
    _admin_state_path = _data_dir / "gemini_admin_state.json"
    _load_admin_state()
    _availability.init(data_dir)


# ---------------------------------------------------------------------------
# Kill-switch amministrativo (disattivazione runtime delle voci PREMIUM)
# ---------------------------------------------------------------------------
# Persistito in ABM_DATA_DIR/gemini_admin_state.json + mirror in-memory.
# Controllato in cima a is_available(): se disabled=True, le voci PREMIUM
# non vengono offerte agli utenti (UI /api/voices non le include, endpoint
# di stima e pagamento Premium rispondono 503).

_admin_state_path = None  # type: ignore[assignment]
_admin_disabled = False
_admin_disabled_reason = ""
_admin_disabled_at = ""
_admin_state_lock = threading.Lock()


def _load_admin_state():
    """Legge lo stato kill-switch da disco al boot/init."""
    global _admin_disabled, _admin_disabled_reason, _admin_disabled_at
    if _admin_state_path is None:
        return
    try:
        with open(_admin_state_path, "r", encoding="utf-8") as f:
            d = json.load(f)
        _admin_disabled = bool(d.get("disabled", False))
        _admin_disabled_reason = str(d.get("reason", "") or "")
        _admin_disabled_at = str(d.get("updated_at", "") or "")
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        _admin_disabled = False
        _admin_disabled_reason = ""
        _admin_disabled_at = ""
    # Log LOUD a boot quando il kill-switch risulta attivo da disco: se lo
    # stato e' stantio (write fallita in passato, es. disco pieno — incidente
    # 2026-06) questo e' l'unico segnale visibile del perche' le voci PREMIUM
    # sono spente e ogni synthesize() fallira' istantaneamente.
    if _admin_disabled:
        print(f"[gemini-tts] BOOT: kill-switch ATTIVO da disco — voci PREMIUM "
              f"DISABILITATE (reason={_admin_disabled_reason!r}, "
              f"updated_at={_admin_disabled_at}). Se non atteso, riattivare "
              f"da /admin/audit-premium.", flush=True)


def is_capability_available():
    """True se Gemini TTS e' tecnicamente configurato, ignorando il
    kill-switch admin. Usato dalla diagnostica admin per distinguere
    'spento per scelta' da 'non configurato'.
    """
    global _available
    if _available is not None:
        return _available
    with _available_lock:
        if _available is not None:
            return _available
        # Scelta deliberata (non una dimenticanza): questo e' un check GLOBALE
        # "Gemini TTS e' configurato per almeno un modello?", non legato a una
        # voce specifica. Risolve percio' sotto _BACKEND_DEFAULT_KEY, che non
        # puo' mai selezionare Cloudflare (opt-in solo per modello). Un setup
        # Cloudflare-only senza Vertex/API-key configurati risulta qui "non
        # disponibile" e NON puo' sintetizzare: synthesize() apre con
        # `if not is_available(): raise GeminiUnavailable`, quindi la
        # risoluzione per-modello piu' avanti non viene mai raggiunta.
        # (La versione precedente di questo commento affermava il contrario:
        # era falsa e induceva a credere supportata una configurazione che non
        # lo e' — rilievo m2 della review finale.) Cloudflare richiede quindi
        # Vertex o una API key configurati, che servono comunque come
        # destinazione del failover del breaker.
        # _BACKEND_DEFAULT_KEY passato ESPLICITO (non omesso): la scelta deve
        # essere grep-abile nel codice, non solo spiegata in un commento
        # (rilievo M2, fix-1) — cosi' un futuro terzo chiamante model-unaware
        # non puo' "dimenticarsi" di essere implicito.
        backend = _resolve_backend(_BACKEND_DEFAULT_KEY)
        if backend is None:
            _available = False
            return False
        try:
            from google import genai  # noqa: F401
            _available = True
            return True
        except ImportError:
            _available = False
            return False


def admin_disabled_state():
    """Snapshot dello stato kill-switch (disabled/reason/updated_at)."""
    return {
        "disabled": bool(_admin_disabled),
        "reason": _admin_disabled_reason,
        "updated_at": _admin_disabled_at,
    }


def set_admin_disabled(disabled, reason=""):
    """Imposta il kill-switch e lo persiste. Thread-safe.

    Non resetta la cache di capability detection: la cache governa solo
    "Gemini e' tecnicamente configurabile?"; il kill-switch e' un livello
    sopra e viene controllato in cima a is_available().
    """
    global _admin_disabled, _admin_disabled_reason, _admin_disabled_at
    persisted = False
    with _admin_state_lock:
        _admin_disabled = bool(disabled)
        _admin_disabled_reason = (reason or "")[:200]
        _admin_disabled_at = datetime.now(timezone.utc).isoformat()
        if _admin_state_path is not None:
            # Retry con backoff + verifica: una write fallita (es. disco pieno)
            # lascia su disco lo stato PRECEDENTE, che un restart ricarica
            # silenziosamente (incidente 2026-06: 'enabled' non persistito →
            # boot con kill-switch stantio → job silenziato al 100%).
            _last_err = None
            for _attempt in range(3):
                try:
                    _admin_state_path.parent.mkdir(parents=True, exist_ok=True)
                    # tmp + os.replace: una write troncata (disco pieno) non
                    # lascia un JSON a meta' che il boot leggerebbe come corrotto.
                    _atomic_write_json(_admin_state_path, {
                        "disabled": _admin_disabled,
                        "reason": _admin_disabled_reason,
                        "updated_at": _admin_disabled_at,
                    }, ensure_ascii=False, indent=2)
                    # Verifica re-leggendo: write su disco pieno puo' troncare.
                    with open(_admin_state_path, "r", encoding="utf-8") as f:
                        _check = json.load(f)
                    if bool(_check.get("disabled")) == _admin_disabled:
                        persisted = True
                        break
                    _last_err = ValueError("re-read mismatch after write")
                except (OSError, json.JSONDecodeError, ValueError) as e:
                    _last_err = e
                if _attempt < 2:
                    time.sleep(0.2 * (_attempt + 1))
            if not persisted:
                print(f"[gemini-tts] ERROR: kill-switch state NOT persisted "
                      f"after 3 attempts ({_last_err}) — lo stato in memoria "
                      f"e' {'DISABLED' if _admin_disabled else 'ENABLED'} ma "
                      f"su disco resta quello precedente: un restart lo "
                      f"ripristinera'. Liberare spazio disco e ripetere "
                      f"l'operazione dal pannello admin.", flush=True)
    state = admin_disabled_state()
    state["persisted"] = persisted
    return state


def _current_month():
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _empty_model_usage():
    return {"chars": 0, "input_tok": 0, "output_tok": 0,
            "google_cost": 0.0, "revenue_net": 0.0, "jobs_count": 0,
            "estimated_eur": 0.0, "actual_eur": 0.0}


def _empty_usage():
    return {
        "month": _current_month(),
        "chars_total": 0,
        "input_tokens_total": 0,
        "output_tokens_total": 0,
        # google_cost_eur: somma costi REALI calcolati da usage_metadata.token_count
        # (input+output) x rate per MTok del modello. Aggregato chunk-per-chunk.
        "google_cost_eur": 0.0,
        "user_revenue_eur_net": 0.0,
        "margin_eur": 0.0,
        "previews_count": 0,
        "previews_cost_eur": 0.0,
        # Reconciliation ex-ante (estimate_book_cost) vs ex-post (usage_metadata
        # reale). Aggiornata a fine job da record_job_completion().
        "jobs_completed": 0,
        "estimated_cost_eur_total": 0.0,
        "actual_cost_eur_total": 0.0,
        "cost_delta_eur_total": 0.0,    # actual - estimated (positivo = sottostima)
        "cost_delta_pct_sum": 0.0,      # somma dei delta% per calcolo media
        "by_model": {mk: _empty_model_usage() for mk in GEMINI_MODELS},
    }


def _ensure_reconciliation_fields(data):
    """Migra usage data legacy aggiungendo i campi reconciliation se mancanti.

    Permette di leggere file gemini_tts_usage.json scritti prima dell'introduzione
    della reconciliation senza perdere i totali storici (chars/tokens/cost).
    """
    data.setdefault("jobs_completed", 0)
    data.setdefault("estimated_cost_eur_total", 0.0)
    data.setdefault("actual_cost_eur_total", 0.0)
    data.setdefault("cost_delta_eur_total", 0.0)
    data.setdefault("cost_delta_pct_sum", 0.0)
    by_model = data.get("by_model") or {}
    for mk in GEMINI_MODELS:
        m = by_model.setdefault(mk, {})
        m.setdefault("chars", 0)
        m.setdefault("input_tok", 0)
        m.setdefault("output_tok", 0)
        m.setdefault("google_cost", 0.0)
        m.setdefault("revenue_net", 0.0)
        m.setdefault("jobs_count", 0)
        m.setdefault("estimated_eur", 0.0)
        m.setdefault("actual_eur", 0.0)
    return data


def _load_usage():
    global _usage_cache
    if _usage_cache is not None:
        return _usage_cache
    if _usage_file_path is None:
        return _empty_usage()
    if _usage_file_path.exists():
        try:
            data = json.loads(_usage_file_path.read_text(encoding="utf-8"))
            if data.get("month") == _current_month():
                data = _ensure_reconciliation_fields(data)
                _usage_cache = data
                return data
        except Exception as e:
            print(f"[gemini-tts] Warning: could not read usage file: {e}")
    data = _empty_usage()
    _usage_cache = data
    return data


def _save_usage(data):
    global _usage_cache
    _usage_cache = data
    if _usage_file_path is None:
        return
    try:
        _atomic_write_json(_usage_file_path, data, ensure_ascii=True, indent=2)
    except Exception as e:
        print(f"[gemini-tts] Warning: could not save usage file: {e}")


def record_usage(model_key, chars, input_tokens, output_tokens, google_cost_eur, revenue_eur):
    """Registra l'utilizzo di un job completato. Aggiorna anche aggregati globali."""
    if model_key not in GEMINI_MODELS:
        raise ValueError(f"Unknown model_key: {model_key}")
    with _usage_lock:
        data = _load_usage()
        data["chars_total"] += chars
        data["input_tokens_total"] += input_tokens
        data["output_tokens_total"] += output_tokens
        data["google_cost_eur"] += google_cost_eur
        data["user_revenue_eur_net"] += revenue_eur
        data["margin_eur"] = data["user_revenue_eur_net"] - data["google_cost_eur"]
        m = data["by_model"][model_key]
        m["chars"] += chars
        m["input_tok"] += input_tokens
        m["output_tok"] += output_tokens
        m["google_cost"] += google_cost_eur
        m["revenue_net"] += revenue_eur
        m["jobs_count"] += 1
        _save_usage(data)


def record_job_completion(model_key, estimated_eur, actual_eur, user_price_eur=0.0):
    """Registra la chiusura di un job: listino ex-ante vs listino ex-post, per
    calibrare l'ERRORE DI STIMA della durata, non il costo del backend.

    Da chiamare una sola volta a fine job (success o cancel parziale), DOPO che
    tutti i chunk hanno gia` chiamato record_usage().

    Args:
        model_key: chiave del modello (es. 'flash31')
        estimated_eur: listino quotato pre-job (estimate_book_cost,
            list_price_eur sui secondi stimati dalla tabella car/s)
        actual_eur: listino sui secondi di audio REALI (compute_user_price_eur
            su gemini_actual["audio_seconds"]), MAI il costo del backend che
            ha eseguito: mischiare le due basi confonderebbe l'errore della
            tabella car/s con la scelta di infrastruttura.
        user_price_eur: prezzo pagato dall'utente (se 0 = job gratuito o ignoto)
    """
    if model_key not in GEMINI_MODELS:
        raise ValueError(f"Unknown model_key: {model_key}")
    try:
        est = float(estimated_eur or 0.0)
        act = float(actual_eur or 0.0)
        rev = float(user_price_eur or 0.0)
    except (TypeError, ValueError):
        return
    delta_eur = act - est
    delta_pct = (delta_eur / est * 100.0) if est > 0 else 0.0
    with _usage_lock:
        data = _load_usage()
        data["jobs_completed"] += 1
        data["estimated_cost_eur_total"] += est
        data["actual_cost_eur_total"] += act
        data["cost_delta_eur_total"] += delta_eur
        data["cost_delta_pct_sum"] += delta_pct
        if rev > 0:
            data["user_revenue_eur_net"] += rev
            data["margin_eur"] = data["user_revenue_eur_net"] - data["google_cost_eur"]
        m = data["by_model"][model_key]
        m["estimated_eur"] += est
        m["actual_eur"] += act
        if rev > 0:
            m["revenue_net"] += rev
        _save_usage(data)


def get_usage():
    """Restituisce lo snapshot di utilizzo del mese corrente."""
    with _usage_lock:
        data = dict(_load_usage())
        # Campo derivato: media percentuale errore stima.
        jobs = data.get("jobs_completed", 0) or 0
        data["cost_delta_pct_avg"] = (
            round(data.get("cost_delta_pct_sum", 0.0) / jobs, 2) if jobs > 0 else 0.0
        )
        return data


_preview_file_path = None
_preview_lock = threading.Lock()
_preview_cache = None


def _preview_path():
    global _preview_file_path
    if _preview_file_path is None and _data_dir is not None:
        _preview_file_path = _data_dir / "gemini_tts_previews.json"
    return _preview_file_path


def _load_previews():
    global _preview_cache
    if _preview_cache is not None:
        return _preview_cache
    p = _preview_path()
    if p and p.exists():
        try:
            _preview_cache = json.loads(p.read_text(encoding="utf-8"))
            return _preview_cache
        except Exception:
            pass
    _preview_cache = {}
    return _preview_cache


def _save_previews(data):
    global _preview_cache
    _preview_cache = data
    p = _preview_path()
    if p is None:
        return
    try:
        _atomic_write_json(p, data, ensure_ascii=True)
    except Exception as e:
        print(f"[gemini-tts] Warning: could not save previews file: {e}")


def _maybe_reset_cookie(entry, now):
    """Resetta il counter se il primo timestamp ha superato la finestra rolling."""
    window_start = entry.get("window_start_ts", 0)
    if now - window_start >= PREVIEW_WINDOW_SECONDS:
        entry["count"] = 0
        entry["window_start_ts"] = now
    return entry


def check_preview_cap(cookie_id):
    """Stato corrente del cap preview per il cookie. Non incrementa.

    Returns: (count_in_window, remaining, window_reset_ts)
    """
    cap = PREVIEW_CAP_PER_DAY
    now = time.time()
    with _preview_lock:
        data = _load_previews()
        entry = dict(data.get(cookie_id, {"count": 0, "window_start_ts": now}))
        entry = _maybe_reset_cookie(entry, now)
        count = entry["count"]
        remaining = max(0, cap - count)
        reset_ts = entry["window_start_ts"] + PREVIEW_WINDOW_SECONDS
        return count, remaining, int(reset_ts)


def increment_preview(cookie_id):
    """Incrementa il counter se sotto cap. Restituisce True se ok, False se cap raggiunto."""
    cap = PREVIEW_CAP_PER_DAY
    now = time.time()
    with _preview_lock:
        data = _load_previews()
        entry = data.get(cookie_id, {"count": 0, "window_start_ts": now})
        entry = _maybe_reset_cookie(entry, now)
        if entry["count"] >= cap:
            data[cookie_id] = entry
            _save_previews(data)
            return False
        entry["count"] += 1
        data[cookie_id] = entry
        _save_previews(data)
        return True


# ───────────────── Empirical rate log (chars/sec per lang+model) ─────────────────
#
# Ad ogni sintesi reale registriamo (chars_normalizzati, audio_secs_reali, lang,
# model). La media mobile sugli ultimi N campioni per (lang, model) diventa il
# rate usato dalle stime. Cosi` le stime ex-ante migliorano automaticamente man
# mano che l'app viene usata e si tarano per ogni lingua.

_rate_log_path = None
_rate_log_lock = threading.Lock()
_rate_log_cache = None

RATE_LOG_MAX_SAMPLES = int(_f("ABM_GEMINI_RATE_LOG_MAX_SAMPLES", 6000))

# Finestra e soglia minima hanno un PAVIMENTO non aggirabile da env. Con la
# vecchia finestra di 20 campioni il prezzo di un'intera lingua era deciso dagli
# ultimi 20 chunk dell'ultimo libro generato: il 2026-08-19 quei 20 campioni
# venivano tutti dallo stesso job (voce Algieba, 6 minuti di generazione) e
# hanno spostato il preventivo di un altro libro da 69,26 a 82,82 EUR.
RATE_LOG_WINDOW_FLOOR = 200
RATE_LOG_MIN_SAMPLES_FLOOR = 20
RATE_LOG_WINDOW = max(RATE_LOG_WINDOW_FLOOR, int(_f("ABM_GEMINI_RATE_LOG_WINDOW", 800)))
RATE_LOG_MIN_SAMPLES = max(RATE_LOG_MIN_SAMPLES_FLOOR, int(_f("ABM_GEMINI_RATE_LOG_MIN_SAMPLES", 40)))

# Nessun singolo job puo` occupare piu` di questa quota della finestra: un
# audiolibro lungo produce migliaia di chunk e da solo riscriverebbe il rate
# di tutta la lingua.
RATE_LOG_MAX_PER_JOB = int(_f("ABM_GEMINI_RATE_LOG_MAX_PER_JOB", 60))

# Frazione di code scartata prima di calcolare il rate (outlier bidirezionale).
RATE_LOG_TRIM_FRACTION = 0.10


def _rate_log_file():
    global _rate_log_path
    if _rate_log_path is None and _data_dir is not None:
        _rate_log_path = _data_dir / "gemini_tts_rate_log.json"
    return _rate_log_path


def _load_rate_log():
    global _rate_log_cache
    if _rate_log_cache is not None:
        return _rate_log_cache
    p = _rate_log_file()
    if p and p.exists():
        try:
            _rate_log_cache = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(_rate_log_cache, dict) or "samples" not in _rate_log_cache:
                _rate_log_cache = {"samples": []}
            return _rate_log_cache
        except Exception:
            pass
    _rate_log_cache = {"samples": []}
    return _rate_log_cache


def _save_rate_log(data):
    global _rate_log_cache
    _rate_log_cache = data
    p = _rate_log_file()
    if p is None:
        return
    try:
        _atomic_write_json(p, data, ensure_ascii=True)
    except Exception as e:
        print(f"[gemini-tts] Warning: could not save rate log: {e}")


def record_rate_sample(chars, audio_seconds, lang, model_key, rate_pct=0,
                       voice=None, job_id=None):
    """Registra un campione (chars_normalizzati, audio_seconds, lang, voce, rate).

    `voice` e `job_id` sono opzionali per retrocompatibilita`, ma vanno passati
    sempre dai call site reali: la voce e` la chiave di raggruppamento piu`
    fine usata da `get_empirical_rate`, il job serve a impedire che un singolo
    audiolibro monopolizzi la finestra (vedi RATE_LOG_MAX_PER_JOB).

    Scarta campioni degeneri (chars<=0, audio_seconds<=0.5, rate fuori range
    plausibile 2-40 char/sec) per non avvelenare la media empirica con outlier
    derivati da chunk troppo corti o da errori di misurazione. Il minimo e` 2 e
    non 5 perche` il cinese viaggia a ~4 char/sec: con la soglia precedente
    tutti i campioni zh venivano buttati e la lingua restava senza dati.
    """
    try:
        chars = int(chars)
        audio_seconds = float(audio_seconds)
    except (TypeError, ValueError):
        return
    if chars <= 0 or audio_seconds <= 0.5:
        return
    inst_rate = chars / audio_seconds
    if inst_rate < 2.0 or inst_rate > 40.0:
        return
    sample = {
        "chars": chars,
        "secs": round(audio_seconds, 3),
        "lang": (lang or "default")[:8],
        "model": model_key or "unknown",
        "voice": (voice or "")[:32],
        "job": (job_id or "")[:24],
        "rate_step": _rate_pct_to_step(rate_pct),
        "ts": int(time.time()),
    }
    with _rate_log_lock:
        data = _load_rate_log()
        samples = data.get("samples", [])
        samples.append(sample)
        if len(samples) > RATE_LOG_MAX_SAMPLES:
            samples = samples[-RATE_LOG_MAX_SAMPLES:]
        data["samples"] = samples
        _save_rate_log(data)


def _rate_from_samples(filtered, win, minN):
    """Rate char/sec robusto da una lista di campioni gia` filtrata.

    1. prende gli ultimi `win` campioni;
    2. limita a RATE_LOG_MAX_PER_JOB i campioni provenienti dallo stesso job
       (i piu` recenti), cosi` un audiolibro da 4000 chunk non riscrive da solo
       il rate della lingua;
    3. scarta le code (RATE_LOG_TRIM_FRACTION per lato) sul rate istantaneo;
    4. ritorna il rapporto pesato sui caratteri, che e` lo stesso estimando
       usato per calibrare LANG_BASELINE_RATE (chars_totali/secondi_totali).

    Ritorna None se restano meno di `minN` campioni.
    """
    last = filtered[-win:] if win and win > 0 else list(filtered)
    if len(last) < minN:
        return None

    # Cap per job, conservando i campioni piu` recenti di ciascuno.
    per_job = {}
    kept = []
    for s in reversed(last):
        jid = s.get("job") or ""
        if jid:
            n = per_job.get(jid, 0)
            if n >= RATE_LOG_MAX_PER_JOB:
                continue
            per_job[jid] = n + 1
        kept.append(s)
    if len(kept) < minN:
        # Il cap ha svuotato troppo la finestra (tipico quando quasi tutti i
        # campioni vengono da un job solo): meglio usarli tutti che ripiegare
        # su un tier piu` largo e meno pertinente.
        kept = list(last)

    rates = []
    for s in kept:
        c = s.get("chars", 0)
        sec = s.get("secs", 0.0)
        if c > 0 and sec > 0:
            rates.append((c / sec, c, sec))
    if len(rates) < minN:
        return None
    rates.sort(key=lambda t: t[0])
    cut = int(len(rates) * RATE_LOG_TRIM_FRACTION)
    core = rates[cut:len(rates) - cut] if cut and len(rates) - 2 * cut >= minN // 2 else rates
    total_chars = sum(t[1] for t in core)
    total_secs = sum(t[2] for t in core)
    if total_secs <= 0:
        return None
    return total_chars / total_secs


def get_empirical_rate(lang, model_key=None, rate_step=0, window=None,
                       min_samples=None, voice=None):
    """Rate empirico char/sec per (lingua, voce, velocita`), con clamp.

    Tier di fallback, dal piu` specifico al piu` largo:
      1. (lang, voice, rate_step) — la combinazione che conta davvero
      2. (lang, rate_step)        — qualsiasi voce, stessa velocita`
      3. (lang, rate_step=0)      — baseline della lingua a velocita` normale

    Due differenze sostanziali rispetto alla versione precedente:

    * **il modello non entra nella chiave**. Sui 256 job reali di giu-ago 2026
      i due modelli allora attivi avevano la stessa mediana (13.96 vs 14.03) e
      il modello spiega lo 0.4% della varianza del rate: raggruppare per
      modello dimezzava la numerosita` dei gruppi senza guadagno predittivo.
      Contano lingua (36% della varianza), velocita` (24%) e voce (11%).
    * **campioni con rate_step diverso non vengono mai mescolati**. Il vecchio
      tier 2 ignorava rate_step, quindi un preventivo a velocita` normale poteva
      finire calcolato su campioni presi a +10% (15.8 char/sec contro 13.8).

    Il risultato e` sempre limitato alla banda
    [RATE_CLAMP_LOW, RATE_CLAMP_HIGH] x baseline_rate(lang).
    Ritorna None se nemmeno il tier piu` largo ha `min_samples` campioni.
    """
    if not lang:
        return None
    win = window if window is not None else RATE_LOG_WINDOW
    minN = min_samples if min_samples is not None else RATE_LOG_MIN_SAMPLES
    with _rate_log_lock:
        samples = list(_load_rate_log().get("samples", []))
    if not samples:
        return None

    def _step(s):
        return s.get("rate_step", 0)

    same_lang_step = [s for s in samples
                      if s.get("lang") == lang and _step(s) == rate_step]

    rate = None
    if voice:
        rate = _rate_from_samples([s for s in same_lang_step
                                   if s.get("voice") == voice], win, minN)
    if rate is None:
        rate = _rate_from_samples(same_lang_step, win, minN)
    if rate is None and rate_step != 0:
        rate = _rate_from_samples([s for s in samples
                                   if s.get("lang") == lang and _step(s) == 0],
                                  win, minN)
    if rate is None or rate <= 0:
        return None

    base = baseline_rate(lang)
    lo, hi = base * RATE_CLAMP_LOW, base * RATE_CLAMP_HIGH
    if rate < lo or rate > hi:
        clamped = min(hi, max(lo, rate))
        print(f"[gemini-tts] rate empirico {rate:.2f} fuori banda per "
              f"lang={lang} voice={voice or '-'} step={rate_step} "
              f"(baseline {base:.2f}) -> uso {clamped:.2f}")
        return clamped
    return rate


_available = None
_available_lock = threading.Lock()
_clients_by_location = {}


def is_available():
    """True se un backend Gemini TTS valido e' configurato e google-genai e' installato.

    Backend ammessi:
    - Vertex AI:  ABM_GCP_PROJECT_ID + ABM_GOOGLE_CREDENTIALS_FILE (file leggibile).
    - API key:    ABM_GEMINI_API_KEY non vuota.
    - Cloudflare: ABM_CF_ACCOUNT_ID + ABM_CF_API_TOKEN, solo opt-in esplicito e
      solo per i modelli con `id_cloudflare` (auto non lo seleziona mai).
    Selettore esplicito:
    ABM_GEMINI_BACKEND=vertex|apikey|cloudflare|auto (default: auto).

    ATTENZIONE — Cloudflare non e' usabile da solo. Questo check e' globale e
    risolve sotto _BACKEND_DEFAULT_KEY, che non puo' mai selezionare Cloudflare
    (opt-in solo per modello): una macchina con le sole credenziali Cloudflare
    ritorna False e synthesize() solleva GeminiUnavailable. Servono comunque
    Vertex o una API key configurati — Vertex e' anche l'unica destinazione del
    failover del breaker, quindi la dipendenza non e' eliminabile. Da tenere
    presente nella procedura di accensione di Cloudflare.

    Override admin: se il kill-switch e' attivo (vedi set_admin_disabled),
    ritorna sempre False indipendentemente dalla capability detection,
    cosi` le voci PREMIUM non vengono offerte agli utenti.
    """
    if _admin_disabled:
        return False
    global _available
    if _available is not None:
        return _available
    with _available_lock:
        if _available is not None:
            return _available

        # Stesso limite deliberato di is_capability_available(): check globale
        # non legato a un modello, quindi risolto sotto _BACKEND_DEFAULT_KEY e
        # incapace di vedere Cloudflare. synthesize() risolve il backend vero
        # per modello piu' avanti (_resolve_backend(model_key)); qui basta
        # sapere se ESISTE un modo di parlare con Gemini.
        # _BACKEND_DEFAULT_KEY esplicito, non omesso (rilievo M2, fix-1): vedi
        # commento gemello in is_capability_available().
        backend = _resolve_backend(_BACKEND_DEFAULT_KEY)
        if backend is None:
            _available = False
            print("[gemini-tts] Disabled: no backend configured "
                  "(set ABM_GEMINI_BACKEND + relative env)")
            return False

        try:
            from google import genai  # noqa: F401
            _available = True
            print(f"[gemini-tts] Enabled (backend={backend})")
            return True
        except ImportError:
            _available = False
            print("[gemini-tts] Disabled: google-genai not installed. Run: pip install google-genai")
            return False


def _http_timeout_ms(model_key=None):
    """Timeout HTTP per le call al Gemini API (millisecondi).

    Default dal campo `http_timeout_ms` del catalogo (flash31 60 s: con 25 s i
    chunk normali finivano in 504 DEADLINE_EXCEEDED). Override per modello
    con ABM_GEMINI_HTTP_TIMEOUT_MS_<KEY>; ABM_GEMINI_HTTP_TIMEOUT_MS vale
    per le chiamate senza modello.
    """
    m = GEMINI_MODELS.get(model_key) if model_key else None
    if m is None:
        return _i("ABM_GEMINI_HTTP_TIMEOUT_MS", 25000)
    return _i(f"ABM_GEMINI_HTTP_TIMEOUT_MS_{_model_env_suffix(model_key)}",
              int(m["http_timeout_ms"]))


def preview_timeout_sec(model_key):
    """Timeout (s) del wrapper server dell'anteprima; il client aspetta +5 s."""
    m = GEMINI_MODELS.get(model_key)
    default = int(m["preview_timeout_sec"]) if m else 30
    return _i(f"ABM_GEMINI_PREVIEW_TIMEOUT_SEC_{_model_env_suffix(model_key)}", default)


def _cf_timeout_ms():
    """Timeout HTTP (ms) per le call al backend Cloudflare Workers AI.

    65s. Il valore nasce da tre episodi, due opposti e uno decisivo.

    Da un lato 60s erano troppi: il 14/09/2026 tre timeout consecutivi hanno
    tenuto fermo un job PAGATO per 2 minuti e 7 secondi prima che il breaker
    scattasse, di cui 6 secondi soli di backoff - il costo di un tentativo
    fallito e' il timeout stesso, non l'attesa fra un retry e l'altro.

    Dall'altro 25s erano troppo pochi, e la giustificazione che li reggeva
    ("una chunk da 450 caratteri risponde in pochi secondi") era semplicemente
    falsa: il log dell'AI Gateway del 19/09/2026 mostra risposte RIUSCITE fra
    11.9s e 22.5s: 25s tagliava sulla coda della distribuzione normale, non
    sulle richieste malate. Risultato: 31 timeout in un giorno, un breaker
    scattato su un backend sano e i job premium dirottati su Vertex.

    Il 21/09/2026 anche 45s sono diventati troppo pochi, per la stessa
    ragione per cui lo erano 25s: la coda delle risposte SANE si e' spostata
    di nuovo. Il log dell'AI Gateway di quel giorno mostra risposte riuscite
    fra 11.7s e 44.6s (contro 11.9-22.5s del 19/09), e il breaker e' scattato
    su flash31 alle 13:07:58 dopo tre timeout consecutivi su un backend che
    stava rispondendo. La prova che non fosse un guasto e' la sonda di
    rientro delle 13:39:27: poche parole di sintesi, nessun utente collegato,
    fallita "dopo 45.1s, timeout 45s". Una latenza che non dipende dalla
    lunghezza del testo non e' un backend rotto, e' coda a monte: il timeout
    la stava tagliando, non misurando.

    65s e' il valore in produzione (unit systemd, 21/09/2026) e qui e' il
    default perche' codice e unit non debbano dire due numeri diversi. Il
    margine sopra il peggiore caso sano osservato (44.6s) e' ~1.5x.

    Il budget di failover e' il prodotto di questo valore per
    `ABM_CF_TRIP_FAILURES` (default 3): 3 x 65s = ~195s di attesa prima che
    il breaker scatti, contro i 127s dell'episodio del 14/09/2026 che aveva
    motivato l'abbassamento da 60s. Chi tocca uno dei due numeri deve
    guardare quel prodotto, mai questo da solo.

    RULING (21/09/2026): quell'allungamento e' VOLUTO. Nell'economia di
    questo backend il tempo di attesa dell'utente e' secondario rispetto al
    costo: Cloudflare e' l'opzione economica e Vertex azzera il margine, per
    cui la politica e' restare su Cloudflare finche' e' possibile. Il
    timeout va quindi tarato perche' non tagli MAI una risposta sana, non
    perche' faccia scattare presto il failover, e la soglia di trip serve a
    distinguere il guasto dalla lentezza, non ad accorciare l'attesa. Un
    abbassamento "per far scattare prima il breaker" e' il difetto che ha
    prodotto gli episodi del 19 e del 21/09/2026, non la loro cura.
    """
    try:
        return max(1000, _i("ABM_CF_TIMEOUT_MS", 65000))
    except (TypeError, ValueError):
        return 65000


def _make_genai_client(**kwargs):
    """Wrapper attorno a genai.Client() — seam isolato per i test.

    Tutti i kwargs vengono passati al costruttore reale del client.
    """
    from google import genai
    return genai.Client(**kwargs)


def _get_client(model_key=None, backend=None):
    """Lazy init del client google-genai, cached per location.

    Vertex: il client e' tied a (project, location); modelli diversi
    possono finire su region diverse, quindi servono client distinti.
    API key: location e' ignorato, una sola entry "_apikey" nella cache.
    `backend="apikey"` forza il client API key (batch, gemini_batch).
    """
    from google.genai import types as _gt
    # model_key propagato (rilievo task-7): _get_client e' sempre chiamato con
    # un modello noto (da _vertex_transport_call o dai test), quindi risolvere
    # sotto _BACKEND_DEFAULT_KEY qui sarebbe un difetto silenzioso, non una
    # scelta - il client Vertex creato dipende dalla location per-modello.
    backend = backend or _resolve_backend(model_key)
    if backend is None:
        raise RuntimeError("Gemini TTS not available (no backend configured)")

    if backend == "apikey":
        cache_key = "_apikey"
    else:
        # Vertex: cache per location (model_key obbligatorio per risolverla).
        if model_key is None:
            raise ValueError("_get_client(): model_key richiesto su backend Vertex")
        cache_key = ("vertex", _resolve_location(model_key))

    cached = _clients_by_location.get(cache_key)
    if cached is not None:
        return cached

    http_opts = _gt.HttpOptions(timeout=_http_timeout_ms(model_key))

    if backend == "vertex":
        creds_file = os.environ["ABM_GOOGLE_CREDENTIALS_FILE"]
        os.environ.setdefault("GOOGLE_APPLICATION_CREDENTIALS", creds_file)
        client = _make_genai_client(
            vertexai=True,
            project=_vertex_project(),
            location=_resolve_location(model_key),
            http_options=http_opts,
        )
    else:
        api_key = os.environ["ABM_GEMINI_API_KEY"].strip()
        client = _make_genai_client(api_key=api_key, http_options=http_opts)

    _clients_by_location[cache_key] = client
    return client


# ---------------------------------------------------------------------------
# Request guard: RPM throttle + RPD daily counter
# ---------------------------------------------------------------------------

_last_call_ts_by_model = {}
_throttle_lock = threading.Lock()

_rpd_file_path = None
_rpd_lock = threading.Lock()
_rpd_cache = None  # {"date": ..., "<model_key>": N}


def _today_utc_str():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _rpd_fresh():
    d = {"date": _today_utc_str()}
    d.update({mk: 0 for mk in GEMINI_MODELS})
    return d


def _rpd_load():
    """Carica contatore RPD per modello dal file su disco. Rolla a mezzanotte UTC."""
    global _rpd_cache
    if _rpd_cache is not None and _rpd_cache.get("date") == _today_utc_str():
        return _rpd_cache
    if _rpd_file_path is None:
        # Fallback in-memory only
        _rpd_cache = _rpd_fresh()
        return _rpd_cache
    if _rpd_file_path.exists():
        try:
            data = json.loads(_rpd_file_path.read_text(encoding="utf-8"))
            if data.get("date") == _today_utc_str():
                for mk in GEMINI_MODELS:
                    data.setdefault(mk, 0)
                _rpd_cache = data
                return data
        except Exception as e:
            print(f"[gemini-tts] RPD load failed: {e}")
    _rpd_cache = _rpd_fresh()
    return _rpd_cache


def _rpd_save():
    if _rpd_file_path is None or _rpd_cache is None:
        return
    _write_json_safe(_rpd_file_path, _rpd_cache,
                     on_error=lambda e: print(f"[gemini-tts] RPD save failed: {e}"))


def _rpd_increment(model_key):
    with _rpd_lock:
        data = _rpd_load()
        data[model_key] = data.get(model_key, 0) + 1
        _rpd_save()


def preflight_can_run(model_key, chunks_needed):
    """Verifica preventiva: il job puo' partire senza saturare la quota?

    Ritorna dict:
        {"ok": bool, "available": int, "needed": int, "shortfall": int,
         "cap": int, "used": int, "reserve": int, "retry_after_sec": int}

    retry_after_sec e' calcolato come secondi residui fino a mezzanotte UTC
    (quando il counter rolla). Per cap non configurato (cap<=0) ritorna sempre ok=True.
    """
    cap = _rpd_cap(model_key)
    if cap <= 0:
        return {"ok": True, "available": 10**9, "needed": int(chunks_needed),
                "shortfall": 0, "cap": 0, "used": 0, "reserve": 0,
                "retry_after_sec": 0}
    with _rpd_lock:
        used = _rpd_load().get(model_key, 0)
    reserve = _rpd_safety_reserve()
    available = max(0, cap - used - reserve)
    shortfall = max(0, int(chunks_needed) - available)
    now = datetime.now(timezone.utc)
    midnight = now.replace(hour=23, minute=59, second=59).timestamp()
    retry_after = max(60, int(midnight - now.timestamp()))
    return {
        "ok": shortfall == 0,
        "available": available,
        "needed": int(chunks_needed),
        "shortfall": shortfall,
        "cap": cap,
        "used": used,
        "reserve": reserve,
        "retry_after_sec": retry_after,
    }


def _check_rpd_cap(model_key):
    """Solleva GeminiQuotaExhausted se il cap locale è stato raggiunto."""
    cap = _rpd_cap(model_key)
    if cap <= 0:
        return  # nessun cap configurato
    with _rpd_lock:
        used = _rpd_load().get(model_key, 0)
    reserve = _rpd_safety_reserve()
    available = cap - used - reserve
    if available <= 0:
        # retry teorico: a mezzanotte UTC
        now = datetime.now(timezone.utc)
        midnight = now.replace(hour=23, minute=59, second=59).timestamp()
        wait_sec = max(60, int(midnight - now.timestamp()))
        raise GeminiQuotaExhausted(
            f"Local RPD cap reached for {model_key}: used={used} cap={cap} reserve={reserve}",
            retry_after_sec=wait_sec,
            reason="rpd_local_cap",
        )


def _throttle_rpm(model_key):
    """Rispetta l'intervallo minimo tra due call (RPM floor)."""
    min_ms = _min_interval_ms(model_key)
    if min_ms <= 0:
        return
    with _throttle_lock:
        last = _last_call_ts_by_model.get(model_key, 0.0)
        elapsed_ms = (time.time() - last) * 1000.0
        wait_ms = min_ms - elapsed_ms
        if wait_ms > 0:
            time.sleep(wait_ms / 1000.0)
        _last_call_ts_by_model[model_key] = time.time()


# ---------------------------------------------------------------------------
# 429 / retry parsing
# ---------------------------------------------------------------------------

# Match `retry in 6h12m51.7s`, `retryDelay: '22371s'`, `Please retry in 5.4s`,
# o numeri puri di secondi nei messaggi di errore Google API.


def _parse_retry_after(err):
    """Retry-after in secondi dall'errore (retry_util.retry_after_from_error):
    `details[*].retry_delay` dell'SDK, poi `retryDelay: 22371s` o
    `retry in 6h12m51.7s` nel messaggio. None se non trovato."""
    return _retry.retry_after_from_error(err)


def _is_daily_quota_error(err):
    """Heuristica per distinguere quota daily da rate-limit transient."""
    s = str(err).lower()
    return ("per_day" in s) or ("per_model_per_day" in s) or ("perdayper" in s.replace("-", ""))


def _is_429(err):
    s = str(err)
    return ("429" in s) or ("RESOURCE_EXHAUSTED" in s) or ("ResourceExhausted" in s)


class GeminiEmptyResponse(RuntimeError):
    """Sollevata quando la response Gemini non contiene payload audio.
    Causa tipica: safety filter, prompt block, finish_reason!=STOP, o modello
    preview instabile. Il caller puo' decidere se considerarla non-retryable
    (block_reason=SAFETY/PROHIBITED_CONTENT) o transient (OTHER/MAX_TOKENS).
    """

    def __init__(self, message, block_reason=None, finish_reason=None,
                 safety_ratings=None, retryable=True):
        super().__init__(message)
        self.block_reason = block_reason
        self.finish_reason = finish_reason
        self.safety_ratings = safety_ratings
        self.retryable = retryable


class GeminiAudioFormatError(RuntimeError):
    """Audio in un formato diverso da PCM 24 kHz mono 16 bit.

    Mai ritentabile: un chunk a sample rate diverso concatenato agli altri
    produce un libro accelerato o rallentato, peggio di un job fallito.
    """


def _extract_audio_pcm(response, model_key):
    """Estrae il payload PCM da una response Gemini. Se mancano candidates,
    content, parts, o inline_data, solleva GeminiEmptyResponse con tutti i
    metadati diagnostici (prompt_feedback.block_reason, finish_reason,
    safety_ratings) loggati per chiarire il motivo del rifiuto."""
    # 1) prompt_feedback.block_reason: il prompt e' stato bloccato prima
    #    dell'inferenza (es. safety filter sul testo di input).
    pf = getattr(response, "prompt_feedback", None)
    block_reason = None
    if pf is not None:
        br = getattr(pf, "block_reason", None)
        if br:
            block_reason = getattr(br, "name", str(br))
    # 2) candidates: lista delle risposte; se vuota -> nessun output prodotto.
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        msg = (f"Gemini returned no candidates (model={model_key}, "
               f"block_reason={block_reason or 'unknown'})")
        print(f"[gemini-tts] EMPTY-RESPONSE: {msg}")
        raise GeminiEmptyResponse(
            msg, block_reason=block_reason,
            retryable=(block_reason not in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST")),
        )
    cand = candidates[0]
    finish_reason = getattr(cand, "finish_reason", None)
    finish_label = getattr(finish_reason, "name", str(finish_reason)) if finish_reason else None
    safety_ratings = getattr(cand, "safety_ratings", None)
    content = getattr(cand, "content", None)
    parts = getattr(content, "parts", None) if content is not None else None
    if not parts:
        # Logga safety_ratings in modo leggibile per capire quale categoria
        # ha triggerato il block (HARM_CATEGORY_DANGEROUS_CONTENT, ecc).
        ratings_str = "n/a"
        if safety_ratings:
            try:
                ratings_str = ", ".join(
                    f"{getattr(r.category, 'name', r.category)}={getattr(r.probability, 'name', r.probability)}"
                    for r in safety_ratings
                )
            except Exception:
                ratings_str = str(safety_ratings)[:200]
        msg = (f"Gemini response has no audio parts "
               f"(model={model_key}, finish_reason={finish_label}, "
               f"block_reason={block_reason or 'none'}, safety=[{ratings_str}])")
        print(f"[gemini-tts] EMPTY-RESPONSE: {msg}")
        # Retryable solo se NON e' un block content-based.
        non_retryable_finish = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "RECITATION"}
        retryable = (finish_label not in non_retryable_finish
                     and block_reason not in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST"))
        raise GeminiEmptyResponse(
            msg, block_reason=block_reason,
            finish_reason=finish_label,
            safety_ratings=ratings_str,
            retryable=retryable,
        )
    inline = getattr(parts[0], "inline_data", None)
    data = getattr(inline, "data", None) if inline is not None else None
    if not data:
        msg = (f"Gemini response part has no inline_data "
               f"(model={model_key}, finish_reason={finish_label})")
        print(f"[gemini-tts] EMPTY-RESPONSE: {msg}")
        raise GeminiEmptyResponse(
            msg, finish_reason=finish_label, retryable=True,
        )
    mime = (getattr(inline, "mime_type", "") or "").lower()
    # flash38 risponde audio/wav con header RIFF; flash31 PCM grezzo. Il
    # controllo sui primi byte copre un mime_type assente o impreciso.
    if mime.startswith("audio/wav") or mime.startswith("audio/x-wav") or data[:4] == b"RIFF":
        try:
            with wave.open(io.BytesIO(data)) as w:
                fmt = (w.getframerate(), w.getnchannels(), w.getsampwidth())
                frames = w.readframes(w.getnframes())
        except (wave.Error, EOFError) as e:
            raise GeminiAudioFormatError(f"WAV illeggibile (model={model_key}): {e}") from e
        if fmt != (AUDIO_SAMPLE_RATE, AUDIO_CHANNELS, AUDIO_SAMPLE_WIDTH_BYTES):
            raise GeminiAudioFormatError(
                f"WAV {fmt[0]} Hz / {fmt[1]} ch / {fmt[2] * 8} bit (model={model_key}): "
                f"atteso {AUDIO_SAMPLE_RATE} Hz mono 16 bit")
        frames = _even_pcm(frames, model_key)
        if not frames:
            # Header RIFF valido ma nessun campione: e' una risposta vuota,
            # non un chunk riuscito (sarebbe un buco muto mai contato).
            msg = f"Gemini WAV with 0 frames (model={model_key}, finish_reason={finish_label})"
            print(f"[gemini-tts] EMPTY-RESPONSE: {msg}")
            raise GeminiEmptyResponse(msg, finish_reason=finish_label, retryable=True)
        return frames
    return _even_pcm(data, model_key)


def _even_pcm(pcm, model_key):
    """Scarta l'ultimo byte di un PCM 16 bit di lunghezza dispari. Un WAV
    troncato a meta' campione esce da `readframes` con un byte in piu': unito
    agli altri chunk sfasa tutti i campioni seguenti e il resto del libro
    diventa rumore bianco (ticket Adopted Alien, 14/12/2026)."""
    extra = len(pcm) % AUDIO_SAMPLE_WIDTH_BYTES
    if not extra:
        return pcm
    print(f"[gemini-tts] PCM di {len(pcm)} byte, non multiplo di "
          f"{AUDIO_SAMPLE_WIDTH_BYTES} (model={model_key}): scartati {extra} byte finali")
    return pcm[:-extra]


def build_final_text(text, style_instruction=None, rate=None,
                     accent_directive=None):
    """Assembla il prompt finale: blocco "[style: ...] " + testo.

    Estratta da `synthesize` per avere UNA sola definizione del prompt:
    la ricostruzione offline (backfill del manifest di riuso chunk, che
    confronta i prompt*.txt di un run interrotto) deve produrre byte per
    byte lo stesso testo, altrimenti il confronto e' privo di valore.
    """
    # Kill-switch del rate prompt-directive. Default "prompt" = directive attiva.
    # Qualsiasi altro valore (incluso il legacy "token"/"estimate") disattiva
    # l'iniezione. Nessun altro effetto: non e` usato per cost calc o altro.
    rate_mode = env_str("ABM_GEMINI_RATE_MODE", "prompt")
    # Costruiamo un singolo blocco "[style: ... ]" che combina lo stile utente
    # con la direttiva di velocita`. Il rate non e` esposto dall'API Gemini come
    # parametro audio, quindi va comunicato in linguaggio naturale. Inserirlo
    # DENTRO il blocco style (anziche` come prefisso separato in fila al testo)
    # ha due vantaggi:
    #   1. Semanticamente piu` corretto: "come leggere" = stile, non testo.
    #   2. Aderenza maggiore: Gemini ignora spesso istruzioni in linguaggio
    #      diverso da quello del testo se non sono incapsulate.
    # Lo style utente viene capato a 300 char (qualita` UI); la directive rate
    # e` costante e si appende dopo senza re-cap (max ~110 char system-added).
    style_parts = []
    # Accento per primo: e' l'ancora piu` importante per la coerenza tra chunk.
    if accent_directive:
        ad = str(accent_directive).strip()[:160]
        if ad:
            style_parts.append(ad)
    if style_instruction:
        # Cap a 200 char (non 300): la directive rate piu` lunga e` ~95 char e
        # va a sommarsi nello stesso blocco [style: ...]. 200 + 95 + 1 (sep) =
        # 296, sotto il budget storico di 300 char "comprensibili" dal modello.
        # "]" chiuderebbe il blocco in anticipo: split_style_block taglia alla
        # prima "] " e il resto dello stile finirebbe letto come testo.
        s = str(style_instruction).strip()[:200].replace("]", ")")
        if s:
            style_parts.append(s)
    # Iniezione della rate directive nel blocco [style:...]. Silenziosa su
    # successo (per non spammare il log con N chunk * stesso messaggio). Loud
    # solo quando il rate non-default viene scartato: utile per diagnosi rapida
    # ("ho chiesto +30% ma l'audio e` a velocita` normale").
    if rate and rate != "+0%":
        if rate_mode != "prompt":
            print(f"[gemini-tts] WARN: rate={rate!r} richiesto ma "
                  f"ABM_GEMINI_RATE_MODE={rate_mode!r} disattiva la directive. "
                  f"Setta ABM_GEMINI_RATE_MODE=prompt (o unset) per attivarla.")
        else:
            pct = str(rate).replace("%", "").replace("+", "")
            try:
                n = int(pct)
                step = _rate_step(n)
                directive = _GEMINI_RATE_DIRECTIVES.get(step, "")
                if directive:
                    style_parts.append(directive)
                # step 0 = directive vuota = niente da appendere (silenzioso).
            except ValueError as _ve:
                print(f"[gemini-tts] WARN: rate={rate!r} parse failed ({_ve}). "
                      f"Directive non aggiunta.")

    if style_parts:
        final_text = f"[style: {' '.join(style_parts)}] {text}"
    else:
        final_text = text

    return final_text


_STYLE_BLOCK_PREFIX = "[style: "


def split_style_block(final_text):
    """Separa il blocco "[style: ...]" di build_final_text dal testo da leggere.

    Ritorna (blocco, testo), oppure (None, final_text) se il blocco manca. Il
    blocco non contiene mai "]" prima della chiusura: le directive di accento e
    velocita' sono costanti senza parentesi, lo stile utente e' sanificato.
    """
    if not final_text.startswith(_STYLE_BLOCK_PREFIX):
        return None, final_text
    end = final_text.find("] ")
    if end < 0:
        return None, final_text
    return final_text[:end + 1], final_text[end + 2:]


def _transport_contents(final_text, model_key):
    """Contenuto della richiesta: stringa unica, o testo con lo stile in speech_metadata.

    Richiede google-genai >= 2.25 (Part.speech_metadata).
    """
    if not GEMINI_MODELS.get(model_key, {}).get("style_as_speech_metadata"):
        return final_text
    block, text = split_style_block(final_text)
    if block is None:
        return final_text
    style = block[len(_STYLE_BLOCK_PREFIX):-1].strip()
    from google.genai import types as genai_types
    return [genai_types.Content(role="user", parts=[genai_types.Part(
        text=text, speech_metadata=genai_types.SpeechMetadata(style=style))])]


_PERMANENT_HTTP = (401, 403, 404)
_PERMANENT_MARKERS = ("API_KEY_INVALID", "PERMISSION_DENIED", "NOT_FOUND",
                      "BILLING", "billing")

# Credito/fatturazione esauriti: AI Studio li segnala come 429
# RESOURCE_EXHAUSTED, indistinguibili dal rate limit per codice. Solo marker
# specifici: il 429 di rate limit ordinario dice "check your plan and billing
# details" e deve restare ritentabile, quindi "billing" da solo NON basta.
_BILLING_EXHAUSTED_MARKERS = (
    "prepayment", "credits are depleted", "credit balance", "out of credit",
    "spend cap", "spending cap", "spending limit", "billing_disabled",
    "billing account", "billing is not enabled", "billing has not been enabled",
    "billing is disabled",
)


def _is_billing_exhausted_apikey_error(err, model_key, backend=None):
    """Credito o spesa esauriti sull'API key: fatale anche se arriva come 429."""
    if (backend or _resolve_backend(model_key)) != "apikey":
        return False
    msg = str(err).lower()
    return any(m in msg for m in _BILLING_EXHAUSTED_MARKERS)


def _is_permanent_apikey_error(err, model_key, backend=None):
    """Errore che ritentare non risolve (chiave, permessi, modello, credito).

    Solo sull'API key: su Vertex un 403/404 transitorio durante il failover
    Cloudflare e' gia' gestito dal retry e non deve fermare il libro.
    """
    if (backend or _resolve_backend(model_key)) != "apikey":
        return False
    code = getattr(err, "code", None) or getattr(err, "status_code", None)
    try:
        if int(code) in _PERMANENT_HTTP:
            return True
    except (TypeError, ValueError):
        pass
    msg = str(err)
    return any(m in msg for m in _PERMANENT_MARKERS)


def _speech_config_kwargs(voice_name, temperature):
    """Configurazione audio della richiesta, una sola per la chiamata sincrona
    (`_vertex_transport_call`) e per le righe del batch (`speech_request_json`)."""
    from google.genai import types as genai_types
    kwargs = {
        "response_modalities": ["AUDIO"],
        "speech_config": genai_types.SpeechConfig(
            voice_config=genai_types.VoiceConfig(
                prebuilt_voice_config=genai_types.PrebuiltVoiceConfig(
                    voice_name=voice_name,
                )
            )
        ),
    }
    if temperature is not None:
        kwargs["temperature"] = temperature
    return kwargs


def speech_request_json(final_text, voice_name, model_key, temperature):
    """La richiesta di `_vertex_transport_call` in forma REST, per il batch.

    Contenuti e configurazione sono gli stessi oggetti SDK della chiamata
    sincrona, serializzati con gli alias camelCase dell'API: stile in
    `speechMetadata` per flash38, inline nel testo per gli altri modelli.
    """
    from google.genai import types as genai_types

    def _json(obj):
        return obj.model_dump(mode="json", by_alias=True, exclude_none=True)

    contents = _transport_contents(final_text, model_key)
    if isinstance(contents, str):
        contents = [genai_types.Content(role="user", parts=[genai_types.Part(text=contents)])]
    return {
        "contents": [_json(c) for c in contents],
        "generationConfig": _json(genai_types.GenerationConfig(
            **_speech_config_kwargs(voice_name, temperature))),
    }


def _vertex_transport_call(*, final_text, voice_name, model_key, model_id,
                           timeout_ms, temperature, backend=None):
    """Adapter di trasporto Vertex / API key (`backend` None = quello risolto).

    Estratto dal corpo del ciclo di retry di `synthesize()`: qui c'e' UNA
    chiamata, senza retry e senza sleep. La politica di retry resta nel
    chiamante, che e' l'unico a sapere quanti tentativi restano e se puo'
    dirottare su un altro backend.

    Conforme al contratto di `gemini_transport`: ritorna pcm + token, solleva
    solo TransportError.
    """
    from google.genai import types as genai_types

    # Client isolato dal try dell'API call (rilievo task-7): _get_client puo'
    # sollevare per credenziali/progetto/location mancanti o illeggibili, cioe'
    # un errore di CONFIGURAZIONE che ritentare non risolve mai. Prima di questo
    # fix finiva nell'except-all sotto e usciva come kind="retryable",
    # sprecando tutti i tentativi del job su un guasto che serve un operatore
    # per essere risolto.
    try:
        client = _get_client(model_key, backend=backend)
    except Exception as e:
        raise TransportError(str(e), kind="fatal") from e

    try:
        # Dentro il try come prima del refactor (rilievo m8): se la
        # costruzione della config sollevasse, l'errore deve uscire
        # classificato come TransportError e non grezzo al primo giro.
        response = client.models.generate_content(
            model=model_id,
            contents=_transport_contents(final_text, model_key),
            config=genai_types.GenerateContentConfig(
                **_speech_config_kwargs(voice_name, temperature),
                http_options=genai_types.HttpOptions(timeout=timeout_ms),
            ),
        )
        pcm_data = _extract_audio_pcm(response, model_key)
    except GeminiAudioFormatError as e:
        raise TransportError(str(e), kind="fatal") from e
    except GeminiEmptyResponse as e:
        # Il caller storico distingueva retryable da non-retryable: la
        # distinzione sopravvive nel kind.
        raise TransportError(
            str(e),
            kind="retryable" if e.retryable else "content_rejected",
        ) from e
    except Exception as e:
        # Prima del 429: un credito esaurito arriva come 429 RESOURCE_EXHAUSTED
        # ma ritentarlo non serve, va fermato il libro (fatal -> rimborso e,
        # per i modelli a canale unico, modello nascosto).
        if _is_billing_exhausted_apikey_error(e, model_key, backend):
            raise TransportError(str(e), kind="fatal") from e
        if _is_429(e):
            retry_after = _parse_retry_after(e)
            kind = "quota_daily" if _is_daily_quota_error(e) else "rate_limited"
            raise TransportError(str(e), kind=kind,
                                 retry_after_sec=retry_after) from e
        if _is_permanent_apikey_error(e, model_key, backend):
            raise TransportError(str(e), kind="fatal") from e
        raise TransportError(str(e), kind="retryable") from e

    um = getattr(response, "usage_metadata", None)
    return {
        "pcm": pcm_data,
        "input_tokens": (getattr(um, "prompt_token_count", 0) or 0) if um else 0,
        "output_tokens": (getattr(um, "candidates_token_count", 0) or 0) if um else 0,
    }


def write_debug_prompt(path, final_text):
    """Dump del prompt finale (testo + prefissi style/rate) per ispezione e per
    la ricostruzione del manifest di riuso. Best-effort: None non scrive."""
    if not path:
        return
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fp:
            fp.write(final_text)
    except Exception as e:
        print(f"[gemini-tts] could not write debug prompt to {path}: {e}")


def _hide_if_unavailable(model_key, detail, job_id):
    """Toglie dal catalogo un modello `mark_unavailable_on_fatal` rimasto senza
    canali, fino al cooldown o al reset admin: cosi' nessun nuovo utente paga
    un libro che non parte. Avvisa l'admin alla prima marcatura."""
    if not (GEMINI_MODELS.get(model_key) or {}).get("mark_unavailable_on_fatal"):
        return
    if (_availability.mark_unavailable(model_key, detail)
            and _model_unavailable_notifier is not None):
        try:
            _model_unavailable_notifier(model_key, detail[:300], job_id)
        except Exception as e:
            print(f"[gemini-tts] notifier non disponibilita' fallito: {e}")


def synthesize(text, voice_id, rate="+0%", output_path="output.pcm", style_instruction=None,
               debug_prompt_path=None, max_attempts=None, accent_directive=None,
               job_id=None):
    """Sintetizza testo in PCM raw 24kHz mono 16-bit usando Gemini TTS.

    Args:
        text: testo da sintetizzare. MAX_BYTES_PER_CALL e` un TARGET QUALITA`
            (soft) che si applica SOLO a questo testo (esclusi i prefissi
            style/rate aggiunti internamente): se sforato, warning ma si procede.
        voice_id: 'gemini:<model_key>:<voice_name>'.
        rate: parametro di compatibilita' — Gemini TTS non ha speaking_rate API,
              quando rate != '+0%' viene aggiunta come direttiva in linguaggio
              naturale DENTRO il blocco [style: ...] (es. "Read this text quickly...").
        output_path: percorso file PCM in output.
        style_instruction: opzionale, istruzione di stile/tono (max 200 char dopo
            strip). Viene fusa con l'eventuale rate directive in un singolo
            blocco "[style: <user_style> <rate_directive>] " prefissato al testo.
            Cap a 200 (non 300): la directive rate piu` lunga e` ~95 char, la
            somma resta <= 296 sotto il budget storico di 300 char prompt.
            Non concorre al target qualita`: e` un prompt, non testo audio.
        max_attempts: opzionale, override del numero massimo di tentativi.
            Default None = usa `_synth_max_attempts()` (3 in prod). Per il
            path preview si passa 1 per fallire velocemente su EMPTY-RESPONSE
            finish_reason=OTHER (retry di stesso payload di solito non aiuta)
            ed evitare il timeout 30s lato client.
        accent_directive: opzionale, direttiva di accento (system-generated da
            build_accent_directive) prefissata PER PRIMA dentro lo stesso blocco
            [style: ...], prima dello stile utente e della directive rate. Ancora
            l'accento a tutti i chunk (vedi build_accent_directive). Capata a 160
            char: e' un prompt costante e bounded, non concorre al target qualita`.
        job_id: opzionale, id del job in corso; viene registrato nello stato
            di trip per rendere tracciabile quale job ha visto l'avaria del
            backend (vedi tts_backend_state). Se assente lo stato registra
            None e il failover funziona comunque: la tracciabilita' e' un
            di piu', non una precondizione.

    Returns:
        dict con success, bytes_written, audio_seconds_real, input_tokens,
        output_tokens, model_key, voice_name, attempts_used, backend,
        tokens_measured.

        `backend` e' il backend che ha eseguito la chiamata riuscita
        ("vertex" | "apikey" | "cloudflare"): dopo un failover a meta' job non
        coincide con quello risolto all'inizio. `fallback_model` c'e' solo se ha
        letto il modello sostituto (`active_substitute`). `tokens_measured` e' True solo
        se i token arrivano dal provider; su Cloudflare, che non li espone,
        sono derivati (spec §4.6) e il flag e' False.

    Raises:
        ValueError se il payload totale (testo + prefissi) supera API_HARD_BYTES_CAP
            o voice_id e' invalido.
        RuntimeError se tutti i retry falliscono.
    """
    if not is_available():
        raise GeminiUnavailable(
            "Gemini TTS not available "
            f"(admin_disabled={bool(_admin_disabled)}, "
            "check ABM_GEMINI_API_KEY/kill-switch)")

    # Il model_id qui e' solo per validare voice_id: quello usato per la call
    # API viene ricalcolato dentro il loop di retry (vedi call_model_id) per
    # restare coerente col backend del tentativo corrente, non con quello
    # visto al parsing (rilievo M1, fix-1).
    model_key, _parsed_model_id, voice_name = parse_voice_id(voice_id)

    # Check 1: target QUALITA` sul TESTO PURO (escluso prefissi). Se lo splitter
    # ha lavorato correttamente questo non scatta; e` un warning di sicurezza che
    # non blocca la sintesi (l'API regge il payload, e` solo l'acustica a degradare).
    text_ok, text_size = check_text_byte_size(text)
    if not text_ok:
        print(f"[gemini-tts] WARN: testo {text_size}b oltre soglia qualita` "
              f"{MAX_BYTES_PER_CALL}b -- possibile lieve degrado acustico")

    final_text = build_final_text(text, style_instruction, rate,
                                  accent_directive)

    # Check 2: hard cap API sul PAYLOAD COMPLETO (testo + prefissi). E` il vero
    # limite tecnico oltre il quale Gemini TTS rifiuta la chiamata.
    payload_size = len(final_text.encode("utf-8"))
    if payload_size > API_HARD_BYTES_CAP:
        raise ValueError(
            f"Payload exceeds API hard cap ({payload_size} > {API_HARD_BYTES_CAP} bytes; "
            f"testo {text_size}b + prefissi {payload_size - text_size}b)"
        )

    write_debug_prompt(debug_prompt_path, final_text)

    # Guard pre-call: cap RPD locale + throttle RPM. Il cap RPD può sollevare
    # GeminiQuotaExhausted; il throttle invece blocca (sleep) finché c'è budget.
    # Spec §6: sono quote GOOGLE (RPD/RPM del progetto Vertex), quindi non si
    # applicano quando la chiamata parte verso Cloudflare — autolimitarsi su un
    # limite che non ti riguarda significa strozzare il traffico e, con un cap
    # RPD configurato, sollevare GeminiQuotaExhausted per una quota altrui.
    # Restano PRIMA del loop (una volta per chiamata) come da comportamento
    # storico del percorso Vertex: spostarli dentro il loop introdurrebbe un
    # throttle fra i retry che oggi non c'e'.
    if (not active_substitute(model_key)
            and _resolve_backend(model_key) not in _EXTERNAL_BACKENDS):
        _check_rpd_cap(model_key)
        _throttle_rpm(model_key)

    last_err = None
    pcm_data = None
    # None = il trasporto non ha riportato la misura (Cloudflare non espone i
    # token): si distingue da uno 0 misurato, e la derivazione §4.6 avviene
    # dopo il loop, quando la lunghezza del PCM e' nota.
    usage_input = None
    usage_output = None
    backend_used = None
    attempt = 0
    # Pausa sul 429 (vedi _or_429_pause_sec): una sola per
    # chiamata, e mai quando il chiamante ha ridotto i tentativi (preview,
    # timeout client 30 s), che con 60 s di attesa fallirebbe comunque.
    or_429_pause_left = max_attempts is None or int(max_attempts) <= 0
    asked_attempts = max_attempts
    # max_attempts: il parametro funzione vince sull'env. Permette al caller
    # (es. preview_audio) di abbassare il numero di retry per non saturare il
    # timeout client su EMPTY-RESPONSE retryable ma di fatto deterministica.
    if max_attempts is None or int(max_attempts) <= 0:
        max_attempts = _synth_max_attempts()
    else:
        max_attempts = int(max_attempts)
    honor_delay = _retry_honor_delay()
    max_wait = _retry_max_wait_sec()
    abort_daily = _abort_on_daily_quota()

    while attempt < max_attempts:
        substitute = active_substitute(model_key)
        if substitute:
            # Nessun backend serve piu' questo modello: stessa voce sul modello
            # sostituto, con la sua catena e i suoi tentativi. `model_key` del
            # risultato e' il suo, quindi costo e consumo sono giusti.
            try:
                out = synthesize(
                    text, f"gemini:{substitute}:{voice_name}", rate=rate,
                    output_path=output_path, style_instruction=style_instruction,
                    debug_prompt_path=debug_prompt_path, max_attempts=asked_attempts,
                    accent_directive=accent_directive, job_id=job_id)
            except GeminiUnavailable as e:
                # Giu' anche il sostituto: non resta niente da vendere.
                _hide_if_unavailable(model_key, str(e), job_id)
                raise
            out["fallback_model"] = substitute
            return out
        attempt += 1
        backend = _resolve_backend(model_key)
        transport = _transport_for(backend)
        # model_id risolto AD OGNI TENTATIVO in base al backend corrente di
        # QUESTO giro (rilievo M1, fix-1): il valore risolto da parse_voice_id
        # prima del loop e' congelato sul backend visto all'inizio della
        # chiamata. Se un failover scatta a meta' (Cloudflare -> Vertex), quel
        # valore resta quello di Cloudflare (m["id"], nome legacy) invece di
        # m["id_vertex"] (nome GA): oggi e' inerte solo perche' flash31 ha gli
        # id coincidenti sui due backend, ma diverge appena un modello con
        # id_cloudflare != id_vertex viene abilitato. _resolve_model_id rifa'
        # la stessa risoluzione backend (cache, quindi a costo zero) e resta
        # corretta per vertex/apikey.
        call_model_id = _external_model_id(model_key, backend)
        if backend == "cloudflare":
            call_timeout_ms = _cf_timeout_ms()
        elif backend == "openrouter":
            call_timeout_ms = _or_timeout_ms(model_key)
        else:
            call_timeout_ms = _http_timeout_ms(model_key)
        try:
            out = transport(
                final_text=final_text,
                voice_name=voice_name,
                model_key=model_key,
                model_id=call_model_id,
                timeout_ms=call_timeout_ms,
                temperature=_temperature(),
            )
            pcm_data = out["pcm"]
            usage_input = out.get("input_tokens")
            usage_output = out.get("output_tokens")
            backend_used = backend
            if backend in _EXTERNAL_BACKENDS or breaker_watches(model_key, backend):
                _backend_state.record_success(model_key)
            if backend not in _EXTERNAL_BACKENDS:
                # Spec §6: il contatore RPD e' quello del progetto Google. Una
                # chiamata servita da Cloudflare non lo consuma.
                _rpd_increment(model_key)
            # Audio (quasi) muto con 200 OK: flash38 a temperatura bassa legge
            # ~1,5 s e poi genera silenzio fino al limite di token. Consegnarlo
            # sarebbe un buco muto mai contato; va trattato come risposta
            # vuota, cosi' scattano retry e, esauriti, il ripiego del chunk.
            # Fuori dal breaker Cloudflare: e' un difetto del modello, non del
            # backend.
            silent = mostly_silent_reason(pcm_data)
            if silent is None:
                break
            last_err = f"mostly silent audio ({model_key}): {silent}"
            print(f"[gemini-tts] EMPTY-RESPONSE: {last_err}")
            if attempt >= max_attempts:
                raise RuntimeError(
                    f"Gemini TTS failed after {max_attempts} attempts: "
                    f"{last_err}")
            time.sleep(_retry.backoff(attempt, cap=30.0))
            continue
        except TransportError as te:
            # Messaggio REDATTO dell'adapter: e' l'unico che finisce nei log e
            # nei messaggi delle eccezioni. L'eccezione grezza del provider
            # resta raggiungibile solo come `__cause__` della catena (`from
            # te`), mai serializzata da noi: su Cloudflare gli header — e
            # quindi il bearer token — non passano di qui per nessuna strada
            # (sospetto S1 della review finale, chiuso).
            last_err = str(te)

            # --- Circuit breaker: solo per i backend sorvegliati
            # (breaker_watches), solo per guasti del backend. Un contenuto
            # rifiutato o un parametro sbagliato sono difetti del payload:
            # farebbero cadere il backend per colpa di un chunk (spec §4.4
            # punto 4).
            ra = te.retry_after_sec if honor_delay else None
            verdict = (_breaker_verdict(backend, te,
                                        long_wait=ra is not None and ra > max_wait)
                       if backend in _EXTERNAL_BACKENDS or _google_breaker(model_key)
                       else None)
            if verdict:
                current = _resolve_backend(model_key)
                if active_substitute(model_key) or (current and current != backend):
                    # Un altro thread ha gia' spostato il modello mentre questa
                    # chiamata era in volo: il guasto e' del backend
                    # abbandonato, non conta per quello nuovo.
                    attempt -= 1
                    continue
            if verdict and breaker_watches(model_key, backend):
                prefix = _TRIP_PREFIX[backend]
                if verdict == "down":
                    # Il messaggio (redatto) entra nel dettaglio: il 402 del
                    # 05/11/2026 aveva il credito OpenRouter in attivo e il
                    # solo "HTTP 402 code None" non diceva perche' era stato
                    # rifiutato. I canali Google lo portano nel messaggio.
                    http = ("" if backend not in _EXTERNAL_BACKENDS else
                            f"HTTP {te.http_status} code {te.provider_code}: ")
                    _trip_to_fallback(model_key,
                                      reason=f"{prefix}_backend_down",
                                      detail=f"{http}{last_err}",
                                      job_id=job_id)
                    # La stessa chiamata prosegue sul ripiego con i tentativi
                    # rimanenti: l'audio e' identico byte per byte, il job in
                    # corso non si accorge del cambio.
                    attempt -= 1
                    continue
                # Un 429 isolato di OpenRouter o di Google non e' un backend
                # guasto: si aspetta senza consumare tentativi ne' contare per
                # il breaker. Un Retry-After oltre max_wait resta al percorso
                # di sotto (OpenRouter; sui canali Google e' gia' "down").
                pause = (_or_429_pause_sec()
                         if backend != "cloudflare" and te.kind == "rate_limited"
                         and or_429_pause_left else 0.0)
                if pause > 0 and (ra is None or ra <= max_wait):
                    wait = max(min(pause, max_wait), ra or 0.0)
                    or_429_pause_left = False
                    print(f"[gemini-tts] 429 {backend} ({model_key}): "
                          f"pausa {wait:.0f}s, non conta per il breaker. "
                          f"Err: {last_err[:200]}")
                    time.sleep(wait)
                    attempt -= 1
                    continue
                failures = _backend_state.record_failure(model_key)
                if failures >= _cf_trip_failures():
                    _trip_to_fallback(model_key,
                                      reason=f"{prefix}_consecutive_failures",
                                      detail=f"{failures} fallimenti consecutivi; "
                                             f"ultimo: {str(te)[:120]}",
                                      job_id=job_id)
                    attempt -= 1
                    continue

            # Contenuto rifiutato: riprovare lo stesso testo non aiuta.
            # `TransportError` e' interna al trasporto e non deve MAI uscire da
            # synthesize(): il chiamante conosce solo il vocabolario di dominio
            # (GeminiEmptyResponse / GeminiUnavailable / GeminiQuotaExhausted /
            # RuntimeError), su cui e' costruita la macchina di rimborso.
            if te.kind == "content_rejected":
                cause = te.__cause__
                print(f"[gemini-tts] Empty response non-retryable: "
                      f"finish_reason={getattr(cause, 'finish_reason', None)} "
                      f"block={getattr(cause, 'block_reason', None)}. "
                      f"Aborting attempts.")
                if isinstance(cause, GeminiEmptyResponse):
                    # Percorso Vertex: la causa E' gia' l'eccezione di dominio
                    # e porta con se' block_reason/finish_reason/safety_ratings.
                    # Si rilancia identica, come prima di questo fix.
                    raise cause
                # Percorso Cloudflare (422 / codice 2017, spec §4.2): non c'e'
                # causa da preservare, si costruisce l'equivalente di dominio.
                raise GeminiEmptyResponse(str(te), retryable=False) from te

            # Errore fatale (config/parametro invalido, es. credenziali Vertex
            # mancanti o voce inesistente su Cloudflare): ritentare lo stesso
            # backend con lo stesso payload non risolve mai nulla, va solo a
            # sprecare tutto il budget di retry del job (rilievo task-7 su
            # _vertex_transport_call). Non fa scattare il breaker (punto 4):
            # non e' un guasto del backend.
            # `backend_down` arriva fin qui solo dall'ultimo backend rimasto
            # (credito OpenRouter finito con il primario gia' caduto): non c'e'
            # dove andare, e ritentare un rifiuto per credito non serve.
            stranded = te.kind == "backend_down" and backend in _EXTERNAL_BACKENDS
            if te.kind == "fatal" or stranded:
                print(f"[gemini-tts] Fatal error ({model_key}, backend={backend}): "
                      f"{te}. Aborting attempts.")
                # Un guasto di configurazione e' permanente per il processo
                # finche' non interviene un operatore: e' esattamente il
                # contratto di GeminiUnavailable, l'unica eccezione che
                # tts_split propaga come job-fatale invece di degradare a
                # silenzio. Vale sia per Cloudflare (voce fuori enum, token
                # assente) sia per Vertex (credenziali illeggibili), dove
                # prima usciva la causa grezza — un KeyError che il chiamante
                # scambiava per un guasto di chunk (spec §4.4 p.4).
                # `from te`: str(te) e' il messaggio gia' redatto dall'adapter.
                _hide_if_unavailable(model_key, str(te), job_id)
                raise GeminiUnavailable(str(te)) from te

            # Quota giornaliera: sospendere invece di dormire per ore.
            if te.kind == "quota_daily" and abort_daily:
                print(f"[gemini-tts] Daily quota exhausted ({model_key}). "
                      f"retry_after={te.retry_after_sec}s. "
                      f"Aborting (ABM_GEMINI_ABORT_ON_QUOTA=true).")
                raise GeminiQuotaExhausted(
                    f"Gemini daily quota exhausted: {last_err}",
                    retry_after_sec=te.retry_after_sec,
                    reason="api_daily_quota",
                ) from te

            is_429 = te.kind in ("rate_limited", "quota_daily")
            retry_after = te.retry_after_sec
            if honor_delay and retry_after is not None:
                if retry_after > max_wait:
                    print(f"[gemini-tts] 429 retry_after={retry_after}s > "
                          f"max_wait={max_wait}s. Suspending instead of "
                          f"sleeping ({model_key}).")
                    raise GeminiQuotaExhausted(
                        f"Gemini 429 with long retry: {last_err}",
                        retry_after_sec=retry_after,
                        reason="retry_too_long",
                    ) from te
                wait = max(1.0, retry_after)
            else:
                wait = _retry.backoff(attempt, cap=30.0)

            if attempt < max_attempts:
                print(f"[gemini-tts] Attempt {attempt}/{max_attempts} failed "
                      f"({'429' if is_429 else 'other'}). Sleeping {wait:.1f}s. "
                      f"Err: {last_err[:200]}")
                time.sleep(wait)
            else:
                raise RuntimeError(
                    f"Gemini TTS failed after {max_attempts} attempts: "
                    f"{last_err}") from te

    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "wb") as f:
        f.write(pcm_data)

    audio_seconds_real = len(pcm_data) / float(AUDIO_SAMPLE_RATE * AUDIO_SAMPLE_WIDTH_BYTES * AUDIO_CHANNELS)

    # --- Derivazione dei token (spec §4.6) --------------------------------
    # Cloudflare non restituisce metadati d'uso: il trasporto lo dichiara
    # onestamente con None e la stima spetta a noi, che conosciamo il modello.
    # Senza questa derivazione il costo calcolato a valle sarebbe zero e il cap
    # di spesa giornaliero (get_daily_spent_eur -> preflight_budget_check) si
    # disarmerebbe: ogni job leggerebbe "speso oggi = 0 EUR" e partirebbe.
    # `tokens_measured` distingue una misura del provider da una nostra stima:
    # senza quel flag il consuntivo riconcilierebbe una stima contro se' stessa.
    tokens_measured = usage_input is not None and usage_output is not None
    if usage_output is None:
        usage_output = int(round(audio_seconds_real
                                 * _audio_tokens_per_second(model_key)))
    if usage_input is None:
        # synthesize() non riceve la lingua: si usa il default di
        # estimate_input_tokens. L'input pesa ~1% del costo (0,89 contro 16,30
        # USD/Mtok, spec §4.7), quindi l'errore di lingua e' trascurabile
        # rispetto all'alternativa, che e' contare zero.
        usage_input = estimate_input_tokens(final_text)

    # --- Ledger del credito Cloudflare -------------------------------------
    # Per-chiamata, non per-chunk: ogni synthesize() sa con certezza quale
    # backend ha eseguito PROPRIO se stesso (backend_used), quindi addebita
    # solo la spesa che ha davvero generato. Questo vale anche quando questa
    # chiamata e' un pezzo di un chunk spezzato (_synthesize_pcm_pieces_and_
    # concat in tts_split.py chiama synthesize() una volta per pezzo): un
    # trip del circuit breaker a meta' chunk fa si' che i pezzi ante-trip
    # addebitino qui il credito Cloudflare esattamente quando e' stato speso,
    # e i pezzi post-trip (su vertex) non lo tocchino. Nessun altro punto del
    # codice deve chiamare add_spend: farlo anche a livello di chunk
    # duplicherebbe l'addebito.
    if backend_used == "cloudflare":
        try:
            _cf_spend = actual_cost_breakdown(usage_input, usage_output,
                                              model_key, "cloudflare")
            # In USD: il ledger tiene i conti nella valuta in cui
            # Cloudflare denomina il credito, cosi' il residuo stimato e
            # il saldo sulla dashboard del fornitore sono confrontabili a
            # occhio, senza un cambio di mezzo.
            _backend_state.add_spend(model_key, _cf_spend["total_usd"])
        except Exception as _ledger_err:
            print(f"[gemini-tts] add_spend failed (non-fatal, ledger only): "
                  f"{_ledger_err}")
        # Pre-allarme credito: subito dopo l'addebito, cioe' l'unico istante
        # in cui il residuo stimato puo' essere sceso sotto soglia. In un try
        # a se': un guasto SMTP non deve nascondere un guasto del ledger, ne'
        # viceversa, e nessuno dei due deve far fallire una sintesi riuscita.
        try:
            _maybe_alert_credit(model_key)
        except Exception as _alert_err:
            print(f"[gemini-tts] credit alert failed (non-fatal): "
                  f"{_alert_err}")

    return {
        "success": True,
        "bytes_written": len(pcm_data),
        "audio_seconds_real": audio_seconds_real,
        "input_tokens": usage_input,
        "output_tokens": usage_output,
        "model_key": model_key,
        "voice_name": voice_name,
        "attempts_used": attempt,
        # Quale backend ha effettivamente eseguito la chiamata riuscita: dopo
        # un failover a meta' job non coincide con quello iniziale.
        "backend": backend_used,
        "tokens_measured": tokens_measured,
    }
