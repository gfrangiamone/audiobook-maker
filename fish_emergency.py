"""fish_emergency — ripiego d'emergenza dello studio (Fish S3 Pro) su Drama 3.

Si accende con `drama3` in `ABM_FISH_DIRECT_MODEL` (produzione:
`s3-pro-free,s3-pro,drama3`) e legge i blocchi di un libro col pod in proprio
(`drama3_pod`) solo quando i canali Fish sono fuori uso per tutti:
- un errore permanente (credito, chiave, quota, limite che non si sblocca);
- `FAILS_TO_DECLARE` blocchi di fila falliti per errori di trasporto, senza
  uno riuscito in mezzo. Un blocco isolato si rifa' una volta sui canali Fish e
  poi resta com'e' oggi (un secondo di silenzio in `failed_chunks`).
Dichiarato il guasto, per `HOLD_S` i blocchi vanno dritti al pod; poi il primo
riprova i canali Fish. I blocchi gia' letti restano.
Con `drama3` da solo nella variabile (collaudo) i canali Fish non si provano:
ogni blocco va dritto al pod (`fish_tts.emergency_only`).

Un blocco (fino a 3000 caratteri) si divide in pezzi da 700 fra una frase e
l'altra e si ricompone. Se non ce la fa nemmeno Drama 3, FishUnavailable: il
libro fallisce col rimborso, mai un buco.

Le anteprime non passano mai da qui: chiamano `fish_tts.synthesize`, coi modelli
di `ABM_FISH_PREVIEW_MODEL`. Le voci campionate degli utenti sono escluse, a
meno di `ABM_FISH_EMERGENCY_CLONES`: il loro campione resta sul disco del pod
finche' il pod non si elimina.

Licenza: quella di Drama 3 (III(c)) vieta il servizio TTS per terzi, senza
eccezioni per l'emergenza. L'uso e' una scelta dell'utente del 22/12/2026, a
suo rischio; per questo e' spento finche' non lo si scrive nella catena.
"""
import concurrent.futures
import contextlib
import os
import threading
import time

import drama3_pod
import fish_tts
import retry_util
from tts_split import split_text_into_chunks
from voice_utils import is_cloned_voice, is_fish_voice

FAILS_TO_DECLARE = 3
HOLD_S = 1800
_PIECES_AT_ONCE = 8
# Campione di una voce campionata non raggiungibile su R2: prove e attesa.
_SAMPLE_TRIES = 4
_SAMPLE_WAIT_S = 15

_lock = threading.Lock()
_state = {"until": 0.0, "fails": 0}


def covers(voice_id):
    """True se adesso il ripiego puo' leggere la voce: acceso, configurato,
    dentro il tetto di spesa, voce del catalogo S3 Pro o, con
    `ABM_FISH_EMERGENCY_CLONES`, voce campionata."""
    return (fish_tts.emergency_enabled() and is_fish_voice(voice_id)
            and (not is_cloned_voice(voice_id) or fish_tts.emergency_clones_enabled())
            and not fish_tts.is_drama3_voice(voice_id) and not drama3_pod.MANAGER.refusal())


def book(voice_id):
    """Contesto di un libro in lettura: se il ripiego puo' servirgli, il pod
    sa che qualcuno lo sta usando (`PodManager.book`)."""
    return drama3_pod.MANAGER.book() if covers(voice_id) else contextlib.nullcontext()


def preview_failure(voice_id, exc):
    """(payload, status HTTP) di un'anteprima dello studio fallita. Il pod non
    la legge mai: si dice solo se il libro si puo' generare lo stesso."""
    print(f"[preview] fish failed: {type(exc).__name__}: {exc}", flush=True)
    return fish_tts.preview_error(exc, can_generate=covers(voice_id))


def start(notify=None):
    """All'avvio del servizio: avvisi all'admin e pulizia dei pod rimasti."""
    drama3_pod.MANAGER.notify = notify
    if fish_tts.emergency_enabled():
        problem = drama3_pod.config_problem()
        if problem:
            print(f"[fish-emergency] drama3 nella catena ma non utilizzabile: {problem}", flush=True)
        elif fish_tts.emergency_only():
            print("[fish-emergency] solo drama3 nella catena: ogni libro dello studio va sul pod", flush=True)
        drama3_pod.MANAGER.start()


def _down():
    with _lock:
        return time.time() < _state["until"]


def _declare_down(why):
    with _lock:
        first = time.time() >= _state["until"]
        if first:
            _state.update(until=time.time() + HOLD_S, fails=0)
    if first:
        print(f"[fish-emergency] canali Fish fuori uso, leggo con Drama 3: {why}", flush=True)


def _note_read():
    with _lock:
        _state["fails"] = 0


