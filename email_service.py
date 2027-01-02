"""
email_service.py — Infrastruttura email per Audiobook Maker.

Funzioni:
  - _smtp_available: verifica configurazione SMTP
  - _send_email: invio HTML email via SMTP
  - _admin_notify_generation: accodamento evento per digest admin
  - _try_send_admin_digest: invio digest se rate limit permette
  - _try_send_voxcpm_digest: digest quotidiano dei ritentativi VoxCPM
  - _send_payment_receipt_email: ricevuta pagamento PayPal
  - _send_voucher_email: email buono rimborso (ottimizzazione testo AI)
  - _send_gemini_failed_refund_email: notifica fallimento generazione voci PREMIUM + rimborso

Dipende solo dalla stdlib e da os.environ — nessun import da audiobook_app.
"""

import html
import os
from env_utils import env_str, env_int
import edge_health
import i18n as _i18n
import email_layout as _layout
import email_layout as _layout
import email_layout as _layout
import email_layout as _layout
from ratelimit import throttle_ok as _throttle_ok
from client_identity import EMAIL_RE as _EMAIL_RE
import threading
import time

# ---------------------------------------------------------------------------
# SMTP config (letti da os.environ — stessa logica di audiobook_app.py)
# ---------------------------------------------------------------------------

SMTP_HOST = env_str("ABM_SMTP_HOST")
SMTP_PORT = env_int("ABM_SMTP_PORT", 587)
SMTP_USER = env_str("ABM_SMTP_USER")
SMTP_PASS = env_str("ABM_SMTP_PASS")
SMTP_FROM = env_str("ABM_SMTP_FROM", "noreply@audiobook-maker.com", fallback="ABM_SMTP_USER")
# Casella di assistenza utenti (form "Contatta supporto" del sito).
# Inoltrata via MX esterno alla mailbox del titolare: qui serve solo l'indirizzo.
SUPPORT_EMAIL = env_str("ABM_SUPPORT_EMAIL", "support@audiobook-maker.com")
BASE_URL = env_str("ABM_BASE_URL").rstrip("/")

# ---------------------------------------------------------------------------
# Voce campionata: testi email per lingua (i18n/voice_clone_emails.json)
# ---------------------------------------------------------------------------

_VC_I18N = _i18n.load("voice_clone_emails")

# ---------------------------------------------------------------------------
# Admin digest config
# ---------------------------------------------------------------------------

ADMIN_EMAIL = env_str("ABM_ADMIN_EMAIL")
ADMIN_DIGEST_INTERVAL_SEC = 24 * 60 * 60  # 24 ore tra un digest e il successivo

# Il digest quotidiano VoxCPM: acceso quando c'e' un admin a cui mandarlo,
# spegnibile senza toccare l'altro digest.
VOXCPM_DIGEST = env_str("ABM_VOXCPM_DIGEST", "1").lower() not in (
    "0", "false", "off", "no")

_admin_queue = []          # list of dicts: {title, author, filename, voice, chapters, words, duration_est, timestamp}
_admin_queue_lock = threading.Lock()
_admin_last_sent = 0.0     # timestamp dell'ultimo digest inviato

# Throttle anti-flood per admin failure alerts: chiave = f"{job_id}::{kind}"
_admin_failure_last = {}
_admin_failure_lock = threading.Lock()

# ---------------------------------------------------------------------------
# Funnel provider hook (iniettato da audiobook_app — nessun import circolare)
# ---------------------------------------------------------------------------

_funnel_provider = None  # callable() -> dict | None, iniettato da audiobook_app


def set_funnel_provider(fn):
    global _funnel_provider
    _funnel_provider = fn


def _funnel_block_html():
    """Blocco HTML col funnel app->web->premium (ultimi 30gg). '' se non disponibile."""
    fn = _funnel_provider
    if not fn:
        return ""
    try:
        f = fn() or {}
    except Exception:
        return ""
    if not f:
        return ""
    ao = f.get("app_open", {}).get("total", 0)
    wv = f.get("web_visit_from_app", {}).get("total", 0)
    pay = f.get("payment_from_app", {}).get("total", 0)
    conv = round(f.get("conversion_rate", 0.0) * 100, 1)
    return (
        "<h3 style='margin:18px 0 6px'>Funnel app &rarr; web &rarr; premium (30gg)</h3>"
        f"<p style='margin:0'>App attive: <b>{ao}</b> &middot; Arrivi dall'app: <b>{wv}</b> "
        f"&middot; Pagamenti dall'app: <b>{pay}</b> &middot; Conversione: <b>{conv}%</b></p>"
    )


# ---------------------------------------------------------------------------
# Power user provider hook (iniettato da audiobook_app — nessun import circolare)
# ---------------------------------------------------------------------------

_power_users_provider = None  # callable() -> {"rows": [...], ...} | None


def set_power_users_provider(fn):
    global _power_users_provider
    _power_users_provider = fn


def _power_users_block_html():
    """Tabella dei client con molti avvii a voce standard nelle ultime 24h
    (agosto 2026: pochi client = ~40% del volume sintetizzato). '' se il
    provider manca, fallisce o non ha righe. Mai email o altri dati personali:
    solo client_id anonimo, contatori e IP distinti."""
    fn = _power_users_provider
    if not fn:
        return ""
    try:
        d = fn() or {}
    except Exception:
        return ""
    rows = d.get("rows") or []
    if not rows:
        return ""
    lim = int(d.get("quota_limit_chars") or 0)
    hours = int(d.get("window_hours") or 24)
    min_jobs = int(d.get("min_jobs") or 0)
    th = "padding:6px 8px;text-align:left;font-size:12px;color:#555;white-space:nowrap"
    td = "padding:6px 8px;border-bottom:1px solid #eee;font-size:12px;vertical-align:top"
    trs = ""
    for r in rows:
        jobs_txt = str(int(r.get("jobs_24h") or 0))
        if int(r.get("reuse_24h") or 0):
            jobs_txt += f" (riusi {int(r['reuse_24h'])})"
        gate_txt = f"{int(r.get('gate_24h') or 0)} / {int(r.get('block_24h') or 0)}"
        if int(r.get("abuse_24h") or 0):
            gate_txt += f" &middot; abuso {int(r['abuse_24h'])}"
        chars = int(r.get("chars_month") or 0)
        chars_txt = f"{chars:,}"
        if lim:
            chars_txt += f" ({chars * 100 // lim}%)"
        if int(r.get("gated_month") or 0):
            chars_txt += f" &middot; oltre quota: {int(r['gated_month'])}"
        srcs = r.get("sources") or {}
        src_txt = ", ".join(f"{k}:{v}" for k, v in sorted(srcs.items())) or "-"
        langs_txt = ", ".join(str(x) for x in (r.get("langs") or [])) or "-"
        trs += (
            f"<tr><td style='{td};font-family:monospace'>{_esc_html(r.get('client_id', ''), 24)}</td>"
            f"<td style='{td};text-align:center'>{jobs_txt}</td>"
            f"<td style='{td};text-align:center'>{int(r.get('premium_24h') or 0)}</td>"
            f"<td style='{td};text-align:center'>{gate_txt}</td>"
            f"<td style='{td};text-align:center'>{int(r.get('books_month') or 0)}</td>"
            f"<td style='{td};text-align:right;white-space:nowrap'>{chars_txt}</td>"
            f"<td style='{td};text-align:center'>{int(r.get('ips_24h') or 0)}</td>"
            f"<td style='{td}'>{_esc_html(r.get('platform', '') or '-', 20)}</td>"
            f"<td style='{td}'>{_esc_html(langs_txt, 30)}</td>"
            f"<td style='{td}'>{_esc_html(src_txt, 60)}</td></tr>"
        )
    return (
        f"<h3 style='margin:18px 0 6px'>Power user voci standard (ultime {hours}h, &ge; {min_jobs} avvii)</h3>"
        "<table style='width:100%;border-collapse:collapse;background:white;border:1px solid #ddd'>"
        f"<thead><tr style='background:#f0f5fa'><th style='{th}'>Client</th><th style='{th}'>Avvii 24h</th>"
        f"<th style='{th}'>Premium 24h</th><th style='{th}'>Gate / rifiuti 24h</th><th style='{th}'>Libri mese</th>"
        f"<th style='{th}'>Caratteri mese</th><th style='{th}'>IP 24h</th><th style='{th}'>Piattaforma</th>"
        f"<th style='{th}'>Lingue</th><th style='{th}'>Fonti</th></tr></thead>"
        f"<tbody>{trs}</tbody></table>"
        "<p style='color:#999;font-size:11px;margin:4px 0 0'>Avvii = GENERATE + REUSE a voce standard; "
        "gate = job accettati oltre quota con email, rifiuti = 402 senza email; fonti = indizio dal nome file.</p>"
    )


# ---------------------------------------------------------------------------
# Abuse digest provider hook (iniettato da audiobook_app — nessun import circolare)
# ---------------------------------------------------------------------------

_abuse_provider = None  # callable() -> {"rows": [...], "window_hours": int, "kill_enabled": bool} | None


def set_abuse_provider(fn):
    global _abuse_provider
    _abuse_provider = fn


def _digest_provider_data(fn, label):
    """Interroga un provider del digest una sola volta. Fail-open: `None` se
    il provider manca, non ha dati o fallisce (equivale a 'nessuna riga')."""
    if not fn:
        return None
    try:
        return fn() or None
    except Exception as e:      # noqa: BLE001
        print(f"[email] {label} provider fallito: {e}", flush=True)
        return None


def _abuse_provider_data():
    """Interroga il provider abuso una sola volta (vedi `_digest_provider_data`)."""
    return _digest_provider_data(_abuse_provider, "abuse")


def _abuse_block_html(data=None):
    """Sezione «Casi di abuso quota» del digest: gruppi con giudizio, kill o
    rifiuto 403 nella finestra (abuse_watch.digest_data). Solo hash di rete e
    contatori: mai IP, email o titoli nel canale email. '' se il provider
    manca, fallisce o non ha righe. `data`, se fornito, evita di richiamare
    il provider una seconda volta nello stesso invio del digest."""
    d = _abuse_provider_data() if data is None else data
    if not d:
        return ""
    rows = d.get("rows") or []
    if not rows:
        return ""
    hours = int(d.get("window_hours") or 24)
    mode = "kill attiva" if d.get("kill_enabled") else "solo osservazione"
    th = "padding:6px 8px;text-align:left;font-size:12px;color:#555;white-space:nowrap"
    td = "padding:6px 8px;border-bottom:1px solid #eee;font-size:12px;vertical-align:top"
    trs = ""
    for r in rows:
        sig = " ".join(k for k, v in sorted((r.get("signals") or {}).items()) if v) or "-"
        verd = str(r.get("verdict") or "")
        if verd:
            verd += f" ({float(r.get('confidence') or 0):.2f}, {r.get('scope') or '-'})"
        else:
            verd = "-"
        unj = int(r.get("unjudged") or 0)
        if unj:
            verd += f" &middot; non giudicato x{unj}"
        chars = int(r.get("chars_24h") or 0)
        trs += (
            f"<tr><td style='{td};font-family:monospace'>{_esc_html(r.get('group', ''), 40)}</td>"
            f"<td style='{td};text-align:center'>{int(r.get('cids_n') or 0)}</td>"
            f"<td style='{td};text-align:center'>{_esc_html(sig)}</td>"
            f"<td style='{td};text-align:center'>{int(r.get('generate_24h') or 0)} / {chars:,}</td>"
            f"<td style='{td}'>{_esc_html(verd)}</td>"
            f"<td style='{td};text-align:center'>{int(r.get('kills') or 0)}</td>"
            f"<td style='{td};text-align:center'>{int(r.get('blocks') or 0)}</td>"
            f"<td style='{td};color:#666'>{_esc_html(r.get('reason', ''), 160)}</td></tr>"
        )
    return f"""
<h3 style="margin:24px 0 8px;font-size:15px;color:#1a3c5e">Casi di abuso quota ({mode}, ultime {hours}h)</h3>
<table style="width:100%;border-collapse:collapse;background:white;border:1px solid #ddd">
<thead><tr style="background:#f0f5fa">
<th style="{th}">Gruppo</th><th style="{th};text-align:center">cid</th>
<th style="{th};text-align:center">Segnali</th><th style="{th};text-align:center">Avvii / caratteri 24h</th>
<th style="{th}">Verdetto</th><th style="{th};text-align:center">Kill</th>
<th style="{th};text-align:center">Rifiuti</th><th style="{th}">Motivazione</th>
</tr></thead><tbody>{trs}</tbody></table>
<p style="color:#888;font-size:11px;margin:6px 0 0">Solo hash di rete e contatori: nessun IP, email o titolo.
Ripristino di un gruppo: <code>POST /admin/api/abuse/clear/&lt;gruppo&gt;</code> con header X-Admin-Token.</p>"""


# ---------------------------------------------------------------------------
# Quota gratuita condivisa fra cid con gli stessi titoli: provider hook
# (iniettato da audiobook_app — nessun import circolare)
# ---------------------------------------------------------------------------

_quota_links_provider = None  # callable() -> free_quota.linked_digest(...) | None
_QUOTA_LINKS_MAX_CIDS = 12


def set_quota_links_provider(fn):
    global _quota_links_provider
    _quota_links_provider = fn


def _quota_links_provider_data():
    return _digest_provider_data(_quota_links_provider, "quota links")


