"""Un capitolo intero: payload, trasporto dell'audio, politica di ritentativo.

`run_job` e' sostituito da un doppio che segue un copione di esiti. Cosi' il
test verifica LA POLITICA — quante volte si rifa', con che concorrenza, quando
si arrende — senza rifare le prove del ponte HTTP, che sono nel Task 6.
"""
import base64
import os
import threading

import pytest
import requests

import tts_split
import voxcpm_catalog
import voxcpm_tts

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "voxcpm_catalog")
VOCE = "voxcpm:v2:it-IT/Stefano"
CHUNKS = ["Prima frase.", "Seconda frase.", "Terza frase."]


@pytest.fixture(autouse=True)
def catalogo_e_endpoint(monkeypatch):
    monkeypatch.setenv("ABM_VOXCPM_CATALOG_DIR", FIXTURE)
    monkeypatch.setenv("ABM_VOXCPM_ENDPOINT_ID", "ep-di-prova")
    monkeypatch.setenv("ABM_VOXCPM_API_KEY", "chiave-di-prova")
    monkeypatch.setenv("ABM_VOXCPM_CONCURRENCY", "32")
    # R2 spento: il percorso inline e' quello collaudabile senza credenziali.
    monkeypatch.delenv("ABM_S3_BUCKET", raising=False)
    voxcpm_catalog.invalidate_cache()
    voxcpm_tts.invalidate_clone_cache()


def esito_ok(pcm=b"\x01\x02" * 100, **extra):
    d = {"audio_b64": base64.b64encode(pcm).decode("ascii"),
         "sample_rate": 48000, "chars": 42, "audio_seconds": 3.0,
         "tts_seconds": 1.0, "failed_indices": []}
    d.update(extra)
    return d


class FintoRunJob:
    """Segue un copione di esiti; annota i payload che ha ricevuto."""

    def __init__(self, *esiti):
        self.esiti = list(esiti)
        self.payload = []

    def __call__(self, payload, **kw):
        self.payload.append(payload)
        if not self.esiti:
            raise AssertionError("job non previsto dal copione")
        e = self.esiti.pop(0)
        if isinstance(e, Exception):
            raise e
        return e


def sintetizza(finto, tmp_path, monkeypatch, **kw):
    monkeypatch.setattr(voxcpm_tts, "run_job", finto)
    monkeypatch.setattr(voxcpm_tts, "_dormi", lambda _s: None)
    dest = str(tmp_path / "cap.pcm")
    return voxcpm_tts.synthesize_chapter(CHUNKS, VOCE, dest, **kw), dest


def test_il_payload_e_in_hifi_con_prefisso_e_trascrizione(tmp_path, monkeypatch):
    finto = FintoRunJob(esito_ok())
    sintetizza(finto, tmp_path, monkeypatch)
    inp = finto.payload[0]["input"]
    assert inp["action"] == "generate"
    assert inp["chunks"] == CHUNKS
    assert inp["output_format"] == "pcm"
    assert inp["concurrency"] == 32
    assert inp["cfg"] == voxcpm_tts.CFG_READ
    # hifi: il prefisso porta l'identita', il riferimento l'accompagna.
    assert inp["prompt_format"] == "wav"
    assert inp["reference_format"] == "wav"
    assert base64.b64decode(inp["prompt_wav_b64"])[:4] == b"RIFF"
    assert base64.b64decode(inp["reference_wav_b64"])[:4] == b"RIFF"


@pytest.mark.parametrize("testo, atteso", [
    # Il caso del collaudo del 9/9/2026: VoxCPM leggeva «umano punto il».
    ("bisogno per un affare umano\u2026 il paragone e', il piu' delle volte",
     "bisogno per un affare umano, il paragone e', il piu' delle volte"),
    # Tre punti ASCII, anche spaziati, valgono come il carattere unico.
    ("aspetta ... vieni qui", "aspetta, vieni qui"),
    ("aspetta . . . vieni qui", "aspetta, vieni qui"),
    ("aspetta\u2026. vieni qui", "aspetta, vieni qui"),
    # Segue una frase nuova: la pausa resta un punto, non si incolla.
    ("Non lo so\u2026 Forse domani.", "Non lo so. Forse domani."),
    ("Erano in\u2026 3 o 4.", "Erano in. 3 o 4."),
    # Fine del chunk: punto.
    ("Non lo so\u2026", "Non lo so."),
    # Una virgoletta in mezzo non cambia il verdetto: conta la lettera.
    ("disse\u2026 \u00abvieni\u00bb", "disse, \u00abvieni\u00bb"),
    ("disse\u2026 \u00abVieni\u00bb", "disse. \u00abVieni\u00bb"),
    ("\u00abNon so\u2026\u00bb disse lei.", "\u00abNon so,\u00bb disse lei."),
    # In testa, o dopo un altro segno di chiusura, i puntini cadono.
    ("\u2026e poi niente", "e poi niente"),
    ("Ah!\u2026 poi niente", "Ah! poi niente"),
    ("Ecco, \u2026 poi niente", "Ecco, poi niente"),
    # Il segno non si incolla alla parola che segue: se i puntini erano
    # attaccati al seguito, ci va uno spazio.
    ('nostro Padre"...la realizzazione', 'nostro Padre", la realizzazione'),
    ("Non lo so\u2026Forse domani.", "Non lo so. Forse domani."),
    ("Ah!...poi niente", "Ah! poi niente"),
    # Davanti a una virgoletta o a una parentesi lo spazio non serve.
    ("disse\u2026\u00abvieni\u00bb",
     "disse,\u00abvieni\u00bb"),
    # Senza puntini il testo non si tocca, compreso un punto singolo.
    ("Prima frase. Seconda frase.", "Prima frase. Seconda frase."),
    ("", ""),
])
def test_normalizza_puntini(testo, atteso):
    assert voxcpm_tts.normalizza_puntini(testo) == atteso


def test_i_puntini_non_arrivano_al_worker(tmp_path, monkeypatch):
    finto = FintoRunJob(esito_ok())
    monkeypatch.setattr(voxcpm_tts, "run_job", finto)
    monkeypatch.setattr(voxcpm_tts, "_dormi", lambda _s: None)
    voxcpm_tts.synthesize_chapter(
        ["per un affare umano\u2026 il paragone", "Non lo so\u2026"],
        VOCE, str(tmp_path / "cap.pcm"))
    assert finto.payload[0]["input"]["chunks"] == [
        "per un affare umano, il paragone", "Non lo so."]


# -- Le file di numeri (tabelle appiattite dal PDF) -----------------------
#
# 30/10/2026, job wUwQYx3g: VoxCPM non chiudeva la sequenza su queste righe,
# il chunk superava i 180 s del worker e il libro cadeva dopo tre tentativi.
# I casi sono i chunk 81, 82 e 91 del capitolo 7 di quel libro.

@pytest.mark.parametrize("testo,atteso", [
    ("globalen Maßstab. Angaben in % 1850 1870 1890 1913 1920 1930 1940. "
     "Vereinigtes Königreich. 59 (70) 53 (64) 32 (50) 14 (28) 16 (44) 11 (27) "
     "11 (24). Preußen/ Kaiserreich. 3 (4) 13 (16) 16 (25) 21 (40) 14 (38) "
     "14 (33) 17 (36).",
     "globalen Maßstab. Angaben in %. Vereinigtes Königreich. Preußen/ Kaiserreich."),
    # Caselle vuote dentro e in testa alla fila; la nota a pie' di pagina
    # con tre numeri resta.
    ("Österreich-Ungarn. 6 (7) 4 (5) 4 (6) 4 (8) — — —. Italien — 0 1 (1) "
     "1 (2) 1 (3) 2 (5) 2 (4). USA 15 16 35 47 62 54 49. Mearsheimer, 2001, "
     "s. 71, 220. 38 Vgl.",
     "Österreich-Ungarn. Italien. USA. Mearsheimer, 2001, s. 71, 220. 38 Vgl."),
    # Migliaia col punto; una fila senza segno finale non ne inventa uno.
    ("Frankreich 1.000 2.500 2.500 2.500 8.660 680 640 k. A. Russland/ "
     "Sowjetunion. 1.210 1.920 2.530 4.600 13.700 260 1.300 22.400.",
     "Frankreich k. A. Russland/ Sowjetunion."),
    # Prosa con numeri: sotto la soglia non si tocca nulla, spazi compresi.
    ("Zwischen 1914 und 1918, also in  vier Jahren, fielen 2,5 Mio. Soldaten.",
     "Zwischen 1914 und 1918, also in  vier Jahren, fielen 2,5 Mio. Soldaten."),
    ("Nel 1913, 1920, 1930 e 1940 la quota scese.",
     "Nel 1913, 1920, 1930 e 1940 la quota scese."),
    ("Il trattino — da solo — resta.", "Il trattino — da solo — resta."),
    # Un chunk di sole cifre resterebbe vuoto: torna com'era.
    ("1850 1870 1890 1913 1920 1930 1940.", "1850 1870 1890 1913 1920 1930 1940."),
    ("", ""),
])
def test_togli_file_di_numeri(testo, atteso):
    assert voxcpm_tts.togli_file_di_numeri(testo) == atteso


def test_le_tabelle_non_arrivano_al_worker(tmp_path, monkeypatch):
    """Il worker riceve il chunk senza la fila, e il segno della giunzione si
    legge sul testo ripulito."""
    finto = FintoRunJob(esito_ok())
    monkeypatch.setattr(voxcpm_tts, "run_job", finto)
    monkeypatch.setattr(voxcpm_tts, "_dormi", lambda _s: None)
    voxcpm_tts.synthesize_chapter(
        ["USA 15 16 35 47 62 54 49. Fonte:", "Testo normale, senza tabelle."],
        VOCE, str(tmp_path / "cap.pcm"))
    entrata = finto.payload[0]["input"]
    assert entrata["chunks"] == ["USA. Fonte", "Testo normale, senza tabelle."]
    assert entrata["giunti"] == [":", ""]


