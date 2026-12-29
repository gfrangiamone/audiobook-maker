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
// valgono per /api/generate e per /api/optimize con auto_generate. Vuote si
// mandano lo stesso: tolgono dal job quelle del giro precedente.
function getVoiceOptions(){
  const v=getCurrentVoiceId(),o={};
  if(_isGeminiVoiceId(v)){
    o.gemini_style_instruction=(document.getElementById('geminiStyle')?.value||'').trim().slice(0,200);
    o.gemini_accent=_getAccentVariant();
  }
  return o;
}
function getEstimateCacheKey(){
  const tab=wizardState.audioTab||'standard';
  const model=(tab==='premium')?(_premiumModel()||'flash31'):'none';
  const aiOpt=document.getElementById('aiToggle')?.checked?'1':'0';
  const chapters=(typeof _getSelectedChapterIndexes==='function'?_getSelectedChapterIndexes():[]).join(',');
  const rate=document.getElementById('vr')?.value||'+0%';
  const lang=bookLangState.code||cl||'';
  const pf=getParenFlags();
  const paren=(pf.read_round_parens?'1':'0')+(pf.read_square_brackets?'1':'0');
  return (jobId||'')+'|'+tab+'|'+model+'|'+aiOpt+'|'+rate+'|'+lang+'|'+chapters+'|'+paren;
}
function requestCombinedEstimate(){
  // Il prezzo scritto vale ancora la scelta di prima: attenuato finche' non
  // arriva quello nuovo (renderEstimate), altrimenti sembra gia' quello giusto.
  if(_estimateCache.key!==getEstimateCacheKey())document.getElementById('costPreviewBox')?.classList.add('is-stale');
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
    if(_batchNotCheaper(data)){
      _premiumModelChosen(false);
      return _doCombinedEstimate();
    }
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
  document.getElementById('costPreviewBox')?.classList.remove('is-stale');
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
  // Invito al batch, o ritorno alla consegna immediata: in alto a destra,
  // all'altezza del costo.
  const batchSlot=document.getElementById('costBatchHint');
  if(batchSlot){
    batchSlot.textContent='';
    const link=_batchSavingLink(data)||_fastReturnLink(data);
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

