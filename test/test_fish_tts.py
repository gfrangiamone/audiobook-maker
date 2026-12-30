"""Motore Fish Audio S3 (via OpenRouter): voci dal catalogo VoxCPM col campione
Gemini, listino a milioni di caratteri, sintesi con riferimento fisso, quota
giornaliera del canale gratuito, limite al minuto, cablaggio nel registro e
nella pre-sintesi diretta."""
import json
import pathlib
import time
import types

import pytest

import fish_tts
import free_quota
import gemini_transport as gt
import generation_engine as ge
import premium_chunk
import tts_engines
import voice_utils
from gemini_transport import TransportError

from test.spa_js import spa_js

VOICE = "fish:s3pro:it-IT/Alessia"
SR = fish_tts.SAMPLE_RATE


def _rec(name="Alessia", locale="it-IT", corpus="gemini-voice-design", gender="Female"):
    return {"id": f"voxcpm:v2:{locale}/{name}", "name": name, "locale": locale,
            "lang": locale[:2], "gender": gender, "persona": "calda", "role": "narratrice",
            "transcript": "Testo del campione.", "corpus": corpus, "demos": [],
            "sample_rel": f"{locale}/{name}.wav"}


@pytest.fixture
def fish_env(monkeypatch, tmp_path):
    """Chiave presente, catalogo finto (una voce Gemini, una no), cache pulita,
    riferimento finto (niente ffmpeg ne' file), nessun limite al minuto,
    cartella dati temporanea (tetto delle anteprime)."""
    monkeypatch.setenv("ABM_OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv("ABM_FISH_RPM", "0")
    monkeypatch.setenv("ABM_FISH_FREE_UNTIL", "never")       # i test non scadono col gratuito
    monkeypatch.setenv("ABM_DATA_DIR", str(tmp_path / "data"))
    for name in ("ABM_FISH_BACKEND", "ABM_FISH_OR_MODEL", "ABM_FISH_API_KEY",
                 "ABM_FISH_DIRECT_MODEL", "ABM_FISH_DIRECT_CONCURRENCY", "ABM_FISH_RATE_EUR_PER_MCHAR",
                 "ABM_FISH_FREE_PAUSE_S", "ABM_FISH_CHANNEL_COOLDOWN_S",
                 "ABM_FISH_COST_USD_PER_MCHAR", "ABM_S3PRO_ENABLE", "ABM_FISH_PREVIEW_CAP",
                 "ABM_FISH_PREVIEW_WINDOW_SEC", "ABM_FISH_PREVIEW_CAP_PER_DAY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(fish_tts.voxcpm_catalog, "voices",
                        lambda: [_rec(), _rec("Bruno", corpus="", gender="Male")])
    monkeypatch.setattr(fish_tts, "reference_for",
                        lambda rec: {"data": "QUJD", "format": "flac",
                                     "transcript": rec["transcript"]})
    fish_tts._reset_for_test()
    yield
    fish_tts._reset_for_test()


def _pcm(seconds):
    return b"\x00\x00" * int(SR * seconds)


class _Calls:
    """Esiti in coda per `gemini_transport.openrouter_call`; registra i kwargs."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.seen = []

    def __call__(self, **kw):
        self.seen.append(kw)
        out = self.outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


def _ok(seconds=2.0, rate=SR):
    return {"pcm": _pcm(seconds), "input_tokens": None, "output_tokens": None,
            "generation_id": "g", "sample_rate": rate}


# --- voci e configurazione ---------------------------------------------------------

def test_voice_prefix_engine_and_model_switch_default_off(monkeypatch):
    monkeypatch.delenv("ABM_S3PRO_ENABLE", raising=False)
    assert voice_utils.is_fish_voice(VOICE) and voice_utils.is_premium_voice(VOICE)
    assert not voice_utils.is_fish_voice(None) and not voice_utils.is_fish_voice("voxcpm:v2:x")
    assert voice_utils.engine_for_voice(VOICE) == "fish"
    assert voice_utils.voice_model_key(VOICE) == "s3pro"
    # spento in produzione finche' non si accende esplicitamente
    assert not voice_utils.premium_model_enabled("s3pro")
    monkeypatch.setenv("ABM_S3PRO_ENABLE", "1")
    assert voice_utils.voice_model_enabled(VOICE)


def test_parse_voice_id_and_language():
    assert fish_tts.parse_voice_id(VOICE) == ("s3pro", "it-IT", "Alessia")
    assert fish_tts.voice_language(VOICE) == "it"
    for bad in ("fish:s3pro:Alessia", "fish:v1:it-IT/Alessia", "pocket:v1:it-IT/A", "fish:s3pro:it-IT/"):
        with pytest.raises(ValueError):
            fish_tts.parse_voice_id(bad)


def test_only_gemini_sampled_voices_are_offered(fish_env, monkeypatch):
    assert [r["name"] for r in fish_tts.voices()] == ["Alessia"]
    assert fish_tts.voice_record(VOICE)["name"] == "Alessia"
    with pytest.raises(ValueError):
        fish_tts.voice_record("fish:s3pro:it-IT/Bruno")      # campione non Gemini
    assert fish_tts.get_voices() == {}                        # modello spento
    monkeypatch.setenv("ABM_S3PRO_ENABLE", "true")
    (entry,) = fish_tts.get_voices()["it"]
    assert entry["id"] == VOICE and entry["engine"] == "fish" and entry["model_key"] == "s3pro"
    assert entry["name"] == "Alessia (IT)" and entry["demos"] == []
    # l'ascolto e' il campione Gemini, servito dalla rotta delle voci di catalogo
    assert entry["sample_url"] == "/api/voice_sample?voice=voxcpm%3Av2%3Ait-IT%2FAlessia"
    assert "fish" not in entry["model_label"].lower()        # nessun provider nei testi utente


def test_available_needs_key_and_voices(fish_env, monkeypatch):
    assert fish_tts.is_available() and not fish_tts.is_offered()
    monkeypatch.setenv("ABM_S3PRO_ENABLE", "1")
    assert fish_tts.is_offered()
    monkeypatch.delenv("ABM_OPENROUTER_API_KEY")
    assert not fish_tts.is_available()


def test_unknown_backend_falls_back_to_openrouter(monkeypatch):
    monkeypatch.setenv("ABM_FISH_BACKEND", "fishaudio")
    assert fish_tts.backend() == "openrouter"


def test_backend_list(monkeypatch):
    monkeypatch.setenv("ABM_FISH_BACKEND", " Fish , openrouter,boh,fish")
    assert fish_tts.backends() == ["fish", "openrouter"] and fish_tts.backend() == "fish"


# --- canale diretto e due canali ---------------------------------------------------------

@pytest.fixture
def two_channels(fish_env, monkeypatch):
    """OpenRouter e API diretta entrambi configurati, il diretto finto."""
    monkeypatch.setenv("ABM_FISH_BACKEND", "openrouter,fish")
    monkeypatch.setenv("ABM_FISH_API_KEY", "sk-fish-test")
    direct = _Calls()

    def _direct(text, ref, speed, timeout_s, model):
        out = direct(text=text, speed=speed, model=model, timeout_s=timeout_s)
        return out["pcm"], out["sample_rate"]

    monkeypatch.setitem(fish_tts._BACKEND_CALLS, "fish", _direct)
    return direct


class _DirectResp:
    def __init__(self, status, body=b"", js=None, headers=None):
        self.status_code, self.content, self._js = status, body, js
        self.headers = headers or {}
        self.text = json.dumps(js) if js is not None else ""

    def json(self):
        if self._js is None:
            raise ValueError("no json")
        return self._js


def test_direct_call_sends_msgpack_reference(fish_env, monkeypatch):
    msgpack = pytest.importorskip("msgpack")
    monkeypatch.setenv("ABM_FISH_API_KEY", "sk-fish-test")
    seen = {}

    def _post(url, data, headers, timeout):
        seen.update(url=url, body=msgpack.unpackb(data), headers=headers, timeout=timeout)
        return _DirectResp(200, _pcm(1.0))

    monkeypatch.setattr(fish_tts.requests, "post", _post)
    ref = {"data": "QUJD", "format": "flac", "transcript": "Testo del campione."}
    pcm, sr = fish_tts._call_direct("Ciao.", ref, 1.2, 90, "s3-pro")
    assert pcm == _pcm(1.0) and sr == SR and seen["url"] == fish_tts.DIRECT_API_URL
    assert seen["headers"]["model"] == "s3-pro"
    assert seen["headers"]["Content-Type"] == "application/msgpack"
    body = seen["body"]
    assert body["references"] == [{"audio": b"ABC", "text": "Testo del campione."}]
    assert body["format"] == "pcm" and body["sample_rate"] == SR and body["prosody"] == {"speed": 1.2}
    fish_tts._call_direct("Ciao.", ref, 1.0, 90, "s3-pro-free")
    assert "prosody" not in seen["body"] and seen["headers"]["model"] == "s3-pro-free"


@pytest.mark.parametrize("status,message,kind", [
    (429, "Too many concurrent requests", "rate_limited"),
    (429, "Fair use daily limit reached", "quota_daily"),
    (402, "Insufficient API credit", "backend_down"),
    (401, "Invalid Token", "fatal"),
    (400, "Reference Audio is not valid", "fatal"),
    (400, "text too long", "retryable"),
    (503, "busy", "retryable"),
])
def test_direct_errors_map_to_transport_kinds(status, message, kind):
    err = fish_tts._direct_error(_DirectResp(status, js={"status": status, "message": message}))
    assert err.kind == kind and err.http_status == status and "sk-" not in str(err)


def test_direct_without_key_is_fatal(fish_env):
    with pytest.raises(TransportError) as ei:
        fish_tts._call_direct("Ciao.", {"data": "QUJD"}, 1.0, 90, "s3-pro-free")
    assert ei.value.kind == "fatal"


def test_quota_of_one_channel_moves_the_chunk_to_the_other(two_channels, monkeypatch, tmp_path):
    two_channels.outcomes = [_ok(), _ok()]
    calls = _Calls(TransportError("free-models-per-day", kind="quota_daily", http_status=429))
    monkeypatch.setattr(gt, "openrouter_call", calls)
    slept = []
    res = fish_tts.synthesize("Ciao.", VOICE, str(tmp_path / "c.pcm"), max_attempts=1,
                              sleep=slept.append)
    assert res["success"] and res["channel"] == "fish" and not any(slept)
    # OpenRouter resta fuori fino a mezzanotte UTC, il libro continua sul diretto
    assert fish_tts._alive_channels() == ["fish"]
    assert fish_tts.synthesize("Ciao.", VOICE, str(tmp_path / "c.pcm"))["channel"] == "fish"
    assert len(calls.seen) == 1
    fish_tts.preflight(5000)                      # il diretto non dichiara un numero di richieste


def test_broken_channel_cools_down_and_the_other_reads(two_channels, monkeypatch, tmp_path):
    monkeypatch.setenv("ABM_FISH_BACKEND", "fish,openrouter")
    two_channels.outcomes = [TransportError("Invalid Token", kind="fatal", http_status=401)]
    monkeypatch.setattr(gt, "openrouter_call", _Calls(_ok()))
    res = fish_tts.synthesize("Ciao.", VOICE, str(tmp_path / "c.pcm"), max_attempts=1,
                              sleep=lambda s: None)
    assert res["channel"] == "openrouter"
    assert fish_tts._channel_dead("fish") and not fish_tts._channel_dead("fish", time.time() + 901)


def test_all_channels_out_for_quota(two_channels, monkeypatch, tmp_path):
    two_channels.outcomes = [TransportError("daily", kind="quota_daily", http_status=429)]
    monkeypatch.setattr(gt, "openrouter_call",
                        _Calls(TransportError("free-models-per-day", kind="quota_daily")))
    with pytest.raises(fish_tts.FishQuotaExhausted):
        fish_tts.synthesize("Ciao.", VOICE, str(tmp_path / "c.pcm"), sleep=lambda s: None)
    with pytest.raises(fish_tts.FishQuotaExhausted):
        fish_tts.preflight(1)


def test_calls_spread_over_the_least_busy_channel(two_channels, monkeypatch):
    monkeypatch.setenv("ABM_FISH_DIRECT_CONCURRENCY", "1")
    assert fish_tts._take_channel() == "openrouter"           # a parita' l'ordine dell'elenco
    assert fish_tts._take_channel() == "fish"                 # OpenRouter ne ha gia' uno
    assert fish_tts._take_channel() == "openrouter"           # il diretto e' pieno (tetto 1)
    assert fish_tts._channel_gates["fish"].active() == 1


def test_free_channel_needs_every_channel_free(two_channels, monkeypatch):
    assert fish_tts.is_free_channel() and fish_tts.cost_usd_per_mchar() == 0.0
    monkeypatch.setenv("ABM_FISH_DIRECT_MODEL", "s3-pro")
    assert not fish_tts.is_free_channel() and fish_tts.cost_usd_per_mchar() == 15.0


def test_direct_key_alone_makes_the_engine_available(fish_env, monkeypatch):
    monkeypatch.delenv("ABM_OPENROUTER_API_KEY")
    monkeypatch.setenv("ABM_FISH_BACKEND", "fish")
    assert not fish_tts.is_available()
    monkeypatch.setenv("ABM_FISH_API_KEY", "sk-fish-test")
    assert fish_tts.is_available()


def test_each_direct_key_is_a_channel_of_its_own(fish_env, monkeypatch):
    monkeypatch.setenv("ABM_FISH_BACKEND", "openrouter,fish")
    monkeypatch.setenv("ABM_FISH_API_KEY", "sk-fish-a, sk-fish-b ,sk-fish-a,")
    monkeypatch.setenv("ABM_FISH_DIRECT_CONCURRENCY", "1")
    assert fish_tts.backends() == ["openrouter", "fish", "fish2"]
    assert fish_tts._alive_channels() == ["openrouter", "fish", "fish2"]
    taken = [fish_tts._take_channel() for _ in range(3)]
    assert sorted(taken) == ["fish", "fish2", "openrouter"]   # 1 posto per chiave
    for ch in taken:
        fish_tts._gate_for(ch).release()
    fish_tts._mark_quota_dead(channel="fish")                 # quota di un account
    assert fish_tts._alive_channels() == ["openrouter", "fish2"]


def test_second_direct_channel_uses_the_second_key(fish_env, monkeypatch):
    pytest.importorskip("msgpack")
    monkeypatch.setenv("ABM_FISH_API_KEY", "sk-fish-a,sk-fish-b")
    seen = []

    def _post(url, data, headers, timeout):
        seen.append(headers["Authorization"])
        return _DirectResp(200, _pcm(1.0))

    monkeypatch.setattr(fish_tts.requests, "post", _post)
    ref = {"data": "QUJD", "format": "flac"}
    fish_tts._backend_call("fish")("Ciao.", ref, 1.0, 90, "s3-pro-free")
    fish_tts._backend_call("fish2")("Ciao.", ref, 1.0, 90, "s3-pro-free")
    assert seen == ["Bearer sk-fish-a", "Bearer sk-fish-b"]


# --- modello gratuito e, dietro, quello a credito ----------------------------------------

FREE, PAID = "s3-pro-free", "s3-pro"


@pytest.fixture
def chain(two_channels, monkeypatch):
    """Solo l'API diretta, gratuito e poi a credito (configurazione di produzione)."""
    monkeypatch.setenv("ABM_FISH_BACKEND", "fish")
    monkeypatch.setenv("ABM_FISH_DIRECT_MODEL", f"{FREE}, {PAID}")
    return two_channels


def _models(calls):
    return [kw["model"] for kw in calls.seen]


def _read(tmp_path, text="Perché no?", **kw):
    kw.setdefault("sleep", lambda s: None)
    return fish_tts.synthesize(text, VOICE, str(tmp_path / "c.pcm"), **kw)


def test_free_model_reads_and_costs_nothing(chain, tmp_path):
    chain.outcomes = [_ok()]
    res = _read(tmp_path)
    assert _models(chain) == [FREE] and res["model"] == FREE
    assert res["usage"] == {FREE: {"calls": 1, "chars": 10, "bytes": 11, "cost_usd": 0.0}}


@pytest.mark.parametrize("err", [
    TransportError("timeout", kind="retryable"),
    TransportError("busy", kind="retryable", http_status=503),
    TransportError("fair use", kind="quota_daily", http_status=429),
    TransportError("slow down", kind="rate_limited", http_status=429, retry_after_sec=60),
    TransportError("model not found", kind="fatal", http_status=404),
    {"pcm": b"", "sample_rate": SR},
])
def test_free_failure_moves_the_chunk_to_the_paid_model(chain, tmp_path, err):
    """Non risponde o da' errore: lo stesso chunk su quello a credito, subito e
    senza consumare tentativi; si pagano i byte UTF-8 del testo."""
    chain.outcomes = [err, _ok()]
    slept = []
    res = _read(tmp_path, max_attempts=1, sleep=slept.append)
    assert _models(chain) == [FREE, PAID] and not any(slept) and res["model"] == PAID
    assert res["usage"][PAID] == {"calls": 1, "chars": 10, "bytes": 11,
                                  "cost_usd": pytest.approx(11 * 15 / 1e6)}
    assert fish_tts.usage_cost_usd(res["usage"]) == pytest.approx(0.000165)


def test_free_model_comes_back_at_the_next_chunk_after_one_failure(chain, tmp_path):
    chain.outcomes = [TransportError("502", kind="retryable"), _ok(), _ok()]
    _read(tmp_path)
    _read(tmp_path)
    assert _models(chain) == [FREE, PAID, FREE]


def test_free_model_pauses_after_three_failures_in_a_row_or_a_refusal(chain, tmp_path):
    err = TransportError("timeout", kind="retryable")
    chain.outcomes = [err, _ok(), err, _ok(), err, _ok(), _ok()]
    for _ in range(4):
        _read(tmp_path)
    assert _models(chain) == [FREE, PAID] * 3 + [PAID]             # in pausa: niente attese a vuoto
    assert fish_tts._alive_models("fish", time.time() + 301) == [FREE, PAID]
    fish_tts._reset_for_test()
    chain.seen.clear()
    chain.outcomes = [TransportError("fair use", kind="quota_daily", http_status=429), _ok(), _ok()]
    _read(tmp_path)
    _read(tmp_path)
    assert _models(chain) == [FREE, PAID, PAID]                    # rifiuto: pausa subito


def test_too_many_calls_at_once_is_not_a_reason_to_pay(chain, tmp_path):
    """Il limite di chiamate insieme e' dell'account, uguale per i due modelli."""
    busy = fish_tts._direct_error(_DirectResp(429, js={"message": "slow"},
                                              headers={"x-fish-error-code": "concurrency_exceeded"}))
    assert busy.kind == "rate_limited" and busy.provider_code == "concurrency_exceeded"
    also = fish_tts._direct_error(_DirectResp(429, js={"message": "Too many concurrent requests"}))
    chain.outcomes = [busy, also, _ok()]
    slept = []
    res = _read(tmp_path, sleep=slept.append)
    assert _models(chain) == [FREE] * 3 and slept == [20, 20] and PAID not in res["usage"]


@pytest.mark.parametrize("status,message", [(401, "Invalid Token"), (400, "Reference audio too short")])
def test_rejected_key_or_sample_does_not_try_the_paid_model(chain, tmp_path, status, message):
    chain.outcomes = [TransportError(message, kind="fatal", http_status=status)]
    with pytest.raises(fish_tts.FishUnavailable):
        _read(tmp_path)
    assert _models(chain) == [FREE]


def test_paid_model_without_credit_goes_back_to_the_free_one(chain, tmp_path):
    no_credit = TransportError("Insufficient API credit", kind="backend_down", http_status=402)
    chain.outcomes = [TransportError("502", kind="retryable"), no_credit, _ok()]
    assert _read(tmp_path)["model"] == FREE
    assert _models(chain) == [FREE, PAID, FREE]
    # finche' quello a credito e' fuori il gratuito ritenta da solo, come prima
    chain.seen.clear()
    chain.outcomes = [TransportError("502", kind="retryable"), _ok()]
    _read(tmp_path)
    assert _models(chain) == [FREE, FREE]


def test_no_credit_and_free_refused_is_unavailable(chain, tmp_path):
    chain.outcomes = [TransportError("fair use daily", kind="quota_daily", http_status=429),
                      TransportError("Insufficient API credit", kind="backend_down", http_status=402),
                      TransportError("fair use daily", kind="quota_daily", http_status=429)]
    with pytest.raises(fish_tts.FishQuotaExhausted):
        _read(tmp_path)


def test_discarded_paid_audio_is_still_counted(chain, tmp_path):
    """L'audio implausibile si rifa' una volta sul gratuito, poi a credito; una
    chiamata servita si paga anche se l'audio si butta."""
    text = "Parola " * 100
    chain.outcomes = [_ok(1.0), _ok(1.0), _ok(1.0), _ok(50.0)]
    res = _read(tmp_path, text)
    assert _models(chain) == [FREE, FREE, PAID, PAID]
    assert res["usage"][PAID]["calls"] == 2 and res["usage"][PAID]["bytes"] == 1400
    chain.outcomes = [_ok(1.0)] * 3
    with pytest.raises(RuntimeError) as ei:
        _read(tmp_path, text, max_attempts=3)
    assert ei.value.usage[PAID]["calls"] == 1


def test_free_model_is_never_called_after_its_last_day(chain, monkeypatch, tmp_path):
    """Finita la promozione il servizio leggerebbe `s3-pro-free` con `s3-pro`,
    fatturando: da quel giorno si chiama e si conta solo quello a credito."""
    ultimo = 1798761599.0                                          # 31/12/2026 23:59:59 UTC
    monkeypatch.delenv("ABM_FISH_FREE_UNTIL")
    assert fish_tts.direct_models(ultimo) == [FREE, PAID]
    assert fish_tts.direct_models(ultimo + 1) == [PAID]
    monkeypatch.setenv("ABM_FISH_FREE_UNTIL", "31/12/2026")        # illeggibile: vale il default
    assert fish_tts.direct_models(ultimo + 1) == [PAID]
    monkeypatch.setenv("ABM_FISH_FREE_UNTIL", "2026-01-31")
    chain.outcomes = [_ok()]
    res = _read(tmp_path)
    assert _models(chain) == [PAID] and fish_tts.usage_cost_usd(res["usage"]) > 0
    # col solo gratuito il motore si spegne invece di pagare a insaputa
    monkeypatch.setenv("ABM_FISH_DIRECT_MODEL", FREE)
    assert fish_tts.direct_models() == [] and not fish_tts.is_available()


def test_estimate_uses_the_paid_rate_when_it_is_in_the_chain(chain, monkeypatch):
    assert not fish_tts.is_free_channel() and fish_tts.cost_usd_per_mchar() == 15.0
    monkeypatch.setenv("ABM_FISH_COST_USD_PER_MCHAR", "18")
    assert fish_tts.cost_usd_per_mchar() == fish_tts.paid_cost_usd_per_mchar() == 18.0
    monkeypatch.setenv("ABM_FISH_DIRECT_MODEL", FREE)
    assert fish_tts.cost_usd_per_mchar() == 0.0 and fish_tts.paid_cost_usd_per_mchar() == 18.0


def test_preview_falls_back_only_if_there_is_time_left(chain, monkeypatch, tmp_path):
    clock = types.SimpleNamespace(t=0.0)
    err = TransportError("502", kind="retryable", http_status=502)
    monkeypatch.setattr(fish_tts, "_gate_for", lambda ch: types.SimpleNamespace(active=lambda: 0))
    real = fish_tts._BACKEND_CALLS["fish"]

    def _slow(text, ref, speed, timeout_s, model):
        clock.t += attesa
        return real(text, ref, speed, timeout_s, model)

    monkeypatch.setitem(fish_tts._BACKEND_CALLS, "fish", _slow)
    attesa = 20.0
    chain.outcomes = [err, _ok()]
    res = _read(tmp_path, preview=True, max_attempts=1, clock=lambda: clock.t)
    assert res["model"] == PAID and [kw["timeout_s"] for kw in chain.seen] == [30, 25]     # un terzo e' del modello a credito
    attesa = 40.0
    chain.outcomes = [err]
    with pytest.raises(RuntimeError):
        _read(tmp_path, preview=True, max_attempts=1, clock=lambda: clock.t)


def test_job_cost_counts_free_and_paid_apart(chain, monkeypatch, tmp_path):
    """Audit e riga viva: caratteri e costo di ciascun modello, e il costo del
    libro e' solo quello a credito (audio scartato compreso)."""
    monkeypatch.setenv("ABM_FISH_RATE_EUR_PER_MCHAR", "25")
    err = TransportError("502", kind="retryable")
    chain.outcomes = [_ok(), err, _ok(), _ok(), _ok()]
    job = {"fish_actual": ge._new_direct_actual()}
    plan = [{"text": t} for t in ("Uno due.", "Perché no?", "Tre.", "Quattro.")]
    monkeypatch.setenv("ABM_FISH_PER_JOB_CONCURRENCY", "1")
    ge._direct_presynth(job, "fish", plan, tmp_path, VOICE, emotion=None, rate="+0%",
                        check_cancelled=lambda: False, start_time=0.0)
    sa = job["fish_actual"]
    assert sa["by_model"][FREE]["chars"] == 20 and sa["by_model"][PAID]["bytes"] == 11
    assert sa["cost_usd"] == pytest.approx(11 * 15 / 1e6)
    # chunk finito in silenzio: le chiamate fatturate restano sul libro
    ge._accumulate_direct_usage(sa, {PAID: {"calls": 1, "chars": 1e6, "bytes": 1e6, "cost_usd": 15.0}})
    recs = []
    monkeypatch.setattr(ge.gemini_cost_audit, "append_record", recs.append)
    monkeypatch.setattr(ge.email_service, "admin_notify_margin_anomaly", lambda *a, **k: None)
    ge._write_fish_audit("J", job, VOICE, "it", "completed")
    rate = float(ge.pricing_common.usd_eur_rate())
    assert recs[0]["google_cost_eur_actual"] == pytest.approx(15.000165 * rate, abs=1e-4)
    assert recs[0]["backend"] == FREE and recs[0]["backends"] == {FREE: 3, PAID: 2}
    assert recs[0]["usage_by_model"][PAID]["cost_usd"] == pytest.approx(15.000165)


def test_failed_chunk_hands_over_what_was_billed(chain, monkeypatch, tmp_path):
    monkeypatch.setattr(fish_tts.time, "sleep", lambda s: None)
    chain.outcomes = [_ok(1.0), _ok(1.0)] + [_ok(1.0)] * 3
    fi = {}
    assert premium_chunk.generate_chunk_pcm_fish("Parola " * 100, VOICE, str(tmp_path / "c.pcm"),
                                                 failure_info=fi) is False
    assert fi["usage"][PAID]["calls"] == 3 and fi["usage"][FREE]["calls"] == 2


@pytest.mark.parametrize("exc,expected", [
    (fish_tts.FishQuotaExhausted("quota del giorno"), True),
    (fish_tts.FishUnavailable("tutti i canali fuori"), True),
    (OSError("disco pieno"), False),
])
def test_failed_job_says_if_the_engine_was_missing(monkeypatch, tmp_path, exc, expected):
    """`engine_unavailable` sulla route admin: la console del catalogo rifa' il
    libro con un altro motore solo se e' mancata la voce."""
    import audiobook_app
    jid, jobs = "fish-unav", audiobook_app.jobs
    monkeypatch.setattr(audiobook_app, "ADMIN_TOKEN", "segreto")
    monkeypatch.setattr(ge, "_upload_dir", tmp_path)
    monkeypatch.setattr(ge, "_premium_job_failed", lambda *a, **k: None)

    def boom(*a, **k):
        raise exc

    monkeypatch.setattr(ge, "_direct_presynth", boom)
    info = types.SimpleNamespace(title="T", author="A", language="it", date=None, description=None, chapters=[
        types.SimpleNamespace(index=0, title="Uno", text="Una frase di prova per il primo capitolo.")])
    jobs[jid] = {"gen_epoch": 0, "last_poll": 0, "email_registered": True}
    try:
        ge.run_generation(jid, info, VOICE, "+0%", True, output_format="m4b")
        assert jobs[jid]["status"] == "error"
        r = audiobook_app.app.test_client().get(f"/admin/api/job/{jid}/generation",
                                                headers={"X-Admin-Token": "segreto"})
        assert r.get_json()["engine_unavailable"] is expected
    finally:
        jobs.pop(jid, None)


# --- listino ------------------------------------------------------------------------

def test_rate_zero_is_free_and_costs_nothing_on_free_channel(fish_env, monkeypatch):
    monkeypatch.setenv("ABM_FISH_RATE_EUR_PER_MCHAR", "0")         # catalogo e collaudo
    p = fish_tts.compute_user_price_eur(2_000_000, "it")
    assert p["is_free"] and p["user_price_eur"] == 0.0 and p["cost_usd"] == 0.0
    assert fish_tts.free_max_chars("it") == 0               # a tariffa 0 nessun tetto


def test_price_is_per_utf8_byte_and_about_two_and_a_half_times_the_cost(fish_env, monkeypatch):
    monkeypatch.setenv("ABM_FISH_OR_MODEL", "fish-audio/s3-pro")   # canale a pagamento
    monkeypatch.delenv("ABM_GEMINI_USD_EUR_RATE", raising=False)
    p = fish_tts.compute_user_price_eur(1_000_000)
    assert p["user_price_eur"] == 32.5 and p["cost_usd"] == 15.0 and not p["is_free"]
    assert 2.4 < 32.5 / (p["cost_usd"] * fish_tts._pricing.usd_eur_rate()) < 2.6
    monkeypatch.setenv("ABM_FISH_RATE_EUR_PER_MCHAR", "illeggibile")
    assert fish_tts.rate_eur_per_mchar() == 32.5                   # mai gratis per un refuso
    assert fish_tts.free_max_chars("it") == 100000 and fish_tts.free_max_chars("zh") == 33333
    assert fish_tts.free_max_chars("ru-RU") == 55555


@pytest.mark.parametrize("testo, per_carattere", [
    ("Il gatto dorme. ", 1.0), ("Кот спит дома. ", 1.8), ("猫が眠っている。", 3.0),
    ("القط ينام هنا. ", 1.8), ("고양이가 잔다. ", 2.4), ("แมวนอนหลับ", 3.0)])
def test_estimate_follows_the_script_of_the_text_not_the_chosen_language(fish_env, monkeypatch,
                                                                         testo, per_carattere):
    """Un libro russo con una voce italiana si paga per quel che e': la
    lingua scelta nella pagina non cambia ne' il prezzo ne' il costo."""
    monkeypatch.setenv("ABM_FISH_OR_MODEL", "fish-audio/s3-pro")
    ch = types.SimpleNamespace(title="", text=testo * 20_000)
    est = tts_engines.estimate("fish", [ch], VOICE, language="it")
    n = len((testo * 20_000).encode("utf-8"))
    assert est["bytes_total"] == n and est["chars_total"] == len(testo) * 20_000
    assert n / est["chars_total"] == pytest.approx(per_carattere, rel=0.1)
    assert est["list_price_eur"] == round(n * 32.5 / 1e6, 2)
    assert est["cost_usd"] == pytest.approx(n * 15 / 1e6)
    assert tts_engines.estimate("fish", [ch], VOICE, language="zh") == {**est, "language": "zh"}


def test_estimate_survives_a_lone_surrogate(fish_env):
    ch = types.SimpleNamespace(title="", text="a\ud800b")
    assert tts_engines.estimate("fish", [ch], VOICE, language="it")["bytes_total"] == 3


def test_estimate_matches_what_the_job_then_pays(fish_env, monkeypatch):
    """Stima, listino del lavoro consegnato (trattenuta su un cancel), audit e
    riga viva contano gli stessi byte."""
    monkeypatch.setenv("ABM_FISH_OR_MODEL", "fish-audio/s3-pro")
    testo = "Кот спит дома. " * 10_000
    est = tts_engines.estimate("fish", [types.SimpleNamespace(title="", text=testo)], VOICE, language="it")
    sa = ge._new_direct_actual()
    job = {"fish_actual": sa, "fish_estimate": est, "text_coverage": {"plan_chars": len(testo)}}
    for _ in range(2):                          # libro letto due volte: il listino no
        sa["chars"] += len(testo)
        usage = {}
        fish_tts._note_usage(usage, PAID, testo)
        ge._accumulate_direct_usage(sa, usage)
    eng = tts_engines.ENGINES["fish"]
    assert eng.consumed_list_price_eur(job, VOICE, "it") == est["list_price_eur"] == 8.45
    assert sa["cost_usd"] == pytest.approx(2 * est["cost_usd"])
    recs = []
    monkeypatch.setattr(ge.gemini_cost_audit, "append_record", recs.append)
    monkeypatch.setattr(ge.email_service, "admin_notify_margin_anomaly", lambda *a, **k: None)
    ge._write_fish_audit("J", job, VOICE, "it", "completed")
    assert recs[0]["user_price_eur_should_have_been"] == est["list_price_eur"]
    assert recs[0]["google_cost_eur_est"] == pytest.approx(
        est["cost_usd"] * float(ge.pricing_common.usd_eur_rate()), abs=1e-4)
    # senza misure di chiamata un byte a carattere; gli altri motori contano caratteri
    assert eng.price_units({}, 500) == 500 and eng.price_units({"by_model": {PAID: {}}}, 500) == 500
    assert tts_engines.ENGINES["pocket"].price_units(sa, 500) == 500


@pytest.mark.parametrize("listino, tariffa, dovuto", [
    (0.60, None, 1.00), (1.00, None, 1.00), (2.40, None, 2.40), (0.60, "0", 0.60)])
def test_paid_order_is_never_below_the_minimum(fish_env, monkeypatch, tmp_path, listino, tariffa, dovuto):
    """Fra la soglia di gratuita' (0,50) e il minimo (1,00) si paga il minimo;
    a tariffa 0 resta la sola quota AI."""
    if tariffa is not None:
        monkeypatch.setenv("ABM_FISH_RATE_EUR_PER_MCHAR", tariffa)
    monkeypatch.delenv("ABM_FISH_MIN_COST_EUR", raising=False)
    dec = free_quota.decision("cid-minimo", VOICE, listino)
    assert dec["due_eur"] == dovuto and not dec["is_free"]


def test_estimate_and_free_quota_branches(fish_env, monkeypatch):
    ch = types.SimpleNamespace(title="", text="Uno due tre.")
    est = tts_engines.estimate("fish", [ch], VOICE, language="it")
    assert est["chars_total"] == est["bytes_total"] == len("Uno due tre.") and est["model_key"] == "s3pro"
    monkeypatch.setenv("ABM_FISH_FREE_THRESHOLD_EUR", "0.7")
    monkeypatch.setenv("ABM_FISH_MIN_COST_EUR", "0.9")
    assert free_quota._premium_threshold_eur(VOICE) == 0.7
    assert free_quota._premium_floor_eur(VOICE) == 0.9
    assert free_quota._premium_free_max_chars(VOICE, "it") == 100000
    monkeypatch.setenv("ABM_FISH_RATE_EUR_PER_MCHAR", "0")
    assert free_quota._premium_free_max_chars(VOICE, "it") == 0


# --- registro e cablaggio ------------------------------------------------------------

def test_registry_entry(fish_env, monkeypatch):
    eng = tts_engines.ENGINES["fish"]
    assert "fish" in tts_engines.DIRECT and "fish" not in tts_engines.NO_PREVIEW
    assert "fish" in tts_engines.MULTILINGUAL_CHAR_PRICED and eng.preflight
    assert eng.chunk_max_chars() == 3000 and eng.sample_rate() == 44100
    monkeypatch.setenv("ABM_FISH_CHUNK_CHARS", "99999")
    assert eng.chunk_max_chars() == 10000
    assert tts_engines.premium_for_voice(VOICE) is eng
    assert eng.unavailable() is fish_tts.FishUnavailable
    assert ge._direct_chunk_fn("fish") is ge.generate_chunk_pcm_fish
    assert callable(ge._write_fish_audit)


def test_catalog_voice_regexes_accept_fish():
    import free_catalog
    assert free_catalog._VOICE_RE.match(VOICE)
    js = spa_js()
    assert "(gemini|voxcpm|pocket|fish):" in js


# --- testo e plausibilita' -------------------------------------------------------------

def test_square_brackets_become_round():
    assert fish_tts.prepare_text("Disse [piano] di no.") == "Disse (piano) di no."


def test_duration_check():
    assert fish_tts._check_duration(3000, len(_pcm(200))) is None
    assert "corto" in fish_tts._check_duration(3000, len(_pcm(10)))
    assert "lungo" in fish_tts._check_duration(300, len(_pcm(400)))
    assert fish_tts._check_duration(50, len(_pcm(0.5))) is None   # chunk breve: niente minimo


# --- sintesi --------------------------------------------------------------------------

def test_synthesize_sends_fixed_reference_and_writes_pcm(fish_env, monkeypatch, tmp_path):
    calls = _Calls(_ok(2.0))
    monkeypatch.setattr(gt, "openrouter_call", calls)
    out = tmp_path / "c.pcm"
    res = fish_tts.synthesize("Disse [piano] di no.", VOICE, str(out))
    assert res["success"] and res["sample_rate"] == SR and res["voice_name"] == "Alessia"
    assert res["bytes_written"] == out.stat().st_size == len(_pcm(2.0))
    kw = calls.seen[0]
    assert kw["final_text"] == "Disse (piano) di no." and kw["voice_name"] is None
    assert kw["model_id"] == "fish-audio/s3-pro:free"
    extra = kw["extra"]
    assert extra["input_references"][0] == {"type": "input_audio",
                                            "input_audio": {"data": "QUJD", "format": "flac"}}
    assert extra["input_references"][1] == {"type": "text", "text": "Testo del campione."}
    assert extra["provider"] == {"data_collection": "deny"}
    assert kw["timeout_ms"] == 90000


def test_synthesize_normal_speed_omits_speed(fish_env, monkeypatch, tmp_path):
    calls = _Calls(_ok())
    monkeypatch.setattr(gt, "openrouter_call", calls)
    fish_tts.synthesize("Ciao.", VOICE, str(tmp_path / "c.pcm"))
    assert "speed" not in calls.seen[0]["extra"]


@pytest.fixture
def tempo(monkeypatch):
    """`pcm_apply_tempo` finta: segna il fattore e accorcia o allunga il file."""
    seen = []

    def _tempo(path, factor, rate, **kw):
        seen.append((factor, rate))
        if abs(factor - 1.0) < 0.005:
            return None
        pcm = pathlib.Path(path).read_bytes()
        pathlib.Path(path).write_bytes(_pcm(len(pcm) / (2 * SR) / factor))
        return True

    monkeypatch.setattr(fish_tts.ffmpeg_tools, "pcm_apply_tempo", _tempo)
    return seen


def test_free_model_never_gets_the_speed(fish_env, tempo, monkeypatch, tmp_path):
    """Dal 25/12/2026 `s3-pro-free` risponde 400 a ogni velocita' diversa da 1:
    le voci del catalogo con un passo proprio (Tommaso 0,95) uscivano mute."""
    monkeypatch.setattr(fish_tts.voxcpm_catalog, "voices", lambda: [dict(_rec(), speed=0.95)])
    calls = _Calls(_ok(2.0), _ok(2.0))
    monkeypatch.setattr(gt, "openrouter_call", calls)
    out = tmp_path / "c.pcm"
    for preview, rate, atteso in ((True, "+0%", 0.95), (False, "+20%", 0.95 * 1.2)):
        res = fish_tts.synthesize("Ciao.", VOICE, str(out), rate=rate, preview=preview)
        assert tempo.pop() == (pytest.approx(atteso), SR) and not tempo
        assert res["bytes_written"] == out.stat().st_size == len(_pcm(2.0 / atteso))
    assert all("speed" not in kw["extra"] for kw in calls.seen)


def test_free_model_speed_failure_keeps_the_audio(fish_env, monkeypatch, tmp_path):
    monkeypatch.setattr(fish_tts.ffmpeg_tools, "pcm_apply_tempo", lambda *a, **kw: False)
    monkeypatch.setattr(gt, "openrouter_call", _Calls(_ok(2.0)))
    out = tmp_path / "c.pcm"
    res = fish_tts.synthesize("Ciao.", VOICE, str(out), rate="+20%")
    assert res["bytes_written"] == out.stat().st_size == len(_pcm(2.0))


def test_paid_model_keeps_the_native_speed(chain, tempo, tmp_path):
    """Il gratuito legge a passo normale; il ripiego a credito riceve la
    velocita' e il suo audio non si stira una seconda volta."""
    chain.outcomes = [TransportError("502", kind="retryable", http_status=502), _ok(2.0)]
    res = fish_tts.synthesize("Ciao.", VOICE, str(tmp_path / "c.pcm"), rate="+20%", sleep=lambda s: None)
    assert res["model"] == PAID and not tempo
    assert [(kw["model"], kw["speed"]) for kw in chain.seen] == [(FREE, 1.0), (PAID, 1.2)]


def test_daily_quota_marks_engine_dead_until_midnight(fish_env, monkeypatch, tmp_path):
    calls = _Calls(TransportError("free-models-per-day", kind="quota_daily", http_status=429))
    monkeypatch.setattr(gt, "openrouter_call", calls)
    with pytest.raises(fish_tts.FishQuotaExhausted):
        fish_tts.synthesize("Ciao.", VOICE, str(tmp_path / "c.pcm"))
    # i chunk successivi non chiamano piu' il provider
    with pytest.raises(fish_tts.FishUnavailable):
        fish_tts.synthesize("Ciao.", VOICE, str(tmp_path / "c.pcm"))
    assert len(calls.seen) == 1


def test_rate_limit_waits_without_consuming_attempts(fish_env, monkeypatch, tmp_path):
    lim = TransportError("rate", kind="rate_limited", http_status=429, retry_after_sec=7)
    calls = _Calls(lim, lim, lim, _ok())
    monkeypatch.setattr(gt, "openrouter_call", calls)
    slept = []
    res = fish_tts.synthesize("Ciao.", VOICE, str(tmp_path / "c.pcm"), max_attempts=1,
                              sleep=slept.append)
    assert res["success"] and slept == [7, 7, 7]


def test_rate_limit_too_long_is_unavailable(fish_env, monkeypatch, tmp_path):
    monkeypatch.setenv("ABM_FISH_LIMITED_WAIT_S", "60")
    lim = TransportError("rate", kind="rate_limited", http_status=429, retry_after_sec=40)
    monkeypatch.setattr(gt, "openrouter_call", _Calls(*([lim] * 10)))
    clock = types.SimpleNamespace(t=0.0)

    def _sleep(s):
        clock.t += s

    with pytest.raises(fish_tts.FishUnavailable):
        fish_tts.synthesize("Ciao.", VOICE, str(tmp_path / "c.pcm"), sleep=_sleep,
                            clock=lambda: clock.t)


def test_transient_errors_retry_then_give_up(fish_env, monkeypatch, tmp_path):
    err = TransportError("502", kind="retryable", http_status=502)
    monkeypatch.setattr(gt, "openrouter_call", _Calls(err, _ok()))
    slept = []
    assert fish_tts.synthesize("Ciao.", VOICE, str(tmp_path / "c.pcm"), sleep=slept.append)["success"]
    assert slept == [5.0]
    monkeypatch.setattr(gt, "openrouter_call", _Calls(err, err, err))
    with pytest.raises(RuntimeError) as ei:
        fish_tts.synthesize("Ciao.", VOICE, str(tmp_path / "c.pcm"), max_attempts=3,
                            sleep=lambda s: None)
    assert not isinstance(ei.value, fish_tts.FishUnavailable)


def test_implausible_audio_is_retried(fish_env, monkeypatch, tmp_path):
    text = "Parola " * 100                                        # 700 caratteri
    calls = _Calls(_ok(1.0), _ok(50.0))
    monkeypatch.setattr(gt, "openrouter_call", calls)
    res = fish_tts.synthesize(text, VOICE, str(tmp_path / "c.pcm"), sleep=lambda s: None)
    assert res["success"] and len(calls.seen) == 2


@pytest.mark.parametrize("kind,exc", [("content_rejected", fish_tts.FishFatalError),
                                      ("fatal", fish_tts.FishUnavailable),
                                      ("backend_down", fish_tts.FishUnavailable)])
def test_error_kinds_map_to_engine_exceptions(fish_env, monkeypatch, tmp_path, kind, exc):
    monkeypatch.setattr(gt, "openrouter_call", _Calls(TransportError("x", kind=kind)))
    with pytest.raises(exc):
        fish_tts.synthesize("Ciao.", VOICE, str(tmp_path / "c.pcm"))


def test_missing_voice_or_key_is_unavailable(fish_env, monkeypatch, tmp_path):
    with pytest.raises(fish_tts.FishUnavailable):
        fish_tts.synthesize("Ciao.", "fish:s3pro:it-IT/Bruno", str(tmp_path / "c.pcm"))
    monkeypatch.delenv("ABM_OPENROUTER_API_KEY")
    with pytest.raises(fish_tts.FishUnavailable):
        fish_tts.synthesize("Ciao.", VOICE, str(tmp_path / "c.pcm"))


def test_missing_sample_file_is_unavailable(fish_env, monkeypatch, tmp_path):
    def _gone(rec):
        raise FileNotFoundError("Alessia.wav")

    monkeypatch.setattr(fish_tts, "reference_for", _gone)
    monkeypatch.setattr(gt, "openrouter_call", lambda **kw: pytest.fail("nessuna chiamata"))
    with pytest.raises(fish_tts.FishUnavailable):
        fish_tts.synthesize("Ciao.", VOICE, str(tmp_path / "c.pcm"))


def test_reference_is_flac_and_cached(monkeypatch, tmp_path):
    import shutil
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg non disponibile")
    fish_tts._reset_for_test()
    wav = tmp_path / "Alessia.wav"
    fish_tts.ffmpeg_tools.run_ffmpeg(["-f", "lavfi", "-i", "sine=frequency=220:duration=1",
                                      "-ar", "48000", "-ac", "1", str(wav)], timeout=60)
    monkeypatch.setattr(fish_tts.voxcpm_catalog, "sample_path", lambda vid: str(wav))
    calls = []
    real = fish_tts._encode_reference
    monkeypatch.setattr(fish_tts, "_encode_reference", lambda p, codec="flac": calls.append(p) or real(p, codec))
    ref = fish_tts.reference_for(_rec())
    assert ref["format"] == "flac" and ref["transcript"] == "Testo del campione."
    assert fish_tts.reference_for(_rec()) is ref and len(calls) == 1
    # Drama 3: WAV mono a 44,1 kHz, in cache a parte
    import base64
    import io
    import wave
    wref = fish_tts.reference_for(_rec(), "wav")
    assert wref["format"] == "wav" and len(calls) == 2 and fish_tts.reference_for(_rec(), "wav") is wref
    with wave.open(io.BytesIO(base64.b64decode(wref["data"]))) as w:
        assert (w.getnchannels(), w.getframerate(), w.getsampwidth()) == (1, SR, 2)
    fish_tts._reset_for_test()


def test_other_sample_rate_is_resampled(fish_env, monkeypatch, tmp_path):
    def _transcode(src, dst, *, out_rate, in_rate=None, **kw):
        assert out_rate == SR and in_rate == 24000
        pathlib.Path(dst).write_bytes(_pcm(1.0))
        return True

    monkeypatch.setattr(fish_tts.ffmpeg_tools, "pcm_transcode", _transcode)
    monkeypatch.setattr(gt, "openrouter_call", _Calls(_ok(1.0, rate=24000)))
    res = fish_tts.synthesize("Ciao.", VOICE, str(tmp_path / "c.pcm"))
    assert res["bytes_written"] == len(_pcm(1.0))


def test_rpm_limiter_waits_for_the_window(fish_env, monkeypatch):
    monkeypatch.setenv("ABM_FISH_RPM", "2")
    now = types.SimpleNamespace(t=1000.0)
    slept = []

    def _sleep(s):
        slept.append(s)
        now.t += s

    for _ in range(3):
        ch = fish_tts._take_channel(_sleep, lambda: now.t)
        fish_tts._channel_gates[ch].release()
    assert ch == "openrouter" and sum(slept) >= 59


# --- anteprima contestuale -------------------------------------------------------------

def test_preview_skips_the_queue_and_caps_the_timeout(fish_env, monkeypatch, tmp_path):
    """L'anteprima non aspetta i posti ne' il limite al minuto dei libri in
    corso, ma si conta nella finestra; timeout dell'anteprima, non del chunk."""
    monkeypatch.setenv("ABM_FISH_RPM", "1")
    monkeypatch.setenv("ABM_FISH_PREVIEW_TIMEOUT_S", "30")
    monkeypatch.setattr(fish_tts, "slot", lambda timeout=None: pytest.fail("niente fila"))
    fish_tts._rpm_note()                                  # finestra gia' piena
    calls = _Calls(_ok(2.0))
    monkeypatch.setattr(gt, "openrouter_call", calls)
    res = fish_tts.synthesize("Ciao.", VOICE, str(tmp_path / "c.pcm"), max_attempts=1,
                              preview=True, sleep=lambda s: pytest.fail("nessuna attesa"))
    assert res["success"] and calls.seen[0]["timeout_ms"] == 30000
    assert len(fish_tts._rpm_hits) == 2


def test_preview_rate_limit_fails_at_once(fish_env, monkeypatch, tmp_path):
    lim = TransportError("rate", kind="rate_limited", http_status=429, retry_after_sec=7)
    calls = _Calls(lim, _ok())
    monkeypatch.setattr(gt, "openrouter_call", calls)
    with pytest.raises(RuntimeError):
        fish_tts.synthesize("Ciao.", VOICE, str(tmp_path / "c.pcm"), max_attempts=1,
                            preview=True, sleep=lambda s: pytest.fail("nessuna attesa"))
    assert len(calls.seen) == 1


def test_preview_error_codes():
    body, status = fish_tts.preview_error(fish_tts.FishQuotaExhausted("q"))
    assert status == 503 and body["code"] == "preview_unavailable"
    body, status = fish_tts.preview_error(fish_tts.FishVoiceUnavailable("u"))
    assert status == 503 and body["code"] == "unavailable"
    body, status = fish_tts.preview_error(RuntimeError("x"))
    assert status == 502 and body["code"] == "tts_failed"
    for exc in (fish_tts.FishQuotaExhausted("q"), RuntimeError("x")):
        testo = fish_tts.preview_error(exc)[0]["error"].lower()
        assert "fish" not in testo and "openrouter" not in testo


def test_preview_cap_limits(fish_env, monkeypatch):
    assert fish_tts.preview_cap_limits() == ((300, 3), (86400, 30))
    monkeypatch.setenv("ABM_FISH_PREVIEW_CAP", "0")
    assert fish_tts.preview_cap_limits() == ((86400, 30),)
    monkeypatch.setenv("ABM_FISH_PREVIEW_CAP_PER_DAY", "0")
    assert fish_tts.preview_cap_limits() == ()
    fish_tts.record_preview("c1")
    assert fish_tts.preview_cap_block("c1") is None


def test_preview_cap_window_and_day(fish_env, monkeypatch):
    import time
    t0 = float(int(time.time()))     # la potatura al salvataggio usa l'ora vera
    for i in range(3):
        fish_tts.record_preview("c1", now=t0 + i)
    blocco = fish_tts.preview_cap_block("c1", now=t0 + 10)
    assert blocco == {"used": 3, "cap": 3, "reset_in_seconds": 290}
    assert fish_tts.preview_cap_block("c2", now=t0 + 10) is None      # per client
    assert fish_tts.preview_cap_block("c1", now=t0 + 301) is None
    # tetto del giorno: 30 anteprime distanziate passano la finestra breve
    for i in range(3, 30):
        fish_tts.record_preview("c1", now=t0 + i * 400)
    blocco = fish_tts.preview_cap_block("c1", now=t0 + 30 * 400)
    assert blocco["cap"] == 30 and blocco["used"] == 30
    assert fish_tts.preview_cap_block("c1", now=t0 + 86400 + 1) is None


def test_preview_cap_prunes_old_clients(fish_env):
    fish_tts.record_preview("vecchio", now=1.0)
    fish_tts.record_preview("nuovo")
    doc = json.loads(fish_tts.fileio.data_path("fish_tts_previews.json").read_text(encoding="utf-8"))
    assert list(doc) == ["nuovo"]


@pytest.fixture
def preview_job(fish_env, monkeypatch, tmp_path):
    import audiobook_app
    from epub_to_tts import BookInfo, Chapter
    monkeypatch.setenv("ABM_S3PRO_ENABLE", "1")
    # L'anteprima resta in cache nella cartella del job: mai quella vera.
    monkeypatch.setattr(audiobook_app, "UPLOAD_DIR", tmp_path)
    audiobook_app._invalidate_voices_cache()
    audiobook_app.app.config["TESTING"] = True
    job_id = "fish-preview-1"
    testo = "Era una notte buia e tempestosa. " * 30
    ch = Chapter(index=0, title="Cap0", text=testo)
    info = BookInfo(title="T", author="A", language="it", chapters=[ch],
                    total_words=ch.word_count, total_chars=ch.char_count,
                    estimated_duration_minutes=1.0)
    with audiobook_app._jobs_lock:
        audiobook_app.jobs[job_id] = {"info": info, "status": "analyzed", "preview_text": testo}
    yield audiobook_app, job_id
    with audiobook_app._jobs_lock:
        audiobook_app.jobs.pop(job_id, None)
    audiobook_app._invalidate_voices_cache()


@pytest.mark.skipif(__import__("shutil").which("ffmpeg") is None, reason="ffmpeg non disponibile")
def test_preview_route_reads_the_book_excerpt(preview_job, monkeypatch):
    app_mod, job_id = preview_job
    seen = {}

    def _fake(text, voice_id, output_path, rate="+0%", max_attempts=None, preview=False, **kw):
        seen.update(text=text, voice=voice_id, rate=rate, attempts=max_attempts, preview=preview)
        with open(output_path, "wb") as fh:
            fh.write(_pcm(0.2))
        return {"success": True, "sample_rate": SR, "bytes_written": len(_pcm(0.2))}

    monkeypatch.setattr(fish_tts, "synthesize", _fake)
    r = app_mod.app.test_client().get(f"/api/preview_audio/{job_id}",
                                      query_string={"voice": VOICE, "rate": "+10%"})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.mimetype == "audio/mpeg"
    assert seen["voice"] == VOICE and seen["preview"] and seen["attempts"] == 1
    assert seen["rate"] == "+10%" and seen["text"].startswith("Era una notte buia")
    assert 250 <= len(seen["text"]) <= 400
    # contata una volta: la stessa anteprima dalla cache non consuma il tetto
    client = next(iter(json.loads(
        fish_tts.fileio.data_path("fish_tts_previews.json").read_text(encoding="utf-8")).values()))
    assert len(client) == 1


@pytest.mark.skipif(__import__("shutil").which("ffmpeg") is None, reason="ffmpeg non disponibile")
def test_preview_route_counts_and_caps_per_client(preview_job, monkeypatch):
    app_mod, job_id = preview_job
    monkeypatch.setenv("ABM_FISH_PREVIEW_CAP", "2")
    calls = []

    def _fake(text, voice_id, output_path, rate="+0%", **kw):
        calls.append(rate)
        with open(output_path, "wb") as fh:
            fh.write(_pcm(0.2))
        return {"success": True, "sample_rate": SR}

    monkeypatch.setattr(fish_tts, "synthesize", _fake)
    client = app_mod.app.test_client()
    client.set_cookie(app_mod._CLIENT_COOKIE_NAME, "cid-studio-test")
    url = f"/api/preview_audio/{job_id}"
    assert client.get(url, query_string={"voice": VOICE, "rate": "+0%"}).status_code == 200
    assert client.get(url, query_string={"voice": VOICE, "rate": "+0%"}).status_code == 200  # cache
    assert client.get(url, query_string={"voice": VOICE, "rate": "+10%"}).status_code == 200
    r = client.get(url, query_string={"voice": VOICE, "rate": "+20%"})
    assert r.status_code == 429 and len(calls) == 2
    body = r.get_json()
    assert body["error"] == "preview_cap_exceeded" and body["used"] == 2 and body["cap"] == 2
    assert 0 < body["reset_in_seconds"] <= 300


def test_preview_route_maps_the_daily_quota(preview_job, monkeypatch):
    app_mod, job_id = preview_job

    def _dead(*a, **kw):
        raise fish_tts.FishQuotaExhausted("finita")

    monkeypatch.setattr(fish_tts, "synthesize", _dead)
    monkeypatch.setattr(app_mod, "_preview_ffmpeg_ok", lambda: True)
    r = app_mod.app.test_client().get(f"/api/preview_audio/{job_id}", query_string={"voice": VOICE})
    assert r.status_code == 503 and r.get_json()["code"] == "preview_unavailable"


def test_voices_expose_the_preview_timeout(preview_job):
    app_mod, _ = preview_job
    data = app_mod.app.test_client().get("/api/voices").get_json()
    assert data["_fish"]["preview_timeout_ms"] == (fish_tts.preview_timeout_sec() + 5) * 1000


def _js_fn(js, firma):
    i = js.index(firma)
    return js[i:js.index("\n}\n", i)]


def test_frontend_studio_has_the_contextual_preview():
    """Lo studio mostra il bottone dell'anteprima (non il box del campione),
    la chiede via fetch per leggere gli errori, col suo timeout."""
    js = spa_js()
    assert "!_isFishVoiceId(_pvId)" in _js_fn(js, "function _updatePreviewBtn(")
    modello = _js_fn(js, "function _onPremiumModelChanged(")
    assert "sampleRow.hidden=!(vox&&inPremium&&!studio)" in modello
    assert "if(studio)_pauseVoxcpmSample();" in modello
    assert "_isGeminiVoice(voice)||_isFishVoiceId(voice)" in _js_fn(js, "async function previewRead(")
    assert "{s3pro:data._fish.preview_timeout_ms}" in js


def test_chunk_wrapper_silence_at_44k_on_fatal(fish_env, monkeypatch, tmp_path):
    monkeypatch.setattr(gt, "openrouter_call", _Calls(TransportError("no", kind="content_rejected")))
    out = tmp_path / "c.pcm"
    fi = {}
    assert premium_chunk.generate_chunk_pcm_fish("Ciao.", VOICE, str(out), failure_info=fi) is False
    assert out.stat().st_size == SR * 2 and fi["reason"] == "synthesize_failed"


def test_chunk_wrapper_reraises_unavailable(fish_env, monkeypatch, tmp_path):
    monkeypatch.setattr(gt, "openrouter_call", _Calls(TransportError("x", kind="fatal")))
    with pytest.raises(fish_tts.FishUnavailable):
        premium_chunk.generate_chunk_pcm_fish("Ciao.", VOICE, str(tmp_path / "c.pcm"))


# --- quota giornaliera e pre-sintesi -----------------------------------------------------

def test_preflight(fish_env, monkeypatch):
    monkeypatch.setattr(gt, "openrouter_free_requests_left", lambda: 50)
    fish_tts.preflight(50)
    with pytest.raises(fish_tts.FishQuotaExhausted):
        fish_tts.preflight(51)
    monkeypatch.setattr(gt, "openrouter_free_requests_left", lambda: None)
    fish_tts.preflight(5000)                                    # nessun limite noto

    def _down():
        raise TransportError("x", kind="retryable")

    monkeypatch.setattr(gt, "openrouter_free_requests_left", _down)
    fish_tts.preflight(5000)                                    # controllo fallito: non blocca
    monkeypatch.setenv("ABM_FISH_OR_MODEL", "fish-audio/s3-pro")
    monkeypatch.setattr(gt, "openrouter_free_requests_left", lambda: pytest.fail("non serve"))
    fish_tts.preflight(5000)                                    # canale a pagamento


def test_presynth_runs_preflight_on_chunks_to_do(fish_env, monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(fish_tts, "preflight", lambda n, voice=None: asked.append(n))

    def _fake(text, voice, path, emotion=None, rate="+0%", failure_info=None, cancelled=None):
        return {"success": True, "bytes_written": SR * 2, "sample_rate": SR,
                "billable_chars": len(text)}

    monkeypatch.setattr(ge, "generate_chunk_pcm_fish", _fake)
    plan = [{"text": f"chunk {i}"} for i in range(5)]
    job = {"fish_actual": ge._new_direct_actual()}
    out = ge._direct_presynth(job, "fish", plan, tmp_path, VOICE, emotion=None, rate="+0%",
                              check_cancelled=lambda: False, start_time=0.0, skip={0, 1})
    assert asked == [3] and sorted(out) == [2, 3, 4]
    assert job["fish_actual"]["model_key"] == "s3pro" and job["fish_actual"]["audio_seconds"] == 3.0


def test_presynth_marks_silent_chunks_before_a_restart(fish_env, monkeypatch, tmp_path):
    """Un riavvio in mezzo alla pre-sintesi non riusa il silenzio di ripiego:
    i chunk falliti sono segnati subito, prima dell'assemblaggio."""
    monkeypatch.setattr(fish_tts, "preflight", lambda n, voice=None: None)

    def _fake(text, voice, path, emotion=None, rate="+0%", failure_info=None, cancelled=None):
        pathlib.Path(path).write_bytes(_pcm(1.0))
        return False if text == "muto" else {"success": True, "bytes_written": SR * 2, "sample_rate": SR,
                                             "billable_chars": len(text)}

    monkeypatch.setattr(ge, "generate_chunk_pcm_fish", _fake)
    plan = [{"text": t} for t in ("uno", "muto", "due", "tre")]
    ge._direct_presynth({}, "fish", plan, tmp_path, VOICE, emotion=None, rate="+0%",
                        check_cancelled=lambda: False, start_time=0.0)
    assert ge.chunk_reuse.read_failed(tmp_path) == {1}
    assert ge.chunk_reuse._good_chunks(tmp_path, 4, "pcm") == {0, 2}      # l'ultimo si rifa' sempre


def test_presynth_stops_before_any_chunk_when_quota_is_short(fish_env, monkeypatch, tmp_path):
    monkeypatch.setattr(gt, "openrouter_free_requests_left", lambda: 1)
    monkeypatch.setattr(ge, "generate_chunk_pcm_fish", lambda *a, **k: pytest.fail("nessun chunk"))
    with pytest.raises(fish_tts.FishUnavailable):
        ge._direct_presynth({}, "fish", [{"text": "a"}, {"text": "b"}], tmp_path, VOICE,
                            emotion=None, rate="+0%", check_cancelled=lambda: False, start_time=0.0)


def test_audit_tags_and_labels(fish_env, monkeypatch):
    job = {"fish_actual": ge._new_direct_actual()}
    ge._accumulate_direct_actual(job, "fish", {"text": "ciao"},
                                 {"billable_chars": 4, "bytes_written": SR * 2, "sample_rate": SR})
    recs = []
    monkeypatch.setattr(ge.gemini_cost_audit, "append_record", recs.append)
    ge._write_fish_audit("J", job, VOICE, "it", "completed")
    assert recs and recs[0]["provider"] == "fish" and recs[0]["model_key"] == "s3pro"
    assert recs[0]["google_cost_eur_actual"] == 0.0 and recs[0]["audio_seconds_actual"] == 1.0
    info = types.SimpleNamespace(title="Libro", author="Autore", language="it")
    tags = ge._generation_tags({}, info, VOICE, "+0%")
    assert tags["abm_model"] == fish_tts.MODEL_LABEL and tags["abm_voice"] == "Alessia"
    assert tags["abm_language"] == "it-IT"
    assert ge._friendly_voice_name(VOICE) == "Alessia"
    assert ge._premium_model_label(VOICE) == fish_tts.MODEL_LABEL


def test_model_gate(fish_env, monkeypatch):
    import audiobook_app
    with audiobook_app.app.test_request_context():
        resp, status = audiobook_app._premium_model_gate(VOICE)          # modello spento
        assert status == 400 and resp.get_json()["model_key"] == "s3pro"
        monkeypatch.setenv("ABM_S3PRO_ENABLE", "1")
        assert audiobook_app._premium_model_gate(VOICE) is None
        monkeypatch.delenv("ABM_OPENROUTER_API_KEY")
        resp, status = audiobook_app._premium_model_gate(VOICE)
        assert status == 400 and resp.get_json()["error"] == "fish_not_configured"
    assert audiobook_app._voice_plan_info(VOICE) == ("premium", "s3pro")


# --- trasporto OpenRouter: aggiunte per Fish ------------------------------------------------

class _Resp:
    def __init__(self, status_code, content=b"", headers=None, payload=None):
        self.status_code = status_code
        self.content = content
        self.headers = headers or {}
        self._payload = payload
        self.text = json.dumps(payload or {})

    def json(self):
        if self._payload is None:
            raise ValueError("non JSON")
        return self._payload


def test_transport_reports_sample_rate_and_daily_quota():
    ok = _Resp(200, b"\x01\x02", {"Content-Type": "audio/pcm;rate=44100;channels=1"})
    assert gt._interpret_openrouter_response(ok)["sample_rate"] == 44100
    assert gt._or_sample_rate("audio/pcm") is None and gt._or_sample_rate("audio/pcm;rate=x") is None
    day = _Resp(429, headers={"Content-Type": "application/json"},
                payload={"error": {"message": "Rate limit exceeded: free-models-per-day. "
                                              "Add 10 credits to unlock 1000 free model requests per day",
                                   "code": 429}})
    with pytest.raises(TransportError) as ei:
        gt._interpret_openrouter_response(day)
    assert ei.value.kind == "quota_daily"
    minute = _Resp(429, headers={"Content-Type": "application/json", "Retry-After": "12"},
                   payload={"error": {"message": "Rate limit exceeded: free-models-per-min.",
                                      "code": 429}})
    with pytest.raises(TransportError) as ei:
        gt._interpret_openrouter_response(minute)
    assert ei.value.kind == "rate_limited"


def test_transport_extra_payload_and_optional_voice(monkeypatch):
    monkeypatch.setenv("ABM_OPENROUTER_API_KEY", "k")
    seen = {}

    def _post(url, headers=None, json=None, timeout=None):
        seen.update(body=json)
        return _Resp(200, b"\x01\x02", {"Content-Type": "audio/pcm;rate=44100;channels=1"})

    monkeypatch.setattr(gt.requests, "post", _post)
    gt.openrouter_call(final_text="Ciao.", voice_name=None, model_key="s3pro",
                       model_id="fish-audio/s3-pro:free", timeout_ms=1000, temperature=None,
                       extra={"speed": 1.1, "provider": {"data_collection": "deny"}})
    assert "voice" not in seen["body"]
    assert seen["body"]["speed"] == 1.1 and seen["body"]["provider"] == {"data_collection": "deny"}


def test_free_requests_left(monkeypatch):
    monkeypatch.setenv("ABM_OPENROUTER_API_KEY", "sk-or-segreta")
    body = {"data": {"free_model_daily_requests": {"used": 10, "limit": 1000, "remaining": 990}}}
    monkeypatch.setattr(gt.requests, "get", lambda url, headers=None, timeout=None:
                        _Resp(200, payload=body))
    assert gt.openrouter_free_requests_left() == 990
    monkeypatch.setattr(gt.requests, "get", lambda url, headers=None, timeout=None:
                        _Resp(200, payload={"data": {}}))
    assert gt.openrouter_free_requests_left() is None
    monkeypatch.setattr(gt.requests, "get", lambda url, headers=None, timeout=None:
                        _Resp(401, payload={}))
    with pytest.raises(TransportError) as ei:
        gt.openrouter_free_requests_left()
    assert "segreta" not in str(ei.value)
    monkeypatch.delenv("ABM_OPENROUTER_API_KEY")
    with pytest.raises(TransportError) as ei:
        gt.openrouter_free_requests_left()
    assert ei.value.kind == "fatal"


# --- Drama 3 in proprio (solo catalogo, spec console §10) ----------------------------

DRAMA = "fish:drama3:it-IT/Alessia"


@pytest.fixture
def drama_env(fish_env, monkeypatch):
    monkeypatch.setenv("ABM_FISH_SELFHOSTED_URL", "http://127.0.0.1:5640/drama3/")
    monkeypatch.setenv("ABM_FISH_SELFHOSTED_TOKEN", "tok-segreto")
    for name in ("ABM_FISH_DRAMA3_CONCURRENCY", "ABM_FISH_DRAMA3_CHUNK_CHARS", "ABM_DRAMA3_ENABLE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(fish_tts, "reference_for",
                        lambda rec, codec="flac": {"data": "QUJD", "format": codec,
                                                   "transcript": rec["transcript"]})


def _wav(seconds, rate=SR, channels=1):
    import io
    import wave
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * channels * int(rate * seconds))
    return buf.getvalue()


def test_drama3_invisible_and_refused_without_selfhosted_url(fish_env, monkeypatch):
    """Licenza: senza ABM_FISH_SELFHOSTED_URL Drama 3 non compare e non parte,
    nemmeno con S3 Pro acceso (l'unita' di produzione non la imposta mai)."""
    import audiobook_app
    monkeypatch.delenv("ABM_FISH_SELFHOSTED_URL", raising=False)
    monkeypatch.setenv("ABM_S3PRO_ENABLE", "1")
    assert not fish_tts.drama3_available() and not fish_tts.is_available(DRAMA)
    assert all(e["model_key"] == "s3pro" for e in fish_tts.get_voices()["it"])
    assert not tts_engines.ENGINES["fish"].is_available(DRAMA)
    with audiobook_app.app.test_request_context():
        resp, status = audiobook_app._premium_model_gate(DRAMA)
        assert status == 400 and resp.get_json() == {"error": "fish_not_configured",
                                                      "error_code": "voice_model_disabled",
                                                      "model_key": "drama3"}
    with pytest.raises(fish_tts.FishUnavailable):
        fish_tts.synthesize("Ciao.", DRAMA, "x.pcm")
    # l'interruttore del modello lo spegne anche con l'URL
    monkeypatch.setenv("ABM_FISH_SELFHOSTED_URL", "http://127.0.0.1:5640/drama3")
    assert fish_tts.drama3_available()
    monkeypatch.setenv("ABM_DRAMA3_ENABLE", "0")
    assert not fish_tts.drama3_available()


def test_drama3_voices_chunk_and_workers(drama_env, monkeypatch):
    # S3 Pro spento, Drama 3 acceso: solo le voci Drama 3, con la loro etichetta
    (entry,) = fish_tts.get_voices()["it"]
    assert entry["id"] == DRAMA and entry["model_key"] == "drama3"
    assert entry["model_label"] == fish_tts.DRAMA3_MODEL_LABEL and "fish" not in entry["model_label"].lower()
    monkeypatch.setenv("ABM_S3PRO_ENABLE", "1")
    assert [e["model_key"] for e in fish_tts.get_voices()["it"]] == ["s3pro", "drama3"]
    assert fish_tts.parse_voice_id(DRAMA) == ("drama3", "it-IT", "Alessia")
    assert fish_tts.voice_record(DRAMA)["name"] == "Alessia"
    assert voice_utils.voice_model_key(DRAMA) == "drama3"
    eng = tts_engines.ENGINES["fish"]
    assert eng.chunk_max_chars("it", DRAMA) == 700 and eng.chunk_max_chars("it", VOICE) == 3000
    monkeypatch.setenv("ABM_FISH_DRAMA3_CHUNK_CHARS", "5000")
    assert eng.chunk_max_chars("it", DRAMA) == 700                 # tetto dei token del server
    assert eng.direct_workers(DRAMA) == 64 and eng.direct_workers(VOICE) == 8
    assert ge._premium_model_label(DRAMA) == fish_tts.DRAMA3_MODEL_LABEL


def test_drama3_call_sends_inline_wav_reference_with_token(drama_env, monkeypatch, tmp_path):
    seen = {}

    def _post(url, json, headers, timeout):
        seen.update(url=url, body=json, headers=headers, timeout=timeout)
        return _DirectResp(200, _wav(1.0))

    monkeypatch.setattr(fish_tts.requests, "post", _post)
    # niente quote: anche coi canali S3 Pro tutti fuori Drama 3 legge
    monkeypatch.delenv("ABM_OPENROUTER_API_KEY")
    out = fish_tts.synthesize("Ciao a tutti.", DRAMA, str(tmp_path / "c.pcm"))
    assert out["channel"] == "drama3" and out["sample_rate"] == SR
    assert seen["url"] == "http://127.0.0.1:5640/drama3/v1/audio/speech"
    assert seen["headers"]["Authorization"] == "Bearer tok-segreto"
    body = seen["body"]
    assert body["input"] == "Ciao a tutti." and body["response_format"] == "wav" and "speed" not in body
    assert body["references"] == [{"data": "QUJD", "media_type": "audio/wav", "text": "Testo del campione."}]
    assert "seed" not in body and "language" not in body             # rifiutati da Drama 3
    assert (tmp_path / "c.pcm").read_bytes() == _pcm(1.0)
    fish_tts.preflight(10 ** 6, voice=DRAMA)                         # nessuna quota da controllare


@pytest.mark.parametrize("preview", [False, True])
def test_drama3_never_gets_the_speed(drama_env, tempo, monkeypatch, tmp_path, preview):
    """Il suo server ricampiona e sposta il tono: velocita' della voce e del
    libro si applicano al PCM ricevuto."""
    bodies = []
    monkeypatch.setattr(fish_tts.requests, "post",
                        lambda url, json, **k: bodies.append(json) or _DirectResp(200, _wav(2.0)))
    record = fish_tts.voice_record
    monkeypatch.setattr(fish_tts, "voice_record", lambda v: dict(record(v), speed=0.9))
    out = tmp_path / "c.pcm"
    res = fish_tts.synthesize("Ciao.", DRAMA, str(out), rate="+20%", preview=preview)
    assert "speed" not in bodies[0] and tempo == [(pytest.approx(1.08), SR)]
    assert res["bytes_written"] == out.stat().st_size == len(_pcm(2.0 / 1.08))


@pytest.mark.parametrize("status,message,kind", [
    (503, "nessun pod", "rate_limited"),
    (502, "bad gateway", "rate_limited"),
    (429, "busy", "rate_limited"),
    (401, "unauthorized", "fatal"),
    (400, "references.data must include valid base64", "fatal"),
    (400, "input too long", "retryable"),
    (500, "boom", "retryable"),
])
def test_drama3_errors_map_to_transport_kinds(status, message, kind):
    err = fish_tts._selfhosted_error(_DirectResp(status, js={"message": message}))
    assert err.kind == kind and err.http_status == status and "tok-" not in str(err)


def test_drama3_waits_for_the_pod_without_spending_attempts(drama_env, monkeypatch, tmp_path):
    answers = [_DirectResp(503, js={}), _DirectResp(503, js={}), _DirectResp(200, _wav(1.0))]
    monkeypatch.setattr(fish_tts.requests, "post", lambda *a, **k: answers.pop(0))
    waits = []
    out = fish_tts.synthesize("Ciao.", DRAMA, str(tmp_path / "c.pcm"), max_attempts=1,
                              sleep=waits.append)
    assert out["success"] and waits == [20, 20]


def test_drama3_truncated_or_bad_audio_is_retried(drama_env, monkeypatch, tmp_path):
    text = "Parola " * 100                                              # 700 caratteri
    answers = [_DirectResp(200, _wav(73.0)),                            # al tetto dei token
               _DirectResp(200, b"non wav"),
               _DirectResp(200, _wav(1.0, channels=2)),
               _DirectResp(200, _wav(50.0, rate=24000))]                # ricampionato
    monkeypatch.setattr(fish_tts.requests, "post", lambda *a, **k: answers.pop(0))
    monkeypatch.setattr(fish_tts, "_resample", lambda pcm, rate, path: _pcm(len(pcm) / 2 / rate))
    out = fish_tts.synthesize(text, DRAMA, str(tmp_path / "c.pcm"), sleep=lambda s: None)
    assert out["success"] and out["bytes_written"] == len(_pcm(50.0)) and not answers
    # soglie sue: 20 s per 700 caratteri vanno per S3 Pro, non per Drama 3
    assert fish_tts._check_duration(700, len(_pcm(20.0))) is None
    assert "corto" in fish_tts._check_duration(700, len(_pcm(20.0)), drama=True)
    assert fish_tts._check_duration(700, len(_pcm(30.0)), drama=True) is None


def test_drama3_fatal_does_not_switch_to_s3pro_channels(drama_env, monkeypatch, tmp_path):
    monkeypatch.setenv("ABM_FISH_BACKEND", "openrouter,fish")
    monkeypatch.setenv("ABM_FISH_API_KEY", "sk-fish-test")
    monkeypatch.setattr(fish_tts.requests, "post", lambda *a, **k: _DirectResp(401, js={}))
    monkeypatch.setattr(gt, "openrouter_call", lambda **kw: pytest.fail("mai su S3 Pro"))
    with pytest.raises(fish_tts.FishUnavailable):
        fish_tts.synthesize("Ciao.", DRAMA, str(tmp_path / "c.pcm"), sleep=lambda s: None)
