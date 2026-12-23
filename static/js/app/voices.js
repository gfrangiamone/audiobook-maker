// ═══════════════════ VOICES ═══════════════════
async function loadVoices(){
  // Soft-load. Failures are not user-facing errors: the UI degrades to no
  // voice options but the page still renders. We must NOT log to
  // console.error because Googlebot's renderer reports those as critical
  // issues in Search Console (the /api/voices endpoint can return 499 when
  // the crawler aborts the connection before the response is ready).
  try{
    const r=await fetch('/api/voices',{headers:{'Accept':'application/json'}});
    if(!r.ok)return;
    const ct=(r.headers.get('content-type')||'').toLowerCase();
    if(ct.indexOf('application/json')===-1)return;
    const txt=await r.text();
    if(!txt)return;
    let data;
    try{ data=JSON.parse(txt); }
    catch(parseErr){return;}
    if(!data||typeof data!=='object')return;
    // Stato Premium (capability/admin_disabled) salvato in variabile dedicata
    // e rimosso dal dict, cosi` la cascata non lo tratta come una lingua.
    if(data._premium_status){
        _premiumStatus=data._premium_status;
        delete data._premium_status;
    }else{
        _premiumStatus=null;
    }
    // Attesa massima dell'anteprima per modello; lo studio (Fish S3) ne ha una sola.
    try{
      window._geminiPreviewTimeouts=Object.assign({},(data._gemini&&data._gemini.preview_timeout_ms)||{},
        (data._fish&&data._fish.preview_timeout_ms)?{s3pro:data._fish.preview_timeout_ms}:{});
    }catch(_){}
    // Disponibilita' traduzione libro: se il backend non ha un modello di
    // traduzione configurato (ABM_TRANSLATE_MODEL) la feature e' nascosta.
    if('_translate_available' in data){
        _translateAvailable=(data._translate_available!==false);
        delete data._translate_available;
    }else{
        _translateAvailable=true; // retrocompat: server senza il flag
    }
    voices=data;
    _applyPremiumAvailability();
    _applyTranslateAvailability();
    initBookLanguage();
  }catch(e){
    /* swallow: see comment above */
  }
}

// Mostra/nasconde il tab "Voci PREMIUM" in base allo stato Premium dal backend.
// Tre casi distinti:
//   1) Capability OK + voci presenti      → tab visibile, cliccabile normalmente
//   2) Capability OK ma admin_disabled    → tab visibile MA cliccare apre popup
//      di manutenzione (vedi switchAudioTab). Cosi` l'utente sa che la feature
//      esiste ed e' temporaneamente sospesa, invece di vedere combo vuote.
//   3) Capability KO (non configurata)    → tab nascosto (come prima)
// La flag globale `_premiumMaintenance` viene letta da switchAudioTab() per
// bloccare il passaggio al tab con un modal. `_premiumStatus` e` popolata da
// loadVoices() leggendo la meta `_premium_status` di /api/voices.
let _premiumMaintenance=false;
let _premiumStatus=null;
// Disponibilita' della feature "traduzione libro". Popolata da loadVoices()
// leggendo la meta `_translate_available` di /api/voices. Se false il bottone
// "Traduci" e' nascosto (il server non ha ABM_TRANSLATE_MODEL configurato).
let _translateAvailable=true;
function _applyTranslateAvailability(){
  const btn=document.getElementById('btnTranslate');
  if(btn)btn.hidden=!_translateAvailable;
}
function _applyPremiumAvailability(){
  let hasPremium=false;
  try{
    for(const k in voices){
      const list=(voices[k]&&voices[k].voices)||[];
      for(const v of list){
        // Anche Fast e batch: senza Gemini (canale spento) restano le loro voci.
        if(v&&typeof v.id==='string'&&(v.id.startsWith('gemini:')||v.id.startsWith('speechify:')||_isCatalogVoiceId(v.id))){hasPremium=true;break;}
      }
      if(hasPremium)break;
    }
  }catch(_e){}
  // Distinzione admin-disabled vs non-configured tramite meta `_premiumStatus`.
  const ps=_premiumStatus;
  const capOk=ps?!!ps.capability_ok:false;
  const adminDisabled=ps?!!ps.admin_disabled:false;
  _premiumMaintenance=(capOk&&adminDisabled);
  const showTab=hasPremium||_premiumMaintenance;
  const btn=document.getElementById('tabPremiumBtn');
  const panel=document.getElementById('tabPremium');
  if(btn)btn.hidden=!showTab;
  if(!showTab){
    if(panel)panel.hidden=true;
    if(wizardState&&wizardState.audioTab==='premium'&&typeof switchAudioTab==='function'){
      switchAudioTab('standard');
    }
  }else if(_premiumMaintenance&&wizardState&&wizardState.audioTab==='premium'){
    // Edge case: kill-switch attivato mentre il tab Premium era aperto.
    // Forza il ritorno a Standard cosi` l'utente non resta su un pannello
    // svuotato. Il prossimo click su Premium mostrera` il popup.
    if(panel)panel.hidden=true;
    if(typeof switchAudioTab==='function')switchAudioTab('standard');
  }
  // Premium hint: se la tab è diventata indisponibile (nessuna voce / manutenzione)
  // rimuovi badge e coachmark; se è disponibile e siamo nello step Audio, rivaluta.
  if(!_premiumTabAvailable()){
    _dismissPremiumHint();
    _dismissVcPromo();
    const _b=document.getElementById('premiumTabBadge');
    if(_b)_b.hidden=true;
  }else if(_wizStep===3 && wizMode==='audio'){
    maybeShowPremiumHint();
  }
}

