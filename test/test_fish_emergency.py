"""Ripiego d'emergenza dello studio: catena dei modelli di libri e anteprime,
quando i blocchi passano al pod Drama 3, e vita del pod (`drama3_pod`)."""
import base64
import io
import pathlib
import types
import wave

import pytest

import drama3_pod
import fish_emergency
import fish_tts
import generation_engine as ge
import premium_chunk
from gemini_transport import TransportError

VOICE = "fish:s3pro:it-IT/Alessia"
SR = fish_tts.SAMPLE_RATE
CHAIN = "s3-pro-free,s3-pro,drama3"


def _err(status=502, kind="retryable"):
    return TransportError(f"HTTP {status}", kind=kind, http_status=status)


def _wav(seconds):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(b"\x01\x00" * int(SR * seconds))
    return buf.getvalue()


class _Resp:
    def __init__(self, status=200, content=b"", js=None, text=""):
        self.status_code, self.content, self._js, self.text = status, content, js, text
        self.headers = {}

    def json(self):
        if self._js is None:
            raise ValueError("no json")
        return self._js


@pytest.fixture
def boot_dir(tmp_path):
    folder = tmp_path / "worker"
    folder.mkdir()
    for name in drama3_pod.BOOT_FILES:
        (folder / name).write_bytes(b"#!/bin/bash\r\n")
    return folder


@pytest.fixture
def env(monkeypatch, tmp_path, boot_dir):
    """Produzione finta: API diretta coi due modelli e drama3 dietro."""
    for name in ("ABM_FISH_FREE_ONLY", "ABM_FISH_NO_GAPS", "ABM_FISH_SELFHOSTED_URL", "ABM_FISH_PREVIEW_MODEL",
                 "ABM_FISH_EMERGENCY_MAX_USD_DAY", "ABM_FISH_PREVIEW_TIMEOUT_S", "ABM_FISH_ATTEMPTS"):
        monkeypatch.delenv(name, raising=False)
    for name, value in {"ABM_FISH_BACKEND": "fish", "ABM_FISH_API_KEY": "sk-fish", "ABM_FISH_DIRECT_MODEL": CHAIN,
                        "ABM_FISH_FREE_UNTIL": "never", "ABM_S3PRO_ENABLE": "1",
                        "ABM_DATA_DIR": str(tmp_path / "data"), "ABM_FISH_EMERGENCY_RUNPOD_KEY": "rp-segreta",
                        "ABM_FISH_EMERGENCY_BOOT_DIR": str(boot_dir)}.items():
        monkeypatch.setenv(name, value)
    rec = {"id": "voxcpm:v2:it-IT/Alessia", "name": "Alessia", "locale": "it-IT", "lang": "it", "gender": "Female",
           "persona": "", "role": "", "transcript": "Campione.", "corpus": "gemini-voice-design"}
    monkeypatch.setattr(fish_tts.voxcpm_catalog, "voices", lambda: [rec])
    monkeypatch.setattr(fish_tts, "reference_for", lambda r, codec="flac": {
        "data": "QUJD", "format": codec, "transcript": r["transcript"]})
    monkeypatch.setattr(fish_tts.time, "sleep", lambda s: None)
    manager = types.SimpleNamespace(bodies=[], answer=lambda body: _Resp(200, _wav(len(body["input"]) / 14)),
                                    why="", refusal=lambda: manager.why)

    def _post(body, timeout):
        manager.bodies.append(body)
        return manager.answer(body)

    manager.post = _post
    monkeypatch.setattr(drama3_pod, "MANAGER", manager)
    fish_tts._reset_for_test()
    fish_emergency._reset_for_test()
    yield manager
    fish_tts._reset_for_test()
    fish_emergency._reset_for_test()


@pytest.fixture
def fish_api(monkeypatch):
    """L'API diretta: `answer(modello)` ritorna il PCM o solleva."""
    api = types.SimpleNamespace(models=[], timeouts=[], answer=None)

    def _call(text, ref, speed, timeout_s, model, key_index=0):
        api.models.append(model)
        api.timeouts.append(timeout_s)
        out = api.answer(model)
        if isinstance(out, Exception):
            raise out
        return b"\x02\x00" * int(SR * max(1, len(text) / 14)), SR

    monkeypatch.setitem(fish_tts._BACKEND_CALLS, "fish", _call)
    return api


