#!/usr/bin/env python3
"""
epub_to_tts.py — Converte un file EPUB in testo ottimizzato per sintesi vocale (TTS).

Produce output pulito e strutturato per capitoli, pronto per essere usato
con tts_reader.py o qualsiasi motore TTS (edge-tts, Azure, ecc.).

Requisiti: pip install ebooklib beautifulsoup4 lxml

Uso:
  python epub_to_tts.py libro.epub
  python epub_to_tts.py libro.epub -o cartella_output
  python epub_to_tts.py libro.epub --single-file
  python epub_to_tts.py libro.epub --info
"""

import argparse
import json
import os
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path
from typing import NamedTuple, Optional

import text_reflow
from text_reflow import PART_TITLE_SEP, _title_already_in_text, dehyphenate_breaks, reflow_book, strip_soft_hyphens
from book_model import (BookInfo, Chapter, WORDS_PER_MINUTE, count_words, NON_CONTENT_FILENAMES_EXACT,
                        NON_CONTENT_FILENAMES_SUBSTR, NON_CONTENT_TITLE_PHRASES, NON_CONTENT_TITLE_EXACT,
                        COLOPHON_TITLE_PHRASES, title_is_non_content as _title_is_non_content,
                        is_backnote_toc_title as _is_backnote_toc_title, clean_toc_title,
                        synthetic_section_title as _synthetic_section_title, print_book_info,
                        LEAD_SECTION_TITLE_IT, lead_section_title)

try:
    import ebooklib
    from ebooklib import epub
except ImportError:
    print("ERRORE: ebooklib non installato. Eseguire: pip install ebooklib", file=sys.stderr)
    sys.exit(1)

# Giudizio semantico sulle sezioni (opzionale). Il parser deve restare
# eseguibile da solo: senza il modulo, o senza il servizio dietro, restano le
# euristiche di is_content_chapter e non cambia nulla.
try:
    import section_judge
except Exception:      # noqa: BLE001 - mai fatale per il parsing
    section_judge = None

try:
    from bs4 import BeautifulSoup, Comment, NavigableString, Tag, XMLParsedAsHTMLWarning
    import warnings
    warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
except ImportError:
    print("ERRORE: beautifulsoup4 non installato. Eseguire: pip install beautifulsoup4 lxml", file=sys.stderr)
    sys.exit(1)


# ═══════════════════════════════════════════════════════════════════
# CONFIGURAZIONE PULIZIA TESTO
# ═══════════════════════════════════════════════════════════════════

# Tag HTML il cui contenuto viene completamente scartato
TAGS_TO_REMOVE_WITH_CONTENT = {
    "script", "style", "nav", "aside", "footer", "header",
    "figcaption", "figure", "table", "svg", "math", "code", "pre",
    "sup", "sub",  # apici/pedici — quasi sempre numeri di nota o formule
    "noscript", "iframe", "object", "embed", "canvas", "form", "input",
    "select", "textarea", "button", "map", "area",
}

# Tag che indicano un'interruzione di blocco (paragrafo/sezione)
BLOCK_TAGS = {
    "p", "div", "h1", "h2", "h3", "h4", "h5", "h6",
    "li", "blockquote", "section", "article", "br", "hr",
}

# Tag heading per identificare titoli di capitolo
HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}

# Classi CSS comuni da escludere (non fruibili in audio)
CLASSES_TO_SKIP = {
    # Note
    "footnote", "footnotes", "endnote", "endnotes", "note", "notes",
    "noteref", "noterefs", "fn", "fnref",
    # Numeri di pagina
    "pagenum", "page-number", "pageno", "page-break", "running-head",
    # Indice / TOC
    "toc", "table-of-contents", "contents", "calibre_toc",
    "toc-entry", "toc-item", "toc-link", "toc-list",
    # Indice analitico
    "index", "index-entry", "index-item", "index-group",
    "book-index", "subject-index", "name-index",
    # Bibliografia / riferimenti
    "bibliography", "references", "biblio", "bib-entry",
    "citation", "citations", "works-cited", "further-reading",
    "ref-list", "reference-list", "sources",
    # Sidebar / decorazioni
    "sidebar", "pullquote", "infobox", "textbox", "tip", "warning",
    # Copyright / colophon
    "copyright", "colophon", "imprint", "legal",
    # Glossario
    "glossary", "glossary-entry", "glossary-term", "glossary-def",
    # Appendici editoriali
    "appendix-notes", "editorial-note", "editors-note",
    "translator-note", "pub-info", "book-info",
}

# ── epub:type values da escludere (EPUB3 semantic inflection) ──
EPUB_TYPES_TO_SKIP = {
    # Note
    "footnote", "footnotes", "endnote", "endnotes", "noteref",
    "annotation", "rearnote", "rearnotes",
    # Apparato critico
    "bibliography", "biblioentry", "glossary", "glossterm", "glossdef",
    "index", "index-headnotes", "index-group", "index-entry",
    "index-term", "index-locator",
    # Front/back matter non narrativo
    "toc", "landmarks", "lot", "loi", "loa",  # list of tables/illustrations/audio
    "colophon", "imprint", "copyright-page",
    "errata", "appendix",
    # Riferimenti editoriali
    "contributors", "other-credits", "acknowledgments",
}

# ── Pagine di servizio di ws-export (export EPUB di Wikisource): hanno per
# <title> "MediaWiki:Wsexport_<nome>" (about = crediti e licenza dell'ebook).
WSEXPORT_PAGE_MARKER = b"<title>MediaWiki:Wsexport_"

# ── Nomi file tipici di sezioni non-audio ──
# Match ESATTO sullo stem (dopo strip di - e _) — per nomi brevi/ambigui
# F1a: liste di apparato, Chapter/BookInfo e print_book_info in book_model.

# Pattern di testo da rimuovere
# ── Pattern che causano SKIP dell'intera riga (righe che sono solo rumore) ──
LINE_SKIP_PATTERNS = [
    r"^\s*\d{1,4}\s*$",                  # Numeri di pagina isolati
    r"^\s*[*\u2022\u25CF]{1,5}\s*$",     # Asterischi/bullet decorativi isolati
    r"^\s*[-*_=~#]{3,}\s*$",             # Separatori visivi (---, ***, ===, ###)
    r"^\s*#{1,6}\s*$",                   # Solo hash senza testo
    # Processing instructions EPUB residue (marcatori di pagina editoriali)
    # Righe tipo: ?dp n="28" folio="22" ?  oppure  dp n="18" folio="12"
    r"^\s*\?*\s*dp\s+n=.*$",
]

# ── Pattern di sostituzione (rimuovono porzioni dal testo) ──
NOISE_PATTERNS = [
    # Processing instructions EPUB residue (inline e a fine paragrafo)
    # Cattura con e senza delimitatori ?:
    #   ?dp n="28" folio="22" ?   ??dp n="18" folio="12"??   dp n="18" folio="12"
    (r"\?*\s*dp\s+n=[\"']?\d+[\"']?\s+folio=[\"']?\d*[\"']?\s*\?*", ""),
    # Riferimenti a note [1], [2], (1), {1}, [a], ecc.
    (r"\[\d+\]", ""),
    (r"\{\d+\}", ""),
    (r"\[[a-z]\]", ""),
    # Apici numerici rimasti (Unicode superscript digits)
    (r"[\u00b9\u00b2\u00b3\u2070-\u2079]+", ""),
    # Daggers, asterischi di nota (†, ‡)
    (r"[†‡\u2020\u2021]", ""),
    # Simboli di sezione § e paragrafo ¶
    (r"[§¶]", ""),
    # Markdown heading markers a inizio riga (## ### ecc.)
    (r"^\s*#{1,6}\s+", ""),
    # Cancelletti in sequenza
    (r"#{2,}", ""),
    # URL
    (r"https?://\S+", ""),
    # Email
    (r"\S+@\S+\.\S+", ""),
    # ISBN
    (r"ISBN[\s:-]*[\d-]{10,}", ""),
    # DOI
    (r"doi[\s:]*10\.\S+", ""),
    # Riferimenti bibliografici tipo "pp. 123-456" o "p. 23"
    (r"\bp+\.\s*\d[\d\s,\-–—]+", ""),
    # Indicazioni tipo "(vedi cap. 3)" "(see p. 45)" "(cfr. nota 12)"
    (r"\([Vv]edi\s+[^)]*\)", ""),
    (r"\([Ss]ee\s+[^)]*\)", ""),
    (r"\([Cc]fr\.?\s+[^)]*\)", ""),
    # Parentesi quadre residue vuote
    (r"\[\s*\]", ""),
    # Pipe | da tabelle
    (r"\|", " "),
    # Backslash isolati
    (r"\\(?!\w)", ""),
]

# ABBREVIATIONS ed expand_abbreviations vivono in text_reflow (F1b).
ABBREVIATIONS = text_reflow.ABBREVIATIONS

# Marker di pausa TTS (inseriti nel testo, interpretati dal motore TTS o dallo script)
CHAPTER_PAUSE = "\n\n...\n\n"  # Pausa lunga tra capitoli
SECTION_PAUSE = "\n\n"         # Pausa media tra sezioni


# ═══════════════════════════════════════════════════════════════════
# DATA STRUCTURES
# ═══════════════════════════════════════════════════════════════════

# Chapter, BookInfo e _synthetic_section_title vivono in book_model (F1a).

# ═══════════════════════════════════════════════════════════════════
# HTML → TEXT EXTRACTION
# ═══════════════════════════════════════════════════════════════════

def should_skip_element(tag: Tag) -> bool:
    """Determina se un elemento HTML va ignorato."""
    if not isinstance(tag, Tag) or tag.name is None:
        return False

    if tag.name in TAGS_TO_REMOVE_WITH_CONTENT:
        return True

    # Protezione: alcuni tag hanno attrs=None (es. in documenti XML/XHTML)
    if tag.attrs is None:
        return False

    css_classes = tag.get("class", [])
    if isinstance(css_classes, str):
        css_classes = css_classes.split()

    for cls in css_classes:
        cls_lower = cls.lower()
        if any(skip in cls_lower for skip in CLASSES_TO_SKIP):
            return True

    # Elementi con id che suggerisce contenuto non-audio
    el_id = (tag.get("id") or "").lower()
    if el_id and any(skip in el_id for skip in CLASSES_TO_SKIP):
        return True

    # Elementi con role specifici da saltare
    role = tag.get("role", "").lower()
    if role in ("navigation", "complementary", "contentinfo", "note",
                "directory", "doc-bibliography", "doc-endnotes",
                "doc-glossary", "doc-index", "doc-toc"):
        return True

    # epub:type — controlla contro il set esteso (con supporto namespace)
    epub_type = tag.get("epub:type", "").lower()
    if epub_type:
        for et in epub_type.split():
            if et in EPUB_TYPES_TO_SKIP:
                return True
            if ":" in et:
                short = et.split(":", 1)[1]
                if short in EPUB_TYPES_TO_SKIP:
                    return True

    return False


def extract_text_from_element(element, depth: int = 0) -> list[str]:
    """
    Estrae ricorsivamente testo da un elemento HTML,
    rispettando la struttura a blocchi e heading.
    """
    parts = []

    if isinstance(element, Comment):
        return parts

    if isinstance(element, NavigableString):
        text = str(element)
        if text.strip():
            parts.append(text)
        elif text and "\n" not in text:
            # Spazio fra due elementi in linea: Wikisource scrive "42<span
            # typeof="mw:Entity">\xa0</span>feuillets", che diventava
            # "42feuillets". Gli a capo fra i tag del sorgente restano fuori.
            parts.append(text)
        return parts

    if not isinstance(element, Tag):
        return parts

    if should_skip_element(element):
        return parts

    tag_name = element.name.lower() if element.name else ""

    # Heading → raccolgo come titolo di sezione (senza marcatori)
    if tag_name in HEADING_TAGS:
        heading_text = _heading_text(element)
        if heading_text:
            parts.append(f"\n\n{heading_text}\n\n")
        return parts

    # <br> → newline
    if tag_name == "br":
        parts.append("\n")
        return parts

    # <hr> → pausa di sezione
    if tag_name == "hr":
        parts.append(SECTION_PAUSE)
        return parts

    # Raccoglie contenuto figli
    is_block = tag_name in BLOCK_TAGS

    if is_block:
        parts.append("\n")

    for child in element.children:
        parts.extend(extract_text_from_element(child, depth + 1))

    if is_block:
        parts.append("\n")

    # Gestione <li> → aggiungi punto elenco leggibile
    if tag_name == "li":
        # Trasforma in frase leggibile
        inner = "".join(parts).strip()
        if inner:
            return [f"\n{inner}.\n"]
        return []

    return parts


def _strip_site_boilerplate(html_content: str) -> str:
    """Toglie da un documento, prima di ogni analisi, i blocchi editoriali dei
    siti di ebook liberi: intestazione e licenza di Project Gutenberg
    (div.pg-boilerplate, #pg-header e #pg-footer in ogni EPUB di ebookmaker).
    Finivano lette, la licenza come ultimo capitolo da 17 mila caratteri; non
    bastava saltarle in `html_to_text`, perche' i file con piu' capitoli si
    tagliano fra un'intestazione e l'altra e il div che le racchiude si perde
    (catalogo gratuito, 06/11/2026).

    Fuori da quel div i vecchi testi di Gutenberg chiudono con la riga "End of
    Project Gutenberg's Amor de Perdição, by Camillo Castello Branco", letta
    in inglese in coda al libro (catalogo gratuito, 08/11/2026)."""
    if "pg-boilerplate" not in html_content and "Project Gutenberg" not in html_content:
        return html_content
    soup = BeautifulSoup(html_content, "lxml")
    for tag in soup.find_all(class_="pg-boilerplate"):
        tag.decompose()
    for tag in soup.find_all(["p", "div", "pre"]):
        if getattr(tag, "decomposed", False):
            continue
        text = tag.get_text(" ", strip=True)
        if len(text) <= _PG_END_LINE_MAX_CHARS and _PG_END_LINE_RE.match(text):
            tag.decompose()
    return str(soup)


_PG_END_LINE_RE = re.compile(r"\W*end of (the )?project gutenberg\b", re.IGNORECASE)
_PG_END_LINE_MAX_CHARS = 300

# Immagini dell'EPUB "senza immagini" di Project Gutenberg: ebookmaker mette al
# loro posto <span id="img_images_p53.jpg">Abbildung: Hochzeitsfeier</span>, e
# Die Judenbuche leggeva 28 didascalie (catalogo gratuito, 08/11/2026). La
# stessa immagine ripetuta prende il suffisso _1, _2...: Don Quixote (pg996) ha
# un link "Full Size" a ogni illustrazione, tutti su img_images_enlarge.jpg_N,
# e ne leggeva 197 (catalogo gratuito, 20/11/2026).
_EBOOKMAKER_IMG_ID_RE = re.compile(r"^img_.+\.(?:jpe?g|png|gif|svg|webp)(?:_\d+)?$", re.IGNORECASE)

# Frontespizio dell'edizione trascritta in testa al libro: editore, tiratura,
# "Alle Rechte vorbehalten / Copyright 1926 by S. Fischer Verlag", tipografo,
# illustratore. Le novelle di Wikisource e Gutenberg lo hanno nel primo
# capitolo, e Traumnovelle e Fräulein Else lo leggevano (catalogo gratuito,
# 08/11/2026). Solo righe brevi in testa al primo capitolo, e almeno due che
# ne hanno i segni: una frase d'apertura con "Verlag" resta.
_IMPRINT_LINE_RE = re.compile(
    r"copyright|alle rechte vorbehalten|all rights reserved|tous droits réservés"
    r"|diritti riservati|derechos reservados|direitos reservados"
    r"|\bverlag\b|-verlag\b|verlagssignet|buchdruckerei|\bdruck (?:der|von)\b"
    r"|\btausend\b|\bauflage\b|einbandentwurf|titelbild|zeichnungen von|holzschnitt"
    r"|imprimerie|librairie|éditeurs?\b|tipografia|typographia|stamperia|editora\b"
    r"|uitgeverij|drukkerij|printed by|publishers?\b",
    re.IGNORECASE,
)
_IMPRINT_MAX_LINE_CHARS = 160
_IMPRINT_MAX_LEAD_LINES = 25
_IMPRINT_MIN_MARKS = 2
_IMPRINT_MIN_REST_CHARS = 200
# Prosa andata a capo a righe brevi (il Nachtrag di Die Elixiere des Teufels):
# la riga finisce a meta' frase. Le righe di frontespizio e di pubblicita' sono
# brevi o chiuse da un segno: la ricerca si ferma alla prima riga cosi'.
_WRAPPED_PROSE_MIN_CHARS = 55


def _looks_wrapped_prose(line: str) -> bool:
    s = line.strip()
    return len(s) >= _WRAPPED_PROSE_MIN_CHARS and (s[-1].islower() or s[-1] in ",-–")


def _strip_leading_imprint(text: str) -> str:
    """Toglie il frontespizio dell'edizione dall'inizio del testo (vedi
    `_IMPRINT_LINE_RE`): fino all'ultima riga con un segno di frontespizio fra
    le righe brevi d'apertura. Il resto del testo non si tocca."""
    lines = text.split("\n")
    marks, last, seen = 0, -1, 0
    for i, line in enumerate(lines):
        s = line.strip()
        if not s:
            continue
        seen += 1
        if (len(s) > _IMPRINT_MAX_LINE_CHARS or seen > _IMPRINT_MAX_LEAD_LINES
                or _looks_wrapped_prose(s)):
            break
        if _IMPRINT_LINE_RE.search(s):
            marks, last = marks + 1, i
    if marks < _IMPRINT_MIN_MARKS:
        return text
    rest = "\n".join(lines[last + 1:]).lstrip("\n")
    # Un capitolo che e' solo frontespizio lo trattano le regole sui capitoli
    # (frontespizi, apparato): qui non si lascia un capitolo vuoto.
    return rest if len(rest.strip()) >= _IMPRINT_MIN_REST_CHARS else text


# Pubblicita' dell'editore in coda al libro: il catalogo della collana con i
# prezzi ("Gesammelte Werke in zehn Bänden. Geheftet 30 Mark"), il tipografo.
# Dik Trom ed Eline Vere la avevano in capitoli a parte, Bahnwärter Thiel in
# dodici capitoletti, Die Elixiere des Teufels in fondo all'ultimo capitolo
# (catalogo gratuito, 08/11/2026). Conta i segni, non le righe: una riga
# "In Leinen 15 Mark" ne ha due. Forti: prezzi, la formula della collana, il
# tipografo. Deboli: rilegature e formule che il racconto puo' usare ("an das
# Bild geheftet", "um jeden Preis"), buone solo per un capitoletto a parte.
_AD_STRONG_RE = re.compile(
    r"\b\d+(?:[.,]\d+)?\s?(?:mark|pfennig|gulden|francs|réis)\b|ƒ\s?\d"
    r"|in gleicher ausstattung|zum gleichen preise?|prijs per deel|jeder band"
    r"|druckerei|satz der\b|copyright|alle rechte vorbehalten|all rights reserved"
    r"|tous droits réservés|imprimerie|tipografia|typographia|drukkerij|printed by",
    re.IGNORECASE,
)
_AD_WEAK_RE = re.compile(
    r"\b(?:geheftet|kartoniert|in (?:halb)?leinen|halbpergament|in pappb[äa]nden"
    r"|herausgegeben von|preis|prijs|prix|preço|gebonden|ingenaaid|broché|cartonné"
    r"|encuadernado|brochado|encadernado)\b",
    re.IGNORECASE,
)
_AD_MAX_LINE_CHARS = 250
_AD_MAX_TAIL_LINES = 80
_AD_MIN_MARKS = 2
_AD_CHAPTER_MAX_CHARS = 3000


def _is_ad_chapter(text: str) -> bool:
    """Capitolo fatto solo di pubblicita' dell'editore: breve, solo righe
    brevi, almeno due segni forti o deboli."""
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    if not lines or len(text) > _AD_CHAPTER_MAX_CHARS:
        return False
    if any(len(l) > _AD_MAX_LINE_CHARS for l in lines):
        return False
    # Sul testo unito: "In\nLeinen 12 Mark" va a capo a meta' del segno.
    joined = " ".join(lines)
    return len(_AD_STRONG_RE.findall(joined)) + len(_AD_WEAK_RE.findall(joined)) >= _AD_MIN_MARKS


