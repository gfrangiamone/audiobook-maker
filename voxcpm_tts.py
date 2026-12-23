"""Motore TTS VoxCPM2 servito dal worker RunPod serverless.

Porting del cuore di `voxcpm_book.py` (repo `abm-voxcpm-worker`), non una
riscrittura: pianificazione dei chunk, sottomissione `/run`, polling
`/status`, tassonomia degli errori.

Il modulo non legge file di catalogo: le voci le risolve `voxcpm_catalog`.
Qui c'e' il dialogo con RunPod e il listino.

Economia del motore, che spiega scelte che altrove sembrerebbero strane
(§2 e §9.2 della spec): il costo sta nell'accensione del worker (~180 s a
freddo), non nei caratteri. Un job da 1 chunk e uno da 8 costano uguale.
Da qui l'unita' di lavoro per capitolo e il retry a caldo dentro lo stesso
job invece del rilancio a freddo.
"""
import base64
import collections
import contextlib
import hashlib
import json
import logging
import retry_util as _retry
import pricing_common
import os
import ffmpeg_tools
from i18n import norm_lang as _norm_lang
from voice_utils import (batch_engine, clone_token as _clone_token, fast_voice_id,
                         is_voxcpm_batch_voice, parse_rate_pct as _parse_rate_pct)
from env_utils import batch_transport, env_float as _f, env_int as _i, env_str
import re
import threading
import time

import requests

import fileio
import monthly_ledger
import voice_clone_audio
import wave
import voxcpm_batch_queue
import voxcpm_catalog
import tts_engines
from text_reflow import spoken_title_prefix

_LOG = logging.getLogger(__name__)

MODEL_ID = voxcpm_catalog.MODEL_ID
MODEL_LABEL = voxcpm_catalog.MODEL_LABEL

# Costo GPU misurato il 2026-08-04 su RTX 4090 a $1,10/h: 28,5x realtime su
# 11.919 caratteri e 51 chunk a concorrenza 16 (§8.3). Alimenta SOLO l'audit
# del margine reale: il prezzo all'utente e' la tariffa, non questo numero.
_COST_USD_PER_MCHAR = 0.91

# Fattore che moltiplica i caratteri fatturati, per lingua. La tariffa e' per
# carattere, ma il costo GPU segue i secondi di audio: un ideogramma si legge
# in ~3x il tempo di una lettera, quindi a parita' di tariffa un'ora di audio
# cinese costava all'utente un terzo di un'ora latina e alla GPU lo stesso.
# Il fattore riporta il prezzo per ora di audio in linea con le lingue latine.
# Audit VoxCPM giu-ott 2026: latine ~14,8 car/s (en/it/es, 355 job), zh 4,43
# (un solo job di 2.085 car.; Gemini conferma 4,2 su 9 job) -> 14,8/4,43 = 3,3.
# Giapponese e coreano (23/12/2026), dal passo dello stesso testo letto dalle 12
# voci del catalogo: en/it/es 17,28 car/s, ja 6,42, ko 6,96 -> 2,7 e 2,5; i job
# Gemini in giapponese (5,46 car/s) danno lo stesso 2,7.
# Override per lingua: ABM_VOXCPM_LANG_FACTOR_<LANG> (es. _ZH, _JA).
_LANG_PRICE_FACTOR = {
    "zh": 3.3,
    "ja": 2.7,
    "ko": 2.5,
}

# Tariffa oraria della fascia GPU su cui gira l'endpoint. Default 0,75 $/h: la
# RTX PRO 6000 Blackwell MIG 1g.24gb (4 vCPU, 47 GB RAM), "24 GB" nella console
# RunPod. Era 0,69 fino al listino letto il 04/11/2026: i listini cambiano, da
# riverificare anche quando cambia la selezione delle fasce.
_USD_PER_HOUR = 0.75

# Il listino per scheda. Ogni risposta del worker porta `gpu`, quindi il costo
# di un job si calcola con la tariffa della macchina su cui e' davvero girato
# invece che con una media: un giro finito a fasce miste — durante una
# release, o quando la fascia preferita non e' disponibile — smette di
# leggersi come se fosse stato tutto sulla piu' economica.
#
# Si confronta in minuscolo per sottostringa e vince la prima voce che
# corrisponde, quindi le piu' specifiche vanno per prime: `mig 1g.24gb` prima
# di qualsiasi `rtx pro 6000` non e' pedanteria, perche' la scheda intera e'
# una fascia molto piu' cara della partizione che usiamo.
_USD_PER_HOUR_BY_GPU = (
    ("mig 1g.24gb", _USD_PER_HOUR),
    ("a40", 1.22),
    ("4090", 1.10),
)

# Secondi fatturati fuori dall'`executionTime` dei job `/run`: l'avvio di
# ogni worker visto dal libro (container fino al primo job, piu' la pausa
# prima della sospensione) e lo stacco fra un job e il successivo sullo
# stesso worker.
#
# Il caricamento del modello NON e' fra questi: il worker costruisce il pool
# dentro il primo job (`_pool()`, pigro dal primo commit), quindi i ~170 s
# del build stanno gia' nell'executionTime, anche dopo una ripresa FlashBoot.
# Fino al 04/12/2026 qui si aggiungevano 148 s per worker acceso, cioe' lo
# stesso build contato due volte, ma solo se il primo job aveva atteso almeno
# 30 s in coda: gli altri worker non pagavano nulla. I due errori quasi si
# compensano: ricalcolato lo storico set-dic 2026 (1550 libri `/run`), il
# costo scende del 2,7% (253,93 -> 247,03 EUR). Misura del 04/12/2026,
# Billing Explorer orario contro il log
# dei worker: ~12-25 s per worker oltre l'esecuzione, ~3 s fra un job e
# l'altro; i minuti fino alla chiusura del container non si pagano.
_AVVIO_WORKER_S = 20.0
_STACCO_FRA_JOB_S = 3.0


def endpoint_id():
    return env_str("ABM_VOXCPM_ENDPOINT_ID")


def api_key():
    return env_str("ABM_VOXCPM_API_KEY")


def rate_eur_per_mchar():
    """Tariffa di listino all'utente. 0 = non configurata (motore nascosto)."""
    return _f("ABM_VOXCPM_RATE_EUR_PER_MCHAR", 0.0)


def batch_rate_eur_per_mchar():
    """Tariffa del modello batch (`voxcpm:batch:...`), separata da quella del
    fast e da quella di Pocket. 0 = modello batch VoxCPM nascosto."""
    return _f("ABM_VOXCPM_BATCH_RATE_EUR_PER_MCHAR", 11.0, floor=0.0)


def batch_min_price_eur():
    """Prezzo minimo di un libro del modello batch: mai gratuito."""
    return _f("ABM_VOXCPM_BATCH_MIN_PRICE_EUR", 0.50, floor=0.0)


def cost_usd_per_mchar():
    return _f("ABM_VOXCPM_COST_USD_PER_MCHAR", _COST_USD_PER_MCHAR)


def usd_per_hour():
    """Tariffa oraria dichiarata per la scheda dell'endpoint."""
    return _f("ABM_VOXCPM_USD_PER_HOUR", _USD_PER_HOUR)


def batch_cost_factor():
    """Quota della tariffa oraria che RunPod fattura alle richieste batch.

    Misurata il 04/12/2026 dal Billing Explorer: 0,53 $/h nelle ore dei batch
    contro 0,75 $/h del `/run` sulla stessa MIG, tre batch su due fasce
    orarie. RunPod non pubblica lo sconto («contact sales»): e' una misura, da
    rifare se la fattura cambia. 1 = nessuno sconto."""
    return _f("ABM_VOXCPM_BATCH_COST_FACTOR", 0.71, floor=0.0)


def _tariffa_dichiarata():
    """Vero se la tariffa e' stata scritta a mano nell'ambiente.

    Conta la PRESENZA della variabile, non il suo valore: chi scrive 0,75 sta
    dichiarando quella tariffa per tutto l'endpoint, non lasciando il default.
    Ed e' l'ultima parola: il listino per scheda non si consulta piu'.
    """
    return bool(env_str("ABM_VOXCPM_USD_PER_HOUR"))


def _tariffa_scheda(gpu, default, dichiarata):
    """USD/h della scheda su cui e' girato un job."""
    if dichiarata or not gpu:
        return default
    testo = gpu.lower()
    for chiave, prezzo in _USD_PER_HOUR_BY_GPU:
        if chiave in testo:
            return prezzo
    return default


def gpu_cost_usd(rows):
    """Costo in USD dei job RunPod descritti da `rows`.

    Il costo di un job e' il suo tempo di esecuzione alla tariffa della sua
    scheda, piu' i pochi secondi che RunPod fattura attorno: `_AVVIO_WORKER_S`
    al primo job di ogni worker, `_STACCO_FRA_JOB_S` ai successivi sullo
    stesso worker. Il caricamento del modello e' gia' nell'esecuzione del
    primo job (vedi `_AVVIO_WORKER_S`).

    Perche' non basta il conto sui caratteri: quello moltiplica una costante
    misurata una volta sola, su una scheda sola, con una forma di libro sola.
    Non vede la scheda su cui il job e' davvero girato (0,75 contro 1,22 $/h),
    non vede l'accensione del container, e soprattutto non vede i job rifatti
    e i rimbalzi — GPU comprata che non produce un carattere, cioe' proprio i
    job che costano di piu'.

    Le righe delle richieste batch (`batch: True`) girano su worker dedicati
    e si contano diversamente: solo l'esecuzione, alla tariffa per
    `batch_cost_factor` (la fattura del 04/12/2026 torna cosi' al minuto).

    Args:
        rows: righe `{"exec_s", "queue_s", "worker", "gpu"[, "batch"]}`, una
            per job SOTTOMESSO: i tentativi buttati via compresi.

    Returns:
        dict con `cost_usd`, `exec_seconds`, `cold_start_seconds` (i secondi
        fatturati fuori dall'esecuzione: avvii e stacchi; fino al 04/12/2026
        erano 148 s per accensione), `gpu_seconds` (la somma dei due, cioe'
        quello che si paga), `queue_seconds`, `cold_starts` (i worker visti
        dai job `/run`), `jobs`, `gpu` (la scheda vista),
        `usd_per_hour` (la tariffa che le e' stata applicata),
        `batch_exec_seconds` e `batch_cost_factor` (None senza righe batch).
    """
    default = usd_per_hour()
    dichiarata = _tariffa_dichiarata()
    fattore = batch_cost_factor()
    visti = set()
    costo = esecuzione = accensioni = coda = in_batch = 0.0
    avvii = 0
    scheda = ""
    righe = list(rows or [])
    for r in righe:
        # Il worker dichiara la scheda in ogni risposta, ma un job caduto
        # prima di rispondere no: attribuirlo alla tariffa di ripiego, su un
        # endpoint a fasce miste, sarebbe proprio l'errore che il listino
        # evita. Eredita percio' l'ultima scheda vista.
        scheda = (r.get("gpu") or "").strip() or scheda
        exec_s = float(r.get("exec_s") or 0.0)
        coda_s = float(r.get("queue_s") or 0.0)
        tariffa = _tariffa_scheda(scheda, default, dichiarata)
        esecuzione += exec_s
        coda += coda_s
        if r.get("batch"):
            costo += exec_s / 3600.0 * tariffa * fattore
            in_batch += exec_s
            continue
        # Un job caduto prima di rispondere non dice il worker: niente di
        # attribuibile oltre la sua esecuzione.
        avvio = 0.0
        worker = (r.get("worker") or "").strip()
        if worker in visti:
            avvio = _STACCO_FRA_JOB_S
        elif worker:
            visti.add(worker)
            avvio = _AVVIO_WORKER_S
            avvii += 1
        costo += (exec_s + avvio) / 3600.0 * tariffa
        accensioni += avvio
    return {
        "cost_usd": round(costo, 6),
        "exec_seconds": round(esecuzione, 2),
        "cold_start_seconds": round(accensioni, 2),
        "gpu_seconds": round(esecuzione + accensioni, 2),
        "queue_seconds": round(coda, 2),
        "cold_starts": avvii,
        "jobs": len(righe),
        "gpu": scheda,
        "usd_per_hour": _tariffa_scheda(scheda, default, dichiarata),
        "batch_exec_seconds": round(in_batch, 2),
        "batch_cost_factor": fattore if any(r.get("batch") for r in righe) else None,
    }


def lang_price_factor(language=None):
    """Moltiplicatore dei caratteri fatturati per la lingua (1.0 = nessuno).

    Valori non positivi o non numerici nell'env ricadono sul default.
    """
    lang = (language or "")[:2].lower()
    if not lang:
        return 1.0
    default = _LANG_PRICE_FACTOR.get(lang, 1.0)
    val = _f(f"ABM_VOXCPM_LANG_FACTOR_{lang.upper()}", default)
    return val if val > 0 else default


def free_threshold_eur():
    return _f("ABM_VOXCPM_FREE_THRESHOLD_EUR", 0.50)


def concurrency():
    """Chunk in volo dentro un singolo job del worker. Floor a 1."""
    return max(1, _i("ABM_VOXCPM_CONCURRENCY", 32))


def dead_engine_pause_sec():
    """Pausa prima di risottomettere un capitolo dopo `VoxcpmMotoreCompromesso`.

    Il worker col motore morto risponde e resta in servizio per la sua grazia
    di spegnimento (`ABM_VOXCPM_SHUTDOWN_GRACE` del worker, 10 s): un
    capitolo rimandato subito finisce proprio a lui e torna respinto, piu'
    volte di fila (13/10/2026: 6 rimbalzi su `vTq5ItTo--xGTcjoVDWHMg`, tutti
    sul worker appena guasto). Aspettare oltre la grazia lo lascia uscire.
    """
    return max(0.0, _f("ABM_VOXCPM_DEAD_ENGINE_PAUSE_SEC", 15.0))


# Caratteri per chunk. Non e' un limite dell'API: e' il punto in cui il
# modello riancora il timbro al campione. VoxCPM2 e' autoregressivo e dentro
# un chunk il conditioning si auto-alimenta (issue OpenBMB/VoxCPM#302): su
# testi lunghi la voce deriva dal riferimento e il ritmo accelera. Ogni chunk
# nuovo ricomincia dal campione, quindi chunk corti = riancoraggio frequente.
#
# 300 e' il valore con cui il worker e' stato misurato (README di
# abm-voxcpm-worker, 18 job a zero chunk falliti): in italiano il chunk
# mediano dura ~19 s a 13,8 car/s, dell'ordine del campione di clone
# (5-20 s). A 450, il valore di produzione di Gemini, sarebbero ~30 s, oltre
# il campione. Il worker non rispezza i `chunks` che riceve: il tetto lo
# decide qui e va tenuto uguale a ABM_VOXCPM_CHUNK_MAX_CHARS sull'endpoint,
# cosi' un testo grezzo e un piano di ABM producono gli stessi chunk.
#
# Sceso da 300 a 280 l'11/9/2026: `tts_split._pick_sentence_slack` lascia a
# una frase il 15% di sforamento pur di non spezzarla sulle virgole, e il
# tetto vero diventa 322. Partire da 280 tiene quel tetto vicino ai 300
# misurati invece di portarlo a 345.
CHUNK_MAX_CHARS = 280
# Sotto questo pavimento una frase normale non ci sta e lo splitter
# taglierebbe sulle virgole; il tetto e' quello degli altri motori.
CHUNK_MIN_CHARS = 40


def chunk_max_chars():
    """Cap caratteri/chunk sul testo (override via ABM_VOXCPM_CHUNK_CHARS).

    Clampato a [CHUNK_MIN_CHARS, tts_engines.CHUNK_MAX_CHARS]. Valori non
    validi ricadono sul default CHUNK_MAX_CHARS.
    """
    val = _i("ABM_VOXCPM_CHUNK_CHARS", CHUNK_MAX_CHARS)
    return max(CHUNK_MIN_CHARS, min(tts_engines.CHUNK_MAX_CHARS, val))


def is_available():
    """True sse il motore e' completamente configurato.

    Servono tutte e quattro le condizioni: endpoint, chiave, un catalogo con
    almeno una voce valida e una tariffa di listino. Se manca qualcosa VoxCPM
    non compare fra i modelli (§9.4), come gia' fa Gemini senza API key.

    La tariffa e' parte del requisito e non un dettaglio: §15.3 la lascia da
    fissare prima del deploy, e generare libri a prezzo non deciso e' peggio
    che non offrire il motore.

    Vale per il fast; il modello batch ha `batch_available`, e chi ha in mano
    una voce passa da `tts_engines.ENGINES["voxcpm"].is_available(voice)`.
    """
    if not endpoint_id() or not api_key():
        return False
    if rate_eur_per_mchar() <= 0:
        return False
    return bool(voxcpm_catalog.voices())


def batch_available():
    """True sse il modello «ABM TTS (batch)» va su VoxCPM ed e' pronto:
    scelto (`ABM_BATCH_ENGINE`), endpoint e chiave, tariffa batch > 0, voci in
    catalogo e R2 acceso (il batch consegna solo da li')."""
    if batch_engine() != "voxcpm" or not endpoint_id() or not api_key():
        return False
    if batch_rate_eur_per_mchar() <= 0 or not voxcpm_catalog.voices():
        return False
    import storage_backend       # come in synthesize_batch
    return bool(storage_backend.is_enabled())


def model_id(voice=None):
    """Chiave del modello della voce: `MODEL_ID` ("v2") o quella del batch."""
    return voxcpm_catalog.BATCH_MODEL_ID if is_voxcpm_batch_voice(voice) else MODEL_ID


def model_label(voice=None):
    """Etichetta del selettore MODELLO per la voce (fast o batch)."""
    return voxcpm_catalog.BATCH_MODEL_LABEL if is_voxcpm_batch_voice(voice) else MODEL_LABEL