# -- I puntini sul confine di chunk --------------------------------------
#
# split_text_into_chunks tratta i puntini come fine frase, quindi il taglio
# cade proprio li'. Se la normalizzazione gira sui chunk gia' spezzati non
# vede il seguito, legge "fine testo" e promuove i puntini a punto: pausa
# lunga in mezzo alla frase. Per questo _plan_chunks la applica prima.

CONFINE = (
    "Ma se paragoniamo la nostra attenzione, la serieta della nostra ricerca, "
    "il nostro desiderio di conoscere all'attenzione, alla serieta, al desiderio "
    "che portiamo nel trovare tale aiuto di cui abbiamo bisogno "
    "per un affare umano ... il paragone e, il piu delle volte, "
    "a favore dell'affare umano."
)


class FintoCapitolo:
    def __init__(self, testo):
        self.index = 0
        self.title = ""
        self.text = testo


class FintoLibro:
    def __init__(self, testo):
        self.chapters = [FintoCapitolo(testo)]


def pianifica(pre_split):
    """I chunk del capitolo CONFINE con un max_chars che taglia sui puntini."""
    plan = tts_split._plan_chunks(FintoLibro(CONFINE), max_chars=250,
                                  pre_split=pre_split)
    return [voce["text"] for voce in plan]


def test_senza_normalizzazione_a_monte_i_puntini_finiscono_a_fine_chunk():
    # Il difetto, riprodotto: il taglio cade sui puntini (che prepare_tts_text
    # ha gia' accostato alla parola precedente)...
    chunks = pianifica(None)
    assert chunks[0].endswith("per un affare umano...")
    assert chunks[1].startswith("il paragone e,")
    # ...e normalizzando chunk per chunk diventano un punto fermo.
    assert voxcpm_tts.normalizza_puntini(chunks[0]).endswith("affare umano.")


def test_i_puntini_sul_confine_di_chunk_restano_una_virgola():
    chunks = pianifica(tts_split._pick_pre_split(VOCE))
    assert "affare umano, il paragone" in " ".join(chunks)
    # Nessun chunk finisce coi puntini, e nessun chunk che non sia l'ultimo
    # chiude la frase spezzata a meta'.
    assert not any(c.rstrip().endswith("...") for c in chunks)
    assert not any(c.rstrip().endswith("affare umano.") for c in chunks[:-1])


def test_la_normalizzazione_a_monte_e_solo_di_voxcpm():
    assert tts_split._pick_pre_split(VOCE) is voxcpm_tts.prepara_capitolo
    assert tts_split._pick_pre_split("it-IT-ElsaNeural") is None
    assert tts_split._pick_pre_split("") is None


# Un paragrafo finale lungo: `_ensure_heading_pause` chiude solo le righe
# brevi e isolate, questo lo deve chiudere voxcpm_tts.chiudi_capitolo.
_LUNGO = "Una frase lunga che supera di parecchio i centoventi caratteri " * 3


@pytest.mark.parametrize("prima", ["E poi la coda ", _LUNGO],
                         ids=["riga-breve", "paragrafo-lungo"])
@pytest.mark.parametrize("coda", [
    "a meta' parola, I dis-", "sospeso,", "interrotto—",
    "«tra virgolette»", "FULFILL-ING' \"", "senza niente"])
def test_ogni_capitolo_voxcpm_finisce_con_un_terminatore(prima, coda):
    """Invariante di cui vivono i lotti (generation_engine._voxcpm_lotti).

    Il worker smussa le giunzioni il cui chunk non finisce una frase
    (`_finisce_frase` in handler.py: `.!?…` a meno delle chiusure). Dentro un
    lotto la giunzione fra due capitoli e' una giunzione come le altre: se il
    capitolo finisse appeso, perderebbe la pausa di fine capitolo.
    """
    import re
    plan = tts_split._plan_chunks(
        FintoLibro("Prima frase intera.\n\n" + prima + coda),
        max_chars=280, pre_split=tts_split._pick_pre_split(VOCE),
        sentence_slack=tts_split._pick_sentence_slack(VOCE))
    ultimo = plan[-1]["text"].rstrip()
    assert re.search(r"[.!?…][\"'»”’)\]\s]*$", ultimo), ultimo


@pytest.mark.parametrize("testo, atteso", [
    ("Era una notte buia.", "Era una notte buia."),
    ("Davvero?", "Davvero?"),
    ("E poi…", "E poi…"),
    ("In the summer of '79, I dis-", "In the summer of '79, I dis."),
    ("the office of Principal Wil-\n\n", "the office of Principal Wil.\n\n"),
    ("He said—", "He said."),
    ("Primo, secondo,", "Primo, secondo."),
    ("Lo disse: «andiamo»", "Lo disse: «andiamo.»"),
    ("'INTELLECTUALLY FULFILL-ING' \"", "'INTELLECTUALLY FULFILL-ING.' \""),
    ("«Finito!»", "«Finito!»"),
    ("这是结尾。", "这是结尾。"),
    ("这是结尾，", "这是结尾."),
    ("Parola", "Parola."),
    ("-", "-"),
    ("", ""),
])
def test_chiudi_capitolo(testo, atteso):
    assert voxcpm_tts.chiudi_capitolo(testo) == atteso


def test_gli_altri_motori_non_chiudono_il_paragrafo_lungo():
    plan = tts_split._plan_chunks(
        FintoLibro("Prima frase intera.\n\n" + _LUNGO + "a me-"),
        max_chars=2000,
        pre_split=tts_split._pick_pre_split("it-IT-ElsaNeural"))
    assert plan[-1]["text"].endswith("a me-")


# -- Il taglio a meta' frase ---------------------------------------------
#
# Collaudo dell'11/9/2026. La frase che supera il cap viene spezzata sulle
# virgole, e il pezzo se ne va con la virgola sospesa in coda: VoxCPM quel
# segno lo pronuncia («il piu' delle volte» + «punto» + «a favore dell'affare
# umano») e fra i due enunciati concatenati restano in fila la coda di
# silenzio del primo e l'attacco del secondo, una pausa piu' lunga di un punto
# fermo. Due rimedi: la frase che sfora di poco non si spezza, e la coda
# sospesa non parte per il worker.

# 308 caratteri: sopra il cap di 280, sotto il tetto con lo sforamento (322).
# E' la frase del collaudo, quella che normalizza_puntini ha reso una sola
# fondendo le due meta' attorno ai puntini.
SFORA_DI_POCO = (
    "Ma se paragoniamo la nostra attenzione, la serieta della nostra ricerca, "
    "il nostro desiderio di conoscere all'attenzione, alla serieta, al "
    "desiderio che portiamo nel trovare tal ragguaglio o tale aiuto di cui "
    "abbiamo bisogno per un affare umano, il paragone e, il piu delle volte, "
    "a favore dell'affare umano."
)


def test_la_frase_che_sfora_di_poco_non_si_spezza():
    assert 280 < len(SFORA_DI_POCO) <= int(280 * 1.15)
    intero = tts_split.split_text_into_chunks(
        SFORA_DI_POCO, max_chars=280,
        sentence_slack=tts_split._VOXCPM_SENTENCE_SLACK)
    assert intero == [SFORA_DI_POCO]
    # Senza deroga il taglio cade su una virgola, ed e' il difetto.
    spezzato = tts_split.split_text_into_chunks(SFORA_DI_POCO, max_chars=280)
    assert len(spezzato) == 2
    assert spezzato[0].endswith(",")


def test_la_frase_lunga_non_lascia_un_moncone_in_fondo():
    """Riempire fino al cap lascia in fondo un orfano di poche parole.

    Un frammento corto il modello lo legge senza contesto, con la cadenza
    sbagliata. Il taglio precedente arretra, e il numero di pezzi — cioe' di
    giunzioni da cucire — resta quello.
    """
    frase = ", ".join([f"parola numero {i} di una parte di media misura"
                       for i in range(7)]) + "."
    pezzi = tts_split.split_text_into_chunks(frase, max_chars=140)
    assert len(pezzi) == 3                       # 321 caratteri / 140
    assert min(len(p) for p in pezzi) >= 80, [len(p) for p in pezzi]


def test_il_taglio_preferisce_il_segno_forte():
    """Fra un punto e virgola e una virgola piu' in la', vince il primo."""
    frase = ("Il primo membro del periodo dura un centinaio di caratteri "
             "buoni e si chiude sul punto e virgola; poi comincia il secondo "
             "membro, che prosegue con una virgola, e ancora, fino alla fine "
             "del periodo.")
    pezzi = tts_split.split_text_into_chunks(frase, max_chars=140)
    assert len(pezzi) == 2
    assert pezzi[0].endswith(";"), pezzi[0]


def test_lo_sforamento_non_gonfia_i_chunk():
    """La deroga e' per la frase singola, non per l'accumulo di frasi."""
    frase = "Frase da quaranta caratteri buoni, si."
    testo = " ".join([frase.strip()] * 20)
    chunks = tts_split.split_text_into_chunks(
        testo, max_chars=280,
        sentence_slack=tts_split._VOXCPM_SENTENCE_SLACK)
    assert chunks, "nessun chunk"
    assert all(len(c) <= 280 for c in chunks), [len(c) for c in chunks]


