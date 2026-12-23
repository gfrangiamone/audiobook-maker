"""tts_engines — registro dei motori TTS premium (E1d, 2026-10-09).

Un posto solo per cio' che prima ogni modulo chiedeva con una scala if/elif
sul prefisso della voce: cap caratteri/byte per chunk, normalizzazione
pre-split, sforamento di frase, sample rate del PCM, stima del costo,
writer di audit, eccezione "motore non disponibile", chiave della stima sul
job. `tts_split._pick_*`, `generation_engine._engine_for_voice` /
`_pcm_sample_rate` / `_PREMIUM_AUDIT` e i dispatch `estimate_book_cost` di
`audiobook_app` passano da qui.

Non e' una foglia: importa i moduli motore, ma in ritardo (`importlib`)
e a ogni chiamata, cosi' i test che sostituiscono `gemini_tts.X` & co. sono
visti anche da qui, e un motore senza credenziali non blocca l'import.
Edge non e' nel registro: `engine_for_voice` risponde "edge" e i chiamanti
tengono i loro default (MP3, 2000 caratteri, 24 kHz).
"""
import contextlib
import importlib
from dataclasses import dataclass

from voice_utils import (POCKET_VOICE_PREFIX, VOXCPM_BATCH_PREFIX, VOXCPM_CATALOG_PREFIX,
                         batch_voice_id, engine_for_voice, fast_voice_id, is_cloned_voice,
                         is_fish_voice, is_gemini_voice, is_pocket_voice, is_speechify_voice,
                         is_voxcpm_batch_voice, is_voxcpm_voice)

# Cap generico dei caratteri per chunk: default di `tts_split.split_text_into_chunks`
# e tetto che nessun motore supera (F1c, 2026-10-10; prima in tts_split), salvo
# Fish S3: il servizio spezza da se' e condiziona ogni pezzo sul precedente,
# quindi i suoi chunk sono blocchi di paragrafi (`fish_tts.chunk_max_chars`).
CHUNK_MAX_CHARS = 2000


def listino_chars(job, chars):
    """Caratteri su cui calcolare il listino dovuto: quelli sintetizzati, mai
    oltre il piano del libro (`job["text_coverage"]["plan_chars"]`).

    I contatori `<motore>_actual` misurano il LAVORO, ed e' giusto per il
    costo: un capitolo risintetizzato (piano cambiato fra due riavvii, chunk
    scartati, capitolo risottomesso) si paga due volte al provider. Il
    listino invece e' il prezzo del libro: contarlo due volte dava un falso
    sottopagamento in audit (ZsosHChm, 05/11: 137% del piano, +5,35 EUR) e
    una trattenuta gonfiata su un cancel. Senza piano registrato: invariato."""
    try:
        chars = max(0, int(chars or 0))
        plan = int(((job or {}).get("text_coverage") or {}).get("plan_chars") or 0)
    except (TypeError, ValueError, AttributeError):
        return chars if isinstance(chars, int) else 0
    return min(chars, plan) if plan > 0 else chars


def direct_cost_usd(actual, price):
    """Costo del fornitore in dollari di un motore a chunk diretto: quello
    contato chiamata per chiamata (`actual["cost_usd"]`, Fish: modello
    gratuito e a credito hanno tariffe diverse) se il motore lo misura,
    altrimenti i caratteri alla tariffa del listino (`price["cost_usd"]`)."""
    measured = (actual or {}).get("cost_usd")
    return float((measured if measured is not None else (price or {}).get("cost_usd")) or 0.0)


