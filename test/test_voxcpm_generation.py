"""VoxCPM dentro la catena di generazione: scelta motore, raggruppamento in
capitoli, pre-sintesi.

`synthesize_chapter` e' sostituita da un doppio: qui si prova come il libro
viene diviso in job e dove finisce l'audio, non come si parla con RunPod.
"""
import os
import threading
import time

import pytest

import chunk_reuse
import generation_engine
import voxcpm_catalog
import voxcpm_tts

VOCE = "voxcpm:v2:it-IT/Stefano"
FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "voxcpm_catalog")


@pytest.fixture(autouse=True)
def catalogo_di_prova(monkeypatch):
    # `passo_di_voce` deve leggere la fixture (Stefano a 0,88), non il
    # catalogo di produzione.
    monkeypatch.setenv("ABM_VOXCPM_CATALOG_DIR", FIXTURE)
    voxcpm_catalog.invalidate_cache()
    # I capitoli dei piani qui sotto sono di pochi caratteri: col tetto di
    # produzione finirebbero tutti in un lotto. I test di questo file
    # provano l'unita' capitolo; i lotti hanno i loro, in fondo.
    monkeypatch.setenv("ABM_VOXCPM_BATCH_CHARS", "0")


def blocco(testo, capitolo):
    return {"text": testo, "chapter_index": capitolo}


PIANO = [blocco("a", 0), blocco("b", 0), blocco("c", 1),
         blocco("d", 2), blocco("e", 2), blocco("f", 2)]


def test_il_motore_si_riconosce_dal_prefisso():
    assert generation_engine._engine_for_voice(VOCE) == "voxcpm"
    assert generation_engine._engine_for_voice("voxcpm:mine:abc") == "voxcpm"
    # Gli altri tre non si spostano.
    assert generation_engine._engine_for_voice("gemini:flash31:Zephyr") == "gemini"
    assert generation_engine._engine_for_voice("speechify:simba-3.5:harper_32") == "speechify"
    assert generation_engine._engine_for_voice("it-IT-IsabellaNeural") == "edge"
    assert generation_engine._engine_for_voice("") == "edge"


def test_nome_amichevole_senza_locale_ne_prefisso():
    assert generation_engine._friendly_voice_name(VOCE) == "Stefano"
    assert generation_engine._friendly_voice_name("voxcpm:v2:en-GB/Rufus") == "Rufus"


def test_nome_amichevole_voce_clonata_senza_slash():
    # 'voxcpm:mine:<token>' non ha '/': il token non e' un nome da mostrare
    # nell'email di consegna, va sostituito con un'etichetta amichevole.
    # Monolingua inglese (Task 7, spec §9): niente stringhe in italiano nei
    # fallback non localizzati.
    assert generation_engine._friendly_voice_name("voxcpm:mine:ab12cd34") == "Your voice"
    # Schema voxcpm ignoto (ne' v2 ne' mine): ultimo segmento ':' come ripiego,
    # ma mai il token/id grezzo per intero senza alcun tentativo di pulizia.
    assert generation_engine._friendly_voice_name("voxcpm:altro") == "altro"


def test_pcm_sample_rate_per_motore():
    assert generation_engine._pcm_sample_rate({}, "voxcpm") == 48000
    assert generation_engine._pcm_sample_rate({}, "gemini") == 24000
    assert generation_engine._pcm_sample_rate({}, "edge") == 24000
    assert generation_engine._pcm_sample_rate({}, "speechify") == 48000    # default
    assert generation_engine._pcm_sample_rate(
        {"speechify_sample_rate": 44100}, "speechify") == 44100


def test_i_chunk_si_raggruppano_per_capitolo():
    gruppi = generation_engine._voxcpm_chapter_groups(PIANO, set())
    assert gruppi == [((0, 0), [0, 1]), ((1, 0), [2]), ((2, 0), [3, 4, 5])]


def test_un_capitolo_tutto_riusabile_si_salta():
    gruppi = generation_engine._voxcpm_chapter_groups(PIANO, {0, 1})
    assert gruppi == [((1, 0), [2]), ((2, 0), [3, 4, 5])]


def test_un_capitolo_riusabile_a_meta_si_rifa_intero():
    # Rigenerare un solo chunk costerebbe comunque il job intero, e il PCM
    # parziale non si potrebbe ricucire: non c'e' mezza misura.
    gruppi = generation_engine._voxcpm_chapter_groups(PIANO, {3, 4})
    assert gruppi == [((0, 0), [0, 1]), ((1, 0), [2]), ((2, 0), [3, 4, 5])]


class FintaSintesi:
    """Al posto di voxcpm_tts.synthesize_chapter: scrive byte finti."""

    def __init__(self, errore=None):
        self.chiamate = []
        self.errore = errore

    def __call__(self, chunks, voice_id, dest_path, **kw):
        self.chiamate.append({"chunks": list(chunks), "voice": voice_id,
                              "dest": dest_path, "key": kw.get("key", ""),
                              "speed": kw.get("speed")})
        if self.errore:
            raise self.errore
        with open(dest_path, "wb") as f:
            f.write(b"\x11\x22" * len(chunks))
        out = {"sample_rate": 48000, "chars": sum(len(c) for c in chunks),
               "audio_seconds": 1.0 * len(chunks), "tts_seconds": 0.5,
               "jobs": 1, "redone": 0, "bounced": 0, "failed_chunks": 0,
               "bytes": 2 * len(chunks),
               "runpod": [{"exec_s": 30.0, "queue_s": 1.0, "worker": "w1",
                           "gpu": "NVIDIA RTX PRO 6000 MIG 1g.24gb"}]}
        # Il worker echeggia il passo che ha applicato (spec 2026-09-14).
        if kw.get("speed") is not None:
            out["speed"] = kw.get("speed")
        return out


@pytest.fixture
def sintesi_finta(monkeypatch):
    f = FintaSintesi()
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", f)
    monkeypatch.setenv("ABM_VOXCPM_JOBS", "1")   # deterministico nei test
    return f


def test_un_job_per_capitolo_con_i_testi_del_capitolo(tmp_path, sintesi_finta):
    generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path, "job-1", set())
    assert [c["chunks"] for c in sintesi_finta.chiamate] == [
        ["a", "b"], ["c"], ["d", "e", "f"]]


def test_l_audio_finisce_sul_primo_chunk_del_capitolo(tmp_path, sintesi_finta):
    # Il worker torna un PCM per capitolo e i confini fra i chunk non tornano
    # indietro: si scrive tutto sul primo pezzo, e gli altri restano vuoti.
    # `pcm_concat` li concatena in ordine e un pezzo vuoto non aggiunge nulla.
    generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path, "job-1", set())
    assert os.path.getsize(tmp_path / "chunk_000000.pcm") == 4
    assert os.path.getsize(tmp_path / "chunk_000001.pcm") == 0
    assert os.path.getsize(tmp_path / "chunk_000003.pcm") == 6
    assert os.path.getsize(tmp_path / "chunk_000004.pcm") == 0
    assert os.path.getsize(tmp_path / "chunk_000005.pcm") == 0


def test_ogni_chunk_ha_un_risultato(tmp_path, sintesi_finta):
    pre = generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path,
                                             "job-1", set())
    assert sorted(pre) == [0, 1, 2, 3, 4, 5]
    assert pre[0]["sample_rate"] == 48000
    # I chunk di coda non hanno audio proprio: non devono contarsi due volte.
    assert pre[1]["chars"] == 0
    assert pre[1]["audio_seconds"] == 0.0


