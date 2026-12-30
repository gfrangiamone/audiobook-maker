"""Prefill server-side dei testi data-t (templates/seo_i18n.py).

I testi della home arrivano vuoti e li riempie applyI18n(): la pagina cresce
quando arrivano (CLS) e i crawler senza JS non li vedono. Il server li
pre-riempie con lo stesso testo che scriverebbe il client.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import i18n
from templates import seo_i18n
from templates.seo_i18n import SEO_TEXT, prefill_seo_text

from test import i18n_ui
from test.spa_js import spa_js

ROOT = Path(__file__).resolve().parent.parent


def test_testi_di_ogni_lingua():
    assert tuple(SEO_TEXT) == i18n.LANGS
    for lang in i18n.LANGS:
        assert len(SEO_TEXT[lang]) > 600, lang
        assert "langs" not in SEO_TEXT[lang]        # tabella, non un testo


def test_prefill_riempie_ogni_elemento_vuoto():
    html = ('<h2 id="x" data-t="s1_title"></h2><button class="b" data-t="s1_title" disabled></button>'
            '<span data-t-html="app_dl_title"></span>')
    out = prefill_seo_text(html, "it")
    assert f'<h2 id="x" data-t="s1_title">{SEO_TEXT["it"]["s1_title"]}</h2>' in out
    assert f'disabled>{SEO_TEXT["it"]["s1_title"]}</button>' in out
    # data-t-html: markup del progetto, scritto come HTML come fa il client
    assert "<strong>" in out


def test_prefill_non_tocca_contenuti_attributi_e_script():
    html = ('<span data-t="s1_title">gia\' scritto</span>'
            '<a data-t-title="s1_title"></a><input data-t-ph="s1_title">'
            '<span data-t="chiave_inesistente"></span>'
            '<script>var s=\'<span data-t="s1_title"></span>\';</script>')
    assert prefill_seo_text(html, "it") == html


def test_prefill_escape_e_fallback_inglese(monkeypatch):
    monkeypatch.setitem(SEO_TEXT, "it", {"k": "a <b> & c"})
    monkeypatch.setitem(SEO_TEXT, "en", {"k": "x", "solo_en": "english"})
    out = prefill_seo_text('<p data-t="k"></p><p data-t="solo_en"></p>', "it")
    assert out == '<p data-t="k">a &lt;b&gt; &amp; c</p><p data-t="solo_en">english</p>'


def test_home_renderizzata_senza_data_t_vuoti():
    from templates.index_page import build_html_template
    html = build_html_template("it", None, "https://audiobook-maker.com", "x",
                               "https://audiobook-maker.com/it/", "")
    body = re.sub(r"<script\b[^>]*>.*?</script>", "", html, flags=re.S)
    vuoti = re.findall(r'<([a-z][a-z0-9]*)\s[^<>]*\sdata-t(?:-html)?="([^"]+)"[^<>]*></\1>', body)
    assert vuoti == []


def test_canonical_della_radice_resta_radice():
    """applySEO non deve riscrivere il canonical di / in /{lang}/."""
    js = (ROOT / "static/js/app/seo.js").read_text(encoding="utf-8")
    assert 'location.pathname==="/"?baseUrl+"/"' in js
    assert 'can.href=pageUrl' in js and 'og_url.content=pageUrl' in js
    assert 'baseUrl + "/" + lang + "/"' not in js
    app = spa_js()
    fn = app[app.index("function setLang(l)"):]
    assert fn.index("history.replaceState") < fn.index("applySEO(l)"), \
        "il pathname va aggiornato prima di calcolare il canonical"


# ── Home con le sole traduzioni della sua lingua (+ inglese) ──

@pytest.mark.skipif(shutil.which("node") is None, reason="node non disponibile")
def test_lingue_caricate_dopo_uguali_ai_file(tmp_path):
    """Per ogni home: quello che il browser legge dopo il caricamento delle
    altre lingue (setLang) e' il contenuto dei file, piu' i metadati `seo`."""
    for lang in i18n.LANGS:
        inline = set(seo_i18n.page_langs(lang))
        assert inline == {"en", lang}
        rest = "".join(seo_i18n.i18n_lang_js(o) for o in i18n.LANGS if o not in inline)
        js = tmp_path / f"{lang}.js"
        js.write_text(seo_i18n.i18n_page_js(lang) + "\nconst first=Object.keys(L).sort();\n" + rest
                      + "\nconsole.log(JSON.stringify({first,L}));\n", encoding="utf-8")
        got = json.loads(subprocess.run(["node", str(js)], capture_output=True, text=True,
                                        encoding="utf-8", check=True).stdout)
        assert got["first"] == sorted(inline)
        assert tuple(sorted(got["L"])) == tuple(sorted(i18n.LANGS))
        for lc, testi in got["L"].items():
            assert testi.pop("seo")["title"] == seo_i18n._SEO_META[lc]["title"], lc
            assert testi == i18n_ui.ui(lc), lc


def test_selettore_e_registro_delle_lingue_nella_home():
    """Voci del selettore, bandiere e hreflang vengono da `i18n.LANG_INFO`."""
    from templates.index_page import build_html_template
    for lang in i18n.LANGS:
        html = build_html_template(lang, {"title": "x"}, "https://audiobook-maker.com", "1.0", "", "")
        assert re.findall(r'data-lang="(\w+)"', html) == list(i18n.LANGS)
        assert re.search(r'<div class="lang-option active"[^>]*data-lang="(\w+)"', html).group(1) == lang
        assert f'id="langCode">{lang.upper()}<' in html
        assert f'id="langFlag">{i18n.LANG_INFO[lang]["flag"]}<' in html
        registro = json.loads(re.search(r"const ABM_LANGS=(\[.*?\]);", html).group(1))
        assert [(r["code"], r["hreflang"]) for r in registro] == \
            [(c, i["hreflang"]) for c, i in i18n.LANG_INFO.items()]
        assert "__LANG_" not in html and "__COOKIE_" not in html


def test_home_inline_solo_la_sua_lingua_e_inglese():
    from templates.index_page import build_html_template
    html = build_html_template("it", {"title": "x"}, "https://audiobook-maker.com", "1.0", "", "")
    assert "const L={};" in html
    assert "L.it={" in html and "L.en={" in html and "L.fr={" not in html
    m = re.search(r"var I18N_V=(\{.*?\});", html)
    ver = json.loads(m.group(1))
    assert sorted(ver) == sorted(set(i18n.LANGS) - {"it", "en"})
    assert all(re.fullmatch(r"[0-9a-f]{8}", v) for v in ver.values())
    # Nessun URL intero nell'HTML: Google lo estrarrebbe dallo script inline
    # (Search Console 30/11/2026: 125 /i18n/*.js fra le "non indicizzate").
    assert not re.search(r"/i18n/[a-z]{2}\.js", html)
    # Solo l'impronta del contenuto: un deploy che non tocca le traduzioni non
    # cambia l'URL (Search Console 16/11/2026: 97 varianti scansionate).
    altra = build_html_template("it", {"title": "x"}, "https://audiobook-maker.com", "2.0", "", "")
    assert json.loads(re.search(r"var I18N_V=(\{.*?\});", altra).group(1)) == ver


def test_scaffale_catalogo_a_rotazione():
    # Con i primi 8 fissi le schede oltre l'ottava non ricevevano link dalle altre.
    import free_catalog
    books = [{"slug": f"b{k}"} for k in range(12)]
    linked = {b["slug"]: 0 for b in books}
    for b in books:
        shelf = free_catalog._shelf_after(books, b["slug"])
        assert len(shelf) == 8 and b["slug"] not in [o["slug"] for o in shelf]
        for o in shelf:
            linked[o["slug"]] += 1
    assert set(linked.values()) == {8}
    assert [o["slug"] for o in free_catalog._shelf_after(books, "b10")][:3] == ["b11", "b0", "b1"]
    assert len(free_catalog._shelf_after(books[:3], "b1")) == 2
    assert len(free_catalog._shelf_after(books, "assente")) == 8


def test_guida_ebook_it_titolo_col_numero_dei_siti():
    # Il titolo promette un numero: deve restare quello dei siti elencati.
    import content_store as cs
    import guide_content
    body = cs.content_text("guides", "free-ebooks", "it.html")
    n = len(re.findall(r'<li><a href="http[^"]+" target="_blank"', body))
    meta = guide_content._GUIDE_META["free-ebooks"]["it"]
    assert f"gli {n} Migliori Siti" in meta["title"] and len(meta["title"]) <= 60
    assert meta["title"].startswith("Scaricare Ebook Gratis") and f"Gli {n} migliori" in meta["desc"]


def test_route_i18n_lingua():
    import routes_pages
    from flask import Flask
    app = Flask(__name__)
    app.register_blueprint(routes_pages.bp)
    c = app.test_client()
    r = c.get("/i18n/fr.js")
    assert r.status_code == 200 and "javascript" in r.content_type
    assert r.get_data(as_text=True) == seo_i18n.i18n_lang_js("fr")
    assert "immutable" in r.headers["Cache-Control"]
    assert r.headers["X-Robots-Tag"] == "noindex"
    assert c.get("/i18n/xx.js").status_code == 404


def test_set_lang_carica_la_lingua_mancante():
    app = spa_js()
    fn = app[app.index("function setLang(l)"):]
    fn = fn[:fn.index("\n}\n")]
    assert "_loadLang(l)" in fn, "setLang deve caricare /i18n/<lang>.js se L[l] manca"
    load = app[app.index("function _loadLang(l)"):]
    load = load[:load.index("\n}\n")]
    assert "I18N_V[l]" in load and "'/i18n/'+l+'.js?v='+v" in load


def test_gtag_caricato_dopo_il_load():
    head = (ROOT / "templates/_fragments/html_head.html").read_text(encoding="utf-8")
    assert '<script async src="https://www.googletagmanager.com' not in head
    i = head.index("addEventListener('load'")
    assert "googletagmanager.com/gtag/js?id=G-RBY3J76PDV" in head[i:i + 400]


def test_home_senza_la_vecchia_guida_podcast():
    """La guida podcast vive in /guide/podcast/ (link nella home): il vecchio
    riquadro e' stato tolto, i suoi dati non devono tornare nella pagina."""
    from templates.index_page import build_html_template
    html = build_html_template("it", {"title": "t"}, "", "1.0")
    assert "buildPodcastGuide" not in html and "data:image" not in html
    assert "/guide/podcast/it/" in html and 'data-t="about_title"' in html


def test_banner_cookie_inline_in_cima_al_body():
    """Il testo del banner e' l'LCP per chi arriva la prima volta. Da script
    defer aspettava la fine del parsing: in lab (4G lento, CPU 4x) compariva
    1,4 s dopo il primo paint. Inline in cima al body c'e' gia' al primo paint."""
    from templates.index_page import build_html_template
    html = build_html_template("it", {"title": "t"}, "", "1.0")
    i = html.index("div.id='cookieBanner'")
    assert html.index("<body>") < i < html.index('<main id="main"')
    assert "cookie_banner.js" not in html
    banner = (ROOT / "templates/_fragments/cookie_banner.js").read_text(encoding="utf-8")
    assert "</script" not in banner.lower()
    assert "abm_cookie_consent" not in spa_js()
