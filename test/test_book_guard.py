"""Un libro che chiede troppa memoria o troppo tempo ferma solo se stesso.

Il 02/01/2027 due PDF enormi hanno esaurito la RAM del server. Ora ogni libro si
legge in un processo a parte: se sfora viene respinto, messo da parte con la sua
scheda e segnalato all'admin. Libri sintetici, niente file cliente.
"""
import io
import json
import os
import shutil
import sys
import time
import zipfile

import pytest

import audiobook_app
import book_guard as G
import book_parse_worker as W
import community_store
import email_service
import fileio
import pending_jobs
import recovery

TEXT = "Il fiume passava sotto il ponte e nessuno ne parlava. \U0001f600 «Così» disse.\n\n" * 40

WORDS = ("river bridge meadow letter window garden winter harvest village choir tower forest "
         "market harbor lantern mirror saddle").split()


@pytest.fixture
def guard(tmp_path, monkeypatch):
    monkeypatch.setenv("ABM_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ABM_BOOK_ISOLATION", "1")
    monkeypatch.setattr(G, "_emails", {})
    monkeypatch.setattr(G, "_available_mb", lambda: 8000)
    told = []
    monkeypatch.setattr(G, "_notify", told.append)
    return told


@pytest.fixture
def book(tmp_path):
    path = tmp_path / "libro.txt"
    path.write_text(TEXT, encoding="utf-8")
    return path


def _worker(monkeypatch, tmp_path, body):
    """Al posto del lettore, uno script che si comporta male."""
    script = tmp_path / "worker.py"
    script.write_text(f"import os, sys, time\nout = sys.argv[3]\n{body}\n", encoding="utf-8")
    monkeypatch.setattr(G, "_WORKER", script)


def _wait(told, n=1):
    end = time.time() + 5
    while len(told) < n and time.time() < end:
        time.sleep(0.01)
    return told


def _abm(path):
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("manifest.json", json.dumps({
            "format": "audiobook-maker-project", "title": "T", "author": "A", "language": "it",
            "has_cover": True, "cover_file": "cover.jpg",
            "chapters": [{"index": 3, "title": "Uno", "filename": "1.txt"}]}))
        zf.writestr("chapters/1.txt", TEXT)
        zf.writestr("cover.jpg", bytes(range(256)) * 2)
    return path


def _pdf(path, text=True):
    fitz = pytest.importorskip("fitz")
    doc = fitz.open()
    for p in range(3):
        page = doc.new_page()
        for k in range(12 if text else 0):
            words = " ".join(WORDS[(p * 7 + k * 5 + i * 3) % len(WORDS)] for i in range(9))
            page.insert_text((72, 120 + 18 * k), f"The {words} that morning.")
        page.draw_rect(fitz.Rect(50, 700, 300, 750))
    doc.save(str(path))
    doc.close()
    return path


@pytest.mark.parametrize("kind", ["txt", "abm", "pdf"])
def test_same_book_from_the_other_process(guard, tmp_path, book, kind):
    path = {"txt": lambda: book, "abm": lambda: _abm(tmp_path / "b.abm"),
            "pdf": lambda: _pdf(tmp_path / "b.pdf")}[kind]()
    info, cover = G.parse(kind, path)
    expected, expected_cover = W.parse(kind, str(path))
    assert info == expected and info.chapters and cover == expected_cover
    assert (cover is not None) == (kind == "abm")
    assert not guard and not (tmp_path / "data" / G.CASES_DIRNAME).exists()


def test_parser_error_keeps_its_message(guard, tmp_path):
    with pytest.raises(G.ParseError, match="pdf_no_text"):
        G.parse("pdf", _pdf(tmp_path / "scan.pdf", text=False))
    assert not guard


def test_too_much_memory_rejects_sets_aside_and_tells(guard, book, monkeypatch, tmp_path):
    _worker(monkeypatch, tmp_path, "open(out + '.meta', 'w').write('{\"pages\": 6949}'); time.sleep(60)")
    monkeypatch.setattr(G, "_rss_mb", lambda pid: 5000 if time.monotonic() - start > 1.5 else 50)
    start = time.monotonic()
    with pytest.raises(G.BookTooHeavy) as ei:
        G.parse("txt", book, name="Grande.txt", job_id="J1")
    assert time.monotonic() - start < 20            # il processo e' stato fermato, non atteso
    case = ei.value.case
    assert (case["reason"], case["peak_mb"], case["contents"]) == ("memory", 5000, {"pages": 6949})
    saved = json.loads(open(os.path.join(case["folder"], "case.json"), encoding="utf-8").read())
    assert saved["name"] == "Grande.txt" and saved["job_id"] == "J1"
    assert open(os.path.join(case["folder"], "book.txt"), "rb").read() == book.read_bytes()
    assert _wait(guard) == [case]


