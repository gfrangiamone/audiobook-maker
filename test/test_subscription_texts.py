# test/test_subscription_texts.py
"""Area personale, email e testi degli abbonamenti (fase 2a)."""
import json
import re

import pytest

import account_page
import accounts
import email_service
import i18n

LANGS = ("it", "en", "fr", "es", "de", "zh", "hi")
_PH = re.compile(r"\{(\w+)\}")


def _t(lang="it"):
    return i18n.pick(i18n.load("account_pages"), lang)


@pytest.mark.parametrize("table,prefix", [("account_pages", "sub_"),
                                          ("account_emails", "subscription_")])
def test_subscription_keys_all_langs_same_placeholders(table, prefix):
    with open(f"i18n/{table}.json", encoding="utf-8") as f:
        data = json.load(f)
    keys = [k for k in data["en"] if k.startswith(prefix)]
    assert keys
    for lang in LANGS:
        for k in keys:
            assert data[lang].get(k), f"{lang}.{k} mancante"
            assert set(_PH.findall(data[lang][k])) == set(_PH.findall(data["en"][k])), f"{lang}.{k}"


def test_no_provider_names_in_subscription_texts():
    for table in ("account_pages", "account_emails"):
        with open(f"i18n/{table}.json", encoding="utf-8") as f:
            data = json.load(f)
        for lang in LANGS:
            text = " ".join(v for k, v in data[lang].items() if k.startswith(("sub_", "subscription_")))
            for name in ("PayPal", "Gemini", "DeepSeek", "VoxCPM", "Speechify", "Stripe"):
                assert name not in text, f"{table}.{lang}: {name}"


def test_oneoff_notice_updated():
    with open("templates/_fragments/i18n_data.js", encoding="utf-8") as f:
        js = f.read()
    assert "nessun abbonamento, nessun" not in js and "no subscription, no recurring" not in js
    assert "no subscription or recurring charge needed" in js
    with open("templates/_fragments/html_head.html", encoding="utf-8") as f:
        assert "non è necessario nessun abbonamento" in f.read()


def _status(sub=None, enabled=True):
    return {"enabled": enabled, "subscription": sub, "voucher_model": "Modello-X", "plans": [
        {"plan": "sub_5", "price_eur": 5.0, "voucher_eur": 5.0, "quota_bytes": 7 * accounts.GIB},
        {"plan": "sub_10", "price_eur": 10.0, "voucher_eur": 10.0, "quota_bytes": 15 * accounts.GIB}]}


def test_subscription_block_offers_plans_with_withdrawal_box():
    html = account_page._subscription_block(_t(), _status(), tolerance_days=15)
    assert html.count("data-subplan=") == 2 and 'id="subDlg_sub_10"' in html
    box = re.findall(r"<input[^>]*data-subwaive[^>]*>", html)
    assert len(box) == 2 and all("required" in b and "checked" not in b for b in box)
    assert all("disabled" in b for b in re.findall(r"<button[^>]*data-subgo[^>]*>", html))
    assert "15 GB" in html and "10 €" in html


@pytest.mark.parametrize("lang", LANGS)
def test_cards_stress_the_tts_voucher_and_dialogs_say_what_it_includes(lang):
    """Richiesta dell'utente del 26/10/2026: il buono PREMIUM incluso e' in evidenza
    (dal 28/12/2026 una volta sola, sotto le caselle); prima di ogni conferma il popup dice cosa «comprende solo» (non
    vale per tutte le voci PREMIUM), con l'etichetta del modello del selettore."""
    t = _t(lang)
    html = account_page._subscription_block(t, _status(), tolerance_days=15)
    assert f'<p class="subv">{account_page._e(t["sub_voucher_same"])}</p>' in html    # colore d'accento
    assert html.count('class="subv"') == 1                # solo il buono in evidenza, non lo spazio
    scope = account_page._txt(t, "sub_voucher_scope", model="Modello-X")
    for pid in ("sub_5", "sub_10"):
        dlg = re.search(r'<dialog id="subDlg_%s">.*?</dialog>' % pid, html).group(0)
        assert dlg.index(scope) < dlg.index("data-subwaive")             # prima della conferma
    gone = {"plan": "sub_5", "status": "cancelled", "period_end": 1_800_000_000, "renews": False,
            "ends_at": 1_800_000_000, "voucher": None}
    st = _status(gone)
    st["plans"][1]["change"] = {"kind": "resume", "mode": "prepaid", "charge_today_eur": 10.0,
                                "period_from": 1_800_000_000, "period_to": 1_802_678_400}
    chg = re.search(r'<dialog id="subChgDlg_sub_10">.*?</dialog>',
                    account_page._subscription_block(t, st)).group(0)
    assert chg.index(scope) < chg.index("data-subwaive")


