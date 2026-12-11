"""Quota mensile voci STANDARD sul percorso /api/optimize + auto_generate.

Il wizard "ottimizza + genera" chiama run_generation da run_optimization,
senza passare da /api/generate: fino all'11/12/2026 quota e tetto duro di
`free_tts_quota` li' non esistevano, e l'ottimizzazione AI gratuita (sotto
ABM_LLM_FREE_THRESHOLD_EUR) bastava ad aggirarli.

Regola di prodotto:
- ottimizzazione AI GRATUITA: stesso gate di /api/generate (cap -> 402
  `free_tts_cap_reached`; oltre quota -> 402 `free_tts_quota_exhausted`
  finche' non c'e' un'email + `quota_ack`), consumo all'accettazione,
  storno se l'ottimizzazione viene annullata prima della generazione;
- ottimizzazione AI PAGATA: il job prosegue con le voci standard anche oltre
  quota e cap, e le ri-generazioni dello stesso job da /api/generate pure
  (criterio unico `generation_engine.is_premium_job`).
"""
import time

import pytest

import audiobook_app
import cleanup
import free_tts_quota as ftq
import generation_engine as ge
import payment
import pending_jobs
from epub_to_tts import BookInfo, Chapter

CID = "cid_tts_quota_optimize_test"
VOICE = "en-US-SteffanNeural"


class _SyncThread:
    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self._t, self._a, self._k = target, args, kwargs or {}

    def start(self):
        self._t(*self._a, **self._k)


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("ABM_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ABM_FREE_TTS_QUOTA_CHARS_PER_MONTH", "1000")
    monkeypatch.setenv("ABM_FREE_TTS_CAP_CHARS_PER_MONTH", "5000")
    monkeypatch.delenv("ABM_OUTPUT_REUSE", raising=False)
    monkeypatch.setattr(audiobook_app, "_llm_available", lambda: True)
    monkeypatch.setattr(audiobook_app, "_smtp_available", lambda *a, **k: True)
    monkeypatch.setattr(cleanup, "_write_email_pending_marker", lambda *a, **k: None)
    opt_calls, gen_calls, log_calls, registered = [], [], [], []
    monkeypatch.setattr(audiobook_app, "run_optimization",
                        lambda job_id, chapters: opt_calls.append(job_id))
    monkeypatch.setattr(audiobook_app, "run_generation",
                        lambda job_id, *a, **k: gen_calls.append(job_id))
    monkeypatch.setattr(audiobook_app, "_admin_notify_generation", lambda *a, **k: None)
    monkeypatch.setattr(audiobook_app.threading, "Thread", _SyncThread)
    monkeypatch.setattr(audiobook_app, "_log_activity",
                        lambda *a, **k: log_calls.append((a, k)))
    monkeypatch.setattr(pending_jobs, "register",
                        lambda job_id, phase, desc: registered.append((job_id, phase)))
    monkeypatch.setattr(payment, "_payments", {})
    monkeypatch.setattr(payment, "_vouchers", {})
    monkeypatch.setattr(payment, "_PAYMENTS_FILE", tmp_path / "_payments.json")
    monkeypatch.setattr(payment, "_VOUCHERS_FILE", tmp_path / "_vouchers.json")
    # Listino LLM come test_paid_optimize_survives_restart: 600k caratteri
    # costano 0,66 EUR (> soglia gratuita 0,50), poche centinaia ~0.
    monkeypatch.setattr(payment, "LLM_RATE_EUR_PER_MCHAR", 1.10)
    monkeypatch.setattr(payment, "LLM_MIN_COST_EUR", 1.0)
    yield {"opt": opt_calls, "gen": gen_calls, "log": log_calls}
    with audiobook_app._jobs_lock:
        for jid in [j for j in audiobook_app.jobs if j.startswith("ftqo-")]:
            audiobook_app.jobs.pop(jid, None)


@pytest.fixture
def client():
    audiobook_app.app.config["TESTING"] = True
    with audiobook_app.app.test_client() as c:
        c.set_cookie("abm_cid", CID)
        yield c


def _mk_job(job_id, n_chars, status="analyzed"):
    ch = Chapter(index=0, title="Cap0", text="A" * n_chars)
    info = BookInfo(title="T", author="A", language="en", chapters=[ch],
                    total_words=ch.word_count, total_chars=ch.char_count,
                    estimated_duration_minutes=1.0)
    with audiobook_app._jobs_lock:
        audiobook_app.jobs[job_id] = {"info": info, "status": status, "client_id": CID}
    return audiobook_app.jobs[job_id]


