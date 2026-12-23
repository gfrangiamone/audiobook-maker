// ═══════════════════ PREMIUM (Gemini) VOICE TAB ═══════════════════

// Selezione Speechify persistita fuori dal DOM: il dropdown `geminiAccent` è
// CONDIVISO con Gemini e viene ripopolato da _updateAccentDropdown() con codici
// accento Gemini; leggere `prev` dal solo DOM fa perdere la scelta dell'utente.
// Queste due variabili sono la fonte di verità per accento (locale della voce)
// e voce Speechify, aggiornate solo dagli onchange utente e usate per
// ripristinare dopo ogni rebuild.
let _speechifyAccentSel='';
let _speechifyVoiceSel='';
const _SIMBA_MODEL='simba-3.5';

function _isSpeechifyModelSelected(){
  const vm=document.getElementById('vmPremium');
  return !!(vm&&vm.value===_SIMBA_MODEL);
}

function _isVoxcpmVoiceId(id){return typeof id==='string'&&id.indexOf('voxcpm:')===0;}
function _isPocketVoiceId(id){return typeof id==='string'&&id.indexOf('pocket:')===0;}
function _isFishVoiceId(id){return typeof id==='string'&&id.indexOf('fish:')===0;}
// Voce del catalogo delle voci inventate: VoxCPM, il modello batch o lo
// studio, che leggono le stesse voci con altri motori. Ascolto dalle clip (o
// dal campione), niente anteprima.
function _isCatalogVoiceId(id){return _isVoxcpmVoiceId(id)||_isPocketVoiceId(id)||_isFishVoiceId(id);}

// Il modello che leggera' il libro: quello del selettore, o 'pocket' (la
// chiave storica del batch) quando di ABM TTS e' attiva la variante economica.
function _premiumModel(){
  const vm=document.getElementById('vmPremium');
  const m=vm?vm.value:'';
  return (_batchVariant&&m==='voxcpm')?'pocket':m;
}
// Vero per i modelli del catalogo delle voci inventate (VoxCPM, batch e
// studio): stessi controlli (accento, voce col carattere, ascolto).
function _isVoxcpmModelSelected(){
  const vm=document.getElementById('vmPremium');
  return !!(vm&&(vm.value==='voxcpm'||vm.value==='s3pro'));
}
function _isPocketModelSelected(){return _premiumModel()==='pocket';}
function _isStudioModelSelected(){
  const vm=document.getElementById('vmPremium');
  return !!(vm&&vm.value==='s3pro');
}
// Voce del modello batch, qualunque motore lo serva (`pocket:` o la forma
// batch delle voci VoxCPM, `voxcpm:batch:`).
function _isBatchVoiceId(id){
  return _isPocketVoiceId(id)||(typeof id==='string'&&id.indexOf('voxcpm:batch:')===0);
}
// Prefisso degli id del modello di catalogo selezionato (o di quello chiesto
// con `batch`). Quello del batch lo dice il server (_pocket.prefix): dipende
// dal motore che serve il batch. Lo studio ha il suo (`fish:s3pro:`).
function _catalogPrefix(batch){
  if(typeof batch!=='boolean'){
    if(_isStudioModelSelected())return 'fish:s3pro:';
    batch=_isPocketModelSelected();
  }
  if(!batch)return 'voxcpm:v2:';
  return (typeof prefissoBatch==='function')?prefissoBatch(voices):'pocket:v1:';
}
// La stessa voce nel modello selezionato (o in quello chiesto con `batch`):
// passando dal fast al batch (e ritorno) resta scelta la voce che l'utente ha
// ascoltato. Le voci campionate passano fra `voxcpm:mine:`,
// `voxcpm:batch:mine:` e `fish:mine:` (studio); se il modello non le legge,
// la voce non c'e' e il rebuild ripiega sulla prima.
function _sameCatalogVoice(id,batch){
  if(typeof id!=='string')return id;
  const m=/^(?:voxcpm:batch:v2|voxcpm:v2|pocket:v1|fish:s3pro):(.+)$/.exec(id);
  if(m)return _catalogPrefix(batch)+m[1];
  const c=/^(?:voxcpm:(?:batch:)?|fish:)mine:(.+)$/.exec(id);
  if(!c)return id;
  if(typeof batch!=='boolean'){
    if(_isStudioModelSelected())return 'fish:mine:'+c[1];
    batch=_isPocketModelSelected();
  }
  return (batch?'voxcpm:batch:mine:':'voxcpm:mine:')+c[1];
}
// La voce Fast scelta, nella forma del batch, se il batch c'e' per la lingua
// del libro e la legge (catalogo o voce campionata): '' altrimenti. Il link
// della card del costo passa al batch solo se la voce resta la stessa.
function _batchVoiceForCurrent(){
  if(_premiumModel()!=='voxcpm'
     ||typeof batchOfferto!=='function'||!batchOfferto(voices,bookLangState.code||'it'))return '';
  const cur=(typeof getCurrentVoiceId==='function')?getCurrentVoiceId():'';
  if(!_isVoxcpmVoiceId(cur)||_isBatchVoiceId(cur))return '';
  const id=_sameCatalogVoice(cur,true);
  const lang=bookLangState.code||'it';
  const pool=_premiumVoicesForLang(_catalogPrefix(true))
    .concat((typeof vociMie==='function')?vociMie(voices,lang,'','pocket'):[]);
  return pool.some(v=>v&&v.id===id)?id:'';
}
// Scelta dell'utente: un modello dal selettore (mai la variante economica) o,
// dal link della card del costo, la variante `batch` di ABM TTS e il ritorno.
// Voce, accento, velocita', capitoli e opzioni restano; la stima si rifa'.
function _premiumModelChosen(batch){
  _premiumModelPicked=true;
  _batchVariant=batch;
  // La nota della cascata parlava della voce che il cambio sta per sostituire.
  _hideCascadeNote();
  // Ripopola voci e accenti e propaga il cambio alla firma dell'anteprima.
  _onPremiumModelChanged();
  // Il link di prima vale per il modello di prima: torna con la nuova stima.
  const hint=document.getElementById('costBatchHint');
  if(hint){hint.textContent='';hint.hidden=true;}
  requestCombinedEstimate();
}

