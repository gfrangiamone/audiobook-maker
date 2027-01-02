// ═══════════════════ HELPERS ═══════════════════
// Ore esatte senza spazio finale ("1h", non "1h "); minuti arrotondati prima di
// dividere, cosi' 119,6 min fa "2h" e non "1h 60min".
function fmtDur(m){if(m<1)return'< 1 min';if(m<59.5)return Math.round(m)+' min';const tm=Math.round(m);const h=Math.floor(tm/60);const r=tm%60;return r>0?h+'h '+r+'min':h+'h'}
function fmtTime(s){if(s<60)return s+'s';const m=Math.floor(s/60);const r=s%60;if(m<60)return m+'m'+(r>0?' '+r+'s':'');return Math.floor(m/60)+'h '+(m%60>0?(m%60)+'m':'')}
function fmtBytes(b){if(b<1024)return b+' B';if(b<1048576)return(b/1024).toFixed(0)+' KB';return(b/1048576).toFixed(1)+' MB'}
function _isEmail(s){return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(s||'')}
function esc(s){const d=document.createElement('div');d.textContent=s;return d.innerHTML}
// Errori del server nelle parole dell'utente. Il codice (`error_code`, `code`, o
// il codice nudo in `error`) sceglie il testo; un codice sconosciuto diventa il
// messaggio di `fallbackKey` (o quello generico). Il testo tecnico del server
// resta in console, mai a schermo: prima usciva "payment_invalid: ..." o
// "PayPal error: Job not found" (ticket 18/10/2026).
const _ERR_KEYS={
  // file e lavoro
  file_type:'err_epub',invalid_file:'err_file_invalid',parse_error:'err_file_invalid',
  no_content:'err_no_content',book_too_heavy:'err_book_too_heavy',pdf_no_text:'err_pdf_no_text',no_chapters:'sel_err_none',
  job_not_found:'err_job_not_found',forbidden:'err_job_not_found',file_gone:'dl_expired',
  already_running:'err_already_running',job_interrupted:'gen_job_restart',
  generation_failed:'err_job_failed',optimization_failed:'err_job_failed',translation_failed:'err_job_failed',
  // servizio
  maintenance:'err_maintenance',server_busy:'server_busy',rate_limit:'acct_err_rate',
  concurrent_limit:'concurrent_limit',concurrent_optimize_limit:'llm_concurrent_limit',
  llm_concurrent_limit:'llm_concurrent_limit',estimate_failed:'err_estimate',
  invalid_email:'tts_quota_email_invalid',email_unavailable:'err_email_unavailable',
  invalid_base_url:'err_podcast_url',
  // voci
  voice_model_unavailable:'err_voice_model_unavailable',voice_model_disabled:'err_voice_model_disabled',
  invalid_voice:'err_voice_model_disabled',gemini_tts_not_configured:'err_voice_model_unavailable',
  speechify_not_configured:'err_voice_model_unavailable',voxcpm_not_configured:'err_voice_model_unavailable',
  unavailable:'err_voice_model_unavailable',voice_not_authorized:'vc_err_voice_not_authorized',
  voice_gone:'vc_err_voice_gone',voice_not_ready:'vc_err_voice_not_ready',voice_lang_mismatch:'vc_err_voice_lang_mismatch',
  quota_exhausted:'gemini_quota_exhausted',budget_exceeded:'gemini_budget_exceeded',
  preview_unavailable:'preview_unavailable',ffmpeg_missing:'preview_unavailable',preview_failed:'prev_error',
  empty_response:'gemini_empty_response',tts_failed:'gemini_empty_response',http_timeout:'gemini_timeout',
  // traduzione
  translation_unavailable:'tr_unavailable',same_lang:'tr_err_same_lang',bad_target_lang:'err_lang_unsupported',
  // pagamenti
  payment_invalid:'vc_err_payment_invalid',invalid_payment:'vc_err_payment_invalid',
  payment_required:'pay_price_updated',payment_not_required:'pay_price_updated',price_changed:'pay_price_updated',
  paypal_unavailable:'pay_paypal_unavailable',paypal_error:'pay_paypal_error',capture_failed:'pay_paypal_capture_failed',
  payment_not_settled:'pay_paypal_unfunded',already_paid_for_job:'pay_paypal_already_paid'
};
function apiErr(d,fallbackKey){
  const key=_ERR_KEYS[d&&(d.error_code||d.code)]||_ERR_KEYS[d&&d.error];
  if(!key)console.warn('[abm] server error',d);
  return t(key||fallbackKey||'err_generic');
}
// Eccezione JS durante una richiesta: rete interrotta o risposta illeggibile.
function netErr(e){console.warn('[abm]',e);return t('sup_err_network')}
// La barra dei pulsanti e' sempre a portata di mano, quindi l'errore puo' nascere
// fuori schermo: block:'nearest' muove la pagina solo in quel caso, e
// scroll-padding in style.css lo tiene fuori da sotto le barre fisse.
function showErr(id,m){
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
  const html='<div class="al al-e fi">'+esc(m)+'</div>';
  const praSlot=_praErrSlot();if(praSlot)praSlot.innerHTML=html;
  let target=null;
  const ids=['progressErr','panel5Err','s3err','aerr'];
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
  if(titleEl)titleEl.textContent=t('dl_last_title');
  if(bodyEl)bodyEl.textContent=t('dl_last_body');
  el.style.display='';
  try{el.scrollIntoView({behavior:'smooth',block:'nearest'})}catch(e){}
}

