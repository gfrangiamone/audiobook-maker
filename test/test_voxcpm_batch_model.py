"""Modello «ABM TTS (batch)» su VoxCPM (02/12/2026): id voce `voxcpm:batch:...`,
voci campionate del fast riusate, listino separato da fast e Pocket, mai
gratuito, selettore `ABM_BATCH_ENGINE`."""
import os
import types

import pytest

import env_utils
import free_quota
import generation_engine as ge
import pricing_common
import tts_engines
import voice_clone
import voice_utils
import voxcpm_catalog
import voxcpm_ranking
import voxcpm_tts

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "voxcpm_catalog")
FAST = "voxcpm:v2:it-IT/Stefano"
BATCH = "voxcpm:batch:v2:it-IT/Stefano"
TOK = "a" * 32
MINE = "voxcpm:mine:" + TOK
BATCH_MINE = "voxcpm:batch:mine:" + TOK


@pytest.fixture
def configurato(monkeypatch):
    """Endpoint, chiave, catalogo, tariffa fast e R2 acceso; batch su VoxCPM."""
    monkeypatch.setenv("ABM_VOXCPM_ENDPOINT_ID", "abc123endpoint")
    monkeypatch.setenv("ABM_VOXCPM_API_KEY", "rp-chiave-finta")
    monkeypatch.setenv("ABM_VOXCPM_CATALOG_DIR", FIXTURE)
    monkeypatch.setenv("ABM_VOXCPM_RATE_EUR_PER_MCHAR", "4.00")
    for name in ("ABM_BATCH_ENGINE", "ABM_VOXCPM_BATCH_RATE_EUR_PER_MCHAR",
                 "ABM_VOXCPM_BATCH_MIN_PRICE_EUR", "ABM_POCKET_RATE_EUR_PER_MCHAR",
                 "ABM_POCKET_MIN_PRICE_EUR"):
        monkeypatch.delenv(name, raising=False)
    import storage_backend
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: True)
    voxcpm_catalog.invalidate_cache()
    yield
    voxcpm_catalog.invalidate_cache()


# --- id voce -------------------------------------------------------------------

def test_id_batch_e_id_fast():
    assert voice_utils.is_voxcpm_batch_voice(BATCH) and voice_utils.is_voxcpm_batch_voice(BATCH_MINE)
    assert not voice_utils.is_voxcpm_batch_voice(FAST) and not voice_utils.is_voxcpm_batch_voice(None)
    assert voice_utils.fast_voice_id(BATCH) == FAST and voice_utils.fast_voice_id(BATCH_MINE) == MINE
    assert voice_utils.fast_voice_id(FAST) == FAST and voice_utils.fast_voice_id(None) is None
    assert voice_utils.batch_voice_id(FAST) == BATCH and voice_utils.batch_voice_id(MINE) == BATCH_MINE
    assert voice_utils.batch_voice_id(BATCH) == BATCH
    assert voice_utils.batch_voice_id("pocket:v1:it-IT/Stefano") == "pocket:v1:it-IT/Stefano"
    # Stesso motore del fast: la sintesi e' la stessa, cambia il trasporto.
    assert voice_utils.engine_for_voice(BATCH) == "voxcpm" and voice_utils.is_premium_voice(BATCH)


def test_voce_campionata_batch_e_la_stessa_del_fast():
    assert voice_utils.is_cloned_voice(BATCH_MINE)
    assert voice_utils.clone_token(BATCH_MINE) == TOK == voice_clone.token_of(BATCH_MINE)
    assert not voice_utils.is_cloned_voice(BATCH)
    # Il token resta un segreto anche nella forma batch.
    assert voice_utils.voice_for_log(BATCH_MINE) == voice_utils.CLONED_VOICE_LOG_LABEL
    assert ge._friendly_voice_name(BATCH_MINE) == "Your voice"
    assert ge._friendly_voice_name(BATCH) == "Stefano"


def test_catalogo_risolve_la_voce_batch_al_record_fast(configurato):
    rec = voxcpm_catalog.parse_voice_id(BATCH)
    assert rec["id"] == FAST and rec["locale"] == "it-IT"
    assert voxcpm_catalog.sample_path(BATCH) == voxcpm_catalog.sample_path(FAST)
    with pytest.raises(ValueError):
        voxcpm_catalog.parse_voice_id(BATCH_MINE)
    with pytest.raises(ValueError):
        voxcpm_catalog.parse_voice_id("voxcpm:batch:batch:v2:it-IT/Stefano")


# --- selettore -------------------------------------------------------------------

