"""Catalogo audiolibri gratuiti (free_catalog): lettura e validazione del
catalogo pubblico, pagine indice e libro, download contato, import nell'app
con i token di condivisione `fc-<book_id>`."""
import json
import re
from pathlib import Path

import pytest

import audiobook_app
import free_catalog
import i18n
import page_brand
import routes_pages
import routes_voice_clone
import seo_ld
import storage_backend


def _book(**over):
    b = {"book_id": "it-capinera", "slug": "storia-di-una-capinera",
         "title": "Storia di una capinera",
         "author": {"name": "Giovanni Verga", "born": 1840, "died": 1922},
         "first_published": 1871, "status": "published",
         "description": "Primo paragrafo.\n\nSecondo paragrafo.",
         "voice_label": "Bruno", "voice_id": "voxcpm:v2:it-IT/Bruno",
         "source": {"site": "Wikisource", "url": "https://it.wikisource.org/wiki/X",
                    "ebook_url": "https://ws-export.example/?format=epub&page=X",
                    "license": "pubblico dominio", "edition": "Treves 1871"},
         "rights": {"eu_pd": True, "us_pd": True},
         "production": {"generated_at": "2026-12-12"},
         "chars": 184219,
         "cover": {"url": "https://files.example/covers/it/capinera.jpg",
                   "thumb": "https://files.example/covers/it/capinera-thumb.jpg"},
         "published_at": "2026-12-20",
         "file": {"url": "https://files.example/m4b/it/capinera.m4b", "bytes": 120_000_000,
                  "duration_s": 12600, "format": "M4B", "codec": "aac", "bitrate_kbps": 64,
                  "sample_rate": 48000, "channels": 1, "sha256": "ab" * 32,
                  "preview_url": "https://files.example/preview/it/capinera.m4a", "preview_s": 300,
                  "chapters": [{"title": "I", "start_s": 95}, {"title": "Introduzione", "start_s": 0}]}}
    b.update(over)
    return b


_COMING = {"book_id": "it-coming", "slug": "in-arrivo", "title": "In arrivo",
           "author": {"name": "Matilde Serao", "died": 1927, "sex": "f"}, "status": "coming",
           "est_duration_s": 19200}


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    def write(books, **doc):
        d = {"schema_version": 1, "lang": "it", "books": books}
        d.update(doc)
        (tmp_path / "it.json").write_text(json.dumps(d), encoding="utf-8")
        free_catalog.invalidate_cache()
    monkeypatch.setenv("ABM_FREE_CATALOG_SOURCE", str(tmp_path / "{lang}.json"))
    monkeypatch.setenv("ABM_FREE_CATALOG_TTL_SEC", "0")
    write([_book(), _COMING])
    yield write
    free_catalog.invalidate_cache()


@pytest.fixture
def client():
    audiobook_app.app.config["TESTING"] = True
    return audiobook_app.app.test_client()


# --- validazione --------------------------------------------------------------

def test_validate_rejects_unknown_schema_and_wrong_lang():
    with pytest.raises(ValueError):
        free_catalog.validate({"schema_version": 2, "lang": "it", "books": []}, "it")
    with pytest.raises(ValueError):
        free_catalog.validate({"schema_version": 1, "lang": "de", "books": []}, "it")
    with pytest.raises(ValueError):
        free_catalog.validate([], "it")


def test_validate_drops_malformed_books_and_duplicates():
    books = free_catalog.validate({"schema_version": 1, "lang": "it", "books": [
        _book(),
        _book(book_id="it-dup"),                        # stesso slug: scartato
        _book(slug="Slug Non Valido", book_id="it-x"),  # slug malformato
        _book(slug="senza-file", book_id="it-y", file=None),  # pubblicato senza file
        _book(slug="senza-autore", book_id="it-z", author={}),
        dict(_COMING),
        "non un libro",
    ]}, "it")
    assert [b["slug"] for b in books] == ["storia-di-una-capinera", "in-arrivo"]
    chapters = books[0]["file"]["chapters"]
    assert [c["start_s"] for c in chapters] == [0.0, 95.0]   # ordinati


def test_contract_sample_is_accepted_whole():
    # Contratto col repo abm-free-catalog (spec §6.3): stessa fixture e stesso
    # schema nei due repo; catalog_cli scrive cio' che lo schema descrive e qui
    # nessun campo dello schema va perso nella normalizzazione.
    fx = Path(__file__).parent / "fixtures" / "free_catalog"
    doc = json.loads((fx / "sample_it.json").read_text(encoding="utf-8"))
    schema = json.loads((fx / "catalog.schema.json").read_text(encoding="utf-8"))
    assert schema["properties"]["schema_version"]["const"] == free_catalog.SCHEMA_VERSION
    assert schema["properties"]["lang"]["enum"] == list(free_catalog.LANGS)
    books = free_catalog.validate(doc, "it")
    assert [b["book_id"] for b in books] == [b["book_id"] for b in doc["books"]]
    pub, raw = books[0], doc["books"][0]
    for key in ("voice_model", "voice_id", "voice_label", "description", "published_at"):
        assert pub[key] == raw[key], key
    assert pub["file"]["sha256"] == raw["file"]["sha256"]
    assert pub["file"]["preview_url"] == raw["file"]["preview_url"]
    assert [c["title"] for c in pub["file"]["chapters"]] == [c["title"] for c in raw["file"]["chapters"]]
    assert pub["source"]["ebook_url"] == raw["source"]["ebook_url"]
    assert books[1]["status"] == "coming" and books[1]["est_duration_s"] == doc["books"][1]["est_duration_s"]
    book_props = set(schema["$defs"]["book"]["properties"])
    assert book_props <= set(pub) | {"rights"}, book_props - set(pub)


def test_chapters_outside_the_file_are_dropped():
    f = free_catalog._valid_file({"url": "/x.m4b", "duration_s": 100,
                                  "chapters": [{"title": "a", "start_s": 0},
                                               {"title": "b", "start_s": 150},
                                               {"title": "c", "start_s": -1}]})
    assert [c["title"] for c in f["chapters"]] == ["a"]


def test_catalog_is_off_without_source(monkeypatch, client):
    monkeypatch.delenv("ABM_FREE_CATALOG_SOURCE", raising=False)
    free_catalog.invalidate_cache()
    assert free_catalog.books("it") is None
    assert client.get("/free-audiobooks/it/").status_code == 404


def test_unknown_language_is_404(catalog, client):
    assert free_catalog.books("fr") is None
    assert client.get("/free-audiobooks/fr/").status_code == 404


def test_bad_update_keeps_the_last_valid_copy(catalog, tmp_path):
    assert len(free_catalog.books("it")) == 2
    # Aggiornamento rotto pubblicato senza svuotare la cache: resta l'ultima copia.
    (tmp_path / "it.json").write_text('{"schema_version": 9}', encoding="utf-8")
    assert len(free_catalog.books("it")) == 2
    (tmp_path / "it.json").write_text("non e' JSON", encoding="utf-8")
    assert len(free_catalog.books("it")) == 2


# --- pagine -------------------------------------------------------------------

