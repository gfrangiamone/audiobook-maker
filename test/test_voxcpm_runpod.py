"""Il ponte HTTP verso l'endpoint RunPod, con un doppio al posto della rete.

Il doppio e' una sessione finta che risponde da un copione: `post` e `get`
tirano fuori la prossima risposta preparata e annotano com'erano state
chiamate. Niente monkeypatch di `requests`, cosi' il test verifica il
contratto (che URL, che header, che corpo) e non l'implementazione.
"""
import json

import pytest

import voxcpm_catalog
import voxcpm_tts


class FintaRisposta:
    def __init__(self, status_code=200, body=None, text=""):
        self.status_code = status_code
        self._body = body if body is not None else {}
        self.text = text or json.dumps(self._body)

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise voxcpm_tts.requests.RequestException(f"HTTP {self.status_code}")


class FintaSessione:
    """Risponde dal copione e tiene il registro delle chiamate."""

    def __init__(self, post=None, get=None):
        self.copione_post = list(post or [])
        self.copione_get = list(get or [])
        self.post_fatte = []
        self.get_fatte = []

    def post(self, url, headers=None, json=None, timeout=None):
        self.post_fatte.append({"url": url, "headers": headers, "json": json})
        if not self.copione_post:
            raise AssertionError(f"POST non previsto: {url}")
        r = self.copione_post.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    def get(self, url, headers=None, timeout=None):
        self.get_fatte.append({"url": url, "headers": headers})
        if not self.copione_get:
            raise AssertionError(f"GET non previsto: {url}")
        r = self.copione_get.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture(autouse=True)
def endpoint_configurato(monkeypatch):
    monkeypatch.setenv("ABM_VOXCPM_ENDPOINT_ID", "ep-di-prova")
    monkeypatch.setenv("ABM_VOXCPM_API_KEY", "chiave-di-prova")
    # Altri file di test puntano `ABM_VOXCPM_CATALOG_DIR` a un catalogo finto
    # e ne invalidano la cache solo alla propria apertura, non alla chiusura:
    # senza questo reset, i test di questo file che leggono il catalogo vero
    # (`test_il_capitolo_inoltra_gli_avanzamenti` e affini) troverebbero,
    # a seconda dell'ordine di raccolta, la cache ancora sporca di quel
    # catalogo finto e senza le voci che qui servono.
    monkeypatch.delenv("ABM_VOXCPM_CATALOG_DIR", raising=False)
    voxcpm_catalog.invalidate_cache()


def dormi_finto(_secondi):
    """Sostituisce time.sleep: i test del backoff non devono durare come lui."""
    return None


def test_run_job_sottomette_e_raccoglie():
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-1"})],
        get=[FintaRisposta(body={"status": "IN_QUEUE"}),
             FintaRisposta(body={"status": "IN_PROGRESS"}),
             FintaRisposta(body={"status": "COMPLETED",
                                 "output": {"audio_seconds": 12.0}})],
    )
    out = voxcpm_tts.run_job({"input": {"action": "generate"}},
                             session=ses, sleep=dormi_finto, poll=0)
    assert out == {"audio_seconds": 12.0}
    assert ses.post_fatte[0]["url"] == "https://api.runpod.ai/v2/ep-di-prova/run"
    assert ses.get_fatte[0]["url"] == "https://api.runpod.ai/v2/ep-di-prova/status/job-1"


def test_non_usa_mai_runsync():
    # /runsync risponde 200 senza output quando il job supera la finestra
    # della richiesta, e il job continua a essere fatturato senza che nessuno
    # ne raccolga il risultato. Il primo job di una sessione la supera sempre.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-1"})],
        get=[FintaRisposta(body={"status": "COMPLETED", "output": {}})],
    )
    voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert all("runsync" not in c["url"] for c in ses.post_fatte)


def test_la_chiave_viaggia_nell_header_e_non_nel_corpo():
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-1"})],
        get=[FintaRisposta(body={"status": "COMPLETED", "output": {}})],
    )
    voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    head = ses.post_fatte[0]["headers"]
    assert head["Authorization"] == "Bearer chiave-di-prova"
    assert "chiave-di-prova" not in json.dumps(ses.post_fatte[0]["json"])


def test_submit_ritenta_sui_transitori():
    ses = FintaSessione(
        post=[FintaRisposta(status_code=503, text="scaling"),
              FintaRisposta(body={"id": "job-2"})],
        get=[FintaRisposta(body={"status": "COMPLETED", "output": {"ok": 1}})],
    )
    out = voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert out == {"ok": 1}
    assert len(ses.post_fatte) == 2


