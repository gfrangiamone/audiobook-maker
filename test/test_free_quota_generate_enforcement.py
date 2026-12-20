"""Task 5: enforcement e consumo della quota gratuita in /api/generate.

Copre i due gate di pagamento (ramo Gemini e ramo Speechify): entrambi devono
passare da `_premium_quota_decision` (stessa funzione usata da
/api/combined_estimate e /api/paypal_create_order_gemini, Task 4), rispondere
402 con `error_code: "free_quota_exhausted"` quando la quota mensile e'
esaurita (distinto dal generico "payment_required" quando il libro supera la
soglia gratuita a prescindere dalla quota), e consumare la quota SOLO dopo il
claim atomico dello stato job — un job respinto dal limite di concorrenza non
deve bruciare quota (vedi audiobook_app.py, blocco `job.pop("_free_quota_charge")`
subito dopo `job["platform"] = _client_platform()`).
"""
import pytest

import audiobook_app
import free_quota
import gemini_tts
import payment
import routes_account
import speechify_tts
from epub_to_tts import BookInfo, Chapter

# NB: accesso a app/jobs/_jobs_lock via attributo a runtime, mai from-import
# (altri test della suite completa fanno importlib.reload(audiobook_app), che
# ri-bind gli oggetti modulo: un from-import a collection time resterebbe
# legato al dict jobs pre-reload).

CID = "cid_quota_generate_test"
GEMINI_VOICE = "gemini:flash31:Zephyr"
SPEECHIFY_VOICE = "speechify:simba-3.5:harper_32"


class _SyncThread:
    """Rende sincrono threading.Thread: senza questo run_generation girerebbe
    in un thread daemon reale non joinato, in race con le asserzioni post-request."""

    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self._t, self._a, self._k = target, args, kwargs or {}

    def start(self):
        self._t(*self._a, **self._k)


@pytest.fixture
def env(monkeypatch, tmp_path):
    """Stato isolato: quota/payment su tmp_path, TTS premium 'disponibili' senza
    rete, run_generation/_admin_notify_generation/_log_activity intercettati."""
    monkeypatch.setenv("ABM_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ABM_SPEECHIFY_API_KEY", "sk_test")
    monkeypatch.setattr(gemini_tts, "is_available", lambda: True)
    audiobook_app._invalidate_voices_cache()

    run_calls = []

    def _fake_run(job_id, info, voice, rate, single_file, **kw):
        run_calls.append((job_id, voice))

    monkeypatch.setattr(audiobook_app, "run_generation", _fake_run)
    monkeypatch.setattr(audiobook_app, "_admin_notify_generation", lambda *a, **k: None)
    monkeypatch.setattr(audiobook_app.threading, "Thread", _SyncThread)

    log_calls = []
    monkeypatch.setattr(audiobook_app, "_log_activity",
                         lambda *a, **k: log_calls.append((a, k)))

    monkeypatch.setattr(payment, "_payments", {})
    monkeypatch.setattr(payment, "_vouchers", {})
    monkeypatch.setattr(payment, "_PAYMENTS_FILE", tmp_path / "_payments.json")
    monkeypatch.setattr(payment, "_VOUCHERS_FILE", tmp_path / "_vouchers.json")
    monkeypatch.setenv("ABM_PREMIUM_MIN_COST_EUR", "0.50")

    yield {"run_calls": run_calls, "log_calls": log_calls}

    with audiobook_app._jobs_lock:
        for jid in [j for j in audiobook_app.jobs if j.startswith("fq-")]:
            audiobook_app.jobs.pop(jid, None)


@pytest.fixture
def client():
    audiobook_app.app.config["TESTING"] = True
    with audiobook_app.app.test_client() as c:
        c.set_cookie("abm_cid", CID)
        yield c


def _mk_job(job_id, n_chars, client_id=CID, language="en"):
    ch = Chapter(index=0, title="Cap0", text="A" * n_chars)
    info = BookInfo(
        title="T", author="A", language=language, chapters=[ch],
        total_words=ch.word_count, total_chars=ch.char_count,
        estimated_duration_minutes=1.0,
    )
    with audiobook_app._jobs_lock:
        audiobook_app.jobs[job_id] = {
            "info": info, "status": "analyzed", "client_id": client_id,
        }
    return audiobook_app.jobs[job_id]


def _post_generate(client, job_id, voice, output_format="mp3", **extra):
    payload = {
        "job_id": job_id, "voice": voice, "rate": "+0%",
        "output_format": output_format, "lang": "en",
    }
    payload.update(extra)
    return client.post("/api/generate", json=payload)


