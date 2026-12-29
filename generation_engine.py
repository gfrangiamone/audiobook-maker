"""
generation_engine.py — Ottimizzazione LLM e generazione audio per Audiobook Maker.

Funzioni principali:
  - configure(): inietta i riferimenti globali condivisi (jobs, upload_dir, ecc.)
  - _CancelledError: eccezione di cancellazione (il modello del libro e' book_model)
  - parse_txt, parse_abm: alias dei parser TXT/ABM di plain_parsers (F1b)
  - _init_llm, _llm_available: inizializzazione client LLM
  - _call_llm, _optimize_chapter_text: ottimizzazione LLM
  - _generate_optimized_abm: genera snapshot .abm post-ottimizzazione
  - _send_completion_email, _send_optimization_email: email di completamento
  - _refund_job_payment: rimborso pagamento in caso di errore/cancellazione
  - run_optimization: background thread per ottimizzazione LLM
  - run_generation: background thread per generazione TTS

Dipende da: email_service, payment, audio_utils, tts_split.
Il modulo non importa da audiobook_app per evitare import circolari.
Usa configure() per ricevere i riferimenti ai dati condivisi.
"""

import asyncio
import html as _htmlesc
import json
import os
import queue
from i18n import norm_lang as _norm_lang, pick as _i18n_pick
from jsonl_audit import MonthlyJsonl as _MonthlyJsonl
from book_model import BookInfo, Chapter
import jsonl_audit as _jsonl_audit
import llm_client
import retry_util as _retry
import pricing_common
from env_utils import env_bool as _env_bool, env_float as _env_float, env_int as _env_int, env_str as _env_str
import re
import shutil
import threading
import time
import uuid
from copy import copy
from pathlib import Path

import assembly_queue
import email_service
import load_metrics
import payment
import pending_jobs
import cancel_policy
import chunk_reuse
import cost_carry
import free_tts_quota
import output_reuse
import abuse_watch
import llm_output_judge
import translation_judge
import storage_backend
import storage_tiering
import text_reflow
import translation_core
try:
    import gemini_tts
    import gemini_batch
    import catalog_intro
except ImportError:
    gemini_tts = None
    gemini_batch = None
    catalog_intro = None
import gemini_cost_audit
import translation_cost_audit
import optimization_cost_audit
import speechify_tts
import pocket_tts
import fish_tts
import voxcpm_tts
import voxcpm_batch_queue
import tts_engines as _tts_engines
import voxcpm_ranking
from cover_utils import _include_cover_in_dir
from fileio import safe_filename as _safe_filename, truncate_filename
from podcast_rss import _generate_podcast_rss
from audio_utils import (
    _generate_silence_mp3, _concatenate_mp3,
    _get_audio_duration_ms,
    _prepare_m4b_cover_path,
    pcm_size_to_seconds,
    pcm_to_mp3,
    # pcm_to_aac_m4b / _convert_mp3_to_m4b: il runtime usa le varianti _monitored,
    # ma i test patchano questi nomi nel namespace del modulo (monkeypatch.setattr
    # senza raising=False), quindi devono restare importati.
    pcm_to_aac_m4b, _convert_mp3_to_m4b,
    pcm_to_aac_m4b_monitored, _convert_mp3_to_m4b_monitored,
    trim_pcm_trailing_silence, build_m4b_rebuild_kit,
    M4B_MSG_PREPARING,
)
from tts_split import (
    _plan_chunks,
    _pick_chunk_max_chars, _pick_chunk_max_bytes, _pick_pre_split,
    _pick_sentence_slack,
    prepare_tts_text, _normalize_shouting,
)
import book_outro
import edge_engine
import free_intro
from edge_engine import generate_chunk_mp3
# I wrapper di chunk dei motori diretti (tts_engines.Engine.chunk_fn) si
# risolvono per nome in questo modulo: i test che li sostituiscono qui vengono
# visti da `_direct_chunk_fn`.
from premium_chunk import (generate_chunk_pcm_gemini, gemini_single_call_text,
                           _generate_silence_pcm, generate_chunk_pcm_speechify,
                           generate_chunk_pcm_pocket, generate_chunk_pcm_fish)

# ---------------------------------------------------------------------------
# LLM (text-optimization) config — engine-agnostic, env-driven
# ---------------------------------------------------------------------------
# Tutti i parametri sono override-able via ABM_LLM_* environment variables.
# I default attuali sono tarati su DeepSeek-Chat (provider corrente). Cambiare
# provider richiede solo di rivalorizzare le env var (no code change).

# Connection (letture congelate all'avvio: i test le sostituiscono sul modulo)
LLM_API_KEY  = llm_client.api_key()
LLM_API_BASE = llm_client.api_base()
LLM_MODEL    = _env_str("ABM_LLM_MODEL", llm_client.DEFAULT_MODEL)

# Generation behavior
LLM_THINKING         = _env_bool("ABM_LLM_THINKING", False)
LLM_REASONING_EFFORT = _env_str("ABM_LLM_REASONING_EFFORT", "none").lower()
LLM_TEMPERATURE      = _env_float("ABM_LLM_TEMPERATURE", 0.3)
LLM_MAX_TOKENS       = _env_int("ABM_LLM_MAX_TOKENS", 65536)

# Token-economy helpers
LLM_CHARS_PER_TOKEN        = _env_float("ABM_LLM_CHARS_PER_TOKEN", 3.5)
LLM_OUTPUT_SAFETY_MARGIN   = _env_float("ABM_LLM_OUTPUT_SAFETY_MARGIN", 0.85)

# Reliability / pacing
LLM_REQUEST_TIMEOUT_SEC   = _env_float("ABM_LLM_REQUEST_TIMEOUT_SEC", 120.0)
LLM_MAX_RETRIES           = _env_int("ABM_LLM_MAX_RETRIES", 4)
LLM_INTER_CHUNK_SLEEP_SEC = _env_float("ABM_LLM_INTER_CHUNK_SLEEP_SEC", 0.5)
LLM_HEARTBEAT_TIMEOUT_SEC = _env_float("ABM_LLM_HEARTBEAT_TIMEOUT_SEC", 60.0)
LLM_TRIVIAL_INPUT_MIN_CHARS = _env_int("ABM_LLM_TRIVIAL_INPUT_MIN_CHARS", 80)
LLM_LEAK_MAX_RETRIES = _env_int("ABM_LLM_LEAK_MAX_RETRIES", 2)
LLM_EMPTY_MAX_RETRIES = _env_int("ABM_LLM_EMPTY_MAX_RETRIES", 2)
# Un provider in coda risponde 200 subito e poi manda solo commenti SSE di
# keep-alive: il read timeout non scatta mai e l'errore arriva dopo 15 minuti
# (incidente 14/09/2026, 19 ottimizzazioni perse). Se entro questa soglia non
# arriva nessun evento, lo stream si chiude e si ritenta. 0 = disattivato.
LLM_FIRST_EVENT_TIMEOUT_SEC = _env_float("ABM_LLM_FIRST_EVENT_TIMEOUT_SEC", 90.0)
# Pausa base prima di ritentare un provider sovraccarico (raddoppia a ogni
# tentativo): i 1-8 s dei guasti di rete non gli danno il tempo di smaltire.
LLM_OVERLOAD_BACKOFF_SEC = _env_float("ABM_LLM_OVERLOAD_BACKOFF_SEC", 20.0)

# --- Auto-generazione post-ottimizzazione -----------------------------------
# Attesa massima di uno slot di generazione libero prima di partire comunque.
# Serve solo al ramo auto-gen del wizard, che chiama run_generation senza
# passare da /api/generate: a valle di un'ottimizzazione (spesso pagata) il
# lavoro non si butta via, al massimo si aspetta. 0 disabilita l'attesa.
GEN_SLOT_WAIT_SEC = _env_float("ABM_GEN_SLOT_WAIT_SEC", 900.0)
GEN_SLOT_POLL_SEC = _env_float("ABM_GEN_SLOT_POLL_SEC", 5.0)

# --- Thinking / reasoning ---------------------------------------------------
# Il perche' dell'opt-out esplicito (DeepSeek v4 ragiona di default) e le
# regole dei parametri stanno in llm_client.thinking_kwargs. Qui solo i
# default letti dall'ambiente, che i test sostituiscono sul modulo.
THINKING_OFF_BODY = llm_client.THINKING_OFF_BODY


def llm_thinking_kwargs(effort=None, thinking=None):
    """kwargs per il thinking con i default `ABM_LLM_REASONING_EFFORT` /
    `ABM_LLM_THINKING` (vedi `llm_client.thinking_kwargs`)."""
    return llm_client.thinking_kwargs(
        LLM_REASONING_EFFORT if effort is None else effort,
        LLM_THINKING if thinking is None else bool(thinking))


def llm_thinking_summary():
    """Descrizione compatta della configurazione thinking effettiva (log)."""
    return llm_client.thinking_summary(llm_thinking_kwargs())

# Safe chunk size in chars: garantisce che l'output entri in MAX_TOKENS.
# Con default 65536 token output → ~195k char/chunk. Prompt ricaricato identico
# per ogni chunk → regole sempre rispettate anche su libri lunghi.
LLM_SAFE_OUTPUT_CHUNK = int(LLM_MAX_TOKENS * LLM_CHARS_PER_TOKEN * LLM_OUTPUT_SAFETY_MARGIN)

_SCRIPT_DIR = Path(__file__).parent.resolve()

_llm_client = None
# Il client vive qui (e i test lo sostituiscono qui): llm_client lo chiede a
# questo modulo a ogni chiamata, cosi' community/abuse non ci importano piu'.
llm_client.configure(client_fn=lambda: _llm_client, model_fn=lambda: LLM_MODEL,
                     available_fn=lambda: _llm_available())

BASE_URL = _env_str("ABM_BASE_URL", "").rstrip("/")

# ---------------------------------------------------------------------------
# Module-level configured state (set via configure())
# ---------------------------------------------------------------------------

_jobs = None            # reference to jobs dict in audiobook_app
_upload_dir = None      # Path to data directory
_llm_leak_audit = _MonthlyJsonl("llm_leak_audit", lambda: _upload_dir, compact=False,
                                keep_months=_jsonl_audit.audit_keep_months)
_download_tokens = None # reference to token dict in audiobook_app
_save_tokens = None     # callable: persist tokens to disk
_log_activity = lambda *a, **kw: None   # callable: log activity (default: no-op)
_jobs_lock = None       # threading.Lock injected by configure(); guard _set_job_status before configure
_invalidate_voices_cache = lambda: None  # callable (default: no-op)
_retention_sec = 64800  # job retention in seconds (configurable via ABM_JOB_RETENTION_SEC)
_gemini_retention_sec = 172800  # job retention per voci PREMIUM/Gemini (ABM_GEMINI_JOB_RETENTION_SEC)
_write_email_marker = None  # callable(work_dir, when): mark job dir as email-sent
_lookup_client_email = lambda cid: ""  # callable(cid) -> email or ""
_build_descriptor = None  # callable(job, phase) -> recovery descriptor dict
_send_push = None  # callable(job_id, event, title): invia push FCM (non-fatal)
# callable(client_id, exclude_job_id) -> (capped, active, max): tetto di
# generazioni FREE contemporanee per client. Iniettata perche' il ramo
# auto-gen chiama run_generation senza passare da /api/generate.
_client_gen_cap_reached = None

# Storico account (accounts.py): esito terminale del job e token di download.
_account_job_status = None  # callable(job_id, status) -> bool
_account_token = None       # callable(job_id, token) -> bool


def _account_notify_status(job, status):
    """Riporta l'esito allo storico account. `partial` vale come consegna."""
    if _account_job_status is None or not isinstance(job, dict):
        return
    try:
        jid = job.get("job_id") or _job_id_for(job)
        if not jid:
            return
        st = {"partial": "done", "canceled": "cancelled"}.get(status, status)
        _account_job_status(jid, st)
    except Exception as e:  # noqa: BLE001
        print(f"[account] status hook failed (non-fatal): {e}", flush=True)


def _account_notify_token(job_id, token):
    if _account_token is None or not job_id or not token:
        return
    try:
        _account_token(job_id, token)
    except Exception as e:  # noqa: BLE001
        print(f"[{job_id}] account token hook failed (non-fatal): {e}", flush=True)


# Predicato voce PREMIUM Gemini: definizione unica in voice_utils (modulo foglia).
from voice_utils import is_gemini_voice as _is_gemini_voice
from voice_utils import is_speechify_voice as _is_speechify_voice
from voice_utils import is_voxcpm_voice as _is_voxcpm_voice
from voice_utils import is_pocket_voice as _is_pocket_voice
from voice_utils import is_fish_voice as _is_fish_voice
from voice_utils import is_premium_voice as _is_premium_voice
from voice_utils import is_cloned_voice as _is_cloned_voice, parse_rate_pct as _parse_rate_pct, rate_step as _rate_step
from voice_utils import cloned_voice_kind as _cloned_voice_kind
from voice_utils import voice_for_log as _voice_for_log


def _retention_for_job(job):
    """Retention sec per il job (Gemini -> _gemini_retention_sec).
    Fallback su `opt_voice` per il flusso optimize-only/batch dove `voice`
    non e' ancora settato (lo /api/generate lo scrive, /api/optimize no).
    La finestra dichiarata in email NON dipende dal cold storage: il cold
    decide solo se servire il file da locale o da presigned URL, non per
    quanto resta disponibile. L'unica estensione (PREMIUM mai scaricato) e'
    una salvaguardia applicata a valle dal cleanup, non promessa in email."""
    if not isinstance(job, dict):
        return _retention_sec
    v = job.get("voice", "") or job.get("opt_voice", "")
    return _gemini_retention_sec if _is_premium_voice(v) else _retention_sec

CHAPTER_SILENCE_SEC = 3  # secondi di silenzio all'inizio di ogni capitolo


# ---------------------------------------------------------------------------
# Spill dei testi capitolo su disco (contenimento RAM)
# ---------------------------------------------------------------------------
# Incidente 2026-08-21 (freeze prod, thrash livelock su RAM+swap): jobs{} tiene
# in memoria `info.chapters[].text` (piu' `job["translated_chapters"]`) per
# l'INTERA finestra di retention (24/48/96h), perche' l'unico punto che libera
# l'entry e' `_cleanup_job` alla scadenza. Con ABM_MAX_TEXT_CHARS=3.1M e decine
# di job vivi la RSS cresce monotona finche' il kernel entra in thrash.
#
# Ai terminali il testo non serve piu' in RAM: viene serializzato (gzip+JSON)
# nella job dir e ricaricato on-demand da chi ne ha bisogno (snapshot .abm,
# export, eventuale ri-generazione). Il file sta nella RADICE della job dir,
# NON in output*/, quindi hot-evict/cold-offload non lo toccano; sparisce con
# la job dir alla retention, insieme all'entry in jobs{}.

_SPILL_FILENAME = ".chapters_spill.json.gz"

# Stati oltre i quali il testo capitolo non serve piu' in memoria.
# "optimized"/"translated" NON sono terminali: da li' l'utente puo' ancora
# lanciare la generazione audio.
_TERMINAL_STATUSES = frozenset(("done", "partial", "error", "cancelled", "canceled"))


def _spill_path(job_id):
    """Path del file di spill per il job, o None se la job dir non esiste."""
    if not _upload_dir or not job_id:
        return None
    jdir = Path(_upload_dir) / str(job_id)
    if not jdir.is_dir():
        return None
    return jdir / _SPILL_FILENAME


def spill_job_texts(job_id, job=None):
    """Serializza i testi capitolo nella job dir e li svuota dalla RAM.

    Ritorna True se lo spill e' stato eseguito ora, False se non applicabile
    (job/dir assenti, nessun testo, spill gia' fatto) o in caso di errore I/O.
    In nessun caso il testo viene perso: si svuota la RAM solo dopo che il file
    e' stato scritto e rinominato con successo.
    """
    import gzip

    if job is None:
        job = (_jobs or {}).get(job_id)
    if not isinstance(job, dict) or job.get("_texts_spilled"):
        return False

    info = job.get("info")
    chapters = list(getattr(info, "chapters", None) or [])
    translated = job.get("translated_chapters") or []
    if not any(getattr(ch, "text", "") for ch in chapters) and not translated:
        return False

    path = _spill_path(job_id)
    if path is None:
        return False

    payload = {
        "chapters": {str(getattr(ch, "index", i)): (getattr(ch, "text", "") or "")
                     for i, ch in enumerate(chapters)},
        "translated": translated,
    }
    freed = sum(len(t) for t in payload["chapters"].values())
    freed += sum(len(c.get("text", "") or "") for c in translated if isinstance(c, dict))

    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        with gzip.open(tmp, "wt", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception as e:
        try:
            tmp.unlink()
        except OSError:
            pass
        print(f"[{job_id}] spill testi FALLITO (testi mantenuti in RAM): {e}")
        return False

    for ch in chapters:
        try:
            ch.text = ""
        except Exception:
            pass
    if translated:
        job["translated_chapters"] = []
    job["_texts_spilled"] = True
    print(f"[{job_id}] spill testi su disco: {freed} char liberati dalla RAM")
    return True


def load_spilled_texts(job_id):
    """Rilegge i testi spillati. Ritorna dict con chiavi 'chapters'/'translated'
    (mapping index->testo e lista capitoli tradotti). {} se non c'e' spill."""
    import gzip

    path = _spill_path(job_id)
    if path is None or not path.exists():
        return {}
    try:
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception as e:
        print(f"[{job_id}] lettura spill testi fallita: {e}")
        return {}
    if not isinstance(data, dict):
        return {}
    raw = data.get("chapters") or {}
    chapters = {}
    for k, v in raw.items():
        try:
            chapters[int(k)] = v
        except (TypeError, ValueError):
            continue
    return {"chapters": chapters, "translated": data.get("translated") or []}


def chapter_texts(job_id, job=None):
    """Mapping {index: testo} dei capitoli del job, letto dalla RAM o, se il
    job e' stato spillato, dal disco. NON reidrata il job: il dict ritornato e'
    temporaneo e viene rilasciato dal chiamante a fine richiesta."""
    if job is None:
        job = (_jobs or {}).get(job_id)
    info = job.get("info") if isinstance(job, dict) else None
    chapters = list(getattr(info, "chapters", None) or [])
    out = {}
    for i, ch in enumerate(chapters):
        out[getattr(ch, "index", i)] = getattr(ch, "text", "") or ""
    if isinstance(job, dict) and job.get("_texts_spilled"):
        spilled = load_spilled_texts(job_id).get("chapters") or {}
        for idx, txt in spilled.items():
            if txt and not out.get(idx):
                out[idx] = txt
    return out


def rehydrate_job_texts(job_id, job=None):
    """Rimette i testi spillati dentro `info.chapters[].text` (e
    `translated_chapters`). Serve ai flussi che rilavorano il job dopo un
    terminale (ri-generazione audio, preview). Ritorna True se ha reidratato."""
    if job is None:
        job = (_jobs or {}).get(job_id)
    if not isinstance(job, dict) or not job.get("_texts_spilled"):
        return False
    data = load_spilled_texts(job_id)
    if not data:
        return False
    texts = data.get("chapters") or {}
    info = job.get("info")
    for i, ch in enumerate(getattr(info, "chapters", None) or []):
        txt = texts.get(getattr(ch, "index", i))
        if txt:
            try:
                ch.text = txt
            except Exception:
                pass
    if data.get("translated"):
        job["translated_chapters"] = data["translated"]
    job["_texts_spilled"] = False
    return True


def _job_id_for(job):
    """Reverse lookup job -> job_id. Snapshot della dict per non esplodere se
    un altro thread la muta (cfr. incidente cleanup loop RuntimeError)."""
    if not _jobs:
        return None
    for k, v in list(_jobs.items()):
        if v is job:
            return k
    return None


def _refund_quota_unclaimed_recovery(job_id, job):
    """Job heartbeat ripreso dal recovery dopo un riavvio e annullato prima che
    la sua pagina si ricollegasse (marker `pending_jobs.HB_AWAIT_CLIENT`
    ancora su): non sappiamo se l'utente se n'era andato o se il riavvio gli
    ha fatto perdere il filo, quindi la quota caratteri torna al client.
    Ritorna i caratteri stornati."""
    if not job.pop(pending_jobs.HB_AWAIT_CLIENT, None):
        return 0
    ref = job.pop("_free_tts_quota_ref", None)
    if not ref:
        return 0
    try:
        n = free_tts_quota.refund(ref[0], ref[1], email=ref[2] if len(ref) > 2 else "")
        if n:
            print(f"[{job_id}] free TTS quota refunded: -{n:,} chars "
                  f"(recovered after restart, page never came back)", flush=True)
        return n
    except Exception as e:  # noqa: BLE001
        print(f"[{job_id}] free_tts_quota refund failed (non-fatal): {e}", flush=True)
        return 0


def _set_job_status(job, status):
    """Thread-safe job status update.

    Sui terminali libera i testi capitolo dalla RAM (spill su disco). Lo spill
    fa I/O e viene eseguito FUORI dal lock per non bloccare gli altri thread.
    """
    if _jobs_lock:
        with _jobs_lock:
            job["status"] = status
    else:
        job["status"] = status

    if status in _TERMINAL_STATUSES and isinstance(job, dict) and not job.get("_texts_spilled"):
        try:
            jid = job.get("job_id") or _job_id_for(job)
            if jid:
                spill_job_texts(jid, job)
        except Exception as e:
            print(f"[spill] errore non fatale su status={status}: {e}")

    # Quota caratteri voci standard: il riferimento (client, chiave) e' posato
    # da /api/generate al consume e consumato qui con pop() su OGNI terminale;
    # lo storno avviene solo su errore server (nulla prodotto). Cancellazione
    # utente e consegne (anche parziali) restano addebitate.
    if status in _TERMINAL_STATUSES and isinstance(job, dict):
        _ftq_ref = job.pop("_free_tts_quota_ref", None)
        if status == "error" and _ftq_ref:
            try:
                # 3 elementi dalla v3.67: il terzo e' l'email del gate, da
                # stornare anche sul contatore del cap. Descrittori vecchi
                # (2 elementi) restano validi.
                _ftq_mail = _ftq_ref[2] if len(_ftq_ref) > 2 else ""
                _n = free_tts_quota.refund(_ftq_ref[0], _ftq_ref[1], email=_ftq_mail)
                if _n:
                    print(f"[{_ftq_ref[1]}] free TTS quota refunded: -{_n:,} chars "
                          f"(server error)", flush=True)
            except Exception as _ftq_err:
                print(f"free_tts_quota refund failed (non-fatal): {_ftq_err}", flush=True)

    # Telemetria di carico: esito e durata della generazione TTS. Il marker
    # `_lm_gen_t0` viene posato da run_generation e consumato qui con pop(),
    # cosi' ogni generazione conta esattamente una volta e i terminali che non
    # vengono dalla sintesi (ottimizzazione, traduzione) restano fuori.
    if status in _TERMINAL_STATUSES and isinstance(job, dict):
        t0 = job.pop("_lm_gen_t0", None)
        if t0:
            try:
                premium = is_premium_job(job)
                load_metrics.observe("job", max(0.0, time.time() - t0),
                                     premium=premium)
                if status in ("done", "partial"):
                    load_metrics.incr("done_p" if premium else "done")
                elif status == "error":
                    load_metrics.incr("err_p" if premium else "err")
                else:
                    load_metrics.incr("cancel")
                failed = int(job.get("failed_chunks") or 0)
                if failed:
                    load_metrics.incr("chunk_fail", failed)
            except Exception:
                pass

    if status in _TERMINAL_STATUSES:
        _account_notify_status(job, status)


def configure(jobs, upload_dir, download_tokens, save_tokens_fn, log_activity_fn,
              invalidate_voices_cache_fn=None, jobs_lock=None,
              retention_sec=None, gemini_retention_sec=None, write_email_marker_fn=None,
              lookup_client_email_fn=None, build_descriptor_fn=None, send_push_fn=None,
              client_gen_cap_fn=None, account_job_status_fn=None, account_token_fn=None):
    """Inietta i riferimenti alle strutture dati condivise di audiobook_app.
    Chiamare una volta al startup, prima di avviare qualsiasi thread.
    """
    global _jobs, _upload_dir, _download_tokens, _save_tokens, _log_activity
    global _invalidate_voices_cache, _jobs_lock, _retention_sec
    global _gemini_retention_sec, _write_email_marker, _lookup_client_email
    global _build_descriptor, _send_push, _client_gen_cap_reached
    global _account_job_status, _account_token
    _jobs = jobs
    _upload_dir = Path(upload_dir)
    _download_tokens = download_tokens
    _save_tokens = save_tokens_fn
    _log_activity = log_activity_fn
    if invalidate_voices_cache_fn is not None:
        _invalidate_voices_cache = invalidate_voices_cache_fn
    _jobs_lock = jobs_lock
    _retention_sec = retention_sec if retention_sec is not None else 64800
    _gemini_retention_sec = gemini_retention_sec if gemini_retention_sec is not None else 172800
    _write_email_marker = write_email_marker_fn
    if lookup_client_email_fn is not None:
        _lookup_client_email = lookup_client_email_fn
    if build_descriptor_fn is not None:
        _build_descriptor = build_descriptor_fn
    if send_push_fn is not None:
        _send_push = send_push_fn
    if client_gen_cap_fn is not None:
        _client_gen_cap_reached = client_gen_cap_fn
    if account_job_status_fn is not None:
        _account_job_status = account_job_status_fn
    if account_token_fn is not None:
        _account_token = account_token_fn

    # Inizializza client LLM (se API key presente)
    _init_llm()


# ---------------------------------------------------------------------------
# LLM client init (OpenAI-compatible)
# ---------------------------------------------------------------------------

def _init_llm():
    """Initialize LLM client and verify presence of essential prompts."""
    global _llm_client
    if not LLM_API_KEY:
        print("[startup] LLM text optimization disabled (ABM_LLM_API_KEY not set)")
        return
    _llm_client = llm_client.build_client(LLM_API_KEY, LLM_API_BASE)
    if _llm_client is None:
        print("WARNING: openai library not installed \u2014 LLM optimization disabled. Run: pip install openai", flush=True)
        return
    # Verifica almeno il prompt generico
    generic_path = llm_client.PROMPT_DIR / "prompt_tts_generic.md"
    if not generic_path.exists():
        print(f"WARNING: {generic_path} not found \u2014 LLM optimization may fail.", flush=True)
    else:
        print(f"[startup] LLM text optimization enabled (Model: {LLM_MODEL}, MaxTokens: {LLM_MAX_TOKENS}, Reasoning: {llm_thinking_summary()})")


def _llm_available():
    """True se l'ottimizzazione LLM è disponibile."""
    return _llm_client is not None


# ---------------------------------------------------------------------------
# Rilevamento lingua del libro (stesso client LLM dell'ottimizzazione)
# ---------------------------------------------------------------------------

LANG_DETECT_MIN_PARA_CHARS = 80    # paragrafo "sostanzioso"
LANG_DETECT_MAX_PARA_CHARS = 600   # tetto per paragrafo nel campione
LANG_DETECT_TIMEOUT_SEC = 20.0     # un solo tentativo, niente retry

_LANG_DETECT_PROMPT = (
    "You are a language identification system. The user sends an excerpt "
    "from a book. Reply with ONLY the ISO 639-1 two-letter code of the "
    "language the excerpt is written in (for example: it, en, de, fr). "
    "No other text, no punctuation, no explanations."
)


def _pick_language_sample(chapters):
    """Campione di 3 paragrafi consecutivi per il rilevamento lingua.

    Parte da meta' libro e cerca la prima terna di paragrafi consecutivi
    "sostanziosi" (>= LANG_DETECT_MIN_PARA_CHARS char); se non la trova dal
    centro in poi riprova dall'inizio. Fallback: 3 paragrafi consecutivi
    non vuoti dal centro (o dall'inizio), poi primi 1500 caratteri del
    testo. Ogni paragrafo del campione e' troncato a
    LANG_DETECT_MAX_PARA_CHARS. Ritorna "" se non c'e' testo.
    """
    paras = []
    for ch in chapters or []:
        for p in re.split(r"\n\s*\n", getattr(ch, "text", "") or ""):
            p = p.strip()
            if p:
                paras.append(p)
    if not paras:
        return ""

    def _find_run(start, min_chars):
        for i in range(start, len(paras) - 2):
            run = paras[i:i + 3]
            if all(len(p) >= min_chars for p in run):
                return run
        return None

    mid = len(paras) // 2
    run = (_find_run(mid, LANG_DETECT_MIN_PARA_CHARS)
           or _find_run(0, LANG_DETECT_MIN_PARA_CHARS)
           or _find_run(mid, 1)
           or _find_run(0, 1))
    if run:
        return "\n\n".join(p[:LANG_DETECT_MAX_PARA_CHARS] for p in run)
    return "\n\n".join(paras)[:1500]


def detect_book_language(info):
    """Rileva la lingua del libro via LLM quando i metadati non la indicano.

    Usa lo stesso client dell'ottimizzazione AI (_llm_client, ABM_LLM_*).
    Chiamata non-streaming, deterministica, un solo tentativo. Fallimento
    silenzioso: ritorna il codice ISO 639-1 ("it", "en", ...) oppure ""
    (LLM non configurato, campione vuoto, errore o risposta non valida).
    """
    if _llm_client is None:
        return ""
    sample = _pick_language_sample(getattr(info, "chapters", None))
    if not sample:
        return ""
    try:
        # Thinking sempre off (default di chat_once): con max_tokens=8 il
        # budget verrebbe bruciato dal reasoning_content e la risposta
        # arriverebbe vuota.
        raw = llm_client.chat_once(_LANG_DETECT_PROMPT, sample, temperature=0,
                                   max_tokens=8, timeout=LANG_DETECT_TIMEOUT_SEC,
                                   llm=_llm_client, model_name=LLM_MODEL)
    except Exception as e:
        print(f"[lang-detect] LLM call failed (non-fatal): {e}")
        return ""
    code = raw.lower().split()[0].strip("\"'.,;:`") if raw else ""
    code = code.split("-")[0]
    # ISO 639-1 = sempre 2 lettere: una regex piu' lasca ({2,3}) farebbe
    # passare token inglesi tipo "the" da risposte verbose.
    if re.fullmatch(r"[a-z]{2}", code):
        print(f"[lang-detect] detected language: {code}")
        return code
    print(f"[lang-detect] invalid LLM reply {raw!r} (non-fatal)")
    return ""


# ---------------------------------------------------------------------------
# Helper classes
# ---------------------------------------------------------------------------

class _CancelledError(Exception):
    """Raised when a generation job is cancelled."""
    pass


class _JobDirGoneError(Exception):
    """La job dir e' sparita sotto il thread mentre sintetizzava.

    Non e' un guasto del motore vocale: il cleanup per heartbeat perso
    cancella la cartella del job, e un chunk gia' in volo se ne accorge solo
    quando prova a scrivere il proprio file. I ritentativi del motore durano
    piu' del controllo di annullamento a inizio giro, quindi fra il controllo
    e la scrittura c'e' una finestra in cui la cartella puo' sparire.

    Distinguerla serve a due cose: non ritentare una scrittura su un path che
    non esiste piu' (il fallback al silenzio fallirebbe sullo stesso path,
    rilanciando a cascata) e non registrare come «morte silenziosa» una
    cancellazione voluta. L'esito del job resta `error` — non e' stato
    consegnato niente, e su `error` la quota gratuita viene stornata.
    """
    pass


def _job_dir_gone(job, work_dir):
    """True se la cartella del job e' stata cancellata sotto il thread.

    Servono due indizi insieme. Il solo flag di annullamento non basta:
    l'annullamento chiesto dall'utente lascia la cartella al suo posto. La
    sola cartella mancante nemmeno: un path di consegna andato a buon fine
    puo' averla ripulita, e li' un guasto va ancora registrato come tale.
    Insieme, invece, descrivono un caso solo — il cleanup posa il flag e poi
    cancella — e permettono di distinguerlo da un guasto vero.
    """
    try:
        if not (job or {}).get("cancelled"):
            return False
        return not os.path.isdir(str(work_dir))
    except Exception:      # noqa: BLE001 - un dubbio vale «non e' sparita»
        return False


# F1a: il modello del libro e' book_model.Chapter/BookInfo anche per TXT e ABM.


# ---------------------------------------------------------------------------
# File parsers: in plain_parsers (F1b); qui restano i nomi storici
# ---------------------------------------------------------------------------

from plain_parsers import parse_abm, parse_txt  # noqa: E402,F401


# ---------------------------------------------------------------------------
# LLM text optimization helpers
# ---------------------------------------------------------------------------

# Chunker paragrafo/frase: versione canonica unica in translation_core
# (include il fix "sep space": conteggio dello spazio di join tra frasi;
# la copia locale pre-unificazione poteva superare max_chars di n-1 char
# su paragrafi giganti, rischiando risposte LLM troncate).
# Confini fissati da test/test_chunker_golden.py.
_split_text_into_chunks = translation_core.split_text_into_chunks


# Pattern di preamboli/postfazioni meta che il LLM a volte emette nonostante
# il prompt vieti commenti.
_LLM_PREAMBLE_PATTERNS = (
    # Inglese
    r"^(understood|sure|certainly|of\s+course|got\s+it|okay|ok|alright|"
    r"here(?:'s|\s+is)\s+(?:the\s+)?(?:optimized|cleaned|edited|revised)(?:\s+text|\s+version)?|"
    r"below\s+is\s+the|following\s+the\s+rules?|according\s+to\s+the\s+rules?|"
    r"as\s+requested|as\s+instructed|noted)\b",
    # Italiano
    r"^(capito|compreso|d[\u2019']accordo|ho\s+capito|perfetto|va\s+bene|certo|"
    r"ecco\s+(?:il|la|una)?\s*(?:testo|versione)(?:\s+ottimizzata?|\s+rivista|\s+pulita|\s+corretta)?|"
    r"seguendo\s+le\s+regole|secondo\s+le\s+regole|come\s+richiesto)\b",
    # Francese / spagnolo / tedesco (difese minori ma utili)
    r"^(compris|d[\u2019']accord|voici\s+le\s+texte|suivant\s+les\s+r[\u00e8e]gles|"
    r"entendido|de\s+acuerdo|aqu[\u00ed][\s\t]+est[\u00e1a]\s+el\s+texto|"
    r"verstanden|hier\s+ist\s+der\s+text)\b",
)
_LLM_PREAMBLE_RE = re.compile(
    "|".join(_LLM_PREAMBLE_PATTERNS), re.IGNORECASE | re.UNICODE
)


# Igiene tipografica dell'output LLM. Il modello ogni tanto riconsegna la
# punteggiatura attaccata alla parola dopo ("Garzanti,Danny l'eletto") o
# staccata da quella prima ("Garzanti , Danny"), dove l'originale era
# corretto. Nessun motore TTS ci inciampa, ma il testo ottimizzato e' anche
# quello che l'utente rilegge e che finisce nell'.abm: lo spazio torna al suo
# posto qui, perche' dopo l'LLM nessuno stadio guarda piu' la tipografia.
#
# Solo virgola, punto e virgola e due punti seguiti da una lettera: i decimali
# (1,50), le migliaia (280.000) e gli orari (12:30) hanno una cifra dopo, gli
# URL (http://) un carattere non alfabetico, e restano intatti. Il punto resta
# fuori: spezzerebbe le sigle puntate (C.E.O.) che i prompt chiedono. Le
# lingue che non spaziano le parole (cinese, giapponese) usano la
# punteggiatura a larghezza piena, non questa; il lookahead le esclude
# comunque.
_LLM_SPAZIO_MANCANTE_RE = re.compile(r"([,;:])(?=[^\W\d_])(?![\u3040-\u9fff])")
_LLM_SPAZIO_DI_TROPPO_RE = re.compile(r"[ \t]+([,;:.!?])")


def _igiene_tipografica(text: str) -> str:
    """Rimette gli spazi attorno alla punteggiatura dove l'LLM li ha spostati."""
    text = _LLM_SPAZIO_DI_TROPPO_RE.sub(r"\1", text)
    return _LLM_SPAZIO_MANCANTE_RE.sub(r"\1 ", text)


def _sanitize_llm_output(text: str) -> str:
    """Rimuove contaminazioni tipiche dell'output LLM prima di passarlo al TTS.

    1) Preamboli/postfazioni meta
    2) Paragrafi/righe duplicate consecutive
    3) Igiene tipografica degli spazi attorno alla punteggiatura
    """
    if not text:
        return text

    # 1) Strip preamble: rimuovi in testa le prime righe che iniziano con un marcatore meta
    lines = text.splitlines()
    idx = 0
    while idx < len(lines) and not lines[idx].strip():
        idx += 1
    stripped_any = False
    while idx < len(lines):
        candidate = lines[idx].strip()
        if not candidate:
            if stripped_any:
                idx += 1
            break
        is_preamble = bool(_LLM_PREAMBLE_RE.match(candidate))
        is_meta_header = (
            len(candidate) <= 80 and candidate.endswith(":")
            and not candidate[0].islower()
        )
        if is_preamble or (stripped_any and is_meta_header):
            idx += 1
            stripped_any = True
            continue
        break

    # 2) Strip trailing meta: ultime righe tipo "Note: ..." o "[End of optimized text]"
    end = len(lines)
    while end > idx:
        tail = lines[end - 1].strip()
        if not tail:
            end -= 1
            continue
        if tail.startswith(("Note:", "Nota:", "[Note", "[End", "[Fine",
                            "\u2014 End", "- End")):
            end -= 1
            continue
        break

    cleaned = "\n".join(lines[idx:end]).strip("\n")

    # 3) Deduplica paragrafi consecutivi identici
    paragraphs = re.split(r"\n{2,}", cleaned)
    deduped = []
    for p in paragraphs:
        p_norm = p.strip()
        if not p_norm:
            continue
        if deduped and deduped[-1].strip() == p_norm:
            continue
        deduped.append(p)

    # 4) Deduplica righe consecutive identiche all'interno di un paragrafo
    final_paragraphs = []
    for p in deduped:
        plines = p.split("\n")
        out_lines = []
        for ln in plines:
            if out_lines and out_lines[-1].strip() and out_lines[-1].strip() == ln.strip():
                continue
            out_lines.append(ln)
        final_paragraphs.append("\n".join(out_lines))

    # 5) Igiene tipografica
    return _igiene_tipografica("\n\n".join(final_paragraphs).strip())


class _PromptLeakError(Exception):
    """Sollevata quando l'output LLM contiene un echo del system prompt.

    Caso reale osservato: cap. 15 di Libretto_Es_Frat2026_optimized.abm
    conteneva il file prompt_tts_it.md letterale al posto del capitolo.
    """


class _EmptyOutputError(Exception):
    """Sollevata quando la chiamata LLM non ha prodotto testo.

    Caso reale osservato il 3 settembre 2026: il capitolo piu' lungo di
    «Fuga dalla liberta'» (68.473 char) e' tornato vuoto dallo stream, e
    la stringa vuota valeva come ottimizzazione riuscita: il capitolo
    spariva dal libro, entrava vuoto nella cache .abm e non ripassava mai
    piu' dal modello. Un capitolo non ottimizzato si sente, un capitolo
    mancante no.
    """


class _LLMStallError(Exception):
    """Sollevata quando lo stream LLM non emette alcun evento entro
    LLM_FIRST_EVENT_TIMEOUT_SEC: il provider ha accettato la richiesta ma non
    ha iniziato a elaborarla (coda da sovraccarico). E' transitoria."""


# Frammenti del messaggio con cui il provider rinuncia a una richiesta rimasta
# in coda ("unable to start processing ... try again later"): errore senza
# status HTTP, quindi invisibile al controllo per codice.
_LLM_OVERLOAD_MARKERS = llm_client.OVERLOAD_MARKERS


class _FirstEventWatchdog:
    """Chiude lo stream se non arriva il primo evento entro `timeout` secondi,
    o se il job viene annullato mentre si aspetta. Chiudere lo stream da un
    altro thread sblocca l'iterazione (httpx.ReadError o fine silenziosa):
    `reason` dice al chiamante perche' e' successo."""

    def __init__(self, stream, timeout, job=None):
        self.reason = None
        self._stream = stream
        self._job = job
        self._deadline = time.monotonic() + timeout
        self._poll = max(0.01, min(1.0, timeout / 4.0))
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="llm-first-event-watchdog")
        self._thread.start()

    def _run(self):
        while not self._stop.wait(self._poll):
            if self._job is not None and self._job.get("opt_cancelled"):
                self.reason = "cancelled"
            elif time.monotonic() >= self._deadline:
                self.reason = "stall"
            else:
                continue
            try:
                self._stream.close()
            except Exception:
                pass
            return

    def stop(self):
        self._stop.set()


_LEAK_PREFIX_LEN = 120      # char di "fingerprint" presi dal capo del prompt
_LEAK_PREFIX_MIN = 60       # soglia minima utile per evitare match casuali su prompt cortissimi
_LEAK_SEARCH_WINDOW = 400   # finestra iniziale dell'output in cui cercare il prefix (tollera heading saltati)
_LEAK_BLOCK_LEN = 200       # dimensione blocco contiguo per lo scan generale
_LEAK_BLOCK_STEP = 150      # passo dello scan: overlap di 50 char per non perdere match a cavallo del confine


def _is_prompt_leak(text, system_prompt):
    """True se `text` appare essere un echo del system prompt.

    Strategia (uno qualsiasi dei check basta → leak):
    - prefix match: i primi ~_LEAK_PREFIX_LEN char strippati del prompt
      appaiono nei primi _LEAK_SEARCH_WINDOW char dell'output
      (offset tollerato — il modello a volte salta il primo heading markdown);
    - block match: almeno un blocco contiguo di _LEAK_BLOCK_LEN char del
      system prompt compare letterale nell'output.

    Robusto cross-lingua: non dipende da marker hardcoded ma dal contenuto
    effettivo del prompt caricato.
    """
    if not text or not system_prompt:
        return False
    prompt_norm = system_prompt.strip()
    prompt_head = prompt_norm[:_LEAK_PREFIX_LEN].strip()
    if len(prompt_head) >= _LEAK_PREFIX_MIN and prompt_head in text[:_LEAK_SEARCH_WINDOW]:
        return True
    for offset in range(0, max(1, len(prompt_norm) - _LEAK_BLOCK_LEN), _LEAK_BLOCK_STEP):
        block = prompt_norm[offset:offset + _LEAK_BLOCK_LEN]
        if len(block) >= _LEAK_BLOCK_LEN and block in text:
            return True
    return False


def _write_llm_audit(*, job=None, job_id=None, chapter_num=None,
                    chapter_title="", chunk_index=None, outcome="",
                    chars_input=0, chars_output=0,
                    leaked_preview=""):
    """Append-only JSONL audit per eventi prompt-leak (best-effort, non-fatal).

    File: _upload_dir / "llm_leak_audit_YYYY-MM.jsonl"
    Schema: ts, job_id, chapter_num/title, chunk_index, outcome, model,
    lang, chars_input/output, leaked_preview (max 200 char).
    """
    try:
        if _upload_dir is None:
            return
        from datetime import datetime, timezone
        ts = datetime.now(timezone.utc)
        # Risolvi lang/job_id da job se non passati esplicitamente
        resolved_job_id = job_id
        lang = ""
        if job is not None:
            if not resolved_job_id:
                resolved_job_id = job.get("job_id", "")
            lang = _norm_lang(job.get("opt_lang"))
        rec = {
            "ts": ts.isoformat(),
            "job_id": resolved_job_id or "",
            "chapter_num": chapter_num,
            "chapter_title": chapter_title or "",
            "chunk_index": chunk_index,
            "outcome": outcome,
            "model": LLM_MODEL,
            "lang": lang,
            "chars_input": int(chars_input or 0),
            "chars_output": int(chars_output or 0),
            "leaked_preview": (leaked_preview or "")[:200],
        }
        _llm_leak_audit.append(rec)
    except Exception as e:
        # Audit non deve mai bloccare il flusso utente
        print(f"[llm-audit] write failed: {e}")


def _get_llm_prompt(lang_code="it"):
    """
    Ritorna il prompt specifico per la lingua, o quello generico come fallback.
    lang_code può essere un codice ISO (it, en, fr...) o un locale (it-IT).
    """
    lang = _norm_lang(lang_code or "it")
    return llm_client.tts_prompt(lang, log=lambda name: print(f"[LLM] Using prompt file: {name}"))

def _call_llm(user_content, job=None, max_retries=None):
    """Call LLM API with streaming. Returns optimized text.
    Retries on transient network errors with exponential backoff.
    """
    # Lingua del prompt LLM = lingua TTS selezionata dall'utente (non lingua
    # dell'input). Fonte primaria: opt_lang (settato da /api/optimize a partire
    # dal selector di lingua TTS). Fallback: estrazione dal voice id, che pero'
    # funziona solo per voci Edge/Google (es. "it-IT-X", "en-US-Chirp3-HD-X")
    # e fallisce per Gemini (es. "gemini:flash31:Zephyr" -> nessuna lingua
    # estraibile -> prompt generico).
    lang = "it"
    if job:
        opt_lang = (job.get("opt_lang") or "").strip()
        if opt_lang:
            lang = _norm_lang(opt_lang)
        else:
            voice = job.get("voice") or job.get("opt_voice", "")
            if isinstance(voice, str) and voice and not _is_gemini_voice(voice):
                lang = _norm_lang(voice)

    prompt = _get_llm_prompt(lang)

    if max_retries is None:
        max_retries = LLM_MAX_RETRIES

    messages = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": user_content},
    ]
    last_exc = None
    leak_attempts = 0
    empty_attempts = 0
    attempt = 0
    # Loop con due budget indipendenti:
    # - `attempt` -> retry transient (network/5xx/429), consuma slot solo su Exception
    # - `leak_attempts` -> retry anti-leak, consuma slot solo su prompt-leak detectato
    # Il leak retry NON consuma il budget transient e viceversa.
    while attempt < max_retries:
        result_parts = []
        partial_streamed = 0
        watchdog = None
        try:
            # Configura i parametri per la chiamata (inclusi thinking e reasoning_effort).
            # Su retry anti-leak: temperature un filo piu' alta + reasoning off,
            # per ridurre la probabilita' che il modello "continui" il prompt.
            effective_temp = LLM_TEMPERATURE
            if leak_attempts > 0:
                effective_temp = min(LLM_TEMPERATURE + 0.1 * leak_attempts, 1.0)

            kwargs = {
                "model": LLM_MODEL,
                "messages": messages,
                "max_tokens": LLM_MAX_TOKENS,
                "temperature": effective_temp,
                "stream": True,
                "stream_options": {"include_usage": True},
                "timeout": LLM_REQUEST_TIMEOUT_SEC,
            }
            # Thinking esplicito: il default del provider e' "on" (vedi
            # llm_thinking_kwargs). Sul retry anti-leak lo si spegne comunque.
            if leak_attempts > 0:
                kwargs.update(llm_thinking_kwargs(effort="none", thinking=False))
            else:
                kwargs.update(llm_thinking_kwargs())

            stream = _llm_client.chat.completions.create(**kwargs)
            if LLM_FIRST_EVENT_TIMEOUT_SEC > 0:
                watchdog = _FirstEventWatchdog(
                    stream, LLM_FIRST_EVENT_TIMEOUT_SEC, job)
            call_usage = None
            for event in stream:
                if watchdog is not None:
                    watchdog.stop()
                # Check cancellation during streaming to stop consuming tokens
                if job is not None and job.get("opt_cancelled"):
                    stream.close()
                    raise _CancelledError("Optimization cancelled during streaming")

                # Il chunk finale (include_usage) porta usage e choices vuoto.
                if getattr(event, "usage", None) is not None:
                    call_usage = event.usage

                if not event.choices:
                    continue

                # Capture normal content
                if event.choices[0].delta.content:
                    chunk = event.choices[0].delta.content
                    result_parts.append(chunk)
                    if job is not None:
                        job["opt_streamed_chars"] = job.get("opt_streamed_chars", 0) + len(chunk)
                        partial_streamed += len(chunk)

                # Count reasoning tokens toward progress (but not output)
                if hasattr(event.choices[0].delta, "reasoning_content") and event.choices[0].delta.reasoning_content:
                    if job is not None:
                        job["opt_streamed_chars"] = job.get("opt_streamed_chars", 0) + len(event.choices[0].delta.reasoning_content)

            # Stream chiuso dal watchdog senza eccezione: non e' una risposta
            # vuota (budget e messaggio sbagliati), e' un provider che non e'
            # mai partito o un annullamento arrivato durante l'attesa.
            if watchdog is not None and watchdog.reason == "cancelled":
                raise _CancelledError("Optimization cancelled while waiting for the LLM")
            if watchdog is not None and watchdog.reason == "stall":
                raise _LLMStallError(
                    f"no event within {LLM_FIRST_EVENT_TIMEOUT_SEC:.0f}s")

            raw = "".join(result_parts)
            cleaned = _sanitize_llm_output(raw)
            if cleaned != raw:
                removed = len(raw) - len(cleaned)
                if job is not None and removed > 0:
                    job["opt_streamed_chars"] = max(
                        0, job.get("opt_streamed_chars", 0) - removed
                    )
                print(f"  [LLM] sanitized output: removed {removed} chars of meta/duplicates")

            # Uno stream che chiude senza contenuto non e' un'ottimizzazione
            # riuscita: e' una chiamata da rifare. Senza questo controllo la
            # stringa vuota risaliva fino al chiamante e cancellava il
            # capitolo. Budget suo, come quello anti-leak: un modello che
            # tace non e' un modello che sbaglia rete.
            if user_content.strip() and not cleaned.strip():
                if job is not None and partial_streamed > 0:
                    job["opt_streamed_chars"] = max(
                        0, job.get("opt_streamed_chars", 0) - partial_streamed)
                # I token del tentativo muto sono stati fatturati lo stesso:
                # si contano prima di buttarne via l'output (stesso pattern
                # del ramo prompt-leak).
                if job is not None and isinstance(job.get("opt_usage"), dict) and call_usage is not None:
                    job["opt_usage"]["prompt_tokens"] += int(
                        getattr(call_usage, "prompt_tokens", 0) or 0)
                    job["opt_usage"]["completion_tokens"] += int(
                        getattr(call_usage, "completion_tokens", 0) or 0)
                if empty_attempts < LLM_EMPTY_MAX_RETRIES:
                    empty_attempts += 1
                    print(f"  [LLM] risposta vuota (attempt {empty_attempts}/"
                          f"{LLM_EMPTY_MAX_RETRIES}), ritento")
                    time.sleep(1.0)
                    continue
                print(f"  [LLM] risposta vuota anche dopo "
                      f"{LLM_EMPTY_MAX_RETRIES} tentativi - rinuncio")
                raise _EmptyOutputError(
                    "LLM returned no text for a non-trivial input")

            # Detection prompt-leak. Su match: scarica chars accumulati e ritenta
            # con parametri degradati. Esauriti i tentativi -> _PromptLeakError
            # che il chiamante traduce in fallback all'input originale.
            # Il match letterale prende l'eco verbatim; il giudizio semantico
            # prende cio' che gli somiglia senza ripeterlo — preambolo,
            # rifiuto, e il capitolo tornato riassunto. Si interroga solo
            # quando il rapporto fra i caratteri e' gia' fuori banda, quindi
            # non tocca il caso normale. `""` = nessun motivo per scartare.
            reject_reason = "echo" if _is_prompt_leak(cleaned, prompt) else ""
            if not reject_reason:
                reject_reason = llm_output_judge.check(
                    user_content, cleaned, lang=lang,
                    job_id=(job or {}).get("job_id", ""),
                    chapter=(job or {}).get("opt_current_chapter", ""))
            if reject_reason:
                if job is not None and partial_streamed > 0:
                    job["opt_streamed_chars"] = max(0, job.get("opt_streamed_chars", 0) - partial_streamed)
                if leak_attempts < LLM_LEAK_MAX_RETRIES:
                    leak_attempts += 1
                    print(f"  [LLM] output rifiutato ({reject_reason}) (attempt {leak_attempts}/{LLM_LEAK_MAX_RETRIES}), retrying with degraded params")
                    # Il tentativo leaked ha comunque completato lo stream ed
                    # emesso usage: quei token sono stati realmente fatturati
                    # dal provider, quindi vanno accumulati prima di scartare
                    # l'output (stesso pattern del success path piu' sotto).
                    if job is not None and isinstance(job.get("opt_usage"), dict) and call_usage is not None:
                        job["opt_usage"]["prompt_tokens"] += int(
                            getattr(call_usage, "prompt_tokens", 0) or 0)
                        job["opt_usage"]["completion_tokens"] += int(
                            getattr(call_usage, "completion_tokens", 0) or 0)
                    time.sleep(1.0)
                    continue
                print(f"  [LLM] output rifiutato ({reject_reason}) anche dopo {LLM_LEAK_MAX_RETRIES} tentativi — rinuncio")
                if job is not None:
                    job["_last_leak_preview"] = cleaned[:200]
                    job["_last_leak_chars_output"] = len(cleaned)
                    job["_last_leak_reason"] = reject_reason
                raise _PromptLeakError(
                    f"LLM output rejected ({reject_reason})")

            if job is not None and isinstance(job.get("opt_usage"), dict):
                if call_usage is not None:
                    job["opt_usage"]["prompt_tokens"] += int(
                        getattr(call_usage, "prompt_tokens", 0) or 0)
                    job["opt_usage"]["completion_tokens"] += int(
                        getattr(call_usage, "completion_tokens", 0) or 0)
                else:
                    job["opt_usage"]["estimated"] = True
            return cleaned
        except _PromptLeakError:
            raise
        except _EmptyOutputError:
            raise
        except _CancelledError:
            raise
        except Exception as e:
            # Eccezione provocata dalla chiusura del watchdog (tipicamente
            # httpx.ReadError): va letta per la sua causa, non per il tipo.
            if watchdog is not None and watchdog.reason == "cancelled":
                raise _CancelledError(
                    "Optimization cancelled while waiting for the LLM") from e
            if (watchdog is not None and watchdog.reason == "stall"
                    and not isinstance(e, _LLMStallError)):
                e = _LLMStallError(
                    f"no event within {LLM_FIRST_EVENT_TIMEOUT_SEC:.0f}s")
            last_exc = e
            if job is not None and partial_streamed > 0:
                job["opt_streamed_chars"] = max(0, job.get("opt_streamed_chars", 0) - partial_streamed)
            err_name = type(e).__name__
            # Provider sovraccarico: nessun evento in tempo, oppure la rinuncia
            # esplicita dopo la coda. Transitorio, ma con pause lunghe.
            overload = isinstance(e, _LLMStallError) or llm_client.is_overload(e)
            # Rete client-side o 429/5xx del provider: ritentabile (llm_client).
            transient = overload or llm_client.is_transient(e)
            if not transient or attempt >= max_retries - 1:
                raise e
            if overload:
                wait = LLM_OVERLOAD_BACKOFF_SEC * (2 ** attempt)  # 20, 40, 80 s
            else:
                wait = 2 ** attempt  # 1, 2, 4, 8 seconds
            print(f"  [LLM] {err_name} (attempt {attempt+1}/{max_retries}), retry in {wait}s: {e}")
            time.sleep(wait)
            attempt += 1
        finally:
            if watchdog is not None:
                watchdog.stop()
    if last_exc:
        raise last_exc
    return "".join(result_parts)


def _is_trivial_input(text):
    """True se il testo è troppo banale per giustificare una chiamata LLM.

    Sono trivial:
    - Testo vuoto o solo whitespace.
    - Sotto LLM_TRIVIAL_INPUT_MIN_CHARS char (strippati).
    - Una sola riga di lunghezza < 2 * LLM_TRIVIAL_INPUT_MIN_CHARS senza
      punteggiatura terminale (titolo, nome proprio, intestazione). Il cap
      superiore evita di trattare come trivial prosa mal-estratta che ha
      perso la punteggiatura.

    Pass-through del testo originale elimina la causa principale di echo
    del system prompt (input povero di contesto).
    """
    if not text:
        return True
    stripped = text.strip()
    if not stripped:
        return True
    if len(stripped) < LLM_TRIVIAL_INPUT_MIN_CHARS:
        return True
    nonblank_lines = [ln for ln in stripped.splitlines() if ln.strip()]
    if (len(nonblank_lines) == 1
            and len(stripped) < 2 * LLM_TRIVIAL_INPUT_MIN_CHARS
            and not stripped.endswith((".", "!", "?", "…", '."'))):
        return True
    return False


def _optimize_chapter_text(text, chapter_num=None, total_chapters=None, job=None):
    """Optimize a single chapter's text, using chunking if needed."""
    label = f"[ch {chapter_num}/{total_chapters}]" if chapter_num else ""

    # Pre-filtro: input banale → pass-through, niente LLM.
    # Riduce drasticamente i casi di prompt echo (input povero di contesto
    # e' la causa principale del failure mode visto in produzione).
    if _is_trivial_input(text):
        print(f"  {label} LLM skipped: trivial input ({len(text)} chars)")
        return text

    chapter_title = ""
    if job is not None:
        chapter_title = job.get("opt_current_chapter", "") or ""

    def _record_leak(chunk_idx, chunk_text):
        leaked_preview = ""
        chars_output = 0
        reason = "echo"
        if job is not None:
            job.setdefault("opt_leak_chapters", []).append({
                "chapter_num": chapter_num,
                "chunk_index": chunk_idx,
                "ts": time.time(),
            })
            leaked_preview = job.pop("_last_leak_preview", "")
            chars_output = job.pop("_last_leak_chars_output", 0)
            # `echo` e' il vecchio match letterale e tiene l'outcome storico,
            # cosi' le righe di audit gia' scritte restano confrontabili.
            reason = job.pop("_last_leak_reason", "") or "echo"
        outcome = ("prompt_leak_fallback" if reason == "echo"
                   else f"output_rejected_{reason}")
        _write_llm_audit(
            job=job,
            job_id=(job.get("job_id") if job else None),
            chapter_num=chapter_num,
            chapter_title=chapter_title,
            chunk_index=chunk_idx,
            outcome=outcome,
            chars_input=len(chunk_text),
            chars_output=chars_output,
            leaked_preview=leaked_preview,
        )

    def _record_empty(chunk_idx, chunk_text):
        if job is not None:
            job.setdefault("opt_empty_chapters", []).append({
                "chapter_num": chapter_num,
                "chunk_index": chunk_idx,
                "ts": time.time(),
            })
        _write_llm_audit(
            job=job,
            job_id=(job.get("job_id") if job else None),
            chapter_num=chapter_num,
            chapter_title=chapter_title,
            chunk_index=chunk_idx,
            outcome="empty_output_fallback",
            chars_input=len(chunk_text),
            chars_output=0,
        )

    # Always chunk based on output-safe size so LLM response fits in MAX_TOKENS
    if len(text) <= LLM_SAFE_OUTPUT_CHUNK:
        print(f"  {label} LLM single call ({len(text):,} chars)")
        try:
            return _call_llm(text, job=job)
        except _PromptLeakError:
            print(f"  {label} prompt-leak fallback: returning original chapter text")
            _record_leak(None, text)
            return text
        except _EmptyOutputError:
            print(f"  {label} empty-output fallback: returning original chapter text")
            _record_empty(None, text)
            return text

    chunks = _split_text_into_chunks(text, LLM_SAFE_OUTPUT_CHUNK)
    print(f"  {label} LLM chunked: {len(chunks)} chunks ({len(text):,} chars total)")
    results = []
    any_llm_output = False
    for i, chunk in enumerate(chunks):
        if job is not None and job.get("opt_cancelled"):
            raise _CancelledError("Optimization cancelled between chunks")
        if len(chunks) > 1:
            if i == 0:
                user_content = f"[Parte {i+1} di {len(chunks)} \u2014 inizio del testo]\n\n{chunk}"
            elif i == len(chunks) - 1:
                user_content = f"[Parte {i+1} di {len(chunks)} \u2014 fine del testo]\n\n{chunk}"
            else:
                user_content = f"[Parte {i+1} di {len(chunks)} \u2014 continuazione]\n\n{chunk}"
        else:
            user_content = chunk
        try:
            results.append(_call_llm(user_content, job=job))
            any_llm_output = True
        except _PromptLeakError:
            print(f"  {label} prompt-leak fallback on chunk {i+1}/{len(chunks)}: using original chunk")
            _record_leak(i, chunk)
            results.append(chunk)
        except _EmptyOutputError:
            print(f"  {label} empty-output fallback on chunk {i+1}/{len(chunks)}: using original chunk")
            _record_empty(i, chunk)
            results.append(chunk)
        if i < len(chunks) - 1:
            time.sleep(LLM_INTER_CHUNK_SLEEP_SEC)  # rate limiting tra chunk
    joined = "\n\n".join(results)
    # Salta la sanitizzazione finale se tutto il contenuto e' fallback originale:
    # _sanitize_llm_output ha euristiche aggressive (preamble strip, dedup) che
    # sono pensate per output LLM, non per prosa originale dell'utente.
    if not any_llm_output:
        return joined
    return _sanitize_llm_output(joined)


# ---------------------------------------------------------------------------
# .abm snapshot generation
# ---------------------------------------------------------------------------

def _job_cover_bytes(job_id, job):
    """Risolve la cover del job e la ritorna come (bytes, filename) oppure None.
    Stessa logica usata da _generate_optimized_abm: legge il file puntato da
    job["cover_thumb"] se esiste su disco. Il filename ritornato e' usato dai
    writer per derivare l'estensione (.png/.jpg)."""
    cover_path = job.get("cover_thumb") if isinstance(job, dict) else None
    if cover_path and os.path.exists(cover_path):
        try:
            with open(cover_path, "rb") as cf:
                data = cf.read()
        except OSError:
            return None
        return (data, os.path.basename(cover_path))
    return None


def _generate_optimized_abm(job_id):
    """Generate an .abm file with AI-optimized text for email download."""
    import zipfile
    import io
    from datetime import datetime, timezone

    job = _jobs[job_id]
    info = job.get("info")
    if not info:
        return None, None

    buf = io.BytesIO()
    safe_title = _safe_filename(info.title) or "project"

    # Testi capitolo: dalla RAM, o dallo spill su disco se il job e' gia'
    # terminale (contenimento RAM, incidente 2026-08-21). Mapping temporaneo:
    # non reidrata il job, viene rilasciato all'uscita dalla funzione.
    _texts = chapter_texts(job_id, job)

    # Guard: se il job e' spillato ma lo spill non e' rileggibile, NON rigenerare
    # — riscriveremmo lo snapshot buono su disco con capitoli vuoti. Meglio
    # servire quello esistente (o fallire) che distruggere il contenuto.
    if job.get("_texts_spilled") and not any((t or "").strip() for t in _texts.values()):
        existing = job.get("optimized_abm_path") or ""
        if existing and os.path.exists(existing):
            print(f"[{job_id}] .abm: spill testi non rileggibile → servo lo "
                  f"snapshot gia' su disco")
            return existing, os.path.basename(existing)
        print(f"[{job_id}] .abm: spill testi non rileggibile e nessuno snapshot "
              f"su disco → rigenerazione annullata")
        return None, None

    # Use cumulative optimized_chapters if available; fall back to selected_chapters, then all chapters
    optimized = job.get("optimized_chapters")
    selected = job.get("selected_chapters")
    if optimized:
        chapter_set = set(optimized)
    elif selected:
        chapter_set = set(selected)
    else:
        chapter_set = None

    # Carica il system prompt della lingua del job per il check di sicurezza.
    # Best-effort: se manca lang, salta il check (graceful).
    safety_prompt = ""
    job_lang = _norm_lang(job.get("opt_lang"))
    if not job_lang and getattr(info, "language", ""):
        job_lang = _norm_lang(info.language)
    if job_lang:
        try:
            safety_prompt = _get_llm_prompt(job_lang)
        except Exception:
            safety_prompt = ""

    # Lo snapshot deve essere la prova di cosa leggera` il motore, non del testo
    # com'era prima: applichiamo la stessa preparazione di `_plan_chunks` con i
    # flag parentesi del job (assenti in fase di ottimizzazione = default della
    # generazione). Cosi` chi apre il .abm ritrova il maiuscolo gia' abbassato e
    # il punto dopo il titolo, che e` esattamente cio` che sentira`.
    paren = text_reflow.paren_strip_flags(job)

    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        chapters_manifest = []
        for ch in info.chapters:
            if chapter_set and ch.index not in chapter_set:
                continue
            ch_title = _normalize_shouting((ch.title or "").strip())
            ch_safe = _safe_filename(ch_title)[:50] or f"ch_{ch.index}"
            ch_filename = f"{ch.index:03d}_{ch_safe}.txt"

            # Safety-net: se il testo del capitolo contiene un echo del system
            # prompt, sostituiscilo con un placeholder prima di scriverlo nel
            # .abm. Difesa di ultimo miglio per lo SNAPSHOT scaricabile: il TTS
            # gia' usa ch.text direttamente, ergo il leak nel TTS va prevenuto
            # a monte (Task 4/5 in _call_llm + _optimize_chapter_text).
            ch_text_safe = _texts.get(ch.index, "") or ch.text
            ch_text_orig = ch_text_safe
            prompt_leak_flag = False
            if safety_prompt and _is_prompt_leak(ch_text_safe, safety_prompt):
                prompt_leak_flag = True
                print(f"[{job_id}] .abm safety-net: chapter {ch.index} contains "
                      f"prompt echo - replacing with placeholder")
                ch_text_safe = (f"[Capitolo non disponibile — anomalia di "
                                f"ottimizzazione rilevata in fase finale: "
                                f"{ch.title}]")
                _write_llm_audit(
                    job=job,
                    job_id=job_id,
                    chapter_num=ch.index,
                    chapter_title=ch.title,
                    chunk_index=None,
                    outcome="prompt_leak_safety_net",
                    chars_input=0,
                    chars_output=len(ch_text_orig),
                    leaked_preview=ch_text_orig[:200],
                )
            else:
                # `flatten=False`: il .abm si legge e si ri-carica come progetto,
                # i paragrafi restano. Le parole sono comunque quelle del TTS.
                # (Il placeholder di leak resta fuori: vive tra parentesi quadre
                # e lo stripping lo cancellerebbe.)
                ch_text_safe = prepare_tts_text(ch_text_safe, **paren, flatten=False,
                                                lang=getattr(info, "language", ""))

            zf.writestr(f"chapters/{ch_filename}", ch_text_safe)
            entry = {
                "index": ch.index,
                "filename": ch_filename,
                "title": ch_title,
                "word_count": ch.word_count,
            }
            if prompt_leak_flag:
                entry["prompt_leak"] = True
            chapters_manifest.append(entry)

        # Cover (logica condivisa con run_translation via _job_cover_bytes)
        has_cover = False
        cover_file = ""
        cover = _job_cover_bytes(job_id, job)
        if cover:
            cover_data, cover_orig = cover
            cover_ext = ".png" if cover_orig.lower().endswith(".png") else ".jpg"
            cover_file = f"cover{cover_ext}"
            zf.writestr(cover_file, cover_data)
            has_cover = True

        manifest = {
            "format": "audiobook-maker-project",
            "format_version": "1.0",
            "title": info.title,
            "author": getattr(info, "author", ""),
            "language": getattr(info, "language", ""),
            "has_cover": has_cover,
            "cover_file": cover_file,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "original_filename": job.get("original_filename", ""),
            "ai_optimized": True,
            "ai_optimized_at": datetime.now(timezone.utc).isoformat(),
            # Evidenza delle lavorazioni NON AI applicate al testo qui dentro.
            "tts_text_prepared": {
                "shouting_normalized": True,
                "heading_pause": True,
                "round_parens_read": text_reflow.reads_round_parens(job),
                "square_brackets_read": text_reflow.reads_square_brackets(job),
            },
            "chapters": chapters_manifest,
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

    buf.seek(0)
    # Save .abm to disk for email download.
    # Prefer the current epoch's output_{N}/ dir if set (so the ABM is
    # preserved per-generation alongside MP3/M4B). Fall back to work_dir
    # root when called during the optimization phase, before any audio
    # generation has run.
    work_dir = _upload_dir / job_id
    work_dir.mkdir(exist_ok=True)
    target_dir = work_dir
    out_dir_str = job.get("output_dir", "")
    if out_dir_str:
        out_dir = Path(out_dir_str)
        if out_dir.exists():
            target_dir = out_dir
    abm_name = f"{safe_title}_optimized.abm"
    abm_path = str(target_dir / abm_name)
    with open(abm_path, "wb") as f:
        f.write(buf.getvalue())
    # If we just wrote into output_dir, remove any stale copy left at
    # work_dir root from an earlier optimization-phase write.
    if target_dir != work_dir:
        legacy = work_dir / abm_name
        if legacy.exists() and str(legacy) != abm_path:
            try:
                legacy.unlink()
            except OSError:
                pass
    return abm_path, abm_name


# ---------------------------------------------------------------------------
# Completion emails
# ---------------------------------------------------------------------------

# ── Email: blocco "dettagli di generazione" ─────────────────────────────────
# Frasi con placeholder {…} formattate in Python. Entità HTML per gli accenti,
# come le altre chiavi email. I nomi modello PREMIUM usano le stesse stringhe
# del selettore UI (lbl_model_flash31/38) — deroga naming confermata 2026-06-06.
_EMAIL_MODEL_LABELS = {
    "flash31": "Gemini 3.1 Flash TTS",
    "flash38": "Gemini 3.8 TTS [PREMIUM+]",
    "simba-3.5": "Speechify.AI Simba 3.5",
}

_email_details_i18n = {
    "it": {
        "lang_line": "Hai generato questo audiolibro in lingua <strong>{lang}</strong> utilizzando <strong>{voice_type}</strong>.",
        "voice_type_standard": "Voci Standard",
        "voice_type_premium": "Voci PREMIUM",
        "voice_line": "Hai scelto la voce <strong>{voice}</strong> a velocit&agrave; <strong>{speed}</strong>.",
        "speed_normal": "normale",
        "style_line": "Istruzioni di stile: &laquo;{style}&raquo;.",
        "opt_yes": "Il testo &egrave; stato ottimizzato con l'AI prima della generazione audio.",
        "opt_no": "Il testo non &egrave; stato ottimizzato con l'AI.",
    },
    "en": {
        "lang_line": "You generated this audiobook in <strong>{lang}</strong> using <strong>{voice_type}</strong>.",
        "voice_type_standard": "Standard Voices",
        "voice_type_premium": "PREMIUM Voices",
        "voice_line": "You chose the voice <strong>{voice}</strong> at <strong>{speed}</strong> speed.",
        "speed_normal": "normal",
        "style_line": "Style instructions: &ldquo;{style}&rdquo;.",
        "opt_yes": "The text has been optimized with AI before audio generation.",
        "opt_no": "The text was not optimized with AI.",
    },
    "fr": {
        "lang_line": "Vous avez g&eacute;n&eacute;r&eacute; ce livre audio en langue <strong>{lang}</strong> avec les <strong>{voice_type}</strong>.",
        "voice_type_standard": "Voix Standard",
        "voice_type_premium": "Voix PREMIUM",
        "voice_line": "Vous avez choisi la voix <strong>{voice}</strong> &agrave; vitesse <strong>{speed}</strong>.",
        "speed_normal": "normale",
        "style_line": "Instructions de style&nbsp;: &laquo;&nbsp;{style}&nbsp;&raquo;.",
        "opt_yes": "Le texte a &eacute;t&eacute; optimis&eacute; par l'IA avant la g&eacute;n&eacute;ration audio.",
        "opt_no": "Le texte n'a pas &eacute;t&eacute; optimis&eacute; par l'IA.",
    },
    "es": {
        "lang_line": "Has generado este audiolibro en idioma <strong>{lang}</strong> utilizando <strong>{voice_type}</strong>.",
        "voice_type_standard": "Voces Est&aacute;ndar",
        "voice_type_premium": "Voces PREMIUM",
        "voice_line": "Has elegido la voz <strong>{voice}</strong> a velocidad <strong>{speed}</strong>.",
        "speed_normal": "normal",
        "style_line": "Instrucciones de estilo: &laquo;{style}&raquo;.",
        "opt_yes": "El texto ha sido optimizado con IA antes de la generaci&oacute;n de audio.",
        "opt_no": "El texto no ha sido optimizado con IA.",
    },
    "de": {
        "lang_line": "Sie haben dieses H&ouml;rbuch in der Sprache <strong>{lang}</strong> mit <strong>{voice_type}</strong> erstellt.",
        "voice_type_standard": "Standard-Stimmen",
        "voice_type_premium": "PREMIUM-Stimmen",
        "voice_line": "Sie haben die Stimme <strong>{voice}</strong> mit Geschwindigkeit <strong>{speed}</strong> gew&auml;hlt.",
        "speed_normal": "normal",
        "style_line": "Stilanweisungen: &bdquo;{style}&ldquo;.",
        "opt_yes": "Der Text wurde vor der Audioerzeugung mit KI optimiert.",
        "opt_no": "Der Text wurde nicht mit KI optimiert.",
    },
    "pt": {
        "lang_line": "Voc&ecirc; gerou este audiolivro no idioma <strong>{lang}</strong> usando <strong>{voice_type}</strong>.",
        "voice_type_standard": "Vozes Padr&atilde;o",
        "voice_type_premium": "Vozes PREMIUM",
        "voice_line": "Voc&ecirc; escolheu a voz <strong>{voice}</strong> na velocidade <strong>{speed}</strong>.",
        "speed_normal": "normal",
        "style_line": "Instru&ccedil;&otilde;es de estilo: &laquo;{style}&raquo;.",
        "opt_yes": "O texto foi otimizado com IA antes da gera&ccedil;&atilde;o do &aacute;udio.",
        "opt_no": "O texto n&atilde;o foi otimizado com IA.",
    },
    "zh": {
        "lang_line": "您使用<strong>{voice_type}</strong>生成了 <strong>{lang}</strong> 语言的有声书。",
        "voice_type_standard": "标准语音",
        "voice_type_premium": "PREMIUM 语音",
        "voice_line": "您选择了语音 <strong>{voice}</strong>，语速 <strong>{speed}</strong>。",
        "speed_normal": "正常",
        "style_line": "风格指令：「{style}」。",
        "opt_yes": "文本在音频生成前已经过 AI 优化。",
        "opt_no": "文本未经过 AI 优化。",
    },
}


def _friendly_voice_name(voice):
    """Nome amichevole della voce: 'it-IT-IsabellaNeural' -> 'Isabella',
    'en-US-AndrewMultilingualNeural' -> 'Andrew Multilingual',
    'gemini:flash31:Zephyr' -> 'Zephyr'."""
    v = (voice or "").strip()
    if not v:
        return ""
    if _is_speechify_voice(v):
        # 'speechify:simba-3.5:benedetta-agent' -> 'Benedetta' (nome del catalogo).
        return speechify_tts.display_name(v)
    if _is_voxcpm_voice(v) or _is_pocket_voice(v) or _is_fish_voice(v):
        # 'voxcpm:mine:<token>' (anche 'voxcpm:batch:mine:<token>'): voce
        # clonata dall'utente, il token non e' un nome da mostrare. Etichetta
        # monolingua in inglese (niente traduzioni sparse): le email
        # localizzate la traducono a valle se serve (Task 8).
        if _is_cloned_voice(v):
            return "Your voice"
        # 'voxcpm:v2:it-IT/Stefano', 'pocket:v1:it-IT/Chiara',
        # 'fish:s3pro:it-IT/Alessia' -> 'Stefano', 'Chiara', 'Alessia'. Il locale serve a distinguere le voci dentro il catalogo,
        # non a chi legge l'email di consegna.
        if "/" in v:
            return v.split("/")[-1].strip()
        # Schema ignoto -> ultimo segmento ':' come ripiego, meglio di niente.
        return v.split(":")[-1].strip()
    if _is_gemini_voice(v):
        return v.split(":")[-1].strip()
    base = v.split("-")[-1]
    if base.endswith("Neural"):
        base = base[: -len("Neural")]
    # CamelCase -> parole separate
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", base).strip()


def _premium_model_label(voice):
    """Nome del modello PREMIUM come nel selettore MODELLO ('' se ignoto)."""
    if _is_pocket_voice(voice):
        return pocket_tts.MODEL_LABEL
    if _is_fish_voice(voice):
        return fish_tts.model_label(voice)
    if _is_voxcpm_voice(voice):
        return voxcpm_tts.model_label(voice)
    vparts = voice.split(":")
    return _EMAIL_MODEL_LABELS.get(vparts[1], "") if len(vparts) >= 3 else ""


def _generation_details_lines(job, lang):
    """Righe HTML localizzate con i parametri di generazione (lingua+tipo voce,
    voce+velocita', modello e stile per PREMIUM, ottimizzazione AI).

    Fonte unica dei testi (_email_details_i18n): usata sia dall'email di
    completamento sia dal pannello "Audiolibro pronto" del wizard (via
    gen_details_html nel payload done di /api/progress). I campi utente sono
    HTML-escaped. Solleva su input malformato: la difensivita' (return '')
    resta nei chiamanti."""
    d = _i18n_pick(_email_details_i18n, lang, merge=False)
    voice = (job.get("voice") or "").strip()
    is_premium = _is_premium_voice(voice)
    lines = []

    # 1) Lingua + tipo voci (codice ISO: locale della voce edge, oppure
    #    lingua del job per le PREMIUM).
    if is_premium:
        lang_code = (job.get("gen_lang") or job.get("opt_lang") or "").strip()
        if not lang_code:
            lang_code = (getattr(job.get("info"), "language", "") or "").strip()
    else:
        parts = voice.split("-")
        lang_code = "-".join(parts[:2]) if len(parts) >= 3 else ""
    voice_type = d["voice_type_premium"] if is_premium else d["voice_type_standard"]
    model = _premium_model_label(voice) if is_premium else ""
    if model:
        # "Voci PREMIUM (ABM TTS batch)": le parentesi dell'etichetta si
        # sciolgono, niente parentesi dentro parentesi.
        voice_type += " (" + _htmlesc.escape(re.sub(r"\s*\(([^()]*)\)", r" \1", model).strip()) + ")"
    if lang_code:
        lines.append(d["lang_line"].format(
            lang=_htmlesc.escape(lang_code), voice_type=voice_type))

    # 2) Voce + velocità ("+0%" -> normale, altrimenti valore raw).
    vname = _friendly_voice_name(voice)
    rate = (job.get("rate") or "").strip()
    speed = d["speed_normal"] if rate in ("", "+0%", "0%", "+0") else rate
    if vname:
        lines.append(d["voice_line"].format(
            voice=_htmlesc.escape(vname), speed=_htmlesc.escape(speed)))

    if is_premium:
        # 3) Istruzioni di stile (input utente: escape obbligatorio).
        style = (job.get("gemini_style_instruction") or "").strip()
        if style:
            lines.append(d["style_line"].format(style=_htmlesc.escape(style)))

    # 5) Ottimizzazione AI del testo (sempre, entrambi gli stati).
    lines.append(d["opt_yes"] if job.get("ai_optimized") else d["opt_no"])
    return lines


def _email_generation_details(job, lang):
    """Blocco HTML con i parametri di generazione per l'email di completamento.

    Difensivo: campo mancante => frase omessa; su qualunque errore ritorna ''
    (mai un'email rotta). Vedi spec 2026-06-06-email-generation-details.
    """
    try:
        lines = _generation_details_lines(job, lang)
        if not lines:
            return ""
        return ('<p style="color:#555;line-height:1.6">'
                + "<br>".join(lines) + "</p>")
    except Exception as e:
        print(f"[email] generation-details block failed (non-fatal): {e}", flush=True)
        return ""


# Token di un job che NON servono l'audiolibro: la consegna della traduzione
# (/dl/<t>/translated) e quella del solo .abm ottimizzato. Lo stesso job_id
# puo' averne uno PRIMA della generazione audio (traduzione -> adopt -> TTS,
# oppure ottimizza -> genera), e il riuso idempotente di _create_download_token
# non deve restituirli: l'email "Il tuo audiolibro e' pronto" puntava alla
# pagina della traduzione (segnalazione utente DE, 14/11/2026).
_NON_AUDIO_TOKEN_TYPES = frozenset({"translated", "optimized_abm"})


def _is_audio_token_rec(rec):
    """True se il record e' un download token utente dell'output audio."""
    return (isinstance(rec, dict)
            and rec.get("download_type", "audio") not in _NON_AUDIO_TOKEN_TYPES)


def _create_download_token(job_id):
    """Crea (idempotente) un download token per un job completato e lo persiste,
    SENZA inviare email. Ritorna il token, o None se il job non e' valido.
    Usato sia da `_send_completion_email` (unico punto di costruzione del record)
    sia dai job batch mobile (push + my_jobs) che non hanno notify_email."""
    job = _jobs.get(job_id)
    if not job:
        return None
    # Riusa un token audio gia' esistente per lo stesso job (idempotenza).
    # Esclusi i token di traduzione/.abm e le copie amministrative.
    for tok, rec in _download_tokens.items():
        if (_is_audio_token_rec(rec) and rec.get("job_id") == job_id
                and not rec.get("admin_copy")):
            return tok
    info = job.get("info", None)
    book_title = (info.title if info else "") or job.get("original_filename", "") or "Audiobook"
    dl_type = job.get("notify_download_type", "audio")
    if dl_type in _NON_AUDIO_TOKEN_TYPES:
        # Residuo di una traduzione/ottimizzazione precedente sullo stesso job:
        # questo token serve l'audio, mai la pagina della traduzione.
        dl_type = "podcast" if job.get("output_format") == "zip_rss" else "audio"
    base_url = job.get("notify_base_url", "").rstrip("/")
    lang = job.get("notify_lang", "en")
    token = str(uuid.uuid4())
    _download_tokens[token] = {
        "job_id": job_id,
        "created_at": time.time(),
        "download_type": dl_type,
        "base_url": base_url,
        # Snapshot: everything needed to serve download after restart
        "book_title": book_title,
        "output_zip": job.get("output_zip", ""),
        "output_name": job.get("output_name", ""),
        "output_file": job.get("output_files", [""])[0] if job.get("output_files") else "",
        "output_m4b": job.get("output_m4b", ""),
        # Kit ZIP di ripiego (MP3 + capitoli) quando la conversione M4B e' fallita.
        "output_m4b_fallback_zip": job.get("output_m4b_fallback_zip", ""),
        "epub_path": job.get("epub_path", ""),
        "podcast_safe_name": job.get("podcast_safe_name", ""),
        "podcast_ready": job.get("podcast_ready", False),
        "podcast_mp3s": job.get("podcast_mp3s", []),
        "podcast_info_title": info.title if info else "",
        "podcast_info_author": info.author if info else "",
        "podcast_info_language": info.language if info else "",
        "original_filename": job.get("original_filename", ""),
        "lang": lang,
        "output_format": job.get("output_format", ""),
        "ai_optimized": job.get("ai_optimized", False),
        # Optional: optimized .abm snapshot (when auto_generate flow produced one)
        "optimized_abm_path": job.get("optimized_abm_path", ""),
        "optimized_abm_name": job.get("optimized_abm_name", ""),
        # Flag PREMIUM/Gemini: pilota retention 48h vs 18h nei /dl/* e nel cleanup.
        "is_gemini": _is_premium_voice(job.get("voice", "") or job.get("opt_voice", "")),
        "client_id": job.get("client_id", ""),
    }
    _save_tokens()
    _account_notify_token(job_id, token)
    return token


def _materialize_admin_copies(job_id):
    """Al COMPLETE di un job con copie amministrative agganciate mentre era in
    corso (job['admin_copy_cids'], vedi api_transfer_claim ramo admin_copy),
    materializza un download token admin-owned per ciascun cid registrato — così
    il job compare pronto al download nell'app dell'admin (indagine).

    NON altera job/ownership/flusso dell'utente originale: clona lo snapshot di un
    download token non-admin del job (creandone uno temporaneo e rimuovendolo se
    l'utente non ne aveva). Idempotente-safe: svuota admin_copy_cids a fine lavoro."""
    job = _jobs.get(job_id) if _jobs is not None else None
    if not job:
        return
    cids = list(job.get("admin_copy_cids") or [])
    if not cids:
        return
    base_rec = None
    created_temp = None
    for tok, rec in list(_download_tokens.items()):
        if (_is_audio_token_rec(rec) and rec.get("job_id") == job_id
                and not rec.get("admin_copy")):
            base_rec = rec
            break
    if base_rec is None:
        newtok = _create_download_token(job_id)
        _cand = _download_tokens.get(newtok) if newtok else None
        # Solo se è un token NON-admin appena creato per l'utente: lo useremo come
        # base e poi lo rimuoveremo per lasciare invariato il flusso utente.
        if isinstance(_cand, dict) and not _cand.get("admin_copy"):
            base_rec = _cand
            created_temp = newtok
    if base_rec is None:
        print(f"[{job_id}] admin-copy materialize: nessun output da clonare", flush=True)
        return
    made = 0
    for cid in cids:
        if not cid:
            continue
        clone = dict(base_rec)
        clone["client_id"] = cid
        clone["admin_copy"] = True
        clone["created_at"] = time.time()
        _download_tokens[str(uuid.uuid4())] = clone
        made += 1
    if created_temp:
        _download_tokens.pop(created_temp, None)
    if made:
        _save_tokens()
    try:
        job.pop("admin_copy_cids", None)
    except Exception:
        pass
    print(f"[{job_id}] admin-copy materialize: {made} copie admin consegnate", flush=True)


# ---------------------------------------------------------------------------
# Email di notifica — testi i18n centralizzati e template HTML comune.
# I testi sono VERBATIM quelli storici dei sender (fissati byte-per-byte da
# test/test_email_i18n_golden.py: qualunque modifica involontaria fallisce li').
# ---------------------------------------------------------------------------

def _email_html_body(t, dl_url, details_html=None, podcast_section=None):
    """Corpo HTML comune delle email di notifica (completamento/ottimizzazione/
    traduzione). Gli slot opzionali replicano ESATTAMENTE il layout storico:
    None = riga assente (email ottimizzazione/traduzione), stringa (anche
    vuota) = riga presente (email completamento)."""
    details_line = "" if details_html is None else f"      {details_html}\n"
    podcast_line = "" if podcast_section is None else f"      {podcast_section}\n"
    return f"""
    <div style="font-family:system-ui,-apple-system,sans-serif;max-width:600px;margin:0 auto;padding:20px">
      <h2 style="color:#2c3e50">{t['heading']}</h2>
      <p>{t['body']}</p>
{details_line}      <p style="margin:24px 0">
        <a href="{dl_url}" style="display:inline-block;padding:14px 28px;background:#3b82f6;color:white;
           text-decoration:none;border-radius:8px;font-weight:600;font-size:16px">
          {t['btn']}
        </a>
      </p>
      <p style="color:#e74c3c;font-weight:600">{t['warn']}</p>
{podcast_line}      <hr style="border:none;border-top:1px solid #eee;margin:24px 0">
      <p style="color:#999;font-size:12px">
        {t['footer']}
        {('Visita ' + BASE_URL) if BASE_URL else ''}
      </p>
    </div>
    """


def _partial_email_texts(book_title, failed_ratio):
    """i18n dell'avviso di consegna parziale: oltre la soglia PARTIAL una parte
    del testo e' rimasta muta (silenzio di ripiego). Sostituisce il "completata
    con successo" del corpo e aggiunge un riquadro di avviso."""
    title_html = _htmlesc.escape(str(book_title or ""))
    pct = max(1, round(float(failed_ratio or 0) * 100))
    return {
        "it": {
            "body": f"La generazione di <strong>{title_html}</strong> &egrave; terminata, ma non tutto l'audio &egrave; stato prodotto.",
            "notice": f"&#x26A0;&#xFE0F; Circa il {pct}% del testo non &egrave; stato convertito in voce per un problema temporaneo del servizio: in quei punti l'audio &egrave; muto. Ti consigliamo di generare di nuovo il libro.",
        },
        "en": {
            "body": f"The generation of <strong>{title_html}</strong> has finished, but not all of the audio could be produced.",
            "notice": f"&#x26A0;&#xFE0F; About {pct}% of the text could not be converted to speech because of a temporary service problem: in those passages the audio is silent. We recommend generating the book again.",
        },
        "fr": {
            "body": f"La g&eacute;n&eacute;ration de <strong>{title_html}</strong> est termin&eacute;e, mais tout l'audio n'a pas pu &ecirc;tre produit.",
            "notice": f"&#x26A0;&#xFE0F; Environ {pct} % du texte n'a pas pu &ecirc;tre converti en voix &agrave; cause d'un probl&egrave;me temporaire du service : &agrave; ces endroits, l'audio est muet. Nous vous conseillons de g&eacute;n&eacute;rer &agrave; nouveau le livre.",
        },
        "es": {
            "body": f"La generaci&oacute;n de <strong>{title_html}</strong> ha terminado, pero no se ha podido producir todo el audio.",
            "notice": f"&#x26A0;&#xFE0F; Alrededor del {pct}% del texto no se ha podido convertir en voz por un problema temporal del servicio: en esos pasajes el audio est&aacute; en silencio. Te recomendamos generar el libro de nuevo.",
        },
        "de": {
            "body": f"Die Erstellung von <strong>{title_html}</strong> ist abgeschlossen, aber nicht das gesamte Audio konnte erzeugt werden.",
            "notice": f"&#x26A0;&#xFE0F; Etwa {pct} % des Textes konnten wegen eines vor&uuml;bergehenden Dienstproblems nicht in Sprache umgewandelt werden: An diesen Stellen ist das Audio stumm. Wir empfehlen, das Buch erneut zu erstellen.",
        },
        "pt": {
            "body": f"A gera&ccedil;&atilde;o de <strong>{title_html}</strong> terminou, mas nem todo o &aacute;udio p&ocirc;de ser produzido.",
            "notice": f"&#x26A0;&#xFE0F; Cerca de {pct}% do texto n&atilde;o p&ocirc;de ser convertido em voz devido a um problema tempor&aacute;rio do servi&ccedil;o: nesses trechos o &aacute;udio est&aacute; em sil&ecirc;ncio. Recomendamos gerar o livro novamente.",
        },
        "zh": {
            "body": f"<strong>{title_html}</strong> 的生成已结束，但部分音频未能生成。",
            "notice": f"&#x26A0;&#xFE0F; 由于服务临时出现问题，约 {pct}% 的文本未能转换为语音：这些段落的音频为静音。建议您重新生成本书。",
        },
    }


def _completion_email_texts(book_title, retention_h):
    """i18n email di completamento generazione (audio/podcast)."""
    # Il titolo viene dai metadati del file caricato: nell'HTML va escapato,
    # nel subject (testo) resta com'e' (S5, 2026-10-12).
    title_html = _htmlesc.escape(str(book_title or ""))
    return {
        "it": {
            "subject": f"Audiobook Maker — \"{book_title}\" pronto per il download",
            "heading": "&#x1F3A7; Il tuo audiolibro &egrave; pronto!",
            "body": f"La generazione di <strong>{title_html}</strong> &egrave; stata completata con successo.",
            "btn": "&#x2B07;&#xFE0F; Scarica il tuo libro",
            "warn": f"&#x23F0; Attenzione: i file saranno disponibili per il download soltanto per {retention_h} ore a partire dalla ricezione di questa email. Dopo tale periodo verranno cancellati automaticamente.",
            "podcast_intro": "&#x1F399;&#xFE0F; <strong>Istruzioni per la pubblicazione del Podcast</strong>",
            "podcast_p1": f"Il file ZIP scaricato contiene tutti i file necessari per il tuo podcast. Per renderlo fruibile online, <strong>decomprimi il file ZIP</strong> e carica tutti i file contenuti sul tuo server web, in modo che siano raggiungibili all'indirizzo:",
            "podcast_p2": f"Il file XML del feed RSS del podcast sar&agrave;:",
            "podcast_p3": f"Per rendere il podcast disponibile su app come <strong>Pocket Casts</strong>, <strong>Apple Podcasts (iTunes)</strong> o altri aggregatori, fornisci l'indirizzo del file XML come URL del feed.",
            "footer": "Questa email &egrave; stata generata automaticamente da Audiobook Maker.",
        },
        "en": {
            "subject": f"Audiobook Maker — \"{book_title}\" ready for download",
            "heading": "&#x1F3A7; Your audiobook is ready!",
            "body": f"The generation of <strong>{title_html}</strong> has been completed successfully.",
            "btn": "&#x2B07;&#xFE0F; Download your book",
            "warn": f"&#x23F0; Please note: the files will be available for download for {retention_h} hours only from the time you receive this email. After that, they will be automatically deleted.",
            "podcast_intro": "&#x1F399;&#xFE0F; <strong>Podcast Publishing Instructions</strong>",
            "podcast_p1": f"The downloaded ZIP file contains all the files needed for your podcast. To make it available online, <strong>extract the ZIP file</strong> and upload all files to your web server so they are reachable at:",
            "podcast_p2": f"The podcast RSS feed XML file will be:",
            "podcast_p3": f"To make the podcast available on apps like <strong>Pocket Casts</strong>, <strong>Apple Podcasts (iTunes)</strong> or other aggregators, provide the XML file URL as the feed URL.",
            "footer": "This email was automatically generated by Audiobook Maker.",
        },
        "fr": {
            "subject": f"Audiobook Maker — \"{book_title}\" pr&ecirc;t au t&eacute;l&eacute;chargement",
            "heading": "&#x1F3A7; Votre livre audio est pr&ecirc;t !",
            "body": f"La g&eacute;n&eacute;ration de <strong>{title_html}</strong> a &eacute;t&eacute; compl&eacute;t&eacute;e avec succ&egrave;s.",
            "btn": "&#x2B07;&#xFE0F; T&eacute;l&eacute;charger votre livre",
            "warn": f"&#x23F0; Attention : les fichiers seront disponibles au t&eacute;l&eacute;chargement pendant {retention_h} heures seulement &agrave; compter de la r&eacute;ception de cet email. Pass&eacute; ce d&eacute;lai, ils seront automatiquement supprim&eacute;s.",
            "podcast_intro": "&#x1F399;&#xFE0F; <strong>Instructions de publication du podcast</strong>",
            "podcast_p1": f"Le fichier ZIP t&eacute;l&eacute;charg&eacute; contient tous les fichiers n&eacute;cessaires &agrave; votre podcast. Pour le rendre accessible en ligne, <strong>d&eacute;compressez le fichier ZIP</strong> et t&eacute;l&eacute;versez tous les fichiers sur votre serveur web, de sorte qu'ils soient accessibles &agrave; l'adresse :",
            "podcast_p2": f"Le fichier XML du flux RSS du podcast sera :",
            "podcast_p3": f"Pour rendre le podcast disponible sur des apps comme <strong>Pocket Casts</strong>, <strong>Apple Podcasts (iTunes)</strong> ou d'autres agr&eacute;gateurs, fournissez l'URL du fichier XML comme URL du flux.",
            "footer": "Cet email a &eacute;t&eacute; g&eacute;n&eacute;r&eacute; automatiquement par Audiobook Maker.",
        },
        "es": {
            "subject": f"Audiobook Maker — \"{book_title}\" listo para descargar",
            "heading": "&#x1F3A7; &iexcl;Tu audiolibro est&aacute; listo!",
            "body": f"La generaci&oacute;n de <strong>{title_html}</strong> se ha completado con &eacute;xito.",
            "btn": "&#x2B07;&#xFE0F; Descargar tu libro",
            "warn": f"&#x23F0; Atenci&oacute;n: los archivos estar&aacute;n disponibles para descargar solo durante {retention_h} horas desde la recepci&oacute;n de este email. Despu&eacute;s de ese periodo se eliminar&aacute;n autom&aacute;ticamente.",
            "podcast_intro": "&#x1F399;&#xFE0F; <strong>Instrucciones para publicar el podcast</strong>",
            "podcast_p1": f"El archivo ZIP descargado contiene todos los archivos necesarios para tu podcast. Para hacerlo accesible en l&iacute;nea, <strong>descomprime el archivo ZIP</strong> y sube todos los archivos a tu servidor web para que sean accesibles en:",
            "podcast_p2": f"El archivo XML del feed RSS del podcast ser&aacute;:",
            "podcast_p3": f"Para que el podcast est&eacute; disponible en apps como <strong>Pocket Casts</strong>, <strong>Apple Podcasts (iTunes)</strong> u otros agregadores, proporciona la URL del archivo XML como URL del feed.",
            "footer": "Este email fue generado autom&aacute;ticamente por Audiobook Maker.",
        },
        "de": {
            "subject": f"Audiobook Maker — \"{book_title}\" bereit zum Download",
            "heading": "&#x1F3A7; Dein H&ouml;rbuch ist fertig!",
            "body": f"Die Generierung von <strong>{title_html}</strong> wurde erfolgreich abgeschlossen.",
            "btn": "&#x2B07;&#xFE0F; Dein Buch herunterladen",
            "warn": f"&#x23F0; Hinweis: Die Dateien stehen nur {retention_h} Stunden ab Erhalt dieser E-Mail zum Download bereit. Danach werden sie automatisch gel&ouml;scht.",
            "podcast_intro": "&#x1F399;&#xFE0F; <strong>Anleitung zur Podcast-Ver&ouml;ffentlichung</strong>",
            "podcast_p1": f"Die heruntergeladene ZIP-Datei enth&auml;lt alle Dateien f&uuml;r deinen Podcast. Um ihn online verf&uuml;gbar zu machen, <strong>entpacke die ZIP-Datei</strong> und lade alle Dateien auf deinen Webserver hoch, sodass sie unter folgender Adresse erreichbar sind:",
            "podcast_p2": f"Die XML-Datei des Podcast-RSS-Feeds lautet:",
            "podcast_p3": f"Um den Podcast in Apps wie <strong>Pocket Casts</strong>, <strong>Apple Podcasts (iTunes)</strong> oder anderen Aggregatoren verf&uuml;gbar zu machen, gib die URL der XML-Datei als Feed-URL an.",
            "footer": "Diese E-Mail wurde automatisch von Audiobook Maker generiert.",
        },
        "pt": {
            "subject": f"Audiobook Maker — \"{book_title}\" pronto para o download",
            "heading": "&#x1F3A7; Seu audiolivro est&aacute; pronto!",
            "body": f"A gera&ccedil;&atilde;o de <strong>{title_html}</strong> foi conclu&iacute;da com sucesso.",
            "btn": "&#x2B07;&#xFE0F; Baixar seu livro",
            "warn": f"&#x23F0; Aten&ccedil;&atilde;o: os arquivos estar&atilde;o dispon&iacute;veis para download por apenas {retention_h} horas a partir do recebimento deste e-mail. Ap&oacute;s esse per&iacute;odo, eles ser&atilde;o exclu&iacute;dos automaticamente.",
            "podcast_intro": "&#x1F399;&#xFE0F; <strong>Instru&ccedil;&otilde;es de publica&ccedil;&atilde;o do Podcast</strong>",
            "podcast_p1": f"O arquivo ZIP baixato cont&eacute;m todos os arquivos necess&aacute;rios para o seu podcast. Para torn&aacute;-lo acess&iacute;vel online, <strong>descompacte o arquivo ZIP</strong> e envie todos os arquivos para o seu servidor web, para que sejam acess&iacute;veis em:",
            "podcast_p2": f"O arquivo XML do feed RSS do podcast ser&aacute;:",
            "podcast_p3": f"Para tornar o podcast dispon&iacute;vel em aplicativos como <strong>Pocket Casts</strong>, <strong>Apple Podcasts (iTunes)</strong> ou outros agregadores, forne&ccedil;a o URL do arquivo XML como o URL do feed.",
            "footer": "Este e-mail foi gerado automaticamente pelo Audiobook Maker.",
        },
        "zh": {
            "subject": f"Audiobook Maker — \"{book_title}\" 已准备好下载",
            "heading": "&#x1F3A7; 您的有声读物已准备好！",
            "body": f"<strong>{title_html}</strong> 已成功生成。",
            "btn": "&#x2B07;&#xFE0F; 下载您的书籍",
            "warn": f"&#x23F0; 请注意：文件仅在收到此邮件后{retention_h}小时内可供下载。之后将自动删除。",
            "podcast_intro": "&#x1F399;&#xFE0F; <strong>播客发布说明</strong>",
            "podcast_p1": f"下载的ZIP文件包含播客所需的所有文件。要在线发布，请<strong>解压ZIP文件</strong>，并将所有文件上传到您的网络服务器，使其可通过以下地址访问：",
            "podcast_p2": f"播客RSS订阅源的XML文件地址为：",
            "podcast_p3": f"要在<strong>Pocket Casts</strong>、<strong>Apple Podcasts (iTunes)</strong>等应用上发布播客，请将XML文件的URL作为订阅源地址提供。",
            "footer": "此邮件由 Audiobook Maker 自动生成。",
        },
    }


def _opt_email_texts(book_title, retention_h):
    """i18n email di ottimizzazione testo completata (.abm)."""
    # Il titolo viene dai metadati del file caricato: nell'HTML va escapato,
    # nel subject (testo) resta com'e' (S5, 2026-10-12).
    title_html = _htmlesc.escape(str(book_title or ""))
    return {
        "it": {
            "subject": f"Audiobook Maker — \"{book_title}\" ottimizzazione testo completata",
            "heading": "&#x2728; Ottimizzazione testo completata!",
            "body": f"L'ottimizzazione AI del testo di <strong>{title_html}</strong> per la sintesi vocale &egrave; stata completata con successo.",
            "btn": "&#x2B07;&#xFE0F; Scarica il tuo libro",
            "warn": f"&#x23F0; Attenzione: il file sar&agrave; disponibile per il download soltanto per {retention_h} ore.",
            "footer": "Questa email &egrave; stata generata automaticamente da Audiobook Maker.",
        },
        "en": {
            "subject": f"Audiobook Maker — \"{book_title}\" text optimization completed",
            "heading": "&#x2728; Text optimization completed!",
            "body": f"The AI text optimization of <strong>{title_html}</strong> for speech synthesis has been completed successfully.",
            "btn": "&#x2B07;&#xFE0F; Download your book",
            "warn": f"&#x23F0; Please note: the file will be available for download for {retention_h} hours only.",
            "footer": "This email was automatically generated by Audiobook Maker.",
        },
        "fr": {
            "subject": f"Audiobook Maker — \"{book_title}\" optimisation du texte termin&eacute;e",
            "heading": "&#x2728; Optimisation du texte termin&eacute;e !",
            "body": f"L'optimisation AI du texte de <strong>{title_html}</strong> pour la synth&egrave;se vocale a &eacute;t&eacute; compl&eacute;t&eacute;e avec succ&egrave;s.",
            "btn": "&#x2B07;&#xFE0F; T&eacute;l&eacute;charger votre livre",
            "warn": f"&#x23F0; Attention : le fichier sera disponible au t&eacute;l&eacute;chargement pendant {retention_h} heures seulement.",
            "footer": "Cet email a &eacute;t&eacute; g&eacute;n&eacute;r&eacute; automatiquement par Audiobook Maker.",
        },
        "es": {
            "subject": f"Audiobook Maker — \"{book_title}\" optimizaci&oacute;n de texto completada",
            "heading": "&#x2728; &iexcl;Optimizaci&oacute;n de texto completada!",
            "body": f"La optimizaci&oacute;n AI del texto de <strong>{title_html}</strong> para la s&iacute;ntesis de voz se ha completado con &eacute;xito.",
            "btn": "&#x2B07;&#xFE0F; Descargar tu libro",
            "warn": f"&#x23F0; Atenci&oacute;n: el archivo estar&aacute; disponible para descargar solo durante {retention_h} horas.",
            "footer": "Este email fue generado autom&aacute;ticamente por Audiobook Maker.",
        },
        "de": {
            "subject": f"Audiobook Maker — \"{book_title}\" Textoptimierung abgeschlossen",
            "heading": "&#x2728; Textoptimierung abgeschlossen!",
            "body": f"Die KI-Textoptimierung von <strong>{title_html}</strong> f&uuml;r die Sprachsynthese wurde erfolgreich abgeschlossen.",
            "btn": "&#x2B07;&#xFE0F; Dein Buch herunterladen",
            "warn": f"&#x23F0; Hinweis: Die Datei steht nur {retention_h} Stunden zum Download bereit.",
            "footer": "Diese E-Mail wurde automatisch von Audiobook Maker generiert.",
        },
        "pt": {
            "subject": f"Audiobook Maker — \"{book_title}\" otimiza&ccedil;&atilde;o de texto conclu&iacute;da",
            "heading": "&#x2728; Otimiza&ccedil;&atilde;o de texto conclu&iacute;da!",
            "body": f"A otimiza&ccedil;&atilde;o AI do texto de <strong>{title_html}</strong> para s&iacute;ntese de voz foi conclu&iacute;da com sucesso.",
            "btn": "&#x2B07;&#xFE0F; Baixar seu livro",
            "warn": f"&#x23F0; Aten&ccedil;&atilde;o: o arquivo estar&aacute; dispon&iacute;vel para download por apenas {retention_h} horas.",
            "footer": "Este e-mail foi gerado automaticamente pelo Audiobook Maker.",
        },
        "zh": {
            "subject": f"Audiobook Maker — \"{book_title}\" 文本优化已完成",
            "heading": "&#x2728; 文本优化已完成！",
            "body": f"<strong>{title_html}</strong> 的AI文本优化已成功完成。",
            "btn": "&#x2B07;&#xFE0F; 下载您的书籍",
            "warn": f"&#x23F0; 请注意：文件仅在{retention_h}小时内可供下载。",
            "footer": "此邮件由 Audiobook Maker 自动生成。",
        },
    }


def _send_completion_email(job_id):
    """Send download link email when a job completes with email registered."""
    job = _jobs.get(job_id)
    if not job:
        print(f"[{job_id}] _send_completion_email: job missing from _jobs (cleanup race)", flush=True)
        try:
            _log_activity(job_id, "", "EMAIL_SKIPPED_NOJOB", "", "", "", "")
        except Exception:
            pass
        return
    if not job.get("notify_email"):
        # Fallback: cerca email precedentemente registrata per lo stesso client
        _cid = job.get("client_id", "")
        if _cid:
            _fallback = _lookup_client_email(_cid)
            if _fallback:
                job["notify_email"] = _fallback
                print(f"[{job_id}] _send_completion_email: using fallback email "
                      f"from client_id {_cid}", flush=True)
        if not job.get("notify_email"):
            print(f"[{job_id}] _send_completion_email: notify_email empty "
                  f"(email_registered={job.get('email_registered')})", flush=True)
            try:
                _log_activity(job_id, job.get("original_filename", ""), "EMAIL_SKIPPED_NOADDR",
                              job.get("client_id", ""), job.get("client_ip", ""),
                              job.get("voice", ""), job.get("browser_lang", ""))
            except Exception:
                pass
            return
    print(f"[{job_id}] _send_completion_email: preparing send to {job['notify_email']}", flush=True)
    _ret_sec_job = _retention_for_job(job)
    retention_h = _ret_sec_job // 3600
    email = job["notify_email"]
    info = job.get("info", None)
    book_title = info.title if info else "Audiobook"
    dl_type = job.get("notify_download_type", "audio")
    base_url = job.get("notify_base_url", "").rstrip("/")
    lang = job.get("notify_lang", "en")

    # Generate unique download token with job snapshot for restart survival.
    # Punto unico di costruzione del record: _create_download_token (idempotente).
    token = _create_download_token(job_id)
    job["email_token"] = token
    _sent_at = time.time()
    job["email_sent_at"] = _sent_at
    # Marker su disco: protegge la job dir per tutta la finestra di retention
    # anche dal cleanup di altri worker Gunicorn che non vedono questo token.
    if _write_email_marker is not None:
        try:
            _write_email_marker(_upload_dir / job_id, _sent_at,
                                is_gemini=_is_premium_voice(job.get("voice", "") or job.get("opt_voice", "")))
        except Exception as e:
            print(f"[{job_id}] email-marker write failed: {e}", flush=True)

    dl_url = f"{BASE_URL}/dl/{token}" if BASE_URL else f"/dl/{token}"

    # RSS XML filename for podcast
    safe_name = job.get("podcast_safe_name", _safe_filename(book_title) or "audiolibro")
    rss_filename = f"{safe_name}_podcast.xml"
    rss_url = f"{base_url}/{rss_filename}" if base_url else rss_filename
    # URL forniti dall'utente: escapati sia nell'href sia nel testo (S5).
    base_url_html = _htmlesc.escape(base_url)
    rss_url_html = _htmlesc.escape(rss_url)

    _email_i18n = _completion_email_texts(book_title, retention_h)

    t = dict(_i18n_pick(_email_i18n, lang, merge=False))

    # Podcast section (only for podcast downloads)
    podcast_section = ""
    if dl_type == "podcast" and base_url:
        podcast_section = f"""
      <div style="margin:20px 0;padding:16px 20px;background:#f0f7ff;border-left:4px solid #3b82f6;border-radius:4px">
        <p style="margin:0 0 10px">{t['podcast_intro']}</p>
        <p style="margin:0 0 8px">{t['podcast_p1']}</p>
        <p style="margin:0 0 12px;padding:8px 12px;background:#e2e8f0;border-radius:4px;font-family:monospace;word-break:break-all">
          &#x1F4C1; <a href="{base_url_html}" style="color:#3b82f6">{base_url_html}/</a>
        </p>
        <p style="margin:0 0 8px">{t['podcast_p2']}</p>
        <p style="margin:0 0 12px;padding:8px 12px;background:#e2e8f0;border-radius:4px;font-family:monospace;word-break:break-all">
          &#x1F4E1; <a href="{rss_url_html}" style="color:#3b82f6">{rss_url_html}</a>
        </p>
        <p style="margin:0">{t['podcast_p3']}</p>
      </div>"""

    subject = t["subject"]
    details_html = _email_generation_details(job, lang)
    if job.get("status") == "partial":
        # Oltre la soglia PARTIAL il file ha tratti muti: niente "completata
        # con successo", e l'avviso sta sopra il bottone di download.
        _pt = _i18n_pick(_partial_email_texts(book_title, job.get("failed_chunks_ratio")),
                         lang, merge=False)
        t["body"] = _pt["body"]
        details_html = (f'<p style="margin:16px 0;padding:12px 16px;background:#fff7ed;'
                        f'border-left:4px solid #d97706;border-radius:4px">{_pt["notice"]}</p>'
                        + details_html)
    html_body = _email_html_body(t, dl_url, details_html=details_html,
                                 podcast_section=podcast_section)
    success = email_service._send_email(email, subject, html_body)
    if success:
        _log_activity(job_id, job.get("original_filename", ""), "EMAIL_SENT",
                      job.get("client_id", ""), job.get("client_ip", ""),
                      job.get("voice", ""), job.get("browser_lang", ""))
        # Job batch portato a termine e mail recapitata: chiudi il descrittore di
        # recupero così non verrà più trattato come orfano a un riavvio successivo.
        try:
            pending_jobs.finalize(job_id)
        except Exception as _e:
            print(f"[{job_id}] pending_jobs.finalize failed (non-fatal): {_e}", flush=True)
    else:
        _log_activity(job_id, job.get("original_filename", ""), "EMAIL_FAILED",
                      job.get("client_id", ""), job.get("client_ip", ""),
                      job.get("voice", ""), job.get("browser_lang", ""))


def _send_optimization_email(job_id):
    """Send email with optimized .abm download link when LLM optimization completes."""
    job = _jobs.get(job_id)
    if not job or not job.get("notify_email"):
        return
    _ret_sec_job = _retention_for_job(job)
    retention_h = _ret_sec_job // 3600
    email = job["notify_email"]
    info = job.get("info")
    book_title = info.title if info else "Audiobook"
    lang = job.get("notify_lang", "en")

    token = str(uuid.uuid4())
    abm_path = job.get("optimized_abm_path", "")
    abm_name = job.get("optimized_abm_name", "optimized.abm")

    _download_tokens[token] = {
        "job_id": job_id,
        "created_at": time.time(),
        "download_type": "optimized_abm",
        "book_title": book_title,
        "optimized_abm_path": abm_path,
        "optimized_abm_name": abm_name,
        "original_filename": job.get("original_filename", ""),
        "lang": lang,
        "output_format": "",
        "ai_optimized": True,
        # Token .abm di sola ottimizzazione: la retention sarà comunque pilotata
        # dal flag voce se l'utente dopo procede a generazione PREMIUM.
        "is_gemini": _is_premium_voice(job.get("voice", "") or job.get("opt_voice", "")),
        "client_id": job.get("client_id", ""),
    }
    _save_tokens()
    _account_notify_token(job_id, token)
    job["email_token"] = token
    _sent_at = time.time()
    job["email_sent_at"] = _sent_at
    if _write_email_marker is not None:
        try:
            _write_email_marker(_upload_dir / job_id, _sent_at,
                                is_gemini=_is_premium_voice(job.get("voice", "") or job.get("opt_voice", "")))
        except Exception as e:
            print(f"[{job_id}] email-marker write failed: {e}", flush=True)

    dl_url = f"{BASE_URL}/dl/{token}" if BASE_URL else f"/dl/{token}"

    _opt_email_i18n = _opt_email_texts(book_title, retention_h)

    t = _i18n_pick(_opt_email_i18n, lang, merge=False)
    subject = t["subject"]
    html_body = _email_html_body(t, dl_url)
    # Copie amministrative agganciate durante l'ottimizzazione (QR admin da
    # log-activities): ora che esiste un token .abm clonabile, materializza le
    # copie admin-owned. Nei job optimize-only batch questo e' il COMPLETE
    # (run_generation non viene mai eseguito).
    try:
        _materialize_admin_copies(job_id)
    except Exception as _amc_err:
        print(f"[{job_id}] admin-copy materialization failed (non-fatal): {_amc_err}", flush=True)

    success = email_service._send_email(email, subject, html_body)
    if success:
        _log_activity(job_id, job.get("original_filename", ""), "OPT_EMAIL_SENT",
                      job.get("client_id", ""), job.get("client_ip", ""),
                      "", job.get("browser_lang", ""))
        # Optimize-only batch completato: anche questo path chiude il job. Senza
        # finalize verrebbe recuperato come orfano al boot pur essendo completo.
        try:
            pending_jobs.finalize(job_id)
        except Exception as _e:
            print(f"[{job_id}] pending_jobs.finalize (optimize-only) failed (non-fatal): {_e}", flush=True)
    else:
        _log_activity(job_id, job.get("original_filename", ""), "OPT_EMAIL_FAILED",
                      job.get("client_id", ""), job.get("client_ip", ""),
                      "", job.get("browser_lang", ""))


def _opt_failed_email_texts(book_title, amount_eur):
    """i18n email di ottimizzazione testo NON riuscita. Tre varianti della
    riga di rimborso: `refund_voucher` (ri-accredito sul buono usato),
    `refund_paypal` (buono di rimborso in email separata), `refund_none`
    (ottimizzazione gratuita). Mai il codice del buono qui: per PayPal lo
    porta l'email del buono, per il voucher resta quello gia' in mano."""
    amt = f"{amount_eur:.2f}"
    # Il titolo viene dai metadati del file caricato: nell'HTML va escapato,
    # nel subject (testo) resta com'e' (S5, 2026-10-12).
    title_html = _htmlesc.escape(str(book_title or ""))
    return {
        "it": {
            "subject": f"Audiobook Maker — \"{book_title}\" ottimizzazione testo non riuscita",
            "heading": "&#x26A0;&#xFE0F; Ottimizzazione testo non riuscita",
            "body": f"L'ottimizzazione AI del testo di <strong>{title_html}</strong> non &egrave; andata a buon fine: il servizio di elaborazione non era disponibile. Di solito &egrave; un problema temporaneo: riprova tra un po'.",
            "btn": "&#x1F504; Riprova",
            "refund_voucher": f"Nessun addebito: {amt} EUR sono stati ri-accreditati sul buono che hai usato e sono subito disponibili.",
            "refund_paypal": f"Nessun addebito: riceverai in un'email separata un buono di rimborso da {amt} EUR (o pi&ugrave;).",
            "refund_none": "L'ottimizzazione era gratuita: non &egrave; stato addebitato nulla.",
            "footer": "Questa email &egrave; stata generata automaticamente da Audiobook Maker.",
        },
        "en": {
            "subject": f"Audiobook Maker — \"{book_title}\" text optimization failed",
            "heading": "&#x26A0;&#xFE0F; Text optimization failed",
            "body": f"The AI text optimization of <strong>{title_html}</strong> could not be completed: the processing service was unavailable. This is usually temporary: please try again in a while.",
            "btn": "&#x1F504; Try again",
            "refund_voucher": f"You have not been charged: {amt} EUR has been credited back to the voucher you used and is available right away.",
            "refund_paypal": f"You have not been charged: you will receive a refund voucher of {amt} EUR (or more) in a separate email.",
            "refund_none": "The optimization was free: nothing has been charged.",
            "footer": "This email was automatically generated by Audiobook Maker.",
        },
        "fr": {
            "subject": f"Audiobook Maker — \"{book_title}\" échec de l'optimisation du texte",
            "heading": "&#x26A0;&#xFE0F; &Eacute;chec de l'optimisation du texte",
            "body": f"L'optimisation AI du texte de <strong>{title_html}</strong> n'a pas pu aboutir : le service de traitement n'&eacute;tait pas disponible. C'est g&eacute;n&eacute;ralement temporaire : r&eacute;essayez un peu plus tard.",
            "btn": "&#x1F504; R&eacute;essayer",
            "refund_voucher": f"Aucun d&eacute;bit : {amt} EUR ont &eacute;t&eacute; recr&eacute;dit&eacute;s sur le bon utilis&eacute; et sont disponibles imm&eacute;diatement.",
            "refund_paypal": f"Aucun d&eacute;bit : vous recevrez dans un email s&eacute;par&eacute; un bon de remboursement de {amt} EUR (ou plus).",
            "refund_none": "L'optimisation &eacute;tait gratuite : rien n'a &eacute;t&eacute; d&eacute;bit&eacute;.",
            "footer": "Cet email a &eacute;t&eacute; g&eacute;n&eacute;r&eacute; automatiquement par Audiobook Maker.",
        },
        "es": {
            "subject": f"Audiobook Maker — \"{book_title}\" la optimización de texto ha fallado",
            "heading": "&#x26A0;&#xFE0F; La optimizaci&oacute;n de texto ha fallado",
            "body": f"La optimizaci&oacute;n AI del texto de <strong>{title_html}</strong> no se ha podido completar: el servicio de procesamiento no estaba disponible. Suele ser algo temporal: vuelve a intentarlo dentro de un rato.",
            "btn": "&#x1F504; Reintentar",
            "refund_voucher": f"No se ha cobrado nada: {amt} EUR se han devuelto al cup&oacute;n que usaste y est&aacute;n disponibles de inmediato.",
            "refund_paypal": f"No se ha cobrado nada: recibir&aacute;s en un email aparte un cup&oacute;n de reembolso de {amt} EUR (o m&aacute;s).",
            "refund_none": "La optimizaci&oacute;n era gratuita: no se ha cobrado nada.",
            "footer": "Este email fue generado autom&aacute;ticamente por Audiobook Maker.",
        },
        "de": {
            "subject": f"Audiobook Maker — \"{book_title}\" Textoptimierung fehlgeschlagen",
            "heading": "&#x26A0;&#xFE0F; Textoptimierung fehlgeschlagen",
            "body": f"Die KI-Textoptimierung von <strong>{title_html}</strong> konnte nicht abgeschlossen werden: Der Verarbeitungsdienst war nicht erreichbar. Das ist meist vor&uuml;bergehend: Bitte versuche es sp&auml;ter erneut.",
            "btn": "&#x1F504; Erneut versuchen",
            "refund_voucher": f"Es wurde nichts berechnet: {amt} EUR wurden deinem verwendeten Gutschein wieder gutgeschrieben und sind sofort verf&uuml;gbar.",
            "refund_paypal": f"Es wurde nichts berechnet: Du erh&auml;ltst in einer separaten E-Mail einen Erstattungsgutschein &uuml;ber {amt} EUR (oder mehr).",
            "refund_none": "Die Optimierung war kostenlos: Es wurde nichts berechnet.",
            "footer": "Diese E-Mail wurde automatisch von Audiobook Maker generiert.",
        },
        "pt": {
            "subject": f"Audiobook Maker — \"{book_title}\" falha na otimização de texto",
            "heading": "&#x26A0;&#xFE0F; Falha na otimiza&ccedil;&atilde;o de texto",
            "body": f"A otimiza&ccedil;&atilde;o AI do texto de <strong>{title_html}</strong> n&atilde;o p&ocirc;de ser conclu&iacute;da: o servi&ccedil;o de processamento n&atilde;o estava dispon&iacute;vel. Normalmente &eacute; tempor&aacute;rio: tente novamente daqui a pouco.",
            "btn": "&#x1F504; Tentar novamente",
            "refund_voucher": f"Nada foi cobrado: {amt} EUR foram devolvidos ao voucher que voc&ecirc; usou e j&aacute; est&atilde;o dispon&iacute;veis.",
            "refund_paypal": f"Nada foi cobrado: voc&ecirc; receber&aacute; em um e-mail separado um voucher de reembolso de {amt} EUR (ou mais).",
            "refund_none": "A otimiza&ccedil;&atilde;o era gratuita: nada foi cobrado.",
            "footer": "Este e-mail foi gerado automaticamente pelo Audiobook Maker.",
        },
        "zh": {
            "subject": f"Audiobook Maker — \"{book_title}\" 文本优化失败",
            "heading": "&#x26A0;&#xFE0F; 文本优化失败",
            "body": f"<strong>{title_html}</strong> 的AI文本优化未能完成：处理服务暂时不可用。这通常是暂时性的问题，请稍后再试。",
            "btn": "&#x1F504; 重试",
            "refund_voucher": f"未产生任何费用：{amt} EUR 已退回您使用的优惠券，可立即使用。",
            "refund_paypal": f"未产生任何费用：您将在另一封邮件中收到价值 {amt} EUR（或更多）的退款优惠券。",
            "refund_none": "本次优化为免费：未产生任何费用。",
            "footer": "此邮件由 Audiobook Maker 自动生成。",
        },
    }


def _send_optimization_failed_email(job_id, job):
    """Avvisa l'email registrata che l'ottimizzazione e' fallita, dopo il
    rimborso. Senza questo avviso chi aveva chiesto la notifica aspettava
    un'email che non sarebbe mai arrivata (ticket del 15/09/2026). Chiamarla
    solo sui fallimenti, mai sugli annullamenti: chi annulla lo sa gia'."""
    email = job.get("notify_email")
    if not email or job.get("opt_fail_email_sent"):
        return False
    info = job.get("info")
    book_title = getattr(info, "title", "") or "Audiobook"
    lang = job.get("notify_lang", "en")
    paid = float(job.get("payment_amount_eur", 0) or 0)
    payment_type = job.get("payment_type", "")

    texts = _opt_failed_email_texts(book_title, paid)
    t = dict(_i18n_pick(texts, lang, merge=False))
    if paid > 0 and job.get("refund_done") and payment_type == "voucher":
        t["warn"] = t["refund_voucher"]
    elif paid > 0 and job.get("refund_done") and payment_type == "paypal":
        t["warn"] = t["refund_paypal"]
    elif paid <= 0:
        t["warn"] = t["refund_none"]
    else:
        # Pagato ma rimborso non riuscito: nessuna promessa in email, il caso
        # e' nei log per l'intervento manuale.
        t["warn"] = ""
    retry_url = f"{BASE_URL}/" if BASE_URL else "/"
    html_body = _email_html_body(t, retry_url)

    try:
        success = email_service._send_email(email, t["subject"], html_body)
    except Exception as e:
        print(f"[{job_id}] optimization-failed email error: {e}", flush=True)
        success = False
    if success:
        job["opt_fail_email_sent"] = True
    _log_activity(job_id, job.get("original_filename", ""),
                  "OPT_FAIL_EMAIL_SENT" if success else "OPT_FAIL_EMAIL_FAILED",
                  job.get("client_id", ""), job.get("client_ip", ""),
                  "", job.get("browser_lang", ""))
    return success


def _premium_failed_email_texts(book_title, amount_eur, voucher_code, expiry):
    """i18n email di generazione premium NON riuscita (VoxCPM/Speechify).
    Tre varianti della riga di rimborso: `refund_paypal` (buono nuovo, con
    codice e scadenza: e' l'unica email che lo porta), `refund_voucher`
    (ri-accredito sul buono usato), `refund_none` (rimborso non riuscito,
    nessuna promessa). Mai il nome del motore."""
    amt = f"{amount_eur:.2f}"
    code = voucher_code or ""
    # Il titolo viene dai metadati del file caricato: nell'HTML va escapato,
    # nel subject (testo) resta com'e' (S5, 2026-10-12).
    title_html = _htmlesc.escape(str(book_title or ""))
    return {
        "it": {
            "subject": f"Audiobook Maker — \"{book_title}\" generazione non riuscita",
            "heading": "&#x26A0;&#xFE0F; Generazione dell'audiolibro non riuscita",
            "body": f"La generazione di <strong>{title_html}</strong> si &egrave; interrotta per un guasto del servizio voci e non &egrave; stato possibile completarla. Ci scusiamo per l'inconveniente: il file parziale non &egrave; stato consegnato.",
            "btn": "&#x1F504; Riprova",
            "refund_paypal": f"Ti abbiamo rimborsato l'intero importo pagato, ottimizzazione del testo compresa, con un buono di {amt} EUR: codice <strong>{code}</strong>, valido fino al {expiry}. Inseriscilo al prossimo pagamento.",
            "refund_voucher": f"Ti abbiamo riaccreditato l'intero importo pagato, ottimizzazione del testo compresa ({amt} EUR), sul buono che hai usato: &egrave; gi&agrave; disponibile.",
            "refund_none": "Il rimborso automatico non &egrave; riuscito: rispondi a questa email e lo emetteremo a mano.",
            "footer": "Questa email &egrave; stata generata automaticamente da Audiobook Maker.",
        },
        "en": {
            "subject": f"Audiobook Maker — \"{book_title}\" generation failed",
            "heading": "&#x26A0;&#xFE0F; Audiobook generation failed",
            "body": f"The generation of <strong>{title_html}</strong> stopped because of a voice service failure and could not be completed. We apologise for the inconvenience: the partial file was not delivered.",
            "btn": "&#x1F504; Try again",
            "refund_paypal": f"We refunded the full amount you paid, text optimization included, with a {amt} EUR voucher: code <strong>{code}</strong>, valid until {expiry}. Enter it at your next payment.",
            "refund_voucher": f"We credited the full amount you paid, text optimization included ({amt} EUR), back to the voucher you used: it is already available.",
            "refund_none": "The automatic refund did not go through: reply to this email and we will issue it manually.",
            "footer": "This email was generated automatically by Audiobook Maker.",
        },
        "fr": {
            "subject": f"Audiobook Maker — \"{book_title}\" g&eacute;n&eacute;ration &eacute;chou&eacute;e",
            "heading": "&#x26A0;&#xFE0F; La g&eacute;n&eacute;ration du livre audio a &eacute;chou&eacute;",
            "body": f"La g&eacute;n&eacute;ration de <strong>{title_html}</strong> s'est interrompue &agrave; cause d'une panne du service vocal et n'a pas pu &ecirc;tre termin&eacute;e. Nous nous excusons pour la g&ecirc;ne : le fichier partiel n'a pas &eacute;t&eacute; livr&eacute;.",
            "btn": "&#x1F504; R&eacute;essayer",
            "refund_paypal": f"Nous vous avons rembours&eacute; la totalit&eacute; du montant pay&eacute;, optimisation du texte comprise, avec un bon de {amt} EUR : code <strong>{code}</strong>, valable jusqu'au {expiry}. Saisissez-le lors de votre prochain paiement.",
            "refund_voucher": f"Nous avons recr&eacute;dit&eacute; la totalit&eacute; du montant pay&eacute;, optimisation du texte comprise ({amt} EUR), sur le bon que vous avez utilis&eacute; : il est d&eacute;j&agrave; disponible.",
            "refund_none": "Le remboursement automatique n'a pas abouti : r&eacute;pondez &agrave; cet e-mail et nous l'&eacute;mettrons manuellement.",
            "footer": "Cet e-mail a &eacute;t&eacute; g&eacute;n&eacute;r&eacute; automatiquement par Audiobook Maker.",
        },
        "es": {
            "subject": f"Audiobook Maker — \"{book_title}\" generaci&oacute;n fallida",
            "heading": "&#x26A0;&#xFE0F; La generaci&oacute;n del audiolibro ha fallado",
            "body": f"La generaci&oacute;n de <strong>{title_html}</strong> se interrumpi&oacute; por un fallo del servicio de voces y no se pudo completar. Disculpa las molestias: el archivo parcial no se ha entregado.",
            "btn": "&#x1F504; Reintentar",
            "refund_paypal": f"Te hemos reembolsado el importe total pagado, optimizaci&oacute;n del texto incluida, con un bono de {amt} EUR: c&oacute;digo <strong>{code}</strong>, v&aacute;lido hasta el {expiry}. Introd&uacute;celo en tu pr&oacute;ximo pago.",
            "refund_voucher": f"Hemos devuelto el importe total pagado, optimizaci&oacute;n del texto incluida ({amt} EUR), al bono que usaste: ya est&aacute; disponible.",
            "refund_none": "El reembolso autom&aacute;tico no se ha completado: responde a este correo y lo emitiremos manualmente.",
            "footer": "Este correo ha sido generado autom&aacute;ticamente por Audiobook Maker.",
        },
        "de": {
            "subject": f"Audiobook Maker — \"{book_title}\" Erstellung fehlgeschlagen",
            "heading": "&#x26A0;&#xFE0F; Erstellung des H&ouml;rbuchs fehlgeschlagen",
            "body": f"Die Erstellung von <strong>{title_html}</strong> wurde durch eine St&ouml;rung des Sprachdienstes unterbrochen und konnte nicht abgeschlossen werden. Wir entschuldigen uns: Die unvollst&auml;ndige Datei wurde nicht ausgeliefert.",
            "btn": "&#x1F504; Erneut versuchen",
            "refund_paypal": f"Wir haben dir den gesamten bezahlten Betrag, Textoptimierung inklusive, mit einem Gutschein &uuml;ber {amt} EUR erstattet: Code <strong>{code}</strong>, g&uuml;ltig bis {expiry}. Gib ihn bei deiner n&auml;chsten Zahlung ein.",
            "refund_voucher": f"Wir haben den gesamten bezahlten Betrag, Textoptimierung inklusive ({amt} EUR), deinem verwendeten Gutschein gutgeschrieben: Er ist bereits verf&uuml;gbar.",
            "refund_none": "Die automatische Erstattung ist fehlgeschlagen: Antworte auf diese E-Mail, wir erstatten manuell.",
            "footer": "Diese E-Mail wurde automatisch von Audiobook Maker erstellt.",
        },
        "pt": {
            "subject": f"Audiobook Maker — \"{book_title}\" gera&ccedil;&atilde;o falhou",
            "heading": "&#x26A0;&#xFE0F; A gera&ccedil;&atilde;o do audiolivro falhou",
            "body": f"A gera&ccedil;&atilde;o de <strong>{title_html}</strong> foi interrompida por uma falha do servi&ccedil;o de vozes e n&atilde;o p&ocirc;de ser conclu&iacute;da. Pedimos desculpa: o arquivo parcial n&atilde;o foi entregue.",
            "btn": "&#x1F504; Tentar novamente",
            "refund_paypal": f"Reembolsamos o valor total pago, otimiza&ccedil;&atilde;o do texto inclu&iacute;da, com um voucher de {amt} EUR: c&oacute;digo <strong>{code}</strong>, v&aacute;lido at&eacute; {expiry}. Use-o no pr&oacute;ximo pagamento.",
            "refund_voucher": f"Devolvemos o valor total pago, otimiza&ccedil;&atilde;o do texto inclu&iacute;da ({amt} EUR), ao voucher que voc&ecirc; usou: j&aacute; est&aacute; dispon&iacute;vel.",
            "refund_none": "O reembolso autom&aacute;tico n&atilde;o foi conclu&iacute;do: responda a este e-mail e o emitiremos manualmente.",
            "footer": "Este e-mail foi gerado automaticamente pelo Audiobook Maker.",
        },
        "zh": {
            "subject": f"Audiobook Maker — \"{book_title}\" 生成失败",
            "heading": "&#x26A0;&#xFE0F; 有声书生成失败",
            "body": f"<strong>{title_html}</strong> 的生成因语音服务故障而中断，未能完成。非常抱歉：不完整的文件未予交付。",
            "btn": "&#x1F504; 重试",
            "refund_paypal": f"我们已全额退还您支付的金额（包括文本优化），退款优惠券价值 {amt} EUR：代码 <strong>{code}</strong>，有效期至 {expiry}。请在下次付款时输入。",
            "refund_voucher": f"我们已将您支付的全部金额（包括文本优化，{amt} EUR）退回您使用的优惠券，可立即使用。",
            "refund_none": "自动退款未能完成：请回复此邮件，我们将手动处理。",
            "footer": "此邮件由 Audiobook Maker 自动生成。",
        },
        "hi": {
            "subject": f"Audiobook Maker — \"{book_title}\" निर्माण विफल",
            "heading": "&#x26A0;&#xFE0F; ऑडियोबुक का निर्माण विफल रहा",
            "body": f"<strong>{title_html}</strong> का निर्माण वॉइस सेवा की खराबी के कारण रुक गया और पूरा नहीं हो सका। असुविधा के लिए हमें खेद है: अधूरी फ़ाइल नहीं भेजी गई।",
            "btn": "&#x1F504; फिर से प्रयास करें",
            "refund_paypal": f"हमने आपके द्वारा भुगतान की गई पूरी राशि, टेक्स्ट ऑप्टिमाइज़ेशन सहित, {amt} EUR के वाउचर से लौटा दी है: कोड <strong>{code}</strong>, {expiry} तक मान्य। इसे अपने अगले भुगतान पर दर्ज करें।",
            "refund_voucher": f"हमने भुगतान की गई पूरी राशि, टेक्स्ट ऑप्टिमाइज़ेशन सहित ({amt} EUR), आपके उपयोग किए गए वाउचर में वापस जमा कर दी है: यह पहले से उपलब्ध है।",
            "refund_none": "स्वचालित रिफ़ंड पूरा नहीं हुआ: इस ईमेल का उत्तर दें और हम इसे मैन्युअल रूप से जारी करेंगे।",
            "footer": "यह ईमेल Audiobook Maker द्वारा स्वचालित रूप से बनाया गया है।",
        },
    }


def _notify_user_premium_job_failed(job_id, job, refund):
    """Avvisa chi ha pagato un job premium VoxCPM/Speechify fallito, dopo il
    rimborso. Per PayPal e' l'unica email che porta il codice del buono:
    `_refund_gemini_payment` lo crea ma non lo invia (job
    5hxSn_-I0LgKV0D9i9Nvjg, 04/10/2026: rimborso emesso, utente mai
    avvisato). Destinatario: email del pagamento, poi quella di notifica.
    Non-fatal."""
    if _send_push:
        try:
            threading.Thread(
                target=_send_push, args=(job_id, "error", ""),
                daemon=True, name=f"push-err-{job_id}",
            ).start()
        except Exception as _push_err:
            print(f"[{job_id}] push notify failed (non-fatal): {_push_err}")
    if job.get("premium_fail_email_sent"):
        return False
    refund = refund or {}
    email = refund.get("email") or job.get("notify_email") or ""
    if not email:
        print(f"[{job_id}] No email available for premium failure notification.")
        return False
    info = job.get("info")
    book_title = getattr(info, "title", "") or "Audiobook"
    lang = _norm_lang((job.get("notify_lang") or "en"))
    amount = float(refund.get("amount_eur", 0) or 0)
    code = refund.get("voucher_code") or ""
    expiry = ""
    if code:
        try:
            v = payment.voucher_info(code) or {}
            amount = float(v.get("amount_eur", amount) or amount)
            if v.get("expires_at"):
                expiry = time.strftime("%d/%m/%Y",
                                       time.localtime(float(v["expires_at"])))
        except Exception:
            pass

    texts = _premium_failed_email_texts(book_title, amount, code, expiry)
    t = dict(_i18n_pick(texts, lang, merge=False))
    mailed_code = ""
    if refund.get("method") == "paypal" and code and amount > 0:
        t["warn"] = t["refund_paypal"]
        mailed_code = code
    elif refund.get("method") == "voucher" and amount > 0:
        t["warn"] = t["refund_voucher"]
    else:
        t["warn"] = t["refund_none"]
    retry_url = f"{BASE_URL}/" if BASE_URL else "/"
    html_body = _email_html_body(t, retry_url)

    try:
        success = email_service._send_email(email, t["subject"], html_body)
    except Exception as e:
        print(f"[{job_id}] premium-failed email error: {e}", flush=True)
        success = False
    if success:
        job["premium_fail_email_sent"] = True
    email_service.voucher_mail_sent(mailed_code, email, success)
    _log_activity(job_id, job.get("original_filename", ""),
                  "PREMIUM_FAIL_EMAIL_SENT" if success
                  else "PREMIUM_FAIL_EMAIL_FAILED",
                  job.get("client_id", ""), job.get("client_ip", ""),
                  "", job.get("browser_lang", ""))
    return success


# ---------------------------------------------------------------------------
# Payment refund helper
# ---------------------------------------------------------------------------

def _write_forensic_marker(job_id, kind, outcome, reason_detail=""):
    """Scrive marker .forensic_retain.json nella work_dir del job per
    impedire al cleanup automatico di cancellarla. Sopravvive a restart
    e protegge contro TUTTI i branch di cleanup (status=error, orphan dir,
    token-orphan, orphan output). Retention configurabile via
    ABM_GEMINI_FORENSIC_RETENTION_DAYS (default 7 giorni; 0 = disabilita).

    Best-effort, non-fatal. Ritorna retain_until epoch o None.
    """
    import json as _json
    try:
        days = _env_int("ABM_GEMINI_FORENSIC_RETENTION_DAYS", 7)
    except (TypeError, ValueError):
        days = 7
    days = max(0, days)
    if days <= 0:
        return None
    try:
        if _upload_dir is None:
            return None
        work_dir = _upload_dir / job_id
        if not work_dir.exists():
            return None
        now = time.time()
        retain_until = now + days * 86400
        marker_path = work_dir / ".forensic_retain.json"
        payload = {
            "retain_until": retain_until,
            "created_at": now,
            "kind": kind,
            "outcome": outcome,
            "reason": (reason_detail or "")[:500],
            "job_id": job_id,
            "days": days,
        }
        marker_path.write_text(
            _json.dumps(payload, ensure_ascii=False),
            encoding="utf-8",
        )
        print(f"[{job_id}] Forensic marker written: retain_until="
              f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(retain_until))} "
              f"({days}d) outcome={outcome}")
        return retain_until
    except Exception as e:
        print(f"[{job_id}] Forensic marker write failed (non-fatal): {e}")
        return None


def _admin_alert_gemini_failure(job_id, job, kind, audit_outcome,
                                 reason_detail="",
                                 chunks_total=None, chunks_failed=None):
    """Notifica IMMEDIATA all'admin per ogni job Gemini fallito (con rimborso)
    o bloccato preventivamente. Best-effort, non-fatal.

    Scrive anche il marker forense sulla work_dir per consentire post-mortem
    (download ZIP dall'endpoint admin) prima del cleanup automatico.

    kind: "quota" | "budget" | "quality" | "preflight" | "generic"
    """
    forensic_until = _write_forensic_marker(job_id, kind, audit_outcome, reason_detail)
    try:
        payment_meta = job.get("payment") or {}
        amount_eur = float(payment_meta.get("total_eur", 0) or 0)
        method = payment_meta.get("method", "")
        voucher_code = job.get("refund_voucher_code") or None
        # Determina email destinataria
        email = ""
        tok = payment_meta.get("token")
        email = payment.email_for_token(tok) if method in ("voucher", "paypal") else ""
        # Titolo libro
        book_title = ""
        try:
            info = job.get("info")
            if info is not None:
                book_title = getattr(info, "title", "") or job.get("original_filename", "")
            else:
                book_title = job.get("original_filename", "")
        except Exception:
            book_title = job.get("original_filename", "")
        chars_total = job.get("total_chars")
        if chunks_total is None:
            chunks_total = job.get("total_chunks")
        email_service._admin_notify_gemini_failure(
            job_id=job_id,
            kind=kind,
            amount_eur=amount_eur,
            email=email,
            book_title=book_title,
            audit_outcome=audit_outcome,
            reason_detail=reason_detail,
            voucher_code=voucher_code,
            chars_total=chars_total,
            chunks_total=chunks_total,
            chunks_failed=chunks_failed,
            forensic_until=forensic_until,
            work_dir_path=str(_upload_dir / job_id) if _upload_dir else "",
            engine_label=_tts_engines.admin_label(job.get("voice") or job.get("opt_voice") or ""),
        )
    except Exception as e:
        print(f"[{job_id}] admin alert send failed (non-fatal): {e}")


def _m4b_progress_simulator(job: dict, duration_audio_sec: float, stop_event: "threading.Event") -> None:
    """Thread daemon: ticka m4b_progress_current 5→98 linearmente, poi auto-estensione 1%/30s.

    Args:
        job: dict del job con campo m4b_progress_current (int, sarà aggiornato).
            m4b_progress_total == 0 è usato come segnale di terminazione precoce
            (impostato dal wrapper monitored su fail/timeout/invalid).
        duration_audio_sec: durata audio MP3 in secondi (per stimare il tempo FFmpeg).
        stop_event: evento che termina il thread se settato.

    Comportamento:
        - Stima tempo FFmpeg = max(2.0, duration_audio_sec / 50) (regola empirica server moderni).
        - tick_interval = stima / 93 step.
        - Per ogni step da 6 a 98: aspetta tick_interval, poi incrementa.
        - Dopo 98: se stop_event non ancora settato, attende 30s e prova a salire a 98.
        - Se in qualsiasi momento m4b_progress_total == 0 (fail/reset dal wrapper monitored),
          il thread termina immediatamente.
    """
    try:
        estimated_ffmpeg_sec = max(2.0, float(duration_audio_sec) / 50.0)
        tick_interval = max(0.05, estimated_ffmpeg_sec / 93.0)

        for pct in range(6, 99):  # 6..98 = 93 iterazioni
            if stop_event.wait(tick_interval):
                return
            if not job.get("m4b_progress_total"):
                return  # fail/cancel: wrapper monitored ha resettato
            job["m4b_progress_current"] = pct

        # Auto-estensione: tick lenti 1%/30s fino a che stop_event o total=0.
        while not stop_event.is_set():
            if stop_event.wait(30.0):
                return
            if not job.get("m4b_progress_total"):
                return
            cur = job.get("m4b_progress_current", 93)
            if cur < 98:
                job["m4b_progress_current"] = min(98, cur + 1)
            else:
                # Siamo già al 98: usciamo per non loopare all'infinito.
                return
    except Exception as e:
        # Non propaghiamo: il thread muore ma FFmpeg va avanti comunque.
        try:
            print(f"[_m4b_progress_simulator] {job.get('job_id', '?')} error: {e}")
        except Exception:
            pass


def _run_m4b_conversion(job, job_id, final_m4b, convert, *, audio_dur_sec, size_mb,
                        label="M4B conversion"):
    """Orchestrazione comune delle tre conversioni M4B (PCM diretto, MP3,
    multi-file/ZIP): sotto-barra di avanzamento, simulatore in un thread,
    log START/END, due tentativi, pulizia del file parziale.

    `convert(on_phase, status_out) -> bool` fa la conversione vera (il
    chiamante vi chiude destinazione, capitoli, copertina e tag). Ritorna
    True e imposta `job["output_m4b"]` al primo tentativo riuscito; dopo il
    secondo fallito (False o eccezione) imposta `job["m4b_failed"] = True`,
    toglie l'eventuale file parziale e ritorna False: il chiamante decide
    il ripiego (MP3, job in errore).
    """
    job["m4b_progress_current"] = 0
    job["m4b_progress_total"] = 100
    job["m4b_progress_message"] = M4B_MSG_PREPARING
    job["m4b_started_at"] = time.time()
    job["_m4b_last_log_ts"] = 0.0

    stop = threading.Event()
    threading.Thread(target=_m4b_progress_simulator,
                     args=(job, audio_dur_sec or 60.0, stop), daemon=True).start()
    _log_m4b_progress(job_id, job, "START", size_mb=round(size_mb, 2))

    def _phase(pct, msg):
        job["m4b_progress_current"] = pct
        job["m4b_progress_message"] = msg

    status = {}
    ok = False
    try:
        for attempt in range(1, 3):
            if attempt > 1:
                print(f"[{job_id}] Retrying {label} (attempt {attempt})...")
            try:
                if convert(_phase, status):
                    job["output_m4b"] = final_m4b
                    job["m4b_failed"] = False
                    ok = True
                    break
                print(f"[{job_id}] {label} attempt {attempt} failed: conversion returned False")
            except Exception as e:      # noqa: BLE001 - il tentativo successivo o il ripiego
                print(f"[{job_id}] {label} attempt {attempt} failed: {e}")
    finally:
        stop.set()
        if not ok:
            job["m4b_progress_total"] = 0  # nasconde sotto-barra
        _log_m4b_progress(
            job_id, job, "END",
            status=status.get("status", "ok" if ok else "fail"),
            pct=job.get("m4b_progress_current", 0),
            elapsed_s=round(time.time() - job.get("m4b_started_at", time.time()), 1),
        )
    if not ok:
        job["m4b_failed"] = True
        if os.path.exists(final_m4b):
            try:
                os.remove(final_m4b)
            except OSError:
                pass
    return ok


def _log_m4b_progress(job_id: str, job: dict, event: str, **fields) -> None:
    """Scrive riga in activity_YYYY-MM.log per eventi M4B_* con throttling 10s per PROGRESS.

    Definita QUI (non importata da audiobook_app): importare il modulo entry-point
    da un sub-modulo lo ri-esegue quando l'app gira come __main__ (sys.modules non
    contiene 'audiobook_app'), ri-spawnando cleanup/recover. Vedi convenzione #1.
    Usa la funzione di log iniettata via configure() (`_log_activity`).

    job_id: chiave del job in `_jobs` (il dict del job non la contiene).
    event: "START" | "PROGRESS" | "END"
    fields: size_mb, pct, msg, status, elapsed_s, duration_s (campi liberi, finiscono nel campo `voice`)
    """
    if event == "PROGRESS":
        now = time.time()
        if now - job.get("_m4b_last_log_ts", 0) < 10:
            return
        job["_m4b_last_log_ts"] = now

    # Componi i fields in un payload sintetico nel campo `voice` (libero).
    payload_parts = [f"{k}={fields[k]}" for k in sorted(fields.keys())]
    payload = " ".join(payload_parts)[:200]  # cap a 200 char

    try:
        _log_activity(
            job_id,
            job.get("original_filename", ""),
            "M4B_" + event,
            client_id=job.get("client_id", ""),
            client_ip=job.get("client_ip", ""),
            voice=payload,
            browser_lang=job.get("browser_lang", ""),
            epoch=job.get("gen_epoch"),
        )
    except Exception as e:
        # Logging non deve mai crashare il thread di generazione.
        print(f"[_log_m4b_progress] errore scrittura log: {e}")


def _progress_pct(job: dict) -> int:
    """Percentuale di completamento (0..100) di un job in corso.

    Robusta a campi mancanti o valori anomali: clamp 0..100, 0 se denominatore
    nullo/mancante.
    """
    try:
        total = float(job.get("progress_total", 0) or 0)
        if total <= 0:
            return 0
        current = float(job.get("progress_current", 0) or 0)
        pct = int(round(current / total * 100))
        return max(0, min(100, pct))
    except (TypeError, ValueError):
        return 0


def _mark_pending_failed(job_id, reason=""):
    """Marca il descrittore batch (_pending_jobs.json) come failed.

    Da chiamare in OGNI path terminale che rimborsa il pagamento: il recovery
    al riavvio (`_recover_orphan_jobs`) rilancia tutti i descrittori non
    failed/finalized, quindi un job gia' rimborsato verrebbe ri-generato a
    costo vivo con ricavo zero — o, oltre il cap tentativi, rimborsato una
    seconda volta dal fallback (incidente jgIehwtzU2D6jog1S8f5vw, 2026-06).
    Non-fatal: best-effort, log su errore."""
    try:
        pending_jobs.mark_failed(job_id)
        print(f"[{job_id}] pending descriptor marked failed"
              + (f" ({reason})" if reason else ""), flush=True)
    except Exception as e:
        print(f"[{job_id}] pending_jobs.mark_failed failed (non-fatal): {e}",
              flush=True)


def _cancel_cleanup_workdir(job, job_id, work_dir, partial_audio_delivered):
    """Pulizia della work_dir dopo un cancel.

    Job ucciso dalla moderazione anti-abuso (`abuse_terminated`): chunk e
    work_dir restano al loro posto per `ABM_ABUSE_KEEP_HOURS` (marcatore
    `abuse_kept_until`, letto dal cleanup loop di audiobook_app): il
    ripristino da console e' un rilancio con riuso dei chunk. Motore con
    riuso dei chunk (manifest di `chunk_reuse`): via solo i prompt, chunk e
    manifest restano, cosi' un rilancio dello stesso job con gli stessi
    parametri (per esempio solo un altro formato d'uscita) riparte dai
    capitoli gia' sintetizzati; la work_dir la porta via la cleanup del job
    ("stale analyzed"). Altrimenti: via i PCM/prompt intermedi e, se non e'
    stato consegnato audio parziale, tutta la work_dir.
    """
    try:
        if not work_dir.exists():
            return
        if job.get("abuse_terminated"):
            job["abuse_kept_until"] = time.time() + abuse_watch.keep_hours() * 3600
            print(f"[{job_id}] abuse kill: work_dir conservata fino a "
                  f"{job['abuse_kept_until']:.0f}", flush=True)
            return
        if ((chunk_reuse.read_manifest(work_dir) or {}).get("engine")
                in chunk_reuse.REUSABLE_ENGINES):
            for p in work_dir.glob("prompt*.txt"):
                try: p.unlink()
                except OSError: pass
            print(f"[{job_id}] cancel: chunk conservati per il riuso", flush=True)
            return
        # Conserva l'MP3 parziale finche' il token download e' vivo:
        # rimuoviamo solo i PCM/sub-dir intermedi, non output_dir.
        for p in work_dir.glob("chunk_*.pcm"):
            try: p.unlink()
            except OSError: pass
        for p in work_dir.glob("prompt*.txt"):
            try: p.unlink()
            except OSError: pass
        sil = work_dir / "_silence.pcm"
        if sil.exists():
            try: sil.unlink()
            except OSError: pass
        # Se NON e' stato consegnato audio parziale, rimuovi tutta la work_dir.
        if not partial_audio_delivered:
            shutil.rmtree(str(work_dir), ignore_errors=True)
    except Exception as e:      # noqa: BLE001
        # Best-effort, ma una work_dir rimasta sul disco va vista nel log (M4).
        print(f"[{job_id}] cancel: pulizia work_dir fallita: {e}", flush=True)


def _refund_gemini_payment(job_id, job, reason, retained_eur: float = 0.0,
                           include_llm=None):
    """F3: Refund Gemini payment on cancel/error.

    For voucher tokens, refunds the amount on the original voucher.
    For PayPal tokens, emits a refund voucher to the buyer's email.

    `retained_eur` (default 0.0) e' l'importo trattenuto dalla piattaforma
    per coprire i costi gia' sostenuti (Google + fee PayPal). Solo i cancel
    volontari (reason == "cancelled") con costo provider > 0 lo usano;
    quota/budget/errori continuano a passare 0.0 -> rimborso integrale.

    apply_bonus al voucher PayPal emesso: True per failure piattaforma
    (default), False per cancel volontario (retained_eur > 0 oppure
    reason == "cancelled").

    `include_llm`: sui fallimenti della generazione il rimborso copre anche
    la quota dell'ottimizzazione AI pagata nella stessa transazione
    (`payment["llm_eur"]`): il testo ottimizzato senza audio non serve a
    nulla (job 5hxSn_-I0LgKV0D9i9Nvjg, 04/10/2026). None (default) = si'
    sui fallimenti, no sui cancel volontari; la quota inclusa resta in
    job["refund_llm_eur"] per le email che citano l'importo.

    Non-fatal: any failure is logged and swallowed.

    Returns a dict with refund details (or None if no refund applied):
        {"method": "voucher"|"paypal", "amount_eur": float,
         "email": str, "voucher_code": str|None}
    """
    payment_meta = job.get("payment") or {}
    tok = payment_meta.get("token")
    paid = float(payment_meta.get("total_eur", 0) or 0)
    if include_llm is None:
        include_llm = not (reason == "cancelled"
                           or float(retained_eur or 0.0) > 0)
    llm_eur = (float(payment_meta.get("llm_eur", 0) or 0)
               if include_llm else 0.0)
    paid += llm_eur
    method = payment_meta.get("method", "")
    if not tok or paid <= 0:
        return None
    # Guard persistente anti-doppio-refund (vedi _refund_job_payment): se in
    # _vouchers.json esiste gia' una traccia di refund per questo job, non
    # duplicare (job recovered dopo restart perde job["refund_done"]).
    if payment.has_refund_for_job(job_id, tok):
        print(f"[{job_id}] Gemini refund skipped: persistent refund trace already exists (reason={reason})")
        return None
    refund_amt = round(max(0.0, paid - float(retained_eur or 0.0)), 2)
    apply_bonus = not (reason == "cancelled" or float(retained_eur or 0.0) > 0)
    result = {"method": method, "amount_eur": refund_amt, "email": "", "voucher_code": None}
    if refund_amt <= 0:
        if method in ("voucher", "paypal"):
            result["email"] = payment.email_for_token(tok)
        return result
    try:
        if method == "voucher":
            payment._voucher_refund(tok, refund_amt, job_id=job_id, reason=reason)
            result["email"] = payment.email_for_token(tok)
        elif method == "paypal":
            email = payment.email_for_token(tok)
            result["email"] = email
            if email:
                code, _bonus = payment._create_voucher(
                    email, refund_amt, origin_order_id=tok, origin_job_id=job_id,
                    kind="refund", note=f"refund {reason} job {job_id}",
                    apply_bonus=apply_bonus,
                )
                result["voucher_code"] = code
                job["refund_voucher_code"] = code
            else:
                print(
                    f"[{job_id}] WARNING: cannot emit refund voucher — "
                    f"PayPal order {tok} has no buyer email "
                    f"(amount {refund_amt:.2f} EUR, reason {reason})"
                )
                return result
    except Exception as _ref_err:
        print(f"[{job_id}] refund failed ({reason}, non-fatal): {_ref_err}")
        return None
    if llm_eur > 0 and method in ("voucher", "paypal"):
        job["refund_llm_eur"] = llm_eur
        _mark_optimization_refunded(job_id, llm_eur, reason)
    return result


def _cancel_retention(job, engine, voice, info):
    """(pagato, trattenuto, rimborso) del cancel di un job premium: il
    trattenuto e' il listino del lavoro gia' consegnato da questo run, col
    tetto del pagato (`cancel_policy`). La quota LLM non entra: sul cancel
    volontario resta trattenuta a parte (vedi `_refund_gemini_payment`)."""
    paid = float((job.get("payment") or {}).get("total_eur", 0) or 0)
    consumed = _tts_engines.ENGINES[engine].consumed_list_price_eur(
        job, voice, _audit_language(job, info))
    cr = cancel_policy.compute_cancel_retention(consumed, paid)
    return paid, cr["retained_eur"], cr["refund_eur"]


def cancel_preview_amounts(job):
    """Trattenuto e rimborso che un cancel UTENTE produrrebbe adesso, per la
    modale di conferma (`/api/cancel_preview`). Stessa formula del ramo
    _CancelledError di run_generation. None per voci non premium o job
    senza pagamento premium: la modale ripiega sulla sua stima."""
    voice = job.get("voice", "") or ""
    eng = _tts_engines.premium_for_voice(voice)
    if eng is None or not (job.get("payment") or {}).get("total_eur"):
        return None
    paid, retained, refund = _cancel_retention(job, eng.name, voice, job.get("info"))
    return {"engine": eng.name, "paid_eur": round(paid, 2),
            "retained_eur": retained, "refund_eur": refund,
            # Solo Gemini consegna l'MP3 parziale al cancel.
            "partial_audio": eng.name == "gemini"}


def _cancel_refund_no_partial(job_id, job, voice, info, engine):
    """Cancel di un job Speechify/VoxCPM pagato (nessun audio parziale).
    Annullato dall'utente: si trattiene il listino del lavoro gia'
    sintetizzato e si rimborsa il resto. Annullato da altro (kill admin,
    heartbeat, moderazione): rimborso integrale, per l'utente e' un
    fallimento. Poi audit, buono ed email PayPal. Mai fatale; un errore nel
    calcolo della trattenuta ripiega sul rimborso integrale."""
    paid = float((job.get("payment") or {}).get("total_eur", 0) or 0)
    retained, refund = 0.0, round(paid, 2)
    if job.get("cancel_reason") == "user" and not job.get("server_interrupted"):
        try:
            paid, retained, refund = _cancel_retention(job, engine, voice, info)
        except Exception as e:
            print(f"[{job_id}] {engine} cancel retention failed, full refund: {e}")
    job["cancel_meta"] = {
        "paid_eur": round(paid, 2),
        "retained_eur": retained,
        "refund_eur": refund,
        "progress_pct": _progress_pct(job),
        "partial_audio_delivered": False,
    }
    _write_premium_audit(
        job_id, job, voice, info,
        "cancelled_partial" if retained > 0 else "cancelled_refunded", engine)
    try:
        refund_result = _refund_gemini_payment(
            job_id, job, "cancelled", retained_eur=retained)
    except Exception as e:
        print(f"[{job_id}] {engine} cancel refund failed (non-fatal): {e}")
        return
    print(f"[{job_id}] {engine} cancel ({job.get('cancel_reason') or '-'}): "
          f"pagato {paid:.2f}, trattenuto {retained:.2f}, rimborso {refund:.2f} EUR")
    # Il buono PayPal esiste solo in questa email: senza, il cliente non sa
    # di averlo (job vTq5ItTo--xGTcjoVDWHMg, 13/10/2026: buono mai
    # comunicato, libro ripagato). Il riaccredito su voucher resta silenzioso.
    if refund_result and refund_result.get("method") == "paypal":
        _send_cancel_email(job_id, job, info, paid, retained, refund,
                           refund_result, None)


def _send_cancel_email(job_id, job, info, paid, retained, refund,
                       refund_result, download_url):
    """Email del cancel di un job premium pagato: pagato, trattenuto,
    rimborso e buono. `download_url` None = nessun audio parziale (VoxCPM,
    Speechify). Best-effort."""
    if not (refund_result and refund_result.get("email")):
        return
    try:
        email_service._send_gemini_cancelled_partial_email(
            email=refund_result["email"],
            paid_eur=round(paid, 2),
            retained_eur=retained,
            refund_eur=refund,
            voucher_code=refund_result.get("voucher_code"),
            book_title=(getattr(info, "title", "") or
                        job.get("original_filename", "")),
            download_url=download_url,
            lang=job.get("browser_lang", "it"),
            # L'utente non ha annullato nulla se e' stato l'heartbeat (o
            # un'altra causa automatica) a chiudere il job: il testo cambia.
            auto_cancel=(job.get("cancel_reason", "user") != "user"),
        )
    except Exception as e:
        print(f"[{job_id}] cancel email failed: {e}")


def _mark_optimization_refunded(job_id, llm_eur, reason):
    """Marker nell'audit dell'ottimizzazione: la quota AI pagata con il job
    premium e' stata restituita. Il record `completed` resta (il costo LLM e'
    stato sostenuto davvero); l'admin lo legge con ricavo 0. Best-effort."""
    try:
        optimization_cost_audit.append_record({
            "job_id": job_id,
            "outcome": "llm_refunded",
            "refund_eur": round(float(llm_eur), 4),
            "reason": str(reason)[:200],
        })
    except Exception as e:
        print(f"[{job_id}] optimization refund marker failed (non-fatal): {e}")


def _notify_user_gemini_job_failed(job_id, job, pause_reason, is_quota=True,
                                    failure_kind=None):
    """Invia email all'utente che ha pagato un job Gemini fallito.
    Deve essere chiamata DOPO _refund_gemini_payment.

    failure_kind: "quota" | "budget" | "quality". Se None, viene derivato da
    is_quota per retrocompatibilita'.

    Recupera l'email destinataria dal payment metadata (PayPal -> pay.email,
    voucher -> voucher.email). Non-fatal: errori vengono ingoiati.
    """
    if _send_push:
        try:
            threading.Thread(
                target=_send_push, args=(job_id, "error", ""),
                daemon=True, name=f"push-err-{job_id}",
            ).start()
        except Exception as _push_err:
            print(f"[{job_id}] push notify failed (non-fatal): {_push_err}")

    payment_meta = job.get("payment") or {}
    tok = payment_meta.get("token")
    amt = float(payment_meta.get("total_eur", 0) or 0)
    amt += float(job.get("refund_llm_eur", 0) or 0)
    method = payment_meta.get("method", "")
    if not tok or amt <= 0:
        return
    email = ""
    voucher_code = job.get("refund_voucher_code") or None
    email = payment.email_for_token(tok) if method in ("voucher", "paypal") else ""
    if not email:
        print(f"[{job_id}] No email available for refund notification "
              f"(method={method}, token={tok}).")
        return
    if failure_kind is None:
        failure_kind = "quota" if is_quota else "budget"
    # Il motivo e' una chiave (quota | budget | quality): il testo, nella
    # lingua dell'utente, sta in i18n/premium_emails.json.
    book_title = ""
    try:
        info = job.get("info")
        if info is not None:
            book_title = getattr(info, "title", "") or job.get("original_filename", "")
        else:
            book_title = job.get("original_filename", "")
    except Exception:
        book_title = job.get("original_filename", "")
    try:
        email_service._send_gemini_failed_refund_email(
            email, amt, book_title, failure_kind, voucher_code=voucher_code,
            lang=job.get("browser_lang") or job.get("notify_lang") or "it",
        )
        print(f"[{job_id}] Refund notification email sent to {email} "
              f"(amount={amt:.2f} EUR, reason={pause_reason}).")
    except Exception as e:
        print(f"[{job_id}] Failed to send refund notification email: {e}")


def _llm_service_delivered(job):
    """True se il servizio pagato sulla tasca LLM e' gia' in mano al cliente:
    la traduzione e' un file consegnato, il testo ottimizzato e' stato
    esportato. Una generazione audio che poi fallisce non lo rimborsa."""
    return bool(job.get("translated_path") or job.get("abm_exported"))


def _refund_llm_unless_delivered(job_id, job, reason):
    """Rimborso della tasca LLM dopo un fallimento dell'audio (voci standard),
    saltato se il servizio pagato e' gia' stato consegnato."""
    if _llm_service_delivered(job):
        print(f"[{job_id}] LLM refund skipped ({reason}): paid text already delivered")
        return
    try:
        _refund_job_payment(job_id, job, reason)
    except Exception as _ref_err:
        print(f"[{job_id}] Refund failed (non-fatal): {_ref_err}")


def _refund_job_payment(job_id, job, reason="error"):
    """Rimborsa il pagamento di un job di ottimizzazione fallito o annullato.
    - payment_type == "voucher": ri-accredita l'importo sul voucher originale.
    - payment_type == "paypal": emette un nuovo voucher di rimborso (con bonus).
    """
    if job.get("refund_done"):
        return  # gia rimborsato
    # Guard persistente: il flag in-memory si perde al restart (job recovered).
    # Se _vouchers.json contiene gia' una traccia di refund per questo job,
    # non duplicare il rimborso.
    if payment.has_refund_for_job(job_id, job.get("payment_token", "")):
        job["refund_done"] = True
        print(f"[{job_id}] Refund skipped: persistent refund trace already exists (reason={reason})")
        return
    kind_label = "traduzione" if job.get("tr_params") else "ottimizzazione AI"
    paid_amount = float(job.get("payment_amount_eur", 0) or 0)
    if paid_amount <= 0:
        return
    payment_type = job.get("payment_type", "")
    payment_email = job.get("payment_email", "")
    payment_token = job.get("payment_token", "")
    book_title = getattr(job.get("info"), "title", "") if job.get("info") else ""

    try:
        if payment_type == "voucher" and payment_token:
            # Ri-accredita direttamente sul voucher originale
            payment._voucher_refund(
                payment_token, paid_amount, job_id=job_id,
                reason=f"Rimborso automatico {kind_label} {reason}",
            )
            job["refund_done"] = True
            _log_activity(job_id, job.get("original_filename", ""), "VOUCHER_REFUND",
                          job.get("client_id", ""), "", "", "")
            print(f"[{job_id}] Voucher {payment_token} refunded {paid_amount:.2f} EUR (reason={reason})")
        elif payment_type == "paypal" and payment_email:
            # Emetti nuovo voucher per pagamenti PayPal.
            # Bonus +10% riservato a failure piattaforma (reason != "cancel");
            # cancel volontari ottengono solo l'importo nominale (evita abuso
            # cancel-per-bonus).
            _apply_bonus = (reason != "cancel")
            code, bonus_amount = payment._create_voucher(
                payment_email, paid_amount,
                origin_order_id=payment_token,
                origin_job_id=job_id,
                kind="refund",
                created_by="auto_refund",
                note=f"Rimborso automatico {kind_label} ({reason})",
                apply_bonus=_apply_bonus,
            )
            email_service._send_voucher_email(
                code, payment_email, bonus_amount,
                book_title or job.get("original_filename", ""),
                kind="translation" if job.get("tr_params") else "optimization",
                lang=job.get("notify_lang") or job.get("browser_lang") or "en",
                bonus_applied=_apply_bonus,
            )
            job["refund_voucher_code"] = code
            job["refund_done"] = True
            _log_activity(job_id, job.get("original_filename", ""), "VOUCHER_ISSUED",
                          job.get("client_id", ""), "", "", "")
            print(f"[{job_id}] Voucher issued: {payment.mask_code(code)} ({bonus_amount:.2f} EUR) -> {payment_email} (reason={reason})")
    except Exception as ve:
        print(f"[{job_id}] Failed to refund payment: {ve}")


# ---------------------------------------------------------------------------
# run_optimization — background thread LLM
# ---------------------------------------------------------------------------

# Messaggi di avanzamento dell'ottimizzazione del testo.
#
# Stessa regola dei M4B_MSG_* di audio_utils.py: qui siamo nel processo di
# generazione, che non sa in che lingua sta guardando chi legge. I messaggi
# escono in inglese canonico e il client li traduce (mappa `SERVER_MSG_KEYS` in
# static/js/app/core.js, chiavi `opt_*` in templates/_fragments/i18n_data.js).
#
# OPT_MSG_CHAPTER e' l'eccezione: porta dentro numeri e titolo, quindi non e'
# una stringa fissa da mappare. Il client la riconosce con `OPT_CHAPTER_RE` e
# ricompone la frase dagli stessi campi del payload da cui e' nata qui
# (opt_current_chapter_num, opt_progress_total, opt_current_chapter).
OPT_MSG_STARTING = "Starting optimization..."
OPT_MSG_CHAPTER = "Optimizing chapter {n}/{total}: {title}..."
OPT_MSG_FINALIZING = "Finalizing optimization..."
OPT_MSG_ARCHIVE_MAKING = "Generating optimized project archive..."
OPT_MSG_ARCHIVE_DONE = "Project archive created."
OPT_MSG_ARCHIVE_UNAVAILABLE = "Project archive not available (non-critical)."
OPT_MSG_DONE_PREPARING_AUDIO = "Optimization complete! Preparing audio generation..."
OPT_MSG_EMAIL_SENDING = "Sending completion email..."
OPT_MSG_EMAIL_SENT = "Completion email sent."
OPT_MSG_DONE_EMAIL_ERROR = "Optimization complete (email error, retry manually)."
OPT_MSG_DONE = "Optimization complete!"
OPT_MSG_CANCELLED = "Optimization cancelled"


def run_optimization(job_id, selected_chapters=None):
    """Background thread: optimize text of all chapters via LLM.
    If selected_chapters is provided (list of indices), only those are optimized.
    """
    job = _jobs[job_id]
    # Vedi run_generation: se il job era terminale i testi sono su disco.
    rehydrate_job_texts(job_id, job)
    _set_job_status(job, "optimizing")
    job["opt_cancelled"] = False
    job["last_poll"] = time.time()
    start_time = time.time()
    info = job["info"]

    print(f"[{job_id}] run_optimization selected_chapters param: {selected_chapters!r}")
    selected_set = set(selected_chapters) if selected_chapters else None
    job["selected_chapters"] = list(selected_set) if selected_set else None
    print(f"[{job_id}] run_optimization selected_set: {selected_set!r}")

    # Identify which chapters to optimize
    chapters_to_opt = info.chapters
    if selected_set:
        chapters_to_opt = [ch for ch in info.chapters if ch.index in selected_set]
        print(f"[{job_id}] run_optimization filtered chapters: {[ch.index for ch in chapters_to_opt]!r}")

    total_chapters = len(chapters_to_opt)
    total_chars = sum(ch.char_count for ch in chapters_to_opt)

    FINALIZATION_RATIO = 0.03
    MIN_FINALIZATION_CHARS = 3000
    finalization_weight = max(MIN_FINALIZATION_CHARS, int(total_chars * FINALIZATION_RATIO))
    total_chars_extended = total_chars + finalization_weight

    # Carica il prompt per la lingua TTS selezionata (non per la lingua
    # dell'input): l'ottimizzazione deve produrre testo adatto alla voce
    # che lo leggera`. Fallback finale: lingua del libro estratta in fase
    # di parsing (utile solo se per qualche motivo opt_lang non e` settato).
    lang = job.get("opt_lang") or "it"   # "lang" non e' mai scritto sul job (M2)
    prompt = _get_llm_prompt(lang)
    if prompt:
        print(f"[{job_id}] Ottimizzazione AI avviata su {total_chapters} capitoli (prompt {lang} caricato: {len(prompt)} caratteri). "
              f"Model: {LLM_MODEL}, MaxTokens: {LLM_MAX_TOKENS}, Reasoning: {llm_thinking_summary()}")
    else:
        print(f"[{job_id}] Ottimizzazione AI avviata su {total_chapters} capitoli (prompt {lang} non trovato!). "
              f"Model: {LLM_MODEL}, MaxTokens: {LLM_MAX_TOKENS}, Reasoning: {llm_thinking_summary()}")

    job["opt_progress_current"] = 0
    job["opt_progress_total"] = total_chapters
    job["opt_total_chars"] = total_chars
    job["opt_total_chars_extended"] = total_chars_extended
    job["opt_finalization_weight"] = finalization_weight
    job["opt_processed_chars"] = 0
    job["opt_streamed_chars"] = 0
    job["opt_usage"] = {"prompt_tokens": 0, "completion_tokens": 0, "estimated": False}
    job["opt_start_time"] = start_time
    job["opt_progress_message"] = OPT_MSG_STARTING

    def _emit_finalization_progress(phase_name, fraction_done):
        """fraction_done: 0.0 -> 1.0 within finalization phase"""
        job["opt_processed_chars"] = total_chars + int(finalization_weight * fraction_done)
        job["opt_progress_message"] = phase_name
        job["opt_elapsed_seconds"] = round(time.time() - start_time)
        job["opt_progress_ts"] = time.time()

    opt_work_dir = (_upload_dir / job_id) if _upload_dir is not None else None
    reused_chapters = 0
    try:
        for i, ch in enumerate(chapters_to_opt):
            if job.get("opt_cancelled"):
                raise _CancelledError("Optimization cancelled")
            # Heartbeat check (skip if email registered — batch mode)
            if not job.get("email_registered"):
                last_poll = job.get("last_poll", start_time)
                if time.time() - last_poll > LLM_HEARTBEAT_TIMEOUT_SEC:
                    raise _CancelledError("Optimization cancelled (heartbeat lost)")

            job["opt_progress_current"] = i
            job["opt_current_chapter"] = ch.title
            job["opt_current_chapter_num"] = i + 1
            job["opt_elapsed_seconds"] = round(time.time() - start_time)
            job["opt_progress_message"] = OPT_MSG_CHAPTER.format(
                n=i + 1, total=total_chapters, title=ch.title[:40])
            print(f"[{job_id}] LLM optimizing chapter {i+1}/{total_chapters}: {ch.title}")

            ch_input_chars = ch.char_count
            job["opt_current_chapter_chars"] = ch_input_chars
            job["opt_streamed_chars"] = 0

            # Capitolo gia' ottimizzato da un run interrotto (restart): si
            # riusa invece di ripagare il LLM.
            src_text = ch.text
            optimized_text = chunk_reuse.load_optimized_chapter(
                opt_work_dir, ch.index, src_text, lang, prompt)
            if optimized_text is not None:
                reused_chapters += 1
            else:
                optimized_text = _optimize_chapter_text(
                    src_text, chapter_num=i+1, total_chapters=total_chapters, job=job
                )
                chunk_reuse.save_optimized_chapter(
                    opt_work_dir, ch.index, src_text, lang, prompt, optimized_text)
            # Update chapter text with optimized version
            ch.text = optimized_text
            ch.word_count = len(optimized_text.split())
            ch.char_count = len(optimized_text)
            job["opt_processed_chars"] += ch_input_chars
            job["opt_streamed_chars"] = 0
            job["opt_current_chapter_chars"] = 0

            # Progresso reale su un job recuperato: azzera i tentativi così due
            # deploy ravvicinati non bruciano il cap durante un'elaborazione sana.
            if job.get("recovered") and not job.get("_attempts_reset"):
                job["_attempts_reset"] = True
                try:
                    pending_jobs.reset_attempts(job_id)
                except Exception:
                    pass

        info.recompute_totals()
        chunk_reuse.clear_optimized_chapters(opt_work_dir)
        if reused_chapters:
            print(f"[{job_id}] LLM optimization: {reused_chapters}/{total_chapters} "
                  f"capitoli riusati dal run interrotto")

        total_elapsed = time.time() - start_time
        job["opt_progress_current"] = total_chapters
        job["opt_elapsed_seconds"] = round(total_elapsed)
        job["opt_completed_at"] = time.time()
        # Track per-chapter optimization status
        optimized = set(job.get("optimized_chapters", []))
        optimized.update(ch.index for ch in chapters_to_opt)
        job["optimized_chapters"] = list(optimized)
        job["ai_optimized"] = True
        _write_optimization_audit(
            job_id, job, language=lang, chars_total=total_chars,
            outcome="completed")
        # Segna il job come completato per il recovery voucher all'avvio
        if job.get("payment_type"):
            payment._mark_paid_opt_done(job_id)

        print(f"[{job_id}] LLM optimization completed in {total_elapsed:.1f}s")
        _log_activity(job_id, job.get("original_filename", ""), "OPT_COMPLETE",
                      job.get("client_id", ""), job.get("client_ip", ""),
                      "", job.get("browser_lang", ""))

        _emit_finalization_progress(OPT_MSG_FINALIZING, 0.0)

        # Re-check auto_generate — may have been set via the unified optimization+generation flow
        auto_generate = job.get("opt_auto_generate", False)
        # Annullato a ottimizzazione finita (/api/cancel durante la
        # finalizzazione): la generazione automatica non parte.
        if auto_generate and job.get("opt_cancelled"):
            raise _CancelledError("Optimization cancelled before generation")
        if auto_generate:
            _emit_finalization_progress(OPT_MSG_ARCHIVE_MAKING, 0.15)
            # Generate .abm snapshot first, then proceed to TTS generation
            try:
                abm_path, abm_name = _generate_optimized_abm(job_id)
                job["optimized_abm_path"] = abm_path
                job["optimized_abm_name"] = abm_name
                _emit_finalization_progress(OPT_MSG_ARCHIVE_DONE, 0.30)
                # Rinfresca il descrittore di recovery: l'ottimizzazione è
                # completata e l'.abm esiste su disco. Senza questo upsert il
                # descrittore (registrato in fase optimize o a register_email)
                # porterebbe abm_path stantio → un restart in fase TTS
                # rigenererebbe da testo grezzo invece che dall'.abm ottimizzato.
                if job.get("email_registered") and _build_descriptor is not None:
                    try:
                        pending_jobs.register(job_id, "generate",
                                              _build_descriptor(job, "generate"))
                    except Exception as _e_reg:
                        print(f"[{job_id}] pending re-register (auto-gen) failed "
                              f"(non-fatal): {_e_reg}", flush=True)
            except Exception as e:
                print(f"[{job_id}] Failed to generate .abm snapshot before auto-gen: {e}")
                _emit_finalization_progress(OPT_MSG_ARCHIVE_UNAVAILABLE, 0.30)
            _emit_finalization_progress(OPT_MSG_DONE_PREPARING_AUDIO, 1.0)
            # Go directly to generating — skip intermediate "optimized" status
            # to avoid race condition in SSE polling
            voice = job.get("opt_voice", "it-IT-IsabellaNeural")
            rate = job.get("opt_rate", "+0%")
            single_file = job.get("opt_single_file", True)
            output_format = job.get("opt_output_format", "m4b")
            podcast_base_url = job.get("opt_podcast_base_url", "")
            print(f"[{job_id}] Auto-generating after optimization (voice: {_voice_for_log(voice)})")

            # Allinea job["voice"] alla voce realmente usata da questo auto-gen
            # (= opt_voice). /api/generate lo fa esplicitamente; questo path lo
            # bypassava, lasciando l'eventuale voce di un run manuale precedente
            # (es. annullato). Senza questo allineamento ogni lettura successiva
            # di job["voice"] — log COMPLETE/EMAIL_SENT/DOWNLOAD, classificazione
            # is_gemini del token, retention/marker email — riflette la voce
            # vecchia: un job PREMIUM (Gemini) può così risultare "standard" e
            # ricevere la finestra di retention ridotta.
            job["voice"] = voice

            # Bump generation epoch so output lands in its own output_{epoch}/.
            # /api/generate normally does this; the auto-gen path bypasses it.
            job["gen_epoch"] = job.get("gen_epoch", 0) + 1

            # Filter info if only a subset was optimized
            if selected_chapters:
                selected_set = set(selected_chapters)
                filtered = [ch for ch in info.chapters if ch.index in selected_set]
                if filtered:
                    info = copy(info)
                    info.chapters = filtered
                    info.recompute_totals()

            # Persisti la stima Gemini per l'audit (popola i campi *_est del
            # JSONL altrimenti sempre 0 in questo path: il flusso auto-gen
            # bypassa /api/generate dove la stima viene calcolata).
            # IMPORTANTE: se /api/optimize ha gia` salvato lo snapshot pre-LLM
            # (combined_optimize_autogen flow), NON sovrascrivere — il prezzo
            # lockato in payment["total_eur"] e` stato calcolato su quella
            # stima, e ricalcolarla qui su testo post-LLM disallinea cost_est
            # da charged nell'audit JSONL (artefatto delta_pct/margin).
            if (gemini_tts is not None and _is_gemini_voice(voice)
                    and not job.get("gemini_estimate")):
                try:
                    _ui_lang_autogen = (job.get("opt_lang") or "").lower()
                    _lang_autogen = (_ui_lang_autogen
                                     or _norm_lang(getattr(info, "language", ""))
                                     or "it")
                    _est_autogen = _tts_engines.estimate("gemini", 
                        info.chapters, voice,
                        language=_lang_autogen, rate_pct=rate,
                        **text_reflow.paren_strip_flags(job),
                    )
                    job["gemini_estimate"] = _est_autogen
                except Exception as _e_est_ag:
                    print(f"[{job_id}] auto-gen gemini_estimate persist failed (non-fatal): {_e_est_ag}")

            # Idem per i motori a chunk diretto (Speechify, Pocket): popola
            # `<motore>_estimate` cosi' l'audit TTS (_write_direct_audit) ha i
            # campi *_est anche sui job free-threshold, dove /api/optimize non
            # ha lockato una stima. Come per Gemini: non sovrascrivere lo
            # snapshot pre-LLM salvato in /api/optimize (combined_optimize_autogen),
            # su cui e` stato lockato payment["total_eur"].
            _direct_ag = _engine_for_voice(voice)
            _eng_ag = _tts_engines.ENGINES.get(_direct_ag)
            if (_direct_ag in _tts_engines.DIRECT and _eng_ag.is_available()
                    and not job.get(_eng_ag.estimate_key)):
                try:
                    job[_eng_ag.estimate_key] = _tts_engines.estimate(
                        _direct_ag, info.chapters,
                        language=((job.get("opt_lang") or "").lower()
                                  or _norm_lang(getattr(info, "language", ""))
                                  or "en"),
                        **text_reflow.paren_strip_flags(job),
                    )
                except Exception as _e_est_ag:
                    print(f"[{job_id}] auto-gen {_eng_ag.estimate_key} persist failed "
                          f"(non-fatal): {_e_est_ag}")

            # Idem per VoxCPM: senza questa stima l'audit (_write_voxcpm_audit)
            # e il rilevatore di margine lavoravano con *_est = 0 sui job
            # auto-gen, e il tetto gratuito non aveva un listino da confrontare.
            if (_is_voxcpm_voice(voice) and _tts_engines.ENGINES["voxcpm"].is_available(voice)
                    and not job.get("voxcpm_estimate")):
                try:
                    job["voxcpm_estimate"] = _tts_engines.estimate("voxcpm",
                        info.chapters, voice,
                        language=((job.get("opt_lang") or "").lower()
                                  or _norm_lang(getattr(info, "language", ""))
                                  or "it"),
                        **text_reflow.paren_strip_flags(job),
                    )
                except Exception as _e_est_vox_ag:
                    print(f"[{job_id}] auto-gen voxcpm_estimate persist failed (non-fatal): {_e_est_vox_ag}")

            # Tracking nell'Activity Log: il flusso auto-gen bypassa
            # /api/generate (dove l'evento GENERATE viene scritto con voice),
            # quindi la voce non comparirebbe nella UI admin. Mirroriamo qui
            # il log per allineamento.
            try:
                _log_activity(job_id, job.get("original_filename", ""), "GENERATE",
                              job.get("client_id", ""), job.get("client_ip", ""),
                              voice, job.get("browser_lang", ""),
                              epoch=job.get("gen_epoch"))
            except Exception:
                pass

            # Tetto di generazioni contemporanee anche su questo ramo.
            # /api/optimize lo verifica gia' all'ingresso, ma fra quel
            # controllo e questo punto passa tutta l'ottimizzazione LLM:
            # se nel frattempo lo slot si e' riempito si attende, non si
            # scarta un lavoro gia' fatto (e spesso pagato). Scaduta
            # l'attesa si procede comunque.
            _wait_gen_slot(job, job_id, _emit_finalization_progress)

            run_generation(job_id, info, voice, rate, single_file,
                           output_format=output_format,
                           podcast_base_url=podcast_base_url)
        elif job.get("email_registered"):
            # Batch mode, no auto-generate: create .abm and send email
            _emit_finalization_progress(OPT_MSG_ARCHIVE_MAKING, 0.15)
            try:
                abm_path, abm_name = _generate_optimized_abm(job_id)
                job["optimized_abm_path"] = abm_path
                job["optimized_abm_name"] = abm_name
                _emit_finalization_progress(OPT_MSG_ARCHIVE_DONE, 0.30)
            except Exception as e:
                print(f"[{job_id}] Failed to generate .abm: {e}")
                _emit_finalization_progress(OPT_MSG_ARCHIVE_UNAVAILABLE, 0.30)
            _emit_finalization_progress(OPT_MSG_EMAIL_SENDING, 0.70)
            try:
                _send_optimization_email(job_id)
                _emit_finalization_progress(OPT_MSG_EMAIL_SENT, 1.0)
            except Exception as e:
                print(f"[{job_id}] Optimization email error: {e}")
                _emit_finalization_progress(OPT_MSG_DONE_EMAIL_ERROR, 1.0)
            # Optimize-only batch: il lavoro pagato è finito qui. Chiudi il
            # descrittore anche se l'email non è partita, altrimenti il job
            # risulta orfano ai riavvii successivi e finisce in rimborso.
            try:
                pending_jobs.finalize(job_id)
            except Exception as _e_fin:
                print(f"[{job_id}] pending_jobs.finalize (OPT_COMPLETE) failed "
                      f"(non-fatal): {_e_fin}", flush=True)
            _set_job_status(job, "optimized")
        else:
            # Interactive mode: just mark as optimized
            _emit_finalization_progress(OPT_MSG_DONE, 1.0)
            _set_job_status(job, "optimized")
            job["last_poll"] = time.time()

    except _CancelledError:
        # Revert to analyzed so cleanup doesn't nuke the job — user can retry
        _set_job_status(job, "analyzed")
        job["opt_progress_message"] = OPT_MSG_CANCELLED
        print(f"[{job_id}] LLM optimization cancelled")
        _log_activity(job_id, job.get("original_filename", ""), "OPT_CANCEL",
                      job.get("client_id", ""), job.get("client_ip", ""),
                      "", job.get("browser_lang", ""))
        _refund_job_payment(job_id, job, "cancel")
        _mark_pending_failed(job_id, "optimization cancelled, refunded")
        _write_optimization_audit(
            job_id, job, language=lang, chars_total=total_chars,
            outcome="cancelled_refunded")
    except Exception as e:
        _set_job_status(job, "error")
        job["error"] = f"LLM optimization error: {e}"
        import traceback
        traceback.print_exc()
        _refund_job_payment(job_id, job, "error")
        # Senza questo il descrittore resta "running" e il recovery al
        # riavvio rilancia ottimizzazione + generazione di un job gia'
        # rimborsato (yKsP1JQaXgYY2RzxsBKjEw, 2026-10-01).
        _mark_pending_failed(job_id, "optimization failed, refunded")
        try:
            _send_optimization_failed_email(job_id, job)
        except Exception as _e_fail_mail:
            print(f"[{job_id}] optimization-failed email (non-fatal): "
                  f"{_e_fail_mail}", flush=True)
        _write_optimization_audit(
            job_id, job, language=lang, chars_total=total_chars,
            outcome="failed_refunded")


# ---------------------------------------------------------------------------
# run_translation — background thread traduzione LLM
# ---------------------------------------------------------------------------
# NOTA DESIGN: il recovery al boot non puo' riprendere una traduzione a meta'
# (nessun snapshot per-chunk) e riavviarla rischierebbe di ri-eseguire job gia'
# rimborsati (classe incidente B1). Quindi la traduzione non e' recuperabile.
# Un errore nel thread passa dall'except (refund + mark_failed); un restart
# invece uccide il thread senza except: per questo /api/translate registra un
# descrittore di fase "translate" quando c'e' un pagamento, e il recovery lo
# chiude con rimborso senza rilanciarlo (incidente ikTsMP5GoVKELM3hgU5_1A).

def run_translation(job_id):
    """Background thread: traduce i capitoli selezionati via LLM e scrive
    il file di output (abm/epub/txt). Parametri in job["tr_params"].
    Pattern speculare a run_optimization (heartbeat, refund, batch email).
    """
    job = _jobs.get(job_id)
    if not job:
        return
    # Vedi run_generation: se il job era terminale i testi sono su disco.
    rehydrate_job_texts(job_id, job)
    p = job.get("tr_params") or {}
    source = p.get("source_lang", "")
    target = p.get("target_lang", "")
    optimize = bool(p.get("optimize"))
    out_format = p.get("output_format", "abm")
    out_name = p.get("output_name") or "translated"
    info = job.get("info")
    start_time = time.time()

    sel = p.get("selected_chapters") or [ch.index for ch in info.chapters]
    sel = set(sel)
    chapters = [{"index": ch.index, "title": ch.title, "text": ch.text}
                for ch in info.chapters if ch.index in sel]
    total_chars = sum(len(c["text"]) for c in chapters)

    job["last_poll"] = time.time()  # reset heartbeat all'avvio del thread
    job["tr_progress_current"] = 0
    job["tr_progress_total"] = len(chapters)
    job["tr_total_chars"] = total_chars
    job["tr_processed_chars"] = 0
    job["tr_streamed_chars"] = 0
    job["tr_elapsed_seconds"] = 0
    job["tr_progress_message"] = "Starting translation..."

    def _log(msg):
        print(f"[{job_id}] {msg}", flush=True)

    def _cancelled():
        if job.get("tr_cancelled"):
            return True
        if not job.get("email_registered"):
            last_poll = job.get("last_poll", start_time)
            if time.time() - last_poll > LLM_HEARTBEAT_TIMEOUT_SEC:
                return True
        return False

    usage = translation_core.UsageTracker()
    fb_usage = translation_core.UsageTracker()
    backend = ""
    model = ""
    try:
        if _cancelled():
            raise translation_core.TranslationCancelled("cancelled at start")
        provider = translation_core.resolve_provider()
        backend, model = provider.backend, provider.model
        # Letti da /api/admin/audit-translations: prima restavano variabili
        # locali e l'audit admin mostrava backend e modello vuoti (M2).
        job["tr_backend"] = backend
        job["tr_model"] = model
        _log(f"translation start {source}->{target} fmt={out_format} "
             f"opt={optimize} backend={backend} model={model} "
             f"chapters={len(chapters)} chars={total_chars}")
        system_prompt = translation_core.build_system_prompt(
            source, target, optimize)

        # Ripiego (ABM_TRANSLATE_FALLBACK_*) per i chunk che il primario
        # blocca per il contenuto (filtro recitation/safety di Vertex su libri
        # editi famosi: incidente 2026-10-05, job pagati rimborsati dopo pochi
        # capitoli) o che fallisce dopo tutti i retry (provider giu', 429/5xx
        # persistenti). Dopo `sticky_after` chunk persi dal primario il resto
        # del libro va diretto al ripiego: ogni nuovo tentativo sul primario
        # e' tempo perso.
        fb = None
        fb_tried = False
        sticky_after = translation_core.fallback_sticky_after()

        def _fallback():
            nonlocal fb, fb_tried
            if not fb_tried:
                fb_tried = True
                fb = translation_core.resolve_fallback(provider, log=_log)
                if fb is not None:
                    job["tr_fallback_model"] = fb.model
            return fb

        def _sticky():
            persi = (job.get("tr_blocked_chunks", 0)
                     + job.get("tr_primary_failed_chunks", 0))
            return sticky_after > 0 and fb is not None and persi >= sticky_after

        out_chapters = []
        for i, ch in enumerate(chapters):
            if _cancelled():
                raise translation_core.TranslationCancelled("cancelled")
            job["tr_progress_current"] = i
            job["tr_current_chapter"] = ch["title"]
            job["tr_current_chapter_num"] = i + 1
            job["tr_elapsed_seconds"] = round(time.time() - start_time)
            job["tr_progress_message"] = f"Translating chapter {i + 1}/{len(chapters)}"
            chunks = translation_core.split_text_into_chunks(
                ch["text"], translation_core.chunk_chars())
            parts = []
            done_in_chapter = 0
            for ci, chunk in enumerate(chunks):
                base = done_in_chapter

                def _pcb(n, _base=base):
                    job["tr_streamed_chars"] = job["tr_processed_chars"] + _base + n

                def _traduci_fallback(_label):
                    job["tr_fallback_chunks"] = job.get("tr_fallback_chunks", 0) + 1
                    return translation_core.call_llm(
                        fb, system_prompt, chunk, usage=fb_usage, label=_label,
                        progress_cb=_pcb, cancel_cb=_cancelled, log=_log)

                def _traduci():
                    label = f"[cap {i + 1}]"
                    if _sticky():
                        return _traduci_fallback(label)
                    try:
                        return translation_core.call_llm(
                            provider, system_prompt, chunk, usage=usage, label=label,
                            progress_cb=_pcb, cancel_cb=_cancelled, log=_log)
                    except translation_core.TranslationCancelled:
                        raise
                    except translation_core.TranslationContentBlocked as e:
                        job["tr_blocked_chunks"] = job.get("tr_blocked_chunks", 0) + 1
                        motivo = f"bloccato dal modello primario ({e.finish_reason})"
                        errore = e
                    except translation_core.TranslationError as e:
                        job["tr_primary_failed_chunks"] = (
                            job.get("tr_primary_failed_chunks", 0) + 1)
                        motivo = f"fallito sul modello primario ({e})"
                        errore = e
                    if _fallback() is None:
                        raise errore
                    _log(f"{label} {motivo}: ripiego su {fb.model}"
                         + (" per il resto del libro" if _sticky() else ""))
                    return _traduci_fallback(label)

                out = _traduci()
                # Campione: solo il primo chunk del capitolo. Un modello che
                # ricopia il sorgente invece di tradurlo lo fa dall'inizio, e
                # qui il controllo costa un giudizio per capitolo invece che
                # per pagina. Un solo ritentativo: se il secondo giro non
                # convince si consegna comunque, contato in tr_suspect_chunks
                # — meglio un capitolo dubbio che un libro pagato e perso.
                if ci == 0:
                    etichetta = f"cap {i + 1}"
                    motivo = translation_judge.check(
                        chunk, out, source, target, job_id=job_id,
                        chapter=etichetta)
                    if motivo:
                        _log(f"traduzione sospetta ({motivo}) su {etichetta}: "
                             f"ritento il primo chunk")
                        job["tr_suspect_chunks"] = job.get("tr_suspect_chunks", 0) + 1
                        secondo = _traduci()
                        if not translation_judge.check(
                                chunk, secondo, source, target, job_id=job_id,
                                chapter=etichetta, attempt=2):
                            job["tr_suspect_chunks"] -= 1
                        out = secondo
                parts.append(out)
                done_in_chapter += len(chunk)
            out_chapters.append({
                "index": ch["index"],
                "title": ch["title"],
                "text": "\n\n".join(parts),
            })
            job["tr_processed_chars"] += len(ch["text"])
            job["tr_usage"] = usage.report()

        job["tr_progress_message"] = "Translating chapter titles..."
        titles = [c["title"] for c in out_chapters]
        book_title = (getattr(info, "title", "") or "").strip()
        if book_title:
            # Il titolo del libro viaggia nello stesso batch dei titoli
            # capitoli: un elemento in piu', zero chiamate LLM extra
            # (spec 2026-06-06-translated-title-filename).
            titles.append(book_title)
        translated_titles = translation_core.translate_titles(
            fb if _sticky() else provider, titles, source, target,
            usage=fb_usage if _sticky() else usage, log=_log)
        translated_title = ""
        if book_title:
            translated_title = (translated_titles[-1] or "").strip() or book_title
            translated_titles = translated_titles[:len(out_chapters)]
        for c, t in zip(out_chapters, translated_titles):
            c["title"] = (t or "").strip() or c["title"]

        # Scrittura output nella job dir (pattern output_<epoch> esistente)
        out_dir = Path(_upload_dir) / job_id / f"output_{int(start_time)}"
        out_dir.mkdir(parents=True, exist_ok=True)
        # truncate_filename: _safe_filename di translation_core non tronca, e
        # [:80] conta caratteri -> un titolo CJK/emoji supererebbe i 255 byte.
        safe = truncate_filename(
            translation_core._safe_filename(out_name)[:80]) or "translated"
        filename = f"{safe}.{out_format}"
        out_path = out_dir / filename
        manifest_src = {
            "title": translated_title or (getattr(info, "title", "") or ""),
            "author": getattr(info, "author", "") or "",
            "original_filename": job.get("original_filename", ""),
        }
        cover = _job_cover_bytes(job_id, job)
        translation_core.writer_for_format(out_format)(
            out_path, manifest_src, out_chapters, cover,
            source, target, optimize)

        job["translated_path"] = str(out_path)
        job["translated_name"] = filename
        job["translated_chapters"] = out_chapters
        job["translated_lang"] = target
        job["translated_optimized"] = optimize
        job["translated_title"] = translated_title
        job["tr_progress_current"] = len(chapters)
        job["tr_progress_message"] = "Translation complete"
        r = usage.report()
        _log(f"translation done: {filename} | token in={r['prompt_tokens']} "
             f"out={r['completion_tokens']} est={r['estimated']}")

        if job.get("email_registered"):
            try:
                _send_translation_email(job_id)
            except Exception as e:
                _log(f"translation email error (non-fatal): {e}")
        _write_translation_audit(
            job_id, job, backend=backend, model=model,
            source_lang=source, target_lang=target, optimize=optimize,
            chars_total=total_chars, usage_report=usage.report(),
            fallback_usage_report=fb_usage.report(),
            outcome="completed")
        _set_job_status(job, "translated")
        # Istante di completamento: lo consuma la retention del cleanup loop
        # (ramo status == "translated"), come opt_completed_at per l'ottimizzato.
        job["translated_at"] = time.time()
        # Marker di completamento durevole per /admin/log-activity: senza
        # questo evento una traduzione conclusa resta indistinguibile da una
        # cancellata dopo che il job lascia la memoria (es. restart server).
        # Nel campo `voice` (libero) viaggiano lingue e flag ottimizzazione AI.
        _log_activity(job_id, job.get("original_filename", ""), "TR_COMPLETE",
                      job.get("client_id", ""), job.get("client_ip", ""),
                      f"{source}>{target}" + (" +AI" if optimize else ""),
                      job.get("browser_lang", ""))
        # Chiude il descrittore di recupero della traduzione pagata (solo se e'
        # ancora di fase translate: non toccare quello di una generazione).
        try:
            pending_jobs.finalize_phase(job_id, "translate")
        except Exception as _e:
            _log(f"pending_jobs.finalize_phase (translate) failed (non-fatal): {_e}")

        # Offload cold (best-effort, come per gli output audio).
        # Il marker .generation_complete va scritto PRIMA dello spawn: il writer
        # ha gia' chiuso il file, ma senza marker il guard F1 di
        # _offload_to_cloud vede l'mtime fresco (< _OFFLOAD_QUIET_SEC) e salta
        # l'upload — e il pass di reconcile non recuperava (stato "translated").
        # Risultato osservato in prod: traduzioni mai copiate su cold storage.
        try:
            storage_tiering.mark_generation_complete(out_dir, time.time())
        except Exception as _e:
            _log(f"translation mark_generation_complete failed (non-fatal): {_e}")
        try:
            _spawn_cloud_offload(job_id, str(out_dir))
        except Exception as _e:
            _log(f"translation offload spawn failed (non-fatal): {_e}")

    except translation_core.TranslationCancelled:
        # IMPORTANTE (race riavvio): il gate di /api/translate riapre quando
        # status torna "analyzed". Se lo impostassimo qui all'inizio, l'utente
        # potrebbe riavviare la traduzione mentre questo handler ha ancora
        # scritture pendenti (tr_cancelled=True, refund): il nuovo thread
        # partirebbe e questa riga `tr_cancelled=True` lo ri-cancellerebbe,
        # lasciando il pannello bloccato su "annullato" e senza bottone di
        # download al completamento. Quindi facciamo PRIMA tutto il cleanup e
        # apriamo il gate (status="analyzed") SOLO come ultima istruzione.
        job["tr_progress_message"] = "Translation cancelled"
        job["tr_cancelled"] = True
        _log_activity(job_id, job.get("original_filename", ""), "TR_CANCEL",
                      job.get("client_id", ""), job.get("client_ip", ""),
                      "", job.get("browser_lang", ""))
        _refund_job_payment(job_id, job, "cancel")
        _mark_pending_failed(job_id, "translation cancelled, refunded")
        _write_translation_audit(
            job_id, job, backend=backend, model=model,
            source_lang=source, target_lang=target, optimize=optimize,
            chars_total=total_chars, usage_report=usage.report(),
            fallback_usage_report=fb_usage.report(),
            outcome="cancelled_refunded")
        _set_job_status(job, "analyzed")  # consenti retry (gate riaperto per ultimo)
    except Exception as e:
        _set_job_status(job, "error")
        job["error"] = f"Translation error: {e}"
        job["tr_progress_message"] = f"Translation error: {e}"
        _log(f"translation FAILED: {type(e).__name__}: {e}")
        _refund_job_payment(job_id, job, "error")
        _mark_pending_failed(job_id, "translation failed, refunded")
        _write_translation_audit(
            job_id, job, backend=backend, model=model,
            source_lang=source, target_lang=target, optimize=optimize,
            chars_total=total_chars, usage_report=usage.report(),
            fallback_usage_report=fb_usage.report(),
            outcome="failed_refunded")


# i18n email traduzione completata. Stessa struttura chiavi di _opt_email_i18n
# (subject/heading/body/btn/warn/footer); i placeholder {book_title}/{retention_h}
# sono interpolati a runtime in _send_translation_email.
def _tr_email_texts(book_title, retention_h):
    # Il titolo viene dai metadati del file caricato: nell'HTML va escapato,
    # nel subject (testo) resta com'e' (S5, 2026-10-12).
    title_html = _htmlesc.escape(str(book_title or ""))
    return {
        "it": {
            "subject": f"\U0001F4D6 La tua traduzione è pronta — {book_title}",
            "heading": "&#x1F4D6; La tua traduzione &egrave; pronta!",
            "body": f"La traduzione di <strong>{title_html}</strong> &egrave; completata!",
            "btn": "&#x2B07;&#xFE0F; Scarica la traduzione",
            "warn": f"&#x23F0; Il link scade tra {retention_h} ore.",
            "footer": "Questa email &egrave; stata generata automaticamente da Audiobook Maker.",
        },
        "en": {
            "subject": f"\U0001F4D6 Your translation is ready — {book_title}",
            "heading": "&#x1F4D6; Your translation is ready!",
            "body": f"The translation of <strong>{title_html}</strong> is complete!",
            "btn": "&#x2B07;&#xFE0F; Download your translation",
            "warn": f"&#x23F0; The link expires in {retention_h} hours.",
            "footer": "This email was automatically generated by Audiobook Maker.",
        },
        "fr": {
            "subject": f"\U0001F4D6 Votre traduction est prête — {book_title}",
            "heading": "&#x1F4D6; Votre traduction est pr&ecirc;te !",
            "body": f"La traduction de <strong>{title_html}</strong> est termin&eacute;e !",
            "btn": "&#x2B07;&#xFE0F; T&eacute;l&eacute;charger la traduction",
            "warn": f"&#x23F0; Le lien expire dans {retention_h} heures.",
            "footer": "Cet email a &eacute;t&eacute; g&eacute;n&eacute;r&eacute; automatiquement par Audiobook Maker.",
        },
        "es": {
            "subject": f"\U0001F4D6 Tu traducción está lista — {book_title}",
            "heading": "&#x1F4D6; &iexcl;Tu traducci&oacute;n est&aacute; lista!",
            "body": f"&iexcl;La traducci&oacute;n de <strong>{title_html}</strong> se ha completado!",
            "btn": "&#x2B07;&#xFE0F; Descargar la traducci&oacute;n",
            "warn": f"&#x23F0; El enlace caduca en {retention_h} horas.",
            "footer": "Este email fue generado autom&aacute;ticamente por Audiobook Maker.",
        },
        "de": {
            "subject": f"\U0001F4D6 Deine Übersetzung ist fertig — {book_title}",
            "heading": "&#x1F4D6; Deine &Uuml;bersetzung ist fertig!",
            "body": f"Die &Uuml;bersetzung von <strong>{title_html}</strong> ist abgeschlossen!",
            "btn": "&#x2B07;&#xFE0F; &Uuml;bersetzung herunterladen",
            "warn": f"&#x23F0; Der Link l&auml;uft in {retention_h} Stunden ab.",
            "footer": "Diese E-Mail wurde automatisch von Audiobook Maker generiert.",
        },
        "pt": {
            "subject": f"\U0001F4D6 Sua tradução está pronta — {book_title}",
            "heading": "&#x1F4D6; Sua tradu&ccedil;&atilde;o est&aacute; pronta!",
            "body": f"A tradu&ccedil;&atilde;o de <strong>{title_html}</strong> foi conclu&iacute;da!",
            "btn": "&#x2B07;&#xFE0F; Baixar a tradu&ccedil;&atilde;o",
            "warn": f"&#x23F0; O link expira em {retention_h} horas.",
            "footer": "Este e-mail foi gerado automaticamente pelo Audiobook Maker.",
        },
        "zh": {
            "subject": f"\U0001F4D6 您的翻译已就绪 — {book_title}",
            "heading": "&#x1F4D6; 您的翻译已就绪！",
            "body": f"<strong>{title_html}</strong> 的翻译已完成！",
            "btn": "&#x2B07;&#xFE0F; 下载翻译",
            "warn": f"&#x23F0; 链接将在{retention_h}小时后过期。",
            "footer": "此邮件由 Audiobook Maker 自动生成。",
        },
    }


def _send_translation_email(job_id):
    """Send email with translated-file download link when translation completes.
    Clone di _send_optimization_email con token/i18n dedicati alla traduzione."""
    job = _jobs.get(job_id)
    if not job or not job.get("notify_email"):
        return
    _ret_sec_job = _retention_for_job(job)
    retention_h = _ret_sec_job // 3600
    email = job["notify_email"]
    info = job.get("info")
    book_title = info.title if info else "Audiobook"
    lang = job.get("notify_lang", "en")

    token = str(uuid.uuid4())
    _download_tokens[token] = {
        "job_id": job_id,
        "created_at": time.time(),
        "download_type": "translated",
        "book_title": book_title,
        "translated_path": job.get("translated_path", ""),
        "translated_name": job.get("translated_name", ""),
        "original_filename": job.get("original_filename", ""),
        "lang": lang,
        "output_format": job.get("tr_params", {}).get("output_format", ""),
        "ai_optimized": bool(job.get("translated_optimized")),
        "is_gemini": False,
        "client_id": job.get("client_id", ""),
    }
    _save_tokens()
    _account_notify_token(job_id, token)
    job["email_token"] = token
    _sent_at = time.time()
    job["email_sent_at"] = _sent_at
    if _write_email_marker is not None:
        try:
            _write_email_marker(_upload_dir / job_id, _sent_at, is_gemini=False)
        except Exception as e:
            print(f"[{job_id}] email-marker write failed: {e}", flush=True)

    dl_url = f"{BASE_URL}/dl/{token}" if BASE_URL else f"/dl/{token}"

    _tr_email_i18n = _tr_email_texts(book_title, retention_h)
    t = _i18n_pick(_tr_email_i18n, lang, merge=False)
    subject = t["subject"]
    html_body = _email_html_body(t, dl_url)
    success = email_service._send_email(email, subject, html_body)
    if success:
        _log_activity(job_id, job.get("original_filename", ""), "TR_EMAIL_SENT",
                      job.get("client_id", ""), job.get("client_ip", ""),
                      "", job.get("browser_lang", ""))
    else:
        _log_activity(job_id, job.get("original_filename", ""), "TR_EMAIL_FAILED",
                      job.get("client_id", ""), job.get("client_ip", ""),
                      "", job.get("browser_lang", ""))


def _engine_for_voice(voice):
    """Sceglie il motore TTS dal voice ID.

    Prefissi:
      - "voxcpm:..."    -> VoxCPM2 su RunPod (PCM native, job per capitolo)
      - "speechify:..." -> Speechify Simba 3.5 (PCM native)
      - "pocket:..."    -> Pocket TTS sul worker VPS (PCM 24 kHz)
      - "fish:..."      -> Fish Audio S3 Pro (PCM 44,1 kHz)
      - "gemini:..."  -> Gemini TTS (PCM native)
      - altrimenti    -> Microsoft Edge TTS (MP3, default)
    """
    return _tts_engines.engine_for_voice(voice)


def _ranking_point_allowed(voice):
    """Le voci personali (voxcpm:mine:) non entrano nella classifica d'uso:
    e' una voce campione di un solo utente, non una voce del catalogo."""
    return _is_voxcpm_voice(voice) and not _is_cloned_voice(voice)


def _pcm_sample_rate(job, engine):
    """Sample rate del flusso PCM in corso col motore `engine`: unica fonte di
    verita', usata sia per il calcolo delle durate sia per generare il silenzio
    fra i capitoli (prima i due punti divergevano, ed e' cosi' che il silenzio
    VoxCPM usciva a 24 kHz invece che nativo 48 kHz, dimezzando la pausa).

    Speechify: nativo 48000, ma il valore vero arriva dal primo chunk
    sintetizzato (job['speechify_sample_rate']); prima che la pre-sintesi lo
    scriva, 48000 e' comunque la stima giusta. VoxCPM: nativo 48000, fisso.
    Gemini e Pocket: 24000, come Edge e lo standard del resto della pipeline."""
    eng = _tts_engines.ENGINES.get(engine)
    return eng.sample_rate(job) if eng else 24000


def _voxcpm_chapter_groups(plan, reusable):
    """I chunk del piano raggruppati per capitolo, in ordine.

    Ritorna `[((chapter_index, parte), [indice_chunk, ...]), ...]`, saltando
    i gruppi i cui chunk sono TUTTI riusabili da un tentativo precedente. Un
    capitolo lungo si divide in segmenti (`chunk_reuse.voxcpm_segments`), un
    job ciascuno: `parte` e' 0 per i capitoli interi e per il primo segmento.

    Il riuso e' per gruppo e non per chunk perche' l'unita' di lavoro e' il
    job (§7.3): rigenerare un solo chunk costerebbe comunque il job intero, e
    il PCM che torna non e' ricucibile a pezzi.
    """
    return [((ci, parte), indici)
            for ci, parte, indici in chunk_reuse.voxcpm_segments(plan)
            if not set(indici) <= set(reusable)]


def _voxcpm_chiave(job_id, gid):
    """La chiave R2 del job del gruppo `gid` = (capitolo, parte). Il primo
    segmento tiene il nome di sempre, gli altri un suffisso."""
    ci, parte = gid
    coda = f"_p{parte:02d}" if parte else ""
    return f"voxcpm/{job_id}/ch{ci:06d}{coda}.pcm"


def _voxcpm_lotto_chars():
    """Tetto di caratteri per un job che porta piu' capitoli. 0 = spento.

    Ogni job RunPod paga un costo fisso (accensione del job, voce, verifica)
    che su un capitolo da mille caratteri vale piu' della sintesi. Il
    27/09/2026 un libro da 402 capitoli di ~980 caratteri e' costato 3,88
    $/Mchar contro 0,9-1,7 dei libri normali. Sotto questo tetto i capitoli
    consecutivi viaggiano insieme; un capitolo piu' lungo va da solo, come
    prima.
    """
    try:
        return max(0, _env_int("ABM_VOXCPM_BATCH_CHARS", 12000))
    except (TypeError, ValueError):
        return 12000


def _voxcpm_lotti(gruppi, plan, tetto):
    """I gruppi-capitolo impacchettati in lotti consecutivi da <= `tetto`.

    Ritorna `[[(ci, indici), ...], ...]`. Con `tetto` 0 ogni capitolo e' un
    lotto a se' (il comportamento di prima). Consecutivi e non a incastro:
    l'ordine dei capitoli dentro un job e' quello del libro, e un lotto che
    fallisce perde capitoli vicini, non sparsi.
    """
    lotti, corrente, somma = [], [], 0
    for gruppo in gruppi:
        n = sum(len(plan[i]["text"]) for i in gruppo[1])
        if corrente and (not tetto or somma + n > tetto):
            lotti.append(corrente)
            corrente, somma = [], 0
        corrente.append(gruppo)
        somma += n
    if corrente:
        lotti.append(corrente)
    return lotti


class _LottoNonDivisibile(Exception):
    """Il PCM di un lotto non si puo' ritagliare nei suoi capitoli."""


def _voxcpm_ritaglia_lotto(lotto, stats, sorgente, work_dir):
    """Divide il PCM di un lotto nei file-parte dei suoi capitoli.

    Ritorna `[(ci, indici, stats_capitolo), ...]` nell'ordine del lotto. Le
    misure del job (GPU, caratteri, fatture) restano tutte sul primo
    capitolo: il job e' uno, e sommarle due volte gonfierebbe il costo. Le
    code tagliate vanno invece al capitolo a cui appartengono, con indice e
    `inizio_s` riportati al suo inizio.

    Solleva `_LottoNonDivisibile` se `chunk_samples` manca o non torna coi
    byte ricevuti: un taglio a occhio sposterebbe i marcatori M4B.
    """
    campioni = stats.get("chunk_samples") or []
    n_chunk = sum(len(indici) for _, indici in lotto)
    if len(campioni) != n_chunk:
        raise _LottoNonDivisibile(
            f"{len(campioni)} lunghezze di chunk per {n_chunk} chunk")
    dimensione = os.path.getsize(sorgente)
    if sum(campioni) * 2 != dimensione:
        raise _LottoNonDivisibile(
            f"{sum(campioni)} campioni non tornano con {dimensione} byte")
    sr = int(stats.get("sample_rate") or 48000)

    # Dove comincia ogni capitolo, in chunk e in campioni.
    confini, k, s = [], 0, 0
    for ci, indici in lotto:
        n = len(indici)
        confini.append((k, n, s, sum(campioni[k:k + n])))
        k += n
        s += confini[-1][3]

    dettaglio = [[] for _ in lotto]
    for riga in stats.get("code_tagliate_dettaglio") or []:
        try:
            idx = int(riga.get("chunk"))
        except (TypeError, ValueError):
            continue
        for posto, (k0, n, s0, _) in enumerate(confini):
            if k0 <= idx < k0 + n:
                riga = dict(riga)
                riga["chunk"] = idx - k0
                if riga.get("inizio_s") is not None:
                    riga["inizio_s"] = round(
                        float(riga["inizio_s"]) - s0 / float(sr), 2)
                dettaglio[posto].append(riga)
                break

    fuori = []
    with open(sorgente, "rb") as src:
        for posto, ((ci, indici), (_, _, s0, lung)) in enumerate(
                zip(lotto, confini)):
            dest = chunk_reuse.chunk_path(work_dir, indici[0], "pcm")
            tmp = str(dest) + ".part"
            src.seek(s0 * 2)
            resto = lung * 2
            with open(tmp, "wb") as out:
                while resto:
                    blocco = src.read(min(resto, 1 << 20))
                    if not blocco:
                        raise _LottoNonDivisibile("PCM del lotto corto")
                    out.write(blocco)
                    resto -= len(blocco)
            os.replace(tmp, dest)
            if posto == 0:
                st = dict(stats)
            else:
                st = {"sample_rate": sr, "chars": 0, "audio_seconds": 0.0,
                      "tts_seconds": 0.0, "jobs": 0, "redone": 0,
                      "bounced": 0, "failed_chunks": 0, "code_tagliate": 0,
                      "runpod": []}
            st["code_tagliate_dettaglio"] = dettaglio[posto]
            st["bytes"] = lung * 2
            st["chunk_samples"] = campioni[confini[posto][0]:
                                           confini[posto][0] + confini[posto][1]]
            fuori.append((ci, indici, st))
    return fuori


def _voxcpm_batch(lotti, plan, voice, passo, work_dir, job_id, cancelled, job,
                  on_counts=None):
    """I lotti del libro in un batch RunPod. Ritorna `{primo_chunk: risultati}`.

    I risultati hanno la forma di quelli di `_uno` in `_voxcpm_pre_pass`
    (`[(ci, indici, stats), ...]`, i lotti di piu' capitoli gia' ritagliati),
    cosi' il giro dei lotti li accumula come gli altri. I lotti che il batch
    non consegna non compaiono e li rifa' `/run`; la GPU che hanno speso
    entra comunque nel conto del job. L'id del batch si persiste nel job e nel
    descrittore appena esiste: dopo un riavvio si riprende quel batch invece di
    pagarne un altro.

    Prima del batch il libro prende un posto fra i batch attivi dell'endpoint
    (`voxcpm_batch_queue`), in ordine di arrivo; un batch ripreso entra
    subito. Ingresso in coda e creazione del batch si persistono con l'id:
    dopo un riavvio l'ordine della coda e il tetto `batch_timeout_s` contano
    dai tempi veri. A batch chiuso (consegnato, annullato o inutilizzabile) i
    tre campi si azzerano: una rigenerazione dello stesso job deve fare la sua
    coda e il suo batch, non riprendere quello vecchio.

    Durante l'attesa `job["book_queue"]` dice dove sta il libro: `queued` con
    la posizione mentre aspetta il posto, `batch` con i lotti finiti mentre
    gira su RunPod. Il messaggio e' `BOOK_QUEUED_MSG`, tradotto dalla SPA.
    `on_counts(finiti, totali)` riceve gli stessi conti a ogni lettura dello
    stato del batch: e' la barra di `_voxcpm_pre_pass`.

    I lotti si raccolgono solo a batch chiuso, e fino ad allora
    `job["voxcpm_actual"]` resta vuoto: la riga in corso dell'audit TTS
    mostrerebbe costo zero e margine pieno per ore. Durante il batch
    `job["voxcpm_batch_live"]["chars"]` stima i caratteri fatti come quota
    delle richieste chiuse; il campo sparisce a batch chiuso, quando
    subentrano le misure vere.
    """
    items = []
    for lotto in lotti:
        tutti = [i for _, indici in lotto for i in indici]
        dest = (chunk_reuse.chunk_path(work_dir, tutti[0], "pcm") if len(lotto) == 1
                else work_dir / f"lotto_{tutti[0]:06d}.pcm")
        items.append({"chunks": [plan[i]["text"] for i in tutti], "dest": str(dest),
                      "key": _voxcpm_chiave(job_id, lotto[0][0])})
    caratteri_batch = sum(len(c) for it in items for c in it["chunks"])
    stato = job if job is not None else {}

    def _salva(campi):
        stato.update(campi)
        if job is None:
            return
        try:
            pending_jobs.patch(job_id, campi)
        except Exception as _e:
            print(f"[{job_id}] pending_jobs.patch ({', '.join(campi)}) failed "
                  f"(non-fatal): {_e}", flush=True)

    batch_id = stato.get("voxcpm_batch_id")
    if not stato.get("voxcpm_batch_queued_at"):
        _salva({"voxcpm_batch_queued_at": time.time()})
    tipica = voxcpm_batch_queue.typical_duration_s()

    def _in_coda(pos, attivi, tetto):
        if job is None:
            return
        turni = (pos + tetto - 1) // tetto
        _note_book_queue(job, {
            "state": "queued", "position": pos - 1,
            "wait_s": round(tipica * turni) if tipica else None,
            "eta_s": round(tipica * (turni + 1)) if tipica else None})
        print(f"[{job_id}] VoxCPM: batch in coda di ammissione (posizione {pos}, "
              f"{attivi}/{tetto} attivi)", flush=True)

    def _salva_id(nuovo_id):
        print(f"[{job_id}] VoxCPM: batch {nuovo_id} con {len(items)} lotti", flush=True)
        _salva({"voxcpm_batch_id": nuovo_id, "voxcpm_batch_created_at": time.time()})

    def _conta(finiti, totali):
        if job is None:
            return
        trascorsi = time.time() - float(stato.get("voxcpm_batch_created_at") or time.time())
        _note_book_queue(job, {
            "state": "batch", "done": finiti, "total": totali,
            "eta_s": round(max(60.0, tipica - trascorsi)) if tipica else None})
        if totali:
            # Quota per numero di richieste, come la barra: mai in calo.
            fatti = int(caratteri_batch * min(finiti, totali) / totali)
            prima = int((job.get("voxcpm_batch_live") or {}).get("chars") or 0)
            job["voxcpm_batch_live"] = {"chars": max(prima, fatti)}
        if on_counts is not None:
            on_counts(finiti, totali)

    try:
        posto = voxcpm_batch_queue.acquire(
            job_id, stato["voxcpm_batch_queued_at"], resumed=bool(batch_id),
            cancelled=cancelled, on_wait=_in_coda)
    except voxcpm_batch_queue.Annullato:
        _salva({"voxcpm_batch_queued_at": None})
        raise _CancelledError("Job cancelled") from None
    try:
        esiti, scartate = voxcpm_tts.synthesize_batch(
            items, voice, speed=passo, batch_id=batch_id,
            started_at=stato.get("voxcpm_batch_created_at") if batch_id else None,
            on_batch_id=_salva_id, cancelled=cancelled, on_counts=_conta)
        if stato.get("voxcpm_batch_created_at"):
            stato["voxcpm_batch_seconds"] = round(
                time.time() - float(stato["voxcpm_batch_created_at"]))
            voxcpm_batch_queue.record_done(
                job_id, stato["voxcpm_batch_created_at"], time.time(), len(items),
                sum(1 for e in esiti if e is not None))
    except voxcpm_tts.VoxcpmAnnullato:
        raise _CancelledError("Job cancelled") from None
    except voxcpm_tts.VoxcpmJobError as e:
        print(f"[{job_id}] VoxCPM: batch non utilizzabile ({e}): tutti i lotti via /run",
              flush=True)
        return {}
    finally:
        posto.release()
        if stato.get("voxcpm_batch_queued_at") and stato.get("voxcpm_batch_created_at"):
            stato["voxcpm_batch_queue_seconds"] = round(
                float(stato["voxcpm_batch_created_at"])
                - float(stato["voxcpm_batch_queued_at"]))
        _salva({"voxcpm_batch_id": None, "voxcpm_batch_queued_at": None,
                "voxcpm_batch_created_at": None})
        if job is not None:
            job.pop("voxcpm_batch_live", None)
            if isinstance(job.get("book_queue"), dict):
                job["book_queue"]["state"] = "active"

    fuori, persi = {}, list(scartate)
    for lotto, item, stats in zip(lotti, items, esiti):
        if stats is None:
            continue
        testa = lotto[0][1][0]
        if len(lotto) == 1:
            fuori[testa] = [(lotto[0][0], lotto[0][1], stats)]
            continue
        try:
            fuori[testa] = _voxcpm_ritaglia_lotto(lotto, stats, item["dest"], work_dir)
        except _LottoNonDivisibile as e:
            print(f"[{job_id}] VoxCPM: lotto del batch non ritagliabile ({e}): via /run",
                  flush=True)
            persi.extend(stats.get("runpod") or [])
        finally:
            try:
                os.remove(item["dest"])
            except OSError:
                pass
    if job is not None and persi:
        _va = job["voxcpm_actual"]
        _va.setdefault("runpod", []).extend(persi)
        cost_carry.write(work_dir, "voxcpm", _va)
    return fuori


# Quanto vale la sintesi VoxCPM sulla barra, rispetto all'assemblaggio: 9 a
# 1, cioe' 90% e 10%. Non e' una stima del tempo — e' un ordine di grandezza
# onesto. La sintesi e' un job GPU per capitolo (minuti); l'assemblaggio
# concatena PCM gia' su disco (secondi). Con la barra tutta sull'assemblaggio,
# come prima, l'utente vedeva 2/(N+2) fisso per l'intera generazione.
_VOXCPM_PESO_BARRA = 9


def _voxcpm_pre_pass(plan, voice, rate, work_dir, job_id, reusable,
                     cancelled=None, job=None, peso_barra=0):
    """Sintetizza il libro un capitolo per job. Ritorna {indice_chunk: esito}.

    I capitoli corti viaggiano a lotti (`_voxcpm_lotti`): un job per lotto,
    il cui PCM si ritaglia nei capitoli con i `chunk_samples` del worker.
    Dopo il ritaglio tutto procede come se ogni capitolo avesse avuto il suo
    job.

    Gemella della pre-sintesi Speechify poco piu' sotto, con un'unita' diversa:
    li' un chunk per chiamata, qui un capitolo per job (§7.3). L'assemblaggio
    sequenziale non cambia: legge i file-parte gia' scritti.

    Il worker restituisce UN PCM per job, e i confini fra i chunk non tornano
    indietro. L'audio del capitolo si scrive percio' nel file-parte del suo
    PRIMO chunk, e gli altri chunk dello stesso capitolo ricevono un file
    vuoto: `pcm_concat` li concatena in ordine e un pezzo vuoto non aggiunge
    nulla, quindi l'audio esce identico e i marcatori M4B restano allineati.
    `rate` e' il cursore del pannello: non si applica da solo ma moltiplica il
    passo della voce, e il prodotto va al worker come `speed`.

    `job`, se passato, riceve `job["voxcpm_actual"]` aggiornato capitolo per
    capitolo, DENTRO lo stesso loop che raccoglie `esiti` (non a fine
    funzione): se un capitolo successivo solleva (annullamento o ritentativi
    esauriti), le misure dei capitoli gia' completati non vanno perse. Senza
    questo, un job cancellato/fallito a meta' libro auditerebbe zero
    caratteri e zero costo, anche quando il worker ha davvero fatturato GPU.

    `peso_barra`, se non nullo, governa quanto vale un capitolo sulla barra:
    il 90% del suo peso avanza chunk per chunk, non appena il worker pubblica
    un avanzamento parziale (fase e conto chunk), e il restante 10% scatta
    tutto insieme alla consegna, quando il PCM del capitolo e' davvero su
    disco. `progress_message` si riscrive insieme al numero, sotto lo stesso
    lock, e porta in coda il conto delle frasi in volo o la fase in corso
    ("preparazione del motore vocale" mentre tutti aspettano il motore,
    "rifinitura e consegna" quando tutti hanno smesso di generare). Zero (il
    default) lascia la barra ferma: e' il comportamento per i chiamanti che
    non passano `job`.

    Raises:
        _CancelledError: annullamento richiesto.
        voxcpm_tts.VoxcpmJobError: capitolo perso a ritentativi esauriti. E'
            un fallimento del job con rimborso (§9.4), non un capitolo muto.
    """
    import concurrent.futures as _cf

    gruppi = _voxcpm_chapter_groups(plan, reusable)
    # I capitoli corti viaggiano a lotti: un job RunPod per lotto, non per
    # capitolo (vedi `_voxcpm_lotto_chars`).
    lotti = _voxcpm_lotti(gruppi, plan, _voxcpm_lotto_chars())
    # Si spegne al primo lotto che non si lascia ritagliare (worker senza
    # `chunk_samples`): i lotti successivi vanno subito a capitoli singoli
    # invece di pagare ognuno un job da buttare.
    lotti_ok = threading.Event()
    lotti_ok.set()
    esiti = {}
    if job is not None:
        # Prima del `setdefault`: il riporto si somma solo se i contatori
        # nascono adesso. Su un dict gia' in memoria sarebbe un raddoppio.
        _va_nuovo = "voxcpm_actual" not in job
        job.setdefault("voxcpm_actual", {
            "chars": 0, "audio_seconds": 0.0, "tts_seconds": 0.0,
            "jobs": 0, "redone": 0, "bounced": 0, "failed_chunks": 0,
            "code_tagliate": 0,
            # E il giudizio che il worker ha dato a ognuna di quelle code:
            # coda attesa e coda udita affiancate, con le misure che hanno
            # deciso. Una riga per difetto, non per capitolo: e' un elenco,
            # non un contatore, ed e' l'unica cosa che permette di distinguere
            # una frase davvero mozza da un falso allarme del rilevatore.
            "code_tagliate_dettaglio": [],
            # Quanto e' servita la verifica delle code sul worker: chunk
            # ascoltati, ritentativi necessari, quelli a cui si e'
            # rinunciato per il tetto, e i giri spesi. Il digest quotidiano
            # vive di questi quattro numeri.
            "verifica_chunk": 0, "verifica_sospetti": 0,
            "verifica_rinunciati": 0, "verifica_giri": 0,
            # E la curva dei rientri, sommata posizione per posizione sui
            # capitoli: quanti chunk sono rientrati al primo giro, quanti al
            # secondo, quanti al terzo. E' l'unico numero che dice se
            # concedere un giro in piu' paga.
            "verifica_rientri": [],
            # E di due che dicono quanto lavora la regola dei numeri: le
            # code dove un numero c'era, e quante di quelle avrebbero fatto
            # scattare un allarme se l'ASR non avesse il vizio di riscrivere
            # «millenovecentosessantasette» come «1967». Sono ritentativi
            # non comprati.
            "verifica_numerali": 0, "verifica_falsi_numerali": 0,
            # E il gemello per la regola della grafia: gli allarmi spenti
            # perche' l'ASR scriveva la stessa coda in un altro modo. Conto
            # separato dai numerali perche' e' un altro vizio del
            # riconoscitore, e i due non si guastano insieme.
            "verifica_falsi_grafia": 0,
            # Le code assolte solo dalla prova della parola, che il worker
            # ora ricompra, e quante di quelle un take nuovo ha sciolto.
            "verifica_dubbi": 0, "verifica_dubbi_chiariti": 0,
            # Le code dove il loop di Whisper copriva la parola tagliata.
            "verifica_ripetizioni": 0,
            # Una riga per job SOTTOMESSO a RunPod, coi secondi che RunPod
            # fattura: e' il costo vero del libro, che il conto sui caratteri
            # non puo' vedere.
            "runpod": [],
        })
        if _va_nuovo:
            # Riporto dal tentativo precedente: i capitoli gia' sintetizzati
            # li riconsegna il riuso, ma il loro costo GPU viveva in RAM.
            cost_carry.resume(work_dir, "voxcpm", job["voxcpm_actual"])

    # Quanto vale un capitolo, e quanto ne vale la coda. I chunk generati non
    # sono il 100% del lavoro: dopo di loro restano i giri di rigenerazione
    # delle code tagliate, l'upload su R2 e il download qui. La barra non deve
    # inchiodarsi su un capitolo che sembra finito e non lo e'.
    _QUOTA_CHUNK = 0.9

    totale_frasi = sum(len(indici) for _, indici in gruppi)
    consegnati = {}    # ci -> numero di chunk, scritto a future completata
    parziali = {}      # ci -> chunk chiusi, scritto dalle callback
    fasi = {}          # ci -> ultima fase vista, scritto dalle callback
    # Le callback arrivano dai thread dell'executor, la consegna dal thread
    # del job: numero e messaggio si scrivono sotto lo stesso lock, cosi' la
    # coppia non puo' mai essere osservata mezza aggiornata.
    barra = threading.Lock()
    # Punti maturati durante il batch RunPod (`_batch_avanza`): pavimento
    # della barra anche dopo, quando i capitoli consegnati prendono il loro
    # peso vero.
    credito_batch = [0.0]

    def _scrivi_barra():
        """Riscrive numero e messaggio. Il lock lo prende il chiamante.

        Il messaggio PRIMA del numero: chi osserva la barra reagisce al
        numero, e deve trovare accanto il messaggio nuovo, non quello di un
        istante fa.
        """
        in_volo = [ci for ci in fasi if ci not in consegnati]
        # Il credito (punti e frasi) e chi e' "in volo" per la coda del
        # messaggio sono due domande diverse. Un capitolo fallito esce da
        # `fasi` (non deve trattenere la coda in eterno) ma resta in
        # `parziali`: i suoi chunk sono stati generati per davvero, e la
        # barra non puo' fingere che non siano mai esistiti togliendo un
        # credito gia' mostrato all'utente.
        con_credito = [ci for ci in parziali if ci not in consegnati]
        frasi = sum(consegnati.values()) + sum(parziali[ci] for ci in con_credito)
        punti = max(credito_batch[0],
                    peso_barra * (sum(consegnati.values())
                                  + _QUOTA_CHUNK * sum(parziali[ci]
                                                       for ci in con_credito)))
        if in_volo and all(fasi[ci] == "warmup" for ci in in_volo):
            # Su worker freddo il motore ci mette due minuti a caricarsi, e
            # oggi quel tratto e' completamente muto. La precedenza, quando
            # le fasi si mescolano, e' al conteggio delle frasi: appena UN
            # capitolo genera, il messaggio torna a contarle.
            coda = "preparazione del motore vocale"
        elif in_volo and all(fasi[ci] in ("verify", "deliver")
                             for ci in in_volo):
            # «Tutti» e non «almeno uno»: con due job paralleli, uno in
            # rifinitura e uno in generazione, alternare i due messaggi
            # darebbe un lampeggio senza informazione.
            coda = "rifinitura e consegna"
        else:
            coda = (f"{frasi} di {totale_frasi} "
                    f"fras{'e' if totale_frasi == 1 else 'i'}")
        job["progress_message"] = (
            f"Sintesi vocale: {len(consegnati)} di {len(gruppi)} "
            f"capitol{'o' if len(gruppi) == 1 else 'i'} ({coda})")
        job["progress_current"] = 2 + int(punti)

    def _avanza(ci, n_chunk, riga):
        """Un avanzamento del capitolo `ci`. Gira sui thread dell'executor.

        Il denominatore e' quello di ABM: il worker scarta i chunk vuoti
        prima di generare, quindi il suo conteggio puo' essere piu' piccolo,
        e il peso del capitolo deve chiudere a `peso_barra * n` comunque.
        """
        fatti = min(int(riga.get("chunks_done") or 0), n_chunk)
        with barra:
            if ci in consegnati:
                # La future e' gia' tornata: il capitolo vale il suo peso
                # pieno, e una riga in ritardo non puo' rimetterlo in volo.
                return
            # Monotona: un capitolo rifatto riparte da `chunks_done = 0`, e
            # la fase `verify` non porta un conteggio nuovo.
            parziali[ci] = max(parziali.get(ci, 0), fatti)
            fasi[ci] = str(riga.get("phase") or "")
            _scrivi_barra()

    def _batch_avanza(finiti, totali):
        """Le richieste del batch chiuse su RunPod, a ogni lettura dello stato.

        Il batch non pubblica avanzamenti per chunk: senza questo la barra
        resta a zero per ore mentre la riga di stato conta le parti pronte
        (collaudo locale 03/12/2026). Ogni richiesta chiusa vale la sua quota
        di frasi a `_QUOTA_CHUNK`, come un capitolo in volo: il resto arriva
        con la consegna. Le richieste hanno taglie diverse, quindi la quota
        e' per numero; il credito non cala mai e fa da pavimento alla barra.
        Il messaggio resta quello della coda (`BOOK_QUEUED_MSG`).
        """
        if job is None or not peso_barra or not totali:
            return
        with barra:
            quota = min(int(finiti), int(totali)) / int(totali)
            credito_batch[0] = max(credito_batch[0],
                                   peso_barra * _QUOTA_CHUNK * totale_frasi * quota)
            job["progress_current"] = 2 + int(credito_batch[0])

    # Il passo da chiedere al worker: quello della clip comune della voce,
    # per il cursore dell'utente (spec 2026-09-14). Una volta per libro.
    # Il passo della voce si congela sul job al primo avvio: per le voci
    # campionate il proprietario puo' cambiarlo in qualunque momento, e un
    # recovery che riusa i capitoli gia' fatti non deve mescolare due
    # velocita' nello stesso libro.
    passo_voce = (job or {}).get("voxcpm_voice_pace")
    if passo_voce is None:
        passo_voce = voxcpm_tts.passo_di_voce(voice)
        if job is not None:
            job["voxcpm_voice_pace"] = passo_voce
            try:
                pending_jobs.patch(job_id, {"voxcpm_voice_pace": passo_voce})
            except Exception as _e:
                print(f"[{job_id}] pending_jobs.patch (voxcpm_voice_pace) failed (non-fatal): {_e}",
                      flush=True)
    passo = voxcpm_tts.speed_effettiva(passo_voce, rate)

    def _uno(posto, lotto):
        """Il lotto dentro il suo posto RunPod. Se `synthesize_chapter` non
        l'ha gia' lasciato, lo lascia la future a lotto finito."""
        try:
            posto.prendi(cancelled)
        except voxcpm_tts.VoxcpmAnnullato:
            raise _CancelledError("Job cancelled") from None
        return _lotto(lotto, posto)

    def _lotto(lotto, posto):
        """Sintetizza un lotto. Ritorna `[(ci, indici, stats), ...]`."""
        # Gia' consegnato dal batch (`_voxcpm_batch`): niente `/run`.
        fatto = dal_batch.pop(lotto[0][1][0], None)
        if fatto is not None:
            return fatto
        if len(lotto) == 1 or not lotti_ok.is_set():
            return [_sintetizza(ci, indici, indici, str(
                chunk_reuse.chunk_path(work_dir, indici[0], "pcm")), posto)
                for ci, indici in lotto]
        primo = lotto[0][0]
        tutti = [i for _, indici in lotto for i in indici]
        # Il PCM del lotto in un file suo: i file-parte dei capitoli li
        # scrive il ritaglio, e un lotto a meta' non deve lasciarne uno
        # che il riuso scambierebbe per buono.
        sorgente = str(work_dir / f"lotto_{tutti[0]:06d}.pcm")
        try:
            _, _, stats = _sintetizza(primo, tutti, tutti, sorgente, posto)
            try:
                return _voxcpm_ritaglia_lotto(lotto, stats, sorgente, work_dir)
            except _LottoNonDivisibile as e:
                lotti_ok.clear()
                print(f"[{job_id}] VoxCPM: lotto di {len(lotto)} capitoli "
                      f"non ritagliabile ({e}): da qui un job per capitolo",
                      flush=True)
        finally:
            try:
                os.remove(sorgente)
            except OSError:
                pass
        # Il job del lotto e' stato fatturato comunque: il suo costo resta
        # sul primo capitolo rifatto, o l'audit lo perderebbe.
        if job is not None and peso_barra:
            with barra:
                parziali.pop(primo, None)
        fuori = [_sintetizza(ci, indici, indici, str(
            chunk_reuse.chunk_path(work_dir, indici[0], "pcm")), posto)
            for ci, indici in lotto]
        st0 = fuori[0][2]
        for k in ("tts_seconds", "jobs", "redone", "bounced"):
            st0[k] = st0.get(k, 0) + stats.get(k, 0)
        st0["runpod"] = list(stats.get("runpod") or []) + list(
            st0.get("runpod") or [])
        return fuori

    def _sintetizza(ci, indici, barra_indici, dest, posto):
        """Un job RunPod sui chunk `indici`, audio in `dest`.

        `ci` e' il gruppo (capitolo, parte) che dà la chiave su R2 e riceve l'avanzamento
        (il primo del lotto); `barra_indici` i chunk che quell'avanzamento
        copre; `posto` quello del lotto, che `synthesize_chapter` lascia
        prima di scaricare l'audio.
        """
        if cancelled is not None and cancelled():
            raise _CancelledError("Job cancelled")
        try:
            stats = voxcpm_tts.synthesize_chapter(
                [plan[i]["text"] for i in indici], voice, dest,
                # Un job = un capitolo (o un lotto, col suo primo capitolo):
                # la chiave e' univoca e permette di risalire dal file su R2
                # al job che l'ha prodotto.
                key=_voxcpm_chiave(job_id, ci),
                cancelled=cancelled,
                speed=passo,
                posto=posto,
                # Il payload del worker non porta l'indice di capitolo, e non
                # deve: il capitolo e' un concetto di ABM. La callback lo sa
                # perche' e' stata costruita per quello.
                on_progress=((lambda riga: _avanza(ci, len(barra_indici), riga))
                             if job is not None and peso_barra else None))
        except voxcpm_tts.VoxcpmJobError:
            # Se il fallimento coincide con un annullamento gia' richiesto,
            # non e' un capitolo perso a ritentativi esauriti: e' la corsa fra
            # l'annullamento e l'ultimo tentativo del worker. Va sul binario
            # del rimborso (_CancelledError), non su quello del fallimento
            # silenzioso di §9.4, che e' per i capitoli DAVVERO persi.
            if cancelled is not None and cancelled():
                raise _CancelledError("Job cancelled") from None
            raise
        # Il PCM arriva gia' al passo: lo stira il worker dentro `generate`
        # e lo echeggia in `stats["speed"]` (spec 2026-09-14, immagine
        # ef469d6 in produzione). Qui non si tocca: una seconda stiratura
        # darebbe il passo al quadrato.
        return ci, indici, stats

    # `Executor.map` restituisce (e solleva) in ordine di SOTTOMISSIONE: se il
    # primo gruppo fallisce, il generatore solleva subito e i gruppi successivi
    # -- gia' completati o in corso su altri worker -- non vengono mai
    # consumati dal for, quindi il loro contributo a `job["voxcpm_actual"]"
    # andrebbe perso anche se il worker li ha davvero fatturati (Review finale,
    # Important F1). Si sottomettono percio' future esplicite e si consumano
    # nell'ordine in cui chiudono: ogni esito arrivato si accumula subito, e la
    # prima eccezione (in ordine di capitolo, per determinismo del messaggio)
    # si rilancia solo dopo aver drenato tutte le future. L'ordine lo scrive il
    # callback di chiusura in `chiusi`, non `as_completed`, che le future gia'
    # chiuse quando lo si chiama le restituisce da un set, in ordine casuale.
    # Trasporto batch (voce del modello «ABM TTS (batch)», o
    # `ABM_VOXCPM_TRANSPORT=batch` per il catalogo): tutti i lotti in un batch
    # RunPod prima del giro qui sotto, che per i lotti consegnati raccoglie
    # soltanto e per gli altri ripiega su `/run`.
    dal_batch = {}
    trasporto = voxcpm_tts.transport(voice)
    if job is not None:
        # Per l'audit; il job puo' essere una rigenerazione con un'altra voce.
        job["voxcpm_transport"] = trasporto
        job.pop("voxcpm_batch_queue_seconds", None)
        job.pop("voxcpm_batch_seconds", None)
    if trasporto == "batch" and lotti:
        dal_batch = _voxcpm_batch(lotti, plan, voice, passo, work_dir, job_id,
                                  cancelled, job, on_counts=_batch_avanza)
    # I job su RunPod sono `jobs_in_flight()`, i thread il doppio: chi ha
    # finito il suo job scarica l'audio mentre il lotto dopo e' gia' sul
    # worker, che cosi' non resta fermo oltre l'idle timeout dell'endpoint
    # (vedi `voxcpm_tts.PostiRunpod`).
    in_volo = voxcpm_tts.jobs_in_flight()
    posti = voxcpm_tts.PostiRunpod(in_volo)
    chiusi = queue.SimpleQueue()

    def _chiuso(fut, posto):
        # Prima la coda, poi il posto, e a future chiusa invece che nel
        # `finally` di `_uno`: un lotto che il posto non l'ha lasciato prima
        # (errore prima del job, doppi dei test) non fa partire il successivo
        # finche' non e' gia' in coda, quindi a job in serie la raccolta li
        # vede nell'ordine del libro.
        chiusi.put(fut)
        posto.lascia()

    with _cf.ThreadPoolExecutor(max_workers=2 * in_volo) as _ex:
        future_a_posizione = {}
        for posizione, lotto in enumerate(lotti):
            posto = posti.posto(posizione)
            fut = _ex.submit(_uno, posto, lotto)
            future_a_posizione[fut] = posizione
            fut.add_done_callback(lambda f, posto=posto: _chiuso(f, posto))
        errori = {}
        for _ in range(len(future_a_posizione)):
            fut = chiusi.get()
            posizione = future_a_posizione[fut]
            try:
                risultati = fut.result()
            except BaseException as e:
                errori[posizione] = e
                # Questo capitolo non arrivera' mai a `consegnati`: se la
                # sua riga resta in `fasi`, resta "in volo" per sempre, e un
                # capitolo superstite non vede mai finire la rifinitura (il
                # morto conta ancora come "in generate"). Si toglie pero'
                # SOLO da `fasi`: `parziali` resta, perche' i suoi chunk
                # sono stati generati e fatturati per davvero, e togliere
                # anche quello sottrarrebbe un credito gia' mostrato
                # all'utente, facendo arretrare la barra.
                if job is not None and peso_barra:
                    with barra:
                        for ci_fallito, _ in lotti[posizione]:
                            fasi.pop(ci_fallito, None)
                        _scrivi_barra()
                continue
            for ci, indici, stats in risultati:
                for posto, i in enumerate(indici):
                    if posto == 0:
                        esiti[i] = stats
                        if job is not None:
                            _va = job["voxcpm_actual"]
                            _va["chars"] += int(stats.get("chars", 0) or 0)
                            _va["audio_seconds"] += float(stats.get("audio_seconds", 0) or 0)
                            _va["tts_seconds"] += float(stats.get("tts_seconds", 0) or 0)
                            _va["jobs"] += int(stats.get("jobs", 0) or 0)
                            _va["redone"] += int(stats.get("redone", 0) or 0)
                            _va["bounced"] += int(stats.get("bounced", 0) or 0)
                            _va["failed_chunks"] += int(stats.get("failed_chunks", 0) or 0)
                            # `.get`, come per `runpod`: un job aperto da una
                            # versione precedente non ha questa chiave.
                            _va["code_tagliate"] = int(
                                _va.get("code_tagliate", 0) or 0) + int(
                                    stats.get("code_tagliate", 0) or 0)
                            # Stesso `.get` difensivo: un job aperto prima di
                            # queste chiavi le trova assenti, non a zero.
                            for _k in ("verifica_chunk", "verifica_sospetti",
                                       "verifica_rinunciati", "verifica_giri",
                                       "verifica_numerali",
                                       "verifica_falsi_numerali",
                                       "verifica_falsi_grafia",
                                       "verifica_dubbi",
                                       "verifica_dubbi_chiariti",
                                       "verifica_ripetizioni",
                                       "silenzi_rattoppati",
                                       "chunk_scaduti"):
                                _va[_k] = int(_va.get(_k, 0) or 0) + int(
                                    stats.get(_k, 0) or 0)
                            # I rientri si sommano posizione per posizione, non si
                            # concatenano: il secondo giro di un capitolo e il
                            # secondo giro di un altro sono lo stesso giro. La
                            # lista si allunga fino al capitolo che ne ha spesi di
                            # piu', e resta vuota se nessuno ha misurato niente.
                            _rientri = stats.get("verifica_rientri") or []
                            if _rientri:
                                _acc = list(_va.get("verifica_rientri") or [])
                                if len(_acc) < len(_rientri):
                                    _acc += [0] * (len(_rientri) - len(_acc))
                                for _giro, _quanti in enumerate(_rientri):
                                    _acc[_giro] += int(_quanti or 0)
                                _va["verifica_rientri"] = _acc
                            # Il dettaglio delle code tagliate si concatena
                            # invece di sommarsi: ogni riga e' un difetto a se'.
                            # L'indice del capitolo lo si attacca qui, che e'
                            # l'unico punto in cui si sa quale capitolo fosse.
                            _dett = stats.get("code_tagliate_dettaglio") or []
                            if _dett:
                                _acc_d = _va.setdefault(
                                    "code_tagliate_dettaglio", [])
                                for _riga in _dett:
                                    _riga = dict(_riga)
                                    _riga["capitolo"] = ci[0]
                                    # Il primo chunk del capitolo nel piano: e'
                                    # la chiave con cui l'assemblaggio sa dove
                                    # comincia il suo PCM nel libro.
                                    _riga["testa"] = indici[0]
                                    _riga["titolo"] = str(
                                        plan[indici[0]].get("chapter_title") or "")
                                    _acc_d.append(_riga)
                            # `setdefault`: un job aperto da una versione
                            # precedente ha un `voxcpm_actual` senza la chiave.
                            _va.setdefault("runpod", []).extend(
                                stats.get("runpod") or [])
                            # Il costo del capitolo su disco subito: un riavvio
                            # fra un capitolo e il successivo non deve perderlo.
                            cost_carry.write(work_dir, "voxcpm", _va)
                        continue
                    # Coda del capitolo: file vuoto, e un esito a zero perche' le
                    # misure del capitolo sono gia' contate sul primo chunk.
                    parte = chunk_reuse.chunk_path(work_dir, i, "pcm")
                    with open(parte, "wb"):
                        pass
                    esiti[i] = {"sample_rate": stats.get("sample_rate") or 48000,
                                "chars": 0, "audio_seconds": 0.0,
                                "tts_seconds": 0.0, "jobs": 0, "redone": 0,
                                "bounced": 0, "failed_chunks": 0,
                                "code_tagliate": 0,
                                "code_tagliate_dettaglio": [], "bytes": 0,
                                "runpod": []}
            # I capitoli tornano in ordine di completamento, non di indice: il
            # messaggio conta quelli fatti ("3 di 12"), non dice quale sia in
            # lettura, che a job paralleli sarebbe una mezza verita'. I
            # capitoli di un lotto si consegnano insieme, sotto un lock solo.
            if job is not None and peso_barra:
                with barra:
                    # Il 10% che i chunk non coprivano scatta adesso: il PCM
                    # e' davvero su disco.
                    for ci, indici, _ in risultati:
                        consegnati[ci] = len(indici)
                        parziali.pop(ci, None)
                        fasi.pop(ci, None)
                    _scrivi_barra()
        if errori:
            prima_posizione = min(errori)
            raise errori[prima_posizione]
    return esiti


def _voxcpm_chunk_result(i, voxcpm_pre, reusable_chunks, job_id):
    """Il risultato del chunk `i` per `_synthesize_chunk` (voci VoxCPM).

    Tre casi:
      1. `i` e' in `voxcpm_pre` (l'ha scritto `_voxcpm_pre_pass`): il suo
         esito, normale o di coda-capitolo (zero, file vuoto).
      2. `i` non c'e' ma e' un riuso legittimo (`reusable_chunks`): il chunk
         non e' mai entrato nella pre-sintesi apposta, perche' il capitolo era
         gia' su disco da un tentativo precedente.
      3. `i` non c'e' e non e' nel piano di riuso: la pre-sintesi ha saltato
         un chunk che avrebbe dovuto sintetizzare. Prima degradava in
         silenzio a `{"reused": True}`, consegnando il file-parte gia' vuoto o
         di un tentativo vecchio come se fosse audio valido (Review finale,
         Minor F4). Qui si logga e si solleva, cosi' il job fallisce in modo
         tracciabile invece di un capitolo muto consegnato all'utente.
    """
    if i in voxcpm_pre:
        return voxcpm_pre[i]
    if i in reusable_chunks:
        return {"reused": True}
    print(f"[{job_id}] VoxCPM: chunk {i} assente dalla pre-sintesi e non nel "
          f"piano di riuso — non e' un audio riusato, e' un chunk perso",
          flush=True)
    raise voxcpm_tts.VoxcpmJobError(
        f"chunk {i} assente dalla pre-sintesi VoxCPM (job {job_id}): "
        f"non riusabile e mai sintetizzato")


# ---------------------------------------------------------------------------
# run_generation — background thread TTS
# ---------------------------------------------------------------------------

def _audit_language(job, info):
    """Lingua da registrare nell'audit Gemini e in `record_rate_sample`.

    Per i job PREMIUM la lingua di interesse e' quella TTS scelta dall'utente
    (perche' determina la voce e il prompt), non la lingua metadata del libro:
    es. libro arabo letto da voce italiana -> audit deve mostrare "it", non
    "ar-sa". Preferenze in ordine:
      1. `job["opt_lang"]`  — settato da /api/optimize (body `lang`)
      2. `job["gen_lang"]`  — settato da /api/generate (body `lang`)
      3. `job["payment"]["gemini_est"].language` — lingua passata a
         `estimate_book_cost` al booking (riflette la stima lockata in
         `payment.total_eur`)
      4. `info.language` — fallback metadata libro (legacy / job senza
         pagamento, es. preview free sub-soglia)
    """
    for src in (job.get("opt_lang"), job.get("gen_lang")):
        if isinstance(src, str) and src.strip():
            return _norm_lang(src)
    try:
        _est_lang = (((job.get("payment") or {}).get("gemini_est") or {})
                     .get("language") or "")
        if isinstance(_est_lang, str) and _est_lang.strip():
            return _norm_lang(_est_lang)
    except Exception:
        pass
    fallback = getattr(info, "language", "") or ""
    return (_norm_lang(fallback) if fallback else "")


def _free_intro(job_id, job, info, voice, dest):
    """Inserto iniziale dei libri gratuiti edge copiato in `dest`, o None
    (`free_intro.prepare` decide se va messo). Lo annota sul job."""
    fi = free_intro.prepare(job, voice, _audit_language(job, info), dest)
    if fi:
        job["free_intro"] = {k: fi[k] for k in ("lang", "voice", "cached")}
        print(f"[{job_id}] Inserto gratuito {fi['lang']} ({fi['voice']}, "
              f"{'dalla cache' if fi['cached'] else 'sintetizzato'})", flush=True)
    return fi


def _outro_blocks(job_id, job, info, voice, **plan_kw):
    """Blocchi del piano che leggono la frase di chiusura (book_outro), da
    mettere in fondo al piano del libro: stesso `_plan_chunks`, stessi
    parametri, quindi stesso motore e stessa voce. [] se non va messa. Lingua:
    quella di lettura (`_audit_language`), poi quella della voce."""
    langs = [lang for lang in (_audit_language(job, info), _norm_lang(voice)) if lang]
    try:
        ch = book_outro.chapter(info, langs, _engine_for_voice(voice), job.get(book_outro.NAMES_KEY))
        if ch is None:
            if book_outro.enabled():
                print(f"[{job_id}] Frase di chiusura: nessun testo per {langs} "
                      f"(o titolo mancante), libro senza", flush=True)
            return []
        blocks = _plan_chunks(BookInfo(title=info.title, author=info.author,
                                       language=getattr(info, "language", ""),
                                       chapters=[ch]), **plan_kw)
    except Exception as e:      # noqa: BLE001 - la frase non deve fermare il libro
        print(f"[{job_id}] Frase di chiusura non preparata: {e}", flush=True)
        return []
    for b in blocks:
        b[book_outro.PLAN_KEY] = True
    job["book_outro"] = {"lang": langs[0] if langs else "",
                         "chars": sum(b["chars"] for b in blocks)}
    return blocks


# ---------------------------------------------------------------------------
# Tag di generazione incisi nei file audio consegnati
# ---------------------------------------------------------------------------
# Etichette pubbliche dei motori non premium: la voce standard non ha un
# "modello" da esporre all'utente, ha il motore che l'ha sintetizzata.
_ENGINE_PUBLIC_LABEL = {
    "edge": "Microsoft Edge Neural TTS",
    "google": "Google Cloud TTS Chirp3-HD",
}


def _speed_label(rate):
    """'+10%' -> '1.10x (+10%)'. Ritorna '' se il rate non e' interpretabile."""
    raw = (str(rate) or "").strip()
    if not raw:
        return ""
    pct = _parse_rate_pct(raw, default=None)
    if pct is None:
        return raw
    return "%.2fx (%s)" % (1.0 + pct / 100.0, raw if raw.startswith(("+", "-")) else "+" + raw)


def _cloned_voice_language(voice_id, default):
    """Lingua di una voce campionata per i tag: la sa solo il record
    (voice_clone.py); `default` se lo store non risponde."""
    try:
        import voice_clone as _vcl
        return _vcl.language_of(voice_id) or ""
    except Exception:
        return default


def _generation_tags(job, info, voice, rate, style_instruction=None, emotion=None):
    """Parametri che hanno prodotto l'audio, come tag custom del file.

    Vengono incisi in OGNI file consegnato all'utente (MP3 unico, MP3 di
    capitolo dello ZIP, M4B, MP3 parziale del rimborso): chi riceve il file
    deve poter risalire a motore, voce, lingua, accento, velocita' e stile
    senza dover ritrovare il job. Best-effort: qualunque errore qui non deve
    impedire la consegna, quindi il chiamante riceve al peggio i soli tag base.
    """
    tags = {}
    try:
        tags["abm_app"] = "Audiobook Maker"
        try:
            from version import __version__ as _v
            tags["abm_app"] = "Audiobook Maker v%s" % _v
        except Exception:
            pass
        # encoded_by e' standard (TENC in ID3v2): ffmpeg lo lascia intatto,
        # a differenza di `encoder` che riscrive sempre col proprio valore.
        tags["encoded_by"] = tags["abm_app"]
        # Contenuto generato da un sistema di sintesi vocale: marcatura leggibile
        # da una macchina (AI Act art. 50; spec catalogo §5.4). Vale per ogni
        # motore, voci standard comprese.
        tags["abm_ai"] = "synthetic"

        engine = _engine_for_voice(voice)
        voice_id = voice or ""
        voice_name = voice_id
        model_label = _ENGINE_PUBLIC_LABEL.get(engine, "")
        language = ""
        accent = ""

        if engine == "gemini" and gemini_tts is not None:
            try:
                # parse_voice_id -> (model_key, model_full_id, voice_name)
                _mk, _, _vn = gemini_tts.parse_voice_id(voice_id)
                voice_name = _vn or voice_id
                model_label = (gemini_tts.GEMINI_MODELS.get(_mk) or {}).get("label") or _mk
            except Exception:
                pass
            language = _audit_language(job, info)
            # L'accento inciso e' quello EFFETTIVAMENTE applicato: senza scelta
            # esplicita la direttiva usa il default della lingua, non "nessuno".
            try:
                opts = gemini_tts.accent_options(language)
                if opts:
                    codes = dict(opts)
                    chosen = (job.get("gemini_accent") or "").strip().lower()
                    if chosen not in codes:
                        chosen = opts[0][0]
                    accent = "%s (%s)" % (chosen, codes[chosen])
            except Exception:
                pass
        elif engine == "voxcpm":
            # Il voice id VoxCPM non e' una locale con dentro il nome, come
            # quelli Edge: e' `voxcpm:v2:<locale>/<Nome>`. Spezzarlo sui
            # trattini nel ramo Edge scriveva l'id intero dentro
            # `abm_language` e lasciava `abm_model` vuoto (M4B consegnati il
            # 15/09/2026 con `abm_language=voxcpm:v2:it-IT/Lorenzo`).
            model_label = voxcpm_tts.model_label(voice_id) or model_label
            if _is_cloned_voice(voice_id):
                # Voce campione: non e' nel catalogo e il suo nome e' roba del
                # proprietario. Nei tag va un'etichetta neutra, e la lingua la
                # sa solo il record (vedi voice_clone.py).
                voice_name = "user-voice"
                language = _cloned_voice_language(voice_id, language)
            else:
                try:
                    import voxcpm_catalog
                    rec = voxcpm_catalog.parse_voice_id(voice_id)
                    voice_name = voxcpm_catalog._display_name(rec)
                    # Come per Simba: l'accento non e' un parametro a se', e' la
                    # locale della voce (il filtro ACCENTO sceglie fra le varianti).
                    language = rec["locale"] or ""
                    accent = language
                except Exception:
                    # Voce sparita dal catalogo dopo una rigenerazione (§9.4): non
                    # e' un errore, restano l'id e la lingua del libro.
                    pass
        elif engine == "speechify":
            try:
                _mk, _vn, _loc = speechify_tts.parse_voice_id(voice_id)
                voice_name = speechify_tts.display_name(voice_id) or voice_id
                model_label = getattr(speechify_tts, "MODEL_LABEL", "") or _mk
                # Per Simba l'accento non e' un parametro a se': e' la locale
                # della voce scelta (il dropdown accento filtra le voci).
                language = _loc or ""
                accent = _loc or ""
            except Exception:
                pass
        elif engine in ("pocket", "fish"):
            _eng_mod = pocket_tts if engine == "pocket" else fish_tts
            if _is_cloned_voice(voice_id):
                # Voce campionata letta dallo studio: come quella di VoxCPM,
                # etichetta neutra e lingua dal record (il token e' segreto).
                model_label = _eng_mod.MODEL_LABEL
                voice_name = "user-voice"
                language = _cloned_voice_language(voice_id, language)
            else:
                try:
                    _mk, _loc, voice_name = _eng_mod.parse_voice_id(voice_id)
                    model_label = _eng_mod.MODEL_LABEL
                    # Come VoxCPM: la locale della voce di riferimento.
                    language = accent = _loc
                except ValueError:
                    pass
        else:
            # Edge/Google: la locale e' nel nome stesso della voce (it-IT-DiegoNeural).
            parts = voice_id.replace("gcloud:", "").split("-")
            if len(parts) >= 2:
                language = "-".join(parts[:2])

        if not language:
            language = _audit_language(job, info) or (getattr(info, "language", "") or "")

        tags["abm_model"] = model_label
        tags["abm_voice"] = voice_name
        # Voce campione: l'id completo porta il token, un segreto (vedi
        # voice_clone.py) - nei metadati del file consegnato (ri-condivisibile
        # dall'utente) va solo il prefisso, mai il token.
        if _is_cloned_voice(voice_id):
            tags["abm_voice_id"] = _cloned_voice_kind(voice_id)
        else:
            tags["abm_voice_id"] = voice_id
        tags["abm_language"] = language
        if accent:
            tags["abm_accent"] = accent
        _speed = _speed_label(rate)
        if _speed:
            tags["abm_speed"] = _speed
        _style = (style_instruction or job.get("gemini_style_instruction") or "").strip()
        if _style:
            tags["abm_style"] = _style
        _emotion = (emotion or job.get("speechify_emotion") or "").strip()
        if _emotion:
            tags["abm_emotion"] = _emotion
        if job.get("ai_optimized"):
            tags["abm_text_optimized"] = "yes"
    except Exception as _e:
        print("[_generation_tags] non-fatal: %s" % _e, flush=True)
    return tags


def _check_margin_anomalies(job_id, job, rec, est, provider, threshold_eur):
    """Rilevatore A POSTERIORI sul margine di un job PREMIUM. Best-effort,
    non-fatale, senza alcun effetto sul job (che qui e' gia' terminato).

    Due condizioni indipendenti, entrambe con email all'admin:

    1) `free_over_threshold` (URGENTE) — il job e' stato servito GRATIS perche'
       quotato sotto la soglia di gratuita', ma a consuntivo e' costato piu'
       della soglia stessa. E' la firma dell'incidente Q9lQN3RrapCvGLSonVnzmA:
       stima falsata -> listino 0,35 EUR -> gratis -> costo reale a doppia
       cifra. Il log stampava gia' un AUDIT WARNING per il caso adiacente
       "sopra soglia senza pagamento": qui diventa una notifica attiva.

    2) `margin_drop` — il margine reale e' sceso a meta' o meno del margine
       atteso ex-ante. Segnala deriva del modello di stima costo prima che
       diventi sistematica.

    Anti-rumore: (2) non parte se lo scostamento assoluto e' sotto
    ABM_MARGIN_ALERT_MIN_EUR — su cifre da centesimi il rapporto percentuale
    e' matematicamente vero e operativamente inutile, e un allarme che urla
    sempre e' un allarme morto.
    """
    if not _env_bool("ABM_MARGIN_ALERT", True):
        return
    try:
        charged = float(rec.get("user_price_eur_charged", 0.0) or 0.0)
        cost_est = float(rec.get("google_cost_eur_est", 0.0) or 0.0)
        cost_actual = float(rec.get("google_cost_eur_actual", 0.0) or 0.0)
        list_actual = float(rec.get("user_price_eur_should_have_been", 0.0) or 0.0)
        title = getattr(job.get("info"), "title", "") or job.get("original_filename", "")
        chars = int(rec.get("chars_total", 0) or 0)

        # --- 1) Job gratuito costato piu' della soglia che lo ha reso gratuito.
        # Il confronto usa il MAGGIORE fra costo provider reale e listino sui
        # consumi reali: il secondo e' la grandezza omogenea alla soglia (che e'
        # espressa in euro verso l'utente) e scatta per primo; il costo vivo e'
        # il presidio di cassa. Basta che uno dei due sfondi.
        if charged <= 0.0 and threshold_eur > 0:
            factor = _env_float("ABM_FREE_JOB_COST_ALERT_FACTOR", 1.0)
            trigger = threshold_eur * (factor if factor > 0 else 1.0)
            worst = max(cost_actual, list_actual)
            if worst > trigger:
                # PERCHE' era gratis: non e' sempre "sotto soglia". Un job puo'
                # essere gratis per quota mensile (listino sopra soglia) oppure
                # non avere alcuna stima (recovery al boot senza gate, incidente
                # 1rDPmro8ROjYKcGLo8Outw): attribuirlo alla soglia manda
                # l'indagine sulla stima quando la stima non e' mai esistita.
                est_list = float((est or {}).get("list_price_eur", 0.0) or 0.0)
                if not est:
                    why = "nessuna stima ex-ante registrata sul job"
                    if job.get("recovered"):
                        why += " (job recuperato al boot)"
                elif est_list > threshold_eur:
                    why = (f"gratis in quota mensile (listino quotato {est_list:.2f} EUR "
                           f"sopra soglia {threshold_eur:.2f} EUR)")
                else:
                    why = (f"gratis sotto soglia {threshold_eur:.2f} EUR "
                           f"(listino quotato {est_list:.2f} EUR)")
                email_service.admin_notify_margin_anomaly(
                    job_id, "free_over_threshold", provider,
                    book_title=title, revenue_eur=charged,
                    cost_est_eur=cost_est, cost_actual_eur=cost_actual,
                    list_actual_eur=list_actual, threshold_eur=threshold_eur,
                    margin_expected_eur=0.0,
                    margin_actual_eur=round(-cost_actual, 4),
                    chars_total=chars, outcome=rec.get("outcome", ""),
                    detail=(f"{why}, a consuntivo costo reale {cost_actual:.4f} EUR / "
                            f"listino reale {list_actual:.2f} EUR"),
                )
                print(f"[{job_id}] MARGIN ALERT free_over_threshold: soglia "
                      f"{threshold_eur:.2f}EUR, costo reale {cost_actual:.4f}EUR, "
                      f"listino reale {list_actual:.2f}EUR", flush=True)
                return  # gia' notificato: non raddoppiare con margin_drop

        # --- 2) Margine reale <= meta' del margine atteso.
        # Ricavo di riferimento: l'incassato se c'e', altrimenti il listino
        # QUOTATO ex-ante (un job in quota gratuita ha ricavo contabile zero,
        # ma il valore che il sistema aveva calcolato e deliberatamente
        # regalato e' quello: senza questa convenzione ogni job gratuito
        # avrebbe margine atteso negativo e l'allarme sarebbe insensato).
        revenue = charged
        if revenue <= 0.0:
            revenue = float((est or {}).get("user_price_eur", 0.0) or 0.0)
        if revenue <= 0.0:
            return
        margin_expected = revenue - cost_est
        margin_actual = revenue - cost_actual
        shortfall = margin_expected - margin_actual  # == cost_actual - cost_est
        if shortfall < _env_float("ABM_MARGIN_ALERT_MIN_EUR", 0.50):
            return
        drop_pct = _env_float("ABM_MARGIN_ALERT_DROP_PCT", 50.0)
        keep = max(0.0, min(1.0, 1.0 - drop_pct / 100.0))
        if margin_expected > 0:
            hit = margin_actual <= margin_expected * keep
        else:
            # Margine atteso gia' nullo o negativo: il rapporto non ha senso,
            # basta il peggioramento (filtrato da MIN_EUR sopra).
            hit = margin_actual < margin_expected
        if not hit:
            return
        email_service.admin_notify_margin_anomaly(
            job_id, "margin_drop", provider,
            book_title=title, revenue_eur=revenue,
            cost_est_eur=cost_est, cost_actual_eur=cost_actual,
            list_actual_eur=list_actual, threshold_eur=threshold_eur,
            margin_expected_eur=round(margin_expected, 4),
            margin_actual_eur=round(margin_actual, 4),
            chars_total=chars, outcome=rec.get("outcome", ""),
            detail=(f"margine {margin_actual:.4f} EUR contro {margin_expected:.4f} "
                    f"EUR attesi (-{shortfall:.4f} EUR); costo provider "
                    f"{cost_est:.4f} -> {cost_actual:.4f} EUR"),
        )
        print(f"[{job_id}] MARGIN ALERT margin_drop: atteso "
              f"{margin_expected:.4f}EUR, reale {margin_actual:.4f}EUR", flush=True)
    except Exception as e:
        print(f"[{job_id}] _check_margin_anomalies failed (non-fatal): {e}", flush=True)


def _clear_cost_carry(job_id, engine):
    """Butta il riporto di costo: il record d'audit lo ha appena assorbito.

    Da qui in avanti quella spesa vive nel JSONL. Lasciare il file sul disco
    significherebbe che un ulteriore tentativo sullo stesso job la sommerebbe
    una seconda volta, e i due record d'audit la conterebbero entrambi.
    """
    try:
        if _upload_dir and job_id:
            cost_carry.clear(Path(_upload_dir) / str(job_id), engine)
    except Exception:
        pass


def _tts_share_eur(paid_total_eur, llm_eur):
    """Quota TTS di un pagamento: il pagato meno l'eventuale quota AI.

    Nel pagamento combinato (voce premium + ottimizzazione AI) un solo token
    copre entrambe le voci: la quota AI va all'audit dell'ottimizzazione, il
    resto - floor premium compreso, quando la quota gratuita e' esaurita - e'
    incasso TTS. `llm_eur` None = pagamento non combinato, tutto TTS.
    """
    try:
        paid = float(paid_total_eur or 0)
        llm = float(llm_eur or 0) if llm_eur is not None else 0.0
    except (TypeError, ValueError):
        return 0.0
    return round(max(0.0, paid - llm), 2)


def _payment_audit_fields(job):
    """Pagamento del job come lo scrivono i tre audit premium: `charged`,
    `payment_method`, `payment_source`, `payment_token_short`,
    `combined_total_eur`.

    Fallback: il flusso auto_generate post-optimize storicamente non
    impostava job["payment"] (l'unico setter era /api/generate). Per job
    legacy o path non ancora coperti si accetta come ripiego la cifra
    registrata da /api/optimize (job["payment_amount_eur"]), scorporata della
    quota AI nel combinato; nel JSONL l'origine e' marcata
    payment_source="legacy_fallback" cosi' una doppia copertura resta
    rintracciabile. Il token e' mascherato: mai il PayPal order_id intero.
    """
    payment = job.get("payment") or {}
    charged = float(payment.get("total_eur", 0) or 0)
    method = payment.get("method", "") or ""
    source = payment.get("source", "") or ""
    token = payment.get("token", "") or ""
    if charged <= 0:
        legacy = _tts_share_eur(job.get("payment_amount_eur", 0), payment.get("llm_eur"))
        if legacy > 0:
            charged = legacy
            method = job.get("payment_type", "") or method
            token = job.get("payment_token", "") or token
            source = source or "legacy_fallback"
    token_short = (token[:8] + "...") if len(token) > 12 else token
    llm_quota = payment.get("llm_eur")
    combined = (round(charged + float(llm_quota or 0), 4)
                if llm_quota is not None else round(charged, 4))
    return {"charged": charged, "payment_method": method, "payment_source": source,
            "payment_token_short": token_short, "combined_total_eur": combined,
            # Da dove e' arrivato chi paga: "app", "catalog" (catalogo gratuito) o "".
            "acquisition_source": payment.get("acquisition_source", "") or ""}


def _rate_audit_fields(job):
    """`rate_pct` e `rate_step` del job: il prezzo proposto scala col fattore
    di velocita', quindi va tracciato per la calibrazione per rate_step."""
    rate_raw = job.get("rate", "+0%")
    return {"rate_pct": int(_parse_rate_pct(rate_raw)), "rate_step": _rate_step(rate_raw)}


# Copertura del testo: caratteri del piano TTS contro quelli quotati nella
# stima PREMIUM. Il prezzo si calcola su `pricing_common.billable_text`, la
# sintesi su `prepare_tts_text`: nessun controllo li confrontava, e il job
# sLRx3imAutQ0nHWhuJTyuQ (25/10/2026) e' stato fatturato per 481k caratteri e
# letto per 220k, perche' il prezzo contava anche gli incisi tolti. Dalla
# v3.156.0 entrambi passano da `text_reflow.drop_parenthetical`; il controllo
# resta come rete per altre divergenze. Sotto soglia il job prosegue: evento
# TEXT_DROP nell'activity log (che alimenta il digest admin) e campi nell'audit.
TEXT_COVERAGE_ALERT_PCT_DEFAULT = 85.0


def _check_text_coverage(job_id, job, engine, plan_chars):
    """Confronta i caratteri del piano con `chars_total` della stima del
    motore e salva `job["text_coverage"]`. Ritorna quel dict, None per Edge,
    senza stima o su errore. Mai fatale: il job non si ferma."""
    try:
        eng = _tts_engines.ENGINES.get(engine)
        if eng is None:
            return None
        billed = int((job.get(eng.estimate_key) or {}).get("chars_total") or 0)
        if billed <= 0:
            return None
        plan_chars = int(plan_chars or 0)
        pct = round(plan_chars * 100.0 / billed, 1)
        threshold = _env_float("ABM_TEXT_COVERAGE_ALERT_PCT", TEXT_COVERAGE_ALERT_PCT_DEFAULT,
                               floor=0.0, ceil=100.0)
        drop = pct < threshold
        cov = {"chars_billed": billed, "plan_chars": plan_chars, "pct": pct, "drop": drop}
        job["text_coverage"] = cov
        if drop:
            # Con l'ottimizzazione AI la stima puo' essere sul testo prima
            # dell'LLM (wizard combinato): `opt=1` lo dice al lettore.
            opt = 1 if (job.get("optimized_chapters") or job.get("optimized_abm_path")) else 0
            print(f"[{job_id}] TEXT DROP: piano {plan_chars:,} car. su {billed:,} "
                  f"fatturati ({pct}% < {threshold:g}%), engine={engine}", flush=True)
            _log_activity(job_id, job.get("original_filename", ""), "TEXT_DROP",
                          job.get("client_id", ""), job.get("client_ip", ""),
                          f"plan={plan_chars} billed={billed} pct={pct} engine={engine} opt={opt}",
                          job.get("browser_lang", ""), epoch=job.get("gen_epoch"))
        return cov
    except Exception as e:
        print(f"[{job_id}] text coverage check error (non-fatal): {e}", flush=True)
        return None


def _common_audit_tail(rec, job):
    """Campi condivisi in coda al record: chunk riusati da un tentativo
    precedente (senza, il costo reale di un job recuperato appare
    inspiegabilmente sotto stima), i numeri dell'annullamento e la copertura
    del testo fatturato (`_check_text_coverage`)."""
    reused = int(job.get("chunks_reused", 0) or 0)
    if reused:
        rec["chunks_reused"] = reused
    cov = job.get("text_coverage")
    if isinstance(cov, dict):
        rec["chars_billed"] = int(cov.get("chars_billed", 0) or 0)
        rec["plan_chars"] = int(cov.get("plan_chars", 0) or 0)
        rec["text_coverage_pct"] = float(cov.get("pct", 0.0) or 0.0)
        rec["text_drop"] = bool(cov.get("drop", False))
    cancel = job.get("cancel_meta")
    if isinstance(cancel, dict):
        rec["cancel_paid_eur"] = round(float(cancel.get("paid_eur", 0) or 0), 2)
        rec["cancel_retained_eur"] = round(float(cancel.get("retained_eur", 0) or 0), 2)
        rec["cancel_refund_eur"] = round(float(cancel.get("refund_eur", 0) or 0), 2)
        rec["cancel_progress_pct"] = int(cancel.get("progress_pct", 0) or 0)
        rec["cancel_partial_audio_delivered"] = bool(cancel.get("partial_audio_delivered", False))
    return rec


def _finish_audit(job_id, job, rec, engine, est, free_thr, *, should_have_been, pay, label):
    """Chiusura comune: scrive il record, azzera il carry del costo, passa dal
    rilevatore di anomalie di margine e stampa l'AUDIT WARNING se un job
    completato sopra soglia gratuita non ha un pagamento registrato (token
    consumato in un path che non stasha job["payment"], o stima divergente
    fra frontend e server). L'anomalia si valuta DOPO append_record: l'audit
    deve esserci anche se l'invio dell'email fallisce."""
    gemini_cost_audit.append_record(rec)
    _clear_cost_carry(job_id, engine)
    _check_margin_anomalies(job_id, job, rec, est, engine, free_thr)
    if rec.get("outcome") == "completed" and pay["charged"] <= 0.0 and should_have_been > free_thr:
        print(f"[{job_id}] AUDIT WARNING: completed {label} job sopra soglia "
              f"({should_have_been:.2f}€) senza pagamento registrato "
              f"(payment_method={pay['payment_method'] or 'NONE'}, "
              f"payment_token_in_job={'YES' if job.get('payment_token') else 'NO'}). "
              f"Possibile bug: token consumato in un path che non stasha "
              f"job['payment']. Vedi md_files/ttsgemini.md sezione audit.")


def _gemini_backends_summary(actual):
    """{"main": backend con piu' chunk (o ""), "by_backend": {backend: chunk}}."""
    by = {}
    try:
        for k, v in (actual.get("backends") or {}).items():
            n = int(v or 0)
            if n > 0:
                by[str(k)] = n
    except Exception:
        by = {}
    main = max(by, key=by.get) if by else ""
    return {"main": main, "by_backend": by}


def _write_gemini_audit(job_id, job, voice_id, language, outcome):
    """Append audit record at end of Gemini job. Best-effort, non-fatal."""
    try:
        if not _is_gemini_voice(voice_id):
            return
        actual = job.get("gemini_actual") or {}
        parts = voice_id.split(":")
        model_key = parts[1] if len(parts) >= 3 else "?"
        pay = _payment_audit_fields(job)
        charged = pay["charged"]
        google_cost_actual = float(actual.get("google_cost_eur", 0.0) or 0.0)
        audio_seconds_actual = float(actual.get("audio_seconds", 0) or 0)
        try:
            if gemini_tts is not None:
                # Deriva di prezzo: l'incasso (quotato sui secondi STIMATI
                # dalla tabella car/s) contro il listino sui secondi REALI.
                # Un delta sistematico per lingua dice che la tabella va
                # ritoccata (recalc-params). `margin_eur_actual` /
                # `google_cost_eur_actual` restano sul costo del backend: sono
                # contabilita', non rilevazione di deriva.
                should = gemini_tts.compute_user_price_eur(audio_seconds_actual, model_key)
                should_have_been = float(should.get("user_price_eur", 0.0))
            else:
                should_have_been = 0.0
        except Exception:
            should_have_been = 0.0
        delta_eur = round(should_have_been - charged, 4)
        # DELTA % = errore di stima della durata in punti percentuali del
        # listino dovuto: positivo = audio piu' lungo del quotato (prezzo
        # incassato basso), negativo = piu' corto.
        delta_pct = round((delta_eur / should_have_been * 100), 2) if should_have_been > 0 else 0.0
        est = job.get("gemini_estimate") or {}
        backends = _gemini_backends_summary(actual)
        rec = {
            "job_id": job_id,
            "model_key": model_key,
            "language": language or "",
            # Backend che ha eseguito piu' chunk, e il dettaglio per backend:
            # con un failover a meta' libro i due dicono cose diverse.
            "backend": backends["main"],
            "backends": backends["by_backend"],
            **_rate_audit_fields(job),
            "chars_total": int(actual.get("chars", 0) or 0),
            "input_tokens_est": int(est.get("input_tokens_est", 0) or 0),
            "input_tokens_actual": int(actual.get("input_tokens", 0) or 0),
            "output_tokens_est": int(est.get("output_tokens_est", 0) or 0),
            "output_tokens_actual": int(actual.get("output_tokens", 0) or 0),
            "audio_seconds_est": float(est.get("audio_seconds_est", 0) or 0),
            "audio_seconds_actual": round(audio_seconds_actual, 2),
            "google_cost_eur_est": float(est.get("google_cost_eur", 0) or 0),
            "google_cost_eur_actual": round(google_cost_actual, 4),
            # Parte IVA gia' compresa in google_cost_eur_actual (netto = differenza).
            "vat_eur_actual": round(float(actual.get("vat_eur", 0.0) or 0.0), 4),
            "user_price_eur_charged": charged,
            "user_price_eur_should_have_been": round(should_have_been, 2),
            "delta_eur": delta_eur,
            "delta_pct": delta_pct,
            "margin_eur_actual": round(charged - google_cost_actual, 4),
            "combined_total_eur": pay["combined_total_eur"],
            "outcome": outcome,
            "payment_method": pay["payment_method"],
            "payment_token_short": pay["payment_token_short"],
            "payment_source": pay["payment_source"],
            "acquisition_source": pay["acquisition_source"],
        }
        _common_audit_tail(rec, job)
        # Stessa soglia del listino (gemini_tts), non una copia dell'env.
        _free_thr = gemini_tts.FREE_THRESHOLD_EUR if gemini_tts is not None else 0.50
        _finish_audit(job_id, job, rec, "gemini", est, _free_thr,
                      should_have_been=should_have_been, pay=pay, label="Gemini")
        # Release atomic budget reservation (cost ora persistito nel JSONL,
        # quindi futuri preflight lo conteranno in `spent` direttamente).
        try:
            import gemini_tts as _gtts
            _gtts.release_reservation(job_id)
        except Exception as rel_err:      # noqa: BLE001
            # La reservation resta a contare nel preflight dei prossimi job
            # fino al riavvio: va detto (M4).
            print(f"[{job_id}] WARNING release_reservation fallita: {rel_err} "
                  f"(budget resta prenotato fino al riavvio)", flush=True)
        # Reconciliation a livello mensile (gemini_tts_usage.json): registra
        # il delta stima/reale per consentire calibrazione del modello di costo.
        # Solo job davvero completati - per i cancel partiali la stima ex-ante
        # non sarebbe confrontabile con un costo reale "tronco".
        try:
            if (gemini_tts is not None and outcome == "completed"
                    and model_key in gemini_tts.GEMINI_MODELS):
                # Entrambi i lati sul LISTINO: quotato ex-ante contro dovuto
                # sui secondi reali. Mai il costo del backend: confonderebbe
                # l'errore della tabella car/s con la scelta di infrastruttura.
                gemini_tts.record_job_completion(
                    model_key,
                    estimated_eur=float(est.get("list_price_eur", 0) or 0),
                    actual_eur=should_have_been,
                    user_price_eur=charged,
                )
        except Exception as e:
            print(f"[{job_id}] record_job_completion failed (non-fatal): {e}")
    except Exception as e:
        print(f"[{job_id}] audit write failed (non-fatal): {e}")


def _direct_chunk_fn(engine):
    """Il wrapper di chunk del motore diretto `engine`, risolto per nome in
    questo modulo (tts_engines.Engine.chunk_fn)."""
    return globals()[_tts_engines.ENGINES[engine].chunk_fn]


def _note_direct_sample_rate(job, engine, result):
    """Primo chunk riuscito di un motore che dichiara il sample rate dal
    risultato (Speechify): lo scrive sul job per `_pcm_sample_rate`."""
    eng = _tts_engines.ENGINES[engine]
    if eng.sample_rate_job_key and isinstance(result, dict) and not job.get(eng.sample_rate_job_key):
        job[eng.sample_rate_job_key] = result.get("sample_rate", eng.sample_rate_default)


# Messaggio di avanzamento di un libro in coda sul worker (chiave in
# SERVER_MSG_KEYS della SPA); posizione e stima stanno in job["book_queue"].
BOOK_QUEUED_MSG = "Queued for synthesis..."


def waiting_in_book_queue(job):
    """Vero se il libro aspetta il suo turno fuori da qui: nella coda del
    worker (Pocket) o fra i batch VoxCPM, in ammissione o su RunPod. Non usa
    CPU ne' banda dell'istanza, e puo' restarci ore: il tetto globale delle
    generazioni non lo conta (`_active_generating_total_unlocked`)."""
    q = job.get("book_queue")
    return isinstance(q, dict) and q.get("state") in ("queued", "batch")


def _note_book_queue(job, state):
    """Posto del libro nella coda del worker (motori `book_queue`) o dei batch
    VoxCPM (`_voxcpm_batch`), per la UI e l'admin: stato, posizione (da 1),
    attesa e consegna stimate in secondi da `at`; per il batch su RunPod
    anche le richieste finite (`done`) su quelle totali (`total`)."""
    if not isinstance(state, dict):
        return
    pos = state.get("position")
    job["book_queue"] = {
        "state": state.get("state"),
        "position": pos + 1 if isinstance(pos, int) else None,
        "wait_s": state.get("wait_s"), "eta_s": state.get("eta_s"), "at": round(time.time()),
    }
    for k in ("done", "total"):
        if k in state:
            job["book_queue"][k] = state[k]
    if state.get("state") != "active":
        job["progress_message"] = BOOK_QUEUED_MSG


def _open_book_ticket(job, engine, job_id, voice, todo, check_cancelled):
    """Biglietto di coda del libro per un motore `book_queue`, gia' di turno;
    None per gli altri motori o senza `job_id`. Raises _CancelledError se il
    job e' annullato in attesa del turno."""
    eng = _tts_engines.ENGINES[engine]
    if not (eng.book_queue and job_id and todo):
        return None
    mod = eng.mod()
    ticket = mod.BookTicket(job_id, sum(len(blk["text"]) for _, blk in todo),
                            mod.voice_language(voice), check_cancelled=check_cancelled,
                            on_state=lambda st: _note_book_queue(job, st))
    try:
        if not ticket.join():
            raise _CancelledError("Job cancelled")
    except BaseException:
        ticket.close()
        raise
    job["progress_message"] = "Synthesizing audio..."
    return ticket


def _direct_presynth(job, engine, plan, work_dir, voice, emotion, rate,
                     check_cancelled, start_time, skip=frozenset(), job_id=None):
    """Pre-sintesi parallela di un motore a chunk diretto (Speechify, Pocket,
    Fish): pool di min(K, N) worker, K per job e N sul processo. Un motore con
    `preflight` (Fish) verifica prima di partire che il libro ci stia.

    Un motore con coda per libro (Pocket) prima dichiara il libro (id =
    `job_id`) e aspetta il turno, poi passa il biglietto a ogni chunk; alla
    fine, o su errore, lo chiude e lascia il worker al prossimo libro.

    Ogni chiamata attraversa il gate globale del motore (limite abbonamento,
    capienza del worker); l'attesa su slot saturo e' trasparente. Ritorna
    {idx: result} con i .pcm gia' scritti in work_dir/chunk_XXXXXX.pcm. Gli
    indici in `skip` (chunk riusati da un tentativo precedente) restano fuori.

    Il progresso del job (progress_current/progress_message/elapsed_seconds)
    avanza a ogni chunk completato: con K=1 e ~8 s/chunk un libro da 300
    chunk resta qui 40 minuti, e senza questi aggiornamenti utente e admin
    vedevano un job fermo a 0% (incidente 2026-08-31).
    """
    import concurrent.futures as _cf
    eng = _tts_engines.ENGINES[engine]
    mod = eng.mod()
    chunk_fn = _direct_chunk_fn(engine)
    workers = eng.direct_workers(voice)
    todo = [(i, blk) for i, blk in enumerate(plan) if i not in skip]
    if eng.preflight and todo:
        # Fish sul canale gratuito: le richieste del giorno devono bastare per
        # il libro. Meglio fallire adesso (rimborso, nessun chunk sprecato)
        # che a meta' con la quota finita.
        try:
            mod.preflight(len(todo), voice=voice)
        except eng.unavailable() as e:
            if not eng.rescue_covers(voice):
                raise
            print(f"[{engine}] {job_id}: canali fuori uso, legge il ripiego: {e}", flush=True)
    total = len(plan)
    if mod.free_slots() <= 0:
        job["progress_message"] = "In attesa di uno slot disponibile..."
    done = total - len(todo)            # i riusati contano come gia' fatti
    done_lock = threading.Lock()
    # Riporto del costo su disco anche qui: la pre-sintesi e' TUTTA la sintesi
    # di un motore diretto, e il `_carry_tick` dell'assemblaggio arriva dopo.
    # Un riavvio a meta' (Pocket: ore di coda) perdeva i caratteri gia'
    # sintetizzati e l'audit contava solo l'ultimo tentativo (job 4GyekLee:
    # 767k su 1,66M pagati).
    carry_every = cost_carry.flush_every()
    synth = 0
    ticket = _open_book_ticket(job, engine, job_id, voice, todo, check_cancelled)
    chunk_kw = {"book": ticket} if ticket is not None else {}
    if eng.rescue_covers(voice):
        # Il ripiego puo' aspettare minuti: un annullamento lo deve fermare.
        chunk_kw["cancelled"] = check_cancelled

    def _pre_one(ib):
        nonlocal done, synth
        idx, blk = ib
        # Cancellazione durante la pre-sintesi: interrompe subito la
        # sottomissione di nuove chiamate API (stop billing). L'eccezione
        # propaga fuori da ex.map e viene intercettata dall'except
        # _CancelledError del chiamante (refund premium via cancel path).
        if check_cancelled():
            raise _CancelledError("Job cancelled")
        pp = str(chunk_reuse.chunk_path(work_dir, idx, "pcm"))
        fi = {}
        try:
            res = chunk_fn(blk["text"], voice, pp, emotion=emotion, rate=rate, failure_info=fi,
                           **chunk_kw)
        except eng.unavailable():
            # Un libro annullato mentre il motore mancava e' un annullamento.
            if check_cancelled():
                raise _CancelledError("Job cancelled")
            raise
        if res is False:
            # Segnato subito, non all'assemblaggio: un riavvio in mezzo alla
            # pre-sintesi riuserebbe il silenzio di ripiego come audio buono
            # (25/12/2026, 120 chunk muti di un libro dello studio).
            chunk_reuse.mark_failed(work_dir, idx)
        with done_lock:
            done += 1
            d = done
            # Contabilita' qui, non all'assemblaggio: la riga live dell'audit
            # admin legge `job['<motore>_actual']`, e un libro in coda di
            # lavorazione restava a 0 caratteri e 0 secondi per ore.
            _accumulate_direct_actual(job, engine, blk, res)
            if not isinstance(res, dict):
                _accumulate_direct_usage(job.get(f"{engine}_actual"), fi.get("usage"))
            synth += 1
            if synth % carry_every == 0:
                cost_carry.write(work_dir, engine, job.get(f"{engine}_actual"))
        job["progress_current"] = 2 + d
        job["progress_message"] = f"Synthesizing audio: chunk {d}/{total}"
        job["elapsed_seconds"] = round(time.time() - start_time)
        return idx, res

    out = {}
    try:
        with eng.rescue_book(voice), _cf.ThreadPoolExecutor(max_workers=workers) as ex:
            for idx, res in ex.map(_pre_one, todo):
                out[idx] = res
                _note_direct_sample_rate(job, engine, res)
    finally:
        # Coda fra l'ultimo multiplo e la fine (o l'errore): l'assemblaggio
        # che segue puo' morire prima del suo primo tick.
        if synth % carry_every:
            cost_carry.write(work_dir, engine, job.get(f"{engine}_actual"))
        if ticket is not None:
            ticket.close()
    job["progress_message"] = "Assembling audio..."
    return out


def _new_direct_actual():
    """Contatori di un job a chunk diretto (`job['<motore>_actual']`)."""
    return {"chars": 0, "billable_chars": 0, "audio_seconds": 0.0, "model_key": None}


def _accumulate_direct_actual(job, engine, block, result):
    """Accumula in job['<motore>_actual'] i caratteri e i secondi audio del
    chunk `block` appena sintetizzato. No-op se il chunk e' fallito (result
    non e' un dict) o se lo store non e' inizializzato. Chiamata una sola volta
    per chunk durante l'assemblaggio (vedi _synthesize_chunk)."""
    sa = job.get(f"{engine}_actual")
    if sa is None or not isinstance(result, dict):
        return
    eng = _tts_engines.ENGINES[engine]
    try:
        # Prima i calcoli, poi le scritture: un valore malformato non deve
        # lasciare lo store aggiornato a meta'.
        chars = len(block.get("text", "") or "")
        billable = int(result.get("billable_chars", 0) or 0)
        bw = int(result.get("bytes_written", 0) or 0)
        sr = int(result.get("sample_rate", eng.sample_rate_default)
                 or eng.sample_rate_default) or eng.sample_rate_default
    except (TypeError, ValueError) as e:
        # Chunk non contabilizzato: senza traccia il costo reale resterebbe
        # sottostimato in silenzio (M4). Il contatore finisce nell'audit.
        sa["skipped_chunks"] = int(sa.get("skipped_chunks", 0) or 0) + 1
        print(f"[{engine}] chunk non contabilizzato ({e}); "
              f"skipped_chunks={sa['skipped_chunks']}", flush=True)
        return
    sa["chars"] += chars
    sa["billable_chars"] += billable
    sa["audio_seconds"] += bw / (sr * 2.0)
    _accumulate_direct_usage(sa, result.get("usage"))
    if not sa.get("model_key"):
        sa["model_key"] = eng.mod().MODEL_ID


def _accumulate_direct_usage(sa, usage):
    """Somma in `sa` le chiamate servite per modello del fornitore (`usage` di
    `fish_tts.synthesize`): `by_model` {modello: {calls, chars, bytes,
    cost_usd}} e `cost_usd`, il costo vero di `tts_engines.direct_cost_usd`.
    Un chunk finito in silenzio porta comunque le chiamate fatturate."""
    if sa is None or not isinstance(usage, dict):
        return
    by_model = sa.setdefault("by_model", {})
    sa.setdefault("cost_usd", 0.0)
    for model, row in usage.items():
        tot = by_model.setdefault(model, {})
        for k, v in row.items():
            tot[k] = tot.get(k, 0) + v
        sa["cost_usd"] += float(row.get("cost_usd") or 0.0)


def _direct_usage_fields(actual):
    """Campi dell'audit di un motore diretto che misura le chiamate per
    modello: `backend`/`backends` come Gemini (modello principale e chiamate
    di ciascuno) e `usage_by_model` col costo di ognuno; {} per gli altri."""
    by_model = (actual or {}).get("by_model") or {}
    if not by_model:
        return {}
    summary = _gemini_backends_summary({"backends": {m: r.get("calls", 0) for m, r in by_model.items()}})
    return {"backend": summary["main"], "backends": summary["by_backend"],
            "usage_by_model": {m: {**r, "cost_usd": round(float(r.get("cost_usd") or 0.0), 6)}
                               for m, r in by_model.items()}}


def _audit_voice_clone_id(voice_id, job_id, outcome):
    """Voce campionata (VoxCPM o studio): l'id `vc_...` per l'audit (mai il
    token, che e' segreto), e il libro consegnato contato sulla voce per la
    tab admin. '' per ogni altra voce o se lo store non risponde."""
    if not _is_cloned_voice(voice_id):
        return ""
    try:
        import voice_clone
        voice_clone_id = voice_clone.clone_id_of(voice_id) or ""
        if voice_clone_id and outcome == "completed":
            voice_clone.note_book(voice_clone_id, job_id)
        return voice_clone_id
    except Exception:
        return ""


def _write_speechify_audit(job_id, job, voice_id, language, outcome):
    """Audit di fine job Speechify (Simba): `_write_direct_audit`."""
    _write_direct_audit("speechify", job_id, job, voice_id, language, outcome)


def _write_pocket_audit(job_id, job, voice_id, language, outcome):
    """Audit di fine job Pocket (costo zero, VPS a canone fisso): `_write_direct_audit`."""
    _write_direct_audit("pocket", job_id, job, voice_id, language, outcome)


def _write_fish_audit(job_id, job, voice_id, language, outcome):
    """Audit di fine job Fish S3 (costo per modello servito): `_write_direct_audit`."""
    _write_direct_audit("fish", job_id, job, voice_id, language, outcome)


def _write_direct_audit(engine, job_id, job, voice_id, language, outcome):
    """Append audit record al termine di un job di un motore a chunk diretto
    (Speechify, Pocket). Best-effort, non-fatale. Come _write_gemini_audit ma
    con la contabilita' costo/prezzo a caratteri del modulo motore. Il costo
    provider (USD->EUR) viene scritto nel campo `google_cost_eur_actual` cosi'
    l'aggregato /admin/audit-tts — provider-agnostico — lo tratta come costo
    vivo esattamente come per Gemini."""
    eng = _tts_engines.ENGINES[engine]
    try:
        if not eng.is_voice(voice_id):
            return
        mod = eng.mod()
        actual = job.get(f"{engine}_actual") or {}
        parts = voice_id.split(":")
        # La voce campionata (`fish:mine:<token>`) non porta il modello nell'id.
        model_key = (parts[1] if len(parts) >= 3 and not _is_cloned_voice(voice_id)
                     else mod.MODEL_ID)
        # --- Pagamento (stessa tasca premium job["payment"] di Gemini) ---
        pay = _payment_audit_fields(job)
        charged = pay["charged"]
        # --- Costo provider + prezzo "dovuto" (a caratteri) ---
        metered_chars = int(actual.get("billable_chars", 0) or 0) or int(
            actual.get("chars", 0) or 0)
        provider_cost_eur = 0.0
        should_have_been = 0.0
        try:
            price = mod.compute_user_price_eur(
                eng.price_units(actual, _tts_engines.listino_chars(job, metered_chars)), language)
            provider_cost_eur = _tts_engines.direct_cost_usd(actual, price) * float(
                pricing_common.usd_eur_rate())
            should_have_been = float(price.get("user_price_eur", 0.0) or 0.0)
        except Exception:
            provider_cost_eur = 0.0
            should_have_been = 0.0
        delta_eur = round(should_have_been - charged, 4)
        delta_pct = round((delta_eur / provider_cost_eur * 100), 2) if provider_cost_eur > 0 else 0.0
        # Costo provider STIMATO (EUR) dallo snapshot pre-generazione, se presente
        # (lockato in /api/optimize o popolato nel path auto-gen). Parita' col
        # campo `google_cost_eur_est` dell'audit Gemini; i *_tokens_est /
        # audio_seconds_est non si applicano ai modelli a caratteri e
        # restano 0. Nessuna stima disponibile -> 0.0 (invariato).
        _est = job.get(eng.estimate_key) or {}
        provider_cost_eur_est = 0.0
        try:
            _cost_usd_est = float(_est.get("cost_usd", 0.0) or 0.0)
            if _cost_usd_est > 0:
                provider_cost_eur_est = round(
                    _cost_usd_est * float(pricing_common.usd_eur_rate()), 4)
        except Exception:
            provider_cost_eur_est = 0.0
        rec = {
            "job_id": job_id,
            "provider": engine,
            "voice_clone_id": _audit_voice_clone_id(voice_id, job_id, outcome),
            "model_key": model_key,
            "language": language or "",
            **_rate_audit_fields(job),
            "chars_total": int(actual.get("chars", 0) or 0),
            "billable_chars": metered_chars,
            "input_tokens_est": 0,
            "input_tokens_actual": 0,
            "output_tokens_est": 0,
            "output_tokens_actual": 0,
            "audio_seconds_est": 0.0,
            "audio_seconds_actual": round(float(actual.get("audio_seconds", 0) or 0), 2),
            "google_cost_eur_est": provider_cost_eur_est,
            "google_cost_eur_actual": round(provider_cost_eur, 4),
            "user_price_eur_charged": charged,
            "user_price_eur_should_have_been": round(should_have_been, 2),
            "delta_eur": delta_eur,
            "delta_pct": delta_pct,
            "margin_eur_actual": round(charged - provider_cost_eur, 4),
            "combined_total_eur": pay["combined_total_eur"],
            "outcome": outcome,
            "payment_method": pay["payment_method"],
            "payment_token_short": pay["payment_token_short"],
            "payment_source": pay["payment_source"],
            "acquisition_source": pay["acquisition_source"],
        }
        rec.update(_direct_usage_fields(actual))
        _common_audit_tail(rec, job)
        # Stessa soglia del listino del motore: la copia locale di Speechify
        # aveva default 0.40 contro 0.50 e divergeva dal prezzo applicato.
        _finish_audit(job_id, job, rec, engine, _est, mod.free_threshold_eur(),
                      should_have_been=should_have_been, pay=pay, label=engine.capitalize())
    except Exception as e:
        print(f"[{job_id}] {engine} audit write failed (non-fatal): {e}")


# Il dataset delle code tagliate e' un file a parte, non una colonna in piu'
# nell'audit dei costi: quello ha una riga per job ed e' letto dagli
# aggregati, questo ne ha una per difetto e serve solo a guardarci dentro.
# Mensile e append-only come l'altro, sotto la stessa data dir.
def _data_dir_fn():
    return Path(_env_str("ABM_DATA_DIR", "."))


_code_tagliate_store = _MonthlyJsonl("voxcpm_code_tagliate", _data_dir_fn,
                                     keep_months=_jsonl_audit.audit_keep_months)
# I campi del giudizio del worker che valgono la pena di essere conservati,
# nell'ordine in cui si leggono. Fuori da questa lista non passa niente: il
# worker puo' aggiungere chiavi sue, e un dataset che cambia forma da solo non
# si analizza piu'.
_CODE_TAGLIATE_CAMPI = ("coda_attesa", "detto", "scoperti", "scoperti_grezzi",
                        "caduta", "silenzio_ms", "resa", "livello", "mozza",
                        "conclamato", "fioco", "numeri", "grafia", "sospetto")
# I campi scritti dall'app, non dal worker: dove sta la coda nel libro, per
# poterla ascoltare (vedi `_voxcpm_posiziona_code`).
_CODE_TAGLIATE_POSIZIONE = ("titolo", "inizio_s", "posizione_s",
                            "nel_capitolo_s")


def _voxcpm_posiziona_code(job, inizi_ms):
    """Dove sta nel libro ogni coda tagliata. Non fatale.

    `inizi_ms` mappa il primo chunk di un capitolo alla coppia (inizio del
    suo PCM nel libro, inizio del capitolo M4B), in millisecondi. Il capitolo
    M4B comincia prima del PCM — c'e' il silenzio d'apertura — e l'admin il
    capitolo lo apre dal lettore: gli servono entrambe le misure.

    Aggiunge a ogni riga `posizione_s` (dall'inizio del libro) e
    `nel_capitolo_s` (dall'inizio del capitolo). Le righe senza `inizio_s`
    (worker che non manda `chunk_samples`) restano senza: meglio nessun
    minuto che il minuto sbagliato.
    """
    try:
        for r in ((job.get("voxcpm_actual") or {}).get(
                "code_tagliate_dettaglio") or []):
            coppia = inizi_ms.get(r.get("testa"))
            if coppia is None or r.get("inizio_s") is None:
                continue
            pcm_ms, cap_ms = coppia
            pos = pcm_ms / 1000.0 + float(r["inizio_s"])
            r["posizione_s"] = round(pos, 1)
            r["nel_capitolo_s"] = round(pos - cap_ms / 1000.0, 1)
    except Exception as e:
        print(f"voxcpm: posizione delle code tagliate non calcolata "
              f"(non fatale): {e}")


def _write_voxcpm_tails_dataset(job_id, job, voice_id, language, outcome):
    """Una riga JSONL per ogni coda consegnata ancora tagliata. Non fatale.

    Il worker spende tutti i suoi giri su questi chunk e poi li consegna
    comunque: il conteggio nell'audit dice che il difetto c'e', ma non che
    cosa sia. Qui finisce il giudizio per esteso — la coda come l'avrebbe
    dovuta leggere e la coda come l'ASR l'ha sentita, affiancate — perche'
    senza vedere quelle due stringhe una accanto all'altra non si distingue
    una frase davvero mozza da un falso allarme del rilevatore, e tarare
    soglie alla cieca costa un giro di GPU per ogni ipotesi sbagliata.

    Scrive solo se c'e' qualcosa da scrivere: sui libri sani il file non
    nasce nemmeno.
    """
    from datetime import datetime, timezone

    try:
        righe = (job.get("voxcpm_actual") or {}).get(
            "code_tagliate_dettaglio") or []
        if not righe:
            return
        ts = datetime.now(timezone.utc).isoformat()
        blocco = []
        for r in righe:
            # `if ... is None` e non `or`: il capitolo 0 e il chunk 0
            # esistono, e un `or -1` li trasformerebbe in "non lo so".
            _cap = r.get("capitolo")
            _chk = r.get("chunk")
            # Voce campionata: il token e' un segreto, nel dataset va
            # l'etichetta (il clone si ritrova dal job nell'audit VoxCPM).
            rec = {"ts": ts, "job_id": job_id, "voice_id": _voice_for_log(voice_id),
                   "language": language, "outcome": outcome,
                   "capitolo": -1 if _cap is None else int(_cap),
                   "chunk": -1 if _chk is None else int(_chk)}
            for k in _CODE_TAGLIATE_CAMPI + _CODE_TAGLIATE_POSIZIONE:
                if k in r:
                    rec[k] = r[k]
            blocco.append(rec)
        _code_tagliate_store.append_many(blocco, add_ts=False)
    except Exception as e:
        print(f"[{job_id}] voxcpm tails dataset write failed (non-fatal): {e}")


def _write_voxcpm_audit(job_id, job, voice_id, language, outcome):
    """Append audit record al termine di un job VoxCPM. Best-effort, non fatale.

    Terzo `provider` dello stesso JSONL mensile: l'aggregato di
    `gemini_cost_audit` e' provider-agnostico e non va toccato. Il costo vivo
    va in `google_cost_eur_actual` per la stessa ragione per cui ce lo mette
    Speechify — il nome del campo e' storico, il significato e' "costo
    sostenuto dal backend".

    Il costo e' quello che RunPod fattura: i secondi di `executionTime` di
    ogni job alla tariffa della scheda, piu' i pochi secondi di avvio e di
    stacco dei worker che RunPod fattura attorno ai job `/run` (§17.7; il
    build del modello e' gia' nell'esecuzione); le richieste batch con lo
    sconto `batch_cost_factor`. Ci finiscono dentro anche i tentativi
    rimbalzati o falliti, che bruciano GPU senza consegnare un carattere —
    proprio il punto cieco del conto sui caratteri, che resta come ripiego
    per i job che le righe di fattura non ce l'hanno.

    `cost_basis` dice quale dei due ha fatto il conto, e i secondi restano
    scritti (`gpu_seconds`, `gpu_exec_seconds`, `gpu_cold_start_seconds`,
    `gpu_batch_exec_seconds`) con la tariffa e il fattore batch usati: se domani cambia il prezzo della scheda, l'audit
    storico si ricalcola senza rigenerare nulla.
    """
    try:
        if not _is_voxcpm_voice(voice_id):
            return
        actual = job.get("voxcpm_actual") or {}
        # --- Pagamento: stessa tasca premium job["payment"] degli altri due ---
        pay = _payment_audit_fields(job)
        charged = pay["charged"]

        # --- Costo GPU + prezzo "dovuto" sui caratteri effettivamente letti ---
        chars = int(actual.get("chars", 0) or 0)
        # Il cronometro dell'handler misura la sola sintesi: non vede
        # l'accensione ne' l'overhead di RunPod. E' salute del motore, non
        # una fattura, e resta a parte in `gpu_handler_seconds`.
        handler_seconds = round(float(actual.get("tts_seconds", 0) or 0), 2)
        cost_usd = 0.0
        should_have_been = 0.0
        cost_usd_mchar = 0.0
        try:
            price = voxcpm_tts.compute_user_price_eur(chars, language, voice_id)
            cost_usd_mchar = voxcpm_tts.cost_usd_per_mchar()
            # Costo sul lavoro fatto (anche i capitoli rifatti), dovuto sul
            # libro: vedi `tts_engines.listino_chars`.
            cost_usd = float(price.get("cost_usd", 0.0) or 0.0)
            should_have_been = float(voxcpm_tts.compute_user_price_eur(
                _tts_engines.listino_chars(job, chars), language, voice_id).get(
                    "user_price_eur", 0.0) or 0.0)
        except Exception:
            cost_usd = 0.0
            should_have_been = 0.0

        # Le righe di fattura vincono sulla stima quando ci sono. Quando non
        # ci sono — un job cominciato prima di questa versione — resta la
        # stima: uno zero leggerebbe come margine pieno su un lavoro che
        # invece e' costato.
        fattura = {}
        try:
            fattura = voxcpm_tts.gpu_cost_usd(actual.get("runpod") or [])
        except Exception:
            fattura = {}
        cost_basis = "chars"
        gpu_seconds = handler_seconds
        if fattura.get("jobs"):
            cost_basis = "gpu_seconds"
            cost_usd = float(fattura.get("cost_usd", 0.0) or 0.0)
            gpu_seconds = float(fattura.get("gpu_seconds", 0.0) or 0.0)
        try:
            provider_cost_eur = round(
                cost_usd * float(pricing_common.usd_eur_rate()), 4)
        except Exception:
            provider_cost_eur = 0.0

        # Costo provider STIMATO (EUR) dallo snapshot pre-generazione, se
        # presente (lockato in /api/optimize o popolato nel path auto-gen).
        # Stessa parita' con `_write_speechify_audit`: audio_seconds_est non
        # si applica a VoxCPM (modello char-based, nessuna stima di durata)
        # e resta 0. Nessuna stima disponibile -> 0.0 (invariato).
        _vox_est = job.get("voxcpm_estimate") or {}
        provider_cost_eur_est = 0.0
        try:
            _cost_usd_est = float(_vox_est.get("cost_usd", 0.0) or 0.0)
            if _cost_usd_est > 0:
                provider_cost_eur_est = round(
                    _cost_usd_est * float(pricing_common.usd_eur_rate()), 4)
        except Exception:
            provider_cost_eur_est = 0.0

        delta_eur = round(should_have_been - charged, 4)
        delta_pct = (round((delta_eur / provider_cost_eur * 100), 2)
                     if provider_cost_eur > 0 else 0.0)
        voice_clone_id = _audit_voice_clone_id(voice_id, job_id, outcome)

        rec = {
            "job_id": job_id,
            "provider": "voxcpm",
            "voice_clone_id": voice_clone_id,
            # "v2" il fast, "batch" il modello batch (anche con voce campionata).
            "model_key": voxcpm_tts.model_id(voice_id),
            # Come sono partiti i lotti, e per il batch quanto ha aspettato il
            # posto in ABM e quanto e' durato su RunPod: la base della stima
            # di consegna e del tetto `ABM_VOXCPM_BATCH_MAX_ACTIVE`.
            "transport": job.get("voxcpm_transport") or "run",
            "batch_queue_seconds": job.get("voxcpm_batch_queue_seconds"),
            "batch_seconds": job.get("voxcpm_batch_seconds"),
            "language": language or "",
            **_rate_audit_fields(job),
            "chars_total": chars,
            "billable_chars": chars,
            "input_tokens_est": 0,
            "input_tokens_actual": 0,
            "output_tokens_est": 0,
            "output_tokens_actual": 0,
            "audio_seconds_est": 0.0,
            "audio_seconds_actual": round(float(actual.get("audio_seconds", 0) or 0), 2),
            "google_cost_eur_est": provider_cost_eur_est,
            "google_cost_eur_actual": round(provider_cost_eur, 4),
            "user_price_eur_charged": charged,
            "user_price_eur_should_have_been": round(should_have_been, 2),
            "delta_eur": delta_eur,
            "delta_pct": delta_pct,
            "margin_eur_actual": round(charged - provider_cost_eur, 4),
            "combined_total_eur": pay["combined_total_eur"],
            "outcome": outcome,
            "payment_method": pay["payment_method"],
            "payment_token_short": pay["payment_token_short"],
            "payment_source": pay["payment_source"],
            "acquisition_source": pay["acquisition_source"],
            # Specifici di VoxCPM: la base per ricalcolare, e la salute del
            # worker (rimbalzi e capitoli rifatti) accanto al costo.
            "gpu_seconds": gpu_seconds,
            "gpu_handler_seconds": handler_seconds,
            "gpu_exec_seconds": float(fattura.get("exec_seconds", 0.0) or 0.0),
            "gpu_cold_start_seconds": float(
                fattura.get("cold_start_seconds", 0.0) or 0.0),
            "gpu_queue_seconds": float(fattura.get("queue_seconds", 0.0) or 0.0),
            "gpu_cold_starts": int(fattura.get("cold_starts", 0) or 0),
            "gpu_jobs_billed": int(fattura.get("jobs", 0) or 0),
            "gpu_card": fattura.get("gpu", "") or "",
            "gpu_usd_per_hour": float(fattura.get("usd_per_hour", 0.0) or 0.0),
            # La parte eseguita in batch e lo sconto applicato: senza, un
            # fattore rivisto non si potrebbe riportare sullo storico.
            "gpu_batch_exec_seconds": float(
                fattura.get("batch_exec_seconds", 0.0) or 0.0),
            "gpu_batch_cost_factor": fattura.get("batch_cost_factor"),
            "cost_usd_actual": round(cost_usd, 6),
            "cost_basis": cost_basis,
            "cost_usd_per_mchar": cost_usd_mchar,
            "worker_jobs": int(actual.get("jobs", 0) or 0),
            "worker_redone": int(actual.get("redone", 0) or 0),
            "worker_bounced": int(actual.get("bounced", 0) or 0),
            "worker_failed_chunks": int(actual.get("failed_chunks", 0) or 0),
            "worker_code_tagliate": int(actual.get("code_tagliate", 0) or 0),
            # I ritentativi delle code tagliate, come li conta il worker.
            # `sospetti` sono quelli giudicati necessari, `rinunciati` quelli
            # mai tentati perche' erano troppi, `code_tagliate` quelli
            # rimasti difettosi alla consegna (rinunciati compresi): i
            # riusciti si ricavano per differenza, e nessuno dei tre da'
            # solo la misura giusta.
            "worker_verify_chunks": int(actual.get("verifica_chunk", 0) or 0),
            "worker_verify_sospetti": int(
                actual.get("verifica_sospetti", 0) or 0),
            "worker_verify_rinunciati": int(
                actual.get("verifica_rinunciati", 0) or 0),
            "worker_verify_giri": int(actual.get("verifica_giri", 0) or 0),
            # La progressione del recupero: quanti chunk sono rientrati al
            # primo giro, quanti al secondo, e cosi' via. E' la sola misura
            # che dice se un giro in piu' pagherebbe — `code_tagliate` conta
            # chi non e' rientrato, non chi sarebbe rientrato. Lista vuota
            # sui worker che non la mandano: zeri direbbero un'altra cosa.
            "worker_verify_rientri": [
                int(x or 0) for x in (actual.get("verifica_rientri") or [])],
            # Gli allarmi che la regola dei numeri ha spento prima che
            # diventassero ritentativi. Non sono difetti evitati: sono
            # difetti che non c'erano.
            "worker_verify_numerali": int(
                actual.get("verifica_numerali", 0) or 0),
            "worker_verify_falsi_numerali": int(
                actual.get("verifica_falsi_numerali", 0) or 0),
            # Lo stesso per la regola della grafia: gli allarmi spenti perche'
            # l'ASR aveva scritto la stessa coda in un altro modo («di se»
            # dove il testo dice «disse»). Vale la pena contarli a parte dai
            # numerali: sono due difetti diversi del riconoscitore, e se una
            # lingua nuova ne facesse impazzire uno solo, il totale unico non
            # lo direbbe.
            "worker_verify_falsi_grafia": int(
                actual.get("verifica_falsi_grafia", 0) or 0),
            # Il rovescio di quella regola: le code che la prova della parola
            # assolveva e che dal 4 ottobre 2026 il worker ricompra lo stesso
            # («controcult» per «controcultura»). `dubbi` quante erano,
            # `dubbi_chiariti` quante un take nuovo ha letto per intero. Chi
            # resta in dubbio non e' in `worker_code_tagliate`: la differenza
            # fra i due e' la sola traccia dei tagli veri che passano.
            "worker_verify_dubbi": int(actual.get("verifica_dubbi", 0) or 0),
            "worker_verify_dubbi_chiariti": int(
                actual.get("verifica_dubbi_chiariti", 0) or 0),
            # Le trascrizioni della coda in cui Whisper ripeteva un pezzo che
            # il testo non ripete («della L'Ori de L'Ori» per «della loro
            # ideologia.», 5 ottobre 2026): il loop e' la firma di un audio
            # interrotto, e dal worker 73a455c non copre piu' la parola
            # mancante. Conta le trascrizioni, rigenerazioni comprese.
            "worker_verify_ripetizioni": int(
                actual.get("verifica_ripetizioni", 0) or 0),
            # Chunk a silenzio ricuciti rimandando solo loro, e quanti dei
            # caduti erano scaduti (oltre il tetto del chunk) e non in errore.
            "worker_silences_patched": int(
                actual.get("silenzi_rattoppati", 0) or 0),
            "worker_chunk_timeouts": int(actual.get("chunk_scaduti", 0) or 0),
        }
        _common_audit_tail(rec, job)
        _finish_audit(job_id, job, rec, "voxcpm", _vox_est, voxcpm_tts.free_threshold_eur(),
                      should_have_been=should_have_been, pay=pay, label="VoxCPM")
        # Dopo l'audit e non al posto suo: sono due file con due scopi, e il
        # secondo non deve poter far mancare il primo.
        _write_voxcpm_tails_dataset(job_id, job, voice_id, language, outcome)
    except Exception as e:
        print(f"[{job_id}] voxcpm audit write failed (non-fatal): {e}")


def _write_translation_audit(job_id, job, *, backend, model, source_lang,
                             target_lang, optimize, chars_total,
                             usage_report, outcome,
                             fallback_usage_report=None):
    """Append record audit al termine (o interruzione) di un job di traduzione.

    Best-effort/non-fatale. Costo LLM stimato dai token reali dell'UsageTracker
    (payment._translation_provider_cost_eur) e salvato sotto la chiave
    provider-agnostica `google_cost_eur_actual`, cosi' gli aggregati e
    _apply_cancel_effective si riusano invariati. Il ricavo effettivo per gli
    esiti *_refunded viene azzerato a lettura da _apply_cancel_effective.
    """
    try:
        ur = usage_report or {}
        prompt_tokens = int(ur.get("prompt_tokens", 0) or 0)
        completion_tokens = int(ur.get("completion_tokens", 0) or 0)
        tokens_estimated = bool(ur.get("estimated", False))
        cost_eur = payment._translation_provider_cost_eur(
            prompt_tokens, completion_tokens)
        # Chunk ripiegati: tariffa del provider di ripiego, sommata nel
        # costo totale (chiave provider-agnostica).
        fr = fallback_usage_report or {}
        fb_cost_eur = 0.0
        if fr.get("calls"):
            fb_cost_eur = payment._translation_provider_cost_eur(
                int(fr.get("prompt_tokens", 0) or 0),
                int(fr.get("completion_tokens", 0) or 0), role="fallback")
            cost_eur += fb_cost_eur

        # --- Pagamento (stessa tasca job["payment"], fallback legacy) ---
        pay = job.get("payment") or {}
        charged = float(pay.get("total_eur", 0) or 0)
        payment_method = pay.get("method", "") or ""
        payment_source = pay.get("source", "") or ""
        payment_token_full = pay.get("token", "") or ""
        if charged <= 0:
            _legacy_amt = float(job.get("payment_amount_eur", 0) or 0)
            if _legacy_amt > 0:
                charged = _legacy_amt
                payment_method = job.get("payment_type", "") or payment_method
                payment_token_full = job.get("payment_token", "") or payment_token_full
                payment_source = payment_source or "legacy_fallback"
        if payment_token_full:
            payment_token_short = (payment_token_full[:8] + "..."
                                   if len(payment_token_full) > 12
                                   else payment_token_full)
        else:
            payment_token_short = ""

        # Prezzo "dovuto" secondo il modello di pricing traduzione, sui char
        # effettivamente tradotti (+AI se attiva).
        est = payment.translation_estimate_for_job(job, chars_total, optimize=optimize)
        should_have_been = float(est.get("due_eur", 0.0) or 0.0)
        delta_eur = round(should_have_been - charged, 4)

        rec = {
            "job_id": job_id,
            "backend": backend or "",
            "model_key": model or "",
            "source_lang": (source_lang or "").lower(),
            "target_lang": (target_lang or "").lower(),
            "optimize": bool(optimize),
            "chars_total": int(chars_total or 0),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "tokens_estimated": tokens_estimated,
            "google_cost_eur_actual": round(cost_eur, 6),
            "user_price_eur_charged": round(charged, 4),
            "user_price_eur_should_have_been": round(should_have_been, 2),
            "delta_eur": delta_eur,
            "margin_eur_actual": round(charged - cost_eur, 4),
            "payment_method": payment_method,
            "payment_token_short": payment_token_short,
            "payment_source": payment_source,
            "outcome": outcome,
        }
        if (job.get("tr_blocked_chunks") or job.get("tr_primary_failed_chunks")
                or fr.get("calls")):
            rec.update({
                "blocked_chunks": int(job.get("tr_blocked_chunks", 0) or 0),
                "primary_failed_chunks": int(job.get("tr_primary_failed_chunks", 0) or 0),
                "fallback_model": job.get("tr_fallback_model", "") or "",
                "fallback_chunks": int(job.get("tr_fallback_chunks", 0) or 0),
                "fallback_prompt_tokens": int(fr.get("prompt_tokens", 0) or 0),
                "fallback_completion_tokens": int(fr.get("completion_tokens", 0) or 0),
                "fallback_cost_eur": round(fb_cost_eur, 6),
            })
        translation_cost_audit.append_record(rec)
    except Exception as e:
        print(f"[{job_id}] translation audit write failed (non-fatal): {e}")


def _write_optimization_audit(job_id, job, *, language, chars_total, outcome):
    """Append record audit al termine (o interruzione) di un'ottimizzazione AI.

    Best-effort/non-fatale. Costo LLM dai token reali di job["opt_usage"]
    (fallback stima-da-caratteri se estimated). Revenue = quota LLM del
    pagamento: job["payment"]["llm_eur"] se il pagamento e' combinato
    (voci premium + AI), altrimenti job["payment"]["total_eur"] (optimize
    standalone). Salva combined_total_eur = totale premium dell'intera
    transazione, cosi' _compute_paypal_fee_eur ripartisce la fee fissa.
    """
    try:
        ur = job.get("opt_usage") or {}
        prompt_tokens = int(ur.get("prompt_tokens", 0) or 0)
        completion_tokens = int(ur.get("completion_tokens", 0) or 0)
        tokens_estimated = bool(ur.get("estimated", False))
        # Fallback stima-da-caratteri se il provider non ha emesso usage.
        if tokens_estimated or (prompt_tokens == 0 and completion_tokens == 0):
            ct = int(chars_total or 0)
            streamed = int(job.get("opt_streamed_chars", 0) or 0)
            prompt_tokens = prompt_tokens or (ct // 4)
            completion_tokens = completion_tokens or ((streamed or ct) // 4)
            tokens_estimated = True
        cost_eur = payment._optimization_provider_cost_eur(
            prompt_tokens, completion_tokens)

        pay = job.get("payment") or {}
        total_eur = float(pay.get("total_eur", 0) or 0)
        llm_eur = pay.get("llm_eur")
        payment_method = pay.get("method", "") or ""
        payment_source = pay.get("source", "") or ""
        payment_token_full = pay.get("token", "") or ""
        if llm_eur is not None:
            # Pagamento combinato: la quota LLM e' isolata; combined = TTS + LLM.
            charged = float(llm_eur or 0)
            combined_total = round(total_eur + charged, 4)
        else:
            # Optimize standalone: total_eur È la quota LLM.
            charged = total_eur
            if charged <= 0:
                _legacy = float(job.get("payment_amount_eur", 0) or 0)
                if _legacy > 0:
                    charged = _legacy
                    payment_method = job.get("payment_type", "") or payment_method
                    payment_token_full = job.get("payment_token", "") or payment_token_full
                    payment_source = payment_source or "legacy_fallback"
            combined_total = round(charged, 4)
        if payment_token_full:
            payment_token_short = (payment_token_full[:8] + "..."
                                   if len(payment_token_full) > 12
                                   else payment_token_full)
        else:
            payment_token_short = ""

        _lp_shb = payment.llm_price_eur(chars_total,
                                        is_combined=(llm_eur is not None))
        # Standalone (llm_eur is None): il floor minimo parametrico alza il prezzo
        # atteso, coerente con quanto effettivamente incassato. Combinato: la
        # quota LLM non ha floor, resta la stima grezza. Fonte unica:
        # payment.llm_price_eur.
        should_have_been = _lp_shb["due_eur"]
        delta_eur = round(should_have_been - charged, 4)

        rec = {
            "job_id": job_id,
            "model_key": LLM_MODEL,
            "language": (language or "").lower(),
            "chars_total": int(chars_total or 0),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "tokens_estimated": tokens_estimated,
            "google_cost_eur_actual": round(cost_eur, 6),
            "user_price_eur_charged": round(charged, 4),
            "user_price_eur_should_have_been": round(should_have_been, 2),
            "delta_eur": delta_eur,
            "margin_eur_actual": round(charged - cost_eur, 4),
            "combined_total_eur": combined_total,
            "payment_method": payment_method,
            "payment_token_short": payment_token_short,
            "payment_source": payment_source,
            "outcome": outcome,
        }
        optimization_cost_audit.append_record(rec)
    except Exception as e:
        print(f"[{job_id}] optimization audit write failed (non-fatal): {e}")


# F1: finestra di "quiete" sotto cui un output senza marker .generation_complete
# è considerato ancora in scrittura (conversione in corso) e NON viene offloadato.
_OFFLOAD_QUIET_SEC = _env_int("ABM_OFFLOAD_QUIET_SEC", 180)


def _offload_to_cloud(job_id, output_dir, when):
    """Carica i file di output offloadable su cold storage e scrive il marker.
    No-op se il backend S3 non è configurato. Verifica l'esistenza remota
    prima di marcare: la finestra calda evacuerà il locale solo se il marker
    c'è, quindi un upload fallito NON porta mai a perdita di file.

    Idempotente: i file già presenti su cold sono saltati (no re-upload), così
    può essere richiamato da un pass di riconciliazione senza costi inutili.
    NON è mai silenzioso: ogni esito (skip, partial, complete) viene loggato —
    un no-op silenzioso lasciava i job PREMIUM senza copia cold e senza traccia.
    Ritorna True se al termine il marker .cloud_uploaded è stato scritto."""
    if not storage_backend.is_enabled():
        return False
    od = Path(output_dir)
    if not od.exists():
        print(f"[{job_id}] cloud offload skip: output_dir mancante ({output_dir})", flush=True)
        return False
    offloadable = [f for f in od.rglob("*")
                   if f.is_file() and storage_tiering.is_offloadable(f.name)]
    if not offloadable:
        print(f"[{job_id}] cloud offload skip: nessun file offloadable in {output_dir}", flush=True)
        return False
    # F1 — NON offloadare un output mentre la conversione è ancora in corso.
    # Causa dell'incidente cold: lo sweep di reconcile copiava un .m4b mid-write
    # (atom moov non ancora scritto da ffmpeg) e l'idempotenza per-nome bloccava
    # poi il ricarico della versione completa. Si procede solo se:
    #   - marker .generation_complete presente (scritto a COMPLETE, dopo la
    #     conversione: i file sono finalizzati), OPPURE
    #   - (fallback per output pre-marker) nessun file offloadable è stato scritto
    #     negli ultimi _OFFLOAD_QUIET_SEC: ffmpeg in scrittura lascia mtime fresco.
    if storage_tiering.generation_complete_at(od) is None:
        try:
            newest = max(f.stat().st_mtime for f in offloadable)
        except OSError:
            newest = when
        quiet = when - newest
        if quiet < _OFFLOAD_QUIET_SEC:
            print(f"[{job_id}] cloud offload SKIP (generazione non conclusa): "
                  f"no marker .generation_complete e ultimo write {quiet:.0f}s fa "
                  f"< {_OFFLOAD_QUIET_SEC}s — {output_dir}", flush=True)
            return False
    all_ok = True
    uploaded_any = False
    for f in offloadable:
        key = storage_tiering.key_for_path(str(f))
        if not key:
            continue
        # F2 — idempotenza per CONTENUTO, non per nome: salta l'upload solo se la
        # copia cold ha la STESSA dimensione del locale. Un cold assente o più
        # piccolo (es. m4b troncato caricato mid-write da un vecchio offload)
        # viene RI-caricato, così l'idempotenza non blinda una copia corrotta.
        try:
            if storage_backend.object_size(key) == f.stat().st_size:
                uploaded_any = True
                continue
        except Exception:
            pass  # head fallita: procedi comunque con l'upload
        def _upload(_attempt, f=f, key=key):
            storage_backend.upload_file(str(f), key)
            if not storage_backend.object_exists(key):
                raise RuntimeError("upload riuscito ma oggetto assente su cold")

        try:
            _retry.retry_call(
                _upload, attempts=3, wait=1.0,   # backoff 1, 2 s solo tra i tentativi
                on_retry=lambda a, e, _w: print(f"[{job_id}] cloud offload error for {f.name} "
                                                f"(tentativo {a + 1}/3): {e}", flush=True))
            ok = True
        except Exception as e:      # noqa: BLE001 - esauriti i tentativi
            print(f"[{job_id}] cloud offload error for {f.name} (tentativo 3/3): {e}", flush=True)
            ok = False
        if ok:
            uploaded_any = True
        else:
            all_ok = False
    if all_ok and uploaded_any:
        storage_tiering.mark_cloud_uploaded(od, when)
        print(f"[{job_id}] cloud offload complete: {output_dir}", flush=True)
        return True
    print(f"[{job_id}] cloud offload INCOMPLETO (all_ok={all_ok}, "
          f"uploaded_any={uploaded_any}): {output_dir} — marker NON scritto, "
          f"verrà ritentato dal reconcile", flush=True)
    return False


def _spawn_cloud_offload(job_id, output_dir):
    """Avvia l'upload su cold storage in un thread daemon: non blocca l'email
    di completamento né il ritorno di run_generation. La finestra calda serve
    nel frattempo i file da locale."""
    if not storage_backend.is_enabled():
        return
    threading.Thread(
        target=_offload_to_cloud,
        args=(job_id, output_dir, time.time()),
        daemon=True,
    ).start()


class _GeminiQualityAbort(Exception):
    """Sollevata dal loop di generazione Gemini per abortire PRECOCEMENTE un job
    palesemente compromesso (troppi chunk silenziati su un campione iniziale),
    senza macinare l'intero libro prima del refund. Vedi early-abort."""
    def __init__(self, failed, processed):
        super().__init__(f"gemini quality abort: {failed}/{processed}")
        self.failed = failed
        self.processed = processed


class _EdgeAllFailedAbort(Exception):
    """Sollevata dal loop di generazione edge quando i primi chunk sono tutti
    falliti e il servizio funziona per gli altri job (vedi
    `edge_engine.should_abort_job`): il job si chiude con la stessa uscita
    di "tutti i chunk falliti" senza sintetizzare il resto del libro."""
    def __init__(self, failed, processed):
        super().__init__(f"edge all failed: {failed}/{processed}")
        self.failed = failed
        self.processed = processed


class _AssemblyError(Exception):
    """Sollevata quando il montaggio finale dell'audio non produce un file integro.

    I chunk TTS possono essere tutti corretti e l'assembly fallire comunque
    (encode ucciso, disco pieno, output troncato). L'audio parziale NON e'
    consegnabile: sollevando qui si entra nel path di errore + rimborso invece
    di spedire all'utente mezzo audiolibro presentato come completo.
    """


class _StaleAssemblyError(Exception):
    """L'assembly di questa epoch non ha piu' titolarita' sul job.

    L'attesa in coda degli encode finali puo' durare minuti (osservati 618s con
    9 job in fila): in quella finestra il job puo' essere rigenerato dall'utente
    (bump di `gen_epoch`) o la sua entry puo' essere rimossa dal cleanup. Il
    thread che ottiene lo slot dopo non deve piu' scrivere nulla, ne' toccare lo
    stato del job: nel caso reale del 23/08/2026 un assembly di una epoch
    cancellata ha ottenuto lo slot due secondi DOPO il COMPLETE della epoch
    successiva, e' morto su ENOENT ed ha declassato a `error` un audiolibro gia'
    prodotto — l'utente ha ricevuto tre 404 sul download.
    """


def _early_abort_params():
    """(ratio, min_chunks) per l'early-abort Gemini. ratio>1 disabilita."""
    try:
        ratio = _env_float("ABM_GEMINI_EARLY_ABORT_RATIO", 0.30)
    except (TypeError, ValueError):
        ratio = 0.30
    try:
        min_chunks = _env_int("ABM_GEMINI_EARLY_ABORT_MIN_CHUNKS", 15)
    except (TypeError, ValueError):
        min_chunks = 15
    return ratio, max(1, min_chunks)


def _failed_chunk_retry_params():
    """(round, pausa_s) del ripasso dei chunk falliti a fine sintesi.
    0 round = ripasso spento. La pausa del round k e' k * pausa_s."""
    return (max(0, _env_int("ABM_FAILED_CHUNK_RETRY_ROUNDS", 2)),
            max(0.0, _env_float("ABM_FAILED_CHUNK_RETRY_PAUSE_SEC", 30.0)))


# Writer di audit per motore premium: un posto solo invece di una scala
# if/elif in ogni punto di uscita (completato, tutti i chunk falliti, nessun
# output, annullato, eccezione).
# Nomi, non funzioni: risolti a ogni chiamata nel modulo, cosi' i test che
# sostituiscono `_write_voxcpm_audit` & co. vengono visti anche da qui.
_PREMIUM_AUDIT = {name: eng.audit_writer for name, eng in _tts_engines.ENGINES.items()}


def _premium_name(engine):
    """`engine` se e' un motore del registro, "" per Edge/Google."""
    return engine if engine in _tts_engines.PREMIUM else ""


def _all_chunks_failed_exit(job_id, job, voice, info, engine, failed, total):
    """F3 — Guardia output muto (qualsiasi engine tranne Gemini, che ha il suo
    controllo di qualita'): se TUTTI i chunk sono falliti il file sarebbe
    silenzio puro, non l'audiolibro richiesto. Consegnarlo via email (status
    'partial') significa spedire all'utente un m4b completamente muto. Tipico
    di un job mis-instradato dal recovery (voce vuota -> "Invalid voice ''" su
    ogni chunk) o di un testo che la voce non legge (uzbeko cirillico,
    02/11/2026). Errore + rimborso, MAI consegnare. `total` sono i chunk del
    libro o, sull'interruzione anticipata edge, quelli gia' processati."""
    _set_job_status(job, "error")
    _user_msg = (
        "Generazione interrotta: nessun segmento audio è stato sintetizzato "
        "correttamente (voce non valida o servizio TTS non disponibile). "
        "L'audio sarebbe stato completamente muto: rimborso integrale già emesso."
    )
    job["error"] = _user_msg
    job["user_facing_error"] = _user_msg
    print(f"[{job_id}] ALL CHUNKS FAILED ({failed}/{total}) "
          f"engine={engine} -> error + refund, nessuna consegna.")
    _eng = _premium_name(engine)
    if _eng:
        # Motore premium: il pagamento vive in job["payment"] (stessa
        # tasca di Gemini); chiusura unica con audit, rimborso, avvisi
        # a utente e admin, pending (prima: solo rimborso e audit).
        _premium_fail(job_id, job, voice, info, _eng,
                      "failed_all_chunks_refunded",
                      f"all_chunks_failed: {failed}/{total}",
                      reason_detail=f"all chunks failed ({failed}/{total})",
                      chunks_total=total, chunks_failed=failed)
        return
    # Edge: tasca LLM (payment_amount_eur), non job["payment"].
    _refund_llm_unless_delivered(job_id, job, f"all_chunks_failed: {failed}/{total}")
    _mark_pending_failed(job_id, "failed_all_chunks_refunded")


def _write_premium_audit(job_id, job, voice, info, outcome, engine):
    """Scrive l'audit del motore premium `engine` (no-op per "" ), mai fatale:
    l'audit non deve fermare rimborso e notifiche che seguono."""
    writer = globals().get(_PREMIUM_AUDIT.get(engine, ""))
    if writer is None:
        return
    try:
        writer(job_id, job, voice, _audit_language(job, info), outcome)
    except Exception as e:      # noqa: BLE001
        print(f"[{job_id}] {engine} audit failed (non-fatal): {e}")


def _premium_fail(job_id, job, voice, info, engine, outcome, refund_reason, *,
                  kind="generic", reason_detail="", notify_reason=None, failure_kind=None,
                  is_quota=True, pay=True, chunks_total=None, chunks_failed=None, notify=None):
    """Chiusura unica di un job premium fallito (E1d2, 2026-10-09): audit del
    motore (`outcome`), rimborso integrale sulla tasca job["payment"]
    (ottimizzazione AI compresa, `refund_reason`), email + push all'utente
    (copy Gemini per Gemini: `notify_reason`/`failure_kind`/`is_quota`; copy
    premium con il buono per Speechify e VoxCPM), allerta admin (`kind`,
    `reason_detail`, conteggi chunk), descrittore pending marcato `outcome`.
    Ogni passo e' non-fatale e non blocca i successivi. `pay=False` (job
    gratuito): niente rimborso ne' email utente, resta l'allerta admin.
    `notify(refund)` sostituisce l'avviso utente standard (preflight: email
    di sovraccarico con il tempo di attesa). Prima ogni uscita (eccezione, quota/budget, qualita', tutti i chunk
    falliti, nessun output) rifaceva la sequenza a modo suo, e su nessun
    output / tutti i chunk falliti Speechify e VoxCPM non avvisavano ne'
    utente ne' admin. Ritorna l'esito del rimborso (o None)."""
    _write_premium_audit(job_id, job, voice, info, outcome, engine)
    refund = None
    if pay:
        try:
            refund = _refund_gemini_payment(job_id, job, refund_reason)
        except Exception as _ref_err:
            print(f"[{job_id}] {engine} refund failed (non-fatal): {_ref_err}")
        try:
            if notify is not None:
                notify(refund)
            elif engine == "gemini":
                _notify_user_gemini_job_failed(job_id, job, notify_reason or refund_reason,
                                               is_quota=is_quota, failure_kind=failure_kind)
            else:
                _notify_user_premium_job_failed(job_id, job, refund)
        except Exception as _notif_err:
            print(f"[{job_id}] User notification failed (non-fatal): {_notif_err}")
    try:
        _admin_alert_gemini_failure(
            job_id, job, kind=kind, audit_outcome=outcome, reason_detail=reason_detail,
            chunks_total=chunks_total, chunks_failed=chunks_failed,
        )
    except Exception as _al_err:
        print(f"[{job_id}] Admin alert failed (non-fatal): {_al_err}")
    _mark_pending_failed(job_id, outcome)
    return refund


def _notify_user_preflight_blocked(job_id, job, info, pf):
    """Email di sovraccarico (con tempo di attesa e buono) a chi ha pagato un
    job Gemini bloccato dal preflight di budget. Destinatario: email del
    pagamento (voucher o PayPal). Non-fatal (chiamata da `_premium_fail`)."""
    payment_meta = job.get("payment") or {}
    amt = float(payment_meta.get("total_eur", 0) or 0)
    amt += float(job.get("refund_llm_eur", 0) or 0)
    method = payment_meta.get("method", "")
    tok = payment_meta.get("token")
    _email_to = ""
    _email_to = payment.email_for_token(tok) if method in ("voucher", "paypal") else ""
    try:
        _book_title = getattr(info, "title", "") or job.get("original_filename", "")
    except Exception:
        _book_title = job.get("original_filename", "")
    if _email_to and amt > 0:
        email_service._send_gemini_overload_email(
            _email_to, amt, _book_title,
            voucher_code=job.get("refund_voucher_code"),
            retry_after_sec=(pf or {}).get("retry_after_sec", 0),
            lang=job.get("browser_lang") or job.get("notify_lang") or "it",
        )


def _premium_job_failed(job_id, job, voice, info, e, engine):
    """Job premium Speechify/VoxCPM caduto con un'eccezione: `_premium_fail`
    con esito `failed_refunded`."""
    return _premium_fail(job_id, job, voice, info, engine, "failed_refunded", f"failed: {e}",
                         reason_detail=f"{engine} {type(e).__name__}: {str(e)[:300]}")


def _gemini_quality_refund(job_id, job, voice, info, failed_chunks, total_chunks, early=False):
    """Path unico di fallimento-qualita' Gemini: status error + refund integrale +
    notifica utente + alert admin (con marker forense) + mark pending failed.

    Usato sia a fine generazione (valutazione su tutti i chunk) sia dall'early-abort
    (valutazione sul campione processato). `total_chunks` è il denominatore del
    ratio: totale del piano a fine loop, chunk processati in early-abort."""
    _tot = max(1, int(total_chunks))
    _ratio = failed_chunks / _tot
    _tag = " [early-abort]" if early else ""
    # Job gratuito (sotto soglia free: nessun token/addebito): non esiste alcun
    # rimborso da emettere, quindi l'esito NON va etichettato `*_refunded` — sarebbe
    # una menzogna ad audit/alert/forense e verrebbe contato come rimborso nei ricavi
    # admin. In tal caso saltiamo i path di refund/notifica-utente (comunque no-op
    # per paid<=0) e usiamo un outcome distinto `failed_quality_free`. L'alert admin
    # resta (un falso positivo del quality-gate va comunque segnalato).
    # Vedi incidente J60AttINoOwjJZyIpBX3IA (2026-07).
    _pay = job.get("payment") or {}
    _is_free = (not _pay.get("token")) or float(_pay.get("total_eur", 0) or 0) <= 0
    _outcome = "failed_quality_free" if _is_free else "failed_quality_refunded"
    _set_job_status(job, "error")
    _tail = (" L'audio risultante sarebbe stato incompleto: nessun addebito effettuato."
             if _is_free else
             " L'audio risultante sarebbe stato incompleto: rimborso integrale gia' emesso.")
    _user_msg = (
        f"Generazione interrotta: {failed_chunks}/{_tot} segmenti "
        f"({_ratio:.1%}) non sintetizzati correttamente.{_tail}"
    )
    job["error"] = _user_msg
    job["user_facing_error"] = _user_msg
    job["failed_chunks_ratio"] = round(_ratio, 4)
    job["total_chunks"] = _tot
    print(f"[{job_id}] Gemini job FAILED for quality "
          f"({failed_chunks}/{_tot}={_ratio:.1%}){_tag} -> "
          f"{'no charge (free job)' if _is_free else 'full refund triggered'}.")
    _premium_fail(job_id, job, voice, info, "gemini", _outcome,
                  f"quality_failed: {failed_chunks}/{_tot}", kind="quality", pay=not _is_free,
                  notify_reason="quality_failed", failure_kind="quality",
                  reason_detail=f"{failed_chunks}/{_tot} chunk silenziati ({_ratio:.1%}){_tag}",
                  chunks_total=_tot, chunks_failed=failed_chunks)


def _record_gemini_chunk_failure(job, job_id, work_dir, idx, block, failure_info):
    """Logga (con job_id) e PERSISTE il motivo del silenziamento di un chunk Gemini.

    Senza questo, il fallback a silenzio era muto anche nei log: le righe
    `[gemini-tts] WARNING ...` non portano il job_id, quindi sparivano dai
    forensi job-scoped (e dal bundle forense). Scrive una riga in
    `<work_dir>/gemini_failures.jsonl` — incluso automaticamente nello zip
    forense (os.walk della work_dir) — e accumula in job["failed_chunk_details"].
    """
    fi = failure_info if isinstance(failure_info, dict) else {}
    reason = fi.get("reason", "unknown")
    detail = fi.get("detail", "")
    text = (block or {}).get("text", "") or ""
    preview = text[:80].replace("\n", " ")
    rec = {
        "ts": time.time(),
        "chunk_index": idx,
        "chapter_index": (block or {}).get("chapter_index"),
        "chars": len(text),
        "reason": reason,
        "detail": detail,
        "preview": preview,
    }
    print(f"[{job_id}] Gemini chunk {idx} SILENCED: reason={reason} "
          f"chars={len(text)} detail={detail[:120]} preview=\"{preview}\"", flush=True)
    try:
        job.setdefault("failed_chunk_details", []).append(rec)
    except Exception:
        pass
    try:
        import json as _json
        with open(os.path.join(str(work_dir), "gemini_failures.jsonl"), "a",
                  encoding="utf-8") as _f:
            _f.write(_json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception as _e:
        print(f"[{job_id}] persist gemini_failures.jsonl failed (non-fatal): {_e}")


def _gemini_batch_pre_pass(plan, voice, rate, style, accent, work_dir, job_id,
                           reusable, cancelled=None, job=None):
    """Pre-sintesi Gemini in batch (solo catalogo: `gemini_batch.enabled`).

    Ritorna {indice_chunk: esito} dei chunk consegnati, col PCM gia' nel file
    del chunk: il giro sincrono li contabilizza come i suoi e rifa' gli altri.
    Restano fuori i chunk riusati e quelli che non stanno in una chiamata
    (vuoti o da spezzare, `gemini_single_call_text`). I batch in volo si
    persistono nel job e nel descrittore: dopo un riavvio si riprendono
    invece di ripagarli.
    """
    items = []
    for i, block in enumerate(plan):
        if i in reusable:
            continue
        testo = gemini_single_call_text(block["text"], voice)
        if testo is None:
            continue
        items.append({"key": i, "text": testo,
                      "dest": str(chunk_reuse.chunk_path(work_dir, i, "pcm")),
                      "prompt_path": str(work_dir / f"prompt{i+1}.txt")})
    if not items:
        return {}

    def _salva(in_corso):
        if job is None:
            return
        job["gemini_batches"] = in_corso
        try:
            pending_jobs.patch(job_id, {"gemini_batches": in_corso})
        except Exception as _e:
            print(f"[{job_id}] pending_jobs.patch (gemini_batches) failed (non-fatal): {_e}",
                  flush=True)

    def _conta(finiti, totali):
        if job is not None:
            job["progress_message"] = (f"Sintesi vocale in coda di lavorazione: "
                                       f"{finiti} di {totali} parti")

    print(f"[{job_id}] Gemini: {len(items)} chunk in batch", flush=True)
    try:
        esiti = gemini_batch.synthesize_batch(
            items, voice, work_dir=str(work_dir), style_instruction=style, rate=rate,
            accent_directive=accent, in_corso=(job or {}).get("gemini_batches"),
            on_in_corso=_salva, cancelled=cancelled, on_counts=_conta)
    except gemini_batch.GeminiBatchAnnullato:
        raise _CancelledError("Job cancelled") from None
    except Exception as e:      # noqa: BLE001 - il giro sincrono fa tutto
        print(f"[{job_id}] Gemini: batch non utilizzabile ({e}): tutti i chunk in sincrono",
              flush=True)
        return {}
    print(f"[{job_id}] Gemini: batch consegnati {len(esiti)}/{len(items)} chunk, "
          f"il resto in sincrono", flush=True)
    return esiti


def is_premium_job(job):
    """True se il job e' PREMIUM: voce a pagamento o pagamento incassato.

    Definizione unica, condivisa da priorita' di assembly e telemetria di
    carico: due criteri divergenti renderebbero i grafici free/premium
    incoerenti con le decisioni effettive della coda.
    """
    if not isinstance(job, dict):
        return False
    voice = (job.get("voice") or job.get("opt_voice") or "").strip()
    if _is_premium_voice(voice):
        return True
    if (job.get("payment_token") or "").strip():
        return True
    try:
        if float(job.get("payment_amount_eur") or 0) > 0:
            return True
    except (TypeError, ValueError):
        pass
    if (job.get("payment") or {}).get("token"):
        return True
    return False


def _wait_gen_slot(job, job_id, emit_progress=None):
    """Attende uno slot di generazione libero per il client del job.

    Usata dal solo ramo auto-gen (wizard ottimizza+genera), che chiama
    run_generation direttamente: senza questa attesa il tetto per-client
    esisterebbe solo su /api/generate. I job PREMIUM non hanno tetto e non
    attendono. L'attesa e' limitata a GEN_SLOT_WAIT_SEC: oltre quella soglia
    si genera comunque, perche' a valle di un'ottimizzazione gia' pagata
    rifiutare significherebbe distruggere lavoro dell'utente.

    Ritorna i secondi attesi (0.0 se non ha atteso).
    """
    cap_fn = _client_gen_cap_reached
    if cap_fn is None or GEN_SLOT_WAIT_SEC <= 0 or is_premium_job(job):
        return 0.0
    owner = job.get("gen_owner_cid") or job.get("client_id") or ""
    if not owner:
        return 0.0
    waited = 0.0
    notified = False
    poll = max(0.5, GEN_SLOT_POLL_SEC)
    while waited < GEN_SLOT_WAIT_SEC:
        if job.get("opt_cancelled") or job.get("cancelled"):
            break
        try:
            capped, active, cap = cap_fn(owner, job_id)
        except Exception as e:
            print(f"[{job_id}] check slot generazione fallito (non-fatale): {e}",
                  flush=True)
            break
        if not capped:
            break
        if not notified:
            notified = True
            print(f"[{job_id}] auto-gen in attesa di uno slot libero "
                  f"({active}/{cap} generazioni attive per il client)", flush=True)
            if emit_progress is not None:
                try:
                    emit_progress("Waiting for a free generation slot...", 0.95)
                except Exception:
                    pass
        time.sleep(poll)
        waited += poll
    if notified:
        print(f"[{job_id}] auto-gen: attesa slot conclusa dopo {waited:.0f}s"
              f"{' (timeout, procedo comunque)' if waited >= GEN_SLOT_WAIT_SEC else ''}",
              flush=True)
    return waited


def _assembly_priority(job):
    """PREMIUM o NORMAL nella coda degli encode FFmpeg.

    La CPU e' l'unica risorsa satura della macchina e la coda di assembly e'
    dove si accumula l'attesa (nel picco: mediana ~5 min, coda oltre i 20).
    Un job PREMIUM ha gia' consumato denaro dell'utente e credito del servizio
    presso il provider TTS: farlo aspettare dietro a una fila di conversioni
    gratuite e' il peggior uso possibile di quei minuti. Perdere tempo su un
    job free e' spiacevole, perderlo su uno pagato costa due volte.

    Premium = voce a pagamento (Gemini/Speechify) OPPURE job con un pagamento
    incassato (ottimizzazione AI sopra la soglia gratuita, o voucher speso):
    vedi `is_premium_job`, definizione unica per coda e telemetria.
    """
    return (assembly_queue.PRIORITY_PREMIUM if is_premium_job(job)
            else assembly_queue.PRIORITY_NORMAL)


def _assembly_stale_reason(job_id, job, my_epoch, work_dir):
    """Motivo per cui questo assembly non e' piu' titolare del job, o None.

    Da valutare DOPO l'attesa in coda: durante quei minuti il mondo cambia.
    Tre condizioni, tutte oggettive (mai l'heartbeat: un utente che ha chiuso
    la scheda non e' un buon motivo per buttare via una sintesi gia' fatta):

      - la entry nel registro non e' piu' questa (job purgato e/o ricreato);
      - `gen_epoch` e' avanzata: l'utente ha rigenerato, ed e' la epoch nuova
        a possedere lo stato del job e a doverlo consegnare;
      - la work_dir e' sparita sotto (purge per heartbeat perso): non c'e'
        piu' nulla da montare.

    Eccezione sull'ultimo punto: se il job ha un pagamento incassato ed e'
    ancora la epoch corrente, NON lo dichiariamo stale. Deve percorrere il
    path di errore normale, che rimborsa e notifica l'utente; uscire in
    silenzio lascerebbe un pagamento senza contropartita.
    """
    if _jobs.get(job_id) is not job:
        return "entry rimossa dal registro job"
    if job.get("gen_epoch", 0) != my_epoch:
        return (f"epoch superata (job={job.get('gen_epoch')}, mia={my_epoch}): "
                f"un'altra generazione possiede il job")
    if not os.path.isdir(str(work_dir)):
        if _assembly_priority(job) >= assembly_queue.PRIORITY_PREMIUM:
            return None
        return "work_dir rimossa durante l'attesa in coda"
    return None


def _acquire_assembly_slot(job_id, job, phase, my_epoch=None, work_dir=None):
    """Occupa uno slot di assembly, mostrando l'attesa nella barra di avanzamento.

    Gli encode FFmpeg finali sono l'unico lavoro davvero CPU-bound del job (la
    sintesi TTS e' remota): oltre `ABM_MAX_CONCURRENT_ASSEMBLY` in parallelo si
    ottengono solo encode piu' lenti e job vivi in RAM piu' a lungo. Senza
    questo messaggio la barra sembrerebbe piantata durante l'attesa.

    I job pagati scavalcano i gratuiti in coda (vedi `_assembly_priority`).

    `assembly_started_at` marca l'intera fase (attesa + encode) e sospende il
    purge per heartbeat perso: senza, il cleanup cancella la job dir mentre il
    thread e' fermo in fila e l'encode muore su ENOENT a slot ottenuto.
    Il flag viene tolto dal release (vedi `_release_assembly_slot`).

    Al ritorno dalla coda lo scenario viene rivalidato: se il job non e' piu'
    nostro si solleva `_StaleAssemblyError` invece di scrivere in una dir che
    appartiene a qualcun altro (o non esiste piu').
    """
    _prev_msg = job.get("progress_message", "")

    def _on_wait(position):
        job["progress_message"] = (
            f"Server busy — queued for final assembly (position {position})…")

    job["assembly_started_at"] = time.time()
    _slot = assembly_queue.acquire(job_id, priority=_assembly_priority(job),
                                   on_wait=_on_wait)
    if _slot.waited_sec:
        print(f"[{job_id}] assembly ({phase}): avviato dopo "
              f"{_slot.waited_sec:.0f}s in coda", flush=True)

    if my_epoch is not None and work_dir is not None:
        _stale = _assembly_stale_reason(job_id, job, my_epoch, work_dir)
        if _stale:
            try:
                _slot.release()
            except Exception:
                pass
            job.pop("assembly_started_at", None)
            raise _StaleAssemblyError(f"assembly ({phase}) obsoleto: {_stale}")

    job["progress_message"] = _prev_msg
    return _slot


def _release_assembly_slot(job, slot):
    """Restituisce lo slot e chiude la finestra di sospensione del purge."""
    try:
        job.pop("assembly_started_at", None)
    except Exception:
        pass
    if slot is not None:
        slot.release()


# Chiavi di output di una generazione precedente sullo stesso job_id: vanno
# azzerate a ogni nuova partenza (formato diverso -> path vecchi serviti da
# /api/download). I token email attivi hanno le proprie copie snapshot.
_STALE_OUTPUT_KEYS = ("output_files", "output_name", "output_zip", "output_file",
                      "output_m4b", "output_m4b_fallback_zip",
                      "optimized_abm_path", "optimized_abm_name",
                      "podcast_ready", "podcast_safe_name", "podcast_mp3s",
                      "podcast_info", "podcast_rss_included",
                      "m4b_failed")


def run_reuse(job_id, info, voice, rate, single_file, output_format='m4b',
              podcast_base_url='', reuse_from='', **_ignored):
    """Serve una generazione IDENTICA (stesso client, stesso testo/voce/parametri)
    copiando l'output del job sorgente `reuse_from` ancora in finestra calda,
    invece di risintetizzarlo (agosto 2026: 165 rigenerazioni degli stessi
    titoli da un solo client). Solo voci standard: il chiamante non arriva qui
    con job premium/pagati. Su qualunque miss ricade su run_generation, che
    riparte da zero sullo stesso epoch/output_dir.
    """
    job = _jobs.get(job_id)
    if job is None:
        print(f"[{job_id}] run_reuse: job assente da _jobs all'avvio — skip", flush=True)
        return
    client_id = job.get("client_id", "")
    src = _jobs.get(reuse_from) if reuse_from else None
    if not output_reuse.source_is_reusable(src, client_id):
        print(f"[{job_id}] output reuse: sorgente {reuse_from or '-'} non piu' "
              f"riusabile -> generazione normale", flush=True)
        return run_generation(job_id, info, voice, rate, single_file,
                              output_format=output_format,
                              podcast_base_url=podcast_base_url)
    rehydrate_job_texts(job_id, job)
    job.setdefault("gen_owner_cid", client_id)
    _set_job_status(job, "generating")
    job["_lm_gen_t0"] = time.time()
    job["cancelled"] = False
    my_epoch = job.get("gen_epoch", 0)
    job["last_poll"] = time.time()
    job["rate"] = rate
    work_dir = _upload_dir / job_id
    work_dir.mkdir(exist_ok=True)
    output_dir = work_dir / f"output_{my_epoch}"
    output_dir.mkdir(exist_ok=True)
    job["output_dir"] = str(output_dir)
    for _stale_key in _STALE_OUTPUT_KEYS:
        job.pop(_stale_key, None)
    start_time = time.time()

    fields = None
    try:
        fields = output_reuse.materialize(src, output_dir)
    except Exception as _m_err:
        print(f"[{job_id}] output reuse: materialize error {_m_err}", flush=True)
        fields = None
    if not fields:
        print(f"[{job_id}] output reuse: file sorgente non copiabili -> "
              f"generazione normale", flush=True)
        try:
            output_reuse.forget(job.get("reuse_key") or "")
        except Exception:
            pass
        return run_generation(job_id, info, voice, rate, single_file,
                              output_format=output_format,
                              podcast_base_url=podcast_base_url)

    try:
        job.update(fields)
        if output_format == "zip_rss":
            job["podcast_info"] = info
        job["failed_chunks"] = 0
        job["failed_chunks_ratio"] = 0.0
        job["engine_unavailable"] = False
        _tc = int(job.get("total_chunks") or 0) or 1
        job["progress_total"] = _tc
        job["progress_current"] = _tc
        job["chunks_reused"] = _tc
        job["reused_from"] = reuse_from
        job["elapsed_seconds"] = round(time.time() - start_time, 1)
        job["completed_at"] = time.time()
        print(f"[{job_id}] Output reused from {reuse_from}: "
              f"{len(job.get('output_files') or [])} file, "
              f"{int(job.get('bytes_generated') or 0):,} bytes, "
              f"{job['elapsed_seconds']}s", flush=True)
        _log_activity(job_id, job.get("original_filename", ""), "REUSE",
                      client_id, job.get("client_ip", ""),
                      voice, job.get("browser_lang", ""), epoch=my_epoch)
        if job.get("ai_optimized"):
            try:
                abm_path, abm_name = _generate_optimized_abm(job_id)
                job["optimized_abm_path"] = abm_path
                job["optimized_abm_name"] = abm_name
            except Exception as e:
                print(f"[{job_id}] Failed to write .abm: {e}")
                job["abm_generation_error"] = str(e)
        _finalize_delivery(job_id, job, info, voice, "", False)
    except BaseException as e:
        if isinstance(e, (SystemExit, KeyboardInterrupt)):
            raise
        print(f"[{job_id}] output reuse delivery failed: {type(e).__name__}: {e}",
              flush=True)
        job["error"] = f"{type(e).__name__}: {e}"
        _set_job_status(job, "error")



def _finalize_delivery(job_id, job, info, voice, engine, _is_partial):
    """Coda comune di consegna di una generazione conclusa: stato done/partial,
    log COMPLETE, marker di fine generazione + offload cold, audit premium,
    push, email/token di download, chiusura del descrittore di recovery e
    copie admin. Condivisa da run_generation e run_reuse; le eccezioni
    propagano al chiamante (stessi handler di prima dell'estrazione).
    """
    _set_job_status(job, "partial" if _is_partial else "done")
    _log_activity(job_id, job.get("original_filename", ""), "COMPLETE",
                  job.get("client_id", ""), job.get("client_ip", ""),
                  job.get("voice", ""), job.get("browser_lang", ""),
                  epoch=job.get("gen_epoch"))

    # Indice di riuso: solo generazioni gratuite concluse senza chunk falliti.
    # L'impronta (`reuse_key`) e' calcolata da /api/generate sul testo dei
    # capitoli selezionati + parametri; i job premium/pagati non entrano mai.
    _rk = job.get("reuse_key") or ""
    if (_rk and not _is_partial and not int(job.get("failed_chunks") or 0)
            and not is_premium_job(job) and output_reuse.enabled()):
        try:
            output_reuse.record(_rk, job.get("client_id", ""), job_id,
                                job.get("output_dir", ""))
        except Exception as _rr_err:
            print(f"[{job_id}] output_reuse.record failed (non-fatal): {_rr_err}", flush=True)

    # Offload asincrono su cold storage (se configurato). I file restano
    # serviti da locale per tutta la finestra calda; l'upload gira intanto.
    # Prima: marca la generazione come conclusa (file .m4b/.mp3 finalizzati)
    # così l'offload — sia questo che il reconcile sweep — può procedere
    # senza rischio di copiare un file ancora in scrittura (vedi F1).
    _out_dir = job.get("output_dir", "")
    if _out_dir:
        try:
            storage_tiering.mark_generation_complete(_out_dir, time.time())
        except Exception as e:
            print(f"[{job_id}] mark_generation_complete failed (non-fatal): {e}", flush=True)
    try:
        _spawn_cloud_offload(job_id, _out_dir)
    except Exception as e:
        print(f"[{job_id}] cloud offload spawn error: {e}", flush=True)

    _write_premium_audit(job_id, job, voice, info, "completed", _premium_name(engine))

    # Send push notification to mobile devices
    if _send_push:
        try:
            _book_title = ""
            try:
                _info = job.get("info")
                _book_title = getattr(_info, "title", "") or ""
            except Exception:
                pass
            threading.Thread(
                target=_send_push, args=(job_id, "done", _book_title),
                daemon=True, name=f"push-{job_id}",
            ).start()
        except Exception as _push_err:
            print(f"[{job_id}] push notify failed (non-fatal): {_push_err}")

    # Send email notification if user registered
    notify_email = job.get("notify_email")
    if not notify_email:
        # Fallback: cerca email precedentemente registrata per lo stesso client
        _cid = job.get("client_id", "")
        if _cid:
            notify_email = _lookup_client_email(_cid)
            if notify_email:
                job["notify_email"] = notify_email
                print(f"[{job_id}] post-COMPLETE: using fallback email "
                      f"from client_id {_cid}", flush=True)
    if notify_email:
        print(f"[{job_id}] post-COMPLETE: triggering email to {notify_email}", flush=True)
        try:
            _send_completion_email(job_id)
        except Exception as e:
            import traceback
            print(f"[{job_id}] Email notification error: {e}", flush=True)
            traceback.print_exc()
            try:
                _log_activity(job_id, job.get("original_filename", ""), "EMAIL_FAILED",
                              job.get("client_id", ""), job.get("client_ip", ""),
                              job.get("voice", ""), job.get("browser_lang", ""))
            except Exception:
                pass
    elif job.get("email_registered"):
        # Job batch mobile senza email: crea comunque il download token cosi'
        # push + my_jobs possono servire il file (la push e' gia' emessa sopra).
        print(f"[{job_id}] post-COMPLETE: batch job senza email, creo token "
              f"(email_registered=True)", flush=True)
        try:
            _create_download_token(job_id)
        except Exception as _tok_err:
            print(f"[{job_id}] batch token creation failed (non-fatal): {_tok_err}", flush=True)
    else:
        print(f"[{job_id}] post-COMPLETE: no notify_email "
              f"(email_registered={job.get('email_registered')})", flush=True)
        try:
            _log_activity(job_id, job.get("original_filename", ""), "EMAIL_SKIPPED_BRANCH",
                          job.get("client_id", ""), job.get("client_ip", ""),
                          job.get("voice", ""), job.get("browser_lang", ""))
        except Exception:
            pass

    # Il descrittore di recovery si chiude sul COMPLETE, non sull'invio mail.
    # _send_completion_email chiama finalize solo nel ramo "email inviata":
    # i job senza notify_email (mobile/batch) e quelli con SMTP fallito
    # restavano orfani per sempre → a ogni riavvio _recover_orphan_jobs
    # bumpava attempts e, superato il cap, emetteva un rimborso automatico
    # su un audiolibro in realtà già consegnato. Qui il job è completo:
    # chiudiamo il descrittore in tutti i rami.
    try:
        pending_jobs.finalize(job_id)
    except Exception as _e_fin:
        print(f"[{job_id}] pending_jobs.finalize (post-COMPLETE) failed "
              f"(non-fatal): {_e_fin}", flush=True)

    # Copie amministrative agganciate mentre il job era in corso: ora che è
    # completato, materializza i download token admin-owned (indagine).
    try:
        _materialize_admin_copies(job_id)
    except Exception as _amc_err:
        print(f"[{job_id}] admin-copy materialization failed (non-fatal): {_amc_err}", flush=True)


def run_generation(job_id, info, voice, rate, single_file, output_format='m4b', podcast_base_url='', gemini_style_instruction=None, speechify_emotion=None):
    job = _jobs.get(job_id)
    if job is None:
        # La entry e' stata rimossa tra l'avvio del thread e questo lookup
        # (race col cleanup loop, o thread duplicato il cui gemello ha gia'
        # finalizzato/rimosso il job). Niente da fare: usciamo puliti invece
        # di sollevare KeyError e uccidere il job nel wrapper.
        print(f"[{job_id}] run_generation: job assente da _jobs all'avvio "
              f"(rimosso da cleanup o thread duplicato) — skip", flush=True)
        return
    # Ri-generazione dopo un terminale: i testi capitolo sono stati spillati su
    # disco per liberare RAM → vanno rimessi in memoria prima del chunking.
    rehydrate_job_texts(job_id, job)
    # Proprietario dello slot di generazione: sui percorsi che non passano da
    # /api/generate (auto-gen del wizard, recovery) qui e' l'unico punto in cui
    # viene fissato. Immutabile: il transfer verso l'app mobile riscrive
    # client_id, non questo (altrimenti lo slot si libererebbe a meta' lavoro).
    job.setdefault("gen_owner_cid", job.get("client_id", ""))
    _set_job_status(job, "generating")
    # Marker per la telemetria di carico: _set_job_status lo consuma sul
    # terminale per misurare durata ed esito di QUESTA generazione.
    job["_lm_gen_t0"] = time.time()
    job["cancelled"] = False
    # Stato del run precedente sullo stesso job in memoria: il motivo del
    # cancel (`_check_cancelled` lo scrive con setdefault) e i contatori
    # VoxCPM (nascono con setdefault in `_voxcpm_pre_pass`). Senza questo
    # pop un rilancio dopo un cancel eredita "user"/"heartbeat" e somma nel
    # proprio audit i caratteri del run annullato, gia' auditati al cancel.
    # gemini_actual e speechify_actual si riscrivono piu' sotto.
    for _k in ("cancel_reason", "cancel_meta", "voxcpm_actual"):
        job.pop(_k, None)
    my_epoch = job.get("gen_epoch", 0)
    job["last_poll"] = time.time()
    # Conserva il rate scelto sul job: serve all'audit Gemini (calibrazione
    # per rate_step) e a eventuali ri-letture diagnostiche del job state.
    job["rate"] = rate
    work_dir = _upload_dir / job_id
    work_dir.mkdir(exist_ok=True)
    # Per-epoch output directory: each /api/generate call creates its own
    # output_{epoch}/ folder. This isolates concurrent generations and keeps
    # earlier outputs intact for active email-download tokens, so
    # /api/reset_to_chapters never has to delete or rename anything.
    output_dir = work_dir / f"output_{my_epoch}"
    output_dir.mkdir(exist_ok=True)
    job["output_dir"] = str(output_dir)
    # Clear stale output paths from previous generations on this same job_id.
    # Without this, if the current run produces a different format (e.g. mp3
    # only) the old M4B/ZIP/ABM paths from the previous epoch would persist
    # in the job dict and be served by /api/download, leaking files across
    # generations. Active email tokens hold their own snapshot copies, so
    # this clear is safe for them too.
    for _stale_key in _STALE_OUTPUT_KEYS:
        job.pop(_stale_key, None)
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    start_time = time.time()

    # Determina il motore TTS
    engine = _engine_for_voice(voice)
    use_gemini = (engine == "gemini")
    use_voxcpm = (engine == "voxcpm")
    # Motore a chunk diretto (Speechify, Pocket): pre-sintesi parallela e
    # contatori in job["<motore>_actual"]; "" per gli altri.
    direct = engine if engine in _tts_engines.DIRECT else ""
    use_pcm = use_gemini or bool(direct) or use_voxcpm
    if use_voxcpm and _ranking_point_allowed(voice):
        # La voce e' usata davvero: pagamento o quota gia' passati, la
        # sintesi sta per partire. Un punto alla voce, una volta per job
        # (il recovery rientra da qui e non deve contare due volte). Le voci
        # personali (voxcpm:mine:) restano fuori dalla classifica.
        try:
            voxcpm_ranking.punto(voice, job_id)
        except Exception as _e:      # noqa: BLE001
            print(f"[{job_id}] classifica voci VoxCPM non aggiornata: {_e}")
    if engine == "speechify":
        speechify_emotion = speechify_emotion or job.get("speechify_emotion")
    if use_gemini:
        # L'avvio automatico dopo l'ottimizzazione AI non passa lo stile: senza
        # questa riga valeva nell'anteprima e non nel libro, che pero' lo
        # dichiarava nei tag e nell'email (ticket del 29/12/2026, job
        # utFLjFQ9GsFs1ZMgyHrBOA).
        gemini_style_instruction = (gemini_style_instruction
                                    or job.get("gemini_style_instruction"))
    # Sample rate reale del PCM: vedi `_pcm_sample_rate` per la scelta motore
    # per motore (Speechify dal job una volta popolato, VoxCPM fisso 48000,
    # Gemini/Pocket/altri 24000). Riletto piu' sotto una volta che la
    # pre-sintesi Speechify ha popolato job['speechify_sample_rate'].
    _pcm_sr = _pcm_sample_rate(job, engine)

    # Parametri di generazione incisi nei metadati di OGNI file consegnato
    # (MP3 unico, MP3 di capitolo dello ZIP, M4B, MP3 parziale del rimborso).
    gen_tags = _generation_tags(job, info, voice, rate,
                                style_instruction=gemini_style_instruction,
                                emotion=speechify_emotion)

    # Direttiva di accento (solo Gemini): ancora TUTTI i chunk allo stesso accento.
    # Senza, ogni chiamata stateless puo` scegliere una variante regionale diversa
    # (es. inglese US su un chunk, UK sul successivo). La lingua di riferimento e'
    # quella TTS effettiva (_audit_language), l'accento scelto e' job["gemini_accent"]
    # (None -> default lingua dal catalogo). Costruita una volta, riusata per chunk.
    gemini_accent_directive = ""
    if use_gemini and gemini_tts is not None:
        try:
            _acc_lang = _audit_language(job, info)
            gemini_accent_directive = gemini_tts.build_accent_directive(
                _acc_lang, job.get("gemini_accent")) or ""
        except Exception as _e_acc:
            print(f"[{job_id}] accent directive build failed (non-fatal): {_e_acc}",
                  flush=True)
            gemini_accent_directive = ""
    # Lingua di lettura usata per scegliere la voce edge-tts di fallback quando
    # Gemini rifiuta un chunk in modo definitivo (content policy): meglio una
    # voce standard che un buco di silenzio. "" -> nessun fallback (silenzio).
    gemini_fallback_lang = _audit_language(job, info) if use_gemini else ""
    # Accento di lettura (stesso della direttiva Gemini): usato per scegliere la
    # voce edge-tts di fallback con l'ACCENTO regionale coerente (es. en-GB ->
    # voce edge en-GB). Se l'utente non ha scelto un accento, si usa il default
    # della lingua dal catalogo (lo stesso che Gemini ancora via directive).
    gemini_fallback_accent = ""
    if use_gemini and gemini_tts is not None:
        try:
            gemini_fallback_accent = (job.get("gemini_accent")
                                      or gemini_tts.default_accent_code(gemini_fallback_lang)
                                      or "")
        except Exception:
            gemini_fallback_accent = ""

    # Slot della coda di assembly: acquisito solo a fine sintesi e rilasciato
    # esplicitamente a fine assembly. Qui resta il riferimento per la rete di
    # sicurezza nel finally (eccezione/cancel a meta' encode).
    _asm_slot = None

    try:
        job["progress_message"] = "Preparing..."
        print(f"[{job_id}] Generation started: voice={_voice_for_log(voice)}, rate={rate}, "
              f"chapters={len(info.chapters)}, single_file={single_file}, "
              f"output_format={output_format}, engine={engine}")
        max_chars = _pick_chunk_max_chars(voice, getattr(info, "language", None) or "")
        max_bytes = _pick_chunk_max_bytes(voice)
        # Lettura opzionale del testo tra parentesi: di default (flag assenti o
        # False) il contenuto tra parentesi tonde/quadre viene rimosso dal TTS.
        # L'utente puo` scegliere di includerlo (read_* True -> strip_* False).
        _paren = text_reflow.paren_strip_flags(job)
        _plan_kw = dict(max_chars=max_chars, max_bytes=max_bytes, **_paren,
                        pre_split=_pick_pre_split(voice),
                        sentence_slack=_pick_sentence_slack(voice))
        plan = _plan_chunks(info, **_plan_kw)
        # Frase di chiusura (book_outro): capitolo in piu' in fondo al piano,
        # letto dallo stesso motore; l'assemblaggio lo incolla all'ultimo
        # capitolo dopo il silenzio d'inizio capitolo. Il primo blocco e' il
        # confine fra libro e frase. `_last_ch` e' il capitolo che la ospita.
        _outro_at = len(plan)
        _last_ch = plan[-1]["chapter_index"] if plan else -1
        try:
            _book_total, _book_last = book_outro.book_shape(job)
            _outro_ok = book_outro.covers_book(
                [getattr(c, "index", None) for c in info.chapters], _book_total, _book_last)
        except Exception as _e_outro:      # noqa: BLE001 - nel dubbio niente frase
            print(f"[{job_id}] Frase di chiusura: forma del libro illeggibile ({_e_outro})",
                  flush=True)
            _book_total, _book_last, _outro_ok = 0, None, False
        if plan and _outro_ok:
            plan += _outro_blocks(job_id, job, info, voice, **_plan_kw)
        elif plan and book_outro.enabled():
            print(f"[{job_id}] Frase di chiusura: {len(info.chapters)} capitoli su "
                  f"{_book_total or '?'} del libro (ultimo {_book_last}), non la metto",
                  flush=True)
        gemini_usage = {"input_tokens": 0, "output_tokens": 0, "model_key": None}
        job["gemini_actual"] = {
            "input_tokens": 0,
            "output_tokens": 0,
            "chars": 0,
            "audio_seconds": 0.0,
            "google_cost_eur": 0.0,
            # Quota IVA gia' compresa in google_cost_eur (0 su Cloudflare):
            # solo audit admin, mai esposta all'utente.
            "vat_eur": 0.0,
            "model_key": None,
            # Chunk per backend che li ha eseguiti (vertex/apikey/cloudflare/
            # openrouter): l'audit deve dire chi ha fatturato il job, anche
            # dopo un failover a meta' libro.
            "backends": {},
        }
        # Riporto dal tentativo precedente: se il processo e' stato riavviato a
        # meta' libro, i chunk gia' sintetizzati vengono riusati (sopra) ma il
        # loro costo era solo in RAM. Senza questa riga il job ripartirebbe con
        # un libro quasi fatto e una contabilita' a zero.
        cost_carry.resume(work_dir, "gemini", job["gemini_actual"])
        if direct:
            job[f"{direct}_actual"] = _new_direct_actual()
            cost_carry.resume(work_dir, direct, job[f"{direct}_actual"])
        total_chunks = len(plan)
        total_chars = sum(b["chars"] for b in plan)
        print(f"[{job_id}] Plan ready: {total_chunks} chunks, {total_chars:,} chars total")
        job["total_chars"] = total_chars
        job["total_chunks"] = total_chunks
        _check_text_coverage(job_id, job, engine, total_chars)

        # Riuso dei chunk gia' su disco (resume dopo crash/restart). I file
        # `chunk_XXXXXX.*` di un tentativo precedente sono gia' sintetizzati e,
        # per le voci PREMIUM, gia' PAGATI: rigenerarli e' tempo e denaro buttati.
        # Il riuso avviene solo se l'impronta del run (voce, rate, stile, accento,
        # flag parentesi, hash del testo di TUTTI i blocchi) coincide con quella
        # registrata nel manifest, quindi mai fra voci o piani diversi. Se cambia
        # solo il testo (deploy che tocca la preparazione), `align_to_plan`
        # sposta prima sui nuovi indici i chunk il cui testo e' rimasto uguale.
        _chunk_ext = "pcm" if use_pcm else "mp3"
        _reuse_fp = chunk_reuse.fingerprint(
            voice=voice, rate=rate, engine=engine, plan=plan,
            style_instruction=gemini_style_instruction,
            # Direttiva d'accento risolta (non il codice grezzo): incorpora anche
            # la lingua di lettura, cosi' un cambio di lingua invalida il riuso.
            accent=gemini_accent_directive,
            **_paren)
        try:
            _moved, _dropped = chunk_reuse.align_to_plan(work_dir, _reuse_fp, _chunk_ext)
            if _moved or _dropped:
                print(f"[{job_id}] Chunk reuse: piano diverso dal tentativo precedente, "
                      f"{_moved} chunk ricollocati per testo, {_dropped} file scartati")
            _reusable_chunks = chunk_reuse.reusable_indices(
                work_dir, _reuse_fp, total_chunks, _chunk_ext, plan=plan)
            # Ramo multi-file: i capitoli gia' codificati in output_N/ non hanno
            # piu' i chunk su disco. I loro blocchi contano come riusati
            # (preflight RPD, pre-pass VoxCPM, audit) e il loop li salta.
            _reusable_chapters = ({} if single_file else
                                  chunk_reuse.reusable_chapters(work_dir, _reuse_fp, output_dir))
            _reusable_chunks |= {i for i, b in enumerate(plan)
                                 if b["chapter_index"] in _reusable_chapters}
        except Exception as _reuse_err:
            # Nessun file su disco e' affidabile: col manifest nuovo un secondo
            # restart li riuserebbe come audio di questo piano.
            print(f"[{job_id}] Chunk reuse scan error (non-fatal): {_reuse_err}; "
                  f"{chunk_reuse.wipe_chunks(work_dir)} chunk cancellati")
            _reusable_chunks = set()
            _reusable_chapters = {}
        chunk_reuse.write_manifest(work_dir, _reuse_fp)
        job["chunks_reused"] = len(_reusable_chunks)
        if _reusable_chunks:
            print(f"[{job_id}] Chunk reuse: {len(_reusable_chunks)}/{total_chunks} chunk "
                  f"gia' sintetizzati riusati da un tentativo precedente "
                  f"({total_chunks - len(_reusable_chunks)} da generare, "
                  f"{len(_reusable_chapters)} capitoli gia' codificati)")

        # Pre-flight RPD check: per job Gemini, se i chunk previsti superano
        # la quota giornaliera residua (cap - used - reserve), abortire ANTE
        # di sintetizzare alcunche': rimborso integrale, notifica utente
        # generica "voci PREMIUM sovraccarico", admin alert.
        if use_gemini and gemini_tts is not None:
            try:
                _parts_v = (voice or "").split(":")
                _model_key = _parts_v[1] if len(_parts_v) >= 3 else "flash31"
                # I chunk riusati non consumano quota RPD: il preflight deve
                # contare solo le richieste che verranno effettivamente fatte.
                _pf = gemini_tts.preflight_can_run(
                    _model_key, total_chunks - len(_reusable_chunks))
                # Log RPD status sempre (anche quando ok) per visibilita' operativa.
                # cap=0 = nessun cap locale configurato (l'API Google fa da unica barriera).
                _cap_v = _pf.get("cap", 0)
                if _cap_v and _cap_v > 0:
                    print(f"[{job_id}] RPD status [{_model_key}]: "
                          f"used={_pf.get('used', 0)}/{_cap_v}, "
                          f"reserve={_pf.get('reserve', 0)}, "
                          f"available={_pf.get('available', 0)}, "
                          f"needed={_pf.get('needed', 0)} "
                          f"-> {'OK' if _pf.get('ok') else 'BLOCK (shortfall=' + str(_pf.get('shortfall', 0)) + ')'}")
                else:
                    print(f"[{job_id}] RPD status [{_model_key}]: no local cap "
                          f"(ABM_GEMINI_RPD_{_model_key.upper()}=0), needed={_pf.get('needed', 0)}")
            except Exception as _pf_err:
                print(f"[{job_id}] Preflight check error (non-fatal, proceeding): {_pf_err}")
                _pf = {"ok": True}
            if not _pf.get("ok"):
                _reason = (f"preflight_block: model={_model_key} "
                           f"needed={_pf.get('needed')} "
                           f"available={_pf.get('available')} "
                           f"shortfall={_pf.get('shortfall')} "
                           f"cap={_pf.get('cap')} used={_pf.get('used')} "
                           f"reserve={_pf.get('reserve')}")
                print(f"[{job_id}] PREFLIGHT BLOCK -> {_reason}")
                _user_msg = ("Generazione non avviata: il motore voci PREMIUM "
                             "e' temporaneamente sovraccarico. Hai diritto al "
                             "rimborso integrale, gia' emesso automaticamente. "
                             "Riprova tra qualche ora.")
                # IMPORTANTE: settare i marker del preflight block PRIMA di
                # cambiare status a "error". Lo stream SSE in /api/progress
                # polla ogni secondo e si chiude al primo tick con status=error;
                # se gemini_preflight_block non e' ancora settato a quel tick,
                # il frontend non riceve error_kind=gemini_overload e cade nel
                # branch errore generico (e nel popup non viene mostrato).
                job["error"] = _user_msg
                job["user_facing_error"] = _user_msg
                job["gemini_preflight_block"] = {
                    "model_key": _model_key,
                    "needed": _pf.get("needed"),
                    "available": _pf.get("available"),
                    "retry_after_sec": _pf.get("retry_after_sec"),
                }
                _set_job_status(job, "error")
                # Audit, rimborso, email di sovraccarico, allerta admin, pending.
                _premium_fail(job_id, job, voice, info, "gemini", "preflight_blocked_refunded",
                              f"preflight_block: {_reason}", kind="preflight", reason_detail=_reason,
                              chunks_total=total_chunks,
                              notify=lambda refund: _notify_user_preflight_blocked(job_id, job, info, _pf))
                return

        job["progress_current"] = 1
        job["progress_message"] = "Analisi testo..."

        # Genera file di silenzio da preporre a ogni capitolo (PCM per i motori del registro, MP3 per Edge)
        if use_pcm:
            silence_path = str(work_dir / "_silence.pcm")
            _generate_silence_pcm(silence_path, CHAPTER_SILENCE_SEC,
                                  sample_rate=_pcm_sample_rate(job, engine))
            silence_ok = os.path.exists(silence_path)
        else:
            silence_path = str(work_dir / "_silence.mp3")
            silence_ok = _generate_silence_mp3(silence_path, CHAPTER_SILENCE_SEC)
        print(f"[{job_id}] Silence file: {silence_path}, ok={silence_ok}")
        job["progress_current"] = 2
        job["progress_message"] = "Preparazione audio..."

        # VoxCPM: la sintesi si prende la sua fetta di barra (vedi
        # _VOXCPM_PESO_BARRA), cosi' l'avanzamento segue il lavoro vero invece
        # di restare fermo fino all'assemblaggio.
        _peso_sintesi = _VOXCPM_PESO_BARRA if use_voxcpm else 0
        job["progress_total"] = total_chunks * (_peso_sintesi + 1) + 2
        job["total_chars"] = total_chars
        job["processed_chars"] = 0
        job["bytes_generated"] = 0
        job["start_time"] = start_time
        job["current_chapter"] = ""
        job["current_chapter_num"] = 0
        job["total_chapters"] = len(info.chapters)

        def _check_cancelled():
            """Controlla se il job e stato cancellato o il client disconnesso.

            Annota in job["cancel_reason"] il PERCHE': "superseded" (nuova
            epoch), "user" (annullamento esplicito) o "heartbeat" (client
            sparito). Serve a valle per non scrivere all'utente che ha
            annullato lui quando l'annullamento e' automatico.
            """
            if job.get("gen_epoch", 0) != my_epoch:
                print(f"[{job_id}] _check_cancelled: epoch mismatch "
                      f"(job={job.get('gen_epoch')}, my={my_epoch})")
                job["cancel_reason"] = "superseded"
                return True
            if job.get("cancelled"):
                print(f"[{job_id}] _check_cancelled: explicit cancel flag")
                job.setdefault("cancel_reason",
                               "abuse" if job.get("abuse_terminated") else "user")
                return True
            if job.get("email_registered"):
                return False
            # Heartbeat: se nessun client ha chiesto il progresso da 60+ sec
            last_poll = job.get("last_poll", start_time)
            idle = time.time() - last_poll
            if idle > 60:
                print(f"[{job_id}] _check_cancelled: heartbeat timeout "
                      f"({idle:.0f}s idle > 60s)")
                job["cancel_reason"] = "heartbeat"
                return True
            return False

        def _update_progress(i, block):
            elapsed = time.time() - start_time
            # Monotono e con offset: la pre-sintesi (Speechify o VoxCPM) ha
            # gia' portato avanti il contatore; l'assemblaggio non deve
            # riportare la barra indietro. L'offset e' la quota consumata
            # dalla pre-sintesi VoxCPM (0 sugli altri engine).
            job["progress_current"] = max(job.get("progress_current", 0) or 0,
                                          2 + _peso_sintesi * total_chunks + i)
            _ch_num = _last_ch if book_outro.is_outro(block) else block["chapter_index"]
            job["progress_message"] = (
                f"Cap. {_ch_num}/{len(info.chapters)}: "
                f"{block['chapter_title'][:35]}... \u2014 "
                f"chunk {block['chunk_index']+1}/{block['chunks_in_chapter']}"
            )
            job["current_chapter"] = block["chapter_title"]
            job["current_chapter_num"] = block["chapter_index"]
            job["elapsed_seconds"] = round(elapsed)

        # Gap inter-chunk Gemini (Premium quality). Calcolato qui per essere
        # disponibile sia nel ramo single-file sia nel ramo multi-file.
        gap_ms_inter = (gemini_tts.inter_chunk_gap_ms()
                        if (use_gemini and gemini_tts is not None) else 0)

        # Risultati pre-sintetizzati in pool parallelo (vedi sotto), letti da
        # _synthesize_chunk invece di richiamare l'API una seconda volta.
        _direct_pre = {}
        _voxcpm_pre = {}
        _carry_every = cost_carry.flush_every()

        def _carry_tick(i):
            """Deposita su disco il costo accumulato finora, ogni tot chunk.

            Serve solo a un riavvio: quel che e' sul file il tentativo
            successivo lo ritrova, quel che e' solo in RAM lo perde. L'ultimo
            chunk lo deposita sempre, cosi' un processo ucciso fra la fine
            della sintesi e la scrittura dell'audit non perde la coda.
            """
            if not (i + 1 >= total_chunks or (i + 1) % _carry_every == 0):
                return
            if use_gemini:
                cost_carry.write(work_dir, "gemini", job.get("gemini_actual"))
            elif direct:
                cost_carry.write(work_dir, direct, job.get(f"{direct}_actual"))

        def _synthesize_chunk(i, block):
            """Sintetizza il chunk `i`. Ritorna (result, part_path).

            Per voci Gemini: accumula gemini_usage e job['gemini_actual'],
            registra usage + rate-sample e applica il trim del silenzio finale.
            Per edge/google: sola sintesi. result is False = chunk fallito (il
            chiamante incrementa failed_chunks; il file part_path contiene gia'
            il segnaposto di silenzio di 1s).

            Estratto dai due rami (single-file / multi-file) di run_generation
            che duplicavano questo blocco: un fix alla contabilita' costi Gemini
            doveva essere replicato in due punti (classe di rischio B1-B4).
            L'ordine osservabile e' preservato: per Gemini, record_usage usa lo
            stesso google_cost del chunk; per il single-file il record avveniva
            dopo il gap-timing ma e' indipendente da esso (scrive lo usage store,
            non tocca all_parts/m4b_chapters), quindi spostarlo qui e' equivalente.
            """
            if i in _reusable_chunks:
                # Chunk gia' su disco da un tentativo precedente con la stessa
                # impronta: nessuna chiamata TTS, nessun costo, nessun usage da
                # registrare (era gia' stato contabilizzato al primo tentativo).
                return {"reused": True}, str(chunk_reuse.chunk_path(work_dir, i, _chunk_ext))
            if use_voxcpm:
                # L'audio l'ha gia' scritto la pre-sintesi per capitolo: qui
                # non si chiama nessuna API, si consegna il file-parte. Per i
                # chunk di coda quel file e' vuoto ed e' corretto che lo sia,
                # perche' l'audio del capitolo sta tutto sul primo.
                part_path = str(chunk_reuse.chunk_path(work_dir, i, "pcm"))
                return _voxcpm_chunk_result(i, _voxcpm_pre, _reusable_chunks,
                                            job_id), part_path
            if direct:
                part_path = str(chunk_reuse.chunk_path(work_dir, i, "pcm"))
                pre = _direct_pre.get(i)
                if pre is not None:
                    # gia' contabilizzato da `_direct_presynth`
                    _note_direct_sample_rate(job, direct, pre)
                    return pre, part_path
                _chunk_fi = {}
                result = _direct_chunk_fn(direct)(
                    block["text"], voice, part_path,
                    emotion=speechify_emotion, rate=rate, failure_info=_chunk_fi)
                _note_direct_sample_rate(job, direct, result)
                _accumulate_direct_actual(job, direct, block, result)
                return result, part_path
            if use_gemini:
                part_path = str(chunk_reuse.chunk_path(work_dir, i, "pcm"))
                debug_prompt_path = str(work_dir / f"prompt{i+1}.txt")
                # Applichiamo lo stile a TUTTI i chunk: limitarlo al primo chunk
                # del capitolo faceva percepire stile diverso tra preview (1
                # chunk) e job finale. Costo token aggiuntivo trascurabile.
                style_for_chunk = gemini_style_instruction
                _chunk_fi = {}
                # Chunk gia' consegnato dal batch (catalogo): PCM su disco,
                # nessuna chiamata; contabilita', campione e trim come sotto.
                result = _gemini_pre.pop(i, None)
                try:
                    if result is None:
                        result = generate_chunk_pcm_gemini(block["text"], voice, part_path,
                                                           style_instruction=style_for_chunk,
                                                           rate=rate,
                                                           debug_prompt_path=debug_prompt_path,
                                                           accent_directive=gemini_accent_directive or None,
                                                           failure_info=_chunk_fi,
                                                           fallback_lang=gemini_fallback_lang or None,
                                                           accent_code=gemini_fallback_accent or None,
                                                           job_id=job_id)
                except Exception as _quota_or_budget_err:
                    # GeminiQuotaExhausted / GeminiBudgetExceeded: meglio marcare
                    # il job paused/error che silenziare il resto del libro.
                    if gemini_tts is not None and isinstance(_quota_or_budget_err,
                                                             (gemini_tts.GeminiQuotaExhausted,
                                                              gemini_tts.GeminiBudgetExceeded)):
                        retry_after = getattr(_quota_or_budget_err, "retry_after_sec", None)
                        reason = getattr(_quota_or_budget_err, "reason",
                                         getattr(_quota_or_budget_err, "scope", "quota"))
                        job["gemini_paused"] = True
                        job["gemini_pause_reason"] = reason
                        job["gemini_pause_retry_after_sec"] = retry_after
                        job["gemini_pause_message"] = str(_quota_or_budget_err)
                        print(f"[{job_id}] Gemini paused at chunk {i}/{total_chunks}: "
                              f"reason={reason} retry_after={retry_after}s. "
                              f"Err: {str(_quota_or_budget_err)[:200]}")
                        raise
                    # Errore generico non quota-related: rilancia
                    raise
                if result is False:
                    _record_gemini_chunk_failure(job, job_id, work_dir, i, block, _chunk_fi)
                    return result, part_path
                if isinstance(result, dict) and result.get("fallback_engine") == "edge":
                    # Chunk recuperato con voce edge dopo rifiuto Gemini: niente
                    # token/costo Gemini da contabilizzare e niente rate-sample
                    # (falserebbe la calibrazione empirica). Conta come chunk
                    # riuscito (il chiamante NON incrementa failed_chunks).
                    job["gemini_edge_fallback_chunks"] = job.get("gemini_edge_fallback_chunks", 0) + 1
                    print(f"[{job_id}] chunk {i} recuperato via edge-fallback "
                          f"(Gemini ha rifiutato il contenuto)", flush=True)
                    return result, part_path
                if isinstance(result, dict) and result.get("fallback_model"):
                    # Chunk rifatto sul modello di ripiego (flash38 -> flash31):
                    # token e costo sotto, contabilizzati sul modello che li ha
                    # prodotti (result["model_key"]).
                    job["gemini_model_fallback_chunks"] = job.get("gemini_model_fallback_chunks", 0) + 1
                    print(f"[{job_id}] chunk {i} recuperato via modello di ripiego "
                          f"{result['fallback_model']}", flush=True)
                if isinstance(result, dict) and result.get("resplit_pieces"):
                    # Rifiuto recuperato rispezzando il chunk, stessa voce e
                    # stesso modello: audio buono, contato a parte per il QA.
                    job["gemini_resplit_chunks"] = job.get("gemini_resplit_chunks", 0) + 1
                    print(f"[{job_id}] chunk {i} recuperato rispezzato in "
                          f"{result['resplit_pieces']} pezzi, stessa voce", flush=True)
                gemini_usage["input_tokens"] += result.get("input_tokens", 0)
                gemini_usage["output_tokens"] += result.get("output_tokens", 0)
                if not gemini_usage["model_key"]:
                    gemini_usage["model_key"] = result.get("model_key")
                ga = job["gemini_actual"]
                ga["input_tokens"] += result.get("input_tokens", 0)
                ga["output_tokens"] += result.get("output_tokens", 0)
                ga["chars"] += len(block["text"])
                _bk = str(result.get("backend") or "?")
                ga.setdefault("backends", {})[_bk] = ga["backends"].get(_bk, 0) + 1
                bw = result.get("bytes_written", 0)
                ga["audio_seconds"] += bw / (24000.0 * 2)
                model_key_local = result.get("model_key", "flash31")
                if not ga["model_key"]:
                    ga["model_key"] = model_key_local
                # Costo Google REALE del chunk (token reali x rate per MTok),
                # calcolato una volta e riusato per l'aggregato job e record_usage.
                chunk_google_cost_eur = 0.0
                if gemini_tts is not None:
                    try:
                        bd = gemini_tts.actual_cost_breakdown(
                            result.get("input_tokens", 0),
                            result.get("output_tokens", 0),
                            model_key_local,
                            result.get("backend"),
                        )
                        chunk_google_cost_eur = float(bd.get("total_eur", 0.0) or 0.0)
                        ga["google_cost_eur"] += chunk_google_cost_eur
                        # Quota IVA del costo reale (0 su Cloudflare): solo
                        # audit admin, mai esposta all'utente.
                        ga["vat_eur"] = float(ga.get("vat_eur", 0.0) or 0.0) + float(
                            bd.get("vat_eur", 0.0) or 0.0)
                    except Exception as e:
                        print(f"[{job_id}] actual_cost_breakdown failed (non-fatal): {e}")
                    # Record usage per chunk (partial completions on cancel restano contabilizzate)
                    try:
                        gemini_tts.record_usage(
                            result.get("model_key", "flash31"),
                            len(block["text"]),
                            result.get("input_tokens", 0),
                            result.get("output_tokens", 0),
                            chunk_google_cost_eur,
                            0.0,
                        )
                    except Exception as e:
                        print(f"[{job_id}] gemini_tts.record_usage failed (non-fatal): {e}")
                    # Empirical rate sample: lingua = TTS scelta (non metadata libro),
                    # cosi' i campioni sono raggruppati per lingua REALE della voce.
                    try:
                        _lang = (_audit_language(job, info) or "it")[:2]
                        _norm_chars = len(gemini_tts._normalize_text(block["text"]))
                        _audio_secs = result.get("audio_seconds_real")
                        if _audio_secs is None:
                            _audio_secs = result.get("bytes_written", 0) / (24000.0 * 2)
                        gemini_tts.record_rate_sample(
                            _norm_chars, _audio_secs, _lang,
                            result.get("model_key", "flash31"),
                            rate_pct=rate,
                            voice=(voice or "").split(":")[-1],
                            job_id=job_id,
                        )
                    except Exception as e:
                        print(f"[{job_id}] gemini_tts.record_rate_sample failed (non-fatal): {e}")
                    # Trim trailing silence dal PCM Gemini per ridurre le pause
                    # percepibili tra chunk consecutivi (cap a trim_tail_ms()).
                    try:
                        _trim_cap = gemini_tts.trim_tail_ms()
                        _trim_thr = gemini_tts.trim_tail_threshold()
                        if _trim_cap > 0:
                            trim_pcm_trailing_silence(
                                part_path, threshold=_trim_thr, max_trim_ms=_trim_cap,
                            )
                    except Exception as _e_trim:
                        print(f"[{job_id}] trim_pcm_trailing_silence failed (non-fatal): {_e_trim}")
                return result, part_path
            else:
                part_path = str(chunk_reuse.chunk_path(work_dir, i, "mp3"))
                try:
                    result = loop.run_until_complete(generate_chunk_mp3(block["text"], voice, rate, part_path))
                except Exception as _edge_err:
                    # Prima di ripiegare sul silenzio: la cartella esiste
                    # ancora? Se il cleanup l'ha cancellata mentre il chunk
                    # era in volo, `_generate_silence_mp3` scriverebbe sullo
                    # stesso path mancante e rilancerebbe dentro il gestore,
                    # uccidendo il thread con un traceback incatenato al
                    # posto di una diagnosi.
                    if _job_dir_gone(job, work_dir):
                        raise _JobDirGoneError(
                            f"chunk {i}: work dir rimossa durante la sintesi "
                            f"(cancel_reason="
                            f"{job.get('cancel_reason') or 'ignoto'}, "
                            f"causa: {type(_edge_err).__name__})") from None
                    print(f"[{job_id}] edge-tts chunk {i} crashed: {_edge_err}")
                    import traceback
                    traceback.print_exc()
                    _generate_silence_mp3(part_path, duration_sec=1)
                    result = False
                return result, part_path

        # Early-abort Gemini: soglia/campione minimo letti una volta per entrambi
        # i rami (single-file / multi-file).
        _ea_ratio, _ea_min = _early_abort_params()

        # Pre-sintesi VoxCPM: un job per capitolo, jobs_in_flight() in volo.
        # L'assemblaggio sotto resta sequenziale e legge i .pcm gia' prodotti
        # (via _voxcpm_pre), come per Speechify.
        if use_voxcpm:
            job["progress_message"] = (
                "Avvio del motore vocale in corso...")
            # Misure reali del worker: `job["voxcpm_actual"]` viene costruito
            # DENTRO `_voxcpm_pre_pass`, capitolo per capitolo, cosi' resta
            # corretto anche se il libro si interrompe a meta' (annullamento
            # o capitolo perso a ritentativi esauriti) — vedi Important 1
            # della review del Task 11: sommarlo solo qui, a fine chiamata,
            # perdeva tutto il lavoro gia' fatturato su un'eccezione.
            _voxcpm_pre = _voxcpm_pre_pass(
                plan, voice, rate, work_dir, job_id, _reusable_chunks,
                cancelled=_check_cancelled, job=job,
                peso_barra=_peso_sintesi)
            job["progress_message"] = "Assembling audio..."

        # Pre-sintesi Gemini in batch, solo per il catalogo gratuito
        # (`gemini_batch.enabled`: env accesa, mai in produzione). Il giro
        # sotto consuma `_gemini_pre` e rifa' in sincrono i chunk mancanti.
        _gemini_pre = {}
        if use_gemini and gemini_batch is not None and gemini_batch.enabled(voice):
            job["progress_message"] = "Sintesi vocale in coda di lavorazione..."
            _gemini_pre = _gemini_batch_pre_pass(
                plan, voice, rate, gemini_style_instruction,
                gemini_accent_directive or None, work_dir, job_id, _reusable_chunks,
                cancelled=_check_cancelled, job=job)
            job["progress_message"] = "Assembling audio..."

        # Pre-sintesi parallela dei motori diretti (vedi _direct_presynth):
        # produce tutti i .pcm prima dell'assemblaggio sequenziale sotto, che
        # li legge via _direct_pre.
        if direct:
            _direct_pre = _direct_presynth(
                job, direct, plan, work_dir, voice, emotion=speechify_emotion,
                rate=rate, check_cancelled=_check_cancelled,
                start_time=start_time, skip=_reusable_chunks, job_id=job_id)
        # Re-read del sample rate reale ora che la pre-sintesi Speechify ha
        # popolato job['speechify_sample_rate'] (VoxCPM e Pocket sono fissi:
        # nessun campo da rileggere, vedi `_pcm_sample_rate`).
        _pcm_sr = _pcm_sample_rate(job, engine)

        def _log_progress(i):
            """Riga di avanzamento ogni 10 chunk (e sull'ultimo), per entrambi i rami."""
            if i > 0 and (i % 10 == 0 or i == total_chunks - 1):
                pct = (i + 1) / total_chunks * 100
                print(f"[{job_id}] Progress: chunk {i+1}/{total_chunks} "
                      f"({pct:.0f}%), failed_chunks={failed_chunks}, "
                      f"elapsed={time.time()-start_time:.0f}s")

        # Chunk falliti di questo run (file = silenzio di ripiego) e quelli
        # segnati da un tentativo precedente: questi ultimi non sono stati
        # riusati e, se ora riescono, il segno va tolto.
        _failed_idx = set()
        _prev_failed = chunk_reuse.read_failed(work_dir)

        def _note_chunk_outcome(i, result):
            """Esito di un chunk appena sintetizzato, per entrambi i rami."""
            if result is False:
                _count_failure_and_maybe_abort(i)
            elif i in _prev_failed:
                _prev_failed.discard(i)
                chunk_reuse.clear_failed(work_dir, i)

        def _count_failure_and_maybe_abort(i):
            """Conta un chunk fallito e, su Gemini, ferma la generazione quando la
            quota di fallimenti sul campione supera la soglia (early-abort).
            Il chunk resta segnato su disco: un recovery non deve riusarne il
            silenzio di ripiego come audio buono."""
            nonlocal failed_chunks
            failed_chunks += 1
            _failed_idx.add(i)
            chunk_reuse.mark_failed(work_dir, i)
            if engine == "edge" and edge_engine.should_abort_job(failed_chunks, i + 1):
                print(f"[{job_id}] edge: primi {i + 1} chunk tutti falliti con il "
                      f"servizio attivo per gli altri job -> stop generazione e refund.")
                raise _EdgeAllFailedAbort(failed_chunks, i + 1)
            if use_gemini and _ea_ratio <= 1.0:
                _proc = i + 1
                if _proc >= _ea_min and (failed_chunks / _proc) > _ea_ratio:
                    print(f"[{job_id}] Gemini EARLY-ABORT: {failed_chunks}/{_proc} "
                          f"({failed_chunks/_proc:.1%}) > {_ea_ratio:.0%} su campione "
                          f">= {_ea_min} -> stop generazione e refund.")
                    raise _GeminiQualityAbort(failed_chunks, _proc)

        def _retry_failed_chunks():
            """Ripassa i chunk falliti prima dell'assembly, in round distanziati
            da pause crescenti: un blackout breve del provider (12/10/2026, 403
            di edge per due ore) non deve lasciare buchi di silenzio nel libro
            se il servizio torna mentre il job e' ancora in corso. Ritorna
            `{indice: part_path}` dei chunk recuperati, con `failed_chunks` e
            il segno su disco gia' aggiornati. VoxCPM (per capitolo) e i motori
            diretti (pre-sintesi parallela) hanno i loro ritentativi e restano fuori."""
            nonlocal failed_chunks
            recovered = {}
            if use_voxcpm or direct or not _failed_idx:
                return recovered
            rounds, pause = _failed_chunk_retry_params()
            for rnd in range(1, rounds + 1):
                pending = sorted(_failed_idx)
                if not pending:
                    break
                print(f"[{job_id}] Retry failed chunks: round {rnd}/{rounds}, "
                      f"{len(pending)} chunk, pausa {pause * rnd:.0f}s")
                job["progress_message"] = f"Retrying {len(pending)} failed chunks..."
                until = time.time() + pause * rnd
                while time.time() < until:
                    if _check_cancelled():
                        raise _CancelledError("Job cancelled")
                    time.sleep(min(1.0, max(0.0, until - time.time())))
                for i in pending:
                    if _check_cancelled():
                        raise _CancelledError("Job cancelled")
                    result, part_path = _synthesize_chunk(i, plan[i])
                    if result is False:
                        continue
                    _failed_idx.discard(i)
                    failed_chunks -= 1
                    chunk_reuse.clear_failed(work_dir, i)
                    recovered[i] = part_path
            print(f"[{job_id}] Retry failed chunks: {len(recovered)} recuperati, "
                  f"{len(_failed_idx)} ancora falliti")
            return recovered

        def _part_duration_ms(part_path):
            """Durata in ms del file di un chunk (PCM dalla dimensione)."""
            if use_pcm and os.path.exists(part_path):
                return int(pcm_size_to_seconds(os.path.getsize(part_path),
                                               sample_rate=_pcm_sr) * 1000)
            return _get_audio_duration_ms(part_path)

        def _prepend_intro(parts, path, title, gap_ms=0):
            """Mette `path` in testa a `parts` come capitolo `title` (inserto
            iniziale): i capitoli slittano della sua durata piu' `gap_ms`, il
            silenzio che il concat mette dopo di lui. Ritorna lo slittamento."""
            nonlocal current_ms
            shift = _part_duration_ms(path) + gap_ms
            for c in m4b_chapters:
                c["start"] += shift
                c["end"] += shift
            m4b_chapters.insert(0, {"title": title, "start": 0, "end": shift})
            parts.insert(0, path)
            current_ms += shift
            return shift

        if single_file:
            all_parts = []
            m4b_chapters = []
            current_ms = 0
            if use_pcm and os.path.exists(silence_path):
                silence_ms = int(pcm_size_to_seconds(os.path.getsize(silence_path), sample_rate=_pcm_sr) * 1000)
            else:
                silence_ms = _get_audio_duration_ms(silence_path) if os.path.exists(silence_path) else 0
            prev_chapter_idx = -1
            failed_chunks = 0
            # Per il ripasso dei falliti: capitolo M4B e durata di ogni chunk.
            _chunk_ms = {}
            # Gap inter-chunk (Premium quality Gemini): pcm_concat inserira` un
            # silenzio di gap_ms_inter ms PRIMA di ogni elemento di all_parts
            # tranne il primo. Per mantenere allineati i marker M4B aggiorniamo
            # current_ms e l'end del capitolo corrente PRIMA di ogni append a
            # all_parts (escluso il primo). Il gap viene quindi attribuito al
            # capitolo "uscente" se inserito prima del silence_path, e al
            # capitolo "entrante" se inserito prima di un chunk audio (sia
            # all'interno di un capitolo, sia come primo chunk di un capitolo
            # nuovo senza silence_path: in questo caso l'ascoltatore sente
            # ~gap_ms di silenzio in testa al cap, che e` esteticamente OK).
            #
            # Dove comincia nel libro il PCM dei capitoli VoxCPM che hanno
            # code tagliate: serve a dire all'admin da che minuto ascoltarle.
            # Solo quei capitoli, non tutti: e' un indirizzo, non un indice.
            _vox_inizi_ms = {}
            _vox_teste_difettose = set()
            if use_voxcpm:
                for _r in ((job.get("voxcpm_actual") or {}).get(
                        "code_tagliate_dettaglio") or []):
                    if _r.get("testa") is not None:
                        _vox_teste_difettose.add(_r["testa"])
            for i, block in enumerate(plan):
                if _check_cancelled():
                    raise _CancelledError("Job cancelled")
                _update_progress(i, block)

                _log_progress(i)

                ch_idx = block["chapter_index"]
                ch_title = block["chapter_title"]

                # Silenzio all'inizio di ogni capitolo
                if ch_idx != prev_chapter_idx:
                    if os.path.exists(silence_path):
                        # Bump per il gap che verra` inserito PRIMA del silence:
                        # appartiene alla coda del capitolo precedente.
                        if gap_ms_inter and all_parts:
                            current_ms += gap_ms_inter
                            if m4b_chapters:
                                m4b_chapters[-1]["end"] += gap_ms_inter
                        all_parts.append(silence_path)
                        if m4b_chapters:
                            m4b_chapters[-1]["end"] = current_ms
                        # La frase di chiusura resta nel capitolo che chiude.
                        if not (book_outro.is_outro(block) and m4b_chapters):
                            m4b_chapters.append({"title": ch_title, "start": current_ms,
                                                 "end": current_ms})
                        m4b_chapters[-1]["end"] = current_ms + silence_ms
                        current_ms += silence_ms
                    else:
                        if m4b_chapters:
                            m4b_chapters[-1]["end"] = current_ms
                        if not (book_outro.is_outro(block) and m4b_chapters):
                            m4b_chapters.append({"title": ch_title, "start": current_ms,
                                                 "end": current_ms})
                    # Transizione da un capitolo reale al successivo = primo capitolo
                    # completato: su un job recuperato azzera i tentativi (progresso
                    # reale), così due deploy ravvicinati non bruciano il cap.
                    if prev_chapter_idx != -1 and job.get("recovered") and not job.get("_attempts_reset"):
                        job["_attempts_reset"] = True
                        try:
                            pending_jobs.reset_attempts(job_id)
                        except Exception:
                            pass
                    prev_chapter_idx = ch_idx

                result, part_path = _synthesize_chunk(i, block)
                _carry_tick(i)
                _note_chunk_outcome(i, result)
                # Bump per il gap che verra` inserito PRIMA di questo part_path
                # (Premium Gemini): aggiorna i timing M4B per il capitolo corrente.
                if gap_ms_inter and all_parts:
                    current_ms += gap_ms_inter
                    if m4b_chapters:
                        m4b_chapters[-1]["end"] += gap_ms_inter
                if i in _vox_teste_difettose:
                    _vox_inizi_ms[i] = (current_ms,
                                        m4b_chapters[-1]["start"] if m4b_chapters else 0)
                all_parts.append(part_path)

                # Log sul primo chunk per confermare che il TTS sta procedendo
                if i == 0:
                    print(f"[{job_id}] First chunk done: {part_path}, "
                          f"size={os.path.getsize(part_path) if os.path.exists(part_path) else 0}, "
                          f"failed={failed_chunks}")

                # Aggiorna timing per capitolo M4B
                duration = _part_duration_ms(part_path)
                if m4b_chapters:
                    m4b_chapters[-1]["end"] += duration
                _chunk_ms[i] = (len(m4b_chapters) - 1, duration)
                current_ms += duration

                job["processed_chars"] += block["chars"]
                if os.path.exists(part_path):
                    job["bytes_generated"] += os.path.getsize(part_path)

            # Un chunk recuperato cambia durata: il suo capitolo si allunga e
            # quelli successivi si spostano dello stesso delta.
            for _ri, _rpath in _retry_failed_chunks().items():
                _pos, _old_ms = _chunk_ms[_ri]
                _delta = _part_duration_ms(_rpath) - _old_ms
                if _pos >= 0:
                    m4b_chapters[_pos]["end"] += _delta
                    for _c in m4b_chapters[_pos + 1:]:
                        _c["start"] += _delta
                        _c["end"] += _delta
                current_ms += _delta

            if m4b_chapters:
                m4b_chapters[-1]["end"] = current_ms

            # Inserto iniziale del catalogo gratuito (catalog_intro, spec catalogo
            # §5.6): un capitolo a se' prima del primo, solo sul percorso PCM e
            # solo con ABM_CATALOG_INTRO_DIR fuori produzione. I capitoli slittano
            # della sua durata piu' il gap che pcm_concat mette dopo di lui.
            if use_pcm and catalog_intro is not None:
                _intro = catalog_intro.prepare(
                    voice, _norm_lang(_audit_language(job, info) or ""), sample_rate=_pcm_sr,
                    book_parts=[p for p in all_parts if p != silence_path],
                    work_dir=work_dir, gemini_accent=job.get("gemini_accent"))
                if _intro:
                    _shift = _prepend_intro(all_parts, _intro["path"], _intro["chapter"],
                                            gap_ms_inter if all_parts else 0)
                    _vox_inizi_ms = {k: (a + _shift, b + _shift)
                                     for k, (a, b) in _vox_inizi_ms.items()}
                    job["catalog_intro"] = {k: _intro[k]
                                            for k in ("key", "voice", "sha256", "gain_db")}
                    print(f"[{job_id}] Inserto iniziale {_intro['key']} ({_intro['voice']}, "
                          f"{_intro['gain_db']:+.1f} dB): {_shift} ms", flush=True)
            elif not use_pcm:
                # Inserto dei libri gratuiti edge (free_intro): MP3 come i
                # chunk, capitolo a se' prima del primo. Il silenzio d'inizio
                # capitolo del primo capitolo lo separa dal libro.
                _fi = _free_intro(job_id, job, info, voice, work_dir / "_free_intro.mp3")
                if _fi:
                    _prepend_intro(all_parts, _fi["path"], free_intro.CHAPTER_TITLE)

            if _vox_inizi_ms:
                _voxcpm_posiziona_code(job, _vox_inizi_ms)

            print(f"[{job_id}] All chunks processed: {total_chunks} total, {failed_chunks} failed")
            job["progress_message"] = "Merging audio..."
            safe_name = _safe_filename(info.title) or "audiolibro"

            # Da qui in poi il lavoro e' CPU-bound locale (encode FFmpeg): passa
            # dalla coda di ammissione. Rilascio esplicito a fine assembly + rete
            # di sicurezza nel finally della funzione.
            _asm_slot = _acquire_assembly_slot(job_id, job, "single-file",
                                               my_epoch=my_epoch, work_dir=work_dir)

            if use_pcm:
                # Gemini/Speechify: tutto PCM. Assembly diretto in base a output_format.
                final_mp3 = str(output_dir / f"{safe_name}.mp3")
                final_m4b = str(output_dir / f"{safe_name}.m4b")
                valid_m4b_ch = [c for c in m4b_chapters if c.get("end", 0) > c.get("start", 0)]
                cover_path = _prepare_m4b_cover_path(job, info.title, info.author, work_dir,
                                                     lang=_audit_language(job, info) or "")

                if output_format in ('mp3', 'zip', 'zip_rss'):
                    # Solo MP3 finale richiesto. L'esito NON e' opzionale: un merge
                    # fallito (o troncato) rimuove il file, e senza output il job
                    # viene fermato dalla guardia a fondo funzione invece di
                    # consegnare mezzo audiolibro.
                    _mp3_ok = pcm_to_mp3(all_parts, final_mp3, gap_ms=gap_ms_inter,
                                         sample_rate=_pcm_sr, extra_tags=gen_tags)
                    print(f"[{job_id}] PCM->MP3 merged: ok={_mp3_ok}, {final_mp3}, "
                          f"size={os.path.getsize(final_mp3) if os.path.exists(final_mp3) else 0}, "
                          f"gap_ms={gap_ms_inter}")
                else:
                    # M4B richiesto: percorso PCM->AAC diretto (niente MP3 intermedio)
                    job["progress_message"] = "Converting to M4B..."
                    # Stima durata FFmpeg dalla somma delle durate PCM. La durata
                    # si ricava dai BYTE, non da ffprobe: il PCM raw non ha header,
                    # quindi ffprobe risponde "N/A" per OGNI chunk (con ffprobe la
                    # somma era sempre 0 -> fallback a 60s -> barra M4B al 98% in
                    # due secondi e poi ferma, piu' una invocazione ffprobe per
                    # chunk buttata: 11 minuti sul job da 3906 chunk del 21/08/2026).
                    _pcm_bytes = 0
                    for _p in all_parts:
                        try:
                            _pcm_bytes += os.path.getsize(_p)
                        except OSError:
                            pass
                    print(f"[{job_id}] Starting PCM->M4B direct conversion: {final_m4b} (gap_ms={gap_ms_inter})")
                    m4b_ok = _run_m4b_conversion(
                        job, job_id, final_m4b,
                        lambda on_phase, status_out: pcm_to_aac_m4b_monitored(
                            all_parts, final_m4b,
                            on_phase=on_phase,
                            status_out=status_out,
                            chapters=valid_m4b_ch or None,
                            title=info.title, author=info.author or None,
                            cover_path=cover_path,
                            date=getattr(info, "date", None),
                            language=getattr(info, "language", None),
                            description=getattr(info, "description", None),
                            gap_ms=gap_ms_inter,
                            sample_rate=_pcm_sr,
                            extra_tags=gen_tags,
                        ),
                        audio_dur_sec=pcm_size_to_seconds(_pcm_bytes, sample_rate=_pcm_sr),
                        size_mb=_pcm_bytes / 1e6, label="PCM->M4B")
                    if not m4b_ok:
                        # Fallback: produci MP3 cosi' l'utente ha qualcosa. "Qualcosa"
                        # pero' deve essere il libro intero: se anche questo encode
                        # fallisce non resta alcun file e la guardia di fondo funzione
                        # trasforma il job in errore + rimborso. Consegnare un MP3
                        # troncato spacciandolo per completo e' esattamente il difetto
                        # che ha colpito il job 9dmJT_... (2026-08-16).
                        _mp3_ok = pcm_to_mp3(all_parts, final_mp3, gap_ms=gap_ms_inter,
                                             sample_rate=_pcm_sr, extra_tags=gen_tags)
                        print(f"[{job_id}] M4B failed, fallback MP3: ok={_mp3_ok}, "
                              f"{final_mp3}, "
                              f"size={os.path.getsize(final_mp3) if os.path.exists(final_mp3) else 0}")
            else:
                # Edge/Google: percorso storico (chunk MP3 -> concat MP3 -> eventuale M4B)
                final_mp3 = str(output_dir / f"{safe_name}.mp3")
                _concatenate_mp3(all_parts, final_mp3, extra_tags=gen_tags)
                print(f"[{job_id}] MP3 merged: {final_mp3}, "
                      f"size={os.path.getsize(final_mp3) if os.path.exists(final_mp3) else 0}")

            # Generate M4B too (skip for mp3-only format and for Gemini/Speechify, which already handled it)
            if not use_pcm and output_format != 'mp3':
                final_m4b = str(output_dir / f"{safe_name}.m4b")
                job["progress_message"] = "Converting to M4B..."
                # Stima durata FFmpeg dalla durata dell'MP3 gia' concatenato
                _mp3_dur_sec = 0.0
                try:
                    _d = _get_audio_duration_ms(final_mp3)
                    if _d:
                        _mp3_dur_sec = _d / 1000.0
                except Exception:
                    pass
                print(f"[{job_id}] Starting M4B conversion: {final_m4b}")
                # Cover hi-res: EPUB 1400x1400 → thumb esistente → branded fallback (PDF/TXT)
                cover_path = _prepare_m4b_cover_path(job, info.title, info.author, work_dir,
                                                     lang=_audit_language(job, info) or "")
                valid_m4b_ch = [c for c in m4b_chapters if c.get("end", 0) > c.get("start", 0)]
                _run_m4b_conversion(
                    job, job_id, final_m4b,
                    lambda on_phase, status_out: _convert_mp3_to_m4b_monitored(
                        final_mp3, final_m4b,
                        on_phase=on_phase,
                        status_out=status_out,
                        chapters=valid_m4b_ch or None,
                        title=info.title, author=info.author or None,
                        cover_path=cover_path,
                        date=getattr(info, "date", None),
                        language=getattr(info, "language", None),
                        description=getattr(info, "description", None),
                        extra_tags=gen_tags),
                    audio_dur_sec=_mp3_dur_sec,
                    size_mb=(os.path.getsize(final_mp3) if os.path.exists(final_mp3) else 0) / 1e6,
                    label="M4B generation")

            _release_assembly_slot(job, _asm_slot)
            _asm_slot = None

            for p in all_parts:
                if os.path.exists(p) and p != silence_path:
                    os.remove(p)

            # M4B fallito in formato 'm4b': invece del solo MP3, prepara un kit ZIP
            # (MP3 + chapters.json + ffmetadata + cover + script ffmpeg) con cui
            # l'utente può ricostruire l'M4B da sé. Best-effort: se fallisce, resta
            # comunque l'MP3 di ripiego già prodotto.
            if (output_format == 'm4b' and job.get("m4b_failed")
                    and not job.get("output_m4b") and os.path.exists(final_mp3)):
                try:
                    _kit_cover = cover_path if 'cover_path' in locals() else None
                    fallback_zip = str(output_dir / f"{safe_name}_audiolibro_capitoli.zip")
                    if build_m4b_rebuild_kit(
                            final_mp3, fallback_zip, chapters=m4b_chapters,
                            title=info.title, author=info.author or None,
                            cover_path=_kit_cover,
                            date=getattr(info, "date", None),
                            language=getattr(info, "language", None),
                            description=getattr(info, "description", None)):
                        job["output_m4b_fallback_zip"] = fallback_zip
                        print(f"[{job_id}] M4B rebuild kit ready: {fallback_zip}")
                    else:
                        print(f"[{job_id}] M4B rebuild kit build returned False")
                except Exception as _kit_err:
                    print(f"[{job_id}] M4B rebuild kit error (non-fatal): {_kit_err}")

            if output_format == 'm4b' and job.get("output_m4b"):
                # When the user requested M4B and conversion succeeded, the intermediate
                # MP3 is no longer needed: drop it to reclaim disk (a 500MB book stores
                # MP3 + M4B = ~1GB otherwise). For Gemini/Speechify there is no intermediate MP3.
                if not use_pcm and os.path.exists(final_mp3):
                    try:
                        mp3_size = os.path.getsize(final_mp3)
                        os.remove(final_mp3)
                        print(f"[{job_id}] Removed intermediate MP3 ({mp3_size} bytes) — M4B is the served format")
                    except OSError as e:
                        print(f"[{job_id}] Could not remove intermediate MP3: {e}")
                job["output_files"] = [job["output_m4b"]]
                job["output_name"] = f"{safe_name}.m4b"
                if os.path.exists(job["output_m4b"]):
                    job["bytes_generated"] = os.path.getsize(job["output_m4b"])
            else:
                # Per Gemini in modalita' m4b senza output_m4b (fallback dopo failure) usa MP3.
                # Per Edge/Google segue il percorso storico.
                if os.path.exists(final_mp3):
                    job["output_files"] = [final_mp3]
                    job["bytes_generated"] = os.path.getsize(final_mp3)
                else:
                    job["output_files"] = []
                if job.get("output_m4b"):
                    job["output_name"] = f"{safe_name}.m4b"
                else:
                    job["output_name"] = f"{safe_name}.mp3"

            # Log roll-up Gemini usage (record_usage gia' chiamato per chunk)
            if use_gemini:
                print(f"[{job_id}] Gemini usage total: model={gemini_usage['model_key']} "
                      f"input_tok={gemini_usage['input_tokens']} "
                      f"output_tok={gemini_usage['output_tokens']}")
        else:
            mp3_files = []
            m4b_chapters = []
            current_ms = 0
            current_chapter_parts = []
            current_chapter_idx = -1
            failed_chunks = 0
            chapter_by_idx = {ch.index: ch for ch in info.chapters}
            output_num_by_idx = {ch.index: pos + 1 for pos, ch in enumerate(info.chapters)}
            # Capitoli con chunk falliti: le parti restano su disco fino al
            # ripasso dei falliti, che poi ricodifica il capitolo.
            _kept_chapters = {}

            def _owner_ch(block):
                """Capitolo del file a cui va il blocco: la frase di chiusura
                sta nell'ultimo."""
                return _last_ch if book_outro.is_outro(block) else block["chapter_index"]

            def _encode_chapter(ch_idx, parts, mp3_path):
                ch = chapter_by_idx[ch_idx]
                if use_pcm:
                    if not pcm_to_mp3(parts, mp3_path, gap_ms=gap_ms_inter, sample_rate=_pcm_sr,
                                      extra_tags=gen_tags):
                        # Capitolo non codificabile (o troncato): lo ZIP
                        # risulterebbe incompleto senza che nulla lo segnali.
                        raise _AssemblyError(
                            f"chapter {output_num_by_idx.get(ch_idx, ch_idx)} "
                            f"({ch.title!r}) encode failed")
                else:
                    _concatenate_mp3(parts, mp3_path, extra_tags=gen_tags)

            def _remove_parts(parts):
                for p in parts:
                    if os.path.exists(p) and p != silence_path:
                        os.remove(p)

            def _add_chapter_mp3(ch_idx, mp3_path):
                nonlocal current_ms
                mp3_files.append(mp3_path)
                duration = _get_audio_duration_ms(mp3_path)
                m4b_chapters.append({"title": chapter_by_idx[ch_idx].title,
                                     "start": current_ms, "end": current_ms + duration})
                current_ms += duration

            def _flush_chapter(ch_idx, parts, *, reset_attempts):
                """Chiude il capitolo `ch_idx`: concatena/encoda le parti in un MP3
                numerato, aggiorna i capitoli M4B, lo segna come codificato per
                un eventuale restart e cancella le parti (non quelle di un
                capitolo con chunk falliti, che servono al ripasso). Con
                `reset_attempts`, al primo capitolo scritto di un job recuperato
                azzera i tentativi (progresso reale, anti-burn del cap)."""
                ch = chapter_by_idx[ch_idx]
                safe_title = _safe_filename(ch.title)[:50] or f"ch_{ch_idx}"
                out_num = output_num_by_idx.get(ch_idx, ch_idx)
                mp3_path = str(output_dir / f"{out_num:03d}_{safe_title}.mp3")
                _encode_chapter(ch_idx, parts, mp3_path)
                _add_chapter_mp3(ch_idx, mp3_path)
                if any(_owner_ch(plan[j]) == ch_idx for j in _failed_idx):
                    _kept_chapters[ch_idx] = (list(parts), mp3_path)
                else:
                    chunk_reuse.mark_chapter_done(work_dir, ch_idx, mp3_path)
                    _remove_parts(parts)
                if reset_attempts and job.get("recovered") and not job.get("_attempts_reset"):
                    job["_attempts_reset"] = True
                    try:
                        pending_jobs.reset_attempts(job_id)
                    except Exception:
                        pass

            for i, block in enumerate(plan):
                if _check_cancelled():
                    raise _CancelledError("Job cancelled")
                _update_progress(i, block)
                _log_progress(i)
                if (i == _outro_at and current_chapter_idx not in _reusable_chapters
                        and os.path.exists(silence_path)):
                    # Frase di chiusura: nell'MP3 dell'ultimo capitolo, dopo il
                    # silenzio d'inizio capitolo. Su un ultimo capitolo gia'
                    # codificato da un tentativo precedente si salta (sotto).
                    current_chapter_parts.append(silence_path)
                if _owner_ch(block) != current_chapter_idx:
                    if current_chapter_parts and current_chapter_idx >= 0:
                        _flush_chapter(current_chapter_idx, current_chapter_parts, reset_attempts=True)
                    current_chapter_parts = []
                    current_chapter_idx = block["chapter_index"]
                    if current_chapter_idx in _reusable_chapters:
                        # Codificato da un tentativo precedente: niente sintesi.
                        _add_chapter_mp3(current_chapter_idx,
                                         _reusable_chapters[current_chapter_idx])
                    elif os.path.exists(silence_path):
                        # Silenzio all'inizio del capitolo
                        current_chapter_parts.append(silence_path)
                if current_chapter_idx in _reusable_chapters:
                    _carry_tick(i)
                    job["processed_chars"] += block["chars"]
                    continue

                result, part_path = _synthesize_chunk(i, block)
                _carry_tick(i)
                _note_chunk_outcome(i, result)
                current_chapter_parts.append(part_path)

                # Log sul primo chunk per confermare che il TTS sta procedendo
                if i == 0:
                    print(f"[{job_id}] First chunk done (multi-file): {part_path}, "
                          f"size={os.path.getsize(part_path) if os.path.exists(part_path) else 0}, "
                          f"failed={failed_chunks}")

                job["processed_chars"] += block["chars"]
                if os.path.exists(part_path):
                    job["bytes_generated"] += os.path.getsize(part_path)

            print(f"[{job_id}] All chunks processed (multi-file): {total_chunks} total, {failed_chunks} failed, {len(mp3_files)} chapters assembled")

            if current_chapter_parts and current_chapter_idx >= 0:
                _flush_chapter(current_chapter_idx, current_chapter_parts, reset_attempts=False)

            # Ripasso dei falliti: i capitoli con chunk recuperati si
            # ricodificano e i marker M4B si ricalcolano dalle durate reali.
            _rifatti = {_owner_ch(plan[j]) for j in _retry_failed_chunks()}
            for _ci, (_parts, _mp3) in _kept_chapters.items():
                if _ci in _rifatti:
                    _encode_chapter(_ci, _parts, _mp3)
                _remove_parts(_parts)
            if _rifatti:
                current_ms = 0
                for _c, _mp3 in zip(m4b_chapters, mp3_files):
                    _d = _get_audio_duration_ms(_mp3)
                    _c["start"], _c["end"] = current_ms, current_ms + _d
                    current_ms += _d

            # Inserto dei libri gratuiti edge (free_intro): primo file dello
            # ZIP e primo episodio del podcast, con i tag di generazione come
            # gli altri.
            if not use_pcm:
                _fi_src = work_dir / "_free_intro.mp3"
                if _free_intro(job_id, job, info, voice, _fi_src):
                    _fi_mp3 = str(output_dir / free_intro.FILE_NAME)
                    _concatenate_mp3([str(_fi_src)], _fi_mp3, extra_tags=gen_tags)
                    _remove_parts([str(_fi_src)])
                    _prepend_intro(mp3_files, _fi_mp3, free_intro.CHAPTER_TITLE)

            # Coda di ammissione: da qui parte la parte CPU-bound del ramo
            # multi-file (deflate dello ZIP + concat + encode M4B). Gli encode
            # per-capitolo sopra restano fuori: sono interlacciati con la
            # sintesi e metterli sotto semaforo serializzerebbe l'intero job.
            _asm_slot = _acquire_assembly_slot(job_id, job, "multi-file",
                                               my_epoch=my_epoch, work_dir=work_dir)

            job["progress_message"] = "Creating ZIP..."
            safe_name = _safe_filename(info.title) or "audiolibro"

            # Include book cover in ZIP if available
            _include_cover_in_dir(job, output_dir)

            # Generate RSS XML for zip_rss format (before ZIP so it gets included)
            if output_format == 'zip_rss':
                try:
                    rss_fname = "podcast.xml"
                    rss_path = str(output_dir / rss_fname)
                    cover_file = ""
                    for _ext in ("jpg", "jpeg", "png"):
                        _candidate = output_dir / f"cover.{_ext}"
                        if _candidate.exists():
                            cover_file = _candidate.name
                            break
                    _generate_podcast_rss(info, mp3_files, rss_path,
                                          base_url=podcast_base_url,
                                          cover_filename=cover_file,
                                          rss_filename=rss_fname)
                    print(f"[{job_id}] RSS XML embedded in ZIP ({rss_fname})")
                    job["podcast_rss_included"] = True
                except Exception as e:
                    print(f"[{job_id}] RSS generation failed (non-fatal): {e}")

            # Build ZIP outside output_dir (make_archive can't write inside its
            # source), then move it inside so cleanup per-epoch handles it.
            _zip_tmp = shutil.make_archive(str(work_dir / f"_zip_{my_epoch}"), "zip", str(output_dir))
            zip_path = str(output_dir / f"{safe_name}.zip")
            shutil.move(_zip_tmp, zip_path)
            job["output_files"] = mp3_files
            job["output_name"] = f"{safe_name}.zip"
            job["output_zip"] = zip_path

            # Storage cleanup: per output_format zip / zip_rss i singoli MP3 sono
            # gia' contenuti nello ZIP (duplicazione completa su disco). Verifichiamo
            # integrita' dello ZIP, poi rimuoviamo i sorgenti per liberare spazio.
            # Per zip_rss richiediamo anche l'embed RSS riuscito: senza, il fallback
            # in /api/download_podcast ricostruisce lo ZIP dai singoli MP3.
            if output_format in ('zip', 'zip_rss'):
                _purge_ok = False
                try:
                    import zipfile as _zf_check
                    _purge_ok = (os.path.exists(zip_path)
                                 and os.path.getsize(zip_path) > 0
                                 and _zf_check.is_zipfile(zip_path))
                except Exception as _e_zfchk:
                    print(f"[{job_id}] ZIP integrity check failed: {_e_zfchk}")
                if output_format == 'zip_rss' and not job.get("podcast_rss_included"):
                    _purge_ok = False
                if _purge_ok:
                    _freed_bytes = 0
                    _purged_count = 0
                    for _mp3 in mp3_files:
                        try:
                            if os.path.exists(_mp3):
                                _freed_bytes += os.path.getsize(_mp3)
                                os.remove(_mp3)
                                _purged_count += 1
                        except OSError as _e_rm:
                            print(f"[{job_id}] Cleanup MP3 skip {_mp3}: {_e_rm}")
                    print(f"[{job_id}] ZIP cleanup: rimossi {_purged_count}/{len(mp3_files)} "
                          f"MP3 individuali ({_freed_bytes} byte liberati) — "
                          f"contenuto preservato in {os.path.basename(zip_path)}")

            # background M4B generation even in ZIP mode (skip for mp3, zip and zip_rss formats)
            if output_format not in ('mp3', 'zip', 'zip_rss'):
                try:
                    # Concatenate all MP3s into one for M4B conversion
                    temp_full_mp3 = str(work_dir / f"_full_temp_{my_epoch}.mp3")
                    _concatenate_mp3(mp3_files, temp_full_mp3)
                    final_m4b = str(output_dir / f"{safe_name}.m4b")
                    cover_path = _prepare_m4b_cover_path(job, info.title, info.author, work_dir,
                                                     lang=_audit_language(job, info) or "")

                    _mp3_dur_sec = 0.0
                    try:
                        _d = _get_audio_duration_ms(temp_full_mp3)
                        if _d:
                            _mp3_dur_sec = _d / 1000.0
                    except Exception:
                        pass
                    _run_m4b_conversion(
                        job, job_id, final_m4b,
                        lambda on_phase, status_out: _convert_mp3_to_m4b_monitored(
                            temp_full_mp3, final_m4b,
                            on_phase=on_phase,
                            status_out=status_out,
                            chapters=m4b_chapters or None,
                            extra_tags=gen_tags,
                            title=info.title, author=info.author or None,
                            cover_path=cover_path,
                            date=getattr(info, "date", None),
                            language=getattr(info, "language", None),
                            description=getattr(info, "description", None)),
                        audio_dur_sec=_mp3_dur_sec,
                        size_mb=(os.path.getsize(temp_full_mp3) if os.path.exists(temp_full_mp3) else 0) / 1e6,
                        label="background M4B generation")

                    if os.path.exists(temp_full_mp3):
                        os.remove(temp_full_mp3)
                except Exception as e:
                    print(f"[{job_id}] Background M4B generation failed: {e}")
                    job["m4b_failed"] = True

            _release_assembly_slot(job, _asm_slot)
            _asm_slot = None

            # Flag: podcast available (RSS included in ZIP for zip_rss; downloadable separately)
            job["podcast_ready"] = (output_format == 'zip_rss')
            job["podcast_info"] = info
            job["podcast_mp3s"] = mp3_files
            job["podcast_safe_name"] = safe_name

        # Cleanup silence file
        if os.path.exists(silence_path):
            os.remove(silence_path)

        # Sweep intermedi per-chunk rimasti in work_dir dopo l'assembly.
        # Il loop su all_parts (single-file) e su current_chapter_parts (multi-file)
        # rimuove i chunk audio, ma NON i file di debug per-chunk (prompt{i}.txt di
        # Gemini, .part*.txt/.pcm di tts_split) ne' eventuali chunk residui di un
        # branch interrotto. I file di output finali vivono in output_dir (subdir),
        # quindi una glob non-ricorsiva sul livello di work_dir non li tocca.
        try:
            for _pattern in ("chunk_*", "prompt*.txt", "*.filelist.txt",
                             chunk_reuse.MANIFEST_NAME, chunk_reuse.FAILED_NAME,
                             chunk_reuse.CHAPTERS_NAME):
                for _leftover in work_dir.glob(_pattern):
                    if _leftover.is_file():
                        try:
                            os.remove(_leftover)
                        except OSError as _e_rm:
                            print(f"[{job_id}] sweep leftover skip {_leftover.name}: {_e_rm}")
        except Exception as _e_sweep:
            print(f"[{job_id}] work_dir leftover sweep failed (non-fatal): {_e_sweep}")

        total_elapsed = time.time() - start_time
        job["progress_current"] = job["progress_total"]
        job["elapsed_seconds"] = round(total_elapsed)
        job["completed_at"] = time.time()
        job["last_poll"] = time.time()
        job["failed_chunks"] = failed_chunks
        # Calcolo ratio chunk falliti per decidere se il job e' "done" oppure "partial".
        # Soglia configurabile via ABM_GEMINI_MAX_FAILED_RATIO (default 5%).
        try:
            _max_failed_ratio = _env_float("ABM_GEMINI_MAX_FAILED_RATIO", 0.05)
        except (TypeError, ValueError):
            _max_failed_ratio = 0.05
        # Soglia per refund automatico su engine Gemini: se la frazione di
        # chunk silenziati supera questo valore, il job e' considerato fallito
        # (refund + notifica) invece di consegnato parziale. Default 0.0 =
        # qualsiasi chunk silenziato innesca il refund. Disabilita con un valore
        # > 1 (es. 2.0).
        try:
            _refund_failed_ratio = _env_float("ABM_GEMINI_REFUND_FAILED_RATIO", 0.0)
        except (TypeError, ValueError):
            _refund_failed_ratio = 0.0
        _tot_chunks_safe = max(1, int(total_chunks))
        _fail_ratio = failed_chunks / _tot_chunks_safe
        job["failed_chunks_ratio"] = round(_fail_ratio, 4)
        job["total_chunks"] = _tot_chunks_safe
        # Auto-refund su qualita' insufficiente (chunk silenziati sopra soglia).
        # Applicato solo su engine Gemini, dove il fallback a silenzio non
        # rappresenta l'output che l'utente ha pagato.
        if use_gemini and failed_chunks > 0 and _fail_ratio > _refund_failed_ratio:
            _gemini_quality_refund(job_id, job, voice, info,
                                   failed_chunks, _tot_chunks_safe)
            return

        # F3 — Guardia output muto (vedi _all_chunks_failed_exit).
        if not use_gemini and failed_chunks >= _tot_chunks_safe:
            _all_chunks_failed_exit(job_id, job, voice, info, engine,
                                    failed_chunks, _tot_chunks_safe)
            return

        # Guardia output: un assembly fallito (es. ENOSPC / disco pieno, errore
        # ffmpeg) puo' lasciare il job SENZA alcun file pur con failed_chunks=0
        # (i chunk TTS sono andati, ma il merge finale PCM->M4B/MP3 no). Senza
        # questo check il job verrebbe marcato "done" con output vuoto, con
        # conseguenze a cascata: email con link rotti, snapshot token vuoto,
        # /api/download in 500, e cleanup aggressivo che cancella la cartella.
        # Lo trattiamo come fallimento: status error + rimborso integrale.
        def _job_has_output():
            if job.get("output_m4b") and os.path.exists(job["output_m4b"]):
                return True
            for _f in (job.get("output_files") or []):
                if _f and os.path.exists(_f):
                    return True
            if job.get("output_zip") and os.path.exists(job["output_zip"]):
                return True
            return False

        if not _job_has_output():
            _set_job_status(job, "error")
            _user_msg = (
                "Generazione interrotta: impossibile salvare il file audio finale "
                "(spazio su disco insufficiente o errore di conversione). "
                "Nessun file e' stato prodotto: rimborso integrale gia' emesso."
            )
            job["error"] = _user_msg
            job["user_facing_error"] = _user_msg
            print(f"[{job_id}] EMPTY OUTPUT after assembly "
                  f"(failed_chunks={failed_chunks}, output_format={output_format}, "
                  f"m4b_failed={job.get('m4b_failed')}) -> error + refund.")
            _eng = _premium_name(engine)
            if _eng:
                # Premium: tasca job["payment"]; dal 2026-10-09 anche Speechify
                # e VoxCPM avvisano utente e admin (prima solo audit + rimborso).
                _premium_fail(job_id, job, voice, info, _eng, "failed_no_output_refunded",
                              "no_output: assembly failed", notify_reason="no_output",
                              failure_kind="generic",
                              reason_detail="empty output after assembly (disk full / ffmpeg error)",
                              chunks_total=_tot_chunks_safe, chunks_failed=failed_chunks)
                return
            _refund_llm_unless_delivered(job_id, job, "no_output")
            _mark_pending_failed(job_id, "failed_no_output_refunded")
            return

        _is_partial = _fail_ratio > _max_failed_ratio
        if _is_partial:
            job["status_partial_reason"] = (
                f"failed_chunks_ratio={_fail_ratio:.1%} exceeds threshold "
                f"{_max_failed_ratio:.1%}"
            )
            job["progress_message"] = (
                f"Completato parzialmente: {failed_chunks}/{_tot_chunks_safe} chunk falliti "
                f"({_fail_ratio:.1%})"
            )
            print(f"[{job_id}] PARTIAL: {job['status_partial_reason']}")
        elif failed_chunks > 0:
            job["progress_message"] = f"Done! ({failed_chunks} chunk(s) skipped due to TTS errors)"
            print(f"[{job_id}] Completed with {failed_chunks} failed chunk(s) "
                  f"(ratio {_fail_ratio:.1%} <= {_max_failed_ratio:.1%})")
        else:
            job["progress_message"] = "Done!"

        # Snapshot the .abm into this epoch's output_dir so it is preserved
        # alongside the audio files. Always regenerate (even if a previous
        # optimization-phase ABM exists at work_dir root) so the snapshot
        # reflects the current optimized_chapters state and ends up inside
        # the per-epoch folder.
        if job.get("ai_optimized"):
            try:
                abm_path, abm_name = _generate_optimized_abm(job_id)
                job["optimized_abm_path"] = abm_path
                job["optimized_abm_name"] = abm_name
                print(f"[{job_id}] .abm snapshot in {abm_path}")
            except Exception as e:
                print(f"[{job_id}] Failed to write .abm: {e}")
                job["abm_generation_error"] = str(e)

        _finalize_delivery(job_id, job, info, voice, engine, _is_partial)

    except _GeminiQualityAbort as _qa:
        # Early-abort: troppi chunk silenziati sul campione iniziale. Stesso path
        # di fallimento-qualita' del controllo a fine loop, ma valutato sui chunk
        # processati (denominatore = _qa.processed), senza completare il libro.
        _gemini_quality_refund(job_id, job, voice, info,
                               _qa.failed, _qa.processed, early=True)
        return
    except _EdgeAllFailedAbort as _ea:
        job["failed_chunks"] = _ea.failed
        job["total_chunks"] = max(1, int(total_chunks))
        _all_chunks_failed_exit(job_id, job, voice, info, engine,
                                _ea.failed, _ea.processed)
        return
    except _CancelledError:
        still_current = job.get("gen_epoch", 0) == my_epoch
        partial_audio_delivered = False
        partial_download_url = None

        if still_current and use_gemini:
            try:
                # Base del trattenuto: LISTINO sull'audio gia' prodotto
                # (tariffa €/ora x secondi reali), mai il costo del backend
                # che ha eseguito: un failover a meta' job non deve cambiare
                # quanto tratteniamo per lo stesso lavoro consegnato.
                paid, retained, refund = _cancel_retention(
                    job, "gemini", voice, info)

                # Encoding MP3 parziale (best-effort)
                try:
                    pcm_files = []
                    if work_dir.exists():
                        pcm_files = sorted(work_dir.glob("chunk_*.pcm"))
                        pcm_files = [str(p) for p in pcm_files if p.stat().st_size > 0]
                    if pcm_files:
                        partial_mp3 = output_dir / f"{job_id}_partial.mp3"
                        output_dir.mkdir(parents=True, exist_ok=True)
                        gap = gemini_tts.inter_chunk_gap_ms() if gemini_tts is not None else 100
                        ok = pcm_to_mp3(pcm_files, str(partial_mp3), gap_ms=gap,
                                        extra_tags=_generation_tags(
                                            job, info, voice, job.get("rate", "+0%")))
                        if ok and partial_mp3.exists() and partial_mp3.stat().st_size > 0:
                            partial_audio_delivered = True
                            token = str(uuid.uuid4())
                            _download_tokens[token] = {
                                "job_id": job_id,
                                "created_at": time.time(),
                                "download_type": "audio",
                                "output_file": str(partial_mp3),
                                "output_format": "mp3",
                                "book_title": (getattr(info, "title", "") or
                                               job.get("original_filename", "")),
                                "original_filename": job.get("original_filename", ""),
                                "lang": job.get("browser_lang", "en"),
                                "is_gemini": True,
                                "partial_cancel": True,
                                "client_id": job.get("client_id", ""),
                            }
                            _save_tokens()
                            _account_notify_token(job_id, token)
                            partial_download_url = (f"{BASE_URL}/dl/{token}/download"
                                                     if BASE_URL else f"/dl/{token}/download")
                            job["partial_download_url"] = partial_download_url
                            job["partial_download_token"] = token
                except Exception as enc_err:
                    print(f"[{job_id}] Cancel partial encoding failed (non-fatal): {enc_err}")

                progress_pct = _progress_pct(job)
                job["cancel_meta"] = {
                    "paid_eur": round(paid, 2),
                    "retained_eur": retained,
                    "refund_eur": refund,
                    "progress_pct": progress_pct,
                    "partial_audio_delivered": partial_audio_delivered,
                }

                outcome = "cancelled_partial" if retained > 0 else "cancelled_refunded"
                _write_premium_audit(job_id, job, voice, info, outcome, "gemini")

                refund_result = _refund_gemini_payment(
                    job_id, job, "cancelled", retained_eur=retained)

                if partial_audio_delivered:
                    _send_cancel_email(job_id, job, info, paid, retained, refund,
                                       refund_result, partial_download_url)
            except Exception as cancel_err:
                print(f"[{job_id}] Cancel partial flow error (fallback to legacy): {cancel_err}")
                _write_premium_audit(job_id, job, voice, info, "cancelled_refunded", "gemini")
                try:
                    _refund_gemini_payment(job_id, job, "cancelled", retained_eur=0.0)
                except Exception as refund_err:      # noqa: BLE001
                    # Soldi non restituiti: traccia nel job e nell'activity
                    # log (console admin), non un `pass` muto (M4).
                    job["refund_error"] = str(refund_err)[:200]
                    print(f"[{job_id}] Cancel fallback refund FAILED: {refund_err}", flush=True)
                    _log_activity(job_id, job.get("original_filename", ""), "REFUND_FAILED",
                                  job.get("client_id", ""), job.get("client_ip", ""),
                                  str(refund_err)[:80], "")
        elif use_gemini and not still_current:
            print(f"[{job_id}] Gemini cancel STALE - no refund/audit")
        elif (direct or use_voxcpm) and still_current:
            # Trattenuta solo sul cancel utente, rimborso del resto; nessun
            # audio parziale. I capitoli VoxCPM restano nella work_dir per il
            # riuso (`_cancel_cleanup_workdir`).
            _cancel_refund_no_partial(job_id, job, voice, info, _premium_name(engine))

        if still_current:
            # Cancel volontario = job concluso per il batch: senza questo mark
            # il recovery al riavvio rigenererebbe un job gia' rimborsato.
            # Un eventuale rilancio interattivo passa da /api/generate, che
            # ri-registra il descrittore (upsert -> state='pending').
            _mark_pending_failed(job_id, "cancelled")
            _set_job_status(job, "analyzed")
            job["progress_message"] = "Cancelled"
            # "analyzed" non e' un terminale: senza questa notifica la riga
            # di storico account resta "running" per sempre, anche dopo che
            # la cleanup "stale analyzed" ha tolto il job dalla memoria
            # (incidente uLTdBu1Pwz6NkxjMejBrPA, 24/09/2026). Il kill admin
            # non e' una scelta dell'utente: per lui il job e' fallito.
            _account_notify_status(
                job, "error" if job.get("server_interrupted") else "cancelled")
            _cancel_cleanup_workdir(job, job_id, work_dir, partial_audio_delivered)

        _refund_quota_unclaimed_recovery(job_id, job)
        print(f"[{job_id}] Generation cancelled, resources freed"
              f"{' (stale)' if not still_current else ''}.")
        _log_activity(job_id, job.get("original_filename", ""), "CANCEL",
                      job.get("client_id", ""), job.get("client_ip", ""),
                      job.get("voice", ""), job.get("browser_lang", ""))

    except BaseException as e:
        # SystemExit/KeyboardInterrupt devono propagare — non sopprimerli.
        if isinstance(e, (SystemExit, KeyboardInterrupt)):
            raise

        if isinstance(e, _StaleAssemblyError):
            # Uscita pulita: questo thread non possiede piu' il job. Nessun
            # marker forense, nessuno stato toccato, nessun rimborso — lo stato
            # appartiene alla epoch corrente, che sta consegnando o ha gia'
            # consegnato. Marcare `error` qui e' il bug che ha prodotto i 404
            # sul download del 23/08/2026. Lo slot lo restituisce il finally.
            print(f"[{job_id}] {e} — thread terminato senza toccare lo stato")
            return

        # La job dir cancellata sotto il thread non e' una morte silenziosa:
        # e' il cleanup per heartbeat perso, cioe' un annullamento deliberato
        # che il thread scopre in ritardo. Il doppio requisito (flag di
        # annullamento *e* cartella mancante) tiene fuori il caso in cui la
        # dir sia stata ripulita da un path di consegna andato a buon fine.
        _dir_gone = (isinstance(e, _JobDirGoneError)
                     or _job_dir_gone(job, work_dir))

        if _dir_gone:
            # Nessun marker forense: non c'e' piu' una work_dir da preservare,
            # e la riga sotto dice gia' tutto quello che serve a leggere il
            # log. L'esito resta `error` (nulla consegnato -> storno della
            # quota gratuita e rimborso dei job premium, piu' sotto).
            print(f"[{job_id}] generazione interrotta: la cartella del job e' "
                  f"stata rimossa dal cleanup mentre la sintesi era in corso "
                  f"— {type(e).__name__}: {e}")
        else:
            # Marker forense: preserva la work_dir per analisi post-mortem
            # anche se il codice di cleanup successivo dovesse fallire.
            _write_forensic_marker(
                job_id,
                kind="silent_death",
                outcome="error",
                reason_detail=f"{type(e).__name__}: {str(e)[:300]}",
            )
            print(f"[{job_id}] FORENSIC: silent thread death — "
                  f"{type(e).__name__}: {e}")

        # Quota Gemini (RPD/daily) e budget guard interno: il job e' interrotto
        # a meta'. L'audio parziale non viene consegnato, quindi l'operazione e'
        # da considerare FALLITA per l'utente -> refund integrale + notifica.
        _is_quota = False
        _is_budget = False
        if use_gemini and gemini_tts is not None:
            try:
                _is_quota = isinstance(e, gemini_tts.GeminiQuotaExhausted)
                _is_budget = isinstance(e, gemini_tts.GeminiBudgetExceeded)
            except Exception:
                _is_quota = False
                _is_budget = False
        if _is_quota or _is_budget:
            pause_reason = getattr(e, "reason",
                                   getattr(e, "scope",
                                           "budget" if _is_budget else "quota"))
            retry_after = getattr(e, "retry_after_sec", None)
            # Salviamo i campi pause_* per diagnostica (UI/log) ma marchiamo
            # il job come ERROR: l'utente vede l'operazione fallita e riceve
            # rimborso completo (i chunk prodotti non sono consegnabili).
            job["gemini_paused"] = True
            job["gemini_pause_reason"] = pause_reason
            job["gemini_pause_retry_after_sec"] = retry_after
            job["gemini_pause_message"] = str(e)
            _set_job_status(job, "error")
            if _is_quota:
                _user_msg = ("Generazione interrotta: quota giornaliera del "
                             "servizio voci PREMIUM esaurita. Hai diritto al "
                             "rimborso integrale, gia' emesso automaticamente.")
            else:
                _user_msg = ("Generazione interrotta: limite di spesa "
                             "raggiunto. Hai diritto al rimborso integrale, "
                             "gia' emesso automaticamente.")
            job["error"] = _user_msg
            job["user_facing_error"] = _user_msg
            _outcome = "failed_quota_refunded" if _is_quota else "failed_budget_refunded"
            print(f"[{job_id}] Gemini job FAILED for {pause_reason} "
                  f"(retry_after={retry_after}s) -> full refund triggered.")
            # Rimborso, poi notifica esplicita all'utente che ha pagato (oltre
            # al voucher gia' inviato per PayPal da _refund_gemini_payment).
            _premium_fail(job_id, job, voice, info, "gemini", _outcome,
                          f"quota_exhausted: {pause_reason}" if _is_quota
                          else f"budget_exceeded: {pause_reason}",
                          kind="quota" if _is_quota else "budget", is_quota=_is_quota,
                          notify_reason=pause_reason,
                          reason_detail=f"{pause_reason} | retry_after={retry_after}s | {str(e)[:200]}")
            import traceback
            traceback.print_exc()
            return
        _set_job_status(job, "error")
        job["error"] = str(e)
        # GeminiUnavailable (kill-switch attivo / capability assente al boot):
        # propagata dal chunk loop invece di silenziare l'intero libro
        # (incidente 2026-06). Messaggio utente generico (mai nominare il
        # provider nella UI) + rimborso integrale via path failed_refunded.
        # Vale per i tre motori (VoxcpmUnavailable compreso, dal 2026-10-09).
        _is_unavailable = isinstance(e, _tts_engines.unavailable_exceptions())
        # Letto dalla console del catalogo: il libro si rifa' con un altro
        # motore solo se e' stata la voce a mancare, non per un guasto nostro.
        job["engine_unavailable"] = _is_unavailable
        if _is_unavailable:
            _user_msg = ("Generazione interrotta: il motore voci PREMIUM non "
                         "e' disponibile al momento. Hai diritto al rimborso "
                         "integrale, gia' emesso automaticamente. Riprova "
                         "piu' tardi.")
            job["error"] = _user_msg
            job["user_facing_error"] = _user_msg
        elif isinstance(e, _AssemblyError):
            # La narrazione era corretta: e' il montaggio del file finale ad
            # essere fallito. All'utente non serve il dettaglio tecnico, ma
            # deve essere chiaro che non riceve un file parziale.
            _user_msg = ("Generazione interrotta durante il montaggio del file "
                         "audio finale. Il file sarebbe risultato incompleto e "
                         "non e' stato consegnato: hai diritto al rimborso "
                         "integrale, gia' emesso automaticamente.")
            job["error"] = _user_msg
            job["user_facing_error"] = _user_msg
            print(f"[{job_id}] ASSEMBLY FAILED -> error + refund, nessuna consegna: {e}")
        if use_gemini:
            # Copy utente "qualita'" (errore generico, parziale non consegnabile).
            _premium_fail(job_id, job, voice, info, "gemini", "failed_refunded", f"failed: {e}",
                          notify_reason=f"generic_error: {e}", failure_kind="quality",
                          reason_detail=f"{type(e).__name__}: {str(e)[:300]}")
        if direct:
            _premium_job_failed(job_id, job, voice, info, e, direct)
        if use_voxcpm:
            _premium_job_failed(job_id, job, voice, info, e, "voxcpm")
        if not _dir_gone:
            import traceback
            traceback.print_exc()
    finally:
        # Rete di sicurezza: un'eccezione o una cancellazione a meta' encode non
        # deve lasciare uno slot di assembly occupato per sempre. release() e'
        # idempotente e no-op se lo slot e' gia' stato restituito.
        # Il flag va tolto anche quando lo slot non e' mai stato assegnato
        # (abort stale sollevato dentro l'acquire): altrimenti resterebbe a
        # sospendere il purge del job per l'intera finestra di grazia.
        try:
            job.pop("assembly_started_at", None)
        except Exception:
            pass
        if _asm_slot is not None:
            try:
                _release_assembly_slot(job, _asm_slot)
            except Exception as _e_slot:
                print(f"[{job_id}] assembly slot release error (non-fatale): {_e_slot}")
        loop.close()
