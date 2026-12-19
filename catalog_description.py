"""catalog_description — bozze AI per la console del catalogo gratuito:
presentazione di un libro (spec console D12, 18/12/2026) e scheda di un
libro nuovo da metadati, fatti di Wikidata e frontespizio (18/12/2026).

Stesso LLM dell'ottimizzazione (`llm_client`), una chiamata sola, solo su
clic dell'admin: le bozze si rileggono e si correggono prima di usarle.
Modulo foglia di servizio: non importa `audiobook_app` ne' `generation_engine`.
"""
import re

import llm_client

MAX_EXCERPT_CHARS = 6000
# Inizi dei capitoli oltre il primo: in una raccolta l'inizio del testo fa
# vedere solo il primo racconto (Amok di Zweig, 19/12/2026).
MAX_CHAPTER_TITLES = 120
MAX_CHAPTER_STARTS = 24
CHAPTER_START_CHARS = 1500
CHAPTER_STARTS_TOTAL_CHARS = 12000
MAX_TOKENS = 900
TIMEOUT_S = 90
MIN_WORDS, MAX_WORDS = 120, 200

LANG_NAMES = {"it": "italiano", "en": "inglese", "de": "tedesco", "fr": "francese", "es": "spagnolo",
              "pt": "portoghese", "nl": "olandese"}
# Ultima frase di un libro tradotto: la scrive il codice nella lingua del libro,
# perche' chiesta al modello usciva con la parola italiana («Der Audiolibro»,
# 19/12/2026) o con le congiunzioni della scheda («Alzir Hella e Olivier Bournac»).
TRANSLATION_CLOSING = {"it": "L'audiolibro legge la traduzione di {}.",
                       "en": "The audiobook reads the translation by {}.",
                       "de": "Das Hörbuch liest die Übersetzung von {}.",
                       "fr": "Le livre audio lit la traduction française de {}.",
                       "es": "El audiolibro lee la traducción de {}.",
                       "pt": "O audiolivro lê a tradução de {}.",
                       "nl": "Het luisterboek leest de vertaling van {}."}
AND_WORDS = {"it": "e", "en": "and", "de": "und", "fr": "et", "es": "y", "pt": "e", "nl": "en"}
UNKNOWN_TRANSLATOR = re.compile(r"(?i)\b(anon\w*|sconosciut\w*|unknown|ignot\w*)\b")

SYSTEM = (
    "Scrivi la presentazione di un libro di pubblico dominio letto ad alta voce, per un catalogo gratuito. "
    f"Lunghezza: fra {MIN_WORDS} e {MAX_WORDS} parole, in due o tre paragrafi di prosa, senza titoli, "
    "elenchi, markdown o virgolette intorno al testo. Lingua: quella indicata, con il tono di una "
    "quarta di copertina sobria. Il primo paragrafo apre sulla situazione iniziale del libro, il "
    "secondo racconta lo sviluppo senza svelare il finale, l'ultimo, breve, dice chi l'ha scritto e "
    "quando. Non parlare di registrazione, traduzione, edizione o ascolto: lo aggiunge il catalogo. Niente "
    "inviti ne' frasi di circostanza in chiusura. I titoli dei singoli testi vanno fra le virgolette in "
    "uso in quella lingua. Se i titoli e gli inizi dei capitoli mostrano una raccolta di "
    "racconti, novelle, saggi o poesie distinti, presenta la raccolta: di' quanti testi contiene e "
    "dedica qualche parola a piu' d'uno, citandone i titoli, senza ridurla al primo. Usa solo i dati e "
    "gli estratti forniti e quello che e' noto con certezza dell'opera: niente date, premi o giudizi "
    "inventati. Non dedurre la trama da un titolo: cio' che non risulta dagli estratti e non e' certo si "
    "lascia fuori. Non nominare mai la sintesi vocale, i modelli o i fornitori usati per produrre l'audio."
)


def _cut(text, cap):
    """I primi `cap` caratteri, spazi ridotti, senza spezzare l'ultima parola."""
    flat = " ".join((text or "").split())
    if len(flat) <= cap:
        return flat
    head = flat[:cap + 1].rsplit(" ", 1)[0][:cap]
    return head + "…"