def _optimize(client, job_id, **extra):
    payload = {"job_id": job_id, "voice": VOICE, "rate": "+0%", "batch": False,
               "lang": "en", "auto_generate": True, "single_file": True,
               "output_format": "m4b"}
    payload.update(extra)
    return client.post("/api/optimize", json=payload)


def _paid_order(order_id, email="payer@example.com"):
    payment._payments[order_id] = {
        "order_id": order_id, "amount_eur": 9.0, "email": email,
        "captured_at": time.time(), "used": False,
    }


def _ops(log_calls):
    return [a[2] for a, _k in log_calls]


# ---------------------------------------------------------------------------
# Ottimizzazione AI gratuita: il gate si applica
# ---------------------------------------------------------------------------

def test_free_optimization_within_quota_starts_and_consumes(client, env):
    job = _mk_job("ftqo-ok", 600)
    r = _optimize(client, "ftqo-ok")
    assert r.status_code == 200, r.get_data(as_text=True)
    assert env["opt"] == ["ftqo-ok"]
    assert ftq.used_chars(CID) == 600
    # Chiave = epoch del run di auto-generate (run_optimization lo incrementa).
    assert job["_free_tts_quota_ref"] == (CID, "ftqo-ok:1", "")


def test_free_optimization_beyond_quota_returns_402_before_starting(client, env):
    ftq.consume(CID, 900, "preload")
    job = _mk_job("ftqo-block", 500)
    r = _optimize(client, "ftqo-block")
    assert r.status_code == 402, r.get_data(as_text=True)
    body = r.get_json()
    assert body["error_code"] == "free_tts_quota_exhausted"
    assert body["email_required"] is True
    assert body["quota_used_chars"] == 900 and body["quota_limit_chars"] == 1000
    assert body["chars_selected"] == 500
    assert env["opt"] == []
    assert job["status"] == "analyzed", "claim 'optimizing' rilasciato: si puo' ritentare"
    assert ftq.used_chars(CID) == 900
    assert "QUOTA_BLOCK" in _ops(env["log"])


def test_free_optimization_quota_ack_without_email_is_ignored(client, env):
    ftq.consume(CID, 900, "preload")
    _mk_job("ftqo-ack-noemail", 500)
    r = _optimize(client, "ftqo-ack-noemail", quota_ack=True)
    assert r.status_code == 402
    assert env["opt"] == []


def test_free_optimization_with_registered_email_and_ack_starts_gated(client, env):
    ftq.consume(CID, 900, "preload")
    job = _mk_job("ftqo-gate", 500)
    job["notify_email"] = "u@example.com"
    job["email_registered"] = True
    r = _optimize(client, "ftqo-gate", quota_ack=True)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert env["opt"] == ["ftqo-gate"]
    assert ftq.used_chars(CID) == 1400
    assert ftq.month_table()[CID]["gated"] == 1
    assert "QUOTA_GATE" in _ops(env["log"])


def test_free_optimization_batch_email_in_same_request_passes_gate(client, env):
    ftq.consume(CID, 900, "preload")
    _mk_job("ftqo-batch", 500)
    r = _optimize(client, "ftqo-batch", quota_ack=True, batch=True,
                  email="batch@example.com")
    assert r.status_code == 200, r.get_data(as_text=True)
    assert env["opt"] == ["ftqo-batch"]
    assert ftq.month_table()[CID]["gated"] == 1


def test_free_optimization_beyond_cap_is_refused_even_with_ack(client, env):
    ftq.consume(CID, 4800, "preload")
    job = _mk_job("ftqo-cap", 500)
    job["notify_email"] = "u@example.com"
    job["email_registered"] = True
    r = _optimize(client, "ftqo-cap", quota_ack=True)
    assert r.status_code == 402, r.get_data(as_text=True)
    body = r.get_json()
    assert body["error_code"] == "free_tts_cap_reached"
    assert body["quota_cap_chars"] == 5000
    assert env["opt"] == []
    assert job["status"] == "analyzed"
    assert ftq.used_chars(CID) == 4800
    assert "QUOTA_CAP" in _ops(env["log"])


def test_optimize_only_without_auto_generate_is_not_gated(client, env):
    ftq.consume(CID, 4800, "preload")
    _mk_job("ftqo-optonly", 500)
    r = _optimize(client, "ftqo-optonly", auto_generate=False)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert env["opt"] == ["ftqo-optonly"]
    assert ftq.used_chars(CID) == 4800, "nessuna sintesi TTS: nulla da addebitare"