def test_env_choice(monkeypatch):
    monkeypatch.delenv("ABM_X_CHOICE", raising=False)
    assert env_utils.env_choice("ABM_X_CHOICE", "a", ("a", "b")) == "a"
    monkeypatch.setenv("ABM_X_CHOICE", " B ")
    assert env_utils.env_choice("ABM_X_CHOICE", "a", ("a", "b")) == "b"
    monkeypatch.setenv("ABM_X_CHOICE", "c")
    assert env_utils.env_choice("ABM_X_CHOICE", "a", ("a", "b")) == "a"


def test_selettore_batch(monkeypatch):
    monkeypatch.delenv("ABM_BATCH_ENGINE", raising=False)
    assert voice_utils.batch_engine() == "voxcpm"
    monkeypatch.setenv("ABM_BATCH_ENGINE", "Pocket")
    assert voice_utils.batch_engine() == "pocket"
    monkeypatch.setenv("ABM_BATCH_ENGINE", "pockett")
    assert voice_utils.batch_engine() == "voxcpm"


def test_batch_disponibile_solo_se_scelto_a_tariffa_e_con_r2(configurato, monkeypatch):
    eng = tts_engines.ENGINES["voxcpm"]
    assert voxcpm_tts.batch_available() and eng.is_available(BATCH)
    monkeypatch.setenv("ABM_BATCH_ENGINE", "pocket")
    assert not eng.is_available(BATCH) and eng.is_available(FAST) and eng.is_available()
    monkeypatch.delenv("ABM_BATCH_ENGINE")
    monkeypatch.setenv("ABM_VOXCPM_BATCH_RATE_EUR_PER_MCHAR", "0")
    assert not voxcpm_tts.batch_available()
    monkeypatch.delenv("ABM_VOXCPM_BATCH_RATE_EUR_PER_MCHAR")
    import storage_backend
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: False)
    assert not voxcpm_tts.batch_available()
    # Il fast non dipende dal batch.
    assert voxcpm_tts.is_available() and eng.is_available(FAST)


def test_gate_rifiuta_il_batch_non_disponibile(configurato, monkeypatch):
    import audiobook_app
    with audiobook_app.app.test_request_context():
        assert audiobook_app._premium_model_gate(BATCH) is None
        monkeypatch.setenv("ABM_BATCH_ENGINE", "pocket")
        resp, status = audiobook_app._premium_model_gate(BATCH)
        assert status == 400 and resp.get_json()["error"] == "batch_not_configured"
        assert audiobook_app._premium_model_gate(FAST) is None


# --- listino ---------------------------------------------------------------------

def test_listino_batch_separato_da_fast_e_pocket(configurato, monkeypatch):
    big = voxcpm_tts.compute_user_price_eur(1_000_000, "it", BATCH)
    assert big["list_price_eur"] == big["user_price_eur"] == 11.0 and not big["is_free"]
    small = voxcpm_tts.compute_user_price_eur(10_000, "it", BATCH)
    assert small["list_price_eur"] == 0.11 and small["user_price_eur"] == 0.5
    assert voxcpm_tts.compute_user_price_eur(0, "it", BATCH)["user_price_eur"] == 0.5
    # Il fast resta al suo listino, con la sua soglia gratuita.
    assert voxcpm_tts.compute_user_price_eur(1_000_000, "it", FAST)["list_price_eur"] == 4.0
    assert voxcpm_tts.compute_user_price_eur(10_000, "it")["is_free"]
    # La tariffa Pocket non tocca il batch VoxCPM, e viceversa.
    monkeypatch.setenv("ABM_POCKET_RATE_EUR_PER_MCHAR", "30")
    monkeypatch.setenv("ABM_POCKET_MIN_PRICE_EUR", "2")
    assert voxcpm_tts.compute_user_price_eur(1_000_000, "it", BATCH)["list_price_eur"] == 11.0
    monkeypatch.setenv("ABM_VOXCPM_BATCH_RATE_EUR_PER_MCHAR", "8")
    monkeypatch.setenv("ABM_VOXCPM_BATCH_MIN_PRICE_EUR", "1")
    import pocket_tts
    assert pocket_tts.compute_user_price_eur(1_000_000)["list_price_eur"] == 30.0
    p = voxcpm_tts.compute_user_price_eur(1_000_000, "it", BATCH_MINE)
    assert p["list_price_eur"] == 8.0
    assert voxcpm_tts.compute_user_price_eur(10_000, "it", BATCH)["user_price_eur"] == 1.0


