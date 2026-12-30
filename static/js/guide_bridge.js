// Barra di ritorno delle guide col ponte verso il convertitore
// (guide_content._BRIDGE_GUIDES). I siti di ebook si aprono in una nuova
// scheda: chi ne apre uno e poi torna sulla guida trova l'invito a trasformare
// in audiolibro il libro appena scaricato. Una volta per sessione.
(function(){
  var bar=document.getElementById('bridgeBar');
  if(!bar)return;
  var KEY='abm_bridge_bar';
  var away=false;
  function shown(){try{return sessionStorage.getItem(KEY)==='1';}catch(e){return false;}}
  function remember(){try{sessionStorage.setItem(KEY,'1');}catch(e){}}
  function outbound(e){
    var a=e.target.closest&&e.target.closest('a[href]');
    if(a&&a.host&&a.host!==location.host)away=true;
  }
  document.addEventListener('click',outbound);
  document.addEventListener('auxclick',outbound);
  document.addEventListener('visibilitychange',function(){
    if(document.visibilityState!=='visible'||!away||shown())return;
    bar.hidden=false;
    remember();
  });
  bar.querySelector('.bridge-close').addEventListener('click',function(){bar.hidden=true;});
})();
