"""Modello «ABM TTS (batch)» su VoxCPM, lato vetrina (fase 3): voci batch in
/api/voices, stato `_pocket` col prefisso e le voci campionate, consegna
stimata dalla durata tipica dei batch, ascolto con l'id batch."""
import os

import pytest

import audiobook_app
import tts_engines
import voxcpm_batch_queue
import voxcpm_catalog
import voxcpm_tts

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "voxcpm_catalog")
FAST = "voxcpm:v2:it-IT/Stefano"
BATCH = "voxcpm:batch:v2:it-IT/Stefano"


@pytest.fixture
def configurato(monkeypatch, tmp_path):
    """Fast e batch su VoxCPM, R2 acceso, dati in tmp_path."""
    monkeypatch.setenv("ABM_VOXCPM_ENDPOINT_ID", "abc123endpoint")
    monkeypatch.setenv("ABM_VOXCPM_API_KEY", "rp-chiave-finta")
    monkeypatch.setenv("ABM_VOXCPM_CATALOG_DIR", FIXTURE)
    monkeypatch.setenv("ABM_VOXCPM_RATE_EUR_PER_MCHAR", "4.00")
    monkeypatch.setenv("ABM_DATA_DIR", str(tmp_path))
    for name in ("ABM_BATCH_ENGINE", "ABM_VOXCPM_BATCH_RATE_EUR_PER_MCHAR",
                 "ABM_VOXCPM_BATCH_MIN_PRICE_EUR", "ABM_VOXCPM_BATCH_MAX_ACTIVE",
                 "ABM_VOXCPM_BATCH_TIMEOUT_S"):
        monkeypatch.delenv(name, raising=False)
    import storage_backend
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: True)
    voxcpm_catalog.invalidate_cache()
    audiobook_app._invalidate_voices_cache()
    yield tmp_path
    voxcpm_catalog.invalidate_cache()
    audiobook_app._invalidate_voices_cache()


@pytest.fixture
def client():
    audiobook_app.app.config["TESTING"] = True
    with audiobook_app.app.test_client() as c:
        yield c


# --- catalogo --------------------------------------------------------------------

def test_catalogo_batch_stesse_voci_con_id_batch(configurato):
    fast = voxcpm_catalog.get_voices()["it"]
    batch = voxcpm_catalog.get_voices(batch=True)["it"]
    assert [e["name"] for e in batch] == [e["name"] for e in fast]
    (st,) = [e for e in batch if e["id"] == BATCH]
    assert st["model_key"] == voxcpm_catalog.BATCH_MODEL_ID
    assert st["model_label"] == voxcpm_catalog.BATCH_MODEL_LABEL == "ABM TTS (batch)"
    assert st["engine"] == "voxcpm"
    # Campione e clip si chiedono con l'id batch: il server lo risolve al fast.
    assert st["sample_url"] == "/api/voice_sample?voice=voxcpm%3Abatch%3Av2%3Ait-IT%2FStefano"
    assert all(d["url"].startswith("/api/voice_demo?voice=voxcpm%3Abatch%3Av2%3A")
               for d in st["demos"])
    assert all(e["id"].startswith("voxcpm:v2:") for e in fast)


def test_ascolto_con_l_id_batch_e_quello_del_fast(configurato, client):
    a = client.get("/api/voice_sample?voice=" + BATCH)
    b = client.get("/api/voice_sample?voice=" + FAST)
    assert a.status_code == b.status_code
    if b.status_code == 200:
        assert a.data == b.data


# --- stato del modello -----------------------------------------------------------

def test_stato_batch_su_voxcpm(configurato):
    st = tts_engines.batch_model_state()
    assert st == {"available": True, "model_label": "ABM TTS (batch)",
                  "rate_eur_per_mchar": 11.0, "min_price_eur": 0.5,
                  "prefix": "voxcpm:batch:v2:", "clones": True}


def test_stato_batch_su_pocket(configurato, monkeypatch):
    monkeypatch.setenv("ABM_BATCH_ENGINE", "pocket")
    st = tts_engines.batch_model_state()
    assert st["prefix"] == "pocket:v1:" and st["clones"] is False