def compute_user_price_eur(chars, language=None, voice=None):
    """Prezzo di listino per `chars` caratteri nella lingua `language`.

    Tariffa diretta EUR/Mchar (D4), non la catena costo-USD + margine +
    fee PayPal di Gemini e Speechify: li' il costo provider e' una fattura,
    qui e' tempo di GPU, e il listino e' una decisione commerciale a se'.
    Le fee sono percio' gia' dentro la tariffa. I caratteri sono pesati con
    `lang_price_factor`, e la stima del costo GPU con loro.

    Una voce del modello batch ha il suo listino (`batch_rate_eur_per_mchar`),
    mai gratuito e col minimo per libro (`batch_min_price_eur`).

    Chiavi di ritorno allineate a `speechify_tts.compute_user_price_eur`,
    cosi' i chiamanti a valle non distinguono i due motori.
    """
    factor = lang_price_factor(language)
    if is_voxcpm_batch_voice(voice):
        return pricing_common.char_rate_price_never_free(
            chars, batch_rate_eur_per_mchar(), cost_usd_per_mchar(), batch_min_price_eur(),
            factor=factor)
    return pricing_common.char_rate_price(chars, rate_eur_per_mchar(), cost_usd_per_mchar(),
                                          free_threshold_eur(), factor=factor)


def estimate_book_cost(chapters, language="it", strip_round=True, strip_square=True, voice=None):
    """Stima end-to-end sui caratteri letti, capitolo per capitolo.

    Corpo del capitolo piu' il titolo che il piano gli antepone: il worker
    legge (e fattura GPU su) entrambi, e un libro a centinaia di capitoli
    corti perdeva qualche punto di prezzo sui soli titoli.

    Args:
        chapters: lista di oggetti con attributo `.text` (e `.title`).
        language: ISO 639-1 della voce scelta (pesa i caratteri, vedi
            `lang_price_factor`).
        strip_round, strip_square: testo tra parentesi tolto dal piano, e
            quindi dal prezzo (`text_reflow.paren_strip_flags`).
        voice: la voce scelta; una voce batch ha il suo listino e il suo
            modello.
    """
    chars_per_chapter, chars_total, _ = pricing_common.billable_chars(
        chapters, spoken_title_prefix, strip_round=strip_round, strip_square=strip_square)
    price = compute_user_price_eur(chars_total, language, voice)
    return {
        "chars_total": chars_total,
        "chars_per_chapter": chars_per_chapter,
        "lang_factor": price["lang_factor"],
        "cost_usd": price["cost_usd"],
        "list_price_eur": price["list_price_eur"],
        "user_price_eur": price["user_price_eur"],
        "is_free": price["is_free"],
        "language": language,
        "model_key": model_id(voice),
        "model_label": model_label(voice),
    }


def estimate_completion(chars, language=None):
    """Durata stimata di un libro Fast, dall'avvio alla consegna.

    Il modello Fast parte subito (nessuna coda per libro, a differenza del
    batch): la stima e' un tempo fisso di accensione e montaggio piu' i
    caratteri al passo osservato in prod (04/10-12/11/2026: 2 M car in 1,5 h,
    libri sopra 300 k p50 0,8 h, fino a 50 k p90 8 min). I caratteri pesano
    per lingua come nel prezzo (`lang_price_factor`): un ideogramma dura piu'
    di una lettera. Ritorna `{"starts_now": True, "eta_s": secondi}`.
    """
    start_s = max(0.0, _f("ABM_VOXCPM_ETA_START_S", 240.0))
    chars_per_s = max(1.0, _f("ABM_VOXCPM_ETA_CHARS_PER_S", 300.0))
    weighted = max(0, int(chars or 0)) * lang_price_factor(language)
    return {"starts_now": True, "eta_s": int(round(start_s + weighted / chars_per_s))}


def estimate_batch_delivery():
    """Consegna stimata di un libro «ABM TTS (batch)» su VoxCPM.

    Non dipende dai caratteri: il batch aspetta in coda su RunPod e poi gira
    in parallelo. `eta_s` e' la durata tipica dei batch recenti (mediana,
    `voxcpm_batch_queue`) per i turni da aspettare nella coda di ammissione,
    None finche' non c'e' un batch finito da cui misurarla; `max_s` e' il tetto
    oltre il quale il batch si cancella e il resto va via `/run`.
    """
    tipica = voxcpm_batch_queue.typical_duration_s()
    eta = None
    if tipica:
        st = voxcpm_batch_queue.stats()
        turni = 1 + (st["waiting"] + st["active"]) // st["max"]
        eta = int(round(tipica * turni))
    return {"batch": True, "eta_s": eta, "max_s": int(batch_timeout_s())}


# --------------------------------------------------------------------------
# Errori
# --------------------------------------------------------------------------
class VoxcpmJobError(RuntimeError):
    """Un job VoxCPM non ha consegnato l'audio.

    `ritentabile` dice se rifare il job ha una speranza. E' la tabella §9.4
    della spec messa nel tipo: chi orchestra decide la politica, ma non deve
    ridedurre da un messaggio se quel fallimento si rifa' o no.
    """

    ritentabile = False

    def __init__(self, messaggio, job_id=""):
        super().__init__(messaggio)
        self.job_id = job_id


class VoxcpmUnavailable(VoxcpmJobError):
    """Motore non configurato (endpoint o chiave mancanti): il job non puo'
    partire. Stesso ruolo di GeminiUnavailable/SpeechifyUnavailable nel path
    di errore di run_generation (messaggio utente generico, rimborso)."""


class VoxcpmRimbalzato(VoxcpmJobError):
    """Respinto da un worker gia' in spegnimento: non e' un guasto nostro.

    Il controllo all'ingresso di `handler.py` rifiuta i job che arrivano su un
    worker dichiarato morto, e lo fa PRIMA di toccare la GPU. Si rifa'
    identico: stessa concorrenza, e senza spendere i tentativi riservati alla
    GPU che non regge.
    """

    ritentabile = True


class VoxcpmMotoreCompromesso(VoxcpmJobError):
    """Il processo nanovllm e' caduto (tipicamente un OOM) e il worker si spegne.

    Ritentabile, ma stringendo il batch: la causa comune e' la VRAM al limite.
    Distinto dal rimbalzo apposta — vedi §9.3.
    """

    ritentabile = True


class VoxcpmBloccato(VoxcpmJobError):
    """Partito e mai arrivato: cancellato per non pagarlo a vuoto.

    E' il caso in cui ritentare conviene di piu', perche' il tentativo nuovo
    quasi sempre finisce su un altro worker.
    """

    ritentabile = True


class VoxcpmCodaSatura(VoxcpmJobError):
    """Mai partito: l'endpoint e' saturo, non lento.

    L'unica riga non ritentabile della tabella §9.4: rimettersi in fila
    dietro se stessi non libera nessun worker.
    """

    ritentabile = False


class VoxcpmAnnullato(VoxcpmJobError):
    """Annullamento dell'utente osservato durante l'attesa del job.

    Distinta da `VoxcpmBloccato`/`VoxcpmCodaSatura`: non e' un guasto o una
    saturazione dell'endpoint, e' `cancelled()` diventato vero mentre
    `_attendi_esito` dormiva fra un poll e l'altro (Review finale, Important
    F3). Non ritentabile per definizione: l'utente ha chiesto di fermarsi.
    """

    ritentabile = False


class VoxcpmConsegnaFallita(VoxcpmJobError):
    """Il worker ha sintetizzato, ma l'audio non e' arrivato al server.

    Download da R2 fallito anche dopo i tentativi di `_scarica`, corpo
    troncato, o worker che dichiara di non aver caricato nulla: la GPU ha
    fatto il suo, e' il viaggio dell'intermedio che si e' perso. Ritentabile
    risottomettendo il capitolo, a concorrenza invariata: il guasto non e'
    nella GPU, e un altro giro carica un oggetto nuovo. Costa minuti di GPU,
    contro il libro intero che si perderebbe facendo fallire il job.
    """

    ritentabile = True


class VoxcpmSottomissioneFallita(VoxcpmJobError):
    """La POST /run non e' mai andata a buon fine: il job non e' partito.

    Tentativi di `_submit` esauriti su cause transitorie (connessione caduta,
    TLS interrotto, 5xx, 429). Nessuna GPU toccata, nessun job da cancellare:
    si risottomette il capitolo dopo una pausa lunga. Distinta da
    `VoxcpmCodaSatura`, che e' l'endpoint che risponde «pieno» e non migliora
    rimettendosi in fila, e da `VoxcpmConsegnaFallita`, dove la sintesi c'e'
    stata davvero.
    """

    ritentabile = True


# Quante volte si rifa' un job i cui chunk sono usciti a silenzio, quante
# se n'e' rimbalzato uno, quante si risottomette un capitolo il cui audio
# non e' arrivato dal worker (`VoxcpmConsegnaFallita`) e quante un capitolo
# che non si e' riusciti nemmeno a sottomettere (`VoxcpmSottomissioneFallita`).
# Budget separati perche' misurano cose diverse: il primo il carico sulla GPU,
# il secondo la sfortuna nell'instradamento, il terzo la salute del trasporto
# via R2, il quarto quella della rete verso l'endpoint.
SILENCE_RETRIES = 2
BOUNCE_RETRIES = 6
DELIVERY_RETRIES = 2
SUBMIT_CHAPTER_RETRIES = 2

# Quanti giri si spendono a rimandare al worker i SOLI chunk usciti a silenzio,
# prima di rifare il capitolo intero. Il 03/12/2026 (ie9bRXAg, Arifureta 13)
# tre parti da ~255 chunk sono state rifatte per intero a 32, 24 e 18 di
# concorrenza: ogni volta 13-45 chunk a silenzio, sempre diversi, e il libro
# e' stato rimborsato con 39.178 s d'audio gia' sintetizzati. Rifare il
# capitolo rimette in gioco 255 chunk per salvarne 20; rimandare solo quei 20
# ne espone 20.
SILENCE_PATCH_RETRIES = 2

# Sottostringhe che, nel messaggio d'errore, dicono "la GPU non ce l'ha
# fatta". Sono i casi in cui rifare piu' stretti ha senso: una firma scaduta
# o un testo malformato non migliorano certo a concorrenza 4.
_GPU_PRESSURE = ("out of memory", "cuda", "nvml", "cublas", "device-side",
                 "motore compromesso")

# Frame del traceback del worker che dicono "e' caduta la preparazione della
# voce", cioe' la pulizia (ZipEnhancer) o la codifica in latenti del campione,
# prima di sintetizzare un solo chunk. Il campione e' lo stesso dei capitoli
# gia' consegnati, quindi il guasto e' del worker e non della voce: si rifa'.
# Il 04/10/2026 (5hxSn_-I0LgKV0D9i9Nvjg) `_denoise_ref` caduto su un worker
# appena nato ha ucciso un libro a 28 capitoli su 39.
_PREPARAZIONE_VOCE = ("_denoise_ref", "_encode_cached", "encode_latents")

# Inizio del campo `error` con cui il worker dice "ho sintetizzato, ma il
# caricamento su R2 non e' andato" (`_deliver_audio` in handler.py). RunPod
# marca FAILED ogni uscita con `error`, quindi il caso arriva qui e non in
# `_consegna`. Il 13/10/2026 (px7jGh66O_do_D6cd4cfUg) un capitolo di 22 minuti
# perso cosi' e' diventato un VoxcpmJobError nudo e ha ucciso il libro a 31
# capitoli su 32. Solo gli upload falliti: una configurazione S3 mancante non
# migliora rifacendo il capitolo.
_UPLOAD_FALLITO = ("upload su presigned put fallito", "upload s3 fallito")

# Quanto del dettaglio d'errore finisce nel messaggio dell'eccezione: la testa
# (stato, campi diagnostici) e la coda, dove un traceback porta il tipo
# dell'eccezione. Il solo `[:400]` di prima tagliava proprio quello.
_DETTAGLIO_TESTA = 400
_DETTAGLIO_CODA = 400

_RUNPOD_BASE = "https://api.runpod.ai/v2"
# Otto prove, con pausa che raddoppia da 2 s fino a un tetto di 60 s
# (2, 4, 8, 16, 32, 60, 60): circa tre minuti di attesa. Erano quattro prove
# a 1+2+4 s, cioe' sette secondi in tutto: il 15/09/2026 un'interruzione TLS
# verso l'endpoint piu' lunga di quella finestra ha ucciso un libro all'86%,
# con ventuno capitoli su ventiquattro gia' sintetizzati e pagati. Stessa
# forma di `_scarica` (`_SCARICA_TENTATIVI`), perche' e' lo stesso guasto
# visto dall'altro capo: la rete che se ne va per un momento.
_SUBMIT_RETRIES = 8
_SUBMIT_PAUSA_SEC = 2.0
_SUBMIT_PAUSA_MAX_SEC = 60.0
_HTTP_TRANSIENT = (429, 500, 502, 503, 504)   # cfr. retry_util.is_transient_http


def _base():
    ep = endpoint_id()
    if not ep or not api_key():
        raise VoxcpmUnavailable(
            "endpoint VoxCPM non configurato: servono ABM_VOXCPM_ENDPOINT_ID "
            "e ABM_VOXCPM_API_KEY")
    return f"{_RUNPOD_BASE}/{ep}"


def _headers():
    return {"Authorization": f"Bearer {api_key()}",
            "Content-Type": "application/json"}


def queue_timeout_s():
    return _f("ABM_VOXCPM_QUEUE_TIMEOUT_S", 900.0)


def job_timeout_s():
    return _f("ABM_VOXCPM_JOB_TIMEOUT_S", 1800.0)


# Quanto l'Execution Timeout chiesto a RunPod per ogni job supera il tetto del
# client. Il client misura dall'IN_PROGRESS che VEDE, cioe' qualche sonda dopo
# l'avvio vero: senza margine RunPod ucciderebbe il job per prima, con un
# FAILED invece del nostro cancel. Il 24/09/2026 l'Execution Timeout della
# console (600 s) stava sotto il tetto (1800 s) e ha chiuso due capitoli lunghi
# a meta', uccidendo il libro.
_EXEC_TIMEOUT_MARGINE_S = 120.0

# La stringa con cui RunPod chiude un job oltre il suo Execution Timeout: lo
# stato e' FAILED, non TIMED_OUT, e la causa sta solo in `error`.
_EXEC_TIMEOUT_RUNPOD = "executiontimeout exceeded"


def poll_seconds():
    return _f("ABM_VOXCPM_POLL_S", 2.0)


def progress_enabled():
    """Se il client debba ascoltare gli avanzamenti parziali del worker.

    A zero la barra torna a muoversi solo a capitolo consegnato, come prima
    di questo canale: e' l'interruttore da girare se il polling di `/status`
    dovesse mai diventare un problema, e non richiede di ricostruire
    l'immagine sulla GPU.
    """
    return _i("ABM_VOXCPM_PROGRESS", 1) != 0


def _rimbalzo(out, testo):
    """Il rimbalzo si riconosce dal campo o, sulle immagini vecchie, dal testo."""
    return bool(out.get("bounced")) or "in spegnimento" in testo


def _accorcia_dettaglio(dettaglio):
    """Testa e coda di un dettaglio lungo, per il messaggio dell'eccezione."""
    if len(dettaglio) <= _DETTAGLIO_TESTA + _DETTAGLIO_CODA:
        return dettaglio
    return (f"{dettaglio[:_DETTAGLIO_TESTA]} [...] "
            f"{dettaglio[-_DETTAGLIO_CODA:]}")


def _errore_del_job(out, testo, job_id, completo=""):
    """Da una risposta fallita all'eccezione giusta.

    `completo` e' il dettaglio intero, prima del taglio per il messaggio: la
    classificazione si fa su quello, perche' la parola che decide (il tipo
    dell'eccezione, il frame che e' caduto) sta spesso in un punto che il
    messaggio non riporta.
    """
    if _rimbalzo(out, testo):
        return VoxcpmRimbalzato(testo, job_id)
    basso = f"{testo}\n{completo}".lower()
    if out.get("engine_dead") or any(k in basso for k in _GPU_PRESSURE):
        return VoxcpmMotoreCompromesso(testo, job_id)
    if any(k.lower() in basso for k in _PREPARAZIONE_VOCE):
        return VoxcpmMotoreCompromesso(testo, job_id)
    errore = str(out.get("error") or "").lower()
    if errore.startswith(_UPLOAD_FALLITO):
        return VoxcpmConsegnaFallita(testo, job_id)
    return VoxcpmJobError(testo, job_id)


class _Transitorio(Exception):
    """Un tentativo andato male per una causa che passa da sola (rete, 429,
    5xx): retry_util lo ritenta, gli altri errori escono subito."""


def _chiamata(ses, sleep, metodo, percorso, corpo=None):
    """Una chiamata all'endpoint, coi ritentativi sui transitori. Ritorna il JSON.

    Rete giu', 429 e 5xx si ritentano fino a `_SUBMIT_RETRIES` volte; un altro
    4xx o un 2xx illeggibile no, perche' ripetere la stessa richiesta non li
    cambia. `metodo` e' "post" o "get"; `percorso` parte da `/` (es. `/run`).

    Raises:
        _Transitorio: tentativi esauriti.
        VoxcpmJobError: risposta definitiva sbagliata.
    """
    def _once(_tentativo):
        url = f"{_base()}{percorso}"
        try:
            if metodo == "post":
                r = ses.post(url, headers=_headers(), json=corpo, timeout=60)
            else:
                r = ses.get(url, headers=_headers(), timeout=60)
        except requests.RequestException as e:
            raise _Transitorio(str(e)) from e
        if r.status_code < 400:
            try:
                return r.json()
            except ValueError as e:
                raise VoxcpmJobError(f"risposta di {percorso} illeggibile: {e}")
        if r.status_code not in _HTTP_TRANSIENT:
            raise VoxcpmJobError(f"HTTP {r.status_code}: {r.text[:200]}")
        raise _Transitorio(f"HTTP {r.status_code}")

    def _avviso(tentativo, e, pausa):
        _LOG.warning(
            "chiamata %s fallita (%s), tentativo %d di %d: riprovo fra %.0f s",
            percorso, e, tentativo + 1, _SUBMIT_RETRIES, pausa)

    return _retry.retry_call(
        _once, attempts=_SUBMIT_RETRIES, sleep=sleep, on_retry=_avviso,
        is_retryable=lambda e: isinstance(e, _Transitorio),
        wait=lambda t, _e: _retry.backoff(t, base=_SUBMIT_PAUSA_SEC, cap=_SUBMIT_PAUSA_MAX_SEC))


