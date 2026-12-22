"""La sezione privacy sulle voci campionate (spec §11): presente in IT ed EN,
numerazione delle sezioni coerente, data aggiornata, riga di riassunto SEO
in tutte le lingue."""
import pathlib
import re

import privacy_content
import seo_content


def _html(lang):
    return privacy_content.render_privacy_page(lang)


def test_sezione_voci_campionate_it_en():
    it = _html("it")
    en = _html("en")
    assert "Voci campionate" in it and "voci campionate" in it.lower()
    assert "Sampled voices" in en and "sampled voice" in en.lower()
    for h in (it, en):
        assert "voice_code" not in h
    for kw in ("20", "email", "codice"):
        assert kw in it
    for kw in ("20", "email", "code"):
        assert kw in en


def test_studio_e_voci_campionate_in_informativa():
    """Con il modello studio il campione parte verso il fornitore a ogni
    sintesi (ABM_FISH_CLONES): l'informativa lo dice e il fornitore e' in §5."""
    assert "Fish Audio" in _html("it") and "Fish Audio" in _html("en")
    assert "con il modello studio il campione viene trasmesso" in _html("it")
    assert "with the studio model the sample is transmitted" in _html("en")


def test_tabella_fornitori_cita_runpod():
    """I4: il fornitore che esegue la sintesi vocale delle voci campionate
    (RunPod) compare nella tabella §5 di entrambe le lingue; la trascrizione
    ASR resta sui nostri server e non ha una riga propria (spec §5.4)."""
    for lang in ("it", "en"):
        assert "RunPod" in _html(lang), lang


def test_ripiego_del_modello_studio_in_informativa_e_consenso():
    """Col ripiego d'emergenza (ABM_FISH_EMERGENCY_CLONES) campione e testo
    possono finire su un server temporaneo presso RunPod: lo dicono
    l'informativa e, senza nomi di fornitori, il consenso in ogni lingua."""
    assert "server temporaneo che gestiamo noi presso RunPod" in _html("it")
    assert "temporary server that we operate at RunPod" in _html("en")
    js = pathlib.Path("templates/_fragments/i18n_data.js").read_text(encoding="utf-8")
    consensi = re.findall(r'vc_p1_t2:"([^"]*)"', js)
    riserva = ("riserva", "backup", "secours", "reserva", "Ersatzserver", "备用", "बैकअप")
    assert len(consensi) == 7
    assert all(any(k in t for k in riserva) for t in consensi)
    assert not any(n in t.lower() for t in consensi for n in ("fish", "runpod", "drama"))


def test_numerazione_sezioni_coerente():
    for lang in ("it", "en"):
        nums = [int(n) for n in re.findall(r"<h2[^>]*>\s*(\d+)\.", _html(lang))]
        assert nums == list(range(1, len(nums) + 1)), nums
        assert len(nums) == 11


def test_data_aggiornata():
    assert privacy_content._LAST_UPDATED["it"].endswith("2026")
    assert "dicembre" in privacy_content._LAST_UPDATED["it"]
    assert "December" in privacy_content._LAST_UPDATED["en"]


def test_riassunto_seo_in_tutte_le_lingue():
    for lang in ("it", "en", "fr", "es", "de", "zh", "hi"):
        blob = seo_content._CONTENT[lang]["privacy"]
        testo = str(blob).lower()
        assert any(
            k in testo for k in ("voce", "voice", "voix", "voz", "stimme", "声音", "आवाज़")
        ), lang