def test_submit_non_ritenta_sugli_errori_definitivi():
    # 401 non migliora riprovando: la chiave sbagliata resta sbagliata.
    ses = FintaSessione(post=[FintaRisposta(status_code=401, text="unauthorized")])
    with pytest.raises(voxcpm_tts.VoxcpmJobError) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert "401" in str(e.value)
    assert len(ses.post_fatte) == 1


def test_rimbalzo_riconosciuto_dal_job_fallito():
    # Il worker che respinge risponde con `error`, quindi RunPod marca FAILED:
    # il rimbalzo va riconosciuto QUI, non dove si legge un output riuscito.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-3"})],
        get=[FintaRisposta(body={
            "status": "FAILED",
            "output": {"error": "worker in spegnimento, rilanciare il job",
                       "engine_dead": True, "bounced": True}})],
    )
    with pytest.raises(voxcpm_tts.VoxcpmRimbalzato) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert e.value.ritentabile is True
    assert e.value.job_id == "job-3"


def test_rimbalzo_riconosciuto_anche_senza_il_campo_bounced():
    # `bounced` esiste solo dalle immagini nuove: il testo resta il criterio
    # di riserva, se no un endpoint vecchio scambia i rimbalzi per guasti.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-4"})],
        get=[FintaRisposta(body={
            "status": "FAILED",
            "output": {"error": "worker in spegnimento", "engine_dead": True}})],
    )
    with pytest.raises(voxcpm_tts.VoxcpmRimbalzato):
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)


def test_motore_compromesso_non_e_un_rimbalzo():
    # Il guasto vero: si ritenta, ma stringendo il batch. Confonderlo col
    # rimbalzo e' l'errore che costo' dieci job su tredici (§9.3).
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-5"})],
        get=[FintaRisposta(body={
            "status": "FAILED",
            "output": {"error": "motore compromesso: il worker si spegne",
                       "engine_dead": True, "failed_indices": [2, 3]}})],
    )
    with pytest.raises(voxcpm_tts.VoxcpmMotoreCompromesso) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert not isinstance(e.value, voxcpm_tts.VoxcpmRimbalzato)
    assert e.value.ritentabile is True


def _traceback_lungo(ultima_riga, frame="_denoise_ref"):
    """Un traceback del worker come lo manda `handler.py` (ultimi 4000
    caratteri): il frame e il tipo dell'eccezione stanno in fondo."""
    riempitivo = "\n".join(f'  File "/app/handler.py", line {i}, in _x'
                           for i in range(60))
    return (f"{riempitivo}\n  File \"/app/handler.py\", line 1044, in {frame}\n"
            f"    pcm = _denoiser()(raw)[OutputKeys.OUTPUT_PCM]\n{ultima_riga}")


def test_tipo_in_coda_al_traceback_decide_la_classificazione():
    # 04/10/2026: il messaggio tagliato ai primi 400 caratteri perdeva il
    # tipo dell'eccezione, e un OOM diventava un VoxcpmJobError nudo che
    # uccideva il libro invece di rifare il capitolo.
    tb = _traceback_lungo("torch.OutOfMemoryError: CUDA out of memory.",
                          frame="_qualcosa")
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-tb"})],
        get=[FintaRisposta(body={"status": "FAILED",
                                 "output": {"traceback": tb}})],
    )
    with pytest.raises(voxcpm_tts.VoxcpmMotoreCompromesso) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    # Il messaggio resta corto ma porta la coda, cioe' il tipo.
    assert "OutOfMemoryError" in str(e.value)
    assert len(str(e.value)) < 1000


def test_preparazione_della_voce_caduta_si_rifa():
    # Il campione e' quello dei capitoli gia' consegnati: se cade la sua
    # pulizia il guasto e' del worker, e il capitolo va rifatto.
    tb = _traceback_lungo("RuntimeError: qualcosa nella pipeline")
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-dn"})],
        get=[FintaRisposta(body={"status": "FAILED",
                                 "output": {"traceback": tb}})],
    )
    with pytest.raises(voxcpm_tts.VoxcpmMotoreCompromesso) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert e.value.ritentabile is True


def test_errore_generico_lungo_resta_non_ritentabile():
    tb = _traceback_lungo("ValueError: testo malformato", frame="_genera")
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-ve"})],
        get=[FintaRisposta(body={"status": "FAILED",
                                 "output": {"traceback": tb}})],
    )
    with pytest.raises(voxcpm_tts.VoxcpmJobError) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert type(e.value) is voxcpm_tts.VoxcpmJobError
    assert "ValueError" in str(e.value)


def test_errore_nell_output_di_un_job_completato():
    # Il worker puo' consegnare COMPLETED con `error` dentro: e' il caso
    # dell'upload fallito. Non e' audio, quindi non e' un successo.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-6"})],
        get=[FintaRisposta(body={"status": "COMPLETED",
                                 "output": {"error": "upload su presigned PUT fallito"}})],
    )
    with pytest.raises(voxcpm_tts.VoxcpmJobError) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert "upload" in str(e.value)


