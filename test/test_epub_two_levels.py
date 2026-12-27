"""Divisione in capitoli di un EPUB con l'indice su piu' livelli.

Il ciclo della Fondazione (7 romanzi > parti > scene "1", "2", 26/12/2026)
usciva in 458 capitoli, senza il nome dei romanzi nei titoli. Le scene col solo
numero stanno nella loro parte; le voci con un titolo o "Capitolo N" sono
capitoli a ogni livello. Il nome di ogni livello superiore apre il titolo del
suo primo capitolo, dove si vede e si legge una volta sola.
"""
import pytest
from ebooklib import epub

import epub_to_tts as E
from text_reflow import _title_already_in_text, spoken_title_prefix

_PARA = ("Il principe scese le scale del palazzo senza voltarsi, mentre la servitu' "
         "raccolta nel cortile commentava a bassa voce la lettura del testamento.")


def _write(path, tree, title="Il ciclo", author="Anna Bruni"):
    """`tree`: [(titolo, corpo, figlie)]; corpo None = pagina col solo titolo."""
    book = epub.EpubBook()
    book.set_identifier("two-levels")
    book.set_title(title)
    book.set_language("it")
    book.add_author(author)
    spine = []

    def add(nodes):
        toc = []
        for name, body, kids in nodes:
            it = epub.EpubHtml(title=name, file_name=f"f{len(spine)}.xhtml", lang="it")
            paras = "" if body is None else "".join(f"<p>{body} {_PARA}</p>" for _ in range(4))
            it.content = f"<html><body><h1>{name}</h1>{paras}</body></html>"
            book.add_item(it)
            spine.append(it)
            sub = add(kids)
            toc.append((epub.Link(it.file_name, name, it.file_name[:-6]), sub) if sub else it)
        return toc

    book.toc = add(tree)
    book.spine = spine
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    epub.write_epub(str(path), book)
    return E.parse_epub(str(path)).chapters


def _scene(*names):
    return [(n, f"Scena {n}.", []) for n in names]


def _spoken(ch):
    return spoken_title_prefix(ch, ch.text, "it") + ch.text


def test_scene_numerate_unite_nella_loro_parte(tmp_path):
    ch = _write(tmp_path / "a.epub", [
        ("PRELUDIO", None, [("Matematico", None, _scene("1", "2")), ("Fuga", None, _scene("3", "4"))]),
        ("ANNO ZERO", None, [("Parte prima. Eto", None, _scene("1", "2")),
                             ("Parte seconda. Cleon", None, _scene("1", "2"))])])
    assert [c.title for c in ch] == ["PRELUDIO – Matematico", "Fuga",
                                     "ANNO ZERO – Parte prima. Eto", "Parte seconda. Cleon"]
    assert [c.index for c in ch] == [1, 2, 3, 4]
    # Le scene restano tutte, in ordine, col loro numero.
    assert ch[1].text.startswith("3.\n\nScena 3.")
    assert ch[1].text.index("Scena 3.") < ch[1].text.index("4.\n\nScena 4.")
    assert all(c.char_count == len(c.text) for c in ch)


def test_primo_livello_letto_una_volta_sola(tmp_path):
    ch = _write(tmp_path / "a.epub", [
        ("Fondazione e impero", None, [("Prologo", "Crollava.", []), ("Il generale", None, _scene("1", "2"))]),
        ("Seconda Fondazione", None, [("Il Mulo", None, _scene("1", "2"))])])
    assert [c.title for c in ch] == ["Fondazione e impero – Prologo", "Il generale", "Seconda Fondazione – Il Mulo"]
    letto = "\n".join(map(_spoken, ch))
    assert letto.count("Fondazione e impero") == letto.count("Seconda Fondazione") == 1
    assert letto.count("Il generale") == letto.count("Il Mulo") == 1


def test_capitoli_con_titolo_al_terzo_livello_restano_separati(tmp_path):
    ch = _write(tmp_path / "a.epub", [
        ("Primo", None, [("Gaia", None, _scene("13. Via da Solaria", "14. Pianeta morto")),
                         ("Aurora", None, _scene("15. Muschio"))]),
        ("Secondo", None, [("Terra", None, _scene("16. Radioattiva"))])])
    assert [c.title for c in ch] == ["Primo – Gaia – 13. Via da Solaria", "14. Pianeta morto",
                                     "Aurora – 15. Muschio", "Secondo – Terra – 16. Radioattiva"]
    letto = "\n".join(map(_spoken, ch))
    assert all(letto.count(n) == 1 for n in ("Primo", "Gaia", "Aurora", "Secondo", "Terra"))