def test_hub_lists_books_with_status_and_escapes(catalog, client):
    catalog([_book(title='Capinera <script>alert(1)</script>'), _COMING])
    r = client.get("/free-audiobooks/it/")
    assert r.status_code == 200
    page = r.get_data(as_text=True)
    assert "<script>alert(1)" not in page
    assert "&lt;script&gt;" in page
    assert 'href="/free-audiobooks/it/storia-di-una-capinera/"' in page
    assert 'data-status="coming"' in page
    assert 'href="/free-audiobooks/it/in-arrivo/"' not in page   # in arrivo: niente link
    assert "/static/js/free_catalog.js?v=" in page


def test_index_lang_filter_survives_back_navigation():
    """Tornando dalla pagina di un libro il server rimette la lingua
    predefinita: la scelta dell'utente resta in sessionStorage e vince,
    anche "tutte" (richiesta utente 19/11/2026)."""
    js = (Path(free_catalog.__file__).parent / "static" / "js" / "free_catalog.js").read_text(encoding="utf-8")
    assert "sessionStorage.getItem(LANG_KEY)" in js
    assert "sessionStorage.setItem(LANG_KEY, langSel.value)" in js
    assert "saved !== null" in js                       # "" (tutte) e' una scelta
    # Ripristino prima del primo apply(), dentro try (storage negato).
    assert js.index("sessionStorage.getItem(LANG_KEY)") < js.rindex("apply();")


def test_index_promo_citypulse_text_in_ui_lang_link_in_catalog_lang(catalog, client):
    # Pagina per lingua: link alla versione italiana, testo nella lingua dell'interfaccia.
    page = client.get("/free-audiobooks/it/").get_data(as_text=True)
    assert 'class="fc-promo"' in page
    # Sempre in una nuova scheda.
    # Link pubblicitario: rel="sponsored" per i motori di ricerca.
    assert 'href="https://citypulse.center/it/" target="_blank" rel="sponsored noopener" hreflang="it"' in page
    assert "Scopri CityPulse" in page
    assert 'src="/static/img/citypulse.svg"' in page and "<i>city</i><b>pulse</b>" in page
    assert (Path(free_catalog.__file__).parent / "static" / "img" / "citypulse.svg").is_file()
    t = free_catalog._t("en")
    en = free_catalog.hub_html("it", "", ui="en")
    assert 'href="https://citypulse.center/it/"' in en and t["promo_citypulse_link"] in en
    # Indice unico: lingua del filtro, poi dell'interfaccia; senza versione, la radice.
    assert 'href="https://citypulse.center/it/"' in free_catalog.index_html("en", "", preset="it")
    assert 'href="https://citypulse.center/en/"' in free_catalog.index_html("en", "")
    zh = free_catalog.index_html("zh", "")
    assert 'href="https://citypulse.center/" target="_blank" rel="sponsored noopener">' in zh
    assert free_catalog._t("zh")["promo_citypulse_link"] in zh
    assert '<small class="fc-promo-label">Sponsor</small>' in page   # dichiarato pubblicita'
    assert f'<small class="fc-promo-label">{free_catalog._t("zh")["promo_label"]}</small>' in zh
    # Il banner sta sotto l'invito a creare il proprio audiolibro.
    assert page.index('class="fc-cta"') < page.index('class="fc-promo"')


def test_book_page_has_preview_download_and_app(catalog, client, monkeypatch):
    qr_di = []
    monkeypatch.setattr(audiobook_app, "_qr_data_uri",
                        lambda text: qr_di.append(text) or "data:image/png;base64,QR")
    r = client.get("/free-audiobooks/it/storia-di-una-capinera/")
    assert r.status_code == 200
    page = r.get_data(as_text=True)
    # Sul web solo l'anteprima: il file intero non va in un player.
    assert 'src="https://files.example/preview/it/capinera.m4a"' in page
    assert 'src="https://files.example/m4b/it/capinera.m4b"' not in page
    assert "I primi 5 minuti" in page
    # Niente elenco dei capitoli (decisione 05/11/2026): il numero resta fra i chip.
    assert "fc-chapters" not in page and "<time>" not in page and "data-t=" not in page
    assert "2 capitoli" in page
    assert 'href="/free-audiobooks/dl/it/storia-di-una-capinera.m4b"' in page
    assert qr_di and qr_di[0].endswith("/s/fc-it-capinera")   # il QR punta alla share
    assert 'src="data:image/png;base64,QR"' in page
    assert 'class="stores"' in page                    # badge degli store nell'invito
    assert "Apple Books" not in page
    assert '"@type": "Audiobook"' in page
    assert "<p>Secondo paragrafo.</p>" in page
    # Il motore compare solo nell'id voce dell'invito (?voice=); nel testo
    # della pagina resta il modello dichiarato (voice_model), mai il fornitore.
    low = page.lower().replace("voice=voxcpm%3a", "voice=")
    assert "gemini" not in low and "voxcpm" not in low and "runpod" not in low


def test_book_page_on_a_phone_shows_the_library_button_not_the_qr(catalog):
    page = free_catalog.book_html("it", "storia-di-una-capinera", "https://abm.test",
                                  lambda text: "data:image/png;base64,QR",
                                  app_url=lambda url: url.replace("https://", "abm://"))
    assert 'href="abm://abm.test/s/fc-it-capinera"' in page
    assert "Scarica nella libreria" in page
    assert "data:image/png;base64,QR" not in page          # il QR serve solo dal computer
    assert "Su Android e iOS il file M4B si apre con l&#x27;app Audiobook Maker &amp; Player." in page


def test_book_page_from_a_computer_shows_the_qr(catalog):
    page = free_catalog.book_html("it", "storia-di-una-capinera", "https://abm.test",
                                  lambda text: "data:image/png;base64,QR",
                                  app_url=lambda url: "")
    assert 'src="data:image/png;base64,QR"' in page
    assert "Scarica nella libreria" not in page


@pytest.mark.parametrize("ua, atteso", [
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)",
     'href="abm://localhost:5601/s/fc-it-capinera"'),
    ("Mozilla/5.0 (Linux; Android 15; Pixel 9)",
     'href="intent://localhost:5601/s/fc-it-capinera#Intent;scheme=abm;'
     'package=it.abm.audiobook_maker_mobile;'
     'S.browser_fallback_url=http%3A%2F%2Flocalhost%3A5601%2Fs%2Ffc-it-capinera;end"'),
])
def test_the_route_uses_abm_deep_links_per_platform(catalog, client, monkeypatch, ua, atteso):
    # Gli stessi link della pagina di download: abm:// su iOS, intent:// con la
    # pagina degli store come ripiego su Android.
    monkeypatch.setattr(audiobook_app, "BASE_URL", "http://localhost:5601")
    r = client.get("/free-audiobooks/it/storia-di-una-capinera/", headers={"User-Agent": ua})
    page = r.get_data(as_text=True)
    assert atteso.replace("&", "&amp;") in page or atteso in page
    assert "User-Agent" in r.headers.get("Vary", "")


_IPAD_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
            "(KHTML, like Gecko)")


def test_inside_the_app_on_ipad_the_library_button_shows(catalog, client, monkeypatch):
    # Su iPad la WebView dell'app si presenta come un Mac: senza il parametro
    # dell'app la pagina mostrerebbe il QR e solo «Scarica M4B».
    monkeypatch.setattr(audiobook_app, "BASE_URL", "http://localhost:5601")
    url = "/free-audiobooks/it/storia-di-una-capinera/"
    page = client.get(url, headers={"User-Agent": _IPAD_UA}).get_data(as_text=True)
    assert "abm://" not in page
    r = client.get(url + "?utm_source=app&app_platform=ios", headers={"User-Agent": _IPAD_UA})
    assert 'href="abm://localhost:5601/s/fc-it-capinera"' in r.get_data(as_text=True)
    cookie = r.headers.get("Set-Cookie", "")
    assert "abm_app=ios" in cookie and "Path=/free-audiobooks" in cookie
    assert "public" not in r.headers.get("Cache-Control", "")