def _strip_trailing_ads(text: str) -> str:
    """Toglie la pubblicita' dell'editore dalla fine del testo: fra le righe
    brevi di coda, dalla prima con un segno forte in giu', se i segni forti
    sono almeno due. Mai lasciando il capitolo quasi vuoto."""
    lines = text.split("\n")
    marks, first, seen = 0, None, 0
    for i in range(len(lines) - 1, -1, -1):
        s = lines[i].strip()
        if not s:
            continue
        seen += 1
        if len(s) > _AD_MAX_LINE_CHARS or seen > _AD_MAX_TAIL_LINES:
            break
        n = len(_AD_STRONG_RE.findall(s))
        if n:
            marks, first = marks + n, i
    if marks < _AD_MIN_MARKS or first is None:
        return text
    rest = "\n".join(lines[:first]).rstrip()
    return rest if len(rest) >= _IMPRINT_MIN_REST_CHARS else text


def _is_link_list(lst: Tag) -> bool:
    """Elenco in cui ogni voce e' un link a un altro documento del libro (non
    un'ancora nella pagina, non un indirizzo esterno), al piu' con una breve
    aggiunta: "Il piccolo patriotta padovano (racconto mensile)" in Cuore."""
    items = lst.find_all("li", recursive=False)
    if not items:
        return False
    for li in items:
        links = li.find_all("a")
        if len(links) != 1:
            return False
        href = (links[0].get("href") or "").strip().lower()
        if not href or href.startswith(("#", "http:", "https:", "mailto:")):
            return False
        link_text = links[0].get_text(" ", strip=True)
        rest = li.get_text(" ", strip=True).replace(link_text, "", 1).strip()
        if not link_text or len(rest) > 40:
            return False
    return True


# Segnaposto di <br/> e dei blocchi dentro un heading (vedi _heading_text)
_HEADING_BR, _HEADING_BLOCK = "\x00", "\x01"
_HEADING_BLOCK_TAGS = sorted(BLOCK_TAGS - {"br"})
# Fine di un pezzo di titolo che chiude gia' la frase: niente punto aggiunto
_HEADING_PIECE_END = ".!?:;…»\"'—–-"


def _heading_text(element: Tag) -> str:
    """Testo di un heading. ws-export (Wikisource) mette numero e titolo in
    blocchi diversi dello stesso <h3>, "II<div> </div>LE PÈRE ET LE FILS." e
    "I<br/><br/>DE CHARYBDE EN SCYLLA", e va a capo a meta' frase: "OÙ L'ON
    COMMENCE À<br/>NE PAS COMPRENDRE". get_text(strip=True) incollava i pezzi
    ("IILE PÈRE", "ÀNE PAS") nei libri francesi del catalogo (09/11/2026). Fra
    due blocchi, o due <br/> di seguito, va un punto, che il numero si legga a
    parte; un <br/> solo e' uno spazio."""
    for br in element.find_all("br"):
        br.replace_with(_HEADING_BR)
    for blk in element.find_all(_HEADING_BLOCK_TAGS):
        blk.insert_before(_HEADING_BLOCK)
        blk.insert_after(_HEADING_BLOCK)
    raw = re.sub(_HEADING_BR + r"\s*" + _HEADING_BR, _HEADING_BLOCK, element.get_text())
    out = ""
    for piece in raw.split(_HEADING_BLOCK):
        piece = " ".join(piece.replace(_HEADING_BR, " ").split())
        if not piece:
            continue
        if out:
            out += " " if out[-1] in _HEADING_PIECE_END else ". "
        out += piece
    return out


# Lettrine di Wikisource ({{Lettrine}}): l'iniziale in <span class="dropinitial">,
# come testo ("N ") o immagine (alt "C"), e il resto della parola in maiuscoletto,
# <span class="sc">ous</span>; le edizioni illustrate hanno l'immagine sola, alt
# "lettrine M". Il TTS leggeva "N ous étions" (Madame Bovary) e, senza
# l'iniziale, "e n'est pas" (Le Mystère de la chambre jaune) e "onsieur de
# Troisvilles" (Les Trois Mousquetaires), catalogo 09/11/2026.
# Wikisource in italiano ({{Capolettera}}) mette l'iniziale in un blocco
# <div class="dropinitial">- G</div> prima del paragrafo, col resto della parola
# in <span style="font-variant:small-caps">iovane</span>: il TTS leggeva "- G"
# da solo e poi "iovane d'oro" (Il turno di Pirandello, catalogo 18/12/2026).
_DROP_INITIAL_ALT_RE = re.compile(r"^(?:lettrine\s+)?([^\W\d_])$", re.IGNORECASE)
_WORD_APOSTROPHES = "'’"
# Iniziale che e' gia' una parola: la vocale da sola seguita da un articolo,
# "A" + "una siffatta domanda" (I promessi sposi, capitolo XXVI). Il resto si
# unisce: "I" + "l sole", "E" + "gli", "O" + "gni".
_STANDALONE_INITIALS = frozenset("AÀEÈIOY")
_ARTICLE_STARTS = frozenset({"un", "una", "uno", "il", "lo", "la", "le", "el", "los", "las", "une", "les"})
_FIRST_WORD_RE = re.compile(r"[^\W\d_]+")


def _initial_is_own_word(letter: str, node) -> bool:
    """L'iniziale `letter` (testo del nodo `node`) e' una parola a se'."""
    if not letter or letter[-1] not in _STANDALONE_INITIALS or letter[-2:-1].isalpha():
        return False
    for el in node.next_elements:
        if isinstance(el, Comment):
            continue
        if isinstance(el, NavigableString):
            if not str(el).strip():
                continue
            m = _FIRST_WORD_RE.match(str(el))
            return bool(m) and m.group(0).lower() in _ARTICLE_STARTS
        if el.name in BLOCK_TAGS:
            return False
    return False


def _is_small_caps(tag) -> bool:
    """Maiuscoletto per classe (span.sc) o per stile in linea."""
    style = (tag.get("style") or "").replace(" ", "").lower()
    return "sc" in (tag.get("class") or []) or "font-variant:small-caps" in style


def _drop_initial_gaps(node):
    """Spazi fra l'iniziale `node` e il resto della sua parola, se la parola
    continua: maiuscoletto o apostrofo ("D" + "’abord"). None se dopo
    l'iniziale viene un'altra parola ("À" + " peine")."""
    gaps = []
    for el in node.next_elements:
        if isinstance(el, Comment):
            continue
        if isinstance(el, NavigableString):
            if str(el).strip():
                return gaps if str(el)[0] in _WORD_APOSTROPHES else None
            gaps.append(el)
            continue
        if el.name == "span" and _is_small_caps(el):
            return gaps
        if el.name in BLOCK_TAGS:
            return None
    return None


def _drop_initial_paragraph(div):
    """Il paragrafo che continua la capolettera in blocco `div`: il primo
    fratello con del testo, saltando spazi e span vuoti. None se il testo
    segue in linea o se il blocco dopo non e' un paragrafo."""
    for sib in div.next_siblings:
        if isinstance(sib, Comment):
            continue
        if isinstance(sib, NavigableString):
            if str(sib).strip():
                return None
            continue
        if not sib.get_text(strip=True):
            continue
        return sib if sib.name == "p" else None
    return None


def _strip_leading_breaks(para) -> None:
    """Toglie gli a capo in testa al paragrafo, che facevano posto alla
    capolettera flottante: I promessi sposi scrive "<p><br/>\\n<br/>\\nl sole"
    e il TTS leggeva "I" e poi "l sole". Lo spazio vero resta ("E" + " poi")."""
    for el in list(para.children):
        if isinstance(el, Comment):
            continue
        if isinstance(el, NavigableString):
            text = str(el)
            if text.strip():
                el.replace_with(text.lstrip("\r\n"))
                return
            el.extract()
            continue
        if el.name != "br":
            return
        el.extract()


def _join_drop_initials(soup) -> None:
    """Riattacca l'iniziale delle lettrine al resto della parola (vedi sopra)."""
    # La capolettera in blocco diventa una lettrina in linea all'inizio del
    # suo paragrafo, e da li' segue la stessa strada.
    for div in soup.find_all("div", class_="dropinitial"):
        para = _drop_initial_paragraph(div)
        div.name = "span"
        if para is not None:
            _strip_leading_breaks(para)
            para.insert(0, div.extract())
    for span in soup.find_all("span", class_="dropinitial"):
        text = span.get_text()
        letter = text.strip()
        img = span.find("img", alt=True)
        if not letter and img is not None:
            m = _DROP_INITIAL_ALT_RE.match(img["alt"].strip())
            letter = m.group(1) if m else ""
        if not letter:
            continue
        span.clear()
        span.append(letter)
        gaps = _drop_initial_gaps(span.string)
        own_word = _initial_is_own_word(letter, span.string)
        if gaps is None or own_word:
            span.string.replace_with(letter + (" " if own_word or text[-1:].isspace() else ""))
            continue
        for gap in gaps:
            gap.extract()
    for img in soup.find_all("img", alt=True):
        m = _DROP_INITIAL_ALT_RE.match(img["alt"].strip())
        if not m:
            continue
        gaps = _drop_initial_gaps(img)
        if gaps is None:
            continue
        img.replace_with(m.group(1))
        for gap in gaps:
            gap.extract()


# Apici che fanno parte della parola, da non buttare con gli altri <sup> (note):
# le abbreviazioni di Wikisource, <abbr class="abbr" title="Madame">M<sup>me
# </sup></abbr>, si leggono per esteso dal title; fuori da un <abbr>, il
# suffisso di "M<sup>me</sup>", "XIX<sup>e</sup>", "1<sup>er</sup>" resta. Il
# TTS leggeva "MBovary" e "le 1octobre" (catalogo, 09/11/2026). L'apice "o" di
# "1<sup>o</sup>" e "N<sup>o</sup>" e' il segno "°", che text_reflow legge
# nella lingua del libro ("primo", "numéro").
_ABBR_TITLE_MAX_CHARS = 40
_SUP_SUFFIX_RE = re.compile(r"^[^\W\d_]{1,4}$")
# Cosa precede il suffisso: cifre, numero romano o iniziale ("M", "Mg", "n"), da sola
_SUP_BASE_RE = re.compile(r"(?<![^\W_])(?:\d+|[IVXLCDM]+|[A-Z][a-z]?|n)$")


def _shouted_heading(tag) -> bool:
    """`tag` sta in un heading scritto tutto in maiuscolo, a parte `tag`."""
    heading = tag.find_parent(list(HEADING_TAGS))
    if heading is None:
        return False
    own = set(id(s) for s in tag.find_all(string=True))
    letters = [c for s in heading.find_all(string=True) if id(s) not in own for c in s if c.isalpha()]
    return bool(letters) and all(c.isupper() for c in letters)


def _keep_word_superscripts(soup) -> None:
    for abbr in soup.find_all("abbr", title=True):
        title = abbr["title"].strip()
        if abbr.find("sup") is not None and title and len(title) <= _ABBR_TITLE_MAX_CHARS:
            # Nel titolo maiuscolo «LE MYSTÈRE DE M<sup>lle</sup> STANGERSON»
            # l'esteso resta maiuscolo, o la riga non e' piu' tutta maiuscola
            # e "STANGERSON" restava al TTS come una sigla.
            abbr.replace_with(title.upper() if _shouted_heading(abbr) else title)
    for sup in soup.find_all("sup"):
        classes = " ".join(sup.get("class") or []).lower()
        if sup.find("a") is not None or "ref" in classes or "note" in classes:
            continue
        if not _SUP_SUFFIX_RE.match(sup.get_text()):
            continue
        prev = sup.previous_sibling
        prev_text = prev.get_text() if isinstance(prev, Tag) else str(prev or "")
        base = _SUP_BASE_RE.search(prev_text)
        if base and sup.get_text() == "o" and (base.group(0).isdigit() or base.group(0) in "Nn"):
            sup.replace_with("°")
        elif base and base.group(0) != "n":
            sup.unwrap()


# Numero romano maiuscolo per stile in linea: Notre-Dame de Paris di Wikisource
# numera i capitoli con <span style="text-transform:uppercase;">i</span> e
# scrive "Louis <span ...>iv</span>": il TTS riceveva "i. La grand'salle"
# (catalogo, 09/11/2026). Solo i numeri: una parola in maiuscolo in mezzo alla
# prosa ("minha URSULA") il TTS la prende per una sigla.
_UPPERCASE_STYLE_RE = re.compile(r"text-transform\s*:\s*uppercase", re.IGNORECASE)
_LOWER_ROMAN_RE = re.compile(r"^[ivxlcdm]+$")


def _apply_uppercase_numerals(soup) -> None:
    for tag in soup.find_all(style=_UPPERCASE_STYLE_RE):
        for s in tag.find_all(string=True):
            if not isinstance(s, Comment) and _LOWER_ROMAN_RE.match(s.strip()):
                s.replace_with(str(s).upper())


# Nota con il ritorno al testo: il rimando (<a id="Y" href="#X">, di solito in
# <sup>) e la nota (id X) che rimanda a "#Y". Liber Liber mette le note in coda
# al capitolo con classi e id italiani ("testo_nota", "nota_1") che
# CLASSES_TO_SKIP non riconosce: si leggevano "nota 1 – dei titoli nobiliari.
# [Torna]" (Il ritratto di Dorian Gray) e la nota redazionale in coda
# all'introduzione dell'Idiota (catalogo, 13/11/2026). Il rimando fuori da un
# <sup> conta solo se e' un numero o un asterisco ("[1]", "(2)", "*"): un
# indice con i titoli che tornano all'indice resta.
_NOTE_MARK_RE = re.compile(r"[\[(]?(?:\d{1,4}|\*{1,3})[\])]?")
NOTE_BODY_MAX_CHARS = 5000
_NOTE_BLOCK_TAGS = ["p", "div", "li", "aside", "section"]


def _fragment(href) -> str:
    return str(href or "").partition("#")[2]


def _within(tag, ancestor) -> bool:
    return any(p is ancestor for p in tag.parents)


def _link_only_block(link):
    """Il blocco (p/div/li) che contiene solo `link` ("[Torna]"), altrimenti None."""
    blk = link.find_parent(["p", "div", "li"])
    if blk is not None and blk.get_text(strip=True) == link.get_text(strip=True):
        return blk
    return None


def _drop_backlinked_notes(soup) -> None:
    """Toglie le note che rimandano al proprio rimando nel testo, insieme al
    rimando e al blocco col solo link di ritorno."""
    ids, links_to = {}, {}
    for tag in soup.find_all(id=True):
        ids.setdefault(tag["id"], tag)
    for a in soup.find_all("a", href=True):
        if _fragment(a["href"]):
            links_to.setdefault(_fragment(a["href"]), []).append(a)
    for mark in soup.find_all("a", href=True, id=True):
        # Rimando dentro una nota gia' tolta: un tag distrutto non ha piu'
        # attributi e mark["href"] alzava TypeError (De Ellendigen, Gutenberg
        # 37316, note che rimandano ad altre note: catalogo 17/11/2026).
        if mark.decomposed:
            continue
        note = ids.get(_fragment(mark["href"]))
        if note is None or note.decomposed:
            continue
        if mark.find_parent("sup") is None and not _NOTE_MARK_RE.fullmatch(mark.get_text(strip=True)):
            continue
        if note.name == "a" and not note.get_text(strip=True):
            note = note.find_parent(_NOTE_BLOCK_TAGS)  # ancora vuota in testa alla nota
        if (note is None or note.name in HEADING_TAGS or note.find(list(HEADING_TAGS)) is not None
                or _within(mark, note) or len(note.get_text()) > NOTE_BODY_MAX_CHARS):
            continue
        backs = [b for b in links_to.get(mark["id"], []) if not b.decomposed]
        inside = [b for b in backs if _within(b, note)]
        outside = [_link_only_block(b) for b in backs if not _within(b, note)]
        if not inside and not any(outside):
            continue
        for blk in outside:
            if blk is not None and not blk.decomposed:
                blk.decompose()
        note.decompose()
        mark.decompose()


def _strip_heading_note_ref(title, html_content: str):
    """Titolo d'indice senza il rimando a nota del suo heading: l'NCX di Liber
    Liber copia il <sup> e scrive "Introduzionenota" per
    <h1>Introduzione<sup><a href="#nota">nota</a></sup></h1> (L'idiota,
    catalogo 13/11/2026). Toglie il testo degli apici con un link (i rimandi)
    in coda al titolo solo se quel che resta e' il testo dell'heading senza di
    loro: "Terra ignota" e "Chapitre 1<sup>er</sup>" restano."""
    if not title or "<sup" not in (html_content or ""):
        return title
    flat = " ".join(str(title).split())
    for heading in BeautifulSoup(html_content, "lxml").find_all(list(HEADING_TAGS)):
        sups = [s for s in heading.find_all("sup") if s.find("a") is not None]
        tail = " ".join("".join(s.get_text() for s in sups).split())
        if not tail or not flat.endswith(tail):
            continue
        head = flat[:-len(tail)].strip()
        for s in sups:
            s.extract()
        if head and head in {" ".join(heading.get_text(sep).split()) for sep in (" ", "")}:
            return head
    return title


# Letture in piccolo sopra gli ideogrammi (furigana, pinyin):
# <ruby>猫<rp>（</rp><rt>ねこ</rt><rp>）</rp></ruby>. Accodate alla parola si
# leggevano due volte, «猫（ねこ）» (30/12/2026): resta solo il testo base.
_RUBY_READING_TAGS = ["rt", "rp", "rtc"]


def _strip_ruby_readings(html_content: str) -> str:
    """Toglie le letture da un documento prima di ogni analisi, cosi' spariscono
    anche dai titoli. Con <ruby> e <rb> va via il confine fra i pezzi, o "第一章"
    con la lettura su "一" diventava il titolo "第 一 章"."""
    if "<rt" not in html_content:
        return html_content
    soup = BeautifulSoup(html_content, "lxml")
    for tag in soup.find_all(_RUBY_READING_TAGS):
        if not tag.decomposed:
            tag.decompose()
    for tag in soup.find_all(["ruby", "rb", "rbc"]):
        tag.unwrap()
    return str(soup)


def _strip_toc_readings(book: epub.EpubBook) -> None:
    """Lo stesso per i titoli dell'indice EPUB3 (nav), che ebooklib legge come
    testo unico: la voce di <ruby>猫<rt>ねこ</rt></ruby> e' "猫ねこ"."""
    titles = {}
    for item in book.get_items():
        content = getattr(item, "content", b"") or b""
        if not isinstance(item, epub.EpubNav) or b"<rt" not in content:
            continue
        soup = BeautifulSoup(content, "lxml")
        for tag in soup.find_all(["a", "span"]):
            if tag.find("rt"):
                # get_text() di BeautifulSoup salta da se' il testo di <rt> e <rp>
                titles["".join(tag.find_all(string=True))] = tag.get_text()

    def walk(entries):
        for entry in entries:
            node, children = entry if isinstance(entry, tuple) else (entry, ())
            node.title = titles.get(node.title, node.title)
            walk(children)

    if titles:
        walk(book.toc)