// ═══════════════════ SOCIAL SHARE ═══════════════════
const SHARE_URL='https://audiobook-maker.com';
function updateShareLinks(){
  var txt=encodeURIComponent(t('share_text'));
  var url=encodeURIComponent(SHARE_URL);
  var full=encodeURIComponent(t('share_text')+' '+SHARE_URL);
  var el;
  el=document.getElementById('fShX');if(el)el.href='https://x.com/intent/tweet?text='+txt+'&url='+url;
  el=document.getElementById('fShFb');if(el)el.href='https://www.facebook.com/sharer/sharer.php?u='+url;
  el=document.getElementById('fShWa');if(el)el.href='https://wa.me/?text='+full;
  el=document.getElementById('fShTg');if(el)el.href='https://t.me/share/url?url='+url+'&text='+txt;
  el=document.getElementById('fShLi');if(el)el.href='https://www.linkedin.com/sharing/share-offsite/?url='+url;
  el=document.getElementById('fShRd');if(el)el.href='https://www.reddit.com/submit?url='+url+'&title='+txt;
}
function copyShareLink(){
  navigator.clipboard.writeText(SHARE_URL).then(function(){
    var tip=document.getElementById('fShCopiedTip');
    if(tip){tip.classList.add('show');setTimeout(function(){tip.classList.remove('show')},2000)}
  }).catch(function(){});
}
// Init share buttons (footer)
document.addEventListener('DOMContentLoaded',function(){
  var fcb=document.getElementById('fShCopy');if(fcb)fcb.onclick=copyShareLink;
  updateShareLinks();
});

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
    body.textContent=t(k,{chars:(charsSelected||0).toLocaleString(),limit:(limit||0).toLocaleString()});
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
  // `free_cap_exceeded` e' il libro sopra il cap della gratuita': il credito
  // mensile puo' essere intatto, quindi il messaggio della quota sarebbe falso.
  let msg=d.free_cap_exceeded?_freeCapNote()
    :_freeQuotaExhaustedText();
  // Solo il ramo quota: su `payment_required` (libro sopra soglia) il credito
  // mensile non c'entra e la riga sarebbe fuorviante.
  if(d.error_code==='free_quota_exhausted'){
    const _st=_freeQuotaStatusLine(d.quota_used_eur,d.quota_limit_eur);
    if(_st)msg+=' '+_st;
  }
  showErr('s3err',msg);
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

