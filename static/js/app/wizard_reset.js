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
  // Reset AI optimization state (optimizedChapters resta, e si riallinea al server)
  _syncOptimizedChapters().then(()=>{_updateAiOptUI();requestCombinedEstimate()});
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
  _resetEmailLateArea();
  _legacyColor('pMsg','');
  ['xBlk','xCh','xEl','xEta','xSz','xSpd'].forEach(id=>{const el=document.getElementById(id);if(el)el.textContent='—'});
  _legacyW('pBar','0%');_legacyTxt('pPct','0%');
  // Reset wizard progress
  const progressFill=document.getElementById('progressFill');if(progressFill)progressFill.style.width='0%';
  const progressPct=document.getElementById('progressPct');if(progressPct)progressPct.textContent='0%';
  const progressPhase=document.getElementById('progressPhase');if(progressPhase)progressPhase.textContent='—';
  _clearPErr();
  const cnA=document.getElementById('cnA');if(cnA)cnA.style.display='none';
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
  // L'avviso di ripresa parla di un lavoro che da qui in poi non e' piu' quello
  // in pagina: va via insieme al resto dello stato.
  _jobRestored=false;_restoredVoice='';
  const _rn=document.getElementById('restoreNotice');if(_rn)_rn.remove();
  if(hbInterval){clearInterval(hbInterval);hbInterval=null}
  if(document._hbVis){document.removeEventListener('visibilitychange',document._hbVis);document._hbVis=null}
  generating=false;jobDone=false;
  wizMode='audio';trPaymentToken=null;trEstimate=null;trEmailRegistered=false;
  unlockUI();
  _stopAnalyzedHeartbeat();
  _wizStep=1;_wizMaxStep=1;
  updateWizardSteps(1);
  const panels=document.querySelectorAll('.panel');
  panels.forEach(p=>p.classList.remove('active'));
  const panel1=document.getElementById('panel1');if(panel1)panel1.classList.add('active');
  document.getElementById('uz').classList.remove('ok');
  document.getElementById('ufn').style.display='none';
  document.getElementById('fi').value='';
  const chapterRows=document.getElementById('chapterRows');if(chapterRows)chapterRows.innerHTML='';
  document.getElementById('s3err').innerHTML='';
  const selBar=document.getElementById('selBar');if(selBar)selBar.classList.remove('vis');
  singleFile=true;isTxtFile=false;outputFormat='m4b';podcastBaseUrl='';
  _applyOutputOptionsForType(false);
  document.getElementById('fgOut').style.display='';
  const _vOutR=document.getElementById('vOut');if(_vOutR){_vOutR.value='m4b';onOutputChange();}
  previewStop();
  bookData=null;jobId=null;_premiumModelPicked=false;_batchVariant=false;
  emailRegistered=false;_ttsQuotaAck=false;_langMismatchAck=false;_langAssumedAck=false;previewListened=false;
  _currentPreviewSig=null;_knownPreviewSigs.clear();
  ['bkCover','s4bkCover'].forEach(id=>{var el=document.getElementById(id);if(el){el.style.display='none';el.src=''}});
  const coverPlaceholder=document.getElementById('coverPlaceholder');if(coverPlaceholder)coverPlaceholder.style.display='';
  // Reset wizard generation UI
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
  const emailLateAreaTr=document.getElementById('emailLateAreaTr');if(emailLateAreaTr)_restoreEmailLate(emailLateAreaTr);
  const btnTrAdopt=document.getElementById('btnTrAdopt');if(btnTrAdopt)btnTrAdopt.style.display='none';
  const cnA=document.getElementById('cnA');if(cnA)cnA.style.display='none';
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
  const aiOptCard3=document.getElementById('aiOptCard');if(aiOptCard3)aiOptCard3.classList.remove('enabled');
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

// Markup originale (input+bottone, gia' i18n-izzato) delle due aree email, audio
// e traduzione: la conferma lo sostituisce, _restoreEmailLate() lo rimette.
const _emailLateHTML={};
function _setEmailLateConfirm(area,msg){
  if(!area)return;
  if(area.querySelector('input'))_emailLateHTML[area.id]=area.innerHTML;
  while(area.firstChild)area.removeChild(area.firstChild);
  const span=document.createElement('span');
  span.style.color='var(--ok)';
  span.style.fontSize='.84rem';
  span.textContent=msg;
  area.appendChild(span);
  // Il box non chiede piu' l'indirizzo: il bottone QR si affianca all'annullo.
  try{ _syncTransferBtnPlacement(); }catch(_e){}
}

// Riporta un'area email allo stato iniziale (nascosta, campo vuoto e scrivibile).
function _restoreEmailLate(area){
  area.classList.remove('visible');
  if(!area.querySelector('input')&&_emailLateHTML[area.id])area.innerHTML=_emailLateHTML[area.id];
  const inp=area.querySelector('input');
  if(inp){inp.disabled=false;inp.readOnly=false;inp.value='';}
  const btn=area.querySelector('button');
  if(btn)btn.disabled=false;
}

// L'indirizzo scritto nel campo `id`; '' se non e' valido, dopo averlo detto
// accanto al campo (prima il bottone non faceva nulla, senza spiegazioni).
function _emailLateValue(id){
  const input=document.getElementById(id);
  const email=(input.value||'').trim();
  if(_isEmail(email))return email;
  input.setCustomValidity(t('tts_quota_email_invalid')||'Please enter a valid email address.');
  input.reportValidity();
  input.oninput=()=>input.setCustomValidity('');
  return '';
}

function _resetEmailLateArea(){
  // Ripristina lo stato iniziale dell'area email tra una generazione e la
  // successiva: rimuove la conferma verde stantia ("Email recepita") del job
  // precedente e ricostruisce input+bottone distrutti da _setEmailLateConfirm.
  // Nasconde anche il banner auto-batch del job precedente.
  const area=document.getElementById('emailLateArea');
  if(area){
    // Anche i controlli disabilitati dall'auto-batch (_lockEmailLateBoxAutoBatch).
    _restoreEmailLate(area);
    try{ _syncTransferBtnPlacement(); }catch(_e){}
  }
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
  if(!_isEmail(stored))return false;
  const input=document.getElementById('notifyEmailLate');
  if(input&&!input.value)input.value=stored;
  return false;
}

async function submitEmailLate(){
  const email=_emailLateValue('notifyEmailLate');
  if(!email)return;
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