def _quota_links_block_html(data=None):
    """Sezione «Quota gratuita premium aggirata» del digest: cid collegati
    dagli stessi titoli (`free_quota.linked_digest`). Solo cid anonimi e
    contatori, mai i titoli."""
    d = _quota_links_provider_data() if data is None else data
    if not d or not (d.get("rows") or []):
        return ""
    hours = int(d.get("window_hours") or 24)
    mode = "blocco attivo" if d.get("enforced") else "solo osservazione"
    th = "padding:6px 8px;text-align:left;font-size:12px;color:#555;white-space:nowrap"
    td = "padding:6px 8px;border-bottom:1px solid #eee;font-size:12px;vertical-align:top"
    trs = ""
    for r in d["rows"]:
        cids = list(r.get("cids") or [])
        shown = ", ".join(_esc_html(c, 24) for c in cids[:_QUOTA_LINKS_MAX_CIDS])
        if len(cids) > _QUOTA_LINKS_MAX_CIDS:
            shown += f" e altri {len(cids) - _QUOTA_LINKS_MAX_CIDS}"
        ends = float(r.get("blocked_until") or 0)
        until = time.strftime("%d/%m/%Y", time.localtime(ends)) if ends else "-"
        trs += (
            f"<tr><td style='{td};font-family:monospace'>{shown}</td>"
            f"<td style='{td};text-align:center'>{len(cids)}</td>"
            f"<td style='{td};text-align:center'>{int(r.get('titles') or 0)}</td>"
            f"<td style='{td};text-align:right'>{float(r.get('used_eur') or 0):.2f} &euro;</td>"
            f"<td style='{td};text-align:center'>{int(r.get('denied') or 0)}</td>"
            f"<td style='{td};text-align:center'>{until}</td></tr>"
        )
    return (
        f"<h3 style='margin:24px 0 8px;font-size:15px;color:#1a3c5e'>Quota gratuita premium aggirata "
        f"({mode}, ultime {hours}h)</h3>"
        "<table style='width:100%;border-collapse:collapse;background:white;border:1px solid #ddd'>"
        f"<thead><tr style='background:#f0f5fa'><th style='{th}'>Client collegati</th><th style='{th}'>cid</th>"
        f"<th style='{th}'>Titoli in comune</th><th style='{th}'>Gratis nel mese</th>"
        f"<th style='{th}'>Avvii negati {hours}h</th><th style='{th}'>Bloccati fino al</th></tr></thead><tbody>{trs}</tbody></table>"
        "<p style='color:#888;font-size:11px;margin:6px 0 0'>Cookie diversi che hanno letto gratis gli stessi "
        f"titoli con la stessa voce: condividono la quota di {float(d.get('limit_eur') or 0):.2f} &euro; al mese. "
        "Finita quella, niente letture gratuite premium fino alla data indicata; a pagamento leggono come tutti. "
        "Ripristino: <code>POST /admin/api/quota_links/clear/&lt;cid&gt;</code> con header X-Admin-Token. "
        "Per spegnere: <code>ABM_FREE_QUOTA_TITLE_LINK=off</code>.</p>"
    )


# ---------------------------------------------------------------------------
# Voce campionata digest provider hook (iniettato da audiobook_app — nessun
# import circolare)
# ---------------------------------------------------------------------------

_voice_clone_provider = None  # callable() -> {"rows": [...], "window_hours": int, "active_ready": int} | None


def set_voice_clone_provider(fn):
    global _voice_clone_provider
    _voice_clone_provider = fn


def _voice_clone_provider_data():
    return _digest_provider_data(_voice_clone_provider, "voice clone")


def _voice_clone_block_html(data=None):
    """Sezione «Voci campionate» del digest: contatori per stato nella
    finestra e voci attive. Mai email, codici o token."""
    d = _voice_clone_provider_data() if data is None else data
    if not d or not (d.get("rows") or []):
        return ""
    hours = int(d.get("window_hours") or 24)
    righe = "".join(f"<tr><td>{html.escape(str(r.get('label')))}</td>"
                    f"<td style=\"text-align:right\">{int(r.get('count') or 0)}</td></tr>"
                    for r in d["rows"])
    return (f"<h3>Voci campionate (ultime {hours} h)</h3>"
            f"<table>{righe}</table>"
            f"<p>Voci attive: <strong>{int(d.get('active_ready') or 0)}</strong></p>")


# ---------------------------------------------------------------------------
# Testo fatturato e non letto: provider hook (iniettato da audiobook_app —
# nessun import circolare)
# ---------------------------------------------------------------------------

_text_drop_provider = None  # callable() -> {"rows": [...], "window_hours": int} | None


def set_text_drop_provider(fn):
    global _text_drop_provider
    _text_drop_provider = fn


def _text_drop_provider_data():
    return _digest_provider_data(_text_drop_provider, "text drop")


def _text_drop_block_html(data=None):
    """Sezione «Testo fatturato e non letto» del digest: job PREMIUM il cui
    piano TTS copre meno della soglia dei caratteri quotati (evento
    TEXT_DROP, generation_engine._check_text_coverage). Il job e' andato
    avanti: va controllato a mano. '' se il provider manca, fallisce o non
    ha righe. `data`, se fornito, evita di richiamare il provider."""
    d = _text_drop_provider_data() if data is None else data
    if not d or not (d.get("rows") or []):
        return ""
    hours = int(d.get("window_hours") or 24)
    th = "padding:6px 8px;text-align:left;font-size:12px;color:#555;white-space:nowrap"
    td = "padding:6px 8px;border-bottom:1px solid #eee;font-size:12px;vertical-align:top"
    trs = ""
    for r in d["rows"]:
        opt = " (AI)" if str(r.get("opt", "")) == "1" else ""
        trs += (
            f"<tr><td style='{td};white-space:nowrap'>{_esc_html(r.get('ts', ''), 19)}</td>"
            f"<td style='{td};font-family:monospace'>{_esc_html(r.get('job_id', ''), 40)}</td>"
            f"<td style='{td}'>{_esc_html(r.get('filename', ''), 80)}</td>"
            f"<td style='{td};text-align:right'>{_esc_html(r.get('plan', ''), 12)}</td>"
            f"<td style='{td};text-align:right'>{_esc_html(r.get('billed', ''), 12)}</td>"
            f"<td style='{td};text-align:right'><b>{_esc_html(r.get('pct', ''), 8)}%</b></td>"
            f"<td style='{td}'>{_esc_html(r.get('engine', ''), 16)}{opt}</td></tr>"
        )
    return f"""
<h3 style="margin:24px 0 8px;font-size:15px;color:#b91c1c">Testo fatturato e non letto (ultime {hours}h)</h3>
<table style="width:100%;border-collapse:collapse;background:white;border:1px solid #ddd">
<thead><tr style="background:#fef2f2">
<th style="{th}">Ora</th><th style="{th}">Job</th><th style="{th}">File</th>
<th style="{th};text-align:right">Car. piano</th><th style="{th};text-align:right">Car. fatturati</th>
<th style="{th};text-align:right">%</th><th style="{th}">Motore</th>
</tr></thead><tbody>{trs}</tbody></table>
<p style="color:#888;font-size:11px;margin:6px 0 0">Il job non e' stato fermato. Soglia: ABM_TEXT_COVERAGE_ALERT_PCT.
(AI) = testo ottimizzato: la stima puo' riferirsi al testo prima dell'ottimizzazione.</p>"""


# ---------------------------------------------------------------------------
# Payment email config — imported from payment.py (single source of truth)
# ---------------------------------------------------------------------------

import payment
from payment import VOUCHER_BONUS_PERCENT, VOUCHER_EXPIRY_DAYS


# ---------------------------------------------------------------------------
# Core SMTP functions
# ---------------------------------------------------------------------------

def _smtp_available():
    return bool(SMTP_HOST and SMTP_USER and SMTP_PASS and BASE_URL)


def _sanitize_header(value, max_len=200):
    """Rimuove CR/LF da un valore di header per impedire SMTP header injection.

    Sec: alcuni chiamanti interpolano metadati controllati dall'utente
    (es. titolo EPUB nel Subject). Un newline non escapato consentirebbe di iniettare
    header come Bcc:, From:, ecc. usando il dominio mittente fidato (SPF/DKIM OK)
    per inviare phishing massivo.
    """
    if value is None:
        return ""
    s = str(value)
    # Rimuove ogni CR/LF e tabulazione iniziale (folding indicator)
    s = s.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    # Tronca a una lunghezza ragionevole per evitare header gigante
    return s[:max_len].strip()


def _esc_html(value, max_len=None):
    """HTML-escape di un valore controllato dall'utente prima di interpolarlo nel
    CORPO HTML di un'email. `_sanitize_header` protegge solo gli header (CRLF) e
    NON escapa `<`/`>`: senza questo passaggio un titolo/autore/nome-file come
    `<a href="https://phish">…</a>` o `<img src="http://tracker">` verrebbe iniettato
    raw nella mailbox admin (content-spoofing/phishing, leak IP admin via img remota).
    Escapa `& < > " '`."""
    import html as _html
    if value is None:
        return ""
    s = str(value)
    if max_len is not None:
        s = s[:max_len]
    return _html.escape(s, quote=True)


def _send_email(to_addr, subject, html_body, reply_to=None, from_addr=None,
                from_name=None):
    """Send an HTML email via SMTP. Returns True on success.

    ``reply_to``: indirizzo opzionale per l'header Reply-To.
    ``from_name``: nome visualizzato del mittente (``Nome <indirizzo>``). Non
    tocca l'indirizzo, quindi SPF/DKIM/DMARC restano allineati al nostro
    dominio: e' il modo sicuro per far vedere in mailbox chi ha scritto.
    ``from_addr``: indirizzo opzionale per l'header From (RFC 5322). Il mittente
    di BUSTA (SMTP MAIL FROM) resta sempre ``SMTP_FROM``, unico indirizzo
    autenticato sul relay: cambia solo l'intestazione mostrata dal client di
    posta, e viene aggiunto ``Sender: SMTP_FROM`` come richiede l'RFC quando i
    due differiscono.
    ATTENZIONE: con un From di dominio terzo il messaggio non e' piu' allineato
    a SPF/DKIM del nostro dominio e i domini con DMARC ``p=quarantine/reject``
    finiscono in spam o vengono rifiutati; preferire ``from_name``. Se il relay
    lo rifiuta si ritenta una volta con ``SMTP_FROM``, cosi' l'email non va persa.
    """
    import smtplib
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart
    from email.utils import formataddr

    if not _smtp_available():
        print(f"[email] SMTP not configured, cannot send to {to_addr}", flush=True)
        return False

    # Sec: validazione difensiva degli header (CRLF injection)
    to_addr_clean = _sanitize_header(to_addr, max_len=320)
    subject_clean = _sanitize_header(subject, max_len=200)
    # Validazione di base sull'indirizzo destinatario (i chiamanti già filtrano con regex,
    # ma applichiamo un check di sicurezza centrale).
    if not _EMAIL_RE.match(to_addr_clean):
        print(f"[email] Refused invalid recipient: {to_addr_clean!r}", flush=True)
        return False

    # From personalizzato: stessa validazione stretta del destinatario, altrimenti
    # si ricade sul mittente di default (mai fidarsi del valore che arriva dal client).
    from_header = SMTP_FROM
    if from_addr:
        from_clean = _sanitize_header(from_addr, max_len=320)
        if _EMAIL_RE.match(from_clean):
            from_header = from_clean
        else:
            print(f"[email] Ignored invalid From: {from_clean!r}", flush=True)
    # Il nome visualizzato puo' contenere testo dell'utente: via i CR/LF e poi
    # quoting/encoding RFC a carico di formataddr.
    from_name_clean = _sanitize_header(from_name, max_len=200) if from_name else ""

    def _build(sender_addr):
        msg = MIMEMultipart("alternative")
        msg["From"] = formataddr((from_name_clean, sender_addr)) if from_name_clean else sender_addr
        msg["To"] = to_addr_clean
        msg["Subject"] = subject_clean
        if sender_addr != SMTP_FROM:
            # RFC 5322 §3.6.2: quando From non e' chi trasmette davvero.
            msg["Sender"] = SMTP_FROM
        if reply_to:
            reply_clean = _sanitize_header(reply_to, max_len=320)
            if _EMAIL_RE.match(reply_clean):
                msg["Reply-To"] = reply_clean
            else:
                print(f"[email] Ignored invalid Reply-To: {reply_clean!r}", flush=True)
        # Disable TurboSMTP link/open tracking to avoid redirect issues
        msg["X-TurboSMTP-Tracking"] = "0"
        msg["X-SMTPAPI"] = '{"filters":{"clicktrack":{"settings":{"enable":0}},"opentrack":{"settings":{"enable":0}}}}'
        msg.attach(MIMEText(html_body, "html", "utf-8"))
        return msg

    def _deliver(raw):
        """Apre la connessione, invia e chiude. Solleva l'eccezione al chiamante."""
        # Non usiamo `with smtplib.SMTP(...) as server:` perché `__exit__` chiama
        # QUIT e ne attende la risposta: alcuni relay (TurboSMTP osservato 2026-05)
        # accettano il messaggio ma non rispondono al QUIT, lasciando il thread
        # bloccato senza che il timeout del socket scatti in modo affidabile.
        # Inviamo, poi chiudiamo il socket direttamente saltando QUIT.
        server = None
        try:
            if SMTP_PORT == 465:
                server = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=30)
                server.login(SMTP_USER, SMTP_PASS)
                server.sendmail(SMTP_FROM, to_addr_clean, raw)
            else:
                server = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30)
                server.ehlo()
                if SMTP_PORT != 25:
                    server.starttls()
                    server.ehlo()
                server.login(SMTP_USER, SMTP_PASS)
                server.sendmail(SMTP_FROM, to_addr_clean, raw)
        finally:
            if server is not None:
                try:
                    server.close()
                except Exception:
                    pass

    print(f"[email] Connecting to {SMTP_HOST}:{SMTP_PORT} for {to_addr_clean}...", flush=True)
    t0 = time.time()
    try:
        _deliver(_build(from_header).as_string())
        print(f"[email] Sent to {to_addr_clean} in {time.time()-t0:.1f}s: {subject_clean}", flush=True)
        return True
    except (smtplib.SMTPSenderRefused, smtplib.SMTPDataError,
            smtplib.SMTPRecipientsRefused) as e:
        if from_header == SMTP_FROM:
            print(f"[email] Failed to send to {to_addr_clean} after {time.time()-t0:.1f}s: {type(e).__name__}: {e}", flush=True)
            return False
        # Il relay ha rifiutato il From di terze parti: riprova col mittente di default.
        print(f"[email] Relay refused From {from_header!r} ({type(e).__name__}: {e}); retry with {SMTP_FROM}", flush=True)
        try:
            _deliver(_build(SMTP_FROM).as_string())
            print(f"[email] Sent to {to_addr_clean} in {time.time()-t0:.1f}s (fallback From): {subject_clean}", flush=True)
            return True
        except Exception as e2:
            print(f"[email] Failed to send to {to_addr_clean} after {time.time()-t0:.1f}s: {type(e2).__name__}: {e2}", flush=True)
            return False
    except Exception as e:
        print(f"[email] Failed to send to {to_addr_clean} after {time.time()-t0:.1f}s: {type(e).__name__}: {e}", flush=True)
        return False


# ---------------------------------------------------------------------------
# Richieste di assistenza (form "Contatta supporto" del sito)
# ---------------------------------------------------------------------------

_PLAN_LABELS = {
    "free": "Libro FREE (voci standard)",
    "premium": "Libro PREMIUM (voci PREMIUM / ottimizzazione AI a pagamento)",
}


