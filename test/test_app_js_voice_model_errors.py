"""Errori del server mostrati nelle parole dell'utente (review finale M5; dal
30/12/2026 per ogni errore, non solo per il gate dei modelli PREMIUM).

`apiErr` (static/js/app/helpers.js) traduce il codice; un codice sconosciuto
diventa un messaggio generico. A schermo non arriva mai il testo tecnico del
server, ne' il messaggio di un'eccezione JavaScript.
"""
import ast
import json
import re
import shutil
import subprocess

import pytest

import i18n
from test import i18n_ui
from test.spa_js import ROOT, spa_js

APP = spa_js().replace("\r\n", "\n")
MAPPA = dict(re.findall(r"(\w+):'(\w+)'", re.search(r"const _ERR_KEYS=\{(.*?)\n\};", APP, re.S).group(1)))


def test_ogni_testo_della_mappa_esiste():
    for code, key in MAPPA.items():
        assert i18n_ui.ui("en").get(key), (code, key)


def test_nessun_testo_grezzo_a_schermo():
    grezzi = re.findall(r"(?:showErr|showPErr|showS3Err|_payPaypalErr|alert)\([^;\n]*(?:\.error\b(?!_code)|\.message\b)[^;\n]*", APP)
    # `bind.error` e' gia' passato da apiErr; `d.error===` e' un confronto.
    assert [g for g in grezzi if "bind.error||apiErr(" not in g and "d.error===" not in g] == []


def _codici_del_server():
    """I codici d'errore scritti nelle risposte JSON dei moduli con le route."""
    out = set()
    for nome in ("audiobook_app.py", "routes_dl.py", "routes_voice_clone.py"):
        for n in ast.walk(ast.parse((ROOT / nome).read_text(encoding="utf-8"))):
            if isinstance(n, ast.Dict):
                out |= {v.value for k, v in zip(n.keys, n.values)
                        if isinstance(k, ast.Constant) and k.value == "error_code"
                        and isinstance(v, ast.Constant)}
    return out


def test_codici_del_server_senza_testo_dedicato():
    """Un codice nuovo del server va messo in _ERR_KEYS o gestito a parte."""
    gestiti = set(MAPPA) | set(re.findall(r"error_code\s*[!=]==\s*'(\w+)'", APP)) | {
        # mai mostrati: chiamate fatte solo dall'app mobile o in silenzio
        "no_cid", "invalid_token", "invalid_platform",
        # la pagina aspetta e riprova (generation.js)
        "job_recovering",
        # inviati solo a chi carica via API
        "optimization_unavailable",
    }
    assert _codici_del_server() - gestiti == set()


@pytest.mark.skipif(not shutil.which("node"), reason="serve Node")
def test_apierr_sceglie_codice_poi_ripiego():
    i = APP.index("const _ERR_KEYS={")
    src = APP[i:APP.index("function netErr(", i)]
    js = src + """
    const t=k=>k; console.warn=()=>{};
    console.log(JSON.stringify([
      apiErr({error:'Job not found',error_code:'job_not_found'}),
      apiErr({error:'voice_model_disabled'}),
      apiErr({error:'x',code:'quota_exhausted'}),
      apiErr({error:'KeyError: boom'}),
      apiErr({error:'KeyError: boom'},'prev_error'),
      apiErr(null)]))"""
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == ["err_job_not_found", "err_voice_model_disabled", "gemini_quota_exhausted",
                                      "err_generic", "prev_error", "err_generic"]


def test_ordine_paypal_mostra_il_motivo():
    # Ordine non creato: il motivo resta a schermo, onError non lo copre.
    blocco = APP[APP.index("      if(!r.ok){\n        // Server pieno"):]
    assert "_payBusyNotice=true;" in blocco[:400] and "apiErr(d,'pay_paypal_error')" in blocco[:400]


def test_messaggi_tradotti_ovunque():
    for key in ("err_generic", "err_maintenance", "err_voice_model_unavailable", "err_voice_model_disabled"):
        found = i18n_ui.valori(key)
        assert set(found) == set(i18n.LANGS)
        assert len(set(found.values())) == len(found), "traduzioni duplicate: %r" % (found,)
