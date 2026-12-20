"""free_quota.py — Quota gratuita cumulativa per client sui TTS premium.

Struttura del file: {"YYYY-MM": {"<client_id>": {"eur": 1.37, "jobs": {"<chiave>": 0.29}}}}
La chiave di addebito e' `charge_key()`: job_id + impronta di voce e capitoli,
cioe' UNA generazione. Prima del 21/09/2026 era il solo job_id, e un libro da
5 EUR e' stato letto gratis un capitolo per volta sullo stesso job (53
generazioni via reset_to_chapters): dal secondo capitolo l'idempotenza per
job vedeva il job "gia' addebitato" e la quota non si muoveva piu'.
Identita' di quota (`who()`): il cid da solo si azzera cancellando il cookie
(28/10/2026: un romanzo letto a pezzi su 7 cid ruotati a quota esaurita, circa
10 EUR di listino in tre giorni). Accanto al cid si contano l'email
dell'account della sessione (`mail:<hash>`, come la quota voci standard) e la
rete della connessione (`net:<hash>`, IPv4 esatto o /64), e si decide sulla
piu' consumata. La rete non si conta per chi e' connesso con un abbonamento
pagato ne' per l'app con un device registrato: identita' che non si azzerano
con un cookie. Un account gratuito invece la conta: il 28/10/2026 lo stesso
lettore aveva gia' aperto tre account su caselle diverse in meno di un giorno.
La rete passa da `ABM_FREE_QUOTA_NET_KEY` (off/observe/on, vedi `net_mode`).
Chi cambia anche rete (VPN, 17-20/12/2026) si riconosce dai titoli: i cid che
hanno letto gratis gli stessi libri con la stessa voce si collegano
(`quota_links`) e la quota conta la somma dei loro consumi.
Nessun dato personale in chiaro: cid anonimo e hash salati di email e rete.
Best-effort, thread-safe, scrittura atomica: nessuna eccezione propagata.
"""
import hashlib
import json
import os
from typing import NamedTuple

from client_identity import network_hash
from env_utils import env_float as _env_float, env_str
from pathlib import Path

import free_tts_quota
import quota_links
from fileio import data_dir
from monthly_ledger import MonthlyLedger, month_key
from voice_utils import (is_fish_voice, is_pocket_voice, is_speechify_voice, is_voxcpm_batch_voice,
                         is_voxcpm_voice)

_KEEP_MONTHS = 3
_ANON = "_anon"
_NET_PREFIX = "net:"
_NET_MODES = ("off", "observe", "on")


def _quota_file():
    # Letto a ogni chiamata: ABM_DATA_DIR e' definito all'avvio del processo,
    # ma i test lo cambiano per isolare lo stato.
    return data_dir() / "_free_quota.json"


def _month():
    return month_key()


# Libro mastro {"YYYY-MM": {cid: {"eur": n, "jobs": {job: n}}}}: lock,
# riparazione dello schema, idempotenza per job e potatura a 3 mesi stanno
# in monthly_ledger; qui restano la policy (soglie, floor, cap) e le API.
_LEDGER = MonthlyLedger(_quota_file, "eur", cast=float, keep_months=_KEEP_MONTHS,
                        round_to=4, month_fn=lambda: _month())
_lock = _LEDGER.lock


def limit_eur():
    """Quota gratuita mensile per client. 0 = feature disattivata."""
    return _env_float("ABM_FREE_QUOTA_EUR_PER_MONTH", "2.00")


def net_mode():
    """Chiave di rete (`ABM_FREE_QUOTA_NET_KEY`, letta a ogni chiamata).

    `off`: non calcolata ne' addebitata. `observe` (default): addebitata e
    confrontata con il limite, ma la decisione resta quella di cid e account;
    `_free_quota_log` registra `would charge` dove la rete avrebbe negato la
    gratuita'. `on`: applicata. Valore sconosciuto = `observe`."""
    mode = env_str("ABM_FREE_QUOTA_NET_KEY", "observe").strip().lower()
    return mode if mode in _NET_MODES else "observe"


class Who(NamedTuple):
    """Identita' di quota: cid canonico piu' le chiavi che sopravvivono al
    cookie (`mail:` dell'account, `net:` della connessione), vuote se
    assenti. `title` e' la chiave del libro richiesto e `linked` gli altri cid
    che hanno letto gli stessi titoli (`quota_links`), `blocked` il blocco
    della gratuita' sul loro gruppo."""
    cid: str
    mail: str = ""
    net: str = ""
    title: str = ""
    linked: tuple = ()
    blocked: bool = False