def test_same_file_is_refused_without_reading_it_again(guard, book, monkeypatch, tmp_path):
    _worker(monkeypatch, tmp_path, "sys.exit(W)".replace("W", str(W.EXIT_MEMORY)))
    with pytest.raises(G.BookTooHeavy) as first:
        G.parse("txt", book)
    assert first.value.case["reason"] == "memory"
    _wait(guard)
    with monkeypatch.context() as m:
        m.setattr(G, "_run_worker", lambda *a: pytest.fail("riletto"))
        with pytest.raises(G.BookTooHeavy) as again:
            G.parse("txt", book)
        assert again.value.case["refused"] == 1 and len(guard) == 1
    # Una versione nuova potrebbe averlo corretto; passato un giorno si riprova.
    monkeypatch.setattr(G, "_WORKER", W.__file__)
    with monkeypatch.context() as m:
        m.setattr(G, "__version__", "99.0.0")
        assert G.parse("txt", book)[0].chapters
    monkeypatch.setattr(G, "BLOCK_S", 0)
    assert G.parse("txt", book)[0].chapters


@pytest.mark.parametrize("body, reason", [
    ("time.sleep(60)", "time"), ("os._exit(77)", "crash"), ("pass", "result"),
    ("open(out, 'w').write('x' * 3_000_000)", "result")])
def test_other_ways_to_go_wrong(guard, book, monkeypatch, tmp_path, body, reason):
    _worker(monkeypatch, tmp_path, body)
    monkeypatch.setenv("ABM_BOOK_PARSE_TIMEOUT_SEC", "3")
    monkeypatch.setattr(G, "MAX_RESULT_MB", 2)
    with pytest.raises(G.BookTooHeavy) as ei:
        G.parse("txt", book)
    assert ei.value.case["reason"] == reason


def test_service_stopping_is_not_the_books_fault(guard, book, monkeypatch):
    class Stopped:
        pid = 1

        def wait(self, *_):
            return -15

        def poll(self):
            return -15
    monkeypatch.setattr(G.subprocess, "Popen", lambda *a, **k: Stopped())
    with pytest.raises(G.ServiceStopping):
        G.parse("txt", book)
    assert not guard


def test_low_memory_makes_uploads_wait_but_not_resumed_jobs(guard, book, monkeypatch):
    monkeypatch.setattr(G, "_available_mb", lambda: 900)
    with pytest.raises(G.GuardBusy):
        G.parse("txt", book)
    assert G.parse("txt", book, resumed=True)[0].chapters


def test_cases_expire_and_stay_under_the_cap(guard, tmp_path, monkeypatch):
    root = fileio.data_path(G.CASES_DIRNAME)
    for name, days in (("vecchio", 31), ("medio", 2), ("nuovo", 1)):
        (root / name).mkdir(parents=True)
        (root / name / "book.pdf").write_bytes(b"x" * 700_000)
        (root / name / "case.json").write_text(json.dumps({"at": time.time() - days * 86400}))
        os.utime(root / name, (time.time() - days * 86400,) * 2)
    assert G.purge() == 1 and not (root / "vecchio").exists()
    monkeypatch.setattr(G, "KEEP_MAX_MB", 1)
    assert G.purge() == 1 and [f.name for f in root.iterdir()] == ["nuovo"]


def test_emails_have_a_ceiling(guard):
    for _ in range(G.EMAILS_PER_HOUR + 3):
        G._tell_admin({})
    _wait(guard, G.EMAILS_PER_HOUR)
    time.sleep(0.05)
    assert len(guard) == G.EMAILS_PER_HOUR


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="limiti del kernel Linux")
def test_limits_really_bite_on_linux(guard, book, monkeypatch, tmp_path):
    here = os.path.dirname(os.path.abspath(W.__file__))
    grow = (f"sys.path.insert(0, {here!r})\nkeep = []\n"
            "while True:\n    keep.append(bytearray(20_000_000)); time.sleep(0.02)")
    _worker(monkeypatch, tmp_path, grow)
    monkeypatch.setenv("ABM_BOOK_PARSE_MAX_MB", "300")
    with pytest.raises(G.BookTooHeavy) as ei:
        G.parse("txt", book)
    assert ei.value.case["reason"] == "memory" and ei.value.case["peak_mb"] < 800
    leap = (f"sys.path.insert(0, {here!r})\nimport book_parse_worker as w\nw._limit_self(200)\n"
            "try:\n    bytearray(3 * 2**30)\nexcept MemoryError:\n    sys.exit(w.EXIT_MEMORY)")
    _worker(monkeypatch, tmp_path, leap)
    shutil.rmtree(fileio.data_path(G.CASES_DIRNAME))
    with pytest.raises(G.BookTooHeavy) as ei:
        G.parse("txt", book)
    assert ei.value.case["exit_code"] == W.EXIT_MEMORY