# ---------------------------------------------------------------------------
# Ottimizzazione AI pagata: il job prosegue oltre quota e cap
# ---------------------------------------------------------------------------

def test_paid_optimization_proceeds_beyond_quota_and_cap(client, env):
    ftq.consume(CID, 4800, "preload")
    job = _mk_job("ftqo-paid", 600_000)
    _paid_order("ORD-FTQO-PAID")
    r = _optimize(client, "ftqo-paid", payment_token="ORD-FTQO-PAID")
    assert r.status_code == 200, r.get_data(as_text=True)
    assert env["opt"] == ["ftqo-paid"]
    assert payment._payments["ORD-FTQO-PAID"]["used"] is True
    assert ftq.used_chars(CID) == 4800, "il libro pagato non pesa sulla quota gratuita"
    assert "_free_tts_quota_ref" not in job
    assert not {"QUOTA_BLOCK", "QUOTA_CAP", "QUOTA_GATE"} & set(_ops(env["log"]))


def test_paid_optimization_without_token_still_asks_payment_not_quota(client, env):
    ftq.consume(CID, 4800, "preload")
    _mk_job("ftqo-paid-notoken", 600_000)
    r = _optimize(client, "ftqo-paid-notoken")
    assert r.status_code == 402
    assert r.get_json()["error_code"] == "payment_required"
    assert ftq.used_chars(CID) == 4800


def test_generate_after_paid_optimization_skips_quota(client, env):
    """Stesso job: ottimizzazione pagata conclusa, poi Genera (/api/generate)."""
    ftq.consume(CID, 4800, "preload")
    job = _mk_job("ftqo-regen", 600_000, status="optimized")
    job.update({"payment_token": "ORD-FTQO-REGEN", "payment_type": "paypal",
                "payment_amount_eur": 1.0, "ai_optimized": True,
                "optimized_chapters": [0]})
    r = client.post("/api/generate", json={
        "job_id": "ftqo-regen", "voice": VOICE, "rate": "+0%",
        "output_format": "mp3", "lang": "en"})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert env["gen"] == ["ftqo-regen"]
    assert ftq.used_chars(CID) == 4800


# ---------------------------------------------------------------------------
# Storno: annullamento dell'ottimizzazione prima della generazione
# ---------------------------------------------------------------------------

class _Ch:
    def __init__(self, index, text):
        self.index = index
        self.title = f"Cap {index}"
        self.text = text
        self.char_count = len(text)
        self.word_count = len(text.split())


class _Info:
    def __init__(self):
        self.title = "Libro"
        self.chapters = [_Ch(1, "Testo del capitolo uno.")]


def test_cancel_before_generation_refunds_quota(monkeypatch, tmp_path):
    monkeypatch.setenv("ABM_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ABM_FREE_TTS_QUOTA_CHARS_PER_MONTH", "1000")
    jobs = {}
    monkeypatch.setattr(ge, "_jobs", jobs)
    monkeypatch.setattr(ge, "_set_job_status", lambda j, s: j.update({"status": s}))
    monkeypatch.setattr(ge, "rehydrate_job_texts", lambda *a, **k: None)
    monkeypatch.setattr(ge, "_log_activity", lambda *a, **k: None)
    monkeypatch.setattr(ge, "_write_optimization_audit", lambda *a, **k: None)
    monkeypatch.setattr(ge, "_refund_job_payment", lambda *a, **k: None)
    monkeypatch.setattr(pending_jobs, "mark_failed", lambda jid: None)

    ftq.consume(CID, 700, "ftqo-cancel:1")
    jobs["ftqo-cancel"] = {"info": _Info(), "email_registered": True,
                           "opt_lang": "en", "opt_auto_generate": True,
                           "_free_tts_quota_ref": (CID, "ftqo-cancel:1", "")}

    def cancel(*a, **k):
        jobs["ftqo-cancel"]["opt_cancelled"] = True
        raise ge._CancelledError("Optimization cancelled")

    monkeypatch.setattr(ge, "_optimize_chapter_text", cancel)
    ge.run_optimization("ftqo-cancel")
    assert jobs["ftqo-cancel"]["status"] == "analyzed"
    assert ftq.used_chars(CID) == 0, "nessun audio prodotto: quota stornata"
    assert "_free_tts_quota_ref" not in jobs["ftqo-cancel"]


# ---------------------------------------------------------------------------
# Rimborso: un pagamento restituito non sblocca piu' il job
# ---------------------------------------------------------------------------

