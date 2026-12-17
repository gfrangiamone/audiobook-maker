"""Tests per la normalizzazione del testo prima del TTS.

Due problemi osservati sui motori neurali (VoxCPM in italiano su tutti):

1. Il MAIUSCOLO dei titoli viene letto malissimo. Lo stesso testo in minuscolo
   viene letto correttamente -> `_normalize_shouting` porta le righe urlate a
   sentence case, preservando i numeri romani di numerazione.

2. Un titolo isolato senza punto finale si incolla al primo paragrafo, senza
   pausa. `_ensure_heading_pause` esisteva gia` ma era codice morto: in
   `_plan_chunks` girava DOPO `_strip_parenthetical`, che appiattiva tutti gli
   a-capo. Il riordino (e il flag `flatten`) la rimette in funzione.

Le due normalizzazioni sono sempre attive e valgono per tutti i motori, perche'
`_plan_chunks` e` il funnel unico di preparazione del testo.
"""
import shutil

import pytest

from tts_split import (
    _normalize_shouting,
    _strip_parenthetical,
    _ensure_heading_pause,
    _plan_chunks,
)


class _FakeCh:
    def __init__(self, index, title, text):
        self.index = index
        self.title = title
        self.text = text


class _FakeInfo:
    def __init__(self, chapters):
        self.chapters = chapters


def _joined(plan):
    return " ".join(b["text"] for b in plan)


# ── _normalize_shouting: righe interamente maiuscole ──

def test_shouted_line_becomes_sentence_case_keeping_accents():
    src = "L'AMORE E LA SUA DISINTEGRAZIONE NELLA SOCIETÀ OCCIDENTALE"
    assert _normalize_shouting(src) == (
        "L'amore e la sua disintegrazione nella società occidentale")


def test_shouted_line_recapitalizes_after_sentence_terminator():
    src = "IL VENTO SOFFIAVA. LA NOTTE ERA BUIA"
    assert _normalize_shouting(src) == "Il vento soffiava. La notte era buia"


def test_single_shouted_word_line_is_normalized():
    assert _normalize_shouting("PROLOGO") == "Prologo"


def test_lone_short_acronym_line_is_left_alone():
    # Una riga di una sola parola corta (<5 lettere) e` piu` probabilmente una
    # sigla che un titolo: non toccarla.
    assert _normalize_shouting("NATO") == "NATO"


def test_mixed_case_line_is_untouched():
    src = "Era una notte buia e tempestosa."
    assert _normalize_shouting(src) == src


def test_shouted_lines_normalized_independently():
    src = "PRIMA PARTE\n\nEra una notte buia.\n\nSECONDA PARTE"
    assert _normalize_shouting(src) == (
        "Prima parte\n\nEra una notte buia.\n\nSeconda parte")


# ── _normalize_shouting: numeri romani ──

def test_roman_numeral_after_numbering_keyword_stays_uppercase():
    assert _normalize_shouting("CAPITOLO XIV") == "Capitolo XIV"


def test_single_letter_roman_after_keyword_stays_uppercase():
    assert _normalize_shouting("PARTE V") == "Parte V"


def test_roman_alone_on_line_stays_uppercase():
    assert _normalize_shouting("XVIII") == "XVIII"


def test_short_roman_after_separator_at_line_end_stays_uppercase():
    # De stille kracht (catalogo, 08/11/2026): "Eerste hoofdstuk. – Ii."
    assert _normalize_shouting("EERSTE HOOFDSTUK. – II.") == "Eerste hoofdstuk. – II."
    assert _normalize_shouting("TWEEDE DEEL. VI") == "Tweede deel. VI"
    assert _normalize_shouting("HOOFDSTUK IV") == "Hoofdstuk IV"


def test_roman_opening_the_line_with_its_period_stays_uppercase():
    # Le Mystère de la chambre jaune (catalogo, 09/11/2026): "Xxvii. Joseph rouletabille"
    assert _normalize_shouting("XXVII. JOSEPH ROULETABILLE APPARAÎT") == "XXVII. Joseph rouletabille apparaît"
    assert _normalize_shouting("II. LE PÈRE ET LE FILS.") == "II. Le père et le fils."
    assert _normalize_shouting("VIII. LE JUGE INTERROGE Mademoiselle") == "VIII. Le juge interroge Mademoiselle"
    assert _normalize_shouting("DI QUESTO NON PARLO") == "Di questo non parlo"


