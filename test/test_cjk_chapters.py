"""Capitoli e conteggi nelle scritture senza spazi (30/12/2026).

`is_content_chapter` contava le parole separate da spazi: un EPUB giapponese
con 20 paragrafi per capitolo dava zero capitoli, e nel wizard un libro di
2.000 caratteri mostrava 66 «parole». Contando i caratteri i capitoli tornano,
e con loro devono restare fuori indici e colophon, che prima cadevano per la
stessa soglia sbagliata."""
import io
import zipfile

import fitz
import pytest

import book_model
import epub_to_tts
import pdf_to_tts
from book_model import BookInfo, Chapter

_CONTAINER = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""

JA = "その朝、駅のホームには誰もいなかった。私は古い鞄を抱えて、遠くの山を見ていた。"
ZH = "那天早上，车站的月台上一个人也没有。我抱着旧皮箱，望着远处的山。"
KO = "그날 아침 역에는 아무도 없었다. 나는 낡은 가방을 안고 먼 산을 바라보았다."
JA_INDEX = "\n".join(f"第{n}章　{t}" for n, t in zip(
    "一二三四五六七八九十", ["旅立ち", "森の中の古い家", "再会", "海へ", "手紙", "雪の夜", "約束", "父の時計", "別れ", "帰郷"]))
JA_INDEX = "目次\n" + JA_INDEX + "\n第十一章　春の終わりに見たもの\n第十二章　それから"
JA_COLOPHON = ("海辺の家\n二〇二〇年四月一日　初版発行\n著者　山田太郎\n発行者　鈴木一郎\n発行所　株式会社架空書房\n"
               "東京都千代田区架空町一丁目二番三号\n電話　〇三（〇〇〇〇）〇〇〇〇\n印刷所　架空印刷株式会社\n"
               "本書の無断転載を禁じます。落丁・乱丁本はお取り替えいたします。")
ZH_COLOPHON = ("海边的家\n作者：张三\n责任编辑：李四\n出版发行：虚构出版社\n地址：北京市虚构路一号\n"
               "印刷：虚构印刷厂\n开本：三十二开\n字数：二十万字\n版次：二〇二〇年四月第一版\n"
               "版权所有，侵权必究。如有印装质量问题，请与本社联系调换，联系电话见封底，谢谢各位读者的支持与理解。")
KO_COLOPHON = ("바닷가의 집\n초판 1쇄 발행 2020년 4월 1일\n지은이 홍길동\n펴낸이 김철수\n펴낸곳 가상 출판사\n"
               "출판등록 2020년 1월 1일 제2020-000001호\n주소 서울특별시 가상구 가상로 1\n전화 02-000-0000\n"
               "이 책의 무단 전재와 복제를 금합니다. 잘못된 책은 구입하신 서점에서 바꾸어 드립니다. 값은 뒤표지에 있습니다.")


def _epub(path, lang, sections):
    n = range(len(sections))
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", _CONTAINER)
        z.writestr("OPS/content.opf",
                   '<?xml version="1.0" encoding="UTF-8"?>'
                   '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
                   '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">x</dc:identifier>'
                   f"<dc:title>T</dc:title><dc:language>{lang}</dc:language></metadata><manifest>"
                   + "".join(f'<item id="s{i}" href="s{i}.xhtml" media-type="application/xhtml+xml"/>' for i in n)
                   + "</manifest><spine>" + "".join(f'<itemref idref="s{i}"/>' for i in n) + "</spine></package>")
        for i, (title, paragraphs) in enumerate(sections):
            head = f"<h1>{title}</h1>" if title else ""
            z.writestr(f"OPS/s{i}.xhtml",
                       '<?xml version="1.0" encoding="UTF-8"?><html xmlns="http://www.w3.org/1999/xhtml">'
                       f"<head><title>{title}</title></head><body>{head}"
                       + "".join(f"<p>{p}</p>" for p in paragraphs) + "</body></html>")
    return str(path)


@pytest.mark.parametrize("lang, prose, index, colophon, ch", [
    ("ja", JA, JA_INDEX, JA_COLOPHON, "第{}章"), ("zh", ZH, "目录\n第一章　出发\n第二章　海边", ZH_COLOPHON, "第{}章"),
    ("ko", KO, "차례\n제1장 출발\n제2장 바닷가", KO_COLOPHON, "제{}장"),
], ids=["ja", "zh", "ko"])
def test_chapters_are_kept_and_front_and_back_matter_is_not(tmp_path, lang, prose, index, colophon, ch):
    info = epub_to_tts.parse_epub(_epub(tmp_path / "b.epub", lang, [
        (index.split("\n")[0], index.split("\n")[1:]),
        *[(ch.format(n), [prose] * 20) for n in range(1, 6)],
        ("", colophon.split("\n"))]))
    assert [c.title for c in info.chapters] == [ch.format(n) for n in range(1, 6)]


