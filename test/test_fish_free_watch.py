"""Avviso quando il modello gratuito dello studio comincia a essere addebitato
(`fish_free_watch`): confronto fra i byte letti e il resoconto di Fish, email,
aggancio in `fish_tts`."""
import base64

import pytest

import email_service
import fish_billing as fb
import fish_free_watch as fw
import fish_tts

FREE, KEY = "s3-pro-free", "chiave-segreta"
T0 = 1_798_800_000.0        # 2027-01-01 10:40 UTC


class World:
    """Account finto: il resoconto arriva in ritardo di `lag` secondi."""

    def __init__(self):
        self.t, self.lag, self.withdrawn, self.named_cost = T0, 50, False, False
        self.calls, self.reads, self.alerts = [], [], []
        self.error, self.mail_ok = None, True

    def read_chunk(self, n=3000, seconds=0):
        started = self.t
        self.calls.append((started, n, self.withdrawn))
        self.t += seconds
        fw.note(KEY, FREE, n, started)

    def report(self, key, since, model):
        self.reads.append(since)
        if self.error:
            raise self.error
        day0 = fw.datetime.datetime.fromisoformat(since + "T00:00:00+00:00").timestamp()
        seen = [(n, w) for t, n, w in self.calls if day0 <= t and t + self.lag <= self.t]
        charged = sum(n for n, w in seen if w) if self.named_cost else 0
        return float(sum(n for n, w in seen if not w)), float(charged)

    def notify(self, found):
        self.alerts.append(found)
        return self.mail_ok

    def tick(self, targets=((KEY, FREE),)):
        fw.tick(list(targets), self.notify, read=self.report, now=self.t, clock=lambda: self.t)
        self.t += fw.EVERY_S


@pytest.fixture
def w(monkeypatch, tmp_path):
    monkeypatch.setattr(fw.fileio, "data_path", lambda name: str(tmp_path / name))
    fw._reset_for_test()
    yield World()
    fw._reset_for_test()


def test_free_reads_never_alert_and_an_idle_service_does_not_call(w):
    w.tick()
    for _ in range(40):
        w.read_chunk()
        w.tick()
    assert not w.alerts
    w.tick()
    w.tick()
    reads = len(w.reads)
    for _ in range(50):
        w.tick()
    assert len(w.reads) == reads


@pytest.mark.parametrize("named_cost", [False, True])
def test_withdrawn_model_is_reported_once_a_day(w, named_cost):
    """Ritirato: le letture finiscono sotto `s3-pro`, o sotto il suo nome con
    un costo. In entrambi i casi una email, non una a giro."""
    w.tick()
    for _ in range(5):
        w.read_chunk()
        w.tick()
    w.withdrawn, w.named_cost, start = True, named_cost, w.t
    while not w.alerts:
        w.read_chunk()
        w.tick()
        assert w.t - start < 1500
    found = w.alerts[0]
    assert found["reason"] == "charged" and found["free_bytes"] == 0 and found["read_bytes"] >= 3000
    assert (found["charged_bytes"] > 0) is named_cost
    for _ in range(200):
        w.read_chunk()
        w.tick()
    assert len(w.alerts) == 1
    for _ in range(100):
        w.read_chunk()
        w.tick()
    assert len(w.alerts) == 2


def test_one_last_chunk_is_enough(w):
    w.tick()
    w.withdrawn = True
    w.read_chunk(500)
    for _ in range(4):
        w.tick()
    assert [a["read_bytes"] for a in w.alerts] == [500]


def test_a_late_report_is_not_an_alert(w):
    w.lag = fw.EVERY_S + 200
    w.tick()
    for _ in range(10):
        w.read_chunk()
        w.tick()
    for _ in range(5):
        w.tick()
    assert not w.alerts


def test_a_read_across_the_starting_point_does_not_count(w):
    """Fish puo' averla messa in conto all'inizio, prima della nostra misura."""
    started = w.t
    w.calls.append((started, 3000, False))
    w.t += 200
    w.tick()
    fw.note(KEY, FREE, 3000, started)
    for _ in range(5):
        w.tick()
    assert not w.alerts and len(w.reads) == 1


def test_midnight_moves_the_report_and_loses_nothing(w):
    w.t = T0 + 12.8 * 3600                                  # 23:28 UTC
    w.tick()
    for _ in range(12):
        w.read_chunk()
        w.tick()
    assert not w.alerts and {"2027-01-01", "2027-01-02"} == set(w.reads)
    w.withdrawn = True
    for _ in range(6):
        w.read_chunk()
        w.tick()
    assert len(w.alerts) == 1


def test_report_down_is_retried_and_the_withdrawal_still_seen(w, capsys):
    w.tick()
    w.withdrawn, w.error = True, fb.UsageError("HTTP 503")
    for _ in range(5):
        w.read_chunk()
        w.tick()
    assert not w.alerts and "HTTP 503" in capsys.readouterr().out
    w.error = None
    for _ in range(3):
        w.tick()
    assert len(w.alerts) == 1


def test_key_without_the_scope_says_the_check_is_off(w, capsys):
    w.error = fb.NotReadable("HTTP 403")
    for _ in range(5):
        w.tick()
    assert [a["reason"] for a in w.alerts] == ["unreadable"] and len(w.reads) == 1
    fw._reset_for_test()                                    # riavvio: l'email non si ripete
    w.tick()
    assert len(w.alerts) == 1 and len(w.reads) == 2
    assert KEY not in capsys.readouterr().out + str(w.alerts)


