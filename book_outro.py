"""book_outro — frase di chiusura letta in coda a ogni audiolibro.

Tutti i libri, gratuiti e PREMIUM, finiscono con una frase nella lingua del
libro: «Hai ascoltato <titolo> di <autore>, generato con audiobook maker punto
com. Visita il nostro sito per generare i tuoi audiolibri preferiti.». Testi per
lingua in `i18n/book_outro.json` (`with_author`, `no_author`, segnaposto
`{title}` e `{author}`); una lingua che non c'e' esce senza frase.

La frase non ha un audio suo: `chapter` la da' come capitolo in piu' da
mettere in fondo al piano dei chunk, cosi' la legge lo stesso motore del libro
con la stessa voce, velocita', stile e accento, e il silenzio d'inizio
capitolo (3 s) la separa dall'ultimo capitolo. L'assemblaggio la incolla
all'ultimo capitolo vero: nessun capitolo M4B e nessun file dello ZIP suo.
I caratteri della frase non entrano nel prezzo, calcolato sul piano del libro.

Solo per i libri generati quasi interi (`covers_book`: piu' della meta' dei
capitoli, ultimo capitolo del libro compreso, cosi' la frase cade sulla fine
vera e non su quella della prima parte di un libro generato a pezzi): chi genera un capitolo alla volta, magari con voci diverse, non
deve sentire la frase in coda a ogni capitolo. Nel dubbio (capitoli del libro
non noti) la frase non si mette: meglio una volta di meno che una di troppo
(decisione utente 21/12/2026).

Il catalogo gratuito sceglie i capitoli uno a uno (fuori colophon, indici e
note, spesso proprio in fondo) e ha titolo e autore curati in scheda, mentre
gli EPUB dicono «graf Leo Tolstoy» o «Der Prozess: Roman»: la sua istanza
dichiara il libro nella richiesta (`declare`), mai in produzione.
"""
import re

import i18n
from book_model import Chapter
from env_utils import env_bool, env_str, is_public_https_url

# Titolo del capitolo nel piano (mai letto: `synthetic_title`).
CHAPTER_TITLE = "audiobook-maker.com"
# Chiave dei blocchi del piano che leggono la frase.
PLAN_KEY = "outro"
# Chiave del job: capitoli del libro intero, quando `job["info"]` e' gia' la
# selezione (recovery).
TOTAL_KEY = "book_chapters_total"
# Chiave del job: indice dell'ultimo capitolo del libro intero, come sopra.
LAST_KEY = "book_last_chapter"
# Chiave del job: titolo e autore da leggere al posto di quelli del file.
NAMES_KEY = "book_outro_names"
# Segnaposto dei parser per metadati mancanti: non si leggono.
_PLACEHOLDERS = {"", "sconosciuto", "unknown", "anonimo", "anonymous"}
# Un titolo o un autore piu' lungo si taglia a parola intera.
_MAX_FIELD_CHARS = 200


def enabled():
    return env_bool("ABM_BOOK_OUTRO_ENABLE", True)


def declare(job, value, selected):
    """Campo `book_outro` di una richiesta di generazione, scritto sul job:
    `{"title", "author"}` = i capitoli `selected` sono il libro intero e si
    chiama cosi'; `False` = niente frase (correzione di pochi capitoli).
    Assente, malformato o in produzione: valgono le regole di `covers_book`."""
    if is_public_https_url(env_str("ABM_BASE_URL")):
        return
    if value is False:
        job.update({TOTAL_KEY: 0, LAST_KEY: None, NAMES_KEY: None})
        return
    indici = {i for i in (selected or []) if _int(i) is not None}
    if isinstance(value, dict) and indici:
        job.update({TOTAL_KEY: len(indici), LAST_KEY: max(indici),
                    NAMES_KEY: {k: _field(value.get(k)) for k in ("title", "author")}})


def _field(value):
    """Titolo/autore da leggere: spazi compattati, tagliato a
    `_MAX_FIELD_CHARS`; "" se manca o e' un segnaposto."""
    s = re.sub(r"\s+", " ", str(value or "")).strip()
    if s.lower() in _PLACEHOLDERS:
        return ""
    if len(s) > _MAX_FIELD_CHARS:
        s = s[:_MAX_FIELD_CHARS].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return s


def text(lang, title, author, engine=""):
    """La frase nella lingua `lang`, o "" (lingua senza testo, titolo mancante).

    `spoken.<motore>` della lingua sostituisce pezzi del testo con la grafia
    che quel motore pronuncia bene: solo nel modello, mai nel titolo o
    nell'autore. Edge in italiano, spagnolo e francese storpia
    «audiobook maker», e in molte lingue non fa pausa dopo «com.»: serve un
    secondo punto (in thailandese, senza punto, una lineetta). Prove del 22/12/2026."""
    entry = i18n.load("book_outro").get(i18n.norm_lang(lang))
    title, author = _field(title), _field(author)
    if not isinstance(entry, dict) or not title:
        return ""
    tpl = entry.get("with_author" if author else "no_author") or ""
    for scritto, letto in ((entry.get("spoken") or {}).get(engine) or {}).items():
        tpl = tpl.replace(scritto, letto)
    return tpl.format(title=title, author=author) if tpl else ""


def chapter(info, langs, engine="", names=None):
    """Il capitolo della frase da mettere dopo l'ultimo di `info`, nella
    prima lingua di `langs` che ha un testo, con le grafie del motore
    `engine`; None se non va messo. `names`: titolo e autore dichiarati
    (`declare`), al posto di quelli di `info`."""
    if not enabled() or not getattr(info, "chapters", None):
        return None
    names = names or {"title": getattr(info, "title", ""), "author": getattr(info, "author", "")}
    for lang in langs:
        t = text(lang, names.get("title"), names.get("author"), engine)
        if t:
            return Chapter(index=max(c.index for c in info.chapters) + 1,
                           title=CHAPTER_TITLE, text=t, synthetic_title=True)
    return None


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def covers_book(selected, total, last):
    """True se gli indici `selected` sono piu' della meta' dei `total`
    capitoli del libro e comprendono `last`, il suo ultimo capitolo. Totale o
    ultimo capitolo ignoti o incoerenti: False."""
    sel = {i for i in (selected or []) if _int(i) is not None}
    total = _int(total) or 0
    return (_int(last) is not None and last in sel
            and 0 < len(sel) <= total and len(sel) * 2 > total)


def book_shape(job):
    """(capitoli, indice dell'ultimo capitolo) del libro intero: dalle chiavi
    `TOTAL_KEY`/`LAST_KEY` se il job le ha, altrimenti da `job["info"]` (il
    libro intero: la selezione e' una copia). (0, None) se ignoto: chiavi
    presenti ma non valide non ricadono su `job["info"]`, che nel recovery e'
    gia' la selezione."""
    if TOTAL_KEY in job or LAST_KEY in job:
        total, last = _int(job.get(TOTAL_KEY)), _int(job.get(LAST_KEY))
        return (total, last) if total and total > 0 and last is not None else (0, None)
    indici = [_int(getattr(c, "index", None))
              for c in (getattr(job.get("info"), "chapters", None) or [])]
    if not indici or None in indici:
        return 0, None
    return len(indici), max(indici)


def is_outro(block):
    return bool(block.get(PLAN_KEY))
