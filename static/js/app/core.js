// La SPA e' divisa per area in static/js/app/*.js: script classici `defer`
// che condividono lo stesso ambito globale, nell'ordine di html_tail.html.
// Al caricamento si usano solo nomi gia' definiti (stesso file o precedenti);
// il resto parte da DOMContentLoaded, qui sotto in INIT.

// ═══════════════════ LANGUAGE DROPDOWN ═══════════════════
const LANG_FLAGS=Object.fromEntries(ABM_LANGS.map(i=>[i.code,i.flag]));   // registro i18n.LANG_INFO
function toggleLangDropdown(){
  const el=document.getElementById('langDropdown');
  const trigger=document.getElementById('langCurrent');
  if(!el)return;
  const opening=!el.classList.contains('open');
  el.classList.toggle('open');
  if(trigger)trigger.setAttribute('aria-expanded',opening?'true':'false');
  if(opening){
    // Focus first option on open
    const opts=el.querySelectorAll('.lang-option');
    if(opts.length){opts[0].tabIndex=0;opts[0].focus();}
  }
}
function closeLangDropdown(){
  const el=document.getElementById('langDropdown');
  const trigger=document.getElementById('langCurrent');
  const wasOpen=el&&el.classList.contains('open');
  if(el)el.classList.remove('open');
  if(trigger)trigger.setAttribute('aria-expanded','false');
  document.querySelectorAll('.lang-option').forEach(o=>o.tabIndex=-1);
  if(wasOpen&&trigger)trigger.focus();
}
function handleLangKey(e){
  const dropdown=document.getElementById('langDropdown');
  const isOpen=dropdown&&dropdown.classList.contains('open');
  if(e.key==='Enter'||e.key===' '||(e.key==='ArrowDown'&&!isOpen)){
    e.preventDefault();
    if(isOpen&&(e.key==='Enter'||e.key===' ')){
      closeLangDropdown();
    }else{
      toggleLangDropdown();
    }
  }else if(e.key==='Escape'&&isOpen){
    e.preventDefault();
    closeLangDropdown();
  }
}
function handleLangOptionKey(e,code){
  const dropdown=document.getElementById('langDropdown');
  const opts=dropdown?dropdown.querySelectorAll('.lang-option'):[];
  let idx=Array.from(opts).indexOf(document.activeElement);
  if(e.key==='Enter'||e.key===' '){
    e.preventDefault();
    selectLang(code);
  }else if(e.key==='ArrowDown'){
    e.preventDefault();
    idx=Math.min(idx+1,opts.length-1);
    opts.forEach(o=>o.tabIndex=-1);
    opts[idx].tabIndex=0;opts[idx].focus();
  }else if(e.key==='ArrowUp'){
    e.preventDefault();
    idx=Math.max(idx-1,0);
    opts.forEach(o=>o.tabIndex=-1);
    opts[idx].tabIndex=0;opts[idx].focus();
  }else if(e.key==='Escape'){
    e.preventDefault();
    closeLangDropdown();
  }
}
function selectLang(code){
  const codeEl=document.getElementById('langCode');
  const flagEl=document.getElementById('langFlag');
  if(codeEl)codeEl.textContent=code.toUpperCase();
  if(flagEl)flagEl.textContent=LANG_FLAGS[code]||'';
  document.querySelectorAll('.lang-option').forEach(opt=>{
    const sel=opt.dataset.lang===code;
    opt.classList.toggle('active',sel);
    opt.setAttribute('aria-selected',sel?'true':'false');
  });
  closeLangDropdown();
  setLang(code);
}

// Sync dropdown with current language on init
function syncLangDropdown(){
  const cur=cl||'en';
  const codeEl=document.getElementById('langCode');
  const flagEl=document.getElementById('langFlag');
  if(codeEl)codeEl.textContent=cur.toUpperCase();
  if(flagEl)flagEl.textContent=LANG_FLAGS[cur]||'';
  document.querySelectorAll('.lang-option').forEach(opt=>{
    const sel=opt.dataset.lang===cur;
    opt.classList.toggle('active',sel);
    opt.setAttribute('aria-selected',sel?'true':'false');
  });
}

// Close dropdown when clicking outside
document.addEventListener('click',function(e){if(!e.target.closest('.lang-switcher'))closeLangDropdown()});

// ── Focus trap for modals (auto via MutationObserver) ──
let _lastFocused=null;
const _modalTraps=new Map();
function _trapFocusIn(el){
  const focusable=el.querySelectorAll(
    'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
  );
  if(!focusable.length)return;
  const handler=function(e){
    if(e.key!=='Tab')return;
    const first=focusable[0], last=focusable[focusable.length-1];
    // Maiusc+Tab dal contenitore (tabindex=-1, fuori dalla lista) vale come dal primo
    if(e.shiftKey&&(document.activeElement===first||Array.prototype.indexOf.call(focusable,document.activeElement)<0)){e.preventDefault();last.focus();}
    else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus();}
  };
  el.addEventListener('keydown',handler);
  _modalTraps.set(el,handler);
}
function _releaseFocusTrap(el){
  const handler=_modalTraps.get(el);
  if(handler){el.removeEventListener('keydown',handler);_modalTraps.delete(el);}
}
function restoreFocus(){
  if(_lastFocused&&typeof _lastFocused.focus==='function'){
    try{_lastFocused.focus();}catch(e){}
  }
  _lastFocused=null;
}
// Auto-detect modal open/close via MutationObserver
(function(){
  const observer=new MutationObserver(function(mutations){
    for(const m of mutations){
      if(m.type==='attributes'&&m.attributeName==='class'){
        const el=m.target;
        if(!el.classList.contains('modal-overlay'))continue;
        if(el.classList.contains('open')){
          _lastFocused=document.activeElement;
          // Focus first focusable element after a tick (only if user hasn't already focused something inside)
          setTimeout(()=>{
            if(el.contains(document.activeElement))return;
            const focusable=el.querySelectorAll('button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])');
            if(focusable.length){focusable[0].focus();}
            _trapFocusIn(el);
          },80);
        }else{
          _releaseFocusTrap(el);
          restoreFocus();
        }
      }
    }
  });
  document.querySelectorAll('.modal-overlay').forEach(function(m){
    observer.observe(m,{attributes:true,attributeFilter:['class']});
  });
})();