def test_i_capitoli_riusabili_non_entrano_nella_pre_sintesi(tmp_path, sintesi_finta):
    pre = generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path,
                                             "job-1", {0, 1})
    assert [c["chunks"] for c in sintesi_finta.chiamate] == [["c"], ["d", "e", "f"]]
    assert 0 not in pre and 1 not in pre


def test_la_chiave_r2_distingue_job_e_capitolo(tmp_path, sintesi_finta):
    generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path, "job-7", set())
    chiavi = [c["key"] for c in sintesi_finta.chiamate]
    assert chiavi == ["voxcpm/job-7/ch000000.pcm",
                      "voxcpm/job-7/ch000001.pcm",
                      "voxcpm/job-7/ch000002.pcm"]
    assert len(set(chiavi)) == 3


def test_un_capitolo_perso_ferma_il_libro(tmp_path, monkeypatch):
    # §9.4: esauriti i ritentativi, e' un fallimento del job con rimborso, non
    # un capitolo muto consegnato all'utente.
    f = FintaSintesi(errore=voxcpm_tts.VoxcpmJobError("chunk a silenzio"))
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", f)
    monkeypatch.setenv("ABM_VOXCPM_JOBS", "1")
    with pytest.raises(voxcpm_tts.VoxcpmJobError):
        generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path,
                                           "job-1", set())


def test_annullamento_ferma_le_accensioni(tmp_path, sintesi_finta):
    with pytest.raises(Exception):
        generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path,
                                           "job-1", set(),
                                           cancelled=lambda: True)
    assert sintesi_finta.chiamate == []


def test_il_worker_riceve_il_passo_della_voce_per_il_cursore(tmp_path, sintesi_finta):
    # Stefano sta a 0,88 nella fixture; +10% sul passo che si ascolta = 0,968.
    generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+10%", tmp_path, "job-1", set())
    assert [c["speed"] for c in sintesi_finta.chiamate] == [0.968, 0.968, 0.968]


def test_il_pre_pass_non_stira_il_pcm_del_worker(tmp_path, monkeypatch):
    # Il worker consegna il PCM gia' al passo e lo echeggia: l'app non deve
    # toccarlo. Stirarlo ancora darebbe 0,93 al quadrato, l'errore piu'
    # facile da fare qui; `apply_rate` non va chiamata affatto.
    f = FintaSintesi()
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", f)
    monkeypatch.setenv("ABM_VOXCPM_JOBS", "1")
    applicate = []
    monkeypatch.setattr(voxcpm_tts, "apply_rate",
                        lambda p, r, sr: applicate.append(p) or True)
    pre = generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+10%", tmp_path, "job-1", set())
    assert applicate == []
    assert pre[0]["speed"] == 0.968
    # Le statistiche restano quelle del worker, che sono gia' giuste.
    assert pre[0]["bytes"] == 4
    assert pre[0]["audio_seconds"] == 2.0


def test_fallimento_in_corsa_con_l_annullamento_esce_come_annullamento(tmp_path, monkeypatch):
    # Il controllo in testa a _uno non basta da solo: se l'annullamento arriva
    # DOPO che la sintesi e' partita, e l'ultimo tentativo del worker fallisce
    # proprio allora, non e' un capitolo perso a ritentativi esauriti (§9.4) ma
    # una cancellazione in corsa col retry -> va sul binario del rimborso.
    stato = {"annullato": False}

    def cancellato():
        return stato["annullato"]

    def sintesi_che_fallisce_dopo_l_annullamento(chunks, voice_id, dest_path, **kw):
        stato["annullato"] = True
        raise voxcpm_tts.VoxcpmJobError("chunk a silenzio")

    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter",
                        sintesi_che_fallisce_dopo_l_annullamento)
    monkeypatch.setenv("ABM_VOXCPM_JOBS", "1")
    with pytest.raises(generation_engine._CancelledError):
        generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path,
                                           "job-1", set(), cancelled=cancellato)


def test_un_capitolo_perso_senza_annullamento_resta_un_fallimento(tmp_path, monkeypatch):
    # Controllo di non regressione sul percorso "normale" di errore §9.4: se
    # non c'e' alcun annullamento in corso, l'eccezione originale deve restare
    # VoxcpmJobError, non diventare una cancellazione.
    f = FintaSintesi(errore=voxcpm_tts.VoxcpmJobError("chunk a silenzio"))
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", f)
    monkeypatch.setenv("ABM_VOXCPM_JOBS", "1")
    with pytest.raises(voxcpm_tts.VoxcpmJobError):
        generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path,
                                           "job-1", set(), cancelled=lambda: False)


def test_velocita_non_applicata_non_tocca_le_statistiche(tmp_path, sintesi_finta):
    # Il PCM arriva dal worker gia' al passo e qui nessuno lo riscrive: le
    # statistiche (bytes/audio_seconds) restano quelle del worker.
    pre = generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path,
                                             "job-1", set())
    assert pre[0]["bytes"] == 2 * 2       # FintaSintesi: 2 byte per chunk, 2 chunk nel cap.0
    assert pre[0]["audio_seconds"] == 2.0


def test_concorrenza_capitoli_limitata_da_abm_voxcpm_jobs(tmp_path, monkeypatch):
    monkeypatch.setenv("ABM_VOXCPM_JOBS", "2")
    monkeypatch.setattr(voxcpm_tts, "apply_rate", lambda *a, **k: False)
    piano5 = [blocco(f"testo{c}", c) for c in range(5)]  # 5 capitoli, 1 chunk ciascuno
    lock = threading.Lock()
    stato = {"correnti": 0, "picco": 0}

    def sintesi_lenta(chunks, voice_id, dest_path, **kw):
        with lock:
            stato["correnti"] += 1
            stato["picco"] = max(stato["picco"], stato["correnti"])
        time.sleep(0.05)
        with lock:
            stato["correnti"] -= 1
        with open(dest_path, "wb") as fh:
            fh.write(b"\x11\x22")
        return {"sample_rate": 48000, "chars": 1, "audio_seconds": 1.0,
                "tts_seconds": 0.5, "jobs": 1, "redone": 0, "bounced": 0,
                "failed_chunks": 0, "bytes": 2}

    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", sintesi_lenta)
    generation_engine._voxcpm_pre_pass(piano5, VOCE, "+0%", tmp_path, "job-1", set())
    assert stato["picco"] == 2


def test_capitolo_perso_a_meta_libro_lascia_le_statistiche_dei_capitoli_gia_fatti(
        tmp_path, monkeypatch):
    # Review Task 11, Important 1: se il libro si ferma a meta' per un
    # capitolo perso a ritentativi esauriti, le statistiche dei capitoli GIA'
    # completati non devono sparire - job["voxcpm_actual"] e' cio' che
    # l'audit del rimborso (§9.4) legge per sapere quanto e' stato davvero
    # prodotto prima dello stop, non solo quanto e' stato pagato.
    chiamate = []

    def sintesi(chunks, voice_id, dest_path, **kw):
        chiamate.append(list(chunks))
        if len(chiamate) == 3:
            raise voxcpm_tts.VoxcpmJobError("chunk a silenzio")
        with open(dest_path, "wb") as f:
            f.write(b"\x11\x22" * len(chunks))
        return {"sample_rate": 48000, "chars": sum(len(c) for c in chunks),
                "audio_seconds": 1.0 * len(chunks), "tts_seconds": 0.5,
                "jobs": 1, "redone": 0, "bounced": 0, "failed_chunks": 0,
                "bytes": 2 * len(chunks)}

    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", sintesi)
    monkeypatch.setattr(voxcpm_tts, "apply_rate", lambda *a, **k: False)
    monkeypatch.setenv("ABM_VOXCPM_JOBS", "1")   # sequenziale: ordine deterministico
    job = {}
    with pytest.raises(voxcpm_tts.VoxcpmJobError):
        generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path,
                                           "job-1", set(), job=job)
    # Capitolo 0 ("a"+"b" = 2 char, 1 job) e capitolo 1 ("c" = 1 char, 1 job)
    # sono gia' passati prima che il capitolo 2 sollevasse l'errore: 3 char e
    # 2 job totali devono restare, non azzerarsi.
    assert job["voxcpm_actual"]["chars"] == 3
    assert job["voxcpm_actual"]["jobs"] == 2
    assert job["voxcpm_actual"]["tts_seconds"] == 1.0


