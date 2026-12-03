"""Coda di ammissione dei batch VoxCPM su RunPod e durata dei batch finiti.

Modulo FOGLIA: solo stdlib, `env_utils` e `fileio` (CLAUDE.md §1).

Perche' esiste
--------------
Un endpoint RunPod tiene al massimo dieci batch attivi (vedi
`voxcpm_tts.batch_create`). Il modello «ABM TTS (batch)» sottomette un batch
per libro: oltre il tetto la creazione fallirebbe e il libro ripiegherebbe
tutto su `/run`, al prezzo del batch col costo del fast. La coda trattiene i
libri in ABM, in ordine di arrivo, finche' un posto non si libera
(`ABM_VOXCPM_BATCH_MAX_ACTIVE`, default 8: due posti di margine per le bozze
che si stanno cancellando).

Un batch ripreso dopo un riavvio (id gia' persistito nel job) e' gia' attivo
su RunPod: entra senza aspettare, anche oltre il tetto, perche' quel posto lo
occupa comunque.

L'ordine e' quello di arrivo in coda (`queued_at`, persistito nel job dal
chiamante): dopo un riavvio i libri che aspettavano tornano in fila nell'ordine
di prima, qualunque sia l'ordine in cui il recovery li riavvia.

Durata
------
`record_done` annota la durata di ogni batch finito (dalla creazione alla
fine) in `_voxcpm_batch_stats.json`; `typical_duration_s` ne da' la mediana
sugli ultimi `_KEEP` batch, per la stima di consegna mostrata all'utente.
"""
import itertools
import statistics
import threading

from env_utils import env_int
from fileio import atomic_write_json, data_dir, load_json

# Secondi fra due controlli dell'annullamento mentre si aspetta il posto.
_TICK_S = 5.0
# Batch finiti tenuti per la mediana: abbastanza per non inseguire un giorno
# storto, pochi per seguire RunPod se la coda cambia passo.
_KEEP = 50

_cond = threading.Condition()
_attivi = set()     # job_id con un posto
_attesa = {}        # job_id -> (queued_at, progressivo)
_seq = itertools.count()
_stats_lock = threading.Lock()


class Annullato(Exception):
    """Il job e' stato annullato mentre aspettava il posto."""


def max_active():
    """Batch attivi insieme su RunPod. Floor a 1."""
    return env_int("ABM_VOXCPM_BATCH_MAX_ACTIVE", 8, floor=1)


class Posto:
    """Un posto fra i batch attivi. `release()` e' idempotente."""

    __slots__ = ("job_id", "_tenuto")

    def __init__(self, job_id):
        self.job_id = job_id
        self._tenuto = True

    def release(self):
        with _cond:
            if not self._tenuto:
                return
            self._tenuto = False
            _attivi.discard(self.job_id)
            _cond.notify_all()


def _posizione_locked(job_id):
    """Posizione in coda (1 = il prossimo). Chiamare sotto `_cond`."""
    chiave = _attesa[job_id]
    return 1 + sum(1 for k in _attesa.values() if k < chiave)


def acquire(job_id, queued_at, *, resumed=False, cancelled=None, on_wait=None,
            tick=None):
    """Prende un posto fra i batch attivi, aspettando il turno se serve.

    Args:
        job_id: chi chiede il posto.
        queued_at: epoch dell'ingresso in coda, persistito dal chiamante:
            decide l'ordine anche dopo un riavvio.
        resumed: il batch esiste gia' su RunPod; si entra subito.
        cancelled: predicato senza argomenti, controllato ogni `tick` secondi.
        on_wait: callback `(posizione, attivi, tetto)` a ogni cambio di
            posizione, solo se si deve aspettare.

    Raises:
        Annullato: `cancelled()` e' diventato vero durante l'attesa.
    """
    if tick is None:
        tick = _TICK_S
    with _cond:
        if resumed:
            _attivi.add(job_id)
            return Posto(job_id)
        _attesa[job_id] = (float(queued_at), next(_seq))
        try:
            ultima = None
            while True:
                pos = _posizione_locked(job_id)
                if pos == 1 and len(_attivi) < max_active():
                    break
                if on_wait is not None and pos != ultima:
                    ultima = pos
                    try:
                        on_wait(pos, len(_attivi), max_active())
                    except Exception as e:
                        # Solo la UI della coda: l'attesa del turno prosegue.
                        print(f"[voxcpm_batch_queue] {job_id}: on_wait fallita: {e}", flush=True)
                if cancelled is not None and cancelled():
                    raise Annullato(job_id)
                _cond.wait(tick)
            _attivi.add(job_id)
        finally:
            _attesa.pop(job_id, None)
            # Le posizioni degli altri sono cambiate: si risvegliano tutti.
            _cond.notify_all()
    return Posto(job_id)


def stats():
    """Snapshot per log e admin."""
    with _cond:
        return {"max": max_active(), "active": len(_attivi), "waiting": len(_attesa)}


def _file():
    # Letto a ogni chiamata: i test cambiano ABM_DATA_DIR per isolare lo stato.
    return data_dir() / "_voxcpm_batch_stats.json"


def record_done(job_id, created_at, finished_at, requests, delivered):
    """Annota un batch finito. Best-effort: un file illeggibile riparte vuoto."""
    try:
        durata = float(finished_at) - float(created_at)
    except (TypeError, ValueError):
        return
    # Zero si annota (l'orologio di Windows avanza a scatti di ~15 ms):
    # typical_duration_s lo ignora.
    if durata < 0:
        return
    riga = {"job_id": job_id, "created_at": round(float(created_at)),
            "seconds": round(durata), "requests": int(requests or 0),
            "delivered": int(delivered or 0)}
    with _stats_lock:
        dati = load_json(_file(), default=dict)
        righe = [r for r in dati.get("batches") or [] if isinstance(r, dict)]
        righe.append(riga)
        dati["batches"] = righe[-_KEEP:]
        try:
            _file().parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(_file(), dati)
        except OSError as e:
            print(f"[voxcpm_batch_queue] statistiche batch non salvate: {e}", flush=True)


def typical_duration_s():
    """Mediana della durata dei batch recenti, in secondi; None senza dati."""
    with _stats_lock:
        dati = load_json(_file(), default=dict)
    durate = [r.get("seconds") for r in dati.get("batches") or []
              if isinstance(r, dict) and isinstance(r.get("seconds"), (int, float))
              and r.get("seconds") > 0]
    if not durate:
        return None
    return float(statistics.median(durate))
