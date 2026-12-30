"""Quando un libro in lavorazione si considera abbandonato, e cosa succede dopo.

Incidente del 30/12/2026 (job yDzpveqO): un libro dello studio lanciato da un
telefono e' stato cancellato 85 s dopo lo spegnimento dello schermo. L'utente e'
tornato dopo cinque minuti e ha trovato 404; intanto i chunk continuavano a
essere letti, e scrivendo nella cartella sparita hanno mandato all'admin un
finto errore del motore, con esito «rimborsato» su un libro gratuito.
"""
import shutil
import time
import types

import pytest

import audiobook_app
import cleanup
import fish_emergency
import fish_tts
import generation_engine as ge
import job_liveness as jl
import recovery
from slot_gate import ArrivalLine

from test.test_cleanup_done_unclaimed import _job, giro  # noqa: F401 - fixture
from test.test_fish_queue import _wait_until, direct  # noqa: F401 - fixture

STUDIO = "fish:s3pro:it-IT/Alessia"
EDGE = "it-IT-ElsaNeural"
PAID = [{"payment_token": "PAY-1"}, {"payment_amount_eur": 2.5}, {"payment": {"token": "PAY-1"}}]


@pytest.fixture(autouse=True)
def _default_timeout(monkeypatch):
    monkeypatch.delenv("ABM_FISH_ABANDON_SEC", raising=False)


# --- la regola ---------------------------------------------------------------

@pytest.mark.parametrize("job, limit", [
    ({"voice": EDGE}, 60), ({}, 60), ({"voice": STUDIO}, 1800),
    ({"status": "optimizing", "opt_voice": STUDIO, "opt_auto_generate": True}, 1800),
    ({"status": "optimizing", "opt_voice": STUDIO}, 60),          # sola ottimizzazione
    ({"status": "optimizing", "voice": STUDIO}, 60),              # voce di un giro precedente
])
def test_limit_depends_on_the_engine_that_reads(job, limit):
    assert jl.timeout_sec(job) == limit
    now = time.time()
    assert not jl.is_abandoned({**job, "last_poll": now - limit + 5}, 0, now)
    assert jl.is_abandoned({**job, "last_poll": now - limit - 5}, 0, now)


def test_limit_is_read_at_every_call_and_never_below_the_others(monkeypatch):
    monkeypatch.setenv("ABM_FISH_ABANDON_SEC", "600")
    assert jl.timeout_sec({"voice": STUDIO}) == 600
    monkeypatch.setenv("ABM_FISH_ABANDON_SEC", "5")
    assert jl.timeout_sec({"voice": STUDIO}) == 60
    assert jl.timeout_sec({"voice": STUDIO}, base=90) == 90


@pytest.mark.parametrize("protection", PAID + [{"email_registered": True}])
def test_paid_or_emailed_book_is_never_abandoned(protection):
    assert not jl.is_abandoned({"voice": EDGE, "last_poll": 0, **protection}, 0)


@pytest.mark.parametrize("free", [{"payment_token": ""}, {"payment_amount_eur": 0},
                                  {"payment_amount_eur": "x"}, {"payment": {"token": "", "total_eur": 0}},
                                  {"payment": None}])
def test_free_book_is_not_mistaken_for_a_paid_one(free):
    assert not jl.is_paid(free) and jl.is_abandoned({"last_poll": 0, **free}, 0)


# --- pulizia -----------------------------------------------------------------

def test_cleanup_waits_half_an_hour_for_the_studio(giro):  # noqa: F811
    _job("cdu-studio", "generating", 85, voice=STUDIO)
    _job("cdu-studio-perso", "generating", 1830, voice=STUDIO)
    _job("cdu-edge", "generating", 85, voice=EDGE)
    lost = audiobook_app.jobs["cdu-studio-perso"]
    removed = giro()
    assert set(removed) == {"cdu-studio-perso", "cdu-edge"}
    # Il motore non deve prenderlo per un annullamento dell'utente.
    assert lost["cancelled"] and lost["cancel_reason"] == "heartbeat"