// Modal dedicato per la manutenzione del tab Premium. Costruito on-demand via
// DOM API (no innerHTML) cosi` non collide con altri modali e si autodistrugge
// alla chiusura. Stesso wrapper .modal-overlay/.modal usato altrove per CSS.
function _showPremiumMaintenanceModal(){
  const msgKey='premium_maintenance_msg';
  const titleKey='premium_maintenance_title';
  const fallbackMsg='The [PREMIUM Voices] feature is under maintenance and will be re-enabled in the next few hours.';
  const fallbackTitle='Feature under maintenance';
  let msg=fallbackMsg, ttl=fallbackTitle;
  try{
    const m=(typeof t==='function')?t(msgKey):msgKey;
    if(m&&m!==msgKey)msg=m;
    const tt=(typeof t==='function')?t(titleKey):titleKey;
    if(tt&&tt!==titleKey)ttl=tt;
  }catch(_e){}
  let okLabel='OK';
  try{const ok=(typeof t==='function')?t('sel_too_large_ok'):null;if(ok&&ok!=='sel_too_large_ok')okLabel=ok;}catch(_e){}
  const prev=document.getElementById('premiumMaintModal');
  if(prev&&prev.parentNode)prev.parentNode.removeChild(prev);
  const overlay=document.createElement('div');
  overlay.className='modal-overlay open';
  overlay.id='premiumMaintModal';
  overlay.setAttribute('role','dialog');
  overlay.setAttribute('aria-modal','true');
  const modal=document.createElement('div');
  modal.className='modal';
  modal.style.maxWidth='460px';
  // Stesso layout di #selTooLargeModal: head (titolo + close), body (testo + button OK).
  const head=document.createElement('div');
  head.className='modal-head';
  const headSpan=document.createElement('span');
  headSpan.textContent=ttl;
  head.appendChild(headSpan);
  const closeBtn=document.createElement('button');
  closeBtn.className='modal-close';
  closeBtn.setAttribute('aria-label','Close');
  closeBtn.textContent='×';
  head.appendChild(closeBtn);
  const bodyDiv=document.createElement('div');
  bodyDiv.className='modal-body';
  const msgP=document.createElement('p');
  msgP.style.margin='0 0 18px';
  msgP.style.lineHeight='1.6';
  msgP.style.fontSize='.92rem';
  msgP.textContent=msg;
  bodyDiv.appendChild(msgP);
  const actions=document.createElement('div');
  actions.style.display='flex';
  actions.style.gap='10px';
  actions.style.flexWrap='wrap';
  actions.style.justifyContent='flex-end';
  const okBtn=document.createElement('button');
  okBtn.type='button';
  okBtn.className='btn btn-ok';
  okBtn.textContent=okLabel;
  actions.appendChild(okBtn);
  bodyDiv.appendChild(actions);
  modal.appendChild(head);
  modal.appendChild(bodyDiv);
  overlay.appendChild(modal);
  const close=()=>{if(overlay.parentNode)overlay.parentNode.removeChild(overlay);};
  okBtn.addEventListener('click',close);
  closeBtn.addEventListener('click',close);
  overlay.addEventListener('click',(e)=>{if(e.target===overlay)close();});
  document.body.appendChild(overlay);
}
/* Lingua del libro: non e' una scelta dell'utente, e' una proprieta' del
   libro. `source` dice da dove viene, e serve a decidere se avvisare prima
   di generare: 'metadata' e 'detected' arrivano dal server, 'assumed' e'
   il ripiego sul locale dell'interfaccia quando il server non l'ha trovata,
   'forced' e' la correzione manuale. */
