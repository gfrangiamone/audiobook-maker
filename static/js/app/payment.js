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
  return _costVariantLink(_tOr('batch_saving_link','Save with batch (€{price})'),alt,
    _tOr('batch_saving_note','Not in a hurry? You can spend even less'),true);
}
// Il dovuto dello stesso libro senza la variante economica (fast_alt_eur, dal
// server come batch_alt_eur); NaN se la stima non lo porta.
function _fastAltEur(data){
  const b=data&&(Number(data.pocket_eur)>0?data.pocket_breakdown:data.voxcpm_breakdown);
  return (b&&b.fast_alt_eur!=null)?Number(b.fast_alt_eur):NaN;
}
// Variante economica attiva: il ritorno ad ABM TTS, che dal selettore non si
// puo' chiedere (e' gia' li'). Senza stima resta il link, senza prezzo.
function _fastReturnLink(data){
  if(!_isBatchVoiceId(getCurrentVoiceId()))return null;
  return _costVariantLink(_tOr('batch_back_link','Back to ABM TTS (€{price})'),_fastAltEur(data),
    _tOr('batch_back_note','Starts right away, no queue'),false);
}
// La variante economica che non costa meno non ha senso: con pochi capitoli
// ABM TTS puo' essere gratis e il batch no. Si torna ad ABM TTS da soli, mai a
// pagamento aperto o a generazione avviata (la voce e' gia' quella pagata).
function _batchNotCheaper(data){
  const pay=document.getElementById('geminiPayModal');
  return _isBatchVoiceId(getCurrentVoiceId())&&!generating&&!(pay&&!pay.hidden)
    &&_fastAltEur(data)<=Number(data.total_eur)+0.005;
}
// Link della card del costo fra le due varianti di ABM TTS: testo col prezzo
// dell'altra, perche' nel tooltip, passaggio a `batch` al click.
function _costVariantLink(txt,price,note,batch){
  const a=document.createElement('a');
  a.href='#';
  a.className='cost-batch-link';
  // Il prezzo con le sue parentesi resta intero: nella card stretta si va a
  // capo prima di lui («Risparmia con batch» / «(€3.05)»).
  // Ideogrammi esclusi: in cinese non ci sono spazi, e il gruppo
  // indivisibile sarebbe la frase intera.
  const m=/[^\s　-鿿]*\{price\}[^\s　-鿿]*/.exec(txt);
  if(m){
    a.appendChild(document.createTextNode(txt.slice(0,m.index)));
    const p=document.createElement('span');
    p.className='cost-batch-price';
    p.textContent=isNaN(price)?'':m[0].replace('{price}',price.toFixed(2));
    a.appendChild(p);
    a.appendChild(document.createTextNode(txt.slice(m.index+m[0].length)));
  }else{
    a.textContent=txt;
  }
  const tip=document.createElement('span');
  tip.className='tooltip-content';
  tip.setAttribute('role','tooltip');
  tip.textContent=note;
  a.appendChild(tip);
  a.addEventListener('click',e=>{e.preventDefault();_premiumModelChosen(batch);});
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

