"""plain_parsers — parser dei file di testo semplice (TXT) e di progetto (ABM).

Modulo foglia (stdlib + `charset_normalizer` + `book_model`, `text_reflow`,
`secure_archive`). Fino a
F1b (2026-10-10) `parse_txt` e `parse_abm` vivevano in `generation_engine`,
che li riesporta con gli stessi nomi; `audiobook_app` li importa da qui.

Cambio voluto di F1b: anche TXT e ABM passano da
`text_reflow.expand_abbreviations` (le stesse abbreviazioni che EPUB e PDF
espandono in `clean_text_for_tts`), cosi' "ecc." o "Dr." si leggono allo
stesso modo da qualunque formato. Dal 06/11/2026 l'espansione segue la
lingua del libro: l'ABM la dichiara nel manifest, il TXT no e si espande
dopo il rilevamento della lingua in /api/analyze. Il resto della pulizia EPUB/PDF (rumore
di impaginazione, numeri di pagina) non si applica: un TXT scritto a mano o
un ABM gia' ottimizzato non ne hanno bisogno.
"""
import codecs
import json
import re
import zipfile
from collections import Counter
from pathlib import Path

import charset_normalizer

import text_reflow
from book_model import BookInfo, Chapter
from secure_archive import ZipSafetyError, check_zip_bomb, safe_zip_path


# Codepage a 8 bit di alfabeti non latini: un TXT russo in cp1251 letto come
# latin-1 diventava "Ãîâàðä Ô. Ëàâêðàôò" e la voce russa lo leggeva lettera per
# lettera senza che nessun chunk fallisse (02/11/2026, royallib.com).
_NON_LATIN_CODEPAGES = ("cp1251", "koi8_r", "koi8_u", "cp866", "mac_cyrillic",
                        "iso8859_5", "cp1253", "iso8859_7", "cp1255", "iso8859_8",
                        "cp1256", "iso8859_6", "cp874", "cp1258")
# Quota di byte >= 0x80 fra le lettere oltre la quale il testo non e' una
# lingua latina con qualche accento (francese, polacco, ceco stanno sotto il 20%).
_NON_LATIN_HIGH_RATIO = 0.4
# "ł" e "ą" in cp1250 sono "³" e "¹" in cp1252: in polacco fanno ~3% delle
# lettere, nella prosa occidentale quasi mai.
_CP1250_POLISH_MARKS = ("³", "¹")
_CP1250_POLISH_MIN_RATIO = 0.005

# Codifiche a piu' byte dell'Asia orientale (30/12/2026). charset_normalizer su
# questi testi sbaglia spesso, e le coppie di byte da sole non bastano: un testo
# EUC-KR e' anche GB18030 valido. Si prova ogni codifica e si guarda quanta
# parte dei caratteri non ASCII e' fatta di quelli piu' frequenti della lingua:
# nella codifica giusta sono il 40-80%, in ogni altra e nei testi latini,
# cirillici, greci o thai restano sotto il 10%.
_KANA = frozenset(chr(c) for c in (*range(0x3041, 0x3097), *range(0x30A1, 0x30FD)))
_COMMON_HANGUL = frozenset(
    "이다는을의에가고하지한은들그를기사리어나아있대서자도로인시정수과라제부일해게보전여주장만상것경면히스안"
    "니저거으무구신말내소오유비방와요였했었던때며까세성생모우문마동원간적렇데두번될된됐못받않없집책밤본월용"
    "현선공단체새려택음바운준행파터포명연미력통외심업결산작초식삼천따러노열른잘님계교속실민")
_COMMON_HANZI = frozenset(
    "的一是不了在人有我他这這个個们們中来來上大为為和国國地到以说說时時要就出会會可也你对對生能而子那得于於"
    "着著下自之年过過发發后後作里裡用道行所然家种種事成方多经經么麼去法学學如都同现現当當没沒动動面起看定天"
    "分还還进進好小部其些主样樣理心她本前开開但因只从從想实實日者无無意手老头頭又很把给給吧书書话話点點十二"
    "三四五六七八九两兩明知己回外几幾高正被美女民吃门門长長声聲东東西南北名山水火花月走问問让讓次口真风風情更"
    "气氣再儿兒先它与與全太字第步文章节節请請使入末位号號版接受向路白电電车車海房间間爱愛笑父母亲親孩站见見")