def _submit(payload, session, sleep):
    try:
        risposta = _chiamata(session, sleep, "post", "/run", payload)
    except _Transitorio as e:
        # Tipo dedicato, non `VoxcpmJobError` nudo: chi orchestra il capitolo
        # deve poter distinguere «il job non e' mai partito» da un guasto della
        # sintesi, ed e' su quel tipo che `synthesize_chapter` risottomette.
        raise VoxcpmSottomissioneFallita(
            f"esauriti i tentativi di sottomissione ({e})") from None
    try:
        return risposta["id"]
    except (KeyError, TypeError) as e:
        # Un 2xx senza un id valido non e' un transitorio da ritentare: e'
        # una risposta che il worker non sa dare.
        raise VoxcpmJobError(f"risposta di /run senza un id valido: {e}")


# Tetto della GET /health chiamata dal campionatore di carico ogni 30 s: deve
# restare ben sotto il periodo di campionamento, o una RunPod lenta
# rallenterebbe tutta la telemetria di macchina.
_HEALTH_TIMEOUT_S = 5.0


def worker_health(*, session=None):
    """Contatori dei worker dell'endpoint, da GET /health. Non solleva mai.

    Ritorna il dict `workers` di RunPod (`running`, `idle`, `initializing`,
    `ready`, `throttled`, `unhealthy`, ...) con valori interi, oppure None se
    l'endpoint non e' configurato o la risposta non e' leggibile. None e non
    zero: un campione mancato non deve contare come "nessun worker attivo".
    """
    if not endpoint_id() or not api_key():
        return None
    ses = session or requests
    try:
        r = ses.get(f"{_base()}/health", headers=_headers(),
                    timeout=_HEALTH_TIMEOUT_S)
        if not (200 <= getattr(r, "status_code", 0) < 300):
            return None
        workers = (r.json() or {}).get("workers")
        if not isinstance(workers, dict):
            return None
        return {k: int(v) for k, v in workers.items()
                if isinstance(v, (int, float)) and not isinstance(v, bool)}
    except Exception:      # noqa: BLE001 - telemetria, best effort
        return None


def cancel_job(job_id, *, session=None):
    """Cancella un job in volo. Non solleva mai.

    Si chiama nei percorsi che stanno gia' fallendo: farla esplodere
    sostituirebbe l'errore vero con uno di rete. Un job abbandonato pero' va
    cancellato davvero, perche' continua a occupare la GPU e si paga a secondi.
    """
    ses = session or requests
    try:
        r = ses.post(f"{_base()}/cancel/{job_id}", headers=_headers(),
                     json=None, timeout=30)
        codice = getattr(r, "status_code", None)
        if codice is not None and not (200 <= codice < 300):
            _LOG.warning("cancel del job %s non confermata: HTTP %s",
                         job_id, codice)
    except Exception:      # noqa: BLE001 - best effort, per definizione
        pass


# Tick massimo della sonnellino a rate limitato in `_attendi_esito`: `cancelled`
# va controllato spesso durante l'attesa fra un poll e l'altro, non solo fra un
# poll e il successivo, altrimenti un `poll_s` di qualche decina di secondi (o
# un `job_timeout_s` di 1800s da attraversare intero) terrebbe un cancel
# dell'utente in sospeso per minuti (Review finale, Important F3).
_TICK_ANNULLAMENTO_S = 1.0


def _policy(tetto_exec):
    """L'Execution Timeout chiesto a RunPod: il tetto del client piu' il margine."""
    return {"executionTimeout": int((tetto_exec + _EXEC_TIMEOUT_MARGINE_S) * 1000)}


def run_job(payload, *, session=None, sleep=time.sleep, poll=None, timeout=None,
            queue_timeout=None, clock=time.time, on_queue=None, cancelled=None,
            on_billing=None, on_progress=None):
    """Sottomette il job e ne aspetta l'esito. Ritorna l'`output`.

    `/run` piu' polling su `/status`, mai `/runsync`: quello risponde 200 e
    senza `output` quando il job supera la finestra della richiesta, e il job
    continua a girare — e a essere pagato — senza che nessuno ne raccolga il
    risultato. Il primo job di una sessione quella finestra la supera sempre,
    per via del cold start di ~180 s (§9.1).

    Args:
        payload: il corpo completo, `{"input": {...}}`.
        session: oggetto con `post`/`get` alla `requests`. Il default e'
            `requests` stesso; nei test e' il doppio.
        sleep: funzione d'attesa. Iniettabile perche' un test del backoff non
            deve durare quanto il backoff.
        poll: secondi fra due sonde. `None` = da ambiente.
        timeout: tetto sull'esecuzione, in secondi. `None` = da ambiente.
        queue_timeout: tetto sull'attesa in coda. `None` = da ambiente.
        clock: sorgente del tempo, iniettabile come `sleep`.
        on_queue: callback opzionale `(secondi_in_coda)` chiamata mentre il
            job e' ancora in fila. Serve alla UI per dichiarare l'attesa
            invece di fingere un progresso che non c'e' (§9.1).
        cancelled: predicato opzionale senza argomenti.
            `None` (default) mantiene il comportamento precedente: nessun
            controllo durante l'attesa. Se passato, viene controllato a tick
            di al piu' `_TICK_ANNULLAMENTO_S` secondi durante il sonno fra un
            poll e l'altro: appena torna vero, il job viene cancellato e
            l'attesa si interrompe subito, senza aspettare il resto del tick
            di polling.
        on_billing: callback opzionale `(riga)` chiamata una volta quando il
            job raggiunge uno stato terminale, riuscito o no. La riga porta i
            numeri della FATTURA — `exec_s`, `queue_s`, `worker`, `gpu` — che
            stanno nella risposta di `/status` e non nell'output del worker.
            Serve a `gpu_cost_usd`: senza, il costo resta una stima sui
            caratteri.
        on_progress: callback opzionale `(riga)` chiamata a ogni sonda che
            trova un avanzamento parziale del worker: `{"phase",
            "chunks_done", "chunks_total"}`. Serve alla barra, che senza
            questo si muove solo a capitolo consegnato. Un worker che non lo
            pubblica non la fa chiamare mai.

    Raises:
        VoxcpmRimbalzato, VoxcpmMotoreCompromesso, VoxcpmBloccato,
        VoxcpmCodaSatura, VoxcpmAnnullato, VoxcpmSottomissioneFallita,
        VoxcpmJobError: vedi la tabella §9.4.
    """
    ses = session or requests
    attesa = poll_seconds() if poll is None else float(poll)
    tetto_exec = job_timeout_s() if timeout is None else float(timeout)
    tetto_coda = queue_timeout_s() if queue_timeout is None else float(queue_timeout)

    # L'Execution Timeout viaggia col job, non si affida alla console: e' il
    # tetto del client piu' il margine, cosi' i due non possono divergere.
    # Copia, non modifica: `synthesize_chapter` rilegge il suo payload.
    corpo = dict(payload)
    corpo.setdefault("policy", _policy(tetto_exec))
    job_id = _submit(corpo, ses, sleep)
    try:
        return _attendi_esito(job_id, ses, sleep, attesa, tetto_exec,
                              tetto_coda, clock, on_queue, cancelled=cancelled,
                              on_billing=on_billing, on_progress=on_progress)
    except BaseException:
        # Qualunque uscita che non sia il `return` di successo lascia un job
        # in volo, e RunPod lo fattura finche' gira: si cancella prima di
        # rilanciare, senza mai sostituire l'errore vero con uno di rete
        # (`cancel_job` non solleva mai). Se l'uscita e' gia' un
        # `VoxcpmAnnullato`, il job e' gia' stato cancellato da
        # `_attendi_esito`: `cancel_job` e' idempotente e non ripete l'HTTP
        # dell'annullamento a vuoto (l'endpoint risponde 2xx a un cancel su un
        # job gia' cancellato).
        cancel_job(job_id, session=ses)
        raise


def _pausa_annullabile(sleep, attesa, cancelled, annulla):
    """Dorme `attesa` secondi in tick di al piu' `_TICK_ANNULLAMENTO_S`,
    controllando `cancelled` dopo ogni tick (e prima, se `attesa` e' 0).

    Se l'annullamento arriva a meta' dell'attesa non si aspetta il resto:
    `annulla()` cancella su RunPod quello che sta girando e solleva
    `VoxcpmAnnullato`, invece di lasciare il chiamante in sonno fino al
    prossimo poll.
    """
    if cancelled is None:
        sleep(attesa)
        return
    rimanente = attesa
    while True:
        if cancelled():
            annulla()
        if rimanente <= 0:
            return
        tick = min(_TICK_ANNULLAMENTO_S, rimanente)
        sleep(tick)
        rimanente -= tick


def _dormi_annullabile(sleep, attesa, cancelled, job_id, ses):
    """`_pausa_annullabile` per un job `/run`: annullato, si cancella subito
    (RunPod lo fattura a secondi finche' gira)."""
    def annulla():
        cancel_job(job_id, session=ses)
        raise VoxcpmAnnullato(f"job {job_id} annullato durante l'attesa", job_id)
    _pausa_annullabile(sleep, attesa, cancelled, annulla)


def _riga_costo(on_billing, st, out, job_id):
    """Consegna a `on_billing` i numeri di fattura del job. Non solleva mai.

    La contabilita' e' un di piu': non deve mai portarsi via una sintesi
    riuscita ne' coprire l'errore vero di una fallita.
    """
    try:
        on_billing({
            "exec_s": float(st.get("executionTime") or 0) / 1000.0,
            "queue_s": float(st.get("delayTime") or 0) / 1000.0,
            "worker": out.get("worker") or "",
            "gpu": out.get("gpu") or "",
        })
    except Exception:      # noqa: BLE001 - best effort, per definizione
        _LOG.warning("riga di costo non registrata per il job %s", job_id)


def _riga_avanzamento(on_progress, out, job_id):
    """Consegna un avanzamento parziale al chiamante. Non solleva mai.

    Passano solo le righe complete. Un `output` assente, di forma diversa o
    con numeri assurdi non e' un errore da propagare: e' un worker di
    un'altra versione, che di questo canale non sa niente, e la barra deve
    solo restare ferma come faceva prima.

    I `bool` sono esclusi apposta: in Python `True` e' un `int`, e un
    `chunks_total` a `True` diventerebbe un denominatore di 1.
    """
    if not isinstance(out, dict):
        return
    fatti = out.get("chunks_done")
    totale = out.get("chunks_total")
    if not isinstance(totale, int) or isinstance(totale, bool) or totale <= 0:
        return
    if not isinstance(fatti, int) or isinstance(fatti, bool) or fatti < 0:
        return
    try:
        on_progress({"phase": str(out.get("phase") or ""),
                     "chunks_done": fatti, "chunks_total": totale})
    except Exception:      # noqa: BLE001 - best effort, per definizione
        _LOG.warning("avanzamento non registrato per il job %s", job_id)


def _residuo_di_avanzamento(out):
    """Riconosce, a stato terminale, l'ultima riga d'avanzamento rimasta in
    `output` invece di un vero esito.

    E' la controparte di `_riga_avanzamento`: quella la consuma quando il job
    e' ancora `IN_PROGRESS`, questa la scarta quando il job e' gia' finito.
    Il campo e' lo stesso perche' il worker scrive gli stessi
    `chunks_done`/`chunks_total` in entrambi i casi — se il worker muore
    senza rispondere (OOM, segfault, kill), l'SDK non manda mai l'esito
    finale e il record RunPod conserva quella riga com'era, non svuotata.
    Scambiarla per un `output` vero butterebbe via `st["error"]` — la sola
    stringa di RunPod che porti "out of memory"/"cuda" — e declasserebbe un
    guasto ritentabile (`VoxcpmMotoreCompromesso`) a un `VoxcpmJobError`
    nudo, che il ciclo di `synthesize_chapter` non cattura.

    Una riga d'avanzamento porta `chunks_total` *e* `chunks_done`, e *mai*
    `error`: nessun esito vero ha questa forma (il riuscito porta
    `failed_indices`/`audio_b64`/`chunks`, il rifiutato porta `error`,
    `engine_dead` o `bounced`).
    """
    if "error" in out:
        return False
    totale = out.get("chunks_total")
    fatti = out.get("chunks_done")
    if not isinstance(totale, int) or isinstance(totale, bool) or totale <= 0:
        return False
    if not isinstance(fatti, int) or isinstance(fatti, bool) or fatti < 0:
        return False
    return True


def _esito_terminale(st, job_id, on_billing=None):
    """L'esito di un job in stato terminale: l'`output` se e' riuscito,
    altrimenti l'eccezione della tabella §9.4.

    `st` ha la forma della risposta di `/status`, che e' anche quella delle
    righe dei risultati di un batch (`status`, `output`, `error`,
    `executionTime`, `delayTime`): i due trasporti si giudicano allo stesso
    modo. La riga di fattura va a `on_billing` prima del verdetto.
    """
    stato = st.get("status")
    out = st.get("output")
    out = out if isinstance(out, dict) else {}
    if _residuo_di_avanzamento(out):
        # Il worker e' morto senza mai scrivere l'esito: quello che
        # resta in `output` e' ancora una riga d'avanzamento, non un
        # esito. Trattarla come assente riporta `dettaglio` qui sotto
        # su `st.get("error")`.
        out = {}
    if on_billing is not None:
        # Prima di decidere se questo e' un successo o un guasto: la
        # GPU che si e' fermata a meta' l'abbiamo comprata lo stesso, e
        # se la riga uscisse solo dal ramo riuscito il costo dei
        # ritentativi sparirebbe dal conto. `executionTime` e
        # `delayTime` sono millisecondi, e li mette RunPod, non il
        # worker: sono la fattura, non il cronometro dell'handler.
        _riga_costo(on_billing, st, out, job_id)
    if stato == "COMPLETED" and not out.get("error"):
        return out
    # L'`output` per primo, quando c'e': il worker che rifiuta o che
    # muore risponde con un dizionario — `engine_dead`, `bounced`, la
    # scheda, la VRAM libera — mentre `error` di RunPod e' la sola
    # stringa. Leggere prima quella butterebbe via proprio i campi
    # messi li' per diagnosticare il guasto.
    dettaglio = json.dumps(out) if out else json.dumps(
        st.get("error") or st)
    testo = f"job {job_id} {stato}: {_accorcia_dettaglio(dettaglio)}"
    if out.get("error") and len(dettaglio) > (_DETTAGLIO_TESTA
                                              + _DETTAGLIO_CODA):
        # Su un'uscita lunga (chunk_samples, verifiche) la chiave
        # `error` cade nel mezzo tagliato via: senza questa riga il
        # motivo del guasto non resta in nessun log.
        testo += f" | error: {str(out['error'])[:_DETTAGLIO_CODA]}"
    # FAILED con un esito del worker che non lamenta nulla: a chiudere il job
    # e' stata RunPod, e il perche' sta solo nel suo `error`, che il dettaglio
    # qui sopra non legge. Il 12/12/2026 (o5aJtd-4dKGpZIQyH5RaTg) un capitolo
    # di 52 minuti finito oltre l'Execution Timeout e' arrivato cosi': senza
    # questa riga la causa non e' rimasta in nessun log, e il VoxcpmJobError
    # nudo ha ucciso un libro di 216 capitoli con 211 gia' pronti.
    # Solo un esito con la forma del riuscito: un `traceback` del worker senza
    # `error` resta del worker e si classifica come prima.
    chiuso_da_runpod = (
        any(k in out for k in ("audio_seconds", "chunk_samples",
                               "failed_indices", "audio_b64", "s3"))
        and not any(out.get(k) for k in ("error", "engine_dead", "bounced",
                                         "traceback")))
    if chiuso_da_runpod:
        motivo = st.get("error")
        motivo = (motivo if isinstance(motivo, str)
                  else json.dumps(motivo) if motivo else "nessun motivo")
        testo += f" | runpod: {motivo[:_DETTAGLIO_CODA]}"
        dettaglio += "\n" + motivo
    if (stato in ("TIMED_OUT", "CANCELLED") or chiuso_da_runpod
            or _EXEC_TIMEOUT_RUNPOD in dettaglio.lower()):
        # RunPod l'ha chiuso lei, non il worker: e' "partito e mai
        # arrivato", cioe' esattamente VoxcpmBloccato (§9.4) — non un
        # generico VoxcpmJobError non ritentabile. L'Execution Timeout
        # dell'endpoint arriva come FAILED, ma e' lo stesso caso.
        raise VoxcpmBloccato(testo, job_id)
    raise _errore_del_job(out, testo, job_id, completo=dettaglio)


# Sondaggi di fila tollerati quando /status risponde con la pagina HTML del
# proxy invece che col JSON dell'API (a 2 s di polling, circa un minuto).
_BORDO_HTML_MAX = 30


def _pagina_del_bordo(r):
    """True se la risposta e' una pagina HTML, cioe' viene dal proxy davanti
    all'API e non dall'API, che risponde sempre in JSON."""
    ct = str((getattr(r, "headers", None) or {}).get("Content-Type") or "").lower()
    if "text/html" in ct:
        return True
    testa = (getattr(r, "text", "") or "").lstrip()[:15].lower()
    return testa.startswith(("<!doctype html", "<html"))