def _chunk(tmp_path, text="Una frase qualunque.", name="c.pcm", **kw):
    out = tmp_path / name
    return premium_chunk.generate_chunk_pcm_fish(text, VOICE, str(out), **kw), out


# --- catene dei modelli ------------------------------------------------------------

def test_drama3_never_reaches_the_fish_api_as_a_model(env, monkeypatch):
    """Fish fattura come s3-pro i nomi che non riconosce."""
    assert fish_tts.direct_models() == ["s3-pro-free", "s3-pro"]
    assert fish_tts.direct_models(preview=True) == ["s3-pro-free", "s3-pro"]     # senza variabile sua
    monkeypatch.setenv("ABM_FISH_PREVIEW_MODEL", "s3-pro,drama3")
    assert fish_tts.direct_models(preview=True) == ["s3-pro"]
    assert fish_tts.direct_models() == ["s3-pro-free", "s3-pro"]


def test_switch_is_drama3_in_the_books_chain(env, monkeypatch):
    assert fish_tts.emergency_enabled() and fish_emergency.covers(VOICE)
    assert not fish_emergency.covers("fish:mine:abc") and not fish_emergency.covers("fish:drama3:it-IT/Alessia")
    monkeypatch.setenv("ABM_FISH_FREE_ONLY", "1")                                # catalogo
    assert not fish_tts.emergency_enabled()
    monkeypatch.delenv("ABM_FISH_FREE_ONLY")
    monkeypatch.setenv("ABM_FISH_DIRECT_MODEL", "s3-pro-free,s3-pro")
    monkeypatch.setenv("ABM_FISH_PREVIEW_MODEL", CHAIN)
    assert not fish_emergency.covers(VOICE)                                      # quella delle anteprime non conta


# --- blocchi dei libri ---------------------------------------------------------------

def test_working_channels_never_touch_the_pod(env, fish_api, tmp_path):
    fish_api.answer = lambda m: _err() if m == "s3-pro-free" else None
    res, _ = _chunk(tmp_path)
    assert res["model"] == "s3-pro" and not env.bodies


def test_permanent_outage_reads_the_block_on_the_pod(env, fish_api, tmp_path):
    fish_api.answer = lambda m: _err(402, "backend_down")
    text = " ".join(f"Frase numero {i} del capitolo." for i in range(90))        # ~2600 caratteri
    res, out = _chunk(tmp_path, text)
    assert res["model"] == "drama3" and len(env.bodies) > 3
    assert all(len(b["input"]) <= 700 for b in env.bodies)
    assert sorted(w for b in env.bodies for w in b["input"].split()) == sorted(text.split())
    assert out.stat().st_size == res["bytes_written"] and not list(tmp_path.glob("*.d*"))
    row = res["usage"]["drama3"]
    assert row["cost_usd"] == pytest.approx(row["chars"] * 1.24e-6)
    # dichiarato il guasto, il blocco dopo non passa piu' dall'API
    n = len(fish_api.models)
    assert _chunk(tmp_path)[0]["model"] == "drama3" and len(fish_api.models) == n


def test_pieces_are_cut_by_bytes_and_speed(env):
    zh = "这是一个很长的句子。" * 100
    assert max(len(p.encode()) for p in fish_emergency._pieces(zh, "+0%")) <= 700
    slow = fish_emergency._pieces("Una frase breve. " * 100, "-50%")
    assert max(map(len, slow)) <= 350


def test_isolated_failure_stays_a_gap_and_three_in_a_row_declare_the_outage(env, fish_api, tmp_path):
    fish_api.answer = lambda m: _err()
    res, _ = _chunk(tmp_path)                                    # due giri falliti: silenzio come oggi
    assert res is False and not env.bodies
    assert _chunk(tmp_path)[0]["model"] == "drama3"              # il terzo giro dichiara il guasto


def test_a_read_block_resets_the_count(env, fish_api, tmp_path):
    fish_api.answer = lambda m: _err()
    _chunk(tmp_path)
    fish_api.answer = lambda m: None
    _chunk(tmp_path)
    fish_api.answer = lambda m: _err()
    assert _chunk(tmp_path)[0] is False and not env.bodies


@pytest.mark.parametrize("err", [_err(400, "fatal"), _err(422, "content_rejected")])
def test_rejected_sample_or_text_is_not_an_outage(env, fish_api, tmp_path, err):
    fish_api.answer = lambda m: err
    try:
        assert _chunk(tmp_path)[0] is False
    except fish_tts.FishUnavailable:
        pass
    assert not env.bodies and not fish_emergency._down()