def test_upload_fallito_sul_worker_e_una_consegna_fallita():
    # 13/10/2026 (px7jGh66O_do_D6cd4cfUg): capitolo di 22 minuti sintetizzato,
    # PUT su R2 caduta, RunPod marca FAILED per via di `error`. L'uscita e'
    # quella di un capitolo riuscito, lunga: `error` cade nel mezzo che il
    # messaggio taglia, e il guasto diventava un VoxcpmJobError nudo.
    output = {"audio_seconds": 1352.93, "bytes": 129881120, "chars": 20855,
              "chunk_samples": list(range(500_000, 500_200)),
              "error": "upload su presigned PUT fallito: HTTP 503: SlowDown",
              "failed_indices": [], "worker": "bhjjuql5w9rq9y"}
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-up"})],
        get=[FintaRisposta(body={"status": "FAILED", "output": output})],
    )
    with pytest.raises(voxcpm_tts.VoxcpmConsegnaFallita) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert e.value.ritentabile is True
    assert "SlowDown" in str(e.value)


def test_configurazione_s3_mancante_resta_non_ritentabile():
    # Rifare il capitolo non aggiunge le ABM_S3_* sull'endpoint.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-cf"})],
        get=[FintaRisposta(body={"status": "FAILED", "output": {
            "error": "'s3.key' richiesto ma configurazione S3 incompleta, "
                     "mancano: ABM_S3_BUCKET"}})],
    )
    with pytest.raises(voxcpm_tts.VoxcpmJobError) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert type(e.value) is voxcpm_tts.VoxcpmJobError


def test_residuo_di_avanzamento_su_failed_non_declassa_il_guasto():
    # F1 (review finale): se il worker muore senza mai scrivere l'esito
    # (OOM, segfault, kill), l'SDK non manda l'esito finale e il record
    # RunPod conserva l'ultima riga d'avanzamento dentro `output`. Letta
    # com'e', quella riga (non vuota) scavalca `st["error"]` — la sola
    # stringa che porti "cuda" — e il guasto ritentabile si declassa a un
    # VoxcpmJobError nudo che il ciclo di `synthesize_chapter` non cattura.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-18"})],
        get=[FintaRisposta(body={
            "status": "FAILED",
            "error": "CUDA out of memory: il worker e' morto senza rispondere",
            "output": {"phase": "generate", "chunks_done": 3,
                       "chunks_total": 8}})],
    )
    with pytest.raises(voxcpm_tts.VoxcpmMotoreCompromesso) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert "CUDA out of memory" in str(e.value)


def test_residuo_di_avanzamento_su_completed_non_e_un_esito():
    # Lo stesso residuo su COMPLETED non deve passare per un esito riuscito:
    # gli manca tutto cio' che un esito vero porta (`failed_indices`,
    # `audio_b64`, `chunks`), e restituirlo tale e quale ingannerebbe il
    # chiamante che lo scambia per un capitolo consegnato.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-19"})],
        get=[FintaRisposta(body={
            "status": "COMPLETED",
            "output": {"phase": "generate", "chunks_done": 8,
                       "chunks_total": 8}})],
    )
    out = voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert "chunks_done" not in out
    assert "chunks_total" not in out
    assert "phase" not in out


def test_output_di_errore_vero_con_campi_di_avanzamento_non_si_scarta():
    # Guardia di regressione: un `output` di errore vero (quello che porta
    # `engine_dead`/`bounced`) deve continuare a essere letto per intero
    # anche se porta pure `chunks_done`/`chunks_total` residui — il
    # predicato di F1 guarda `error` per primo apposta, e non deve poter
    # affamare la diagnostica che il commento sopra `dettaglio` difende.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-20"})],
        get=[FintaRisposta(body={
            "status": "FAILED",
            "output": {"error": "motore compromesso: cuda error",
                       "engine_dead": True, "bounced": True,
                       "chunks_done": 3, "chunks_total": 8}})],
    )
    with pytest.raises(voxcpm_tts.VoxcpmRimbalzato) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert "cuda error" in str(e.value)


def test_coda_satura_non_e_ritentabile():
    # Mai passato per IN_PROGRESS entro il tetto di coda: l'endpoint e' saturo,
    # non lento. Rimettersi in fila non aiuta nessuno.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-7"})],
        get=[FintaRisposta(body={"status": "IN_QUEUE"}) for _ in range(50)],
        # il cancel a fine attesa
    )
    ses.copione_post.append(FintaRisposta(body={"status": "CANCELLED"}))
    orologio = iter([0.0] + [float(i) for i in range(1, 200)])
    with pytest.raises(voxcpm_tts.VoxcpmCodaSatura) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto,
                           poll=0, queue_timeout=10, clock=lambda: next(orologio))
    assert e.value.ritentabile is False


