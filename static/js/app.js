// ═══════════════════ LANGUAGE DROPDOWN ═══════════════════
const LANG_FLAGS={'it':'🇮🇹','en':'🇬🇧','fr':'🇫🇷','es':'🇪🇸','de':'🇩🇪','zh':'🇨🇳','hi':'🇮🇳'};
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
// chiave nelle sette lingue di i18n_data.js. Una stringa fuori mappa resta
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
  document.querySelectorAll('.lsw button').forEach(b=>b.classList.toggle('on',b.dataset.l===cl));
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
  _renderParenState();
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
  applyI18n();buildAbout();applySEO(l);_setLangCookie(l);try{localStorage.setItem('abm_l',l)}catch(e){}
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
  cl=detectLang();applyI18n();buildAbout();applySEO(cl);_setLangCookie(cl);
  syncLangDropdown();
  setupKeyboardShortcuts();
  // Fix Chromium bug: nested <details> toggle scrolls page to top
  var _seoX=0,_seoY=0;
  var seoBlock=document.getElementById('seoContent');
  if(seoBlock){
    seoBlock.addEventListener('mousedown',function(){_seoX=window.scrollX;_seoY=window.scrollY});
    seoBlock.addEventListener('toggle',function(e){
      if(e.target.tagName==='DETAILS'){
        // Double rAF + setTimeout: Chrome nested-details bug resets scroll asynchronously
        var sx=_seoX,sy=_seoY;
        requestAnimationFrame(function(){
          requestAnimationFrame(function(){window.scrollTo(sx,sy)});
        });
        setTimeout(function(){window.scrollTo(sx,sy)},100);
      }
    }, true);
  }
  

  // Global scroll guard: Chrome loses scroll position on focus when page CSS
  // creates complex overflow/position context. Save on mousedown, restore if
  // focused element was already fully visible (no legitimate scroll needed).
  var _gsx=0,_gsy=0,_skipUntil=0;
  function _saveScroll(){_gsx=window.scrollX;_gsy=window.scrollY}
  document.addEventListener("mousedown",_saveScroll);
  document.addEventListener("keydown",function(e){if(e.key==="Tab")_saveScroll()});
  document.addEventListener("focusin",function(e){
    if(Date.now()<_skipUntil)return;
    // Skip for elements inside open modals (position:fixed, unaffected by page scroll)
    if(e.target.closest('.modal-overlay.open'))return;
    var r=e.target.getBoundingClientRect();
    if(r.top>=0&&r.left>=0&&r.bottom<=window.innerHeight&&r.right<=window.innerWidth){
      var sx=_gsx,sy=_gsy;
      requestAnimationFrame(function(){
        requestAnimationFrame(function(){
          if(window.scrollX!==sx||window.scrollY!==sy)window.scrollTo(sx,sy);
        });
      });
    }
  });
  // Allow intentional scrollIntoView calls to bypass the guard for 600ms.
  window._bypassScrollGuard=function(fn){
    _skipUntil=Date.now()+600; fn();
  };
  // Safe DOM element setup with null checks
  const lsw=document.getElementById('lsw');
  if(lsw)lsw.onclick=e=>{if(e.target.dataset.l)setLang(e.target.dataset.l)};
  const themeBtn=document.getElementById('themeBtn');
  if(themeBtn)themeBtn.onclick=toggleTheme;
  const aboutBtn=document.getElementById('aboutBtn');
  if(aboutBtn)aboutBtn.onclick=e=>{e.preventDefault();openAbout()};
  const aboutClose=document.getElementById('aboutClose');
  if(aboutClose)aboutClose.onclick=()=>{const m=document.getElementById('aboutModal');if(m)m.classList.remove('open')};
  const aboutModal=document.getElementById('aboutModal');
  if(aboutModal)aboutModal.onclick=e=>{if(e.target===e.currentTarget)e.target.classList.remove('open')};
  // Monitor modal handlers
  const monClose=document.getElementById('monClose');
  if(monClose)monClose.onclick=closeMonitor;
  const monModal=document.getElementById('monModal');
  if(monModal)monModal.onclick=e=>{if(e.target===e.currentTarget)closeMonitor()};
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
  const chAll=document.getElementById('chAll');if(chAll)chAll.onchange=chMasterToggle;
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
  if(vmPrem)vmPrem.addEventListener('change',()=>{
    _premiumModelPicked=true;
    // Scelta dell'utente: la nota della cascata parlava della voce che il
    // cambio di modello sta per sostituire.
    if(typeof _hideCascadeNote==='function')_hideCascadeNote();
    // _onPremiumModelChanged() gestisce il toggle stile/emozioni, ripopola
    // voci/accenti/emozioni e propaga il cambio al sig di preview.
    if(typeof _onPremiumModelChanged==='function')_onPremiumModelChanged();
    if(typeof requestCombinedEstimate==='function')requestCombinedEstimate();
  });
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
// Backward-compat shim for old toggle button refs
function toggleOut(el){
  if(!el)return;
  const v=el.dataset?el.dataset.v:null;
  const sel=document.getElementById('vOut');
  if(sel){sel.value=(v==='single')?'m4b':'zip';onOutputChange();}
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
  // Il focus va sul TITOLO del pannello, non sul primo controllo: quello puo'
  // stare fuori schermo e trascinarsi dietro la pagina. preventScroll e il
  // bypass della guardia sul focusin lasciano la posizione a _alignWizard().
  window._bypassScrollGuard(function(){
    _alignWizard();
    const title=target&&target.querySelector('h2,h3');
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

function lockUI(){
  generating=true;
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
  const s1sum=document.getElementById('s1sum');if(s1sum)s1sum.textContent='✓ '+file.name;
  document.getElementById('utx').textContent=t('upload_ok');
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
    _premiumModelPicked=false;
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
  if(m==='voxcpm')return _tOr('lbl_model_voxcpm','ABM TTS (fast)');
  if(m==='pocket')return _tOr('lbl_model_pocket','ABM TTS (batch)');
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
  sel.onchange=()=>{_hideCascadeNote();_updateVoiceChip();_onPreviewParamsChanged();};
  _updateVoiceChip();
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

// Vero per i modelli del catalogo delle voci inventate (VoxCPM, batch e
// studio): stessi controlli (accento, voce col carattere, ascolto).
function _isVoxcpmModelSelected(){
  const vm=document.getElementById('vmPremium');
  return !!(vm&&(vm.value==='voxcpm'||vm.value==='pocket'||vm.value==='s3pro'));
}
function _isPocketModelSelected(){
  const vm=document.getElementById('vmPremium');
  return !!(vm&&vm.value==='pocket');
}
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
// La voce Fast scelta, nella forma del modello batch, se il batch e' nel
// selettore e la legge (catalogo della lingua o voce campionata): '' altrimenti.
// Il link della card del costo passa al batch solo se la voce resta la stessa.
function _batchVoiceForCurrent(){
  const vm=document.getElementById('vmPremium');
  if(!vm||vm.value!=='voxcpm'
     ||!Array.prototype.some.call(vm.options,o=>o.value==='pocket'))return '';
  const cur=(typeof getCurrentVoiceId==='function')?getCurrentVoiceId():'';
  if(!_isVoxcpmVoiceId(cur)||_isBatchVoiceId(cur))return '';
  const id=_sameCatalogVoice(cur,true);
  const lang=bookLangState.code||'it';
  const pool=_premiumVoicesForLang(_catalogPrefix(true))
    .concat((typeof vociMie==='function')?vociMie(voices,lang,'','pocket'):[]);
  return pool.some(v=>v&&v.id===id)?id:'';
}
// Passa al modello batch dal link della card del costo: stesso percorso di
// una scelta nel selettore (voce, accento, velocita', capitoli e opzioni
// restano; la stima si rifa').
function _switchToBatchModel(){
  const vm=document.getElementById('vmPremium');
  if(!vm||!Array.prototype.some.call(vm.options,o=>o.value==='pocket'))return;
  vm.value='pocket';
  vm.dispatchEvent(new Event('change'));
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
  const id=_catalogVoice;
  _catalogVoice='';
  // Il modello batch ha chiave 'pocket' anche quando lo serve VoxCPM; lo
  // studio ('fish:s3pro:...') ha la chiave nel secondo campo, come Gemini.
  const model=_isBatchVoiceId(id)?'pocket'
    :((_isCatalogVoiceId(id)&&!_isFishVoiceId(id))?id.split(':')[0]:id.split(':')[1]);
  const vm=document.getElementById('vmPremium');
  if(!vm||!Array.prototype.some.call(vm.options,o=>o.value===model))return;
  if(wizardState.audioTab!=='premium')switchAudioTab('premium');
  // Manutenzione o testo oltre il tetto PREMIUM: switchAudioTab non cambia tab.
  if(wizardState.audioTab!=='premium')return;
  _allineaMemoriaVocePremium(id);
  if(model==='voxcpm'||model==='pocket'){
    // `<prefisso>:<locale>/<Nome>`: il locale sta dopo l'ultimo ':'.
    const coda=id.slice(id.lastIndexOf(':')+1);
    const loc=coda.indexOf('/')>0?coda.split('/')[0]:'';
    if(loc)_voxcpmAccentSel=loc;
  }
  vm.value=model;
  _premiumModelPicked=true;
  _onPremiumModelChanged();
}

// Una voce nata nello studio compare nel fast e nel batch quando VoxCPM ne
// ha generato le clip, in background dopo l'approvazione (`fast_ready`):
// passando a quei modelli si rilegge l'elenco, al piu' ogni 30 s.
let _vcFastRefreshAt=0;
function _refreshMineIfFastPending(){
  const vm=document.getElementById('vmPremium');
  if(!vm||(vm.value!=='voxcpm'&&vm.value!=='pocket'))return;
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

// ── Combined cost estimate (debounced + cached) ──
// Trigger: tab change / model change / ai_opt toggle / chapter selection change.
// no re-estimate on voice change (cost is per-model, not per-voice)
let estimateDebounceTimer=null;
const _estimateCache={key:null,value:null};
// Lettura opzionale del testo tra parentesi (default: rimosso).
function getParenFlags(){
  return {
    read_round_parens:!!document.getElementById('readRoundParens')?.checked,
    read_square_brackets:!!document.getElementById('readSquareBrackets')?.checked,
  };
}
// Opzioni della voce scelta (stile e accento Gemini):
// valgono per /api/generate e per /api/optimize con auto_generate.
function getVoiceOptions(){
  const v=getCurrentVoiceId(),o={};
  if(_isGeminiVoiceId(v)){
    const gs=(document.getElementById('geminiStyle')?.value||'').trim().slice(0,200);
    if(gs)o.gemini_style_instruction=gs;
    const ga=_getAccentVariant();
    if(ga)o.gemini_accent=ga;
  }
  return o;
}
function getEstimateCacheKey(){
  const tab=wizardState.audioTab||'standard';
  const model=(tab==='premium')?(document.getElementById('vmPremium')?.value||'flash31'):'none';
  const aiOpt=document.getElementById('aiToggle')?.checked?'1':'0';
  const chapters=(typeof _getSelectedChapterIndexes==='function'?_getSelectedChapterIndexes():[]).join(',');
  const rate=document.getElementById('vr')?.value||'+0%';
  const lang=bookLangState.code||cl||'';
  const pf=getParenFlags();
  const paren=(pf.read_round_parens?'1':'0')+(pf.read_square_brackets?'1':'0');
  return (jobId||'')+'|'+tab+'|'+model+'|'+aiOpt+'|'+rate+'|'+lang+'|'+chapters+'|'+paren;
}
function requestCombinedEstimate(){
  if(estimateDebounceTimer)clearTimeout(estimateDebounceTimer);
  estimateDebounceTimer=setTimeout(_doCombinedEstimate,300);
}
async function _doCombinedEstimate(){
  if(!jobId){renderEstimate(null);return;}
  const key=getEstimateCacheKey();
  if(_estimateCache.key===key&&_estimateCache.value){renderEstimate(_estimateCache.value);_syncAiOptPreselect(_estimateCache.value);return;}
  const voiceId=(typeof getCurrentVoiceId==='function')?getCurrentVoiceId():'';
  const selected=(typeof _getSelectedChapterIndexes==='function')?_getSelectedChapterIndexes():[];
  if(!selected||selected.length===0){renderEstimate(null);return;}
  // Lingua del libro (bookLangState): entra nella stima durata/costo
  // (cluster rate-log + ratio chars/token).
  const selLang=bookLangState.code||cl||'';
  const payload={
    job_id:jobId,
    voice_id:voiceId||'',
    selected_chapters:selected,
    ai_opt_enabled:!!document.getElementById('aiToggle')?.checked,
    rate:document.getElementById('vr')?.value||'+0%',
    lang:selLang,
    ...getParenFlags(),
  };
  try{
    const r=await fetch('/api/combined_estimate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    if(r.status===404){
      const _d=await r.json().catch(()=>({}));
      if(_d.error_code==='job_not_found'&&getEstimateCacheKey()===key){
        renderEstimate(null);
        const _det=document.getElementById('costPreviewDetail');
        if(_det)_det.textContent=_localizeErrCode('job_not_found');
        return;
      }
    }
    if(!r.ok)throw new Error('estimate failed');
    const data=await r.json();
    if(getEstimateCacheKey()!==key)return;
    if(data.paypal_client_id!==undefined){
      llmConfig.paypalClientId=data.paypal_client_id||"";
      llmConfig.paypalMode=data.paypal_mode||"sandbox";
      llmConfig.paypalAvailable=!!data.paypal_available;
    }
    _estimateCache.key=key;
    _estimateCache.value=data;
    renderEstimate(data);
    _syncAiOptPreselect(data);
  }catch(e){
    console.warn('combined_estimate error:',e);
    if(getEstimateCacheKey()===key)renderEstimate(null);
  }
}
// ---- Blocco della moderazione anti-abuso (403 / kill `job_terminated`) ----
// Con `blocked_until` (epoch, secondi) il messaggio dice il motivo e il giorno
// da cui la generazione gratuita torna disponibile; senza resta quello neutro.
// Il giorno si arrotonda in su: lo sblocco cade a meta' giornata e "dal 18"
// farebbe riprovare il 18 mattina, ancora bloccati (ticket del 06/11/2026).
function _jobTerminatedMsg(d){
  const until=Number(d&&d.blocked_until)||0;
  if(until>0){
    const day=new Date(until*1000);
    if(day.getHours()||day.getMinutes()||day.getSeconds())day.setHours(24,0,0,0);
    let date;
    try{date=day.toLocaleDateString((typeof cl!=='undefined'&&cl)||'en',{day:'numeric',month:'long',year:'numeric'});}
    catch(_){date=day.toISOString().slice(0,10);}
    return t('job_blocked_msg',{date:date});
  }
  return t('job_terminated_msg')||'Processing interrupted. If you think this is a mistake, please contact us.';
}
// ---- Quota gratuita mensile PREMIUM: riga di stato (residuo + ricarica) ----
// Il gate diceva solo "costo minimo": chi lo leggeva non sapeva ne' quanto
// credito gli restasse ne' quando tornasse, e un addebito ripetuto sembrava un
// abbonamento (richiesta di assistenza del 19/09/2026). Queste due funzioni
// producono la riga che accompagna ogni messaggio di quota esaurita, sia nella
// stima costo sia nel 402 di regime.
function _freeQuotaResetDate(){
  const now=new Date();
  const d=new Date(now.getFullYear(),now.getMonth()+1,1);
  try{return d.toLocaleDateString((typeof cl!=='undefined'&&cl)||'en',{day:'numeric',month:'long'});}
  catch(_){return d.toISOString().slice(0,10);}
}
// `used`/`limit` in euro: il 402 li espone come quota_used_eur/quota_limit_eur,
// la stima dentro lo snapshot `free_quota`. Con quota disattivata (limite 0)
// non c'e' nulla da dire e la riga sparisce.
function _freeQuotaStatusLine(used,limit){
  const lim=Number(limit)||0;
  if(lim<=0)return '';
  const rem=Math.max(0,Math.round((lim-(Number(used)||0))*100)/100);
  const s=(window.t&&t('free_quota_reset',{rem:rem.toFixed(2),limit:lim.toFixed(2),date:_freeQuotaResetDate()}))||'';
  return (s&&s!=='free_quota_reset')?s:'';
}
// Credito gratuito PREMIUM esaurito: un testo solo per stima, popup e 402,
// qualunque chiave l'abbia finito (cookie, account o rete). Non si dice quale:
// la nota «accedi con il tuo account» del 28/10/2026 indicava proprio la via
// per aggirare la rete con un account nuovo.
function _freeQuotaExhaustedText(fallback){
  const s=(window.t&&t('free_quota_exhausted'))||'';
  return (s&&s!=='free_quota_exhausted')?s:fallback;
}
// Libro sopra il cap della gratuita' PREMIUM (free_quota._premium_free_max_chars):
// il totale non e' il listino ma il minimo per generazione, e la quota mensile
// puo' essere ancora capiente. Senza questa nota l'utente vede un importo fisso
// senza causa e lo legge come un prezzo forfettario (assistenza del 21/09/2026).
function _freeCapNote(){
  const s=(window.t&&t('free_cap_note'))||'';
  if(s&&s!=='free_cap_note')return s;
  return 'This book is too long for free generation with PREMIUM voices: every '
    +'generation has a minimum charge, whatever you select. Generate all the '
    +'chapters you need in a single run: you pay the minimum once instead of '
    +'once per chapter.';
}
function renderEstimate(data){
  const valueEl=document.getElementById('costPreviewValue');
  const detailEl=document.getElementById('costPreviewDetail');
  const labelEl=document.querySelector('#costPreviewBox .cost-label');
  const costAmount=document.getElementById('costAmount');
  // Label condizionale: "audiolibro" se tutti i capitoli selezionati, "capitoli selezionati" altrimenti.
  if(labelEl){
    let isPartial=false;
    try{
      const allCbs=(typeof _getAllCheckboxes==='function')?_getAllCheckboxes():[];
      const selCount=(typeof _getSelectedChapterIndexes==='function')?_getSelectedChapterIndexes().length:0;
      isPartial=(allCbs&&allCbs.length>0&&selCount>0&&selCount<allCbs.length);
    }catch(_){}
    const key=isPartial?'cost_estimate_label_partial':'cost_estimate_label';
    const fallback=isPartial?'Stima costo capitoli selezionati':'Stima costo audiolibro';
    labelEl.textContent=(window.t&&t(key))||fallback;
    labelEl.setAttribute('data-t',key);
  }
  // Invito al batch: in alto a destra, all'altezza del costo.
  const batchSlot=document.getElementById('costBatchHint');
  if(batchSlot){
    batchSlot.textContent='';
    const link=data?_batchSavingLink(data):null;
    if(link)batchSlot.appendChild(link);
    batchSlot.hidden=!link;
  }
  if(!data){
    if(valueEl)valueEl.textContent='—';
    if(detailEl)detailEl.textContent='';
    updateModelRateHint(null);
    return;
  }
  // Nota: data.gemini_overloaded e' una proprieta' informativa restituita dal
  // server per il modello selezionato; la valutazione del blocco avviene solo
  // al click di "Prosegui" (vedi onGenerateClick), non qui — l'utente puo'
  // continuare ad esplorare modelli/voci senza popup intrusivi.
  if(valueEl){
    if(data.is_free){valueEl.textContent=(window.t&&t('cost_free'))||'Gratis';}
    else{valueEl.textContent='€'+Number(data.total_eur).toFixed(2);}
  }
  if(detailEl){
    const mins=Number(data.gemini_breakdown&&data.gemini_breakdown.audio_minutes||0);
    // La stima minuti scala ora con rate_pct (vedi gemini_tts.estimate_audio_seconds):
    // la label velocità deve quindi riflettere il rate selezionato dallo slider.
    const rateStep=(data.rate_step!=null)?Number(data.rate_step)
                   :(data.gemini_breakdown&&data.gemini_breakdown.rate_step!=null?Number(data.gemini_breakdown.rate_step):0);
    const SPEED_KEYS=['sp_vs','sp_s','sp_ss','sp_n','sp_sf','sp_f','sp_vf'];
    const speedLabel=(window.t&&t(SPEED_KEYS[Math.max(0,Math.min(6,rateStep+3))]))||'normale';
    const minsTmpl=(window.t&&t('cost_minutes_detail_speed'))||'≈ {n} min audio (velocità: {speed})';
    const minsStr=(mins>0)?minsTmpl.replace('{n}',mins.toFixed(1)).replace('{speed}',speedLabel):'';
    if(data.is_free){
      const threshold=Number(data.threshold_eur||0).toFixed(2);
      const base='≤ €'+threshold+' '+((window.t&&t('cost_under_threshold'))||'sotto soglia');
      detailEl.textContent=minsStr?(base+' · '+minsStr):base;
    }else{
      // La voce "Voci PREMIUM €X" è ridondante col totale in grande; mostriamo
      // solo l'addendo AI quando presente (per spiegare la differenza dal solo Premium).
      const parts=[];
      if(data.llm_eur>0)parts.push('+ Ottimizzazione testo AI €'+Number(data.llm_eur).toFixed(2));
      const extra=parts.join(' ');
      const segs=[];
      // Quota gratuita mensile esaurita: spiega perche' un libro breve non e'
      // gratis, che l'addebito e' una tantum e quando il credito torna.
      if(data.quota_exhausted){
        segs.push(_freeQuotaExhaustedText(
          'Free monthly credit for PREMIUM voices used up.'));
        const _fq=data.free_quota||{};
        const _st=_freeQuotaStatusLine(_fq.used_eur,_fq.limit_eur);
        if(_st)segs.push(_st);
      }else if(data.free_cap_exceeded){
        // Esclusivo con la quota esaurita: il cap e' la causa vera del totale,
        // e il credito residuo qui non spiega nulla (anzi, contraddice).
        segs.push(_freeCapNote());
      }
      if(extra)segs.push(extra);
      if(minsStr)segs.push(minsStr);
      detailEl.textContent=segs.join(' · ');
    }
    // Batch e Fast: quando arriva il libro, non solo quanto costa (anche
    // gratis: un libro Fast sotto soglia dura comunque minuti).
    const deliv=_deliveryText(data);
    if(deliv){
      if(detailEl.textContent)detailEl.appendChild(document.createTextNode(' · '));
      _appendBoldText(detailEl,deliv);
    }
  }
  if(costAmount)costAmount.textContent='€'+Number(data.total_eur).toFixed(2);
  updateModelRateHint(data);
}

// ═══════════════════ PAYMENT MODAL (parametrico) ═══════════════════
// _payState: stato runtime del popup. _payCtx: comportamento del flusso corrente.
// Il campo `gemini` è letto dal flusso di generazione premium (stima rimborso):
// va preservato — vale 0 per i flussi non-premium (es. traduzione).
let _payState = { total: 0, gemini: 0, token: null, method: null };
let _payCtx = null;
let _generatingModal = false;

async function onGenerateClick() {
  if (_generatingModal) return;
  _generatingModal = true;
  try {
    // Guard cap: se la voce attiva e' PREMIUM e la selezione supera il cap
    // Gemini (max_gemini_text_chars), blocca PRIMA di stima/pagamento. La guard
    // su switchAudioTab scatta solo al cambio tab: se l'utente entra in Premium
    // con selezione valida e poi aggiunge capitoli oltre il cap, senza questo
    // controllo arriverebbe a pagare un job non generabile.
    const _activeVoice=(typeof getCurrentVoiceId==='function')?getCurrentVoiceId():'';
    if(_isGeminiVoiceId(_activeVoice)){
      const _cap=(bookData&&bookData.max_gemini_text_chars)|0;
      if(_cap>0){
        const _chars=_computeSelectedChars();
        if(_chars>_cap){_showSelTooLargeModal(_chars,_cap);return;}
      }
    }
    // Lingua del libro contro lingua della voce, PRIMA di qualunque
    // pagamento: la guardia dentro /api/optimize risponderebbe 409 a cattura
    // PayPal gia' avvenuta, e all'utente resterebbe la scelta fra procedere
    // comunque e una cattura orfana. Qui non c'e' ancora niente da rimborsare.
    // Stessa ragione per la lingua ipotizzata: il modale di conferma va
    // mostrato qui, non dentro startCombinedGeneration a cattura avvenuta.
    if(!(await _validateLanguage()))return;
    if(!(await _precheckLanguage()))return;
    await _doCombinedEstimate();
    const est = _estimateCache && _estimateCache.value;
    // Preflight RPD: blocca PRIMA della richiesta pagamento.
    if (est && est.gemini_overloaded) {
      try { _showGeminiOverloadModal(est.gemini_overload_info||{}); } catch(_e){}
      return;
    }
    if (!est || est.is_free) {
      return startCombinedGeneration();
    }
    // Voci STANDARD: il costo (solo LLM) si paga dentro startCombinedGeneration
    // col modal condiviso Buono/PayPal (_showPaymentModal), al momento del
    // Generate — quando la selezione capitoli è definitiva e l'importo non può
    // più cambiare. Il modale combinato (con riga "Voci PREMIUM") è riservato
    // alle voci PREMIUM: aprirlo qui per le standard duplicherebbe il pagamento.
    if (wizardState.audioTab !== 'premium') {
      return startCombinedGeneration(null);
    }
    openPaymentModal(est);
  } finally {
    _generatingModal = false;
  }
}

// Apre il popup geminiPayModal parametrizzato da un contesto:
//   lines: [{labelKey, amount}]  (1 o 2 righe; le righe in eccesso vengono nascoste)
//   total: number
//   geminiAmount?: number  (importo premium per la stima rimborso; default 0)
//   voucherPurpose: string  (con voucherVoice: servizio verificato da /api/voucher_validate e /api/account/voucher_suggest)
//   paypal: { endpoint, buildBody:()=>({...}) }
//   onConfirm: (token)=>void
//   onCancel?: ()=>void  (chiusura senza conferma; usato dai flussi promise-based)
function _openPayModalCtx(ctx) {
  _payCtx = ctx;
  _payConfirmed = false;
  _payState = { total: ctx.total, gemini: ctx.geminiAmount || 0, token: null, method: null, voucherRemaining: 0, suggested: null };
  _payVoucherCheck = null;
  // Titolo e avviso: personalizzabili per flusso (default = quelli storici del
  // markup). La funzione è condivisa da tutti i flussi di pagamento e viene
  // richiamata a ogni apertura: basta la scelta con `||` per ripristinare la
  // chiave di default quando il ctx non la specifica.
  const titleEl = document.getElementById('geminiPayModalTitle');
  if (titleEl) {
    const tk = ctx.titleKey || 'pay_modal_title';
    titleEl.setAttribute('data-t', tk);
    titleEl.textContent = (typeof t === 'function') ? t(tk) : tk;
  }
  const noticeEl = document.getElementById('payEmailNotice');
  if (noticeEl) {
    // Loggato: la consegna e' gia' vincolata all'email dell'account, la
    // formula generica per-flusso (ctx.noticeKey) sarebbe fuorviante.
    const loggedIn = (typeof _acctLoggedIn === 'function') && _acctLoggedIn();
    const nk = loggedIn ? 'acct_forced_notice' : (ctx.noticeKey || 'pay_email_notice');
    noticeEl.setAttribute('data-t', nk);
    noticeEl.textContent = loggedIn ? t(nk, { email: _acctMe.email }) : ((typeof t === 'function') ? t(nk) : nk);
  }
  // Totale alzato all'importo minimo fatturabile (ctx.minAdjust > 0): niente
  // dettaglio dei costi, che non tornerebbe col totale (0,11 + 0,02 contro
  // 0,50): resta il solo totale, spiegato da ctx.minNote.
  const atMin = (Number(ctx.minAdjust) || 0) > 0;
  const summaryEl = document.getElementById('paySummary');
  if (summaryEl) summaryEl.classList.toggle('pay-at-min', atMin);
  // Mappa fissa ctx.lines[i] -> (etichetta, importo) nel markup.
  const rowMap = [
    { labelId: 'payLineGeminiLabel', amountId: 'payLineGemini' },
    { labelId: 'payLineLlmLabel', amountId: 'payLineLlm' },
  ];
  rowMap.forEach((ids, i) => {
    const line = atMin ? null : ctx.lines[i];
    const amtEl = document.getElementById(ids.amountId);
    const labEl = document.getElementById(ids.labelId);
    const rowEl = amtEl ? amtEl.closest('.pay-line') : null;
    if (line) {
      if (labEl) {
        labEl.setAttribute('data-t', line.labelKey);
        labEl.textContent = (typeof t === 'function') ? t(line.labelKey) : line.labelKey;
      }
      if (amtEl) amtEl.textContent = (line.amount > 0) ? `€${line.amount.toFixed(2)}` : '—';
      if (rowEl) rowEl.style.display = '';
    } else {
      if (rowEl) rowEl.style.display = 'none';
    }
  });
  // Spiegazione del minimo (ctx.minNote) e consegna stimata: senza, un totale
  // di 0,50 su un costo di 0,09 non avrebbe motivo (incidente "0,09 -> 0,50").
  const noteEl = document.getElementById('payMinNote');
  if (noteEl) {
    noteEl.textContent = '';
    _appendBoldText(noteEl, ctx.minNote || '');
    noteEl.hidden = !ctx.minNote;
  }
  const tot = document.getElementById('payModalTotal');
  if (tot) tot.textContent = `€${ctx.total.toFixed(2)}`;
  const vErr = document.getElementById('payVoucherError');
  if (vErr) { vErr.textContent = ''; vErr.style.color = ''; }
  const pErr = document.getElementById('payPaypalError');
  if (pErr) pErr.textContent = '';
  const btn = document.getElementById('btnPayConfirm');
  if (btn) btn.disabled = true;
  _disarmPayConfirm();  // nuova sessione modal: nessun countdown ereditato
  _geminiPayCaptured = false;  // nuova sessione modal: nessun capture ancora
  const vc = document.getElementById('geminiPayVoucherCode'); if (vc) vc.value = '';
  const ve = document.getElementById('geminiPayVoucherEmail');
  if (ve && typeof lastVoucherEmail === 'string') ve.value = lastVoucherEmail;
  // PayPal e' il metodo usato dalla quasi totalita' dei paganti: il popup
  // si apre gia' sul suo pannello, il buono resta a un click.
  switchPayTab('paypal');
  _paySubHintRender(ctx);
  const modal = document.getElementById('geminiPayModal');
  if (modal) modal.hidden = false;
  _suggestAccountVoucher(ctx);
}

// Riga «con l'abbonamento questo libro sarebbe coperto dal buono del mese»
// (spec §9.3 punto 3): solo a chi e' loggato senza abbonamento, per un libro
// che il buono puo' pagare (servizi e tetto da _acctMe.sub_promo), mai a
// generazione in corso. Agli anonimi resta l'invito ad accedere.
function _paySubHintRender(ctx) {
  const el = document.getElementById('paySubHint');
  if (!el) return;
  const promo = (typeof _acctLoggedIn === 'function') && _acctLoggedIn() && _acctMe.sub_promo;
  const sub = promo && _acctMe.subscription;
  const purpose = ctx.voucherPurpose || '';
  const svc = (purpose === 'llm' || purpose === 'translate') ? purpose
    : (purpose === 'gemini' && _isBatchVoiceId(ctx.voucherVoice)) ? 'pocket'
    : (purpose === 'gemini' && _isVoxcpmVoiceId(ctx.voucherVoice)) ? 'voxcpm' : '';
  const total = Number(ctx.total) || 0;
  el.hidden = !(sub && sub.enabled && !sub.subscription && !generating && svc
    && (promo.services || []).indexOf(svc) >= 0 && total > 0 && total <= Number(promo.max_eur));
}

// Utente loggato con un buono capiente per questo servizio: il modale passa
// alla tab Buono con codice ed email gia' compilati e verificati (il saldo
// compare sotto i campi). La conferma resta dell'utente: con autoConfirm
// partirebbe il job senza che abbia scelto il buono.
async function _suggestAccountVoucher(ctx) {
  if (!((typeof _acctLoggedIn === 'function') && _acctLoggedIn())) return;
  const qs = new URLSearchParams({
    purpose: ctx.voucherPurpose || 'gemini',
    voice: voiceForUrl(ctx.voucherVoice),
    amount_eur: String(Number(ctx.total) || 0),
  });
  let v = null;
  try {
    const r = await fetch('/api/account/voucher_suggest?' + qs.toString(), { cache: 'no-store' });
    if (r.ok) v = (await r.json()).voucher;
  } catch (e) { return; }
  const modal = document.getElementById('geminiPayModal');
  // Modale chiuso/riaperto nel frattempo, o pagamento gia' avviato: non toccare.
  if (!v || _payCtx !== ctx || !modal || modal.hidden || _payState.token || _geminiPayCaptured) return;
  // Il totale puo' essere cambiato durante la richiesta: mai proporre un
  // buono che non copre l'importo da pagare adesso.
  if (!(Number(v.remaining_eur) + 0.005 >= Number(_payState.total))) return;
  const vc = document.getElementById('geminiPayVoucherCode');
  if (!vc || vc.value.trim()) return;
  vc.value = v.code;
  const ve = document.getElementById('geminiPayVoucherEmail');
  if (ve) ve.value = v.email;
  _payState.suggested = v.code;
  switchPayTab('voucher');
  validateVoucherForPayment({ noAutoConfirm: true });
}

// Buono gia' compilato che non copre piu' il totale (quotazione aggiornata):
// via token e campi; se era quello proposto dall'account si torna a PayPal.
function _dropVoucherIfShort() {
  if (_payState.method !== 'voucher' || !(_payState.voucherRemaining + 0.005 < _payState.total)) return;
  const code = _payState.token;
  _payState.token = null; _payState.method = null; _payVoucherCheck = null;
  _disarmPayConfirm();
  const btn = document.getElementById('btnPayConfirm');
  if (btn) btn.disabled = true;
  if (code && code === _payState.suggested) {
    const vc = document.getElementById('geminiPayVoucherCode'); if (vc) vc.value = '';
    const vErr = document.getElementById('payVoucherError'); if (vErr) { vErr.textContent = ''; vErr.style.color = ''; }
    switchPayTab('paypal');
    return;
  }
  const errEl = document.getElementById('payVoucherError');
  if (errEl) { errEl.style.color = ''; errEl.textContent = (typeof t === 'function' && t('pay_err_insufficient')) || 'Saldo insufficiente'; }
}

// Chiamante Gemini: costruisce il contesto e apre il popup.
// Testo che spiega un totale piu' alto della somma delle righe: importo
// minimo fatturabile e, quando e' quello il motivo, credito mensile esaurito.
function _payMinNoteText(estimate, adjust){
  if (!(adjust > 0)) return '';
  const segs = [];
  if (estimate.quota_exhausted) {
    segs.push(_freeQuotaExhaustedText(
      "You have used up this month's free PREMIUM voice credit."));
    const _fq = estimate.free_quota || {};
    const _st = _freeQuotaStatusLine(
      (_fq.used_eur != null) ? _fq.used_eur : estimate.quota_used_eur,
      (_fq.limit_eur != null) ? _fq.limit_eur : estimate.quota_limit_eur);
    if (_st) segs.push(_st);
  } else if (estimate.free_cap_exceeded) {
    segs.push(_freeCapNote());
  }
  const min = Number(estimate.total_eur) || 0;
  const note = (window.t && t('pay_min_note', { min: min.toFixed(2) })) || '';
  segs.push((note && note !== 'pay_min_note') ? note
    : `Minimum billable amount €${min.toFixed(2)}: below it the payment fees would exceed the cost of the service.`);
  return segs.join(' ');
}

// Importo del TTS premium della stima: un solo motore e' attivo per volta.
function _premiumTtsEur(est){
  return ['gemini_eur','speechify_eur','voxcpm_eur','pocket_eur','fish_eur']
    .reduce((s,k)=>s+(Number(est&&est[k])||0),0);
}

// Testo i18n con <b>...</b> (solo quel tag) aggiunto a `el` come nodi DOM:
// la stringa porta anche valori calcolati, quindi niente innerHTML.
function _appendBoldText(el,s){
  String(s||'').split(/<\/?b>/).forEach((part,i)=>{
    if(!part)return;
    if(i%2){const b=document.createElement('b');b.textContent=part;el.appendChild(b);}
    else el.appendChild(document.createTextNode(part));
  });
}

// Stima di consegna per la card del costo e il modale di pagamento. Batch:
// dalla coda del worker (Pocket) o dalla durata tipica dei batch recenti
// (VoxCPM, delivery.batch) quando c'e', altrimenti l'avviso generico. Fast:
// parte subito, durata stimata dell'intera generazione
// (voxcpm_tts.estimate_completion). '' per gli altri motori.
function _batchDeliveryText(d){
  if(d&&typeof d.eta_s==='number'&&d.eta_s>0)
    return (t('pocket_delivery_eta')||'').replace('{eta}',fmtDur(d.eta_s/60));
  // Senza stima: VoxCPM ha un tetto all'attesa (max_s), Pocket no.
  return t(d&&d.batch?'voxcpm_batch_delivery_unknown':'pocket_delivery_unknown')||'';
}
function _deliveryText(est){
  if(Number(est&&est.pocket_eur)>0)
    return _batchDeliveryText(est.pocket_breakdown&&est.pocket_breakdown.delivery);
  const f=est&&est.voxcpm_breakdown&&est.voxcpm_breakdown.delivery;
  if(f&&f.batch)return _batchDeliveryText(f);
  if(f&&typeof f.eta_s==='number'&&f.eta_s>0)
    return (t('voxcpm_delivery_eta')||'').replace('{eta}',fmtDur(f.eta_s/60));
  return '';
}

// Libro sul Fast a pagamento e lo stesso libro piu' economico col batch
// (voxcpm_breakdown.batch_alt_eur, il dovuto calcolato dal server con la
// stessa voce): link breve che passa al batch, col perche' nel tooltip al
// passaggio del mouse. null se il batch non costa meno o non legge la voce.
function _batchSavingLink(data){
  const f=data&&data.voxcpm_breakdown;
  const alt=Number(f&&f.batch_alt_eur);
  if(!f||!f.delivery||f.delivery.batch||!(alt>0)||data.is_free)return null;
  if(!(alt<Number(data.total_eur)-0.005)||!_batchVoiceForCurrent())return null;
  const a=document.createElement('a');
  a.href='#';
  a.className='cost-batch-link';
  // Il prezzo con le sue parentesi resta intero: nella card stretta si va a
  // capo prima di lui («Risparmia con batch» / «(€3.05)»).
  const txt=_tOr('batch_saving_link','Save with batch (€{price})');
  // Ideogrammi esclusi: in cinese non ci sono spazi, e il gruppo
  // indivisibile sarebbe la frase intera.
  const m=/[^\s　-鿿]*\{price\}[^\s　-鿿]*/.exec(txt);
  if(m){
    a.appendChild(document.createTextNode(txt.slice(0,m.index)));
    const p=document.createElement('span');
    p.className='cost-batch-price';
    p.textContent=m[0].replace('{price}',alt.toFixed(2));
    a.appendChild(p);
    a.appendChild(document.createTextNode(txt.slice(m.index+m[0].length)));
  }else{
    a.textContent=txt;
  }
  const tip=document.createElement('span');
  tip.className='tooltip-content';
  tip.setAttribute('role','tooltip');
  tip.textContent=_tOr('batch_saving_note','Not in a hurry? You can spend even less');
  a.appendChild(tip);
  a.addEventListener('click',e=>{e.preventDefault();_switchToBatchModel();});
  return a;
}

// Posto del libro nella coda del modello batch (job["book_queue"] via SSE):
// testo per la riga di stato finche' il libro non e' di turno, '' dopo.
// Senza un'attesa stimata (nessun batch concluso da cui misurarla) resta
// l'avviso generico di coda. Durante il batch VoxCPM (state 'batch'): le
// parti pronte su quelle totali.
function _bookQueueText(q){
  if(!q||q.state==='active')return '';
  if(q.state==='batch'){
    if(!(Number(q.total)>0))return '';
    return (t('book_batch_progress')||'').replace('{done}',Number(q.done)||0)
      .replace('{total}',q.total);
  }
  if(typeof q.position!=='number')return '';
  if(!(Number(q.wait_s)>0))return t('book_queued')||'';
  return (t('book_queue_pos')||'').replace('{pos}',q.position)
    .replace('{wait}',fmtDur((Number(q.wait_s)||0)/60));
}

function openPaymentModal(estimate) {
  const _premium = _premiumTtsEur(estimate);
  const _adjust = Math.max(0, Math.round(((Number(estimate.total_eur)||0)
    - _premium - (Number(estimate.llm_eur)||0)) * 100) / 100);
  _openPayModalCtx({
    // Importo premium = engine attivo (Gemini, Speechify o VoxCPM, mutuamente
    // esclusivi: una sola voce premium selezionata). Usare solo gemini_eur
    // (o solo gemini+speechify) mostrerebbe "—" per le voci VoxCPM pur avendo
    // un totale a pagamento (Review finale, Important F2): /api/combined_estimate
    // somma anche voxcpm_eur nel totale addebitato.
    lines: [
      { labelKey: 'pay_premium_voices', amount: _premium },
      { labelKey: 'pay_text_ai_optimization', amount: estimate.llm_eur },
    ],
    total: estimate.total_eur,
    minAdjust: _adjust,
    minNote: [_payMinNoteText(estimate, _adjust), _deliveryText(estimate)]
      .filter(Boolean).join(' '),
    geminiAmount: _premium,
    voucherPurpose: 'gemini',
    // Voce attiva: il server verifica che il buono copra quel modello TTS.
    voucherVoice: (typeof getCurrentVoiceId === 'function') ? getCurrentVoiceId() : '',
    paypal: {
      endpoint: '/api/paypal_create_order_gemini',
      buildBody: () => {
        const _selLang = bookLangState.code || cl || '';
        // Parentesi lette: il prezzo PREMIUM e' sul testo letto, come nella stima.
        return { job_id: jobId, voice_id: (typeof getCurrentVoiceId === 'function') ? getCurrentVoiceId() : '', selected_chapters: (typeof _getSelectedChapterIndexes === 'function') ? _getSelectedChapterIndexes() : [], ai_opt_enabled: !!document.getElementById('aiToggle')?.checked, rate: document.getElementById('vr')?.value || '+0%', lang: _selLang, ...getParenFlags(), amount_eur: _payState.total };
      },
    },
    onConfirm: (token) => startCombinedGeneration(token),
  });
}

// True dopo onPayConfirm nella sessione modal corrente: distingue la chiusura
// post-conferma dall'annullo (X / Annulla). Reset a ogni _openPayModalCtx.
let _payConfirmed = false;

// ─── Auto-conferma post-pagamento ───
// Incassato il pagamento, l'unica azione rimasta e' Conferma: il bottone pulsa,
// mostra un countdown visibile e allo scadere si preme da solo. Evita i job
// pagati e mai avviati perche' l'utente non si accorge del bottone.
const PAY_AUTOCONFIRM_MS = 5000;
let _payAutoTimer = null;
function _payConfirmLabel(){ return (typeof t === 'function' && t('pay_confirm')) || 'Conferma'; }
function _disarmPayConfirm(){
  if (_payAutoTimer) { clearInterval(_payAutoTimer); _payAutoTimer = null; }
  const btn = document.getElementById('btnPayConfirm');
  if (!btn) return;
  btn.classList.remove('pay-armed');
  btn.style.removeProperty('--cd');
  btn.textContent = _payConfirmLabel();
}
// Flussi senza nulla da decidere dopo il pagamento (ctx.autoConfirm): la
// conferma si da' da sola, subito, invece di far guardare un countdown di
// cinque secondi a chi ha gia' pagato. Torna true se ha confermato lei.
function _payAfterPaid(){
  const btn = document.getElementById('btnPayConfirm');
  if (btn) btn.disabled = false;
  if (!(_payCtx && _payCtx.autoConfirm)) return false;
  onPayConfirm();
  return true;
}
function _armPayConfirm(){
  const btn = document.getElementById('btnPayConfirm');
  if (!btn) return;
  if (_payAutoTimer) { clearInterval(_payAutoTimer); _payAutoTimer = null; }
  btn.disabled = false;
  btn.classList.add('pay-armed');
  const deadline = Date.now() + PAY_AUTOCONFIRM_MS;
  const tick = () => {
    // Modale chiuso (X / Annulla) o token sparito: nessun auto-click.
    const modal = document.getElementById('geminiPayModal');
    if (!document.body.contains(btn) || (modal && modal.hidden) || !_payState.token) { _disarmPayConfirm(); return; }
    const left = deadline - Date.now();
    if (left <= 0) { _disarmPayConfirm(); onPayConfirm(); return; }
    const pct = Math.max(0, Math.min(100, (left / PAY_AUTOCONFIRM_MS) * 100));
    btn.style.setProperty('--cd', pct.toFixed(1) + '%');
    btn.textContent = _payConfirmLabel() + ' (' + Math.ceil(left / 1000) + ')';
  };
  tick();
  _payAutoTimer = setInterval(tick, 100);
}

function closePaymentModal() {
  _disarmPayConfirm();
  const modal = document.getElementById('geminiPayModal');
  if (modal) modal.hidden = true;
  // Chiusura senza conferma = annullo: notifica il flusso chiamante (una sola
  // volta). I contesti senza onCancel (premium/traduzione) non sono toccati.
  const ctx = _payCtx;
  if (ctx && !_payConfirmed && typeof ctx.onCancel === 'function') {
    _payCtx = null;
    ctx.onCancel();
  }
}

// ─────────── PayPal buttons in combined payment modal ───────────
let _paypalGeminiButtonsInstance = null;
// Anti doppio-addebito: true dopo un capture PayPal andato a buon fine nella
// sessione modal corrente. Blocca la creazione di un secondo ordine se l'utente
// ri-clicca il bottone PayPal invece di premere Conferma. Reset all'apertura del
// modal. Vedi incidente doppio pagamento K1Rpn (2026-07).
let _geminiPayCaptured = false;
function _payPaypalErr(msg){const e=document.getElementById('payPaypalError');if(e){e.style.color='';e.textContent=msg||''}}
var _payBusyNotice=false;  // true = errore 'server sovraccarico' gia' mostrato nel modale
var _payKeepNotice=false;  // true = messaggio gia' a schermo, onError non deve coprirlo

// Il server ha rifiutato l'importo perche' la quotazione non e' piu' valida
// (input cambiati o quote lock scaduto): rinfresca la stima e riallinea gli
// importi del modale, cosi' l'utente vede subito il nuovo totale.
async function _refreshQuoteInPayModal(serverAmount){
  // La chiave della cache non contiene il tempo: senza invalidarla
  // _doCombinedEstimate() ritornerebbe lo stesso importo appena rifiutato.
  _estimateCache.key=null;_estimateCache.value=null;
  try{await _doCombinedEstimate()}catch(e){}
  const est=_estimateCache&&_estimateCache.value;
  const tot=(est&&typeof est.total_eur==='number')?est.total_eur:(Number(serverAmount)||0);
  if(!(tot>0))return;
  const gem=est?_premiumTtsEur(est):tot;
  _payState.total=tot;_payState.gemini=gem;
  const gEl=document.getElementById('payLineGemini');
  if(gEl)gEl.textContent=(gem>0)?('€'+gem.toFixed(2)):'—';
  if(est){
    const llm=Number(est.llm_eur)||0;
    const lEl=document.getElementById('payLineLlm');
    if(lEl)lEl.textContent=(llm>0)?('€'+llm.toFixed(2)):'—';
  }
  const tEl=document.getElementById('payModalTotal');
  if(tEl)tEl.textContent='€'+tot.toFixed(2);
  _dropVoucherIfShort();
}
async function renderPaypalGeminiButtons(){
  const container=document.getElementById('paypalGeminiContainer');
  if(!container)return;
  container.innerHTML='';_payPaypalErr('');
  // Ingressi che non passano da estimate/generate (es. voce campionata da
  // /?vc=new) arrivano qui con llmConfig ai default: caricare la config.
  if(!llmConfig.paypalAvailable||!llmConfig.paypalClientId)await _loadLlmPaymentConfig();
  if(!llmConfig.paypalAvailable||!llmConfig.paypalClientId){_payPaypalErr((typeof t==='function'&&t('pay_paypal_unavailable'))||'PayPal non disponibile');return}
  try{await _loadPaypalSdk(llmConfig.paypalClientId)}catch(e){_payPaypalErr((typeof t==='function'&&t('pay_paypal_load_failed'))||'Caricamento PayPal fallito');return}
  if(typeof paypal==='undefined'||!window.paypal||!window.paypal.Buttons){_payPaypalErr((typeof t==='function'&&t('pay_paypal_unavailable'))||'PayPal non disponibile');return}
  if(_paypalGeminiButtonsInstance){try{_paypalGeminiButtonsInstance.close()}catch(e){}_paypalGeminiButtonsInstance=null}
  _paypalGeminiButtonsInstance=window.paypal.Buttons({
    style:{layout:'vertical',color:'gold',shape:'rect',label:'pay'},
    createOrder:async function(){
      // Anti doppio-addebito: se un capture è gia' andato a buon fine in questa
      // sessione, NON creare un secondo ordine. L'utente deve premere Conferma.
      if(_geminiPayCaptured){
        const _e=document.getElementById('payPaypalError');
        if(_e){_e.style.color='#27ae60';_e.textContent=(typeof t==='function'&&t('pay_paypal_captured'))||'Pagamento completato — clicca Conferma'}
        // onError non deve coprire l'avviso verde con un rosso "Errore PayPal".
        _payKeepNotice=true;
        _armPayConfirm();  // ri-arma il countdown: l'utente sta cercando il bottone
        throw new Error('payment already captured');
      }
      // Endpoint e body dal contesto del flusso corrente (_payCtx). Il server
      // ricalcola l'importo: il body è autoritativo solo per i parametri, non
      // per l'importo da addebitare.
      const _ep=(_payCtx&&_payCtx.paypal&&_payCtx.paypal.endpoint)||'/api/paypal_create_order_gemini';
      const _body=(_payCtx&&_payCtx.paypal&&typeof _payCtx.paypal.buildBody==='function')?_payCtx.paypal.buildBody():{job_id:jobId};
      const r=await fetch(_ep,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(_body)});
      const d=await r.json();
      if(d&&d.error_code==='maintenance'){
        // Servizio sospeso dall'admin: nessun ordine creato, nessun addebito.
        _payBusyNotice=true;
        _payPaypalErr((typeof t==='function'&&t('pay_maintenance'))||d.error);
        throw new Error('maintenance');
      }
      if(d&&d.error_code==='server_busy'){
        // Capacita` esaurita mentre il modale era aperto: nessun ordine creato.
        _payBusyNotice=true;
        _payPaypalErr((typeof t==='function'&&t('server_busy'))||d.error);
        throw new Error('server busy');
      }
      if(d&&d.error_code==='concurrent_optimize_limit'){
        // Un'ottimizzazione e' gia' in corso: nessun ordine creato, nessun addebito.
        _payBusyNotice=true;
        _payPaypalErr((typeof t==='function'&&t('llm_concurrent_limit'))||d.error);
        throw new Error('concurrent optimize limit');
      }
      if(d&&_VOICE_MODEL_ERR[d.error_code]){
        // Modello spento o non disponibile: nessun ordine creato, nessun addebito.
        _payBusyNotice=true;
        _payPaypalErr(_localizeErrCode(d.error_code));
        throw new Error(d.error_code);
      }
      if(d&&d.error_code==='price_changed'){
        // Quotazione non piu' valida: nessun ordine creato, nessun addebito.
        // Riallinea il modale e lascia decidere l'utente sul nuovo importo.
        await _refreshQuoteInPayModal(d.server_amount_eur);
        _payKeepNotice=true;
        _payPaypalErr((typeof t==='function'&&t('pay_price_updated'))||'The price has been updated — check the total and try again.');
        throw new Error('price changed');
      }
      if(!r.ok)throw new Error(d.error||'create failed');return d.order_id;
    },
    onApprove:async function(data,actions){
      try{
        const r=await fetch('/api/paypal_capture_order',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({order_id:data.orderID,job_id:(_payCtx&&_payCtx.paypal&&_payCtx.paypal.captureJobId)||jobId,ui_lang:cl})});
        const d=await r.json();
        if(d.error||!d.payment_token){
          // Capture rifiutata dall'emittente (INSTRUMENT_DECLINED): flusso
          // ufficiale PayPal -> actions.restart() riapre il checkout così
          // l'utente sceglie un'altra carta/metodo invece di restare bloccato.
          // UNFUNDED_PENDING: capture accettata da PayPal ma non finanziata
          // (eCheck) -> stesso trattamento del rifiuto emittente.
          if(d.paypal_issue==='UNFUNDED_PENDING'){
            // eCheck / addebito bancario: spiegazione dedicata (non e' un
            // rifiuto della banca, e' uno strumento non a compensazione
            // immediata) e riapertura del checkout quando possibile.
            _payPaypalErr((typeof t==='function'&&t('pay_paypal_unfunded'))||'This payment method (bank debit / eCheck) is not accepted: it takes days to clear and can be reversed by the bank. Please pay by card or with your PayPal balance.');
            if(d.retryable&&actions&&typeof actions.restart==='function')return actions.restart();
            return;
          }
          if(d.error_code==='maintenance'){
            // Ordine approvato ma NON catturato: PayPal lo lascia scadere.
            _payPaypalErr((typeof t==='function'&&t('pay_maintenance'))||d.error);
            return;
          }
          if(d.paypal_issue==='ALREADY_PAID'||d.error==='already_paid_for_job'){
            // Il job ha gia' un pagamento incassato e consumato: il secondo
            // ordine NON viene catturato (si auto-annulla, nessun addebito).
            // Senza questo ramo l'utente vedeva il codice grezzo
            // "already_paid_for_job" e il bottone Conferma restava disabilitato
            // (incidente 89eGMA9eVVgUxxVOA-fpuA).
            _payPaypalErr((typeof t==='function'&&t('pay_paypal_already_paid'))||'This audiobook has already been paid: no new charge has been made. If the previous generation was cancelled, use the refund voucher we emailed you (Voucher tab).');
            return;
          }
          if(d.retryable&&d.paypal_issue==='INSTRUMENT_DECLINED'&&actions&&typeof actions.restart==='function'){
            _payPaypalErr((typeof t==='function'&&t('pay_paypal_declined'))||'Payment declined — choose another card or payment method');
            return actions.restart();
          }
          _payPaypalErr(d.error||((typeof t==='function'&&t('pay_paypal_capture_failed'))||'Cattura pagamento fallita'));return}
        _geminiPayCaptured=true;  // capture ok: blocca ulteriori creazioni ordine
        _payState.token=d.payment_token;_payState.method='paypal';
        // Pagamento incassato: restare fermi sul modale non ha senso. Dove c'e'
        // ancora qualcosa da confermare il bottone si accende col countdown,
        // altrove la conferma parte da sola.
        const errEl=document.getElementById('payPaypalError');if(errEl){errEl.style.color='#27ae60';errEl.textContent=(typeof t==='function'&&t('pay_paypal_captured'))||'Pagamento completato — clicca Conferma'}
        if(!_payAfterPaid())_armPayConfirm();
      }catch(e){_payPaypalErr(((typeof t==='function'&&t('pay_paypal_error'))||'Errore PayPal: ')+(e.message||''))}
    },
    onError:function(err){
      // Il messaggio "server sovraccarico" e` gia' a schermo: non sovrascriverlo
      // con un generico errore PayPal.
      if(_payBusyNotice||_payKeepNotice){_payBusyNotice=false;_payKeepNotice=false;return}
      _payPaypalErr(((typeof t==='function'&&t('pay_paypal_error'))||'Errore PayPal: ')+(err&&err.message?err.message:''))},
    onCancel:function(){}
  });
  try{_paypalGeminiButtonsInstance.render('#paypalGeminiContainer')}catch(e){_payPaypalErr(((typeof t==='function'&&t('pay_paypal_error'))||'Errore PayPal: ')+(e.message||''))}
}

function switchPayTab(tab) {
  document.querySelectorAll('.pay-tab').forEach(el => {
    const on = (el.dataset.paytab === tab);
    el.classList.toggle('active', on);
    // role="tab": senza aggiornare aria-selected lo screen reader annuncia
    // sempre la tab di default del markup come selezionata.
    el.setAttribute('aria-selected', on ? 'true' : 'false');
  });
  const pv = document.getElementById('payPanelVoucher');
  if (pv) pv.hidden = (tab !== 'voucher');
  const pp = document.getElementById('payPanelPaypal');
  if (pp) pp.hidden = (tab !== 'paypal');
  if (tab === 'paypal' && typeof renderPaypalGeminiButtons === 'function') {
    renderPaypalGeminiButtons();
  }
}

// Ultima verifica del modale: { key, done }. La verifica parte al blur di
// entrambi i campi e il server ne concede 5 al minuto per IP: rifare quella
// appena fatta (stessi codice, email, voce, importo) brucia tentativi e
// finisce in un 429. Azzerata a ogni apertura del modale.
let _payVoucherCheck = null;

async function validateVoucherForPayment(opts) {
  const code = (document.getElementById('geminiPayVoucherCode')?.value || '').trim();
  const email = (document.getElementById('geminiPayVoucherEmail')?.value || '').trim();
  const errEl = document.getElementById('payVoucherError');
  if (!errEl) return;
  const voice = (_payCtx && _payCtx.voucherVoice) || '';
  const key = [code.toUpperCase(), email.toLowerCase(), voice, _payState.total].join('|');
  // Stessa verifica gia' fatta o in corso: il messaggio a schermo e' gia' il suo.
  if (code && email && _payVoucherCheck && _payVoucherCheck.key === key) return;
  errEl.style.color = '';
  errEl.textContent = '';
  if (!code || !email) {
    errEl.textContent = (typeof t === 'function' && t('pay_err_empty')) || 'Inserisci codice e email';
    return;
  }
  const check = { key };
  _payVoucherCheck = check;
  // Combinazione nuova: il buono verificato prima non vale piu' come token.
  if (_payState.method === 'voucher') {
    _payState.token = null; _payState.method = null;
    _disarmPayConfirm();
    const btn = document.getElementById('btnPayConfirm');
    if (btn) btn.disabled = true;
  }
  try {
    const r = await fetch('/api/voucher_validate', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ code, email, purpose: (_payCtx && _payCtx.voucherPurpose) || 'gemini', voice, amount_eur: _payState.total }),
    });
    const d = await r.json();
    if (_payVoucherCheck !== check) return;  // superata da una verifica piu' recente
    if (r.status === 429 || /^rate_limit|^email_locked/.test(d.reason || '')) {
      // Limite tentativi: si potra' riprovare la stessa combinazione.
      _payVoucherCheck = null;
      const s = Math.max(1, Math.ceil(Number(d.retry_after) || 60));
      errEl.textContent = (typeof t === 'function' && t('pay_err_rate_limit', { s })) || `Troppi tentativi: riprova fra ${s} secondi`;
      return;
    }
    if (!d.valid) {
      const map = {
        not_found: (typeof t === 'function' && t('pay_err_voucher_not_found')) || 'Buono non trovato',
        email_mismatch: (typeof t === 'function' && t('pay_err_email_mismatch')) || 'Email non corrispondente',
        revoked: (typeof t === 'function' && t('pay_err_revoked')) || 'Buono revocato',
        insufficient: (typeof t === 'function' && t('pay_err_insufficient')) || 'Saldo insufficiente',
        expired: (typeof t === 'function' && t('pay_err_expired')) || 'Buono scaduto',
        used: (typeof t === 'function' && t('pay_err_used')) || 'Buono già utilizzato',
        not_applicable: (typeof t === 'function' && t('pay_err_not_applicable')) || 'Buono non valido per questo servizio',
        account_only: (typeof t === 'function' && t('pay_err_account_only')) || 'This voucher belongs to another account',
      };
      errEl.textContent = map[d.reason] || ((typeof t === 'function' && t('pay_err_unknown')) || 'Errore validazione');
      return;
    }
    _payState.token = code;
    _payState.method = 'voucher';
    _payState.voucherRemaining = Number(d.remaining_eur) || 0;
    // Memorizza l'email del voucher per precompilare (senza registrarla) il box
    // di notifica durante la generazione: l'utente la conferma esplicitamente.
    lastVoucherEmail = email;
    try { localStorage.setItem('abm_v_email', email); } catch (e) {}
    errEl.style.color = '#27ae60';
    const rem = (typeof d.remaining_eur === 'number') ? d.remaining_eur.toFixed(2) : '0.00';
    // Buono proposto dall'account: il saldo lo distingue dagli altri buoni
    // dell'utente (i codici PROMO si somigliano tutti).
    errEl.textContent = (code.toUpperCase() === (_payState.suggested || '').toUpperCase())
      ? ((typeof t === 'function' && t('pay_ok_suggested', { rem })) || `Buono del tuo account, saldo disponibile €${rem}`)
      : ((typeof t === 'function' && t('pay_ok_remaining')) || 'Saldo disponibile') + ` €${rem}`;
    if (opts && opts.noAutoConfirm) {
      const btn = document.getElementById('btnPayConfirm');
      if (btn) btn.disabled = false;
    } else {
      _payAfterPaid();
    }
  } catch (e) {
    if (_payVoucherCheck === check) _payVoucherCheck = null;
    errEl.textContent = (typeof t === 'function' && t('pay_err_network')) || 'Errore di rete';
  }
}

function onPayConfirm() {
  _disarmPayConfirm();  // click manuale: ferma il countdown di auto-conferma
  if (!_payState.token) return;
  const _cb = _payCtx && _payCtx.onConfirm;
  const _tok = _payState.token;
  _payConfirmed = true;  // la close che segue NON deve scattare come annullo
  closePaymentModal();
  if (typeof _cb === 'function') _cb(_tok);
}

// ═══════════════════ PREVIEW AUDIO ═══════════════════
let _prevLoading=false, _previewGenerated=false;
// Firma dell'anteprima attualmente caricata nel player (voce|rate|stile)
// e set delle firme già generate in questa sessione (cache-hit lato server garantito).
let _currentPreviewSig=null;
const _knownPreviewSigs=new Set();

function _isGeminiVoiceId(v){return typeof v==='string' && v.startsWith('gemini:');}
function _isSpeechifyVoiceId(v){return typeof v==='string' && v.startsWith('speechify:');}

// Catalogo accenti per lingua (mirror di gemini_tts.ACCENT_VARIANTS lato backend).
// Ogni voce: [code, i18nKey]. Il primo e' il default. Solo le lingue qui elencate
// hanno un dropdown; le altre vengono comunque ancorate lato server al loro
// accento di default. Mantenere allineato col backend.
const _ACCENT_CATALOG={
  en:[['us','accent_en_us'],['gb','accent_en_gb'],['au','accent_en_au'],['in','accent_en_in']],
  es:[['es','accent_es_es'],['419','accent_es_419']],
  pt:[['br','accent_pt_br'],['pt','accent_pt_pt']],
  fr:[['fr','accent_fr_fr'],['ca','accent_fr_ca']],
  zh:[['cn','accent_zh_cn'],['tw','accent_zh_tw']],
  de:[['de','accent_de_de'],['at','accent_de_at'],['ch','accent_de_ch']],
  ar:[['eg','accent_ar_eg'],['sa','accent_ar_sa'],['ae','accent_ar_ae']]
};

// Lingua TTS premium corrente = lingua del libro, normalizzata a 2 lettere.
function _premiumLang(){
  return bookLangState.code;
}

// Valore accento selezionato (solo se il dropdown e' visibile). '' = default lato server.
function _getAccentVariant(){
  const row=document.getElementById('geminiAccentRow');
  if(!row||row.hidden)return '';
  const sel=document.getElementById('geminiAccent');
  return (sel&&sel.value?sel.value:'').trim();
}

// Popola e mostra/nasconde il dropdown accento. Visibile solo per voci Gemini
// premium su lingue con >1 variante. Preserva la scelta utente se ancora valida.
function _updateAccentDropdown(){
  const row=document.getElementById('geminiAccentRow');
  const sel=document.getElementById('geminiAccent');
  if(!row||!sel)return;
  const isGem=_isGeminiVoiceId((typeof getCurrentVoiceId==='function')?getCurrentVoiceId():'');
  const opts=isGem?_ACCENT_CATALOG[_premiumLang()]:null;
  if(!opts||opts.length<2){
    // Lingua senza varianti d'accento (es. Italiano): nascondi E svuota il
    // select, così non resta l'accento della lingua precedente nel DOM e
    // _getAccentVariant non puo' restituire un valore stantio.
    row.hidden=true;
    sel.innerHTML='';
    sel.value='';
    return;
  }
  const prev=sel.value;
  sel.innerHTML='';
  for(const pair of opts){
    const o=document.createElement('option');
    o.value=pair[0];
    o.textContent=t(pair[1]);
    sel.appendChild(o);
  }
  if(prev&&opts.some(p=>p[0]===prev))sel.value=prev;
  row.hidden=false;
  sel.onchange=()=>{_onPreviewParamsChanged();};
}

function _getSelectedChaptersKey(){
  try{
    const sel=(typeof _getSelectedChapterIndexes==='function')?_getSelectedChapterIndexes():[];
    return sel.slice().sort((a,b)=>a-b).join(',');
  }catch(_){return '';}
}

function _getPreviewSig(){
  const voice=(typeof getCurrentVoiceId==='function')?getCurrentVoiceId():'';
  const rate=document.getElementById('vr')?.value||'+0%';
  const style=_isGeminiVoiceId(voice)
    ? ((document.getElementById('geminiStyle')?.value||'').trim().slice(0,200))
    : '';
  const accent=_isGeminiVoiceId(voice)?_getAccentVariant():'';
  return voice+'|'+rate+'|'+style+'|'+accent+'|'+_getSelectedChaptersKey();
}

function _buildPreviewUrl(){
  const voice=getCurrentVoiceId();
  const rate=document.getElementById('vr').value;
  const style=_isGeminiVoiceId(voice)
    ? ((document.getElementById('geminiStyle')?.value||'').trim().slice(0,200))
    : '';
  // Lingua del libro: il backend la usa per il rate sample empirico
  // (gemini_tts_rate_log) cosi' i campioni vengono raggruppati per lingua
  // REALE della voce.
  const _selLang=bookLangState.code||'';
  // Voce campionata nello studio: nell'URL l'id `vc_...` della voce, mai il
  // token (segreto: la query string finisce nei log di accesso).
  const _cm=/^fish:mine:(.+)$/.exec(voice||'');
  const _clone=_cm?((voices&&voices._mine)||[]).find(m=>(m.voice_id||'').split(':').pop()===_cm[1]):null;
  let u='/api/preview_audio/'+bookData.job_id
    +'?voice='+encodeURIComponent(voiceForUrl(voice))
    +'&rate='+encodeURIComponent(rate);
  if(_clone)u+='&clone='+encodeURIComponent(_clone.id);
  if(style)u+='&style='+encodeURIComponent(style);
  if(_selLang)u+='&lang='+encodeURIComponent(_selLang);
  const accent=_isGeminiVoiceId(voice)?_getAccentVariant():'';
  if(accent)u+='&accent='+encodeURIComponent(accent);
  const _pf=getParenFlags();
  // Sempre espliciti: senza parametro il server applica il suo default (tonde lette).
  u+='&read_round_parens='+(_pf.read_round_parens?'1':'0');
  u+='&read_square_brackets='+(_pf.read_square_brackets?'1':'0');
  const sel=(typeof _getSelectedChapterIndexes==='function')?_getSelectedChapterIndexes():[];
  sel.forEach(i=>{u+='&selected_chapters='+encodeURIComponent(i);});
  return u;
}

function _updatePreviewBtn(){
  const btn=document.getElementById('btnPrev');
  if(!btn)return;
  // Su VoxCPM l'anteprima non esiste: si ascolta il campione (§5.2), e
  // /api/preview risponde 400 per queste voci. Spegnere il bottone evita
  // all'utente un errore per una funzione che gli e' stata sostituita.
  // Lo studio (Fish S3) invece l'anteprima contestuale ce l'ha.
  const sez=document.getElementById('previewSection');
  const _pvId=getCurrentVoiceId();
  const vox=_isCatalogVoiceId(_pvId)&&!_isFishVoiceId(_pvId);
  if(sez)sez.hidden=vox;
  if(vox){btn.disabled=true;btn.classList.remove('loading');return;}
  const ok=!!(bookData&&bookData.preview_text&&!generating&&!jobDone);
  btn.disabled=!ok;
  btn.classList.remove('loading');
  const txt=document.getElementById('prevTxt');
  if(txt)txt.textContent=t(_previewGenerated?'btn_regen_preview':'btn_gen_preview');
}

// Chiamato quando un parametro che influisce sull'anteprima cambia
// (voce, modello, velocità, stile). Decide se:
//  - non fare nulla (firma invariata)
//  - mostrare direttamente il player con audio cached (firma già generata)
//  - nascondere il player e riabilitare il bottone Rigenera (firma nuova)
function _onPreviewParamsChanged(){
  if(!bookData||!bookData.preview_text)return;
  const newSig=_getPreviewSig();
  if(newSig===_currentPreviewSig)return;
  _dismissPreviewPromo();
  const audio=document.getElementById('previewAudioWiz');
  const wrap=document.getElementById('previewAudioWrap');
  const btn=document.getElementById('btnPrev');
  if(_knownPreviewSigs.has(newSig)){
    // Anteprima già in cache lato server: carica direttamente nel player.
    if(audio){audio.src=_buildPreviewUrl();audio.load();}
    _setPreviewBlob(null);
    if(wrap)wrap.classList.add('visible');
    _currentPreviewSig=newSig;
    _previewGenerated=true;
    _updatePreviewBtn();
    if(btn)btn.disabled=true;
  } else {
    // Nuova combinazione: nascondi player, abilita "Rigenera anteprima".
    if(audio){audio.pause();audio.removeAttribute('src');audio.load();}
    _setPreviewBlob(null);
    if(wrap)wrap.classList.remove('visible');
    _currentPreviewSig=null;
    _updatePreviewBtn();
    if(btn)btn.disabled=!(bookData&&bookData.preview_text&&!generating&&!jobDone);
  }
}

// URL blob dell'anteprima nel player: si revoca solo quando il player cambia
// sorgente o si svuota. Revocarlo al canplay (com'era) rompeva l'ascolto:
// Chrome legge l'MP3 a pezzi e, a meta' clip, il demuxer trovava il blob
// gia' revocato (PIPELINE_ERROR_READ), l'audio si fermava e l'onerror
// nascondeva il player con "Errore generazione anteprima".
let _previewBlobUrl=null;
function _setPreviewBlob(url){
  if(_previewBlobUrl&&_previewBlobUrl!==url){
    try{URL.revokeObjectURL(_previewBlobUrl);}catch(_){}
  }
  _previewBlobUrl=url||null;
}

function _resetPreviewState(){
  _dismissPreviewPromo();
  _previewGenerated=false;
  _currentPreviewSig=null;
  const wrap=document.getElementById('previewAudioWrap');
  if(wrap)wrap.classList.remove('visible');
  const audio=document.getElementById('previewAudioWiz');
  if(audio){audio.pause();audio.removeAttribute('src');audio.load();}
  _setPreviewBlob(null);
  _updatePreviewBtn();
  // Re-enable button
  const btn=document.getElementById('btnPrev');
  if(btn)btn.disabled=false;
  _prevLoading=false;
}

function previewStop(){
  _dismissPreviewPromo();
  _prevLoading=false;
  _previewGenerated=false;
  const audio=document.getElementById('previewAudioWiz');
  if(audio){audio.pause();audio.removeAttribute('src');audio.load();}
  _setPreviewBlob(null);
  const wrap=document.getElementById('previewAudioWrap');
  if(wrap)wrap.classList.remove('visible');
  _updatePreviewBtn();
}

// ══════ Fumetto PREMIUM durante l'ascolto dell'anteprima ══════
// Chi sta ascoltando l'anteprima con una voce gratuita e' nell'unico momento
// in cui il confronto con le voci a pagamento ha senso: la bolla esce al play
// e, se cliccata, porta sulla tab PREMIUM. Cap: una volta al giorno e mai dopo
// che l'utente ha gia' aperto la tab (stessa nozione di "discovered" del
// coachmark sulla tab-bar), cosi' la promozione non diventa rumore.
const _PREVIEW_PROMO_KEY='abm_preview_promo_day';

function _previewPromoEligible(){
  if(!wizardState||wizardState.audioTab!=='standard')return false;
  if(!_premiumTabAvailable())return false;
  if(_premiumHintLoad().discovered)return false;
  try{if(localStorage.getItem(_PREVIEW_PROMO_KEY)===_premiumHintToday())return false;}catch(e){}
  return true;
}

function _maybeShowPreviewPromo(){
  const coach=document.getElementById('previewPremiumCoach');
  if(!coach||!coach.hidden)return;
  if(!_previewPromoEligible())return;
  coach.hidden=false;
  try{localStorage.setItem(_PREVIEW_PROMO_KEY,_premiumHintToday());}catch(e){}
}

function _dismissPreviewPromo(){
  const coach=document.getElementById('previewPremiumCoach');
  if(coach)coach.hidden=true;
}

function _previewPromoGo(){
  _dismissPreviewPromo();
  const audio=document.getElementById('previewAudioWiz');
  if(audio)audio.pause();
  switchAudioTab('premium');
}

async function previewRead(){
  if(_prevLoading)return;
  if(!bookData||!bookData.preview_text)return;

  _prevLoading=true;
  const btn=document.getElementById('btnPrev');
  const prevTxt=document.getElementById('prevTxt');
  const _origTxt=prevTxt?prevTxt.textContent:'';
  btn.disabled=true;
  btn.classList.add('loading');
  if(prevTxt)prevTxt.textContent=t('prev_loading')||'Generazione anteprima in corso…';
  const _restoreBtn=()=>{btn.classList.remove('loading');if(prevTxt)prevTxt.textContent=_origTxt;};

  // Hide previous player if any
  const wrap=document.getElementById('previewAudioWrap');
  if(wrap)wrap.classList.remove('visible');

  const voice=getCurrentVoiceId();
  const audio=document.getElementById('previewAudioWiz');
  const _sigAtRequest=_getPreviewSig();
  const url=_buildPreviewUrl();

  // Voci Gemini e studio (Fish S3): prefetch via fetch() per intercettare 429
  // (cap superato), 503 (non configurato, quota del giorno) e 502.
  if(_isGeminiVoice(voice)||_isFishVoiceId(voice)){
    // Client-side timeout via AbortController, model-aware.
    // Catena server: HTTP provider -> wrapper ThreadPoolExecutor -> handler.
    // Il wrapper per modello arriva da /api/voices (_gemini.preview_timeout_ms,
    // gia' comprensivo dei 5 s di margine): senza il margine il client
    // abortiva mentre il server stava completando con successo.
    const _ctrl=new AbortController();
    const _mkPrev=(voice.split(':')[1]||'');
    const _toMap=(window._geminiPreviewTimeouts||{});
    const _toMs = _toMap[_mkPrev] || 35000;
    const _toHandle=setTimeout(()=>{try{_ctrl.abort();}catch(_){}},_toMs);
    try{
      const r=await fetch(url,{signal:_ctrl.signal});
      clearTimeout(_toHandle);
      if(r.status===429){
        const data=await r.json().catch(()=>({}));
        const minutes=Math.ceil((data.reset_in_seconds||0)/60);
        const msg=t('gemini_preview_cap_exceeded')
          .replace('{n}',data.used||0).replace('{cap}',data.cap||5).replace('{min}',minutes);
        alert(msg);
        _prevLoading=false;btn.disabled=false;_restoreBtn();
        return;
      }
      if(r.status===503){
        // 503 ha 3 sotto-casi distinti:
        // - code=quota_exhausted: RPD server-wide per il modello -> suggerisci altro modello
        // - code=budget_exceeded: budget EUR daily -> suggerisci voci Standard
        // - default (no code): servizio non configurato (env mancanti)
        const data=await r.json().catch(()=>({}));
        const c=data && data.code;
        if(c==='quota_exhausted'){
          alert((data && data.error)||t('gemini_quota_exhausted')||'Il modello voci PREMIUM ha raggiunto il limite giornaliero. Riprova piu` tardi o seleziona un modello differente.');
        }else if(c==='preview_unavailable'){
          // Studio: nessun modello delle anteprime risponde. can_generate: il
          // libro ha ancora un ripiego, quindi si puo' provare a generarlo.
          alert(t(data.can_generate?'preview_unavailable_can_generate':'preview_unavailable'));
        }else if(c==='budget_exceeded'){
          alert((data && data.error)||t('gemini_budget_exceeded')||'Le voci PREMIUM hanno raggiunto il budget giornaliero. Riprova piu` tardi o seleziona una voce Standard.');
        }else{
          alert(t('gemini_not_configured'));
        }
        _prevLoading=false;btn.disabled=false;_restoreBtn();
        return;
      }
      // 502 con code=empty_response: il modello ha risposto ma senza audio
      // (finish_reason=OTHER tipicamente, instabilita` model-specific
      // su combo voce/rate/lingua). Suggeriamo retry o cambio voce/modello
      // perche` lo stesso payload sullo stesso modello tende a restituire
      // lo stesso esito (non e` transient di rete).
      if(r.status===502){
        const data=await r.json().catch(()=>({}));
        if(data && data.code==='empty_response'){
          const reason=data.finish_reason||'unknown';
          const tmpl=t('gemini_empty_response')||'Il modello TTS non ha prodotto audio (motivo: {reason}). Riprova o seleziona una voce o un modello differente.';
          alert(tmpl.replace('{reason}',reason));
        }else{
          alert((data && data.error) || t('prev_error'));
        }
        _prevLoading=false;btn.disabled=false;_restoreBtn();
        return;
      }
      // 504: timeout server-side (il servizio TTS non ha risposto entro 30s).
      // Tipicamente indica overload temporaneo del modello: invito a retry.
      if(r.status===504){
        alert(t('gemini_timeout')||'Il servizio TTS impiega troppo tempo a rispondere. Riprova tra qualche secondo o seleziona una voce differente.');
        _prevLoading=false;btn.disabled=false;_restoreBtn();
        return;
      }
      if(!r.ok){
        // Tentativo di parse JSON per estrarre error message strutturato.
        const data=await r.json().catch(()=>({}));
        _prevLoading=false;btn.disabled=false;_restoreBtn();
        alert((data && data.error) || t('prev_error'));
        return;
      }
      const blob=await r.blob();
      const blobUrl=URL.createObjectURL(blob);
      audio.oncanplay=()=>{
        _prevLoading=false;
        _restoreBtn();
        btn.disabled=true;
        _previewGenerated=true;
        _currentPreviewSig=_sigAtRequest;
        _knownPreviewSigs.add(_sigAtRequest);
        _updatePreviewBtn();
        if(wrap)wrap.classList.add('visible');
        previewListened=true;
        audio.oncanplay=null;
      };
      audio.onerror=()=>{
        if(audio.error&&audio.error.code===audio.MEDIA_ERR_ABORTED)return;
        _prevLoading=false;
        _restoreBtn();
        btn.disabled=false;
        if(wrap)wrap.classList.remove('visible');
        alert(t('prev_error'));
      };
      audio.src=blobUrl;
      _setPreviewBlob(blobUrl);
      audio.load();
      return;
    }catch(err){
      clearTimeout(_toHandle);
      console.error('[gemini-preview] fetch error:',err);
      _prevLoading=false;btn.disabled=false;_restoreBtn();
      // AbortError = timeout client-side (25s). Mostriamo il messaggio
      // timeout invece di generico prev_error: l'utente capisce che il
      // problema e` lentezza del servizio, non un suo errore.
      if(err && err.name==='AbortError'){
        alert(t('gemini_timeout')||'Il servizio TTS impiega troppo tempo a rispondere. Riprova tra qualche secondo o seleziona una voce differente.');
      }else{
        alert(t('prev_error'));
      }
      return;
    }
  }

  audio.oncanplay=()=>{
    _prevLoading=false;
    _restoreBtn();
    btn.disabled=true;
    _previewGenerated=true;
    _currentPreviewSig=_sigAtRequest;
    _knownPreviewSigs.add(_sigAtRequest);
    _updatePreviewBtn();
    if(wrap)wrap.classList.add('visible');
    previewListened=true;
    audio.oncanplay=null;
  };
  audio.onerror=()=>{
    if(audio.error&&audio.error.code===audio.MEDIA_ERR_ABORTED)return;
    _prevLoading=false;
    _restoreBtn();
    btn.disabled=false;
    if(wrap)wrap.classList.remove('visible');
    alert(t('prev_error'));
  };

  audio.src=url;
  _setPreviewBlob(null);
  audio.load();
}

// ═══════════════════ PREVIEW (Book info - Step 3) ═══════════════════
function fillPreview(d){
  // Panel 2: book info bar
  document.getElementById('bkT').textContent=d.title;
  document.getElementById('bkA').textContent=d.author?(t('by')+' '+d.author):'';
  const coverImg=document.getElementById('bkCover');
  const coverPlaceholder=document.getElementById('coverPlaceholder');
  console.log('[cover] has_cover='+d.has_cover+', job_id='+d.job_id);
  if(d.has_cover&&d.job_id){
    coverImg.src='/api/cover/'+d.job_id;
    coverImg.style.display='';
    if(coverPlaceholder)coverPlaceholder.style.display='none';
    coverImg.onload=function(){console.log('[cover] loaded OK: '+this.naturalWidth+'x'+this.naturalHeight)};
    coverImg.onerror=function(){console.log('[cover] load FAILED');this.style.display='none';if(coverPlaceholder)coverPlaceholder.style.display=''};
  }else{coverImg.style.display='none';coverImg.src='';if(coverPlaceholder)coverPlaceholder.style.display=''}
  // Stats in book info bar
  const chCount=document.getElementById('bookChCount');
  if(chCount)chCount.textContent=d.total_chapters+' '+(d.total_chapters===1?(t('sum_c')||'chapter'):(t('sum_cs')||'chapters'));
  const totalChars=document.getElementById('bookTotalChars');
  if(totalChars)totalChars.textContent=(d.total_words||0).toLocaleString()+' '+(t('sum_w')||'words');
  const bookLangEl=document.getElementById('bookLang');
  if(bookLangEl&&d.language)bookLangEl.textContent=d.language.toUpperCase();
  else if(bookLangEl)bookLangEl.textContent='';

  const smC=document.getElementById('smC');if(smC)smC.textContent=d.total_chapters;
  const smW=document.getElementById('smW');if(smW)smW.textContent=(d.total_words||0).toLocaleString();
  const smD=document.getElementById('smD');if(smD)smD.textContent=fmtDur(d.estimated_minutes);
  const selTot=document.getElementById('selTot');if(selTot)selTot.textContent=d.total_chapters;

  // Build chapter rows as divs + populate old #chl table for backward compat
  const rows=document.getElementById('chapterRows');
  const chl=document.getElementById('chl');
  if(rows)rows.innerHTML='';
  if(chl)chl.innerHTML='';
  for(const ch of d.chapters){
    // New wizard chapter rows
    if(rows){
      const row=document.createElement('div');
      row.className='chapter-row';
      row.dataset.idx=ch.index;
      row.dataset.words=ch.words;
      row.dataset.mins=ch.estimated_minutes;
      const cb=document.createElement('input');
      cb.type='checkbox';cb.checked=true;cb.dataset.idx=ch.index;
      cb.addEventListener('change',()=>{row.classList.toggle('unchecked',!cb.checked);updateSelection()});
      const num=document.createElement('span');
      num.className='ch-num';num.textContent=ch.index+'.';
      const title=document.createElement('span');
      title.className='ch-title';title.textContent=ch.title.substring(0,60);
      const chars=document.createElement('span');
      chars.className='ch-chars';chars.textContent=fmtDur(ch.estimated_minutes);
      row.appendChild(cb);row.appendChild(num);row.appendChild(title);row.appendChild(chars);
      row.addEventListener('click',e=>{if(e.target.tagName==='INPUT')return;cb.checked=!cb.checked;row.classList.toggle('unchecked',!cb.checked);updateSelection()});
      rows.appendChild(row);
    }
    // Old #chl table (backward compat for selection queries)
    if(chl){
      const tr=document.createElement('tr');
      tr.dataset.idx=ch.index;
      tr.dataset.words=ch.words;
      tr.dataset.mins=ch.estimated_minutes;
      const selTd=document.createElement('td');
      selTd.className='col-sel';
      const tcb=document.createElement('input');
      tcb.type='checkbox';tcb.checked=true;tcb.dataset.idx=ch.index;
      tcb.addEventListener('change',()=>{tr.classList.toggle('unchecked',!tcb.checked);updateSelection()});
      selTd.appendChild(tcb);
      tr.innerHTML='<td><span class="cn">'+ch.index+'.</span>'+esc(ch.title.substring(0,60))+'</td><td>'+ch.words.toLocaleString()+'</td><td>'+fmtDur(ch.estimated_minutes)+'</td>';
      tr.insertBefore(selTd,tr.firstChild);
      tr.addEventListener('click',e=>{if(e.target.tagName==='INPUT')return;tcb.checked=!tcb.checked;tr.classList.toggle('unchecked',!tcb.checked);updateSelection()});
      chl.appendChild(tr);
    }
  }
  // Master checkbox
  const chAll=document.getElementById('chAll');
  if(chAll)chAll.checked=true;
  updateSelection();
  _updateVoiceChip();
}

function updateSelection(){
  // Clear any stale selection error (too large, no chapters): the user is changing the
  // selection in response to it, so the previous message is no longer relevant.
  ['s3err','p2info'].forEach(id=>{const el=document.getElementById(id);if(el)el.innerHTML=''});
  let boxes=document.querySelectorAll('#chl .col-sel input[type=checkbox]');
  if(!boxes.length)boxes=document.querySelectorAll('#chapterRows .chapter-row input[type=checkbox]');
  let cnt=0,words=0,mins=0;
  boxes.forEach(cb=>{
    if(cb.checked){cnt++;const row=cb.closest('tr')||cb.closest('.chapter-row');words+=parseInt(row.dataset.words||0);mins+=parseFloat(row.dataset.mins||0)}
  });
  // Update wizard counter
  const selCnt=document.getElementById('selCnt');if(selCnt)selCnt.textContent=cnt;
  const selectedCount=document.getElementById('selectedCount');
  if(selectedCount)selectedCount.innerHTML='<b>'+cnt+'</b> <span data-t="sel_selected">'+t('sel_selected')+'</span>';

  // Selection bar
  const selBar=document.getElementById('selBar');if(selBar)selBar.classList.add('vis');
  document.querySelectorAll('#chl .col-sel').forEach(td=>td.style.display='');
  document.querySelectorAll('#chl tr').forEach(tr=>tr.style.cursor='pointer');

  // Update summary to reflect selection
  const smC=document.getElementById('smC');if(smC)smC.textContent=cnt+' / '+(bookData?bookData.total_chapters:boxes.length);
  const smW=document.getElementById('smW');if(smW)smW.textContent=words.toLocaleString();
  const smD=document.getElementById('smD');if(smD)smD.textContent=fmtDur(mins);

  // Sync wizard chapter rows with their checkboxes
  document.querySelectorAll('#chapterRows .chapter-row').forEach(row=>{
    const wizardCb=row.querySelector('input[type=checkbox]');
    if(wizardCb)row.classList.toggle('unchecked',!wizardCb.checked);
  });

  // Master checkbox state
  const all=boxes.length;
  const master=document.getElementById('chAll');
  if(master){master.checked=cnt===all;master.indeterminate=cnt>0&&cnt<all}
  // Disable generate buttons if none selected
  const btnGenerate=document.getElementById('btnGenerate');
  if(btnGenerate)btnGenerate.disabled=(cnt===0);
  const btnGoToGenerate=document.getElementById('btnGoToGenerate');
  if(btnGoToGenerate)btnGoToGenerate.disabled=(cnt===0);
  const btnGoToAudio=document.getElementById('btnGoToAudio');
  if(btnGoToAudio)btnGoToAudio.disabled=(cnt===0);
  // Reset AI optimization on chapter selection change — cost estimate must be recomputed
  if(aiOptEnabled){
    const aiToggle=document.getElementById('aiToggle');
    if(aiToggle)aiToggle.checked=false;
    toggleAIOptimization();
  }
  _updateAiOptUI();
  if(typeof requestCombinedEstimate==='function')requestCombinedEstimate();
  // L'anteprima è estratta dai capitoli selezionati: invalida la cache lato client.
  if(typeof _onPreviewParamsChanged==='function')_onPreviewParamsChanged();
}

function _getAllCheckboxes(){let cbs=document.querySelectorAll('#chl .col-sel input[type=checkbox]');if(!cbs.length)cbs=document.querySelectorAll('#chapterRows .chapter-row input[type=checkbox]');return cbs}
function _getSelectedChapterIndexes(){const idxs=[];_getAllCheckboxes().forEach(cb=>{if(cb.checked)idxs.push(parseInt(cb.dataset.idx))});return idxs}
function _allSelectedOptimized(){const sel=_getSelectedChapterIndexes();if(!sel.length)return false;return sel.every(idx=>optimizedChapters.includes(idx))}
function chSelAll(){_getAllCheckboxes().forEach(cb=>{cb.checked=true;const row=cb.closest('tr')||cb.closest('.chapter-row');if(row)row.classList.remove('unchecked')});updateSelection()}
function chSelNone(){_getAllCheckboxes().forEach(cb=>{cb.checked=false;const row=cb.closest('tr')||cb.closest('.chapter-row');if(row)row.classList.add('unchecked')});updateSelection()}
function chSelInvert(){_getAllCheckboxes().forEach(cb=>{cb.checked=!cb.checked;const row=cb.closest('tr')||cb.closest('.chapter-row');if(row)row.classList.toggle('unchecked',!cb.checked)});updateSelection()}
function chMasterToggle(){const v=document.getElementById('chAll').checked;_getAllCheckboxes().forEach(cb=>{cb.checked=v;const row=cb.closest('tr')||cb.closest('.chapter-row');if(row)row.classList.toggle('unchecked',!v)});updateSelection()}

// ═══════════════════ TRANSLATE WIZARD ═══════════════════
function _rememberLastLang(code){
  // Memorizza l'ultima lingua usata (avvio generazione audio o traduzione)
  // per la preselezione del target traduzione (spec 2026-06-07).
  const c=String(code||'').toLowerCase().split('-')[0];
  if(!/^[a-z]{2,3}$/.test(c))return;
  try{localStorage.setItem('abm_last_lang',c)}catch(e){}
}
function goToTranslate(){
  if(!jobId||generating)return;
  if(!_translateAvailable){showErr('p2info',t('tr_unavailable')||'Translation not available on this server');return}
  if(_getSelectedChapterIndexes().length===0){showErr('p2info',t('sel_err_none')||'Select at least one chapter');return}
  wizMode='translate';
  trPaymentToken=null;
  _trFillLangSelects();
  _trPrefillOutName();
  _trFetchTranslatedName();
  goToStep(3);
  trUpdateEstimate();
}

function _trFillLangSelects(){
  const langs=Object.keys(voices).filter(c=>!c.startsWith('_')).map(c=>{
    let ln=c;
    if(L[cl]&&L[cl].langs&&L[cl].langs[c])ln=L[cl].langs[c];
    else if(L.en&&L.en.langs&&L.en.langs[c])ln=L.en.langs[c];
    else ln=(voices[c]&&voices[c].name)||c;
    return {code:c,name:ln};
  }).sort((a,b)=>a.name.localeCompare(b.name,cl));
  ['trSrcLang','trDstLang'].forEach(id=>{
    const sel=document.getElementById(id);if(!sel)return;
    const old=sel.value;
    sel.innerHTML='';
    for(const l of langs){
      const o=document.createElement('option');
      o.value=l.code;o.textContent=l.name;
      sel.appendChild(o);
    }
    if(old&&voices[old]){sel.value=old;sel._trRestored=true;}else{sel._trRestored=false;}
    if(!sel._trBound){sel._trBound=true;sel.addEventListener('change',()=>{trUpdateEstimate();if(sel.id==='trDstLang')_trFetchTranslatedName();});}
  });
  // Origine precompilata dalla lingua del libro se nota
  const src=document.getElementById('trSrcLang');
  if(src&&bookData&&bookData.language){
    const lc=bookData.language.split('-')[0].toLowerCase();
    if(src.querySelector('option[value="'+lc+'"]'))src.value=lc;
  }
  // Preselezione destinazione: ultima lingua usata (abm_last_lang) o lingua
  // UI, solo alla prima apertura (nessun valore di sessione ripristinato) e
  // mai uguale all'origine (spec 2026-06-07-last-lang-target-preselect).
  const dstSel=document.getElementById('trDstLang');
  if(dstSel&&!dstSel._trRestored){
    let srcLang=(src&&src.value)||'';
    if(!srcLang&&bookData&&bookData.language)srcLang=bookData.language.split('-')[0].toLowerCase();
    let saved='';
    try{saved=(localStorage.getItem('abm_last_lang')||'').toLowerCase()}catch(e){}
    for(const cand of [saved,cl]){
      if(cand&&cand!==srcLang&&dstSel.querySelector('option[value="'+cand+'"]')){dstSel.value=cand;break}
    }
  }
}

function _trPrefillOutName(){
  const el=document.getElementById('trOutName');if(!el)return;
  let base=(bookData&&(bookData.original_filename||bookData.filename))||'';
  if(!base)base=(bookData&&bookData.title)||'translated';
  base=base.replace(/\.[^.]+$/,'');
  el.value=base;
  trAutoOutName=base;
}
let _trTitleReqSeq=0;
function _trNameLoading(on){
  // Mostra/nasconde lo spinner di attesa sul campo nome file tradotto.
  const w=document.getElementById('trOutNameWrap');
  if(w)w.classList.toggle('loading',!!on);
}
async function _trFetchTranslatedName(){
  // Titolo tradotto come nome file. Spinner durante la traduzione; fallimento
  // silenzioso. Guardie sotto: trAutoOutName (no edit manuali), requestedTarget
  // + _trTitleReqSeq (no risposte stantie / non piu' recenti).
  const el=document.getElementById('trOutName');if(!el||!jobId)return;
  const dst=document.getElementById('trDstLang');
  const src=document.getElementById('trSrcLang');
  if(!dst||!dst.value)return;
  if(el.value!==trAutoOutName)return; // utente ha editato: non interferire
  const requestedTarget=dst.value;
  const myReq=++_trTitleReqSeq;
  _trNameLoading(true);
  // Timeout 30s: la prima richiesta (non in cache) traduce via LLM lato server
  // e puo' durare alcuni secondi; con un timeout troppo basso il client abortiva
  // mentre il server completava+cacheava, e il titolo compariva solo al ritorno.
  const ctrl=new AbortController();
  const tmr=setTimeout(()=>ctrl.abort(),30000);
  try{
    const url=new URL('/api/translate_title/'+jobId,window.location.origin);
    url.searchParams.append('target',requestedTarget);
    if(src&&src.value)url.searchParams.append('source',src.value);
    const d=await fetch(url.toString(),{signal:ctrl.signal}).then(r=>r.json());
    const cur=document.getElementById('trDstLang');
    if(d&&d.title&&el.value===trAutoOutName&&cur&&cur.value===requestedTarget){
      el.value=d.title;
      trAutoOutName=d.title;
    }
  }catch(e){/* silenzioso: resta il prefill */}
  finally{
    clearTimeout(tmr);
    // Solo la richiesta piu' recente controlla lo spinner: una richiesta piu'
    // nuova (cambio lingua) gestisce il proprio stato.
    if(myReq===_trTitleReqSeq)_trNameLoading(false);
  }
}
async function trUpdateEstimate(){
  if(!jobId)return null;
  try{
    const url=new URL('/api/translate_estimate/'+jobId,window.location.origin);
    url.searchParams.append('target',document.getElementById('trDstLang').value||'');
    url.searchParams.append('optimize',document.getElementById('aiToggleTr').checked?'1':'0');
    _getSelectedChapterIndexes().forEach(i=>url.searchParams.append('selected_chapters',i));
    const est=await fetch(url.toString()).then(r=>r.json());
    if(est.error)return null;
    trEstimate=est;
    const amt=document.getElementById('costAmountTr');
    const det=document.getElementById('costDetailTr');
    if(amt)amt.textContent=est.requires_payment?('€ '+est.due_eur.toFixed(2)):(t('cost_free')||'€ 0.00');
    if(det)det.textContent=(t('tr_cost_detail')||'{0} characters').replace('{0}',(est.chars||0).toLocaleString());
    const sb=document.getElementById('btnStartTranslate');
    if(sb)sb.disabled=(est.available===false);
    if(est.available===false)showErr('trErr',t('tr_unavailable')||'Translation not available on this server');
    return est;
  }catch(e){return null}
}

async function startTranslation(){
  if(!jobId||generating||window._trStarting)return;
  window._trStarting=true;
  try{
    const src=document.getElementById('trSrcLang').value;
    const dst=document.getElementById('trDstLang').value;
    if(src===dst){showErr('trErr',t('tr_err_same_lang'));return}
    _rememberLastLang(dst);
    const est=await trUpdateEstimate();
    if(!est)return;
    if(est.requires_payment&&!trPaymentToken){
      // Pagamento unico (traduzione + eventuale ottimizzazione) col popup
      // premium parametrico: voucher + PayPal. Caricare prima la config PayPal.
      await _loadLlmPaymentConfig();
      _openPayModalCtx({
        lines:[{labelKey:'tr_pay_label',amount:est.due_eur}],
        total:est.due_eur,
        voucherPurpose:'translate',
        paypal:{
          endpoint:'/api/paypal_create_order_translate',
          buildBody:()=>({job_id:jobId,target_lang:dst,
            optimize:document.getElementById('aiToggleTr').checked,
            selected_chapters:_getSelectedChapterIndexes(),
            amount_eur:est.due_eur}),
        },
        onConfirm:(token)=>{trPaymentToken=token;_submitTranslation(token,src,dst);},
      });
      return; // l'invio prosegue in onConfirm dopo la conferma del popup
    }
    _submitTranslation(trPaymentToken,src,dst);
  }finally{window._trStarting=false}
}

// Invia POST /api/translate e avvia l'ascolto del progress. payToken può essere
// null (traduzione gratis sotto soglia). Guardia anti doppio-avvio su generating.
async function _submitTranslation(payToken,src,dst){
  if(generating)return;
  const payload={
    job_id:jobId,
    source_lang:src,target_lang:dst,
    output_format:document.getElementById('trFormat').value,
    output_name:(document.getElementById('trOutName').value||'').trim(),
    optimize:document.getElementById('aiToggleTr').checked,
    selected_chapters:_getSelectedChapterIndexes(),
    batch:false,lang:cl
  };
  if(payToken)payload.payment_token=payToken;
  try{
    const r=await fetch('/api/translate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    const d=await r.json();
    if(d.error){trPaymentToken=null;showErr('trErr',d.error);return}
    document.getElementById('trErr').innerHTML='';
    const _bcR=document.getElementById('btnCancelTr');
    if(_bcR){const _spR=_bcR.querySelector('span');if(_spR)_spR.textContent=t('tr_btn_cancel')||'Cancel';_bcR.onclick=cancelTranslation;}
    generating=true;
    lockUI();
    goToStep(4);
    const area=document.getElementById('emailLateAreaTr');if(area)area.classList.add('visible');
    _trAutofillEmailLate();
    // /api/translate forza batch sull'email dell'account quando c'e' una
    // sessione: la consegna e' gia' armata, allinea i flag locali (il secondo
    // e' quello letto da onBeforeUnload).
    if(d.batch&&typeof _acctLoggedIn==='function'&&_acctLoggedIn()){trEmailRegistered=true;emailRegistered=true;}
    // Loggato: /api/translate ha gia' vincolato la consegna all'email
    // dell'account (_apply_account_to_job lato server) — riflettilo subito,
    // altrimenti il box manuale offre un indirizzo che il server rifiutera'.
    if(typeof _acctApplyForcedEmail==='function')_acctApplyForcedEmail();
    _listenTranslateProgress();
  }catch(e){showErr('trErr','Error: '+e.message)}
}

function _trAutofillEmailLate(){
  if(trEmailRegistered)return;
  let stored='';
  try{stored=(localStorage.getItem('abm_v_email')||'').trim();}catch(e){}
  if(!stored||!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(stored))return;
  const input=document.getElementById('notifyEmailLateTr');
  if(input&&!input.value)input.value=stored;
}

function _listenTranslateProgress(){
  const myJobId=jobId;
  const es=new EventSource('/api/translate_progress/'+myJobId);
  es.onmessage=ev=>{
    const d=JSON.parse(ev.data);
    const fill=document.getElementById('trProgressFill');
    const pct=document.getElementById('trProgressPct');
    const phase=document.getElementById('trProgressPhase');
    const total=d.tr_total_chars||1;
    const done=Math.min(d.tr_streamed_chars||d.tr_processed_chars||0,total);
    const p=Math.round(done/total*100);
    if(fill)fill.style.width=p+'%';
    if(pct)pct.textContent=p+'%';
    if(phase)phase.textContent=(t('tr_progress_chapter')||'Chapter {0} of {1}')
      .replace('{0}',d.tr_current_chapter_num||0)
      .replace('{1}',d.tr_progress_total||0);
    if(d.status==='error'){
      es.close();generating=false;unlockUI();
      showErr('trErr4',d.error||'Translation error');
      const bc=document.getElementById('btnCancelTr');
      if(bc){const sp=bc.querySelector('span');if(sp)sp.textContent=t('btn_back')||'Back';bc.onclick=()=>{goToStep(3);};}
      return;
    }
    if(d.status==='cancelled'){
      es.close();generating=false;unlockUI();
      trPaymentToken=null;
      showErr('trErr4',t('tr_cancelled'));goToStep(3);return;
    }
    if(d.status==='translated'){es.close();generating=false;unlockUI();_showTranslationDone(d);return}
  };
  es.onerror=()=>{es.close();setTimeout(()=>{if(generating)_listenTranslateProgress()},3000)};
}

async function cancelTranslation(){
  if(!jobId)return;
  try{await fetch('/api/translate_cancel/'+jobId,{method:'POST'})}catch(e){}
}

async function submitEmailLateTr(){
  const email=(document.getElementById('notifyEmailLateTr').value||'').trim();
  if(!email||!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email))return;
  lastVoucherEmail=email;try{localStorage.setItem('abm_v_email',email)}catch(e){}
  try{
    const r=await fetch('/api/register_email',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({job_id:jobId,email:email,download_type:'translated',lang:cl})});
    const d=await r.json();
    if(d.error_code==='logged_in_email_forced'){
      const area=document.getElementById('emailLateAreaTr');
      // Il 409 dice che il client si credeva anonimo mentre il server ha una
      // sessione viva: la cache di _acctMe e' stale, allineala prima di
      // provare ad armare davvero la consegna (altrimenti si promette un
      // esito che nessuna chiamata ha ottenuto).
      try{const m=await fetch('/api/auth/me',{cache:'no-store'});if(m.ok){_acctMe=await m.json();if(typeof _acctRender==='function')_acctRender();}}catch(e){}
      const bind=await _acctBindCurrentJob('translated');
      if(bind.ok)_setEmailLateConfirm(area,t('acct_forced_notice',{email:d.email||_acctMe.email||''}));
      else alert(bind.error||d.error);
      return;
    }
    if(d.error){alert(d.error);return}
    trEmailRegistered=true;
    const area=document.getElementById('emailLateAreaTr');
    _setEmailLateConfirm(area,'✅ '+(t('email_late_ok')||'Email registered!'));
  }catch(e){alert('Error: '+e.message)}
}

function _setPanel5Desc(key,fallback){
  // Il pannello 5 e' condiviso audio/traduzione: cambia anche la chiave data-t
  // cosi' un cambio lingua successivo non rimette il testo dell'altro flusso.
  const el=document.getElementById('panel5Desc');
  if(!el)return;
  el.setAttribute('data-t',key);
  el.textContent=t(key)||fallback;
}

function _showTranslationDone(d){
  _unlockStep(5);
  jobDone=true;
  // Il contenitore dei download resta display:none dopo resetAll() ("Carica
  // altro libro") o goBackToChapters(): nel flusso audio lo riabilita il
  // done-handler di listenProgress, qui mancava. Senza questo ripristino la
  // schermata di fine traduzione e' un vicolo cieco (nessun download, nessun
  // "genera audio"), pur avendo il titolo "Traduzione completata!".
  const dlA=document.getElementById('dlA');if(dlA)dlA.style.display='';
  ['btnD','btnM','btnA','btnP'].forEach(id=>{const b=document.getElementById(id);if(b)b.style.display='none'});
  const btnD=document.getElementById('btnD');
  if(btnD){
    btnD.style.display='';
    const fmt=(document.getElementById('trFormat').value||'').toUpperCase();
    btnD.innerHTML='&#x2B07;&#xFE0F; <span>'+esc(t('tr_btn_download')||'Download translation')+' ('+esc(fmt)+')</span>';
    btnD.onclick=()=>{window.location='/api/download_translation/'+jobId};
  }
  const btnAdopt=document.getElementById('btnTrAdopt');
  if(btnAdopt){btnAdopt.style.display='';btnAdopt.onclick=adoptTranslation;}
  const h=document.getElementById('panel5Heading');
  if(h)h.textContent=t('tr_done')||'Translation complete!';
  _setPanel5Desc('tr_done_desc','Your translation is ready. The file remains available for 24 hours.');
  goToStep(5);
}

async function adoptTranslation(){
  if(!jobId)return;
  try{
    const r=await fetch('/api/translate_adopt/'+jobId,{method:'POST'});
    const d=await r.json();
    if(d.error){alert(d.error);return}
    if(bookData){
      bookData.language=d.language;
      bookData.title=d.title||bookData.title;
      bookData.chapters=(d.chapters||[]).map(c=>({
        index:c.index,title:c.title,words:c.words,chars:c.chars,
        estimated_minutes:c.estimated_minutes||0
      }));
      bookData.total_chapters=bookData.chapters.length;
      bookData.total_words=bookData.chapters.reduce((s,c)=>s+(c.words||0),0);
      bookData.estimated_minutes=0;
      bookData.ai_optimized=!!d.ai_optimized;
    }
    optimizedChapters=d.ai_optimized?(d.chapters||[]).map(c=>c.index):[];
    wizMode='audio';
    jobDone=false;
    const btnAdopt=document.getElementById('btnTrAdopt');
    if(btnAdopt)btnAdopt.style.display='none';
    _renderChaptersAfterAdopt(d);
    goToStep(3); // pannello voci (audio)
    // La traduzione adottata E' la nuova lingua del libro, e non e' un'ipotesi:
    // e' l'utente ad aver chiesto quella traduzione e ad averla adottata.
    // 'forced' e' esattamente cio' che il server registra sul job dopo
    // l'adozione: scrivere qui 'metadata' farebbe dire alla riga della lingua
    // «dai metadati» adesso e «impostata da te» dopo il ricaricamento, sullo
    // stesso libro. Le stesse due guardie di initBookLanguage(): senza di loro
    // un `language` vuoto o fuori catalogo lascerebbe una provenienza accertata
    // su una lingua che non c'e', applyBookLanguage() uscirebbe subito e ogni
    // payload partirebbe con la lingua dell'interfaccia — senza che
    // _validateLanguage() possa avvisare, perche' avvisa solo su 'assumed'.
    const _codeTr=(d.language||'').split('-')[0].toLowerCase();
    if(_codeTr&&voices[_codeTr]){
      bookLangState={code:_codeTr,source:'forced'};
    }else{
      bookLangState={code:(voices&&voices[cl])?cl:_primaLinguaCatalogo(),source:'assumed'};
    }
    // Il testo ADESSO e' in quella lingua: la lingua di partenza non e'
    // piu' un posto dove tornare, e il bottone di ritorno mentirebbe.
    _langDalLibro=null;
    applyBookLanguage();
  }catch(e){alert('Error: '+e.message)}
}

function _renderChaptersAfterAdopt(d){
  // bookData già aggiornato con la forma adottata: riusa fillPreview che
  // ripopola #chapterRows, #bookLang, contatori e stato selezione (tutti
  // i capitoli selezionati di default).
  if(bookData)fillPreview(bookData);
  const bookLangEl=document.getElementById('bookLang');
  if(bookLangEl&&bookData&&bookData.language)bookLangEl.textContent=bookData.language.toUpperCase();
  _updateAiOptUI();
}

// ═══════════════════ EXPORT ABM ═══════════════════
function exportAbm(){
  if(!jobId){showErr('s3err','No file analyzed yet');return}
  const a=document.createElement('a');
  a.href='/api/export_abm/'+jobId;
  const suffix=optimizedChapters.length>0?'_optimized':'';
  a.download=(bookData&&bookData.title?bookData.title:'project')+suffix+'.abm';
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
}
function openAbmGuide(){
  document.getElementById('abmGuideTitle').textContent=t('abm_guide_title');
  document.getElementById('abmGuideBody').innerHTML=t('abm_guide_body');
  document.getElementById('abmGuideModal').classList.add('open');
}
function closeAbmGuide(){document.getElementById('abmGuideModal').classList.remove('open')}

// ═══════════════════ AI TEXT OPTIMIZATION ═══════════════════
// Preselezione dell'ottimizzazione AI quando non costa nulla in piu'
// (ai_opt_no_extra_cost di /api/combined_estimate: il totale resta
// all'importo minimo). Mai contro una scelta dell'utente: dal primo click sul
// toggle decide lui. Se la condizione cade (piu' capitoli, altra voce) la
// preselezione fatta qui si ritira.
let _aiOptAuto=false,_aiOptUserSet=false;
function _aiOptPreselectReset(){_aiOptAuto=false;_aiOptUserSet=false;}
function _syncAiOptPreselect(data){
  const tg=document.getElementById('aiToggle');
  if(!tg||!data||_aiOptUserSet)return;
  const want=!!data.ai_opt_no_extra_cost&&llmAvailable&&!tg.disabled&&!_allSelectedOptimized();
  if(want===tg.checked||(!want&&!_aiOptAuto))return;
  tg.checked=want;
  _aiOptAuto=want;
  toggleAIOptimization();
  requestCombinedEstimate();
}
function _initAiOptToggle(){
  // New wizard toggle switch
  const aiToggle=document.getElementById('aiToggle');
  _aiOptPreselectReset();
  if(aiToggle){
    aiToggle.checked=false;
    aiToggle.onchange=function(){_aiOptUserSet=true;_aiOptAuto=false;toggleAIOptimization()};
  }
  // Legacy toggle buttons (backward compat for old accordion UI)
  const btnOff=document.getElementById('optNone');
  const btnOn=document.getElementById('optEnable');
  if(btnOff)btnOff.onclick=function(){
    _aiOptUserSet=true;_aiOptAuto=false;
    aiOptEnabled=false;
    btnOff.classList.add('on');if(btnOn)btnOn.classList.remove('on');
    const aiOptInfo=document.getElementById('aiOptInfo');if(aiOptInfo)aiOptInfo.style.display='none';
    const costEstimate=document.getElementById('costEstimate');if(costEstimate)costEstimate.classList.remove('visible');
    const aiToggle=document.getElementById('aiToggle');if(aiToggle)aiToggle.checked=false;
    _updateAiOptCard();
  };
  if(btnOn)btnOn.onclick=function(){
    _aiOptUserSet=true;_aiOptAuto=false;
    aiOptEnabled=true;
    btnOn.classList.add('on');if(btnOff)btnOff.classList.remove('on');
    const aiOptInfo=document.getElementById('aiOptInfo');if(aiOptInfo)aiOptInfo.style.display='';
    const aiToggle=document.getElementById('aiToggle');if(aiToggle)aiToggle.checked=true;
    toggleAIOptimization();
  };
}

function toggleAIOptimization(){
  const aiToggle=document.getElementById('aiToggle');
  aiOptEnabled=aiToggle?aiToggle.checked:!aiOptEnabled;
  if(aiToggle)aiToggle.checked=aiOptEnabled;

  // Legacy toggle sync
  const btnOff=document.getElementById('optNone'),btnOn=document.getElementById('optEnable');
  if(btnOff&&btnOn){
    if(aiOptEnabled){btnOn.classList.add('on');btnOff.classList.remove('on')}
    else{btnOff.classList.add('on');btnOn.classList.remove('on')}
  }

  const aiOptInfo=document.getElementById('aiOptInfo');
  const costEstimate=document.getElementById('costEstimate');
  if(aiOptEnabled){
    if(aiOptInfo)aiOptInfo.style.display='';
    _fetchCostEstimate();
  }else{
    if(aiOptInfo)aiOptInfo.style.display='none';
    if(costEstimate)costEstimate.classList.remove('visible');
  }
  _updateAiOptCard();
  _updateSummary();
}

function _updateAiOptCard(){
  const card=document.getElementById('aiOptCard');
  if(!card)return;
  if(aiOptEnabled&&!_allSelectedOptimized())card.classList.add('enabled');
  else card.classList.remove('enabled');
}

async function _fetchCostEstimate(){
  if(!jobId)return;
  // Con voci PREMIUM il costo LLM (anche oltre soglia) e' bundlato nel
  // pagamento combinato Premium+AI gestito dal modale aperto da onGenerateClick.
  // Saltare il popup voucher LLM-only per evitare una doppia richiesta di pagamento.
  if(wizardState.audioTab==='premium'){
    const costEl=document.getElementById('costEstimate');if(costEl)costEl.classList.remove('visible');
    return;
  }
  try{
    let url=new URL('/api/optimize_estimate/'+jobId, window.location.origin);
    const selLang=bookLangState.code||cl;
    url.searchParams.append('lang',selLang);
    // Collect selected chapters
    _getSelectedChapterIndexes().forEach(idx=>url.searchParams.append('selected_chapters',idx));
    const est=await fetch(url.toString()).then(r=>r.json());
    if(est.error){return}
    const costEl=document.getElementById('costEstimate');
    if(est.requires_payment){
      // Oneroso: mostra la stima nella card AI. Il pagamento (buono o PayPal)
      // avviene al click Genera col modal condiviso del flusso premium, quando
      // la selezione capitoli è definitiva (vedi startCombinedGeneration).
      const amountEl=document.getElementById('costAmount');
      if(amountEl)amountEl.textContent='€ '+Number(est.cost_eur).toFixed(2);
      const detEl=document.getElementById('costDetail');
      if(detEl)detEl.textContent=Number(est.chars).toLocaleString(cl||'it')+' char';
      if(costEl)costEl.classList.add('visible');
    }else{
      // Free (below threshold): hide cost UI completely — say nothing
      if(costEl)costEl.classList.remove('visible');
    }
  }catch(e){/* ignore estimate errors */}
}

function _updateAiOptUI(){
  const card=document.getElementById('aiOptCard');
  if(!card)return;
  if(llmAvailable){
    card.style.display='';
    if(_allSelectedOptimized()){
      const already=document.getElementById('aiAlreadyOpt');if(already)already.style.display='';
      const aiOptInfo=document.getElementById('aiOptInfo');if(aiOptInfo)aiOptInfo.style.display='none';
      aiOptEnabled=false;
      const aiToggle=document.getElementById('aiToggle');if(aiToggle){aiToggle.checked=false;aiToggle.disabled=true}
      // Legacy
      const optNone=document.getElementById('optNone');if(optNone)optNone.classList.add('on');
      const optEnable=document.getElementById('optEnable');if(optEnable)optEnable.classList.remove('on');
    }else{
      const already=document.getElementById('aiAlreadyOpt');if(already)already.style.display='none';
      const aiToggle=document.getElementById('aiToggle');if(aiToggle)aiToggle.disabled=false;
    }
  }else{
    card.style.display='none';
    aiOptEnabled=false;
  }
  _updateAiOptCard();
}

function _updateSummary(){
  // Book title + author
  const sumTitle=document.getElementById('summaryBookTitle');
  if(sumTitle){
    let t=bookData?bookData.title:'—';
    if(bookData&&bookData.author)t+=' ('+bookData.author+')';
    sumTitle.textContent=t;
  }

  // Count selected chapters
  let cnt=0;
  let boxes=document.querySelectorAll('#chl .col-sel input[type=checkbox]');
  if(!boxes.length)boxes=document.querySelectorAll('#chapterRows .chapter-row input[type=checkbox]');
  boxes.forEach(cb=>{if(cb.checked)cnt++});
  const sumCh=document.getElementById('summaryChapters');
  if(sumCh)sumCh.textContent=cnt+'/'+(bookData?bookData.total_chapters:'—');

  const vr=document.getElementById('vr');
  const sumVoice=document.getElementById('summaryVoice');
  if(sumVoice){
    let voiceName;
    if(wizardState.audioTab==='premium'){
      const vvP=document.getElementById('vvPremium');
      const vSel=vvP&&vvP.selectedIndex>=0?vvP.options[vvP.selectedIndex]:null;
      voiceName=vSel?vSel.text:'—';
    }else{
      const vv=document.getElementById('vv');
      const vSel=vv&&vv.selectedIndex>=0?vv.options[vv.selectedIndex]:null;
      voiceName=vSel?vSel.text.replace(/\s*\(.*?\)\s*/g,'').replace(/Microsoft\s+/g,'').trim():'—';
    }
    const rate=vr?vr.options[vr.selectedIndex].text:'Normal';
    sumVoice.textContent=voiceName+' — '+rate;
  }

  const sumFormat=document.getElementById('summaryFormat');
  if(sumFormat){
    const fmtKey={m4b:'out_m4b',zip:'out_zip',zip_rss:'out_zip_rss',mp3:'out_mp3'}[outputFormat]||'out_m4b';
    sumFormat.textContent=t(fmtKey)||outputFormat.toUpperCase();
  }

  const sumAI=document.getElementById('summaryAI');
  if(sumAI)sumAI.innerHTML=aiOptEnabled?'<span style="color:#16a34a">&#x25CF; '+((t('ai_opt_on')||'Enabled').split(',')[0])+'</span>':'<span style="color:var(--txm)">&#x25CB; '+(t('ai_opt_off')||'Disabled')+'</span>';
}

// ═══════════════════ PAYMENT (LLM optimization) ═══════════════════
let llmConfig={rate:1.1,threshold:0.5,bonus:10,expiry:180,paypalClientId:"",paypalMode:"sandbox",paypalAvailable:false};
let paypalSdkLoaded=false;
let _paypalSdkPromise=null;

function _loadPaypalSdk(clientId){
  if(paypalSdkLoaded&&window.paypal)return Promise.resolve();
  if(_paypalSdkPromise)return _paypalSdkPromise;
  _paypalSdkPromise=new Promise(function(resolve,reject){
    var s=document.createElement('script');
    s.src='https://www.paypal.com/sdk/js?client-id='+encodeURIComponent(clientId)+'&currency=EUR&intent=capture';
    s.onload=function(){paypalSdkLoaded=true;resolve()};
    s.onerror=function(){_paypalSdkPromise=null;reject(new Error('Failed to load PayPal SDK'))};
    document.head.appendChild(s);
  });
  return _paypalSdkPromise;
}

// Carica in llmConfig i parametri di pagamento (rate, soglia, PayPal) da
// /api/llm_available. Idempotente, best-effort: usato dai flussi che non
// passano da /api/combined_estimate (es. traduzione). Fallimento silenzioso.
async function _loadLlmPaymentConfig(){
  try{
    const cfg=await fetch('/api/llm_available').then(r=>r.json());
    llmConfig.rate=cfg.rate_eur_per_mchar||1.1;
    llmConfig.threshold=cfg.free_threshold_eur||0.5;
    llmConfig.bonus=cfg.voucher_bonus_percent||10;
    llmConfig.expiry=cfg.voucher_expiry_days||180;
    llmConfig.paypalClientId=cfg.paypal_client_id||"";
    llmConfig.paypalMode=cfg.paypal_mode||"sandbox";
    llmConfig.paypalAvailable=!!cfg.paypal_available;
  }catch(e){/* best-effort */}
}

function _showPaymentModal(costEur,chars,orderOpts){
  // Ottimizzazione AI standalone (voci standard): riusa il modal condiviso
  // Buono/PayPal del flusso premium (_openPayModalCtx) come adapter
  // promise-based — risolve col payment_token alla conferma, null all'annullo.
  // orderOpts (optional): {endpoint, body} override della create-order PayPal
  // per flussi alternativi. Il path voucher non ne è influenzato.
  return new Promise(function(resolve){
    _openPayModalCtx({
      lines:[{labelKey:'pay_text_ai_optimization',amount:costEur}],
      total:costEur,
      voucherPurpose:'llm',
      paypal:{
        endpoint:(orderOpts&&orderOpts.endpoint)||'/api/paypal_create_order',
        buildBody:function(){
          if(orderOpts&&orderOpts.body)return orderOpts.body;
          // Stessi capitoli usati per la stima: il server ricalcola l'importo
          // sul medesimo subset (capitoli già ottimizzati esclusi lato server).
          return {job_id:jobId,selected_chapters:(typeof _getSelectedChapterIndexes==='function')?_getSelectedChapterIndexes():[]};
        }
      },
      onConfirm:function(token){resolve(token)},
      onCancel:function(){resolve(null)}
    });
  });
}

async function _validateLanguage() {
  if(!bookData) return true;
  // La lingua e' ipotizzata (il server non l'ha trovata e nessuno l'ha
  // corretta): chiedi conferma prima di spendere una generazione.
  // onGenerateClick() la chiama PRIMA del pagamento; startCombinedGeneration()
  // la richiama dopo, e la conferma gia' data non deve riaprire il modale:
  // un Annulla li', a pagamento incassato, lasciava una cattura orfana
  // (job d-A3rrGjLJZ7MKXky_sVTg, 24/11/2026).
  if(bookLangState.source==='assumed' && !previewListened && !_langAssumedAck) {
    const ok=await _showLangWarning();
    if(ok)_langAssumedAck=true;
    return ok;
  }
  return true;
}

async function startCombinedGeneration(combinedPaymentToken){
  if(!jobId||generating)return;
  _restoredVoice='';

  // Check admin suspend
  try{
    const sr=await fetch('/api/admin/suspend');
    if(sr.ok){const sd=await sr.json();if(sd.suspended){alert('System under maintenance. Please try again in a few minutes.');return}}
  }catch(e){}

  if(!(await _validateLanguage()))return;
  // Selettore ancora sul segnaposto: il server rifiuterebbe la voce vuota.
  if(!getCurrentVoiceId()){showS3Err(t('voice_ph')||'Select a language first');return}
  // Donate modal for returning users — saltato per Voci PREMIUM: chiedere
  // una donazione subito dopo (o in luogo di) un pagamento Premium e' UX
  // contraddittoria. La generazione gratis con voci Standard mantiene il prompt.
  if(wizardState.audioTab!=='premium' && _shouldShowDonateModal()){await _showDonateModal();}
  _markGeneration();

  // Collect selected chapters
  let selectedChapters=_getSelectedChapterIndexes();
  if(selectedChapters.length===0){showS3Err(t('sel_err_none')||'Select at least one chapter');return}
  document.getElementById('s3err').innerHTML='';

  // Generate button → loading state
  const btnGen=document.getElementById('btnGenerate');
  const genBtns=document.getElementById('genButtons');
  if(btnGen)btnGen.disabled=true;
  if(btnGen)btnGen.innerHTML='<div class="sp"></div><span>'+t('btn_gen')+'...</span>';

  if(aiOptEnabled&&!_allSelectedOptimized()){
    // ── AI optimization flow ──
    // Payment check
    var paymentToken=combinedPaymentToken||null;
    try{
      let url=new URL('/api/optimize_estimate/'+jobId, window.location.origin);
      const selLang=bookLangState.code||cl;
      url.searchParams.append('lang',selLang);
      // Passa la voce cosi' il server applica il cap corretto (Gemini ha MAX_GEMINI_TEXT_CHARS piu' restrittivo).
      const _voiceForEst=(typeof getCurrentVoiceId==='function')?getCurrentVoiceId():'';
      if(_voiceForEst)url.searchParams.append('voice',voiceForUrl(_voiceForEst));
      if(selectedChapters&&selectedChapters.length>0){
        selectedChapters.forEach(idx=>url.searchParams.append('selected_chapters',idx));
      }
      var est=await fetch(url.toString()).then(r=>r.json());
      if(est.error){showS3Err(est.error);if(btnGen){btnGen.disabled=false;btnGen.innerHTML='<span data-t="btn_gen">'+t('btn_gen')+'</span>'}return}
      if(est.requires_payment&&!paymentToken){
        // Pagamento al Generate: config PayPal aggiornata, poi modal condiviso
        // Buono/PayPal (stesso strumento delle voci premium).
        await _loadLlmPaymentConfig();
        paymentToken=await _showPaymentModal(est.cost_eur,est.chars);
        if(!paymentToken){if(btnGen){btnGen.disabled=false;btnGen.innerHTML='<span data-t="btn_gen">'+t('btn_gen')+'</span>'}return}
      }
    }catch(e){showS3Err('Estimate error: '+e.message);if(btnGen){btnGen.disabled=false;btnGen.innerHTML='<span data-t="btn_gen">'+t('btn_gen')+'</span>'}return}

    _showWizProgress();
    _setCancelButtonMode('opt');
    lockUI();
    try{
      console.log('[startCombinedGeneration] preparing /api/optimize payload', {jobId, paymentToken: !!paymentToken, selectedChapters, audioTab: wizardState.audioTab});
      const selLang=bookLangState.code||cl;
      _rememberLastLang(selLang);
      const vrEl=document.getElementById('vr');
      const voiceId=getCurrentVoiceId();
      var payload={job_id:jobId,batch:false,lang:selLang};
      if(paymentToken)payload.payment_token=paymentToken;
      if(selectedChapters)payload.selected_chapters=selectedChapters;
      // Always use auto_generate in wizard flow
      payload.auto_generate=true;
      payload.voice=voiceId;
      payload.rate=(vrEl&&vrEl.value)||'+0%';
      payload.single_file=singleFile;
      payload.output_format=outputFormat;
      payload.podcast_base_url=podcastBaseUrl;
      Object.assign(payload,getParenFlags(),getVoiceOptions());
      console.log('[startCombinedGeneration] POST /api/optimize', payload);
      var r=await fetch('/api/optimize',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
      console.log('[startCombinedGeneration] /api/optimize response', r.status);
      var d=await r.json();
      console.log('[startCombinedGeneration] /api/optimize body', d);
      if(d.error){
        if(d.error_code==='selection_too_large'){
          const gp=document.getElementById('generationProgress');if(gp)gp.style.display='none';
          const pf=document.getElementById('panel4Footer');if(pf)pf.style.display='';
          _showSelTooLargeModal(d.chars_selected,d.chars_limit);unlockUI();return;
        }
        if(d.error_code==='free_quota_exhausted'||d.error_code==='payment_required'){
          _handlePremiumPaymentRequired(d);return;
        }
        if(d.error_code==='llm_concurrent_limit'||d.error_code==='concurrent_optimize_limit'){
          const gp=document.getElementById('generationProgress');if(gp)gp.style.display='none';
          const pf=document.getElementById('panel4Footer');if(pf)pf.style.display='';
          showErr('s3err',t('llm_concurrent_limit')||d.error);
        }else{showPErr(d.error)}
        unlockUI();return;
      }
      // Da loggati /api/optimize vincola gia' la consegna all'account
      // (_apply_account_to_job): allinea il flag e ricalcola lo stato forzato,
      // altrimenti _showWizProgress() lascia visibile il box email manuale.
      if(d.email_registered)emailRegistered=true;
      _updateGenNoticeWarning();
      if(typeof _acctApplyForcedEmail==='function')_acctApplyForcedEmail();
      _listenOptProgressWiz();
      // QR di trasferimento gia' in fase di ottimizzazione: il wizard imposta
      // sempre auto_generate=true, quindi il job produrra' l'audio in autonomia
      // e il claim (email_registered=True) garantisce il download token al
      // COMPLETE. Mostrarlo subito permette all'utente di trasferire su app e
      // abbandonare la pagina durante l'ottimizzazione (anche lunga), senza
      // dover attendere il passaggio alla generazione.
      _showTransferQr(jobId, 'transferStartImg', 'transferStartArea');
    }catch(e){
      console.error('[startCombinedGeneration] exception during /api/optimize', e);
      showPErr('Error: '+e.message);
      const pMsgEl=document.getElementById('pMsg');
      if(pMsgEl){pMsgEl.textContent='Errore: '+e.message;pMsgEl.style.color='var(--err)';}
      unlockUI();
    }
  }else{
    // ── Direct TTS generation ──
    _showWizProgress();
    _setCancelButtonMode('gen');
    lockUI();
    try{
      var _genLang=bookLangState.code||cl;
      _rememberLastLang(_genLang);
      var genPayload={job_id:jobId,voice:getCurrentVoiceId(),rate:document.getElementById('vr').value,single_file:singleFile,output_format:outputFormat,podcast_base_url:podcastBaseUrl,lang:_genLang,...getParenFlags()};
      if(selectedChapters)genPayload.selected_chapters=selectedChapters;
      if(_ttsQuotaAck)genPayload.quota_ack=true;
      if(_langMismatchAck)genPayload.confirm_language=true;
      if(combinedPaymentToken)genPayload.payment_token=combinedPaymentToken;
      Object.assign(genPayload,getVoiceOptions());
      var gr=await fetch('/api/generate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(genPayload)});
      var gd=await gr.json();
      // Il 409 arriva prima che il pagamento sia consumato: la conferma
      // dell'utente rimanda la STESSA richiesta, cosi' il payment_token del
      // percorso combinato non si perde per strada.
      if(gd.error_code==='language_mismatch'){
        if(!(await _confirmLangMismatch(gd))){_abortGenUi();return}
        genPayload.confirm_language=true;
        gr=await fetch('/api/generate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(genPayload)});
        gd=await gr.json();
      }
      if(gd.error){
        if(gd.error_code==='selection_too_large'){
          const gp=document.getElementById('generationProgress');if(gp)gp.style.display='none';
          const pf=document.getElementById('panel4Footer');if(pf)pf.style.display='';
          _showSelTooLargeModal(gd.chars_selected,gd.chars_limit);unlockUI();return;
        }
        if(gd.error_code==='job_terminated'){
          const gp=document.getElementById('generationProgress');if(gp)gp.style.display='none';
          const pf=document.getElementById('panel4Footer');if(pf)pf.style.display='';
          showErr('s3err',_jobTerminatedMsg(gd));
          unlockUI();generating=false;return;
        }
        if(gd.error_code==='free_tts_cap_reached'){_handleTtsCapReached(gd);return;}
        if(gd.error_code==='free_tts_quota_exhausted'){_handleTtsQuotaGate(gd);return;}
        if(gd.error_code==='server_busy'){
          const gp=document.getElementById('generationProgress');if(gp)gp.style.display='none';
          const pf=document.getElementById('panel4Footer');if(pf)pf.style.display='';
          showErr('s3err',t('server_busy')||gd.error);
          unlockUI();return;
        }
        if(gd.error_code==='concurrent_limit'){
          const gp=document.getElementById('generationProgress');if(gp)gp.style.display='none';
          const pf=document.getElementById('panel4Footer');if(pf)pf.style.display='';
          showErr('s3err',t('concurrent_limit')||gd.error);
          unlockUI();return;
        }
        if(gd.error_code==='free_quota_exhausted'||gd.error_code==='payment_required'){
          _handlePremiumPaymentRequired(gd);return;
        }
        if(_handleVcGenerateError(gd)){
          const gp=document.getElementById('generationProgress');if(gp)gp.style.display='none';
          const pf=document.getElementById('panel4Footer');if(pf)pf.style.display='';
          unlockUI();generating=false;return;
        }
        if(gd.error_code==='gemini_overload'){
          // Pre-flight block sincrono: nessun job avviato, nessun payment consumato.
          unlockUI();generating=false;
          document.getElementById('cnA').style.display='none';
          try{console.log('[abm] gemini_overload (sync /api/generate):', gd);}catch(e){}
          _showGeminiOverloadModal(gd);
          return;
        }
        showPErr(gd.error);unlockUI();return;
      }
      // Consegna gia' armata lato server (account della sessione o email
      // registrata prima): niente box manuale ne' banner ATTENZIONE.
      if(gd.email_registered){emailRegistered=true;_updateGenNoticeWarning();}
      if(gd.auto_batch_email){emailRegistered=true;_showAutoBatchNotice(gd.auto_batch_email);_updateGenNoticeWarning();}
      // Ricalcola lo stato forzato ora che generating/emailRegistered sono
      // definitivi per questo job: al boot canForceGen era vero per default
      // (generating era ancora false), una sessione scaduta fra il boot e
      // Generate lascerebbe altrimenti il banner boot-time a promettere una
      // consegna che il server non ha armato.
      if(typeof _acctApplyForcedEmail==='function')_acctApplyForcedEmail();
      _showTransferQr(jobId, 'transferStartImg', 'transferStartArea');
      listenProgress();
    }catch(e){showPErr('Error: '+e.message);unlockUI()}
  }
}

// I nodi di avanzamento legacy (#pPct/#pBar/#pMsg/#pCh/#x*) vivono tutti
// dentro #pra. Vanno letti sempre in modo difensivo: se uno di loro manca,
// l'eccezione fermerebbe l'handler SSE PRIMA della barra visibile del wizard
// e l'interfaccia resterebbe congelata a 0% mentre il job avanza davvero.
function _legacyTxt(id,v,color){const el=document.getElementById(id);if(!el)return null;el.textContent=v;if(color!==undefined)el.style.color=color;return el}
function _legacyW(id,v){const el=document.getElementById(id);if(!el)return null;el.style.width=v;return el}
function _legacyColor(id,color){const el=document.getElementById(id);if(!el)return null;el.style.color=color;return el}

function _setWizPct(pct){
  const p=Math.max(0,Math.min(100,Math.round(pct||0)));
  const pBar=document.getElementById('pBar');if(pBar)pBar.style.width=p+'%';
  const pPct=document.getElementById('pPct');if(pPct)pPct.textContent=p+'%';
  const progressFill=document.getElementById('progressFill');if(progressFill)progressFill.style.width=p+'%';
  const progressPct=document.getElementById('progressPct');if(progressPct)progressPct.textContent=p+'%';
}

var _jobRunningModalJobId=null;
function _showJobRunningModal(pct,forJobId){
  _jobRunningModalJobId=forJobId||jobId||null;
  var pctVal=Math.round(pct||0);
  var msg=t('job_already_running',{pct:pctVal});
  var modal=document.getElementById('jobRunningModal');
  if(!modal){
    // Fallback: show a styled modal inserted into body
    var el=document.createElement('div');
    el.id='jobRunningModal';
    el.className='modal-overlay open';
    el.style.cssText='position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999';
    el.innerHTML='<div class="modal" style="max-width:480px"><div class="modal-head"><h2>'+t('job_already_running_title')+'</h2></div><div class="modal-body">'+msg+'</div></div>';
    el._dynamic=true;
    el.onclick=function(ev){if(ev.target===el){el.remove();_jobRunningModalJobId=null;resetAll();}};
    document.body.appendChild(el);
    return;
  }
  var msgEl=document.getElementById('jobRunningMsg');
  if(msgEl){
    var span='<span id="jobRunningPct">'+pctVal+'</span>';
    msgEl.innerHTML=t('job_already_running',{pct:span});
  }
  var title=document.getElementById('jobRunningTitle');
  if(title)title.textContent=t('job_already_running_title')||title.textContent;
  modal.classList.add('open');
  modal.style.display='';
  var closeBtn=document.getElementById('jobRunningClose');
  if(closeBtn)closeBtn.onclick=function(){_hideJobRunningModal();};
  modal.onclick=function(ev){if(ev.target===modal)_hideJobRunningModal();};
}
function _hideJobRunningModal(reset,forJobId){
  // If forJobId is provided, only hide if it matches the modal's tracked job.
  // Prevents an SSE for a different in-progress job from closing a modal
  // that is showing the user a different job's status.
  if(forJobId!=null&&_jobRunningModalJobId!=null&&forJobId!==_jobRunningModalJobId)return;
  var modal=document.getElementById('jobRunningModal');
  if(!modal){_jobRunningModalJobId=null;return}
  if(modal._dynamic){modal.remove();}
  else{modal.classList.remove('open');}
  _jobRunningModalJobId=null;
  if(reset!==false)resetAll(); // reset only when user manually closes the modal
}
function _updateJobRunningPct(pct,forJobId){
  // Only update the modal if the SSE tick belongs to the job the modal is
  // tracking. With multiple concurrent jobs the user may have several SSE
  // streams alive, all targeting the same DOM element.
  if(forJobId!=null&&_jobRunningModalJobId!=null&&forJobId!==_jobRunningModalJobId)return;
  const span=document.getElementById('jobRunningPct');
  if(span)span.textContent=Math.round(pct||0);
}

// Popup mostrato quando il pre-flight rileva che le voci PREMIUM sono
// sature (RPD esaurito): rimborso gia' emesso, l'utente puo' tornare alla
// scelta voce e scegliere un'altra opzione (altro modello PREMIUM o voci
// Standard). Niente redirect alla home.
function _showGeminiOverloadModal(d){
  // Helper: t() ritorna la chiave stessa se la traduzione manca, quindi
  // l'idioma "t(k)||fallback" non scatta mai (la chiave e' truthy).
  // _tf invece riconosce il caso "non tradotto" e usa il fallback.
  function _tf(k, fallback){var v=t(k); return (v===k||!v)?fallback:v;}
  // Cleanup eventuale modal residuo
  var old=document.getElementById('geminiOverloadModal');
  if(old)old.remove();
  // Distingue caso preventivo (controllo PRIMA del pagamento → nessun rimborso da mostrare)
  // dal caso post-pagamento (refund_method valorizzato → mostriamo la riga rimborso).
  var hasRefund=!!(d&&d.refund_method);
  var refundLine='';
  if(hasRefund){
    if(d.refund_method==='paypal'&&d.refund_voucher_code){
      refundLine='<p style="margin:8px 0 0;color:#374151">'+esc(_tf('gemini_overload_refund_paypal','L\'importo ti e\' stato rimborsato sotto forma di voucher'))+
        ' <code style="background:rgba(0,0,0,.06);color:#111;padding:2px 6px;border-radius:4px;font-weight:600">'+esc(d.refund_voucher_code)+'</code> '+
        esc(_tf('gemini_overload_refund_email_hint','(anche via email).'))+'</p>';
    }else if(d.refund_method==='voucher'){
      refundLine='<p style="margin:8px 0 0;color:#374151">'+esc(_tf('gemini_overload_refund_voucher','L\'importo e\' stato riaccreditato sul voucher che hai usato.'))+'</p>';
    }
  }
  // Retry hint (solo se >0 e sotto 24h)
  var retryLine='';
  var rs=Number(d&&d.retry_after_sec||0);
  if(rs>0&&rs<86400){
    var h=Math.ceil(rs/3600);
    retryLine='<p style="margin:8px 0 0;color:#6b7280;font-size:.92em">'+
      esc(_tf('gemini_overload_retry_hint','Le voci PREMIUM tornano disponibili tra circa {h} h.').replace('{h}',h))+'</p>';
  }
  // Testo del popup: preventivo (no pagamento) vs post-pagamento.
  var title, body, btnLabel;
  if(hasRefund){
    title=esc(_tf('gemini_overload_title','Voci PREMIUM temporaneamente non disponibili'));
    body=esc(_tf('gemini_overload_body',
      'Le voci PREMIUM non sono disponibili in questo momento. La generazione non e\' partita e hai ricevuto il rimborso integrale. Puoi proseguire scegliendo:'));
    btnLabel=esc(_tf('gemini_overload_btn','Torna alla scelta voce'));
  }else{
    title=esc(_tf('gemini_overload_title_pre','Voci PREMIUM temporaneamente non disponibili'));
    body=esc(_tf('gemini_overload_body_pre',
      'Le voci PREMIUM hanno raggiunto il limite giornaliero di utilizzo. Per proseguire puoi scegliere:'));
    btnLabel=esc(_tf('gemini_overload_btn_pre','Ho capito'));
  }
  var optA=esc(_tf('gemini_overload_opt_a','un altro modello di voci PREMIUM'));
  var optB=esc(_tf('gemini_overload_opt_b','le voci Standard (sempre disponibili, gratuite)'));
  var el=document.createElement('div');
  el.id='geminiOverloadModal';
  el.className='modal-overlay open';
  el.style.cssText='position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999;color:#111';
  el.innerHTML=
    '<div class="modal" style="max-width:540px;background:#fff;color:#111;border-radius:12px;padding:0;box-shadow:0 10px 40px rgba(0,0,0,.25)">'+
      '<div class="modal-head" style="padding:18px 22px 12px;border-bottom:1px solid #e5e7eb"><h2 style="margin:0;font-size:1.15em;color:#111;font-weight:700">'+title+'</h2></div>'+
      '<div class="modal-body" style="padding:14px 22px 18px;color:#111;line-height:1.5">'+
        '<p style="margin:0 0 10px;color:#1f2937">'+body+'</p>'+
        '<ul style="margin:0 0 6px;padding-left:22px;color:#1f2937"><li>'+optA+'</li><li>'+optB+'</li></ul>'+
        refundLine+retryLine+
        '<div style="margin-top:18px;text-align:right">'+
          '<button id="geminiOverloadBtn" class="btn btn-primary" style="padding:8px 16px;border-radius:8px;background:var(--ac,#4f46e5);color:#fff;border:none;font-weight:600;cursor:pointer">'+btnLabel+'</button>'+
        '</div>'+
      '</div>'+
    '</div>';
  document.body.appendChild(el);
  function dismiss(){
    el.remove();
    // Pulisci eventuale errore inline residuo nello step di progress
    var praSlot=document.getElementById('praErr');if(praSlot)praSlot.innerHTML='';
    // Torna allo step 3 (scelta voce/audio)
    try{goToStep(3);}catch(e){}
    // Libera lo stato wizard per consentire un nuovo avvio.
    // IMPORTANTE: NON azzerare jobId. Nel preflight sincrono il job rimane
    // in status="analyzed" lato server e l'utente puo' cambiare modello /
    // tab voce e ripartire. Azzerando jobId rompiamo /api/combined_estimate
    // (che richiede jobId) e la "STIMA COSTO CAPITOLI SELEZIONATI" non si
    // ricalcola piu' al cambio modello.
    try{
      jobDone=false;generating=false;
      var gp=document.getElementById('generationProgress');if(gp)gp.style.display='none';
      var p4f=document.getElementById('panel4Footer');if(p4f)p4f.style.display='';
      var gan=document.getElementById('generationActiveNotice');if(gan)gan.style.display='none';
    }catch(e){}
    // Ricalcola la stima per il modello/voce attualmente selezionato.
    try{if(typeof requestCombinedEstimate==='function')requestCombinedEstimate();}catch(e){}
  }
  var btn=document.getElementById('geminiOverloadBtn');
  if(btn)btn.onclick=dismiss;
  el.onclick=function(ev){if(ev.target===el)dismiss();};
}

function _showWizProgress(){
  _stopAnalyzedHeartbeat();
  _clearPErr();
  const genProgress=document.getElementById('generationProgress');if(genProgress)genProgress.style.display='';
  const panel4Footer=document.getElementById('panel4Footer');if(panel4Footer)panel4Footer.style.display='none';
  const genActiveNotice=document.getElementById('generationActiveNotice');if(genActiveNotice)genActiveNotice.style.display='flex';
  const aiOptCard=document.getElementById('aiOptCard');if(aiOptCard)aiOptCard.style.display='none';
  const summaryBox=document.getElementById('summaryBox');if(summaryBox)summaryBox.style.display='none';
  const emailLateArea=document.getElementById('emailLateArea');if(emailLateArea)emailLateArea.classList.add('visible');
  try{ _syncTransferBtnPlacement(); }catch(_e){}
  const pBar=document.getElementById('pBar');if(pBar)pBar.style.width='0%';
  const pPct=document.getElementById('pPct');if(pPct)pPct.textContent='0%';
  const pMsg=document.getElementById('pMsg');if(pMsg)pMsg.textContent=t('starting');
  const progressFill=document.getElementById('progressFill');if(progressFill)progressFill.style.width='0%';
  const progressPct=document.getElementById('progressPct');if(progressPct)progressPct.textContent='0%';
  const progressPhase=document.getElementById('progressPhase');
  if(progressPhase){
    const phaseLabel=(aiOptEnabled&&!_allSelectedOptimized())?(t('s4_opt_title')||'AI Optimization + Generation'):(t('s4_title')||'Generation');
    progressPhase.textContent=phaseLabel;
  }
  const s3err=document.getElementById('s3err');if(s3err)s3err.innerHTML='';
}

function _listenOptProgressWiz(){
  var myJobId=jobId;
  // Retry sulla caduta dello stream: senza, la prima interruzione di rete
  // congelava la pagina a 0% per sempre (barra ferma, nessun errore visibile)
  // mentre il job proseguiva lato server. Stessa politica di listenProgress().
  var st=_sseRetryState();
  var finished=false;   // stato terminale raggiunto: non riconnettere
  _ensureEmailAreaVisible();
  _updateGenNoticeWarning();
  _autoRegisterEmailFromStorage(myJobId);
  function connect(){
  var es=new EventSource('/api/optimize_progress/'+myJobId);
  es.onmessage=function(ev){
    _sseRetryReset(st);
    var d=JSON.parse(ev.data);
    if(d.status==='error'){
      finished=true;es.close();_hideJobRunningModal(true,myJobId);_setCancelButtonMode('gen');showPErr(d.error||'Optimization error');unlockUI();return;
    }
    if(d.status==='cancelled'){
      finished=true;es.close();_hideJobRunningModal(true,myJobId);_setCancelButtonMode('gen');
      _legacyTxt('pMsg',t('opt_cancelled')||'Optimization cancelled');
      unlockUI();return;
    }
    if(d.status==='optimized'){
      finished=true;es.close();
      _setCancelButtonMode('gen');
      (async()=>{try{const est=await fetch('/api/optimize_estimate/'+jobId).then(r=>r.json());if(est.optimized_chapters)optimizedChapters=est.optimized_chapters;}catch(e){}})();
      aiOptEnabled=false;
      _updateAiOptUI();
      _legacyTxt('pMsg',t('opt_done')||'Text optimization complete!');
      _legacyW('pBar','100%');
      _legacyTxt('pPct','100%');
      const progressFill=document.getElementById('progressFill');if(progressFill)progressFill.style.width='100%';
      const progressPct=document.getElementById('progressPct');if(progressPct)progressPct.textContent='100%';
      const progressPhase=document.getElementById('progressPhase');if(progressPhase)progressPhase.textContent=t('opt_done')||'Optimization complete';
      // Show proceed button in cnA
      var cnA=document.getElementById('cnA');
      cnA.innerHTML='<div style="display:flex;flex-direction:column;gap:10px;align-items:center;margin-top:12px">'
        +'<button class="btn btn-ok" id="btnProceedGen" style="width:100%;max-width:400px">🎧 '+(t('opt_proceed_gen')||'Generate audiobook')+'</button>'
        +'<button class="btn btn-g" id="btnDownloadAbm" style="width:100%;max-width:400px">📥 '+(t('opt_download_abm')||'Download optimized project (.abm)')+'</button>'
        +'</div>';
      document.getElementById('btnProceedGen').onclick=function(){
        var bpg=document.getElementById('btnProceedGen');if(bpg.disabled)return;
        bpg.disabled=true;bpg.style.opacity='0.6';bpg.style.cursor='not-allowed';
        var bda=document.getElementById('btnDownloadAbm');if(bda){bda.disabled=true;bda.style.opacity='0.6';bda.style.cursor='not-allowed';}
        startGen();
      };
      document.getElementById('btnDownloadAbm').onclick=function(){
        fetch('/api/export_abm/'+jobId).then(function(r){if(!r.ok)throw new Error('Export failed');return r.blob();})
        .then(function(blob){var a=document.createElement('a');a.href=URL.createObjectURL(blob);
          a.download=(bookData&&bookData.title?bookData.title:'project')+'_optimized.abm';
          a.click();URL.revokeObjectURL(a.href);
        }).catch(function(e){alert('Error: '+e.message)});
      };
      unlockUI();return;
    }
    if(d.auto_generate_started){
      finished=true;es.close();
      _setCancelButtonMode('gen');
      const progressPhase=document.getElementById('progressPhase');if(progressPhase)progressPhase.textContent=t('s4_title')||'Generation';
      _showTransferQr(jobId, 'transferStartImg', 'transferStartArea');
      listenProgress();
      return;
    }
    // Update wizard + old progress
    var totalChars=d.opt_total_chars_extended||d.opt_total_chars||1;
    var doneChars=d.opt_processed_chars||0;
    var curChChars=d.opt_current_chapter_chars||0;
    var streamedChars=Math.min(d.opt_streamed_chars||0,curChChars);
    var workedChars=doneChars+streamedChars;
    var pct=Math.min(100,Math.round(workedChars/totalChars*100));
    _legacyW('pBar',pct+'%');
    _legacyTxt('pPct',pct+'%');
    // Come per la barra audio: un solo messaggio, gia' tradotto, per i due
    // riquadri. progressPhase mostrava la stringa cruda del server, in inglese
    // dentro un'interfaccia per il resto tradotta.
    let optMsg=tServerMsg(d.opt_progress_message);
    if(OPT_CHAPTER_RE.test(d.opt_progress_message||'')){
      optMsg=t('opt_chapter',{n:d.opt_current_chapter_num||0,tot:d.opt_progress_total||0,
                              title:String(d.opt_current_chapter||'').substring(0,40)});
    }
    _legacyTxt('pMsg',optMsg);
    const progressFill=document.getElementById('progressFill');if(progressFill)progressFill.style.width=pct+'%';
    const progressPct=document.getElementById('progressPct');if(progressPct)progressPct.textContent=pct+'%';
    const progressPhase=document.getElementById('progressPhase');if(progressPhase&&optMsg)progressPhase.textContent=optMsg;
    _updateJobRunningPct(pct,myJobId);

    var pChEl=document.getElementById('pCh');
    if(pChEl&&d.opt_current_chapter){pChEl.textContent='Cap. '+(d.opt_current_chapter_num||'?')+'/'+(d.opt_progress_total||'?')+': '+String(d.opt_current_chapter).substring(0,40);}
    if(d.opt_progress_total>0){var xChEl=document.getElementById('xCh');if(xChEl){xChEl.textContent=(d.opt_current_chapter_num||0)+' / '+d.opt_progress_total;xChEl.closest('.ps').style.display=''}}
    if(d.opt_elapsed_seconds>0){var el=document.getElementById('xEl');if(el){el.textContent=fmtTime(d.opt_elapsed_seconds);el.closest('.ps').style.display=''}}
    if(workedChars>0&&d.opt_elapsed_seconds>1&&totalChars>0){
      var cps=workedChars/d.opt_elapsed_seconds;
      var left=Math.max(0,totalChars-workedChars);
      var eta=Math.round(left/cps);
      var xEtaEl=document.getElementById('xEta');if(xEtaEl){xEtaEl.textContent=eta>0?'~'+fmtTime(eta):t('almost');xEtaEl.closest('.ps').style.display=''}
      var xSpdEl=document.getElementById('xSpd');if(xSpdEl){xSpdEl.textContent=Math.round(cps)+' '+t('cps');xSpdEl.closest('.ps').style.display=''}
    }
    if(workedChars>0){var xSzEl=document.getElementById('xSz');if(xSzEl){xSzEl.textContent=workedChars.toLocaleString(cl||'it')+' char';xSzEl.closest('.ps').style.display=''}}
  };
  es.onerror=function(){
    es.close();
    if(finished)return;
    _sseJobState('/api/optimize_progress/'+myJobId).then(function(state){
      if(finished)return;
      var wait=_sseRetryDelay(st,state);
      if(wait){setTimeout(connect,wait);return}
      // Esauriti i tentativi: il job prosegue lato server (e con l'email
      // registrata la consegna e' garantita), ma questa pagina non ha piu' un
      // canale di avanzamento. Dirlo, invece di restare muti a 0%.
      showPErr(t('sse_lost')||'Connection to the server was lost. Reload the page to see the progress: processing continues anyway.');
    });
  };
  }
  connect();
}

function showS3Err(msg){
  var s3err=document.getElementById('s3err');
  if(s3err){s3err.textContent=msg;s3err.style.color='var(--err)'}
}

// ═══════════════════ GENERATION ═══════════════════
function _showLangWarning(detail){
  return new Promise(resolve=>{
    _langWarnResolve=function(val){
      document.getElementById('langWarnModal').classList.remove('open');
      _langWarnResolve=null;
      resolve(val);
    };
    applyI18n();
    // `detail` arriva dal 409 language_mismatch e cambia solo il testo: li' la
    // lingua non e' "non riconosciuta", e' riconosciuta e non e' quella della
    // voce. Va detto nominando le due lingue, altrimenti l'utente non sa cosa
    // correggere. Deve stare DOPO applyI18n(), che riscrive i nodi data-t.
    if(detail){
      const voiceL=_langLabel(detail.voice_language||'')||(detail.voice_language||'');
      const bookL=detail.book_language?(_langLabel(detail.book_language)||detail.book_language):'';
      const key=bookL?'lang_mismatch_body':'lang_mismatch_body_unknown';
      const ttl=document.getElementById('langWarnTitle');
      if(ttl)ttl.textContent=t('lang_mismatch_title')||ttl.textContent;
      const body=document.getElementById('langWarnBody');
      if(body){
        const s=t(key)||'';
        if(s&&s!==key)body.textContent=s.replace('{voice}',voiceL).replace('{book}',bookL);
      }
    }
    document.getElementById('langWarnModal').classList.add('open');
  });
}

/* Avviso lingua libro/voce (409 language_mismatch da /api/generate).
   Non e' un divieto: un libro bilingue, o un testo pieno di citazioni, deve
   restare generabile. Se l'utente conferma, la stessa richiesta riparte con
   `confirm_language` e il flag resta acceso per il job, cosi' la domanda non
   si ripete a ogni generazione. */
/* Chiede al server se il libro e' nella lingua della voce e, se non lo e',
   mostra l'avviso. `true` = si procede. Non ferma mai una generazione per
   colpa propria: senza risposta, risposta illeggibile o servizio spento il
   wizard va avanti come prima di questo controllo. */
async function _precheckLanguage(){
  if(_langMismatchAck||!jobId)return true;
  try{
    const body={job_id:jobId,
      voice:(typeof getCurrentVoiceId==='function')?getCurrentVoiceId():'',
      lang:bookLangState.code||cl,
      selected_chapters:(typeof _getSelectedChapterIndexes==='function')?_getSelectedChapterIndexes():[]};
    const r=await fetch('/api/check_language',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const d=await r.json();
    if(!d||!d.mismatch)return true;
    return await _confirmLangMismatch(d);
  }catch(e){return true}
}

async function _confirmLangMismatch(d){
  const ok=await _showLangWarning({voice_language:d.voice_language||'',
                                   book_language:d.book_language||''});
  if(ok)_langMismatchAck=true;
  return ok;
}

/* Riporta il pannello allo stato "pronto a generare" dopo un blocco
   sincrono: nessun job e' partito, nessun pagamento e' stato consumato. */
function _abortGenUi(){
  const gp=document.getElementById('generationProgress');if(gp)gp.style.display='none';
  const pf=document.getElementById('panel4Footer');if(pf)pf.style.display='';
  unlockUI();generating=false;
}

// ═══════════════════ DONATE MODAL ═══════════════════
let _donateModalResolve=null;

function _shouldShowDonateModal(){
  // Show only if client has generated before (not first time) and not suppressed
  try{
    const gen=localStorage.getItem('abm_gen_count');
    if(!gen||parseInt(gen)<2)return false; // need 2+ generations
    const suppress=localStorage.getItem('abm_donate_dismiss');
    if(suppress){
      const until=parseInt(suppress);
      if(Date.now()<until)return false; // still suppressed
      localStorage.removeItem('abm_donate_dismiss'); // expired
    }
    return true;
  }catch(e){return false}
}

function _markGeneration(){
  // Increment generation counter so next time the modal can show
  try{
    const c=parseInt(localStorage.getItem('abm_gen_count')||'0');
    localStorage.setItem('abm_gen_count',String(c+1));
  }catch(e){}
}

function _suppressDonate(days){
  try{localStorage.setItem('abm_donate_dismiss',String(Date.now()+days*86400000))}catch(e){}
}

function _showDonateModal(){
  return new Promise(resolve=>{
    _donateModalResolve=resolve;
    applyI18n(); // ensure texts are up-to-date
    document.getElementById('donateModal').classList.add('open');
  });
}

function closeDonateModalX(){
  const m=document.getElementById('donateModal');
  if(!m||!m.classList.contains('open'))return;
  m.classList.remove('open');
  _suppressDonate(7); // X close → reappear after 7 days
  if(_donateModalResolve){_donateModalResolve(true);_donateModalResolve=null}
}

function onDonateModal(action){
  document.getElementById('donateModal').classList.remove('open');
  _suppressDonate(30); // donate or "already donated" → suppress 30 days
  if(_donateModalResolve){_donateModalResolve(true);_donateModalResolve=null}
}

function openDonateFromFooter(){
  applyI18n();
  document.getElementById('donateModal').classList.add('open');
}

async function startGen(){
  // Direct TTS generation (called from startCombinedGeneration or from old optimize→proceed flow)
  _restoredVoice='';
  try{const sr=await fetch('/api/admin/suspend');if(sr.ok){const sd=await sr.json();if(sd.suspended){alert('System under maintenance. Please try again in a few minutes.');return}}}catch(e){}
  if(!(await _validateLanguage()))return;
  let selectedChapters=_getSelectedChapterIndexes();
  if(selectedChapters.length===0){showErr('s3err',t('sel_err_none'));return}
  document.getElementById('s3err').innerHTML='';
  _showWizProgress();
  _setCancelButtonMode('gen');
  lockUI();
  try{
    const _genLang2=bookLangState.code||cl;
    _rememberLastLang(_genLang2);
    const payload={job_id:jobId,voice:getCurrentVoiceId(),rate:document.getElementById('vr').value,single_file:singleFile,output_format:outputFormat,podcast_base_url:podcastBaseUrl,lang:_genLang2,...getParenFlags()};
    if(selectedChapters)payload.selected_chapters=selectedChapters;
    if(_ttsQuotaAck)payload.quota_ack=true;
    if(_langMismatchAck)payload.confirm_language=true;
    Object.assign(payload,getVoiceOptions());
    let r=await fetch('/api/generate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    let d=await r.json();
    if(d.error_code==='language_mismatch'){
      if(!(await _confirmLangMismatch(d))){_abortGenUi();return}
      payload.confirm_language=true;
      r=await fetch('/api/generate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
      d=await r.json();
    }
    if(d.error){
      if(d.error_code==='selection_too_large'){
        const gp=document.getElementById('generationProgress');if(gp)gp.style.display='none';
        const pf=document.getElementById('panel4Footer');if(pf)pf.style.display='';
        showErr('s3err',d.error);unlockUI();return;
      }
      if(d.error_code==='job_terminated'){
        const gp=document.getElementById('generationProgress');if(gp)gp.style.display='none';
        const pf=document.getElementById('panel4Footer');if(pf)pf.style.display='';
        showErr('s3err',_jobTerminatedMsg(d));
        unlockUI();generating=false;return;
      }
      if(d.error_code==='free_tts_cap_reached'){_handleTtsCapReached(d);return;}
      if(d.error_code==='free_tts_quota_exhausted'){_handleTtsQuotaGate(d);return;}
      if(d.error_code==='free_quota_exhausted'||d.error_code==='payment_required'){
        // Path di retry/generazione post-ottimizzazione standalone: senza
        // questo case l'utente vedrebbe la stringa cruda del 402 e resterebbe
        // senza modale di pagamento (incidente "402 Speechify").
        _handlePremiumPaymentRequired(d);return;
      }
      if(_handleVcGenerateError(d)){
        const gp=document.getElementById('generationProgress');if(gp)gp.style.display='none';
        const pf=document.getElementById('panel4Footer');if(pf)pf.style.display='';
        unlockUI();generating=false;return;
      }
      if(d.error_code==='server_busy'){
        const gp=document.getElementById('generationProgress');if(gp)gp.style.display='none';
        const pf=document.getElementById('panel4Footer');if(pf)pf.style.display='';
        showErr('s3err',t('server_busy')||d.error);
        unlockUI();return
      }
      if(d.error_code==='concurrent_limit'){
        const gp=document.getElementById('generationProgress');if(gp)gp.style.display='none';
        const pf=document.getElementById('panel4Footer');if(pf)pf.style.display='';
        showErr('s3err',t('concurrent_limit')||d.error);
        unlockUI();return
      }
      if(d.error_code==='gemini_overload'){
        unlockUI();generating=false;
        document.getElementById('cnA').style.display='none';
        try{console.log('[abm] gemini_overload (sync /api/generate):', d);}catch(e){}
        _showGeminiOverloadModal(d);
        return;
      }
      showPErr(d.error);unlockUI();return
    }
    if(d.email_registered){emailRegistered=true;_updateGenNoticeWarning();}
    if(d.auto_batch_email){
      // Batch implicito server-side: l'email del pagamento e' gia' registrata
      // (email_registered=True sul job). Allinea il flag client cosi'
      // _updateGenNoticeWarning() nasconde il banner ATTENZIONE (contraddittorio)
      // e onBeforeUnload non invia il cancel-beacon.
      emailRegistered=true;
      _showAutoBatchNotice(d.auto_batch_email);
      _updateGenNoticeWarning();
    }
    // Ricalcola lo stato forzato ora che generating/emailRegistered sono
    // definitivi per questo job (vedi commento gemello sull'altro ramo di
    // /api/generate).
    if(typeof _acctApplyForcedEmail==='function')_acctApplyForcedEmail();
    _showTransferQr(jobId, 'transferStartImg', 'transferStartArea');
    listenProgress();
  }catch(e){showPErr('Error: '+e.message);unlockUI()}
}

function _showAutoBatchNotice(maskedEmail){
  // Job PREMIUM pagato portato in modalità batch: rende esplicito all'utente
  // che riceverà l'audiolibro via email (sull'indirizzo del pagamento) anche
  // se chiude la pagina. Banner persistente nell'area di generazione.
  if(!maskedEmail)return;
  // Da loggati il banner verde dell'account (#acctForcedNotice, sotto la
  // progress bar) dice gia' la stessa identica frase: mostrarne un secondo
  // sopra la barra duplicava il messaggio. Deleghiamo a _acctApplyForcedEmail,
  // che nasconde questo banner e tiene vivo solo quello dell'account.
  if(_acctLoggedIn()){
    const dup=document.getElementById('autoBatchNotice');
    if(dup)dup.style.display='none';
    _lockEmailLateBoxAutoBatch(maskedEmail);
    if(typeof _acctApplyForcedEmail==='function')_acctApplyForcedEmail();
    return;
  }
  let n=document.getElementById('autoBatchNotice');
  if(!n){
    n=document.createElement('div');
    n.id='autoBatchNotice';
    n.className='al al-ok';
    n.style.marginTop='10px';
    const host=document.getElementById('generationProgress')||document.getElementById('cnA');
    if(host&&host.parentNode){host.parentNode.insertBefore(n,host);}
    else if(host){host.appendChild(n);}
  }
  // Utente con account: la notifica e' forzata sull'email dell'account, non
  // e' un effetto del pagamento. Wording dedicato, email in chiaro.
  const tmpl=_acctLoggedIn()?t('acct_forced_notice'):(t('auto_batch_notify')||"Pagamento ricevuto: ti invieremo l'audiolibro via email a {email}. Puoi chiudere questa pagina.");
  n.textContent=tmpl.replace('{email}',_acctLoggedIn()?_acctMe.email:maskedEmail);
  n.style.display='block';
  _lockEmailLateBoxAutoBatch(maskedEmail);
}

function _lockEmailLateBoxAutoBatch(maskedEmail){
  // Job pagato con email gia' registrata (auto-batch su voucher o PayPal): la
  // notifica e' garantita, l'utente non deve inserire nulla. Mostriamo il box
  // di notifica precompilato e DISABILITATO (sola lettura) per coerenza, senza
  // il bottone d'invio. L'email reale (digitata per il voucher) e' in
  // localStorage; per PayPal usiamo l'indirizzo mascherato del pagamento.
  const input=document.getElementById('notifyEmailLate');
  if(input){
    let real='';
    try{real=(localStorage.getItem('abm_v_email')||'').trim();}catch(e){}
    input.value=(real&&/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(real))?real:(maskedEmail||'');
    input.disabled=true;
    input.readOnly=true;
  }
  const btn=document.getElementById('btnSubmitEmailLate');
  if(btn)btn.disabled=true;
  // Da loggati l'indirizzo non e' cambiabile (409 lato server): niente link.
  if(_acctLoggedIn()){const a=document.getElementById('emailLateArea');if(a)a.classList.remove('visible');return}
  _addAutoBatchChangeEmailLink();
}

function _addAutoBatchChangeEmailLink(){
  // L'indirizzo dell'auto-batch e' quello del pagamento: puo' non essere la
  // casella che l'utente controlla (incidente: notifica su email PayPal mentre
  // l'utente aspettava su un'altra) e finora il box era irrimediabilmente in
  // sola lettura. Offriamo di sbloccarlo e registrare un indirizzo diverso.
  const notice=document.getElementById('autoBatchNotice');
  if(!notice||document.getElementById('autoBatchChangeEmail'))return;
  const a=document.createElement('a');
  a.id='autoBatchChangeEmail';
  a.href='#';
  a.style.display='inline-block';
  a.style.marginTop='6px';
  a.style.fontSize='.9em';
  a.style.textDecoration='underline';
  a.style.cursor='pointer';
  a.textContent=t('auto_batch_change_email')||'Ricevi il link a un altro indirizzo';
  a.addEventListener('click',(e)=>{
    e.preventDefault();
    const input=document.getElementById('notifyEmailLate');
    if(input){
      input.disabled=false;
      input.readOnly=false;
      input.value='';
      try{input.focus()}catch(err){}
    }
    const btn=document.getElementById('btnSubmitEmailLate');
    if(btn)btn.disabled=false;
    const area=document.getElementById('emailLateArea');
    if(area)area.classList.add('visible');
    a.style.display='none';
  });
  notice.appendChild(document.createElement('br'));
  notice.appendChild(a);
}

// Su smartphone/tablet il QR di trasferimento e' inutile: non c'e' un secondo
// dispositivo che lo inquadri. Il bottone naviga direttamente al deep link
// /t/<token> (App Link/Universal Link): apre l'app se installata, altrimenti la
// pagina store di fallback.
// Solo Android e iOS/iPadOS: l'app esiste unicamente su quelle piattaforme.
// Il vecchio ramo generico (pointer:coarse + maxTouchPoints>1) prendeva anche i
// PC Windows con schermo touch, che si vedevano il bottone "Sposta su ..." al
// posto del QR (e un click che navigava via dalla pagina). L'iPad in UA-desktop
// resta coperto: _isIOSUA() gestisce il caso Macintosh + touch points.
function _isMobileLike(){
  return _isAndroidUA() || _isIOSUA();
}

// Package Android + custom scheme dell'app (stabili). Servono a costruire i
// deep link (intent:// su Android, abm:// su iOS).
var ABM_ANDROID_PKG = 'it.abm.audiobook_maker_mobile';
var ABM_SCHEME = 'abm';

function _isAndroidUA(){ try{ return /Android/i.test(navigator.userAgent||''); }catch(_e){ return false; } }
function _isIOSUA(){
  try{
    var ua = navigator.userAgent||'';
    if(/iPhone|iPad|iPod/i.test(ua)) return true;
    // iPad in UA-desktop (iPadOS 13+): Mac con touch screen.
    return /Macintosh/i.test(ua) && (navigator.maxTouchPoints||0) > 1;
  }catch(_e){ return false; }
}

// URL PRIMARIO (CTA) per aprire il job nell'app dal dispositivo stesso.
// Android: intent:// (scheme=abm) con package + fallback https. Serve perche'
// Chrome NON devia all'app una navigazione https SAME-ORIGIN
// (audiobook-maker.com -> audiobook-maker.com/t/...): regola App Links a tutela
// della navigazione web. L'intent:// bypassa la soppressione; app assente ->
// Chrome apre S.browser_fallback_url (pagina /t/ con lo store).
// iOS/altro: https (Universal Link) come CTA principale; su iOS il custom scheme
// abm:// e' offerto a parte come link secondario (vedi _appSchemeUrl).
function _appOpenUrl(token){
  var https = window.location.origin + '/t/' + encodeURIComponent(token);
  if(_isAndroidUA()){
    return 'intent://' + window.location.host + '/t/' + encodeURIComponent(token) +
           '#Intent;scheme=' + ABM_SCHEME + ';package=' + ABM_ANDROID_PKG +
           ';S.browser_fallback_url=' + encodeURIComponent(https) + ';end';
  }
  return https;
}

// Custom scheme abm://<host>/t/<token>: bypassa la soppressione same-origin di
// Safari (apre l'app anche se cliccato dentro la webapp sullo stesso dominio).
// Se l'app NON e' installata Safari mostra un errore: scelta accettata su iOS
// (bottone unico "Apri nell'app"), dove l'Universal Link same-origin sarebbe
// comunque inaffidabile.
function _appSchemeUrl(token){
  return ABM_SCHEME + '://' + window.location.host + '/t/' + encodeURIComponent(token);
}

// Su mobile ricabla il bottone dell'area transfer perche' apra il deep link
// dell'app invece del modale col QR ingrandito, e ne cambia la label:
// - Android: intent:// (apre l'app o va al sito) -> "Sposta su ..."
// - iOS: custom scheme abm:// (unico gancio affidabile) -> "Apri nell'app"
// - altro mobile: https.
function _bindTransferButtonForMobile(boxId, token){
  if(!_isMobileLike() || !token) return;
  var box = document.getElementById(boxId);
  if(!box) return;
  var btn = box.querySelector('button');
  if(!btn) return;
  var ios = _isIOSUA();
  var url = ios ? _appSchemeUrl(token) : _appOpenUrl(token);
  btn.onclick = function(){
    // Il transfer cede il job all'app: l'abbandono pagina NON e' una rinuncia.
    // Su Android l'apertura via intent:// fa navigare Chrome altrove -> scatta
    // beforeunload -> /api/cancel, che uccide il job appena trasferito nella
    // race col claim dell'app (email_registered non ancora impostato). Questo
    // flag sopprime quel cancel; se il transfer fallisce (app assente) il job
    // viene comunque ripulito dall'heartbeat-timeout server (60 s in
    // generazione, cleanup.CLEANUP_DONE_UNCLAIMED_SEC a libro finito).
    window._transferInitiated = true;
    window.location.href = url;
  };
  var span = btn.querySelector('[data-t]');
  if(span){
    var key = ios ? 'transfer_open_in_app' : 'transfer_cta_mobile';
    span.setAttribute('data-t', key);
    try{ if(typeof t==='function') span.textContent = t(key); }catch(_e){}
  }
}

// Il QR/bottone di trasferimento sull'app viene chiesto subito dopo l'avvio del
// job. Prima questa fetch era "best-effort" senza ritentativi: una singola
// caduta di rete in quell'istante (o un blip del server sotto carico) faceva
// sparire il bottone per TUTTA la durata del job, in silenzio. Ora si riprova
// con backoff sugli errori transitori (rete, 5xx); sui 4xx e sulle risposte
// valide ma senza QR ci si ferma subito, perche' ritentare non cambierebbe
// l'esito.
async function _showTransferQr(jobId, imgId, boxId, _attempt){
  if(!jobId) return;
  const attempt = _attempt || 0;
  const MAX_ATTEMPTS = 4;   // backoff 1s, 2s, 4s, 8s
  function _retry(err){
    if(attempt < MAX_ATTEMPTS){
      setTimeout(function(){ _showTransferQr(jobId, imgId, boxId, attempt+1); }, Math.pow(2, attempt)*1000);
      return;
    }
    try{ console.warn('[transfer] QR non ottenuto dopo '+(MAX_ATTEMPTS+1)+' tentativi:', err); }catch(_e){}
  }
  let r;
  try{
    r = await fetch('/api/transfer_qr/' + encodeURIComponent(jobId));
  }catch(e){ _retry(e); return; }
  if(!r.ok){
    if(r.status < 500){ try{ console.warn('[transfer] QR non disponibile: HTTP '+r.status); }catch(_e){} return; }
    _retry(new Error('HTTP '+r.status));
    return;
  }
  let d;
  try{ d = await r.json(); }catch(e){ _retry(e); return; }
  // Formato che l'app non importa (zip): nessun bottone, scelta voluta.
  if(d && d.unsupported) return;
  if(!d || !d.qr){
    // Risposta valida ma senza QR: problema lato server (es. libreria qrcode
    // assente). Ritentare non serve, ma lasciarne traccia in console si'.
    try{ console.warn('[transfer] QR vuoto nella risposta del server'); }catch(_e){}
    return;
  }
  const img = document.getElementById(imgId);
  const box = document.getElementById(boxId);
  if(img){ img.src = d.qr; }
  if(box){ box.hidden = false; }
  if(d.token){ _bindTransferButtonForMobile(boxId, d.token); }
  try{ _syncTransferBtnPlacement(); }catch(_e){}
}

// Posizione del bottone "Trasferisci sull'app" (solo quello del pannello di
// avanzamento, #transferStartArea):
//   - box email che chiede ancora l'indirizzo -> accanto al box (riga email);
//   - box email gia' risolto (conferma verde, o mai mostrato) e annullo
//     visibile -> a destra del bottone "Annulla ...", che altrimenti resta da
//     solo a tutta larghezza con il QR centrato sopra.
// Sposta il NODO, quindi il bottone conserva handler, QR gia' caricato e stato.
function _syncTransferBtnPlacement(){
  const area = document.getElementById('transferStartArea');
  if(!area) return;
  const slot = document.getElementById('transferCancelSlot');
  const row = document.querySelector('.email-transfer-row');
  const emailArea = document.getElementById('emailLateArea');
  const cnA = document.getElementById('cnA');
  const askingEmail = !!(emailArea && emailArea.classList.contains('visible')
                         && emailArea.querySelector('#notifyEmailLate'));
  const cancelVisible = !!(cnA && cnA.style.display !== 'none' && !cnA.hidden);
  const besideCancel = !askingEmail && cancelVisible;
  if(besideCancel && slot){
    if(area.parentNode !== slot) slot.appendChild(area);
    slot.hidden = area.hidden;
  }else{
    if(row && area.parentNode !== row) row.appendChild(area);
    if(slot) slot.hidden = true;
  }
}

// Popup col QR ingrandito, aperto dal bottone "Trasferisci sull'app". Il QR e`
// gia` stato scaricato da _showTransferQr in una img nascosta (holderId); qui lo
// si mostra in grande. Stesso wrapper .modal-overlay/.modal degli altri modali,
// costruito on-demand e autodistrutto alla chiusura.
function openTransferQrModal(holderId){
  const holder=document.getElementById(holderId||'transferStartImg');
  const src=holder?holder.src:'';
  if(!src) return;
  let ttl='Transfer to the app', hint='';
  try{const x=(typeof t==='function')?t('transfer_title'):null;if(x&&x!=='transfer_title')ttl=x;}catch(_e){}
  try{const x=(typeof t==='function')?t('transfer_hint'):null;if(x&&x!=='transfer_hint')hint=x;}catch(_e){}
  const prev=document.getElementById('transferQrModal');
  if(prev&&prev.parentNode)prev.parentNode.removeChild(prev);
  const overlay=document.createElement('div');
  overlay.className='modal-overlay open';
  overlay.id='transferQrModal';
  overlay.setAttribute('role','dialog');
  overlay.setAttribute('aria-modal','true');
  const modal=document.createElement('div');
  modal.className='modal';
  modal.style.maxWidth='360px';
  modal.style.textAlign='center';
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
  const img=document.createElement('img');
  img.src=src;
  img.alt='QR';
  img.style.width='280px';
  img.style.height='280px';
  img.style.maxWidth='100%';
  img.style.display='block';
  img.style.margin='0 auto';
  bodyDiv.appendChild(img);
  if(hint){
    const p=document.createElement('p');
    p.className='muted';
    p.style.fontSize='.85rem';
    p.style.marginTop='12px';
    // Solo "AudioBook Maker & Player" e` cliccabile (verso /get-app).
    const APP='AudioBook Maker & Player';
    const a=document.createElement('a');
    a.href='/get-app';
    a.target='_blank';
    a.rel='noopener';
    a.textContent=APP;
    a.style.color='inherit';
    a.style.textDecoration='underline';
    const i=hint.indexOf(APP);
    if(i>=0){
      p.appendChild(document.createTextNode(hint.slice(0,i)));
      p.appendChild(a);
      p.appendChild(document.createTextNode(hint.slice(i+APP.length)));
    }else{
      a.textContent=hint; // fallback: tutta la riga
      p.appendChild(a);
    }
    bodyDiv.appendChild(p);
  }
  modal.appendChild(head);
  modal.appendChild(bodyDiv);
  overlay.appendChild(modal);
  const close=()=>{if(overlay.parentNode)overlay.parentNode.removeChild(overlay);};
  closeBtn.addEventListener('click',close);
  overlay.addEventListener('click',(e)=>{if(e.target===overlay)close();});
  document.body.appendChild(overlay);
}

function listenProgress(){
  const st=_sseRetryState();
  const myJobId=jobId;
  _ensureEmailAreaVisible();
  _updateGenNoticeWarning();
  _autoRegisterEmailFromStorage(myJobId);
  function connect(){
    const es=new EventSource('/api/progress/'+myJobId+'?lang='+encodeURIComponent(cl||'en'));
    es.onmessage=ev=>{
      _sseRetryReset(st);
      const d=JSON.parse(ev.data);
      if(d.status==='error'){
        es.close();
        unlockUI();
        generating=false;
        document.getElementById('cnA').style.display='none';
        try{console.log('[abm] job error payload:', d);}catch(e){}
        if(d.error_kind==='gemini_overload'){
          // Restiamo nel wizard per mostrare il modal Gemini overload;
          // no resetAll. Passiamo myJobId per evitare di chiudere modal
          // di altri job concorrenti.
          _hideJobRunningModal(false,myJobId);
          _showGeminiOverloadModal(d);
        }else if(d.error==='Job not found'){
          // Job sparito a stream aperto: stesso messaggio del 404.
          _stopProgressJobGone(myJobId);
        }else{
          _hideJobRunningModal(true,myJobId);
          showPErr(d.error||'Errore');
        }
        return;
      }
      if(d.status==='cancelled'){
        es.close();_hideJobRunningModal(true,myJobId);
        // Kill della moderazione anti-abuso: motivo e data, mai il meccanismo.
        const _cmsg=d.error_code==='job_terminated'?_jobTerminatedMsg(d):t('cancelled_msg');
        _legacyTxt('pMsg',_cmsg,'var(--err)');
        document.getElementById('cnA').style.display='none';unlockUI();generating=false;
        if(d.error_code!=='job_terminated')_renderGeminiCancelSummary(d);
        return
      }

      const pct=d.progress_total>0?Math.round(d.progress_current/d.progress_total*100):0;
      window._sseLastProgressPct=pct;
      // Reidrata _payState dopo reload pagina: il server espone paid_eur
      // (quota gemini effettivamente pagata) nello stream SSE; senza questo,
      // il modal di cancel mostrerebbe "Importo versato: 0.00 EUR" dopo F5.
      if(typeof d.paid_eur==='number' && d.paid_eur>0 && !(_payState && _payState.gemini>0)){
        if(!_payState) _payState={total:0,gemini:0,llm:0,token:null,method:null};
        _payState.gemini=d.paid_eur;
        if(d.paid_method && !_payState.method) _payState.method=d.paid_method;
      }
      _updateGeminiCancelLockUI(pct);
      // Update both old and new progress elements
      _legacyTxt('pPct',pct+'%');
      _legacyW('pBar',pct+'%');
      // Un solo messaggio, gia' tradotto, per i due riquadri: progressPhase
      // mostrava la stringa cruda del server accanto a pMsg tradotto, e nello
      // stesso pannello convivevano due lingue.
      const msg=_bookQueueText(d.book_queue)||tServerMsg(d.progress_message);
      _legacyTxt('pMsg',msg);
      const progressFill=document.getElementById('progressFill');if(progressFill)progressFill.style.width=pct+'%';
      const progressPct=document.getElementById('progressPct');if(progressPct)progressPct.textContent=pct+'%';
      const progressPhase=document.getElementById('progressPhase');if(progressPhase&&msg)progressPhase.textContent=msg;
      _updateJobRunningPct(pct,myJobId);

      if(d.current_chapter)
        _legacyTxt('pCh','Cap. '+d.current_chapter_num+'/'+d.total_chapters+': '+d.current_chapter.substring(0,40));
      if(d.progress_total>0)
        _legacyTxt('xBlk',d.progress_current+' / '+d.progress_total);
      if(d.total_chapters>0)
        _legacyTxt('xCh',d.current_chapter_num+' / '+d.total_chapters);
      if(d.elapsed_seconds>0)
        _legacyTxt('xEl',fmtTime(d.elapsed_seconds));

      // In coda la velocita' misurata non dice nulla: vale la consegna
      // stimata dal worker.
      const _q=d.book_queue;
      if(_q&&_q.state!=='active'&&Number(_q.eta_s)>0)
        _legacyTxt('xEta','~'+fmtTime(Math.round(_q.eta_s)));
      else if(d.processed_chars>0&&d.elapsed_seconds>1&&d.total_chars>0){
        const cps=d.processed_chars/d.elapsed_seconds;
        const left=d.total_chars-d.processed_chars;
        const eta=Math.round(left/cps);
        _legacyTxt('xEta',eta>0?'~'+fmtTime(eta):t('almost'));
        _legacyTxt('xSpd',Math.round(cps)+' '+t('cps'));
      }
      if(d.bytes_generated>0)
        _legacyTxt('xSz',fmtBytes(d.bytes_generated));

      // M4B sub-bar update
      const m4bWrap=document.getElementById('m4bProgressWrap');
      const m4bBar=document.getElementById('m4bProgressBar');
      const m4bPct=document.getElementById('m4bPct');
      const m4bMsg=document.getElementById('m4bMsg');
      if(m4bWrap&&m4bBar&&m4bPct&&m4bMsg){
        if(d.m4b_progress_total&&d.m4b_progress_total>0){
          m4bWrap.style.display='block';
          m4bBar.value=d.m4b_progress_current||0;
          m4bPct.textContent=(d.m4b_progress_current||0)+'%';
          m4bMsg.textContent=tServerMsg(d.m4b_progress_message);
        }else{
          m4bWrap.style.display='none';
        }
      }

      if(d.status==='done'||d.status==='partial'){
        // 'partial' = completato con alcuni chunk saltati (oltre soglia): il
        // file è comunque prodotto e consegnato. Va trattato come stato
        // terminale, altrimenti la schermata di avanzamento resta bloccata.
        // Il ramo `d.failed_chunks>0` sotto mostra già l'avviso adeguato.
        es.close();
        generating=false;jobDone=true;
        _hideJobRunningModal(false,myJobId); // don't reset — keep jobId for download buttons
        unlockUI();
        _legacyTxt('pPct','100%');
        _legacyW('pBar','100%');
        _legacyTxt('pMsg',t('done_msg'),'var(--ok)');
        const progressFill=document.getElementById('progressFill');if(progressFill)progressFill.style.width='100%';
        const progressPct=document.getElementById('progressPct');if(progressPct)progressPct.textContent='100%';
        const progressPhase=document.getElementById('progressPhase');if(progressPhase)progressPhase.textContent=t('done_t');
        const m4bWrap=document.getElementById('m4bProgressWrap');if(m4bWrap)m4bWrap.style.display='none';

        if(d.m4b_failed){
          const warn=document.createElement('div');warn.className='al al-warn';warn.style.marginTop='10px';
          warn.textContent=t('m4b_warn_mp3');const _praHost=document.getElementById('pra');if(_praHost)_praHost.appendChild(warn);
        }
        if(d.failed_chunks>0){
          _legacyTxt('pMsg',t('done_msg')+' ('+t('chunks_skipped').replace('{n}',d.failed_chunks)+')','#d97706');
        }
        if(d.status==='partial'){
          // Oltre soglia: tratti muti nel file consegnato, l'utente deve saperlo.
          const pct=Math.max(1,Math.round((d.failed_chunks_ratio||0)*100));
          const warn=document.createElement('div');warn.className='al al-warn';warn.style.marginTop='10px';
          warn.textContent=t('partial_silent_warn').replace('{pct}',pct);const _praHost=document.getElementById('pra');if(_praHost)_praHost.appendChild(warn);
        }
        _legacyTxt('xEta','-');

        // Navigate to panel 5 (completion)
        _unlockStep(5);
        // Dettagli generazione: titolo libro + righe localizzate dal server
        // (stessi testi del blocco email di completamento; gen_details_html
        // è HTML server-generated con campi utente già escaped).
        const genDet=document.getElementById('genDetails');
        if(genDet){
          let h='';
          if(bookData&&bookData.title)h+='<div class="gen-details-title">'+esc(bookData.title)+'</div>';
          if(d.gen_details_html)h+='<div class="gen-details-lines">'+d.gen_details_html+'</div>';
          genDet.innerHTML=h;
          genDet.style.display=h?'':'none';
        }
        // Populate panel 5 download buttons
        const btnD=document.getElementById('btnD');
        const btnM=document.getElementById('btnM');
        const btnA=document.getElementById('btnA');
        const btnP=document.getElementById('btnP');
        const dlA=document.getElementById('dlA');
        if(dlA)dlA.style.display=''; // ensure visible (may have been hidden by goBackToChapters)
        // Pannello 5 condiviso: se prima c'era una traduzione (adopt -> audio),
        // rimetti titolo e testo del flusso audio.
        const _h5=document.getElementById('panel5Heading');
        if(_h5)_h5.textContent=t('p5_title')||'Audiobook Ready';
        _setPanel5Desc('p5_desc','Your audiobook is ready. Files remain available for 24 hours.');
        if(btnD)btnD.style.display='none';
        if(btnM)btnM.style.display='none';
        if(btnA)btnA.style.display='none';
        if(btnP)btnP.style.display='none';
        if(outputFormat==='zip_rss'){
          // Podcast: ZIP with chapter MP3s + RSS XML — btnP is the only primary download
          if(btnP){btnP.style.display=d.has_podcast?'':'none';btnP.onclick=()=>downloadPodcastZip();}
        } else if(singleFile){
          if(btnD)btnD.style.display='';
          // Single file (M4B / MP3): btnD repurposed as primary download button
          if(btnD){
            if(outputFormat==='mp3'){
              btnD.innerHTML='<svg class="btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" width="20" height="20"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg> <span>'+t('btn_dl_mp3')+'</span>';
              btnD.onclick=()=>downloadFile('mp3');
            } else if(d.m4b_failed && d.m4b_fallback_zip){
              // M4B fallito: offri il kit ZIP (MP3 + capitoli + script ffmpeg)
              btnD.innerHTML='&#x2B07;&#xFE0F; <span>'+t('btn_dl_m4b_kit')+'</span>';
              btnD.onclick=()=>downloadFile('m4bkit');
            } else {
              btnD.innerHTML='<svg class="btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" width="20" height="20"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg> <span>'+t('btn_dl_m4b')+'</span>';
              btnD.onclick=()=>downloadFile('m4b');
            }
          }
        } else {
          // Chapter ZIP: btnD is the primary ZIP download
          if(btnD){
            btnD.style.display='';
            btnD.innerHTML='&#x2B07;&#xFE0F; <span>'+t('btn_dl')+'</span>';
            btnD.onclick=()=>downloadFile('zip');
          }
        }
        // ABM button (always supplementary, when optimized text is available)
        if(btnA&&d.has_abm){btnA.style.display='';btnA.onclick=()=>downloadFile('abm');}
        // `_restored`: dopo un refresh il client non ha piu' l'elenco dei
        // capitoli (il server manda solo titolo e conteggio), quindi il
        // ritorno alla selezione porterebbe a una pagina vuota.
        const btnBackCh=document.getElementById('btnBackCh');if(btnBackCh)btnBackCh.style.display=(bookData&&bookData.total_chapters>1&&!bookData._restored)?'':'none';
        // Expiry info
        const expiryRow=document.getElementById('expiryRow');
        if(expiryRow&&d.expires_at){
          expiryRow.style.display='';
          const expiryInfo=document.getElementById('expiryInfo');
          if(expiryInfo){
            const expDate=new Date(d.expires_at*1000);
            expiryInfo.textContent=(t('expiry_info')||'File available until')+' '+expDate.toLocaleString();
          }
        }
        document.getElementById('cnA').style.display='none';
        _acctCloudInviteRender();
        goToStep(5);
        _showTransferQr(myJobId, 'transferDoneImg', 'transferDoneArea');

        // Heartbeat
        hbInterval=setInterval(()=>{if(jobId)navigator.sendBeacon('/api/heartbeat/'+jobId)},10000);
        if(jobId)navigator.sendBeacon('/api/heartbeat/'+jobId);
        document._hbVis=()=>{if(!document.hidden&&jobId&&jobDone)navigator.sendBeacon('/api/heartbeat/'+jobId)};
        document.addEventListener('visibilitychange',document._hbVis);
      }
    };
    // Il server chiude lo stream ogni mezz'ora e qui si riapre. Un 404
    // invece vuol dire che il job non c'e' piu': la pagina restava ferma
    // sull'ultima percentuale per ore (job 0u-VCxeB, 16/11/2026).
    es.onerror=()=>{
      es.close();
      if(!generating)return;
      _sseJobState('/api/progress/'+myJobId+'?lang='+encodeURIComponent(cl||'en')).then(state=>{
        if(!generating||myJobId!==jobId)return;
        if(state==='restart'||state==='restart_quota'){_stopProgressJobGone(myJobId,state);return}
        if(state==='gone'){_stopProgressJobGone(myJobId);return}
        const wait=_sseRetryDelay(st,state);
        if(wait){setTimeout(connect,wait);return}
        showPErr(t('sse_lost')||'Connection to the server was lost. Reload the page to see the progress: processing continues anyway.');
      });
    };
  }
  connect();
}

// EventSource non espone lo status HTTP: lo chiede una fetch, interrotta
// appena arrivano gli header perche' su un job vivo la risposta e' uno stream.
// 'gone' = 404, il job non c'e' piu'; 'recovering' = servizio in riavvio
// (502/504 di nginx a processo fermo, 503 job_recovering finche' il recovery
// non rilancia il job); '' = altro, o rete assente. 'restart' /
// 'restart_quota' = 404 `job_interrupted`: job gratuito che il riavvio del
// servizio non ha potuto riprendere (con quota caratteri restituita).
async function _sseJobState(url){
  const ctl=(typeof AbortController==='function')?new AbortController():null;
  try{
    const r=await fetch(url,{cache:'no-store',signal:ctl?ctl.signal:undefined});
    if(r.status===404){
      // Il corpo di un 404 e' un JSON breve: si legge prima di interrompere.
      let d=null;try{d=await r.json()}catch(e){}
      if(d&&d.error_code==='job_interrupted')return d.quota_restored?'restart_quota':'restart';
    }
    if(ctl)ctl.abort();
    if(r.status===404)return 'gone';
    if(r.status===502||r.status===503||r.status===504)return 'recovering';
    return '';
  }catch(e){return ''}
}

// Ritentativi di uno stream di avanzamento caduto. Dopo un deploy il job
// torna in memoria solo quando il recovery lo rilancia, anche minuti dopo
// con molti job in coda: in quello stato si insiste fino a
// SSE_RECOVER_MAX_MS (il 12/12/2026 la pagina si arrendeva in 30 s mentre
// il job ripartiva dopo 2 minuti). Per gli altri errori, SSE_MAX_RETRIES
// tentativi con attesa crescente.
const SSE_MAX_RETRIES=5;
const SSE_RECOVER_MAX_MS=10*60*1000;
const SSE_RECOVER_WAIT_MS=5000;
function _sseRetryState(){return {retries:0,recoverSince:null}}
function _sseRetryReset(st){st.retries=0;st.recoverSince=null}
// Attesa in ms prima di riconnettere, 0 = arrendersi.
function _sseRetryDelay(st,state){
  if(state==='recovering'){
    if(st.recoverSince===null)st.recoverSince=Date.now();
    return (Date.now()-st.recoverSince<SSE_RECOVER_MAX_MS)?SSE_RECOVER_WAIT_MS:0;
  }
  if(st.retries<SSE_MAX_RETRIES){st.retries++;return st.retries*2000}
  return 0;
}

// `why`: 'restart' / 'restart_quota' se il server dice che il job e' stato
// fermato da un riavvio e non e' ripartito (vedi _sseJobState).
function _stopProgressJobGone(id,why){
  unlockUI();
  generating=false;
  const cnA=document.getElementById('cnA');if(cnA)cnA.style.display='none';
  _hideJobRunningModal(true,id);
  if(why==='restart'||why==='restart_quota'){
    let msg=t('gen_job_restart')||'This conversion was stopped by a server update and could not be resumed. Start it again: if you enter your email, the conversion continues even if you close the page.';
    if(why==='restart_quota')msg+=' '+(t('gen_job_restart_quota')||'The characters of this book no longer count towards your monthly free quota.');
    showPErr(msg);
    return;
  }
  showPErr(t('gen_job_gone')||'This conversion was stopped and is no longer on the server. This happens when the page loses contact with the server for more than a minute, for example when the tab is in the background or the computer goes to sleep. Start it again and enter your email: with an email the conversion continues even if you close the page.');
}

// ═══════════════ RIPRESA DELLA SESSIONE DOPO UN REFRESH ═══════════════
// Il job vive sul server: ricaricare la pagina non lo ferma. La SPA pero'
// ripartiva dal form di upload, e chi aveva appena aggiornato la pagina
// credeva di aver perso il lavoro pagato (segnalazione del 18/09/2026: libro
// consegnato regolarmente, utente convinto del contrario, stesso libro
// rilanciato una seconda volta). All'avvio chiediamo al server i job di
// questo client e ci riagganciamo al piu' recente: barra di avanzamento se e'
// in corso, pannello di download se e' pronto.
//
// Limite dichiarato: i job vivono nella memoria del processo. Dopo un riavvio
// del servizio la lista torna vuota e la pagina resta al form — in quel caso
// il job o e' morto o prosegue in batch, e la consegna avviene per email.
let _jobRestored=false;
// Voce del job a cui la pagina si e' riagganciata. I selettori dopo il
// reload tornano alla voce standard di default: il cancel di un libro
// PREMIUM partiva come beacon diretto, senza modale ne' quota trattenuta
// mostrata (job 2D9_8NHF, 21/10/2026).
let _restoredVoice='';
function _activeJobVoiceId(){
  if(_jobRestored&&_restoredVoice)return _restoredVoice;
  return (typeof getCurrentVoiceId==='function')?getCurrentVoiceId():'';
}

// Percentuale gia' raggiunta secondo lo snapshot della lista: serve solo a non
// mostrare 0% nell'attesa del primo tick dello stream.
function _restoreEntryPct(e){
  if(!e)return 0;
  if(e.status==='optimizing'){
    const tot=e.opt_total_chars||0;
    return tot>0?Math.round((e.opt_processed_chars||0)/tot*100):0;
  }
  const tot=e.progress_total||0;
  return tot>0?Math.round((e.progress_current||0)/tot*100):0;
}

// Rimette nelle variabili globali lo stato che il reload ha azzerato e che solo
// il server conosce. Usata sia dal ripristino sia dal riaggancio di
// analyzeEpub (stesso file ricaricato mentre il job gira): senza, il pannello
// finale costruiva i bottoni con outputFormat di default e offriva un M4B dove
// il job produce uno ZIP.
function _rehydrateJobFromServer(d){
  if(!d)return;
  if(d.job_id)jobId=d.job_id;
  wizMode='audio';
  const fmt=d.output_format||outputFormat||'m4b';
  const sel=document.getElementById('vOut');
  const opt=sel?sel.querySelector('option[value="'+fmt+'"]'):null;
  if(sel&&opt){sel.value=fmt;onOutputChange();}
  else{outputFormat=fmt;singleFile=(fmt==='m4b'||fmt==='mp3');}
  if(typeof d.single_file==='boolean')singleFile=d.single_file;
  if(d.email_registered)emailRegistered=true;
  _restoredVoice=typeof d.voice==='string'?d.voice:'';
  if(!bookData){
    // Stub: il server manda titolo e numero di capitoli, non l'analisi
    // completa. `_restored` segnala che l'elenco dei capitoli non c'e': il
    // ritorno alla selezione resta nascosto, porterebbe a una pagina vuota.
    bookData={title:d.title||'',author:'',total_chapters:d.total_chapters||0,
              chapters:[],_restored:true};
  }
  _jobRestored=true;
}

function _showRestoreNotice(d,others){
  const card=document.getElementById('mainCard');
  if(!card)return;
  const old=document.getElementById('restoreNotice');if(old)old.remove();
  const box=document.createElement('div');
  box.id='restoreNotice';box.className='al al-i';
  const span=document.createElement('span');
  span.textContent=t(d.status==='done'?'restore_done':'restore_running',
                     {title:d.title||''});
  box.appendChild(span);
  if(others>0){
    const more=document.createElement('span');
    more.textContent=' '+t('restore_other');
    box.appendChild(more);
  }
  box.appendChild(document.createTextNode(' '));
  const a=document.createElement('a');
  a.href='#';a.textContent=t('restore_new');
  a.style.color='inherit';a.style.textDecoration='underline';
  a.onclick=(ev)=>{ev.preventDefault();box.remove();resetAll();};
  box.appendChild(a);
  card.insertBefore(box,card.firstChild);
}

async function _restoreActiveJob(){
  let list=[];
  try{
    const r=await fetch('/api/my_jobs',{headers:{'Accept':'application/json'}});
    if(!r.ok)return;
    const j=await r.json();
    list=(j&&j.jobs)||[];
  }catch(e){return}
  // Solo i job ancora in memoria sul server (`live`): sono gli unici che lo
  // stream SSE sa seguire. Le voci ricostruite dai soli download token restano
  // fuori — il loro posto e' il link nell'email di consegna.
  const cands=list.filter(e=>e&&e.live&&(e.status==='optimizing'||
                                         e.status==='generating'||
                                         e.status==='done'));
  if(!cands.length)return;
  // Nel frattempo l'utente puo' aver caricato un file: la sua azione vince.
  if(generating||jobDone||bookData||jobId)return;
  const d=cands[0];   // il server ordina dal piu' recente
  _rehydrateJobFromServer(d);
  if(d.status==='done'){
    // Nessuna ricostruzione manuale del pannello 5: il primo tick dello stream
    // e' gia' il payload di completamento e lo costruisce il codice di sempre
    // (bottoni per formato, dettagli, scadenza, QR).
    jobDone=true;
    listenProgress();
  }else{
    _showWizProgress();
    _unlockStep(4);goToStep(4);
    lockUI();
    _setWizPct(_restoreEntryPct(d));
    _setCancelButtonMode(d.status==='optimizing'?'opt':'gen');
    if(d.status==='optimizing')_listenOptProgressWiz();else listenProgress();
  }
  // _restoreActiveJob() e _acctBoot() partono in parallelo (vedi il chiamante
  // comune): a questo punto generating/emailRegistered sono definitivi per il
  // job ripristinato, ricalcola lo stato forzato invece di lasciare quello
  // (sbagliato, perche' generating era ancora false) calcolato al boot.
  if(typeof _acctApplyForcedEmail==='function')_acctApplyForcedEmail();
  _showRestoreNotice(d,cands.length-1);
}

// ---- Gate quota mensile voci standard (402 free_tts_quota_exhausted) ----
// Il server accetta il job oltre quota solo con email registrata: il modale
// raccoglie l'indirizzo, lo registra su /api/register_email (stesso payload
// del box "avvisami via email") e rilancia la generazione con quota_ack.
function _handleTtsQuotaGate(d){
  const gp=document.getElementById('generationProgress');if(gp)gp.style.display='none';
  const pf=document.getElementById('panel4Footer');if(pf)pf.style.display='';
  unlockUI();generating=false;
  const fmt=(n)=>{n=Number(n)||0;try{return n.toLocaleString()}catch(e){return String(n)}};
  const body=document.getElementById('ttsQuotaBody');
  if(body){
    const used=fmt(d.quota_used_chars),limit=fmt(d.quota_limit_chars),chars=fmt(d.chars_selected);
    let txt=t('tts_quota_body',{used:used,limit:limit,chars:chars});
    if(!txt||txt==='tts_quota_body')txt='This month you have already converted '+used+' characters with the standard voices (free limit: '+limit+'). This book adds '+chars+'.';
    body.textContent=txt;
  }
  const inp=document.getElementById('ttsQuotaEmail');
  if(inp){
    inp.placeholder=t('tts_quota_email_ph')||'Your email';
    if(!inp.value){
      let s='';try{s=(localStorage.getItem('abm_v_email')||'').trim()}catch(e){}
      if(!s&&lastVoucherEmail)s=lastVoucherEmail;
      inp.value=s;
    }
  }
  const err=document.getElementById('ttsQuotaErr');if(err){err.style.display='none';err.textContent=''}
  const m=document.getElementById('ttsQuotaModal');if(m)m.classList.add('open');
  try{if(inp)inp.focus()}catch(e){}
}
// Tetto mensile delle voci standard: nessuna email lo supera, quindi qui non
// si apre il modale del gate ma si mostra l'errore con il residuo azzerato.
function _handleTtsCapReached(d){
  const gp=document.getElementById('generationProgress');if(gp)gp.style.display='none';
  const pf=document.getElementById('panel4Footer');if(pf)pf.style.display='';
  const fmt=(n)=>{n=Number(n)||0;try{return n.toLocaleString()}catch(e){return String(n)}};
  const cap=fmt(d&&d.quota_cap_chars),used=fmt(d&&d.quota_used_chars);
  let txt=t('tts_cap_msg',{used:used,cap:cap});
  if(!txt||txt==='tts_cap_msg')txt='You have reached this month\'s ceiling for the standard voices ('+used+' of '+cap+' characters). The counter resets at the start of next month; the premium voices stay available now.';
  showErr('s3err',txt);
  unlockUI();generating=false;
}
function closeTtsQuotaModal(){const m=document.getElementById('ttsQuotaModal');if(m)m.classList.remove('open')}
async function _submitTtsQuotaGate(){
  const inp=document.getElementById('ttsQuotaEmail');
  const email=((inp&&inp.value)||'').trim();
  const err=document.getElementById('ttsQuotaErr');
  const showE=(msg)=>{if(err){err.textContent=msg;err.style.display=''}};
  if(!email||!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)){showE(t('tts_quota_email_invalid')||'Please enter a valid email address.');return}
  const btn=document.getElementById('ttsQuotaGo');if(btn)btn.disabled=true;
  try{
    lastVoucherEmail=email;try{localStorage.setItem('abm_v_email',email)}catch(e){}
    const dlType=(outputFormat==='zip_rss')?'podcast':(singleFile?'audio':'chapters');
    const p={job_id:jobId,email:email,download_type:dlType,lang:cl};
    if(dlType==='podcast'){const urlInput=document.getElementById('podcastUrlInput');p.base_url=urlInput?urlInput.value.trim():'';}
    const r=await fetch('/api/register_email',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(p)});
    const d=await r.json();
    if(d.error){showE(d.error);return}
    emailRegistered=true;_ttsQuotaAck=true;
    const late=document.getElementById('notifyEmailLate');if(late&&!late.value)late.value=email;
    const noticeEl=document.getElementById('genActiveNoticeText');
    if(noticeEl&&t('gen_active_notice_email'))noticeEl.textContent=t('gen_active_notice_email').replace('{0}',email);
    try{_updateGenNoticeWarning()}catch(e){}
    closeTtsQuotaModal();
    retryGeneration();
  }catch(e){showE(String(e))}
  finally{if(btn)btn.disabled=false}
}

function retryGeneration(){
  document.getElementById('cnA').innerHTML='<button class="btn btn-danger" id="btnC">⏹️ '+(t('btn_cancel')||'Cancel')+'</button>';
  document.getElementById('btnC').onclick=cancelJob;
  document.querySelectorAll('#pra .ps').forEach(el=>{el.style.display=''});
  _legacyTxt('pMsg','','');
  _legacyTxt('pPct','0%');
  startGen();
}

// Imposta label + handler del bottone Annulla in base al contesto:
//   'opt' = ottimizzazione AI in corso  →  'Annulla ottimizzazione' / cancelOptimization
//   'gen' = generazione audio TTS       →  'Annulla' / cancelJob
function _setCancelButtonMode(mode){
  var btnC=document.getElementById('btnC');
  var btnCancelOpt=document.getElementById('btnCancelOpt');
  if(mode==='opt'){
    if(btnC)btnC.style.display='none';
    if(btnCancelOpt){btnCancelOpt.style.display='';btnCancelOpt.onclick=cancelOptimization}
  }else{
    if(btnC){btnC.style.display='';btnC.onclick=cancelJob}
    if(btnCancelOpt)btnCancelOpt.style.display='none';
  }
}

// Annullamento dell'ottimizzazione AI. Su un job pagato chiede conferma: il
// bottone compare appena chiuso il pagamento, e un tocco accidentale (job
// LnRy1Zl1, 26/10/2026: annullato un secondo dopo l'avvio) trasformava il
// pagamento in un buono che l'utente non vedeva, e che quindi pagava di nuovo.
function cancelOptimization(){
  if(!jobId)return;
  var jid=jobId;
  var ps=(typeof _payState==='object' && _payState) ? _payState : {};
  return fetch('/api/cancel_preview/'+jid,{credentials:'same-origin'}).then(function(r){
    return r.ok ? r.json() : null;
  }).catch(function(){return null;}).then(function(d){
    // Importo dal server (sopravvive a F5); _payState solo se la lettura fallisce.
    var paid=d && typeof d.paid_eur==='number' ? d.paid_eur : (Number(ps.total)||0);
    var method=(d && d.paid_method) || ps.method || '';
    if(!(paid>0)) return _cancelOptimizationNow(jid, 0, '');
    return _confirmCancelOptModal(paid, method).then(function(yes){
      return yes ? _cancelOptimizationNow(jid, paid, method) : false;
    });
  });
}

// Invia l'annullamento e riporta la pagina allo stato iniziale solo se il
// server lo accetta: con la conferma aperta l'ottimizzazione puo' essere finita
// e passata alla sintesi (404), e il bottone di avvio non deve ricomparire su
// un job che sta ancora lavorando.
function _cancelOptimizationNow(jid, paid, method){
  return fetch('/api/cancel_optimize/'+jid,{method:'POST',credentials:'same-origin'}).then(function(r){
    return r.ok;
  }).catch(function(){
    try{navigator.sendBeacon('/api/cancel_optimize/'+jid);}catch(e){}
    return true;
  }).then(function(ok){
    if(!ok) return false;
    _resetAfterOptCancel();
    if(paid>0) _showOptCancelRefundModal(paid, method);
    return true;
  });
}

// Dove finisce il rimborso di un'ottimizzazione annullata
// (generation_engine._refund_job_payment): il buono usato torna carico, un
// pagamento PayPal diventa un buono nuovo spedito per email, mai un accredito.
function _optRefundText(paid, method){
  var txt=(method==='voucher')
    ? _tOr('opt_cancel_refund_voucher','The {paid} EUR you paid goes back to your voucher: to start again, enter the same code at the payment step.')
    : _tOr('opt_cancel_refund_paypal','The {paid} EUR you paid will not be returned through PayPal: you will receive it as a voucher, with the code sent to your email address. Enter the code at the payment step to start again without paying twice.');
  return txt.replace('{paid}', Number(paid).toFixed(2));
}

// Conferma dell'annullamento di un'ottimizzazione pagata. Promise<bool>.
function _confirmCancelOptModal(paid, method){
  return new Promise(function(resolve){
    var m=_mkCancelModal('cancelOptConfirmModal',
      _tOr('opt_cancel_confirm_title','Cancel the optimization?'), resolve);
    _cancelModalText(m, _tOr('opt_cancel_confirm_body','You have already paid for this job and it is in progress: if you cancel it now, it stops.'));
    _cancelModalText(m, _optRefundText(paid, method));
    _cancelModalChoice(m, _tOr('opt_cancel_confirm_no','Continue'), _tOr('cancel_confirm_yes','Yes, cancel'));
  });
}

// Dopo l'annullamento di un job pagato la pagina torna al bottone di avvio:
// senza questo avviso il buono passava inosservato e l'utente ripagava.
function _showOptCancelRefundModal(paid, method){
  var m=_mkCancelModal('optCancelRefundModal', _tOr('opt_cancelled','Optimization cancelled.'), null);
  _cancelModalText(m, _optRefundText(paid, method));
  _cancelModalOk(m, _tOr('news_modal_ok','Got it'));
}

function _resetAfterOptCancel(){
  _legacyTxt('pMsg',t('opt_cancelled')||'Optimisation cancelled');
  _setCancelButtonMode('gen');
  unlockUI();
  const genProgress=document.getElementById('generationProgress');if(genProgress)genProgress.style.display='none';
  const panel4Footer=document.getElementById('panel4Footer');if(panel4Footer)panel4Footer.style.display='';
  const genActiveNotice=document.getElementById('generationActiveNotice');if(genActiveNotice)genActiveNotice.style.display='none';
  const emailLateArea=document.getElementById('emailLateArea');if(emailLateArea)emailLateArea.classList.remove('visible');
  try{ _syncTransferBtnPlacement(); }catch(_e){}
  const aiOptCard=document.getElementById('aiOptCard');if(aiOptCard)aiOptCard.style.display='';
  const summaryBox=document.getElementById('summaryBox');if(summaryBox)summaryBox.style.display='';
  const btnGen=document.getElementById('btnGenerate');if(btnGen){btnGen.disabled=false;btnGen.innerHTML='<span data-t="btn_gen">'+t('btn_gen')+'</span>'}
  const cnA=document.getElementById('cnA');if(cnA)cnA.style.display='none';
}

// Helper: crea un modal-overlay neutro (titolo + body container + footer).
// Ritorna {root, body, footer, close(v?)} dove close rimuove l'overlay e
// (se passata) risolve la Promise associata.
function _mkCancelModal(modalId, titleText, resolveFn){
  var old=document.getElementById(modalId); if(old)old.remove();
  var ov=document.createElement('div');
  ov.id=modalId;
  ov.className='modal-overlay open';
  ov.style.cssText='position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:9999;color:#111';
  var box=document.createElement('div');
  box.className='modal';
  box.style.cssText='max-width:520px;background:#fff;color:#111;border-radius:12px;padding:0;box-shadow:0 10px 40px rgba(0,0,0,.25)';
  var head=document.createElement('div');
  head.className='modal-head';
  head.style.cssText='padding:18px 22px 12px;border-bottom:1px solid #e5e7eb';
  var h2=document.createElement('h2');
  h2.style.cssText='margin:0;font-size:1.15em;color:#111;font-weight:700';
  h2.textContent=titleText;
  head.appendChild(h2);
  var body=document.createElement('div');
  body.className='modal-body';
  body.style.cssText='padding:14px 22px 18px;color:#111;line-height:1.5';
  var footer=document.createElement('div');
  footer.style.cssText='margin-top:18px;text-align:right';
  body.appendChild(footer);
  box.appendChild(head);
  box.appendChild(body);
  ov.appendChild(box);
  document.body.appendChild(ov);
  var settled=false;
  function close(v){
    if(settled) return;
    settled=true;
    ov.remove();
    if(resolveFn) resolveFn(v);
  }
  ov.addEventListener('click', function(ev){ if(ev.target===ov) close(false); });
  return {root:ov, body:body, footer:footer, close:close};
}

// Mattoni dei modali di annullamento costruiti con _mkCancelModal.
function _cancelModalText(m, text){
  var p=document.createElement('p');
  p.style.cssText='margin:0 0 12px;color:#1f2937';
  p.textContent=text;
  m.body.insertBefore(p, m.footer);
  return p;
}
function _cancelModalChoice(m, noText, yesText){
  var btnNo=document.createElement('button');
  btnNo.className='btn';
  btnNo.style.cssText='padding:8px 16px;border-radius:8px;background:#e5e7eb;color:#111;border:none;font-weight:600;cursor:pointer;margin-right:8px';
  btnNo.textContent=noText;
  btnNo.addEventListener('click', function(){ m.close(false); });
  var btnYes=document.createElement('button');
  btnYes.className='btn btn-danger';
  btnYes.style.cssText='padding:8px 16px;border-radius:8px;background:#dc2626;color:#fff;border:none;font-weight:600;cursor:pointer';
  btnYes.textContent=yesText;
  btnYes.addEventListener('click', function(){ m.close(true); });
  m.footer.appendChild(btnNo);
  m.footer.appendChild(btnYes);
}
function _cancelModalOk(m, text){
  var btnOk=document.createElement('button');
  btnOk.className='btn btn-primary';
  btnOk.style.cssText='padding:8px 16px;border-radius:8px;background:var(--ac,#4f46e5);color:#fff;border:none;font-weight:600;cursor:pointer';
  btnOk.textContent=text;
  btnOk.addEventListener('click', function(){ m.close(); });
  m.footer.appendChild(btnOk);
}

// Modal di conferma cancel per voci PREMIUM (Gemini): l'utente sta per
// rinunciare a parte dell'importo gia' versato. Promise<bool>.
// `amounts`: trattenuto/rimborso calcolati dal server (/api/cancel_preview,
// campo cancel_amounts). Assente: stima sull'avanzamento.
function _confirmCancelGeminiModal(paid, pct, amounts){
  return new Promise(function(resolve){
    function _tf(k, fallback){var v=t(k); return (v===k||!v)?fallback:v;}
    var paidNum=Number(paid)||0;
    var pctNum=Math.max(0,Math.min(100, Math.round(Number(pct)||0)));
    var refundEst=(amounts && typeof amounts.refund_eur==='number')
      ? amounts.refund_eur
      : Math.max(0, paidNum * (100 - pctNum) / 100 - 0.34);
    var noPartial=!!(amounts && amounts.partial_audio===false);
    var m=_mkCancelModal('cancelConfirmModal',
      _tf('cancel_confirm_title','Annullare la generazione?'), resolve);
    _cancelModalText(m, noPartial
      ? _tf('cancel_confirm_body_nopartial','Stai per annullare la generazione delle voci PREMIUM. Verrà trattenuta la parte dell\'importo versato che copre i capitoli già generati e riceverai il rimborso del resto. L\'audio parziale non viene consegnato.')
      : _tf('cancel_confirm_body','Stai per annullare la generazione delle voci PREMIUM. Riceverai l\'audio parziale già generato, ma una parte dell\'importo versato sarà trattenuta per coprire il costo del servizio già consumato.'));
    var ul=document.createElement('ul');
    ul.style.cssText='margin:0 0 12px;padding-left:8px;color:#1f2937;list-style:none';
    var lines=[
      _tf('cancel_confirm_paid','Importo versato: {paid} EUR').replace('{paid}', paidNum.toFixed(2)),
      _tf('cancel_confirm_progress','Avanzamento attuale: {pct}%').replace('{pct}', String(pctNum)),
      _tf('cancel_confirm_refund_est','Rimborso stimato: ~{refund} EUR').replace('{refund}', refundEst.toFixed(2))
    ];
    lines.forEach(function(txt){
      var li=document.createElement('li');
      li.style.cssText='margin:4px 0';
      li.textContent='• '+txt;
      ul.appendChild(li);
    });
    m.body.insertBefore(ul, m.footer);
    _cancelModalChoice(m, _tf('cancel_confirm_no','Continua generazione'), _tf('cancel_confirm_yes','Sì, annulla'));
  });
}

// Modal informativo: il server ha rifiutato il cancel perche' il job e'
// oltre la soglia di lock (ABM_GEMINI_CANCEL_LOCK_PCT).
function _showCancelLockedModal(lockPct){
  function _tf(k, fallback){var v=t(k); return (v===k||!v)?fallback:v;}
  var lockNum=Math.max(0,Math.min(100, Math.round(Number(lockPct)||70)));
  var m=_mkCancelModal('cancelLockedModal',
    _tf('cancel_locked_title','Annullamento non disponibile'), null);
  _cancelModalText(m, _tf('cancel_locked_body','La generazione è ormai oltre il {lock}% del completamento. Per non perdere quasi tutto l\'importo versato, attendi il completamento.').replace('{lock}', String(lockNum)));
  _cancelModalOk(m, _tf('news_modal_ok','Ho capito'));
}

// Renderizza link MP3 parziale + refund summary post-cancel voci PREMIUM.
// d e' il payload SSE con campi opzionali partial_download_url e cancel_meta
// (paid_eur, retained_eur, refund_eur, progress_pct, partial_audio_delivered).
function _renderGeminiCancelSummary(d){
  if(!d || (!d.cancel_meta && !d.partial_download_url)) return;
  function _tf(k, fb){var v=t(k); return (v===k||!v)?fb:v;}
  var host=document.getElementById('pra');
  if(!host) return;
  var existing=document.getElementById('geminiCancelSummary');
  if(existing) existing.remove();
  var box=document.createElement('div');
  box.id='geminiCancelSummary';
  box.style.cssText='margin-top:18px;padding:16px;background:#fff7ed;border:1px solid #fed7aa;border-radius:8px;color:#111;max-width:560px';
  if(d.partial_download_url){
    var dlWrap=document.createElement('div');
    dlWrap.style.cssText='margin-bottom:12px;text-align:center';
    var a=document.createElement('a');
    a.href=d.partial_download_url;
    a.setAttribute('rel','noopener');
    a.style.cssText='display:inline-block;background:#8b5cf6;color:#fff;padding:10px 20px;border-radius:6px;text-decoration:none;font-weight:600';
    a.textContent=_tf('cancel_partial_dl','Scarica audio parziale (MP3)');
    dlWrap.appendChild(a);
    box.appendChild(dlWrap);
  }
  var cm=d.cancel_meta||{};
  var paid=Number(cm.paid_eur||0).toFixed(2);
  var ret=Number(cm.retained_eur||0).toFixed(2);
  var ref=Number(cm.refund_eur||0).toFixed(2);
  var summary=document.createElement('p');
  summary.style.cssText='margin:0;color:#374151;font-size:.95em;text-align:center';
  summary.textContent=_tf('cancel_summary','Versati {paid} EUR · Trattenuti {retained} EUR · Rimborsati {refund} EUR').replace('{paid}',paid).replace('{retained}',ret).replace('{refund}',ref);
  box.appendChild(summary);
  host.appendChild(box);
}

// Disabilita il pulsante Cancel quando il job voci PREMIUM e' oltre la
// soglia client-side (default 70). La gate finale e' comunque server-side
// in /api/cancel (ABM_GEMINI_CANCEL_LOCK_PCT). Tooltip via title attribute.
var _GEMINI_CANCEL_LOCK_PCT_CLIENT = 70;
function _updateGeminiCancelLockUI(pct){
  var btnC = document.getElementById('btnC');
  if(!btnC) return;
  var voice = _activeJobVoiceId();
  if(!_isGeminiVoiceId(voice)){
    if(btnC.disabled && btnC.dataset.lockedByCancelFloor==='1'){
      btnC.disabled=false;
      btnC.title='';
      delete btnC.dataset.lockedByCancelFloor;
    }
    return;
  }
  var p = Math.max(0, Math.min(100, Math.round(Number(pct)||0)));
  if(p > _GEMINI_CANCEL_LOCK_PCT_CLIENT){
    function _tf(k, fb){var v=t(k); return (v===k||!v)?fb:v;}
    btnC.disabled=true;
    btnC.dataset.lockedByCancelFloor='1';
    btnC.title=_tf('cancel_locked_body','La generazione è ormai oltre il {lock}% del completamento.').replace('{lock}', String(_GEMINI_CANCEL_LOCK_PCT_CLIENT));
  } else if(btnC.dataset.lockedByCancelFloor==='1'){
    btnC.disabled=false;
    btnC.title='';
    delete btnC.dataset.lockedByCancelFloor;
  }
}

function _completeCancelUI(){
  generating=false;
  unlockUI();
  const genProgress=document.getElementById('generationProgress');if(genProgress)genProgress.style.display='none';
  const panel4Footer=document.getElementById('panel4Footer');if(panel4Footer)panel4Footer.style.display='';
  const genActiveNotice=document.getElementById('generationActiveNotice');if(genActiveNotice)genActiveNotice.style.display='none';
  const emailLateArea=document.getElementById('emailLateArea');if(emailLateArea)emailLateArea.classList.remove('visible');
  try{ _syncTransferBtnPlacement(); }catch(_e){}
  const aiOptCard2=document.getElementById('aiOptCard');if(aiOptCard2)aiOptCard2.style.display='';
  const summaryBox2=document.getElementById('summaryBox');if(summaryBox2)summaryBox2.style.display='';
  _legacyW('pBar','0%');_legacyTxt('pPct','0%');
  const progressFill=document.getElementById('progressFill');if(progressFill)progressFill.style.width='0%';
  const progressPct=document.getElementById('progressPct');if(progressPct)progressPct.textContent='0%';
  ['xBlk','xCh','xEl','xEta','xSz','xSpd'].forEach(id=>{const el=document.getElementById(id);if(el)el.textContent='—'});
  _legacyTxt('pMsg','','');
  document.querySelectorAll('#pra .ps').forEach(el=>{el.style.display=''});
  const btnGen=document.getElementById('btnGenerate');if(btnGen){btnGen.disabled=false;const sp=document.createElement('span');sp.setAttribute('data-t','btn_gen');sp.textContent=t('btn_gen');btnGen.replaceChildren(sp);}
  const cnA=document.getElementById('cnA');if(cnA)cnA.style.display='none';
  updateSelection();
}

function cancelJob(){
  if(!jobId||!generating)return;
  var voice=_activeJobVoiceId();
  // Tutte le voci PREMIUM chiedono conferma: il cancel trattiene la quota
  // gia' sintetizzata (VoxCPM/Speechify compresi, senza audio parziale).
  if(_isGeminiVoiceId(voice)||_isSpeechifyVoiceId(voice)||_isCatalogVoiceId(voice)){
    // Snapshot autoritativo dal server: paid_eur viene letto da
    // job.payment.total_eur (stessa fonte usata dal refund handler).
    // Evita race condition con SSE quando l'utente fa F5 e clicca cancel
    // prima che arrivi il primo evento progress (con _payState.gemini
    // ancora a 0 -> modal mostrava "Importo versato: 0.00 EUR").
    var paidFallback=(window._payState && _payState.gemini) ? Number(_payState.gemini)||0 : 0;
    var pctFallback=Number(window._sseLastProgressPct||0);
    fetch('/api/cancel_preview/'+jobId,{credentials:'same-origin'}).then(function(r){
      return r.ok ? r.json() : null;
    }).catch(function(){return null;}).then(function(d){
      if(d && d.locked){
        _showCancelLockedModal(Number(d.lock_pct)||70);
        return;
      }
      var paid=d && typeof d.paid_eur==='number' ? d.paid_eur : paidFallback;
      var pct=d && typeof d.progress_pct==='number' ? d.progress_pct : pctFallback;
      _confirmCancelGeminiModal(paid, pct, d && d.cancel_amounts).then(function(yes){
        if(!yes) return;
        // force=1: il modale di conferma è già un'azione esplicita dell'utente,
        // by-passa la guardia server email_registered (che resta attiva solo per
        // l'unload implicito della pagina).
        fetch('/api/cancel/'+jobId+'?force=1',{method:'POST',credentials:'same-origin'}).then(function(r){
          if(r.status===409){
            return r.json().then(function(d){
              _showCancelLockedModal((d&&d.lock_pct)||70);
              return null;
            });
          }
          _completeCancelUI();
          return null;
        }).catch(function(){
          try{navigator.sendBeacon('/api/cancel/'+jobId+'?force=1');}catch(e){}
          _completeCancelUI();
        });
      });
    });
    return;
  }
  navigator.sendBeacon('/api/cancel/'+jobId+'?force=1');
  _completeCancelUI();
}

function retryGen(){retryGeneration()}

function _fmtBytes(n){
  if(!n||n<1024)return (n||0)+' B';
  if(n<1048576)return (n/1024).toFixed(0)+' KB';
  return (n/1048576).toFixed(1)+' MB';
}
function _setBtnLoading(btn,labelHtml){
  if(!btn)return;
  btn.disabled=true;
  btn.classList.add('btn-loading');
  btn.innerHTML='<span>'+labelHtml+'</span>';
}
function _clearBtnLoading(btn,html){
  if(!btn)return;
  btn.classList.remove('btn-loading');
  btn.disabled=false;
  if(html!==undefined)btn.innerHTML=html;
}
// Top-of-page transient toast for download start (matches /dl/<token> page UX).
let _dlToastEl=null,_dlToastTimer=null;
function _showDlToast(msg){
  if(!_dlToastEl){
    _dlToastEl=document.createElement('div');
    _dlToastEl.className='dl-toast';
    document.body.appendChild(_dlToastEl);
  }
  _dlToastEl.innerHTML='<span class="spin"></span>'+msg;
  requestAnimationFrame(()=>_dlToastEl.classList.add('show'));
  clearTimeout(_dlToastTimer);
  _dlToastTimer=setTimeout(()=>{if(_dlToastEl)_dlToastEl.classList.remove('show')},6500);
}
function _hideDlToast(){
  clearTimeout(_dlToastTimer);
  if(_dlToastEl)_dlToastEl.classList.remove('show');
}
async function _streamToBlob(response,onProgress){
  const cl=parseInt(response.headers.get('Content-Length')||'0',10);
  if(!response.body||!response.body.getReader){
    return await response.blob();
  }
  const reader=response.body.getReader();
  const chunks=[];
  let received=0;
  while(true){
    const{done,value}=await reader.read();
    if(done)break;
    chunks.push(value);
    received+=value.length;
    if(onProgress){
      try{onProgress(received,cl)}catch(_e){}
    }
  }
  const type=response.headers.get('Content-Type')||'application/octet-stream';
  return new Blob(chunks,{type});
}

// --- Cold storage: il 302 che fetch non puo' seguire ---------------------
// Dopo la finestra calda il file locale viene evacuato su cold storage e
// l'endpoint risponde 302 verso un presigned URL cross-origin. `fetch`
// seguirebbe il redirect, ma la risposta dello storage non porta
// Access-Control-Allow-Origin: il browser la scarta e solleva
// "TypeError: Failed to fetch" -- l'errore che compariva sul bottone mentre
// il link via email, che e' una navigazione e quindi non soggetto al CORS,
// scaricava lo stesso identico file senza problemi.
// Con redirect:'manual' il redirect arriva come risposta opaca (type
// 'opaqueredirect'): la Location non e' leggibile, ma non serve -- basta
// rinavigare sullo stesso endpoint e lasciare che sia il browser a seguirlo.
// Ripetere la richiesta e' gratis: questi endpoint chiamano
// _send_file_throttled con bypass_throttle=True, quindi il secondo colpo non
// consuma un download ne' fa scattare il cooldown.
function _coldRedirect(r){
  return !!r && r.type==='opaqueredirect';
}
// Navigazione, non fetch. Il presigned URL porta Content-Disposition
// attachment (storage_backend.presigned_get_url), quindi il browser scarica
// senza lasciare la pagina. Niente barra di avanzamento: la consegna esce
// dal controllo del JS, ed e' il prezzo per non bufferizzare in memoria
// mezzo giga di M4B.
function _coldNavigate(url){
  window.location.assign(url);
}
function _dlSuccessLabel(type){
  if(type === 'm4b') return t('btn_dl_m4b');
  if(type === 'abm') return t('btn_dl_abm');
  if(type === 'mp3') return t('btn_dl_mp3');
  if(type === 'm4bkit') return t('btn_dl_m4b_kit');
  return t('btn_dl');
}

async function downloadFile(type){
  if(!jobId)return;
  // Bottone su cui mostrare spinner/disable durante il download. In modalita'
  // M4B/MP3/ZIP/kit il bottone primario VISIBILE e' btnD (btnM resta sempre
  // display:none, vedi panel 5). Mappare 'm4b' a btnM applicava lo spinner a
  // un bottone nascosto, lasciando btnD cliccabile (doppio download) e senza
  // feedback. Solo 'abm' usa il bottone supplementare btnA.
  const btnId = (type === 'abm') ? 'btnA' : 'btnD';

  const btn=document.getElementById(btnId);
  const originalHtml = btn.innerHTML;
  _setBtnLoading(btn,t('dl_preparing')||'Preparing…');
  _showDlToast(t('dl_hint')||'The download will start shortly. Large files may take a few seconds.');
  const maxDlRetries=3;
  for(let attempt=1;attempt<=maxDlRetries;attempt++){
    try{
      navigator.sendBeacon('/api/heartbeat/'+jobId);
      const dlUrl='/api/download/'+jobId + (type ? '?type='+type : '');
      const r=await fetch(dlUrl,{redirect:'manual'});
      if(_coldRedirect(r)){
        _coldNavigate(dlUrl);
        _clearBtnLoading(btn,'✅ <span>'+_dlSuccessLabel(type)+'</span>');
        return;
      }
      if(r.status===404){
        if(attempt<maxDlRetries){await new Promise(ok=>setTimeout(ok,1500));continue}
        showPErr(t('dl_expired')||'File non più disponibile. Riconverti il libro.');
        _clearBtnLoading(btn,originalHtml);
        return;
      }
      if(r.status===429){
        const txt=await r.text();
        const m=txt.match(/Wait (\d+) seconds/);
        const sec=m?m[1]:'60';
        showPErr(t('dl_cooldown').replace('%s', sec));
        _clearBtnLoading(btn,originalHtml);
        return;
      }
      if(r.status===410){
        showPErr(t('dl_deleted')||'File removed after too many downloads. Please reconvert the book.');
        _clearBtnLoading(btn,originalHtml);
        return;
      }
      if(!r.ok){
        const txt=await r.text();
        showPErr(txt||'Download failed');
        _clearBtnLoading(btn,originalHtml);
        return;
      }
      const isLastDl=(r.headers.get('X-Download-Last')==='1');
      // Se il server ha fatto fallback (es. M4B non disponibile → MP3), il client
      // deve trattare la risposta come del tipo effettivamente servito, non come
      // quello richiesto: altrimenti il safety net qui sotto aggiungerebbe una
      // seconda estensione (es. "X.mp3.m4b") al filename già corretto.
      const fallbackKind=(r.headers.get('X-Fallback')||'').toLowerCase();
      const effectiveType=fallbackKind || type;
      const dlLabel=t('dl_downloading')||'Downloading…';
      const blob=await _streamToBlob(r,(rx,total)=>{
        if(total>0){
          const pct=Math.min(100,Math.floor(rx*100/total));
          btn.innerHTML='<span>'+dlLabel+' '+pct+'%</span>';
        }else{
          btn.innerHTML='<span>'+dlLabel+' '+_fmtBytes(rx)+'</span>';
        }
      });
      const cd=r.headers.get('Content-Disposition')||'';
      // Parse Content-Disposition robustly: RFC 5987 filename*=, quoted filename="...", or bare filename=foo.
      // The previous regex stopped at apostrophes, truncating titles like "L'isola" and losing the extension.
      let fname='';
      let mm=cd.match(/filename\*\s*=\s*[^']+''([^;\n]+)/i);
      if(mm){try{fname=decodeURIComponent(mm[1].trim())}catch(e){fname=''}}
      if(!fname){mm=cd.match(/filename\s*=\s*"([^"]+)"/i);if(mm)fname=mm[1]}
      if(!fname){mm=cd.match(/filename\s*=\s*([^;\n]+)/i);if(mm)fname=mm[1].trim()}
      let defName = 'audiobook.zip';
      if(effectiveType === 'm4b') defName = 'audiobook.m4b';
      if(effectiveType === 'abm') defName = 'project.abm';
      if(effectiveType === 'mp3') defName = 'audiobook.mp3';
      if(effectiveType === 'm4bkit') defName = 'audiobook.zip';
      if(!fname) fname=defName;
      // Safety net: enforce the expected extension if the parsed filename is missing it.
      const extByType={zip:'.zip',m4b:'.m4b',mp3:'.mp3',abm:'.abm',m4bkit:'.zip'};
      const expectedExt=extByType[effectiveType];
      if(expectedExt && !fname.toLowerCase().endsWith(expectedExt)) fname += expectedExt;

      const a=document.createElement('a');
      a.href=URL.createObjectURL(blob);
      a.download=fname;
      document.body.appendChild(a);a.click();
      setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove()},1000);
      
      _clearBtnLoading(btn,'✅ <span>'+_dlSuccessLabel(type)+'</span>');
      if(isLastDl)showDlLastWarning();
      return;
    }catch(e){
      if(attempt<maxDlRetries){await new Promise(ok=>setTimeout(ok,1500));continue}
      showPErr('Download error: '+e.message);
      _clearBtnLoading(btn,originalHtml);
    }
  }
}

async function downloadPodcast(){
  if(!jobId)return;
  const baseUrl=prompt(t('podcast_url_prompt'),'https://example.com/podcast');
  if(!baseUrl)return;
  const btn=document.getElementById('btnP');
  const restoreHtml='🎙️ <span data-t="btn_dl_podcast">'+t('btn_dl_podcast')+'</span>';
  _setBtnLoading(btn,t('dl_preparing')||'Preparing…');
  _showDlToast(t('dl_hint')||'The download will start shortly. Large files may take a few seconds.');
  try{
    navigator.sendBeacon('/api/heartbeat/'+jobId);
    const pUrl='/api/download_podcast/'+jobId+'?base_url='+encodeURIComponent(baseUrl);
    const r=await fetch(pUrl,{redirect:'manual'});
    if(_coldRedirect(r)){
      _coldNavigate(pUrl);
      _clearBtnLoading(btn,'✅ <span data-t="btn_dl_podcast">'+t('btn_dl_podcast')+'</span>');
      return;
    }
    if(r.status===429){
      const txt=await r.text();
      const m=txt.match(/Wait (\d+) seconds/);
      const sec=m?m[1]:'60';
      showPErr(t('dl_cooldown').replace('%s', sec));
      _clearBtnLoading(btn,restoreHtml);
      return;
    }
    if(r.status===410){
      showPErr(t('dl_deleted')||'File removed after too many downloads. Please reconvert the book.');
      _clearBtnLoading(btn,restoreHtml);
      return;
    }
    if(!r.ok){
      const txt=await r.text();
      showPErr(txt||'Download failed');
      _clearBtnLoading(btn,restoreHtml);
      return;
    }
    const isLastDl=(r.headers.get('X-Download-Last')==='1');
    const dlLabel=t('dl_downloading')||'Downloading…';
    const blob=await _streamToBlob(r,(rx,total)=>{
      if(total>0){
        const pct=Math.min(100,Math.floor(rx*100/total));
        btn.innerHTML='<span>'+dlLabel+' '+pct+'%</span>';
      }else{
        btn.innerHTML='<span>'+dlLabel+' '+_fmtBytes(rx)+'</span>';
      }
    });
    const cd=r.headers.get('Content-Disposition')||'';
    const m=cd.match(/filename[^;=\n]*=['"]?([^'";\n]*)/);
    const fname=m?m[1]:'podcast.zip';
    const a=document.createElement('a');
    a.href=URL.createObjectURL(blob);
    a.download=fname;
    document.body.appendChild(a);a.click();
    setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove()},1000);
    _clearBtnLoading(btn,'✅ <span data-t="btn_dl_podcast">'+t('btn_dl_podcast')+'</span>');
    if(isLastDl)showDlLastWarning();
  }catch(e){
    showPErr('Download error: '+e.message);
    _clearBtnLoading(btn,restoreHtml);
  }
}

async function downloadPodcastZip(){
  if(!jobId)return;
  const btn=document.getElementById('btnP');
  const restoreHtml='🎙️ <span data-t="btn_dl_podcast">'+t('btn_dl_podcast')+'</span>';
  _setBtnLoading(btn,t('dl_preparing')||'Preparing…');
  _showDlToast(t('dl_hint')||'The download will start shortly. Large files may take a few seconds.');
  try{
    navigator.sendBeacon('/api/heartbeat/'+jobId);
    const pUrl='/api/download_podcast/'+jobId+(podcastBaseUrl?'?base_url='+encodeURIComponent(podcastBaseUrl):'');
    const r=await fetch(pUrl,{redirect:'manual'});
    if(_coldRedirect(r)){_coldNavigate(pUrl);_clearBtnLoading(btn,'✅ <span data-t="btn_dl_podcast">'+t('btn_dl_podcast')+'</span>');return}
    if(r.status===429){const txt=await r.text();const m=txt.match(/Wait (\d+) seconds/);const sec=m?m[1]:'60';showPErr(t('dl_cooldown').replace('%s', sec));_clearBtnLoading(btn,restoreHtml);return}
    if(r.status===410){showPErr(t('dl_deleted')||'File removed after too many downloads. Please reconvert the book.');_clearBtnLoading(btn,restoreHtml);return}
    if(!r.ok){const tx=await r.text();showPErr(tx||'Download failed');_clearBtnLoading(btn,restoreHtml);return}
    const isLastDl=(r.headers.get('X-Download-Last')==='1');
    const dlLabel=t('dl_downloading')||'Downloading…';
    const blob=await _streamToBlob(r,(rx,total)=>{
      if(total>0){
        const pct=Math.min(100,Math.floor(rx*100/total));
        btn.innerHTML='<span>'+dlLabel+' '+pct+'%</span>';
      }else{
        btn.innerHTML='<span>'+dlLabel+' '+_fmtBytes(rx)+'</span>';
      }
    });
    const cd=r.headers.get('Content-Disposition')||'';
    const m=cd.match(/filename[^;=\n]*=['\"]?([^'\";\n]*)/);
    const fname=m?m[1]:'podcast.zip';
    const a=document.createElement('a');
    a.href=URL.createObjectURL(blob);a.download=fname;
    document.body.appendChild(a);a.click();
    setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove()},1000);
    _clearBtnLoading(btn,'✅ <span data-t="btn_dl_podcast">'+t('btn_dl_podcast')+'</span>');
    if(isLastDl)showDlLastWarning();
  }catch(e){
    showPErr('Download error: '+e.message);
    _clearBtnLoading(btn,restoreHtml);
  }
}

function onBeforeUnload(e){
  if(generating&&!jobDone&&jobId&&!emailRegistered&&!window._transferInitiated){
    // Cancel solo se la generazione è in corso, l'utente NON ha registrato email
    // e non è stato avviato un transfer verso l'app (che cede il job: v.
    // _bindTransferButtonForMobile). Senza la guardia _transferInitiated, su
    // Android l'apertura dell'app fa navigare il browser e questo cancel uccide
    // il job trasferito prima che il claim dell'app lo protegga.
    navigator.sendBeacon('/api/cancel/'+jobId);
  }
}

async function goBackToChapters(){
  if(!jobId||!bookData)return;
  _stopAnalyzedHeartbeat();
  if(hbInterval){clearInterval(hbInterval);hbInterval=null}
  if(document._hbVis){document.removeEventListener('visibilitychange',document._hbVis);document._hbVis=null}
  try{await fetch('/api/reset_to_chapters/'+jobId,{method:'POST'})}catch(e){console.warn('[goBack] reset failed:',e)}
  jobDone=false;generating=false;
  emailRegistered=false;_ttsQuotaAck=false;_langMismatchAck=false;
  // Reset chapter selection — uncheck all
  _getAllCheckboxes().forEach(cb=>{cb.checked=false});
  // Reset AI optimization state (keep optimizedChapters so previously optimized chapters remain tracked)
  aiOptEnabled=false;_aiOptPreselectReset();
  const aiToggle=document.getElementById('aiToggle');if(aiToggle){aiToggle.checked=false;aiToggle.disabled=false}
  const aiOptInfo=document.getElementById('aiOptInfo');if(aiOptInfo)aiOptInfo.style.display='none';
  const aiAlreadyOpt=document.getElementById('aiAlreadyOpt');if(aiAlreadyOpt)aiAlreadyOpt.style.display='none';
  const costEstimate=document.getElementById('costEstimate');if(costEstimate)costEstimate.classList.remove('visible');
  _updateAiOptCard();
  // Hide generation/download UI
  const dlA=document.getElementById('dlA');if(dlA)dlA.style.display='none';
  const genDet=document.getElementById('genDetails');if(genDet){genDet.style.display='none';genDet.innerHTML='';}
  ['transferStartArea','transferDoneArea'].forEach(function(id){var b=document.getElementById(id);if(b)b.hidden=true;});
  try{ _syncTransferBtnPlacement(); }catch(_e){}
  ['transferStartImg','transferDoneImg'].forEach(function(id){var im=document.getElementById(id);if(im)im.src='';});
  const btnD=document.getElementById('btnD');if(btnD){btnD.style.display='none';btnD.innerHTML='&#x2B07;&#xFE0F; <span data-t="btn_dl">'+t('btn_dl')+'</span>';}
  const btnM=document.getElementById('btnM');if(btnM)btnM.style.display='none';
  const btnA=document.getElementById('btnA');if(btnA)btnA.style.display='none';
  const btnP=document.getElementById('btnP');if(btnP)btnP.style.display='none';
  const dlLastNotice=document.getElementById('dlLastNotice');if(dlLastNotice)dlLastNotice.style.display='none';
  const btnBackCh=document.getElementById('btnBackCh');if(btnBackCh)btnBackCh.style.display='none';
  const genProgress=document.getElementById('generationProgress');if(genProgress)genProgress.style.display='none';
  const panel4Footer=document.getElementById('panel4Footer');if(panel4Footer)panel4Footer.style.display='';
  _resetEmailLateArea();
  const btnGenGoBack=document.getElementById('btnGenerate');if(btnGenGoBack){btnGenGoBack.disabled=false;btnGenGoBack.innerHTML='<span data-t="btn_gen">'+t('btn_gen')+'</span>'}
  _legacyColor('pMsg','');
  ['xBlk','xCh','xEl','xEta','xSz','xSpd'].forEach(id=>{const el=document.getElementById(id);if(el)el.textContent='—'});
  _legacyW('pBar','0%');_legacyTxt('pPct','0%');
  // Reset wizard progress
  const progressFill=document.getElementById('progressFill');if(progressFill)progressFill.style.width='0%';
  const progressPct=document.getElementById('progressPct');if(progressPct)progressPct.textContent='0%';
  const progressPhase=document.getElementById('progressPhase');if(progressPhase)progressPhase.textContent='—';
  _clearPErr();
  const cnA=document.getElementById('cnA');if(cnA)cnA.style.display='none';
  const genActiveNotice=document.getElementById('generationActiveNotice');if(genActiveNotice)genActiveNotice.style.display='none';
  const aiOptCard=document.getElementById('aiOptCard');if(aiOptCard)aiOptCard.style.display='';
  const summaryBox=document.getElementById('summaryBox');if(summaryBox)summaryBox.style.display='';
  const expiryRow=document.getElementById('expiryRow');if(expiryRow)expiryRow.style.display='none';
  unlockUI();
  updateSelection();_updatePreviewBtn();_updateSummary();
  goToStep(2);
}

function _startAnalyzedHeartbeat(){
  if(_analyzedHbInterval)clearInterval(_analyzedHbInterval);
  _analyzedHbInterval=setInterval(()=>{if(jobId)navigator.sendBeacon('/api/heartbeat/'+jobId)},25000);
}
function _stopAnalyzedHeartbeat(){
  if(_analyzedHbInterval){clearInterval(_analyzedHbInterval);_analyzedHbInterval=null}
}
function resetAll(){
  _stopAnalyzedHeartbeat();
  // L'avviso di ripresa parla di un lavoro che da qui in poi non e' piu' quello
  // in pagina: va via insieme al resto dello stato.
  _jobRestored=false;_restoredVoice='';
  const _rn=document.getElementById('restoreNotice');if(_rn)_rn.remove();
  if(hbInterval){clearInterval(hbInterval);hbInterval=null}
  if(document._hbVis){document.removeEventListener('visibilitychange',document._hbVis);document._hbVis=null}
  generating=false;jobDone=false;
  wizMode='audio';trPaymentToken=null;trEstimate=null;trEmailRegistered=false;
  unlockUI();
  _wizStep=1;_wizMaxStep=1;
  updateWizardSteps(1);
  const panels=document.querySelectorAll('.panel');
  panels.forEach(p=>p.classList.remove('active'));
  const panel1=document.getElementById('panel1');if(panel1)panel1.classList.add('active');
  document.getElementById('uz').classList.remove('ok');
  document.getElementById('ufn').style.display='none';
  document.getElementById('fi').value='';
  const chl=document.getElementById('chl');if(chl)chl.innerHTML='';
  const chapterRows=document.getElementById('chapterRows');if(chapterRows)chapterRows.innerHTML='';
  document.getElementById('s3err').innerHTML='';
  const selBar=document.getElementById('selBar');if(selBar)selBar.classList.remove('vis');
  singleFile=true;isTxtFile=false;outputFormat='m4b';podcastBaseUrl='';
  _applyOutputOptionsForType(false);
  document.getElementById('fgOut').style.display='';
  const _vOutR=document.getElementById('vOut');if(_vOutR){_vOutR.value='m4b';onOutputChange();}
  previewStop();
  bookData=null;jobId=null;_premiumModelPicked=false;
  emailRegistered=false;_ttsQuotaAck=false;_langMismatchAck=false;_langAssumedAck=false;previewListened=false;
  _currentPreviewSig=null;_knownPreviewSigs.clear();
  ['bkCover','s4bkCover'].forEach(id=>{var el=document.getElementById(id);if(el){el.style.display='none';el.src=''}});
  const coverPlaceholder=document.getElementById('coverPlaceholder');if(coverPlaceholder)coverPlaceholder.style.display='';
  // Reset wizard generation UI
  const genProgress=document.getElementById('generationProgress');if(genProgress)genProgress.style.display='none';
  const panel4Footer=document.getElementById('panel4Footer');if(panel4Footer)panel4Footer.style.display='';
  const genActiveNotice=document.getElementById('generationActiveNotice');if(genActiveNotice)genActiveNotice.style.display='none';
  _resetEmailLateArea();
  // Reset translate (panel T3/T4) UI
  const trOutName=document.getElementById('trOutName');if(trOutName)trOutName.value='';
  trAutoOutName='';
  trPaymentToken=null;
  const aiToggleTr=document.getElementById('aiToggleTr');if(aiToggleTr)aiToggleTr.checked=false;
  const trErr=document.getElementById('trErr');if(trErr)trErr.innerHTML='';
  const trErr4=document.getElementById('trErr4');if(trErr4)trErr4.innerHTML='';
  const _bcReset=document.getElementById('btnCancelTr');
  if(_bcReset){const _spReset=_bcReset.querySelector('span');if(_spReset)_spReset.textContent=t('tr_btn_cancel')||'Cancel';_bcReset.onclick=cancelTranslation;}
  const trProgressFill=document.getElementById('trProgressFill');if(trProgressFill)trProgressFill.style.width='0%';
  const trProgressPct=document.getElementById('trProgressPct');if(trProgressPct)trProgressPct.textContent='0%';
  const trProgressPhase=document.getElementById('trProgressPhase');if(trProgressPhase)trProgressPhase.textContent='—';
  const emailLateAreaTr=document.getElementById('emailLateAreaTr');if(emailLateAreaTr)emailLateAreaTr.classList.remove('visible');
  const notifyEmailLateTr=document.getElementById('notifyEmailLateTr');if(notifyEmailLateTr)notifyEmailLateTr.value='';
  const btnTrAdopt=document.getElementById('btnTrAdopt');if(btnTrAdopt)btnTrAdopt.style.display='none';
  const cnA=document.getElementById('cnA');if(cnA)cnA.style.display='none';
  const btnGen=document.getElementById('btnGenerate');if(btnGen){btnGen.disabled=false;btnGen.innerHTML='<span data-t="btn_gen">'+t('btn_gen')+'</span>'}
  const dlA=document.getElementById('dlA');if(dlA)dlA.style.display='none';
  // Ripristina la chiave del testo pannello 5 (una traduzione precedente l'ha
  // cambiata in tr_done_desc): applyI18n() in coda a resetAll la rilegge.
  const _p5d=document.getElementById('panel5Desc');if(_p5d)_p5d.setAttribute('data-t','p5_desc');
  const genDet=document.getElementById('genDetails');if(genDet){genDet.style.display='none';genDet.innerHTML='';}
  ['transferStartArea','transferDoneArea'].forEach(function(id){var b=document.getElementById(id);if(b)b.hidden=true;});
  try{ _syncTransferBtnPlacement(); }catch(_e){}
  ['transferStartImg','transferDoneImg'].forEach(function(id){var im=document.getElementById(id);if(im)im.src='';});
  const btnD=document.getElementById('btnD');if(btnD){btnD.style.display='none';btnD.innerHTML='&#x2B07;&#xFE0F; <span data-t="btn_dl">'+t('btn_dl')+'</span>';}
  const btnM=document.getElementById('btnM');if(btnM)btnM.style.display='none';
  const btnA=document.getElementById('btnA');if(btnA)btnA.style.display='none';
  const btnP=document.getElementById('btnP');if(btnP)btnP.style.display='none';
  const dlLastNotice=document.getElementById('dlLastNotice');if(dlLastNotice)dlLastNotice.style.display='none';
  const btnBackCh=document.getElementById('btnBackCh');if(btnBackCh)btnBackCh.style.display='none';
  // Reset AI toggle
  const aiToggle=document.getElementById('aiToggle');if(aiToggle){aiToggle.checked=false;aiToggle.disabled=false}
  aiOptEnabled=false;optimizedChapters=[];_aiOptPreselectReset();
  const aiOptCard3=document.getElementById('aiOptCard');if(aiOptCard3){aiOptCard3.classList.remove('enabled');aiOptCard3.style.display='';}
  const summaryBox3=document.getElementById('summaryBox');if(summaryBox3)summaryBox3.style.display='';
  const aiOptInfo=document.getElementById('aiOptInfo');if(aiOptInfo)aiOptInfo.style.display='none';
  const aiAlreadyOpt=document.getElementById('aiAlreadyOpt');if(aiAlreadyOpt)aiAlreadyOpt.style.display='none';
  const costEstimate=document.getElementById('costEstimate');if(costEstimate)costEstimate.classList.remove('visible');
  // Reset old progress
  _legacyW('pBar','0%');_legacyTxt('pPct','0%');
  _legacyColor('pMsg','');
  ['xBlk','xCh','xEl','xEta','xSz','xSpd'].forEach(id=>{const el=document.getElementById(id);if(el)el.textContent='—'});
  // Reset wizard progress
  const progressFill=document.getElementById('progressFill');if(progressFill)progressFill.style.width='0%';
  const progressPct=document.getElementById('progressPct');if(progressPct)progressPct.textContent='0%';
  const progressPhase=document.getElementById('progressPhase');if(progressPhase)progressPhase.textContent='—';
  _clearPErr();
  // Reset book info
  document.getElementById('bkT').textContent='';document.getElementById('bkA').textContent='';
  const bookChCount=document.getElementById('bookChCount');if(bookChCount)bookChCount.textContent='—';
  const bookTotalChars=document.getElementById('bookTotalChars');if(bookTotalChars)bookTotalChars.textContent='—';
  const bookLangEl=document.getElementById('bookLang');if(bookLangEl)bookLangEl.textContent='—';
  const selCnt=document.getElementById('selCnt');if(selCnt)selCnt.textContent='0';
  const selectedCount=document.getElementById('selectedCount');if(selectedCount)selectedCount.innerHTML='<b>0</b> <span data-t="sel_selected">'+t('sel_selected')+'</span>';
  // Reset summary
  const sumCh=document.getElementById('summaryChapters');if(sumCh)sumCh.textContent='—';
  const sumVoice=document.getElementById('summaryVoice');if(sumVoice)sumVoice.textContent='—';
  const sumFormat=document.getElementById('summaryFormat');if(sumFormat)sumFormat.textContent='—';
  const sumAI=document.getElementById('summaryAI');if(sumAI)sumAI.textContent='—';
  const expiryRow=document.getElementById('expiryRow');if(expiryRow)expiryRow.style.display='none';
  applyI18n();
  _alignWizard();
}

// ═══════════════════ WIZARD HELPERS ═══════════════════
function confirmReset(){
  if(generating){if(!confirm(t('confirm_reset_warn')||'Generation in progress. Are you sure?'))return}
  resetAll();
}

// showCoupon()/validateCoupon() rimossi: il prepagamento voucher al toggle è
// stato sostituito dal pagamento al Generate col modal condiviso Buono/PayPal
// (_showPaymentModal). UI coupon inline (couponRow) rimossa dal markup.

function _ensureEmailAreaVisible(){
  // Safety net: garantisce che l'area email sia visibile anche se
  // _showWizProgress() non ha potuto eseguire (es. DOM mancante).
  const genProgress=document.getElementById('generationProgress');
  if(genProgress&&genProgress.style.display==='none')genProgress.style.display='';
  const emailArea=document.getElementById('emailLateArea');
  // Non riesumare un box che _acctApplyForcedEmail ha nascosto di proposito
  // (email gia' vincolata all'account): altrimenti ogni tick di progress lo
  // rimette in vista accanto al banner "riceverai via email".
  if(emailArea&&!emailArea.classList.contains('visible')&&!emailArea.dataset.acctHidden)emailArea.classList.add('visible');
}

function _updateGenNoticeWarning(){
  _ensureEmailAreaVisible();
  const notice=document.getElementById('generationActiveNotice');
  const txt=document.getElementById('genActiveNoticeText');
  if(!notice||!txt)return;
  if(emailRegistered){
    // Email recepita: il banner di avviso è fuorviante (la conferma verde
    // sotto la progress bar comunica già lo stato safe). Nascondiamo il
    // banner ATTENZIONE per evitare il messaggio contraddittorio.
    notice.classList.remove('warn');
    notice.style.display='none';
  }else{
    notice.style.display='';
    notice.classList.add('warn');
    const w=t('gen_active_notice_warn');
    if(w)txt.textContent=w;
  }
}

let _emailLateAreaHTML=null;
function _setEmailLateConfirm(area,msg){
  if(!area)return;
  // Salva il markup originale (input+bottone, gia' i18n-izzato) prima di
  // distruggerlo: serve a _resetEmailLateArea() per ripristinare il campo
  // alla generazione successiva nella stessa sessione.
  if(_emailLateAreaHTML===null&&area.querySelector('#notifyEmailLate'))_emailLateAreaHTML=area.innerHTML;
  while(area.firstChild)area.removeChild(area.firstChild);
  const span=document.createElement('span');
  span.style.color='var(--ok)';
  span.style.fontSize='.84rem';
  span.textContent=msg;
  area.appendChild(span);
  // Il box non chiede piu' l'indirizzo: il bottone QR si affianca all'annullo.
  try{ _syncTransferBtnPlacement(); }catch(_e){}
}

function _resetEmailLateArea(){
  // Ripristina lo stato iniziale dell'area email tra una generazione e la
  // successiva: rimuove la conferma verde stantia ("Email recepita") del job
  // precedente e ricostruisce input+bottone distrutti da _setEmailLateConfirm.
  // Nasconde anche il banner auto-batch del job precedente.
  const area=document.getElementById('emailLateArea');
  if(area){
    area.classList.remove('visible');
    if(!area.querySelector('#notifyEmailLate')&&_emailLateAreaHTML!==null){
      area.innerHTML=_emailLateAreaHTML;
      const input=document.getElementById('notifyEmailLate');
      if(input)input.value='';
    }
    try{ _syncTransferBtnPlacement(); }catch(_e){}
  }
  // Riattiva input e bottone eventualmente disabilitati dall'auto-batch del job
  // precedente (_lockEmailLateBoxAutoBatch), cosi' il job successivo riparte con
  // il box modificabile.
  const inp=document.getElementById('notifyEmailLate');
  if(inp){inp.disabled=false;inp.readOnly=false;inp.value='';}
  const sb=document.getElementById('btnSubmitEmailLate');
  if(sb)sb.disabled=false;
  const abn=document.getElementById('autoBatchNotice');
  if(abn)abn.style.display='none';
  // Il link "cambia indirizzo" del job precedente resta nel DOM (nascosto dopo
  // il click) e bloccherebbe _addAutoBatchChangeEmailLink() sul job successivo:
  // lo rimuoviamo insieme al <br> che lo precede.
  const chg=document.getElementById('autoBatchChangeEmail');
  if(chg){
    const br=chg.previousSibling;
    if(br&&br.nodeName==='BR'&&br.parentNode)br.parentNode.removeChild(br);
    if(chg.parentNode)chg.parentNode.removeChild(chg);
  }
}

async function _autoRegisterEmailFromStorage(myJobId){
  // Pre-popola il campo di notifica con l'email del voucher (o un'email
  // gia' usata in passato) ma NON la registra: la conferma deve essere
  // esplicita via pulsante. Evita di "ereditare" silenziosamente l'email
  // del buono per la notifica, quando l'utente potrebbe volerla diversa.
  if(emailRegistered)return false;
  let stored='';
  try{stored=(localStorage.getItem('abm_v_email')||'').trim();}catch(e){}
  if(!stored||!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(stored))return false;
  const input=document.getElementById('notifyEmailLate');
  if(input&&!input.value)input.value=stored;
  return false;
}

async function submitEmailLate(){
  const email=(document.getElementById('notifyEmailLate').value||'').trim();
  if(!email||!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email))return;
  lastVoucherEmail=email;try{localStorage.setItem('abm_v_email',email)}catch(e){}
  try{
    const dlType=(outputFormat==='zip_rss')?'podcast':(singleFile?'audio':'chapters');
    const latePayload={job_id:jobId,email:email,download_type:dlType,lang:cl};
    if(dlType==='podcast'){const urlInput=document.getElementById('podcastUrlInput');latePayload.base_url=urlInput?urlInput.value.trim():'';}
    const r=await fetch('/api/register_email',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(latePayload)});
    const d=await r.json();
    if(d.error_code==='logged_in_email_forced'){
      const area=document.getElementById('emailLateArea');
      // Il 409 dice che il client si credeva anonimo mentre il server ha una
      // sessione viva: la cache di _acctMe e' stale, allineala prima di
      // provare ad armare davvero la consegna (altrimenti si promette un
      // esito che nessuna chiamata ha ottenuto).
      try{const m=await fetch('/api/auth/me',{cache:'no-store'});if(m.ok){_acctMe=await m.json();if(typeof _acctRender==='function')_acctRender();}}catch(e){}
      const bind=await _acctBindCurrentJob(dlType);
      if(bind.ok)_setEmailLateConfirm(area,t('acct_forced_notice',{email:d.email||_acctMe.email||''}));
      else alert(bind.error||d.error);
      return;
    }
    if(d.error){alert(d.error);return}
    emailRegistered=true;
    const noticeEl=document.getElementById('genActiveNoticeText');
    if(noticeEl&&t('gen_active_notice_email'))noticeEl.textContent=t('gen_active_notice_email').replace('{0}',email);
    // Job in auto-batch: il banner cita ancora l'email del pagamento. Allinealo
    // al nuovo destinatario, altrimenti l'utente resta convinto che la notifica
    // arrivi sull'indirizzo vecchio.
    const abNotice=document.getElementById('autoBatchNotice');
    if(abNotice&&abNotice.style.display!=='none'){
      const tmplAb=t('auto_batch_notify')||"Pagamento ricevuto: ti invieremo l'audiolibro via email a {email}. Puoi chiudere questa pagina.";
      abNotice.textContent=tmplAb.replace('{email}',email);
      // textContent azzera il link "cambia indirizzo": lo ricreiamo, cosi' un
      // secondo ripensamento resta possibile finche' il job non e' finito.
      _addAutoBatchChangeEmailLink();
    }
    const area=document.getElementById('emailLateArea');
    _setEmailLateConfirm(area,'✅ '+(t('email_late_ok')||'Email registered!'));
    _updateGenNoticeWarning();
  }catch(e){alert('Error: '+e.message)}
}

// ═══════════════════ HELPERS ═══════════════════
// Ore esatte senza spazio finale ("1h", non "1h "); minuti arrotondati prima di
// dividere, cosi' 119,6 min fa "2h" e non "1h 60min".
function fmtDur(m){if(m<1)return'< 1 min';if(m<59.5)return Math.round(m)+' min';const tm=Math.round(m);const h=Math.floor(tm/60);const r=tm%60;return r>0?h+'h '+r+'min':h+'h'}
function fmtTime(s){if(s<60)return s+'s';const m=Math.floor(s/60);const r=s%60;if(m<60)return m+'m'+(r>0?' '+r+'s':'');return Math.floor(m/60)+'h '+(m%60>0?(m%60)+'m':'')}
function fmtBytes(b){if(b<1024)return b+' B';if(b<1048576)return(b/1024).toFixed(0)+' KB';return(b/1048576).toFixed(1)+' MB'}
function esc(s){const d=document.createElement('div');d.textContent=s;return d.innerHTML}
// Codici d'errore del gate modelli PREMIUM (400 voice_model_disabled, 503
// voice_model_unavailable): il server manda il codice nudo in `error`, qui
// diventa un messaggio localizzato invece del codice grezzo.
const _VOICE_MODEL_ERR={
  voice_model_unavailable:['err_voice_model_unavailable','This voice model is temporarily unavailable. Please choose another voice or try again later.'],
  voice_model_disabled:['err_voice_model_disabled','This voice model is no longer available. Please choose another voice.'],
  // Job sparito dal server (restart, pulizia) con la scheda ancora aperta:
  // senza questo l'utente vedeva "PayPal error: Job not found" (ticket 18/10/2026).
  job_not_found:['err_job_not_found','This book is no longer available on the server. Please reload the page and upload the file again.']
};
function _localizeErrCode(m){
  const e=_VOICE_MODEL_ERR[m];
  if(!e)return m;
  return (typeof t==='function'&&t(e[0]))||e[1];
}
// La barra dei pulsanti e' sempre a portata di mano, quindi l'errore puo' nascere
// fuori schermo: block:'nearest' muove la pagina solo in quel caso, e
// scroll-padding in style.css lo tiene fuori da sotto le barre fisse.
function showErr(id,m){
  m=_localizeErrCode(m);
  const el=document.getElementById(id);
  el.innerHTML='<div class="al al-e fi">'+esc(m)+'</div>';
  if(el.scrollIntoView)el.scrollIntoView({block:'nearest'});
}
function _elVisible(el){ if(!el) return false; try{ return el.offsetParent!==null || el.getClientRects().length>0; }catch(_e){ return false } }
// showPErr scriveva SOLO in #pra, che sta dentro un blocco display:none (residuo
// del layout pre-wizard): in pratica nessun errore di generazione o di download
// era visibile all'utente (pagina apparentemente ferma e muta). Ora l'alert va
// nel primo contenitore effettivamente visibile del wizard; #pra resta popolato
// per retrocompatibilita'.
// L'errore va in un nodo dedicato appeso a #pra: sostituire l'innerHTML di
// #pra cancellava #pPct/#pBar/#pMsg/#pCh e le statistiche, e da quel momento
// ogni tick SSE e ogni reset dell'interfaccia sollevavano TypeError.
function _praErrSlot(){
  const pra=document.getElementById('pra');
  if(!pra)return null;
  let slot=document.getElementById('praErr');
  if(!slot){slot=document.createElement('div');slot.id='praErr';pra.appendChild(slot)}
  return slot;
}
function showPErr(m){
  if(typeof _localizeErrCode==='function')m=_localizeErrCode(m);
  const html='<div class="al al-e fi">'+esc(m)+'</div>';
  const praSlot=_praErrSlot();if(praSlot)praSlot.innerHTML=html;
  let target=null;
  const ids=['progressErr','panel5Err','s3err'];
  for(let i=0;i<ids.length;i++){const el=document.getElementById(ids[i]);if(_elVisible(el)){target=el;break}}
  if(!target)target=document.getElementById('s3err');
  if(!target)return;
  target.innerHTML=html;
  try{target.scrollIntoView({block:'nearest',behavior:'smooth'})}catch(_e){}
}
function _clearPErr(){['progressErr','panel5Err','praErr'].forEach(function(id){const el=document.getElementById(id);if(el)el.innerHTML=''})}

function showDlLastWarning(){
  const el=document.getElementById('dlLastNotice');
  if(!el)return;
  const titleEl=el.querySelector('[data-t="dl_last_title"]');
  const bodyEl=el.querySelector('[data-t="dl_last_body"]');
  if(titleEl)titleEl.textContent=t('dl_last_title')||'Ultimo download disponibile';
  if(bodyEl)bodyEl.textContent=t('dl_last_body')||'Questo era l’ultimo download consentito per questo file. Il file verrà rimosso dal server e i prossimi tentativi falliranno: salva subito una copia.';
  el.style.display='';
  try{el.scrollIntoView({behavior:'smooth',block:'nearest'})}catch(e){}
}

// ═══════════════════ SOCIAL SHARE ═══════════════════
const SHARE_URL='https://audiobook-maker.com';
function _shareText(){return t('share_text')+' '+SHARE_URL}
function updateShareLinks(){
  var txt=encodeURIComponent(t('share_text'));
  var url=encodeURIComponent(SHARE_URL);
  var full=encodeURIComponent(t('share_text')+' '+SHARE_URL);
  var el;
  el=document.getElementById('shX');if(el)el.href='https://x.com/intent/tweet?text='+txt+'&url='+url;
  el=document.getElementById('shFb');if(el)el.href='https://www.facebook.com/sharer/sharer.php?u='+url;
  el=document.getElementById('shWa');if(el)el.href='https://wa.me/?text='+full;
  el=document.getElementById('shTg');if(el)el.href='https://t.me/share/url?url='+url+'&text='+txt;
  el=document.getElementById('shLi');if(el)el.href='https://www.linkedin.com/sharing/share-offsite/?url='+url;
  el=document.getElementById('shRd');if(el)el.href='https://www.reddit.com/submit?url='+url+'&title='+txt;
  // Footer share buttons
  el=document.getElementById('fShX');if(el)el.href='https://x.com/intent/tweet?text='+txt+'&url='+url;
  el=document.getElementById('fShFb');if(el)el.href='https://www.facebook.com/sharer/sharer.php?u='+url;
  el=document.getElementById('fShWa');if(el)el.href='https://wa.me/?text='+full;
  el=document.getElementById('fShTg');if(el)el.href='https://t.me/share/url?url='+url+'&text='+txt;
  el=document.getElementById('fShLi');if(el)el.href='https://www.linkedin.com/sharing/share-offsite/?url='+url;
  el=document.getElementById('fShRd');if(el)el.href='https://www.reddit.com/submit?url='+url+'&title='+txt;
}
function copyShareLink(e){
  var tipId=e&&e.target&&e.target.id==='fShCopy'?'fShCopiedTip':'shCopiedTip';
  navigator.clipboard.writeText(SHARE_URL).then(function(){
    var tip=document.getElementById(tipId);
    if(tip){tip.classList.add('show');setTimeout(function(){tip.classList.remove('show')},2000)}
  }).catch(function(){});
}
// Init share buttons (panel 5 + footer)
document.addEventListener('DOMContentLoaded',function(){
  var cb=document.getElementById('shCopy');if(cb)cb.onclick=copyShareLink;
  var fcb=document.getElementById('fShCopy');if(fcb)fcb.onclick=copyShareLink;
  updateShareLinks();
});
// Re-update share links on language change (hook into existing applyI18n)
var _origApplyI18n=applyI18n;
applyI18n=function(){
  _origApplyI18n();
  updateShareLinks();
  _updateVoiceChip();
  if(typeof voices!=='undefined' && Object.keys(voices).length>0) applyBookLanguage();
};

// ═══════════════════ VOICE CHIP ═══════════════════
function _updateVoiceChip(){
  const chip=document.getElementById('voiceChip');
  const chipTxt=document.getElementById('voiceChipTxt');
  const chipLink=document.getElementById('voiceChipLink');
  if(!chip||!chipTxt||!chipLink)return;
  const vv=document.getElementById('vv');
  if(!vv||!bookLangState.code){chip.classList.remove('vis');return;}
  // La lingua non ha piu' una combo da cui leggere l'etichetta: e' quella
  // del libro, tradotta nella lingua dell'interfaccia.
  const langName=_langLabel(bookLangState.code);
  let voiceName=vv.options[vv.selectedIndex]?vv.options[vv.selectedIndex].text:'';
  if(voiceName){
    // Clean up voice name: remove "Microsoft", "Online (Natural)", and all "(...)" parts
    voiceName = voiceName.replace(/Microsoft\s+/g, '')
                         .replace(/Online\s*\(Natural\)\s*/g, '')
                         .replace(/\s*-\s*[\w\s]+\s*\([^)]+\)\s*/g, '')
                         .replace(/\s*\(.*?\)/g, '')
                         .trim();
  }
  if(!langName){chip.classList.remove('vis');return;}
  chipTxt.textContent=langName+(voiceName?' — '+voiceName:'');
  const _lbl={it:'✏️ Cambia',en:'✏️ Change',fr:'✏️ Modifier',es:'✏️ Cambiar',de:'✏️ Ändern',zh:'✏️ 更改'};
  chipLink.textContent=_lbl[cl]||_lbl.en;
  chip.classList.add('vis');
}

function _computeSelectedChars(){
  if(!bookData||!Array.isArray(bookData.chapters))return 0;
  const sel=new Set(_getSelectedChapterIndexes());
  let total=0;
  bookData.chapters.forEach(ch=>{if(sel.has(ch.index))total+=(ch.chars||0)});
  return total;
}
function _showSelTooLargeModal(charsSelected,limit){
  const body=document.getElementById('selTooLargeBody');
  if(body){
    // Premium variant quando il `limit` corrisponde al cap Gemini (es. 800k):
    // messaggio dice "fissato per le voci PREMIUM" e invita a usare Voci Standard.
    // Altrimenti (cap Standard ~1.5M) usa il messaggio generico.
    const _premCap=(bookData&&bookData.max_gemini_text_chars)|0;
    const isPrem=(_premCap>0 && limit===_premCap);
    const k=isPrem?'sel_too_large_body_premium':'sel_too_large_body';
    const tpl=t(k,{chars:(charsSelected||0).toLocaleString(),limit:(limit||0).toLocaleString()});
    body.textContent=(tpl&&tpl!==k)?tpl:('Selection too large: '+(charsSelected||0).toLocaleString()+' characters (limit '+(limit||0).toLocaleString()+'). Please reduce the chapter selection.');
  }
  const m=document.getElementById('selTooLargeModal');if(m)m.classList.add('open');
}
function closeSelTooLargeModal(){const m=document.getElementById('selTooLargeModal');if(m)m.classList.remove('open')}
// 402 di regime dei flussi PREMIUM (error_code free_quota_exhausted /
// payment_required). Con la quota gratuita mensile per client la finestra fra
// la stima mostrata (_doCombinedEstimate) e il POST puo' cambiare l'esito:
// senza questo handler l'utente vedeva la stringa cruda "payment_required" nel
// pannello di avanzamento, senza modale di pagamento e senza via d'uscita
// (job fermo a 0% — incidente "402 Speechify"). Qui spieghiamo il motivo e
// riapriamo il flusso di pagamento con l'importo deciso dal backend.
function _handlePremiumPaymentRequired(d){
  const gp=document.getElementById('generationProgress');if(gp)gp.style.display='none';
  const pf=document.getElementById('panel4Footer');if(pf)pf.style.display='';
  // `free_cap_exceeded` e' il libro sopra il cap della gratuita': il credito
  // mensile puo' essere intatto, quindi il messaggio della quota sarebbe falso.
  let msg=d.free_cap_exceeded?_freeCapNote()
    :_freeQuotaExhaustedText(
      "You have used up this month's free PREMIUM voice credit. This generation has a minimum charge.");
  // Solo il ramo quota: su `payment_required` (libro sopra soglia) il credito
  // mensile non c'entra e la riga sarebbe fuorviante.
  if(d.error_code==='free_quota_exhausted'){
    const _st=_freeQuotaStatusLine(d.quota_used_eur,d.quota_limit_eur);
    if(_st)msg+=' '+_st;
  }
  showErr('s3err',msg);
  unlockUI();
  generating=false;
  // Il 402 espone il totale dovuto (gia' post-quota) e, sul ramo combinato,
  // anche la quota AI: la riga "Voci PREMIUM" e' il resto.
  const total=Number(d.total_eur)||0;
  const llm=Number(d.llm_eur)||0;
  const premium=Math.max(0,Math.round((total-llm)*100)/100);
  const _v=(typeof getCurrentVoiceId==='function')?getCurrentVoiceId():'';
  const isSpx=(typeof _isSpeechifyVoiceId==='function')&&_isSpeechifyVoiceId(_v);
  openPaymentModal({
    gemini_eur:isSpx?0:premium,
    speechify_eur:isSpx?premium:0,
    llm_eur:llm,
    total_eur:total,
    is_free:false,
    threshold_eur:Number(d.threshold_eur)||0,
    quota_exhausted:(d.error_code==='free_quota_exhausted'),
    free_cap_exceeded:!!d.free_cap_exceeded,
    quota_used_eur:Number(d.quota_used_eur)||0,
    quota_limit_eur:Number(d.quota_limit_eur)||0,
  });
}
// Errori di /api/generate dovuti a una voce campionata (spec §3.8): la voce
// non c'e' piu', il dispositivo non e' autorizzato o la lingua del libro non
// coincide. Messaggio dedicato e combo ricaricata: mai il testo del server.
function _handleVcGenerateError(gd){
  const code=gd&&gd.error_code;
  if(code!=='voice_gone'&&code!=='voice_not_authorized'&&code!=='voice_lang_mismatch'&&code!=='voice_not_ready')return false;
  showErr('s3err',t('vc_err_'+code));
  _voxcpmVoiceSel='';
  loadVoices().then(()=>{updVoicesPremium();if(typeof vcSyncButton==='function')vcSyncButton();}).catch(()=>{if(typeof vcSyncButton==='function')vcSyncButton();});
  return true;
}
function tryGoToAudioSettings(){
  const sel=_getSelectedChapterIndexes();
  if(sel.length===0){showErr('s3err',t('sel_err_none'));return}
  const s3err=document.getElementById('s3err');if(s3err)s3err.innerHTML='';
  // Cap qui SEMPRE quello Standard (`max_text_chars`, ~1.5M): a questo step
  // l'utente non ha ancora dichiarato di voler usare Premium. Il cap Gemini
  // (`max_gemini_text_chars`, ~800k) viene invece controllato in
  // `switchAudioTab('premium')` — l'unico punto in cui l'intento Premium è
  // esplicito. Cosi` chi resta su Standard non viene bloccato a torto.
  const _capStd=(bookData&&bookData.max_text_chars)|0;
  if(_capStd>0){
    const chars=_computeSelectedChars();
    if(chars>_capStd){_showSelTooLargeModal(chars,_capStd);return}
  }
  // "Prosegui" è l'ingresso del percorso TTS (principale): riasserisci sempre
  // wizMode='audio'. Senza questo, dopo un giro nel percorso traduzione
  // (goToTranslate imposta 'translate') goToStep(3) mostrerebbe di nuovo panelT3.
  wizMode='audio';
  goToStep(3);
  // Mostra (se del caso) badge + coachmark Voci PREMIUM. Deferred: a questo punto
  // la tab Premium potrebbe non essere ancora popolata da loadVoices/_applyPremiumAvailability.
  setTimeout(maybeShowPremiumHint,0);
}

// ─── Community Live Stats + Modal ──────────────────────────────────────
(function(){
  const FLAGS={it:'🇮🇹',en:'🇬🇧',fr:'🇫🇷',es:'🇪🇸',de:'🇩🇪',zh:'🇨🇳',pt:'🇵🇹',ja:'🇯🇵',ru:'🇷🇺',ko:'🇰🇷',ar:'🇸🇦',hi:'🇮🇳',nl:'🇳🇱',pl:'🇵🇱',tr:'🇹🇷',sv:'🇸🇪',cs:'🇨🇿',el:'🇬🇷',he:'🇮🇱',th:'🇹🇭',uk:'🇺🇦',vi:'🇻🇳',id:'🇮🇩',ro:'🇷🇴',hu:'🇭🇺',da:'🇩🇰',fi:'🇫🇮',no:'🇳🇴',nb:'🇳🇴',sk:'🇸🇰'};

  function animateCount(el,target,duration){
    if(!el) return;
    const start=performance.now();
    (function tick(now){
      const t=Math.min(1,(now-start)/duration);
      const eased=1-Math.pow(1-t,4);
      el.textContent=Math.round(target*eased);
      if(t<1) requestAnimationFrame(tick);
    })(performance.now());
  }

  async function loadLiveStats(){
    const ls=document.getElementById('liveStats');
    const numEl=document.getElementById('lsToday');
    if(!ls||!numEl) return;
    try{
      const r=await fetch('/api/community/stats/today');
      if(!r.ok) return;
      const data=await r.json();
      const count=parseInt(data.count,10)||0;
      ls.classList.remove('ls-pending');
      if(count>0){
        animateCount(numEl,count,1200);
      }else{
        numEl.textContent=count;
      }
    }catch(e){/* silent */}
  }

  function renderStatsRows(data){
    const rows=document.getElementById('smRows');
    const empty=document.getElementById('smEmpty');
    if(!rows) return;
    const top=Array.isArray(data.top)?data.top:[];
    const other=parseInt(data.other,10)||0;
    if(top.length===0 && other===0){
      rows.innerHTML='';
      if(empty) empty.hidden=false;
      return;
    }
    if(empty) empty.hidden=true;
    const max=Math.max(...top.map(r=>r.count),other,1);
    const rowHtml=(flag,code,pct,count,other)=>{
      const cls=other?' other':'';
      return '<div class="stats-row">'+
        '<span class="stats-row-label"><span class="flag">'+flag+'</span><span class="code">'+code+'</span></span>'+
        '<div class="stats-row-bar"><div class="stats-row-bar-fill'+cls+'" data-target="'+pct+'" style="width:0%"></div></div>'+
        '<span class="stats-row-num" data-target="'+count+'">0</span>'+
      '</div>';
    };
    let html='';
    for(const r of top){
      const lang=String(r.lang||'').toLowerCase();
      const flag=FLAGS[lang]||'🌐';
      const code=lang.toUpperCase().slice(0,3)||'??';
      const pct=Math.round(r.count/max*100);
      html+=rowHtml(flag,code,pct,r.count,false);
    }
    if(other>0){
      const pct=Math.round(other/max*100);
      html+=rowHtml('🌐','ALT',pct,other,true);
    }
    rows.innerHTML=html;
  }

  async function openStatsModal(ev){
    if(ev) ev.preventDefault();
    const modal=document.getElementById('statsModal');
    if(!modal) return;
    modal.hidden=false;
    const big=document.getElementById('smBigNum');
    if(big) big.textContent='0';
    const rows=document.getElementById('smRows');
    if(rows) rows.innerHTML='';
    try{
      const r=await fetch('/api/community/stats/month');
      if(!r.ok) throw new Error('http '+r.status);
      const data=await r.json();
      renderStatsRows(data);
      animateCount(big,parseInt(data.monthly,10)||0,1400);
      requestAnimationFrame(()=>requestAnimationFrame(()=>{
        modal.querySelectorAll('.stats-row-bar-fill').forEach(b=>{
          b.style.width=(b.dataset.target||'0')+'%';
        });
      }));
      modal.querySelectorAll('.stats-row-num').forEach(n=>{
        animateCount(n,parseInt(n.dataset.target,10)||0,1400);
      });
    }catch(e){/* error inline non bloccante */}
  }

  function closeStatsModal(){
    const modal=document.getElementById('statsModal');
    if(modal) modal.hidden=true;
  }

  function init(){
    loadLiveStats();
    const more=document.getElementById('lsMore');
    if(more) more.addEventListener('click',openStatsModal);
    const close=document.getElementById('statsModalClose');
    if(close) close.addEventListener('click',closeStatsModal);
    const overlay=document.getElementById('statsModal');
    if(overlay) overlay.addEventListener('click',e=>{ if(e.target===overlay) closeStatsModal(); });
    document.addEventListener('keydown',e=>{
      if(e.key==='Escape' && overlay && !overlay.hidden) closeStatsModal();
    });
  }

  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',init);
  else init();
})();

/* ─── NEWS ─── */
(function(){
  const SEEN_KEY='abm_news_seen_v2';
  function loadSeen(){
    try{return JSON.parse(localStorage.getItem(SEEN_KEY)||'[]');}
    catch(e){return [];}
  }
  function markSeen(id){
    try{
      const seen=loadSeen();
      if(!seen.includes(id)){seen.push(id);localStorage.setItem(SEEN_KEY,JSON.stringify(seen));}
    }catch(e){}
  }
  function fmtDate(ts){
    try{const d=new Date(ts*1000);return d.toLocaleDateString()+' '+d.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});}catch(e){return '';}
  }
  function tt(k,fb){
    const lang=document.documentElement.lang||'en';
    const dict=(typeof L!=='undefined'&&L[lang])?L[lang]:null;
    return (dict&&dict[k])||fb||k;
  }
  function tagLabel(tag){return tt('news_tag_'+tag,tag);}
  function uiLang(){
    // Prefer the JS-side current-language variable (cl) when available;
    // it is the canonical source of truth set by setLang(). Fall back to
    // the html lang attribute for early-page or out-of-context calls.
    if(typeof cl!=='undefined'&&cl) return String(cl).slice(0,2).toLowerCase();
    return (document.documentElement.lang||'en').slice(0,2).toLowerCase();
  }
  function pickI18n(orig,i18n,srcLang){
    const ui=uiLang();
    const dict=(i18n&&typeof i18n==='object')?i18n:{};
    const localized=(dict[ui]||'').trim();
    const enFallback=(dict.en||'').trim();
    const src=(srcLang||'').toLowerCase();
    // Prefer UI-language translation; if missing, fall back to English;
    // only then fall back to the original source text.
    let display=localized;
    // Se lo slot della lingua UI ricopia l'originale di un'altra lingua non e'
    // una traduzione: vale di piu' l'inglese di un testo illeggibile.
    if(display && src && src!==ui && display===orig) display='';
    if(!display && ui!=='en') display=enFallback;
    if(!display) display=orig;
    const hasTr=!!display && display!==orig && (!src || src!==ui);
    return {text:display, hasTr, orig, localized:display};
  }
  function attachI18nToggle(btn,onSet,info){
    if(!info.hasTr){btn.hidden=true;return;}
    btn.hidden=false;
    let showOrig=false;
    const sync=()=>{
      const lbl=tt(showOrig?'comment_show_translation':'comment_show_original','');
      btn.title=lbl||(showOrig?'Show translation':'Show original');
      btn.setAttribute('aria-label',btn.title);
      btn.classList.toggle('active',showOrig);
    };
    sync();
    btn.addEventListener('click',(e)=>{
      e.stopPropagation();
      showOrig=!showOrig;
      onSet(showOrig);
      sync();
    });
  }
  // Il body delle news e' Markdown-lite: reso in HTML da news_md.js, che fa
  // escape dell'input e ammette solo http/https/mailto/path interni negli href.
  // Se il modulo non e' stato caricato si degrada a testo semplice.
  function setBody(el,src){
    if(!el) return;
    if(window.ABMNewsMd&&typeof window.ABMNewsMd.render==='function') window.ABMNewsMd.render(el,src);
    else el.textContent=src||'';
  }
  function buildItem(it){
    const div=document.createElement('div');
    div.className='news-item';
    const titleInfo=pickI18n(it.title||'',it.title_i18n||{},it.lang||'');
    const bodyInfo=pickI18n(it.body||'',it.body_i18n||{},it.lang||'');
    const hasTr=titleInfo.hasTr||bodyInfo.hasTr;
    div.innerHTML=`
      <div class="news-item-head">
        <span class="news-item-tag ${it.tag}">${tagLabel(it.tag)}</span>
        <span class="news-item-date">${fmtDate(it.created_at)}</span>
      </div>
      <h4 class="news-item-title"></h4>
      <div class="news-item-body"></div>
      <div class="news-item-foot">
        <button type="button" class="news-i18n-btn" hidden aria-label="">🌐</button>
      </div>`;
    const titleEl=div.querySelector('.news-item-title');
    const bodyEl=div.querySelector('.news-item-body');
    titleEl.textContent=titleInfo.text;
    setBody(bodyEl,bodyInfo.text);
    if(hasTr){
      const btn=div.querySelector('.news-i18n-btn');
      attachI18nToggle(btn,(showOrig)=>{
        titleEl.textContent=showOrig?titleInfo.orig:titleInfo.localized||titleInfo.orig;
        setBody(bodyEl,showOrig?bodyInfo.orig:bodyInfo.localized||bodyInfo.orig);
      },{hasTr:true,orig:'',localized:''});
    }
    return div;
  }
  function showModal(item){
    const overlay=document.getElementById('newsModal');
    if(!overlay) return;
    const tagEl=document.getElementById('newsModalTag');
    const titleEl=document.getElementById('newsModalTitle');
    const bodyEl=document.getElementById('newsModalBody');
    const okBtn=document.getElementById('newsModalOk');
    const closeBtn=document.getElementById('newsModalClose');
    if(tagEl){tagEl.className='news-modal-tag '+item.tag;tagEl.textContent=tagLabel(item.tag);}
    const tInfo=pickI18n(item.title||'',item.title_i18n||{},item.lang||'');
    const bInfo=pickI18n(item.body||'',item.body_i18n||{},item.lang||'');
    if(titleEl) titleEl.textContent=tInfo.text;
    setBody(bodyEl,bInfo.text);
    if(okBtn) okBtn.textContent=tt('news_modal_ok','OK');
    overlay.hidden=false;
    document.body.style.overflow='hidden';
    function close(){
      overlay.hidden=true;
      document.body.style.overflow='';
      markSeen(item.id);
    }
    if(okBtn) okBtn.onclick=close;
    if(closeBtn) closeBtn.onclick=close;
    overlay.onclick=(e)=>{if(e.target===overlay) close();};
  }
  async function loadNews(){
    const card=document.getElementById('newsCard');
    const list=document.getElementById('newsList');
    const listMore=document.getElementById('newsListMore');
    const toggleMore=document.getElementById('newsToggleMore');
    const empty=document.getElementById('newsEmpty');
    if(!card||!list) return;
    let data;
    try{
      const r=await fetch('/api/community/news');
      if(!r.ok) return;
      data=await r.json();
    }catch(e){return;}
    const items=(data&&data.items)||[];
    if(!items.length){
      card.hidden=true;
      return;
    }
    card.hidden=false;
    list.innerHTML='';
    if(listMore) listMore.innerHTML='';
    if(empty) empty.hidden=true;
    // Show only the latest by default
    list.appendChild(buildItem(items[0]));
    // Hide rest behind expand button
    const rest=items.slice(1);
    if(rest.length&&listMore&&toggleMore){
      for(const it of rest) listMore.appendChild(buildItem(it));
      toggleMore.hidden=false;
      listMore.hidden=true;
      toggleMore.onclick=()=>{
        const open=!listMore.hidden;
        listMore.hidden=open;
        toggleMore.classList.toggle('open',!open);
        const lbl=toggleMore.querySelector('[data-t]');
        if(lbl){
          lbl.setAttribute('data-t',open?'news_show_more':'news_show_less');
          lbl.textContent=tt(open?'news_show_more':'news_show_less');
        }
      };
    }else if(toggleMore){
      toggleMore.hidden=true;
    }
    // One-time modal popup for items flagged as banner, never seen before
    const seen=loadSeen();
    const popup=items.find(it=>it.banner && !seen.includes(it.id));
    if(popup) showModal(popup);
  }
  function init(){
    loadNews();
    // Re-fetch + re-render when the UI language changes so headlines and
    // bodies pick up the freshly selected localized variants.
    window.addEventListener('abm:langchange',()=>{ loadNews(); });
  }
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',init);
  else init();
})();

/* ─── FEEDBACK ─── */
(function(){
  let currentRating=0;
  let lastItems=[];
  const MY_FB_KEY='abm_my_feedbacks';
  function tt(k,fb){
    const lang=document.documentElement.lang||'en';
    const dict=(typeof L!=='undefined')?L[lang]:null;
    return (dict&&dict[k])||fb||k;
  }
  function fmtDate(ts){try{const d=new Date(ts*1000);return d.toLocaleDateString()+' '+d.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});}catch(e){return '';}}
  function loadMyFeedbacks(){
    try{const raw=localStorage.getItem(MY_FB_KEY);if(!raw) return [];
      const arr=JSON.parse(raw);return Array.isArray(arr)?arr:[];
    }catch(e){return [];}
  }
  function saveMyFeedbacks(list){
    try{localStorage.setItem(MY_FB_KEY,JSON.stringify(list.slice(0,30)));}catch(e){}
  }
  function rememberMyFeedback(id,token){
    if(!id||!token) return;
    const list=loadMyFeedbacks().filter(e=>e&&e.id!==id);
    list.unshift({id,token,ts:Date.now()});
    saveMyFeedbacks(list);
  }
  function tokenForFeedback(id){
    const e=loadMyFeedbacks().find(x=>x&&x.id===id);
    return e?e.token:null;
  }
  function forgetMyFeedback(id){
    saveMyFeedbacks(loadMyFeedbacks().filter(e=>e&&e.id!==id));
  }
  function applyPlaceholders(node){
    node.querySelectorAll('[data-t-ph]').forEach(el=>{
      el.setAttribute('placeholder',tt(el.getAttribute('data-t-ph')));
    });
  }
  function renderStars(){
    const wrap=document.getElementById('fbStars');
    if(!wrap) return;
    wrap.innerHTML='';
    for(let i=1;i<=5;i++){
      const b=document.createElement('button');
      b.type='button';
      b.className='fbw-star';
      b.dataset.val=String(i);
      b.setAttribute('role','radio');
      b.setAttribute('aria-checked','false');
      b.setAttribute('aria-label',i+' / 5');
      b.textContent='★';
      b.addEventListener('click',()=>{
        currentRating=i;
        wrap.querySelectorAll('.fbw-star').forEach((s,idx)=>{
          const on=(idx<i);
          s.classList.toggle('active',on);
          s.setAttribute('aria-checked',on?'true':'false');
        });
      });
      wrap.appendChild(b);
    }
  }
  function renderHistogram(hist,total){
    const c=document.getElementById('fbHistogram');
    if(!c) return;
    c.innerHTML='';
    for(let r=5;r>=1;r--){
      const cnt=hist[r-1]||0;
      const pct=total?Math.round((cnt/total)*100):0;
      const row=document.createElement('div');
      row.className='fbw-hist-row';
      row.innerHTML=`<span>${r}★</span><div class="fbw-hist-bar"><div class="fbw-hist-fill" style="width:0"></div></div><span>${cnt}</span>`;
      c.appendChild(row);
      // animate next frame
      requestAnimationFrame(()=>requestAnimationFrame(()=>{
        row.querySelector('.fbw-hist-fill').style.width=pct+'%';
      }));
    }
  }
  function uiLang(){
    if(typeof cl!=='undefined'&&cl) return String(cl).slice(0,2).toLowerCase();
    return (document.documentElement.lang||'en').slice(0,2).toLowerCase();
  }
  function pickI18n(orig,i18n,srcLang){
    const ui=uiLang();
    const dict=(i18n&&typeof i18n==='object')?i18n:{};
    const localized=(dict[ui]||'').trim();
    const enFallback=(dict.en||'').trim();
    const src=(srcLang||'').toLowerCase();
    // Prefer UI-language translation; if missing, fall back to English;
    // only then fall back to the original source text.
    let display=localized;
    // Se lo slot della lingua UI ricopia l'originale di un'altra lingua non e'
    // una traduzione: vale di piu' l'inglese di un testo illeggibile.
    if(display && src && src!==ui && display===orig) display='';
    if(!display && ui!=='en') display=enFallback;
    if(!display) display=orig;
    const hasTr=!!display && display!==orig && (!src || src!==ui);
    return {text:display, hasTr, orig, localized:display};
  }
  function attachI18nToggle(btn,bodyEl,info){
    if(!info.hasTr){btn.hidden=true;return;}
    btn.hidden=false;
    let showOrig=false;
    const sync=()=>{
      const lbl=tt(showOrig?'comment_show_translation':'comment_show_original','');
      btn.title=lbl||(showOrig?'Show translation':'Show original');
      btn.setAttribute('aria-label',btn.title);
      btn.classList.toggle('active',showOrig);
    };
    sync();
    btn.addEventListener('click',(e)=>{
      e.stopPropagation();
      showOrig=!showOrig;
      bodyEl.textContent=showOrig?info.orig:info.localized;
      sync();
    });
  }
  async function deleteOwnFeedback(id){
    const token=tokenForFeedback(id);
    if(!token) return false;
    try{
      const r=await fetch('/api/community/feedback/'+encodeURIComponent(id),{
        method:'DELETE',
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify({token}),
      });
      if(r.ok){forgetMyFeedback(id);return true;}
      // 404/403: stale entry, drop the local token anyway
      if(r.status===404||r.status===403) forgetMyFeedback(id);
    }catch(e){}
    return false;
  }
  function renderRecent(items){
    const list=document.getElementById('fbRecent');
    if(!list) return;
    list.innerHTML='';
    const C_LANG=document.documentElement.lang||'it';
    function escHtml(s){return (s||'').replace(/[<>&"]/g,c=>({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;'}[c]));}
    const withComment=items.filter(it=>it.comment).slice(0,15);
    for(const it of withComment){
      const div=document.createElement('div');
      div.className='fbw-comment';
      const stars='★'.repeat(it.rating||0)+'☆'.repeat(5-(it.rating||0));
      const info=pickI18n(it.comment||'',it.comment_i18n||{},it.comment_lang||'');
      const owned=!!tokenForFeedback(it.id);
      div.innerHTML=`
        <div class="fbw-comment-head">
          <span class="fbw-comment-name"></span>
          <span class="fbw-comment-rating">${stars}</span>
        </div>
        <p class="fbw-comment-body"></p>
        <div class="fbw-comment-foot">
          <button type="button" class="fbw-i18n-btn" hidden aria-label="">🌐</button>
          <span class="fbw-comment-date">${fmtDate(it.created_at)}</span>
          ${owned?'<button type="button" class="fbw-del-btn" aria-label="">🗑</button>':''}
        </div>`;
      div.querySelector('.fbw-comment-name').textContent=it.name||tt('fb_anonymous','Anonymous');
      const body=div.querySelector('.fbw-comment-body');
      body.textContent=info.text;
      attachI18nToggle(div.querySelector('.fbw-i18n-btn'),body,info);
      // Admin reply
      if(it.admin_reply_at > 0){
        const replyDiv=document.createElement('div');
        replyDiv.className='fbw-admin-reply';
        const replyText=it.admin_reply_text||'';
        const replyI18n=it.admin_reply_i18n||{};
        const replyLang=it.admin_reply_lang||'it';
        const replyContent=replyI18n[C_LANG]||replyI18n['it']||replyText;
        replyDiv.innerHTML=`<div class="fbw-admin-reply-head"><span class="fbw-admin-badge">Admin</span><span class="fbw-comment-date">${fmtDate(it.admin_reply_at)}</span></div><p class="fbw-admin-reply-body">${escHtml(replyContent)}</p>`;
        div.appendChild(replyDiv);
      }
      const delBtn=div.querySelector('.fbw-del-btn');
      if(delBtn){
        const lbl=tt('comment_delete','Delete your comment');
        delBtn.title=lbl;delBtn.setAttribute('aria-label',lbl);
        delBtn.addEventListener('click',async(e)=>{
          e.stopPropagation();
          const msg=tt('comment_delete_confirm','Delete your comment? This cannot be undone.');
          if(!window.confirm(msg)) return;
          delBtn.disabled=true;
          const ok=await deleteOwnFeedback(it.id);
          if(ok){loadFeedback();}
          else{delBtn.disabled=false;showMsg(tt('comment_delete_failed','Could not delete the comment.'),'err');}
        });
      }
      list.appendChild(div);
    }
  }
  async function loadFeedback(){
    let data;
    try{
      const r=await fetch('/api/community/feedback');
      if(!r.ok) return;
      data=await r.json();
    }catch(e){return;}
    const avg=document.getElementById('fbAvg');
    const tot=document.getElementById('fbTotal');
    if(avg){
      const v=data.total?Math.max(0,Math.min(5,Number(data.avg)||0)):0;
      const fg=avg.querySelector('.fbw-rating-fg'), fin=avg.querySelector('.fbw-rating-in');
      if(fg&&fin){const p=v/5*100;fg.style.transform='translateX('+(p-100)+'%)';fin.style.transform='translateX('+(100-p)+'%)';}
      avg.setAttribute('aria-label',data.total?v.toFixed(1)+' / 5':'0 / 5');
      avg.setAttribute('content',data.total?v.toFixed(1):'0');
    }
    if(tot){
      tot.textContent=data.total?'· '+data.total+' '+tt('fb_total_reviews'):'';
      tot.setAttribute('content',data.total?String(data.total):'0');
    }
    renderHistogram(data.histogram||[0,0,0,0,0],data.total||0);
    lastItems=data.items||[];
    renderRecent(lastItems);
  }
  function showMsg(text,kind){
    const el=document.getElementById('fbMsg');
    if(!el) return;
    el.className='fbw-msg '+kind;
    el.textContent=text;
    el.hidden=false;
    if(kind==='ok') setTimeout(()=>{el.hidden=true;},4000);
  }
  async function submitFeedback(ev){
    ev.preventDefault();
    if(currentRating<1){
      showMsg(tt('fb_missing_rating'),'err');return;
    }
    const name=(document.getElementById('fbName')||{}).value||'';
    const comment=(document.getElementById('fbComment')||{}).value||'';
    const honeypot=(document.getElementById('fbHoneypot')||{}).value||'';
    const submitBtn=document.getElementById('fbSubmit');
    const originalBtnText=submitBtn?submitBtn.textContent:'';
    if(submitBtn){
      submitBtn.disabled=true;
      submitBtn.classList.add('btn-loading');
      submitBtn.textContent=tt('fb_sending','Sending...');
    }
    try{
      const r=await fetch('/api/community/feedback',{
        method:'POST',
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify({rating:currentRating,name,comment,website:honeypot}),
      });
      if(r.status===429){showMsg(tt('fb_rate_limit'),'err');return;}
      if(r.status===400){
        try{
          const errData=await r.json();
          if(errData && errData.error==='inappropriate_content'){
            showMsg(tt('fb_inappropriate'),'err');return;
          }
          if(errData && errData.error==='missing_rating'){
            showMsg(tt('fb_missing_rating'),'err');return;
          }
          if(errData && errData.error==='name_too_long'){
            showMsg(tt('fb_name_too_long'),'err');return;
          }
          if(errData && errData.error==='comment_too_long'){
            showMsg(tt('fb_comment_too_long'),'err');return;
          }
        }catch(e){}
        showMsg(tt('fb_invalid'),'err');return;
      }
      if(!r.ok){showMsg(tt('fb_invalid'),'err');return;}
      try{
        const data=await r.json();
        if(data&&data.id&&data.delete_token) rememberMyFeedback(data.id,data.delete_token);
      }catch(e){}
      showMsg(tt('fb_thanks'),'ok');
      const form=document.getElementById('fbForm');
      if(form) form.reset();
      currentRating=0;
      document.querySelectorAll('#fbStars .fbw-star').forEach(s=>{
        s.classList.remove('active');
        s.setAttribute('aria-checked','false');
      });
      loadFeedback();
    }catch(e){
      showMsg(tt('fb_invalid'),'err');
    }finally{
      if(submitBtn){
        submitBtn.disabled=false;
        submitBtn.classList.remove('btn-loading');
        submitBtn.textContent=originalBtnText;
      }
    }
  }
  function init(){
    const w=document.getElementById('fbWidget');
    if(!w) return;
    applyPlaceholders(w);
    renderStars();
    const toggle=document.getElementById('fbToggle');
    const panel=document.getElementById('fbPanel');
    if(toggle&&panel){
      toggle.addEventListener('click',()=>{
        const open=!panel.hidden;
        panel.hidden=open;
        toggle.setAttribute('aria-expanded',(!open).toString());
      });
    }
    const form=document.getElementById('fbForm');
    if(form) form.addEventListener('submit',submitFeedback);
    // Re-render the comment list when the user picks a different UI lang.
    window.addEventListener('abm:langchange',()=>{ renderRecent(lastItems); });
    loadFeedback();
  }
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',init);
  else init();
})();

// ─── Modal "Contatta supporto" (footer) ───────────────────────────────
(function(){
  const EMAIL_RE=/^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$/;
  const MSG_MIN=10;
  function el(id){return document.getElementById(id);}
  function showMsg(text,kind){
    const box=el('supMsgBox');
    if(!box)return;
    box.textContent=text;
    box.className='sup-msg '+kind;
    box.hidden=false;
  }
  function clearMsg(){const box=el('supMsgBox');if(box){box.hidden=true;box.textContent='';}}
  window.openSupportModal=function(){
    const m=el('supportModal');
    if(!m)return;
    clearMsg();
    m.classList.add('open');
  };
  window.closeSupportModal=function(){
    const m=el('supportModal');
    if(m)m.classList.remove('open');
  };
  async function submitSupport(ev){
    ev.preventDefault();
    const email=((el('supEmail')||{}).value||'').trim();
    const plan=((el('supPlan')||{}).value||'').trim();
    const book=((el('supBook')||{}).value||'').trim();
    const link=((el('supLink')||{}).value||'').trim();
    const message=((el('supMsg')||{}).value||'').trim();
    const honeypot=((el('supHoneypot')||{}).value||'');
    if(!EMAIL_RE.test(email)){showMsg(t('sup_err_email'),'err');return;}
    if(plan!=='free'&&plan!=='premium'){showMsg(t('sup_err_plan'),'err');return;}
    if(!book){showMsg(t('sup_err_book'),'err');return;}
    if(message.length<MSG_MIN){showMsg(t('sup_err_msg'),'err');return;}
    const btn=el('supSubmit');
    const label=btn?btn.textContent:'';
    if(btn){btn.disabled=true;btn.classList.add('btn-loading');btn.textContent=t('sup_sending');}
    clearMsg();
    try{
      const r=await fetch('/api/support/contact',{
        method:'POST',
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify({email:email,plan:plan,book_title:book,
                             download_link:link,message:message,
                             lang:(typeof cl!=='undefined'?cl:'en'),website:honeypot}),
      });
      if(r.status===429){showMsg(t('sup_err_rate'),'err');return;}
      if(!r.ok){
        let code='';
        try{const d=await r.json();code=(d&&d.error)||'';}catch(e){}
        if(code==='invalid_email'){showMsg(t('sup_err_email'),'err');return;}
        if(code==='invalid_plan'){showMsg(t('sup_err_plan'),'err');return;}
        if(code==='missing_title'){showMsg(t('sup_err_book'),'err');return;}
        if(code==='missing_message'){showMsg(t('sup_err_msg'),'err');return;}
        showMsg(t('sup_err_send'),'err');return;
      }
      showMsg(t('sup_ok'),'ok');
      const form=el('supportForm');
      if(form)form.reset();
    }catch(e){
      showMsg(t('sup_err_network'),'err');
    }finally{
      if(btn){btn.disabled=false;btn.classList.remove('btn-loading');btn.textContent=label;}
    }
  }
  function init(){
    const modal=el('supportModal');
    if(!modal)return;
    const btn=el('supportBtn');
    if(btn)btn.addEventListener('click',function(e){e.preventDefault();openSupportModal();});
    const close=el('supportClose');
    if(close)close.addEventListener('click',closeSupportModal);
    modal.addEventListener('click',function(e){if(e.target===modal)closeSupportModal();});
    const form=el('supportForm');
    if(form)form.addEventListener('submit',submitSupport);
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init);
  else init();
})();

// ═══════════════════ ACCOUNT (magic link + codice) ═══════════════════
// Il bottone e la modale esistono solo se /api/auth/me risponde enabled:true.
// Da loggati la consegna e' sempre via email all'indirizzo dell'account
// (Task 7 lato server): la SPA nasconde i campi email manuali e lo dice.
let _acctMe=null;
let _acctPendingEmail='';
let _acctAfterLogin=null;

function _acctLoggedIn(){return !!(_acctMe&&_acctMe.logged_in&&_acctMe.email)}

async function _acctBoot(){
  try{
    const r=await fetch('/api/auth/me',{cache:'no-store'});
    _acctMe=r.ok?await r.json():null;
  }catch(e){_acctMe=null}
  _acctRender();
  // ?login=1 nell'URL (redirect di /account senza sessione) apre la modale.
  let wantLogin=false,_acctQS=null;
  try{_acctQS=new URLSearchParams(location.search);wantLogin=_acctQS.get('login')==='1'}catch(e){}
  if(wantLogin&&_acctMe&&_acctMe.enabled){
    // Rimuove solo 'login' dalla query string: gli altri parametri (es. utm_*)
    // sopravvivono al replaceState invece di sparire tutti insieme.
    try{
      if(_acctQS){_acctQS.delete('login');const qs=_acctQS.toString();history.replaceState(null,'',location.pathname+(qs?'?'+qs:'')+location.hash)}
      else history.replaceState(null,'',location.pathname);
    }catch(e){}
    if(_acctLoggedIn()){location.href='/account';return}
    _acctAfterLogin=function(){location.href='/account'};
    openLoginModal();
    return;
  }
  // Account che non ha ancora scelto sul piano gratuito: la proposta una
  // tantum prende il posto del fumetto.
  if(_acctMe&&_acctMe.free_offer){_acctFreeOffer(_acctMe);return}
  _acctNudgeMaybe();
}

// Fumetto sotto l'icona account, in due versioni (date locali in localStorage):
// agli utenti non registrati invita ad accedere, al massimo una volta al giorno;
// ai loggati che hanno chiuso la proposta del piano gratuito la ricorda, al
// massimo una volta ogni _ACCT_FREE_NUDGE_DAYS giorni contati anche dall'ultima
// volta che si e' aperta la proposta. Il clic apre la proposta, non attiva nulla.
// Con la libreria quasi piena o piena (archive_nudge) ricorda i piani con piu'
// spazio, con la stessa cadenza su una data sua; il clic porta all'Area personale.
const _ACCT_NUDGE_KEY='abm_acct_nudge_day';
const _ACCT_FREE_NUDGE_KEY='abm_free_nudge_day';
const _ACCT_ARCHIVE_NUDGE_KEY='abm_archive_nudge_day';
const _ACCT_FREE_NUDGE_DAYS=7;
let _acctNudgeTimer=null;
let _acctNudgeKind='';  // 'guest' | 'free' | 'archive' | '' = nascosto
function _acctNudgeToday(){
  const d=new Date();
  return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');
}
// Giorni da a a b (date locali YYYY-MM-DD); NaN se una delle due non si legge.
// Math.round assorbe i giorni da 23 e 25 ore del cambio d'ora.
function _acctDaysBetween(a,b){
  function ms(s){const m=/^(\d{4})-(\d{2})-(\d{2})$/.exec(s||'');return m?new Date(+m[1],m[2]-1,+m[3]).getTime():NaN}
  return Math.round((ms(b)-ms(a))/86400000);
}
function _acctNudgeMaybe(){
  const box=document.getElementById('acctNudge');
  if(!box||!_acctMe||!_acctMe.enabled)return;
  const kind=_acctLoggedIn()
    ?(_acctMe.free_nudge?'free':(_acctMe.archive_nudge==='near_full'||_acctMe.archive_nudge==='full')?'archive':'')
    :'guest';
  if(!kind)return;
  const today=_acctNudgeToday();
  try{
    if(kind==='guest'){
      if(localStorage.getItem(_ACCT_NUDGE_KEY)===today)return;
      localStorage.setItem(_ACCT_NUDGE_KEY,today);
    }else{
      const key=kind==='archive'?_ACCT_ARCHIVE_NUDGE_KEY:_ACCT_FREE_NUDGE_KEY;
      // una data illeggibile o nel futuro (orologio spostato) non blocca il promemoria
      const d=_acctDaysBetween(localStorage.getItem(key),today);
      if(d>=0&&d<_ACCT_FREE_NUDGE_DAYS)return;
      localStorage.setItem(key,today);
    }
  }catch(e){return}
  _acctNudgeKind=kind;
  _acctNudgeFill();
  box.hidden=false;
  _acctNudgeTimer=setTimeout(_acctNudgeHide,20000);
}
// Testo nella lingua corrente: niente data-t, perche' le versioni sono piu'
// d'una e una ha la quota; al cambio lingua lo riscrive _acctRender().
function _acctNudgeFill(){
  const txt=document.getElementById('acctNudgeText');
  if(!txt||!_acctNudgeKind)return;
  txt.textContent=_acctNudgeKind==='free'
    ?t('acct_free_nudge',{quota:_acctFmtBytes(_acctFreeQuota(_acctMe))})
    :_acctNudgeKind==='archive'?t('acct_archive_nudge_'+_acctMe.archive_nudge)
    :t('acct_nudge');
}
function _acctNudgeHide(){
  const box=document.getElementById('acctNudge');
  if(box)box.hidden=true;
  _acctNudgeKind='';
  if(_acctNudgeTimer){clearTimeout(_acctNudgeTimer);_acctNudgeTimer=null}
}
document.addEventListener('DOMContentLoaded',function(){
  const txt=document.getElementById('acctNudgeText');
  if(txt)txt.addEventListener('click',function(){
    const kind=_acctNudgeKind;
    _acctNudgeHide();
    if(kind==='free')_acctFreeOffer(_acctMe);
    else if(kind==='archive')location.href='/account#abbonamento';
    else openLoginModal();
  });
  const x=document.getElementById('acctNudgeClose');
  if(x)x.addEventListener('click',_acctNudgeHide);
});

function _acctRender(){
  const btn=document.getElementById('acctBtn');
  const menu=document.getElementById('acctMenu');
  if(!btn)return;
  const on=!!(_acctMe&&_acctMe.enabled);
  btn.style.display=on?'':'none';
  btn.classList.toggle('on',_acctLoggedIn());
  btn.title=_acctLoggedIn()?t('acct_signed_in_as',{email:_acctMe.email}):t('acct_login');
  btn.setAttribute('aria-label',btn.title);
  if(menu){
    menu.style.display='none';
    btn.setAttribute('aria-expanded','false');
    const em=document.getElementById('acctMenuEmail');
    if(em)em.textContent=_acctLoggedIn()?_acctMe.email:'';
  }
  _acctApplyForcedEmail();
  _acctCloudInviteRender();
  _acctNudgeFill();
}

function _acctBtnClick(){
  if(!_acctLoggedIn()){openLoginModal();return}
  const menu=document.getElementById('acctMenu');
  const btn=document.getElementById('acctBtn');
  if(!menu)return;
  const open=menu.style.display!=='none';
  menu.style.display=open?'none':'';
  if(btn)btn.setAttribute('aria-expanded',open?'false':'true');
}
document.addEventListener('click',function(ev){
  const wrap=document.getElementById('acctWrap');
  const menu=document.getElementById('acctMenu');
  if(menu&&wrap&&!wrap.contains(ev.target)&&menu.style.display!=='none'){
    menu.style.display='none';
    const btn=document.getElementById('acctBtn');if(btn)btn.setAttribute('aria-expanded','false');
  }
});

function _acctShowErr(msg){
  const e=document.getElementById('acctErr');
  if(!e)return;
  if(!msg){e.style.display='none';e.textContent='';return}
  e.textContent=msg;e.style.display='block';
}

function openLoginModal(){
  const m=document.getElementById('loginModal');
  if(!m)return;
  _acctNudgeHide();
  _acctShowErr('');
  const se=document.getElementById('acctStepEmail'), sc=document.getElementById('acctStepCode');
  if(se)se.style.display='';
  if(sc)sc.style.display='none';
  const sb=document.getElementById('acctSendBtn'), vb=document.getElementById('acctVerifyBtn');
  if(sb){sb.style.display='';sb.disabled=false}
  if(vb)vb.style.display='none';
  const inp=document.getElementById('acctEmail');
  if(inp){
    inp.placeholder=t('acct_email_ph');
    if(!inp.value){try{inp.value=(localStorage.getItem('abm_v_email')||'').trim()}catch(e){}}
  }
  const code=document.getElementById('acctCode');
  if(code){code.placeholder=t('acct_code_ph');code.value=''}
  m.classList.add('open');
  try{inp&&inp.focus()}catch(e){}
}
function closeLoginModal(){const m=document.getElementById('loginModal');if(m)m.classList.remove('open');_acctAfterLogin=null}

// Guardia anti doppio-invio: gli onkeydown="Enter" degli input della modale
// chiamano queste funzioni direttamente, scavalcando il bottone disabled.
let _acctBusy=false;
async function _acctRequest(){
  if(_acctBusy)return;
  const inp=document.getElementById('acctEmail');
  const email=((inp&&inp.value)||'').trim();
  if(!email||!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)){_acctShowErr(t('acct_err_generic'));return}
  _acctShowErr('');
  _acctBusy=true;
  const sb=document.getElementById('acctSendBtn');if(sb)sb.disabled=true;
  try{
    const r=await fetch('/api/auth/request',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({email:email,lang:cl})});
    if(r.status===429){_acctShowErr(t('acct_err_rate'));if(sb)sb.disabled=false;return}
    if(!r.ok){_acctShowErr(t('acct_err_generic'));if(sb)sb.disabled=false;return}
    _acctPendingEmail=email;
    try{localStorage.setItem('abm_v_email',email)}catch(e){}
    const se=document.getElementById('acctStepEmail'), sc=document.getElementById('acctStepCode');
    if(se)se.style.display='none';
    if(sc)sc.style.display='';
    const intro=document.getElementById('acctCodeIntro');
    if(intro)intro.textContent=t('acct_code_intro',{email:email});
    if(sb)sb.style.display='none';
    const vb=document.getElementById('acctVerifyBtn');if(vb){vb.style.display='';vb.disabled=false}
    const code=document.getElementById('acctCode');try{code&&code.focus()}catch(e){}
  }catch(e){_acctShowErr(t('acct_err_generic'));if(sb)sb.disabled=false}
  finally{_acctBusy=false}
}

async function _acctBindCurrentJob(dlType){
  // Vincola il job in corso all'email dell'account: unico punto che parla con
  // /api/register_email per "adottare" un job partito anonimo, cosi' i tre
  // chiamanti (login a meta' lavoro in _acctVerify, i due conflitti 409 di
  // submitEmailLate/submitEmailLateTr) non possono divergere sul come si
  // arma la consegna ne' su quali flag locali aggiornare.
  if(!(typeof _acctLoggedIn==='function'&&_acctLoggedIn()&&jobId))return{ok:false};
  try{
    const rr=await fetch('/api/register_email',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({job_id:jobId,email:_acctMe.email,download_type:dlType,lang:cl})});
    const dd=await rr.json().catch(()=>({}));
    if(rr.ok&&!dd.error){
      // onBeforeUnload guarda emailRegistered per entrambi i flussi.
      if(dlType==='translated')trEmailRegistered=true;
      emailRegistered=true;
      if(typeof _updateGenNoticeWarning==='function')_updateGenNoticeWarning();
      return{ok:true};
    }
    return{ok:false,error:dd.error};
  }catch(e){return{ok:false}}
}

async function _acctVerify(){
  if(_acctBusy)return;
  const code=((document.getElementById('acctCode')||{}).value||'').replace(/\D/g,'');
  if(code.length!==6){_acctShowErr(t('acct_err_wrong'));return}
  _acctShowErr('');
  _acctBusy=true;
  const vb=document.getElementById('acctVerifyBtn');if(vb)vb.disabled=true;
  try{
    const r=await fetch('/api/auth/verify',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({email:_acctPendingEmail,code:code})});
    const d=await r.json().catch(()=>({}));
    if(!r.ok||!d.ok){
      const k={wrong:'acct_err_wrong',expired:'acct_err_expired',locked:'acct_err_locked',none:'acct_err_none'}[d.error_code]||'acct_err_generic';
      _acctShowErr(t(k));
      if(vb)vb.disabled=false;
      // codice scaduto/bloccato/inesistente: si torna al primo passo
      if(d.error_code&&d.error_code!=='wrong'){const se=document.getElementById('acctStepEmail'),sc=document.getElementById('acctStepCode'),sb=document.getElementById('acctSendBtn');if(se)se.style.display='';if(sc)sc.style.display='none';if(sb){sb.style.display='';sb.disabled=false}if(vb)vb.style.display='none'}
      return;
    }
    const after=_acctAfterLogin;
    _acctAfterLogin=null;
    closeLoginModal();
    _acctToast(t('acct_signed_in_as',{email:d.email||_acctPendingEmail||''}));
    // Primo accesso senza scelta sul piano gratuito: si decide qui, prima di
    // lasciare la pagina (after) e prima di rileggere lo stato dal server.
    if(d.free_offer)await _acctFreeOffer(d);
    if(after){after();return}
    // ricarica lo stato dal server (email, lingua, piano)
    try{const m=await fetch('/api/auth/me',{cache:'no-store'});_acctMe=m.ok?await m.json():_acctMe}catch(e){}
    if(!_acctLoggedIn()&&d.email)_acctMe={enabled:true,logged_in:true,email:d.email};
    // Login a meta' lavorazione: il server non ha vincolato questo job (e'
    // partito anonimo). Registriamo l'email dell'account ora, altrimenti il
    // banner promette una consegna che nessuno ha armato e il beacon di
    // chiusura pagina uccide comunque il lavoro.
    if(_acctLoggedIn()&&generating&&!jobDone&&jobId&&!(wizMode==='translate'?trEmailRegistered:emailRegistered)){
      const dlType=wizMode==='translate'?'translated':((outputFormat==='zip_rss')?'podcast':(singleFile?'audio':'chapters'));
      await _acctBindCurrentJob(dlType);
    }
    _acctRender();
  }catch(e){_acctShowErr(t('acct_err_generic'));if(vb)vb.disabled=false}
  finally{_acctBusy=false}
}

async function _acctLogout(){
  try{await fetch('/api/auth/logout',{method:'POST'})}catch(e){}
  // la quota del gratuito resta: serve all'invito d'iscrizione, che torna visibile
  _acctMe=_acctMe?{enabled:_acctMe.enabled,logged_in:false,free_quota_bytes:_acctMe.free_quota_bytes}:null;
  _acctRender();
  _acctToast(t('acct_logged_out'));
}

// ── Libreria cloud gratuita: proposta una tantum e invito a fine generazione ──
// Stessa regola di accounts.format_bytes: "N MB" sotto 1 GiB, poi GB con due
// decimali senza zeri finali.
function _acctFmtBytes(n){
  const MIB=1048576,GIB=1073741824;
  n=Math.max(0,Math.floor(Number(n)||0));
  if(n<GIB)return Math.round(n/MIB)+' MB';
  return (n/GIB).toFixed(2).replace(/0+$/,'').replace(/\.$/,'')+' GB';
}

// La quota del piano gratuito la manda il server (/api/auth/me, anche agli
// anonimi, e la risposta di login): vale ABM_PLAN_FREE_MB. Il valore standard,
// 512 MiB, e' solo un ripiego difensivo se il campo manca.
const _ACCT_FREE_QUOTA_DEFAULT=512*1048576;
function _acctFreeQuota(info){
  const q=info&&info.free_quota_bytes;
  return typeof q==='number'?q:_ACCT_FREE_QUOTA_DEFAULT;
}
// Tetto di attesa della scelta: oltre, e' un errore di rete e il modale si chiude.
const _ACCT_FP_TIMEOUT_MS=15000;

let _fpPending=null;
// Mostra #freePlanModal e risolve quando l'utente ha scelto o chiuso. Il
// consenso e' esplicito: i due pulsanti pesano uguale, niente e' preselezionato
// o a fuoco, e chiudere (X, Esc, clic fuori) vale "Non ora". Un errore di rete
// chiude il modale senza registrare nulla: la proposta torna al prossimo accesso.
function _acctFreeOffer(info){
  const m=document.getElementById('freePlanModal');
  if(!m||!info)return Promise.resolve();
  if(_fpPending)return _fpPending;
  // la proposta aperta vale come promemoria: il fumetto riparte da oggi
  try{localStorage.setItem(_ACCT_FREE_NUDGE_KEY,_acctNudgeToday())}catch(e){}
  const body=document.getElementById('fpBody');
  if(body)body.textContent=t('fp_body',{
    quota:_acctFmtBytes(_acctFreeQuota(info)),
    days:info.tolerance_days});
  const bAct=document.getElementById('fpActivate'),bDec=document.getElementById('fpDecline');
  const bX=document.getElementById('fpClose'),panel=document.getElementById('fpPanel');
  _fpPending=new Promise(function(resolve){
    let busy=false,downOnOverlay=false,upOnOverlay=false;
    // chi aveva il focus prima dell'apertura: si legge qui, prima di spostarlo
    // sul riquadro (l'observer dei modali lo leggerebbe dopo e ridarebbe il
    // focus al riquadro, ormai nascosto)
    let opener=document.activeElement;
    if(opener===document.body)opener=null;
    function refocusOpener(){
      const prev=opener;
      opener=null;
      // un elemento tolto dal documento o nascosto nel frattempo non riceve il focus
      if(!prev||!prev.isConnected||!prev.getClientRects().length)return;
      if(getComputedStyle(prev).visibility==='hidden')return;
      try{prev.focus()}catch(e){}
    }
    function onKey(ev){if(ev.key==='Escape')choose('decline')}
    function finish(){
      document.removeEventListener('keydown',onKey);
      m.classList.remove('open');
      refocusOpener();
      m.onclick=null;
      m.onmousedown=null;
      m.onmouseup=null;
      [bAct,bDec,bX].forEach(function(b){if(b){b.onclick=null;b.disabled=false}});
      _fpPending=null;
      resolve();
    }
    async function choose(action){
      if(busy)return;
      busy=true;
      [bAct,bDec].forEach(function(b){if(b)b.disabled=true});
      // un POST appeso lascerebbe il modale bloccato (busy ignora X ed Esc):
      // oltre il tetto e' un errore di rete come gli altri
      const ctrl=new AbortController();
      const tmr=setTimeout(function(){ctrl.abort()},_ACCT_FP_TIMEOUT_MS);
      let saved=false;
      try{
        const r=await fetch('/api/account/free_plan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:action,source:'prompt'}),signal:ctrl.signal});
        const d=await r.json().catch(function(){return{}});
        saved=!!(r.ok&&d.ok);
      }catch(e){}
      finally{clearTimeout(tmr)}
      if(saved){
        info.free_offer=false;
        if(action==='activate')_acctToast(t('fp_on_toast'));
      }else if(action==='activate'){
        // nulla registrato: chi voleva attivare lo deve sapere (puo' farlo
        // dall'area personale); un "Non ora" andato a vuoto resta silenzioso
        _acctToast(t('acct_err_generic'));
      }
      finish();
    }
    if(bAct)bAct.onclick=function(){choose('activate')};
    if(bDec)bDec.onclick=function(){choose('decline')};
    if(bX)bX.onclick=function(){choose('decline')};
    // "clic fuori" solo se pressione e rilascio sono entrambi sullo sfondo: una
    // selezione di testo dal riquadro allo sfondo (o dallo sfondo al riquadro,
    // dove il click nasce comunque sullo sfondo) non e' un rifiuto
    m.onmousedown=function(ev){downOnOverlay=(ev.target===m);upOnOverlay=false};
    m.onmouseup=function(ev){upOnOverlay=(ev.target===m)};
    m.onclick=function(ev){const out=(ev.target===m&&downOnOverlay&&upOnOverlay);downOnOverlay=upOnOverlay=false;if(out)choose('decline')};
    document.addEventListener('keydown',onKey);
    m.classList.add('open');
    // il focus va al riquadro, non a un pulsante: nessuna scelta suggerita
    try{panel&&panel.focus()}catch(e){}
    // Tab resta nel dialogo (aria-modal); si rilascia da solo alla chiusura
    _trapFocusIn(m);
  });
  return _fpPending;
}

// Invito a fine generazione: solo per chi non ha un account. Parla dei libri
// *prossimi*, perche' il job appena scaricato non entra nello storico
// dell'account e il consenso vale solo per i job successivi.
function _acctCloudInviteRender(){
  const box=document.getElementById('cloudInvite');
  if(!box)return;
  // senza quota (gratuito spento dal server) non c'e' nulla da offrire
  const on=!!(_acctMe&&_acctMe.enabled&&!_acctLoggedIn()&&_acctFreeQuota(_acctMe)>0);
  box.style.display=on?'flex':'none';
  if(!on)return;
  const txt=document.getElementById('cloudInviteText');
  if(txt)txt.textContent=t('cloud_invite',{quota:_acctFmtBytes(_acctFreeQuota(_acctMe))});
  const btn=document.getElementById('cloudInviteBtn');
  if(btn)btn.onclick=function(){openLoginModal()};
}

// Conferma breve in cima alla pagina (stesso stile del toast download,
// senza spinner): l'icona cambia stato, ma il cambio da solo si nota poco.
let _acctToastEl=null,_acctToastTimer=null;
function _acctToast(text){
  if(!text)return;
  if(!_acctToastEl){
    _acctToastEl=document.createElement('div');
    _acctToastEl.className='dl-toast acct-toast';
    _acctToastEl.setAttribute('role','status');
    document.body.appendChild(_acctToastEl);
  }
  _acctToastEl.textContent=text;
  requestAnimationFrame(()=>_acctToastEl.classList.add('show'));
  clearTimeout(_acctToastTimer);
  _acctToastTimer=setTimeout(()=>{if(_acctToastEl)_acctToastEl.classList.remove('show')},4000);
}

function _acctApplyForcedEmail(){
  // Da loggati: niente campi email manuali (il server li rifiuterebbe con
  // 409), un banner che dice dove arriva la notifica.
  const on=_acctLoggedIn();
  // Generazione audio: un job puo' essere partito anonimo e vincolato solo
  // dopo un login a meta' lavorazione (vedi _acctVerify). Finche' non e'
  // stato registrato, mostrare qui la promessa di consegna sarebbe falsa e
  // contraddirebbe il banner ATTENZIONE "se chiudi la pagina viene annullato".
  const canForceGen=on&&wizMode!=='translate'&&(!generating||jobDone||emailRegistered);
  // Login a meta' job su un auto-batch partito anonimo: il banner del
  // pagamento resterebbe a fianco di quello dell'account con lo stesso testo.
  const abn=document.getElementById('autoBatchNotice');
  if(abn&&canForceGen)abn.style.display='none';
  const notice=document.getElementById('acctForcedNotice');
  if(notice){
    notice.style.display=canForceGen?'block':'none';
    if(canForceGen){notice.setAttribute('data-t','acct_forced_notice');notice.textContent=t('acct_forced_notice',{email:_acctMe.email});}
    else{notice.removeAttribute('data-t');notice.textContent='';}
  }
  // Traduzione: /api/translate vincola gia' la consegna all'account quando il
  // job e' avviato da loggati (_apply_account_to_job lato server); ma una
  // traduzione partita anonima e vincolata solo dopo un login a meta' lavoro
  // (vedi _acctVerify) ricade nello stesso caso della generazione audio.
  const canForceTr=on&&wizMode==='translate'&&(!generating||jobDone||trEmailRegistered);
  const noticeTr=document.getElementById('acctForcedNoticeTr');
  if(noticeTr){
    noticeTr.style.display=canForceTr?'block':'none';
    if(canForceTr){noticeTr.setAttribute('data-t','acct_forced_notice');noticeTr.textContent=t('acct_forced_notice',{email:_acctMe.email});}
    else{noticeTr.removeAttribute('data-t');noticeTr.textContent='';}
  }
  const areaForce={emailLateArea:canForceGen,emailLateAreaTr:canForceTr};
  Object.keys(areaForce).forEach(function(id){
    const a=document.getElementById(id);
    if(!a)return;
    if(areaForce[id]){a.classList.remove('visible');a.dataset.acctHidden='1'}
    else if(a.dataset.acctHidden){a.classList.add('visible');delete a.dataset.acctHidden}
  });
  const pn=document.getElementById('payEmailNotice');
  if(pn){
    pn.setAttribute('data-t',on?'acct_forced_notice':'pay_email_notice');
    pn.textContent=on?t('acct_forced_notice',{email:_acctMe.email}):t('pay_email_notice');
  }
}
