"""job_liveness — quando un libro in lavorazione e' da considerare abbandonato.

Chi lancia un libro senza email ne' account lo segue dalla pagina, che si fa
viva a ogni giro (`job["last_poll"]`). Se tace troppo a lungo il libro si ferma
e la sua cartella sparisce. La regola sta solo qui: la leggono il cleanup
(`cleanup`), il motore (`generation_engine`) e il parcheggio allo spegnimento
(`recovery`), che con soglie diverse si smentirebbero a vicenda.

Il limite e' di un minuto, mezz'ora per lo studio: la sua sintesi puo' durare
minuti anche per poche pagine, e un telefono con lo schermo spento chiude il
collegamento subito (30/12/2026, job yDzpveqO: cancellato dopo 85 s, l'utente e'
tornato dopo cinque minuti). Un libro pagato non si abbandona mai, anche quando
manca l'email a cui consegnarlo. Modulo foglia.
"""
import time

from env_utils import env_int
from voice_utils import is_fish_voice

TIMEOUT_SEC = 60
_STUDIO_TIMEOUT_SEC = 1800


def studio_timeout_sec():
    """Silenzio tollerato della pagina per un libro dello studio
    (`ABM_FISH_ABANDON_SEC`), mai sotto quello degli altri."""
    return env_int("ABM_FISH_ABANDON_SEC", _STUDIO_TIMEOUT_SEC, floor=TIMEOUT_SEC)


def is_paid(job):
    """True se per il job e' stato incassato un pagamento (PayPal o buono)."""
    if (job.get("payment_token") or "").strip():
        return True
    try:
        if float(job.get("payment_amount_eur") or 0) > 0:
            return True
    except (TypeError, ValueError):
        pass
    return bool((job.get("payment") or {}).get("token"))


def is_protected(job):
    """True se il silenzio della pagina non conta: consegna via email, account
    o app gia' armata, oppure libro pagato."""
    return bool(job.get("email_registered")) or is_paid(job)


def _voice(job):
    """La voce che legge, o leggera', il libro: durante l'ottimizzazione che
    prosegue da sola con la lettura e' quella scelta per dopo."""
    if job.get("status") == "optimizing":
        return job.get("opt_voice") if job.get("opt_auto_generate") else None
    return job.get("voice")


def timeout_sec(job, base=TIMEOUT_SEC):
    """Silenzio tollerato della pagina per questo job; `base` e' il limite dei
    libri che non sono dello studio."""
    return max(base, studio_timeout_sec()) if is_fish_voice(_voice(job)) else base


def silence_sec(job, since, now=None):
    """Secondi dall'ultimo segno di vita della pagina, contati da `since` se
    non si e' mai fatta viva."""
    return (time.time() if now is None else now) - job.get("last_poll", since)


def is_abandoned(job, since, now=None, base=TIMEOUT_SEC):
    """True se la pagina tace da troppo tempo e niente protegge il job."""
    return not is_protected(job) and silence_sec(job, since, now) > timeout_sec(job, base)
