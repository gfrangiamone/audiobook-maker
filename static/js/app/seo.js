// Metadati della pagina al cambio lingua: title, description, Open Graph,
// canonical, hreflang e JSON-LD. I testi arrivano con quelli della lingua
// (`L[lang].seo`, da content/seo/meta.json); le lingue da `ABM_LANGS`
// (registro i18n.LANG_INFO), entrambi scritti dal server.
function applySEO(lang){
const s=(L[lang]||L.en).seo;
let _canEl=document.querySelector('link[rel="canonical"]');
let baseUrl="https://audiobook-maker.com";
if(_canEl){let m=_canEl.href.match(/^(https?:\/\/[^/]+)\//);if(m)baseUrl=m[1];}
// La radice / e' una pagina a se' (lingua da Accept-Language, x-default):
// il suo canonical resta /, non /{lang}/, o punterebbe a un'altra pagina.
// L'inglese sta sulla radice (page_brand.home_url): /en/ e' la stessa pagina
// di / e Google la scartava come doppione (Search Console, 18/11/2026).
const homeUrl=function(l){return l==="en"?baseUrl+"/":baseUrl+"/"+l+"/"};
const pageUrl=location.pathname==="/"?baseUrl+"/":homeUrl(lang);
document.title=s.title;
let m=document.querySelector('meta[name="description"]');
if(!m){m=document.createElement("meta");m.name="description";document.head.appendChild(m)}
m.content=s.desc;
let k=document.querySelector('meta[name="keywords"]');
if(!k){k=document.createElement("meta");k.name="keywords";document.head.appendChild(k)}
k.content=s.kw;
// Open Graph
let og_title=document.querySelector('meta[property="og:title"]');
if(!og_title){og_title=document.createElement("meta");og_title.setAttribute("property","og:title");document.head.appendChild(og_title)}
og_title.content=s.title;
let og_desc=document.querySelector('meta[property="og:description"]');
if(!og_desc){og_desc=document.createElement("meta");og_desc.setAttribute("property","og:description");document.head.appendChild(og_desc)}
og_desc.content=s.desc;
let og_type=document.querySelector('meta[property="og:type"]');
if(!og_type){og_type=document.createElement("meta");og_type.setAttribute("property","og:type");document.head.appendChild(og_type)}
og_type.content="website";
let og_url=document.querySelector('meta[property="og:url"]');
if(!og_url){og_url=document.createElement("meta");og_url.setAttribute("property","og:url");document.head.appendChild(og_url)}
og_url.content=pageUrl;
let og_img=document.querySelector('meta[property="og:image"]');
if(!og_img){og_img=document.createElement("meta");og_img.setAttribute("property","og:image");document.head.appendChild(og_img);og_img.content=baseUrl + "/og-image.png"}
let tw_img=document.querySelector('meta[name="twitter:image"]');
if(!tw_img){tw_img=document.createElement("meta");tw_img.setAttribute("name","twitter:image");document.head.appendChild(tw_img);tw_img.content=baseUrl + "/og-image.png"}
let tw_img_alt=document.querySelector('meta[name="twitter:image:alt"]');
if(!tw_img_alt){tw_img_alt=document.createElement("meta");tw_img_alt.setAttribute("name","twitter:image:alt");document.head.appendChild(tw_img_alt)}
tw_img_alt.content=s.title;
// Canonical
let can=document.querySelector('link[rel="canonical"]');
if(!can){can=document.createElement("link");can.rel="canonical";document.head.appendChild(can)}
can.href=pageUrl;
// Hreflang tags
ABM_LANGS.forEach(function(i){
const l=i.code;
let hl=document.querySelector('link[hreflang="'+i.hreflang+'"]');
if(!hl){hl=document.createElement("link");hl.rel="alternate";hl.hreflang=i.hreflang;document.head.appendChild(hl)}
hl.href=homeUrl(l);
});
let hlx=document.querySelector('link[hreflang="x-default"]');
if(!hlx){hlx=document.createElement("link");hlx.rel="alternate";hlx.hreflang="x-default";document.head.appendChild(hlx)}
hlx.href=baseUrl+"/";
// HTML lang attribute
document.documentElement.lang=(ABM_LANGS.find(function(i){return i.code===lang})||{hreflang:"en"}).hreflang;
// Structured Data (JSON-LD) — update SoftwareApplication in <head>
let sc=document.getElementById('jsonLd');
if(sc){sc.textContent=JSON.stringify({
"@context":"https://schema.org",
"@type":"SoftwareApplication",
"name":s.ld_name,
"alternateName": "Audiobook Maker Online",
"url":pageUrl,
"description":s.desc,
"applicationCategory":"MultimediaApplication",
"applicationSubCategory":"Text-to-Speech Converter",
"operatingSystem":"Any (Web Browser)",
"offers":{"@type":"Offer","price":"0","priceCurrency":"USD"},
"inLanguage":ABM_LANGS.map(function(i){return i.hreflang}),
"featureList":s.features,
"isAccessibleForFree":true,
"author":{"@type":"Person","name":"Giuseppe Frangiamone","url":"https://github.com/gfrangiamone"},
"license":"https://www.gnu.org/licenses/agpl-3.0.html",
"sameAs":["https://github.com/gfrangiamone/audiobook-maker","https://alternativeto.net/software/audiobook-maker/"]
})}
}
