"""book_model — il modello del libro comune a EPUB, PDF, TXT e ABM (F1a, 2026-10-10).

Modulo foglia (solo stdlib). Prima: `Chapter`/`BookInfo` in `epub_to_tts`
reimportati da `pdf_to_tts`, una copia duck-typed (`_SimpleChapter`,
`_SimpleBookInfo`) in `generation_engine` per TXT/ABM, il ricalcolo dei
totali (`total_words / 150`) in undici punti, due liste di titoli di
apparato (`NON_CONTENT_TITLE_PHRASES` dell'EPUB e `NON_CONTENT_TITLES` del
PDF) divergenti.

- `Chapter`, `BookInfo` (+ `recompute_totals()`, `BookInfo.from_text()` per
  un testo unico); `WORDS_PER_MINUTE` = 150 e' l'unica stima di durata.
- `count_words(text)`: l'unico conteggio delle parole, valido anche per le
  scritture senza spazi (giapponese, cinese, thai); `BookInfo.text_unit` dice
  se il libro si misura in parole o in caratteri.
- `synthetic_section_title(n, language)`: placeholder localizzato per una
  sezione senza titolo (il `Chapter` va marcato `synthetic_title=True`);
  `lead_section_title(language)` per il testo prima del primo capitolo.
- Liste di apparato: `NON_CONTENT_FILENAMES_EXACT`/`_SUBSTR` (stem del file
  nello spine EPUB), `NON_CONTENT_TITLE_PHRASES` (match per parola intera,
  ora l'unione delle liste EPUB e PDF) e `NON_CONTENT_TITLE_EXACT` (solo
  titolo intero), `title_is_non_content(title)`, `is_backnote_toc_title`.
- `print_book_info(info)`: il riepilogo della CLI, prima duplicato nel PDF.
"""
import re
from dataclasses import dataclass, field

WORDS_PER_MINUTE = 150      # ~parole al minuto di una lettura TTS, per la stima di durata

# Scritture senza spazi fra le parole e caratteri per parola in media: contando
# gli spazi un romanzo giapponese di 2.000 caratteri aveva 66 «parole» e i suoi
# capitoli cadevano sotto le soglie di lunghezza (30/12/2026). A due caratteri
# per parola, 150 parole al minuto sono i 300 caratteri di una lettura normale.
_CJK_CHARS = ("\u3005-\u3007\u3041-\u3096\u309d-\u309f\u30a1-\u30fa\u30fc-\u30ff\u31f0-\u31ff\u3400-\u4dbf"
              "\u4e00-\u9fff\uf900-\ufaff\uff66-\uff9f\U00020000-\U0003ffff")
_CJK_RE = re.compile(f"[{_CJK_CHARS}]+")
_UNSPACED_SCRIPTS = (
    (_CJK_RE, 2),
    (re.compile("[\u0e01-\u0e5b\u0e81-\u0edf\u1000-\u109f\u1780-\u17dd]+"), 5),   # thai, lao, birmano, khmer
)


def _run_chars(rx, text):
    return sum(len(run) for run in rx.findall(text))


