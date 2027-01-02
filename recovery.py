"""recovery — recupero al boot dei job interrotti da un riavvio (E3, seam
recovery orfani, 2026-10-10).

Spostato pari pari da `audiobook_app`: il gate che decide se un job premium
orfano puo' ripartire (modello ritirato, cap caratteri, quota gratuita,
pagamento), la ri-accodatura (`_reenqueue_orphan`), la consegna gia'
avvenuta, il ripiego con rimborso ed email «interrotto»
(`_orphan_fallback`) e il giro `_recover_orphan_jobs` chiamato
all'avvio. I descrittori vivono in `pending_jobs`.

`configure(...)` riceve dalla app, come funzioni risolte a ogni chiamata
(i test le sostituiscono sulla app), gli helper in FUNCS (parsing del
libro, quota gratuita, prezzo, rimborso, log, `run_generation`/
`run_optimization` del motore, che un modulo di servizio non importa) e
`jobs`; per riferimento il lock dei job. Non importa `audiobook_app`.
"""
from copy import copy
import os
import threading
import time

import activity_log
import book_guard
import email_service
import book_outro
import free_intro
import free_quota
import free_tts_quota
import gemini_tts
import i18n as _i18n
import job_liveness
import payment
import pending_jobs
import tts_engines
import voice_clone
import voxcpm_tts
from env_utils import env_bool, env_int
from text_reflow import (expand_book_abbreviations, paren_strip_flags, reads_round_parens,
                         reads_square_brackets)
from voice_utils import is_cloned_voice, is_gemini_voice as _is_gemini_voice

_cfg = {}
_jobs_lock = None

FUNCS = ['_abuse_reset_recovery_markers', '_assert_priced_on_real_text', '_effective_max_text_chars', '_free_quota_book_chars', '_free_quota_log', '_log_activity', '_parse_book', '_premium_quota_decision', '_refund_payment_on_orphan', '_smtp_available', '_voice_for_log', '_voice_model_key', 'run_generation', 'run_optimization']
VALUES = ('jobs',)


def configure(*, _jobs_lock, **fns):
    """`fns`: una funzione per ogni nome in FUNCS e VALUES (la app passa
    lambda che risolvono i suoi globali a ogni chiamata)."""
    missing = [n for n in FUNCS + list(VALUES) if n not in fns]
    assert not missing, f"recovery.configure: mancano {missing}"
    _cfg.update(fns)
    globals()["_jobs_lock"] = _jobs_lock


# Valori della app usati dal codice spostato: risolti a ogni chiamata.
def _jobs():
    return _cfg["jobs"]()


# Gli stessi nomi che il codice usava in audiobook_app: ogni chiamata passa
# dalla funzione configurata, cosi' `monkeypatch.setattr(audiobook_app, ...)`
# nei test vale anche qui.
def _abuse_reset_recovery_markers(*a, **k):
    return _cfg["_abuse_reset_recovery_markers"](*a, **k)

def _assert_priced_on_real_text(*a, **k):
    return _cfg["_assert_priced_on_real_text"](*a, **k)

def _effective_max_text_chars(*a, **k):
    return _cfg["_effective_max_text_chars"](*a, **k)

def _free_quota_book_chars(*a, **k):
    return _cfg["_free_quota_book_chars"](*a, **k)

def _free_quota_log(*a, **k):
    return _cfg["_free_quota_log"](*a, **k)

def _log_activity(*a, **k):
    return _cfg["_log_activity"](*a, **k)

def _parse_book(*a, **k):
    return _cfg["_parse_book"](*a, **k)

def _premium_quota_decision(*a, **k):
    return _cfg["_premium_quota_decision"](*a, **k)

def _refund_payment_on_orphan(*a, **k):
    return _cfg["_refund_payment_on_orphan"](*a, **k)

def _smtp_available(*a, **k):
    return _cfg["_smtp_available"](*a, **k)

def _voice_for_log(*a, **k):
    return _cfg["_voice_for_log"](*a, **k)

def _voice_model_key(*a, **k):
    return _cfg["_voice_model_key"](*a, **k)

def run_generation(*a, **k):
    return _cfg["run_generation"](*a, **k)

def run_optimization(*a, **k):
    return _cfg["run_optimization"](*a, **k)


class _RecoveryRejected(Exception):
    """Il descrittore NON va rilanciato: motivo nel messaggio."""


# --- job gratuiti in modalita' heartbeat --------------------------------------
# Un job senza email ne' account vive solo in `jobs{}`: il deploy (SIGTERM) lo
# uccideva senza rimborso della quota caratteri (21/12/2026 09:42, 6 job
# persi, uno al 66%). Allo spegnimento pulito il job ancora seguito da una
# pagina viene parcheggiato in `pending_jobs` con `heartbeat: True`; il boot
# lo rilancia nella stessa modalita' (niente email, heartbeat attivo) e toglie
# subito il descrittore: vale solo per il riavvio che lo ha scritto.

