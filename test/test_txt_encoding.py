"""TXT non UTF-8 (02/11/2026): un libro russo in cp1251 letto come latin-1
diventava "Ãîâàðä Ô. Ëàâêðàôò" e la voce russa lo sintetizzava lettera per
lettera, 467 chunk "riusciti" e incomprensibili. La codifica dei TXT e dei
capitoli ABM si riconosce senza rompere i testi latini con qualche accento."""
import json
import zipfile

import pytest

import plain_parsers

decode = plain_parsers.decode_text_bytes

RU = "Говард Ф. Лавкрафт. Морок над Инсмутом. В то утро я проснулся рано, и в окне стоял туман. "
EL = "Ήταν μια φορά κι έναν καιρό ένας βασιλιάς που ζούσε σε ένα μεγάλο παλάτι. "
AR = "كان يا ما كان في قديم الزمان رجل يعيش في المدينة القديمة مع أولاده. "
PL = "Pociąg przyjechał na stację w Łodzi o świcie, a ludzie wysiadali powoli i cicho. "
IT = "Era una sera d'autunno e la città dormiva. Perché no? Più tardi andò via. "
FR = "Étendue nonchalamment sur son lit, elle rêvait à l'été et au château de sa grand-mère. "
ES = "¿Qué hora es? Mañana iremos al río con el niño, dijo la señora. "
DE = "„Wundern Sie sich jedoch nicht“, sagte er – über die Brücke gehen wir später. "


@pytest.mark.parametrize("text, enc", [
    (RU, "cp1251"), (RU, "koi8-r"), (EL, "cp1253"), (AR, "cp1256"),
])
def test_non_latin_codepages_are_recognised(text, enc):
    body = text * 30
    assert decode(body.encode(enc)) == body


@pytest.mark.parametrize("text, enc", [
    (IT, "latin-1"), (FR, "latin-1"), (ES, "latin-1"), (DE, "cp1252"), (PL, "cp1250"),
])
def test_latin_texts_keep_their_accents(text, enc):
    body = text * 30
    assert decode(body.encode(enc)) == body


def test_short_latin_text_is_not_taken_for_another_codepage():
    assert decode("Perché no? Andò via, città.".encode("latin-1")) == "Perché no? Andò via, città."
    # 0x81 non esiste in cp1252: latin-1 come ultimo ripiego
    assert decode(b"caf\xe9 \x81") == "caf\xe9 \x81"


def test_utf8_and_boms():
    assert decode(RU.encode("utf-8")) == RU
    assert decode(b"\xef\xbb\xbf" + IT.encode("utf-8")) == IT
    assert decode(RU.encode("utf-16")) == RU
    assert decode(RU.encode("utf-32")) == RU


def test_parse_txt_reads_cp1251_book(tmp_path):
    p = tmp_path / "morok.txt"
    p.write_bytes((RU * 30).encode("cp1251"))
    info = plain_parsers.parse_txt(str(p))
    text = info.chapters[0].text
    assert "Лавкрафт" in text and "Ã" not in text


def test_parse_abm_chapter_in_cp1251(tmp_path):
    p = tmp_path / "libro.abm"
    manifest = {"format": "audiobook-maker-project", "title": "T", "language": "ru",
                "chapters": [{"index": 1, "title": "Глава 1", "filename": "ch1.txt"}]}
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        zf.writestr("chapters/ch1.txt", (RU * 30).encode("cp1251"))
    info, _cover = plain_parsers.parse_abm(str(p))
    assert "Лавкрафт" in info.chapters[0].text


# ── Codifiche asiatiche (30/12/2026): un romanzo di 青空文庫 in Shift_JIS si
# leggeva "\x8cá\x94y\x82Í\x94L", uno coreano in CP949 "łŞ´Â ľî¸±" ──

JA = "吾輩は猫である。名前はまだ無い。どこで生れたかとんと見当がつかぬ。ニャーニャー泣いていた事だけは記憶している。"
KO = "나는 어릴 때부터 책을 읽는 것을 좋아했다. 할머니는 밤마다 이야기를 들려주셨다. "
ZH = "我从小就喜欢读书。那座房子里有很多旧书，奶奶每天晚上都给我们讲故事，我们坐在她的身边听着。"
ZT = "我從小就喜歡讀書。那座房子裡有很多舊書，奶奶每天晚上都給我們講故事，我們坐在她的身邊聽著。"
EN = "This edition was prepared by volunteers from the first printed version of the novel. "


