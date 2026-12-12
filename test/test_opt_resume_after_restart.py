"""Incidente GJKFsT4Qwx3zjLbu64Ppdg (12/12/2026): il deploy delle 09:33 ha
interrotto un'ottimizzazione pagata con buono al capitolo 66 di 70.
All'avvio il buono e' stato riaccreditato (job non in memoria) e il recovery
ha rifatto l'ottimizzazione dal capitolo 1, gratis.

- i capitoli gia' ottimizzati si riusano al giro dopo;
- il descrittore porta il pagamento della sola ottimizzazione;
- il riaccredito all'avvio salta i job che il recovery riprende pagati;
- se il job pagato non riparte, il rimborso lo fa il recovery.
"""
import pytest

import chunk_reuse
import generation_engine as ge
import payment
import pending_jobs
import recovery


# --- checkpoint dei capitoli ottimizzati --------------------------------

def test_capitolo_salvato_si_riusa_solo_a_parita_di_testo_lingua_prompt(tmp_path):
    assert chunk_reuse.save_optimized_chapter(tmp_path, 3, "orig", "it", "P", "ottimizzato")
    assert chunk_reuse.load_optimized_chapter(tmp_path, 3, "orig", "it", "P") == "ottimizzato"
    assert chunk_reuse.load_optimized_chapter(tmp_path, 3, "orig2", "it", "P") is None
    assert chunk_reuse.load_optimized_chapter(tmp_path, 3, "orig", "en", "P") is None
    assert chunk_reuse.load_optimized_chapter(tmp_path, 3, "orig", "it", "Q") is None
    assert chunk_reuse.load_optimized_chapter(tmp_path, 4, "orig", "it", "P") is None
    chunk_reuse.clear_optimized_chapters(tmp_path)
    assert chunk_reuse.load_optimized_chapter(tmp_path, 3, "orig", "it", "P") is None


def test_testo_vuoto_o_file_rotto_non_si_riusa(tmp_path):
    chunk_reuse.save_optimized_chapter(tmp_path, 1, "orig", "it", "P", "   ")
    assert chunk_reuse.load_optimized_chapter(tmp_path, 1, "orig", "it", "P") is None
    (tmp_path / chunk_reuse.OPT_CHAPTERS_DIR / "2.json").write_text("{rotto", encoding="utf-8")
    assert chunk_reuse.load_optimized_chapter(tmp_path, 2, "orig", "it", "P") is None


def test_senza_cartella_dati_nessun_riuso():
    assert chunk_reuse.load_optimized_chapter(None, 1, "a", "it", "P") is None
    assert chunk_reuse.save_optimized_chapter(None, 1, "a", "it", "P", "b") is False
    chunk_reuse.clear_optimized_chapters(None)


class _Ch:
    def __init__(self, index, text):
        self.index = index
        self.title = f"Cap {index}"
        self.text = text
        self.char_count = len(text)
        self.word_count = len(text.split())


class _Info:
    def __init__(self, n):
        self.title = "Libro"
        self.chapters = [_Ch(i, f"Testo originale del capitolo {i}.") for i in range(1, n + 1)]

    def recompute_totals(self):
        pass


@pytest.fixture
def harness(monkeypatch, tmp_path):
    jobs = {}
    monkeypatch.setattr(ge, "_jobs", jobs)
    monkeypatch.setattr(ge, "_upload_dir", tmp_path)
    monkeypatch.setattr(ge, "_set_job_status", lambda j, s: j.update({"status": s}))
    monkeypatch.setattr(ge, "rehydrate_job_texts", lambda *a, **k: None)
    monkeypatch.setattr(ge, "_log_activity", lambda *a, **k: None)
    monkeypatch.setattr(ge, "_write_optimization_audit", lambda *a, **k: None)
    monkeypatch.setattr(ge, "_send_optimization_failed_email", lambda *a, **k: None)
    monkeypatch.setattr(ge, "_refund_job_payment", lambda *a, **k: None)
    monkeypatch.setattr(pending_jobs, "mark_failed", lambda jid: None)
    return jobs, tmp_path


def _job(n):
    # opt_auto_generate False e nessuna email: il run si ferma a fine LLM.
    return {"info": _Info(n), "email_registered": True, "opt_lang": "it",
            "opt_auto_generate": False}


def test_ottimizzazione_interrotta_riparte_dal_primo_capitolo_mancante(harness, monkeypatch):
    jobs, work = harness
    calls = []

    def llm_che_muore_al_terzo(text, chapter_num=None, **k):
        if chapter_num == 3:
            raise RuntimeError("restart")
        calls.append(chapter_num)
        return text.upper()

    jobs["j1"] = _job(4)
    monkeypatch.setattr(ge, "_optimize_chapter_text", llm_che_muore_al_terzo)
    ge.run_optimization("j1")
    assert calls == [1, 2]

    # Nuovo processo: libro ri-parsato, testi originali.
    calls.clear()
    jobs["j1"] = _job(4)
    monkeypatch.setattr(ge, "_optimize_chapter_text",
                        lambda text, chapter_num=None, **k: calls.append(chapter_num) or text.upper())
    ge.run_optimization("j1")
    assert calls == [3, 4]
    assert [ch.text for ch in jobs["j1"]["info"].chapters] == [
        f"TESTO ORIGINALE DEL CAPITOLO {i}." for i in range(1, 5)]
    # A run concluso i checkpoint spariscono.
    assert not (work / "j1" / chunk_reuse.OPT_CHAPTERS_DIR).exists()


