"""Demo, approvazione, rifiuto (spec §3.5, §5.5, §7.4, §10)."""
import os
import shutil

import pytest

import community_store
import payment
import storage_backend
import voice_clone as vc
import voice_clone_demo as vcd
import voxcpm_catalog
import voxcpm_tts

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "voxcpm_catalog")
PROMPT = "Ogni mattina apro la finestra prima di fare il caffe."


@pytest.fixture(autouse=True)
def ambiente(tmp_path, monkeypatch):
    community_store.init(tmp_path)
    vc.init(tmp_path)
    monkeypatch.setenv("ABM_VOXCPM_CATALOG_DIR", FIXTURE)
    voxcpm_catalog.invalidate_cache()
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: False)
    monkeypatch.setattr(payment, "_DATA_DIR", tmp_path)
    monkeypatch.setattr(payment, "_PAID_OPT_DONE_FILE", tmp_path / "_paid_opt_done.json")
    monkeypatch.setattr(payment, "_PAID_JOBS_DONE_FILE", tmp_path / "_paid_jobs_done.json")
    monkeypatch.setattr(payment, "_paid_opt_done", set())
    monkeypatch.setattr(payment, "_paid_jobs_done", [])
    monkeypatch.setattr(payment, "VOUCHER_BONUS_PERCENT", 10)
    # niente ffmpeg nei test: il "wav" e' il pcm rinominato
    monkeypatch.setattr(vcd, "pcm_to_wav48", lambda p, w: shutil.move(p, w))
    eventi = []
    vcd.configure(notifier=lambda ev, rec, **extra: eventi.append((ev, rec["id"], extra)))
    yield eventi
    vcd.configure(notifier=None)
    voxcpm_catalog.invalidate_cache()


def _file(tmp_path, name, content=b"RIFF-finto"):
    p = tmp_path / name
    p.write_bytes(content)
    return str(p)


def voce_pagata(tmp_path, cid="cid-uno", price=0.0, token="", email="u@example.com"):
    rec = vc.create_draft(cid, lang="it", locale="it-IT", gender="f", prompt_text=PROMPT,
                          sample_wav=_file(tmp_path, f"{cid}-s.wav"),
                          original_path=_file(tmp_path, f"{cid}-o.webm", b"webm"),
                          original_ext="webm", metrics={"duration": 16.4}, ui_lang="it")
    out, _ = vc.commit(rec["id"], cid, email=email, extra_id="memory", extra_text="Frase extra.",
                       common_text="Frase comune.", payment_token=token, price_eur=price)
    return out


class WorkerFinto:
    """Doppio di voxcpm_tts.synthesize_chapter: un copione di esiti per chiamata."""

    def __init__(self, *esiti):
        self.esiti = list(esiti)
        self.chiamate = []

    def __call__(self, chunks, voice_id, dest_path, **kw):
        self.chiamate.append((list(chunks), voice_id, kw.get("key", "")))
        e = self.esiti.pop(0) if self.esiti else "ok"
        if isinstance(e, Exception):
            raise e
        with open(dest_path, "wb") as f:
            f.write(b"\x01\x02" * 100)
        return {"bytes": 200}


def test_generate_demos_produce_i_due_file_con_due_job_da_un_chunk(tmp_path, monkeypatch):
    rec = voce_pagata(tmp_path)
    w = WorkerFinto()
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", w)
    esito, _ = vcd.generate_demos(rec["id"], sleep=lambda s: None)
    assert esito == "ok"
    d = vc.voice_dir(rec["token"])
    assert sorted(f for f in os.listdir(d) if f.startswith("demo")) == ["demo_common.wav", "demo_extra.wav"]
    assert [c[0] for c in w.chiamate] == [["Frase comune."], ["Frase extra."]]
    assert all(c[1] == vc.voice_id_of(rec) and c[2] == "" for c in w.chiamate)
    assert vc.get(rec["id"])["demo"]["runpod_job_id"] is None