def _attendi_esito(job_id, ses, sleep, attesa, tetto_exec, tetto_coda, clock,
                    on_queue, cancelled=None, on_billing=None,
                    on_progress=None):
    """Il polling vero e proprio: isolato per poterlo avvolgere in un solo
    `try/except` che cancella il job su qualunque uscita non riuscita."""
    t0 = clock()
    t_run = None
    bordo = 0   # pagine d'errore del proxy di fila (vedi _pagina_del_bordo)
    while True:
        if cancelled is not None and cancelled():
            cancel_job(job_id, session=ses)
            raise VoxcpmAnnullato(
                f"job {job_id} annullato durante l'attesa", job_id)
        trascorso = clock() - t0
        if t_run is None:
            if trascorso > tetto_coda:
                raise VoxcpmCodaSatura(
                    f"job {job_id} mai partito: {trascorso / 60:.0f} min in "
                    f"coda, oltre i {tetto_coda / 60:.0f} concessi. "
                    f"L'endpoint e' saturo, non lento", job_id)
        elif clock() - t_run > tetto_exec:
            raise VoxcpmBloccato(
                f"job {job_id} oltre {tetto_exec:.0f}s di esecuzione: il "
                f"worker non sta avanzando, si cancella e si rifa", job_id)

        try:
            r = ses.get(f"{_base()}/status/{job_id}", headers=_headers(),
                        timeout=60)
        except requests.RequestException:
            # Il job sull'endpoint vive per conto suo: una sonda che non passa
            # e' un problema nostro, e abbandonarlo qui lascerebbe una GPU
            # accesa e pagata.
            _dormi_annullabile(sleep, attesa, cancelled, job_id, ses)
            continue

        if r.status_code >= 400:
            if r.status_code in _HTTP_TRANSIENT:
                # Stesso criterio di `_submit`: un 429/5xx e' del server che
                # respira, non del job. Si riprova a sondare.
                _dormi_annullabile(sleep, attesa, cancelled, job_id, ses)
                continue
            if _pagina_del_bordo(r) and bordo < _BORDO_HTML_MAX:
                # La pagina d'errore del proxy davanti all'API, non una
                # risposta dell'API: il job non c'entra (409 HTML su un job
                # di 43 chunk, MO-YBYqLqmjA7sopBfmUuA 25/11/2026). Si
                # risonda, ma solo per un tratto: un blocco del proxy che
                # dura resta un errore, non un'attesa fino al tetto di coda.
                bordo += 1
                _dormi_annullabile(sleep, attesa, cancelled, job_id, ses)
                continue
            # Un 401/403/404 non migliora aspettando: la chiave revocata resta
            # revocata. Non e' ritentabile, e Task 7 non deve riscoprirlo
            # dopo aver aspettato fino al tetto di coda o di esecuzione.
            raise VoxcpmJobError(
                f"job {job_id}: HTTP {r.status_code} su /status: "
                f"{r.text[:200]}", job_id)
        st = r.json()
        bordo = 0

        stato = st.get("status")
        if t_run is None and stato == "IN_PROGRESS":
            t_run = clock()
        if stato in ("COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT"):
            return _esito_terminale(st, job_id, on_billing)

        # Dopo il blocco degli stati terminali, non prima: nessun parziale
        # puo' essere scambiato per un esito, e l'uscita dal ciclo resta
        # governata dai soli COMPLETED/FAILED/CANCELLED/TIMED_OUT.
        if on_progress is not None and stato == "IN_PROGRESS":
            _riga_avanzamento(on_progress, st.get("output"), job_id)
        if t_run is None and on_queue is not None:
            on_queue(trascorso)
        _dormi_annullabile(sleep, attesa, cancelled, job_id, ses)


# --------------------------------------------------------------------------
# Un capitolo, un job (§7.3)
# --------------------------------------------------------------------------

# Aderenza al testo e al riferimento. E' il default di lettura del client
# (`voxcpm_book.py`, CFG_READ): alzarlo irrigidisce la dizione, abbassarlo
# fa divagare la voce dal campione.
CFG_READ = 2.0

# Concorrenza minima: sotto i 4 chunk in volo il worker paga piu' overhead di
# quanto guadagni in stabilita', e il capitolo che non passa a 4 non passa.
_CONCURRENCY_FLOOR = 4

# Di quanto si stringe la concorrenza a ogni rifacimento (motore
# compromesso, worker bloccato, chunk a silenzio): 32 -> 24 -> 18. Prima era
# un quarto (32 -> 8 -> 4): sul capitolo da 2064 chunk del 13/10/2026 il
# rifacimento a 8 avrebbe quadruplicato un giro gia' di 22 minuti, per un
# guasto (un chunk non tornato) che col carico non c'entrava. Il tetto dei
# segmenti (`chunk_reuse.voxcpm_segments`) limita gia' quanto lavoro si perde.
_CONCURRENCY_SHRINK = 0.75

# FIFO, non LRU: le voci di un libro sono poche (una manciata di personaggi),
# il tetto serve solo contro un chiamante che passasse voice_id a raffica
# (es. un audit su tutto il catalogo) senza mai liberare la cache.
_CLONE_CACHE_MAX = 16
_clone_cache = collections.OrderedDict()
_clone_lock = threading.Lock()

# Indirezione sul sonno, cosi' i test della politica di ritentativo non
# durano quanto le pause che verificano.
_dormi = time.sleep


def invalidate_clone_cache():
    """Svuota la cache dei campioni codificati. La chiamano i test."""
    with _clone_lock:
        _clone_cache.clear()


# Il taglio del campione di ogni voce (`voice_clone_audio.short_prefix`) si
# calcola una volta e resta su disco: costa una trascrizione. Chiave: l'id
# di catalogo, o `mine:<id del record>` per le voci campionate (mai il token,
# che e' un segreto). Una voce senza punto di taglio sicuro resta scritta con
# `cut_s` nullo, cosi' non si ritrascrive a ogni capitolo. Retention: una
# voce non ricalcolata da `_PREFISSI_KEEP_DAYS` esce e si rifa' al prossimo uso.
_PREFISSI_KEEP_DAYS = 180
_PREFISSI_RETRY_SEC = 600      # dopo un whisper occupato o spento
_prefissi_riprova = {}


def _pota_prefissi(d):
    soglia = time.time() - _PREFISSI_KEEP_DAYS * 86400
    for k in [k for k, v in d.items()
              if not isinstance(v, dict) or (v.get("ts") or 0) < soglia]:
        del d[k]


_prefissi = monthly_ledger.JsonDoc(lambda: fileio.data_path("voxcpm_prefissi.json"),
                                   prune=_pota_prefissi)


def _prefisso_corto(chiave, firma, wav_path, lingua, testo):
    """Il taglio `{"cut_s", "text"}` per questa voce, o None: campione intero.

    `firma` cambia quando cambia il campione; con la durata cercata e la
    trascrizione decide se il taglio su disco vale ancora. `wav_path` e' una
    funzione: il file si tocca solo se c'e' da trascrivere.
    """
    target = voice_clone_audio.prefix_target_sec()
    if target <= 0:
        return None
    impronta = hashlib.sha1(testo.encode("utf-8")).hexdigest()[:12]
    sig = f"{firma}:{target:g}:{impronta}"
    voce = _prefissi.read().get(chiave)
    if isinstance(voce, dict) and voce.get("sig") == sig:
        return voce if voce.get("cut_s") else None
    if time.monotonic() < _prefissi_riprova.get(chiave, 0.0):
        return None
    try:
        taglio = voice_clone_audio.short_prefix(wav_path(), lingua, testo, target=target)
    except voice_clone_audio.AsrUnavailable as e:
        _prefissi_riprova[chiave] = time.monotonic() + _PREFISSI_RETRY_SEC
        _LOG.warning("prefisso corto di %s rimandato, campione intero: %s", chiave, e)
        return None
    with _prefissi.mutate() as d:
        d[chiave] = {"sig": sig, "ts": int(time.time()),
                     "cut_s": taglio["cut_s"] if taglio else None,
                     "text": taglio["text"] if taglio else ""}
    _LOG.info("prefisso corto di %s: %s", chiave,
              f"{taglio['cut_s']:.2f} s" if taglio else "nessun taglio sicuro, campione intero")
    return taglio


def stop_min_factor():
    """Di quanto una lettura puo' correre piu' del campione della sua voce
    prima che lo stop del modello non valga; 0 = leva spenta."""
    return _f("ABM_VOXCPM_STOP_MIN_FACTOR", 1.6, floor=0.0)


def stop_extra_steps():
    """Quanti passi il worker genera ancora dopo lo stop del modello
    (`stop_extra_steps`, un passo = 0,16 s di audio); 0 = leva spenta.

    Lo stop arriva spesso un passo prima che l'ultima sillaba sia chiusa:
    la lettura finisce brusca e la verifica del worker la ricompra. Misure
    del 18/11/2026 su un capitolo di 111 chunk, tre semi: con un passo i
    sospetti scendono, con due il modello attacca un suono nuovo che resta
    tagliato a meta' e i sospetti salgono oltre la partenza. Il tetto a 1
    sta li' per questo.
    """
    return min(1, max(0, _i("ABM_VOXCPM_STOP_EXTRA_STEPS", 1)))


def _passo_minimo(testo, secondi):
    """`stop_min_cps` per il worker: il ritmo, in caratteri al secondo, oltre
    il quale un chunk e' troppo corto per essere stato letto tutto.

    Il metro e' la voce stessa: i caratteri della trascrizione del campione
    intero sui suoi secondi. Un numero fisso non regge, perche' il passo
    cambia da voce a voce (13 car/s una voce campionata lenta, 22 la piu'
    svelta del catalogo, 5 il cinese). Sulle prove del 17/11/2026 le letture
    intere non hanno mai superato 1,42 volte il passo del campione, quelle
    mozzate di netto partono da 1,7: `ABM_VOXCPM_STOP_MIN_FACTOR` sta in mezzo.
    Con una soglia a 1,68 volte, su 333 letture la leva e' scattata 34 volte:
    20 code recuperate, nessuna lettura buona rovinata.
    """
    fattore = stop_min_factor()
    if fattore <= 0 or not secondi or secondi <= 0 or not testo:
        return None
    return round(len(testo) / secondi * fattore, 1)


def _secondi_wav(path):
    try:
        with contextlib.closing(wave.open(path, "rb")) as w:
            return w.getnframes() / float(w.getframerate())
    except (wave.Error, EOFError, OSError, ZeroDivisionError):
        return None


def voice_clone_token(voice_id):
    """Il token se `voice_id` e' una voce campionata (`voxcpm:mine:<token>`),
    altrimenti None. Non apre lo store: e' solo sintassi."""
    return _clone_token(voice_id, strict=False)


def _lingua_voce(voice_id):
    """La lingua a due lettere della voce: dal catalogo o dal record clone.
    ValueError se la voce non esiste, come `parse_voice_id`."""
    if voice_clone_token(voice_id) is not None:
        import voice_clone
        lang = voice_clone.language_of(voice_id)
        if not lang:
            raise ValueError("voce campione sconosciuta")
        return lang.lower()
    return _norm_lang(voxcpm_catalog.parse_voice_id(voice_id)["locale"])


# Passo base delle voci campionate, prima della velocita' del proprietario.
# Le voci di catalogo hanno il loro in `_velocita.csv` (default 0,93).
PASSO_VOCE_CAMPIONATA = 1.0


def passo_di_voce(voice_id):
    """Il passo a cui e' stirata la clip comune della voce, dal catalogo.

    Una voce campionata (`voxcpm:mine:`) legge a `PASSO_VOCE_CAMPIONATA` per la
    velocita' scelta dal proprietario (`voice_clone.speed_of`): il campione e'
    la sua voce vera, non una clip stirata a 0,93.

    Una voce di catalogo sparita da una rigenerazione legge al default: e' lo
    stesso passo con cui escono le clip che non hanno una riga in
    `_velocita.csv`.
    """
    if voice_clone_token(voice_id) is not None:
        import voice_clone
        try:
            k = voice_clone.speed_for_voice_id(voice_id)
        except Exception:
            k = voice_clone.SPEED_DEFAULT
        return round(PASSO_VOCE_CAMPIONATA * float(k), 3)
    try:
        return float(voxcpm_catalog.parse_voice_id(voice_id)["speed"])
    except ValueError:
        return voxcpm_catalog.SPEED_DEFAULT


def speed_effettiva(passo_voce, rate):
    """Il passo da chiedere al worker: quello della voce, per il cursore.

    `+10%` su una voce a 0,88 da' 0,968. L'utente chiede il dieci per cento
    in piu' di quello che ascolta nella clip, non di una velocita' cruda che
    non ha mai sentito (decisione dell'utente, 14 settembre 2026). Un cursore
    illeggibile vale zero. Il risultato sta nell'intervallo del worker.
    """
    pct = _parse_rate_pct(rate)
    return max(0.5, min(2.0, round(float(passo_voce) * (1.0 + pct / 100.0), 3)))


def denoise_mine():
    """Vero se i campioni degli utenti vanno puliti dal worker (`denoise`).

    Solo le voci `voxcpm:mine`: il campione registrato dall'utente arriva da
    un microfono qualunque, in una stanza qualunque, e il fondo si clona. Il
    catalogo no: quei campioni sono gia' stati scelti e spolverati a orecchio,
    e una voce approvata non si rifa'. `ABM_VOXCPM_DENOISE_MINE=0` spegne la
    pulizia senza toccare il codice, per l'A/B o se il worker la sbagliasse.
    Un worker che non conosce il campo lo ignora: niente da coordinare col
    deploy dell'immagine.

    Dal 5/10/2026 e' solo un ripiego: il campione lo pulisce il server quando
    partono le demo (`voice_clone.denoise_sample`), e `clone_block` manda
    `denoise` solo per le voci il cui campione non e' ancora stato pulito.
    Sulla GPU del worker la pulizia mandava in OOM il motore.
    """
    return env_str("ABM_VOXCPM_DENOISE_MINE", "1") != "0"


def clone_block(voice_id):
    """I campi del payload che determinano la voce, in modalita' `hifi`.

    `hifi` per tutte le voci (§7.4): prefisso piu' riferimento. Il canale che
    porta l'identita' e' `prompt_wav_b64`, misurato il 2026-08-28 incrociando
    i due canali — il risultato segue il prefisso e ignora il riferimento.
    Per questo `prompt_text` e' un requisito duro: senza la trascrizione
    esatta il prefisso non entra nel canale che conta e la resa crolla a
    quella di `reference`, gia' giudicata inaccettabile.

    Il risultato e' memorizzato per `voice_id`: il wav non cambia, e su un
    libro da quaranta capitoli sarebbero quaranta letture identiche.

    Per gli id `voxcpm:mine:<token>` il campione e la frase vengono da
    `voice_clone.resolve`, a ogni chiamata; la cache e' la stessa, per
    `voice_id`, ma vale finche' il wav ha lo stesso mtime.

    Col blocco viaggia `stop_min_cps` (`_passo_minimo`): la durata minima
    sotto cui il worker non accetta lo stop del modello, misurata sul passo
    del campione intero; e `stop_extra_steps` (`stop_extra_steps()`), il
    passo in piu' dopo lo stop. Serve il motore con le leve (abm-voxcpm-worker
    a5e9a86 o successivo): un worker piu' vecchio rifiuta il job.

    Dal 18/11/2026 campione e frase partono tagliati alla fine di una frase,
    intorno a `ABM_VOXCPM_PREFIX_TARGET_SEC` secondi (`_prefisso_corto`): un
    prefisso lungo fa chiudere il chunk a meta' frase. Dove un taglio sicuro
    non c'e' parte il campione intero, come prima.
    """
    # La voce batch e' la stessa del fast: stesso blocco, stessa cache.
    voice_id = fast_voice_id(voice_id)
    # Il flag si decide a ogni chiamata e non si memorizza: spegnere la
    # pulizia dall'ambiente deve valere dal job dopo, non dal riavvio.
    # Le voci utente si risolvono sempre: il campione puo' essere stato pulito
    # sul server (voice_clone.denoise_sample) dopo che la cache l'ha letto, e
    # allora cambia il file e il worker non deve ripulirlo.
    tok = voice_clone_token(voice_id)
    with _clone_lock:
        pronto = _clone_cache.get(voice_id)
    extra, firma = {}, None
    if tok is not None:
        import voice_clone       # foglia rispetto a questo modulo; import qui
        # per non caricare lo store quando si servono solo voci di catalogo
        try:
            risolta = voice_clone.resolve(voice_id)
        except voice_clone.VoiceGone as e:
            # Una voce gia' in cache finisce il libro anche se nel frattempo
            # e' stata cancellata, come quando la cache non si rivalidava.
            if pronto is not None:
                return {**pronto[1], **pronto[2]}
            # stessa famiglia d'errore delle voci di catalogo sparite (§9.4)
            raise ValueError(str(e)) from e
        wav_path, prompt_text = risolta["wav_path"], risolta["prompt_text"]
        mtime = os.stat(wav_path).st_mtime_ns
        taglio = _prefisso_corto(f"mine:{risolta['id']}", mtime, lambda: wav_path,
                                 risolta["lang"], prompt_text)
        passo = _passo_minimo(prompt_text, _secondi_wav(wav_path))
        if denoise_mine() and not risolta.get("denoised"):
            extra = {"denoise": True}
    else:
        rec = voxcpm_catalog.parse_voice_id(voice_id)
        prompt_text, mtime = rec["transcript"], None
        taglio = _prefisso_corto(voice_id, rec["duration_s"],
                                 lambda: voxcpm_catalog.sample_path(voice_id),
                                 rec["lang"], prompt_text)
        passo = _passo_minimo(prompt_text, rec["duration_s"])
    coda = stop_extra_steps()
    firma = (mtime, taglio["cut_s"] if taglio else None, passo, coda)
    if pronto is not None and pronto[0] == firma:
        return {**pronto[1], **extra}

    if tok is None:
        wav_path = voxcpm_catalog.sample_path(voice_id)
    dati = None
    if taglio:
        try:
            dati = voice_clone_audio.cut_wav_bytes(wav_path, taglio["cut_s"])
            prompt_text = taglio["text"]
        except (ValueError, EOFError, wave.Error) as e:
            _LOG.warning("taglio del campione di %s fallito, campione intero: %s",
                         "voce campionata" if tok is not None else voice_id, e)
    if dati is None:
        with open(wav_path, "rb") as f:
            dati = f.read()
    wav = base64.b64encode(dati).decode("ascii")
    blocco = {
        "prompt_wav_b64": wav,
        "prompt_format": "wav",
        "prompt_text": prompt_text,
        "reference_wav_b64": wav,
        "reference_format": "wav",
    }
    if passo:
        blocco["stop_min_cps"] = passo
    if coda:
        blocco["stop_extra_steps"] = coda
    with _clone_lock:
        _clone_cache[voice_id] = (firma, blocco, extra)
        if len(_clone_cache) > _CLONE_CACHE_MAX:
            _clone_cache.popitem(last=False)
    return {**blocco, **extra}


# Chiavi di un output di job che si possono stampare in un messaggio
# d'errore. Whitelist e non l'intero dict: l'output porta anche URL firmati
# (get/put su R2), che nei log non devono mai finire.
_CHIAVI_DIAGNOSTICA = ("error", "format", "bytes", "chunks")


def _riassunto(out):
    """Estratto sicuro di un output di job, per i messaggi d'errore."""
    ridotto = {k: out.get(k) for k in _CHIAVI_DIAGNOSTICA if k in out}
    return json.dumps(ridotto)[:300]


