"""Audit premium: i job pagati con un voucher di rimborso non contano due volte
lo stesso incasso.

Un voucher `kind="refund"` restituisce l'incasso di un job d'origine. Se
quell'incasso e' ancora nei totali (origine "completed", tipicamente un
rimborso da ticket su un job consegnato), la riga pagata col voucher esce da
ricavo e margine netto: restano i costi, marcata `_refund_voucher`. Se
l'origine e' stata rimborsata (`*_refunded`, ricavo 0) la riga del voucher e'
l'unico punto in cui l'incasso compare e resta contata. I voucher gift
(regalo a chi ha donato) e i pagamenti PayPal contano sempre; i voucher
PROMO- (test e omaggi dell'admin) mai.
"""
import json

import pytest

import audiobook_app as app_mod
import gemini_cost_audit
import optimization_cost_audit
import payment
import routes_admin_audit
import translation_cost_audit


ADMIN_TOKEN = "test-admin-token"
COST = 0.20


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(app_mod, "ADMIN_TOKEN", ADMIN_TOKEN)
    for mod in (gemini_cost_audit, translation_cost_audit, optimization_cost_audit):
        monkeypatch.setattr(mod, "_DATA_DIR", tmp_path)
    monkeypatch.setattr(routes_admin_audit, "_synth_running_gemini_audit_records", lambda: [])
    monkeypatch.setattr(routes_admin_audit, "_synth_running_translation_audit_records", lambda: [])
    monkeypatch.setattr(routes_admin_audit, "_synth_running_optimization_audit_records", lambda: [])
    app_mod.app.config["TESTING"] = True
    with app_mod.app.test_client() as c:
        yield c


def _write(tmp_path, prefix, records):
    with open(tmp_path / f"{prefix}_2026-11.jsonl", "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")


def _rec(job_id, charged, method, token, *, outcome="completed"):
    return {
        "ts": "2026-11-10T10:00:00", "job_id": job_id, "outcome": outcome,
        "model_key": "m", "language": "en", "source_lang": "en", "target_lang": "it",
        "user_price_eur_charged": charged, "google_cost_eur_actual": COST,
        "payment_method": method, "payment_token_short": token,
    }


def _voucher(kind, origin_job_id, spent_by, amount):
    return {"kind": kind, "origin_job_id": origin_job_id, "amount_eur": amount,
            "remaining_eur": 0.0,
            "uses": [{"job_id": spent_by, "amount_eur": amount, "at": 0,
                      "remaining_after": 0.0}]}


def _fee(rev):
    return routes_admin_audit._compute_paypal_fee_eur(rev, "paypal")


def _get(client, url):
    return client.get(url, headers={"X-Admin-Token": ADMIN_TOKEN}).get_json()


def test_totali_tts_refund_gift_paypal(client, monkeypatch, tmp_path):
    _write(tmp_path, "gemini_cost_audit", [
        _rec("orig_done", 5.00, "paypal", "5AB12345..."),
        _rec("ticket_refund", 5.50, "voucher", "ABCD-EFG..."),
        _rec("orig_failed", 4.00, "paypal", "6CD12345...", outcome="failed_refunded"),
        _rec("auto_refund", 4.40, "voucher", "HJKL-MNP..."),
        _rec("gift", 3.00, "voucher", "GIFT-QRS..."),
        _rec("paypal", 2.00, "paypal", "7EF12345..."),
    ])
    monkeypatch.setattr(payment, "_vouchers", {
        "ABCD-EFGH-JKLM": _voucher("refund", "orig_done", "ticket_refund", 5.50),
        "HJKL-MNPQ-RSTU": _voucher("refund", "orig_failed", "auto_refund", 4.40),
        "GIFT-QRST-UVWX-YZ23": _voucher("gift", None, "gift", 3.00),
    })

    out = _get(client, "/admin/api/gemini_cost_audit")
    rows = {r["job_id"]: r for r in out["records"]}

    # Doppio conteggio: la riga resta, marcata, con il costo e ricavo 0.
    ticket = rows["ticket_refund"]
    assert ticket["_refund_voucher"] is True
    assert ticket["_refund_origin_job_id"] == "orig_done"
    assert ticket["_eff_revenue_eur"] == 0.0
    assert ticket["_net_margin_eur"] == -COST
    # Origine rimborsata: il voucher e' l'unico incasso, resta contato.
    assert not rows["auto_refund"].get("_refund_voucher")
    assert rows["auto_refund"]["_eff_revenue_eur"] == 4.40
    # Gift e PayPal contano.
    assert not rows["gift"].get("_refund_voucher")
    assert rows["gift"]["_eff_revenue_eur"] == 3.00
    assert rows["paypal"]["_eff_revenue_eur"] == 2.00

    agg = out["aggregates"]
    revenue = 5.00 + 4.40 + 3.00 + 2.00
    cost = 5 * COST  # completed: orig_done, ticket_refund, auto_refund, gift, paypal
    fees = _fee(5.00) + _fee(2.00)
    assert agg["count"] == 5
    assert agg["revenue_eur"] == pytest.approx(revenue)
    assert agg["margin_eur"] == pytest.approx(revenue - cost)
    assert agg["paypal_fees_eur"] == pytest.approx(fees)
    assert agg["net_margin_eur"] == pytest.approx(revenue - cost - fees)