# Marker sul job recuperato: nessuna richiesta del proprietario e' ancora
# arrivata dopo il riavvio. Lo toglie `_check_job_owner`; se il job muore per
# heartbeat con il marker ancora su, la quota caratteri torna al client.
HB_AWAIT_CLIENT = pending_jobs.HB_AWAIT_CLIENT


def _heartbeat_parkable(job, now):
    if not isinstance(job, dict) or job.get("status") != "generating":
        return False
    if job.get("email_registered") or job.get("cancelled") or job.get("abuse_terminated"):
        return False
    if not (job.get("client_id") and job.get("voice")):
        return False
    # Pagina muta da troppo: il job sarebbe morto comunque.
    try:
        return not job_liveness.is_abandoned(job, 0, now)
    except (TypeError, ValueError):
        return False


def park_heartbeat_jobs(build_descriptor):
    """Allo spegnimento pulito (SIGTERM): scrive un descrittore `heartbeat`
    per ogni job gratuito in generazione con una pagina ancora collegata.
    `build_descriptor(job, phase)` e' quello della app. Mai bloccante oltre
    pochi secondi, mai un'eccezione: lo spegnimento non si ferma qui.
    Ritorna gli id parcheggiati."""
    parked = []
    try:
        now = time.time()
        got = _jobs_lock.acquire(timeout=2) if _jobs_lock is not None else False
        try:
            items = list(_jobs().items())
        finally:
            if got:
                _jobs_lock.release()
        for job_id, job in items:
            if job_id.startswith("_") or not _heartbeat_parkable(job, now):
                continue
            try:
                if pending_jobs.active(job_id) is not None:
                    continue
                rec = build_descriptor(job, "generate")
                rec["heartbeat"] = True
                rec["parked_at"] = now
                _ref = job.get("_free_tts_quota_ref")
                if _ref:
                    rec["free_tts_quota_ref"] = list(_ref)
                pending_jobs.register(job_id, "generate", rec)
                parked.append(job_id)
            except Exception as e:  # noqa: BLE001 - un job non ferma gli altri
                print(f"[recover] {job_id}: parcheggio heartbeat fallito: {e}", flush=True)
        if parked:
            print(f"[recover] spegnimento: {len(parked)} job heartbeat parcheggiati "
                  f"per il riavvio: {', '.join(parked)}", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"[recover] parcheggio heartbeat fallito: {e}", flush=True)
    return parked


def _finalize_heartbeat(job_id):
    try:
        pending_jobs.finalize(job_id)
    except Exception as e:  # noqa: BLE001
        print(f"[recover] finalize heartbeat {job_id} failed: {e}")


def _refund_heartbeat_quota(job_id, rec):
    """Job heartbeat che il riavvio non riporta in vita: la quota caratteri
    consumata alla partenza torna al client (idempotente)."""
    ref = rec.get("free_tts_quota_ref") if rec.get("heartbeat") else None
    if not ref:
        return 0
    try:
        n = free_tts_quota.refund(ref[0], ref[1], email=ref[2] if len(ref) > 2 else "")
        if n:
            print(f"[recover] {job_id}: quota caratteri restituita: -{n:,} chars "
                  f"(job heartbeat non ripartito)", flush=True)
            # Letto da `interrupted_by_restart`: la pagina lo dice all'utente.
            pending_jobs.patch(job_id, {"quota_refunded_chars": n})
        return n
    except Exception as e:  # noqa: BLE001
        print(f"[recover] {job_id}: storno quota caratteri fallito: {e}", flush=True)
        return 0


def _orphan_reject(job_id, rec, reason):
    """Chiude un descrittore che non va rilanciato e per cui NON c'e' nulla da
    rimborsare (nessun pagamento agganciato): niente email "interrotto" — il
    job non e' mai partito o non e' piu' eseguibile alle condizioni originali —
    solo mark failed, cosi' il boot successivo non ci riprova."""
    print(f"[recover] {job_id}: NON rilanciato -> {reason}; descrittore chiuso "
          f"(nessun pagamento da rimborsare)", flush=True)
    _refund_heartbeat_quota(job_id, rec)
    try:
        pending_jobs.mark_failed(job_id)
    except Exception as e:
        print(f"[recover] mark_failed {job_id} failed: {e}")


def _recovery_reject_retired_model(voice):
    """Solleva _RecoveryRejected se la voce e' di un modello Gemini ritirato.

    Rigenerare con un altro modello cambierebbe la voce a meta' libro. Il
    reject porta il job pagato al rimborso standard (_orphan_fallback), quello
    non pagato a _orphan_reject. Vale anche per il ramo optimize senza .abm,
    che non passa da _recovery_generate_gate.
    """
    voice = (voice or "").strip()
    if _is_gemini_voice(voice) and gemini_tts is not None:
        _mk = _voice_model_key(voice)
        if _mk not in gemini_tts.GEMINI_MODELS:
            raise _RecoveryRejected(f"modello ritirato: {_mk}")