def _breve(errore):
    """Messaggio di un errore su una riga sola, tagliato per il log."""
    return " ".join(str(errore).split())[:300]


# Ritentativi del download dell'intermedio da R2. Il capitolo e' gia'
# sintetizzato e sta su R2: rifare la GET costa secondi, rifare il capitolo
# costa minuti di GPU, e perdere il job costa il libro intero. Il 2026-09-08
# un `ChunkedEncodingError` (connessione caduta a meta' corpo) al capitolo
# 247 di 250 ha buttato via quattro ore di sintesi: da qui i tentativi.
# Dieci prove, con pausa che raddoppia da 2 s fino a un tetto di 60 s
# (2, 4, 8, 16, 32, poi 60 x4): in tutto circa cinque minuti di attesa,
# abbastanza per lasciar passare un intoppo di rete o di R2, e molto meno
# della validita' della GET firmata (`storage_backend._PRESIGN_TTL`, sei
# ore), quindi l'attesa non la fa scadere.
_SCARICA_TENTATIVI = 10
_SCARICA_PAUSA_SEC = 2.0
_SCARICA_PAUSA_MAX_SEC = 60.0


def _scarica_ritentabile(codice):
    """Se un fallimento della GET merita un altro tentativo.

    Senza codice HTTP (connessione caduta, corpo troncato, timeout) o con un
    5xx/429 la causa e' transitoria. Un altro 4xx no: una firma scaduta o una
    chiave assente restano tali, e ritentare rimanderebbe solo il verdetto.
    """
    return _retry.is_transient_http(codice)


def _scarica(url, dest):
    """Scrive in `dest` il corpo di `url`, senza tenerlo tutto in memoria.

    Il PCM di un capitolo a 48 kHz sta sulle decine di megabyte: leggerlo in
    una stringa moltiplicherebbe la memoria del server per il numero di
    capitoli in volo.

    Un fallimento di rete transitorio si ritenta (`_SCARICA_TENTATIVI`
    volte, vedi `_scarica_ritentabile`); esaurite le prove, o su un errore
    che non passera' da solo, esce come `VoxcpmConsegnaFallita` e non come
    `requests.HTTPError`: e' il contratto dichiarato da `synthesize_chapter`,
    che su quel tipo risottomette il capitolo, e chi chiama non deve
    conoscere il trasporto per capire cosa e' successo.
    Il messaggio non riporta `url`: e' una GET firmata, e finirebbe nei log.
    """
    tmp = dest + ".part"

    def _dettaglio(e):
        codice = getattr(getattr(e, "response", None), "status_code", None)
        return codice, (f"HTTP {codice}" if codice else type(e).__name__)

    def _once(_tentativo):
        try:
            with requests.get(url, stream=True, timeout=300) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for pezzo in r.iter_content(chunk_size=1 << 20):
                        if pezzo:
                            f.write(pezzo)
            os.replace(tmp, dest)
        finally:
            # Un fallimento a meta' lascia un `.part` orfano: sul prossimo
            # tentativo scriverebbe su un file gia' li', ingannando chi
            # guarda solo la dimensione.
            if os.path.exists(tmp):
                os.remove(tmp)

    def _avviso(tentativo, e, pausa):
        _LOG.warning(
            "scaricamento del capitolo da R2 fallito (%s), tentativo "
            "%d di %d: riprovo fra %.0f s",
            _dettaglio(e)[1], tentativo + 1, _SCARICA_TENTATIVI, pausa)

    try:
        _retry.retry_call(
            _once, attempts=_SCARICA_TENTATIVI, sleep=_dormi, on_retry=_avviso,
            is_retryable=lambda e: (isinstance(e, requests.RequestException)
                                    and _scarica_ritentabile(_dettaglio(e)[0])),
            wait=lambda t, _e: _retry.backoff(t, base=_SCARICA_PAUSA_SEC, cap=_SCARICA_PAUSA_MAX_SEC))
    except requests.RequestException as e:
        raise VoxcpmConsegnaFallita(
            f"scaricamento del capitolo da R2 fallito: {_dettaglio(e)[1]}"
        ) from e


def _cancella_intermedio(key):
    """Cancella l'intermedio R2. Non solleva mai.

    Si chiama quando il capitolo e' gia' scritto (o gia' scartato): una
    cancellazione fallita lascia solo un oggetto orfano su R2, non deve
    buttare via lavoro gia' fatto.
    """
    import storage_backend
    try:
        storage_backend.delete_object(key)
    except Exception:      # noqa: BLE001 - best effort, per definizione
        _LOG.warning("cancellazione R2 non riuscita per la chiave %s", key)


# --- puntini di sospensione ----------------------------------------------
# VoxCPM legge «…» come la parola «punto»: sul collaudo del 9/9/2026 «per un
# affare umano… il paragone e'» usciva «umano punto il paragone». Provato a
# mano, una virgola al posto dei puntini rende la lettura giusta. La regola
# sta qui, sul chunk che parte per il worker, e non nella catena comune di
# `prepare_tts_text`: gli altri motori leggono i puntini come una pausa
# lunga, e trasformarli in virgola per tutti accorcerebbe pause che oggi
# suonano bene. Copre «…», «...», «. . .» e le loro combinazioni.
_PUNTINI_RE = re.compile(r"[ \t]*(?:\u2026|\.[ \t]?\.[ \t]?\.)(?:[ \t]?[.\u2026])*")
_VIRGOLETTE = "\u00ab\u00bb\"\u201c\u201d\u2018\u2019'()[]"


def normalizza_puntini(testo):
    """I puntini di sospensione diventano virgola o punto, secondo cio' che segue.

    Virgola se la frase continua (segue una minuscola, anche dopo una
    virgoletta), punto se ne comincia un'altra (maiuscola, cifra, fine del
    chunk): la pausa resta e le due frasi non si incollano. In testa alla
    frase, o dopo un altro segno di fine frase o una virgola, i puntini
    cadono e basta: «, e poi» non e' una cosa da leggere.

    Il segno non si incolla mai alla parola dopo: se i puntini erano attaccati
    al seguito ci va uno spazio, altrimenti resta una parola sola che il TTS
    legge di corsa. Davanti a una virgoletta o a una parentesi lo spazio non
    serve e non si mette.
    """
    if not testo:
        return testo

    def _sostituisci(m):
        # I puntini si mangiano gli spazi che li precedono, non quelli che li
        # seguono: se subito dopo c'e' una lettera o una cifra, il segno che
        # mettiamo resterebbe attaccato a quella parola.
        attaccato = testo[m.end():m.end() + 1].isalnum()
        prima = testo[:m.start()].rstrip(" \t")
        if not prima or prima[-1] in ".!?:;,\n":
            return " " if (prima and attaccato) else ""
        dopo = testo[m.end():].lstrip(" \t" + _VIRGOLETTE)
        primo = dopo[:1]
        segno = "," if (primo.isalpha() and primo.islower()) else "."
        return segno + " " if attaccato else segno

    return _PUNTINI_RE.sub(_sostituisci, testo)


# --- file di numeri ---------------------------------------------------------
# Le tabelle di un PDF arrivano appiattite in righe di soli numeri: «59 (70)
# 53 (64) 32 (50) 14 (28)», «1.300 1.540 3.000 13.250». Su quelle righe VoxCPM
# non chiude la sequenza: il chunk supera i 180 s del worker, che si spegne
# come motore compromesso, e il capitolo ricade a ogni ritentativo perche' il
# testo e' lo stesso (30/10/2026, job wUwQYx3g: chunk 81, 82 e 91 del
# capitolo 7 su tre worker, libro perso all'80%). In un audiolibro una fila
# di cifre non si ascolta comunque: si toglie dal chunk che parte per il
# worker e restano le etichette («Vereinigtes Königreich.»). Sul chunk e non
# sul capitolo (`prepara_capitolo`): il piano non cambia, e i chunk gia'
# sintetizzati di un job interrotto restano riusabili.
_FILA_MIN_NUMERI = 5
_NUMERO_RE = re.compile(r"[(\[]?[-+−]?\d[\d.,:/'’]*%?[)\]]?[.,;:]?")
# Le caselle vuote della tabella: contano come parte della fila, non come numeri.
_CASELLA_VUOTA_RE = re.compile(r"[—–-]+[.,;:]?")
_FINE_FRASE = ".!?;:"


def togli_file_di_numeri(testo):
    """Toglie le file di almeno `_FILA_MIN_NUMERI` numeri di seguito.

    Un numero e' una cifra con i suoi separatori, la percentuale e le
    parentesi («1.300», «(70)», «15%», «1940.»); dentro la fila valgono anche
    le caselle vuote («— — —»). Il segno che chiudeva la fila passa alla
    parola prima, cosi' «Russland 6 (7) ... 13 (28).» diventa «Russland.» e la
    frase dopo non ci si incolla. Un testo senza file torna identico; uno che
    resterebbe senza lettere pure: un chunk vuoto il worker non lo sintetizza.
    """
    if not testo:
        return testo
    tenute, fila = [], []
    tolto = False

    def _chiudi_fila():
        nonlocal tolto
        if sum(1 for p in fila if _NUMERO_RE.fullmatch(p)) < _FILA_MIN_NUMERI:
            tenute.extend(fila)
        else:
            tolto = True
            fine = fila[-1][-1]
            if fine in _FINE_FRASE and tenute and tenute[-1][-1] not in _FINE_FRASE + ",":
                tenute[-1] += fine
        fila.clear()

    for parola in testo.split():
        if _NUMERO_RE.fullmatch(parola) or _CASELLA_VUOTA_RE.fullmatch(parola):
            fila.append(parola)
            continue
        _chiudi_fila()
        tenute.append(parola)
    _chiudi_fila()
    pulito = " ".join(tenute)
    if not tolto or not any(c.isalpha() for c in pulito):
        return testo
    return pulito


# Segni che a fine enunciato restano sospesi: la frase continua nel chunk
# dopo, ma per il modello quello e' tutto il testo che c'e'.
_CODA_SOSPESA = ",;:"

# Terminatori che chiudono gia' un capitolo (i CJK compresi: un punto latino
# dopo «。» il modello lo leggerebbe) e segni che invece lo lasciano appeso,
# da sostituire col punto: i sospesi e il trattino di una parola spezzata
# dal PDF a fine pagina («I dis-»).
_CAPITOLO_CHIUSO = ".!?…。．！？｡"
_CAPITOLO_APPESO = _CODA_SOSPESA + "-–—、，；："


def chiudi_capitolo(testo):
    """Il capitolo con un punto in fondo, se non finisce gia' una frase.

    Il worker smussa ogni giunzione il cui chunk non finisce con un
    terminatore: la tratta come un taglio a meta' frase e porta il silenzio
    alla pausa breve. Dentro un lotto (piu' capitoli in un job RunPod, vedi
    generation_engine._voxcpm_lotti) il confine fra due capitoli e' una
    giunzione come le altre. `_ensure_heading_pause` chiude solo un'ultima
    riga breve e isolata: un capitolo che finisce con un paragrafo lungo
    spezzato a meta' frase arrivava appeso e perdeva la pausa di fine
    capitolo.

    Il punto va prima delle virgolette e delle parentesi di chiusura, e al
    posto dei segni appesi: «FULFILL-ING' "» -> «FULFILL-ING.' "», «dis-» ->
    «dis.». Lo spazio in coda resta com'era.
    """
    if not testo:
        return testo
    corpo = testo.rstrip()
    t = corpo.rstrip(_VIRGOLETTE + " \t\r\n")
    if not t or t[-1] in _CAPITOLO_CHIUSO:
        return testo
    base = t.rstrip(_CAPITOLO_APPESO + " \t\r\n")
    if not base:
        return testo
    fine = "" if base[-1] in _CAPITOLO_CHIUSO else "."
    return base + fine + corpo[len(t):] + testo[len(corpo):]


def prepara_capitolo(testo):
    """Il ritocco VoxCPM sul testo intero del capitolo, prima della spezzatura.

    Prima i puntini (che guardano il seguito), poi la chiusura del capitolo:
    i puntini in fondo diventano gia' un punto e la chiusura li trova chiusi.
    """
    return chiudi_capitolo(normalizza_puntini(testo))


def pulisci_coda(testo):
    """Toglie la virgola (o il punto e virgola, o i due punti) rimasta in coda.

    Quando una frase supera il cap, `tts_split` la spezza sui breakpoint
    deboli e il pezzo se ne va con la virgola attaccata in fondo. Il chunk
    tagliato a meta' frase deve arrivare al modello come arriva qualunque
    altro taglio dello splitter, cioe' senza punteggiatura finale; il segno
    tolto viaggia a parte in `giunti`, per la pausa della giunzione.

    Il «punto» detto a voce del collaudo del 9/9/2026, attribuito qui alla
    virgola in coda, stava invece in testa al chunk dopo, che cominciava in
    minuscolo: il worker incollava la trascrizione del campione al chunk
    senza spazio («binario.a favore»). Corretto nel worker il 2/10/2026
    (abm-voxcpm-worker f648eac, `_prompt_separato`).

    Non tocca i terminatori veri (. ! ? ...): li' la pausa e' dovuta.
    """
    if not testo:
        return testo
    pulito = testo.rstrip()
    while pulito and pulito[-1] in _CODA_SOSPESA:
        pulito = pulito[:-1].rstrip()
    return pulito if pulito else testo


def segno_sospeso(testo):
    """Il segno che `pulisci_coda` toglierebbe, o stringa vuota.

    Il worker il testo lo riceve gia' ripulito e non ha modo di sapere se quel
    taglio stava su una virgola o in mezzo a un sintagma: la pausa che merita
    e' diversa, quindi il segno glielo diciamo a parte.
    """
    if not testo:
        return ""
    pulito = testo.rstrip()
    return pulito[-1] if pulito and pulito[-1] in _CODA_SOSPESA else ""


# La coda che il worker confronta e' lunga `verifica.CODA_CAR` caratteri: la
# stessa finestra va ritagliata qui, altrimenti «attesa» e «udita» nel log
# parlano di due pezzi di testo diversi e affiancarle non dice niente.
_CODA_DIAGNOSI_CAR = 60
# Quante code tagliate finiscono nel log per capitolo. Il dataset le tiene
# tutte: il log serve a far vedere il difetto a chi sta guardando, non a
# contarlo.
_CODA_DIAGNOSI_LOG_MAX = 5
# Le misure del giudizio del worker, nell'ordine in cui vanno lette: prima
# cosa ha sentito l'ASR, poi cosa ha visto il segnale, poi le regole che
# hanno deciso.
_CODA_DIAGNOSI_MISURE = ("scoperti", "scoperti_grezzi", "caduta",
                         "silenzio_ms", "resa", "livello", "mozza",
                         "conclamato", "fioco", "numeri", "grafia",
                         "sospetto")


def _dettaglio_code_tagliate(indici, giudizi, testi, campioni=None,
                             sample_rate=48000):
    """Una riga per chunk consegnato con la coda ancora tagliata.

    Il worker su questi chunk spende tutti i suoi giri e poi li consegna
    comunque, allegando in `verify_details` il giudizio dato a ognuno —
    compreso `detto`, la coda come l'ASR l'ha sentita. Finora l'app buttava
    via quel blocco e delle code tagliate restava il solo conteggio: nessun
    modo di distinguere una frase davvero mozza da un falso allarme del
    confronto con l'ASR o della misura del segnale, e quindi nessun modo di
    tarare alcunche' senza tirare a indovinare. Qui coda attesa e coda udita
    finiscono affiancate, con le misure che hanno deciso.

    Il giudizio manca se il worker e' di una versione precedente: resta la
    riga col solo indice e la coda attesa, che e' comunque piu' di zero.

    `campioni` sono i `chunk_samples` del worker: con quelli la riga dice
    anche dove comincia il chunk dentro il PCM del capitolo (`inizio_s`), che
    e' il punto da cui ascoltarlo. Senza, la chiave non c'e': uno zero
    manderebbe ad ascoltare l'inizio del capitolo.
    """
    inizi = None
    if isinstance(campioni, list) and len(campioni) == len(testi) and sample_rate:
        try:
            inizi, somma = [], 0
            for n in campioni:
                inizi.append(somma / float(sample_rate))
                somma += int(n)
        except (TypeError, ValueError):
            inizi = None
    fuori = []
    for i in indici:
        try:
            idx = int(i)
        except (TypeError, ValueError):
            continue
        testo = testi[idx] if 0 <= idx < len(testi) else ""
        riga = {"chunk": idx,
                "coda_attesa": testo[-_CODA_DIAGNOSI_CAR:],
                "detto": ""}
        if inizi is not None and 0 <= idx < len(inizi):
            riga["inizio_s"] = round(inizi[idx], 2)
        # Le chiavi di `verify_details` sono stringhe (JSON), ma un worker
        # che passasse interi non deve far sparire la diagnosi.
        g = giudizi.get(str(idx))
        if g is None:
            g = giudizi.get(idx)
        if isinstance(g, dict):
            riga["detto"] = str(g.get("detto") or "")
            for k in _CODA_DIAGNOSI_MISURE:
                if k in g:
                    riga[k] = g[k]
        fuori.append(riga)
    return fuori


def _riga_coda_tagliata(d):
    """La riga di diagnosi in una stringa sola, per il log."""
    misure = " ".join("%s=%s" % (k, d[k])
                      for k in _CODA_DIAGNOSI_MISURE if k in d)
    return ("chunk %d | attesa: %r | udita: %r | %s"
            % (d["chunk"], d.get("coda_attesa", ""), d.get("detto", ""),
               misure))


