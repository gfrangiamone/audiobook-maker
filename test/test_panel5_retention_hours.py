# test/test_panel5_retention_hours.py
"""La pagina di fine generazione diceva «24 ore» per ogni voce: per le voci
PREMIUM (studio compreso) i file restano 48 ore. Le ore arrivano dal server,
con la stessa regola dell'email, e il testo le riempie in ogni lingua."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import audiobook_app
from test.test_app_js_progress_resilience import APP, _extract_fn
from test.test_gen_details_panel import _done_job, _progress_body

LANGS = ("it", "en", "fr", "es", "de", "zh", "hi")
I18N = Path("templates/_fragments/i18n_data.js").read_text(encoding="utf-8")
node = pytest.mark.skipif(shutil.which("node") is None, reason="node non disponibile")


def _hours(job_id, voice):
    body = _progress_body(job_id, _done_job(voice=voice), "it")
    return json.loads(re.search(r"data: (\{.*\})", body).group(1))["retention_hours"]


@pytest.mark.parametrize("voice", [
    "fish:s3pro:it-IT/Alessia", "fish:mine:abc", "voxcpm:v2:it-IT/Alessia",
    "pocket:v1:it-IT/Alessia", "gemini:flash38:Zephyr", "speechify:simba-3.5:x"])
def test_premium_dichiara_la_finestra_premium(voice):
    assert _hours("p5h-prem", voice) == audiobook_app.GEMINI_FILE_RETENTION_SEC // 3600


def test_standard_dichiara_la_finestra_standard():
    assert _hours("p5h-std", "it-IT-ElsaNeural") == audiobook_app.EMAIL_FILE_RETENTION_SEC // 3600


def test_testi_senza_ore_fisse_in_ogni_lingua():
    for key in ("p5_desc", "p5_desc_library"):
        testi = re.findall(r'\b%s:"([^"]*)"' % key, I18N)
        assert len(testi) == len(LANGS)
        for testo in testi:
            assert testo.count("{h}") == 1 and "24" not in testo


def _run(tmp_path, body):
    fns = "\n".join(_extract_fn(n) for n in (
        "t", "_panel5DescFill", "_panel5LibraryOn", "_setPanel5Desc", "_acctLoggedIn"))
    script = tmp_path / "check.js"
    script.write_text("""
const L={it:{p5_desc:'file {h} ore',p5_desc_library:'file {h} ore, libreria',tr_done_desc:'traduzione'},
  en:{p5_desc:'files {h} hours',p5_desc_library:'files {h} hours, library',tr_done_desc:'translation'}};
let cl='it',_acctMe=null,_panel5Vars={h:24};
const el={a:{},textContent:'',setAttribute(k,v){this.a[k]=v},getAttribute(k){return this.a[k]}};
globalThis.document={getElementById:()=>el};
""" + fns + "\n" + body, encoding="utf-8")
    r = subprocess.run(["node", str(script)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@node
def test_le_ore_restano_al_cambio_lingua(tmp_path):
    assert _run(tmp_path, """
const out=[];
_setPanel5Desc('p5_desc',{h:48});out.push(el.textContent);
cl='en';_panel5DescFill();out.push(el.textContent);
_setPanel5Desc('tr_done_desc');out.push(el.textContent);
console.log(JSON.stringify(out));""") == ["file 48 ore", "files 48 hours", "translation"]


@node
def test_libreria_solo_se_attiva_e_con_spazio(tmp_path):
    assert _run(tmp_path, """
const on=(me,s)=>{_acctMe=me;return _panel5LibraryOn({status:s||'done'})};
const acc=a=>({logged_in:true,email:'a@b.c',archive:a});
console.log(JSON.stringify([
  on(acc({state:'active',fill_pct:40})),on(acc({state:'active',fill_pct:40}),'partial'),
  on(acc({state:'active',fill_pct:100})),on(acc({state:'grace',fill_pct:null})),
  on(acc(null)),on({logged_in:false}),on(null)]));""") == [True] + [False] * 6


def test_applyi18n_riempie_le_ore():
    assert "_panel5DescFill()" in _extract_fn("applyI18n")
    assert "h:d.retention_hours||24" in APP