@pytest.mark.parametrize("lang", LANGS)
def test_tiles_are_essential_and_the_price_is_the_button(lang):
    """Richiesta dell'utente del 28/12/2026: caselle su una riga anche su smartphone,
    senza informazioni ripetute. Spazio e prezzo; il resto e' detto una volta."""
    t = _t(lang)
    html = account_page._subscription_block(t, _status(), free_quota_bytes=512 * accounts.MIB,
                                            free_active=True)
    tiles = re.search(r'<div class="subplans">(.*?)</div><p class="subv">', html).group(1)
    texts = [re.sub(r"<[^>]+>", " ", x).split() for x in re.split(r'<div class="subplan[^>]*>', tiles)[1:]]
    price = [t["sub_plan_price"].replace("{price}", n).split() for n in ("5", "10")]
    assert texts[1:] == [["7", "GB"] + price[0], ["15", "GB"] + price[1]]
    assert t["sub_current_badge"] in tiles and tiles.count('subplan cur"') == 1
    label = account_page._e(f"{t['sub_choose_btn']}: {t['plan_name_sub_10']}, "
                            + t["sub_plan_price"].replace("{price}", "10"))
    assert f'data-subplan="sub_10" title="{label}" aria-label="{label}"' in tiles
    assert html.count(account_page._e(t["sub_space_note"])) == 1


def test_voucher_line_lists_amounts_when_they_differ_from_the_price():
    t, st = _t(), _status()
    st["plans"][1]["voucher_eur"] = 12.0
    html = account_page._subscription_block(t, st)
    assert account_page._txt(t, "sub_plan_voucher", voucher="5 / 12") in html
    assert account_page._e(t["sub_voucher_same"]) not in html


def test_terms_no_longer_promise_every_premium_voice():
    with open("i18n/account_pages.json", encoding="utf-8") as f:
        data = json.load(f)
    assert "voci PREMIUM" not in data["it"]["sub_terms_p"]
    assert "PREMIUM voices" not in data["en"]["sub_terms_p"]
    for lang in LANGS:
        assert "{model}" in data[lang]["sub_voucher_scope"], lang
    assert data["it"]["sub_voucher_scope"].startswith("Il buono PREMIUM comprende solo:")
    assert data["it"]["sub_plan_voucher"] == "Include un buono PREMIUM da {voucher} € ogni mese"
    for lang in LANGS:                                   # «buono PREMIUM», mai «buono TTS»
        for key in ("sub_plan_voucher", "sub_voucher_scope", "sub_terms_p"):
            assert "TTS" not in data[lang][key], f"{lang}.{key}"


def test_subscription_block_empty_when_disabled_without_subscription():
    assert account_page._subscription_block(_t(), _status(enabled=False)) == ""
    assert account_page._subscription_block(_t(), None) == ""


def test_subscription_block_active_cancelled_and_past_due():
    t = _t()
    sub = {"plan": "sub_5", "status": "active", "period_end": 1_800_000_000, "renews": True,
           "ends_at": None, "voucher": {"remaining_eur": 3.5, "expires_at": 1_800_000_000, "codes": [
               {"code": "SUB-AAAA-BBBB-CCCC", "remaining_eur": 3.5, "expires_at": 1_800_000_000}]}}
    html = account_page._subscription_block(t, _status(sub, enabled=False), tolerance_days=15)
    assert 'id="subCancel"' in html and 'id="subCancelDlg"' in html and "3.50" in html
    assert "data-subplan" not in html
    past = account_page._subscription_block(t, _status(dict(sub, status="past_due")))
    assert account_page._e(t["sub_past_due"]) in past
    gone = account_page._subscription_block(t, _status(dict(sub, status="cancelled", ends_at=1)))
    assert 'id="subCancel"' not in gone and "2027-01-15" in gone
    act = account_page._subscription_block(t, _status(dict(sub, status="activating")))
    assert account_page._e(t["sub_activating"]) in act and "data-subplan" not in act
    assert "data-subpoll" in act and "data-subpoll" not in html


_VOUCHER = {"remaining_eur": 13.5, "expires_at": 1_800_000_000, "codes": [
    {"code": "SUB-AAAA-BBBB-CCCC", "remaining_eur": 3.5, "expires_at": 1_800_000_000},
    {"code": "SUB-<b>x</b>", "remaining_eur": 10.0, "expires_at": 1_802_678_400}]}


