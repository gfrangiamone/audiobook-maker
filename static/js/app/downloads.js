function _fmtBytes(n){
  if(!n||n<1024)return (n||0)+' B';
  if(n<1048576)return (n/1024).toFixed(0)+' KB';
  return (n/1048576).toFixed(1)+' MB';
}
function _setBtnLoading(btn,labelHtml){
  if(!btn)return;
  btn.disabled=true;
  btn.classList.add('btn-loading');
  btn.innerHTML='<span>'+labelHtml+'</span>';
}
function _clearBtnLoading(btn,html){
  if(!btn)return;
  btn.classList.remove('btn-loading');
  btn.disabled=false;
  if(html!==undefined)btn.innerHTML=html;
}
// Top-of-page transient toast for download start (matches /dl/<token> page UX).
let _dlToastEl=null,_dlToastTimer=null;
function _showDlToast(msg){
  if(!_dlToastEl){
    _dlToastEl=document.createElement('div');
    _dlToastEl.className='dl-toast';
    document.body.appendChild(_dlToastEl);
  }
  _dlToastEl.innerHTML='<span class="spin"></span>'+msg;
  requestAnimationFrame(()=>_dlToastEl.classList.add('show'));
  clearTimeout(_dlToastTimer);
  _dlToastTimer=setTimeout(()=>{if(_dlToastEl)_dlToastEl.classList.remove('show')},6500);
}
async function _streamToBlob(response,onProgress){
  const cl=parseInt(response.headers.get('Content-Length')||'0',10);
  if(!response.body||!response.body.getReader){
    return await response.blob();
  }
  const reader=response.body.getReader();
  const chunks=[];
  let received=0;
  while(true){
    const{done,value}=await reader.read();
    if(done)break;
    chunks.push(value);
    received+=value.length;
    if(onProgress){
      try{onProgress(received,cl)}catch(_e){}
    }
  }
  const type=response.headers.get('Content-Type')||'application/octet-stream';
  return new Blob(chunks,{type});
}

// --- Cold storage: il 302 che fetch non puo' seguire ---------------------
// Dopo la finestra calda il file locale viene evacuato su cold storage e
// l'endpoint risponde 302 verso un presigned URL cross-origin. `fetch`
// seguirebbe il redirect, ma la risposta dello storage non porta
// Access-Control-Allow-Origin: il browser la scarta e solleva
// "TypeError: Failed to fetch" -- l'errore che compariva sul bottone mentre
// il link via email, che e' una navigazione e quindi non soggetto al CORS,
// scaricava lo stesso identico file senza problemi.
// Con redirect:'manual' il redirect arriva come risposta opaca (type
// 'opaqueredirect'): la Location non e' leggibile, ma non serve -- basta
// rinavigare sullo stesso endpoint e lasciare che sia il browser a seguirlo.
// Ripetere la richiesta e' gratis: questi endpoint chiamano
// _send_file_throttled con bypass_throttle=True, quindi il secondo colpo non
// consuma un download ne' fa scattare il cooldown.
function _coldRedirect(r){
  return !!r && r.type==='opaqueredirect';
}
// Navigazione, non fetch. Il presigned URL porta Content-Disposition
// attachment (storage_backend.presigned_get_url), quindi il browser scarica
// senza lasciare la pagina. Niente barra di avanzamento: la consegna esce
// dal controllo del JS, ed e' il prezzo per non bufferizzare in memoria
// mezzo giga di M4B.
function _coldNavigate(url){
  window.location.assign(url);
}
function _dlSuccessLabel(type){
  if(type === 'm4b') return t('btn_dl_m4b');
  if(type === 'abm') return t('btn_dl_abm');
  if(type === 'mp3') return t('btn_dl_mp3');
  if(type === 'm4bkit') return t('btn_dl_m4b_kit');
  return t('btn_dl');
}

