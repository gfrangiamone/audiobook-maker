from datetime import datetime
from unittest.mock import patch

import importlib
import os
import sys
import threading
import time

import pytest

# Nessun servizio vero dai test: il profilo di sviluppo esporta SMTP, chiavi
# LLM/TypeSafe/Gemini e PayPal live reali. I fixture arrivavano a `_send_email`
# (21/10/2026: tentativi verso u@x.it fino al limite giornaliero della casella)
# e la suite con rete bloccata ha visto chiamate a DeepSeek e a TypeSafe
# (22/10/2026), queste ultime da un fixture di modulo che gira prima delle
# delenv autouse. Tolte prima degli import di progetto (payment legge PayPal
# all'import) e della fotografia qui sotto, cosi' ne' l'import ne' i reload di
# `fresh_app` le rivedono. Chi prova un client imposta le sue chiavi finte.
LIVE_SERVICE_ENV = (
    "ABM_SMTP_HOST", "ABM_SMTP_USER", "ABM_SMTP_PASS", "ABM_SMTP_FROM",
    "ABM_SMTP_PORT", "ABM_ADMIN_EMAIL",
    "ABM_LLM_API_KEY", "ABM_TRANSLATE_API_KEY", "ABM_OPENROUTER_API_KEY",
    "ABM_TYPESAFE_API_KEY", "ABM_GEMINI_API_KEY", "ABM_GOOGLE_CREDENTIALS_FILE",
    "ABM_GCP_PROJECT_ID", "ABM_FCM_CREDENTIALS_FILE", "ABM_PAYPAL_CLIENT_ID",
    "ABM_PAYPAL_SECRET", "ABM_PAYPAL_MODE", "ABM_RUNPOD_KEY", "ABM_VOXCPM_API_KEY",
    "ABM_VOXCPM_ENDPOINT_ID", "ABM_S3_ENDPOINT", "ABM_S3_ACCESS_KEY",
    "ABM_S3_SECRET_KEY", "ABM_SPEECHIFY_API_KEY", "ABM_CF_API_TOKEN",
    "ABM_CF_ACCOUNT_ID",
)
for _k in LIVE_SERVICE_ENV:
    os.environ.pop(_k, None)
# Simba 3.5 compare solo con una tariffa di listino (default 0 = motore
# nascosto): i test che accendono la chiave finta trovano il motore offerto.
# Chi prova la tariffa spenta la toglie da se'.
os.environ["ABM_SIMBA35_RATE_EUR_PER_MCHAR"] = "20"
os.environ.pop("ABM_SIMBA35_COST_USD_PER_MCHAR", None)
# Il controllo periodico delle voci edge fuori elenco sintetizza dalla rete:
# nei test non parte (chi prova il default lo toglie da se').
os.environ["ABM_EDGE_UNLISTED_PROBE_HOURS"] = "0"
# I libri dei test si leggono nel processo dei test: un processo a parte per
# ognuno costa un secondo e non vede i parser sostituiti. Lo prova
# test_book_guard.
os.environ["ABM_BOOK_ISOLATION"] = "0"

import cleanup  # noqa: E402  (dopo la pulizia dell'env, come sopra)
import routes_admin_logs  # noqa: E402  (dopo la pulizia: payment legge l'env all'import)

# L'import dell'app avvia il ciclo di pulizia vero, e ogni `fresh_app` un altro:
# decine di thread che ogni 60 s passano su token e job finti del test in corso.
# A PC carico ne toglievano uno prima della verifica (23/12/2026,
# test_token_orphan_cold_purge). Chi prova il ciclo chiama `_cleanup_loop()`.
cleanup._cleanup_supervisor = lambda: None

# M6: ambiente della sessione PRIMA di ogni test. `fresh_app` lo rimette al
# momento del reload di ripristino, cosi' i moduli tornano ai default anche se
# un'altra fixture ha ancora le sue env attive.
_ENV_AT_START = dict(os.environ)

# Test che dipendono da risorse NON tracciate da git (il catalogo voci VoxCPM
# in `voxcpm2/`, 578 MB di wav; il wrapper PowerShell del banco di prova):
# in locale girano, nel gate CI (`deploy.yml`, O2) vengono saltati con la
# ragione esplicita invece di fallire. "*" = tutto il file.
_LOCAL_ASSET_TESTS = {
    "test_voice_clone_replica.py": {"*"},
    "test_voxcpm_runpod.py": {"test_il_capitolo_inoltra_gli_avanzamenti", "test_l_interruttore_spegne_l_inoltro"},
    "test_admin_voice_xss.py": {"test_voice_id_regex_accepts_every_voxcpm_catalog_id"},
    "test_audio_generation_tags.py": {"test_tags_voce_voxcpm_non_scambia_lid_per_la_lingua"},
    "test_free_quota_generate_enforcement.py": {"test_voxcpm_libro_oltre_cap_gratuito_richiede_pagamento"},
    "test_cf_tts_bench.py": {"test_wrapper_eseguito_davvero_non_inietta_langs"},
}


