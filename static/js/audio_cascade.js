'use strict';
/* Cascata lingua -> modello -> accento -> voce del pannello Impostazioni audio.
 *
 * FUNZIONE PURA: nessun accesso al DOM, nessuna globale dell'app. app/*.js la
 * chiama e riversa il risultato nei <select>; tutta la logica che puo'
 * rompersi vive qui, dove `node --test` la raggiunge senza un browser.
 *
 * La lingua non e' una scelta dell'utente: e' una proprieta' del libro. Questa
 * funzione riceve la lingua e decide COSA RESTA POSSIBILE, riportando in
 * `changes` cio' che ha dovuto spostare — che e' poi il testo che l'utente
 * legge quando forza la lingua.
 *
 * CONFINE — L'ACCENTO DEL TAB PREMIUM RESTA FUORI DA QUI.
 * Lo producono i popolatori in app/premium.js (`_populateVoxcpmAccents()` e
 * `_populateSpeechifyAccents()`, che ricavano i locali dalle voci, e
 * `_updateAccentDropdown()` per Gemini): la cascata non
 * lo calcola, non lo preserva e non lo segnala in `changes`. Calcolarlo qui
 * senza che nessuno lo riversi nel DOM produrrebbe due verita' che sembrano
 * una sola — e la piu' testata sarebbe quella che non gira. Della cascata
 * premium restano i modelli e le voci, che app/*.js riversa davvero.
 */

function _voci(catalog, lang) {
  var dati = catalog && catalog[lang];
  return (dati && Array.isArray(dati.voices)) ? dati.voices : [];
}

function _haPrefisso(voci, prefisso) {
  for (var i = 0; i < voci.length; i++) {
    var id = voci[i] && voci[i].id;
    if (typeof id === 'string' && id.indexOf(prefisso) === 0) return true;
  }
  return false;
}

/* Vero se l'id appartiene a un motore a pagamento. Stessa fonte di verita'
   di modelliPer/vociPremium: mai il campo `engine` del catalogo, sempre il
   prefisso dell'id — e' quello, non la vetrina, a decidere la cassa. Un
   `engine` mancante o sbagliato su una voce a pagamento non deve mai farla
   scivolare nel tab gratuito. */
function _ePremium(id) {
  if (typeof id !== 'string') return false;
  return id.indexOf('gemini:') === 0
      || id.indexOf('voxcpm:') === 0
      || id.indexOf('pocket:') === 0
      || id.indexOf('fish:') === 0
      || id.indexOf('speechify:') === 0;
}

/* Prefisso degli id delle voci del modello fast di catalogo. Non 'voxcpm:'
   e basta: le voci del modello batch servito da VoxCPM sono 'voxcpm:batch:'. */
var PREFISSO_FAST = 'voxcpm:v2:';

/* Prefisso delle voci del modello studio (chiave 's3pro', Fish S3): le
   stesse voci inventate del catalogo, col campione Gemini. */
var PREFISSO_STUDIO = 'fish:s3pro:';

/* Prefisso degli id delle voci del modello batch (chiave 'pocket' nella UI):
   lo dice il server, perche' dipende dal motore che lo serve
   (`voxcpm:batch:v2:` o `pocket:v1:`). */
function prefissoBatch(catalog) {
  var p = catalog && catalog._pocket && catalog._pocket.prefix;
  return (typeof p === 'string' && p) ? p : 'pocket:';
}

/* Modelli premium disponibili per la lingua. L'ordine e' quello mostrato
   nel selettore, e il primo e' anche il predefinito: VOXCPM2, lo studio
   (Fish S3, solo dove il server lo accende: altrimenti le sue voci non
   arrivano), Simba, poi i Gemini (3.1, 3.8 PREMIUM+). Il batch non e' un
   modello da scegliere: e' la variante economica di VOXCPM2 (batchOfferto). */
