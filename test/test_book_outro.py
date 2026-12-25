"""Frase di chiusura letta in coda a ogni audiolibro (book_outro)."""
import os

import pytest

import book_outro
import generation_engine
import i18n
from book_model import BookInfo, Chapter
from test.test_failed_chunk_retry import _setup


@pytest.fixture
def acceso(monkeypatch):
    monkeypatch.setenv("ABM_BOOK_OUTRO_ENABLE", "1")


def test_testi_del_json_in_tutte_le_lingue_dell_inserto():
    testi = i18n.load("book_outro")
    assert set(testi) == set(i18n.load("free_intro"))
    for lang, e in testi.items():
        assert "{title}" in e["with_author"] and "{author}" in e["with_author"], lang
        assert "{title}" in e["no_author"] and "{author}" not in e["no_author"], lang
        assert "audiobook maker" in e["with_author"] and "audiobook maker" in e["no_author"], lang


def test_testo_italiano():
    assert book_outro.text("it-IT", "I promessi sposi", "Alessandro Manzoni") == (
        "Hai ascoltato I promessi sposi di Alessandro Manzoni, generato con audiobook "
        "maker punto com. Visita il nostro sito per generare i tuoi audiolibri preferiti.")


def test_grafie_per_motore_presenti_nei_modelli():
    for lang, e in i18n.load("book_outro").items():
        for motore, grafie in (e.get("spoken") or {}).items():
            for scritto in grafie:
                assert scritto in e["with_author"] and scritto in e["no_author"], (lang, motore)


def test_edge_italiano_grafia_e_pausa_senza_toccare_il_titolo():
    titolo = "audiobook maker punto com. Guida"
    t = book_outro.text("it", titolo, "X", "edge")
    assert t.startswith(f"Hai ascoltato {titolo} di X, generato con òdio buk mèiker punto com.. Visita")
    for motore in ("gemini", "voxcpm", "fish", "speechify", "pocket", ""):
        assert "òdio" not in book_outro.text("it", "Emma", "X", motore)
    assert "audiobook maker dot com.. Visit" in book_outro.text("en", "Emma", "X", "edge")
    assert "audiobook maker dot com. Visit" in book_outro.text("en", "Emma", "X", "gemini")


# In queste lingue la frase prosegue dopo «com»: la pausa c'e' gia' a fine frase.
_SENZA_PUNTO_DOPO_COM = {"zh", "ja", "ko", "hi", "tr", "fi", "hu"}


def test_pausa_edge_dopo_com_in_tutte_le_lingue():
    for lang in i18n.load("book_outro"):
        normale, edge = (book_outro.text(lang, "Emma", "X", m) for m in ("", "edge"))
        assert ".." not in normale, lang
        assert (".. " in edge or " — เ" in edge) is (lang not in _SENZA_PUNTO_DOPO_COM), lang


@pytest.mark.parametrize("voce,atteso", [
    ("it-IT-ElsaNeural", "òdio buk mèiker punto com.. Visita"),
    ("it-IT-GiuseppeMultilingualNeural", "òdio buk mèiker punto com.. Visita"),
    ("gemini:flash38:Orus", "audiobook maker punto com. Visita"),
    ("en-US-JennyNeural", "audiobook maker dot com.. Visit"),
    ("fr-FR-DeniseNeural", "odio bouk mékeur point com.. Visitez"),
    ("es-MX-DaliaNeural", "ódiobuk méiker punto com.. Visita"),
    ("th-TH-PremwadeeNeural", "ดอทคอม — เยี่ยมชม"),
])
def test_la_preparazione_del_testo_conserva_grafia_e_pausa(acceso, voce, atteso):
    info = BookInfo(title="Emma", author="Jane Austen",
                    language="it" if ":" in voce else voce[:2],
                    chapters=[Chapter(1, "Uno", "a")])
    blocks = generation_engine._outro_blocks(
        "j", {}, info, voce, max_chars=2000,
        pre_split=generation_engine._pick_pre_split(voce),
        sentence_slack=generation_engine._pick_sentence_slack(voce))
    assert atteso in " ".join(b["text"] for b in blocks)


@pytest.mark.parametrize("autore", ["", "  ", "Sconosciuto", "Unknown", None])
def test_senza_autore(autore):
    assert book_outro.text("en", "Emma", autore).startswith("You have listened to Emma, generated")


def test_senza_titolo_o_lingua_niente_frase():
    assert book_outro.text("it", "Sconosciuto", "X") == ""
    assert book_outro.text("xx", "Titolo", "X") == ""