def test_italian_words_that_look_roman_are_lowercased():
    # DI, MI, CI, VI, LI sono numeri romani validi: senza il vincolo di
    # contesto (keyword di numerazione, oppure ultimo token lungo >=3)
    # verrebbero preservati maiuscoli in mezzo alla frase.
    assert _normalize_shouting("STORIA DI UN UOMO") == "Storia di un uomo"
    assert _normalize_shouting("VIENI CON MI") == "Vieni con mi"


# ── _normalize_shouting: enfasi inline ──

def test_two_consecutive_shouted_words_inline_are_lowercased():
    src = "Era VERAMENTE MOLTO stanco."
    assert _normalize_shouting(src) == "Era veramente molto stanco."


def test_inline_run_at_line_start_keeps_initial_capital():
    src = "VERAMENTE MOLTO stanco, disse."
    assert _normalize_shouting(src) == "Veramente molto stanco, disse."


def test_isolated_acronym_inline_is_preserved():
    src = "La NASA ha confermato il lancio."
    assert _normalize_shouting(src) == src


def test_single_letter_word_does_not_break_inline_run():
    # «E» maiuscola in mezzo alla sequenza fa parte dell'urlato, non e` un
    # acronimo: da sola non apre una sequenza, ma non la deve spezzare.
    src = "Il giorno dopo, come SEMPRE E COMUNQUE, tornò."
    assert _normalize_shouting(src) == (
        "Il giorno dopo, come sempre e comunque, tornò.")


def test_lone_single_letter_capital_is_preserved():
    src = "Scrisse una A maiuscola sul foglio."
    assert _normalize_shouting(src) == src


def test_inline_run_with_trailing_punctuation():
    src = "Gridò: BASTA ADESSO, e uscì."
    assert _normalize_shouting(src) == "Gridò: basta adesso, e uscì."


# ── _strip_parenthetical: flag flatten ──

def test_strip_parenthetical_default_still_flattens_newlines():
    # Regressione: i chiamanti storici (preview UI) si aspettano una riga sola.
    out = _strip_parenthetical("Titolo\n\nCorpo   del testo")
    assert out == "Titolo Corpo del testo"


def test_strip_parenthetical_flatten_false_preserves_newlines():
    out = _strip_parenthetical("Titolo   qui\n\nCorpo   testo", flatten=False)
    assert out == "Titolo qui\n\nCorpo testo"


def test_strip_parenthetical_flatten_false_still_removes_parentheses():
    out = _strip_parenthetical("Alfa (tonda)\n\nBeta [quadra]", flatten=False)
    assert out == "Alfa\n\nBeta"


# ── _ensure_heading_pause ──

def test_ensure_heading_pause_adds_period_to_isolated_heading():
    src = "Titolo del capitolo\n\nEra una notte buia."
    assert _ensure_heading_pause(src) == (
        "Titolo del capitolo.\n\nEra una notte buia.")


def test_ensure_heading_pause_skips_wrapped_paragraph_line():
    # Riga breve preceduta da riga vuota ma SEGUITA da altro testo: e` l'inizio
    # di un paragrafo a capo fisso, non un heading. Un punto qui spezza la frase.
    src = "Era una notte buia\ne il vento soffiava forte."
    assert _ensure_heading_pause(src) == src


def test_ensure_heading_pause_handles_heading_as_last_line():
    src = "Era una notte buia.\n\nFine del capitolo"
    assert _ensure_heading_pause(src) == "Era una notte buia.\n\nFine del capitolo."


@pytest.mark.parametrize("riga", [
    "这是结尾。",      # 这是结尾。
    "真的吗？",            # 真的吗？
    "太好了！",            # 太好了！
    "如下：",                  # 如下：
    "終わり｡",            # 終わり｡ (mezza larghezza)
])
def test_ensure_heading_pause_no_latin_period_after_cjk_punctuation(riga):
    src = "正文。\n\n" + riga
    assert _ensure_heading_pause(src) == src


