"""Le voci del modello «ABM TTS (batch)» servito da VoxCPM hanno id
`voxcpm:batch:...`, che cominciano per `voxcpm:` come quelle del fast. Le
funzioni di app.js che decidono modello, voce equivalente, servizio del buono
e testo di consegna non devono scambiarle per voci fast."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

APP = Path("static/js/app.js").read_text(encoding="utf-8")
CASCATA = Path("static/js/audio_cascade.js").read_text(encoding="utf-8")


def _extract_fn(name):
    marker = "function %s(" % name
    start = APP.find(marker)
    assert start >= 0, "%s non trovata" % name
    depth = 0
    i = APP.index("{", start)
    for j in range(i, len(APP)):
        if APP[j] == "{":
            depth += 1
        elif APP[j] == "}":
            depth -= 1
            if depth == 0:
                return APP[start:j + 1]
    raise AssertionError("parentesi non bilanciate in %s" % name)


FUNZIONI = ["_isVoxcpmVoiceId", "_isPocketVoiceId", "_isBatchVoiceId", "_catalogPrefix",
            "_sameCatalogVoice", "_batchDeliveryText", "_deliveryText", "_bookQueueText"]

PRELUDIO = """
const {prefissoBatch} = require(%s);
let MODELLO = 'voxcpm';
let voices = {};
globalThis.document = {getElementById: id => id === 'vmPremium' ? {value: MODELLO} : null};
function _isPocketModelSelected(){ return MODELLO === 'pocket'; }
function _isStudioModelSelected(){ return MODELLO === 's3pro'; }
const T = {pocket_delivery_eta: 'batch {eta}', pocket_delivery_unknown: 'pocket ?',
           voxcpm_batch_delivery_unknown: 'batch ?', voxcpm_delivery_eta: 'fast {eta}',
           book_queued: 'in coda', book_queue_pos: 'posto {pos} fra {wait}',
           book_batch_progress: '{done} di {total}'};
function t(k){ return T[k] || k; }
function fmtDur(min){ return Math.round(min) + ' min'; }
"""

SCENARIO = """
const out = {};
out.batch_ids = ['voxcpm:batch:v2:it-IT/Stefano', 'voxcpm:batch:mine:TOK', 'pocket:v1:it-IT/Stefano',
                 'voxcpm:v2:it-IT/Stefano', 'voxcpm:mine:TOK', 'gemini:flash31:Puck']
  .map(_isBatchVoiceId);

voices = {_pocket: {prefix: 'voxcpm:batch:v2:', clones: true}};
MODELLO = 'pocket';
out.pref_batch_vox = _catalogPrefix();
out.verso_batch = ['voxcpm:v2:it-IT/Stefano', 'pocket:v1:it-IT/Stefano', 'voxcpm:mine:TOK',
                   'voxcpm:batch:v2:it-IT/Stefano'].map(_sameCatalogVoice);
MODELLO = 'voxcpm';
out.pref_fast = _catalogPrefix();
out.verso_fast = ['voxcpm:batch:v2:it-IT/Stefano', 'voxcpm:batch:mine:TOK', 'pocket:v1:it-IT/Stefano',
                  'gemini:flash31:Puck', null].map(_sameCatalogVoice);
voices = {_pocket: {prefix: 'pocket:v1:', clones: false}};
MODELLO = 'pocket';
out.pref_batch_pocket = _catalogPrefix();
out.verso_pocket = _sameCatalogVoice('voxcpm:batch:v2:it-IT/Stefano');
voices = {};
out.pref_senza_stato = _catalogPrefix();
// Modello chiesto esplicitamente (link della card del costo), col Fast scelto.
voices = {_pocket: {prefix: 'voxcpm:batch:v2:', clones: true}};
MODELLO = 'voxcpm';
out.esplicito_batch = ['voxcpm:v2:it-IT/Stefano', 'voxcpm:mine:TOK'].map(id => _sameCatalogVoice(id, true));
out.esplicito_fast = _sameCatalogVoice('voxcpm:batch:v2:it-IT/Stefano', false);
// Lo studio (Fish S3) legge le stesse voci col suo prefisso, anche le
// campionate (`fish:mine:`).
MODELLO = 's3pro';
out.pref_studio = _catalogPrefix();
out.verso_studio = ['voxcpm:v2:it-IT/Stefano', 'voxcpm:batch:v2:it-IT/Stefano', 'voxcpm:mine:TOK',
                    'voxcpm:batch:mine:TOK', 'fish:mine:TOK'].map(_sameCatalogVoice);