// Selezioni VoxCPM persistite fuori dal DOM. Stessa ragione documentata per
// _speechifyAccentSel/_speechifyVoiceSel: i dropdown si ricostruiscono a ogni
// cambio di tab, modello o lingua, e senza una fonte di verita' esterna la
// scelta dell'utente si perde a ogni rebuild.
let _voxcpmAccentSel='';
let _voxcpmVoiceSel='';
// Stessa memoria per il ramo Gemini di updVoicesPremium(), che ne era privo:
// era l'unico dei tre a ricostruire #vvPremium senza ripristinare la scelta,
// e la perdeva anche restando dentro il tab premium (B1).
let _geminiVoiceSel='';

/* Riallinea la memoria fuori dal DOM alla voce premium appena imposta al
   select. Quale delle tre lo dice il PREFISSO dell'id, non il modello nella
   combo: e' il prefisso a decidere di quale motore e' quella voce. */
function _allineaMemoriaVocePremium(id){
  if(typeof id!=='string'||!id)return;
  if(_isCatalogVoiceId(id))_voxcpmVoiceSel=id;
  else if(id.startsWith('speechify:'))_speechifyVoiceSel=id;
  else if(id.startsWith('gemini:'))_geminiVoiceSel=id;
}

/* Invito dal catalogo gratuito (spec catalogo §7.5): la scheda di un libro
   porta ?voice=<id>. Si legge e si ripulisce dall'URL all'avvio; si applica
   una volta sola, quando l'utente arriva alle voci (step 3): tab PREMIUM,
   modello e accento della voce, poi la voce. Se il libro caricato non la
   offre (lingua diversa) resta la scelta di sempre, senza messaggi. */
let _catalogVoice='';
(function(){
  const q=new URLSearchParams(location.search);
  const v=q.get('voice');
  if(!v)return;
  q.delete('voice');
  const qs=q.toString();
  history.replaceState(null,'',location.pathname+(qs?'?'+qs:'')+location.hash);
  if(/^(gemini|voxcpm|pocket|fish):[A-Za-z0-9À-ÖØ-öø-ſ:_\/.-]+$/.test(v))_catalogVoice=v;
})();
function _applyCatalogVoice(){
  if(!_catalogVoice||wizMode!=='audio')return;
  // Una voce batch si apre su ABM TTS con la stessa voce: la variante
  // economica la propone la card del costo, quando conviene.
  const id=_isBatchVoiceId(_catalogVoice)?_sameCatalogVoice(_catalogVoice,false):_catalogVoice;
  _catalogVoice='';
  // Lo studio ('fish:s3pro:...') ha la chiave nel secondo campo, come Gemini.
  const model=(_isCatalogVoiceId(id)&&!_isFishVoiceId(id))?id.split(':')[0]:id.split(':')[1];
  const vm=document.getElementById('vmPremium');
  if(!vm||!Array.prototype.some.call(vm.options,o=>o.value===model))return;
  if(wizardState.audioTab!=='premium')switchAudioTab('premium');
  // Manutenzione o testo oltre il tetto PREMIUM: switchAudioTab non cambia tab.
  if(wizardState.audioTab!=='premium')return;
  _allineaMemoriaVocePremium(id);
  if(model==='voxcpm'){
    // `<prefisso>:<locale>/<Nome>`: il locale sta dopo l'ultimo ':'.
    const coda=id.slice(id.lastIndexOf(':')+1);
    const loc=coda.indexOf('/')>0?coda.split('/')[0]:'';
    if(loc)_voxcpmAccentSel=loc;
  }
  vm.value=model;
  _premiumModelPicked=true;_batchVariant=false;
  _onPremiumModelChanged();
}

// Una voce nata nello studio compare nel fast e nel batch quando VoxCPM ne
// ha generato le clip, in background dopo l'approvazione (`fast_ready`):
// passando a quei modelli si rilegge l'elenco, al piu' ogni 30 s.
let _vcFastRefreshAt=0;
function _refreshMineIfFastPending(){
  const vm=document.getElementById('vmPremium');
  if(!vm||vm.value!=='voxcpm')return;
  const mine=(voices&&Array.isArray(voices._mine))?voices._mine:[];
  if(!mine.some(m=>m&&m.state==='ready'&&m.fast_ready===false))return;
  if(Date.now()-_vcFastRefreshAt<30000)return;
  _vcFastRefreshAt=Date.now();
  Promise.resolve(loadVoices()).then(()=>updVoicesPremium()).catch(()=>{});
}

// Mostra/nasconde i controlli in base al modello premium selezionato e
// (ri)popola voci/accento coerentemente.
function _onPremiumModelChanged(){
  const styleRow=document.getElementById('geminiStyleRow');
  const sampleRow=document.getElementById('voxcpmSampleRow');
  const simba=_isSpeechifyModelSelected();
  const vox=_isVoxcpmModelSelected();
  // Istruzioni di stile: solo Gemini. Ascolto: solo VoxCPM. Le emozioni di
  // Simba sono sparite col 3.5, che le accetta ma non le applica.
  if(styleRow)styleRow.hidden=simba||vox;
  // Velocita' su tutti i modelli: il batch la applica ABM al PCM dei chunk
  // (pocket_tts.synthesize), il worker legge al passo della voce.
  const speedRow=document.getElementById('speedRow');
  if(speedRow)speedRow.hidden=false;
  /* Il box d'ascolto vive FUORI da #tabPremium (sta nella
     .preview-cost-row, accanto alla stima costo e sotto lo slider della
     velocita' che lo influenza): tabPremium.hidden non lo copre. E questa
     funzione gira anche mentre l'utente guarda le Voci
     Standard — applyBookLanguage() la chiama a ogni giro di cascata per
     ricostruire i controlli premium — quindi il modello da solo non
     basta a decidere: senza il tab, il box comparirebbe fra le voci
     gratuite, che con VOXCPM2 non c'entrano niente. */
  const inPremium=!!(wizardState&&wizardState.audioTab==='premium');
  // Lo studio (Fish S3) ha l'anteprima contestuale come Gemini, non il box
  // d'ascolto del campione: i due box non convivono (vedi html_head).
  const studio=_isStudioModelSelected();
  if(sampleRow)sampleRow.hidden=!(vox&&inPremium&&!studio);
  if(studio)_pauseVoxcpmSample();
  if(vox){
    // La visibilita' della riga la decide _populateVoxcpmAccents(): con un
    // solo locale non c'e' niente da scegliere.
    _populateVoxcpmAccents();
  }else if(simba){
    // Si lascia VoxCPM (verso Simba): la riga campione sparisce, e il player
    // non deve continuare a suonare invisibile dietro di essa.
    _pauseVoxcpmSample();
    _populateSpeechifyAccents();
  }else{
    // Si lascia VoxCPM (verso Gemini), stessa ragione del ramo Simba sopra.
    _pauseVoxcpmSample();
    // Gemini: ripristina l'accento gemini gestito da _updateAccentDropdown().
    if(typeof _updateAccentDropdown==='function')_updateAccentDropdown();
  }
  updVoicesPremium();
  _refreshMineIfFastPending();
  if(typeof _onPreviewParamsChanged==='function')_onPreviewParamsChanged();
  if(typeof vcSyncButton==='function')vcSyncButton();
}

