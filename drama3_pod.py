"""drama3_pod — pod RunPod di Drama 3 per il ripiego d'emergenza dello studio.

Un pod alla volta, acceso quando `fish_emergency` chiede una lettura e spento
un minuto dopo l'ultima (`ABM_FISH_EMERGENCY_IDLE_S`) se nessun libro e' in
lettura (`book()`), dopo 5 minuti altrimenti: dentro un libro le attese fra un
tentativo e l'altro arrivano a un minuto, e riaccendere costa 4-5 minuti. Il container e' quello del catalogo (repo
abm-drama3-worker: gate a token sulla 8080, SGLang-Omni dietro); il nome del
pod ha un prefisso suo, cosi' la console del catalogo e questo processo non si
eliminano i pod a vicenda.

Chi legge chiama `post(corpo, timeout)` e riceve una risposta con la forma di
`requests`: 503 finche' il pod non e' pronto (si ripropone), 410 se non
arrivera' (configurazione, tetto di spesa, sospensione), altrimenti quella del
server. Il campione della voce si carica sul pod una volta sola.

Il pod non resta mai acceso da solo:
- si elimina e si riprova finche' RunPod conferma; fino ad allora non se ne
  accendono altri;
- senza contatti per 15 minuti il container esce da solo e RunPod elimina il
  pod (`terminateOnExit`): copre un riavvio del servizio;
- `stopAt` sta sempre 20 minuti avanti e lo sposta il battito;
- all'avvio e ogni 10 minuti si eliminano i pod rimasti di questo computer.

La spesa del giorno sta su disco (`drama3_emergency.json`) e vale anche dopo un
riavvio; ogni pod chiuso lascia una riga in `drama3_pod_audit_AAAA-MM.jsonl`.
Due pod di fila senza un blocco letto sospendono il ripiego per 3 ore.

Foglia: stdlib, `requests` e altre foglie. Chiave e token non compaiono mai in
un messaggio.
"""
import base64
import contextlib
import datetime
import hashlib
import io
import os
import platform
import secrets
import tarfile
import threading
import time
from collections import namedtuple

import requests

from env_utils import env_float, env_int, env_str
import fileio
import jsonl_audit
from monthly_ledger import JsonDoc

API = "https://api.runpod.io/v2"
POD_PREFIX = "abm-emergency-drama3-"
IMAGE_DEFAULT = "fishaudio/fish-speech:server-cuda"
GPU_DEFAULT = "NVIDIA RTX PRO 6000 Blackwell Server Edition"
DISK_GB = 120
USD_H_DEFAULT = 2.69            # se la risposta di RunPod non porta il prezzo

TICK_S = 10
ASKED_FRESH_S = 2 * 60          # chi aspetta ripropone il 503 ogni 20 s
IDLE_CLOSE_S = 5 * 60           # con un libro ancora in lettura
FIRST_STOP_S = 30 * 60          # alla creazione: avvio compreso
STOP_AHEAD_S = 20 * 60
BEAT_EVERY_S = 5 * 60
READY_TIMEOUT_S = 15 * 60
HEALTH_EVERY_S = 30
SICK_CLOSE_S = 3 * 60
STALL_CLOSE_S = 11 * 60         # oltre il timeout di una lettura (600 s)
LEASE_S = 15 * 60
CLEANUP_EVERY_S = 10 * 60
DELETE_RETRY_S = 15
NEWBORN_S = 2 * 60              # un pod appena creato puo' non comparire ancora
MAX_POD_FAILURES = 2
FAILED_PAUSE_S = 3 * 3600
CREATE_RETRY_S = 2 * 60
CREATE_RETRY_FOR_S = 20 * 60
CREATE_PAUSE_S = 3600
KEEP_CLOSED_S = 40 * 86400

BOOT_FILES = ("start.sh", "boot.sh", "serve.sh", "gate.py")
BOOT_EXTRA = ("constraints.txt",)
BOOT_ENTRYPOINT = ["bash", "-c", 'mkdir -p /tmp/boot && echo "$DRAMA3_BOOT" | base64 -d | tar xz -C /tmp/boot'
                                 ' && exec bash /tmp/boot/start.sh boot']
