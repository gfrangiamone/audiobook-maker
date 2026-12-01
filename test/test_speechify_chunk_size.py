"""Cap dei chunk Speechify: 1800 caratteri (l'endpoint rifiuta oltre 2000
caratteri parlati) e tetti piu' bassi per cinese, giapponese e coreano, dove
un carattere dura di piu' (prova 01/12/2026: un chunk cinese da 1900
caratteri erano 6 minuti di audio e 31 s di risposta)."""
import speechify_tts
import tts_split

EN = "speechify:simba-3.5:hugh_32"
ZH = "speechify:simba-3.5:xubai"


def test_speechify_chunk_cap_is_1800():
    got = tts_split._pick_chunk_max_chars(EN, "en")
    assert got == speechify_tts.CHUNK_MAX_CHARS == 1800


def test_speechify_chunk_cap_leaves_ssml_headroom():
    cap = tts_split._pick_chunk_max_chars(EN, "en")
    worst_ssml_overhead = len(
        '<speak><prosody rate="+100%"><speechify:style emotion="surprised">'
        '</speechify:style></prosody></speak>'
    )
    assert cap + worst_ssml_overhead < 2000


def test_cap_per_lingua_cjk():
    assert speechify_tts.chunk_max_chars("zh") == 500
    assert speechify_tts.chunk_max_chars("ja-JP") == 650
    assert speechify_tts.chunk_max_chars("ko") == 700
    assert speechify_tts.chunk_max_chars("it") == 1800


def test_la_lingua_della_voce_vince_su_quella_del_libro():
    # Libro senza lingua nei metadati (TXT) o dichiarata male: decide la voce.
    assert tts_split._pick_chunk_max_chars(ZH, "") == 500
    assert tts_split._pick_chunk_max_chars(ZH, "en") == 500
    assert tts_split._pick_chunk_max_chars(EN, "zh") == 1800
    # Voce fuori catalogo: la lingua del libro.
    assert speechify_tts.chunk_max_chars("zh", "speechify:simba-3.5:gone") == 500


def test_other_engines_chunk_caps_unchanged():
    assert tts_split._pick_chunk_max_chars("en-US-AriaNeural", "en") == 2000
    assert tts_split._pick_chunk_max_chars("gemini:flash31:Zephyr", "en") == 700


def test_chunk_max_chars_default_matches_constant():
    assert speechify_tts.chunk_max_chars() == speechify_tts.CHUNK_MAX_CHARS == 1800


def test_chunk_max_chars_env_override(monkeypatch):
    monkeypatch.setenv("ABM_SPEECHIFY_CHUNK_CHARS", "1200")
    assert speechify_tts.chunk_max_chars() == 1200
    assert tts_split._pick_chunk_max_chars(EN, "en") == 1200
    # Il globale non scavalca i tetti per lingua.
    assert tts_split._pick_chunk_max_chars(ZH, "zh") == 500


def test_chunk_max_chars_env_per_lingua(monkeypatch):
    monkeypatch.setenv("ABM_SPEECHIFY_CHUNK_CHARS_ZH", "400")
    monkeypatch.setenv("ABM_SPEECHIFY_CHUNK_CHARS_IT", "1500")
    assert tts_split._pick_chunk_max_chars(ZH, "zh") == 400
    assert speechify_tts.chunk_max_chars("it") == 1500
    assert speechify_tts.chunk_max_chars("en") == 1800


def test_chunk_max_chars_env_clamped_below_endpoint_limit(monkeypatch):
    monkeypatch.setenv("ABM_SPEECHIFY_CHUNK_CHARS", "5000")
    monkeypatch.setenv("ABM_SPEECHIFY_CHUNK_CHARS_JA", "10")
    cap = speechify_tts.chunk_max_chars()
    assert cap == speechify_tts.SAFE_MAX_CHUNK_CHARS
    assert cap < speechify_tts.ENDPOINT_MAX_INPUT_CHARS
    assert speechify_tts.chunk_max_chars("ja") == speechify_tts._CHUNK_MIN_CHARS


def test_chunk_max_chars_env_invalid_falls_back(monkeypatch):
    monkeypatch.setenv("ABM_SPEECHIFY_CHUNK_CHARS", "abc")
    monkeypatch.setenv("ABM_SPEECHIFY_CHUNK_CHARS_ZH", "abc")
    assert speechify_tts.chunk_max_chars() == speechify_tts.CHUNK_MAX_CHARS
    assert speechify_tts.chunk_max_chars("zh") == 500
