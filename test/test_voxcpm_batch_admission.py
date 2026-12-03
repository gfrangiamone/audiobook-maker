"""Modello «ABM TTS (batch)» su VoxCPM, fase 2: trasporto scelto dalla voce,
coda di ammissione fra i batch attivi dell'endpoint, ripresa dopo un riavvio,
annullamento in coda e tetto globale delle generazioni.

`synthesize_batch` e' sostituito da doppi; la coda (`voxcpm_batch_queue`) e'
quella vera, con lo stato azzerato a ogni test.
"""
import json
import os
import threading
import time

import pytest

import audiobook_app
import generation_engine
import recovery
import storage_backend
import voxcpm_batch_queue as q
import voxcpm_catalog
import voxcpm_tts

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "voxcpm_catalog")
VOCE_BATCH = "voxcpm:batch:v2:it-IT/Stefano"
VOCE_FAST = "voxcpm:v2:it-IT/Stefano"
PIANO = [{"text": "a", "chapter_index": 0}, {"text": "b", "chapter_index": 1}]


@pytest.fixture(autouse=True)
def ambiente(monkeypatch, tmp_path):
    monkeypatch.setenv("ABM_VOXCPM_CATALOG_DIR", FIXTURE)
    monkeypatch.setenv("ABM_DATA_DIR", str(tmp_path / "dati"))
    monkeypatch.setenv("ABM_VOXCPM_BATCH_CHARS", "0")
    monkeypatch.setenv("ABM_VOXCPM_JOBS", "1")
    monkeypatch.delenv("ABM_VOXCPM_TRANSPORT", raising=False)
    voxcpm_catalog.invalidate_cache()
    with q._cond:
        q._attivi.clear()
        q._attesa.clear()
    yield
    with q._cond:
        q._attivi.clear()
        q._attesa.clear()


# --- trasporto ----------------------------------------------------------------

@pytest.mark.parametrize("base", ["https://audiobook-maker.com", "http://localhost:5601"])
def test_la_voce_batch_va_in_batch_anche_in_produzione(monkeypatch, base):
    monkeypatch.setenv("ABM_BASE_URL", base)
    assert voxcpm_tts.transport(VOCE_BATCH) == "batch"
    assert voxcpm_tts.transport("voxcpm:batch:mine:" + "a" * 32) == "batch"
    assert voxcpm_tts.transport(VOCE_FAST) == "run"
    assert voxcpm_tts.transport() == "run"


def test_in_produzione_l_env_non_manda_in_batch_le_voci_fast(monkeypatch):
    monkeypatch.setenv("ABM_BASE_URL", "https://audiobook-maker.com")
    monkeypatch.setenv("ABM_VOXCPM_TRANSPORT", "batch")
    assert voxcpm_tts.transport(VOCE_FAST) == "run"
    assert voxcpm_tts.transport(VOCE_BATCH) == "batch"


# --- coda di ammissione ---------------------------------------------------------

def _in_thread(fn):
    out = {}

    def corri():
        try:
            out["v"] = fn()
        except BaseException as e:      # noqa: BLE001 - riportata al test
            out["e"] = e
    t = threading.Thread(target=corri, daemon=True)
    t.start()
    return t, out


def _aspetta(cond, secondi=5.0):
    fine = time.time() + secondi
    while time.time() < fine:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_il_tetto_si_legge_dall_ambiente(monkeypatch):
    monkeypatch.delenv("ABM_VOXCPM_BATCH_MAX_ACTIVE", raising=False)
    assert q.max_active() == 8
    monkeypatch.setenv("ABM_VOXCPM_BATCH_MAX_ACTIVE", "0")
    assert q.max_active() == 1


def test_sotto_il_tetto_si_entra_subito_e_release_e_idempotente(monkeypatch):
    monkeypatch.setenv("ABM_VOXCPM_BATCH_MAX_ACTIVE", "2")
    a = q.acquire("A", 1.0)
    b = q.acquire("B", 2.0)
    assert q.stats() == {"max": 2, "active": 2, "waiting": 0}
    a.release()
    a.release()
    assert q.stats()["active"] == 1
    b.release()


