# account_page.py
"""Pagine server-side dell'account: conferma magic link, errori, account
cancellato e lo storico con la testata del piano. Dipende da foglie e da
`accounts` (solo `format_bytes` e i nomi dei piani): i testi arrivano gia'
scelti per lingua (dict `t`), l'escaping e' fatto qui.
"""
import html
import time
from client_identity import mask_email as _ci_mask_email

import accounts
import page_brand

_CSS = page_brand.BASE_CSS + (
    "body{max-width:760px}"
    "h1{font-size:1.5em;margin:0 0 .3em}"
    "button.small{padding:.3em .8em;font-size:.85em;white-space:nowrap}"
    ".signed{display:flex;align-items:center;justify-content:space-between;gap:1em;flex-wrap:wrap}"
    ".signed p{margin:0}"
    ".planhead{margin:1.2em 0 0;padding:.8em 1em;border:1px solid var(--brd);border-radius:12px;"
    "background:var(--srf)}"
    ".planhead .row{display:flex;align-items:center;justify-content:space-between;gap:1em;flex-wrap:wrap}"
    ".planhead p{margin:0}.planhead .meta{margin-top:.3em}"
    ".quota{height:6px;border-radius:3px;background:var(--srf2);margin:.7em 0 .3em;overflow:hidden}"
    ".quota i{display:block;height:100%;background:var(--ac)}"
    ".quota.near i{background:var(--err)}"
    ".planhead .subv{margin-top:.6em;font-size:.9em;color:var(--ac)}"
    "dialog .subscope{font-weight:600}"
    ".subvoucher{margin-top:.7em;padding:.7em .9em;border:1px solid var(--ac);border-radius:10px;"
    "background:var(--acs)}"
    ".subvoucher .vcode{margin-top:.4em;display:flex;align-items:center;gap:.6em;flex-wrap:wrap}"
    ".subvoucher .vcode code{font-size:1.05em;font-weight:700;letter-spacing:.05em;color:var(--ac);"
    "background:var(--srf);user-select:all}"
    ".subvoucher .subscope{margin-top:.3em;font-size:.85em;color:var(--txd)}"
    ".planhead .warn{margin-top:.5em;font-size:.9em;color:var(--err)}"
    # caselle dei piani: sempre su una riga sola, anche su smartphone
    ".subplans{display:flex;gap:.4em;margin:.6em 0}"
    ".subplan{flex:1 1 0;min-width:0;padding:.6em .3em;border:1px solid var(--brd);border-radius:10px;"
    "text-align:center}.subplan.cur{border-color:var(--ac)}"
    ".subplan strong{white-space:nowrap;font-size:min(1em,4vw)}.subplan .meta{font-size:.85em}"
    ".subplan button{width:100%;margin-top:.4em;padding:.45em .1em;font-size:.95em}"
    ".subplan .badge.done{padding:0;background:none;font-size:.7em}"
    "dialog label{display:flex;gap:.5em;align-items:flex-start;font-size:.92em}"
    ".cnt{display:inline-block;min-width:1.4em;text-align:center;font-size:.85em;border-radius:1em;"
    "padding:0 .4em;background:var(--btn-bg);color:var(--btn-tx);margin-left:.3em}"
    "button.primary .cnt{background:var(--btn-tx);color:var(--btn-bg)}"
    ".tabs{display:flex;gap:.3em;border-bottom:1px solid var(--brd);margin:1.4em 0 0}"
    ".tabs button{border:1px solid transparent;border-bottom:none;border-radius:8px 8px 0 0;"
    "background:transparent;color:var(--txd);margin-bottom:-1px;font-weight:500}"
    ".tabs button:hover{background:var(--srf2);border-color:transparent}"
    ".tabs button[aria-selected=true]{background:var(--srf);border-color:var(--brd);color:var(--tx);font-weight:600}"
    ".panel{padding-top:.4em}"
    "table{width:100%;border-collapse:collapse;margin-top:1em;font-size:.95em}"
    "th,td{text-align:left;padding:.5em .4em;border-top:1px solid var(--brd);vertical-align:top}"
    "th{color:var(--txd);font-weight:600;border-top:none}"
    ".bk b{display:block;font-weight:600}"
    ".bk .meta{display:block;font-size:.8em;color:var(--txm);word-break:break-all}"
    ".plan .meta{display:block;font-size:.8em;color:var(--txm);margin-top:.2em}"
    ".plan .opt{display:block;margin-bottom:.2em}"
    ".badge{font-size:.8em;border-radius:1em;padding:.1em .6em;background:var(--srf2);color:var(--txd);white-space:nowrap}"
    ".badge.premium{background:var(--acs,var(--srf2));color:var(--ac)}"
    ".badge.done{background:var(--oks);color:var(--ok)}.badge.error,.badge.cancelled{background:var(--errs);color:var(--err)}"
    ".badge.running{background:var(--infos);color:var(--info)}.badge.expired{background:var(--srf2);color:var(--txm)}"
    ".prog{display:block;height:4px;border-radius:2px;background:var(--srf2);margin-top:.4em;overflow:hidden;max-width:8em}"
    ".prog i{display:block;height:100%;width:0;background:var(--ac);transition:width .6s}"
    ".dl a{margin-right:.6em;white-space:nowrap;color:var(--ac)}"
    "td.act{text-align:right;width:1%}"
    "button.del{padding:.25em;line-height:0;background:transparent;border:1px solid transparent;"
    "color:var(--txm);border-radius:6px}button.del:hover{color:var(--err);border-color:var(--brd)}"
    "button.del svg{width:16px;height:16px}"
    ".voices{list-style:none;padding:0}.voices li{display:flex;align-items:center;gap:.8em;flex-wrap:wrap;"
    "border-top:1px solid var(--brd);padding:.8em 0}.voices li b{flex:1 1 10em}.voices form{margin:0}"
    "dialog{border:1px solid var(--brd);border-radius:12px;padding:1.2em 1.4em;max-width:min(92vw,680px);"
    "background:var(--srf);color:var(--tx)}dialog::backdrop{background:rgba(0,0,0,.45)}"
    "dialog h2{margin:0 0 .4em;font-size:1.2em}dialog p{margin:.3em 0}"
    "dialog table{margin-top:.6em}code{font-size:.85em;background:var(--srf2);padding:.1em .3em;border-radius:4px}"
    "@media(max-width:600px){table,thead,tbody,tr,td,th{display:block}thead{display:none}"
    "td{border-top:none;padding:.15em 0}tr{border-top:1px solid var(--brd);padding:.6em 0}}"
)


def _e(s):
    return html.escape(str(s if s is not None else ""))


def mask_email(email):
    """`a@b.it` -> `a***@b.it`. Input vuoto o senza `@` -> stringa vuota."""
    return _ci_mask_email(email, strip=False, invalid="")


