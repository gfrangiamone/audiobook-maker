# test/test_free_catalog_mobile.py
"""Consultazione del catalogo gratuito da telefono e dentro l'app (23/12/2026).

Prima il solo invito verso la home stava in fondo all'elenco (7.700 px su
telefono) e la ricerca a pagina scorsa lasciava i risultati sopra lo schermo.
Dentro l'app la pagina e' la stessa su Android e su iOS (24/12/2026).
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import free_catalog
import metrics_store
import page_brand
from test.test_free_catalog import _COMING, _book, catalog, client  # noqa: F401  (fixture)

CSS = Path("templates/pages/free_catalog.css").read_text(encoding="utf-8")
JS = Path("static/js/free_catalog.js").read_text(encoding="utf-8")
HOME_BTN = '<a class="fc-btn fc-btn-primary fc-head-cta" href="/?utm_source=catalog&amp;utm_campaign=header">'
BOOK = "/free-audiobooks/it/storia-di-una-capinera/"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node non disponibile")


def _head(page):
    return page[page.index('<header class="fc-head'):page.index("</header>")]


@pytest.mark.parametrize("url", ["/free-audiobooks/", "/free-audiobooks/it/", BOOK])
def test_la_home_e_a_un_tocco_da_ogni_pagina(catalog, client, url):
    page = client.get(url, headers={"Accept-Language": "it"}).get_data(as_text=True)
    head = _head(page)
    assert HOME_BTN + "Crea audiolibro</a>" in head
    assert '<a class="brand" href="/">' in head and "<span>Audiobook Maker</span>" in head
    assert head.count('class="fc-uilang"') == 1 == page.count('class="fc-uilang"')
    # Prima del contenuto e fissa: resta a portata anche a pagina scorsa.
    assert page.index('<header class="fc-head') < page.index("<h1>")
    assert re.search(r"\.fc-head\{position:sticky;top:0;", CSS)


def test_il_bottone_verso_la_home_ha_un_testo_in_ogni_lingua():
    texts = {lang: free_catalog._t(lang)["home_btn"] for lang in free_catalog.UI_LANG_NAMES}
    assert set(texts) == set(free_catalog.ui_langs())
    assert len(set(texts.values())) == len(texts)


def test_la_freccia_di_ritorno_c_e_solo_nella_scheda(catalog, client):
    head = _head(client.get(BOOK).get_data(as_text=True))
    assert '<a class="fc-head-back" href="/free-audiobooks/it/" aria-label="Torna al catalogo"' in head
    assert "fc-head-back" not in _head(client.get("/free-audiobooks/it/").get_data(as_text=True))


def _in_app(client, url, plat):
    client.set_cookie("abm_app", plat, path="/free-audiobooks")
    return client.get(url).get_data(as_text=True)


@pytest.mark.parametrize("url", ["/free-audiobooks/", "/free-audiobooks/it/", BOOK])
def test_nell_app_ios_la_pagina_e_quella_di_android(catalog, client, url):
    # Cambia solo il deep link del bottone «Scarica nella libreria».
    ios, android = (re.sub(r'href="(?:abm|intent)://[^"]*"', "", _in_app(client, url, p))
                    for p in ("ios", "android"))
    assert ios == android
    assert HOME_BTN in _head(ios) and '<a class="brand" href="/">' in _head(ios)
    assert "utm_source=catalog" in ios[ios.index("</header>"):]   # riquadro d'invito in fondo
    assert ".fc-inapp+.topbar{display:none}" in CSS and 'class="fc-head fc-inapp"' in ios


@pytest.mark.parametrize("plat", ["android", "ios"])
@pytest.mark.parametrize("url", ["/free-audiobooks/", "/free-audiobooks/it/", BOOK])
def test_dentro_l_app_nessuno_sponsor(catalog, client, url, plat):
    assert 'class="fc-promo' in client.get(url).get_data(as_text=True)   # sul sito resta
    assert 'class="fc-promo' not in _in_app(client, url, plat)


@pytest.mark.parametrize("plat,schema", [("ios", "abm"), ("android", "intent")])
def test_nell_app_si_scarica_nella_libreria(catalog, client, plat, schema):
    page = _in_app(client, BOOK, plat)
    assert page.count(f'href="{schema}://localhost:5601/s/fc-it-capinera') == 1
    assert "/free-audiobooks/dl/it/" in page
    assert "fc-head-back" in page   # l'app iOS non ha un tasto indietro


@pytest.mark.parametrize("plat", ["android", "ios"])
def test_dentro_l_app_nessun_invito_a_installarla(catalog, client, plat):
    client.set_cookie("abm_app", plat, path="/free-audiobooks")
    page = client.get(BOOK).get_data(as_text=True)
    assert 'id="fc-app"' not in page and 'href="#fc-app"' not in page and "store-badge\"" not in page
    assert 'class="fc-player"' in page


@pytest.fixture
def aperture(monkeypatch):
    """Gli incrementi chiesti a `metrics_store`, senza toccare il file."""
    seen = []
    monkeypatch.setattr(metrics_store, "incr", lambda e, p, day=None: seen.append((e, p)))
    return seen


@pytest.mark.parametrize("plat", ["android", "ios"])
@pytest.mark.parametrize("url", ["/free-audiobooks/", BOOK])
def test_l_apertura_dall_app_si_conta_una_volta(catalog, client, aperture, url, plat):
    # L'app apre con ?lang=: il 301 all'URL pulito non deve contare. Il tasto
    # indietro della WebView richiede di nuovo la pagina d'ingresso (no-store).
    entry = f"{url}?lang=it&utm_source=app&utm_campaign=free_catalog&app_platform={plat}"
    assert client.get(entry).status_code == 301 and aperture == []
    assert client.get(entry, follow_redirects=True).status_code == 200
    client.get(BOOK)
    client.get(entry, follow_redirects=True)
    assert aperture == [("catalog_open_from_app", plat)]


def test_scaduta_la_finestra_l_apertura_torna_a_contare(catalog, client, aperture):
    entry = "/free-audiobooks/?app_platform=ios"
    r = client.get(entry)
    window = [c for c in r.headers.getlist("Set-Cookie") if c.startswith("abm_app_open=")]
    assert len(window) == 1 and "Max-Age=1800" in window[0] and "Path=/free-audiobooks" in window[0]
    client.delete_cookie("abm_app_open", path="/free-audiobooks")
    client.get(entry)
    assert aperture == [("catalog_open_from_app", "ios")] * 2


@pytest.mark.parametrize("url", ["/free-audiobooks/", "/free-audiobooks/?app_platform=web",
                                 "/free-audiobooks/it/non-esiste/?app_platform=ios"])
def test_il_web_e_i_404_non_contano_come_app(catalog, client, aperture, url):
    r = client.get(url)
    assert aperture == [] and not any("abm_app_open=" in c for c in r.headers.getlist("Set-Cookie"))


def test_fuori_dall_app_la_scheda_resta_completa(catalog, client):
    page = client.get(BOOK).get_data(as_text=True)
    assert 'id="fc-app"' in page and 'href="#fc-app"' in page and "/free-audiobooks/dl/it/" in page
    # Chi legge la scheda trova prima di cosa parla il libro, poi l'app.
    assert page.index('class="fc-desc"') < page.index('id="fc-app"')


def test_filtri_per_stato_solo_se_c_e_un_libro_in_arrivo(catalog, client):
    assert '<div class="fc-filters" role="group">' in client.get("/free-audiobooks/it/").get_data(as_text=True)
    catalog([_book()])
    assert '<div class="fc-filters" role="group" hidden>' in client.get("/free-audiobooks/it/").get_data(as_text=True)


def test_le_altre_pagine_pubbliche_restano_senza_testata():
    page = page_brand.public_page(lang="it", title="T", crumb="C", body="B", footer="F", tools="<i>x</i>")
    assert '<body>\n<div class="topbar">' in page.replace("\r\n", "\n") and "<i>x</i></div>" in page


DOM = """
const mk=(attrs={})=>({attrs,hidden:false,value:'',style:{},ls:{},top:0,
  getAttribute(k){return this.attrs[k]},setAttribute(k,v){this.attrs[k]=v},
  classList:{toggle(){},add(){}},addEventListener(t,f){(this.ls[t]=this.ls[t]||[]).push(f)},
  fire(t,e){(this.ls[t]||[]).forEach(f=>f(e||{}))},blur(){this.blurred=true},
  dispatchEvent(e){this.fire(e.type,e)},querySelector(){return this.span}});
