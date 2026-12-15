"""Demo della voce campione sul worker VoxCPM (o sullo studio, per le voci
create da li': `voice_clone.demo_engine`), approvazione, rigenerazione,
rifiuto con rimborso (spec §3.5, §5.5, §7.4, §10).

Modulo foglia: `voice_clone`, `voxcpm_tts`, `fish_tts`, `payment`, stdlib.
Mai `audiobook_app`. Le notifiche (email, log, digest) arrivano da un notifier
iniettato con `configure()`.

Deviazione dichiarata dalla spec §10/§11: le due demo sono due job
successivi da un chunk con audio inline; `demo.runpod_job_id` resta None e
il recovery al riavvio rilancia la generazione saltando i file gia'
presenti. Motivo: `voxcpm_tts` non espone la ripresa di un job in volo e
ripetere un chunk da dieci secondi costa meno di aggiungerla.
"""
import os
import ffmpeg_tools
import shutil
import subprocess
import threading
import time
import traceback

import fish_tts
import payment
import voice_clone as vc
import voice_denoise
import voxcpm_tts
from voice_utils import FISH_MINE_PREFIX

_notifier = None
_threads = {}                 # clone_id -> Thread
_threads_lock = threading.Lock()
_UNUSABLE_MARKERS = ("sample", "campione", "prompt")


def configure(notifier=None):
    global _notifier
    _notifier = notifier


def _notify(event, rec, **extra):
    if _notifier is None:
        return
    try:
        _notifier(event, rec, **extra)
    except Exception as e:      # noqa: BLE001 - il notifier non blocca mai il flusso
        print(f"[voice_clone_demo] notifier {event} fallito per {rec.get('id')}: {type(e).__name__}", flush=True)


# ---------------------------------------------------------------------------
# audio
# ---------------------------------------------------------------------------
def pcm_to_wav(pcm_path, wav_path, sample_rate):
    """PCM s16le mono -> wav (§5.5). Cancella il PCM."""
    ffmpeg_tools.run_ffmpeg(["-f", "s16le", "-ar", str(int(sample_rate)), "-ac", "1",
                             "-i", pcm_path, wav_path], timeout=120, check=True)
    _rimuovi(pcm_path)


def pcm_to_wav48(pcm_path, wav_path):
    """PCM del worker VoxCPM (48 kHz) -> wav."""
    pcm_to_wav(pcm_path, wav_path, 48000)