def test_motore_delle_demo_nel_record(tmp_path):
    rec = voce_pagata(tmp_path)
    assert rec["demo"]["engine"] == "voxcpm" and vc.demo_engine(rec) == "voxcpm"
    # Voci nate prima del campo: VoxCPM.
    assert vc.demo_engine({"demo": {"common_text": "x"}}) == "voxcpm"
    assert vc.demo_engine({"demo": {"engine": "boh"}}) == "voxcpm"
    bozza = vc.create_draft("cid-due", lang="it", locale="it-IT", gender="f", prompt_text=PROMPT,
                            sample_wav=_file(tmp_path, "d-s.wav"),
                            original_path=_file(tmp_path, "d-o.webm", b"webm"),
                            original_ext="webm", metrics={}, ui_lang="it")
    with pytest.raises(ValueError):
        vc.commit(bozza["id"], "cid-due", email="d@example.com", extra_id="m", extra_text="e",
                  common_text="c", payment_token="", price_eur=0.0, demo_engine="gemini")
    out, _ = vc.commit(bozza["id"], "cid-due", email="d@example.com", extra_id="m",
                       extra_text="e", common_text="c", payment_token="", price_eur=0.0,
                       demo_engine="fish")
    assert vc.demo_engine(out) == "fish"


class StudioFinto:
    """Doppio di fish_tts.synthesize: un copione di esiti per chiamata."""

    def __init__(self, *esiti):
        self.esiti = list(esiti)
        self.chiamate = []

    def __call__(self, text, voice_id, output_path, **kw):
        self.chiamate.append((text, voice_id, kw.get("max_attempts")))
        e = self.esiti.pop(0) if self.esiti else "ok"
        if isinstance(e, Exception):
            raise e
        with open(output_path, "wb") as f:
            f.write(b"\x01\x02" * 100)
        return {"success": True, "billable_chars": len(text),
                "usage": {"s3-pro": {"calls": 1, "chars": len(text), "bytes": len(text),
                                     "cost_usd": len(text) * 15.0 / 1e6}}}


def _voce_dello_studio(tmp_path):
    bozza = vc.create_draft("cid-st", lang="it", locale="it-IT", gender="f", prompt_text=PROMPT,
                            sample_wav=_file(tmp_path, "st-s.wav"),
                            original_path=_file(tmp_path, "st-o.webm", b"webm"),
                            original_ext="webm", metrics={}, ui_lang="it")
    out, _ = vc.commit(bozza["id"], "cid-st", email="st@example.com", extra_id="memory",
                       extra_text="Frase extra.", common_text="Frase comune.", payment_token="",
                       price_eur=0.0, demo_engine="fish")
    return out


def test_demo_della_voce_nata_nello_studio_le_genera_lo_studio(tmp_path, monkeypatch):
    rec = _voce_dello_studio(tmp_path)
    studio = StudioFinto()
    monkeypatch.setattr(vcd.fish_tts, "synthesize", studio)
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter",
                        lambda *a, **k: pytest.fail("VoxCPM non deve generare queste demo"))
    rate = []
    monkeypatch.setattr(vcd, "pcm_to_wav", lambda p, w, sr: (rate.append(sr), shutil.move(p, w)))
    esito, _ = vcd.generate_demos(rec["id"], sleep=lambda s: None)
    assert esito == "ok"
    vid = "fish:mine:" + rec["token"]
    assert studio.chiamate == [("Frase comune.", vid, 1), ("Frase extra.", vid, 1)]
    assert rate == [vcd.fish_tts.SAMPLE_RATE] * 2
    d = vc.voice_dir(rec["token"])
    assert all(os.path.exists(os.path.join(d, n)) for n in vc.DEMO_NAMES)
    costo = vc.get(rec["id"])["demo_cost"]
    assert costo["jobs"] == 2 and costo["gpu_seconds"] == 0
    assert costo["usd"] == pytest.approx(len("Frase comune.Frase extra.") * 15.0 / 1e6)


def test_studio_fuori_servizio_demo_fallita_senza_ritentare(tmp_path, monkeypatch):
    rec = _voce_dello_studio(tmp_path)
    studio = StudioFinto(vcd.fish_tts.FishQuotaExhausted("quota del giorno finita"))
    monkeypatch.setattr(vcd.fish_tts, "synthesize", studio)
    esito, errore = vcd.generate_demos(rec["id"], sleep=lambda s: None)
    assert esito == "failed" and "FishQuotaExhausted" in errore
    assert len(studio.chiamate) == 1


