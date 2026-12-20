"""Catena di flash38: API Gemini, poi Vertex, poi flash31 al suo posto.

Decisione del 20/12/2026: OpenRouter instrada sugli stessi due canali Google,
quindi non e' un ripiego. Quando cadono entrambi la stessa voce legge su
flash31 (Cloudflare) finche' una sonda non riguadagna uno dei due canali.
"""
import pytest

import free_intro
import gemini_availability
import gemini_tts
import premium_chunk
import tts_backend_state as st
from gemini_transport import TransportError

# Attese finte per il solo thread del test (conftest): nessun supervisore a vuoto.
pytestmark = pytest.mark.usefixtures("sleeps")

FATAL = TransportError("prepayment credits are depleted", kind="fatal")


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    st.init(str(tmp_path))
    gemini_availability.init(str(tmp_path))
    gemini_tts._BACKEND = {}
    for env in ("ABM_GEMINI_BACKEND_FLASH31", "ABM_OPENROUTER_API_KEY",
                "ABM_VERTEX_LOCATION_FLASH38", "ABM_CF_PROBE_FIRST_SEC",
                "ABM_CF_PROBE_MAX_SEC", "ABM_CF_PROBE_ENABLE"):
        monkeypatch.delenv(env, raising=False)
    creds = tmp_path / "sa.json"
    creds.write_text("{}", encoding="utf-8")
    for env, value in (("ABM_GEMINI_BACKEND", "cloudflare"),
                       ("ABM_GEMINI_BACKEND_FLASH38", "apikey"),
                       ("ABM_GEMINI_API_KEY", "g"),
                       ("ABM_GCP_PROJECT_ID", "p"),
                       ("ABM_GOOGLE_CREDENTIALS_FILE", str(creds)),
                       ("ABM_CF_ACCOUNT_ID", "acc"), ("ABM_CF_API_TOKEN", "tok"),
                       ("ABM_OR_429_PAUSE_SEC", "60"),
                       ("ABM_CF_TRIP_FAILURES", "3"),
                       ("ABM_GEMINI_SYNTH_MAX_ATTEMPTS", "5")):
        monkeypatch.setenv(env, value)
    monkeypatch.setattr(gemini_tts, "is_available", lambda: True)
    monkeypatch.setattr(gemini_tts, "_check_rpd_cap", lambda mk: None)
    monkeypatch.setattr(gemini_tts, "_throttle_rpm", lambda mk: None)
    monkeypatch.setattr(gemini_tts, "_rpd_increment", lambda mk: None)
    gemini_tts.set_backend_switch_notifier(None)
    gemini_tts.set_backend_return_notifier(None)
    yield
    gemini_tts._BACKEND = {}
    gemini_tts.set_backend_switch_notifier(None)
    gemini_tts.set_backend_return_notifier(None)
    for mk in gemini_tts.GEMINI_MODELS:
        st.reset(mk)
        gemini_availability.clear(mk)


@pytest.fixture
def channels(monkeypatch):
    """Canali finti. `down[nome]` = errore da sollevare, assente = audio buono;
    `seen` = (canale, modello) nell'ordine. Oltre 15 chiamate il test fallisce
    invece di girare per sempre: il rischio della catena e' il rimbalzo."""
    class _Channels:
        down, seen = {}, []

        def call(self, name, kw):
            self.seen.append((name, kw["model_key"]))
            assert len(self.seen) <= 15, f"rimbalzo fra i canali: {self.seen}"
            if name in self.down:
                raise self.down[name]
            return {"pcm": b"\x00" * 48, "input_tokens": 1, "output_tokens": 1}

    ch = _Channels()
    ch.down, ch.seen = {}, []
    monkeypatch.setattr(gemini_tts, "_vertex_transport_call",
                        lambda backend=None, **kw: ch.call(backend, kw))
    monkeypatch.setattr(gemini_tts._transport, "cloudflare_call",
                        lambda **kw: ch.call("cloudflare", kw))
    monkeypatch.setattr(gemini_tts._transport, "openrouter_call",
                        lambda **kw: pytest.fail("OpenRouter non e' nella catena"))
    return ch


def _synth(tmp_path, voice="gemini:flash38:Kore", **kw):
    return gemini_tts.synthesize("ciao mondo", voice,
                                 output_path=str(tmp_path / "o.pcm"), **kw)


