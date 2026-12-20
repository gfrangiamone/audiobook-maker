"""quota_links — cid della quota gratuita PREMIUM collegati dai titoli letti.

Incidente 17-20/12/2026: una guida spezzata in 64 EPUB letta gratis in 148
job, con 8 cookie nuovi su 11 IP (VPN). La chiave di rete di `free_quota`
ferma un cookie nuovo sulla stessa connessione, non su un'altra. Quello che
non cambiava erano i titoli: i cookie nuovi rifacevano capitoli gia' letti.

Due cid che nella finestra (`window_days`) hanno letto gratis almeno
`min_titles` titoli uguali con la stessa voce sono la stessa persona: si
collegano, e `free_quota` somma i loro consumi del mese. Il collegamento e'
transitivo e dura `LINK_DAYS` dall'ultimo titolo in comune trovato.

Quando la somma supera la quota il gruppo si blocca per `block_days()`:
niente letture gratuite PREMIUM, nemmeno col credito del mese nuovo. Chi paga
legge come sempre. L'admin toglie blocco e collegamenti con `clear`.

Lo stesso titolo ripetuto sullo STESSO cid non dice nulla (chi prova un'altra
voce o corregge il testo lo fa di continuo) e qui non conta.

File `_free_quota_links.json`, nessun titolo in chiaro, solo hash salati:
    {"reads": {cid: {<hash titolo+voce>: epoch}},
     "links": [{"a": cid, "b": cid, "titles": n, "last": epoch}],
     "denied": {cid: {job_id: epoch}},
     "blocked": {cid: epoch di inizio}}
Retention: letture oltre la finestra, collegamenti e rifiuti oltre
`LINK_DAYS`, blocchi scaduti si potano a ogni scrittura. Best-effort: un errore non ferma mai una richiesta.
"""
import re
import time
import unicodedata

from client_identity import ip_salt, salted_hash
from env_utils import env_choice, env_int
from fileio import data_dir
from monthly_ledger import JsonDoc

MODES = ("off", "observe", "on")
# La quota si azzera a fine mese: un collegamento piu' vecchio non serve.
LINK_DAYS = 31
_DAY_SEC = 86400

_EXT_RE = re.compile(r"\.(?:epub|pdf|txt|docx?|abm|md|rtf|odt|mobi|azw3?|fb2|html?)$")
# Suffissi aggiunti dal sito o dal sistema operativo a una copia.
_SUFFIX_RE = re.compile(r"_optimized|_translated(?:_[a-z]{2})?|\(\d+\)")
_ROMAN_RE = re.compile(r"(?=[ivxlc])(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})")
_CJK_RE = re.compile(r"[\u1100-\u11ff\u3040-\u30ff\u3400-\u9fff]")
_CJK_CHAPTER_RE = re.compile(r"第?[\d一二三四五六七八九十百]+[章回节節卷話话]")

# Nomi che due sconosciuti danno allo stesso file: capitoli senza titolo,
# prove, il nome predefinito di un documento nuovo. Da soli non collegano.
_GENERIC = frozenset(
    "chapter chapters chap capitolo capitoli capitulo kapitel chapitre parte part partie teil "
    "prologue prologo prolog epilogue epilogo epilog introduction introduzione introduccion "
    "einleitung preface prefazione vorwort "
    "test tests testo text texte texto textdokument document documento dokument untitled "
    "sample example esempio exemple ejemplo beispiel prova probe essai prueba demo "
    "book ebook libro livre buch audiobook audiolibro hoerbuch horbuch story storia "
    "file epub final finale version copy copia copie kopie "
    "new nuovo nuevo nouveau neues neue yeni metin belgesi "
    "新建文本文档 新建文档".split())


def mode():
    """`ABM_FREE_QUOTA_TITLE_LINK`, letta a ogni chiamata: `on` (default) i
    cid collegati condividono la quota; `observe` si collegano e finiscono
    nel digest senza negare nulla; `off` niente."""
    return env_choice("ABM_FREE_QUOTA_TITLE_LINK", "on", MODES)


def window_days():
    """Giorni entro cui due letture dello stesso titolo contano insieme."""
    return env_int("ABM_FREE_QUOTA_TITLE_DAYS", 14, floor=1)


def min_titles():
    """Titoli uguali che servono per collegare due cid."""
    return env_int("ABM_FREE_QUOTA_TITLE_MIN", 2, floor=1)