def test_prose_of_short_lines_is_not_an_index():
    # Quindici caratteri giapponesi sono una frase intera, non una voce d'indice.
    dialogue = ["「行くのか」", "「ああ」", "彼は頷いた。", "雨が降っていた。", "「また来る」", "「うん」",
                "私は手を振った。", "汽車が動いた。", "煙が流れた。", "もう見えない。", "「さようなら」", "声は消えた。",
                "駅は静かだ。", "私は歩いた。", "家は遠い。", "空は暗い。"]
    assert epub_to_tts.is_content_chapter("\n".join(dialogue), "第三章")
    korean = ["“가는 거야?”", "“응.”", "그는 고개를 끄덕였다.", "비가 내리고 있었다.", "“또 올게.”", "나는 손을 흔들었다.",
              "기차가 움직였다.", "연기가 흘러갔다.", "이제 보이지 않았다.", "“잘 가.”", "목소리가 사라졌다.", "역은 조용했다.",
              "나는 천천히 걸었다.", "집은 멀었다.", "하늘은 어두웠다."]
    assert epub_to_tts.is_content_chapter("\n".join(korean), "제3장")
    poem = ["古い駅の時計が止まり", "遠い海の音が聞こえて", "白い鳥が一羽だけ", "朝の光を運んでくる", "私はまだ眠ったままで",
            "窓の外の雪を思う", "手紙はもう届かない", "それでも春は来るだろう", "川のほとりの小さな家", "灯りはひとつ残された",
            "名前を呼ぶ声がして", "ふりむけば風だけが"]
    assert epub_to_tts.is_content_chapter("\n".join(poem), "駅")


def test_index_and_colophon_without_a_title():
    f = epub_to_tts.is_content_chapter
    body = JA_INDEX.split("\n", 1)[1]
    assert not f(body, "") and not f(body.replace("第", "").replace("章", ""), "")
    assert not f("\n".join(f"제{n}장 바닷가의 작은 마을" for n in range(1, 15)), "")
    for colophon in (JA_COLOPHON, ZH_COLOPHON, KO_COLOPHON):
        assert not f(colophon, "") and not f(colophon, "", lenient=False)


def test_inline_index_of_a_single_file_book(tmp_path):
    """Libro in un file solo con l'indice in testa: i capitoli si riconoscono dai
    titoli, l'indice non si legge e la prosa che lo segue resta tutta."""
    prose = ["雨が降っていた。", "「行くのか」と父が言った。", JA, "え？", "第一章で述べたように、駅は遠い。"]
    body = ["目次", "第一章　旅立ち", "第二章　海へ", "第三章　帰郷"]
    for title in ("第一章", "第二章", "第三章"):
        body += [title, *prose, *[JA] * 5]
    info = epub_to_tts.parse_epub(_epub(tmp_path / "one.epub", "ja", [("駅", body)]))
    assert [c.title for c in info.chapters] == ["第一章", "第二章", "第三章"]
    for c in info.chapters:
        assert all(p in c.text for p in prose), c.text
        assert "旅立ち" not in c.text and "海へ" not in c.text


def test_lines_of_two_characters_are_read():
    f = lambda t: [line for line in epub_to_tts.clean_text_for_tts(t).split("\n") if line]
    assert f("序章\n\n夜が来た。\n\n雨。\n\nえ？\n\n。\n\n朝になった。") == ["序章", "夜が来た。", "雨。", "え？", "朝になった。"]
    assert f("서장\n\n비가 왔다.") == ["서장", "비가 왔다."]
    assert f("Prima riga.\n\nab\n\nxy\n\nUltima riga.") == ["Prima riga.", "Ultima riga."]


def test_apparatus_titles():
    for t in ("目次", "もくじ", "奥付", "索引", "参考文献", "目录", "目錄", "版权页", "版權頁", "版权信息", "封面",
              "목차", "차례", "판권", "판권지", "찾아보기", "참고문헌", "저작권"):
        assert book_model.title_is_non_content(t), t
    for t in ("第一章", "表紙の女", "あとがき", "차례가 왔다", "目次のない本", "索引カードの謎", "封面女郎", "작가의 말",
              "제3장 저작권 전쟁", "第一章　索引"):
        assert not book_model.title_is_non_content(t), t


