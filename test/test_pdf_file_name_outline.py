"""PDF fatto di screenshot/foto con un segnalibro per pagina col nome del file.

Ticket 02/12/2026 ("Waiting on the Word"): 75 capitoli IMG_6508, IMG_7391...
e la voce leggeva il nome del file a ogni pagina. Quell'outline non e' un
indice: si ignora e si passa alle strategie successive.
"""
import fitz
import pytest

import pdf_to_tts as P

_PARA = ("Advent is a season of waiting and anticipation, in which the waiting "
         "itself is strangely rich and fulfilling, and the light we wait for is "
         "already shining a little in the darkness of the year. ")
_WORDS = ["Amber", "Birch", "Cedar", "Dawn", "Ember", "Fern", "Grove"]


def _pdf(path, titles):
    doc = fitz.open()
    toc = []
    for i, title in enumerate(titles, 1):
        page = doc.new_page()
        y = 72
        for k in range(6):
            page.insert_textbox(fitz.Rect(72, y, 520, y + 90), f"{_WORDS[i]} {_WORDS[k]}. " + _PARA,
                                fontsize=11)
            y += 100
        toc.append([1, title, i])
    doc.set_toc(toc)
    doc.save(path)
    doc.close()


@pytest.mark.parametrize("title", [
    "IMG_6508", "IMG_7391", "IMG-20241130-WA0003", "DSC01234", "PXL_20241201_101530123",
    "Screenshot 2024-12-01 at 10.15.30", "Screen Shot 2024-12-01 at 10.15.30 AM",
    "photo.jpg", "pagina 3.PNG", "IMG_0001.HEIC", "WhatsApp Image 2024-12-01 at 10.15.30",
    "Schermata 2024-12-01 alle 10.15.30",
])
def test_nomi_di_file_riconosciuti(title):
    assert P._FILE_NAME_TITLE_RE.match(title)


@pytest.mark.parametrize("title", [
    "Chapter 1", "Advent Sunday", "Image and Likeness", "Photographs of the Past",
    "Part II: The Scan", "Introduction", "1914", "December 1st",
])
def test_titoli_veri_non_toccati(title):
    assert not P._FILE_NAME_TITLE_RE.match(title)


def test_outline_di_nomi_file_ignorato(tmp_path):
    pdf = tmp_path / "screens.pdf"
    _pdf(str(pdf), [f"IMG_{6508 + i}" for i in range(6)])
    info = P.parse_pdf(str(pdf))
    assert info.chapters
    assert not any(c.title.upper().startswith("IMG_") for c in info.chapters)
    assert all("IMG_" not in c.text for c in info.chapters)
    # Nessun testo perso: tutte e sei le pagine ci sono.
    testo = " ".join(c.text for c in info.chapters)
    assert all(f"{_WORDS[i]} {_WORDS[1]}." in testo for i in range(1, 7))


def test_outline_vero_resta(tmp_path):
    pdf = tmp_path / "book.pdf"
    titoli = ["Advent Sunday", "The First Week", "The Second Week",
              "The Third Week", "Christmas Eve", "Epiphany"]
    _pdf(str(pdf), titoli)
    assert [c.title for c in P.parse_pdf(str(pdf)).chapters] == titoli


def test_qualche_immagine_in_un_outline_vero_non_lo_scarta():
    outline = [(1, "Chapter One", 0), (1, "IMG_1234", 1), (1, "Chapter Two", 2)]
    assert not P._outline_is_file_names(outline)