def _recovery_generate_gate(job_id, rec, info):
    """Gate PREZZO/QUOTA/CAP per un job che il recovery sta per mandare a
    run_generation. Replica i controlli di /api/generate che il recovery
    bypassa (incidente 1rDPmro8ROjYKcGLo8Outw, 31/08/2026: descrittore
    'generate' con voce PREMIUM per un job mai partito -> al boot il libro
    INTERO, 1,6M caratteri, sintetizzato gratis senza stima ne' quota).

    Ritorna {"info", "estimate_key", "estimate", "quota_charge"}; solleva
    _RecoveryRejected se il job non deve partire.

    - selezione capitoli del descrittore applicata su una COPIA di `info`,
      fail-closed (nessuna corrispondenza -> reject, non "tutto il libro");
    - voce premium: cap caratteri, stima ex-ante (persistita dal chiamante
      sul job per l'audit), e se il descrittore NON ha un pagamento la
      generazione parte solo se la quota gratuita la copre (`quota_charge`
      da consumare alla partenza).
    """
    voice = (rec.get("voice") or "").strip()
    all_chs = list(getattr(info, "chapters", []) or [])
    sel = list(rec.get("selected_chapters") or [])
    if sel:
        _by_idx = {ch.index: ch for ch in all_chs}
        chs = [_by_idx[i] for i in sel if i in _by_idx]
        if not chs:
            raise _RecoveryRejected(
                f"selezione capitoli {sel} senza corrispondenza nel libro "
                f"ri-parsato ({len(all_chs)} capitoli)")
        if len(chs) != len(all_chs):
            info = copy(info)
            info.chapters = chs
    else:
        chs = all_chs
    out = {"info": info, "estimate_key": None, "estimate": None, "quota_charge": None}
    eng = tts_engines.premium_for_voice(voice)
    _recovery_reject_retired_model(voice)
    if eng is None:
        return out
    total_chars = sum(getattr(ch, "char_count", 0) or 0 for ch in chs)
    max_chars = _effective_max_text_chars(voice, None)
    if total_chars > max_chars:
        raise _RecoveryRejected(
            f"{total_chars:,} caratteri oltre il cap {max_chars:,} della voce premium")
    lang = (_i18n.norm_lang((rec.get("gen_lang") or rec.get("lang")
             or getattr(info, "language", "") or "it")) or "it")
    # Il testo tra parentesi scelto al lancio: la stima e' quella del pagamento.
    paren = paren_strip_flags(rec)
    if is_cloned_voice(voice):
        # Voce campionata (VoxCPM o studio). Stesso ruling di /api/generate:
        # locale del DESCRITTORE (non della voce, altrimenti il confronto
        # sarebbe tautologico) - '' se il descrittore non lo porta, resta il
        # solo confronto lingua.
        _vc_locale = (rec.get("locale") or "").strip()
        _err = voice_clone.check_use(voice, (rec.get("client_id") or "").strip(), lang, _vc_locale)
        if _err:
            raise _RecoveryRejected(f"voce campione non usabile: {_err}")
    if eng.name == "gemini":
        if gemini_tts is None:
            raise _RecoveryRejected("modulo gemini_tts non disponibile")
        est = tts_engines.estimate("gemini", chs, voice, language=lang,
                                   rate_pct=rec.get("rate", "+0%"), **paren)
    elif eng.name == "voxcpm":
        if voxcpm_tts is None:
            raise _RecoveryRejected("modulo voxcpm_tts non disponibile")
        est = tts_engines.estimate("voxcpm", chs, voice, language=lang, **paren)
    else:
        # Speechify e Pocket: listino a caratteri.
        est = tts_engines.estimate(eng.name, chs, language=lang, **paren)
    key = eng.estimate_key
    if not _assert_priced_on_real_text(job_id, chs, est.get("chars_total", 0)):
        raise _RecoveryRejected("stima ex-ante su testo vuoto")
    out["estimate_key"] = key
    out["estimate"] = est
    list_total = round(float(est.get("list_price_eur", 0.0) or 0.0), 2)
    payment = rec.get("payment") or {}
    if isinstance(payment, dict) and (payment.get("token") or payment.get("total_eur")):
        print(f"[recover] {job_id}: voce premium pagata "
              f"({float(payment.get('total_eur') or 0):.2f}EUR), listino ricalcolato "
              f"{list_total:.2f}EUR su {total_chars:,} caratteri", flush=True)
        return out
    _fq_key = (rec.get("free_quota_key") or "").strip() or job_id
    dec = _premium_quota_decision((rec.get("client_id") or "").strip(),
                                  voice, list_total, _fq_key,
                                  book_chars=_free_quota_book_chars(info, all_chs),
                                  language=lang)
    _free_quota_log(job_id, dec)
    if not dec["is_free"]:
        raise _RecoveryRejected(
            f"voce premium SENZA pagamento: listino {list_total:.2f}EUR non coperto "
            f"dalla quota gratuita (dovuto {float(dec['due_eur']):.2f}EUR)")
    out["quota_charge"] = list_total
    out["quota_key"] = _fq_key
    return out