def _stats_vuote():
    """Le misure di un capitolo prima di qualunque job: tutte a zero.

    Una sola forma per `/run` e per il batch, cosi' l'accumulo in
    `generation_engine` legge le stesse chiavi da entrambi.
    """
    return {"sample_rate": 0, "chars": 0, "audio_seconds": 0.0,
            "tts_seconds": 0.0, "jobs": 0, "redone": 0, "bounced": 0,
            # Strutturalmente sempre 0: un tentativo con chunk a silenzio
            # non arriva mai al `return` sotto (si rifa' o solleva), quindi
            # la consegna che esce da questo ciclo non ne ha mai.
            "failed_chunks": 0, "bytes": 0,
            # Campioni di ogni chunk dentro il PCM consegnato, in ordine:
            # servono a chi manda piu' capitoli in un job solo per
            # ritagliarli. Vuota se il worker non li manda.
            "chunk_samples": [],
            # Le code che il worker ha verificato e consegnato lo stesso,
            # ancora tagliate dopo i suoi ritentativi. Non fanno fallire
            # niente: sono l'unica traccia che resta di una frase finita a
            # meta', e senza questo numero il difetto arriva nell'M4B senza
            # che nessuno lo sappia.
            "code_tagliate": 0,
            # E per ognuna di quelle code, il giudizio che il worker le ha
            # dato: la coda attesa e quella udita affiancate, con le misure.
            # Senza questo il conteggio sopra dice che il difetto c'e' ma non
            # che cosa sia, e su un numero non si tara niente.
            "code_tagliate_dettaglio": [],
            # Le tre misure che dicono quanto e' costata la verifica e
            # quanto e' servita. `code_tagliate` da solo conta i falliti
            # ma non i tentati: un capitolo con zero code tagliate puo'
            # aver richiesto sei ritentativi o nessuno, e la differenza e'
            # esattamente cio' che dice se la verifica sta lavorando.
            "verifica_chunk": 0,       # chunk passati sotto l'ASR
            "verifica_sospetti": 0,    # ritentativi giudicati necessari
            # Necessari ma mai tentati: sopra il tetto (VERIFY_MAX_FRAC) il
            # worker rigenera solo i rotti conclamati. Sono difettosi
            # quanto i falliti, ma nessun tentativo li ha mancati.
            "verifica_rinunciati": 0,
            "verifica_giri": 0,        # giri di rigenerazione spesi
            # La curva dei rientri: quanti chunk sono tornati sani al primo
            # giro, quanti al secondo, quanti al terzo. `verifica_giri` dice
            # quanti giri ha speso il capitolo, `code_tagliate` quanti chunk
            # non sono rientrati: nessuno dei due dice se un giro in piu'
            # pagherebbe. Questa lista si', perche' e' la sola che mostra se
            # il recupero sta ancora rendendo quando i giri finiscono.
            "verifica_rientri": [],
            # Gli allarmi che il rilevatore ha visto e taciuto perche' la
            # coda conteneva un numero: l'ASR scrive «1967» dove il testo
            # dice «millenovecentosessantasette», e senza questa regola il
            # chunk sano si ricomprava tre volte. Contarli e' l'unico modo
            # di accorgersi se la regola smette di funzionare — una lingua
            # nuova, una grafia che le tabelle non conoscono.
            "verifica_numerali": 0,        # code con un numero dentro
            "verifica_falsi_numerali": 0,  # di quelle, allarmi spenti
            # Lo stesso per la regola della grafia, l'altro vizio del
            # riconoscitore: «di se» dove il testo dice «disse». Contatore
            # separato perche' i due difetti non si guastano insieme, e un
            # totale unico nasconderebbe quale dei due sta cedendo.
            "verifica_falsi_grafia": 0,
            # Le code che solo la prova della parola assolveva («controcult»
            # per «controcultura», 4 ottobre 2026): dal worker dc468e0 si
            # ricomprano lo stesso. Quante erano, e quante un take nuovo ha
            # letto per intero: la differenza e' cio' che resta in dubbio, e
            # non sta in `code_tagliate`.
            "verifica_dubbi": 0,
            "verifica_dubbi_chiariti": 0,
            # Le code dove Whisper era andato in loop su una parola tagliata
            # («della L'Ori de L'Ori» per «della loro ideologia.», 5 ottobre
            # 2026): dal worker 73a455c il loop si toglie prima del
            # confronto, e qui si conta quante volte e' servito.
            "verifica_ripetizioni": 0,
            # Chunk caduti a silenzio e poi ricuciti nel capitolo rimandando
            # al worker solo loro (`_rattoppa_silenzi`), e quanti dei caduti
            # erano scaduti (oltre CHUNK_TIMEOUT) anziche' in errore: la
            # differenza dice se il guasto e' il tempo o il motore.
            "silenzi_rattoppati": 0,
            "chunk_scaduti": 0,
            # Una riga per job SOTTOMESSO, non per job riuscito: i tentativi
            # buttati via sono GPU comprata, ed e' il conto sui caratteri a
            # non vederli.
            "runpod": []}


_APERTA_RE = re.compile(r"\s*[(\[]\s*")
_CHIUSA_PAR_RE = re.compile(r"\s*[)\]]")
_VIRGOLA_PRIMA_RE = re.compile(r"(?:\s*,)+\s*(?=[,.;:!?…])")
_VIRGOLA_DOPO_RE = re.compile(r"([.;:!?…—–])\s*,\s*")
_VIRGOLA_AI_BORDI_RE = re.compile(r"^\s*,\s*|\s*,\s*$")
_SEGNO_E_SPAZIO = r"\1 "
_INCISO_FRASE_RE = re.compile(
    r"(^|[.!?…][\"»”’]*)\s*[(\[]([^()\[\]]*)[)\]](?=\s+[A-ZÀ-Ý])")


def _inciso_frase(m):
    dentro = m.group(2).strip().rstrip(",;: ")
    if not dentro:
        return m.group(1)
    chiusa = "" if dentro[-1] in ".!?…" else "."
    return f"{m.group(1)} {dentro}{chiusa}".lstrip()


def sciogli_parentesi(testo):
    """Le parentesi che arrivano fin qui diventano incisi tra virgole.

    Di norma il testo tra parentesi non arriva al motore (`text_reflow`
    lo toglie); arriva quando l'utente ha chiesto di leggerlo. VoxCPM pero'
    una parentesi non la sa leggere: salta l'inciso, lo biascica o ripete le
    parole intorno. Prova del 18/11/2026 sui 24 chunk con parentesi di una
    tesi, 72 letture per condizione: 30 letture con parole perse (140 parole)
    con le parentesi, 10 (19 parole) con lo stesso testo fra virgole.
    """
    if not testo or not any(c in testo for c in "()[]"):
        return testo
    # Un inciso che segue un punto fermo (o apre il chunk, prima di una
    # maiuscola) e' una frase sua: si chiude col punto, non con la virgola.
    sciolto = _INCISO_FRASE_RE.sub(_inciso_frase, testo)
    sciolto = _APERTA_RE.sub(", ", sciolto)
    sciolto = _CHIUSA_PAR_RE.sub(", ", sciolto)
    sciolto = _VIRGOLA_PRIMA_RE.sub("", sciolto)
    sciolto = _VIRGOLA_DOPO_RE.sub(_SEGNO_E_SPAZIO, sciolto)
    sciolto = _VIRGOLA_AI_BORDI_RE.sub("", sciolto)
    sciolto = re.sub(" {2,}", " ", sciolto)
    return sciolto or testo


def _chunk_pronti(chunks, capitolo):
    """I chunk come li legge il modello. `pulisci_coda` e `segno_sospeso`
    partono da qui, cosi' testo e pausa della giunzione restano coerenti."""
    normalizzati = [normalizza_puntini(c) for c in chunks]
    pronti = [sciogli_parentesi(togli_file_di_numeri(c)) for c in normalizzati]
    _tabelle = [i for i, c in enumerate(normalizzati) if togli_file_di_numeri(c) != c]
    if _tabelle:
        _LOG.warning("capitolo %s: tolte file di numeri (tabelle) dai chunk %s",
                     capitolo, ", ".join(str(i) for i in _tabelle[:20]))
    return pronti


def _payload_capitolo(pronti, clone, conc, lingua, speed, key, put_ttl=None):
    """Il corpo di un job `generate` per un capitolo (o un lotto).

    `pronti` sono i chunk di `_chunk_pronti`; `key` la chiave R2
    dell'intermedio, vuota per l'audio inline; `put_ttl` la durata del link
    di upload (None = quella di default, il batch la allunga).
    """
    import storage_backend

    payload = {"input": {
        "action": "generate",
        "chunks": [pulisci_coda(c) for c in pronti],
        # Elenco parallelo: per ogni chunk il segno debole tolto dalla
        # coda. Il worker ci misura la pausa della giunzione.
        "giunti": [segno_sospeso(c) for c in pronti],
        **clone,
        "cfg": CFG_READ,
        "concurrency": conc,
        # PCM grezzo, non WAV: i capitoli vengono concatenati byte a byte
        # da `pcm_concat`, e un header WAV in mezzo finirebbe dentro
        # l'audio come rumore.
        "output_format": "pcm",
        "language": lingua,
    }}
    if speed is not None:
        # Il worker stira ogni chunk a questo passo prima di concatenare.
        payload["input"]["speed"] = speed
    if key:
        payload["input"]["s3"] = {
            "put_url": storage_backend.presigned_put_url(key, ttl=put_ttl),
            "key": key,
        }
    return payload


def _registra_esito(stats, out, inviati):
    """Le misure di un job riuscito in `stats`. Ritorna gli indici dei chunk
    caduti (lista vuota se nessuno). `inviati` sono i chunk del payload.

    Raises:
        VoxcpmJobError: risposta senza `failed_indices`.
    """
    if "failed_indices" not in out:
        # Assente e' un worker che non rispetta il protocollo, non un
        # worker senza chunk caduti: zero e assente non sono la
        # stessa cosa, e confonderli terrebbe un capitolo che nessuno
        # ha verificato.
        raise VoxcpmJobError(
            "risposta senza failed_indices: protocollo del worker "
            "non rispettato: " + _riassunto(out))

    stats["jobs"] += 1
    stats["sample_rate"] = stats["sample_rate"] or int(
        out.get("sample_rate") or 48000)
    # Non `+=`: i caratteri e i secondi d'audio del capitolo sono
    # quelli del tentativo che finisce per essere consegnato, non la
    # somma coi tentativi scartati per silenzio. `tts_seconds` invece
    # e' GPU pagata anche sul tentativo buttato via, e quella si
    # somma davvero.
    stats["chars"] = int(out.get("chars") or 0)
    stats["audio_seconds"] = float(out.get("audio_seconds") or 0.0)
    try:
        stats["chunk_samples"] = [
            int(n) for n in (out.get("chunk_samples") or [])]
    except (TypeError, ValueError):
        stats["chunk_samples"] = []
    # L'eco del passo applicato dal worker: e' la prova, nelle
    # statistiche del job, che il PCM consegnato e' gia' stirato.
    if "speed" in out:
        stats["speed"] = float(out["speed"])
    # Come `chars`: quello che conta e' il tentativo consegnato, non
    # la somma con quelli buttati via.
    _tagliate = out.get("chunks_difettosi") or []
    stats["code_tagliate"] = len(_tagliate)
    if _tagliate:
        _LOG.warning(
            "capitolo consegnato con %d code ancora tagliate "
            "(chunk %s): il worker ha esaurito i suoi ritentativi",
            len(_tagliate),
            ", ".join(str(i) for i in _tagliate[:10]))
        stats["code_tagliate_dettaglio"] = _dettaglio_code_tagliate(
            _tagliate, out.get("verify_details") or {},
            inviati,
            campioni=out.get("chunk_samples"),
            sample_rate=int(out.get("sample_rate") or 48000))
        for _d in stats["code_tagliate_dettaglio"][
                :_CODA_DIAGNOSI_LOG_MAX]:
            _LOG.warning("coda tagliata: %s", _riga_coda_tagliata(_d))
    # Come `chars`: le misure sono quelle del tentativo consegnato.
    # Il blocco manca se la verifica era spenta o se il worker e'
    # di una versione precedente, e allora restano gli zeri.
    _ver = out.get("verify") or {}
    if _ver:
        stats["verifica_chunk"] = int(
            _ver.get("chunks_verificati") or 0)
        stats["verifica_sospetti"] = len(
            _ver.get("sospetti_iniziali") or [])
        stats["verifica_rinunciati"] = len(
            _ver.get("rinunciati") or [])
        stats["verifica_giri"] = int(_ver.get("giri") or 0)
        # Assente sui worker precedenti: lista vuota, non zeri. Una
        # lista di zeri direbbe «nessuno e' rientrato», che e' il
        # contrario di «non lo sappiamo».
        stats["verifica_rientri"] = [
            int(x or 0) for x in (
                _ver.get("rientri_per_giro") or [])]
        stats["verifica_numerali"] = int(
            _ver.get("numerali") or 0)
        stats["verifica_falsi_numerali"] = int(
            _ver.get("falsi_numerali") or 0)
        # La gemella della precedente: gli allarmi spenti dalla
        # regola della grafia. Assente sui worker precedenti, e lo
        # zero e' la risposta giusta — quella regola li' non c'era.
        stats["verifica_falsi_grafia"] = int(
            _ver.get("falsi_grafia") or 0)
        # Assenti sui worker prima di dc468e0, che i dubbi non li
        # ricompravano: lo zero e' di nuovo la risposta giusta.
        stats["verifica_dubbi"] = len(_ver.get("dubbi") or [])
        stats["verifica_dubbi_chiariti"] = len(
            _ver.get("dubbi_chiariti") or {})
        # Assente prima del worker 73a455c: zero.
        stats["verifica_ripetizioni"] = int(
            _ver.get("ripetizioni") or 0)
    stats["tts_seconds"] += float(out.get("tts_seconds") or 0.0)
    return out["failed_indices"] or []