def send_support_request(user_email, plan, book_title, download_link, message,
                         ui_lang="", ip_hash=""):
    """Inoltra a ``SUPPORT_EMAIL`` una richiesta di assistenza dal sito.

    In mailbox il mittente mostrato e' l'email dell'utente (gia' obbligatoria e
    validata dall'endpoint), messa nel NOME visualizzato: ``utente@x.it (via
    Audiobook Maker) <noreply@audiobook-maker.com>``. L'indirizzo resta il
    nostro, quindi SPF/DKIM/DMARC restano allineati: settembre 2026 queste
    email finivano in spam perche' l'inoltro MX della casella di assistenza
    rompe SPF, e un ``From`` di dominio terzo avrebbe peggiorato la
    classificazione (o fatto rifiutare i mittenti con DMARC ``p=reject``).
    ``Reply-To`` porta la risposta all'utente.
    Ogni valore proveniente dal client viene HTML-escapato: il corpo finisce in
    una mailbox reale e non deve poter iniettare markup.
    Ritorna True se l'email e' stata accettata dal relay.
    """
    plan_label = _PLAN_LABELS.get(plan, plan or "-")
    title_txt = _esc_html(book_title, 300) or "<i>(non indicato)</i>"
    link_raw = (download_link or "").strip()
    if not link_raw:
        link_html = "<i>(non indicato)</i>"
    elif BASE_URL and link_raw.startswith(BASE_URL + "/"):
        # Solo i link del nostro dominio diventano cliccabili: un URL esterno
        # arbitrario resta testo, per non trasformare la mailbox di assistenza
        # in un vettore di phishing a un click.
        link_esc = _esc_html(link_raw, 500)
        link_html = f'<a href="{link_esc}">{link_esc}</a>'
    else:
        link_html = _esc_html(link_raw, 500)
    msg_html = _esc_html(message, 4000).replace(chr(10), "<br>")
    meta_bits = []
    if ui_lang:
        meta_bits.append(f"lingua UI: {_esc_html(ui_lang, 8)}")
    if ip_hash:
        meta_bits.append(f"ip_hash: {_esc_html(ip_hash, 32)}")
    meta = ("<p style='font-size:.85em;color:#888'>" + " &middot; ".join(meta_bits) + "</p>") if meta_bits else ""

    body = (
        f"<p><b>Nuova richiesta di assistenza dal sito.</b></p>"
        f"<p>Email utente: <a href=\"mailto:{_esc_html(user_email, 320)}\">"
        f"{_esc_html(user_email, 320)}</a></p>"
        f"<p>Tipo di libro: {_esc_html(plan_label, 120)}</p>"
        f"<p>Titolo: {title_txt}</p>"
        f"<p>Link di download: {link_html}</p>"
        f"<p>Problema riscontrato:</p>"
        f"<p style='border-left:3px solid #d9a441;padding-left:8px;white-space:pre-wrap'>"
        f"{msg_html or '<i>(vuoto)</i>'}</p>"
        f"{meta}"
    )
    short_title = (book_title or "senza titolo")[:60]
    subject = f"[ABM Support] {plan or '-'} - {short_title}"
    from_label = f"{_sanitize_header(user_email, 320)} (via Audiobook Maker)"
    return _send_email(SUPPORT_EMAIL, subject, body,
                       reply_to=user_email, from_name=from_label)


# ---------------------------------------------------------------------------
# Admin activity digest
# ---------------------------------------------------------------------------

