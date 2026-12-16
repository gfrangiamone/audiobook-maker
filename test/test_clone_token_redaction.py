"""Il token delle voci campionate non finisce nei log: ne' nel log di accesso
del server (16/12/2026: `/api/optimize_estimate/<job>?voice=fish:mine:<token>`
nel journal a ogni stima) ne' nelle query string che la SPA manda (che
finiscono anche nel log di nginx)."""
import io
import json
import logging
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import voice_utils
from voice_utils import CloneTokenLogFilter, redact_clone_tokens

TOK = "0123456789abcdef0123456789abcdef"


def test_redact_oscura_ogni_forma_della_voce_campionata():
    for voice in (f"fish:mine:{TOK}", f"voxcpm:mine:{TOK}", f"voxcpm:batch:mine:{TOK}"):
        out = redact_clone_tokens(f"GET /api/x?voice={voice}&lang=it")
        assert TOK not in out
        assert out.endswith(":mine:***&lang=it")


def test_redact_oscura_i_due_punti_codificati_nell_url():
    out = redact_clone_tokens(f"GET /api/x?voice=fish%3Amine%3A{TOK} HTTP/1.1")
    assert out == "GET /api/x?voice=fish%3Amine%3A*** HTTP/1.1"


def test_redact_lascia_stare_il_resto():
    assert redact_clone_tokens("voice=it-IT-ElsaNeural") == "voice=it-IT-ElsaNeural"
    assert redact_clone_tokens("mine:abc") == "mine:abc"
    assert redact_clone_tokens(None) is None
    assert redact_clone_tokens(42) == 42


def test_redact_oscura_la_cartella_della_voce_nei_percorsi():
    casi = {
        f"upload failed: user_voices/{TOK}/sample.wav -> bucket": "user_voices/***/sample.wav",
        f"[Errno 2] No such file: 'C:\\data\\user_voices\\{TOK}\\sample.wav'": "user_voices\\***\\",
        f"OSError('C:\\\\data\\\\user_voices\\\\{TOK}\\\\x.wav')": "user_voices\\\\***\\\\",
    }
    for testo, atteso in casi.items():
        out = redact_clone_tokens(testo)
        assert TOK not in out and atteso in out, out


def test_cartella_delle_voci_definita_una_volta():
    import voice_clone
    assert voice_clone.VOICES_DIRNAME == voice_utils.CLONED_VOICES_DIRNAME


def test_flusso_che_oscura_stdout_e_stderr(monkeypatch):
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    voice_utils.install_stdio_redaction()
    voice_utils.install_stdio_redaction()                        # idempotente: un solo strato
    assert isinstance(sys.stdout, voice_utils._RedactingStream)
    assert sys.stdout._stream is out
    print(f"[job] Generation started: voice=fish:mine:{TOK}, rate=+0%")
    print(f"[voice_clone] upload R2 fallito: user_voices/{TOK}/sample.wav", file=sys.stderr)
    sys.stdout.flush()
    assert TOK not in out.getvalue() and "voice=fish:mine:***, rate" in out.getvalue()
    assert TOK not in err.getvalue() and "user_voices/***/sample.wav" in err.getvalue()
    assert sys.stdout.getvalue() == out.getvalue()              # il resto passa al flusso vero
    assert sys.stdout.write("abc") == 3


def test_il_servizio_installa_il_filtro_su_stdout_e_stderr():
    src = (APP_JS.parent.parent.parent / "audiobook_app.py").read_text(encoding="utf-8")
    i = src.index('if __name__ == "__main__":\n    # Processo del servizio')
    assert "_install_stdio_redaction()" in src[i:i + 500]


def test_le_stampe_di_avvio_della_generazione_non_portano_il_token():
    root = APP_JS.parent.parent.parent
    ge = (root / "generation_engine.py").read_text(encoding="utf-8")
    assert "Generation started: voice={_voice_for_log(voice)}" in ge
    assert "Auto-generating after optimization (voice: {_voice_for_log(voice)})" in ge
    ci = (root / "catalog_intro.py").read_text(encoding="utf-8")
    assert "({voice_for_log(voice_id)})" in ci