def html_to_text(html_content: str) -> str:
    """Converte HTML in testo pulito per TTS."""
    html_content = _strip_ruby_readings(html_content)
    soup = BeautifulSoup(html_content, "lxml")

    # Prima di togliere i <sup>, che contengono i rimandi
    _drop_backlinked_notes(soup)
    # Prima di togliere <sup> e immagini: apici e lettrine fanno parte del testo
    _apply_uppercase_numerals(soup)
    _keep_word_superscripts(soup)
    _join_drop_initials(soup)

    # Rimuovi completamente tag non voluti
    for tag_name in TAGS_TO_REMOVE_WITH_CONTENT:
        for tag in soup.find_all(tag_name):
            tag.decompose()

    # Rimuovi commenti HTML (non utili per TTS, es. "new page: back: notes")
    for comment in soup.find_all(string=lambda t: isinstance(t, Comment)):
        comment.extract()

    # Rimuovi note (epub:type, class, role)
    for tag in soup.find_all(True):
        if should_skip_element(tag):
            tag.decompose()

    # Rimuovi link a note (<a> con href="#note...", "#fn...", "#ref...", ecc.)
    NOTE_HREF_PATTERNS = ("#note", "#fn", "#endnote", "#footnote",
                          "#ref", "#bib", "#cite", "#annot", "#en-",
                          "#sdfootnote", "#_ftn", "#_edn")
    for a_tag in soup.find_all("a"):
        href = (a_tag.get("href") or "").lower()
        if any(n in href for n in NOTE_HREF_PATTERNS):
            a_tag.decompose()
            continue
        # epub:type noteref su <a>
        epub_type = (a_tag.get("epub:type") or "").lower()
        if "noteref" in epub_type:
            a_tag.decompose()
            continue
        # <a> che contiene solo un numero (tipico riferimento a nota)
        a_text = a_tag.get_text(strip=True)
        if a_text.isdigit() and len(a_text) <= 3:
            a_tag.decompose()
            continue

    for span in soup.find_all("span", id=_EBOOKMAKER_IMG_ID_RE):
        span.decompose()

    # Rimandi all'indice: un blocco fatto solo di un link interno intitolato
    # "Inhoud", "Contents", "Indice"... Project Gutenberg mette in testa a ogni
    # capitolo <div class="inhoud"><a href="...-h-0.htm.html#Inhoud">Inhoud</a>
    # </div> e De Leeuw van Vlaanderen diceva "Inhoud." a ogni capitolo
    # (catalogo, 08/11/2026).
    for blk in soup.find_all(["p", "div"]):
        if getattr(blk, "decomposed", False):
            continue
        links = blk.find_all("a")
        if len(links) != 1:
            continue
        blk_text = blk.get_text(" ", strip=True)
        href = (links[0].get("href") or "").strip().lower()
        if (blk_text == links[0].get_text(" ", strip=True) and href
                and not href.startswith(("http:", "https:", "mailto:"))
                and blk_text.lower().strip(".:;–—- ") in _NAV_LINK_TITLES):
            blk.decompose()

    # Indici di sezione: elenchi di soli link ad altri documenti del libro
    # (ws-export: "<h2>Indice</h2><ul>" con i capitoli di ogni parte, letto
    # "Indice. Capitolo 1. Capitolo 2..." in I Vicere', 06/11/2026). Con
    # l'elenco va via la sua intestazione "Indice".
    for lst in soup.find_all(["ul", "ol"]):
        if getattr(lst, "decomposed", False) or not _is_link_list(lst):
            continue
        head = lst.find_previous_sibling(True)
        if head is not None and head.name in HEADING_TAGS:
            head_text = head.get_text(" ", strip=True)
            if len(head_text) <= 40 and _title_is_non_content(head_text, _INLINE_INDEX_HEADERS):
                head.decompose()
        lst.decompose()

    # Estrai testo
    body = soup.find("body") or soup
    parts = extract_text_from_element(body)
    text = "".join(parts)

    return text


# ═══════════════════════════════════════════════════════════════════
# PULIZIA E OTTIMIZZAZIONE TESTO PER TTS
# ═══════════════════════════════════════════════════════════════════

def clean_text_for_tts(text: str, expand_abbr: bool = True, lang: str = "") -> str:
    """Pulisce e ottimizza il testo per la sintesi vocale. `lang`: lingua del
    libro dai metadati, per le abbreviazioni (text_reflow.expand_abbreviations)."""

    # 1. Normalizza Unicode (NFC)
    text = unicodedata.normalize("NFC", text)
    # Trattino morbido (U+00AD): "bri\u00adlhante" arrivava intero al TTS.
    text = strip_soft_hyphens(text)
    # Spazi tipografici francesi dentro le virgolette: \u00ab\u00a0Faust\u00a0\u00bb -> \u00abFaust\u00bb.
    # Solo spazi indivisibili: il tedesco apre con \u00bb e chiude con \u00ab ("\u00bbNun,\u00ab
    # sagte ich"), e lo spazio normale li' separa le parole.
    text = re.sub(r"\u00ab[\u00a0\u202f\u2009]+", "\u00ab", text)
    text = re.sub(r"[\u00a0\u202f\u2009]+\u00bb", "\u00bb", text)

    # 2. Sostituisci caratteri problematici
    replacements = {
        "\u00a0": " ",      # Non-breaking space → spazio
        "\u200b": "",       # Zero-width space → rimuovi
        "\u200c": "",       # Zero-width non-joiner
        "\u200d": "",       # Zero-width joiner
        "\ufeff": "",       # BOM
        "\u2013": " — ",    # En-dash → em-dash con spazi (pausa naturale)
        "\u2014": " — ",    # Em-dash → con spazi
        "\u2018": "'",      # Virgolette smart → dritte
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2026": "...",    # Ellipsis
        "\u00ab": '"',      # Guillemets «»
        "\u00bb": '"',
        "\u2022": "",       # Bullet
        "\u25cf": "",       # Black circle
        "\u25cb": "",       # White circle
        "\u25a0": "",       # Black square
        "\u25a1": "",       # White square
        "\u25aa": "",       # Small black square
        "\u25ab": "",       # Small white square
        "\u25b6": "",       # Right triangle
        "\u25c0": "",       # Left triangle
        "\u2023": "",       # Triangular bullet
        "\u2043": "",       # Hyphen bullet
        "\u204b": "",       # Reversed pilcrow
        "\u2020": "",       # Dagger †
        "\u2021": "",       # Double dagger ‡
        "\u00a7": "",       # Section sign §
        "\u00b6": "",       # Pilcrow ¶
        # Degree sign ° non qui: si legge nella lingua del libro (text_reflow, passo 4)
        "\u00b9": "",       # Superscript 1
        "\u00b2": "",       # Superscript 2
        "\u00b3": "",       # Superscript 3
        "\u2070": "",       # Superscript 0
        "\u2074": "",       # Superscript 4
        "\u2075": "",       # Superscript 5
        "\u2076": "",       # Superscript 6
        "\u2077": "",       # Superscript 7
        "\u2078": "",       # Superscript 8
        "\u2079": "",       # Superscript 9
    }
    for old, new in replacements.items():
        text = text.replace(old, new)

    # 2b. Rimuovi caratteri di formattazione inutili per la lettura
    # Asterischi dei nomi taciuti ("la comtesse de ***", "Mme de B***"): con lo
    # spazio prima dei segni ("de *** ;") ne restava uno, letto dal TTS.
    text = re.sub(r"\*{3,}", "", text)
    text = re.sub(r"(?m)^#{1,6}\s*", "", text)    # Markdown headings a inizio riga (# ## ### ...)
    text = re.sub(r"(?<!\w)#+(?!\w)", "", text)    # # isolati (non dentro parole come C#)
    text = re.sub(r"\*{1,3}(\S)", r"\1", text)  # *bold* / **bold** → solo testo
    text = re.sub(r"(\S)\*{1,3}", r"\1", text)  # chiusura bold/italic
    text = re.sub(r"_{2,}", "", text)            # Underscore decorativi __
    text = re.sub(r"~{2,}", "", text)            # Tilde decorativi ~~strikethrough~~
    text = re.sub(r"`+", "", text)               # Backtick di codice
    text = re.sub(r"\|", " ", text)               # Pipe (artefatti di tabelle)
    text = re.sub(r"\\(?![nrt])", "", text)       # Backslash non-escape
    text = re.sub(r"<[^>]+>", "", text)          # Tag HTML residui
    text = re.sub(r"&\w+;", "", text)            # Entità HTML residue (&amp; ecc.)
    text = re.sub(r"&\#\d+;", "", text)          # Entità HTML numeriche
    # Processing instructions XML/EPUB residue (marcatori di pagina editoriali)
    # Cattura tutte le varianti:
    #   <?dp n="28" folio="22" ?>          — XML PI completa
    #   ?dp n="28" folio="22" ?            — con delimitatori ?
    #   ??dp n="18" folio="12"??           — con doppi delimitatori ??
    #   dp n="18" folio="12"               — senza delimitatori (residuo puro)
    text = re.sub(r"<\?[^?]*\?>", "", text)      # XML PI completa: <?...?>
    # Prima rimuovi il pattern base (senza ?), poi pulisci i ? orfani residui
    text = re.sub(r"\bdp\s+n=[\"']?\d+[\"']?\s+folio=[\"']?\d*[\"']?\s*", "", text)
    text = re.sub(r"\?{1,3}\s*dp\s+[^?\n]*\?{1,3}", "", text)  # con delimitatori ?
    # Pulisci ? orfani (residui da PI consecutive):
    #  - "? ??" o " ???" → spazi/vuoto (? non preceduti da lettera = non domande)
    # Prima, il "?" della tipografia francese, staccato dalla parola da uno
    # spazio fine ("bord ?"): la regola sotto lo toglieva come residuo e
    # ogni domanda dei libri francesi perdeva il punto (catalogo, 09/11/2026).
    # Ne' e' un residuo il "?" dopo una cifra, una virgoletta, un punto
    # ("en 1830?", "«Faust»?", "mais...?") o una lettera non latina.
    text = re.sub(r"(?<=[\w\"'.)\]»])[ \t   ]+(?=\?(?!\?))", "", text)
    text = re.sub(r"(?<![^\W_])(?<![\"'.)\]»])\s*\?+\s*", " ", text)  # ? senza parola prima

    # 3. Rimuovi pattern di rumore
    #  - LINE_SKIP_PATTERNS: la riga e' SOLO rumore (numero di pagina, riga
    #    di separatori, processing instruction editoriale) -> scartata intera.
    #  - NOISE_PATTERNS: rimuovono SOLO la porzione di testo che matcha (via
    #    re.sub su tutta la riga), mai l'intera riga. Tutti i pattern vengono
    #    applicati in sequenza (niente break): una riga puo' contenere piu'
    #    rumori (es. "[1] ... §").
    # NB storico: prima questo loop usava re.match()+break e, quando un
    # pattern di rumore cadeva a inizio riga, scartava o sostituiva l'INTERA
    # riga -> un paragrafo narrativo che iniziava con "[1]", un URL o
    # "(vedi ...)" spariva. LINE_SKIP_PATTERNS era definito ma mai usato.
    lines = text.split("\n")
    cleaned_lines = []
    for line in lines:
        if any(re.match(p, line) for p in LINE_SKIP_PATTERNS):
            continue
        for pattern, replacement in NOISE_PATTERNS:
            line = re.sub(pattern, replacement, line)
        cleaned_lines.append(line)
    text = "\n".join(cleaned_lines)

    # 4. Espandi abbreviazioni della lingua del libro (regola unica in
    # text_reflow, condivisa con TXT/ABM)
    if expand_abbr:
        text = text_reflow.expand_abbreviations(text, lang)

    # 5. Gestione numeri romani per capitoli: normalizza la spaziatura fra
    # il marcatore e il numerale, lasciandoli nell'ordine di lettura.
    # NB storico: questa funzione prendeva m.group(1) (il PREFISSO) credendolo
    # il numerale e restituiva i due invertiti; il match, case-insensitive
    # anche sul numerale, scambiava per numero romano la "i" iniziale di una
    # parola comune. "capitolo intendo" diventava "i capitolontendo" e
    # "Capitolo IV" diventava "IV Capitolo": il testo TTS di qualunque libro
    # italiano contenente "capitolo i..." o "parte i..." usciva corrotto.
    # Il \b finale impedisce che il numerale mangi l'inizio di una parola.
    def roman_to_readable(m):
        return f"{m.group(1)} {m.group(2)}"

    text = re.sub(
        r"(Capitolo|Chapter|Cap\.?|Parte|Part)\s+((?=[MDCLXVI])[MDCLXVI]+)\b",
        roman_to_readable,
        text,
        flags=re.IGNORECASE,
    )

    # 6. Normalizza spazi e righe vuote
    text = re.sub(r"[ \t]+", " ", text)           # Spazi multipli → singolo
    text = re.sub(r" *\n *", "\n", text)           # Trim spazi intorno a newline
    text = re.sub(r"\n{4,}", "\n\n\n", text)       # Max 3 newline consecutive
    text = re.sub(r"(\n\s*){3,}", "\n\n", text)    # Righe vuote eccessive
    # Parole sillabate a fine riga o fra due <p> ("ac-" / "cepted"), tipiche
    # degli EPUB convertiti da PDF: senza unione il TTS legge due frammenti.
    text = dehyphenate_breaks(text)

    # 7. Pulisci punteggiatura
    text = re.sub(r"\s+([.,;:!?])", r"\1", text)   # Spazio prima di punteggiatura
    # Punteggiatura ripetuta: l'ultimo segno, doppio. Con i puntini la domanda
    # o l'esclamazione resta: "qué…?" -> "qué?" (col "\1\1" era "??"), e
    # "Aiuto!..." di Verga -> "Aiuto!.." (era "Aiuto..", senza esclamazione).
    def collapse_punctuation(m):
        run = m.group(0)
        core = run.strip(".,;:")
        if "." in run and core[-1:] in ("?", "!"):
            return core[-1] + (".." if run.endswith(".") else "")
        return run[-1] * 2

    text = re.sub(r"[.,;:!?]{3,}", collapse_punctuation, text)
    text = re.sub(r'"{2,}', '"', text)              # Virgolette doppie
    # Punto/esclamativo/interrogativo attaccato a parola successiva senza spazio
    # Es: "fine.Inizio" → "fine. Inizio", "no!Fermati" → "no! Fermati"
    # Evita: "..." (ellipsis già gestiti), decimali "3.14" (cifra, non lettera)
    # NB: le abbreviazioni (ecc., dott., ...) sono già espanse allo step 4
    text = re.sub(r"([.!?])([A-Za-zÀ-ÖØ-öø-ÿ])", r"\1 \2", text)

    # 8. Rimuovi righe troppo corte isolate (probabilmente artefatti)
    lines = text.split("\n")
    result_lines = []
    for i, line in enumerate(lines):
        stripped = line.strip()
        # In giapponese, cinese e coreano due caratteri sono una parola o una
        # frase: «序章», «雨。» e «え？» sparivano dal libro (30/12/2026).
        noise_chars = 1 if _DENSE_SCRIPT_RE.search(stripped) else 2
        if stripped and len(stripped) <= noise_chars and stripped[-1] not in ".!?:":
            # Riga cortissima senza punteggiatura — probabilmente rumore
            continue
        result_lines.append(line)
    text = "\n".join(result_lines)

    # 9. Assicura che il testo finisca con un punto
    text = text.strip()
    if text and text[-1] not in ".!?…。！？":
        text += "."

    return text


def format_heading_for_tts(heading: str) -> str:
    """Formatta un heading di capitolo per lettura TTS naturale."""
    if not heading:
        return ""
    heading = str(heading).strip()

    # Ordinali italiani/inglesi per matching numerico
    _ORDINALS = (
        r"primo|secondo|terzo|quarto|quinto|sesto|settimo|ottavo|nono|decimo"
        r"|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth"
    )

    # Rimuovi numerazione tipo "Capitolo 1:" / "Chapter 3 -" e tieni solo il titolo
    # ma mantieni "Capitolo X" se è l'unica cosa.
    # NB: \b dopo "Cap\.?" evita che "Cap" matchi come prefisso di "Capitolo".
    m = re.match(
        rf"^(Capitolo|Chapter|Cap\.?\b|Parte|Part|Sezione|Section)\s*[.:—\-]?\s*"
        rf"(\d+|[IVXLCDM]+|{_ORDINALS})\s*[.:—\-]?\s*(.*)",
        heading,
        re.IGNORECASE,
    )
    if m:
        prefix = m.group(1)
        number = m.group(2)
        title = m.group(3).strip(" .:—-")
        if title:
            return f"{prefix} {number}. {title}."
        else:
            return f"{prefix} {number}."

    # Se è solo un titolo, aggiunge punto finale per pausa TTS
    if heading and heading[-1] not in ".!?":
        heading += "."

    return heading


# ═══════════════════════════════════════════════════════════════════
# EPUB PARSING
# ═══════════════════════════════════════════════════════════════════

def detect_chapter_title(html_content: str) -> Optional[str]:
    """Tenta di estrarre il titolo del capitolo dall'HTML."""
    soup = BeautifulSoup(html_content, "lxml")

    # Cerca il primo heading
    for tag_name in ["h1", "h2", "h3"]:
        tag = soup.find(tag_name)
        if tag:
            # sep " ": titoli spezzati in <span> adiacenti (export Word)
            title = tag.get_text(" ", strip=True)
            if title and len(title) < 200:
                return title

    # Cerca titolo in <title>
    title_tag = soup.find("title")
    if title_tag:
        title = title_tag.get_text(" ", strip=True)
        if title and len(title) < 200 and title.lower() not in ("", "untitled", "unknown"):
            return title

    return None


# Marcatori di apertura capitolo/parte in prosa (multilingua) usati per
# derivare un titolo quando l'HTML non ha heading semantici né <title> utile
# (tipico degli export da Word: il titolo vive in un <p class="block_..">).
_CHAPTER_MARKER_RE = re.compile(
    r"^\s*(chapitre|chapter|capitolo|cap[íi]tulo|kapitel|cap\.?|"
    r"parte|part|première partie|deuxième partie|troisième partie|"
    r"partie|prologue|prologo|epilogue|epilogo|"
    r"introduzione|introduction|préface|prefazione|preface)\b",
    re.IGNORECASE,
)


def _derive_chapter_title(html_content: str) -> Optional[str]:
    """Deriva un titolo di capitolo dal corpo quando detect_chapter_title fallisce.

    Cerca nei primi blocchi (<p>/<div>/heading) un testo breve che apra con un
    marcatore di capitolo/parte (es. "Chapitre 1", "Première partie"). Serve per
    EPUB (export Word) privi di heading semantici e con <title> generico
    ("Unknown"), dove il titolo reale è un paragrafo stilizzato in testa.
    """
    real = detect_chapter_title(html_content)
    if real:
        return real
    try:
        soup = BeautifulSoup(html_content, "lxml")
    except Exception:
        return None
    body = soup.find("body") or soup
    checked = 0
    for tag in body.find_all(["p", "div", "h1", "h2", "h3", "h4", "h5", "h6"]):
        text = tag.get_text(" ", strip=True)
        if not text:
            continue
        checked += 1
        if len(text) <= 80 and _CHAPTER_MARKER_RE.match(text):
            # Normalizza spazi interni (gli export Word spezzano le cifre in
            # span separati: "Chapitre 1 0" -> "Chapitre 10").
            return re.sub(r"(?<=\d)\s+(?=\d)", "", re.sub(r"\s+", " ", text)).strip()
        if checked >= 6:
            break  # il titolo, se c'è, è nei primissimi blocchi
    return None