def _log_ops(log_calls):
    return [a[2] for a, _k in log_calls]


# ---------------------------------------------------------------------------
# Ramo Speechify
# ---------------------------------------------------------------------------

def test_speechify_quota_exhausted_returns_402_contract_and_logs(client, env, monkeypatch):
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "2.00")
    monkeypatch.setenv("ABM_SPEECHIFY_FREE_THRESHOLD_EUR", "5.00")
    job = _mk_job("fq-spx-exhausted", 5000)

    est = speechify_tts.estimate_book_cost(job["info"].chapters, language="en")
    list_price = round(est["list_price_eur"], 2)
    assert 0 < list_price < 2.00, "precondizione: listino positivo e sotto il limite quota"

    # Consuma la quota lasciando meno del necessario per questo job -> floor.
    free_quota.consume(CID, round(2.00 - list_price + 0.01, 2), "preload_spx")
    expected = free_quota.decision(CID, SPEECHIFY_VOICE, list_price)
    assert expected["quota_exhausted"] is True
    assert expected["is_free"] is False

    r = _post_generate(client, "fq-spx-exhausted", SPEECHIFY_VOICE)
    assert r.status_code == 402, r.get_data(as_text=True)
    body = r.get_json()
    assert body["error"] == "payment_required"
    assert body["error_code"] == "free_quota_exhausted"
    assert body["total_eur"] == pytest.approx(expected["due_eur"])
    assert body["threshold_eur"] == pytest.approx(5.00)
    assert body["quota_used_eur"] == pytest.approx(expected["quota_used_eur"])
    assert body["quota_limit_eur"] == pytest.approx(2.00)

    # Nessun job avviato, nessuna consumazione ulteriore (il claim atomico non
    # e' mai stato raggiunto: il gate risponde 402 prima).
    assert env["run_calls"] == []
    assert audiobook_app.jobs["fq-spx-exhausted"]["status"] == "analyzed"
    assert free_quota.used_eur(CID) == pytest.approx(expected["quota_used_eur"])

    # Activity log dedicato all'esaurimento quota.
    assert "FREE_QUOTA_EXCEEDED" in _log_ops(env["log_calls"])


def test_speechify_quota_available_starts_without_payment_and_consumes(client, env, monkeypatch):
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "2.00")
    monkeypatch.setenv("ABM_SPEECHIFY_FREE_THRESHOLD_EUR", "5.00")
    job = _mk_job("fq-spx-free", 5000)
    est = speechify_tts.estimate_book_cost(job["info"].chapters, language="en")
    list_price = round(est["list_price_eur"], 2)
    assert list_price > 0
    assert free_quota.used_eur(CID) == pytest.approx(0.0)

    r = _post_generate(client, "fq-spx-free", SPEECHIFY_VOICE)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["status"] == "started"

    # Job realmente avviato (claim riuscito, thread spawnato) e quota
    # consumata SOLO ora, per l'importo di listino.
    assert env["run_calls"] == [("fq-spx-free", SPEECHIFY_VOICE)]
    assert free_quota.used_eur(CID) == pytest.approx(list_price)
    assert "payment" not in audiobook_app.jobs["fq-spx-free"]
    assert "FREE_QUOTA_EXCEEDED" not in _log_ops(env["log_calls"])


def test_speechify_above_free_threshold_uses_generic_payment_required(client, env, monkeypatch):
    """Libro sopra soglia (indipendentemente dalla quota, ancora piena): 402
    generico, non 'free_quota_exhausted'. Il frontend (Task 7) distingue i due
    casi solo se il backend non li confonde."""
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "2.00")
    monkeypatch.setenv("ABM_SPEECHIFY_FREE_THRESHOLD_EUR", "0.10")
    monkeypatch.setenv("ABM_SIMBA35_RATE_EUR_PER_MCHAR", "40")   # 5000 car. = 0,20 € > soglia
    _mk_job("fq-spx-paid", 5000)

    r = _post_generate(client, "fq-spx-paid", SPEECHIFY_VOICE)
    assert r.status_code == 402, r.get_data(as_text=True)
    body = r.get_json()
    assert body["error_code"] == "payment_required"
    assert "FREE_QUOTA_EXCEEDED" not in _log_ops(env["log_calls"])
    assert free_quota.used_eur(CID) == pytest.approx(0.0)