_ASIAN_ENCODINGS = (("cp932", _KANA), ("euc_jis_2004", _KANA), ("cp949", _COMMON_HANGUL),
                    ("gb18030", _COMMON_HANZI), ("big5hkscs", _COMMON_HANZI))
_CJK_PUNCTUATION = frozenset("\u3000、。，．・：；？！…―─～「」『』（）《》〈〉【】“”‘’")
_ASIAN_MIN_SHARE = 0.2
# Almeno tanti caratteri frequenti diversi: "OPÇÕES" in latin-1 e' "OP합ES" in CP949.
_ASIAN_MIN_DISTINCT = 3
# Quota di byte illeggibili tollerata (un file con qualche byte rovinato).
_BROKEN_MAX_SHARE = 0.02


def _broken_share(counts):
    """Quota di U+FFFD fra i caratteri non ASCII di `counts` (Counter del testo)."""
    other = sum(n for ch, n in counts.items() if ch > "\x7f")
    return counts["\ufffd"] / other if other else 0.0


def _decode_asian(data):
    """Il testo in una codifica giapponese, coreana o cinese, o None se nessuna
    lo rende plausibile."""
    best, best_share = None, _ASIAN_MIN_SHARE
    for enc, common in _ASIAN_ENCODINGS:
        text = data.decode(enc, errors="replace")
        counts = Counter(text)
        hits = [counts[ch] for ch in common & counts.keys()]
        if len(hits) < _ASIAN_MIN_DISTINCT or _broken_share(counts) > _BROKEN_MAX_SHARE:
            continue
        # La punteggiatura non conta: in un file breve pesa quanto il testo.
        share = sum(hits) / sum(n for ch, n in counts.items() if ch > "\x7f" and ch not in _CJK_PUNCTUATION)
        if share > best_share:
            best, best_share = text, share
    return best