def test_capitolo_0_perso_non_perde_le_statistiche_dei_capitoli_dopo_in_concorrenza(
        tmp_path, monkeypatch):
    # Review finale, Important F1: con `_ex.map`, il capitolo fallito e' il
    # PRIMO in ordine di sottomissione (capitolo 0) e il generatore solleva
    # subito al primo next() -> il corpo del for non gira nemmeno una volta,
    # e i capitoli 1-3 (gia' completati o in corso su altri worker, perche'
    # ABM_VOXCPM_JOBS=4 li sottomette tutti insieme) spariscono dall'audit
    # anche se il worker li ha davvero fatturati. Con `as_completed` ogni
    # esito si accumula appena arriva, indipendentemente dall'ordine.
    piano4 = [blocco("cap0", 0), blocco("cap1", 1),
             blocco("cap2", 2), blocco("cap3", 3)]

    def sintesi(chunks, voice_id, dest_path, **kw):
        if "ch000000.pcm" in kw.get("key", ""):
            raise voxcpm_tts.VoxcpmJobError("chunk a silenzio")
        with open(dest_path, "wb") as f:
            f.write(b"\x11\x22" * len(chunks))
        return {"sample_rate": 48000, "chars": sum(len(c) for c in chunks),
                "audio_seconds": 1.0 * len(chunks), "tts_seconds": 0.5,
                "jobs": 1, "redone": 0, "bounced": 0, "failed_chunks": 0,
                "bytes": 2 * len(chunks)}

    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", sintesi)
    monkeypatch.setattr(voxcpm_tts, "apply_rate", lambda *a, **k: False)
    monkeypatch.setenv("ABM_VOXCPM_JOBS", "4")   # sottomessi tutti insieme
    job = {}
    with pytest.raises(voxcpm_tts.VoxcpmJobError):
        generation_engine._voxcpm_pre_pass(piano4, VOCE, "+0%", tmp_path,
                                           "job-1", set(), job=job)
    # Capitoli 1, 2 e 3 (4 caratteri ciascuno, "cap1"/"cap2"/"cap3") sono
    # riusciti: le loro misure GPU devono restare nell'audit anche se il
    # capitolo 0 -- primo in ordine di sottomissione -- e' quello fallito.
    assert job["voxcpm_actual"]["chars"] == 12
    assert job["voxcpm_actual"]["jobs"] == 3
    assert job["voxcpm_actual"]["tts_seconds"] == 1.5


def test_le_righe_di_fattura_arrivano_all_audit(tmp_path, sintesi_finta):
    # Il costo del libro e' la somma dei job che RunPod ha fatturato, non dei
    # caratteri consegnati: le righe devono sopravvivere alla pre-sintesi,
    # capitolo per capitolo, come le altre misure.
    job = {}
    generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path, "job-1",
                                       set(), job=job)
    righe = job["voxcpm_actual"]["runpod"]
    assert len(righe) == 3          # tre capitoli, un job per capitolo
    assert {r["worker"] for r in righe} == {"w1"}
    assert voxcpm_tts.gpu_cost_usd(righe)["exec_seconds"] == 90.0


def test_i_rientri_si_sommano_giro_per_giro_non_in_coda(tmp_path, monkeypatch):
    # Il secondo giro di un capitolo e il secondo giro di un altro sono lo
    # stesso giro: le curve si sommano posizione per posizione. Concatenarle
    # direbbe che il libro ha speso cinque giri invece di tre.
    # Un capitolo non ha misurato niente, gli altri due hanno curve di
    # lunghezza diversa: la piu' lunga detta la lunghezza della somma.
    curve = [[3, 1], [], [2, 0, 1]]
    ordine = iter(curve)

    def sintesi(chunks, voice_id, dest_path, **kw):
        with open(dest_path, "wb") as f:
            f.write(b"\x11\x22" * len(chunks))
        return {"sample_rate": 48000, "chars": sum(len(c) for c in chunks),
                "audio_seconds": 1.0, "tts_seconds": 0.5, "jobs": 1,
                "redone": 0, "bounced": 0, "failed_chunks": 0,
                "bytes": 2 * len(chunks), "verifica_rientri": next(ordine)}

    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", sintesi)
    monkeypatch.setattr(voxcpm_tts, "apply_rate", lambda *a, **k: False)
    monkeypatch.setenv("ABM_VOXCPM_JOBS", "1")   # sequenziale: deterministico
    job = {}
    generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path, "job-1",
                                       set(), job=job)
    assert job["voxcpm_actual"]["verifica_rientri"] == [5, 1, 1]


def test_il_dettaglio_delle_code_si_concatena_col_capitolo(tmp_path,
                                                           monkeypatch):
    # Ogni riga e' un difetto a se' e va ritrovata nel libro: l'indice del
    # capitolo lo sa solo l'aggregazione, ed e' li' che va attaccato.
    # Capitolo 0, 1 e 2: solo il primo e il terzo hanno code tagliate.
    dettagli = iter([
        [{"chunk": 0, "coda_attesa": "al viale.", "detto": "al"}],
        [],
        [{"chunk": 4, "coda_attesa": "nel 1967.", "detto": "nel mille"}],
    ])

    def sintesi(chunks, voice_id, dest_path, **kw):
        with open(dest_path, "wb") as f:
            f.write(b"\x11\x22" * len(chunks))
        return {"sample_rate": 48000, "chars": sum(len(c) for c in chunks),
                "audio_seconds": 1.0, "tts_seconds": 0.5, "jobs": 1,
                "redone": 0, "bounced": 0, "failed_chunks": 0,
                "bytes": 2 * len(chunks),
                "code_tagliate_dettaglio": next(dettagli)}

    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", sintesi)
    monkeypatch.setattr(voxcpm_tts, "apply_rate", lambda *a, **k: False)
    monkeypatch.setenv("ABM_VOXCPM_JOBS", "1")   # sequenziale: deterministico
    job = {}
    generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path, "job-1",
                                       set(), job=job)
    righe = job["voxcpm_actual"]["code_tagliate_dettaglio"]
    assert [(r["capitolo"], r["chunk"]) for r in righe] == [(0, 0), (2, 4)]
    assert righe[0]["detto"] == "al"


def test_libro_senza_code_tagliate_non_inventa_il_dettaglio(tmp_path,
                                                            sintesi_finta):
    job = {}
    generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path, "job-1",
                                       set(), job=job)
    assert job["voxcpm_actual"]["code_tagliate_dettaglio"] == []


def test_libro_senza_rientri_non_inventa_la_curva(tmp_path, sintesi_finta):
    # Nessun capitolo ha misurato niente (worker vecchio, o verifica spenta):
    # la lista resta vuota, non diventa una fila di zeri.
    job = {}
    generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path, "job-1",
                                       set(), job=job)
    assert job["voxcpm_actual"]["verifica_rientri"] == []