def _norm_client(client_id):
    """Identita' di quota del client. Risolve gli alias device registrati da
    free_tts_quota (app mobile che rigenera il cid): prima la quota premium
    ripartiva da zero a ogni nuovo cid mentre quella standard no."""
    cid = (client_id or "").strip() or _ANON
    try:
        return free_tts_quota.canonical(cid)
    except Exception:
        return cid


def who(client_id, *, ip="", account_email="", subscriber=False, app_device=False,
        title="", voice=""):
    """Identita' di quota di una richiesta.

    `account_email` e' l'email dell'account della sessione (verificata dal
    login), non quella digitata per la consegna: il gate email delle voci
    standard ha mostrato che un indirizzo non verificato si cambia come un
    cookie. L'account aggiunge la sua chiave ma non toglie la rete: anche
    un'email verificata si cambia (tre account gratuiti dello stesso lettore
    fra il 27 e il 28/10/2026). La rete non si conta solo con un abbonamento
    pagato in vigore (`subscriber`) o dall'app con un device push registrato
    (`app_device`); per gli stessi due non si cercano i cid collegati.

    `title` e `voice` sono nome del file e voce del libro richiesto: servono
    a trovare i cid che hanno gia' letto gratis gli stessi titoli. Il bucket
    condiviso `_anon` resta fuori: collegherebbe tutti.
    """
    cid = _norm_client(client_id)
    net, key, linked, blocked = "", "", (), False
    if not subscriber and not app_device:
        if net_mode() != "off":
            h = network_hash(ip)
            net = _NET_PREFIX + h if h else ""
        if cid != _ANON:
            key = quota_links.title_key(title, voice)
            linked = quota_links.linked(cid, key)
            blocked = quota_links.is_blocked((cid, *linked))
    return Who(cid, free_tts_quota.mail_key(account_email), net, key, linked, blocked)


def _as_who(client):
    """`Who` da un `Who` o da un client_id nudo (recovery, admin, test).
    Si riconosce la stringa, non la classe: un reload del modulo nei test
    crea una seconda classe `Who` e un isinstance la scambierebbe per un cid."""
    if client is None or isinstance(client, str):
        return Who(_norm_client(client))
    return client


def _keys(w, *, net):
    """Chiavi del mese per `w`, cid in testa; la rete solo se `net`."""
    keys = [("cid", w.cid)]
    if w.mail:
        keys.append(("mail", w.mail))
    if net and w.net:
        keys.append(("net", w.net))
    return keys


def _enforced_keys(w):
    return _keys(w, net=net_mode() == "on")


def _load():
    return _LEDGER.load()


def _linked_eur(w):
    """Consumo del mese del cid e dei cid collegati, 0 se e' solo."""
    return float(_LEDGER.total((w.cid, *w.linked))) if w.linked else 0.0


def _worst(w, job_id=None):
    """(gia' addebitato, tipo, usato) sull'identita' applicata piu' consumata:
    cid, account, rete, o la somma dei cid collegati dai titoli (`title`). Un
    gruppo bloccato risulta a credito finito, qualunque sia il suo consumo."""
    charged, kind, used = _LEDGER.worst(_enforced_keys(w), job_id)
    if quota_links.mode() == "on":
        pooled = max(_linked_eur(w), limit_eur() if w.blocked else 0.0)
        if pooled > used:
            kind, used = "title", pooled
    return charged, kind, float(used)


def used_eur(client_id):
    """Valore di listino gia' regalato nel mese corrente: il piu' alto fra le
    chiavi applicate di `client_id` (cid nudo o `Who`)."""
    return _worst(_as_who(client_id))[2]


def consume(client_id, eur, job_id):
    """Somma `eur` al bucket del mese di ogni chiave dell'identita', rete
    compresa anche in `observe` (serve a misurare cosa avrebbe negato).
    Idempotente per `job_id` su ciascuna chiave.

    Ritorna il totale del mese del cid dopo l'operazione.
    """
    w = _as_who(client_id)
    extra = [key for _kind, key in _keys(w, net=True)[1:]]
    quota_links.record(w.cid, w.title)
    return _LEDGER.consume(w.cid, eur, job_id, extra_keys=extra)


