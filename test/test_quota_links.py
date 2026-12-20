"""Quota gratuita PREMIUM condivisa fra cookie con gli stessi titoli.

Incidente 17-20/12/2026: una guida in 64 EPUB letta gratis in 148 job, con 8
cookie su 11 IP (VPN). La chiave di rete non bastava; i titoli si ripetevano.
"""
import json
import time

import pytest

import audiobook_app
import email_service as es
import free_quota
import quota_links as ql
from monthly_ledger import MonthlyLedger

VOICE = "gemini:flash31:Zephyr"
T1 = "01.01_Presentation_generale_de_Chennai.epub"
T2 = "01.02_Le_temple_de_Kapaleeshwarar.epub"
T3 = "01.03_La_basilique_Saint_Thomas.epub"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("ABM_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ABM_FREE_QUOTA_EUR_PER_MONTH", "2.00")
    monkeypatch.setenv("ABM_PREMIUM_MIN_COST_EUR", "0.50")
    monkeypatch.setenv("ABM_GEMINI_FREE_THRESHOLD_EUR", "0.50")
    for name in ("ABM_FREE_QUOTA_NET_KEY", "ABM_FREE_QUOTA_TITLE_LINK",
                 "ABM_FREE_QUOTA_TITLE_DAYS", "ABM_FREE_QUOTA_TITLE_MIN",
                 "ABM_FREE_QUOTA_TITLE_BLOCK_DAYS"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def _who(cid, title, voice=VOICE, **kw):
    return free_quota.who(cid, title=title, voice=voice, **kw)


def _read(cid, title, eur=0.10, voice=VOICE, **kw):
    """Una lettura gratuita partita."""
    free_quota.consume(_who(cid, title, voice, **kw), eur, f"{cid}-{title}-{voice}")


def _ask(cid, title, eur=0.10, voice=VOICE, **kw):
    return free_quota.decision(_who(cid, title, voice, **kw), voice, eur, f"new-{cid}-{title}")


# ---------------------------------------------------------------- titoli

@pytest.mark.parametrize("a,b", [
    ("Layton.txt", "layton (2).TXT"),
    ("L'été à Paris.epub", "L_ete_a_Paris.pdf"),
    ("Guida al Tamil Nadu_optimized.abm", "Guida al Tamil Nadu.epub"),
    ("第3章 红楼梦.txt", "第3章_红楼梦.epub"),
])
def test_stesso_titolo_stessa_chiave(a, b):
    assert ql.title_key(a, VOICE) and ql.title_key(a, VOICE) == ql.title_key(b, VOICE)


@pytest.mark.parametrize("name", [
    "Chapter 3.pdf", "Capitolo_XIV.epub", "chapitre-12.txt", "test.txt", "1.pdf", "", None,
    "Yeni Metin Belgesi (2).txt", "新建文本文档.txt", "第12章.txt", "The.txt", "She.txt",
    "New Text Document.txt", "epub.epub", "Hörbuch.txt",
])
def test_nome_generico_senza_chiave(name):
    assert ql.title_key(name, VOICE) == ""


def test_voce_o_titolo_diversi_chiave_diversa():
    assert ql.title_key(T1, VOICE) != ql.title_key(T1, "gemini:flash31:Orus")
    assert ql.title_key(T1, VOICE) != ql.title_key(T2, VOICE)
    assert ql.title_key(T1, "") == ""


# ---------------------------------------------------------------- collegamento

def _exhausted_old():
    """Il primo cookie finisce la quota leggendo anche T1 e T2."""
    _read("old", T1, 0.95)
    _read("old", T2, 1.00)


def test_un_titolo_in_comune_non_collega():
    _exhausted_old()
    assert _ask("new", T1)["is_free"] is True


def test_due_titoli_in_comune_condividono_la_quota():
    _exhausted_old()
    _read("new", T1)
    dec = _ask("new", T2)
    assert dec["is_free"] is False and dec["quota_exhausted"] is True
    assert dec["quota_key"] == "title"
    assert dec["quota_used_eur"] == pytest.approx(2.05)
    assert dec["due_eur"] == pytest.approx(0.50)
    assert free_quota.snapshot(_who("new", T2))["exhausted"] is True
    # Al client non si dice perche'.
    assert set(free_quota.client_fields(dec)) == {"quota_used_eur", "quota_limit_eur",
                                                  "free_cap_exceeded"}


def test_collegati_restano_tali_anche_su_un_titolo_nuovo():
    """Il collegamento nasce alla stima, anche se la lettura non parte: chi
    vede il prezzo e passa al capitolo dopo non riapre la gratuita'."""
    _exhausted_old()
    _read("new", T1)
    _ask("new", T2)
    assert _ask("new", T3)["quota_key"] == "title"


def test_collegamento_transitivo_su_tre_cookie():
    _exhausted_old()
    _read("b", T1)
    _ask("b", T2)                      # old - b
    _read("b", T3, 0.0)
    _read("c", T1)
    assert _ask("c", T3)["quota_key"] == "title"
    assert set(ql.linked("c")) == {"old", "b"}


def test_quota_comune_non_esaurita_resta_gratuita():
    _read("old", T1, 0.10)
    _read("old", T2, 0.10)
    _read("new", T1, 0.10)
    dec = _ask("new", T2)
    assert dec["is_free"] is True
    assert dec["quota_used_eur"] == pytest.approx(0.30)


def test_stesso_cookie_puo_rifare_lo_stesso_titolo():
    for i in range(5):
        free_quota.consume(_who("solo", T1), 0.10, f"g{i}")
    assert ql.linked("solo") == ()
    assert _ask("solo", T1)["is_free"] is True


def test_voce_diversa_non_collega():
    _exhausted_old()
    other = "gemini:flash31:Orus"
    _read("new", T1, voice=other)
    assert _ask("new", T2, voice=other)["is_free"] is True


def test_retry_della_stessa_generazione_resta_gratuito():
    _exhausted_old()
    _read("new", T1)
    w = _who("new", T2)
    free_quota.consume(w, 0.10, "gen")
    assert free_quota.decision(w, VOICE, 0.10, "gen")["is_free"] is True


def test_abbonato_e_app_esenti():
    _exhausted_old()
    for kw in ({"subscriber": True}, {"app_device": True}):
        cid = "c" + next(iter(kw))
        _read(cid, T1, **kw)
        w = _who(cid, T2, **kw)
        assert w.title == "" and w.linked == ()
        assert _ask(cid, T2, **kw)["is_free"] is True


def test_anonimo_non_collega_mai():
    _exhausted_old()
    _read("", T1)
    assert _who("", T2).linked == ()


def test_fuori_finestra_non_collega(env):
    _exhausted_old()
    p = env / "_free_quota_links.json"
    d = json.loads(p.read_text("utf-8"))
    d["reads"]["old"] = {k: time.time() - 15 * 86400 for k in d["reads"]["old"]}
    p.write_text(json.dumps(d), "utf-8")
    _read("new", T1)
    assert _ask("new", T2)["is_free"] is True
    assert "old" not in json.loads(p.read_text("utf-8"))["reads"]   # potata


def test_minimo_titoli_configurabile(monkeypatch):
    monkeypatch.setenv("ABM_FREE_QUOTA_TITLE_MIN", "1")
    _exhausted_old()
    assert _ask("new", T1)["quota_key"] == "title"


# ---------------------------------------------------------------- blocco

def _block(monkeypatch, month="2027-01"):
    """Gruppo old-new bloccato da una stima, poi cambio di mese."""
    _exhausted_old()
    _read("new", T1)
    assert _ask("new", T2)["quota_key"] == "title"
    monkeypatch.setattr(free_quota._LEDGER, "month_fn", lambda: month)


def test_blocco_resta_col_mese_nuovo(monkeypatch):
    _block(monkeypatch)
    for cid in ("old", "new"):
        dec = _ask(cid, "Tutt_altro_libro.epub")
        assert dec["is_free"] is False and dec["quota_exhausted"] is True
        assert dec["quota_key"] == "title" and dec["due_eur"] == pytest.approx(0.50)
        assert dec["quota_used_eur"] == pytest.approx(2.00)
    assert _ask("estraneo", T3)["is_free"] is True


def test_blocco_ereditato_da_un_cookie_nuovo(monkeypatch):
    _block(monkeypatch)
    _read("terzo", T1)
    assert _ask("terzo", T2)["is_free"] is False


def test_blocco_non_tocca_chi_paga_ne_abbonati(monkeypatch):
    _block(monkeypatch)
    dec = _ask("new", T2, eur=3.00)
    assert dec["due_eur"] == pytest.approx(3.00) and dec["quota_exhausted"] is False
    assert _ask("new", T2, subscriber=True)["is_free"] is True


def test_blocco_scade_e_non_si_allunga(monkeypatch):
    _block(monkeypatch)
    real = time.time()
    monkeypatch.setattr(ql.time, "time", lambda: real + 29 * 86400)
    assert _ask("new", T3)["is_free"] is False
    monkeypatch.setattr(ql.time, "time", lambda: real + 30.1 * 86400)
    assert _ask("new", T3)["is_free"] is True


def test_blocco_spento_vale_solo_la_somma(monkeypatch):
    monkeypatch.setenv("ABM_FREE_QUOTA_TITLE_BLOCK_DAYS", "0")
    _block(monkeypatch)
    assert _ask("new", T2)["is_free"] is True


def test_quota_esaurita_da_soli_non_blocca(env):
    """Un lettore solo che finisce i 2 EUR non viene bloccato."""
    _exhausted_old()
    assert _ask("old", T3)["quota_key"] == "cid"
    assert ql.is_blocked(("old",)) is False


def test_retry_di_una_lettura_gia_partita_passa_il_blocco():
    _exhausted_old()
    _read("new", T1)
    free_quota.consume(_who("new", T1), 0.10, "gen")
    _ask("new", T2)
    assert free_quota.decision(_who("new", T1), VOICE, 0.10, "gen")["is_free"] is True


def test_clear_libera_il_gruppo(monkeypatch):
    _block(monkeypatch)
    assert ql.clear("new") == ["new", "old"]
    assert ql.clear("new") == []
    for cid in ("old", "new"):
        assert _ask(cid, T2)["is_free"] is True
        assert ql.linked(cid) == ()


def test_clear_endpoint(monkeypatch):
    _block(monkeypatch)
    monkeypatch.setattr(audiobook_app, "ADMIN_TOKEN", "tok-test")
    monkeypatch.setattr(audiobook_app.time, "sleep", lambda s: None)
    c = audiobook_app.app.test_client()
    hdr = {"X-Admin-Token": "tok-test"}
    assert c.post("/admin/api/quota_links/clear/new").status_code == 401
    assert c.post("/admin/api/quota_links/clear/a%0Ab", headers=hdr).status_code == 400
    r = c.post("/admin/api/quota_links/clear/new", headers=hdr)
    assert r.status_code == 200 and r.get_json() == {"ok": True, "cleared": ["new", "old"]}


# ---------------------------------------------------------------- modi, errori

def test_observe_segnala_senza_negare(monkeypatch):
    monkeypatch.setenv("ABM_FREE_QUOTA_TITLE_LINK", "observe")
    _exhausted_old()
    _read("new", T1)
    dec = _ask("new", T2)
    assert dec["is_free"] is True and dec["quota_key"] == "cid"
    assert dec["title_would_charge"] is True
    assert dec["title_used_eur"] == pytest.approx(2.05)


def test_off_non_scrive_nulla(monkeypatch, env):
    monkeypatch.setenv("ABM_FREE_QUOTA_TITLE_LINK", "off")
    _exhausted_old()
    _read("new", T1)
    assert _ask("new", T2)["is_free"] is True
    assert not (env / "_free_quota_links.json").exists()
    assert free_quota.linked_digest(86400) is None


@pytest.mark.parametrize("content", [
    "{rotto", "[]", '{"reads": 3, "links": [1, {"a": "x"}], "denied": null, "blocked": [2]}'])
def test_file_rovinato_non_ferma_la_richiesta(env, content):
    (env / "_free_quota_links.json").write_text(content, "utf-8")
    assert _ask("new", T1)["is_free"] is True
    _read("new", T1)
    assert ql.title_key(T1, VOICE) in json.loads(
        (env / "_free_quota_links.json").read_text("utf-8"))["reads"]["new"]


def test_nessun_titolo_in_chiaro_su_disco(env):
    _exhausted_old()
    text = (env / "_free_quota_links.json").read_text("utf-8")
    assert "Chennai" not in text and "chennai" not in text


def test_ledger_total(tmp_path):
    led = MonthlyLedger(lambda: tmp_path / "_l.json", "eur", cast=float, round_to=4)
    led.consume("a", 0.5, "j1")
    led.consume("b", 1.25, "j2")
    assert led.total(["a", "b", "a", "", "manca"]) == pytest.approx(1.75)


# ---------------------------------------------------------------- digest admin

def test_digest_gruppo_e_rifiuti():
    assert free_quota.linked_digest(86400) is None
    _exhausted_old()
    _read("new", T1)
    dec = _ask("new", T2)
    free_quota.note_denied("job-1", dec)
    free_quota.note_denied("job-1", dec)        # stesso job: un rifiuto solo
    free_quota.note_denied("job-2", _ask("altro", T3))    # gratuito: nessun rifiuto
    d = free_quota.linked_digest(86400)
    assert d["enforced"] is True and len(d["rows"]) == 1
    row = d["rows"][0]
    assert row["cids"] == ["new", "old"]
    assert (row["titles"], row["denied"]) == (2, 1)
    assert row["used_eur"] == pytest.approx(2.05)
    assert row["blocked_until"] == pytest.approx(time.time() + 30 * 86400, abs=60)


def test_digest_gruppo_fermo_esce_dalla_finestra(monkeypatch):
    _exhausted_old()
    _read("new", T1)
    _ask("new", T2)
    real = time.time()
    monkeypatch.setattr(ql.time, "time", lambda: real + 2 * 86400)
    assert free_quota.linked_digest(86400) is None


def test_digest_email_parte_anche_senza_libri_in_coda(monkeypatch):
    for name in ("_funnel_provider", "_power_users_provider", "_abuse_provider",
                 "_voice_clone_provider", "_text_drop_provider"):
        monkeypatch.setattr(es, name, None)
    monkeypatch.setattr(es, "_quota_links_provider", lambda: {
        "rows": [{"cids": ["<b>x", "cid2"], "titles": 7, "used_eur": 10.98, "denied": 4,
                  "blocked_until": 1800000000}],
        "window_hours": 24, "limit_eur": 2.0, "enforced": True})
    sent = {}
    monkeypatch.setattr(es, "_send_email", lambda to, subj, html, reply_to=None:
                        sent.update(html=html, subject=subj))
    monkeypatch.setattr(es, "_smtp_available", lambda: True)
    monkeypatch.setattr(es, "ADMIN_EMAIL", "admin@example.com")
    monkeypatch.setattr(es, "_admin_last_sent", 0.0)
    monkeypatch.setattr(es, "_admin_queue", [])
    es._try_send_admin_digest()
    assert "1 caso di quota premium aggirata" in sent["subject"]
    assert "blocco attivo" in sent["html"] and "10.98" in sent["html"]
    assert "/01/2027" in sent["html"] and "/admin/api/quota_links/clear/" in sent["html"]
    assert "&lt;b&gt;x" in sent["html"] and "<b>x" not in sent["html"]


def test_digest_email_vuoto_senza_righe(monkeypatch):
    monkeypatch.setattr(es, "_quota_links_provider", None)
    assert es._quota_links_block_html() == ""
    assert es._quota_links_block_html({"rows": []}) == ""
