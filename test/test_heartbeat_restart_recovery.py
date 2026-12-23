"""Job gratuiti in modalita' heartbeat e riavvio del servizio.

Incidente del 21/12/2026 09:42: il deploy 5547a4a ha ripreso gli 11 job con
descrittore in `pending_jobs` (email, batch, account) e perso 6 job anonimi
seguiti dalla pagina via SSE, uno al 66%; la quota caratteri consumata
(`_free_tts_quota.json`, 363.997 caratteri per uno di loro) non e' mai
tornata e le cartelle sono rimaste orfane per due ore.

Invarianti difese qui:
- su SIGTERM un job heartbeat in generazione con la pagina collegata viene
  parcheggiato in `pending_jobs` (`heartbeat: True`), uno gia' abbandonato no;
- al boot il recovery lo rilancia SENZA email (heartbeat attivo), col
  riferimento di quota, e chiude subito il descrittore;
- prima che il recovery lo rilanci, la pagina riceve 503 `job_recovering`
  e aspetta; dopo, il proprietario lo ritrova;
- se il job non riparte, o muore per heartbeat prima che la pagina torni,
  la quota caratteri viene restituita.
"""
import signal
import time

import pytest

import audiobook_app
import community_store
import free_tts_quota
import generation_engine
import pending_jobs
import recovery
from epub_to_tts import BookInfo, Chapter

from test.spa_js import spa_js

CID = "hb-restart-cid-0001"
HDR = {"X-ABM-Cid": CID}
VOICE = "es-ES-ElviraNeural"


