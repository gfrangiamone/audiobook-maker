"""free_catalog — catalogo degli audiolibri gratuiti (`/free-audiobooks/`).

Spec: docs/superpowers/specs/2026-11-04-catalogo-audiolibri-gratuiti-design.md.
Il catalogo pubblico e' un JSON per lingua scritto dal repo privato
`abm-free-catalog` (`catalog/<lang>.json`, con `schema_version`): qui lo si
legge dal bucket privato `ABM_FREE_CATALOG_BUCKET` (chiave
`catalog/<lang>.json`, con le credenziali R2 di `storage_backend`) o, in
sviluppo, da `ABM_FREE_CATALOG_SOURCE` (percorso o URL con `{lang}`); lo si
valida, lo si tiene in cache e si costruiscono le pagine sulla shell
pubblica e le voci della sitemap. Senza nessuna delle due il catalogo e'
spento e le route rispondono 404.

I file (M4B, anteprime, copertine) nel catalogo hanno URL relativi
`/free-audiobooks/files/<chiave>`: col bucket la route risponde 302 a un URL
firmato di R2, cosi' i byte non passano dal server (decisione utente
05/11/2026: il dominio dei file su Cloudflare richiederebbe di spostarvi il
DNS del sito).

Il catalogo non porta mai il nome di un fornitore: la voce e' un'etichetta
(`voice_label`), la produzione ha solo date, l'invito verso l'app porta il
libro e non l'id voce.

Non importa `audiobook_app`: il QR arriva come funzione dal chiamante.
"""
import html
import json
import os
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import i18n
import page_brand
import seo_ld
import storage_backend
from env_utils import env_int, env_str
from fileio import load_json, safe_filename
from og_image_data import og_image_url

SCHEMA_VERSION = 1
# Lingue del catalogo (spec §2): non coincidono con quelle del sito.
LANGS = page_brand.CATALOG_LANGS
# Nome di ogni lingua nella lingua stessa: il filtro dell'indice le elenca
# cosi', qualunque sia la lingua dell'interfaccia.
LANG_NAMES = {"it": "Italiano", "en": "English", "de": "Deutsch", "pt": "Português",
              "nl": "Nederlands", "es": "Español", "fr": "Français"}
# Token di condivisione permanente di un libro del catalogo (spec §7.6).
SHARE_PREFIX = "fc-"
PATH = "/free-audiobooks"
FILES_PATH = PATH + "/files"
STATUSES = ("published", "coming")
# Un libro resta "nuovo" (scaffale in cima all'indice) per NEW_DAYS giorni dalla
# pubblicazione (decisione utente 05/11/2026).
NEW_DAYS = 3
# Cache del redirect di un file verso R2: meno della durata dell'URL firmato
# (`ABM_S3_PRESIGN_TTL_SEC`, 6 h di default).
FILE_REDIRECT_MAX_AGE = 3600
# Cache dell'elenco per la ricerca dell'app (`app_index`): il catalogo
# cambia di rado e la cache lato server dura gia' `ABM_FREE_CATALOG_TTL_SEC`.
APP_INDEX_MAX_AGE = 600
# Una scheda che la copia in memoria non conosce puo' essere appena pubblicata:
# se la copia ha piu' di questi secondi si rilegge subito, senza aspettare il
# TTL. Il minimo tiene a bada i bot che provano indirizzi a caso.
MISS_RELOAD_SEC = 30
# Chiavi del bucket servibili su /free-audiobooks/files/ (quelle che scrive
# catalog_cli): nient'altro si firma.
_FILE_KEY_RE = re.compile(r"^(m4b/[a-z]{2}/[a-z0-9-]+\.m4b|preview/[a-z]{2}/[a-z0-9-]+\.m4a"
                          r"|covers/[a-z]{2}/[a-z0-9-]+\.jpg)$")

# Banner fisso in fondo all'indice (richiesta utente 18/11/2026): CityPulse ha
# una versione per lingua su `/<lang>/`; la radice sceglie da se'.
CITYPULSE_URL = "https://citypulse.center"
CITYPULSE_LANGS = ("it", "en", "fr", "de", "es", "pt", "nl", "da")

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_BOOK_ID_RE = re.compile(r"^[a-z]{2}-[a-z0-9]+(?:-[a-z0-9]+)*$")
# URL usabili dentro attributi HTML e `url()` CSS: niente spazi, virgolette,
# parentesi o backslash (un URL del catalogo non ne ha mai bisogno).
_URL_RE = re.compile(r"""^(https?://|/)[^\s"'()<>\\]+$""")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
# Lettere latine accentate comprese: ci sono voci VoxCPM come pt-BR/Patrícia
# (08/11/2026, il catalogo portoghese non si pubblicava). Voci pocket dal
# 14/11/2026 (Moby Dick, pocket:v1:it-IT/Bruno), voci fish dal 15/12/2026
# (fish:s3pro:it-IT/Alessia).
_VOICE_RE = re.compile(r"^(gemini|voxcpm|pocket|fish):[A-Za-z0-9À-ÖØ-öø-ſ:_/.-]+$")

# Licenze del testo come le scrive la produzione del catalogo, in italiano
# (abm-free-catalog: `catalog_cli.GUTENBERG_LICENSE`,
# `tools/produce.WIKISOURCE_LICENSE`) -> chiave di `licenses` in
# i18n/free_catalog.json. Le schede in altre lingue le mostravano in italiano
# (12/11/2026); una licenza fuori da qui resta com'e'.
_LICENSE_KEYS = {
    "pubblico dominio (testo di Project Gutenberg, senza la licenza e il marchio)": "gutenberg",
    "pubblico dominio (trascrizione di Wikisource, CC BY-SA 3.0)": "wikisource",
}

_lock = threading.Lock()
# lingua -> (sorgente, istante di lettura, libri validi o None)
_cache = {}


# --- lettura e validazione ---------------------------------------------------

def files_bucket():
    """Bucket privato del catalogo, se configurato e con R2 attivo."""
    bucket = env_str("ABM_FREE_CATALOG_BUCKET")
    return bucket if bucket and storage_backend.is_enabled() else ""


def _source(lang):
    tpl = env_str("ABM_FREE_CATALOG_SOURCE")
    if tpl:
        return tpl.replace("{lang}", lang)
    bucket = files_bucket()
    return f"r2://{bucket}/catalog/{lang}.json" if bucket else ""


_ILLEGGIBILE = object()