def _upload(client):
    return client.post("/api/analyze", data={"epub": (io.BytesIO(TEXT.encode()), "libro.txt")},
                       content_type="multipart/form-data")


def test_upload_answers(guard, monkeypatch, tmp_path):
    monkeypatch.setattr(audiobook_app, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(audiobook_app, "_ip_rl_check", lambda *a, **k: (True, 0))
    client = audiobook_app.app.test_client()
    before = set(tmp_path.iterdir())

    def _raise(e):
        def parse(kind, path, **about):
            assert kind == "txt" and about["name"] == "libro.txt" and about["job_id"]
            raise e
        monkeypatch.setattr(G, "parse", parse)
    _raise(G.BookTooHeavy({"reason": "memory"}))
    r = _upload(client)
    assert (r.status_code, r.get_json()["error_code"]) == (400, "book_too_heavy")
    _raise(G.GuardBusy("RAM"))
    r = _upload(client)
    assert (r.status_code, r.get_json()["error_code"]) == (429, "server_busy")
    assert set(tmp_path.iterdir()) == before          # nessuna cartella lasciata indietro


def test_upload_read_by_the_other_process(guard, monkeypatch, tmp_path):
    monkeypatch.setattr(audiobook_app, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(audiobook_app, "_ip_rl_check", lambda *a, **k: (True, 0))
    monkeypatch.setattr(audiobook_app, "parse_txt", lambda p: pytest.fail("letto dal processo dell'app"))
    answer = _upload(audiobook_app.app.test_client()).get_json()
    assert answer["total_chapters"] == 1 and answer["total_chars"] > 1000
    audiobook_app.jobs.pop(answer["job_id"], None)


@pytest.mark.parametrize("error, closes", [
    (lambda: G.BookTooHeavy({"reason": "memory"}), True), (lambda: G.ServiceStopping("deploy"), False)])
def test_resumed_job_is_closed_only_for_its_book(guard, monkeypatch, tmp_path, error, closes):
    community_store.init(str(tmp_path))
    monkeypatch.setattr(pending_jobs, "_store", None)
    pending_jobs.init()
    pending_jobs.register("JH", "generate", {"notify_email": "a@x.it"})
    monkeypatch.setattr(recovery, "_descriptor_payment", lambda rec: None if closes else {"id": "P"})
    closed = []
    monkeypatch.setattr(recovery, "_orphan_fallback", lambda jid, rec: closed.append(jid))
    monkeypatch.setattr(recovery.time, "sleep", lambda *_: None)

    def _heavy(jid, rec):
        raise error()
    monkeypatch.setattr(recovery, "_reenqueue_orphan", _heavy)
    recovery._recover_orphan_jobs()
    assert closed == (["JH"] if closes else [])


def test_email_tells_what_and_where(monkeypatch):
    sent = []
    monkeypatch.setattr(email_service, "ADMIN_EMAIL", "a@example.com")
    monkeypatch.setattr(email_service, "_smtp_available", lambda: True)
    monkeypatch.setattr(email_service, "_send_email", lambda *a, **k: sent.append(a) or True)
    case = {"reason": "memory", "name": "<b>Grande</b>.pdf", "kind": "pdf", "size_mb": 37.8, "job_id": "J1",
            "resumed": False, "peak_mb": 1204, "max_mb": 1200, "elapsed_s": 41.2, "timeout_s": 600,
            "contents": {"pages": 6949}, "folder": "/data/_heavy_books/abc"}
    assert email_service.admin_notify_heavy_book(case) is True
    _, subject, body = sent[0]
    assert "memoria" in subject and "pages: 6949" in body and "/data/_heavy_books/abc" in body
    assert "<b>Grande" not in body