def test_the_app_cookie_keeps_the_button_on_later_pages(catalog, client, monkeypatch):
    # Le pagine aperte dai link del catalogo non hanno piu' il parametro.
    monkeypatch.setattr(audiobook_app, "BASE_URL", "http://localhost:5601")
    client.set_cookie("abm_app", "ios", path="/free-audiobooks")
    r = client.get("/free-audiobooks/it/storia-di-una-capinera/",
                   headers={"User-Agent": _IPAD_UA})
    assert 'href="abm://localhost:5601/s/fc-it-capinera"' in r.get_data(as_text=True)
    assert "abm_app=" not in " ".join(r.headers.getlist("Set-Cookie"))


def test_unknown_app_platform_is_ignored(catalog, client):
    r = client.get("/free-audiobooks/it/storia-di-una-capinera/?app_platform=web",
                   headers={"User-Agent": _IPAD_UA})
    assert "abm://" not in r.get_data(as_text=True)
    assert "abm_app=" not in " ".join(r.headers.getlist("Set-Cookie"))


def test_book_page_without_preview_has_no_audio(catalog, client):
    b = _book()
    b["file"] = {k: v for k, v in b["file"].items() if k not in ("preview_url", "preview_s")}
    catalog([b])
    page = client.get("/free-audiobooks/it/storia-di-una-capinera/").get_data(as_text=True)
    assert "<audio" not in page and 'id="fc-app"' in page


def test_preview_needs_url_and_positive_length():
    f = free_catalog._valid_file({"url": "/x.m4b", "duration_s": 100,
                                  "preview_url": "javascript:alert(1)", "preview_s": 60})
    assert f["preview_url"] == "" and f["preview_s"] == 0
    f = free_catalog._valid_file({"url": "/x.m4b", "duration_s": 100,
                                  "preview_url": "/p.m4a", "preview_s": 0})
    assert f["preview_url"] == ""


def test_book_page_without_qr_has_no_broken_image(catalog, client, monkeypatch):
    monkeypatch.setattr(audiobook_app, "_qr_data_uri", lambda text: "")
    page = client.get("/free-audiobooks/it/storia-di-una-capinera/").get_data(as_text=True)
    assert 'src=""' not in page


def test_coming_and_unknown_books_are_404(catalog, client):
    assert client.get("/free-audiobooks/it/in-arrivo/").status_code == 404
    assert client.get("/free-audiobooks/it/nessuno/").status_code == 404


def test_libro_appena_pubblicato_si_apre_senza_aspettare_il_ttl(catalog, client, monkeypatch, tmp_path):
    monkeypatch.setenv("ABM_FREE_CATALOG_TTL_SEC", "600")
    letture, adesso, fetch = [], [1000.0], free_catalog._fetch
    monkeypatch.setattr(free_catalog, "_fetch", lambda src: letture.extend([src] * src.endswith("it.json")) or fetch(src))
    monkeypatch.setattr(free_catalog.time, "monotonic", lambda: adesso[0])
    assert client.get("/free-audiobooks/it/").status_code == 200 and len(letture) == 1
    nuovo = _book(book_id="it-via-paal", slug="i-ragazzi-di-via-paal", title="I ragazzi di via Paal")
    (tmp_path / "it.json").write_text(json.dumps({"schema_version": 1, "lang": "it", "books": [_book(), nuovo]}),
                                      encoding="utf-8")
    url = "/free-audiobooks/it/i-ragazzi-di-via-paal/"
    adesso[0] += free_catalog.MISS_RELOAD_SEC - 1       # copia fresca: niente rilettura a ogni indirizzo a caso
    r = client.get(url)
    assert r.status_code == 404 and r.headers["Cache-Control"] == "no-store" and len(letture) == 1
    adesso[0] += 2
    assert client.get(url).status_code == 200 and len(letture) == 2
    # la rilettura vale anche per l'indice; un libro noto e uno slug impossibile non ne chiedono altre
    adesso[0] += free_catalog.MISS_RELOAD_SEC + 1
    assert "i-ragazzi-di-via-paal" in client.get("/free-audiobooks/it/").get_data(as_text=True)
    assert client.get(url).status_code == 200
    assert client.get("/free-audiobooks/it/Non_Uno_Slug/").status_code == 404 and len(letture) == 2


def test_list_shows_covers_and_hm_durations_not_death_dates(catalog, client):
    catalog([_book(published_at="2026-01-10"), dict(_COMING)])
    page = client.get("/free-audiobooks/it/").get_data(as_text=True)
    assert 'src="https://files.example/covers/it/capinera-thumb.jpg"' in page
    assert ">3:30<" in page          # pubblicato: durata reale ore:minuti
    assert ">~5:20<" in page         # in arrivo: stima
    assert "1922" not in page and "1927" not in page and "†" not in page
    assert 'class="fc-shelf"' not in page   # pubblicato da mesi: non e' fra i nuovi
    # La lingua di lettura in evidenza su ogni scheda (nome nella lingua stessa);
    # la durata resta leggera accanto all'autore.
    assert page.count('class="fc-lang" title="Lingua di lettura: Italiano"') == 2
    assert page.count('class="fc-dur"') == 2 and "fc-lang-dur" not in page


def test_scaffale_dei_nuovi_solo_per_i_libri_degli_ultimi_tre_giorni(catalog, client):
    from datetime import date, datetime, timedelta, timezone
    today = datetime.now(timezone.utc).date()
    catalog([_book(published_at=today.isoformat()),
             _book(book_id="it-vecchio", slug="vecchio", title="Vecchio",
                   published_at=(today - timedelta(days=10)).isoformat()), dict(_COMING)])
    page = client.get("/free-audiobooks/it/").get_data(as_text=True)
    start = page.index('class="fc-shelf"')
    shelf = page[start:page.index("</section>", start)]
    assert "Nuovi audiolibri aggiunti al catalogo!" in page and "Disponibili ora" not in page
    # Su telefono il titolo lungo lascia il posto a quello breve (CSS).
    assert ('<h2><span class="fc-wide">Nuovi audiolibri aggiunti al catalogo!</span>'
            '<span class="fc-narrow" data-short="Novità!"></span></h2>') in shelf
    assert "storia-di-una-capinera" in shelf and "/vecchio/" not in shelf
    # Frecce al posto della barra: nascoste finche' il JS non sa se servono.
    assert re.search(r'<button[^>]*fc-shelf-prev[^>]*aria-label="Libri precedenti" hidden>', shelf)
    assert re.search(r'<button[^>]*fc-shelf-next[^>]*aria-label="Libri successivi" hidden>', shelf)
    # Badge: "Novita'" sul libro nuovo, niente sul vecchio, "In arrivo" sull'annunciato.
    cards = {m.group(1): m.group(0) for m in re.finditer(r'<article class="fc-card"[^>]*data-search="([^"]*)".*?</article>', page, flags=re.S)}
    badge = lambda key: next((re.findall(r'class="fc-badge">([^<]*)<', c) for k, c in cards.items() if key in k), None)
    assert badge("capinera") == ["Novità"] and badge("vecchio") == [] and badge("in arrivo") == ["In arrivo"]
    assert "Disponibile<" not in page
    items = [("it", {"status": "published", "published_at": d}) for d in
             ("2026-11-05", "2026-11-02", "2026-11-01", "2026-11-09", "", "x")]
    got = free_catalog.new_books(items, today=date(2026, 11, 5))
    assert [b["published_at"] for _, b in got] == ["2026-11-05", "2026-11-02"]