let bookLangState={code:'',source:'unknown'};

/* La lingua che il LIBRO dichiara, quando e' accertata ('metadata' o
   'detected'). E' l'unico valore a cui #restoreLangBtn puo' riportare:
   se il libro non l'aveva e l'app ha tirato a indovinare, non c'e'
   niente a cui tornare e il bottone non compare. */
let _langDalLibro=null;

function _langLabel(code){
  if(L[cl]&&L[cl].langs&&L[cl].langs[code])return L[cl].langs[code];
  if(L['en']&&L['en'].langs&&L['en'].langs[code])return L['en'].langs[code];
  const d=voices&&voices[code];
  return (d&&d.name)||code;
}

/* Le chiavi `_*` di /api/voices sono metadati (_voxcpm, ...), non lingue:
   non devono mai finire scelte come ripiego. */
function _primaLinguaCatalogo(){
  const ks=Object.keys(voices||{});
  for(const k of ks){if(k.charAt(0)!=='_')return k;}
  return '';
}

/* Legge la lingua dalla risposta di analyze. Quando il server non l'ha
   trovata si ripiega sul locale dell'interfaccia — ma marcandolo, perche' e'
   la marcatura a far scattare l'avviso in _validateLanguage(). */
function initBookLanguage(){
  // Il server emette 'metadata' | 'detected' | 'forced' | 'unknown'; una
  // risposta vecchia rimasta in cache non emette il campo affatto. Tutto cio'
  // che non e' una di quelle TRE provenienze vale come lingua NON accertata.
  // 'forced' arriva dai job la cui lingua l'utente ha gia' deciso lui
  // (adozione di una traduzione): riproporgli il modale di conferma
  // significherebbe chiedergli di confermare la propria scelta.
  _langAssumedAck=false;  // conferma data a un altro libro: non vale qui
  const raw=(bookData&&bookData.language_source)||'unknown';
  const src=(raw==='metadata'||raw==='detected'||raw==='forced')?raw:'unknown';
  let code=((bookData&&bookData.language)||'').split('-')[0].toLowerCase();
  if(src==='unknown'||!code||!voices[code]){
    code=(voices&&voices[cl])?cl:_primaLinguaCatalogo();
    bookLangState={code:code,source:'assumed'};
    _langDalLibro=null;
  }else{
    bookLangState={code:code,source:src};
    // 'forced' arriva da una scelta gia' fatta dall'utente: non e' un
    // valore del libro a cui offrirgli di tornare.
    _langDalLibro=(src==='forced')?null:{code:code,source:src};
  }
  applyBookLanguage();
}

/* Ultima lingua che la nota ha annunciato. applyBookLanguage() gira anche
   quando l'utente cambia solo l'accento o quando applyI18n() ridisegna il
   pannello: senza questa memoria la nota direbbe «Lingua impostata su X»
   anche allora, cioe' annuncerebbe un cambio che non c'e' stato. */