def test_implausible_audio_is_not_an_outage(env, fish_api, monkeypatch, tmp_path):
    fish_api.answer = lambda m: None
    monkeypatch.setattr(fish_tts, "_check_duration", lambda *a, **k: "audio troppo corto")
    for _ in range(4):
        assert _chunk(tmp_path)[0] is False
    assert not env.bodies


@pytest.mark.parametrize("status", [410, 500])
def test_pod_failure_fails_the_book_instead_of_leaving_a_gap(env, fish_api, tmp_path, status):
    fish_api.answer = lambda m: _err(402, "backend_down")
    env.answer = lambda body: _Resp(status, text="no")
    with pytest.raises(fish_tts.FishUnavailable):
        _chunk(tmp_path)
    assert not list(tmp_path.glob("*.d*"))


def test_unusable_pod_leaves_the_old_behaviour(env, fish_api, tmp_path):
    env.why = "tetto di spesa del giorno raggiunto"
    fish_api.answer = lambda m: _err(402, "backend_down")
    with pytest.raises(fish_tts.FishUnavailable):
        _chunk(tmp_path)
    assert not env.bodies


def _presynth(tmp_path, cancelled=lambda: False):
    job = {"fish_actual": ge._new_direct_actual()}
    out = ge._direct_presynth(job, "fish", [{"text": "Uno."}, {"text": "Due."}], tmp_path, VOICE, emotion=None,
                              rate="+0%", check_cancelled=cancelled, start_time=0.0, job_id="J")
    return job, out


def test_book_starts_even_with_every_channel_down(env, fish_api, tmp_path):
    fish_tts._mark_dead("fish", fish_tts.time.time() + 999, "quota")
    job, out = _presynth(tmp_path)
    assert [r["model"] for r in out.values()] == ["drama3", "drama3"] and not fish_api.models
    assert set(job["fish_actual"]["by_model"]) == {"drama3"}


def test_cancel_stops_the_wait_for_the_pod(env, fish_api, tmp_path):
    fish_api.answer = lambda m: _err(402, "backend_down")
    env.answer = lambda body: _Resp(503, text="pod in avvio")
    with pytest.raises(ge._CancelledError):
        _presynth(tmp_path, cancelled=lambda: bool(env.bodies))


# --- anteprima -----------------------------------------------------------------------

def _preview(tmp_path):
    return fish_tts.synthesize("Ciao a tutti.", VOICE, str(tmp_path / "p.pcm"), max_attempts=1, preview=True)


@pytest.mark.parametrize("err", [_err(), _err(402, "backend_down"), _err(429, "rate_limited"), _err(429, "quota_daily"),
                                 TransportError("timeout verso Fish", kind="retryable")])
def test_preview_tries_both_models_then_says_it_is_unavailable(env, fish_api, tmp_path, monkeypatch, err):
    fish_api.answer = lambda m: err
    with pytest.raises(RuntimeError) as ei:
        _preview(tmp_path)
    assert fish_api.models == ["s3-pro-free", "s3-pro"]
    assert not env.bodies and not fish_emergency._down()          # mai il pod, mai il guasto dei libri
    body, status = fish_emergency.preview_failure(VOICE, ei.value)
    assert (status, body["code"], body["can_generate"]) == (503, "preview_unavailable", True)
    monkeypatch.setenv("ABM_FISH_DIRECT_MODEL", "s3-pro-free,s3-pro")
    body, _ = fish_emergency.preview_failure(VOICE, ei.value)
    assert body["can_generate"] is False
    assert not any(w in body["error"].lower() for w in ("fish", "drama", "runpod"))


def test_silent_free_model_leaves_time_for_the_paid_one(env, fish_api, tmp_path):
    fish_api.answer = lambda m: _err() if m == "s3-pro-free" else None
    assert _preview(tmp_path)["model"] == "s3-pro"
    assert fish_api.timeouts[0] == 30 and fish_api.timeouts[1] >= 40


