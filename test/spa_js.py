"""Sorgente JavaScript della SPA per i test statici: i file di static/js/app/
uniti nell'ordine in cui html_tail.html li carica. Chi cerca una funzione non
deve sapere in quale file sta."""
import functools
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAIL = ROOT / "templates" / "_fragments" / "html_tail.html"


def spa_files():
    """Percorsi (relativi alla radice del repo) nell'ordine di caricamento."""
    nomi = re.findall(r'src="/(static/js/app/[^"?]+)', TAIL.read_text(encoding="utf-8"))
    assert nomi, "html_tail.html non carica i file della SPA"
    return nomi


@functools.lru_cache(maxsize=1)
def spa_js():
    return "".join((ROOT / f).read_text(encoding="utf-8") for f in spa_files())