let _linguaAnnunciata='';

/* Chiama la cascata e riversa il risultato nel DOM. Nessuna decisione qui:
   e' un renderer. */
function applyBookLanguage(){
  if(!bookLangState.code)return;
  const linguaCambiata=(_linguaAnnunciata!==bookLangState.code);
  _linguaAnnunciata=bookLangState.code;
  const vocePrimaPrem=document.getElementById('vvPremium')?.value||'';
  const esito=resolveAudioSelection({
    lang:bookLangState.code,
    catalog:voices,
    current:{
      tab:(wizardState&&wizardState.audioTab)||'standard',
      standardAccent:document.getElementById('stdAccent')?.value||'',
      standardVoice:document.getElementById('vv')?.value||'',
      model:document.getElementById('vmPremium')?.value||'',
      modelDefault:!_premiumModelPicked,
      batch:_batchVariant,
      premiumAccent:document.getElementById('geminiAccent')?.value||'',
      premiumVoice:vocePrimaPrem
    }
  });

  // Riga lingua del libro
  const nm=document.getElementById('bookLangName');
  if(nm)nm.textContent=_langLabel(bookLangState.code);
  const sr=document.getElementById('bookLangSrc');
  if(sr){
    sr.textContent=t('lang_src_'+bookLangState.source)||'';
    sr.classList.toggle('is-warn',bookLangState.source==='assumed');
  }
  /* Il ritorno alla lingua del libro esiste solo se il libro una lingua
     la dichiarava e se non e' gia' quella attiva. */
  const rb=document.getElementById('restoreLangBtn');
  if(rb){
    const daRipristinare=!!(_langDalLibro
                            &&_langDalLibro.code!==bookLangState.code);
    rb.hidden=!daRipristinare;
    const et=document.getElementById('restoreLangLabel');
    if(daRipristinare&&et){
      et.textContent=(t('restore_lang_btn')||'')
        .replace('{lang}',_langLabel(_langDalLibro.code));
    }
  }

  // Tab PREMIUM: spento con il motivo, se la lingua non ha voci a pagamento.
  //
  // «Niente voci a pagamento» ha TRE cause, e tre messaggi diversi:
  //   1. la lingua del libro non ne ha  -> questa funzione, #premiumOffRow;
  //   2. kill-switch admin acceso       -> _showPremiumMaintenanceModal(), che
  //      pretende un tab CLICCABILE (un <button disabled> non emette click);
  //   3. istanza senza premium configurato -> nessun tab sullo schermo
  //      (_applyPremiumAvailability() mette btn.hidden).
  // Qui si conosce solo la prima. Quando comandano la seconda o la terza la
  // cascata non tocca ne' `disabled` ne' l'avviso: darebbe alla lingua del
  // libro la colpa di un guasto che non e' suo, e nel caso 2 renderebbe il
  // popup di manutenzione irraggiungibile.
  const btn=document.getElementById('tabPremiumBtn');
  const gestitoAltrove=_premiumMaintenance||!!(btn&&btn.hidden);
  if(btn&&!gestitoAltrove)btn.disabled=!esito.premiumEnabled;
  const offRow=document.getElementById('premiumOffRow');
  const offMsg=document.getElementById('premiumOffMsg');
  if(offRow)offRow.hidden=esito.premiumEnabled||gestitoAltrove;
  if(offMsg&&!esito.premiumEnabled&&!gestitoAltrove){
    offMsg.textContent=(t('premium_no_lang')||'')
      .replace('{lang}',_langLabel(bookLangState.code));
  }
  if(!esito.premiumEnabled&&wizardState&&wizardState.audioTab==='premium'){
    switchAudioTab('standard');
  }

  // Tab Standard: accento (solo se >1) e voci
  const accRow=document.getElementById('stdAccentRow');
  const accSel=document.getElementById('stdAccent');
  if(accRow&&accSel){
    if(esito.standard.accents.length<2){
      accRow.hidden=true;accSel.innerHTML='';accSel.value='';
    }else{
      accSel.innerHTML='';
      for(const loc of esito.standard.accents){
        const o=document.createElement('option');
        // Non il codice grezzo: _voxcpmLocaleLabel() rende 'it-IT' come
        // «italiano (Italia)» e ripiega sul codice solo se non sa fare meglio.
        o.value=loc;o.textContent=_voxcpmLocaleLabel(loc);accSel.appendChild(o);
      }
      accSel.value=esito.standard.accent;
      accRow.hidden=false;
      accSel.onchange=()=>{applyBookLanguage();_onPreviewParamsChanged();};
    }
  }
  _renderStandardVoices(esito.standard);

  // Tab PREMIUM: modello (solo se >1), poi le righe dipendenti
  const vm=document.getElementById('vmPremium');
  if(vm&&esito.premiumEnabled){
    vm.innerHTML='';
    for(const m of esito.premium.models){
      const o=document.createElement('option');
      o.value=m;o.textContent=_modelLabel(m);vm.appendChild(o);
    }
    vm.value=esito.premium.model;
    _batchVariant=esito.premium.batch;
    const vmRow=vm.closest('.form-row');
    if(vmRow)vmRow.hidden=esito.premium.models.length<2;
    if(typeof _onPremiumModelChanged==='function')_onPremiumModelChanged();
    /* _onPremiumModelChanged() ricostruisce #vvPremium da zero. La voce che
       l'utente ha scelto la sa la cascata, che l'ha appena preservata: qui la
       si riversa nel select. Senza questo, applyI18n() — che gira anche in
       mezzo alla sequenza di generazione a pagamento — riporterebbe la
       selezione alla prima <option>, in silenzio. */
    const vp=document.getElementById('vvPremium');
    const vocePrem=esito.premium.voice;
    if(vp&&vocePrem&&Array.prototype.some.call(vp.options,o=>o.value===vocePrem)){
      vp.value=vocePrem;
      _allineaMemoriaVocePremium(vocePrem);
    }
    /* La cascata sceglie la voce premium senza conoscere l'accento premium
       (CONFINE in testa ad audio_cascade.js): per un libro inglese prende la
       prima voce del catalogo, en-IN, mentre il rebuild filtra su en-US e il
       select resta su un'altra voce. La nota deve nominare la voce che
       l'utente ha davanti, non quella calcolata e scartata: si riscrive il
       cambiamento a partire dal valore reale del select. */
    const voceVista=vp?vp.value:'';
    if(vp&&voceVista!==vocePrem){
      esito.changes=esito.changes.filter(c=>!(c.what==='voice'&&c.dove==='premium'));
      if(vocePrimaPrem&&voceVista&&voceVista!==vocePrimaPrem){
        esito.changes.push({what:'voice',from:vocePrimaPrem,to:voceVista,
                            reason:'voice_unavailable_in_accent',dove:'premium'});
      }
    }
  }

  _showCascadeNote(esito,linguaCambiata);
  if(typeof requestCombinedEstimate==='function')requestCombinedEstimate();
}