def _voxcpm_catalog_present():
    try:
        import os
        import voxcpm_catalog
        return os.path.exists(os.path.join(voxcpm_catalog.catalog_dir(), "voices.json"))
    except Exception:      # noqa: BLE001
        return False


def pytest_collection_modifyitems(config, items):
    if _voxcpm_catalog_present():
        return
    skip = pytest.mark.skip(reason="risorsa locale non tracciata assente (catalogo VoxCPM voxcpm2/ o wrapper PowerShell)")
    for item in items:
        names = _LOCAL_ASSET_TESTS.get(item.fspath.basename)
        if names and ("*" in names or item.originalname in names or item.name.split("[")[0] in names):
            item.add_marker(skip)


def _reload_chain(leaves=()):
    """Ordine fisso: prima le foglie chieste, poi generation_engine, poi
    audiobook_app (che riconfigura blueprint ed engine e rilega jobs). Un
    reload di una foglia o dell'engine SENZA l'app lasciava l'engine con lo
    stato di configure() azzerato: il 404 "job not found" che compariva
    solo nella suite completa."""
    for name in leaves:
        importlib.reload(importlib.import_module(name))
    import generation_engine
    importlib.reload(generation_engine)
    import audiobook_app
    importlib.reload(audiobook_app)
    return audiobook_app


@pytest.fixture
def fresh_app():
    """`fresh_app(env={...}, leaves=(...))` ricarica i moduli con le env date
    (valore None = variabile tolta) e ritorna il modulo `audiobook_app`.

    A fine test ricarica di nuovo con l'ambiente di inizio sessione: i test
    successivi trovano i default, non la ABM_DATA_DIR del tmp_path di un
    altro test. E' l'unico posto dove si fa `importlib.reload` dell'app o
    dell'engine (test_m6_test_hygiene)."""
    mp = pytest.MonkeyPatch()
    used = {"leaves": None}

    def _go(env=None, leaves=()):
        for k, v in (env or {}).items():
            if v is None:
                mp.delenv(k, raising=False)
            else:
                mp.setenv(k, str(v))
        used["leaves"] = tuple(leaves)
        return _reload_chain(used["leaves"])

    yield _go
    mp.undo()
    if used["leaves"] is not None:
        current = dict(os.environ)
        os.environ.clear()
        os.environ.update(_ENV_AT_START)
        try:
            _reload_chain(used["leaves"])
        finally:
            os.environ.clear()
            os.environ.update(current)


@pytest.fixture(autouse=True)
def _reset_log_sessions_cache():
    """Sessioni di /admin/log-activity in cache per (mese, cartella, firma):
    i test che sostituiscono _parse_log_sessions o scrivono log diversi non
    devono vedere il risultato di un test precedente."""
    app = sys.modules.get("audiobook_app")
    if app is not None:
        routes_admin_logs._LOG_SESSIONS_CACHE.clear()
    yield


@pytest.fixture(autouse=True)
def _no_live_typesafe(monkeypatch):
    """Nessuna chiamata reale ai giudizi tipizzati: con ABM_TYPESAFE_API_KEY
    nella shell di sviluppo, `semantic_judge.ask` interrogava il servizio vero
    e il verdetto live scavalcava il client LLM finto dei test. Chi prova il
    motore tipizzato imposta la sua chiave finta e stubba il client."""
    monkeypatch.delenv("ABM_TYPESAFE_API_KEY", raising=False)


@pytest.fixture(autouse=True)
def _no_live_denoise(monkeypatch):
    """Nessun ZipEnhancer vero: i campioni dei test sono byte finti, e il
    processo figlio caricherebbe torch a ogni demo. Chi prova la pulizia
    rimette la variabile e sostituisce `voice_denoise.clean`."""
    monkeypatch.setenv("ABM_VOICE_CLONE_DENOISE", "0")


@pytest.fixture(autouse=True)
def _no_live_prefix_cut(monkeypatch):
    """Nessun whisper vero per tagliare i campioni VoxCPM: `clone_block` li
    manda interi, come prima del 18/11/2026. Chi prova il taglio rimette la
    variabile e sostituisce `voice_clone_audio.short_prefix`."""
    monkeypatch.setenv("ABM_VOXCPM_PREFIX_TARGET_SEC", "0")


@pytest.fixture(autouse=True)
def _no_edge_alert(monkeypatch):
    """Nessuna allerta edge-tts dai test che simulano errori a raffica: il
    notifier registrato da `audiobook_app` scriverebbe nell'activity log da un
    thread mentre gira un altro test. `test_edge_health` la riaccende."""
    monkeypatch.setenv("ABM_EDGE_ALERT", "0")


