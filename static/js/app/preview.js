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

  const selTot=document.getElementById('selTot');if(selTot)selTot.textContent=d.total_chapters;

  const rows=document.getElementById('chapterRows');
  if(rows)rows.innerHTML='';
  for(const ch of d.chapters){
    if(rows){
      const row=document.createElement('div');
      row.className='chapter-row';
      row.dataset.idx=ch.index;
      row.dataset.words=ch.words;
      row.dataset.mins=ch.estimated_minutes;
      const cb=document.createElement('input');
      cb.type='checkbox';cb.checked=true;cb.dataset.idx=ch.index;
      cb.addEventListener('change',updateSelection);
      const num=document.createElement('span');
      num.className='ch-num';num.textContent=ch.index+'.';
      const title=document.createElement('span');
      title.className='ch-title';title.textContent=ch.title.substring(0,60);
      const chars=document.createElement('span');
      chars.className='ch-chars';chars.textContent=fmtDur(ch.estimated_minutes);
      row.appendChild(cb);row.appendChild(num);row.appendChild(title);row.appendChild(chars);
      row.addEventListener('click',e=>{if(e.target.tagName==='INPUT')return;cb.checked=!cb.checked;updateSelection()});
      rows.appendChild(row);
    }
  }
  updateSelection();
}

function updateSelection(){
  // Clear any stale selection error (too large, no chapters): the user is changing the
  // selection in response to it, so the previous message is no longer relevant.
  ['s3err','p2info'].forEach(id=>{const el=document.getElementById(id);if(el)el.innerHTML=''});
  let cnt=0;
  _getAllCheckboxes().forEach(cb=>{
    if(cb.checked)cnt++;
    cb.closest('.chapter-row').classList.toggle('unchecked',!cb.checked);
  });
  // Update wizard counter
  const selCnt=document.getElementById('selCnt');if(selCnt)selCnt.textContent=cnt;

  // Selection bar
  const selBar=document.getElementById('selBar');if(selBar)selBar.classList.add('vis');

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

function _getAllCheckboxes(){return document.querySelectorAll('#chapterRows .chapter-row input[type=checkbox]')}
function _getSelectedChapterIndexes(){const idxs=[];_getAllCheckboxes().forEach(cb=>{if(cb.checked)idxs.push(parseInt(cb.dataset.idx))});return idxs}
function _allSelectedOptimized(){const sel=_getSelectedChapterIndexes();if(!sel.length)return false;return sel.every(idx=>optimizedChapters.includes(idx))}
// La classe 'unchecked' delle righe la mette updateSelection().
function _checkChapters(want){_getAllCheckboxes().forEach(cb=>{cb.checked=want(cb)});updateSelection()}
function chSelAll(){_checkChapters(()=>true)}
function chSelNone(){_checkChapters(()=>false)}
function chSelInvert(){_checkChapters(cb=>!cb.checked)}