def test_lo_sforamento_non_sfonda_il_cap_byte():
    """Il cap byte e' un limite dell'API: la deroga non lo tocca."""
    chunks = tts_split.split_text_into_chunks(
        SFORA_DI_POCO, max_chars=280, max_bytes=290,
        sentence_slack=tts_split._VOXCPM_SENTENCE_SLACK)
    assert all(len(c.encode("utf-8")) <= 290 for c in chunks)
    assert len(chunks) > 1


def test_lo_sforamento_e_solo_di_voxcpm():
    assert tts_split._pick_sentence_slack(VOCE) > 0
    assert tts_split._pick_sentence_slack("it-IT-ElsaNeural") == 0.0
    assert tts_split._pick_sentence_slack("gemini:flash31:it-IT/Kore") == 0.0
    assert tts_split._pick_sentence_slack("") == 0.0


@pytest.mark.parametrize("testo,atteso", [
    ("il paragone e, il piu delle volte,", "il paragone e, il piu delle volte"),
    ("una premessa:", "una premessa"),
    ("un inciso;", "un inciso"),
    # Spazi e segni in fila: si toglie tutto quel che resta sospeso.
    ("la frase continua , ", "la frase continua"),
    # I terminatori veri non si toccano: li' la pausa e' dovuta.
    ("Fine del periodo.", "Fine del periodo."),
    ("Davvero?", "Davvero?"),
    ("Non lo so…", "Non lo so…"),
    # Una virgoletta dopo la virgola non e' una coda sospesa.
    ('disse "vieni",', 'disse "vieni"'),
    # Non si restituisce mai il vuoto.
    (",", ","),
    ("", ""),
])
def test_pulisci_coda(testo, atteso):
    assert voxcpm_tts.pulisci_coda(testo) == atteso


def test_la_coda_sospesa_non_arriva_al_worker(tmp_path, monkeypatch):
    finto = FintoRunJob(esito_ok())
    monkeypatch.setattr(voxcpm_tts, "run_job", finto)
    monkeypatch.setattr(voxcpm_tts, "_dormi", lambda _s: None)
    voxcpm_tts.synthesize_chapter(
        ["il paragone e, il piu delle volte,", "a favore dell'affare umano."],
        VOCE, str(tmp_path / "cap.pcm"))
    assert finto.payload[0]["input"]["chunks"] == [
        "il paragone e, il piu delle volte", "a favore dell'affare umano."]


def test_il_segno_tolto_viaggia_a_parte(tmp_path, monkeypatch):
    """Il worker deve sapere su che segno cadeva il taglio.

    Il testo gli arriva gia' ripulito: senza questo elenco non distinguerebbe
    una virgola sospesa da un taglio in mezzo a un sintagma, e la pausa che le
    due cose meritano e' diversa.
    """
    finto = FintoRunJob(esito_ok())
    monkeypatch.setattr(voxcpm_tts, "run_job", finto)
    monkeypatch.setattr(voxcpm_tts, "_dormi", lambda _s: None)
    voxcpm_tts.synthesize_chapter(
        ["il paragone e, il piu delle volte,", "una premessa lunga:",
         "a favore dell'affare umano."],
        VOCE, str(tmp_path / "cap.pcm"))
    inp = finto.payload[0]["input"]
    assert inp["giunti"] == [",", ":", ""]
    assert len(inp["giunti"]) == len(inp["chunks"])


def test_prompt_text_e_la_trascrizione_esatta(tmp_path, monkeypatch):
    finto = FintoRunJob(esito_ok())
    sintetizza(finto, tmp_path, monkeypatch)
    atteso = voxcpm_catalog.parse_voice_id(VOCE)["transcript"]
    assert finto.payload[0]["input"]["prompt_text"] == atteso
    assert atteso    # senza, il canale che porta l'identita' resterebbe vuoto


def test_il_payload_dice_al_worker_che_lingua_legge(tmp_path, monkeypatch):
    # La verifica delle code gira sul worker, sulla sua CPU. Senza questo
    # campo l'ASR indovina la lingua da quattro secondi d'audio e sbaglia
    # piu' spesso, e i falsi sospetti si pagano in GPU rigenerata.
    finto = FintoRunJob(esito_ok())
    sintetizza(finto, tmp_path, monkeypatch)
    assert finto.payload[0]["input"]["language"] == "it"


def test_il_payload_porta_il_passo_se_richiesto(tmp_path, monkeypatch):
    # Il worker stira da se' (spec 2026-09-14): il chiamante manda il
    # prodotto gia' calcolato, non il passo della voce e il cursore separati.
    finto = FintoRunJob(esito_ok(speed=0.968))
    stats, _ = sintetizza(finto, tmp_path, monkeypatch, speed=0.968)
    assert finto.payload[0]["input"]["speed"] == 0.968
    assert stats["speed"] == 0.968


def test_senza_speed_il_payload_non_lo_porta(tmp_path, monkeypatch):
    finto = FintoRunJob(esito_ok())
    stats, _ = sintetizza(finto, tmp_path, monkeypatch)
    assert "speed" not in finto.payload[0]["input"]
    assert "speed" not in stats


def test_immagine_vecchia_non_echeggia_speed(tmp_path, monkeypatch):
    # Un worker che ignora `speed` non lo rimanda: le stats non lo portano,
    # e chi legge il registro del job vede che il passo non e' stato applicato.
    finto = FintoRunJob(esito_ok())
    stats, _ = sintetizza(finto, tmp_path, monkeypatch, speed=0.93)
    assert finto.payload[0]["input"]["speed"] == 0.93
    assert "speed" not in stats


def test_code_tagliate_dal_worker_nelle_misure(tmp_path, monkeypatch):
    # Il worker le ha gia' ritentate e ha consegnato lo stesso: il capitolo
    # c'e', ma con delle frasi finite a meta'. Questo numero e' l'unica
    # traccia che ne resta.
    finto = FintoRunJob(esito_ok(chunks_difettosi=[0, 2]))
    stats, _ = sintetizza(finto, tmp_path, monkeypatch)
    assert stats["code_tagliate"] == 2


def test_senza_verifica_le_code_tagliate_sono_zero(tmp_path, monkeypatch):
    # Un endpoint con la verifica spenta non manda il campo: e' zero, non un
    # errore.
    finto = FintoRunJob(esito_ok())
    stats, _ = sintetizza(finto, tmp_path, monkeypatch)
    assert stats["code_tagliate"] == 0


def test_code_tagliate_solo_del_tentativo_consegnato(tmp_path, monkeypatch):
    # Il primo tentativo si butta per i chunk a silenzio: le sue code non
    # stanno nell'audio consegnato, e sommarle direbbe che il capitolo e'
    # messo peggio di com'e'.
    finto = FintoRunJob(
        esito_ok(failed_indices=[1], chunks_difettosi=[0, 1, 2]),
        esito_ok(chunks_difettosi=[2]))
    stats, _ = sintetizza(finto, tmp_path, monkeypatch)
    assert stats["code_tagliate"] == 1


def test_il_giudizio_delle_code_tagliate_arriva_nelle_misure(
        tmp_path, monkeypatch):
    # Il worker allega il giudizio per ogni chunk che ha consegnato difettoso:
    # senza la coda attesa e quella udita affiancate, il conteggio dice che il
    # difetto c'e' ma non che cosa sia, e finora l'app buttava via il blocco.
    finto = FintoRunJob(esito_ok(
        chunks_difettosi=[0, 2],
        verify_details={
            "0": {"detto": "prima fra", "scoperti": 3, "scoperti_grezzi": 3,
                  "caduta": -14.0, "silenzio_ms": 0, "resa": 1.1,
                  "livello": -21.0, "mozza": True, "conclamato": True,
                  "fioco": False, "numeri": False, "sospetto": True},
            "2": {"detto": "terza frase.", "scoperti": 0, "caduta": -11.0,
                  "mozza": False, "conclamato": False},
        }))
    stats, _ = sintetizza(finto, tmp_path, monkeypatch)
    dett = stats["code_tagliate_dettaglio"]
    assert [d["chunk"] for d in dett] == [0, 2]
    assert dett[0]["coda_attesa"] == "Prima frase."
    assert dett[0]["detto"] == "prima fra"
    assert dett[0]["caduta"] == -14.0
    assert dett[0]["mozza"] is True
    # Il secondo giudizio non ha tutte le chiavi: passano quelle che ci sono,
    # senza inventare zeri per le altre.
    assert dett[1]["detto"] == "terza frase."
    assert "silenzio_ms" not in dett[1]


def test_senza_giudizio_del_worker_resta_la_coda_attesa(tmp_path, monkeypatch):
    # Un worker di una versione precedente non manda `verify_details`: la riga
    # con l'indice e la coda attesa e' comunque piu' di zero.
    finto = FintoRunJob(esito_ok(chunks_difettosi=[1]))
    stats, _ = sintetizza(finto, tmp_path, monkeypatch)
    assert stats["code_tagliate_dettaglio"] == [
        {"chunk": 1, "coda_attesa": "Seconda frase.", "detto": ""}]


def test_senza_code_tagliate_il_dettaglio_e_vuoto(tmp_path, monkeypatch):
    finto = FintoRunJob(esito_ok())
    stats, _ = sintetizza(finto, tmp_path, monkeypatch)
    assert stats["code_tagliate_dettaglio"] == []