def test_un_actual_gia_aperto_senza_righe_non_esplode(tmp_path, sintesi_finta):
    # Un job iniziato prima di questa versione ha un `voxcpm_actual` senza la
    # chiave: l'aggregazione la deve creare, non pretenderla.
    job = {"voxcpm_actual": {"chars": 0, "audio_seconds": 0.0,
                             "tts_seconds": 0.0, "jobs": 0, "redone": 0,
                             "bounced": 0, "failed_chunks": 0}}
    generation_engine._voxcpm_pre_pass([blocco("a", 0)], VOCE, "+0%", tmp_path,
                                       "job-1", set(), job=job)
    assert len(job["voxcpm_actual"]["runpod"]) == 1


class JobSpia(dict):
    """Un job che ricorda ogni scrittura sulla barra.

    Le future partono tutte alla sottomissione, quindi spiare
    `synthesize_chapter` non dice nulla su quando la barra si muove: e' il
    thread che consuma `as_completed` a scriverla, un capitolo alla volta.
    """

    def __init__(self):
        super().__init__(progress_current=2)
        self.storia = []

    def __setitem__(self, chiave, valore):
        if chiave == "progress_current":
            self.storia.append(valore)
        super().__setitem__(chiave, valore)


class JobSpiaFine(dict):
    """Un job che ricorda numero E messaggio a ogni scrittura della barra.

    La coppia si osserva insieme perche' insieme viene scritta: un numero
    aggiornato accanto a un messaggio vecchio e' esattamente il difetto che
    il lock deve rendere impossibile.
    """

    def __init__(self):
        super().__init__(progress_current=2, progress_message="")
        self.storia = []

    def __setitem__(self, chiave, valore):
        super().__setitem__(chiave, valore)
        if chiave == "progress_current":
            self.storia.append((valore, self.get("progress_message")))


class SintesiConAvanzamento:
    """Come FintaSintesi, ma prima di consegnare pubblica un copione.

    E' il worker che parla: il doppio deve poterlo imitare riga per riga,
    fase per fase, perche' e' su quelle righe che la barra si muove.
    """

    def __init__(self, copione):
        self.copione = list(copione)
        self.chiamate = []

    def __call__(self, chunks, voice_id, dest_path, **kw):
        self.chiamate.append(list(chunks))
        on_progress = kw.get("on_progress")
        if on_progress is not None:
            for riga in self.copione:
                on_progress(dict(riga))
        with open(dest_path, "wb") as f:
            f.write(b"\x11\x22" * len(chunks))
        return {"sample_rate": 48000, "chars": sum(len(c) for c in chunks),
                "audio_seconds": 1.0 * len(chunks), "tts_seconds": 0.5,
                "jobs": 1, "redone": 0, "bounced": 0, "failed_chunks": 0,
                "bytes": 2 * len(chunks), "runpod": []}


def _con_copione(monkeypatch, copione):
    """Installa il doppio che pubblica `copione` e rende la corsa seriale."""
    f = SintesiConAvanzamento(copione)
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", f)
    monkeypatch.setattr(voxcpm_tts, "apply_rate", lambda *a, **k: False)
    monkeypatch.setenv("ABM_VOXCPM_JOBS", "1")
    return f


def test_i_parziali_muovono_la_barra_prima_di_ogni_consegna(tmp_path, monkeypatch):
    # Il difetto da togliere: con un capitolo da minuti, la barra non dava
    # nessun segno di vita finche' il job non finiva.
    _con_copione(monkeypatch, [
        {"phase": "generate", "chunks_done": 1, "chunks_total": 2}])
    job = JobSpiaFine()
    generation_engine._voxcpm_pre_pass(
        PIANO, VOCE, "+0%", tmp_path, "job-1", set(), job=job,
        peso_barra=generation_engine._VOXCPM_PESO_BARRA)
    # Un chunk chiuso vale il 90% del suo peso: 9 * 0,9 = 8,1 punti.
    primo, messaggio = job.storia[0]
    assert primo == 2 + int(8.1)
    assert messaggio.startswith("Sintesi vocale: 0 di 3 capitoli")


def test_un_avanzamento_che_arretra_non_abbassa_la_barra(tmp_path, monkeypatch):
    # Due casi veri: un capitolo rifatto riparte da zero, e la fase `verify`
    # non porta un conteggio nuovo. Una barra che arretra e' il difetto
    # peggiore di una barra.
    _con_copione(monkeypatch, [
        {"phase": "generate", "chunks_done": 2, "chunks_total": 2},
        {"phase": "generate", "chunks_done": 0, "chunks_total": 2}])
    job = JobSpiaFine()
    generation_engine._voxcpm_pre_pass(
        PIANO, VOCE, "+0%", tmp_path, "job-1", set(), job=job,
        peso_barra=generation_engine._VOXCPM_PESO_BARRA)
    valori = [v for v, _ in job.storia]
    assert valori == sorted(valori)


def test_il_capitolo_consegnato_vale_esattamente_il_suo_peso(tmp_path, monkeypatch):
    # Un solo capitolo, apposta: con piu' capitoli e un solo worker, il
    # thread dell'executor puo' gia' aver pubblicato l'avanzamento del
    # capitolo successivo prima che il thread del job consumi la consegna
    # del precedente (l'esecutore non aspetta `as_completed` per ripartire).
    # Isolare un capitolo tiene la prova sul fatto che conta: la consegna
    # non lascia residuo del parziale che l'ha preceduta.
    piano_singolo = [blocco("a", 0), blocco("b", 0),
                     blocco("c", 0), blocco("d", 0)]
    _con_copione(monkeypatch, [
        {"phase": "generate", "chunks_done": 3, "chunks_total": 4}])
    job = JobSpiaFine()
    generation_engine._voxcpm_pre_pass(
        piano_singolo, VOCE, "+0%", tmp_path, "job-1", set(), job=job,
        peso_barra=generation_engine._VOXCPM_PESO_BARRA)
    valori = [v for v, _ in job.storia]
    # Il parziale (3 chunk su 4) vale 0,9 del peso; la consegna chiude a 9*4
    # esatti, non a 9*4 piu' quel che restava del parziale.
    assert valori[0] == 2 + int(9 * 0.9 * 3)
    assert valori[-1] == 2 + 9 * 4


def test_un_worker_che_conta_piu_chunk_non_sfonda_il_capitolo(tmp_path, monkeypatch):
    # Il worker scarta i chunk vuoti prima di generare, quindi il suo
    # denominatore puo' essere diverso: la barra usa sempre il proprio.
    _con_copione(monkeypatch, [
        {"phase": "generate", "chunks_done": 99, "chunks_total": 99}])
    job = JobSpiaFine()
    generation_engine._voxcpm_pre_pass(
        PIANO, VOCE, "+0%", tmp_path, "job-1", set(), job=job,
        peso_barra=generation_engine._VOXCPM_PESO_BARRA)
    assert max(v for v, _ in job.storia) <= 2 + 9 * 6
    assert job["progress_current"] == 2 + 9 * 6


def test_senza_avanzamenti_la_barra_e_quella_di_prima(tmp_path, sintesi_finta):
    # Worker vecchio: nessuna riga parziale, nessuna callback. I valori
    # devono essere identici a quelli di prima di questo canale.
    job = JobSpia()
    generation_engine._voxcpm_pre_pass(
        PIANO, VOCE, "+0%", tmp_path, "job-1", set(), job=job,
        peso_barra=generation_engine._VOXCPM_PESO_BARRA)
    assert job.storia == [2 + 9 * 2, 2 + 9 * 3, 2 + 9 * 6]