async function downloadFile(type){
  if(!jobId)return;
  // Bottone su cui mostrare spinner/disable durante il download. In modalita'
  // M4B/MP3/ZIP/kit il bottone primario VISIBILE e' btnD (btnM resta sempre
  // display:none, vedi panel 5). Mappare 'm4b' a btnM applicava lo spinner a
  // un bottone nascosto, lasciando btnD cliccabile (doppio download) e senza
  // feedback. Solo 'abm' usa il bottone supplementare btnA.
  const btnId = (type === 'abm') ? 'btnA' : 'btnD';

  const btn=document.getElementById(btnId);
  const originalHtml = btn.innerHTML;
  _setBtnLoading(btn,t('dl_preparing')||'Preparing…');
  _showDlToast(t('dl_hint')||'The download will start shortly. Large files may take a few seconds.');
  const maxDlRetries=3;
  for(let attempt=1;attempt<=maxDlRetries;attempt++){
    try{
      navigator.sendBeacon('/api/heartbeat/'+jobId);
      const dlUrl='/api/download/'+jobId + (type ? '?type='+type : '');
      const r=await fetch(dlUrl,{redirect:'manual'});
      if(_coldRedirect(r)){
        _coldNavigate(dlUrl);
        _clearBtnLoading(btn,'✅ <span>'+_dlSuccessLabel(type)+'</span>');
        return;
      }
      if(r.status===404){
        if(attempt<maxDlRetries){await new Promise(ok=>setTimeout(ok,1500));continue}
        showPErr(t('dl_expired')||'File non più disponibile. Riconverti il libro.');
        _clearBtnLoading(btn,originalHtml);
        return;
      }
      if(r.status===429){
        const txt=await r.text();
        const m=txt.match(/Wait (\d+) seconds/);
        const sec=m?m[1]:'60';
        showPErr(t('dl_cooldown').replace('%s', sec));
        _clearBtnLoading(btn,originalHtml);
        return;
      }
      if(r.status===410){
        showPErr(t('dl_deleted')||'File removed after too many downloads. Please reconvert the book.');
        _clearBtnLoading(btn,originalHtml);
        return;
      }
      if(!r.ok){
        const txt=await r.text();
        showPErr(txt||'Download failed');
        _clearBtnLoading(btn,originalHtml);
        return;
      }
      const isLastDl=(r.headers.get('X-Download-Last')==='1');
      // Se il server ha fatto fallback (es. M4B non disponibile → MP3), il client
      // deve trattare la risposta come del tipo effettivamente servito, non come
      // quello richiesto: altrimenti il safety net qui sotto aggiungerebbe una
      // seconda estensione (es. "X.mp3.m4b") al filename già corretto.
      const fallbackKind=(r.headers.get('X-Fallback')||'').toLowerCase();
      const effectiveType=fallbackKind || type;
      const dlLabel=t('dl_downloading')||'Downloading…';
      const blob=await _streamToBlob(r,(rx,total)=>{
        if(total>0){
          const pct=Math.min(100,Math.floor(rx*100/total));
          btn.innerHTML='<span>'+dlLabel+' '+pct+'%</span>';
        }else{
          btn.innerHTML='<span>'+dlLabel+' '+_fmtBytes(rx)+'</span>';
        }
      });
      const cd=r.headers.get('Content-Disposition')||'';
      // Parse Content-Disposition robustly: RFC 5987 filename*=, quoted filename="...", or bare filename=foo.
      // The previous regex stopped at apostrophes, truncating titles like "L'isola" and losing the extension.
      let fname='';
      let mm=cd.match(/filename\*\s*=\s*[^']+''([^;\n]+)/i);
      if(mm){try{fname=decodeURIComponent(mm[1].trim())}catch(e){fname=''}}
      if(!fname){mm=cd.match(/filename\s*=\s*"([^"]+)"/i);if(mm)fname=mm[1]}
      if(!fname){mm=cd.match(/filename\s*=\s*([^;\n]+)/i);if(mm)fname=mm[1].trim()}
      let defName = 'audiobook.zip';
      if(effectiveType === 'm4b') defName = 'audiobook.m4b';
      if(effectiveType === 'abm') defName = 'project.abm';
      if(effectiveType === 'mp3') defName = 'audiobook.mp3';
      if(effectiveType === 'm4bkit') defName = 'audiobook.zip';
      if(!fname) fname=defName;
      // Safety net: enforce the expected extension if the parsed filename is missing it.
      const extByType={zip:'.zip',m4b:'.m4b',mp3:'.mp3',abm:'.abm',m4bkit:'.zip'};
      const expectedExt=extByType[effectiveType];
      if(expectedExt && !fname.toLowerCase().endsWith(expectedExt)) fname += expectedExt;

      const a=document.createElement('a');
      a.href=URL.createObjectURL(blob);
      a.download=fname;
      document.body.appendChild(a);a.click();
      setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove()},1000);
      
      _clearBtnLoading(btn,'✅ <span>'+_dlSuccessLabel(type)+'</span>');
      if(isLastDl)showDlLastWarning();
      return;
    }catch(e){
      if(attempt<maxDlRetries){await new Promise(ok=>setTimeout(ok,1500));continue}
      showPErr('Download error: '+e.message);
      _clearBtnLoading(btn,originalHtml);
    }
  }
}

