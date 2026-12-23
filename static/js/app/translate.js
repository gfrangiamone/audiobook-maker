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
    trEmailRegistered=false;
    const area=document.getElementById('emailLateAreaTr');
    if(area){_restoreEmailLate(area);area.classList.add('visible');}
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
  if(!_isEmail(stored))return;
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
  const email=_emailLateValue('notifyEmailLateTr');
  if(!email)return;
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

// Ore di disponibilita' mostrate nel pannello 5: le manda il server a fine
// job, perche' dipendono dalla voce (48 per le PREMIUM, 24 per le standard).
let _panel5Vars={h:24};
function _panel5DescFill(){
  const el=document.getElementById('panel5Desc');
  if(el)el.textContent=t(el.getAttribute('data-t'),_panel5Vars);
}
// L'audiolibro appena finito puo' entrare nella libreria cloud dell'account.
function _panel5LibraryOn(d){
  return d.status==='done'&&_acctLoggedIn()&&!!_acctMe.archive
    &&_acctMe.archive.state==='active'&&(_acctMe.archive.fill_pct||0)<100;
}

function _setPanel5Desc(key,vars){
  // Il pannello 5 e' condiviso audio/traduzione: cambia anche la chiave data-t
  // cosi' un cambio lingua successivo non rimette il testo dell'altro flusso.
  const el=document.getElementById('panel5Desc');
  if(!el)return;
  el.setAttribute('data-t',key);
  if(vars)_panel5Vars=vars;
  _panel5DescFill();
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
  _setPanel5Desc('tr_done_desc');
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

