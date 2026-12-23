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
  const fmt=(n)=>{n=Number(n)||0;try{return n.toLocaleString()}catch(e){return String(n)}};
  const cap=fmt(d&&d.quota_cap_chars),used=fmt(d&&d.quota_used_chars);
  let txt=t('tts_cap_msg',{used:used,cap:cap});
  if(!txt||txt==='tts_cap_msg')txt='You have reached this month\'s ceiling for the standard voices ('+used+' of '+cap+' characters). The counter resets at the start of next month; the premium voices stay available now.';
  showErr('s3err',txt);
}
function closeTtsQuotaModal(){const m=document.getElementById('ttsQuotaModal');if(m)m.classList.remove('open')}
async function _submitTtsQuotaGate(){
  const inp=document.getElementById('ttsQuotaEmail');
  const email=((inp&&inp.value)||'').trim();
  const err=document.getElementById('ttsQuotaErr');
  const showE=(msg)=>{if(err){err.textContent=msg;err.style.display=''}};
  if(!_isEmail(email)){showE(t('tts_quota_email_invalid')||'Please enter a valid email address.');return}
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
  _setCancelButtonMode('gen');
  _completeCancelUI();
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
  btnOk.style.cssText='padding:8px 16px;border-radius:8px;background:var(--btn-bg);color:var(--btn-tx);border:none;font-weight:600;cursor:pointer';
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
  var host=document.getElementById('progressErr');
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
  unlockUI();
  // La consegna via email e il QR valevano per il job annullato.
  emailRegistered=false;
  const qr=document.getElementById('transferStartArea');if(qr)qr.hidden=true;
  _resetEmailLateArea();
  _legacyW('pBar','0%');_legacyTxt('pPct','0%');
  const progressFill=document.getElementById('progressFill');if(progressFill)progressFill.style.width='0%';
  const progressPct=document.getElementById('progressPct');if(progressPct)progressPct.textContent='0%';
  ['xBlk','xCh','xEl','xEta','xSz','xSpd'].forEach(id=>{const el=document.getElementById(id);if(el)el.textContent='—'});
  _legacyTxt('pMsg','','');
  document.querySelectorAll('#pra .ps').forEach(el=>{el.style.display=''});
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

