"""fish_free_watch — avviso se il modello gratuito di Fish comincia a costare.

Fish serve con `s3-pro`, **fatturando**, ogni nome di modello che non riconosce:
il giorno in cui ritira `s3-pro-free` le letture riescono come prima e il nostro
registro continua a segnarle a costo zero. Il catalogo si ferma da solo
(`fish_billing.FreeProof`); in produzione i libri proseguono, e qui si avvisa.

`fish_tts` conta i byte letti dal modello gratuito (`note`). Ogni `EVERY_S`,
solo se ce ne sono di nuovi, si guarda quanti ne riporta a costo zero il
resoconto dell'account (`fish_billing.model_usage`, scope `billing:read`).
L'avviso parte se:
- il modello gratuito compare con un costo, oppure
- per due controlli di fila manca piu' di meta' dei byte letti da almeno un
  giro (il resoconto arriva in 25-55 secondi, Fish fattura i byte esatti);
- la chiave non puo' leggere il resoconto: il controllo non funziona.

Anche altri programmi sullo stesso account fanno crescere i byte gratuiti, ma
solo finche' il modello e' gratuito: non nascondono un ritiro.

Una email per motivo ogni `COOLDOWN_S`, ricordata su disco
(`<data_dir>/fish_free_watch.json`): un deploy non la ripete.
`ABM_FISH_FREE_ALERT=0` spegne tutto. Le letture non cambiano mai canale per
questo avviso.

Modulo foglia. La chiave non compare mai in un messaggio.
"""
import datetime
import threading
import time

import fileio
import fish_billing
from env_utils import env_bool
from monthly_ledger import JsonDoc

EVERY_S = 300
MISSES_TO_ALERT = 2
COOLDOWN_S = {"charged": 86400, "unreadable": 30 * 86400}

_doc = JsonDoc(lambda: fileio.data_path("fish_free_watch.json"))
_lock = threading.Lock()
_accounts = {}              # (chiave, modello) -> _Account
_started = False


class _Account:
    def __init__(self):
        self.sent = 0           # byte letti dal gratuito, mai azzerati
        self.aged = 0           # quanti erano al giro prima
        self.mark = None        # (giorno UTC, byte letti, byte nel resoconto)
        self.mark_at = None
        self.misses = 0
        self.blind = False      # chiave senza `billing:read`


def enabled():
    return env_bool("ABM_FISH_FREE_ALERT", True)


def _account(key, model):
    with _lock:
        return _accounts.setdefault((key, model), _Account())


def note(key, model, n_bytes, started):
    """Una lettura riuscita del modello gratuito, partita a `started`
    (`time.monotonic()`). Quelle a cavallo del punto di partenza non contano:
    il resoconto potrebbe averle gia'."""
    acc = _account(key, model)
    with _lock:
        if acc.mark_at is not None and started > acc.mark_at:
            acc.sent += n_bytes


def _check(acc, key, model, read, today, clock):
    """Un giro su un account: i dati dell'avviso, o None."""
    with _lock:
        aged, acc.aged, sent = acc.aged, acc.sent, acc.sent
    if acc.mark is not None and aged <= acc.mark[1]:
        return None                                     # niente di nuovo da controllare
    day, sent0, free0 = acc.mark or (today, sent, None)
    now = clock()
    free, charged = read(key, day, model)
    found = None
    if free0 is not None:
        expected, seen = aged - sent0, free - free0
        acc.misses = acc.misses + 1 if seen < expected / 2 else 0
        if charged > 0 or acc.misses >= MISSES_TO_ALERT:
            found = {"reason": "charged", "model": model, "since": day, "read_bytes": int(expected),
                     "free_bytes": int(max(0, seen)), "charged_bytes": int(charged)}
        elif acc.misses:
            return None                                 # si rivede al prossimo giro
    if day != today:
        free, _ = read(key, today, model)
    with _lock:
        acc.mark, acc.mark_at, acc.misses = (today, sent, free), now, 0
    return found


def _alert(found, notify, now):
    """Manda `found` se non e' gia' partito da poco. True se e' partito."""
    reason = found["reason"]
    sent_at = (_doc.read().get("alerts") or {}).get(reason) or 0
    if now - sent_at < COOLDOWN_S[reason]:
        return False
    print(f"[fish-free] ATTENZIONE, {reason}: {found}", flush=True)
    if notify(found) is False:
        return False                                    # email non partita: si riprova
    with _doc.mutate() as d:
        d.setdefault("alerts", {})[reason] = now
    return True


def tick(targets, notify, *, read=None, now=None, clock=time.monotonic):
    """Un giro su `targets`, lista di (chiave, modello)."""
    read = read or fish_billing.model_usage
    now = time.time() if now is None else now
    today = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).date().isoformat()
    for i, (key, model) in enumerate(targets, 1):
        acc = _account(key, model)
        if acc.blind:
            continue
        try:
            found = _check(acc, key, model, read, today, clock)
        except fish_billing.UsageError as e:
            print(f"[fish-free] resoconto non letto, riprovo: {e}", flush=True)
            continue
        except fish_billing.NotReadable as e:
            acc.blind = True
            print(f"[fish-free] controllo spento per la chiave n. {i}: {e}", flush=True)
            found = {"reason": "unreadable", "model": model, "key_index": i, "error": str(e)}
        if found:
            _alert(found, notify, now)


def start(notify, targets):
    """Thread dei controlli: `targets()` -> [(chiave, modello gratuito)].
    `notify(dati)` ritorna False se l'avviso non e' partito."""
    global _started
    if _started:
        return
    _started = True

    def _run():
        while True:
            try:
                if enabled():
                    tick(targets(), notify)
            except Exception as e:      # noqa: BLE001 - il controllo non si ferma mai
                print(f"[fish-free] giro fallito: {type(e).__name__}: {e}", flush=True)
            time.sleep(EVERY_S)

    threading.Thread(target=_run, daemon=True, name="fish-free-watch").start()


def _reset_for_test():
    with _lock:
        _accounts.clear()