def test_i_rientri_per_giro_arrivano_nelle_misure(tmp_path, monkeypatch):
    # La curva del recupero: cinque chunk sono tornati sani al primo giro, due
    # al secondo, uno al terzo. E' la sola misura che dice se un giro in piu'
    # pagherebbe, e finora il worker la mandava e nessuno la leggeva.
    finto = FintoRunJob(esito_ok(verify={
        "chunks_verificati": 40, "giri": 3, "rientri_per_giro": [5, 2, 1]}))
    stats, _ = sintetizza(finto, tmp_path, monkeypatch)
    assert stats["verifica_rientri"] == [5, 2, 1]
    assert stats["verifica_giri"] == 3


def test_worker_senza_rientri_lascia_la_lista_vuota(tmp_path, monkeypatch):
    # Un'immagine precedente non manda il campo: lista vuota, non una lista di
    # zeri. Gli zeri direbbero «nessuno e' rientrato», che e' il contrario di
    # «non lo sappiamo».
    finto = FintoRunJob(esito_ok(verify={"chunks_verificati": 40, "giri": 2}))
    stats, _ = sintetizza(finto, tmp_path, monkeypatch)
    assert stats["verifica_rientri"] == []
    assert stats["verifica_giri"] == 2


def test_i_dubbi_del_worker_arrivano_nelle_misure(tmp_path, monkeypatch):
    # Il worker manda gli indici in dubbio e, per quelli sciolti, il giro:
    # al capitolo servono i due conti.
    finto = FintoRunJob(esito_ok(verify={
        "chunks_verificati": 40, "giri": 2, "dubbi": [3, 8, 17],
        "dubbi_chiariti": {"3": 1, "17": 2}}))
    stats, _ = sintetizza(finto, tmp_path, monkeypatch)
    assert stats["verifica_dubbi"] == 3
    assert stats["verifica_dubbi_chiariti"] == 2


def test_worker_senza_dubbi_lascia_zero(tmp_path, monkeypatch):
    finto = FintoRunJob(esito_ok(verify={"chunks_verificati": 40, "giri": 0}))
    stats, _ = sintetizza(finto, tmp_path, monkeypatch)
    assert stats["verifica_dubbi"] == 0
    assert stats["verifica_dubbi_chiariti"] == 0


def test_le_ripetizioni_del_worker_arrivano_nelle_misure(tmp_path,
                                                        monkeypatch):
    finto = FintoRunJob(esito_ok(verify={
        "chunks_verificati": 40, "giri": 1, "ripetizioni": 2}))
    stats, _ = sintetizza(finto, tmp_path, monkeypatch)
    assert stats["verifica_ripetizioni"] == 2


def test_worker_senza_ripetizioni_lascia_zero(tmp_path, monkeypatch):
    finto = FintoRunJob(esito_ok(verify={"chunks_verificati": 40, "giri": 0}))
    stats, _ = sintetizza(finto, tmp_path, monkeypatch)
    assert stats["verifica_ripetizioni"] == 0


def test_l_audio_finisce_nel_file(tmp_path, monkeypatch):
    finto = FintoRunJob(esito_ok(pcm=b"\xaa\xbb" * 50))
    stats, dest = sintetizza(finto, tmp_path, monkeypatch)
    with open(dest, "rb") as f:
        assert f.read() == b"\xaa\xbb" * 50
    assert stats["sample_rate"] == 48000
    assert stats["jobs"] == 1
    assert stats["redone"] == 0


def test_il_wav_della_voce_si_codifica_una_volta_sola(tmp_path, monkeypatch):
    # Rileggere e ricodificare in base64 lo stesso file a ogni capitolo e'
    # lavoro ripetuto su un dato che non cambia: su un libro da 40 capitoli
    # sono 40 letture identiche.
    finto = FintoRunJob(esito_ok(), esito_ok())
    monkeypatch.setattr(voxcpm_tts, "run_job", finto)
    monkeypatch.setattr(voxcpm_tts, "_dormi", lambda _s: None)
    letture = {"n": 0}
    vero = voxcpm_catalog.sample_path

    def conta(vid):
        letture["n"] += 1
        return vero(vid)

    monkeypatch.setattr(voxcpm_catalog, "sample_path", conta)
    voxcpm_tts.synthesize_chapter(CHUNKS, VOCE, str(tmp_path / "a.pcm"))
    voxcpm_tts.synthesize_chapter(CHUNKS, VOCE, str(tmp_path / "b.pcm"))
    assert letture["n"] == 1


def test_rimbalzo_si_rifa_uguale(tmp_path, monkeypatch):
    # Il worker non ha nemmeno acceso la GPU: stringere il batch curerebbe una
    # malattia che non c'e'. Stessa concorrenza, e i tentativi veri non si
    # consumano.
    finto = FintoRunJob(
        voxcpm_tts.VoxcpmRimbalzato("worker in spegnimento", "j1"),
        esito_ok())
    stats, _ = sintetizza(finto, tmp_path, monkeypatch)
    assert [p["input"]["concurrency"] for p in finto.payload] == [32, 32]
    assert stats["bounced"] == 1
    assert stats["redone"] == 0


def test_rimbalzi_a_oltranza_si_arrendono(tmp_path, monkeypatch):
    troppi = [voxcpm_tts.VoxcpmRimbalzato("in spegnimento", "j")
              for _ in range(voxcpm_tts.BOUNCE_RETRIES + 2)]
    finto = FintoRunJob(*troppi)
    with pytest.raises(voxcpm_tts.VoxcpmRimbalzato):
        sintetizza(finto, tmp_path, monkeypatch)
    # Il budget e' BOUNCE_RETRIES ritentativi oltre al primo tentativo vero.
    assert len(finto.payload) == voxcpm_tts.BOUNCE_RETRIES + 1


def test_motore_compromesso_si_rifa_a_batch_stretto(tmp_path, monkeypatch):
    finto = FintoRunJob(
        voxcpm_tts.VoxcpmMotoreCompromesso("motore compromesso", "j2"),
        esito_ok())
    stats, _ = sintetizza(finto, tmp_path, monkeypatch)
    assert [p["input"]["concurrency"] for p in finto.payload] == [32, 24]
    assert stats["redone"] == 1


def test_chunk_a_silenzio_buttano_il_capitolo(tmp_path, monkeypatch):
    # Il worker consegna audio "buono": e' proprio il caso pericoloso, perche'
    # a valle passerebbe ogni verifica. Il silenzio va riconosciuto qui.
    finto = FintoRunJob(esito_ok(failed_indices=[1]), esito_ok())
    stats, _ = sintetizza(finto, tmp_path, monkeypatch)
    assert [p["input"]["concurrency"] for p in finto.payload] == [32, 24]
    assert stats["redone"] == 1
    assert stats["failed_chunks"] == 0


def test_rimbalzi_e_rifacimenti_lasciano_il_motivo_nel_log(
        tmp_path, monkeypatch, caplog):
    # 27/09/2026: 57 capitoli rifatti e 60 rimbalzi su un libro, e nel log
    # dell'app nessuna riga che dicesse perche'.
    finto = FintoRunJob(
        voxcpm_tts.VoxcpmRimbalzato("worker in spegnimento", "jR"),
        voxcpm_tts.VoxcpmMotoreCompromesso("engine_dead OOM", "jM"),
        esito_ok(failed_indices=[1]),
        esito_ok())
    with caplog.at_level("WARNING", logger="voxcpm_tts"):
        monkeypatch.setattr(voxcpm_tts, "SILENCE_RETRIES", 3)
        sintetizza(finto, tmp_path, monkeypatch)
    righe = [r.getMessage() for r in caplog.records]
    assert any("cap.pcm respinto" in r and "jR" in r
               and "spegnimento" in r for r in righe)
    assert any("cap.pcm da rifare" in r and "VoxcpmMotoreCompromesso" in r
               and "jM" in r and "32 -> 24" in r for r in righe)
    assert any("cap.pcm da rifare" in r and "a silenzio (chunk 1)" in r
               and "24 -> 18" in r for r in righe)


def test_silenzio_ostinato_e_un_fallimento(tmp_path, monkeypatch):
    finto = FintoRunJob(*[esito_ok(failed_indices=[1])
                          for _ in range(voxcpm_tts.SILENCE_RETRIES + 1)])
    with pytest.raises(voxcpm_tts.VoxcpmJobError) as e:
        sintetizza(finto, tmp_path, monkeypatch)
    assert "silenzio" in str(e.value)
    # Il budget e' SILENCE_RETRIES ritentativi oltre al primo tentativo vero.
    assert len(finto.payload) == voxcpm_tts.SILENCE_RETRIES + 1


def test_la_concorrenza_non_scende_sotto_quattro(tmp_path, monkeypatch):
    monkeypatch.setenv("ABM_VOXCPM_CONCURRENCY", "5")
    finto = FintoRunJob(esito_ok(failed_indices=[0]),
                        esito_ok(failed_indices=[0]),
                        esito_ok())
    sintetizza(finto, tmp_path, monkeypatch)
    assert [p["input"]["concurrency"] for p in finto.payload] == [5, 4, 4]


def test_coda_satura_non_si_ritenta(tmp_path, monkeypatch):
    # L'unica riga non ritentabile della tabella §9.4: un secondo tentativo
    # sarebbe un'altra accensione pagata per rimettersi nella stessa fila.
    finto = FintoRunJob(voxcpm_tts.VoxcpmCodaSatura("endpoint saturo", "j3"))
    with pytest.raises(voxcpm_tts.VoxcpmCodaSatura):
        sintetizza(finto, tmp_path, monkeypatch)
    assert len(finto.payload) == 1