def test_la_coda_serve_in_ordine_di_arrivo_non_di_richiesta(monkeypatch):
    """Dopo un riavvio i libri tornano in fila col loro `queued_at`, in
    qualunque ordine il recovery li rilanci."""
    monkeypatch.setenv("ABM_VOXCPM_BATCH_MAX_ACTIVE", "1")
    tiene = q.acquire("X", 0.0)
    serviti, posizioni = [], {}

    def entra(jid, quando):
        p = q.acquire(jid, quando, tick=0.01,
                      on_wait=lambda pos, att, tetto: posizioni.setdefault(jid, []).append(pos))
        serviti.append(jid)
        p.release()

    t2, _ = _in_thread(lambda: entra("tardi", 200.0))
    assert _aspetta(lambda: q.stats()["waiting"] == 1)
    t1, _ = _in_thread(lambda: entra("presto", 100.0))
    assert _aspetta(lambda: q.stats()["waiting"] == 2)
    assert _aspetta(lambda: posizioni.get("tardi", [])[-1:] == [2])
    assert posizioni["presto"] == [1]
    tiene.release()
    t1.join(5)
    t2.join(5)
    assert serviti == ["presto", "tardi"]


def test_un_batch_ripreso_entra_anche_oltre_il_tetto(monkeypatch):
    monkeypatch.setenv("ABM_VOXCPM_BATCH_MAX_ACTIVE", "1")
    a = q.acquire("A", 1.0)
    r = q.acquire("R", 2.0, resumed=True)
    assert q.stats()["active"] == 2
    a.release()
    r.release()


def test_annullare_in_coda_libera_il_posto_in_fila(monkeypatch):
    monkeypatch.setenv("ABM_VOXCPM_BATCH_MAX_ACTIVE", "1")
    tiene = q.acquire("X", 0.0)
    stop = threading.Event()
    t, out = _in_thread(lambda: q.acquire("C", 1.0, cancelled=stop.is_set, tick=0.01))
    assert _aspetta(lambda: q.stats()["waiting"] == 1)
    stop.set()
    t.join(5)
    assert isinstance(out.get("e"), q.Annullato)
    assert q.stats() == {"max": 1, "active": 1, "waiting": 0}
    tiene.release()


# --- durata dei batch -------------------------------------------------------------

def test_la_durata_tipica_e_la_mediana_degli_ultimi_batch():
    assert q.typical_duration_s() is None
    for i, sec in enumerate([3600, 100, 7200]):
        q.record_done(f"j{i}", 1000.0, 1000.0 + sec, 4, 4)
    q.record_done("negativo", 2000.0, 1000.0, 1, 1)        # ignorato
    assert q.typical_duration_s() == 3600.0
    for i in range(q._KEEP + 5):
        q.record_done(f"k{i}", 0.0, 60.0, 1, 1)
    assert q.typical_duration_s() == 60.0


# --- dentro la pre-sintesi del libro -----------------------------------------------

class FintoBatch:
    """Al posto di `synthesize_batch`: consegna tutto, annota gli argomenti."""

    def __init__(self, prima=None):
        self.kw = None
        self.prima = prima

    def __call__(self, items, voice_id, **kw):
        self.kw = kw
        if self.prima is not None:
            self.prima()
        if not kw.get("batch_id"):
            kw["on_batch_id"]("b-nuovo")
        kw["on_counts"](0, len(items))
        esiti = []
        for it in items:
            with open(it["dest"], "wb") as f:
                f.write(b"\x01\x01")
            st = voxcpm_tts._stats_vuote()
            st.update(jobs=1, sample_rate=48000, bytes=2, chunk_samples=[1])
            esiti.append(st)
        return esiti, []


def _pre_pass(tmp_path, job, voce=VOCE_BATCH, cancelled=None):
    return generation_engine._voxcpm_pre_pass(PIANO, voce, "+0%", tmp_path, "job-b",
                                              set(), cancelled=cancelled, job=job)