const card=(lang,search)=>mk({'data-lang':lang,'data-status':'published','data-search':search});
const cards=[card('it','i promessi sposi alessandro manzoni'),card('it','cuore edmondo de amicis'),
  card('en','emma jane austen')];
const opts=['','it','en'].map(v=>({value:v,textContent:v,a:{},getAttribute(k){return this.a[k]},setAttribute(k,v){this.a[k]=v}}));
const els={'fc-list':mk(),'fc-q':mk(),'fc-lang':Object.assign(mk(),{value:'it',options:opts}),'fc-empty':mk(),
  'fc-all-langs':Object.assign(mk(),{span:{}})};
// Pagina scorsa: l'inizio dell'elenco sta 1.200 px sopra lo schermo.
const list=els['fc-list'];list.top=-1200;
list.getBoundingClientRect=()=>({top:list.top});list.querySelectorAll=()=>cards;
const btns=[mk({'data-f':'all'}),mk({'data-f':'published'})];
const store=JSON.parse(process.argv[2]||'{}');
const sessionStorage={getItem:k=>k in store?store[k]:null,setItem:(k,v)=>{store[k]=v},removeItem:k=>{delete store[k]}};
globalThis.window={sessionStorage,addEventListener(){},scrollBy:(x,y)=>{list.top-=y}};
globalThis.document={referrer:'',getElementById:i=>els[i]||null,
  querySelectorAll:s=>s.startsWith('.fc-filters')?btns:[]};