def test_studio_che_rifiuta_il_campione_lo_rende_inutilizzabile(tmp_path, monkeypatch):
    rec = _voce_dello_studio(tmp_path)
    monkeypatch.setattr(vcd.fish_tts, "synthesize",
                        StudioFinto(vcd.fish_tts.FishFatalError("rifiutato")))
    esito, _ = vcd.generate_demos(rec["id"], sleep=lambda s: None)
    assert esito == "unusable"


def test_studio_errore_transitorio_ritenta(tmp_path, monkeypatch):
    rec = _voce_dello_studio(tmp_path)
    studio = StudioFinto(RuntimeError("rete"))
    monkeypatch.setattr(vcd.fish_tts, "synthesize", studio)
    monkeypatch.setattr(vcd, "pcm_to_wav", lambda p, w, sr: shutil.move(p, w))
    esito, _ = vcd.generate_demos(rec["id"], sleep=lambda s: None)
    assert esito == "ok" and len(studio.chiamate) == 3


# ---------------------------------------------------------------------------
# clip VoxCPM delle voci nate nello studio (fast e batch, in background)
# ---------------------------------------------------------------------------
def _approvata_dallo_studio(tmp_path, monkeypatch):
    """Voce dello studio approvata; l'avvio delle clip VoxCPM e' registrato,
    non eseguito. Ritorna (record, avvii, start_vox_demos vero)."""
    rec = _voce_dello_studio(tmp_path)
    vc.transition(rec["id"], "demos_generating")
    vc.transition(rec["id"], "demos_ready")
    d = vc.voice_dir(rec["token"])
    os.makedirs(d, exist_ok=True)
    for n in vc.DEMO_NAMES:
        with open(os.path.join(d, n), "wb") as f:
            f.write(b"STUDIO")
    vero = vcd.start_vox_demos
    avvii = []
    monkeypatch.setattr(vcd, "start_vox_demos", lambda cid, **kw: avvii.append(cid))
    out = vcd.approve(rec["id"], "cid-st")
    monkeypatch.setattr(vcd, "start_vox_demos", vero)
    return out, avvii, vero


def test_approvare_una_voce_dello_studio_avvia_le_clip_voxcpm(tmp_path, monkeypatch):
    rec, avvii, _ = _approvata_dallo_studio(tmp_path, monkeypatch)
    assert rec["state"] == "ready" and avvii == [rec["id"]]
    assert vc.vox_demo_state(rec) == "pending"
    # Finche' VoxCPM non ha le sue clip la voce e' del solo studio.
    assert vc.fast_ready(rec) is False and vc.fast_demo_urls(rec) is None
    tok = rec["token"]
    assert vc.check_use("voxcpm:mine:" + tok, "cid-st", "it") == "voice_not_ready"
    assert vc.check_use("voxcpm:batch:mine:" + tok, "cid-st", "it") == "voice_not_ready"
    assert vc.check_use("fish:mine:" + tok, "cid-st", "it") == ""
    # Le prove dell'approvazione restano quelle dello studio.
    assert vc.demo_urls(rec)["common"].endswith("/demo/common")


def test_approvare_una_voce_voxcpm_non_genera_altre_clip(tmp_path, monkeypatch):
    rec = voce_pagata(tmp_path)
    vc.transition(rec["id"], "demos_generating")
    vc.transition(rec["id"], "demos_ready")
    avvii = []
    monkeypatch.setattr(vcd, "start_vox_demos", lambda cid, **kw: avvii.append(cid))
    out = vcd.approve(rec["id"], "cid-uno")
    assert avvii == [] and "vox_demo" not in out
    assert vc.fast_ready(out) and vc.vox_demo_state(out) == ""
    assert vc.fast_demo_urls(out) == vc.demo_urls(out)
    assert vcd.start_vox_demos(rec["id"], background=False) is None