def test_la_barra_avanza_a_ogni_capitolo_consegnato(tmp_path, sintesi_finta):
    # Il difetto: la barra restava a 2/(N+2) per tutto il tempo della sintesi
    # — cioe' per tutto il tempo del job — e si muoveva solo all'assemblaggio.
    job = JobSpia()
    generation_engine._voxcpm_pre_pass(
        PIANO, VOCE, "+0%", tmp_path, "job-1", set(), job=job,
        peso_barra=generation_engine._VOXCPM_PESO_BARRA)
    # Tre capitoli da 2, 1 e 3 chunk: la barra sale a ogni consegna, non tutta
    # insieme alla fine. Con ABM_VOXCPM_JOBS=1 l'ordine e' quello del piano.
    assert job.storia == [2 + 9 * 2, 2 + 9 * 3, 2 + 9 * 6]
    assert job["progress_message"] == "Sintesi vocale: 3 di 3 capitoli (6 di 6 frasi)"


def test_un_libro_di_un_capitolo_non_dice_capitoli(tmp_path, sintesi_finta):
    job = {"progress_current": 2}
    generation_engine._voxcpm_pre_pass(
        [blocco("a", 0)], VOCE, "+0%", tmp_path, "job-1", set(), job=job,
        peso_barra=generation_engine._VOXCPM_PESO_BARRA)
    assert job["progress_message"] == "Sintesi vocale: 1 di 1 capitolo (1 di 1 frase)"


def test_senza_peso_la_barra_resta_ferma(tmp_path, sintesi_finta):
    # Il default non tocca la barra: i chiamanti che non la governano (e i
    # test che passano `job` solo per le statistiche) non devono vederla
    # muoversi da sola.
    job = {"progress_current": 2, "progress_message": "invariato"}
    generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path, "job-1",
                                       set(), job=job)
    assert job["progress_current"] == 2
    assert job["progress_message"] == "invariato"


def test_la_sintesi_vale_il_grosso_della_barra():
    # Fondo scala e offset dell'assemblaggio devono combaciare: a sintesi
    # finita la barra sta al 90%, e il 10% che resta e' l'assemblaggio.
    peso = generation_engine._VOXCPM_PESO_BARRA
    for chunk in (1, 6, 137):
        fondo = chunk * (peso + 1) + 2
        fine_sintesi = 2 + peso * chunk
        assert fine_sintesi < fondo
        assert round(fine_sintesi / fondo * 100) >= 88


def test_job_none_non_rompe_la_pre_sintesi(tmp_path, sintesi_finta):
    # Compatibilita': tutte le chiamate dirette esistenti non passano `job=`,
    # e devono continuare a funzionare esattamente come prima.
    pre = generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path,
                                             "job-1", set())
    assert sorted(pre) == [0, 1, 2, 3, 4, 5]


def test_indice_presente_nella_pre_sintesi_torna_il_suo_esito():
    pre = {0: {"chars": 2, "bytes": 4}}
    assert generation_engine._voxcpm_chunk_result(0, pre, set(), "job-1") == pre[0]


def test_indice_assente_ma_nel_piano_di_riuso_e_un_riuso_legittimo():
    # Il caso normale: il capitolo era gia' su disco da un tentativo
    # precedente e non e' mai entrato nella pre-sintesi apposta.
    assert generation_engine._voxcpm_chunk_result(
        3, {}, {3, 4}, "job-1") == {"reused": True}


def test_indice_assente_e_fuori_dal_piano_di_riuso_solleva(capsys):
    # Review finale, Minor F4: un indice mancante nella pre-pass che NON e'
    # nemmeno un riuso legittimo non deve degradare in silenzio a un audio
    # "riusato" muto (il file-parte resterebbe vuoto o di un tentativo
    # vecchio, consegnato come se fosse valido).
    with pytest.raises(voxcpm_tts.VoxcpmJobError) as e:
        generation_engine._voxcpm_chunk_result(5, {0: {}}, {0, 1}, "job-9")
    assert "5" in str(e.value)
    assert "job-9" in str(e.value)
    out = capsys.readouterr().out
    assert "5" in out and "job-9" in out


def test_riuso_capitolo_completo_non_richiama_il_worker_ne_lo_fattura(tmp_path, sintesi_finta):
    # Capitolo 0 (chunk 0,1) gia' completo su disco: chunk_reuse deve
    # segnalarlo riusabile, e la pre-sintesi deve saltarlo del tutto (non
    # comparire in `pre` -> non ri-fatturato, e il suo primo chunk prendera'
    # la via {"reused": True} dentro _synthesize_chunk perche' l'indice e'
    # in _reusable_chunks).
    (tmp_path / "chunk_000000.pcm").write_bytes(b"\x11\x22" * 2)
    (tmp_path / "chunk_000001.pcm").write_bytes(b"")
    fp = chunk_reuse.fingerprint(voice=VOCE, rate="+0%", engine="voxcpm", plan=PIANO)
    chunk_reuse.write_manifest(tmp_path, fp)
    reusable = chunk_reuse.reusable_indices(tmp_path, fp, len(PIANO), "pcm",
                                            plan=PIANO)
    assert reusable == {0, 1}   # il capitolo 0 e' riusabile per intero

    pre = generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path,
                                             "job-1", reusable)
    # Solo i capitoli 1 e 2 vengono sintetizzati: il worker non viene mai
    # chiamato per il capitolo 0, quindi non viene mai fatturato.
    assert [c["chunks"] for c in sintesi_finta.chiamate] == [["c"], ["d", "e", "f"]]
    assert 0 not in pre and 1 not in pre


def test_finche_tutti_aspettano_il_motore_il_messaggio_lo_dice(tmp_path, monkeypatch):
    # Su worker freddo questa fase dura piu' di due minuti, ed e' proprio il
    # tratto in cui oggi l'utente non ha alcun segno di vita.
    _con_copione(monkeypatch, [
        {"phase": "warmup", "chunks_done": 0, "chunks_total": 2}])
    job = JobSpiaFine()
    generation_engine._voxcpm_pre_pass(
        PIANO, VOCE, "+0%", tmp_path, "job-1", set(), job=job,
        peso_barra=generation_engine._VOXCPM_PESO_BARRA)
    assert job.storia[0] == (2, "Sintesi vocale: 0 di 3 capitoli "
                                "(preparazione del motore vocale)")


def test_appena_uno_genera_il_messaggio_torna_alle_frasi(tmp_path, monkeypatch):
    _con_copione(monkeypatch, [
        {"phase": "warmup", "chunks_done": 0, "chunks_total": 2},
        {"phase": "generate", "chunks_done": 1, "chunks_total": 2}])
    job = JobSpiaFine()
    generation_engine._voxcpm_pre_pass(
        PIANO, VOCE, "+0%", tmp_path, "job-1", set(), job=job,
        peso_barra=generation_engine._VOXCPM_PESO_BARRA)
    messaggi = [m for _, m in job.storia]
    assert "preparazione del motore vocale" in messaggi[0]
    assert messaggi[1] == "Sintesi vocale: 0 di 3 capitoli (1 di 6 frasi)"


