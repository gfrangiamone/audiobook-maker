// Banner di consenso cookie, inline in cima al <body> (index_page.py): per chi
// arriva la prima volta il suo testo e' l'elemento LCP della home e deve esserci
// gia' al primo paint. Autonomo: usa solo gtag e i testi che il server scrive qui. Mai il tag di
// chiusura dello script qui dentro, nemmeno nei commenti: chiuderebbe l'inline.
// ═══════════════════ COOKIE CONSENT BANNER (Consent Mode v2) ═══════════════════
(function(){
  const STORAGE_KEY='abm_cookie_consent';
  // Testi della lingua della pagina (chiavi cookie_* di i18n/ui/), dal server.
  const T=__COOKIE_TEXTS__;
  function applyConsent(granted){
    if(typeof gtag!=='function')return;
    const v=granted?'granted':'denied';
    gtag('consent','update',{
      ad_storage:v,ad_user_data:v,ad_personalization:v,analytics_storage:v
    });
  }
  function setChoice(choice){
    try{localStorage.setItem(STORAGE_KEY,choice);}catch(e){}
    applyConsent(choice==='granted');
    hide();
  }
  function build(){
    if(document.getElementById('cookieBanner'))return;
    const t=T;
    const div=document.createElement('div');
    div.id='cookieBanner';
    div.setAttribute('role','dialog');
    div.setAttribute('aria-labelledby','cbTitle');
    div.setAttribute('aria-describedby','cbBody');
    const h=document.createElement('h3');
    h.id='cbTitle';
    h.textContent=t.title;
    const p=document.createElement('p');
    p.id='cbBody';
    p.textContent=t.body;
    const acts=document.createElement('div');
    acts.className='cb-actions';
    const bReject=document.createElement('button');
    bReject.type='button';
    bReject.className='cb-reject';
    bReject.textContent=t.reject;
    bReject.addEventListener('click',()=>setChoice('denied'));
    const bAccept=document.createElement('button');
    bAccept.type='button';
    bAccept.className='cb-accept';
    bAccept.textContent=t.accept;
    bAccept.addEventListener('click',()=>setChoice('granted'));
    acts.appendChild(bReject);
    acts.appendChild(bAccept);
    div.appendChild(h);
    div.appendChild(p);
    div.appendChild(acts);
    document.body.appendChild(div);
  }
  function show(){build();const el=document.getElementById('cookieBanner');if(el)el.classList.add('show');}
  function hide(){const el=document.getElementById('cookieBanner');if(el)el.classList.remove('show');}
  function init(){
    let saved=null;
    try{saved=localStorage.getItem(STORAGE_KEY);}catch(e){}
    if(saved!=='granted'&&saved!=='denied')show();
    // Riapertura del banner su richiesta dalla pagina Privacy (link ?cookies=1).
    try{if(/[?&]cookies=1(?:&|$)/.test(location.search))show();}catch(e){}
  }
  init();
})();