@pytest.mark.parametrize("lang", LANGS)
def test_voucher_box_on_top_with_codes(lang):
    """Richiesta dell'utente del 27/10/2026: il buono era una riga grigia in fondo
    alla scheda del piano e chi si abbonava non lo trovava. Ora e' un riquadro in
    testa all'abbonamento, con codice, saldo, scadenza, uso e «comprende solo»."""
    t = _t(lang)
    sub = {"plan": "sub_10", "status": "active", "period_end": 1_800_000_000, "renews": True,
           "ends_at": None, "voucher": _VOUCHER}
    html = account_page._subscription_block(t, _status(sub), tolerance_days=15)
    box = re.search(r'<div class="subvoucher">.*?</div>', html).group(0)
    assert html.index('class="subvoucher"') < html.index('class="subplans"')
    assert "<code>SUB-AAAA-BBBB-CCCC</code>" in box
    assert "SUB-&lt;b&gt;x&lt;/b&gt;" in box and "<b>x" not in html
    assert account_page._txt(t, "sub_voucher_avail", amount="3.50", date="2027-01-15") in box
    assert account_page._e(t["sub_voucher_title"]) in box and account_page._e(t["sub_voucher_use"]) in box
    assert account_page._txt(t, "sub_voucher_scope", model="Modello-X") in box
    assert "subvoucher" not in account_page._subscription_block(t, _status(dict(sub, voucher=None)))
    gone = dict(sub, status="cancelled", ends_at=1_800_000_000)       # disdetto: il buono resta
    assert "SUB-AAAA-BBBB-CCCC" in account_page._subscription_block(t, _status(gone))


@pytest.mark.parametrize("lang", LANGS)
def test_voucher_emails_show_code_and_where_to_find_it(lang, monkeypatch):
    sent = []
    monkeypatch.setattr(email_service, "_send_email",
                        lambda to, subject, body, **k: sent.append(body) or True)
    common = {"voucher_until": "2027-01-15", "model": "Modello-X", "code": "SUB-AAAA-<i>"}
    assert email_service.send_subscription_active("a@x.it", lang, space="5 GB", voucher="5",
                                                  renews_at="2027-01-14", **common)
    assert email_service.send_subscription_voucher("a@x.it", lang, space="10 GB", voucher="10",
                                                   **common)
    assert email_service.send_subscription_reminder("a@x.it", lang, remaining="3.50", **common)
    for body in sent:
        assert "SUB-AAAA-&lt;i&gt;" in body and "<i>" not in body
        assert "/account#abbonamento" in body and "{" not in body
        assert body.index("SUB-AAAA") < body.index("Modello-X")        # prima di «comprende solo»
    assert "3.50 EUR" in sent[2]
    sent.clear()                                         # buono non ancora emesso: nessun box
    assert email_service.send_subscription_active("a@x.it", lang, space="5 GB", voucher="5",
                                                  renews_at="2027-01-14", voucher_until="",
                                                  model="Modello-X")
    assert "#abbonamento" not in sent[0]


def test_subscription_block_notice_whitelisted():
    t = _t()
    assert t["sub_notice_ok"] in account_page._subscription_block(t, _status(), notice="ok")
    assert "<script" not in account_page._subscription_block(t, _status(), notice="<script>")


def test_plan_header_hides_free_buttons_when_paid():
    t = _t()
    acct = {"free_consent_at": 1, "email": "a@x.it"}
    paid = {"plan": "sub_5", "plan_source": "paid", "plan_until": 2_000_000_000,
            "quota_bytes": 5 * accounts.GIB, "used_bytes": 0, "state": "active"}
    html = account_page._plan_header(t, acct, paid, free_quota_bytes=512 * accounts.MIB,
                                     tolerance_days=15)
    assert "freePlanOff" not in html and "freePlanDlg" not in html
    free = dict(paid, plan="free", plan_source="")
    assert "freePlanOff" in account_page._plan_header(t, acct, free, free_quota_bytes=1,
                                                      tolerance_days=15)


@pytest.mark.parametrize("lang", LANGS)
def test_subscription_emails_compose_in_every_language(lang, monkeypatch):
    sent = []
    monkeypatch.setattr(email_service, "_send_email",
                        lambda to, subject, body, **k: sent.append((subject, body)) or True)
    assert email_service.send_subscription_active("a@x.it", lang, space="5 GB", voucher="5",
                                                  voucher_until="2027-01-15", renews_at="2027-01-14",
                                                  model="Modello-X")
    assert email_service.send_subscription_cancelled("a@x.it", lang, space="5 GB",
                                                     ends_at="2027-01-14", days=15)
    assert len(sent) == 2
    for subject, body in sent:
        assert subject and "{" not in body and "/account" in body
    assert "Modello-X" in sent[0][1] and "Modello-X" not in sent[1][1]      # «comprende solo» del buono