def test_short_numbered_chapters_in_kanji():
    f = epub_to_tts.is_short_numbered_chapter
    assert f("三十六\n雨が降った。", "三十六", True) and f("第12章\n雨が降った。", "第12章", True)
    assert not f("奥付\n架空書房", "奥付", True) and not f("三十六", "三十六", True)


def test_count_words():
    f = book_model.count_words
    # Un termine giapponese o cinese vale in media due caratteri; la
    # punteggiatura non conta. A 150 parole al minuto sono 300 caratteri.
    assert f("吾輩は猫である。") == 4 and f("我从小就喜欢读书。") == 4
    assert f(JA * 60) == sum(c.isalnum() for c in JA) * 30
    assert f("ﾆｬｰﾆｬｰ") == 3
    assert f("新しいiPhone 15を買った。") == 6
    # Thai: niente spazi fra le parole, circa cinque caratteri l'una
    assert f("เขาเดินไปที่สถานีรถไฟในตอนเช้า") == 6
    # Con gli spazi nulla cambia, punteggiatura isolata compresa
    for t in ("Era una sera — tardi. Perché no?", "그날 아침 역에는 아무도 없었다.", "Утро. Туман в окне", "", "  "):
        assert f(t) == len(t.split()), t
    assert f("학교(學校)에서 만났다.") == 3


def test_text_unit_of_a_book():
    book = lambda *texts: BookInfo(chapters=[Chapter(i, "t", x) for i, x in enumerate(texts)]).recompute_totals()
    assert book(JA * 5, ZH).text_unit == "chars"
    for t in (KO, "Era una sera d'autunno.", "He wrote 猫 on the wall of the old house.", ""):
        assert book(t).text_unit == "words", t
    info = book(JA * 50)
    assert info.estimated_duration_minutes == pytest.approx(info.total_chars / 300, rel=0.15)


def test_pdf_uses_the_same_thresholds():
    assert not pdf_to_tts._is_too_short(JA * 4) and pdf_to_tts._is_too_short(JA)
    assert pdf_to_tts._is_too_short("parola " * 29) and not pdf_to_tts._is_too_short("parola " * 30)
    # Due rimandi di pagina in un capitolo lungo non ne fanno un indice
    body = JA * 30 + " Page 12 " + JA * 30 + " Page 48 "
    assert not pdf_to_tts._looks_like_toc_text(body)


def test_analyze_tells_the_wizard_what_to_count(tmp_path, monkeypatch):
    import audiobook_app
    monkeypatch.setattr(audiobook_app, "_llm_available", lambda: False)
    client = audiobook_app.app.test_client()

    def analyze(name, text):
        r = client.post("/api/analyze", data={"epub": (io.BytesIO(text.encode("utf-8")), name)},
                        content_type="multipart/form-data")
        assert r.status_code == 200, r.get_json()
        return r.get_json()

    ja = analyze("eki.txt", JA * 50)
    assert ja["text_unit"] == "chars" and ja["total_chars"] == len(JA) * 50
    assert analyze("eki.txt", JA * 50)["text_unit"] == "chars"          # lo stesso file di nuovo
    assert analyze("sera.txt", "Era una sera d'autunno. " * 50)["text_unit"] == "words"


# ── Libro in un file solo, senza indice: i capitoli dai soli titoli ──
# «제1장», «1장», «제1부», «第一話», «第1話» e «第一編» non erano marcatori: il
# libro restava un capitolo unico (30/12/2026).

ONE_FILE = [
    ("ko", KO, "제2장에서 말했듯이 역은 멀다", ["제1장", "제2장", "제3장"]),
    ("ko", KO, "2장의 사진을 꺼내 보았다", ["1장 출발", "2장 바닷가", "3장. 귀향"]),
    ("ko", KO, "제2부는 아직 쓰지 못했다", ["제1부 봄", "제2부 여름", "제3부 가을"]),
    ("ja", JA, "第二話で述べたように駅は遠い", ["第一話　旅立ち", "第二話　海へ", "第三話　帰郷"]),
    ("ja", JA, "第2話の終わりに見た海だった", ["第1話", "第2話", "第3話"]),
    ("ja", JA, "第二編から先は読んでいない", ["第一編　春", "第二編　夏", "第三編　秋"]),
]
ONE_FILE_IDS = ["ko-je-jang", "ko-jang", "ko-je-bu", "ja-wa", "ja-wa-cifre", "ja-hen"]