def test_anno_di_pubblicazione_accanto_all_autore_non_fra_i_chip(catalog, client):
    catalog([_book()])
    page = client.get("/free-audiobooks/it/storia-di-una-capinera/").get_data(as_text=True)
    assert '<p class="fc-author">Giovanni Verga <span>(1871)</span></p>' in page
    chips = page[page.index('<ul class="fc-chips">'):]
    assert "<li>1871</li>" not in chips[:chips.index("</ul>")]


def test_book_without_cover_falls_back_to_initials(catalog, client):
    catalog([_book(cover=None)])
    page = client.get("/free-audiobooks/it/storia-di-una-capinera/").get_data(as_text=True)
    assert "fc-noimg" in page and "--cover:" not in page


def test_book_page_has_full_details_and_source_ebook(catalog, client, monkeypatch):
    monkeypatch.setattr(audiobook_app, "_qr_data_uri", lambda text: "")
    page = client.get("/free-audiobooks/it/storia-di-una-capinera/").get_data(as_text=True)
    assert 'id="fc-scheda"' in page
    for text in ("184.219 caratteri", "64 kbps · 48 kHz · mono", "M4B · AAC", "Treves 1871",
                 "Bruno (voce sintetica)", "12/12/2026", "20/12/2026", "1840–1922",
                 "<code>it-capinera</code>", "abababababababab…"):
        assert text in page, text
    assert 'href="https://ws-export.example/?format=epub&amp;page=X"' in page
    assert 'href="https://it.wikisource.org/wiki/X"' in page
    assert 'src="https://files.example/covers/it/capinera.jpg"' in page
    assert "--cover:url(" in page


def test_unsafe_urls_are_dropped():
    b = free_catalog._valid_book(_book(cover={"url": "javascript:alert(1)",
                                              "thumb": "https://x/a b.jpg"},
                                       source={"site": "S", "url": "https://x/'), url(evil"}))
    assert b["cover"] == {"url": "", "thumb": ""}
    assert b["source"]["url"] == ""


def test_scheda_uses_gendered_death_year_when_birth_is_missing(catalog):
    t = free_catalog._t("it")
    assert free_catalog._life({"died": 1927, "sex": "f"}, t) == "morta nel 1927"
    assert free_catalog._life({"died": 1922}, t) == "morto nel 1922"
    assert free_catalog._years({"died": 1922}) == ""


def test_sitemap_lists_hub_and_published_books_only(catalog):
    entries = free_catalog.sitemap_entries("https://x")
    locs = [e[0] for e in entries]
    assert locs == ["https://x/free-audiobooks/",
                    "https://x/free-audiobooks/it/",
                    "https://x/free-audiobooks/it/storia-di-una-capinera/"]
    assert entries[2][1] == "2026-12-20"
    monkeypatch_base = routes_pages._cfg["base_url"]
    try:
        routes_pages._cfg["base_url"] = lambda: "https://x"
        xml = routes_pages.sitemap_xml()
    finally:
        routes_pages._cfg["base_url"] = monkeypatch_base
    assert "<loc>https://x/free-audiobooks/it/storia-di-una-capinera/</loc>" in xml
    assert "in-arrivo" not in xml


def test_sitemap_without_catalog_has_no_entries(monkeypatch):
    monkeypatch.delenv("ABM_FREE_CATALOG_SOURCE", raising=False)
    free_catalog.invalidate_cache()
    assert free_catalog.sitemap_entries("https://x") == []


def test_local_files_route_only_in_development(client, tmp_path, monkeypatch):
    (tmp_path / "covers").mkdir()
    (tmp_path / "covers" / "a.jpg").write_bytes(b"JPEGDATA")
    monkeypatch.delenv("ABM_FREE_CATALOG_FILES_DIR", raising=False)
    assert client.get("/free-audiobooks/files/covers/a.jpg").status_code == 404
    monkeypatch.setenv("ABM_FREE_CATALOG_FILES_DIR", str(tmp_path))
    r = client.get("/free-audiobooks/files/covers/a.jpg")
    assert r.status_code == 200 and r.data == b"JPEGDATA"
    assert client.get("/free-audiobooks/files/../secret.txt").status_code == 404


def _secondo_catalogo(tmp_path, lang, books):
    (tmp_path / f"{lang}.json").write_text(json.dumps(
        {"schema_version": 1, "lang": lang, "books": books}), encoding="utf-8")
    free_catalog.invalidate_cache()


def _libro_en(**over):
    return _book(book_id="en-moby", slug="moby-dick", title="Moby Dick",
                 author={"name": "Herman Melville", "died": 1891}, **over)


def test_book_promo_citypulse_only_on_non_italian_books(catalog, client, tmp_path, monkeypatch):
    _secondo_catalogo(tmp_path, "en", [_libro_en()])
    qr = lambda text: ""
    # Libri italiani: uno solo dei tre prodotti italiani per pagina, a sorte,
    # in italiano con qualunque interfaccia.
    prodotti = (("https://babel.nextsw.it/", "Scopri Babel"),
                ("https://www.timewise.it/", "Scopri TimeWise"),
                ("https://www.vigilio.eu/", "Scopri Vigilio"))
    for n, (href, link) in enumerate(prodotti):
        with monkeypatch.context() as sorte:
            sorte.setattr(free_catalog.random, "choice", lambda seq, n=n: seq[n])
            for ui in ("it", "en"):
                it = free_catalog.book_html("it", "storia-di-una-capinera", "", qr, ui=ui)
                assert it.count('<aside class="fc-promo" lang="it">') == 1 and "citypulse.center" not in it
                assert it.count('<small class="fc-promo-label">Sponsor</small>') == 1   # dichiarato pubblicita'
                assert f'href="{href}" target="_blank" rel="sponsored noopener" hreflang="it"' in it and link in it
                assert not any(h in it for h, _ in prodotti if h != href)
                assert it.index('class="fc-promo"') < it.index('class="fc-player"')
    # Senza pilotare la sorte escono tutti e tre.
    usciti = {h for _ in range(200) for h, _l in prodotti
              if f'href="{h}"' in free_catalog._it_promo()}
    assert len(usciti) == 3
    static = Path(free_catalog.__file__).parent
    for src in re.findall(r'src="(/static/img/[^"]+)"', "".join(p[2] for p in free_catalog._IT_PROMOS)):
        assert (static / src.lstrip("/")).is_file()
    page = free_catalog.book_html("en", "moby-dick", "", qr)
    assert 'href="https://citypulse.center/en/" target="_blank" rel="sponsored noopener" hreflang="en"' in page
    assert free_catalog._t("en")["promo_citypulse_link"] in page
    # Sopra l'anteprima.
    assert page.index('class="fc-promo"') < page.index('class="fc-player"')
    # Testo nella lingua scelta per la pagina, link alla lingua del libro.
    fr = free_catalog.book_html("en", "moby-dick", "", qr, ui="fr")
    assert free_catalog._t("fr")["promo_citypulse_link"] in fr
    assert 'href="https://citypulse.center/en/"' in fr