def test_api_voices_offre_le_voci_batch_di_voxcpm(configurato, client):
    data = client.get("/api/voices").get_json()
    assert data["_pocket"]["available"] is True
    assert data["_pocket"]["prefix"] == "voxcpm:batch:v2:" and data["_pocket"]["clones"] is True
    ids = {v["id"] for v in data["it"]["voices"]}
    assert BATCH in ids and FAST in ids
    assert not any(i.startswith("pocket:") for i in ids)


def test_api_voices_senza_batch_niente_voci_batch(configurato, client, monkeypatch):
    import storage_backend
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: False)
    audiobook_app._invalidate_voices_cache()
    data = client.get("/api/voices").get_json()
    ids = {v["id"] for v in data["it"]["voices"]}
    assert FAST in ids and not any(i.startswith("voxcpm:batch:") for i in ids)


# --- consegna stimata --------------------------------------------------------------

def test_consegna_senza_storico_non_promette_orari(configurato):
    d = voxcpm_tts.estimate_batch_delivery()
    assert d == {"batch": True, "eta_s": None, "max_s": int(voxcpm_tts.batch_timeout_s())}


def test_consegna_dalla_durata_tipica_e_dai_turni(configurato, monkeypatch):
    for i, s in enumerate((500, 600, 700)):
        voxcpm_batch_queue.record_done(f"j{i}", 1000.0, 1000.0 + s, 10, 10)
    assert voxcpm_tts.estimate_batch_delivery()["eta_s"] == 600
    # Coda piena per due giri: il libro aspetta due batch tipici prima del suo.
    monkeypatch.setattr(voxcpm_batch_queue, "stats",
                        lambda: {"max": 8, "active": 8, "waiting": 8})
    assert voxcpm_tts.estimate_batch_delivery()["eta_s"] == 1800


class _Cap:
    def __init__(self, index, text):
        self.index = index
        self.text = text
        self.char_count = len(text)
        self.word_count = max(1, len(text.split()))


class _Info:
    language = "it"

    def __init__(self, capitoli):
        self.chapters = capitoli


def test_stima_combinata_del_batch(configurato, client):
    jid = "job-batch-ui"
    with audiobook_app._jobs_lock:
        audiobook_app.jobs[jid] = {"info": _Info([_Cap(0, "a" * 250_000)]),
                                   "client_id": "cid-batch-ui", "status": "analyzed"}
    try:
        client.set_cookie(audiobook_app._CLIENT_COOKIE_NAME, "cid-batch-ui")
        d = client.post("/api/combined_estimate",
                        json={"job_id": jid, "voice_id": BATCH, "ai_opt_enabled": False}).get_json()
    finally:
        with audiobook_app._jobs_lock:
            audiobook_app.jobs.pop(jid, None)
    # 250.000 caratteri a 11 EUR/Mchar; mai gratuito.
    assert d["voxcpm_eur"] == 2.75 and d["total_eur"] == 2.75 and d["is_free"] is False
    b = d["voxcpm_breakdown"]
    assert b["model_label"] == "ABM TTS (batch)"
    assert b["delivery"]["batch"] is True and b["delivery"]["eta_s"] is None


# --- invito al batch dalla card del Fast ------------------------------------------

CLONE = "voxcpm:mine:" + "0" * 32


def test_voce_batch_equivalente_su_voxcpm(configurato):
    assert tts_engines.batch_voice_for(FAST) == BATCH
    assert tts_engines.batch_voice_for(CLONE) == "voxcpm:batch:mine:" + "0" * 32
    # Gia' batch, o non VoxCPM: niente da proporre.
    assert tts_engines.batch_voice_for(BATCH) is None
    assert tts_engines.batch_voice_for("gemini:flash31:Puck") is None
    assert tts_engines.batch_voice_for("") is None


def test_voce_batch_equivalente_su_pocket(configurato, monkeypatch):
    monkeypatch.setattr(tts_engines, "batch_model_state", lambda: {
        "available": True, "prefix": "pocket:v1:", "clones": False})
    assert tts_engines.batch_voice_for(FAST) == "pocket:v1:it-IT/Stefano"
    # Pocket non legge le voci campionate.
    assert tts_engines.batch_voice_for(CLONE) is None