# ═══════════════════════════════════════════════════════════════════
# RILEVATORE DI SUDDIVISIONI PER PATTERN TESTUALE (condiviso con pdf_to_tts)
# ═══════════════════════════════════════════════════════════════════
# Marcatori di capitolo/parte riconosciuti dal solo testo, su riga isolata.
# Usato: (1) dal parsing PDF come terzo segnale-titolo (oltre a font-size e
# grassetto); (2) dal parsing EPUB per ri-segmentare libri sotto-strutturati
# (indice con <4 capitoli). Vive qui, nel modulo base, perché pdf_to_tts
# importa da epub_to_tts (l'inverso creerebbe un import circolare).
#
# Copertura linguistica allineata (almeno) alle lingue con prompt di
# ottimizzazione dedicato in prompt_opt_AI/ (de, en, es, fr, hi, it, pt, ru, zh).
_DIVIDER_NUMBER = (
    r"(?:\d{1,3}"                               # arabo: 1, 42
    r"|[०-९]{1,3}"                              # devanagari (hi): १, ४२
    r"|[ivxlcdm]{1,7}"                          # romano: I, IV, Xii
    # cardinali inglesi (en: "Chapter One")
    r"|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve"
    r"|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty"
    r"|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred"
    # ordinali italiani (it: "Parte prima", "Capitolo terzo")
    r"|prim[oa]|second[oa]|terz[oa]|quart[oa]|quint[oa]|sest[oa]|settim[oa]"
    r"|ottav[oa]|non[oa]|decim[oa]|undicesim[oa]|dodicesim[oa]"
    # ordinali francesi (fr: "Première partie")
    r"|premi(?:er|ère)|deuxième|troisième|quatrième|cinquième|sixième"
    r"|septième|huitième|neuvième|dixième|onzième|douzième"
    # ordinali spagnoli/portoghesi (es/pt: "Capítulo primero", "Parte primeira")
    r"|primer[oa]?|segund[oa]|tercer[oa]|cuart[oa]|sext[oa]|s[ée]ptim[oa]"
    r"|octav[oa]|noven[oa]|d[ée]cim[oa]|primeir[oa]|terceir[oa]|s[ée]tim[oa]|oitav[oa]"
    # ordinali tedeschi con declinazione (de: "Erstes Kapitel"→"Kapitel erste…")
    r"|erste[nrs]?|zweite[nrs]?|dritte[nrs]?|vierte[nrs]?|fünfte[nrs]?"
    r"|sechste[nrs]?|siebte[nrs]?|achte[nrs]?|neunte[nrs]?|zehnte[nrs]?"
    # ordinali russi (ru: "Глава первая"; f./m.)
    r"|перв(?:ая|ый)|втор(?:ая|ой)|треть(?:я|ий)|четв[её]рт(?:ая|ый)"
    r"|пят(?:ая|ый)|шест(?:ая|ой)|седьм(?:ая|ой)|восьм(?:ая|ой)"
    r"|девят(?:ая|ый)|десят(?:ая|ый)|одиннадцат(?:ая|ый)|двенадцат(?:ая|ый)"
    # ordinali hindi (hi)
    r"|प्रथम|पहल[ीा]|द्वितीय|दूसर[ीा]|तृतीय|तीसर[ीा]|चतुर्थ|चौथा)"
)
_DIVIDER_KEYWORD = (
    r"chapter|chapitre|capitolo|cap[íi]tulo|kapitel"          # en/fr/it/es-pt/de
    r"|part|partie|parte|teil|section|sezione|canto"          # parte/sezione
    r"|book|livre|libro|livro|buch"                           # libro
    r"|глава|часть|книга|том|раздел"                          # ru
    r"|अध्याय|भाग|खण्ड|खंड"                                    # hi
)
_DIVIDER_STANDALONE = (
    r"prologue|prologo|pr[óo]logo|vorwort"                    # prologo
    r"|epilogue|epilogo|ep[íi]logo|nachwort"                  # epilogo
    r"|preface|prefazione|pr[ée]face|pref[áa]cio|vorrede"     # prefazione
    r"|introduction|introduzione|introducci[óo]n|introdu[çc][ãa]o|einleitung"  # introduzione
    r"|conclusion|conclusione|conclusi[óo]n|conclus[ãa]o|schluss"              # conclusione
    r"|пролог|эпилог|введение|заключение|предисловие|послесловие"              # ru
    r"|प्रस्तावना|भूमिका|उपसंहार"                              # hi
)
# Fine-token: confine di parola \b OPPURE seguito da spazio/punteggiatura/fine.
# Il solo \b fallisce dopo le grafie con segni combinanti (ordinali Devanagari
# come "पहला" che finiscono con una matra), ma conserva il backtracking che
# impedisce a "four" di matchare dentro "fourteen".
_TOK_END = r"(?:\b|(?=[\s.,:;!?—–\-]|$))"
# Giapponese, cinese e coreano: «第一話», «第2章», «제1장», «1장». Elenco unico,
# lo usano i marcatori e le voci d'indice (`_DENSE_ENTRY_RE`). Senza 제 valgono
# solo 장, 부 e 화 staccati da cio' che segue (권, 편 e 절 contano libri e opere),
# e non i contatori: «3장 정도가» (tre fogli), «1부 리그에서» (serie A).
_DENSE_DIVIDER = (
    r"(?:[第제]\s*[\d一二三四五六七八九十百千〇]+\s*(?:部分|部(?!分)|[章回節节話话編编巻卷篇集장부화편권절])"
    r"|\d{1,3}\s?[장부화](?![가-힣]|\s+(?:리그|능선"
    r"|(?:정도|가량|이상|이하|미만|남짓|이내|분량|연속|중|넘게|넘는)[가는은를을의로도만에]?\b)))"
)
# Cio' che dopo il marcatore ne fa una riga di testo. Li' non ci sono maiuscole
# a distinguere il titolo dalla frase, e nei PDF la frase puo' cominciare la riga.
_DENSE_NOT_A_TITLE = (
    r"(?!"
    r"[\u3041-\u3096\uac00-\ud7a3的]"             # particella: 第二話で, 제2장에서, 第一章的
    r"|目|以[降後后前来來]"                          # 第二回目, 第二話以降
    r"|(?<=部)[隊队長长門门]|(?<=回)[戦战合]|(?<=[節节])[課课]"    # 第一部隊, 第二回戦
    r"|(?<=[話话])者|(?<=[編编])[隊队]|(?<=集)[団團团合会會]"
    r"|\s*[（(]?(?:完|了|완)[）)]?\s*$"               # nota di chiusura: 第一話　了
    r"|.*[다요죠]\.\s*$"                            # frase coreana chiusa
    r")"
)
_KW = r"(?:" + _DIVIDER_KEYWORD + r")"
_NUM = _DIVIDER_NUMBER  # già racchiuso in (?:...)
_CHAPTER_DIVIDER_PATTERN = (
    r"^\s*(?:"
    # keyword + numero: "Chapter 4", "Capitolo III", "Parte prima", "अध्याय पहला"
    + _KW + r"\s+" + _NUM + _TOK_END
    # numero + keyword: "Première partie", "Erstes Kapitel", "Prima parte"
    + r"|" + _NUM + r"\s+" + _KW + _TOK_END
    # niente \b dopo le parole standalone: fallisce sulle grafie con segni
    # combinanti (Devanagari); la coda è comunque validata da islower()
    + r"|(?:" + _DIVIDER_STANDALONE + r")"
    + r"|" + _DENSE_DIVIDER + _DENSE_NOT_A_TITLE
    + r")"
)
CHAPTER_DIVIDER_RE = re.compile(_CHAPTER_DIVIDER_PATTERN, re.IGNORECASE | re.UNICODE)


def is_chapter_marker_line(text: str) -> bool:
    """True se la riga è un marcatore di suddivisione (capitolo/parte/prologo…).

    Richiede una riga *isolata* e breve, e che dopo il marcatore la riga finisca
    oppure continui come un titolo (maiuscola o punteggiatura). Se dopo il
    marcatore prosegue in minuscolo è una frase di corpo, non un titolo:
    "Chapter four introduced a concept…" → NON è un marcatore, mentre
    "Chapter Four" e "Chapter Three — The Hidden Path" lo sono. In giapponese,
    cinese e coreano, senza maiuscole, decide `_DENSE_NOT_A_TITLE`.
    """
    if not text:
        return False
    text = text.strip()
    if len(text) >= 80 or len(text.split()) > 12:
        return False
    # Riga che finisce con virgola o punto e virgola: frase di corpo andata a
    # capo dopo un rimando ("…companion discussion to / Chapter 18. Just as
    # good people stay for good reasons,"), non un titolo.
    # In giapponese e cinese anche col punto ("第二章で述べたように、彼は去った。").
    if text.endswith((",", ";", "、", "，", "；", "。")):
        return False
    m = CHAPTER_DIVIDER_RE.match(text)
    if not m:
        return False
    rest = text[m.end():].lstrip()
    # Riga esattamente uguale al marcatore, oppure titolo che segue (non
    # inizia con lettera minuscola → non è la prosecuzione di una frase).
    return not rest or not rest[0].islower()


# Titolo fatto del numero del capitolo, romano o arabo, con l'eventuale
# sottotitolo ("XLIII", "12.", "IV. Gli altarini"): l'indice di molti EPUB
# (Wikisource, Gutenberg) non porta la parola "capitolo".
_BARE_CHAPTER_NUMBER_RE = re.compile(
    r"^\s*(?:[IVXLCDM]{1,8}|\d{1,3}|[一二三四五六七八九十百〇]{1,5})\s*(?:[.:)\-–—]\s*\S.*|[.:)]?)\s*$")


def is_short_numbered_chapter(text: str, title: str, after_content: bool) -> bool:
    """Sezione sotto le soglie di `is_content_chapter` che e' comunque un
    capitolo: titolo da capitolo ("XLIII", "Capitolo 12", "Epilogo") dopo
    almeno un capitolo gia' tenuto, e testo oltre il titolo.

    Sono le lettere di una riga dei romanzi epistolari e i capitoli di una
    frase, che la soglia di lunghezza scambiava per frontespizi: Storia di
    una capinera perdeva in silenzio le lettere XLIII e XLIV (catalogo
    gratuito, 05/11/2026). Frontespizio e colophon stanno prima del primo
    capitolo o hanno un titolo da apparato, quindi restano fuori.

    Il numero puo' stare anche nella prima riga del testo, col titolo d'indice
    che e' il sottotitolo: "CAPITULO CXXXVI" sotto la voce "Inutilidade", il
    capitolo di una frase di Memorias Posthumas de Braz Cubas (06/11/2026).
    """
    if not after_content or not title or _title_is_non_content(title):
        return False
    t = title.strip()
    body = _remove_duplicate_heading((text or "").strip() + "\n", title).strip()
    if not (_BARE_CHAPTER_NUMBER_RE.match(t) or is_chapter_marker_line(t)):
        first, _, rest = body.partition("\n")
        if not (is_chapter_marker_line(first.strip()) and rest.strip()):
            return False
    # "\n" in coda: la pagina col solo titolo ("XLIII") resta vuota.
    return bool(body)


# Lunghezza minima di un capitolo; sotto e' probabile un frontespizio, un colophon.
CONTENT_MIN_CHARS = 100
CONTENT_MIN_WORDS = 30


def is_too_short(text: str) -> bool:
    """Testo sotto le soglie di lunghezza di un capitolo (`is_content_chapter`)."""
    clean = (text or "").strip()
    return len(clean) < CONTENT_MIN_CHARS or count_words(clean) < CONTENT_MIN_WORDS


# In giapponese, cinese e coreano 15 caratteri sono una frase intera
# («彼は頷いた。», "그는 고개를 끄덕였다."): un capitolo di battute sembrava un
# indice. Vi e' "corta" la riga di pochi caratteri che non chiude una frase, o
# quella che comincia col numero di un capitolo ("第一章　旅立ち", "3. 海へ", "제2장").
_DENSE_SCRIPT_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7a3]")
_DENSE_SHORT_LINE_CHARS = 6
_DENSE_ENTRY_MAX_CHARS = 40
_DENSE_ENTRY_RE = re.compile(
    r"^(?:" + _DENSE_DIVIDER +
    r"|(?:\d{1,3}|[一二三四五六七八九十百〇]{1,5})(?:\s*[.．、:：)）]|\s))")
_SENTENCE_CLOSE_RE = re.compile(r"[。．.！!？?…」』）)\"'”’―—]$")


def _is_short_line(line: str) -> bool:
    """Riga cortissima, tipica di un indice o di un elenco."""
    if not _DENSE_SCRIPT_RE.search(line):
        return len(line) < 15
    if _DENSE_ENTRY_RE.match(line):
        return len(line) < _DENSE_ENTRY_MAX_CHARS
    return len(line) < _DENSE_SHORT_LINE_CHARS and not _SENTENCE_CLOSE_RE.search(line)


def is_content_chapter(text: str, title: str = "", lenient: bool = False) -> bool:
    """
    Determina se un blocco di testo è un capitolo con contenuto narrativo reale.

    Se lenient=True, usa soglie più permissive per le euristiche content-based.
    Questo è il principio: "meglio preservare in eccesso che perdere contenuto narrativo".
    Usato nel percorso di recupero (salvage) di sezioni da documenti misti.
    """
    if text is None:
        return False
    clean = text.strip()

    # Troppo corto — probabilmente frontespizio, colophon, ecc.
    if is_too_short(clean):
        return False

    # Filtra pagine tipicamente non-contenuto (multilingua). Match per parola
    # intera (lista canonica NON_CONTENT_TITLE_PHRASES) per non scartare
    # titoli legittimi che contengono un token corto come substring.
    if _title_is_non_content(title):
        return False

    # Euristica content-based: rileva sezioni non-narrative dal contenuto
    # In modalità lenient, le soglie sono più permissive per preservare
    # contenuto ambiguo (es. epiloghi con riferimenti a date storiche)
    lines = clean.split("\n")
    non_empty = [l.strip() for l in lines if l.strip()]
    if non_empty:
        n_lines = len(non_empty)

        # 1. Troppo righe cortissime → probabile indice/elenco
        short_lines = sum(1 for l in non_empty if _is_short_line(l))
        short_threshold = 0.85 if lenient else 0.7
        if n_lines > 10 and short_lines / n_lines > short_threshold:
            return False

        # 2. Alta densità di numeri di pagina → probabile indice
        page_ref_lines = sum(1 for l in non_empty
                            if re.search(r"\b\d{1,4}\s*$", l)  # riga finisce con numero
                            or re.search(r"\.\s*\.\s*\.\s*\d", l))  # puntini + numero
        page_threshold = 0.6 if lenient else 0.4
        if n_lines > 5 and page_ref_lines / n_lines > page_threshold:
            return False

        # 3. Alta densità di pattern bibliografici
        # In modalità lenient, richiede pattern più specifici: le menzioni
        # di anni in prosa narrativa (es. "nel 1930") NON contano come biblio.
        # Un vero entry bibliografico ha tipicamente: anno tra parentesi,
        # riferimenti a pagine, editori, o pattern "Autore (anno)".
        if lenient:
            # Pattern bibliografico stretto: richiede anno tra parentesi
            # O pattern "Autore, Titolo, anno" O riferimenti a pagine
            bib_count = sum(1 for l in non_empty
                           if (re.search(r"\(\d{4}\)", l)         # anno tra parentesi
                               or re.search(r"\bpp?\.\s*\d", l)   # p. 123 / pp. 123
                               or re.search(r"\b(Press|Publisher|Publ\.|Ed\.|Verlag)\b", l, re.I))
                           and len(l) > 40)
            bib_threshold = 0.5
        else:
            bib_count = sum(1 for l in non_empty
                           if re.search(r"\b(19|20)\d{2}\b", l)   # anno pubblicazione
                           and re.search(r"[,;]\s", l)            # separatori multipli
                           and len(l) > 40)
            bib_threshold = 0.5
        if n_lines > 5 and bib_count / n_lines > bib_threshold:
            return False

        # 4. Testo che inizia con tipici pattern di colophon/copyright
        first_500 = clean[:500].lower()
        colophon_signals = [
            "tutti i diritti", "all rights reserved", "tous droits",
            "prima edizione", "first published", "printed in",
            "stampato in", "finito di stampare", "tipografia",
            "isbn", "© ", "propriet", "vietata la riproduzione",
            # Quasi nessun EPUB italiano usa il simbolo ©: scrive
            # "Copyright 1999, 2002 Garzanti Libri". E il frontespizio
            # porta quasi sempre il titolo originale dell'opera.
            "copyright", "titolo originale", "original title",
            "titre original", "título original",
            # Giapponese, cinese, coreano (30/12/2026)
            "発行所", "発行者", "印刷所", "初版発行", "無断転載", "無断複製", "落丁", "著作権法",
            "出版发行", "责任编辑", "版权所有", "版次", "印刷厂", "图书在版编目",
            "出版發行", "責任編輯", "版權所有", "印刷廠",
            "펴낸이", "펴낸곳", "발행인", "발행처", "출판등록", "무단 전재", "1쇄",
        ]
        colophon_min = 3 if lenient else 2
        if sum(1 for s in colophon_signals if s in first_500) >= colophon_min:
            return False

    return True


def _is_title_content(title: str) -> bool:
    """
    Verifica se un titolo indica contenuto narrativo (non apparato critico).

    Versione leggera di is_content_chapter: controlla solo il titolo,
    senza requisiti di lunghezza del testo. Usata per sezioni da TOC
    dove l'intro può essere breve ma il marcatore strutturale è utile.
    """
    return not _title_is_non_content(title)


def _chapters_to_lines(chapters: list) -> list:
    """Concatena le righe di tutti i capitoli, con un confine vuoto tra loro."""
    lines = []
    for ch in chapters:
        lines.extend(ch.text.split("\n"))
        lines.append("")
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def _is_index_entry_line(line: str) -> bool:
    """Riga candidata a voce di indice: breve, isolata, senza aspetto di prosa."""
    s = line.strip()
    if _DENSE_SCRIPT_RE.search(s):
        # Un paragrafo giapponese di 60 caratteri e' una riga sola "breve": senza
        # guardare come finisce, dopo "目次" si toglieva dal libro anche la prosa.
        return len(s) < _DENSE_ENTRY_MAX_CHARS and bool(
            _DENSE_ENTRY_RE.match(s) or not _SENTENCE_CLOSE_RE.search(s))
    return 0 < len(s) < 80 and len(s.split()) <= 12


# Intestazioni che aprono un indice testuale interno al libro (sotto-insieme
# "Indice / TOC" di NON_CONTENT_TITLE_PHRASES).
_INLINE_INDEX_HEADERS = (
    "indice", "indice generale", "indice dei contenuti", "sommario",
    "table of contents", "contents", "table des matières", "sommaire",
    "índice", "índice general", "inhaltsverzeichnis", "inhalt",
)

# Testo di un rimando all'indice che fa blocco da solo (vedi html_to_text).
_NAV_LINK_TITLES = frozenset(_INLINE_INDEX_HEADERS) | {"inhoud", "inhoudsopgave"}


def _find_inline_index_block(lines: list) -> tuple | None:
    """Individua un indice testuale interno al libro.

    Pattern tipico delle conversioni calibre da TXT/RTF: una riga
    "INDICE." / "Contents" seguita da una sequenza di righe brevi (le voci),
    fino alla prima riga di prosa. Restituisce (header_idx, end_idx, entries)
    con end_idx esclusivo, oppure None se non c'è un blocco di almeno 4 voci.
    """
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s or len(s) > 40:
            continue
        if not _title_is_non_content(s, _INLINE_INDEX_HEADERS):
            continue
        entries = []
        seen, labels = set(), set()
        j = i + 1
        while j < len(lines):
            t = lines[j].strip()
            if not t:
                j += 1
                continue
            # Fine del blocco: prima riga di prosa, oppure una voce che si
            # ripete identica (è il titolo con cui inizia il corpo del libro).
            # Confronto esatto: un indice può contenere legittimamente
            # "IL SOPRAVVISSUTO." (parte) e "Il sopravvissuto." (sezione).
            # In giapponese, cinese e coreano anche il solo "第一章" quando
            # l'indice ha gia' dato "第一章　旅立ち".
            if not _is_index_entry_line(t) or t in seen or t in labels:
                break
            entries.append(t)
            seen.add(t)
            label = _DENSE_ENTRY_RE.match(t)
            if label:
                labels.add(label.group(0).strip())
            j += 1
        if len(entries) >= 3:
            return (i, j, entries)
    return None


def _norm_title_key(s: str) -> str:
    """Chiave di confronto titolo: minuscolo, senza punteggiatura, senza
    rimandi a nota in coda ("MASSA E STORIA. (74)" → "massa e storia")."""
    s = re.sub(r"\s*[\(\[]\s*\d+\s*[\)\]]\s*$", "", s.strip())
    return re.sub(r"\W+", " ", s.lower()).strip()


def _resegment_chapters_by_inline_index(chapters: list) -> list:
    """Ri-suddivide il testo usando l'indice testuale interno al libro.

    Le voci dell'indice vengono cercate, in ordine, come righe isolate nel
    corpo. Se l'indice ha due livelli (voci in MAIUSCOLO in minoranza: parti)
    i capitoli sono le parti; altrimenti ogni voce è un capitolo. Le voci di
    apparato (Note, Bibliografia…) tagliano sempre e vengono scartate. Il
    blocco indice non finisce nell'audio. Restituisce [] se non c'è un indice
    o se meno della metà (e meno di 4) delle voci ricompare nel corpo.
    """
    lines = _chapters_to_lines(chapters)
    found = _find_inline_index_block(lines)
    if not found:
        return []
    hdr, end, entries = found

    caps = [e for e in entries if e == e.upper() and re.search(r"[^\W\d_]", e)]
    hierarchical = 3 <= len(caps) <= len(entries) // 2
    markers = []
    for e in entries:
        if not hierarchical or e in caps or _title_is_non_content(e):
            markers.append(e)
    marker_keys = [_norm_title_key(m) for m in markers]

    # Match in ordine con lookahead limitato (voci mancanti nel corpo tollerate).
    cut_pos = []  # (line_idx, title)
    j = 0
    body_range = [k for k in range(len(lines)) if k < hdr or k >= end]
    for k in body_range:
        if j >= len(marker_keys):
            break
        s = lines[k].strip()
        if not _is_index_entry_line(s):
            continue
        key = _norm_title_key(s)
        if not key:
            continue
        for look in range(j, min(j + 4, len(marker_keys))):
            if marker_keys[look] == key:
                # Titolo dalla voce dell'indice (pulita), non dalla riga del
                # corpo che può portare rimandi a nota o refusi.
                cut_pos.append((k, markers[look]))
                j = look + 1
                break

    matched = len(cut_pos)
    if matched < 4 or matched * 2 < len(markers):
        return []

    skip = set(range(hdr, end))
    sections = []
    prev_title = None
    prev_start = 0
    for k, title in cut_pos + [(len(lines), None)]:
        body = "\n".join(lines[m] for m in range(prev_start, k) if m not in skip).strip()
        sections.append((prev_title, body))
        prev_title, prev_start = title, k + 1

    result = []
    for title, body in sections:
        if not body:
            continue
        if title and not _is_title_content(title):
            continue
        if title is None and count_words(body) < CONTENT_MIN_WORDS:
            continue
        result.append(Chapter(
            index=len(result) + 1,
            title=(title or "").strip() or LEAD_SECTION_TITLE_IT,
            text=body,
            source_file=chapters[0].source_file if chapters else "",
        ))
    return result


