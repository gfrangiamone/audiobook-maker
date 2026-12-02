"""Voci edge tolte dall'elenco di Microsoft ma ancora servite (02/12/2026).

fr-FR e de-DE hanno perso in `list_voices()` le voci storiche (Rémi e
Vivienne fra queste), che pero' sintetizzano ancora: tornano in catalogo
finche' il controllo periodico le trova vive.
"""
import asyncio
import inspect

import pytest
from edge_tts.exceptions import ConnectionClosedBeforeAudio, NoAudioReceived

import audiobook_app
import edge_engine

VIVIENNE = "fr-FR-VivienneMultilingualNeural"
REMY = "fr-FR-RemyMultilingualNeural"
YVETTE = {"ShortName": "fr-FR-YvetteNeural", "Locale": "fr-FR", "Gender": "Female",
          "FriendlyName": "Microsoft Yvette Online (Natural) - French (France)"}


@pytest.fixture(autouse=True)
def _stato_pulito(monkeypatch):
    monkeypatch.delenv("ABM_EDGE_UNLISTED_VOICES", raising=False)
    monkeypatch.setattr(edge_engine, "_unlisted_dead", set())


def _ids(voices):
    return {v["ShortName"] for v in voices}


def test_le_voci_fuori_elenco_rientrano_nel_catalogo():
    out = edge_engine.with_unlisted([YVETTE])
    assert {VIVIENNE, REMY, "fr-FR-DeniseNeural", "de-DE-KatjaNeural"} <= _ids(out)
    viv = next(v for v in out if v["ShortName"] == VIVIENNE)
    assert viv["Locale"] == "fr-FR" and viv["Gender"] == "Female"


def test_una_voce_gia_elencata_non_si_duplica():
    elencata = dict(YVETTE, ShortName=VIVIENNE)
    out = edge_engine.with_unlisted([elencata])
    assert [v["ShortName"] for v in out].count(VIVIENNE) == 1


def test_la_lista_ricevuta_non_si_tocca():
    voci = [YVETTE]
    edge_engine.with_unlisted(voci)
    assert voci == [YVETTE]


def test_una_voce_spenta_esce_dal_catalogo():
    edge_engine._unlisted_dead.add(REMY)
    assert REMY not in _ids(edge_engine.with_unlisted([YVETTE]))
    assert VIVIENNE in _ids(edge_engine.with_unlisted([YVETTE]))


def test_l_interruttore_le_toglie_tutte(monkeypatch):
    monkeypatch.setenv("ABM_EDGE_UNLISTED_VOICES", "0")
    assert _ids(edge_engine.with_unlisted([YVETTE])) == {"fr-FR-YvetteNeural"}


def test_il_controllo_spegne_e_riaccende(monkeypatch):
    esiti = {REMY: False}

    async def _probe(voice, text):
        return esiti.get(voice, True)

    monkeypatch.setattr(edge_engine, "_probe_voice", _probe)
    assert asyncio.run(edge_engine.probe_unlisted()) == ([REMY], [])
    assert REMY in edge_engine._unlisted_dead
    esiti[REMY] = True
    assert asyncio.run(edge_engine.probe_unlisted()) == ([], [REMY])
    assert REMY not in edge_engine._unlisted_dead


def test_la_rete_giu_non_cambia_lo_stato(monkeypatch):
    edge_engine._unlisted_dead.add(REMY)

    async def _probe(voice, text):
        return None

    monkeypatch.setattr(edge_engine, "_probe_voice", _probe)
    assert asyncio.run(edge_engine.probe_unlisted()) == ([], [])
    assert edge_engine._unlisted_dead == {REMY}


class _Comm:
    """Sostituto di edge_tts.Communicate: ogni istanza consuma un esito."""
    esiti = []

    def __init__(self, text, voice):
        self.esito = _Comm.esiti.pop(0)

    async def stream(self):
        if isinstance(self.esito, Exception):
            raise self.esito
        if self.esito:
            yield {"type": "audio", "data": b"x" * self.esito}


@pytest.mark.parametrize("esiti, atteso", [
    ([1000], True),
    ([NoAudioReceived("no"), 500], True),
    ([NoAudioReceived("no")] * 3, False),
    ([0, 0, 0], False),
    ([OSError("403")] * 3, None),
    ([NoAudioReceived("no"), OSError("429"), NoAudioReceived("no")], None),
    # edge-tts 7.4.1: connessione chiusa prima dell'audio = rete, non voce spenta
    ([ConnectionClosedBeforeAudio("closed")] * 3, None),
])
def test_probe_di_una_voce(monkeypatch, esiti, atteso):
    _Comm.esiti = list(esiti)
    monkeypatch.setattr(edge_engine.edge_tts, "Communicate", _Comm)
    assert asyncio.run(edge_engine._probe_voice(VIVIENNE, "Bonjour.")) is atteso


def test_api_voices_le_mostra(monkeypatch):
    class _VM:
        voices = [YVETTE]

    async def _create():
        return _VM()

    monkeypatch.setattr(edge_engine.edge_tts.VoicesManager, "create", _create)
    voci = asyncio.run(audiobook_app._fetch_voices())
    fr = {v["id"]: v for v in voci["fr"]["voices"] if v.get("engine") == "edge"}
    assert VIVIENNE in fr and REMY in fr
    assert fr[VIVIENNE]["name"] == "VivienneMultilingual (FR)"


def test_il_ripiego_conosce_genere_e_locale_delle_voci_fuori_elenco(monkeypatch):
    monkeypatch.setattr(edge_engine, "_voice_catalog", [YVETTE])
    cat = asyncio.run(edge_engine._edge_voice_catalog())
    # Vivienne (donna) ripiega su una standard fr-FR femminile, non su Yves.
    assert edge_engine._pick_standard_voice(VIVIENNE, cat) in (
        "fr-FR-DeniseNeural", "fr-FR-EloiseNeural", "fr-FR-YvetteNeural")


def test_l_avvio_lancia_il_controllo():
    src = inspect.getsource(audiobook_app)
    assert "edge_engine.start_unlisted_probe(_invalidate_voices_cache)" in src


def test_intervallo_di_default_48_ore(monkeypatch):
    monkeypatch.delenv("ABM_EDGE_UNLISTED_PROBE_HOURS", raising=False)
    assert edge_engine.unlisted_probe_sec() == 48 * 3600