def test_ensure_heading_pause_still_closes_cjk_line_without_punctuation():
    assert _ensure_heading_pause("第一章") == "第一章."


def test_plan_chunks_does_not_double_punctuate_cjk_title():
    info = _FakeInfo([_FakeCh(0, "开始。", "正文。")])
    joined = _joined(_plan_chunks(info))
    assert "开始。." not in joined
    assert "开始。" in joined


# ── _plan_chunks: integrazione ──

def test_plan_chunks_normalizes_shouted_heading_and_adds_pause():
    # Il caso reale osservato: heading urlato dentro il corpo del capitolo,
    # senza punto finale, incollato al primo paragrafo.
    text = ("L'AMORE E LA SUA DISINTEGRAZIONE NELLA SOCIETÀ OCCIDENTALE\n\n"
            "Era una notte buia e tempestosa.")
    info = _FakeInfo([_FakeCh(0, "Capitolo 1", text)])
    joined = _joined(_plan_chunks(info))
    assert ("L'amore e la sua disintegrazione nella società occidentale."
            in joined)


def test_plan_chunks_normalizes_shouted_chapter_title():
    info = _FakeInfo([_FakeCh(0, "IL RITORNO DEL RE", "Corpo del capitolo.")])
    joined = _joined(_plan_chunks(info))
    assert "Il ritorno del re." in joined
    assert "IL RITORNO" not in joined


def test_plan_chunks_does_not_double_punctuate_title():
    info = _FakeInfo([_FakeCh(0, "Perché?", "Corpo del capitolo.")])
    joined = _joined(_plan_chunks(info))
    assert "Perché?." not in joined
    assert "Perché?" in joined


def test_plan_chunks_keeps_title_ending_with_period_unchanged():
    info = _FakeInfo([_FakeCh(0, "Capitolo 1.", "Corpo del capitolo.")])
    joined = _joined(_plan_chunks(info))
    assert "Capitolo 1.." not in joined


def test_plan_chunks_output_has_no_newlines():
    # Invariante storica: il testo consegnato al TTS resta su una riga sola.
    text = "PRIMA PARTE\n\nEra una notte buia."
    info = _FakeInfo([_FakeCh(0, "Cap", text)])
    for block in _plan_chunks(info):
        assert "\n" not in block["text"]


# ── parita' anteprima voce / generazione finale ──

@pytest.fixture
def preview_client(monkeypatch):
    monkeypatch.setenv("ABM_SPEECHIFY_API_KEY", "sk_test")
    import audiobook_app
    audiobook_app._invalidate_voices_cache()
    audiobook_app.app.config["TESTING"] = True
    return audiobook_app.app.test_client()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not in PATH")
