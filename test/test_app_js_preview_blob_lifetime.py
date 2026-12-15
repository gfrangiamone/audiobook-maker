# test/test_app_js_preview_blob_lifetime.py
"""Il blob dell'anteprima resta vivo finche' e' nel player.

Incidente del 15/12/2026 (modello studio, ma il codice e' lo stesso per
Gemini): l'URL blob dell'MP3 veniva revocato al `canplay`. Chrome legge
l'MP3 a pezzi e a meta' clip il demuxer trovava il blob revocato
(`PIPELINE_ERROR_READ: FFmpegDemuxer: data source error`): l'audio si
fermava in `waiting`, poi l'`onerror` nascondeva il player con "Errore
generazione anteprima". Il blob si revoca solo quando il player cambia
sorgente o si svuota.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

APP = Path("static/js/app.js").read_text(encoding="utf-8")


def _extract_fn(name):
    marker = "function %s(" % name
    start = APP.find(marker)
    assert start >= 0, "%s non trovata" % name
    depth = 0
    i = APP.index("{", start)
    for j in range(i, len(APP)):
        if APP[j] == "{":
            depth += 1
        elif APP[j] == "}":
            depth -= 1
            if depth == 0:
                return APP[start:j + 1]
    raise AssertionError("parentesi non bilanciate in %s" % name)


def test_il_blob_non_si_revoca_al_canplay():
    corpo = _extract_fn("previewRead")
    assert "revokeObjectURL" not in corpo, \
        "previewRead revoca il blob: l'ascolto si rompe a meta' clip"
    assert "audio.src=blobUrl;\n      _setPreviewBlob(blobUrl);" in corpo
    assert "audio.src=url;\n  _setPreviewBlob(null);" in corpo


def test_ogni_cambio_di_sorgente_libera_il_blob_precedente():
    for nome in ("_onPreviewParamsChanged", "_resetPreviewState", "previewStop"):
        assert "_setPreviewBlob(null)" in _extract_fn(nome), nome
    cambio = _extract_fn("_onPreviewParamsChanged")
    assert cambio.count("_setPreviewBlob(null)") == 2


@pytest.mark.skipif(shutil.which("node") is None, reason="node non disponibile")
def test_set_preview_blob_revoca_solo_il_precedente():
    codice = (
        "const revocati=[];\n"
        "globalThis.URL={revokeObjectURL:u=>revocati.push(u)};\n"
        + APP[APP.index("let _previewBlobUrl=null;"):APP.index("function _setPreviewBlob(")]
        + _extract_fn("_setPreviewBlob")
        + "\n_setPreviewBlob('blob:a');"      # prima anteprima: niente da revocare
        + "\n_setPreviewBlob('blob:a');"      # stessa sorgente: resta viva
        + "\n_setPreviewBlob('blob:b');"      # nuova anteprima: via la vecchia
        + "\n_setPreviewBlob(null);"          # player svuotato
        + "\n_setPreviewBlob(null);"
        + "\nconsole.log(JSON.stringify({revocati, ora:_previewBlobUrl}));"
    )
    esito = subprocess.run(["node", "-e", codice], capture_output=True, text=True,
                           encoding="utf-8", timeout=60)
    assert esito.returncode == 0, esito.stderr
    assert json.loads(esito.stdout) == {"revocati": ["blob:a", "blob:b"], "ora": None}
