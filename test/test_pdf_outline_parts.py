"""Outline a parti: Parte > Capitolo > paragrafo.

Ticket 21/12/2026 ("Potere e Responsabilita'"): 120 segnalibri su 4 livelli,
il parser prendeva solo il primo (Premessa + 3 Parti) e il libro usciva in 4
capitoli. Ora le parti con figli lasciano il posto ai capitoli; la pagina
titolo della parte apre il suo primo capitolo.
"""
import fitz

import pdf_to_tts as P


def _prose(tag, n=12):
    return [f"{tag}: la giustizia vive nel racconto e nella misura del giudizio, riga {k}."
            for k in range(n)]


def _pdf(path, pages, toc):
    """pages: lista di liste di righe (una pagina ciascuna); toc 1-based."""
    doc = fitz.open()
    for lines in pages:
        page = doc.new_page()
        y = 73
        for t in lines:
            page.insert_text((72, y), t, fontsize=11)
            y += 18
    doc.set_toc(toc)
    doc.save(path)
    doc.close()


def test_entries_scendono_dalle_parti_ai_capitoli():
    outline = [
        (1, "Indice", 0), (1, "Premessa", 1),
        (1, "Parte I Premesse", 2),
        (2, "Capitolo 1 Uno", 3), (3, "1. Sezione", 3), (3, "2. Sezione", 4),
        (2, "Capitolo 2 Due", 5),
        (1, "Parte II Autori", 6),
        (2, "Capitolo 1 Tre", 7), (3, "1. Sezione", 7),
    ]
    got = P._outline_chapter_entries(outline)
    assert got == [
        ("Indice", 0, False), ("Premessa", 1, False),
        ("Parte I Premesse", 2, True),
        ("Capitolo 1 Uno", 3, False), ("Capitolo 2 Due", 5, False),
        ("Parte II Autori", 6, True),
        ("Capitolo 1 Tre", 7, False),
    ]


def test_capitoli_con_sezioni_restano_capitoli():
    # Primo livello = capitoli (non parti): i paragrafi non diventano capitoli.
    outline = [(1, "Chapter One", 0), (2, "1.1 Intro", 0), (2, "1.2 More", 1),
               (1, "Chapter Two", 2), (2, "2.1 Intro", 2),
               (1, "Chapter Three", 3)]
    got = P._outline_chapter_entries(outline)
    assert [t for t, _, _ in got] == ["Chapter One", "Chapter Two", "Chapter Three"]


def test_parti_senza_figli_e_titoli_simili_non_scendono():
    assert P._outline_is_part("Parte I Premesse")
    assert P._outline_is_part("Prima parte")
    assert P._outline_is_part("Première partie")
    assert P._outline_is_part("Book Two")
    assert not P._outline_is_part("The Book of Job")
    assert not P._outline_is_part("Partenza")
    assert not P._outline_is_part("Capitolo 1")
    outline = [(1, "Part One", 0), (1, "Part Two", 1), (1, "Part Three", 2)]
    assert [ip for *_, ip in P._outline_chapter_entries(outline)] == [False] * 3


def test_libro_a_parti_esce_per_capitoli(tmp_path):
    pdf = tmp_path / "parti.pdf"
    pages = [
        ["Premessa"] + _prose("Premessa"),
        ["Parte prima", "Premesse"],
        ["Capitolo uno", "Considerazioni"] + _prose("Uno"),
        _prose("Uno bis"),
        ["Capitolo due", "Ambiguita"] + _prose("Due"),
        ["Parte seconda", "Autori"],
        ["Capitolo tre", "Odissea"] + _prose("Tre"),
    ]
    toc = [
        [1, "Premessa", 1],
        [1, "Parte I  Premesse", 2],
        [2, "Capitolo 1 Considerazioni", 3], [3, "1. Prima sezione", 3],
        [3, "2. Seconda sezione", 4],
        [2, "Capitolo 2 Ambiguita", 5],
        [1, "Parte II Autori", 6],
        [2, "Capitolo 1 * Odissea", 7],
    ]
    _pdf(str(pdf), pages, toc)
    info = P.parse_pdf(str(pdf))
    assert [c.title for c in info.chapters] == [
        "Premessa",
        "Parte I Premesse – Capitolo 1 Considerazioni",
        "Capitolo 2 Ambiguita",
        "Parte II Autori – Capitolo 1 Odissea",
    ]
    # La pagina titolo della parte si legge in testa al capitolo, una volta.
    first = info.chapters[1].text
    # (la prima riga di ogni pagina del PDF sintetico, stessa y, la prende il
    # filtro delle testatine: si guarda la seconda)
    assert first.startswith("Premesse")
    assert first.count("Premesse") == 1
    assert "Uno bis" in first  # le pagine delle sezioni restano nel capitolo


def test_parte_con_introduzione_resta_capitolo(tmp_path):
    pdf = tmp_path / "intro.pdf"
    pages = [
        ["Premessa"] + _prose("Premessa"),
        ["Parte prima"] + _prose("Introduzione della parte"),
        ["Capitolo 1"] + _prose("Uno"),
        ["Capitolo 2"] + _prose("Due"),
        ["Congedo"] + _prose("Congedo"),
    ]
    toc = [[1, "Premessa", 1], [1, "Parte prima", 2],
           [2, "Capitolo 1", 3], [2, "Capitolo 2", 4], [1, "Congedo", 5]]
    _pdf(str(pdf), pages, toc)
    info = P.parse_pdf(str(pdf))
    titles = [c.title for c in info.chapters]
    assert titles == ["Premessa", "Parte prima", "Capitolo 1", "Capitolo 2", "Congedo"]