// Voci campionate del dispositivo nella forma del modello di catalogo
// selezionato (vociMie): fast, batch o studio (`fish:mine:`, se lo studio le
// legge).
function _mieCatalogo(loc){
  if(typeof vociMie!=='function')return [];
  const model=_isStudioModelSelected()?'s3pro':(_isPocketModelSelected()?'pocket':'voxcpm');
  return vociMie(voices,bookLangState.code||'it',loc||'',model);
}

// Le voci premium della lingua del libro con un dato prefisso di id.
// Sorgente unica dei dropdown accento e voce: cosi' un accento compare se e
// solo se esiste una voce che lo porta.
function _premiumVoicesForLang(pref){
  const lang=bookLangState.code||'it';
  const d=voices&&voices[lang];
  const arr=(d&&Array.isArray(d.voices))?d.voices:[];
  return arr.filter(v=>v&&typeof v.id==='string'&&v.id.indexOf(pref)===0);
}
function _voxcpmVoicesForLang(){return _premiumVoicesForLang(_catalogPrefix());}
function _speechifyVoicesForLang(){return _premiumVoicesForLang('speechify:'+_SIMBA_MODEL+':');}

// Dropdown accento del tab Premium per i motori con voci di catalogo
// (VoxCPM, batch, Simba). I locali si ricavano dalle voci, non da una
// tabella: il catalogo e' una variabile (D10) e una lingua puo' guadagnare
// varianti senza rilascio. `prev` e' la scelta persistita del motore, NON
// acc.value, che puo' contenere un codice accento Gemini (dropdown
// condiviso). Restituisce il locale scelto; `onPick` registra le scelte
// dell'utente.
function _fillPremiumAccents(voci,prev,onPick){
  const acc=document.getElementById('geminiAccent');
  if(!acc)return prev;
  const grezzi=[];
  for(const v of voci){
    if(v.locale&&grezzi.indexOf(v.locale)<0)grezzi.push(v.locale);
  }
  // Ordine per diffusione, non alfabetico: la tabella dei locali sta in
  // audio_cascade.js ed e' la stessa che ordina gli accenti del tab Standard.
  const locali=(typeof ordinaLocali==='function')?ordinaLocali(grezzi):grezzi.sort();
  acc.innerHTML='';
  for(const loc of locali){
    const o=document.createElement('option');
    o.value=loc;
    o.textContent=_voxcpmLocaleLabel(loc);
    acc.appendChild(o);
  }
  acc.value=(locali.indexOf(prev)>=0)?prev:(locali.length?locali[0]:'');
  // Un dropdown con un'unica voce non e' una scelta. Il valore resta
  // impostato anche a riga nascosta: e' lui a filtrare le voci.
  const row=document.getElementById('geminiAccentRow');
  if(row)row.hidden=locali.length<2;
  acc.onchange=()=>{
    onPick(acc.value);
    updVoicesPremium();
    if(typeof _onPreviewParamsChanged==='function')_onPreviewParamsChanged();
  };
  return acc.value;
}

// Tratti di una voce Simba (stile e timbro, chiavi inglesi dal catalogo)
// nella lingua dell'interfaccia. Le chiavi trait_* sono concordate con
// «voce» (femminile); per le voci maschili vince trait_*_m dove la lingua la
// declina (it, fr, es). Ultimo ripiego la chiave stessa, cosi' un tratto
// nuovo compare comunque senza rilascio.
function _speechifyTraitsLabel(v){
  const tratti=(v&&Array.isArray(v.traits))?v.traits:[];
  const maschile=!!(v&&v.gender==='Male');
  return tratti.map(k=>{
    const chiave='trait_'+String(k).replace(/-/g,'_');
    const base=_tOr(chiave,String(k));
    return maschile?_tOr(chiave+'_m',base):base;
  }).join(', ');
}

function _populateSpeechifyAccents(){
  _speechifyAccentSel=_fillPremiumAccents(_speechifyVoicesForLang(),_speechifyAccentSel,
                                          v=>{_speechifyAccentSel=v;});
}

function _populateVoxcpmAccents(){
  _voxcpmAccentSel=_fillPremiumAccents(_voxcpmVoicesForLang(),_voxcpmAccentSel,
                                       v=>{_voxcpmAccentSel=v;});
}

// Etichetta leggibile di un carattere, in tre gradini (§5.2).
//   1. il dizionario delle traduzioni, se conosce la chiave;
//   2. il `role` che il catalogo si porta dietro — non tradotto, ma
//      descrittivo e sempre presente;
//   3. la chiave tecnica.
// Il terzo gradino non e' un ripiego elegante: e' cio' che permette a un
// carattere generato dopo l'ultimo rilascio di comparire lo stesso (D10).
function _voxcpmPersonaLabel(chiave,voce){
  if(!chiave)return '';
  const k='persona_'+String(chiave).replace(/-/g,'_');
  const tradotta=t(k);
  if(tradotta&&tradotta!==k)return tradotta;
  if(voce&&voce.persona_role)return voce.persona_role;
  return chiave;
}