def test_capitolo_mai_sottomesso_si_risottomette(tmp_path, monkeypatch):
    # 15/09/2026: la POST /run cadeva su TLS, il `VoxcpmJobError` nudo non
    # trovava un ramo e portava giu' il libro intero all'86%. Il job non e'
    # mai partito: nessuna GPU spesa, quindi concorrenza invariata e budget
    # dei silenzi intatto.
    finto = FintoRunJob(
        voxcpm_tts.VoxcpmSottomissioneFallita("esauriti i tentativi"),
        esito_ok())
    stats, dest = sintetizza(finto, tmp_path, monkeypatch)
    assert [p["input"]["concurrency"] for p in finto.payload] == [32, 32]
    assert stats["redone"] == 0
    assert os.path.getsize(dest) == 200


def test_risottomissioni_a_oltranza_si_arrendono(tmp_path, monkeypatch):
    troppe = [voxcpm_tts.VoxcpmSottomissioneFallita("rete giu'")
              for _ in range(voxcpm_tts.SUBMIT_CHAPTER_RETRIES + 2)]
    finto = FintoRunJob(*troppe)
    with pytest.raises(voxcpm_tts.VoxcpmSottomissioneFallita):
        sintetizza(finto, tmp_path, monkeypatch)
    # Il budget e' SUBMIT_CHAPTER_RETRIES risottomissioni oltre al primo
    # tentativo vero, come per i rimbalzi e per le riconsegne.
    assert len(finto.payload) == voxcpm_tts.SUBMIT_CHAPTER_RETRIES + 1


def test_fra_due_sottomissioni_si_aspettano_minuti(tmp_path, monkeypatch):
    # Se la rete e' stata giu' per i tre minuti interi di `_submit`, non
    # torna nell'attimo dopo: rilanciare subito spenderebbe il budget a
    # vuoto. La pausa cresce a ogni giro.
    pause = []
    monkeypatch.setattr(voxcpm_tts, "_dormi", pause.append)
    monkeypatch.setattr(voxcpm_tts, "run_job", FintoRunJob(
        voxcpm_tts.VoxcpmSottomissioneFallita("rete giu'"),
        voxcpm_tts.VoxcpmSottomissioneFallita("rete giu'"),
        esito_ok()))
    voxcpm_tts.synthesize_chapter(CHUNKS, VOCE, str(tmp_path / "cap.pcm"))
    assert pause == [60, 120]


def test_con_r2_acceso_l_audio_passa_dalla_put_firmata(tmp_path, monkeypatch):
    import storage_backend
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: True)
    monkeypatch.setattr(storage_backend, "presigned_put_url",
                        lambda key, ttl=None: f"https://r2.esempio/{key}?firma")
    monkeypatch.setattr(storage_backend, "presigned_get_url",
                        lambda key, download_name=None, ttl=None: f"https://r2.esempio/{key}?get")
    cancellate = []
    monkeypatch.setattr(storage_backend, "delete_object", cancellate.append)
    monkeypatch.setattr(voxcpm_tts, "_scarica",
                        lambda url, dest: open(dest, "wb").write(b"\x07" * 64) and None)
    finto = FintoRunJob({"s3": {"bytes": 64}, "sample_rate": 48000, "chars": 9,
                         "audio_seconds": 1.0, "tts_seconds": 0.5,
                         "failed_indices": []})
    stats, dest = sintetizza(finto, tmp_path, monkeypatch, key="voxcpm/j/ch1.pcm")
    inp = finto.payload[0]["input"]
    assert inp["s3"]["put_url"].startswith("https://r2.esempio/")
    assert inp["s3"]["key"] == "voxcpm/j/ch1.pcm"
    assert os.path.getsize(dest) == 64
    # L'oggetto su R2 e' un intermedio: tenerlo sarebbe pagare storage per un
    # file che il server ha gia' scaricato.
    assert cancellate == ["voxcpm/j/ch1.pcm"]


def test_r2_acceso_ma_il_worker_non_carica_niente(tmp_path, monkeypatch):
    import storage_backend
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: True)
    monkeypatch.setattr(storage_backend, "presigned_put_url",
                        lambda key, ttl=None: "https://r2.esempio/x?firma")
    monkeypatch.setattr(storage_backend, "delete_object", lambda k: None)
    # failed_indices presente e vuoto: il worker rispetta il protocollo, ha
    # solo caricato zero byte su R2.
    finto = FintoRunJob({"s3": {"bytes": 0}, "sample_rate": 48000,
                        "failed_indices": []},
                        {"s3": {"bytes": 0}, "sample_rate": 48000,
                        "failed_indices": []},
                        {"s3": {"bytes": 0}, "sample_rate": 48000,
                        "failed_indices": []})
    with pytest.raises(voxcpm_tts.VoxcpmJobError) as e:
        sintetizza(finto, tmp_path, monkeypatch, key="voxcpm/j/ch1.pcm")
    assert "non ha caricato" in str(e.value)


def test_annullamento_prima_di_accendere(tmp_path, monkeypatch):
    # Un job cancellato dall'utente non deve accendere altra GPU: si controlla
    # PRIMA di sottomettere, che e' il momento in cui la spesa comincia.
    finto = FintoRunJob()
    with pytest.raises(voxcpm_tts.VoxcpmJobError) as e:
        sintetizza(finto, tmp_path, monkeypatch, cancelled=lambda: True)
    assert finto.payload == []
    assert "annullato" in str(e.value)


def test_voce_sparita_dal_catalogo(tmp_path, monkeypatch):
    finto = FintoRunJob()
    monkeypatch.setattr(voxcpm_tts, "run_job", finto)
    with pytest.raises(ValueError):
        voxcpm_tts.synthesize_chapter(CHUNKS, "voxcpm:v2:it-IT/Fantasma",
                                      str(tmp_path / "x.pcm"))
    assert finto.payload == []


def test_capitolo_senza_chunk_e_un_errore(tmp_path, monkeypatch):
    finto = FintoRunJob()
    monkeypatch.setattr(voxcpm_tts, "run_job", finto)
    with pytest.raises(ValueError):
        voxcpm_tts.synthesize_chapter([], VOCE, str(tmp_path / "x.pcm"))
    assert finto.payload == []


def test_risposta_senza_failed_indices_e_un_errore_di_protocollo(tmp_path, monkeypatch):
    # Assente e zero non sono la stessa cosa: un worker che non dichiara
    # affatto i chunk caduti non ha rispettato il protocollo, e il capitolo
    # non si consegna sulla fiducia.
    finto = FintoRunJob({"audio_b64": base64.b64encode(b"\x00" * 4).decode(),
                         "sample_rate": 48000})
    with pytest.raises(voxcpm_tts.VoxcpmJobError) as e:
        sintetizza(finto, tmp_path, monkeypatch)
    assert "failed_indices" in str(e.value)


def test_le_statistiche_vengono_dal_tentativo_consegnato(tmp_path, monkeypatch):
    # Un chunk a silenzio nel primo tentativo non deve sommarsi al secondo:
    # i caratteri e i secondi d'audio del capitolo sono quelli del tentativo
    # consegnato, non la somma coi tentativi scartati. I secondi di GPU
    # invece si pagano anche sul tentativo buttato via, e quelli si sommano.
    scartato = esito_ok(chars=100, audio_seconds=5.0, tts_seconds=2.0,
                        failed_indices=[1])
    consegnato = esito_ok(chars=42, audio_seconds=3.0, tts_seconds=1.0)
    finto = FintoRunJob(scartato, consegnato)
    stats, _ = sintetizza(finto, tmp_path, monkeypatch)
    assert stats["chars"] == 42
    assert stats["audio_seconds"] == 3.0
    assert stats["tts_seconds"] == 3.0


def test_scarica_traduce_un_fallimento_di_rete_in_errore_di_dominio(tmp_path, monkeypatch):
    # `_scarica` e' il trasporto: chi la chiama (`_consegna`) e chi chiama
    # lui (`synthesize_chapter`) devono vedere solo VoxcpmJobError, mai
    # requests.HTTPError.
    class RispostaRotta:
        def raise_for_status(self):
            raise requests.HTTPError("500 Server Error")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def iter_content(self, chunk_size):
            return iter(())

    monkeypatch.setattr(voxcpm_tts.requests, "get",
                        lambda *a, **kw: RispostaRotta())
    monkeypatch.setattr(voxcpm_tts, "_dormi", lambda _s: None)
    dest = str(tmp_path / "cap.pcm")
    with pytest.raises(voxcpm_tts.VoxcpmJobError):
        voxcpm_tts._scarica("https://r2.esempio/x?firma", dest)
    # Il .part parziale non deve restare in giro dopo un fallimento.
    assert not os.path.exists(dest + ".part")


class _RispostaGet:
    """Una GET finta: o consegna `corpo`, o fallisce come `errore` dice."""

    def __init__(self, corpo=b"", errore=None):
        self.corpo = corpo
        self.errore = errore

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        if isinstance(self.errore, requests.HTTPError):
            raise self.errore

    def iter_content(self, chunk_size):
        yield self.corpo[:2]
        if self.errore is not None:
            # La connessione cade a meta' corpo: e' esattamente il caso
            # del 2026-09-08 (ChunkedEncodingError al capitolo 247/250).
            raise self.errore
        yield self.corpo[2:]


def _get_a_sequenza(monkeypatch, risposte):
    """`requests.get` che consegna `risposte` una per chiamata e le conta.

    Il patch e' sul modulo `requests` di tutto il processo: un thread lasciato
    vivo da un test precedente (reload di fresh_app, generazioni in
    background) che chiama `requests.get` mentre il test gira non deve
    consumare la sequenza. Una risposta sottratta cosi' ha fatto fallire
    test_scarica_si_arrende_dopo_i_tentativi nella suite completa con
    `pop from empty list` al decimo tentativo. Gli altri thread ricevono un
    errore di connessione e restano fuori dal conteggio."""
    chiamate = []
    coda = list(risposte)
    proprietario = threading.get_ident()

    def get(url, **kw):
        if threading.get_ident() != proprietario:
            raise requests.exceptions.ConnectionError("GET finta del test: thread estraneo")
        chiamate.append(url)
        return coda.pop(0)

    monkeypatch.setattr(voxcpm_tts.requests, "get", get)
    return chiamate