def test_la_voce_batch_fa_coda_batch_e_azzera_i_campi(tmp_path, monkeypatch):
    monkeypatch.setenv("ABM_BASE_URL", "https://audiobook-maker.com")
    salvati = []
    monkeypatch.setattr(generation_engine.pending_jobs, "patch",
                        lambda jid, campi: salvati.append(dict(campi)))
    visto = {}
    batch = FintoBatch(prima=lambda: visto.update(stats=q.stats(), bq=dict(job["book_queue"])
                                                  if job.get("book_queue") else None))
    monkeypatch.setattr(voxcpm_tts, "synthesize_batch", batch)
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter",
                        lambda *a, **k: pytest.fail("niente /run: il batch ha consegnato"))
    job = {}
    esiti = _pre_pass(tmp_path, job)
    assert set(esiti) == {0, 1}
    assert visto["stats"]["active"] == 1                     # posto preso durante il batch
    assert batch.kw["batch_id"] is None and batch.kw["started_at"] is None
    assert any(s.get("voxcpm_batch_queued_at") for s in salvati)
    assert any(s.get("voxcpm_batch_id") == "b-nuovo" and s.get("voxcpm_batch_created_at")
               for s in salvati)
    assert salvati[-1] == {"voxcpm_batch_id": None, "voxcpm_batch_queued_at": None,
                           "voxcpm_batch_created_at": None}
    assert q.stats()["active"] == 0                          # posto restituito
    assert job["voxcpm_transport"] == "batch"
    assert job["voxcpm_batch_seconds"] >= 0 and job["voxcpm_batch_queue_seconds"] >= 0
    assert job["book_queue"]["state"] == "active"
    assert job["book_queue"]["total"] == 2
    with open(q._file(), encoding="utf-8") as f:
        assert [r["job_id"] for r in json.load(f)["batches"]] == ["job-b"]


def test_la_barra_avanza_durante_il_batch_e_non_arretra(tmp_path, monkeypatch):
    """Il batch non pubblica avanzamenti per chunk: la barra si muove con le
    richieste chiuse su RunPod, non cala se una lettura ne conta meno, e alla
    consegna prende il peso pieno dei capitoli (collaudo locale 03/12/2026:
    «18 parti su 31 pronte» con la barra a 0%)."""
    monkeypatch.setattr(generation_engine.pending_jobs, "patch", lambda *a: None)
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter",
                        lambda *a, **k: pytest.fail("niente /run: il batch ha consegnato"))
    job = {}
    viste = []

    class ConConti(FintoBatch):
        def __call__(self, items, voice_id, **kw):
            for finiti in (1, 1, 2):
                kw["on_counts"](finiti, len(items))
                viste.append((job["progress_current"], job["progress_message"]))
            return super().__call__(items, voice_id, **kw)  # rilegge 0 finite

    monkeypatch.setattr(voxcpm_tts, "synthesize_batch", ConConti())
    generation_engine._voxcpm_pre_pass(PIANO, VOCE_BATCH, "+0%", tmp_path, "job-b",
                                       set(), job=job, peso_barra=9)
    # Due frasi a peso 9: mezza richiesta chiusa vale 9 * 0,9 punti, tutte 16,2.
    msg = generation_engine.BOOK_QUEUED_MSG
    assert viste == [(10, msg), (10, msg), (18, msg)]
    assert job["progress_current"] == 2 + 18                  # consegna: peso pieno


def test_durante_il_batch_i_caratteri_fatti_si_stimano_e_poi_spariscono(tmp_path, monkeypatch):
    """Fino alla raccolta `voxcpm_actual` e' vuoto: la riga in corso
    dell'audit legge la stima delle richieste chiuse, che a batch chiuso
    lascia il posto alle misure vere (collaudo locale 03/12/2026)."""
    monkeypatch.setattr(generation_engine.pending_jobs, "patch", lambda *a: None)
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter",
                        lambda *a, **k: pytest.fail("niente /run: il batch ha consegnato"))
    piano = [{"text": "abcd", "chapter_index": 0}, {"text": "efghij", "chapter_index": 1}]
    job = {}
    viste = []

    class ConConti(FintoBatch):
        def __call__(self, items, voice_id, **kw):
            for finiti in (1, 2):
                kw["on_counts"](finiti, len(items))
                viste.append(job["voxcpm_batch_live"]["chars"])
            return super().__call__(items, voice_id, **kw)  # rilegge 0 finite

    monkeypatch.setattr(voxcpm_tts, "synthesize_batch", ConConti())
    generation_engine._voxcpm_pre_pass(piano, VOCE_BATCH, "+0%", tmp_path, "job-b",
                                       set(), job=job)
    assert viste == [5, 10]                     # meta' di 10 caratteri, poi tutti
    assert "voxcpm_batch_live" not in job


