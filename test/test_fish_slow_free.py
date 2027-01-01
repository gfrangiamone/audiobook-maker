"""Modello gratuito dello studio troppo lento: il chunk passa a quello a
credito e il gratuito si riprova dopo la pausa.

Dal 28/12/2026 `s3-pro-free` rispondeva sempre, ma a 0,4 secondi di audio al
secondo: nessun errore, nessun timeout, e un libro durava ore. Le risposte
qui le da' un server HTTP vero, perche' e' `requests` a decidere come si
presenta un audio che non arriva.

Chi parte tardi non e' per forza lento a leggere: una lettura sola, la sonda,
aspetta di piu' mentre le altre vanno avanti a credito.
"""
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import fish_tts
import gemini_transport as gt

VOICE = "fish:s3pro:it-IT/Alessia"
FREE, PAID = "s3-pro-free", "s3-pro"
SECOND = fish_tts.SAMPLE_RATE * 2                     # byte di un secondo di audio


@pytest.fixture
def server(monkeypatch):
    """`plan[modello]` e' la lista di (attesa, secondi di audio) da mandare, o
    uno status d'errore; `drop` chiude la connessione a meta'."""
    pytest.importorskip("msgpack")

    class _Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            model = self.headers["model"]
            srv.seen.append(model)
            plan = srv.plan[model]
            if isinstance(plan, int):
                self.send_response(plan)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Transfer-Encoding", "chunked")
            try:
                headers_sent = False
                for wait, seconds in plan:
                    time.sleep(wait)
                    if not headers_sent:              # come Fish: niente prima del primo audio
                        self.end_headers()
                        headers_sent = True
                    if seconds is None:               # connessione che cade
                        self.close_connection = True
                        return
                    data = b"\x01\x00" * int(SECOND * seconds / 2)
                    self.wfile.write(b"%x\r\n" % len(data) + data + b"\r\n")
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
            except OSError:
                self.close_connection = True
                srv.cut.append(model)                 # il cliente ha chiuso

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    srv.daemon_threads = True
    srv.seen, srv.cut, srv.plan = [], [], {PAID: [(0, 2.0)]}
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    for name in ("ABM_FISH_FREE_ONLY", "ABM_FISH_FREE_MIN_SPEED", "ABM_FISH_FREE_SLOW_PAUSE_S",
                 "ABM_FISH_FREE_PAUSE_S", "ABM_FISH_ATTEMPTS"):
        monkeypatch.delenv(name, raising=False)
    for name, value in (("ABM_FISH_BACKEND", "fish"), ("ABM_FISH_API_KEY", "sk-fish-test"),
                        ("ABM_FISH_DIRECT_MODEL", f"{FREE},{PAID}"), ("ABM_FISH_FREE_UNTIL", "never")):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(fish_tts, "DIRECT_API_URL", f"http://127.0.0.1:{srv.server_port}/v1/tts")
    monkeypatch.setattr(fish_tts, "_FREE_SLOW_GRACE_S", 0.4)
    monkeypatch.setattr(fish_tts, "_PACE_LEAD_S", 0.15)
    monkeypatch.setattr(fish_tts, "_PACE_PROOF_S", 0.15)
    monkeypatch.setattr(fish_tts, "free_probe_s", lambda: 0.4)     # sonda come le altre
    monkeypatch.setattr(fish_tts.voxcpm_catalog, "voices", lambda: [
        {"id": "voxcpm:v2:it-IT/Alessia", "name": "Alessia", "locale": "it-IT", "lang": "it",
         "corpus": fish_tts.VOICE_CORPUS, "transcript": "Campione."}])
    monkeypatch.setattr(fish_tts, "reference_for",
                        lambda rec: {"data": "QUJD", "format": "flac", "transcript": ""})
    fish_tts._reset_for_test()
    yield srv
    fish_tts._reset_for_test()
    srv.shutdown()
    srv.server_close()


def _read(tmp_path, name="c", **kw):
    return fish_tts.synthesize("Una frase di prova.", VOICE, str(tmp_path / f"{name}.pcm"),
                               sleep=lambda s: None, **kw)


def _pause_left(model=FREE):
    hit = fish_tts._dead.get(f"fish/{model}")
    return hit[0] - time.time() if hit else 0


SLOW = {
    "primo audio in ritardo": [(3, 2.0)],
    "audio che si ferma": [(0, 0.2), (3, 2.0)],
    "audio a goccia": [(0.1, 0.05)] * 40,
}


