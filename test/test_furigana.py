"""Furigana letti due volte (30/12/2026): con <ruby> il testo di <rt> si
accodava alla parola («猫ねこ»), e nei TXT di 青空文庫 si leggevano le letture
fra 《》, il segno ｜ e le note ［＃…］."""
import zipfile

import epub_to_tts
import plain_parsers

_CONTAINER = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""
_XHTML = ('<?xml version="1.0" encoding="UTF-8"?><html xmlns="http://www.w3.org/1999/xhtml" '
          'xmlns:epub="http://www.idpf.org/2007/ops"><head><title>x</title></head><body>{}</body></html>')

NEKO = "<ruby>猫<rp>（</rp><rt>ねこ</rt><rp>）</rp></ruby>"
BODY = "<p>" + f"ある朝、{NEKO}が庭にやって来て、縁側でのんびりと日なたぼっこをしていた。" * 6 + "</p>"


def _epub(path, pages, nav):
    items = "".join(f'<item id="s{i}" href="s{i}.xhtml" media-type="application/xhtml+xml"/>'
                    for i in range(len(pages)))
    spine = "".join(f'<itemref idref="s{i}"/>' for i in range(len(pages)))
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", _CONTAINER)
        z.writestr("OPS/content.opf",
                   '<?xml version="1.0" encoding="UTF-8"?>'
                   '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
                   '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">x</dc:identifier>'
                   '<dc:title>試し</dc:title><dc:language>ja</dc:language></metadata><manifest>'
                   '<item id="nav" href="nav.xhtml" properties="nav" media-type="application/xhtml+xml"/>'
                   f"{items}</manifest><spine>{spine}</spine></package>")
        z.writestr("OPS/nav.xhtml", _XHTML.format(f'<nav epub:type="toc"><ol>{nav}</ol></nav>'))
        for i, body in enumerate(pages):
            z.writestr(f"OPS/s{i}.xhtml", _XHTML.format(body))
    return str(path)


def test_ruby_keeps_only_the_base_text():
    read = lambda body: epub_to_tts.html_to_text(f"<html><body>{body}</body></html>").strip()
    assert read(f"<p>{NEKO}がいる。</p>") == "猫がいる。"
    assert read("<p><ruby><rb>東京</rb><rt>とうきょう</rt></ruby>へ行く。</p>") == "東京へ行く。"
    assert read("<p><ruby>漢<rt>かん</rt>字<rt>じ</rt></ruby>を書く。</p>") == "漢字を書く。"
    assert read("<p><ruby><rb>今</rb><rb>日</rb><rtc><rt>きょう</rt></rtc></ruby>は晴れ。</p>") == "今日は晴れ。"
    # Un titolo con le letture resta una parola sola
    assert read(f"<h2>第<ruby>一<rt>いち</rt></ruby>章　{NEKO}</h2>") == "第一章 猫"


def test_ruby_in_titles_and_in_the_toc(tmp_path):
    info = epub_to_tts.parse_epub(_epub(
        tmp_path / "r.epub",
        [f"<h1>{NEKO}の朝</h1>{BODY}", f"<h1>{NEKO}の夜</h1>{BODY}", f"<h1>{NEKO}の夢</h1>{BODY}"],
        # il secondo capitolo ha figli: ebooklib ne fa una Section, non un Link
        f'<li><a href="s0.xhtml">{NEKO}の朝</a></li>'
        f'<li><a href="s1.xhtml">{NEKO}の夜</a><ol><li><a href="s2.xhtml">{NEKO}の夢</a></li></ol></li>'))
    text = "".join(c.title + c.text for c in info.chapters)
    assert "猫が庭に" in text and "ねこ" not in text and "（" not in text
    assert [c.title.split()[-1] for c in info.chapters] == ["猫の朝", "猫の夜", "猫の夢"]


AOZORA = """こころ
夏目漱石

-------------------------------------------------------
【テキスト中に現れる記号について】

《》：ルビ
（例）私《わたくし》はその人を常に先生と呼んでいた

｜：ルビの付く文字列の始まりを特定する記号
（例）先生一人｜麦藁帽《むぎわらぼう》を

［＃］：入力者注　主に外字の説明や、傍点の位置の指定
（例）※［＃「さんずい＋（廣－广）」、第3水準1-87-13］
-------------------------------------------------------

［＃２字下げ］一［＃「一」は中見出し］

　私《わたくし》はその人を常に先生と呼んでいた。先生一人｜麦藁帽《むぎわらぼう》を被《かぶ》っていた。
　犬が※［＃「口＋它」、第3水準1-14-88］《ほ》える。髪を※［＃「てへん＋毟のへん」、12-下-3］《むし》る。
　※［＃始め二重山括弧、1-1-52］海※［＃終わり二重山括弧、1-1-53］と書いた［＃「※［＃「口＋它」、第3水準1-14-88］」に傍点］。
［＃改ページ］
底本：「こころ」集英社文庫"""


def _txt(tmp_path, text, enc="utf-8"):
    p = tmp_path / "kokoro.txt"
    p.write_bytes(text.encode(enc))
    return plain_parsers.parse_txt(str(p)).chapters[0].text


def test_aozora_markup_is_removed(tmp_path):
    for enc in ("utf-8", "cp932"):
        out = _txt(tmp_path, AOZORA, enc)
        assert "　私はその人を常に先生と呼んでいた。先生一人麦藁帽を被っていた。\n" in out
        # Il carattere fuori da JIS X 0208 torna dal codice della nota; se il
        # codice non c'e' vale la lettura, o la parola sparirebbe.
        assert "犬が咜える。" in out
        assert "髪をむしる。" in out
        assert "〈海〉と書いた。" in out
        assert not any(mark in out for mark in ("《", "》", "｜", "［＃", "※", "記号について", "-----"))
        assert out.startswith("こころ\n夏目漱石\n") and "\n一\n" in out and "底本：" in out


def test_ruby_marks_without_the_aozora_header(tmp_path):
    novel = "｜魔法使い《まほうつかい》は森《もり》へ行った。空《そら》が青い。彼は《禁書》を開いた。"
    novel += "鳥《とり》が鳴く。"
    assert _txt(tmp_path, novel) == "魔法使いは森へ行った。空が青い。彼は《禁書》を開いた。鳥が鳴く。"


def test_title_brackets_are_not_furigana(tmp_path):
    zh = "我读过《红楼梦》和《西游记》，也喜欢《三国演义》。"
    assert _txt(tmp_path, zh) == zh
    ja = "彼は《王》と《女王》と《ジョーカー》を並べた。｜は記号だ。一度だけ森《もり》と書く。"
    assert _txt(tmp_path, ja) == ja