def test_clip_voxcpm_pronte_aprono_fast_e_batch(tmp_path, monkeypatch):
    rec, _, vero = _approvata_dallo_studio(tmp_path, monkeypatch)
    w = WorkerFinto()
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", w)
    out = vero(rec["id"], background=False)
    vid = "voxcpm:mine:" + rec["token"]
    assert [(c, v) for c, v, _k in w.chiamate] == [(["Frase comune."], vid), (["Frase extra."], vid)]
    d = vc.voice_dir(rec["token"])
    assert all(os.path.exists(os.path.join(d, n)) for n in vc.VOX_DEMO_NAMES)
    # Le prove dello studio non si toccano.
    assert all(open(os.path.join(d, n), "rb").read() == b"STUDIO" for n in vc.DEMO_NAMES)
    assert vc.vox_demo_state(out) == "ready" and vc.fast_ready(out)
    assert vc.fast_demo_urls(out) == {"common": f"/api/voice_clone/{rec['id']}/demo/vox_common",
                                      "extra": f"/api/voice_clone/{rec['id']}/demo/vox_extra"}
    assert vc.check_use("voxcpm:mine:" + rec["token"], "cid-st", "it") == ""
    assert vc.reference_demo_name(out) == "demo_vox_common.wav"
    assert set(vc.VOX_DEMO_NAMES) <= set(vc._files_to_replicate(out))
    mio = vc.mine("cid-st")[0]
    assert mio["fast_ready"] is True and mio["fast_demo_urls"]["extra"].endswith("/vox_extra")
    # Gia' pronte: un nuovo avvio non fa nulla.
    assert vero(rec["id"], background=False) is None


def test_clip_voxcpm_fallite_si_ritentano_con_attesa_crescente(tmp_path, monkeypatch):
    rec, _, vero = _approvata_dallo_studio(tmp_path, monkeypatch)
    monkeypatch.setattr(vc, "demo_retries", lambda: 1)
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", WorkerFinto(RuntimeError("worker giu'")))
    out = vero(rec["id"], background=False)
    vd = out["vox_demo"]
    assert vd["state"] == "failed" and vd["tries"] == 1 and "worker giu'" in vd["last_error"]
    assert not vc.fast_ready(out) and "fast_demo_urls" not in vc.mine("cid-st")[0]
    t = vd["at"]
    assert not vc.vox_demo_due(out, now=t + 3599) and vc.vox_demo_due(out, now=t + 3600)
    out = vc.store().update(rec["id"], {"vox_demo": dict(vd, tries=3)})
    assert not vc.vox_demo_due(out, now=t + 4 * 3600 - 1) and vc.vox_demo_due(out, now=t + 4 * 3600)
    out = vc.store().update(rec["id"], {"vox_demo": dict(vd, tries=9)})
    assert vc.vox_demo_due(out, now=t + vc.VOX_DEMO_RETRY_MAX_SEC)
    out = vc.store().update(rec["id"], {"vox_demo": dict(vd, tries=vc.VOX_DEMO_MAX_TRIES)})
    assert not vc.vox_demo_due(out, now=t + 30 * 86400)


def test_campione_rifiutato_da_voxcpm_resta_del_solo_studio(tmp_path, monkeypatch):
    rec, _, vero = _approvata_dallo_studio(tmp_path, monkeypatch)
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter",
                        WorkerFinto(voxcpm_tts.VoxcpmJobError("prompt audio non valido")))
    out = vero(rec["id"], background=False)
    assert vc.vox_demo_state(out) == "unusable" and not vc.fast_ready(out)
    assert not vc.vox_demo_due(out, now=out["vox_demo"]["at"] + 30 * 86400)
    assert vero(rec["id"], background=False) is None


def test_voce_eliminata_mentre_voxcpm_genera_le_clip(tmp_path, monkeypatch):
    rec, _, vero = _approvata_dallo_studio(tmp_path, monkeypatch)

    def worker(chunks, voice_id, dest_path, **kw):
        vc.transition(rec["id"], "deleted")
        with open(dest_path, "wb") as f:
            f.write(b"\x01")
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", worker)
    vero(rec["id"], background=False)
    assert not os.path.exists(vc.voice_dir(rec["token"]))
    assert vc.set_vox_demo(rec["id"], "ready") is None


