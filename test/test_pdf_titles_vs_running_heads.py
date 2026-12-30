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


def _part(c):
    return "Part Two" if c >= 6 else "Part One"


# Testatine che nelle prime 40 pagine non ci sono, o ci sono troppo poco.
LATE_HEADS = {
    "titolo del capitolo": (_named, lambda c, i, p: i and _named(c), {}),
    "maiuscola": (_named, lambda c, i, p: i and _named(c).upper(), {}),
    "col numero di pagina": (_named, lambda c, i, p: i and (f"{_named(c)}   {p}" if p % 2 else f"{p}   {_named(c)}"), {}),
    "a piè di pagina": (_named, lambda c, i, p: i and _named(c), {"head_y": 810}),
    "pari il libro, dispari il capitolo": (_named, lambda c, i, p: i and (_named(c) if p % 2 else "The Long River"), {}),
    "solo il nome, titolo col numero": (_full, lambda c, i, p: i and NAMES[c], {"size": BODY}),
    "parte e capitolo, col numero di pagina": (
        _full, lambda c, i, p: i and (f"{_part(c)}   {p}" if p % 2 else f"{p} | {_full(c)}"), {"size": BODY}),
    "coreano": (lambda c: "바다숲길집별꽃눈비"[c] + "의 노래", lambda c, i, p: i and "바다숲길집별꽃눈비"[c] + "의 노래", {"font": "korea"}),
    "giapponese, due caratteri": (lambda c: "海山川森星花雪雨"[c] + "へ", lambda c, i, p: i and "海山川森星花雪雨"[c] + "へ", {"font": "japan"}),
    "parte e capitolo": (_full, lambda c, i, p: i and (_part(c) if p % 2 else _full(c)), {"size": BODY}),
    "capitoli di tre pagine": (_named, lambda c, i, p: i and _named(c), {"pages": 3}),
    "capitoli di due pagine": (_named, lambda c, i, p: _named(c), {"pages": 2}),
}


@pytest.mark.parametrize("name", LATE_HEADS)
def test_running_heads_are_never_read(tmp_path, name):
    """Il campione delle testatine finisce a pagina 40: quelle dei capitoli dopo
    entravano nel testo, una per pagina."""
    title, head, opts = LATE_HEADS[name]
    lines = lambda c: [_part(c), title(c)] if name.startswith("parte e capitolo") and c % 6 == 0 else [title(c)]
    chapters = _parse(tmp_path, lines, head, **{"size": 20, "pages": 8, **opts})
    assert [c.title for c in chapters] == [" ".join(lines(c)) for c in range(len(NAMES))]
    for c, ch in enumerate(chapters):
        stray = [ln for ln in ch.text.splitlines() if ln and "nobody spoke" not in ln]
        assert not stray, stray
        assert ch.text.count("nobody spoke of it.") == 12 * opts.get("pages", 8)


def test_text_in_the_margin_is_not_mistaken_for_a_running_head(tmp_path):
    """Margini stretti: la prima riga del testo sta nella fascia. Una battuta
    ripetuta su due pagine vicine e i giorni di un diario restano."""
    top = lambda c, i, p: {50: "Yes, she said.", 51: "Yes, she said."}.get(p)
    text = _parse(tmp_path, lambda c: [_full(c)], top, pages=8, head_size=BODY)[6].text
    assert text.count("Yes, she said.") == 2
    days = _parse(tmp_path, lambda c: [_full(c)], lambda c, i, p: p > 48 and i and f"Day {p}", pages=8, head_size=16)
    assert [c.title for c in days if c.title.startswith("Day")] == [f"Day {p}" for p in range(50, 65) if p != 57]


def test_titles_in_the_margin_survive_their_running_heads_after_page_40(tmp_path):
    """Titolo e testatina uguali anche nel corpo e nella fascia: resta il primo."""
    chapters = _parse(tmp_path, lambda c: [f"Chapter {c + 1}"] if c > 4 else [_full(c)],
                      lambda c, i, p: i and c > 4 and f"Chapter {c + 1}", pages=8, title_y=60, head_size=BODY)
    assert [c.title for c in chapters] == [f"Chapter {c + 1}" if c > 4 else _full(c) for c in range(len(NAMES))]


def test_late_running_heads():
    """Corpo 11. Righe nella fascia: testo -> pagine su cui torna; il titolo in corpo 20."""
    def heads(*rows):
        raw, pages = [(size, False, text) for size, text, _, _ in rows], [page for _, _, page, _ in rows]
        return P._late_running_heads([i for i, r in enumerate(rows) if r[3]], raw, pages, 11)
    title = (20, "Dawn on the River", 50, False)
    assert heads(title, (9, "DAWN ON THE RIVER", 51, True)) == {1}
    assert heads(title, (9, "52 | Dawn on the River", 52, True), (9, "Dawn on the River  54", 54, True)) == {1, 2}
    assert heads((20, "Summer 1943", 50, False), (9, "Summer 1943", 51, True)) == {1}
    # Troppo lontano dal titolo, prima del titolo, fuori dalla fascia
    assert not heads(title, (9, "Dawn on the River", 53, True))
    assert not heads((9, "Dawn on the River", 49, True), title, (9, "Dawn on the River", 51, False))
    # Senza un titolo uguale servono tre pagine vicine; poi valgono anche le altre
    assert not heads(*[(9, "Dawn", page, True) for page in (50, 51, 60, 61)])
    assert heads(*[(9, "Dawn", page, True) for page in (50, 52, 54, 60)]) == {0, 1, 2, 3}
    # I numeri dei titoli contano; un marcatore senza altro titolo e' il titolo
    assert not heads(*[(16, f"Day {page}", page, True) for page in (50, 51, 52)])
    assert not heads(*[(11, "Chapter 7", page, True) for page in (50, 51, 52)])
    assert heads((11, "Part Two", 44, False), *[(11, f"Part Two  {p}", p, True) for p in (50, 52, 54)]) == {1, 2, 3}
    assert heads() == set()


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
    P._drop_running_heads({0: False, 2: True, 4: True, 6: True, 8: True}, set(), raw, pages, breaks)
    # Restano il titolo fuori fascia, il capitolo 2 e il capitolo 1 di un'altra parte
    assert [t for _, _, t in raw] == ["Chapter 1", "a", "b", "c", "Chapter 2", "d", "Chapter 1", "e"]
    assert pages == [0, 0, 1, 3, 4, 4, 30, 30]
    assert breaks == ["hard", None, "soft", "hard", "hard", None, "hard", None]
    raw, pages, breaks = [], [], []
    P._drop_running_heads({}, set(), raw, pages, breaks)
    assert not raw