_DEAD = ("EXITED", "ERROR", "TERMINATED")

Reply = namedtuple("Reply", "status_code text content headers")

_AUDIT = jsonl_audit.MonthlyJsonl("drama3_pod_audit", keep_months=jsonl_audit.cost_keep_months)


def _reply(status, text, headers=None):
    return Reply(status, text, text.encode("utf-8"), headers or {})


# --- configurazione ----------------------------------------------------------

def _api_key():
    return env_str("ABM_FISH_EMERGENCY_RUNPOD_KEY") or ""


def _boot_dir():
    """Copia di abm-drama3-worker sul server (`ABM_FISH_EMERGENCY_BOOT_DIR`)."""
    return env_str("ABM_FISH_EMERGENCY_BOOT_DIR") or ""


def max_usd_day():
    """Tetto di spesa del giorno (UTC) in dollari: raggiunto, il pod si spegne."""
    return max(0.0, env_float("ABM_FISH_EMERGENCY_MAX_USD_DAY", 5.0))


def idle_close_s():
    """Secondi senza letture prima di spegnere, quando nessun libro e' in
    lettura (`ABM_FISH_EMERGENCY_IDLE_S`): da alzare se durante un guasto i
    libri arrivano di continuo. Fra 10 secondi e un'ora."""
    return min(3600, max(10, env_int("ABM_FISH_EMERGENCY_IDLE_S", 60)))


def config_problem():
    """Cosa manca per accendere un pod, "" se non manca niente."""
    if not _api_key():
        return "ABM_FISH_EMERGENCY_RUNPOD_KEY assente"
    folder = _boot_dir()
    missing = [n for n in BOOT_FILES if not (folder and os.path.isfile(os.path.join(folder, n)))]
    return f"{', '.join(missing)} in ABM_FISH_EMERGENCY_BOOT_DIR" if missing else ""