def _spread(items, n):
    """Al piu' `n` elementi a distanza regolare, primo e ultimo compresi."""
    if len(items) <= n:
        return list(items)
    return [items[round(i * (len(items) - 1) / (n - 1))] for i in range(n)]


def _chapters_block(chapters, opening):
    """Indice dei capitoli e inizio di quelli che l'apertura non mostra gia'; ""
    con meno di due capitoli. `chapters`: [{"title", "excerpt"}]."""
    rows = [(_cut(str(c.get("title") or ""), 200), " ".join(str(c.get("excerpt") or "").split()))
            for c in chapters or [] if isinstance(c, dict)]
    if len(rows) < 2:
        return ""
    numbered = [(i, title or "(senza titolo)", text) for i, (title, text) in enumerate(rows, 1)]
    out = [f"Capitoli, in ordine di lettura ({len(rows)}):"]
    out += [f"{i}. {title}" for i, title, _ in numbered[:MAX_CHAPTER_TITLES]]
    if len(rows) > MAX_CHAPTER_TITLES:
        out.append(f"(altri {len(rows) - MAX_CHAPTER_TITLES})")
    flat = " ".join(opening.split())
    hidden = _spread([r for r in numbered if r[2] and r[2][:80] not in flat], MAX_CHAPTER_STARTS)
    if hidden:
        share = min(CHAPTER_START_CHARS, CHAPTER_STARTS_TOTAL_CHARS // len(hidden))
        out += ["", "Inizio di altri capitoli:"]
        out += [f"\n[{i}. {title}]\n{_cut(text, share)}" for i, title, text in hidden]
    return "\n".join(out)


def _lang(meta):
    return str(meta.get("lang") or "it")[:2].lower()


def translation_closing(meta):
    """Ultima frase col traduttore nella lingua del libro; "" senza traduttore,
    con uno ignoto o in una lingua senza formula. La scheda unisce i nomi con «e»."""
    lang, name = _lang(meta), " ".join(str(meta.get("translator") or "").split())
    if not name or lang not in TRANSLATION_CLOSING or UNKNOWN_TRANSLATOR.search(name):
        return ""
    text = TRANSLATION_CLOSING[lang].format(name.rstrip(".").replace(" e ", f" {AND_WORDS[lang]} "))
    return re.sub(r"\bde (?=[AEIOUYÀÂÉÈÊÎÔŒ])", "d'", text) if lang == "fr" else text


def build_prompt(meta, excerpt, chapters=None):
    """Messaggio utente: dati del libro, inizio del testo letto e, se ci sono,
    titoli e inizi dei capitoli."""
    lang = _lang(meta)
    rows = [("Lingua della presentazione", LANG_NAMES.get(lang, lang)),
            ("Titolo", meta.get("title")), ("Autore", meta.get("author")),
            ("Anni dell'autore", meta.get("author_years")),
            ("Prima pubblicazione", meta.get("first_published")),
            ("Traduttore", meta.get("translator")), ("Edizione, solo per contesto", meta.get("edition"))]
    head = "\n".join(f"{k}: {v}" for k, v in rows if v not in (None, ""))
    text = (excerpt or "").strip()[:MAX_EXCERPT_CHARS]
    block = _chapters_block(chapters, text)
    return f"{head}\n\nInizio del testo letto:\n\n{text}" + (f"\n\n{block}" if block else "")


def draft(meta, excerpt, chapters=None, *, llm=None):
    """Bozza della presentazione, testo semplice, con la frase sulla traduzione
    in coda. RuntimeError senza LLM; le eccezioni dell'SDK passano al chiamante."""
    if not (meta or {}).get("title"):
        raise ValueError("title required")
    text = llm_client.chat_once(SYSTEM, build_prompt(meta, excerpt, chapters), max_tokens=MAX_TOKENS,
                                timeout=TIMEOUT_S, temperature=0.4, llm=llm)
    text = llm_client.strip_fences(text).strip().strip('"').strip()
    return f"{text} {translation_closing(meta)}".strip() if text else ""


# --- scheda di un libro nuovo ------------------------------------------------------

RECORD_EXCERPT_CHARS = 4000
RECORD_MAX_TOKENS = 700
RECORD_TIMEOUT_S = 60
FORMS = ("prosa", "versi", "teatro", "misto")
YEAR_KEYS = ("author_born", "author_died", "translator_born", "translator_died", "first_published")
TEXT_KEYS = {"title": 200, "author_name": 200, "translator_name": 200, "edition": 300, "notes": 400}
RECORD_KEYS = (*TEXT_KEYS, *YEAR_KEYS, "author_sex", "form", "archaic_language", "uncertain")

RECORD_SYSTEM = (
    "Compili la scheda di un libro di pubblico dominio per un catalogo di audiolibri. Ricevi i fatti "
    "gia' noti (metadati dell'ebook e Wikidata) e l'inizio del testo, frontespizio compreso. Rispondi "
    "solo con un oggetto JSON con queste chiavi: title; author_name; author_sex (\"f\", \"m\" o null); "
    "author_born; author_died; translator_name (null se il testo non e' una traduzione); "
    "translator_born; translator_died; first_published (anno della prima pubblicazione dell'opera "
    "originale, non dell'edizione trascritta); edition (editore, citta' e anno dell'edizione trascritta "
    "se il frontespizio li dice, altrimenti stringa vuota); form (\"prosa\", \"versi\", \"teatro\" o "
    "\"misto\"); archaic_language (true se il testo e' in una forma antica della lingua, faticosa per "
    "chi ascolta oggi); uncertain (elenco delle chiavi di cui non sei sicuro); notes (al piu' due frasi "
    "in italiano per l'amministratore). Gli anni sono numeri interi. I fatti forniti sono affidabili: "
    "ricopiali, e se ti sembrano sbagliati lasciali e spiegalo in notes. Non inventare: un anno che non "
    "conosci con certezza va a null e la sua chiave in uncertain."
)


class BadAnswer(Exception):
    """Risposta dell'LLM senza un oggetto JSON utilizzabile."""


def build_record_prompt(facts, excerpt):
    """Messaggio utente: fatti noti (chiave: valore) e inizio del testo."""
    rows = [f"{k}: {v}" for k, v in (facts or {}).items() if v not in (None, "", [], {})]
    text = (excerpt or "").strip()[:RECORD_EXCERPT_CHARS]
    return "Fatti noti:\n" + ("\n".join(rows) or "nessuno") + f"\n\nInizio del testo:\n\n{text}"


def _year(value):
    if isinstance(value, bool):
        return None
    try:
        year = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return year if 1000 <= year <= 2100 else None


def clean_record(obj):
    """Solo le chiavi attese, con i tipi attesi: il resto si scarta."""
    out = {}
    for key, cap in TEXT_KEYS.items():
        value = obj.get(key)
        out[key] = str(value).strip()[:cap] if isinstance(value, (str, int, float)) else ""
    for key in YEAR_KEYS:
        out[key] = _year(obj.get(key))
    out["author_sex"] = obj.get("author_sex") if obj.get("author_sex") in ("f", "m") else None
    out["form"] = obj.get("form") if obj.get("form") in FORMS else ""
    out["archaic_language"] = obj.get("archaic_language") is True
    uncertain = obj.get("uncertain") if isinstance(obj.get("uncertain"), list) else []
    out["uncertain"] = [k for k in uncertain if k in RECORD_KEYS]
    return out


def draft_record(facts, excerpt, *, llm=None):
    """Bozza della scheda (dict di `RECORD_KEYS`). ValueError senza titolo ne'
    testo, RuntimeError senza LLM, BadAnswer su una risposta non JSON; le
    eccezioni dell'SDK passano al chiamante."""
    facts = facts if isinstance(facts, dict) else {}
    if not facts.get("title") and not (excerpt or "").strip():
        raise ValueError("title or excerpt required")
    raw = llm_client.chat_once(RECORD_SYSTEM, build_record_prompt(facts, excerpt),
                               max_tokens=RECORD_MAX_TOKENS, timeout=RECORD_TIMEOUT_S, temperature=0.0,
                               json_mode=True, llm=llm)
    obj = llm_client.extract_json_object(raw)
    if obj is None:
        raise BadAnswer("no JSON object")
    return clean_record(obj)
