"""Pocket TTS (Kyutai) — motore a chunk diretto sul worker abm-pocket-worker.

Il worker gira su un VPS a canone fisso (repo gfrangiamone/abm-pocket-worker):
una chiamata `POST /v1/synthesize` per chunk, risposta PCM 16-bit mono a
24 kHz quando il chunk e' pronto. Il worker normalizza il testo (numeri,
date, sigle) e tiene le voci di riferimento di ABM (`voxcpm2/voci_inventate`)
come stati gia' calcolati per il modello di ogni lingua: la voce
`pocket:v1:de-DE/Franziska` diventa `de-DE/Franziska` sul worker.

Il worker serve un libro alla volta, una lingua alla volta: un libro si
dichiara (`BookTicket`, id = job di ABM) e aspetta il suo turno in coda; i
chunk di un libro che non e' di turno tornano con 423 e la stima di attesa.
Per l'utente e' il modello «lento» a prezzo basso, MODEL_LABEL.

Due usi, decisi dalla tariffa `ABM_POCKET_RATE_EUR_PER_MCHAR`:
- > 0 (default 11 EUR per milione di caratteri): motore a pagamento per tutti,
  mai gratuito, con un minimo per libro (`ABM_POCKET_MIN_PRICE_EUR`);
- 0: solo per il catalogo dei libri gratuiti (istanze locali), prezzo zero.
Il motore si accende con `ABM_POCKET_URL` + `ABM_POCKET_TOKEN`. Dal 02/12/2026
il modello a pagamento lo serve Pocket solo con `ABM_BATCH_ENGINE=pocket`
(default: VoxCPM in batch, `voice_utils.batch_engine`); i job gia' registrati
finiscono comunque qui.
L'emozione non si applica. La velocita' del pannello la applica ABM, con un
`atempo` sul PCM di ogni chunk appena arriva: il worker legge sempre al ritmo
della voce, come le clip d'ascolto (richiesta utente, 17/11/2026).
"""
import os
import threading
import time

import requests

from env_utils import env_float, env_int, env_str
import ffmpeg_tools
import pocket_catalog
import pricing_common as _pricing
import retry_util as _retry
from slot_gate import SlotGate
from text_reflow import spoken_title_prefix
from voice_utils import POCKET_VOICE_PREFIX, batch_engine, is_pocket_voice, rate_speed_factor

MODEL_ID = pocket_catalog.MODEL_ID
MODEL_LABEL = pocket_catalog.MODEL_LABEL
SAMPLE_RATE = 24000                 # nativo del worker, fisso
CHUNK_MAX_CHARS = 280               # come VoxCPM: frasi brevi, meno parole saltate
_CHUNK_MIN_CHARS = 80
_CHUNK_CEIL_CHARS = 1000            # POCKET_MAX_CHUNK_CHARS del worker
# Modo catalogo (tariffa 0): sotto il centesimo il prezzo zero e' gratuito
# per `free_result`.
FREE_THRESHOLD_EUR = 0.01
# Il worker tiene il chunk in coda finche' non tocca a lui (POCKET_SYNC_TIMEOUT_S,
# 900 s): l'attesa HTTP la supera di poco. La connessione invece o c'e' in
# pochi secondi o il VPS non e' raggiungibile.
_HTTP_TIMEOUT_S = 960
_CONNECT_TIMEOUT_S = 30
_QUEUE_HTTP_TIMEOUT_S = 30
# La stima di consegna sta dentro la stima di prezzo: un worker lento non
# deve rallentarla, meglio nessuna data.
_ETA_HTTP_TIMEOUT_S = 5
# Attesa fra due controlli del turno: un quarto dell'attesa stimata, entro
# questi limiti (il worker tiene in coda un libro che si fa vivo entro 600 s).
_TURN_POLL_MIN_S = 15
_TURN_POLL_MAX_S = 120
_CANCEL_CHECK_S = 5

_gate = SlotGate(lambda: max_concurrency())


def base_url():
    return env_str("ABM_POCKET_URL").rstrip("/")


def api_token():
    return env_str("ABM_POCKET_TOKEN")