// Etichetta di un locale ('it-IT' -> 'italiano (Italia)'). Anche qui tre
// gradini: la chiave accent_* se esiste gia' per un altro motore, poi
// Intl.DisplayNames — che il browser localizza nella lingua dell'interfaccia
// e che copre i locali di domani senza righe nuove (D10) — e infine il
// codice grezzo, che e' brutto ma non e' mai sbagliato.
let _voxcpmDnCache=null,_voxcpmDnCacheLang=null; // un Intl.DisplayNames per lingua UI, non uno per chiamata
function _voxcpmLocaleLabel(loc){
  if(!loc)return '';
  const k='accent_'+String(loc).toLowerCase().replace(/-/g,'_');
  const tradotta=t(k);
  if(tradotta&&tradotta!==k)return tradotta;
  try{
    const lang=cl||'en';
    if(_voxcpmDnCacheLang!==lang){_voxcpmDnCache=new Intl.DisplayNames([lang],{type:'language'});_voxcpmDnCacheLang=lang;}
    const nome=_voxcpmDnCache.of(loc);
    if(nome&&nome!==loc)return nome;
  }catch(e){/* Intl assente o locale non riconosciuto: si scende. */}
  return loc;
}

// Record di catalogo della voce VoxCPM selezionata, o null.
function _voxcpmSelectedVoice(){
  const sel=document.getElementById('vvPremium');
  const id=sel?sel.value:'';
  if(!_isCatalogVoiceId(id))return null;
  for(const v of _voxcpmVoicesForLang())if(v.id===id)return v;
  // Voci personali (campionate): stessa forma delle voci di catalogo, nella
  // forma del modello selezionato.
  const mie=_mieCatalogo('');
  for(const v of mie)if(v.id===id)return v;
  return null;
}

// Carica l'ascolto della voce nei player. Se la voce ha le clip
// dimostrative (§17) si mostrano quelle — la frase comune e, quando c'e',
// la frase nelle corde della voce: sono generate come sara' generato il
// libro, e sono l'ascolto su cui l'utente sceglie. Senza clip si ripiega
// sul campione di riferimento. I .wav non si scaricano finche' l'utente
// non preme play (preload="none" nel markup).
function _loadVoxcpmSample(){
  _wireVoxcpmListen();
  const demoBlock=document.getElementById('voxcpmDemoBlock');
  const sampleBlock=document.getElementById('voxcpmSampleBlock');
  const sample=document.getElementById('voxcpmSample');
  const comune=document.getElementById('voxcpmDemoCommon');
  const adatta=document.getElementById('voxcpmDemoStyled');
  const adattaBtn=document.getElementById('voxcpmDemoStyledBtn');
  const v=_voxcpmSelectedVoice();
  const demos=(v&&Array.isArray(v.demos))?v.demos:[];
  const clipComune=demos.find(d=>d.common)||demos[0]||null;
  const clipAdatta=demos.find(d=>!d.common)||null;
  // La sorgente vera si assegna solo al primo play (_wireVoxcpmListen): con
  // src impostato e load() Chrome scarica la clip intera anche con
  // preload="none", e le demo pesano ~1 MB l'una a ogni apertura della home.
  const set=(audio,url)=>{
    if(!audio)return;
    audio.pause();
    if(url){audio.dataset.src=url;}else{delete audio.dataset.src;}
    audio.removeAttribute('src');
    audio.load();
  };
  if(clipComune){
    set(comune,clipComune.url);
    set(adatta,clipAdatta?clipAdatta.url:null);
    if(adattaBtn)adattaBtn.hidden=!clipAdatta;
    set(sample,null);
    if(demoBlock)demoBlock.hidden=false;
    if(sampleBlock)sampleBlock.hidden=true;
  }else{
    set(sample,(v&&v.sample_url)?v.sample_url:null);
    set(comune,null);set(adatta,null);
    if(demoBlock)demoBlock.hidden=true;
    if(sampleBlock)sampleBlock.hidden=false;
  }
  _applyVoxcpmListenParams();
  _syncVoxcpmClipIcons();
}

// Le tre clip del box: bottone e player restano appaiati in una lista sola,
// perche' l'icona del bottone dice lo stato del suo player e le due cose non
// possono scollarsi.
const _VOXCPM_CLIPS=[['voxcpmDemoCommonBtn','voxcpmDemoCommon'],
                     ['voxcpmDemoStyledBtn','voxcpmDemoStyled'],
                     ['voxcpmSampleBtn','voxcpmSample']];
const _VOXCPM_AUDIO_IDS=_VOXCPM_CLIPS.map(c=>c[1]);

// Riporta ogni icona allo stato vero del suo player.
//
// Non basta ascoltare gli eventi del player: cambiando voce si fa pause() e
// subito dopo si cambia la sorgente, e il caricamento della nuova svuota la
// coda degli eventi del player — l'evento 'pause' appena accodato sparisce
// prima di essere consegnato. Senza questa risincronizzazione i bottoni
// restano con l'icona di pausa su clip che non suonano piu'.
function _syncVoxcpmClipIcons(){
  for(const [btnId,audioId] of _VOXCPM_CLIPS){
    const btn=document.getElementById(btnId);
    const audio=document.getElementById(audioId);
    if(!btn||!audio)continue;
    const playing=!audio.paused&&!audio.ended;
    const ico=btn.querySelector('.voxcpm-clip-ico');
    if(ico)ico.textContent=playing?'\u23F8':'\u25B6';
    btn.dataset.playing=playing?'1':'';
  }
}