def test_admin_alert_escapes_details(monkeypatch):
    sent = []
    monkeypatch.setattr(email_service, "ADMIN_EMAIL", "admin@x.it")
    monkeypatch.setattr(email_service, "_smtp_available", lambda: True)
    monkeypatch.setattr(email_service, "_send_email",
                        lambda to, subject, body, **k: sent.append((to, subject, body)))
    email_service.admin_notify_subscription("refund_failed", {"payment": "<b>x</b>", "amount": 5.0})
    to, subject, body = sent[0]
    assert to == "admin@x.it" and "rimborso" in subject and "<b>x</b>" not in body


# ------------------------------------------------------------------ fase 2b: schede e cambi

def _prev(mode, kind):
    return {"kind": kind, "mode": mode, "charge_today_eur": 10.0 if mode == "prepaid" else 0.0,
            "period_from": 1_800_000_000, "period_to": 1_802_678_400 if mode == "prepaid" else None}


def _status2(sub, changes, change=None, enabled=True):
    st = _status(sub, enabled)
    for p in st["plans"]:
        p["change"] = changes.get(p["plan"])
    if change:
        st["change"] = change
    return st


_ACTIVE5 = {"plan": "sub_5", "status": "active", "period_end": 1_800_000_000, "renews": True,
            "ends_at": None, "voucher": None}


def test_cards_show_switch_on_the_other_plan():
    t = _t()
    html = account_page._subscription_block(
        t, _status2(_ACTIVE5, {"sub_10": _prev("prepaid", "upgrade")}),
        tolerance_days=15, free_quota_bytes=512 * accounts.MIB, free_active=True)
    assert html.count(account_page._e(t["sub_current_badge"])) == 1           # solo sul 5 GB
    assert 'data-subchange="sub_10"' in html and 'id="subChgDlg_sub_10"' in html
    assert 'id="subCancel"' in html and "data-subplan" not in html
    assert "10 €" in html and "2027-01-15" in html and "2027-02-15" in html  # addebito e periodo
    box = re.findall(r"<button[^>]*data-subchgo[^>]*>", html)
    assert box and all("disabled" in b for b in box)


def test_cards_after_cancel_offer_reactivate_same_and_other_plan():
    t = _t()
    gone = dict(_ACTIVE5, status="cancelled", ends_at=1_800_000_000, renews=False)
    html = account_page._subscription_block(
        t, _status2(gone, {"sub_5": _prev("scheduled", "resume"), "sub_10": _prev("prepaid", "resume")}))
    assert 'data-subchange="sub_5"' in html and 'data-subchange="sub_10"' in html
    assert account_page._e(t["sub_resume_btn"]) in html
    assert account_page._e(t["sub_resume_other_btn"]) in html
    assert 'id="subCancel"' not in html
    # titolo del popup come il pulsante (collaudo sandbox 26/10/2026)
    assert account_page._txt(t, "sub_resume_title", plan=t["plan_name_sub_5"]) in html
    assert account_page._txt(t, "sub_change_title", plan=t["plan_name_sub_5"]) not in html


def test_cards_with_pending_change_hide_reactivate_and_show_cancel_change():
    t = _t()
    gone = dict(_ACTIVE5, status="cancelled", ends_at=1_800_000_000, renews=False)
    change = {"kind": "resume", "plan": "sub_5", "status": "scheduled", "start_at": 1_800_000_000,
              "approved": True}
    html = account_page._subscription_block(t, _status2(gone, {}, change))
    assert "data-subchange" not in html and 'id="subChangeCancel"' in html
    resume = account_page._txt(t, "sub_resume_scheduled", plan=t["plan_name_sub_5"], date="2027-01-15")
    assert resume in html                                     # riattivazione, non «passaggio»
    down = account_page._subscription_block(
        t, _status2(dict(gone, plan="sub_10"), {}, dict(change, kind="downgrade")))
    assert account_page._txt(t, "sub_change_scheduled", plan=t["plan_name_sub_5"], date="2027-01-15") in down
    paying = dict(change, kind="upgrade", plan="sub_10", status="switching")
    html = account_page._subscription_block(t, _status2(_ACTIVE5, {}, paying))
    assert 'data-subpoll="change"' in html


