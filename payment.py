"""
payment.py — Gestione pagamenti PayPal e voucher per Audiobook Maker.

Funzioni:
  - _paypal_available / _estimate_llm_cost_eur
  - _paypal_get_access_token / _paypal_create_order / _paypal_capture_order
  - _voucher_rl_check / _voucher_rl_record_result  (rate limiting)
  - _save_payments / _load_payments
  - _save_vouchers / _load_vouchers
  - _generate_voucher_code / _create_voucher
  - _voucher_remaining / _voucher_consume / _voucher_refund
  - _save_paid_opt_done / _load_paid_opt_done / _mark_paid_opt_done / _cleanup_paid_opt_done
  - _recover_orphaned_voucher_charges(jobs)  — jobs passato come parametro esplicito

Dipende solo dalla stdlib, da os.environ e dal modulo foglia community_store
(primitivo atomic_write_json) — nessun import da audiobook_app.
"""

import json
import os
import re
from env_utils import env_str, env_int, env_float
import pricing_common
from i18n import norm_lang as _norm_lang
from ratelimit import lockout_record as _lockout_record, lockout_remaining as _lockout_remaining, sliding_check as _sliding_check, window_record as _window_record
from client_identity import norm_email as _norm_email
from voice_utils import (is_fish_voice, is_gemini_voice, is_pocket_voice, is_speechify_voice,
                         is_voxcpm_batch_voice, is_voxcpm_voice, voice_model_key)
import shutil
import threading
import time
from pathlib import Path

# Primitivo condiviso di scrittura JSON atomica (tmp + fsync + os.replace).
# L'alias conserva il nome storico usato da call-site e test.
from fileio import atomic_write_json as _atomic_write_json, data_dir, load_json

# ---------------------------------------------------------------------------
# PayPal + payment config
# ---------------------------------------------------------------------------

PAYPAL_CLIENT_ID = env_str("ABM_PAYPAL_CLIENT_ID")
PAYPAL_SECRET = env_str("ABM_PAYPAL_SECRET")
# Fail-fast: quando PayPal e' configurato, ABM_PAYPAL_MODE deve essere esplicito
# (sandbox|live). Un default "sandbox" silenzioso in produzione dirotterebbe
# pagamenti reali su test endpoint con conseguente perdita di revenue.
_PAYPAL_MODE_RAW = env_str("ABM_PAYPAL_MODE").lower()
if PAYPAL_CLIENT_ID and not _PAYPAL_MODE_RAW:
    raise RuntimeError(
        "ABM_PAYPAL_MODE non impostato. Quando ABM_PAYPAL_CLIENT_ID e' "
        "configurato, devi settare esplicitamente ABM_PAYPAL_MODE=sandbox "
        "oppure ABM_PAYPAL_MODE=live."
    )
if _PAYPAL_MODE_RAW and _PAYPAL_MODE_RAW not in ("sandbox", "live"):
    raise RuntimeError(
        f"ABM_PAYPAL_MODE invalido: {_PAYPAL_MODE_RAW!r} "
        f"(valori ammessi: 'sandbox', 'live')"
    )
PAYPAL_MODE = _PAYPAL_MODE_RAW or "sandbox"
PAYPAL_API_BASE = "https://api-m.sandbox.paypal.com" if PAYPAL_MODE == "sandbox" else "https://api-m.paypal.com"
if PAYPAL_CLIENT_ID:
    print(f"[payment] PayPal configured: mode={PAYPAL_MODE} base={PAYPAL_API_BASE}")
LLM_RATE_EUR_PER_MCHAR = env_float("ABM_LLM_RATE_EUR_PER_MCHAR", 1.10)
LLM_FREE_THRESHOLD_EUR = env_float("ABM_LLM_FREE_THRESHOLD_EUR", 0.50)
# Costo minimo (floor) fatturato per l'OTTIMIZZAZIONE testo AI standalone: quando
# la stima grezza supera LLM_FREE_THRESHOLD_EUR (quindi si paga), l'importo dovuto
# viene alzato ad almeno questo valore. Sotto la soglia gratuita il job resta free
# e il floor non si applica. Vale solo per l'ottimizzazione standalone (non per la
# quota LLM dei pagamenti combinati con voci PREMIUM). Accetta virgola decimale.
LLM_MIN_COST_EUR = env_float("ABM_LLM_MIN_COST_EUR", 1.0)
# Voce campione (spec §7.1): prezzo fisso, indipendente dal libro. <= 0 = gratis.
EUR_CLONED_VOICE = env_float("ABM_EUR_CLONED_VOICE", 5.00)
# Costo provider LLM per l'OTTIMIZZAZIONE AI del testo (base costo audit
# /admin/audit-premium tab "AI Optimization"). Parametro UNICO blended in USD
# per 1M token TOTALI (prompt + completion): assorbe il mix input/output e i
# token in cache in un solo valore medio, piu' affidabile della coppia
# input/output al prezzo cache-miss. Default = costo reale medio osservato su
# una settimana di elaborazioni. Convertito in EUR con USD_EUR_RATE (parametro
# di conversione condiviso ABM_GEMINI_USD_EUR_RATE, gia' usato da Gemini/Speechify).
# BASE DA VERIFICARE/AGGIORNARE se il modello o il listino cambiano.
# Accettano virgola decimale.
LLM_COST_USD_PER_MTOK = env_float("ABM_LLM_COST_USD_PER_MTOK", 0.18)
USD_EUR_RATE = pricing_common.usd_eur_rate()
# Traduzione libro: €/M caratteri input e costo minimo (floor sul totale,
# applicato solo quando si paga). Soglia gratuita propria della traduzione:
# 0 (default) = nessuna traduzione e' gratis, ogni job paga almeno il minimo;
# > 0 = gratis fino a quella stima (com'era con ABM_LLM_FREE_THRESHOLD_EUR).
# Accettano virgola decimale.
TRANSLATE_RATE_EUR_PER_MCHAR = env_float("ABM_TRANSLATE_COST", 3.0)
TRANSLATE_MIN_COST_EUR = env_float("ABM_TRANSLATE_MIN_COST", 0.5)
TRANSLATE_FREE_THRESHOLD_EUR = max(0.0, env_float("ABM_TRANSLATE_FREE_THRESHOLD_EUR", 0.0))
# Costo provider LLM per la traduzione (base costo audit /admin/audit-translations).
# Coppia unica input/output EUR per 1M token, valida a prescindere dal backend
# (Vertex/DeepSeek). Default = listino Gemini 2.5 Flash (backend Vertex di
# prod): BASE DA VERIFICARE/AGGIORNARE se il modello o il listino cambiano.
# Accettano virgola decimale.
TRANSLATE_COST_IN_EUR_PER_MTOK = env_float("ABM_TRANSLATE_COST_IN_EUR_PER_MTOK", 0.28)
TRANSLATE_COST_OUT_EUR_PER_MTOK = env_float("ABM_TRANSLATE_COST_OUT_EUR_PER_MTOK", 2.30)
# Stessa coppia per il provider di ripiego della traduzione
# (ABM_TRANSLATE_FALLBACK_*). Non impostate (-1) = tariffa blended
# dell'ottimizzazione AI, il ripiego storico.
TRANSLATE_FALLBACK_COST_IN_EUR_PER_MTOK = env_float(
    "ABM_TRANSLATE_FALLBACK_COST_IN_EUR_PER_MTOK", -1)
TRANSLATE_FALLBACK_COST_OUT_EUR_PER_MTOK = env_float(
    "ABM_TRANSLATE_FALLBACK_COST_OUT_EUR_PER_MTOK", -1)
VOUCHER_EXPIRY_DAYS = env_int("ABM_VOUCHER_EXPIRY_DAYS", 180)
VOUCHER_BONUS_PERCENT = env_int("ABM_VOUCHER_BONUS_PERCENT", 10)
PAYMENT_RETENTION_DAYS = env_int("ABM_PAYMENT_RETENTION_DAYS", 730)  # 24 mesi GDPR
# Auto-refund di capture PayPal incassati ma MAI consumati (used=False): quando il
# job pagato viene smaltito senza che la traduzione/ottimizzazione sia mai partita
# (es. capture-senza-avvio per redirect mobile interrotto), emette un voucher di
# rimborso all'email del pagante. Se False, marca solo `needs_manual_refund` e
# lascia all'admin il rimborso PayPal manuale.
AUTO_REFUND_UNUSED_CAPTURES = (
    env_str("ABM_AUTO_REFUND_UNUSED_CAPTURES", "true").lower()
    in ("1", "true", "yes", "on"))
# Età minima di un capture non consumato prima di considerarlo "abbandonato"
# (per detection/alert/auto-refund). Un capture appena fatto può essere ancora
# in attesa che parta /api/translate: non va toccato subito.
UNUSED_CAPTURE_MIN_AGE_SEC = env_int("ABM_UNUSED_CAPTURE_MIN_AGE_SEC", 1800)  # 30 min

_paypal_token_cache = {"access_token": None, "expires_at": 0}


def _paypal_available():
    """True se PayPal e configurato."""
    return bool(PAYPAL_CLIENT_ID and PAYPAL_SECRET)


def _estimate_llm_cost_eur(char_count):
    """Stima il costo in EUR per ottimizzare N caratteri."""
    return round((char_count / 1_000_000.0) * LLM_RATE_EUR_PER_MCHAR, 2)


def _llm_apply_min_cost(raw_cost):
    """Applica il floor minimo parametrico al costo dell'ottimizzazione LLM.

    `raw_cost` e' la stima grezza (output di `_estimate_llm_cost_eur`). Sotto o
    pari alla soglia gratuita il valore resta invariato (il job e' free); sopra
    la soglia (quindi a pagamento) viene alzato ad almeno LLM_MIN_COST_EUR.

    La funzione preserva il lato della soglia: un valore free resta free, un
    valore a pagamento resta a pagamento. Cosi' i confronti `> LLM_FREE_THRESHOLD_EUR`
    a valle continuano a funzionare identici sia sull'input grezzo che sull'output.
    """
    if raw_cost <= LLM_FREE_THRESHOLD_EUR:
        return round(raw_cost, 2)
    return round(max(raw_cost, LLM_MIN_COST_EUR), 2)


def llm_price_eur(char_count, *, is_combined=False):
    """Source of truth UNICA del prezzo dell'OTTIMIZZAZIONE testo AI.

    Consolida in un solo punto stima grezza + soglia gratuita + floor minimo,
    cosi' stima combinata (`/api/combined_estimate`), stima standalone
    (`/api/optimize_estimate`), ordine PayPal, consumo voucher, addebito e
    audit non possono divergere (incidente: la stima combinata mostrava il
    grezzo mentre l'addebito applicava il floor).

    Ritorna un dict:
      raw_eur           stima grezza (chars x LLM_RATE_EUR_PER_MCHAR / 1M)
      due_eur           importo dovuto/mostrato all'utente
      requires_payment  bool (True solo se standalone e sopra soglia)
      floored           bool (True se il floor minimo ha alzato il prezzo)
      free_threshold_eur, min_cost_eur, rate_eur_per_mchar

    - is_combined=False (ottimizzazione STANDALONE, es. voce standard + AI):
        raw <= LLM_FREE_THRESHOLD_EUR -> free, due = grezzo (nessun floor)
        raw >  LLM_FREE_THRESHOLD_EUR -> due = max(raw, LLM_MIN_COST_EUR)
      Il ramo standalone e' identico a `_llm_apply_min_cost(raw)` per
      costruzione (stesse costanti), cosi' il consolidamento non cambia gli
      importi gia' corretti.
    - is_combined=True (quota LLM di un pagamento PREMIUM combinato): nessun
      floor e nessuna soglia propria; due = grezzo. Il pagamento e' deciso dal
      totale combinato (TTS premium + LLM) a monte.
    """
    raw = _estimate_llm_cost_eur(char_count)
    if is_combined or raw <= LLM_FREE_THRESHOLD_EUR:
        due = raw
        requires = False
        floored = False
    else:
        due = round(max(raw, LLM_MIN_COST_EUR), 2)
        requires = True
        floored = due > raw
    return {
        "raw_eur": raw,
        "due_eur": due,
        "requires_payment": requires,
        "floored": floored,
        "free_threshold_eur": LLM_FREE_THRESHOLD_EUR,
        "min_cost_eur": LLM_MIN_COST_EUR,
        "rate_eur_per_mchar": LLM_RATE_EUR_PER_MCHAR,
    }