def _descriptor_payment(rec):
    """Pagamento del descrittore nella forma di job["payment"] (token, method,
    total_eur/llm_eur), o None. Il pagamento della sola ottimizzazione non sta
    in rec["payment"] ma nei campi payment_* (descrittori dal 12/12/2026), e
    conta solo in fase 'optimize': in fase 'generate' l'ottimizzazione e' gia'
    consegnata e un errore del TTS non la rende."""
    pay = rec.get("payment")
    if isinstance(pay, dict) and (pay.get("token") or pay.get("total_eur")):
        return pay
    if rec.get("phase") != "optimize":
        return None
    tok = (rec.get("payment_token") or "").strip()
    try:
        amt = float(rec.get("payment_amount_eur") or 0)
    except (TypeError, ValueError):
        amt = 0.0
    if tok and amt > 0:
        return {"token": tok, "method": rec.get("payment_type", ""), "llm_eur": amt}
    return None


def resumable_job_ids():
    """Job che il recovery di questo avvio rilancera' sapendo il proprio
    pagamento: chi lo rimborsa, se fallisce, e' il recovery
    (`_orphan_fallback`), non il riaccredito dei buoni all'avvio. Le
    traduzioni non ripartono mai; i descrittori senza pagamento (scritti prima
    del 12/12/2026) restano al riaccredito come prima."""
    if not env_bool("ABM_RECOVER_ENABLED", True):
        return set()
    try:
        recs = pending_jobs.orphans()
    except Exception as e:
        print(f"[recover] descrittori illeggibili, nessun job escluso dal riaccredito: {e}")
        return set()
    return {r.get("id") for r in recs
            if r.get("id") and r.get("phase") != "translate" and _descriptor_payment(r)}


def is_recovering(job_id, client_id):
    """True se il job non e' (ancora) in memoria ma ha un descrittore attivo
    di questo client: dopo un riavvio il recovery lo rilancia, anche minuti
    dopo con molti job in coda. Le pagine di avanzamento rispondono 503 e
    la SPA aspetta invece di dichiarare il job perso (12/12/2026)."""
    if not client_id:
        return False
    with _jobs_lock:
        if job_id in _jobs():
            return False
    try:
        rec = pending_jobs.active(job_id)
    except Exception as e:
        print(f"[recover] {job_id}: descrittore illeggibile: {e}")
        return False
    return bool(rec) and rec.get("phase") != "translate" and rec.get("client_id") == client_id


def interrupted_by_restart(job_id, client_id):
    """Job heartbeat di questo client che un riavvio ha fermato e il recovery
    non ha potuto riprendere (descrittore heartbeat chiuso 'failed'). Ritorna
    {"quota_restored": bool} per il 404 `job_interrupted` di
    `/api/progress`, o None: la pagina dice perche' il libro non c'e' piu'
    invece del generico «pagina scollegata»."""
    if not client_id:
        return None
    try:
        rec = pending_jobs.get(job_id)
    except Exception as e:  # noqa: BLE001
        print(f"[recover] {job_id}: descrittore illeggibile: {e}")
        return None
    if (not rec or not rec.get("heartbeat") or rec.get("state") != "failed"
            or rec.get("client_id") != client_id):
        return None
    return {"quota_restored": bool(rec.get("quota_refunded_chars"))}


def _book_shape_for_job(rec, full_info, from_abm):
    """Chiavi `book_outro.TOTAL_KEY`/`LAST_KEY`/`NAMES_KEY` del job ricostruito. Dal
    descrittore; se manca (descrittori prima del v3.239.0), dal file
    ri-parsato solo se e' quello caricato: un .abm puo' avere i soli capitoli
    scelti. Altrimenti ignote, cioe' niente frase di chiusura."""
    if book_outro.TOTAL_KEY in rec:
        total, last = rec.get(book_outro.TOTAL_KEY), rec.get(book_outro.LAST_KEY)
    elif from_abm:
        total, last = 0, None
    else:
        total, last = book_outro.book_shape({"info": full_info})
    return {book_outro.TOTAL_KEY: total, book_outro.LAST_KEY: last,
            book_outro.NAMES_KEY: rec.get(book_outro.NAMES_KEY)}