def test_titolo_lungo_tagliato_a_parola_e_graffe_innocue():
    t = book_outro.text("en", "parola " * 100, "{author}")
    assert "{author} " not in t.split(" by ")[0] and t.count("parola") < 40
    assert " by {author}, generated" in t


def test_capitolo_dopo_l_ultimo_nella_prima_lingua_con_testo(acceso):
    info = BookInfo(title="Emma", author="Jane Austen",
                    chapters=[Chapter(1, "Uno", "a"), Chapter(7, "Due", "b")])
    ch = book_outro.chapter(info, ["xx", "fr", "it"])
    assert ch.index == 8 and ch.synthetic_title and ch.title == book_outro.CHAPTER_TITLE
    assert ch.text.startswith("Vous avez écouté Emma, de Jane Austen")


def test_spenta_da_env(monkeypatch):
    monkeypatch.setenv("ABM_BOOK_OUTRO_ENABLE", "0")
    info = BookInfo(title="Emma", chapters=[Chapter(1, "Uno", "a")])
    assert book_outro.chapter(info, ["it"]) is None


def test_blocchi_del_piano_vero_senza_titolo_letto(acceso):
    info = BookInfo(title="Emma", author="Jane Austen", language="en",
                    chapters=[Chapter(1, "Uno", "a")])
    job = {}
    blocks = generation_engine._outro_blocks("j", job, info, "en-US-AvaNeural",
                                             max_chars=2000)
    assert len(blocks) == 1 and blocks[0]["chapter_index"] == 2
    assert blocks[0][book_outro.PLAN_KEY] is True
    assert blocks[0]["text"].startswith("You have listened to Emma by Jane Austen")
    assert book_outro.CHAPTER_TITLE not in blocks[0]["text"]
    assert job["book_outro"] == {"lang": "en", "chars": blocks[0]["chars"]}


# --- assemblaggio ----------------------------------------------------------

def _monta(monkeypatch, tmp_path):
    """Libro edge finto di 2 capitoli (test_failed_chunk_retry) con la frase:
    il piano finto da' un blocco per il capitolo della frase. Registra le
    parti di ogni concat e la voce di ogni chunk."""
    job, calls, _enc, info = _setup(monkeypatch, tmp_path, fail_times=0)
    piano_libro = generation_engine._plan_chunks

    def piano(info, max_chars, max_bytes=None, **kw):
        ch = info.chapters[0]
        if ch.title == book_outro.CHAPTER_TITLE:
            return [{"chapter_index": ch.index, "chapter_title": ch.title, "chunk_index": 0,
                     "chunks_in_chapter": 1, "text": ch.text, "chars": len(ch.text)}]
        return piano_libro(info, max_chars, max_bytes, **kw)
    monkeypatch.setattr(generation_engine, "_plan_chunks", piano)

    voci = {}
    chunk_vero = generation_engine.generate_chunk_mp3

    async def chunk(text, voice, rate, output_path, **kw):
        voci[text] = voice
        with open(output_path, "wb") as f:
            f.write(b"\x03" if text.startswith("You have") else b"\x01")
        return True
    assert chunk_vero is not chunk
    monkeypatch.setattr(generation_engine, "generate_chunk_mp3", chunk)

    concat = []

    def finto_concat(parts, out, **kw):
        concat.append((os.path.basename(out), [open(p, "rb").read(1) for p in parts]))
        open(out, "wb").write(b"\x01")
        return True
    monkeypatch.setattr(generation_engine, "_concatenate_mp3", finto_concat)
    return job, info, voci, concat


def _run(info, fmt, voce="en-US-AndrewMultilingualNeural"):
    try:
        generation_engine.run_generation("jr", info(), voce, "+0%",
                                         single_file=fmt in ("mp3", "m4b"), output_format=fmt)
    except Exception:
        pass


def test_m4b_frase_in_coda_all_ultimo_capitolo(acceso, monkeypatch, tmp_path):
    job, info, voci, concat = _monta(monkeypatch, tmp_path)
    visti = {}

    def finto_m4b(mp3, out, on_phase=None, status_out=None, chapters=None, **kw):
        visti["chapters"] = chapters
        open(out, "wb").write(b"\x01")
        return True
    monkeypatch.setattr(generation_engine, "_convert_mp3_to_m4b_monitored", finto_m4b)
    monkeypatch.setattr(generation_engine, "_prepare_m4b_cover_path", lambda *a, **k: None)
    _run(info, "m4b")

    frase = "You have listened to T by A, generated with audiobook maker dot com."
    testo = next(t for t in voci if t.startswith("You have"))
    assert testo.startswith(frase) and voci[testo] == "en-US-AndrewMultilingualNeural"
    # Libro: silenzio, 2 chunk, silenzio, 2 chunk; poi silenzio e frase.
    _out, parti = concat[-1]
    assert parti == [b"\x00", b"\x01", b"\x01", b"\x00", b"\x01", b"\x01", b"\x00", b"\x03"]
    capitoli = visti["chapters"]
    assert [c["title"] for c in capitoli] == ["Cap 1", "Cap 2"]
    assert capitoli[1]["end"] == 10 + 2000 + 10 + 2000 + 10 + 1000
    assert job["status"] == "done" and job["book_outro"]["lang"] == "en"


