// ─── Community Live Stats + Modal ──────────────────────────────────────
(function(){
  const FLAGS={it:'🇮🇹',en:'🇬🇧',fr:'🇫🇷',es:'🇪🇸',de:'🇩🇪',zh:'🇨🇳',pt:'🇵🇹',ja:'🇯🇵',ru:'🇷🇺',ko:'🇰🇷',ar:'🇸🇦',hi:'🇮🇳',nl:'🇳🇱',pl:'🇵🇱',tr:'🇹🇷',sv:'🇸🇪',cs:'🇨🇿',el:'🇬🇷',he:'🇮🇱',th:'🇹🇭',uk:'🇺🇦',vi:'🇻🇳',id:'🇮🇩',ro:'🇷🇴',hu:'🇭🇺',da:'🇩🇰',fi:'🇫🇮',no:'🇳🇴',nb:'🇳🇴',sk:'🇸🇰'};

  function animateCount(el,target,duration){
    if(!el) return;
    const start=performance.now();
    (function tick(now){
      const t=Math.min(1,(now-start)/duration);
      const eased=1-Math.pow(1-t,4);
      el.textContent=Math.round(target*eased);
      if(t<1) requestAnimationFrame(tick);
    })(performance.now());
  }

  async function loadLiveStats(){
    const ls=document.getElementById('liveStats');
    const numEl=document.getElementById('lsToday');
    if(!ls||!numEl) return;
    try{
      const r=await fetch('/api/community/stats/today');
      if(!r.ok) return;
      const data=await r.json();
      const count=parseInt(data.count,10)||0;
      ls.classList.remove('ls-pending');
      if(count>0){
        animateCount(numEl,count,1200);
      }else{
        numEl.textContent=count;
      }
    }catch(e){/* silent */}
  }

  function renderStatsRows(data){
    const rows=document.getElementById('smRows');
    const empty=document.getElementById('smEmpty');
    if(!rows) return;
    const top=Array.isArray(data.top)?data.top:[];
    const other=parseInt(data.other,10)||0;
    if(top.length===0 && other===0){
      rows.innerHTML='';
      if(empty) empty.hidden=false;
      return;
    }
    if(empty) empty.hidden=true;
    const max=Math.max(...top.map(r=>r.count),other,1);
    const rowHtml=(flag,code,pct,count,other)=>{
      const cls=other?' other':'';
      return '<div class="stats-row">'+
        '<span class="stats-row-label"><span class="flag">'+flag+'</span><span class="code">'+code+'</span></span>'+
        '<div class="stats-row-bar"><div class="stats-row-bar-fill'+cls+'" data-target="'+pct+'" style="width:0%"></div></div>'+
        '<span class="stats-row-num" data-target="'+count+'">0</span>'+
      '</div>';
    };
    let html='';
    for(const r of top){
      const lang=String(r.lang||'').toLowerCase();
      const flag=FLAGS[lang]||'🌐';
      const code=lang.toUpperCase().slice(0,3)||'??';
      const pct=Math.round(r.count/max*100);
      html+=rowHtml(flag,code,pct,r.count,false);
    }
    if(other>0){
      const pct=Math.round(other/max*100);
      html+=rowHtml('🌐','ALT',pct,other,true);
    }
    rows.innerHTML=html;
  }

  async function openStatsModal(ev){
    if(ev) ev.preventDefault();
    const modal=document.getElementById('statsModal');
    if(!modal) return;
    modal.hidden=false;
    const big=document.getElementById('smBigNum');
    if(big) big.textContent='0';
    const rows=document.getElementById('smRows');
    if(rows) rows.innerHTML='';
    try{
      const r=await fetch('/api/community/stats/month');
      if(!r.ok) throw new Error('http '+r.status);
      const data=await r.json();
      renderStatsRows(data);
      animateCount(big,parseInt(data.monthly,10)||0,1400);
      requestAnimationFrame(()=>requestAnimationFrame(()=>{
        modal.querySelectorAll('.stats-row-bar-fill').forEach(b=>{
          b.style.width=(b.dataset.target||'0')+'%';
        });
      }));
      modal.querySelectorAll('.stats-row-num').forEach(n=>{
        animateCount(n,parseInt(n.dataset.target,10)||0,1400);
      });
    }catch(e){/* error inline non bloccante */}
  }

  function closeStatsModal(){
    const modal=document.getElementById('statsModal');
    if(modal) modal.hidden=true;
  }

  function init(){
    loadLiveStats();
    const more=document.getElementById('lsMore');
    if(more) more.addEventListener('click',openStatsModal);
    const close=document.getElementById('statsModalClose');
    if(close) close.addEventListener('click',closeStatsModal);
    const overlay=document.getElementById('statsModal');
    if(overlay) overlay.addEventListener('click',e=>{ if(e.target===overlay) closeStatsModal(); });
    document.addEventListener('keydown',e=>{
      if(e.key==='Escape' && overlay && !overlay.hidden) closeStatsModal();
    });
  }

  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',init);
  else init();
})();

