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
      if(!(await _confirmLangMismatch(d))){unlockUI();return}
      payload.confirm_language=true;
      r=await fetch('/api/generate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
      d=await r.json();
    }
    if(d.error){
      unlockUI();
      if(d.error_code==='selection_too_large'){
        showErr('s3err',d.error);return;
      }
      if(d.error_code==='job_terminated'){
        showErr('s3err',_jobTerminatedMsg(d));
        return;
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
        return;
      }
      if(d.error_code==='server_busy'){
        showErr('s3err',t('server_busy')||d.error);
        return;
      }
      if(d.error_code==='concurrent_limit'){
        showErr('s3err',t('concurrent_limit')||d.error);
        return;
      }
      if(d.error_code==='gemini_overload'){
        document.getElementById('cnA').style.display='none';
        try{console.log('[abm] gemini_overload (sync /api/generate):', d);}catch(e){}
        _showGeminiOverloadModal(d);
        return;
      }
      showPErr(d.error);return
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
  }catch(e){unlockUI();showPErr('Error: '+e.message)}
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
    if(host)host.prepend(n);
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
    input.value=_isEmail(real)?real:(maskedEmail||'');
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
        es.close();
        // Il server ha gia' rimesso il libro in stato "analyzed": si resta al
        // passo 4, pronti a ripartire. Si torna al passo 1 solo se il job e'
        // stato chiuso dalla moderazione anti-abuso (motivo e data, mai il
        // meccanismo).
        const terminated=d.error_code==='job_terminated';
        const external=generating;   // annullato da qui: _completeCancelUI() ha gia' sbloccato
        _hideJobRunningModal(terminated,myJobId);
        document.getElementById('cnA').style.display='none';unlockUI();
        if(terminated||external)showPErr(terminated?_jobTerminatedMsg(d):t('cancelled_msg'));
        if(!terminated)_renderGeminiCancelSummary(d);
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
        _setPanel5Desc('p5_desc',{h:d.retention_hours||24});
        if(_panel5LibraryOn(d))_setPanel5Desc('p5_desc_library');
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