@dataclass(frozen=True)
class Engine:
    name: str
    module: str
    is_voice: object                 # voice_id -> bool
    estimate_key: str                # chiave della stima sul job
    audit_writer: str                # nome del writer in generation_engine
    unavailable_exc: str             # classe "motore non disponibile" nel modulo
    chunk_fallback: int              # cap caratteri se il modulo non risponde
    sample_rate_default: int
    sample_rate_job_key: str = ""    # Speechify: valore vero dal primo chunk
    sentence_slack: float = 0.0      # frazione di sforamento di una frase intera
    # Cap del chunk per lingua letta: `mod.chunk_max_chars(language, voice)`
    # (Speechify: un ideogramma dura ~3,7 lettere latine).
    chunk_by_language: bool = False
    # Anteprima audio di pochi secondi su /api/preview_audio. VoxCPM e Pocket
    # no: accensione del worker o coda del libro per pochi secondi di audio.
    preview: bool = True
    # Motore a chunk diretto (Speechify, Pocket): una chiamata HTTP per chunk,
    # pre-sintesi parallela in `generation_engine._direct_presynth`, wrapper
    # di chunk `chunk_fn` di premium_chunk, errore non ritentabile `fatal_exc`.
    direct: bool = False
    chunk_fn: str = ""
    fatal_exc: str = ""
    # Worker con coda per libro (Pocket): la pre-sintesi dichiara il libro con
    # `mod.BookTicket`, aspetta il turno e passa il biglietto a ogni chunk.
    book_queue: bool = False
    # Nome del motore nei testi per l'admin (allerte email). Mai nei testi
    # per l'utente, che non nominano i provider.
    admin_label: str = ""
    # Controllo prima della pre-sintesi diretta (Fish: richieste del giorno
    # rimaste sul canale gratuito): `mod.preflight(n_chunk)` solleva
    # l'eccezione "non disponibile" invece di fermare il libro a meta'.
    preflight: bool = False
    # Modulo di ripiego dei blocchi di un libro (Fish: `fish_emergency`), con
    # `covers(voice)`, `book(voice)` e `synthesize`. Mai per le anteprime.
    rescue: str = ""

    def rescue_covers(self, voice):
        """True se un ripiego puo' leggere la voce adesso."""
        return bool(self.rescue) and importlib.import_module(self.rescue).covers(voice)

    def rescue_book(self, voice):
        """Contesto della pre-sintesi di un libro, per il ripiego del motore."""
        return importlib.import_module(self.rescue).book(voice) if self.rescue else contextlib.nullcontext()

    def book_synthesize(self, *a, **kw):
        """`synthesize` dei blocchi di un libro: del ripiego se il motore ne ha
        uno (decide lui quando intervenire), altrimenti del modulo."""
        return importlib.import_module(self.rescue or self.module).synthesize(*a, **kw)

    def mod(self):
        return importlib.import_module(self.module)

    def chunk_max_chars(self, language=None, voice=None):
        """Cap caratteri per chunk: Gemini per lingua del libro, i motori
        `chunk_by_language` per lingua della voce (o del libro), gli altri
        globali."""
        try:
            if self.name == "gemini":
                return self.mod().get_max_chunk_chars((language or "").lower().split("-")[0])
            if self.chunk_by_language:
                return self.mod().chunk_max_chars(language, voice)
            return self.mod().chunk_max_chars()
        except Exception:
            return self.chunk_fallback

    def chunk_max_bytes(self):
        """Cap byte UTF-8 sul solo testo (Gemini), None per gli altri."""
        if self.name != "gemini":
            return None
        try:
            return int(self.mod().MAX_BYTES_PER_CALL)
        except Exception:
            return 700

    def pre_split(self):
        """Normalizzazione del testo intero prima del taglio (solo VoxCPM)."""
        if self.name != "voxcpm":
            return None
        try:
            return self.mod().prepara_capitolo
        except Exception:
            return None

    def sample_rate(self, job=None):
        """Sample rate del PCM in corso: Speechify lo rilegge dal job."""
        if self.sample_rate_job_key and isinstance(job, dict):
            return job.get(self.sample_rate_job_key, self.sample_rate_default)
        return self.sample_rate_default

    def is_available(self, voice=None):
        """Motore pronto. VoxCPM risponde per la voce: il modello batch
        (`voxcpm:batch:...`) ha condizioni sue (`voxcpm_tts.batch_available`)."""
        try:
            if self.name == "voxcpm" and is_voxcpm_batch_voice(voice):
                return bool(self.mod().batch_available())
            if self.name == "fish":
                # Drama 3 (`fish:drama3:`) ha il suo server: vedi fish_tts.
                return bool(self.mod().is_available(voice))
            return bool(self.mod().is_available())
        except Exception:
            return False

    def direct_workers(self, voice=None):
        """Chunk di un libro in parallelo nella pre-sintesi diretta: il tetto
        per job dentro quello del processo, o quello che il modulo da' per la
        voce (`workers_for`, Fish Drama 3)."""
        m = self.mod()
        by_voice = getattr(m, "workers_for", None)
        if by_voice is not None:
            return max(1, int(by_voice(voice)))
        return max(1, min(m.per_job_concurrency(), m.max_concurrency()))

    def unavailable(self):
        """La classe di eccezione "motore non disponibile" del modulo."""
        return getattr(self.mod(), self.unavailable_exc)

    def estimate(self, chapters, voice=None, language=None, rate_pct=0, strip_round=True, strip_square=True):
        """`estimate_book_cost` del motore con la sua firma: Gemini vuole la
        voce e il rate, VoxCPM la lingua e la voce (fast o batch hanno listini
        diversi), gli altri la lingua. Il testo tra parentesi segue le
        scelte dell'utente per tutti (`**text_reflow.paren_strip_flags(job)`):
        si fattura cio' che si legge."""
        m = self.mod()
        paren = {"strip_round": strip_round, "strip_square": strip_square}
        if self.name == "gemini":
            return m.estimate_book_cost(chapters, voice, language=language or "it", rate_pct=rate_pct, **paren)
        if self.name == "voxcpm" and voice:
            return m.estimate_book_cost(chapters, language=language or "it", voice=voice, **paren)
        return m.estimate_book_cost(chapters, language=language or "it", **paren)

    def price_units(self, actual, chars):
        """`chars` caratteri letti nell'unita' del listino del motore: i
        caratteri stessi, per Fish i byte UTF-8 (`fish_tts.price_units`)."""
        convert = getattr(self.mod(), "price_units", None)
        return convert(actual, chars) if convert else chars

    def consumed_list_price_eur(self, job, voice=None, language=None):
        """Listino del lavoro gia' consegnato da questo run (`<motore>_actual`
        sul job): base della trattenuta su un cancel volontario. Gemini paga
        i secondi di audio, Speechify i caratteri fatturati, VoxCPM i
        caratteri dei capitoli finiti pesati per lingua, Fish i byte del
        testo. 0.0 se il job non ha misure o il listino non risponde."""
        actual = (job or {}).get(f"{self.name}_actual") or {}
        m = self.mod()
        try:
            if self.name == "gemini":
                model_key = m.parse_voice_id(voice)[0]
                price = m.compute_user_price_eur(
                    float(actual.get("audio_seconds", 0.0) or 0.0), model_key)
            elif self.name == "speechify":
                price = m.compute_user_price_eur(listino_chars(
                    job, int(actual.get("billable_chars", 0) or 0)
                    or int(actual.get("chars", 0) or 0)))
            elif self.name == "voxcpm":
                price = m.compute_user_price_eur(
                    listino_chars(job, int(actual.get("chars", 0) or 0)), language, voice)
            else:
                price = m.compute_user_price_eur(self.price_units(
                    actual, listino_chars(job, int(actual.get("chars", 0) or 0))), language)
            return float(price.get("list_price_eur", 0.0) or 0.0)
        except Exception:
            return 0.0