def _note_failure():
    """Conta un blocco fallito; True se basta per dichiarare il guasto."""
    with _lock:
        _state["fails"] += 1
        return _state["fails"] >= FAILS_TO_DECLARE


def _reset_for_test():
    with _lock:
        _state.update(until=0.0, fails=0)


def _add_usage(total, usage):
    for model, row in (usage or {}).items():
        tot = total.setdefault(model, {})
        for k, v in row.items():
            tot[k] = tot.get(k, 0) + v


def synthesize(text, voice_id, output_path, emotion=None, rate="+0%", cancelled=None):
    """`fish_tts.synthesize` di un blocco, col ripiego. `cancelled()` vero
    interrompe l'attesa in fila e quella del pod (FishUnavailable)."""
    if not covers(voice_id):
        return fish_tts.synthesize(text, voice_id, output_path, emotion=emotion, rate=rate, bail=cancelled)

    def _gone():
        return cancelled is not None and cancelled()

    spent = {}
    for last in (False, True):
        if fish_tts.emergency_only() or _down():
            break
        try:
            res = fish_tts.synthesize(text, voice_id, output_path, emotion=emotion, rate=rate,
                                      bail=lambda: _down() or _gone())
        except RuntimeError as e:
            _add_usage(spent, getattr(e, "usage", None))
            if spent:
                e.usage = spent
            # Un libro annullato non dice niente sullo stato dei canali.
            if not getattr(e, "outage", False) or _gone():
                raise
            if isinstance(e, fish_tts.FishUnavailable) or _note_failure():
                _declare_down(e)
            elif last:
                raise
        else:
            _note_read()
            _add_usage(spent, res.get("usage"))
            return {**res, "usage": spent}
    return _read_on_pod(text, voice_id, output_path, rate, cancelled, spent)


def _require_sample(voice_id, sleep):
    """Il campione della voce fuori portata su R2 si riprova; se non torna, o
    la voce non c'e' piu', FishUnavailable: il libro si ferma, mai un buco."""
    try:
        retry_util.retry_call(lambda _a: fish_tts.voice_record(voice_id), attempts=_SAMPLE_TRIES,
                                    wait=_SAMPLE_WAIT_S, sleep=sleep,
                                    is_retryable=lambda e: not isinstance(e, (ValueError, fish_tts.FishUnavailable)))
    except fish_tts.FishUnavailable:
        raise
    except Exception as e:
        raise fish_tts.FishVoiceUnavailable(f"voice sample not available: {e}") from e


def _pieces(text):
    """Pezzi entro il tetto d'audio del server: 700 byte, non caratteri (un
    ideogramma dura circa tre lettere). La velocita' non conta: il server legge
    sempre a passo normale, il passo si da' dopo (`fish_tts._native_speed`)."""
    cap = fish_tts.DRAMA3_CHUNK_CHARS
    return [p for p in split_text_into_chunks(fish_tts.prepare_text(text), max_chars=cap, max_bytes=cap)
            if p.strip()]


def _read_on_pod(text, voice_id, output_path, rate, cancelled, spent):
    def _sleep(seconds):
        if cancelled is not None and cancelled():
            raise fish_tts.FishUnavailable("job cancelled while waiting for the emergency engine")
        time.sleep(seconds)

    def _one(item):
        i, piece = item
        return fish_tts.synthesize(piece, voice_id, f"{output_path}.d{i}", rate=rate, sleep=_sleep,
                                   drama_post=drama3_pod.MANAGER.post)

    pieces = []
    try:
        _require_sample(voice_id, _sleep)
        pieces = _pieces(text)
        with concurrent.futures.ThreadPoolExecutor(max_workers=_PIECES_AT_ONCE) as ex:
            results = list(ex.map(_one, enumerate(pieces)))
        written = 0
        with open(output_path, "wb") as out:
            for i in range(len(pieces)):
                with open(f"{output_path}.d{i}", "rb") as fh:
                    written += out.write(fh.read())
    except fish_tts.FishUnavailable as e:
        e.usage = spent
        raise
    except RuntimeError as e:
        exc = fish_tts.FishUnavailable(f"emergency engine failed: {e}")
        exc.usage = spent
        raise exc from e
    finally:
        for i in range(len(pieces)):
            try:
                os.remove(f"{output_path}.d{i}")
            except OSError:
                pass
    for r in results:
        _add_usage(spent, r["usage"])
    row = spent.get(fish_tts.DRAMA3_MODEL_ID)
    if row:
        row["cost_usd"] = round(row["chars"] * fish_tts.DRAMA3_COST_USD_PER_MCHAR / 1e6, 9)
    return {**results[0], "bytes_written": written, "billable_chars": len(fish_tts.prepare_text(text)),
            "usage": spent}