def test_l_indice_e_unico_con_tutte_le_lingue(catalog, client, tmp_path):
    _secondo_catalogo(tmp_path, "en", [_libro_en()])
    r = client.get("/free-audiobooks/", headers={"Accept-Language": "en-US,en;q=0.9"})
    assert r.status_code == 200 and "Accept-Language" in r.headers.get("Vary", "")
    page = r.get_data(as_text=True)
    assert 'data-lang="it"' in page and 'data-lang="en"' in page
    assert 'href="/free-audiobooks/en/moby-dick/"' in page
    assert '<option value="en" data-short="EN" selected>English</option>' in page   # lingua dell'utente
    assert '<link rel="canonical" href="' in page and '/free-audiobooks/"' in page


def test_filtro_su_tutte_se_la_lingua_dell_utente_non_ha_libri(catalog, client):
    page = client.get("/free-audiobooks/", headers={"Accept-Language": "fr-FR"}).get_data(as_text=True)
    assert '<option value="" data-short="Toutes" selected>' in page
    page = client.get("/free-audiobooks/?lang=it", follow_redirects=True).get_data(as_text=True)
    assert '<option value="it" data-short="IT" selected>Italiano</option>' in page


def test_lingua_preimpostata_con_libri_pubblicati_o_in_arrivo(catalog, tmp_path):
    _secondo_catalogo(tmp_path, "en", [_libro_en(status="coming")])
    assert free_catalog.preset_lang(["en", "it"]) == "en"          # solo in arrivo: basta
    assert free_catalog.preset_lang(["pt-BR"]) == ""                # nessun libro: tutte
    assert free_catalog.preset_lang(["fr", "it"]) == "it"


def test_pagina_di_lingua_filtra_sulla_lingua_dell_interfaccia(catalog, client, tmp_path):
    _secondo_catalogo(tmp_path, "nl", [_book(book_id="nl-max", slug="max-havelaar", title="Max Havelaar",
                                             author={"name": "Multatuli", "died": 1887}, status="coming")])
    page = client.get("/free-audiobooks/it/").get_data(as_text=True)          # di default la lingua della pagina
    assert '<option value="it" data-short="IT" selected>' in page
    page = client.get("/free-audiobooks/it/?lang=nl", follow_redirects=True).get_data(as_text=True)
    assert '<option value="nl" data-short="NL" selected>' in page
    page = client.get("/free-audiobooks/it/?lang=fr", follow_redirects=True).get_data(as_text=True)   # niente libri in francese
    assert '<option value="" data-short="Toutes" selected>' in page
    # La scelta resta nel cookie: la stessa pagina senza ?lang resta in francese.
    page = client.get("/free-audiobooks/it/").get_data(as_text=True)
    assert '<option value="" data-short="Toutes" selected>' in page


def test_la_pagina_per_lingua_resta_per_la_seo(catalog, client, tmp_path):
    _secondo_catalogo(tmp_path, "en", [_libro_en()])
    page = client.get("/free-audiobooks/en/").get_data(as_text=True)
    assert '<option value="en" data-short="EN" selected>English</option>' in page
    assert 'data-lang="it"' in page                         # stesso catalogo unico
    assert '/free-audiobooks/en/"' in page                  # canonical della lingua
    assert client.get("/free-audiobooks/xx/").status_code == 404


# --- download e import nell'app -----------------------------------------------

def test_download_is_counted_and_redirected(catalog, client, monkeypatch):
    seen = []
    monkeypatch.setattr(audiobook_app, "_log_activity", lambda *a, **k: seen.append((a, k)))
    r = client.get("/free-audiobooks/dl/it/storia-di-una-capinera.m4b")
    assert r.status_code == 302
    assert r.headers["Location"] == "https://files.example/m4b/it/capinera.m4b"
    assert seen and seen[0][0][2] == "FREE_CATALOG_DL" and seen[0][0][1] == "it-capinera"
    assert client.get("/free-audiobooks/dl/it/in-arrivo.m4b").status_code == 404


def test_share_claim_resolves_catalog_token(catalog, client):
    r = client.get("/api/share/claim/fc-it-capinera")
    assert r.status_code == 200
    d = r.get_json()
    assert d["download_url"].endswith("/s/fc-it-capinera/dl")
    assert d["filename"] == "Storia_di_una_capinera_-_Giovanni_Verga.m4b"
    assert d["ttl_sec_remaining"] > 0
    assert client.get("/api/share/claim/fc-it-coming").status_code == 404
    assert client.get("/api/share/claim/fc-it-nessuno").status_code == 404


def test_share_download_redirects_catalog_token(catalog, client, monkeypatch):
    seen = []
    monkeypatch.setattr(audiobook_app, "_log_activity", lambda *a, **k: seen.append((a, k)))
    r = client.get("/s/fc-it-capinera/dl")
    assert r.status_code == 302
    assert r.headers["Location"] == "https://files.example/m4b/it/capinera.m4b"
    assert seen[0][0][2] == "FREE_CATALOG_APP"


def test_share_token_helpers(catalog):
    b = free_catalog.book("it", "storia-di-una-capinera")
    assert free_catalog.share_token(b) == "fc-it-capinera"
    assert free_catalog.book_for_share_token("fc-it-capinera")["slug"] == b["slug"]
    assert free_catalog.book_for_share_token("fc-it-coming") is None
    assert free_catalog.book_for_share_token("altro") is None
    assert free_catalog.book_for_share_token(None) is None
    assert free_catalog.file_name(_book(title='A/B: "c"')) == "A_B_c_-_Giovanni_Verga.m4b"


# --- JSON-LD ------------------------------------------------------------------

@pytest.mark.parametrize("seconds,expected", [(12600, "PT3H30M"), (30, "PT1M"),
                                              (3600, "PT1H"), (0, "PT1M"), (5430, "PT1H31M")])
def test_iso_duration(seconds, expected):
    assert seo_ld.iso_duration(seconds) == expected


def test_audiobook_ld_is_free_and_has_no_reader():
    ld = seo_ld.audiobook_ld(name="T", author="A", in_lang="it", url="https://x/t/",
                             content_url="https://x/t.m4b", duration_s=600,
                             description="d", date_published="2026-12-20", base="https://x")
    assert ld["@type"] == "Audiobook" and ld["isAccessibleForFree"] is True
    assert ld["offers"]["price"] == "0" and ld["duration"] == "PT10M"
    assert ld["author"] == {"@type": "Person", "name": "A"}
    assert "readBy" not in ld and ld["datePublished"] == "2026-12-20"


def test_la_voce_nella_scheda_porta_il_modello_tts(catalog):
    catalog([_book(voice_label="Sulafat", voice_model="Gemini 3.8")])
    page = free_catalog.book_html("it", "storia-di-una-capinera", "https://abm.test",
                                  lambda text: "data:image/png;base64,QR")
    assert "Sulafat (voce sintetica TTS PREMIUM Gemini 3.8)" in page
    assert "Letto da Sulafat (TTS PREMIUM Gemini 3.8)" in page


