"""Testi SEO sulle query native (Search Console 11/12/2026): le forme che gli
utenti cercano devono restare in titolo, h1 e corpo, non tradotte dall'italiano."""
import re
from pathlib import Path

import pytest

import audiobook_app
import content_store as cs
import i18n
import text_reflow
from templates import seo_i18n

ROOT = Path(__file__).resolve().parent.parent

# pagina -> forme attese in title, h1 e corpo della guida
QUERIES = {
    "fr": {
        "pdf-to-audiobook": ("convertir un pdf en audio", "transformer un pdf en audio", "pdf en livre audio"),
        "text-to-speech-audiobook": ("créer un livre audio avec l'ia", "faire un livre audio", "transformer un livre"),
        "free-ebooks": ("ebooks gratuits", "kobo", "kindle", "télécharger"),
    },
    "es": {
        "pdf-to-audiobook": ("convertir un pdf a audio", "pasar un pdf a audio", "para estudiar"),
        "text-to-speech-audiobook": ("crear un audiolibro con ia", "hacer un audiolibro", "convertir un libro en audiolibro"),
        "free-ebooks": ("ebooks gratis", "dónde encontrar libros gratis", "kindle", "descargar"),
    },
}
# La home ES rende gia' (posizioni 1,5-4): il titolo tiene «PDF a Audiolibro Gratis».
HOME = {"fr": ("créer un livre audio gratuit", "l'ia", "pdf", "epub"),
        "es": ("pdf a audiolibro gratis", "epub")}


@pytest.mark.parametrize("lang", sorted(HOME))
def test_home_con_le_query_native(lang):
    seo = audiobook_app._SEO_DATA[lang]
    for q in HOME[lang]:
        assert q in seo["title"].lower(), q
    assert len(seo["title"]) <= 60 and len(seo["desc"]) <= 160
    js = seo_i18n.i18n_lang_js(lang)
    assert seo["title"] in js and seo["desc"] in js, "server e client devono dire lo stesso"


@pytest.mark.parametrize("lang,gid", [(l, g) for l in QUERIES for g in QUERIES[l]])
def test_guide_con_le_query_native(lang, gid):
    m = cs.content_json("guides", "meta.json")[gid][lang]
    assert len(m["title"]) <= 60 and len(m["desc"]) <= 160
    body = re.sub(r"<[^>]+>", "", cs.content_text("guides", gid, f"{lang}.html")).lower()
    for q in QUERIES[lang][gid]:
        assert q in (m["title"] + " " + m["h1"] + " " + body).lower(), q


def test_numero_dei_siti_nel_titolo_della_guida_ebook():
    for lang in QUERIES:
        body = cs.content_text("guides", "free-ebooks", f"{lang}.html")
        n = len(re.findall(r'<li><a href="http[^"]+" target="_blank"', body))
        assert re.search(rf"\b{n}\b", cs.content_json("guides", "meta.json")["free-ebooks"][lang]["title"]), lang


GRATIS = r"gratuit|gratis|\bfree\b|kostenlos|免费|मुफ़्त|無料|무료"
TRADUZIONE = r"tradu|translat|übersetz|翻译|अनुवाद|翻訳|번역"


def test_traduzione_mai_detta_gratuita():
    # Dal 25/11/2026 (b30f0f1) ogni traduzione paga almeno il minimo.
    for lang, testi in seo_i18n.SEO_TEXT.items():
        assert not re.search(GRATIS, testi["faq_translate_a"].lower()), lang
    faqs = cs.content_json("seo", "content.json")
    for lang, sezioni in faqs.items():
        risposte = [a for q, a in sezioni["faqs"] if re.search(TRADUZIONE, q.lower())]
        assert risposte, lang
        for a in risposte:
            assert not re.search(GRATIS, a.lower()), lang


# Dal 17/12/2026 si saltano sia le tonde sia le quadre
# (text_reflow.READ_ROUND_PARENS_DEFAULT): le guide PDF dicevano ancora che le
# tonde si leggono.
TONDE = {"it": "parentesi tonde", "en": "round or", "de": "runden oder", "fr": "entre parenthèses ou",
         "es": "entre paréntesis o", "zh": "圆括号和", "hi": "गोल कोष्ठक", "ja": "丸かっこや", "ko": "소괄호나"}
QUADRE = {"it": "parentesi quadre", "en": "square brackets", "de": "eckigen Klammern",
          "fr": "entre crochets", "es": "entre corchetes", "zh": "方括号", "hi": "वर्गाकार कोष्ठक",
          "ja": "角かっこ", "ko": "대괄호"}


def test_quadre_in_ogni_lingua():
    assert set(QUADRE) == set(i18n.LANGS)


@pytest.mark.parametrize("lang", sorted(QUADRE))
def test_guida_pdf_parentesi_non_lette(lang):
    html = (ROOT / "content" / "guides" / "pdf-to-audiobook" / f"{lang}.html").read_text(encoding="utf-8")
    riga = next(r for r in html.splitlines() if QUADRE[lang] in r)
    assert not text_reflow.READ_ROUND_PARENS_DEFAULT and TONDE[lang] in riga, lang