def synthesize_chapter(chunks, voice_id, dest_path, *, key="", session=None,
                       sleep=None, on_queue=None, cancelled=None,
                       on_progress=None, speed=None, posto=None):
    """Sintetizza un capitolo intero come un solo job. Scrive il PCM grezzo.

    Un job per capitolo (§7.3): il costo sta nell'accensione del worker, non
    nei caratteri, quindi un job da un chunk e uno da otto costano uguale, e
    l'accensione si ammortizza sui capitoli successivi finche' il worker resta
    caldo.

    Il ritentativo sta qui e non piu' in alto per la stessa ragione (§9.2):
    rifare il capitolo mentre il worker e' caldo costa secondi di GPU, rifarlo
    a freddo costa un'accensione intera. Vale anche quando la sintesi e'
    riuscita e a perdersi e' il viaggio dell'audio da R2
    (`VoxcpmConsegnaFallita`): il capitolo si risottomette fino a
    `DELIVERY_RETRIES` volte prima che il job fallisca, perche' l'8/9/2026 un
    download caduto al capitolo 247 di 250 ha buttato via quattro ore di
    sintesi e un rimborso intero.

    Args:
        chunks: i testi del capitolo, gia' spezzati da `tts_split`.
        voice_id: `voxcpm:v2:<locale>/<Nome>`.
        dest_path: dove scrivere il PCM 16 bit mono.
        key: chiave R2 dell'intermedio. Vuota o R2 spento = audio inline.
        session, sleep, on_queue: inoltrati a `run_job`.
        cancelled: predicato senza argomenti. Se vero prima di sottomettere,
            il job non parte: e' il momento in cui la spesa comincia.
        on_progress: callback opzionale degli avanzamenti parziali, inoltrata
            a `run_job` e spenta da `ABM_VOXCPM_PROGRESS=0`. Un capitolo
            rifatto ripubblica `chunks_done` da zero: la monotonia della
            barra e' responsabilita' del chiamante, non di qui.
        speed: il passo di lettura da chiedere al worker (gia' moltiplicato
            per il cursore, vedi `speed_effettiva`). `None` = non mandarlo.
            Se il worker lo echeggia, torna in `stats["speed"]`; se non lo
            echeggia (immagine precedente) la chiave manca e il chiamante
            deve stirare da se'.
        posto: il `_Posto` di `PostiRunpod.posto` che il capitolo occupa
            mentre un suo job e' su RunPod. Si prende prima di ogni
            sottomissione e si lascia appena il job e' chiuso, prima dello
            scaricamento e delle pause di ritentativo. `None` = nessun tetto.

    Returns:
        dict con `sample_rate`, `chars`, `audio_seconds`, `tts_seconds`,
        `jobs`, `redone`, `bounced`, `failed_chunks`, `code_tagliate`,
        `code_tagliate_dettaglio`,
        `verifica_chunk`, `verifica_sospetti`, `verifica_rinunciati`,
        `verifica_giri`, `verifica_rientri`, `verifica_numerali`,
        `verifica_falsi_numerali`, `verifica_falsi_grafia`, `verifica_dubbi`,
        `verifica_dubbi_chiariti`, `verifica_ripetizioni`, `bytes` e `runpod`,
        quest'ultima la lista delle righe di fattura (una per job sottomesso,
        rimbalzi e capitoli rifatti compresi) per `gpu_cost_usd`.

    Raises:
        ValueError: la voce non e' nel catalogo, o `chunks` e' vuoto
            (§9.4, casi normali).
        VoxcpmJobError e sottoclassi: vedi la tabella §9.4.
    """
    import storage_backend

    if not chunks:
        raise ValueError("synthesize_chapter: nessun chunk da sintetizzare")

    clone = clone_block(voice_id)      # prima di tutto: se la voce non c'e',
                                       # si scopre senza aver acceso nulla
    # La lingua della voce e' la lingua della lettura: nel catalogo ogni voce
    # ha il suo locale, e la voce si sceglie per il libro. Serve alla verifica
    # delle code sul worker, che senza la indovina da quattro secondi d'audio
    # e sbaglia piu' spesso. `clone_block` ha gia' respinto le voci che non
    # esistono, quindi qui il record c'e'.
    lingua = _lingua_voce(voice_id)
    riposa = sleep or _dormi
    su_r2 = bool(key) and storage_backend.is_enabled()
    stats = _stats_vuote()

    conc = concurrency()
    # La chiave porta job ABM e capitolo (`voxcpm/<job>/ch000001.pcm`): nel
    # log e' quella che lega la riga al libro. Senza, il nome del file.
    capitolo = key or os.path.basename(str(dest_path))
    motivo_rifaccio = ""
    tentativo, rimbalzi, riconsegne, risottomissioni = 0, 0, 0, 0
    pronti = _chunk_pronti(chunks, capitolo)

    def _riconsegna(e):
        # La sintesi c'e' stata, e' l'audio a non essere arrivato: si rifa'
        # il capitolo a concorrenza invariata (la GPU non c'entra) e senza
        # toccare il budget dei silenzi. Due strade portano qui: il download
        # fallito in `_consegna` e l'upload fallito sul worker.
        nonlocal riconsegne
        riconsegne += 1
        stats["redone"] += 1
        if riconsegne > DELIVERY_RETRIES:
            raise e
        _LOG.warning(
            "capitolo sintetizzato ma non consegnato (%s): lo risottometto, "
            "%d di %d", e, riconsegne, DELIVERY_RETRIES)

    while True:
        if cancelled is not None and cancelled():
            raise VoxcpmJobError("job annullato: nessun altro worker acceso")
        ultimo = tentativo >= SILENCE_RETRIES

        try:
            # Il payload dentro il posto: la firma dell'upload deve partire
            # da quando il job parte, non da quando ha cominciato ad
            # aspettare il suo turno.
            with _in_volo(posto, cancelled):
                payload = _payload_capitolo(pronti, clone, conc, lingua, speed,
                                            key if su_r2 else "")
                out = run_job(payload, session=session, sleep=riposa,
                              on_queue=on_queue, cancelled=cancelled,
                              on_billing=stats["runpod"].append,
                              on_progress=(on_progress if progress_enabled()
                                           else None))
        except VoxcpmRimbalzato as e:
            # Respinto senza essere partito: si rifa' uguale. La concorrenza
            # resta quella e il contatore dei tentativi veri non si muove,
            # perche' questo non e' un sintomo di carico ma di instradamento.
            rimbalzi += 1
            stats["bounced"] += 1
            if rimbalzi > BOUNCE_RETRIES:
                raise
            # Senza questa riga un libro con decine di rimbalzi (27/09/2026,
            # 60 su 57 capitoli) lascia nel log solo il totale dell'audit.
            _LOG.warning(
                "capitolo %s respinto dal worker (job %s): %s; riprovo, "
                "rimbalzo %d di %d", capitolo, e.job_id, _breve(e),
                rimbalzi, BOUNCE_RETRIES)
            # Una pausa che cresce, non un ritentativo immediato: il worker
            # guasto impiega ancora una decina di secondi a uscire, e finche'
            # e' li' respinge tutto.
            riposa(min(30, 10 * rimbalzi))
            continue
        except VoxcpmSottomissioneFallita as e:
            # Il job non e' mai partito: nessuna GPU spesa, niente da
            # cancellare, il capitolo e' intatto. Prima questo saliva come
            # `VoxcpmJobError` nudo e nessun ramo lo prendeva, quindi
            # un'interruzione di rete piu' lunga della finestra di `_submit`
            # uccideva il job intero (15/09/2026: ventuno capitoli su
            # ventiquattro, gia' sintetizzati e pagati, buttati via).
            # La pausa e' di minuti e non di secondi apposta: se la rete e'
            # stata giu' per i tre minuti di `_submit`, non torna nell'attimo
            # dopo, e rilanciare subito spenderebbe il budget a vuoto.
            risottomissioni += 1
            if risottomissioni > SUBMIT_CHAPTER_RETRIES:
                raise
            _LOG.warning(
                "capitolo mai sottomesso (%s): riprovo fra %d s, %d di %d",
                e, 60 * risottomissioni, risottomissioni,
                SUBMIT_CHAPTER_RETRIES)
            riposa(60 * risottomissioni)
            continue
        except VoxcpmConsegnaFallita as e:
            # L'upload sul worker e' caduto (`_errore_del_job`): RunPod ha
            # marcato FAILED un job che l'audio l'aveva prodotto. Un PUT
            # fallito a meta' puo' lasciare un oggetto: va tolto prima del
            # giro nuovo, che firma una URL fresca sulla stessa chiave.
            if su_r2:
                _cancella_intermedio(key)
            _riconsegna(e)
            continue
        except (VoxcpmBloccato, VoxcpmMotoreCompromesso) as e:
            # Stesso rimedio, due sintomi: il worker che si e' fermato e la
            # GPU che non ha retto vogliono entrambi un batch piu' stretto.
            if ultimo:
                raise
            motivo_rifaccio = "%s (job %s): %s" % (
                type(e).__name__, e.job_id, _breve(e))
            if isinstance(e, VoxcpmMotoreCompromesso):
                # Il worker guasto si sta spegnendo: va lasciato uscire
                # prima di rimettere il capitolo in coda (vedi
                # `dead_engine_pause_sec`).
                pausa = dead_engine_pause_sec()
                _LOG.warning(
                    "capitolo %s: motore compromesso (job %s), pausa di "
                    "%.0f s prima di risottometterlo", capitolo, e.job_id,
                    pausa)
                riposa(pausa)
        else:
            bad = _registra_esito(stats, out, payload["input"]["chunks"])
            if bad:
                # Il worker mette un secondo di silenzio al posto della frase
                # caduta e tira dritto, cosi' il capitolo resta allineato. Per
                # un audiolibro pero' quel silenzio e' una frase persa, e a
                # valle passerebbe ogni verifica: l'M4B corrisponderebbe
                # esattamente ai frammenti, silenzi compresi.
                cause, n_scaduti = _cause_silenzio(out, bad)
                stats["chunk_scaduti"] += n_scaduti
                _LOG.warning(
                    "capitolo %s: %d chunk su %d a silenzio (%s): li rimando "
                    "da soli", capitolo, len(bad), len(chunks), cause)
                try:
                    restano = _rattoppa_silenzi(
                        out, bad, pronti, dest_path, key=key, su_r2=su_r2,
                        conc=conc, clone=clone, lingua=lingua, speed=speed,
                        stats=stats, capitolo=capitolo, posto=posto,
                        cancelled=cancelled,
                        run_kw={"session": session, "sleep": riposa,
                                "on_queue": on_queue, "cancelled": cancelled})
                except VoxcpmConsegnaFallita as e:
                    _riconsegna(e)
                    continue
                if restano == []:
                    stats["bytes"] = os.path.getsize(dest_path)
                    stats["audio_seconds"] = round(
                        stats["bytes"] / 2.0 / (stats["sample_rate"] or 48000),
                        2)
                    return stats
                if restano:
                    bad = restano
                if su_r2:
                    _cancella_intermedio(key)
                if ultimo:
                    raise VoxcpmJobError(
                        f"{len(bad)} chunk su {len(chunks)} a silenzio anche a "
                        f"concorrenza {conc} ({cause}): il capitolo sarebbe "
                        f"bucato, non lo si tiene")
                motivo_rifaccio = "%d chunk su %d a silenzio (chunk %s)" % (
                    len(bad), len(chunks),
                    ", ".join(str(i) for i in bad[:10]))
            else:
                try:
                    scritti = _consegna(out, dest_path, key, su_r2, conc,
                                        len(chunks))
                except VoxcpmConsegnaFallita as e:
                    # L'intermedio su R2, se c'era, `_consegna` l'ha gia'
                    # cancellato: il giro nuovo ne carica uno fresco sulla
                    # stessa chiave.
                    _riconsegna(e)
                    continue
                stats["bytes"] = scritti
                return stats

        nuova_conc = max(_CONCURRENCY_FLOOR, int(conc * _CONCURRENCY_SHRINK))
        # Il rifacimento costa GPU gia' pagata e rallenta il capitolo: il
        # motivo va nel log, non solo il contatore `redone` dell'audit.
        _LOG.warning(
            "capitolo %s da rifare: %s; concorrenza %d -> %d, tentativo %d "
            "di %d", capitolo, motivo_rifaccio, conc, nuova_conc,
            tentativo + 1, SILENCE_RETRIES)
        conc = nuova_conc
        tentativo += 1
        stats["redone"] += 1


def _consegna(out, dest_path, key, su_r2, conc, n_chunk):
    """Porta l'audio del job in `dest_path`. Ritorna i byte scritti."""
    import storage_backend

    if su_r2:
        caricati = int((out.get("s3") or {}).get("bytes") or 0)
        if not caricati:
            raise VoxcpmConsegnaFallita(
                "il job non ha caricato niente su R2: " + _riassunto(out))
        try:
            _scarica(storage_backend.presigned_get_url(key), dest_path)
            scaricati = os.path.getsize(dest_path)
            if scaricati != caricati:
                # Un troncamento silenzioso scriverebbe un capitolo corto
                # senza che nulla a valle se ne accorga: l'M4B risulterebbe
                # comunque valido, solo piu' breve del dovuto.
                raise VoxcpmConsegnaFallita(
                    f"scaricamento troncato da R2: il worker ne ha caricati "
                    f"{caricati}, ne sono arrivati {scaricati}")
        finally:
            # L'oggetto su R2 e' un intermedio: il server ha gia' i byte,
            # tenerlo sarebbe pagare storage per una copia che nessuno
            # rilegge. Gira sempre, successo o no: un fallimento a meta'
            # lascia comunque un oggetto da non tenere.
            _cancella_intermedio(key)
        return scaricati

    audio = out.get("audio_b64")
    if not audio:
        raise VoxcpmJobError(
            f"risposta senza audio per {n_chunk} chunk a concorrenza {conc}: "
            + _riassunto(out))
    dati = base64.b64decode(audio)
    tmp = dest_path + ".part"
    with open(tmp, "wb") as f:
        f.write(dati)
    os.replace(tmp, dest_path)
    return len(dati)


def _cause_silenzio(out, bad):
    """Perche' i chunk `bad` sono caduti, in una riga, e quanti erano scaduti.

    `timeout_indices` c'e' dal worker che distingue il tetto dall'errore;
    `failed_errors` ({indice: "Tipo: messaggio"}) dal worker 2026-12. Senza,
    la riga lo dice: la causa sta solo nel log di RunPod.
    """
    caduti = set(bad)
    scaduti = sorted(int(i) for i in (out.get("timeout_indices") or [])
                     if int(i) in caduti)
    riga = "scaduti %d su %d" % (len(scaduti), len(bad))
    if scaduti:
        riga += " (chunk %s)" % ", ".join(str(i) for i in scaduti[:10])
    errori = out.get("failed_errors")
    if isinstance(errori, dict):
        altri = ["%s: %s" % (i, str(errori[str(i)])[:160]) for i in bad
                 if str(i) in errori and i not in scaduti]
        if altri:
            riga += "; errori " + "; ".join(altri[:5])
    elif "timeout_indices" not in out:
        riga = "causa non riportata dal worker"
    return riga, len(scaduti)


def _ricuci_pcm(dest_path, campioni, sostituti):
    """Riscrive il PCM del capitolo con `sostituti` ({indice: byte PCM}) al
    posto dei chunk omonimi; `campioni` sono i `chunk_samples` del PCM su
    disco. Copia a blocchi: un capitolo pesa anche centinaia di MB."""
    def _produci(tmp):
        with open(dest_path, "rb") as src, open(tmp, "wb") as dst:
            for i, n in enumerate(campioni):
                nbyte = 2 * n
                if i in sostituti:
                    src.seek(nbyte, os.SEEK_CUR)
                    dst.write(sostituti[i])
                    continue
                while nbyte:
                    blocco = src.read(min(nbyte, 1 << 20))
                    if not blocco:
                        raise VoxcpmJobError(
                            "PCM del capitolo piu' corto dei chunk_samples")
                    dst.write(blocco)
                    nbyte -= len(blocco)
        return True

    if not fileio.atomic_produce(dest_path, _produci):
        raise VoxcpmJobError("ricucitura del capitolo non scritta")


def _rattoppa_silenzi(out, bad, pronti, dest_path, *, key, su_r2, conc, clone,
                      lingua, speed, stats, capitolo, posto, cancelled, run_kw):
    """Rimanda al worker solo i chunk `bad` e ne ricuce l'audio nel capitolo.

    Il capitolo arriva in `dest_path` coi suoi silenzi, poi fino a
    `SILENCE_PATCH_RETRIES` job coi soli chunk caduti, a concorrenza piu'
    stretta; ogni chunk tornato sano prende il posto del suo secondo di
    silenzio, ritagliato coi `chunk_samples` dei due job. Le giunzioni dei
    chunk ricuciti restano quelle grezze del modello: una pausa un po' piu'
    lunga vale piu' di una frase persa.

    Returns:
        gli indici ancora a silenzio (lista vuota = capitolo sano in
        `dest_path`, con `stats["chunk_samples"]` aggiornati), oppure None se
        il rattoppo non si puo' fare (worker senza `chunk_samples`, job del
        rattoppo caduto) e il capitolo va rifatto intero.

    Raises:
        VoxcpmConsegnaFallita: l'audio del capitolo non e' arrivato.
    """
    campioni = [int(n) for n in (out.get("chunk_samples") or [])]
    if len(campioni) != len(pronti):
        return None
    _consegna(out, dest_path, key, su_r2, conc, len(pronti))
    if os.path.getsize(dest_path) != 2 * sum(campioni):
        _LOG.warning("capitolo %s: PCM di %d byte, chunk_samples per %d: "
                     "niente rattoppo", capitolo, os.path.getsize(dest_path),
                     2 * sum(campioni))
        return None
    chiave = (key + ".rattoppo") if su_r2 else ""
    restano = list(bad)
    for giro in range(1, SILENCE_PATCH_RETRIES + 1):
        if cancelled is not None and cancelled():
            raise VoxcpmJobError("job annullato: nessun altro worker acceso")
        conc = max(_CONCURRENCY_FLOOR, int(conc * _CONCURRENCY_SHRINK))
        sub = [pronti[i] for i in restano]
        try:
            with _in_volo(posto, cancelled):
                payload = _payload_capitolo(sub, clone, conc, lingua, speed,
                                            chiave)
                out2 = run_job(payload, on_billing=stats["runpod"].append,
                               **run_kw)
            stats["jobs"] += 1
            stats["tts_seconds"] += float(out2.get("tts_seconds") or 0.0)
            c2 = [int(n) for n in (out2.get("chunk_samples") or [])]
            if "failed_indices" not in out2 or len(c2) != len(sub):
                raise VoxcpmJobError("risposta del rattoppo senza "
                                     "failed_indices o chunk_samples")
            cad2 = {int(i) for i in out2["failed_indices"]}
            tmp = dest_path + ".rattoppo"
            try:
                _consegna(out2, tmp, chiave, su_r2, conc, len(sub))
                if os.path.getsize(tmp) != 2 * sum(c2):
                    raise VoxcpmJobError("PCM del rattoppo diverso dai "
                                         "suoi chunk_samples")
                sostituti = {}
                with open(tmp, "rb") as f:
                    for j, n in enumerate(c2):
                        dati = f.read(2 * n)
                        if j not in cad2:
                            sostituti[restano[j]] = dati
            finally:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        except VoxcpmJobError as e:
            if su_r2:
                _cancella_intermedio(chiave)
            _LOG.warning("capitolo %s: rattoppo dei silenzi caduto al giro %d "
                         "(%s): si rifa' il capitolo intero", capitolo, giro,
                         _breve(e))
            return None
        if sostituti:
            _ricuci_pcm(dest_path, campioni, sostituti)
            for i, dati in sostituti.items():
                campioni[i] = len(dati) // 2
            stats["silenzi_rattoppati"] += len(sostituti)
        restano = [restano[j] for j in sorted(cad2)]
        cause, n_scaduti = _cause_silenzio(
            out2, sorted(cad2))
        stats["chunk_scaduti"] += n_scaduti
        _LOG.warning(
            "capitolo %s: rattoppo giro %d di %d a concorrenza %d, %d chunk "
            "ricuciti, %d ancora a silenzio%s", capitolo, giro,
            SILENCE_PATCH_RETRIES, conc, len(sostituti), len(restano),
            (" (%s)" % cause) if restano else "")
        if not restano:
            break
    stats["chunk_samples"] = campioni
    return restano


# --- Trasporto batch -------------------------------------------------------
#
# Le route `/batch` di RunPod (spec catalogo §5.3): i lotti di un libro partono
# tutti insieme, girano su worker dedicati separati dal `/run` dei clienti e
# restano in coda finche' RunPod non ha capacita' (entro 24 h, senza orario).
# Il worker che finisce una richiesta trova subito la successiva: niente
# riaccensioni fra un lotto e l'altro, qualunque sia l'idle timeout
# dell'endpoint. Il payload e' quello di `synthesize_chapter`, l'esito si
# giudica con `_esito_terminale` e l'audio arriva con `_consegna`: cambia solo
# come si sottomette e si aspetta. Cio' che il batch non consegna lo rifa' il
# chiamante con `/run`.

# I link di upload devono sopravvivere all'attesa in coda: 7 giorni, il
# massimo di una firma SigV4.
_BATCH_PUT_TTL_S = 7 * 86400
# RunPod accetta al massimo 10 MiB per chiamata; ogni payload porta il
# campione della voce, quindi le richieste si mandano a gruppi.
_BATCH_BODY_MAX_BYTES = 8 * 1024 * 1024
_BATCH_PAGINA = 50
_BATCH_FINITO = ("COMPLETED", "FAILED", "CANCELLED")
_RICHIESTA_FINITA = ("COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT")
# L'elenco dei risultati di un batch appena chiuso puo' arrivare incompleto e
# con doppioni: il 04/12/2026 (batch 27a6e02c, 61 lotti tutti eseguiti una
# volta) la prima lettura ne ha dati 27, piu' 15 righe `<id>-e1` che ripetevano
# lotti gia' letti, e gli altri 34 si sono rifatti via `/run` a tariffa piena.
# Prima di quel ripiego l'elenco si rilegge, a pause di qualche decina di
# secondi, finche' compaiono tutti i lotti.
_BATCH_RILETTURE = 3
_BATCH_RILETTURA_PAUSA_S = 30.0


def transport(voice=None):
    """Come si sottomettono i lotti: `run` (default) o `batch`.

    Una voce del modello «ABM TTS (batch)» (`voxcpm:batch:`) va sempre in
    batch, anche in produzione: il cliente l'ha scelto e pagato per questo
    (02/12/2026). Per le altre voci il batch fa aspettare ore in coda ed e'
    solo per l'istanza locale che genera il catalogo gratuito
    (`ABM_VOXCPM_TRANSPORT=batch`); in produzione (`ABM_BASE_URL` https
    pubblico) resta `run` anche con l'env impostata: il risparmio non vale il
    ritardo sul libro del cliente (decisione 05/11/2026)."""
    if is_voxcpm_batch_voice(voice):
        return "batch"
    return "batch" if batch_transport("ABM_VOXCPM_TRANSPORT") else "run"


