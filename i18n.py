"""i18n — lingue dell'interfaccia e testi server-side.

Modulo foglia (solo stdlib). Prima: cinque loader identici dei file
`i18n/*.json`, quattro lookup con tre fallback diversi, cinque funzioni di
rilevamento lingua e ~55 copie di `.split("-")[0].lower()`.

- `LANG_INFO`: il registro delle lingue dell'interfaccia (SPA, pagine, email):
  una riga per lingua, e da qui derivano selettore, bandiere, hreflang,
  og:locale, rotte `/<lang>/` e traduzioni della community. `LANGS` ne sono i
  codici, nello stesso ordine. Aggiungere una lingua = una riga qui piu' i suoi
  testi (`test/test_i18n_completeness.py` elenca quelli che mancano).
- `norm_lang(code)`: 'it-IT' -> 'it', None -> '' (o `default`).
- `job_lang(job)`: lingua dell'utente di un job, per email e notifiche.
- `load(name)`: `i18n/<name>.json`, letto una volta; assente o corrotto -> {}
  con avviso, mai un'eccezione all'import.
- `ui(lang)`: testi dell'interfaccia, `i18n/ui/<lang>.json`.
- `pick(table, lang)`: testi della lingua con fallback PER CHIAVE su `en`
  (una chiave non tradotta esce in inglese, non vuota ne' con KeyError);
  `merge=False` restituisce il valore intero della lingua o del fallback.
- `browser_lang(accept_language)`: primo tag di Accept-Language, o con
  `ranked=True` il primo tag supportato in ordine di q.
- `choose_lang(candidates, supported)`: il primo candidato tradotto.
"""
import json
import re
import sys
from pathlib import Path

# Codice -> nome (nella lingua stessa, per il selettore), bandiera, codice
# hreflang / `<html lang>` (BCP 47), og:locale, locale PayPal, nome inglese per i
# prompt di traduzione.
LANG_INFO = {
    "it": {"name": "Italiano", "flag": "\U0001F1EE\U0001F1F9", "hreflang": "it",
           "og": "it_IT", "paypal": "it-IT", "english": "Italian"},
    "en": {"name": "English", "flag": "\U0001F1EC\U0001F1E7", "hreflang": "en",
           "og": "en_US", "paypal": "en-US", "english": "English"},
    "fr": {"name": "Français", "flag": "\U0001F1EB\U0001F1F7", "hreflang": "fr",
           "og": "fr_FR", "paypal": "fr-FR", "english": "French"},
    "es": {"name": "Español", "flag": "\U0001F1EA\U0001F1F8", "hreflang": "es",
           "og": "es_ES", "paypal": "es-ES", "english": "Spanish"},
    "de": {"name": "Deutsch", "flag": "\U0001F1E9\U0001F1EA", "hreflang": "de",
           "og": "de_DE", "paypal": "de-DE", "english": "German"},
    "zh": {"name": "中文", "flag": "\U0001F1E8\U0001F1F3", "hreflang": "zh-Hans",
           "og": "zh_CN", "paypal": "zh-CN", "english": "Chinese"},
    "hi": {"name": "हिन्दी", "flag": "\U0001F1EE\U0001F1F3", "hreflang": "hi",
           "og": "hi_IN", "paypal": "en-IN", "english": "Hindi (Devanagari script)"},
    "ja": {"name": "日本語", "flag": "\U0001F1EF\U0001F1F5", "hreflang": "ja",
           "og": "ja_JP", "paypal": "ja-JP", "english": "Japanese"},
    "ko": {"name": "한국어", "flag": "\U0001F1F0\U0001F1F7", "hreflang": "ko",
           "og": "ko_KR", "paypal": "ko-KR", "english": "Korean"},
}
LANGS = tuple(LANG_INFO)
I18N_DIR = Path(__file__).resolve().parent / "i18n"
_cache: dict = {}
_ACCEPT_RE = re.compile(r"([a-zA-Z]{2,3})(?:-[a-zA-Z0-9]+)*(?:;q=([0-9.]+))?")