def test_la_voce_fast_resta_su_run(tmp_path, monkeypatch):
    monkeypatch.setenv("ABM_BASE_URL", "https://audiobook-maker.com")
    monkeypatch.setattr(voxcpm_tts, "synthesize_batch",
                        lambda *a, **k: pytest.fail("la voce fast non va in batch"))
    chiamate = []

    def run(chunks, voice_id, dest, **kw):
        chiamate.append(kw["key"])
        with open(dest, "wb") as f:
            f.write(b"\x01\x01")
        st = voxcpm_tts._stats_vuote()
        st.update(jobs=1, sample_rate=48000, bytes=2)
        return st
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", run)
    job = {"voxcpm_transport": "batch", "voxcpm_batch_seconds": 9}
    _pre_pass(tmp_path, job, voce=VOCE_FAST)
    assert len(chiamate) == 2
    assert job["voxcpm_transport"] == "run" and "voxcpm_batch_seconds" not in job


def test_dopo_un_riavvio_il_batch_si_riprende_senza_coda(tmp_path, monkeypatch):
    monkeypatch.setenv("ABM_VOXCPM_BATCH_MAX_ACTIVE", "1")
    monkeypatch.setattr(generation_engine.pending_jobs, "patch", lambda *a: None)
    altro = q.acquire("altro", 0.0)                         # tetto pieno
    batch = FintoBatch()
    monkeypatch.setattr(voxcpm_tts, "synthesize_batch", batch)
    job = {"voxcpm_batch_id": "b-vecchio", "voxcpm_batch_queued_at": 100.0,
           "voxcpm_batch_created_at": 200.0}
    _pre_pass(tmp_path, job)
    assert batch.kw["batch_id"] == "b-vecchio" and batch.kw["started_at"] == 200.0
    assert job["voxcpm_batch_queue_seconds"] == 100
    assert job["voxcpm_batch_id"] is None
    altro.release()


def test_in_coda_il_libro_mostra_la_posizione_e_si_puo_annullare(tmp_path, monkeypatch):
    monkeypatch.setenv("ABM_VOXCPM_BATCH_MAX_ACTIVE", "1")
    monkeypatch.setattr(generation_engine.pending_jobs, "patch", lambda *a: None)
    monkeypatch.setattr(q, "_TICK_S", 0.01)
    monkeypatch.setattr(voxcpm_tts, "synthesize_batch",
                        lambda *a, **k: pytest.fail("annullato in coda: niente batch"))
    q.record_done("prima", 0.0, 3600.0, 1, 1)
    tiene = q.acquire("altro", 0.0)
    job, stop = {}, threading.Event()
    t, out = _in_thread(lambda: _pre_pass(tmp_path, job, cancelled=stop.is_set))
    assert _aspetta(lambda: (job.get("book_queue") or {}).get("state") == "queued")
    assert job["book_queue"]["position"] == 1
    assert job["book_queue"]["wait_s"] == 3600 and job["book_queue"]["eta_s"] == 7200
    assert job["progress_message"] == generation_engine.BOOK_QUEUED_MSG
    assert generation_engine.waiting_in_book_queue(job)
    stop.set()
    t.join(5)
    assert isinstance(out.get("e"), generation_engine._CancelledError)
    assert job["voxcpm_batch_queued_at"] is None
    tiene.release()


def test_annullare_durante_il_batch_restituisce_il_posto(tmp_path, monkeypatch):
    monkeypatch.setattr(generation_engine.pending_jobs, "patch", lambda *a: None)

    def annullato(*a, **k):
        k["on_batch_id"]("b1")
        raise voxcpm_tts.VoxcpmAnnullato("batch annullato", "b1")
    monkeypatch.setattr(voxcpm_tts, "synthesize_batch", annullato)
    job = {}
    with pytest.raises(generation_engine._CancelledError):
        _pre_pass(tmp_path, job)
    assert q.stats()["active"] == 0 and job["voxcpm_batch_id"] is None


