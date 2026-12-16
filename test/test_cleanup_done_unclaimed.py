"""Ramo `done` di _cleanup_loop: un libro finito, mai scaricato e senza email
non sparisce per un minuto di silenzio della pagina.

16/12/2026: a libro finito lo stream SSE si chiude e resta solo il beacon ogni
10 s, che una scheda in secondo piano rallenta a uno al minuto. Con la soglia
di 60 s il cleanup ha cancellato 9 h 45 min di audio dopo 63 s di silenzio.
"""
import time

import pytest

import audiobook_app
import cleanup
import token_store

PREFIX = "cdu-"


@pytest.fixture
def giro(monkeypatch, tmp_path, sleeps):
    """Un solo giro di _cleanup_loop: ritorna i job che ha deciso di togliere."""
    monkeypatch.setenv("ABM_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(audiobook_app, "UPLOAD_DIR", tmp_path)
    for fn in ("_cleanup_expired_shares", "_log_memory_stats", "_malloc_trim",
               "_reconcile_cold_offload", "_evict_hot_local"):
        monkeypatch.setattr(cleanup, fn, lambda *a, **k: None)
    monkeypatch.setattr(audiobook_app, "_try_send_admin_digest", lambda *a, **k: None)
    monkeypatch.setattr(token_store, "merge_tokens_from_disk", lambda *a, **k: None)
    removed = []
    monkeypatch.setattr(cleanup, "_cleanup_job",
                        lambda jid, reason="": removed.append((jid, reason)))

    def _run():
        sleeps.stop_after(2, SystemExit("un solo giro di cleanup"))
        with pytest.raises(SystemExit):
            cleanup._cleanup_loop()
        return {jid: reason for jid, reason in removed if jid.startswith(PREFIX)}

    yield _run
    with audiobook_app._jobs_lock:
        for jid in [j for j in audiobook_app.jobs if j.startswith(PREFIX)]:
            audiobook_app.jobs.pop(jid, None)


def _job(job_id, status, silent_sec, **extra):
    now = time.time()
    with audiobook_app._jobs_lock:
        audiobook_app.jobs[job_id] = {"status": status, "last_poll": now - silent_sec,
                                      "start_time": now - 3600, **extra}


def test_libro_finito_resta_con_la_scheda_in_secondo_piano(giro):
    _job("cdu-63s", "done", 63)
    _job("cdu-quasi", "done", cleanup.CLEANUP_DONE_UNCLAIMED_SEC - 30)
    removed = giro()
    assert "cdu-63s" not in removed
    assert "cdu-quasi" not in removed
    assert "cdu-63s" in audiobook_app.jobs


def test_libro_finito_abbandonato_esce_dopo_la_grazia(giro):
    _job("cdu-via", "done", cleanup.CLEANUP_DONE_UNCLAIMED_SEC + 30)
    removed = giro()
    assert removed["cdu-via"].startswith("abandoned (heartbeat lost ")


def test_restano_invariate_le_altre_soglie(giro):
    """La grazia vale solo per il libro finito e non scaricato: la generazione
    senza email cade ancora a 60 s, il libro scaricato a 5 minuti."""
    _job("cdu-gen", "generating", 63)
    _job("cdu-scaricato", "done", 10,
         downloaded_at=time.time() - cleanup.CLEANUP_GRACE_AFTER_DOWNLOAD_SEC - 30)
    removed = giro()
    assert removed["cdu-gen"].startswith("heartbeat lost during generation")
    assert removed["cdu-scaricato"].startswith("downloaded ")


def test_la_grazia_supera_il_battito_rallentato():
    """Il beacon di una scheda in secondo piano arriva circa una volta al minuto:
    la grazia deve stare ben sopra, non a ridosso come i 60 s di prima."""
    assert cleanup.CLEANUP_DONE_UNCLAIMED_SEC >= 30 * cleanup.CLEANUP_HEARTBEAT_TIMEOUT_SEC