// Keyboard shortcuts handler (inside DOMContentLoaded for safety)
function setupKeyboardShortcuts(){
  document.addEventListener('keydown',function(e){
    if(e.key==='Escape'){
      closeDonateModalX();
      closeAbmGuide();
      previewStop();
      const aboutModal=document.getElementById('aboutModal');
      if(aboutModal)aboutModal.classList.remove('open');
      if(typeof closeSupportModal==='function')closeSupportModal();
      if(typeof closeLoginModal==='function')closeLoginModal();
      closeLangDropdown();
      restoreFocus();
    }
  });
}

let cl='en';
function t(k, replacements){
  let s=(L[cl]||L.en)[k]||(L.en)[k]||k;
  if(replacements){
    for(let key in replacements){
      s=s.replace(new RegExp('{'+key+'}','g'), replacements[key]);
    }
  }
  return s;
}
// I messaggi di avanzamento nascono nel processo di generazione, che non sa in
// che lingua sta guardando chi legge: arrivano percio' in inglese canonico e si
// traducono qui. Questa mappa e' l'altra meta' delle costanti M4B_MSG_* di
// audio_utils.py — chi aggiunge un messaggio la' aggiunge una riga qui e la
// chiave in ogni i18n/ui/<lang>.json. Una stringa fuori mappa resta
// l'inglese che e' arrivato: ripiego voluto, meglio del vuoto.
const SERVER_MSG_KEYS={
  "Converting to M4B...":"converting_m4b",
  "M4B conversion — preparing…":"m4b_preparing",
  "M4B conversion — preparing metadata…":"m4b_preparing_meta",
  "M4B conversion — AAC encoding…":"m4b_encoding",
  "M4B conversion — AAC encoding (direct PCM→AAC)…":"m4b_encoding_pcm",
  "M4B conversion — final validation…":"m4b_validating",
  "M4B conversion complete":"m4b_done",
  "M4B conversion failed":"m4b_failed",
  "M4B conversion timed out":"m4b_timeout",
  "M4B conversion — invalid file":"m4b_invalid",
  "Starting optimization...":"opt_starting",
  "Finalizing optimization...":"opt_finalizing",
  "Generating optimized project archive...":"opt_archive_making",
  "Project archive created.":"opt_archive_done",
  "Project archive not available (non-critical).":"opt_archive_unavailable",
  "Optimization complete! Preparing audio generation...":"opt_done_preparing_audio",
  "Sending completion email...":"opt_email_sending",
  "Completion email sent.":"opt_email_sent",
  "Optimization complete (email error, retry manually).":"opt_done_email_error",
  "Optimization complete!":"opt_done",
  "Optimization cancelled":"opt_cancelled",
  "Queued for synthesis...":"book_queued"
};
// Il messaggio del capitolo in lavorazione porta dentro numeri e titolo,
// quindi non e' una stringa fissa da mappare. Il client lo riconosce da qui e
// lo ricompone dagli stessi campi del payload da cui il server lo ha costruito
// (OPT_MSG_CHAPTER in generation_engine.py).
const OPT_CHAPTER_RE=/^Optimizing chapter \d+\/\d+: /;
function tServerMsg(msg){
  if(!msg)return '';
  const k=SERVER_MSG_KEYS[msg];
  return k?(t(k)||msg):msg;
}
function applyI18n(){
  document.querySelectorAll('[data-t]').forEach(e=>{
    const k=e.getAttribute('data-t'), v=t(k);
    if(e.tagName==='OPTION') {
      e.textContent = v;
    } else {
      const tt = e.querySelector('.tooltip-trigger');
      if (tt) {
        // Cerca il nodo di testo che contiene il titolo (es. "Carica il file")
        // Di solito è il primo figlio se la struttura è <div>Title<span tooltip>...</div>
        let tn = Array.from(e.childNodes).find(n => n.nodeType === 3 && n.textContent.trim().length > 1);
        if (tn) tn.textContent = v;
        else e.insertBefore(document.createTextNode(v), tt);
      } else if (e.classList.contains('faq-answer') && /<[a-z][\s\S]*>/i.test(v)) {
        // Risposte FAQ con link (libri gratis, catalogo): HTML anche quando il
        // server le ha gia' pre-riempite, altrimenti il ramo "ha figli" sotto
        // scriveva i tag come testo nel primo nodo.
        e.innerHTML = v;
      } else {
        // Caso normale: se non ha figli HTML, usa textContent (veloce)
        if (e.children.length === 0) {
          e.textContent = v;
        } else {
          // Se ha figli (es. icone), cerca il nodo di testo da aggiornare
          let tn = Array.from(e.childNodes).find(n => n.nodeType === 3 && n.textContent.trim().length > 0);
          if (tn) tn.textContent = v;
          // Se non c'è un nodo di testo ma ci sono figli, aggiungiamo il testo alla fine (fallback)
          else e.appendChild(document.createTextNode(v));
        }
      }
    }
  });
  document.querySelectorAll('[data-t-ph]').forEach(e=>{
    const v=t(e.getAttribute('data-t-ph'));
    if(v) e.setAttribute('placeholder',v);
  });
  document.querySelectorAll('[data-t-title]').forEach(e=>{
    const k=e.getAttribute('data-t-title'), v=t(k);
    if(v) e.title=v;
  });
  // data-t-html: stringhe di UI che contengono markup inline (es. il nome
  // dell'app in grassetto). Valori interni al progetto, mai input utente.
  document.querySelectorAll('[data-t-html]').forEach(e=>{
    const v=t(e.getAttribute('data-t-html'));
    if(v) e.innerHTML=v;
  });
  document.documentElement.lang=cl;
  const btnExp=document.getElementById('btnExport');
  if(btnExp)btnExp.title=t('btn_export_abm_tip');
  const btnAbmInfo=document.getElementById('btnAbmInfo');
  if(btnAbmInfo)btnAbmInfo.title=t('btn_export_abm_tip');
  // Le opzioni del dropdown accento sono costruite dinamicamente (non data-t):
  // ri-popolale al cambio lingua UI cosi' le etichette si traducono.
  if(typeof _updateAccentDropdown==='function')_updateAccentDropdown();
  // Idem per l'account: bottone/menu/banner forzato sono scritti a mano (non
  // data-t) perche' portano l'email dell'utente. _acctRender() e' no-op se
  // #acctBtn non c'e' e ri-deriva tutte le stringhe nella lingua corrente.
  if(typeof _acctRender==='function')_acctRender();
  _panel5DescFill(); // le ore non stanno nel testo di data-t
  _renderParenState();
  updateShareLinks();
  if(Object.keys(voices).length>0)applyBookLanguage();
}
// Riepilogo in sola lettura delle scelte sulle parentesi, nel titolo del box
// chiuso: "( ) lette · [ ] escluse — cambia". Si apre il box solo per cambiare.
function _renderParenState(){
  const el=document.getElementById('advParenState');if(!el)return;
  const r=!!document.getElementById('readRoundParens')?.checked;
  const s=!!document.getElementById('readSquareBrackets')?.checked;
  el.textContent='';
  const st=document.createElement('span');
  st.textContent='( ) '+t(r?'adv_st_read':'adv_st_skip')+' · [ ] '+t(s?'adv_st_read':'adv_st_skip');
  const ed=document.createElement('span');ed.className='adv-st-edit';ed.textContent=t('adv_st_edit');
  el.append(st,ed);
}
// Cookie letto dalle pagine rese dal server (/account, /auth, /vc): l'area
// personale deve seguire la lingua scelta nell'app, non quella del browser.
function _setLangCookie(l){try{document.cookie='abm_lang='+l+';path=/;max-age=31536000;SameSite=Lax'+(location.protocol==='https:'?';Secure':'')}catch(e){}}
// La home incorpora solo la sua lingua e l'inglese: le altre stanno in
// /i18n/<lang>.js con l'impronta di I18N_V (templates/index_page.py) e si
// caricano alla prima scelta. L'URL si compone qui perche' nell'HTML Google
// lo troverebbe e lo scansionerebbe come pagina. Vince l'ultima lingua
// chiesta; se lo script non arriva resta quella attuale.
let _langWanted=null;
function _loadLang(l){
  const v=typeof I18N_V!=='undefined'&&I18N_V[l];if(!v)return;
  _langWanted=l;
  const s=document.createElement('script');s.src='/i18n/'+l+'.js?v='+v;
  s.onload=()=>{if(_langWanted===l&&L[l])setLang(l);};
  document.head.appendChild(s);
}
function setLang(l){
  if(!L[l]){_loadLang(l);return;}
  _langWanted=l;cl=l;
  // Sync URL with selected language (SEO: URL ↔ content coherence).
  // Prima di applySEO: il canonical si calcola dal pathname.
  var p='/'+l+'/';if(location.pathname!==p)history.replaceState(null,'',p);
  applyI18n();applySEO(l);_setLangCookie(l);try{localStorage.setItem('abm_l',l)}catch(e){}
  // Visible SEO block removed from template — language sync handled by UI only
  // Notify widgets that render i18n-aware content (feedback, news) so
  // they can re-render with the freshly selected UI language.
  try{window.dispatchEvent(new CustomEvent('abm:langchange',{detail:{lang:l}}));}catch(e){}
}
function detectLang(){
  // INIT_LANG è iniettato server-side: rispetta la lingua della URL (/it/, /en/, ecc.)
  if(typeof INIT_LANG!=='undefined'&&L[INIT_LANG])return INIT_LANG;
  try{const s=localStorage.getItem('abm_l');if(s&&L[s])return s}catch(e){}
  const n=(navigator.language||navigator.userLanguage||'en').toLowerCase().split('-')[0];
  return L[n]?n:'en';
}