def test_card_with_approved_scheduled_change_does_not_promise_no_more_charges():
    """Collaudo sandbox 26/10/2026: col 10 -> 5 approvato la scheda del 10 GB diceva
    «Disdetto: ... senza altri addebiti» accanto al passaggio programmato."""
    t = _t()
    gone = dict(_ACTIVE5, plan="sub_10", status="cancelled", ends_at=1_800_000_000, renews=False)
    change = {"kind": "downgrade", "plan": "sub_5", "status": "scheduled", "start_at": 1_800_000_000,
              "approved": True}
    html = account_page._subscription_block(t, _status2(gone, {}, change))
    assert account_page._txt(t, "sub_until_card", date="2027-01-15") in html
    assert account_page._txt(t, "sub_cancelled_card", date="2027-01-15") not in html
    waiting = account_page._subscription_block(t, _status2(gone, {}, dict(change, approved=False)))
    assert account_page._txt(t, "sub_cancelled_card", date="2027-01-15") in waiting


def test_downgrade_dialog_says_no_charge_today():
    t = _t()
    ten = dict(_ACTIVE5, plan="sub_10")
    html = account_page._subscription_block(
        t, _status2(ten, {"sub_5": _prev("scheduled", "downgrade")}), tolerance_days=15)
    assert account_page._e(t["sub_change_down_p"].split(".")[0]) in html and "15" in html


@pytest.mark.parametrize("lang", LANGS)
def test_voucher_and_reminder_emails_compose(lang, monkeypatch):
    sent = []
    monkeypatch.setattr(email_service, "_send_email",
                        lambda to, subject, body, **k: sent.append((subject, body)) or True)
    assert email_service.send_subscription_voucher("a@x.it", lang, space="10 GB", voucher="10",
                                                   voucher_until="2027-01-15", model="Modello-X")
    assert email_service.send_subscription_reminder("a@x.it", lang, remaining="3.50",
                                                    voucher_until="2027-01-15", model="Modello-X")
    assert len(sent) == 2 and all(s and "{" not in b and "2027-01-15" in b for s, b in sent)
    assert all("Modello-X" in b for _s, b in sent)
    if lang == "it":
        assert all("Il buono PREMIUM comprende solo:" in b for _s, b in sent)
        assert "Puoi usarlo per le voci PREMIUM" not in sent[1][1]


@pytest.mark.parametrize("lang", LANGS)
def test_space_warning_email_variants(lang, monkeypatch):
    sent = []
    monkeypatch.setattr(email_service, "_send_email",
                        lambda to, subject, body, **k: sent.append((subject, body)) or True)
    ten = {"plan_space": "10 GB", "price": "10", "voucher": "10"}
    five = {"plan_space": "5 GB", "price": "5", "voucher": "5"}
    send = email_service.send_subscription_space
    assert send("a@x.it", lang, used="4.25 GB", space="5 GB", pct=85, offer=ten, model="Modello-X")
    assert send("a@x.it", lang, used="8.5 GB", space="10 GB", pct=85, model="Modello-X")
    assert send("a@x.it", lang, used="430 MB", space="512 MB", pct=84, free_plan=True, offer=five,
                model="Modello-X")
    assert send("a@x.it", lang, used="430 MB", space="512 MB", pct=84, free_plan=True, model="Modello-X")
    (s_up, b_up), (s_full, b_full), (s_sub, b_sub), (s_gone, b_gone) = sent
    assert len({s_up, s_full, s_sub, s_gone}) == 1 and "{" not in b_up + b_full + b_sub + b_gone
    assert "4.25 GB" in b_up and "85" in b_up and "8.5 GB" in b_full and "430 MB" in b_sub
    for with_offer in (b_up, b_sub):                                         # proposta + «comprende solo»
        assert "/account#abbonamento" in with_offer and "Modello-X" in with_offer
    for without in (b_full, b_gone):
        assert "/account#abbonamento" not in without and "Modello-X" not in without
        assert "/account" in without
    data = i18n.load("account_emails")[lang]
    assert data["subscription_space_body"] != data["subscription_space_body_free_plan"]
    if lang == "it":
        assert s_up == "La tua libreria cloud è quasi piena"
        assert "Passa al piano 10 GB" in b_up and "Il buono PREMIUM comprende solo:" in b_up
        assert "non togliamo nulla" in b_full and "libera spazio" in b_full
        assert "dei 512 MB del piano gratuito" in b_sub and "finché il piano gratuito è attivo" in b_sub
        assert "Abbonati al piano 5 GB" in b_sub and "5 € al mese" in b_sub
        assert "del tuo abbonamento" not in b_sub + b_gone
