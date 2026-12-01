import json

import pytest
import voice_utils
import speechify_tts


def test_is_speechify_voice_true():
    assert voice_utils.is_speechify_voice("speechify:simba-3.5:dominic_32") is True


def test_is_speechify_voice_false_on_gemini():
    assert voice_utils.is_speechify_voice("gemini:flash31:Zephyr") is False


def test_is_speechify_voice_safe_on_none_and_empty():
    assert voice_utils.is_speechify_voice(None) is False
    assert voice_utils.is_speechify_voice("") is False
    assert voice_utils.is_speechify_voice(123) is False


def test_catalogo_tracciato_rispetta_le_regole():
    # 2..6 voci per genere in ogni lingua, solo lingue di simba-3.5.
    per = {}
    for v in speechify_tts.voices():
        per.setdefault(v["lang"], {}).setdefault(v["gender"], []).append(v["id"])
    assert len(per) >= 40
    for lang, g in per.items():
        assert lang in speechify_tts.SUPPORTED_LANGS
        for gender in ("Female", "Male"):
            n = len(g.get(gender, []))
            assert speechify_tts.CATALOG_MIN_PER_GENDER <= n <= speechify_tts.CATALOG_MAX_PER_GENDER, (lang, gender, n)


def test_voice_locale_and_language():
    assert speechify_tts.voice_locale("dominic_32") == "en-US"
    assert speechify_tts.voice_locale("speechify:simba-3.5:beatrice_32") == "en-GB"
    assert speechify_tts.voice_language("speechify:simba-3.5:benedetta-agent") == "it"
    assert speechify_tts.voice_locale("nope") is None
    assert speechify_tts.voice_language("nope") == ""


def test_emotions_are_thirteen():
    assert len(speechify_tts.EMOTIONS) == 13
    assert "cheerful" in speechify_tts.EMOTIONS


def test_get_voices_per_lingua():
    cat = speechify_tts.get_voices()
    assert {"en", "it", "zh", "ja"} <= set(cat)
    for lang, entries in cat.items():
        assert all(e["engine"] == "speechify" and e["model_key"] == "simba-3.5" for e in entries)
        assert all(e["id"].startswith("speechify:simba-3.5:") for e in entries)
        # Femminili prima, poi maschili.
        genders = [e["gender"] for e in entries]
        assert genders == sorted(genders, key=lambda g: g != "Female")
        assert all(speechify_tts.voice_language(e["id"]) == lang for e in entries)


def test_parse_voice_id_ok():
    mk, vn, loc = speechify_tts.parse_voice_id("speechify:simba-3.5:harper_32")
    assert (mk, vn, loc) == ("simba-3.5", "harper_32", "en-US")
    assert speechify_tts.parse_voice_id("speechify:simba-3.5:xubai")[2] == "zh-CN"


def test_parse_voice_id_invalid():
    with pytest.raises(ValueError):
        speechify_tts.parse_voice_id("gemini:flash31:Zephyr")
    with pytest.raises(ValueError):
        speechify_tts.parse_voice_id("speechify:simba-3.5:unknown_voice")
    with pytest.raises(ValueError):  # il modello inglese di prima non c'e' piu'
        speechify_tts.parse_voice_id("speechify:simba-3.2:harper_32")


def test_display_name_dal_catalogo_e_ripiego():
    assert speechify_tts.display_name("speechify:simba-3.5:benedetta-agent") == "Benedetta"
    assert speechify_tts.display_name("harper_32") == "Harper"
    # Fuori catalogo: dall'id, senza suffissi tecnici.
    assert speechify_tts.display_name("speechify:simba-3.5:gone-agent") == "Gone"
    assert speechify_tts.display_name("old_32") == "Old"


def test_get_voices_name_is_friendly_no_model_label():
    for entries in speechify_tts.get_voices().values():
        for entry in entries:
            assert "_32" not in entry["name"] and "-agent" not in entry["name"]
            assert speechify_tts.MODEL_LABEL not in entry["name"]


def _api_voice(vid, lang_locale, gender, rank=None, tags=(), model="simba-3.5", vtype="shared"):
    return {"id": vid, "display_name": vid.title(), "locale": lang_locale, "gender": gender,
            "staff_pick_rank": rank, "tags": list(tags), "type": vtype,
            "models": [{"name": model, "languages": [{"locale": lang_locale}]}]}