out.studio_esplicito_batch = [_sameCatalogVoice('fish:s3pro:it-IT/Stefano', true),
                              _sameCatalogVoice('fish:mine:TOK', true)];
MODELLO = 'voxcpm';
out.dallo_studio = [_sameCatalogVoice('fish:s3pro:it-IT/Stefano'), _sameCatalogVoice('fish:mine:TOK')];
MODELLO = 'pocket';
out.dallo_studio_al_batch = _sameCatalogVoice('fish:mine:TOK');
voices = {};

out.consegna = [
  _deliveryText({voxcpm_eur: 2.75, voxcpm_breakdown: {delivery: {batch: true, eta_s: 1800, max_s: 86400}}}),
  _deliveryText({voxcpm_eur: 2.75, voxcpm_breakdown: {delivery: {batch: true, eta_s: null}}}),
  _deliveryText({voxcpm_eur: 1, voxcpm_breakdown: {delivery: {starts_now: true, eta_s: 600}}}),
  _deliveryText({pocket_eur: 1, pocket_breakdown: {delivery: {eta_s: 3600}}}),
  _deliveryText({pocket_eur: 1, pocket_breakdown: {}}),
  _deliveryText({gemini_eur: 1}),
];
out.coda = [
  _bookQueueText({state: 'queued', position: 2, wait_s: 1200}),
  _bookQueueText({state: 'queued', position: 1, wait_s: null}),
  _bookQueueText({state: 'batch', position: null, done: 3, total: 9}),
  _bookQueueText({state: 'batch', position: null}),
  _bookQueueText({state: 'active', position: 1, wait_s: 60}),
  _bookQueueText(null),
];
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node non disponibile")
def test_id_batch_nelle_funzioni_di_app_js():
    cascata = json.dumps(str(Path("static/js/audio_cascade.js").resolve()))
    codice = (PRELUDIO % cascata) + "\n".join(_extract_fn(n) for n in FUNZIONI) + SCENARIO
    esito = subprocess.run(["node", "-e", codice], capture_output=True, text=True,
                           encoding="utf-8", timeout=60)
    assert esito.returncode == 0, esito.stderr
    out = json.loads(esito.stdout)
    assert out["batch_ids"] == [True, True, True, False, False, False]
    # Il prefisso del batch lo dice il server; senza stato resta quello di Pocket.
    assert out["pref_batch_vox"] == "voxcpm:batch:v2:"
    assert out["pref_fast"] == "voxcpm:v2:"
    assert out["pref_batch_pocket"] == "pocket:v1:"
    assert out["pref_senza_stato"] == "pocket:"
    # Passando di modello resta la voce ascoltata, nella forma del modello.
    assert out["verso_batch"] == ["voxcpm:batch:v2:it-IT/Stefano"] * 2 + [
        "voxcpm:batch:mine:TOK", "voxcpm:batch:v2:it-IT/Stefano"]
    assert out["verso_fast"] == ["voxcpm:v2:it-IT/Stefano", "voxcpm:mine:TOK",
                                 "voxcpm:v2:it-IT/Stefano", "gemini:flash31:Puck", None]
    assert out["verso_pocket"] == "pocket:v1:it-IT/Stefano"
    # Il modello chiesto vince su quello selezionato.
    assert out["esplicito_batch"] == ["voxcpm:batch:v2:it-IT/Stefano", "voxcpm:batch:mine:TOK"]
    assert out["esplicito_fast"] == "voxcpm:v2:it-IT/Stefano"
    assert out["pref_studio"] == "fish:s3pro:"
    assert out["verso_studio"] == ["fish:s3pro:it-IT/Stefano"] * 2 + ["fish:mine:TOK"] * 3
    assert out["studio_esplicito_batch"] == ["voxcpm:batch:v2:it-IT/Stefano", "voxcpm:batch:mine:TOK"]
    assert out["dallo_studio"] == ["voxcpm:v2:it-IT/Stefano", "voxcpm:mine:TOK"]
    assert out["dallo_studio_al_batch"] == "voxcpm:batch:mine:TOK"
    # Il batch su VoxCPM dice la consegna del batch, non quella del fast; senza
    # stima il suo avviso, che ha un tetto, non quello di Pocket.
    assert out["consegna"] == ["batch 30 min", "batch ?", "fast 10 min", "batch 60 min",
                               "pocket ?", ""]
    # Senza un'attesa stimata resta l'avviso generico; durante il batch le parti
    # pronte su quelle totali.
    assert out["coda"] == ["posto 2 fra 20 min", "in coda", "3 di 9", "", "", ""]