def test_quando_tutti_hanno_smesso_di_generare_il_messaggio_lo_dice(tmp_path, monkeypatch):
    # I chunk sono finiti ma il capitolo no: restano i giri di rigenerazione
    # delle code tagliate e l'upload. La barra non deve inchiodarsi su un
    # capitolo che sembra finito.
    _con_copione(monkeypatch, [
        {"phase": "generate", "chunks_done": 2, "chunks_total": 2},
        {"phase": "verify", "chunks_done": 2, "chunks_total": 2},
        {"phase": "deliver", "chunks_done": 2, "chunks_total": 2}])
    job = JobSpiaFine()
    generation_engine._voxcpm_pre_pass(
        [blocco("a", 0), blocco("b", 0)], VOCE, "+0%", tmp_path, "job-1",
        set(), job=job, peso_barra=generation_engine._VOXCPM_PESO_BARRA)
    messaggi = [m for _, m in job.storia]
    assert messaggi[0] == "Sintesi vocale: 0 di 1 capitolo (2 di 2 frasi)"
    assert messaggi[1] == "Sintesi vocale: 0 di 1 capitolo (rifinitura e consegna)"
    assert messaggi[2] == messaggi[1]
    # A capitolo consegnato nessuno e' piu' in volo: tornano le frasi.
    assert messaggi[-1] == "Sintesi vocale: 1 di 1 capitolo (2 di 2 frasi)"


def test_capitolo_fallito_non_lascia_residui_in_fasi(tmp_path, monkeypatch):
    # Un capitolo che solleva (annullamento o VoxcpmJobError) non arriva mai
    # a `consegnati`: se la sua riga resta in `fasi`, il capitolo superstite
    # non vede mai finire il "tutti in volo sono in rifinitura", perche' il
    # morto conta ancora come "in generate" per sempre. (Giro 1: solo `fasi`
    # si ripulisce alla raccolta dell'errore — `parziali` resta, perche' i
    # suoi chunk sono stati generati per davvero e non vanno persi dalla
    # barra; qui il credito del morto e' zero, quindi non c'e' nulla da
    # perdere e la differenza non e' osservabile in questo scenario.)
    #
    # Ordine deterministico: ABM_VOXCPM_JOBS=1 esegue i capitoli in serie
    # sullo stesso thread executor, nell'ordine di sottomissione (quello del
    # piano). Il capitolo "buono" attende un istante prima di pubblicare le
    # sue righe, per dare al thread del job il tempo di drenare l'eccezione
    # del capitolo "rotto" da `as_completed` — altrimenti i due thread
    # correrebbero l'uno contro l'altro (vedi avvertimento sull'ordinamento
    # nel task).
    piano = [blocco("rotto", 0), blocco("buono", 1)]

    def doppio(chunks, voice_id, dest_path, **kw):
        on_progress = kw.get("on_progress")
        if chunks == ["rotto"]:
            if on_progress is not None:
                on_progress({"phase": "generate", "chunks_done": 0,
                             "chunks_total": 1})
            raise voxcpm_tts.VoxcpmJobError("capitolo perso")
        time.sleep(0.15)
        if on_progress is not None:
            on_progress({"phase": "generate", "chunks_done": 1,
                         "chunks_total": 1})
            on_progress({"phase": "deliver", "chunks_done": 1,
                         "chunks_total": 1})
        with open(dest_path, "wb") as f:
            f.write(b"\x11\x22")
        return {"sample_rate": 48000, "chars": 1, "audio_seconds": 1.0,
                "tts_seconds": 0.5, "jobs": 1, "redone": 0, "bounced": 0,
                "failed_chunks": 0, "bytes": 2, "runpod": []}

    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", doppio)
    monkeypatch.setattr(voxcpm_tts, "apply_rate", lambda *a, **k: False)
    monkeypatch.setenv("ABM_VOXCPM_JOBS", "1")
    job = JobSpiaFine()
    with pytest.raises(voxcpm_tts.VoxcpmJobError):
        generation_engine._voxcpm_pre_pass(
            piano, VOCE, "+0%", tmp_path, "job-1", set(), job=job,
            peso_barra=generation_engine._VOXCPM_PESO_BARRA)
    messaggi = [m for _, m in job.storia]
    # Col residuo del capitolo morto ancora in `fasi`, il capitolo "buono" in
    # `deliver` non riesce mai a far dire "tutti in rifinitura": il difetto
    # lo tiene incollato al conteggio delle frasi. Un indice fisso sarebbe
    # fragile (la serie la producono due thread): basta che la coda compaia
    # da qualche parte, e questo fallisce ugualmente sul difetto originale,
    # dove non compare mai.
    assert any(m.endswith("(rifinitura e consegna)") for m in messaggi)


def test_capitolo_fallito_con_credito_non_abbassa_la_barra(tmp_path, monkeypatch):
    # Giro 1 di correzione: un capitolo che fallisce DOPO aver accumulato
    # credito parziale (chunk gia' generati, e gia' fatturati sulla GPU) non
    # deve sottrarre quel credito alla barra. Col numero di job in volo di
    # default (`voxcpm_tts.jobs_in_flight()` = 2) un fratello prosegue
    # mentre il rotto viene raccolto: se la raccolta dell'errore togliesse
    # "rotto" anche da `parziali` (non solo da `fasi`), il prossimo numero
    # scritto sulla barra sarebbe piu' basso del precedente.
    #
    # Sincronizzazione: un Event assicura che il credito del "rotto" sia
    # gia' sulla barra prima che il "buono" cominci a scrivere la sua; un
    # breve `time.sleep` (stesso rischio, gia' giudicato accettabile, della
    # prova sorella) da' al thread del job il tempo di raccogliere
    # l'eccezione del "rotto" prima che il "buono" prosegua — cosi' il
    # momento in cui il difetto si manifesterebbe (la prima scrittura del
    # "buono" dopo la raccolta) e' quello osservato.
    piano = [blocco("r1", 0), blocco("r2", 0), blocco("r3", 0),
             blocco("r4", 0), blocco("b1", 1)]
    rotto_pubblicato = threading.Event()

    def doppio(chunks, voice_id, dest_path, **kw):
        on_progress = kw.get("on_progress")
        if chunks == ["r1", "r2", "r3", "r4"]:
            if on_progress is not None:
                # Credito non nullo: 3 chunk di 4, quello che il difetto
                # sottrarrebbe alla barra.
                on_progress({"phase": "generate", "chunks_done": 3,
                             "chunks_total": 4})
            rotto_pubblicato.set()
            raise voxcpm_tts.VoxcpmJobError("capitolo perso")
        rotto_pubblicato.wait(timeout=5)
        time.sleep(0.15)
        if on_progress is not None:
            on_progress({"phase": "generate", "chunks_done": 1,
                         "chunks_total": 1})
            on_progress({"phase": "deliver", "chunks_done": 1,
                         "chunks_total": 1})
        with open(dest_path, "wb") as f:
            f.write(b"\x11\x22")
        return {"sample_rate": 48000, "chars": 1, "audio_seconds": 1.0,
                "tts_seconds": 0.5, "jobs": 1, "redone": 0, "bounced": 0,
                "failed_chunks": 0, "bytes": 2, "runpod": []}

    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", doppio)
    monkeypatch.setattr(voxcpm_tts, "apply_rate", lambda *a, **k: False)
    monkeypatch.setenv("ABM_VOXCPM_JOBS", "2")
    job = JobSpiaFine()
    with pytest.raises(voxcpm_tts.VoxcpmJobError):
        generation_engine._voxcpm_pre_pass(
            piano, VOCE, "+0%", tmp_path, "job-1", set(), job=job,
            peso_barra=generation_engine._VOXCPM_PESO_BARRA)
    # Non si assume un indice preciso: la serie e' prodotta da due thread e
    # l'avvertimento sull'ordinamento vale anche qui. La proprieta' che
    # conta, e che il difetto viola, e' che non arretra mai.
    valori = [v for v, _ in job.storia]
    assert valori == sorted(valori)


