"""Sezione «Casi di abuso» del digest admin: solo hash e contatori."""
import pytest

import email_service as es


@pytest.fixture(autouse=True)
def _provider_isolati(monkeypatch):
    # I provider del digest sono globali di email_service. L'import di
    # audiobook_app (test_a4_client_ip lo fa gia' alla collection) aggancia
    # quelli veri, che leggono ABM_DATA_DIR: con il data dir locale dello
    # sviluppatore una voce rimborsata nelle ultime 24 ore faceva partire il
    # digest che qui non deve partire. Ogni test parte da tutti a None.
    for name in ("_funnel_provider", "_power_users_provider", "_abuse_provider",
                 "_voice_clone_provider", "_text_drop_provider", "_quota_links_provider"):
        monkeypatch.setattr(es, name, None)


def _rows():
    return [{"group": "net:abcdef0123456789", "signals": {"S1": True, "S2": True, "S3": False, "S4": True},
             "cids_n": 2, "verdict": "abuse", "confidence": 0.93, "scope": "cids",
             "reason": "one voice, 103 files in 2 days", "kills": 3, "blocks": 12,
             "unjudged": 0, "generate_24h": 40, "chars_24h": 9_500_000},
            {"group": "net:ffff000011112222", "signals": {"S1": True, "S2": False, "S3": True, "S4": False},
             "cids_n": 1, "verdict": "", "confidence": 0.0, "scope": "", "reason": "",
             "kills": 0, "blocks": 0, "unjudged": 2, "generate_24h": 3, "chars_24h": 12_000}]


def test_abuse_block_html_renders_rows_and_mode():
    es.set_abuse_provider(lambda: {"rows": _rows(), "window_hours": 24, "kill_enabled": True})
    html = es._abuse_block_html()
    assert "Casi di abuso" in html and "kill attiva" in html
    assert "net:abcdef0123456789" in html and "S1 S2 S4" in html
    assert "abuse (0.93, cids)" in html and "103 files" in html
    assert ">3<" in html and ">12<" in html and "non giudicat" in html
    assert "/admin/api/abuse/clear/" in html
    es.set_abuse_provider(None)


