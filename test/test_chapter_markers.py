"""Rilevatore di suddivisioni per pattern testuale (`_line_is_chapter_marker`).

Necessario per i PDF in cui, dopo i primi capitoli, i titoli collassano alla
dimensione del corpo e non sono più distinguibili tipograficamente: l'unico
segnale rimasto è il testo del marcatore ("Chapter Four", "Capitolo III"…).
Deve riconoscere i marcatori multilingua su riga isolata SENZA scambiare per
titolo un inizio di frase di corpo.

Il rilevatore è condiviso: definito in epub_to_tts (`is_chapter_marker_line`)
e riesportato da pdf_to_tts (`_line_is_chapter_marker`).
"""
import pdf_to_tts as P
import epub_to_tts as E


def test_pdf_and_epub_share_same_detector():
    # pdf_to_tts riusa il rilevatore di epub_to_tts (nessuna divergenza).
    assert P._line_is_chapter_marker is E.is_chapter_marker_line


# ── Marcatori validi (multilingua, vari formati di numero) ──

def test_english_chapter_word_number():
    assert P._line_is_chapter_marker("Chapter Four") is True
    assert P._line_is_chapter_marker("Chapter Ten") is True
    assert P._line_is_chapter_marker("CHAPTER ONE") is True


def test_arabic_and_roman_numbers():
    assert P._line_is_chapter_marker("Chapter 4") is True
    assert P._line_is_chapter_marker("Part IV") is True
    assert P._line_is_chapter_marker("PART VI") is True


def test_multilingual_keywords():
    assert P._line_is_chapter_marker("Capitolo III") is True
    assert P._line_is_chapter_marker("Kapitel 5") is True
    assert P._line_is_chapter_marker("Chapitre 2") is True
    assert P._line_is_chapter_marker("Capítulo 7") is True


def test_portuguese_russian_hindi_keywords():
    # Copertura allineata alle lingue con prompt di ottimizzazione dedicato.
    assert P._line_is_chapter_marker("Livro II") is True          # pt
    assert P._line_is_chapter_marker("Глава 1") is True           # ru (arabo)
    assert P._line_is_chapter_marker("Глава первая") is True      # ru (ordinale)
    assert P._line_is_chapter_marker("Часть вторая") is True      # ru
    assert P._line_is_chapter_marker("अध्याय 1") is True          # hi (arabo)
    assert P._line_is_chapter_marker("अध्याय १") is True          # hi (devanagari)
    assert P._line_is_chapter_marker("भाग 2") is True             # hi


def test_portuguese_russian_hindi_standalone():
    assert P._line_is_chapter_marker("Introdução") is True        # pt
    assert P._line_is_chapter_marker("Prefácio") is True          # pt
    assert P._line_is_chapter_marker("Пролог") is True            # ru
    assert P._line_is_chapter_marker("Введение") is True          # ru
    assert P._line_is_chapter_marker("प्रस्तावना") is True         # hi
    assert P._line_is_chapter_marker("उपसंहार") is True           # hi


def test_russian_body_sentence_not_a_marker():
    # "Глава семьи собралась…" (la testa della famiglia) non è un capitolo.
    assert P._line_is_chapter_marker("Глава семьи собралась за столом") is False


def test_ordinals_and_word_order():
    # Ordinali a parola (non solo cifre) e ordine numero+keyword.
    assert P._line_is_chapter_marker("PARTE PRIMA") is True         # it ordinale
    assert P._line_is_chapter_marker("Capitolo terzo") is True      # it
    assert P._line_is_chapter_marker("Première partie") is True     # fr numero+keyword
    assert P._line_is_chapter_marker("Erstes Kapitel") is True      # de numero+keyword
    assert P._line_is_chapter_marker("Capítulo primero") is True    # es
    assert P._line_is_chapter_marker("अध्याय पहला") is True         # hi ordinale


def test_ordinal_body_sentence_not_a_marker():
    # "Parte prima di ogni cosa" (frase) non è un marcatore: prosegue minuscolo.
    assert P._line_is_chapter_marker("Parte prima di ogni cosa") is False
    assert P._line_is_chapter_marker("La sesta strada era deserta") is False


def test_standalone_markers():
    assert P._line_is_chapter_marker("Prologue") is True
    assert P._line_is_chapter_marker("Epilogo") is True
    assert P._line_is_chapter_marker("Introduzione") is True