def test_build_catalog_regole():
    raw = [_api_voice(f"f{i}", "it-IT", "female") for i in range(8)]
    raw += [_api_voice(f"m{i}", "it-IT", "male") for i in range(3)]
    raw[5]["tags"] = ["timbre:soft", "style:gentle"]    # prima le voci descritte (timbro e stile)
    raw[4]["tags"] = ["timbre:bright"]                  # poi quelle con uno dei due
    raw[7]["staff_pick_rank"] = 1                       # poi la scelta dello staff
    raw[6]["tags"] = ["use-case:audiobook-long-form"]   # poi le voci da audiolibro
    raw += [_api_voice("solo", "hu-HU", "female"), _api_voice("a", "hu-HU", "male"),
            _api_voice("b", "hu-HU", "male")]           # 1F/2M: lingua esclusa
    raw += [_api_voice("y1", "yue-CN", "female"), _api_voice("y2", "yue-CN", "female"),
            _api_voice("y3", "yue-CN", "male"), _api_voice("y4", "yue-CN", "male")]  # non fra le 48
    raw += [_api_voice("p", "it-IT", "male", vtype="personal"),
            _api_voice("old", "it-IT", "male", model="simba-3.2"),
            _api_voice("bad:id", "it-IT", "male"), _api_voice("n", "it-IT", "not_specified")]
    cat = speechify_tts.build_catalog(raw, generated="2026-12-01")
    assert cat["model"] == "simba-3.5" and cat["generated"] == "2026-12-01"
    ids = [v["id"] for v in cat["voices"]]
    assert ids == ["f5", "f4", "f7", "f6", "f0", "f1", "m0", "m1", "m2"]
    assert {v["lang"] for v in cat["voices"]} == {"it"}
    assert cat["voices"][2] == {"id": "f7", "name": "F7", "locale": "it-IT", "lang": "it", "gender": "Female"}


def test_build_catalog_tratti_stile_poi_timbro_al_massimo_due():
    raw = [_api_voice(f"{g}{i}", "it-IT", g) for g in ("female", "male") for i in range(2)]
    raw[0]["tags"] = ["timbre:soft", "use-case:podcast", "style:gentle", "timbre:bright", "style:Bad Value"]
    raw[1]["tags"] = ["timbre:warm"]
    recs = {v["id"]: v for v in speechify_tts.build_catalog(raw)["voices"]}
    assert recs["female0"]["traits"] == ["gentle", "bright"]   # stile prima, poi timbri in ordine
    assert recs["female1"]["traits"] == ["warm"]
    assert "traits" not in recs["male0"]                          # niente tag: niente campo


def test_tratti_nel_catalogo_tracciato_e_in_get_voices():
    it = {e["id"].rsplit(":", 1)[-1]: e for e in speechify_tts.get_voices()["it"]}
    assert it["benedetta-agent"]["traits"] == ["sophisticated", "crisp"]
    assert all(isinstance(e["traits"], list) for e in it.values())
    assert sum(1 for v in speechify_tts.voices() if v.get("traits")) >= 200


def test_record_con_tratti_non_validi_scartato(tmp_path, monkeypatch):
    path = tmp_path / "voices.json"
    base = {"name": "X", "locale": "it-IT", "lang": "it", "gender": "Female"}
    recs = [dict(base, id="ok", traits=["warm"]), dict(base, id="html", traits=["<b>"]),
            dict(base, id="troppi", traits=["a", "b", "c"]), dict(base, id="tipo", traits="warm")]
    path.write_text(json.dumps({"voices": recs}), encoding="utf-8")
    monkeypatch.setattr(speechify_tts, "catalog_path", lambda: str(path))
    assert [v["id"] for v in speechify_tts.voices()] == ["ok"]


def test_build_catalog_codici_abm_per_norvegese_e_tagalog():
    raw = [_api_voice(f"{g}{i}", loc, g) for loc in ("nb-NO", "fil-PH")
           for g in ("female", "male") for i in range(2)]
    assert {v["lang"] for v in speechify_tts.build_catalog(raw)["voices"]} == {"nb", "fil"}


def test_catalogo_riletto_se_cambia_il_file(tmp_path, monkeypatch):
    path = tmp_path / "voices.json"
    rec = {"id": "x1", "name": "Xena", "locale": "it-IT", "lang": "it", "gender": "Female"}
    path.write_text(json.dumps({"voices": [rec, {"id": "bad id"}]}), encoding="utf-8")
    monkeypatch.setattr(speechify_tts, "catalog_path", lambda: str(path))
    assert [v["id"] for v in speechify_tts.voices()] == ["x1"]
    assert speechify_tts.display_name("speechify:simba-3.5:x1") == "Xena"
    monkeypatch.setattr(speechify_tts, "catalog_path", lambda: str(tmp_path / "assente.json"))
    assert speechify_tts.voices() == ()
    monkeypatch.setenv("ABM_SPEECHIFY_API_KEY", "sk_test")
    assert speechify_tts.is_available() is False  # senza catalogo il motore non c'e'
