"""Tutti i testi per l'utente, visti allo stesso modo: `tabella(nome)` da'
{lingua: {percorso: testo}} per ogni file, qualunque sia la sua forma (lingua in
testa, in fondo o un file per lingua). Serve ai controlli che valgono per tutti."""
import functools
import json
from pathlib import Path

import i18n

ROOT = Path(__file__).resolve().parents[1]
UI = "i18n/ui"
# Gli annunci dentro l'audiolibro e le promozioni del catalogo hanno regole loro:
# i primi coprono anche lingue che il sito non ha, le seconde solo l'italiano.
PARLATI = ("i18n/book_outro.json", "i18n/free_intro.json")
FILE = (UI, *sorted(
    p.relative_to(ROOT).as_posix()
    for cartella in ("i18n", "content/seo", "content/guides", "content/guides/voice-cloning-audiobook")
    for p in (ROOT / cartella).glob("*.json")
    if p.name != "free_catalog_promos.json" and f"i18n/{p.name}" not in PARLATI))


def _foglie(nodo, percorso=()):
    if isinstance(nodo, (dict, list)):
        for k, v in (nodo.items() if isinstance(nodo, dict) else enumerate(nodo)):
            yield from _foglie(v, percorso + (str(k),))
    elif isinstance(nodo, str):
        yield percorso, nodo


@functools.lru_cache(maxsize=None)
def tabella(nome):
    if nome == UI:
        dati = {lg: json.loads((ROOT / UI / f"{lg}.json").read_text(encoding="utf-8")) for lg in i18n.LANGS}
    else:
        dati = json.loads((ROOT / nome).read_text(encoding="utf-8"))
    out = {lg: {} for lg in i18n.LANGS}
    for percorso, testo in _foglie(dati):
        lang = next((p for p in percorso if p in out), None)
        if lang:
            i = percorso.index(lang)
            out[lang][".".join(percorso[:i] + percorso[i + 1:])] = testo
    return out


def guide():
    """{(guida, lingua): percorso} delle guide scritte in HTML."""
    base = ROOT / "content" / "guides"
    return {(d.name, lg): d / f"{lg}.html" for d in sorted(base.iterdir())
            if d.is_dir() and (d / "en.html").is_file() for lg in i18n.LANGS}
