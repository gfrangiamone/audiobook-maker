"""Le etichette del pannello VoxCPM esistono in tutte le lingue dell'interfaccia.

Il ripiego della SPA e' l'inglese: una chiave mancante non si vede dai log, la
legge l'utente. Per questo la copertura si verifica lingua per lingua.
"""
import re
from pathlib import Path

from test import i18n_ui
from test.spa_js import spa_js

ROOT = Path(__file__).resolve().parents[1]
JS = spa_js()

DEVANAGARI = re.compile(r"[ऀ-ॿ]")

CHIAVI_PANNELLO = [
    "lbl_model_voxcpm",
    "voxcpm_sample_title", "voxcpm_sample_hint", "voxcpm_sample_listen",
    "voxcpm_demo_common", "voxcpm_demo_styled", "voxcpm_demo_hint",
]
# Snapshot dei caratteri del catalogo al 2026-08-28. NON e' un requisito:
# serve solo a verificare che il dizionario copra le lingue in modo
# uniforme. Nessun test confronta questa lista con voices.json (D10).
CHIAVI_PERSONA = [
    "persona_audiobook_slow", "persona_bright_lively", "persona_casual_drawl",
    "persona_deep_adventure", "persona_elder_sage", "persona_grave_narrator",
    "persona_intimate", "persona_neutral_pro", "persona_poised_dry",
    "persona_warm_pro", "persona_warm_young", "persona_weathered",
    # catalogo Gemini, 3 ottobre 2026
    "persona_professor", "persona_elder", "persona_young",
    "persona_fairytale",
    # voci energiche, 6 dicembre 2026
    "persona_communicator", "persona_adventure",
]


def test_le_etichette_del_pannello_ci_sono_in_tutte_le_lingue():
    for k in CHIAVI_PANNELLO:
        i18n_ui.valori(k)


def test_le_chiavi_del_carattere_sono_sparite():
    # §17.4: la combo CARATTERE non esiste piu'; le sue chiavi non devono
    # sopravviverle nel dizionario, dove sembrerebbero ancora in uso.
    assert "lbl_character" not in i18n_ui.tutto()
    assert "character_all" not in i18n_ui.tutto()


def test_i_caratteri_noti_sono_tradotti_in_tutte_le_lingue():
    for k in CHIAVI_PERSONA:
        i18n_ui.valori(k)


def test_le_traduzioni_non_sono_la_chiave_tecnica():
    # Una traduzione uguale alla chiave sarebbe peggio di nessuna traduzione:
    # passerebbe il test sopra fingendo un lavoro non fatto.
    for k in CHIAVI_PERSONA:
        for lang, testo in i18n_ui.valori(k).items():
            assert testo.strip(), f"{lang}.{k} vuota"
            assert testo != k.replace("persona_", "").replace("_", "-")


def test_la_traduzione_ricade_e_non_si_rompe():
    # §5.2: dizionario -> stringhe del catalogo -> chiave. Un carattere nuovo
    # non deve richiedere un rilascio.
    i = JS.find("function _voxcpmPersonaLabel")
    assert i != -1
    corpo = JS[i:i + 800]
    assert "persona_" in corpo
    assert "persona_role" in corpo   # l'anello di mezzo
    assert "return" in corpo


def test_gli_accenti_si_traducono_senza_elenchi():
    # 38 varianti oggi, ignote domani: l'etichetta viene dal browser, non da
    # 38 righe per lingua.
    i = JS.find("function _voxcpmLocaleLabel")
    assert i != -1
    corpo = JS[i:i + 600]
    assert "Intl.DisplayNames" in corpo
    assert "catch" in corpo          # ricaduta sul codice grezzo
    assert "_voxcpmLocaleLabel(" in JS.split("function _voxcpmLocaleLabel")[0] \
        or "_voxcpmLocaleLabel(loc)" in JS


def test_il_dizionario_dei_caratteri_non_e_in_app_js():
    # D10: le chiavi stanno nelle traduzioni, l'elenco di cosa esiste sta nel
    # catalogo. app.js non deve contenere ne' l'uno ne' l'altro.
    for cablato in ("warm-young", "audiobook-slow", "elder-sage"):
        assert cablato not in JS


def test_hi_e_davvero_in_devanagari():
    # "presente" non basta: una riga placeholder in ASCII (o una copia
    # dell'inglese) passerebbe test_i_caratteri_noti_sono_tradotti... senza
    # essere una traduzione in hindi. Ogni chiave hi.* deve contenere almeno
    # un carattere Devanagari (U+0900-U+097F).
    for k in CHIAVI_PANNELLO + CHIAVI_PERSONA:
        if k == "lbl_model_voxcpm":
            continue  # nome di prodotto (§17.4): identico in tutte le lingue
        testo = i18n_ui.ui("hi")[k]
        assert DEVANAGARI.search(testo), f"hi.{k} non e' in Devanagari: {testo!r}"
