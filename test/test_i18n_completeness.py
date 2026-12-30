"""Testi dell'interfaccia completi in ogni lingua del sito (`i18n.LANGS`).

Una chiave che manca non rompe niente: la SPA ripiega sull'inglese in silenzio,
e l'utente legge una frase in inglese in mezzo alle altre."""
import re

import pytest

import i18n
from test import i18n_ui

SEGNAPOSTO = re.compile(r"\{\w+\}")
# Forma maschile dei tratti e delle personalita': c'e' solo dove la lingua la distingue.
_FACOLTATIVA = re.compile(r"^(trait|persona)_\w+_m$")


@pytest.mark.parametrize("lang", i18n.LANGS)
def test_stesse_chiavi_dell_inglese(lang):
    en, qui = set(i18n_ui.ui("en")), set(i18n_ui.ui(lang))
    assert sorted(en - qui) == [], "mancano"
    assert sorted(k for k in qui - en if not _FACOLTATIVA.match(k)) == [], "in piu'"
    assert set(i18n_ui.ui("en")["langs"]) == set(i18n_ui.ui(lang)["langs"])


@pytest.mark.parametrize("lang", i18n.LANGS)
def test_stessi_segnaposto_dell_inglese(lang):
    en = i18n_ui.testi("en")
    diversi = [k for k, v in i18n_ui.testi(lang).items()
               if k in en and set(SEGNAPOSTO.findall(v)) != set(SEGNAPOSTO.findall(en[k]))]
    assert diversi == []


@pytest.mark.parametrize("lang", i18n.LANGS)
def test_nessun_testo_vuoto(lang):
    assert [k for k, v in i18n_ui.testi(lang).items() if not v.strip()] == []


def test_le_etichette_premium_non_nominano_i_fornitori():
    for k in ("tab_voices_premium", "pay_premium_voices", "pay_text_ai_optimization"):
        for lang, testo in i18n_ui.valori(k).items():
            for nome in ("gemini", "deepseek", "openai", "google", "anthropic"):
                assert nome not in testo.lower(), (lang, k)