def _reenqueue_orphan(job_id, rec):
    """Ricostruisce il job dal descrittore e rilancia il thread appropriato.
    Riusa l'.abm ottimizzato se presente (salta l'LLM)."""
    # F2 — Guardia voce vuota: un descrittore non-optimize senza voce produrrebbe
    # un audiolibro completamente muto (edge-tts solleva "Invalid voice ''" su
    # ogni chunk -> fallback silenzio). Capita con descrittori 'generate'
    # mis-registrati (es. job di traduzione orfano) o snapshot salvati prima che
    # /api/generate impostasse job["voice"]. NON avviare una generazione muta:
    # tratta il job come non recuperabile (refund secondo policy + email
    # interrotto + mark failed), come per il superamento del cap tentativi.
    _voice_rec = (rec.get("voice") or "").strip()
    if rec.get("phase") != "optimize" and not _voice_rec:
        print(f"[recover] {job_id}: descrittore '{rec.get('phase')}' SENZA voce "
              f"-> skip generazione muta, fallback interrotto.")
        _orphan_fallback(job_id, rec)
        return False
    abm_path = rec.get("abm_path") or ""
    use_abm = bool(abm_path) and os.path.exists(abm_path)
    # Traduzione adottata: il libro del job e' quello tradotto, non il file
    # caricato. Se lo snapshot manca, ri-parsare l'originale farebbe leggere
    # il testo sorgente alla voce della lingua tradotta: meglio non ripartire.
    adopted_path = rec.get("adopted_abm_path") or ""
    if not use_abm and adopted_path:
        if not os.path.exists(adopted_path):
            raise FileNotFoundError(
                f"traduzione adottata mancante per {job_id}: {adopted_path!r}")
        src = adopted_path
    else:
        src = abm_path if use_abm else rec.get("input_path", "")
    if not src or not os.path.exists(src):
        raise FileNotFoundError(f"input mancante per {job_id}: {src!r}")
    info = _parse_book(src)
    # Senza lingua nei metadati (TXT, PDF) i parser non espandono le
    # abbreviazioni: si usa la lingua del job, come /api/analyze dopo il
    # rilevamento.
    if hasattr(info, "chapters") and not (getattr(info, "language", "") or "").strip():
        _job_lang = rec.get("opt_lang") or rec.get("gen_lang") or rec.get("lang") or ""
        if _job_lang:
            info.language = _job_lang
            expand_book_abbreviations(info)
    # Tutto cio' che va a run_generation passa dal gate (selezione capitoli,
    # cap, stima, quota): il ramo optimize senza .abm ha i suoi controlli in
    # run_optimization e nell'auto-generazione post-LLM.
    _gate = None
    try:
        if rec.get("phase") == "optimize" and not use_abm:
            # Niente gate completo qui, ma un modello ritirato va fermato
            # ora: l'auto-generazione post-LLM lo leggerebbe con un'altra voce.
            _recovery_reject_retired_model(rec.get("voice"))
        else:
            _gate = _recovery_generate_gate(job_id, rec, info)
    except _RecoveryRejected as e:
        if _descriptor_payment(rec):
            # Pagato ma non eseguibile alle condizioni originali: policy
            # "non recuperabile" (rimborso + email interrotto + failed).
            print(f"[recover] {job_id}: {e} -> job pagato, fallback interrotto.")
            _orphan_fallback(job_id, rec)
        else:
            _orphan_reject(job_id, rec, str(e))
        return False
    _full_info = info
    if _gate is not None:
        info = _gate["info"]
    job = {
        "status": "queued",
        "epub_path": rec.get("input_path", ""),
        "original_filename": rec.get("original_filename", ""),
        "info": info,
        "voice": rec.get("voice", ""),
        "rate": rec.get("rate", "+0%"),
        "single_file": rec.get("single_file", True),
        "output_format": rec.get("output_format", "m4b"),
        "gemini_style_instruction": rec.get("gemini_style_instruction"),
        "notify_email": rec.get("notify_email", ""),
        "notify_download_type": rec.get("notify_download_type", "audio"),
        "notify_base_url": rec.get("notify_base_url", ""),
        "notify_lang": rec.get("notify_lang", ""),
        # Ripristina la lingua di lettura: run_optimization (prompt LLM) e
        # _audit_language (accento/rate-sample Gemini) leggono opt_lang/gen_lang/
        # lang. Senza, il recovery ricadeva sul default "it" degradando prompt e
        # calibrazione per libri non italiani.
        "lang": rec.get("lang", ""),
        "opt_lang": rec.get("opt_lang", ""),
        "gen_lang": rec.get("gen_lang", ""),
        "browser_lang": rec.get("browser_lang", ""),
        "platform": rec.get("platform", ""),
        "gemini_accent": rec.get("gemini_accent"),
        # Senza questa riga un job Speechify recuperato ripartiva in tono neutro.
        "speechify_emotion": rec.get("speechify_emotion", ""),
        free_intro.SUBSCRIBER_KEY: bool(rec.get(free_intro.SUBSCRIBER_KEY)),
        # `info` qui sotto e' gia' la selezione: la frase di chiusura deve
        # sapere quanti capitoli ha il libro intero. Dal descrittore; se manca,
        # dal file ri-parsato solo se e' il caricato (un .abm puo' avere i soli
        # capitoli scelti); altrimenti 0, cioe' niente frase.
        **_book_shape_for_job(rec, _full_info, use_abm or bool(adopted_path)),
        "voxcpm_voice_pace": rec.get("voxcpm_voice_pace"),
        # Il batch gia' creato si riprende, non si ripaga; il libro ancora in
        # coda di ammissione ci torna al suo posto.
        "voxcpm_batch_id": rec.get("voxcpm_batch_id"),
        "voxcpm_batch_queued_at": rec.get("voxcpm_batch_queued_at"),
        "voxcpm_batch_created_at": rec.get("voxcpm_batch_created_at"),
        "gemini_batches": rec.get("gemini_batches"),
        # Job heartbeat parcheggiato allo spegnimento: resta senza email, la
        # pagina che si ricollega lo tiene in vita come prima del riavvio.
        "email_registered": not rec.get("heartbeat"),
        "client_id": rec.get("client_id", ""),
        # Slot imputato al client originale: il recovery NON e' soggetto al
        # tetto (ripartire e' un obbligo verso un lavoro gia' avviato, spesso
        # pagato), ma deve comunque occupare il posto giusto nel conteggio.
        "gen_owner_cid": rec.get("client_id", ""),
        "client_ip": rec.get("client_ip", ""),
        "payment": rec.get("payment"),
        # Pagamento della sola ottimizzazione: a fine run segna il job come
        # pagato e concluso, su errore o cancel lo rimborsa _refund_job_payment.
        "payment_token": rec.get("payment_token", ""),
        "payment_type": rec.get("payment_type", ""),
        "payment_email": rec.get("payment_email", ""),
        "payment_amount_eur": rec.get("payment_amount_eur", 0),
        "ai_optimized": bool(rec.get("ai_optimized")) or use_abm,
        "adopted_abm_path": adopted_path,
        "recovered": True,
        "gen_epoch": 1,
        # Parametri opt_* per il ramo optimize: run_optimization legge questi
        # (non i corrispettivi senza prefisso) per l'auto-generazione TTS dopo
        # la ri-ottimizzazione. Senza, un recovery in fase optimize si
        # fermerebbe a .abm+email invece di produrre l'audio atteso.
        "opt_voice": rec.get("voice", ""),
        "opt_rate": rec.get("rate", "+0%"),
        "opt_single_file": rec.get("single_file", True),
        "opt_output_format": rec.get("output_format", "m4b"),
        "opt_podcast_base_url": rec.get("podcast_base_url", ""),
        "opt_auto_generate": bool(rec.get("opt_auto_generate")),
        "opt_selected_chapters": rec.get("selected_chapters"),
        # Ripristina la scelta lettura parentesi: run_generation la legge da job.
        "read_round_parens": reads_round_parens(rec),
        "read_square_brackets": reads_square_brackets(rec),
        # Copie admin agganciate prima del restart: da materializzare al COMPLETE.
        "admin_copy_cids": list(rec.get("admin_copy_cids", []) or []),
    }
    if _gate and _gate.get("estimate_key"):
        # Stima ex-ante per l'audit premium: senza, il record riporta costo
        # stimato 0 e l'alert di margine attribuisce il job a "sotto soglia".
        job[_gate["estimate_key"]] = _gate["estimate"]
    if rec.get("free_tts_quota_ref"):
        # Storno su errore server (`_set_job_status`) anche dopo il riavvio:
        # la quota consumata alla partenza resta quella, non si riaddebita.
        job["_free_tts_quota_ref"] = tuple(rec["free_tts_quota_ref"])
    if rec.get("heartbeat"):
        # Il conto dell'heartbeat riparte da qui: la pagina in attesa (503
        # job_recovering) si ricollega entro pochi secondi.
        job["last_poll"] = time.time()
        job[HB_AWAIT_CLIENT] = True
    _abuse_reset_recovery_markers(job)
    with _jobs_lock:
        _jobs()[job_id] = job
    if _gate and _gate.get("quota_charge") is not None and free_quota.limit_eur() > 0:
        try:
            _fq_total = free_quota.consume(job.get("client_id", ""),
                                           _gate["quota_charge"],
                                           _gate.get("quota_key") or job_id)
            job["free_quota_key"] = _gate.get("quota_key") or job_id
            print(f"[recover] {job_id}: free quota consumed: "
                  f"+{_gate['quota_charge']:.2f}€ -> {_fq_total:.2f}€/"
                  f"{free_quota.limit_eur():.2f}€", flush=True)
        except Exception as _fq_err:
            print(f"[recover] {job_id}: free_quota consume failed (non-fatal): {_fq_err}")
    if rec.get("phase") == "optimize" and not use_abm:
        t = threading.Thread(
            target=run_optimization,
            args=(job_id, rec.get("selected_chapters")),
            daemon=True,
        )
    else:
        # Tracking nell'Activity Log: il recovery bypassa /api/generate (dove
        # l'evento GENERATE viene scritto con voice), quindi senza questo mirror
        # il job recuperato non verrebbe marcato come PREMIUM/Gemini nella UI
        # admin (gemini_started + data-gemini richiedono "GENERATE" in events).
        try:
            _log_activity(job_id, job.get("original_filename", ""), "GENERATE",
                          job.get("client_id", ""), job.get("client_ip", ""),
                          _voice_for_log(job["voice"]), job.get("browser_lang", ""),
                          epoch=job.get("gen_epoch"),
                          platform=job.get("platform", ""))
        except Exception:
            pass
        t = threading.Thread(
            target=run_generation,
            args=(job_id, info, job["voice"], job["rate"], job["single_file"]),
            kwargs={"output_format": job["output_format"],
                    "podcast_base_url": rec.get("podcast_base_url", ""),
                    "gemini_style_instruction": job["gemini_style_instruction"],
                    "speechify_emotion": job.get("speechify_emotion") or None},
            daemon=True,
        )
    t.start()
    return True