def _race_claim_once(monkeypatch):
    """Simula un secondo POST che reclama il job fra il gate quota e il claim
    atomico: per una voce PREMIUM e' l'unico rifiuto rimasto in quel tratto
    (tetto per-client e tetto globale valgono solo per la corsia gratuita)."""
    real = audiobook_app._abuse_group_of
    fired = []

    def _racing(job):
        if not fired:
            fired.append(True)
            job["status"] = "generating"
        return real(job)

    monkeypatch.setattr(audiobook_app, "_abuse_group_of", _racing)


def test_speechify_quota_not_consumed_when_claim_denied(client, env, monkeypatch):
    """Un job quota-free respinto dopo il gate e prima del claim atomico non
    deve bruciare quota: il consumo e' differito al claim riuscito, non al gate.
    """
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "2.00")
    monkeypatch.setenv("ABM_SPEECHIFY_FREE_THRESHOLD_EUR", "5.00")
    _race_claim_once(monkeypatch)
    _mk_job("fq-spx-blocked", 5000)
    r = _post_generate(client, "fq-spx-blocked", SPEECHIFY_VOICE)
    assert r.status_code == 400, r.get_data(as_text=True)
    assert "already running" in r.get_json()["error"]
    assert env["run_calls"] == []
    assert free_quota.used_eur(CID) == pytest.approx(0.0)


def test_speechify_free_quota_job_counts_toward_global_cap(client, env, monkeypatch):
    """Una voce PREMIUM in quota gratuita non paga: a tetto globale raggiunto
    e' respinta come la corsia gratuita (solo chi paga passa sempre), e il
    rifiuto al claim non brucia quota."""
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "2.00")
    monkeypatch.setenv("ABM_SPEECHIFY_FREE_THRESHOLD_EUR", "5.00")
    monkeypatch.setattr(audiobook_app, "MAX_CONCURRENT_GLOBAL", 1)
    with audiobook_app._jobs_lock:
        audiobook_app.jobs["fq-spx-blocker"] = {"status": "generating", "client_id": "other"}
    _mk_job("fq-spx-busy", 5000)
    try:
        r = _post_generate(client, "fq-spx-busy", SPEECHIFY_VOICE)
        assert r.status_code == 429, r.get_data(as_text=True)
        assert r.get_json()["error_code"] == "server_busy"
        assert env["run_calls"] == []
        assert free_quota.used_eur(CID) == pytest.approx(0.0)
    finally:
        with audiobook_app._jobs_lock:
            audiobook_app.jobs.pop("fq-spx-blocker", None)


def test_speechify_stash_quota_non_sopravvive_alla_richiesta(client, env, monkeypatch):
    """C1: lo stash `_free_quota_charge` vale solo per la richiesta corrente.

    Un job quota-free respinto dopo il gate lascia(va) il residuo sul job in
    memoria: la richiesta successiva sullo stesso job_id — qui con voce
    STANDARD, che non attraversa alcun gate premium — arrivava comunque alla
    pop incondizionata e consumava quota per un job che non usa premium.
    """
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "2.00")
    monkeypatch.setenv("ABM_SPEECHIFY_FREE_THRESHOLD_EUR", "5.00")
    _race_claim_once(monkeypatch)
    _mk_job("fq-residuo", 5000)
    r = _post_generate(client, "fq-residuo", SPEECHIFY_VOICE)
    assert r.status_code == 400, r.get_data(as_text=True)
    assert free_quota.used_eur(CID) == pytest.approx(0.0)
    # La generazione concorrente e' stata annullata: il job torna disponibile.
    with audiobook_app._jobs_lock:
        audiobook_app.jobs["fq-residuo"]["status"] = "analyzed"

    # Seconda richiesta sullo stesso job con voce STANDARD: nessun gate premium,
    # quindi nessuna quota deve essere consumata. Lo stash della richiesta
    # precedente non deve poter arrivare alla pop che consuma.
    r2 = _post_generate(client, "fq-residuo", "en-US-AriaNeural")
    assert r2.status_code == 200, r2.get_data(as_text=True)
    assert env["run_calls"] == [("fq-residuo", "en-US-AriaNeural")]
    assert free_quota.used_eur(CID) == pytest.approx(0.0)
    assert "_free_quota_charge" not in audiobook_app.jobs["fq-residuo"]


