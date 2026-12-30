"""Il titolo del capitolo non si scarta come se fosse la sua testatina.

Un PDF senza segnalibri con il titolo del capitolo ripetuto nel margine delle
pagine perdeva i titoli delle prime 40 pagine: la riga del titolo aveva lo
stesso testo della testatina e spariva con lei, e i capitoli finivano nel primo
(30/12/2026). Lo stesso succedeva, senza nessuna testatina, ai «Chapter 1»,
«Chapter 2»… in cima a pagine coi margini stretti: a cifre tolte sono la stessa
riga ripetuta. PDF sintetici, niente file cliente.
"""
import fitz
import pytest

import pdf_to_tts as P

WORDS = ("river morning bridge meadow letter window garden winter summer harvest "
         "village choir tower forest market harbor lantern mirror saddle kettle").split()
NAMES = ("Dawn", "Rain", "Glass", "Smoke", "Harbor", "Snow", "Letters", "Bread")
BAND_Y, TITLE_Y, BODY = 40, 100, 11      # 842 pt di altezza: la fascia dell'8% finisce a 67


def _parse(tmp_path, title, head, pages=3, size=BODY, title_y=TITLE_Y, head_size=9, head_y=BAND_Y, font="helv"):
    """Un capitolo di `pages` pagine per ogni nome. `title(c)`: righe del titolo;
    `head(c, i, p)`: testatina della pagina `i` del capitolo, `p` del libro."""
    doc, p = fitz.open(), 0
    for c in range(len(NAMES)):
        for i in range(pages):
            page, y = doc.new_page(), title_y
            p += 1
            for line in title(c) if i == 0 else ():
                page.insert_text((72, y), line, fontsize=size, fontname=font)
                y += size + 9
            if head(c, i, p):
                page.insert_text((72, head_y), head(c, i, p), fontsize=head_size, fontname=font)
            for k in range(12):
                a, b, e = WORDS[(p * 31 + k * 7) % 20], WORDS[(p // 5 * 3 + k + p) % 20], WORDS[(p + k * 5) % 20]
                page.insert_text((72, 165 + 18 * k), f"The {a} and the {b} were near the {e} that morning, "
                                                     "and nobody spoke of it.", fontsize=BODY)
    path = tmp_path / "b.pdf"
    doc.save(path)
    doc.close()
    return P.parse_pdf(str(path)).chapters


def _full(c):
    return f"Chapter {c + 1}: {NAMES[c]}"


def _named(c):
    return f"{NAMES[c]} on the River"


CASES = {
    "testatina uguale al titolo": (lambda c: [_full(c)], lambda c, i, p: i and _full(c), {"pages": 4}),
    "oltre le 40 pagine campionate": (lambda c: [_full(c)], lambda c, i, p: i and _full(c), {"pages": 6}),
    "solo il numero": (lambda c: [f"Chapter {c + 1}"], lambda c, i, p: i and f"Chapter {c + 1}", {}),
    "titolo grande senza numero": (lambda c: [_named(c)], lambda c, i, p: i and _named(c), {"size": 20, "pages": 4}),
    "testatina anche in apertura": (lambda c: [_full(c)], lambda c, i, p: _full(c), {}),
    "testatina in apertura col numero di pagina": (
        lambda c: [_full(c)], lambda c, i, p: f"{_full(c)}   {p}", {}),
    "numero di pagina a sinistra e a destra": (
        lambda c: [f"Chapter {c + 1}"],
        lambda c, i, p: i and (f"Chapter {c + 1}   {p}" if p % 2 else f"{p}   Chapter {c + 1}"), {"pages": 4}),
    "titolo su due righe, testatina col numero": (
        lambda c: [f"Chapter {c + 1}", _named(c)], lambda c, i, p: i and f"Chapter {c + 1}", {"size": 18}),
    "titolo su due righe, testatina col nome": (
        lambda c: [f"Chapter {c + 1}", _named(c)], lambda c, i, p: i and _named(c), {"size": 18, "pages": 4}),
    "titolo nella fascia, nessuna testatina": (lambda c: [f"Chapter {c + 1}"], lambda c, i, p: None, {"title_y": 60}),
    "titolo grande nella fascia": (
        lambda c: [f"Chapter {c + 1}"], lambda c, i, p: None, {"title_y": 66, "size": 20}),
    "coreano": (lambda c: [f"제{c + 1}장"], lambda c, i, p: i and f"제{c + 1}장", {"font": "korea"}),
    "giapponese": (lambda c: [f"第{c + 1}話"], lambda c, i, p: None, {"font": "japan", "title_y": 60}),
}


@pytest.mark.parametrize("name", CASES)
def test_every_chapter_keeps_its_title(tmp_path, name):
    title, head, opts = CASES[name]
    chapters = _parse(tmp_path, title, head, **opts)
    assert [c.title for c in chapters] == [" ".join(title(c)) for c in range(len(NAMES))]
    for c, ch in enumerate(chapters):
        assert not any(line and line in ch.text for line in (*title(c), head(c, 1, 2))), ch.text[:200]


@pytest.mark.parametrize("opts", [{}, {"head_size": BODY}], ids=["testatina piccola", "testatina come il testo"])
def test_part_names_in_the_margin_do_not_open_chapters(tmp_path, opts):
    """Pagine dispari col nome della parte, pari col capitolo."""
    part = lambda c: f"Part {c // 4 + 1}"
    chapters = _parse(tmp_path, lambda c: [part(c), _full(c)] if c % 4 == 0 else [_full(c)],
                      lambda c, i, p: i and (part(c) if p % 2 else _full(c)), pages=3, **opts)
    assert [c.title for c in chapters] == [
        f"{part(c)} {_full(c)}" if c % 4 == 0 else _full(c) for c in range(len(NAMES))]


def test_large_running_head_outside_the_margin_is_still_dropped(tmp_path):
    """Nome del libro in corpo grande sotto la fascia, su ogni pagina: testatina."""
    chapters = _parse(tmp_path, lambda c: [_full(c)], lambda c, i, p: "The Long River", head_size=16, head_y=80)
    assert [c.title for c in chapters] == [_full(c) for c in range(len(NAMES))]
    assert not any("The Long River" in c.text for c in chapters)


def test_large_page_numbers_do_not_become_titles(tmp_path):
    chapters = _parse(tmp_path, lambda c: [_full(c)], lambda c, i, p: f"Page {p}", head_size=14)
    assert [c.title for c in chapters] == [_full(c) for c in range(len(NAMES))]
    assert not any("Page " in c.text for c in chapters)


def test_head_key_keeps_the_chapter_number_and_not_the_page_number():
    f = P._head_key
    assert f("Chapter 3   41") == f("42 Chapter 3") == f("Chapter 3") == "Chapter 3" != f("Chapter 4")
    assert f("제2장 바다  17") == "제2장 바다" and f("第二話　海へ") == "第二話 海へ"
    assert f("Page 12") == f("Page 13") == "Page N"
    title = [(1, "Chapter 3")]
    assert P._repeats_open_title("42  Chapter 3", title) and not P._repeats_open_title("Chapter 4", title)


def test_drop_running_heads():
    """Suspects: riga -> nella fascia di margine. Torna entro due pagine nella
    stessa zona: testatina. Il confine che portava passa alla riga dopo."""
    text = ["Chapter 1", "a", "Chapter 1", "b", "Chapter 1", "c", "Chapter 2", "d", "Chapter 1", "e"]
    pages = [0, 0, 1, 1, 3, 3, 4, 4, 30, 30]
    raw, breaks = [(11, False, t) for t in text], ["hard", None, "soft", None, "soft", "hard", "hard", None, "hard", None]
    P._drop_running_heads({0: False, 2: True, 4: True, 6: True, 8: True}, raw, pages, breaks)
    # Restano il titolo fuori fascia, il capitolo 2 e il capitolo 1 di un'altra parte
    assert [t for _, _, t in raw] == ["Chapter 1", "a", "b", "c", "Chapter 2", "d", "Chapter 1", "e"]
    assert pages == [0, 0, 1, 3, 4, 4, 30, 30]
    assert breaks == ["hard", None, "soft", "hard", "hard", None, "hard", None]
    raw, pages, breaks = [], [], []
    P._drop_running_heads({}, raw, pages, breaks)
    assert not raw