def test_il_passo_della_voce_si_congela_sul_job(tmp_path, sintesi_finta, monkeypatch):
    # Primo avvio: il passo del catalogo finisce sul job. Un recovery che
    # riparte con un passo gia' congelato non rilegge quello corrente.
    job = {}
    generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path, "job-1", set(), job=job)
    assert job["voxcpm_voice_pace"] == 0.88
    sintesi_finta.chiamate.clear()
    job = {"voxcpm_voice_pace": 1.1}
    monkeypatch.setattr(voxcpm_tts, "passo_di_voce", lambda v: pytest.fail("non va riletto"))
    generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+10%", tmp_path, "job-2", set(), job=job)
    assert {c["speed"] for c in sintesi_finta.chiamate} == {1.21}


# --- Lotti: piu' capitoli corti in un job RunPod ----------------------------


class FintaSintesiLotto:
    """Come il worker: un PCM unico e `chunk_samples` per ritagliarlo.

    Il chunk k-esimo del job vale `k + 1` ripetuto, lungo `10 * (k + 1)`
    campioni: ogni pezzo si riconosce nel file ritagliato.
    """

    def __init__(self, con_campioni=True, dettaglio=None):
        self.chiamate = []
        self.con_campioni = con_campioni
        self.dettaglio = dettaglio or []

    def __call__(self, chunks, voice_id, dest_path, **kw):
        self.chiamate.append({"chunks": list(chunks), "dest": dest_path,
                              "key": kw.get("key", "")})
        campioni = [10 * (k + 1) for k in range(len(chunks))]
        with open(dest_path, "wb") as f:
            for k, n in enumerate(campioni):
                f.write(bytes([k + 1]) * (2 * n))
        out = {"sample_rate": 48000, "chars": sum(len(c) for c in chunks),
               "audio_seconds": 1.0, "tts_seconds": 0.5, "jobs": 1,
               "redone": 0, "bounced": 0, "failed_chunks": 0,
               "bytes": 2 * sum(campioni),
               "code_tagliate": len(self.dettaglio),
               "code_tagliate_dettaglio": [dict(r) for r in self.dettaglio],
               "runpod": [{"exec_s": 30.0, "queue_s": 1.0, "worker": "w1"}]}
        if self.con_campioni:
            out["chunk_samples"] = campioni
        return out


def test_i_lotti_sono_consecutivi_e_sotto_il_tetto():
    piano = [blocco("x" * 400, 0), blocco("x" * 400, 1), blocco("x" * 300, 2),
             blocco("x" * 2000, 3), blocco("x" * 100, 4)]
    gruppi = generation_engine._voxcpm_chapter_groups(piano, set())
    lotti = generation_engine._voxcpm_lotti(gruppi, piano, 1000)
    # Il capitolo piu' lungo del tetto va da solo, gli altri si accostano
    # finche' ci stanno, senza scavalcare l'ordine del libro.
    assert [[ci for (ci, _p), _ in l] for l in lotti] == [[0, 1], [2], [3], [4]]
    # Tetto 0: un capitolo per lotto, come prima dei lotti.
    assert [[ci for (ci, _p), _ in l] for l in generation_engine._voxcpm_lotti(
        gruppi, piano, 0)] == [[0], [1], [2], [3], [4]]


def test_capitoli_corti_in_un_job_solo_ritagliati_per_capitolo(tmp_path,
                                                              monkeypatch):
    f = FintaSintesiLotto()
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", f)
    monkeypatch.setenv("ABM_VOXCPM_JOBS", "1")
    monkeypatch.setenv("ABM_VOXCPM_BATCH_CHARS", "1000")
    job = {}
    esiti = generation_engine._voxcpm_pre_pass(
        PIANO, VOCE, "+0%", tmp_path, "job-1", set(), job=job)

    # Un job per tutto il libro, con la chiave del primo capitolo.
    assert [c["chunks"] for c in f.chiamate] == [["a", "b", "c", "d", "e", "f"]]
    assert f.chiamate[0]["key"] == "voxcpm/job-1/ch000000.pcm"

    def pezzo(k):
        return bytes([k + 1]) * (2 * 10 * (k + 1))
    leggi = lambda i: (tmp_path / f"chunk_{i:06d}.pcm").read_bytes()
    # Ogni capitolo sul suo primo chunk, le code vuote: lo stesso layout di
    # un job per capitolo, quindi assemblaggio e marcatori non cambiano.
    assert leggi(0) == pezzo(0) + pezzo(1)
    assert leggi(1) == b""
    assert leggi(2) == pezzo(2)
    assert leggi(3) == pezzo(3) + pezzo(4) + pezzo(5)
    assert leggi(4) == b"" and leggi(5) == b""
    assert not list(tmp_path.glob("lotto_*"))
    assert esiti[3]["bytes"] == len(leggi(3))

    # Il job e' uno: costo e fatture contati una volta sola.
    va = job["voxcpm_actual"]
    assert va["jobs"] == 1
    assert len(va["runpod"]) == 1
    assert va["tts_seconds"] == 0.5


def test_le_code_tagliate_di_un_lotto_tornano_al_loro_capitolo(tmp_path,
                                                              monkeypatch):
    # Chunk 4 del job = secondo chunk del capitolo 2, che comincia al
    # campione 10+20+30+40 = 100 del PCM del lotto.
    riga = {"chunk": 4, "coda_attesa": "nel 1967.", "detto": "nel mille",
            "inizio_s": (100 + 40) / 48000.0}
    f = FintaSintesiLotto(dettaglio=[riga])
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", f)
    monkeypatch.setenv("ABM_VOXCPM_JOBS", "1")
    monkeypatch.setenv("ABM_VOXCPM_BATCH_CHARS", "1000")
    job = {}
    generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path, "job-1",
                                       set(), job=job)
    righe = job["voxcpm_actual"]["code_tagliate_dettaglio"]
    assert [(r["capitolo"], r["testa"], r["chunk"]) for r in righe] == [(2, 3, 1)]
    assert righe[0]["inizio_s"] == round(40 / 48000.0, 2)
    assert job["voxcpm_actual"]["code_tagliate"] == 1


def test_senza_chunk_samples_si_torna_a_un_job_per_capitolo(tmp_path,
                                                            monkeypatch):
    # Un worker che non manda le lunghezze: il lotto non si ritaglia a
    # occhio. Si rifanno i suoi capitoli uno per job, e i lotti successivi
    # non pagano piu' il tentativo.
    f = FintaSintesiLotto(con_campioni=False)
    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", f)
    monkeypatch.setenv("ABM_VOXCPM_JOBS", "1")
    monkeypatch.setenv("ABM_VOXCPM_BATCH_CHARS", "3")
    job = {}
    generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path, "job-1",
                                       set(), job=job)
    assert [c["chunks"] for c in f.chiamate] == [
        ["a", "b", "c"], ["a", "b"], ["c"], ["d", "e", "f"]]
    assert (tmp_path / "chunk_000002.pcm").read_bytes() == b"\x01" * 20
    assert not list(tmp_path.glob("lotto_*"))
    # Il job buttato e' stato fatturato: resta nell'audit.
    va = job["voxcpm_actual"]
    assert va["jobs"] == 4
    assert len(va["runpod"]) == 4


# --- capitoli lunghi a segmenti (13/10/2026, O0AqzrItdTxHV1LohYVEJQ) --------