@pytest.fixture
def env(tmp_path, monkeypatch):
    community_store.init(str(tmp_path))
    pending_jobs._store = None
    pending_jobs.init()
    monkeypatch.setenv("ABM_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(audiobook_app, "_log_activity", lambda *a, **k: None)
    monkeypatch.setattr(recovery.time, "sleep", lambda *_: None)
    saved = dict(audiobook_app.jobs)
    with audiobook_app._jobs_lock:
        audiobook_app.jobs.clear()
    yield tmp_path
    with audiobook_app._jobs_lock:
        audiobook_app.jobs.clear()
        audiobook_app.jobs.update(saved)


@pytest.fixture
def started(monkeypatch):
    """Cattura i thread avviati dal recovery invece di eseguirli."""
    calls = []

    class _T:
        def __init__(self, *a, **k):
            self.k = k

        def start(self):
            calls.append(self.k)

    monkeypatch.setattr(recovery.threading, "Thread", _T)
    return calls


@pytest.fixture
def client():
    audiobook_app.app.config["TESTING"] = True
    return audiobook_app.app.test_client()


def _info():
    chs = [Chapter(index=i, title=f"C{i}", text="hola " * 200) for i in range(3)]
    return BookInfo(title="Llibre", author="A", language="ca", chapters=chs,
                    total_words=600, total_chars=3000, estimated_duration_minutes=1.0)


def _hb_job(tmp_path, jid="Jhb", **extra):
    """Job gratuito in generazione, pagina collegata, quota caratteri consumata
    come fa /api/generate."""
    src = tmp_path / f"{jid}.epub"
    src.write_bytes(b"fake")
    key = f"{jid}:1"
    free_tts_quota.consume(CID, 363_997, key)
    job = {"status": "generating", "client_id": CID, "client_ip": "1.2.3.4",
           "voice": VOICE, "rate": "+0%", "single_file": True, "output_format": "m4b",
           "epub_path": str(src), "original_filename": "llibre.epub",
           "info": _info(), "gen_epoch": 1, "last_poll": time.time(),
           "lang": "ca", "gen_lang": "ca", "browser_lang": "es",
           "_free_tts_quota_ref": (CID, key, "")}
    job.update(extra)
    with audiobook_app._jobs_lock:
        audiobook_app.jobs[jid] = job
    return job


def _sigterm(monkeypatch):
    """Il gestore di SIGTERM installato come in produzione, eseguito senza
    uccidere il processo dei test."""
    orig = signal.getsignal(signal.SIGTERM)
    monkeypatch.setattr(pending_jobs.os, "kill", lambda pid, sig: None)
    try:
        pending_jobs.install_clean_shutdown_hook(
            before=lambda: recovery.park_heartbeat_jobs(audiobook_app._build_job_descriptor))
        signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
    finally:
        signal.signal(signal.SIGTERM, orig)


def _restart():
    """Il processo nuovo parte con `jobs{}` vuoto."""
    with audiobook_app._jobs_lock:
        audiobook_app.jobs.clear()


def test_restart_resumes_heartbeat_job_in_heartbeat_mode(env, monkeypatch, started, client):
    _hb_job(env)
    monkeypatch.setattr(audiobook_app, "_parse_book", lambda src: _info())

    _sigterm(monkeypatch)
    rec = pending_jobs.active("Jhb")
    assert rec and rec["heartbeat"] is True and rec["phase"] == "generate"
    assert rec["voice"] == VOICE and rec["client_id"] == CID
    assert rec["free_tts_quota_ref"][1] == "Jhb:1"

    _restart()
    # Fra la ripartenza del processo e il rilancio la pagina aspetta.
    r = client.get("/api/progress/Jhb", headers=HDR)
    assert r.status_code == 503 and r.get_json()["error_code"] == "job_recovering"

    recovery._recover_orphan_jobs()

    assert len(started) == 1 and started[0]["args"][0] == "Jhb"
    job = audiobook_app.jobs["Jhb"]
    assert job["email_registered"] is False          # heartbeat, nessuna email
    assert job["notify_email"] == ""
    assert job[pending_jobs.HB_AWAIT_CLIENT] is True
    assert job["_free_tts_quota_ref"] == (CID, "Jhb:1", "")
    assert time.time() - job["last_poll"] < 5
    # Il descrittore vale solo per il riavvio che lo ha scritto.
    assert pending_jobs._store.get("Jhb") is None
    # Arresto pulito: il segnale e' stato consumato dal boot.
    assert pending_jobs.consume_clean_shutdown() is False
    # La quota resta addebitata una volta sola: il job sta ripartendo.
    assert free_tts_quota.used_chars(CID) == 363_997

    # La pagina si ricollega: il proprietario lo ritrova e toglie il marker.
    r = client.get("/api/job_status/Jhb", headers=HDR)
    assert r.status_code == 200
    assert pending_jobs.HB_AWAIT_CLIENT not in job


def test_only_live_heartbeat_jobs_are_parked(env, monkeypatch):
    now = time.time()
    _hb_job(env, "Jlive")
    _hb_job(env, "Jgone", last_poll=now - 300)          # pagina gia' chiusa
    _hb_job(env, "Jmail", email_registered=True)         # ha gia' il suo descrittore
    _hb_job(env, "Jcanc", cancelled=True)
    _hb_job(env, "Jdone", status="done")
    _hb_job(env, "Jnocid", client_id="")
    pending_jobs.register("Jkeep", "generate", {"notify_email": "a@x.it", "voice": "v"})
    _hb_job(env, "Jkeep")

    parked = recovery.park_heartbeat_jobs(audiobook_app._build_job_descriptor)

    assert parked == ["Jlive"]
    # Un descrittore vero non viene sovrascritto da quello heartbeat.
    assert pending_jobs.active("Jkeep").get("heartbeat") is None


def test_park_never_blocks_shutdown(env, monkeypatch):
    _hb_job(env)

    def _boom(job, phase):
        raise RuntimeError("descrittore rotto")

    assert recovery.park_heartbeat_jobs(_boom) == []
    orig = signal.getsignal(signal.SIGTERM)
    monkeypatch.setattr(pending_jobs.os, "kill", lambda pid, sig: None)
    try:
        pending_jobs.install_clean_shutdown_hook(
            before=lambda: (_ for _ in ()).throw(RuntimeError("hook")))
        signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
    finally:
        signal.signal(signal.SIGTERM, orig)
    assert pending_jobs.consume_clean_shutdown() is True


def test_heartbeat_job_not_resumable_gets_quota_back(env, monkeypatch, started, client):
    job = _hb_job(env)
    _sigterm(monkeypatch)
    _restart()
    # Il file caricato non c'e' piu': il job non puo' ripartire.
    (env / "Jhb.epub").unlink()
    monkeypatch.setattr(recovery, "_send_interrupted_email",
                        lambda rec, refund_code=None: None)

    recovery._recover_orphan_jobs()

    assert started == []
    assert "Jhb" not in audiobook_app.jobs
    assert free_tts_quota.used_chars(CID) == 0
    assert pending_jobs.orphans() == []                  # failed: non riprova
    assert job  # il job vecchio non viene toccato

    # La pagina in attesa riceve il motivo, non il generico «job sparito».
    r = client.get("/api/progress/Jhb", headers=HDR)
    assert r.status_code == 404
    d = r.get_json()
    assert d["error_code"] == "job_interrupted" and d["quota_restored"] is True
    # Un altro client non scopre nulla del job altrui.
    r = client.get("/api/progress/Jhb", headers={"X-ABM-Cid": "other-cid-00000001"})
    assert r.status_code == 404 and r.get_json()["error_code"] == "job_not_found"


def test_interrupted_without_quota_says_so(env):
    pending_jobs.register("Jq", "generate", {"heartbeat": True, "client_id": CID})
    pending_jobs.mark_failed("Jq")
    assert recovery.interrupted_by_restart("Jq", CID) == {"quota_restored": False}
    # Un descrittore email fallito non e' un job heartbeat interrotto.
    pending_jobs.register("Je", "generate", {"notify_email": "a@x.it", "client_id": CID})
    pending_jobs.mark_failed("Je")
    assert recovery.interrupted_by_restart("Je", CID) is None
    # Ancora attivo (il recovery lo sta per rilanciare): non e' interrotto.
    pending_jobs.register("Ja", "generate", {"heartbeat": True, "client_id": CID})
    assert recovery.interrupted_by_restart("Ja", CID) is None


def _js(rel):
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, *rel.split("/")), encoding="utf-8") as f:
        return f.read()


