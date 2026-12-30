"""Fila dei chunk dello studio: chi arriva prima legge prima, e le attese
lunghe si vedono nei log.

Incidente del 30/12/2026: con 8 chunk ammessi e 5 posti verso Fish, i 3 in
attesa ricontrollavano ogni mezzo secondo e ogni chunk nuovo prendeva il posto
appena libero prima di loro. Un libro e' rimasto a 42 chunk su 43 per ore.
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import fish_tts
from gemini_transport import TransportError
from slot_gate import ArrivalLine

VOICE = "fish:s3pro:it-IT/Alessia"
PCM = b"\x00\x00" * fish_tts.SAMPLE_RATE


@pytest.fixture
def direct(monkeypatch):
    """Solo il canale diretto, con 2 posti su 4 chunk ammessi; `direct["fn"]`
    e' la chiamata finta, che riceve il testo."""
    for name, value in (("ABM_FISH_BACKEND", "fish"), ("ABM_FISH_API_KEY", "sk-fish-test"),
                        ("ABM_FISH_DIRECT_MODEL", "s3-pro-free"), ("ABM_FISH_FREE_UNTIL", "never"),
                        ("ABM_FISH_MAX_CONCURRENCY", "4"), ("ABM_FISH_DIRECT_CONCURRENCY", "2")):
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("ABM_FISH_FREE_ONLY", raising=False)
    monkeypatch.setattr(fish_tts.voxcpm_catalog, "voices", lambda: [
        {"id": "voxcpm:v2:it-IT/Alessia", "name": "Alessia", "locale": "it-IT", "lang": "it",
         "corpus": fish_tts.VOICE_CORPUS, "transcript": "Campione."}])
    monkeypatch.setattr(fish_tts, "reference_for",
                        lambda rec: {"data": "QUJD", "format": "flac", "transcript": ""})
    state = {"fn": lambda text: PCM}
    monkeypatch.setitem(fish_tts._BACKEND_CALLS, "fish",
                        lambda text, *_a: (state["fn"](text), fish_tts.SAMPLE_RATE))
    fish_tts._reset_for_test()
    yield state
    fish_tts._reset_for_test()