def test_abuse_block_html_observation_mode_and_empty():
    es.set_abuse_provider(lambda: {"rows": _rows()[:1], "window_hours": 24, "kill_enabled": False})
    assert "solo osservazione" in es._abuse_block_html()
    es.set_abuse_provider(lambda: {"rows": [], "window_hours": 24, "kill_enabled": True})
    assert es._abuse_block_html() == ""
    es.set_abuse_provider(lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    assert es._abuse_block_html() == ""
    es.set_abuse_provider(None)
    assert es._abuse_block_html() == ""


def test_abuse_block_escapes_reason():
    rows = _rows()[:1]
    rows[0]["reason"] = "<script>alert(1)</script>"
    es.set_abuse_provider(lambda: {"rows": rows, "window_hours": 24, "kill_enabled": True})
    html = es._abuse_block_html()
    assert "<script>" not in html and "&lt;script&gt;" in html
    es.set_abuse_provider(None)


def test_digest_sent_with_abuse_only_rows_and_empty_queue(monkeypatch):
    """Un gruppo solo bloccato (403, mai un job in coda) non deve restare
    invisibile solo perche' _admin_queue e' vuota (issue #8)."""
    sent = {}
    monkeypatch.setattr(es, "_send_email", lambda to, subj, html, reply_to=None: sent.update(html=html))
    monkeypatch.setattr(es, "_smtp_available", lambda: True)
    monkeypatch.setattr(es, "ADMIN_EMAIL", "admin@example.com")
    monkeypatch.setattr(es, "_admin_last_sent", 0.0)
    monkeypatch.setattr(es, "_admin_queue", [])
    es.set_funnel_provider(None)
    es.set_power_users_provider(None)
    es.set_abuse_provider(lambda: {"rows": _rows()[:1], "window_hours": 24, "kill_enabled": True})
    try:
        es._try_send_admin_digest()
    finally:
        es.set_abuse_provider(None)
    assert "net:abcdef0123456789" in sent.get("html", "")


def test_digest_abuse_only_subject_names_abuse_not_zero_books(monkeypatch):
    """Con coda vuota l'oggetto non deve dire "0 nuovi libri"."""
    sent = {}
    monkeypatch.setattr(es, "_send_email", lambda to, subj, html, reply_to=None: sent.update(subj=subj, html=html))
    monkeypatch.setattr(es, "_smtp_available", lambda: True)
    monkeypatch.setattr(es, "ADMIN_EMAIL", "admin@example.com")
    monkeypatch.setattr(es, "_admin_last_sent", 0.0)
    monkeypatch.setattr(es, "_admin_queue", [])
    es.set_funnel_provider(None)
    es.set_power_users_provider(None)
    es.set_abuse_provider(lambda: {"rows": _rows()[:1], "window_hours": 24, "kill_enabled": True})
    try:
        es._try_send_admin_digest()
    finally:
        es.set_abuse_provider(None)
    assert "0 nuovi libri" not in sent["subj"]
    assert "1 caso di abuso" in sent["subj"]
    assert "0 elaborazioni" not in sent["html"]
    assert "Nessuna elaborazione avviata" in sent["html"]


def test_digest_with_events_and_abuse_rows_keeps_books_subject(monkeypatch):
    sent = {}
    monkeypatch.setattr(es, "_send_email", lambda to, subj, html, reply_to=None: sent.update(subj=subj, html=html))
    monkeypatch.setattr(es, "_smtp_available", lambda: True)
    monkeypatch.setattr(es, "ADMIN_EMAIL", "admin@example.com")
    monkeypatch.setattr(es, "_admin_last_sent", 0.0)
    ev = {"timestamp": "10:00", "title": "T", "author": "A", "filename": "f.epub",
          "chapters": 1, "words": 10, "duration_est": "1m", "voice": "v"}
    monkeypatch.setattr(es, "_admin_queue", [ev])
    es.set_funnel_provider(None)
    es.set_power_users_provider(None)
    es.set_abuse_provider(lambda: {"rows": _rows()[:1], "window_hours": 24, "kill_enabled": True})
    try:
        es._try_send_admin_digest()
    finally:
        es.set_abuse_provider(None)
    assert "1 nuovo libro in elaborazione" in sent["subj"]
    assert "1 caso di abuso" in sent["subj"]


def test_digest_not_sent_with_empty_queue_and_no_abuse_rows(monkeypatch):
    sent = {}
    monkeypatch.setattr(es, "_send_email", lambda to, subj, html, reply_to=None: sent.update(html=html))
    monkeypatch.setattr(es, "_smtp_available", lambda: True)
    monkeypatch.setattr(es, "ADMIN_EMAIL", "admin@example.com")
    monkeypatch.setattr(es, "_admin_last_sent", 0.0)
    monkeypatch.setattr(es, "_admin_queue", [])
    es.set_funnel_provider(None)
    es.set_power_users_provider(None)
    es.set_abuse_provider(lambda: {"rows": [], "window_hours": 24, "kill_enabled": True})
    try:
        es._try_send_admin_digest()
    finally:
        es.set_abuse_provider(None)
    assert sent == {}


def test_audiobook_app_provider_wraps_abuse_watch(monkeypatch, tmp_path):
    import abuse_watch as aw
    import audiobook_app
    monkeypatch.setenv("ABM_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ABM_ABUSE_KILL_ENABLE", "0")
    assert audiobook_app._abuse_digest_data() is None
    g = aw.group_key("3.3.3.3", "z")
    aw.record_event(g, "z", "generate", {"chars": 5})
    aw.record_judgement_failed(g, "timeout")
    d = audiobook_app._abuse_digest_data()
    assert d["rows"][0]["group"] == g and d["kill_enabled"] is False and d["window_hours"] == 24