// ═══════════════════ STATE ═══════════════════
/* Il modello PREMIUM nel selettore l'ha scelto l'utente (o un suo invito:
   scheda del catalogo, fumetto delle voci campionate)? Finche' e' falso e'
   il predefinito della cascata, che al cambio di lingua lo ricalcola
   invece di conservarlo. Si azzera a ogni libro nuovo. */
let _premiumModelPicked=false;
/* Variante economica (batch) di ABM TTS: stesse voci, consegna in coda. Non e'
   nella lista dei modelli: si attiva e si lascia dal link della card del
   costo. Fuori dal DOM perche' il selettore resta su 'voxcpm'. */
let _batchVariant=false;
let voices={},bookData=null,jobId=null,singleFile=true,generating=false,jobDone=false,hbInterval=null,_analyzedHbInterval=null,isTxtFile=false,emailRegistered=false;
let previewListened=false,_langWarnResolve=null,_langAssumedAck=false;
let aiOptEnabled=false,llmAvailable=false,optimizedChapters=[];
let wizMode='audio'; // 'audio' | 'translate'
let trPaymentToken=null,trEstimate=null,trEmailRegistered=false,trAutoOutName='';
let lastVoucherEmail='';
try{lastVoucherEmail=localStorage.getItem('abm_v_email')||''}catch(e){}
// Gate quota voci standard: true dopo che l'utente ha registrato l'email nel
// modale del limite mensile; viaggia come `quota_ack` su /api/generate e
// vale solo per il job corrente (azzerato con emailRegistered).
let _ttsQuotaAck=false;
// Avviso "il libro non e' nella lingua della voce" (409 language_mismatch):
// true dopo che l'utente ha confermato di voler procedere lo stesso. Viaggia
// come `confirm_language` su /api/generate e vale per il job corrente, cosi'
// una seconda generazione dello stesso libro non ripete la domanda.
let _langMismatchAck=false;