@pytest.mark.parametrize("repeat", [1, 30])
@pytest.mark.parametrize("text, enc", [
    (JA, "cp932"), (JA, "shift_jis"), (JA, "euc_jp"), (KO, "cp949"), (KO, "euc_kr"),
    (ZH, "gb18030"), (ZT, "big5"),
], ids=["ja-cp932", "ja-sjis", "ja-euc", "ko-cp949", "ko-euc", "zh-gb18030", "zh-big5"])
def test_asian_encodings_are_recognised(text, enc, repeat):
    body = text * repeat
    assert decode(body.encode(enc)) == body


@pytest.mark.parametrize("text, enc", [
    ("吾輩は猫である。", "cp932"), ("吾輩は猫である。", "euc_jp"),
    ("안녕하세요. 반가워요.", "cp949"), ("他说：你好，我们走吧。", "gb18030"), ("他說：你好，我們走吧。", "big5"),
], ids=["ja-cp932", "ja-euc", "ko-cp949", "zh-gb18030", "zh-big5"])
def test_asian_short_files(text, enc):
    assert decode(text.encode(enc)) == text


@pytest.mark.parametrize("text, enc", [(JA, "cp932"), (JA, "euc_jp"), (KO, "cp949"), (ZH, "gb18030")],
                         ids=["ja-cp932", "ja-euc", "ko-cp949", "zh-gb18030"])
def test_asian_text_after_a_long_english_part(text, enc):
    """File misti: i byte alti sono molto sotto il 40% delle lettere."""
    body = EN * 40 + "\r\n" + text + "\r\n" + EN * 5
    assert decode(body.encode(enc)) == body


def test_vendor_extensions_of_the_asian_encodings():
    ja = JA + "①㈱髙島屋"                  # solo CP932, non Shift_JIS
    assert decode(ja.encode("cp932")) == ja
    ko = KO + "똠방각하 펲시콜라 햏"          # solo CP949, non EUC-KR
    assert decode(ko.encode("cp949")) == ko


def test_one_broken_byte_does_not_lose_the_book():
    broken = (JA * 15).encode("cp932") + b"\xff" + (JA * 15).encode("cp932")
    assert decode(broken).count("吾輩は猫である") >= 29
    for text in (JA, RU, FR):
        broken = (text * 15).encode("utf-8") + b"\xff" + (text * 15).encode("utf-8")
        assert decode(broken) == text * 15 + "\ufffd" + text * 15


@pytest.mark.parametrize("text, enc", [
    # Tutto maiuscolo: coppie di byte alti che esistono anche in CP949 e GB18030
    # ("ÇÕ" = "합").
    ("INFORMAÇÕES, CONDIÇÕES, OPÇÕES E REUNIÃO", "latin-1"),
    ("Müller über Köln, Straße für Straße", "latin-1"), ("créée, réélue, Noël", "latin-1"),
    ("“It’s fine,” she said. “I’ll go…”", "cp1252"),
    ("ГЛАВА ПЕРВАЯ. ТУМАН НАД ГОРОДОМ И ДАЛЬНИЙ БЕРЕГ. " * 5, "cp1251"),
    ("ГЛАВА ПЕРВАЯ. " + RU * 5, "cp866"), (RU * 5, "koi8-r"),
])
def test_other_legacy_texts_are_not_taken_for_asian(text, enc):
    assert decode(text.encode(enc)) == text


def test_parse_txt_and_abm_read_asian_files(tmp_path):
    p = tmp_path / "neko.txt"
    p.write_bytes((JA * 5).replace("。", "。\r\n").encode("cp932"))
    assert "吾輩は猫である。\n名前はまだ無い。" in plain_parsers.parse_txt(str(p)).chapters[0].text
    abm = tmp_path / "libro.abm"
    manifest = {"format": "audiobook-maker-project", "title": "T", "language": "ko",
                "chapters": [{"index": 1, "title": "1장", "filename": "ch1.txt"}]}
    with zipfile.ZipFile(abm, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        zf.writestr("chapters/ch1.txt", (KO * 5).encode("cp949"))
    assert "할머니는 밤마다" in plain_parsers.parse_abm(str(abm))[0].chapters[0].text