def test_preview_audio_gets_same_normalization_as_generation(preview_client,
                                                             monkeypatch):
    """L'anteprima voce deve ricevere il testo normalizzato come la generazione.

    Senza parita' l'utente sceglie la voce su una clip che suona peggio
    dell'audiolibro che poi riceve — l'endpoint applica gia` lo stesso
    stripping delle parentesi proprio per questo motivo.
    """
    import audiobook_app
    import speechify_tts
    from epub_to_tts import BookInfo, Chapter

    seen = {}

    def _fake_synth(text, voice_id, output_path, emotion=None, rate="+0%", **kw):
        seen["text"] = text
        with open(output_path, "wb") as fp:
            fp.write(b"\x00\x00" * 4800)  # 0.1s @ 48kHz mono 16-bit
        return {"success": True, "bytes_written": 9600, "sample_rate": 48000,
                "channels": 1, "billable_chars": len(text),
                "voice_name": "harper_32"}

    monkeypatch.setattr(speechify_tts, "synthesize", _fake_synth)

    job_id = "norm-preview-1"
    preview_text = ("L'AMORE E LA SUA DISINTEGRAZIONE\n\n"
                    "Era una notte buia e tempestosa.")
    ch = Chapter(index=0, title="Cap0", text=preview_text)
    info = BookInfo(title="T", author="A", language="it", chapters=[ch],
                    total_words=ch.word_count, total_chars=ch.char_count,
                    estimated_duration_minutes=1.0)
    with audiobook_app._jobs_lock:
        audiobook_app.jobs[job_id] = {"info": info, "status": "analyzed",
                                      "preview_text": preview_text}
    # Pulizia anche in SETUP: l'endpoint serve la preview dalla cache su disco,
    # e su Windows il rmtree di teardown puo` fallire (send_file tiene aperto
    # l'handle). Senza questa il test riuserebbe l'MP3 della run precedente e
    # `synthesize` non verrebbe mai chiamata.
    shutil.rmtree(audiobook_app.UPLOAD_DIR / job_id, ignore_errors=True)
    try:
        r = preview_client.get(
            f"/api/preview_audio/{job_id}",
            query_string={"voice": "speechify:simba-3.5:harper_32",
                          "rate": "+0%"})
        assert r.status_code == 200, r.get_data(as_text=True)
    finally:
        with audiobook_app._jobs_lock:
            audiobook_app.jobs.pop(job_id, None)
        shutil.rmtree(audiobook_app.UPLOAD_DIR / job_id, ignore_errors=True)

    assert "L'amore e la sua disintegrazione." in seen["text"]
    assert "L'AMORE" not in seen["text"]


# --- Romani di numerazione in cifre arabe -----------------------------------
# 12/12/2026, «Tiempo de castigo»: la voce standard spagnola leggeva
# «Capítulo XXIX» come «capítulo seis» e «XXX» come «besos».

from text_reflow import (_roman_numbering_to_spoken, prepare_tts_text,
                         spoken_title_prefix, _title_already_in_text)


@pytest.mark.parametrize("src, atteso", [
    ("Capítulo XXIX", "Capítulo 29"),
    ("Capítulo XXX.", "Capítulo 30."),
    ("CAPÍTULO XXXI", "CAPÍTULO 31"),
    ("Capitolo XIV: il ritorno", "Capitolo 14: il ritorno"),
    ("Part IV", "Part 4"),
    ("Tweede deel. VI", "Tweede deel. 6"),
    ("Chapter XL —", "Chapter 40 —"),
    ("Cap. IX", "Cap. 9"),
])
def test_romani_di_numerazione_in_cifre(src, atteso):
    assert _roman_numbering_to_spoken(src) == atteso


@pytest.mark.parametrize("src", [
    "Parte DI un tutto",          # seguito da una parola: italiano, non 501
    "Chapter I am sure",          # pronome inglese
    "capitolo di,",               # minuscolo
    "Capítulo IIII.",             # forma non valida
    "Luis XIV.",                  # nessuna parola di numerazione
    "XXIX.",                      # romano isolato
])
def test_romani_lasciati_stare(src):
    assert _roman_numbering_to_spoken(src) == src


def test_prepare_tts_text_converte_il_titolo_urlato_nel_corpo():
    out = prepare_tts_text("CAPÍTULO XXX\n\nEra sábado por la mañana.")
    assert out.startswith("Capítulo 30.")


def test_titolo_parlato_in_cifre_e_dedup_col_testo_grezzo():
    ch = _FakeCh(31, "CAPÍTULO XXIX", "Labitzke y Hartleib esperaban.")
    assert spoken_title_prefix(ch, ch.text) == "Capítulo 29.\n\n"
    # Stima (testo grezzo, romano) e piano (testo preparato, cifre): stesso verdetto.
    assert _title_already_in_text("Capítulo XXIX", "CAPÍTULO XXIX\n\nTexto.")
    assert _title_already_in_text("Capítulo XXIX", "Capítulo 29.\n\nTexto.")


# --- Romani dei titoli come ordinali nella lingua del libro ----------------

from text_reflow import _leading_roman_to_arabic