/* Ripiego RAGGIUNGIBILE per una chiave i18n. `t(k)||ripiego` non funziona:
   t() non ritorna mai un valore falsy — quando la chiave non esiste in
   nessun locale ritorna la CHIAVE, che e' vera. Il segnale e' proprio quello.
   Stessa forma gia' usata da _showPremiumMaintenanceModal(). */
function _tOr(k,ripiego){
  let v=k;
  try{v=(typeof t==='function')?t(k):k;}catch(_e){}
  return (v&&v!==k)?v:ripiego;
}

/* Etichette dei modelli. Nessun nome di fornitore: sono etichette di
   prodotto, non di motore. I ripieghi sono in inglese, come ogni stringa che
   l'i18n non copre: se scattano, scattano per tutti. */
function _modelLabel(m){
  if(m==='voxcpm')return _tOr('lbl_model_voxcpm','ABM TTS');
  if(m==='s3pro')return _tOr('lbl_model_s3pro','ABM TTS (studio) [PREMIUM+]');
  if(m==='flash31')return _tOr('lbl_model_flash31','Gemini 3.1 TTS');
  if(m==='flash38')return _tOr('lbl_model_flash38','Gemini 3.8 TTS [PREMIUM+]');
  if(m==='simba-3.5')return _tOr('lbl_model_simba','Speechify.AI Simba 3.5');
  return m;
}