def test_speechify_retry_stesso_job_resta_gratis(client, env, monkeypatch):
    """I1: `decision()` e' idempotente per job.

    Al retry della stessa generazione (btnRetryWiz, reload di pagina, app
    mobile) `used_eur` contiene gia' il contributo di quel job: senza
    idempotenza il confronto `used + list` lo conta due volte e produce un 402
    che chiede il floor per un credito gia' speso.
    """
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "2.00")
    monkeypatch.setenv("ABM_SPEECHIFY_FREE_THRESHOLD_EUR", "5.00")
    job = _mk_job("fq-retry", 5000)
    est = speechify_tts.estimate_book_cost(job["info"].chapters, language="en")
    list_price = round(est["list_price_eur"], 2)
    assert 0 < list_price < 2.00

    # Preload tale che il job entri per un soffio: dopo il primo run la quota
    # residua e' < list_price, quindi il retry cadrebbe nel ramo floor.
    preload = round(2.00 - list_price - 0.01, 2)
    assert preload > 0
    free_quota.consume(CID, preload, "preload_retry")

    r1 = _post_generate(client, "fq-retry", SPEECHIFY_VOICE)
    assert r1.status_code == 200, r1.get_data(as_text=True)
    used_after_first = free_quota.used_eur(CID)
    assert used_after_first == pytest.approx(round(preload + list_price, 2))
    assert free_quota.decision(CID, SPEECHIFY_VOICE, list_price)["quota_exhausted"] is True, (
        "precondizione: senza job_id la quota residua non basterebbe piu'"
    )

    # Retry: il job torna in uno stato rigenerabile (come dopo un errore o un
    # reload di pagina) e viene ripresentato con gli stessi parametri.
    with audiobook_app._jobs_lock:
        audiobook_app.jobs["fq-retry"]["status"] = "analyzed"
    r2 = _post_generate(client, "fq-retry", SPEECHIFY_VOICE)
    assert r2.status_code == 200, r2.get_data(as_text=True)
    # Nessun doppio addebito: consume e' idempotente per job_id.
    assert free_quota.used_eur(CID) == pytest.approx(used_after_first)
    assert "payment" not in audiobook_app.jobs["fq-retry"]


def test_speechify_client_id_source_agrees_between_estimate_and_generate(client, env, monkeypatch):
    """I2: stima e gate devono leggere lo STESSO bucket quota.

    Un job nato da una prima richiesta diretta a /api/analyze (nessun cookie
    ancora emesso dall'after_request) ha client_id="" e cadeva nel bucket
    condiviso `_anon`, presto esaurito, mentre /api/combined_estimate leggeva
    il cookie e vedeva quota piena: UI "Gratis", backend 402 (incidente
    "402 Speechify").
    """
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "2.00")
    monkeypatch.setenv("ABM_SPEECHIFY_FREE_THRESHOLD_EUR", "5.00")
    job = _mk_job("fq-anon", 5000, client_id="")
    est = speechify_tts.estimate_book_cost(job["info"].chapters, language="en")
    list_price = round(est["list_price_eur"], 2)
    assert 0 < list_price < 2.00

    # Bucket anonimo condiviso gia' esaurito da altri client senza cookie.
    free_quota.consume("", 1.99, "preload_anon")
    assert free_quota.used_eur("") == pytest.approx(1.99)

    r_est = client.post("/api/combined_estimate", json={
        "job_id": "fq-anon", "voice_id": SPEECHIFY_VOICE,
        "selected_chapters": [0], "ai_opt_enabled": False, "lang": "en",
    })
    assert r_est.status_code == 200, r_est.get_data(as_text=True)
    assert r_est.get_json()["is_free"] is True, "la stima legge il cookie: quota piena"

    # Il gate deve concordare: stesso client_id, stesso verdetto.
    r = _post_generate(client, "fq-anon", SPEECHIFY_VOICE)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert env["run_calls"] == [("fq-anon", SPEECHIFY_VOICE)]
    # Consumo sul bucket del cookie, non su quello anonimo condiviso.
    assert free_quota.used_eur(CID) == pytest.approx(list_price)
    assert free_quota.used_eur("") == pytest.approx(1.99)


def test_speechify_quota_disabled_does_not_fill_counter(client, env, monkeypatch):
    """Minor: con quota disattivata non si consuma nulla.

    Riempire il contatore in silenzio significherebbe che, alzando il limite a
    mese in corso, molti client risulterebbero gia' esauriti e verrebbero
    addebitati subito.
    """
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "0")
    monkeypatch.setenv("ABM_SPEECHIFY_FREE_THRESHOLD_EUR", "5.00")
    _mk_job("fq-spx-nocount", 5000)

    r = _post_generate(client, "fq-spx-nocount", SPEECHIFY_VOICE)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert env["run_calls"] == [("fq-spx-nocount", SPEECHIFY_VOICE)]
    assert free_quota.used_eur(CID) == pytest.approx(0.0)


