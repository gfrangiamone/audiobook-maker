"""book_guard — un libro che mette in crisi il server si ferma da solo.

Il 02/01/2027 due PDF enormi hanno esaurito la RAM: il processo e' uno solo per
tutti, e il sito e' rimasto giu' un'ora. Da allora ogni libro (caricato, o
riletto alla ripresa di un lavoro) si legge in un processo a parte,
`book_parse_worker`, e qui lo si sorveglia:

- oltre `ABM_BOOK_PARSE_MAX_MB` di memoria o `ABM_BOOK_PARSE_TIMEOUT_SEC` di
  tempo, o se va in crash, si ferma solo lui e `parse` solleva `BookTooHeavy`;
- il libro viene messo da parte in `<data_dir>/_heavy_books/<impronta>/` con la
  sua scheda (`case.json`) per `KEEP_S`, e l'admin riceve un'email;
- lo stesso file, ricaricato, e' respinto senza rileggerlo per `BLOCK_S`, o fino
  alla prossima versione dell'app, che potrebbe averlo corretto;
- con meno di `ABM_BOOK_MIN_AVAIL_MB` di RAM libera nessun nuovo libro caricato
  comincia (`GuardBusy`: riprovare fra poco).

`ABM_BOOK_ISOLATION=0` torna alla lettura dentro il processo dell'app.
Modulo foglia: email e activity log passano da `configure(notify=...)`.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import fileio
from book_model import BookInfo, Chapter
from env_utils import env_bool, env_int
from ffmpeg_tools import SUBPROCESS_FLAGS
from ratelimit import sliding_check
from version import __version__

CASES_DIRNAME = "_heavy_books"      # il `_` lo tiene fuori dalle cartelle dei job
KEEP_S = 30 * 86400
KEEP_MAX_MB = 1000
BLOCK_S = 86400
EMAILS_PER_HOUR = 6
MAX_RESULT_MB = 100                 # un libro di 5 milioni di caratteri ne occupa al massimo 20
_POLL_S = 0.1
_WORKER = Path(__file__).with_name("book_parse_worker.py")
_EXIT_MEMORY = 3                    # book_parse_worker.EXIT_MEMORY

_lock = threading.Lock()
_notify = None
_emails = {}


class BookTooHeavy(ValueError):
    """Il libro non si legge entro i limiti. `case` e' la sua scheda."""

    def __init__(self, case):
        super().__init__(f"book_too_heavy: {case['reason']}")
        self.case = case


class GuardBusy(RuntimeError):
    """Adesso non si puo' leggere nessun libro: non e' colpa di questo."""


class ServiceStopping(GuardBusy):
    """L'app si sta spegnendo: il lavoro riparte al prossimo avvio."""


class ParseError(ValueError):
    """Errore del parser, col suo messaggio."""


def configure(notify):
    """`notify(case)`: avvisa l'admin. Chiamata in un thread, una volta per caso."""
    global _notify
    _notify = notify


def enabled():
    return env_bool("ABM_BOOK_ISOLATION", True)


def _cases_dir():
    return fileio.data_path(CASES_DIRNAME)


def _rss_mb(pid):
    """Memoria del processo, parte sullo swap compresa. 0 fuori da Linux."""
    status = fileio.read_proc_kv(f"/proc/{pid}/status")
    return (status.get("VmRSS", 0) + status.get("VmSwap", 0)) / 1024.0


def _available_mb():
    """RAM libera della macchina, None fuori da Linux."""
    kb = fileio.read_proc_kv("/proc/meminfo").get("MemAvailable")
    return None if kb is None else kb / 1024.0


def _run_worker(kind, path, out):
    """Lancia e sorveglia la lettura: (motivo dell'arresto o None, misure)."""
    max_mb = env_int("ABM_BOOK_PARSE_MAX_MB", 1200, floor=200)
    timeout = env_int("ABM_BOOK_PARSE_TIMEOUT_SEC", 600, floor=1)
    start, peak, reason = time.monotonic(), 0.0, None
    try:
        proc = subprocess.Popen([sys.executable, "-u", str(_WORKER), kind, str(path), out, str(max_mb)],
                                stdin=subprocess.DEVNULL, **SUBPROCESS_FLAGS)
    except OSError as e:
        raise GuardBusy(f"processo di lettura non avviato: {e}") from e
    try:
        while True:
            try:
                code = proc.wait(_POLL_S)
                break
            except subprocess.TimeoutExpired:
                pass
            peak = max(peak, _rss_mb(proc.pid))
            if peak > max_mb:
                reason = "memory"
            elif time.monotonic() - start > timeout:
                reason = "time"
            if reason:
                proc.kill()
                code = proc.wait()
                break
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    if code == -15:                     # l'app si sta spegnendo (deploy, riavvio)
        raise ServiceStopping("lettura interrotta dall'arresto del servizio")
    if reason is None and code:
        reason = "memory" if code in (_EXIT_MEMORY, -9) else "crash"        # -9: il kernel
    if reason is None and (not os.path.exists(out) or os.path.getsize(out) > MAX_RESULT_MB * 2**20):
        reason = "result"
    return reason, {"peak_mb": round(peak), "elapsed_s": round(time.monotonic() - start, 1),
                    "exit_code": code, "max_mb": max_mb, "timeout_s": timeout}