// ═══════════════════ THEME ═══════════════════
function detectTheme(){
  try{const s=localStorage.getItem('abm_th');if(s)return s}catch(e){}
  return window.matchMedia&&window.matchMedia('(prefers-color-scheme:dark)').matches?'dark':'light';
}
function applyTheme(th){
  if(th==='dark'){document.documentElement.setAttribute('data-theme','dark');document.getElementById('themeBtn').textContent='☀️'}
  else{document.documentElement.removeAttribute('data-theme');document.getElementById('themeBtn').textContent='🌙'}
  try{localStorage.setItem('abm_th',th)}catch(e){}
}
function toggleTheme(){
  const cur=document.documentElement.getAttribute('data-theme')==='dark'?'light':'dark';
  applyTheme(cur);
}

// ═══════════════════ INIT ═══════════════════
document.addEventListener('DOMContentLoaded',()=>{
  applyTheme(detectTheme());
  cl=detectLang();applyI18n();applySEO(cl);_setLangCookie(cl);
  syncLangDropdown();
  setupKeyboardShortcuts();
  // Global scroll guard: Chrome loses scroll position on focus when page CSS
  // creates complex overflow/position context. Save on mousedown, restore if
  // focused element was already fully visible (no legitimate scroll needed).
  var _gsx=0,_gsy=0,_skipUntil=0,_bypassN=0;
  function _saveScroll(){_gsx=window.scrollX;_gsy=window.scrollY}
  document.addEventListener("mousedown",_saveScroll);
  document.addEventListener("keydown",function(e){if(e.key==="Tab")_saveScroll()});
  document.addEventListener("focusin",function(e){
    if(Date.now()<_skipUntil)return;
    // Skip for elements inside open modals (position:fixed, unaffected by page scroll)
    if(e.target.closest('.modal-overlay.open'))return;
    var r=e.target.getBoundingClientRect();
    if(r.top>=0&&r.left>=0&&r.bottom<=window.innerHeight&&r.right<=window.innerWidth){
      var sx=_gsx,sy=_gsy,n=_bypassN;
      requestAnimationFrame(function(){
        requestAnimationFrame(function(){
          // Un tocco manda mousedown, focus e click nello stesso istante: se nel
          // frattempo il click ha cambiato passo, la posizione salvata e' vecchia
          // e ripristinarla annullerebbe _alignWizard(). Si guarda se e' successo,
          // non quanto tempo fa: un telefono carico disegna anche dopo un secondo.
          if(n!==_bypassN)return;
          if(window.scrollX!==sx||window.scrollY!==sy)window.scrollTo(sx,sy);
        });
      });
    }
  });
  // Allow intentional scrollIntoView calls to bypass the guard for 600ms.
  window._bypassScrollGuard=function(fn){
    _skipUntil=Date.now()+600;_bypassN++; fn();
  };
  // Safe DOM element setup with null checks
  const themeBtn=document.getElementById('themeBtn');
  if(themeBtn)themeBtn.onclick=toggleTheme;
  const aboutBtn=document.getElementById('aboutBtn');
  if(aboutBtn)aboutBtn.onclick=e=>{e.preventDefault();const m=document.getElementById('aboutModal');if(m)m.classList.add('open')};
  const aboutClose=document.getElementById('aboutClose');
  if(aboutClose)aboutClose.onclick=()=>{const m=document.getElementById('aboutModal');if(m)m.classList.remove('open')};
  const aboutModal=document.getElementById('aboutModal');
  if(aboutModal)aboutModal.onclick=e=>{if(e.target===e.currentTarget)e.target.classList.remove('open')};
  // ABM guide modal handlers
  const abmGuideModal=document.getElementById('abmGuideModal');
  if(abmGuideModal)abmGuideModal.onclick=e=>{if(e.target===e.currentTarget)closeAbmGuide()};
  var dc=document.getElementById('donateCard');if(dc)dc.style.display='';
  setupUpload();loadVoices();
  // Wizard generation button
  const btnGenerate=document.getElementById('btnGenerate');
  if(btnGenerate)btnGenerate.onclick=onGenerateClick;
  // Fumetto PREMIUM: esce quando parte l'ascolto dell'anteprima con voce Standard.
  const _prevAudioEl=document.getElementById('previewAudioWiz');
  if(_prevAudioEl){
    _prevAudioEl.addEventListener('play',_maybeShowPreviewPromo);
    _prevAudioEl.addEventListener('ended',_dismissPreviewPromo);
  }
  // Payment modal (Gemini Premium) listeners
  document.getElementById('btnPayCancel')?.addEventListener('click', closePaymentModal);
  document.getElementById('btnPayCancel2')?.addEventListener('click', closePaymentModal);
  document.getElementById('btnPayConfirm')?.addEventListener('click', onPayConfirm);
  document.querySelectorAll('.pay-tab').forEach(el => {
    el.addEventListener('click', () => switchPayTab(el.dataset.paytab));
  });
  document.getElementById('geminiPayVoucherCode')?.addEventListener('blur', validateVoucherForPayment);
  document.getElementById('geminiPayVoucherEmail')?.addEventListener('blur', validateVoucherForPayment);
  // Download buttons (panel 5)
  const btnD=document.getElementById('btnD');
  if(btnD)btnD.onclick=()=>downloadFile('zip');
  const btnM=document.getElementById('btnM');
  if(btnM)btnM.onclick=()=>downloadFile('m4b');
  const btnA=document.getElementById('btnA');
  if(btnA)btnA.onclick=()=>downloadFile('abm');
  const btnP=document.getElementById('btnP');
  if(btnP)btnP.onclick=downloadPodcast;
  const btnN=document.getElementById('btnN');
  if(btnN)btnN.onclick=confirmReset;
  // Cancel buttons (panel 4)
  const btnC=document.getElementById('btnC');
  if(btnC)btnC.onclick=cancelJob;
  const btnCancelOpt=document.getElementById('btnCancelOpt');
  if(btnCancelOpt)btnCancelOpt.onclick=cancelOptimization;
  window.addEventListener('beforeunload',onBeforeUnload);
  const vOutSel=document.getElementById('vOut');
  if(vOutSel)vOutSel.addEventListener('change',onOutputChange);
  // Speed slider: sync slider → hidden #vr select (mockup-inspired)
  const speedSlider=document.getElementById('speedSlider');
  const speedLabel=document.getElementById('speedLabel');
  const vrSel=document.getElementById('vr');
  const SPEED_LABEL_KEYS=['sp_vs','sp_s','sp_ss','sp_n','sp_sf','sp_f','sp_vf'];
  const SPEED_VALUES=['-30%','-20%','-10%','+0%','+10%','+20%','+30%'];
  function _setSpeed(idx){
    vrSel.value=SPEED_VALUES[idx];
    speedLabel.textContent=t(SPEED_LABEL_KEYS[idx]);
  }
  if(speedSlider&&speedLabel&&vrSel){
    speedSlider.addEventListener('input',function(){
      var idx=parseInt(this.value)+3;
      _setSpeed(idx);
      _onPreviewParamsChanged();
      if(typeof requestCombinedEstimate==='function')requestCombinedEstimate();
    });
    // Also sync on change (for keyboard/accessibility)
    speedSlider.addEventListener('change',function(){
      var idx=parseInt(this.value)+3;
      _setSpeed(idx);
    });
  }
  // Initialize output format to M4B by default
  // Il ripristino di un job in corso arriva dalla rete e puo' battere o
  // perdere la corsa con questo timer: se ha gia' fissato il formato del job,
  // il default non deve sovrascriverlo (darebbe i bottoni sbagliati a fine job).
  setTimeout(()=>{if(_jobRestored)return;const s=document.getElementById('vOut');if(s){s.value='m4b';onOutputChange();}},50);
  // Chapter selection handlers
  const selAll=document.getElementById('selAll');if(selAll)selAll.onclick=chSelAll;
  const selNone=document.getElementById('selNone');if(selNone)selNone.onclick=chSelNone;
  const selInv=document.getElementById('selInv');if(selInv)selInv.onclick=chSelInvert;
  // AI toggle init
  _initAiOptToggle();
  // Tab bar (Standard / Premium) + Premium controls
  document.querySelectorAll('.tab-bar .tab').forEach(btn=>{
    btn.addEventListener('click',()=>switchAudioTab(btn.dataset.tab));
  });
  // Niente piu' gestore della lingua premium: la lingua non e' una scelta
  // dell'utente dentro i tab, e' una proprieta' del libro (bookLangState) e
  // la cascata di applyBookLanguage() ripopola modello/accento/voce.
  const vmPrem=document.getElementById('vmPremium');
  if(vmPrem)vmPrem.addEventListener('change',()=>_premiumModelChosen(false));
  const gStyle=document.getElementById('geminiStyle');
  if(gStyle){
    gStyle.addEventListener('input',(e)=>{
      const counter=document.getElementById('styleCounter');
      if(counter)counter.textContent=e.target.value.length;
    });
    // Lo stile entra nella firma solo per voci Gemini. Trigger su 'change'
    // (perdita focus o invio) per non riprocessare a ogni tasto premuto.
    gStyle.addEventListener('change',()=>{_onPreviewParamsChanged();});
  }
  // Cost estimate triggers (no re-estimate on voice change)
  document.getElementById('aiToggle')?.addEventListener('change',requestCombinedEstimate);
  // Toggle lettura parentesi: cambia il conteggio caratteri -> ristima costo.
  document.getElementById('readRoundParens')?.addEventListener('change',requestCombinedEstimate);
  document.getElementById('readSquareBrackets')?.addEventListener('change',requestCombinedEstimate);
  document.getElementById('readRoundParens')?.addEventListener('change',_renderParenState);
  document.getElementById('readSquareBrackets')?.addEventListener('change',_renderParenState);
  _renderParenState();
  // Initialize wizard
  updateWizardSteps(1);
  // Il job vive sul server: se questa pagina e' un reload durante una
  // lavorazione, riagganciamola invece di ripartire dal form.
  if(typeof _restoreActiveJob==='function')_restoreActiveJob();
  if(typeof _acctBoot==='function')_acctBoot();
});