def batch_poll_seconds():
    """Secondi fra due letture dello stato del batch. Floor a 5."""
    return max(5.0, _f("ABM_VOXCPM_BATCH_POLL_S", 60.0))


def batch_timeout_s():
    """Tetto all'attesa del batch: oltre, si cancella e il resto va via `/run`.
    RunPod promette il batch entro 24 h; il default lascia due ore di margine."""
    return max(60.0, _f("ABM_VOXCPM_BATCH_TIMEOUT_S", 26 * 3600.0))


def _chiamata_batch(ses, sleep, metodo, percorso, corpo=None):
    """`_chiamata` con i tentativi esauriti tradotti nell'eccezione di dominio."""
    try:
        return _chiamata(ses, sleep, metodo, percorso, corpo)
    except _Transitorio as e:
        raise VoxcpmSottomissioneFallita(
            f"{percorso}: esauriti i tentativi ({e})") from None


def batch_create(payloads, *, session=None, sleep=time.sleep, on_batch_id=None):
    """Crea il batch e lo finalizza. Ritorna l'id.

    Il batch nasce vuoto e `on_batch_id` riceve l'id prima di qualunque altra
    cosa (un id perso e' GPU pagata e irrecuperabile); poi le richieste
    arrivano a gruppi sotto i 10 MiB e solo alla fine il batch si finalizza:
    un batch rimasto in bozza non parte e non costa.
    """
    ses = session or requests
    bid = _chiamata_batch(ses, sleep, "post", "/batch", [])["id"]
    if on_batch_id is not None:
        on_batch_id(bid)
    try:
        # Il corpo dell'aggiunta e' un array, come quello della creazione: la
        # forma `{"requests": [...]}` della documentazione l'API la rifiuta
        # con un 400 (04/11/2026).
        gruppo, peso = [], 0
        for p in payloads:
            n = len(json.dumps(p))
            if gruppo and peso + n > _BATCH_BODY_MAX_BYTES:
                _chiamata_batch(ses, sleep, "post", f"/batch/{bid}/requests", gruppo)
                gruppo, peso = [], 0
            gruppo.append(p)
            peso += n
        if gruppo:
            _chiamata_batch(ses, sleep, "post", f"/batch/{bid}/requests", gruppo)
        _chiamata_batch(ses, sleep, "post", f"/batch/{bid}/finalize")
    except BaseException:
        # Una bozza a meta' non parte e non costa, ma resta fra i batch attivi
        # dell'endpoint (dieci al massimo): si toglie subito.
        batch_cancel(bid, session=ses)
        raise
    return bid


def batch_status(batch_id, *, session=None, sleep=time.sleep):
    """Il riepilogo del batch (`status`, `requestTotal`, `requestCompleted`,
    `requestFailed`, ...)."""
    return _chiamata_batch(session or requests, sleep, "get", f"/batch/{batch_id}")


def batch_requests(batch_id, *, session=None, sleep=time.sleep):
    """Le richieste del batch con i loro esiti, pagina dopo pagina.

    Si va avanti finche' RunPod dice `hasMore` OPPURE finche' le righe lette
    non arrivano a `total`, e ci si ferma su una pagina vuota: la
    documentazione non garantisce che le due indicazioni siano coerenti, e un
    `hasMore` falso a meta' elenco lascerebbe da rifare via `/run` lotti gia'
    consegnati."""
    ses = session or requests
    offset = 0
    while True:
        pagina = _chiamata_batch(
            ses, sleep, "get",
            f"/batch/{batch_id}/requests?offset={offset}&limit={_BATCH_PAGINA}")
        righe = pagina.get("requests") or []
        yield from righe
        if not righe:
            return
        offset += len(righe)
        totale = pagina.get("total")
        mancano = isinstance(totale, int) and offset < totale
        if not pagina.get("hasMore") and not mancano:
            return


def batch_cancel(batch_id, *, session=None):
    """Cancella il batch: le richieste in coda non si pagano. Non solleva mai,
    come `cancel_job`: si chiama nei percorsi che stanno gia' uscendo."""
    try:
        _chiamata(session or requests, lambda _s: None, "post",
                  f"/batch/{batch_id}/cancel")
    except Exception as e:      # noqa: BLE001 - best effort, per definizione
        _LOG.warning("batch %s non cancellato: %s", batch_id, e)


def _annulla_batch(batch_id, ses):
    """Cancella il batch (le richieste in coda non si pagano) e lo dice."""
    batch_cancel(batch_id, session=ses)
    raise VoxcpmAnnullato(f"batch {batch_id} annullato", batch_id)


def _attendi_batch(batch_id, ses, sleep, clock, cancelled, on_counts, t0=None):
    """Aspetta che il batch finisca, a letture di `batch_poll_seconds`.

    Annullamento: il batch si cancella e sale `VoxcpmAnnullato`. Oltre
    `batch_timeout_s` da `t0` (default: adesso) si cancella e si torna: quello
    che e' finito si raccoglie lo stesso, il resto lo rifa' `/run`. Una lettura
    che non passa non ferma niente: il batch vive per conto suo, si riprova al
    giro dopo.

    Returns:
        True se il batch e' finito da se', False se l'ha chiuso il tetto.
    """
    if t0 is None:
        t0 = clock()

    def annulla():
        _annulla_batch(batch_id, ses)

    while True:
        if cancelled is not None and cancelled():
            annulla()
        try:
            st = batch_status(batch_id, session=ses, sleep=sleep)
        except VoxcpmSottomissioneFallita as e:
            _LOG.warning("stato del batch %s non letto (%s): riprovo", batch_id, e)
            st = {}
        if on_counts is not None and st:
            fatti = int(st.get("requestCompleted") or 0) + int(st.get("requestFailed") or 0)
            on_counts(fatti, int(st.get("requestTotal") or 0))
        if st.get("status") in _BATCH_FINITO:
            return True
        if clock() - t0 > batch_timeout_s():
            _LOG.warning("batch %s non finito in %.0f h: lo cancello, il resto va "
                         "via /run", batch_id, batch_timeout_s() / 3600)
            batch_cancel(batch_id, session=ses)
            return False
        _pausa_annullabile(sleep, batch_poll_seconds(), cancelled, annulla)


class _RaccoltaBatch:
    """Gli esiti di un batch chiuso, letti dall'elenco delle sue richieste.

    L'elenco si puo' leggere piu' volte: una riga gia' giudicata (stesso id)
    non si rigiudica, e una riga di un lotto gia' consegnato e' un doppione
    dell'elenco, non una seconda esecuzione (il 04/12/2026 il log dei worker
    contava 61 esecuzioni per 61 richieste mentre l'elenco ripeteva 15 lotti
    con id `<id>-e1`): non si scarica e non entra nel conto.

    Attributi letti dal chiamante: `esiti` allineata ai lotti (misure del
    lotto o None) e `scartate`, le righe di fattura delle richieste che non
    hanno consegnato niente. Le righe di fattura del batch portano
    `batch: True`, che `gpu_cost_usd` conta a modo suo.
    """

    def __init__(self, batch_id, items, inviati, conc):
        self.batch_id = batch_id
        self.items = items
        self.inviati = inviati
        self.conc = conc
        self.posto = {it["key"]: i for i, it in enumerate(items)}
        self.esiti = [None] * len(items)
        self.scartate = []
        self.giudicati = set()      # lotti con una riga terminale gia' giudicata
        self.lette = set()          # id delle righe gia' giudicate
        self.doppioni = 0
        self.righe = 0

    def assenti(self):
        """Quanti lotti non hanno ancora nessuna riga terminale nell'elenco."""
        return len(self.items) - len(self.giudicati)

    def leggi(self, righe):
        for riga in righe:
            self.righe += 1
            if riga.get("status") not in _RICHIESTA_FINITA:
                continue
            rid = riga.get("id", "")
            if rid in self.lette:
                continue
            self.lette.add(rid)
            chiave = ((riga.get("input") or {}).get("s3") or {}).get("key")
            i = self.posto.get(chiave)
            if i is not None and self.esiti[i] is not None:
                self.doppioni += 1
                continue
            self._giudica(riga, rid, chiave, i)

    def _giudica(self, riga, rid, chiave, i):
        fattura = []
        try:
            out = _esito_terminale(riga, rid,
                                   lambda r: fattura.append({**r, "batch": True}))
            if i is None:
                raise VoxcpmJobError(f"richiesta {rid} con una chiave non di questo libro")
            stats = _stats_vuote()
            stats["runpod"] = fattura
            bad = _registra_esito(stats, out, self.inviati[i])
            if bad:
                raise VoxcpmJobError(f"{len(bad)} chunk a silenzio (chunk {bad[:10]})")
            stats["bytes"] = _consegna(out, self.items[i]["dest"], chiave, True,
                                       self.conc, len(self.inviati[i]))
        except VoxcpmJobError as e:
            _LOG.warning("batch %s: lotto %s non consegnato (%s), andra' via /run",
                         self.batch_id, chiave, _breve(e))
            self.scartate.extend(fattura)
            if i is not None:
                self.giudicati.add(i)
            return
        self.esiti[i] = stats
        self.giudicati.add(i)

    def riepilogo(self, letture):
        """Una riga di log quando l'elenco non e' stato quello atteso."""
        if not (self.doppioni or self.assenti() or letture > 1):
            return
        _LOG.warning(
            "batch %s: elenco dei risultati letto %d volte (%d righe), %d lotti "
            "consegnati su %d, %d doppioni ignorati, %d lotti mai comparsi: "
            "andranno via /run", self.batch_id, letture, self.righe,
            sum(1 for e in self.esiti if e is not None), len(self.items),
            self.doppioni, self.assenti())


def synthesize_batch(items, voice_id, *, speed=None, batch_id=None,
                     on_batch_id=None, cancelled=None, on_counts=None,
                     started_at=None, session=None, sleep=time.sleep,
                     clock=time.time):
    """Sintetizza piu' lotti in un batch RunPod. Scrive il PCM di ogni lotto.

    Args:
        items: `[{"chunks": [...], "dest": path, "key": chiave_r2}, ...]`, un
            elemento per lotto. Le chiavi devono essere uniche: e' la chiave
            R2, che le righe del batch riportano nel loro `input`, a
            ricollegare ogni esito al suo lotto.
        voice_id, speed: come `synthesize_chapter`.
        batch_id: un batch gia' creato da riprendere (riavvio del server):
            niente si risottomette. Un batch rimasto in bozza si cancella e si
            ricrea.
        on_batch_id: riceve l'id appena il batch esiste, per persisterlo.
        cancelled: predicato senza argomenti; vero -> batch cancellato e
            `VoxcpmAnnullato`.
        on_counts: callback `(finite, totali)` a ogni lettura dello stato.
        started_at: epoch della creazione di `batch_id`, persistito dal
            chiamante: il tetto `batch_timeout_s` conta da li' anche dopo un
            riavvio, invece di ripartire a ogni deploy.

    Returns:
        `(esiti, scartate)`: `esiti` allineata a `items`, con le misure del
        lotto (forma di `_stats_vuote`, `bytes` scritti in `dest`) o None se il
        batch non l'ha consegnato; `scartate` sono le righe di fattura delle
        richieste che non hanno consegnato niente, GPU pagata da mettere
        comunque nel conto.

    Raises:
        VoxcpmUnavailable: R2 spento (il batch consegna solo da li').
        VoxcpmAnnullato: annullamento.
        VoxcpmSottomissioneFallita: il batch non si e' potuto creare.
    """
    import storage_backend

    if not storage_backend.is_enabled():
        raise VoxcpmUnavailable("il trasporto batch consegna solo via R2")
    ses = session or requests
    conc = concurrency()
    pronti = [_chunk_pronti(it["chunks"], it["key"]) for it in items]
    inviati = [[pulisci_coda(c) for c in pr] for pr in pronti]

    if batch_id:
        stato = batch_status(batch_id, session=ses, sleep=sleep).get("status")
        if stato == "DRAFT":
            batch_cancel(batch_id, session=ses)
            batch_id = None
    if not batch_id:
        started_at = None
        clone = clone_block(voice_id)
        lingua = _lingua_voce(voice_id)
        payloads = []
        for it, pr in zip(items, pronti):
            p = _payload_capitolo(pr, clone, conc, lingua, speed, it["key"],
                                  put_ttl=_BATCH_PUT_TTL_S)
            p["policy"] = _policy(job_timeout_s())
            payloads.append(p)
        batch_id = batch_create(payloads, session=ses, sleep=sleep,
                                on_batch_id=on_batch_id)
    finito = _attendi_batch(batch_id, ses, sleep, clock, cancelled, on_counts,
                            started_at)

    raccolta = _RaccoltaBatch(batch_id, items, inviati, conc)
    raccolta.leggi(batch_requests(batch_id, session=ses, sleep=sleep))
    letture = 1
    # Chiuso dal tetto, i lotti assenti sono quelli rimasti in coda: rileggere
    # non li fa comparire.
    while finito and raccolta.assenti() and letture <= _BATCH_RILETTURE:
        _LOG.warning("batch %s: %d lotti su %d assenti dall'elenco dei risultati, "
                     "lo rileggo fra %.0f s", batch_id, raccolta.assenti(),
                     len(items), _BATCH_RILETTURA_PAUSA_S)
        _pausa_annullabile(sleep, _BATCH_RILETTURA_PAUSA_S, cancelled,
                           lambda: _annulla_batch(batch_id, ses))
        raccolta.leggi(batch_requests(batch_id, session=ses, sleep=sleep))
        letture += 1
    raccolta.riepilogo(letture)
    for it, esito in zip(items, raccolta.esiti):
        if esito is None:
            _cancella_intermedio(it["key"])
    return raccolta.esiti, raccolta.scartate


def jobs_in_flight():
    """Capitoli sottomessi insieme. Floor a 1.

    Il default e' 2 e non 24 come la concorrenza dei chunk: quella misura il
    batch dentro un worker, questa quanti worker si accendono. Ogni job in
    piu' e' un'accensione in piu' se l'endpoint deve scalare, e l'accensione
    e' il costo dominante (§9.2).
    """
    return max(1, _i("ABM_VOXCPM_JOBS", 2))


class PostiRunpod:
    """I job RunPod di un libro in volo insieme, assegnati nell'ordine dei lotti.

    Il posto copre la vita del job su RunPod e non il viaggio dell'audio:
    `synthesize_chapter` lo lascia appena il job e' chiuso, e scarica il PCM
    da R2 mentre il lotto successivo e' gia' sottomesso. Finche' il posto
    durava fino allo scaricamento, il worker restava fermo oltre l'idle
    timeout dell'endpoint (5 s) e ogni lotto ripagava il build del motore
    (~200 s fatturati, misurato il 04/11/2026).

    Il primo ingresso di un lotto rispetta il suo `turno`: i thread sono piu'
    dei posti, e senza turno un thread appena libero potrebbe passare davanti
    a uno in attesa da prima, cioe' sottomettere i capitoli fuori ordine. I
    rientri (capitolo da rifare, lotto spezzato nei suoi capitoli) aspettano
    solo un posto libero: il loro turno l'hanno gia' avuto.
    """

    def __init__(self, quanti):
        self._cond = threading.Condition()
        self._liberi = max(1, int(quanti))
        self._prossimo = 0

    def posto(self, turno):
        """Il posto del lotto in posizione `turno` (0, 1, 2, ...)."""
        return _Posto(self, turno)

    def _prendi(self, posto, cancelled):
        while True:
            with self._cond:
                if self._liberi > 0 and (posto.entrato
                                         or posto.turno == self._prossimo):
                    self._liberi -= 1
                    posto.tenuto = True
                    if not posto.entrato:
                        posto.entrato = True
                        self._prossimo += 1
                        # Il turno dopo puo' essere gia' in attesa.
                        self._cond.notify_all()
                    return
                self._cond.wait(_TICK_ANNULLAMENTO_S)
            # Fuori dal lock: `cancelled` e' del chiamante, e non deve
            # bloccare chi sta lasciando un posto.
            if cancelled is not None and cancelled():
                raise VoxcpmAnnullato("job annullato in attesa di un posto "
                                      "su RunPod")

    def _lascia(self, posto):
        with self._cond:
            self._liberi += 1
            posto.tenuto = False
            self._cond.notify_all()


class _Posto:
    """Il posto di un lotto. Si prende e si lascia piu' volte, mai due volte
    di fila: `prendi` su un posto tenuto e `lascia` su uno libero non fanno
    niente. Lo usa un thread solo."""

    def __init__(self, posti, turno):
        self._posti = posti
        self.turno = turno
        self.entrato = False
        self.tenuto = False

    def prendi(self, cancelled=None):
        """Aspetta il posto. Solleva `VoxcpmAnnullato` se `cancelled()`."""
        if not self.tenuto:
            self._posti._prendi(self, cancelled)

    def lascia(self):
        if self.tenuto:
            self._posti._lascia(self)


@contextlib.contextmanager
def _in_volo(posto, cancelled):
    """Il posto per la durata di un job. Senza posto, nessun tetto."""
    if posto is None:
        yield
        return
    posto.prendi(cancelled)
    try:
        yield
    finally:
        posto.lascia()


def apply_rate(pcm_path, rate, sample_rate):
    """Applica la velocita' di lettura al PCM, sul posto. Ritorna True se fatto.

    `rate` e' la percentuale del pannello ("+10%"). Dal 14/09/2026 il passo lo
    stira il worker dentro `generate` e il pre-pass VoxCPM non chiama piu'
    questa funzione: resta per stirare un PCM gia' su disco. Lo stiramento e'
    un `atempo` di ffmpeg sul PCM grezzo.
    """
    pct = _parse_rate_pct(rate, default=None)
    if pct is None:
        return False
    # ffmpeg mancante, fallito o scaduto (10 min) non deve buttare via l'audio
    # gia' pagato al worker: il PCM originale resta com'era, si consegna a
    # velocita' normale invece di perdere il capitolo. Niente path ne'
    # credenziali nel log, solo il fatto.
    done = ffmpeg_tools.pcm_apply_tempo(pcm_path, 1.0 + pct / 100.0, sample_rate or 48000,
                                        tag="voxcpm apply_rate")
    if done is False:
        _LOG.warning("apply_rate: ffmpeg non disponibile o fallito, "
                     "velocita' non applicata")
    return bool(done)