def count_words(text):
    """Parole di un testo. Con gli spazi sono i pezzi fra uno spazio e l'altro;
    nelle scritture senza spazi si stimano dai caratteri, punteggiatura esclusa."""
    text = text or ""
    words = 0
    for rx, per_word in _UNSPACED_SCRIPTS:
        chars = _run_chars(rx, text)
        if chars:
            words += -(-chars // per_word)      # per eccesso
            text = rx.sub("", text)
    if not words:
        return len(text.split())
    return words + sum(1 for w in text.split() if any(c.isalnum() for c in w))


def is_cjk_text(text):
    """True se il testo e' giapponese o cinese: piu' della meta' delle lettere."""
    text = text or ""
    chars = _run_chars(_CJK_RE, text)
    return chars > 0 and chars * 2 > sum(1 for c in text if c.isalnum())


# Caratteri letti da ogni capitolo per scegliere l'unita' (BookInfo.text_unit)
_UNIT_SAMPLE_CHARS = 2000


@dataclass
class Chapter:
    """Un capitolo del libro."""
    index: int
    title: str
    text: str
    word_count: int = 0
    char_count: int = 0
    source_file: str = ""
    # True quando `title` non e' un titolo reale del libro ma un placeholder
    # generato dal parser (spine item senza TOC/heading, tipico front-matter:
    # disclaimer, epigrafi, dedica). Consumato da _plan_chunks per NON far
    # leggere al TTS un'etichetta artificiale come se fosse un titolo.
    synthetic_title: bool = False

    def __post_init__(self):
        self.word_count = count_words(self.text)
        self.char_count = len(self.text)


@dataclass
class BookInfo:
    """Metadati del libro e capitoli."""
    title: str = "Sconosciuto"
    author: str = "Sconosciuto"
    language: str = ""
    publisher: str = ""
    description: str = ""
    date: str = ""  # Data di pubblicazione (YYYY, YYYY-MM, YYYY-MM-DD da dc:date)
    chapters: list = field(default_factory=list)
    total_words: int = 0
    total_chars: int = 0
    estimated_duration_minutes: float = 0.0

    def recompute_totals(self):
        """Parole, caratteri e durata stimata dai capitoli correnti. Ritorna self."""
        self.total_words = sum(ch.word_count for ch in self.chapters)
        self.total_chars = sum(ch.char_count for ch in self.chapters)
        self.estimated_duration_minutes = self.total_words / WORDS_PER_MINUTE
        return self

    @property
    def text_unit(self):
        """Unita' in cui mostrare la lunghezza del libro: "chars" in giapponese
        e cinese, dove si contano i caratteri, "words" altrove."""
        sample = "".join(ch.text[:_UNIT_SAMPLE_CHARS] for ch in self.chapters)
        return "chars" if is_cjk_text(sample) else "words"

    @classmethod
    def from_text(cls, title, author, text, language=""):
        """Libro di un solo capitolo (TXT): titolo del capitolo = titolo del libro."""
        info = cls(title=title, author=author, language=language,
                   chapters=[Chapter(index=1, title=title, text=text)])
        return info.recompute_totals()


# Etichetta localizzata per i placeholder di sezione senza titolo. La lingua e'
# quella del LIBRO (info.language), non della UI. Fallback "Section" (inglese)
# per lingue non mappate: mai italiano hardcodato su libri di altra lingua.
_SECTION_LABELS = {
    "it": "Sezione", "en": "Section", "fr": "Section", "es": "Sección",
    "de": "Abschnitt", "pt": "Seção", "nl": "Sectie", "ru": "Раздел",
    "zh": "章节", "ja": "セクション", "hi": "अनुभाग", "ar": "قسم", "ko": "섹션",
}


def _book_lang_code(language):
    return (language or "").strip().lower().replace("_", "-").split("-")[0]


def synthetic_section_title(n, language=""):
    """Placeholder localizzato per una sezione senza titolo ("Section N")."""
    label = _SECTION_LABELS.get(_book_lang_code(language), "Section")
    return f"{label} {n}"


# Titolo del testo che precede il primo titolo di capitolo. Era "Premessa" in
# ogni lingua: un capitolo "Premessa" in Os Maias e in Der Tod in Venedig
# (catalogo, 06/11/2026). Senza lingua resta "Premessa", come prima; lingue non
# mappate "Preface".
LEAD_SECTION_TITLE_IT = "Premessa"
_LEAD_LABELS = {
    "it": LEAD_SECTION_TITLE_IT, "en": "Preface", "fr": "Avant-propos", "es": "Preámbulo",
    "de": "Vorbemerkung", "pt": "Preâmbulo", "nl": "Voorwoord", "ru": "Предисловие",
    "zh": "前言", "ja": "まえがき", "ko": "머리말", "hi": "भूमिका",
}


def lead_section_title(language=""):
    """Titolo localizzato del testo prima del primo capitolo ("Premessa")."""
    code = _book_lang_code(language)
    return _LEAD_LABELS.get(code, "Preface") if code else LEAD_SECTION_TITLE_IT


# ---------------------------------------------------------------------------
# Sezioni di apparato (non narrative)
# ---------------------------------------------------------------------------

NON_CONTENT_FILENAMES_EXACT = {
    "toc", "nav", "contents", "cover", "colophon",
    "copyright", "titlepage", "halftitle", "frontmatter", "backmatter",
    "landmarks", "dedication", "epigraph", "notes", "endnotes",
    "footnotes", "biblio", "bibliography", "references", "glossary",
    # NON includiamo "index" — troppo ambiguo, in molti EPUB è il file principale
}
# Match SUBSTRING sullo stem — solo per termini lunghi e inequivocabili
NON_CONTENT_FILENAMES_SUBSTR = {
    "bibliography", "footnotes", "endnotes", "glossary",
    "colophon", "frontmatter", "backmatter", "tableofcontents",
}

# Frasi che identificano sezioni di apparato critico (non narrative). Lista
# canonica condivisa da EPUB e PDF (F1a: unione delle due liste storiche). Il
# match e' per PAROLA INTERA (vedi title_is_non_content): un token corto come
# "note"/"toc"/"cover"/"index" NON deve scartare titoli legittimi
# ("Notevole...", "Autocrazia", "Discovering...", "Indexed...").
NON_CONTENT_TITLE_PHRASES = [
    # ── Indice / TOC ──
    "indice", "indice generale", "indice dei contenuti", "indice analitico",
    "sommario", "table of contents", "contents", "toc",
    "table des matières", "sommaire", "índice", "índice general",
    "inhaltsverzeichnis", "inhalt", "目录", "inhoudsopgave",
    # ── Copyright / Colophon ──
    "copyright", "colophon", "colofon", "kolophon", "colofón",
    "note legali", "informazioni legali",
    "avviso legale", "legal notice", "all rights reserved",
    "copyright notice", "mentions légales", "aviso legal",
    "impressum",
    # ── Copertina / Frontespizio ──
    "frontespizio", "title page", "cover", "copertina",
    "half title", "halftitle", "page de titre",
    # ── Quarta di copertina / sinossi ──
    "quarta di copertina", "risvolto di copertina", "risvolto",
    "back cover", "quatrième de couverture", "quatrieme de couverture",
    "klappentext", "contraportada", "plot summary",
    # ── Dedica / Epigrafe ──
    "dedica", "dedication", "dédicace", "dedicatoria",
    "epigrafe", "epigraph", "épigraphe",
    # ── Bibliografia / Riferimenti ──
    "bibliografia", "bibliography", "bibliographie", "bibliografía",
    "riferimenti bibliografici", "riferimenti", "references",
    "opere citate", "works cited", "fonti", "sources",
    "letture consigliate", "further reading", "suggested reading",
    "per approfondire", "lectures complémentaires",
    # ── Note ──
    "note", "notes", "note al testo", "note a piè di pagina",
    "note finali", "endnotes", "footnotes", "anmerkungen",
    "note dell'autore", "note del traduttore", "note del curatore",
    "note bibliografiche", "note critiche",
    # ── Glossario ──
    "glossario", "glossary", "glossaire", "glosario", "glossar",
    # ── Indice analitico ──
    "indice analitico", "indice dei nomi", "indice dei luoghi",
    "indice delle opere", "indice tematico",
    "index", "name index", "subject index", "word index",
    # ── Appendice (se puro riferimento) ──
    "appendice", "appendix", "annexe", "apéndice", "anhang",
    # ── Informazioni autore ──
    "about the author", "sull'autore", "l'autore", "l'autrice",
    "biography", "biografia", "biographie",
    "about the translator", "nota del traduttore",
    "dello stesso autore", "also by", "du même auteur",
    "altre opere", "other books",
    # ── Ringraziamenti ──
    "ringraziamenti", "acknowledgements", "acknowledgments",
    "remerciements", "agradecimientos", "danksagung",
    # ── Errata / Crediti ──
    "errata", "errata corrige", "credits", "crediti",
    # "Lista de erros corrigidos" di Project Gutenberg, letta in coda a O Crime
    # do Padre Amaro (catalogo, 08/11/2026).
    "erros corrigidos", "fe de erratas", "druckfehler", "druckfehlerverzeichnis",
    # Nota del trascrittore dei Gutenberg tedeschi, letta in coda a Der
    # Untertan (catalogo, 08/11/2026).
    "bemerkungen zur textgestalt",
    "photo credits", "image credits", "illustration credits",
    # ── Indice riferimenti (testi religiosi/critici) ──
    "indice dei riferimenti",
    # ── Giapponese, cinese, coreano (30/12/2026): fino ad allora queste pagine
    # cadevano per la soglia di parole, che scartava anche i capitoli. I termini
    # che possono stare nel titolo di un capitolo sono in NON_CONTENT_TITLE_EXACT ──
    "奥付", "著者紹介", "著者略歴", "版权页", "版權頁", "版权信息", "版權資訊", "作者简介", "作者簡介",
    "판권지", "판권면", "지은이 소개", "저자 소개", "옮긴이 소개",
]

# Titoli di apparato che valgono SOLO come titolo intero. "Trama" e
# "Sinossi" intitolano la quarta di copertina, ma sono anche parole comuni:
# "La trama del destino" e "Sinossi dei Vangeli" sono capitoli veri. Il match
# per parola intera li scarterebbe tutti, quello esatto prende solo la
# sezione di apparato.
NON_CONTENT_TITLE_EXACT = {
    "trama", "sinossi", "synopsis", "sinopsis", "resumen", "blurb",
    "inhoud",               # indice olandese; "De inhoud van den brief" e' un capitolo
    # Note olandesi, anche nella grafia antica: le AANTEEKENINGEN del
    # traduttore si leggevano in coda a De hut van oom Tom (catalogo,
    # 13/11/2026). Solo per intero: "Aantekeningen van een gek" e' un racconto,
    # "noten" sono anche le noci.
    "aantekeningen", "aanteekeningen", "noten",
    # Giapponese, cinese, coreano: indice, copertina, copyright, indice analitico,
    # bibliografia, ringraziamenti. "차례" e' anche "il turno", "찾아보기" "cercare".
    "目次", "もくじ", "表紙", "索引", "参考文献", "謝辞",
    "目錄", "封面", "版权", "版權", "參考文獻", "致谢", "致謝",
    "목차", "차례", "표지", "판권", "저작권", "찾아보기", "색인", "참고문헌", "참고 문헌", "감사의 말",
}

# "Note"/"Notes" sono apparato quando chiudono il titolo ("Translator's
# note"), quando lo seguono un complemento o un numero ("Notes de cette
# édition", "A note on the text", "Notes 1-20") o un aggettivo da apparato
# ("Note finali"). Seguite da un'altra parola sono l'inizio di un titolo vero:
# la "Note ajoutée à l'édition définitive (1832)" di Victor Hugo spariva da
# Notre-Dame de Paris (catalogo gratuito, 11/11/2026), come "Notes from
# Underground".
_NOTE_WORDS = {"note", "notes"}
_NOTE_FOLLOWERS = (
    # preposizioni, articoli, congiunzioni
    "de", "du", "des", "d", "di", "del", "dello", "della", "dell", "dei", "degli", "delle",
    "al", "allo", "alla", "all", "ai", "agli", "alle", "sul", "sullo", "sulla", "sui", "sugli",
    "sulle", "su", "a", "à", "au", "aux", "sur", "pour", "par", "en", "dans", "in", "nel", "nella",
    "et", "e", "y", "and", "on", "to", "of", "for", "by", "about", "zu", "zum", "zur", "und",
    "la", "le", "les", "l", "il", "lo", "gli", "the", "un", "une", "da", "do", "dos", "das",
    "para", "sobre", "van", "bij",
    # aggettivi da apparato
    "finali", "finales", "final", "critiche", "critiques", "critical", "bibliografiche",
    "bibliographiques", "bibliographical", "esplicative", "explicatives", "explanatory",
    "storiche", "historiques", "historical", "complementari", "complémentaires", "aggiuntive",
    "additionnelles", "additional", "editoriali", "éditoriales", "editorial", "generali",
    "générales", "general", "testuali", "textuelles", "textual",
)
_NOTE_TITLE_RE = re.compile(
    r"(?<!\w)notes?(?!\w)(?!\s+(?!(?:" + "|".join(map(re.escape, _NOTE_FOLLOWERS))
    + r"|\d+)(?!\w))\w)")
# In chiusura di titolo "note" e' apparato solo dopo poche parole ("Translator's
# note", "Historical and critical notes"). In una frase lunga e' un verbo: il
# capitolo II XXXIII del Dom Quixote portoghese, "... digna de que se leia e
# que se note.", spariva dal libro (catalogo gratuito, 19/11/2026).
_NOTE_TAIL_MAX_WORDS = 4


def _is_note_title(tl):
    """True se `tl` (titolo minuscolo) ha "note"/"notes" da apparato."""
    for m in _NOTE_TITLE_RE.finditer(tl):
        if tl[m.end():].strip(" .:;,!?…–—-"):
            return True             # complemento, numero, aggettivo, ":" e testo
        if len(re.findall(r"\w+", tl[:m.start()])) <= _NOTE_TAIL_MAX_WORDS:
            return True
    return False

# Colophon nelle lingue del catalogo. Nei libri di Project Gutenberg fatti da
# TEI e' una voce di indice con figlie (Beschikbaarheid, Codering,
# Documentgeschiedenis, Externe Referenties, Verbeteringen; in tedesco
# Verfuegbarkeit, Metadaten, Korrekturen): Don Quichot (catalogo, 06/11/2026)
# le leggeva tutte, dopo l'ultimo capitolo.
COLOPHON_TITLE_PHRASES = ["colophon", "colofon", "kolophon", "colofón"]

# Etichetta numerata di capitolo in testa al titolo: "Capitolo XXXI —",
# "Chapter 12:", "XXXI.", "12.". I numeri romani solo in maiuscolo, perche'
# "Mix." o "Di:" non sono numeri.
_NUMBERED_CHAPTER_LABEL_RE = re.compile(
    r"^\s*(?:(?:capitolo|chapter|chapitre|cap[íi]tulo|kapitel|hoofdstuk)\s+"
    r"(?:(?-i:[IVXLCDM]{1,8})|\d{1,3})\b"
    r"|(?:(?-i:[IVXLCDM]{1,8})|\d{1,3})(?=\s*[.:)\-–—]))"
    r"\s*[.:)\-–—]?\s*",
    re.IGNORECASE,
)


def title_is_non_content(title, phrases=NON_CONTENT_TITLE_PHRASES):
    """True se il titolo corrisponde a una frase di apparato critico.

    Match per PAROLA INTERA usando confini \\w Unicode (i caratteri accentati
    sono word-char in Python 3): "note" matcha "Note" / "Note al testo" ma NON
    "Notevole"; "toc" non matcha "Autocrazia"; "cover" non matcha "Discovering".
    Per frasi multi-parola i confini si applicano agli estremi della frase.

    Dopo l'etichetta numerata di un capitolo la frase vale solo per intero:
    "12. Bibliografia" e' apparato, "Capitolo XXXI — La caccia al tesoro:
    l'indice di Flint" e' un capitolo (L'isola del tesoro lo perdeva in
    silenzio, catalogo gratuito, 07/11/2026). I titoli ambigui non valgono
    affatto dopo l'etichetta: una quarta di copertina non e' numerata come
    un capitolo, "Capítulo 25 - Trama" si' (Memórias de um Sargento de
    Milícias, catalogo gratuito, 08/11/2026).

    "Note"/"Notes" seguite da un'altra parola, o in fondo a un titolo lungo,
    non sono apparato (vedi _NOTE_TITLE_RE e _is_note_title).
    """
    tl = (title or "").lower()
    # I titoli ambigui valgono solo per intero, non come parola.
    if tl.strip().strip(".:;–—- ") in NON_CONTENT_TITLE_EXACT:
        return True
    label = _NUMBERED_CHAPTER_LABEL_RE.match(title or "")
    if label:
        rest = title[label.end():].lower().strip(".:;–—- ")
        return bool(rest) and rest in phrases
    for skip in phrases:
        if skip in _NOTE_WORDS:
            if _is_note_title(tl):
                return True
        elif re.search(r"(?<!\w)" + re.escape(skip) + r"(?!\w)", tl):
            return True
    return False


# Caratteri di freccia "indietro" usati dai back-link a nota (return-to-text).
# Un titolo TOC che è SOLO una di queste frecce seguita da cifre è un rimando
# di apparato (es. "←7"), non un capitolo.
_BACKNOTE_ARROWS = "←↩⇐⬅⟵‹◀↺⎌"
_BACKNOTE_TITLE_RE = re.compile(
    rf"^\s*(?:<[-‐-―]|[{_BACKNOTE_ARROWS}])\s*\d*\s*$"
)


# Rimando a nota in coda a una voce d'indice: l'NCX di Liber Liber copia il
# <sup> del titolo e scrive "XXXI. Regina Mabnota 35", che si leggeva ad alta
# voce (Moby Dick, catalogo 12/11/2026).
_TOC_NOTE_REF_RE = re.compile(r"(?:\s*nota\s*\d{1,4})+\s*$")


def clean_toc_title(title) -> str:
    """Titolo di una voce d'indice senza spazi ai lati e senza rimandi a nota
    in coda ("Regina Mabnota 35" → "Regina Mab"). Se non resta nulla ("nota
    3" e' tutta la voce) torna il titolo com'era."""
    title = str(title or "").strip()
    return _TOC_NOTE_REF_RE.sub("", title).strip() or title


def is_backnote_toc_title(title) -> bool:
    """True se il titolo TOC è un back-link a nota (freccia indietro + numero).

    Alcuni EPUB esportati da Word listano nel TOC i rimandi di ritorno dalle
    note ("←1", "←2", … o la forma ASCII "<-1"): non sono capitoli ma apparato.
    Match volutamente stretto: un titolo reale non inizia mai con una freccia
    indietro isolata.
    """
    if not title:
        return False
    return bool(_BACKNOTE_TITLE_RE.match(str(title)))


def print_book_info(info):
    """Stampa un riepilogo del libro estratto (CLI di epub_to_tts e pdf_to_tts)."""
    print(f"\n{'═'*60}")
    print(f"  {info.title}")
    if info.author:
        print(f"  di {info.author}")
    print(f"{'═'*60}")
    if getattr(info, "language", ""):
        print(f"  Lingua:     {info.language}")
    if getattr(info, "publisher", ""):
        print(f"  Editore:    {info.publisher}")
    print(f"  Capitoli:   {len(info.chapters)}")
    print(f"  Parole:     {info.total_words:,}")
    print(f"  Caratteri:  {info.total_chars:,}")
    print(f"  Durata ~    {info.estimated_duration_minutes:.0f} minuti")
    print(f"{'─'*60}")
    for ch in info.chapters:
        est = ch.word_count / WORDS_PER_MINUTE
        print(f"  {ch.index:3d}. {ch.title[:45]:<45s} {ch.word_count:>6,} parole  ~{est:.0f} min")
    print(f"{'═'*60}\n")