/* Voci del tab Standard, raggruppate per genere come prima. L'elenco arriva
   gia' filtrato dalla cascata: qui dentro non si riconosce piu' nessun
   motore, ne' per campo `engine` ne' per prefisso di id. */
function _renderStandardVoices(std){
  const sel=document.getElementById('vv');
  if(!sel)return;
  sel.innerHTML='';
  let lg='';
  for(const v of std.voices){
    if(v.gender!==lg){
      const g=document.createElement('optgroup');
      g.label=v.gender==='Female'?'♀':'♂';
      sel.appendChild(g);lg=v.gender;
    }
    const o=document.createElement('option');
    o.value=v.id;o.textContent=v.gender_icon+' '+v.name+' ('+v.locale+')';
    sel.lastElementChild.appendChild(o);
  }
  sel.value=std.voice;
  sel.onchange=()=>{_hideCascadeNote();_onPreviewParamsChanged();};
}

/* Il nome che l'utente legge nella tendina, a partire dall'id che la
   cascata ha scelto. Si guarda prima nella lista del tab da cui viene il
   cambiamento; l'id, se non si trova, e' un ripiego onesto e visibile. */
function _nomeVoce(esito,c){
  const prem=(esito&&esito.premium&&esito.premium.voices)||[];
  const std=(esito&&esito.standard&&esito.standard.voices)||[];
  const liste=c.dove==='premium'?[prem,std]:[std,prem];
  for(const lista of liste){
    for(const v of lista){if(v&&v.id===c.to)return v.name||v.id;}
  }
  return c.to;
}

/* La nota di cosa e' cambiato. L'elenco arriva dalla cascata: non si
   ricostruisce con confronti sparsi.

   Due regole, oltre a quella sulla lingua:
   - la nota parla SOLO del tab che l'utente ha davanti. Ogni cambiamento
     porta `dove` ('standard' | 'premium' | '' = entrambi): annunciare il
     reset della voce Standard a chi guarda il tab PREMIUM significa parlargli
     di un controllo che non e' sullo schermo;
   - ogni frase DICE IL VALORE nuovo, non che c'e' stato un ripristino.
     «Riportato al valore predefinito» descrive il codice: chi legge vuole
     sapere quale voce ha adesso, e le frasi cosi' scritte non si ripetono
     fra loro perche' ognuna nomina una cosa diversa. */
/* Chiude la nota. La nota racconta cosa ha cambiato LA CASCATA nell'ultimo
   giro: appena l'utente mette mano lui a uno di quei controlli — sceglie la
   voce, cambia modello, passa all'altro tab — quel racconto non descrive piu'
   cio' che ha davanti, e resterebbe li' a nominare una voce che non e' piu'
   quella selezionata. */
function _hideCascadeNote(){
  const box=document.getElementById('cascadeNote');
  if(box){box.hidden=true;box.textContent='';}
}

