"""fish_billing — prova che il modello gratuito di Fish sia ancora gratuito.

L'API diretta di Fish serve con `s3-pro`, **fatturando**, ogni nome di modello
che non riconosce: il giorno in cui ritirano `s3-pro-free` le stesse chiamate
costerebbero 15 $ per milione di byte senza un errore. Il catalogo non deve
mai pagare S3 Pro (`ABM_FISH_FREE_ONLY`), quindi prima di leggere, e poi ogni
minuto, si guarda il resoconto dell'account (`GET /v1/billing/usage`, scope
`billing:read`): finche' i byte del modello gratuito crescono a costo zero, le
chiamate sono gratuite.

- **All'inizio** (e dopo `STALE_S` senza letture) parte una chiamata di prova
  da 5 byte: se entro `PROOF_WAIT_S` non compare fra quelle gratuite, il canale
  e' chiuso per `CLOSED_FOR_S`, poi si riprova (il resoconto poteva essere in
  ritardo). Ogni prova costa al massimo 0,0001 $.
- **Durante la lettura** il resoconto si rilegge ogni `CHECK_EVERY_S`; se i
  byte gratuiti non crescono da `GRACE_S`, o crescono quelli a pagamento e non
  i gratuiti, si rifa' la prova.

Il resoconto e' di tutto l'account: un altro programma che paga `s3-pro` con
lo stesso account non conta, perche' si guarda solo il modello gratuito. La
voce compare in 25-55 secondi (misura del 20/12/2026).

Modulo foglia: solo libreria standard e `requests`. La chiave non compare mai
in un messaggio.
"""
import datetime
import threading
import time

import requests

API_BASE = "https://api.fish.audio"
CHECK_EVERY_S = 60
GRACE_S = 180
STALE_S = 600
PROOF_WAIT_S = 240
CLOSED_FOR_S = 3600
POLL_S = 5
_TIMEOUT_S = 30


class NotFree(RuntimeError):
    """Il modello gratuito non risulta piu' gratuito: non si chiama."""


class NotReadable(RuntimeError):
    """Resoconto illeggibile con questa chiave (manca `billing:read`)."""


class UsageError(RuntimeError):
    """Resoconto momentaneamente non disponibile (rete, 429, 5xx)."""


def _get(path, key, **params):
    try:
        r = requests.get(f"{API_BASE}{path}", headers={"Authorization": f"Bearer {key}"},
                         params=params, timeout=_TIMEOUT_S)
    except requests.RequestException as e:
        raise UsageError(f"Fish irraggiungibile: {type(e).__name__}") from e
    if r.status_code in (401, 403):
        raise NotReadable(f"HTTP {r.status_code}")
    if r.status_code != 200:
        raise UsageError(f"HTTP {r.status_code}")
    try:
        return r.json()
    except ValueError as e:
        raise UsageError("risposta non JSON") from e


def team_of(key):
    """L'account della chiave (`GET /apikey/self`, nessuno scope richiesto)."""
    return str(_get("/apikey/self", key).get("team_id") or "")


def _usage_rows(key, since):
    """(modello, byte, costo in dollari) della sintesi vocale dell'account, dal
    giorno UTC `since` a oggi."""
    doc = _get("/v1/billing/usage", key, **{"from": since, "product": "tts"})
    return [(it.get("model"), float(it.get("quantity") or 0), float(it.get("cost_usd") or 0))
            for day in doc.get("days") or [] for it in day.get("items") or []]


def usage_bytes(key, since, model):
    """(byte gratuiti di `model`, byte pagati di tutta la sintesi vocale)
    dell'account dal giorno UTC `since` a oggi."""
    rows = _usage_rows(key, since)
    return (sum((q for m, q, cost in rows if m == model and cost <= 0), 0.0),
            sum((q for _, q, cost in rows if cost > 0), 0.0))


def model_usage(key, since, model):
    """(byte gratuiti, byte a pagamento) del solo `model`, come `usage_bytes`."""
    rows = [(q, cost) for m, q, cost in _usage_rows(key, since) if m == model]
    return sum((q for q, cost in rows if cost <= 0), 0.0), sum((q for q, cost in rows if cost > 0), 0.0)


class FreeProof:
    """Stato della prova per un account. `read()` -> (gratuiti, pagati);
    `probe()` fa la chiamata di prova e solleva l'errore del canale se non e'
    servita."""

    def __init__(self, read, probe, *, clock=time.monotonic, sleep=time.sleep):
        self.read, self.probe, self.clock, self.sleep = read, probe, clock, sleep
        self._lock = threading.Lock()
        self.proof_at = None        # ultima volta che i byte gratuiti sono cresciuti
        self.checked_at = None
        self.seen = (0.0, 0.0)
        self.closed = ""            # motivo, per `CLOSED_FOR_S`
        self.closed_at = 0.0

    def ensure(self):
        """Ritorna se le chiamate sono provate gratuite. NotFree se non lo
        sono, UsageError se non si riesce a saperlo adesso."""
        with self._lock:
            now = self.clock()
            if self.closed and now - self.closed_at < CLOSED_FOR_S:
                raise NotFree(self.closed)
            if self.proof_at is None or now - self.proof_at > STALE_S:
                return self._prove()
            if now - self.checked_at < CHECK_EVERY_S:
                return None
            try:
                free, paid = self.read()
            except UsageError:
                if now - self.proof_at > GRACE_S:
                    raise
                return None
            self.checked_at = now
            grown, paying = free > self.seen[0], paid > self.seen[1]
            self.seen = (free, paid)
            if grown:
                self.proof_at = now
            elif paying or now - self.proof_at > GRACE_S:
                return self._prove()
            return None

    def _prove(self):
        free0, _ = self.read()
        self.probe()
        deadline = self.clock() + PROOF_WAIT_S
        while self.clock() < deadline:
            self.sleep(POLL_S)
            try:
                free, paid = self.read()
            except UsageError:
                continue
            if free > free0:
                self.proof_at = self.checked_at = self.clock()
                self.seen, self.closed = (free, paid), ""
                return
        self.proof_at, self.closed_at = None, self.clock()
        self.closed = (f"la chiamata di prova non risulta fra quelle gratuite dopo {PROOF_WAIT_S} s: "
                       "il modello potrebbe essere a pagamento")
        raise NotFree(self.closed)


class ProofBook:
    """Le prove degli account dietro le chiavi: due chiavi dello stesso account
    ne dividono una, letta con quella che ha `billing:read`."""

    def __init__(self, model, probe, *, read=usage_bytes, team=team_of):
        self.model, self.probe, self._read, self._team = model, probe, read, team
        self._lock = threading.Lock()
        self._teams = {}            # chiave -> account
        self._proofs = {}           # account -> FreeProof, o None se non leggibile

    def _team_for(self, key):
        if key not in self._teams:
            self._teams[key] = self._team(key) or key
        return self._teams[key]

    def ensure(self, key, keys):
        """Prova per `key`. NotReadable se nessuna chiave del suo account puo'
        leggere il resoconto."""
        with self._lock:
            team = self._team_for(key)
            if team not in self._proofs:
                self._proofs[team] = self._open(key, [k for k in keys if self._team_for(k) == team])
            proof = self._proofs[team]
        if proof is None:
            raise NotReadable("nessuna chiave dell'account ha lo scope billing:read")
        proof.ensure()

    def _open(self, key, same_team):
        since = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
        for reader in same_team:
            try:
                self._read(reader, since, self.model)
            except NotReadable:
                continue
            return FreeProof(lambda: self._read(reader, since, self.model), lambda: self.probe(key))
        return None