@pytest.mark.parametrize("how", SLOW)
def test_slow_free_model_hands_the_chunk_over_while_reading(server, tmp_path, how):
    server.plan[FREE] = SLOW[how]
    started = time.monotonic()
    res = _read(tmp_path, max_attempts=1)                 # non consuma tentativi
    assert time.monotonic() - started < 2, "ha aspettato la fine del chunk"
    assert server.seen == [FREE, PAID] and res["model"] == PAID
    assert set(res["usage"]) == {PAID}                    # la lettura interrotta non costa
    assert (tmp_path / "c.pcm").stat().st_size == 2 * SECOND
    assert 890 < _pause_left() <= 900


def test_book_pays_only_while_the_free_model_is_slow(server, tmp_path, monkeypatch):
    server.plan[FREE] = SLOW["primo audio in ritardo"]
    models = [_read(tmp_path, str(i))["model"] for i in range(3)]
    assert models == [PAID] * 3 and server.seen == [FREE, PAID, PAID, PAID]
    server.plan[FREE] = [(0, 2.0)]
    now = time.time
    monkeypatch.setattr(fish_tts.time, "time", lambda: now() + 901)       # pausa finita
    assert _read(tmp_path)["model"] == FREE


def _watch(monkeypatch, pace, first, total=187, burst=0, **kw):
    """`_post_watched` di un chunk da `total` secondi di audio, con l'orologio
    finto: primo audio dopo `first` secondi, `burst` secondi d'audio di scatto
    (3 al secondo), poi `pace` secondi al secondo."""
    clock = {"t": 0.0}

    class _Resp:
        status_code = 200
        __enter__ = lambda self: self                       # noqa: E731
        __exit__ = lambda self, *a: None                    # noqa: E731

        def iter_content(self, size):
            clock["t"] += first
            for i in range(total):
                clock["t"] += 1 / (3.0 if i < burst else pace)
                yield b"\x01\x00" * (SECOND // 2)

    monkeypatch.setattr(fish_tts.requests, "post", lambda *a, **k: _Resp())
    monkeypatch.setattr(fish_tts, "time", types.SimpleNamespace(monotonic=lambda: clock["t"]))
    try:
        return len(fish_tts._post_watched(b"", {}, 1.5, **kw)) / SECOND, clock["t"]
    except gt.TransportError as e:
        assert e.provider_code == fish_tts._TOO_SLOW_CODE
        return None, clock["t"]


@pytest.mark.parametrize("pace, first", [(5.3, 3), (2.0, 5), (2.0, 25), (1.4, 4)])
def test_a_free_model_fast_enough_finishes(monkeypatch, pace, first):
    """L'ultimo e' appena sotto la soglia: il vantaggio dei primi 30 s basta a
    finire, e buttare un chunk quasi pronto costerebbe di piu'."""
    assert _watch(monkeypatch, pace, first)[0] == 187


@pytest.mark.parametrize("pace, first, by", [(0.5, 5, 50), (0.4, 48, 52), (1.0, 5, 90)])
def test_a_slow_one_is_dropped_early(monkeypatch, pace, first, by):
    done, at = _watch(monkeypatch, pace, first)
    assert done is None and at <= by


@pytest.mark.parametrize("env", [{"ABM_FISH_DIRECT_MODEL": FREE}, {"ABM_FISH_FREE_MIN_SPEED": "0"}])
def test_without_a_paid_model_or_a_limit_it_waits(server, tmp_path, monkeypatch, env):
    """Il catalogo non paga mai: un gratuito lento si aspetta fino in fondo."""
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    server.plan[FREE] = [(1.0, 2.0)]
    assert _read(tmp_path)["model"] == FREE and server.seen == [FREE]


def test_out_of_credit_the_slow_model_still_finishes_the_book(server, tmp_path):
    server.plan = {FREE: [(1.0, 2.0)], PAID: 402}
    assert _read(tmp_path)["model"] == FREE
    assert server.seen == [FREE, PAID, FREE]
    assert _pause_left() <= 0 and _pause_left(PAID) > 0


@pytest.mark.parametrize("plan", [500, [(0, 0.2), (0, None)]])
def test_a_failure_is_not_mistaken_for_slowness(server, tmp_path, monkeypatch, plan):
    """Un errore isolato costa solo il suo chunk: niente pausa lunga."""
    monkeypatch.setattr(fish_tts, "_FREE_SLOW_GRACE_S", 20)
    server.plan[FREE] = plan
    assert _read(tmp_path)["model"] == PAID and not _pause_left()


# --- la sonda ------------------------------------------------------------------

@pytest.mark.parametrize("pace, first, done", [
    (3.0, 45, True), (2.0, 80, True), (5.0, 95, False), (0.4, 48, False), (1.0, 60, False)])
def test_the_probe_judges_the_pace_not_the_late_start(monkeypatch, pace, first, done):
    """Le altre letture chiudono dopo 30 s senza audio: con 45 s di ritardo e 3 di
    passo il chunk finisce in meno di due minuti, meglio della soglia."""
    seen = []
    read, at = _watch(monkeypatch, pace, first, start_s=90, on_pace=lambda *a: seen.append(a))
    assert (read == 187) is done
    if done:
        (start, speed), = seen                          # una volta sola
        assert start == pytest.approx(first, abs=1) and speed == pytest.approx(pace, abs=0.3)
    else:
        assert not seen and at <= first + 35


def test_a_pace_just_under_the_limit_is_not_called_good(monkeypatch):
    seen = []
    assert _watch(monkeypatch, 1.4, 4, on_pace=lambda *a: seen.append(a))[0] == 187 and not seen


@pytest.mark.parametrize("first, burst", [(52, 25), (47, 27), (45, 19)])
def test_an_opening_burst_is_not_a_good_pace(monkeypatch, first, burst):
    """01/01/2027: 25 s d'audio subito, poi quasi fermo. La sonda lo diceva
    veloce e riapriva a tutti un modello lento."""
    seen = []
    done, at = _watch(monkeypatch, 0.15, first, burst=burst, start_s=90, on_pace=lambda *a: seen.append(a))
    assert done is None and not seen and at <= first + 60


def test_the_verdict_comes_after_a_minute_of_reading(monkeypatch):
    at = []
    _watch(monkeypatch, 2.0, 50, burst=25, start_s=90,
           on_pace=lambda *a: at.append(fish_tts.time.monotonic()))
    assert len(at) == 1 and 110 <= at[0] <= 112


@pytest.mark.parametrize("total, good", [(20, False), (59, False), (61, True), (187, True)])
def test_a_short_chunk_proves_nothing(monkeypatch, total, good):
    """Finisce tutto nello scatto iniziale: si tiene, ma non riapre il gratuito."""
    seen = []
    assert _watch(monkeypatch, 5.0, 45, total=total, start_s=90, on_pace=lambda *a: seen.append(a))[0] == total
    assert bool(seen) is good


def _together(tmp_path, n=4, tag="t"):
    """`n` chunk insieme, come all'avvio di un libro: il modello di ciascuno."""
    out = {}
    threads = [threading.Thread(target=lambda i=i: out.__setitem__(i, _read(tmp_path, f"{tag}{i}")["model"]))
               for i in range(n)]
    [t.start() for t in threads]
    [t.join(20) for t in threads]
    assert len(out) == n
    return sorted(out.values())


@pytest.fixture
def probe(server, monkeypatch):
    monkeypatch.setattr(fish_tts, "free_probe_s", lambda: 4)
    return server


def test_one_chunk_waits_and_brings_everybody_back(probe, tmp_path, capsys):
    probe.plan[FREE] = [(1.2, 2.0)]
    assert _together(tmp_path) == [PAID] * 3 + [FREE]
    assert probe.seen.count(FREE) == 4                     # all'avvio ci provano tutti
    assert _pause_left() <= 0, "la sonda ha letto bene e la pausa e' rimasta"
    log = capsys.readouterr().out
    assert log.count("legge bene, di nuovo per tutti: primo audio dopo 1 s") == 1
    # Ora si sa che parte tardi: nessuno lo chiude piu' prima del tempo.
    assert _together(tmp_path, tag="u") == [FREE] * 4


def test_a_burst_keeps_one_chunk_busy_not_four(probe, tmp_path, monkeypatch, capsys):
    """Dopo la pausa la sonda vede lo scatto iniziale: gli altri restano a
    credito, e il gratuito torna in pausa quando si ferma."""
    monkeypatch.setattr(fish_tts, "_PACE_PROOF_S", 1.0)
    probe.plan[FREE] = [(3, 2.0)]
    monkeypatch.setattr(fish_tts, "free_probe_s", lambda: 0.8)
    assert _together(tmp_path) == [PAID] * 4
    now = time.time
    monkeypatch.setattr(fish_tts.time, "time", lambda: now() + 901)       # pausa finita
    probe.seen.clear()
    probe.plan[FREE] = [(0.1, 0.5), (0.2, 0.1)] + [(0.2, 0.01)] * 20
    assert _together(tmp_path, n=8, tag="u") == [PAID] * 8
    assert probe.seen.count(FREE) == 1 and _pause_left() > 890
    assert "legge bene" not in capsys.readouterr().out


def test_a_short_free_chunk_is_kept_but_the_others_stay_on_credit(probe, tmp_path, monkeypatch):
    monkeypatch.setattr(fish_tts, "_PACE_PROOF_S", 5.0)
    key = f"fish/{FREE}"
    fish_tts._free_doubt.add(key)
    probe.plan[FREE] = [(0, 2.0)]
    assert _read(tmp_path)["model"] == FREE
    assert key in fish_tts._free_doubt and not fish_tts._probes


def test_while_in_doubt_only_the_probe_tries_again(probe, tmp_path, monkeypatch):
    monkeypatch.setattr(fish_tts, "free_probe_s", lambda: 0.8)
    probe.plan[FREE] = [(3, 2.0)]
    assert _together(tmp_path) == [PAID] * 4 and _pause_left() > 890
    now = time.time
    monkeypatch.setattr(fish_tts.time, "time", lambda: now() + 901)       # pausa finita
    probe.seen.clear()
    assert _together(tmp_path, tag="u") == [PAID] * 4
    assert probe.seen.count(FREE) == 1, "gli altri chunk hanno aspettato di nuovo"
    assert _pause_left() > 890                             # riparte dalla riprova


def test_a_late_loser_does_not_stop_a_model_that_reads_well(probe, tmp_path):
    """Un chunk partito poco dopo la sonda scade quando lei sta gia' leggendo:
    va a credito lui, senza rimettere in pausa il gratuito per tutti."""
    probe.plan[FREE] = [(0.5, 1.0), (0.2, 1.0)]
    out = {}
    first = threading.Thread(target=lambda: out.update(a=_read(tmp_path, "a")["model"]))
    first.start()
    time.sleep(0.45)
    probe.plan[FREE] = [(3, 2.0)]
    out["b"] = _read(tmp_path, "b")["model"]
    first.join(10)
    assert out == {"a": FREE, "b": PAID} and _pause_left() <= 0


def test_a_fast_free_model_reads_every_chunk(probe, tmp_path):
    probe.plan[FREE] = [(0, 2.0)]
    assert _together(tmp_path) == [FREE] * 4 and PAID not in probe.seen


@pytest.mark.parametrize("plan", [500, [(0, 0.2), (0, None)]])
def test_a_probe_that_fails_leaves_its_place(probe, tmp_path, plan):
    probe.plan[FREE] = plan
    _read(tmp_path)
    assert not fish_tts._probes


def test_patience(monkeypatch):
    """30 s per tutti; il doppio dell'ultima partenza buona, se recente."""
    fish_tts._reset_for_test()
    monkeypatch.delenv("ABM_FISH_FREE_PROBE_S", raising=False)
    monkeypatch.delenv("ABM_FISH_FREE_SLOW_PAUSE_S", raising=False)
    patience = lambda: fish_tts._start_patience_s("fish", FREE)       # noqa: E731
    assert patience() == 30
    for start, expected in ((3, 30), (25, 50), (70, 90)):
        fish_tts._free_reads_well("fish", FREE, start, 2.0)
        assert patience() == expected
    now = time.time
    monkeypatch.setattr(fish_tts.time, "time", lambda: now() + 901)
    assert patience() == 30
    fish_tts._probes[f"fish/{FREE}"] = threading.get_ident()
    assert patience() == 90
    fish_tts._reset_for_test()
    assert patience() == 30


def test_the_preview_is_never_the_probe(probe, tmp_path):
    """Ha 45 s in tutto: aspetta il gratuito come un chunk qualsiasi."""
    probe.plan[FREE] = [(1.2, 2.0)]
    started = time.monotonic()
    assert _read(tmp_path, preview=True)["model"] == PAID
    assert time.monotonic() - started < 1.1
    assert _pause_left() > 890                             # la prossima non aspetta


def test_defaults(monkeypatch):
    for name in ("ABM_FISH_FREE_MIN_SPEED", "ABM_FISH_FREE_SLOW_PAUSE_S", "ABM_FISH_FREE_PROBE_S"):
        monkeypatch.delenv(name, raising=False)
    assert fish_tts.free_min_speed() == 1.5 and fish_tts.free_slow_pause_s() == 900
    assert fish_tts._FREE_SLOW_GRACE_S == 30 and fish_tts.free_probe_s() == 90
    assert fish_tts._PACE_LEAD_S == 10 and fish_tts._PACE_PROOF_S == 60
    assert "retryable" in gt.TRANSPORT_KINDS
    monkeypatch.setenv("ABM_FISH_FREE_SLOW_PAUSE_S", "1")
    monkeypatch.setenv("ABM_FISH_FREE_MIN_SPEED", "-3")
    assert fish_tts.free_min_speed() == 0 and fish_tts.free_slow_pause_s() == 60
    monkeypatch.setenv("ABM_FISH_FREE_PROBE_S", "5")          # spegne la sonda: 30 s come gli altri
    assert fish_tts.free_probe_s() == 30