def test_stati_delle_clip_voxcpm(tmp_path, monkeypatch):
    rec, _, _ = _approvata_dallo_studio(tmp_path, monkeypatch)
    with pytest.raises(ValueError):
        vc.set_vox_demo(rec["id"], "boh")
    # Mai partite (at assente) o ferme in volo da un'ora: si rilanciano.
    assert vc.vox_demo_due(dict(rec, vox_demo={"state": "pending"}))
    st = vc.set_vox_demo(rec["id"], "generating", now=1_000_000)
    assert not vc.vox_demo_due(st, now=1_000_000 + 3599)
    assert vc.vox_demo_due(st, now=1_000_000 + vc.STALE_INFLIGHT_SEC)
    assert vc.demo_file("vox_common") == "demo_vox_common.wav"
    assert vc.demo_file("common") == "demo_common.wav" and vc.demo_file("../sample") is None
    # Finche' VoxCPM non c'e', la pagina di gestione fa sentire la prova dello studio.
    assert vc.reference_demo_name(st) == "demo_common.wav"
    assert not set(vc.VOX_DEMO_NAMES) & set(vc._files_to_replicate(st))
    altra = voce_pagata(tmp_path)
    assert vc.set_vox_demo(altra["id"], "ready") is None       # non e' dello studio


def test_recover_e_sweep_rilanciano_le_clip_voxcpm(tmp_path, monkeypatch):
    rec, _, _ = _approvata_dallo_studio(tmp_path, monkeypatch)
    avvii = []
    monkeypatch.setattr(vcd, "start_vox_demos", lambda cid, **kw: avvii.append(("vox", cid)))
    monkeypatch.setattr(vcd, "start_demos", lambda cid, **kw: avvii.append(("demo", cid)))
    monkeypatch.setattr(vc, "reconcile_orphan_captures", lambda now=None: 0)
    assert vcd.recover() == 1 and avvii == [("vox", rec["id"])]
    # Fallite: al boot no, le riprende lo sweep passata l'attesa.
    st = vc.set_vox_demo(rec["id"], "failed", "x", now=1_000_000)
    avvii.clear()
    assert vcd.recover() == 0
    rilanci = []
    monkeypatch.setitem(vc._hooks, "relaunch_vox", rilanci.append)
    out = {"relaunched": 0, "warned": 0, "expired": 0}
    vc._sweep_one(st, 1_000_000 + 1800, out)
    assert rilanci == []
    vc._sweep_one(st, 1_000_000 + 3600, out)
    assert rilanci == [rec["id"]] and out["relaunched"] == 1


def test_generate_demos_salta_le_demo_gia_presenti(tmp_path, monkeypatch):
    rec = voce_pagata(tmp_path)
    open(os.path.join(vc.voice_dir(rec["token"]), "demo_common.wav"), "wb").write(b"x")
    w = WorkerFinto()
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", w)
    assert vcd.generate_demos(rec["id"], sleep=lambda s: None)[0] == "ok"
    assert [c[0] for c in w.chiamate] == [["Frase extra."]]


def test_generate_demos_ritenta_e_poi_fallisce(tmp_path, monkeypatch):
    monkeypatch.setenv("ABM_VOICE_CLONE_DEMO_RETRIES", "2")
    rec = voce_pagata(tmp_path)
    w = WorkerFinto(voxcpm_tts.VoxcpmJobError("boom 1"), voxcpm_tts.VoxcpmJobError("boom 2"))
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", w)
    pause = []
    esito, dettaglio = vcd.generate_demos(rec["id"], sleep=pause.append)
    assert esito == "failed" and "boom 2" in dettaglio
    assert len(w.chiamate) == 2 and pause == [1]


def test_generate_demos_riconosce_il_campione_inutilizzabile(tmp_path, monkeypatch):
    rec = voce_pagata(tmp_path)
    w = WorkerFinto(voxcpm_tts.VoxcpmJobError("prompt audio rejected by worker"))
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", w)
    assert vcd.generate_demos(rec["id"], sleep=lambda s: None)[0] == "unusable"
    assert len(w.chiamate) == 1