def _restart(tmp_path):
    """Riavvio del processo: cache persa, stato riletto dal disco."""
    gemini_tts._BACKEND = {}
    st.init(str(tmp_path))


def _both_down(channels, tmp_path):
    channels.down = {"apikey": FATAL, "vertex": TransportError("chiave revocata", kind="fatal")}
    out = _synth(tmp_path, job_id="j1")
    channels.seen.clear()
    return out


# --- configurazione ------------------------------------------------------------

@pytest.mark.parametrize("value", ["apikey", "openrouter", "cloudflare", "auto", ""])
def test_without_a_valid_choice_the_first_google_channel_is_used(monkeypatch, value):
    # `openrouter` e' il valore che l'env di prod aveva fino al 20/12/2026.
    monkeypatch.setenv("ABM_GEMINI_BACKEND_FLASH38", value)
    monkeypatch.setenv("ABM_OPENROUTER_API_KEY", "k")
    assert gemini_tts.configured_primary_backend("flash38") == "apikey"
    assert gemini_tts._resolve_backend("flash38") == "apikey"


def test_the_global_selector_does_not_move_flash38(monkeypatch):
    monkeypatch.delenv("ABM_GEMINI_BACKEND_FLASH38")
    monkeypatch.setenv("ABM_GEMINI_BACKEND", "vertex")
    assert gemini_tts._resolve_backend("flash38") == "apikey"
    assert gemini_tts._resolve_backend("flash31") == "vertex"


def test_vertex_can_be_the_primary(tmp_path, monkeypatch, channels):
    monkeypatch.setenv("ABM_GEMINI_BACKEND_FLASH38", "vertex")
    channels.down = {"vertex": FATAL}
    assert _synth(tmp_path)["backend"] == "apikey"
    assert st.state("flash38")["trip_reason"] == "vx_backend_down"


def test_a_missing_apikey_means_vertex(monkeypatch):
    monkeypatch.delenv("ABM_GEMINI_API_KEY")
    assert gemini_tts._resolve_backend("flash38") == "vertex"


def test_flash38_uses_the_global_vertex_location(monkeypatch):
    assert gemini_tts._resolve_location("flash38") == "global"
    monkeypatch.setenv("ABM_VERTEX_LOCATION_FLASH38", "eu")
    assert gemini_tts._resolve_location("flash38") == "eu"


# --- primo guasto: API Gemini -> Vertex --------------------------------------------

@pytest.mark.parametrize("err", [
    FATAL,
    TransportError("daily quota", kind="quota_daily", retry_after_sec=3600.0),
    TransportError("429", kind="rate_limited", retry_after_sec=9999.0),
], ids=["credito", "quota-giornaliera", "attesa-oltre-il-tetto"])
def test_apikey_out_of_service_moves_the_job_to_vertex(tmp_path, channels, sleeps, err):
    channels.down = {"apikey": err}
    notified = []
    gemini_tts.set_backend_switch_notifier(lambda *a: notified.append(a[:2]))
    out = _synth(tmp_path, job_id="j1")
    assert out["backend"] == "vertex" and out["attempts_used"] == 1
    assert out["model_key"] == "flash38" and "fallback_model" not in out
    assert channels.seen == [("apikey", "flash38"), ("vertex", "flash38")]
    assert sleeps == []
    s = st.state("flash38")
    assert (s["trip_reason"], s["active"], s["substitute"]) == ("ak_backend_down", "vertex", None)
    assert s["trip_detail"] == str(err) and s["probe_next_at"]
    assert notified == [("flash38", "ak_backend_down")]
    assert not gemini_tts.model_unavailable("flash38")
    _restart(tmp_path)
    assert gemini_tts._resolve_backend("flash38") == "vertex"


def test_consecutive_apikey_failures_move_to_vertex(tmp_path, channels):
    channels.down = {"apikey": TransportError("503", kind="retryable")}
    assert _synth(tmp_path)["backend"] == "vertex"
    assert [c for c, _ in channels.seen] == ["apikey"] * 3 + ["vertex"]
    assert st.state("flash38")["trip_reason"] == "ak_consecutive_failures"


