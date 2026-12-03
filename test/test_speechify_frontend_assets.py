import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _estrai_funzione(src, nome):
    """Corpo di `function nome(...)`, per bilanciamento di graffe."""
    m = re.search(r"(?:async\s+)?function\s+" + re.escape(nome) + r"\s*\(", src)
    assert m, "funzione %s non trovata" % nome
    apertura = src.index("{", m.end())
    profondita = 0
    for i in range(apertura, len(src)):
        if src[i] == "{":
            profondita += 1
        elif src[i] == "}":
            profondita -= 1
            if profondita == 0:
                return src[apertura:i + 1]
    raise AssertionError("corpo non bilanciato: %s" % nome)


def test_html_accento_prima_della_voce_e_niente_emozioni():
    html = (ROOT / "templates/_fragments/html_head.html").read_text(encoding="utf-8")
    # Simba 3.5 accetta l'emozione ma non la applica (prova 01/12/2026):
    # la combo non deve tornare.
    assert 'id="speechifyEmotion"' not in html
    # Accento deve precedere la voce nel markup del tab Premium.
    i_accent = html.find('id="geminiAccentRow"')
    i_voice = html.find('id="vvPremium"')
    assert i_accent != -1 and i_voice != -1
    assert i_accent < i_voice, "accent row must come before the voice select"


def test_appjs_has_model_population():
    """Simba 3.5 entra nel selettore dal percorso vivo: modelliPer() lo
    aggiunge in ogni lingua per cui il catalogo espone voci speechify (non
    piu' solo l'inglese), applyBookLanguage() riversa la lista in #vmPremium.
    updModelsPremium(), che duplicava la regola con un default diverso, e'
    stata cancellata: se torna, questo test lo dice."""
    js = (ROOT / "static/js/app.js").read_text(encoding="utf-8")
    cascata = (ROOT / "static/js/audio_cascade.js").read_text(encoding="utf-8")
    assert "updModelsPremium" not in js, "risorto il popolatore morto"
    modelli = _estrai_funzione(cascata, "modelliPer")
    assert "'simba-3.5'" in modelli, "Simba non e' piu' nella cascata"
    assert "speechify:simba-3.5:" in modelli, "il filtro non guarda piu' il prefisso dell'id"
    assert "'en'" not in modelli, "Simba 3.5 e' multilingue: niente vincolo all'inglese"
    assert "simba-3.2" not in js and "simba-3.2" not in cascata
    corpo = _estrai_funzione(js, "applyBookLanguage")
    assert "of esito.premium.models" in corpo, "#vmPremium non si popola piu' dalla cascata"


def test_appjs_accenti_simba_dalle_voci():
    """Gli accenti Simba si ricavano dai locali delle voci della lingua del
    libro, con lo stesso popolatore di VoxCPM: niente tabella fissa."""
    js = (ROOT / "static/js/app.js").read_text(encoding="utf-8")
    assert "_SPEECHIFY_ACCENTS" not in js
    assert "_fillPremiumAccents(_speechifyVoicesForLang()" in _estrai_funzione(js, "_populateSpeechifyAccents")
    assert "_fillPremiumAccents(_voxcpmVoicesForLang()" in _estrai_funzione(js, "_populateVoxcpmAccents")
    ramo = _estrai_funzione(js, "updVoicesPremium")
    ramo = ramo[ramo.index("_isSpeechifyModelSelected()"):]
    assert "_speechifyVoicesForLang()" in ramo and "voices['en']" not in ramo


def test_tratti_simba_tradotti_in_tutte_le_lingue_e_mostrati():
    """Ogni tratto (stile/timbro) del catalogo tracciato ha la sua chiave
    trait_* in tutte e sette le lingue della SPA, e la combo voce Simba li
    mostra accanto al nome."""
    import json
    voci = json.loads((ROOT / "speechify_voices.json").read_text(encoding="utf-8"))["voices"]
    tratti = {t for v in voci for t in v.get("traits", [])}
    assert tratti, "catalogo senza tratti"
    js = (ROOT / "templates/_fragments/i18n_data.js").read_text(encoding="utf-8")
    for lang in ("it", "en", "fr", "es", "de", "zh", "hi"):
        riga = next(r for r in js.splitlines()
                    if r.startswith("Object.assign(L.%s,{trait_" % lang))
        mancanti = [t for t in tratti if "trait_%s:" % t.replace("-", "_") not in riga]
        assert not mancanti, (lang, mancanti)
    app = (ROOT / "static/js/app.js").read_text(encoding="utf-8")
    ramo = _estrai_funzione(app, "updVoicesPremium")
    ramo = ramo[ramo.index("_isSpeechifyModelSelected()"):]
    assert "_speechifyTraitsLabel(v)" in ramo
    corpo = _estrai_funzione(app, "_speechifyTraitsLabel")
    assert "'trait_'" in corpo and "_tOr(chiave" in corpo
    # Voci maschili: forma `_m` con ripiego sulla femminile.
    assert "_tOr(chiave+'_m',base)" in corpo


def test_appjs_toggle_and_payload_senza_emozione():
    js = (ROOT / "static/js/app.js").read_text(encoding="utf-8")
    assert "_onPremiumModelChanged" in js
    assert "speechifyEmotion" not in js
    assert "speechify_emotion" not in js
    assert "_isSpeechifyVoiceId" in js


def test_i18n_simba_label():
    # La fonte unica delle traduzioni della SPA e' il dict inline in
    # templates/_fragments/i18n_data.js.
    js = (ROOT / "templates/_fragments/i18n_data.js").read_text(encoding="utf-8")
    assert "lbl_emotion" not in js and "emotion_none" not in js
    # In tutte e sette le lingue: il ripiego su L.en farebbe trapelare
    # un'etichetta diversa.
    assert js.count('lbl_model_simba:"Speechify.AI Simba 3.5"') == 7