def test_la_sequenza_finta_non_si_lascia_consumare_da_altri_thread(tmp_path, monkeypatch):
    chiamate = _get_a_sequenza(monkeypatch, [_RispostaGet(b"abcd")])
    esito = []

    def estraneo():
        try:
            requests.get("https://altro.esempio/")
        except requests.exceptions.ConnectionError as e:
            esito.append(e)

    t = threading.Thread(target=estraneo)
    t.start()
    t.join(5)
    assert len(esito) == 1 and chiamate == []
    dest = str(tmp_path / "cap.pcm")
    voxcpm_tts._scarica("https://r2.esempio/x?firma", dest)
    assert open(dest, "rb").read() == b"abcd"
    assert len(chiamate) == 1


def _http_error(codice):
    r = requests.Response()
    r.status_code = codice
    return requests.HTTPError(f"{codice}", response=r)


def test_scarica_ritenta_una_connessione_caduta_a_meta(tmp_path, monkeypatch):
    # Due cadute a meta' corpo e poi la consegna: il file arriva intero, con
    # una pausa che raddoppia fra un tentativo e l'altro, e nessun .part
    # sopravvive ai tentativi falliti.
    pause = []
    monkeypatch.setattr(voxcpm_tts, "_dormi", pause.append)
    chiamate = _get_a_sequenza(monkeypatch, [
        _RispostaGet(b"abcd", requests.exceptions.ChunkedEncodingError("x")),
        _RispostaGet(b"abcd", requests.exceptions.ConnectionError("y")),
        _RispostaGet(b"abcd"),
    ])
    dest = str(tmp_path / "cap.pcm")
    voxcpm_tts._scarica("https://r2.esempio/x?firma", dest)
    assert open(dest, "rb").read() == b"abcd"
    assert len(chiamate) == 3
    assert pause == [2.0, 4.0]
    assert not os.path.exists(dest + ".part")


def test_scarica_insiste_fino_a_dieci_volte_con_pausa_a_tetto(tmp_path, monkeypatch):
    # Un guasto lungo (R2 o la rete giu' per qualche minuto): nove cadute e
    # poi la consegna. La pausa raddoppia fino a 60 s e li' si ferma, per un
    # totale di circa cinque minuti: ben sotto la validita' della GET firmata.
    pause = []
    monkeypatch.setattr(voxcpm_tts, "_dormi", pause.append)
    chiamate = _get_a_sequenza(monkeypatch, [
        _RispostaGet(b"abcd", requests.exceptions.ConnectionError("giu'"))
        for _ in range(9)
    ] + [_RispostaGet(b"abcd")])
    dest = str(tmp_path / "cap.pcm")
    voxcpm_tts._scarica("https://r2.esempio/x?firma", dest)
    assert open(dest, "rb").read() == b"abcd"
    assert len(chiamate) == 10 == voxcpm_tts._SCARICA_TENTATIVI
    assert pause == [2.0, 4.0, 8.0, 16.0, 32.0, 60.0, 60.0, 60.0, 60.0]
    assert sum(pause) < 6 * 60


def test_scarica_si_arrende_dopo_i_tentativi(tmp_path, monkeypatch):
    monkeypatch.setattr(voxcpm_tts, "_dormi", lambda _s: None)
    chiamate = _get_a_sequenza(monkeypatch, [
        _RispostaGet(b"abcd", requests.exceptions.ChunkedEncodingError("x"))
        for _ in range(voxcpm_tts._SCARICA_TENTATIVI)
    ])
    dest = str(tmp_path / "cap.pcm")
    with pytest.raises(voxcpm_tts.VoxcpmConsegnaFallita) as e:
        voxcpm_tts._scarica("https://r2.esempio/x?firma", dest)
    assert "ChunkedEncodingError" in str(e.value)
    assert e.value.ritentabile
    assert len(chiamate) == voxcpm_tts._SCARICA_TENTATIVI
    assert not os.path.exists(dest)
    assert not os.path.exists(dest + ".part")


def test_scarica_non_ritenta_un_4xx(tmp_path, monkeypatch):
    # Una firma scaduta o una chiave assente non passano da sole: un solo
    # tentativo e il verdetto subito, senza pause.
    pause = []
    monkeypatch.setattr(voxcpm_tts, "_dormi", pause.append)
    chiamate = _get_a_sequenza(monkeypatch, [
        _RispostaGet(b"", _http_error(403)), _RispostaGet(b"abcd")])
    dest = str(tmp_path / "cap.pcm")
    with pytest.raises(voxcpm_tts.VoxcpmJobError) as e:
        voxcpm_tts._scarica("https://r2.esempio/x?firma", dest)
    assert "HTTP 403" in str(e.value)
    assert len(chiamate) == 1
    assert pause == []


def test_scarica_ritenta_un_5xx(tmp_path, monkeypatch):
    monkeypatch.setattr(voxcpm_tts, "_dormi", lambda _s: None)
    chiamate = _get_a_sequenza(monkeypatch, [
        _RispostaGet(b"", _http_error(503)), _RispostaGet(b"abcd")])
    dest = str(tmp_path / "cap.pcm")
    voxcpm_tts._scarica("https://r2.esempio/x?firma", dest)
    assert open(dest, "rb").read() == b"abcd"
    assert len(chiamate) == 2


def test_download_r2_troncato_e_un_errore(tmp_path, monkeypatch):
    import storage_backend
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: True)
    monkeypatch.setattr(storage_backend, "presigned_put_url",
                        lambda key, ttl=None: "https://r2.esempio/x?firma")
    monkeypatch.setattr(storage_backend, "presigned_get_url",
                        lambda key, download_name=None, ttl=None: "https://r2.esempio/x?get")
    cancellate = []
    monkeypatch.setattr(storage_backend, "delete_object", cancellate.append)
    # Il worker dichiara 64 byte caricati, ma il download ne consegna solo
    # 32: un troncamento silenzioso scriverebbe un capitolo corto senza che
    # nulla a valle se ne accorga.
    monkeypatch.setattr(voxcpm_tts, "_scarica",
                        lambda url, dest: open(dest, "wb").write(b"\x07" * 32) and None)
    esito = {"s3": {"bytes": 64}, "sample_rate": 48000, "chars": 9,
             "audio_seconds": 1.0, "tts_seconds": 0.5, "failed_indices": []}
    finto = FintoRunJob(*[dict(esito)
                          for _ in range(voxcpm_tts.DELIVERY_RETRIES + 1)])
    with pytest.raises(voxcpm_tts.VoxcpmJobError) as e:
        sintetizza(finto, tmp_path, monkeypatch, key="voxcpm/j/ch1.pcm")
    assert "troncat" in str(e.value).lower()
    # Un troncamento e' un guasto del trasporto: il capitolo si risottomette
    # prima di arrendersi, e l'intermedio si cancella a ogni giro, perche'
    # il download parziale non lo salva.
    assert len(finto.payload) == voxcpm_tts.DELIVERY_RETRIES + 1
    assert cancellate == ["voxcpm/j/ch1.pcm"] * (voxcpm_tts.DELIVERY_RETRIES + 1)


def test_consegna_fallita_risottomette_il_capitolo(tmp_path, monkeypatch):
    # L'8/9/2026 un download caduto al capitolo 247 di 250 ha ucciso il job:
    # la sintesi era riuscita, era l'audio a non essere arrivato. Ora il
    # capitolo si rifa' a concorrenza invariata (la GPU non c'entra) e il
    # libro non si perde.
    import storage_backend
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: True)
    monkeypatch.setattr(storage_backend, "presigned_put_url",
                        lambda key, ttl=None: "https://r2.esempio/x?firma")
    monkeypatch.setattr(storage_backend, "presigned_get_url",
                        lambda key, download_name=None, ttl=None: "https://r2.esempio/x?get")
    cancellate = []
    monkeypatch.setattr(storage_backend, "delete_object", cancellate.append)
    giri = []

    def scarica(url, dest):
        giri.append(url)
        if len(giri) == 1:
            raise voxcpm_tts.VoxcpmConsegnaFallita(
                "scaricamento del capitolo da R2 fallito: ChunkedEncodingError")
        with open(dest, "wb") as f:
            f.write(b"\x07" * 64)

    monkeypatch.setattr(voxcpm_tts, "_scarica", scarica)
    esito = {"s3": {"bytes": 64}, "sample_rate": 48000, "chars": 9,
             "audio_seconds": 1.0, "tts_seconds": 0.5, "failed_indices": []}
    finto = FintoRunJob(dict(esito), dict(esito))
    stats, dest = sintetizza(finto, tmp_path, monkeypatch, key="voxcpm/j/ch1.pcm")
    assert os.path.getsize(dest) == 64
    assert len(finto.payload) == 2
    assert [p["input"]["concurrency"] for p in finto.payload] == [32, 32]
    assert stats["redone"] == 1
    assert stats["jobs"] == 2
    # La GPU si e' pagata due volte: entrambi i giri stanno nel conto.
    assert stats["tts_seconds"] == 1.0
    assert cancellate == ["voxcpm/j/ch1.pcm"] * 2


