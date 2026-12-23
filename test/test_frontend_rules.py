"""Regole del front-end (md_files/REGOLE_CODICE.md §12): file della SPA per
area, scala dei testi, soglie di larghezza, contrasto dei bottoni arancioni."""
import re

from test.spa_js import ROOT, spa_files

CSS = (ROOT / "static/css/style.css").read_text(encoding="utf-8")
CSS_NUDO = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)


def test_ogni_file_della_spa_e_caricato_una_volta():
    su_disco = sorted(p.name for p in (ROOT / "static/js/app").iterdir())
    assert sorted(f.rsplit("/", 1)[1] for f in spa_files()) == su_disco
    assert spa_files()[0].endswith("/core.js")   # stato, i18n e INIT per primi


def test_nessun_nome_globale_definito_in_due_file():
    # Script classici: una seconda `function x` sostituisce la prima in
    # silenzio, un secondo `let x` ferma l'intero file.
    visti = {}
    for f in spa_files():
        src = (ROOT / f).read_text(encoding="utf-8")
        for nome in re.findall(r"^(?:async )?function (\w+)|^(?:let|const|var) (\w+)", src, re.M):
            nome = nome[0] or nome[1]
            assert nome not in visti, "%s in %s e in %s" % (nome, visti[nome], f)
            visti[nome] = f


def test_dimensioni_dei_testi_dalla_scala():
    # Fuori scala solo: relative (em), 0 e i 16 px dei campi su telefono.
    fuori = [v for v in re.findall(r"font-size:\s*([^;}]+)", CSS_NUDO)
             if not re.fullmatch(r"var\(--fs-\w+\)|[\d.]+em|0|16px!important", v.strip())]
    assert not fuori, fuori


def test_soglie_di_larghezza_consentite():
    larghezze = set(re.findall(r"@media[^{]*?((?:max|min)-width:\s*\d+px)", CSS_NUDO))
    assert larghezze <= {"max-width:760px", "max-width:640px", "max-width:480px",
                         "min-width:1100px"}, larghezze


def test_testo_su_arancione_usa_btn_bg():
    # Il bianco su --ac si ferma a 3,4:1 (2,1 nel tema scuro).
    cattivi = []
    for p in [*ROOT.glob("*.py"), *ROOT.glob("templates/**/*.html"), *ROOT.glob("static/css/*.css")]:
        for regola in re.findall(r"\{[^{}]*\}", p.read_text(encoding="utf-8")):
            if (re.search(r"background(?:-color)?:\s*var\(--ac\)", regola)
                    and re.search(r"(?<![-\w])color:\s*(?:#fff\b|#ffffff|white)", regola)):
                cattivi.append("%s: %s" % (p.name, regola[:90]))
    assert not cattivi, cattivi