# --- pagamento della sola ottimizzazione nel recovery -------------------

def _rec(**kw):
    rec = {"id": "jobOPT", "phase": "optimize", "payment": None,
           "payment_token": "VOUCH-1", "payment_type": "voucher",
           "payment_email": "u@x.it", "payment_amount_eur": 1.2}
    rec.update(kw)
    return rec


def test_pagamento_ottimizzazione_dal_descrittore():
    assert recovery._descriptor_payment(_rec()) == {
        "token": "VOUCH-1", "method": "voucher", "llm_eur": 1.2}
    # In fase generate l'ottimizzazione e' gia' consegnata: non si rende.
    assert recovery._descriptor_payment(_rec(phase="generate")) is None
    assert recovery._descriptor_payment(_rec(payment_token="")) is None
    assert recovery._descriptor_payment(_rec(payment_amount_eur=0)) is None
    combinato = {"token": "T", "total_eur": 3.0, "llm_eur": 1.0, "method": "paypal"}
    assert recovery._descriptor_payment(_rec(payment=combinato)) is combinato


def test_job_ripresi_esclusi_dal_riaccredito(monkeypatch):
    monkeypatch.setenv("ABM_RECOVER_ENABLED", "1")
    recs = [_rec(id="pagato"), _rec(id="gratis", payment_token=""),
            _rec(id="tradotto", phase="translate"), _rec(id="vecchio", payment_token=None,
                                                         payment_amount_eur=None)]
    monkeypatch.setattr(pending_jobs, "orphans", lambda: recs)
    assert recovery.resumable_job_ids() == {"pagato"}
    monkeypatch.setenv("ABM_RECOVER_ENABLED", "0")
    assert recovery.resumable_job_ids() == set()


def test_riaccredito_all_avvio_salta_i_job_ripresi(tmp_path, monkeypatch):
    monkeypatch.setattr(payment, "_DATA_DIR", tmp_path)
    monkeypatch.setattr(payment, "_PAID_JOBS_DONE_FILE", tmp_path / "_paid_jobs_done.json")
    monkeypatch.setattr(payment, "_paid_jobs_done", [])
    monkeypatch.setattr(payment, "_vouchers", {})
    code, _ = payment._create_voucher("u@x.it", 5.0, kind="test", note="t")
    payment._voucher_consume(code, 1.2, job_id="ripreso")
    payment._voucher_consume(code, 1.0, job_id="perso")
    before = payment._voucher_remaining(payment._vouchers[code])
    payment._recover_orphaned_voucher_charges({}, resumable={"ripreso"})
    after = payment._voucher_remaining(payment._vouchers[code])
    assert after == pytest.approx(before + 1.0)


def test_job_pagato_che_non_riparte_viene_rimborsato(monkeypatch):
    rec = _rec(id="jobX")
    monkeypatch.setattr(pending_jobs, "orphans", lambda: [rec])
    monkeypatch.setattr(pending_jobs, "consume_clean_shutdown", lambda: True)
    monkeypatch.setattr(pending_jobs, "mark_running", lambda jid: 1)
    monkeypatch.setattr(recovery.time, "sleep", lambda s: None)

    def boom(jid, r):
        raise FileNotFoundError("input mancante")

    fallback = []
    monkeypatch.setattr(recovery, "_reenqueue_orphan", boom)
    monkeypatch.setattr(recovery, "_orphan_fallback", lambda jid, r: fallback.append(jid))
    monkeypatch.setattr(recovery, "_jobs", lambda: {})
    recovery._recover_orphan_jobs()
    assert fallback == ["jobX"]

    fallback.clear()
    rec["payment_token"] = ""
    recovery._recover_orphan_jobs()
    assert fallback == []


def test_fallback_rimborsa_il_pagamento_dell_ottimizzazione(monkeypatch):
    seen = []
    monkeypatch.setattr(recovery, "_orphan_job_delivered", lambda jid, r: False)
    monkeypatch.setattr(recovery, "_refund_payment_on_orphan",
                        lambda jid, job_like, reason: seen.append(job_like["payment"]))
    monkeypatch.setattr(recovery, "_send_interrupted_email", lambda *a, **k: None)
    monkeypatch.setattr(pending_jobs, "mark_failed", lambda jid: None)
    recovery._orphan_fallback("jobOPT", _rec())
    assert seen == [{"token": "VOUCH-1", "method": "voucher", "llm_eur": 1.2}]