// I tre player del box condividono i controlli (§17.4): un solo volume e la
// velocita' del libro applicata come playbackRate. Per le clip la mappatura
// e' esatta, non un'approssimazione: il libro viene consegnato con un
// atempo di 1+pct/100 sul PCM (apply_rate in voxcpm_tts.py) e le clip sono
// generate alla stessa velocita' di base del libro, quindi lo slider e'
// l'unica differenza fra clip e lettura. Sul campione di riferimento —
// registrato, non generato — resta un'anteprima onesta dell'effetto.
// Le voci campionate fanno eccezione: le clip escono al passo nativo del
// worker, mentre il libro prende anche la velocita' impostata dal
// proprietario (voice_clone.speed), che va moltiplicata qui. Il modello batch
// fa lo stesso: clip al passo della voce, libro con atempo 1+pct/100
// (pocket_tts.synthesize).
function _voxcpmListenRate(){
  const vr=document.getElementById('vr');
  const pct=parseFloat(String((vr&&vr.value)||'+0%').replace('%','').replace('+',''))||0;
  const v=_voxcpmSelectedVoice();
  const base=(v&&v.mine&&Number(v.speed)>0)?Number(v.speed):1;
  return base*(1+pct/100);
}
function _applyVoxcpmListenParams(){
  const vol=document.getElementById('voxcpmVolume');
  const volume=vol?Math.max(0,Math.min(1,(parseInt(vol.value,10)||0)/100)):1;
  const rate=_voxcpmListenRate();
  for(const id of _VOXCPM_AUDIO_IDS){
    const a=document.getElementById(id);
    if(!a)continue;
    a.volume=volume;
    try{a.playbackRate=rate;}catch(e){/* rate fuori dai limiti del browser */}
  }
}
let _voxcpmListenWired=false;
function _wireVoxcpmListen(){
  if(_voxcpmListenWired)return;
  _voxcpmListenWired=true;
  for(const [btnId,audioId] of _VOXCPM_CLIPS){
    const btn=document.getElementById(btnId);
    const audio=document.getElementById(audioId);
    if(!btn||!audio)continue;
    btn.addEventListener('click',()=>{
      const url=audio.dataset.src;
      if(!url)return;
      if(audio.paused){
        if(audio.getAttribute('src')!==url)audio.src=url;
        // Un ascolto alla volta: gli altri player si fermano.
        for(const id of _VOXCPM_AUDIO_IDS){
          const altro=document.getElementById(id);
          if(altro&&altro!==audio)altro.pause();
        }
        _applyVoxcpmListenParams();
        audio.play().catch(()=>{/* autoplay negato o file assente */});
      }else{
        audio.pause();
      }
    });
    for(const ev of ['play','pause','ended'])audio.addEventListener(ev,_syncVoxcpmClipIcons);
  }
  const vol=document.getElementById('voxcpmVolume');
  if(vol)vol.addEventListener('input',_applyVoxcpmListenParams);
  // La velocita' agisce in diretta anche a clip in riproduzione: si sente
  // subito l'effetto della scelta, che e' il motivo per cui lo slider sta
  // prima del box.
  const slider=document.getElementById('speedSlider');
  if(slider)slider.addEventListener('input',_applyVoxcpmListenParams);
}

// Ferma il campione VoxCPM quando la riga che lo contiene sparisce: cambio
// modello (VoxCPM -> Gemini/Simba) o cambio tab (Premium -> Standard). Senza
// questo l'audio continua a suonare dietro una riga hidden — il player e'
// invisibile ma non muto. pause()+removeAttribute('src')+load() per non
// lasciare nemmeno il buffer scaricato appeso al player.
function _pauseVoxcpmSample(){
  for(const id of ['voxcpmSample','voxcpmDemoCommon','voxcpmDemoStyled']){
    const audio=document.getElementById(id);
    if(!audio)continue;
    audio.pause();
    audio.removeAttribute('src');
    audio.load();
  }
  _syncVoxcpmClipIcons();
}