function modelliPer(catalog, lang) {
  var voci = _voci(catalog, lang);
  var out = [];
  var voxAttivo = !!(catalog && catalog._voxcpm && catalog._voxcpm.available);
  if (voxAttivo && _haPrefisso(voci, PREFISSO_FAST)) out.push('voxcpm');
  if (_haPrefisso(voci, PREFISSO_STUDIO)) out.push('s3pro');
  /* Simba 3.5 e' multilingue: compare in ogni lingua per cui il catalogo
     del server porta voci (lingue con almeno 2 voci per genere). */
  if (_haPrefisso(voci, 'speechify:simba-3.5:')) out.push('simba-3.5');
  /* Un modello Gemini per volta: il server puo' spegnerne uno (interruttore
     ABM_<MODELLO>_ENABLE o canale non disponibile) e allora le sue voci non
     arrivano nel catalogo. */
  if (_haPrefisso(voci, 'gemini:flash31:')) out.push('flash31');
  if (_haPrefisso(voci, 'gemini:flash38:')) out.push('flash38');
  return out;
}

/* Vero se VOXCPM2 ha la variante batch per la lingua: stesse voci, consegna
   in coda, prezzo piu' basso. La attiva il link nella card del costo. */
function batchOfferto(catalog, lang) {
  return !!(catalog && catalog._pocket && catalog._pocket.available)
      && modelliPer(catalog, lang).indexOf('voxcpm') !== -1
      && _haPrefisso(_voci(catalog, lang), prefissoBatch(catalog));
}

/* Voci del tab Standard: solo il motore gratuito, filtrate per locale. */
function vociStandard(catalog, lang, locale) {
  var out = [];
  var voci = _voci(catalog, lang);
  for (var i = 0; i < voci.length; i++) {
    var v = voci[i];
    if (!v || _ePremium(v.id)) continue;
    if (locale && v.locale !== locale) continue;
    out.push(v);
  }
  return out;
}

/* ORDINE DEGLI ACCENTI — per diffusione, non per alfabeto.
 *
 * I locali arrivano dal catalogo nell'ordine alfabetico dello ShortName Edge
 * (en-AU, en-CA, en-GB, ... en-US): un elenco cosi' mette in cima l'accento
 * che quasi nessuno cerca e spinge in fondo quello che cerca la maggioranza.
 * Questa tabella dice, dentro una stessa lingua, quali varianti vengono
 * prima; i locali che non compaiono qui restano in coda in ordine alfabetico,
 * cosi' un locale nuovo compare comunque senza toccare il codice.
 *
 * Non e' una classifica di dignita' delle varianti: e' l'ordine in cui la
 * gente le cerca in un catalogo di audiolibri.
 */
var LOCALI_PRIORITARI = [
  'en-US', 'en-GB', 'en-AU', 'en-CA', 'en-IN', 'en-IE', 'en-NZ', 'en-ZA',
  'es-ES', 'es-MX', 'es-AR', 'es-CO', 'es-US', 'es-CL', 'es-PE',
  'pt-BR', 'pt-PT',
  'fr-FR', 'fr-CA', 'fr-BE', 'fr-CH',
  'de-DE', 'de-AT', 'de-CH',
  'it-IT', 'it-CH',
  'zh-CN', 'zh-TW', 'zh-HK',
  'ar-EG', 'ar-SA', 'ar-AE', 'ar-MA', 'ar-DZ', 'ar-IQ',
  'nl-NL', 'nl-BE',
  'sv-SE', 'sv-FI',
  'ta-IN', 'ta-LK', 'ta-SG', 'ta-MY',
  'bn-BD', 'bn-IN',
  'ur-PK', 'ur-IN',
  'sw-KE', 'sw-TZ'
];

var _RANGO_LOCALE = (function () {
  var m = {};
  for (var i = 0; i < LOCALI_PRIORITARI.length; i++) {
    m[LOCALI_PRIORITARI[i].toLowerCase()] = i;
  }
  return m;
})();

/* Ordina una lista di locali per importanza. I noti nell'ordine della
   tabella, gli ignoti dopo, in ordine alfabetico. Non muta l'argomento. */