def is_available():
    """True sse indirizzo e token del worker sono configurati."""
    return bool(base_url() and api_token())


def max_concurrency():
    """Chunk in volo verso il worker su tutto il processo. Floor a 1."""
    return max(1, env_int("ABM_POCKET_MAX_CONCURRENCY", 32))


def per_job_concurrency():
    """Chunk in volo per singolo job: il worker ha un processo per vCPU (16)."""
    return max(1, env_int("ABM_POCKET_PER_JOB_CONCURRENCY", 16))


def attempts():
    """Tentativi per gli errori del chunk sul worker (429, 5xx del worker,
    risposta senza audio). Il worker irraggiungibile non li consuma:
    `outage_wait_s()`."""
    return max(1, env_int("ABM_POCKET_ATTEMPTS", 5))


def outage_wait_s():
    """Quanto un chunk aspetta che il worker torni raggiungibile (rete giu',
    riavvio, proxy senza worker) prima di dare il motore per spento: il job
    fallisce col rimborso, mai un chunk muto."""
    return max(60, env_int("ABM_POCKET_OUTAGE_WAIT_S", 1800))


def free_slots():
    return _gate.free()


def slot(timeout=None):
    return _gate.slot(timeout=timeout, what="Pocket concurrency slot")


def chunk_max_chars():
    """Cap caratteri/chunk (ABM_POCKET_CHUNK_CHARS), entro il limite del worker."""
    val = env_int("ABM_POCKET_CHUNK_CHARS", CHUNK_MAX_CHARS)
    return max(_CHUNK_MIN_CHARS, min(_CHUNK_CEIL_CHARS, val))


def free_threshold_eur():
    """Soglia di gratuita': zero sul motore a pagamento (mai gratis), il
    centesimo nel modo catalogo."""
    return FREE_THRESHOLD_EUR if not is_paid() else 0.0


def rate_eur_per_mchar():
    """Tariffa all'utente in EUR per milione di caratteri; 0 = modo catalogo."""
    return max(0.0, env_float("ABM_POCKET_RATE_EUR_PER_MCHAR", 11.0))


def min_price_eur():
    """Prezzo minimo di un libro sul motore a pagamento."""
    return max(0.0, env_float("ABM_POCKET_MIN_PRICE_EUR", 0.50))


def is_paid():
    """True se il motore e' a pagamento (tariffa > 0), False nel modo catalogo."""
    return rate_eur_per_mchar() > 0


def is_selected():
    """True se «ABM TTS (batch)» lo serve Pocket (`ABM_BATCH_ENGINE=pocket`)."""
    return batch_engine() == "pocket"


def is_offered():
    """True se il motore va mostrato agli utenti: configurato, a pagamento e
    scelto per il modello batch. Nel modo catalogo resta disponibile solo a
    chi conosce gli id voce."""
    return is_available() and is_paid() and is_selected()


def accepts_new_jobs():
    """Gate degli ingressi HTTP: configurato e scelto per il modello batch, o
    in modo catalogo (tariffa 0, qualunque sia il motore del batch). I job gia'
    registrati non passano di qui e finiscono comunque."""
    return is_available() and (is_selected() or not is_paid())


def priority():
    """Priorita' dei libri di questa istanza nella coda del worker: la
    produzione (10) passa davanti al catalogo (0, istanze locali)."""
    return env_int("ABM_POCKET_PRIORITY", 10)


def max_queue_wait_s():
    """Attesa massima del turno in coda prima di dare il libro per perso."""
    return max(60, env_int("ABM_POCKET_MAX_QUEUE_WAIT_S", 48 * 3600))


def parse_voice_id(voice_id):
    """('v1', 'it-IT', 'Chiara') da 'pocket:v1:it-IT/Chiara'; ValueError altrimenti."""
    if not is_pocket_voice(voice_id):
        raise ValueError(f"Invalid Pocket voice ID: {voice_id!r}")
    model_key, _, ref = voice_id[len(POCKET_VOICE_PREFIX):].partition(":")
    locale, _, name = ref.partition("/")
    if model_key != MODEL_ID or len(locale) != 5 or locale[2] != "-" or not name:
        raise ValueError(f"Invalid Pocket voice ID: {voice_id!r} "
                         f"(expected 'pocket:{MODEL_ID}:<ll-CC>/<Nome>')")
    return model_key, locale, name