def _rebuild(out):
    with open(out, encoding="utf-8", errors="surrogatepass") as fh:
        data = json.load(fh)
    if "error" in data:
        raise ParseError(data["error"])
    chapters = []
    for fields in data["book"]["chapters"]:
        chapter = Chapter.__new__(Chapter)      # i conteggi ci sono gia'
        vars(chapter).update(fields)
        chapters.append(chapter)
    info = BookInfo()
    vars(info).update(data["book"], chapters=chapters)
    cover = ({"data": Path(out + ".cover").read_bytes(), "filename": data["cover"]} if data["cover"] else None)
    return info, cover


def _blocked_case(fingerprint):
    """La scheda del libro, se e' gia' stato respinto da poco da questa versione."""
    case_path = _cases_dir() / fingerprint / "case.json"
    with _lock:
        case = fileio.load_json(case_path, None)
        if (not case or case.get("version") != __version__
                or time.time() - case.get("at", 0) > BLOCK_S):
            return None
        case["refused"] = case.get("refused", 0) + 1
        fileio.write_json_safe(case_path, case, indent=1)
    return case


def _set_aside(fingerprint, kind, path, case):
    """Copia il libro e scrive la scheda. Il disco pieno non cambia l'esito."""
    folder = _cases_dir() / fingerprint
    case["folder"] = str(folder)
    try:
        with _lock:
            folder.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, folder / f"book.{kind}")
            fileio.write_json_safe(folder / "case.json", case, indent=1)
    except OSError as e:
        print(f"[book-guard] libro non messo da parte: {e}", flush=True)
    purge()


def purge():
    """Toglie i casi oltre `KEEP_S` e, dai piu' vecchi, quelli oltre `KEEP_MAX_MB`."""
    with _lock:
        try:
            folders = sorted((f for f in _cases_dir().iterdir() if f.is_dir()),
                             key=lambda f: f.stat().st_mtime, reverse=True)
        except OSError:
            return 0
        total, gone = 0, 0
        for folder in folders:
            try:
                total += sum(f.stat().st_size for f in folder.iterdir())
                at = fileio.load_json(folder / "case.json", {}).get("at") or folder.stat().st_mtime
                expired = time.time() - at > KEEP_S
            except OSError:
                continue
            if expired or total > KEEP_MAX_MB * 2**20:
                shutil.rmtree(folder, ignore_errors=True)
                gone += 1
    return gone


def _tell_admin(case):
    if _notify is None:
        return
    with _lock:
        ok, _, _ = sliding_check(_emails, "all", [(3600, EMAILS_PER_HOUR)])
    if not ok:
        print("[book-guard] troppe email in un'ora: avviso saltato", flush=True)
        return

    def _send():
        try:
            _notify(case)
        except Exception as e:      # noqa: BLE001
            print(f"[book-guard] avviso all'admin fallito: {e}", flush=True)
    threading.Thread(target=_send, name="book-guard-notify", daemon=True).start()


def parse(kind, path, *, name="", job_id="", resumed=False):
    """(BookInfo, copertina) del libro, letto in un processo a parte.

    Solleva `BookTooHeavy`, `GuardBusy` (o `ServiceStopping`) o `ParseError`. `resumed`: lettura per
    la ripresa di un lavoro, che non aspetta che si liberi memoria."""
    fingerprint = fileio.file_sha256(path)[:32]
    case = _blocked_case(fingerprint)
    if case:
        print(f"[book-guard] {job_id}: gia' respinto ({case['reason']}), non riletto", flush=True)
        raise BookTooHeavy(case)
    available, needed = _available_mb(), env_int("ABM_BOOK_MIN_AVAIL_MB", 1500, floor=0)
    if not resumed and available is not None and available < needed:
        raise GuardBusy(f"RAM libera {available:.0f} MB, ne servono {needed}")
    tmp = tempfile.mkdtemp(prefix="abm_book_")
    try:
        out = os.path.join(tmp, "book.json")
        reason, measures = _run_worker(kind, path, out)
        if reason is None:
            return _rebuild(out)
        case = {"reason": reason, "name": name or os.path.basename(str(path)), "kind": kind,
                "size_mb": round(os.path.getsize(path) / 2**20, 1), "job_id": job_id,
                "resumed": resumed, "version": __version__, "at": time.time(), "refused": 0,
                **measures, "contents": fileio.load_json(out + ".meta", {})}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"[book-guard] {job_id}: libro respinto: {json.dumps(case, ensure_ascii=False)}", flush=True)
    _set_aside(fingerprint, kind, path, case)
    _tell_admin(case)
    raise BookTooHeavy(case)
