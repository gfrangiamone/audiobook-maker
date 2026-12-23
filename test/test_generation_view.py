# test/test_generation_view.py
"""Passo 4: vista di avanzamento, barra di annullo, errori sempre visibili.

La vista era ripristinata a mano in 21 punti, ognuno incompleto a modo suo:
«Annulla» finiva sotto lo schermo, un errore riportava al passo 1 senza
messaggio, un rifiuto del server lasciava «Genera» spento con la rotella.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from test.test_app_js_progress_resilience import APP, HEAD, I18N, _extract_fn

CSS = Path("static/css/style.css").read_text(encoding="utf-8")
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node non disponibile")

DOM = """
const mk=()=>{const c=new Set();return {style:{},dataset:{},disabled:false,innerHTML:'',
  classList:{contains:k=>c.has(k),add:k=>c.add(k),remove:k=>c.delete(k),
    toggle(k,on){(on===undefined?!c.has(k):on)?c.add(k):c.delete(k);return c.has(k)}}}};
const els={panel4:mk(),btnGenerate:mk(),fi:mk(),cnA:mk(),mainCard:mk()};
globalThis.document={getElementById:id=>els[id]||null};
let generating=false,jobDone=false,wizMode='audio',jobId='j1',bookData={};
const log=[];
const _settlePanel=()=>log.push('settle'),_startAnalyzedHeartbeat=()=>log.push('hb');
const previewStop=()=>{},_updatePreviewBtn=()=>{},_syncTransferBtnPlacement=()=>{},_updateGenNoticeWarning=()=>{};
const view=()=>els.panel4.classList.contains('gen-view');
"""


def _run(tmp_path, body):
    fns = "\n".join(_extract_fn(n) for n in ("_genView", "_genBtnBusy", "lockUI", "unlockUI"))
    script = tmp_path / "check.js"
    script.write_text(DOM + fns + body, encoding="utf-8")
    res = subprocess.run(["node", str(script)], capture_output=True, text=True, encoding="utf-8")
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


@needs_node
def test_unlock_riporta_le_impostazioni_con_genera_pronto(tmp_path):
    got = _run(tmp_path, """
_genBtnBusy(true);lockUI();const a=[view(),generating,els.btnGenerate.disabled];
log.length=0;unlockUI();
console.log(JSON.stringify([a,[view(),generating,els.btnGenerate.disabled,
  els.btnGenerate.classList.contains('busy')],log]));""")
    assert got[0] == [True, True, True]
    assert got[1] == [False, False, False, False]
    # Il libro resta in pagina: senza heartbeat il server lo eliminerebbe.
    assert got[2] == ["settle", "hb"]


@needs_node
def test_fine_lavoro_e_traduzione_non_toccano_la_vista(tmp_path):
    got = _run(tmp_path, """