async function downloadPodcast(){
  if(!jobId)return;
  const baseUrl=prompt(t('podcast_url_prompt'),'https://example.com/podcast');
  if(!baseUrl)return;
  const btn=document.getElementById('btnP');
  const restoreHtml='🎙️ <span data-t="btn_dl_podcast">'+t('btn_dl_podcast')+'</span>';
  _setBtnLoading(btn,t('dl_preparing')||'Preparing…');
  _showDlToast(t('dl_hint')||'The download will start shortly. Large files may take a few seconds.');
  try{
    navigator.sendBeacon('/api/heartbeat/'+jobId);
    const pUrl='/api/download_podcast/'+jobId+'?base_url='+encodeURIComponent(baseUrl);
    const r=await fetch(pUrl,{redirect:'manual'});
    if(_coldRedirect(r)){
      _coldNavigate(pUrl);
      _clearBtnLoading(btn,'✅ <span data-t="btn_dl_podcast">'+t('btn_dl_podcast')+'</span>');
      return;
    }
    if(r.status===429){
      const txt=await r.text();
      const m=txt.match(/Wait (\d+) seconds/);
      const sec=m?m[1]:'60';
      showPErr(t('dl_cooldown').replace('%s', sec));
      _clearBtnLoading(btn,restoreHtml);
      return;
    }
    if(r.status===410){
      showPErr(t('dl_deleted')||'File removed after too many downloads. Please reconvert the book.');
      _clearBtnLoading(btn,restoreHtml);
      return;
    }
    if(!r.ok){
      const txt=await r.text();
      showPErr(txt||'Download failed');
      _clearBtnLoading(btn,restoreHtml);
      return;
    }
    const isLastDl=(r.headers.get('X-Download-Last')==='1');
    const dlLabel=t('dl_downloading')||'Downloading…';
    const blob=await _streamToBlob(r,(rx,total)=>{
      if(total>0){
        const pct=Math.min(100,Math.floor(rx*100/total));
        btn.innerHTML='<span>'+dlLabel+' '+pct+'%</span>';
      }else{
        btn.innerHTML='<span>'+dlLabel+' '+_fmtBytes(rx)+'</span>';
      }
    });
    const cd=r.headers.get('Content-Disposition')||'';
    const m=cd.match(/filename[^;=\n]*=['"]?([^'";\n]*)/);
    const fname=m?m[1]:'podcast.zip';
    const a=document.createElement('a');
    a.href=URL.createObjectURL(blob);
    a.download=fname;
    document.body.appendChild(a);a.click();
    setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove()},1000);
    _clearBtnLoading(btn,'✅ <span data-t="btn_dl_podcast">'+t('btn_dl_podcast')+'</span>');
    if(isLastDl)showDlLastWarning();
  }catch(e){
    showPErr('Download error: '+e.message);
    _clearBtnLoading(btn,restoreHtml);
  }
}

async function downloadPodcastZip(){
  if(!jobId)return;
  const btn=document.getElementById('btnP');
  const restoreHtml='🎙️ <span data-t="btn_dl_podcast">'+t('btn_dl_podcast')+'</span>';
  _setBtnLoading(btn,t('dl_preparing')||'Preparing…');
  _showDlToast(t('dl_hint')||'The download will start shortly. Large files may take a few seconds.');
  try{
    navigator.sendBeacon('/api/heartbeat/'+jobId);
    const pUrl='/api/download_podcast/'+jobId+(podcastBaseUrl?'?base_url='+encodeURIComponent(podcastBaseUrl):'');
    const r=await fetch(pUrl,{redirect:'manual'});
    if(_coldRedirect(r)){_coldNavigate(pUrl);_clearBtnLoading(btn,'✅ <span data-t="btn_dl_podcast">'+t('btn_dl_podcast')+'</span>');return}
    if(r.status===429){const txt=await r.text();const m=txt.match(/Wait (\d+) seconds/);const sec=m?m[1]:'60';showPErr(t('dl_cooldown').replace('%s', sec));_clearBtnLoading(btn,restoreHtml);return}
    if(r.status===410){showPErr(t('dl_deleted')||'File removed after too many downloads. Please reconvert the book.');_clearBtnLoading(btn,restoreHtml);return}
    if(!r.ok){const tx=await r.text();showPErr(tx||'Download failed');_clearBtnLoading(btn,restoreHtml);return}
    const isLastDl=(r.headers.get('X-Download-Last')==='1');
    const dlLabel=t('dl_downloading')||'Downloading…';
    const blob=await _streamToBlob(r,(rx,total)=>{
      if(total>0){
        const pct=Math.min(100,Math.floor(rx*100/total));
        btn.innerHTML='<span>'+dlLabel+' '+pct+'%</span>';
      }else{
        btn.innerHTML='<span>'+dlLabel+' '+_fmtBytes(rx)+'</span>';
      }
    });
    const cd=r.headers.get('Content-Disposition')||'';
    const m=cd.match(/filename[^;=\n]*=['\"]?([^'\";\n]*)/);
    const fname=m?m[1]:'podcast.zip';
    const a=document.createElement('a');
    a.href=URL.createObjectURL(blob);a.download=fname;
    document.body.appendChild(a);a.click();
    setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove()},1000);
    _clearBtnLoading(btn,'✅ <span data-t="btn_dl_podcast">'+t('btn_dl_podcast')+'</span>');
    if(isLastDl)showDlLastWarning();
  }catch(e){
    showPErr('Download error: '+e.message);
    _clearBtnLoading(btn,restoreHtml);
  }
}