def test_speechify_quota_disabled_zero_limit_no_402(client, env, monkeypatch):
    """ABM_FREE_QUOTA_EUR_PER_MONTH=0 -> feature disattivata: nessun 402 nuovo
    per un job sotto soglia (comportamento pre-esistente preservato)."""
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "0")
    monkeypatch.setenv("ABM_SPEECHIFY_FREE_THRESHOLD_EUR", "5.00")
    _mk_job("fq-spx-disabled", 5000)

    r = _post_generate(client, "fq-spx-disabled", SPEECHIFY_VOICE)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["status"] == "started"


# ---------------------------------------------------------------------------
# Ramo Gemini (parita' con il ramo Speechify sopra)
# ---------------------------------------------------------------------------

def test_gemini_quota_exhausted_returns_402_contract(client, env, monkeypatch):
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "2.00")
    monkeypatch.setenv("ABM_GEMINI_FREE_THRESHOLD_EUR", "5.00")
    job = _mk_job("fq-gem-exhausted", 5000)

    est = gemini_tts.estimate_book_cost(job["info"].chapters, GEMINI_VOICE,
                                         language="en", rate_pct="+0%")
    list_price = round(est["list_price_eur"], 2)
    assert 0 < list_price < 2.00, "precondizione: listino positivo e sotto il limite quota"

    free_quota.consume(CID, round(2.00 - list_price + 0.01, 2), "preload_gem")
    expected = free_quota.decision(CID, GEMINI_VOICE, list_price)
    assert expected["quota_exhausted"] is True

    r = _post_generate(client, "fq-gem-exhausted", GEMINI_VOICE)
    assert r.status_code == 402, r.get_data(as_text=True)
    body = r.get_json()
    assert body["error_code"] == "free_quota_exhausted"
    assert body["total_eur"] == pytest.approx(expected["due_eur"])
    assert body["quota_used_eur"] == pytest.approx(expected["quota_used_eur"])
    assert body["quota_limit_eur"] == pytest.approx(2.00)
    assert env["run_calls"] == []
    assert audiobook_app.jobs["fq-gem-exhausted"]["status"] == "analyzed"
    assert "FREE_QUOTA_EXCEEDED" in _log_ops(env["log_calls"])


def test_gemini_quota_available_starts_and_consumes(client, env, monkeypatch):
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "2.00")
    monkeypatch.setenv("ABM_GEMINI_FREE_THRESHOLD_EUR", "5.00")
    job = _mk_job("fq-gem-free", 5000)
    est = gemini_tts.estimate_book_cost(job["info"].chapters, GEMINI_VOICE,
                                         language="en", rate_pct="+0%")
    list_price = round(est["list_price_eur"], 2)
    assert list_price > 0

    r = _post_generate(client, "fq-gem-free", GEMINI_VOICE)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert env["run_calls"] == [("fq-gem-free", GEMINI_VOICE)]
    assert free_quota.used_eur(CID) == pytest.approx(list_price)
    assert "payment" not in audiobook_app.jobs["fq-gem-free"]


def test_gemini_selection_too_large_after_claim_does_not_consume_quota(client, env, monkeypatch):
    """Finestra fra il claim atomico e thread.start(): il cap safety-net
    selected_chars > max_text_chars (righe ~9190-9211) puo' scattare DOPO il
    claim (nel mondo reale: testo espanso da un'ottimizzazione LLM conclusa
    dopo la stima pre-claim a riga ~8728). Quel path rimborsa il pagamento
    (_refund_payment_on_orphan) ma NON prevede alcun rimborso quota — quindi
    la quota non deve MAI essere stata consumata per un job che non parte:
    il consumo deve restare a valle di questo cap, non a monte.

    Per riprodurre deterministicamente il "si e' allargato dopo il primo
    check" senza dipendere dalla pipeline LLM reale, si monkeypatcha
    _effective_max_text_chars con un cap che passa alla prima invocazione
    (check pre-claim, riga ~8728) e fallisce alla seconda (check post-claim,
    riga ~9190) — le uniche due chiamate attraversate da una singola request
    /api/generate per una voce Gemini."""
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "2.00")
    monkeypatch.setenv("ABM_GEMINI_FREE_THRESHOLD_EUR", "5.00")
    job = _mk_job("fq-gem-toolarge", 5000)
    est = gemini_tts.estimate_book_cost(job["info"].chapters, GEMINI_VOICE,
                                         language="en", rate_pct="+0%")
    list_price = round(est["list_price_eur"], 2)
    assert 0 < list_price < 2.00, "precondizione: sotto soglia e quota disponibile"
    assert free_quota.used_eur(CID) == pytest.approx(0.0)

    real_cap_fn = audiobook_app._effective_max_text_chars
    calls = []

    def _flaky_cap(voice, job=None):
        calls.append(1)
        # 1a chiamata (pre-claim, riga ~8728): cap ampio -> passa.
        # 2a chiamata e succ. (post-claim, riga ~9190): cap minuscolo -> 413.
        if len(calls) <= 1:
            return real_cap_fn(voice, job)
        return 100

    monkeypatch.setattr(audiobook_app, "_effective_max_text_chars", _flaky_cap)

    r = _post_generate(client, "fq-gem-toolarge", GEMINI_VOICE)
    assert r.status_code == 413, r.get_data(as_text=True)
    body = r.get_json()
    assert body["error_code"] == "selection_too_large"

    # Il job non e' mai partito: nessun thread, quota mai bruciata, e lo
    # status torna a uno stato non-generating (nessuna consumazione residua).
    assert env["run_calls"] == []
    assert free_quota.used_eur(CID) == pytest.approx(0.0)
    assert audiobook_app.jobs["fq-gem-toolarge"]["status"] != "generating"


