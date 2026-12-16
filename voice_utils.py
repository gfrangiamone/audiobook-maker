"""Helper condivisi sulle voci TTS.

Modulo FOGLIA: nessun import di progetto (regola anti-import-circolare,
CLAUDE.md §1). Qui vive la definizione unica del prefisso voce PREMIUM
Gemini e del relativo predicato, prima duplicati in audiobook_app,
generation_engine e storage_tiering.
"""
import logging
import re
import sys

from env_utils import env_choice, env_str

GEMINI_VOICE_PREFIX = "gemini:"


def is_gemini_voice(voice):
    """True se la voce e' una voce PREMIUM Gemini (formato gemini:<model>:<voice>).

    Safe su input non-stringa/None/"": ritorna False senza sollevare.
    """
    return bool(voice) and isinstance(voice, str) and voice.startswith(GEMINI_VOICE_PREFIX)


SPEECHIFY_VOICE_PREFIX = "speechify:"


def is_speechify_voice(voice):
    """True se la voce e' una voce PREMIUM Speechify (formato speechify:<model>:<voice>).

    Safe su input non-stringa/None/"": ritorna False senza sollevare.
    """
    return bool(voice) and isinstance(voice, str) and voice.startswith(SPEECHIFY_VOICE_PREFIX)


VOXCPM_VOICE_PREFIX = "voxcpm:"


def is_voxcpm_voice(voice):
    """True se la voce e' una voce PREMIUM VoxCPM.

    Piu' formati sotto lo stesso prefisso: `voxcpm:v2:<locale>/<Nome>` per il
    catalogo di voci inventate, `voxcpm:mine:<token>` per la voce clonata
    dell'utente, e le stesse due precedute da `batch:` per il modello
    «ABM TTS (batch)» (`is_voxcpm_batch_voice`). Il predicato le copre tutte:
    la distinzione fra catalogo e campionata la fa
    `voxcpm_catalog.parse_voice_id`, non questo modulo.

    Safe su input non-stringa/None/"": ritorna False senza sollevare.
    """
    return bool(voice) and isinstance(voice, str) and voice.startswith(VOXCPM_VOICE_PREFIX)


POCKET_VOICE_PREFIX = "pocket:"


def is_pocket_voice(voice):
    """True se la voce e' una voce Pocket TTS (formato pocket:v1:<locale>/<Nome>,
    worker abm-pocket-worker su VPS; per ora solo il catalogo).

    Safe su input non-stringa/None/"": ritorna False senza sollevare.
    """
    return bool(voice) and isinstance(voice, str) and voice.startswith(POCKET_VOICE_PREFIX)


FISH_VOICE_PREFIX = "fish:"


def is_fish_voice(voice):
    """True se la voce e' una voce Fish Audio S3 (formato
    fish:<modello>:<locale>/<Nome>, voci inventate del catalogo VoxCPM nate
    dai campioni Gemini 3.8, clonate a ogni chiamata dal campione intero).

    Safe su input non-stringa/None/"": ritorna False senza sollevare.
    """
    return bool(voice) and isinstance(voice, str) and voice.startswith(FISH_VOICE_PREFIX)


def is_premium_voice(voice):
    """True per qualunque voce dei motori del registro (Gemini, Speechify,
    VoxCPM, Pocket, Fish).

    Governa retention dei download, protezione no-download e finestra calda:
    i motori premium hanno gli stessi criteri di disponibilita'.
    """
    return (is_gemini_voice(voice) or is_speechify_voice(voice) or is_voxcpm_voice(voice)
            or is_pocket_voice(voice) or is_fish_voice(voice))


# === Interruttori per modello PREMIUM ======================================
# Ogni modello premium ha una propria env `ABM_<MODELLO>_ENABLE`:
#   flash31    -> ABM_FLASH31_ENABLE
#   flash38    -> ABM_FLASH38_ENABLE
#   simba-3.5  -> ABM_SIMBA35_ENABLE
#   s3pro      -> ABM_S3PRO_ENABLE (Fish Audio S3 Pro)
# Default ABILITATO: serve un valore esplicitamente falso ("0", "false",
# "no", "off") per togliere il modello dal catalogo voci e rifiutarlo sugli
# ingressi HTTP (anteprima, stima, ordine PayPal, generazione).
# NB: il gate NON tocca i path interni di sintesi/recovery/accounting: un job
# gia' registrato o pagato prosegue anche se il modello viene spento dopo.

