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
  if(!_isEmail(email)){_acctShowErr(t('acct_err_generic'));return}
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
    return{ok:false,error:apiErr(dd)};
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