# --- il tetto d'attesa conta dalla creazione del batch -------------------------------

class Sessione:
    def __init__(self):
        self.chiamate = []

    def _r(self, metodo, url):
        percorso = url.split("/ep-di-prova", 1)[1]
        self.chiamate.append((metodo, percorso))
        corpo = {"status": "IN_PROGRESS"} if metodo == "get" and "requests" not in percorso \
            else {"requests": [], "hasMore": False}
        return type("R", (), {"status_code": 200, "json": lambda s: corpo,
                              "text": ""})()

    def post(self, url, headers=None, json=None, timeout=None):
        return self._r("post", url)

    def get(self, url, headers=None, timeout=None):
        return self._r("get", url)


def test_un_batch_ripreso_oltre_il_tetto_d_attesa_si_cancella_subito(tmp_path, monkeypatch):
    monkeypatch.setenv("ABM_VOXCPM_ENDPOINT_ID", "ep-di-prova")
    monkeypatch.setenv("ABM_VOXCPM_API_KEY", "chiave")
    monkeypatch.setenv("ABM_VOXCPM_BATCH_TIMEOUT_S", "3600")
    monkeypatch.setattr(storage_backend, "is_enabled", lambda: True)
    monkeypatch.setattr(storage_backend, "delete_object", lambda key: None)
    ses = Sessione()
    esiti, _ = voxcpm_tts.synthesize_batch(
        [{"chunks": ["Frase."], "dest": str(tmp_path / "x.pcm"), "key": "k"}], VOCE_BATCH,
        batch_id="b-vecchio", started_at=1000.0, session=ses, sleep=lambda s: None,
        clock=lambda: 1000.0 + 3601)
    assert ("post", "/batch/b-vecchio/cancel") in ses.chiamate
    assert esiti == [None]


# --- tetto globale, descrittore e recovery ---------------------------------------------

def test_i_libri_in_coda_esterna_non_occupano_il_tetto_globale(monkeypatch):
    finti = {
        "g1": {"status": "generating"},
        "g2": {"status": "generating", "book_queue": {"state": "active"}},
        "q1": {"status": "generating", "book_queue": {"state": "queued", "position": 1}},
        "b1": {"status": "generating", "book_queue": {"state": "batch", "done": 0}},
        "d1": {"status": "done", "book_queue": {"state": "batch"}},
    }
    monkeypatch.setattr(audiobook_app, "jobs", finti)
    with audiobook_app._jobs_lock:
        assert audiobook_app._active_generating_total_unlocked() == 2


def test_descrittore_e_recovery_portano_i_tempi_del_batch(tmp_path, monkeypatch):
    job = {"voxcpm_batch_id": "b1", "voxcpm_batch_queued_at": 10.0,
           "voxcpm_batch_created_at": 20.0}
    d = audiobook_app._build_job_descriptor(job, "generate")
    assert (d["voxcpm_batch_id"], d["voxcpm_batch_queued_at"],
            d["voxcpm_batch_created_at"]) == ("b1", 10.0, 20.0)

    epub = tmp_path / "book.epub"
    epub.write_bytes(b"fake-epub")
    monkeypatch.setattr(audiobook_app, "_parse_book", lambda src: object())
    monkeypatch.setattr(audiobook_app.threading, "Thread",
                        type("T", (), {"__init__": lambda s, *a, **k: None,
                                       "start": lambda s: None}))
    rec = {"id": "Jbq", "phase": "generate", "voice": "it-IT-ElsaNeural",
           "input_path": str(epub), **{k: d[k] for k in job}}
    try:
        recovery._reenqueue_orphan("Jbq", rec)
        rj = audiobook_app.jobs["Jbq"]
        assert (rj["voxcpm_batch_id"], rj["voxcpm_batch_queued_at"],
                rj["voxcpm_batch_created_at"]) == ("b1", 10.0, 20.0)
    finally:
        audiobook_app.jobs.pop("Jbq", None)