def voice_language(voice_id):
    """Lingua a due lettere della voce ('de' da 'pocket:v1:de-DE/Franziska')."""
    return parse_voice_id(voice_id)[1][:2].lower()


def compute_user_price_eur(chars, language=None):
    """Prezzo per `chars` caratteri, stessa forma degli altri motori.

    A pagamento: tariffa piatta per carattere in ogni lingua (il VPS ha un
    canone fisso: nessun costo a carattere, `cost_usd` zero). `list_price_eur`
    e' la tariffa nuda, base della trattenuta su un cancel e della quota
    gratuita; `user_price_eur` ha il minimo per libro e non e' mai zero.
    Modo catalogo: prezzo zero."""
    rate = rate_eur_per_mchar()
    if rate <= 0:
        try:
            chars = max(0, int(chars or 0))
        except (TypeError, ValueError):
            chars = 0
        return {"chars": chars, "cost_usd": 0.0, "margin_percent": 0.0,
                "base_price_eur": 0.0, **_pricing.free_result(0.0, FREE_THRESHOLD_EUR)}
    return {**_pricing.char_rate_price_never_free(chars, rate, 0.0, min_price_eur()),
            "margin_percent": 0.0}


def estimate_book_cost(chapters, language="it", strip_round=True, strip_square=True):
    """Stima sui caratteri letti (corpo + titolo parlato)."""
    chars_per_chapter, chars_total, _ = _pricing.billable_chars(
        chapters, spoken_title_prefix, strip_round=strip_round, strip_square=strip_square)
    price = compute_user_price_eur(chars_total)
    return {
        "chars_total": chars_total,
        "chars_per_chapter": chars_per_chapter,
        "cost_usd": price["cost_usd"],
        "user_price_eur": price["user_price_eur"],
        "list_price_eur": price["list_price_eur"],
        "is_free": price["is_free"],
        "margin_percent": price["margin_percent"],
        "language": language,
        "model_key": MODEL_ID,
        "model_label": MODEL_LABEL,
    }


class PocketUnavailable(RuntimeError):
    """Worker non configurato (ABM_POCKET_URL / ABM_POCKET_TOKEN)."""


class PocketFatalError(RuntimeError):
    """Errore non ritentabile: voce assente sul worker, lingua o testo rifiutati (4xx)."""


class PocketQueueTimeout(PocketUnavailable):
    """Il libro non e' arrivato in testa alla coda entro `max_queue_wait_s()`:
    il job fallisce col rimborso, come a motore spento."""


class PocketWorkerDown(PocketUnavailable):
    """Worker irraggiungibile oltre `outage_wait_s()`: motore spento, il job
    fallisce col rimborso invece di consegnare chunk muti."""


def _headers():
    return {"Authorization": f"Bearer {api_token()}"}


def book_queue_id(job_id):
    """Id del libro nella coda del worker. Il worker vuole un primo carattere
    alfanumerico (BOOK_ID_RE; il "_" iniziale e' riservato ai libri impliciti
    "_lingua-xx"), ma un job_id di token_urlsafe comincia con "-" o "_" circa
    3 volte su 100: il PUT rispondeva 422 "id libro non valido" e il job
    pagato falliva all'avvio (job -CmVTEQm, 18/11/2026). Deterministico, cosi'
    lo stesso job ritrova il suo posto dopo un riavvio; il prefisso porta l'id
    a 23 caratteri e non collide con un job_id (22)."""
    s = str(job_id)
    return s if s[:1].isascii() and s[:1].isalnum() else "j" + s


