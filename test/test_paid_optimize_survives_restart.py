"""Ottimizzazione AI pagata da sola (senza quota TTS combinata), 02/12/2026.

1. Z7lJJhMSqiUbgSG1kAmYCQ: il job pagato senza email non aveva descrittore di
   recupero; needrestart ha riavviato il servizio a meta' M4B e il job e'
   sparito col pagamento consumato. Ora, come nei rami combinati, il
   pagamento aggancia il job all'email del pagatore e il descrittore c'e'.
2. TZm1uiwl-oZFsqB6wUV0Lg: il tetto di ottimizzazioni contemporanee era
   controllato solo in /api/optimize, a capture gia' fatta. Ora anche alla
   creazione dell'ordine PayPal, prima di incassare.
"""
import time
from unittest.mock import patch

import pytest

import audiobook_app
import cleanup
import payment
import pending_jobs
from epub_to_tts import BookInfo, Chapter


@pytest.fixture
def client():
    audiobook_app.app.config["TESTING"] = True
    with audiobook_app.app.test_client() as c:
        yield c


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(audiobook_app, "_llm_available", lambda: True)
    monkeypatch.setattr(audiobook_app, "run_optimization", lambda *a, **k: None)
    monkeypatch.setattr(audiobook_app, "_log_activity", lambda *a, **k: None)
    monkeypatch.setattr(cleanup, "_write_email_pending_marker", lambda *a, **k: None)
    monkeypatch.setattr(payment, "_payments", {})
    monkeypatch.setattr(payment, "_vouchers", {})
    monkeypatch.setattr(payment, "_PAYMENTS_FILE", tmp_path / "_payments.json")
    monkeypatch.setattr(payment, "_VOUCHERS_FILE", tmp_path / "_vouchers.json")
    monkeypatch.setattr(payment, "LLM_RATE_EUR_PER_MCHAR", 1.10)
    monkeypatch.setattr(payment, "LLM_FREE_THRESHOLD_EUR", 0.50)
    monkeypatch.setattr(payment, "LLM_MIN_COST_EUR", 1.0)
    registered = []
    monkeypatch.setattr(pending_jobs, "register",
                        lambda job_id, phase, desc: registered.append((job_id, phase)))
    yield registered
    with audiobook_app._jobs_lock:
        for jid in [j for j in audiobook_app.jobs if j.startswith("pors-")]:
            audiobook_app.jobs.pop(jid, None)


def _mk_job(job_id, *, client_id="cid-pors", status="analyzed", n_chars=600_000):
    ch = Chapter(index=0, title="Cap0", text="A" * n_chars)
    info = BookInfo(title="T", author="A", language="en", chapters=[ch],
                    total_words=ch.word_count, total_chars=ch.char_count,
                    estimated_duration_minutes=1.0)
    job = {"info": info, "status": status, "client_id": client_id}
    with audiobook_app._jobs_lock:
        audiobook_app.jobs[job_id] = job
    return job


def _paid(order_id, email="payer@example.com"):
    payment._payments[order_id] = {
        "order_id": order_id, "amount_eur": 9.0, "email": email,
        "captured_at": time.time(), "used": False,
    }


def _post_optimize(client, job_id, **extra):
    payload = {"job_id": job_id, "batch": False, "lang": "en",
               "auto_generate": True, "voice": "en-US-SteffanNeural",
               "rate": "+0%", "single_file": True, "output_format": "m4b"}
    payload.update(extra)
    with patch.object(audiobook_app, "_check_job_owner",
                      side_effect=lambda jid: (audiobook_app.jobs.get(jid), None, 200)):
        return client.post("/api/optimize", json=payload)


def test_ottimizzazione_pagata_si_aggancia_all_email_del_pagatore(client, env):
    job = _mk_job("pors-paid")
    _paid("ORD-PAID")
    r = _post_optimize(client, "pors-paid", payment_token="ORD-PAID")
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["email_registered"] is True
    assert job["email_registered"] is True
    assert job["notify_email"] == "payer@example.com"
    # Il descrittore di recupero c'e': un riavvio non perde piu' il job.
    assert ("pors-paid", "optimize") in env


def test_email_gia_registrata_dall_utente_resta_la_sua(client, env, monkeypatch):
    monkeypatch.setattr(audiobook_app, "_smtp_available", lambda *a, **k: True)
    job = _mk_job("pors-own")
    _paid("ORD-OWN")
    r = _post_optimize(client, "pors-own", payment_token="ORD-OWN",
                       batch=True, email="mine@example.com")
    assert r.status_code == 200, r.get_data(as_text=True)
    assert job["notify_email"] == "mine@example.com"


def _create_order(client, job_id):
    calls = []

    def _fake_order(cost, description, custom_id=None, scope=""):
        calls.append(cost)
        return {"id": "ORDER-TEST", "status": "CREATED", "purchase_units": []}

    with patch.object(audiobook_app, "_paypal_available", return_value=True), \
         patch.object(audiobook_app, "_paypal_create_order", side_effect=_fake_order), \
         patch.object(audiobook_app, "_check_job_owner",
                      side_effect=lambda jid: (audiobook_app.jobs.get(jid), None, 200)):
        r = client.post("/api/paypal_create_order", json={"job_id": job_id})
    return r, calls


def test_ordine_rifiutato_se_un_ottimizzazione_e_gia_in_corso(client, env, monkeypatch):
    monkeypatch.setattr(audiobook_app, "MAX_CONCURRENT_LLM_PER_CLIENT", 1)
    _mk_job("pors-running", status="optimizing")
    _mk_job("pors-next", n_chars=1_200_000)
    r, calls = _create_order(client, "pors-next")
    assert r.status_code == 429, r.get_data(as_text=True)
    assert r.get_json()["error_code"] == "concurrent_optimize_limit"
    assert calls == []          # nessun ordine PayPal, nessun addebito


def test_ordine_creato_se_l_altra_ottimizzazione_e_di_un_altro_client(client, env, monkeypatch):
    monkeypatch.setattr(audiobook_app, "MAX_CONCURRENT_LLM_PER_CLIENT", 1)
    _mk_job("pors-other", status="optimizing", client_id="cid-altro")
    _mk_job("pors-free", n_chars=1_200_000)
    r, calls = _create_order(client, "pors-free")
    assert r.status_code == 200, r.get_data(as_text=True)
    assert len(calls) == 1