function updVoicesPremium(){
  const vmEl=document.getElementById('vmPremium');
  const sel=document.getElementById('vvPremium');
  if(!sel)return;
  // --- Ramo VoxCPM2: voci filtrate per lingua e locale (ACCENTO). Qui i
  // menu' non compongono una richiesta al motore: sono filtri su un
  // catalogo (§5.1). Il carattere non e' un filtro: e' scritto accanto al
  // nome di ogni voce, dove distingue senza confondere.
  if(_isVoxcpmModelSelected()){
    const loc=_voxcpmAccentSel;
    const lista=_voxcpmVoicesForLang().filter(v=>!loc||v.locale===loc);
    let prevVoice=_sameCatalogVoice(_voxcpmVoiceSel||sel.value);
    sel.innerHTML='';
    // Le voci personali del dispositivo con lingua e accento coincidenti
    // stanno in un gruppo in testa (spec §3.8). Se ce n'e' una sola ed e' la
    // prima popolazione dopo la creazione, e' preselezionata. Il modello
    // batch le offre solo se il suo motore le legge (vociMie, _pocket.clones).
    const mie=_mieCatalogo(loc);
    if(mie.length){
      const gm=document.createElement('optgroup');
      gm.label=t('vc_group_mine');
      for(const v of mie){
        const o=document.createElement('option');
        o.value=v.id;
        // Il nome dato alla voce al campionamento, se c'e', al posto
        // dell'etichetta generica: con piu' voci proprie e' l'unico modo di
        // distinguerle.
        o.textContent=(v.name||(v.owner?t('vc_voice_own'):t('vc_voice_shared')))+' · '+_voxcpmLocaleLabel(v.locale);
        gm.appendChild(o);
      }
      sel.appendChild(gm);
    }
    // La voce appena creata arriva nella forma fast: va cercata in quella
    // del modello scelto (batch, studio).
    const nuova=window._vcJustCreated?_sameCatalogVoice(window._vcJustCreated):null;
    if(nuova&&mie.some(v=>v.id===nuova)){
      prevVoice=nuova;
    }
    window._vcJustCreated=null;
    let lg='';
    for(const v of lista){
      if(v.gender!==lg){
        const g=document.createElement('optgroup');
        g.label=v.gender==='Female'?'♀':(v.gender==='Male'?'♂':'•');
        sel.appendChild(g);lg=v.gender;
      }
      const o=document.createElement('option');
      o.value=v.id;
      // Nome, genere e carattere sulla stessa riga (§5.2): il carattere e'
      // l'informazione che distingue due voci dello stesso genere.
      o.textContent=(v.gender_icon?v.gender_icon+' ':'')+(v.name||v.id.split('/').pop())
                    +' · '+_voxcpmPersonaLabel(v.persona,v);
      sel.lastElementChild.appendChild(o);
    }
    if(prevVoice&&Array.prototype.some.call(sel.options,o=>o.value===prevVoice))sel.value=prevVoice;
    _voxcpmVoiceSel=sel.value;
    _loadVoxcpmSample();
    sel.onchange=()=>{
      _hideCascadeNote();
      _voxcpmVoiceSel=sel.value;
      _loadVoxcpmSample();
      if(typeof _onPreviewParamsChanged==='function')_onPreviewParamsChanged();
    };
    if(typeof vcSyncButton==='function')vcSyncButton();
    return;
  }
  // --- Ramo Speechify Simba 3.5: voci della lingua del libro, filtrate per
  // accento (locale della voce) quando la lingua ne ha piu' d'uno ---
  if(_isSpeechifyModelSelected()){
    const loc=_speechifyAccentSel;
    const spx=_speechifyVoicesForLang().filter(v=>!loc||v.locale===loc);
    // Preserva la voce scelta dall'utente attraverso il rebuild: senza questo,
    // ogni ricostruzione (cambio tab/modello/re-analyze) azzera la selezione
    // alla prima voce del locale corrente. Fonte di verità = _speechifyVoiceSel.
    const prevVoice=_speechifyVoiceSel||sel.value;
    sel.innerHTML='';
    let lg='';
    for(const v of spx){
      if(v.gender!==lg){const g=document.createElement('optgroup');g.label=v.gender==='Female'?'♀':'♂';sel.appendChild(g);lg=v.gender;}
      const o=document.createElement('option');o.value=v.id;
      // Stile e timbro accanto al nome, come il carattere delle voci VoxCPM:
      // e' cio' che distingue due voci dello stesso genere.
      const tratti=_speechifyTraitsLabel(v);
      o.textContent=(v.gender_icon?v.gender_icon+' ':'')+(v.name||v.id.split(':').pop())
                    +(tratti?' · '+tratti:'');
      sel.lastElementChild.appendChild(o);
    }
    // Ripristina la voce se ancora presente nel locale corrente; altrimenti resta
    // la prima (comportamento corretto quando l'utente cambia accento).
    if(prevVoice&&Array.prototype.some.call(sel.options,o=>o.value===prevVoice))sel.value=prevVoice;
    _speechifyVoiceSel=sel.value;
    sel.onchange=()=>{_hideCascadeNote();_speechifyVoiceSel=sel.value;if(typeof _onPreviewParamsChanged==='function')_onPreviewParamsChanged();};
    return;
  }
  // --- Ramo Gemini (esistente) ---
  const lang=bookLangState.code||'it';
  const modelKey=(vmEl&&vmEl.value)||'flash31';
  // Come nei rami VoxCPM e Simba: la scelta dell'utente vive fuori dal DOM,
  // perche' il DOM qui sotto viene svuotato e ricostruito. Senza questa
  // memoria il browser risceglie la prima <option> e la voce pagata cambia
  // senza che nessuno lo dica (B1). Va LETTA PRIMA dello svuotamento: dopo,
  // il ripiego su sel.value leggerebbe un select gia' vuoto.
  const prevVoice=_geminiVoiceSel||sel.value;
  sel.innerHTML='';
  // Costruisce la lista voci Premium da voices[lang].voices filtrando per engine=gemini
  // e per modelKey (encoded nell'id come "gemini:<modelKey>:<voiceName>").
  const langData=voices[lang];
  const all=langData&&Array.isArray(langData.voices)?langData.voices:[];
  const prefix='gemini:'+modelKey+':';
  // Filtra per modello selezionato e lingua (voci Gemini sono multilingue).
  const premiumVoices=all.filter(v=>{
    if(!v||!v.id)return false;
    if(!v.id.startsWith(prefix))return false;
    if(v.lang&&v.lang!==lang&&v.lang!=='multi')return false;
    return true;
  });
  // Raggruppa per gender con <optgroup label="♀|♂">, replicando il pattern
  // del combo Edge (updVoices). Il backend ordina già Female prima di Male.
  let lg='';
  for(const v of premiumVoices){
    if(v.gender!==lg){
      const g=document.createElement('optgroup');
      g.label=v.gender==='Female'?'♀':(v.gender==='Male'?'♂':'•');
      sel.appendChild(g);
      lg=v.gender;
    }
    const opt=document.createElement('option');
    opt.value=v.id;
    opt.textContent=(v.gender_icon?v.gender_icon+' ':'')+(v.name||v.label||v.id.split(':').pop());
    const target=sel.lastElementChild&&sel.lastElementChild.tagName==='OPTGROUP'?sel.lastElementChild:sel;
    target.appendChild(opt);
  }
  // Ripristina la voce se e' ancora fra quelle del modello corrente; altrimenti
  // resta la prima (giusto: quella voce, con questo modello, non esiste).
  if(prevVoice&&Array.prototype.some.call(sel.options,o=>o.value===prevVoice))sel.value=prevVoice;
  _geminiVoiceSel=sel.value;
  sel.onchange=()=>{_hideCascadeNote();_geminiVoiceSel=sel.value;_updateAccentDropdown();_onPreviewParamsChanged();};
  // Dropdown accento: dipende da lingua + voce premium correnti.
  if(typeof _updateAccentDropdown==='function')_updateAccentDropdown();
  // Rate hint viene popolato dalla stima del backend (renderEstimate); qui niente fallback statico.
}

function updateModelRateHint(data){
  // Rate per-minute derivato dall'ultima stima del backend, così rate x minuti = totale.
  // data: payload di /api/combined_estimate (può essere null se non ancora disponibile).
  const hint=document.getElementById('modelRateHint');
  if(!hint)return;
  if(!data||!data.gemini_breakdown){hint.textContent='';return;}
  const mins=Number(data.gemini_breakdown.audio_minutes||0);
  const eur=Number(data.gemini_eur||0);
  if(!(mins>0)||!(eur>0)){hint.textContent='';return;}
  const ratePerMin=eur/mins;
  const tmpl=(window.t&&t('model_rate_per_min'))||'~€{r}/min audio (stima)';
  hint.textContent=tmpl.replace('{r}',ratePerMin.toFixed(4));
}

// ═══════════════ Premium hint (coachmark + badge) ═══════════════
// Stato persistente client-side: una sola chiave JSON in localStorage.
//   { shows:<int>, lastDay:"YYYY-MM-DD", discovered:<bool> }
// - coachmark: max _PREMIUM_HINT_MAX apparizioni totali, 1/giorno, mai dopo discovery.
// - badge: visibile finché !discovered e tab Premium disponibile.
const _PREMIUM_HINT_KEY='abm_premium_hint';
const _PREMIUM_HINT_MAX=3;

