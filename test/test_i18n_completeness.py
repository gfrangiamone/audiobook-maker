"""Testi per l'utente completi e coerenti in ogni lingua del sito (`i18n.LANGS`).

Una chiave che manca non rompe niente: la pagina ripiega sull'inglese in
silenzio, e l'utente legge una frase in inglese in mezzo alle altre. Qui si
vede subito, per tutti i file di testo insieme: chi aggiunge una lingua a
`i18n.LANG_INFO` lancia questo file e ha l'elenco di quello che manca."""
import ast
import re
import subprocess

import pytest

import i18n
from test import i18n_testi, i18n_ui

ROOT = i18n_testi.ROOT
ALTRE = tuple(lg for lg in i18n.LANGS if lg != "en")
SEGNAPOSTO = re.compile(r"\{\w+\}")
# Forma maschile dei tratti e delle personalita': c'e' solo dove la lingua la distingue.
_FACOLTATIVA = re.compile(r"^(trait|persona)_\w+_m$")


# ── Chiavi e segnaposto ────────────────────────────────────────────────────

@pytest.mark.parametrize("lang", ALTRE)
@pytest.mark.parametrize("nome", i18n_testi.FILE)
def test_stesse_chiavi_dell_inglese(nome, lang):
    t = i18n_testi.tabella(nome)
    en, qui = set(t["en"]), set(t[lang])
    # `crumb`: la briciola della home c'e' solo nelle pagine /<lang>/.
    # `lang_names` del catalogo: pt e nl hanno una pagina ma non sono lingue del sito.
    assert sorted(k for k in en - qui if not k.endswith(".lang_names")) == [], "mancano"
    assert sorted(k for k in qui - en if k != "crumb" and not _FACOLTATIVA.match(k)) == [], "in piu'"


@pytest.mark.parametrize("lang", ALTRE)
@pytest.mark.parametrize("nome", i18n_testi.FILE)
def test_stessi_segnaposto_dell_inglese(nome, lang):
    t = i18n_testi.tabella(nome)
    assert [k for k, v in t[lang].items()
            if k in t["en"] and set(SEGNAPOSTO.findall(v)) != set(SEGNAPOSTO.findall(t["en"][k]))] == []


@pytest.mark.parametrize("lang", i18n.LANGS)
def test_nessun_testo_vuoto(lang):
    assert [k for k, v in i18n_ui.testi(lang).items() if not v.strip()] == []


# ── Niente rimasto in inglese ──────────────────────────────────────────────

# Uguali all'inglese per natura: nomi propri, marchi, unita' di misura.
_NOMI = re.compile(r"^(?:Audiobook Maker|\.?ABM|PREMIUM|ABM TTS.*|Gemini [\d.]+ TTS.*|(?:Speechify\.AI )?Simba [\d.]+"
                   r"|you@example\.com|Email|ID|No|no|Podcast|Sponsor|mono|stereo)$")
_UNITA = {"h", "min", "mb", "kbps", "khz", "audio", "est"}
# Parole che la lingua scrive davvero come l'inglese.
_IDENTICHE = {
    "it": {"Info", "Audio", "Download"},
    "fr": {"Info", "Audio", "Format", "Guides", "Total", "Accent", "Microphone", "Date", "Service"},
    "es": {"Info", "Normal", "Audio", "Total", "Plan", "normal"},
    "de": {"Info", "Normal", "Audio", "Format", "Block", "Name (optional)", "Download .abm",
           "Status", "Downloads", "Download", "neutral", "warm", "normal"},
}


def _inglese_voluto(chiave, testo, lang):
    nudo = re.sub(r"<[^>]+>|https?://\S+|\{\w*\}|&\w+;", " ", testo).strip()
    parole = re.findall(r"[A-Za-z]{2,}", nudo)
    return (all(p.lower() in _UNITA for p in parole) or bool(_NOMI.match(nudo))
            or testo in _IDENTICHE.get(lang, ())
            # Nomi di lingue: molti si scrivono uguali nelle lingue europee.
            or (lang in _IDENTICHE and (chiave.startswith("langs.") or chiave == "voice_table.6.1")))