def _resegment_chapters_by_markers(chapters: list) -> list:
    """Ri-suddivide il testo dei capitoli usando i marcatori testuali di capitolo
    ("Chapter 4", "Capitolo III", "Глава 1", "第2章"…) su riga isolata.

    È il "riconoscimento automatico dei capitoli" del parsing EPUB, allineato a
    quello PDF (stesso rilevatore `is_chapter_marker_line`). Va usato solo quando
    l'indice dell'EPUB è sotto-strutturato (meno di 4 capitoli di contenuto).

    Non perde testo: ogni riga confluisce in una sezione; i marcatori senza corpo
    (es. "Part I" seguito da "Chapter One") vengono fusi nel titolo successivo.
    Restituisce [] se non trova almeno 2 marcatori (niente da ri-segmentare).
    """
    lines = _chapters_to_lines(chapters)

    # Un indice testuale interno cita i titoli ("Epilogo", "Capitolo primo"):
    # non sono marcatori, e il blocco indice non deve finire nell'audio.
    found = _find_inline_index_block(lines)
    if found:
        hdr, end, _ = found
        del lines[hdr:end]

    marker_pos = [i for i, ln in enumerate(lines) if is_chapter_marker_line(ln)]
    if len(marker_pos) < 2:
        return []

    # Sezioni grezze: (titolo|None, corpo)
    raw = []
    if marker_pos[0] > 0:
        pre = "\n".join(lines[:marker_pos[0]]).strip()
        if pre:
            raw.append((None, pre))
    for k, mi in enumerate(marker_pos):
        end = marker_pos[k + 1] if k + 1 < len(marker_pos) else len(lines)
        title = lines[mi].strip()
        body = "\n".join(lines[mi + 1:end]).strip()
        raw.append((title, body))

    # Fondi i marcatori senza corpo nel titolo della sezione successiva, così
    # non restano capitoli vuoti (es. una riga "Parte prima" seguita subito da
    # "Capitolo 1").
    sections = []
    prefix = None
    for title, body in raw:
        if not body:
            prefix = f"{prefix} — {title}" if prefix else title
            continue
        if prefix:
            title = f"{prefix} — {title}" if title else prefix
            prefix = None
        sections.append((title, body))

    # Costruisci i capitoli. Il testo proviene da capitoli già validati come
    # contenuto: non riapplichiamo il filtro length-based (perderebbe capitoli
    # brevi legittimi), scartiamo solo l'apparato critico per titolo.
    result = []
    for title, body in sections:
        text = body.strip()
        if not text:
            continue
        if title and not _is_title_content(title):
            continue
        idx = len(result) + 1
        # Titolo None = sezione che precede il primo marcatore: "Premessa",
        # coerente con la fallback di _split_html_by_headings.
        result.append(Chapter(
            index=idx,
            title=(title or "").strip() or LEAD_SECTION_TITLE_IT,
            text=text,
            source_file=chapters[0].source_file if chapters else "",
        ))
    return result


def _apply_section_judgement(info, dropped):
    """Rivede gli scarti delle euristiche con il giudizio semantico.

    `dropped` porta le sezioni che `is_content_chapter`/`_is_title_content`
    hanno tolto dal libro, ognuna con il numero di capitoli gia' emessi prima
    di lei (`after`): e' quello che permette di rimetterla al suo posto nello
    spine invece che in fondo. Il giudizio puo' anche togliere un capitolo che
    le euristiche avevano tenuto — apparato in una lingua che le liste non
    coprono.

    Non solleva mai e, se non c'e' giudizio, lascia `info.chapters` com'e'.
    """
    if section_judge is None or not info.chapters:
        return
    try:
        if not section_judge.enabled():
            return
        total = len(info.chapters) + len(dropped)
        # `synthetic_title` viaggia con la sezione: il giudizio deve sapere
        # che quel titolo l'ha scritto il parser, e la guardia in `decide`
        # ci si appoggia per non scartare un capitolo senza titolo nel file.
        kept = [{"id": f"kept_{i}", "title": ch.title or "",
                 "text": ch.text or "", "chars": ch.char_count,
                 "synthetic_title": bool(getattr(ch, "synthetic_title", False)),
                 "position": _section_position(i, total)}
                for i, ch in enumerate(info.chapters)]
        drops = [{"id": f"drop_{i}", "title": d["title"] or "",
                  "text": d["text"] or "", "chars": len(d["text"] or ""),
                  "synthetic_title": bool(d.get("synthetic_title", False)),
                  "position": _section_position(d["after"], total)}
                 for i, d in enumerate(dropped)]
        book = {"title": info.title or "", "author": info.author or "",
                "language": info.language or "", "sections_total": total}
        recover, drop = section_judge.review_and_decide(book, drops, kept)
        if not recover and not drop:
            return

        drop_idx = {int(sid.split("_")[1]) for sid in drop
                    if sid.startswith("kept_")}
        chapters = [ch for i, ch in enumerate(info.chapters)
                    if i not in drop_idx]
        # I recuperi vanno reinseriti dal primo all'ultimo: ogni inserimento
        # sposta di uno le posizioni successive, e `offset` ne tiene conto.
        back = sorted((dropped[int(sid.split("_")[1])] for sid in recover
                       if sid.startswith("drop_")),
                      key=lambda d: d["after"])
        for offset, d in enumerate(back):
            pos = min(len(chapters), max(0, d["after"] + offset))
            chapters.insert(pos, Chapter(
                index=0, title=d["title"], text=(d["text"] or "").strip(),
                source_file=d.get("source_file", ""),
                synthetic_title=d.get("synthetic_title", False)))
        for i, ch in enumerate(chapters, start=1):
            ch.index = i
        info.chapters = chapters
        if recover:
            print(f"[section_judge] {len(recover)} sezioni rimesse nel libro",
                  flush=True)
        if drop:
            print(f"[section_judge] {len(drop)} capitoli tolti come apparato",
                  flush=True)
    except Exception as e:      # noqa: BLE001 - un libro non si perde per questo
        print(f"[section_judge] giudizio non applicato: "
              f"{type(e).__name__}: {e}", flush=True)


def _section_position(idx, total):
    """`front`, `middle` o `back`: l'apparato sta agli estremi del libro, e
    saperlo cambia la lettura di una sezione breve e piena di numeri."""
    if total <= 1:
        return "front"
    r = idx / float(total)
    if r <= 0.15:
        return "front"
    if r >= 0.80:
        return "back"
    return "middle"


def reflow_broken_paragraphs(info: BookInfo) -> bool:
    """Ricompone i paragrafi spezzati a metà frase (una riga stampata per
    paragrafo: EPUB convertiti da PDF, PDF con un blocco per riga), solo se il
    difetto è sistematico nel libro (`text_reflow.reflow_book`). Comune a
    EPUB e PDF.

    Ritorna True se ha riscritto i capitoli. I totali del libro restano al
    chiamante (`info.recompute_totals()`)."""
    reflowed = reflow_book([ch.text for ch in info.chapters])
    if reflowed is None:
        return False
    for ch, text in zip(info.chapters, reflowed):
        ch.text = text
        ch.__post_init__()  # word_count/char_count dal testo nuovo
    return True


def parse_epub(epub_path: str, include_toc_chapters: bool = False) -> BookInfo:
    """Parsa un file EPUB ed estrae capitoli ottimizzati per TTS."""
    # Pre-flight zip-bomb / total-size guard: ebooklib.read_epub() carica tutto
    # in memoria, quindi un EPUB malformato/malicious con entries enormi
    # causerebbe OOM. Validiamo i limiti PRIMA del parsing.
    try:
        import zipfile as _zf
        from secure_archive import check_zip_bomb as _check_bomb, ZipSafetyError as _ZSE
        with _zf.ZipFile(epub_path, "r") as _z:
            _check_bomb(_z)
    except _ZSE as _e:
        raise ValueError(f"EPUB rifiutato (zip safety): {_e}")
    except _zf.BadZipFile:
        raise ValueError("EPUB rifiutato: non e' uno ZIP valido")
    book = epub.read_epub(epub_path, options={"ignore_ncx": False})

    # Metadati
    info = BookInfo()
    info.title = _get_metadata(book, "title") or Path(epub_path).stem
    info.author = _get_metadata(book, "creator") or "Sconosciuto"
    info.language = _get_metadata(book, "language") or ""
    info.publisher = _get_metadata(book, "publisher") or ""
    info.description = _get_metadata(book, "description") or ""
    info.date = _get_metadata(book, "date") or ""

    # Strategia: usa la spine (ordine di lettura) per ottenere i documenti nell'ordine giusto
    # Lo stesso documento si legge una volta sola: ws-export (Wikisource) ripete
    # nello spine i capitoli di ogni parte, e il libro usciva letto due volte
    # (I Vicere', 06/11/2026).
    spine_items, spine_seen = [], set()
    for item_id, linear in book.spine:
        item = book.get_item_with_id(item_id)
        if item and item.get_type() == ebooklib.ITEM_DOCUMENT and item_id not in spine_seen:
            spine_seen.add(item_id)
            spine_items.append(item)

    # Fallback: se la spine è vuota, prendi tutti i documenti
    if not spine_items:
        spine_items = list(book.get_items_of_type(ebooklib.ITEM_DOCUMENT))

    # TOC per mappare file → titoli capitolo
    _strip_toc_readings(book)
    toc_map = _build_toc_map(book)

    # Mappa file con più voci TOC (potenziali single-file EPUB)
    toc_fragments = _build_toc_fragments(book)
    toc_anchors = _build_toc_anchors(book)

    # Estrazione capitoli
    chapter_index = 0
    # ── Stato per la riconciliazione spine↔TOC ──
    # seen_toc_anchor: superata la prima voce TOC nello spine? (prima di essa
    #   i file sono front-matter e restano entry separate).
    # pending_toc_title: titolo di un file TOC con corpo vuoto/non-narrativo
    #   (tipica pagina-immagine di apertura capitolo) in attesa che il
    #   contenuto reale arrivi dal file orfano successivo dello spine.
    seen_toc_anchor = False
    pending_toc_title = None
    pending_toc_file = ""  # il file della sua voce d'indice
    # Sezioni tolte dalle euristiche: fin qui sparivano in silenzio, senza
    # arrivare nemmeno alla lista dei capitoli in pagina. Le si tiene da parte
    # perche' il giudizio semantico possa rivederle (_apply_section_judgement);
    # `after` e' il numero di capitoli gia' emessi, cioe' il posto a cui una
    # sezione recuperata deve tornare.
    dropped_sections = []
    for item in spine_items:
        html_content = _strip_ruby_readings(
            _strip_site_boilerplate(item.get_content().decode("utf-8", errors="replace")))
        file_name = item.get_name()

        # File con una propria voce nel TOC (autorità sull'ordinamento capitoli)
        is_toc_anchored = file_name in toc_map
        # Il testo prima della sua prima ancora continua il capitolo precedente
        # solo oltre la prima voce del TOC (stesso principio dei file orfani).
        continues_toc = seen_toc_anchor
        if is_toc_anchored:
            seen_toc_anchor = True

        # ── Pagine aggiunte da ws-export (Wikisource): "Informazioni su questa
        # edizione elettronica", crediti e licenza, in ogni ebook esportato.
        # Sul file grezzo: get_content() di ebooklib ricostruisce l'<head> e
        # il <title> originale si perde.
        _raw = getattr(item, "content", b"") or b""
        if isinstance(_raw, str):
            _raw = _raw.encode("utf-8", "replace")
        if WSEXPORT_PAGE_MARKER in _raw[:4000]:
            continue

        # ── Filtro spine-level: salta file non-contenuto per nome ──
        fn_lower = Path(file_name).stem.lower().replace("-", "").replace("_", "")
        if fn_lower in NON_CONTENT_FILENAMES_EXACT:
            continue
        if any(skip in fn_lower for skip in NON_CONTENT_FILENAMES_SUBSTR):
            continue

        # ── Filtro spine-level: salta per epub:type sull'item ──
        item_props = getattr(item, "properties", None) or []
        if isinstance(item_props, str):
            item_props = item_props.split()
        if any(p.lower() in EPUB_TYPES_TO_SKIP for p in item_props):
            continue

        # ── Filtro spine-level: salta <body epub:type="..."> ──
        if _body_has_skip_type(html_content):
            continue

        # ── Controlla se questo file contiene più capitoli ──
        if file_name in toc_fragments:
            toc_titles = toc_fragments[file_name]
            anchored = _split_html_by_anchors(html_content, toc_anchors.get(file_name) or [])
            if anchored is not None:
                lead, sections = anchored
                lead = _take_toc_lead(lead, info.chapters, continues_toc, info.language)
                if lead:
                    sections[0] = (sections[0][0], lead + sections[0][1])
            else:
                sections = _split_html_by_headings(html_content, toc_titles)

            if sections:
                # ── Pre-processing: unisci "Capitolo N" + titolo reale ──
                # Pattern EPUB comune: "Capitolo primo" (vuoto) seguito da
                # "LA CREATIVITÀ RELIGIOSA DELL'UOMO" (contenuto).
                # Unisci in: "Capitolo primo — LA CREATIVITÀ RELIGIOSA DELL'UOMO"
                merged_sections = []
                i_sec = 0
                while i_sec < len(sections):
                    sec_title, sec_html = sections[i_sec]
                    sec_text_raw = html_to_text(sec_html or "").strip()

                    # Rileva un titolo che è solo un marcatore di capitolo/parte
                    # senza corpo ("Chapitre 1", "Capitolo primo", "Première
                    # partie"…). Usa il rilevatore multilingua condiviso
                    # (is_chapter_marker_line) invece di una regex IT/EN ristretta,
                    # così gli export in francese/tedesco/spagnolo/… vengono uniti
                    # al titolo reale del capitolo che segue.
                    is_chapter_number = is_chapter_marker_line(str(sec_title or ""))

                    if is_chapter_number and len(sec_text_raw) < 50:
                        # Unisci con la sezione successiva (se esiste)
                        if i_sec + 1 < len(sections):
                            next_title, next_html = sections[i_sec + 1]
                            # Separatore ". ": un punto dopo "Chapitre N" impone
                            # al TTS una pausa naturale prima del sottotitolo,
                            # invece del trattino lungo che verrebbe letto di
                            # seguito ("Chapitre 1. Victoria…" non "Chapitre 1 —
                            # Victoria…").
                            sep = ". " if not re.search(r"[.!?…]$", sec_title.strip()) else " "
                            combined_title = f"{sec_title.strip()}{sep}{next_title}"
                            # Unisci anche il contenuto HTML
                            combined_html = sec_html.replace("</body>", "") + next_html.replace("<body>", "")
                            merged_sections.append((combined_title, combined_html))
                            i_sec += 2
                            continue
                    merged_sections.append((sec_title, sec_html))
                    i_sec += 1

                # File multi-capitolo: processa ogni sezione
                for section_title, section_html in merged_sections:
                    section_title = _strip_heading_note_ref(section_title, section_html)
                    raw_text = html_to_text(section_html)
                    clean = clean_text_for_tts(raw_text, lang=info.language)

                    # Per sezioni da TOC: usa solo il filtro per titolo di
                    # is_content_chapter, non il filtro per lunghezza.
                    # Le intro brevi (o vuote) dei capitoli principali
                    # sono marcatori strutturali utili per il TTS.
                    if not _is_title_content(section_title):
                        dropped_sections.append({
                            "title": section_title or "",
                            "text": clean.strip(),
                            "after": len(info.chapters),
                            "source_file": file_name,
                        })
                        continue

                    clean = _remove_duplicate_heading(clean, section_title)

                    # In questo branch le sezioni provengono dai fragment TOC
                    # (vedi merged_sections sopra): il TOC è l'autorità — se un
                    # editore ha listato una entry con corpo vuoto (es. titolo
                    # + epigrafe + sotto-sezioni che seguono), è un marcatore
                    # strutturale legittimo. Manteniamo SEMPRE la sezione.

                    chapter_index += 1
                    chapter = Chapter(
                        index=chapter_index,
                        title=section_title,
                        text=clean.strip(),
                        source_file=file_name,
                    )
                    info.chapters.append(chapter)

                pending_toc_title = None
                continue  # Non processare il file come capitolo singolo

        # ── File con una sola voce TOC e l'ancora non in testa: il testo prima
        # dell'ancora continua il capitolo precedente, non e' del titolo
        # dell'ancora (il finale di La Regenta sotto "FIN DE LA NOVELA") ──
        if is_toc_anchored and file_name not in toc_fragments and continues_toc:
            anchored = _split_html_by_anchors(html_content, toc_anchors.get(file_name) or [])
            if anchored is not None and anchored[0].strip() and not _take_toc_lead(
                    anchored[0], info.chapters, continues_toc, info.language):
                html_content = anchored[1][0][1]

        # ── Riconciliazione spine↔TOC: file ORFANO (nessuna voce TOC) ──
        # Light novel & EPUB auto-generati listano nel TOC solo il primo file
        # di un capitolo; i file successivi dello stesso capitolo restano nello
        # spine ma senza voce TOC. Vanno uniti al capitolo precedente (o al
        # titolo TOC rimasto senza corpo), non trasformati in capitoli
        # "Sezione N" che spezzano e mutilano il capitolo reale. Si applica
        # solo DOPO la prima voce TOC: i file orfani prima di essa sono
        # front-matter e restano entry separate (ramo single-chapter sotto).
        if not is_toc_anchored and seen_toc_anchor:
            raw_text = html_to_text(html_content)
            clean = clean_text_for_tts(raw_text, lang=info.language).strip()
            if clean:
                if pending_toc_title is not None:
                    # Il file TOC precedente aveva titolo ma corpo vuoto
                    # (pagina-immagine di apertura capitolo): crea ORA il
                    # capitolo col titolo TOC corretto e questo corpo orfano.
                    clean = _remove_duplicate_heading(clean, pending_toc_title)
                    chapter_index += 1
                    info.chapters.append(Chapter(
                        index=chapter_index,
                        title=pending_toc_title,
                        text=clean.strip(),
                        source_file=pending_toc_file,
                    ))
                    pending_toc_title = None
                elif info.chapters:
                    # Continuazione del capitolo precedente: append in coda.
                    _append_chapter_text(info.chapters[-1], clean)
                else:
                    # Orfano dopo la prima voce TOC ma senza capitolo a cui
                    # agganciarsi: tienilo come entry separata (no perdita).
                    chapter_index += 1
                    _detected = detect_chapter_title(html_content)
                    info.chapters.append(Chapter(
                        index=chapter_index,
                        title=_detected or _synthetic_section_title(chapter_index, info.language),
                        synthetic_title=not _detected,
                        text=clean.strip(),
                        source_file=file_name,
                    ))
            continue

        # ── File singolo capitolo (comportamento originale) ──
        # Titolo: prima dal TOC, poi dall'HTML (heading/<title>, poi marcatore
        # di capitolo nel corpo per gli export senza heading semantici)
        title = _strip_heading_note_ref(toc_map.get(file_name), html_content)
        if not title:
            title = _derive_chapter_title(html_content)
        title_is_synthetic = not title
        if not title:
            title = _synthetic_section_title(chapter_index + 1, info.language)

        # Estrai e pulisci testo
        raw_text = html_to_text(html_content)
        clean = clean_text_for_tts(raw_text, lang=info.language)

        # Filtra capitoli vuoti o non-contenuto (un capitolo breve col suo
        # numero, dopo altri capitoli, resta: is_short_numbered_chapter)
        if not is_content_chapter(clean, title) and not is_short_numbered_chapter(
                clean, "" if title_is_synthetic else title, bool(info.chapters)):
            # ── Fallback: tenta di recuperare sotto-sezioni narrative ──
            # Documenti misti (es. back-matter con Epilogo + Note + Indice)
            # possono fallire come blocco unico ma contenere sezioni valide.
            # Principio: meglio preservare in eccesso che perdere contenuto.
            # Non per un colophon: le sue sottosezioni sono la licenza e le
            # note di trascrizione (Beschikbaarheid, Codering di Gutenberg,
            # lette in coda a Camera Obscura, catalogo 13/11/2026).
            salvaged_sections = ([] if _title_is_non_content(title, COLOPHON_TITLE_PHRASES)
                                 else _split_html_by_headings_auto(html_content))
            salvaged_any = False
            if salvaged_sections:
                for section_title, section_html in salvaged_sections:
                    sec_raw = html_to_text(section_html)
                    sec_clean = clean_text_for_tts(sec_raw, lang=info.language)

                    if not is_content_chapter(sec_clean, section_title, lenient=True):
                        continue

                    sec_clean = _remove_duplicate_heading(sec_clean, section_title)

                    chapter_index += 1
                    chapter = Chapter(
                        index=chapter_index,
                        title=section_title,
                        text=sec_clean.strip(),
                        source_file=file_name,
                    )
                    info.chapters.append(chapter)
                    salvaged_any = True

            if not salvaged_any:
                dropped_sections.append({
                    "title": "" if title_is_synthetic else (title or ""),
                    "text": clean.strip(),
                    "after": len(info.chapters),
                    "source_file": file_name,
                    "synthetic_title": title_is_synthetic,
                })

            # Riconciliazione spine↔TOC: un file CON voce TOC e titolo valido
            # ma corpo non-narrativo (tipica pagina-immagine di apertura
            # capitolo) non va scartato silenziosamente: ricorda il titolo TOC
            # così il contenuto reale, che arriva nel file orfano successivo
            # dello spine, viene agganciato a un capitolo col titolo corretto.
            if salvaged_any:
                pending_toc_title = None
            elif is_toc_anchored and _is_title_content(title):
                pending_toc_title, pending_toc_file = title, file_name
            else:
                pending_toc_title = None

            continue

        # Rimuovi l'heading dal corpo se appare anche come titolo
        # (evita che il TTS lo legga due volte)
        clean = _remove_duplicate_heading(clean, title)

        chapter_index += 1
        chapter = Chapter(
            index=chapter_index,
            title=title,
            text=clean.strip(),
            source_file=file_name,
            synthetic_title=title_is_synthetic,
        )
        info.chapters.append(chapter)
        pending_toc_title = None

    # ── Revisione semantica degli scarti ──
    _apply_section_judgement(info, dropped_sections)

    # ── Frontespizio dell'edizione in testa, pubblicita' dell'editore in coda ──
    # Con i capitoletti vanno via le loro voci d'indice vuote ("Werke von
    # Gerhart Hauptmann:" in Bahnwärter Thiel).
    ads_seen = False
    while len(info.chapters) > 1 and (_is_ad_chapter(info.chapters[-1].text)
                                      or ads_seen and not info.chapters[-1].text.strip()):
        ads_seen = True
        info.chapters.pop()
    if info.chapters:
        info.chapters[-1].text = _strip_trailing_ads(info.chapters[-1].text)
        info.chapters[0].text = _strip_leading_imprint(info.chapters[0].text)

    # ── Riconoscimento automatico capitoli (allineamento al parsing PDF) ──
    # Se l'indice dell'EPUB codifica meno di 4 capitoli di contenuto (le note e
    # l'apparato critico sono già stati esclusi sopra), il libro è
    # sotto-strutturato: proviamo a suddividerlo per marcatori testuali di
    # capitolo. Con >= 4 capitoli ci si affida al TOC dell'EPUB, senza
    # introdurre suddivisioni ulteriori. Si sostituisce solo se la
    # ri-segmentazione produce PIÙ capitoli (non perde mai testo).
    # Prima l'indice testuale interno al libro (autorevole quando le sue voci
    # ricompaiono nel corpo), poi i marcatori generici.
    if len(info.chapters) < 4:
        resegmented = _resegment_chapters_by_inline_index(info.chapters)
        if len(resegmented) <= len(info.chapters):
            resegmented = _resegment_chapters_by_markers(info.chapters)
        if len(resegmented) > len(info.chapters):
            info.chapters = resegmented

    # ── Paragrafi spezzati a metà frase (EPUB convertiti da PDF) ──
    # Un <p> per ogni riga stampata: ogni a-capo diventa una pausa di
    # paragrafo. Si ricompone solo se il difetto è sistematico nel libro
    # (text_reflow.book_needs_reflow), mai sui libri ben composti.
    reflow_broken_paragraphs(info)

    # ── Parti del libro (indice annidato: "Parte seconda" > "Capitolo 1") ──
    toc_paths, toc_wrappers = _build_toc_paths(book, info.title, info.author)
    book_names = (info.title, info.author)
    info.chapters, toc_heads = _merge_numbered_scenes(info.chapters, toc_paths, book_names)
    _name_parts(info.chapters, *_build_toc_parts(book, info.author), toc_wrappers,
                book_names, toc_heads)
    _retitle_author_chapters(info)
    _localize_lead_titles(info)

    info.recompute_totals()

    return info