@pytest.mark.parametrize("src, lang, atteso", [
    ("Capitolo IV", "it", "Capitolo quarto"),
    ("Parte II.", "it", "Parte seconda."),
    ("Libro II:", "it-IT", "Libro secondo:"),
    ("Scena I", "ita", "Scena prima"),
    ("Capitolo XX", "it", "Capitolo ventesimo"),
    ("Capitolo XXI", "it", "Capitolo 21"),            # oltre il 20: cifre
    ("Capítulo IV", "es", "Capítulo cuarto"),
    ("Parte III", "es", "Parte tercera"),
    ("Capítulo XI", "es", "Capítulo 11"),             # oltre il 10: cardinale
    ("Parte II", "pt-BR", "Parte segunda"),
    ("Livro III", "pt", "Livro terceiro"),
    ("Chapter IV", "en", "Chapter 4"),                # inglese: cardinale
    ("Chapitre II", "fr", "Chapitre 2"),
    ("Kapitel II", "de", "Kapitel 2"),
    ("Chapter IV", "it", "Chapter 4"),                # parola di un'altra lingua
    ("Capítulo IV", "it", "Capítulo 4"),
    ("Capitolo IV", None, "Capitolo 4"),              # lingua ignota
    ("Rozdział III.", "pl", "Rozdział 3."),
])
def test_romani_di_numerazione_ordinali(src, lang, atteso):
    assert _roman_numbering_to_spoken(src, lang) == atteso


@pytest.mark.parametrize("src, atteso", [
    ("XXXI\n\nEra sabato.", "31\n\nEra sabato."),
    ("XXVII. Joseph Rouletabille", "27. Joseph Rouletabille"),
    ("IV — Il ritorno", "4 — Il ritorno"),
    ("  IX:\nTesto", "  9:\nTesto"),
    ("XL", "40"),
])
def test_romano_isolato_in_testa(src, atteso):
    assert _leading_roman_to_arabic(src) == atteso


@pytest.mark.parametrize("src", [
    "I was born in York.",
    "I—no, I said.",
    "I'm here.",
    "VI erano molti.",
    "Era il secolo XIX.",       # non in testa
    "MIX\n\nTesto.",            # oltre la soglia: parola o sigla
    "IIII\n\nTesto.",           # forma non valida
    "Il capitolo.",
])
def test_romano_isolato_lasciato_stare(src):
    assert _leading_roman_to_arabic(src) == src


def test_prepare_tts_text_ordinale_e_romano_isolato():
    assert prepare_tts_text("CAPITOLO IV\n\nEra sera.", lang="it").startswith(
        "Capitolo quarto.")
    assert prepare_tts_text("XXXI\n\nEra sera.", lang="it").startswith("31. Era sera.")
    # In mezzo al testo il romano isolato resta.
    assert "secolo XIX" in prepare_tts_text("Era sera.\n\nNel secolo XIX.", lang="it")


def test_titolo_parlato_ordinale_e_dedup():
    ch = _FakeCh(4, "Parte II", "Era sera.")
    assert spoken_title_prefix(ch, ch.text, "it") == "Parte seconda.\n\n"
    assert spoken_title_prefix(ch, ch.text) == "Parte 2.\n\n"
    ch = _FakeCh(4, "XXVII. Joseph Rouletabille", "Era sera.")
    assert spoken_title_prefix(ch, ch.text, "fr") == "27. Joseph Rouletabille.\n\n"
    # Testo preparato (ordinale) e titolo grezzo (romano): titolo gia' letto.
    ch = _FakeCh(4, "Parte II: il ritorno", "PARTE II: IL RITORNO\n\nEra sera.")
    clean = prepare_tts_text(ch.text, lang="it")
    assert clean.startswith("Parte seconda: il ritorno")
    assert spoken_title_prefix(ch, clean, "it") == ""
    assert _title_already_in_text("Parte II: il ritorno", "Parte seconda: il ritorno. Era")


def test_piano_usa_la_lingua_del_libro():
    from tts_split import _plan_chunks
    info = _FakeInfo([_FakeCh(0, "Capitolo III", "Era sera.")])
    info.language = "it"
    assert _joined(_plan_chunks(info)).startswith("Capitolo terzo.")
    info.language = "en"
    assert _joined(_plan_chunks(info)).startswith("Capitolo 3.")