def test_upload_fallito_sul_worker_risottomette_il_capitolo(tmp_path, monkeypatch):
    # 13/10/2026: il worker ha sintetizzato ma non caricato, e il job e'
    # tornato FAILED. Il libro era a 31 capitoli su 32: ora il capitolo si
    # rifa' a concorrenza invariata con una URL firmata nuova.
    import storage_backend
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: True)
    firme = []

    def firma(key, ttl=None):
        firme.append(key)
        return f"https://r2.esempio/x?firma={len(firme)}"

    monkeypatch.setattr(storage_backend, "presigned_put_url", firma)
    monkeypatch.setattr(storage_backend, "presigned_get_url",
                        lambda key, download_name=None, ttl=None: "https://r2.esempio/x?get")
    cancellate = []
    monkeypatch.setattr(storage_backend, "delete_object", cancellate.append)
    monkeypatch.setattr(voxcpm_tts, "_scarica",
                        lambda url, dest: open(dest, "wb").write(b"\x07" * 64) and None)
    esito = {"s3": {"bytes": 64}, "sample_rate": 48000, "chars": 9,
             "audio_seconds": 1.0, "tts_seconds": 0.5, "failed_indices": []}
    finto = FintoRunJob(
        voxcpm_tts.VoxcpmConsegnaFallita(
            "job j-1 FAILED: upload su presigned PUT fallito", "j-1"),
        dict(esito))
    stats, dest = sintetizza(finto, tmp_path, monkeypatch, key="voxcpm/j/ch1.pcm")
    assert os.path.getsize(dest) == 64
    assert [p["input"]["concurrency"] for p in finto.payload] == [32, 32]
    p1, p2 = (p["input"]["s3"]["put_url"] for p in finto.payload)
    assert p1 != p2
    assert stats["redone"] == 1
    # Un PUT caduto a meta' puo' lasciare un oggetto: si toglie prima del
    # giro nuovo, e poi come sempre dopo il download.
    assert cancellate == ["voxcpm/j/ch1.pcm"] * 2


def test_upload_fallito_a_oltranza_perde_il_capitolo(tmp_path, monkeypatch):
    import storage_backend
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: True)
    monkeypatch.setattr(storage_backend, "presigned_put_url",
                        lambda key, ttl=None: "https://r2.esempio/x?firma")
    monkeypatch.setattr(storage_backend, "delete_object", lambda k: None)
    finto = FintoRunJob(*[
        voxcpm_tts.VoxcpmConsegnaFallita("upload su presigned PUT fallito")
        for _ in range(voxcpm_tts.DELIVERY_RETRIES + 1)])
    with pytest.raises(voxcpm_tts.VoxcpmConsegnaFallita):
        sintetizza(finto, tmp_path, monkeypatch, key="voxcpm/j/ch1.pcm")
    assert len(finto.payload) == voxcpm_tts.DELIVERY_RETRIES + 1


def test_consegna_fallita_a_oltranza_perde_il_capitolo(tmp_path, monkeypatch):
    import storage_backend
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: True)
    monkeypatch.setattr(storage_backend, "presigned_put_url",
                        lambda key, ttl=None: "https://r2.esempio/x?firma")
    monkeypatch.setattr(storage_backend, "presigned_get_url",
                        lambda key, download_name=None, ttl=None: "https://r2.esempio/x?get")
    monkeypatch.setattr(storage_backend, "delete_object", lambda k: None)

    def scarica_rotto(url, dest):
        raise voxcpm_tts.VoxcpmConsegnaFallita(
            "scaricamento del capitolo da R2 fallito: ConnectionError")

    monkeypatch.setattr(voxcpm_tts, "_scarica", scarica_rotto)
    esito = {"s3": {"bytes": 64}, "sample_rate": 48000, "chars": 9,
             "audio_seconds": 1.0, "tts_seconds": 0.5, "failed_indices": []}
    finto = FintoRunJob(*[dict(esito)
                          for _ in range(voxcpm_tts.DELIVERY_RETRIES + 1)])
    with pytest.raises(voxcpm_tts.VoxcpmConsegnaFallita) as e:
        sintetizza(finto, tmp_path, monkeypatch, key="voxcpm/j/ch1.pcm")
    assert "ConnectionError" in str(e.value)
    assert len(finto.payload) == voxcpm_tts.DELIVERY_RETRIES + 1
    assert not os.path.exists(str(tmp_path / "cap.pcm"))


def test_download_r2_fallito_cancella_comunque_l_intermedio(tmp_path, monkeypatch):
    import storage_backend
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: True)
    monkeypatch.setattr(storage_backend, "presigned_put_url",
                        lambda key, ttl=None: "https://r2.esempio/x?firma")
    monkeypatch.setattr(storage_backend, "presigned_get_url",
                        lambda key, download_name=None, ttl=None: "https://r2.esempio/x?get")
    cancellate = []
    monkeypatch.setattr(storage_backend, "delete_object", cancellate.append)

    def scarica_rotto(url, dest):
        raise voxcpm_tts.VoxcpmJobError("scaricamento del capitolo da R2 fallito")

    monkeypatch.setattr(voxcpm_tts, "_scarica", scarica_rotto)
    finto = FintoRunJob({"s3": {"bytes": 64}, "sample_rate": 48000, "chars": 9,
                         "audio_seconds": 1.0, "tts_seconds": 0.5,
                         "failed_indices": []})
    with pytest.raises(voxcpm_tts.VoxcpmJobError):
        sintetizza(finto, tmp_path, monkeypatch, key="voxcpm/j/ch1.pcm")
    # L'intermedio e' gia' su R2 anche se il download e' fallito: lasciarlo
    # li' sarebbe pagare storage per un file che nessuno riprova a scaricare
    # con questa stessa chiave.
    assert cancellate == ["voxcpm/j/ch1.pcm"]


def test_cancellazione_r2_fallita_non_perde_il_capitolo(tmp_path, monkeypatch):
    # Il capitolo e' gia' scritto su disco quando la cancellazione fallisce:
    # buttare via il risultato per un bucket irraggiungibile sarebbe perdere
    # lavoro buono per un problema di pulizia.
    import storage_backend
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: True)
    monkeypatch.setattr(storage_backend, "presigned_put_url",
                        lambda key, ttl=None: "https://r2.esempio/x?firma")
    monkeypatch.setattr(storage_backend, "presigned_get_url",
                        lambda key, download_name=None, ttl=None: "https://r2.esempio/x?get")

    def rotta(k):
        raise RuntimeError("bucket irraggiungibile")

    monkeypatch.setattr(storage_backend, "delete_object", rotta)
    monkeypatch.setattr(voxcpm_tts, "_scarica",
                        lambda url, dest: open(dest, "wb").write(b"\x07" * 64) and None)
    finto = FintoRunJob({"s3": {"bytes": 64}, "sample_rate": 48000, "chars": 9,
                         "audio_seconds": 1.0, "tts_seconds": 0.5,
                         "failed_indices": []})
    stats, dest = sintetizza(finto, tmp_path, monkeypatch, key="voxcpm/j/ch1.pcm")
    assert os.path.getsize(dest) == 64
    assert stats["bytes"] == 64


def test_invalidare_il_catalogo_svuota_la_cache_dei_campioni(tmp_path, monkeypatch):
    # La cache dei campioni vive in voxcpm_tts, ma la sorgente di verita' e'
    # il catalogo: se qualcuno rigenera le voci e invalida il catalogo (o
    # sposta ABM_VOXCPM_CATALOG_DIR su una cartella nuova), la cache deve
    # seguirlo, non restare con il wav della cartella precedente.
    letture = {"n": 0}
    vero = voxcpm_catalog.sample_path

    def conta(vid):
        letture["n"] += 1
        return vero(vid)

    monkeypatch.setattr(voxcpm_catalog, "sample_path", conta)
    voxcpm_tts.clone_block(VOCE)
    assert letture["n"] == 1
    assert voxcpm_tts._clone_cache

    monkeypatch.setenv("ABM_VOXCPM_CATALOG_DIR", FIXTURE)
    voxcpm_catalog.invalidate_cache()
    assert not voxcpm_tts._clone_cache

    voxcpm_tts.clone_block(VOCE)
    assert letture["n"] == 2


def test_la_coda_tagliata_sa_dove_comincia_nel_capitolo():
    # I campioni dei chunk (48 kHz, dopo lo stretch) fissano l'inizio di
    # ciascuno dentro il PCM del capitolo: e' il minuto da cui ascoltarla.
    dett = voxcpm_tts._dettaglio_code_tagliate(
        [2], {}, CHUNKS, campioni=[48000, 96000, 24000], sample_rate=48000)
    assert dett[0]["inizio_s"] == 3.0


def test_senza_campioni_coerenti_niente_minuto():
    # Un conteggio che non torna coi chunk darebbe un minuto sbagliato.
    dett = voxcpm_tts._dettaglio_code_tagliate(
        [1], {}, CHUNKS, campioni=[48000, 96000], sample_rate=48000)
    assert "inizio_s" not in dett[0]
    dett = voxcpm_tts._dettaglio_code_tagliate([1], {}, CHUNKS)
    assert "inizio_s" not in dett[0]


def test_motore_compromesso_aspetta_che_il_worker_esca(tmp_path, monkeypatch,
                                                      caplog):
    # 13/10/2026: il capitolo rimandato subito finiva al worker guasto, ancora
    # nella sua grazia di spegnimento, e tornava respinto piu' volte di fila.
    pause = []
    finto = FintoRunJob(
        voxcpm_tts.VoxcpmMotoreCompromesso("engine_dead OOM", "jM"),
        esito_ok())
    with caplog.at_level("WARNING", logger="voxcpm_tts"):
        sintetizza(finto, tmp_path, monkeypatch, sleep=pause.append)
    assert pause == [15.0]
    assert any("cap.pcm: motore compromesso (job jM), pausa di 15 s" in r.getMessage()
               for r in caplog.records)
    monkeypatch.setenv("ABM_VOXCPM_DEAD_ENGINE_PAUSE_SEC", "30")
    assert voxcpm_tts.dead_engine_pause_sec() == 30.0