def block_days():
    """Giorni di blocco della gratuita' per un gruppo che ha superato la quota
    comune; 0 = nessun blocco, vale solo la somma del mese."""
    return env_int("ABM_FREE_QUOTA_TITLE_BLOCK_DAYS", 30, floor=0)


def _plain(text):
    s = unicodedata.normalize("NFKD", str(text or "").strip().lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def normalize_title(filename):
    """Nome del file ridotto al titolo: senza estensione, accenti,
    punteggiatura e suffissi di copia. Vuoto se il nome e' generico, cioe'
    se due persone diverse lo userebbero per caso."""
    s = _SUFFIX_RE.sub(" ", _EXT_RE.sub("", _plain(filename)))
    tokens = re.sub(r"[\W_]+", " ", s).split()
    return " ".join(tokens) if any(_distinctive(t) for t in tokens) else ""


def _distinctive(token):
    if token in _GENERIC or token.isdigit() or _ROMAN_RE.fullmatch(token):
        return False
    if _CJK_RE.search(token):
        return len(_CJK_CHAPTER_RE.sub("", token)) >= 2
    # Sotto le 4 lettere sono articoli e pronomi: un testo incollato prende il
    # nome dalla sua prima parola («The.txt», «She.txt»).
    return len(token) >= 4


def title_key(filename, voice):
    """Chiave di confronto di una lettura: hash di titolo e voce. La voce ne
    fa parte perche' un libro noto letto da due persone con voci diverse non
    deve collegarle. Vuota senza titolo distintivo o senza voce."""
    title = normalize_title(filename)
    voice = str(voice or "").strip()
    return salted_hash(f"{title}|{voice}", salt=ip_salt(), sep=":") if title and voice else ""


def _links_file():
    return data_dir() / "_free_quota_links.json"


def _repair(d):
    for name in ("reads", "denied"):
        v = d.get(name)
        d[name] = {c: r for c, r in v.items() if isinstance(r, dict)} \
            if isinstance(v, dict) else {}
    v = d.get("blocked")
    d["blocked"] = dict(v) if isinstance(v, dict) else {}
    links = d.get("links")
    d["links"] = [k for k in links if isinstance(k, dict) and k.get("a") and k.get("b")] \
        if isinstance(links, list) else []
    return d


def _prune(d):
    now = time.time()
    for name, days in (("reads", window_days()), ("denied", LINK_DAYS)):
        kept = {c: _recent(r, now, days) for c, r in d[name].items()}
        d[name] = {c: r for c, r in kept.items() if r}
    d["blocked"] = _recent(d["blocked"], now, block_days())
    d["links"] = _live_links(d, now)


_DOC = JsonDoc(_links_file, repair=_repair, prune=_prune)


def _epoch(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _recent(events, now, days=None):
    """Gli eventi {chiave: epoch} di un cid degli ultimi `days` giorni
    (default la finestra delle letture)."""
    cut = now - (window_days() if days is None else days) * _DAY_SEC
    return {k: t for k, t in events.items() if _epoch(t) >= cut}


def _live_links(d, now):
    cut = now - LINK_DAYS * _DAY_SEC
    return [k for k in d["links"] if _epoch(k.get("last")) >= cut]


def _group(links, cid):
    """Cid raggiungibili da `cid` passando dai collegamenti, lui compreso."""
    seen, todo = {cid}, [cid]
    while todo:
        cur = todo.pop()
        for k in links:
            if cur in (k["a"], k["b"]):
                other = k["b"] if cur == k["a"] else k["a"]
                if other not in seen:
                    seen.add(other)
                    todo.append(other)
    return seen


def linked(cid, key=""):
    """Altri cid collegati a `cid`, contando anche il titolo `key` che sta
    chiedendo adesso.

    Un collegamento nuovo si salva qui, anche su una semplice stima: chi
    cambia cookie appena vede un prezzo non arriva mai a /api/generate. La
    lettura invece si registra solo quando parte (`record`)."""
    if not cid or mode() == "off":
        return ()
    try:
        with _DOC.lock:
            d = _DOC.load()
            now = time.time()
            links = _live_links(d, now)
            if key and _link_new(d, links, cid, key, now):
                d["links"] = links
                _DOC.save(d)
            return tuple(sorted(_group(links, cid) - {cid}))
    except Exception as e:      # noqa: BLE001
        print(f"[quota_links] collegamento non calcolato: {e}", flush=True)
        return ()


def _link_new(d, links, cid, key, now):
    """Aggiorna `links` coi cid che hanno gia' letto `key`. True se cambia."""
    mine = set(_recent(d["reads"].get(cid, {}), now)) | {key}
    changed = False
    for other, reads in d["reads"].items():
        if other == cid or key not in reads:
            continue
        recent = _recent(reads, now)
        shared = len(mine & set(recent)) if key in recent else 0
        if shared < min_titles():
            continue
        old = next((k for k in links if {k["a"], k["b"]} == {cid, other}), None)
        if old is None:
            links.append({"a": other, "b": cid, "titles": shared, "last": now})
            print(f"[quota_links] {cid[:12]} collegato a {other[:12]}: "
                  f"{shared} titoli gratuiti in comune", flush=True)
        elif shared > int(old.get("titles") or 0):
            old.update(titles=shared, last=now)
        else:
            continue
        changed = True
    return changed


def _note(name, cid, key):
    if not cid or not key or mode() == "off":
        return
    try:
        with _DOC.mutate() as d:
            d[name].setdefault(cid, {})[key] = time.time()
    except Exception as e:      # noqa: BLE001
        print(f"[quota_links] evento {name} non registrato: {e}", flush=True)


def record(cid, key):
    """Registra una lettura gratuita partita."""
    _note("reads", cid, key)


def record_denied(cid, job_id):
    """Registra un job a cui la quota comune ha negato la gratuita'."""
    _note("denied", cid, job_id)


def block(cids):
    """Blocca la gratuita' dei `cids`. Un blocco in corso non si allunga:
    chi guarda solo un prezzo non deve rinnovarlo a ogni stima."""
    if not block_days() or mode() != "on":
        return
    try:
        with _DOC.mutate() as d:
            now = time.time()
            live = _recent(d["blocked"], now, block_days())
            for c in cids:
                live.setdefault(c, now)
            d["blocked"] = live
        print(f"[quota_links] gratuita' bloccata per {block_days()} giorni: "
              f"{', '.join(c[:12] for c in cids)}", flush=True)
    except Exception as e:      # noqa: BLE001
        print(f"[quota_links] blocco non registrato: {e}", flush=True)


def is_blocked(cids):
    """True se uno dei `cids` ha un blocco in corso: un cookie nuovo eredita
    quello del gruppo a cui si collega."""
    if not block_days() or mode() != "on":
        return False
    try:
        live = _recent(_DOC.read()["blocked"], time.time(), block_days())
    except Exception as e:      # noqa: BLE001
        print(f"[quota_links] blocco non letto: {e}", flush=True)
        return False
    return any(c in live for c in cids)


def clear(cid):
    """Ripristino admin: toglie al gruppo di `cid` blocco, collegamenti,
    rifiuti e letture registrate (o si ricollegherebbe alla prima stima).
    Ritorna i cid liberati, [] se non c'era nulla."""
    with _DOC.mutate() as d:
        cids = _group(d["links"], cid)
        if len(cids) == 1 and cid not in d["blocked"]:
            return []
        d["links"] = [k for k in d["links"] if k["a"] not in cids]
        for c in cids:
            for name in ("reads", "denied", "blocked"):
                d[name].pop(c, None)
    return sorted(cids)


def groups_since(window_sec):
    """Gruppi con un collegamento nuovo o cresciuto, un rifiuto o un blocco
    negli ultimi `window_sec` secondi: [{"cids": [...], "titles": massimo in
    comune, "last": epoch, "denied": job negati nella finestra,
    "blocked_until": epoch o 0}]."""
    if mode() == "off":
        return []
    now = time.time()
    d = _DOC.read()
    links = _live_links(d, now)
    blocked = _recent(d["blocked"], now, block_days()) if mode() == "on" and block_days() else {}
    out, seen = [], set()
    for k in links:
        if k["a"] in seen:
            continue
        cids = _group(links, k["a"])
        seen |= cids
        mine = [x for x in links if x["a"] in cids]
        last = max(_epoch(x["last"]) for x in mine)
        denied = sum(len(_recent(d["denied"].get(c, {}), now, window_sec / _DAY_SEC))
                     for c in cids)
        since = max((_epoch(t) for c, t in blocked.items() if c in cids), default=0.0)
        if denied or max(last, since) >= now - window_sec:
            out.append({"cids": sorted(cids), "last": last, "denied": denied,
                        "blocked_until": since + block_days() * _DAY_SEC if since else 0,
                        "titles": max(int(x.get("titles") or 0) for x in mine)})
    return sorted(out, key=lambda g: -g["last"])