/* ─── NEWS ─── */
(function(){
  const SEEN_KEY='abm_news_seen_v2';
  function loadSeen(){
    try{return JSON.parse(localStorage.getItem(SEEN_KEY)||'[]');}
    catch(e){return [];}
  }
  function markSeen(id){
    try{
      const seen=loadSeen();
      if(!seen.includes(id)){seen.push(id);localStorage.setItem(SEEN_KEY,JSON.stringify(seen));}
    }catch(e){}
  }
  function fmtDate(ts){
    try{const d=new Date(ts*1000);return d.toLocaleDateString()+' '+d.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});}catch(e){return '';}
  }
  function tt(k,fb){
    const lang=document.documentElement.lang||'en';
    const dict=(typeof L!=='undefined'&&L[lang])?L[lang]:null;
    return (dict&&dict[k])||fb||k;
  }
  function tagLabel(tag){return tt('news_tag_'+tag,tag);}
  function uiLang(){
    // Prefer the JS-side current-language variable (cl) when available;
    // it is the canonical source of truth set by setLang(). Fall back to
    // the html lang attribute for early-page or out-of-context calls.
    if(typeof cl!=='undefined'&&cl) return String(cl).slice(0,2).toLowerCase();
    return (document.documentElement.lang||'en').slice(0,2).toLowerCase();
  }
  function pickI18n(orig,i18n,srcLang){
    const ui=uiLang();
    const dict=(i18n&&typeof i18n==='object')?i18n:{};
    const localized=(dict[ui]||'').trim();
    const enFallback=(dict.en||'').trim();
    const src=(srcLang||'').toLowerCase();
    // Prefer UI-language translation; if missing, fall back to English;
    // only then fall back to the original source text.
    let display=localized;
    // Se lo slot della lingua UI ricopia l'originale di un'altra lingua non e'
    // una traduzione: vale di piu' l'inglese di un testo illeggibile.
    if(display && src && src!==ui && display===orig) display='';
    if(!display && ui!=='en') display=enFallback;
    if(!display) display=orig;
    const hasTr=!!display && display!==orig && (!src || src!==ui);
    return {text:display, hasTr, orig, localized:display};
  }
  function attachI18nToggle(btn,onSet,info){
    if(!info.hasTr){btn.hidden=true;return;}
    btn.hidden=false;
    let showOrig=false;
    const sync=()=>{
      const lbl=tt(showOrig?'comment_show_translation':'comment_show_original','');
      btn.title=lbl||(showOrig?'Show translation':'Show original');
      btn.setAttribute('aria-label',btn.title);
      btn.classList.toggle('active',showOrig);
    };
    sync();
    btn.addEventListener('click',(e)=>{
      e.stopPropagation();
      showOrig=!showOrig;
      onSet(showOrig);
      sync();
    });
  }
  // Il body delle news e' Markdown-lite: reso in HTML da news_md.js, che fa
  // escape dell'input e ammette solo http/https/mailto/path interni negli href.
  // Se il modulo non e' stato caricato si degrada a testo semplice.
  function setBody(el,src){
    if(!el) return;
    if(window.ABMNewsMd&&typeof window.ABMNewsMd.render==='function') window.ABMNewsMd.render(el,src);
    else el.textContent=src||'';
  }
  function buildItem(it){
    const div=document.createElement('div');
    div.className='news-item';
    const titleInfo=pickI18n(it.title||'',it.title_i18n||{},it.lang||'');
    const bodyInfo=pickI18n(it.body||'',it.body_i18n||{},it.lang||'');
    const hasTr=titleInfo.hasTr||bodyInfo.hasTr;
    div.innerHTML=`
      <div class="news-item-head">
        <span class="news-item-tag ${it.tag}">${tagLabel(it.tag)}</span>
        <span class="news-item-date">${fmtDate(it.created_at)}</span>
      </div>
      <h4 class="news-item-title"></h4>
      <div class="news-item-body"></div>
      <div class="news-item-foot">
        <button type="button" class="news-i18n-btn" hidden aria-label="">🌐</button>
      </div>`;
    const titleEl=div.querySelector('.news-item-title');
    const bodyEl=div.querySelector('.news-item-body');
    titleEl.textContent=titleInfo.text;
    setBody(bodyEl,bodyInfo.text);
    if(hasTr){
      const btn=div.querySelector('.news-i18n-btn');
      attachI18nToggle(btn,(showOrig)=>{
        titleEl.textContent=showOrig?titleInfo.orig:titleInfo.localized||titleInfo.orig;
        setBody(bodyEl,showOrig?bodyInfo.orig:bodyInfo.localized||bodyInfo.orig);
      },{hasTr:true,orig:'',localized:''});
    }
    return div;
  }
  function showModal(item){
    const overlay=document.getElementById('newsModal');
    if(!overlay) return;
    const tagEl=document.getElementById('newsModalTag');
    const titleEl=document.getElementById('newsModalTitle');
    const bodyEl=document.getElementById('newsModalBody');
    const okBtn=document.getElementById('newsModalOk');
    const closeBtn=document.getElementById('newsModalClose');
    if(tagEl){tagEl.className='news-modal-tag '+item.tag;tagEl.textContent=tagLabel(item.tag);}
    const tInfo=pickI18n(item.title||'',item.title_i18n||{},item.lang||'');
    const bInfo=pickI18n(item.body||'',item.body_i18n||{},item.lang||'');
    if(titleEl) titleEl.textContent=tInfo.text;
    setBody(bodyEl,bInfo.text);
    if(okBtn) okBtn.textContent=tt('news_modal_ok','OK');
    overlay.hidden=false;
    document.body.style.overflow='hidden';
    function close(){
      overlay.hidden=true;
      document.body.style.overflow='';
      markSeen(item.id);
    }
    if(okBtn) okBtn.onclick=close;
    if(closeBtn) closeBtn.onclick=close;
    overlay.onclick=(e)=>{if(e.target===overlay) close();};
  }
  async function loadNews(){
    const card=document.getElementById('newsCard');
    const list=document.getElementById('newsList');
    const listMore=document.getElementById('newsListMore');
    const toggleMore=document.getElementById('newsToggleMore');
    const empty=document.getElementById('newsEmpty');
    if(!card||!list) return;
    let data;
    try{
      const r=await fetch('/api/community/news');
      if(!r.ok) return;
      data=await r.json();
    }catch(e){return;}
    const items=(data&&data.items)||[];
    if(!items.length){
      card.hidden=true;
      return;
    }
    card.hidden=false;
    list.innerHTML='';
    if(listMore) listMore.innerHTML='';
    if(empty) empty.hidden=true;
    // Show only the latest by default
    list.appendChild(buildItem(items[0]));
    // Hide rest behind expand button
    const rest=items.slice(1);
    if(rest.length&&listMore&&toggleMore){
      for(const it of rest) listMore.appendChild(buildItem(it));
      toggleMore.hidden=false;
      listMore.hidden=true;
      toggleMore.onclick=()=>{
        const open=!listMore.hidden;
        listMore.hidden=open;
        toggleMore.classList.toggle('open',!open);
        const lbl=toggleMore.querySelector('[data-t]');
        if(lbl){
          lbl.setAttribute('data-t',open?'news_show_more':'news_show_less');
          lbl.textContent=tt(open?'news_show_more':'news_show_less');
        }
      };
    }else if(toggleMore){
      toggleMore.hidden=true;
    }
    // One-time modal popup for items flagged as banner, never seen before
    const seen=loadSeen();
    const popup=items.find(it=>it.banner && !seen.includes(it.id));
    if(popup) showModal(popup);
  }
  function init(){
    loadNews();
    // Re-fetch + re-render when the UI language changes so headlines and
    // bodies pick up the freshly selected localized variants.
    window.addEventListener('abm:langchange',()=>{ loadNews(); });
  }
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',init);
  else init();
})();