def decode_text_bytes(data):
    """Decodifica il testo di un TXT o di un capitolo ABM.

    UTF-8 (con o senza BOM, anche con qualche byte rovinato) e BOM UTF-16/32
    prima di tutto; poi le codifiche asiatiche a piu' byte (`_decode_asian`); poi,
    se quasi tutte le lettere sono byte alti, una codepage non latina scelta da
    charset_normalizer; altrimenti cp1252 (cp1250 se il testo ha l'aspetto del
    polacco), con latin-1 come ultimo ripiego. charset_normalizer non si usa sui
    testi latini: un italiano in latin-1 lo scambia per cp1250 ("città" -> "cittŕ")."""
    for bom, enc in ((codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"),
                     (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16")):
        if data.startswith(bom):
            return data.decode(enc, errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    # Un byte rovinato non fa di un libro in UTF-8 un testo in cp1252 (o, se e'
    # giapponese, in CP932): in un'altra codifica gli errori sono la regola.
    text = data.decode("utf-8-sig", errors="replace")
    if _broken_share(Counter(text)) <= _BROKEN_MAX_SHARE:
        return text
    asian = _decode_asian(data)
    if asian is not None:
        return asian

    high = sum(1 for b in data if b >= 0x80)
    ascii_letters = sum(1 for b in data if 0x41 <= b <= 0x5A or 0x61 <= b <= 0x7A)
    if high and high / (high + ascii_letters) > _NON_LATIN_HIGH_RATIO:
        best = charset_normalizer.from_bytes(data, cp_isolation=list(_NON_LATIN_CODEPAGES)).best()
        if best is not None:
            return str(best)

    try:
        text = data.decode("cp1252")
    except UnicodeDecodeError:
        return data.decode("latin-1")
    letters = sum(1 for ch in text if ch.isalpha())
    marks = sum(text.count(m) for m in _CP1250_POLISH_MARKS)
    if letters and marks / letters > _CP1250_POLISH_MIN_RATIO:
        return data.decode("cp1250", errors="replace")
    return text


# ── Notazione di 青空文庫 (30/12/2026) ──
# I suoi TXT portano le letture fra 《》, dopo la parola o dopo ｜, che segna dove
# la parola comincia, e le note di chi ha trascritto fra ［＃］; in testa c'e' la
# legenda dei segni, fra due righe di trattini. Letti ad alta voce ripetono le
# parole («私わたくしは»). I siti di romanzi usano la stessa forma senza legenda.
_AOZORA_LEGEND = "【テキスト中に現れる記号について】"
_AOZORA_LEGEND_RE = re.compile(r"^-{10,}\s*" + _AOZORA_LEGEND + r".*?^-{10,}[ \t]*\n?", re.M | re.S)
_AOZORA_NOTE = "［＃"
_AOZORA_NOTE_RE = re.compile(r"［＃(?:[^［］]|［[^［］]*］)*］")
# Carattere fuori dal set del file, descritto da una nota: ※［＃「口＋它」、
# 第3水準1-14-88］, con l'eventuale lettura. In fondo c'e' il codice JIS X 0213
# (piano-riga-cella) o quello Unicode, quando esiste.
_AOZORA_GAIJI_RE = re.compile(r"※［＃([^［］]*)］(?:《([^《》\n]*)》)?")
_GAIJI_JIS_RE = re.compile(r"(?:水準|、)([12])-(\d{1,2})-(\d{1,2})$")
_GAIJI_UNICODE_RE = re.compile(r"U\+([0-9A-Fa-f]{4,5})\b")
_RUBY_RE = re.compile(r"《[^《》\n]*》")
_RUBY_START_RE = re.compile(r"[｜|](?=[^《》｜|\n]{1,40}《)")
# Senza legenda ne' note 《》 sono anche virgolette e, in cinese, i titoli dei
# libri: letture solo se in kana, attaccate a un ideogramma o a una parola aperta
# da ｜, e se nel testo sono quasi tutte cosi'.
_KANA_RUBY_RE = re.compile(
    r"(?:(?<=[\u3400-\u9fff々〆ヶ])|[｜|]([^《》｜|\n]{1,40}))《[\u3041-\u309f\u30a1-\u30ff]+》")
_KANA_RUBY_MIN = 3
_KANA_RUBY_MIN_SHARE = 0.8


def _gaiji_char(note):
    """Il carattere descritto da una nota di 青空文庫, o "" senza un codice."""
    jis, uni = _GAIJI_JIS_RE.search(note), _GAIJI_UNICODE_RE.search(note)
    if uni:
        char = chr(int(uni.group(1), 16))
    elif jis:
        plane, row, cell = (int(n) for n in jis.groups())
        if not (1 <= row <= 94 and 1 <= cell <= 94):
            return ""
        code = bytes([0xA0 + row, 0xA0 + cell])
        char = (b"\x8f" + code if plane == 2 else code).decode("euc_jis_2004", errors="ignore")
    else:
        return ""
    # Le parentesi doppie vere del testo non sono letture: 〈〉.
    return char.translate({0x300A: 0x3008, 0x300B: 0x3009})


def _strip_reading_marks(text):
    """Testo giapponese senza letture, segni ｜ e note, se usa la notazione di
    青空文庫; ogni altro testo resta com'e'."""
    if _AOZORA_LEGEND in text or _AOZORA_NOTE in text:
        text = _AOZORA_LEGEND_RE.sub("", text)
        text = _AOZORA_GAIJI_RE.sub(lambda m: _gaiji_char(m.group(1)) or m.group(2) or "", text)
        text = _RUBY_RE.sub("", _RUBY_START_RE.sub("", text))
        return _AOZORA_NOTE_RE.sub("", text)
    readings = sum(1 for _ in _KANA_RUBY_RE.finditer(text))
    if readings >= _KANA_RUBY_MIN and readings >= _KANA_RUBY_MIN_SHARE * text.count("《"):
        return _KANA_RUBY_RE.sub(lambda m: m.group(1) or "", text)
    return text


def parse_txt(file_path):
    """Parse a plain text file into a one-chapter BookInfo."""
    path = Path(file_path)
    text = decode_text_bytes(path.read_bytes()).strip()
    if not text:
        raise ValueError("Text file is empty")

    # Stesse ricomposizioni di PDF/EPUB: trattini morbidi, parole sillabate a
    # fine riga, e paragrafi spezzati a metà frase se il difetto è sistematico
    # (TXT esportato da PDF con una riga vuota dopo ogni riga stampata).
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _strip_reading_marks(text).strip()
    text = text_reflow.dehyphenate_breaks(text_reflow.strip_soft_hyphens(text))
    reflowed = text_reflow.reflow_book([text])
    if reflowed is not None:
        text = reflowed[0]
    # Abbreviazioni: un TXT non dichiara la lingua, si espandono quando
    # /api/analyze la rileva (text_reflow.expand_book_abbreviations).

    # Title = filename without extension
    title = path.stem.replace("_", " ").replace("-", " ").strip() or "Text"
    return BookInfo.from_text(title, "", text)


def parse_abm(file_path):
    """Parse an .abm project file (ZIP with manifest + chapter texts + optional cover).

    Returns (info, cover_info) where info is a BookInfo and cover_info is
    {"data": bytes, "filename": str} or None.
    """
    path = Path(file_path)
    if not zipfile.is_zipfile(str(path)):
        raise ValueError("Invalid .abm file: not a valid ZIP archive")

    with zipfile.ZipFile(str(path), "r") as zf:
        # Zip-bomb / total-size guard PRIMA di leggere qualsiasi cosa
        try:
            check_zip_bomb(zf)
        except ZipSafetyError as e:
            raise ValueError(f"Invalid .abm file: {e}")
        # Read and validate manifest
        try:
            manifest_data = zf.read("manifest.json")
        except KeyError:
            raise ValueError("Invalid .abm file: manifest.json not found")

        try:
            manifest = json.loads(manifest_data.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            raise ValueError(f"Invalid .abm file: malformed manifest.json ({e})")

        if manifest.get("format") != "audiobook-maker-project":
            raise ValueError("Invalid .abm file: unrecognized format in manifest.json")

        title = manifest.get("title", path.stem)
        author = manifest.get("author", "")
        language = manifest.get("language", "")

        # Read chapters in manifest order
        chapters_meta = manifest.get("chapters", [])
        if not chapters_meta:
            raise ValueError("Invalid .abm file: no chapters listed in manifest")

        chapters = []
        for cm in chapters_meta:
            fname = cm.get("filename", "")
            ch_title = cm.get("title", f"Chapter {cm.get('index', '?')}")
            ch_index = cm.get("index", len(chapters) + 1)

            raw_path = f"chapters/{fname}" if not fname.startswith("chapters/") else fname
            try:
                # Zip-slip: rifiuta path che escono dalla virtual root "chapters/"
                ch_path = safe_zip_path(raw_path, base="chapters")
            except ZipSafetyError as e:
                print(f"[abm] WARNING: skipping unsafe chapter path '{raw_path}': {e}")
                continue
            try:
                ch_text = decode_text_bytes(zf.read(ch_path)).strip()
            except KeyError:
                print(f"[abm] WARNING: chapter file '{ch_path}' not found in archive, skipping")
                continue

            if not ch_text:
                continue

            chapters.append(Chapter(index=ch_index, title=ch_title,
                                    text=text_reflow.expand_abbreviations(ch_text, language)))

        if not chapters:
            raise ValueError("Invalid .abm file: no readable chapter content found")

        info = BookInfo(title=title, author=author, language=language, chapters=chapters).recompute_totals()

        # Extract cover if present
        cover_info = None
        if manifest.get("has_cover") and manifest.get("cover_file"):
            cover_file_raw = manifest["cover_file"]
            try:
                cover_file = safe_zip_path(cover_file_raw)
            except ZipSafetyError as e:
                print(f"[abm] WARNING: skipping unsafe cover path '{cover_file_raw}': {e}")
                cover_file = None
            if cover_file:
                try:
                    cover_data = zf.read(cover_file)
                    if len(cover_data) > 100:  # sanity check
                        cover_info = {"data": cover_data, "filename": cover_file}
                except KeyError:
                    pass

    return info, cover_info