def test_senza_modello_la_voce_resta_com_era(catalog):
    page = free_catalog.book_html("it", "storia-di-una-capinera", "https://abm.test",
                                  lambda text: "data:image/png;base64,QR")
    assert "Bruno (voce sintetica)" in page and "TTS PREMIUM" not in page


def test_la_scheda_ha_la_scritta_di_ritorno_solo_in_fondo(catalog):
    # In testa c'e' la freccia nella barra fissa: la scritta la ripeteva.
    page = free_catalog.book_html("it", "storia-di-una-capinera", "https://abm.test",
                                  lambda text: "data:image/png;base64,QR")
    link = '<a href="/free-audiobooks/it/">← Torna al catalogo</a>'
    assert page.count(link) == 1
    assert page.index(link) > page.index('id="fc-scheda"') and 'class="fc-head-back"' in page


def test_l_invito_apre_abm_con_la_voce_del_libro(catalog):
    page = free_catalog.book_html("it", "storia-di-una-capinera", "https://abm.test",
                                  lambda text: "data:image/png;base64,QR")
    assert ('href="/?voice=voxcpm%3Av2%3Ait-IT%2FBruno&amp;utm_source=catalog'
            '&amp;utm_campaign=it-storia-di-una-capinera"') in page


def test_voce_con_lettere_accentate_resta_nell_invito(catalog):
    catalog([_book(voice_id="voxcpm:v2:pt-BR/Patrícia")])
    page = free_catalog.book_html("it", "storia-di-una-capinera", "https://abm.test",
                                  lambda text: "data:image/png;base64,QR")
    assert 'href="/?voice=voxcpm%3Av2%3Apt-BR%2FPatr%C3%ADcia&amp;utm_source=catalog' in page


def test_voce_pocket_resta_nell_invito(catalog):
    catalog([_book(voice_id="pocket:v1:it-IT/Bruno")])
    page = free_catalog.book_html("it", "storia-di-una-capinera", "https://abm.test",
                                  lambda text: "data:image/png;base64,QR")
    assert 'href="/?voice=pocket%3Av1%3Ait-IT%2FBruno&amp;utm_source=catalog' in page


def test_voce_malformata_l_invito_resta_senza_voce(catalog):
    catalog([_book(voice_id="javascript:alert(1)")])
    page = free_catalog.book_html("it", "storia-di-una-capinera", "https://abm.test",
                                  lambda text: "data:image/png;base64,QR")
    assert "voice=" not in page and "utm_source=catalog" in page


def test_il_link_del_libro_senza_app_invita_a_installarla(catalog, client):
    r = client.get("/s/fc-it-capinera", headers={"Accept-Language": "de-DE,de;q=0.9"})
    page = r.get_data(as_text=True)
    assert r.status_code == 200
    assert "Dieses Hörbuch in der App hören" in page
    assert "Storia di una capinera" in page and "Giovanni Verga" in page
    page = client.get("/s/fc-it-capinera", headers={"Accept-Language": "zh-CN"}).get_data(as_text=True)
    assert "Ascolta questo audiolibro nell&#x27;app" in page          # lingua del libro


def test_libro_ritirato_resta_la_pagina_generica(catalog, client):
    page = client.get("/s/fc-it-ritirato", headers={"Accept-Language": "it"}).get_data(as_text=True)
    assert "importare il processo" in page


def test_le_pagine_per_lingua_si_dichiarano_alternative(catalog, client, tmp_path):
    _secondo_catalogo(tmp_path, "en", [_libro_en()])
    page = client.get("/free-audiobooks/it/").get_data(as_text=True)
    assert '<link rel="alternate" hreflang="it" href="' in page and '/free-audiobooks/it/">' in page
    assert '<link rel="alternate" hreflang="en" href="' in page
    assert 'hreflang="x-default"' in page
    assert '<link rel="alternate" hreflang="de"' not in page   # de senza catalogo (i link del selettore non contano)


# --- bucket privato (decisione utente 05/11/2026) ------------------------------

_FILES = "/free-audiobooks/files"


@pytest.fixture
def bucket_catalog(monkeypatch):
    """Catalogo sul bucket privato: R2 finto e file con URL relativi."""
    b = _book(cover={"url": f"{_FILES}/covers/it/storia-di-una-capinera.jpg",
                     "thumb": f"{_FILES}/covers/it/storia-di-una-capinera-thumb.jpg"})
    b["file"] = dict(b["file"], url=f"{_FILES}/m4b/it/storia-di-una-capinera.m4b",
                     preview_url=f"{_FILES}/preview/it/storia-di-una-capinera.m4a")
    doc = {"schema_version": 1, "lang": "it", "books": [b]}
    signed, read = [], []

    def get_bytes(key, bucket=None):
        read.append((bucket, key))
        return json.dumps(doc).encode("utf-8") if key == "catalog/it.json" else None

    def presign(key, download_name=None, ttl=None, bucket=None):
        signed.append((bucket, key, download_name))
        return f"https://r2.example/{bucket}/{key}?sig=1"
    for name in ("ABM_FREE_CATALOG_SOURCE", "ABM_FREE_CATALOG_FILES_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ABM_FREE_CATALOG_BUCKET", "catalogo-abm")
    monkeypatch.setenv("ABM_FREE_CATALOG_TTL_SEC", "0")
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: True)
    monkeypatch.setattr(storage_backend, "get_bytes", get_bytes)
    monkeypatch.setattr(storage_backend, "presigned_get_url", presign)
    free_catalog.invalidate_cache()
    yield signed, read
    free_catalog.invalidate_cache()


def test_catalogo_dal_bucket_e_file_con_url_firmati(bucket_catalog, client, monkeypatch):
    signed, read = bucket_catalog
    monkeypatch.setattr(audiobook_app, "_log_activity", lambda *a, **k: None)
    assert [b["slug"] for b in free_catalog.books("it")] == ["storia-di-una-capinera"]
    assert ("catalogo-abm", "catalog/it.json") in read

    r = client.get(f"{_FILES}/covers/it/storia-di-una-capinera.jpg")
    assert r.status_code == 302
    assert r.headers["Location"] == "https://r2.example/catalogo-abm/covers/it/storia-di-una-capinera.jpg?sig=1"
    assert f"max-age={free_catalog.FILE_REDIRECT_MAX_AGE}" in r.headers["Cache-Control"]
    # Si firmano solo i file che scrive catalog_cli, non il resto del bucket.
    assert client.get(f"{_FILES}/catalog/it.json").status_code == 404
    assert client.get(f"{_FILES}/m4b/it/x.mp3").status_code == 404

    book = free_catalog.book("it", "storia-di-una-capinera")
    for url in ("/free-audiobooks/dl/it/storia-di-una-capinera.m4b", "/s/fc-it-capinera/dl"):
        r = client.get(url)
        assert r.status_code == 302, url
        assert r.headers["Location"].startswith("https://r2.example/catalogo-abm/m4b/it/"), url
        assert signed[-1][2] == free_catalog.file_name(book)        # "<Titolo> - <Autore>.m4b"

    page = client.get("/free-audiobooks/it/storia-di-una-capinera/").get_data(as_text=True)
    og = re.search(r"<meta[^>]+og:image[^>]*>", page).group(0)
    assert 'content="http' in og and "/covers/it/storia-di-una-capinera.jpg" in og