def _mk_job_2ch(job_id, n_chars, client_id=CID, language="en"):
    chs = [Chapter(index=0, title="Cap0", text="A" * n_chars),
           Chapter(index=1, title="Cap1", text="B" * n_chars)]
    info = BookInfo(
        title="T", author="A", language=language, chapters=chs,
        total_words=sum(c.word_count for c in chs),
        total_chars=sum(c.char_count for c in chs),
        estimated_duration_minutes=1.0,
    )
    with audiobook_app._jobs_lock:
        audiobook_app.jobs[job_id] = {
            "info": info, "status": "analyzed", "client_id": client_id,
        }
    return audiobook_app.jobs[job_id]


def test_speechify_capitolo_diverso_stesso_job_consuma_di_nuovo(client, env, monkeypatch):
    """Incidente 21/09/2026 (job Zur1gsLrTEaQjtdTPa7LLg, voce VoxCPM): il
    libro intero (5,13 EUR) e' stato letto GRATIS un capitolo per volta sullo
    stesso job — 53 generazioni via reset_to_chapters + selected_chapters —
    perche' l'idempotenza I1 di decision()/consume() era per job_id nudo:
    dal secondo capitolo in poi la quota non si muoveva piu'.

    L'idempotenza deve valere per GENERAZIONE (stesso job, stessa voce, stessi
    capitoli): un capitolo diverso e' una sintesi nuova e va contata.
    """
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "2.00")
    monkeypatch.setenv("ABM_SPEECHIFY_FREE_THRESHOLD_EUR", "5.00")
    job = _mk_job_2ch("fq-chapters", 5000)
    est1 = speechify_tts.estimate_book_cost(job["info"].chapters[:1], language="en")
    list_one = round(est1["list_price_eur"], 2)
    assert 0 < list_one < 1.00

    r1 = _post_generate(client, "fq-chapters", SPEECHIFY_VOICE, selected_chapters=[0])
    assert r1.status_code == 200, r1.get_data(as_text=True)
    used_after_first = free_quota.used_eur(CID)
    assert used_after_first == pytest.approx(list_one)

    # Stesso job, capitolo diverso: come dopo POST /api/reset_to_chapters.
    with audiobook_app._jobs_lock:
        audiobook_app.jobs["fq-chapters"]["status"] = "analyzed"
    r2 = _post_generate(client, "fq-chapters", SPEECHIFY_VOICE, selected_chapters=[1])
    assert r2.status_code == 200, r2.get_data(as_text=True)
    assert free_quota.used_eur(CID) == pytest.approx(round(2 * list_one, 2)), (
        "il secondo capitolo e' una sintesi nuova: la quota deve salire"
    )

    # Retry della SECONDA generazione (stessi capitoli): resta idempotente.
    with audiobook_app._jobs_lock:
        audiobook_app.jobs["fq-chapters"]["status"] = "analyzed"
    r3 = _post_generate(client, "fq-chapters", SPEECHIFY_VOICE, selected_chapters=[1])
    assert r3.status_code == 200, r3.get_data(as_text=True)
    assert free_quota.used_eur(CID) == pytest.approx(round(2 * list_one, 2))