function _premiumHintLoad(){
  try{
    const raw=localStorage.getItem(_PREMIUM_HINT_KEY);
    if(!raw)return{shows:0,lastDay:'',discovered:false};
    const o=JSON.parse(raw);
    return{shows:(o.shows|0),lastDay:String(o.lastDay||''),discovered:!!o.discovered};
  }catch(e){return{shows:0,lastDay:'',discovered:false};}
}
function _premiumHintSave(s){
  try{localStorage.setItem(_PREMIUM_HINT_KEY,JSON.stringify(s));}catch(e){}
}
function _premiumHintToday(){
  const d=new Date();
  const m=String(d.getMonth()+1).padStart(2,'0');
  const day=String(d.getDate()).padStart(2,'0');
  return d.getFullYear()+'-'+m+'-'+day;
}
// La tab Premium è "utilizzabile" solo se visibile, non disabilitata e non in
// manutenzione. `disabled` è il secondo interruttore: applyBookLanguage() lo
// usa quando la lingua del libro non ha voci a pagamento. Senza controllarlo,
// badge e coachmark inviterebbero a una tab che non si apre.
function _premiumTabAvailable(){
  const btn=document.getElementById('tabPremiumBtn');
  return !!btn && !btn.hidden && !btn.disabled && !_premiumMaintenance;
}
function _showPremiumCoach(){
  const coach=document.getElementById('premiumCoach');
  return _coachOnPremiumTab(coach);
}
// Apre una bolla (.prem-coach) sotto la tab-bar con la freccia sulla parola
// "PREMIUM". Condiviso dal coachmark Premium e dal fumetto delle voci
// campionate: stanno nello stesso punto, ne compare uno alla volta. La bolla e'
// in flusso (non copre i controlli) e non si chiude da sola: a tempo farebbe
// risalire il pannello sotto il dito. La chiudono la X, il cambio di tab e il
// cambio di passo.
function _coachOnPremiumTab(coach){
  const btn=document.getElementById('tabPremiumBtn');
  if(!coach||!btn)return false;
  coach.hidden=false;
  // Punta la freccia al centro della parola "PREMIUM" nella tab (fallback: centro tab).
  try{
    const tn=btn.firstChild;
    const txt=(tn&&tn.textContent)||'';
    const i=txt.toUpperCase().indexOf('PREMIUM');
    const coachX=coach.getBoundingClientRect().left;
    let targetX;
    if(tn&&i>=0&&document.createRange){
      const rng=document.createRange();
      rng.setStart(tn,i); rng.setEnd(tn,i+7);
      const rr=rng.getBoundingClientRect();
      targetX=rr.left+rr.width/2;
    }else{
      const br=btn.getBoundingClientRect();
      targetX=br.left+br.width/2;
    }
    coach.style.setProperty('--arrow-left',(targetX-coachX-6)+'px'); // -6 = metà larghezza freccia
  }catch(e){}
  return true;
}
function _dismissPremiumHint(){
  const coach=document.getElementById('premiumCoach');
  if(coach)coach.hidden=true;
}
function _markPremiumDiscovered(){
  const st=_premiumHintLoad();
  if(!st.discovered){st.discovered=true;_premiumHintSave(st);}
  _dismissPremiumHint();
  const badge=document.getElementById('premiumTabBadge');
  if(badge)badge.hidden=true;
}
// Valuta e (se del caso) mostra badge + coachmark. Idempotente.
function maybeShowPremiumHint(){
  if(!_premiumTabAvailable())return;
  // Il fumetto delle voci campionate ha la precedenza: quando esce (o e' gia'
  // aperto) il coachmark Premium resta chiuso e non consuma un'apparizione.
  const vcPromo=_maybeShowVcPromo();
  if(wizardState && wizardState.audioTab==='premium')return;
  const st=_premiumHintLoad();
  if(st.discovered)return;
  // Badge: sempre quando non scoperto e tab disponibile.
  const badge=document.getElementById('premiumTabBadge');
  if(badge)badge.hidden=false;
  if(vcPromo)return;
  // Coachmark: gate cap totale + 1/giorno.
  if(st.shows>=_PREMIUM_HINT_MAX)return;
  if(st.lastDay===_premiumHintToday())return;
  if(!_showPremiumCoach())return;
  st.shows++; st.lastDay=_premiumHintToday(); _premiumHintSave(st);
}

// ═══════════════ Fumetto «Campiona la tua voce» ═══════════════
// Promuove le voci campionate: la prima volta allo step Audio, poi una volta
// ogni 7 giorni (data dell'ultima apparizione in localStorage, gestita da
// voice_clone.js). Solo se la funzione e' attiva per la lingua del libro, il
// modello VoxCPM e' fra quelli PREMIUM offerti e il dispositivo non ha ancora
// voci campionate. Click sul testo = tab Premium, modello VoxCPM, wizard.
function _vcPromoModelOffered(){
  const vm=document.getElementById('vmPremium');
  return !!vm&&Array.prototype.some.call(vm.options,o=>o.value==='voxcpm'&&!o.disabled);
}
function _maybeShowVcPromo(){
  const coach=document.getElementById('vcPromoCoach');
  if(!coach)return false;
  if(!coach.hidden)return true;
  if(typeof window.vcPromoEligible!=='function'||!window.vcPromoEligible())return false;
  if(!_vcPromoModelOffered())return false;
  _dismissPremiumHint();
  if(!_coachOnPremiumTab(coach))return false;
  if(typeof window.vcPromoShown==='function')window.vcPromoShown();
  return true;
}
function _dismissVcPromo(){
  const coach=document.getElementById('vcPromoCoach');
  if(coach)coach.hidden=true;
}
function _vcPromoGo(){
  _dismissVcPromo();
  if(wizardState.audioTab!=='premium'){
    switchAudioTab('premium');
    // Manutenzione o selezione troppo lunga: la tab non si e' aperta.
    if(wizardState.audioTab!=='premium')return;
  }
  const vm=document.getElementById('vmPremium');
  if(vm&&vm.value!=='voxcpm'&&_vcPromoModelOffered()){
    vm.value='voxcpm';
    vm.dispatchEvent(new Event('change'));
  }
  if(typeof window.vcOpen==='function')window.vcOpen();
}