function ordinaLocali(locali) {
  var noti = [], ignoti = [];
  for (var i = 0; i < locali.length; i++) {
    var loc = locali[i];
    var k = String(loc).toLowerCase();
    if (Object.prototype.hasOwnProperty.call(_RANGO_LOCALE, k)) noti.push(loc);
    else ignoti.push(loc);
  }
  noti.sort(function (a, b) {
    return _RANGO_LOCALE[String(a).toLowerCase()] - _RANGO_LOCALE[String(b).toLowerCase()];
  });
  ignoti.sort();
  return noti.concat(ignoti);
}

function localiStandard(catalog, lang) {
  var visti = {}, out = [];
  var voci = vociStandard(catalog, lang, '');
  for (var i = 0; i < voci.length; i++) {
    var loc = voci[i].locale || '';
    if (loc && !visti[loc]) { visti[loc] = true; out.push(loc); }
  }
  return ordinaLocali(out);
}

/* Voci premium per modello.
 *
 * L'id porta gia' il modello: gemini_tts.get_voices() emette
 * `gemini:<model_key>:<Nome>`, quindi il prefisso completo separa i due
 * modelli Gemini da solo. Il campo `model_key` c'e' anche nel catalogo, ma
 * filtrare sull'id non dipende dalla sua presenza: se un domani sparisse, un
 * filtro su model_key lascerebbe passare le voci di ENTRAMBI i modelli
 * silenziosamente, mentre questo non restituisce nulla e il difetto si vede. */
function vociPremium(catalog, lang, model) {
  var prefisso = model === 'voxcpm' ? PREFISSO_FAST
               : model === 'pocket' ? prefissoBatch(catalog)
               : model === 's3pro' ? PREFISSO_STUDIO
               : model === 'simba-3.5' ? 'speechify:simba-3.5:'
               : 'gemini:' + model + ':';
  var out = [];
  var voci = _voci(catalog, lang);
  for (var i = 0; i < voci.length; i++) {
    var v = voci[i];
    var id = v && v.id;
    if (typeof id !== 'string' || id.indexOf(prefisso) !== 0) continue;
    out.push(v);
  }
  return out;
}

/* Voci personali del dispositivo (voci campionate, spec §3.8): solo quelle
   pronte, con lingua e accento coincidenti, nella STESSA forma delle voci di
   catalogo — id, genere, clip demo, campione — cosi' la combo e i player di
   app/*.js non devono distinguere una voce campionata da una di catalogo.
   `locale` vuoto = qualunque accento della lingua.
   `model` 'pocket' (il modello batch): la stessa voce nella forma batch
   (`voxcpm:batch:mine:<token>`, voice_utils.batch_voice_id) se il motore del
   batch legge le voci campionate (`_pocket.clones`), nessuna altrimenti.
   `model` 's3pro' (lo studio): la forma `fish:mine:<token>` se lo studio le
   legge (`_fish.clones`), nessuna altrimenti, e senza clip: lo studio fa
   l'anteprima sul testo del libro. Il fast e il batch fanno sentire le clip
   VoxCPM (`fast_demo_urls`); una voce nata nello studio compare li' solo
   quando VoxCPM le ha generate (`fast_ready`), in background dopo
   l'approvazione. */