@pytest.mark.parametrize("paid", PAID)
def test_cleanup_never_drops_a_paid_book_in_progress(giro, paid):  # noqa: F811
    _job("cdu-gen", "generating", 7200, voice=EDGE, **paid)
    _job("cdu-opt", "optimizing", 7200, **paid)
    assert giro() == {}
    assert not audiobook_app.jobs["cdu-gen"].get("cancelled")
    assert not audiobook_app.jobs["cdu-opt"].get("opt_cancelled")


def test_paid_book_without_email_stays_as_long_as_an_emailed_one(giro, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cleanup, "_effective_retention_for_job", lambda job: 18 * 3600)
    now = time.time()
    _job("cdu-ora", "done", 20 * 3600, completed_at=now - 60, **PAID[0])
    _job("cdu-13h", "done", 20 * 3600, completed_at=now - 13 * 3600, **PAID[0])
    _job("cdu-19h", "done", 20 * 3600, completed_at=now - 19 * 3600, **PAID[0])
    _job("cdu-gratis", "done", 20 * 3600, completed_at=now - 13 * 3600)
    assert set(giro()) == {"cdu-19h", "cdu-gratis"}


# --- riavvio e pagina chiusa ---------------------------------------------------

def test_restart_keeps_a_studio_book_whose_page_is_silent():
    now = time.time()
    job = {"status": "generating", "client_id": "cid", "voice": STUDIO, "last_poll": now - 600}
    assert recovery._heartbeat_parkable(job, now)
    assert not recovery._heartbeat_parkable({**job, "voice": EDGE}, now)
    assert not recovery._heartbeat_parkable({**job, "last_poll": now - 1900}, now)


@pytest.mark.parametrize("extra, query, expected", [
    ({"payment_token": "PAY-1"}, "", "ignored_email_registered"),
    ({"payment_token": "PAY-1"}, "?force=1", "cancelling"),       # lo ha chiesto l'utente
    ({}, "", "cancelling"),
])
def test_closing_the_page_does_not_cancel_a_paid_book(monkeypatch, extra, query, expected):
    job = {"status": "generating", "voice": EDGE, **extra}
    monkeypatch.setitem(audiobook_app.jobs, "jl-close", job)
    monkeypatch.setattr(audiobook_app, "_check_job_owner", lambda jid: (job, None, None))
    r = audiobook_app.app.test_client().post("/api/cancel/jl-close" + query)
    assert r.get_json()["status"] == expected
    assert bool(job.get("cancelled")) is (expected == "cancelling")


# --- chunk di un libro annullato -------------------------------------------------

def test_a_chunk_in_line_is_not_sent_once_the_book_is_cancelled(direct, monkeypatch, tmp_path):  # noqa: F811
    """Il libro si annulla mentre il chunk aspetta il posto: arrivato il suo
    turno non deve chiamare il servizio."""
    from concurrent.futures import ThreadPoolExecutor
    import threading
    release, sent, gone = threading.Event(), [], []

    def _call(text):
        sent.append(text)
        release.wait(5)
        return b"\x00\x00" * fish_tts.SAMPLE_RATE

    direct["fn"] = _call
    waiting = []
    enter = ArrivalLine.ticket
    monkeypatch.setattr(ArrivalLine, "ticket", lambda self: (waiting.append(1), enter(self))[1])
    with ThreadPoolExecutor(3) as ex:
        busy = [ex.submit(fish_tts.synthesize, t, STUDIO, str(tmp_path / f"{t}.pcm")) for t in ("a", "b")]
        _wait_until(lambda: len(sent) == 2)
        late = ex.submit(fish_emergency.synthesize, "tardi", STUDIO, str(tmp_path / "c.pcm"),
                         cancelled=lambda: bool(gone))
        _wait_until(lambda: len(waiting) == 3)
        gone.append(1)
        release.set()
        with pytest.raises(fish_tts.FishUnavailable):
            late.result(5)
        [f.result(5) for f in busy]
    assert sorted(sent) == ["a", "b"]


def _presynth(monkeypatch, tmp_path, job, chunk, cancelled):
    monkeypatch.setattr(fish_tts, "preflight", lambda n, voice=None: None)
    monkeypatch.setattr(ge, "generate_chunk_pcm_fish", chunk)
    return ge._direct_presynth(job, "fish", [{"text": "Uno."}], tmp_path, STUDIO, emotion=None, rate="+0%",
                               check_cancelled=cancelled, start_time=0.0, job_id="J")


