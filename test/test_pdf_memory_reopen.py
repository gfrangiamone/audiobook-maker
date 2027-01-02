"""Un PDF di migliaia di pagine non si tiene tutto in memoria.

MuPDF libera quello che ha letto di una pagina solo alla chiusura del documento:
due libri da 3.376 e 6.949 pagine hanno esaurito la RAM e bloccato il server
(02/01/2027). Il parser riapre il documento ogni `_PDF_REOPEN_EVERY_PAGES`
pagine, e il libro che ne esce e' lo stesso. PDF sintetico, niente file cliente.
"""
import fitz
import pytest

import pdf_to_tts as P

PAGES, CHAPTER_PAGES = 30, 6


@pytest.fixture(params=[True, False], ids=["con segnalibri", "senza segnalibri"])
def book(tmp_path, request):
    doc = fitz.open()
    for p in range(PAGES):
        page = doc.new_page()
        if p % CHAPTER_PAGES == 0:
            page.insert_text((72, 100), f"Chapter {p // CHAPTER_PAGES + 1}", fontsize=20)
        for k in range(12):
            page.insert_text((72, 165 + 18 * k), f"Page {p} line {k}: the river ran past the old bridge "
                                                 "and nobody spoke of it.", fontsize=11)
    if request.param:
        doc.set_toc([[1, f"Chapter {c + 1}", c * CHAPTER_PAGES + 1] for c in range(PAGES // CHAPTER_PAGES)])
    path = tmp_path / "b.pdf"
    doc.save(path)
    doc.close()
    return str(path)


def _chapters(path):
    return [(c.title, c.text) for c in P.parse_pdf(path).chapters]


def test_same_book_when_reopened(book, monkeypatch):
    whole = _chapters(book)
    assert len(whole) == PAGES // CHAPTER_PAGES
    monkeypatch.setattr(P, "_PDF_REOPEN_EVERY_PAGES", 1)
    assert _chapters(book) == whole


def test_no_document_reads_more_pages_than_the_limit(book, monkeypatch):
    loads, real_open = [], fitz.open

    class Counting:
        def __init__(self, path):
            self._doc = real_open(path)
            loads.append(0)

        def __len__(self):
            return len(self._doc)

        def __getitem__(self, i):
            loads[-1] += 1
            return self._doc[i]

        def __getattr__(self, name):
            return getattr(self._doc, name)

    monkeypatch.setattr(P.fitz, "open", Counting)
    monkeypatch.setattr(P, "_PDF_REOPEN_EVERY_PAGES", 7)
    _chapters(book)
    assert sum(loads) > PAGES and max(loads) <= 7