def _send_interrupted_email(rec, refund_code=None):
    """Notifica all'utente che l'elaborazione è stata interrotta e non recuperabile.
    Riusa il template di rimborso job fallito esistente."""
    if rec.get("phase") == "translate":
        _send_translate_refund_email(rec, refund_code)
        return
    email = rec.get("notify_email", "")
    if not email or not _smtp_available():
        return
    _pay = _descriptor_payment(rec) or {}
    amt = round(float(_pay.get("total_eur", 0) or 0)
                + float(_pay.get("llm_eur", 0) or 0), 2)
    title = rec.get("original_filename", "") or "Audiobook"
    try:
        email_service._send_gemini_failed_refund_email(
            email, amt, title, "interrupted_restart", voucher_code=refund_code,
            lang=_i18n.job_lang(rec),
        )
    except Exception as e:
        print(f"[{rec.get('id')}] interrupted email failed (non-fatal): {e}")


def _send_translate_refund_email(rec, refund_code):
    """Traduzione interrotta: stessa email del refund di run_translation, solo
    per il PayPal (voucher nuovo con codice); il voucher si riaccredita in
    silenzio, come nel path di errore del thread."""
    if not refund_code:
        return
    v = payment.voucher_info(refund_code) or {}
    email = v.get("email", "")
    try:
        email_service._send_voucher_email(
            refund_code, email, float(v.get("amount_eur", 0) or 0),
            rec.get("original_filename", ""), kind="translation",
            lang=_i18n.job_lang(rec))
    except Exception as e:
        print(f"[{rec.get('id')}] translate refund email failed (non-fatal): {e}")