def test_senza_r2_il_bucket_non_accende_il_catalogo(monkeypatch):
    for name in ("ABM_FREE_CATALOG_SOURCE", "ABM_FREE_CATALOG_FILES_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ABM_FREE_CATALOG_BUCKET", "catalogo-abm")
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: False)
    free_catalog.invalidate_cache()
    assert free_catalog.files_bucket() == ""
    assert free_catalog.bucket_file_url("covers/it/x.jpg") is None


def test_home_ha_la_faq_del_catalogo_con_il_link(client):
    # FAQ della home (i18n/ui/, pre-riempita lato server), la prima della
    # card, e pagina /faq/ con il link cliccabile.
    # Il link porta all'indice della lingua della pagina, se il catalogo la ha;
    # l'elenco delle lingue comprende il francese (26/11/2026).
    french = {"it": "francese", "en": "French", "fr": "le français", "es": "francés",
              "de": "Französisch", "zh": "法语", "hi": "फ़्रेंच",
              "ja": "フランス語", "ko": "프랑스어"}
    for lang in i18n.LANGS:
        href = page_brand.catalog_href(lang)
        page = client.get(f"/{lang}/", follow_redirects=True).get_data(as_text=True)
        m = re.search(r'data-t="faq_catalog_a">(.*?)</div>', page, flags=re.S)
        assert m and f"href='{href}'" in m.group(1), lang
        assert french[lang] in m.group(1), lang
        card = page[page.index('class="resources-card faq-card"'):]
        assert re.search(r'<summary data-t="(\w+)"', card).group(1) == "faq_catalog_q", lang
        faq = client.get(f"/faq/{lang}/").get_data(as_text=True)
        assert f'<a href="https://audiobook-maker.com{href}">' in faq, lang
        assert french[lang] in faq, lang
        assert '<a href="https://play.google.com/store/apps/details?id=it.abm.audiobook_maker_mobile"' \
               ' target="_blank" rel="noopener">' in faq, lang


def test_linkify_lascia_fuori_la_punteggiatura():
    import page_brand
    out = page_brand.linkify("vedi (https://alternativeto.net/software/x/about/). Fine")
    assert out == ('vedi (<a href="https://alternativeto.net/software/x/about/" target="_blank" '
                   'rel="noopener">https://alternativeto.net/software/x/about/</a>). Fine')
    # In giapponese il testo segue il link senza spazio.
    assert page_brand.linkify("カタログ（https://x.jp/a/）では") == (
        'カタログ（<a href="https://x.jp/a/" target="_blank" rel="noopener">https://x.jp/a/</a>）では')
    assert page_brand.linkify("nessun link &amp; basta") == "nessun link &amp; basta"


def test_csp_ammette_lo_storage_per_copertine_e_anteprime(client, monkeypatch):
    # Dopo il 302 di /free-audiobooks/files/ l'immagine e l'audio arrivano dallo
    # storage R2: senza la sua origine nella CSP il browser li blocca (05/11/2026).
    monkeypatch.setenv("ABM_S3_ENDPOINT", "https://acct.r2.cloudflarestorage.com")
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: True)
    csp = client.get("/it/").headers["Content-Security-Policy"]
    img = next(d for d in csp.split(";") if d.strip().startswith("img-src"))
    media = next(d for d in csp.split(";") if d.strip().startswith("media-src"))
    assert "https://acct.r2.cloudflarestorage.com" in img and "https://acct.r2.cloudflarestorage.com" in media
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: False)
    assert "cloudflarestorage" not in client.get("/it/").headers["Content-Security-Policy"]


def test_selettore_della_lingua_della_pagina(catalog, client):
    # Solo le lingue con tutti i testi del catalogo; la scelta resta nel cookie.
    assert free_catalog.ui_langs()[:2] == ["it", "en"]
    page = client.get("/free-audiobooks/", headers={"Accept-Language": "it"}).get_data(as_text=True)
    sw = re.search(r'<details class="fc-uilang">.*?</details>', page, flags=re.S).group(0)
    assert 'href="/free-audiobooks/?lang=en"' in sw and 'href="/free-audiobooks/?lang=it"' in sw
    assert re.search(r'lang="it" aria-current="true">Italiano<', sw)

    r = client.get("/free-audiobooks/it/storia-di-una-capinera/?lang=en")
    assert r.status_code == 301 and "abm_lang=en" in r.headers.get("Set-Cookie", "")
    assert r.headers["Location"].endswith("/free-audiobooks/it/storia-di-una-capinera/")
    r = client.get("/free-audiobooks/it/storia-di-una-capinera/")
    html = r.get_data(as_text=True)
    assert '<html lang="en">' in html
    assert 'href="/free-audiobooks/it/storia-di-una-capinera/?lang=it" rel="nofollow"' in html
    # Senza scelta la scheda resta nella lingua del libro; col cookie segue la scelta.
    assert '<html lang="it">' in audiobook_app.app.test_client().get(
        "/free-audiobooks/it/storia-di-una-capinera/").get_data(as_text=True)
    assert '<html lang="en">' in client.get("/free-audiobooks/it/").get_data(as_text=True)
    assert "Cookie" in r.headers["Vary"]


@pytest.mark.parametrize("url", ["/free-audiobooks/", "/free-audiobooks/it/",
                                 "/free-audiobooks/it/storia-di-una-capinera/"])
def test_ogni_pagina_del_catalogo_ha_un_solo_url(catalog, url):
    # ?lang= non e' una pagina a se': 301 all'URL pulito, senza cache (Search
    # Console scansionava le varianti e lasciava le schede vere non indicizzate;
    # col 302 teneva indicizzate le varianti gia' viste).
    c = audiobook_app.app.test_client()
    r = c.get(f"{url}?lang=pt")
    assert r.status_code == 301 and r.headers["Location"].endswith(url)
    assert r.headers["Cache-Control"] == "no-store"
    assert "abm_lang=pt" in r.headers.get("Set-Cookie", "")
    assert '<html lang="pt">' in c.get(url).get_data(as_text=True)
    # Lingua sconosciuta: stesso redirect, nessun cookie.
    r = audiobook_app.app.test_client().get(f"{url}?lang=zz")
    assert r.status_code == 301 and r.headers["Location"].endswith(url)
    assert "abm_lang" not in r.headers.get("Set-Cookie", "")


def test_il_redirect_di_lang_conserva_gli_altri_parametri(catalog, client):
    r = client.get("/free-audiobooks/it/?utm_source=news&lang=en&ref=a%26b")
    assert r.status_code == 301
    assert r.headers["Location"].endswith("/free-audiobooks/it/?utm_source=news&ref=a%26b")


def test_lingua_pt_del_catalogo_non_cambia_le_altre_pagine(catalog, client):
    # pt va nel cookie della SPA, ma le pagine del sito senza pt lo ignorano.
    client.get("/free-audiobooks/it/?lang=pt")
    cookie = f"abm_lang={client.get_cookie('abm_lang').value}"
    assert cookie == "abm_lang=pt"
    with audiobook_app.app.test_request_context(
            "/vc/x/delete", headers={"Accept-Language": "de", "Cookie": cookie}):
        assert routes_voice_clone._vc_page_lang() == "de"