def test_job_partito_e_mai_finito_si_cancella():
    # Un job che avanza ma non chiude entro il tetto: si cancella (RunPod
    # fattura a secondi finche' gira) e si segnala come ritentabile.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-8"})],
        get=[FintaRisposta(body={"status": "IN_PROGRESS"}) for _ in range(50)],
    )
    ses.copione_post.append(FintaRisposta(body={"status": "CANCELLED"}))
    orologio = iter([0.0] + [float(i) for i in range(1, 200)])
    with pytest.raises(voxcpm_tts.VoxcpmBloccato) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto,
                           poll=0, timeout=10, clock=lambda: next(orologio))
    assert e.value.ritentabile is True
    assert ses.post_fatte[-1]["url"].endswith("/cancel/job-8")


def test_un_transitorio_di_rete_sul_polling_non_uccide_il_job():
    # Il job sull'endpoint vive per conto suo: una GET che non passa e' un
    # problema nostro, e abbandonarlo lascerebbe una GPU accesa e pagata.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-9"})],
        get=[voxcpm_tts.requests.RequestException("connessione persa"),
             FintaRisposta(body={"status": "COMPLETED", "output": {"ok": 2}})],
    )
    out = voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert out == {"ok": 2}


def test_endpoint_non_configurato(monkeypatch):
    monkeypatch.setenv("ABM_VOXCPM_ENDPOINT_ID", "")
    with pytest.raises(voxcpm_tts.VoxcpmJobError):
        voxcpm_tts.run_job({"input": {}}, session=FintaSessione(),
                           sleep=dormi_finto, poll=0)


def test_cancel_job_non_esplode_se_la_rete_cade():
    # Si cancella nel `finally` di percorsi che stanno gia' fallendo: farlo
    # esplodere sostituirebbe l'errore vero con uno di rete.
    ses = FintaSessione(post=[voxcpm_tts.requests.RequestException("giu'")])
    voxcpm_tts.cancel_job("job-x", session=ses)   # non solleva


def test_timed_out_e_bloccato_non_un_generico_non_ritentabile():
    # TIMED_OUT lo chiude RunPod, non il worker: e' "partito e mai arrivato",
    # cioe' VoxcpmBloccato — non un VoxcpmJobError semplice che verrebbe letto
    # come non ritentabile mentre l'unica riga non ritentabile di §9.4 e'
    # VoxcpmCodaSatura.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-10"})],
        get=[FintaRisposta(body={"status": "TIMED_OUT", "output": {}})],
    )
    ses.copione_post.append(FintaRisposta(body={"status": "CANCELLED"}))
    with pytest.raises(voxcpm_tts.VoxcpmBloccato) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert e.value.ritentabile is True


def test_cancelled_dal_lato_runpod_e_bloccato():
    # Stesso discorso di TIMED_OUT: un CANCELLED letto da /status arriva da
    # fuori (dashboard, un altro processo), non dal nostro `cancel_job`.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-11"})],
        get=[FintaRisposta(body={"status": "CANCELLED", "output": {}})],
    )
    ses.copione_post.append(FintaRisposta(body={"status": "CANCELLED"}))
    with pytest.raises(voxcpm_tts.VoxcpmBloccato) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert e.value.ritentabile is True


def test_execution_timeout_di_runpod_e_bloccato():
    # 24/09/2026: l'Execution Timeout dell'endpoint (600 s) ha chiuso a meta'
    # un capitolo lungo, e RunPod lo riporta FAILED con la sola stringa
    # "executionTimeout exceeded". Letto come VoxcpmJobError nudo uccideva il
    # libro intero con rimborso; e' invece "partito e mai arrivato", come
    # TIMED_OUT.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-21"})],
        get=[FintaRisposta(body={"status": "FAILED",
                                 "error": "executionTimeout exceeded"})],
    )
    ses.copione_post.append(FintaRisposta(body={"status": "CANCELLED"}))
    with pytest.raises(voxcpm_tts.VoxcpmBloccato) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert e.value.ritentabile is True
    assert "executionTimeout" in str(e.value)


def test_failed_con_esito_completo_porta_il_motivo_di_runpod():
    # 12/12/2026 (o5aJtd-4dKGpZIQyH5RaTg): capitolo di 52 minuti, FAILED con
    # l'esito intero del worker e senza `error`. Il motivo di RunPod veniva
    # scartato e il VoxcpmJobError nudo uccideva il libro: ora resta nel
    # messaggio e il capitolo si ritenta.
    esito = {"audio_seconds": 3139.21, "bytes": 301363996,
             "chunk_samples": list(range(300)), "worker": "w1"}
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-22"})],
        get=[FintaRisposta(body={"status": "FAILED", "output": esito,
                                 "error": "executionTimeout exceeded"})],
    )
    ses.copione_post.append(FintaRisposta(body={"status": "CANCELLED"}))
    with pytest.raises(voxcpm_tts.VoxcpmBloccato) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert "| runpod: executionTimeout exceeded" in str(e.value)