def _admin_notify_generation(job_id, info, voice, filename):
    """Queue a generation event for admin digest. Thread-safe."""
    if not ADMIN_EMAIL:
        return
    from datetime import datetime
    event = {
        "title": getattr(info, "title", "") or filename,
        "author": getattr(info, "author", "") or "\u2014",
        "filename": filename,
        "voice": voice,
        "chapters": len(info.chapters) if hasattr(info, "chapters") else 0,
        "words": getattr(info, "total_words", 0),
        "duration_est": f"{getattr(info, 'estimated_duration_minutes', 0):.0f} min",
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    with _admin_queue_lock:
        _admin_queue.append(event)
    print(f"[admin] Queued notification for '{event['title']}' ({len(_admin_queue)} pending)")
    # Try to send immediately (respects rate limit)
    _try_send_admin_digest()


def _try_send_admin_digest():
    """Send admin digest if rate limit allows. Called from generation and cleanup loop."""
    global _admin_last_sent
    if not ADMIN_EMAIL or not _smtp_available():
        return
    # Calcolato una sola volta per invio: un gruppo solo bloccato (403, mai un
    # job in coda) non deve restare invisibile solo perche' _admin_queue e'
    # vuota (issue #8).
    _abuse_data = _abuse_provider_data()
    _abuse_rows = (_abuse_data or {}).get("rows") or []
    _vc_data = _voice_clone_provider_data()
    _vc_rows = (_vc_data or {}).get("rows") or []
    _drop_data = _text_drop_provider_data()
    _drop_rows = (_drop_data or {}).get("rows") or []
    _ql_data = _quota_links_provider_data()
    _ql_rows = (_ql_data or {}).get("rows") or []
    with _admin_queue_lock:
        if not (_admin_queue or _abuse_rows or _vc_rows or _drop_rows or _ql_rows):
            return
        now = time.time()
        if (now - _admin_last_sent) < ADMIN_DIGEST_INTERVAL_SEC:
            return  # Troppo presto, aspetta il prossimo ciclo
        # Prendi tutti gli eventi in coda e svuota
        events = list(_admin_queue)
        _admin_queue.clear()
        _admin_last_sent = now

    # Build and send digest email
    from datetime import datetime
    count = len(events)
    n_abuse = len(_abuse_rows)
    abuse_tag = f"{n_abuse} cas{'o' if n_abuse == 1 else 'i'} di abuso"
    n_drop = len(_drop_rows)
    drop_tag = f"{n_drop} job con testo non letto"
    n_ql = len(_ql_rows)
    ql_tag = f"{n_ql} cas{'o' if n_ql == 1 else 'i'} di quota premium aggirata"
    tags = [t for t, n in ((abuse_tag, n_abuse), (ql_tag, n_ql), (drop_tag, n_drop)) if n]
    if count == 0:
        # Invio senza libri in coda: l'oggetto dice il motivo reale, non "0
        # nuovi libri" (abuso, testo non letto; nessuno dei due: il tag abuso).
        head = " \u00b7 ".join(tags) or abuse_tag
        subject = f"\u26a0\ufe0f Audiobook Maker: {head}"
        intro = f"Nessuna elaborazione avviata \u2014 {head}"
    else:
        subject = f"\U0001f4da Audiobook Maker: {count} nuov{'o' if count == 1 else 'i'} libr{'o' if count == 1 else 'i'} in elaborazione"
        intro = f"{count} elaborazion{'e' if count == 1 else 'i'} avviat{'a' if count == 1 else 'e'}"
        for tag in tags:
            subject += f" \u00b7 {tag}"
            intro += f" \u00b7 {tag}"

    rows = ""
    for e in events:
        rows += f"""<tr>
<td style="padding:8px 12px;border-bottom:1px solid #eee">{e['timestamp']}</td>
<td style="padding:8px 12px;border-bottom:1px solid #eee"><strong>{_esc_html(e['title'])}</strong><br>
<span style="color:#666;font-size:13px">{_esc_html(e['author'])}</span></td>
<td style="padding:8px 12px;border-bottom:1px solid #eee;font-size:13px">{_esc_html(e['filename'])}</td>
<td style="padding:8px 12px;border-bottom:1px solid #eee;text-align:center">{e['chapters']}</td>
<td style="padding:8px 12px;border-bottom:1px solid #eee;text-align:right">{e['words']:,}</td>
<td style="padding:8px 12px;border-bottom:1px solid #eee;text-align:center">{e['duration_est']}</td>
<td style="padding:8px 12px;border-bottom:1px solid #eee;font-size:12px;color:#888">{_esc_html(e['voice'])}</td>
</tr>"""

    funnel_block = _funnel_block_html()
    power_block = _power_users_block_html()
    abuse_block = _abuse_block_html(_abuse_data or {})
    quota_links_block = _quota_links_block_html(_ql_data or {})
    voice_clone_block = _voice_clone_block_html(_vc_data or {})
    text_drop_block = _text_drop_block_html(_drop_data or {})
    html = _layout.digest_page(
        "\U0001f3a7 Audiobook Maker \u2014 Activity Digest",
        f"{intro} \u2014 {datetime.now().strftime('%d/%m/%Y %H:%M')}",
        f"""<table style="width:100%;border-collapse:collapse;background:white;border:1px solid #ddd;border-top:none">
<thead><tr style="background:#f0f5fa">
<th style="padding:10px 12px;text-align:left;font-size:13px;color:#555">Ora</th>
<th style="padding:10px 12px;text-align:left;font-size:13px;color:#555">Libro</th>
<th style="padding:10px 12px;text-align:left;font-size:13px;color:#555">File</th>
<th style="padding:10px 12px;text-align:center;font-size:13px;color:#555">Cap.</th>
<th style="padding:10px 12px;text-align:right;font-size:13px;color:#555">Parole</th>
<th style="padding:10px 12px;text-align:center;font-size:13px;color:#555">Durata</th>
<th style="padding:10px 12px;text-align:left;font-size:13px;color:#555">Voce</th>
</tr></thead>
<tbody>{rows}</tbody>
</table>
{funnel_block}
{power_block}
{text_drop_block}
{abuse_block}
{quota_links_block}
{voice_clone_block}""",
        ["Questo messaggio è generato automaticamente da Audiobook Maker.\n"
         "Per disattivare, rimuovere la variabile ABM_ADMIN_EMAIL dalla configurazione del server."])

    try:
        _send_email(ADMIN_EMAIL, subject, html)
        print(f"[admin] Digest sent to {ADMIN_EMAIL}: {count} event(s)")
    except Exception as e:
        # Re-queue events so they're not lost
        with _admin_queue_lock:
            _admin_queue.extend(events)
        print(f"[admin] Digest send failed, {count} events re-queued: {e}")


# ---------------------------------------------------------------------------
# Digest quotidiano VoxCPM
# ---------------------------------------------------------------------------

def _try_send_voxcpm_digest():
    """Manda all'admin il riepilogo dei ritentativi VoxCPM di ieri.

    Chiamata a ogni giro del ciclo di pulizia: il giorno da spedire lo decide
    `voxcpm_digest.giorno_arretrato`, che legge un marker su disco. Quindi il
    ritmo non dipende da quando il server e' stato avviato, e un riavvio non
    salta ne' duplica una giornata.

    Un giorno senza job VoxCPM viene marcato come fatto senza spedire nulla:
    una mail che dice «niente da dire» ogni mattina si smette di leggerla, e
    con lei si smette di leggere quelle che qualcosa da dire ce l'hanno.
    """
    if not (VOXCPM_DIGEST and ADMIN_EMAIL and _smtp_available()):
        return
    try:
        import voxcpm_digest
    except ImportError:
        return
    try:
        giorno = voxcpm_digest.giorno_arretrato()
        if not giorno:
            return
        r = voxcpm_digest.riepilogo(giorno)
        if not r["job_totali"]:
            # Marcato comunque: domani si guarda domani, non di nuovo ieri.
            voxcpm_digest.segna_inviato(giorno)
            return
        _send_email(ADMIN_EMAIL, voxcpm_digest.oggetto(r), voxcpm_digest.html(r))
        # Solo dopo l'invio riuscito: se la mail non parte, il giorno resta
        # arretrato e il prossimo giro riprova.
        voxcpm_digest.segna_inviato(giorno)
        print(f"[voxcpm] Digest {giorno} inviato a {ADMIN_EMAIL}: "
              f"{r['necessari']} ritentativi necessari, {r['riusciti']} "
              f"riusciti, {r['falliti']} falliti, {r['non_tentati']} non "
              f"tentati")
    except Exception as e:
        # Il digest non deve mai fermare il ciclo di pulizia che lo chiama.
        print(f"[voxcpm] Digest non inviato (non-fatal): {e}")


# ---------------------------------------------------------------------------
# Payment emails
# ---------------------------------------------------------------------------

# Ricevuta di pagamento, testi per lingua (i18n/receipt_emails.json): testi
# piu' `service_names` = etichette del servizio pagato per `kind`, fissato dalla
# route di creazione dell'ordine in job["pay_receipt_kind"] (vedi
# api_paypal_capture_order); "voice_clone" per il campionamento di una voce.
_RECEIPT_I18N = _i18n.load("receipt_emails")
# Email delle generazioni PREMIUM (sovraccarico, annullata con audio parziale,
# fallita con rimborso): i18n/premium_emails.json, fallback inglese per chiave.
_PREMIUM_I18N = _i18n.load("premium_emails")


def _premium_refund_block(t, amount, voucher_code, email):
    """Blocco di rimborso delle email PREMIUM: box del nuovo buono (pagamento
    PayPal) o riga verde del riaccredito sul buono originale."""
    if voucher_code:
        return _layout.voucher_refund_block(voucher_code, amount, _voucher_expiry(),
                                            t["voucher_use"].format(email=_esc_html(email)), t)
    return _layout.refund_credited(t["refund_credited"].format(amount=amount))
_RECEIPT_SERVICE = {lg: t.get("service_names", {}) for lg, t in _RECEIPT_I18N.items()}


def voucher_mail_sent(code, email, sent):
    """Annota sul buono `code` l'email che ne porta il codice (`notified`,
    colonna "inviata" della console admin) se l'SMTP l'ha accettata: le
    email automatiche contano come il bottone manuale. Ritorna `sent`."""
    if sent and code:
        payment.record_voucher_notification(code, email)
    return sent


def _voucher_expiry():
    """Data di scadenza (gg/mm/aaaa) di un buono emesso adesso."""
    from datetime import datetime, timedelta
    return (datetime.now() + timedelta(days=VOUCHER_EXPIRY_DAYS)).strftime("%d/%m/%Y")


def _send_payment_receipt_email(order_id, email, amount_eur, kind="optimization",
                                lang="en", book_title="", job=None):
    """Ricevuta del pagamento PayPal, nella lingua UI di chi paga (fallback
    inglese). `kind`: servizio pagato (chiavi di `_RECEIPT_SERVICE`). `job`:
    se presente aggiunge il blocco su dove arrivera' il link di download."""
    t = _i18n.pick(_RECEIPT_I18N, lang)
    service = t["service_names"].get(kind) or t["service_names"]["optimization"]
    amount = f"{amount_eur:.2f}"
    subject = t["subject"].format(amount=amount)
    rows = (f"{t['amount']}: <strong>{amount} EUR</strong>"
            f"<br>{t['txid']}: <code>{html.escape(str(order_id))}</code>"
            f"<br>{t['service']}: <strong>{service}</strong>")
    if book_title:
        rows += f"<br>{t['project']}: <strong>{html.escape(book_title)}</strong>"
    refund = t["refund"].format(pct=VOUCHER_BONUS_PERCENT, days=VOUCHER_EXPIRY_DAYS)
    # Blocco consegna: rende esplicito SU QUALE indirizzo arrivera' il link di
    # download. Il job pagato passa in batch implicito sull'email del pagamento
    # (vedi api_paypal_capture -> job["notify_email"]), che puo' essere diversa
    # da quella che l'utente si aspetta di controllare: senza questa riga la
    # notifica finisce su una casella che non guarda ("email mai ricevuta").
    # Destinatario reale della notifica: l'email eventualmente gia' registrata
    # dall'utente ha la precedenza sull'email del pagamento (stessa priorita' di
    # api_paypal_capture / api_register_email).
    delivery_html = ""
    if job is not None:
        dest = (job.get("notify_email") or "").strip() or email
        delivery_html = f"""
  <div style="padding:14px 16px;background:#fff7ed;border-left:4px solid #f97316;border-radius:4px;margin:16px 0">
    <p style="margin:0">&#x1F4E7; {t["delivery"].format(dest=html.escape(dest))}</p>
  </div>"""
    html_body = _layout.layout(f"""  <h2 style="color:#2c3e50">&#x1F4B3; {t["heading"]}</h2>
  <div style="padding:16px;background:#f0f5ff;border-radius:8px;margin:16px 0">
    <p style="margin:0">{rows}</p>
  </div>{delivery_html}
  <p>{t["info"]}</p>
  <p style="font-size:.9em;color:#666">{refund}</p>""", BASE_URL)
    _send_email(email, subject, html_body)


# Email del buono di rimborso, testi per lingua (i18n/voucher_emails.json).
# `{what}` e' l'operazione fallita, presa da `what_names` secondo il `kind` del
# job; `{bonus}` vale "" quando il buono non e' maggiorato (annullamento
# volontario).
_VOUCHER_I18N = _i18n.load("voucher_emails")
_VOUCHER_WHAT = {lg: t.get("what_names", {}) for lg, t in _VOUCHER_I18N.items()}


def _send_voucher_email(code, email, amount_eur, book_title, kind="optimization",
                        lang="en", bonus_applied=True):
    """Email del buono di rimborso dopo un'ottimizzazione o una traduzione
    fallita/annullata. `kind`: "optimization" | "translation"; `lang`: lingua
    UI del job (fallback inglese)."""
    if not (email and _smtp_available()):
        return
    t = _i18n.pick(_VOUCHER_I18N, lang)
    what = t["what_names"].get(kind) or t["what_names"]["optimization"]
    expiry = _voucher_expiry()
    amount = f"{amount_eur:.2f}"
    title = html.escape(book_title or "") or "&mdash;"
    bonus = t["bonus"].format(pct=VOUCHER_BONUS_PERCENT) if bonus_applied else ""
    subject = t["subject"].format(amount=amount)
    failed = t["failed"].format(what=what, title=title, bonus=bonus)
    use = t["use"].format(email=html.escape(email))
    html_body = _layout.layout(f"""  <h2 style="color:#2c3e50">&#x1F381; {t["heading"]}</h2>
  <p>{failed}</p>
  {_layout.voucher_box(code, amount, expiry, code_label=t["code"] + ":", value_label=t["value"], expiry_label=t["expiry"])}
  <p>{use}</p>
  <p style="font-size:.85em;color:#666">{t["note"]}</p>""", BASE_URL)
    voucher_mail_sent(code, email, _send_email(email, subject, html_body))


# ---------------------------------------------------------------------------
# Voce campionata: email transazionali per lingua (spec \u00a78)
# ---------------------------------------------------------------------------

def _i18n_table(table, lang):
    """Testi della lingua con fallback PER CHIAVE su `en` (i18n.pick)."""
    return _i18n.pick(table, lang)


def _vc_t(lang):
    return _i18n_table(_VC_I18N, lang)


def _vc_num(value, kind="float"):
    """Converte un valore numerico per l'interpolazione email. `None` se non
    convertibile: il chiamante deve allora ritornare `False` senza inviare.
    Tiene le coercizioni fuori dal try/except di `_vc_send` (che scatta solo
    dopo il controllo lingua/email), cosi' un `amount_eur=None` o
    `stage=\"x\"` non solleva mai fuori dalle funzioni pubbliche."""
    try:
        return int(value) if kind == "int" else float(value)
    except (TypeError, ValueError):
        return None


def _i18n_send(table, tag, email, lang, subject_key, body_keys, **values):
    """Compone e manda una email dai testi `table` (lingua -> chiave, fallback
    per chiave su en). `body_keys`: chiavi da concatenare, piu' `footer` se
    c'e'. I valori vengono escapati tranne gli URL (chiavi *_url) e l'HTML
    gia' composto da chi chiama (chiavi *_html, che escapa i suoi valori).
    Ritorna False su qualunque errore: chi chiama sta gia' nel flusso."""
    t = _i18n_table(table, lang)
    if not t or not email:
        return False
    safe = {k: (v if k.endswith(("_url", "_html")) else html.escape(str(v))) for k, v in values.items()}
    try:
        subject = t[subject_key].format(**safe)
        body = "".join(t[k].format(**safe) for k in body_keys) + t.get("footer", "")
        return bool(_send_email(email, subject, body))
    except Exception as e:      # noqa: BLE001
        print(f"[email] {tag} {subject_key} non inviata: {type(e).__name__}: {e}", flush=True)
        return False


def _vc_send(email, lang, subject_key, body_keys, **values):
    return _i18n_send(_VC_I18N, "voice clone", email, lang, subject_key, body_keys, **values)


def send_voice_clone_paid(email, lang, *, voice_code, amount_eur, resume_url, manage_url, delete_url):
    amount = _vc_num(amount_eur)
    if amount is None:
        return False
    return _vc_send(email, lang, "paid_subject", ("paid_body",), voice_code=voice_code,
                    amount=f"{amount:.2f}", resume_url=resume_url,
                    manage_url=manage_url, delete_url=delete_url)


def send_voice_clone_confirm(email, lang, *, confirm_code, device_name, identity, hours=24):
    """Il codice arriva al proprietario con quello che chi lo chiede ha
    dichiarato (nome del dispositivo e presentazione), escapato come ogni
    altro valore: e' testo libero di uno sconosciuto."""
    return _vc_send(email, lang, "confirm_subject", ("confirm_body",),
                    confirm_code=confirm_code, device_name=device_name,
                    identity=identity, hours=hours)


def send_voice_clone_device_added(email, lang, *, devices_url, device_name):
    return _vc_send(email, lang, "device_subject", ("device_body",), devices_url=devices_url,
                    device_name=device_name)


def send_voice_clone_ready(email, lang, *, voice_code, manage_url, delete_url, retention_days):
    return _vc_send(email, lang, "ready_subject", ("ready_body",), voice_code=voice_code,
                    manage_url=manage_url, delete_url=delete_url, retention_days=retention_days)


def send_voice_clone_expiring(email, lang, *, days, manage_url):
    return _vc_send(email, lang, "expiring_subject", ("expiring_body",), days=days,
                    manage_url=manage_url)


# ---------------------------------------------------------------------------
# Account: codice di accesso / cancellazione (i18n/account_emails.json)
# ---------------------------------------------------------------------------

_ACCT_I18N = _i18n.load("account_emails")


def _acct_t(lang):
    return _i18n_table(_ACCT_I18N, lang)


def _acct_send(email, lang, subject_key, body_key, **values):
    return _i18n_send(_ACCT_I18N, "account", email, lang, subject_key, (body_key,), **values)


def send_account_code(email, lang, *, code, link_url, purpose, minutes):
    """Codice a 6 cifre + magic link. `purpose`: login | delete."""
    if purpose not in ("login", "delete"):
        return False
    minutes_n = _vc_num(minutes, kind="int")
    if minutes_n is None:
        return False
    return _acct_send(email, lang, f"{purpose}_subject", f"{purpose}_body",
                      code=code, link_url=link_url, minutes=minutes_n)


def send_account_deleted(email, lang):
    return _acct_send(email, lang, "deleted_subject", "deleted_body")


ARCHIVE_MAIL_MAX_BOOKS = 30


def _archive_books_html(lang, books):
    """Elenco `<ul>` dei libri `(titolo, dimensione)` di un avviso di archivio,
    titoli escapati, al piu' ARCHIVE_MAIL_MAX_BOOKS righe e poi "…e altri n"."""
    rows = "".join(f"<li>{_esc_html(title)} ({_esc_html(size)})</li>"
                   for title, size in books[:ARCHIVE_MAIL_MAX_BOOKS])
    more = len(books) - ARCHIVE_MAIL_MAX_BOOKS
    more_text = _acct_t(lang).get("archive_books_more", "") if more > 0 else ""
    tail = f"<p>{more_text.format(n=more)}</p>" if more_text else ""
    return f"<ul>{rows}</ul>{tail}"


def _archive_notice(email, lang, prefix, *, books, deadline, quota, used, manage_url):
    try:
        books_html = _archive_books_html(lang, books)
    except Exception as e:      # noqa: BLE001  (elenco o testo "altri n" malformati: mai un'eccezione al chiamante)
        print(f"[email] account {prefix}_subject non inviata: elenco libri non composto: "
              f"{type(e).__name__}: {e}", flush=True)
        return False
    return _acct_send(email, lang, f"{prefix}_subject", f"{prefix}_body",
                      books_html=books_html, deadline=deadline,
                      quota=quota, used=used, manage_url=manage_url)


def send_archive_over(email, lang, *, books, deadline, quota, used, manage_url, off=False):
    """Avviso di inizio tolleranza: l'archivio supera la quota e dopo `deadline`
    (YYYY-MM-DD, UTC) si tolgono i libri piu' vecchi elencati in `books`.
    `off=True` quando la quota e' 0 (nessun piano e gratuito spento)."""
    return _archive_notice(email, lang, "archive_off" if off else "archive_over", books=books,
                           deadline=deadline, quota=quota, used=used, manage_url=manage_url)


def send_archive_remind(email, lang, *, books, deadline, quota, used, manage_url):
    """Promemoria pochi giorni prima di `deadline`."""
    return _archive_notice(email, lang, "archive_remind", books=books, deadline=deadline,
                           quota=quota, used=used, manage_url=manage_url)


def _sub_voucher_box(lang, code, amount, until):
    """Box del codice del buono dell'abbonamento (etichette del box dei buoni di
    rimborso) e dove ritrovarlo nell'Area personale; vuoto senza codice."""
    if not code:
        return ""
    v = _i18n.pick(_VOUCHER_I18N, lang)
    where = _acct_t(lang)["subscription_voucher_where"].format(
        voucher_url=f"{BASE_URL}/account#abbonamento")
    return (_layout.voucher_box(html.escape(code), html.escape(amount), html.escape(until),
                                code_label=v["code"] + ":", value_label=v["value"],
                                expiry_label=v["expiry"])
            + f"<p>{where}</p>")


def _sub_voucher_send(email, lang, kind, *, code, amount, **values):
    """Email di un buono dell'abbonamento: il corpo con il box del codice
    (`code`, `amount` gia' formattato) e poi «il buono comprende solo …» con
    `model`, l'etichetta del modello delle voci che copre."""
    box = _sub_voucher_box(lang, code, amount, values["voucher_until"])
    return _i18n_send(_ACCT_I18N, "account", email, lang, f"subscription_{kind}_subject",
                      (f"subscription_{kind}_body", "subscription_voucher_scope"),
                      voucher_html=box, **values)


def send_subscription_active(email, lang, *, space, voucher, voucher_until, renews_at, model, code=""):
    """Abbonamento attivo (primo pagamento confermato). Valori gia' formattati:
    `space` ("5 GB"), `voucher` (importo), date YYYY-MM-DD in UTC."""
    return _sub_voucher_send(email, lang, "active", code=code, amount=voucher, space=space,
                             voucher=voucher, voucher_until=voucher_until, renews_at=renews_at,
                             model=model, manage_url=f"{BASE_URL}/account")


def send_subscription_voucher(email, lang, *, space, voucher, voucher_until, model, code=""):
    """Buono di un nuovo periodo pagato (rinnovi e passaggi di piano; il primo
    sta nell'email di attivazione)."""
    return _sub_voucher_send(email, lang, "voucher", code=code, amount=voucher, space=space,
                             voucher=voucher, voucher_until=voucher_until, model=model,
                             manage_url=f"{BASE_URL}/account")


def send_subscription_reminder(email, lang, *, remaining, voucher_until, model, code=""):
    """Promemoria pochi giorni prima della scadenza del buono non speso."""
    return _sub_voucher_send(email, lang, "reminder", code=code, amount=remaining,
                             remaining=remaining, voucher_until=voucher_until, model=model,
                             manage_url=f"{BASE_URL}/")


def send_subscription_space(email, lang, *, used, space, pct, free_plan=False, offer=None, model=""):
    """Libreria quasi piena, per un abbonato o (`free_plan`) per il piano
    gratuito: cosa succede quando lo spazio finisce, poi con `offer`
    ({plan_space, price, voucher}) la proposta di passare al piano piu' grande o
    di abbonarsi, l'alternativa di liberare spazio e «il buono comprende solo …»
    con `model`; senza, solo l'invito a liberare spazio."""
    body = "subscription_space_body_free_plan" if free_plan else "subscription_space_body"
    values = {"used": used, "space": space, "pct": pct, "manage_url": f"{BASE_URL}/account"}
    if not offer:
        return _i18n_send(_ACCT_I18N, "account", email, lang, "subscription_space_subject",
                          (body, "subscription_space_cleanup"), **values)
    proposal = "subscription_space_subscribe" if free_plan else "subscription_space_upgrade"
    return _i18n_send(_ACCT_I18N, "account", email, lang, "subscription_space_subject",
                      (body, proposal, "subscription_voucher_scope"),
                      **values, **offer, model=model, offer_url=f"{BASE_URL}/account#abbonamento")


def send_subscription_cancelled(email, lang, *, space, ends_at, days):
    """Conferma della disdetta: attivo fino a `ends_at`, poi tolleranza di `days`
    giorni sull'eccedenza."""
    return _acct_send(email, lang, "subscription_cancelled_subject", "subscription_cancelled_body",
                      space=space, ends_at=ends_at, days=days, manage_url=f"{BASE_URL}/account")


def send_voice_clone_reminder(email, lang, *, resume_url, stage):
    stage_n = _vc_num(stage, kind="int")
    if stage_n is None:
        return False
    key = "reminder_body_2" if stage_n >= 2 else "reminder_body_1"
    return _vc_send(email, lang, "reminder_subject", (key,), resume_url=resume_url)


def send_voice_clone_refunded(email, lang, *, amount_eur, method, reason, voucher_code=None,
                              voucher_amount=None, expiry_days=None):
    if method not in ("paypal", "voucher"):
        return False
    amount = _vc_num(amount_eur)
    if amount is None:
        return False
    t = _vc_t(lang)
    reason_text = t.get("refund_reason_" + reason) or t.get("refund_reason_user_rejected") or ""
    if method == "paypal":
        if not voucher_code:
            return False
        v_amount = _vc_num(voucher_amount if voucher_amount is not None else amount)
        if v_amount is None:
            return False
        return voucher_mail_sent(voucher_code, email, _vc_send(
            email, lang, "refund_subject", ("refund_body_paypal",), reason=reason_text,
            voucher_code=voucher_code,
            voucher_amount=f"{v_amount:.2f}",
            expiry_days=expiry_days if expiry_days is not None else VOUCHER_EXPIRY_DAYS,
            amount=f"{amount:.2f}"))
    return _vc_send(email, lang, "refund_subject", ("refund_body_voucher",), reason=reason_text,
                    amount=f"{amount:.2f}")


# Servizi di un voucher ristretto (payment.VOUCHER_SERVICES) come li vede
# l'utente: i modelli TTS con le etichette del selettore modello della SPA.
_VOUCHER_SERVICE_LABELS = {
    "llm": "AI text optimisation",
    "translate": "AI book translation",
    "voxcpm": "PREMIUM voices, ABM TTS model",
    "pocket": "PREMIUM voices, ABM TTS (batch) model",
    "flash31": "PREMIUM voices, Gemini 3.1 TTS model",
    "flash38": "PREMIUM voices, Gemini 3.8 TTS [PREMIUM+] model",
    "speechify": "PREMIUM voices, Speechify.AI Simba 3.5 model",
    "fish": "PREMIUM voices, ABM TTS (studio) [PREMIUM+] model",
    "voice_clone": "Voice cloning (your own sampled voice)",
}
_VOUCHER_TTS_SERVICES = ("voxcpm", "pocket", "flash31", "flash38", "speechify", "fish")


def _voucher_services_html(services):
    """Frase + elenco dei servizi coperti. None = voucher valido per tutto."""
    if services is None:
        return ("  <p>You can use it for any premium service on audiobook-maker.com"
                " (premium voices, AI text optimisation or AI translations).</p>")
    items = "".join(f"<li>{_esc_html(_VOUCHER_SERVICE_LABELS.get(s, s))}</li>"
                    for s in services)
    note = ""
    if "llm" not in services and any(s in _VOUCHER_TTS_SERVICES for s in services):
        note = ("  <p style=\"font-size:.9em;color:#555\">When you use it for one of these"
                " voices, it also covers the AI text optimisation of the same book.</p>\n")
    return (f"  <p>It is valid for the following premium services on audiobook-maker.com:</p>\n"
            f"  <ul>{items}</ul>\n{note}")


def _send_voucher_notification_email(code, email, amount_eur, valid_days, created_at,
                                      services=None):
    """Notifica al destinatario un voucher creato dall'admin.

    Testo sempre in inglese (destinatari internazionali). Include codice,
    valore, servizi coperti, giorni di validita' e data di generazione.
    Ritorna True su invio ok.

    created_at: epoch seconds della creazione voucher.
    valid_days: numero di giorni di validita' dalla data di generazione.
    services: elenco del voucher (campo "services"); None = tutti i servizi.
    """
    if not (email and _smtp_available()):
        return False
    from datetime import datetime
    try:
        gen_date = datetime.fromtimestamp(float(created_at)).strftime("%d %B %Y")
    except (TypeError, ValueError, OSError):
        gen_date = datetime.now().strftime("%d %B %Y")
    try:
        days_int = int(valid_days)
    except (TypeError, ValueError):
        days_int = VOUCHER_EXPIRY_DAYS
    code_safe = _sanitize_header(code, max_len=64)
    subject = f"Your Audiobook Maker voucher — EUR {amount_eur:.2f}"
    html_body = _layout.layout(f"""  <h2 style="color:#2c3e50">&#x1F381; Your voucher</h2>
  <p>Here is your voucher worth <strong>EUR {amount_eur:.2f}</strong>:</p>
  {_layout.voucher_box(code_safe, f"{amount_eur:.2f}", value_label="Value")}
{_voucher_services_html(services)}
  <p>Please use it within <strong>{days_int} days</strong> from <strong>{gen_date}</strong>.</p>
  <p>How to use it, step by step: <a href="{BASE_URL}/guide/vouchers/">vouchers guide</a>.</p>
  <p>Thank you for your support!</p>""", BASE_URL, extra_style=";color:#333")
    return _send_email(email, subject, html_body)


def _send_gemini_overload_email(email, amount_eur, book_title, voucher_code=None,
                                 retry_after_sec=0, lang="it"):
    """Notifica all'utente che il job non e' stato avviato perche' il motore
    voci PREMIUM e' temporaneamente sovraccarico. Include il rimborso integrale.

    voucher_code valorizzato => pagamento PayPal, e' stato emesso un voucher.
    voucher_code None => pagamento via voucher, importo ri-accreditato.
    `lang`: lingua UI del job (fallback inglese per chiave).
    """
    if not (email and _smtp_available()):
        return
    t = _i18n.pick(_PREMIUM_I18N, lang)
    title_safe = _esc_html(_sanitize_header(book_title or t["default_title"], max_len=120))
    amount = f"{amount_eur:.2f}"
    subject = t["overload_subject"].format(amount=amount)
    refund_block = _premium_refund_block(t, amount, voucher_code, email)
    retry_hint = ""
    if retry_after_sec and retry_after_sec > 0:
        hours = max(1, retry_after_sec // 3600)
        retry_hint = "<p>" + (t["overload_retry_1"] if hours == 1
                              else t["overload_retry_n"].format(hours=hours)) + "</p>"
    html_body = _layout.layout(f"""  <h2 style="color:#c0392b">{t["overload_heading"]}</h2>
  <p>{t["hello"]}</p>
  <p>{t["overload_intro"].format(title=title_safe)}</p>
  <p>{t["overload_reason"]}</p>
  <p>{t["overload_refund"]}</p>
  {refund_block}
  {retry_hint}
  <p>{t["apology"]}</p>""", BASE_URL)
    voucher_mail_sent(voucher_code, email, _send_email(email, subject, html_body))


def _admin_notify_gemini_failure(job_id, kind, amount_eur, email, book_title,
                                  audit_outcome, reason_detail="",
                                  voucher_code=None, chars_total=None,
                                  chunks_total=None, chunks_failed=None,
                                  forensic_until=None, work_dir_path="",
                                  engine_label="Gemini TTS"):
    """Notifica IMMEDIATA all'admin di un fallimento job PREMIUM che ha
    comportato rimborso (o di un blocco preventivo). Il nome storico resta;
    `engine_label` e' il motore del job nel titolo (tts_engines.admin_label).

    kind:    "quota" | "budget" | "quality" | "preflight" | "generic"
    audit_outcome: stringa di outcome dell'audit (es. "failed_quota_refunded").

    Throttle: 1 invio max ogni 60 sec per stesso job_id+kind, per evitare flood
    in caso di crash a ripetizione su stesso job.
    """
    if not ADMIN_EMAIL or not _smtp_available():
        return
    # Throttle per job+kind
    key = f"{job_id}::{kind}"
    with _admin_failure_lock:
        if not _throttle_ok(_admin_failure_last, key, 60.0):
            print(f"[admin] Failure alert throttled for {key}")
            return

    kind_label = {
        "quota":     "QUOTA esaurita",
        "budget":    "BUDGET superato",
        "quality":   "QUALITA' insufficiente (chunk silenziati)",
        "preflight": "BLOCCO PREVENTIVO RPD",
        "generic":   "ERRORE generico",
    }.get(kind, kind.upper())

    color = {
        "quota":     "#c0392b",
        "budget":    "#c0392b",
        "quality":   "#d97706",
        "preflight": "#2563eb",
        "generic":   "#7c2d12",
    }.get(kind, "#444")

    refund_line = ""
    if amount_eur and amount_eur > 0:
        if voucher_code:
            refund_line = _layout.row("Rimborso", f"{amount_eur:.2f} EUR — voucher PayPal "
                                                  f"<code>{voucher_code}</code>")
        else:
            refund_line = _layout.row("Rimborso", f"{amount_eur:.2f} EUR — riaccredito voucher originale")

    plan_line = ""
    if chunks_total is not None:
        if chunks_failed is not None:
            plan_line = _layout.row("Chunk", f"{chunks_failed}/{chunks_total} falliti")
        else:
            plan_line = _layout.row("Chunk previsti", f"{chunks_total}")
    chars_line = ""
    if chars_total is not None:
        chars_line = _layout.row("Caratteri", f"{chars_total:,}")

    # Sec: questi valori sono controllati dall'utente (titolo/metadata libro, email,
    # dettaglio errore) e finiscono nel corpo HTML dell'email admin → HTML-escape,
    # non solo _sanitize_header (che copre i soli header CRLF).
    title_safe = _esc_html(_sanitize_header(book_title or "(senza titolo)", max_len=120))
    email_safe = _esc_html(_sanitize_header(email or "(sconosciuta)", max_len=200))
    reason_safe = _esc_html(_sanitize_header(reason_detail or "", max_len=300))
    engine_label = _sanitize_header(engine_label or "TTS", max_len=40)
    subject = (f"[ABM-ADMIN] {engine_label} — {kind_label} "
               f"— job {job_id[:8]}")

    # Forensic retention block: dir preservata + link download ZIP
    forensic_block = ""
    if forensic_until and BASE_URL:
        import urllib.parse as _urlparse
        from datetime import datetime as _dt
        try:
            until_iso = _dt.fromtimestamp(float(forensic_until)).strftime("%Y-%m-%d %H:%M")
        except (TypeError, ValueError):
            until_iso = "?"
        forensic_url = (BASE_URL.rstrip("/")
                        + f"/admin/job/{_urlparse.quote(job_id, safe='')}/forensic.zip")
        wd_safe = _sanitize_header(work_dir_path or "", max_len=300)
        forensic_block = f"""
  <div style="margin-top:16px;padding:14px;background:#f1f5f9;border:1px solid #cbd5e1;border-radius:6px">
    <div style="font-weight:600;color:#0f172a;margin-bottom:8px">Analisi forense</div>
    <div style="font-size:13px;color:#334155;margin-bottom:8px">
      Cartella di lavoro preservata per <strong>analisi post-mortem</strong> fino al <strong>{until_iso}</strong>.
      Dopo tale data il cleanup automatico la rimuoverà.
    </div>
    <div style="font-size:12px;color:#475569;margin-bottom:10px;font-family:monospace;word-break:break-all">
      {wd_safe or '(path non disponibile)'}
    </div>
    <a href="{forensic_url}" style="display:inline-block;padding:9px 14px;background:#2563eb;color:#fff;border-radius:5px;text-decoration:none;font-weight:600;font-size:13px">Scarica ZIP forense</a>
    <div style="margin-top:8px;font-size:11px;color:#64748b">
      Richiede login admin (cookie su /admin/audit-premium). Se ricevi 401, fai login e ritorna a questo link.
    </div>
  </div>"""
    rows = "".join([
        _layout.row("Outcome audit", f"<code>{audit_outcome}</code>", width="40%"),
        _layout.row("Utente", email_safe),
        _layout.row("Libro", title_safe),
        plan_line, chars_line, refund_line,
        _layout.row("Dettaglio", reason_safe or "—", last=True, mono=True),
    ])
    html_body = _layout.admin_alert(
        f"{_esc_html(engine_label)} — {kind_label}", color,
        subtitle_html=(f'Job <code style="background:rgba(255,255,255,.18);padding:2px 6px;'
                       f'border-radius:3px">{job_id}</code>'),
        rows_html=rows, after_html=forensic_block,
        note_html=("Alert generato automaticamente. Per disattivare rimuovere <code>ABM_ADMIN_EMAIL</code>. "
                   f"Console eventi: <code>{BASE_URL}/admin/#tab-gemini</code>"))
    try:
        _send_email(ADMIN_EMAIL, subject, html_body)
        print(f"[admin] Failure alert sent for {key} ({kind_label})")
    except Exception as e:
        print(f"[admin] Failed to send failure alert for {key}: {e}")


def admin_notify_margin_anomaly(job_id, kind, provider, book_title="",
                                revenue_eur=0.0, cost_est_eur=0.0,
                                cost_actual_eur=0.0, list_actual_eur=0.0,
                                threshold_eur=0.0, margin_expected_eur=0.0,
                                margin_actual_eur=0.0, chars_total=None,
                                outcome="", detail=""):
    """Notifica A POSTERIORI all'admin su anomalia di margine di un job PREMIUM.

    Non blocca e non influenza nulla: il job e' gia' terminato quando questa
    parte. E' un rilevatore contabile, non una barriera.

    kind:
      "free_over_threshold" -> URGENTE. Un job servito GRATIS (sotto la soglia
          di gratuita') e' costato piu' della soglia stessa: la decisione di non
          far pagare si e' rivelata sbagliata a consuntivo. E' la firma
          dell'incidente Q9lQN3RrapCvGLSonVnzmA (quotato 0,35 EUR, costo reale
          a doppia cifra).
      "margin_drop" -> il margine reale e' sceso a meno della meta' di quello
          atteso ex-ante. Segnala deriva del modello di stima costo.

    Throttle: 1 invio ogni 60s per job_id+kind (riusa il lock delle failure).
    """
    if not ADMIN_EMAIL or not _smtp_available():
        return
    key = f"{job_id}::margin::{kind}"
    with _admin_failure_lock:
        if not _throttle_ok(_admin_failure_last, key, 60.0):
            print(f"[admin] Margin alert throttled for {key}")
            return

    urgent = (kind == "free_over_threshold")
    if urgent:
        kind_label = "URGENTE — job GRATIS sopra la soglia di costo"
        color = "#b91c1c"
        lead = (f"Il job e' stato servito <strong>gratuitamente</strong> perche' "
                f"quotato sotto la soglia di {threshold_eur:.2f} EUR, ma a "
                f"consuntivo ne e' costati di piu'. Verificare che la stima "
                f"ex-ante non sia stata falsata.")
    else:
        kind_label = "Margine sotto le attese"
        color = "#d97706"
        lead = ("Il margine reale del job e' sceso sensibilmente sotto quello "
                "atteso al momento della quotazione. Nessun impatto sul "
                "cliente: segnala deriva del modello di stima del costo.")

    title_safe = _esc_html(_sanitize_header(book_title or "(senza titolo)", max_len=120))
    prov_safe = _esc_html(_sanitize_header(provider or "", max_len=40))
    detail_safe = _esc_html(_sanitize_header(detail or "", max_len=300))
    outcome_safe = _esc_html(_sanitize_header(outcome or "", max_len=60))
    subject = _sanitize_header(
        f"[ABM-ADMIN] {'URGENTE ' if urgent else ''}Margine {prov_safe} — "
        f"job {job_id[:8]}", max_len=180)

    chars_line = _layout.row("Caratteri", f"{chars_total:,}") if chars_total is not None else ""
    thr_line = _layout.row("Soglia gratuità", f"{threshold_eur:.2f} EUR") if urgent else ""

    rows = "".join([
        _layout.row("Libro", title_safe, width="46%"),
        _layout.row("Incassato", f"{revenue_eur:.2f} EUR"),
        thr_line,
        _layout.row("Costo provider stimato", f"{cost_est_eur:.4f} EUR"),
        _layout.row("Costo provider reale", f"<strong>{cost_actual_eur:.4f} EUR</strong>"),
        _layout.row("Listino sui consumi reali", f"{list_actual_eur:.2f} EUR"),
        _layout.row("Margine atteso", f"{margin_expected_eur:.4f} EUR"),
        _layout.row("Margine reale", f"<strong>{margin_actual_eur:.4f} EUR</strong>"),
        chars_line,
        _layout.row("Outcome audit", f"<code>{outcome_safe or '-'}</code>"),
        _layout.row("Dettaglio", detail_safe or "-", last=True, mono=True),
    ])
    html_body = _layout.admin_alert(
        kind_label, color,
        subtitle_html=(f'Job <code style="background:rgba(255,255,255,.18);padding:2px 6px;'
                       f'border-radius:3px">{job_id}</code> &middot; {prov_safe}'),
        lead_html=lead, rows_html=rows,
        note_html=("Alert automatico a consuntivo. Disattivabile con <code>ABM_MARGIN_ALERT=0</code>. "
                   f"Audit: <code>{BASE_URL}/admin/audit-premium</code>"))
    try:
        _send_email(ADMIN_EMAIL, subject, html_body)
        print(f"[admin] Margin alert sent for {key} ({kind})")
    except Exception as e:
        print(f"[admin] Failed to send margin alert for {key}: {e}")


_TTS_BACKEND_LABELS = {
    "cloudflare": "Cloudflare",
    "openrouter": "OpenRouter",
    "vertex": "Vertex",
    "apikey": "Gemini API",
}


def _tts_backend_label(backend, default):
    """Nome leggibile di un backend TTS per le email admin.

    Le email di switch e rientro nominavano sempre Cloudflare e Vertex anche
    per flash38, che va da OpenRouter a Gemini API (job 8db7VnSUuZTMnsMJPm_Byg,
    15/10/2026): chi legge di notte deve sapere quale credito controllare.
    """
    return _TTS_BACKEND_LABELS.get(str(backend or "").lower(), default)


def admin_notify_tts_backend_switch(model_key, reason, detail, job_id,
                                    credit_left_usd=None,
                                    probe_first_sec=None,
                                    primary="cloudflare", fallback="vertex",
                                    substitute=None):
    """Notifica IMMEDIATA all'admin: il backend TTS e' passato al ripiego.

    `primary` e' il backend caduto (Cloudflare, OpenRouter, Gemini API o
    Vertex), `fallback` quello su cui si prosegue. `substitute` e' il nome
    del modello che prende il posto di questo quando nessun suo backend
    risponde piu': allora `fallback` e' il backend del sostituto.

    Non passa dal digest di fine giornata: il margine in failover (Vertex)
    e' quasi nullo rispetto a quello su Cloudflare, quindi ogni ora di
    ritardo nell'avviso costa margine su ogni job servito nel frattempo.

    Sec: `detail` arriva da `gemini_tts` (tipicamente un messaggio d'errore
    HTTP del provider) e viene solo HTML-escapato qui, mai interpretato.
    Il chiamante (gemini_tts/tts_backend_state) e' responsabile di non
    includervi mai token/credenziali: questa funzione si limita a stamparlo.

    Un guasto SMTP non deve propagare: il failover e' gia' avvenuto e il
    job sta proseguendo su Vertex, l'email e' un di piu'.
    """
    if not ADMIN_EMAIL or not _smtp_available():
        return

    reason_label = {
        "cf_backend_down": "backend Cloudflare fuori uso",
        "cf_consecutive_failures": "fallimenti consecutivi oltre soglia",
        "or_backend_down": "backend OpenRouter fuori uso",
        "or_consecutive_failures": "fallimenti consecutivi OpenRouter oltre soglia",
        "ak_backend_down": "Gemini API fuori uso",
        "ak_consecutive_failures": "fallimenti consecutivi Gemini API oltre soglia",
        "vx_backend_down": "Vertex fuori uso",
        "vx_consecutive_failures": "fallimenti consecutivi Vertex oltre soglia",
    }.get(reason, reason)

    model_safe = _esc_html(_sanitize_header(model_key or "", max_len=80))
    reason_label_safe = _esc_html(_sanitize_header(reason_label, max_len=120))
    detail_safe = _esc_html(_sanitize_header(detail or "", max_len=300))
    job_safe = _esc_html(_sanitize_header(job_id or "", max_len=120))
    p_name = _tts_backend_label(primary, "Cloudflare")
    f_name = _tts_backend_label(fallback, "Vertex")
    if substitute:
        f_name = f"{_esc_html(_sanitize_header(substitute, max_len=60))} su {f_name}"
    subject = _sanitize_header(
        f"[ABM-ADMIN] TTS {model_key}: switch automatico a {f_name} "
        f"({reason_label})", max_len=200)

    # In USD: e' la valuta in cui Cloudflare denomina il credito AI
    # Gateway, quindi la cifra qui e quella sulla dashboard del fornitore si
    # confrontano a occhio. Un importo in euro costringerebbe chi legge di
    # notte a rifare il cambio a mente prima di decidere se ricaricare.
    # Solo per Cloudflare: e' l'unico backend con un ledger locale del credito.
    # Su un trip OpenRouter il residuo Cloudflare non c'entra con la causa.
    is_cf = p_name == "Cloudflare"
    is_google = str(primary or "").lower() in ("apikey", "vertex")
    credit_row = ""
    if credit_left_usd is not None and is_cf:
        credit_row = _layout.kv("Credito residuo (stima)", f"{credit_left_usd:.2f} USD")
    if is_cf:
        credit_hint = ("ricarica e riallinea <code>ABM_CF_CREDIT_BALANCE_USD</code>, "
                       "oppure riattiva subito Cloudflare")
    elif is_google:
        dove = ("fatturazione, quote e permessi del progetto Google Cloud"
                if p_name == "Vertex" else
                "credito, tetto di spesa e chiave in AI Studio")
        credit_hint = f"controlla {dove}, poi riattiva {p_name}"
    else:
        credit_hint = (f"ricarica dalla dashboard di {p_name}, oppure riattiva "
                       f"subito {p_name}")
    # Un trip per fallimenti consecutivi il cui ultimo errore e' un 429 non e'
    # mai credito: il credito rifiutato arriva come 402 e fa scattare
    # `*_backend_down`. Il 11/11/2026 l'email suggeriva il credito con oltre
    # 30 € di saldo OpenRouter. "rate limit" e' il testo che gemini_transport
    # mette su ogni TransportError di kind `rate_limited` (Cloudflare e
    # OpenRouter), e `detail` lo riporta dopo "ultimo:"; l'API Gemini dice
    # RESOURCE_EXHAUSTED (il suo credito esaurito e' `ak_backend_down`).
    rate_limited = (str(reason or "").endswith("_consecutive_failures")
                    and any(m in str(detail or "").lower()
                            for m in ("rate limit", "resource_exhausted")))

    # `probe_first_sec` assente significa "nessuna sonda armata": rientro
    # automatico spento per configurazione, oppure causa di trip non
    # sondabile (lo stato illeggibile del fail-safe non si riarma mai da
    # solo). In quel caso l'unica via di rientro resta la console, e l'email
    # non deve promettere un appuntamento che nessuno ha fissato.
    probe_label = _fmt_durata_it(probe_first_sec) if probe_first_sec else ""
    if rate_limited:
        cause_par = (
            "<p><strong>Non e' il credito.</strong> L'ultimo errore e' un 429: "
            f"limite di frequenza del provider dietro {p_name}, che dura oltre "
            "le pause gia' fatte. Non serve ricaricare; riattivare a mano "
            f"{p_name} mentre il limite dura farebbe solo riscattare il "
            "breaker.</p>")
    else:
        cause_par = (
            "<p>Se la causa e' il credito esaurito la sonda non basta: "
            f"{credit_hint} dal pannello "
            "<em>Backend TTS</em> della console admin senza aspettare il "
            "prossimo appuntamento.</p>")
    if probe_label:
        probe_row = _layout.kv("Prima sonda di rientro", f"fra {_esc_html(probe_label)}")
        probe_par = (
            "<p><strong>Il rientro si tenta da solo.</strong> Una sonda in "
            "background - poche parole di sintesi, nessun utente collegato - "
            f"riprova {p_name} fra {_esc_html(probe_label)}, poi a "
            "intervalli doppi a ogni fallimento fino a un tetto; al primo "
            f"esito buono il modello torna su {p_name} e ricevi una seconda "
            "email. Nessun job viene mai usato per provare: un audiolibro "
            "rimandato su un backend ancora guasto costerebbe l'intera "
            "generazione, la sonda costa una richiesta rifiutata.</p>"
            + cause_par)
    else:
        probe_row = ""
        di_norma = "" if rate_limited else f" (di norma: ricaricare il credito {p_name})"
        probe_par = (
            "<p><strong>Il rientro e' manuale.</strong> Per questo trip non "
            f"e' stata armata alcuna sonda: risolta la causa{di_norma}, "
            f"riattiva {p_name} dal pannello <em>Backend TTS</em> della "
            "console admin.</p>"
            + (cause_par if rate_limited else ""))

    if substitute:
        urgency = (f"nessun backend serve piu' <strong>{model_safe}</strong>: chi ha "
                   f"scelto quel modello riceve {f_name}, stessa voce ma timbro "
                   "diverso, allo stesso prezzo. Al primo backend che risponde il "
                   "modello rientra da solo.")
    elif is_google:
        # Stesso listino e stessa IVA sui due canali Google: non e' margine.
        urgency = (f"su {f_name} modello e costo sono gli stessi. Se cade anche "
                   "questo, il modello viene sostituito da quello precedente "
                   "finche' uno dei due non risponde.")
    else:
        urgency = (f"su {f_name} il costo per job e' piu' alto e il margine "
                   f"scende rispetto a {p_name}. Il servizio continua a "
                   "funzionare, ma ogni ora in questo stato e' margine perso "
                   "su ogni job servito.")

    audible = " ma con un timbro diverso" if substitute else " e senza differenza udibile"
    html_body = _layout.admin_panel(f"TTS: passaggio automatico a {f_name}", "#c0392b", f"""        <p>Il modello <strong>{model_safe}</strong> non viene piu' servito da
           {p_name}. I job in corso proseguono su {f_name} dal chunk
           corrente, senza interruzione{audible}.</p>
        <table cellpadding="6" style="border-collapse:collapse;font-size:.95em">
          <tr><td><strong>Causa</strong></td><td>{reason_label_safe}</td></tr>
          <tr><td><strong>Dettaglio</strong></td><td style="font-family:monospace;font-size:12px">{detail_safe}</td></tr>
          <tr><td><strong>Job che ha rilevato</strong></td><td><code>{job_safe}</code></td></tr>
          {credit_row}
          {probe_row}
        </table>
        <p style="background:#fff4e5;padding:10px;border-left:4px solid #d97706;margin-top:14px">
          <strong>Perche' e' urgente:</strong> {urgency}</p>
        {probe_par}""")

    try:
        _send_email(ADMIN_EMAIL, subject, html_body)
        print(f"[admin] Notifica switch backend TTS inviata per {model_key} "
              f"({reason})")
    except Exception as e:
        print(f"[admin] Invio notifica switch backend TTS fallito: {e}")


def _fmt_durata_it(secondi):
    """Durata in italiano leggibile a colpo d'occhio ("2 ore e 35 minuti").

    Le email di failover si leggono di notte e sul telefono: "9312 s"
    obbliga chi legge a fare una divisione prima di capire se il disservizio
    e' durato dieci minuti o tre ore. Restituisce "" per un valore assente o
    non numerico, cosi' il chiamante puo' semplicemente omettere la riga
    invece di stampare un segnaposto.
    """
    try:
        tot = int(max(0, float(secondi)))
    except (TypeError, ValueError):
        return ""
    if tot < 60:
        return f"{tot} second{'o' if tot == 1 else 'i'}"
    minuti, ore = (tot // 60) % 60, tot // 3600
    if not ore:
        return f"{minuti} minut{'o' if minuti == 1 else 'i'}"
    testa = f"{ore} or{'a' if ore == 1 else 'e'}"
    if not minuti:
        return testa
    return f"{testa} e {minuti} minut{'o' if minuti == 1 else 'i'}"


def admin_notify_tts_backend_return(model_key, probe_attempts=0,
                                    down_seconds=None, credit_left_usd=None,
                                    primary="cloudflare", fallback="vertex",
                                    still_down=None):
    """Notifica all'admin: il modello e' RIENTRATO da solo su `primary`.

    `still_down`: backend primario ancora giu' quando a rispondere e' stato
    un ripiego; l'incidente resta aperto e l'email lo dice.

    Gemella speculare di `admin_notify_tts_backend_switch`, tenuta separata
    per la stessa ragione per cui lo e' il pre-allarme sul credito: dice il
    contrario, e chi legge l'oggetto di notte deve capire dalla prima riga
    se il servizio sta girando al margine ridotto oppure no.

    Non e' un'email di cortesia. Finche' non arriva, l'admin deve assumere
    che il servizio giri su Vertex: e' la chiusura esplicita dell'incidente
    aperto dall'email di switch, e senza di essa un failover risolto da solo
    resterebbe indistinguibile da uno ancora in corso.

    Immediata e non nel digest per simmetria con lo switch: un rientro
    annunciato il giorno dopo farebbe intervenire a mano su un guasto gia'
    passato.

    Un guasto SMTP non propaga: il rientro e' gia' avvenuto e persistito,
    l'email e' un di piu'.
    """
    if not ADMIN_EMAIL or not _smtp_available():
        return

    model_safe = _esc_html(_sanitize_header(model_key or "", max_len=80))
    p_name = _tts_backend_label(primary, "Cloudflare")
    f_label = _tts_backend_label(fallback, "")
    f_where = f"su {f_label}" if f_label else "sul ripiego"
    is_cf = p_name == "Cloudflare"
    subject = _sanitize_header(
        f"[ABM-ADMIN] TTS {model_key}: rientro automatico su {p_name}",
        max_len=200)

    try:
        tentativi = max(0, int(probe_attempts or 0))
    except (TypeError, ValueError):
        tentativi = 0

    # `down_seconds=None` = durata non ricostruibile (marca di trip assente o
    # illeggibile). Meglio omettere la riga che stampare uno zero, che
    # significherebbe "nessun disservizio", cioe' il contrario del vero.
    durata = _fmt_durata_it(down_seconds)
    durata_row = _layout.kv("Durata del failover", _esc_html(durata)) if durata else ""
    credit_row = ""
    if credit_left_usd is not None and is_cf:
        credit_row = _layout.kv("Credito residuo (stima)", f"{credit_left_usd:.2f} USD")
    credit_par = ""
    if is_cf:
        credit_par = """
        <p>Se il failover era dovuto al credito esaurito, il rientro
           significa che la ricarica e' andata a buon fine: controlla che
           <code>ABM_CF_CREDIT_BALANCE_USD</code> sia riallineato e che il
           ledger sia stato azzerato dal pannello <em>Backend TTS</em>,
           altrimenti il residuo stimato resta sbagliato per il ciclo
           successivo.</p>"""

    if still_down:
        down_name = _tts_backend_label(still_down, "Il primario")
        closing = (f"{down_name} e' ancora giu': la sonda continua a provarlo e "
                   "una seconda email chiudera' il failover.")
    else:
        closing = ("" if str(primary or "").lower() in ("apikey", "vertex")
                   else f"Il margine torna quello pieno di {p_name}. ") + (
            "Non serve alcun intervento: questa email chiude il failover "
            "annunciato dall'email di switch.")

    html_body = _layout.admin_panel(f"TTS: rientro automatico su {p_name}", "#1e8449", f"""        <p>Il modello <strong>{model_safe}</strong> e' tornato su {p_name}:
           una sonda di rientro ha ottenuto audio valido. I job che partono da ora usano di nuovo
           {p_name}; quelli gia' in corso finiscono {f_where}, dove sono
           cominciati.</p>
        <table cellpadding="6" style="border-collapse:collapse;font-size:.95em">
          <tr><td><strong>Sonde fallite prima del rientro</strong></td><td>{tentativi}</td></tr>
          {durata_row}
          {credit_row}
        </table>
        <p style="background:#eafaf1;padding:10px;border-left:4px solid #1e8449;margin-top:14px">
          {closing}</p>{credit_par}""")

    try:
        _send_email(ADMIN_EMAIL, subject, html_body)
        print(f"[admin] Notifica rientro backend TTS inviata per {model_key}")
    except Exception as e:
        print(f"[admin] Invio notifica rientro backend TTS fallito: {e}")


def admin_notify_cf_credit_low(model_key, credit_left_usd, threshold_usd):
    """PRE-allarme all'admin: il credito Cloudflare stimato e' sotto soglia.

    Gemella di `admin_notify_tts_backend_switch`, ma dice il contrario:
    quella annuncia un failover GIA' avvenuto, questa arriva mentre il
    backend e' ancora sano e c'e' ancora tempo per ricaricare. Le due non
    vanno mai fuse: chi legge l'oggetto deve capire subito se il servizio sta
    gia' girando al margine ridotto o no.

    Immediata e non nel digest per la stessa ragione dello switch: se il
    credito finisce di notte, il servizio passa su Vertex fino al mattino e
    ogni job servito nel frattempo costa margine.

    Il residuo e' una STIMA (l'API Cloudflare non espone il saldo): e'
    `ABM_CF_CREDIT_BALANCE_USD` dichiarato dall'admin meno la spesa
    accumulata dal ledger locale. Tutti gli importi sono in USD, la valuta
    in cui Cloudflare denomina il credito: chi riceve questa email deve
    poterli confrontare con la dashboard del fornitore senza cambio di
    mezzo. Per questo l'email chiede di riallineare
    la variabile insieme alla ricarica E di azzerare il ledger dal pannello
    «Backend TTS»: sono due passaggi distinti, e senza il secondo l'allarme
    non si riarma (`reset_spend()` e' l'unica cosa che rimette `alerted` a
    False) e il residuo stimato resta sbagliato per il ciclo successivo.

    Sec: nessun token, nessuna credenziale - solo importi e nomi di
    variabili d'ambiente.

    Un guasto SMTP non propaga: l'allarme e' gia' stato consumato a monte
    (`claim_credit_alert`), il job prosegue comunque.
    """
    if not ADMIN_EMAIL or not _smtp_available():
        return

    model_safe = _esc_html(_sanitize_header(model_key or "", max_len=80))
    try:
        left = float(credit_left_usd)
    except (TypeError, ValueError):
        left = 0.0
    try:
        threshold = float(threshold_usd)
    except (TypeError, ValueError):
        threshold = 0.0
    subject = _sanitize_header(
        f"[ABM-ADMIN] Credito Cloudflare basso: {left:.2f} USD residui "
        f"(soglia {threshold:.2f})", max_len=200)

    html_body = _layout.admin_panel("Credito Cloudflare in esaurimento", "#d97706", f"""        <p>Il credito Cloudflare stimato e' sceso sotto la soglia di
           pre-allarme. <strong>Il TTS gira ancora su Cloudflare</strong>: non
           e' avvenuto alcun failover, e non ci sono job in errore.</p>
        <table cellpadding="6" style="border-collapse:collapse;font-size:.95em">
          <tr><td><strong>Modello</strong></td><td><code>{model_safe}</code></td></tr>
          <tr><td><strong>Credito residuo (stima)</strong></td><td>{left:.2f} USD</td></tr>
          <tr><td><strong>Soglia di pre-allarme</strong></td><td>{threshold:.2f} USD</td></tr>
        </table>
        <p style="background:#fff4e5;padding:10px;border-left:4px solid #d97706;margin-top:14px">
          <strong>Che cosa succede se non si interviene:</strong> a credito
          esaurito il circuit breaker scatta e il TTS passa su Vertex, dove il
          margine scende quasi al pareggio. Il rientro su Cloudflare e' poi
          <em>manuale</em>, dal pannello «Backend TTS» della console admin:
          se il credito finisce di notte, il servizio resta su Vertex fino al
          mattino.</p>
        <p><strong>Che cosa fare:</strong></p>
        <ol>
          <li>Ricaricare il credito Cloudflare AI Gateway.</li>
          <li>Aggiornare <code>ABM_CF_CREDIT_BALANCE_USD</code> nell'unit
              systemd col nuovo saldo dichiarato <strong>in USD</strong>, poi
              <code>daemon-reload</code>
              e <code>restart</code>: il residuo qui sopra e' una stima
              calcolata da quel valore meno la spesa accumulata, e senza il
              riallineamento resterebbe sotto soglia.</li>
          <li><strong>Premere <em>«Ho ricaricato il credito»</em> nel pannello
              «Backend TTS» della console admin</strong> (pulsante sempre
              disponibile quando il backend configurato e' Cloudflare, anche
              senza alcun failover in corso). Questo azzera il contatore di
              spesa e riarma questo pre-allarme per il ciclo successivo:
              <strong>senza questo passaggio l'avviso non arrivera' mai
              piu'</strong> e il residuo mostrato in console resta sbagliato,
              perche' il saldo dichiarato sale mentre la spesa continua ad
              accumularsi dal ciclo precedente. Il solo aggiornamento della
              variabile d'ambiente non basta.</li>
        </ol>
        <p style="color:#888;font-size:12px;margin-top:16px">Il saldo Cloudflare non e' leggibile via API: questo importo e' una stima, in USD come il credito del fornitore. Per disattivare l'avviso: <code>ABM_CF_CREDIT_BALANCE_USD=0</code>. Console: <code>{BASE_URL}/admin/</code></p>""")

    try:
        _send_email(ADMIN_EMAIL, subject, html_body)
        print(f"[admin] Pre-allarme credito Cloudflare inviato per {model_key} "
              f"(residuo stimato {left:.2f} USD)")
    except Exception as e:
        print(f"[admin] Invio pre-allarme credito Cloudflare fallito: {e}")


def admin_notify_or_credit_low(credit_left_usd, threshold_usd):
    """Sentinella della ricarica automatica OpenRouter: saldo sotto soglia.

    Non e' il pre-allarme Cloudflare: OpenRouter ricarica da solo sotto la
    sua soglia, quindi un saldo sotto `ABM_OR_CREDIT_ALERT_USD` (tenuta piu'
    bassa) vuol dire che la ricarica non e' avvenuta. Il saldo e' quello
    letto dall'API OpenRouter, non una stima. Un guasto SMTP non propaga.
    """
    if not ADMIN_EMAIL or not _smtp_available():
        return
    try:
        left = float(credit_left_usd)
    except (TypeError, ValueError):
        left = 0.0
    try:
        threshold = float(threshold_usd)
    except (TypeError, ValueError):
        threshold = 0.0
    subject = _sanitize_header(
        f"[ABM-ADMIN] Saldo OpenRouter {left:.2f} USD: ricarica automatica "
        f"non avvenuta?", max_len=200)
    html_body = _layout.admin_panel("Saldo OpenRouter sotto soglia", "#d97706", f"""        <p>Il saldo OpenRouter e' sceso sotto la soglia della sentinella,
           che sta sotto quella della ricarica automatica: <strong>la ricarica
           doveva gia' essere avvenuta</strong>. Il TTS gira ancora su
           OpenRouter.</p>
        <table cellpadding="6" style="border-collapse:collapse;font-size:.95em">
          {_layout.kv("Saldo (API OpenRouter)", f"{left:.2f} USD")}
          {_layout.kv("Soglia della sentinella", f"{threshold:.2f} USD")}
        </table>
        <p style="background:#fff4e5;padding:10px;border-left:4px solid #d97706;margin-top:14px">
          <strong>Che cosa succede se non si interviene:</strong> a saldo
          finito OpenRouter risponde 402, il breaker sposta i modelli su Gemini
          API (margine piu' basso) e la sonda di rientro fallisce finche' non
          arriva una ricarica.</p>
        <p><strong>Che cosa fare:</strong> controllare nella dashboard di
           OpenRouter la ricarica automatica (carta, conferma 3DS) e ricaricare
           a mano se serve. La sentinella si riarma da sola quando il saldo
           torna sopra soglia.</p>
        <p style="color:#888;font-size:12px;margin-top:16px">Per spegnerla: <code>ABM_OR_CREDIT_CHECK_SEC=0</code>. Console: <code>{BASE_URL}/admin/</code></p>""")
    try:
        _send_email(ADMIN_EMAIL, subject, html_body)
        print(f"[admin] Sentinella saldo OpenRouter inviata ({left:.2f} USD)")
    except Exception as e:
        print(f"[admin] Invio sentinella saldo OpenRouter fallito: {e}")


def admin_notify_gemini_model_unavailable(model_key, detail, job_id, cooldown_sec):
    """Notifica IMMEDIATA: un modello Gemini senza failover e' fuori servizio.

    Il job che ha visto l'errore e' fallito con rimborso standard; il modello
    e' nascosto dal catalogo per `cooldown_sec` o fino al reset dal pannello
    «Backend TTS». Sec: `detail` e' solo HTML-escapato, mai interpretato.
    Un guasto SMTP non propaga.
    """
    if not ADMIN_EMAIL or not _smtp_available():
        return
    model_safe = _esc_html(_sanitize_header(model_key or "", max_len=80))
    detail_safe = _esc_html(_sanitize_header(detail or "", max_len=300))
    job_safe = _esc_html(_sanitize_header(job_id or "", max_len=120))
    minutes = int(cooldown_sec or 0) // 60
    subject = _sanitize_header(
        f"[ABM-ADMIN] TTS {model_key}: modello non disponibile", max_len=200)
    html_body = _layout.admin_panel("Modello TTS non disponibile", "#b91c1c", f"""        <p>Errore permanente sul canale del modello: il job e' stato fermato con
           rimborso standard e il modello e' nascosto agli utenti.</p>
        <table cellpadding="6" style="border-collapse:collapse;font-size:.95em">
          <tr><td><strong>Modello</strong></td><td><code>{model_safe}</code></td></tr>
          <tr><td><strong>Job</strong></td><td><code>{job_safe}</code></td></tr>
          <tr><td><strong>Errore</strong></td><td><code>{detail_safe}</code></td></tr>
        </table>
        <p>Rientro automatico fra {minutes} minuti, oppure con «Riattiva» nel
           pannello «Backend TTS» della console admin dopo aver risolto la causa
           (chiave API, credito, abilitazione del modello).</p>""")
    try:
        _send_email(ADMIN_EMAIL, subject, html_body)
    except Exception as e:
        print(f"[email] admin_notify_gemini_model_unavailable fallita: {e}")


_SUB_ALERT_TITLES = {
    "amount_mismatch": "Abbonamento: importo diverso dal canone",
    "refund_failed": "Abbonamento: rimborso automatico fallito",
    "rejected_payment": "Abbonamento: pagamento rifiutato e rimborsato",
    "reversal": "Abbonamento: pagamento rimborsato o stornato",
    "check_failures": "Abbonamento: riconciliazione in errore",
    "cancel_failing": "Abbonamento: disdetta presso il fornitore in errore",
}


def admin_notify_subscription(kind, details):
    """Notifica IMMEDIATA di un caso degli abbonamenti da guardare a mano
    (`kind` in _SUB_ALERT_TITLES; `details`: coppie chiave/valore, escapate).
    Un guasto SMTP non propaga."""
    if not ADMIN_EMAIL or not _smtp_available():
        return
    title = _SUB_ALERT_TITLES.get(kind, f"Abbonamento: {kind}")
    rows = "".join(
        f"<tr><td><strong>{_esc_html(_sanitize_header(str(k), max_len=40))}</strong></td>"
        f"<td><code>{_esc_html(_sanitize_header(str(v), max_len=300))}</code></td></tr>"
        for k, v in (details or {}).items())
    subject = _sanitize_header(f"[ABM-ADMIN] {title}", max_len=200)
    html_body = _layout.admin_panel(title, "#b45309", f"""        <table cellpadding="6" style="border-collapse:collapse;font-size:.95em">{rows}</table>
        <p>Dettagli nel log del servizio (righe <code>[subscriptions]</code>) e nelle tabelle
           <code>subscriptions</code>/<code>subscription_payments</code> di abm.db.</p>""")
    try:
        _send_email(ADMIN_EMAIL, subject, html_body)
    except Exception as e:
        print(f"[email] admin_notify_subscription fallita: {e}")


_TTS_EMERGENCY_TITLES = {
    "created": "Studio: pod d'emergenza acceso",
    "closed": "Studio: pod d'emergenza spento",
    "blocked": "Studio: ripiego d'emergenza sospeso",
}


def admin_notify_tts_emergency(event, data):
    """Vita del pod d'emergenza dello studio (`drama3_pod`): acceso, spento col
    costo, sospeso. I motivi vengono da servizi esterni: solo HTML-escapati. Un
    guasto SMTP non propaga."""
    if not ADMIN_EMAIL or not _smtp_available():
        return
    title = _TTS_EMERGENCY_TITLES.get(event, event)
    rows = "".join(_layout.row(_esc_html(k), _esc_html(_sanitize_header(str(v), max_len=300)))
                   for k, v in data.items())
    try:
        _send_email(ADMIN_EMAIL, _sanitize_header(f"[ABM-ADMIN] {title}", max_len=200),
                    _layout.admin_alert(title, "#d97706", rows_html=rows))
    except Exception as e:      # noqa: BLE001
        print(f"[email] admin_notify_tts_emergency fallita: {e}")


_HEAVY_BOOK_REASONS = {
    "memory": "ha superato il tetto di memoria",
    "time": "ha superato il tempo massimo",
    "crash": "ha mandato in crash la lettura",
    "result": "ha prodotto troppo testo",
}


def admin_notify_heavy_book(case):
    """Un libro respinto da `book_guard`: cosa chiedeva e dove ne resta la copia."""
    if not ADMIN_EMAIL or not _smtp_available():
        return False
    reason = _HEAVY_BOOK_REASONS.get(case["reason"], case["reason"])
    what = ("La ripresa di un lavoro interrotto: il lavoro e' stato chiuso e, se pagato, rimborsato."
            if case["resumed"] else "Il caricamento: il cliente ha letto che il libro e' troppo pesante.")
    contents = ", ".join(f"{k}: {v}" for k, v in case["contents"].items()) or "non misurato"
    rows = "".join([
        _layout.row("Libro", _esc_html(case["name"]), width="35%"),
        _layout.row("File", _esc_html(f"{case['kind'].upper()}, {case['size_mb']} MB ({contents})")),
        _layout.row("Motivo", _esc_html(reason)),
        _layout.row("Memoria usata", f"{case['peak_mb']} MB su {case['max_mb']}"),
        _layout.row("Tempo", f"{case['elapsed_s']} s su {case['timeout_s']}"),
        _layout.row("Cosa si e' fermato", what),
        _layout.row("Job", _esc_html(case["job_id"]), mono=True),
        _layout.row("Copia e scheda sul server", _esc_html(case["folder"]), mono=True, last=True),
    ])
    title = f"Libro respinto: {reason}"
    try:
        return bool(_send_email(
            ADMIN_EMAIL, _sanitize_header(f"[ABM-ADMIN] {title} — {case['name']}", max_len=200),
            _layout.admin_alert(
                title, "#d97706",
                lead_html="La lettura si e' fermata da sola: il sito e gli altri lavori non ne hanno risentito.",
                rows_html=rows,
                note_html="La copia resta 30 giorni. Lo stesso file, ricaricato, viene respinto senza altre "
                          "email per 24 ore o fino alla prossima versione di ABM.")))
    except Exception as e:      # noqa: BLE001
        print(f"[email] admin_notify_heavy_book fallita: {e}")
        return False


def admin_notify_fish_free(found):
    """Il modello gratuito dello studio risulta addebitato, o il resoconto non
    si legge (`fish_free_watch`). False se l'email non e' partita: chi chiama
    riprova."""
    if not ADMIN_EMAIL or not _smtp_available():
        return False
    model = _esc_html(str(found["model"]))
    if found["reason"] == "charged":
        title, color = "URGENTE — Studio: il modello gratuito viene addebitato", "#b91c1c"
        lead = (f"Fish non riporta piu' a costo zero le letture di <code>{model}</code>: "
                f"probabilmente lo ha ritirato e le fattura come <code>s3-pro</code>. I libri "
                f"proseguono, ma il registro dei costi segna zero: i margini mostrati sono falsi."
                f"<br><br><strong>Cosa fare</strong>: controllare il resoconto su fish.audio, poi togliere "
                f"<code>{model}</code> da <code>ABM_FISH_DIRECT_MODEL</code> e "
                f"<code>ABM_FISH_PREVIEW_MODEL</code> e riavviare il servizio.")
        rows = "".join([
            _layout.row("Resoconto dal (UTC)", _esc_html(str(found["since"])), width="50%"),
            _layout.row("Byte letti dal gratuito nel periodo controllato", f"{found['read_bytes']:,}"),
            _layout.row("Di questi, riportati a costo zero", f"{found['free_bytes']:,}"),
            _layout.row("Riportati a pagamento col nome del gratuito", f"{found['charged_bytes']:,}", last=True),
        ])
        note = "Prossimo avviso non prima di 24 ore."
    else:
        title, color = "Studio: controllo del modello gratuito non attivo", "#d97706"
        lead = (f"La chiave Fish n. {int(found['key_index'])} non puo' leggere il resoconto "
                f"dell'account: se <code>{model}</code> cominciasse a essere addebitato non arriverebbe "
                f"nessun avviso.<br><br><strong>Cosa fare</strong>: dare alla chiave lo scope "
                f"<code>billing:read</code> su fish.audio e riavviare il servizio.")
        rows = _layout.row("Risposta", _esc_html(_sanitize_header(str(found["error"]), max_len=120)), last=True)
        note = "Prossimo avviso non prima di 30 giorni."
    try:
        return bool(_send_email(
            ADMIN_EMAIL, _sanitize_header(f"[ABM-ADMIN] {title}", max_len=200),
            _layout.admin_alert(title, color, lead_html=lead, rows_html=rows,
                                note_html=f"{note} Si spegne con <code>ABM_FISH_FREE_ALERT=0</code>.")))
    except Exception as e:      # noqa: BLE001
        print(f"[email] admin_notify_fish_free fallita: {e}")
        return False


def admin_notify_edge_tts_degraded(snap):
    """Notifica URGENTE: edge-tts sbaglia oltre soglia (`edge_health.record_call`).

    Gira nel thread dell'allerta, quindi puo' permettersi la lettura (5 s
    al massimo) dell'ultima release su PyPI: nell'incidente del 10/10/2026 la
    causa era una libreria da aggiornare e il confronto delle versioni e' la
    prima cosa da guardare. Le firme d'errore arrivano dalle eccezioni della
    libreria: solo HTML-escapate. Un guasto SMTP non propaga.
    """
    if not ADMIN_EMAIL or not _smtp_available():
        return
    installed = snap.get("library_version") or "?"
    latest = edge_health.latest_release()
    outdated = bool(latest) and latest != installed
    silence = snap.get("reason") == "silence"
    if silence:
        title = "URGENTE — edge-tts: chunk finiti in silenzio"
        lead = (f"Nell'ultima finestra il <strong>{snap['fail_pct']}%</strong> delle chiamate "
                f"edge-tts ha esaurito i tentativi ed e' stato sostituito da silenzio "
                f"(soglia {snap['fail_threshold_pct']}%): i libri delle voci standard escono "
                f"con buchi.")
    else:
        title = "edge-tts: tentativi falliti oltre soglia"
        lead = (f"Il <strong>{snap['retry_pct']}%</strong> dei tentativi edge-tts fallisce "
                f"(soglia {snap['retry_threshold_pct']}%). Il retry per ora li recupera, "
                f"ma e' il segnale che di solito precede i chunk in silenzio.")
    if outdated:
        lead += (f"<br><br><strong>E' disponibile edge-tts {_esc_html(latest)}</strong> "
                 f"(installata {_esc_html(installed)}): verificare il changelog e aggiornare "
                 f"<code>requirements.txt</code>.")
    errors = "<br>".join(f"{n}&times; {_esc_html(_sanitize_header(sig, max_len=120))}"
                         for sig, n in snap.get("top_errors") or []) or "—"
    minutes = int(snap.get("window_sec") or 0) // 60
    rows = "".join([
        _layout.row("Finestra", f"ultimi {minutes} minuti", width="40%"),
        _layout.row("Chiamate in silenzio", f"{snap['failed']}/{snap['calls']} ({snap['fail_pct']}%)"),
        _layout.row("Tentativi falliti", f"{snap['attempt_errors']}/{snap['attempts']} ({snap['retry_pct']}%)"),
        _layout.row("edge-tts installata", _esc_html(installed)),
        _layout.row("Ultima su PyPI", _esc_html(latest or "non raggiungibile")),
        _layout.row("Errori piu' frequenti", errors, last=True, mono=True),
    ])
    hours = int(snap.get("cooldown_sec") or 0) // 3600
    subject = _sanitize_header(
        f"[ABM-ADMIN] {'URGENTE ' if silence else ''}edge-tts degradato: "
        f"{snap['fail_pct']}% silenzio, {snap['retry_pct']}% retry", max_len=200)
    html_body = _layout.admin_alert(
        title, "#b91c1c" if silence else "#d97706", lead_html=lead, rows_html=rows,
        note_html=(f"Prossimo avviso al piu' presto fra {hours} h. Soglie in "
                   f"<code>ABM_EDGE_ALERT_*</code>, disattivabile con <code>ABM_EDGE_ALERT=0</code>. "
                   f"Endpoint: <code>ABM_EDGE_TTS_ENDPOINT</code>."))
    try:
        _send_email(ADMIN_EMAIL, subject, html_body)
        print(f"[admin] Allerta edge-tts inviata ({snap.get('reason')})")
    except Exception as e:
        print(f"[admin] Invio allerta edge-tts fallito: {e}")


def _send_gemini_cancelled_partial_email(email, paid_eur, retained_eur,
                                          refund_eur, voucher_code,
                                          book_title, download_url, lang="it",
                                          auto_cancel=False):
    """Notifica all'utente che un job voci PREMIUM in corso e' stato
    interrotto: l'MP3 parziale e' disponibile al download, il rimborso e'
    stato emesso al netto della quota gia' consumata (costo provider +
    commissioni non recuperabili).

    - voucher_code valorizzato => pagamento PayPal, nuovo voucher emesso per
      l'importo rimborsato (refund_eur).
    - voucher_code None => pagamento via voucher, refund_eur ri-accreditato
      silenziosamente sul voucher originale.
    - auto_cancel=True => l'interruzione NON e' stata chiesta dall'utente
      (heartbeat scaduto, job soppiantato): scrivergli "hai annullato tu"
      sarebbe falso e lo lascia senza spiegazione di cosa e' successo.
    - download_url vuoto => nessun audio parziale (motori che non lo
      consegnano): via oggetto, paragrafo e pulsante del download.
    """
    if not (email and _smtp_available()):
        return
    t = _i18n.pick(_PREMIUM_I18N, lang)
    title_safe = _esc_html(_sanitize_header(book_title or t["default_title"], max_len=120))
    refund = f"{refund_eur:.2f}"
    kind = "autocancel" if auto_cancel else "cancel"
    subject_key = f"{kind}_subject" if download_url else f"{kind}_subject_nopartial"
    subject = t[subject_key].format(amount=refund)
    heading = t[f"{kind}_heading"]
    intro = t[f"{kind}_intro"].format(title=title_safe)
    note = f"<p>{t['autocancel_note']}</p>" if auto_cancel else ""
    dl_safe = (download_url or "").replace('"', "%22")
    partial_block = f"""<p>{t["partial_saved"]}</p>
  <p style="text-align:center;margin:20px 0">
    <a href="{dl_safe}" style="display:inline-block;background:#8b5cf6;color:#fff;padding:12px 24px;border-radius:6px;text-decoration:none;font-weight:600">{t["download_btn"]}</a>
  </p>""" if download_url else ""
    if refund_eur > 0:
        refund_block = _premium_refund_block(t, refund, voucher_code, email)
    else:
        refund_block = _layout.notice(t["no_refund"].format(retained=f"{retained_eur:.2f}"))
    html_body = _layout.layout(f"""  <h2 style="color:#d97706">{heading}</h2>
  <p>{t["hello"]}</p>
  <p>{intro}</p>
  {partial_block}
  <h3 style="margin-top:28px;color:#333">{t["refund_title"]}</h3>
  <table style="width:100%;border-collapse:collapse;font-size:14px;margin:12px 0">
    <tr><td style="padding:6px 0;color:#666">{t["paid_label"]}</td><td style="padding:6px 0;text-align:right"><strong>{paid_eur:.2f} EUR</strong></td></tr>
    <tr><td style="padding:6px 0;color:#666">{t["retained_label"]}</td><td style="padding:6px 0;text-align:right">{retained_eur:.2f} EUR</td></tr>
    <tr><td style="padding:6px 0;color:#666;border-top:1px solid #eee"><strong>{t["refund_label"]}</strong></td><td style="padding:6px 0;text-align:right;border-top:1px solid #eee"><strong style="color:#059669">{refund} EUR</strong></td></tr>
  </table>
  {refund_block}
  {note}
  <p style="font-size:.9em;color:#666">{t["retained_note"]}</p>""", BASE_URL)
    voucher_mail_sent(voucher_code if refund_eur > 0 else None, email,
                      _send_email(email, subject, html_body))


def _send_gemini_failed_refund_email(email, amount_eur, book_title, reason_label, voucher_code=None,
                                     lang="it"):
    """Notifica all'utente che la generazione voci PREMIUM e' fallita (quota
    giornaliera del provider, limite di spesa, qualita', riavvio) e che il
    rimborso integrale e' stato emesso.

    `reason_label`: chiave di `reason_names` (quota | budget | quality |
    interrupted_restart), localizzata; un testo libero viene mostrato
    escapato cosi' com'e'.
    - voucher_code valorizzato => pagamento PayPal, e' stato emesso un nuovo
      voucher (con eventuale bonus) all'email.
    - voucher_code None => pagamento via voucher, l'importo e' stato
      ri-accreditato sul voucher originale.
    """
    if not (email and _smtp_available()):
        return
    t = _i18n.pick(_PREMIUM_I18N, lang)
    title_safe = _esc_html(_sanitize_header(book_title or t["default_title"], max_len=120))
    amount = f"{amount_eur:.2f}"
    subject = t["failed_subject"].format(amount=amount)
    reason_html = t["reason_names"].get(reason_label) or _esc_html(reason_label)
    refund_block = _premium_refund_block(t, amount, voucher_code, email)
    html_body = _layout.layout(f"""  <h2 style="color:#c0392b">{t["failed_heading"]}</h2>
  <p>{t["hello"]}</p>
  <p>{t["failed_intro"].format(title=title_safe)}</p>
  <p>{t["failed_reason"].format(reason=reason_html)}</p>
  <p>{t["failed_refund"]}</p>
  {refund_block}
  <p>{t["failed_retry"]}</p>""", BASE_URL)
    voucher_mail_sent(voucher_code, email, _send_email(email, subject, html_body))
