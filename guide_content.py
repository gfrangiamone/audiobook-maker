"""
SEO Guide Pages for Audiobook Maker.

Provides long-form guide content targeting informational keywords:
  - /guide/epub-to-audiobook/
  - /guide/m4b-format/
  - /guide/text-to-speech-audiobook/

Each guide has full EN content + metadata for all 6 languages.
"""

from __future__ import annotations

from content_store import content_json, content_path, content_text, content_exists, file_lastmod
from i18n import pick as _i18n_pick
import page_brand as _brand
from og_image_data import og_image_url
import seo_ld as _seo_ld


def _guide_bodies(lang):
    """Corpi HTML delle guide statiche in una lingua: content/guides/<id>/<lang>.html."""
    return {gid: content_text("guides", gid, f"{lang}.html")
            for gid in content_json("guides", "meta.json")
            if content_exists("guides", gid, f"{lang}.html")}

def _guide_path(guide_id: str, lang: str) -> str:
    """URL path di una guida in una lingua (schema path-based).

    EN è la x-default e vive su /guide/<id>/ senza suffisso; le altre lingue
    su /guide/<id>/<lang>/. Usato per canonical, hreflang e sitemap così che
    tutte le sorgenti producano la stessa forma di URL.
    """
    return f"/guide/{guide_id}/" if lang == "en" else f"/guide/{guide_id}/{lang}/"


def guide_lastmod(guide_id: str, lang: str) -> str:
    """Data di ultima modifica di una guida in una lingua: codice comune,
    metadati e corpo. Unica fonte per il lastmod della sitemap (IndexNow lo
    legge) e per dateModified / «Ultimo aggiornamento» della pagina: un title
    o un corpo cambiati devono cambiare la data in entrambi."""
    return file_lastmod(__file__,
                        content_path("guides", "meta.json"),
                        content_path("guides", guide_id, "meta.json"),
                        content_path("guides", guide_id, f"{lang}.html"))

# ── Guide metadata per language ──────────────────────────────────────────────

_GUIDE_META = content_json("guides", "meta.json")

# ── Guide body content (English only; other languages use EN as fallback) ─────

_GUIDE_BODY_EN = _guide_bodies("en")

_GUIDE_BODY_IT = _guide_bodies("it")

# Map language code to body dict for per-language guide content.
# Each language dict has the same keys as _GUIDE_BODY_EN.

_GUIDE_BODY_FR = _guide_bodies("fr")


_GUIDE_BODY_ES = _guide_bodies("es")


_GUIDE_BODY_DE = _guide_bodies("de")


_GUIDE_BODY_ZH = _guide_bodies("zh")

# Guida «Audiolibri con la tua voce»: contenuti in guide_voice_clone.py, in 7 lingue.
import guide_voice_clone as _gvc  # noqa: E402

_GUIDE_META[_gvc.GUIDE_ID] = _gvc.META
for _gl, _gd in (("en", _GUIDE_BODY_EN), ("it", _GUIDE_BODY_IT), ("fr", _GUIDE_BODY_FR),
                 ("es", _GUIDE_BODY_ES), ("de", _GUIDE_BODY_DE), ("zh", _GUIDE_BODY_ZH)):
    _gd[_gvc.GUIDE_ID] = _gvc.body(_gl)
# Hindi: solo le guide tradotte, le altre ricadono su EN.
_GUIDE_BODY_HI = _guide_bodies("hi")
_GUIDE_BODY_HI[_gvc.GUIDE_ID] = _gvc.body("hi")

# Missing languages fall back to EN.
_GUIDE_BODY = {"it": _GUIDE_BODY_IT, "fr": _GUIDE_BODY_FR, "es": _GUIDE_BODY_ES, "de": _GUIDE_BODY_DE, "zh": _GUIDE_BODY_ZH,
               "hi": _GUIDE_BODY_HI}

# JSON-LD aggiuntivi per guida (HowTo, FAQPage): fn(lang, canonical, meta) -> [json, ...]
_GUIDE_EXTRA_LD = {_gvc.GUIDE_ID: _gvc.extra_ld}

# Guide impaginate a slide: il corpo sta in un <div class="guide-deck"> e lo
# sfogliano static/css/guide_slides.css + static/js/guide_slides.js.
_SLIDE_GUIDES = {"how-text-to-speech-works"}
_SLIDES_CSS = "/static/css/guide_slides.css"
_SLIDES_JS = "/static/js/guide_slides.js"

# Ponte guida -> convertitore (30/12/2026). Chi arriva da Google sulla guida
# agli ebook gratuiti cerca ebook, non audiolibri: dai log, 0,3% analizza poi
# un libro, contro il 42% di chi arriva sulla home. Il corpo segna con
# _BRIDGE_MARK dove va il riquadro; la barra compare a chi torna sulla guida
# dopo aver aperto un sito di ebook (static/js/guide_bridge.js).
_BRIDGE_GUIDES = {"free-ebooks"}
_BRIDGE_MARK = "<!--abm:bridge-->"
_BRIDGE_CSS = "/static/css/guide_bridge.css"
_BRIDGE_JS = "/static/js/guide_bridge.js"