def test_failed_con_esito_che_lamenta_resta_del_worker():
    # Un `error` del worker decide lui: la regola nuova non lo scavalca.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-23"})],
        get=[FintaRisposta(body={"status": "FAILED",
                                 "output": {"error": "leve di stop: x"},
                                 "error": "qualcosa"})],
    )
    ses.copione_post.append(FintaRisposta(body={"status": "CANCELLED"}))
    with pytest.raises(voxcpm_tts.VoxcpmJobError) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert not isinstance(e.value, voxcpm_tts.VoxcpmBloccato)
    assert "runpod:" not in str(e.value)


def test_il_job_porta_un_execution_timeout_oltre_il_tetto_del_client():
    # Senza `policy` vale l'Execution Timeout della console, che puo' stare
    # sotto il tetto del client e uccidere il job prima che il client lo
    # consideri bloccato. Il margine lascia scattare per primo il tetto del
    # client, che cancella il job da se' e sa di doverlo rifare.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-22"})],
        get=[FintaRisposta(body={"status": "COMPLETED", "output": {}})],
    )
    payload = {"input": {"action": "generate"}}
    voxcpm_tts.run_job(payload, session=ses, sleep=dormi_finto, poll=0,
                       timeout=1800)
    corpo = ses.post_fatte[0]["json"]
    assert corpo["input"] == {"action": "generate"}
    assert corpo["policy"]["executionTimeout"] == int(
        (1800 + voxcpm_tts._EXEC_TIMEOUT_MARGINE_S) * 1000)
    # Il payload del chiamante non si tocca: `synthesize_chapter` lo rilegge.
    assert "policy" not in payload


def test_il_tetto_di_esecuzione_segue_l_ambiente(monkeypatch):
    monkeypatch.setenv("ABM_VOXCPM_JOB_TIMEOUT_S", "3600")
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-23"})],
        get=[FintaRisposta(body={"status": "COMPLETED", "output": {}})],
    )
    voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert ses.post_fatte[0]["json"]["policy"]["executionTimeout"] == int(
        (3600 + voxcpm_tts._EXEC_TIMEOUT_MARGINE_S) * 1000)


def test_status_401_non_ritenta_e_non_e_ritentabile():
    # Come per la sottomissione: una chiave revocata resta revocata, e
    # rimettersi ad aspettare fino al tetto di coda o di esecuzione la
    # travestirebbe da "job bloccato" ritentabile mentre non lo e'.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-12"})],
        get=[FintaRisposta(status_code=401, text="unauthorized")],
    )
    ses.copione_post.append(FintaRisposta(body={"status": "CANCELLED"}))
    with pytest.raises(voxcpm_tts.VoxcpmJobError) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert "401" in str(e.value)
    assert e.value.ritentabile is False
    assert len(ses.get_fatte) == 1


def test_status_503_sul_polling_continua_a_sondare():
    # Stesso criterio di `_submit`: un 503 sul polling e' del server che
    # scala, non del job. Non deve ne' uccidere il job ne' consumare il
    # tetto di esecuzione come farebbe un errore definitivo.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-13"})],
        get=[FintaRisposta(status_code=503, text="scaling"),
             FintaRisposta(body={"status": "COMPLETED", "output": {"ok": 3}})],
    )
    out = voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert out == {"ok": 3}


_PAGINA_PROXY = ('<!doctype html>\n<!--[if lt IE 7]> <html class="no-js ie6 oldie" '
                 'lang="en-US"> <![endif]-->')


def test_status_409_html_del_proxy_continua_a_sondare():
    # MO-YBYqLqmjA7sopBfmUuA (25/11/2026): un 409 con la pagina HTML del
    # proxy davanti all'API faceva fallire il libro come errore definitivo.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-14"})],
        get=[FintaRisposta(status_code=409, text=_PAGINA_PROXY),
             FintaRisposta(status_code=409, text=_PAGINA_PROXY),
             FintaRisposta(body={"status": "COMPLETED", "output": {"ok": 4}})],
    )
    out = voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert out == {"ok": 4}


def test_pagina_del_proxy_che_non_passa_resta_un_errore(monkeypatch):
    monkeypatch.setattr(voxcpm_tts, "_BORDO_HTML_MAX", 3)
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-15"})],
        get=[FintaRisposta(status_code=403, text=_PAGINA_PROXY) for _ in range(4)],
    )
    ses.copione_post.append(FintaRisposta(body={"status": "CANCELLED"}))
    with pytest.raises(voxcpm_tts.VoxcpmJobError) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert "403" in str(e.value)
    assert len(ses.get_fatte) == 4