function vociMie(catalog, lang, locale, model) {
  var batch = model === 'pocket';
  var studio = model === 's3pro';
  if (batch && !(catalog && catalog._pocket && catalog._pocket.clones)) return [];
  if (studio && !(catalog && catalog._fish && catalog._fish.clones)) return [];
  var mine = (catalog && Array.isArray(catalog._mine)) ? catalog._mine : [];
  var out = [];
  for (var i = 0; i < mine.length; i++) {
    var m = mine[i];
    if (!m || m.state !== 'ready' || !m.voice_id) continue;
    if (lang && m.lang !== lang) continue;
    if (locale && m.locale !== locale) continue;
    if (!studio && m.fast_ready === false) continue;
    var d = (!studio && m.fast_demo_urls) || {};
    var demos = [];
    if (d.common) demos.push({common: true, url: d.common});
    if (d.extra) demos.push({common: false, url: d.extra});
    var id = m.voice_id;
    if (batch && id.indexOf('voxcpm:') === 0) id = 'voxcpm:batch:' + id.slice(7);
    if (studio && id.indexOf('voxcpm:mine:') === 0) id = 'fish:mine:' + id.slice(12);
    out.push({
      id: id, clone_id: m.id, mine: true, owner: !!m.owner,
      name: (typeof m.name === 'string') ? m.name : '',
      lang: m.lang, locale: m.locale,
      gender: m.gender === 'f' ? 'Female' : 'Male',
      demos: demos,
      // Velocita' impostata dal proprietario: le clip escono al passo
      // nativo, il player la applica come playbackRate.
      speed: (Number(m.speed) > 0) ? Number(m.speed) : 1,
      sample_url: '/api/voice_clone/' + m.id + '/sample.wav'
    });
  }
  return out;
}

function _preserva(valore, disponibili) {
  return (valore && disponibili.indexOf(valore) !== -1) ? valore : null;
}

/* Voci gratuite preferite come default, nell'ordine. Il catalogo arriva in
   ordine alfabetico di ShortName, quindi per l'inglese la prima voce e'
   australiana: senza questa preferenza un libro inglese si aprirebbe su
   en-AU e due sole voci, mentre il vecchio updVoices() proponeva una voce
   americana. La preferenza e' sul NOME dentro l'id, non sul locale: e' la
   stessa regola di prima, riportata qui dove si sceglie. */
var VOCI_STANDARD_PREFERITE = ['Isabella', 'Guy', 'Davis'];

function _vocePreferita(voci) {
  for (var i = 0; i < voci.length; i++) {
    var id = voci[i] && voci[i].id;
    if (typeof id !== 'string') continue;
    for (var k = 0; k < VOCI_STANDARD_PREFERITE.length; k++) {
      if (id.indexOf(VOCI_STANDARD_PREFERITE[k]) !== -1) return voci[i];
    }
  }
  return null;
}

function _idsDi(voci) {
  var out = [];
  for (var i = 0; i < voci.length; i++) out.push(voci[i].id);
  return out;
}

