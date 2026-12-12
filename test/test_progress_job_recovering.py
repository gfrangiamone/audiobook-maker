"""Dopo il deploy del 12/12/2026 09:33 la pagina del job GJKFsT4Qwx3zjLbu64Ppdg
ha preso 404 su /api/optimize_progress per 30 secondi e si e' arresa, mentre il
recovery rilanciava il job due minuti dopo. Per la generazione era peggio: al
primo 404 la pagina diceva che il job non c'era piu'.

- le pagine di avanzamento rispondono 503 `job_recovering` per un job non
  ancora in memoria con un descrittore attivo dello stesso client;
- la SPA, su 502/503/504, ritenta fino a 10 minuti invece di arrendersi.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import audiobook_app
import pending_jobs
import recovery

APP = Path("static/js/app.js").read_text(encoding="utf-8")


@pytest.fixture
def descrittore(monkeypatch):
    recs = {}
    monkeypatch.setattr(pending_jobs, "active", lambda jid: recs.get(jid))
    return recs


@pytest.mark.parametrize("path", ["/api/progress/", "/api/optimize_progress/"])
def test_job_in_ripresa_risponde_503(descrittore, monkeypatch, path):
    descrittore["jobR"] = {"id": "jobR", "phase": "optimize", "client_id": "cidA", "state": "running"}
    monkeypatch.setattr(audiobook_app, "_get_client_id", lambda: "cidA")
    with audiobook_app.app.test_client() as c:
        r = c.get(path + "jobR")
    assert r.status_code == 503
    assert r.get_json()["error_code"] == "job_recovering"


@pytest.mark.parametrize("rec,cid", [
    (None, "cidA"),                                                     # nessun descrittore
    ({"phase": "optimize", "client_id": "cidB", "state": "running"}, "cidA"),  # altro client
    ({"phase": "translate", "client_id": "cidA", "state": "running"}, "cidA"),  # mai rilanciata
    ({"phase": "generate", "client_id": "cidA", "state": "running"}, ""),        # senza cookie
])
def test_altrimenti_resta_404(descrittore, monkeypatch, rec, cid):
    if rec:
        descrittore["jobR"] = dict(rec, id="jobR")
    monkeypatch.setattr(audiobook_app, "_get_client_id", lambda: cid)
    with audiobook_app.app.test_client() as c:
        r = c.get("/api/progress/jobR")
    assert r.status_code == 404


def test_job_gia_in_memoria_non_e_in_ripresa(descrittore, monkeypatch):
    descrittore["jobM"] = {"id": "jobM", "phase": "generate", "client_id": "cidA", "state": "running"}
    monkeypatch.setitem(audiobook_app.jobs, "jobM", {"client_id": "cidA", "status": "generating"})
    assert recovery.is_recovering("jobM", "cidA") is False


def test_le_altre_route_restano_404(descrittore, monkeypatch):
    """Solo le pagine di avanzamento: le altre route distinguono il 404."""
    descrittore["jobR"] = {"id": "jobR", "phase": "optimize", "client_id": "cidA", "state": "running"}
    monkeypatch.setattr(audiobook_app, "_get_client_id", lambda: "cidA")
    with audiobook_app.app.test_request_context("/"):
        _job, _err, sc = audiobook_app._check_job_owner("jobR")
    assert sc == 404


def _extract_fn(name):
    start = APP.index("function %s(" % name)
    depth = 0
    i = APP.index("{", start)
    for j in range(i, len(APP)):
        depth += APP[j] == "{"
        depth -= APP[j] == "}"
        if depth == 0:
            return APP[start:j + 1]
    raise AssertionError(name)


def _const(name):
    start = APP.index("const %s=" % name)
    return APP[start:APP.index(";", start) + 1]


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node non disponibile")


@needs_node
def test_politica_di_ritentativo(tmp_path):
    js = "\n".join([_const("SSE_MAX_RETRIES"), _const("SSE_RECOVER_MAX_MS"),
                    _const("SSE_RECOVER_WAIT_MS"), _extract_fn("_sseRetryState"),
                    _extract_fn("_sseRetryReset"), _extract_fn("_sseRetryDelay")]) + r"""
      let now = 0; Date.now = () => now;
      const out = {};
      let st = _sseRetryState();
      out.altri = [1,2,3,4,5,6].map(() => _sseRetryDelay(st, ''));
      st = _sseRetryState();
      out.riavvio = [];
      for (const t of [0, 60e3, 599e3, 600e3]) { now = t; out.riavvio.push(_sseRetryDelay(st, 'recovering')); }
      // Un messaggio arrivato azzera tutto.
      _sseRetryReset(st); now = 700e3;
      out.dopo_reset = _sseRetryDelay(st, 'recovering');
      console.log(JSON.stringify(out));
    """
    f = tmp_path / "t.js"
    f.write_text(js, encoding="utf-8")
    out = json.loads(subprocess.run(["node", str(f)], capture_output=True, text=True,
                                    check=True).stdout)
    assert out["altri"] == [2000, 4000, 6000, 8000, 10000, 0]
    assert out["riavvio"] == [5000, 5000, 5000, 0]
    assert out["dopo_reset"] == 5000