@pytest.mark.parametrize("lang", ALTRE)
@pytest.mark.parametrize("nome", i18n_testi.FILE)
def test_nessun_testo_rimasto_in_inglese(nome, lang):
    t = i18n_testi.tabella(nome)
    assert {k: v[:60] for k, v in t[lang].items()
            if v == t["en"].get(k) and not _inglese_voluto(k, v, lang)} == {}


@pytest.mark.parametrize("guida,lang", sorted(i18n_testi.guide()))
def test_ogni_guida_e_scritta_in_ogni_lingua(guida, lang):
    percorso = i18n_testi.guide()[guida, lang]
    assert percorso.is_file(), "la pagina uscirebbe in inglese"
    testo, en = (p.read_text(encoding="utf-8") for p in (percorso, i18n_testi.guide()[guida, "en"]))
    assert len(testo) > 500
    if lang != "en":
        testo, en = (re.sub(r"<code>.*?</code>", "", s) for s in (testo, en))
        frasi = set(re.findall(r">([^<>]{40,})<", en))
        assert [f[:60] for f in re.findall(r">([^<>]{40,})<", testo) if f in frasi] == []


def _etichette_diapositive(lang):
    testo = (ROOT / "content/guides/how-text-to-speech-works" / f"{lang}.html").read_text(encoding="utf-8")
    return re.findall(r'data-(?:prev|next|all|deck|nav-label)="([^"]+)"', testo.split("\n", 1)[0])


@pytest.mark.parametrize("lang", [c for c in i18n.LANGS if c != "en"])
def test_etichette_delle_diapositive_tradotte(lang):
    inglese, qui = _etichette_diapositive("en"), _etichette_diapositive(lang)
    assert len(qui) == len(inglese) == 5
    assert not set(qui) & set(inglese)


@pytest.mark.parametrize("lang", i18n.LANGS)
def test_tabelle_larghe_scorrevoli_sul_telefono(lang):
    """Senza `tablewrap` la tabella dei motori allargava la pagina intera."""
    testo = (ROOT / "content/guides/text-to-speech-audiobook" / f"{lang}.html").read_text(encoding="utf-8")
    assert testo.count('<div class="tablewrap"><table>') == testo.count("<table") >= 2


# ── Tono, fornitori, codici HTML ───────────────────────────────────────────

# Il sito da' del tu: «du» in tedesco, «tu» in francese, «你» in cinese. In
# tedesco «Sie» a inizio frase puo' essere «lei/essa»: si guarda solo a meta'.
_FORMALE = {
    "fr": re.compile(r"\b(?:vous|votre|vos)\b|\b(?!chez\b|assez\b|nez\b|rendez\b)\w{2,}ez\b", re.I),
    "de": re.compile(r"\b(?:Ihr|Ihre[nmrs]?|Ihnen)\b|(?<=[a-zäöüß,] )Sie\b"),
    "zh": re.compile("您"),
}


def _testi_e_guide(lang):
    for nome in i18n_testi.FILE:
        for k, v in i18n_testi.tabella(nome)[lang].items():
            yield f"{nome}:{k}", v
    for (guida, lg), p in i18n_testi.guide().items():
        if lg == lang and p.is_file():
            yield guida, p.read_text(encoding="utf-8")


@pytest.mark.parametrize("lang", sorted(_FORMALE))
def test_tono_informale_ovunque(lang):
    assert [(k, m.group(0), v[max(0, m.start() - 30):m.end() + 20])
            for k, v in _testi_e_guide(lang) for m in [_FORMALE[lang].search(v)] if m] == []


# Nomi dei fornitori dietro ai servizi. Quelli scritti nei nomi dei modelli in
# vendita (Gemini, Simba) sono pubblici per scelta e restano fuori.
_FORNITORI = re.compile(r"deepseek|openai|anthropic|claude|vertex|openrouter|runpod|(?<!class=')\bvoxcpm"
                        r"|fish audio|azure|edge[ -]tts|microsoft edge|chirp", re.I)