def test_worker_bloccato_si_rifa_senza_pausa(tmp_path, monkeypatch):
    pause = []
    finto = FintoRunJob(
        voxcpm_tts.VoxcpmBloccato("giro oltre il tetto", "jB"), esito_ok())
    sintetizza(finto, tmp_path, monkeypatch, sleep=pause.append)
    assert pause == []


class PostoSpia:
    """Al posto di un `_Posto`: annota quando lo si prende e lo si lascia."""

    def __init__(self, eventi):
        self.eventi = eventi

    def prendi(self, cancelled=None):
        self.eventi.append("prendi")

    def lascia(self):
        self.eventi.append("lascia")


def _spia_job_e_consegna(monkeypatch, eventi, finto):
    def run_job(payload, **kw):
        eventi.append("job")
        return finto(payload, **kw)

    consegna = voxcpm_tts._consegna

    def _consegna(*a, **kw):
        eventi.append("consegna")
        return consegna(*a, **kw)

    monkeypatch.setattr(voxcpm_tts, "run_job", run_job)
    monkeypatch.setattr(voxcpm_tts, "_consegna", _consegna)


def test_il_posto_si_lascia_prima_di_scaricare(tmp_path, monkeypatch):
    # Il worker resta fermo dal job chiuso alla sottomissione del lotto
    # dopo: tenere il posto anche durante lo scaricamento lo portava oltre
    # l'idle timeout dell'endpoint, e ogni lotto ripagava il build.
    eventi = []
    _spia_job_e_consegna(monkeypatch, eventi, FintoRunJob(esito_ok()))
    voxcpm_tts.synthesize_chapter(CHUNKS, VOCE, str(tmp_path / "cap.pcm"),
                                  sleep=lambda _s: None,
                                  posto=PostoSpia(eventi))
    assert eventi == ["prendi", "job", "lascia", "consegna"]


def test_il_rifacimento_riprende_il_posto_dopo_la_pausa(tmp_path, monkeypatch):
    # La pausa di ritentativo si fa a posto libero: un altro lotto puo'
    # usarlo, e il rifacimento lo riprende per il suo job.
    eventi = []
    _spia_job_e_consegna(monkeypatch, eventi, FintoRunJob(
        voxcpm_tts.VoxcpmMotoreCompromesso("engine_dead OOM", "jM"),
        esito_ok()))
    voxcpm_tts.synthesize_chapter(CHUNKS, VOCE, str(tmp_path / "cap.pcm"),
                                  sleep=lambda _s: eventi.append("pausa"),
                                  posto=PostoSpia(eventi))
    assert eventi == ["prendi", "job", "lascia", "pausa",
                      "prendi", "job", "lascia", "consegna"]


def test_il_posto_si_lascia_anche_se_il_job_fallisce(tmp_path, monkeypatch):
    eventi = []
    _spia_job_e_consegna(monkeypatch, eventi, FintoRunJob(
        voxcpm_tts.VoxcpmJobError("rotto", "jX")))
    with pytest.raises(voxcpm_tts.VoxcpmJobError):
        voxcpm_tts.synthesize_chapter(CHUNKS, VOCE, str(tmp_path / "cap.pcm"),
                                      sleep=lambda _s: None,
                                      posto=PostoSpia(eventi))
    assert eventi == ["prendi", "job", "lascia"]


# --- Rattoppo dei silenzi (03/12/2026, ie9bRXAg) ---------------------------
# Tre parti da ~255 chunk rifatte per intero tre volte per 13-45 chunk a
# silenzio, sempre diversi: il libro rimborsato con 39.178 s d'audio gia'
# pronti. Ora si rimandano solo i caduti e il loro audio si ricuce al posto
# del secondo di silenzio, coi `chunk_samples`.

def _pcm(*pezzi):
    return b"".join(bytes([b, 0]) * n for b, n in pezzi)


def esito_bucato(failed=(1,), **extra):
    # Chunk 0 e 2 sani (100 campioni), il caduto e' un segnaposto di 50 zeri.
    pcm = _pcm((1, 100), (0, 50), (3, 100))
    return esito_ok(pcm=pcm, failed_indices=list(failed),
                    chunk_samples=[100, 50, 100], **extra)


def test_i_soli_chunk_a_silenzio_si_ricuciono(tmp_path, monkeypatch):
    toppa = esito_ok(pcm=_pcm((7, 80)), chunk_samples=[80])
    finto = FintoRunJob(esito_bucato(), toppa)
    stats, dest = sintetizza(finto, tmp_path, monkeypatch)
    # Il secondo job porta solo il chunk caduto, a concorrenza stretta.
    assert finto.payload[1]["input"]["chunks"] == ["Seconda frase."]
    assert [p["input"]["concurrency"] for p in finto.payload] == [32, 24]
    with open(dest, "rb") as f:
        assert f.read() == _pcm((1, 100), (7, 80), (3, 100))
    assert stats["chunk_samples"] == [100, 80, 100]
    assert stats["silenzi_rattoppati"] == 1
    assert stats["redone"] == 0 and stats["jobs"] == 2
    assert stats["bytes"] == 2 * 280
    assert stats["audio_seconds"] == round(280 / 48000, 2)
    assert not os.path.exists(dest + ".rattoppo")


def test_il_rattoppo_ritenta_solo_chi_e_ancora_caduto(tmp_path, monkeypatch):
    pcm = _pcm((1, 100), (0, 50), (0, 50))
    primo = esito_ok(pcm=pcm, failed_indices=[1, 2],
                     chunk_samples=[100, 50, 50])
    toppa1 = esito_ok(pcm=_pcm((7, 60), (0, 50)), failed_indices=[1],
                      chunk_samples=[60, 50])
    toppa2 = esito_ok(pcm=_pcm((8, 70)), chunk_samples=[70])
    finto = FintoRunJob(primo, toppa1, toppa2)
    stats, dest = sintetizza(finto, tmp_path, monkeypatch)
    assert finto.payload[1]["input"]["chunks"] == ["Seconda frase.",
                                                   "Terza frase."]
    assert finto.payload[2]["input"]["chunks"] == ["Terza frase."]
    assert [p["input"]["concurrency"] for p in finto.payload] == [32, 24, 18]
    with open(dest, "rb") as f:
        assert f.read() == _pcm((1, 100), (7, 60), (8, 70))
    assert stats["silenzi_rattoppati"] == 2


def test_rattoppo_esaurito_rifa_il_capitolo(tmp_path, monkeypatch):
    toppe = [esito_ok(pcm=_pcm((0, 50)), failed_indices=[0],
                      chunk_samples=[50])
             for _ in range(voxcpm_tts.SILENCE_PATCH_RETRIES)]
    finto = FintoRunJob(esito_bucato(), *toppe, esito_ok())
    stats, dest = sintetizza(finto, tmp_path, monkeypatch)
    assert len(finto.payload) == 2 + voxcpm_tts.SILENCE_PATCH_RETRIES
    assert len(finto.payload[-1]["input"]["chunks"]) == 3
    assert stats["redone"] == 1
    with open(dest, "rb") as f:
        assert f.read() == b"\x01\x02" * 100


def test_rattoppo_caduto_rifa_il_capitolo(tmp_path, monkeypatch, caplog):
    finto = FintoRunJob(
        esito_bucato(),
        voxcpm_tts.VoxcpmMotoreCompromesso("engine_dead OOM", "jM"),
        esito_ok())
    with caplog.at_level("WARNING", logger="voxcpm_tts"):
        stats, _ = sintetizza(finto, tmp_path, monkeypatch)
    assert len(finto.payload[-1]["input"]["chunks"]) == 3
    assert stats["redone"] == 1
    assert any("rattoppo dei silenzi caduto" in r.getMessage()
               for r in caplog.records)


def test_worker_senza_chunk_samples_rifa_il_capitolo(tmp_path, monkeypatch):
    finto = FintoRunJob(esito_ok(failed_indices=[1]), esito_ok())
    stats, _ = sintetizza(finto, tmp_path, monkeypatch)
    assert len(finto.payload) == 2
    assert len(finto.payload[1]["input"]["chunks"]) == 3
    assert stats["silenzi_rattoppati"] == 0


def test_le_cause_dei_silenzi_arrivano_nel_log(tmp_path, monkeypatch, caplog):
    primo = esito_bucato(failed=(1,), timeout_indices=[1],
                         failed_errors={"1": "ChunkScaduto: oltre i 180s"})
    finto = FintoRunJob(primo, esito_ok(pcm=_pcm((7, 80)), chunk_samples=[80]))
    with caplog.at_level("WARNING", logger="voxcpm_tts"):
        stats, _ = sintetizza(finto, tmp_path, monkeypatch)
    righe = [r.getMessage() for r in caplog.records]
    assert any("1 chunk su 3 a silenzio" in r and "scaduti 1 su 1" in r
               for r in righe)
    assert stats["chunk_scaduti"] == 1


def test_cause_silenzio_con_errori_e_worker_vecchio():
    riga, n = voxcpm_tts._cause_silenzio(
        {"timeout_indices": [], "failed_errors": {"4": "RuntimeError: boh"}},
        [4])
    assert n == 0 and "4: RuntimeError: boh" in riga
    riga, n = voxcpm_tts._cause_silenzio({}, [4])
    assert n == 0 and "non riportata" in riga