def chapters_to_optimize(chapters, optimized):
    """I capitoli che l'ottimizzazione deve ancora lavorare, gli unici da far
    pagare: `optimized` sono gli indici gia' fatti (`job["optimized_chapters"]`,
    anche None)."""
    done = set(optimized or ())
    return [ch for ch in chapters if getattr(ch, "index", None) not in done]


def _estimate_translation_cost_eur(char_count, optimize=False, source_lang=None):
    """Stima costo traduzione (+ eventuale ottimizzazione AI integrata).

    billable = chars × pricing_common.token_weight(source_lang): i caratteri
    CJK, thai, arabi, hindi e cirillici (anche `jpn`, `rus`, `zh_CN`) costano
    piu' token di quelli latini su cui sono tarate le tariffe (pesi misurati
    sull'audit di prod, CJK e thai dalla tabella token del TTS Gemini).
    raw = billable/1M × TRANSLATE_RATE (+ billable/1M × LLM_RATE se optimize).
    Con TRANSLATE_FREE_THRESHOLD_EUR = 0 (default) si paga sempre, anche un
    testo la cui stima arrotonda a 0,00; con soglia > 0, raw ≤ soglia → gratis.
    Quando si paga, due = max(raw, TRANSLATE_MIN_COST_EUR) — floor sul totale.
    """
    weight = pricing_common.token_weight(
        _norm_lang(str(source_lang or "").replace("_", "-")))
    billable = int(round(char_count * weight))
    raw = (billable / 1_000_000.0) * TRANSLATE_RATE_EUR_PER_MCHAR
    if optimize:
        raw += (billable / 1_000_000.0) * LLM_RATE_EUR_PER_MCHAR
    raw = round(raw, 2)
    if TRANSLATE_FREE_THRESHOLD_EUR > 0:
        requires = raw > TRANSLATE_FREE_THRESHOLD_EUR
    else:
        requires = billable > 0
    due = round(max(raw, TRANSLATE_MIN_COST_EUR), 2) if requires else 0.0
    return {
        "chars": char_count,
        "billable_chars": billable,
        "token_weight": round(weight, 4),
        "raw_eur": raw,
        "due_eur": due,
        "requires_payment": requires,
        "rate_eur_per_mchar": TRANSLATE_RATE_EUR_PER_MCHAR,
        "min_cost_eur": TRANSLATE_MIN_COST_EUR,
        "free_threshold_eur": TRANSLATE_FREE_THRESHOLD_EUR,
        "optimize": bool(optimize),
    }


def translation_estimate_for_job(job, char_count, optimize=False):
    """`_estimate_translation_cost_eur` pesato sulla lingua del LIBRO
    (`job["info"].language`, da metadati o rilevata all'upload), non sulla
    sorgente scelta nel wizard: stima, ordine PayPal, avvio e audit leggono
    la stessa lingua, e cambiare la sorgente non abbassa il prezzo."""
    info = (job or {}).get("info")
    return _estimate_translation_cost_eur(
        char_count, optimize=optimize,
        source_lang=getattr(info, "language", "") or "")


def _translation_provider_cost_eur(prompt_tokens, completion_tokens, role="primary"):
    """Costo LLM stimato (EUR) dai token reali di una traduzione.

    costo = in/1M × RATE_IN + out/1M × RATE_OUT, con la coppia del ruolo
    (`primary` = ABM_TRANSLATE_COST_*, `fallback` = ABM_TRANSLATE_FALLBACK_COST_*).
    Ripiego senza tariffe proprie = tariffa blended dell'ottimizzazione AI.
    """
    rate_in, rate_out = TRANSLATE_COST_IN_EUR_PER_MTOK, TRANSLATE_COST_OUT_EUR_PER_MTOK
    if role == "fallback":
        rate_in = TRANSLATE_FALLBACK_COST_IN_EUR_PER_MTOK
        rate_out = TRANSLATE_FALLBACK_COST_OUT_EUR_PER_MTOK
        if rate_in < 0 or rate_out < 0:
            return _optimization_provider_cost_eur(prompt_tokens, completion_tokens)
    ci = (prompt_tokens or 0) / 1_000_000.0 * rate_in
    co = (completion_tokens or 0) / 1_000_000.0 * rate_out
    return round(ci + co, 6)


def _optimization_provider_cost_eur(prompt_tokens, completion_tokens):
    """Costo LLM stimato (EUR) dai token reali di un'ottimizzazione AI del testo.

    Parametro UNICO blended: costo_usd = (prompt + completion)/1M × LLM_COST_USD_PER_MTOK,
    poi convertito in EUR con USD_EUR_RATE. Il valore medio in USD assorbe il mix
    input/output e i token in cache, evitando di fatturare tutti i prompt token al
    prezzo cache-miss. La firma resta (prompt, completion) per compatibilita' con i
    chiamanti e gli audit.
    """
    total_tokens = (prompt_tokens or 0) + (completion_tokens or 0)
    cost_usd = total_tokens / 1_000_000.0 * LLM_COST_USD_PER_MTOK
    return round(cost_usd * USD_EUR_RATE, 6)


# ---------------------------------------------------------------------------
# File paths (derivati da ABM_DATA_DIR)
# ---------------------------------------------------------------------------

_DATA_DIR = data_dir()
_PAYMENTS_FILE = _DATA_DIR / "_payments.json"
_VOUCHERS_FILE = _DATA_DIR / "_vouchers.json"
_PAID_OPT_DONE_FILE = _DATA_DIR / "_paid_opt_done.json"
_PAID_JOBS_DONE_FILE = _DATA_DIR / "_paid_jobs_done.json"

# ---------------------------------------------------------------------------
# Payment/voucher state
# ---------------------------------------------------------------------------

_payments = {}   # order_id -> {amount_eur, email, job_id, captured_at, used, used_at?}
_vouchers = {}   # code -> {email, amount_eur, created_at, expires_at, used, used_at?, origin_order_id,
                 #          account_id?, key?}  (account_id: spendibile solo da quell'account)
_payments_lock = threading.RLock()
_vouchers_lock = threading.RLock()

# Pending orders: tracker in-memory degli ordini PayPal creati ma non ancora
# capturati. Serve per amount reconciliation (confronto fra l'amount con cui
# l'ordine e' stato creato e quello restituito da PayPal alla cattura).
# Cleanup automatico oltre PENDING_ORDER_TTL_SEC.
_pending_orders = {}
_pending_orders_lock = threading.Lock()
PENDING_ORDER_TTL_SEC = 60 * 60  # 1 ora

# Capture lock: serializza il flusso check-idempotency + capture + store per
# evitare race condition con due richieste capture parallele sullo stesso order.
# Hold time massimo: una chiamata HTTP a PayPal (~secondi), accettabile vista
# la frequenza ridotta dei capture.
_capture_lock = threading.Lock()

# Capture PayPal con status PENDING: il denaro NON e' ancora sul conto.
# Alcuni reason si risolvono quasi sempre in COMPLETED (PENDING_REVIEW =
# revisione antifrode PayPal); altri significano "fondi mai trasferiti" e
# possono diventare "Annullato" giorni dopo -- tipicamente ECHECK, addebito su
# conto bancario che la banca del pagante puo' respingere.
# ABM eroga il servizio in modo CONTESTUALE al pagamento: accettare un PENDING
# non finanziato significa consegnare l'audiolibro contro denaro che puo' non
# arrivare mai. Vedi cliente ricorrente 2026-08 (4 eCheck annullati, 12,93 EUR
# di servizio gia' erogato e mai incassato).
# Override via env (CSV) per sbloccare senza deploy se un reason legittimo
# finisse per errore in lista.
_DEFAULT_UNFUNDED_PENDING_REASONS = (
    "ECHECK",
    "TRANSACTION_APPROVED_AWAITING_FUNDING",
    "INTERNATIONAL_WITHDRAWAL",
    "RECEIVING_PREFERENCE_MANDATES_MANUAL_ACTION",
    "UNILATERAL",
    "VERIFICATION_REQUIRED",
)
UNFUNDED_PENDING_REASONS = {
    r.strip().upper()
    for r in env_str("ABM_PAYPAL_UNFUNDED_PENDING_REASONS", ",".join(_DEFAULT_UNFUNDED_PENDING_REASONS)).split(",")
    if r.strip()
}

# Gate a monte: chiede a PayPal di accettare solo strumenti a compensazione
# immediata (blocca eCheck/addebito bancario gia' in fase di checkout, prima
# che l'ordine sia approvato). Disattivabile via env se PayPal dovesse
# rifiutare la preferenza per un account/paese specifico.
PAYPAL_IMMEDIATE_PAYMENT = (
    env_str("ABM_PAYPAL_IMMEDIATE_PAYMENT", "1").lower()
    not in ("0", "false", "no", "off")
)

# Rate limit voucher_validate
# IP -> list[timestamps] (sliding window). Limiti: 5/min, 30/ora.
# Email -> (fail_count, lockout_until) dopo N fallimenti consecutivi.
# Global -> deque ts di TUTTI i tentativi (safety net contro distributed scan).
_voucher_attempts_ip = {}
_voucher_attempts_email = {}
_voucher_attempts_global: list = []
_voucher_rl_lock = threading.Lock()
VOUCHER_RL_PER_MIN = 5
VOUCHER_RL_PER_HOUR = 30
VOUCHER_EMAIL_FAIL_LIMIT = 10    # fallimenti consecutivi prima del lockout
VOUCHER_EMAIL_LOCKOUT_SEC = 900  # 15 minuti
# Global burst cap: ~100/min totali su tutto il processo bloccano un attacker
# con rotating IP e generated emails. Soglie override-abili via env.
VOUCHER_GLOBAL_PER_MIN = env_int("ABM_VOUCHER_GLOBAL_PER_MIN", 100)
VOUCHER_GLOBAL_PER_HOUR = env_int("ABM_VOUCHER_GLOBAL_PER_HOUR", 1000)

# Tracking job pagati completati con successo (persistenza su disco)
_paid_opt_done: set = set()

# Unified paid jobs store (F4): list of {"job_id", "purpose", "ts"}
# All paid jobs (LLM optimization + Gemini TTS) are tracked here.
_paid_jobs_done: list = []
_paid_jobs_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------

def _voucher_rl_check(ip, email):
    """Return (allowed, retry_after_sec, reason)."""
    global _voucher_attempts_global
    now = time.time()
    with _voucher_rl_lock:
        # Global burst safety net (taglia attacker con rotating IP+email)
        g = {"*": _voucher_attempts_global}
        ok, retry, idx = _sliding_check(
            g, "*", [(60, VOUCHER_GLOBAL_PER_MIN), (3600, VOUCHER_GLOBAL_PER_HOUR)],
            now, record=False)
        _voucher_attempts_global = g["*"]
        if not ok:
            return False, retry, ("rate_limit_global_minute", "rate_limit_global_hour")[idx]
        # IP sliding window
        ok, retry, idx = _sliding_check(
            _voucher_attempts_ip, ip, [(60, VOUCHER_RL_PER_MIN), (3600, VOUCHER_RL_PER_HOUR)],
            now, record=False)
        if not ok:
            return False, retry, ("rate_limit_ip_minute", "rate_limit_ip_hour")[idx]
        # Email lockout
        em = _norm_email(email)
        if em:
            left = _lockout_remaining(_voucher_attempts_email, em, now)
            if left > 0:
                return False, left, "email_locked"
        # Record hit for IP + global — caller can trigger email-fail separately
        _window_record(_voucher_attempts_ip, ip, now)
        _voucher_attempts_global.append(now)
    return True, 0, None