def test_zip_frase_nel_file_dell_ultimo_capitolo(acceso, monkeypatch, tmp_path):
    job, info, _voci, concat = _monta(monkeypatch, tmp_path)
    _run(info, "zip")

    capitoli = [(n, p) for n, p in concat if n[:4] in ("001_", "002_")]
    assert [n[:4] for n, _ in capitoli] == ["001_", "002_"]
    assert capitoli[0][1] == [b"\x00", b"\x01", b"\x01"]
    assert capitoli[1][1] == [b"\x00", b"\x01", b"\x01", b"\x00", b"\x03"]
    assert [os.path.basename(p)[:4] for p in job["output_files"]] == ["001_", "002_"]
    assert job["status"] == "done"


def test_spenta_il_libro_resta_com_era(monkeypatch, tmp_path):
    job, info, voci, concat = _monta(monkeypatch, tmp_path)
    _run(info, "mp3")
    assert concat[-1][1] == [b"\x00", b"\x01", b"\x01", b"\x00", b"\x01", b"\x01"]
    assert "book_outro" not in job and not any(t.startswith("You have") for t in voci)


# --- solo libri generati quasi interi, fine compresa ----------------------

@pytest.mark.parametrize("scelti,totale,ultimo,atteso", [
    ([1], 1, 1, True), ([2, 3], 3, 3, True), ([2, 3, 4], 4, 4, True),
    ([1, 2], 3, 3, False),              # maggioranza ma senza la fine
    ([1, 2, 3], 5, 5, False),           # prima parte di un libro a pezzi
    ([4], 2, 2, False), ([2], 2, 2, False), ([3, 4], 4, 4, False),
    ([1], 0, 1, False), ([1, 2, 3], 2, 3, False), ([1], 1, None, False), (None, 4, 4, False),
])
def test_maggioranza_dei_capitoli_con_l_ultimo(scelti, totale, ultimo, atteso):
    assert book_outro.covers_book(scelti, totale, ultimo) is atteso


def test_forma_del_libro_intero():
    libro = BookInfo(chapters=[Chapter(i, "c", "t") for i in (0, 1, 4, 2)])
    assert book_outro.book_shape({"info": libro}) == (4, 4)
    chiavi = {book_outro.TOTAL_KEY: 9, book_outro.LAST_KEY: 12}
    assert book_outro.book_shape({"info": libro, **chiavi}) == (9, 12)
    # Presenti ma ignote: non ricadono su info (nel recovery e' gia' la selezione).
    assert book_outro.book_shape({"info": libro, book_outro.TOTAL_KEY: 0,
                                  book_outro.LAST_KEY: None}) == (0, None)
    assert book_outro.book_shape({"info": libro, book_outro.TOTAL_KEY: 9}) == (0, None)
    assert book_outro.book_shape({}) == (0, None)


def _libro_di(indici):
    class _Libro:
        chapters = [Chapter(i, f"Cap {i}", "t") for i in indici]
    return _Libro()


# Il libro finto genera i capitoli 1 e 2.
@pytest.mark.parametrize("libro,messa", [
    ((1, 2), True), ((0, 1, 2), True), ((1, 2, 3), False), ((0, 1, 2, 3), False),
])
def test_frase_solo_con_maggioranza_e_fine(acceso, monkeypatch, tmp_path, libro, messa):
    job, info, voci, concat = _monta(monkeypatch, tmp_path)
    job["info"] = _libro_di(libro)
    _run(info, "mp3")
    assert (concat[-1][1][-1] == b"\x03") is messa
    assert ("book_outro" in job) is messa


def test_forma_ignota_niente_frase(acceso, monkeypatch, tmp_path):
    job, info, voci, concat = _monta(monkeypatch, tmp_path)
    job.update({book_outro.TOTAL_KEY: 0, book_outro.LAST_KEY: None})
    _run(info, "mp3")
    assert concat[-1][1] == [b"\x00", b"\x01", b"\x01", b"\x00", b"\x01", b"\x01"]