def test_chinese_marker():
    assert P._line_is_chapter_marker("第1章") is True
    assert P._line_is_chapter_marker("第三章") is True


def test_marker_with_short_title_on_same_line():
    # Marcatore seguito da titolo breve sulla stessa riga.
    assert P._line_is_chapter_marker("Chapter Three - The Hidden Path") is True


# ── Falsi positivi da evitare: frasi di corpo che iniziano col keyword ──

def test_body_sentence_not_a_marker():
    # Frase di corpo lunga: niente numero subito dopo, o troppe parole.
    assert P._line_is_chapter_marker(
        "Chapter four introduced a concept that changed the whole industry"
    ) is False
    assert P._line_is_chapter_marker(
        "Part of the reason lies in the way portfolios are evaluated today"
    ) is False


def test_empty_and_plain_text():
    assert P._line_is_chapter_marker("") is False
    assert P._line_is_chapter_marker("Every portfolio answers a question.") is False


def test_keyword_without_number_is_not_marker():
    # "Chapter" da solo (senza numero) non è un marcatore riconosciuto.
    assert P._line_is_chapter_marker("Chapter") is False


# ── Giapponese, cinese e coreano (30/12/2026) ──

def test_korean_and_japanese_markers():
    for t in ("제1장", "제 1 장", "제12장 바닷가의 작은 마을", "제1장. 출발", "제2부: 여름", "제1장 (1)",
              "제3편 귀향", "제4권", "제2화 재회", "제5절", "1장", "12장 어린 시절", "3장. 귀향", "2부 여름", "7화 - 재회",
              "1장 이상한 나라", "2장 정도전", "1부 1장",
              "第一話", "第1話", "第１２話　海へ", "第二話「再会」", "第十一話：雪の夜", "第一編", "第二編　夏", "第三巻", "第四篇 秋",
              "第一章　旅立ち", "第三節", "第二部", "第一話旅立ち", "第2話ラストダンス",
              "第一章 出发", "第十二回 林冲", "第三卷", "第一集", "第二节 海边", "第一部分 起源", "第一编", "第一千章"):
        assert E.is_chapter_marker_line(t) is True, t


def test_korean_and_japanese_body_lines_are_not_markers():
    for t in (
            # particella attaccata al marcatore: la frase continua
            "제2장에서 말했듯이 역은 멀다", "제2장은 길었다", "제1부의 끝에서 그는", "제3장까지 읽고 나서", "제1장면", "제1부대가 도착했다",
            "第二話で述べたように駅は遠い", "第二章では駅の話をした", "第一編から読み始めて", "第三話まで見たけれど", "第2話の終わりに見た海",
            # frase chiusa
            "第二話、彼はついに海を見た。", "제2장 마지막 줄에서 그는 울었다.", "2장 마지막 줄을 읽었어요.",
            # parole che cominciano come un marcatore
            "第一部隊が丘を越えて", "第二回戦が始まると", "第一回目の手紙には", "第二話目を読みながら", "第二話以降は見ていない", "第三編隊が北へ", "第一集団は駅へ",
            "第二回合开始了", "第一章的内容很长", "第三节课开始了", "第一部队到了", "第一部分的内容",
            # nota di chiusura, non un titolo
            "第一話　了", "第一部　完", "제1부 완",
            # contatori coreani: fogli, copie, divisione
            "3장의 사진을 꺼냈다", "3장 정도가 남아 있어서", "10장 넘게 썼다고", "2장 이상을 써야 한다며", "1부 리그에서 뛰던", "1부터 10까지", "2화가 끝나고", "3장면", "3권 정도",
            "10장을 넘게 썼다", "1장씩 나누어 주며", "사진 3장", "2020년 1장"):
        assert E.is_chapter_marker_line(t) is False, t


def test_index_entries_share_the_marker_list():
    # Una sola lista: cio' che apre un capitolo e' anche una voce d'indice.
    for t in ("제1장", "제2부 여름", "1장 출발", "第一話　旅立ち", "第一編", "第三卷", "第一编", "第一部分 起源", "第一千章"):
        assert E.is_chapter_marker_line(t) and E._DENSE_ENTRY_RE.match(t), t