function switchAudioTab(tab){
  const prev=wizardState.audioTab;
  // Guard Premium #1: kill-switch admin (manutenzione). Se le voci PREMIUM
  // sono temporaneamente disabilitate dall'admin, il tab resta visibile ma
  // cliccarlo NON cambia tab — mostra solo un popup di manutenzione. Cosi`
  // l'utente sa che la funzionalita` esiste e tornera`, invece di vedere
  // combo lingua/voce svuotate che fanno sembrare l'app rotta.
  if(tab==='premium'&&prev!=='premium'&&_premiumMaintenance){
    _showPremiumMaintenanceModal();
    return;
  }
  // Guard Premium #2: blocca lo switch se la selezione capitoli supera il cap
  // Gemini (`max_gemini_text_chars`, di norma 800k). Il warning va mostrato
  // SOLO al click sul tab Premium — non in `tryGoToAudioSettings()` dove
  // bloccherebbe l'utente che vuole solo usare voci Standard (cap 1.5M).
  if(tab==='premium'&&prev!=='premium'){
    const cap=(bookData&&bookData.max_gemini_text_chars)|0;
    if(cap>0){
      const chars=_computeSelectedChars();
      if(chars>cap){
        _dismissPremiumHint();
        _showSelTooLargeModal(chars,cap);
        return; // niente switch: il tab resta su Standard
      }
    }
  }
  wizardState.audioTab=tab;
  // Premium hint: qualsiasi switch riuscito chiude il coachmark; aprire la tab
  // Premium = "scoperta" → soppressione definitiva di coachmark e badge.
  _dismissPremiumHint();
  _dismissVcPromo();
  _dismissPreviewPromo();
  if(tab==='premium')_markPremiumDiscovered();
  document.querySelectorAll('.tab-bar .tab').forEach(t=>{
    const active=t.dataset.tab===tab;
    t.classList.toggle('active',active);
    t.setAttribute('aria-selected',active?'true':'false');
  });
  const tStd=document.getElementById('tabStandard');
  const tPrm=document.getElementById('tabPremium');
  if(tStd)tStd.hidden=(tab!=='standard');
  if(tPrm)tPrm.hidden=(tab!=='premium');
  // Il box stima costo è rilevante solo per il tab Premium (Standard è gratis).
  const cpBox=document.getElementById('costPreviewBox');
  if(cpBox)cpBox.hidden=(tab!=='premium');
  // Fallback class per browser senza :has(): tinge la border-bottom della tab-bar
  // del colore dorato quando Premium è attivo.
  document.querySelectorAll('.tab-bar').forEach(b=>{
    b.classList.toggle('tabbar-premium-active',tab==='premium');
  });
  // Mantieni la selezione voce in entrambi i tab: tornando al tab di origine,
  // l'anteprima eventualmente già generata (firma in _knownPreviewSigs) deve
  // restare disponibile. La voce "attiva" è risolta da getCurrentVoiceId() in
  // base al tab corrente, quindi non serve azzerare l'altro tab.
  if(tab==='premium'){
    // Sincronizza i controlli dipendenti dal modello (accento/emozione/stile)
    // all'ingresso nel tab: il modello può essere già impostato a Simba senza
    // che sia scattato un evento 'change', lasciando la riga accento nascosta.
    if(typeof _onPremiumModelChanged==='function')_onPremiumModelChanged();
    else updVoicesPremium();
  }
  if(prev!==tab){
    /* La nota della cascata parla SOLO del tab che l'utente aveva davanti
       (regola gia' applicata da _showCascadeNote con `dove`): tenerla in piedi
       dopo lo switch le fa nominare un controllo che non e' piu' sullo schermo
       — «Voce impostata su Isabella (IT)» letto dal pannello PREMIUM. Il
       feedback vale per l'azione appena fatta; cambiare tab e' un'azione
       nuova. Quando e' applyBookLanguage() a forzare il ritorno a Standard,
       la nota viene riscritta subito dopo, con i valori giusti. */
    _hideCascadeNote();
    // Pausa la riproduzione corrente e ricalibra il player sull'anteprima
    // del tab attivo: se la firma è in _knownPreviewSigs ricarica l'audio,
    // altrimenti nasconde il player ma NON cancella le firme note.
    const a=document.getElementById('previewAudioWiz');if(a)a.pause();
    // Uscendo dal tab Premium il campione VoxCPM smette di suonare: stessa
    // ragione dell'anteprima sopra, non deve restare vivo dietro un tab
    // nascosto (tabPremium.hidden=true).
    if(tab!=='premium'){
      if(typeof _pauseVoxcpmSample==='function')_pauseVoxcpmSample();
      // Il box d'ascolto vive fuori da #tabPremium — sta nella
      // .preview-cost-row, accanto alla stima costo, sotto lo slider della
      // velocita' che lo influenza: tabPremium.hidden non lo copre, va
      // nascosto qui. Al rientro ci pensa _onPremiumModelChanged.
      const vsRow=document.getElementById('voxcpmSampleRow');
      if(vsRow)vsRow.hidden=true;
    }
    if(typeof _onPreviewParamsChanged==='function')_onPreviewParamsChanged();
  }
  if(typeof requestCombinedEstimate==='function')requestCombinedEstimate();
  if(typeof vcSyncButton==='function')vcSyncButton();
}

// Helper: ritorna l'id della voce attualmente attiva, in base al tab selezionato.
function getCurrentVoiceId(){
  if(wizardState.audioTab==='premium'){
    const el=document.getElementById('vvPremium');
    return el?el.value:'';
  }
  const el=document.getElementById('vv');
  return el?el.value:'';
}
// La voce come va in una query string: la voce campionata perde il token,
// che e' un segreto e nella query finirebbe nei log di accesso (server e
// nginx). Il prefisso resta (`fish:mine`, `voxcpm:mine`, `voxcpm:batch:mine`)
// e basta ai GET che leggono la voce: tetto caratteri e servizio del buono.
function voiceForUrl(v){
  return String(v||'').replace(/:mine:[^:]+$/,':mine');
}