def test_origine_in_un_altro_audit(client, monkeypatch, tmp_path):
    """Rimborso di una traduzione consegnata speso su un audiolibro: l'origine
    sta nell'audit traduzioni, il doppio conteggio si vede lo stesso."""
    _write(tmp_path, "translation_cost_audit", [
        _rec("tr_done", 6.00, "paypal", "8GH12345..."),
    ])
    _write(tmp_path, "gemini_cost_audit", [
        _rec("tts_by_voucher", 6.00, "voucher", "WXYZ-ABC..."),
        _rec("tts_paypal", 2.00, "paypal", "9JK12345..."),
    ])
    monkeypatch.setattr(payment, "_vouchers", {
        "WXYZ-ABCD-EFGH": _voucher("refund", "tr_done", "tts_by_voucher", 6.00),
    })

    agg = _get(client, "/admin/api/gemini_cost_audit")["aggregates"]
    assert agg["revenue_eur"] == pytest.approx(2.00)
    assert agg["net_margin_eur"] == pytest.approx(2.00 - 2 * COST - _fee(2.00))


@pytest.mark.parametrize("prefix,url", [
    ("translation_cost_audit", "/admin/api/translation_cost_audit"),
    ("optimization_cost_audit", "/admin/api/optimization_cost_audit"),
])
def test_traduzione_e_ottimizzazione(client, monkeypatch, tmp_path, prefix, url):
    _write(tmp_path, prefix, [
        _rec("orig_done", 5.00, "paypal", "5AB12345..."),
        _rec("ticket_refund", 5.00, "voucher", "ABCD-EFG..."),
        _rec("gift", 3.00, "voucher", "GIFT-QRS..."),
    ])
    monkeypatch.setattr(payment, "_vouchers", {
        "ABCD-EFGH-JKLM": _voucher("refund", "orig_done", "ticket_refund", 5.00),
        "GIFT-QRST-UVWX-YZ23": _voucher("gift", None, "gift", 3.00),
    })

    agg = _get(client, url)["aggregates"]
    assert agg["revenue_eur"] == pytest.approx(8.00)
    assert agg["net_margin_eur"] == pytest.approx(8.00 - 3 * COST - _fee(5.00))


@pytest.mark.parametrize("prefix,url", [
    ("gemini_cost_audit", "/admin/api/gemini_cost_audit"),
    ("translation_cost_audit", "/admin/api/translation_cost_audit"),
    ("optimization_cost_audit", "/admin/api/optimization_cost_audit"),
])
def test_voucher_promo_fuori_dai_totali(client, monkeypatch, tmp_path, prefix, url):
    """I voucher PROMO- (test e omaggi dell'admin) non portano soldi: ricavo 0,
    restano i costi. I gift restano contati."""
    _write(tmp_path, prefix, [
        _rec("promo", 4.00, "voucher", "PROMO-AB..."),
        _rec("gift", 3.00, "voucher", "GIFT-QRS..."),
        _rec("paypal", 2.00, "paypal", "7EF12345..."),
    ])
    monkeypatch.setattr(payment, "_vouchers", {})

    out = _get(client, url)
    rows = {r["job_id"]: r for r in out["records"]}
    assert rows["promo"]["_promo_voucher"] is True
    assert rows["promo"]["_eff_revenue_eur"] == 0.0
    assert rows["promo"]["_net_margin_eur"] == -COST
    assert not rows["gift"]["_promo_voucher"]

    agg = out["aggregates"]
    assert agg["revenue_eur"] == pytest.approx(5.00)
    assert agg["net_margin_eur"] == pytest.approx(5.00 - 3 * COST - _fee(2.00))


def test_voce_campionata_pagata_con_promo():
    import voice_clone_audit as vca
    rec = {"id": "vc_x", "state": "ready",
           "payment": {"type": "voucher", "token": "PROMO-ABCD-EFGH-JKLM", "amount_eur": 5.0}}
    r = vca.row(rec, sub_voucher_fn=payment.is_subscription_voucher,
                promo_voucher_fn=payment.is_promo_voucher)
    assert r["promo_voucher"] is True
    assert r["revenue_eur"] == 0.0
    gift = dict(rec, payment={"type": "voucher", "token": "GIFT-ABCD-EFGH-JKLM", "amount_eur": 5.0})
    assert vca.row(gift, promo_voucher_fn=payment.is_promo_voucher)["revenue_eur"] == 5.0
