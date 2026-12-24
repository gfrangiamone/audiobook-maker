"""Frontespizio fuso col prologo e segnalibri fatti di paragrafi.

Ticket 23/12/2026 ("Iron Rider"): col primo PDF il prologo spariva, perche' una
riga di apparato del frontespizio finiva nel titolo della sezione dopo; col
secondo (Canva, 398 segnalibri in 70 pagine) i paragrafi diventavano titoli di
capitolo e la voce li leggeva fuori posto.
"""
import fitz
import pytest

import pdf_to_tts as P


def _prose(tag, n=14):
    return [f"{tag} rode along the river road while the morning kept its colour, line {k}."
            for k in range(n)]


def _pdf(path, pages, toc=None):
    """pages: lista di (righe-titolo a 20pt, righe di testo a 11pt)."""
    doc = fitz.open()
    for heads, body in pages:
        page = doc.new_page()
        y = 80
        for size, lines in ((20, heads), (11, body)):
            for t in lines:
                page.insert_text((72, y), t, fontsize=size)
                y += size + 7
    if toc:
        doc.set_toc(toc)
    doc.save(path)
    doc.close()
    return str(path)


CHAPTERS = [(["Prologue"], _prose("Steve")),
            (["Chapter One: The Waterfall"], _prose("Frog")),
            (["Chapter Two: The Iron Core"], _prose("Lilly"))]


@pytest.mark.parametrize("line", ["Copyright 2026", "Dedication", "Cover art by Erin"])
def test_apparato_del_frontespizio_non_scarta_il_prologo(tmp_path, line):
    pdf = _pdf(tmp_path / "b.pdf", [(["IRON RIDER", line], [])] + CHAPTERS)
    chapters = P.parse_pdf(pdf).chapters
    assert [c.title for c in chapters] == [
        "Prologue", "Chapter One: The Waterfall", "Chapter Two: The Iron Core"]
    assert chapters[0].text.startswith("Steve rode")


def test_frontespizio_senza_apparato_resta_nel_titolo(tmp_path):
    pdf = _pdf(tmp_path / "b.pdf", [(["IRON RIDER"], [])] + CHAPTERS)
    assert P.parse_pdf(pdf).chapters[0].title == "IRON RIDER Prologue"


def test_l_apparato_vero_si_scarta_ancora(tmp_path):
    pdf = _pdf(tmp_path / "b.pdf", CHAPTERS + [
        (["About the Author", "Erin Price"], _prose("Erin")),
        (["Bibliography"], []), (["Primary sources"], _prose("Archive"))])
    chapters = P.parse_pdf(pdf).chapters
    assert len(chapters) == 3
    assert not any("Erin rode" in c.text or "Archive rode" in c.text for c in chapters)


@pytest.mark.parametrize("parts, expected", [
    # stessa pagina: nessun confine, il titolo resta intero
    ([(4, "Notes"), (4, "Chapter 1")], "Notes Chapter 1"),
    # anche l'ultima pagina e' apparato
    ([(0, "Dedication"), (1, "Prologue notes")], "Dedication Prologue notes"),
    ([(0, "Part One"), (1, "Chapter 1")], "Part One Chapter 1"),
    ([(0, "Contents"), (0, "Chapter 9"), (1, "Chapter 1"), (1, "The Road")],
     "Chapter 1 The Road"),
])
def test_titolo_del_gruppo(parts, expected):
    assert P._heading_group_title(parts) == expected


def test_segnalibri_fatti_di_paragrafi_ignorati(tmp_path):
    toc = []
    for n, (heads, body) in enumerate(CHAPTERS, 1):
        toc += [[1, heads[0], n], [1, " ".join(body[:4]), n], [1, " ".join(body[4:9]), n],
                [1, " ".join(body[9:]), n]]
    chapters = P.parse_pdf(_pdf(tmp_path / "b.pdf", CHAPTERS, toc)).chapters
    assert [c.title for c in chapters] == [heads[0] for heads, _ in CHAPTERS]


def test_titoli_descrittivi_lunghi_restano_capitoli():
    title = ("Chapter VIII. Of the good fortune which the valiant Don Quixote had in the "
             "terrible and undreamt-of adventure of the windmills, with other occurrences "
             "worthy to be fitly recorded")
    assert len(title) > P._PROSE_TITLE_MIN_CHARS
    assert not P._outline_is_prose([(1, title, n) for n in range(20)])
    assert not P._outline_is_prose([])