let outputFormat='m4b';
let podcastBaseUrl='';
// wizardState centralizza lo stato del wizard. audioTab: 'standard' | 'premium'.
const wizardState = { audioTab: 'standard' };
function onOutputChange(){
  const sel=document.getElementById('vOut');
  outputFormat=sel?sel.value:'m4b';
  singleFile=(outputFormat==='m4b'||outputFormat==='mp3');
  const podcastUrlGroup=document.getElementById('podcastUrlGroup');
  if(podcastUrlGroup)podcastUrlGroup.style.display=(outputFormat==='zip_rss')?'':'none';
  // L'app non importa gli ZIP: avviso prima dell'avvio, non dopo.
  const zipAppHint=document.getElementById('zipAppHint');
  if(zipAppHint)zipAppHint.style.display=(outputFormat==='zip'||outputFormat==='zip_rss')?'':'none';
  const podcastUrlInput=document.getElementById('podcastUrlInput');
  if(podcastUrlInput){
    podcastBaseUrl=podcastUrlInput.value.trim();
    if(!podcastUrlInput._abmBound){
      podcastUrlInput._abmBound=true;
      podcastUrlInput.addEventListener('input',()=>{podcastBaseUrl=podcastUrlInput.value.trim();});
    }
  }
  _updateSummary&&_updateSummary();
  updateSelection();
}
// TXT input: only single-file formats make sense (no per-chapter split).
// Show m4b + single mp3, hide zip/podcast. Non-TXT restores all options.
function _applyOutputOptionsForType(isTxt){
  const sel=document.getElementById('vOut');
  if(!sel)return;
  ['zip','zip_rss'].forEach(v=>{
    const opt=sel.querySelector('option[value="'+v+'"]');
    if(opt){opt.hidden=isTxt;opt.disabled=isTxt;opt.style.display=isTxt?'none':'';}
  });
  if(isTxt&&(sel.value==='zip'||sel.value==='zip_rss'))sel.value='m4b';
}
// ═══════════════════ UPLOAD + LOCK ═══════════════════
function setupUpload(){
  const z=document.getElementById('uz'),fi=document.getElementById('fi');
  z.onclick=()=>{if(!generating&&!jobDone)fi.click()};
  ['dragenter','dragover'].forEach(e=>z.addEventListener(e,ev=>{ev.preventDefault();if(!generating&&!jobDone)z.classList.add('dg')}));
  ['dragleave','drop'].forEach(e=>z.addEventListener(e,ev=>{ev.preventDefault();z.classList.remove('dg')}));
  z.addEventListener('drop',ev=>{if(generating||jobDone)return;const f=ev.dataTransfer.files;if(f.length)handleFile(f[0])});
  fi.addEventListener('change',()=>{if(!generating&&!jobDone&&fi.files.length)handleFile(fi.files[0])});
}