def test_capitolo_n_al_terzo_livello_resta_separato(tmp_path):
    # Zwei Staedte (pg58145): volume > libro > capitolo.
    ch = _write(tmp_path / "a.epub", [
        ("Volume primo", None, [("Libro primo", None, _scene("Capitolo 1", "Capitolo 2"))]),
        ("Volume secondo", None, [("Libro secondo", None, _scene("Capitolo 3", "Capitolo 4"))])])
    assert [c.title for c in ch] == ["Volume primo – Libro primo – Capitolo 1", "Capitolo 2",
                                     "Volume secondo – Libro secondo – Capitolo 3", "Capitolo 4"]


def test_scene_e_poi_un_capitolo_con_titolo(tmp_path):
    ch = _write(tmp_path / "a.epub", [
        ("Primo", None, [("Gaia", None, _scene("1", "2", "Interludio", "3"))]),
        ("Secondo", None, [("Terra", None, _scene("Avvio", "1", "2"))])])
    assert [c.title for c in ch] == ["Primo – Gaia", "Interludio", "3", "Secondo – Terra – Avvio", "1", "2"]
    assert "Scena 2." in ch[0].text and "Scena 3." not in ch[0].text


def test_livello_superiore_non_si_ripete_dopo_una_parte(tmp_path):
    ch = _write(tmp_path / "a.epub", [
        ("Primo", None, [("Prologo", "Crollava.", []), ("Gaia", None, _scene("Alba", "Notte")),
                         ("Congedo", "Tornarono.", [])]),
        ("Secondo", None, [("Gaia", None, _scene("Giorno"))])])
    assert [c.title for c in ch] == ["Primo – Prologo", "Gaia – Alba", "Notte", "Congedo", "Secondo – Gaia – Giorno"]


def test_titolo_gia_nel_testo_con_due_livelli_sopra():
    # Il titolo non si puo' togliere dal testo: i livelli gli vanno davanti e
    # il titolo composto non si legge una seconda volta.
    ch = E.Chapter(1, "Risotto e tartufi", "CAPITOLO I.\n\nRisotto e tartufi.\n\nSoffiava.", source_file="a.x")
    E._name_parts([ch], {"a.x": "Parte prima"}, None, (), ("", ""), {1: (("Volume primo",), False)})
    assert ch.title == "Volume primo – Parte prima – Risotto e tartufi"
    assert _spoken(ch).count("Volume primo") == _spoken(ch).count("Risotto e tartufi") == 1


def test_pagina_di_parte_accanto_ai_suoi_capitoli_non_resta_vuota():
    # Les Miserables (pg135): "BOOK FIRST" e' una voce accanto ai capitoli, non sopra.
    ch = E.Chapter(1, "BOOK FIRST. A JUST MAN", "BOOK FIRST. A JUST MAN", source_file="a.x")
    E._name_parts([ch], {"a.x": "VOLUME I. FANTINE"}, None)
    assert ch.title == "VOLUME I. FANTINE – BOOK FIRST. A JUST MAN"
    assert ch.char_count > 0
    assert _spoken(ch).count("VOLUME I") == _spoken(ch).count("BOOK FIRST") == 1


@pytest.mark.parametrize("titolo,scena", [
    ("1", True), ("XII.", True), ("— 3 —", True), ("1. Arcadia", False), ("Capitolo 1", False),
    ("Prologo", False), ("Mix", False), ("1984 e dopo", False)])
def test_scena_numerata(titolo, scena):
    assert E._is_numbered_scene(titolo) is scena


@pytest.mark.parametrize("titolo", ["Delitto e castigo", "Opere"])
def test_il_titolo_del_libro_non_e_un_livello(tmp_path, titolo):
    # "DELITTO E CASTIGO" > "PARTE PRIMA" > "I": i due livelli sono parte e capitolo.
    ch = _write(tmp_path / "a.epub", [("Delitto e castigo", None, [
        ("Parte prima", None, _scene("I", "II")), ("Parte seconda", None, _scene("I", "II"))])], title=titolo)
    assert [c.title for c in ch if len(c.text) > 100] == [
        "Parte prima – I", "Parte prima – II", "Parte seconda – I", "Parte seconda – II"]


def test_due_livelli_con_titoli_distinti(tmp_path):
    ch = _write(tmp_path / "a.epub", [("Parte prima", None, _scene("Risotto e tartufi", "Il gran passo")),
                                      ("Parte seconda", None, _scene("Pescatori"))])
    assert [c.title for c in ch] == ["Parte prima – Risotto e tartufi", "Il gran passo", "Parte seconda – Pescatori"]


def test_indice_piatto_invariato(tmp_path):
    ch = _write(tmp_path / "a.epub", _scene("Capitolo 1", "Capitolo 2", "Epilogo"))
    assert [c.title for c in ch] == ["Capitolo 1", "Capitolo 2", "Epilogo"]