ENGINES = {
    "gemini": Engine("gemini", "gemini_tts", is_gemini_voice, "gemini_estimate", "_write_gemini_audit",
                     "GeminiUnavailable", chunk_fallback=700, sample_rate_default=24000,
                     admin_label="Gemini TTS"),
    "speechify": Engine("speechify", "speechify_tts", is_speechify_voice, "speechify_estimate",
                        "_write_speechify_audit", "SpeechifyUnavailable", chunk_fallback=1800,
                        sample_rate_default=48000, sample_rate_job_key="speechify_sample_rate",
                        chunk_by_language=True, direct=True,
                        chunk_fn="generate_chunk_pcm_speechify", fatal_exc="SpeechifyFatalError",
                        admin_label="Speechify"),
    # Il cap VoxCPM e' di qualita' (il timbro deriva sui chunk lunghi) e il
    # tetto vero e' allargato dallo sforamento di frase (280 x 1,15 = 322):
    # vedi il commento in tts_split._pick_sentence_slack.
    "voxcpm": Engine("voxcpm", "voxcpm_tts", is_voxcpm_voice, "voxcpm_estimate", "_write_voxcpm_audit",
                     "VoxcpmUnavailable", chunk_fallback=300, sample_rate_default=48000,
                     sentence_slack=0.15, preview=False, admin_label="VoxCPM"),
    # Worker su VPS a canone fisso, un libro alla volta: vedi pocket_tts.
    "pocket": Engine("pocket", "pocket_tts", is_pocket_voice, "pocket_estimate", "_write_pocket_audit",
                     "PocketUnavailable", chunk_fallback=280, sample_rate_default=24000,
                     direct=True, chunk_fn="generate_chunk_pcm_pocket", fatal_exc="PocketFatalError",
                     book_queue=True, preview=False, admin_label="Pocket TTS"),
    # Fish Audio S3 Pro (OpenRouter oggi, API Fish domani): vedi fish_tts.
    # Il cap del chunk dipende dalla voce (Drama 3: 700), da qui
    # `chunk_by_language`, che passa lingua e voce.
    # Anteprima contestuale come Gemini (una richiesta della quota del giorno,
    # fuori dalla fila dei libri), non l'ascolto del campione.
    "fish": Engine("fish", "fish_tts", is_fish_voice, "fish_estimate", "_write_fish_audit",
                   "FishUnavailable", chunk_fallback=3000, sample_rate_default=44100,
                   chunk_by_language=True, direct=True, chunk_fn="generate_chunk_pcm_fish", fatal_exc="FishFatalError",
                   preflight=True, admin_label="Fish Audio S3", rescue="fish_emergency"),
}
PREMIUM = tuple(ENGINES)
DIRECT = tuple(name for name, eng in ENGINES.items() if eng.direct)
NO_PREVIEW = tuple(name for name, eng in ENGINES.items() if not eng.preview)
# Listino a caratteri (Fish: byte) in piu' lingue: stima, quota e pagamento nello stesso
# ramo delle route di prezzo (Gemini ha il suo, con budget e RPD). Speechify
# c'e' dal passaggio a Simba 3.5 (01/12/2026); prima aveva un ramo suo, solo
# inglese.
MULTILINGUAL_CHAR_PRICED = ("voxcpm", "pocket", "speechify", "fish")