def test_il_conto_delle_pagine_del_proxy_riparte_dopo_un_json(monkeypatch):
    monkeypatch.setattr(voxcpm_tts, "_BORDO_HTML_MAX", 2)
    html = lambda: FintaRisposta(status_code=409, text=_PAGINA_PROXY)
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-16"})],
        get=[html(), html(), FintaRisposta(body={"status": "IN_QUEUE"}),
             html(), html(),
             FintaRisposta(body={"status": "COMPLETED", "output": {"ok": 5}})],
    )
    out = voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert out == {"ok": 5}


def test_on_queue_che_esplode_cancella_il_job_e_rilancia_l_originale():
    # Qualunque eccezione che non sia il successo lascia un job in volo, e va
    # cancellato prima di rilanciare: farlo dopo (o non farlo) lascerebbe una
    # GPU accesa e pagata anche se l'eccezione non c'entra con la rete.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-14"})],
        get=[FintaRisposta(body={"status": "IN_QUEUE"})],
    )
    ses.copione_post.append(FintaRisposta(body={"status": "CANCELLED"}))

    def esplodi(_secondi_in_coda):
        raise RuntimeError("callback della UI in errore")

    with pytest.raises(RuntimeError, match="callback della UI in errore"):
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto,
                           poll=0, on_queue=esplodi)
    assert ses.post_fatte[-1]["url"].endswith("/cancel/job-14")


def test_submit_risposta_senza_id_non_esplode_con_keyerror():
    # Un 2xx senza un `id` valido non e' un KeyError da lasciar risalire: e'
    # un job mai sottomesso, e Task 7 lo deve poter riconoscere come tale.
    ses = FintaSessione(post=[FintaRisposta(body={"non": "ha un id"})])
    with pytest.raises(voxcpm_tts.VoxcpmJobError):
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)


def test_submit_non_dorme_dopo_l_ultimo_tentativo():
    # L'ultimo tentativo fallito non deve aspettare per niente: non c'e' un
    # tentativo successivo a giustificare il backoff.
    chiamate_sleep = []

    def conta_sleep(secondi):
        chiamate_sleep.append(secondi)

    ses = FintaSessione(
        post=[FintaRisposta(status_code=503, text="scaling")
              for _ in range(voxcpm_tts._SUBMIT_RETRIES)],
    )
    with pytest.raises(voxcpm_tts.VoxcpmJobError):
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=conta_sleep, poll=0)
    assert len(chiamate_sleep) == voxcpm_tts._SUBMIT_RETRIES - 1


def test_submit_resiste_a_un_intoppo_di_rete_lungo():
    # 15/09/2026: un'interruzione TLS piu' lunga dei sette secondi di allora
    # (quattro prove a 1+2+4 s) ha ucciso un libro all'86%. Sei cadute
    # consecutive devono restare dentro il budget, e la pausa deve salire
    # fino al tetto invece di restare ai due secondi iniziali.
    pause = []
    ses = FintaSessione(
        post=[voxcpm_tts.requests.RequestException("EOF in violation of protocol")
              for _ in range(6)] + [FintaRisposta(body={"id": "job-9"})],
        get=[FintaRisposta(body={"status": "COMPLETED", "output": {"ok": 1}})],
    )
    out = voxcpm_tts.run_job({"input": {}}, session=ses, sleep=pause.append,
                             poll=0)
    assert out == {"ok": 1}
    assert len(ses.post_fatte) == 7
    assert pause[:6] == [2.0, 4.0, 8.0, 16.0, 32.0, 60.0]
    # Minuti di resistenza, non secondi: e' il punto della modifica.
    assert sum(pause[:6]) > 120


def test_submit_esaurito_ha_un_tipo_suo():
    # Il tipo e' il contratto: `synthesize_chapter` risottomette il capitolo
    # solo se riconosce «non e' mai partito», e da un `VoxcpmJobError` nudo
    # non lo puo' dedurre.
    ses = FintaSessione(
        post=[FintaRisposta(status_code=503, text="scaling")
              for _ in range(voxcpm_tts._SUBMIT_RETRIES)])
    with pytest.raises(voxcpm_tts.VoxcpmSottomissioneFallita) as e:
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto,
                           poll=0)
    assert e.value.ritentabile is True
    assert "sottomissione" in str(e.value)