def test_preview_chain_of_its_own_does_not_stop_the_books(env, fish_api, tmp_path, monkeypatch):
    """Anteprime solo sul gratuito, a quota finita: i libri restano su s3-pro."""
    monkeypatch.setenv("ABM_FISH_PREVIEW_MODEL", "s3-pro-free")
    fish_api.answer = lambda m: _err(429, "quota_daily") if m == "s3-pro-free" else None
    with pytest.raises(fish_tts.FishUnavailable):
        _preview(tmp_path)
    assert fish_api.models == ["s3-pro-free"]
    assert _chunk(tmp_path)[0]["model"] == "s3-pro"


def test_preview_timeout_is_unavailable_and_bad_audio_is_not():
    assert fish_tts.preview_error(TimeoutError())[0]["code"] == "preview_unavailable"
    assert fish_tts.preview_error(RuntimeError("x"))[0]["code"] == "tts_failed"
    assert fish_tts.preview_error(fish_tts.FishVoiceUnavailable("x"))[0]["code"] == "unavailable"


def test_client_shows_the_two_messages_in_every_language():
    js = pathlib.Path("static/js/app.js").read_text(encoding="utf-8")
    assert "data.can_generate?'preview_unavailable_can_generate':'preview_unavailable'" in js
    i18n = pathlib.Path("templates/_fragments/i18n_data.js").read_text(encoding="utf-8")
    assert i18n.count(",preview_unavailable:\"") == i18n.count(",preview_unavailable_can_generate:\"") == 7


# --- pod -------------------------------------------------------------------------------

class _Api:
    def __init__(self):
        self.pods, self.created, self.fail, self.stuck = {}, [], None, False

    def create(self, body):
        if self.fail:
            raise self.fail
        pid = f"pod{len(self.created) + 1}"
        self.created.append(body)
        self.pods[pid] = {"id": pid, "name": body["name"], "status": "RUNNING", "cost": 3.6}
        return self.pods[pid]

    def get(self, pid):
        return self.pods.get(pid)

    def list(self):
        return list(self.pods.values())

    def set_stop_at(self, pid, when):
        self.pods[pid]["stopAt"] = when

    def delete(self, pid):
        if not self.stuck:
            self.pods.pop(pid, None)


class _Http:
    """Il gate del pod: salute, campioni, letture."""

    def __init__(self):
        self.health, self.puts, self.posts = _Resp(503), [], []

    def get(self, url, **kw):
        return self.health

    def put(self, url, data=None, **kw):
        self.puts.append(url)
        return _Resp(201)

    def post(self, url, json=None, headers=None, timeout=None):
        self.posts.append((url, json, headers))
        return _Resp(200, _wav(1.0))


BODY = {"input": "Ciao.", "response_format": "wav",
        "references": [{"data": base64.b64encode(b"voce").decode(), "media_type": "audio/wav", "text": "t"}]}


@pytest.fixture
def pods(env, monkeypatch):
    """Gestore vero con RunPod, gate e orologio finti; il ciclo lo gira il test."""
    clock = types.SimpleNamespace(t=1_800_000_000.0)
    m = drama3_pod.PodManager(api=_Api(), http=_Http(), clock=lambda: clock.t)
    m.events = []
    m._tell = lambda event, **data: m.events.append((event, data))
    monkeypatch.setattr(m, "_run", lambda: None)

    def go(seconds=0, asking=False):
        clock.t += seconds
        if asking:
            m.post(BODY, 600)
        m.tick()

    m.go = go
    return m


def _ready(m):
    m.go(asking=True)
    m.http.health = _Resp(200)
    m.go(240, asking=True)
    assert m.pod and m.pod["ready_at"]


def test_pod_lifecycle_read_idle_close_and_cost(pods):
    pods.go()
    assert not pods.api.created                                    # nessuno legge: nessun pod
    assert pods.post(BODY, 600).status_code == 503
    _ready(pods)
    body = pods.api.created[0]
    assert body["name"].startswith("abm-emergency-drama3-") and body["restarts"]["terminateOnExit"]
    assert len(body["env"]["DRAMA3_TOKEN"]) >= 32 and "rp-segreta" not in str(body)
    for _ in range(3):
        assert pods.post(BODY, 600).status_code == 200
    assert len(pods.http.puts) == 1                                # campione caricato una volta
    url, sent, headers = pods.http.posts[0]
    assert url.endswith("/v1/audio/speech") and sent["references"][0]["audio_path"].startswith("/refs/")
    assert headers["Authorization"] == f"Bearer {pods.pod['token']}"
    pods.go(299)
    assert pods.pod
    pods.go(2)
    assert pods.pod is None and not pods.api.pods
    event, data = pods.events[-1]
    assert event == "closed" and data["calls"] == 3
    assert data["cost_usd"] == pytest.approx(541 / 3600 * 3.6, abs=0.01) == pytest.approx(pods.spent_usd(), abs=0.01)