def page_html(t, lang, title, body_html, h1=True, tools_html=""):
    """Scheletro HTML completo. `body_html` e' gia' escapato dal chiamante.
    Con `h1=False` il titolo resta solo nel <title>: il corpo lo mette dove
    vuole. `tools_html` va a destra del marchio, allineato al logo."""
    brand = _e(t.get("brand", "Audiobook Maker"))
    heading = f"<h1>{_e(title)}</h1>" if h1 else ""
    return (
        f"<!doctype html><html lang=\"{_e(lang)}\"><head><meta charset=\"utf-8\">"
        f"<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<meta name=\"robots\" content=\"noindex,nofollow\">"
        f"<title>{brand} - {_e(title)}</title>{page_brand.THEME_SCRIPT}<style>{_CSS}</style></head>"
        f"<body>{page_brand.brand_bar(page_brand.LOGO_SVG, brand, tools_html=tools_html)}"
        f"{heading}{body_html}</body></html>"
    )


def render_confirm(t, *, lang, purpose, action_url, masked_email="", csrf=""):
    """Pagina GET /auth/<token>: un form POST, cosi' il GET non consuma mai.

    `csrf` e' il gemello del cookie posato dalla stessa risposta GET
    (double-submit): il POST che consuma il link vale solo se arriva dal
    browser che la pagina l'ha davvero aperta."""
    key = "confirm_delete" if purpose == "delete" else "confirm_login"
    cls = "danger" if purpose == "delete" else "primary"
    who = f"<p class=\"who\"><strong>{_e(masked_email)}</strong></p>" if masked_email else ""
    hidden = f"<input type=\"hidden\" name=\"csrf\" value=\"{_e(csrf)}\">" if csrf else ""
    body = (
        f"<p>{_e(t[key + '_p'])}</p>"
        f"{who}"
        f"<form method=\"post\" action=\"{_e(action_url)}\" class=\"actions\">"
        f"{hidden}"
        f"<button type=\"submit\" class=\"{cls}\">{_e(t[key + '_btn'])}</button></form>"
    )
    return page_html(t, lang, t[key + "_title"], body)


def render_error(t, *, lang, status_key):
    key = status_key if status_key in ("expired", "locked", "none", "wrong") else "none"
    body = (f"<p>{_e(t['err_' + key + '_p'])}</p>"
            f"<p class=\"actions\"><a class=\"btn\" href=\"/\">{_e(t['home'])}</a></p>")
    return page_html(t, lang, t["err_" + key + "_title"], body)


def render_deleted(t, *, lang):
    body = (f"<p>{_e(t['deleted_p'])}</p>"
            f"<p class=\"actions\"><a class=\"btn\" href=\"/\">{_e(t['home'])}</a></p>")
    return page_html(t, lang, t["deleted_title"], body)


def _fmt_date(epoch):
    import datetime as _dt
    try:
        return _dt.datetime.fromtimestamp(int(epoch)).strftime("%Y-%m-%d %H:%M")
    except Exception:  # noqa: BLE001
        return ""


# Chiave modello -> chiave i18n dell'etichetta mostrata. Le chiavi grezze
# ('flash31', 'voxcpm', ...) non si mostrano mai: sono identificatori interni.
# Le etichette sono le stesse del selettore voci della SPA (`_modelLabel`):
# chi rilegge lo storico deve ritrovare il nome che ha scelto.
_MODEL_LABEL_KEYS = {
    "flash31": "model_flash31",
    "flash38": "model_flash38",
    "simba-3.2": "model_simba",   # job storici, prima di Simba 3.5
    "simba-3.5": "model_simba35",
    "voxcpm": "model_voxcpm",
    "pocket": "model_pocket",
    "s3pro": "model_s3pro",
}


_AUDIO_FORMATS = ("m4b", "mp3")


def is_optimize_with_audio(r):
    """Riga di storico di un'ottimizzazione che genera anche l'audiolibro
    (wizard combinato): /api/optimize registra `output_format` solo con
    l'auto-generazione, quindi m4b/mp3 sulla riga = c'e' un audiolibro."""
    return ((r.get("kind") or "") == "optimize"
            and (r.get("output_format") or "").strip().lower() in _AUDIO_FORMATS)


def _plan_cell(t, r, kind):
    """Contenuto della colonna Piano: badge Gratis/PREMIUM (con il modello
    sotto, quando lo conosciamo) per gli audiolibri, etichetta del tipo per
    ottimizzazione e traduzione, che di voci non ne usano. Ottimizzazione con
    audiolibro: "Ottimizzazione testo +" sopra il piano della generazione.

    Storico piu' vecchio delle colonne engine/model (righe adottate da
    `_payments.json`): il piano non e' ricostruibile, ma un job pagato era per
    forza PREMIUM — quello si puo' dire; il resto resta un trattino."""
    if kind == "optimize" and is_optimize_with_audio(r):
        prefix = t.get("kind_optimize_plus") or (t.get("kind_optimize", kind) + " +")
        return f"<span class=\"opt\">{_e(prefix)}</span>{_plan_cell(t, r, 'generate')}"
    if kind != "generate":
        return _e(t.get("kind_" + kind, kind))
    engine = (r.get("engine") or "").strip()
    if not engine and float(r.get("paid_eur") or 0) > 0:
        engine = "premium"
    if engine == "standard":
        return f"<span class=\"badge\">{_e(t['plan_free'])}</span>"
    if engine != "premium":
        return "<span class=\"meta\">&mdash;</span>"
    out = f"<span class=\"badge premium\">{_e(t['plan_premium'])}</span>"
    key = _MODEL_LABEL_KEYS.get((r.get("model") or "").strip())
    if key and t.get(key):
        out += f"<span class=\"meta\">{_e(t[key])}</span>"
    return out