def _voucher_rl_record_result(email, success):
    """Aggiorna contatore fallimenti per email; reset on success."""
    em = _norm_email(email)
    if not em:
        return
    with _voucher_rl_lock:
        _lockout_record(_voucher_attempts_email, em, success,
                        max_fails=VOUCHER_EMAIL_FAIL_LIMIT,
                        lock_sec=VOUCHER_EMAIL_LOCKOUT_SEC, now=time.time())


# ---------------------------------------------------------------------------
# Persistence: payments
# ---------------------------------------------------------------------------

def _save_payments():
    try:
        with _payments_lock:
            _atomic_write_json(_PAYMENTS_FILE, _payments, indent=2)
    except Exception as e:
        print(f"[payments] Failed to save: {e}")


def _load_payments():
    global _payments
    if not _PAYMENTS_FILE.exists():
        return
    try:
        data = load_json(_PAYMENTS_FILE, {})
        # Retention: drop payments older than PAYMENT_RETENTION_DAYS
        now = time.time()
        cutoff = now - PAYMENT_RETENTION_DAYS * 86400
        _payments = {k: v for k, v in data.items() if v.get("captured_at", 0) > cutoff}
        if len(data) != len(_payments):
            _save_payments()
        print(f"[payments] Loaded {len(_payments)} payment records")
    except Exception as e:
        print(f"[payments] Failed to load: {e}")


# ---------------------------------------------------------------------------
# Persistence: vouchers
# ---------------------------------------------------------------------------

def _save_vouchers():
    try:
        with _vouchers_lock:
            _atomic_write_json(_VOUCHERS_FILE, _vouchers, indent=2)
    except Exception as e:
        print(f"[vouchers] Failed to save: {e}")


def _load_vouchers():
    global _vouchers
    if not _VOUCHERS_FILE.exists():
        return
    try:
        with open(_VOUCHERS_FILE, "r", encoding="utf-8") as f:
            _vouchers = json.load(f)
        print(f"[vouchers] Loaded {len(_vouchers)} voucher records")
    except Exception as e:
        print(f"[vouchers] Failed to load: {e}")


# ---------------------------------------------------------------------------
# Voucher business logic
# ---------------------------------------------------------------------------

def _generate_voucher_code():
    """Generate a 12-char uppercase alphanumeric voucher code (no ambiguous chars)."""
    import secrets
    chars = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I
    while True:
        code = "-".join("".join(secrets.choice(chars) for _ in range(4)) for _ in range(3))
        if code not in _vouchers:
            return code


# Servizi pagabili con un voucher, scelti dall'admin alla creazione. Un
# voucher senza campo "services" (rimborsi automatici, voucher legacy) li
# copre tutti. Le voci TTS si distinguono per modello: flash31/flash38 sono il
# model_key della voce Gemini, "speechify" e "voxcpm" il motore, "pocket" il
# modello «ABM TTS (batch)» (Pocket o VoxCPM in batch), "fish" il modello
# «ABM TTS (studio) [PREMIUM+]» (Fish, voci di catalogo e campionate). Un
# voucher valido per un modello TTS paga anche l'ottimizzazione AI addebitata
# insieme alla sintesi: il consumo combinato passa il solo servizio TTS.
# I servizi di VOUCHER_ALWAYS_SERVICES li paga ogni voucher, qualunque elenco
# abbia (anche i voucher ristretti emessi prima che il servizio esistesse).
VOUCHER_SERVICES = ("llm", "translate", "voxcpm", "pocket", "flash31", "flash38",
                    "speechify", "fish", "voice_clone")
VOUCHER_ALWAYS_SERVICES = ("pocket",)
VOUCHER_DEFAULT_SERVICES = ("llm", "translate", "voxcpm", "pocket", "voice_clone")


def voucher_service_for_voice(voice) -> str:
    """Servizio voucher di una voce premium ('gemini:flash38:Kore' -> 'flash38').
    "" per voci standard; un modello Gemini fuori elenco resta col suo
    model_key, quindi nessun voucher ristretto lo copre."""
    # "pocket" e' la chiave del modello «ABM TTS (batch)», chiunque lo serva:
    # i buoni gia' emessi la portano, e dal 02/12/2026 la serve anche VoxCPM.
    if is_pocket_voice(voice) or is_voxcpm_batch_voice(voice):
        return "pocket"
    if is_voxcpm_voice(voice):
        return "voxcpm"
    if is_speechify_voice(voice):
        return "speechify"
    # Fish ha un servizio suo: senza, l'ottimizzazione AI pagata insieme alla
    # lettura Fish (pagamento combinato) non trovava nessun buono ristretto
    # che la coprisse, e il catalogo ripiegava su una voce VoxCPM (18/12/2026).
    if is_fish_voice(voice):
        return "fish"
    if is_gemini_voice(voice):
        return voice_model_key(voice) or "gemini"
    return ""


def voucher_service_for_purpose(purpose, voice="") -> str:
    """Servizio da verificare in /api/voucher_validate: `purpose` del modale di
    pagamento ('llm', 'translate', 'voice_clone', 'gemini' = voce premium) e
    voce attiva. "" quando non e' determinabile (il consumo verifica comunque)."""
    purpose = (purpose or "").strip().lower()
    if purpose in ("llm", "translate", "voice_clone"):
        return purpose
    if purpose == "gemini":
        return voucher_service_for_voice(voice)
    return ""


def normalize_voucher_services(raw) -> list:
    """Elenco servizi dall'input admin, nell'ordine di VOUCHER_SERVICES, con
    VOUCHER_ALWAYS_SERVICES sempre dentro. Solleva ValueError su chiave ignota
    o elenco vuoto."""
    if not isinstance(raw, (list, tuple)):
        raise ValueError("services must be a list")
    keys = {str(s).strip().lower() for s in raw}
    unknown = keys - set(VOUCHER_SERVICES)
    if unknown:
        raise ValueError(f"unknown services: {', '.join(sorted(unknown))}")
    if not keys:
        raise ValueError("at least one service required")
    keys |= set(VOUCHER_ALWAYS_SERVICES)
    return [s for s in VOUCHER_SERVICES if s in keys]


def voucher_covers(v: dict, service) -> bool:
    """True se il voucher puo' pagare `service`. Senza "services" copre tutto;
    con l'elenco serve un servizio esplicito (fail-closed), salvo quelli di
    VOUCHER_ALWAYS_SERVICES che ogni voucher paga."""
    services = v.get("services")
    if services is None or service in VOUCHER_ALWAYS_SERVICES:
        return True
    return bool(service) and service in services


def voucher_services(v: dict):
    """Servizi che il voucher paga, come si mostrano (console, email): None =
    tutti; altrimenti l'elenco salvato piu' VOUCHER_ALWAYS_SERVICES, che i
    voucher emessi prima di quei servizi non hanno nel campo."""
    services = v.get("services")
    if services is None:
        return None
    keys = set(services) | set(VOUCHER_ALWAYS_SERVICES)
    return [s for s in VOUCHER_SERVICES if s in keys]


def subscription_vouchers_to_remind(within_sec, now=None) -> list:
    """Voucher di abbonamento da ricordare: non revocati, con saldo, in scadenza
    entro `within_sec` e senza promemoria gia' mandato. Ritorna (codice, copia)."""
    now = time.time() if now is None else now
    with _vouchers_lock:
        return [(code, dict(v)) for code, v in _vouchers.items()
                if isinstance(v, dict) and v.get("kind") == "subscription" and v.get("account_id")
                and not v.get("revoked") and not v.get("reminded_at")
                and now < v.get("expires_at", 0) <= now + within_sec
                and _voucher_remaining(v) >= 0.01]


def mark_voucher_reminded(code, now=None) -> bool:
    """Annota il promemoria di scadenza mandato (`reminded_at`). False se il
    codice non esiste."""
    with _vouchers_lock:
        v = _vouchers.get(code)
        if not v:
            return False
        v["reminded_at"] = time.time() if now is None else now
        _save_vouchers()
    return True


def voucher_usable_by(v: dict, account_id) -> bool:
    """True se il voucher puo' essere speso dall'account `account_id` (None =
    utente anonimo). Un voucher con `account_id` (quelli degli abbonamenti) e'
    solo di quell'account: non basta conoscerne il codice."""
    owner = v.get("account_id")
    return not owner or owner == account_id


def best_voucher_for(email, service, amount_eur, account_id=None) -> dict | None:
    """Voucher di `email` o dell'account `account_id` che puo' pagare subito
    `amount_eur` per `service` (stessi controlli di /api/voucher_validate), o
    None. Fra piu' candidati sceglie quello in scadenza prima, a parita' il
    saldo piu' basso: si spendono per primi i buoni che altrimenti andrebbero
    persi."""
    email = _norm_email(email)
    if not email and not account_id:
        return None
    try:
        amount = max(0.0, float(amount_eur or 0))
    except (TypeError, ValueError):
        amount = 0.0
    now = time.time()
    best = None
    with _vouchers_lock:
        for code, v in _vouchers.items():
            if not isinstance(v, dict):
                continue
            mine = (email and _norm_email(v.get("email")) == email) or \
                (account_id and v.get("account_id") == account_id)
            if not mine or not voucher_usable_by(v, account_id):
                continue
            if v.get("revoked") or v.get("expires_at", 0) <= now:
                continue
            if not voucher_covers(v, service):
                continue
            remaining = _voucher_remaining(v)
            if remaining < 0.01 or remaining < amount:
                continue
            key = (v.get("expires_at", 0), remaining)
            if best is None or key < best[0]:
                best = (key, {"code": code, "remaining_eur": remaining,
                              "expires_at": v.get("expires_at")})
    return best[1] if best else None


def _create_voucher(email, amount_eur, origin_order_id=None, origin_job_id=None,
                    kind="refund", note="", created_by="auto_refund",
                    expiry_days=None, apply_bonus=True, code=None, services=None,
                    account_id=None, key=None):
    """Create a voucher.

    kind: "refund" (auto-emesso dopo fallimento pagato), "promo" (generato da admin),
          "gift" (regalo admin), "subscription" (mensile di un abbonamento).
          Solo "refund" applica il bonus % predefinito.
    note: testo libero amministrativo (motivo/causale).
    created_by: "auto_refund" per l'emissione automatica, "admin" per CLI.
    expiry_days: None  ->  usa VOUCHER_EXPIRY_DAYS (refund). Gli admin possono passare un valore custom.
    apply_bonus: se False salva l'importo nominale (usato per promo/gift).
    code: se fornito, usa quel codice invece di generarne uno (utile per PROMO- prefix).
    services: elenco da `normalize_voucher_services`; None = tutti i servizi.
    account_id: se dato, il voucher e' spendibile solo da quell'account.
    key: chiave di idempotenza dell'emissione (vedi `issue_subscription_voucher`).
    """
    if code is None:
        code = _generate_voucher_code()
    now = time.time()
    if apply_bonus:
        bonus_amount = round(amount_eur * (1 + VOUCHER_BONUS_PERCENT / 100.0), 2)
    else:
        bonus_amount = round(float(amount_eur), 2)
    days = VOUCHER_EXPIRY_DAYS if expiry_days is None else int(expiry_days)
    _vouchers[code] = {
        "code": code,
        "email": _norm_email(email),
        "amount_eur": bonus_amount,
        "base_amount_eur": amount_eur,
        "remaining_eur": bonus_amount,   # Saldo residuo (decresce ad ogni uso)
        "uses": [],                       # list[{"job_id","amount_eur","at","remaining_after"}]
        "created_at": now,
        "expires_at": now + days * 86400,
        "used": False,                    # True solo quando saldo <= 0.01
        "used_at": None,
        "origin_order_id": origin_order_id,
        "origin_job_id": origin_job_id,
        "kind": kind,                # "refund" | "promo" | "gift" | "subscription"
        "note": (note or "")[:500],
        "created_by": created_by,    # "auto_refund" | "admin" | "subscription"
    }
    if services is not None:
        _vouchers[code]["services"] = list(services)
    if account_id:
        _vouchers[code]["account_id"] = account_id
    if key:
        _vouchers[code]["key"] = key
    _save_vouchers()
    return code, bonus_amount