/* ─── FEEDBACK ─── */
(function(){
  let currentRating=0;
  let lastItems=[];
  const MY_FB_KEY='abm_my_feedbacks';
  function tt(k,fb){
    const lang=document.documentElement.lang||'en';
    const dict=(typeof L!=='undefined')?L[lang]:null;
    return (dict&&dict[k])||fb||k;
  }
  function fmtDate(ts){try{const d=new Date(ts*1000);return d.toLocaleDateString()+' '+d.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});}catch(e){return '';}}
  function loadMyFeedbacks(){
    try{const raw=localStorage.getItem(MY_FB_KEY);if(!raw) return [];
      const arr=JSON.parse(raw);return Array.isArray(arr)?arr:[];
    }catch(e){return [];}
  }
  function saveMyFeedbacks(list){
    try{localStorage.setItem(MY_FB_KEY,JSON.stringify(list.slice(0,30)));}catch(e){}
  }
  function rememberMyFeedback(id,token){
    if(!id||!token) return;
    const list=loadMyFeedbacks().filter(e=>e&&e.id!==id);
    list.unshift({id,token,ts:Date.now()});
    saveMyFeedbacks(list);
  }
  function tokenForFeedback(id){
    const e=loadMyFeedbacks().find(x=>x&&x.id===id);
    return e?e.token:null;
  }
  function forgetMyFeedback(id){
    saveMyFeedbacks(loadMyFeedbacks().filter(e=>e&&e.id!==id));
  }
  function applyPlaceholders(node){
    node.querySelectorAll('[data-t-ph]').forEach(el=>{
      el.setAttribute('placeholder',tt(el.getAttribute('data-t-ph')));
    });
  }
  function renderStars(){
    const wrap=document.getElementById('fbStars');
    if(!wrap) return;
    wrap.innerHTML='';
    for(let i=1;i<=5;i++){
      const b=document.createElement('button');
      b.type='button';
      b.className='fbw-star';
      b.dataset.val=String(i);
      b.setAttribute('role','radio');
      b.setAttribute('aria-checked','false');
      b.setAttribute('aria-label',i+' / 5');
      b.textContent='★';
      b.addEventListener('click',()=>{
        currentRating=i;
        wrap.querySelectorAll('.fbw-star').forEach((s,idx)=>{
          const on=(idx<i);
          s.classList.toggle('active',on);
          s.setAttribute('aria-checked',on?'true':'false');
        });
      });
      wrap.appendChild(b);
    }
  }
  function renderHistogram(hist,total){
    const c=document.getElementById('fbHistogram');
    if(!c) return;
    c.innerHTML='';
    for(let r=5;r>=1;r--){
      const cnt=hist[r-1]||0;
      const pct=total?Math.round((cnt/total)*100):0;
      const row=document.createElement('div');
      row.className='fbw-hist-row';
      row.innerHTML=`<span>${r}★</span><div class="fbw-hist-bar"><div class="fbw-hist-fill" style="width:0"></div></div><span>${cnt}</span>`;
      c.appendChild(row);
      // animate next frame
      requestAnimationFrame(()=>requestAnimationFrame(()=>{
        row.querySelector('.fbw-hist-fill').style.width=pct+'%';
      }));
    }
  }
  function uiLang(){
    if(typeof cl!=='undefined'&&cl) return String(cl).slice(0,2).toLowerCase();
    return (document.documentElement.lang||'en').slice(0,2).toLowerCase();
  }
  function pickI18n(orig,i18n,srcLang){
    const ui=uiLang();
    const dict=(i18n&&typeof i18n==='object')?i18n:{};
    const localized=(dict[ui]||'').trim();
    const enFallback=(dict.en||'').trim();
    const src=(srcLang||'').toLowerCase();
    // Prefer UI-language translation; if missing, fall back to English;
    // only then fall back to the original source text.
    let display=localized;
    // Se lo slot della lingua UI ricopia l'originale di un'altra lingua non e'
    // una traduzione: vale di piu' l'inglese di un testo illeggibile.
    if(display && src && src!==ui && display===orig) display='';
    if(!display && ui!=='en') display=enFallback;
    if(!display) display=orig;
    const hasTr=!!display && display!==orig && (!src || src!==ui);
    return {text:display, hasTr, orig, localized:display};
  }
  function attachI18nToggle(btn,bodyEl,info){
    if(!info.hasTr){btn.hidden=true;return;}
    btn.hidden=false;
    let showOrig=false;
    const sync=()=>{
      const lbl=tt(showOrig?'comment_show_translation':'comment_show_original','');
      btn.title=lbl||(showOrig?'Show translation':'Show original');
      btn.setAttribute('aria-label',btn.title);
      btn.classList.toggle('active',showOrig);
    };
    sync();
    btn.addEventListener('click',(e)=>{
      e.stopPropagation();
      showOrig=!showOrig;
      bodyEl.textContent=showOrig?info.orig:info.localized;
      sync();
    });
  }
  async function deleteOwnFeedback(id){
    const token=tokenForFeedback(id);
    if(!token) return false;
    try{
      const r=await fetch('/api/community/feedback/'+encodeURIComponent(id),{
        method:'DELETE',
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify({token}),
      });
      if(r.ok){forgetMyFeedback(id);return true;}
      // 404/403: stale entry, drop the local token anyway
      if(r.status===404||r.status===403) forgetMyFeedback(id);
    }catch(e){}
    return false;
  }
  function renderRecent(items){
    const list=document.getElementById('fbRecent');
    if(!list) return;
    list.innerHTML='';
    const C_LANG=document.documentElement.lang||'it';
    function escHtml(s){return (s||'').replace(/[<>&"]/g,c=>({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;'}[c]));}
    const withComment=items.filter(it=>it.comment).slice(0,15);
    for(const it of withComment){
      const div=document.createElement('div');
      div.className='fbw-comment';
      const stars='★'.repeat(it.rating||0)+'☆'.repeat(5-(it.rating||0));
      const info=pickI18n(it.comment||'',it.comment_i18n||{},it.comment_lang||'');
      const owned=!!tokenForFeedback(it.id);
      div.innerHTML=`
        <div class="fbw-comment-head">
          <span class="fbw-comment-name"></span>
          <span class="fbw-comment-rating">${stars}</span>
        </div>
        <p class="fbw-comment-body"></p>
        <div class="fbw-comment-foot">
          <button type="button" class="fbw-i18n-btn" hidden aria-label="">🌐</button>
          <span class="fbw-comment-date">${fmtDate(it.created_at)}</span>
          ${owned?'<button type="button" class="fbw-del-btn" aria-label="">🗑</button>':''}
        </div>`;
      div.querySelector('.fbw-comment-name').textContent=it.name||tt('fb_anonymous','Anonymous');
      const body=div.querySelector('.fbw-comment-body');
      body.textContent=info.text;
      attachI18nToggle(div.querySelector('.fbw-i18n-btn'),body,info);
      // Admin reply
      if(it.admin_reply_at > 0){
        const replyDiv=document.createElement('div');
        replyDiv.className='fbw-admin-reply';
        const replyText=it.admin_reply_text||'';
        const replyI18n=it.admin_reply_i18n||{};
        const replyLang=it.admin_reply_lang||'it';
        const replyContent=replyI18n[C_LANG]||replyI18n['it']||replyText;
        replyDiv.innerHTML=`<div class="fbw-admin-reply-head"><span class="fbw-admin-badge">Admin</span><span class="fbw-comment-date">${fmtDate(it.admin_reply_at)}</span></div><p class="fbw-admin-reply-body">${escHtml(replyContent)}</p>`;
        div.appendChild(replyDiv);
      }
      const delBtn=div.querySelector('.fbw-del-btn');
      if(delBtn){
        const lbl=tt('comment_delete','Delete your comment');
        delBtn.title=lbl;delBtn.setAttribute('aria-label',lbl);
        delBtn.addEventListener('click',async(e)=>{
          e.stopPropagation();
          const msg=tt('comment_delete_confirm','Delete your comment? This cannot be undone.');
          if(!window.confirm(msg)) return;
          delBtn.disabled=true;
          const ok=await deleteOwnFeedback(it.id);
          if(ok){loadFeedback();}
          else{delBtn.disabled=false;showMsg(tt('comment_delete_failed','Could not delete the comment.'),'err');}
        });
      }
      list.appendChild(div);
    }
  }
  async function loadFeedback(){
    let data;
    try{
      const r=await fetch('/api/community/feedback');
      if(!r.ok) return;
      data=await r.json();
    }catch(e){return;}
    const avg=document.getElementById('fbAvg');
    const tot=document.getElementById('fbTotal');
    if(avg){
      const v=data.total?Math.max(0,Math.min(5,Number(data.avg)||0)):0;
      const fg=avg.querySelector('.fbw-rating-fg'), fin=avg.querySelector('.fbw-rating-in');
      if(fg&&fin){const p=v/5*100;fg.style.transform='translateX('+(p-100)+'%)';fin.style.transform='translateX('+(100-p)+'%)';}
      avg.setAttribute('aria-label',data.total?v.toFixed(1)+' / 5':'0 / 5');
      avg.setAttribute('content',data.total?v.toFixed(1):'0');
    }
    if(tot){
      tot.textContent=data.total?'· '+data.total+' '+tt('fb_total_reviews'):'';
      tot.setAttribute('content',data.total?String(data.total):'0');
    }
    renderHistogram(data.histogram||[0,0,0,0,0],data.total||0);
    lastItems=data.items||[];
    renderRecent(lastItems);
  }
  function showMsg(text,kind){
    const el=document.getElementById('fbMsg');
    if(!el) return;
    el.className='fbw-msg '+kind;
    el.textContent=text;
    el.hidden=false;
    if(kind==='ok') setTimeout(()=>{el.hidden=true;},4000);
  }
  async function submitFeedback(ev){
    ev.preventDefault();
    if(currentRating<1){
      showMsg(tt('fb_missing_rating'),'err');return;
    }
    const name=(document.getElementById('fbName')||{}).value||'';
    const comment=(document.getElementById('fbComment')||{}).value||'';
    const honeypot=(document.getElementById('fbHoneypot')||{}).value||'';
    const submitBtn=document.getElementById('fbSubmit');
    const originalBtnText=submitBtn?submitBtn.textContent:'';
    if(submitBtn){
      submitBtn.disabled=true;
      submitBtn.classList.add('btn-loading');
      submitBtn.textContent=tt('fb_sending','Sending...');
    }
    try{
      const r=await fetch('/api/community/feedback',{
        method:'POST',
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify({rating:currentRating,name,comment,website:honeypot}),
      });
      if(r.status===429){showMsg(tt('fb_rate_limit'),'err');return;}
      if(r.status===400){
        try{
          const errData=await r.json();
          if(errData && errData.error==='inappropriate_content'){
            showMsg(tt('fb_inappropriate'),'err');return;
          }
          if(errData && errData.error==='missing_rating'){
            showMsg(tt('fb_missing_rating'),'err');return;
          }
          if(errData && errData.error==='name_too_long'){
            showMsg(tt('fb_name_too_long'),'err');return;
          }
          if(errData && errData.error==='comment_too_long'){
            showMsg(tt('fb_comment_too_long'),'err');return;
          }
        }catch(e){}
        showMsg(tt('fb_invalid'),'err');return;
      }
      if(!r.ok){showMsg(tt('fb_invalid'),'err');return;}
      try{
        const data=await r.json();
        if(data&&data.id&&data.delete_token) rememberMyFeedback(data.id,data.delete_token);
      }catch(e){}
      showMsg(tt('fb_thanks'),'ok');
      const form=document.getElementById('fbForm');
      if(form) form.reset();
      currentRating=0;
      document.querySelectorAll('#fbStars .fbw-star').forEach(s=>{
        s.classList.remove('active');
        s.setAttribute('aria-checked','false');
      });
      loadFeedback();
    }catch(e){
      showMsg(tt('fb_invalid'),'err');
    }finally{
      if(submitBtn){
        submitBtn.disabled=false;
        submitBtn.classList.remove('btn-loading');
        submitBtn.textContent=originalBtnText;
      }
    }
  }
  function init(){
    const w=document.getElementById('fbWidget');
    if(!w) return;
    applyPlaceholders(w);
    renderStars();
    const toggle=document.getElementById('fbToggle');
    const panel=document.getElementById('fbPanel');
    if(toggle&&panel){
      toggle.addEventListener('click',()=>{
        const open=!panel.hidden;
        panel.hidden=open;
        toggle.setAttribute('aria-expanded',(!open).toString());
      });
    }
    const form=document.getElementById('fbForm');
    if(form) form.addEventListener('submit',submitFeedback);
    // Re-render the comment list when the user picks a different UI lang.
    window.addEventListener('abm:langchange',()=>{ renderRecent(lastItems); });
    loadFeedback();
  }
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',init);
  else init();
})();

// ─── Modal "Contatta supporto" (footer) ───────────────────────────────
(function(){
  const EMAIL_RE=/^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$/;
  const MSG_MIN=10;
  function el(id){return document.getElementById(id);}
  function showMsg(text,kind){
    const box=el('supMsgBox');
    if(!box)return;
    box.textContent=text;
    box.className='sup-msg '+kind;
    box.hidden=false;
  }
  function clearMsg(){const box=el('supMsgBox');if(box){box.hidden=true;box.textContent='';}}
  window.openSupportModal=function(){
    const m=el('supportModal');
    if(!m)return;
    clearMsg();
    m.classList.add('open');
  };
  window.closeSupportModal=function(){
    const m=el('supportModal');
    if(m)m.classList.remove('open');
  };
  async function submitSupport(ev){
    ev.preventDefault();
    const email=((el('supEmail')||{}).value||'').trim();
    const plan=((el('supPlan')||{}).value||'').trim();
    const book=((el('supBook')||{}).value||'').trim();
    const link=((el('supLink')||{}).value||'').trim();
    const message=((el('supMsg')||{}).value||'').trim();
    const honeypot=((el('supHoneypot')||{}).value||'');
    if(!EMAIL_RE.test(email)){showMsg(t('sup_err_email'),'err');return;}
    if(plan!=='free'&&plan!=='premium'){showMsg(t('sup_err_plan'),'err');return;}
    if(!book){showMsg(t('sup_err_book'),'err');return;}
    if(message.length<MSG_MIN){showMsg(t('sup_err_msg'),'err');return;}
    const btn=el('supSubmit');
    const label=btn?btn.textContent:'';
    if(btn){btn.disabled=true;btn.classList.add('btn-loading');btn.textContent=t('sup_sending');}
    clearMsg();
    try{
      const r=await fetch('/api/support/contact',{
        method:'POST',
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify({email:email,plan:plan,book_title:book,
                             download_link:link,message:message,
                             lang:(typeof cl!=='undefined'?cl:'en'),website:honeypot}),
      });
      if(r.status===429){showMsg(t('sup_err_rate'),'err');return;}
      if(!r.ok){
        let code='';
        try{const d=await r.json();code=(d&&d.error)||'';}catch(e){}
        if(code==='invalid_email'){showMsg(t('sup_err_email'),'err');return;}
        if(code==='invalid_plan'){showMsg(t('sup_err_plan'),'err');return;}
        if(code==='missing_title'){showMsg(t('sup_err_book'),'err');return;}
        if(code==='missing_message'){showMsg(t('sup_err_msg'),'err');return;}
        showMsg(t('sup_err_send'),'err');return;
      }
      showMsg(t('sup_ok'),'ok');
      const form=el('supportForm');
      if(form)form.reset();
    }catch(e){
      showMsg(t('sup_err_network'),'err');
    }finally{
      if(btn){btn.disabled=false;btn.classList.remove('btn-loading');btn.textContent=label;}
    }
  }
  function init(){
    const modal=el('supportModal');
    if(!modal)return;
    const btn=el('supportBtn');
    if(btn)btn.addEventListener('click',function(e){e.preventDefault();openSupportModal();});
    const close=el('supportClose');
    if(close)close.addEventListener('click',closeSupportModal);
    modal.addEventListener('click',function(e){if(e.target===modal)closeSupportModal();});
    const form=el('supportForm');
    if(form)form.addEventListener('submit',submitSupport);
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init);
  else init();
})();