def test_spa_shows_restart_message():
    js = spa_js()
    state = js[js.index("async function _sseJobState(url)"):]
    state = state[:state.index("\n}")]
    # Il corpo del 404 si legge PRIMA dell'abort della fetch.
    assert state.index("error_code==='job_interrupted'") < state.index("ctl.abort()")
    assert "'restart_quota':'restart'" in state
    listen = js[js.index("function listenProgress(){"):]
    listen = listen[:listen.index("\nfunction ", 10)]
    assert "_stopProgressJobGone(myJobId,state)" in listen
    stop = js[js.index("function _stopProgressJobGone(id,why){"):]
    stop = stop[:stop.index("\n}")]
    assert "t('gen_job_restart')" in stop and "t('gen_job_restart_quota')" in stop
    i18n = _js("templates/_fragments/i18n_data.js")
    for lang in ("it", "en", "fr", "es", "de", "zh", "hi"):
        assert f"Object.assign(L.{lang},{{gen_job_restart:" in i18n
        line = i18n[i18n.index(f"Object.assign(L.{lang},{{gen_job_restart:"):]
        assert "gen_job_restart_quota:" in line[:line.index("\n")]


def test_heartbeat_job_already_delivered_is_not_rerun(env, monkeypatch, started):
    _hb_job(env)
    _sigterm(monkeypatch)
    _restart()
    import activity_log
    monkeypatch.setattr(activity_log, "delivered_ids",
                        lambda: {"complete": {"Jhb"}, "opt_complete": set()})

    recovery._recover_orphan_jobs()

    assert started == []
    assert pending_jobs._store.get("Jhb") is None
    assert free_tts_quota.used_chars(CID) == 363_997


def test_recovered_job_cancelled_before_page_returns_refunds_quota(env):
    job = _hb_job(env)
    job[pending_jobs.HB_AWAIT_CLIENT] = True
    assert generation_engine._refund_quota_unclaimed_recovery("Jhb", job) == 363_997
    assert free_tts_quota.used_chars(CID) == 0
    # Idempotente: il marker e il riferimento sono consumati.
    assert generation_engine._refund_quota_unclaimed_recovery("Jhb", job) == 0


def test_heartbeat_loss_after_page_returned_keeps_quota(env):
    job = _hb_job(env)          # nessun marker: la pagina si e' ricollegata
    assert generation_engine._refund_quota_unclaimed_recovery("Jhb", job) == 0
    assert free_tts_quota.used_chars(CID) == 363_997
    assert job["_free_tts_quota_ref"]


def test_cancel_branch_of_run_generation_calls_the_refund():
    import inspect
    src = inspect.getsource(generation_engine.run_generation)
    cancel = src[src.index("except _CancelledError"):]
    cancel = cancel[:cancel.index("except BaseException")]
    assert "_refund_quota_unclaimed_recovery(job_id, job)" in cancel