class BookTicket:
    """Il posto di un libro (job di ABM) nella coda del worker.

    `join()` lo dichiara con i caratteri da leggere e aspetta che tocchi a
    lui, `close()` lascia il VPS al prossimo (best-effort: il worker
    lo toglie comunque dopo 10 minuti senza notizie). `on_state(stato)` riceve
    posizione e stima (`position`, `wait_s`, `eta_s`, `state`) a ogni
    controllo; `check_cancelled()` interrompe l'attesa. Lo stesso id dopo un
    riavvio di ABM ritrova il suo posto. Con piu' chunk in volo un solo
    thread alla volta interroga la coda: gli altri trovano il turno gia'
    arrivato."""

    def __init__(self, book_id, chars, language, check_cancelled=None, on_state=None,
                 session=None, sleep=None, clock=None):
        self.id = book_queue_id(book_id)
        self.chars = max(0, int(chars or 0))
        self.language = (language or "it")[:2].lower()
        self.priority = priority()
        self._cancelled = check_cancelled or (lambda: False)
        self._on_state = on_state or (lambda _state: None)
        self._session = session or requests.Session()
        self._sleep = sleep or time.sleep
        self._clock = clock or time.monotonic
        self._wait_lock = threading.Lock()
        self.state = None

    def cancelled(self):
        """True se il job del libro e' stato annullato."""
        return bool(self._cancelled())

    def _url(self):
        return f"{base_url()}/v1/books/{self.id}"

    def _note(self, state):
        if isinstance(state, dict):
            self.state = state
            try:
                self._on_state(state)
            except Exception as e:  # noqa: BLE001 — la coda non dipende dalla UI
                print(f"[pocket] on_state fallita: {e}")

    def chunk_fields(self):
        """Campi del libro per POST /v1/synthesize."""
        return {"book": self.id, "book_chars": self.chars, "priority": self.priority}

    def open(self):
        """Dichiara il libro (o lo ridichiara tenendo il posto); ritorna lo stato."""
        resp = self._session.put(self._url(), json={"lang": self.language, "chars": self.chars,
                                                    "priority": self.priority},
                                 headers=_headers(), timeout=_QUEUE_HTTP_TIMEOUT_S)
        if resp.status_code != 200:
            detail = f"Pocket queue HTTP {resp.status_code}: {(getattr(resp, 'text', '') or '')[:200]}"
            if _retry.is_transient_http(resp.status_code, none_is_transient=False):
                raise _PocketRetry(detail)
            raise PocketFatalError(detail)
        self._note(resp.json())
        return self.state

    def join(self):
        """Dichiara il libro e aspetta il turno: True quando tocca a lui, False
        se il job e' annullato prima. Un worker che non risponde (riavvio) non
        e' un errore: il libro si ridichiara al controllo successivo."""
        try:
            self.open()
        except _NET_ERRORS + (_PocketRetry,) as e:
            print(f"[pocket] dichiarazione del libro {self.id} rimandata: {e}")
        return self.wait_turn()

    def refresh(self):
        """Stato aggiornato; se il worker ha perso il libro lo ridichiara."""
        resp = self._session.get(self._url(), headers=_headers(), timeout=_QUEUE_HTTP_TIMEOUT_S)
        if resp.status_code == 404:
            return self.open()
        if resp.status_code != 200:
            raise _PocketRetry(f"Pocket queue HTTP {resp.status_code}")
        self._note(resp.json())
        return self.state

    def note_queued(self, state):
        """Stato ricevuto con un 423 su un chunk."""
        self._note(state)

    def wait_turn(self):
        """Aspetta che il libro sia di turno. True quando lo e', False se il job
        e' annullato; PocketQueueTimeout oltre `max_queue_wait_s()`. Errori di
        rete durante l'attesa: si riprova al giro dopo."""
        with self._wait_lock:
            return self._wait_turn()

    def _wait_turn(self):
        deadline = self._clock() + max_queue_wait_s()
        state = self.state
        while True:
            if self.cancelled():
                return False
            if state and state.get("state") == "active":
                return True
            if self._clock() > deadline:
                raise PocketQueueTimeout(
                    f"book {self.id} not started within {max_queue_wait_s()} s")
            wait_s = (state or {}).get("wait_s") or 0
            pause = min(_TURN_POLL_MAX_S, max(_TURN_POLL_MIN_S, int(wait_s) // 4))
            end = self._clock() + pause
            while self._clock() < end:
                if self.cancelled():
                    return False
                self._sleep(min(_CANCEL_CHECK_S, max(0.0, end - self._clock())))
            try:
                state = self.refresh()
            except _NET_ERRORS + (_PocketRetry,) as e:
                print(f"[pocket] controllo del turno di {self.id} fallito: {e}")
                state = None

    def close(self):
        try:
            self._session.delete(self._url(), headers=_headers(), timeout=_QUEUE_HTTP_TIMEOUT_S)
        except _NET_ERRORS as e:
            print(f"[pocket] chiusura del libro {self.id} fallita: {e}")


def estimate_delivery(chars, language):
    """Attesa e consegna stimate dal worker per un libro accodato adesso
    (`wait_s`, `eta_s`, `position`), None se il worker non risponde."""
    if not is_available():
        return None
    try:
        resp = requests.get(f"{base_url()}/v1/eta", headers=_headers(),
                            params={"lang": (language or "it")[:2].lower(),
                                    "chars": max(0, int(chars or 0)), "priority": priority()},
                            timeout=_ETA_HTTP_TIMEOUT_S)
        return resp.json() if resp.status_code == 200 else None
    except (_NET_ERRORS + (ValueError,)) as e:
        print(f"[pocket] stima di consegna non disponibile: {e}")
        return None


class _PocketRetry(Exception):
    """Tentativo da rifare: 429/5xx del worker (chunk fallito, non pronto in
    tempo), risposta senza audio; per la coda dei libri anche lo status HTTP."""


class _PocketDown(Exception):
    """Worker irraggiungibile: errore di rete, 503 (riavvio), 502/504 dati dal
    proxy davanti al VPS senza il worker dietro."""


_NET_ERRORS = (requests.RequestException, TimeoutError, ConnectionError)


def _from_proxy(resp):
    """True se la risposta non e' del worker (FastAPI: corpo JSON con `detail`)
    ma del proxy che gli sta davanti, col worker spento o in riavvio."""
    try:
        body = resp.json()
    except ValueError:
        return True
    return not (isinstance(body, dict) and "detail" in body)


def synthesize(text, voice_id, output_path, emotion=None, rate="+0%", max_attempts=None,
               session=None, sleep=None, book=None, clock=None):
    """Sintetizza `text` sul worker e scrive il PCM in `output_path`.

    Ritorna dict success/bytes_written/sample_rate/channels/billable_chars/
    voice_name. `emotion` e' accettata per simmetria con Speechify e ignorata;
    `rate` ("+10%") stira il PCM ricevuto (`ffmpeg_tools.pcm_apply_tempo`): se
    ffmpeg fallisce il chunk resta a velocita' normale, l'audio non si perde.
    `book` e' il `BookTicket` del libro: se il libro perde il
    turno (423, un libro con priorita' piu' alta) si aspetta il turno e il
    tentativo si rifa'.

    Due limiti diversi: `max_attempts` errori del chunk sul worker, e
    `outage_wait_s()` di worker irraggiungibile, che non consuma tentativi.
    Prima i 5 tentativi coprivano anche la rete, circa tre minuti: un
    ConnectTimeout piu' lungo lascio' muti 15 chunk di Michael Kohlhaas
    (catalogo, 18/11/2026). Raises PocketUnavailable (PocketWorkerDown oltre
    l'attesa), PocketFatalError, ValueError (voce), RuntimeError a tentativi
    esauriti.
    """
    if not is_available():
        raise PocketUnavailable("Pocket TTS not available (check ABM_POCKET_URL / ABM_POCKET_TOKEN)")
    _, locale, name = parse_voice_id(voice_id)
    if session is None:
        session = requests.Session()
    payload = {"text": text, "voice": f"{locale}/{name}", "lang": locale[:2], "normalize": True,
               **(book.chunk_fields() if book is not None else {})}
    headers = _headers()
    url = base_url() + "/v1/synthesize"
    tries = max_attempts or attempts()
    clock = clock or time.monotonic
    seen = {"errors": 0, "down": 0, "down_since": None}

    def _outage(started, detail):
        """Eccezione per il worker irraggiungibile: _PocketDown da ritentare
        senza consumare tentativi, PocketWorkerDown oltre `outage_wait_s()`."""
        if seen["down_since"] is None:
            seen["down_since"] = started
            print(f"[pocket] worker irraggiungibile, il chunk aspetta fino a "
                  f"{outage_wait_s()} s: {detail}")
        elapsed = clock() - seen["down_since"]
        if elapsed > outage_wait_s():
            return PocketWorkerDown(f"Pocket worker unreachable for {int(elapsed)} s: {detail}")
        seen["down"] += 1
        return _PocketDown(detail)

    def _chunk_error(detail):
        seen["errors"] += 1
        if seen["errors"] >= tries:
            return RuntimeError(f"Pocket synthesis failed after {tries} attempts: {detail}")
        return _PocketRetry(detail)

    def _post():
        started = clock()
        try:
            with slot():
                resp = session.post(url, json=payload, headers=headers,
                                    timeout=(_CONNECT_TIMEOUT_S, _HTTP_TIMEOUT_S))
        except _NET_ERRORS as e:
            raise _outage(started, f"{type(e).__name__}: {e}") from e
        if resp.status_code == 503 or (resp.status_code in (502, 504) and _from_proxy(resp)):
            raise _outage(started, f"HTTP {resp.status_code}: {(getattr(resp, 'text', '') or '')[:200]}")
        if seen["down_since"] is not None:
            print(f"[pocket] worker di nuovo raggiungibile dopo {int(clock() - seen['down_since'])} s")
            seen["down"], seen["down_since"] = 0, None
        return resp

    def _once(_attempt):
        if seen["down_since"] is not None and book is not None and book.cancelled():
            raise PocketFatalError("Pocket: job cancelled while worker unreachable")
        resp = _post()
        while resp.status_code == 423 and book is not None:
            # Il libro non e' di turno: attesa in coda fuori dallo slot, poi
            # lo stesso tentativo riparte (l'attesa non e' un errore).
            try:
                book.note_queued(resp.json())
            except ValueError:
                book.note_queued(None)
            if not book.wait_turn():
                raise PocketFatalError("Pocket: job cancelled while queued")
            resp = _post()
        if resp.status_code == 200:
            pcm = resp.content
            if not pcm:
                raise _chunk_error("risposta senza audio")
            with open(output_path, "wb") as fp:
                fp.write(pcm)
            return {
                "success": True,
                "bytes_written": len(pcm),
                "sample_rate": SAMPLE_RATE,
                "channels": 1,
                "billable_chars": len(text),
                "voice_name": name,
            }
        detail = (getattr(resp, "text", "") or "")[:200]
        if _retry.is_transient_http(resp.status_code, none_is_transient=False):
            raise _chunk_error(f"HTTP {resp.status_code}: {detail}")
        raise PocketFatalError(f"Pocket HTTP {resp.status_code} (fatal): {detail}")

    def _wait(_attempt, e):
        n = seen["down"] if isinstance(e, _PocketDown) else seen["errors"]
        return _retry.backoff(max(0, n - 1), base=5.0, cap=60.0)

    # I limiti veri li tiene `_once` (`tries` errori, `outage_wait_s()` di
    # worker giu', ogni giro aspetta almeno 5 s): questo e' solo un tetto.
    calls = tries + outage_wait_s() // 5 + 1
    kw = {} if sleep is None else {"sleep": sleep}
    try:
        result = _retry.retry_call(
            _once, attempts=calls, is_retryable=lambda e: isinstance(e, (_PocketRetry, _PocketDown)),
            wait=_wait, **kw)
    except _PocketDown as e:
        raise PocketWorkerDown(f"Pocket worker unreachable: {e}") from e
    except _PocketRetry as e:
        raise RuntimeError(f"Pocket synthesis failed after {tries} attempts: {e}") from e
    if ffmpeg_tools.pcm_apply_tempo(output_path, rate_speed_factor(rate), SAMPLE_RATE,
                                    tag="pocket rate"):
        # La durata dell'audio (marker, audit) si legge dai byte scritti.
        result["bytes_written"] = os.path.getsize(output_path)
    return result