function resolveAudioSelection(input) {
  input = input || {};
  var catalog = input.catalog || {};
  var current = input.current || {};
  var lang = String(input.lang || '').split('-')[0].toLowerCase();
  var changes = [];
  /* `dove` dice a QUALE TAB appartiene il cambiamento ('standard' | 'premium';
     '' = riguarda entrambi, come il downgrade di tab/modello). Serve alla nota
     che l'utente legge: un reset di voce avvenuto nel tab che non ha davanti
     e' un annuncio su qualcosa che non vede. */
  var segna = function (what, from, to, reason, dove) {
    if (from === to) return;
    changes.push({what: what, from: from || '', to: to || '', reason: reason,
                  dove: dove || ''});
  };

  /* ── Modelli premium ─────────────────────────────────────────────── */
  var models = modelliPer(catalog, lang);
  var premiumEnabled = models.length > 0;

  /* Si conserva solo il modello che l'utente ha scelto. `modelDefault` dice
     che quello nel selettore l'ha messo la cascata: e' il predefinito di
     un'altra lingua (libro riconosciuto in arabo -> Gemini 3.1, poi
     corretto a mano in italiano) e conservarlo toglierebbe il primo
     modello della lista proprio dove c'e'. */
  var model = (current.modelDefault ? null : _preserva(current.model, models))
    || (models.length ? models[0] : '');
  if (current.model && model !== current.model) {
    segna('model', current.model, model,
          premiumEnabled ? 'model_unavailable_in_lang' : 'no_premium_voices');
  }

  /* ── Tab ─────────────────────────────────────────────────────────── */
  var tab = current.tab === 'premium' ? 'premium' : 'standard';
  if (tab === 'premium' && !premiumEnabled) {
    segna('tab', 'premium', 'standard', 'no_premium_voices');
    tab = 'standard';
  }

  /* ── Accento e voce, tab Standard ────────────────────────────────── */
  var accentiStd = localiStandard(catalog, lang);
  var accentoStd = _preserva(current.standardAccent, accentiStd);
  if (!accentoStd) {
    /* Nessun accento da conservare: e' la voce predefinita a decidere il
       locale, non l'ordine del catalogo. Quando l'utente ha gia' scelto un
       accento valido invece si rispetta quello, altrimenti sceglierlo non
       servirebbe a niente. */
    var prefLang = _vocePreferita(vociStandard(catalog, lang, ''));
    accentoStd = (prefLang && prefLang.locale)
                 || (accentiStd.length ? accentiStd[0] : '');
  }
  if (current.standardAccent && accentoStd !== current.standardAccent) {
    segna('accent', current.standardAccent, accentoStd, 'accent_unavailable_in_lang',
          'standard');
  }
  /* Con un solo locale il filtro non serve: mostra tutte le voci gratuite. */
  var vociStd = vociStandard(catalog, lang, accentiStd.length > 1 ? accentoStd : '');
  var idsStd = _idsDi(vociStd);
  var voceStd = _preserva(current.standardVoice, idsStd);
  if (!voceStd) {
    var prefVoce = _vocePreferita(vociStd);
    voceStd = (prefVoce && prefVoce.id) || (idsStd.length ? idsStd[0] : '');
  }
  if (current.standardVoice && voceStd !== current.standardVoice) {
    segna('voice', current.standardVoice, voceStd, 'voice_unavailable_in_lang',
          'standard');
  }

  /* ── Voce del tab PREMIUM ────────────────────────────────────────── */
  /* Solo la voce: l'accento premium sta fuori dalla cascata (vedi CONFINE
     in testa al file). */
  /* La variante batch resta accesa finche' il modello e' VOXCPM2 e la lingua
     la offre: le voci sono le stesse, con l'id del batch. */
  var batch = !!current.batch && model === 'voxcpm' && batchOfferto(catalog, lang);
  var vociPrem = premiumEnabled ? vociPremium(catalog, lang, batch ? 'pocket' : model) : [];
  var idsPrem = _idsDi(vociPrem);
  var vocePrem = _preserva(current.premiumVoice, idsPrem)
                 || (idsPrem.length ? idsPrem[0] : '');
  if (current.premiumVoice && vocePrem !== current.premiumVoice) {
    segna('voice', current.premiumVoice, vocePrem, 'voice_unavailable_in_lang',
          'premium');
  }

  return {
    lang: lang,
    premiumEnabled: premiumEnabled,
    standard: {accents: accentiStd, accent: accentoStd,
               voices: vociStd, voice: voceStd},
    premium: {models: models, model: model, batch: batch,
              voices: vociPrem, voice: vocePrem},
    changes: changes
  };
}

/* Doppia esposizione: `window` per il browser (script `defer`, nessun
   bundler), `module.exports` per node --test. */
if (typeof window !== 'undefined') {
  window.resolveAudioSelection = resolveAudioSelection;
  window.modelliPer = modelliPer;
  window.batchOfferto = batchOfferto;
  window.vociMie = vociMie;
  window.prefissoBatch = prefissoBatch;
  /* Anche i popolatori d'accento del tab Premium (app/premium.js) ordinano per
     diffusione: la tabella e' una sola, qui. */
  window.ordinaLocali = ordinaLocali;
}
if (typeof module !== 'undefined' && module.exports) {
  module.exports = {resolveAudioSelection: resolveAudioSelection,
                    modelliPer: modelliPer,
                    batchOfferto: batchOfferto,
                    vociMie: vociMie,
                    prefissoBatch: prefissoBatch,
                    ordinaLocali: ordinaLocali};
}
