# test/test_phone_layout_css.py
"""Wizard compatto su telefono: un solo blocco CSS, soglia 640px.

Le regole mobile erano sparse su quattro soglie, meta' per elementi spariti e
meta' sovrascritte piu' in basso nel file.
"""
import re
from pathlib import Path

from test.test_app_js_progress_resilience import APP, _extract_fn

CSS = Path("static/css/style.css").read_text(encoding="utf-8")
PHONE = CSS[CSS.index("═══ TELEFONO ═══"):CSS.index("─── LIVE STATS & MODAL")]


def _rule(css, selector):
    """Corpo dell'unica regola che ha esattamente quel selettore."""
    found = re.findall(r"^\s*%s\{([^}]*)\}" % re.escape(selector), css, re.M)
    assert len(found) == 1, (selector, len(found))
    return found[0]


def test_campi_a_16px_su_telefono_e_schermi_touch():
    # Sotto i 16px Safari su iOS ingrandisce la pagina al tocco del campo.
    # !important: alcuni campi hanno la misura inline o in una regola con id.
    assert "@media(max-width:640px),(pointer:coarse){" in PHONE
    assert _rule(PHONE, ":is(input,select,textarea)") == "font-size:16px!important"


def test_i_capitoli_li_scorre_la_pagina():
    assert "max-height:320px;overflow-y:auto" in _rule(CSS.replace(PHONE, ""), ".chapter-list-wiz")
    assert _rule(PHONE, ".chapter-list-wiz") == "max-height:none;overflow:visible"
    assert "position:sticky;top:var(--nav-h)" in _rule(PHONE, ".sel-bar")


def test_errore_capitoli_fisso_sopra_la_barra_e_tolto_alla_selezione():
    # Sticky: se non lo togliesse updateSelection resterebbe davanti all'elenco.
    assert "position:sticky;bottom:" in _rule(PHONE, "#p2info:not(:empty)")
    assert "'p2info'" in _extract_fn("updateSelection")


def test_testata_larga_quanto_la_pagina():
    # Un solo numero per margine della pagina e rientro della testata.
    assert "padding:0 var(--app-x)" in _rule(CSS.replace(PHONE, ""), ".app")
    assert "margin:0 calc(-1*var(--app-x))" in _rule(CSS.replace(PHONE, ""), ".hdr")
    assert "margin" not in _rule(PHONE, ".hdr")
    # In riga: sovrapposta copriva il nome quando compariva il bottone account.
    assert "position:static" in _rule(PHONE, ".toolbar")


def test_barra_dei_pulsanti_a_misura_di_dito():
    assert "min-height:44px" in _rule(PHONE, ".btn")


def test_niente_regole_mobile_per_elementi_spariti():
    for cls in ("col-title", "col-words", "bk-meta", "bk-info", "step-body", "voice-chip", "sv", "sb"):
        assert not re.search(r"\.%s[\s{,.:]" % cls, PHONE), cls
    assert "function updateSelection" in APP