globalThis.getComputedStyle=()=>({scrollMarginTop:'122px'});
globalThis.Event=class{constructor(t){this.type=t}};
Object.defineProperty(globalThis,'performance',{value:{getEntriesByType:()=>[{type:process.argv[3]||'navigate'}]}});
const shown=()=>cards.map(c=>!c.hidden);
const type=v=>{els['fc-q'].value=v;els['fc-q'].fire('input')};
"""


def _run(tmp_path, body, store="{}", nav="navigate"):
    script = tmp_path / "check.js"
    script.write_text(DOM + JS + body, encoding="utf-8")
    res = subprocess.run(["node", str(script), store, nav], capture_output=True, text=True, encoding="utf-8")
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


@needs_node
def test_cercando_a_pagina_scorsa_il_primo_risultato_resta_in_vista(tmp_path):
    got = _run(tmp_path, """
const prima=list.top;type('manzoni');const dopo=[list.top,shown()];
list.top=400;type('cuore');console.log(JSON.stringify([prima,dopo,list.top]));""")
    assert got[0] == -1200                          # aprire la pagina non la sposta
    assert got[1] == [122, [True, False, False]]    # subito sotto la barra di ricerca
    assert got[2] == 400                            # gia' in vista: non si muove


@needs_node
def test_nessun_risultato_nella_lingua_propone_le_altre(tmp_path):
    got = _run(tmp_path, """
type('austen');const a=els['fc-all-langs'];const prima=[els['fc-empty'].hidden,a.hidden,a.span.textContent,shown()];
a.fire('click');const tutte=[els['fc-lang'].value,shown()];type('zzz');
console.log(JSON.stringify([prima,tutte,els['fc-empty'].hidden,a.hidden]));""")
    assert got == [[False, False, "(1)", [False, False, False]], ["", [False, False, True]], False, True]


@needs_node
def test_tornando_da_un_libro_si_ritrova_la_ricerca(tmp_path):
    saved = json.dumps({"fc-find": json.dumps(["cuore", "published"])})
    body = "console.log(JSON.stringify([els['fc-q'].value,shown(),list.top]));"
    assert _run(tmp_path, body, saved, "back_forward") == ["cuore", [False, True, False], -1200]
    # Entrando di nuovo nel catalogo si riparte dall'elenco intero.
    assert _run(tmp_path, body, saved, "navigate") == ["", [True, True, False], -1200]


def _ratio(a, b):
    def lum(h):
        h = h[1:] if len(h) == 7 else "".join(c * 2 for c in h[1:])
        v = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        v = [c / 12.92 if c <= .03928 else ((c + .055) / 1.055) ** 2.4 for c in v]
        return .2126 * v[0] + .7152 * v[1] + .0722 * v[2]
    x, y = sorted((lum(a), lum(b)), reverse=True)
    return (x + .05) / (y + .05)


def test_testi_e_bottoni_leggibili_nei_due_temi():
    themes = [dict(re.findall(r"--([\w-]+):(#\w+)", block))
              for block in re.findall(r":root\{(--[^}]*--on-ac[^}]*)\}", CSS)]
    assert len(themes) == 2
    light, dark = themes
    light = {"bg": "#f5f3ef", "srf": "#ffffff", **light}   # sfondi della shell
    for t in (light, dark):
        assert _ratio(t["ac"], t["on-ac"]) >= 4.5 and _ratio(t["ach"], t["on-ac"]) >= 4.5
        assert _ratio(t["ac"], t["bg"]) >= 4.5 and _ratio(t["txm"], t["bg"]) >= 4.5
    assert not re.search(r"background:var\(--ach?\)[^}]*color:#fff", CSS)