def lang_field(field):
    """{lingua: valore} di un campo del registro, nell'ordine di `LANGS`."""
    return {code: info[field] for code, info in LANG_INFO.items()}


def norm_lang(code, default=""):
    """Codice lingua a due lettere, minuscolo, senza regione: 'it-IT' -> 'it'."""
    s = (str(code) if code is not None else "").strip()
    if not s:
        return default
    return s.split("-")[0].strip().lower() or default


def safe_lang(code, default="en", supported=LANGS):
    """`norm_lang` ristretto alle lingue supportate: tutto il resto da'
    `default`. Per i valori che arrivano dal client e finiscono in attributi
    HTML o literal JS (`<html lang>`, `notify_lang` del job, lingua del
    token di download): mai un valore libero in quei contesti (S4,
    2026-10-12)."""
    code = norm_lang(code, "")
    return code if code in supported else default


def job_lang(job):
    """Lingua dell'utente di un job (o del suo descrittore di recupero): quella
    scelta sul sito (`notify_lang`), poi quella del browser, poi l'inglese.
    Unica fonte per email, notifiche e pagine di download: con regole diverse
    da punto a punto lo stesso utente riceveva email in due lingue."""
    return choose_lang([norm_lang(job.get("notify_lang")), norm_lang(job.get("browser_lang"))], LANGS)


def load(name):
    """`i18n/<name>.json` come dict (cache per processo). Un file assente o
    illeggibile da' {} e un avviso: le pagine degradano in inglese/chiavi
    vuote invece di impedire l'avvio."""
    if name not in _cache:
        path = I18N_DIR / f"{name}.json"
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            _cache[name] = data if isinstance(data, dict) else {}
        except Exception as e:  # noqa: BLE001
            print(f"WARNING: Could not load i18n/{name}.json: {e}", file=sys.stderr, flush=True)
            _cache[name] = {}
    return _cache[name]


def ui(lang):
    """Testi dell'interfaccia (`i18n/ui/<lang>.json`), con ripiego inglese per
    chiave: per le pagine server che mostrano gli stessi testi della SPA."""
    return pick({code: load(f"ui/{code}") for code in ("en", norm_lang(lang)) if code in LANGS}, lang)


def pick(table, lang, *, fallback="en", merge=True, base=None):
    """Testi della lingua `lang` da `table` (lingua -> dict).

    `merge=True`: dict nuovo = `base` (se dato) + fallback + lingua, chiave
    per chiave. `merge=False`: `table[lang]` se la lingua esiste, altrimenti
    `table[fallback]` (il valore intero, qualunque tipo sia).
    """
    code = norm_lang(lang)
    if not merge:
        if code in table:
            return table[code]
        return table[fallback] if fallback in table else None
    out = dict(base or {})
    out.update(table.get(fallback) or {})
    if code and code != fallback:
        out.update(table.get(code) or {})
    return out


def browser_lang(accept_language, supported=None, *, ranked=False, default=""):
    """Lingua dall'header Accept-Language.

    `ranked=False`: il primo tag cosi' com'e' ('it-IT,en;q=0.8' -> 'it'),
    `default` se vuoto. `ranked=True`: i tag ordinati per q, il primo
    presente in `supported`; `default` se nessuno lo e'.
    """
    accept = accept_language or ""
    if not ranked:
        first = accept.split(",")[0].split(";")[0].strip()
        return norm_lang(first) if first else default
    tags = _ACCEPT_RE.findall(accept)
    tags.sort(key=lambda t: float(t[1]) if t[1] else 1.0, reverse=True)
    for tag, _q in tags:
        code = tag.lower()
        if supported is None or code in supported:
            return code
    return default


def choose_lang(candidates, supported, default="en"):
    """Il primo candidato non vuoto presente in `supported` (dict o insieme
    delle lingue tradotte), altrimenti `default`."""
    for cand in candidates:
        c = (cand or "").strip().lower()
        if c and c in supported:
            return c
    return default