def test_an_isolated_apikey_429_pauses_without_tripping(tmp_path, monkeypatch, sleeps):
    monkeypatch.setenv("ABM_CF_TRIP_FAILURES", "1")
    calls = []

    def _google(**kw):
        calls.append(kw)
        if len(calls) == 1:
            raise TransportError("429 RESOURCE_EXHAUSTED", kind="rate_limited")
        return {"pcm": b"\x00" * 48, "input_tokens": 1, "output_tokens": 1}

    monkeypatch.setattr(gemini_tts, "_vertex_transport_call", _google)
    out = _synth(tmp_path)
    assert out["backend"] == "apikey" and sleeps == [60.0]
    assert not st.is_tripped("flash38")


def test_an_empty_answer_from_google_never_trips(tmp_path, monkeypatch):
    # Un chunk che il modello non sa leggere e' un difetto del testo: va al
    # ripiego di chunk, non sposta l'intero modello.
    monkeypatch.setenv("ABM_CF_TRIP_FAILURES", "1")

    def _google(**kw):
        raise TransportError("vuota", kind="retryable") from \
            gemini_tts.GeminiEmptyResponse("vuota", retryable=True)

    monkeypatch.setattr(gemini_tts, "_vertex_transport_call", _google)
    with pytest.raises(RuntimeError):
        _synth(tmp_path)
    assert not st.is_tripped("flash38")


def test_a_late_failure_of_the_abandoned_backend_is_not_counted(tmp_path, monkeypatch):
    # Un altro thread sposta il modello mentre questa chiamata e' in volo.
    def _google(backend=None, **kw):
        if backend == "apikey":
            gemini_tts._trip_to_fallback("flash38", reason="ak_backend_down",
                                         detail="altro thread", job_id="j0")
            raise TransportError("503", kind="retryable")
        return {"pcm": b"\x00" * 48, "input_tokens": 1, "output_tokens": 1}

    monkeypatch.setattr(gemini_tts, "_vertex_transport_call", _google)
    out = _synth(tmp_path)
    assert out["backend"] == "vertex" and out["attempts_used"] == 1
    assert st.state("flash38")["trip_job_id"] == "j0"
    assert st.state("flash38")["consecutive_failures"] == 0


# --- secondo guasto: flash31 al posto di flash38 -------------------------------------

def test_both_google_channels_down_continue_on_flash31(tmp_path, channels):
    channels.down = {"apikey": FATAL, "vertex": TransportError("403", kind="retryable")}
    notified = []
    gemini_tts.set_backend_switch_notifier(lambda *a: notified.append(a[1]))
    out = _synth(tmp_path, job_id="j1")
    assert (out["backend"], out["model_key"], out["fallback_model"]) == \
        ("cloudflare", "flash31", "flash31")
    assert channels.seen == [("apikey", "flash38")] + [("vertex", "flash38")] * 3 + \
        [("cloudflare", "flash31")]
    s = st.state("flash38")
    # La causa su disco resta la prima: dice da dove e' cominciato.
    assert (s["trip_reason"], s["also_down"], s["substitute"]) == \
        ("ak_backend_down", ["vertex"], "flash31")
    assert notified == ["ak_backend_down", "vx_consecutive_failures"]
    assert not st.is_tripped("flash31")


def test_the_substitute_serves_new_chunks_and_survives_a_restart(tmp_path, channels):
    _both_down(channels, tmp_path)
    notified = []
    gemini_tts.set_backend_switch_notifier(lambda *a: notified.append(a))
    assert _synth(tmp_path)["model_key"] == "flash31"
    _restart(tmp_path)
    assert _synth(tmp_path)["model_key"] == "flash31"
    # Nessun altro tentativo sui canali caduti, nessuna seconda email.
    assert channels.seen == [("cloudflare", "flash31")] * 2 and notified == []


def test_a_split_chunk_is_accounted_on_the_substitute(tmp_path, channels):
    _both_down(channels, tmp_path)
    agg = premium_chunk._synthesize_pcm_pieces_and_concat(
        ["Prima parte.", "Seconda parte."], "gemini:flash38:Kore",
        str(tmp_path / "c.pcm"), None, 1)
    assert (agg["model_key"], agg["fallback_model"], agg["backend"]) == \
        ("flash31", "flash31", "cloudflare")