// ═══════════════════ WIZARD NAVIGATION ═══════════════════
let _wizStep=1, _wizMaxStep=1;
function goToStep(n){
  if(n<1||n>5)return;
  if(n>_wizMaxStep+1)return; // can always go to next step
  if(n===_wizMaxStep+1)_unlockStep(n); // auto-unlock next step
  // Pause preview audio when switching panels (don't invalidate generated preview)
  if(n!==_wizStep){
    const a=document.getElementById('previewAudioWiz');if(a)a.pause();
    _dismissPreviewPromo();_dismissPremiumHint();_dismissVcPromo();
    if(typeof window.vcDismissMicTip==='function')window.vcDismissMicTip();
  }
  toggleFootMore(false);
  const panels=document.querySelectorAll('.panel');
  panels.forEach(p=>p.classList.remove('active'));
  let panelId='panel'+n;
  if(wizMode==='translate'&&n===3)panelId='panelT3';
  if(wizMode==='translate'&&n===4)panelId='panelT4';
  const target=document.getElementById(panelId);
  if(target)target.classList.add('active');
  _wizStep=n;
  updateWizardSteps(n);
  if(n===3)_applyCatalogVoice();
  // Auto-update summary when entering panel 4
  if(n===4&&wizMode==='audio')_updateSummary();
  var dc=document.getElementById('donateCard');
  if(dc)dc.style.display=n===1?'':'none';
  _settlePanel(target);
}
// Il focus va sul TITOLO del pannello, non sul primo controllo: quello puo'
// stare fuori schermo e trascinarsi dietro la pagina. preventScroll e il
// bypass della guardia sul focusin lasciano la posizione a _alignWizard().
function _settlePanel(panel){
  window._bypassScrollGuard(function(){
    _alignWizard();
    const title=panel&&panel.querySelector('h2,h3');
    if(title){title.tabIndex=-1;title.focus({preventScroll:true});}
  });
}
// Unico spostamento ammesso al cambio passo: se l'inizio del wizard e' uscito
// in alto lo riallinea, in un colpo solo; altrimenti la pagina resta ferma.
function _alignWizard(){
  const w=document.getElementById('wizard');
  const top=w?w.getBoundingClientRect().top:0;
  if(top<0)window.scrollTo({top:window.scrollY+top,behavior:'instant'});
}
// Menu «Altro» della barra del passo 2: esiste solo su schermo stretto, dove
// le azioni secondarie non stanno sulla riga di «Prosegui».
function toggleFootMore(open){
  const menu=document.getElementById('footMore'),btn=document.getElementById('btnFootMore');
  if(!menu||!btn)return;
  const on=menu.classList.toggle('open',open===undefined?undefined:!!open);
  btn.setAttribute('aria-expanded',on?'true':'false');
}
document.addEventListener('click',e=>{if(!e.target.closest('#btnFootMore'))toggleFootMore(false)});
document.addEventListener('keydown',e=>{if(e.key==='Escape')toggleFootMore(false)});
function updateWizardSteps(n){
  const wiz=document.getElementById('wizard');if(wiz)wiz.dataset.step=n;
  const dots=document.querySelectorAll('.wizard-step-dot');
  const connectors=document.querySelectorAll('.wizard-connector');
  dots.forEach((d,i)=>{
    const step=i+1;
    d.classList.remove('active','done','locked');
    d.removeAttribute('aria-current');
    if(step===n){d.classList.add('active');d.setAttribute('aria-current','step');}
    else if(step<n)d.classList.add('done');
    else if(step>_wizMaxStep)d.classList.add('locked');
  });
  connectors.forEach(c=>{
    const cn=parseInt(c.dataset.connector);
    c.classList.toggle('done',cn<n);
  });
  _applyWizModeLabels();
}
function _applyWizModeLabels(){
  const dots=document.querySelectorAll('.wizard-step-dot');
  if(dots.length<5)return;
  const l3=dots[2].querySelector('.label'),l4=dots[3].querySelector('.label');
  if(l3)l3.textContent=t(wizMode==='translate'?'wiz_step3_tr':'wiz_step3');
  if(l4)l4.textContent=t(wizMode==='translate'?'wiz_step4_tr':'wiz_step4');
}
function _unlockStep(n){if(n>_wizMaxStep)_wizMaxStep=n;updateWizardSteps(_wizStep)}

