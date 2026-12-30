# test/test_wizard_stable_navigation.py
"""Cambiare passo nel wizard non deve far saltare la pagina.

Prima goToStep() riportava la pagina in cima, la faceva riscorrere verso
l'intestazione e dava il focus al primo controllo del pannello, anche fuori
schermo; «Prosegui» stava ogni volta a un'altezza diversa.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from test import i18n_ui
from test.test_app_js_progress_resilience import APP, HEAD, _extract_fn

CSS = Path("static/css/style.css").read_text(encoding="utf-8")
node = pytest.mark.skipif(shutil.which("node") is None, reason="node non disponibile")

DOM = """
const log=[];
const cls=()=>{const s=new Set();return {add:c=>s.add(c),remove:(...c)=>c.forEach(x=>s.delete(x)),
  toggle:(c,on)=>{on=on===undefined?!s.has(c):on;on?s.add(c):s.delete(c);return on},contains:c=>s.has(c)}};
const title={tabIndex:0,focus:o=>log.push(['focus',o])};
const mk=x=>Object.assign({classList:cls(),dataset:{},style:{},attr:{},
  setAttribute(k,v){this.attr[k]=v},querySelector:()=>title},x);
const els={wizard:mk({getBoundingClientRect:()=>({top:TOP})}),panel3:mk(),footMore:mk(),btnFootMore:mk()};
globalThis.document={getElementById:id=>els[id]||null,querySelectorAll:()=>[]};
globalThis.window={scrollY:500,scrollTo:o=>log.push(['scroll',o]),_bypassScrollGuard:f=>f()};
let _wizStep=2,_wizMaxStep=3,wizMode='audio';
const _unlockStep=()=>{},_applyCatalogVoice=()=>{},_updateSummary=()=>{},_applyWizModeLabels=()=>{},
  _dismissPreviewPromo=()=>{},_dismissPremiumHint=()=>{},_dismissVcPromo=()=>{};
"""


def _run(tmp_path, top, body):
    fns = "\n".join(_extract_fn(n) for n in
                    ("goToStep", "_settlePanel", "_alignWizard", "toggleFootMore", "updateWizardSteps"))
    script = tmp_path / "check.js"
    script.write_text(DOM.replace("TOP", str(top)) + fns + body, encoding="utf-8")
    res = subprocess.run(["node", str(script)], capture_output=True, text=True, encoding="utf-8")
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


STEP3 = "\ngoToStep(3);console.log(JSON.stringify({log,step:els.wizard.dataset.step}));"


@node
def test_wizard_visibile_la_pagina_resta_ferma(tmp_path):
    got = _run(tmp_path, 40, STEP3)
    assert got["log"] == [["focus", {"preventScroll": True}]]
    assert got["step"] == 3


@node
def test_wizard_uscito_in_alto_un_solo_riallineamento(tmp_path):
    got = _run(tmp_path, -300, STEP3)
    assert got["log"] == [["scroll", {"top": 200, "behavior": "instant"}],
                          ["focus", {"preventScroll": True}]]


@node
def test_menu_altro_apre_chiude_e_si_richiude_al_cambio_passo(tmp_path):
    got = _run(tmp_path, 0, """
const s=()=>[els.footMore.classList.contains('open'),els.btnFootMore.attr['aria-expanded']];
const o=[];toggleFootMore();o.push(s());toggleFootMore();o.push(s());
toggleFootMore();goToStep(3);o.push(s());console.log(JSON.stringify(o));""")
    assert got == [[True, "true"], [False, "false"], [False, "false"]]


GUARD = """
const on={},raf=[];
globalThis.document={addEventListener:(e,f)=>on[e]=f};
globalThis.window={scrollX:0,scrollY:300,innerWidth:400,innerHeight:800,
  scrollTo(x,y){this.scrollX=x;this.scrollY=y}};
globalThis.requestAnimationFrame=f=>raf.push(f);
const btn={closest:()=>null,getBoundingClientRect:()=>({top:500,left:10,bottom:540,right:200})};
"""


@node
@pytest.mark.parametrize("ritardo_ms", [0, 1000])
@pytest.mark.parametrize("cambia_passo, atteso", [(True, 83), (False, 300)])
def test_la_guardia_non_annulla_il_riallineamento_di_un_tocco(
        tmp_path, cambia_passo, atteso, ritardo_ms):
    # Sul telefono mousedown, focus e click arrivano insieme: la guardia sul
    # focus riportava la pagina dov'era prima del tocco, due frame dopo. Su un
    # telefono carico quei due frame possono arrivare anche dopo un secondo.
    guard = APP[APP.index("  var _gsx=0"):APP.index("  // Safe DOM element setup")]
    sposta = "window.scrollY=83;"
    body = (f"window._bypassScrollGuard(()=>{{{sposta}}});" if cambia_passo else sposta)
    script = tmp_path / "guard.js"
    script.write_text(GUARD + guard + "on.mousedown();on.focusin({target:btn});" + body
                      + f"const t=Date.now();Date.now=()=>t+{ritardo_ms};"
                      + "while(raf.length)raf.shift()();console.log(window.scrollY);", encoding="utf-8")
    res = subprocess.run(["node", str(script)], capture_output=True, text=True, encoding="utf-8")
    assert res.returncode == 0, res.stderr
    assert int(res.stdout) == atteso


def test_indicatore_e_barra_restano_fissi():
    steps = CSS[CSS.index("\n.wizard-steps{"):]
    foot = CSS[CSS.index("\n.panel-footer,.gen-bar{"):]
    assert "position:sticky;top:0" in steps[:steps.index("}")]
    assert "position:sticky;bottom:0" in foot[:foot.index("}")]
    wiz = HEAD[HEAD.index('id="wizard"'):HEAD.index('id="liveStats"')]
    assert 'id="wizardSteps"' in wiz and 'id="mainCard"' in wiz


def test_errore_fuori_schermo_viene_mostrato():
    assert "scrollIntoView({block:'nearest'})" in _extract_fn("showErr")
    assert "scroll-padding:" in CSS


def test_fumetti_senza_chiusura_a_tempo():
    # Una bolla in flusso che sparisce da sola fa risalire il pannello sotto il dito.
    vc = Path("static/js/voice_clone.js").read_text(encoding="utf-8")
    for fn in ("_dismissPremiumHint", "_dismissVcPromo", "_dismissPreviewPromo", "vcDismissMicTip"):
        assert not re.search(r"setTimeout\(\s*" + fn, APP + vc), fn


def test_etichetta_altro_in_tutte_le_lingue():
    assert all(i18n_ui.valori("btn_more").values())


def test_un_solo_main_nella_pagina():
    assert HEAD.count("<main") == 1