def test_the_model_stays_on_sale_while_substituted(tmp_path, monkeypatch, channels):
    monkeypatch.setenv("ABM_FLASH38_ENABLE", "true")
    _both_down(channels, tmp_path)
    assert "flash38" in gemini_tts.offered_model_keys()


def test_a_substitute_off_the_catalogue_still_reads(tmp_path, monkeypatch, channels):
    # Assetto di prod: flash31 non e' in vendita (ABM_FLASH31_ENABLE=false) ma
    # resta il terzo gradino di flash38.
    monkeypatch.setenv("ABM_FLASH31_ENABLE", "false")
    monkeypatch.setenv("ABM_FLASH38_ENABLE", "true")
    out = _both_down(channels, tmp_path)
    assert (out["model_key"], out["backend"]) == ("flash31", "cloudflare")
    assert gemini_tts.offered_model_keys() == ["flash38"]


def test_empty_answers_of_the_substitute_move_it_down_its_chain(tmp_path, channels):
    # Cloudflare risponde 200 senza audio (07/11 e 20/12/2026): tre volte, poi
    # flash31 prosegue sul suo ripiego.
    _both_down(channels, tmp_path)
    channels.down["cloudflare"] = TransportError("200 senza audio", kind="retryable", http_status=200)
    del channels.down["vertex"]
    out = _synth(tmp_path)
    assert (out["model_key"], out["backend"]) == ("flash31", "vertex")
    assert [c for c, _ in channels.seen] == ["cloudflare"] * 3 + ["vertex"]


def test_the_substitute_keeps_the_voice_and_its_own_chain(tmp_path, monkeypatch, channels):
    _both_down(channels, tmp_path)
    channels.down["cloudflare"] = TransportError("402", kind="backend_down", http_status=402)
    del channels.down["vertex"]
    seen = []
    monkeypatch.setattr(gemini_tts, "_vertex_transport_call",
                        lambda **kw: seen.append(kw) or
                        {"pcm": b"\x00" * 48, "input_tokens": 1, "output_tokens": 1})
    out = _synth(tmp_path, voice="gemini:flash38:Orus")
    assert (out["backend"], out["model_key"]) == ("vertex", "flash31")
    assert (seen[0]["voice_name"], seen[0]["model_key"]) == ("Orus", "flash31")
    assert st.is_tripped("flash31")


def test_everything_down_stops_the_job_and_hides_the_model(tmp_path, channels):
    channels.down = {"apikey": FATAL, "vertex": FATAL,
                     "cloudflare": TransportError("402", kind="backend_down", http_status=402)}
    with pytest.raises(gemini_tts.GeminiUnavailable):
        _synth(tmp_path)
    with pytest.raises(gemini_tts.GeminiUnavailable):
        _synth(tmp_path)
    assert gemini_tts.model_unavailable("flash38")


def test_apikey_alone_keeps_going_on_flash31(tmp_path, monkeypatch, channels):
    # Senza credenziali Vertex il secondo gradino manca: si scende al terzo.
    monkeypatch.delenv("ABM_GCP_PROJECT_ID")
    channels.down = {"apikey": FATAL}
    assert _synth(tmp_path)["model_key"] == "flash31"
    assert channels.seen == [("apikey", "flash38"), ("cloudflare", "flash31")]


def test_without_any_other_road_the_job_stops(tmp_path, monkeypatch, channels):
    for env in ("ABM_GCP_PROJECT_ID", "ABM_CF_API_TOKEN"):
        monkeypatch.delenv(env)
    channels.down = {"apikey": FATAL}
    with pytest.raises(gemini_tts.GeminiUnavailable):
        _synth(tmp_path)
    assert channels.seen == [("apikey", "flash38")]
    assert not st.is_tripped("flash38") and gemini_tts.model_unavailable("flash38")


def test_the_free_intro_is_not_cached_from_the_substitute(tmp_path, monkeypatch, channels):
    _both_down(channels, tmp_path)
    monkeypatch.setattr(free_intro, "pcm_to_mp3",
                        lambda *a, **kw: pytest.fail("inserto del sostituto in cache"))
    assert free_intro._synth("Ciao.", "it", "Orus", str(tmp_path / "i.mp3")) is False


# --- rientro ----------------------------------------------------------------------

