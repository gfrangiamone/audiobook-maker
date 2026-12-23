"""Test statici sul source di app.js per verificare la presenza del meccanismo di stima combinata."""
from pathlib import Path

from test.spa_js import spa_js

APP = spa_js()
I18N = Path("templates/_fragments/i18n_data.js").read_text(encoding="utf-8")


def test_has_request_combined_estimate():
    assert "function requestCombinedEstimate" in APP


def test_debounce_present():
    assert "estimateDebounceTimer" in APP


def test_estimate_cache_present():
    assert "_estimateCache" in APP


def test_listener_not_on_voice_change():
    """Il codice deve documentare esplicitamente che non si rifà stima sul cambio voce."""
    assert "no re-estimate on voice change" in APP.lower()


def test_renders_into_cost_preview():
    """renderEstimate deve riferirsi ai nodi del DOM definiti nel template."""
    assert "renderEstimate" in APP
    assert "costPreviewValue" in APP
    assert "costPreviewDetail" in APP


def test_uses_combined_estimate_endpoint():
    assert "/api/combined_estimate" in APP


def test_listener_on_aitoggle_and_vmpremium():
    """Triggers su aiToggle e vmPremium ma NON su vv o vvPremium per re-estimate."""
    # request triggered by these change events
    assert "aiToggle" in APP and "vmPremium" in APP and "requestCombinedEstimate" in APP


def test_no_request_estimate_on_voice_change():
    """vv e vvPremium NON devono triggerare requestCombinedEstimate (la voce non cambia il costo)."""
    import re
    forbidden = [
        re.compile(r"getElementById\(['\"]vv['\"]\)[^;]{0,80}requestCombinedEstimate"),
        re.compile(r"getElementById\(['\"]vvPremium['\"]\)[^;]{0,80}requestCombinedEstimate"),
        re.compile(r"['\"]vv['\"]\s*\)\.addEventListener\(['\"]change['\"]\s*,\s*requestCombinedEstimate"),
        re.compile(r"['\"]vvPremium['\"]\s*\)\.addEventListener\(['\"]change['\"]\s*,\s*requestCombinedEstimate"),
    ]
    for pat in forbidden:
        m = pat.search(APP)
        assert m is None, f"voice change must not trigger requestCombinedEstimate (matched: {m.group(0) if m else None})"


def test_stale_response_guarded():
    """Dopo l'await fetch, deve esserci un confronto fra getEstimateCacheKey() corrente e la key snapshot."""
    assert "getEstimateCacheKey()" in APP
    # In particolare deve apparire il pattern: after await, check getEstimateCacheKey() !== key
    assert ("getEstimateCacheKey() !== key" in APP) or ("getEstimateCacheKey()!==key" in APP)


def test_cache_key_includes_jobid():
    """getEstimateCacheKey deve includere jobId per evitare cross-job cache pollution."""
    import re
    m = re.search(r"function getEstimateCacheKey\(\)\s*\{(.*?)^\}", APP, re.MULTILINE | re.DOTALL)
    assert m, "getEstimateCacheKey not found"
    body = m.group(1)
    assert "jobId" in body, "cache key must include jobId"


def test_free_quota_exhausted_one_text_without_network_hint():
    """Stima, nota del popup di pagamento e 402 passano dallo stesso testo,
    qualunque chiave abbia finito il credito: la nota «accedi con il tuo
    account» sulla rete (28/10/2026) indicava come aggirarla con un account
    nuovo, e la UI non riceve piu' la chiave che ha negato."""
    helper = APP[APP.find("function _freeQuotaExhaustedText(fallback)"):APP.find("function _freeCapNote")]
    assert "t('free_quota_exhausted')" in helper
    assert APP.count("_freeQuotaExhaustedText(") == 4
    assert "free_quota_network" not in APP and "quota_scope" not in APP
    assert "free_quota_network" not in I18N


def _fn(name):
    start = APP.index("function " + name + "(")
    end = APP.index("\nfunction ", start + 1)
    return APP[start:end]


def test_preselezione_ai_dalla_stima_senza_sovrapprezzo():
    """ai_opt_no_extra_cost spunta l'ottimizzazione AI; la ritira solo se
    l'aveva spuntata lei, mai dopo una scelta dell'utente."""
    body = _fn("_syncAiOptPreselect")
    assert "data.ai_opt_no_extra_cost" in body
    assert "_aiOptUserSet" in body and "_aiOptAuto" in body
    assert "!tg.disabled" in body and "_allSelectedOptimized()" in body
    assert "(!want&&!_aiOptAuto))return" in body
    assert "requestCombinedEstimate()" in body
    est = _fn("_doCombinedEstimate")
    assert est.count("_syncAiOptPreselect(") == 2  # cache e risposta fresca


def test_il_click_dell_utente_vince_sulla_preselezione():
    init = _fn("_initAiOptToggle")
    assert "aiToggle.onchange=function(){_aiOptUserSet=true;_aiOptAuto=false;" in init
    assert "_aiOptPreselectReset();" in init
    # Nuovo libro / reset del wizard: la scelta dell'utente non si eredita.
    assert APP.count("_aiOptPreselectReset();") >= 3


def test_prezzo_superato_attenuato_finche_non_arriva_il_nuovo():
    # Cambiando modello restava scritto per 1-2 s il prezzo di quello di prima.
    assert "classList.add('is-stale')" in _fn("requestCombinedEstimate")
    assert "classList.remove('is-stale')" in _fn("renderEstimate")