def test_folder_removed_under_a_chunk_is_not_an_engine_failure(monkeypatch, tmp_path):
    work, job = tmp_path / "job", {}
    work.mkdir()

    def _chunk(text, voice, path, **kw):
        job["cancelled"] = True
        shutil.rmtree(work)
        with open(path, "wb"):
            pass

    with pytest.raises(ge._JobDirGoneError):
        _presynth(monkeypatch, work, job, _chunk, lambda: bool(job.get("cancelled")))


def test_error_of_a_cancelled_book_is_a_cancellation(monkeypatch, tmp_path):
    job = {}

    def _chunk(*a, **k):
        job["cancelled"] = True                      # cartella ancora al suo posto
        raise OSError("scrittura fallita")

    with pytest.raises(ge._CancelledError):
        _presynth(monkeypatch, tmp_path, job, _chunk, lambda: bool(job.get("cancelled")))
    with pytest.raises(OSError):                      # un guasto vero resta un guasto
        _presynth(monkeypatch, tmp_path, {}, _chunk, lambda: False)


# --- esito ------------------------------------------------------------------------

def _run_with_folder_gone(monkeypatch, tmp_path, **extra):
    seen = types.SimpleNamespace(audit=[], failed=[], refunds=[], marked=[])
    monkeypatch.setattr(ge, "_upload_dir", tmp_path)
    monkeypatch.setattr(ge, "_write_premium_audit", lambda *a, **k: seen.audit.append(a[4]))
    monkeypatch.setattr(ge, "_admin_alert_gemini_failure", lambda *a, **k: seen.failed.append(k["audit_outcome"]))
    monkeypatch.setattr(ge, "_refund_gemini_payment", lambda *a, **k: seen.refunds.append(a[2]))
    monkeypatch.setattr(ge, "_notify_user_premium_job_failed", lambda *a, **k: None)
    monkeypatch.setattr(ge, "_mark_pending_failed", lambda jid, reason="": seen.marked.append(reason))
    monkeypatch.setattr(ge.free_tts_quota, "refund",
                        lambda cid, jid, email="": seen.refunds.append(("quota", cid)) or 10)
    job = {"gen_epoch": 0, "last_poll": time.time(), "voice": STUDIO, **extra}

    def _gone(*a, **k):
        job["cancelled"], job["cancel_reason"] = True, "heartbeat"
        raise ge._JobDirGoneError("via")

    monkeypatch.setattr(ge, "_direct_presynth", _gone)
    monkeypatch.setitem(audiobook_app.jobs, "jl-gone", job)
    info = types.SimpleNamespace(title="T", author="A", language="it", date=None, description=None, chapters=[
        types.SimpleNamespace(index=0, title="Uno", text="Una frase di prova per il primo capitolo.")])
    ge.run_generation("jl-gone", info, STUDIO, "+0%", True, output_format="m4b")
    return job, seen


def test_abandoned_free_book_raises_no_alarm(monkeypatch, tmp_path):
    job, seen = _run_with_folder_gone(monkeypatch, tmp_path, _free_tts_quota_ref=("cid", "J"))
    assert seen.audit == ["cancelled_free"] == seen.marked and not seen.failed
    assert job["status"] == "error" and seen.refunds == [("quota", "cid")]     # la quota torna


def test_paid_book_losing_its_folder_still_refunds_and_alerts(monkeypatch, tmp_path):
    pay = {"token": "PAY-1", "total_eur": 3.0, "method": "paypal"}
    _job_, seen = _run_with_folder_gone(monkeypatch, tmp_path, payment=pay, payment_token="PAY-1")
    assert seen.audit == ["failed_refunded"] == seen.failed and len(seen.refunds) == 1
    assert seen.refunds[0].startswith("failed")


def test_user_cancel_of_a_free_book_is_not_called_refunded(monkeypatch):
    seen = []
    monkeypatch.setattr(ge, "_write_premium_audit", lambda *a, **k: seen.append(a[4]))
    ge._cancel_refund_no_partial("J", {"cancel_reason": "user"}, STUDIO, None, "fish")
    assert seen == ["cancelled_free"]