def boot_payload(folder):
    """tar.gz in base64 dei file d'avvio, coi fine riga di Linux."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name in BOOT_FILES + BOOT_EXTRA:
            path = os.path.join(folder, name)
            if name in BOOT_EXTRA and not os.path.isfile(path):
                continue
            with open(path, "rb") as fh:
                data = fh.read().replace(b"\r\n", b"\n")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return base64.b64encode(buf.getvalue()).decode("ascii")


# --- API RunPod --------------------------------------------------------------

class RunPodError(RuntimeError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class PodApi:
    """I pod del conto (API v2): creazione, lettura, `stopAt`, eliminazione."""

    def _call(self, method, path, **kw):
        try:
            r = requests.request(method, f"{API}{path}", timeout=60,
                                 headers={"Authorization": f"Bearer {_api_key()}"}, **kw)
        except requests.RequestException as e:
            raise RunPodError(f"RunPod irraggiungibile: {type(e).__name__}") from e
        if r.status_code >= 400:
            raise RunPodError(f"RunPod {method}: HTTP {r.status_code} {(r.text or '')[:200]}", r.status_code)
        try:
            return r.json() if r.content else {}
        except ValueError:
            return {}

    def create(self, body):
        return self._call("POST", "/pods", json=body)

    def get(self, pod_id):
        """Il pod, None se non esiste (piu')."""
        try:
            return self._call("GET", f"/pods/{pod_id}")
        except RunPodError as e:
            if e.status == 404:
                return None
            raise

    def list(self):
        out, cursor = [], None
        while True:
            d = self._call("GET", "/pods", params={"cursor": cursor} if cursor else {})
            out += d.get("pods") or []
            page = d.get("pagination") or {}
            cursor = page.get("nextCursor")
            if not (page.get("hasNextPage") and cursor):
                return out

    def set_stop_at(self, pod_id, when):
        self._call("PATCH", f"/pods/{pod_id}", json={"stopAt": _iso(when)})

    def delete(self, pod_id):
        try:
            self._call("DELETE", f"/pods/{pod_id}")
        except RunPodError as e:
            if e.status != 404:
                raise


def _iso(epoch):
    return datetime.datetime.fromtimestamp(int(epoch), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _day(epoch):
    return _iso(epoch)[:10]


def _prune_closed(doc):
    pods = doc.get("pods") or {}
    old = time.time() - KEEP_CLOSED_S
    for pid in [p for p, r in pods.items() if r.get("ended_at") and r["ended_at"] < old]:
        del pods[pid]


# --- gestore -----------------------------------------------------------------

class PodManager:
    """Vedi docstring del modulo. `lock` protegge il ciclo; chi legge non lo
    prende mai (il ciclo lo tiene durante le chiamate a RunPod)."""

    def __init__(self, *, api=None, http=None, clock=time.time, notify=None):
        self.api = api or PodApi()
        self.http = http or requests
        self.clock = clock
        self.notify = notify            # (evento, dati), fuori dal lock
        self.doc = JsonDoc(lambda: fileio.data_path("drama3_emergency.json"), prune=_prune_closed)
        self.tag = hashlib.sha256(platform.node().encode()).hexdigest()[:6]
        self.lock = threading.RLock()
        self._use_lock = threading.Lock()
        self._ref_lock = threading.Lock()
        self._wake = threading.Event()
        self._thread = None
        self.pod = None
        self.dying = {}                 # pod da eliminare finche' RunPod conferma
        self.refs = set()
        self.asked_at = 0.0             # ultima richiesta rimasta ad aspettare un pod
        self.books = 0                  # libri in lettura (`book`)
        self.failures = 0
        self.blocked = (0.0, "")        # (fino a quando, perche')
        self.next_create_at = 0.0
        self.create_wait_since = None
        self.last_cleanup = 0.0

    # --- spesa --------------------------------------------------------------

    def spent_usd(self):
        """Dollari di oggi (UTC): i pod chiusi oggi e quelli ancora aperti."""
        now, total = self.clock(), 0.0
        for r in (self.doc.read().get("pods") or {}).values():
            if r.get("ended_at"):
                total += float(r.get("cost_usd") or 0) if _day(r["ended_at"]) == _day(now) else 0.0
            else:
                total += max(0.0, now - r["created_at"]) / 3600 * r["cost_h"]
        return total

    def refusal(self):
        """Perche' il ripiego adesso non puo' leggere, "" se puo'."""
        problem = config_problem()
        if problem:
            return f"configurazione incompleta: {problem}"
        until, why = self.blocked
        if self.clock() < until:
            return why
        spent, cap = self.spent_usd(), max_usd_day()
        return f"tetto di spesa del giorno raggiunto ({spent:.2f} $ su {cap:.2f} $)" if spent >= cap else ""

    # --- letture ------------------------------------------------------------

    @contextlib.contextmanager
    def book(self):
        """Un libro in lettura: finche' e' aperto il pod non si spegne al
        minuto d'inattivita'."""
        with self._use_lock:
            self.books += 1
        try:
            yield
        finally:
            with self._use_lock:
                self.books -= 1

    def post(self, body, timeout):
        """Risposta alla lettura `body` (corpo di `/v1/audio/speech`)."""
        with self._use_lock:
            now = self.clock()
            pod = self.pod if self.pod and self.pod["ready_at"] else None
            if pod is None:
                self.asked_at = now
            else:
                if not pod["inflight"]:
                    pod["answered_at"] = now      # riparte il conto delle letture ferme
                pod["inflight"] += 1
        if pod is None:
            why = "" if self.pod else self.refusal()
            if why:
                return _reply(410, why)
            self._run()
            return _reply(503, "pod in avvio", {"Retry-After": "20"})
        resp = None
        try:
            resp = self._speech(pod, body, timeout)
            return resp
        finally:
            with self._use_lock:
                pod["inflight"] -= 1
                pod["used_at"] = self.clock()
                if resp is not None and resp.status_code == 200:
                    pod["ok_at"] = pod["answered_at"] = pod["used_at"]
                    pod["calls"] += 1
                    pod["chars"] += len(body.get("input") or "")
                    self.failures = 0

    def _speech(self, pod, body, timeout):
        auth = {"Authorization": f"Bearer {pod['token']}"}
        try:
            refs = [self._ref_on_pod(pod, r, auth) for r in body.get("references") or []]
            resp = self.http.post(f"{pod['url']}/v1/audio/speech", json={**body, "references": refs},
                                  headers=auth, timeout=timeout)
        except requests.RequestException as e:
            return _reply(502, f"pod irraggiungibile: {type(e).__name__}")
        if resp.status_code == 400 and "audio_path" in (resp.text or ""):
            self.refs.clear()           # campione sparito dal pod: si ricarica
        return resp

    def _ref_on_pod(self, pod, ref, auth):
        """Il riferimento per percorso, caricato sul pod la prima volta."""
        raw = base64.b64decode(ref["data"])
        path = f"/refs/{hashlib.sha256(raw).hexdigest()[:32]}.{ref['media_type'].rpartition('/')[2]}"
        with self._ref_lock:
            if path not in self.refs:
                r = self.http.put(f"{pod['url']}{path}", data=raw, timeout=120,
                                  headers={**auth, "Content-Type": ref["media_type"]})
                if r.status_code not in (200, 201, 204):
                    raise requests.HTTPError(f"campione rifiutato: HTTP {r.status_code}")
                self.refs.add(path)
        return {"audio_path": path, "text": ref.get("text") or ""}

    # --- ciclo --------------------------------------------------------------

    def start(self):
        """All'avvio del servizio: elimina i pod rimasti da prima, se ce ne sono."""
        if not config_problem():
            self._run()

    def _run(self):
        with self._use_lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, name="drama3-emergency", daemon=True)
                self._thread.start()
        self._wake.set()

    def _loop(self):
        while True:
            self.tick()
            self._wake.wait(TICK_S)
            self._wake.clear()

    def tick(self):
        """Un giro. Ogni passo per conto suo: una pulizia che non riesce non
        ferma lo spegnimento."""
        with self.lock:
            for step in (self._reap, self._cleanup, self._step):
                try:
                    step(self.clock())
                except Exception as e:  # noqa: BLE001 - si riprova al giro dopo
                    print(f"[drama3-pod] {step.__name__}: {type(e).__name__}: {e}", flush=True)

    def _tell(self, event, **data):
        print(f"[drama3-pod] {event}: {data}", flush=True)
        if self.notify:
            threading.Thread(target=self.notify, args=(event, data), daemon=True).start()

    def _step(self, now):
        if self.pod is None:
            if now - self.asked_at <= ASKED_FRESH_S and not self.dying and now >= self.next_create_at \
                    and not self.refusal():
                self._create(now)
            return
        p = self.pod
        spent, cap = self.spent_usd(), max_usd_day()
        if spent >= cap:
            return self._close(f"tetto di spesa del giorno raggiunto ({spent:.2f} $ su {cap:.2f} $)")
        if now >= p["stop_at"]:
            return self._close("tempo scaduto")
        problem = self._pod_problem(p, now)
        if problem:
            return self._pod_failed(problem, now)
        if not p["ready_at"]:
            if now - self.asked_at > ASKED_FRESH_S:
                return self._close("nessun libro lo aspetta piu'")
        elif not p["inflight"]:
            idle = max(IDLE_CLOSE_S, idle_close_s()) if self.books else idle_close_s()
            if now - p["used_at"] >= idle:
                return self._close(f"nessuna lettura da {idle} secondi")
        if now - p["beat_at"] >= BEAT_EVERY_S:
            self.api.set_stop_at(p["id"], now + STOP_AHEAD_S)
            p.update(beat_at=now, stop_at=now + STOP_AHEAD_S)
            self._record(p["id"], stop_at=p["stop_at"])

    # --- pod ----------------------------------------------------------------

    def _record(self, pid, **fields):
        with self.doc.mutate() as d:
            d.setdefault("pods", {}).setdefault(pid, {}).update(fields)

    def _block(self, seconds, why):
        self.blocked = (self.clock() + seconds, why)
        self._tell("blocked", reason=why, hours=round(seconds / 3600, 1))

    def _create(self, now):
        token = secrets.token_urlsafe(32)
        name = f"{POD_PREFIX}{self.tag}-{int(now)}"
        life = int(max_usd_day() / USD_H_DEFAULT * 3600) + STOP_AHEAD_S
        body = {"name": name, "image": env_str("ABM_FISH_EMERGENCY_IMAGE", IMAGE_DEFAULT), "cloud": "SECURE",
                "gpu": {"id": env_str("ABM_FISH_EMERGENCY_GPU", GPU_DEFAULT), "count": 1}, "disk": DISK_GB,
                "ports": ["8080/http"], "entrypoint": BOOT_ENTRYPOINT,
                "env": {"DRAMA3_TOKEN": token, "DRAMA3_LEASE_S": str(LEASE_S), "DRAMA3_MAX_LIFE_S": str(life),
                        "DRAMA3_BOOT": boot_payload(_boot_dir())},
                "restarts": {"policy": "NEVER", "terminateOnExit": True},
                "stopAt": _iso(now + FIRST_STOP_S)}
        try:
            made = self.api.create(body)
            pid = made.get("id")
            if not pid:
                raise RunPodError("risposta senza id del pod")
        except RunPodError as e:
            # Il pod puo' essere nato lo stesso: la pulizia lo cerca subito.
            self.last_cleanup = 0.0
            self.next_create_at = now + CREATE_RETRY_S
            self.create_wait_since = self.create_wait_since or now
            if now - self.create_wait_since >= CREATE_RETRY_FOR_S or e.status in (401, 402, 403):
                self.create_wait_since = None
                self._block(CREATE_PAUSE_S, f"nessun pod: {e}")
            else:
                print(f"[drama3-pod] pod non creato, riprovo fra {CREATE_RETRY_S} s: {e}", flush=True)
            return
        self.create_wait_since = None
        cost_h = float(made.get("cost") or made.get("costPerHr") or USD_H_DEFAULT)
        self.refs = set()
        self._record(pid, name=name, created_at=now, cost_h=cost_h, stop_at=now + FIRST_STOP_S)
        self.pod = {"id": pid, "token": token, "url": f"https://{pid}-8080.proxy.runpod.net", "cost_h": cost_h,
                    "created_at": now, "ready_at": None, "beat_at": now, "stop_at": now + FIRST_STOP_S,
                    "used_at": now, "ok_at": now, "answered_at": now, "health_at": 0.0, "inflight": 0,
                    "calls": 0, "chars": 0}
        self._tell("created", pod=pid, cost_h=cost_h, spent_today=round(self.spent_usd(), 2),
                   max_usd_day=max_usd_day())

    def _health(self, p):
        """(pronto, errore d'avvio dichiarato dal gate)."""
        try:
            r = self.http.get(f"{p['url']}/health", headers={"Authorization": f"Bearer {p['token']}"}, timeout=10)
            return r.status_code == 200, (str(r.json().get("boot_error") or "") if r.status_code == 500 else "")
        except (requests.RequestException, ValueError, AttributeError):
            return False, ""

    def _gone(self, p, now):
        """Stato di un pod finito per conto suo, "" se c'e' o RunPod non risponde."""
        try:
            got = self.api.get(p["id"])
        except RunPodError:
            return ""
        if got is None:
            return "sparito" if now - p["created_at"] >= NEWBORN_S else ""
        return got["status"] if got.get("status") in _DEAD else ""

    def _pod_problem(self, p, now):
        """Perche' il pod va buttato, "" se va bene. Aggiorna salute e prontezza."""
        if not p["ready_at"] or now - p["health_at"] >= HEALTH_EVERY_S:
            p["health_at"] = now
            ok, boot_error = self._health(p)
            if boot_error:
                return f"avvio fallito: {boot_error}"
            if ok:
                p["ok_at"] = now
                if not p["ready_at"]:
                    with self._use_lock:
                        # Da qui chi aspettava legge: un pod chiuso dopo non
                        # va sostituito finche' qualcuno non chiede di nuovo.
                        p.update(used_at=now, answered_at=now, ready_at=now)
                        self.asked_at = 0.0
            else:
                gone = self._gone(p, now)
                if gone:
                    return f"pod {gone}"
        if not p["ready_at"]:
            return "non pronto in tempo" if now - p["created_at"] >= READY_TIMEOUT_S else ""
        if now - p["ok_at"] >= SICK_CLOSE_S and not p["inflight"]:
            return "il server non risponde"
        if p["inflight"] and now - p["answered_at"] >= STALL_CLOSE_S:
            return "nessuna lettura finita"
        return ""

    def _pod_failed(self, reason, now):
        self.failures += 1
        self._close(reason)
        if self.failures >= MAX_POD_FAILURES:
            self.failures = MAX_POD_FAILURES - 1        # poi un tentativo per volta
            self._block(FAILED_PAUSE_S, f"{MAX_POD_FAILURES} pod di fila senza leggere, l'ultimo: {reason}")

    def _close(self, reason):
        with self._use_lock:
            p, self.pod = self.pod, None
        self.dying[p["id"]] = {"reason": reason, "retry_at": 0.0, "calls": p["calls"], "chars": p["chars"]}
        self._finish_close(p["id"])

    def _reap(self, now):
        for pid in [k for k, d in self.dying.items() if now >= d["retry_at"]]:
            self._finish_close(pid)

    def _delete(self, pid):
        """True se RunPod conferma che il pod non c'e' piu'."""
        try:
            self.api.delete(pid)
            got = self.api.get(pid)
        except RunPodError as e:
            print(f"[drama3-pod] eliminazione di {pid} non riuscita: {e}", flush=True)
            return False
        return got is None or got.get("status") == "TERMINATED"

    def _finish_close(self, pid):
        d = self.dying[pid]
        if not self._delete(pid):
            d["retry_at"] = self.clock() + DELETE_RETRY_S
            return
        del self.dying[pid]
        self._ended(pid, d["reason"], calls=d["calls"], chars=d["chars"])

    def _ended(self, pid, reason, **counts):
        """Il pod non c'e' piu': la vita finisce adesso, o a `stopAt` se passato."""
        rec = (self.doc.read().get("pods") or {}).get(pid) or {}
        now = self.clock()
        end = min(now, rec.get("stop_at") or now)
        life = max(0.0, end - (rec.get("created_at") or end))
        cost = round(life / 3600 * float(rec.get("cost_h") or USD_H_DEFAULT), 4)
        self._record(pid, ended_at=end, cost_usd=cost, reason=reason, **counts)
        row = {"pod": pid, "life_s": int(life), "cost_usd": cost, "reason": reason, **counts}
        try:
            _AUDIT.append(row)
        except OSError as e:
            print(f"[drama3-pod] audit non scritto: {e}", flush=True)
        self._tell("closed", spent_today=round(self.spent_usd(), 2), **row)

    def _cleanup(self, now):
        """I pod di questo computer rimasti sul conto si eliminano; le schede
        aperte senza piu' un pod si chiudono."""
        if now - self.last_cleanup < CLEANUP_EVERY_S:
            return
        pods = self.api.list()
        self.last_cleanup = now
        mine = set(self.dying) | ({self.pod["id"]} if self.pod else set())
        left = {p.get("id") for p in pods}
        for p in pods:
            if (p.get("name") or "").startswith(f"{POD_PREFIX}{self.tag}-") and p["id"] not in mine:
                self.dying[p["id"]] = {"reason": "pulizia", "retry_at": 0.0, "calls": 0, "chars": 0}
                self._finish_close(p["id"])
        for pid, r in (self.doc.read().get("pods") or {}).items():
            if not r.get("ended_at") and pid not in left and pid not in mine:
                self._ended(pid, "pulizia")


MANAGER = PodManager()