def _generate(client, job_id):
    return client.post("/api/generate", json={
        "job_id": job_id, "voice": VOICE, "rate": "+0%",
        "output_format": "mp3", "lang": "en"})


def test_refunded_paid_optimization_no_longer_skips_quota(client, env):
    """Pagata, annullata e rimborsata: il job torna sotto quota e cap."""
    ftq.consume(CID, 4800, "preload")
    job = _mk_job("ftqo-refunded", 600_000, status="optimized")
    job.update({"payment_token": "ORD-FTQO-REF", "payment_type": "paypal",
                "payment_amount_eur": 1.0, "refund_done": True})
    assert ge.is_premium_job(job) is False
    r = _generate(client, "ftqo-refunded")
    assert r.status_code == 402, r.get_data(as_text=True)
    assert r.get_json()["error_code"] == "free_tts_cap_reached"
    assert env["gen"] == []


def test_new_payment_after_refund_counts_again(client, env):
    """Ritentativo sullo stesso job con un nuovo pagamento: torna esente,
    e torna rimborsabile (refund_done azzerato)."""
    ftq.consume(CID, 4800, "preload")
    job = _mk_job("ftqo-repay", 600_000)
    job.update({"payment_token": "ORD-FTQO-OLD", "payment_type": "paypal",
                "payment_amount_eur": 1.0, "refund_done": True})
    _paid_order("ORD-FTQO-NEW")
    r = _optimize(client, "ftqo-repay", payment_token="ORD-FTQO-NEW")
    assert r.status_code == 200, r.get_data(as_text=True)
    assert env["opt"] == ["ftqo-repay"]
    assert "refund_done" not in job
    assert ge.is_premium_job(job) is True
    assert ftq.used_chars(CID) == 4800


def test_refund_job_payment_marks_both_pockets(monkeypatch):
    """Flusso combinato: lo stesso token sta nei campi e nel dict payment."""
    monkeypatch.setattr(payment, "has_refund_for_job", lambda *a, **k: False)
    monkeypatch.setattr(payment, "_voucher_refund", lambda *a, **k: 0.0)
    monkeypatch.setattr(ge, "_log_activity", lambda *a, **k: None)
    job = {"voice": VOICE, "payment_token": "VCH-1", "payment_type": "voucher",
           "payment_amount_eur": 2.0,
           "payment": {"token": "VCH-1", "total_eur": 1.0, "method": "voucher"}}
    assert ge.is_premium_job(job) is True
    ge._refund_job_payment("ftqo-rjp", job, "cancel")
    assert job["refund_done"] is True
    assert job["payment"]["refunded"] is True
    assert ge.is_premium_job(job) is False


def _gemini_refund_job(llm_eur):
    return {"voice": VOICE, "payment_token": "VCH-G", "payment_amount_eur": 3.0,
            "payment": {"token": "VCH-G", "total_eur": 2.0, "llm_eur": llm_eur,
                        "method": "voucher"}}


@pytest.fixture
def gemini_refund_env(monkeypatch):
    monkeypatch.setattr(payment, "has_refund_for_job", lambda *a, **k: False)
    monkeypatch.setattr(payment, "_voucher_refund", lambda *a, **k: 0.0)
    monkeypatch.setattr(payment, "email_for_token", lambda *a, **k: "")
    monkeypatch.setattr(ge, "_mark_optimization_refunded", lambda *a, **k: None)


def test_full_premium_refund_unmarks_job(gemini_refund_env):
    job = _gemini_refund_job(llm_eur=1.0)
    ge._refund_gemini_payment("ftqo-g-full", job, "error")
    assert job["payment"]["refunded"] is True and job["refund_done"] is True
    assert ge.is_premium_job(job) is False


def test_cancel_keeping_paid_ai_quota_keeps_job_paid(gemini_refund_env):
    """Cancel volontario: la quota AI resta incassata, l'ottimizzazione e'
    pagata, quindi le voci standard restano sbloccate su questo job."""
    job = _gemini_refund_job(llm_eur=1.0)
    ge._refund_gemini_payment("ftqo-g-cancel", job, "cancelled")
    assert not job["payment"].get("refunded") and not job.get("refund_done")
    assert ge.is_premium_job(job) is True


def test_refund_with_retained_amount_keeps_job_paid(gemini_refund_env):
    job = _gemini_refund_job(llm_eur=0.0)
    ge._refund_gemini_payment("ftqo-g-retained", job, "cancelled", retained_eur=0.5)
    assert not job["payment"].get("refunded")
    assert ge.is_premium_job(job) is True