@pytest.fixture(autouse=True)
def _no_fish_free_alert(monkeypatch):
    """Il thread avviato da `audiobook_app` leggerebbe il resoconto vero con le
    chiavi finte degli altri test. `test_fish_free_watch` chiama `tick`."""
    monkeypatch.setenv("ABM_FISH_FREE_ALERT", "0")


@pytest.fixture(autouse=True)
def _no_free_intro(monkeypatch):
    """Nessun inserto dei libri gratuiti: i test che montano un libro edge
    chiamerebbero edge-tts vero e scriverebbero nella cartella dati.
    test_free_intro.py lo riaccende."""
    monkeypatch.setenv("ABM_FREE_INTRO_ENABLE", "0")


@pytest.fixture(autouse=True)
def _no_book_outro(monkeypatch):
    """Nessuna frase di chiusura: aggiungerebbe blocchi ai piani finti dei
    test di generazione. test_book_outro.py la riaccende."""
    monkeypatch.setenv("ABM_BOOK_OUTRO_ENABLE", "0")


@pytest.fixture(autouse=True)
def _no_gemini_silence_check(monkeypatch):
    """I trasporti finti rispondono con PCM di zeri: muto per definizione.
    Lo scarto dell'audio muto e' spento qui e riacceso da chi lo prova
    (test_gemini_silence_check.py)."""
    monkeypatch.setenv("ABM_GEMINI_SILENCE_MAX_GAP_SEC", "0")


_REAL_SLEEP = time.sleep


class _TestThreadSleeps(list):
    """Attese chieste dal thread del test (fixture `sleeps`)."""

    stop = None                     # (n, eccezione): sollevata alla n-esima attesa

    def stop_after(self, n, exc):
        """Ferma un ciclo senza fine (supervisori, cleanup) alla n-esima attesa."""
        self.stop = (n, exc)


@pytest.fixture
def sleeps(monkeypatch):
    """`time.sleep` finto per il solo thread del test, che ne registra le attese.

    `<modulo>.time` e' il modulo `time` di tutto il processo, e l'import
    dell'app avvia supervisori che dormono 30 s (campionatore di carico,
    cleanup, sonda Cloudflare). Un sostituto globale li fa girare a vuoto e le
    loro attese finiscono nella lista del test a seconda dello scheduling: il
    26/10/2026 422 attese da 30 s in test_a_cloudflare_429_still_counts_at_once.
    Gli altri thread dormono davvero.
    """
    calls, mine = _TestThreadSleeps(), threading.get_ident()

    def _sleep(sec):
        if threading.get_ident() != mine:
            return _REAL_SLEEP(sec)
        calls.append(sec)
        if calls.stop and len(calls) >= calls.stop[0]:
            raise calls.stop[1]

    monkeypatch.setattr(time, "sleep", _sleep)
    return calls


@pytest.fixture
def reset_backend_cache():
    """Reset cache backend Gemini tra test (module-level state)."""
    import gemini_tts as gt
    gt._BACKEND = {}
    gt._available = None
    gt._clients_by_location = {}
    yield
    gt._BACKEND = {}
    gt._available = None
    gt._clients_by_location = {}


def _recent_months(n):
    """Mese corrente e i precedenti: /admin/log-activity apre su `now()`."""
    y, m = datetime.now().year, datetime.now().month
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out


@pytest.fixture(scope="session")
def admin_log_page(tmp_path_factory):
    """HTML di /admin/log-activity, reso una sola volta su una SCRIPT_DIR finta.

    La vista costruisce una card per ogni sessione del mese corrente: sul
    checkout di sviluppo, dove finiscono copie dei log di produzione (14 MB,
    17k sessioni), ogni render costa decine di secondi. I test guardano solo
    il markup e il JS della pagina, quindi bastano tre log minuscoli.
    """
    import audiobook_app

    d = tmp_path_factory.mktemp("adminlogs")
    for i, m in enumerate(_recent_months(3)):
        line = (f'j1 # {m}-01 10:00:00 # "a.epub" # COMPLETE # cidA # 1.1.1.1'
                ' # it-IT-DiegoNeural # it # web\n')
        (d / f"activity_{m}.log").write_text(line if i == 0 else "", encoding="utf-8")
    with patch.object(audiobook_app, "SCRIPT_DIR", d), \
         patch.object(audiobook_app, "ADMIN_TOKEN", "tok-test"), \
         patch("audiobook_app._admin_auth_ok", return_value=True):
        r = audiobook_app.app.test_client().get("/admin/log-activity")
    assert r.status_code == 200
    return r.get_data(as_text=True)