_MODEL_DISABLE_VALUES = ("0", "false", "no", "off")
# Modelli rilasciati spenti: servono un valore esplicitamente vero per
# comparire (flash38 si accende dopo il collaudo dell'utente; s3pro resta
# spento in produzione finche' OpenRouter non lo offre con piu' affidabilita':
# si accende solo nelle istanze di collaudo e del catalogo).
_MODEL_DEFAULT_OFF = ("flash38", "s3pro")
_MODEL_ENABLE_VALUES = ("1", "true", "yes", "on")


def premium_model_env_name(model_key):
    """Nome della env che governa il modello premium (es. 'ABM_FLASH31_ENABLE').

    Il model_key viene normalizzato togliendo ogni carattere non alfanumerico:
    'simba-3.5' -> 'SIMBA35'.
    """
    slug = "".join(c for c in str(model_key or "") if c.isalnum()).upper()
    return "ABM_%s_ENABLE" % slug


def premium_model_enabled(model_key):
    """True se il modello premium e' abilitato: default abilitato, salvo i
    modelli in `_MODEL_DEFAULT_OFF` (default spento, serve un valore
    esplicitamente vero)."""
    if not model_key:
        return True
    raw = env_str(premium_model_env_name(model_key))
    if model_key in _MODEL_DEFAULT_OFF:
        return raw.lower() in _MODEL_ENABLE_VALUES
    if not raw:
        return True
    return raw.lower() not in _MODEL_DISABLE_VALUES


def voice_model_key(voice):
    """model_key di una voce premium ('gemini:flash31:Zephyr' -> 'flash31',
    'fish:s3pro:it-IT/Alessia' -> 's3pro').

    Ritorna "" per voci non premium o con id malformato.
    """
    if not (is_gemini_voice(voice) or is_speechify_voice(voice) or is_fish_voice(voice)):
        return ""
    parts = voice.split(":")
    return parts[1] if len(parts) >= 3 and parts[1] else ""


def voice_model_enabled(voice):
    """False solo per una voce premium il cui modello e' spento via env."""
    model_key = voice_model_key(voice)
    if not model_key:
        return True
    return premium_model_enabled(model_key)


# Il motore che serve «ABM TTS (batch)» (`ABM_BATCH_ENGINE`): VoxCPM in batch
# RunPod (default dal 02/12/2026) o Pocket TTS sul VPS. Il modello in vetrina
# e' uno solo; l'altro motore resta capace di sintesi e recovery per i job
# gia' registrati, e Pocket a tariffa 0 (istanze del catalogo) non cambia.
BATCH_ENGINES = ("voxcpm", "pocket")


def batch_engine():
    """'voxcpm' o 'pocket'; un valore fuori elenco vale il default."""
    return env_choice("ABM_BATCH_ENGINE", BATCH_ENGINES[0], BATCH_ENGINES)

# === Voci VoxCPM: catalogo e voci campionate ================================
# Unica definizione dei due sotto-prefissi (prima: literal in sei moduli,
# `voice_clone.VOICE_ID_PREFIX`, `voxcpm_catalog._ID_PREFIX`,
# `voxcpm_tts.voice_clone_token`, quattro `startswith` in generation_engine).

VOXCPM_CATALOG_SCHEMA = "v2"
VOXCPM_CATALOG_PREFIX = VOXCPM_VOICE_PREFIX + VOXCPM_CATALOG_SCHEMA + ":"
VOXCPM_MINE_PREFIX = VOXCPM_VOICE_PREFIX + "mine:"
_HEX = frozenset("0123456789abcdef")

# Modello «ABM TTS (batch)» su VoxCPM (dal 02/12/2026): la stessa voce del
# fast, sintetizzata con richieste batch RunPod messe in coda. L'id e' quello
# del fast con lo schema `batch:` davanti: `voxcpm:batch:v2:<locale>/<Nome>`
# per il catalogo, `voxcpm:batch:mine:<token>` per la voce campionata, che
# quindi e' la stessa creata per il fast. Il motore resta "voxcpm"; prezzo,
# trasporto ed etichetta seguono il prefisso.
VOXCPM_BATCH_SCHEMA = "batch"
VOXCPM_BATCH_PREFIX = VOXCPM_VOICE_PREFIX + VOXCPM_BATCH_SCHEMA + ":"


def is_voxcpm_batch_voice(voice):
    """True per una voce VoxCPM del modello batch (`voxcpm:batch:...`)."""
    return bool(voice) and isinstance(voice, str) and voice.startswith(VOXCPM_BATCH_PREFIX)


def fast_voice_id(voice):
    """L'id fast dietro una voce batch: 'voxcpm:batch:v2:it-IT/Giulia' ->
    'voxcpm:v2:it-IT/Giulia'. Ogni altro valore torna invariato."""
    if not is_voxcpm_batch_voice(voice):
        return voice
    return VOXCPM_VOICE_PREFIX + voice[len(VOXCPM_BATCH_PREFIX):]