def _rimuovi(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _is_unusable(exc):
    msg = str(exc).lower()
    return any(k in msg for k in _UNUSABLE_MARKERS)


def _demo_texts(rec, names=vc.DEMO_NAMES):
    demo = rec.get("demo") or {}
    return ((names[0], demo.get("common_text") or ""),
            (names[1], demo.get("extra_text") or ""))


def _registra_costo(clone_id, fattura):
    """Costo della demo nel record, per l'audit admin. `fattura()` ritorna
    {cost_usd, gpu_seconds, jobs}. E' una stima per difetto: un tentativo
    che solleva non restituisce le sue righe di fattura, e la GPU che ha
    bruciato resta fuori dal conto."""
    try:
        f = fattura()
        vc.add_demo_cost(clone_id, f.get("cost_usd"), f.get("gpu_seconds"), f.get("jobs"))
    except Exception:       # noqa: BLE001 - l'audit non deve far fallire la demo
        pass


def _demo_voxcpm(clone_id, voice_id, text, pcm, wav):
    """Una demo sul worker VoxCPM: un job da un chunk con audio inline."""
    stats = voxcpm_tts.synthesize_chapter([text], voice_id, pcm, key="")
    _registra_costo(clone_id, lambda: voxcpm_tts.gpu_cost_usd((stats or {}).get("runpod") or []))
    pcm_to_wav48(pcm, wav)


def _demo_fish(clone_id, voice_id, text, pcm, wav):
    """Una demo sullo studio: una richiesta, un solo tentativo (i ritentativi
    li conta `generate_demos`). Costo zero sul canale gratuito."""
    res = fish_tts.synthesize(text, voice_id, pcm, max_attempts=1)
    chars = int((res or {}).get("billable_chars") or len(text))
    _registra_costo(clone_id, lambda: {"cost_usd": chars * fish_tts.cost_usd_per_mchar() / 1e6,
                                       "gpu_seconds": 0.0, "jobs": 1})
    pcm_to_wav(pcm, wav, fish_tts.SAMPLE_RATE)


def generate_demos(clone_id, *, sleep=time.sleep):
    """Sincrona. Una demo per volta, sul motore della voce
    (`voice_clone.demo_engine`): VoxCPM, un job da un chunk con audio inline
    (`key=""`), o lo studio, una richiesta. Ritenta `demo_retries()` volte
    per demo con pausa 2**n s (tetto 30). Ritorna ("ok", "") | ("failed",
    ultimo errore) | ("unusable", errore) quando il motore rifiuta il
    campione (§10). Lo studio fuori servizio (quota del giorno, chiave,
    voci campionate spente) e' subito "failed": ritentare ora non serve."""
    rec = vc.get(clone_id)
    if rec is None:
        return "failed", "record assente"
    # Il campione si pulisce qui, prima delle demo, cosi' le demo suonano come
    # suoneranno i libri. Se la pulizia non riesce si va avanti col campione
    # com'e': il worker lo pulira' lui, come prima (voxcpm_tts.clone_block).
    try:
        vc.denoise_sample(clone_id)
    except Exception as e:      # noqa: BLE001 - modello, disco, R2
        print(f"[voice_clone] pulizia del campione fallita per {clone_id}: "
              f"{type(e).__name__}: {e}", flush=True)
    if vc.demo_engine(rec) == "fish":
        voice_id, demo = FISH_MINE_PREFIX + rec["token"], _demo_fish
    else:
        voice_id, demo = vc.voice_id_of(rec), _demo_voxcpm
    return _genera(clone_id, rec, _demo_texts(rec), voice_id, demo, sleep)


def generate_vox_demos(clone_id, *, sleep=time.sleep):
    """Sincrona. Le clip VoxCPM di una voce nata nello studio
    (`voice_clone.VOX_DEMO_NAMES`), per il fast e il batch: stessi testi e
    stessi ritentativi delle demo. Stessi esiti di `generate_demos`."""
    rec = vc.get(clone_id)
    if rec is None:
        return "failed", "record assente"
    return _genera(clone_id, rec, _demo_texts(rec, vc.VOX_DEMO_NAMES), vc.voice_id_of(rec),
                   _demo_voxcpm, sleep)


def _genera(clone_id, rec, coppie, voice_id, demo, sleep):
    """Il ciclo delle due clip: salta quelle gia' presenti, ritenta
    `demo_retries()` volte con pausa 2**n s (tetto 30)."""
    d = vc.voice_dir(rec["token"])
    os.makedirs(d, exist_ok=True)
    ultimo = ""
    for name, text in coppie:
        wav = os.path.join(d, name)
        if os.path.exists(wav):
            continue
        pcm = wav[:-4] + ".pcm"
        ok = False
        for tentativo in range(vc.demo_retries()):
            try:
                demo(clone_id, voice_id, text, pcm, wav)
                ok = True
                break
            except voxcpm_tts.VoxcpmJobError as e:
                ultimo = f"{type(e).__name__}: {e}"[:300]
                if _is_unusable(e):
                    return "unusable", ultimo
            except fish_tts.FishFatalError as e:
                # Lo studio rifiuta la richiesta con questo campione: come il
                # worker VoxCPM che rifiuta il campione.
                _rimuovi(pcm)
                return "unusable", f"{type(e).__name__}: {e}"[:300]
            except fish_tts.FishUnavailable as e:
                _rimuovi(pcm)
                return "failed", f"{type(e).__name__}: {e}"[:300]
            except Exception as e:      # noqa: BLE001 - ffmpeg, disco, rete
                ultimo = f"{type(e).__name__}: {e}"[:300]
            _rimuovi(pcm)
            if tentativo + 1 < vc.demo_retries():
                sleep(min(30, 2 ** tentativo))
        if not ok:
            return "failed", ultimo
    return "ok", ""


# ---------------------------------------------------------------------------
# ciclo di generazione
# ---------------------------------------------------------------------------
def _run(clone_id):
    try:
        esito, dettaglio = generate_demos(clone_id)
    except Exception as e:      # noqa: BLE001
        traceback.print_exc()
        esito, dettaglio = "failed", f"{type(e).__name__}: {e}"[:300]
    t = time.time()
    last_seen = vc.get(clone_id)
    try:
        rec = last_seen
        if rec is None or rec.get("state") != "demos_generating":
            return
        demo = dict(rec.get("demo") or {})
        if esito == "ok":
            demo.update({"failed_at": None, "last_error": ""})
            out = vc.transition(clone_id, "demos_ready", {"demo": demo}, now=t)
            _notify("demos_ready", out)
        elif esito == "unusable":
            refund(clone_id, "sample_unusable", bonus=True)
        else:
            demo.update({"failed_at": t, "fail_count": int(demo.get("fail_count") or 0) + 1,
                         "first_failed_at": demo.get("first_failed_at") or t,
                         "last_error": dettaglio})
            out = vc.transition(clone_id, "demo_failed", {"demo": demo}, now=t)
            _notify("demo_failed", out, error=dettaglio)
    except Exception as e:      # noqa: BLE001 - I1: mai lasciare il record bloccato in
        # demos_generating per un'eccezione qui (scrittura record, notify, ecc.):
        # tentativo di miglior sforzo per portarlo comunque a demo_failed, cosi'
        # il ciclo relaunch/refund dello sweep lo riprende invece di restare
        # ostaggio per sempre.
        traceback.print_exc()
        try:
            rec2 = vc.get(clone_id)
            if rec2 is not None and rec2.get("state") == "demos_generating":
                demo2 = dict(rec2.get("demo") or {})
                demo2.update({"failed_at": t, "fail_count": int(demo2.get("fail_count") or 0) + 1,
                             "first_failed_at": demo2.get("first_failed_at") or t,
                             "last_error": type(e).__name__})
                out2 = vc.transition(clone_id, "demo_failed", {"demo": demo2}, now=t)
                _notify("demo_failed", out2, error=type(e).__name__)
        except Exception as e2:      # noqa: BLE001 - ultima rete: solo log
            print(f"[voice_clone_demo] _run fallback demo_failed fallito per {clone_id}: "
                 f"{type(e2).__name__}", flush=True)
    finally:
        _pulisci_se_finita(clone_id, last_seen)


def _pulisci_se_finita(clone_id, last_seen):
    """I2: nel frattempo un altro attore (utente, sweep) puo' avere
    rimborsato/cancellato la voce mentre questo thread generava: se il
    record e' sparito o e' ormai terminale, i file appena scritti da
    questo giro non servono piu' a nessuno. Fuori da qualunque lock."""
    cur = vc.get(clone_id)
    if cur is not None:
        if cur.get("state") in vc._TERMINAL:
            vc.remove_files(cur)
    elif last_seen is not None:
        vc.remove_files(last_seen)


def _run_and_forget(clone_id, run=None, key=None):
    try:
        (run or _run)(clone_id)
    finally:
        with _threads_lock:
            _threads.pop(key or clone_id, None)


# ---------------------------------------------------------------------------
# clip VoxCPM delle voci nate nello studio (in background, dopo l'approvazione)
# ---------------------------------------------------------------------------
def _run_vox(clone_id):
    try:
        esito, dettaglio = generate_vox_demos(clone_id)
    except Exception as e:      # noqa: BLE001
        traceback.print_exc()
        esito, dettaglio = "failed", f"{type(e).__name__}: {e}"[:300]
    last_seen = vc.get(clone_id)
    try:
        if last_seen is None or last_seen.get("state") != "ready":
            return
        if esito == "ok":
            for name in vc.VOX_DEMO_NAMES:
                vc.upload_to_r2(last_seen, name)
            vc.set_vox_demo(clone_id, "ready")
        else:
            vc.set_vox_demo(clone_id, "unusable" if esito == "unusable" else "failed", dettaglio)
        print(f"[voice_clone] clip VoxCPM di {clone_id}: {esito}"
              + (f" ({dettaglio})" if dettaglio else ""), flush=True)
    finally:
        _pulisci_se_finita(clone_id, last_seen)


def start_vox_demos(clone_id, *, background=True):
    """Avvia la generazione delle clip VoxCPM di una voce `ready` nata nello
    studio, se non sono gia' pronte (o rifiutate). Un secondo avvio mentre la
    prima lavora e' un no-op. Ritorna il record, None se non c'e' nulla da fare."""
    key = clone_id + ":vox"
    with vc._lock:
        rec = vc.get(clone_id)
        if (rec is None or rec.get("state") != "ready"
                or vc.vox_demo_state(rec) in ("", "ready", "unusable")):
            return None
        with _threads_lock:
            th = _threads.get(key)
            if th is not None and th.is_alive():
                return rec
            rec = vc.set_vox_demo(clone_id, "generating")
            if background:
                th = threading.Thread(target=_run_and_forget, args=(clone_id, _run_vox, key),
                                      name=f"vc-vox-{clone_id}", daemon=True)
                _threads[key] = th
                th.start()
    if not background:
        _run_vox(clone_id)
        return vc.get(clone_id)
    return rec


def start_demos(clone_id, *, background=True):
    """`paid`/`demos_ready`/`demo_failed` -> `demos_generating`, poi il
    thread. Un secondo avvio mentre il primo lavora e' un no-op."""
    with vc._lock:
        rec = vc.get(clone_id)
        if rec is None:
            raise vc.VoiceGone(clone_id)
        if rec.get("state") != "demos_generating":
            rec = vc.transition(clone_id, "demos_generating")
        with _threads_lock:
            th = _threads.get(clone_id)
            if th is not None and th.is_alive():
                return rec
            if background:
                th = threading.Thread(target=_run_and_forget, args=(clone_id,),
                                      name=f"vc-demo-{clone_id}", daemon=True)
                _threads[clone_id] = th
                th.start()
    if not background:
        _run(clone_id)
        return vc.get(clone_id)
    return rec


def _require(clone_id, cid, states):
    rec = vc.get(clone_id)
    if rec is None or rec.get("state") in vc._TERMINAL:
        raise vc.VoiceGone(clone_id)
    if not vc._has_cid(rec, cid):
        raise PermissionError("cid non autorizzato")
    if rec.get("state") not in states:
        raise vc.BadTransition(f"{rec.get('state')} -> azione non ammessa")
    return rec


def _delete_tries(rec):
    d = vc.voice_dir(rec["token"])
    for f in os.listdir(d) if os.path.isdir(d) else []:
        if f.startswith("demo_try_"):
            try:
                os.remove(os.path.join(d, f))
            except OSError:
                pass


def approve(clone_id, cid, now=None):
    """`demos_ready` -> `ready` (§3.5): upload su R2 di campione, originale e
    demo; via i tentativi; retention piena da adesso."""
    t = vc._now(now)
    with vc._lock:
        rec = _require(clone_id, cid, ("demos_ready",))
        out = vc.transition(clone_id, "ready",
                            {"last_used_at": t, "expires_at": t + vc.retention_sec(),
                             "expiry_warned_at": None}, now=t)
    _delete_tries(out)
    ext = (out.get("sample") or {}).get("original_ext") or "wav"
    for name in ("sample.wav", f"original.{ext}") + vc.DEMO_NAMES:
        if os.path.exists(os.path.join(vc.voice_dir(out["token"]), name)):
            vc.upload_to_r2(out, name)
    # Voce nata nello studio: le clip del fast e del batch le genera VoxCPM
    # adesso, in background; l'utente non le aspetta e non le riascolta.
    if vc.demo_engine(out) == "fish":
        out = vc.set_vox_demo(clone_id, "pending", now=t) or out
        start_vox_demos(clone_id)
    return out


def retry(clone_id, cid, background=True):
    """`demo_failed` -> riprova, senza consumare rigenerazioni (§3.5)."""
    with vc._lock:
        _require(clone_id, cid, ("demo_failed",))
    return start_demos(clone_id, background=background)


def reject(clone_id, cid, note=""):
    """Rifiuto esplicito dell'utente (§3.5, §7.4): rimborso senza bonus. Il
    motivo scritto dall'utente (`note`) resta nel record per l'admin."""
    with vc._lock:
        _require(clone_id, cid, ("demos_ready", "demo_failed"))
        note = vc.normalize_reject_note(note)
        if note:
            vc.store().update(clone_id, {"reject_note": {"text": note, "at": time.time()}})
    return refund(clone_id, "user_rejected", bonus=False)


def refund(clone_id, reason, *, bonus=False):
    """Rimborso idempotente (§7.4). Voucher -> riaccredito silenzioso;
    PayPal -> buono al proprietario (codice consegnato al notifier, che
    manda l'email); gratis -> nulla. Poi `refunded` e file rimossi."""
    job_id = "vc:" + clone_id
    extra = {"reason": reason, "method": "free", "amount_eur": 0.0,
             "voucher_code": None, "bonus_amount": 0.0}
    with vc._lock:
        rec = vc.get(clone_id)
        if rec is None:
            raise vc.VoiceGone(clone_id)
        if rec.get("state") == "refunded":
            return rec
        if rec.get("state") in vc._TERMINAL:
            raise vc.BadTransition(f"{rec.get('state')} -> refunded")
        pay = rec.get("payment") or {}
        method = pay.get("type") or "free"
        amount = round(float(pay.get("amount_eur") or 0.0), 2)
        extra.update({"method": method, "amount_eur": amount})
        gia = payment.has_refund_for_job(job_id, pay.get("token") or "")
        if amount > 0 and not gia:
            if method == "voucher":
                payment._voucher_refund(pay["token"], amount, job_id=job_id,
                                        reason="voice clone " + reason)
            elif method == "paypal":
                code, bonus_amt = payment._create_voucher(
                    rec.get("owner_email") or pay.get("email") or "", amount,
                    origin_order_id=pay.get("token"), origin_job_id=job_id,
                    kind="refund", note="voice clone " + reason,
                    created_by="auto_refund", apply_bonus=bool(bonus))
                extra.update({"voucher_code": code, "bonus_amount": bonus_amt})
        out = vc.transition(clone_id, "refunded",
                            {"refund": {"reason": reason, "method": method,
                                        "amount_eur": amount, "at": time.time()}})
    vc.remove_files(out)
    _notify("refunded", out, **extra)
    return out


def denoise_backfill():
    """Pulisce i campioni delle voci registrate prima della pulizia sul server.

    Una voce alla volta, saltando quelle che stanno generando le demo (le
    pulisce il loro thread). Il segno `denoised_at` resta nel record, quindi
    dopo un riavvio si riparte dalle voci che mancano. Ritorna quante pulite.
    """
    n = 0
    for rec in vc._all():
        if (rec.get("denoised_at") or rec.get("state") not in vc.HAS_SAMPLE
                or rec.get("state") in ("paid", "demos_generating")):
            continue
        try:
            if vc.denoise_sample(rec["id"]) == "done":
                n += 1
        except Exception as e:      # noqa: BLE001 - modello, disco, R2
            print(f"[voice_clone_demo] pulizia arretrata {rec.get('id')}: "
                  f"{type(e).__name__}: {e}", flush=True)
    if n:
        print(f"[voice_clone_demo] pulizia arretrata: {n} campioni puliti", flush=True)
    return n


def start_denoise_backfill():
    if not voice_denoise.enabled():
        return None
    t = threading.Thread(target=denoise_backfill, daemon=True, name="vc-denoise-backfill")
    t.start()
    return t


def recover():
    """Al riavvio: ogni voce ferma in `paid` (crash fra commit e avvio) o in
    `demos_generating` (thread perso) riparte. Ritorna quante.

    C1 item 4: anche un giro di riconciliazione delle capture orfane, per lo
    stesso motivo del riavvio del crash-loop (`recover` gira una sola volta
    all'avvio, prima che lo `sweep` periodico riprenda a girare)."""
    n = 0
    for rec in vc._all():
        # Le clip VoxCPM di una voce dello studio rimaste in volo: il thread
        # e' morto col processo. Quelle fallite le rilancia lo sweep.
        vox = (rec.get("state") == "ready"
               and vc.vox_demo_state(rec) in ("pending", "generating"))
        if rec.get("state") in ("paid", "demos_generating") or vox:
            try:
                (start_vox_demos if vox else start_demos)(rec["id"])
                n += 1
            except Exception as e:      # noqa: BLE001
                print(f"[voice_clone_demo] recover {rec.get('id')}: {type(e).__name__}", flush=True)
    try:
        vc.reconcile_orphan_captures()
    except Exception as e:      # noqa: BLE001
        print(f"[voice_clone_demo] recover reconcile_orphan_captures fallita: "
             f"{type(e).__name__}", flush=True)
    return n