def test_buono_del_batch_prima_del_fast():
    """Il servizio del buono si decide dal prefisso: `voxcpm:batch:` e' del
    batch (chiave 'pocket'), e va riconosciuto prima di `voxcpm:`."""
    i = APP.index("function _paySubHintRender(")
    corpo = APP[i:APP.index("\n}\n", i)]
    assert corpo.index("_isBatchVoiceId(ctx.voucherVoice)) ? 'pocket'") < \
        corpo.index("_isVoxcpmVoiceId(ctx.voucherVoice)) ? 'voxcpm'")


def test_invito_dal_catalogo_con_voce_batch():
    # Il batch non si sceglie dal selettore: la voce si apre su ABM TTS.
    corpo = _extract_fn("_applyCatalogVoice")
    assert "_isBatchVoiceId(_catalogVoice)?_sameCatalogVoice(_catalogVoice,false)" in corpo
    assert "'pocket'" not in corpo and "_batchVariant=false" in corpo
    assert "id.lastIndexOf(':')" in corpo
    assert "prefissoBatch" in CASCATA


def test_invito_al_batch_dalla_card_del_fast():
    """La nota della card compare solo col dovuto del batch piu' basso del
    totale e con la stessa voce nel batch; il link fa la stessa strada di una
    scelta nel selettore, che rifa' voce e stima."""
    corpo = _extract_fn("_batchSavingLink")
    assert "f.delivery.batch" in corpo and "data.is_free" in corpo
    assert "alt<Number(data.total_eur)-0.005" in corpo
    assert "_batchVoiceForCurrent()" in corpo
    scelta = _extract_fn("_premiumModelChosen")
    assert "_batchVariant=batch" in scelta and "requestCombinedEstimate()" in scelta
    assert "_onPremiumModelChanged()" in scelta
    assert "vmPrem.addEventListener('change',()=>_premiumModelChosen(false))" in APP
    # In alto a destra, accanto al costo: lo spazio sta nel markup della card.
    assert "_batchSavingLink(data)||_fastReturnLink(data)" in _extract_fn("renderEstimate")
    html = Path("templates/_fragments/html_head.html").read_text(encoding="utf-8")
    riga = html[html.index('class="cost-value-row"'):html.index('id="costPreviewDetail"')]
    assert 'id="costPreviewValue"' in riga and 'id="costBatchHint"' in riga


VARIANTE = """
const {batchOfferto} = require(%s);
const VOCI = ['voxcpm:v2:it-IT/Stefano', 'voxcpm:batch:v2:it-IT/Stefano'].map(id => ({id}));
let voices = {_voxcpm: {available: true}, _pocket: {available: true, prefix: 'voxcpm:batch:v2:', clones: true},
              it: {voices: VOCI}};
const bookLangState = {code: 'it'};
let _premiumModelPicked = false, _batchVariant = false, generating = false, stime = 0;
let voce = 'voxcpm:v2:it-IT/Stefano';
const nodo = tag => ({tag, figli: [], testo: '', attr: {}, ls: {},
  set textContent(v) { this.testo = v; }, get textContent() { return this.testo + this.figli.map(f => f.textContent).join(''); },
  appendChild(f) { this.figli.push(f); return f; }, setAttribute(k, v) { this.attr[k] = v; },
  addEventListener(t, f) { this.ls[t] = f; }});
const vm = {value: 'voxcpm'}, modale = {hidden: true};
globalThis.document = {getElementById: id => ({vmPremium: vm, geminiPayModal: modale})[id] || null,
  createElement: nodo, createTextNode: x => ({textContent: x})};
const {prefissoBatch} = require(%s);
function getCurrentVoiceId() { return voce; }
function _tOr(k, ripiego) { return ripiego; }
function _hideCascadeNote() {}
function _isStudioModelSelected() { return vm.value === 's3pro'; }
function _onPremiumModelChanged() { voce = _sameCatalogVoice(voce); }
function requestCombinedEstimate() { stime++; }
"""
VARIANTE_FN = ["_isVoxcpmVoiceId", "_isPocketVoiceId", "_isBatchVoiceId", "_premiumModel", "_isPocketModelSelected",
               "_catalogPrefix", "_sameCatalogVoice", "_premiumVoicesForLang", "_batchVoiceForCurrent",
               "_premiumModelChosen", "_batchSavingLink", "_fastAltEur", "_fastReturnLink", "_batchNotCheaper",
               "_costVariantLink"]