def test_speechify_voce_diversa_stesso_job_consuma_di_nuovo(client, env, monkeypatch):
    """Stessa evasione sull'asse voce: rileggere il libro intero con un'altra
    voce e' una sintesi nuova che il fornitore fattura di nuovo."""
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "2.00")
    monkeypatch.setenv("ABM_SPEECHIFY_FREE_THRESHOLD_EUR", "5.00")
    job = _mk_job("fq-voice", 5000)
    est = speechify_tts.estimate_book_cost(job["info"].chapters, language="en")
    list_price = round(est["list_price_eur"], 2)

    r1 = _post_generate(client, "fq-voice", SPEECHIFY_VOICE)
    assert r1.status_code == 200, r1.get_data(as_text=True)
    with audiobook_app._jobs_lock:
        audiobook_app.jobs["fq-voice"]["status"] = "analyzed"
    r2 = _post_generate(client, "fq-voice", "speechify:simba-3.5:hugh_32")
    assert r2.status_code == 200, r2.get_data(as_text=True)
    assert free_quota.used_eur(CID) == pytest.approx(round(2 * list_price, 2))


def test_voxcpm_libro_oltre_cap_gratuito_richiede_pagamento(client, env, monkeypatch):
    """Cap ABM_VOXCPM_FREE_MAX_CHARS (100k) sul libro INTERO: un capitolo
    piccolo di un libro grande non parte gratis con voce VoxCPM, quota o no."""
    import voxcpm_tts
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "2.00")
    monkeypatch.setenv("ABM_VOXCPM_FREE_THRESHOLD_EUR", "0.50")
    monkeypatch.setenv("ABM_VOXCPM_MIN_COST_EUR", "0.50")
    monkeypatch.setenv("ABM_VOXCPM_FREE_MAX_CHARS", "100000")
    monkeypatch.setenv("ABM_VOXCPM_RATE_EUR_PER_MCHAR", "12")
    monkeypatch.setenv("ABM_VOXCPM_ENDPOINT_ID", "ep-test")
    monkeypatch.setenv("ABM_VOXCPM_API_KEY", "k-test")
    monkeypatch.setattr(audiobook_app, "voxcpm_tts", voxcpm_tts, raising=False)
    chs = [Chapter(index=0, title="Cap0", text="A" * 5000),
           Chapter(index=1, title="Cap1", text="B" * 120000)]
    info = BookInfo(title="T", author="A", language="it", chapters=chs,
                    total_words=10, total_chars=125000, estimated_duration_minutes=1.0)
    with audiobook_app._jobs_lock:
        audiobook_app.jobs["fq-voxcap"] = {"info": info, "status": "analyzed", "client_id": CID}
    voice = "voxcpm:v2:it-IT/Stefano"
    dec = free_quota.decision(CID, voice, 0.06, "fq-voxcap", book_chars=125000)
    assert dec["free_cap_exceeded"] is True
    r = _post_generate(client, "fq-voxcap", voice, selected_chapters=[0], lang="it")
    assert r.status_code == 402, r.get_data(as_text=True)
    body = r.get_json()
    assert body["error_code"] == "payment_required"
    assert body["total_eur"] == 0.50
    assert free_quota.used_eur(CID) == 0.0


# ---------------------------------------------------------------------------
# Chiave di rete (28/10/2026): un cookie nuovo non riparte da zero sulla
# connessione di un cookie che ha gia' finito il credito.
# ---------------------------------------------------------------------------

NET_IP = "46.185.190.253"


def test_gemini_net_on_cookie_nuovo_sulla_rete_esaurita_402_network(client, env, monkeypatch):
    """Con la rete applicata la decisione legge l'IP fissato sul job
    all'analyze (non quello della richiesta, qui 127.0.0.1) e il 402 non dice
    quale chiave ha esaurito il credito."""
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "2.00")
    monkeypatch.setenv("ABM_GEMINI_FREE_THRESHOLD_EUR", "5.00")
    monkeypatch.setenv("ABM_FREE_QUOTA_NET_KEY", "on")
    job = _mk_job("fq-net-on", 5000)
    job["client_ip"] = NET_IP
    free_quota.consume(free_quota.who("cid_rotated_before", ip=NET_IP), 1.99, "preload_net")

    r = _post_generate(client, "fq-net-on", GEMINI_VOICE)
    assert r.status_code == 402, r.get_data(as_text=True)
    body = r.get_json()
    assert body["error_code"] == "free_quota_exhausted"
    assert "quota_scope" not in body
    assert body["quota_used_eur"] == pytest.approx(1.99)
    assert env["run_calls"] == []
    assert free_quota.used_eur(CID) == pytest.approx(0.0)