# Testo minimo di un capitolo intitolato col nome dell'autore perche' sia il
# corpo del libro e non il frontespizio ("by Mary Shelley").
AUTHOR_TITLE_MIN_CHARS = 1000


def _retitle_author_chapters(info) -> None:
    """Un capitolo intitolato col nome dell'autore e' l'intestazione del
    frontespizio (Gutenberg: <h1> col titolo, <h2> con l'autore, poi il
    testo): se porta il testo del libro prende il titolo del libro. Der
    Schimmelreiter usciva con un solo capitolo "Theodor Storm", letto e
    segnato cosi' nell'M4B (catalogo, 06/11/2026)."""
    words = lambda s: set(re.findall(r"\w+", (s or "").casefold()))
    author = words(info.author)
    if len(author) < 2 or not (info.title or "").strip():
        return
    for ch in info.chapters:
        if len(ch.text) >= AUTHOR_TITLE_MIN_CHARS and words(ch.title) == author:
            ch.title = info.title.strip()


def _localize_lead_titles(info) -> None:
    """Le divisioni qui sopra, che non conoscono la lingua, intitolano
    LEAD_SECTION_TITLE_IT il testo prima del primo capitolo: lo si porta nella
    lingua del libro (book_model.lead_section_title)."""
    label = lead_section_title(info.language)
    if label != LEAD_SECTION_TITLE_IT:
        for ch in info.chapters:
            if ch.title == LEAD_SECTION_TITLE_IT:
                ch.title = label


def _entry_matches(key: str, entry_key: str) -> bool:
    """Il titolo del capitolo (chiave normalizzata) e' quello della voce
    d'indice, o la contiene come primo o ultimo pezzo: "Dritter Teil. 1."
    unisce la voce della parte e quella del capitolo."""
    return bool(entry_key) and (key == entry_key or key.endswith(" " + entry_key)
                                or key.startswith(entry_key + " "))


def _toc_entry_of(ch, entries, cursor):
    """Voce d'indice del capitolo fra quelle del suo file, `entries`: file ->
    [(titolo normalizzato, valore)] in ordine d'indice. Ritorna il valore, None
    senza una voce col suo titolo. `cursor`: file -> prima voce non ancora
    usata."""
    file_ = ch.source_file or ""
    todo = entries.get(file_) or []
    key = _norm_title_key(ch.title)
    i = cursor.get(file_, 0)
    while i < len(todo) and not _entry_matches(key, todo[i][0]):
        i += 1
    if i == len(todo):
        return None
    # Voci consecutive che il titolo unisce: vale l'ultima ("1." dopo "Dritter Teil.").
    while key != todo[i][0] and i + 1 < len(todo) and _entry_matches(key, todo[i + 1][0]):
        i += 1
    cursor[file_] = i + 1
    return todo[i][1]


def _part_of(ch, parents, entries, cursor):
    """Parte del capitolo: quella della sua voce d'indice, cercata in ordine
    fra le voci del suo file (`_toc_entry_of`).
    Gutenberg spezza i file a misura, non a capitolo: in Anna Karenina di
    Hans Moser un file chiude la seconda parte e apre la terza, e i capitoli
    2-4 della terza si leggevano "Zweiter Teil – 2." (catalogo, 16/11/2026).
    Senza una voce col suo titolo vale la parte del file, come prima."""
    part = _toc_entry_of(ch, entries, cursor)
    return parents.get(ch.source_file or "") if part is None else part


class _TocNode(NamedTuple):
    """Una voce dell'indice annidato; `num` distingue le voci omonime."""
    num: int
    title: str
    file: str
    is_branch: bool


def _title_words(s) -> set:
    return set(re.findall(r"\w+", (s or "").casefold()))


def _is_name_of(words: set, author_words: set) -> bool:
    """Il titolo e' il nome dell'autore, anche con lo pseudonimo o senza un
    secondo nome ("Leopoldo Alas «Clarín»")."""
    return min(len(words), len(author_words)) >= 2 and (
        words <= author_words or author_words <= words and len(words - author_words) <= 2)


def _build_toc_paths(book: epub.EpubBook, title: str = "", author: str = ""):
    """(file -> [(titolo normalizzato, cammino)] in ordine d'indice, titoli
    normalizzati delle voci-contenitore).

    Il cammino e' la tupla di `_TocNode` dal primo livello alla voce. Una
    voce-contenitore non e' un livello del libro, e le sue figlie salgono di un
    posto: e' il titolo del libro o la firma dell'autore, oppure la sola voce
    con delle figlie ("DELITTO E CASTIGO" > "PARTE PRIMA" > "I": i livelli
    sono parte e capitolo), se non e' lei stessa una parte o un capitolo."""
    paths, wrappers = {}, set()
    title_words, author_words = _title_words(title), _title_words(author)
    counter = iter(range(1 << 30))

    def is_wrapper(name, alone, all_book_names):
        words = _title_words(name)
        if _is_author_byline(name, author) or _is_name_of(words, author_words):
            return True
        # Un pezzo solo del titolo ("Os Maias" di "Os Maias: episodios da vida
        # romantica") non basta se accanto ci sono dei volumi veri.
        if words and words <= title_words | author_words and (
                all_book_names or len(words & title_words) * 2 >= len(title_words)):
            return True
        return alone and not _is_generic_title(name)

    def read(items):
        nodes = []
        for item in items or []:
            entry, kids = item if isinstance(item, tuple) and len(item) == 2 else (item, [])
            name = clean_toc_title(getattr(entry, "title", ""))
            # Come in _toc_entries: le figlie di un colophon non sono capitoli.
            if _title_is_non_content(name, COLOPHON_TITLE_PHRASES):
                kids = []
            nodes.append(((getattr(entry, "href", "") or "").split("#")[0], name, read(kids)))
        return nodes

    def unwrap(nodes):
        branches = [name for _, name, kids in nodes if kids and not _title_is_non_content(name)]
        all_book_names = all(_title_words(n) <= title_words | author_words for n in branches)
        out = []
        for file_, name, kids in nodes:
            if kids and is_wrapper(name, len(branches) == 1, all_book_names):
                wrappers.add(_norm_title_key(name))
                out.append((file_, name, []))
                out.extend(unwrap(kids))
            else:
                out.append((file_, name, kids))
        # Tolto un contenitore puo' restarne un altro ("Libro" > "Autore" > capitoli).
        return unwrap(out) if len(out) != len(nodes) else out

    def walk(nodes, path):
        for file_, name, kids in nodes:
            here = path + (_TocNode(next(counter), name, file_, bool(kids)),)
            paths.setdefault(file_, []).append((_norm_title_key(name), here))
            walk(kids, here)

    walk(unwrap(read(book.toc)), ())
    return paths, wrappers


def _is_title_page(ch, title: str, author: str) -> bool:
    """Capitolo breve intitolato col libro o con l'autore: il frontespizio, che
    Gutenberg ripete in testa a ogni volume."""
    words = _title_words(ch.title)
    return len(ch.text) < AUTHOR_TITLE_MIN_CHARS and bool(words) and (
        words == _title_words(title) or _is_name_of(words, _title_words(author)))


def _only_titles(text: str, titles) -> bool:
    """Il testo ripete soltanto i titoli dati: e' una pagina-titolo."""
    return _title_words(text) <= set().union(*map(_title_words, titles))


# Titolo d'indice fatto del solo numero, romano o arabo, senza altro.
_ONLY_NUMBER_RE = re.compile(r"[IVXLCDM]{1,8}|\d{1,3}")


def _is_numbered_scene(title: str) -> bool:
    """"1", "XII.", "— 3 —": un numero senza titolo e senza "Capitolo"."""
    return bool(_ONLY_NUMBER_RE.fullmatch(title.strip(" .:()[]*–—-")))


def _chapter_path(path: tuple) -> tuple:
    """Cammino della voce che fa capitolo: dal terzo livello in giu' le scene
    col solo numero stanno nella voce che le contiene."""
    while len(path) > 2 and _is_numbered_scene(path[-1].title):
        path = path[:-1]
    return path


def _merge_numbered_scenes(chapters: list, paths: dict, book_names=('', '')):
    """Unisce alla voce che le contiene le scene numerate dal terzo livello
    dell'indice in giu'. Ritorna (capitoli, {indice: (livelli superiori da
    annunciare, la parte e' gia' stata annunciata)}) per `_name_parts`.

    Il ciclo della Fondazione (7 romanzi > parti > scene "1", "2", 26/12/2026)
    usciva in 458 capitoli: "Matematico" ne fa uno, con dentro le sue scene
    precedute dal numero. Una voce con un titolo o "Capitolo N" resta un
    capitolo a ogni livello: in Zwei Staedte (volume > libro > capitolo) il
    terzo livello sono i 45 capitoli del romanzo.

    La pagina col solo titolo di una voce che contiene dei capitoli non fa
    capitolo: il nome lo porta il primo di loro, insieme all'epigrafe se ce
    n'e' una."""
    out, heads, cursor, seen = [], {}, {}, set()
    # Le voci che si aprono con una scena numerata (`num` segue l'ordine d'indice).
    scene_owners = {path[-2] for entries in paths.values() for _, path in entries
                    if _chapter_path(path) != path and path[-1].num == path[-2].num + 1}
    group = None        # voce del capitolo aperto, che raccoglie le sue scene
    carry = None        # (voce, testo) della pagina-titolo da portare avanti

    def emit(ch, path):
        out.append(ch)
        ch.index = len(out)
        if path and not _is_title_page(ch, *book_names):
            heads[ch.index] = (tuple(n.title for n in path[:-2] if n not in seen),
                               len(path) > 1 and path[-2] in seen)
            seen.update(path)

    def flush():
        nonlocal carry
        if carry and carry[1]:
            emit(carry[2], carry[3])
        carry = None

    for ch in chapters:
        file_ = ch.source_file or ""
        path = _toc_entry_of(ch, paths, cursor)
        if path is None and paths.get(file_):
            # Senza una voce col suo titolo sta con l'ultima voce letta del file.
            path = paths[file_][max(0, cursor.get(file_, 0) - 1)][1]
            path = path if _chapter_path(path)[-1] in scene_owners else path[:-1]
            matched = False
        else:
            matched = path is not None
        path = path or ()
        if carry and carry[0] not in path:
            flush()
        names = [n.title for n in path] + [ch.title]
        owner = _chapter_path(path)
        if not owner or owner[-1] not in scene_owners:
            group = None
            node = path[-1] if path and matched else None
            if node and node.is_branch and not ch.synthetic_title:
                bare = _only_titles(ch.text, names)
                if bare or not is_content_chapter(ch.text, ch.title):
                    # L'epigrafe del livello sopra resta davanti a questa.
                    text = "\n\n".join(t for t in (carry[1] if carry else "", "" if bare else ch.text) if t)
                    carry = (node, text, ch, path)
                    continue
            if carry:
                _prepend_chapter_text(ch, carry[1])
                carry = None
            emit(ch, path if matched else path + (None,) if path else ())
            continue
        if owner[-1] != group:
            if owner[-1] in seen and len(path) > len(owner):
                # Una scena dopo un capitolo con titolo della stessa parte: la
                # parte e' gia' chiusa, resta col suo numero.
                emit(ch, path)
                continue
            group = owner[-1]
            emit(Chapter(index=0, title=group.title, text=carry[1] if carry else "",
                         source_file=group.file), owner)
            carry = None
        text = "" if _only_titles(ch.text, names) else ch.text
        if not out[-1].text:
            text = _drop_title_heading(text, group.title)
        if len(path) > len(owner) and not ch.synthetic_title:
            sub = _without_part_name(ch.title, group.title)
            if sub and not _title_already_in_text(sub, text):
                text = f"{_as_sentence(sub)}\n\n{text}"
        if text.strip():
            _append_chapter_text(out[-1], text)
    flush()
    return out, heads


def _is_generic_title(title: str) -> bool:
    return bool(_BARE_CHAPTER_NUMBER_RE.match(title) or is_chapter_marker_line(title))


def _as_sentence(title: str) -> str:
    """Il titolo col punto che da' la pausa, se non ha gia' una chiusura sua."""
    return title if title[-1:] in ".!?…" else f"{title}."


def _without_part_name(title: str, part: str) -> str:
    """"Erster Teil. 1." senza "Erster Teil." davanti; "" se e' lo stesso titolo."""
    title, part = title.strip(), part.strip()
    if part and title.casefold().startswith(part.casefold()):
        rest = title[len(part):]
        if not rest or not rest[0].isalnum():
            return rest.strip(" .:–—-")
    return title


def _name_parts(chapters, parents, entries=None, wrappers=(), book_names=('', ''), heads=None):
    """Porta la parte del libro dove l'indice annidato la lascerebbe cadere.

    `parents`: file -> titolo della voce d'indice che lo contiene. Un titolo
    generico che si ripete ("Capitolo 1" in ogni parte di I Vicere') prende
    davanti il nome della parte: e' il titolo dei marcatori M4B e quello che
    il TTS legge. Se i titoli sono gia' distinti e la pagina della parte non e'
    rimasta come capitolo (solo titolo e indice: scartata), il nome della
    parte apre il titolo del suo primo capitolo, come nei PDF: si vede
    nell'elenco e si legge una volta sola. Una voce-contenitore (`wrappers`:
    il titolo del libro, vedi `_build_toc_paths`) o di apparato ("Copertina")
    si legge e basta. Senza indice annidato non cambia niente. `entries`
    (file -> [(titolo normalizzato, parte)] in ordine d'indice) da' la parte
    di ogni capitolo nei file con piu' parti. `heads` (indice ->
    (livelli sopra la parte da annunciare, parte gia' annunciata), da
    `_merge_numbered_scenes`): "Erster Theil – Erstes Buch – Erstes Kapitel".
    """
    if not parents:
        return
    title, author = book_names
    counts = Counter(c.title for c in chapters)
    kept = {_norm_title_key(c.title) for c in chapters}
    prev = None
    cursor = {}
    for ch in chapters:
        parent = _part_of(ch, parents, entries or {}, cursor)
        if _is_title_page(ch, title, author):
            continue
        if parent == "" and counts[ch.title] > 1 and _is_generic_title(ch.title):
            # Indici difettosi: nella Anna Karenina di pg13214 solo "I." sta
            # sotto "EERSTE BOEK.", "II." e' gia' di primo livello.
            parent = parents.get(ch.source_file or "")
        outer, announced = (heads or {}).get(ch.index, ((), False))
        above = ""          # la parte e' finita in testa al testo, non al titolo
        # La voce d'indice del capitolo stesso, con le sue sottovoci, non e'
        # una parte: "Drittes Kapitel – Drittes Kapitel".
        if parent and _norm_title_key(parent) == _norm_title_key(ch.title):
            parent = None
        if parent and not ch.synthetic_title:
            if _is_generic_title(ch.title) and counts[ch.title] > 1:
                ch.title = f"{parent}{PART_TITLE_SEP}{ch.title}"
            elif ((parent != prev or outer) and not announced and _norm_title_key(parent) not in kept
                    and not _entry_matches(_norm_title_key(ch.title), _norm_title_key(parent))
                    and not _title_already_in_text(parent, ch.text)):
                body = _drop_title_heading(ch.text, ch.title)
                if _norm_title_key(parent) in wrappers or _title_is_non_content(parent):
                    _prepend_chapter_text(ch, _as_sentence(parent))
                elif body in ('', ch.text) and _title_already_in_text(ch.title, ch.text):
                    # Il titolo e' gia' in testa al testo, in una forma che non si
                    # toglie, o e' tutto il testo ("BOOK FIRST", pagina accanto ai suoi
                    # capitoli): la parte gli va davanti, e il titolo non si rilegge.
                    above = parent
                    ch.title = f"{parent}{PART_TITLE_SEP}{ch.title}"
                else:
                    ch.text = body
                    ch.__post_init__()
                    ch.title = f"{parent}{PART_TITLE_SEP}{ch.title}"
        if above:
            _prepend_chapter_text(ch, "\n\n".join(map(_as_sentence, (*outer, above))))
        if outer:
            ch.title = PART_TITLE_SEP.join((*outer, ch.title))
        prev = parent