lockUI();jobDone=true;log.length=0;unlockUI();const done=log.slice();
jobDone=false;wizMode='translate';log.length=0;lockUI();const tr=view();unlockUI();
console.log(JSON.stringify([done,tr,log]));""")
    assert got == [["settle"], False, []]


def test_la_vista_si_decide_in_un_punto_solo():
    assert "getElementById('panel4Footer')" not in APP
    assert "getElementById('generationProgress').style" not in APP
    assert "getElementById('summaryBox')" not in APP
    assert "#panel4:not(.gen-view)>:is(#generationProgress,.gen-bar)" in CSS
    assert "#panel4.gen-view>:is(.subtitle,.ai-opt-card,.panel-footer){display:none}" in CSS


def test_errore_all_avvio_sblocca_prima_di_mostrare_il_messaggio():
    # Nell'ordine inverso il messaggio faceva scorrere una vista che spariva.
    for fn, n in (("startCombinedGeneration", 2), ("startGen", 1)):
        body = _extract_fn(fn)
        blocks = re.findall(r"if\(g?d\.error\)\{\n(?: *//[^\n]*\n)* *unlockUI\(\);", body)
        assert len(blocks) == n, fn
        assert not re.search(r"show(?:P|S3)?Err\([^\n]*\);\s*unlockUI\(\)", body), fn


def test_avanzamento_in_testa_e_annullo_nella_barra_fissa():
    p4 = HEAD[HEAD.index('id="panel4"'):HEAD.index('id="panel5"')]
    order = [p4.index(x) for x in ('id="progressErr"', 'id="generationProgress"', 'id="aiOptCard"',
                                   'class="summary-box"', 'id="panel4Footer"', 'class="gen-bar"', 'id="btnC"')]
    assert order == sorted(order)
    tr = HEAD[HEAD.index('id="panelT4"'):HEAD.index('id="panel3"')]
    assert tr.index('class="gen-bar"') < tr.index('id="btnCancelTr"')
    # La barra prende il posto di «Genera»: un doppio tocco non deve annullare.
    assert "animation:gen-bar-in" in CSS and "@keyframes gen-bar-in{from{visibility:hidden}}" in CSS


def test_dopo_l_annullo_si_resta_al_passo_4():
    # _hideJobRunningModal(true) azzera tutto: solo per il blocco anti-abuso.
    body = _extract_fn("listenProgress")
    stop = body[body.index("d.status==='cancelled'"):]
    assert "_hideJobRunningModal(terminated,myJobId)" in stop[:stop.index("return")]
    opt = _extract_fn("_listenOptProgressWiz")
    stop = opt[opt.index("d.status==='cancelled'"):]
    assert "_hideJobRunningModal(false,myJobId)" in stop[:stop.index("return")]
    # Il riepilogo del rimborso finiva nel blocco display:none.
    assert "getElementById('progressErr')" in _extract_fn("_renderGeminiCancelSummary")
    done = _extract_fn("_completeCancelUI")
    assert "emailRegistered=false" in done and "_resetEmailLateArea()" in done


def test_errore_visibile_anche_dal_passo_1_e_tradotto():
    assert "'aerr'" in _extract_fn("showPErr")
    for code in ("generation_failed", "optimization_failed"):
        assert "%s:['err_job_failed'" % code in APP
    assert len(re.findall(r"\berr_job_failed:\"", I18N)) == 7


def test_etichetta_visibile_sui_campi_email():
    for i in ("notifyEmailLate", "notifyEmailLateTr"):
        assert re.search(r'<label for="%s">.*data-t="email_late_label"' % i, HEAD)
    assert 'aria-label="Email per notifica"' not in HEAD


def test_testo_del_riquadro_segue_lo_stato():
    # Prima il JS riscriveva il testo e «Carica altro libro» non lo ripristinava.
    assert "getElementById('utx')" not in APP
    assert ".uz.ok .uz-empty,.uz:not(.ok) .uz-loaded{display:none}" in CSS
    assert 'uz-loaded" data-t="upload_ok"' in HEAD


def _ratio(a, b):
    def lum(h):
        h = h[1:] if len(h) == 7 else "".join(c * 2 for c in h[1:])
        v = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        v = [c / 12.92 if c <= .03928 else ((c + .055) / 1.055) ** 2.4 for c in v]
        return .2126 * v[0] + .7152 * v[1] + .0722 * v[2]
    x, y = sorted((lum(a), lum(b)), reverse=True)
    return (x + .05) / (y + .05)


def test_testo_leggibile_sui_pulsanti_arancioni():
    themes = re.findall(r"--btn-bg:(#\w+);--btn-bgh:(#\w+);--btn-tx:(#\w+)", CSS)
    assert len(themes) == 2
    for bg, hover, tx in themes:
        assert _ratio(bg, tx) >= 4.5 and _ratio(hover, tx) >= 4.5, (bg, hover, tx)
    assert not re.search(r"background:\s*var\(--ac[,)][^;}]*;\s*color:\s*#fff", CSS + APP)