def test_start_demos_inline_porta_a_demos_ready_e_notifica(tmp_path, monkeypatch, ambiente):
    rec = voce_pagata(tmp_path)
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", WorkerFinto())
    out = vcd.start_demos(rec["id"], background=False)
    assert out["state"] == "demos_ready" and out.get("demos_ready_at")
    assert ambiente[-1][0] == "demos_ready"


def test_start_demos_fallito_va_in_demo_failed(tmp_path, monkeypatch, ambiente):
    monkeypatch.setenv("ABM_VOICE_CLONE_DEMO_RETRIES", "1")
    rec = voce_pagata(tmp_path)
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", WorkerFinto(voxcpm_tts.VoxcpmJobError("giu")))
    out = vcd.start_demos(rec["id"], background=False)
    assert out["state"] == "demo_failed"
    assert out["demo"]["fail_count"] == 1 and out["demo"]["failed_at"]
    assert "giu" in out["demo"]["last_error"]
    assert ambiente[-1][0] == "demo_failed"
    # retry: torna a generare
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", WorkerFinto())
    out = vcd.retry(rec["id"], "cid-uno", background=False)
    assert out["state"] == "demos_ready"


def test_campione_inutilizzabile_rimborsa_subito_con_bonus(tmp_path, monkeypatch, ambiente):
    code, _ = payment._create_voucher("u@x.it", 5.0, kind="test", note="t")
    rec = voce_pagata(tmp_path, price=5.0, token=code)
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter",
                        WorkerFinto(voxcpm_tts.VoxcpmJobError("campione non utilizzabile")))
    out = vcd.start_demos(rec["id"], background=False)
    assert out["state"] == "refunded" and out["refund"]["reason"] == "sample_unusable"
    assert payment._voucher_remaining(payment._vouchers[code]) == pytest.approx(5.5, abs=0.01)
    assert ambiente[-1][0] == "refunded" and ambiente[-1][2]["reason"] == "sample_unusable"
    assert not os.path.isdir(vc.voice_dir(rec["token"]))


def test_approve_carica_su_r2_e_pulisce_i_tentativi(tmp_path, monkeypatch):
    rec = voce_pagata(tmp_path)
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", WorkerFinto())
    vcd.start_demos(rec["id"], background=False)
    d = vc.voice_dir(rec["token"])
    open(os.path.join(d, "demo_try_0_common.wav"), "wb").write(b"x")
    caricati = []
    monkeypatch.setattr(vc, "upload_to_r2", lambda r, name: caricati.append(name) or True)
    with pytest.raises(PermissionError):
        vcd.approve(rec["id"], "cid-estraneo")
    out = vcd.approve(rec["id"], "cid-uno", now=5_000_000)
    assert out["state"] == "ready" and out["ready_at"] == 5_000_000
    assert out["expires_at"] == 5_000_000 + vc.retention_sec()
    assert out["last_used_at"] == 5_000_000
    assert sorted(caricati) == ["demo_common.wav", "demo_extra.wav", "original.webm", "sample.wav"]
    assert not [f for f in os.listdir(d) if f.startswith("demo_try_")]
    with pytest.raises(vc.BadTransition):
        vcd.approve(rec["id"], "cid-uno")


def test_la_rigenerazione_e_sparita(tmp_path, monkeypatch):
    """Tolta la rigenerazione delle prove: il modulo non deve piu' esporla ne'
    portarsi dietro l'eccezione che ne governava il tetto."""
    assert not hasattr(vcd, "regenerate")
    assert not hasattr(vcd, "RegenExhausted")


def test_reject_paypal_emette_voucher_senza_bonus_e_notifica(tmp_path, monkeypatch, ambiente):
    import time
    payment._payments["VCORD9"] = {"order_id": "VCORD9", "amount_eur": 5.0, "email": "u@example.com",
                                  "captured_at": time.time(), "used": False}
    try:
        rec = voce_pagata(tmp_path, price=5.0, token="VCORD9")
        monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", WorkerFinto())
        vcd.start_demos(rec["id"], background=False)
        out = vcd.reject(rec["id"], "cid-uno")
        assert out["state"] == "refunded" and out["refund"]["reason"] == "user_rejected"
        ev, _, extra = ambiente[-1]
        assert ev == "refunded" and extra["method"] == "paypal"
        assert extra["voucher_code"] in payment._vouchers
        assert payment._vouchers[extra["voucher_code"]]["amount_eur"] == pytest.approx(5.0)
        assert payment.has_refund_for_job("vc:" + rec["id"])
        # idempotente
        again = vcd.refund(rec["id"], "user_rejected")
        assert again["state"] == "refunded"
        assert sum(1 for v in payment._vouchers.values() if v.get("origin_job_id") == "vc:" + rec["id"]) == 1
    finally:
        payment._payments.pop("VCORD9", None)