def _drop_title_heading(text: str, title: str) -> str:
    """Toglie dalla testa del testo il titolo del capitolo, col suo numero o
    senza e anche su piu' righe ("13. Via da Solaria" / "Via da Solaria"):
    col nome della parte davanti al titolo la voce non lo riconoscerebbe piu'
    come gia' presente e lo leggerebbe due volte."""
    key = _norm_title_key(title)
    first, _, rest = key.partition(" ")
    keys = {key, rest if _BARE_CHAPTER_NUMBER_RE.match(first.upper()) else key}
    head = ""
    lines = text.split("\n")
    for i, line in enumerate(lines[:8]):
        head = f"{head} {line}".strip()
        if _norm_title_key(head) in keys - {""}:
            return "\n".join(lines[i + 1:]).strip()
    return text


# Voce d'indice che e' la firma del frontespizio ("von Johann Wolfgang von
# Goethe"): Gutenberg ci annida i capitoli e Die Wahlverwandtschaften usciva
# con "von Johann Wolfgang von Goethe – Zweites Kapitel" (catalogo gratuito,
# 09/11/2026). Non e' una parte del libro.
_BYLINE_RE = re.compile(r"^(?:von|by|par|di|de|door|por|da|af|av)\s+(.+)$", re.IGNORECASE)


def _is_author_byline(title: str, author: str) -> bool:
    m = _BYLINE_RE.match((title or "").strip())
    if not m or not author:
        return False
    name, who = _norm_title_key(m.group(1)), _norm_title_key(author)
    return bool(name and who) and (name == who or who in name or name in who)


def _build_toc_parents(book: epub.EpubBook, author: str = "") -> dict[str, str]:
    """file -> titolo della voce d'indice che lo contiene, per i file annidati.
    La firma dell'autore non fa da parte (`_is_author_byline`)."""
    return _build_toc_parts(book, author)[0]


def _build_toc_parts(book: epub.EpubBook, author: str = ""):
    """(file -> parte della prima voce annidata del file, file -> [(titolo
    normalizzato, parte)] di tutte le sue voci in ordine d'indice; parte ""
    per le voci di primo livello). La seconda serve ai file con capitoli di
    due parti (`_part_of`)."""
    parents, entries = {}, {}

    def walk(items, parent):
        for item in items or []:
            if isinstance(item, tuple) and len(item) == 2:
                section, children = item
                href = (getattr(section, "href", "") or "").split("#")[0]
                title = clean_toc_title(getattr(section, "title", ""))
                if href:
                    entries.setdefault(href, []).append((_norm_title_key(title), parent))
                if parent and href:
                    parents.setdefault(href, parent)
                walk(children, parent if _is_author_byline(title, author) else title or parent)
            elif isinstance(getattr(item, "href", None), str):
                href = item.href.split("#")[0]
                entries.setdefault(href, []).append(
                    (_norm_title_key(clean_toc_title(getattr(item, "title", ""))), parent))
                if parent:
                    parents.setdefault(href, parent)

    walk(book.toc, "")
    return parents, entries


def _get_metadata(book: epub.EpubBook, field: str) -> Optional[str]:
    """Estrae un campo metadata dall'EPUB."""
    try:
        values = book.get_metadata("DC", field)
        if values:
            val = values[0][0]
            if isinstance(val, str):
                return val.strip()
    except Exception:
        pass
    return None


def _body_has_skip_type(html_content: str) -> bool:
    """True se l'INTERO documento è apparato critico non-audio, cioè il <body>
    (o l'unica <section> radice che avvolge il contenuto) ha un epub:type da
    scartare (toc, colophon, index, appendix, bibliography…).

    IMPORTANTE: controlla SOLO l'epub:type del contenitore radice, mai dei
    discendenti inline. Marcatori inline come <a epub:type="noteref">,
    <span epub:type="pagebreak"> sono locali (già gestiti in should_skip_element
    durante l'estrazione) e NON qualificano la natura del file.

    NB storico: la versione precedente faceva uno scan a substring sui primi
    2000 char dell'HTML, così un capitolo narrativo che conteneva un rimando a
    nota nell'intestazione (`epub:type="noteref"`, comunissimo nei saggi con
    note) veniva classificato come non-audio e l'INTERO capitolo scartato →
    perdita massiva di contenuto (un libro di centinaia di pagine ridotto a
    pochi capitoli).
    """
    try:
        soup = BeautifulSoup(html_content, "lxml")
    except Exception:
        return False
    body = soup.find("body")
    if body is None or not isinstance(body, Tag):
        return False

    candidates = [body]
    # <body> che avvolge una singola <section> (wrapper di apparato): considera
    # anche il suo epub:type come rappresentativo dell'intero documento.
    try:
        direct_sections = body.find_all("section", recursive=False)
        if len(direct_sections) == 1:
            candidates.append(direct_sections[0])
    except Exception:
        pass

    for el in candidates:
        etype = (el.get("epub:type") or "").lower()
        if not etype:
            continue
        for et in etype.split():
            if et in EPUB_TYPES_TO_SKIP:
                return True
            if ":" in et and et.split(":", 1)[1] in EPUB_TYPES_TO_SKIP:
                return True
    return False


def _skip_toc_title(title) -> bool:
    """Voci d'indice che non sono capitoli: i rimandi alle note e i blocchi
    editoriali che `_strip_site_boilerplate` toglie dal testo. La voce della
    licenza di Project Gutenberg sta nello stesso file dell'ultimo capitolo e
    gli dava il suo titolo, letto ad alta voce (catalogo, 06/11/2026)."""
    return _is_backnote_toc_title(title) or "project gutenberg" in (title or "").casefold()


def _toc_entries(book: epub.EpubBook) -> list[tuple[str, str, str]]:
    """Voci del Table of Contents in ordine: (file, ancora, titolo). L'ancora e'
    il frammento dopo '#', vuota se la voce punta all'inizio del file."""
    entries = []

    def walk_toc(items):
        for item in items:
            if isinstance(item, tuple):
                section, children = item
                if hasattr(section, "href") and hasattr(section, "title"):
                    add(section)
                    # Le figlie di un colophon ne sono le sottosezioni: senza
                    # una voce propria il loro testo resta nella sezione del
                    # colophon, che il titolo scarta (COLOPHON_TITLE_PHRASES).
                    if _title_is_non_content(str(section.title or ""), COLOPHON_TITLE_PHRASES):
                        continue
                walk_toc(children)
            elif hasattr(item, "href") and hasattr(item, "title"):
                add(item)

    def add(item):
        title = clean_toc_title(item.title)
        if not _skip_toc_title(title):
            href_file, _, frag = str(item.href or "").partition("#")
            entries.append((href_file, frag, title))

    try:
        walk_toc(book.toc)
    except Exception:
        pass
    return entries


def _build_toc_map(book: epub.EpubBook) -> dict[str, str]:
    """Costruisce una mappa file_path → titolo dal Table of Contents."""
    return {href_file: title for href_file, _, title in _toc_entries(book)}


def _build_toc_fragments(book: epub.EpubBook) -> dict[str, list[str]]:
    """
    Costruisce una mappa file_path → [titoli ordinati] per file con più voci TOC.
    Serve per rilevare EPUB "single-file" dove tutti i capitoli sono in un unico HTML.
    """
    file_titles = {}
    for href_file, _, title in _toc_entries(book):
        file_titles.setdefault(href_file, []).append(title)
    # Ritorna solo i file con 2+ voci TOC (quelli da spezzare)
    return {f: titles for f, titles in file_titles.items() if len(titles) >= 2}


def _build_toc_anchors(book: epub.EpubBook) -> dict[str, list[tuple[str, str]]]:
    """Mappa file_path → [(titolo, ancora)] delle voci TOC, in ordine."""
    anchors = {}
    for href_file, frag, title in _toc_entries(book):
        anchors.setdefault(href_file, []).append((title, frag))
    return anchors


# Testo prima della prima ancora TOC di un file, dopo la prima voce del TOC:
# da tanto in su continua il capitolo precedente (Gutenberg spezza i file a
# misura, non a capitolo); sotto resta col capitolo dell'ancora (un numero di
# capitolo messo prima del titolo, un fregio).
TOC_LEAD_MIN_CHARS = 100


def _split_html_by_anchors(html_content: str, entries: list[tuple[str, str]]):
    """Spezza un documento HTML sulle ancore delle sue voci TOC (`file#id`).

    E' il riscontro esatto che l'EPUB dichiara: il confronto dei titoli di
    `_split_html_by_headings` perde le voci corte ("—I—", "VI": meno di 3
    caratteri normalizzati) e le fonde nel capitolo prima. Negli EPUB di
    Project Gutenberg in piu' volumi La Regenta perdeva cosi' i capitoli I e
    VI, e il finale del XXX finiva in un capitolo "FIN DE LA NOVELA" (catalogo,
    06/11/2026).

    Ritorna (html prima della prima ancora, [(titolo, html_della_sezione)]),
    oppure None se una voce non ha ancora (salvo la prima, che allora parte
    dall'inizio), se un'ancora non c'e' nel documento o se le ancore non sono
    in ordine: decide allora il confronto dei titoli. Il titolo che porta
    l'ancora non entra nel corpo della sezione.
    """
    if not entries or any(not frag for _, frag in entries[1:]):
        return None
    soup = BeautifulSoup(html_content, "lxml")
    body = soup.find("body") or soup
    order = {id(el): i for i, el in enumerate(body.find_all(True))}
    marks = []
    for _, frag in entries:
        if not frag:
            marks.append(None)  # solo la prima voce: inizio del documento
            continue
        el = body.find(id=frag) or body.find(attrs={"name": frag})
        if el is None:
            return None
        if el.name not in HEADING_TAGS:
            el = el.find_parent(list(HEADING_TAGS)) or el
        marks.append(el)
    positions = [-1 if el is None else order.get(id(el), -1) for el in marks]
    if any(b <= a for a, b in zip(positions, positions[1:])):
        return None

    mark_index = {id(el): k for k, el in enumerate(marks) if el is not None}
    mark_ancestors = {id(p) for el in marks if el is not None for p in el.parents}
    parts = [[] for _ in range(len(entries) + 1)]  # [0] = prima della prima ancora
    current = 1 if marks[0] is None else 0

    def walk(node):
        nonlocal current
        if isinstance(node, Comment):
            return
        if isinstance(node, NavigableString):
            if str(node).strip():
                parts[current].append(str(node))
            return
        if not isinstance(node, Tag):
            return
        if id(node) in mark_index:
            current = mark_index[id(node)] + 1
            if node.name in HEADING_TAGS:
                return
        if id(node) in mark_ancestors:
            for child in node.children:
                walk(child)
        else:
            parts[current].append(str(node))

    import sys as _sys
    _old_limit = _sys.getrecursionlimit()
    _sys.setrecursionlimit(max(_old_limit, 8000))
    try:
        for child in body.children:
            walk(child)
    finally:
        _sys.setrecursionlimit(_old_limit)

    sections = [(title, "".join(parts[k + 1])) for k, (title, _) in enumerate(entries)]
    return "".join(parts[0]), sections


def _append_chapter_text(chapter, text: str) -> None:
    """Accoda `text` al capitolo, come continuazione dello stesso capitolo."""
    chapter.text = (chapter.text.rstrip() + "\n\n" + text).strip()
    chapter.__post_init__()


def _prepend_chapter_text(chapter, text: str) -> None:
    """Mette `text` in testa al capitolo."""
    if text:
        chapter.text = f"{text}\n\n{chapter.text}".strip()
        chapter.__post_init__()


def _take_toc_lead(lead_html: str, chapters: list, continues_toc: bool, lang: str = "") -> str:
    """Testo di un file prima della sua prima ancora TOC. Se continua il
    capitolo precedente (siamo oltre la prima voce del TOC e ne ha almeno
    TOC_LEAD_MIN_CHARS) lo accoda li' e ritorna ""; altrimenti ritorna l'html
    da tenere in testa al capitolo dell'ancora."""
    if continues_toc and chapters and lead_html.strip():
        lead = clean_text_for_tts(html_to_text(lead_html), lang=lang).strip()
        if len(lead) >= TOC_LEAD_MIN_CHARS:
            _append_chapter_text(chapters[-1], lead)
            return ""
    return lead_html


def _split_html_by_headings(html_content: str, toc_titles: list[str]) -> list[tuple[str, str]]:
    """
    Spezza un singolo documento HTML in sezioni basandosi sui titoli del TOC.

    Strategia (in ordine di preferenza):
    1. Cerca match con heading classici (h1-h6) usando greedy matching in ordine documento.
    2. Se i match sono insufficienti, estende la ricerca a `<p>`/`<div>` block-level
       con testo che corrisponde a una entry TOC (caso EPUB esportati da InDesign /
       impaginatori che usano stili CSS al posto di heading semantici).
    3. Per lo split:
       - Se tutti i punti-titolo condividono lo stesso parent: usa sibling-walk.
       - Altrimenti: usa walk DOM ricorsivo che evita doppia inclusione.

    Returns: lista di (titolo, html_della_sezione)
    """
    soup = BeautifulSoup(html_content, "lxml")

    # Rimuovi tag non voluti
    for tag_name in TAGS_TO_REMOVE_WITH_CONTENT:
        for tag in soup.find_all(tag_name):
            tag.decompose()

    body = soup.find("body") or soup

    # Normalizza i titoli TOC per matching
    def normalize(text: str) -> str:
        """Normalizza testo per confronto fuzzy."""
        if text is None:
            return ""
        text = re.sub(r"\s+", " ", text.strip().lower())
        text = re.sub(r"[^\w\s]", "", text)
        return text

    normalized_toc = [normalize(t) for t in toc_titles]

    def find_match_indices(heading_text: str) -> tuple[list[int], list[int]]:
        """
        Per un dato testo, trova tutti i TOC index che potrebbero matcharlo.
        Restituisce (exact_matches, fuzzy_matches) ordinati per indice.
        Exact: norm uguale. Fuzzy: substring o ≥60% word overlap.
        """
        norm = normalize(heading_text)
        if not norm or len(norm) < 3:
            return [], []
        exact = [i for i, tn in enumerate(normalized_toc) if tn and tn == norm]
        if exact:
            return exact, []
        fuzzy = []
        for i, tn in enumerate(normalized_toc):
            if not tn:
                continue
            if tn in norm or norm in tn:
                a = min(len(tn), len(norm))
                b = max(len(tn), len(norm))
                if a > 0 and b < a * 2.5 + 15:
                    fuzzy.append(i)
                    continue
            toc_words = set(tn.split())
            head_words = set(norm.split())
            if len(toc_words) >= 2:
                overlap = len(toc_words & head_words) / len(toc_words)
                if overlap >= 0.6:
                    fuzzy.append(i)
        return [], fuzzy

    def lis_assign(cand_options: list[list[int]]) -> list[tuple[int, int]]:
        """
        Dato cand_options[i] = lista ordinata di possibili TOC index per candidato i,
        trova l'assegnazione massimale (cand_idx, toc_idx) con entrambi gli indici
        strettamente crescenti — algoritmo LIS DP O(N^2 * M_avg).
        Risolve sia duplicati (stesso testo mappato a 2 entry TOC) sia ordini doc
        che non corrispondono linearmente all'ordine TOC.
        """
        n = len(cand_options)
        if n == 0:
            return []
        # dp[i] = dict {chosen_toc_idx: (count, prev_i, prev_toc_idx)}
        dp: list[dict[int, tuple[int, int, int]]] = [{} for _ in range(n)]
        for i in range(n):
            for c in cand_options[i]:
                best_count = 1
                best_prev_i = -1
                best_prev_c = -1
                for j in range(i):
                    for cp, (cnt, _, _) in dp[j].items():
                        if cp < c and cnt + 1 > best_count:
                            best_count = cnt + 1
                            best_prev_i = j
                            best_prev_c = cp
                dp[i][c] = (best_count, best_prev_i, best_prev_c)
        # Trova il massimo globale
        best_count, best_i, best_c = 0, -1, -1
        for i in range(n):
            for c, (cnt, _, _) in dp[i].items():
                if cnt > best_count:
                    best_count, best_i, best_c = cnt, i, c
        # Backtrack
        result = []
        i, c = best_i, best_c
        while i != -1:
            result.append((i, c))
            _, pi, pc = dp[i][c]
            i, c = pi, pc
        result.reverse()
        return result

    # ── Step 1: heading classici (con LIS) ────────────────────────────
    all_headings = body.find_all(HEADING_TAGS)
    chapter_headings = []
    if all_headings:
        heading_opts = []  # parallel list of (heading_el, valid_toc_indices)
        for heading in all_headings:
            # Separatore " ": gli export Word/InDesign spezzano un titolo in
            # <span> adiacenti ("Chapitre "+"1"); get_text(strip=True) li
            # concatenerebbe senza spazio ("Chapitre1") facendo fallire il
            # match con la voce TOC "Chapitre 1".
            text = heading.get_text(" ", strip=True)
            exact, fuzzy = find_match_indices(text)
            opts = exact if exact else fuzzy
            if opts:
                heading_opts.append((heading, opts))
        if heading_opts:
            cand_options = [opts for (_, opts) in heading_opts]
            assignment = lis_assign(cand_options)
            for cand_idx, toc_idx in assignment:
                heading = heading_opts[cand_idx][0]
                chapter_headings.append({
                    "element": heading,
                    "toc_index": toc_idx,
                    "title": toc_titles[toc_idx],
                })

    # ── Step 2: fallback su <p>/<div> styled-as-headings (con LIS) ───
    # Molti EPUB (esportati da InDesign, Sigil, ecc.) usano <p class="Titolo...">
    # invece di heading semantici. Attiva se i match h1-h6 sono < 50% delle entry TOC.
    #
    # Strategia a 2 tier per evitare falsi positivi (paragrafi di corpo che
    # citano un titolo, footnote, nomi di relatore, ecc.):
    #   Tier 1 (alta confidenza): solo <p>/<div> con class CSS che suggerisce
    #     "titolo/heading" (titol, lezione, giorno, maiuscolet, chapter, ecc.),
    #     SOLO match esatti.
    #   Tier 2 (fallback): se Tier 1 non basta, allarga a tutti i <p>/<div>
    #     ma SOLO con match esatti (no fuzzy, troppo soggetto a falsi positivi).
    needed = max(2, int(len(toc_titles) * 0.5))

    def _has_title_class(tag) -> bool:
        cls_list = tag.get("class") or []
        if isinstance(cls_list, str):
            cls_list = cls_list.split()
        title_hints = (
            "titol", "title", "heading", "header", "chapter",
            "giorno", "lezione", "maiuscolet", "kapitel",
            "capitulo", "chapitre", "section",
        )
        for c in cls_list:
            c_low = c.lower()
            for h in title_hints:
                if h in c_low:
                    return True
        return False

    if len(chapter_headings) < needed:
        para_opts_tier1 = []
        para_opts_tier2 = []
        for tag in body.find_all(["p", "div"]):
            text = tag.get_text(" ", strip=True)  # sep " ": vedi Step 1
            if not text or len(text) > 300:
                continue  # i titoli non sono blocchi di prosa
            # Escludi container con figli block-level (es. <div> wrapper)
            block_children = [
                c for c in tag.find_all(["p", "div"])
                if c.get_text(strip=True)
            ]
            if block_children:
                continue
            exact, _ = find_match_indices(text)
            if not exact and _has_title_class(tag):
                # Solo per tag con class titolo, accetta match con
                # suffisso di footnote numerica appiccicata (es. "Titolo34"
                # quando il TOC ha "Titolo" e InDesign ha appeso il
                # riferimento alla nota). Pattern molto stretto per
                # evitare falsi positivi.
                nx = normalize(text)
                m = re.match(r"^(.*?)\s*\d{1,3}$", nx)
                if m:
                    stripped = m.group(1).strip()
                    if stripped and len(stripped) >= 3:
                        for i, tn in enumerate(normalized_toc):
                            if tn and tn == stripped:
                                exact = [i]
                                break
            if not exact:
                continue  # no fuzzy generico: troppi falsi positivi
            entry = (tag, exact)
            if _has_title_class(tag):
                para_opts_tier1.append(entry)
            para_opts_tier2.append(entry)

        # Scegli tier 1 se ha abbastanza match, altrimenti tier 2
        para_opts = para_opts_tier1 if len(para_opts_tier1) >= needed else para_opts_tier2

        if para_opts:
            cand_options = [opts for (_, opts) in para_opts]
            assignment = lis_assign(cand_options)
            para_headings = []
            for cand_idx, toc_idx in assignment:
                tag = para_opts[cand_idx][0]
                para_headings.append({
                    "element": tag,
                    "toc_index": toc_idx,
                    "title": toc_titles[toc_idx],
                })
            if len(para_headings) > len(chapter_headings):
                chapter_headings = para_headings

    # ── Step 3: ultimo fallback — most-common heading level senza TOC ─
    if not chapter_headings:
        from collections import Counter
        level_counts = Counter(h.name for h in all_headings)
        if level_counts:
            most_common_level = level_counts.most_common(1)[0][0]
            level_headings = [h for h in all_headings if h.name == most_common_level]
            if len(level_headings) >= 2:
                for i, heading in enumerate(level_headings):
                    text = heading.get_text(" ", strip=True)  # sep " ": vedi Step 1
                    chapter_headings.append({
                        "element": heading,
                        "toc_index": i,
                        "title": text if len(text) < 150 else text[:100],
                    })

    if len(chapter_headings) < 2:
        return []

    # Ordina per posizione DOM (garantisce ordine documento anche se find_next_match
    # ha pescato un fallback fuori sequenza)
    doc_order = {id(el): idx for idx, el in enumerate(body.find_all(True))}
    chapter_headings.sort(key=lambda ch: doc_order.get(id(ch["element"]), 10**9))

    heading_id_set = set(id(ch["element"]) for ch in chapter_headings)
    heading_idx_map = {id(ch["element"]): i for i, ch in enumerate(chapter_headings)}

    # Se tutti gli heading hanno lo stesso parent → strategia sibling-walk
    parents = set(id(ch["element"].parent) for ch in chapter_headings)
    same_parent = len(parents) == 1

    if same_parent:
        sections = []
        for i, ch in enumerate(chapter_headings):
            heading_el = ch["element"]
            title = ch["title"]
            section_parts = []
            current = heading_el.next_sibling
            stop_element = (
                chapter_headings[i + 1]["element"]
                if i + 1 < len(chapter_headings)
                else None
            )
            remaining_heading_ids = set(
                id(chapter_headings[j]["element"])
                for j in range(i + 1, len(chapter_headings))
            )
            while current:
                if current == stop_element:
                    break
                if isinstance(current, Comment):
                    current = current.next_sibling
                    continue
                if isinstance(current, Tag):
                    if remaining_heading_ids:
                        contains_subsequent = False
                        for desc in current.descendants:
                            if isinstance(desc, Tag) and id(desc) in remaining_heading_ids:
                                contains_subsequent = True
                                break
                        if contains_subsequent:
                            current = current.next_sibling
                            continue
                    section_parts.append(str(current))
                elif isinstance(current, NavigableString):
                    text = str(current).strip()
                    if text:
                        section_parts.append(text)
                current = current.next_sibling
            section_html = "".join(section_parts)
            sections.append((title, f"<body>{section_html}</body>"))
        return sections

    # ── DOM-walking strategy: heading distribuiti in container diversi ─
    sections_data = [{"title": None, "parts": []}]  # [0] = pre-section
    current_idx = 0

    def walk(node):
        nonlocal current_idx
        if isinstance(node, Comment):
            return
        if isinstance(node, NavigableString):
            text = str(node)
            if text.strip():
                sections_data[current_idx]["parts"].append(text)
            return
        if not isinstance(node, Tag):
            return

        if id(node) in heading_id_set:
            new_idx = heading_idx_map[id(node)]
            sections_data.append({
                "title": chapter_headings[new_idx]["title"],
                "parts": [],
            })
            current_idx = len(sections_data) - 1
            return  # NON includere il testo del titolo nel corpo della sezione

        # Se il sottoalbero contiene un titolo → discendi
        contains_section_heading = False
        for desc in node.descendants:
            if isinstance(desc, Tag) and id(desc) in heading_id_set:
                contains_section_heading = True
                break

        if contains_section_heading:
            for child in node.children:
                walk(child)
        else:
            # Sottoalbero "leaf" (nessun titolo) → include integralmente
            sections_data[current_idx]["parts"].append(str(node))

    # Aumenta recursionlimit per documenti molto annidati
    import sys as _sys
    _old_limit = _sys.getrecursionlimit()
    _sys.setrecursionlimit(max(_old_limit, 8000))
    try:
        for child in body.children:
            walk(child)
    finally:
        _sys.setrecursionlimit(_old_limit)

    sections = []
    for s in sections_data:
        html_text = "".join(s["parts"])
        if s["title"] is None:
            # pre-section: tieni solo se ha contenuto significativo
            soup_test = BeautifulSoup(html_text, "lxml")
            if len(soup_test.get_text(strip=True)) < 100:
                continue
            sections.append((LEAD_SECTION_TITLE_IT, f"<body>{html_text}</body>"))
        else:
            sections.append((s["title"], f"<body>{html_text}</body>"))

    return sections