# Prefisso dei codici dei voucher mensili degli abbonamenti: resta leggibile anche
# nei token mascherati dei record di audit (`SUB-XXXX...`). I codici generati
# (`XXXX-XXXX-XXXX`) hanno il trattino in quinta posizione, mai in quarta.
SUBSCRIPTION_VOUCHER_PREFIX = "SUB-"


# Prefisso dei voucher promo dell'admin (test, omaggi): nessun incasso dietro,
# quindi fuori dai totali dell'audit. Leggibile anche nei token mascherati.
PROMO_VOUCHER_PREFIX = "PROMO-"


def is_promo_voucher(method, token) -> bool:
    """True se un pagamento (metodo e token, anche mascherato) e' un voucher
    promo: un regalo o un test dell'admin, senza soldi entrati."""
    return ((method or "").lower() == "voucher"
            and str(token or "").upper().startswith(PROMO_VOUCHER_PREFIX))


def is_subscription_voucher(method, token) -> bool:
    """True se un pagamento (metodo e token, anche mascherato) e' un voucher di
    abbonamento: il suo ricavo e' gia' contato al pagamento dell'abbonamento."""
    return ((method or "").lower() == "voucher"
            and str(token or "").upper().startswith(SUBSCRIPTION_VOUCHER_PREFIX))


def issue_subscription_voucher(*, key, account_id, email, amount_eur, days) -> str:
    """Voucher mensile di un abbonamento: importo nominale, scadenza a `days`
    giorni dall'emissione, servizi premium "propri" (VOUCHER_DEFAULT_SERVICES),
    spendibile solo da `account_id`. Idempotente su `key` (un pagamento, un
    voucher): se esiste gia' un voucher con quella chiave ne ritorna il codice."""
    if not key or not account_id:
        raise ValueError("subscription voucher needs key and account_id")
    with _vouchers_lock:
        for code, v in _vouchers.items():
            if isinstance(v, dict) and v.get("key") == key:
                return code
        code, _ = _create_voucher(email, round(float(amount_eur), 2), kind="subscription",
                                  created_by="subscription", expiry_days=days,
                                  apply_bonus=False,
                                  code=SUBSCRIPTION_VOUCHER_PREFIX + _generate_voucher_code(),
                                  services=list(VOUCHER_DEFAULT_SERVICES),
                                  account_id=account_id, key=key)
    return code