def _wait_until(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "condizione mai vera"
        time.sleep(0.005)


def test_no_chunk_is_overtaken_by_later_ones(direct, tmp_path):
    """Un libro da 24 chunk con 6 lavoratori: nessun chunk legge molto dopo il
    suo turno (prima della correzione i primi in attesa finivano in fondo)."""
    order, lock = [], threading.Lock()

    def _call(text):
        with lock:
            order.append(int(text))
        time.sleep(0.02)
        return PCM

    direct["fn"] = _call
    with ThreadPoolExecutor(6) as ex:
        list(ex.map(lambda i: fish_tts.synthesize(str(i), VOICE, str(tmp_path / f"{i}.pcm")), range(24)))
    late = max(pos - i for pos, i in enumerate(order))
    assert sorted(order) == list(range(24))
    assert late <= 6, f"chunk scavalcato da {late} altri: {order}"


def test_a_retry_keeps_its_place(direct, tmp_path):
    """Un chunk rimandato indietro da Fish rientra davanti a chi e' arrivato dopo."""
    seen, release = [], threading.Event()

    def _call(text):
        seen.append(text)
        if text == "primo" and seen.count("primo") == 1:
            raise TransportError("busy", kind="rate_limited", http_status=429, retry_after_sec=1)
        release.wait(5)
        return PCM

    direct["fn"] = _call
    back = threading.Event()
    threads = []

    def _start(name, **kw):
        th = threading.Thread(target=fish_tts.synthesize,
                              args=(name, VOICE, str(tmp_path / f"{name}.pcm")), kwargs=kw, daemon=True)
        th.start()
        threads.append(th)

    _start("primo", sleep=lambda s: back.wait(5) if s == 1 else time.sleep(0.01))
    _wait_until(lambda: seen == ["primo"])
    _start("a")
    _start("b")                                       # i due posti sono presi
    _wait_until(lambda: len(seen) == 3)
    _start("c")                                       # tocca a lui
    _wait_until(lambda: fish_tts._line.waiting() == 1)
    _start("d")
    _wait_until(lambda: fish_tts._line.waiting() == 2)
    back.set()
    _wait_until(lambda: fish_tts._line.waiting() == 3)
    release.set()
    for th in threads:
        th.join(5)
    assert seen[3:] == ["c", "primo", "d"]
    assert fish_tts._line.waiting() == 0 and fish_tts._gate.active() == 0
    assert fish_tts._channel_gates["fish"].active() == 0


def test_line_empties_when_every_channel_dies(direct, tmp_path):
    """Chiave rifiutata coi chunk in fila: falliscono tutti, nessuno resta appeso."""
    go = threading.Event()

    def _call(_text):
        go.wait(5)
        raise TransportError("401", kind="fatal", http_status=401)

    direct["fn"] = _call
    with ThreadPoolExecutor(6) as ex:
        futs = [ex.submit(fish_tts.synthesize, str(i), VOICE, str(tmp_path / f"{i}.pcm")) for i in range(6)]
        _wait_until(lambda: fish_tts._line.waiting() == 4)
        fish_tts._mark_dead("fish", time.time() + 60, "down")
        go.set()
        errors = [f.exception(timeout=10) for f in futs]
    assert all(isinstance(e, fish_tts.FishUnavailable) for e in errors)
    assert fish_tts._line.waiting() == 0 and fish_tts._gate.active() == 0


def test_free_slots_is_zero_while_someone_waits(direct):
    assert fish_tts.free_slots() == 4
    ticket = fish_tts._line.ticket()
    with fish_tts._line.turn(ticket):
        assert fish_tts.free_slots() == 0            # il libro mostra «in attesa»
    assert fish_tts.free_slots() == 4


def test_long_wait_is_logged_once_per_interval(direct, capsys):
    fish_tts._note_queue(fish_tts._LONG_WAIT_S - 1)
    assert "[fish]" not in capsys.readouterr().out
    fish_tts._note_queue(fish_tts._LONG_WAIT_S + 125)
    fish_tts._note_queue(fish_tts._LONG_WAIT_S + 126)
    out = capsys.readouterr().out
    assert out.count("[fish] fila lunga") == 1 and "da 425 s" in out and "fish 0/2" in out


def test_rate_limit_wait_is_logged(direct, tmp_path, capsys):
    left = [TransportError("Fish rate limit: too many", kind="rate_limited", http_status=429)] * 3

    def _call(_text):
        if left:
            raise left.pop()
        return PCM

    direct["fn"] = _call
    assert fish_tts.synthesize("Ciao.", VOICE, str(tmp_path / "c.pcm"), sleep=lambda s: None)["success"]
    out = capsys.readouterr().out
    assert out.count("[fish] limite di chiamate") == 1 and "too many" in out


# --- ArrivalLine ---------------------------------------------------------------------

def test_arrival_line_serves_by_ticket_one_at_a_time():
    line, served, inside, peak = ArrivalLine(), [], [], []
    tickets = [line.ticket() for _ in range(5)]
    threads = []

    def _go(t):
        with line.turn(t):
            inside.append(t)
            peak.append(len(inside))
            time.sleep(0.005)
            served.append(t)
            inside.remove(t)

    with line.turn(line.ticket()):                    # occupata: si mettono tutti in fila
        for t in reversed(tickets):
            threads.append(threading.Thread(target=_go, args=(t,)))
            threads[-1].start()
        _wait_until(lambda: line.waiting() == 6)
    for th in threads:
        th.join(5)
    assert served == tickets and max(peak) == 1 and line.waiting() == 0


def test_arrival_line_survives_an_exception():
    line = ArrivalLine()
    with pytest.raises(ValueError):
        with line.turn(line.ticket()):
            raise ValueError("boom")
    with line.turn(line.ticket()):
        assert line.waiting() == 1