# `engine_for_voice(voice)` -> "gemini" / "speechify" / "voxcpm" / "pocket" / "fish" / "edge" e'
# quello di voice_utils (B3), riesportato: il registro non ne tiene una copia.


def premium_for_voice(voice):
    """L'`Engine` premium della voce, None per Edge."""
    return ENGINES.get(engine_for_voice(voice))


def admin_label(voice):
    """Nome del motore della voce per i testi admin; Edge non e' nel registro."""
    eng = premium_for_voice(voice)
    return (eng.admin_label if eng else "") or "Edge TTS"


def estimate(engine, chapters, voice=None, language=None, rate_pct=0, strip_round=True, strip_square=True):
    """Stima del costo per nome motore (comodo nei dispatch di audiobook_app)."""
    return ENGINES[engine].estimate(chapters, voice, language=language, rate_pct=rate_pct,
                                    strip_round=strip_round, strip_square=strip_square)


def batch_model_state():
    """Stato del modello «ABM TTS (batch)» per `/api/voices` (`_pocket`, la
    chiave storica del modello nella UI), dal motore che lo serve.

    `prefix` e' l'inizio degli id delle sue voci di catalogo, `clones` dice se
    legge anche le voci campionate (VoxCPM si', con le stesse del fast;
    Pocket no). Listino e minimo sono quelli del motore attivo.
    """
    import pocket_catalog
    import voxcpm_catalog
    vox = ENGINES["voxcpm"].mod()
    if vox.batch_available():
        return {"available": True, "model_label": voxcpm_catalog.BATCH_MODEL_LABEL,
                "rate_eur_per_mchar": vox.batch_rate_eur_per_mchar(),
                "min_price_eur": vox.batch_min_price_eur(),
                "prefix": VOXCPM_BATCH_PREFIX + voxcpm_catalog.MODEL_ID + ":",
                "clones": True}
    pk = ENGINES["pocket"].mod()
    return {"available": bool(pk.is_offered() and pocket_catalog.voices()),
            "model_label": pk.MODEL_LABEL,
            "rate_eur_per_mchar": pk.rate_eur_per_mchar(),
            "min_price_eur": pk.min_price_eur(),
            "prefix": POCKET_VOICE_PREFIX + pocket_catalog.MODEL_ID + ":",
            "clones": False}


def batch_voice_for(voice):
    """La stessa voce di una voce VoxCPM fast nel modello «ABM TTS (batch)»,
    col prefisso del motore che lo serve; None se il batch non e' acceso, se
    la voce non e' una voce fast o se il batch non la legge (voce campionata
    con Pocket). Ricalca `_sameCatalogVoice` di js/app/premium.js: la stima del Fast vi
    prezza il passaggio al batch che la card propone."""
    if not is_voxcpm_voice(voice) or is_voxcpm_batch_voice(voice):
        return None
    state = batch_model_state()
    if not state.get("available"):
        return None
    if is_cloned_voice(voice):
        return batch_voice_id(voice) if state.get("clones") else None
    if not voice.startswith(VOXCPM_CATALOG_PREFIX):
        return None
    return state["prefix"] + voice[len(VOXCPM_CATALOG_PREFIX):]


def fast_voice_for(voice):
    """L'inverso di `batch_voice_for`: la stessa voce senza la variante
    economica, None se `voice` non e' una voce batch o se il fast e' spento.
    La stima del batch vi prezza il ritorno che la card propone."""
    if is_voxcpm_batch_voice(voice):
        fast = fast_voice_id(voice)
    elif is_pocket_voice(voice):
        fast = VOXCPM_CATALOG_PREFIX + voice.split(":", 2)[-1]
    else:
        return None
    return fast if ENGINES["voxcpm"].is_available(fast) else None


def unavailable_exceptions():
    """Le classi "motore non disponibile" dei motori importabili, per un
    `isinstance` unico nel path di errore di `run_generation`."""
    out = []
    for eng in ENGINES.values():
        try:
            out.append(eng.unavailable())
        except Exception:
            continue
    return tuple(out)