def test_il_descrittore_porta_la_forma_del_libro_intero():
    import audiobook_app
    job = {"info": _libro_di(range(1, 8)), "selected_chapters": [1]}
    d = audiobook_app._build_job_descriptor(job, "generate")
    assert (d[book_outro.TOTAL_KEY], d[book_outro.LAST_KEY]) == (7, 7)


@pytest.mark.parametrize("extra,atteso", [
    ({book_outro.TOTAL_KEY: 9, book_outro.LAST_KEY: 9}, (9, 9)),   # dal descrittore
    ({}, (3, 3)),                       # descrittore vecchio: file caricato ri-parsato
    ({"abm": True}, (0, None)),         # descrittore vecchio su .abm: ignota
])
def test_il_recovery_ricostruisce_la_forma_del_libro(tmp_path, monkeypatch, extra, atteso):
    import audiobook_app
    import recovery
    src = tmp_path / "book.epub"
    src.write_bytes(b"x")
    monkeypatch.setattr(audiobook_app, "_parse_book", lambda p: _libro_di((1, 2, 3)))
    monkeypatch.setattr(audiobook_app.threading, "Thread",
                        type("T", (), {"__init__": lambda s, *a, **k: None,
                                       "start": lambda s: None}))
    rec = {"id": "Jo", "phase": "generate", "voice": "it-IT-ElsaNeural",
           "input_path": str(src), "selected_chapters": [3]}
    if extra.pop("abm", False):
        rec["abm_path"] = str(src)
    rec.update(extra)
    try:
        recovery._reenqueue_orphan("Jo", rec)
        job = audiobook_app.jobs["Jo"]
        assert [c.index for c in job["info"].chapters] == [3]
        assert book_outro.book_shape(job) == atteso
    finally:
        audiobook_app.jobs.pop("Jo", None)


def test_capitoli_senza_indice_forma_ignota():
    class _C:
        pass
    assert book_outro.book_shape({"info": type("I", (), {"chapters": [_C()]})()}) == (0, None)


# --- libro dichiarato dalla richiesta (catalogo gratuito) ------------------

NOMI = {"title": "Anna Karenina", "author": "Lev Tolstoj"}


@pytest.fixture
def catalogo(acceso, monkeypatch):
    monkeypatch.setenv("ABM_BASE_URL", "http://localhost:5621")


def test_il_catalogo_dichiara_il_libro_senza_i_capitoli_in_fondo(catalogo, monkeypatch, tmp_path):
    """Colophon e note esclusi in fondo: la frase c'e' lo stesso, coi nomi
    della scheda e non quelli dell'EPUB."""
    job, info, voci, concat = _monta(monkeypatch, tmp_path)
    job["info"] = _libro_di((0, 1, 2, 3, 4))
    book_outro.declare(job, NOMI, [1, 2])
    _run(info, "mp3")
    assert concat[-1][1][-1] == b"\x03"
    assert any(t.startswith("You have listened to Anna Karenina by Lev Tolstoj, ") for t in voci)


def test_una_correzione_del_catalogo_non_la_legge(catalogo, monkeypatch, tmp_path):
    job, info, voci, concat = _monta(monkeypatch, tmp_path)
    job["info"] = _libro_di((1, 2))
    book_outro.declare(job, False, [1, 2])
    _run(info, "mp3")
    assert concat[-1][1][-1] == b"\x01" and "book_outro" not in job


def test_dichiarazione_assente_malformata_o_in_produzione(catalogo, monkeypatch):
    job = {}
    for value, scelti in ((None, [1]), ("si", [1]), (NOMI, None), (NOMI, ["x"])):
        book_outro.declare(job, value, scelti)
    assert job == {}
    monkeypatch.setenv("ABM_BASE_URL", "https://audiobook-maker.com")
    for value in (NOMI, False):
        book_outro.declare(job, value, [1])
    assert job == {}


def test_la_dichiarazione_passa_dal_descrittore_al_recovery(catalogo):
    import audiobook_app
    import recovery
    job = {"info": _libro_di(range(1, 8)), "selected_chapters": [1, 2]}
    book_outro.declare(job, NOMI, [1, 2])
    rec = audiobook_app._build_job_descriptor(job, "generate")
    ripreso = recovery._book_shape_for_job(rec, None, True)
    assert book_outro.book_shape(ripreso) == (2, 2) and ripreso[book_outro.NAMES_KEY] == NOMI