def _voucher_remaining(v: dict) -> float:
    """Saldo residuo del voucher. Gestisce record legacy privi di ``remaining_eur``:
    se esiste il flag ``used`` binario  ->  0 residuo; altrimenti l'importo originale.
    """
    if "remaining_eur" in v:
        try:
            return max(0.0, round(float(v["remaining_eur"]), 2))
        except (TypeError, ValueError):
            return 0.0
    # Legacy: nessun remaining_eur memorizzato
    if v.get("used"):
        return 0.0
    try:
        return round(float(v.get("amount_eur", 0) or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def voucher_spent_eur(v: dict) -> float:
    """Quanto del voucher e' stato speso: consumi meno riaccrediti (`uses`, i
    rimborsi sono negativi). A differenza del saldo non cambia con la revoca,
    che azzera `remaining_eur`."""
    total = 0.0
    for u in v.get("uses") or []:
        try:
            total += float(u.get("amount_eur") or 0)
        except (AttributeError, TypeError, ValueError):
            continue
    return max(0.0, round(total, 2))


def _voucher_consume(code: str, amount: float, job_id: str = "",
                     service: str = "", account_id=None) -> float:
    """Scala ``amount`` EUR dal saldo del voucher ``code``. Ritorna il nuovo saldo
    residuo. Se il saldo scende sotto 0.01 EUR il voucher viene marcato ``used=True``.
    Solleva ``ValueError`` se il voucher non e spendibile, non copre ``service``
    (vedi `voucher_covers`), appartiene a un altro account (`voucher_usable_by`)
    o il saldo e insufficiente.

    Money-critical: the entire read-modify-write of ``remaining_eur`` must run
    under ``_vouchers_lock`` to prevent concurrent overspend of the pool.
    """
    with _vouchers_lock:
        v = _vouchers.get(code)
        if not v:
            raise ValueError("voucher not found")
        if v.get("revoked"):
            raise ValueError("voucher revoked")
        if v.get("expires_at", 0) <= time.time():
            raise ValueError("voucher expired")
        if not voucher_covers(v, service):
            raise ValueError(f"voucher not valid for service {service or '?'}")
        if not voucher_usable_by(v, account_id):
            raise ValueError("voucher reserved to another account")
        remaining = _voucher_remaining(v)
        # Arrotondamenti: se la differenza e <= 0.01 permettiamo lo spend (evita errori di 1 cent)
        if amount > remaining + 0.01:
            raise ValueError(f"insufficient balance: need {amount:.2f}, have {remaining:.2f}")
        spent = round(min(amount, remaining), 2)
        new_remaining = round(remaining - spent, 2)
        now = time.time()
        v["remaining_eur"] = new_remaining
        uses = v.get("uses")
        if not isinstance(uses, list):
            uses = []
        uses.append({
            "job_id": job_id,
            "amount_eur": spent,
            "at": now,
            "remaining_after": new_remaining,
        })
        v["uses"] = uses
        # Mark fully used solo quando il saldo e praticamente zero
        if new_remaining < 0.01:
            v["used"] = True
            v["used_at"] = now
        else:
            v["used"] = False
        _save_vouchers()
        return new_remaining


def has_refund_for_job(job_id: str, payment_token: str = "") -> bool:
    """True se esiste gia' una traccia PERSISTENTE di refund per il job:
    - un voucher di rimborso emesso con origin_job_id == job_id (path PayPal,
      filtrato anche su origin_order_id se ``payment_token`` e' noto), o
    - riaccrediti su voucher (uses con amount_eur negativo e stesso job_id)
      in numero >= degli addebiti per lo stesso job (un re-pagamento legittimo
      dello stesso job dopo un refund resta quindi rimborsabile).

    Guard idempotente money-critical: il flag in-memory job["refund_done"] si
    perde al restart (incidente 2026-06: recovery ri-esegue job gia' rimborsati
    e un secondo cancel/error duplicherebbe il rimborso).
    """
    if not job_id:
        return False
    tok = (payment_token or "").strip()
    with _vouchers_lock:
        # Path PayPal: voucher di rimborso gia' emesso per questo job/ordine.
        for v in _vouchers.values():
            if v.get("kind") != "refund" or v.get("origin_job_id") != job_id:
                continue
            if tok and v.get("origin_order_id") and v.get("origin_order_id") != tok:
                continue
            return True
        # Path voucher: confronta addebiti vs riaccrediti per il job.
        charged = refunded = 0
        for code, v in _vouchers.items():
            if tok and code != tok:
                continue
            uses = v.get("uses")
            if not isinstance(uses, list):
                continue
            for u in uses:
                if u.get("job_id") != job_id:
                    continue
                try:
                    amt = float(u.get("amount_eur", 0) or 0)
                except (TypeError, ValueError):
                    continue
                if amt > 0:
                    charged += 1
                elif amt < 0:
                    refunded += 1
        return refunded > 0 and refunded >= charged


def _voucher_refund(code: str, amount: float, job_id: str = "", reason: str = "") -> float:
    """Ri-accredita ``amount`` EUR sul voucher ``code`` (operazione inversa a consume).
    Ritorna il nuovo saldo residuo. Se il voucher era marcato used, lo riattiva.
    Solleva ``ValueError`` se il voucher non esiste.
    """
    with _vouchers_lock:
        v = _vouchers.get(code)
        if not v:
            raise ValueError("voucher not found")
        if v.get("revoked"):
            # Un buono revocato (pagamento stornato) non torna spendibile con
            # il riaccredito di un job annullato.
            print(f"[voucher] refund skipped on revoked voucher (job {job_id})")
            return 0.0
        remaining = _voucher_remaining(v)
        original = float(v.get("amount_eur", 0) or 0)
        new_remaining = round(min(remaining + amount, original), 2)
        now = time.time()
        v["remaining_eur"] = new_remaining
        uses = v.get("uses")
        if not isinstance(uses, list):
            uses = []
        uses.append({
            "job_id": job_id,
            "amount_eur": -round(amount, 2),  # negativo = refund
            "at": now,
            "remaining_after": new_remaining,
            "reason": reason,
        })
        v["uses"] = uses
        # Riattiva il voucher se aveva saldo e non e scaduto
        if new_remaining >= 0.01:
            v["used"] = False
            if "used_at" in v:
                del v["used_at"]
        _save_vouchers()
    print(f"[vouchers] Refund {amount:.2f} EUR -> {mask_code(code)} (new balance {new_remaining:.2f} EUR) reason={reason}")
    return new_remaining


# ---------------------------------------------------------------------------
# Paid optimization tracking
# ---------------------------------------------------------------------------

def _save_paid_opt_done():
    try:
        _atomic_write_json(_PAID_OPT_DONE_FILE, list(_paid_opt_done))
    except Exception as e:
        print(f"[paid_opt_done] Failed to save: {e}")


def _load_paid_opt_done():
    global _paid_opt_done
    if not _PAID_OPT_DONE_FILE.exists():
        return
    try:
        with open(_PAID_OPT_DONE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        _paid_opt_done = set(data) if isinstance(data, list) else set()
        print(f"[startup] Loaded {len(_paid_opt_done)} paid optimization completion record(s)")
    except Exception as e:
        print(f"[paid_opt_done] Failed to load: {e}")


def _mark_paid_opt_done(job_id: str):
    """DEPRECATED shim: routes legacy LLM opt completions to unified store."""
    _mark_paid_job_done(job_id, purpose="llm")


def _cleanup_paid_opt_done():
    """Rimuovi record se il set e troppo grande (non abbiamo timestamp nel set)."""
    if len(_paid_opt_done) > 1000:
        _paid_opt_done.clear()
        _save_paid_opt_done()


# ---------------------------------------------------------------------------
# F4: Unified paid jobs store with atomic migration
# ---------------------------------------------------------------------------

def _migrate_paid_opt_to_paid_jobs():
    """One-shot startup migration: legacy _paid_opt_done.json -> _paid_jobs_done.json.
    Atomic + idempotent. All legacy records are tagged purpose='llm'.
    """
    if _PAID_JOBS_DONE_FILE.exists():
        return  # already migrated
    if not _PAID_OPT_DONE_FILE.exists():
        _atomic_write_json(_PAID_JOBS_DONE_FILE, [])
        return
    bak = _PAID_OPT_DONE_FILE.with_suffix(".json.pre_unify_bak")
    if not bak.exists():
        shutil.copy2(_PAID_OPT_DONE_FILE, bak)
    try:
        with open(_PAID_OPT_DONE_FILE, "r", encoding="utf-8") as f:
            legacy = json.load(f)
    except Exception as e:
        raise RuntimeError(f"FATAL migration: cannot read legacy _paid_opt_done.json: {e}")
    if not isinstance(legacy, list):
        raise RuntimeError(f"FATAL migration: legacy data not a list: {type(legacy)}")
    unified = [{"job_id": jid, "purpose": "llm", "ts": 0} for jid in legacy if jid]
    _atomic_write_json(_PAID_JOBS_DONE_FILE, unified)
    print(f"[startup] Migrated {len(unified)} record(s) to _paid_jobs_done.json")


def _load_paid_jobs_done():
    global _paid_jobs_done
    if not _PAID_JOBS_DONE_FILE.exists():
        _paid_jobs_done = []
        return
    try:
        with open(_PAID_JOBS_DONE_FILE, "r", encoding="utf-8") as f:
            _paid_jobs_done = json.load(f)
        print(f"[startup] Loaded {len(_paid_jobs_done)} paid job completion record(s)")
    except Exception as e:
        print(f"[paid_jobs_done] Load failed: {e}")
        _paid_jobs_done = []


def _save_paid_jobs_done():
    with _paid_jobs_lock:
        _atomic_write_json(_PAID_JOBS_DONE_FILE, list(_paid_jobs_done))


def _is_paid_job_done(job_id: str) -> bool:
    if not job_id:
        return False
    return any(r.get("job_id") == job_id for r in _paid_jobs_done)


def paid_job_ids() -> set:
    """Job con un pagamento previsto, per i conteggi della console admin:
    registro `_paid_jobs_done`, ordini PayPal legati al job (capture, consumo,
    claim) e addebiti dei buoni (anche di abbonamento). Nessuno dei tre store
    si sfoltisce, e un rimborso successivo non toglie il job. Serve l'unione:
    claim, wizard combinato, ottimizzazione e traduzione non passano da
    `consume_payment_token` e quindi non scrivono `_paid_jobs_done`."""
    with _paid_jobs_lock:
        ids = {r.get("job_id") for r in _paid_jobs_done if isinstance(r, dict)}
    with _payments_lock:
        for pay in _payments.values():
            if isinstance(pay, dict):
                ids.update((pay.get("used_for_job"), pay.get("used_job_id"), pay.get("job_id")))
    with _vouchers_lock:
        for v in _vouchers.values():
            for u in (v.get("uses") if isinstance(v, dict) else None) or []:
                try:
                    if isinstance(u, dict) and float(u.get("amount_eur") or 0) > 0:
                        ids.add(u.get("job_id"))
                except (TypeError, ValueError):
                    continue
    ids.discard(None)
    ids.discard("")
    return ids


def _recover_orphaned_voucher_charges(jobs, resumable=()):
    """Recovery all'avvio: cerca addebiti voucher recenti (ultime 2 ore) il cui
    job_id non e ne in memoria (``jobs``) ne tra quelli completati con successo
    (verificato via ``_is_paid_job_done`` sul nuovo store unificato
    ``_paid_jobs_done``, che copre sia LLM sia Gemini TTS). Questo copre il
    caso in cui il server e stato riavviato/crashato durante un'operazione a
    pagamento: il voucher era gia stato addebitato ma il job non e mai
    terminato.
    Ri-accredita automaticamente l'importo sul voucher.

    ``resumable``: job che il recovery di questo avvio rilancia col proprio
    pagamento (``recovery.resumable_job_ids``). Non si toccano: il rimborso,
    se il job poi fallisce, lo fa il recovery. Riaccreditarli qui regalava il
    lavoro rifatto (GJKFsT4Qwx3zjLbu64Ppdg, 12/12/2026).
    """
    cutoff = time.time() - 2 * 3600  # ultime 2 ore
    recovered = 0
    for code, v in _vouchers.items():
        uses = v.get("uses")
        if not isinstance(uses, list):
            continue
        for use in uses:
            # Solo addebiti (positivi), non refund (negativi)
            amt = float(use.get("amount_eur", 0) or 0)
            if amt <= 0:
                continue
            use_time = float(use.get("at", 0) or 0)
            if use_time < cutoff:
                continue
            use_job_id = use.get("job_id", "")
            if not use_job_id:
                continue
            # Se il job e completato con successo  ->  non rimborsare
            if _is_paid_job_done(use_job_id):
                continue
            # Se il job e ancora in memoria  ->  non rimborsare (non dovrebbe accadere al restart)
            if use_job_id in jobs:
                continue
            if use_job_id in resumable:
                continue
            # Verifica che non sia gia stato rimborsato (cerca refund con stesso job_id)
            already_refunded = any(
                float(u.get("amount_eur", 0) or 0) < 0 and u.get("job_id") == use_job_id
                for u in uses
            )
            if already_refunded:
                continue
            try:
                _voucher_refund(
                    code, amt, job_id=use_job_id,
                    reason="Recovery avvio server: job orfano",
                )
                recovered += 1
            except Exception as e:
                print(f"[startup] Recovery failed for voucher {mask_code(code)} job {use_job_id}: {e}")
    if recovered:
        print(f"[startup] Recovered {recovered} orphaned voucher charge(s)")


# ---------------------------------------------------------------------------
# PayPal REST API v2
# ---------------------------------------------------------------------------

def _paypal_get_access_token():
    """Get OAuth2 access token (cached ~8h)."""
    import requests
    now = time.time()
    if _paypal_token_cache["access_token"] and _paypal_token_cache["expires_at"] > now + 60:
        return _paypal_token_cache["access_token"]
    if not _paypal_available():
        return None
    r = requests.post(
        f"{PAYPAL_API_BASE}/v1/oauth2/token",
        auth=(PAYPAL_CLIENT_ID, PAYPAL_SECRET),
        data={"grant_type": "client_credentials"},
        headers={"Accept": "application/json"},
        timeout=15,
    )
    if r.status_code != 200:
        # Diagnostic info — don't leak the secret, but show ID prefix and mode
        cid_hint = (PAYPAL_CLIENT_ID[:6] + "\u2026" + PAYPAL_CLIENT_ID[-4:]) if len(PAYPAL_CLIENT_ID) > 12 else "(too short)"
        body = (r.text or "")[:300]
        raise RuntimeError(
            f"PayPal OAuth failed: HTTP {r.status_code} on {PAYPAL_API_BASE} "
            f"(mode={PAYPAL_MODE}, client_id={cid_hint}, secret_len={len(PAYPAL_SECRET)}). "
            f"Response: {body}. "
            f"Verifica che le credenziali siano dell'app {PAYPAL_MODE.upper()} "
            f"creata su https://developer.paypal.com/dashboard/applications/{PAYPAL_MODE}"
        )
    data = r.json()
    _paypal_token_cache["access_token"] = data["access_token"]
    _paypal_token_cache["expires_at"] = now + int(data.get("expires_in", 28800)) - 60
    return data["access_token"]


def _paypal_create_order(amount_eur, description, custom_id=None, scope=""):
    """Create a PayPal Order. Returns dict with 'id' and 'status'.

    ``scope``: firma del perimetro acquistato (capitoli, voce, opzioni) che il
    guard anti doppio-pagamento di ``capture_and_store_order`` confronta con i
    capture gia' consumati dello stesso job."""
    import requests
    token = _paypal_get_access_token()
    if not token:
        raise RuntimeError("PayPal not configured")
    payload = {
        "intent": "CAPTURE",
        "purchase_units": [{
            "amount": {"currency_code": CAPTURE_CURRENCY, "value": f"{amount_eur:.2f}"},
            "description": description[:127],
        }],
        "application_context": {
            "brand_name": "Audiobook Maker",
            "user_action": "PAY_NOW",
            "shipping_preference": "NO_SHIPPING",
        },
    }
    if PAYPAL_IMMEDIATE_PAYMENT:
        # Gate preventivo sugli strumenti non immediati (eCheck / addebito su
        # conto bancario): con IMMEDIATE_PAYMENT_REQUIRED PayPal non consente al
        # pagante di completare l'ordine con uno strumento che si compensa in
        # giorni. Il filtro sul payment_status alla capture resta come rete di
        # sicurezza (vedi UNFUNDED_PENDING_REASONS): questo evita che il caso si
        # presenti del tutto.
        payload["application_context"]["payment_method"] = {
            "payer_selected": "PAYPAL",
            "payee_preferred": "IMMEDIATE_PAYMENT_REQUIRED",
        }
    if custom_id:
        payload["purchase_units"][0]["custom_id"] = custom_id[:127]
    r = requests.post(
        f"{PAYPAL_API_BASE}/v2/checkout/orders",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Prefer": "return=representation",
        },
        json=payload,
        timeout=15,
    )
    if r.status_code >= 400:
        # Log diagnostico prima di propagare: senza body + debug_id l'errore in
        # log e' solo "HTTP 4xx" e la causa non e' ricostruibile a posteriori.
        issue, name, description, debug_id = _paypal_error_details(r)
        print(f"[paypal] create_order refused http={r.status_code} "
              f"issue={issue or '-'} name={name or '-'} debug_id={debug_id or '-'} "
              f"body={(r.text or '')[:500]}")
    r.raise_for_status()
    resp = r.json()
    order_id = resp.get("id")
    if order_id:
        _register_pending_order(order_id, amount_eur, purpose=(custom_id or ""),
                                scope=scope)
    return resp


def _register_pending_order(order_id, amount_requested_eur, purpose="", scope=""):
    """Registra un ordine PayPal appena creato per amount reconciliation alla
    cattura. Cleanup automatico delle voci stantie (oltre PENDING_ORDER_TTL_SEC).
    """
    now = time.time()
    cutoff = now - PENDING_ORDER_TTL_SEC
    with _pending_orders_lock:
        for oid in list(_pending_orders.keys()):
            if _pending_orders[oid].get("created_at", 0) < cutoff:
                del _pending_orders[oid]
        _pending_orders[order_id] = {
            "amount_requested_eur": round(float(amount_requested_eur), 2),
            "created_at": now,
            "purpose": purpose,
            "scope": scope or "",
        }


def _get_pending_amount(order_id):
    """Ritorna amount richiesto al create, oppure None se non tracciato (es.
    server restart fra create e capture, oppure TTL scaduto).
    """
    with _pending_orders_lock:
        rec = _pending_orders.get(order_id)
        return float(rec["amount_requested_eur"]) if rec else None


def _get_pending_scope(order_id):
    """Perimetro registrato al create ("" se assente o ordine non tracciato)."""
    with _pending_orders_lock:
        rec = _pending_orders.get(order_id)
        return (rec.get("scope") or "") if rec else ""


def _consume_pending_order(order_id):
    """Rimuove l'ordine dal tracker pending (chiamato dopo cattura riuscita)."""
    with _pending_orders_lock:
        _pending_orders.pop(order_id, None)


# ---------------------------------------------------------------------------
# F3: Payment token consumption (voucher or captured PayPal order)
# ---------------------------------------------------------------------------

def _paypal_amount_matches(token: str, amount_eur: float, tolerance: float = 0.05) -> bool:
    """True if captured order amount >= amount_eur (with tolerance for rounding)."""
    pay = _payments.get(token)
    if not pay:
        return False
    if pay.get("pending_unfunded"):
        return False  # capture PENDING non finanziata: denaro non incassato
    return float(pay.get("amount_eur", 0) or 0) + tolerance >= float(amount_eur)


def _mark_paid_job_done(job_id: str, purpose: str = "gemini"):
    """Append a completion record. Persists to disk."""
    if not job_id:
        return
    with _paid_jobs_lock:
        _paid_jobs_done.append({"job_id": job_id, "purpose": purpose, "ts": time.time()})
    _save_paid_jobs_done()


def consume_payment_token(token: str, amount_eur: float, job_id: str,
                          purpose: str = "gemini", service: str = "",
                          account_id=None) -> str:
    """Consume a payment token (voucher or captured PayPal order).

    `service` (VOUCHER_SERVICES) e `account_id` (account della richiesta, None
    se anonima) valgono solo per i voucher: uno ristretto che non copre il
    servizio, o di un altro account, e' rifiutato.
    Returns the method used ("voucher" or "paypal").
    Raises ValueError if invalid / insufficient.
    """
    if not token:
        raise ValueError("missing payment_token")
    # Try voucher first
    if token in _vouchers:
        _voucher_consume(token, amount_eur, job_id=job_id, service=service,
                         account_id=account_id)
        _mark_paid_job_done(job_id, purpose=purpose)
        return "voucher"
    # Then PayPal captured order — atomic check-and-set under _payments_lock
    # to prevent double-spend under concurrent requests.
    with _payments_lock:
        pay = _payments.get(token)
        # `pending_unfunded`: capture eseguita ma denaro non trasferito (eCheck
        # & co.). Il record esiste per tracciabilita' ma NON e' spendibile:
        # senza questo guard il client potrebbe usare l'order_id come
        # payment_token e ottenere il servizio gratis.
        if pay and not pay.get("used", False) and not pay.get("pending_unfunded"):
            if not _paypal_amount_matches(token, amount_eur):
                raise ValueError("paypal amount mismatch")
            # Mark order as used INSIDE the lock so other threads see used=True
            pay["used"] = True
            pay["used_at"] = time.time()
            pay["used_for_job"] = job_id
            try:
                _save_payments()
            except Exception:
                pass  # best-effort persistence
            _mark_paid_job_done(job_id, purpose=purpose)
            return "paypal"
    raise ValueError("invalid payment_token")


def voice_clone_price_eur() -> float:
    """Prezzo della voce campione (§7.1). Un valore <= 0 significa gratis:
    il pannello di pagamento viene saltato e `commit` non consuma nulla."""
    return round(float(EUR_CLONED_VOICE), 2)


def release_payment_token(token: str, amount_eur: float, job_id: str,
                          method: str, reason: str = "") -> bool:
    """Rollback esatto di `consume_payment_token` (§7.2, «consuma prima,
    poi scrivi; se la scrittura fallisce, rilascia»).

    `method` e' la stringa ritornata dal consumo. Voucher: ri-accredito
    sull'originale. PayPal: l'ordine torna spendibile (`used=False`, via
    `used_at`/`used_for_job`) sotto `_payments_lock`. Ritorna True se ha
    ripristinato qualcosa; non solleva mai (il chiamante sta gia'
    gestendo un errore).
    """
    if not token:
        return False
    try:
        if method == "voucher":
            if token not in _vouchers:
                return False
            _voucher_refund(token, amount_eur, job_id=job_id, reason=reason or "rollback")
            return True
        if method == "paypal":
            with _payments_lock:
                pay = _payments.get(token)
                if not pay or not pay.get("used"):
                    return False
                pay["used"] = False
                pay.pop("used_at", None)
                pay.pop("used_for_job", None)
                pay["released_reason"] = reason or "rollback"
                pay["released_at"] = time.time()
                try:
                    _save_payments()
                except Exception:
                    pass
            return True
    except Exception as e:      # noqa: BLE001 - il rollback non deve mai propagare
        print(f"[payment] release_payment_token fallita per {job_id}: {e}", flush=True)
    return False


def email_for_token(token: str) -> str:
    """Best-effort: email associata a un payment token (voucher o PayPal order).

    Restituisce stringa vuota se il token non e' noto o non ha email. Funziona
    anche DOPO il consumo del token (sia il voucher sia l'ordine PayPal restano
    nei rispettivi store, marcati come usati/scalati). Usata per registrare il
    job pagato in modalita' batch (notifica + protezione heartbeat).
    """
    if not token:
        return ""
    v = _vouchers.get(token)
    if v:
        return (v.get("email") or "").strip().lower()
    with _payments_lock:
        pay = _payments.get(token)
        if pay:
            return (pay.get("email") or "").strip().lower()
    return ""


def payment_info(order_id) -> dict | None:
    """Copia del record di un ordine PayPal catturato, o None se ignoto.

    Per LEGGERE email/importo/stato fuori da payment.py senza toccare
    `_payments`: le modifiche passano da consume/release/settle/refund (M4).
    """
    with _payments_lock:
        pay = _payments.get(order_id or "")
        return dict(pay) if isinstance(pay, dict) else None


def voucher_info(code) -> dict | None:
    """Come `payment_info` per un voucher (saldo via `_voucher_remaining`)."""
    with _vouchers_lock:
        v = _vouchers.get(code or "")
        return dict(v) if isinstance(v, dict) else None


def iter_vouchers():
    """Istantanea `(codice, copia)` di tutti i voucher, per la console admin."""
    with _vouchers_lock:
        return [(c, dict(v)) for c, v in _vouchers.items()]


def refund_voucher_spends() -> dict:
    """`job_id -> origin_job_id` dei job pagati con un voucher di rimborso
    (`kind="refund"`, uso con importo positivo). L'origine e' il job il cui
    incasso il voucher restituisce; "" se il voucher non la porta. Serve
    all'audit premium per non contare due volte lo stesso incasso."""
    out = {}
    with _vouchers_lock:
        for v in _vouchers.values():
            if not isinstance(v, dict) or v.get("kind") != "refund":
                continue
            origin = v.get("origin_job_id") or ""
            for use in v.get("uses") or []:
                if not isinstance(use, dict) or not use.get("job_id"):
                    continue
                try:
                    if float(use.get("amount_eur", 0) or 0) <= 0:
                        continue
                except (TypeError, ValueError):
                    continue
                out[use["job_id"]] = origin
    return out


def order_id_for_job(job_id) -> str:
    """Ordine PayPal speso per `job_id` (`used_for_job` di consume_payment_token,
    `used_job_id` dei claim in audiobook_app, o il `job_id` della capture), o ""."""
    if not job_id:
        return ""
    with _payments_lock:
        for oid, pay in _payments.items():
            if job_id in (pay.get("used_for_job"), pay.get("used_job_id"), pay.get("job_id")):
                return oid
    return ""


def revoke_voucher(code, reason="") -> bool:
    """Console admin: marca usato un voucher (saldo a zero, `revoked=True`).
    False se il codice non esiste."""
    with _vouchers_lock:
        v = _vouchers.get(code)
        if not v:
            return False
        v["used"] = True
        v["used_at"] = time.time()
        v["remaining_eur"] = 0.0
        v["revoked"] = True
        v["revoke_reason"] = reason or "admin revoke"
        _save_vouchers()
    return True


def record_voucher_notification(code, email) -> bool:
    """Console admin: annota l'invio dell'email col codice (`notified`:
    lista di `{at, email}`). False se il codice non esiste."""
    with _vouchers_lock:
        v = _vouchers.get(code)
        if not v:
            return False
        v.setdefault("notified", []).append({"at": time.time(), "email": email})
        _save_vouchers()
    return True


def _paypal_error_details(r):
    """Estrae (issue, name, description, debug_id) da una risposta PayPal 4xx/5xx.

    Il body di errore PayPal ha forma::

        {"name": "UNPROCESSABLE_ENTITY", "message": "...",
         "details": [{"issue": "INSTRUMENT_DECLINED", "description": "..."}],
         "debug_id": "..."}

    L'header ``PayPal-Debug-Id`` e' il riferimento da citare nel supporto PayPal.
    Best-effort: risposte non-JSON o senza `details` non devono far esplodere il
    chiamante (che sta gia' gestendo un errore).
    """
    issue = name = description = ""
    debug_id = (r.headers.get("PayPal-Debug-Id")
                or r.headers.get("Paypal-Debug-Id") or "")
    try:
        body = r.json()
    except Exception:
        body = None
    if isinstance(body, dict):
        name = str(body.get("name") or "")
        description = str(body.get("message") or "")
        debug_id = debug_id or str(body.get("debug_id") or "")
        details = body.get("details")
        if isinstance(details, list) and details and isinstance(details[0], dict):
            issue = str(details[0].get("issue") or "")
            description = str(details[0].get("description") or description)
    return issue, name, description, debug_id


class PayPalCaptureRefusedError(ValueError):
    """PayPal ha rifiutato la capture di un ordine gia' approvato (HTTP 4xx).

    Espone l'``issue`` PayPal (`INSTRUMENT_DECLINED`, `ORDER_NOT_APPROVED`,
    `PAYER_ACTION_REQUIRED`, `TRANSACTION_REFUSED`, `COMPLIANCE_VIOLATION`, ...)
    e il ``debug_id``: senza questi dati un 422 in log e' cieco e la causa reale
    (rifiuto dell'emittente vs errore nostro) non e' distinguibile a posteriori.
    Vedi caso ordine 36M6852033504281N (2026-07, carta IN su importo EUR).
    """

    def __init__(self, message, issue="", name="", debug_id="",
                 status_code=0, body=""):
        super().__init__(message)
        self.issue = issue or ""
        self.name = name or ""
        self.debug_id = debug_id or ""
        self.status_code = int(status_code or 0)
        self.body = body or ""


# Forma di un order id PayPal (in produzione 17 caratteri maiuscoli/cifre;
# ammessi anche `-`/`_` e minuscole, usati dai fixture). Il valore arriva dal
# client e finisce nel PATH di una richiesta firmata con il token del
# commerciante: senza questo controllo un id come
# `../../payments/captures/<id>/refund?` potrebbe trasformare la capture in
# un rimborso (S1, 2026-10-12). Esclusi `/`, `.`, `?`, `#`, spazi, `<`.
_ORDER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}\Z")


def mask_code(code) -> str:
    """Codice voucher per log e stampe: prime 4 cifre e `…`. Un codice intero
    sul journal e' spendibile da chi legge i log (S13, 2026-10-13)."""
    s = str(code or "")
    return s if len(s) <= 4 else s[:4] + "…"


def is_order_id(order_id) -> bool:
    """True se `order_id` ha la forma di un id ordine PayPal."""
    return bool(isinstance(order_id, str) and _ORDER_ID_RE.match(order_id))


def _check_order_id(order_id):
    if not is_order_id(order_id):
        raise ValueError("invalid order_id")


def _paypal_capture_order(order_id):
    """Capture a previously-approved order. Returns captured order dict.

    Su rifiuto PayPal (4xx) logga body + debug_id e solleva
    ``PayPalCaptureRefusedError`` con l'issue diagnostico.
    """
    import requests
    _check_order_id(order_id)
    token = _paypal_get_access_token()
    if not token:
        raise RuntimeError("PayPal not configured")
    r = requests.post(
        f"{PAYPAL_API_BASE}/v2/checkout/orders/{order_id}/capture",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        timeout=20,
    )
    if r.status_code >= 400:
        issue, name, description, debug_id = _paypal_error_details(r)
        body = (r.text or "")[:500]
        print(f"[paypal] capture refused order={order_id} http={r.status_code} "
              f"issue={issue or '-'} name={name or '-'} debug_id={debug_id or '-'} "
              f"body={body}")
        label = issue or name or f"HTTP {r.status_code}"
        msg = f"PayPal refused the capture ({label})"
        if description:
            msg += f": {description}"
        raise PayPalCaptureRefusedError(
            msg, issue=issue, name=name, debug_id=debug_id,
            status_code=r.status_code, body=body)
    return r.json()


CAPTURE_CURRENCY = "EUR"


class CaptureAmountMismatchError(ValueError):
    """Capture amount non corrisponde a quanto creato (price tampering)."""


class DuplicateJobCaptureError(ValueError):
    """Il job ha gia' un capture PayPal incassato E consumato: catturare un
    secondo ordine sarebbe un doppio addebito. Sollevata PRIMA di chiamare
    l'API di capture, cosi' l'ordine approvato-ma-non-catturato si auto-annulla
    in PayPal (nessun secondo addebito). Vedi incidente doppio pagamento
    K1Rpn-x0fmaylsjKYGdftg (2026-07)."""


class UnfundedCaptureError(ValueError):
    """Capture riuscita ma in stato PENDING non finanziato (eCheck & simili):
    il denaro non e' sul conto e puo' non arrivarci mai. Il servizio NON va
    erogato.

    Il record resta in ``_payments`` con ``pending_unfunded=True``: NON
    consumabile come payment token, NON rimborsabile in automatico (rimborsare
    denaro mai ricevuto sarebbe una seconda perdita), ma visibile per la
    riconciliazione manuale quando l'eCheck si compensa o viene annullato.
    """

    def __init__(self, message, reason="", order_id="", amount_eur=0.0,
                 capture_id=""):
        super().__init__(message)
        self.reason = (reason or "").upper()
        self.order_id = order_id or ""
        self.amount_eur = float(amount_eur or 0)
        self.capture_id = capture_id or ""


def _same_paid_scope(paid, new_scope, new_amount, tolerance=0.01):
    """True se il nuovo ordine (``new_scope``/``new_amount`` dal create) copre
    lo STESSO perimetro del capture ``paid``: e' il ri-click da rifiutare.

    Con entrambe le firme note decide la firma. Se una manca (capture
    precedente all'introduzione della firma) decide l'importo: il ri-click ha
    lo stesso importo, un perimetro di capitoli diverso quasi mai. Senza dati
    per distinguere (pending perso al restart) resta True: nel dubbio si
    rifiuta, l'ordine non catturato si auto-annulla in PayPal.
    """
    old_scope = paid.get("scope") or ""
    if old_scope and new_scope:
        return old_scope == new_scope
    if new_amount is None:
        return True
    try:
        old_amount = float(paid.get("amount_requested_eur",
                                    paid.get("amount_eur", 0)) or 0)
    except (TypeError, ValueError):
        return True
    return abs(old_amount - float(new_amount)) <= tolerance


def capture_and_store_order(order_id: str, job_id: str = "",
                            amount_tolerance: float = 0.01):
    """Cattura un ordine PayPal in modo atomico con amount reconciliation.

    Acquisisce ``_capture_lock`` per tutto il flusso (idempotency check ->
    capture API -> validazione amount -> store) per evitare race condition
    su capture concorrenti dello stesso ``order_id``.

    Ritorna dict con: amount_eur, email, capture_id, captured_at, already_captured.

    Raise:
      - ``ValueError`` su input invalido o capture rifiutata da PayPal
      - ``CaptureAmountMismatchError`` se l'amount catturato differisce da quello
        registrato al create oltre la tolleranza (price tampering defense).
      - ``UnfundedCaptureError`` se la capture torna PENDING con un reason di
        mancato trasferimento fondi (``UNFUNDED_PENDING_REASONS``).
    """
    if not order_id:
        raise ValueError("missing order_id")
    _check_order_id(order_id)

    with _capture_lock:
        # Idempotency: se gia' capturato, ritorna lo stato salvato
        with _payments_lock:
            pay = _payments.get(order_id)
        if pay:
            if pay.get("pending_unfunded"):
                # Ordine gia' catturato ma non finanziato: ri-tentare non
                # cambia nulla lato PayPal, e il servizio resta non erogabile.
                raise UnfundedCaptureError(
                    "PayPal capture pending/unfunded "
                    f"({pay.get('pending_reason') or 'PENDING'})",
                    reason=pay.get("pending_reason", ""), order_id=order_id,
                    amount_eur=pay.get("amount_eur", 0),
                    capture_id=pay.get("capture_id", ""))
            return {
                "order_id": order_id,
                "amount_eur": pay.get("amount_eur", 0),
                "email": pay.get("email", ""),
                "capture_id": pay.get("capture_id", ""),
                "captured_at": pay.get("captured_at", 0),
                "already_captured": True,
            }

        # Idempotency a livello JOB (anti doppio-pagamento). Se il job ha gia'
        # un capture incassato con order_id DIVERSO, questo e' un secondo ordine
        # nato da un ri-click del bottone PayPal prima della conferma: NON lo
        # catturiamo. L'ordine approvato-ma-non-catturato si auto-annulla in
        # PayPal (nessun secondo addebito).
        #   - capture esistente NON consumato -> riusa quel token (il flusso
        #     prosegue col pagamento gia' incassato).
        #   - capture esistente gia' consumato -> job pagato/in corso ->
        #     DuplicateJobCaptureError (il frontend mostra "gia' pagato"),
        #     salvo che il nuovo ordine copra un PERIMETRO diverso da ogni
        #     capture consumato e non rimborsato (vedi _same_paid_scope).
        # Serializzato da _capture_lock: due capture concorrenti sullo stesso
        # job (order_id diversi) non possono superare entrambi il guard.
        if job_id:
            with _payments_lock:
                existing = None
                consumed_oids = []
                for oid, p in _payments.items():
                    if (isinstance(p, dict) and oid != order_id
                            and (p.get("job_id", "") or "") == job_id
                            and p.get("captured_at")
                            and not p.get("pending_unfunded")):
                        if p.get("used"):
                            consumed_oids.append(oid)
                        existing = (oid, p)
                        if not p.get("used"):
                            break  # preferisci un capture ancora consumabile
            if existing is not None:
                eoid, ep = existing
                if ep.get("used"):
                    # Il capture consumato puo' essere stato ANNULLATO e
                    # RIMBORSATO (job cancellato, errore, heartbeat): in quel
                    # caso il cliente non ha piu' nulla di pagato su questo job
                    # e deve poter ri-pagare lo STESSO job_id, altrimenti resta
                    # bloccato per sempre (incidente 89eGMA9eVVgUxxVOA-fpuA:
                    # 5 ordini approvati e mai catturati, "tasto disabilitato").
                    # Il guard resta pieno finche' esiste anche un solo capture
                    # consumato e NON rimborsato: quello e' il doppio addebito
                    # da impedire (incidente K1Rpn-x0fmaylsjKYGdftg).
                    unrefunded = [o for o in consumed_oids
                                  if not has_refund_for_job(job_id, o)]
                    # Acquisto incrementale (incidente GEaj_Xkk_p018GNYasEmWQ,
                    # 2026-10-16: pagato il capitolo 1, poi reset ai capitoli e
                    # nuovo ordine per i capitoli 2-14): un ordine il cui
                    # perimetro differisce da OGNI capture consumato e non
                    # rimborsato non e' un ri-click ma un servizio nuovo.
                    new_scope = _get_pending_scope(order_id)
                    new_amount = _get_pending_amount(order_id)
                    with _payments_lock:
                        same = [o for o in unrefunded
                                if _same_paid_scope(_payments.get(o) or {},
                                                    new_scope, new_amount)]
                    if same:
                        raise DuplicateJobCaptureError(
                            f"job {job_id} already has a consumed capture "
                            f"({','.join(same)}) for the same scope; "
                            f"refusing duplicate capture of order {order_id}")
                    if unrefunded:
                        print(f"[paypal] job {job_id}: ordine {order_id} su "
                              f"perimetro diverso dai capture consumati "
                              f"{','.join(unrefunded)} -> capture consentita "
                              f"(acquisto incrementale)")
                    else:
                        print(f"[paypal] job {job_id}: capture consumati "
                              f"{','.join(consumed_oids)} tutti gia' rimborsati -> "
                              f"capture di {order_id} consentita (ri-pagamento)")
                else:
                    print(f"[paypal] duplicate capture for job {job_id}: reusing "
                          f"already-captured order {eoid}, skipping capture "
                          f"of {order_id}")
                    return {
                        "order_id": eoid,
                        "amount_eur": ep.get("amount_eur", 0),
                        "email": ep.get("email", ""),
                        "capture_id": ep.get("capture_id", ""),
                        "captured_at": ep.get("captured_at", 0),
                        "already_captured": True,
                        "duplicate_skipped_order_id": order_id,
                    }

        # Capture via PayPal API
        captured = _paypal_capture_order(order_id)

        purchase_units = captured.get("purchase_units", [])
        if not purchase_units:
            raise ValueError("invalid capture response: no purchase_units")
        pu = purchase_units[0]
        captures = pu.get("payments", {}).get("captures", [])
        if not captures or captures[0].get("status") not in ("COMPLETED", "PENDING"):
            raise ValueError("payment not completed")
        cap = captures[0]
        pending_reason = ""
        if (cap.get("status") or "").upper() == "PENDING":
            pending_reason = (
                (cap.get("status_details") or {}).get("reason") or "").upper()
        unfunded = bool(pending_reason) and pending_reason in UNFUNDED_PENDING_REASONS
        if pending_reason and not unfunded:
            # Non in blocklist (es. PENDING_REVIEW): accettato, ma il denaro non
            # e' ancora sul conto. Log esplicito per capire cosa arriva davvero
            # in produzione ed eventualmente estendere la lista.
            print(f"[paypal] WARN capture PENDING accettata order={order_id} "
                  f"job={job_id or '-'} reason={pending_reason or '(nessuno)'}")
        # Gli ordini li crea il server, sempre in EUR. Un ordine creato dal
        # client con il client ID pubblico puo' essere in un'altra valuta:
        # senza questo controllo 1000 JPY entrerebbero come 1000 EUR.
        currency = str((cap.get("amount") or {}).get("currency_code") or "").upper()
        if currency != CAPTURE_CURRENCY:
            raise CaptureAmountMismatchError(
                f"capture currency {currency or '(none)'} != {CAPTURE_CURRENCY} "
                f"(order {order_id}): captured but NOT credited, refund by hand")
        try:
            amount_eur = float(cap.get("amount", {}).get("value", "0"))
        except (TypeError, ValueError):
            raise ValueError("invalid captured amount")

        # Amount reconciliation: confronto con quanto registrato al create.
        # Se pending non disponibile (server restart fra create e capture),
        # log warning e accetta l'amount catturato (graceful degradation).
        expected = _get_pending_amount(order_id)
        if expected is not None:
            if abs(amount_eur - expected) > amount_tolerance:
                raise CaptureAmountMismatchError(
                    f"capture amount {amount_eur:.2f} != requested {expected:.2f} "
                    f"(order {order_id})"
                )
        else:
            print(f"[paypal] WARN capture without pending record: order={order_id} "
                  f"amount={amount_eur:.2f} (server restart or expired TTL)")

        payer = captured.get("payer", {})
        email = (payer.get("email_address") or "").lower().strip()

        if not job_id:
            # Nessun job_id esplicito (es. voci campionate: capture legato solo
            # al purpose registrato al create): recupera dal pending SOLO se il
            # purpose e' un job voice-clone (vc:<id>). Ogni altro purpose resta
            # senza job_id, comportamento invariato.
            with _pending_orders_lock:
                _pending = _pending_orders.get(order_id)
            _purpose = (_pending.get("purpose") or "") if _pending else ""
            if _purpose.startswith("vc:"):
                job_id = _purpose

        with _payments_lock:
            # Re-check sotto _payments_lock (defense-in-depth: il _capture_lock
            # gia' serializza, ma garantiamo coerenza completa con altri reader)
            if order_id in _payments:
                pay = _payments[order_id]
                if pay.get("pending_unfunded"):
                    raise UnfundedCaptureError(
                        "PayPal capture pending/unfunded "
                        f"({pay.get('pending_reason') or 'PENDING'})",
                        reason=pay.get("pending_reason", ""),
                        order_id=order_id,
                        amount_eur=pay.get("amount_eur", 0),
                        capture_id=pay.get("capture_id", ""))
                return {
                    "amount_eur": pay.get("amount_eur", 0),
                    "email": pay.get("email", ""),
                    "capture_id": pay.get("capture_id", ""),
                    "captured_at": pay.get("captured_at", 0),
                    "already_captured": True,
                }
            now = time.time()
            rec = {
                "order_id": order_id,
                "amount_eur": amount_eur,
                "amount_requested_eur": expected if expected is not None else amount_eur,
                "email": email,
                "job_id": job_id,
                "captured_at": now,
                "used": False,
                "used_at": None,
                "capture_id": cap.get("id", ""),
                "scope": _get_pending_scope(order_id),
            }
            if pending_reason:
                rec["pending_reason"] = pending_reason
            if unfunded:
                # Registrato comunque: se l'eCheck si compensa il denaro arriva
                # davvero e serve la traccia per la riconciliazione manuale.
                rec["pending_unfunded"] = True
            _payments[order_id] = rec
            try:
                _save_payments()
            except Exception as e:
                print(f"[paypal] save_payments failed (post-capture): {e}")

        _consume_pending_order(order_id)

        if unfunded:
            print(f"[paypal] UNFUNDED capture order={order_id} "
                  f"job={job_id or '-'} reason={pending_reason} "
                  f"amount={amount_eur:.2f} -> servizio NON erogato")
            raise UnfundedCaptureError(
                f"PayPal capture pending/unfunded ({pending_reason})",
                reason=pending_reason, order_id=order_id,
                amount_eur=amount_eur, capture_id=cap.get("id", ""))

        return {
            "order_id": order_id,
            "amount_eur": amount_eur,
            "email": email,
            "capture_id": cap.get("id", ""),
            "captured_at": _payments[order_id]["captured_at"],
            "already_captured": False,
        }


# ---------------------------------------------------------------------------
# Capture PayPal incassati ma mai consumati (used=False) — detection & refund
# ---------------------------------------------------------------------------
# Difetto storico: un ordine PayPal viene catturato (PAYMENT_CAPTURED, used=False)
# ma la chiamata che lo consuma (/api/translate, /api/optimize, /api/generate)
# non parte mai — tipicamente per un redirect mobile interrotto. Il job resta in
# `analyzed`, viene poi smaltito dalla cleanup "stale analyzed" e il capture
# rimane orfano in _payments.json: cliente addebitato, nessun servizio, nessun
# rimborso. Le funzioni sotto rilevano e rimborsano questi capture.

def iter_unused_captures(min_age_sec=0, now=None):
    """Elenca i capture PayPal incassati ma NON consumati (`used` falsy).

    Un record è incluso se ha `captured_at` valorizzato, `used` falsy e (se
    `min_age_sec` > 0) un'età >= min_age_sec. Salta i record già marcati per
    rimborso manuale che non vogliamo ri-segnalare? No: vengono inclusi finché
    `used` è falsy, così l'admin continua a vederli finché non agisce.

    Ritorna lista di dict: order_id, amount_eur, email, job_id, captured_at,
    age_sec, capture_id, needs_manual_refund.
    """
    if now is None:
        now = time.time()
    out = []
    with _payments_lock:
        items = list(_payments.items())
    for oid, pay in items:
        if not isinstance(pay, dict):
            continue
        if pay.get("used"):
            continue
        if pay.get("pending_unfunded"):
            # Denaro mai arrivato: non e' un capture orfano da rimborsare, e
            # rimborsarlo (voucher) sarebbe una seconda perdita.
            continue
        cap_at = pay.get("captured_at")
        if not cap_at:
            continue
        age = now - float(cap_at)
        if min_age_sec and age < min_age_sec:
            continue
        out.append({
            "order_id": oid,
            "amount_eur": float(pay.get("amount_eur", 0) or 0),
            "email": (pay.get("email") or "").strip(),
            "job_id": pay.get("job_id", "") or "",
            "captured_at": float(cap_at),
            "age_sec": age,
            "capture_id": pay.get("capture_id", "") or "",
            "needs_manual_refund": bool(pay.get("needs_manual_refund")),
        })
    out.sort(key=lambda r: r["captured_at"])
    return out


def refund_unused_capture(order_id, reason="", force=False):
    """Rimborsa un singolo capture PayPal incassato ma non consumato.

    Comportamento (money-critical, idempotente):
      - Se l'ordine non esiste o è già `used` → no-op (ritorna None).
      - Se `AUTO_REFUND_UNUSED_CAPTURES` (o `force=True`) ed esiste l'email del
        pagante → emette un voucher di rimborso (kind="refund", bonus standard),
        marca l'ordine `used=True` con causale, salva. Idempotente: un secondo
        giro trova `used=True` e non fa nulla.
      - Se manca l'email (impossibile emettere voucher) → marca
        `needs_manual_refund=True` SENZA consumare l'ordine, così resta visibile
        ai report finché l'admin non emette il rimborso PayPal manuale.
      - Se auto-refund disattivo e non `force` → marca `needs_manual_refund=True`
        e lascia all'admin.

    Ritorna dict {order_id, amount_eur, email, job_id, voucher_code, manual} o None.
    """
    with _payments_lock:
        pay = _payments.get(order_id)
        if not pay or not isinstance(pay, dict):
            return None
        if pay.get("used"):
            return None
        if pay.get("pending_unfunded"):
            # Mai incassato: nessun rimborso dovuto (ne' voucher ne' manuale).
            return None
        amount = float(pay.get("amount_eur", 0) or 0)
        email = (pay.get("email") or "").strip().lower()
        job_id = pay.get("job_id", "") or ""

    do_voucher = (AUTO_REFUND_UNUSED_CAPTURES or force) and bool(email) and amount > 0
    voucher_code = None

    if do_voucher:
        # _create_voucher prende il proprio lock (_vouchers_lock): chiamata fuori
        # da _payments_lock per evitare lock-ordering inconsistente.
        voucher_code, _ = _create_voucher(
            email, amount, origin_order_id=order_id, origin_job_id=job_id,
            kind="refund",
            note=f"auto-refund capture non consumato ({reason})"[:500],
            created_by="auto_refund",
            # Pagamento mai usato: si rende l'importo pagato, senza il +10%
            # (pagare e non avviare il job non deve valere uno sconto).
            apply_bonus=False,
        )

    with _payments_lock:
        pay = _payments.get(order_id)
        if not pay:
            return None
        if pay.get("used"):
            # Race: consumato/rimborsato nel frattempo. Se avevamo appena emesso
            # un voucher è un caso patologico (consume + refund concorrenti); lo
            # logghiamo ma non ritocchiamo lo stato.
            if voucher_code:
                print(f"[payment] WARN refund_unused_capture race: order {order_id} "
                      f"diventato used dopo emissione voucher {voucher_code}")
            return None
        now = time.time()
        if voucher_code:
            pay["used"] = True
            pay["used_at"] = now
            pay["used_for"] = "auto_refund_unused"
            pay["refund_reason"] = (reason or "")[:200]
            pay["refund_voucher"] = voucher_code
            pay.pop("needs_manual_refund", None)
            manual = False
        else:
            # Nessun voucher emesso (no email / auto-refund off): segnala manuale.
            pay["needs_manual_refund"] = True
            pay["refund_reason"] = (reason or "")[:200]
            manual = True
        try:
            _save_payments()
        except Exception as e:
            print(f"[payment] save_payments failed (refund_unused_capture): {e}")

    return {
        "order_id": order_id,
        "amount_eur": amount,
        "email": email,
        "job_id": job_id,
        "voucher_code": voucher_code,
        "manual": manual,
    }


def refund_unused_captures_for_job(job_id, reason=""):
    """Rimborsa tutti i capture non consumati legati a `job_id`.

    Usato dalla cleanup del job: quando un job pagato viene smaltito senza che il
    servizio sia partito, ogni capture orfano viene rimborsato (o segnalato per
    rimborso manuale). Ritorna la lista dei risultati (dict di
    `refund_unused_capture`, esclusi i no-op).
    """
    if not job_id:
        return []
    with _payments_lock:
        order_ids = [
            oid for oid, pay in _payments.items()
            if isinstance(pay, dict) and not pay.get("used")
            and (pay.get("job_id", "") or "") == job_id
            and pay.get("captured_at")
            and not pay.get("pending_unfunded")
        ]
    results = []
    for oid in order_ids:
        try:
            res = refund_unused_capture(oid, reason=reason)
            if res:
                results.append(res)
        except Exception as e:
            print(f"[payment] refund_unused_captures_for_job error order={oid}: {e}")
    return results


def settle_capture_consumed(order_id, job_id="", reason=""):
    """Marca `used=True` un capture PayPal incassato ma non consumato, SENZA
    rimborso: il servizio è stato erogato (o sta per esserlo), quindi il denaro
    è dovuto.

    Usato per correggere il falso positivo del rilevatore di capture orfani su
    job realmente consegnati (traduzione/ottimizzazione andata a buon fine ma
    il mark-consume non è mai avvenuto — es. divergenza di stima frontend/backend).
    Idempotente: un ordine già `used` è no-op. Ritorna dict
    {order_id, amount_eur, email} o None.
    """
    if not order_id:
        return None
    with _payments_lock:
        pay = _payments.get(order_id)
        if not isinstance(pay, dict):
            return None
        if pay.get("used"):
            return None
        if not pay.get("captured_at"):
            return None
        if pay.get("pending_unfunded"):
            # Il servizio non e' stato erogato contro questo ordine (la capture
            # e' stata rifiutata a monte): incassarlo come "dovuto" darebbe per
            # buono denaro mai ricevuto.
            return None
        pay["used"] = True
        pay["used_at"] = time.time()
        pay["used_for"] = "delivered_settle"
        if job_id:
            pay["used_for_job"] = job_id
        pay["settle_reason"] = (reason or "")[:200]
        pay.pop("needs_manual_refund", None)
        res = {
            "order_id": order_id,
            "amount_eur": float(pay.get("amount_eur", 0) or 0),
            "email": (pay.get("email") or "").strip().lower(),
        }
        try:
            _save_payments()
        except Exception as e:
            print(f"[payment] save_payments failed (settle_capture_consumed): {e}")
    return res


def settle_delivered_captures_for_job(job_id, reason=""):
    """Riconcilia i capture non consumati di un job il cui servizio risulta
    EROGATO. Contraltare di `refund_unused_captures_for_job` (lì il job è stato
    smaltito senza consegna → rimborso).

    Distingue due sotto-casi, perché un job consegnato può avere piu' di un
    capture (doppio pagamento da ri-click PayPal, incidente K1Rpn 2026-07):

      - Il job ha GIA' un capture consumato (`used=True`): il servizio è coperto
        da quello. Ogni ULTERIORE capture non consumato è un DOPPIO ADDEBITO
        reale → `refund_unused_capture(force=True)` (voucher o manual refund),
        NON incasso.
      - Nessun capture consumato ma servizio erogato: vero falso positivo (il
        mark-consume non è mai avvenuto) → `settle_capture_consumed` (denaro
        dovuto, nessun rimborso).

    Ritorna la lista dei risultati (esclusi no-op). Gli esiti di rimborso
    duplicato portano `refunded_duplicate=True`.
    """
    if not job_id:
        return []
    with _payments_lock:
        job_orders = [
            (oid, pay) for oid, pay in _payments.items()
            if isinstance(pay, dict)
            and (pay.get("job_id", "") or "") == job_id
            and pay.get("captured_at")
            and not pay.get("pending_unfunded")
        ]
    has_consumed = any(pay.get("used") for _, pay in job_orders)
    unused = [oid for oid, pay in job_orders if not pay.get("used")]
    out = []
    for oid in unused:
        try:
            if has_consumed:
                # Un pagamento del job è gia' stato consumato per erogare il
                # servizio: questo capture è un duplicato reale → rimborso.
                r = refund_unused_capture(
                    oid, reason=(f"{reason} [duplicate-of-delivered]").strip(),
                    force=True)
                if r:
                    r["refunded_duplicate"] = True
                    out.append(r)
            else:
                r = settle_capture_consumed(oid, job_id=job_id, reason=reason)
                if r:
                    out.append(r)
        except Exception as e:
            print(f"[payment] settle_delivered_captures_for_job error order={oid}: {e}")
    return out