def batch_voice_id(voice):
    """L'id batch di una voce VoxCPM fast ('voxcpm:mine:<t>' ->
    'voxcpm:batch:mine:<t>'). Gia' batch o non VoxCPM: invariato."""
    if not is_voxcpm_voice(voice) or is_voxcpm_batch_voice(voice):
        return voice
    return VOXCPM_BATCH_PREFIX + voice[len(VOXCPM_VOICE_PREFIX):]


# La stessa voce campionata letta dal modello studio (Fish S3, `fish_tts`):
# `fish:mine:<token>`. Il campione e il record sono quelli creati per VoxCPM.
FISH_MINE_PREFIX = FISH_VOICE_PREFIX + "mine:"


def _clone_suffix(voice):
    """Quello che segue il prefisso di una voce campionata, qualunque modello
    la legga; None se `voice` non e' una voce campionata."""
    if not isinstance(voice, str):
        return None
    if voice.startswith(FISH_MINE_PREFIX):
        return voice[len(FISH_MINE_PREFIX):]
    v = fast_voice_id(voice)
    if v.startswith(VOXCPM_MINE_PREFIX):
        return v[len(VOXCPM_MINE_PREFIX):]
    return None


def is_cloned_voice(voice):
    """True per una voce campionata dell'utente: `voxcpm:mine:<token>`, la
    forma batch `voxcpm:batch:mine:<token>` e quella dello studio
    `fish:mine:<token>`."""
    return _clone_suffix(voice) is not None


def cloned_voice_kind(voice):
    """L'id di una voce campionata senza il token ('voxcpm:mine' o
    'fish:mine'): e' quello che finisce nei metadati del file consegnato."""
    return "fish:mine" if isinstance(voice, str) and voice.startswith(FISH_MINE_PREFIX) else "voxcpm:mine"


def clone_token(voice, *, strict=True):
    """Il token di una voce campionata, None se `voice` non lo e'.

    `strict=True` (store, autorizzazioni): accetta solo 32 esadecimali
    minuscoli, la forma emessa da voice_clone. `strict=False` (solo
    sintassi, es. tag audio): qualunque token non vuoto.
    """
    tok = _clone_suffix(voice)
    if not tok:
        return None
    if strict and not (len(tok) == 32 and all(c in _HEX for c in tok)):
        return None
    return tok


# Etichetta neutra che log, dossier e digest scrivono al posto di una voce
# campionata: il token e' un segreto e non va su disco.
CLONED_VOICE_LOG_LABEL = "user-voice"


def voice_for_log(voice):
    """La voce come va scritta in un log/dossier/digest persistito: la voce
    campionata (`voxcpm:mine:<token>`) diventa `CLONED_VOICE_LOG_LABEL`,
    ogni altro valore passa invariato (anche non stringhe e payload liberi)."""
    return CLONED_VOICE_LOG_LABEL if is_cloned_voice(voice) else voice


# Cartella delle voci campionate nel data dir e prefisso su R2: ogni voce sta
# in `user_voices/<token>/`, quindi il token compare anche nei percorsi.
CLONED_VOICES_DIRNAME = "user_voices"

# Il token dentro un testo libero (riga di log, URL, messaggio d'errore):
# `mine:` seguito da 32 esadecimali, anche con i due punti codificati in un
# URL (`mine%3A`), oppure la cartella della voce in un percorso o una chiave
# R2 (`user_voices/<token>`, `user_voices\\<token>` anche dentro un repr).
_CLONE_TOKEN_IN_TEXT = re.compile(
    r"(mine(?::|%3[Aa])|" + CLONED_VOICES_DIRNAME + r"[\\/]+)[0-9a-fA-F]{32}")
REDACTED_CLONE_TOKEN = "***"


def redact_clone_tokens(text):
    """`text` con il token di ogni voce campionata sostituito da
    `REDACTED_CLONE_TOKEN`: per le righe che non passano da `voice_for_log`
    (log di accesso con la query string, messaggi gia' composti, errori con
    il percorso della voce). Non stringhe: invariate."""
    if not isinstance(text, str) or ("mine" not in text and CLONED_VOICES_DIRNAME not in text):
        return text
    return _CLONE_TOKEN_IN_TEXT.sub(lambda m: m.group(1) + REDACTED_CLONE_TOKEN, text)