def _orphan_job_delivered(job_id, rec):
    """True se l'activity log dimostra che questo job è stato portato a termine.
    Per la fase 'optimize' basta OPT_COMPLETE, per 'translate' TR_COMPLETE; per
    'generate' serve COMPLETE (un OPT_COMPLETE senza COMPLETE significa audio
    mai prodotto)."""
    try:
        idx = activity_log.delivered_ids()
    except Exception as e:
        print(f"[recover] {job_id}: check consegna fallito, procedo col rimborso: {e}")
        return False
    if job_id in idx["complete"]:
        return True
    if rec.get("phase") == "translate":
        return job_id in idx.get("tr_complete", ())
    return rec.get("phase") == "optimize" and job_id in idx["opt_complete"]


def _orphan_fallback(job_id, rec):
    """Dopo il cap tentativi: rimborso secondo policy + mail interrotto + mark failed.

    Se però l'activity log dice che il job era già stato consegnato, il
    descrittore è rimasto aperto per un buco di finalize (job senza
    notify_email, o SMTP fallito), non per un'elaborazione andata persa:
    niente rimborso e niente email "interrotto", si chiude e basta."""
    if _orphan_job_delivered(job_id, rec):
        print(f"[recover] {job_id}: job già consegnato (COMPLETE nell'activity log) "
              f"→ nessun rimborso, chiudo il descrittore")
        try:
            pending_jobs.finalize(job_id)
        except Exception as e:
            print(f"[recover] finalize {job_id} failed: {e}")
            try:
                pending_jobs.mark_failed(job_id)
            except Exception:
                pass
        return
    _refund_heartbeat_quota(job_id, rec)
    job_like = {"payment": _descriptor_payment(rec),
                "client_id": rec.get("client_id", ""),
                "client_ip": rec.get("client_ip", "")}
    refund_code = _refund_payment_on_orphan(job_id, job_like, "recover_failed")
    _send_interrupted_email(rec, refund_code=refund_code)
    try:
        pending_jobs.mark_failed(job_id)
    except Exception as e:
        print(f"[recover] mark_failed {job_id} failed: {e}")


