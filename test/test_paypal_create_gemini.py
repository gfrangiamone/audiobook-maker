"""Test per POST /api/paypal_create_order_gemini (server-side amount check)."""
import text_reflow
import pytest
from unittest.mock import patch

import audiobook_app
from epub_to_tts import BookInfo, Chapter

# NB: accesso a app/jobs/_jobs_lock via attributo a runtime, mai from-import:
# i test test_cold_*.py (alfabeticamente precedenti) fanno
# importlib.reload(audiobook_app) e test_m4b_progress.py ri-binda
# audiobook_app.jobs; un from-import a collection time resterebbe legato
# agli oggetti pre-reload -> fallimenti solo nella suite completa.


@pytest.fixture
def client():
    audiobook_app.app.config['TESTING'] = True
    with audiobook_app.app.test_client() as c:
        yield c


def _make_chapter(idx, text):
    return Chapter(index=idx, title=f"Cap{idx}", text=text)


@pytest.fixture
def jb():
    # Big enough text so the gemini estimate yields a non-trivial price.
    txt = "X" * 60000
    ch = _make_chapter(0, txt)
    info = BookInfo(
        title="T",
        author="A",
        language="it",
        chapters=[ch],
        total_words=ch.word_count,
        total_chars=ch.char_count,
        estimated_duration_minutes=1.0,
    )
    with audiobook_app._jobs_lock:
        audiobook_app.jobs["pj1"] = {"info": info, "status": "analyzed"}
    yield "pj1"
    with audiobook_app._jobs_lock:
        audiobook_app.jobs.pop("pj1", None)


def _server_total(client, job_id, voice_id, selected, ai_opt):
    est = client.post("/api/combined_estimate", json={
        "job_id": job_id,
        "voice_id": voice_id,
        "selected_chapters": selected,
        "ai_opt_enabled": ai_opt,
    }).get_json()
    return est["total_eur"]


def test_create_order_amount_mismatch_409(client, jb):
    r = client.post("/api/paypal_create_order_gemini", json={
        "job_id": "pj1",
        "voice_id": "gemini:flash31:Zephyr",
        "selected_chapters": [0],
        "ai_opt_enabled": False,
        "amount_eur": 99.99,
    })
    assert r.status_code == 409, r.get_data(as_text=True)
    body = r.get_json()
    assert "mismatch" in (body.get("error") or "").lower()
    assert body["error_code"] == "price_changed"
    assert body["server_amount_eur"] > 0


def test_create_order_job_not_found(client):
    r = client.post("/api/paypal_create_order_gemini", json={
        "job_id": "nonexistent",
        "voice_id": "gemini:flash31:Zephyr",
        "selected_chapters": [0],
        "ai_opt_enabled": False,
        "amount_eur": 1.20,
    })
    assert r.status_code == 404


def test_create_order_success(client, jb):
    amount = _server_total(client, "pj1", "gemini:flash31:Zephyr", [0], False)
    assert amount > 0
    with patch("payment._paypal_create_order") as mock:
        mock.return_value = {"id": "ORDER123", "status": "CREATED"}
        r = client.post("/api/paypal_create_order_gemini", json={
            "job_id": "pj1",
            "voice_id": "gemini:flash31:Zephyr",
            "selected_chapters": [0],
            "ai_opt_enabled": False,
            "amount_eur": amount,
        })
    assert r.status_code == 200, r.get_data(as_text=True)
    body = r.get_json()
    assert body["order_id"] == "ORDER123"
    assert body["amount"] == amount
    assert body["status"] == "CREATED"
    # Perimetro dell'acquisto registrato col create: voce + capitoli, per il
    # guard anti doppio-pagamento alla capture.
    scope = mock.call_args.kwargs["scope"]
    assert scope.startswith("gemini:flash31:Zephyr|0|")


def test_llm_rate_respects_module_constant(client, jb, monkeypatch):
    """/api/paypal_create_order_gemini must use the canonical
    LLM_RATE_EUR_PER_MCHAR module constant when computing the
    server-side amount, so production deployments can tune the rate
    via ABM_LLM_RATE_EUR_PER_MCHAR.

    Strategy: patch the constant to a known value, recompute the
    server-side amount via /api/combined_estimate (which must also
    honour the same constant), then submit that amount to
    paypal_create_order_gemini and assert it is accepted (no mismatch).
    A control test with a deliberately stale amount must 400.
    """
    import payment

    # Fonte canonica del rate LLM post-consolidamento: payment.llm_price_eur
    # (usata sia da /api/combined_estimate sia da /api/paypal_create_order_gemini).
    monkeypatch.setattr(payment, "LLM_RATE_EUR_PER_MCHAR", 5.50)

    payload_est = {
        "job_id": "pj1",
        "voice_id": "edge:it-IT-DiegoNeural",  # non-gemini => only LLM cost
        "selected_chapters": [0],
        "ai_opt_enabled": True,
    }
    est = client.post("/api/combined_estimate", json=payload_est).get_json()
    amount = est["total_eur"]
    assert amount > 0
    # Sanity: with patched rate 5.50 and 60_000 chars => 0.33 EUR.
    chars = est["llm_breakdown"]["chars"]
    assert amount == round((chars / 1_000_000.0) * 5.50, 2)

    # Submitting the matching amount must pass the server-side check.
    with patch("payment._paypal_create_order") as mock:
        mock.return_value = {"id": "ORDER_RATE", "status": "CREATED"}
        r = client.post("/api/paypal_create_order_gemini", json={
            "job_id": "pj1",
            "voice_id": "edge:it-IT-DiegoNeural",
            "selected_chapters": [0],
            "ai_opt_enabled": True,
            "amount_eur": amount,
        })
    assert r.status_code == 200, r.get_data(as_text=True)

    # Control: with the rate still patched to 5.50, sending the amount
    # that would be correct at the default 1.10 must be rejected.
    stale_amount = round((chars / 1_000_000.0) * 1.10, 2)
    assert stale_amount != amount
    r2 = client.post("/api/paypal_create_order_gemini", json={
        "job_id": "pj1",
        "voice_id": "edge:it-IT-DiegoNeural",
        "selected_chapters": [0],
        "ai_opt_enabled": True,
        "amount_eur": stale_amount,
    })
    assert r2.status_code == 409, r2.get_data(as_text=True)