def test_listino_batch_pesa_la_lingua(configurato):
    it = voxcpm_tts.compute_user_price_eur(1_000_000, "it", BATCH)
    zh = voxcpm_tts.compute_user_price_eur(1_000_000, "zh", BATCH)
    assert zh["lang_factor"] == voxcpm_tts.lang_price_factor("zh") > 1
    assert zh["list_price_eur"] == round(it["list_price_eur"] * zh["lang_factor"], 2)


def test_never_free_parita_col_vecchio_listino_pocket():
    # Prima di char_rate_price_never_free il listino Pocket era scritto a mano.
    for chars, rate, minimo in ((0, 11.0, 0.5), (10_000, 11.0, 0.5), (1_234_567, 11.0, 0.5),
                                (999_999, 20.0, 1.5), (45_454, 11.0, 0.5)):
        vecchio = round(chars / 1_000_000.0 * rate, 2)
        nuovo = pricing_common.char_rate_price_never_free(chars, rate, 0.0, minimo)
        assert nuovo["list_price_eur"] == vecchio
        assert nuovo["user_price_eur"] == round(max(vecchio, minimo), 2)
        assert nuovo["is_free"] is False and nuovo["cost_usd"] == 0.0


def test_stima_e_trattenuta_usano_il_listino_batch(configurato):
    chs = [types.SimpleNamespace(title="", text="Uno due tre."),
           types.SimpleNamespace(title="", text="Quattro.")]
    est = tts_engines.estimate("voxcpm", chs, BATCH, language="it")
    assert est["model_key"] == "batch" and est["model_label"] == "ABM TTS (batch)"
    assert est["user_price_eur"] == 0.5 and not est["is_free"]
    fast = tts_engines.estimate("voxcpm", chs, FAST, language="it")
    assert fast["model_key"] == "v2" and fast["model_label"] == "ABM TTS (fast)" and fast["is_free"]
    job = {"voxcpm_actual": {"chars": 500_000}}
    eng = tts_engines.ENGINES["voxcpm"]
    assert eng.consumed_list_price_eur(job, BATCH, "it") == 5.5
    assert eng.consumed_list_price_eur(job, FAST, "it") == 2.0


def test_etichette_e_chiave_audit(configurato):
    assert voxcpm_tts.model_id(BATCH) == voxcpm_catalog.BATCH_MODEL_ID == "batch"
    assert voxcpm_tts.model_id(BATCH_MINE) == "batch" and voxcpm_tts.model_id(MINE) == "v2"
    assert ge._premium_model_label(BATCH) == "ABM TTS (batch)"
    assert ge._premium_model_label(FAST) == "ABM TTS (fast)"
    import pocket_catalog
    assert pocket_catalog.MODEL_LABEL == voxcpm_catalog.BATCH_MODEL_LABEL


# --- quota gratuita ----------------------------------------------------------------

def test_batch_mai_gratuito(configurato, monkeypatch, tmp_path):
    monkeypatch.setenv("ABM_DATA_DIR", str(tmp_path))
    assert free_quota.never_free(BATCH) and free_quota.never_free(BATCH_MINE)
    assert not free_quota.never_free(FAST)
    assert free_quota._premium_threshold_eur(BATCH) == 0.0
    assert free_quota._premium_free_max_chars(BATCH) == 0
    d = free_quota.decision("cid-x", BATCH, 0.11, job_id="J1", book_chars=10_000, language="it")
    assert d["due_eur"] == 0.5 and not d["is_free"]
    assert free_quota.decision("cid-x", BATCH, 3.2)["due_eur"] == 3.2
    monkeypatch.setenv("ABM_VOXCPM_BATCH_MIN_PRICE_EUR", "0.8")
    assert free_quota._premium_floor_eur(BATCH) == 0.8
    # Il fast sotto soglia resta gratuito.
    assert free_quota.decision("cid-y", FAST, 0.11, job_id="J2", book_chars=10_000,
                               language="it")["is_free"]


# --- classifica ------------------------------------------------------------------

def test_classifica_conta_il_batch_sulla_voce_fast(monkeypatch, tmp_path):
    monkeypatch.setenv("ABM_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(voxcpm_ranking, "_righe_generate", lambda: [])
    voxcpm_ranking.invalidate_cache()
    try:
        assert voxcpm_ranking.punto(FAST, "J1") == 1
        assert voxcpm_ranking.punto(BATCH, "J2") == 2
        assert voxcpm_ranking.punti(BATCH) == voxcpm_ranking.punti(FAST) == (2, 2)
    finally:
        voxcpm_ranking.invalidate_cache()