def _record(msg, *args):
    return logging.LogRecord("werkzeug", logging.INFO, __file__, 1, msg, args, None)


def test_filtro_oscura_la_riga_formattata_e_non_scarta_mai():
    rec = _record('127.0.0.1 - - [x] "%s" %s %s',
                  f"GET /api/optimize_estimate/j?voice=fish:mine:{TOK} HTTP/1.1", "200", "-")
    assert CloneTokenLogFilter().filter(rec) is True
    assert TOK not in rec.getMessage()
    assert "voice=fish:mine:*** HTTP/1.1" in rec.getMessage()
    plain = _record('"%s" %s', "GET /api/voices HTTP/1.1", "200")
    assert CloneTokenLogFilter().filter(plain) is True
    assert plain.args == ("GET /api/voices HTTP/1.1", "200")


def test_il_log_di_accesso_dell_app_ha_il_filtro():
    import audiobook_app  # noqa: F401  (registra i filtri del logger werkzeug)
    filters = logging.getLogger("werkzeug").filters
    assert any(isinstance(f, voice_utils.CloneTokenLogFilter) for f in filters)


# --- GET della SPA: la voce campionata va in query senza token -------------

APP_JS = Path(__file__).resolve().parent.parent / "static" / "js" / "app.js"


def _js():
    return APP_JS.read_text(encoding="utf-8")


def test_spa_manda_la_voce_senza_token_nei_get():
    js = _js()
    assert "url.searchParams.append('voice',voiceForUrl(_voiceForEst))" in js   # optimize_estimate
    assert "voice: voiceForUrl(ctx.voucherVoice)," in js                       # voucher_suggest
    i = js.index("function _buildPreviewUrl(")
    assert "encodeURIComponent(voiceForUrl(voice))" in js[i:js.index("\n}\n", i)]


@pytest.mark.skipif(shutil.which("node") is None, reason="node non disponibile")
def test_voice_for_url_toglie_solo_il_token(tmp_path):
    js = _js()
    i = js.index("function voiceForUrl(")
    fn = js[i:js.index("\n}\n", i) + 3]
    casi = [f"fish:mine:{TOK}", f"voxcpm:mine:{TOK}", f"voxcpm:batch:mine:{TOK}",
            "voxcpm:v2:it-IT/Giulia", "gemini:flash38:Kore", "it-IT-ElsaNeural", "", None]
    script = tmp_path / "v.js"
    script.write_text(fn + "\nconsole.log(JSON.stringify(" + json.dumps(casi)
                      + ".map(voiceForUrl)));\n", encoding="utf-8")
    res = subprocess.run(["node", str(script)], capture_output=True, text=True, encoding="utf-8")
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == ["fish:mine", "voxcpm:mine", "voxcpm:batch:mine",
                                      "voxcpm:v2:it-IT/Giulia", "gemini:flash38:Kore",
                                      "it-IT-ElsaNeural", "", ""]


def test_il_prefisso_basta_ai_get_che_leggono_la_voce():
    """optimize_estimate (tetto caratteri) e voucher_suggest (servizio del
    buono) rispondono uguale con la voce intera e con la sola forma senza token."""
    import audiobook_app
    import payment
    for full in (f"fish:mine:{TOK}", f"voxcpm:mine:{TOK}", f"voxcpm:batch:mine:{TOK}"):
        short = full[:-len(TOK) - 1]
        assert audiobook_app._max_text_chars_for_voice(short) == \
            audiobook_app._max_text_chars_for_voice(full)
        assert payment.voucher_service_for_voice(short) == payment.voucher_service_for_voice(full)
    assert payment.voucher_service_for_voice("voxcpm:batch:mine") == "pocket"
