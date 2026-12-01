import pricing_common
import speechify_tts


def test_is_available_gated_by_key_and_rate(monkeypatch):
    monkeypatch.delenv("ABM_SPEECHIFY_API_KEY", raising=False)
    assert speechify_tts.is_available() is False
    monkeypatch.setenv("ABM_SPEECHIFY_API_KEY", "sk_test")
    assert speechify_tts.is_available() is True
    # Senza tariffa di listino il motore non si offre (default 0).
    monkeypatch.delenv("ABM_SIMBA35_RATE_EUR_PER_MCHAR", raising=False)
    assert speechify_tts.rate_eur_per_mchar() == 0.0
    assert speechify_tts.is_available() is False


def test_config_defaults(monkeypatch):
    for k in ("ABM_SPEECHIFY_MAX_CONCURRENCY", "ABM_SPEECHIFY_PER_JOB_CONCURRENCY",
              "ABM_SIMBA35_COST_USD_PER_MCHAR", "ABM_SPEECHIFY_FREE_THRESHOLD_EUR"):
        monkeypatch.delenv(k, raising=False)
    assert speechify_tts.max_concurrency() == 3
    assert speechify_tts.per_job_concurrency() == 1
    assert speechify_tts.cost_usd_per_mchar() == 15.0
    assert speechify_tts.free_threshold_eur() == 0.50


def test_rate_and_cost_never_negative(monkeypatch):
    monkeypatch.setenv("ABM_SIMBA35_RATE_EUR_PER_MCHAR", "-3")
    monkeypatch.setenv("ABM_SIMBA35_COST_USD_PER_MCHAR", "-1")
    assert speechify_tts.rate_eur_per_mchar() == 0.0
    assert speechify_tts.cost_usd_per_mchar() == 0.0


def test_config_overrides(monkeypatch):
    monkeypatch.setenv("ABM_SPEECHIFY_MAX_CONCURRENCY", "5")
    monkeypatch.setenv("ABM_SPEECHIFY_PER_JOB_CONCURRENCY", "2")
    assert speechify_tts.max_concurrency() == 5
    assert speechify_tts.per_job_concurrency() == 2


def test_concurrency_floor_at_one(monkeypatch):
    monkeypatch.setenv("ABM_SPEECHIFY_MAX_CONCURRENCY", "0")
    monkeypatch.setenv("ABM_SPEECHIFY_PER_JOB_CONCURRENCY", "-3")
    assert speechify_tts.max_concurrency() == 1
    assert speechify_tts.per_job_concurrency() == 1


def test_price_zero_chars_is_free():
    p = speechify_tts.compute_user_price_eur(0)
    assert p["user_price_eur"] == 0.0
    assert p["is_free"] is True


def test_price_is_flat_rate_unlinked_from_cost(monkeypatch):
    monkeypatch.setenv("ABM_SIMBA35_RATE_EUR_PER_MCHAR", "20")
    monkeypatch.setenv("ABM_SIMBA35_COST_USD_PER_MCHAR", "15")
    monkeypatch.setenv("ABM_SPEECHIFY_FREE_THRESHOLD_EUR", "0.50")
    p = speechify_tts.compute_user_price_eur(200_000)
    assert p["list_price_eur"] == p["user_price_eur"] == 4.0
    assert p["cost_usd"] == 3.0
    assert p["is_free"] is False
    # Il costo non tocca il prezzo.
    monkeypatch.setenv("ABM_SIMBA35_COST_USD_PER_MCHAR", "99")
    assert speechify_tts.compute_user_price_eur(200_000)["user_price_eur"] == 4.0


def test_price_same_per_char_in_every_language(monkeypatch):
    # Nessun fattore lingua: un'ora di cinese costa meno di un'ora d'italiano
    # perche' contiene meno caratteri, come il costo Speechify.
    monkeypatch.setenv("ABM_SIMBA35_RATE_EUR_PER_MCHAR", "20")
    it = speechify_tts.compute_user_price_eur(100_000, "it")
    zh = speechify_tts.compute_user_price_eur(100_000, "zh")
    assert it == zh and zh["lang_factor"] == 1.0


def test_price_below_threshold_is_free(monkeypatch):
    monkeypatch.setenv("ABM_SIMBA35_RATE_EUR_PER_MCHAR", "20")
    monkeypatch.setenv("ABM_SPEECHIFY_FREE_THRESHOLD_EUR", "0.50")
    p = speechify_tts.compute_user_price_eur(20_000)   # 0,40 EUR
    assert p["list_price_eur"] == 0.40 and p["user_price_eur"] == 0.0 and p["is_free"] is True


def test_char_rate_price_helper():
    p = pricing_common.char_rate_price(250_000, 12.0, 0.91, 0.5, factor=3.3)
    assert p == {"chars": 250_000, "lang_factor": 3.3, "cost_usd": round(0.825 * 0.91, 6),
                 "user_price_eur": 9.9, "list_price_eur": 9.9, "is_free": False,
                 "free_threshold_eur": 0.5}
    assert pricing_common.char_rate_price(None, 12.0, 1.0, 0.5)["chars"] == 0
    assert pricing_common.char_rate_price("x", 12.0, 1.0, 0.5)["is_free"] is True
    assert pricing_common.char_rate_price(-5, 12.0, 1.0, 0.5)["chars"] == 0


def test_estimate_book_cost_sums_chapters(monkeypatch):
    monkeypatch.setenv("ABM_SIMBA35_RATE_EUR_PER_MCHAR", "20")

    class _Ch:
        def __init__(self, text):
            self.text = text

    chapters = [_Ch("a" * 100_000), _Ch("b" * 100_000)]
    est = speechify_tts.estimate_book_cost(chapters, language="it")
    assert est["chars_total"] == 200_000
    assert est["chars_per_chapter"] == [100_000, 100_000]
    assert est["model_key"] == "simba-3.5"
    assert est["language"] == "it"
    assert est["user_price_eur"] == speechify_tts.compute_user_price_eur(200_000)["user_price_eur"] == 4.0