VARIANTE_USO = """
const fast = {total_eur: 5.81, voxcpm_eur: 5.81, voxcpm_breakdown: {delivery: {eta_s: 60}, batch_alt_eur: 4.57}};
const batch = alt => ({total_eur: 4.57, voxcpm_eur: 4.57, voxcpm_breakdown: {delivery: {batch: true}, fast_alt_eur: alt}});
const testo = l => l && l.figli.filter(f => f.attr === undefined || f.attr.role !== 'tooltip').map(f => f.textContent).join('');
const out = {};
const invito = _batchSavingLink(fast);
out.invito = [testo(invito), _fastReturnLink(fast)];
invito.ls.click({preventDefault() {}});
out.batch = [_premiumModel(), vm.value, voce, stime, _batchSavingLink(batch(5.81))];
const ritorno = _fastReturnLink(batch(5.81));
out.ritorno = [testo(ritorno), testo(_fastReturnLink(null))];
// Conviene ancora / non conviene piu' / fast gratis / senza confronto.
out.conviene = [5.81, 4.57, 0, undefined].map(a => _batchNotCheaper(batch(a)));
modale.hidden = false; out.pagamento_aperto = _batchNotCheaper(batch(0)); modale.hidden = true;
generating = true; out.in_corso = _batchNotCheaper(batch(0)); generating = false;
ritorno.ls.click({preventDefault() {}});
out.fast = [_premiumModel(), voce, stime];
_premiumModelChosen(true); vm.value = 'flash38';
out.altro_modello = _premiumModel();
vm.value = 'voxcpm'; _premiumModelChosen(false); voices._pocket.available = false;
out.batch_spento = _batchSavingLink(fast);
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node non disponibile")
def test_il_batch_e_solo_la_variante_economica_di_abm_tts():
    """Si attiva dal link della card, si lascia dal link opposto, e non resta
    acceso se non fa risparmiare; il selettore resta su ABM TTS."""
    cascata = json.dumps(str(Path("static/js/audio_cascade.js").resolve()))
    codice = (VARIANTE % (cascata, cascata)) + "\n".join(_extract_fn(n) for n in VARIANTE_FN) + VARIANTE_USO
    esito = subprocess.run(["node", "-e", codice], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert esito.returncode == 0, esito.stderr
    out = json.loads(esito.stdout)
    assert out["invito"] == ["Save with batch (€4.57)", None]
    assert out["batch"] == ["pocket", "voxcpm", "voxcpm:batch:v2:it-IT/Stefano", 1, None]
    # Senza stima il ritorno c'e' lo stesso: dal selettore non si puo' chiedere.
    assert out["ritorno"][0] == "Back to ABM TTS (€5.81)"
    assert out["ritorno"][1].strip() == "Back to ABM TTS"
    assert out["conviene"] == [False, True, True, False]
    assert out["pagamento_aperto"] is False and out["in_corso"] is False
    assert out["fast"] == ["voxcpm", "voxcpm:v2:it-IT/Stefano", 2]
    assert out["altro_modello"] == "flash38" and out["batch_spento"] is None


def test_ritorno_dal_batch_in_ogni_lingua():
    src = Path("templates/_fragments/i18n_data.js").read_text(encoding="utf-8")
    for lang in ("it", "en", "fr", "es", "de", "zh", "hi"):
        assert "Object.assign(L.%s,{batch_back_link:" % lang in src, lang
    assert src.count("batch_back_note:") == 7