def test_voce_batch_equivalente_senza_batch(configurato, monkeypatch):
    import storage_backend
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: False)
    monkeypatch.setenv("ABM_BATCH_ENGINE", "voxcpm")
    assert tts_engines.batch_voice_for(FAST) is None


def test_voce_fast_dietro_una_voce_batch(configurato, monkeypatch):
    assert tts_engines.fast_voice_for(BATCH) == FAST
    assert tts_engines.fast_voice_for("voxcpm:batch:mine:" + "0" * 32) == CLONE
    assert tts_engines.fast_voice_for("pocket:v1:it-IT/Stefano") == FAST
    for altra in (FAST, CLONE, "gemini:flash31:Puck", "fish:s3pro:it-IT/Stefano", "", None):
        assert tts_engines.fast_voice_for(altra) is None
    # Fast spento: niente a cui tornare.
    monkeypatch.setattr(voxcpm_tts, "is_available", lambda: False)
    assert tts_engines.fast_voice_for(BATCH) is None


def _stima(client, monkeypatch, voce, testo="a" * 250_000):
    jid = "job-batch-alt"
    monkeypatch.setitem(audiobook_app.jobs, jid, {
        "info": _Info([_Cap(0, testo)]), "client_id": "cid-batch-alt", "status": "analyzed"})
    client.set_cookie(audiobook_app._CLIENT_COOKIE_NAME, "cid-batch-alt")
    return client.post("/api/combined_estimate",
                       json={"job_id": jid, "voice_id": voce, "ai_opt_enabled": False}).get_json()


def test_stima_fast_porta_il_dovuto_del_batch(configurato, client, monkeypatch):
    monkeypatch.setenv("ABM_VOXCPM_RATE_EUR_PER_MCHAR", "20")
    d = _stima(client, monkeypatch, FAST)
    # Fast: 250.000 car. a 20 EUR/Mchar; batch: a 11 EUR/Mchar, mai gratuito.
    assert d["total_eur"] == 5.0
    assert d["voxcpm_breakdown"]["batch_alt_eur"] == 2.75


def test_stima_fast_batch_piu_caro_resta_un_dato(configurato, client, monkeypatch):
    # Fast a 4 EUR/Mchar: il batch costa di piu'; il campo c'e', la UI non invita.
    d = _stima(client, monkeypatch, FAST)
    assert d["voxcpm_breakdown"]["batch_alt_eur"] == 2.75
    assert d["voxcpm_breakdown"]["batch_alt_eur"] > d["total_eur"]


def test_stima_batch_porta_il_dovuto_del_fast(configurato, client, monkeypatch):
    monkeypatch.setenv("ABM_VOXCPM_RATE_EUR_PER_MCHAR", "20")
    d = _stima(client, monkeypatch, BATCH)
    assert d["total_eur"] == 2.75 and d["voxcpm_breakdown"]["fast_alt_eur"] == 5.0
    assert "fast_alt_eur" not in _stima(client, monkeypatch, FAST)["voxcpm_breakdown"]


def test_stima_batch_di_pochi_capitoli_dice_che_il_fast_e_gratis(configurato, client, monkeypatch):
    # Sotto la soglia gratuita il fast non si paga e il batch si': la card
    # riporta ad ABM TTS invece di far pagare la variante economica.
    d = _stima(client, monkeypatch, BATCH, testo="a" * 5_000)
    assert d["total_eur"] > 0 and d["voxcpm_breakdown"]["fast_alt_eur"] == 0


def test_stima_batch_e_fast_senza_batch_non_portano_alternativa(configurato, client, monkeypatch):
    assert "batch_alt_eur" not in _stima(client, monkeypatch, BATCH)["voxcpm_breakdown"]
    import storage_backend
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: False)
    audiobook_app._invalidate_voices_cache()
    assert "batch_alt_eur" not in _stima(client, monkeypatch, FAST)["voxcpm_breakdown"]