def test_the_probe_returns_to_the_apikey(tmp_path, channels):
    _both_down(channels, tmp_path)
    channels.down = {}
    assert gemini_tts.probe_cloudflare("flash38") == "returned"
    assert channels.seen == [("apikey", "flash38")]
    assert not st.is_tripped("flash38") and st.state("flash38")["substitute"] is None
    assert _synth(tmp_path)["backend"] == "apikey"


def test_vertex_back_first_ends_the_substitution(tmp_path, channels):
    _both_down(channels, tmp_path)
    del channels.down["vertex"]
    returned = []
    gemini_tts.set_backend_return_notifier(lambda *a, **kw: returned.append(kw))
    assert gemini_tts.probe_cloudflare("flash38") == "partial"
    assert returned == [{"backend": "vertex"}]
    out = _synth(tmp_path)
    assert (out["backend"], out["model_key"]) == ("vertex", "flash38")
    # L'API key e' ancora giu': trip e appuntamento restano, poi rientra.
    assert st.is_tripped("flash38") and st.probe_info("flash38")["next_at"]
    _restart(tmp_path)
    assert gemini_tts._resolve_backend("flash38") == "vertex"
    del channels.down["apikey"]
    assert gemini_tts.probe_cloudflare("flash38") == "returned"
    assert returned[1:] == [{}]
    assert gemini_tts._resolve_backend("flash38") == "apikey"


def test_vertex_can_fall_again_after_a_partial_return(tmp_path, channels):
    _both_down(channels, tmp_path)
    vertex_down = channels.down.pop("vertex")
    gemini_tts.probe_cloudflare("flash38")
    channels.down["vertex"] = vertex_down
    assert _synth(tmp_path)["model_key"] == "flash31"
    assert st.state("flash38")["substitute"] == "flash31"


def test_the_probe_interval_stays_short_while_substituted(tmp_path, channels):
    _both_down(channels, tmp_path)
    for _ in range(3):
        assert gemini_tts.probe_cloudflare("flash38") == "failed"
    info = st.probe_info("flash38")
    assert info["attempts"] == 3 and info["delay_sec"] == gemini_tts._cf_probe_first_sec()
    assert "apikey" in info["last_error"] and "vertex" in info["last_error"]


def test_on_vertex_the_probe_measures_the_apikey_only(tmp_path, channels):
    channels.down = {"apikey": FATAL}
    _synth(tmp_path)
    channels.seen.clear()
    assert gemini_tts.probe_cloudflare("flash38") == "failed"
    assert channels.seen == [("apikey", "flash38")]
    # Qui la voce e' la stessa: l'attesa raddoppia come per gli altri backend.
    assert st.probe_info("flash38")["delay_sec"] == 2 * gemini_tts._cf_probe_first_sec()


def test_the_cloudflare_credit_does_not_defer_the_google_probe(tmp_path, monkeypatch, channels):
    channels.down = {"apikey": FATAL}
    _synth(tmp_path)
    channels.down = {}
    monkeypatch.setattr(st, "credit_check_enabled", lambda: True)
    monkeypatch.setattr(st, "declared_balance_usd", lambda: 10.0)
    monkeypatch.setattr(st, "credit_left_usd", lambda: 0.0)
    assert gemini_tts.probe_cloudflare("flash38") == "returned"


def test_a_trip_left_by_openrouter_does_not_exclude_a_google_channel(monkeypatch):
    # Passaggio OpenRouter -> API key con il breaker gia' scattato: OpenRouter
    # non c'e' piu', il trip non toglie nessun canale alla nuova catena.
    st.trip("flash38", reason="or_backend_down", detail="d", job_id=None, active="apikey")
    assert gemini_tts._resolve_backend("flash38") == "apikey"
    assert gemini_tts.breaker_watches("flash38", "apikey") is True


def test_google_is_watched_only_for_flash38(monkeypatch):
    monkeypatch.setenv("ABM_GEMINI_BACKEND", "apikey")
    assert gemini_tts.breaker_watches("flash38", "apikey") is True
    assert gemini_tts.breaker_watches("flash31", "apikey") is False
    assert gemini_tts.primary_is_watched("flash38") is True
    assert gemini_tts.primary_is_watched("flash31") is False