def test_pagine_del_catalogo_in_tutte_le_lingue_dell_interfaccia(catalog):
    # Ogni lingua del selettore ha tutti i testi: nessun segnaposto rimasto,
    # nessun errore, l'attributo lang della pagina e' quello scelto.
    langs = free_catalog.ui_langs()
    assert set(langs) == {*i18n.LANGS, "pt", "nl"}
    assert set(langs) - set(i18n.LANGS) <= set(page_brand.EXTRA_HTML_LANGS)
    for ui in langs:
        c = audiobook_app.app.test_client()
        for url in ("/free-audiobooks/", "/free-audiobooks/it/", "/free-audiobooks/it/storia-di-una-capinera/"):
            r = c.get(f"{url}?lang={ui}", follow_redirects=True)
            html = r.get_data(as_text=True)
            assert r.status_code == 200, (ui, url)
            assert page_brand.html_lang(ui) == ("zh-Hans" if ui == "zh" else ui)   # pt e nl non ripiegano su en
            assert re.search(r'<html lang="' + re.escape(page_brand.html_lang(ui)) + '"', html), (ui, url)
            assert not re.search(r"\{(n|total|title|author|min|duration|voice|model|site|license|h|m|y|d|mb)\}", html), (ui, url)


@pytest.mark.parametrize("raw,key", sorted(free_catalog._LICENSE_KEYS.items()))
def test_la_licenza_del_catalogo_segue_la_lingua_della_pagina(catalog, raw, key):
    # Il catalogo scrive la licenza in italiano: le schede in altre lingue la
    # mostravano cosi' due volte (Search Console 12/11/2026, testo misto).
    catalog([_book(source={**_book()["source"], "license": raw})])
    texts = i18n.load("free_catalog")
    for ui in free_catalog.ui_langs():
        page = free_catalog.book_html("it", "storia-di-una-capinera", "https://abm.test",
                                      lambda text: "", ui=ui)
        assert texts[ui]["licenses"][key] in page.replace("&#x27;", "'"), ui
        assert raw not in page, ui


def test_una_licenza_sconosciuta_resta_com_e(catalog):
    page = free_catalog.book_html("it", "storia-di-una-capinera", "https://abm.test",
                                  lambda text: "", ui="fr")
    assert "pubblico dominio" in page

def test_hub_ha_l_elenco_itemlist_dei_libri_pubblicati(catalog, client):
    page = client.get("/free-audiobooks/it/").get_data(as_text=True)
    lds = [json.loads(x) for x in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)]
    lista = next(x for x in lds if x["@type"] == "ItemList")
    # Solo i pubblicati: il libro in arrivo non ha scheda.
    assert lista["numberOfItems"] == 1 and len(lista["itemListElement"]) == 1
    voce = lista["itemListElement"][0]
    assert voce["position"] == 1 and voce["name"] == "Storia di una capinera - Giovanni Verga"
    assert voce["url"].endswith("/free-audiobooks/it/storia-di-una-capinera/")


def test_item_list_ld():
    ld = seo_ld.item_list_ld([("A", "https://x/a/"), ("B", "https://x/b/")], name="Elenco")
    assert ld["@type"] == "ItemList" and ld["numberOfItems"] == 2 and ld["name"] == "Elenco"
    assert [e["position"] for e in ld["itemListElement"]] == [1, 2]
    assert "name" not in seo_ld.item_list_ld([])


def test_descrizione_della_scheda_con_durata_e_capitoli(catalog, client):
    page = client.get("/free-audiobooks/it/storia-di-una-capinera/").get_data(as_text=True)
    desc = re.search(r'<meta name="description" content="([^"]*)"', page).group(1)
    assert "(3 h 30 min, 2 capitoli)" in desc and desc.startswith("Audiolibro gratis di")


def test_book_desc_ha_i_segnaposto_in_tutte_le_lingue():
    for lang, t in i18n.load("free_catalog").items():
        for ph in ("{title}", "{author}", "{duration}", "{chapters}"):
            assert ph in t["book_desc"], (lang, ph)


def test_llms_txt_presenta_il_catalogo(catalog, client):
    body = client.get("/llms.txt").get_data(as_text=True)
    assert "## Free audiobook catalog" in body and "__P2__" not in body
    assert "/free-audiobooks/it/): 1 audiobooks, e.g. Storia di una capinera (Giovanni Verga)." in body
    assert "UI languages: Italian, English, French, Spanish, German, Chinese, Hindi." in body


def test_llms_txt_senza_catalogo_non_ha_la_sezione(monkeypatch, client):
    monkeypatch.delenv("ABM_FREE_CATALOG_SOURCE", raising=False)
    free_catalog.invalidate_cache()
    body = client.get("/llms.txt").get_data(as_text=True)
    assert "## Free audiobook catalog" not in body and "__P2__" not in body


def test_i_crediti_del_modello_compaiono_nella_scheda(catalog):
    # Drama 3 (spec console D8): la licenza vuole "Built with Fish Audio".
    catalog([_book(voice_label="Giulio", credits="Built with Fish Audio")])
    page = free_catalog.book_html("it", "storia-di-una-capinera", "https://abm.test",
                                  lambda text: "data:image/png;base64,QR")
    assert "<dt>Crediti</dt><dd>Built with Fish Audio</dd>" in page


def test_senza_crediti_niente_riga(catalog):
    page = free_catalog.book_html("it", "storia-di-una-capinera", "https://abm.test",
                                  lambda text: "data:image/png;base64,QR")
    assert "<dt>Crediti</dt>" not in page


# --- elenco per la ricerca dell'app -----------------------------------------
def test_elenco_per_l_app_solo_pubblicati_in_forma_leggera(catalog, client):
    resp = client.get("/api/free-catalog/books")
    assert resp.status_code == 200
    assert "max-age=" in resp.headers["Cache-Control"]
    assert resp.get_json() == {"books": [{
        "book_id": "it-capinera", "lang": "it", "title": "Storia di una capinera",
        "author": "Giovanni Verga", "duration_s": 12600.0, "bytes": 120_000_000,
        "cover": "https://files.example/covers/it/capinera-thumb.jpg",
        "page": "/free-audiobooks/it/storia-di-una-capinera/",
        "share_token": "fc-it-capinera"}]}


def test_elenco_per_l_app_senza_miniatura_usa_la_copertina(catalog, client):
    catalog([_book(cover={"url": "/free-audiobooks/files/covers/it/capinera.jpg"})])
    book = client.get("/api/free-catalog/books").get_json()["books"][0]
    assert book["cover"] == "/free-audiobooks/files/covers/it/capinera.jpg"


def test_elenco_per_l_app_con_tutte_le_lingue(catalog, client, tmp_path):
    en = _book(book_id="en-carol", slug="a-christmas-carol", title="A Christmas Carol",
               author={"name": "Charles Dickens"})
    (tmp_path / "en.json").write_text(
        json.dumps({"schema_version": 1, "lang": "en", "books": [en]}), encoding="utf-8")
    free_catalog.invalidate_cache()
    books = client.get("/api/free-catalog/books").get_json()["books"]
    assert {(b["lang"], b["share_token"]) for b in books} == {
        ("it", "fc-it-capinera"), ("en", "fc-en-carol")}


def test_elenco_per_l_app_a_catalogo_spento_e_404(monkeypatch, client):
    monkeypatch.delenv("ABM_FREE_CATALOG_SOURCE", raising=False)
    free_catalog.invalidate_cache()
    assert client.get("/api/free-catalog/books").status_code == 404