def _expiry_label(t, expires_at, now):
    left = int(expires_at - now)
    if left <= 0:
        return t["dl_expired"]
    if left < 3600:
        return t["dl_expires_soon"].replace("{minutes}", str(max(1, left // 60)))
    return t["dl_expires_in"].replace("{hours}", str(left // 3600))


def _devices_dialog(t, sessions, current_sid):
    rows = ""
    for sd in sessions or []:
        sid = str(sd.get("id") or "")
        name = _e(sd.get("device_name") or t["dev_unnamed"])
        if current_sid and sid == current_sid:
            name += f" <span class=\"me\">{_e(t['dev_this'])}</span>"
        rows += (f"<tr><td><code>{_e(sid[:8])}</code></td><td>{name}</td>"
                 f"<td>{_e(_fmt_date(sd.get('created_at')))}</td>"
                 f"<td>{_e(_fmt_date(sd.get('last_seen_at')))}</td>"
                 f"<td><button type=\"button\" class=\"danger small\" data-sid=\"{_e(sid)}\">"
                 f"{_e(t['dev_logout'])}</button></td></tr>")
    return (
        f"<dialog id=\"acctDevicesDlg\"><h2>{_e(t['devices_title'])}</h2>"
        f"<p class=\"meta\">{_e(t['devices_intro'])}</p>"
        f"<table><thead><tr><th>{_e(t['dev_col_id'])}</th><th>{_e(t['dev_col_name'])}</th>"
        f"<th>{_e(t['dev_col_login'])}</th><th>{_e(t['dev_col_last'])}</th><th></th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
        f"<div class=\"actions\"><button type=\"button\" id=\"acctLogoutAll\">{_e(t['logout_all'])}</button>"
        f"<button type=\"button\" data-close>{_e(t['close_btn'])}</button></div></dialog>"
    )


def _logout_dialog(t):
    """Conferma dell'«Esci»: e' l'azione che cambia qualcosa (tornare
    all'app no: la sessione resta). «Annulla» ha il fuoco iniziale, cosi'
    Invio non disconnette per sbaglio."""
    return (
        f"<dialog id=\"acctLogoutDlg\"><h2>{_e(t['logout_popup_title'])}</h2>"
        f"<p>{_e(t['logout_popup_p'])}</p>"
        f"<div class=\"actions\"><button type=\"button\" class=\"danger\" id=\"acctLogoutConfirm\">"
        f"{_e(t['logout'])}</button>"
        f"<button type=\"button\" class=\"primary\" data-close autofocus>{_e(t['cancel_btn'])}</button></div></dialog>"
    )


_TRASH_SVG = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
              'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
              '<path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6M10 11v6M14 11v6"/></svg>')


def _job_delete_dialog(t):
    """Conferma dell'eliminazione di un job che ha ancora link vivi: il file
    non sparisce, resta scaricabile dall'email. Senza link si elimina subito.
    Job archiviato: il secondo paragrafo avverte che esce dall'archivio; se
    e' collegato a un libro dell'archivio dell'app il terzo dice che ci resta."""
    return (
        f"<dialog id=\"acctJobDelDlg\"><h2>{_e(t['job_delete_title'])}</h2>"
        f"<p id=\"acctJobDelP\">{_e(t['job_delete_p'])}</p>"
        f"<p id=\"acctJobDelPArch\" hidden>{_e(t['job_delete_archived_p'])}</p>"
        f"<p id=\"acctJobDelPLinked\" hidden>{_e(t['job_delete_linked_p'])}</p>"
        f"<div class=\"actions\"><button type=\"button\" class=\"danger\" id=\"acctJobDelConfirm\">"
        f"{_e(t['job_delete'])}</button>"
        f"<button type=\"button\" class=\"primary\" data-close autofocus>{_e(t['cancel_btn'])}</button></div></dialog>"
    )


def _delete_dialog(t):
    return (
        f"<dialog id=\"acctDeleteDlg\"><h2>{_e(t['delete_popup_title'])}</h2>"
        f"<p>{_e(t['delete_popup_p'])}</p><p>{_e(t['delete_popup_email'])}</p>"
        f"<div class=\"actions\"><button type=\"button\" class=\"danger\" id=\"acctDeleteConfirm\">"
        f"{_e(t['confirm_delete_btn'])}</button>"
        f"<button type=\"button\" data-close>{_e(t['cancel_btn'])}</button></div></dialog>"
    )


_HISTORY_JS = (
    "<script>(function(){"
    "function post(u,b){return fetch(u,{method:'POST',credentials:'same-origin',"
    "headers:{'Content-Type':'application/json'},body:JSON.stringify(b||{})});}"
    "function openDlg(d){if(!d)return;if(d.showModal){d.showModal();}else{d.setAttribute('open','');}}"
    "function closeDlg(d){if(!d)return;if(d.close){d.close();}else{d.removeAttribute('open');}}"
    "var tabs=document.querySelectorAll('.tabs [data-tab]');"
    "function showTab(k){tabs.forEach(function(b){var on=b.getAttribute('data-tab')===k;"
    "b.setAttribute('aria-selected',on?'true':'false');"
    "var p=document.getElementById('tab-'+b.getAttribute('data-tab'));if(p)p.hidden=!on;});"
    "try{history.replaceState(null,'',k==='books'?location.pathname:'?tab='+k);}catch(e){}}"
    "tabs.forEach(function(b){b.addEventListener('click',function(){showTab(b.getAttribute('data-tab'));});});"
    "document.querySelectorAll('[data-close]').forEach(function(b){"
    "b.addEventListener('click',function(){closeDlg(b.closest('dialog'));});});"
    "var dv=document.getElementById('acctDevices'),dd=document.getElementById('acctDevicesDlg');"
    "if(dv)dv.onclick=function(){openDlg(dd);};"
    "document.querySelectorAll('[data-sid]').forEach(function(b){b.addEventListener('click',function(){"
    "b.disabled=true;post('/api/auth/logout_device',{id:b.getAttribute('data-sid')})"
    ".then(function(r){return r.json();}).then(function(d){"
    "if(d&&d.current){location.href='/';}else{location.reload();}})"
    ".catch(function(){b.disabled=false;});});});"
    "['acctClose','acctCloseX'].forEach(function(id){var b=document.getElementById(id);"
    "if(b)b.onclick=function(){location.href='/';};});"
    "var la=document.getElementById('acctLogoutAll');"
    "if(la)la.onclick=function(){la.disabled=true;post('/api/auth/logout_all').then(function(){location.href='/';});};"
    "var lo=document.getElementById('acctLogout'),ld=document.getElementById('acctLogoutDlg'),"
    "lc=document.getElementById('acctLogoutConfirm');"
    "if(lo)lo.onclick=function(){openDlg(ld);};"
    "if(lc)lc.onclick=function(){lc.disabled=true;post('/api/auth/logout').then(function(){location.href='/';});};"
    "var fp=document.getElementById('freePlanOn')||document.getElementById('freePlanOff'),"
    "fd=document.getElementById('freePlanDlg'),fc=document.getElementById('freePlanConfirm');"
    "if(fp)fp.onclick=function(){openDlg(fd);};"
    "if(fc)fc.onclick=function(){fc.disabled=true;post('/api/account/free_plan',"
    "{action:fc.getAttribute('data-action'),source:'account'}).then(function(r){"
    "if(r.ok){location.reload();}else{fc.disabled=false;}}).catch(function(){fc.disabled=false;});};"
    "function openBy(sel,attr,prefix){document.querySelectorAll(sel).forEach(function(b){b.onclick=function(){"
    "openDlg(document.getElementById(prefix+b.getAttribute(attr)));};});}"
    "openBy('[data-subplan]','data-subplan','subDlg_');openBy('[data-subchange]','data-subchange','subChgDlg_');"
    "function goBy(attr,url){document.querySelectorAll('['+attr+']').forEach(function(b){var d=b.closest('dialog'),"
    "cb=d.querySelector('[data-subwaive]'),er=d.querySelector('[data-suberr]');"
    "function fail(){if(er)er.hidden=false;b.disabled=!(cb&&cb.checked);}"
    "if(cb)cb.onchange=function(){b.disabled=!cb.checked;};"
    "b.onclick=function(){if(!cb||!cb.checked)return;b.disabled=true;if(er)er.hidden=true;"
    "post(url,{plan:b.getAttribute(attr),accept_terms:true,"
    "waive_withdrawal:true}).then(function(r){return r.json().then(function(j){return r.ok&&j&&j.approve_url?j:null;});})"
    ".then(function(j){if(j){location.href=j.approve_url;}else{fail();}}).catch(fail);};});}"
    "goBy('data-subgo','/api/subscription/checkout');goBy('data-subchgo','/api/subscription/change');"
    "var scx=document.getElementById('subChangeCancel');"
    "if(scx)scx.onclick=function(){scx.disabled=true;post('/api/subscription/change_cancel',{confirm:true})"
    ".then(function(r){if(r.ok){location.href='/account?sub=change_cancelled';}else{scx.disabled=false;}})"
    ".catch(function(){scx.disabled=false;});};"
    "var spe=document.querySelector('[data-subpoll]');"
    "if(spe){var spn=0,spc=spe.getAttribute('data-subpoll')==='change';(function spoll(){"
    "fetch('/api/subscription',{credentials:'same-origin'}).then(function(r){return r.ok?r.json():null;})"
    ".then(function(d){var s=d&&d.subscription?d.subscription.status:'';"
    "if(d&&spc){if(!d.change){location.href='/account?sub=ok';return;}"
    "if(d.change.status!=='switching'){location.href='/account';return;}}"
    "else{if(s==='active'){location.href='/account?sub=ok';return;}"
    "if(d&&s!=='activating'){location.href='/account';return;}}"
    "if(++spn<24)setTimeout(spoll,5000);}).catch(function(){if(++spn<24)setTimeout(spoll,5000);});})();}"
    "var sc=document.getElementById('subCancel'),scd=document.getElementById('subCancelDlg'),"
    "scc=document.getElementById('subCancelConfirm');"
    "if(sc)sc.onclick=function(){openDlg(scd);};"
    "if(scc)scc.onclick=function(){scc.disabled=true;post('/api/subscription/cancel',{confirm:true})"
    ".then(function(r){if(r.ok){location.href='/account?sub=cancel_ok';}else{scc.disabled=false;}})"
    ".catch(function(){scc.disabled=false;});};"
    "var del=document.getElementById('acctDelete'),ddl=document.getElementById('acctDeleteDlg'),"
    "dc=document.getElementById('acctDeleteConfirm');"
    "if(del)del.onclick=function(){openDlg(ddl);};"
    "if(dc)dc.onclick=function(){dc.disabled=true;post('/api/account/delete_request').then(function(){"
    "closeDlg(ddl);del.disabled=true;document.getElementById('acctDeleteSent').hidden=false;});};"
    "var jd=document.getElementById('acctJobDelDlg'),jc=document.getElementById('acctJobDelConfirm'),jb=null;"
    "function delJob(b){b.disabled=true;post('/api/account/jobs/delete',{job_id:b.getAttribute('data-del')})"
    ".then(function(r){if(r.ok||r.status===404){var tr=b.closest('tr');if(tr)tr.remove();}else{b.disabled=false;}})"
    ".catch(function(){b.disabled=false;});}"
    "document.querySelectorAll('[data-del]').forEach(function(b){b.addEventListener('click',function(){"
    "var dl=b.getAttribute('data-dl');if(dl==='1'||dl==='2'||dl==='3'){jb=b;var ar=dl==='2',ln=dl==='3';"
    "document.getElementById('acctJobDelP').hidden=ar||ln;document.getElementById('acctJobDelPArch').hidden=!ar;"
    "document.getElementById('acctJobDelPLinked').hidden=!ln;"
    "openDlg(jd);}else{delJob(b);}});});"
    "if(jc)jc.onclick=function(){closeDlg(jd);if(jb)delJob(jb);jb=null;};"
    "var live=document.querySelectorAll('[data-job]');"
    "var ids=[];live.forEach(function(el){ids.push(el.getAttribute('data-job'));});"
    "var ENDED={done:1,partial:1,error:1,cancelled:1,interrupted:1};"
    "function reloadOnce(id){var k='acct_rl_'+id;try{if(sessionStorage.getItem(k))return;"
    "sessionStorage.setItem(k,'1');}catch(e){}location.reload();}"
    "function tick(){if(!ids.length)return;"
    "fetch('/api/account/progress?ids='+encodeURIComponent(ids.join(',')),{credentials:'same-origin'})"
    ".then(function(r){return r.ok?r.json():null;}).then(function(d){if(!d||!d.jobs)return;"
    "var keep=[];ids.forEach(function(id){var j=d.jobs[id];if(!j)return;"
    "if(ENDED[j.status]){reloadOnce(id);return;}keep.push(id);"
    "var el=document.querySelector('[data-job=\"'+id+'\"]');if(!el)return;"
    "var p=el.querySelector('.pct'),bar=el.querySelector('.prog i');"
    "if(p)p.textContent=j.pct>0?' \u00b7 '+j.pct+'%':'';if(bar)bar.style.width=(j.pct||0)+'%';});"
    "ids=keep;if(ids.length)setTimeout(tick,3000);}).catch(function(){setTimeout(tick,10000);});}"
    "if(ids.length)tick();"
    "})();</script>"
)


def _usage_pct(used, quota):
    """Percentuale intera (0-100) dello spazio occupato, per difetto: 99,5% e'
    99, mai "pieno" se non lo e'. Senza quota un archivio non vuoto e' pieno
    (tolleranza dopo lo spegnimento del gratuito), uno vuoto no."""
    used, quota = max(0, int(used or 0)), max(0, int(quota or 0))
    if not used:
        return 0
    if not quota:
        return 100
    return min(100, used * 100 // quota)


def _txt(t, key, **vals):
    """Testo i18n con i segnaposto `{nome}` sostituiti, poi escapato per intero."""
    s = t[key]
    for k, v in vals.items():
        s = s.replace("{" + k + "}", str(v))
    return _e(s)


def _free_plan_dialog(t, *, deactivate, free_quota_bytes, tolerance_days):
    """Popup del piano gratuito: spiegazione e conferma di attivazione, oppure
    avviso e conferma di ritiro (qui «Annulla» ha il fuoco iniziale, come nel
    popup dell'uscita). La conferma e' `#freePlanConfirm`, il resto lo fa il JS."""
    if deactivate:
        title, body = t["free_deactivate_title"], _txt(t, "free_deactivate_p", days=tolerance_days)
        confirm = (f"<button type=\"button\" class=\"danger\" id=\"freePlanConfirm\" "
                   f"data-action=\"deactivate\">{_e(t['free_deactivate_confirm'])}</button>"
                   f"<button type=\"button\" class=\"primary\" data-close autofocus>{_e(t['cancel_btn'])}</button>")
    else:
        title = t["free_activate_title"]
        body = _txt(t, "free_info_p", quota=accounts.format_bytes(free_quota_bytes), days=tolerance_days)
        confirm = (f"<button type=\"button\" class=\"primary\" id=\"freePlanConfirm\" "
                   f"data-action=\"activate\">{_e(t['free_confirm_btn'])}</button>"
                   f"<button type=\"button\" data-close>{_e(t['cancel_btn'])}</button>")
    return (f"<dialog id=\"freePlanDlg\"><h2>{_e(title)}</h2><p>{body}</p>"
            f"<div class=\"actions\">{confirm}</div></dialog>")


def _plan_header(t, account, archive, *, free_quota_bytes, tolerance_days):
    """Testata dell'area personale: piano in vigore, occupazione dell'archivio,
    avviso di tolleranza e attivazione/ritiro del piano gratuito.

    Guida il consenso (`account["free_consent_at"]`) e il piano in vigore
    (`archive["plan"]` fra i piani di spazio), non `plan == "free"`: senza
    consenso `archive_status` dice comunque "free", ma la quota e' 0. Senza
    consenso ne' regalo, con libri ancora in archivio (tolleranza), il nome e'
    «non attiva» e la barra e' piena. Con un regalo attivo il consenso l'ha
    raccolto l'admin, con un abbonamento fa parte dell'abbonamento: nessun
    pulsante attiva/disattiva."""
    archive = archive or {}
    plan = archive.get("plan") or ""
    spaced = plan in accounts.SPACE_PLANS
    gift = spaced and archive.get("plan_source") == "gift"
    paid = spaced and archive.get("plan_source") == "paid"
    consent = account.get("free_consent_at") is not None
    quota = int(archive.get("quota_bytes") or 0)
    used = int(archive.get("used_bytes") or 0)
    grace = archive.get("state") == "grace"
    if spaced:
        name = t["plan_name_" + plan]
    elif consent:
        name = t["plan_name_free"]
    else:
        name = t["plan_inactive"]
    button = dialog = ""
    if not gift and not paid:
        bid, label = ("freePlanOff", t["free_deactivate_btn"]) if consent else ("freePlanOn", t["free_activate_btn"])
        button = (f"<button type=\"button\" class=\"small{'' if consent else ' primary'}\" "
                  f"id=\"{bid}\">{_e(label)}</button>")
        dialog = _free_plan_dialog(t, deactivate=consent, free_quota_bytes=free_quota_bytes,
                                   tolerance_days=tolerance_days)
    rows = [f"<div class=\"row\"><p><strong>{_e(t['plan_title'])}</strong> &middot; {_e(name)}</p>{button}</div>"]
    if gift and archive.get("plan_until") is not None:
        rows.append("<p class=\"meta\">"
                    + _txt(t, "plan_gift_until", date=accounts.utc_day(int(archive["plan_until"]) - 1)) + "</p>")
    if archive and (quota or used or grace):
        pct = _usage_pct(used, quota)
        usage = _txt(t, "archive_usage", used=accounts.format_bytes(used),
                     quota=accounts.format_bytes(quota))
        rows.append(f"<div class=\"quota{' near' if pct >= 80 else ''}\" role=\"progressbar\" "
                    f"aria-valuemin=\"0\" aria-valuemax=\"100\" "
                    f"aria-valuenow=\"{int(pct)}\" aria-valuetext=\"{usage}\">"
                    f"<i style=\"width:{int(pct)}%\"></i></div>")
        rows.append("<p class=\"meta\">" + usage + "</p>")
    if grace and archive.get("grace_until") is not None:
        rows.append("<p class=\"warn\">"
                    + _txt(t, "archive_tolerance_warn", date=accounts.utc_day(archive["grace_until"])) + "</p>")
    return "<div class=\"planhead\">" + "".join(rows) + "</div>" + dialog


_SUB_NOTICES = {"ok": "sub_notice_ok", "pending": "sub_notice_pending",
                "cancelled": "sub_notice_cancelled", "cancel_ok": "sub_notice_cancel_ok",
                "scheduled": "sub_notice_scheduled", "change_cancelled": "sub_notice_change_cancelled"}


def _sub_voucher_scope(t, vals):
    """«Il buono PREMIUM comprende solo: …», prima di ogni conferma (richiesta
    dell'utente del 26/10/2026): il buono non vale per tutte le voci PREMIUM."""
    return f"<p class=\"subscope\">{_txt(t, 'sub_voucher_scope', model=vals['model'])}</p>"


def _sub_checkout_dialog(t, pid, plan_name, vals):
    """Popup di un piano: condizioni, cosa comprende il buono e casella
    obbligatoria (non preselezionata) sul recesso; il pulsante resta spento
    finche' la casella non e' spuntata."""
    return (f"<dialog id=\"subDlg_{_e(pid)}\"><h2>{_txt(t, 'sub_dlg_title', plan=plan_name)}</h2>"
            f"<p>{_txt(t, 'sub_terms_p', **vals)}</p>"
            + _sub_voucher_scope(t, vals) +
            f"<p><label><input type=\"checkbox\" data-subwaive required> "
            f"<span>{_e(t['sub_waive_label'])}</span></label></p>"
            f"<p class=\"warn\" data-suberr hidden>{_e(t['sub_err'])}</p>"
            f"<div class=\"actions\"><button type=\"button\" class=\"primary\" data-subgo=\"{_e(pid)}\" "
            f"disabled>{_e(t['sub_go_btn'])}</button>"
            f"<button type=\"button\" data-close>{_e(t['cancel_btn'])}</button></div></dialog>")


def _sub_cancel_dialog(t, end, tolerance_days):
    return (f"<dialog id=\"subCancelDlg\"><h2>{_e(t['sub_cancel_title'])}</h2>"
            f"<p>{_txt(t, 'sub_cancel_p', date=end, days=tolerance_days)}</p>"
            f"<div class=\"actions\"><button type=\"button\" class=\"danger\" id=\"subCancelConfirm\">"
            f"{_e(t['sub_cancel_confirm'])}</button>"
            f"<button type=\"button\" class=\"primary\" data-close autofocus>{_e(t['cancel_btn'])}</button>"
            f"</div></dialog>")


def _day(ts):
    return accounts.utc_day(ts) if ts else ""


def _sub_change_dialog(t, pid, name, vals, prev, tolerance_days):
    """Popup di un cambio di piano o di una ripresa: cosa si paga oggi e da
    quando (dati di `subscriptions._change_preview`), casella sul recesso."""
    frm, to = _day(prev["period_from"]), _day(prev.get("period_to"))
    if prev["mode"] == "prepaid":
        body = _txt(t, "sub_change_up_p", charge=accounts.format_eur(prev["charge_today_eur"]),
                    **{"from": frm}, to=to, **vals)
    elif prev["kind"] == "downgrade":
        body = _txt(t, "sub_change_down_p", **{"from": frm}, days=tolerance_days, **vals)
    else:
        body = _txt(t, "sub_resume_p", **{"from": frm}, **vals)
    title = "sub_resume_title" if prev["kind"] == "resume" else "sub_change_title"   # come il pulsante
    return (f"<dialog id=\"subChgDlg_{_e(pid)}\"><h2>{_txt(t, title, plan=name)}</h2>"
            f"<p>{body}</p>"
            + _sub_voucher_scope(t, vals) +
            f"<p><label><input type=\"checkbox\" data-subwaive required> "
            f"<span>{_e(t['sub_waive_label'])}</span></label></p>"
            f"<p class=\"warn\" data-suberr hidden>{_e(t['sub_err'])}</p>"
            f"<div class=\"actions\"><button type=\"button\" class=\"primary\" data-subchgo=\"{_e(pid)}\" "
            f"disabled>{_e(t['sub_go_btn'])}</button>"
            f"<button type=\"button\" data-close>{_e(t['cancel_btn'])}</button></div></dialog>")


def _sub_current_row(t, sub, p, change, enabled, dialogs, tolerance_days):
    """Riga del piano in vigore, sotto le caselle: scadenza e azione."""
    st, end = sub["status"], _day(sub.get("period_end"))
    if st == "activating":
        return f"<p class=\"meta\" data-subpoll>{_e(t['sub_activating'])}</p>"
    warn = button = ""
    if sub.get("ends_at"):
        # Con un passaggio programmato gia' approvato gli addebiti continuano
        # sul piano nuovo: «senza altri addebiti» sarebbe falso.
        follows = bool(change and change.get("approved") and change.get("status") == "scheduled")
        text = _txt(t, "sub_until_card" if follows else "sub_cancelled_card", date=end)
        if enabled and not change and p.get("change"):
            button = (f"<button type=\"button\" class=\"small primary\" data-subchange=\"{_e(p['plan'])}\">"
                      f"{_e(t['sub_resume_btn'])}</button>")
    else:
        text = _txt(t, "sub_active", date=end)
        if st == "past_due":
            warn = f"<p class=\"warn\">{_e(t['sub_past_due'])}</p>"
        button = (f"<button type=\"button\" class=\"small danger\" id=\"subCancel\">"
                  f"{_e(t['sub_cancel_btn'])}</button>")
        dialogs.append(_sub_cancel_dialog(t, end, tolerance_days))
    return f"{warn}<div class=\"row\"><p class=\"meta\">{text}</p>{button}</div>"


def _sub_tile(t, space, price, *, current=False, attr="", label=""):
    """Casella di un piano: lo spazio e il prezzo, che e' il pulsante quando il
    piano si puo' scegliere (`attr`, con `label` per chi non vede lo schermo).
    «al mese» e' nella riga del titolo."""
    price = _e(price)
    if attr:
        price = (f"<button type=\"button\" class=\"primary\" {attr} title=\"{_e(label)}\" "
                 f"aria-label=\"{_e(label)}\">{price}</button>")
    else:
        price = f"<p class=\"meta\">{price}</p>"
    badge = f"<span class=\"badge done\">{_e(t['sub_current_badge'])}</span>" if current else ""
    return (f"<div class=\"subplan{' cur' if current else ''}\"><p><strong>{_e(space)}</strong></p>"
            f"{price}{badge}</div>")


def _sub_voucher_line(t, plans):
    """Il buono incluso, detto una volta per tutti i piani: «di pari importo»
    finche' e' uguale al canone, altrimenti gli importi nell'ordine delle caselle."""
    if all(p["voucher_eur"] == p["price_eur"] for p in plans):
        text = _e(t["sub_voucher_same"])
    else:
        text = _txt(t, "sub_plan_voucher",
                    voucher=" / ".join(accounts.format_eur(p["voucher_eur"]) for p in plans))
    return f"<p class=\"subv\">{text}</p>"


def _sub_voucher_box(t, voucher, model):
    """Riquadro «Il tuo buono PREMIUM» in testa all'abbonamento: codice, saldo e
    scadenza di ogni buono vivo, come si usa e cosa «comprende solo». Prima era
    una riga in fondo alla scheda del piano e chi si abbonava non la trovava."""
    rows = [f"<p><strong>{_e(t['sub_voucher_title'])}</strong></p>"]
    for c in voucher.get("codes") or []:
        avail = _txt(t, "sub_voucher_avail", amount=accounts.format_eur(c["remaining_eur"]),
                     date=_day(c["expires_at"]))
        rows.append(f"<p class=\"vcode\"><code>{_e(c['code'])}</code> <span>{avail}</span></p>")
    rows.append(f"<p class=\"meta\">{_e(t['sub_voucher_use'])}</p>")
    rows.append(_sub_voucher_scope(t, {"model": model}))
    return "<div class=\"subvoucher\">" + "".join(rows) + "</div>"


def _sub_change_line(t, change):
    """Riga del passaggio in corso con «Annulla il passaggio»."""
    name = t["plan_name_" + change["plan"]]
    if not change.get("approved"):
        text, poll = _txt(t, "sub_change_waiting", plan=name), ""
    elif change["status"] == "switching":
        text, poll = _txt(t, "sub_change_paying", plan=name), " data-subpoll=\"change\""
    else:
        key = "sub_resume_scheduled" if change.get("kind") == "resume" else "sub_change_scheduled"
        text, poll = _txt(t, key, plan=name, date=_day(change.get("start_at"))), ""
    return (f"<div class=\"row\"><p class=\"meta\"{poll}>{text}</p><button type=\"button\" "
            f"class=\"small\" id=\"subChangeCancel\">{_e(t['sub_change_cancel_btn'])}</button></div>")


def _subscription_block(t, status, *, notice="", tolerance_days=0, free_quota_bytes=0,
                        free_active=False, archive_nudge=""):
    """Testata dell'abbonamento (spec §9.2): Gratuito / 7 / 15 / 50 GB in caselle
    su una riga sola, il piano in vigore segnato; il prezzo degli altri e' il
    pulsante per abbonarsi, passare al piano o, dopo una disdetta, riattivare
    con quello. Cio' che vale per tutti (al mese, buono) e' scritto una volta;
    sotto le caselle prossimo rinnovo con «Disdici» (o «Riattiva») e il
    passaggio in corso con «Annulla il passaggio». `status` come da `subscriptions.status_for`
    (con i prezzi); vuoto se la vendita e' spenta e non c'e' un abbonamento."""
    status = status or {}
    sub, change = status.get("subscription"), status.get("change")
    enabled = bool(status.get("enabled"))
    if not enabled and not sub:
        return ""
    rows = [f"<p id=\"abbonamento\"><strong>{_e(t['sub_title'])}</strong> "
            f"<span class=\"meta\">&middot; {_e(t['sub_space_note'])}</span></p>"]
    if notice in _SUB_NOTICES:
        rows.append(f"<p class=\"meta\">{_e(t[_SUB_NOTICES[notice]])}</p>")
    if archive_nudge in ("near_full", "full"):          # spec §9.3 punto 2
        rows.append(f"<p class=\"warn\">{_e(t['sub_archive_' + archive_nudge])}</p>")
    live = bool(sub) and sub.get("status") in ("active", "past_due", "cancelled", "activating")
    if live and sub.get("voucher"):
        rows.append(_sub_voucher_box(t, sub["voucher"], status.get("voucher_model") or ""))
    plans = status.get("plans") or []
    dialogs, tiles, current_row = [], [], ""
    if free_quota_bytes:
        tiles.append(_sub_tile(t, accounts.format_bytes(free_quota_bytes), t["plan_free"],
                               current=free_active and not live))
    for p in plans:
        pid, name = p["plan"], t["plan_name_" + p["plan"]]
        vals = {"price": accounts.format_eur(p["price_eur"]),
                "voucher": accounts.format_eur(p["voucher_eur"]),
                "space": accounts.format_bytes(p["quota_bytes"]),
                "model": status.get("voucher_model") or ""}
        price = t["sub_plan_price"].replace("{price}", vals["price"])
        current = live and sub["plan"] == pid
        attr = action = ""
        if current:
            current_row = _sub_current_row(t, sub, p, change, enabled, dialogs, tolerance_days)
        elif not live and enabled:
            attr, action = f"data-subplan=\"{_e(pid)}\"", t["sub_choose_btn"]
            dialogs.append(_sub_checkout_dialog(t, pid, name, vals))
        elif live and enabled and not change and p.get("change"):
            attr = f"data-subchange=\"{_e(pid)}\""
            action = t["sub_resume_other_btn"] if sub.get("ends_at") else t["sub_change_btn"]
        if p.get("change") and enabled and not change:
            dialogs.append(_sub_change_dialog(t, pid, name, vals, p["change"], tolerance_days))
        tiles.append(_sub_tile(t, vals["space"], price, current=current, attr=attr,
                               label=f"{action}: {name}, {price}"))
    rows.append("<div class=\"subplans\">" + "".join(tiles) + "</div>" + current_row)
    if plans:
        rows.append(_sub_voucher_line(t, plans))
    if change:
        rows.append(_sub_change_line(t, change))
    return "<div class=\"planhead\">" + "".join(rows) + "</div>" + "".join(dialogs)


def render_history(t, *, lang, account, rows, page, per_page, total, voices_count, voices=None,
                   now=None, sessions=None, current_sid="", tab="books", link_lang="",
                   new_voice_url="", archive=None, free_quota_bytes=0, tolerance_days=0,
                   subscription=None, sub_notice="", archive_nudge=""):
    """Area personale: intestazione con il bottone «I tuoi dispositivi», testata
    del piano (occupazione dell'archivio e attivazione del gratuito), tab
    audiolibri / voci campionate, azioni in fondo e i popup (dispositivi,
    conferma cancellazione). `sessions` come da `accounts.list_sessions`,
    `current_sid` e' l'id della sessione che sta guardando la pagina.
    `new_voice_url` e' il link che riapre l'app sul campionamento: vuoto
    quando la funzione non e' attiva, cosi' il bottone non compare.
    `archive` come da `accounts.archive_status`; `free_quota_bytes` e
    `tolerance_days` servono al testo del popup del piano gratuito.
    `subscription` come da `subscriptions.status_for`, `sub_notice` l'esito
    del ritorno dal pagamento (`?sub=`)."""
    now = now if now is not None else time.time()
    voices = voices or []
    tab = "voices" if tab == "voices" else "books"
    n_sess = len(sessions or [])
    parts = [
        f"<h1>{_e(t['history_title'])}</h1>",
        f"<div class=\"signed\"><p class=\"meta\">{_e(t['history_signed_in_as'])} <strong>{_e(account['email'])}</strong></p>"
        f"<button type=\"button\" class=\"small\" id=\"acctDevices\">{_e(t['devices_btn'])}"
        f"<span class=\"cnt\">{n_sess}</span></button></div>",
        _plan_header(t, account, archive, free_quota_bytes=free_quota_bytes,
                     tolerance_days=tolerance_days),
        _subscription_block(t, subscription, notice=sub_notice, tolerance_days=tolerance_days,
                            free_quota_bytes=free_quota_bytes,
                            free_active=account.get("free_consent_at") is not None,
                            archive_nudge=archive_nudge),
        "<nav class=\"tabs\" role=\"tablist\">"
        f"<button type=\"button\" role=\"tab\" data-tab=\"books\" aria-selected=\"{'true' if tab == 'books' else 'false'}\">"
        f"{_e(t['tab_books'])}</button>"
        f"<button type=\"button\" role=\"tab\" data-tab=\"voices\" aria-selected=\"{'true' if tab == 'voices' else 'false'}\">"
        f"{_e(t['tab_voices'])}{f' ({voices_count})' if voices_count else ''}</button></nav>",
        f"<section class=\"panel\" id=\"tab-books\"{'' if tab == 'books' else ' hidden'}>",
    ]
    if not rows:
        parts.append(f"<p>{_e(t['history_empty'])}</p>")
    else:
        parts.append("<table><thead><tr>"
                     f"<th>{_e(t['history_col_date'])}</th><th>{_e(t['history_col_book'])}</th>"
                     f"<th>{_e(t['history_col_plan'])}</th><th>{_e(t['history_col_status'])}</th>"
                     f"<th>{_e(t['history_col_downloads'])}</th><th></th></tr></thead><tbody>")
        for r in rows:
            status = r.get("status") or "running"
            kind = r.get("kind") or "generate"
            dls = r.get("downloads") or []
            archived = any(d.get("archived") for d in dls)
            if dls:
                cell = "".join(
                    f"<a href=\"{_e(d['url'])}\">{_e(t.get('dl_' + d['kind'], d['kind']))}</a>" for d in dls)
                if archived:
                    cell += f" <span class=\"badge done\">{_e(t['dl_archived'])}</span>"
                else:
                    cell += f" <span class=\"badge\">{_e(_expiry_label(t, min(d['expires_at'] for d in dls), now))}</span>"
                    if r.get("archive_skipped_at"):           # spec §9.3 punto 2: link ai piani
                        cell += f" <a class=\"badge expired\" href=\"#abbonamento\">{_e(t['dl_not_archived'])}</a>"
            elif status == "done":
                cell = f"<span class=\"badge expired\">{_e(t['dl_expired'])}</span>"
            else:
                cell = ""
            paid = float(r.get("paid_eur") or 0)
            job_id = r.get("job_id") or ""
            # Il titolo e' cio' che l'utente riconosce; il job_id resta sotto,
            # piccolo, perche' e' quello che si cita nelle richieste di
            # assistenza. Storico adottato dai pagamenti (adopt_history): il
            # titolo non c'e', e il job_id prende il suo posto.
            title = r.get("book_title") or job_id
            book = f"<b>{_e(title)}</b>"
            fmt = (r.get("output_format") or "").upper()
            if fmt == "ZIP_RSS":
                fmt = "ZIP+RSS"
            voice = r.get("voice") or ""
            bits = []
            if r.get("book_title"):
                bits.append(_e(job_id))
            if paid > 0:
                bits.append(f"&euro; {paid:.2f}")
            bits += [_e(b) for b in (fmt, voice) if b]
            if bits:
                book += f"<span class=\"meta\">{' &middot; '.join(bits)}</span>"
            st_cell = f"<span class=\"badge {_e(status)}\">{_e(t.get('status_' + status, status))}"
            if status == "running":
                # Il JS della pagina interroga /api/account/progress e riempie
                # .pct e la barra; se il job non e' piu' in memoria resta cosi'.
                st_cell = (f"<td data-job=\"{_e(r.get('job_id') or '')}\">{st_cell}<span class=\"pct\"></span></span>"
                           f"<span class=\"prog\"><i></i></span></td>")
            else:
                st_cell = f"<td>{st_cell}</span></td>"
            # Eliminazione dall'elenco: non per i job che stanno lavorando.
            # data-dl=1 (link ancora vivi), 2 (archiviato) e 3 (collegato a un
            # libro dell'archivio dell'app, che ci resta) chiedono conferma prima.
            act = ""
            if status != "running":
                dl_mode = '3' if r.get("in_app_archive") else ('2' if archived else ('1' if dls else '0'))
                act = (f"<button type=\"button\" class=\"del\" data-del=\"{_e(job_id)}\" "
                       f"data-dl=\"{dl_mode}\" title=\"{_e(t['job_delete'])}\" "
                       f"aria-label=\"{_e(t['job_delete'])}\">{_TRASH_SVG}</button>")
            parts.append(
                f"<tr><td>{_e(_fmt_date(r.get('created_at')))}</td><td class=\"bk\">{book}</td>"
                f"<td class=\"plan\">{_plan_cell(t, r, kind)}</td>{st_cell}"
                f"<td class=\"dl\">{cell}</td><td class=\"act\">{act}</td></tr>")
        parts.append("</tbody></table>")
        pages = max(1, (int(total) + per_page - 1) // per_page)
        if pages > 1:
            # lingua chiesta esplicitamente (?lang=): la paginazione la conserva
            qs = f"&amp;lang={_e(link_lang)}" if link_lang else ""
            nav = []
            if page > 1:
                nav.append(f"<a class=\"btn\" href=\"/account?p={page - 1}{qs}\">{_e(t['page_prev'])}</a>")
            nav.append(f"<span class=\"meta\">{page} / {pages}</span>")
            if page < pages:
                nav.append(f"<a class=\"btn\" href=\"/account?p={page + 1}{qs}\">{_e(t['page_next'])}</a>")
            parts.append("<p class=\"actions\">" + " ".join(nav) + "</p>")
    parts.append("</section>")
    parts.append(f"<section class=\"panel\" id=\"tab-voices\"{'' if tab == 'voices' else ' hidden'}>")
    # Il vincolo del modello si dice prima della lista: una voce campionata
    # non compare fra le voci degli altri modelli, e chi la cerca li' la crede
    # sparita.
    parts.append(f"<p class=\"meta\">{_e(t['voices_premium_note'])}</p>")
    if not voices:
        parts.append(f"<p>{_e(t['voices_empty'])}</p>")
    else:
        # Una voce vale solo sui dispositivi abilitati: chi guarda da un altro
        # browser la abilita qui, invece di crederla sparita dall'app.
        if any(not v.get("here") and v.get("use_url") for v in voices):
            parts.append(f"<p class=\"meta\">{_e(t['voices_device_note'])}</p>")
        parts.append("<ul class=\"voices\">")
        for v in voices:
            state = "ready" if v.get("state") == "ready" else "pending"
            here = ""
            if v.get("here"):
                here = f"<span class=\"meta\">{_e(t['voice_here'])}</span>"
            elif v.get("use_url"):
                here = (f"<form method=\"post\" action=\"{_e(v['use_url'])}\">"
                        f"<button class=\"primary\">{_e(t['voice_use_here'])}</button></form>")
            parts.append(f"<li><b>{_e(v['name'])}</b><span class=\"badge {'done' if state == 'ready' else 'running'}\">"
                         f"{_e(t['vstate_' + state])}</span>{here}"
                         f"<a class=\"btn\" href=\"{_e(v['url'])}\">{_e(t['voice_manage'])}</a></li>")
        parts.append("</ul>")
    if new_voice_url:
        # Il campionamento vive nell'app (microfono, pagamento, prove): da qui
        # si offre l'avvio, non una seconda procedura.
        parts.append(f"<p class=\"actions\"><a class=\"btn\" href=\"{_e(new_voice_url)}\">"
                     f"{_e(t['voice_new'])}</a>"
                     f"<span class=\"meta\">{_e(t['voice_new_hint'])}</span></p>")
    parts.append("</section>")
    parts.append(
        "<div class=\"actions\">"
        f"<button type=\"button\" id=\"acctLogout\">{_e(t['logout'])}</button>"
        f"<button type=\"button\" class=\"danger\" id=\"acctDelete\">{_e(t['delete_account'])}</button>"
        f"<button type=\"button\" class=\"primary end\" id=\"acctClose\" autofocus>{_e(t['close_btn_app'])}</button>"
        "</div>"
        f"<p class=\"meta\" id=\"acctDeleteSent\" hidden>{_e(t['delete_sent'])}</p>"
        + _logout_dialog(t) + _devices_dialog(t, sessions, current_sid) + _delete_dialog(t)
        + _job_delete_dialog(t) + _HISTORY_JS
    )
    # «X» a destra del marchio: torna all'app (la sessione resta).
    chiudi = (f"<button type=\"button\" class=\"icon-x\" id=\"acctCloseX\" title=\"{_e(t['close_btn_app'])}\" "
              f"aria-label=\"{_e(t['close_btn_app'])}\">{page_brand.CLOSE_SVG}</button>")
    return page_html(t, lang, t["history_title"], "".join(parts), h1=False, tools_html=chiudi)