def test_parte_con_testo_suo_resta_capitolo(tmp_path):
    ch = _write(tmp_path / "a.epub", [("Parte prima", "Premessa lunga.", _scene("Alba", "Notte")),
                                      ("Parte seconda", None, _scene("Giorno"))])
    assert [c.title for c in ch] == ["Parte prima", "Alba", "Notte", "Parte seconda – Giorno"]


def _node(num, title, branch):
    return E._TocNode(num, title, f"{num}.x", branch)


def test_epigrafe_della_pagina_di_parte_passa_al_primo_capitolo():
    part, one = _node(1, "Parte prima", True), _node(2, "Alba", False)
    paths = {"1.x": [("parte prima", (part,))], "2.x": [("alba", (part, one))]}
    ch = [E.Chapter(1, "Parte prima", "Parte prima\n\nAi miei figli.", source_file="1.x"),
          E.Chapter(2, "Alba", "Era presto.", source_file="2.x")]
    out, _ = E._merge_numbered_scenes(ch, paths)
    assert [c.title for c in out] == ["Alba"]
    assert "Ai miei figli." in out[0].text and out[0].text.endswith("Era presto.")


def test_voci_omonime_consecutive_non_si_saltano():
    # Also sprach Zarathustra (pg7205) ha due "8." di fila.
    entries = {"a.x": [("7", 7), ("8", 8), ("8", 9), ("10", 10)]}
    cursor = {}
    got = [E._toc_entry_of(E.Chapter(i, t, "x", source_file="a.x"), entries, cursor)
           for i, t in enumerate(["7.", "8.", "8.", "10."])]
    assert got == [7, 8, 9, 10]


def test_titolo_con_la_parte_gia_in_testa_al_testo():
    testo = "Parte prima.\n\nCAPITOLO I.\n\nRisotto e tartufi.\n\nSoffiava sul lago."
    assert _title_already_in_text("Parte prima – Risotto e tartufi", testo)
    assert not _title_already_in_text("Parte seconda – Risotto e tartufi", testo)
    assert not _title_already_in_text("Parte prima – Il gran passo", testo)


def test_titolo_in_testa_al_testo_tolto_col_numero_o_senza():
    assert E._drop_title_heading("Arcadia\n\nDarell scrisse.", "1. Arcadia") == "Darell scrisse."
    assert E._drop_title_heading("CAPITOLO I\nLa partenza\nEra giorno.", "Capitolo I La partenza") == "Era giorno."
    assert E._drop_title_heading("Arcadia scrisse.", "1. Arcadia") == "Arcadia scrisse."
    # Una riga di soli simboli non e' il titolo "1".
    assert E._drop_title_heading("***\n\nEra notte.", "1") == "***\n\nEra notte."


def test_capitoli_numerati_saliti_di_livello_tengono_la_parte():
    # Anna Karenina, pg13214: solo "I." sta sotto "EERSTE BOEK.".
    parents = {"a.x": "Libro primo", "b.x": "Libro secondo"}
    entries = {"a.x": [("i", "Libro primo"), ("ii", "")], "b.x": [("i", "Libro secondo"), ("ii", "")]}
    ch = [E.Chapter(i, t, "Testo.", source_file=f) for i, (t, f) in enumerate(
        [("I.", "a.x"), ("II.", "a.x"), ("I.", "b.x"), ("II.", "b.x")])]
    E._name_parts(ch, parents, entries)
    assert [c.title for c in ch] == ["Libro primo – I.", "Libro primo – II.", "Libro secondo – I.", "Libro secondo – II."]


def test_capitolo_di_primo_livello_non_eredita_la_parte_del_file():
    # Moby Dick usciva con "CHAPTER 108 ... – CHAPTER 104. The Fossil Whale.".
    ch = [E.Chapter(1, "Capitolo 104. La balena fossile", "Testo.", source_file="a.x")]
    E._name_parts(ch, {"a.x": "Capitolo 108. Achab"}, {"a.x": [("capitolo 104 la balena fossile", "")]})
    assert (ch[0].title, ch[0].text) == ("Capitolo 104. La balena fossile", "Testo.")


def test_frontespizio_ripetuto_non_prende_il_nome_della_parte():
    ch = [E.Chapter(1, "Il ciclo", "Romanzo", source_file="a.x"), E.Chapter(2, "Alba", "Era presto.", source_file="b.x")]
    E._name_parts(ch, {"a.x": "Parte prima", "b.x": "Parte prima"}, {}, (), ("Il ciclo", "Anna Bruni"))
    assert [c.title for c in ch] == ["Il ciclo", "Parte prima – Alba"]
