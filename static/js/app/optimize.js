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
  const aiToggle=document.getElementById('aiToggle');
  _aiOptPreselectReset();
  if(aiToggle){
    aiToggle.checked=false;
    aiToggle.onchange=function(){_aiOptUserSet=true;_aiOptAuto=false;toggleAIOptimization()};
  }
}

function toggleAIOptimization(){
  const aiToggle=document.getElementById('aiToggle');
  aiOptEnabled=aiToggle?aiToggle.checked:!aiOptEnabled;
  if(aiToggle)aiToggle.checked=aiOptEnabled;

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
  const cnt=_getSelectedChapterIndexes().length;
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

// Elenco dei capitoli gia' ottimizzati riletto dal server. Quando la lettura
// parte da sola dopo l'ottimizzazione la pagina non lo riceve: tornando ai
// capitoli l'AI si poteva riaccendere e ripagare sullo stesso testo (ticket del
// 29/12/2026). La stima in cache e' di prima dell'ottimizzazione: si rifa'.
async function _syncOptimizedChapters(){
  const id=jobId;
  try{
    const est=await fetch('/api/optimize_estimate/'+id).then(r=>r.json());
    if(id!==jobId||!est.optimized_chapters)return;
    optimizedChapters=est.optimized_chapters;
    _estimateCache.key=null;
  }catch(e){console.warn('[optimize] sync optimized chapters failed:',e)}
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
  _genBtnBusy(true);

  if(aiOptEnabled&&!_allSelectedOptimized())await _syncOptimizedChapters();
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
      if(est.error){showS3Err(est.error);_genBtnBusy(false);return}
      if(est.requires_payment&&!paymentToken){
        // Pagamento al Generate: config PayPal aggiornata, poi modal condiviso
        // Buono/PayPal (stesso strumento delle voci premium).
        await _loadLlmPaymentConfig();
        paymentToken=await _showPaymentModal(est.cost_eur,est.chars);
        if(!paymentToken){_genBtnBusy(false);return}
      }
    }catch(e){showS3Err('Estimate error: '+e.message);_genBtnBusy(false);return}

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
        // Prima la vista, poi il messaggio: nell'ordine inverso l'errore faceva
        // scorrere la pagina sull'avanzamento che stava per sparire.
        unlockUI();
        if(d.error_code==='selection_too_large'){
          _showSelTooLargeModal(d.chars_selected,d.chars_limit);return;
        }
        if(d.error_code==='free_quota_exhausted'||d.error_code==='payment_required'){
          _handlePremiumPaymentRequired(d);return;
        }
        if(d.error_code==='llm_concurrent_limit'||d.error_code==='concurrent_optimize_limit'){
          showErr('s3err',t('llm_concurrent_limit')||d.error);
        }else{showPErr(d.error)}
        return;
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
      unlockUI();
      showPErr('Error: '+e.message);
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
        if(!(await _confirmLangMismatch(gd))){unlockUI();return}
        genPayload.confirm_language=true;
        gr=await fetch('/api/generate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(genPayload)});
        gd=await gr.json();
      }
      if(gd.error){
        unlockUI();
        if(gd.error_code==='selection_too_large'){
          _showSelTooLargeModal(gd.chars_selected,gd.chars_limit);return;
        }
        if(gd.error_code==='job_terminated'){
          showErr('s3err',_jobTerminatedMsg(gd));
          return;
        }
        if(gd.error_code==='free_tts_cap_reached'){_handleTtsCapReached(gd);return;}
        if(gd.error_code==='free_tts_quota_exhausted'){_handleTtsQuotaGate(gd);return;}
        if(gd.error_code==='server_busy'){
          showErr('s3err',t('server_busy')||gd.error);
          return;
        }
        if(gd.error_code==='concurrent_limit'){
          showErr('s3err',t('concurrent_limit')||gd.error);
          return;
        }
        if(gd.error_code==='free_quota_exhausted'||gd.error_code==='payment_required'){
          _handlePremiumPaymentRequired(gd);return;
        }
        if(_handleVcGenerateError(gd)){
          return;
        }
        if(gd.error_code==='gemini_overload'){
          // Pre-flight block sincrono: nessun job avviato, nessun payment consumato.
          document.getElementById('cnA').style.display='none';
          try{console.log('[abm] gemini_overload (sync /api/generate):', gd);}catch(e){}
          _showGeminiOverloadModal(gd);
          return;
        }
        showPErr(gd.error);return;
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
    }catch(e){unlockUI();showPErr('Error: '+e.message)}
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
          '<button id="geminiOverloadBtn" class="btn btn-primary" style="padding:8px 16px;border-radius:8px;background:var(--btn-bg);color:var(--btn-tx);border:none;font-weight:600;cursor:pointer">'+btnLabel+'</button>'+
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
      jobDone=false;unlockUI();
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
  _genView(true);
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
      var external=generating;   // annullato da qui: _resetAfterOptCancel() ha gia' sbloccato
      finished=true;es.close();_hideJobRunningModal(false,myJobId);_setCancelButtonMode('gen');
      unlockUI();
      if(external)showPErr(t('opt_cancelled')||'Optimization cancelled');
      return;
    }
    if(d.status==='optimized'){
      finished=true;es.close();
      _setCancelButtonMode('gen');
      _syncOptimizedChapters();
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
      unlockUI();_genView(true);return;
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