def _fetch(src):
    if src.startswith("r2://"):
        bucket, _, key = src[len("r2://"):].partition("/")
        raw = storage_backend.get_bytes(key, bucket=bucket)
        if raw is None:
            return None                 # lingua senza ancora il suo file
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError:
            raise ValueError("JSON illeggibile") from None
    if src.startswith(("http://", "https://")):
        with urllib.request.urlopen(src, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    if not os.path.exists(src):
        return None                     # lingua senza ancora il suo file
    doc = load_json(src, _ILLEGGIBILE)
    if doc is _ILLEGGIBILE:
        raise ValueError("JSON illeggibile")
    return doc


def _num(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _url(value):
    v = _text(value)
    return v if _URL_RE.match(v) else ""


def _dict(value):
    return value if isinstance(value, dict) else {}


def _valid_file(f):
    """File pubblicato: URL, durata positiva, capitoli dentro il file; i dati
    tecnici (formato, bitrate, checksum) e l'anteprima sono facoltativi.
    L'anteprima e' un file a parte (i primi minuti): sul web si ascolta solo
    quella, il libro intero va nell'app o si scarica."""
    f = _dict(f)
    url, duration = _url(f.get("url")), _num(f.get("duration_s"))
    if not url or not duration or duration <= 0:
        return None
    chapters = []
    for ch in f.get("chapters") or []:
        start = _num(ch.get("start_s")) if isinstance(ch, dict) else None
        if start is None or start < 0 or start >= duration:
            continue
        chapters.append({"title": _text(ch.get("title")), "start_s": float(start)})
    chapters.sort(key=lambda c: c["start_s"])
    sha = _text(f.get("sha256")).lower()
    preview_url, preview_s = _url(f.get("preview_url")), _num(f.get("preview_s"))
    if not preview_url or not preview_s or preview_s <= 0:
        preview_url, preview_s = "", 0
    return {"url": url, "duration_s": float(duration), "bytes": int(_num(f.get("bytes")) or 0),
            "preview_url": preview_url, "preview_s": float(preview_s),
            "chapters": chapters, "format": _text(f.get("format")) or "M4B",
            "codec": _text(f.get("codec")), "bitrate_kbps": _num(f.get("bitrate_kbps")),
            "sample_rate": _num(f.get("sample_rate")), "channels": _num(f.get("channels")),
            "sha256": sha if _SHA_RE.match(sha) else ""}


def _valid_book(b):
    """Libro normalizzato, o None se manca un campo indispensabile."""
    if not isinstance(b, dict):
        return None
    book_id, slug, title = _text(b.get("book_id")), _text(b.get("slug")), _text(b.get("title"))
    author = _dict(b.get("author"))
    status = _text(b.get("status")) or "published"
    if not (_BOOK_ID_RE.match(book_id) and _SLUG_RE.match(slug) and title
            and _text(author.get("name")) and status in STATUSES):
        return None
    translator, cover = _dict(b.get("translator")), _dict(b.get("cover"))
    rights, production = _dict(b.get("rights")), _dict(b.get("production"))
    out = {"book_id": book_id, "slug": slug, "title": title, "status": status,
           "author": {"name": _text(author.get("name")), "born": _num(author.get("born")),
                      "died": _num(author.get("died")),
                      "sex": _text(author.get("sex")) if author.get("sex") in ("f", "m") else ""},
           "translator": ({"name": _text(translator.get("name")), "died": _num(translator.get("died")),
                           "sex": _text(translator.get("sex")) if translator.get("sex") in ("f", "m") else ""}
                          if _text(translator.get("name")) else None),
           "first_published": _num(b.get("first_published")),
           "chars": _num(b.get("chars")),
           "est_duration_s": _num(b.get("est_duration_s")),
           "description": _text(b.get("description")),
           "voice_label": _text(b.get("voice_label")),
           # Voce del libro, per l'invito: la SPA la preseleziona da ?voice=.
           "voice_id": _text(b.get("voice_id")) if _VOICE_RE.match(_text(b.get("voice_id"))) else "",
           # Modello TTS di ABM che ha letto il libro ("Gemini 3.8"), scritto
           # dalla produzione del catalogo: la scheda lo mostra accanto alla voce.
           "voice_model": _text(b.get("voice_model")),
           # Attribuzione richiesta dalla licenza del modello che ha letto il
           # libro ("Built with Fish Audio" per Drama 3), mostrata cosi' com'e'.
           "credits": _text(b.get("credits")),
           "cover": {"url": _url(cover.get("url")), "thumb": _url(cover.get("thumb"))},
           "source": {**{k: _text(_dict(b.get("source")).get(k)) for k in ("site", "license", "edition")},
                      # pagina di lettura e file dell'ebook di origine (EPUB)
                      **{k: _url(_dict(b.get("source")).get(k)) for k in ("url", "ebook_url")}},
           "rights": {k: rights.get(k) for k in ("eu_pd", "us_pd") if isinstance(rights.get(k), bool)},
           "production": {"generated_at": _text(production.get("generated_at"))},
           "published_at": _text(b.get("published_at"))}
    if status == "published":
        out["file"] = _valid_file(b.get("file"))
        if out["file"] is None:
            return None
    return out


def validate(doc, lang):
    """Libri validi del documento; ValueError se schema o lingua non tornano.
    Un libro malformato si scarta da solo, non fa cadere il catalogo."""
    if not isinstance(doc, dict) or doc.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("schema_version assente o non supportata")
    if doc.get("lang") != lang:
        raise ValueError(f"lingua del documento {doc.get('lang')!r} invece di {lang!r}")
    seen, books = set(), []
    for raw in doc.get("books") or []:
        b = _valid_book(raw)
        if b and b["slug"] not in seen:
            seen.add(b["slug"])
            books.append(b)
    return books


def invalidate_cache():
    with _lock:
        _cache.clear()


def books(lang, max_age=None):
    """Libri del catalogo di `lang` (pubblicati e in arrivo), o None se il
    catalogo e' spento o non ancora leggibile. Un errore di lettura tiene
    l'ultima copia valida fino al prossimo tentativo (`ABM_FREE_CATALOG_TTL_SEC`).
    `max_age` accetta solo una copia piu' giovane di cosi', in secondi."""
    if lang not in LANGS:
        return None
    src = _source(lang)
    if not src:
        return None
    ttl = env_int("ABM_FREE_CATALOG_TTL_SEC", 600, floor=0)
    if max_age is not None:
        ttl = min(ttl, max_age)
    now = time.monotonic()
    with _lock:
        hit = _cache.get(lang)
    if hit and hit[0] == src and now - hit[1] < ttl:
        return hit[2]
    previous = hit[2] if hit and hit[0] == src else None
    try:
        doc = _fetch(src)
        # Una lingua senza ancora il suo file (pilota a lingue scaglionate) e'
        # normale, non un errore da loggare: l'indice unico la salta.
        loaded = None if doc is None else validate(doc, lang)
    except urllib.error.HTTPError as e:
        if e.code != 404:
            print(f"[free_catalog] catalogo {lang} non letto da {src}: {e}")
        loaded = previous if e.code != 404 else None
    except Exception as e:
        print(f"[free_catalog] catalogo {lang} non letto da {src}: {e}")
        loaded = previous
    with _lock:
        _cache[lang] = (src, now, loaded)
    return loaded


def _published(lang, max_age=None):
    return [b for b in books(lang, max_age) or [] if b["status"] == "published"]


def all_books():
    """[(lingua, libro)] di tutti i cataloghi leggibili, o None se nessuno lo e'."""
    out, letto = [], False
    for lang in LANGS:
        items = books(lang)
        if items is None:
            continue
        letto = True
        out.extend((lang, b) for b in items)
    return out if letto else None


def preset_lang(candidates):
    """Lingua da preimpostare nel filtro del catalogo: la prima candidata (la
    lingua dell'interfaccia) con almeno un libro, pubblicato o in arrivo;
    "" = tutte le lingue (richiesta utente 06/11/2026)."""
    for c in candidates:
        c = i18n.norm_lang(c)
        if c in LANGS and books(c):
            return c
    return ""


def book(lang, slug):
    """Libro pubblicato di `lang` con quello slug, o None. Uno slug sconosciuto
    fa rileggere il catalogo (`MISS_RELOAD_SEC`): «I ragazzi di via Paal»,
    aperto due minuti dopo la pubblicazione, dava 404 (23/12/2026)."""
    for max_age in (None, MISS_RELOAD_SEC):
        found = next((b for b in _published(lang, max_age) if b["slug"] == slug), None)
        if found or not _SLUG_RE.match(slug):
            return found
    return None


def share_token(b):
    return SHARE_PREFIX + b["book_id"]


def book_for_share_token(token):
    """Libro pubblicato del token `fc-<book_id>`, o None."""
    if not isinstance(token, str) or not token.startswith(SHARE_PREFIX):
        return None
    book_id = token[len(SHARE_PREFIX):]
    return next((b for b in _published(book_id[:2]) if b["book_id"] == book_id), None)


def file_name(b):
    """Nome del file scaricato: "<Titolo> - <Autore>.m4b" con la regola unica
    dei nomi file degli output audio (`fileio.safe_filename`)."""
    return safe_filename(f"{b['title']} - {b['author']['name']}", replacement=" ") + ".m4b"


def download_path(lang, b):
    return f"{PATH}/dl/{lang}/{b['slug']}.m4b"


def local_files_dir():
    """Cartella locale che fa le veci del bucket in sviluppo
    (`ABM_FREE_CATALOG_FILES_DIR`, servita su `/free-audiobooks/files/`).
    Vuota in produzione: i file stanno sul bucket (`bucket_file_url`)."""
    return env_str("ABM_FREE_CATALOG_FILES_DIR")


def bucket_file_url(key, download_name=None):
    """URL firmato di un file del catalogo sul bucket, o None se il bucket
    non c'e' o la chiave non e' una di quelle che scrive catalog_cli."""
    bucket = files_bucket()
    if not bucket or not _FILE_KEY_RE.match(key or ""):
        return None
    return storage_backend.presigned_get_url(key, download_name=download_name, bucket=bucket)


def file_redirect_url(b):
    """Dove mandare lo scaricamento del libro (pagina e app): l'URL firmato
    sul bucket, col nome "<Titolo> - <Autore>.m4b", se il file e' una sua
    chiave; altrimenti l'URL del catalogo com'e' (sviluppo, URL assoluti)."""
    url = b["file"]["url"]
    key = url[len(FILES_PATH) + 1:] if url.startswith(FILES_PATH + "/") else ""
    return (key and bucket_file_url(key, download_name=file_name(b))) or url


def app_index():
    """Libri pubblicati di tutte le lingue in forma leggera, per la ricerca
    dell'app mobile (`/api/free-catalog/books`), o None se il catalogo e'
    spento. L'app filtra in locale e scarica col link di condivisione
    `/s/<share_token>`; copertina e scheda restano relative al server, come
    nelle pagine."""
    items = all_books()
    if items is None:
        return None
    return [{"book_id": b["book_id"], "lang": lang, "title": b["title"],
             "author": b["author"]["name"],
             "duration_s": b["file"]["duration_s"], "bytes": b["file"]["bytes"],
             "cover": b["cover"]["thumb"] or b["cover"]["url"],
             "page": f"{PATH}/{lang}/{b['slug']}/",
             "share_token": share_token(b)}
            for lang, b in items if b["status"] == "published"]


def absolute_url(url, base_url):
    """URL assoluto per og:image e JSON-LD: i file del catalogo sono relativi."""
    return base_url + url if url.startswith("/") else url


def sitemap_entries(base_url):
    """(loc, lastmod, priority) per l'indice di ogni lingua attiva e per ogni
    libro pubblicato. I libri in arrivo non hanno pagina e restano fuori."""
    out = []
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if all_books():
        out.append((f"{base_url}{PATH}/", today, "0.8"))
    for lang in LANGS:
        items = books(lang)
        if not items:
            continue
        pubs = [b for b in items if b["status"] == "published"]
        dates = [b["published_at"] for b in pubs if b["published_at"]]
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        out.append((f"{base_url}{PATH}/{lang}/", max(dates) if dates else today, "0.7"))
        out.extend((f"{base_url}{PATH}/{lang}/{b['slug']}/", b["published_at"] or today, "0.6")
                   for b in pubs)
    return out


def llms_section(base_url, sample=6):
    """Sezione Markdown del catalogo per /llms.txt: una riga per lingua con il
    numero di audiolibri pubblicati e i primi `sample` titoli. Vuota se non
    c'e' nessun libro pubblicato."""
    lines = []
    for lang in LANGS:
        pubs = _published(lang)
        if not pubs:
            continue
        titles = "; ".join(f"{b['title']} ({b['author']['name']})" for b in pubs[:sample])
        lines.append(f"- [{LANG_NAMES.get(lang, lang)} ({lang})]({base_url}{PATH}/{lang}/): "
                     f"{len(pubs)} audiobooks, e.g. {titles}.")
    if not lines:
        return ""
    return page_brand.render_page("llms_catalog.txt", {"__P0__": base_url, "__P1__": "\n".join(lines)})


# --- presentazione -----------------------------------------------------------

def _t(lang):
    return i18n.pick(i18n.load("free_catalog"), lang)


# Nome di ogni lingua dell'interfaccia nella lingua stessa (selettore della pagina).
UI_LANG_NAMES = {"it": "Italiano", "en": "English", "fr": "Français", "es": "Español",
                 "de": "Deutsch", "zh": "中文", "hi": "हिन्दी", "pt": "Português", "nl": "Nederlands"}


def ui_langs():
    """Lingue in cui le pagine del catalogo hanno tutti i testi (i18n/free_catalog.json,
    stesse chiavi dell'inglese): solo queste si offrono nel selettore."""
    texts = i18n.load("free_catalog")
    need = set(texts.get("en") or {})
    return [l for l in UI_LANG_NAMES if need and need <= set(texts.get(l) or {})]


def ui_lang(requested, fallback):
    """Lingua dell'interfaccia: la prima di `requested` (?lang, cookie) che ha i
    testi, altrimenti `fallback` (lingua del libro o del browser)."""
    ok = ui_langs()
    return next((l for l in requested if l in ok), fallback)


def _ui_switch(current, path, t):
    """Selettore della lingua della pagina: link `?lang=` (senza JS: la rotta
    mette la scelta nel cookie della SPA e risponde 301 all'URL pulito).
    `nofollow`: i link portano a un redirect, non a pagine da scansionare.
    Vuoto con una sola lingua."""
    langs = ui_langs()
    if len(langs) < 2:
        return ""
    current_attr = ' aria-current="true"'
    items = "".join(
        f'<li><a href="{_esc(path)}?lang={l}" rel="nofollow" hreflang="{l}" lang="{l}"'
        f'{current_attr if l == current else ""}>{_esc(UI_LANG_NAMES[l])}</a></li>'
        for l in langs)
    return (f'<details class="fc-uilang"><summary title="{_esc(t["ui_lang_label"])}">'
            '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/>'
            '<path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/></svg>'
            f'{_esc(current.upper())}</summary><ul>{items}</ul></details>')


def _esc(value):
    return html.escape(str(value or ""), quote=True)


def _duration(seconds, t):
    minutes = max(1, int(seconds / 60.0 + 0.5))
    hours, minutes = divmod(minutes, 60)
    if hours:
        return t["duration_h"].format(h=hours, m=minutes)
    return t["duration_m"].format(m=minutes)


def _size(n_bytes, t):
    return t["size_mb"].format(mb=max(1, int(n_bytes / 1_000_000 + 0.5))) if n_bytes else ""


def _number(n, t):
    return f"{int(n):,}".replace(",", t["thousands_sep"])


def _date(iso, t):
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", iso or "")
    return t["date_fmt"].format(y=m.group(1), m=m.group(2), d=m.group(3)) if m else ""


def _years(person):
    """"1840–1922" solo con entrambe le date: la sola data di morte, da
    sola, si legge male (e nell'elenco non compare)."""
    born, died = person.get("born"), person.get("died")
    return f"{int(born)}–{int(died)}" if born and died else ""


def _life(person, t):
    """Anni per la scheda: intervallo, o la sola morte detta per esteso."""
    if _years(person):
        return _years(person)
    key = "died_in_f" if person.get("sex") == "f" else "died_in"
    return t[key].format(y=int(person["died"])) if person.get("died") else ""


def _paragraphs(text):
    return "\n".join(f"<p>{_esc(p.strip())}</p>" for p in text.split("\n\n") if p.strip())


def _initials(title):
    words = [w for w in re.split(r"[\s,.;:'’\-]+", title) if w[:1].isalpha()]
    return "".join(w[0].upper() for w in words[:2]) or title[:1].upper()


def _cover_img(b, *, size, cls, thumb=False, lazy=True):
    """Copertina come `<img>`; senza immagine un riquadro con le iniziali."""
    src = (b["cover"]["thumb"] if thumb else "") or b["cover"]["url"]
    if not src:
        return f'<div class="{cls} fc-noimg" aria-hidden="true">{_esc(_initials(b["title"]))}</div>'
    loading = ' loading="lazy" decoding="async"' if lazy else ' fetchpriority="high"'
    return (f'<img class="{cls}" src="{_esc(src)}" alt="" width="{size}" height="{size}"{loading}>')


def _hm(seconds):
    """Durata compatta ore:minuti ("3:30") per elenco e scaffale."""
    minutes = max(1, int(seconds / 60.0 + 0.5))
    return f"{minutes // 60}:{minutes % 60:02d}"


def _book_hm(b):
    """Durata reale del libro pubblicato, stima ("~5:20") per quello in arrivo."""
    if b["status"] == "published":
        return _hm(b["file"]["duration_s"])
    return f"~{_hm(b['est_duration_s'])}" if b["est_duration_s"] else ""


def _lang_pill(lang, t):
    """Lingua di lettura del libro, ben visibile nell'indice multilingua: nome
    della lingua nella lingua stessa (come nel filtro) con un altoparlante.
    La durata resta leggera accanto all'autore (preferenza utente 05/11/2026)."""
    name = _esc(LANG_NAMES.get(lang, lang))
    return (f'<span class="fc-lang" title="{_esc(t["reading_lang"])}: {name}">'
            '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M11 5 6 9H3v6h3l5 4z"/>'
            '<path d="M15.5 8.5a5 5 0 0 1 0 7"/><path d="M18.5 5.5a9 9 0 0 1 0 13"/></svg>'
            f'{name}</span>')


def _card(lang, b, t):
    published = b["status"] == "published"
    title = _esc(b["title"])
    if published:
        title = f'<a href="{PATH}/{lang}/{_esc(b["slug"])}/">{title}</a>'
    return page_brand.render_page("free_catalog_card.html", {
        "__STATUS__": _esc(b["status"]),
        "__LANG__": _esc(lang), "__LANG_PILL__": _lang_pill(lang, t),
        "__SEARCH__": _esc(f"{b['title']} {b['author']['name']}".lower()),
        "__COVER__": _cover_img(b, size=72, cls="fc-thumb", thumb=True),
        "__TITLE__": title,
        "__AUTHOR__": _esc(b["author"]["name"]),
        "__DURATION__": _esc(_book_hm(b)),
        "__DURATION_LABEL__": _esc(t["duration_label"] if published else t["duration_est_label"]),
        # "Novita'" per i libri usciti da meno di NEW_DAYS giorni, "In arrivo"
        # per quelli annunciati; un libro disponibile da tempo non ha badge
        # (decisione utente 05/11/2026: "Disponibile" diceva poco).
        "__BADGE__": _badge(t["badge_new"] if is_new(b) else "" if published else t["badge_coming"]),
    })


def _published_day(b):
    try:
        return datetime.strptime((b.get("published_at") or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def is_new(b, today=None):
    """Pubblicato negli ultimi NEW_DAYS giorni; una data illeggibile o futura no."""
    day = _published_day(b)
    today = today or datetime.now(timezone.utc).date()
    return b["status"] == "published" and day is not None and today - timedelta(days=NEW_DAYS) <= day <= today


def new_books(items, today=None):
    """Libri pubblicati negli ultimi NEW_DAYS giorni [(lingua, libro)], dal piu' recente."""
    fresh = [(lang, b) for lang, b in items if is_new(b, today)]
    return sorted(fresh, key=lambda x: _published_day(x[1]), reverse=True)


def _badge(text):
    return f'<span class="fc-badge">{_esc(text)}</span>' if text else ""


def _shelf(items, t, title, short=None):
    """Scaffale orizzontale di libri pubblicati [(lingua, libro)] ('' se non ce ne sono).
    `short`, se c'e', e' il titolo che si legge su telefono al posto di `title`."""
    if not items:
        return ""
    heading = _esc(title)
    if short:
        # La forma breve sta in un attributo e la scrive il CSS: nel testo
        # della pagina i due titoli di fila si leggevano come uno solo.
        heading = (f'<span class="fc-wide">{heading}</span>'
                   f'<span class="fc-narrow" data-short="{_esc(short)}"></span>')
    cards = "\n".join(page_brand.render_page("free_catalog_shelf_item.html", {
        "__HREF__": f"{PATH}/{lang}/{_esc(b['slug'])}/", "__LANG__": _esc(lang),
        "__LANG_PILL__": _lang_pill(lang, t),
        "__COVER__": _cover_img(b, size=176, cls="fc-shelf-cover"),
        "__TITLE__": _esc(b["title"]), "__AUTHOR__": _esc(b["author"]["name"]),
        "__DURATION__": _esc(_book_hm(b)), "__DURATION_LABEL__": _esc(t["duration_label"]),
    }) for lang, b in items)
    return page_brand.render_page("free_catalog_shelf.html", {
        "__TITLE__": heading, "__ITEMS__": cards,
        "__PREV__": _esc(t["shelf_prev"]), "__NEXT__": _esc(t["shelf_next"]),
    })


def _chips(values):
    return "".join(f"<li>{_esc(v)}</li>" for v in values if v)


def _site_links(app):
    """Se la pagina puo' portare al resto del sito. Nell'app iOS no: li' i
    tocchi verso la home e verso i file sono ignorati di proposito (App Store
    3.1.1, `webPremiumEntryVisible` nell'app) e i bottoni sembravano rotti."""
    return app != "ios"


def _header(ui, t, path, app="", back=""):
    """Testata fissa delle pagine: marchio e bottone verso la home di Audiobook
    Maker sempre a portata di mano (prima c'erano il percorso in piccolo e
    l'invito in fondo all'elenco, a 7.700 px su telefono), con la lingua.
    `back` e' l'indirizzo della freccia di ritorno al catalogo: nell'app iOS,
    che non ha un tasto indietro, e' l'unico modo di tornare all'elenco."""
    label = _esc(t["back"].lstrip("← "))
    return page_brand.render_page("free_catalog_header.html", {
        "__CLASS__": " fc-inapp" if app else "",
        "__BACK__": (f'<a class="fc-head-back" href="{_esc(back)}" aria-label="{label}" title="{label}">'
                     '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 6l-6 6 6 6"/></svg></a>'
                     if back else ""),
        "__BRAND__": page_brand.brand_bar(page_brand.LOGO_SVG, "Audiobook Maker",
                                          "/" if _site_links(app) else ""),
        "__CTA__": (f'<a class="fc-btn fc-btn-primary fc-head-cta" href="/?utm_source=catalog&amp;'
                    f'utm_campaign=header">{_esc(t["home_btn"])}</a>' if _site_links(app) else ""),
        "__TOOLS__": _ui_switch(ui, path, t),
    })


def _cta(t, key, href, app):
    """Riquadro d'invito a usare Audiobook Maker (testi `<key>_title/_text/_button`)."""
    if not _site_links(app):
        return ""
    return page_brand.render_page("free_catalog_cta.html", {
        "__TITLE__": _esc(t[key + "_title"]), "__TEXT__": _esc(t[key + "_text"]),
        "__HREF__": _esc(href), "__BTN__": _esc(t[key + "_button"]),
    })


def _footer(t, app=""):
    link = f' <a href="/">{_esc(t["footer_link"])}</a>' if _site_links(app) else ""
    return f'<p>{_esc(t["footer"])}{link}</p>'


def _promo(href, brand, text, link, label, hreflang="", lang=""):
    """Banner basso a sviluppo orizzontale verso un altro sito: marchio, una
    riga di testo e l'invito, tutto dentro un solo link; `label` e' la
    scritta piccola sulla cornice che lo dichiara pubblicita'. `brand` e'
    HTML gia' pronto (logo o nome con l'escape fatto dal chiamante); `lang`
    e' la lingua del testo quando non e' quella della pagina."""
    return page_brand.render_page("free_catalog_promo.html", {
        "__LANG__": f' lang="{_esc(lang)}"' if lang else "", "__LABEL__": _esc(label),
        "__HREF__": _esc(href), "__HREFLANG__": f' hreflang="{_esc(hreflang)}"' if hreflang else "",
        "__BRAND__": brand, "__TEXT__": _esc(text), "__LINK__": _esc(link),
    })


# Logo di CityPulse come sul suo sito: simbolo e nome a due pesi.
_CITYPULSE_LOGO = ('<img src="/static/img/citypulse.svg" alt="" width="36" height="36">'
                   '<span class="fc-cp"><i>city</i><b>pulse</b></span>')


def _citypulse_promo(catalog_lang, t):
    """Invito a CityPulse: testo nella lingua dell'interfaccia (`t`), link alla
    versione del sito nella lingua del catalogo; senza una versione in quella
    lingua, la radice."""
    lang = catalog_lang if catalog_lang in CITYPULSE_LANGS else ""
    href = f"{CITYPULSE_URL}/{lang}/" if lang else f"{CITYPULSE_URL}/"
    return _promo(href, _CITYPULSE_LOGO, t["promo_citypulse_text"], t["promo_citypulse_link"],
                  t["promo_label"], lang)


# Banner dei libri italiani (richiesta utente 18/11/2026): prodotti con sito e
# pubblico solo italiani, quindi testo in italiano qualunque sia la lingua
# dell'interfaccia (i18n/free_catalog_promos.json); su ogni pagina ne esce uno
# solo (`_it_promo`). (chiave, sito, logo)
_IT_PROMOS = (
    ("babel", "https://babel.nextsw.it/",
     '<img class="fc-promo-chip" src="/static/img/promo-babel.png" alt="" width="61" height="36">'
     '<b class="fc-promo-name">BABEL</b>'),
    ("timewise", "https://www.timewise.it/",
     '<img class="fc-promo-chip" src="/static/img/promo-timewise.svg" alt="" width="102" height="36">'),
    ("vigilio", "https://www.vigilio.eu/",
     '<img class="fc-promo-chip" src="/static/img/promo-vigilio.png" alt="" width="101" height="36">'),
)


def _it_promo():
    """Il banner di un libro italiano: uno solo dei prodotti, estratto a sorte
    a ogni visita, cosi' ruotano su tutti i libri (richiesta utente 18/11/2026:
    mai insieme)."""
    t = i18n.pick(i18n.load("free_catalog_promos"), "it", fallback="it")
    key, href, logo = random.choice(_IT_PROMOS)
    return _promo(href, logo, t[f"{key}_text"], t[f"{key}_link"], t["promo_label"], "it", "it")


def _css():
    return page_brand.page_template("free_catalog.css")


def _lang_ok(lang):
    return lang if lang in i18n.LANGS else None


def _lang_options(langs, preset, t):
    """Opzioni del filtro per lingua; `data-short` e' l'etichetta che il JS
    mette nella casella su schermi stretti (free_catalog.js)."""
    opts = [f'<option value="" data-short="{_esc(t["lang_all_short"])}"'
            f'{" selected" if not preset else ""}>{_esc(t["lang_all"])}</option>']
    opts += [f'<option value="{l}" data-short="{l.upper()}"{" selected" if l == preset else ""}>'
             f'{_esc(LANG_NAMES[l])}</option>' for l in langs]
    return "".join(opts)


def _catalog_html(ui_lang, base_url, *, preset, canonical_path, path=None, promo_lang="", app=""):
    """L'indice del catalogo: tutti i libri di tutte le lingue, con ricerca e
    filtri (stato, lingua). `preset` e' la lingua gia' scelta nel filtro ("" =
    tutte); senza JS si vede la lista intera. None se il catalogo e' spento.
    `promo_lang` e' la lingua del catalogo per il link del banner in fondo
    (la pagina per lingua passa la sua); senza, quella del filtro e poi
    quella dell'interfaccia. `app` e' la piattaforma dell'app che mostra la
    pagina nella sua WebView, vuota nel browser."""
    items = all_books()
    if items is None:
        return None
    t = _t(ui_lang)
    canonical = f"{base_url}{canonical_path}"
    pubs = [(l, b) for l, b in items if b["status"] == "published"]
    fresh = new_books(items)
    in_preset = [(l, b) for l, b in items if not preset or l == preset]
    art = [b for l, b in sorted(in_preset, key=lambda x: x[1]["status"] != "published")
           if b["cover"]["url"]][:3]
    langs = [l for l in LANGS if any(l == x for x, _ in items)]
    body = page_brand.render_page("free_catalog_hub.html", {
        "__KICKER__": _esc(t["hub_kicker"]), "__H1__": _esc(t["hub_h1"]),
        "__INTRO__": _esc(t["hub_intro"]),
        "__CHIPS__": _chips([t["hub_count"].format(n=len(pubs), total=len(items)),
                             t["chip_m4b"], t["chip_free"]]),
        "__HERO_COVERS__": "".join(_cover_img(b, size=200, cls="fc-hero-cover", lazy=False) for b in art),
        "__SHELF__": _shelf(fresh, t, t["shelf_new"], t["shelf_new_short"]),
        "__STEP1_T__": _esc(t["step1_title"]), "__STEP1__": _esc(t["step1"]),
        "__STEP2_T__": _esc(t["step2_title"]), "__STEP2__": _esc(t["step2"]),
        "__STEP3_T__": _esc(t["step3_title"]), "__STEP3__": _esc(t["step3"]),
        "__ALL_TITLE__": _esc(t["all_title"]),
        "__SEARCH_LABEL__": _esc(t["search_label"]), "__SEARCH_PH__": _esc(t["search_placeholder"]),
        "__LANG_LABEL__": _esc(t["filter_lang"]), "__LANG_OPTIONS__": _lang_options(langs, preset, t),
        "__F_ALL__": _esc(t["filter_all"]), "__F_PUBLISHED__": _esc(t["filter_published"]),
        "__F_COMING__": _esc(t["filter_coming"]), "__EMPTY__": _esc(t["search_empty"]),
        # Con tutti i libri gia' disponibili il filtro per stato non filtra niente.
        "__F_HIDDEN__": " hidden" if len(pubs) == len(items) else "",
        "__LANG_ALL__": _esc(t["lang_all"]),
        "__CARDS__": "\n".join(_card(l, b, t) for l, b in items),
        "__CTA__": _cta(t, "cta", "/?utm_source=catalog&utm_campaign=hub", app),
        "__PROMO__": _citypulse_promo(promo_lang or preset or ui_lang, t),
    })
    # Le pagine per lingua sono alternative fra loro; x-default e' l'indice unico.
    alternates = page_brand.hreflang_links(
        lambda l: f"{base_url}{PATH}/{l}/", f"{base_url}{PATH}/", langs={l: l for l in langs})
    # L'elenco per i motori: i libri pubblicati della lingua della pagina
    # (tutti nell'indice unico), ognuno con l'URL della sua scheda.
    listed = [(f"{b['title']} - {b['author']['name']}", f"{base_url}{PATH}/{l}/{b['slug']}/")
              for l, b in pubs if not promo_lang or l == promo_lang]
    ld = [seo_ld.breadcrumb_ld([("Audiobook Maker", f"{base_url}/"), (t["crumb"], canonical)])]
    if listed:
        ld.append(seo_ld.item_list_ld(listed, name=t["hub_h1"]))
    head = page_brand.seo_head(
        desc=_esc(t["hub_desc"]), canonical=canonical, hreflang=alternates, og_type="website",
        og_title=_esc(t["hub_title"]), og_desc=_esc(t["hub_desc"]), og_url=canonical,
        og_image=og_image_url(base_url), lang=_lang_ok(ui_lang),
        ld=[seo_ld.ld_json(x) for x in ld])
    return page_brand.public_page(
        lang=ui_lang, title=_esc(t["hub_title"]), crumb=_esc(t["crumb"]), body=body,
        footer=_footer(t, app), head=head, css=_css(),
        header=_header(ui_lang, t, path or canonical_path, app), catalog=False)


def index_html(ui_lang, base_url, preset="", app=""):
    """L'indice unico (`/free-audiobooks/`) nella lingua dell'interfaccia, col
    filtro sulla lingua `preset` (vedi `preset_lang`)."""
    return _catalog_html(ui_lang, base_url, preset=preset if preset in LANGS else "", path=f"{PATH}/",
                         canonical_path=f"{PATH}/", app=app)


def hub_html(lang, base_url, ui=None, app=""):
    """Lo stesso indice per una lingua (`/free-audiobooks/<lang>/`): pagina a
    se' per i motori di ricerca. Il filtro parte sulla lingua dell'interfaccia
    (di default `lang`) se ha libri, altrimenti su tutte: con ?lang=nl i libri
    olandesi anche da /free-audiobooks/it/. None se la lingua non ha catalogo."""
    if lang not in LANGS or books(lang) is None:
        return None
    ui = ui or lang
    return _catalog_html(ui, base_url, preset=preset_lang([ui]), canonical_path=f"{PATH}/{lang}/",
                         promo_lang=lang, app=app)


def _voice_text(b, t, key):
    """La voce del libro con la forma `key`; col modello TTS se il catalogo lo
    dichiara (`<key>_model`: "Sulafat (voce sintetica TTS PREMIUM Gemini 3.8)")."""
    voice = b["voice_label"] or t["voice_default"]
    if b["voice_model"]:
        return t[key + "_model"].format(voice=voice, model=b["voice_model"])
    return t[key].format(voice=voice)


def _preview_html(b, t, app=""):
    """Anteprima ascoltabile sul web ('' se il catalogo non ne ha una). Dentro
    l'app il rimando al riquadro dell'app non serve."""
    f = b["file"]
    if not f["preview_url"]:
        return ""
    return page_brand.render_page("free_catalog_preview.html", {
        "__LABEL__": _esc(t["preview_title"]),
        "__VOICE__": _esc(_voice_text(b, t, "voice")),
        "__SRC__": _esc(f["preview_url"]),
        "__NOTE__": _esc(t["preview_note"].format(
            min=max(1, int(f["preview_s"] / 60 + 0.5)), duration=_duration(f["duration_s"], t))),
        "__APP_LINK__": "" if app else f'<a href="#fc-app">{_esc(t["preview_app_link"])}</a>',
    })


def _app_button(href, t, cls):
    """Il bottone che porta il libro nella libreria dell'app (solo telefono)."""
    return (f'<a class="fc-btn {cls}" href="{_esc(href)}"><svg viewBox="0 0 24 24" aria-hidden="true">'
            f'<rect x="7" y="2.5" width="10" height="19" rx="2.5"/><path d="M11 18.5h2"/></svg>'
            f'{_esc(t["app_library_btn"])}</a>')


def _file_button(lang, b, t, cls):
    """Il bottone che scarica il file M4B."""
    return (f'<a class="fc-btn {cls}" href="{_esc(download_path(lang, b))}"><svg viewBox="0 0 24 24" '
            'aria-hidden="true"><path d="M12 4v11"/><path d="m7 10 5 5 5-5"/><path d="M5 20h14"/></svg>'
            f'{_esc(t["download"])}</a>')


def _app_html(t, qr, app_href, stores_html):
    """Riquadro che invita all'app: QR dal computer, bottone dal telefono."""
    return page_brand.render_page("free_catalog_app.html", {
        "__APP_TITLE__": _esc(t["app_title"]), "__APP_TEXT__": _esc(t["app_text"]),
        "__APP_QR__": (f'<div class="fc-app-qr"><img src="{_esc(qr)}" alt="{_esc(t["app_qr_alt"])}" '
                       f'width="152" height="152"></div>' if qr else ""),
        "__APP_ACTION__": (_app_button(app_href, t, "fc-btn-primary") if app_href
                           else f'<p>{_esc(t["app_qr_hint"])}</p>' if qr else ""),
        "__APP_WIFI__": _esc(t["app_wifi"]), "__STORES__": stores_html,
    })


def _shelf_after(books, slug, n=8):
    """Gli `n` libri che seguono `slug` nell'elenco, a giro. Con i primi `n`
    fissi ogni scheda linkava gli stessi titoli e gli altri restavano col solo
    link dell'indice: 59 schede scoperte ma mai scansionate (Search Console,
    16/11/2026). A rotazione ogni scheda riceve link da altre `n`."""
    i = next((k for k, o in enumerate(books) if o["slug"] == slug), -1)
    return [o for o in books[i + 1:] + books[:max(i, 0)] if o["slug"] != slug][:n]


def _related_html(lang, b, t):
    others = [o for o in _published(lang)
              if o["slug"] != b["slug"] and o["author"]["name"] == b["author"]["name"]]
    if not others:
        return ""
    links = "".join(f'<li><a href="{PATH}/{lang}/{_esc(o["slug"])}/">{_esc(o["title"])}</a></li>'
                    for o in others[:6])
    return f'<section class="fc-related"><h2>{_esc(t["related"])}</h2><ul>{links}</ul></section>'


def _source_link(src):
    if not src["site"]:
        return ""
    if src["url"].startswith("https://"):
        return f'<a href="{_esc(src["url"])}" rel="noopener">{_esc(src["site"])}</a>'
    return _esc(src["site"])


def _license_text(src, t):
    """Licenza del testo nella lingua della pagina, se e' una di quelle note
    (`_LICENSE_KEYS`); altrimenti quella del catalogo."""
    return _dict(t["licenses"]).get(_LICENSE_KEYS.get(src["license"], "")) or src["license"]


def _ebook_html(b, t):
    """Riquadro con l'ebook da cui e' nato l'audiolibro: lettura online e,
    se c'e', il file EPUB. '' se la fonte non ha un URL."""
    src = b["source"]
    links = []
    if src["url"].startswith("https://"):
        links.append(f'<a class="fc-btn" href="{_esc(src["url"])}" rel="noopener">{_esc(t["ebook_read"])}</a>')
    if src["ebook_url"].startswith("https://"):
        links.append(f'<a class="fc-btn" href="{_esc(src["ebook_url"])}" rel="noopener">'
                     f'{_esc(t["ebook_epub"])}</a>')
    if not links:
        return ""
    text = t["ebook_text"].format(site=src["site"] or "—", license=_license_text(src, t) or "—")
    return (f'<section class="fc-ebook"><h2>{_esc(t["ebook_title"])}</h2><p>{_esc(text)}</p>'
            f'<div class="fc-ebook-links">{"".join(links)}</div></section>')


def _yes_no(value, t):
    return t["yes"] if value else t["no"]


def _scheda_html(lang, b, t):
    """Scheda dell'audiolibro: tutti i metadati pubblici, a gruppi. Solo
    righe con un valore; nessun dato del fornitore di sintesi."""
    f, src, rights = b["file"], b["source"], b["rights"]
    tr = b["translator"]
    quality = " · ".join(v for v in (
        t["kbps"].format(n=int(f["bitrate_kbps"])) if f["bitrate_kbps"] else "",
        t["khz"].format(n=f"{f['sample_rate'] / 1000:g}") if f["sample_rate"] else "",
        (t["mono"] if f["channels"] == 1 else t["stereo"]) if f["channels"] else "") if v)
    fmt = " · ".join(v for v in (f["format"], f["codec"].upper()) if v)
    sha = f["sha256"]
    groups = [
        (t["g_work"], [
            (t["m_title"], _esc(b["title"])),
            (t["m_author"], _esc(b["author"]["name"]) + (f" ({_esc(_life(b['author'], t))})"
                                                         if _life(b["author"], t) else "")),
            (t["m_first_published"], _esc(b["first_published"] and int(b["first_published"]))),
            (t["m_language"], _esc(_dict(t["lang_names"]).get(lang, lang))),
            (t["m_translator"], _esc(tr["name"]) + (f" ({_esc(_life(tr, t))})" if _life(tr, t) else "")
             if tr else ""),
            (t["m_chars"], _esc(t["chars_n"].format(n=_number(b["chars"], t))) if b["chars"] else ""),
        ]),
        (t["g_audio"], [
            (t["m_duration"], _esc(_duration(f["duration_s"], t))),
            (t["m_chapters"], _esc(len(f["chapters"]))),
            (t["m_format"], _esc(fmt)),
            (t["m_quality"], _esc(quality)),
            (t["m_size"], _esc(_size(f["bytes"], t))),
            (t["m_voice"], _esc(_voice_text(b, t, "voice_synthetic"))),
            (t["m_credits"], _esc(b["credits"])),
            (t["m_generated"], _esc(_date(b["production"]["generated_at"], t))),
            (t["m_published"], _esc(_date(b["published_at"], t))),
            (t["m_id"], f"<code>{_esc(b['book_id'])}</code>"),
            (t["m_sha"], f'<code title="{_esc(sha)}">{_esc(sha[:16])}…</code>' if sha else ""),
        ]),
        (t["g_rights"], [
            (t["m_source"], _source_link(src)),
            (t["m_ebook"], f'<a href="{_esc(src["ebook_url"])}" rel="noopener">{_esc(t["ebook_epub"])}</a>'
             if src["ebook_url"].startswith("https://") else ""),
            (t["m_edition"], _esc(src["edition"])),
            (t["m_license"], _esc(_license_text(src, t))),
            (t["m_pd_eu"], _esc(_yes_no(rights["eu_pd"], t)) if "eu_pd" in rights else ""),
            (t["m_pd_us"], _esc(_yes_no(rights["us_pd"], t)) if "us_pd" in rights else ""),
        ]),
    ]
    out = []
    for name, rows in groups:
        cells = "".join(f'<div><dt>{_esc(k)}</dt><dd>{v}</dd></div>' for k, v in rows if v)
        if cells:
            out.append(f'<div class="fc-sgroup"><h3>{_esc(name)}</h3><dl>{cells}</dl></div>')
    return "\n".join(out)


def book_html(lang, slug, base_url, qr_data_uri, *, app_url=None, stores_html="", ui=None, app=""):
    """Pagina di un libro pubblicato, o None. `qr_data_uri(text)` -> data URI
    PNG del QR (stringa vuota se non disponibile); `app_url(https_url)` -> il
    deep link dell'app per il telefono della richiesta, vuoto dal computer;
    `stores_html` sono i badge degli store, gia' pronti. Sul web solo
    l'anteprima: il libro intero si ascolta nell'app (o si scarica).

    Dal telefono il QR non serve: al suo posto il bottone "Scarica nella
    libreria", che apre l'app sul libro (o, su Android, la pagina degli store
    se l'app manca), come la pagina di download di ABM. Dentro l'app (`app`,
    la sua piattaforma) l'invito a installarla non c'e'."""
    b = book(lang, slug)
    if b is None:
        return None
    # Interfaccia nella lingua scelta dal visitatore (selettore, cookie) o in
    # quella del libro; il libro, i suoi link e i dati per i motori restano suoi.
    ui = ui or lang
    t = _t(ui)
    f = b["file"]
    canonical = f"{base_url}{PATH}/{lang}/{b['slug']}/"
    hub = f"{PATH}/{lang}/"
    token = share_token(b)
    share_url = f"{base_url}/s/{token}"
    app_href = app_url(share_url) if app_url else ""
    qr = "" if app_href else (qr_data_uri(share_url) or "")
    # L'invito apre ABM con la voce del libro gia' scelta (?voice=, spec §7.5)
    # e porta l'attribuzione al catalogo (utm_source=catalog -> abm_acq).
    cta_q = {"utm_source": "catalog", "utm_campaign": f"{lang}-{b['slug']}"}
    if b["voice_id"]:
        cta_q = {"voice": b["voice_id"], **cta_q}
    cta = "/?" + urllib.parse.urlencode(cta_q)
    more = _shelf_after(_published(lang), b["slug"])
    body = page_brand.render_page("free_catalog_book.html", {
        "__BACKDROP__": (f' style="--cover:url(\'{_esc(b["cover"]["url"])}\')"'
                         if b["cover"]["url"] else ""),
        "__COVER__": _cover_img(b, size=280, cls="fc-bcover", lazy=False),
        "__KICKER__": _esc(t["book_kicker"]), "__TITLE__": _esc(b["title"]),
        # Accanto all'autore l'anno di prima pubblicazione del libro, fra parentesi.
        "__AUTHOR__": _esc(b["author"]["name"]),
        "__YEARS__": f'({int(b["first_published"])})' if b["first_published"] else "",
        "__CHIPS__": _chips([_duration(f["duration_s"], t), t["chapters_n"].format(n=len(f["chapters"])),
                             _size(f["bytes"], t)]),
        "__APP_BTN__": _app_button(app_href, t, "fc-btn-primary") if app_href else "",
        # Dal telefono il primo bottone e' quello dell'app, il file viene dopo.
        "__DL_BTN__": (_file_button(lang, b, t, "" if app_href else "fc-btn-primary")
                       if _site_links(app) else ""),
        "__DL_HINT__": "" if app else f'<p class="fc-hint">{_esc(t["download_hint"])}</p>',
        "__SCHEDA_LINK__": _esc(t["scheda_link"]),
        # Sopra l'anteprima (richiesta utente 18/11/2026): nei libri italiani
        # il banner di un prodotto italiano, negli altri CityPulse con il
        # testo nella lingua dell'interfaccia.
        "__PROMO__": _it_promo() if lang == "it" else _citypulse_promo(lang, t),
        "__PREVIEW__": _preview_html(b, t, app),
        "__APP__": "" if app else _app_html(t, qr, app_href, stores_html),
        "__ABOUT__": _esc(t["about"]), "__DESCRIPTION__": _paragraphs(b["description"]),
        "__SYNTHETIC__": _esc(t["synthetic"]), "__EBOOK__": _ebook_html(b, t),
        "__SCHEDA_TITLE__": _esc(t["scheda_title"]), "__SCHEDA__": _scheda_html(lang, b, t),
        "__CTA__": _cta(t, "cta_voice", cta, app),
        "__RELATED__": _related_html(lang, b, t),
        "__MORE__": _shelf([(lang, x) for x in more], t, t["shelf_more"]),
        "__BACK_HREF__": hub, "__BACK__": _esc(t["back"]),
    })
    desc = t["book_desc"].format(title=b["title"], author=b["author"]["name"],
                                 duration=_duration(f["duration_s"], t),
                                 chapters=t["chapters_n"].format(n=len(f["chapters"])))
    content_url = base_url + download_path(lang, b)
    ld = [seo_ld.audiobook_ld(
              name=b["title"], author=b["author"]["name"],
              in_lang=seo_ld.in_language(lang) if _lang_ok(lang) else lang, url=canonical,
              content_url=content_url, duration_s=f["duration_s"],
              description=b["description"][:300], date_published=b["published_at"] or None,
              base=base_url or seo_ld.SITE_URL),
          seo_ld.breadcrumb_ld([("Audiobook Maker", f"{base_url}/"),
                                (t["crumb"], f"{base_url}{hub}"), (b["title"], canonical)])]
    cover = absolute_url(b["cover"]["url"], base_url)
    if cover:
        ld[0]["image"] = cover
    head = page_brand.seo_head(
        desc=_esc(desc), canonical=canonical, og_type="book", og_title=_esc(b["title"]),
        og_desc=_esc(desc), og_url=canonical,
        og_image=_esc(cover) or og_image_url(base_url),
        lang=_lang_ok(lang), ld=[seo_ld.ld_json(x) for x in ld])
    title = _esc(t["book_title"].format(title=b["title"], author=b["author"]["name"]))
    crumb = f'<a href="{hub}">{_esc(t["crumb"])}</a> &rsaquo; {_esc(b["title"])}'
    return page_brand.public_page(
        lang=ui, title=title, crumb=crumb, body=body, footer=_footer(t, app), head=head, css=_css(),
        header=_header(ui, t, f"{PATH}/{lang}/{b['slug']}/", app, back=hub), catalog=False)