def charge_key(job_id, voice_id, chapter_indexes=None):
    """Chiave di addebito di UNA generazione: job + voce + capitoli.

    L'idempotenza di `decision()`/`consume()` (I1) serve al retry della stessa
    generazione, non a rileggere lo stesso job con altri capitoli o un'altra
    voce: quelle sono sintesi nuove che il fornitore fattura di nuovo.
    `chapter_indexes` vuoto/None = libro intero (il chiamante normalizza una
    selezione esplicita di tutti i capitoli a None, cosi' "tutti" ha una sola
    grafia). Senza voce ne' capitoli la chiave resta il job_id nudo, com'era
    nei record scritti prima del 21/09/2026.
    """
    jid = (job_id or "").strip()
    voice = (voice_id or "").strip()
    idx = sorted({int(i) for i in (chapter_indexes or []) if i is not None})
    if not voice and not idx:
        return jid
    sig = f"{voice}|{','.join(str(i) for i in idx) or 'all'}"
    return f"{jid}:{hashlib.sha1(sig.encode('utf-8')).hexdigest()[:12]}"


def job_charged(client_id, job_id):
    """True se `job_id` (chiave di `charge_key()`) ha gia' consumato quota per
    questo client nel mese.

    Serve all'idempotenza per job di `decision()`: al retry della stessa
    generazione il contributo del job e' gia' dentro `used_eur`, quindi
    ricalcolare `used + list` produrrebbe un 402 che chiede denaro per un
    credito gia' speso. Vale su una qualunque delle chiavi applicate.
    """
    return _LEDGER.worst(_enforced_keys(_as_who(client_id)), job_id)[0]


def snapshot(client_id):
    """Stato quota per UI/admin, sulla chiave applicata piu' consumata."""
    lim = limit_eur()
    used = used_eur(client_id)
    return {
        "used_eur": round(used, 2),
        "limit_eur": round(lim, 2),
        "remaining_eur": round(max(0.0, lim - used), 2),
        "exhausted": bool(lim > 0 and used >= lim),
    }