class _RedactingStream:
    """stdout/stderr che oscura il token prima di scrivere. Tutto il resto
    (flush, fileno, encoding, buffer...) passa al flusso originale."""

    def __init__(self, stream):
        self._stream = stream

    def write(self, s):
        self._stream.write(redact_clone_tokens(s))
        return len(s)

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def __getattr__(self, name):
        return getattr(self._stream, name)


def install_stdio_redaction():
    """Fa passare stdout e stderr del processo da `redact_clone_tokens`: nel
    servizio vanno nel journal, e un errore con il percorso della voce o una
    stampa che non usa `voice_for_log` vi scriverebbe il token. Idempotente."""
    for name in ("stdout", "stderr"):
        cur = getattr(sys, name)
        if cur is not None and not isinstance(cur, _RedactingStream):
            setattr(sys, name, _RedactingStream(cur))


class CloneTokenLogFilter(logging.Filter):
    """Filtro di logging che oscura il token delle voci campionate nel
    messaggio gia' formattato (es. il log di accesso di werkzeug, che stampa
    la query string). Non scarta mai un record."""

    def filter(self, record):
        msg = record.getMessage()
        red = redact_clone_tokens(msg)
        if red != msg:
            record.msg, record.args = red, ()
        return True


def is_premium_log_voice(voice):
    """True se la colonna voce di una riga del business log indica una voce
    PREMIUM: un id dei tre motori oppure l'etichetta della voce campionata
    (VoxCPM). Solo per le righe del log: a runtime l'etichetta non e' un id
    di voce e vale `is_premium_voice`."""
    return is_premium_voice(voice) or voice == CLONED_VOICE_LOG_LABEL


def engine_for_voice(voice):
    """Motore TTS dal prefisso del voice id: 'gemini', 'speechify', 'voxcpm',
    'pocket', 'fish' o 'edge' (tutto il resto, incluse voci vuote)."""
    if is_gemini_voice(voice):
        return "gemini"
    if is_speechify_voice(voice):
        return "speechify"
    if is_voxcpm_voice(voice):
        return "voxcpm"
    if is_pocket_voice(voice):
        return "pocket"
    if is_fish_voice(voice):
        return "fish"
    return "edge"


# Voce edge-tts: lingua-regione-Nome, con varianti fra mezzo
# (zh-CN-liaoning-XiaobeiNeural, iu-Latn-CA-SiqiniqNeural), mai spazi.
# Il 15/10/2026 il testo del segnaposto del selettore ("Select a language
# first", <option> senza value) e' arrivato a /api/generate come voce: la
# regex generale lo accetta (gli spazi servono a VoxCPM) e il job e' partito
# consumando quota, con 39 chunk su 39 in silenzio.
_EDGE_VOICE_RE = re.compile(r"^[a-z]{2,3}(?:-[A-Za-z0-9]+){2,}$")


def voice_id_shape_ok(voice):
    """False se una voce instradata a edge non ha la forma di un nome edge-tts.

    Le voci degli altri motori passano: le valida il rispettivo catalogo.
    """
    if engine_for_voice(voice) != "edge":
        return True
    return bool(voice) and isinstance(voice, str) and bool(_EDGE_VOICE_RE.match(voice))


# === Velocita' di lettura ("+10%") ===========================================
# Il pannello manda una stringa percentuale; prima ogni motore e ogni audit
# la riparsavano a modo proprio (dodici copie, tre clamp diversi). Qui solo
# il parsing: i clamp restano nel motore, perche' sono limiti del motore.

def parse_rate_pct(rate, default=0.0):
    """'+10%' -> 10.0, '-35 %' -> -35.0, 10 -> 10.0, '' / None / 'abc' ->
    `default`. Accetta anche decimali ('+12.5%')."""
    if rate is None or isinstance(rate, bool):
        return default
    if isinstance(rate, (int, float)):
        return float(rate)
    s = str(rate).replace("%", "").replace("+", "").replace(" ", "").strip()
    if not s:
        return default
    try:
        return float(s)
    except (TypeError, ValueError):
        return default


def rate_step(rate):
    """Passo intero [-3, +3] per le direttive Gemini e il raggruppamento degli
    audit: round(pct / 10) con clamp."""
    pct = parse_rate_pct(rate, 0.0)
    return max(-3, min(3, round(pct / 10)))


def rate_speed_factor(rate, *, floor=None, ceil=None):
    """Fattore moltiplicativo di velocita': '+10%' -> 1.10. `floor`/`ceil`
    opzionali per i limiti del motore."""
    f = 1.0 + parse_rate_pct(rate, 0.0) / 100.0
    if floor is not None and f < floor:
        f = floor
    if ceil is not None and f > ceil:
        f = ceil
    return f