// Passo 4, due viste: impostazioni con la barra dei pulsanti, oppure avanzamento
// con la barra di annullo. Decide solo la classe .gen-view (vedi style.css). Ogni
// uscita da un job passa da unlockUI(), che riporta le impostazioni con «Genera»
// pronto e riprende l'heartbeat del libro analizzato, fermo durante il job.
function _genView(on){
  const p=document.getElementById('panel4');if(!p)return;
  const was=p.classList.contains('gen-view');
  p.classList.toggle('gen-view',on);
  if(was!==on)_settlePanel(p);
  if(on)return;
  _genBtnBusy(false);
  if(was&&jobId&&!jobDone)_startAnalyzedHeartbeat();
}
function _genBtnBusy(on){
  const b=document.getElementById('btnGenerate');if(!b)return;
  b.disabled=on;b.classList.toggle('busy',on);
}
function lockUI(){
  generating=true;
  if(wizMode!=='translate')_genView(true);
  document.getElementById('fi').disabled=true;
  const btnExp=document.getElementById('btnExport');if(btnExp)btnExp.disabled=true;
  const card=document.getElementById('mainCard');if(card)card.classList.add('locked');
  previewStop(); _updatePreviewBtn();
  // Hide back buttons during generation
  ['btnBack4','btnUploadAnother','btnGoToAudio','btnGoToGenerate'].forEach(id=>{
    const el=document.getElementById(id);if(el)el.style.display='none';
  });
  // Show cancel area
  const cnA=document.getElementById('cnA');if(cnA)cnA.style.display='';
  try{ _syncTransferBtnPlacement(); }catch(_e){}
  _updateGenNoticeWarning();
}
function unlockUI(){
  generating=false;
  _genView(false);
  document.getElementById('fi').disabled=false;
  const btnExp=document.getElementById('btnExport');if(btnExp)btnExp.disabled=!bookData;
  const card=document.getElementById('mainCard');if(card)card.classList.remove('locked');
  _updatePreviewBtn();
  // Restore back buttons
  const btnBack4=document.getElementById('btnBack4');if(btnBack4)btnBack4.style.display='';
  const btnUploadAnother=document.getElementById('btnUploadAnother');if(btnUploadAnother)btnUploadAnother.style.display='';
  const btnGoToAudio=document.getElementById('btnGoToAudio');if(btnGoToAudio)btnGoToAudio.style.display='';
  const btnGoToGenerate=document.getElementById('btnGoToGenerate');if(btnGoToGenerate)btnGoToGenerate.style.display='';
}

function handleFile(file){
  if(generating||jobDone)return;
  const fn=file.name.toLowerCase();
  if(!fn.endsWith('.epub')&&!fn.endsWith('.pdf')&&!fn.endsWith('.txt')&&!fn.endsWith('.abm')){showErr('aerr',t('err_epub'));return}
  // Pre-check dimensione: evita upload destinati al 413 server-side
  const maxMb=window.ABM_MAX_UPLOAD_MB||50;
  if(file.size>maxMb*1024*1024){showErr('aerr',t('err_file_too_large',{size:(file.size/1048576).toFixed(1),mb:maxMb}));return}
  document.getElementById('uz').classList.add('ok');
  document.getElementById('ufn').textContent='✓ '+file.name;
  document.getElementById('ufn').style.display='block';
  document.getElementById('aerr').innerHTML='';
  // Show upload progress
  showUploadProgress(file);
  analyzeEpub(file);
}
function showUploadProgress(file){
  const progress=document.getElementById('uploadProgress');
  const fill=document.getElementById('uploadProgressFill');
  const status=document.getElementById('uploadStatus');
  const percent=document.getElementById('uploadPercent');
  progress.style.display='block';
  // Simulate progress (actual XHR upload would give real progress)
  let p=0;
  const totalSize=file.size;
  const interval=setInterval(()=>{
    p+=Math.random()*12;
    if(p>=85){p=85;clearInterval(interval)}
    fill.style.width=p+'%';
    percent.textContent=Math.round(p)+'%';
    const uploaded=Math.round((p/100)*totalSize);
    status.textContent=fmtBytes(uploaded)+' / '+fmtBytes(totalSize);
  },150);
  // Store interval to clear when done
  window._uploadProgressInterval=interval;
}
function hideUploadProgress(){
  const progress=document.getElementById('uploadProgress');
  const fill=document.getElementById('uploadProgressFill');
  fill.style.width='100%';
  document.getElementById('uploadPercent').textContent='100%';
  setTimeout(()=>{progress.style.display='none';fill.style.width='0%'},500);
  if(window._uploadProgressInterval){clearInterval(window._uploadProgressInterval);window._uploadProgressInterval=null}
}
// Caricamento fallito: la barra sparisce subito (niente 100% finto), cosi'
// non resta ferma all'85% come se l'upload fosse ancora in corso.
function resetUploadProgress(){
  if(window._uploadProgressInterval){clearInterval(window._uploadProgressInterval);window._uploadProgressInterval=null}
  const progress=document.getElementById('uploadProgress');
  const fill=document.getElementById('uploadProgressFill');
  if(progress)progress.style.display='none';
  if(fill)fill.style.width='0%';
  const pct=document.getElementById('uploadPercent');if(pct)pct.textContent='0%';
}

