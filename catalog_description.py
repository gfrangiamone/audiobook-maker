"""catalog_description — bozza AI della presentazione di un libro del catalogo
gratuito, per la console del catalogo (spec console D12, 18/12/2026).

Stesso LLM dell'ottimizzazione (`llm_client`), una chiamata sola, solo su
clic dell'admin: la bozza si rilegge e si corregge prima di pubblicarla.
Modulo foglia di servizio: non importa `audiobook_app` ne' `generation_engine`.
"""
import llm_client

MAX_EXCERPT_CHARS = 6000
MAX_TOKENS = 900
TIMEOUT_S = 90
MIN_WORDS, MAX_WORDS = 120, 200

LANG_NAMES = {"it": "italiano", "en": "inglese", "de": "tedesco", "fr": "francese", "es": "spagnolo",
              "pt": "portoghese", "nl": "olandese"}

SYSTEM = (
    "Scrivi la presentazione di un audiolibro di pubblico dominio per un catalogo gratuito. "
    f"Lunghezza: fra {MIN_WORDS} e {MAX_WORDS} parole, in due o tre paragrafi di prosa, senza titoli, "
    "elenchi, markdown o virgolette intorno al testo. Lingua: quella indicata, con il tono di una "
    "quarta di copertina sobria. Il primo paragrafo apre sulla situazione iniziale del libro, il "
    "secondo racconta lo sviluppo senza svelare il finale, l'ultimo dice chi l'ha scritto, quando e, "
    "se indicata, quale traduzione o edizione legge l'audiolibro. Usa solo i dati e l'estratto forniti "
    "e quello che e' noto con certezza dell'opera: niente date, premi o giudizi inventati. Non nominare "
    "mai la sintesi vocale, i modelli o i fornitori usati per produrre l'audio."
)


def build_prompt(meta, excerpt):
    """Messaggio utente: dati del libro e l'inizio del testo letto."""
    lang = str(meta.get("lang") or "it")[:2].lower()
    rows = [("Lingua della presentazione", LANG_NAMES.get(lang, lang)),
            ("Titolo", meta.get("title")), ("Autore", meta.get("author")),
            ("Anni dell'autore", meta.get("author_years")),
            ("Prima pubblicazione", meta.get("first_published")),
            ("Traduttore", meta.get("translator")), ("Edizione letta", meta.get("edition"))]
    head = "\n".join(f"{k}: {v}" for k, v in rows if v not in (None, ""))
    text = (excerpt or "").strip()[:MAX_EXCERPT_CHARS]
    return f"{head}\n\nInizio del testo letto nell'audiolibro:\n\n{text}"


def draft(meta, excerpt, *, llm=None):
    """Bozza della presentazione, testo semplice. RuntimeError senza LLM; le
    eccezioni dell'SDK passano al chiamante."""
    if not (meta or {}).get("title"):
        raise ValueError("title required")
    text = llm_client.chat_once(SYSTEM, build_prompt(meta, excerpt), max_tokens=MAX_TOKENS,
                                timeout=TIMEOUT_S, temperature=0.4, llm=llm)
    return llm_client.strip_fences(text).strip().strip('"').strip()