def test_annullamento_e_osservato_a_tick_brevi_non_dopo_poll_s():
    # Review finale, Important F3: prima `cancelled()` era controllato solo
    # fra un poll e l'altro (mai DENTRO il sonno di `poll_s`), quindi un
    # `poll_s` lungo (o un `job_timeout_s` di minuti) teneva un cancel
    # dell'utente in sospeso fino al prossimo giro. Con `poll=30` un fix che
    # dormisse i 30s tutti d'un fiato farebbe scadere lo script GET (uno solo
    # previsto) o comunque non si accorgerebbe dell'annullamento se non dopo
    # l'intera attesa: qui deve bastare qualche tick da 1s.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-15"})],
        get=[FintaRisposta(body={"status": "IN_QUEUE"})],
    )
    ses.copione_post.append(FintaRisposta(body={"status": "CANCELLED"}))

    tick_sleeps = []

    def sleep_che_conta(secondi):
        tick_sleeps.append(secondi)

    def cancellato():
        # Falso al primo controllo (subito dopo il poll IN_QUEUE): il cancel
        # arriva mentre si dorme, non prima.
        return len(tick_sleeps) >= 2

    with pytest.raises(voxcpm_tts.VoxcpmAnnullato):
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=sleep_che_conta,
                           poll=30, cancelled=cancellato)
    # Ogni tick e' al piu' 1s: non si e' dormito 30s tutti insieme prima di
    # accorgersi dell'annullamento.
    assert all(s <= 1.0 for s in tick_sleeps)
    # Pochi tick (2), non l'intero poll_s (che ne richiederebbe 30 da 1s).
    assert len(tick_sleeps) < 5
    assert ses.post_fatte[-1]["url"].endswith("/cancel/job-15")


def test_annullamento_gia_vero_non_fa_nemmeno_un_poll():
    # Se cancelled() e' gia' vero all'ingresso (fra una sottomissione e la
    # successiva, con la GET ancora da fare), non ha senso spendere quel poll:
    # si cancella e si esce subito.
    ses = FintaSessione(post=[FintaRisposta(body={"id": "job-16"})])
    ses.copione_post.append(FintaRisposta(body={"status": "CANCELLED"}))
    with pytest.raises(voxcpm_tts.VoxcpmAnnullato):
        voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto,
                           poll=0, cancelled=lambda: True)
    assert ses.get_fatte == []
    assert ses.post_fatte[-1]["url"].endswith("/cancel/job-16")


def test_senza_cancelled_il_comportamento_non_cambia():
    # Compatibilita': tutte le chiamate esistenti non passano `cancelled`, e
    # devono continuare a funzionare esattamente come prima (nessun controllo,
    # nessun tick).
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-17"})],
        get=[FintaRisposta(body={"status": "COMPLETED", "output": {"ok": 9}})],
    )
    out = voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0)
    assert out == {"ok": 9}


def test_cancel_job_logga_se_la_cancellazione_non_e_confermata(caplog):
    # Non deve sollevare (e' best-effort), ma deve lasciare traccia: un
    # cancel non confermato e' un job che magari continua a girare e pagare.
    ses = FintaSessione(post=[FintaRisposta(status_code=404, text="not found")])
    with caplog.at_level("WARNING"):
        voxcpm_tts.cancel_job("job-y", session=ses)   # non solleva
    assert "404" in caplog.text
    assert "chiave-di-prova" not in caplog.text


def test_un_parziale_muove_la_callback_e_il_polling_continua():
    # La regressione peggiore di tutta la modifica: un `output` parziale letto
    # come esito chiuderebbe il job a meta' e consegnerebbe un capitolo
    # inesistente. L'uscita resta governata dai soli stati terminali.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-1"})],
        get=[FintaRisposta(body={"status": "IN_PROGRESS",
                                 "output": {"phase": "generate",
                                            "chunks_done": 3,
                                            "chunks_total": 8}}),
             FintaRisposta(body={"status": "IN_PROGRESS",
                                 "output": {"phase": "deliver",
                                            "chunks_done": 8,
                                            "chunks_total": 8}}),
             FintaRisposta(body={"status": "COMPLETED",
                                 "output": {"audio_seconds": 42.0,
                                            "failed_indices": []}})],
    )
    viste = []
    out = voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto,
                             poll=0, on_progress=viste.append)
    assert out == {"audio_seconds": 42.0, "failed_indices": []}
    assert viste == [{"phase": "generate", "chunks_done": 3, "chunks_total": 8},
                     {"phase": "deliver", "chunks_done": 8, "chunks_total": 8}]