async function analyzeEpub(file){
  const lo=document.getElementById('alo');lo.classList.add('vis');
  // Sospensione admin: blocca gia` al caricamento, evitando di uploadare il file
  // (fino a 50MB) per poi essere bloccati. Il backend ricontrolla comunque
  // (guardia autoritativa in /api/analyze).
  try{const sr=await fetch('/api/admin/suspend');if(sr.ok){const sd=await sr.json();if(sd.suspended){showErr('aerr','System under maintenance. Please try again in a few minutes.');lo.classList.remove('vis');resetUploadProgress();return}}}catch(_){}
  const fd=new FormData();fd.append('epub',file);
  try{
    let r;
    // fetch rifiutata = la richiesta non e' mai partita o si e' interrotta.
    // Caso tipico (ticket 14/11/2026): Chrome Android non riesce a leggere un
    // file scelto da Drive/«Recenti»/allegati e non invia nulla; prima la barra
    // restava all'85% con un "Error: Failed to fetch" poco visibile.
    try{r=await fetch('/api/analyze',{method:'POST',body:fd})}
    catch(_netErr){showErr('aerr',t('err_upload_unreadable'));lo.classList.remove('vis');resetUploadProgress();return}
    let d;
    // Risposta non-JSON (es. pagina HTML 413/5xx di nginx o Werkzeug): messaggio
    // sensato invece di "JSON.parse: unexpected character".
    try{d=await r.json()}catch(_){d={error:'Error: HTTP '+r.status}}
    if(d.error==='file_too_large'){d.error=t('err_file_too_large',{size:(file.size/1048576).toFixed(1),mb:d.max_mb||window.ABM_MAX_UPLOAD_MB||50})}
    // PDF di sole immagini: messaggio nella lingua dell'utente con la via d'uscita
    // (OCR), non l'eccezione grezza del parser.
    if(d.error==='pdf_no_text'){d.error=t('err_pdf_no_text')}
    if(d.error){showErr('aerr',d.error);lo.classList.remove('vis');hideUploadProgress();return}
    if(d.existing_job_id && d.is_running){
      // Stesso file ricaricato mentre il job gira: ci si riaggancia allo
      // stream. La reidratazione e' la stessa del ripristino dopo un refresh,
      // e serve per la stessa ragione: senza, il pannello finale costruiva i
      // bottoni sul formato di default invece che su quello del job.
      _rehydrateJobFromServer({job_id:d.existing_job_id,title:d.title,
        output_format:d.output_format,single_file:d.single_file,
        total_chapters:d.total_chapters,email_registered:d.email_registered,
        voice:d.voice});
      lo.classList.remove('vis');hideUploadProgress();
      let pct=0;
      if(d.status==='optimizing'){
        const cur=d.opt_progress_current||0, tot=d.opt_progress_total||1;
        pct=Math.round((cur/tot)*100);
      }else if(d.status==='generating'){
        const cur=d.progress_current||0, tot=d.progress_total||1;
        pct=Math.round((cur/tot)*100);
      }
      // Show the wizard first so the live progress bar is already in place,
      // pre-populate with the snapshot, then attach SSE so subsequent ticks
      // update both the wizard and the modal in-place.
      _showWizProgress();
      _setWizPct(pct);
      _showJobRunningModal(pct,jobId);
      if(d.status==='optimizing'){_listenOptProgressWiz()}
      else if(d.status==='generating'){listenProgress()}
      return;
    }
    bookData=d;jobId=d.job_id;lo.classList.remove('vis');hideUploadProgress();
    _premiumModelPicked=false;_batchVariant=false;
    _startAnalyzedHeartbeat();
    isTxtFile=(d.file_type==='txt');
    const isAbmFile=(d.file_type==='abm');
    llmAvailable=!!d.llm_available;optimizedChapters=d.optimized_chapters||[];aiOptEnabled=false;
    _updateAiOptUI();
    // La lingua del libro arriva da /api/analyze (language + language_source):
    // qui si registra nello stato e la cascata ricostruisce modello/accento/voce.
    initBookLanguage();
    const _vOut=document.getElementById('vOut');
    _applyOutputOptionsForType(isTxtFile);
    document.getElementById('fgOut').style.display='';
    if(_vOut){_vOut.value='m4b';onOutputChange();}
    const btnExp=document.getElementById('btnExport');
    if(btnExp)btnExp.disabled=false;
    fillPreview(d);
    _updatePreviewBtn();
    // Unlock panel 2 and navigate to it
    _unlockStep(2);
    goToStep(2);
  }catch(e){showErr('aerr','Error: '+e.message);lo.classList.remove('vis');resetUploadProgress()}
}