def _split_html_by_headings_auto(html_content: str) -> list[tuple[str, str]]:
    """
    Spezza un documento HTML in sezioni basandosi sugli heading trovati,
    senza bisogno di corrispondenza con il TOC.

    Utilizzata come fallback per documenti misti (es. back-matter con Epilogo + Note)
    quando il documento intero viene scartato da is_content_chapter ma potrebbe
    contenere sotto-sezioni narrative da preservare.

    Principio: meglio preservare in eccesso che perdere contenuto narrativo.

    Returns: lista di (titolo, html_della_sezione)
    """
    soup = BeautifulSoup(html_content, "lxml")

    # Rimuovi tag non voluti
    for tag_name in TAGS_TO_REMOVE_WITH_CONTENT:
        for tag in soup.find_all(tag_name):
            tag.decompose()

    body = soup.find("body") or soup

    # Trova tutti gli heading nel documento — usa solo il livello più alto presente
    # (tipicamente h1 per sezioni principali di back-matter)
    all_headings = body.find_all(HEADING_TAGS)
    if len(all_headings) < 2:
        return []

    # Identifica il livello heading più alto (h1 < h2 < h3...)
    from collections import Counter
    level_counts = Counter(h.name for h in all_headings)
    # Prendi il livello più alto che appare almeno 2 volte, o il più alto in assoluto
    sorted_levels = sorted(level_counts.keys(), key=lambda x: int(x[1]))
    target_level = None
    for lv in sorted_levels:
        if level_counts[lv] >= 2:
            target_level = lv
            break
    if not target_level:
        target_level = sorted_levels[0]

    target_headings = [h for h in all_headings if h.name == target_level]
    if len(target_headings) < 2:
        return []

    # Raccogli i testi dei heading normalizzati, per filtrare mini-TOC tra sezioni
    heading_texts_lower = set()
    for h in target_headings:
        ht = h.get_text(strip=True).lower()
        if ht:
            heading_texts_lower.add(ht)

    def _is_mini_toc(tag: Tag) -> bool:
        """Rileva paragrafi che sono mini-TOC (contengono solo titoli di altre sezioni)."""
        if tag.name != "p":
            return False
        text = tag.get_text(strip=True)
        if not text or len(text) > 500:
            return False
        # Verifica: rimuovendo tutti i titoli heading dal testo, resta vuoto?
        residual = text.lower()
        for ht in heading_texts_lower:
            residual = residual.replace(ht, "")
        # Se il residuo è solo spazi/punteggiatura, è un mini-TOC
        residual = re.sub(r"[\s\W]+", "", residual)
        return len(residual) == 0

    # Set di id() di TUTTI gli heading target per rilevamento rapido
    all_heading_ids = set(id(h) for h in target_headings)

    # Estrai HTML tra heading consecutivi
    sections = []
    for i, heading in enumerate(target_headings):
        title = heading.get_text(strip=True)
        if not title or len(title) > 200:
            # Fallback senza lingua del libro qui: "Section" (inglese), mai
            # italiano hardcoded. Scatta solo su heading vuoto/anomalo (raro).
            title = title[:100] if title else f"Section {i+1}"

        # Raccogli tutti gli elementi tra questo heading e il prossimo
        section_parts = []
        current = heading.next_sibling

        stop_element = None
        if i + 1 < len(target_headings):
            stop_element = target_headings[i + 1]

        # Set di id() degli heading successivi (per rilevare wrapper annidati)
        remaining_heading_ids = set(
            id(target_headings[j]) for j in range(i + 1, len(target_headings))
        )

        while current:
            if current == stop_element:
                break
            if isinstance(current, Comment):
                current = current.next_sibling
                continue
            if isinstance(current, Tag):
                # Salta paragrafi mini-TOC (contengono solo titoli di altre sezioni)
                if _is_mini_toc(current):
                    current = current.next_sibling
                    continue
                # Salta elementi che CONTENGONO heading di sezioni successive
                # (evita duplicazione quando le sotto-sezioni sono racchiuse
                #  in <div> wrapper che includono sia l'heading che il contenuto)
                if remaining_heading_ids:
                    contains_subsequent = False
                    for desc in current.descendants:
                        if isinstance(desc, Tag) and id(desc) in remaining_heading_ids:
                            contains_subsequent = True
                            break
                    if contains_subsequent:
                        current = current.next_sibling
                        continue
                section_parts.append(str(current))
            elif isinstance(current, NavigableString):
                text = str(current).strip()
                if text:
                    section_parts.append(text)
            current = current.next_sibling

        section_html = "".join(section_parts)
        if section_html.strip():
            sections.append((title, f"<body>{section_html}</body>"))

    # Includi anche eventuale contenuto PRIMA del primo heading
    # (potrebbe essere una prefazione o testo introduttivo)
    first_heading = target_headings[0]
    pre_parts = []
    current = body.contents[0] if body.contents else None
    while current:
        if current == first_heading:
            break
        if isinstance(current, Comment):
            current = current.next_sibling
            continue
        if isinstance(current, Tag):
            # Salta elementi che CONTENGONO heading target
            # (wrapper div che racchiudono sia heading che contenuto)
            contains_heading = False
            for desc in current.descendants:
                if isinstance(desc, Tag) and id(desc) in all_heading_ids:
                    contains_heading = True
                    break
            if contains_heading:
                current = current.next_sibling
                continue
            # Salta div vuoti, hr, commenti
            text_content = current.get_text(strip=True)
            if text_content and len(text_content) > 50:
                pre_parts.append(str(current))
        elif isinstance(current, NavigableString):
            text = str(current).strip()
            if text and len(text) > 50:
                pre_parts.append(text)
        current = current.next_sibling

    if pre_parts:
        pre_html = "".join(pre_parts)
        if pre_html.strip():
            sections.insert(0, (LEAD_SECTION_TITLE_IT, f"<body>{pre_html}</body>"))

    return sections


def _remove_duplicate_heading(text: str, title: str) -> str:
    """Rimuove il titolo dal corpo del testo se appare all'inizio."""
    if not title:
        return text

    # Cerca titolo all'inizio del testo (con eventuale punto finale)
    pattern = re.escape(str(title or "").rstrip("."))
    text = re.sub(rf"^\s*{pattern}\.?\s*\n+", "", text, count=1, flags=re.IGNORECASE)

    return text


# ═══════════════════════════════════════════════════════════════════
# OUTPUT FORMATTERS
# ═══════════════════════════════════════════════════════════════════

def write_single_file(info: BookInfo, output_path: str):
    """Scrive tutti i capitoli in un unico file .txt."""
    with open(output_path, "w", encoding="utf-8") as f:
        # Intestazione libro
        f.write(f"{info.title}\n")
        f.write(f"di {info.author}\n")
        f.write(CHAPTER_PAUSE)

        for i, chapter in enumerate(info.chapters):
            # Titolo capitolo (formattato per TTS)
            tts_title = format_heading_for_tts(chapter.title)
            f.write(f"{tts_title}\n\n")

            # Corpo
            f.write(chapter.text)

            # Pausa tra capitoli
            if i < len(info.chapters) - 1:
                f.write(CHAPTER_PAUSE)

        f.write("\n\nFine.\n")


def write_chapter_files(info: BookInfo, output_dir: str):
    """Scrive ogni capitolo in un file separato, numerato."""
    os.makedirs(output_dir, exist_ok=True)

    # File indice/manifesto
    manifest = {
        "title": info.title,
        "author": info.author,
        "language": info.language,
        "total_chapters": len(info.chapters),
        "total_words": info.total_words,
        "estimated_duration_minutes": round(info.estimated_duration_minutes, 1),
        "chapters": [],
    }

    for chapter in info.chapters:
        # Nome file: 001_titolo_capitolo.txt
        safe_title = re.sub(r"[^\w\s-]", "", chapter.title)
        safe_title = re.sub(r"\s+", "_", safe_title.strip())[:50]
        filename = f"{chapter.index:03d}_{safe_title}.txt"
        filepath = os.path.join(output_dir, filename)

        with open(filepath, "w", encoding="utf-8") as f:
            tts_title = format_heading_for_tts(chapter.title)
            f.write(f"{tts_title}\n\n")
            f.write(chapter.text)
            f.write("\n")

        manifest["chapters"].append({
            "index": chapter.index,
            "title": chapter.title,
            "file": filename,
            "words": chapter.word_count,
            "chars": chapter.char_count,
            "estimated_minutes": round(chapter.word_count / WORDS_PER_MINUTE, 1),
        })

    # Scrivi manifesto JSON
    manifest_path = os.path.join(output_dir, "_manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    # Scrivi script batch per generazione audio
    write_batch_script(info, output_dir, manifest)


def write_batch_script(info: BookInfo, output_dir: str, manifest: dict):
    """Genera script batch per convertire tutti i capitoli in audio."""
    # Determina voce default dalla lingua
    lang = info.language.lower()[:2] if info.language else "it"
    default_voice = "it-IT-IsabellaNeural" if lang == "it" else "en-US-JennyNeural"

    # Script bash/shell
    sh_path = os.path.join(output_dir, "genera_audio.sh")
    with open(sh_path, "w", encoding="utf-8") as f:
        f.write("#!/bin/bash\n")
        f.write(f'# Genera audiolibro: {info.title}\n')
        f.write(f'# Autore: {info.author}\n')
        f.write(f'# Capitoli: {len(info.chapters)}, Parole: {info.total_words:,}\n')
        f.write(f'# Durata stimata: ~{info.estimated_duration_minutes:.0f} minuti\n\n')
        f.write(f'VOICE="${{1:-{default_voice}}}"\n')
        f.write(f'RATE="${{2:-+0%}}"\n')
        f.write('SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"\n')
        f.write('AUDIO_DIR="${SCRIPT_DIR}/audio"\n')
        f.write('mkdir -p "${AUDIO_DIR}"\n\n')
        f.write(f'echo "Generazione audiolibro: {info.title}"\n')
        f.write(f'echo "Voce: $VOICE | Velocità: $RATE"\n')
        f.write(f'echo "Capitoli: {len(info.chapters)}"\n')
        f.write('echo "─────────────────────────────────"\n\n')

        for ch in manifest["chapters"]:
            mp3_name = ch["file"].replace(".txt", ".mp3")
            f.write(f'echo "[{ch["index"]}/{len(info.chapters)}] {ch["title"]}"\n')
            f.write(f'python tts_reader.py "${{SCRIPT_DIR}}/{ch["file"]}" '
                    f'-v "$VOICE" -r "$RATE" -o "${{AUDIO_DIR}}/{mp3_name}"\n\n')

        f.write('echo ""\n')
        f.write('echo "✓ Audiolibro generato in ${AUDIO_DIR}"\n')

    os.chmod(sh_path, 0o755)

    # Script PowerShell (Windows)
    ps_path = os.path.join(output_dir, "genera_audio.ps1")
    with open(ps_path, "w", encoding="utf-8") as f:
        f.write(f'# Genera audiolibro: {info.title}\n')
        f.write(f'# Autore: {info.author}\n')
        f.write(f'# Capitoli: {len(info.chapters)}, Parole: {info.total_words:,}\n')
        f.write(f'# Durata stimata: ~{info.estimated_duration_minutes:.0f} minuti\n\n')
        f.write(f'param(\n')
        f.write(f'    [string]$Voice = "{default_voice}",\n')
        f.write(f'    [string]$Rate = "+0%"\n')
        f.write(f')\n\n')
        f.write('$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition\n')
        f.write('$AudioDir = Join-Path $ScriptDir "audio"\n')
        f.write('New-Item -ItemType Directory -Force -Path $AudioDir | Out-Null\n\n')
        f.write(f'Write-Host "Generazione audiolibro: {info.title}"\n')
        f.write(f'Write-Host "Voce: $Voice | Velocita: $Rate"\n')
        f.write(f'Write-Host "Capitoli: {len(info.chapters)}"\n')
        f.write('Write-Host ("-" * 40)\n\n')

        for ch in manifest["chapters"]:
            mp3_name = ch["file"].replace(".txt", ".mp3")
            f.write(f'Write-Host "[{ch["index"]}/{len(info.chapters)}] {ch["title"]}"\n')
            f.write(f'python tts_reader.py "$ScriptDir\\{ch["file"]}" '
                    f'-v $Voice -r $Rate -o "$AudioDir\\{mp3_name}"\n\n')

        f.write('Write-Host ""\n')
        f.write('Write-Host "Audiolibro generato in $AudioDir"\n')


# ═══════════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(
        description="Converte un EPUB in testo ottimizzato per TTS / audiolibro",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Esempi:
  %(prog)s libro.epub                          # Crea cartella libro_tts/ con capitoli separati
  %(prog)s libro.epub -o mio_output            # Cartella di output personalizzata
  %(prog)s libro.epub --single-file            # Un unico file .txt
  %(prog)s libro.epub --single-file -o out.txt # File singolo con nome specifico
  %(prog)s libro.epub --info                   # Solo info sul libro, senza output
  %(prog)s libro.epub --no-expand-abbr         # Non espandere abbreviazioni
        """
    )

    parser.add_argument("epub", help="File EPUB di input")
    parser.add_argument("-o", "--output", help="Percorso output (cartella o file .txt)")
    parser.add_argument("--single-file", action="store_true",
                        help="Produce un unico file .txt invece di cartella con capitoli separati")
    parser.add_argument("--info", action="store_true",
                        help="Mostra solo informazioni sul libro senza produrre output")
    parser.add_argument("--no-expand-abbr", action="store_true",
                        help="Non espandere le abbreviazioni")
    parser.add_argument("--min-words", type=int, default=30,
                        help="Parole minime per considerare un capitolo valido (default: 30)")

    args = parser.parse_args()

    # Validazione input
    epub_path = args.epub
    if not os.path.exists(epub_path):
        print(f"ERRORE: File non trovato: {epub_path}", file=sys.stderr)
        sys.exit(1)

    if not epub_path.lower().endswith(".epub"):
        print(f"ATTENZIONE: Il file non ha estensione .epub", file=sys.stderr)

    # Parsing
    print(f"Analisi EPUB: {epub_path}...")
    info = parse_epub(epub_path)

    if not info.chapters:
        print("ERRORE: Nessun capitolo con contenuto trovato nell'EPUB.", file=sys.stderr)
        sys.exit(1)

    # Info
    print_book_info(info)

    if args.info:
        return

    # Output
    if args.single_file:
        # File singolo
        output_path = args.output or Path(epub_path).with_suffix(".txt").name
        if not output_path.endswith(".txt"):
            output_path += ".txt"
        write_single_file(info, output_path)
        print(f"✓ File generato: {output_path}")
        print(f"  Uso: python tts_reader.py \"{output_path}\" -o audiolibro.mp3")

    else:
        # Cartella con capitoli separati
        output_dir = args.output or f"{Path(epub_path).stem}_tts"
        write_chapter_files(info, output_dir)
        print(f"✓ Cartella generata: {output_dir}/")
        print(f"  Contenuto: {len(info.chapters)} capitoli .txt + _manifest.json")
        print(f"  Per generare l'audio:")
        if os.name == "nt":
            print(f"    .\\{output_dir}\\genera_audio.ps1")
            print(f"    .\\{output_dir}\\genera_audio.ps1 -Voice it-IT-DiegoNeural -Rate \"-10%\"")
        else:
            print(f"    ./{output_dir}/genera_audio.sh")
            print(f"    ./{output_dir}/genera_audio.sh it-IT-DiegoNeural \"-10%\"")


if __name__ == "__main__":
    main()