def _asset_head(css, js):
    """CSS e JS propri di una guida, con l'impronta del file nell'URL."""
    return (f'<link rel="stylesheet" href="{css}?v={_brand.static_fingerprint(css)}">\n'
            f'<script src="{js}?v={_brand.static_fingerprint(js)}" defer></script>')


def _bridge(body, ui, home):
    """Corpo della guida col riquadro al posto di ogni _BRIDGE_MARK e la barra di ritorno in coda."""
    box = _brand.render_page("guide_bridge_box.html", {
        "__P0__": ui["bridge_title"], "__P1__": ui["bridge_body"],
        "__P2__": home, "__P3__": ui["bridge_cta"]})
    bar = _brand.render_page("guide_bridge_bar.html", {
        "__P0__": ui["bridge_return"], "__P1__": home,
        "__P2__": ui["bridge_return_cta"], "__P3__": ui["bridge_close"]})
    return body.replace(_BRIDGE_MARK, box) + bar




# Date pubblicazione iniziale per guida (statica). dateModified = mtime del file sorgente.
_GUIDE_PUBLISHED = {
    "epub-to-audiobook": "2024-09-15",
    "m4b-format": "2024-10-01",
    "text-to-speech-audiobook": "2024-11-10",
    "podcast": "2025-01-20",
    "gemini-tts": "2026-06-09",
    "pdf-to-audiobook": "2026-10-18",
    "vouchers": "2026-11-10",
    "how-text-to-speech-works": "2026-11-26",
    _gvc.GUIDE_ID: _gvc.PUBLISHED,
}

_GUIDE_SECTION = {
    "epub-to-audiobook": "Tutorials",
    "m4b-format": "File Formats",
    "text-to-speech-audiobook": "Text-to-Speech",
    "podcast": "Podcast Publishing",
    "gemini-tts": "Text-to-Speech",
    "pdf-to-audiobook": "Tutorials",
    "vouchers": "Help",
    "how-text-to-speech-works": "Text-to-Speech",
    _gvc.GUIDE_ID: _gvc.SECTION,
}


def _build_article_ld(guide_id: str, lang: str, base_url: str, meta: dict) -> str:
    """Build Article JSON-LD schema for a guide page.

    Include datePublished/dateModified/image/keywords per AI citation engines
    (ChatGPT, Perplexity, Google AI Overview) e ranking E-E-A-T.
    """
    # Stesso URL del <link rel=canonical> della pagina: EN su /guide/<id>/,
    # le altre lingue su /guide/<id>/<lang>/ (prima era sempre l'URL EN).
    canonical = f"{base_url}{_guide_path(guide_id, lang)}"
    base = base_url or _seo_ld.SITE_URL

    date_modified = guide_lastmod(guide_id, lang)
    date_published = _GUIDE_PUBLISHED.get(guide_id, "2024-09-01")

    ld = {
        "@context": "https://schema.org",
        "@type": "Article",
        "headline": meta.get("h1", meta["title"]),
        "description": meta["desc"],
        "url": canonical,
        "inLanguage": _seo_ld.in_language(lang),
        "datePublished": date_published,
        "dateModified": date_modified,
        "image": {
            "@type": "ImageObject",
            "url": og_image_url(base),
            "width": 1200,
            "height": 630,
        },
        "author": _seo_ld.AUTHOR,
        "publisher": _seo_ld.publisher(base, logo_size=192),
        "isAccessibleForFree": True,
        "license": _seo_ld.LICENSE,
        "mainEntityOfPage": {
            "@type": "WebPage",
            "@id": canonical,
        },
        "articleSection": _GUIDE_SECTION.get(guide_id, "Guide"),
        "keywords": meta.get("kw", ""),
    }
    return _seo_ld.ld_json(ld)


