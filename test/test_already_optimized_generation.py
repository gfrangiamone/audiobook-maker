"""Capitoli gia' ottimizzati che tornano al wizard con l'ottimizzazione accesa.

Ticket del 29/12/2026 (job dhQSO3TPX07qXoo6UwFGjQ): libro ottimizzato e
consegnato, ritorno ai capitoli, voce PREMIUM con l'AI ancora accesa. L'ordine
da 6,41 EUR comprendeva di nuovo l'ottimizzazione; /api/optimize rispondeva
`already_optimized` senza generare: pagamento incassato e mai usato, pagina
ferma a 0%.
"""
import json
import shutil
import subprocess
import time
from types import SimpleNamespace

import pytest

import audiobook_app
import cleanup
import payment
import pending_jobs
import voxcpm_tts
from epub_to_tts import BookInfo, Chapter
from test.spa_js import spa_js

VOICE = "voxcpm:v2:it-IT/Stefano"
STANDARD = "it-IT-IsabellaNeural"
JID = "aopt-job"


# ── payment.chapters_to_optimize ──

def test_chapters_to_optimize():
    chs = [SimpleNamespace(index=i) for i in (0, 1, 2)]
    f = payment.chapters_to_optimize
    assert f(chs, None) == chs
    assert f(chs, []) == chs
    assert [c.index for c in f(chs, [1])] == [0, 2]
    assert f(chs, [2, 1, 0]) == []
    assert f([], [1]) == []


# ── server ──

@pytest.fixture
def client():
    audiobook_app.app.config["TESTING"] = True
    with audiobook_app.app.test_client() as c:
        yield c


@pytest.fixture
def job(monkeypatch, tmp_path):
    """Due capitoli da 100k caratteri, motore e stato di pagamento finti."""
    monkeypatch.setenv("ABM_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ABM_VOXCPM_RATE_EUR_PER_MCHAR", "14")
    monkeypatch.setenv("ABM_VOXCPM_FREE_THRESHOLD_EUR", "0.10")
    monkeypatch.setattr(voxcpm_tts, "is_available", lambda *a, **k: True)
    monkeypatch.setattr(audiobook_app, "_llm_available", lambda: True)
    monkeypatch.setattr(audiobook_app, "_log_activity", lambda *a, **k: None)
    monkeypatch.setattr(audiobook_app, "UPLOAD_DIR", tmp_path)
    # Il job pagato registra descrittore di recupero e marker email: mai fuori
    # dal test (un recovery in background lo riprenderebbe).
    monkeypatch.setattr(cleanup, "_write_email_pending_marker", lambda *a, **k: None)
    monkeypatch.setattr(pending_jobs, "register", lambda *a, **k: None)
    monkeypatch.setattr(payment, "_payments", {})
    monkeypatch.setattr(payment, "_vouchers", {})
    monkeypatch.setattr(payment, "_PAYMENTS_FILE", tmp_path / "_payments.json")
    monkeypatch.setattr(payment, "_VOUCHERS_FILE", tmp_path / "_vouchers.json")
    # Testo vario: le ripetizioni di una sola lettera non sono un libro.
    text = "Una frase qualunque del libro. " * 3300
    chs = [Chapter(index=i, title=f"Cap{i}", text=text) for i in (0, 1)]
    info = BookInfo(title="T", author="A", language="it", chapters=chs,
                    total_words=sum(c.word_count for c in chs),
                    total_chars=sum(c.char_count for c in chs),
                    estimated_duration_minutes=1.0)
    j = {"info": info, "status": "analyzed", "ai_optimized": True,
         "optimized_chapters": [0, 1]}
    monkeypatch.setitem(audiobook_app.jobs, JID, j)
    return j


@pytest.fixture
def started(monkeypatch):
    """Generazioni partite: il thread di run_generation non gira."""
    calls = []
    monkeypatch.setattr(audiobook_app, "run_generation",
                        lambda *a, **k: calls.append((a, k)))
    monkeypatch.setattr(audiobook_app, "run_optimization",
                        lambda *a, **k: pytest.fail("ottimizzazione rifatta"))
    return calls


def _estimate(client, ai_opt, voice=VOICE):
    r = client.post("/api/combined_estimate", json={
        "job_id": JID, "voice_id": voice, "selected_chapters": [0, 1],
        "ai_opt_enabled": ai_opt, "lang": "it"})
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()


def _optimize(client, voice=VOICE, **extra):
    return client.post("/api/optimize", json={
        "job_id": JID, "batch": False, "lang": "it", "auto_generate": True,
        "voice": voice, "rate": "-10%", "single_file": True, "output_format": "m4b",
        "selected_chapters": [0, 1], **extra})


def _paid_order(amount, order_id="7CB05969FK408892A"):
    payment._payments[order_id] = {
        "order_id": order_id, "amount_eur": amount, "amount_requested_eur": amount,
        "email": "u@example.com", "job_id": JID, "captured_at": time.time(), "used": False}
    return order_id