@pytest.mark.parametrize("lang", i18n.LANGS)
def test_nessun_fornitore_nominato(lang):
    assert [(k, m.group(0)) for k, v in _testi_e_guide(lang)
            for m in [_FORNITORI.search(re.sub(r"<[^>]+>", " ", v))] if m] == []


@pytest.mark.parametrize("lang", i18n.LANGS)
def test_le_etichette_premium_non_nominano_i_fornitori(lang):
    for k in ("tab_voices_premium", "pay_premium_voices", "pay_text_ai_optimization"):
        assert not re.search(r"gemini|google|speechify", i18n_ui.ui(lang)[k], re.I), k


@pytest.mark.parametrize("nome", [n for n in i18n_testi.FILE if n.endswith("_emails.json")])
def test_oggetti_delle_email_senza_codici_html(nome):
    # L'oggetto non e' HTML: «pr&ecirc;t» arriva cosi' com'e' nella casella.
    assert [(lg, k) for lg, t in i18n_testi.tabella(nome).items() for k, v in t.items()
            if "subject" in k and re.search(r"&\w+;|<\w", v)] == []


# ── Testi e codice ─────────────────────────────────────────────────────────

# Chiavi composte a runtime: il nome intero non compare nel codice.
_COMPOSTE = ("accent_", "acct_archive_nudge_", "cookie_", "gone_", "kind_", "lang_src_", "news_tag_",
             "persona_", "refund_reason_", "status_", "trait_", "vc_err_", "vc_gate_", "via_")


def _sorgenti():
    elenco = subprocess.run(["git", "ls-files", "*.py", "*.js", "*.html"], cwd=ROOT,
                            capture_output=True, text=True, encoding="utf-8").stdout.split("\n")
    return {f: (ROOT / f).read_text(encoding="utf-8", errors="replace") for f in elenco
            if f and not f.startswith(("test/", "scripts/", "docs/")) and (ROOT / f).is_file()}


def test_ogni_chiave_dell_interfaccia_e_usata():
    parole = set(re.findall(r"\w+", "\n".join(_sorgenti().values())))
    assert [k for k in i18n_ui.testi("en") if k not in parole and not k.startswith(_COMPOSTE)] == []


def test_ogni_chiave_usata_esiste():
    en, mancano = i18n_ui.ui("en"), []
    for f, s in _sorgenti().items():
        if f.startswith("static/js/app/"):
            usate = re.findall(r"""(?<![\w.$])t\(\s*['"]([a-z]\w*)['"]\s*[,)]""", s)
        elif f == "templates/_fragments/html_head.html":
            usate = re.findall(r'data-t(?:-\w+)?="(\w+)"', s)
        else:
            continue
        mancano += [(f, k) for k in usate if k not in en]
    assert mancano == []


# Tabelle per lingua che possono stare nel codice: dati dei motori e del testo
# del libro, colori, nomi per gli operatori. I testi del sito no: stanno nei JSON.
_TABELLE_AMMESSE = {
    "audio_utils.py", "audiobook_app.py", "book_model.py", "catalog_description.py", "cover_utils.py",
    "free_catalog.py", "gemini_tts.py", "i18n.py", "premium_chunk.py", "pricing_common.py",
    "routes_admin_logs.py", "text_reflow.py",
}


def test_nessuna_tabella_di_testi_per_lingua_nel_codice():
    trovate = []
    for f, s in _sorgenti().items():
        if f.endswith(".py") and f not in _TABELLE_AMMESSE:
            for n in ast.walk(ast.parse(s)):
                if isinstance(n, ast.Dict):
                    chiavi = {k.value for k in n.keys if isinstance(k, ast.Constant)}
                    if len(chiavi & set(i18n.LANGS)) >= 3 and "en" in chiavi:
                        trovate.append((f, n.lineno))
    assert trovate == []