def build_guide_html(
    guide_id: str,
    lang: str = "en",
    base_url: str = "",
    version: str = "",
) -> str:
    """Build complete HTML for a guide page.

    Args:
        guide_id: One of 'epub-to-audiobook', 'm4b-format', 'text-to-speech-audiobook'.
        lang: Language code (it, en, fr, es, de, zh).
        base_url: Base URL for canonical/hreflang (e.g. "https://audiobook-maker.com").
        version: App version string.

    Returns:
        Complete HTML string with SEO baked in.
    """

    guide_meta_all = _GUIDE_META.get(guide_id)
    if not guide_meta_all:
        return f"<!-- Guide '{guide_id}' not found -->"

    meta = _i18n_pick(guide_meta_all, lang, merge=False)
    # Self-canonical per language, path-based: EN = x-default su /guide/<id>/,
    # le altre lingue su /guide/<id>/<lang>/. Coerente con sitemap.xml e link interni.
    canonical = f"{base_url}{_guide_path(guide_id, lang)}" if base_url else ""

    hreflang_block = _brand.hreflang_links(
        lambda lc: f"{base_url}{_guide_path(guide_id, lc)}",
        f"{base_url}/guide/{guide_id}/" if base_url else "/")

    # Article JSON-LD
    article_ld = _build_article_ld(guide_id, lang, base_url, meta)

    # Date visibili (datePublished/dateModified) per UX + AI scraping.
    _date_modified = guide_lastmod(guide_id, lang)
    _date_published = _GUIDE_PUBLISHED.get(guide_id, "2024-09-01")
    _updated_label = {
        "it": "Ultimo aggiornamento", "en": "Last updated", "fr": "Dernière mise à jour",
        "es": "Última actualización", "de": "Zuletzt aktualisiert", "zh": "最后更新",
        "hi": "अंतिम बार अपडेट किया गया",
    }.get(lang, "Last updated")
    _published_label = {
        "it": "Pubblicato", "en": "Published", "fr": "Publié",
        "es": "Publicado", "de": "Veröffentlicht", "zh": "发布于",
        "hi": "प्रकाशित",
    }.get(lang, "Published")
    article_dates_html = (
        f'<p class="article-dates" style="font-size:.85rem;color:var(--txm);margin:8px 0 16px">'
        f'<time datetime="{_date_published}">{_published_label}: {_date_published}</time> &middot; '
        f'<time datetime="{_date_modified}">{_updated_label}: {_date_modified}</time>'
        f'</p>'
    )

    # BreadcrumbList JSON-LD
    crumb_names = {
        "it": "Guide", "en": "Guides", "fr": "Guides",
        "es": "Guías", "de": "Anleitungen", "zh": "指南",
        "hi": "गाइड",
    }
    crumb_name = crumb_names.get(lang, "Guides")
    breadcrumb_ld = _seo_ld.ld_json(_seo_ld.breadcrumb_ld(
        [("Audiobook Maker", base_url or _seo_ld.SITE_URL), (crumb_name, canonical)]))

    # Body content — select by language, fall back to EN
    _body_dict = _GUIDE_BODY.get(lang, _GUIDE_BODY_EN)
    body = _body_dict.get(guide_id) or _GUIDE_BODY_EN.get(guide_id, "<p>Guide content not available.</p>")
    # campioni audio e altri asset in /static/...?v=__APP_VERSION__ (cache di un anno)
    body = _brand.bust_static_refs(body)

    # App home URL for internal links
    app_home = _brand.home_url(base_url, lang) if base_url else "/"
    cta_label = {
        "it": "Prova Audiobook Maker gratis", "en": "Try Audiobook Maker Free",
        "fr": "Essayez Audiobook Maker gratuitement", "es": "Prueba Audiobook Maker gratis",
        "de": "Audiobook Maker kostenlos testen", "zh": "免费试用 Audiobook Maker",
        "hi": "Audiobook Maker मुफ़्त आज़माएँ",
    }.get(lang, "Try Audiobook Maker Free")

    _extra_fn = _GUIDE_EXTRA_LD.get(guide_id)
    extra_ld = _extra_fn(lang, canonical, meta) if _extra_fn else []

    head = _brand.seo_head(
        desc=meta["desc"], keywords=meta["kw"], canonical=canonical, hreflang=hreflang_block,
        og_type="article", og_title=meta["title"], og_desc=meta["desc"], og_url=canonical,
        og_image=og_image_url(base_url), lang=lang, twitter=True,
        ld=[article_ld, breadcrumb_ld, *extra_ld])
    if guide_id in _SLIDE_GUIDES:
        head += "\n" + _asset_head(_SLIDES_CSS, _SLIDES_JS)
    ui = _i18n_pick(content_json("guides", "ui.json"), lang)
    if guide_id in _BRIDGE_GUIDES:
        head += "\n" + _asset_head(_BRIDGE_CSS, _BRIDGE_JS)
        body = _bridge(body, ui, app_home)
    body_html = (f'<article>\n<h1>{meta["h1"]}</h1>\n{article_dates_html}\n{body}\n'
                 f'<a class="cta" href="{app_home}">{cta_label} &rarr;</a>\n</article>')
    footer = (f'<p><strong>Audiobook Maker</strong> — {ui["footer_tagline"]} '
              f'<a href="{app_home}">{ui["footer_cta"]}</a>.</p>')
    return _brand.public_page(lang=lang, title=meta["title"], home=app_home,
                              crumb=f'{crumb_name} &rsaquo; {meta["h1"]}',
                              body=body_html, footer=footer, head=head)