def linked_digest(window_sec):
    """Righe del digest admin: gruppi di cid collegati dai titoli, nati o
    cresciuti nella finestra, col gratuito del mese. `None` se non ce ne sono.
    Solo cid anonimi e contatori, mai i titoli."""
    rows = [{**g, "used_eur": round(float(_LEDGER.total(g["cids"])), 2)}
            for g in quota_links.groups_since(window_sec)]
    if not rows:
        return None
    return {"rows": rows, "window_hours": max(1, int(window_sec // 3600)),
            "limit_eur": limit_eur(), "enforced": quota_links.mode() == "on"}


def client_fields(dec):
    """Campi della decisione che il client legge in un 402 di quota:
    consumo, limite e cap del libro. Non la chiave che ha negato
    (`quota_key`): vedi `decision()`."""
    return {
        "quota_used_eur": dec["quota_used_eur"],
        "quota_limit_eur": dec["quota_limit_eur"],
        "free_cap_exceeded": bool(dec.get("free_cap_exceeded")),
    }


def _pocket():
    # Import locale come per voxcpm_tts sotto: il listino vive nel modulo del
    # motore e free_quota resta importabile senza le sue dipendenze.
    import pocket_tts
    return pocket_tts


def _voxcpm():
    # Import locale come per Pocket sopra.
    import voxcpm_tts
    return voxcpm_tts


def _fish():
    # Import locale come per Pocket sopra.
    import fish_tts
    return fish_tts


def never_free(voice_id):
    """True per un modello senza gratuita' («ABM TTS (batch)»: Pocket a
    pagamento o VoxCPM in batch): niente soglia ne' quota, si paga sempre il
    listino col minimo per libro."""
    if is_voxcpm_batch_voice(voice_id):
        return True
    return is_pocket_voice(voice_id) and _pocket().is_paid()


def _premium_threshold_eur(voice_id):
    """Soglia sotto la quale il job premium e' gratuito, per motore."""
    if is_voxcpm_batch_voice(voice_id):
        return 0.0
    if is_pocket_voice(voice_id):
        return _pocket().free_threshold_eur()
    if is_fish_voice(voice_id):
        return _fish().free_threshold_eur()
    if is_voxcpm_voice(voice_id):
        return _env_float("ABM_VOXCPM_FREE_THRESHOLD_EUR", "0.50")
    if is_speechify_voice(voice_id):
        return _env_float("ABM_SPEECHIFY_FREE_THRESHOLD_EUR", "0.50")
    return _env_float("ABM_GEMINI_FREE_THRESHOLD_EUR", "0.50")


def _premium_floor_eur(voice_id):
    """Importo minimo fatturato quando la quota non copre, per motore.

    Gemini e Speechify restano sulla costante storica `ABM_PREMIUM_MIN_COST_EUR`:
    scorporare la lettura dal corpo di `decision()` non cambia il loro prezzo.
    VoxCPM ha la sua perche' il suo costo non sta nei caratteri ma
    nell'accensione del worker (§8.3), e il minimo esiste proprio per quello.
    Pocket ha il minimo per libro del suo listino (`ABM_POCKET_MIN_PRICE_EUR`),
    il batch VoxCPM il suo (`ABM_VOXCPM_BATCH_MIN_PRICE_EUR`), Fish il suo
    (`ABM_FISH_MIN_COST_EUR`).
    """
    if is_voxcpm_batch_voice(voice_id):
        return _voxcpm().batch_min_price_eur()
    if is_pocket_voice(voice_id):
        return _pocket().min_price_eur()
    if is_fish_voice(voice_id):
        return _fish().min_price_eur()
    if is_voxcpm_voice(voice_id):
        return _env_float("ABM_VOXCPM_MIN_COST_EUR", "0.50")
    return _env_float("ABM_PREMIUM_MIN_COST_EUR", "0.50")


def _premium_free_max_chars(voice_id, language=None):
    """Cap di caratteri del LIBRO (non della selezione) oltre il quale la voce
    non e' mai gratuita, per motore. 0 = nessun cap.

    Solo VoxCPM: il worker GPU costa per accensione e un libro grande letto a
    pezzi (un capitolo per generazione, ognuno sotto soglia) resta un libro
    grande. Il cap guarda il testo intero del job, cosi' la selezione dei
    capitoli non lo aggira.

    `ABM_VOXCPM_FREE_MAX_CHARS` e' espresso in caratteri latini: per la lingua
    TTS `language` si divide per lo stesso fattore del listino
    (`voxcpm_tts.lang_price_factor`), cosi' il tetto vale le stesse ore di
    audio in ogni lingua (zh: 100.000 / 3,3 = 30.303 ideogrammi).
    """
    if is_voxcpm_voice(voice_id) and not is_voxcpm_batch_voice(voice_id):
        try:
            cap = max(0, int(float(os.environ.get("ABM_VOXCPM_FREE_MAX_CHARS", "100000"))))
        except (TypeError, ValueError):
            cap = 100000
        try:
            # Import locale: il fattore vive col listino, e free_quota resta
            # importabile senza il client RunPod.
            import voxcpm_tts
            factor = voxcpm_tts.lang_price_factor(language)
        except Exception:
            factor = 1.0
        return int(cap / factor) if factor > 0 else cap
    if is_fish_voice(voice_id):
        # Stessa regola col listino di Fish (`ABM_FISH_FREE_MAX_CHARS`); a
        # tariffa 0 nessun tetto.
        return _fish().free_max_chars(language)
    return 0


def decision(client_id, voice_id, list_total_eur, job_id=None, book_chars=None,
             language=None):
    """Prezzo dovuto per un job premium, applicando la quota gratuita.

    `list_total_eur` e' il prezzo di LISTINO (TTS premium + eventuale quota LLM
    combinata), cioe' prima dell'azzeramento sotto soglia. Non consuma nulla:
    il consumo e' esplicito via `consume()` dove il job parte davvero.

    `job_id` (opzionale, in coda per retrocompatibilita' della firma) e' la
    chiave di `charge_key()` e rende la decisione idempotente per generazione:
    se quella generazione ha gia' addebitato quota in questo mese, il suo
    retry resta gratuito.

    `book_chars` (opzionale) e' il numero di caratteri del libro INTERO: sopra
    `_premium_free_max_chars(voice_id)` la voce non e' gratuita neanche sotto
    soglia (`free_cap_exceeded`), e si paga il floor. `language` e' la lingua
    TTS della stima: pesa il cap come pesa il listino.

    `client_id` e' un `Who` (vedi `who()`) o un cid nudo. Si decide sulla
    chiave applicata piu' consumata (`quota_key`: `cid`, `mail`, `net` o
    `title`, solo per i log: al client non si dice quale chiave ha negato,
    spiegarlo insegnerebbe a cambiare rete o a rinominare i file). In
    `observe` rete e titoli non decidono: se avrebbero negato, il risultato
    porta `net_would_charge` e `net_used_eur`, o `title_would_charge` e
    `title_used_eur`.
    """
    try:
        list_total = round(float(list_total_eur or 0.0), 2)
    except (TypeError, ValueError):
        list_total = 0.0
    threshold = _premium_threshold_eur(voice_id)
    limit = limit_eur()
    w = _as_who(client_id)
    charged, kind, used = _worst(w, job_id) if limit > 0 else (False, "cid", 0.0)
    out = {
        "due_eur": list_total,
        "is_free": False,
        "quota_exhausted": False,
        "quota_used_eur": round(used, 2),
        "quota_limit_eur": round(limit, 2),
        "quota_key": kind,
        "threshold_eur": threshold,
        "list_total_eur": list_total,
    }
    if never_free(voice_id):
        # Motore senza gratuita': la quota non si legge ne' si consuma.
        out["due_eur"] = round(max(list_total, _premium_floor_eur(voice_id)), 2)
        out["threshold_eur"] = 0.0
        return out
    if list_total > threshold:
        # Job gia' a pagamento: la quota non c'entra. Il minimo dello studio
        # (1,00) sta sopra la sua soglia di gratuita' (0,50) e vale anche in
        # mezzo; a tariffa 0 (catalogo) resta la sola quota AI.
        if is_fish_voice(voice_id) and _fish().rate_eur_per_mchar() > 0:
            out["due_eur"] = round(max(list_total, _premium_floor_eur(voice_id)), 2)
        return out
    cap = _premium_free_max_chars(voice_id, language)
    try:
        book = int(book_chars or 0)
    except (TypeError, ValueError):
        book = 0
    if cap > 0 and book > cap:
        # Libro troppo grande per la gratuita' di questo motore: non importa
        # quanto sia piccola la selezione di oggi. Viene prima dell'idempotenza
        # per generazione: una generazione a pagamento non ha mai addebitato
        # quota, quindi non c'e' nulla da riconoscere.
        out["free_cap_exceeded"] = True
        out["free_cap_chars"] = cap
        out["book_chars"] = book
        out["due_eur"] = round(max(list_total, _premium_floor_eur(voice_id)), 2)
        return out
    if job_id and charged:
        # Retry della stessa generazione (btnRetryWiz, reload di pagina, app
        # mobile): il credito di questa generazione e' gia' stato speso e
        # `used_eur` lo contiene gia'. Senza questa uscita il confronto
        # `used + list` lo conterebbe due volte e produrrebbe un 402 che chiede
        # il floor per un lavoro gia' pagato in quota. `consume()` e' a sua
        # volta idempotente per chiave, quindi non si addebita nulla. La chiave
        # e' per generazione (voce + capitoli, vedi charge_key): un capitolo
        # diverso o un'altra voce NON passano di qui.
        out["due_eur"] = 0.0
        out["is_free"] = True
        return out
    if limit <= 0 or round(used + list_total, 4) <= limit:
        out["due_eur"] = 0.0
        out["is_free"] = True
        if limit > 0 and w.net and net_mode() == "observe":
            net_used = float(_LEDGER.used(w.net))
            if round(net_used + list_total, 4) > limit:
                out["net_would_charge"] = True
                out["net_used_eur"] = round(net_used, 2)
        if limit > 0 and w.linked and quota_links.mode() == "observe":
            pooled = _linked_eur(w)
            if round(pooled + list_total, 4) > limit:
                out["title_would_charge"] = True
                out["title_used_eur"] = round(pooled, 2)
        return out
    floor = _premium_floor_eur(voice_id)
    out["due_eur"] = round(max(list_total, floor), 2)
    out["quota_exhausted"] = True
    if kind == "title":
        out["title_denied_cid"] = w.cid
        if not w.blocked:
            quota_links.block((w.cid, *w.linked))
    return out


def note_denied(job_id, dec):
    """Conta per il digest admin un avvio negato dalla quota comune dei cid
    collegati. Solo dai punti di avvio: una stima non e' un rifiuto."""
    if dec.get("title_denied_cid"):
        quota_links.record_denied(dec["title_denied_cid"], job_id)