def test_estimate_does_not_charge_optimized_chapters(client, job):
    on, off = _estimate(client, True), _estimate(client, False)
    assert on["llm_eur"] == 0
    assert on["total_eur"] == off["total_eur"] > 0
    # Nulla da ottimizzare: la UI non deve preselezionare l'AI.
    assert on["ai_opt_no_extra_cost"] is False
    assert off["ai_opt_no_extra_cost"] is False


def test_estimate_charges_only_the_missing_chapters(client, job):
    job["optimized_chapters"] = []
    full = _estimate(client, True)
    job["optimized_chapters"] = [0]
    half = _estimate(client, True)
    assert full["llm_eur"] > 0
    assert half["llm_breakdown"]["chars"] * 2 == full["llm_breakdown"]["chars"]
    assert half["llm_eur"] == pytest.approx(full["llm_eur"] / 2, abs=0.01)
    assert half["voxcpm_eur"] == full["voxcpm_eur"]


def test_order_matches_the_estimate(client, job, monkeypatch):
    created = []
    monkeypatch.setattr(payment, "_paypal_create_order",
                        lambda **k: created.append(k["amount_eur"])
                        or {"id": "ORD1", "status": "CREATED"})
    due = _estimate(client, True)["total_eur"]
    r = client.post("/api/paypal_create_order_gemini", json={
        "job_id": JID, "voice_id": VOICE, "selected_chapters": [0, 1],
        "ai_opt_enabled": True, "lang": "it", "amount_eur": due})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert created == [due]
    # La ricevuta non deve parlare di ottimizzazione.
    assert job["pay_receipt_kind"] == "premium"


@pytest.mark.parametrize("extra_paid", [0.0, 0.80])
def test_paid_premium_voice_starts_and_consumes_the_order(client, job, started, extra_paid):
    """Il caso del ticket: ordine incassato, anche con la quota AI di troppo
    delle pagine aperte prima della correzione."""
    due = _estimate(client, False)["total_eur"]
    token = _paid_order(round(due + extra_paid, 2))
    r = _optimize(client, payment_token=token)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["status"] == "started"
    assert job["status"] == "generating"
    assert job["voice"] == VOICE and job["rate"] == "-10%"
    assert payment._payments[token]["used"] is True
    for _ in range(100):
        if started:
            break
        time.sleep(0.02)
    assert len(started) == 1


def test_premium_voice_without_payment_is_still_refused(client, job, started):
    r = _optimize(client)
    assert r.status_code == 402, r.get_data(as_text=True)
    assert r.get_json()["error_code"] in ("payment_required", "free_quota_exhausted")
    assert job["status"] == "analyzed"
    assert started == []


def test_standard_voice_starts(client, job, started):
    r = _optimize(client, voice=STANDARD)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert job["status"] == "generating"


def test_without_auto_generate_nothing_starts(client, job, started):
    r = _optimize(client, auto_generate=False)
    assert r.get_json()["status"] == "already_optimized"
    assert job["status"] == "analyzed"
    assert started == []


# ── pagina ──

def _extract_fn(name):
    app = spa_js()
    start = app.index("function %s(" % name)
    if app[start - 6:start] == "async ":
        start -= 6
    depth = 0
    for j in range(app.index("{", start), len(app)):
        depth += {"{": 1, "}": -1}.get(app[j], 0)
        if depth == 0:
            return app[start:j + 1]
    raise AssertionError("parentesi non bilanciate in %s" % name)


def test_page_rereads_optimized_chapters_before_choosing_the_path():
    fn = _extract_fn("startCombinedGeneration")
    assert fn.index("await _syncOptimizedChapters()") < fn.index("AI optimization flow")
    assert "_syncOptimizedChapters()" in _extract_fn("goBackToChapters")
    assert "_syncOptimizedChapters()" in _extract_fn("_listenOptProgressWiz")


@pytest.mark.skipif(shutil.which("node") is None, reason="node non disponibile")
def test_sync_optimized_chapters_in_node():
    script = """
let jobId='a',optimizedChapters=[],risposta={optimized_chapters:[0,1]},durante=()=>{};
const _estimateCache={key:'vecchia',value:{}};
console.warn=()=>{};
const fetch=async()=>{durante();if(risposta instanceof Error)throw risposta;return {json:async()=>risposta}};
%s
(async()=>{
  const out=[];
  const giro=async()=>{optimizedChapters=[];_estimateCache.key='vecchia';jobId='a';
    await _syncOptimizedChapters();out.push([optimizedChapters,_estimateCache.key])};
  await giro();
  risposta={error:'x'};await giro();
  risposta=new Error('rete');await giro();
  risposta={optimized_chapters:[0,1]};durante=()=>{jobId='b'};await giro();
  console.log(JSON.stringify(out));
})();
""" % _extract_fn("_syncOptimizedChapters")
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True,
                         encoding="utf-8", timeout=30)
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == [[[0, 1], None], [[], "vecchia"],
                                      [[], "vecchia"], [[], "vecchia"]]
