"""Testi dell'interfaccia (SPA) lato server: `i18n/ui/<lang>.json`.

Un file per lingua, chiavi piatte (piu' `langs`, i nomi delle lingue dei
libri). Da qui escono:
  - il JS che la home incorpora: `const L={}` con la sua lingua e l'inglese
    di ripiego (`i18n_page_js`); le altre lingue arrivano da /i18n/<lang>.js
    quando l'utente cambia lingua (`i18n_lang_js`, setLang in
    static/js/app/core.js). A ogni lingua si aggiunge `seo`, i metadati della
    home (content/seo/meta.json) che static/js/app/seo.js rimette al cambio;
  - i testi gia' scritti nell'HTML (`prefill_seo_text`). La home ha elementi
    `data-t` vuoti che `applyI18n()` riempie dopo il caricamento: senza
    questo passaggio i crawler che non eseguono JS li vedono vuoti e la pagina
    cresce sotto gli occhi di chi legge (Cumulative Layout Shift). Il server li
    riempie con lo stesso testo del client (lingua, poi inglese) e il client li
    riscrive identici.
"""
from __future__ import annotations

from html import escape as _esc
import json
import re

from content_store import content_json
import i18n

UI: dict[str, dict] = {lang: i18n.load(f"ui/{lang}") for lang in i18n.LANGS}
SEO_TEXT: dict[str, dict[str, str]] = {
    lang: {k: v for k, v in testi.items() if isinstance(v, str)} for lang, testi in UI.items()}
_SEO_META = content_json("seo", "meta.json")
_SEO_CLIENT_KEYS = ("title", "desc", "kw", "ld_name", "features")


def _js(obj) -> str:
    """JSON incorporabile in uno <script>: `</` chiuderebbe il tag."""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def i18n_lang_js(lang: str) -> str | None:
    """I testi di una lingua, serviti anche come /i18n/<lang>.js; None se la
    lingua non e' del sito."""
    if lang not in UI:
        return None
    seo = {k: _SEO_META[lang][k] for k in _SEO_CLIENT_KEYS if k in _SEO_META.get(lang, {})}
    return f"L.{lang}={_js({**UI[lang], 'seo': seo})};\n"


def page_langs(lang: str) -> list[str]:
    """Lingue incorporate nella home di `lang`: la sua e l'inglese di ripiego."""
    return [lang] if lang == "en" else [lang, "en"]


def i18n_page_js(lang: str) -> str:
    return "const L={};\n" + "".join(i18n_lang_js(lc) for lc in page_langs(lang))


def langs_js() -> str:
    """`ABM_LANGS`: il registro delle lingue per il client (bandiera del
    selettore, hreflang)."""
    return "const ABM_LANGS=" + _js([
        {"code": code, "name": info["name"], "flag": info["flag"], "hreflang": info["hreflang"]}
        for code, info in i18n.LANG_INFO.items()]) + ";\n"


def lang_options_html(lang: str) -> str:
    """Voci del selettore della lingua (html_head.html), una per lingua."""
    return "\n".join(
        f'          <div class="lang-option{" active" if code == lang else ""}" role="option" '
        f'aria-selected="{"true" if code == lang else "false"}" data-lang="{code}" '
        f'onclick="selectLang(\'{code}\')" onkeydown="handleLangOptionKey(event,\'{code}\')" '
        f'tabindex="-1"><span class="flag">{info["flag"]}</span>{info["name"]}</div>'
        for code, info in i18n.LANG_INFO.items())


# Any empty element carrying a data-t / data-t-html attribute:
# <tag … data-t="KEY" …></tag>. `\sdata-t(-html)?="` excludes data-t-title
# and data-t-ph, which translate attributes and stay client-only. Elements
# that already have content are never touched.
_EMPTY_RE = re.compile(r'<([a-z][a-z0-9]*)(\s[^<>]*?)></\1>')
_KEY_RE = re.compile(r'\sdata-t(-html)?="([^"]+)"')
_FAQ_RE = re.compile(r'\sclass="[^"]*\bfaq-answer\b')
_HTML_RE = re.compile(r"<[a-z][\s\S]*>", re.I)
_RAW_BLOCK_RE = re.compile(r"(<(?:script|style)\b[^>]*>.*?</(?:script|style)>)", re.S | re.I)


def prefill_seo_text(html: str, lang: str) -> str:
    """Inject server-side text into empty data-t placeholders for `lang`.

    Mirrors `applyI18n()`: `lang` first, English fallback, text escaped.
    Written as HTML, like the client does, are `data-t-html` values and
    `.faq-answer` values holding links: both come from i18n/ui/, never
    from users. Unknown keys stay empty so a typo never breaks the page."""
    table = SEO_TEXT.get(lang) or {}
    fallback = SEO_TEXT.get("en") or {}
    if not table and not fallback:
        return html

    def _fill(m: "re.Match[str]") -> str:
        tag, attrs = m.group(1), m.group(2)
        k = _KEY_RE.search(attrs)
        if not k:
            return m.group(0)
        text = table.get(k.group(2))
        if text is None:
            text = fallback.get(k.group(2))
        if not text:
            return m.group(0)
        if k.group(1):
            body = text
        elif _FAQ_RE.search(attrs):
            body = text if _HTML_RE.search(text) else _esc(text).replace("\n", "<br>")
        else:
            body = _esc(text, quote=False)
        return f"<{tag}{attrs}>{body}</{tag}>"

    # Inline <script>/<style> blocks are copied untouched: markup inside a JS
    # string must not get text injected into it.
    parts = _RAW_BLOCK_RE.split(html)
    for i in range(0, len(parts), 2):
        parts[i] = _EMPTY_RE.sub(_fill, parts[i])
    return "".join(parts)
