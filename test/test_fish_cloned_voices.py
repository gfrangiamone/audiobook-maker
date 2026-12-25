"""Voci campionate lette dal modello studio (Fish S3): id `fish:mine:<token>`,
stesso record e stesso campione delle voci campionate di VoxCPM, dietro
l'interruttore ABM_FISH_CLONES; autorizzazioni, anteprima, metadati e audit
non lasciano mai uscire il token."""
import os
import shutil

import pytest

import audiobook_app
import community_store
import fish_tts
import gemini_transport as gt
import generation_engine as ge
import recovery
import storage_backend
import voice_clone as vc
import voice_utils as vu
import voxcpm_catalog

from test.spa_js import spa_js

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "voxcpm_catalog")
SR = fish_tts.SAMPLE_RATE
TOK = "a" * 32


def _cat_rec():
    return {"id": "voxcpm:v2:it-IT/Alessia", "name": "Alessia", "locale": "it-IT", "lang": "it",
            "gender": "Female", "persona": "calda", "role": "narratrice",
            "transcript": "Testo del campione.", "corpus": "gemini-voice-design", "demos": [],
            "sample_rel": "it-IT/Alessia.wav"}


@pytest.fixture(autouse=True)
def ambiente(tmp_path, monkeypatch):
    """Studio acceso con le voci campionate, store delle voci in tmp_path,
    nessuna replica R2, nessun limite al minuto, catalogo di una voce."""
    monkeypatch.setenv("ABM_VOXCPM_CATALOG_DIR", FIXTURE)
    monkeypatch.setenv("ABM_OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv("ABM_S3PRO_ENABLE", "1")
    monkeypatch.setenv("ABM_FISH_CLONES", "1")
    monkeypatch.setenv("ABM_FISH_RPM", "0")
    monkeypatch.setenv("ABM_DATA_DIR", str(tmp_path / "data"))
    for name in ("ABM_FISH_BACKEND", "ABM_FISH_API_KEY", "ABM_FISH_RATE_EUR_PER_MCHAR",
                 "ABM_VOICE_CLONE_ENABLED", "ABM_FISH_PREVIEW_CAP"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(fish_tts, "voices", lambda: [_cat_rec()])
    voxcpm_catalog.invalidate_cache()
    community_store.init(tmp_path)
    vc.init(tmp_path)
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: False)
    fish_tts._reset_for_test()
    audiobook_app._invalidate_voices_cache()
    yield
    fish_tts._reset_for_test()
    audiobook_app._invalidate_voices_cache()
    voxcpm_catalog.invalidate_cache()


def _ready(tmp_path, cid="cid-uno"):
    import voice_clone_prompts
    s = tmp_path / f"{cid}-s.wav"
    s.write_bytes(b"RIFF")
    o = tmp_path / f"{cid}-o.webm"
    o.write_bytes(b"x")
    rec = vc.create_draft(cid, lang="it", locale="it-IT", gender="m",
                          prompt_text=voice_clone_prompts.prompt_for("it", "m"), sample_wav=str(s),
                          original_path=str(o), original_ext="webm", metrics={}, ui_lang="it")
    rec, _ = vc.commit(rec["id"], cid, email=cid + "@x.it", extra_id="m", extra_text="e",
                       common_text="c", payment_token="", price_eur=0.0)
    for st in ("demos_generating", "demos_ready", "ready"):
        rec = vc.transition(rec["id"], st)
    return rec


def _studio_id(rec):
    return vu.FISH_MINE_PREFIX + rec["token"]


# --- id ----------------------------------------------------------------------------

def test_lo_studio_ha_la_sua_forma_della_voce_campionata():
    vid = "fish:mine:" + TOK
    assert vu.is_cloned_voice(vid) and vu.engine_for_voice(vid) == "fish"
    assert vu.clone_token(vid) == TOK
    assert vu.clone_token("fish:mine:xyz") is None
    assert vu.clone_token("fish:mine:xyz", strict=False) == "xyz"
    assert vu.cloned_voice_kind(vid) == "fish:mine"
    assert vu.cloned_voice_kind("voxcpm:batch:mine:" + TOK) == "voxcpm:mine"
    assert vu.voice_for_log(vid) == vu.CLONED_VOICE_LOG_LABEL
    assert not vu.is_cloned_voice("fish:s3pro:it-IT/Alessia")


def test_store_e_autorizzazioni_valgono_anche_per_lo_studio(tmp_path):
    rec = _ready(tmp_path)
    vid = _studio_id(rec)
    assert vc.token_of(vid) == rec["token"] and vc.clone_id_of(vid) == rec["id"]
    assert vc.check_use(vid, "cid-uno", "it", "it-IT") == ""
    assert vc.check_use(vid, "cid-due", "it") == "voice_not_authorized"
    assert vc.check_use(vid, "cid-uno", "en") == "voice_lang_mismatch"


# --- motore ------------------------------------------------------------------------

def test_interruttore_delle_voci_campionate(monkeypatch):
    assert fish_tts.clones_offered()
    monkeypatch.setenv("ABM_VOICE_CLONE_ENABLED", "0")
    assert not fish_tts.clones_offered()
    monkeypatch.delenv("ABM_VOICE_CLONE_ENABLED")
    monkeypatch.delenv("ABM_FISH_CLONES")
    assert not fish_tts.clones_enabled() and not fish_tts.clones_offered()
    monkeypatch.setenv("ABM_FISH_CLONES", "1")
    monkeypatch.delenv("ABM_S3PRO_ENABLE")
    assert not fish_tts.clones_offered()


def test_sintesi_col_campione_la_frase_e_la_velocita_del_proprietario(tmp_path, monkeypatch):
    rec = _ready(tmp_path)
    vc.store().update(rec["id"], {"speed": 1.1})
    letti = []
    monkeypatch.setattr(fish_tts, "_encode_reference", lambda path, codec="flac": (letti.append(path), ("QUJD", codec))[1])
    seen = []

    def _call(**kw):
        seen.append(kw)
        return {"pcm": b"\x00\x00" * SR, "sample_rate": SR}

    monkeypatch.setattr(gt, "openrouter_call", _call)
    tempo = []
    monkeypatch.setattr(fish_tts.ffmpeg_tools, "pcm_apply_tempo", lambda path, factor, rate, **kw: tempo.append(factor))
    out = tmp_path / "c.pcm"
    res = fish_tts.synthesize("Ciao a tutti.", _studio_id(rec), str(out), rate="+10%")
    assert res["success"] and res["voice_name"] == fish_tts.CLONE_VOICE_NAME
    # Il campione e' quello della voce (lo stesso letto da VoxCPM)...
    assert letti and os.path.samefile(letti[0], vc.resolve(_studio_id(rec))["wav_path"])
    extra = seen[0]["extra"]
    # ...la trascrizione e' la frase guidata letta dall'utente...
    assert extra["input_references"][1] == {"type": "text", "text": rec["prompt_text"]}
    # ...e la velocita' del proprietario si somma a quella del libro (sul PCM:
    # il modello gratuito non la accetta nella richiesta).
    assert "speed" not in extra and tempo == [pytest.approx(1.1 * 1.1)]
    assert TOK not in str(res)


def test_voce_campionata_spenta_o_sparita_e_non_disponibile(tmp_path, monkeypatch):
    rec = _ready(tmp_path)
    monkeypatch.setattr(gt, "openrouter_call", lambda **kw: pytest.fail("nessuna chiamata"))
    monkeypatch.delenv("ABM_FISH_CLONES")
    with pytest.raises(fish_tts.FishUnavailable):
        fish_tts.synthesize("Ciao.", _studio_id(rec), str(tmp_path / "c.pcm"))
    monkeypatch.setenv("ABM_FISH_CLONES", "1")
    vc.transition(rec["id"], "expired")
    with pytest.raises(fish_tts.FishUnavailable):
        fish_tts.synthesize("Ciao.", _studio_id(rec), str(tmp_path / "c.pcm"))


# --- route -------------------------------------------------------------------------

@pytest.fixture
def lavoro(tmp_path, monkeypatch):
    """Job analizzato senza proprietario, anteprime in tmp_path."""
    from epub_to_tts import BookInfo, Chapter
    monkeypatch.setattr(audiobook_app, "UPLOAD_DIR", tmp_path)
    audiobook_app.app.config["TESTING"] = True
    testo = "Era una notte buia e tempestosa. " * 30
    ch = Chapter(index=0, title="Cap0", text=testo)
    info = BookInfo(title="T", author="A", language="it", chapters=[ch],
                    total_words=ch.word_count, total_chars=ch.char_count,
                    estimated_duration_minutes=1.0)
    monkeypatch.setitem(audiobook_app.jobs, "fish-clone-1",
                        {"info": info, "status": "analyzed", "preview_text": testo})
    return "fish-clone-1"


def _client(cid):
    c = audiobook_app.app.test_client()
    c.set_cookie(audiobook_app._CLIENT_COOKIE_NAME, cid)
    return c


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg non disponibile")
def test_anteprima_solo_sul_dispositivo_autorizzato(tmp_path, monkeypatch, lavoro):
    rec = _ready(tmp_path)
    vid = _studio_id(rec)
    voci = []

    def _fake(text, voice_id, output_path, **kw):
        voci.append(voice_id)
        with open(output_path, "wb") as fh:
            fh.write(b"\x00\x00" * (SR // 5))
        return {"success": True, "sample_rate": SR}

    monkeypatch.setattr(fish_tts, "synthesize", _fake)
    url = f"/api/preview_audio/{lavoro}"
    # Nell'URL l'id `vc_...` (il token finirebbe nei log di accesso).
    per_id = {"voice": "fish:mine", "clone": rec["id"]}
    for q in (per_id, {"voice": vid}):
        r = _client("cid-due").get(url, query_string=q)
        assert r.status_code == 403 and r.get_json()["error"] == "voice_not_authorized"
    r = _client("cid-due").get(url, query_string={"voice": "fish:mine", "clone": "vc_inesistente"})
    assert r.status_code == 403
    assert voci == []
    r = _client("cid-uno").get(url, query_string=per_id)
    assert r.status_code == 200 and r.mimetype == "audio/mpeg" and voci == [vid]


def test_id_della_voce_dal_clone_id(tmp_path):
    rec = _ready(tmp_path)
    assert vc.voice_id_for_clone(rec["id"], "cid-uno", vu.FISH_MINE_PREFIX) == _studio_id(rec)
    assert vc.voice_id_for_clone(rec["id"], "cid-due", vu.FISH_MINE_PREFIX) == ""
    assert vc.voice_id_for_clone("", "cid-uno", vu.FISH_MINE_PREFIX) == ""
    vc.transition(rec["id"], "expired")
    assert vc.voice_id_for_clone(rec["id"], "cid-uno", vu.FISH_MINE_PREFIX) == ""


def test_anteprima_e_generazione_rifiutate_con_le_voci_spente(tmp_path, monkeypatch, lavoro):
    rec = _ready(tmp_path)
    vid = _studio_id(rec)
    monkeypatch.delenv("ABM_FISH_CLONES")
    r = _client("cid-uno").get(f"/api/preview_audio/{lavoro}", query_string={"voice": vid})
    assert r.status_code == 400 and r.get_json()["error"] == "fish_clones_disabled"
    r = _client("cid-uno").post("/api/generate", json={"job_id": lavoro, "voice": vid, "lang": "it",
                                                       "output_format": "mp3", "rate": "+0%"})
    assert r.status_code == 400 and r.get_json()["error"] == "fish_clones_disabled"


def test_generazione_rifiuta_il_dispositivo_non_autorizzato(tmp_path, lavoro):
    rec = _ready(tmp_path)
    r = _client("cid-due").post("/api/generate", json={"job_id": lavoro, "voice": _studio_id(rec),
                                                       "lang": "it", "output_format": "mp3",
                                                       "rate": "+0%"})
    assert r.status_code == 403 and r.get_json()["error_code"] == "voice_not_authorized"


def test_generazione_accettata_sul_dispositivo_della_voce(tmp_path, monkeypatch, lavoro):
    rec = _ready(tmp_path)
    vc.store().update(rec["id"], {"last_used_at": 1, "expires_at": 2})
    with audiobook_app._jobs_lock:
        audiobook_app.jobs[lavoro]["client_id"] = "cid-uno"
        audiobook_app.jobs[lavoro]["created"] = 0
    avviati = []
    monkeypatch.setattr(audiobook_app.threading, "Thread",
                        lambda *a, **k: type("T", (), {"start": lambda self: avviati.append(k.get("args"))})())
    r = _client("cid-uno").post("/api/generate", json={"job_id": lavoro, "voice": _studio_id(rec),
                                                       "lang": "it", "output_format": "mp3",
                                                       "rate": "+0%"})
    assert r.status_code == 200, r.get_json()
    assert avviati and vc.get(rec["id"])["last_used_at"] > 1
    assert audiobook_app.jobs[lavoro]["voice"] == _studio_id(rec)


def test_elenco_voci_dice_se_lo_studio_legge_le_voci_campionate(monkeypatch):
    data = audiobook_app.app.test_client().get("/api/voices").get_json()
    assert data["_fish"]["clones"] is True
    monkeypatch.delenv("ABM_FISH_CLONES")
    audiobook_app._invalidate_voices_cache()
    data = audiobook_app.app.test_client().get("/api/voices").get_json()
    assert data["_fish"]["clones"] is False


def test_recovery_controlla_la_voce_campionata_dello_studio(tmp_path):
    rec = _ready(tmp_path)
    vc.transition(rec["id"], "expired")

    class Ch:
        index, title, text, char_count = 0, "c", "Testo.", 6

    class Info:
        title, language = "Libro", "it"
        chapters = [Ch()]
    with pytest.raises(recovery._RecoveryRejected, match="voce campione non usabile"):
        recovery._recovery_generate_gate("J1", {"voice": _studio_id(rec), "client_id": "cid-uno",
                                                "lang": "it"}, Info())


# --- metadati e audit ---------------------------------------------------------------

def test_metadati_e_audit_senza_token(tmp_path, monkeypatch):
    rec = _ready(tmp_path)
    vid = _studio_id(rec)

    class Info:
        language = "it"
    tags = ge._generation_tags({"voice": vid}, Info(), vid, "+0%")
    assert tags["abm_voice"] == "user-voice" and tags["abm_voice_id"] == "fish:mine"
    assert tags["abm_model"] == fish_tts.MODEL_LABEL and tags["abm_language"] == "it"
    assert not any(rec["token"] in str(v) for v in tags.values())
    assert ge._friendly_voice_name(vid) == "Your voice"

    libri = []
    monkeypatch.setattr(vc, "note_book", lambda clone_id, job_id: libri.append((clone_id, job_id)))
    righe = []
    monkeypatch.setattr(ge.gemini_cost_audit, "append_record", righe.append)
    job = {"fish_actual": ge._new_direct_actual()}
    ge._write_fish_audit("J1", job, vid, "it", "completed")
    assert righe and righe[0]["model_key"] == "s3pro" and righe[0]["voice_clone_id"] == rec["id"]
    assert libri == [(rec["id"], "J1")]
    assert rec["token"] not in str(righe[0])


def test_frontend_anteprima_senza_token_nell_url():
    js = spa_js()
    i = js.index("function _buildPreviewUrl(")
    corpo = js[i:js.index("\n}\n", i)]
    assert "encodeURIComponent(voiceForUrl(voice))" in corpo
    assert "u+='&clone='+encodeURIComponent(_clone.id)" in corpo


def test_frontend_microfono_anche_nello_studio():
    js = open("static/js/voice_clone.js", encoding="utf-8").read()
    i = js.index("function vcVoxSelected(")
    corpo = js[i:js.index("\n  }\n", i)]
    # Lo studio non ha bisogno di VoxCPM: le demo della voce nata li' le
    # genera lui, e il commit gli dice da quale modello nasce la voce.
    assert "(model === 's3pro' && vcStudioOk())" in corpo
    assert "(model === 'voxcpm' && voxOk)" in corpo
    assert "voices._fish.clones" in js[js.index("function vcStudioOk("):]
    i = js.index("function vcCommit(")
    assert "model: vcCommitModel()" in js[i:js.index("\n  }\n", i)]


def test_frontend_area_personale_resta_su_voxcpm():
    """Dall'area personale (`?vc=new`) la voce non nasce da un modello: le
    demo le genera VoxCPM come prima, qualunque modello sia nella combo."""
    js = open("static/js/voice_clone.js", encoding="utf-8").read()
    i = js.index("function vcCommitModel(")
    corpo = js[i:js.index("\n  }\n", i)]
    assert "if (S.fromAccount) return 'voxcpm';" in corpo
    i = js.index("function vcOpen(")
    assert "S.fromAccount = false;" in js[i:js.index("\n  }\n", i)]
    i = js.index("S.resumeId === 'new'")
    assert "S.fromAccount = true;" in js[i:i + 600]


def test_frontend_fast_rilegge_le_voci_in_attesa_delle_clip():
    js = spa_js()
    i = js.index("function _handleVcGenerateError(")
    assert "code!=='voice_not_ready'" in js[i:js.index("\n}\n", i)]
    i = js.index("function _refreshMineIfFastPending(")
    corpo = js[i:js.index("\n}\n", i)]
    assert "m.fast_ready===false" in corpo and "<30000" in corpo
    i = js.index("function _onPremiumModelChanged(")
    assert "_refreshMineIfFastPending();" in js[i:js.index("\n}\n", i)]
    i18n = open("templates/_fragments/i18n_data.js", encoding="utf-8").read()
    assert i18n.count("vc_err_voice_not_ready:") == i18n.count("vc_err_voice_gone:")
