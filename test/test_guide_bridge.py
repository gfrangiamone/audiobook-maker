"""Ponte guida -> convertitore sulla guida agli ebook gratuiti
(guide_content._BRIDGE_GUIDES): riquadro al posto dei segnaposto del corpo,
barra di ritorno, CSS e JS versionati, testi in 7 lingue senza fornitori."""
import re

import content_store as cs
import guide_content
import i18n

GID = "free-ebooks"
BASE = "https://audiobook-maker.com"
PROVIDERS = re.compile(r"gemini|google|voxcpm|pocket|edge|microsoft|speechify|deepseek|openrouter|runpod|fish", re.I)
KEYS = ("bridge_title", "bridge_body", "bridge_cta", "bridge_return", "bridge_return_cta", "bridge_close")


def test_testi_del_ponte_in_tutte_le_lingue_senza_fornitori():
    ui = cs.content_json("guides", "ui.json")
    for lang in i18n.LANGS:
        for k in KEYS:
            assert ui[lang][k].strip(), (lang, k)
            assert not PROVIDERS.search(ui[lang][k]), (lang, k)


def test_ogni_lingua_ha_due_segnaposto():
    for lang in i18n.LANGS:
        body = cs.content_text("guides", GID, f"{lang}.html")
        assert body.count(guide_content._BRIDGE_MARK) == 2, lang


def test_pagina_col_ponte_verso_la_home_della_lingua():
    for lang in i18n.LANGS:
        page = guide_content.build_guide_html(GID, lang, BASE)
        home = f"{BASE}/" if lang == "en" else f"{BASE}/{lang}/"
        assert guide_content._BRIDGE_MARK not in page, lang
        assert not re.search(r"__P\d__", page), lang
        assert page.count('class="box bridge"') == 2, lang
        assert page.count(f'class="cta bridge-cta" href="{home}"') == 2, lang
        assert page.count('id="bridgeBar"') == 1 and " hidden>" in page, lang
        assert re.search(r'/static/css/guide_bridge\.css\?v=[0-9a-f]{8}"', page), lang
        assert re.search(r'/static/js/guide_bridge\.js\?v=[0-9a-f]{8}" defer', page), lang


def test_le_altre_guide_restano_senza_ponte():
    page = guide_content.build_guide_html("epub-to-audiobook", "it", BASE)
    assert "bridge" not in page
