"""Testi dell'interfaccia (i18n/ui/<lang>.json) per i test statici: chi
verifica una stringa non deve sapere come i file sono scritti ne' quante
lingue ci sono."""
import functools
import json
from pathlib import Path

import i18n

ROOT = Path(__file__).resolve().parents[1]
UI_DIR = ROOT / "i18n" / "ui"


@functools.lru_cache(maxsize=None)
def ui(lang):
    """Tutte le chiavi di una lingua, `langs` compresa."""
    return json.loads((UI_DIR / f"{lang}.json").read_text(encoding="utf-8"))


def valori(chiave):
    """{lingua: testo} di una chiave; fallisce se manca in una lingua."""
    mancano = [lg for lg in i18n.LANGS if chiave not in ui(lg)]
    assert not mancano, f"{chiave} manca in {mancano}"
    return {lg: ui(lg)[chiave] for lg in i18n.LANGS}


def testi(lang):
    """Solo le stringhe di una lingua, senza la tabella `langs`."""
    return {k: v for k, v in ui(lang).items() if isinstance(v, str)}


@functools.lru_cache(maxsize=None)
def tutto():
    """Il contenuto di tutti i file, per cercare una parola che non ci deve essere."""
    return "\n".join((UI_DIR / f"{lg}.json").read_text(encoding="utf-8") for lg in i18n.LANGS)