def test_reject_solo_da_demos_ready_o_demo_failed(tmp_path):
    rec = voce_pagata(tmp_path)
    with pytest.raises(vc.BadTransition):
        vcd.reject(rec["id"], "cid-uno")


def test_recover_rilancia_le_generazioni_interrotte(tmp_path, monkeypatch):
    rec = voce_pagata(tmp_path)
    vc.transition(rec["id"], "demos_generating")
    altro = voce_pagata(tmp_path, cid="cid-due", email="b@example.com")   # resta `paid`
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", WorkerFinto())
    lanciati = []
    monkeypatch.setattr(vcd, "start_demos", lambda cid, **kw: lanciati.append(cid))
    assert vcd.recover() == 2
    assert sorted(lanciati) == sorted([rec["id"], altro["id"]])


def test_run_eccezione_dopo_generate_demos_porta_a_demo_failed(tmp_path, monkeypatch, ambiente):
    """I1: un'eccezione nel blocco dopo generate_demos (scrittura record,
    notify, ecc.) non deve lasciare il record bloccato in demos_generating:
    il fallback lo porta a demo_failed."""
    rec = voce_pagata(tmp_path)
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", WorkerFinto())
    orig_transition = vc.transition

    def transition_fallace(clone_id, new_state, *a, **kw):
        if new_state == "demos_ready":
            raise RuntimeError("scrittura record fallita")
        return orig_transition(clone_id, new_state, *a, **kw)

    monkeypatch.setattr(vc, "transition", transition_fallace)
    out = vcd.start_demos(rec["id"], background=False)
    assert out["state"] == "demo_failed"
    assert out["demo"]["fail_count"] == 1 and out["demo"]["failed_at"]
    assert out["demo"]["last_error"] == "RuntimeError"
    assert ambiente[-1][0] == "demo_failed"


def test_run_pulisce_i_file_se_la_voce_diventa_terminale_durante_la_generazione(
        tmp_path, monkeypatch, ambiente):
    """I2: se, mentre il thread di demo genera, un altro attore porta la voce
    a uno stato terminale (rimborso/cancellazione concorrente), i file
    scritti dopo quel momento non devono restare orfani su disco."""
    rec = voce_pagata(tmp_path)
    vc.transition(rec["id"], "demos_generating")
    d = vc.voice_dir(rec["token"])

    def generate_finto(clone_id, sleep=None):
        # simula un refund concorrente mentre il thread genera
        vc.transition(clone_id, "refunded",
                      {"refund": {"reason": "concurrent", "method": "free",
                                  "amount_eur": 0, "at": 0}})
        # file scritto DOPO la pulizia del refund concorrente: orfano se
        # nessuno lo ripulisce
        os.makedirs(d, exist_ok=True)
        open(os.path.join(d, "demo_common.wav"), "wb").write(b"tardivo")
        return "ok", ""

    monkeypatch.setattr(vcd, "generate_demos", generate_finto)
    vcd._run(rec["id"])
    assert not os.path.isdir(d) or not os.listdir(d)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg assente")
def test_pcm_to_wav48_reale(tmp_path, monkeypatch):
    monkeypatch.undo()
    import importlib
    importlib.reload(vcd)
    pcm = tmp_path / "a.pcm"
    pcm.write_bytes(b"\x00\x00" * 48000)
    wav = tmp_path / "a.wav"
    vcd.pcm_to_wav48(str(pcm), str(wav))
    assert wav.exists() and wav.read_bytes()[:4] == b"RIFF" and not pcm.exists()