def test_boot_payload_has_linux_line_endings(boot_dir):
    import tarfile
    raw = base64.b64decode(drama3_pod.boot_payload(str(boot_dir)))
    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
        assert sorted(tar.getnames()) == sorted(drama3_pod.BOOT_FILES)
        assert tar.extractfile("start.sh").read() == b"#!/bin/bash\n"


def test_daily_cap_closes_the_pod_and_survives_a_restart(pods, env, monkeypatch):
    monkeypatch.setenv("ABM_FISH_EMERGENCY_MAX_USD_DAY", "1")
    _ready(pods)
    pods.go(900)
    assert pods.pod is None and "tetto di spesa" in pods.refusal()
    assert pods.post(BODY, 600).status_code == 410
    again = drama3_pod.PodManager(api=pods.api, http=pods.http, clock=pods.clock)
    assert "tetto di spesa" in again.refusal()


def test_unconfirmed_delete_is_retried_and_blocks_new_pods(pods):
    _ready(pods)
    pods.api.stuck = True
    pods.go(301)
    assert pods.dying and pods.pod is None
    pods.go(20, asking=True)
    assert len(pods.api.created) == 1 and pods.spent_usd() > 0
    pods.api.stuck = False
    pods.go(20, asking=True)
    assert not pods.dying and len(pods.api.created) == 2


def test_two_failed_pods_suspend_the_fallback(pods):
    pods.http.health = _Resp(500, js={"boot_error": "pesi non scaricati"})
    for _ in range(4):
        pods.go(20, asking=True)
    assert len(pods.api.created) == 2 and not pods.api.pods
    assert "pesi non scaricati" in pods.refusal() and pods.post(BODY, 600).status_code == 410
    assert pods.events[-1][0] == "blocked"


def test_nobody_waiting_closes_a_starting_pod(pods):
    pods.go(asking=True)
    pods.go(121)
    assert pods.pod is None and not pods.api.pods


def test_no_gpu_is_retried_then_refused(pods):
    pods.api.fail = drama3_pod.RunPodError("no available GPU", 500)
    pods.go(asking=True)
    assert pods.post(BODY, 600).status_code == 503
    for _ in range(11):
        pods.go(121, asking=True)
    assert pods.post(BODY, 600).status_code == 410


def test_cleanup_removes_only_our_leftovers(pods):
    pods.api.pods = {"a": {"id": "a", "name": f"abm-emergency-drama3-{pods.tag}-1", "status": "RUNNING"},
                     "b": {"id": "b", "name": f"abm-catalog-drama3-{pods.tag}-1", "status": "RUNNING"},
                     "c": {"id": "c", "name": "abm-emergency-drama3-altro0-1", "status": "RUNNING"}}
    pods._record("sparito", created_at=pods.clock() - 600, cost_h=3.6)
    pods.go()
    assert sorted(pods.api.pods) == ["b", "c"]
    assert pods.doc.read()["pods"]["sparito"]["ended_at"]


def test_missing_configuration_is_a_refusal(pods, monkeypatch):
    assert pods.refusal() == ""
    monkeypatch.delenv("ABM_FISH_EMERGENCY_RUNPOD_KEY")
    assert "ABM_FISH_EMERGENCY_RUNPOD_KEY" in pods.refusal()
    monkeypatch.setenv("ABM_FISH_EMERGENCY_RUNPOD_KEY", "k")
    monkeypatch.setenv("ABM_FISH_EMERGENCY_BOOT_DIR", "")
    assert "start.sh" in pods.refusal()


def test_admin_email_escapes_the_reason(monkeypatch):
    import email_service
    sent = []
    monkeypatch.setattr(email_service, "ADMIN_EMAIL", "a@example.com")
    monkeypatch.setattr(email_service, "_smtp_available", lambda: True)
    monkeypatch.setattr(email_service, "_send_email", lambda *a, **k: sent.append(a))
    email_service.admin_notify_tts_emergency("closed", {"reason": "<b>x</b>", "cost_usd": 0.4})
    assert "&lt;b&gt;" in sent[0][2] and "0.4" in sent[0][2]