def _recover_orphan_jobs():
    """Eseguito UNA volta al boot: il dict jobs è vuoto, ogni descrittore non
    finalizzato è orfano. Incrementa attempts su disco PRIMA di rilanciare,
    ma solo se il processo precedente non si e' chiuso in modo pulito: il cap
    conta i crash (OOM, kill, eccezioni fatali), non deploy e reboot."""
    try:
        clean = pending_jobs.consume_clean_shutdown()
    except Exception as e:
        print(f"[recover] stato dell'arresto precedente illeggibile: {e}")
        clean = False
    if not env_bool("ABM_RECOVER_ENABLED", True):
        return
    try:
        orphans = pending_jobs.orphans()
    except Exception as e:
        print(f"[recover] impossibile leggere pending _jobs(): {e}")
        return
    if not orphans:
        return
    max_attempts = env_int("ABM_RECOVER_MAX_ATTEMPTS", 2)
    print(f"[recover] {len(orphans)} job batch orfani da recuperare (cap={max_attempts}, "
          f"arresto precedente {'pulito: i tentativi non salgono' if clean else 'NON pulito: +1 tentativo'})")
    for rec in orphans:
        job_id = rec.get("id")
        # Idempotenza: se il job e' gia' vivo in memoria (thread in esecuzione,
        # o gia' re-enqueued da un pass precedente), NON ri-accodarlo: un
        # secondo run_generation sullo stesso job_id crea thread duplicati che
        # corrono sulla stessa entry _jobs e sugli stessi file di output.
        with _jobs_lock:
            already_live = job_id in _jobs()
        if already_live:
            print(f"[recover] {job_id}: gia' vivo in memoria — skip (no duplicato)")
            continue
        if rec.get("phase") == "translate":
            # Traduzione interrotta dal restart: non si rilancia (vedi nota su
            # generation_engine.run_translation), si chiude subito con rimborso.
            print(f"[recover] {job_id}: traduzione interrotta dal restart -> rimborso")
            _orphan_fallback(job_id, rec)
            continue
        if rec.get("heartbeat") and _orphan_job_delivered(job_id, rec):
            # Finito fra il parcheggio e la morte del processo: niente da
            # rifare, la pagina ricaricata trova il libro dove era.
            print(f"[recover] {job_id}: job heartbeat gia' consegnato -> descrittore chiuso")
            _finalize_heartbeat(job_id)
            continue
        try:
            # persiste PRIMA del run
            attempts = (pending_jobs.mark_running(job_id) if clean
                        else pending_jobs.mark_running_bump(job_id))
        except Exception as e:
            print(f"[recover] bump fallito {job_id}: {e}")
            continue
        if attempts > max_attempts:
            print(f"[recover] {job_id}: superato cap ({attempts}>{max_attempts}) → fallback")
            _orphan_fallback(job_id, rec)
            continue
        try:
            # Il log va emesso solo se il job e' stato davvero riavviato: la
            # guardia anti-audio-muto puo' dirottare su _orphan_fallback e un
            # "re-enqueued" incondizionato faceva credere in fase forense che il
            # job stesse ripartendo mentre era gia' stato rimborsato e chiuso.
            if _reenqueue_orphan(job_id, rec):
                print(f"[recover] {job_id}: re-enqueued (tentativo {attempts}"
                      f"{', heartbeat' if rec.get('heartbeat') else ''})")
                if rec.get("heartbeat"):
                    # Il job e' in memoria: il descrittore ha fatto il suo
                    # lavoro. Se al prossimo spegnimento gira ancora, viene
                    # parcheggiato di nuovo; se no, non deve ripartire.
                    _finalize_heartbeat(job_id)
        except book_guard.ServiceStopping as e:
            # Niente rimborso: il descrittore resta e riparte al prossimo avvio.
            print(f"[recover] {job_id}: {e}")
        except Exception as e:
            print(f"[recover] {job_id}: re-enqueue fallito (tentativo {attempts}): {e}")
            # Un job pagato e' escluso dal riaccredito dei buoni all'avvio
            # (resumable_job_ids): se non riparte, il rimborso tocca a noi.
            # Un job heartbeat va chiuso e la sua quota caratteri restituita.
            # Un libro che supera i limiti di lettura non ripartira' mai.
            if (_descriptor_payment(rec) or rec.get("heartbeat")
                    or isinstance(e, book_guard.BookTooHeavy)):
                _orphan_fallback(job_id, rec)
        time.sleep(2)  # throttle anti-spike se molti orfani