@pytest.mark.parametrize("parziale", [
    None,                                        # nessun output
    {"chunks_done": 3},                          # senza denominatore
    {"chunks_done": 3, "chunks_total": 0},       # denominatore vuoto
    {"chunks_done": -1, "chunks_total": 8},      # conteggio assurdo
    {"chunks_done": "3", "chunks_total": "8"},   # numeri che non lo sono
    {"chunks_done": True, "chunks_total": 8},    # bool: e' un int, ma escluso
    [1, 2, 3],                                   # nemmeno un dizionario
])
def test_un_parziale_malformato_si_ignora_in_silenzio(parziale):
    # Un worker di un'altra versione non e' un errore da propagare: e' un
    # worker che non conosce questo canale, e la barra deve solo restare
    # ferma.
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-1"})],
        get=[FintaRisposta(body={"status": "IN_PROGRESS",
                                 "output": parziale}),
             FintaRisposta(body={"status": "COMPLETED", "output": {}})],
    )
    viste = []
    voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto, poll=0,
                       on_progress=viste.append)
    assert viste == []


def test_una_callback_che_esplode_non_si_porta_via_il_capitolo(caplog):
    # Politica di `_riga_costo`: un di piu' che si rompe non deve mai
    # sostituire l'esito vero, ne' cancellare una GPU gia' pagata. Ma deve
    # lasciare traccia, come ogni altro best-effort in questo modulo.
    def scoppia(_riga):
        raise RuntimeError("la barra e' sparita")

    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-1"})],
        get=[FintaRisposta(body={"status": "IN_PROGRESS",
                                 "output": {"phase": "generate",
                                            "chunks_done": 1,
                                            "chunks_total": 4}}),
             FintaRisposta(body={"status": "COMPLETED",
                                 "output": {"audio_seconds": 1.0}})],
    )
    with caplog.at_level("WARNING"):
        out = voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto,
                                 poll=0, on_progress=scoppia)
    assert out == {"audio_seconds": 1.0}
    assert "job-1" in caplog.text


def test_senza_callback_il_comportamento_non_cambia():
    ses = FintaSessione(
        post=[FintaRisposta(body={"id": "job-1"})],
        get=[FintaRisposta(body={"status": "IN_PROGRESS",
                                 "output": {"phase": "generate",
                                            "chunks_done": 1,
                                            "chunks_total": 4}}),
             FintaRisposta(body={"status": "COMPLETED",
                                 "output": {"audio_seconds": 1.0}})],
    )
    out = voxcpm_tts.run_job({"input": {}}, session=ses, sleep=dormi_finto,
                             poll=0)
    assert out == {"audio_seconds": 1.0}


def _sessione_di_un_capitolo(parziali):
    """Un job che pubblica `parziali` e poi consegna un capitolo sano.

    `audio_b64` non puo' essere la stringa vuota: `_consegna` la tratta come
    "nessun audio" (§9.4) e farebbe fallire la consegna a prescindere
    dall'avanzamento, che e' cio' che questi test vogliono osservare.
    """
    return FintaSessione(
        post=[FintaRisposta(body={"id": "job-1"})],
        get=[FintaRisposta(body={"status": "IN_PROGRESS", "output": p})
             for p in parziali]
            + [FintaRisposta(body={"status": "COMPLETED",
                                   "output": {"failed_indices": [],
                                              "sample_rate": 48000,
                                              "chars": 3,
                                              "audio_seconds": 1.0,
                                              "tts_seconds": 0.5,
                                              "audio_b64": "AAA="}})],
    )


def test_il_capitolo_inoltra_gli_avanzamenti(tmp_path, monkeypatch):
    monkeypatch.setattr(voxcpm_tts, "clone_block",
                        lambda voice_id: {"voice_latents": "AAAA"})
    ses = _sessione_di_un_capitolo(
        [{"phase": "warmup", "chunks_done": 0, "chunks_total": 2},
         {"phase": "generate", "chunks_done": 2, "chunks_total": 2}])
    viste = []
    voxcpm_tts.synthesize_chapter(
        ["uno", "due"], "voxcpm:v2:it-IT/Alessia",
        str(tmp_path / "ch.pcm"), session=ses, sleep=dormi_finto,
        on_progress=viste.append)
    assert [r["phase"] for r in viste] == ["warmup", "generate"]


def test_l_interruttore_spegne_l_inoltro(tmp_path, monkeypatch):
    # `ABM_VOXCPM_PROGRESS=0` riporta la barra al comportamento di prima
    # senza toccare l'immagine sulla GPU.
    monkeypatch.setenv("ABM_VOXCPM_PROGRESS", "0")
    monkeypatch.setattr(voxcpm_tts, "clone_block",
                        lambda voice_id: {"voice_latents": "AAAA"})
    ses = _sessione_di_un_capitolo(
        [{"phase": "generate", "chunks_done": 1, "chunks_total": 2}])
    viste = []
    voxcpm_tts.synthesize_chapter(
        ["uno", "due"], "voxcpm:v2:it-IT/Alessia",
        str(tmp_path / "ch.pcm"), session=ses, sleep=dormi_finto,
        on_progress=viste.append)
    assert viste == []