def test_gemini_net_observe_parte_gratis_e_registra_would_charge(client, env, monkeypatch, capsys):
    """Default `observe`: il job parte gratis come prima, la rete viene
    addebitata e il log dice che con `on` sarebbe stato a pagamento."""
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "2.00")
    monkeypatch.setenv("ABM_GEMINI_FREE_THRESHOLD_EUR", "5.00")
    monkeypatch.delenv("ABM_FREE_QUOTA_NET_KEY", raising=False)
    job = _mk_job("fq-net-observe", 5000)
    job["client_ip"] = NET_IP
    net = free_quota.who("cid_rotated_before", ip=NET_IP)
    free_quota.consume(net, 1.99, "preload_net")

    r = _post_generate(client, "fq-net-observe", GEMINI_VOICE)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert env["run_calls"] == [("fq-net-observe", GEMINI_VOICE)]
    out = capsys.readouterr().out
    assert "[fq-net-observe] free quota:" in out
    assert "would charge" in out
    list_price = free_quota.used_eur(CID)
    assert list_price > 0
    assert free_quota._LEDGER.used(net.net) == pytest.approx(1.99 + list_price)


@pytest.mark.parametrize("acct,status", [
    ({"id": 7, "email": "nuovo@example.com", "plan": "free"}, 402),
    ({"id": 8, "email": "regalo@example.com", "plan": "sub_5", "plan_until": None,
      "plan_source": "gift"}, 402),
    ({"id": 9, "email": "abbonata@example.com", "plan": "sub_10", "plan_until": None,
      "plan_source": "paid"}, 200),
])
def test_gemini_net_on_account_gratuito_non_riapre_la_rete(client, env, monkeypatch, acct, status):
    """29/10/2026: lo stesso lettore della rotazione dei cookie aveva tre
    account gratuiti su caselle diverse. Con la rete esaurita l'accesso con
    un account nuovo non riapre la gratuita'; la riapre solo un abbonamento
    pagato in vigore."""
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "2.00")
    monkeypatch.setenv("ABM_GEMINI_FREE_THRESHOLD_EUR", "5.00")
    monkeypatch.setenv("ABM_FREE_QUOTA_NET_KEY", "on")
    monkeypatch.setattr(routes_account, "_current_account", lambda: acct)
    job = _mk_job("fq-net-acct", 5000)
    job["client_ip"] = NET_IP
    free_quota.consume(free_quota.who("cid_rotated_before", ip=NET_IP), 1.99, "preload_net")

    r = _post_generate(client, "fq-net-acct", GEMINI_VOICE)
    assert r.status_code == status, r.get_data(as_text=True)
    if status == 402:
        assert r.get_json()["error_code"] == "free_quota_exhausted"
        assert env["run_calls"] == []
    else:
        assert env["run_calls"] == [("fq-net-acct", GEMINI_VOICE)]


# ---------------------------------------------------------------------------
# Quota comune dei cookie con gli stessi titoli (20/12/2026, quota_links).
# ---------------------------------------------------------------------------

TITLES = ("01.04_Le_Government_Museum.epub", "01.05_Fort_Saint_Georges.epub")


@pytest.mark.parametrize("voice,threshold", [
    (GEMINI_VOICE, "ABM_GEMINI_FREE_THRESHOLD_EUR"),
    (SPEECHIFY_VOICE, "ABM_SPEECHIFY_FREE_THRESHOLD_EUR")])
def test_cookie_nuovo_con_gli_stessi_titoli_402(client, env, monkeypatch, voice, threshold):
    """Un cookie nuovo su un'altra rete rifa' due capitoli letti da un cookie
    che ha finito la quota: il secondo non parte, e finisce nel digest."""
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "2.00")
    monkeypatch.setenv(threshold, "5.00")
    monkeypatch.setenv("ABM_FREE_QUOTA_NET_KEY", "on")
    for i, t in enumerate(TITLES):
        old = free_quota.who("cid_vpn_before", ip="149.88.26.45", title=t, voice=voice)
        free_quota.consume(old, 0.95, f"preload{i}")
    for i, t in enumerate(TITLES):
        job = _mk_job(f"fq-title-{i}", 1000)
        job.update(client_ip="173.239.217.27", original_filename=t)

    r = _post_generate(client, "fq-title-0", voice)
    assert r.status_code == 200, r.get_data(as_text=True)
    monkeypatch.setattr(free_quota, "limit_eur", lambda: 1.90)
    r = _post_generate(client, "fq-title-1", voice)
    assert r.status_code == 402, r.get_data(as_text=True)
    assert r.get_json()["error_code"] == "free_quota_exhausted"
    assert "quota_key" not in r.get_json()
    assert env["run_calls"] == [("fq-title-0", voice)]
    row = free_quota.linked_digest(86400)["rows"][0]
    assert row["cids"] == sorted([CID, "cid_vpn_before"]) and row["denied"] == 1