function _showCascadeNote(esito,linguaCambiata){
  const box=document.getElementById('cascadeNote');
  if(!box)return;
  const changes=(esito&&esito.changes)||[];
  if(!changes.length){box.hidden=true;box.textContent='';return;}
  const tabVisto=(wizardState&&wizardState.audioTab)||'standard';
  const qui=c=>!c.dove||c.dove===tabVisto;
  const pezzi=[];
  /* «Lingua impostata su X» solo quando la lingua e' davvero cambiata: la
     cascata gira anche al cambio d'accento, e li' quella frase sarebbe
     falsa. */
  if(linguaCambiata){
    pezzi.push((t('note_lang_set')||'').replace('{lang}',_langLabel(bookLangState.code)));
  }
  /* Il tab e' cambiato sotto i piedi: si dice prima di parlare dei
     controlli che stanno dentro. */
  if(changes.some(c=>c.what==='tab'))pezzi.push(t('note_tab_std'));
  /* Una tendina con una sola opzione non e' sullo schermo:
     applyBookLanguage() ne nasconde la riga, in entrambi i casi qui
     sotto. Annunciarne il valore parlerebbe di un controllo che
     l'utente non ha davanti, e di una scelta che non e' stata una
     scelta: in islandese l'accento e' uno solo, «Accento impostato su
     islandese (Islanda)» non dice niente a nessuno. */
  const modelli=(esito&&esito.premium&&esito.premium.models)||[];
  const accenti=(esito&&esito.standard&&esito.standard.accents)||[];
  /* Senza voci premium il modello nuovo e' la stringa vuota: annunciare
     «modello impostato su niente» sarebbe peggio del silenzio. */
  const cModello=changes.find(c=>c.what==='model'&&c.to);
  if(cModello&&modelli.length>1){
    pezzi.push((t('note_model_set')||'').replace('{model}',_modelLabel(cModello.to)));
  }
  const cVoce=changes.find(c=>c.what==='voice'&&qui(c));
  if(cVoce){
    pezzi.push((t('note_voice_set')||'').replace('{voice}',_nomeVoce(esito,cVoce)));
  }
  const cAccento=changes.find(c=>c.what==='accent'&&qui(c));
  if(cAccento&&accenti.length>1){
    pezzi.push((t('note_accent_set')||'')
      .replace('{accent}',_voxcpmLocaleLabel(cAccento.to)));
  }
  /* Cambiamenti tutti nell'altro tab: niente da dire, e un riquadro vuoto
     sarebbe peggio del silenzio. */
  if(!pezzi.length){box.hidden=true;box.textContent='';return;}
  box.textContent=pezzi.join(' ');
  box.hidden=false;
}

/* Elenco: l'unione di tutte le lingue dei modelli disponibili. Il motore
   gratuito le copre tutte, quindi sono tutte quelle del catalogo. Accanto a
   ciascuna si dice se ha voci a pagamento, cosi' la scelta e' informata
   prima di farla invece che scoperta dopo. */
function openForceLangModal(){
  const sel=document.getElementById('forceLangSelect');
  if(!sel)return;
  sel.innerHTML='';
  const righe=Object.keys(voices)
    .filter(c=>!c.startsWith('_'))
    .map(c=>({code:c,name:_langLabel(c),
              premium:resolveAudioSelection({lang:c,catalog:voices,current:{}}).premiumEnabled}))
    .sort((a,b)=>a.name.localeCompare(b.name,cl));
  for(const r of righe){
    const o=document.createElement('option');
    o.value=r.code;
    o.textContent=r.name+(r.premium?' — '+(t('force_lang_premium_yes')||''):'');
    sel.appendChild(o);
  }
  sel.value=bookLangState.code;
  applyI18n();
  document.getElementById('forceLangModal').classList.add('open');
}

function closeForceLangModal(){
  document.getElementById('forceLangModal').classList.remove('open');
}

function confirmForceLang(){
  const sel=document.getElementById('forceLangSelect');
  const scelta=sel&&sel.value;
  closeForceLangModal();
  if(!scelta||scelta===bookLangState.code)return;
  // L'utente ha dichiarato lui la lingua: da qui in poi e' affidabile, e
  // l'avviso prima della generazione non ha piu' ragione di scattare.
  bookLangState={code:scelta,source:'forced'};
  _rememberLastLang(scelta);
  applyBookLanguage();   // preserva il preservabile e scrive la nota
}

/* L'uscita dalla forzatura. Non annulla l'ultima scelta: riporta alla
   lingua che il libro dichiara, qualunque sia il giro di forzature fatto
   nel frattempo, e con essa la provenienza che aveva. */
function restoreBookLang(){
  if(!_langDalLibro||_langDalLibro.code===bookLangState.code)return;
  bookLangState={code:_langDalLibro.code,source:_langDalLibro.source};
  _rememberLastLang(_langDalLibro.code);
  applyBookLanguage();
}

function _isGeminiVoice(id){return id&&id.startsWith('gemini:')}