def test_an_email_not_sent_is_tried_again(w):
    w.mail_ok = False
    w.tick()
    w.withdrawn = True
    for _ in range(8):
        w.read_chunk()
        w.tick()
    tried = len(w.alerts)
    assert tried >= 2
    w.mail_ok = True
    for _ in range(12):
        w.read_chunk()
        w.tick()
    assert len(w.alerts) == tried + 1


def test_model_usage_reads_one_model_only(monkeypatch):
    doc = {"days": [{"items": [
        {"model": FREE, "quantity": "100", "cost_usd": "0"},
        {"model": FREE, "quantity": "9", "cost_usd": "0.0001"},
        {"model": "s3-pro", "quantity": "40", "cost_usd": "0.0006"}]}, {}]}
    monkeypatch.setattr(fb, "_get", lambda *a, **k: doc)
    assert fb.model_usage("k", "2027-01-01", FREE) == (100.0, 9.0)


# --- in fish_tts ---------------------------------------------------------------------------

@pytest.fixture
def direct(monkeypatch, w):
    for k, v in {"ABM_FISH_API_KEY": "k1,k2", "ABM_FISH_BACKEND": "fish", "ABM_FISH_FREE_UNTIL": "never",
                 "ABM_FISH_DIRECT_MODEL": "s3-pro-free,s3-pro"}.items():
        monkeypatch.setenv(k, v)
    for k in ("ABM_FISH_FREE_ONLY", "ABM_FISH_PREVIEW_MODEL"):
        monkeypatch.delenv(k, raising=False)
    fish_tts._reset_for_test()
    yield monkeypatch
    fish_tts._reset_for_test()


def test_targets_follow_the_configuration(direct):
    assert fish_tts.free_targets() == [("k1", FREE), ("k2", FREE)]
    direct.setenv("ABM_FISH_DIRECT_MODEL", "s3-pro")
    assert fish_tts.free_targets() == []
    direct.setenv("ABM_FISH_PREVIEW_MODEL", "s3-pro-free,s3-pro")
    assert fish_tts.free_targets() == [("k1", FREE), ("k2", FREE)]
    direct.setenv("ABM_FISH_FREE_ONLY", "1")                 # il catalogo ha la sua prova
    assert fish_tts.free_targets() == []
    direct.delenv("ABM_FISH_FREE_ONLY")
    direct.setenv("ABM_FISH_FREE_UNTIL", "2026-12-31")
    direct.setattr(fish_tts, "_today", lambda now=None: fish_tts.datetime.date(2027, 1, 1))
    assert fish_tts.free_targets() == []
    direct.setenv("ABM_FISH_FREE_UNTIL", "never")
    direct.setenv("ABM_FISH_BACKEND", "openrouter")
    assert fish_tts.free_targets() == []


@pytest.mark.parametrize("model,pcm,counted", [(FREE, b"\0\0", 7), (FREE, b"", 0), ("s3-pro", b"\0\0", 0)])
def test_only_successful_free_reads_are_counted(direct, model, pcm, counted):
    notes = []
    direct.setattr(fish_tts, "_post_direct", lambda *a, **k: pcm)
    direct.setattr(fw, "note", lambda key, m, n, started: notes.append((key, m, n)))
    ref = {"data": base64.b64encode(b"x").decode(), "transcript": "t"}
    assert fish_tts._call_direct("Perché"[:6], ref, 1.0, 90, model, 1) == (pcm, fish_tts.SAMPLE_RATE)
    assert notes == ([("k2", FREE, counted)] if counted else [])


# --- email ---------------------------------------------------------------------------------

@pytest.fixture
def mail(monkeypatch):
    sent = []
    monkeypatch.setattr(email_service, "ADMIN_EMAIL", "a@example.com")
    monkeypatch.setattr(email_service, "_smtp_available", lambda: True)
    monkeypatch.setattr(email_service, "_send_email", lambda *a, **k: sent.append(a) or True)
    return sent


def test_email_says_what_happened_and_what_to_do(mail):
    assert email_service.admin_notify_fish_free(
        {"reason": "charged", "model": FREE, "since": "2027-01-01", "read_bytes": 45000,
         "free_bytes": 0, "charged_bytes": 0}) is True
    _, subject, body = mail[0]
    assert "URGENTE" in subject and "45,000" in body and "ABM_FISH_DIRECT_MODEL" in body
    assert email_service.admin_notify_fish_free(
        {"reason": "unreadable", "model": FREE, "key_index": 2, "error": "<b>HTTP 403</b>"}) is True
    assert "billing:read" in mail[1][2] and "<b>HTTP" not in mail[1][2] and "n. 2" in mail[1][2]


def test_email_failure_is_told_to_the_caller(mail, monkeypatch):
    found = {"reason": "unreadable", "model": FREE, "key_index": 1, "error": "x"}
    monkeypatch.setattr(email_service, "_send_email", lambda *a, **k: False)
    assert email_service.admin_notify_fish_free(found) is False
    monkeypatch.setattr(email_service, "ADMIN_EMAIL", "")
    assert email_service.admin_notify_fish_free(found) is False