@pytest.mark.parametrize("lang, prose, mention, titles", ONE_FILE, ids=ONE_FILE_IDS)
def test_single_file_epub_without_index_is_split_by_titles(tmp_path, lang, prose, mention, titles):
    body = [p for t in titles for p in (t, *[prose] * 6, mention, prose)]
    info = epub_to_tts.parse_epub(_epub(tmp_path / "one.epub", lang, [("駅", body)]))
    assert [c.title for c in info.chapters] == titles
    assert all(mention in c.text for c in info.chapters)


def _pdf(path, lang, pages):
    """Un PDF con titoli e testo dello stesso corpo; `pages`: righe di ogni pagina."""
    doc = fitz.open()
    for lines in pages:
        page = doc.new_page()
        for k, line in enumerate(lines):
            page.insert_text((72, 90 + 18 * k), line, fontsize=11, fontname={"ko": "korea", "ja": "japan"}[lang])
    doc.save(path)
    doc.close()
    return str(path)


@pytest.mark.parametrize("lang, prose, mention, titles", ONE_FILE, ids=ONE_FILE_IDS)
def test_pdf_without_outline_is_split_by_titles(tmp_path, lang, prose, mention, titles):
    # La frase che nomina un capitolo va a capo: comincia una riga e non la chiude.
    pages = [[t, *[prose] * 8, mention, *[prose] * 3] for t in titles]
    info = pdf_to_tts.parse_pdf(_pdf(tmp_path / "b.pdf", lang, pages))
    assert [c.title for c in info.chapters] == titles
    assert all(mention in c.text for c in info.chapters)


def test_single_file_korean_book_with_an_inline_index(tmp_path):
    """Indice in testa coi titoli «1장 출발» e capitoli intitolati solo «1장»."""
    body = ["차례", "1장 출발", "2장 바닷가의 작은 마을", "3장 귀향"]
    for title in ("1장", "2장", "3장"):
        body += [title, *[KO] * 6]
    info = epub_to_tts.parse_epub(_epub(tmp_path / "one.epub", "ko", [("역", body)]))
    assert [c.title for c in info.chapters] == ["1장", "2장", "3장"]
    assert all("바닷가의 작은 마을" not in c.text for c in info.chapters)


@pytest.mark.parametrize("lang, titles", [
    ("ko", ["제1장 출발", "제2장 바닷가", "제3장 귀향", "제4장 겨울"]), ("ja", ["第一話", "第二話", "第三話", "第四話"]),
    ("ko", ["1장", "2장", "3장", "4장"])], ids=["ko", "ja", "ko-jang"])
def test_pdf_running_head_with_the_chapter_title_does_not_reopen_it(tmp_path, lang, titles):
    """Titolo del capitolo in cima a ogni pagina, sotto la fascia dell'8%: ogni
    pagina diventava un capitolo."""
    words = {"ko": "강산들물불꽃별달해비눈길집문책글말손발귀", "ja": "山川海空森町村橋道駅店寺家庭窓机本紙筆墨"}[lang]
    pages, n = [], 0
    for title in titles:
        for page in range(4):
            n += 1
            head = title if not page else f"{title}   {n}"
            prose = {"ko": KO, "ja": JA}[lang]
            pages.append([head, *[f"{words[(n * 3 + k) % 20]}{words[(n + k * 7) % 20]} {prose}" for k in range(12)]])
    info = pdf_to_tts.parse_pdf(_pdf(tmp_path / "b.pdf", lang, pages))
    assert [c.title for c in info.chapters] == titles
    assert all(c.text.count(titles[k]) == 0 for k, c in enumerate(info.chapters))


def test_repeated_title_is_a_running_head():
    f = pdf_to_tts._repeats_open_title
    title = [(3, "제1부 봄"), (4, "제1장"), (4, "출발")]
    assert f("제1장", title) and f("제1장 출발", title) and f("제1장  출발   15", title) and f("16 제1장", title)
    # Il capitolo e la parte che seguono aprono; il solo sottotitolo non e' un marcatore
    assert not f("제2장", title) and not f("제2부 여름", title) and not f("출발", title)
    assert not f("Chapter 2", [(1, "Chapter 1")]) and f("Chapter 1   2", [(1, "Chapter 1")])
    # Indice fuso col primo titolo: i capitoli dopo restano capitoli
    index = [(0, "第一話 旅立ち"), (0, "第二話 海へ"), (1, "第一話 旅立ち")]
    assert not f("第二話 海へ", index) and f("第一話 旅立ち", index)
    assert not f("The Sea", [(1, "The Sea")])