def _piano_lungo(n, ci=0, fine=". "):
    return [{"chapter_index": ci, "text": f"Frase {i}{fine}"} for i in range(n)]


def test_capitolo_lungo_si_divide_in_segmenti_sotto_il_tetto():
    piano = _piano_lungo(2064)
    seg = chunk_reuse.voxcpm_segments(piano, 300)
    assert len(seg) == 7
    assert [p for _, p, _ in seg] == list(range(7))
    assert all(len(ix) <= 300 for _, _, ix in seg)
    # Contigui, in ordine, senza buchi ne' doppioni.
    assert [i for _, _, ix in seg for i in ix] == list(range(2064))


def test_il_taglio_cade_dopo_una_fine_di_frase():
    piano = _piano_lungo(20, fine=", ")
    piano[10]["text"] = "Fine della frase."
    seg = chunk_reuse.voxcpm_segments(piano, 15)
    assert [ix[0] for _, _, ix in seg] == [0, 11]


def test_senza_fine_di_frase_si_taglia_a_meta():
    seg = chunk_reuse.voxcpm_segments(_piano_lungo(20, fine=", "), 15)
    assert [len(ix) for _, _, ix in seg] == [10, 10]


def test_tetto_zero_e_capitoli_corti_restano_interi(monkeypatch):
    piano = _piano_lungo(5, ci=0) + _piano_lungo(400, ci=1)
    assert [(c, p) for c, p, _ in chunk_reuse.voxcpm_segments(piano, 0)] == [(0, 0), (1, 0)]
    monkeypatch.setenv("ABM_VOXCPM_SEGMENT_MAX_CHUNKS", "0")
    assert len(generation_engine._voxcpm_chapter_groups(piano, set())) == 2
    monkeypatch.setenv("ABM_VOXCPM_SEGMENT_MAX_CHUNKS", "300")
    gruppi = generation_engine._voxcpm_chapter_groups(piano, set())
    assert [g for g, _ in gruppi] == [(0, 0), (1, 0), (1, 1)]


def test_chiave_r2_del_segmento():
    assert generation_engine._voxcpm_chiave("j", (3, 0)) == "voxcpm/j/ch000003.pcm"
    assert generation_engine._voxcpm_chiave("j", (3, 2)) == "voxcpm/j/ch000003_p02.pcm"


def _scrivi(tmp_path, pieni, vuoti):
    for i in pieni:
        chunk_reuse.chunk_path(tmp_path, i, "pcm").write_bytes(b"xx")
    for i in vuoti:
        chunk_reuse.chunk_path(tmp_path, i, "pcm").write_bytes(b"")


def test_capitolo_intero_del_tetto_vecchio_si_riusa_intero(tmp_path, monkeypatch):
    # o5aJtd-4dKGpZIQyH5RaTg: capitoli da ~140 chunk consegnati in un pezzo
    # col tetto 300. A tetto 120 la testa del primo segmento varrebbe
    # riusabile e il secondo si rifarebbe: audio detto due volte.
    monkeypatch.setenv("ABM_VOXCPM_SEGMENT_MAX_CHUNKS", "120")
    piano = _piano_lungo(140)
    _scrivi(tmp_path, [0], range(1, 140))
    riusabili = chunk_reuse._voxcpm_reusable_indices(tmp_path, 140, "pcm", piano)
    assert riusabili == set(range(140))
    assert generation_engine._voxcpm_chapter_groups(piano, riusabili) == []


def test_segmento_il_cui_audio_sfora_non_si_riusa(tmp_path, monkeypatch):
    # Vecchio segmento [0, 200) consegnato, il resto mai partito: a tetto
    # nuovo il primo segmento non si tiene, perche' il suo file porta anche
    # l'audio dei chunk che il secondo rifarebbe.
    monkeypatch.setenv("ABM_VOXCPM_SEGMENT_MAX_CHUNKS", "120")
    piano = _piano_lungo(400)
    _scrivi(tmp_path, [0], range(1, 200))
    assert chunk_reuse._voxcpm_reusable_indices(tmp_path, 400, "pcm", piano) == set()


def test_riuso_per_segmento(tmp_path, monkeypatch):
    # Il primo segmento consegnato, il secondo perso a meta': si riusa solo
    # il primo, il capitolo non si rifa' intero.
    monkeypatch.setenv("ABM_VOXCPM_SEGMENT_MAX_CHUNKS", "300")
    piano = _piano_lungo(400)
    seg = chunk_reuse.voxcpm_segments(piano)
    primo, secondo = seg[0][2], seg[1][2]
    for posto, i in enumerate(primo):
        chunk_reuse.chunk_path(tmp_path, i, "pcm").write_bytes(b"xx" if posto == 0 else b"")
    chunk_reuse.chunk_path(tmp_path, secondo[0], "pcm").write_bytes(b"xx")
    riusabili = chunk_reuse._voxcpm_reusable_indices(tmp_path, len(piano), "pcm", piano)
    assert riusabili == set(primo)
    gruppi = generation_engine._voxcpm_chapter_groups(piano, riusabili)
    assert [g for g, _ in gruppi] == [(0, 1)]


def test_capitolo_lungo_un_job_per_segmento(tmp_path, sintesi_finta, monkeypatch):
    monkeypatch.setenv("ABM_VOXCPM_SEGMENT_MAX_CHUNKS", "3")
    piano = [{"chapter_index": 0, "text": f"Frase {i}."} for i in range(7)]
    pre = generation_engine._voxcpm_pre_pass(piano, VOCE, "+0%", tmp_path,
                                             "job-9", set())
    assert [len(c["chunks"]) for c in sintesi_finta.chiamate] == [2, 3, 2]
    assert [c["key"] for c in sintesi_finta.chiamate] == [
        "voxcpm/job-9/ch000000.pcm", "voxcpm/job-9/ch000000_p01.pcm",
        "voxcpm/job-9/ch000000_p02.pcm"]
    # L'audio di ogni segmento sta sul suo primo chunk; la concatenazione in
    # ordine dei file resta il capitolo intero.
    dimensioni = [os.path.getsize(tmp_path / f"chunk_{i:06d}.pcm") for i in range(7)]
    assert dimensioni == [4, 0, 6, 0, 0, 4, 0]
    assert sorted(pre) == list(range(7))


def test_il_lotto_dopo_parte_mentre_il_precedente_scarica(tmp_path, monkeypatch):
    # Anche a un job per volta: il primo capitolo lascia il posto a job
    # chiuso e "scarica" finche' il secondo non e' partito. Con un thread per
    # posto il secondo aspetterebbe la fine dello scaricamento, e il worker
    # resterebbe fermo oltre l'idle timeout dell'endpoint.
    secondo_partito = threading.Event()
    visto = []

    def sintesi(chunks, voice_id, dest_path, **kw):
        if chunks == ["a", "b"]:
            kw["posto"].lascia()                      # job chiuso
            visto.append(secondo_partito.wait(5))     # scaricamento
        else:
            secondo_partito.set()
        with open(dest_path, "wb") as f:
            f.write(b"\x11\x22")
        return {"sample_rate": 48000, "chars": 1, "audio_seconds": 1.0,
                "tts_seconds": 0.5, "jobs": 1, "redone": 0, "bounced": 0,
                "failed_chunks": 0, "bytes": 2, "runpod": []}

    monkeypatch.setattr(voxcpm_tts, "synthesize_chapter", sintesi)
    monkeypatch.setenv("ABM_VOXCPM_JOBS", "1")
    generation_engine._voxcpm_pre_pass(PIANO, VOCE, "+0%", tmp_path,
                                       "job-1", set())
    assert visto == [True]