def test_create_order_paypal_exception_500(client, jb):
    amount = _server_total(client, "pj1", "gemini:flash31:Zephyr", [0], False)
    with patch("payment._paypal_create_order", side_effect=RuntimeError("PayPal not configured")):
        r = client.post("/api/paypal_create_order_gemini", json={
            "job_id": "pj1",
            "voice_id": "gemini:flash31:Zephyr",
            "selected_chapters": [0],
            "ai_opt_enabled": False,
            "amount_eur": amount,
        })
    assert r.status_code == 500
    assert "paypal" in (r.get_json().get("error") or "").lower()


# ---------------------------------------------------------------------------
# Quote lock (D2): il prezzo mostrato dalla stima e' quello con cui si crea
# l'ordine, anche se il listino si muove nel frattempo (un ritocco della
# tabella car/s o della tariffa €/ora fra la stima e il click su PayPal).
# ---------------------------------------------------------------------------

def test_quote_lock_survives_rate_drift(client, jb, monkeypatch):
    quoted = _server_total(client, "pj1", "gemini:flash31:Zephyr", [0], False)
    assert quoted > 0

    # La tabella car/s dell'italiano cala fra la stima e il click su PayPal:
    # il ricalcolo vivo darebbe un importo ben diverso da quello quotato.
    monkeypatch.setenv("ABM_GEMINI_CHARS_PER_SEC_IT", "9.0")
    drifted = _server_total(client, "pj1", "gemini:flash31:Zephyr", [0], False)
    assert abs(drifted - quoted) > 0.01, "il drift simulato non ha spostato il prezzo"

    # La stima appena rifatta ha ri-quotato: il client che invia l'importo
    # originale deve comunque essere servito finche' la firma non cambia.
    # Simuliamo la sequenza reale ri-registrando la quotazione iniziale.
    with audiobook_app._jobs_lock:
        job = audiobook_app.jobs["pj1"]
    sig = audiobook_app._pricing_signature("gemini:flash31:Zephyr", [0], "+0%", "it", False,
                                         paren=text_reflow.paren_strip_flags({}))
    audiobook_app._quote_lock_store(job, sig, quoted)

    with patch("payment._paypal_create_order") as mock:
        mock.return_value = {"id": "ORDER_LOCK", "status": "CREATED"}
        r = client.post("/api/paypal_create_order_gemini", json={
            "job_id": "pj1",
            "voice_id": "gemini:flash31:Zephyr",
            "selected_chapters": [0],
            "ai_opt_enabled": False,
            "amount_eur": quoted,
        })
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["amount"] == quoted
    # L'ordine PayPal e' stato creato per l'importo quotato, non per il ricalcolo.
    assert mock.call_args.kwargs["amount_eur"] == quoted
    # Il price lock a valle eredita lo stesso importo.
    assert audiobook_app._price_lock_lookup(job, "ORDER_LOCK", sig) == quoted


def test_quote_lock_does_not_cover_other_inputs(client, jb, monkeypatch):
    """Cambiando gli input di prezzo la firma non combacia: il lock non si
    applica e l'importo vecchio viene rifiutato con 409."""
    import gemini_tts
    quoted = _server_total(client, "pj1", "gemini:flash31:Zephyr", [0], False)
    monkeypatch.setattr(gemini_tts, "get_empirical_rate", lambda *a, **k: 9.0)
    r = client.post("/api/paypal_create_order_gemini", json={
        "job_id": "pj1",
        "voice_id": "gemini:flash31:Zephyr",
        "selected_chapters": [0],
        "ai_opt_enabled": False,
        "rate": "+20%",          # input diverso da quello quotato
        "amount_eur": quoted,
    })
    assert r.status_code == 409, r.get_data(as_text=True)
    assert r.get_json()["error_code"] == "price_changed"


def test_quote_lock_expires(client, jb, monkeypatch):
    """Oltre il TTL la quotazione non e' piu' difendibile: si ricalcola."""
    import gemini_tts
    quoted = _server_total(client, "pj1", "gemini:flash31:Zephyr", [0], False)
    with audiobook_app._jobs_lock:
        job = audiobook_app.jobs["pj1"]
    sig = audiobook_app._pricing_signature("gemini:flash31:Zephyr", [0], "+0%", "it", False,
                                         paren=text_reflow.paren_strip_flags({}))
    assert audiobook_app._quote_lock_lookup(job, sig) == quoted
    job["quote_locks"][sig]["ts"] -= audiobook_app._QUOTE_LOCK_TTL_SEC + 1
    assert audiobook_app._quote_lock_lookup(job, sig) is None
