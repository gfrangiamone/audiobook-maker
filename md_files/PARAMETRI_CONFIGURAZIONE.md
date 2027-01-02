# Parametri di Configurazione - Audiobook Maker

Raccolta completa di tutti i parametri di funzionamento dell'applicazione, con indicazione del valore attuale/default, del file sorgente e della riga.

---

## 1. Variabili d'ambiente (prefisso `ABM_`)

Lettura unica tramite `env_utils` (`env_str/env_int/env_float/env_bool`, dal 2026-10-07): stringa vuota = default, virgola decimale accettata nei numeri (`0,5`), `env_int` accetta anche `3.0`, valore malformato = default con un avviso su stderr una volta per nome (prima alcune copie locali crashavano all'import, altre tacevano). Alcuni moduli leggono ancora `os.environ` inline: sono in migrazione (piano, blocco B1).

Parametri configurabili dall'esterno tramite variabili d'ambiente sul server.

**Dove vivono in produzione (dal 19/11/2026).** Nella cartella `/etc/systemd/system/audiobook-maker.service.d/`, tutta a permessi 600 `root:root`:
- **Valori:** in `override.env` e `pocket.env`, file `EnvironmentFile=` nel formato `NOME='valore'`, richiamati da `override.conf` e `pocket.conf`.
- **Eccezione:** `ABM_DATA_DIR` resta una riga `Environment=` in `datadir.conf`.

Prima i valori stavano in righe `Environment=` di `override.conf`, ma `systemctl show audiobook-maker` le mostrava a qualunque utente locale; un `EnvironmentFile` invece non viene esposto.

Come lavorarci:
- **Leggere un valore:** serve root. `sudo grep '^ABM_X=' .../override.env`, oppure `sudo bash -c 'set -a; . .../override.env; ...'` per esportarle tutte in uno script.
- **Modificare:** si edita `override.env`, poi `systemctl restart audiobook-maker`. Basta il riavvio: il file si rilegge a ogni avvio e `daemon-reload` non serve.
- **Strumenti aggiornati:** `scripts/check_env.sh`, `restore_ABM.sh` (funzione `abm_env_get`), `server_setup.sh` e `prod_enable_pocket_batch.sh` leggono e scrivono questo formato. Il backup notturno copia l'intera cartella dei drop-in, quindi anche i `.env`.

| Parametro | Valore default | File | Riga |
|-----------|---------------|------|------|
| `ABM_DATA_DIR` | `"/var/lib/audiobook-maker/data"`. **In produzione** (`ABM_BASE_URL` https pubblico, `env_utils.is_public_https_url`) dev'essere impostata, esistere e non essere vuota, altrimenti l'avvio si rifiuta con `[startup] FATALE: ...` ed exit 1 (`fileio.data_dir_problem`, incidente 2026-11-02). In prod vive nel drop-in `audiobook-maker.service.d/datadir.conf`, separato da `override.conf` | `audiobook_app.py`, `fileio.py` | `data_dir_problem` |
| `ABM_DATA_DIR_ALLOW_EMPTY` | vuoto (spento). `1` ammette in produzione una `ABM_DATA_DIR` esistente ma vuota: solo per la prima installazione di un server | `fileio.py` | `data_dir_problem` |
| `ABM_PORT` | `5601` (porta di bind di `app.run`, utile per affiancare istanze separate sullo stesso host — es. test vs prod) | `audiobook_app.py` | 8341 |
| `ABM_DEBUG` | `0` (Werkzeug debugger + auto-reload; valori truthy: `1`/`true`/`yes`/`on`). In produzione **deve** restare disattivato | `audiobook_app.py` | 8342 |
| `voice_utils.REDACTED_CLONE_TOKEN` | `***` (al posto del token di una voce campionata nei log; dal 16/12/2026, v3.225.3). `redact_clone_tokens` lo sostituisce dopo `mine:` / `mine%3A` e dopo `user_voices/` nei percorsi e nelle chiavi R2. Lo applicano il filtro del log di accesso di werkzeug (`CloneTokenLogFilter`, la query string) e, solo nel processo del servizio (`__main__`), stdout e stderr (`install_stdio_redaction`: errori con il percorso della voce, stampe senza `voice_for_log`). Il log di nginx non passa da qui: la SPA non mette piu' il token nei GET (`voiceForUrl` in `static/js/app/premium.js`: `optimize_estimate`, `voucher_suggest`, `preview_audio`) | `voice_utils.py` | `redact_clone_tokens` |
| `voice_utils.CLONED_VOICES_DIRNAME` | `user_voices` (cartella delle voci campionate nel data dir e prefisso su R2; `voice_clone.VOICES_DIRNAME` ne e' l'alias) | `voice_utils.py` | — |
| `ABM_SMTP_HOST` | `""` (vuoto) | `audiobook_app.py` | 91 |
| `ABM_SMTP_PORT` | `587` | `audiobook_app.py` | 92 |
| `ABM_SMTP_USER` | `""` (vuoto) | `audiobook_app.py` | 93 |
| `ABM_SMTP_PASS` | `""` (vuoto) | `audiobook_app.py` | 94 |
| `ABM_SMTP_FROM` | `SMTP_USER` oppure `"noreply@audiobook-maker.com"` | `audiobook_app.py` | 95 |
| `ABM_BASE_URL` | `""` (vuoto, con rstrip di `/`) | `audiobook_app.py` | 96 |
| `ABM_ADMIN_EMAIL` | `""` (vuoto, se vuoto il digest admin e' disabilitato) | `audiobook_app.py` | 103 |
| `ABM_SUPPORT_EMAIL` | `"support@audiobook-maker.com"` (destinatario del form "Contatta supporto" nel footer; casella inoltrata via MX esterno alla mailbox del titolare). L'email di assistenza mostra come mittente `utente@x.it (via Audiobook Maker) <ABM_SMTP_FROM>`: l'email dell'utente sta nel **nome visualizzato**, l'indirizzo resta il nostro perche' l'inoltro MX di questa casella rompe SPF e un `From` di dominio terzo farebbe finire il messaggio in spam (o rifiutare, con DMARC `p=reject` del mittente) | `email_service.py` | 31 |
| `ABM_SUPPORT_RL_PER_MIN` | `2` (richieste di assistenza per IP al minuto; oltre soglia `429` con `error: rate_limit` e `retry_after`) | `audiobook_app.py` | 8478 |
| `ABM_SUPPORT_RL_PER_HOUR` | `6` (richieste di assistenza per IP all'ora) | `audiobook_app.py` | 8479 |
| `ABM_MAX_CONCURRENT_PER_CLIENT` | `2` (generazioni simultanee per cookie client; `0` = illimitato). **I job PREMIUM (voce Gemini/Speechify o pagamento incassato) sono esenti**: chi paga non viene messo in coda dietro se stesso | `audiobook_app.py` | 675 |
| `ABM_GEN_SLOT_WAIT_SEC` | `900` (attesa massima di uno slot per-client nel ramo auto-gen del wizard, che chiama `run_generation` senza passare da `/api/generate`; scaduta, genera comunque perche' a valle di un'ottimizzazione gia' pagata rifiutare distruggerebbe lavoro dell'utente. `0` = nessuna attesa) | `generation_engine.py` | 124 |
| `ABM_GEN_SLOT_POLL_SEC` | `5` (intervallo di ricontrollo dello slot durante l'attesa; floor `0.5`) | `generation_engine.py` | 125 |
| `ABM_MAX_CONCURRENT_GLOBAL` | `6` (tetto GLOBALE d'istanza di generazioni simultanee, tutti i client; `0` = illimitato). Vale solo per la corsia gratuita: superato, `/api/generate` risponde `429` con `error_code: server_busy` al job gratuito, prima di qualunque addebito. Un job PREMIUM che paga (pagamento incassato, o voce a pagamento fuori dalla quota gratuita) non viene mai respinto per sovraccarico (dalla v3.154.0; prima era respinto anche lui, prima del pagamento) ma conta nel totale, quindi il posto lo cede un gratuito. Una voce PREMIUM in quota gratuita (`ABM_FREE_QUOTA_EUR_PER_MONTH`, stash `_free_quota_charge`) non paga e resta soggetta al tetto: passa il gate anticipato, dove non si sa ancora se paghera', e viene fermata nel blocco atomico prima del consumo della quota. **Prod: 80 dal 21/10/2026** | `audiobook_app.py` | 896 |
| `ABM_MAX_CONCURRENT_ASSEMBLY` | `max(1, cpu_count() - 1)` (encode FFmpeg finali ammessi in parallelo: PCM→AAC/MP3, MP3→M4B, ZIP). Non rifiuta job: li mette in coda | `assembly_queue.py` | 50 |
| `ABM_ASSEMBLY_WAIT_TIMEOUT_SEC` | `1800` (attesa massima di uno slot di assembly; scaduta, il job procede comunque senza slot) | `assembly_queue.py` | 37 |
| `ABM_ASSEMBLY_STARVE_SEC` | `900` (secondi in coda oltre i quali un job pesa quanto un PREMIUM: anti-starvation dei job gratuiti scavalcati dai pagati. `0` = priorita' pura, nessuna promozione) | `assembly_queue.py` | 87 |
| `ABM_MEM_LOG_INTERVAL_SEC` | `300` (intervallo della riga `[mem]` nel cleanup loop) | `audiobook_app.py` | 16192 |
| `ABM_MEM_WARN_AVAIL_MB` | `300` (sotto questa `MemAvailable` scatta WARN + evento `MEMORY_PRESSURE`) | `audiobook_app.py` | 16193 |
| `ABM_MEM_WARN_SWAP_PCT` | `80` (sopra questa percentuale di swap usata scatta WARN + evento `MEMORY_PRESSURE`) | `audiobook_app.py` | 16194 |
| `ABM_LLM_API_KEY` | `""` (vuoto, se vuoto l'ottimizzazione testo AI è disabilitata) | `audiobook_app.py` | 115 |
| `ABM_LLM_MODEL` | `"deepseek-chat"` | `audiobook_app.py` | 116 |
| `ABM_MAX_CONCURRENT_LLM_PER_CLIENT` | `1` | `audiobook_app.py` | 163 |
| `ABM_GOOGLE_CREDENTIALS_FILE` | `""` (vuoto, oppure path al file JSON service account Google Cloud) — usato dal backend Vertex AI del motore Gemini TTS (e dalla traduzione libro via Vertex) quando `ABM_GEMINI_BACKEND` risolve a `vertex`. | `gemini_tts.py` | 221 |
| `GOOGLE_APPLICATION_CREDENTIALS` | `""` (alternativa standard Google SDK al parametro sopra; valorizzata anche automaticamente a partire da `ABM_GOOGLE_CREDENTIALS_FILE`) | `gemini_tts.py` | 2202 |
| `ABM_PAYPAL_CLIENT_ID` | `""` (PayPal REST API client ID per pagamenti e abbonamenti; con auto-strip whitespace) | `payment.py` | 42 |
| `ABM_PAYPAL_SECRET` | `""` (PayPal REST API secret; con auto-strip whitespace) | `payment.py` | 43 |
| `ABM_PAYPAL_MODE` | `"sandbox"` (sandbox\|live; obbligatoria se c'e' il client id) | `payment.py` | 47 |
| `ABM_LLM_RATE_EUR_PER_MCHAR` | `1.10` (EUR per 1M char input, include markup + fee PayPal) | `audiobook_app.py` | 119 |
| `ABM_LLM_FREE_THRESHOLD_EUR` | `0.50` (EUR sotto i quali l'ottimizzazione è gratuita e liberamente testabile) | `audiobook_app.py` | 120 |
| `ABM_LLM_MIN_COST_EUR` | `1.0` (floor EUR sull'importo dovuto per l'ottimizzazione AI **standalone**, applicato solo quando la stima supera `ABM_LLM_FREE_THRESHOLD_EUR`; sotto soglia resta gratis; non si applica alla quota LLM dei pagamenti combinati con voci PREMIUM) | `payment.py` | 58–62 |
| `ABM_LLM_COST_USD_PER_MTOK` | `0.18` (Costo provider LLM per l'ottimizzazione AI del testo — parametro **unico blended in USD** per 1M token TOTALI prompt+completion; assorbe mix input/output e token in cache; convertito in EUR con `ABM_GEMINI_USD_EUR_RATE`; base costo audit /admin/audit-premium) | `payment.py` | 68–69 |
| `ABM_FREE_QUOTA_EUR_PER_MONTH` | `2.00` (quota gratuita cumulativa per client, € di listino non fatturato per mese solare, sulle voci PREMIUM; `0` disattiva la feature. **Chiave di addebito** `free_quota.charge_key(job_id, voce, capitoli)` = `job_id:<sha1 12 hex di voce|indici capitoli>`, cioè **una generazione**: il retry della stessa generazione è idempotente, un capitolo diverso o un'altra voce sullo stesso job consumano di nuovo. Fino al 21/09/2026 la chiave era il solo `job_id` e un libro da 5 € è stato letto gratis un capitolo per volta sullo stesso job (53 generazioni via `/api/reset_to_chapters`, incidente `Zur1gsLrTEaQjtdTPa7LLg`). La chiave consumata resta in `job["free_quota_key"]` e nel descrittore pending (`free_quota_key`) per il recovery; descrittori più vecchi ripiegano sul `job_id` nudo, che è la chiave con cui hanno addebitato. **Identità** (dal 28/10/2026, `free_quota.who`): ogni consumo va sul cid canonico, sull'email dell'account della sessione (`mail:<hash>`, la stessa chiave della quota voci standard) e sulla rete della connessione (`net:<hash>`, vedi `ABM_FREE_QUOTA_NET_KEY`); la decisione guarda la chiave applicata più consumata) | `free_quota.py` | `charge_key`, `who` (95), `decision` (264) |
| `ABM_FREE_QUOTA_NET_KEY` | `observe` (chiave di rete della quota gratuita PREMIUM: `off` non la calcola né la addebita; `observe` la addebita e la confronta con il limite senza negare nulla, e `_free_quota_log` scrive `[net X€: would charge]` sui job che con `on` sarebbero stati a pagamento; `on` la applica: un cookie nuovo su una connessione che ha già finito i 2 € paga il minimo, il 402 e la stima dicono solo che il credito è finito (testo `free_quota_exhausted`), non quale chiave l'ha finito: `quota_key` resta nel log. Fino al 29/10/2026 portavano `quota_scope: network` e la nota «accedi con il tuo account», che indicava la via per aggirare la rete con un account nuovo. Rete = IPv4 esatto o /64 IPv6 (`client_identity.network_of`), hash salato nella forma di `_hash_ip`; IP fissato sul job all'analyze (`job["client_ip"]`), ripiego sull'IP della richiesta. Esclusi dalla rete solo chi è connesso con un abbonamento pagato in vigore (`routes_account.current_account_is_subscriber`, non i piani regalati) e l'app con un device push registrato (`_has_fresh_device`); l'account gratuito conta sia l'account (`mail:`) sia la rete. Dal 29/10/2026: in `observe` i 51 `would charge` delle prime 22 ore erano tutti dello stesso lettore (IP fisso, 5 cid nuovi, 7,74 € sulla rete), che aveva già tre account gratuiti su caselle diverse. Il recovery decide sul solo cid: la generazione ha già addebitato tutte le chiavi. Nato dall'abuso del 25-28/10/2026: un romanzo letto con flash31 in circa 84 pezzi su 7 cid ruotati a quota esaurita, ~10,4 € di listino gratis; la simulazione su ottobre (365 consumi, 74 cid) ferma con `on` 70 job, tutti suoi, nessun altro cliente. Prima di `on`: `zgrep -h "would charge" /var/log/syslog*` per una settimana; valore sconosciuto = `observe`) | `free_quota.py` | `net_mode` (64) |
| `ABM_FREE_QUOTA_TITLE_LINK` | `on` (quota gratuita PREMIUM condivisa fra cookie che leggono gli stessi titoli, `quota_links.py`, dal 20/12/2026: una guida in 64 EPUB letta gratis in 148 job con 8 cookie su 11 IP. Due cid che nella finestra hanno letto gratis almeno `ABM_FREE_QUOTA_TITLE_MIN` titoli uguali con la stessa voce si collegano, in modo transitivo, per 31 giorni dall'ultimo titolo in comune (`LINK_DAYS`), e la quota conta la somma dei loro consumi del mese. `observe`: si collegano e compaiono nel digest admin, nessuno viene negato, `_free_quota_log` scrive `[titoli X€: would charge]`. `off`: niente. Titolo = nome del file senza estensione, accenti, punteggiatura e suffissi di copia; i nomi generici («Chapter 3», «test», numeri) non contano. Esenti abbonati paganti e app con device, come per la rete. Nel log `key=title`; al client solo `free_quota_exhausted`. File `_free_quota_links.json`, solo hash salati con `ABM_IP_SALT`: cambiare il salt azzera i confronti) | `quota_links.py` `mode()` |
| `ABM_FREE_QUOTA_TITLE_DAYS` | `14` (giorni entro cui due letture gratuite dello stesso titolo contano insieme; minimo 1) | `quota_links.py` `window_days()` |
| `ABM_FREE_QUOTA_TITLE_MIN` | `2` (titoli uguali che collegano due cid; minimo 1) | `quota_links.py` `min_titles()` |
| `ABM_FREE_QUOTA_TITLE_BLOCK_DAYS` | `30` (blocco della gratuità PREMIUM per un gruppo collegato che supera la quota comune, anche col credito del mese nuovo; parte dal primo rifiuto, stima compresa, e non si allunga; lo eredita il cookie nuovo che si collega. A pagamento si legge come sempre. `0` = nessun blocco, resta la somma del mese. Sblocco: `POST /admin/api/quota_links/clear/<cid>` con `X-Admin-Token`) | `quota_links.py` `block_days()` |
| `ABM_PREMIUM_MIN_COST_EUR` | `0.50` (importo minimo addebitato a un job PREMIUM quando la quota gratuita mensile è esaurita) | `free_quota.py` | 168 |
| `ABM_FREE_TTS_QUOTA_CHARS_PER_MONTH` | `10000000` (quota mensile per client di caratteri sintetizzati con le voci STANDARD; oltre, ogni nuovo libro parte solo dopo il gate email; `0` disattiva la feature). **Prod: 3000000 dal drop-in del 22/10/2026 sera** (circa 55 ore di ascolto al mese) | `free_tts_quota.py` | 52 |
| `ABM_FREE_TTS_CAP_CHARS_PER_MONTH` | `25000000` (tetto DURO mensile sulle voci STANDARD: nessun ack lo supera, `402 free_tts_cap_reached`; contato su cid canonico e su hash dell'email del gate; `0` disattiva il cap). **Prod: 5000000 dal drop-in del 22/10/2026 sera**, per il rallentamento di edge-tts: simulato sugli 8.313 libri edge dall'11/10, ferma il 13,5% dei libri e il 20,7% dei caratteri e porta i libri in sintesi del 22/10 da 40,9 a 32,7 di media | `free_tts_quota.py` | 71 |
| `ABM_FREE_TTS_QUOTA_APP_PUSH_ACK` | `1` (l'app mobile supera il gate quota **senza email** se ha un device push registrato: la consegna la garantisce la notifica. `0`/`false`/`off` riporta l'app al gate email come il web) | `audiobook_app.py` | 2605 |
| `ABM_QUOTA_DEVICE_MAX_AGE_DAYS` | `90` (età massima della registrazione del device push perché valga come ack del gate quota; `0` = nessun limite di età) | `audiobook_app.py` | 2579 |
| `ABM_OUTPUT_REUSE` | `1` (riuso dell'output di una generazione identica — stesso client, testo, voce, rate, formato, opzioni parentesi — gia' consegnata e ancora su disco; `0`/`false`/`off` disattiva) | `output_reuse.py` | 54 |
| `ABM_ADMIN_POWER_USER_JOBS_PER_DAY` | `5` (soglia di avvii a voce STANDARD nelle ultime 24h oltre cui un client compare nella sezione "Power user" del digest admin; `0` disattiva la sezione) | `audiobook_app.py` | 3952 |
| `ABM_VOUCHER_EXPIRY_DAYS` | `180` (giorni validità buono rimborso, = 6 mesi) | `audiobook_app.py` | 110 |
| `ABM_VOUCHER_BONUS_PERCENT` | `10` (% maggiorazione buono vs pagamento originale) | `audiobook_app.py` | 111 |
| `ABM_PAYMENT_RETENTION_DAYS` | `730` (24 mesi retention dati pagamento GDPR/fiscale) | `audiobook_app.py` | 112 |
| `ABM_COST_AUDIT_KEEP_MONTHS` | `48` (mesi di file `gemini_cost_audit_*`, `translation_cost_audit_*`, `optimization_cost_audit_*` conservati: 4 anni, uso fiscale; `0` = mai purgare. Purge giornaliera da `jsonl_audit.purge_all()` nel campionatore del carico) | `jsonl_audit.py` | 40 |
| `ABM_AUDIT_KEEP_MONTHS` | `6` (mesi conservati per gli audit dei judge `*_judge_audit_*`/`voice_language_audit_*`, `llm_leak_audit_*` e `voxcpm_code_tagliate_*`; `0` = mai. Stessa purge giornaliera; i judge non purgano senza `ABM_DATA_DIR`) | `jsonl_audit.py` | 45 |
| `ABM_AUTO_REFUND_UNUSED_CAPTURES` | `true` (se un capture PayPal viene incassato ma MAI consumato — `used=False`, es. avvio traduzione non partito per redirect mobile — e il job viene smaltito, emette automaticamente un voucher di rimborso all'email del pagante. Se `false`: marca solo `needs_manual_refund` e lascia all'admin il rimborso PayPal manuale) | `payment.py` | 64–66 |
| `ABM_UNUSED_CAPTURE_MIN_AGE_SEC` | `1800` (30 min; età minima di un capture non consumato prima di considerarlo abbandonato per detection/alert/auto-refund — evita di toccare un capture appena fatto ancora in attesa che parta `/api/translate`) | `payment.py` | 70–71 |
| `ABM_PRICE_LOCK_TTL_SEC` | `1800` (30 min; validità del **price lock**: l'importo quotato alla creazione dell'ordine PayPal resta il dovuto alla conferma, invece del ricalcolo live. Serve perché la stima TTS PREMIUM dipende da una media mobile empirica (`gemini_tts_rate_log.json`) che si muove fra pagamento e conferma: una deriva > 0,05 € mandava in 402 `invalid_payment` un utente già pagante, lasciando la capture orfana fino al purge "stale analyzed" → rimborso manuale. Il lock è registrato per `order_id` insieme alla firma degli input di prezzo — voce, capitoli, velocità, lingua, AI on/off e, dalla v3.156.0, parentesi lette se diverse dal default — e non si applica se uno di questi cambia. Oltre il TTL si torna al ricalcolo live. Incidente 21/08/2026, job `N-RUN2qrc2blK82lRX_NdA`: 5,86 € pagati vs 6,00 € pretesi 40 s dopo) | `audiobook_app.py` | 1069 |
| `ABM_QUOTE_LOCK_TTL_SEC` | `1800` (30 min; validità del **quote lock**: l'importo mostrato da `/api/combined_estimate` resta il prezzo esigibile alla creazione dell'ordine PayPal e sui path voucher/`/api/generate`/`/api/optimize`. Copre il tratto *stima → pagamento*, dove il price lock (`ABM_PRICE_LOCK_TTL_SEC`) non arriva ancora: la media mobile empirica si muove anche solo perché l'utente ascolta un'anteprima voce fra il preventivo e il click su PayPal, e il ricalcolo live rispondeva `400 amount mismatch`. Registrato per firma degli input di prezzo (voce, capitoli, velocità, lingua, AI on/off e, dalla v3.156.0, parentesi lette se diverse dal default), max 8 per job; se la firma cambia o il TTL scade il server risponde `409 price_changed` e il client ri-quota e aggiorna la modale. Incidente 30/08/2026, utente DE: `amount mismatch (server=24.58, client=24.1)` ricorrente dal commit `933caa6`, che ha raggruppato i campioni per (lingua, voce, velocità) rendendo il rate delle lingue meno frequentate molto più mobile) | `audiobook_app.py` | 1170 |
| `ABM_PAYPAL_UNFUNDED_PENDING_REASONS` | `ECHECK,TRANSACTION_APPROVED_AWAITING_FUNDING,INTERNATIONAL_WITHDRAWAL,RECEIVING_PREFERENCE_MANDATES_MANUAL_ACTION,UNILATERAL,VERIFICATION_REQUIRED` (CSV dei `status_details.reason` PayPal che, su una capture con status `PENDING`, indicano fondi **non trasferiti**: la capture viene rifiutata e il servizio non erogato. I `PENDING` con reason non in lista — es. `PENDING_REVIEW`, revisione antifrode — restano accettati e vengono loggati come `WARN capture PENDING accettata`) | `payment.py` | 277–291 |
| `ABM_PAYPAL_IMMEDIATE_PAYMENT` | `1` (gate **preventivo** sugli strumenti a compensazione differita: aggiunge `application_context.payment_method = {payer_selected: PAYPAL, payee_preferred: IMMEDIATE_PAYMENT_REQUIRED}` alla creazione dell'ordine, così PayPal non consente al pagante di completare il checkout con eCheck/addebito bancario. Complementare al filtro sul `payment_status` alla capture (`ABM_PAYPAL_UNFUNDED_PENDING_REASONS`), che resta come rete di sicurezza. `0\|false\|no\|off` per disattivarlo senza deploy se PayPal rifiutasse la preferenza per un account/paese specifico) | `payment.py` | 293–299 |
| `ABM_JOB_RETENTION_SEC` | `64800` (18 ore, retention elaborazioni completate e token download per voci standard) | `audiobook_app.py` | 300 |
| `ABM_GEMINI_JOB_RETENTION_SEC` | `172800` (48 ore, retention estesa per job con voci PREMIUM/Gemini — token download e cleanup loop usano questo valore quando `voice` è PREMIUM (`gemini:`, `speechify:`, `voxcpm:` — `voice_utils.is_premium_voice`, dalla v3.75.0; prima solo `gemini:`) o il token ha `is_gemini=True` (flag storico: significa "retention PREMIUM"). **Protezione no-download**: se un job/token PREMIUM non risulta mai scaricato (`job["downloaded_at"]` e `token_info["downloaded_at"]` entrambi vuoti) la retention effettiva è raddoppiata via `GEMINI_NO_DOWNLOAD_RETENTION_MULTIPLIER=2`, default 96h — vedi `_effective_retention_for_job` / `_effective_retention_for_token_info` in `audiobook_app.py`) | `audiobook_app.py` | 301 |
| `ABM_RECOVER_ENABLED` | `1` (abilita il recupero al boot dei job **batch** interrotti da un riavvio/deploy; `0\|false\|no\|off` per disabilitare). Letto in `_recover_orphan_jobs()`. | `audiobook_app.py` | — |
| `ABM_RECOVER_MAX_ATTEMPTS` | `2` (tentativi di recupero per job prima del fallback = rimborso secondo policy + mail "interrotto" + `state=failed`). Il contatore è persistito su disco **prima** di rilanciare (crash-safe) e azzerato al primo capitolo completato di un job recuperato. Dal 19/11/2026 (v3.201.0) sale **solo dopo un arresto non pulito** (crash, OOM, kill): su SIGTERM (deploy, `systemctl restart/stop`, reboot) `pending_jobs.install_clean_shutdown_hook` scrive `_clean_shutdown.json` nella data dir e il boot successivo lo consuma senza contare il tentativo. | `recovery.py`, `pending_jobs.py` | — |
| Descrittore recover — campi lingua | `_build_job_descriptor()` persiste `lang`, `opt_lang`, `gen_lang`, `browser_lang`, `platform`, `gemini_accent`; `_reenqueue_orphan()` li ripristina nel job ricostruito. Senza, il recovery post-restart perdeva la lingua e `run_optimization` cadeva sul default hardcoded `"it"` (prompt LLM italiano su libro di altra lingua) e `_audit_language` degradava accento/rate-sample Gemini. Fix v3.35.0 (incidente `kd8XQj6WWdrZJt1_z0VMPQ`: prompt `it` su libro `es` dopo restart alle 12:15). | `audiobook_app.py` | — |
| `ABM_ACCOUNT_ENABLE` | `"1"` (account opzionale con magic link; `0` = bottone, route `/auth/*`, `/account` e API rispondono 404) | `accounts.py` | 21 |
| `ABM_ACCOUNT_SESSION_DAYS` | `90` (durata sessione, rolling: rinnovata a ogni richiesta se l'ultimo tocco risale a più di 1 h) | `accounts.py` | 22 |
| `ABM_ACCOUNT_CODE_TTL_MIN` | `10` (validità del link/codice di login e di cancellazione) | `accounts.py` | 23 |
| `ABM_ACCOUNT_CODE_MAX_ATTEMPTS` | `5` (tentativi sul codice a 6 cifre prima del blocco: serve un nuovo codice) | `accounts.py` | 24 |
| `ABM_ACCOUNT_HISTORY_MONTHS` | `24` (retention dello storico per account free e per account a pagamento dopo la grace) | `accounts.py` | 25 |
| `ABM_ACCOUNT_GRACE_DAYS` | `90` (grace dopo la disdetta di un piano a pagamento prima che scatti la retention free) | `accounts.py` | 26 |
| `ABM_PLAN_FREE_MB` | `512` (MiB di archivio del piano gratuito, concessi col consenso ai termini del piano; un account senza consenso e senza regalo attivo ha quota 0). Letta a ogni chiamata. Ingresso in archivio ogni `cleanup.ARCHIVE_SWEEP_INTERVAL_SEC` (300 s), job oltre quota rivalutato dopo `ARCHIVE_OVER_QUOTA_RETRY_SEC` (3600 s); token archiviati con retention `accounts.ARCHIVE_RETENTION_SEC` (100 anni) | `accounts.py` (`plan_quota_bytes`, `_PLAN_QUOTAS`) | 937 |
| `ABM_PLAN_SUB5_GB` | `7` (GiB di archivio del piano di spazio `sub_5`, 5 €/mese, venduto o regalato dall'admin; era 5 fino alla v3.244; letta a ogni chiamata) | `accounts.py` (`plan_quota_bytes`, `_PLAN_QUOTAS`) | 938 |
| `ABM_PLAN_SUB10_GB` | `15` (GiB di archivio del piano di spazio `sub_10`, 10 €/mese, venduto o regalato dall'admin; era 10 fino alla v3.244; letta a ogni chiamata) | `accounts.py` (`plan_quota_bytes`, `_PLAN_QUOTAS`) | 939 |
| `ABM_PLAN_SUB50_GB` | `50` (GiB di archivio del piano di spazio `sub_50`, venduto o regalato dall'admin; letta a ogni chiamata) | `accounts.py` (`plan_quota_bytes`, `_PLAN_QUOTAS`) | 972 |
| `ABM_ARCHIVE_GRACE_DAYS` | **Rimossa** (`30`): non governa più nessun comportamento a regime. La legge una sola volta la migrazione dei dati `accounts_plans_v2_data`, per decidere quali vecchi archivi revocati erano ancora in grazia. Piani e quote vivono in `ABM_PLAN_*` | `accounts.py` (`_migrate_plans_v2_data`) | 254 |
| `ABM_ARCHIVE_ITEM_MAX_BYTES` | `4294967296` (4 GiB: tetto per singolo libro caricato dall'app nell'archivio, un PUT presigned R2 regge 5 GB; oltre -> 413 `too_large`). Libri dell'app sotto `user_archive/<account_id>/<item_id>.<ext>` (prefisso riservato in `storage_backend._PROTECTED_ROOTS` e `cleanup._RESERVED_DATA_DIRS`); upload prenotati e mai chiusi rimossi dopo `user_archive.PENDING_TTL_SEC` (24 h); sweep (upload pending, libri degli account cancellati e deduplica dei caricamenti; mai libri di account vivi) ogni `user_archive.SWEEP_INTERVAL_SEC` (3600 s); quota unica job + libri dell'app (`accounts.archive_usage`) | `user_archive.py` (`max_item_bytes`) | — |
| `ABM_ARCHIVE_UPLOAD_TTL_SEC` | `21600` (validita' dell'URL presigned PUT con cui l'app carica un libro nell'archivio; minimo 300) | `user_archive.py` (`upload_ttl_sec`) | — |
| `ABM_ARCHIVE_TOLERANCE_DAYS` | `15` (minimo 1; giorni di tolleranza sull'eccedenza dell'archivio: regalo scaduto, consenso ritirato o libri oltre il piano. Il primo giro con archivio oltre quota manda l'email con i libri piu' vecchi che saranno tolti e apre la tolleranza (`accounts.archive_over_since`); senza email partita la tolleranza non si apre e non si cancella niente (unica eccezione: gli account migrati da `accounts_plans_v2_data` con la vecchia grazia gia' scaduta, che si svuotano al primo giro senza una nuova email perche' la vecchia regola aveva gia' annunciato la cancellazione: la migrazione li porta a stadio 2 con `archive_over_since` gia' scaduto e `archive_notice_ids` NULL, quindi non c'e' elenco da confrontare). A scadenza, se e' ancora oltre quota, si tolgono i libri piu' vecchi (job: perde la protezione e i file tornano alla retention ordinaria; libro dell'app: cancellato da R2 e poi dal DB), non uno di piu' di quelli che servono a rientrare; al primo errore si ferma e riprova al giro dopo. Rientrando nella quota la tolleranza si chiude da sola. La scadenza si ricalcola a ogni giro da `archive_over_since` + il valore corrente: abbassare `ABM_ARCHIVE_TOLERANCE_DAYS` accorcia anche le tolleranze gia' aperte (alzarlo le allunga). La colonna `accounts.archive_notice_ids` (array JSON delle chiavi `job:<id>`/`item:<id>` dei libri dell'ultima email di avviso, riavvio o promemoria, tutto il piano compresi i libri che l'email conta solo sotto "…e altri N"; NULL = niente da confrontare, e' lo stato migrato; un JSON illeggibile o con elementi che non sono stringhe vale invece come insieme vuoto, quindi fa partire un nuovo avviso e non uno sfratto, e si registra come WARNING) vincola lo sfratto a quello che l'ultima email ha elencato: se a tolleranza aperta il piano ricalcolato contiene un libro non elencato (quota scesa, archivio cresciuto, libro elencato tolto dall'utente, upload chiuso) parte un nuovo avviso con elenco e scadenza ricalcolati (`archive_over_since` = adesso, stadio 1, chiavi aggiornate) e finche' non e' partito non si cancella niente, nemmeno oltre la vecchia scadenza; il promemoria restringe l'insieme a quello che elenca e un piano che resta dentro l'insieme non fa partire niente, quindi riattivare e ritirare il consenso non allunga la finestra; un account che resta oltre quota dopo aver tolto tutto il piano (upload ancora aperti) non perde altro senza un nuovo avviso. Giro orario `archive_tolerance.SWEEP_INTERVAL_SEC` (3600 s) dal loop di cleanup, con al massimo `archive_tolerance.MAX_NOTICES_PER_SWEEP` (20) email per giro (avvisi, riavvii e promemoria; contano anche i tentativi falliti): gli account oltre il tetto aspettano il giro dopo senza cambiare stato, con una riga di log e la chiave `deferred` nel risultato (gli sfratti che non richiedono email procedono). L'ordine degli account ruota: un cursore in memoria (`archive_tolerance._sweep_state["cursor"]`, azzerato al riavvio) ricorda l'ultimo account che ha preso un posto, anche con invio fallito, e il giro dopo riparte dall'account successivo, cosi' un account la cui email fallisce sempre non fa mai morire di fame gli altri; l'email elenca al massimo `email_service.ARCHIVE_MAIL_MAX_BOOKS` (30) libri, poi "…e altri N") | `accounts.py` (`archive_tolerance_days`), `archive_tolerance.py` (`sweep`, `MAX_NOTICES_PER_SWEEP`) | 1025 |
| `ABM_ARCHIVE_TOLERANCE_REMIND_DAYS` | `3` (minimo 0; promemoria, una sola volta, negli ultimi giorni della tolleranza: parte dal giro in cui mancano al massimo questi giorni alla scadenza; 0 = nessun promemoria. Se l'invio fallisce si riprova al giro dopo) | `accounts.py` (`archive_tolerance_remind_days`) | 1031 |
| `ABM_REVIEW_EMAIL` | `""` (email dell'account demo per i revisori di Play Console / App Review: per il login di questa email il codice è `ABM_REVIEW_CODE` e non parte nessuna email; la cancellazione account resta col codice casuale) | `accounts.py` | 31 |
| `ABM_REVIEW_CODE` | `""` (codice fisso a 6 cifre dell'account demo; vuoto o non di 6 cifre = funzione spenta) | `accounts.py` | 32 |
| `ABM_TYPESAFE_API_KEY` | `""` (vuoto; chiave del servizio di giudizi semantici tipizzati. Assente = `semantic_judge.is_available()` False e ogni chiamante ripiega sull'euristica/LLM che aveva prima) | `semantic_judge.py` | 75–76 |
| `ABM_TYPESAFE_ENABLE` | `1` (kill-switch: `0\|false\|no\|off` spegne tutti i giudizi semantici **anche con la chiave presente**, senza deploy) | `semantic_judge.py` | 79–82 |
| `ABM_TYPESAFE_MODEL` | `""` (vuoto = modello di default dell'SDK) | `semantic_judge.py` | 113 |
| `ABM_TYPESAFE_TIMEOUT` | `15.0` (secondi per richiesta) | `semantic_judge.py` | 47, 90–91 |
| `ABM_TYPESAFE_RETRIES` | `1` (ritentativi su 429/529/errori di rete, con backoff gestito dall'SDK: non si riscrive il ciclo a mano come in `community_moderator`/`abuse_watch`) | `semantic_judge.py` | 48, 103 |
| `ABM_MODERATION_MIN_SPAM` | `0.70` (soglia di rifiuto del commento community per promozione/spam) | `community_moderator.py` | 130–142 |
| `ABM_MODERATION_MIN_PROFANITY` | `0.70` (turpiloquio o insulti) | `community_moderator.py` | 130–142 |
| `ABM_MODERATION_MIN_THREAT` | `0.60` (minacce, violenza, molestie; piu' bassa delle altre perche' il falso negativo costa piu' del falso positivo) | `community_moderator.py` | 130–142 |
| `ABM_MODERATION_MIN_SEXUAL` | `0.70` (contenuto sessuale esplicito) | `community_moderator.py` | 130–142 |
| `ABM_MODERATION_MIN_GIBBERISH` | `0.90` (testo privo di significato; la piu' alta: un rifiuto sbagliato qui colpisce le recensioni vere brevissime — «top!», «👌» — che alimentano i rich snippet di `seo_reviews`) | `community_moderator.py` | 130–142 |
| `ABM_PAREN_STRIP_MAX_CHARS` | `400` (lunghezza massima, in caratteri e parentesi comprese, di uno span tondo o quadro che `text_reflow._strip_parenthetical` toglie quando la lettura delle parentesi e' spenta. Si misura sul testo di partenza, contando anche le coppie interne gia' tolte. Uno span piu' lungo, o che contiene una riga vuota, resta nel testo parentesi comprese: non e' un inciso ma una parentesi OCR spaiata che la regex chiuderebbe molto piu' avanti (incidente 25/10/2026: meta' libro fatturata e non letta). `0` o negativo toglie il limite di lunghezza; il criterio della riga vuota resta. Letta a ogni chiamata, dalla v3.155.0. Dalla v3.156.0 decide anche il prezzo PREMIUM: `text_reflow.drop_parenthetical` serve sia lo strip della voce sia `pricing_common.billable_text`, che fattura solo il testo letto) | `text_reflow.py` | 274-311 |
| `READ_ROUND_PARENS_DEFAULT` / `READ_SQUARE_BRACKETS_DEFAULT` (costanti) | `False` / `False` (dal 17/12/2026, v3.228.0: se il client non manda `read_round_parens` / `read_square_brackets` — app mobile, API dirette — tonde e quadre si tolgono, come la casella del sito, ora non spuntata per entrambe; un passaggio lungo tra parentesi si legge comunque, vedi `ABM_PAREN_STRIP_MAX_CHARS`. Dal 03/12/2026, v3.215.0, al 17/12 le tonde si leggevano. Valgono per anteprima, stima, prezzo, piano, descrittore del recovery e snapshot .abm via `text_reflow.paren_strip_flags` / `reads_round_parens` / `reads_square_brackets`; i valori stringa `0`/`false`/`no`/`off` contano come falso. Il sito manda sempre entrambe le scelte esplicite, anche l'anteprima. Prima del 03/12 il default era togliere entrambe) | `text_reflow.py` | — |
| `ABM_TEXT_COVERAGE_ALERT_PCT` | `85` (soglia, in percento, sotto la quale i caratteri del piano TTS di un job PREMIUM sono troppo pochi rispetto a `chars_total` della stima del motore, cioe' ai caratteri quotati: `generation_engine._check_text_coverage`, chiamata in `run_generation` appena il piano e' pronto. Sotto soglia il job prosegue; restano la riga `TEXT DROP` nel log di servizio, l'evento `TEXT_DROP` nell'activity log (payload `plan=... billed=... pct=... engine=... opt=...` nella colonna voice, `detail` nel DB), i campi `chars_billed`/`plan_chars`/`text_coverage_pct`/`text_drop` nell'audit e la sezione «Testo fatturato e non letto» del digest admin (eventi delle ultime 24 h). Edge e job senza stima sono esclusi. Piano e stima divergono anche per normalizzazione, titoli letti e `pre_split`: la soglia lascia margine. `opt=1` segnala il testo ottimizzato, la cui stima puo' riferirsi al testo prima dell'LLM. Intervallo 0-100, `0` spegne di fatto l'avviso. Letta a ogni job, dalla v3.155.0; motivo: incidente 25/10/2026, 481k caratteri fatturati e 220k letti) | `generation_engine.py` | 5034-5052 |

---

## 2. Configurazione Flask

| Parametro | Valore | File | Riga |
|-----------|--------|------|------|
| `MAX_CONTENT_LENGTH` | da `ABM_MAX_UPLOAD_MB` (default `50` MB). Upload oltre il limite → `413` **JSON** `{"error":"file_too_large","max_mb":N}` via `@app.errorhandler(413)` (prima: pagina HTML Werkzeug → "JSON.parse: unexpected character" nel frontend). Il valore è anche iniettato nella pagina come `window.ABM_MAX_UPLOAD_MB` (`templates/index_page.py`, placeholder `__MAX_UPLOAD_MB__` in `html_tail.html`) per il pre-check dimensione file in `handleFile()` (`static/js/app/core.js`), che blocca l'upload lato client con messaggio i18n `err_file_too_large`. | `audiobook_app.py` | 242 |
| `ABM_MAX_TEXT_CHARS` | `1500000` (≈ 75-150 MB audio) — cap caratteri **standard** (edge-tts/Google) applicato ai capitoli **selezionati** in `/api/generate`, `/api/optimize` e `/api/optimize_estimate`; il libro viene analizzato e mostrato a prescindere dalla dimensione totale | `audiobook_app.py` | 319 |
| `ABM_MAX_GEMINI_TEXT_CHARS` | `800000` — cap caratteri **PREMIUM/Gemini**, più basso per allinearsi a costi/throughput Gemini TTS. Selezione via `_max_text_chars_for_voice(voice)` → applicato dagli stessi 3 endpoint quando `voice` inizia per `gemini:`. Il frontend riceve entrambi i cap nella risposta upload (`max_text_chars`, `max_gemini_text_chars`) e usa quello attivo in base al tab audio (Standard vs PREMIUM) per il controllo `tryGoToAudioSettings`. | `audiobook_app.py` | 320 |
| `ABM_LLM_OPT_GROWTH_TOLERANCE` | `0.05` (5%, accetta virgola decimale; clamp a ≥0) — tolleranza di crescita del testo dovuta all'**ottimizzazione AI**. Un libro entro il cap **prima** dell'ottimizzazione (precondizione garantita dal cap base in `/api/optimize` e `/api/optimize_estimate` sul testo originale) può superare il cap fino a questa frazione **dopo** l'espansione LLM ed essere comunque generato. Applicata via `_effective_max_text_chars(voice, job)` **solo** ai job `ai_optimized` nei check di generazione/pagamento (`/api/generate` cap generale + preflight Gemini, `/api/paypal_create_order_gemini`). Cap effettivo = `int(base × (1 + tolleranza))`. | `audiobook_app.py` | ~366 |

---

## 3. Costanti applicative principali (`audiobook_app.py`)

### 3.1 Percorsi e directory

| Parametro | Valore | File | Riga |
|-----------|--------|------|------|
| `SCRIPT_DIR` | `Path(__file__).parent.resolve()` | `audiobook_app.py` | 33 |
| `fileio.DEFAULT_DATA_DIR` | `/var/lib/audiobook-maker/data`: default di `ABM_DATA_DIR`, in un posto solo; ogni modulo lo prende da `fileio.data_dir()` (letto a ogni chiamata) | `fileio.py` | — |
| `UPLOAD_DIR` | `Path(_DATA_DIR)`, con `_DATA_DIR = str(fileio.data_dir())` | `audiobook_app.py` | 78 |
| `_TOKENS_FILE` | `UPLOAD_DIR / "_download_tokens.json"` | `audiobook_app.py` | 168 |
| `_CLIENT_EMAILS_FILE` | `UPLOAD_DIR / "_client_emails.json"` | `audiobook_app.py` | 905 |

### 3.2 Email e notifiche

| Parametro | Valore | File | Riga |
|-----------|--------|------|------|
| `SMTP_HOST` | da `ABM_SMTP_HOST` | `audiobook_app.py` | 102 |
| `SMTP_PORT` | da `ABM_SMTP_PORT` (int) | `audiobook_app.py` | 103 |
| `SMTP_USER` | da `ABM_SMTP_USER` | `audiobook_app.py` | 104 |
| `SMTP_PASS` | da `ABM_SMTP_PASS` | `audiobook_app.py` | 105 |
| `SMTP_FROM` | da `ABM_SMTP_FROM` o fallback | `audiobook_app.py` | 106 |
| `BASE_URL` | da `ABM_BASE_URL` (con rstrip) | `audiobook_app.py` | 107 |
| `EMAIL_FILE_RETENTION_SEC` | da `ABM_JOB_RETENTION_SEC` (default `64800` = 18 ore) — retention voci standard | `audiobook_app.py` | 311 |
| `GEMINI_FILE_RETENTION_SEC` | da `ABM_GEMINI_JOB_RETENTION_SEC` (default `172800` = 48 ore) — retention voci PREMIUM (Gemini, Speechify, VoxCPM) | `audiobook_app.py` | 312 |
| `ADMIN_EMAIL` | da `ABM_ADMIN_EMAIL` | `audiobook_app.py` | 114 |
| `ADMIN_DIGEST_INTERVAL_SEC` | `86400` (24 ore) | `audiobook_app.py` | 115 |
| `_client_emails` | `{}` dict `client_id → email`, persistito in `_client_emails.json`. Popolato da `/api/register_email`, letto da `gen._send_completion_email` come fallback se `job["notify_email"]` è vuoto | `audiobook_app.py` | 907 |
| `_client_emails_lock` | `threading.Lock()` per accesso thread-safe alla mappa | `audiobook_app.py` | 908 |

### 3.2.1 Fallback email cross-job

Quando un job completa senza `notify_email` registrato (es. UI del campo email non mostrata per errore JS),
il sistema cerca una email precedentemente associata allo stesso `client_id` nel file
`_client_emails.json`. Se trovata, la usa come fallback e invia comunque la notifica.
Il meccanismo è **difensivo**: copre scenari di fallimento UI preservando il consenso
esplicito (solo email già confermate in precedenza dallo stesso client).

File: `audiobook_app.py` funzioni `_load_client_emails()`, `_save_client_emails()`, `_lookup_client_email()`.
Consumato in `generation_engine.py:_send_completion_email()` e `run_generation()`.

### 3.3 Rate limiting e tracking client

| Parametro | Valore | File | Riga |
|-----------|--------|------|------|
| `MAX_CONCURRENT_PER_CLIENT` | da `ABM_MAX_CONCURRENT_PER_CLIENT` (default `2`); non applicato ai job premium (`generation_engine.is_premium_job`) | `audiobook_app.py` | 675 |
| `generation_engine.GEN_SLOT_WAIT_SEC` / `GEN_SLOT_POLL_SEC` | da `ABM_GEN_SLOT_WAIT_SEC` (default `900`) / `ABM_GEN_SLOT_POLL_SEC` (default `5`); usati da `_wait_gen_slot` | `generation_engine.py` | 124-125 |
| `MAX_CONCURRENT_LLM_PER_CLIENT` | da `ABM_MAX_CONCURRENT_LLM_PER_CLIENT` (default `1`) | `audiobook_app.py` | 152 |
| `MAX_CONCURRENT_GLOBAL` | da `ABM_MAX_CONCURRENT_GLOBAL` (default `6`) | `audiobook_app.py` | 896 |
| `assembly_queue.MAX_CONCURRENT_ASSEMBLY` | da `ABM_MAX_CONCURRENT_ASSEMBLY` (default `max(1, cpu_count() - 1)`) | `assembly_queue.py` | 50 |
| `assembly_queue.PRIORITY_NORMAL` / `PRIORITY_PREMIUM` | `0` / `10` (peso in coda di assembly; premium = voce Gemini/Speechify o job con pagamento incassato, vedi `generation_engine._assembly_priority`) | `assembly_queue.py` | 82-83 |
| `_CLIENT_COOKIE_NAME` | `"abm_cid"` | `audiobook_app.py` | 126 |
| `_CLIENT_COOKIE_MAX_AGE` | `31536000` (1 anno in secondi) | `audiobook_app.py` | 127 |
| `_ANALYZE_RL_PER_MIN` | `5` upload `/api/analyze` / IP / minuto (sliding window) | `audiobook_app.py` | — |
| `_ANALYZE_RL_PER_HOUR` | `30` upload `/api/analyze` / IP / ora | `audiobook_app.py` | — |
| `_PREVIEW_RL_PER_MIN` | `20` preview `/api/preview_audio` / IP / minuto | `audiobook_app.py` | — |
| `_PREVIEW_RL_PER_HOUR` | `200` preview `/api/preview_audio` / IP / ora | `audiobook_app.py` | — |
| `_SUPPORT_RL_PER_MIN` | `2` richieste `/api/support/contact` / IP / minuto | `audiobook_app.py` | 8478 |
| `_SUPPORT_RL_PER_HOUR` | `6` richieste `/api/support/contact` / IP / ora | `audiobook_app.py` | 8479 |
| `_DL_THROTTLE_SEC` | `30` secondi fra due richiedenti distinti dello stesso file sui link email (`/dl/<token>/*`, via `_send_file_throttled` senza `bypass_throttle`); entro la finestra il nuovo richiedente riceve la pagina di attesa (`429`). Richiedente = `client_identity.network_of(client_ip())` (IPv4 esatto, /64 per IPv6): la stessa rete ripassa sempre senza attesa ne' conteggio (`ratelimit.cooldown_counter(client=)`, dalla v3.166.5). Prima contava ogni GET senza Range: la webview di QQ Mail che interrompe dopo pochi KB e cede al download manager prendeva 429 (ticket 30/10/2026, job `Tb_iwIaa`) | `audiobook_app.py` | 1991 |
| `_DL_MAX_DOWNLOADS` | `5` richiedenti distinti per file (stato in memoria, si azzera al restart); il sesto riceve `410` e il file locale viene cancellato (`[throttle] Deleted ... after 5 downloads`), la copia cold no (`_check_cold_throttle`). Prima erano 5 GET qualsiasi, anche interrotte dallo stesso telefono | `audiobook_app.py` | 1992 |
| `metrics_store._KEEP_DAYS` | `400` giorni di retention dei contatori anonimi del funnel app→web (`_metrics.json`): le chiavi giorno piu' vecchie vengono potate a ogni incremento (prima il file cresceva per sempre) | `metrics_store.py` | — |
| `routes_pages._APP_OPEN_WINDOW_SEC` | `1800` secondi (cookie tecnico `abm_app_open`, path `/free-audiobooks`): entro la finestra le nuove richieste di una pagina del catalogo con `?app_platform=` dallo stesso dispositivo non contano come altra apertura dall'app (`catalog_open_from_app` di `metrics_store`, funnel admin); il tasto indietro della WebView richiede di nuovo la pagina d'ingresso | `routes_pages.py` | — |

Override env var: `ABM_ANALYZE_RL_PER_MIN`, `ABM_ANALYZE_RL_PER_HOUR`, `ABM_PREVIEW_RL_PER_MIN`, `ABM_PREVIEW_RL_PER_HOUR`, `ABM_SUPPORT_RL_PER_MIN`, `ABM_SUPPORT_RL_PER_HOUR`. Oltre soglia risponde `429` con `retry_after` in secondi.

Analisi in parallelo (`audiobook_app.py:3607`, dal 21/11/2026): `ABM_ANALYZE_MAX_PARALLEL` (default 3, minimo 1, costante di avvio) e' il numero di libri in parsing nello stesso momento; una richiesta aspetta uno slot al massimo 20 s (`_ANALYZE_SLOT_WAIT_SEC`), poi riceve `429` con `error_code: server_busy`. Il parsing tiene in RAM l'archivio espanso e il processo e' uno solo.

**Lettura del libro in un processo a parte** (`book_guard.py`, `book_parse_worker.py`, v3.253.0): ogni libro caricato, o riletto alla ripresa di un lavoro, si legge in un processo suo. Se supera un limite si ferma solo lui: il cliente legge `err_book_too_heavy` (`error_code: book_too_heavy`, 400), il file va in `<data_dir>/_heavy_books/<impronta>/` con `case.json` (pagine, memoria, tempo, motivo) e l'admin riceve un'email (`admin_notify_heavy_book`, attivita' `HEAVY_BOOK`). Lo stesso file e' respinto senza rileggerlo per 24 ore o fino alla versione successiva dell'app. Un lavoro in ripresa col libro respinto viene chiuso e, se pagato, rimborsato.

| Variabile | Default | Significato |
|---|---|---|
| `ABM_BOOK_ISOLATION` | `1` | `0` torna alla lettura dentro il processo dell'app, senza limiti |
| `ABM_BOOK_PARSE_MAX_MB` | `1200` (minimo 200) | Memoria di una lettura, swap compreso; ogni 0,1 s la controlla il padre, `RLIMIT_AS` (+1024 MB) ferma i salti improvvisi. Solo Linux |
| `ABM_BOOK_PARSE_TIMEOUT_SEC` | `600` | Durata massima di una lettura |
| `ABM_BOOK_MIN_AVAIL_MB` | `1500` | Con meno RAM libera un nuovo caricamento riceve `server_busy` (429); le riprese passano |

Costanti in `book_guard.py`: `KEEP_S` 30 giorni e `KEEP_MAX_MB` 1000 per i casi messi da parte (purge giornaliero e a ogni nuovo caso; i 30 giorni sono dichiarati nell'informativa privacy), `BLOCK_S` 24 ore, `EMAILS_PER_HOUR` 6, `MAX_RESULT_MB` 100.

Ultima rete, nella unit systemd di produzione: `MemoryMax=6500M`, `MemorySwapMax=1G`, `OOMPolicy=continue` (col default `stop` un solo processo figlio ucciso per memoria ferma tutto il servizio).

Limiti introdotti con l'audit di sicurezza del 21/11/2026 (costanti, non env): verifica del codice di accesso `routes_account.VERIFY_RL_IP_*` (10/min, 40/h per rete) e `VERIFY_RL_EMAIL_*` (5/min, 10/h per email); dispositivi delle voci campionate `routes_voice_clone.CLAIM_RL_IP` (5/min, 20/h), `CLAIM_RL_VOICE` (3/min, 6/h), `CONFIRM_RL_IP` (10/min, 30/h), `CONFIRM_RL_VOICE` (10/min, 20/h). `_ip_rl_check` conta un IPv6 per la sua /64. Copertine: `cover_utils.MAX_COVER_PIXELS` (25 MP, Pillow rifiuta oltre il doppio), `ABM_COVER_MAX_SIDE` 1400 px. Valuta delle capture PayPal: `payment.CAPTURE_CURRENCY` (`EUR`).

### 3.3.1 Sicurezza applicativa (CSRF, HSTS, archivi, MIME)

| Parametro | Valore default | Env var | File | Riga |
|-----------|----------------|---------|------|------|
| `ZIP_MAX_ENTRY_UNCOMPRESSED` | `200` MB per entry uncompressed | `ABM_ZIP_MAX_ENTRY_MB` | `secure_archive.py` | 16 |
| `ZIP_MAX_TOTAL_UNCOMPRESSED` | `500` MB totale uncompressed | `ABM_ZIP_MAX_TOTAL_MB` | `secure_archive.py` | 18 |
| `ZIP_MAX_COMPRESSION_RATIO` | `200` (uncompressed/compressed) | `ABM_ZIP_MAX_RATIO` | `secure_archive.py` | 20 |

- **CSRF**: `_csrf_protect()` before_request hook valida `Origin`/`Referer` su ogni `POST/PUT/PATCH/DELETE`. Richieste cross-site da browser bloccate con `403`. Richieste senza `Origin` e senza `Referer` (curl, mobile app) passano (CSRF richiede browser+cookie).
- **HSTS**: header `Strict-Transport-Security: max-age=31536000; includeSubDomains` aggiunto da `add_security_headers()` solo se `request.is_secure` (richiede TLS termination corretto via `ProxyFix`).
- **Zip-safety**: `secure_archive.py` centralizza protezione zip-slip (`safe_zip_path`), zip-bomb (`check_zip_bomb`) e XXE (`safe_xml_fromstring` via `defusedxml`). Applicato a parsing EPUB (`epub_to_tts.py`, `audio_utils.py`) e ABM (`generation_engine.py`). Override soglie via env var sopra. Errori sollevano `ZipSafetyError`.
- **MIME validation upload**: `/api/analyze` legge i primi 8 byte del file salvato e valida magic bytes contro l'estensione dichiarata (EPUB/ABM → `PK\x03\x04`, PDF → `%PDF-`, TXT → no NUL byte tranne BOM UTF-16). Bypass extension blacklist + protezione storage abuse.
- **CSV injection export**: `_csv_safe(val)` prefissa con apostrofo (`'`) qualunque cella che inizi con `= + - @ \t \r` per neutralizzare formula execution in Excel/LibreOffice. Applicato in `/admin/log-activity/export` (sia CSV fallback sia XLSX) per i campi user-controllabili (filename, voice, browser_lang, client_id, client_ip, last_op, events, sid).
- **Atomic JSON write**: `_payments.json`, `_vouchers.json`, `_download_tokens.json` scritti via tmpfile + `fsync` + `os.replace()` per evitare file corrotti su crash a metà write.
- **Legacy job warning**: `_check_job_ownership()` logga `[SECURITY-WARN] Legacy job senza client_id` quando un job pre-enforcement viene acceduto. Permette monitor della coorte legacy in vista di future restrizioni.

### 3.6.1 PayPal (pagamenti ottimizzazione LLM)

| Parametro | Valore | File | Riga |
|-----------|--------|------|------|
| `PAYPAL_API_BASE` | `https://api-m.sandbox.paypal.com` o `https://api-m.paypal.com` (auto da `ABM_PAYPAL_MODE`) | `audiobook_app.py` | 118 |
| `_paypal_token_cache` | Dict in-memory per cache OAuth2 token (`access_token`, `expires_at`) | `audiobook_app.py` | 126 |
| `_payments` | Dict in-memory `{order_id: {...}}` persistito su `_payments.json` | `audiobook_app.py` | — |
| `_vouchers` | Dict in-memory `{code: {...}}` persistito su `_vouchers.json` | `audiobook_app.py` | — |
| `_PAYMENTS_FILE` | `UPLOAD_DIR / "_payments.json"` | `audiobook_app.py` | 354 |
| `_VOUCHERS_FILE` | `UPLOAD_DIR / "_vouchers.json"` | `audiobook_app.py` | 355 |
| `_PAID_OPT_DONE_FILE` | `UPLOAD_DIR / "_paid_opt_done.json"` (tracking job pagati completati per recovery) | `audiobook_app.py` | 356 |

**Funzionamento pagamenti:**

- **Sotto soglia** (costo stimato ≤ `ABM_LLM_FREE_THRESHOLD_EUR`): l'ottimizzazione AI è **gratuita** e liberamente testabile (nessuna richiesta di pagamento).
- **Floor minimo** (`ABM_LLM_MIN_COST_EUR`, default €1): quando la stima supera la soglia gratuita, l'importo dovuto per l'ottimizzazione **standalone** è alzato ad almeno il minimo (`due = max(stima, ABM_LLM_MIN_COST_EUR)`). Il floor preserva il lato della soglia (un job free resta free) e vale per stima UI, ordine PayPal e consumo voucher. Non si applica alla quota LLM dei pagamenti combinati con voci PREMIUM. Implementazione: `payment._llm_apply_min_cost()`.
- **Sopra soglia**: l'utente deve utilizzare un buono (voucher) ottenuto tramite donazione al progetto. Il pagamento diretto PayPal nel frontend è stato disabilitato (v3.7.0) ma i route backend PayPal sono mantenuti per eventuale riattivazione futura.
- **Flusso PayPal (backend, disabilitato nel frontend)**: ordine creato con `intent=CAPTURE`, `currency_code=EUR`, `shipping_preference=NO_SHIPPING`, `user_action=PAY_NOW`, `Prefer: return=representation`; OAuth2 client_credentials con cache ~8h; capture idempotente (re-capture dello stesso `order_id` ritorna lo stesso `payment_token`).
- **Servizi del voucher** (`payment.VOUCHER_SERVICES`, default UI `VOUCHER_DEFAULT_SERVICES` = llm, translate, voxcpm, voice_clone): l'admin sceglie alla creazione i servizi pagabili (`llm`, `translate`, `voxcpm`, `flash31`, `flash38`, `speechify`, `fish`, `voice_clone`), salvati nel campo `services`. Senza campo (rimborsi automatici, voucher legacy) il voucher copre tutto. Controllo in `/api/voucher_validate` (reason `not_applicable`) e, fail-closed, in `_voucher_consume(service=...)`. Un voucher valido per un modello TTS paga anche l'ottimizzazione AI addebitata insieme alla sintesi (consumo combinato col solo servizio TTS).
- **Voucher refund (errore/cancel)**: se l'ottimizzazione fallisce o viene annullata dopo un pagamento con voucher, l'importo viene **ri-accreditato integralmente** sul voucher originale tramite `_voucher_refund()`. Se il pagamento era PayPal, viene emesso un nuovo buono pari all'importo pagato + `ABM_VOUCHER_BONUS_PERCENT`%.
- **Recovery avvio server**: `_recover_orphaned_voucher_charges()` eseguita allo startup controlla gli addebiti voucher delle ultime 2 ore; se il job_id non è più in memoria né tra i completati (`_paid_opt_done.json`), ri-accredita automaticamente l'importo. Copre il caso di crash/riavvio durante un'ottimizzazione a pagamento.
- **Saldo residuo (consumo parziale)**: ogni voucher ha un campo `remaining_eur` (inizializzato all'importo totale) che viene decrementato di `estimated_cost` ad ogni operazione. Il buono torna "USED" solo quando il saldo scende sotto 0.01 EUR; fino a quel momento conserva stato `PARTIAL` e può essere usato più volte fino a scadenza. Lo storico delle spese è in `uses[]` (`job_id`, `amount_eur`, `at`, `remaining_after`). Record legacy senza `remaining_eur` vengono letti in compat: `used=True` → residuo 0; altrimenti residuo = `amount_eur`. La revoca admin azzera `remaining_eur`.
- **Idempotenza capture**: `payment.capture_and_store_order(order_id)` acquisisce `_capture_lock` (global), verifica se il record esiste già (idempotency cache), altrimenti chiama PayPal API. 5+ thread concorrenti producono 1 sola chiamata API.
- **Amount reconciliation**: `_pending_orders` traccia in-memory `{order_id: amount_requested_eur, purpose, ts}` registrato in `_paypal_create_order`. Al capture, l'importo PayPal viene confrontato con il pending (tolerance 0.01 EUR); mismatch → `CaptureAmountMismatchError`. Difende contro tampering del cliente sull'importo. TTL pending: 1h (cleanup automatico).
- **Capture PENDING non finanziate (eCheck)**: una capture PayPal puo' tornare `status=PENDING`, cioè **denaro non ancora sul conto**. Poiché ABM eroga il servizio contestualmente al pagamento, i reason elencati in `ABM_PAYPAL_UNFUNDED_PENDING_REASONS` (default: `ECHECK` e affini) sollevano `payment.UnfundedCaptureError`: nessun `payment_token` emesso, HTTP 402 con `paypal_issue=UNFUNDED_PENDING` e `retryable=true` (il frontend riapre il checkout per un altro metodo). Il record resta in `_payments` con `pending_unfunded=True` — **non spendibile** come payment token, **non rimborsabile** in automatico e **non incassabile** da `settle_delivered_captures_for_job` (rimborsare o incassare denaro mai ricevuto sarebbe una seconda perdita) — visibile per la riconciliazione manuale. All'utente non viene mostrato il generico "rifiutato dalla banca" ma la chiave i18n dedicata `pay_paypal_unfunded` ("addebito bancario/eCheck non accettato: l'accredito richiede giorni e può essere annullato — paga con carta o saldo PayPal"). Incidente 2026-08: 4 eCheck respinti dalla banca del pagante dopo l'erogazione, €12,93 di servizio consegnato e mai incassato. Blocco complementare consigliato lato conto PayPal: *Impostazioni → Pagamenti → Preferenze di incasso → blocca pagamenti eCheck*.
- **Gate preventivo `IMMEDIATE_PAYMENT_REQUIRED`** (`ABM_PAYPAL_IMMEDIATE_PAYMENT`, default on): `_paypal_create_order` chiede a PayPal solo strumenti a compensazione immediata, così l'eCheck non è nemmeno selezionabile nel checkout e il caso sopra non si presenta. Il filtro sul `payment_status` alla capture resta attivo come rete di sicurezza (ordini creati prima del deploy, preferenza ignorata da PayPal per account/paese).
- **PayPal mode mandatory**: `ABM_PAYPAL_MODE` (`sandbox` | `live`) **obbligatorio** se `ABM_PAYPAL_CLIENT_ID` è settato. Module-level `RuntimeError` al boot se mancante o invalido. Difende contro deploy accidentale in sandbox in produzione.
- **Refund bonus disabilitato su cancel volontario**: `generation_engine._refund_job_payment(reason=...)` passa `apply_bonus=(reason != "cancel")` a `_create_voucher`. Cancel volontario → rimborso 1:1, NON bonus. Bonus +10% riservato a fallimenti piattaforma (errore/eccezione) per evitare abuso "cancel per bonus".
- **Ricevuta email**: inviata automaticamente post-capture al payer email PayPal.
- **GDPR**: dati pagamento conservati `ABM_PAYMENT_RETENTION_DAYS` giorni (default 24 mesi) per compliance fiscale.
- **Endpoint diagnostico**: `GET /api/paypal_debug_order/<order_id>` per ispezionare un ordine via API PayPal v2.

**Sicurezza voucher (hardening anti-forgery):**

| Parametro | Valore | File | Riga |
|-----------|--------|------|------|
| `VOUCHER_RL_PER_MIN` | `5` tentativi voucher_validate / IP / minuto | `payment.py` | 108 |
| `VOUCHER_RL_PER_HOUR` | `30` tentativi voucher_validate / IP / ora | `payment.py` | 109 |
| `VOUCHER_EMAIL_FAIL_LIMIT` | `10` fallimenti consecutivi per email prima del lockout | `payment.py` | 110 |
| `VOUCHER_EMAIL_LOCKOUT_SEC` | `900` (15 min di lockout email) | `payment.py` | 111 |
| `ABM_VOUCHER_GLOBAL_PER_MIN` | `100` tentativi/min TOTALI sul processo (safety net distributed scan) | `payment.py` | 115 |
| `ABM_VOUCHER_GLOBAL_PER_HOUR` | `1000` tentativi/ora TOTALI sul processo | `payment.py` | 116 |

- **Rate limit**: `/api/voucher_validate` protetto da sliding window per IP, per email (lockout temporaneo) e globale (burst cap). Oltre soglia risponde `429` con header `Retry-After` e `reason` (`rate_limit_ip_minute` | `rate_limit_ip_hour` | `email_locked` | `rate_limit_global_minute` | `rate_limit_global_hour`).
- **Log strutturato**: ogni tentativo genera un evento `VOUCHER_ATTEMPT` (o `VOUCHER_ATTEMPT_BLOCKED:<reason>`) nel log attività mensile, con IP, codice mascherato e outcome (`OK`, `NOT_FOUND`, `USED`, `EXPIRED`, `EMAIL_MISMATCH`, `MISSING_FIELDS`).
- **Schema voucher esteso**: ogni record ha `kind` (`refund` | `promo` | `gift`), `note` (≤500 char), `created_by` (`auto_refund` | `admin`). I voucher generati da CLI usano prefisso `PROMO-` o `GIFT-` per distinguerli a colpo d'occhio.
- **CLI amministrativa**: `scripts/admin_voucher.py` (zero superficie web) con sottocomandi `create`, `list`, `revoke`, `show`. Opera direttamente su `_vouchers.json` in `ABM_DATA_DIR` e logga ogni operazione in `voucher_admin.log`. Esempio: `python scripts/admin_voucher.py create --email user@ex.com --amount 2 --days 180 --kind promo --note "campagna lancio"`.
- **Guardia CLI «servizio acceso»**: l'app carica `_vouchers.json` in RAM **una sola volta all'avvio** e lo riscrive per intero a ogni `_save_vouchers()`. Una scrittura esterna a servizio acceso resta quindi invisibile al processo vivo (il voucher non compare in `/admin/vouchers`, viene **rifiutato** alla validazione del cliente) e viene **sovrascritta** al primo salvataggio dell'app. Per questo `create` e `revoke` della CLI rilevano il processo (`systemctl is-active` sull'unit, fallback `pgrep -f audiobook_app.py`) e **rifiutano** l'operazione con exit code `4`, rimandando alla UI web. Il rilevamento e' best-effort: se gli strumenti di sistema mancano (sviluppo su Windows) la scrittura passa. Override deliberato con `--force` (tracciato in `voucher_admin.log` come `FORCE`). Nome dell'unit systemd configurabile con `ABM_SERVICE_UNIT` (default `audiobook-maker.service`). `list` e `show` restano liberi: emettono solo una nota su stderr.
- **UI web admin** (`/admin/vouchers`): interfaccia grafica protetta da `ABM_ADMIN_TOKEN`. Se la env var è vuota l'endpoint risponde `404` (feature disabilitata). Il token viene validato lato server con `hmac.compare_digest` e trasmesso dal browser via header `X-Admin-Token` (memorizzato solo in `sessionStorage`). Operazioni esposte: creazione voucher (`POST /admin/api/vouchers`), elenco (`GET /admin/api/vouchers`), revoca (`POST /admin/api/vouchers/<code>/revoke`). Ogni operazione logga eventi `ADMIN_VOUCHER_CREATE:<kind>` / `ADMIN_VOUCHER_REVOKE`. `/admin/` è escluso da `robots.txt` (`noindex, nofollow` anche via header).

| Parametro env | Default | Scopo |
|---------------|---------|-------|
| `ABM_ADMIN_TOKEN` | *(vuoto → UI disabilitata)* | Token segreto per accedere a `/admin/vouchers` |
- **Gitignore**: `_vouchers.json`, `_payments.json`, `voucher_admin.log` esclusi esplicitamente da git per prevenire commit accidentali (in aggiunta a `data/`).

### 3.6.2 Traduzione libro

Parametri per la funzionalità di traduzione del testo del libro in un'altra lingua, gestita da `translation_core.py` (libreria condivisa tra CLI e web app) e `payment.py` (calcolo costo).

**Tariffe (web app + CLI)**

| Parametro | Valore default | File | Riga |
|-----------|----------------|------|------|
| `ABM_TRANSLATE_COST` | `3.0` (EUR per 1M caratteri input traduzione; accetta virgola decimale) | `payment.py` | 82–83 |
| `ABM_TRANSLATE_MIN_COST` | `0.5` (dal 25/11/2026, prima `1.5`; floor EUR sul totale dovuto, applicato quando si paga) | `payment.py` | (sezione traduzione) |
| `ABM_TRANSLATE_FREE_THRESHOLD_EUR` | `0.0` (dal 25/11/2026: nessuna traduzione e' gratis, ogni job paga almeno `ABM_TRANSLATE_MIN_COST`; > 0 = gratis fino a quella stima. Prima la soglia era `ABM_LLM_FREE_THRESHOLD_EUR`, condivisa con l'ottimizzazione) | `payment.py` | (sezione traduzione) |
| `ABM_TRANSLATE_COST_IN_EUR_PER_MTOK` | `0.28` (Costo LLM input EUR/1M token — base costo audit traduzioni) | `payment.py` | (dopo TRANSLATE_MIN_COST_EUR) |
| `ABM_TRANSLATE_COST_OUT_EUR_PER_MTOK` | `2.30` (Costo LLM output EUR/1M token — base costo audit traduzioni) | `payment.py` | (dopo TRANSLATE_MIN_COST_EUR) |
| `ABM_TRANSLATE_FALLBACK_COST_IN_EUR_PER_MTOK` / `ABM_TRANSLATE_FALLBACK_COST_OUT_EUR_PER_MTOK` | *(non impostate = tariffa blended `ABM_LLM_COST_USD_PER_MTOK` dell'ottimizzazione)* — costo audit dei chunk tradotti dal ripiego (`_translation_provider_cost_eur(..., role="fallback")`) | `payment.py` | (dopo TRANSLATE_COST_OUT) |

**Formula di pricing** (funzione `_estimate_translation_cost_eur` in `payment.py:187`, chiamata via `translation_estimate_for_job` con la lingua del libro `info.language`):

```
billable = chars × pricing_common.token_weight(lingua libro)
           (pricing_common.TRANSLATION_TOKEN_WEIGHT: ja/zh/ko 2.67, th 2.0 (tabella token TTS), ar 1.95, hi 1.65, ru/uk 1.3 (misurati sull'audit prod), latine e sconosciute 1.0; accetta anche i codici a tre lettere (jpn, zho, rus, hin, ara, tha, …) e zh_CN)
raw = billable / 1M × ABM_TRANSLATE_COST
      (+ billable / 1M × ABM_LLM_RATE_EUR_PER_MCHAR  se ottimizzazione AI attiva)
se ABM_TRANSLATE_FREE_THRESHOLD_EUR = 0 (default) → si paga sempre (chars > 0)
se ABM_TRANSLATE_FREE_THRESHOLD_EUR > 0 e raw ≤ soglia → gratis (due = 0)
quando si paga: due = max(raw, ABM_TRANSLATE_MIN_COST)
```

**Backend LLM (web app e CLI — `translation_core.py`)**

Provider per ruolo (dal 23/11/2026, v3.205.0): primario `ABM_TRANSLATE_<X>`, ripiego `ABM_TRANSLATE_FALLBACK_<X>`, stesso schema. Registro dei backend in `translation_core._BUILDERS`: `llm` (provider dell'ottimizzazione AI: `ABM_LLM_API_KEY`/`ABM_LLM_API_BASE`, client condiviso), `openai` (endpoint OpenAI-compatibile; `apikey` è l'alias storico), `vertex`. **Thinking sempre spento**, nessuna env lo riaccende (opt-out per canale: `llm`/DeepSeek `thinking: disabled`; OpenRouter `reasoning_effort=minimal` per Gemini flash, `reasoning.enabled=false` per gli altri; Vertex `minimal` sui Gemini flash).

| Parametro | Valore default | Env var fallback | File | Riga |
|-----------|----------------|-----------------|------|------|
| `ABM_TRANSLATE_BACKEND` | `auto` (`auto`\|`llm`\|`openai`\|`apikey`\|`vertex`) — `auto` preferisce Vertex se `ABM_GCP_PROJECT_ID` + credentials disponibili, altrimenti `openai` | — | `translation_core.py` | `backend_choice` |
| `ABM_TRANSLATE_MODEL` | *(vuoto = traduzione non configurata)*; obbligatorio per ogni backend | — | `translation_core.py` | `model_name` |
| `ABM_TRANSLATE_API_KEY` | *(vuoto)* — solo backend `openai` | `ABM_LLM_API_KEY` | `translation_core.py` | `api_key` |
| `ABM_TRANSLATE_API_BASE` | `https://api.deepseek.com` — solo backend `openai` | `ABM_LLM_API_BASE` | `translation_core.py` | `api_base` |
| `ABM_TRANSLATE_MAX_TOKENS` | `65536` con `llm`, non inviato con `openai`/`vertex` (`0` = non inviato) | — | `translation_core.py` | `_base_request_kwargs` |
| `ABM_TRANSLATE_OPENROUTER_ORDER` | *(vuoto = routing OpenRouter di default)*; lista di provider OpenRouter separati da virgola → `provider: {order, allow_fallbacks: false, data_collection: deny}` | — | `translation_core.py` | `_openrouter_routing` |
| `ABM_TRANSLATE_FALLBACK_BACKEND` | `llm` | — | `translation_core.py` | `backend_choice` |
| `ABM_TRANSLATE_FALLBACK_MODEL` | con backend `llm`: `ABM_LLM_MODEL` (→ `deepseek-chat`); con gli altri obbligatorio; `off` disattiva il ripiego | — | `translation_core.py` | `_role_model` |
| `ABM_TRANSLATE_FALLBACK_API_KEY` / `_API_BASE` | *(vuoti)* — obbligatori con backend `openai`, nessun fallback | — | `translation_core.py` | `_role_api_key` |
| `ABM_TRANSLATE_FALLBACK_MAX_TOKENS` | come `ABM_TRANSLATE_MAX_TOKENS` | — | `translation_core.py` | `_base_request_kwargs` |
| `ABM_TRANSLATE_FALLBACK_OPENROUTER_ORDER` | come `ABM_TRANSLATE_OPENROUTER_ORDER` | — | `translation_core.py` | `_openrouter_routing` |

Il ripiego scatta sui chunk **bloccati per il contenuto** e su quelli **falliti dopo tutti i retry del primario** (errore di trasporto, completion vuota). Se ha lo stesso canale del primario (host + modello) è scartato con un log all'avvio del primo ripiego.

**Traduzione via OpenRouter (dal 12/10/2026 al cambio DeepSeek).** Env storiche di prod: `ABM_TRANSLATE_BACKEND=apikey`, `ABM_TRANSLATE_API_BASE=https://openrouter.ai/api/v1`, `ABM_TRANSLATE_API_KEY=<chiave OpenRouter, mai in docs/log>`, `ABM_TRANSLATE_MODEL=google/gemini-3.5-flash-lite` — restano il **rollback** senza deploy. Verificato il 12/10/2026: `reasoning_effort="minimal"` è accettato da Gemini con 0 token di reasoning; `reasoning: {enabled: false}` è invece rifiutato da Gemini (400 «Reasoning is mandatory»), mentre su DeepSeek V4.1 Flash funziona (22/11/2026, 0 token di reasoning). L'usage in risposta porta `cost` esatto. Listino OpenRouter 3.5-flash-lite = Google ($0.30/$2.50 per Mtok), senza IVA: `ABM_TRANSLATE_COST_IN_EUR_PER_MTOK` ≈ `0.27`, `ABM_TRANSLATE_COST_OUT_EUR_PER_MTOK` ≈ `2.27` (listino × 1,055 × 0,86) — i default `0.28`/`2.30` sono tarati su Gemini. Il costo traduzione usa tariffe EUR fisse e **non** legge `ABM_OR_CREDIT_TOPUP_FEE` / `ABM_OR_CREDIT_VAT_PERCENT`: con la tassa sulla ricarica vanno moltiplicate a mano per (1 + tassa/100).

**Traduzione su DeepSeek diretto (piano 2026-11-22).** Env di destinazione: `ABM_TRANSLATE_BACKEND=llm`, `ABM_TRANSLATE_MODEL=deepseek-flash` (= DeepSeek-V4.1-Flash sull'API diretta), tariffe `ABM_TRANSLATE_COST_IN/OUT_EUR_PER_MTOK` al listino DeepSeek; ripiego `ABM_TRANSLATE_FALLBACK_BACKEND=openai`, `ABM_TRANSLATE_FALLBACK_API_BASE=https://openrouter.ai/api/v1`, `ABM_TRANSLATE_FALLBACK_API_KEY=<chiave OpenRouter>`, `ABM_TRANSLATE_FALLBACK_MODEL=deepseek/deepseek-v4.1-flash`, `ABM_TRANSLATE_FALLBACK_OPENROUTER_ORDER=<provider>`, tariffe `ABM_TRANSLATE_FALLBACK_COST_IN/OUT_EUR_PER_MTOK`.
| `ABM_TRANSLATE_VERTEX_LOCATION` | `global` | — | `translation_core.py` | 79–80 |
| `ABM_TRANSLATE_CHUNK_CHARS` | `20000` (caratteri max per chunk di testo inviato all'LLM) | — | `translation_core.py` | 98–99 |
| `ABM_TRANSLATE_MAX_RETRIES` | `4` (tentativi per chunk con backoff esponenziale) | — | `translation_core.py` | 102–103 |
| `ABM_TRANSLATE_TEMPERATURE` | `0.3` | — | `translation_core.py` | 106–107 |
| `ABM_TRANSLATE_REQUEST_TIMEOUT_SEC` | `300` (secondi per chiamata LLM singola) | — | `translation_core.py` | 110–111 |
| `ABM_TRANSLATE_BLOCK_ATTEMPTS` | `2` (tentativi sullo stesso chunk quando il provider lo blocca per il contenuto, `finish_reason` content_filter/recitation/safety; poi `TranslationContentBlocked`) | — | `translation_core.py` | 129 |
| `ABM_TRANSLATE_FALLBACK_STICKY_AFTER` | `2` (chunk bloccati o falliti sul primario dopo i quali il resto del libro va direttamente al ripiego; `0` = solo chunk per chunk) | — | `translation_core.py` | 143 |

**Report costi (solo CLI — `scripts/translate_abm.py`)**

Variabili usate esclusivamente dal report di costo post-esecuzione del CLI (non influenzano il prezzo web app).

| Parametro | Valore default | File | Riga |
|-----------|----------------|------|------|
| `ABM_TRANSLATE_INPUT_USD_PER_MTOK` | `0.10` (USD / 1M token input — calibrato su gemini-2.5-flash-lite) | `scripts/translate_abm.py` | 37 |
| `ABM_TRANSLATE_OUTPUT_USD_PER_MTOK` | `0.40` (USD / 1M token output) | `scripts/translate_abm.py` | 38 |
| `ABM_TRANSLATE_USD_EUR_RATE` | `0.86` (tasso di conversione USD → EUR per il report) | `scripts/translate_abm.py` | 39 |

### 3.6 LLM (ottimizzazione testo per TTS) — engine-agnostic

Tutti i parametri sono `ABM_LLM_*` env-driven. Default tarati su DeepSeek-Chat (provider attuale) ma sostituibili senza modifiche al codice.

| Parametro | Valore default | Env var | File | Riga |
|-----------|----------------|---------|------|------|
| `LLM_API_KEY` | *(empty)* | `ABM_LLM_API_KEY` | `generation_engine.py` | 77 |
| `LLM_API_BASE` | `https://api.deepseek.com` | `ABM_LLM_API_BASE` | `generation_engine.py` | 78 |
| `LLM_MODEL` | `deepseek-chat` | `ABM_LLM_MODEL` | `generation_engine.py` | 79 |
| `LLM_THINKING` | `False` | `ABM_LLM_THINKING` | `generation_engine.py` | 98 |
| `LLM_REASONING_EFFORT` | `none` | `ABM_LLM_REASONING_EFFORT` | `generation_engine.py` | 99 |
| `THINKING_OFF_BODY` | `{"thinking": {"type": "disabled"}}` | — (costante) | `generation_engine.py` | 130 |

> **Thinking sempre esplicito.** `llm_thinking_kwargs()` (`generation_engine.py:133`) traduce le due env in parametri di richiesta e non lascia mai decidere al provider: DeepSeek v4 (`v4-pro`/`v4-flash`) abilita il thinking **di default con effort `high`** se la richiesta non contiene né `thinking` né `reasoning_effort`.
> - `REASONING_EFFORT=none` + `THINKING=false` (default) → `extra_body={"thinking": {"type": "disabled"}}`
> - `THINKING=true` con effort `none` → `extra_body={"thinking": {"type": "enabled"}}`
> - `REASONING_EFFORT=low|high|max` → `reasoning_effort=<valore>` (senza `extra_body`: i due parametri sono mutuamente esclusivi). `medium` degrada a `high`, valori non riconosciuti → thinking disabilitato.
>
> Lo stesso opt-out è applicato alle chiamate one-shot che condividono il client: `detect_book_language()`, `community_translator`, `community_moderator`.
| `LLM_TEMPERATURE` | `0.3` | `ABM_LLM_TEMPERATURE` | `generation_engine.py` | 84 |
| `LLM_MAX_TOKENS` | `65536` (~195k char/chunk) | `ABM_LLM_MAX_TOKENS` | `generation_engine.py` | 85 |
| `LLM_CHARS_PER_TOKEN` | `3.5` | `ABM_LLM_CHARS_PER_TOKEN` | `generation_engine.py` | 88 |
| `LLM_MAX_CONTEXT_TOKENS` | `1000000` | `ABM_LLM_MAX_CONTEXT_TOKENS` | `generation_engine.py` | 89 |
| `LLM_RESERVED_PROMPT_TOKENS` | `4000` | `ABM_LLM_RESERVED_PROMPT_TOKENS` | `generation_engine.py` | 90 |
| `LLM_OUTPUT_SAFETY_MARGIN` | `0.85` | `ABM_LLM_OUTPUT_SAFETY_MARGIN` | `generation_engine.py` | 91 |
| `LLM_REQUEST_TIMEOUT_SEC` | `120.0` | `ABM_LLM_REQUEST_TIMEOUT_SEC` | `generation_engine.py` | 94 |
| `LLM_MAX_RETRIES` | `4` (backoff esponenziale `2**attempt`; su sovraccarico provider `LLM_OVERLOAD_BACKOFF_SEC × 2**attempt`) | `ABM_LLM_MAX_RETRIES` | `generation_engine.py` | 95 |
| `LLM_FIRST_EVENT_TIMEOUT_SEC` | `90.0` (secondi senza **alcun** evento dall'apertura dello stream: il watchdog `_FirstEventWatchdog` chiude lo stream e la chiamata diventa `_LLMStallError`, transitoria. Serve perché un provider in coda risponde 200 e manda solo keep-alive SSE: il read timeout non scatta mai e la rinuncia arriva dopo 900 s — incidente 14/09/2026, 19 ottimizzazioni fallite. Durante l'attesa il watchdog osserva anche `opt_cancelled` → `_CancelledError` immediato. `0` = disattivato) | `ABM_LLM_FIRST_EVENT_TIMEOUT_SEC` | `generation_engine.py` | 130 |
| `LLM_OVERLOAD_BACKOFF_SEC` | `20.0` (pausa base prima di ritentare un provider sovraccarico: stallo del primo evento o errore con `unable to start processing` / `try again later` / `overloaded` / `server busy` nel messaggio. Raddoppia a ogni tentativo: 20, 40, 80 s. Caso peggiore con i default: 4 × 90 s + 140 s ≈ 8 min prima dell'errore del job) | `ABM_LLM_OVERLOAD_BACKOFF_SEC` | `generation_engine.py` | 133 |
| `LLM_INTER_CHUNK_SLEEP_SEC` | `0.5` | `ABM_LLM_INTER_CHUNK_SLEEP_SEC` | `generation_engine.py` | 96 |
| `LLM_HEARTBEAT_TIMEOUT_SEC` | `60.0` (auto-cancel solo interactive) | `ABM_LLM_HEARTBEAT_TIMEOUT_SEC` | `generation_engine.py` | 97 |
| `LLM_TRIVIAL_INPUT_MIN_CHARS` | `80` (sotto soglia, o single-line < 2× senza punteggiatura terminale → pass-through, no LLM call. Antidoto a prompt-leak su input banali) | `ABM_LLM_TRIVIAL_INPUT_MIN_CHARS` | `generation_engine.py` | 100 |
| `LLM_LEAK_MAX_RETRIES` | `2` (retry anti-leak con `temperature` +0.1 per attempt capped 1.0, `reasoning_effort="none"`, thinking off. Budget indipendente da `LLM_MAX_RETRIES` transient. Esauriti → raise `_PromptLeakError` → fallback originale + audit JSONL) | `ABM_LLM_LEAK_MAX_RETRIES` | `generation_engine.py` | 101 |
| `LLM_RESERVED_OUTPUT_TOKENS` | derived = `LLM_MAX_TOKENS` | — | `generation_engine.py` | 100 |
| `LLM_MAX_INPUT_TOKENS` | derived = ~930k | — | `generation_engine.py` | 101 |
| `LLM_MAX_INPUT_CHARS` | derived = ~3.26M | — | `generation_engine.py` | 102 |
| `LLM_SAFE_OUTPUT_CHUNK` | derived = `MAX_TOKENS × CHARS_PER_TOKEN × SAFETY_MARGIN` ≈ 195k char | — | `generation_engine.py` | 106 |

Errori transient gestiti da retry: `ReadError`, `ConnectError`, `ConnectTimeout`, `ReadTimeout`, `RemoteProtocolError`, `APIConnectionError`, `APITimeoutError`. In più: HTTP 429/500/502/503/504, `_LLMStallError` e i messaggi di sovraccarico del provider (questi ultimi con `LLM_OVERLOAD_BACKOFF_SEC`).

**Email di fallimento ottimizzazione**: su errore (non su annullamento) `run_optimization` rimborsa e poi chiama `_send_optimization_failed_email`, che scrive a `notify_email` nella lingua `notify_lang` (fallback inglese). La riga sul rimborso dipende dal pagamento: voucher → importo ri-accreditato sul buono usato; PayPal → annuncio del buono di rimborso che arriva in email separata; gratuita → nessun addebito; rimborso non riuscito → nessuna promessa. Mai il codice del buono. Una sola email per job (`opt_fail_email_sent`), activity log `OPT_FAIL_EMAIL_SENT` / `OPT_FAIL_EMAIL_FAILED`.

### 3.4 Generazione audio

| Parametro | Valore | File | Riga |
|-----------|--------|------|------|
| `CHUNK_MAX_CHARS` | `2000` (caratteri max per chunk TTS; dal F1c definito in `tts_engines`, alias in `tts_split`) | `tts_engines.py` | 24 |
| `ABM_EDGE_TTS_TIMEOUT` | `120` (secondi, timeout per singola chiamata edge-tts via `asyncio.wait_for` su `communicate.save()`. Necessario perché edge-tts non applica `receive_timeout` alla websocket — `ws_connect` aiohttp senza timeout: una connessione half-open lascerebbe il job sospeso per sempre senza errori, incidente 2026-06-11. Allo scadere: `TimeoutError` → retry/backoff esistente → fallback silenzio. Dal F1d letto con `env_int`. L'anteprima voce usa invece `ABM_EDGE_PREVIEW_ATTEMPT_TIMEOUT`, passato con la ContextVar `_edge_attempt_timeout_ctx`) | `edge_engine.py` | 101 |
| `ABM_EDGE_PREVIEW_TIMEOUT` | `45` (secondi, floor 5, letta a ogni anteprima con `env_float`, `preview_budget_sec()`: tempo totale di un'anteprima edge in `synthesize_preview`, tentativi e ripiego di voce compresi; allo scadere `TimeoutError` → 504. Il wrapper `run_with_timeout` della route per le voci edge vale questo + 5 s, prima erano 30 s fissi. v3.192.6, 13/11/2026: fino ad allora l'anteprima edge faceva un solo tentativo sull'endpoint di `ABM_EDGE_TTS_ENDPOINT` e ogni `NoAudioReceived` era una 500; ora passa da `generate_chunk_mp3` come i chunk e l'MP3 in cache nasce solo se ha audio, altrimenti 502 `tts_failed`) | `edge_engine.py` | 646 |
| `ABM_EDGE_PREVIEW_ATTEMPT_TIMEOUT` | `15` (secondi, floor 1, `preview_attempt_timeout_sec()`: timeout di un singolo tentativo dell'anteprima edge al posto dei 120 s di `ABM_EDGE_TTS_TIMEOUT`, cosi' un legacy a velocita' di parlato lascia tempo a un secondo tentativo su msedgeservices entro `ABM_EDGE_PREVIEW_TIMEOUT`) | `edge_engine.py` | 651 |
| `ABM_EDGE_MAX_INFLIGHT` | `64` (tetto alle chiamate edge-tts in volo su tutto il processo, `slot_gate.SlotGate` riletto a ogni chiamata; `0` = nessun tetto. Il permesso copre la sola connessione websocket, non le pause fra i tentativi; chi lo trova pieno aspetta senza bloccare il loop del job. Prudenza verso un servizio non ufficiale chiamato da un solo IP: ogni job chiama in sequenza, quindi in volo ci sono i job edge attivi, 1-17/10/2026 mediana 27, p99 49, massimo 64 (stima per eccesso dal journal). Ogni 10 min il journal riporta `[edge] in volo: picco N/cap ..., K attese` per tararlo; il conteggio delle attese oggi resta a 0 perché il gate è usato in polling con `acquire(timeout=0)`. **Prod: 64 dal drop-in del 22/10/2026 sera** (40 dalla mattina dello stesso giorno, abbassato per contenere i 429 prima di scoprire che non dipendono dal nostro traffico; a 40 le chiamate in volo erano sempre 40/40 dalle 13 alle 17). Scenderne sotto 25 non serve: i 429 di msedgeservices non dipendono dalle connessioni aperte (11:54-11:57 del 22/10: in media 2 connessioni msedge aperte e 814 rifiuti in 180 s) né dal nostro traffico (vedi `ABM_EDGE_429_PAUSE_SEC`), e la velocità calerebbe del 40% circa) | `edge_engine.py` `edge_max_inflight()` | — |
| `ABM_EDGE_TTS_ENDPOINT` | vuoto = `wss://api.msedgeservices.com/tts/cognitiveservices/websocket/v1` come primo endpoint, poi alternanza (dal 22/10/2026, v3.151.0: ogni tentativo ripetuto di un chunk va sull'altro endpoint, `_edge_endpoints`; letta a ogni chunk, l'URL di ogni connessione arriva a `edge_tts.communicate.WSS_URL` tramite `_EdgeWssUrl` e una ContextVar). `legacy` = primo tentativo su `speech.platform.bing.com` (URL di `edge_tts.constants`), poi msedgeservices. Un `wss://...` completo è l'unico endpoint, senza alternanza (anche kill switch dell'alternanza). Storia: dal 10/10/2026 il legacy rispondeva 403 a ~1 richiesta su 4 (issue upstream rany2/edge-tts#490, risolto da edge-tts 7.3.0); il 22/10 sul legacy alcune voci arrivavano a velocità di parlato (timeout 120 s sui chunk da 2000 caratteri) o senza audio (en-US-EmmaNeural); msedgeservices limita i burst con 429. Pausa lunga sul 429 (`_EDGE_429_WAIT` = 3 s × tentativo) solo con un unico endpoint; con l'alternanza vale il backoff standard e l'endpoint che risponde 429 viene messo in pausa (`ABM_EDGE_429_PAUSE_SEC`). Prod: tolta dall'override alle 10:14 del 22/10/2026 e rimessa a `legacy` alle 12:03 dopo i 429 a tappeto delle 11:44 | `edge_engine.py` | 58 |
| `ABM_EDGE_429_PAUSE_SEC` | `10` (secondi, letta a ogni pausa con `env_float`, floor 0, `_edge_429_pause_sec()`; fino a v3.188.1 costante `_EDGE_429_PAUSE_SEC` = 60. Con due endpoint, quello che risponde 429 resta in pausa per tutto il processo e i tentativi di ogni chunk vanno sull'altro, `_edge_pause` / `_edge_pick_endpoint`; finita la pausa il primo chunk che ci arriva lo riprova. Finché resta un endpoint libero il 429 non consuma un tentativo (è un rifiuto all'apertura, senza audio), sempre entro i 6 tentativi totali. Con entrambi in pausa si torna alla rotazione e i 429 contano. Il journal annuncia ogni pausa una volta con `[edge] msedge in pausa per N s dopo un 429`. Incidente 22/10/2026 dalle 11:44: msedgeservices ha rifiutato quasi ogni connessione (~275 429 al minuto) e con l'alternanza il terzo tentativo ci tornava: 429, errore del legacy, 429, 66 chunk muti in un'ora. Non è un blocco sul nostro IP: alle 15:41, con una richiesta ogni 20 s in contemporanea, il server ha avuto 4 risposte buone su 8 e un PC senza traffico di produzione 2 su 8; a una richiesta al minuto il PC prendeva ancora 429 su 1 su 3. Il 429 arriva senza `Retry-After` né header di quota: è un limite generale del servizio, chiamato con la chiave pubblica del browser condivisa da tutti i client. v3.152.0. Da 60 a 10 s in v3.188.2: 26/10-09/11/2026 di giorno (10-23) msedge risponde 429 20-55 volte l'ora, a circa una richiesta su quattro (09/11 da un PC senza traffico 7 su 24, legacy 24/24). Con 60 s restava in pausa quasi tutta l'ora (49 pause fra le 13 e le 14 del 09/11) e i ritentativi tornavano sul legacy, che dà `NoAudioReceived` a tratti (1.862 contro 1 su msedge, 12:30-14:05 del 09/11): 100-640 chunk muti al giorno, quasi zero di notte quando i 429 mancano. Prod: `ABM_EDGE_TTS_ENDPOINT=legacy`, quindi la pausa tocca solo i ritentativi) | `edge_engine.py` | 243 |
| `_EDGE_BROKEN_VOICE_SEC` | `900` (costante, secondi: una voce che esaurisce i tentativi con `NoAudioReceived` ripiega su un'altra voce e resta segnata rotta per questo tempo, cosi' le frasi successive vanno subito al ripiego. Multilingual → standard della stessa locale, stesso genere se c'e' (`_pick_standard_voice`). Standard → prima la stessa locale, Multilingual o standard, a parita' lo stesso genere e poi la Multilingual; poi Multilingual della stessa lingua, poi en-US, poi qualunque (`_pick_standard_replacement`): una madrelingua dell'altro genere batte una Multilingual straniera, che deve indovinare la lingua (sk, cs, ru, el non hanno Multilingual). Un ripiego Multilingual fa passare i chunk dallo split per frase. Incidente 16/10/2026: `pt-BR-ThalitaMultilingualNeural` e `de-DE-SeraphinaMultilingualNeural` senza audio anche a richieste isolate, 2,07% dei chunk in silenzio. 15-17/10/2026 su 263.618 chunk: 98% dei silenzi in 9 voci (`en-US-EmmaNeural` 18,6%, `sk-SK-LukasNeural` 34,7%, `ru-RU-DmitryNeural` 5,8%, `cs-CZ-VlastaNeural` 18%) con le sorelle della stessa locale a 0, nessun legame con lunghezza dei chunk o ritmo delle richieste. Catalogo voci da `edge_tts.list_voices()` una volta per processo; `_EDGE_CATALOG_RETRY_SEC` = 300 s di attesa dopo un download fallito) | `edge_engine.py` | — |
| `_EDGE_NOAUDIO_ATTEMPTS` | `6` (costante: tentativi edge-tts quando l'errore e' `NoAudioReceived`, contro i `max_retries` = 3 degli altri errori; attesa `backoff` esponenziale da 1 s con tetto `_EDGE_NOAUDIO_WAIT_CAP` = 8 s, cioe' 1+2+4+8+8 = 23 s al massimo prima del ripiego di voce. Incidente 16/10/2026: `NoAudioReceived` intermittente su intere lingue, centinaia di chunk all'ora in silenzio. Un testo senza lettere né cifre (`_has_speakable`) diventa 1 s di silenzio senza chiamare il servizio; `_sanitize_tts_text` toglie anche U+FFFD) | `edge_engine.py` | — |
| `ABM_EDGE_EARLY_ABORT_CHUNKS` | `8` (interruzione anticipata di un job edge: se i primi N chunk processati sono **tutti** falliti e `edge_health.service_ok()` dice che il servizio funziona per gli altri (almeno `ABM_EDGE_ALERT_MIN_CALLS` chiamate nella finestra e non oltre `_SERVICE_OK_MAX_FAIL_PCT` = 50% in silenzio), il job si chiude subito con l'uscita "tutti i chunk falliti" (`_all_chunks_failed_exit`: errore, rimborso, pending failed, nessuna consegna) senza sintetizzare il resto né fare il ripasso. Con il servizio giù il job prosegue come prima. Un chunk riusato o riuscito spegne il controllo per quel job. `0` = mai. Riletta a ogni chunk fallito. Incidente 02/11/2026: libro uzbeko in cirillico, 65/65 chunk senza audio, ~75 min per job prima del rimborso, rilanciato 3 volte; da solo ha fatto scattare `ABM_EDGE_ALERT`. Stesso giorno: le voci `uz-UZ-*` ricevono il testo traslitterato in latino, `text_reflow.uzbek_cyrillic_to_latin`, perché il cirillico dà `NoAudioReceived` a ogni tentativo. v3.168.0) | `edge_engine.py` `early_abort_chunks()` / `should_abort_job()` | — |
| `ABM_EDGE_ALERT` | `1` (allerta email URGENTE all'admin quando edge-tts degrada, `edge_health.record_call`; `0` la spegne. Serve anche `ABM_ADMIN_EMAIL`. Nata dall'incidente 10/10/2026, scoperto per caso dai log. 2026-10-14) | `edge_health.py` | — |
| `ABM_EDGE_ALERT_WINDOW_SEC` | `900` (finestra scorrevole, a bucket da 60 s, su cui si contano chiamate e tentativi edge-tts; minimo 60. Stato solo in memoria) | `edge_health.py` `window_sec` | — |
| `ABM_EDGE_ALERT_MIN_CALLS` | `40` (chiamate minime nella finestra prima di valutare le soglie: evita allerte su pochi campioni) | `edge_health.py` `_thresholds` | — |
| `ABM_EDGE_ALERT_FAIL_PCT` | `2.0` (% di chiamate che hanno esaurito i tentativi e sono diventate silenzio; sopra soglia allerta "silence", rossa) | `edge_health.py` `_thresholds` | — |
| `ABM_EDGE_ALERT_RETRY_PCT` | `20.0` (% di tentativi falliti, anche se poi recuperati dal retry; sopra soglia allerta "retries", arancione: precede i chunk in silenzio) | `edge_health.py` `_thresholds` | — |
| `ABM_EDGE_ALERT_COOLDOWN_SEC` | `21600` (6 h; intervallo minimo fra due allerte. L'email riporta firme d'errore più frequenti, versione edge-tts installata e ultima su PyPI, letta nel thread dell'allerta con timeout 5 s) | `edge_health.py` `_thresholds` | — |
| `ABM_EDGE_UNLISTED_VOICES` | `1` (rimette in catalogo le 11 voci fr-FR/de-DE che Microsoft non elenca piu' in `list_voices()` ma serve ancora, `_UNLISTED_VOICES`; `0` le toglie tutte. 2026-12-02, v3.211.0) | `edge_engine.py` `with_unlisted` | — |
| `ABM_EDGE_UNLISTED_PROBE_HOURS` | `48` (ore fra due controlli delle voci fuori elenco, primo dopo 300 s dal boot: una frase per voce, 3 tentativi; NoAudioReceived a ogni tentativo la toglie da `/api/voices`, audio la rimette, errori di rete non cambiano lo stato. `0` = nessun controllo. Stato solo in memoria) | `edge_engine.py` `unlisted_probe_sec` | — |
| `CHAPTER_SILENCE_SEC` | `3` (secondi di silenzio tra capitoli) | `generation_engine.py` | 78 |
| `M4B_MOVIE_TIMESCALE` | `-movie_timescale 1000` (in ogni montaggio M4B: la traccia dei capitoli prende una scala comune agli stream; con una copertina copiata da un M4B, 1/90000, e audio a 48 kHz diventava 1/720000 e un capitolo oltre ~49,7 min sforava i 32 bit, marcatori ammucchiati a durata zero. Dopo la scrittura `_m4b_chapters_ok` rilegge i capitoli e scrive nel log se non sono quelli attesi. 06/11/2026) | `audio_utils.py` | — |
| `COVER_BAND_COLORS` | fascia in alto delle copertine generate, una per lingua del libro (prime due lettere): it ocra 194,154,108 (anche il default), en blu polvere 127,155,176, de terracotta 184,120,95, es rosa antico 181,133,147, pt verde salvia 111,158,146, nl lavanda 152,135,176, fr oliva 154,162,107. Lingua da `_audit_language` per l'M4B, da `info.language` per il podcast. 06/11/2026 | `cover_utils.py` `cover_band_color` | — |
| `COVER_SITE_URL` | `"https://audiobook-maker.com"` (scritto in fondo alle copertine generate, sotto il marchio "Audiobook Maker", in 120,100,80 per leggersi nella miniatura; vale solo per i libri senza copertina propria. Stesso valore di `seo_ld.SITE_URL`, non importato perche' `cover_utils` e' foglia. 10/11/2026) | `cover_utils.py` `_generate_fallback_cover` | 177 |
| `ABM_SSE_MAX_SEC` | `1800` (secondi; durata massima di uno stream SSE di avanzamento, `/api/progress`, `/api/optimize_progress`, `/api/translate_progress`; poi lo stream si chiude e il client lo riapre. Ogni stream occupa un thread del server: senza tetto un job fermo lo teneva per sempre. Minimo 30. S7, 2026-10-13) | `audiobook_app.py` `SSE_MAX_SEC` | — |
| `ABM_SSE_ROLLOVER_GRACE_SEC` | `180` (secondi; alla chiusura per scadenza di `ABM_SSE_MAX_SEC` `last_poll` del job va avanti di tanto, cosi' il heartbeat non scade mentre il browser riapre lo stream. Con la scheda in background la riapertura supera i 60 s di `CLEANUP_HEARTBEAT_TIMEOUT_SEC` e il cleanup uccideva i job gratuiti senza email a 30, 60, 90... minuti dall'avvio: 192 kill in un mese, 16/11/2026. 0 = comportamento precedente) | `audiobook_app.py` `SSE_ROLLOVER_GRACE_SEC` | — |
| `ABM_TRANSFER_TOKEN_TTL_SEC` | `86400` (secondi di validita' di un transfer token dalla creazione: oltre, `/api/transfer/claim` risponde 410 `token_expired`. Il primo claim riuscito lega il token al cid (`claimed_by`): un cid diverso riceve 409 `already_claimed`; le copie admin non sono vincolate. Minimo 600. S11, 2026-10-13) | `routes_mobile.py` `TRANSFER_TOKEN_TTL_SEC` | — |
| `_TTS_MIN_SENT_CHARS` | `80` (soglia minima di caratteri per frase inviata a edge-tts su voci Multilingual; e' anche la lunghezza sotto la quale `_hard_split_oversized` non chiude un pezzo di frase spezzata ne' lascia un moncone in fondo) | `tts_split.py` | 41 |
| `_SEGNI_FORTI` | `;:；：` (punteggiatura che `_hard_split_oversized` preferisce alla virgola quando deve spezzare una frase troppo lunga: un taglio su punto e virgola si sente meno di uno su virgola, e i pezzi restano leggibili) | `tts_split.py` | 256 |
| `_TTS_MAX_SENT_CHARS` | `1500` (cap superiore di sicurezza per frase) | `tts_split.py` | 43 |
| *(nessun parametro: chunking dei frammenti)* | Non esiste alcuna soglia che impedisca a un chunk breve di raggiungere il backend TTS, ed e' una scelta esplicita. Un frammento tipo `XIV.` o `1793.` fa scattare la moderazione contenuti dei backend Gemini (codice `2017`), ma dal v3.35.0 **non produce un buco**: viene narrato dalla voce edge di ripiego (riga sotto) e non conta come `failed_chunks`. Silenziarlo a monte per risparmiare la chiamata cancellerebbe testo che oggi si sente. Un passo di fusione a valle dello split e' stato valutato e scartato (2026-08): `split_text_into_chunks` aggrega gia' il frammento al vicino quando c'e' spazio, e quando non ce n'e' nemmeno la fusione potrebbe rispettare i cap — misurato su 6000 input casuali (it/zh, cap 60-2000 char, byte-cap 200-1800), zero casi in cui la fusione cambiava l'esito. Comportamento fissato da `test/test_chunk_fragments.py` | `tts_split.py` | — |
| `_EDGE_FALLBACK_VOICES` / `_EDGE_FALLBACK_DEFAULT` | Mappa lingua (2 lettere) → voce edge-tts standard (default `en-US-AriaNeural`) usata come **fallback quando un chunk Gemini viene rifiutato in modo definitivo** (content policy / safety su testi sensibili). Invece di scrivere silenzio, `generate_chunk_pcm_gemini(..., fallback_lang=...)` sintetizza il chunk con la voce edge, lo converte in PCM 24 kHz mono (`_mp3_to_pcm_24k` via ffmpeg) e lo concatena come i chunk Gemini. Chunk recuperato → **non conta come `failed_chunks`**, contatore `job["gemini_edge_fallback_chunks"]`, contabilità token/costo/rate-sample Gemini **saltata** (0 token reali). Quota/budget/kill-switch restano job-fatal senza fallback. Introdotto v3.35.0 (incidente `kd8XQj6WWdrZJt1_z0VMPQ`). Prima di ogni ripiego il chunk si rispezza a ~180 caratteri e si rifà sulla stessa voce e sullo stesso modello (`ABM_GEMINI_RESPLIT_CHARS`, dal v3.173.0). Per `flash38` il ripiego è poi a due passi: prima la stessa voce su `flash31` (`chunk_fallback_model` in `GEMINI_MODELS`, `_synthesize_with_fallback_model`), poi edge; contatore `job["gemini_model_fallback_chunks"]`, token/costo sul modello di ripiego. | `premium_chunk.py` (F1d, prima `tts_split.py`) / `generation_engine.py` | — |

**Output M4B (v3.8.0+):**

A partire dalla v3.8.0, in modalità file unico (`single_file=True`) viene generato automaticamente anche un file `.m4b` con capitoli embedded, copertina e metadati, oltre all'MP3. Il file M4B utilizza codec AAC tramite `ffmpeg`. Se `ffmpeg` non è installato, l'MP3 viene comunque generato normalmente. Il pulsante "Scarica M4B" appare nell'UI solo se il file è disponibile.

**Fix v3.8.1**: timeout M4B aumentato a 3600s (audiolibri lunghi post-ottimizzazione AI), filtro capitoli zero-duration (ffprobe non disponibile), fallback cover art (`-c:v mjpeg`), reset `output_m4b` al ritorno ai capitoli, scan filesystem M4B nella pagina download email.

**Fix v3.8.2**:
- **Bitrate AAC adattivo** — `_get_audio_bitrate()` rileva tramite `ffprobe` il bitrate dell'MP3 sorgente (default edge-tts: 48 kbps) e lo usa per la codifica AAC, così il file M4B risulta di dimensioni sostanzialmente equivalenti alla somma degli MP3 originali. In precedenza il bitrate era fisso a 64kbps, rendendo il M4B ~33% più grande della sorgente.
- **Metadati titolo e autore**: aggiunto parametro `author` a `_convert_mp3_to_m4b`; scritti i tag `title`, `album` (= titolo), `artist` e `album_artist` (= autore) nel FFMETADATA1. Il file di metadati viene creato anche quando non ci sono chapter markers validi (in precedenza title/author non venivano scritti se ffprobe era assente). Aggiornati tutti i call site in `audiobook_app.py` e `generation_engine.py`.
- **Metadati estesi M4B**: aggiunti tag `date` (anno di pubblicazione, estratto da `dc:date` EPUB via `_extract_year_from_date`), `genre` (default `"Audiobook"`), `language` (codice ISO 639-2/B a livello **stream audio** via `-metadata:s:a:0`, mappato da ISO 639-1 via `_normalize_language_iso`), `comment`/`description` (troncati a 1000 char), `media_type=2` (iTunes `stik` atom → Apple Books classifica come "Audiobook"). Aggiunto campo `date: str` alla dataclass `BookInfo` in `epub_to_tts.py`.
- **Cover art ad alta risoluzione**: nuova funzione `_prepare_m4b_cover_path(job, title, author, work_dir)` che restituisce una cover 1400×1400 per l'embedding. Strategia: (1) riusa `job["cover_hires"]` se cached, (2) estrae dal sorgente EPUB via `_extract_cover_from_epub` a 1400×1400 quadrata, (3) fallback al `cover_thumb` esistente, (4) ultima risorsa: genera cover branded "Audiobook Maker" con titolo e autore via `_generate_fallback_cover` (richiede Pillow). Garantisce che **ogni M4B abbia sempre una copertina**, anche per PDF/TXT o EPUB senza cover.

**Fix v3.8.5 (UI fixes)**:
- **Layout più stretto**: ridotto `max-width` da 800px a 720px per `.app` (html_head.html) e `#seoContent` (seo_content.py), ripristinando margini laterali visibili.
- **Email readonly post-avvio ottimizzazione**: dopo la chiamata `/api/register_opt_email` il campo email diventa `readonly` con sfondo grigio; viene resettato alla riapertura del modal.
- **Icona FAQ corretta**: aggiunta classe `seo-section` ai singoli `<details>` delle FAQ per usare l'icona CSS customizzata invece del widget nativo del browser.

**Novità v3.10.0 (Analytics & Logging Overhaul)**:
- **Analisi Carico Orario**: introdotto un nuovo grafico a barre nella pagina `/logs` che mostra la distribuzione dei job nelle 24 ore.
- **Breakdown Linguistico**: il grafico orario suddivide i conteggi per lingua del browser (top 3 lingue + categoria "Other"), permettendo di analizzare la provenienza degli utenti.
- **Logging Chirurgico**: eliminati i log ridondanti della console (`/api/heartbeat`, `GET /api/job_status/`, `[google-tts] get_voices`) per una migliore leggibilità del server.
- **Tracciabilità Prompt**: il server ora logga esplicitamente quale file `.md` di prompt sta utilizzando per ogni sessione di ottimizzazione AI, insieme ai parametri del modello (Reasoning e Thinking).

**Novità v3.9.8 (Robust Chapter Selection AI)**:
- **Correzione Stima Costo**: risolto un problema per cui la stima dei caratteri e del costo dell'ottimizzazione AI poteva ignorare la selezione dei capitoli a causa di una formattazione non standard dei parametri. Ora il sistema utilizza `URLSearchParams` sul frontend e un parsing multi-formato sul backend per garantire la massima precisione.

**Novità v3.9.7 (Definitive Chapter Selection AI)**:
- **Stima Costo Precisa**: corretto il calcolo del costo nella fase di preventivo per l'ottimizzazione AI. Ora il sistema conta solo i caratteri dei capitoli effettivamente selezionati dall'utente.
- **Filtraggio Risultati**: al termine dell'ottimizzazione AI, il libro viene ora limitato permanentemente ai soli capitoli scelti. Questo garantisce che la successiva generazione audio e l'esportazione del progetto (.abm) includano esclusivamente i contenuti ottimizzati, evitando sprechi di risorse e discrepanze nel risultato finale.

**Novità v3.9.6 (Fix Chapter Selection AI)**:
- **Ottimizzazione Capitoli Selezionati**: corretto un bug per cui l'ottimizzazione AI ignorava la selezione dei capitoli e processava sempre l'intero libro. Ora il thread di ottimizzazione filtra correttamente i capitoli basandosi sugli indici selezionati dall'utente.

**Novità v3.9.5 (Remember Me Admin)**:
- **Persistenza Accesso**: aggiunta l'opzione "Rimani connesso (30 giorni)" nel gate di accesso ai log. Se selezionata, l'autenticazione viene salvata in `localStorage` con scadenza a 30 giorni, evitando di dover reinserire il token ad ogni sessione.

**Novità v3.9.4 (FAQ Update)**:
- **Esempio acronimi**: aggiornato il testo delle FAQ sull'ottimizzazione AI sostituendo l'esempio "ONU" con "W3C" ("W3C" → "W-tre-C") per illustrare meglio la gestione degli acronimi tecnici e della pronuncia lettera-per-lettera.

**Novità v3.9.3 (Extra Layout Compression)**:
- **Riduzione spazi**: ulteriore dimezzamento del margine sopra il disclaimer (da 16px a 8px) per massimizzare la visibilità dei controlli su schermi piccoli.

**Novità v3.9.2 (Layout Cleanup)**:
- **Header semplificato**: rimossa la tagline duplicata sotto il logo ("Convertitore Gratuito...") per pulizia visiva.
- **Riduzione spazi verticali**: ridotto il margine inferiore dell'header e lo spazio tra i pulsanti toolbar e il disclaimer per una UI più compatta, specialmente su mobile.

**Novità v3.9.1 (Rimozione Active Jobs)**:
- **Rimozione Monitor Active Jobs**: eliminata la funzionalità di monitoraggio "Active Jobs" (accessibile tramite i tre puntini in basso a destra) dalla home page. Questa funzionalità è ora sostituita e centralizzata nella pagina `/logs` protetta.

**Novità v3.9.0 (Log Protection & Progress)**:
- **Protezione /logs**: la pagina dei log è ora protetta da token. Se non autenticati, viene mostrato un "gate" per l'inserimento dell'Admin Token (memorizzato in `sessionStorage`).
- **Percentuale Avanzamento**: nei log, per i task in corso, viene ora mostrata la percentuale di avanzamento (%) calcolata in tempo reale se il job è presente in memoria.

**Fix v3.8.9 (marker FAQ)**:
- **Marker CSS corretto**: corretto escape della sequenza unicode `\\25B6` nel blocco CSS iniettato da `seo_content.py`. In precedenza, l'assenza del doppio backslash in Python causava la visualizzazione di testo spurio ("B6") invece dell'icona a triangolo.

**Fix v3.8.4 (syntax errors seo_content.py)**:
- **Virgolette ASCII in stringhe FAQ**: corretto syntax error in 6 righe (IT/EN/FR/ES/DE/ZH) dove le virgolette degli esempi acronimi (`"ONU"`, `"NASA"`) usavano lo stesso delimitatore `"` della stringa esterna. Risolto cambiando il delimitatore esterno in `'` per quelle righe.
- **Doppia virgola**: rimossa virgola duplicata `"),,` nella voce FAQ italiana.
- **F-string e stringhe multi-riga**: corretti 5 punti in cui stringhe/f-string su più righe usavano `"...\n"` con newline letterale invece di `\n` escaped (incompatibile con Python 3.12+ in alcuni contesti).

**Fix v3.43.3 (troncamento silenzioso dell'assembly PCM)**:

Incidente 2026-08-16 (job `9dmJT_I3lHSeD2Vwz0Bu1A`, audiolibro ~7 h consegnato troncato a 4h18m52s, capitolo 14 di 24 interrotto a metà). Nessun chunk TTS era fallito: `pcm_to_aac_m4b` è stato ucciso dal timeout fisso `subprocess.run(timeout=3600)`, il ripiego `pcm_to_mp3` dal proprio `timeout=600`, e in entrambi i casi il file parziale è rimasto sul disco. Il valore di ritorno di `pcm_to_mp3` non veniva letto (`generation_engine.py`), quindi il job è stato marcato `done` e l'MP3 monco spedito all'utente come audiolibro completo, poi offloadato su cold storage.

- **Sorveglianza dello stallo al posto del wall-clock** (`_run_ffmpeg_encode`): il processo viene campionato ogni 5 s e ucciso solo se l'output non cresce per `stall_timeout` (300 s). Un libro lungo ha quindi tutto il tempo che gli serve. Resta un tetto assoluto larghissimo (`max(7200 s, 4 × durata attesa)`) come rete di sicurezza. Lo `stderr` di ffmpeg va su file temporaneo, non su `PIPE`: senza `communicate()` una pipe piena bloccherebbe il processo.
- **Validazione della durata** (`_encoded_duration_ok`): il PCM raw non ha header, quindi la durata attesa è esattamente `byte / (sample_rate × channels × sample_width)` (`_pcm_expected_duration_sec`, delega a `pcm_size_to_seconds`). L'output viene misurato con `ffprobe` e scartato se è più corto del 2%. È l'unico invariante che distingue un encode interrotto da uno riuscito: un file troncato è perfettamente riproducibile e `returncode` resta 0. Se `ffprobe` non è disponibile la verifica viene saltata (skip sicuro).
- **Rimozione del parziale** (`_discard_failed_output`): ogni path di fallimento di `pcm_to_mp3`, `pcm_to_aac_m4b` e `_monitored_m4b_run` cancella l'output. Un file parziale lasciato sul disco viene altrimenti raccolto dai passi a valle (offload cold, rebuild kit, email di completamento) come se fosse il risultato buono.
- **Valori di ritorno onorati** (`generation_engine.py`): i quattro call site di `pcm_to_mp3` verificano l'esito. Nel modo per capitoli il fallimento solleva `_AssemblyError` → status `error` + rimborso integrale + messaggio utente dedicato; nel modo file singolo l'assenza del file fa scattare la guardia output già presente, con lo stesso effetto. In nessun caso viene consegnato un audio incompleto.
- **Test**: `test/test_pcm_encode_truncation.py` (22 casi) copre calcolo della durata attesa, rilevamento del troncamento, cancellazione del parziale su ogni encoder, watchdog di stallo (processo bloccato ucciso / processo lento ma vivo lasciato lavorare) e propagazione del returncode.

**Fix v3.8.3 (integrità M4B)**:
- **Validazione post-conversione**: nuova funzione `_validate_m4b_file(path)` in `audio_utils.py` che usa `ffprobe` per verificare, dopo ogni conversione M4B, che il container sia parsabile (`mp4/m4a/ipod/mov`), che esista almeno uno stream audio e che la durata sia > 0. Motivazione: `ffmpeg` può uscire con `returncode=0` lasciando un file troncato o senza stream audio in casi limite (disk pressure, OOM minore, buffer flush parziale, fallback cover non pulito). Senza questa validazione un M4B corrotto veniva considerato "OK" e offerto al download. Se ffprobe non è installato la validazione viene saltata (skip sicuro, mantiene compatibilità).
- **Cleanup file parziali**: se `_convert_mp3_to_m4b` fallisce (ffmpeg rc≠0, timeout, eccezione) o la validazione rileva corruzione, il file M4B parziale viene rimosso dal disco. Questo evita che un M4B corrotto venga ripescato dal filesystem scan (`/api/events/<job_id>` L4098-4102, pagina email `/dl/<token>` L4835+).
- **Pulizia M4B parziale prima dello ZIP (Chapter mode)**: aggiornati entrambi i call site (`audiobook_app.py` L2268+, `generation_engine.py` L1350+) per rimuovere esplicitamente l'M4B parziale da `output_dir` PRIMA di `shutil.make_archive`, se `output_m4b` non è stato impostato (conversione fallita o validazione negativa). Il `try/except/finally` garantisce anche la pulizia del `combined_mp3` temporaneo in ogni scenario.

**Verifica flusso "status=done"**: confermato strutturalmente corretto in tutti i 4 percorsi (`audiobook_app.py` single-file L2166 + chapter L2279 → `status="done"` L2334; `generation_engine.py` single-file L1256 + chapter L1359 → `status="done"` L1411). Anche `progress_current = progress_total` (100%) e `completed_at` sono impostati DOPO la conversione M4B. Il client frontend riceve `status='done'` via SSE solo dopo che `job["output_m4b"]` è stato aggiornato, e l'endpoint `/api/download_m4b/<job_id>` controlla `status != "done"` → `400 Not ready`.

| Parametro | Valore | File | Note |
|-----------|--------|------|------|
| Codec M4B | `aac`, bitrate adattivo (rilevato da ffprobe) | `audio_utils.py` | `_convert_mp3_to_m4b` + `_get_audio_bitrate` |
| Bitrate AAC default | `48k` (fallback se ffprobe non disponibile) | `audio_utils.py` | = default edge-tts (audio-24khz-48kbitrate-mono-mp3) |
| Formato container | `ipod` (M4B/M4A) | `audio_utils.py` | `-f ipod` ffmpeg |
| TIMEBASE capitoli | `1/1000` (millisecondi) | `audio_utils.py` | Standard iTunes/Apple Books |
| Codec cover art | `mjpeg` (con fallback senza cover) | `audio_utils.py` | Compatibile con container ipod |
| Timeout conversione M4B (da MP3) | `3600` secondi | `audio_utils.py` | `_convert_mp3_to_m4b`; su timeout il parziale viene rimosso |
| Stallo massimo encode PCM | `300` secondi senza crescita dell'output | `audio_utils.py` | `_run_ffmpeg_encode(stall_timeout=300)`: finché ffmpeg scrive non viene interrotto |
| Tetto assoluto encode PCM | `max(7200 s, 4 × durata audio attesa)` | `audio_utils.py` | `_run_ffmpeg_encode(hard_timeout)`: rete di sicurezza, non un limite di durata |
| Timeout ffmpeg di servizio (F2a, 2026-10-10) | `ffmpeg_tools.DEFAULT_TIMEOUT` = `600` s per concat MP3 e `atempo` VoxCPM; `300` s per il ripiego Edge mp3->PCM; `120` s per PCM->wav e analisi dei campioni voce; `60` s per il silenzio MP3; `10` s per ogni `ffprobe` | `ffmpeg_tools.py`, chiamanti | Prima mancavano su concat, mp3->PCM, `atempo` e silenzio: un ffmpeg bloccato teneva appeso il thread del job. Alla scadenza il chiamante degrada (silenzio, velocita' normale, concat binaria) e il log riporta `timeout dopo N s`. |
| Tolleranza durata output | `2%` in difetto rispetto al PCM sorgente | `audio_utils.py` | `_encoded_duration_ok(tolerance=0.02)` |
| Tag metadati globali | `title`, `album`, `artist`, `album_artist`, `date`, `genre`, `comment`, `description` | `audio_utils.py` | Scritti sempre quando disponibili |
| Tag stream audio | `language=ita/eng/fra...` (ISO 639-2/B) | `audio_utils.py` | `-metadata:s:a:0 language=...` (MP4 usa language per-stream) |
| Tag iTunes stik | `media_type=2` (Audiobook) | `audio_utils.py` | Apple Books classifica come audiolibro |
| Risoluzione cover M4B | `1400×1400` quadrata (JPEG q=2 MJPEG embedded) | `audio_utils.py` | `_prepare_m4b_cover_path` + `_extract_cover_from_epub` |
| Cover fallback branded | Generata automaticamente per PDF/TXT o EPUB senza cover | `audio_utils.py` | `_generate_fallback_cover`, richiede Pillow |

**Mitigazione drift linguistico voci Multilingual:**

Le voci edge-tts denominate *Multilingual* (es. `it-IT-GiuseppeMultilingualNeural`) usano un modello neurale con auto-detection della lingua per clausola: testi italiani con anglicismi isolati, acronimi o righe brevi possono essere letti parzialmente in inglese/spagnolo/portoghese. Mitigazione a due livelli:

1. **Runtime (`generate_chunk_mp3`)**: quando la voce selezionata contiene `multilingual` nel nome (case-insensitive), il chunk viene spezzato in frasi con `_split_sentences_for_tts`, sintetizzato frase per frase e riconcatenato via `_concatenate_mp3`. Contesti più corti → meno drift. Le voci monolingua (`it-IT-IsabellaNeural`, `DiegoNeural`, ecc.) non subiscono questo trattamento extra e proseguono con chiamata singola. Se la voce Multilingual non restituisce audio (`NoAudioReceived` a ogni tentativo), la frase si ritenta con una voce standard della stessa lingua (`_fallback_voice`, vedi `_EDGE_BROKEN_VOICE_SEC`) prima del silenzio. Al contrario una voce standard rotta ripiega prima su una voce della stessa locale; se il ripiego e' una Multilingual, da quel momento i suoi chunk passano anche loro dallo split per frase.
2. **Preprocessing LLM (`prompt_tts_optimization.md`, regola #14)**: il prompt DeepSeek include direttive anti-drift — acronimi lettera-per-lettera con punti separatori (`CEO` → `C.E.O.`), merge di righe molto corte, divieto di traduzione. Attivo automaticamente quando l'utente sceglie l'ottimizzazione AI del testo.

### 3.5 Voci e lingue

| Parametro | Valore | File | Riga |
|-----------|--------|------|------|
| `LANGUAGE_NAMES` | Dict di 60+ codici lingua -> nomi | `audiobook_app.py` | 566 |
| `ABM_VOXCPM_CATALOG_DIR` | `voxcpm2/voci_inventate` — cartella del catalogo di voci inventate VoxCPM con `voices.json` e `.wav` dei campioni. Dato importato dal repo `abm-voxcpm-worker`: aggiornare significa sostituire la cartella, non toccare il codice. | `voxcpm_catalog.py` | 27 |
| `ABM_VOXCPM_ENDPOINT_ID` | — Endpoint RunPod serverless del worker VoxCPM. Assente: il motore non compare fra i modelli. | `voxcpm_tts.py` | 53 |
| `ABM_VOXCPM_API_KEY` | — Chiave API RunPod. Assente: il motore non compare fra i modelli. | `voxcpm_tts.py` | 57 |
| `ABM_VOXCPM_RATE_EUR_PER_MCHAR` | — Tariffa di listino all'utente, EUR per milione di caratteri, fee di pagamento incluse. Assente o 0: il motore non compare (meglio nascosto che venduto a un prezzo non deciso). | `voxcpm_tts.py` | 61 |
| `ABM_VOXCPM_BATCH_RATE_EUR_PER_MCHAR` | `11` Tariffa del modello «ABM TTS (batch)» servito da VoxCPM (voci `voxcpm:batch:v2:<locale>/<Nome>` e `voxcpm:batch:mine:<token>`), EUR per milione di caratteri pesati con `ABM_VOXCPM_LANG_FACTOR_<LANG>`. Separata dalla tariffa del fast e da `ABM_POCKET_RATE_EUR_PER_MCHAR`. Mai gratuito (`free_quota.never_free`). `0`: batch VoxCPM nascosto (`batch_available()`). Dal 02/12/2026. | `voxcpm_tts.py` (`batch_rate_eur_per_mchar`) | 130 |
| `ABM_VOXCPM_BATCH_MIN_PRICE_EUR` | `0.50` Prezzo minimo per libro del batch VoxCPM: `user_price_eur = max(listino, minimo)`; e' anche il floor di `free_quota._premium_floor_eur`. | `voxcpm_tts.py` (`batch_min_price_eur`) | 136 |
| `ABM_BATCH_ENGINE` | `voxcpm` Motore che serve «ABM TTS (batch)»: `voxcpm` (richieste batch RunPod, serve anche R2 acceso) o `pocket` (worker su VPS, sezione 8b). Un valore fuori elenco vale `voxcpm` con un avviso. Il motore non scelto resta capace di sintesi e recovery per i job gia' registrati; Pocket a tariffa 0 (istanze del catalogo) accetta libri qualunque sia il valore. Dal 02/12/2026. | `voice_utils.py` (`batch_engine`) | 143 |
| `ABM_VOXCPM_LANG_FACTOR_<LANG>` | `zh` = `3.3`, `ja` = `2.7`, `ko` = `2.5`, altre lingue `1.0`. Moltiplica i caratteri fatturati (e la stima del costo GPU di ripiego) per la lingua TTS del job, così il prezzo per ora di audio delle scritture lente resta in linea con le lingue latine: un ideogramma dura ~3,3 lettere (audit VoxCPM giu-ott 2026: latine ~14,8 car/s, zh 4,43); giapponese e coreano sono misurati sullo stesso testo letto dalle 12 voci del catalogo (23/12/2026: latine 17,28 car/s, ja 6,42, ko 6,96). `<LANG>` è il codice ISO a due lettere maiuscolo (`_ZH`, `_JA`, …); un valore non positivo o illeggibile ricade sul default. Divide anche il tetto di caratteri gratuiti `ABM_VOXCPM_FREE_MAX_CHARS` (stesso fattore, stesse ore di audio). | `voxcpm_tts.py` (`lang_price_factor`) | 47 |
| `ABM_VOXCPM_ETA_START_S` | `240` Secondi fissi (accensione, montaggio) della durata stimata di un libro Fast mostrata nella stima ("parte subito, completamento stimato fra circa ..."). Calibrata sui job di prod 04/10-12/11/2026. | `voxcpm_tts.py` (`estimate_completion`) | 380 |
| `ABM_VOXCPM_ETA_CHARS_PER_S` | `300` Caratteri al secondo (pesati con `lang_price_factor`) della stessa stima: 2 M car in ~1,9 h, 50 k car in ~7 min. Minimo 1. | `voxcpm_tts.py` (`estimate_completion`) | 380 |
| `ABM_VOXCPM_FREE_THRESHOLD_EUR` | `0.50` Sotto questo importo il job è gratuito, come per Gemini e Speechify. | `voxcpm_tts.py` | 70 |
| `ABM_VOXCPM_MIN_COST_EUR` | `0.50` Importo minimo fatturato per un job VoxCPM quando la quota gratuita mensile non copre. Si applica al residuo dopo la quota, mai al lordo. | `free_quota.py` | 164 |
| `ABM_VOXCPM_FREE_MAX_CHARS` | `100000` Cap di caratteri del **libro intero** (non della selezione di capitoli) oltre il quale una voce VoxCPM non è mai gratuita: sotto soglia e con quota capiente si paga comunque il floor `ABM_VOXCPM_MIN_COST_EUR` (`decision()` risponde `free_cap_exceeded`, il 402 di `/api/generate` è il generico `payment_required`, non `free_quota_exhausted`; il flag viaggia come `free_cap_exceeded` sia nel 402 sia in `/api/combined_estimate`, e la UI ne ricava la nota `free_cap_note` — senza, l'utente vede lo stesso importo minimo su ogni selezione con il credito mensile ancora capiente e nessuna causa visibile, richiesta di assistenza del 21/09/2026). Nato con l'incidente del 21/09/2026: il worker GPU costa per accensione e un libro grande letto un capitolo per generazione resta un libro grande. Il valore è in caratteri latini: per la lingua TTS della stima si divide per `ABM_VOXCPM_LANG_FACTOR_<LANG>` (zh: 100000 / 3,3 = 30303 ideogrammi), e `free_cap_chars` riporta il tetto effettivo. Solo VoxCPM; `0` disattiva. Il conteggio usa `info.total_chars` (sopravvive allo spill dei testi), con fallback alla somma dei `char_count` dei capitoli. | `free_quota.py` | `_premium_free_max_chars` |
| `ABM_VOXCPM_COST_USD_PER_MCHAR` | `0.91` Costo GPU misurato (RTX 4090, 2026-08-04). **Ripiego**: alimenta l'audit del margine solo per i job senza righe di fattura RunPod (generati prima del §17.7). Mai il prezzo all'utente. | `voxcpm_tts.py` | 66 |
| `ABM_VOXCPM_USD_PER_HOUR` | `0.75` Tariffa oraria in USD della scheda dell'endpoint RunPod — il default e' la RTX PRO 6000 Blackwell MIG 1g.24gb (4 vCPU, 47 GB RAM), "24 GB" in console: 0,75 dal listino letto il 04/11/2026 (prima 0,69). Base del costo reale dell'audit del margine: i secondi di `executionTime` di ogni job piu' `_AVVIO_WORKER_S` / `_STACCO_FRA_JOB_S` (vedi sotto). **Scriverla e' una dichiarazione**: se c'e', vale per tutti i job e il listino interno per scheda (MIG 0,75 / A40 1,22 / 4090 1,10 USD/h) non si consulta piu'. Assente: ogni job si paga alla tariffa della scheda su cui e' davvero girato, con 0,75 come ripiego per le schede fuori listino. Mai il prezzo all'utente. | `voxcpm_tts.py` | 137 |
| `ABM_VOXCPM_CONCURRENCY` | `32` Chunk in volo dentro un singolo job del worker. | `voxcpm_tts.py` | 74 |
| `ABM_VOXCPM_DEAD_ENGINE_PAUSE_SEC` | `15` Pausa prima di risottomettere un capitolo dopo `VoxcpmMotoreCompromesso`: lascia uscire il worker guasto (grazia di spegnimento 10 s) invece di ricevere rimbalzi da lui. | `voxcpm_tts.py` | 249 |
| `ABM_VOXCPM_SEGMENT_MAX_CHUNKS` | `300` Tetto di chunk per job VoxCPM: un capitolo piu' lungo si sintetizza a segmenti (un job ciascuno, tagli dopo una fine di frase), riusabili uno per uno. 0 = capitoli mai spezzati. | `chunk_reuse.py` | 474 |
| `_CONCURRENCY_SHRINK` (costante) | `0.75` Riduzione della concorrenza a ogni rifacimento di un capitolo VoxCPM (32 -> 24 -> 18, floor 4); prima un quarto. | `voxcpm_tts.py` | 1018 |
| `SILENCE_PATCH_RETRIES` (costante) | `2` Giri in cui si rimandano al worker solo i chunk VoxCPM usciti a silenzio, ricucendone l'audio nel PCM del capitolo coi `chunk_samples`, prima di rifare il capitolo intero (v3.216.0, incidente ie9bRXAg 03/12/2026). Contatori `silenzi_rattoppati` e `chunk_scaduti` nell'audit (`worker_silences_patched`, `worker_chunk_timeouts`). | `voxcpm_tts.py` | `SILENCE_PATCH_RETRIES` |
| `_FILA_MIN_NUMERI` (costante) | `5` Numeri di seguito (con separatori, `%`, parentesi; le caselle vuote `—` contano come parte della fila ma non come numeri) oltre i quali `togli_file_di_numeri` toglie la fila dal chunk che parte per il worker. Sono le tabelle appiattite dal PDF: VoxCPM non chiude la sequenza, il chunk supera i 180 s del worker e il capitolo cade come motore compromesso a ogni ritentativo (30/10/2026, job `wUwQYx3g`, libro perso all'80%). Sul chunk e non nel piano: il piano e i chunk riusabili non cambiano. Log `capitolo ...: tolte file di numeri (tabelle) dai chunk ...`. Sul libro dell'incidente tocca 4 chunk su 3211, tutti righe di tabella. v3.166.6 | `voxcpm_tts.py` | 1350 |
| `ABM_VOXCPM_CHUNK_CHARS` | `280` Tetto di caratteri per chunk delle voci `voxcpm:` (clamp 40–2000). Il worker non rispezza i chunk ricevuti: oltre questo tetto il timbro deriva dentro il chunk. Deve coincidere con `ABM_VOXCPM_CHUNK_MAX_CHARS` dell'endpoint. Sceso da 300 a 280 l'11/9/2026: `tts_split._pick_sentence_slack` concede a una frase il 15% di sforamento pur di non spezzarla sulle virgole (tetto effettivo 322), e partire da 280 tiene quel tetto vicino ai 300 misurati sul worker. | `voxcpm_tts.py` | 98 |
| `ABM_VOXCPM_QUEUE_TIMEOUT_S` | `900` Quanto si aspetta in coda un job VoxCPM prima di dichiarare l'endpoint saturo. Scaduto, il job si cancella e non si ritenta. | `voxcpm_tts.py` | 245 |
| `ABM_VOXCPM_JOB_TIMEOUT_S` | `1800` Quanto puo' durare l'esecuzione di un job VoxCPM. Scaduto, il job si cancella (RunPod fattura a secondi) e si ritenta. Ogni job porta a RunPod `policy.executionTimeout` = questo valore + `_EXEC_TIMEOUT_MARGINE_S` (120 s), cosi' l'Execution Timeout della console non puo' scendere sotto il tetto del client (24/09/2026: console a 600 s, capitoli lunghi chiusi con `FAILED executionTimeout exceeded`, ora trattato come `VoxcpmBloccato` e ritentato). | `voxcpm_tts.py` | 249 |
| `ABM_VOXCPM_POLL_S` | `2` Intervallo fra due sonde su `/status`. | `voxcpm_tts.py` | 253 |
| `ABM_VOXCPM_SEGMENT_MAX_CHUNKS` | `120` (era 300 fino al 13/12/2026) Tetto di chunk per job VoxCPM: un capitolo piu' lungo va in segmenti, un job ciascuno. A 300 un capitolo di 50.092 caratteri (o5aJtd, 12/12/2026) e' passato oltre l'Execution Timeout. `0` = capitoli mai spezzati. Un capitolo consegnato intero con un tetto piu' alto si riusa intero (`_voxcpm_reusable_indices`). | `chunk_reuse.py` | 506 |
| `ABM_VOXCPM_BATCH_CHARS` | `12000` Tetto di caratteri per un job RunPod che porta piu' capitoli consecutivi (lotto); il PCM si ritaglia coi `chunk_samples` del worker. Un capitolo piu' lungo va da solo. `0` = un job per capitolo. Se il worker non manda `chunk_samples` il job torna da solo a un capitolo per job. | `generation_engine.py` | 3848 |
| `ABM_VOXCPM_JOBS` | `2` Job VoxCPM di un libro in volo su RunPod insieme (`PostiRunpod`, primo ingresso nell'ordine dei lotti). Il posto copre il solo job: lo scaricamento del PCM da R2 avviene a posto libero, mentre il lotto successivo e' gia' sul worker, che cosi' non supera l'idle timeout dell'endpoint. Thread del pre-pass = il doppio. Ogni job in piu' e' un'accensione in piu' se l'endpoint deve scalare. | `voxcpm_tts.py` | 2334 |
| `ABM_VOXCPM_TRANSPORT` | `run` Come si sottomettono i lotti VoxCPM: `run` (un job `/run` per lotto, la produzione) o `batch` (tutti i lotti del libro in un batch RunPod `/batch`: worker dedicati, coda fino a 24 h, niente riaccensioni fra un lotto e l'altro; i lotti non consegnati si rifanno via `/run`). Il batch consegna solo via R2; l'id del batch si persiste nel job (`voxcpm_batch_id`) e il recovery lo riprende. Solo per l'istanza del catalogo gratuito (spec catalogo §5.3): con `ABM_BASE_URL` https pubblico (la produzione) l'env si ignora con un warning e resta `run` (`env_utils.batch_transport`, condiviso col batch Gemini, §7.12), perche' la coda del batch ritarderebbe di ore il libro del cliente (decisione 05/11/2026). Non riguarda le voci `voxcpm:batch:` del modello «ABM TTS (batch)», che vanno in batch sempre, anche in produzione: il cliente l'ha scelto e paga il listino batch (`transport(voice)`, coda di ammissione in `ABM_VOXCPM_BATCH_MAX_ACTIVE`). | `voxcpm_tts.py` | 2380 |
| `ABM_VOXCPM_BATCH_POLL_S` | `60` Secondi fra due letture dello stato del batch (floor 5). | `voxcpm_tts.py` | 2600 |
| `_AVVIO_WORKER_S` / `_STACCO_FRA_JOB_S` | `20` / `3` (costanti) Secondi che l'audit aggiunge all'`executionTime` dei job `/run` in `gpu_cost_usd`: 20 al primo job di ogni worker visto dal libro (avvio del container fino al primo job e pausa prima della sospensione, con o senza coda), 3 a ogni job successivo sullo stesso worker. Il build del modello (~170 s) e' gia' dentro l'esecuzione del primo job: fino al 04/12/2026 l'audit aggiungeva 148 s per accensione (128 su A40/4090) con soglia di coda 30 s, cioe' lo stesso build due volte quando scattava; la soglia escludeva la maggior parte dei worker, che non pagavano nulla, e i due errori quasi si compensano: ricalcolato lo storico set-dic 2026 (1550 libri `/run`), il costo scende del 2,7% (253,93 -> 247,03 EUR). Misura del 04/12/2026, Billing Explorer orario contro log dei worker: ~12-25 s per worker, ~3 s fra job; i minuti fino alla chiusura del container non si pagano. Nel record di audit finiscono in `gpu_cold_start_seconds`; `gpu_cold_starts` conta i worker visti. | `voxcpm_tts.py` | 105 |
| `ABM_VOXCPM_BATCH_COST_FACTOR` | `0.71` Quota della tariffa oraria della scheda che RunPod fattura alle richieste batch, nel costo reale dell'audit (`gpu_cost_usd`): misurata dal Billing Explorer il 04/12/2026, 0,53 $/h nelle ore dei batch contro 0,75 del `/run` sulla MIG, tre batch su due fasce orarie (RunPod non pubblica lo sconto). Le righe batch (`batch: True`) non pagano nemmeno l'accensione: il loro `delayTime` e' l'attesa del batch e il build del modello e' gia' nell'`executionTime` della prima richiesta. Floor 0; `1` = nessuno sconto. L'audit scrive `gpu_batch_exec_seconds` e `gpu_batch_cost_factor` per ricalcolare lo storico. Mai il prezzo all'utente. | `voxcpm_tts.py` (`batch_cost_factor`) | 142 |
| `_BATCH_RILETTURE` / `_BATCH_RILETTURA_PAUSA_S` | `3` / `30` (costanti) Riletture dell'elenco dei risultati di un batch finito quando mancano lotti, a 30 s l'una, prima di rifarli via `/run`. Nate dall'incidente del 04/12/2026: prima lettura con 27 lotti su 61 piu' 15 doppioni `<id>-e1`, 34 capitoli rifatti a tariffa piena. L'elenco si pagina fino a `total` anche con `hasMore` falso; una riga di un lotto gia' consegnato e' un doppione, non si scarica e non entra nel conto. Un batch chiuso dal tetto `ABM_VOXCPM_BATCH_TIMEOUT_S` non si rilegge. | `voxcpm_tts.py` | 2581 |
| `ABM_VOXCPM_BATCH_TIMEOUT_S` | `93600` (26 h) Tetto all'attesa del batch: oltre, il batch si cancella (le richieste in coda non si pagano) e i lotti non finiti vanno via `/run`. Conta dalla creazione del batch (`voxcpm_batch_created_at`, persistita nel job e nel descrittore), non dall'ultimo riavvio. | `voxcpm_tts.py` | 2400 |
| `ABM_VOXCPM_BATCH_MAX_ACTIVE` | `8` Batch VoxCPM attivi insieme su RunPod (floor 1): l'endpoint ne tiene al massimo dieci. Oltre, il libro aspetta in ABM nella coda di ammissione (`voxcpm_batch_queue`), in ordine di ingresso (`voxcpm_batch_queued_at`, persistito: dopo un riavvio la fila si ricompone uguale); un batch ripreso dal recovery entra subito anche oltre il tetto. In coda `job["book_queue"]` porta `state=queued` e la posizione, durante il batch `state=batch` con `done`/`total`; il libro in coda non conta nel tetto `ABM_MAX_CONCURRENT_GLOBAL`. Le voci `voxcpm:batch:` vanno sempre in batch, anche in produzione (`voxcpm_tts.transport(voice)`). Le durate dei batch finiti (ultimi 50) stanno in `_voxcpm_batch_stats.json` nella cartella dati: la mediana (`typical_duration_s`) da' attesa e consegna stimate. Dal 03/12/2026. | `voxcpm_batch_queue.py` | 53 |
| `ABM_VOXCPM_PROGRESS` | `1` Il client ascolta gli avanzamenti parziali del worker (`chunks_done` dal polling di `/status`) e la barra si muove coi chunk. A `0` la barra torna a muoversi solo a capitolo consegnato: interruttore da girare se il polling dovesse mai pesare, senza ricostruire l'immagine sulla GPU. | `voxcpm_tts.py` | 506 |
| `ABM_MAX_VOXCPM_TEXT_CHARS` | Cap caratteri testo per job con voce VoxCPM. Default = `ABM_MAX_SPEECHIFY_TEXT_CHARS` (a sua volta `800000` di default). Selezione via `_max_text_chars_for_voice(voice)` quando `voice` inizia per `voxcpm:`. | `audiobook_app.py` | 504 |
| `ABM_VOXCPM_DIGEST` | `1` Digest quotidiano dei ritentativi delle code tagliate, spedito a `ABM_ADMIN_EMAIL` una volta per giornata (sempre quella di **ieri**, in UTC: un giorno ancora aperto darebbe conti parziali). Valori falsi: `0`/`false`/`off`/`no`. Senza `ABM_ADMIN_EMAIL` o senza SMTP non parte comunque. Il giorno gia' spedito e' segnato in `voxcpm_digest_last.txt` dentro `ABM_DATA_DIR`, cosi' un riavvio non salta ne' duplica una giornata. Senza `ABM_DATA_DIR` il digest non parte (prima il marker finiva nella cartella corrente). | `email_service.py` | 41 |
| `ABM_VOICE_CLONE_MIN_SEC` / `ABM_VOICE_CLONE_MAX_SEC` | `17` / `26` — finestra di durata del parlato (silenzi ai bordi esclusi) accettata dal gate del campione vocale (voci campionate, D7). Minimo sceso da 18 a 17 il 21/12/2026: letture complete da 17,6 s venivano scartate. | `voice_clone_audio.py` | `gate_from_env`, 263 |
| `ABM_VOICE_CLONE_MIN_BAND_RATIO` | `0.60` — banda utile minima del campione vocale, in frazione di Nyquist (7200 Hz sui 24 kHz della pipeline). Sotto questa soglia lo scarto è `vc_gate_band`. Tarata su misure reali: una registrazione sana a 44,1 kHz arriva a 0,71, una a 16 kHz a 0,65, la banda telefonica a 0,35. | `voice_clone_audio.py` | `gate_from_env` |
| `ABM_VOICE_CLONE_MAX_CER` | `0.25` — soglia di CER (faster-whisper contro la frase guidata) sopra la quale il campione e' respinto con `vc_gate_text`. Da calibrare su registrazioni reali nelle nove lingue prima del rilascio. Accetta la virgola decimale. | `voice_clone_audio.py` | `max_cer`, 473 |
| `ABM_VOICE_CLONE_ASR` | `1` — `0` salta la verifica ASR (solo sviluppo). | `voice_clone_audio.py` | `asr_enabled`, 469 |
| `ABM_VOICE_CLONE_ASR_MODEL` | `base` — modello faster-whisper su CPU (`base` ~150 MB, `small` ~460 MB), scaricato al primo uso in `ABM_DATA_DIR/whisper/`, caricato a richiesta e scaricato dalla RAM dopo 600 s di inattivita' (`ASR_IDLE_UNLOAD_SEC`). Impronta stimata 0,4-0,6 GB per `base`: verificare contro la RAM libera di produzione. | `voice_clone_audio.py` | `_asr_model_name`, 477 |
| `ABM_VOXCPM_PREFIX_TARGET_SEC` | `8` — durata cercata, in secondi, del campione che parte verso VoxCPM come prefisso (voci di catalogo e voci campionate). Il campione si taglia alla fine della frase piu' vicina a questa durata e parte con la trascrizione di quel pezzo soltanto; `0` = campione intero, com'era fino al 18/11/2026 (leva di rollback, vale dal job successivo). Il punto si trova con faster-whisper (lo stesso modello di `ABM_VOICE_CLONE_ASR_MODEL`; con `ABM_VOICE_CLONE_ASR=0` niente taglio) e si calcola una volta per voce: resta in `<ABM_DATA_DIR>/voxcpm_prefissi.json` (chiave: id di catalogo o `mine:<id record>`, mai il token; retention `_PREFISSI_KEEP_DAYS` = 180 giorni dal calcolo, poi si rifa'). Dove un punto sicuro non c'e' parte il campione intero. Costanti del taglio: `PREFIX_MIN_SEC` 5 s (prefisso minimo), `PREFIX_KEEP_SEC` 3 s (un taglio deve togliere almeno tanto), `PREFIX_MIN_PAUSE_SEC` 0,12 s, `PREFIX_TAIL_SEC` 0,25 s, `PREFIX_CHECK_CHARS` 24 e `PREFIX_MAX_CER` 0,25 (confronto fra testo e trascrizione sui due lati del taglio), `PREFIX_ASR_TIMEOUT_SEC` 30 s; whisper occupato = campione intero e nuovo tentativo dopo `_PREFISSI_RETRY_SEC` 600 s. | `voice_clone_audio.py`, `voxcpm_tts.py` | `prefix_target_sec`, 794; `_prefisso_corto`, 1123 |
| `ABM_VOXCPM_STOP_MIN_FACTOR` | `1.6` — durata minima di un chunk VoxCPM. `clone_block` manda al worker `stop_min_cps` = passo del campione intero della voce (caratteri della trascrizione / secondi) per questo fattore: sotto la durata che ne risulta il worker non accetta lo stop del modello. `0` = leva spenta (vale dal job successivo). Misure del 17/11/2026: letture intere mai oltre 1,42 volte il passo del campione, mozzate di netto da 1,7 in su. **Richiede il worker `abm-voxcpm-worker` a5e9a86 o successivo sull'endpoint di produzione**: un'immagine piu' vecchia rifiuta i job che portano la leva. | `voxcpm_tts.py` | `stop_min_factor`, `_passo_minimo` |
| `ABM_VOXCPM_STOP_EXTRA_STEPS` | `1` — passi che il worker genera ancora dopo lo stop del modello (`stop_extra_steps` in `clone_block`, un passo = 0,16 s di audio). Chiude l'ultima sillaba che lo stop lascia brusca e che la verifica del worker ricomprerebbe. `0` = leva spenta (vale dal job successivo); valori sopra 1 sono riportati a 1. Misure del 18-19/11/2026, 111 chunk x 3 semi: voce campionata 31 -> 17 sospetti su 333 letture con 1 passo, 51 con 2; catalogo Marco 4 -> 3 (19 con 2), Chiara 2 -> 1. Stesso requisito di worker di `ABM_VOXCPM_STOP_MIN_FACTOR`. | `voxcpm_tts.py` | `stop_extra_steps` |
| `ABM_VOICE_CLONE_ASR_TIMEOUT_SEC` | `120` — timeout della trascrizione; scaduto, il campione non passa (`vc_gate_asr_unavailable`). | `voice_clone_audio.py` | `_asr_timeout`, 481 |
| `ABM_VOICE_CLONE_BREATHS` | `1` — attenua i respiri nelle pause del campione vocale prima di salvarlo (`sample.wav`): -18 dB dentro ogni pausa con sotto il fondo d'ambiente del campione stesso, mai lo zero digitale (rende la voce robotica). Porting di `tools/gemini/attenua_respiri.py` del worker, approvato all'ascolto il 4/10/2026 sulle voci di catalogo. Il gate giudica la registrazione prima del trattamento; col fondo sopra -55 o sotto -90 dB, o senza pause, il campione resta com'e'. `0` lo spegne. | `voice_clone_audio.py` | `attenua_respiri` |
| `ABM_VOICE_CLONE_SAMPLE_TTL_H` | `24` — vita di un campione approvato ma non pagato (`sample_ok`); oltre, file e record vengono rimossi da `purge_stale_drafts`. | `voice_clone.py` | `sample_ttl_sec`, 92 |
| `ABM_VOICE_CLONE_RETENTION_DAYS` | `365` — retention della voce, rinnovata a ogni uso (`touch_used`). | `voice_clone.py` | `retention_sec`, 96 |
| `ABM_VOICE_CLONE_ENABLED` | Interruttore della feature voci campionate. `0`/`false`/`no`/`off` spengono gli endpoint `/api/voice_clone/*` (404 `voice_clone_disabled`), la chiave `_mine` di `/api/voices`, lo sweeper e il recovery. | `voice_clone.py` | `enabled`, 132 |
| `ABM_EUR_CLONED_VOICE` | Prezzo fisso in EUR della voce campione (§7.1); virgola decimale ammessa; `<= 0` = gratis (pannello pagamento saltato, `payment.type="free"`). | `payment.py` | `EUR_CLONED_VOICE`, 64 |
| `ABM_VOICE_CLONE_MAX_UPLOAD_MB` | Dimensione massima del campione caricato (413 `too_large` oltre). Minimo 1. | `voice_clone.py` | `max_upload_mb`, 145 |
| `ABM_VOICE_CLONE_DEMO_RETRIES` | Tentativi per ogni frase demo sul worker prima di `demo_failed` (pausa 2^n s, tetto 30 s). Minimo 1. | `voice_clone.py` | `demo_retries`, 141 |
| `ABM_VOICE_CLONE_DENOISE` | `1` — pulizia ZipEnhancer del campione sul server, una volta per voce (all'avvio delle demo, e all'avvio del processo per l'arretrato: thread `vc-denoise-backfill`). Gira in un processo figlio a `nice 10`; pesi del modello (19 MB), config di modelscope (`_config/`) e cache numba (`_numba/`) stanno in `ABM_DATA_DIR/modelscope/`, cartella riservata (mai job dir). In prod non era mai riuscita fino alla v3.154.2: con `ProtectHome`/`ProtectSystem` del servizio modelscope non poteva creare `~/.modelscope` (E1022). Misura in prod del 23/10/2026: campione da 26 s pulito in 89 s, picco 1,3 GB di RAM. `0` la spegne. | `voice_denoise.py` | `enabled`, 55 |
| `ABM_VOICE_CLONE_DENOISE_THREADS` | `2` — thread torch/OMP/MKL del figlio della pulizia. Minimo 1. | `voice_denoise.py` | `_threads`, 60 |
| `ABM_VOICE_CLONE_DENOISE_TIMEOUT` | `900` s — oltre, la pulizia fallisce (`DenoiseFailed`) e il campione resta com'era. | `voice_denoise.py` | `_timeout`, 64 |

**Costanti interne (non configurabili):**

- `RESUME_TOKEN_DAYS = 30` — validita' del link di ripresa (`/vc/<token>/resume`) inviato per email.
- `SWEEP_INTERVAL_SEC = 3600` — intervallo fra due cicli dello sweeper del ciclo di vita (`voice_clone.sweep`).
- `EXPIRY_WARN_SEC = 30 * 86400` (30 giorni) — avviso di scadenza verso il proprietario.
- `DEMO_FAILED_RELAUNCH_SEC = 6 * 3600` (6 ore) — attesa prima di un nuovo tentativo automatico su `demo_failed`.
- `DEMO_FAILED_REFUND_SEC = 7 * 86400` (7 giorni) — scadenza del rimborso automatico da `demo_failed`.
- `APPROVAL_REMINDER_SEC = (24 * 3600, 7 * 86400)` (24 ore e 7 giorni) — istanti dei promemoria da `demos_ready`.
- `APPROVAL_REFUND_SEC = 30 * 86400` (30 giorni) — rimborso automatico se la voce resta in `demos_ready` senza approvazione.
- `RECORD_PURGE_SEC = 90 * 86400` (90 giorni) — purga del record dopo l'ingresso in uno stato terminale (`refunded`/`expired`/`deleted`).
- `SPEED_MIN = 0.70`, `SPEED_MAX = 1.30`, `SPEED_STEP = 0.05`, `SPEED_DEFAULT = 1.0` (`voice_clone.py`) — velocita' della voce campionata impostata dal proprietario (pannello «Le tue voci» sul dispositivo creatore, `POST /api/voice_clone/<id>/speed`, oppure pagina del link email `/vc/<manage_token>/devices` → `POST /vc/<token>/speed`). E' un moltiplicatore salvato nel record (`speed`) e vale per tutti i dispositivi che condividono la voce; valori fuori scala o sporchi ripiegano sul default. Il cursore dell'utente in generazione si applica sopra: passo al worker = `PASSO_VOCE_CAMPIONATA × speed × (1 + cursore)`, clamp 0,5–2,0.
- `PASSO_VOCE_CAMPIONATA = 1.0` (`voxcpm_tts.py`) — base del passo delle voci `voxcpm:mine:` (passo nativo del worker, lo stesso delle prove). Fino al 17/09/2026 le voci campionate prendevano il default del catalogo `0.93`: le voci esistenti ora suonano ~7,5% piu' veloci a parita' di impostazioni. Il passo della voce si **congela sul job** al primo avvio (`job["voxcpm_voice_pace"]`, persistito nel descrittore `pending_jobs` e riletto dal recovery): un cambio di velocita' a libro in corso non mescola due passi nello stesso audiolibro.
- `CONFIRM_TTL_SEC = 900` (15 minuti) — validita' del codice di conferma del claim.
- `CONFIRM_MAX_TRIES = 5` — tentativi di conferma prima del lock.
- `CONFIRM_LOCK_SEC = 900` (15 minuti) — durata del lock post-esaurimento tentativi.
- `STALE_INFLIGHT_SEC = 3600` (1 ora) — `paid`/`demos_generating` senza cambio di stato oltre questa soglia vengono rilanciati dallo sweeper (guardia anti-stallo, I1).
- `VOX_DEMO_MAX_TRIES = 10`, `VOX_DEMO_RETRY_MAX_SEC = 24 * 3600` (`voice_clone.py`) — clip VoxCPM di una voce nata nello studio, generate in background dopo l'approvazione (`vox_demo`): al boot `recover` riprende quelle in volo; lo sweeper rilancia quelle ferme da `STALE_INFLIGHT_SEC` e quelle fallite, con attesa di 1 h raddoppiata a ogni tentativo (tetto 24 h) fino a 10 tentativi. Poi, o se VoxCPM rifiuta il campione (`unusable`), la voce resta del solo studio.
- `RESEND_MAX = 3` / `RESEND_WINDOW_SEC = 86400` — resend manuale (§ sotto): 3 invii per voce in una finestra scorrevole di 24h, tracciata in `rec["resend_ts"]` (non un bucket per-IP).
- `RESUME_DEVICES_MAX = 10` (in `routes_voice_clone.py`) — dispositivi diversi che possono autorizzarsi tramite lo stesso link di resume (`/vc/<token>/resume`) prima del 409; lo stesso tetto, contato a parte, vale per i dispositivi aggiunti dal proprietario connesso all'account (`/vc/<token>/devices/use`, `via="account"`).

**Rate limit (in `audiobook_app.py`, `_ip_rl_check`):**

- `vc_sample`: 10/min e 30/ora per IP; 10/min e 10/ora per cid.
- `vc_claim_cid`: 5/min e 5/ora per cid.

**Resend (`voice_clone.check_and_record_resend`, non `_ip_rl_check`):**

- `vc_resend`: 3 invii per voce (clone_id) in una finestra scorrevole di 24h (`RESEND_MAX`/`RESEND_WINDOW_SEC`), non un bucket per-IP — il limite segue la voce, non il dispositivo che lo richiede.

**Log della activity:**

- `VOICE_CLONE_*` — registrati con il solo id pubblico della voce, mai email, token ne' identificativi dell'owner.

I quattro numeri del digest — necessari, riusciti, falliti, non tentati — si ricavano dai campi `worker_verify_*` che `generation_engine` scrive nel libro mastro (`gemini_cost_audit_YYYY-MM.jsonl`, righe con `"provider": "voxcpm"`): `worker_verify_chunks` i chunk passati sotto l'ASR del worker, `worker_verify_sospetti` i ritentativi giudicati necessari, `worker_verify_rinunciati` i sospetti lasciati fuori dal tetto `ABM_VOXCPM_VERIFY_MAX_FRAC` del worker, `worker_verify_giri` i giri di rigenerazione spesi. I record scritti prima di questa versione non li hanno: il digest li conta a parte, come «job senza misure». Dal 3 settembre 2026 ci sono anche `worker_verify_numerali` (code in cui compariva un numero) e `worker_verify_falsi_numerali` (di quelle, gli allarmi che il rilevatore ha spento perche' l'unica differenza era la grafia: l'ASR scrive «1967» dove il testo dice «millenovecentosessantasette»). Sono ritentativi non comprati, non difetti recuperati, e stanno in un riquadro loro; i job di un worker precedente alla regola si contano come «ciechi sui numeri», perche' uno zero li' vorrebbe dire «nessun numero in giro».


**Dataset delle code tagliate** (`<ABM_DATA_DIR>/voxcpm_code_tagliate_YYYY-MM.jsonl`, dal 15 settembre 2026). Il libro mastro conta le code che il worker ha consegnato ancora tagliate (`worker_code_tagliate`), ma un conteggio non dice **che cosa** sia il difetto: se la frase fosse davvero mozza, o se ad allarmarsi a vuoto fosse il confronto con l'ASR o la misura del segnale. Il worker allega a ogni chunk difettoso il giudizio per esteso in `verify_details`, e fino a oggi l'app lo buttava via. Ora `generation_engine._write_voxcpm_tails_dataset` ne scrive **una riga per difetto** (append-only, lock, mensile, sotto la stessa data dir del libro mastro), su job completati e falliti allo stesso modo. Campi: `ts`, `job_id`, `voice_id`, `language`, `outcome`, `capitolo`, `chunk`, `coda_attesa` (gli ultimi 60 caratteri del testo ripulito mandato al worker, la stessa finestra di `verifica.CODA_CAR`), `detto` (la coda come l'ASR l'ha sentita) e le misure del giudizio: `scoperti`, `scoperti_grezzi`, `caduta`, `silenzio_ms`, `resa`, `livello`, `mozza`, `conclamato`, `fioco`, `numeri`, `sospetto`. Le chiavi assenti nel giudizio non vengono inventate. Sui libri senza code tagliate il file non nasce; l'ordine di grandezza e' di qualche KB per libro difettoso. Le stesse righe finiscono nel log dell'app, le prime cinque per capitolo (`coda tagliata: chunk N | attesa: ... | udita: ...`). **Retention:** manuale, come per il libro mastro.

### 3.6 Cleanup (pulizia automatica)

| Parametro | Valore | File | Riga |
|-----------|--------|------|------|
| `CLEANUP_GRACE_AFTER_DOWNLOAD_SEC` | `300` (5 min dopo download diretto) | `audiobook_app.py` | 3898 |
| `CLEANUP_HEARTBEAT_TIMEOUT_SEC` | `60` (heartbeat perso = browser chiuso; alias di `job_liveness.TIMEOUT_SEC`. Studio: `ABM_FISH_ABANDON_SEC`, 30 minuti. Libro pagato: mai, anche senza email) | `cleanup.py` | 134 |
| `CLEANUP_DONE_UNCLAIMED_SEC` | `43200` (12 ore di silenzio della pagina prima di togliere un libro finito, mai scaricato e senza email; fino a v3.225.1 valeva `CLEANUP_HEARTBEAT_TIMEOUT_SEC`. A libro finito lo stream SSE si chiude e resta solo il beacon ogni 10 s, che una scheda in secondo piano rallenta a uno al minuto: il 16/12/2026 il cleanup ha cancellato 9 h 45 min di audio dopo 63 s di silenzio, con la pagina aperta. Chiudere la scheda a libro finito non manda cancel, quindi e' l'unica uscita del ramo) | `cleanup.py` | 142 |
| `CLEANUP_INTERVAL_SEC` | `60` (check ogni 60 secondi) | `audiobook_app.py` | 3900 |
| `CLEANUP_ORPHAN_DIR_AGE_SEC` | `7200` (2 ore, cartelle orfane rimosse) | `audiobook_app.py` | 3901 |
| `_RESERVED_DATA_DIRS` | `user_voices`, `voices`, `accounts`, `logs`, `user_archive`, `modelscope` (piu' la cartella di `ABM_ACTIVITY_LOG_DIR` se sta nel data dir): mai job dir, ne' su disco ne' sul cold. Le cartelle che iniziano con `_` sono escluse a prescindere | `cleanup.py` | 162 |

**Retention per stato (stato job → politica di conservazione):**

- `analyzed` → 3 min dopo l'ultimo heartbeat (anteprima mai avviata)
- `optimizing` → cancellato se heartbeat perso per >60s (30 min se prosegue da solo con una voce dello studio) / tenuto in vita con email o se pagato
- `optimized` → **retention per-job dal `opt_completed_at`**: `EMAIL_FILE_RETENTION_SEC` (default 18h, `ABM_JOB_RETENTION_SEC`) per voci standard, `GEMINI_FILE_RETENTION_SEC` (default 48h, `ABM_GEMINI_JOB_RETENTION_SEC`) quando `job["voice"]` è PREMIUM (Gemini, Speechify, VoxCPM). Selezione via `_retention_for_job(job)`. Indipendente dalla presenza di email registrata e dallo stato del browser. Garantisce che il bottone "Scarica progetto ottimizzato (.abm)" nell'UI continui a funzionare per il periodo configurato dalla fine dell'ottimizzazione AI, allineando lo scenario interactive a quello batch-email.
- `generating` → tenuto in vita se email registrata o libro pagato; altrimenti heartbeat timeout 60s, 30 min per lo studio (`job_liveness`)
- `done` → 5 min dopo download diretto / `EMAIL_FILE_RETENTION_SEC` dall'invio email / `CLEANUP_DONE_UNCLAIMED_SEC` (12 h) di heartbeat perso senza download, contate dalla fine del libro se piu' recente; un libro pagato senza email resta almeno quanto uno consegnato via email
- `error` → 2 min di grazia per leggere il messaggio

### 3.7 SEO e template

| Parametro | Valore | File | Riga |
|-----------|--------|------|------|
| Metadati SEO della home | Titolo, descrizione e parole chiave per ogni lingua | `content/seo/meta.json` | — |
| `_SUPPORTED_LANGS` | `['it', 'en', 'fr', 'es', 'de', 'zh']` | `audiobook_app.py` | 3823 |
| `HTML_TEMPLATES` | Dict di template HTML pre-renderizzati per lingua | `audiobook_app.py` | 3827 |
| `HTML_TEMPLATE` | Fallback al template inglese | `audiobook_app.py` | 3837 |

---

## 4. Costanti di parsing EPUB (`epub_to_tts.py`)

### 4.1 Filtri HTML

| Parametro | Valore | File | Riga |
|-----------|--------|------|------|
| `TAGS_TO_REMOVE_WITH_CONTENT` | Set di 25 tag HTML scartati (script, style, nav, aside, footer, header, figcaption, figure, table, svg, math, code, pre, sup, sub, noscript, iframe, object, embed, canvas, form, input, select, textarea, button, map, area) | `epub_to_tts.py` | 48 |
| `BLOCK_TAGS` | Set di tag blocco: `p, div, h1-h6, li, blockquote, section, article, br, hr` | `epub_to_tts.py` | 57 |
| `HEADING_TAGS` | `{"h1", "h2", "h3", "h4", "h5", "h6"}` | `epub_to_tts.py` | 63 |

### 4.2 Filtri CSS e EPUB semantici

| Parametro | Valore | File | Riga |
|-----------|--------|------|------|
| `CLASSES_TO_SKIP` | Set di 40+ pattern di classi CSS da escludere | `epub_to_tts.py` | 66 |
| `EPUB_TYPES_TO_SKIP` | Set di 30+ tipi semantici EPUB3 da escludere | `epub_to_tts.py` | 94 |
| `_NOTE_MARK_RE` / `NOTE_BODY_MAX_CHARS` | Note con ritorno al testo (`_drop_backlinked_notes`, in testa a `html_to_text`): rimando `<a id="Y" href="#X">` in `<sup>` (o fuori se il testo e' `[1]`, `(2)`, `*`) e nota con id X, non heading, fino a `5000` car., che contiene il link a `#Y` o e' seguita da un blocco col solo link di ritorno: via nota, rimando e blocco «[Torna]». Note di Liber Liber (`testo_nota`, `nota_1`) che si leggevano a fine capitolo. `_strip_heading_note_ref` toglie dal titolo d'indice il testo dei `<sup>` con link in coda all'heading («Introduzionenota» → «Introduzione»). Dal 13/11/2026 (v3.192.4) | `epub_to_tts.py` | 657 |

### 4.3 Filtri filename

| Parametro | Valore | File | Riga |
|-----------|--------|------|------|
| `NON_CONTENT_FILENAMES_EXACT` | Set di 15+ nomi file esatti da escludere (toc, nav, cover, colophon...) | `epub_to_tts.py` | 112 |
| `NON_CONTENT_FILENAMES_SUBSTR` | Set di 8 sottostringhe filename da escludere | `epub_to_tts.py` | 120 |
| `NON_CONTENT_TITLE_PHRASES` | Lista canonica di titoli di apparato critico da escludere (indice, colophon, frontespizio, **quarta di copertina**, dedica, bibliografia, note, glossario, appendice, informazioni autore, ringraziamenti, errata). Match per **parola intera**; condivisa con `_is_title_content` e riusata da `pdf_to_tts.NON_CONTENT_TITLES` | `epub_to_tts.py` | 131 |
| `_NOTE_TITLE_RE` / `_NOTE_FOLLOWERS` | `note`/`notes` sono apparato solo se chiudono il titolo o le seguono un complemento (preposizione, articolo, congiunzione), un numero o un aggettivo da apparato (`finali`, `explicatives`, …): «Note al testo», «A note on the text», «Notes 1-20». Seguite da un'altra parola sono un titolo vero: la «Note ajoutée à l'édition définitive (1832)» di Hugo spariva da Notre-Dame de Paris (11/11/2026, v3.191.3) | `book_model.py` | 215 |
| `NON_CONTENT_TITLE_EXACT` | Set di 6 titoli ambigui (`trama`, `sinossi`, `synopsis`, `sinopsis`, `resumen`, `blurb`) validi solo come **titolo intero**: intitolano la quarta di copertina ma sono parole comuni, e «La trama del destino» è un capitolo vero | `epub_to_tts.py` | 216 |
| `WSEXPORT_PAGE_MARKER` | `b"<title>MediaWiki:Wsexport_"` (dal 05/11/2026, v3.174.1) | Pagine di servizio aggiunte da ws-export, l'export EPUB di Wikisource (`about.xhtml`: "Informazioni su questa edizione elettronica", crediti e licenza): si saltano cercando il marcatore nel file grezzo dell'item, perche' `get_content()` di ebooklib ricostruisce l'`<head>`. | `epub_to_tts.py` | 127 |
| `_largest_epub_image` | immagine piu' grande > 5 KB, **esclusi i file con `logo` nel nome** (dal 05/11/2026) | Ultimo ripiego per la copertina di un EPUB che non la dichiara (OPF e nomi `cover.*` vengono prima), condiviso da copertina M4B e miniatura: negli export di Wikisource l'unica immagine e' il logo di Wikisource, che finiva copertina; senza immagine si usa la copertina generata. | `cover_utils.py` | 34 |

### 4.4 Pulizia testo

| Parametro | Valore | File | Riga |
|-----------|--------|------|------|
| `LINE_SKIP_PATTERNS` | Lista di 5 regex per righe da saltare (numeri pagina, separatori...) | `epub_to_tts.py` | 127 |
| `NOISE_PATTERNS` | Lista di 18 coppie (regex, sostituzione) per pulizia inline | `epub_to_tts.py` | 138 |
| `ABBREVIATIONS` | Dict di 50+ abbreviazioni -> espansione per TTS naturale (italiane e qualche inglese) | `text_reflow.py` | — |
| `ABBREVIATIONS_BY_LANG` | abbreviazioni per lingua del libro (metadati EPUB/PDF/ABM): `it`/`ita` = `ABBREVIATIONS` (italiane, con "Dr." -> "Dottor", "e.g." -> "per esempio", "i.e." -> "cioè"), `en`/`eng` = `ENGLISH_ABBREVIATIONS` ("etc." -> "et cetera", "Dr." -> "Doctor"), altre lingue nessuna espansione (la fa l'ottimizzazione AI col prompt della lingua). Lingua assente (TXT, PDF senza metadati): nessuna espansione al parsing, poi `expand_book_abbreviations` quando /api/analyze rileva la lingua (e il recupero dei job orfani con la lingua del job). Prima valevano per ogni lingua: "es." -> "esempio" in tedesco e spagnolo, "Sr." -> "Senior" in portoghese | `text_reflow.py` `expand_abbreviations(text, lang)` | — |
| `NUMBER_SIGN_WORDS`, `DEGREE_WORDS`, `ORDINAL_WORDS` | segno "°" letto nella lingua del libro, dentro `expand_abbreviations` (stessa lingua e stesso rinvio al rilevamento): "N°"/"n.°" -> "numero" (`it`, `en` "number", `de` "Nummer", `es`/`pt` "número", `nl` "nummer", `fr` "numéro"); dopo una cifra fino a 10 ordinale (`ORDINAL_WORDS`: "1° novembre" -> "primo novembre", "1° Dat hy" -> "ten eerste Dat hy", "em-4°" -> "em-quarto", `fr` "primo", `de` "erstens"); oltre il 10 ordinale in cifre ("12º", "12e", "12.", "21st") in testa a una voce d'elenco, prima di ":", col punto ("12.°") o in portoghese, gradi altrimenti ("a 40°" -> "a 40 grados"); con "C"/"F" dopo sempre gradi. Lingue senza voce o sconosciute: "°" resta al TTS. Prima `clean_text_for_tts` lo faceva sempre " gradi ", anche negli elenchi e nelle date | `text_reflow.py` | — |
| `COLOPHON_TITLE_PHRASES` | `colophon`, `colofon`, `kolophon`, `colofón`: voce d'indice di colophon; le sue figlie (Beschikbaarheid, Codering, Verbeteringen… dei libri Gutenberg da TEI) non diventano sezioni e il loro testo cade col colophon (`_toc_entries`); un colophon in un file suo, scartato per il titolo, non passa dal ripiego che ricupera le sottosezioni (`_split_html_by_headings_auto` in `parse_epub`). In `NON_CONTENT_TITLE_PHRASES` anche `inhoudsopgave`, in `NON_CONTENT_TITLE_EXACT` `inhoud` e le note olandesi `aantekeningen`, `aanteekeningen`, `noten` (solo come titolo intero) | `book_model.py` | — |
| `_LEAD_LABELS` | titolo del testo prima del primo capitolo nella lingua del libro (`it` "Premessa", `en` "Preface", `de` "Vorbemerkung", `es` "Preámbulo", `pt` "Preâmbulo", `nl` "Voorwoord", …; senza lingua "Premessa", lingue non mappate "Preface"). `book_model.lead_section_title`, applicato da `_localize_lead_titles` a fine `parse_epub` | `book_model.py` | — |
| `AUTHOR_TITLE_MIN_CHARS` | `1000` (capitolo intitolato col nome dell'autore, frontespizio di Gutenberg: da tanto testo in su prende il titolo del libro, `_retitle_author_chapters`) | `epub_to_tts.py` | — |
| `_IMPRINT_*`, `_AD_*`, `_WRAPPED_PROSE_MIN_CHARS` | frontespizio dell'edizione in testa al primo capitolo (`_strip_leading_imprint`: righe fino a 160 car., prime 25 righe, almeno 2 segni, restano almeno 200 car.) e pubblicita' dell'editore in coda (`_strip_trailing_ads`/`_is_ad_chapter`: righe fino a 250 car., ultime 80 righe, almeno 2 segni forti, capitoletto di pubblicita' fino a 3000 car.); la ricerca del frontespizio si ferma alla prima riga di prosa andata a capo (>= 55 car., finisce in minuscola o `,-–`). Dal 08/11/2026 (v3.187.4) | `epub_to_tts.py` | — |
| `_heading_text`, `_HEADING_PIECE_END` | testo di un heading: fra due blocchi (o due `<br/>`) un punto, un `<br/>` solo e' uno spazio ("II<div/>LE PÈRE" -> "II. LE PÈRE", "À<br/>NE PAS" -> "À NE PAS"); prima `get_text(strip=True)` incollava i pezzi. Dal 09/11/2026 (v3.187.6) | `epub_to_tts.py` | — |
| `_DROP_INITIAL_ALT_RE`, `_join_drop_initials` | lettrine di Wikisource: iniziale in `span.dropinitial` (testo o `img` con alt di una lettera) o immagine con alt `lettrine X`, riattaccata al resto della parola in maiuscoletto (`span.sc`) o dopo apostrofo; "À" + " peine" resta staccata. Dal 09/11/2026 (v3.187.6) | `epub_to_tts.py` | — |
| `_ABBR_TITLE_MAX_CHARS`, `_SUP_SUFFIX_RE`, `_SUP_BASE_RE` | apici che fanno parte della parola, salvati prima di togliere i `<sup>`: `<abbr title>` con apice -> il title per esteso (fino a 40 car., "M<sup>me</sup>" -> "Madame"); fuori da un abbr, suffisso di 1-4 lettere dopo cifre, numero romano o iniziale maiuscola resta ("XIXe", "1er", "Mme"), apice "o" dopo un numero o "N" -> "°"; le note (`a`, classi ref/note) restano fuori. Dal 09/11/2026 (v3.187.6) | `epub_to_tts.py` | — |
| `_is_leading_numeral`, `_shouted_heading`, `_apply_uppercase_numerals` | numero romano che apre la riga col suo punto resta maiuscolo nella normalizzazione del MAIUSCOLO ("XXVII. JOSEPH" -> "XXVII. Joseph", era "Xxvii."), in `text_reflow`; abbreviazione con apice in un heading tutto maiuscolo estesa in maiuscolo ("MADEMOISELLE STANGERSON"); numero romano minuscolo con `text-transform:uppercase` in linea portato in maiuscolo (solo numeri, non parole). Dal 09/11/2026 (v3.188.1) | `text_reflow.py`, `epub_to_tts.py` | — |
| `_NUMBERING_GENDER`, `_TITLE_ORDINAL_MAX`, `_LEADING_ROMAN_MAX` | numeri romani dei titoli in `prepare_tts_text`/`spoken_title_prefix` (`text_reflow`): dopo una parola di numerazione della lingua del libro (`info.language`) ordinale a parole concordato nel genere, `it` fino a 20, `es`/`pt` fino a 10 ("Capitolo IV" -> "Capitolo quarto", "Parte II" -> "Parte seconda", "Capítulo IV" -> "Capítulo cuarto"); oltre la soglia, nelle altre lingue (cardinale: en/fr/de/nl/pl/ru), senza lingua o con una parola di un'altra lingua cifre arabe ("Chapter IV" -> "Chapter 4"). Romano isolato in testa al capitolo o al titolo, da solo sulla riga o seguito da "."/":" o da un trattino fra spazi, fino a 300: cifre ("XXXI" -> "31", "XXVII. Joseph" -> "27. Joseph"). La stima del prezzo legge il titolo senza lingua (cifre). Dal 17/12/2026 (v3.227.0) | `text_reflow.py`, `tts_split.py` | — |
| spazi in linea, "?" francese, `***` | in `extract_text_from_element` una stringa di soli spazi senza a capo fra due elementi in linea vale uno spazio ("42<span> </span>feuillets"); in `clean_text_for_tts` spazi tolti dentro «», "?" incollato alla parola prima della regola dei "?" residui (che ora risparmia anche cifre, virgolette, punto e lettere non latine), `\*{3,}` dei nomi taciuti tolti. Dal 09/11/2026 (v3.187.6) | `epub_to_tts.py` | — |

### 4.5 Marker di pausa TTS

| Parametro | Valore | File | Riga |
|-----------|--------|------|------|
| `CHAPTER_PAUSE` | `"\n\n...\n\n"` (pausa lunga tra capitoli) | `epub_to_tts.py` | 236 |
| `SECTION_PAUSE` | `"\n\n"` (pausa media tra sezioni) | `epub_to_tts.py` | 237 |

### 4.6 Struttura dell'indice (06/11/2026)

| Parametro | Valore | File | Riga |
|-----------|--------|------|------|
| `PART_TITLE_SEP` | `" – "` (fra il nome della parte e un titolo di capitolo generico ripetuto, con indice annidato: "Parte seconda – Capitolo 1"; e' il titolo dei marcatori M4B e quello letto dal TTS. Con titoli gia' distinti il nome della parte, se la sua pagina e' scartata, si legge in testa al primo capitolo. `_name_parts`, `_build_toc_parents`) | `epub_to_tts.py` | — |
| spine deduplicato | un documento ripetuto nello spine si legge una volta sola (ws-export di Wikisource ripete i capitoli di ogni parte: I Vicere' usciva di 49 h invece di 25) | `epub_to_tts.py` `parse_epub` | — |
| indici di sezione | elenchi `ul`/`ol` di soli link ad altri documenti del libro (al piu' 40 caratteri di aggiunta per voce) tolti con l'intestazione "Indice" (`_is_link_list`, `_INLINE_INDEX_HEADERS`) | `epub_to_tts.py` `html_to_text` | — |
| divisione sulle ancore TOC | un file con piu' voci d'indice `file#id` si divide sugli elementi di quegli id (`_split_html_by_anchors`); il confronto dei titoli (`_split_html_by_headings`) resta per le voci senza ancora, con ancore assenti o fuori ordine. Negli EPUB di Gutenberg il confronto perdeva le voci corte ("—I—") e il testo prima del primo titolo del file (un quinto del Grande Gatsby) | `epub_to_tts.py` `parse_epub` | — |
| `TOC_LEAD_MIN_CHARS` | `100` (testo di un file prima della sua prima ancora TOC, oltre la prima voce del TOC: da tanto in su si accoda al capitolo precedente, anche per un file con una sola voce; sotto resta in testa al capitolo dell'ancora. `_take_toc_lead`) | `epub_to_tts.py` | — |

---

## 5. Costanti di parsing PDF (`pdf_to_tts.py`)

### 5.1 Soglie e margini

| Parametro | Valore | File | Riga |
|-----------|--------|------|------|
| `SMALL_TEXT_RATIO` | `0.85` (testo < 85% del body text = nota/didascalia, scartato) | `pdf_to_tts.py` | 110 |
| `HEADER_MARGIN_RATIO` | `0.08` (top 8% della pagina = header) | `pdf_to_tts.py` | 113 |
| `FOOTER_MARGIN_RATIO` | `0.08` (bottom 8% della pagina = footer) | `pdf_to_tts.py` | 114 |

### 5.2 Pattern di riconoscimento

| Parametro | Valore | File | Riga |
|-----------|--------|------|------|
| `CAPTION_PATTERNS` | Lista di 6 regex multilingua per didascalie figure/tabelle | `pdf_to_tts.py` | 117 |
| `NON_CONTENT_TITLES` | Set di 90+ titoli di sezioni non-contenuto da escludere (multilingua, quarta di copertina inclusa) | `pdf_to_tts.py` | 167 |
| `FOOTNOTE_SUPERSCRIPT_RE` | Regex compilata per footnote nel testo | `pdf_to_tts.py` | 180 |
| `PAGE_NUMBER_RE` | Regex compilata: `r"^\s*[-—–]?\s*\d{1,4}\s*[-—–]?\s*$"` | `pdf_to_tts.py` | 185 |
| `MIN_REPEAT_FOR_HEADER` | `3` (minimo ripetizioni per header/footer statistico; vale anche dopo le pagine campionate, su pagine vicine: `_late_running_heads`, v3.250.1) | `pdf_to_tts.py` | 116 |
| `_RUNNING_SAMPLE_PAGES` | `40`: pagine iniziali lette per trovare testatine e piè di pagina ripetuti; le testatine dei capitoli dopo, o di capitoli corti, le trova `_late_running_heads` nella fascia di margine (v3.250.1) | `pdf_to_tts.py` | 126 |
| `_PDF_REOPEN_EVERY_PAGES` | `200`: il documento si riapre ogni 200 pagine caricate, perché MuPDF tiene in memoria le pagine lette finché resta aperto (un PDF da 3.376 pagine arrivava a 4 GB; blocco del server del 02/01/2027, v3.252.1) | `pdf_to_tts.py` | 172 |
| `_RUNNING_HEAD_GAP` | `2`: una riga col testo di una testatina, grande almeno come il corpo (marcatore di capitolo) o il 10% in piu' (altre righe), e' testatina solo se torna nella stessa zona della pagina entro 2 pagine; altrimenti e' il titolo del capitolo e resta (v3.249.3) | `pdf_to_tts.py` | 916 |
| `MIN_TITLE_STRATEGY_COVERAGE` | `0.95` (copertura minima: una strategia di riconoscimento titoli che scarta >5% del testo estratto viene ignorata, si passa alla successiva) | `pdf_to_tts.py` | 200 |
| `_PROSE_TITLE_MIN_CHARS` / `_PROSE_TITLE_MIN_BREAKS` / `_PROSE_OUTLINE_SHARE` | `150` / `2` / `0.5` (se piu' di meta' dei segnalibri supera 150 caratteri e ha almeno 2 frasi chiuse seguite da altro testo, l'outline e' fatto di paragrafi e si ignora) | `pdf_to_tts.py` | 397 |
| `CHAPTER_DIVIDER_RE` / `is_chapter_marker_line()` | Regex multilingua per marcatori di suddivisione su riga isolata ("Chapter 4", "Capitolo III"/"Parte prima", "Première partie", "Erstes Kapitel", "Глава 1", "अध्याय १", "第2章"…), keyword+numero e numero+keyword, cardinali/ordinali; lingue allineate ai prompt in `prompt_opt_AI/` (de/en/es/fr/hi/it/pt/ru/zh). Giapponese, cinese e coreano (v3.249.2) da `_DENSE_DIVIDER`, elenco unico con le voci d'indice (`_DENSE_ENTRY_RE`): 第/제 + numero + 章 部 回 節 話 編 巻 篇 集 장 부 화 편 권 절, e senza 제 solo «1장», «1부», «1화» staccati da cio' che segue; `_DENSE_NOT_A_TITLE` esclude le righe di testo ("第二話で…", "제2장에서…", "第一部隊", "3장 정도가"). **Definito in `epub_to_tts.py`** (modulo base) e riusato da `pdf_to_tts.py` (alias `_line_is_chapter_marker`) come terzo segnale titolo oltre a font-size e grassetto | `epub_to_tts.py` | 1351 / 1354 |
| Soglia ri-segmentazione EPUB | Costante inline `4`: se il parsing EPUB via TOC produce **< 4** capitoli di contenuto (escluse note/apparato), si ri-segmenta il testo per marcatori (`_resegment_chapters_by_markers`); con ≥ 4 ci si affida al TOC senza suddivisioni ulteriori. Non perde testo (sostituisce solo se produce più capitoli) | `epub_to_tts.py` | 1345 |
| `BOOK_REFLOW_MIN_RATIO` | `0.10`: un EPUB/TXT viene ricomposto (paragrafi spezzati a metà frase uniti, con sillabazione) solo se almeno il 10% dei confini di paragrafo cade a metà frase (paragrafo senza punteggiatura finale seguito da minuscola). Su 254 EPUB di produzione la distribuzione è bimodale: 204 sotto l'1%, 31 oltre il 20% (conversioni da PDF) | `text_reflow.py` | 37 |
| `BOOK_REFLOW_MIN_PARAGRAPHS` | `50`: sotto questo numero di paragrafi il libro non viene giudicato | `text_reflow.py` | 38 |
| `BOOK_REFLOW_MIN_MEDIAN_LEN` | `40` (= `SOFT_BREAK_MIN_LINE`): lunghezza mediana minima dei paragrafi spezzati; i versi (righe corte) restano intatti | `text_reflow.py` | 39 |
| `SOFT_BREAK_MIN_LINE` | `40`: su un confine di blocco/pagina PDF, riga più corta seguita da maiuscola = sottotitolo, fine paragrafo | `text_reflow.py` | 25 |
| `SUSPENDED_HYPHEN_NEXT` | Congiunzioni dopo un trattino sospeso ("Hin- und", "pre- e post-"): il trattino non è sillabazione | `text_reflow.py` | 27 |
| `_NON_LATIN_HIGH_RATIO` | `0.4`: TXT/capitolo ABM non UTF-8 in cui i byte ≥ 0x80 superano il 40% delle lettere → codepage non latina scelta da `charset_normalizer` fra `_NON_LATIN_CODEPAGES` (cp1251, koi8, cp1253, cp1256, …). Sotto soglia: cp1252, latin-1 se il byte non esiste in cp1252. Dal 02/11/2026 (libro russo cp1251 letto come latin-1) | `plain_parsers.py` | 35 / 30 |
| `_CP1250_POLISH_MIN_RATIO` | `0.005`: testo latino decodificato cp1252 con "³"/"¹" (= "ł"/"ą" in cp1250) oltre lo 0,5% delle lettere → si rilegge in cp1250. Il ceco in cp1250 non ha questo segnale e resta cp1252 | `plain_parsers.py` | 39 |

---

## 7. Gemini TTS (`gemini_tts.py`)

Modulo `gemini_tts.py` indipendente da Chirp3-HD. Usa SDK `google-genai`, account separato. Native output PCM 24kHz mono 16-bit → AAC per M4B diretto (niente MP3 intermedio).

### 7.1 Autenticazione

| Variabile | Default | Note |
|-----------|---------|------|
| `ABM_GEMINI_API_KEY` | *(vuoto)* | Se vuoto e backend non risolve a Vertex, Gemini TTS è disabilitato. Usato dal backend `apikey` (e fallback in modalità `auto`). È il **primo canale di `flash38`**: se manca, il modello va su Vertex (§7.9.2). |
| `ABM_OPENROUTER_API_KEY` | *(vuoto)* | Chiave OpenRouter (`POST https://openrouter.ai/api/v1/audio/speech`). Abilita il backend `openrouter` per i modelli con `id_openrouter`: solo `flash31`, come primo ripiego del breaker, prima di Vertex. **`flash38` non la usa più dalla v3.233.0**: OpenRouter lo instrada sugli stessi due canali Google. Serve anche a Fish Audio S3 Pro (`fish_tts.py`). **Solo variabile d'ambiente**: mai in UI, mai in log, mai nei messaggi di errore di trasporto, **mai il valore in questa documentazione**. File: `gemini_transport.py:openrouter_call`, `gemini_tts.py:_openrouter_ready`. |
| `ABM_OR_TIMEOUT_MS` | `60000` | Timeout HTTP della singola chiamata OpenRouter; mai sotto `http_timeout_ms` del modello (probe 12/10/2026: 8-20 s per chunk da 300-450 caratteri). File: `gemini_tts.py:_or_timeout_ms`. |
| `ABM_OR_429_PAUSE_SEC` | `60` | Pausa (secondi) sul primo 429 di OpenRouter in una chiamata di `synthesize`: non consuma un tentativo e non conta per il breaker (`ABM_CF_TRIP_FAILURES`); conta solo il 429 che persiste dopo la pausa, poi il backoff standard (2 s, 4 s), quindi un 429 continuo fa scattare il breaker dopo ~67 s invece che dopo ~7 s. Una sola pausa per chiamata, mai oltre `ABM_GEMINI_RETRY_MAX_WAIT_SEC`; un `Retry-After` piu' lungo vince se resta entro quel tetto, oltre resta la sospensione `retry_too_long`. Esclusa quando il chiamante riduce i tentativi (preview, `max_attempts=1`, timeout client 30 s). Vale per OpenRouter e, dalla v3.233.0, per API key e Vertex quando sono sorvegliati dal breaker (`flash38`, §7.9.2); un 429 di Cloudflare conta subito come prima. `0` = comportamento precedente. Floor 0; valore non numerico → default. Incidente 22/10/2026 20:12, job mudQVE2U287ipdYWV4jLcw: tre 429 sullo stesso chunk in 7 s, senza `Retry-After`, hanno spostato `flash38` sull'API key fino alla sonda delle 20:28 (~120 chunk serviti da Google); unici tre 429 OpenRouter in tutti i syslog di prod. v3.154.1. File: `gemini_tts.py:_or_429_pause_sec` (990). |
| `ABM_GEMINI_BACKEND` | `auto` | Selettore backend Gemini TTS: `vertex` \| `apikey` \| `cloudflare` \| `openrouter` \| `auto`. `auto` preferisce Vertex se config completa (project + credentials), altrimenti cade su API key; **`auto` non seleziona mai Cloudflare né OpenRouter** (backend solo opt-in espliciti). `vertex` forza Vertex (richiede `ABM_GCP_PROJECT_ID` + `ABM_GOOGLE_CREDENTIALS_FILE`). `apikey` forza API key. `cloudflare` richiede `ABM_CF_ACCOUNT_ID` + `ABM_CF_API_TOKEN` e che il modello abbia un `id_cloudflare`; `openrouter` richiede `ABM_OPENROUTER_API_KEY` e un `id_openrouter`: un modello non ospitato ricade su Vertex, non va in errore. Il circuit breaker persistito (vedi §7.9) ha **precedenza su questa variabile**: un modello scattato viene forzato sul suo ripiego (`fallback_backends` del catalogo, escluso quello caduto: `flash31` → `openrouter` poi `vertex`; `flash38` ha una catena sua, §7.9.2) anche dopo un riavvio del processo. Sovrascritta per singolo modello da `ABM_GEMINI_BACKEND_<KEY>` (vedi sotto). **Non vale per `flash38`**, che segue solo la propria env e il catalogo. File: `gemini_tts.py:_resolve_backend`, `_fallback_target`. |
| `ABM_GEMINI_BACKEND_<KEY>` | *(vuoto)* | Override di `ABM_GEMINI_BACKEND` per un singolo modello, `<KEY>` = model_key maiuscolo senza simboli. Per i modelli con `backends_allowed` nel catalogo conta solo questa env: `ABM_GEMINI_BACKEND_FLASH38` accetta `apikey` (anche il default) o `vertex`, cioè quale dei due canali Google provare per primo; qualunque altro valore, compreso `openrouter` (assetto fino al 20/12/2026), è ignorato e vale il primo canale ammesso con le credenziali. Il pannello admin «Backend TTS» e la sonda di rientro leggono la configurazione **per modello** (`configured_primary_backend`). File: `gemini_tts.py:_resolve_backend`, `_resolve_allowed`. |
| `ABM_CF_ACCOUNT_ID` | *(vuoto)* | Account ID Cloudflare per l'endpoint Workers AI `POST /client/v4/accounts/<id>/ai/run`. Assieme a `ABM_CF_API_TOKEN` abilita il backend `cloudflare`: se una delle due manca, `_resolve_backend` non seleziona mai Cloudflare e una call forzata fallisce con `kind="fatal"`. File: `gemini_transport.py:cloudflare_call` (257), `gemini_tts.py:_resolve_backend` (258). |
| `ABM_CF_API_TOKEN` | *(vuoto)* | API token Cloudflare, ristretto ai soli permessi Workers AI. **Solo variabile d'ambiente**: mai in UI, mai in log, mai serializzato negli header di un'eccezione di trasporto. **Il valore non va mai riportato in questa documentazione, nei log applicativi o in export/dump di configurazione** — solo il nome della variabile. File: `gemini_transport.py:cloudflare_call` (258), `gemini_tts.py:_resolve_backend` (259). |
| `ABM_GCP_PROJECT_ID` | *(vuoto)* | ID progetto GCP che ospita le API Vertex AI e Cloud TTS. Richiesto se `ABM_GEMINI_BACKEND=vertex` (o auto-risolto a Vertex). Esempio: `audiobook-maker-496208`. File: `gemini_tts.py:_vertex_project`. |
| `ABM_VERTEX_LOCATION_FLASH31` | `us-central1` | Region Vertex per `gemini-3.1-flash-tts-preview`. Solo `us-central1` supporta il modello preview (verificato 2026-05-26 via `models.list()`). File: `gemini_tts.py:_resolve_location` (`GEMINI_MODELS["flash31"]["location_vertex"]`). **`flash25` ritirato il 27/09/2026**: `ABM_VERTEX_LOCATION_FLASH25` non è più letta da nessun modulo. |
| `ABM_VERTEX_LOCATION_FLASH38` | `global` | Location Vertex di `gemini-3.8-flash-tts`, il ripiego dell'API key. Su Vertex il modello è GA dal 28/10/2026 in `global`, `us` ed `eu`, **non** in `us-central1` (404 al progetto il 27/09/2026). File: `gemini_tts.py:_resolve_location` (`GEMINI_MODELS["flash38"]["location_vertex"]`). |
| `ABM_GEMINI_USE_VERTEX` | `false` | **DEPRECATED** (2026-05-26): sostituita da `ABM_GEMINI_BACKEND=vertex` + `ABM_GCP_PROJECT_ID` + `ABM_GOOGLE_CREDENTIALS_FILE`. Mantenuta per back-compat ma non più letta da `gemini_tts.py` dopo la migrazione Vertex (vedi `md_files/ttsgemini.md`). |
| `ABM_GEMINI_VERTEX_CREDENTIALS_FILE` | *(vuoto)* | **DEPRECATED** (2026-05-26): sostituita da `ABM_GOOGLE_CREDENTIALS_FILE` (unico path JSON service account per Vertex AI Gemini TTS + Google Cloud TTS). Mantenuta per back-compat ma non più letta da `gemini_tts.py` dopo la migrazione Vertex (vedi `md_files/ttsgemini.md`). |

### 7.2 Costi Google (USD per 1M token)

Sovrascrivibili in caso di adeguamento listino Google. **`flash25` ritirato il 27/09/2026**: `ABM_GEMINI_25FLASH_INPUT_USD_PER_MTOK` / `ABM_GEMINI_25FLASH_OUTPUT_USD_PER_MTOK` non sono più lette da nessun modulo.

**IVA**: fino al 27/09/2026 queste env per Vertex erano gonfiate a mano per includere l'IVA (`1.22`/`24.40` invece di `1.00`/`20.00`). Da questo rilascio sono **al netto IVA** (listino Google puro) e l'IVA si applica separatamente via `vat_percent()`/§7.2.1 — un ambiente di prod che continuasse a usare i valori gonfiati la conterebbe due volte. Vale per tutti i modelli con backend Vertex/API key: nessun modello Gemini è oggi servito su un backend "netto IVA" diverso da questa regola.

| Variabile | Default |
|-----------|---------|
| `ABM_GEMINI_31FLASH_INPUT_USD_PER_MTOK` | `1.00` (netto IVA) |
| `ABM_GEMINI_31FLASH_OUTPUT_USD_PER_MTOK` | `20.00` (netto IVA) |
| `ABM_GEMINI_38FLASH_INPUT_USD_PER_MTOK` | `1.00` (netto IVA — listino 2027, non quello promozionale 2026: non deve cambiare quando scade la promo) |
| `ABM_GEMINI_38FLASH_OUTPUT_USD_PER_MTOK` | `18.00` (netto IVA) |
| `ABM_GEMINI_USD_EUR_RATE` | `0.86` |

### 7.2.1 IVA per backend

| Variabile | Default | Note |
|-----------|---------|------|
| `ABM_GEMINI_VAT_PERCENT` | `22.0` | Percentuale IVA applicata al costo Google **solo** sui backend `vertex` e `apikey` (Google Ireland Ltd fattura con IVA italiana su questi canali). **Mai** applicata al backend `cloudflare` (fatturazione extra-UE senza IVA italiana). Il backend `openrouter` ha un'aliquota propria, `ABM_OR_CREDIT_VAT_PERCENT` (sotto). Se il backend non è ancora risolto (`None`), si assume il caso peggiore (Google, IVA applicata). Non mostrata mai all'utente: entra nel prezzo come un costo qualsiasi. File: `gemini_tts.py:vat_percent` (1182), `_vat_factor` (1186), `_VAT_BACKENDS = ("vertex", "apikey", BATCH_BACKEND)` (1451): anche il batch sull'API key (§7.12) e' fatturato da Google con IVA. |

### 7.3 Listino all'utente: EUR per ora di audio stimata (dal 12/10/2026)

Il prezzo delle voci PREMIUM è una **tariffa fissa per ora di audio**, decisa commercialmente e indipendente dal costo del fornitore (stessa impostazione di VoxCPM): le env di costo di §7.2 servono solo alla contabilità (margine reale, budget, allarmi), mai al prezzo.

```
secondi_stimati = caratteri / car_s(lingua) / speed_factor(velocità)   # speed_factor = 1 + rate/100
prezzo_eur      = round(secondi_stimati / 3600 × EUR_PER_AUDIO_HOUR(modello), 2)
is_free         = prezzo_eur < ABM_GEMINI_FREE_THRESHOLD_EUR
```

| Variabile | Default | Note |
|-----------|---------|------|
| `ABM_GEMINI_31FLASH_EUR_PER_AUDIO_HOUR` | `2.22` | Tariffa PREMIUM (flash31), pari al prezzo che la vecchia catena produceva in prod (share Cloudflare 25%, margine 25%, PayPal 5,5% + 0,05 €). Commissioni PayPal e margine già dentro. Valori ≤ 0 → default. File: `gemini_tts.py:eur_per_audio_hour`. |
| `ABM_GEMINI_38FLASH_EUR_PER_AUDIO_HOUR` | `3.25` | Tariffa PREMIUM+ (flash38), pari al prezzo prod precedente (margine 40%, 32 tok/s). |
| `ABM_GEMINI_CHARS_PER_SEC_<LANG>` | tabella `LANG_BASELINE_RATE` | Caratteri al secondo con cui il listino converte il testo in ore di audio, per lingua (`<LANG>` = ISO 639-1 maiuscolo: `_IT`, `_EN`, `_ZH`…). Default misurati sui job reali: it 14.6, de 14.4, es 14.3, fr 13.9, en 13.4, tr 13.0, ru 11.9, th 11.4, uk 11.3, bn 8.5, zh 4.0, ja 5.4, ko 6.0, altre 13.9. **Tabella fissa, deterministica**: stesso libro, stesso prezzo. Il rate empirico del log non entra nel prezzo (serve alla stima di costo). Si aggiorna a mano leggendo i car/s reali in `/admin/audit-tts` → "Calcola parametri suggeriti". File: `gemini_tts.py:list_chars_per_second`. |

La velocità di lettura scala le ore stimate e quindi il prezzo (−20% di velocità → +25%). Rimosse con questo rilascio: `ABM_GEMINI_*_MARGIN_PERCENT` e `ABM_GEMINI_CF_SAVING_TO_CUSTOMER_PCT` (ignorate se ancora presenti in `.env`).

### 7.4 Fee PayPal (solo audit) e soglia gratuità

| Variabile | Default | Note |
|-----------|---------|------|
| `ABM_GEMINI_PAYPAL_FIXED_FEE_EUR` | `0.34` | Non entra più nel prezzo Gemini: usata per la colonna "fee PayPal"/margine netto dell'audit admin e dal listino Speechify. |
| `ABM_GEMINI_PAYPAL_PERCENT_FEE` | `3.4` | Idem. |
| `ABM_GEMINI_FREE_THRESHOLD_EUR` | `0.50` | Sotto questa soglia il job è gratis. |

### 7.4.2 Allarmi di margine a consuntivo (post-mortem, non bloccanti)

Rilevatore in `generation_engine._check_margin_anomalies()`, invocato dopo la scrittura dell'audit di `_write_gemini_audit()`, `_write_speechify_audit()` e `_write_voxcpm_audit()` (VoxCPM dal 2026-10-07, v3.78.2: prima era l'unico motore a saltarlo). Non interrompe mai un job: quando parte, il job e' gia' terminato. Email via `email_service.admin_notify_margin_anomaly()`, throttle 60s per `job_id+kind`, richiede `ABM_ADMIN_EMAIL`.

Due condizioni indipendenti:

- **`free_over_threshold`** (email URGENTE) — job servito **gratis** perche' quotato sotto la soglia di gratuita', ma costato a consuntivo piu' della soglia stessa. Confronto sul maggiore fra costo provider reale (`google_cost_eur_actual`) e listino sui consumi reali (`user_price_eur_should_have_been`); il secondo e' la grandezza omogenea alla soglia e scatta per primo. Soglia di riferimento: la stessa del listino del motore (`gemini_tts.FREE_THRESHOLD_EUR`, `speechify_tts.free_threshold_eur()`, `voxcpm_tts.free_threshold_eur()`, cioe' `ABM_<MOTORE>_FREE_THRESHOLD_EUR` con default `0.50`; fino alla v3.78.1 l'audit Speechify leggeva l'env con un default proprio di `0.40`). E' il rilevatore dell'incidente `Q9lQN3RrapCvGLSonVnzmA` (stima falsata su testi spillati → listino 0,35 € → gratis → costo reale a doppia cifra).
- **`margin_drop`** — margine reale sceso a meta' o meno di quello atteso ex-ante. Ricavo di riferimento: l'incassato se > 0, altrimenti il listino **quotato** ex-ante (un job in quota gratuita ha ricavo contabile zero: senza questa convenzione il margine atteso sarebbe sempre negativo e il confronto insensato). Un job che soddisfa gia' `free_over_threshold` non produce anche questa seconda email.

| Variabile | Default | Descrizione |
|-----------|---------|-------------|
| `ABM_MARGIN_ALERT` | `true` | Interruttore di entrambi gli allarmi. `0`/`false` li spegne. |
| `ABM_MARGIN_ALERT_DROP_PCT` | `50` | Caduta % del margine reale rispetto all'atteso oltre cui scatta `margin_drop`. |
| `ABM_MARGIN_ALERT_MIN_EUR` | `0.50` | Anti-rumore: scostamento assoluto minimo (€) sotto cui `margin_drop` non parte. Su cifre da centesimi il rapporto percentuale e' matematicamente vero e operativamente inutile. Non si applica a `free_over_threshold`. |
| `ABM_FREE_JOB_COST_ALERT_FACTOR` | `1.0` | Moltiplicatore sulla soglia gratuita per `free_over_threshold`. `1.0` = allarme appena la soglia viene superata; alzarlo se il canale risultasse rumoroso. |

### 7.4.1 Stima token audio (stima di costo, budget)

Token audio output per secondo, per-modello con fallback globale. Usato da `estimate_output_tokens()` → `estimate_book_cost()["google_cost_eur"]` (stima del costo provider per riserva di budget e allarmi di margine). Non tocca il prezzo all'utente (§7.3). Ricalibrazione: `= output_tokens_actual / audio_seconds_actual` dei record `completed` per quel modello in `/admin/audit-tts`.

| Variabile | Default |
|-----------|---------|
| `ABM_GEMINI_AUDIO_TOKENS_PER_SECOND` | `25.0` (fallback globale) |
| `ABM_GEMINI_AUDIO_TOKENS_PER_SECOND_FLASH31` | `25.0` (misurato — era `29.0`, vedi nota) |
| `ABM_GEMINI_AUDIO_TOKENS_PER_SECOND_FLASH38` | `25.0` (misurato il 12/10/2026 su un libro intero in prod via OpenRouter: 1.924 s di audio, 48.073 token fatturati = 24,98 tok/s; era `31.9` dal test Beren del 27/09/2026 sull'API Gemini, che sovrastimava il costo del 28%). **In prod rimuovere l'override `=32`** o portarlo a `25`. |

Ordine di risoluzione: `ABM_GEMINI_AUDIO_TOKENS_PER_SECOND_<MODEL>` → `ABM_GEMINI_AUDIO_TOKENS_PER_SECOND` → default hardcoded.

**Misura su audit reale (giu–ago 2026, 256 job `completed`, all'epoca ancora con `flash25`)**: il rapporto `output_tokens_actual / audio_seconds_actual` valeva **esattamente 25.0** su entrambi i modelli allora offerti — su flash25 con cv 0.0%, su flash31 esattamente 25.0 in 122 job su 168 (l'eccesso residuo viene solo dai chunk ritentati, che pagano token già fatturati). Il valore è quindi una costante del formato audio PCM 24 kHz, non una caratteristica del modello — motivo per cui il `29.0` storico su flash31 era sbagliato. `flash38` restituisce WAV invece di PCM grezzo sull'API key (vedi §7.5.2) e nel test Beren il rapporto era risultato **31.9**; la misura del 12/10/2026 su un libro intero via OpenRouter (1.924 s, 48.073 token fatturati) ha dato **24,98**, cioè la stessa costante 25.0 di flash31: il default è stato riportato a 25.0. Il precedente `29.0` su flash31 (e il `30` impostato in produzione) produceva un **+16–20% sistematico sul costo stimato**, con margine a consuntivo del 36,8% contro un target del 25%.

> **Attenzione operativa**: se in produzione è presente un override `ABM_GEMINI_AUDIO_TOKENS_PER_SECOND_FLASH31` diverso da `25`, il default corretto nel codice non ha alcun effetto. Verificare con `sudo grep ABM_GEMINI_AUDIO_TOKENS /etc/systemd/system/audiobook-maker.service.d/*.env` (dal 19/11/2026 i valori non stanno più in `systemctl cat`).

### 7.5 Limiti e anti-abuso

| Variabile | Default |
|-----------|---------|
| `ABM_GEMINI_PREVIEW_CAP_PER_DAY` | `3` (preview free per cookie, rolling 24h) |
| `ABM_GEMINI_MAX_BYTES_PER_CALL` | `8000` (target qualita` UTF-8 sul **testo da sintetizzare** — soft cap: oltre questa soglia Gemini TTS degrada acusticamente; sopra soglia `synthesize()` logga warning ma procede. NB: i prefissi style/rate aggiunti internamente sono *direttive di prompt*, non testo audio, e non concorrono al conteggio) |
| `ABM_GEMINI_API_HARD_BYTES_CAP` | `8000` (hard cap UTF-8 sul **payload completo** testo+prefissi inviato all'API; sopra soglia `synthesize()` solleva `ValueError`. E` il vero limite tecnico API, distinto dal target qualita`) |
| `ABM_GEMINI_CHUNK_CHARS` | `700` (chunk size globale — chunk piccoli per stabilita` acustica, richiede Tier 2/3) |
| `ABM_GEMINI_MAX_CHUNK_CHARS_<LANG>` | override per lingua, vince su `ABM_GEMINI_CHUNK_CHARS` (es. `ABM_GEMINI_MAX_CHUNK_CHARS_IT=850`) |
| `ABM_GEMINI_TEMPERATURE` | `0.75` (temperature passata al modello — abbassa la deriva metallica sui chunk lunghi). **Non scendere a 0.3**: flash38 legge ~1,5 s e poi genera silenzio fino al limite di token (incidente prod 28/09/2026, anche 504 DEADLINE_EXCEEDED) |
| `ABM_GEMINI_RESPLIT_CHARS` | `180` (dal 05/11/2026, v3.173.0: chunk Gemini con i tentativi esauriti — tipicamente rifiuto del modello, audio vuoto `finish_reason=OTHER` — rispezzato con `tts_split.split_text_into_chunks` a pezzi da questa lunghezza e rifatto sulla **stessa voce e stesso modello**, prima del modello di ripiego e di edge-tts; solo se escono almeno 2 pezzi. Prova del 05/11 su 5 chunk rifiutati di *Il ventre di Napoli*: 5/5 recuperati in 2-3 pezzi. Contatore `job["gemini_resplit_chunks"]`, prompt `promptN.resplit.partNNN.txt`. `0` disattiva. `premium_chunk._resplit_chars` (373), `_resplit_same_voice` (378)) |
| `ABM_GEMINI_SILENCE_MAX_GAP_SEC` | `8.0` (tratto muto massimo dentro un audio Gemini con 200 OK; oltre, l'audio e' scartato come risposta vuota → retry e poi ripiego del chunk. `0` disattiva lo scarto. Finestre da 100 ms, udibile se picco > 1000 su 16 bit; audio sotto 3 s mai giudicato. `gemini_tts.mostly_silent_reason()`, fuori dal breaker Cloudflare) |
| `ABM_GEMINI_SILENCE_MIN_VOICED` | `0.25` (quota minima di finestre udibili; sotto, stesso scarto) |
| `ABM_GEMINI_INTER_CHUNK_GAP_MS` | `100` (silenzio PCM in ms inserito tra chunk consecutivi in concat. Default abbassato da 250 a 100 perche` i chunk Gemini hanno gia` trailing silence naturale che ora viene trimmato — sommare 250 ms creava pause percepibili di "qualche secondo" all'inizio del libro) |
| `ABM_GEMINI_TRIM_TAIL_MS` | `800` (cap massimo in ms di silenzio finale da rimuovere a ogni PCM chunk Gemini prima della concat — riduce le pause percepibili tra chunk consecutivi. `0` disabilita il trim. Implementazione: `audio_utils.trim_pcm_trailing_silence()`) |
| `ABM_GEMINI_TRIM_TAIL_THRESHOLD` | `200` (soglia ampiezza int16 assoluta sotto cui un sample e` considerato "silenzio" durante il trim; 200 ≈ -44 dB. Range 0-32767. Valori troppo alti rischiano di tagliare l'attacco/coda di parola) |
| `ABM_GEMINI_HTTP_TIMEOUT_MS` | `25000` (fallback **generico** usato solo se il modello non ha un default proprio nel catalogo `GEMINI_MODELS` né un override `_<KEY>`; applicato per-call via `GenerateContentConfig.http_options=HttpOptions(timeout=...)`. Con `flash25` ritirato, oggi sia `flash31` che `flash38` hanno sempre un default di catalogo e questo fallback globale non entra mai in gioco in condizioni normali) |
| `ABM_GEMINI_HTTP_TIMEOUT_MS_FLASH31` | `60000` (timeout HTTP in ms per le call su modello **`flash31`** — `gemini-3.1-flash-tts-preview`. Google e' piu` lento su flash31 che su flash38: audio gen piu` lenta. Senza maggiorazione i chunk normali finiscono in 504 `DEADLINE_EXCEEDED`. Selezione automatica via `_http_timeout_ms(model_key)` in `gemini_tts.py:1161`) |
| `ABM_GEMINI_HTTP_TIMEOUT_MS_FLASH38` | `40000` (default di catalogo per `flash38` — `gemini-3.8-flash-tts`, stesso valore su API key (Tier 3) e Vertex. Piu` basso di flash31 perche' la generazione WAV e' piu` rapida lato Google nel test Beren del 27/09/2026) |
| `ABM_GEMINI_PREVIEW_TIMEOUT_SEC_FLASH31` | `65` (timeout in **secondi** del `ThreadPoolExecutor` wrapper in `/api/preview_audio` per modello `flash31`; vedi `audiobook_app.py:4962`. Deve essere ≥ HTTP timeout flash31 + buffer per non strozzare la call Google) |
| `ABM_GEMINI_PREVIEW_TIMEOUT_SEC_FLASH38` | `45` (idem per `flash38`. Il timeout usato dal client JS in `/api/preview_audio` **non è più hardcoded per modello**: `/api/voices` espone `_gemini.preview_timeout_ms[model_key]` popolato da questo valore, e il frontend lo legge dinamicamente — vedi §7.5.2) |
| `ABM_GEMINI_RATE_MODE` | `prompt` |
| `ABM_GEMINI_MAX_FAILED_RATIO` | `0.05` (oltre questa frazione di chunk falliti il job va in `partial`, per tutti i motori: dal 18/10/2026 l'email di completamento e la SPA avvisano che quei tratti sono muti — `generation_engine._partial_email_texts`, chiave SPA `partial_silent_warn`) |
| `ABM_FAILED_CHUNK_RETRY_ROUNDS` | `2` (round di ripasso dei chunk falliti a fine sintesi, prima dell'assembly — `generation_engine._failed_chunk_retry_params`, edge/google/Gemini; VoxCPM e Speechify esclusi. `0` = ripasso spento) |
| `ABM_FAILED_CHUNK_RETRY_PAUSE_SEC` | `30` (pausa prima del round k di ripasso = k × valore, interrompibile dal cancel: con i default 30 s + 60 s) |
| `ABM_GEMINI_REFUND_FAILED_RATIO` | `0.0` (oltre questa frazione il job va in `error` con refund integrale — `0.0` = qualsiasi chunk silenziato innesca il refund; impostare `>1` per disabilitare) |
| `ABM_GEMINI_EARLY_ABORT_RATIO` | `0.30` (early-abort: durante la generazione Gemini, se la frazione di chunk silenziati sul campione processato supera questo valore, il job viene **interrotto subito** (non a fine libro) e instradato allo stesso path refund-qualità — `generation_engine._gemini_quality_refund` via eccezione `_GeminiQualityAbort`. Evita di macinare l'intero libro e bruciare token Gemini su un job già compromesso. Impostare `>1.0` per disabilitare. Vedi anche `ABM_GEMINI_EARLY_ABORT_MIN_CHUNKS`) |
| `ABM_GEMINI_EARLY_ABORT_MIN_CHUNKS` | `15` (campione minimo di chunk processati prima che l'early-abort possa scattare: evita aborti su rumore iniziale di libri corti) |
| `ABM_GEMINI_FORENSIC_RETENTION_DAYS` | `7` (giorni di retention forense della `work_dir` per i job Gemini falliti con refund — `kind` ∈ `quality`/`quota`/`budget`/`preflight`/`generic`. Marker JSON `.forensic_retain.json` scritto da `generation_engine._write_forensic_marker()` invocato in `_admin_alert_gemini_failure()` (linea ~1123); gate `audiobook_app._forensic_marker_protects()` (linea ~8956) applicato a `_cleanup_job` e ai tre branch orphan del cleanup loop. Sopravvive a restart del service. `0` = disabilita la retention forense (dir cancellata immediatamente al passaggio a `status=error`). La mail admin (`email_service._admin_notify_gemini_failure`) include link a `/admin/job/<job_id>/forensic.zip` — endpoint Flask `audiobook_app.admin_forensic_zip` che zippa on-the-fly la dir, gated da `ABM_ADMIN_TOKEN` via cookie HttpOnly o header `X-Admin-Token`) |
| `ABM_GEMINI_CANCEL_LOCK_PCT` | `70` (soglia % di progresso oltre cui il cancel volontario di un job PREMIUM viene rifiutato da `/api/cancel` con HTTP 409 `cancel_locked_progress` + campo `lock_pct`; vedi `audiobook_app.py:5745`. Range valido `(0..100)`; valori `<=0` o `>=100` disabilitano il lock. Il client `static/js/app/job_control.js` disabilita preventivamente il pulsante "Cancel" sopra la stessa soglia hardcoded `_GEMINI_CANCEL_LOCK_PCT_CLIENT=70`; allineare se si cambia il server) |

### 7.5.1 RPM/RPD per modello

Throttle lato client fra due chiamate consecutive allo stesso modello, e cap giornaliero locale — entrambi indipendenti dal rate limiting che Google applica lato server.

| Variabile | Default | Note |
|-----------|---------|------|
| `ABM_GEMINI_RPM_<KEY>` | `default_rpm` del catalogo (`flash31`: `0` = nessun throttle; `flash38`: `800`, calibrato sul Tier 3: 1K RPM / 1M TPM nominali, ma a ~1.200 token/chunk da 450 caratteri il TPM morde prima, da cui l'800 di margine) | Se `>0`, convertita in intervallo minimo fra chiamate: `min_interval_ms = ceil(60000 / RPM)`. Precedenza: `ABM_GEMINI_RPM_<KEY>` (se `>0`) → `ABM_GEMINI_MIN_INTERVAL_<KEY>_MS` (alias storico, vedi sotto) → `default_rpm` di catalogo → nessun throttle. File: `gemini_tts.py:_min_interval_ms` (945). |
| `ABM_GEMINI_MIN_INTERVAL_<KEY>_MS` | *(vuoto)* | **Alias storico** in millisecondi diretti (pre-esistente a `ABM_GEMINI_RPM_<KEY>`): se valorizzata e `ABM_GEMINI_RPM_<KEY>` è assente o `0`, vince questa. Non deprecata: entrambe le forme restano lette, non serve migrare gli ambienti già configurati. |
| `ABM_GEMINI_RPD_<KEY>` | `default_rpd` del catalogo (`0` per entrambi i modelli oggi, cioè nessun cap locale — il limite reale è quello del Tier Google) | Cap giornaliero locale per modello, indipendente dall'RPD contrattuale Google. File: `gemini_tts.py:_rpd_cap` (958). |
| `ABM_GEMINI_RPD_SAFETY_RESERVE` | `0` | Margine di sicurezza sottratto al cap RPD effettivo (per non arrivare esattamente al limite Google). File: `gemini_tts.py:_rpd_safety_reserve` (963). |

`<KEY>` = model_key maiuscolo senza simboli (`FLASH31`, `FLASH38`).

### 7.5.2 Estrazione audio: PCM (`flash31`) vs WAV (`flash38`)

`flash38` risponde con audio **WAV/RIFF** invece del PCM grezzo di `flash31`. `gemini_tts._extract_audio_pcm(response, model_key)` gestisce entrambi i formati: per il ramo WAV usa il modulo standard `wave` per fare il parsing dell'header e validare che il formato sia **esattamente 24 kHz / mono / 16-bit** prima di estrarre i frame raw; un formato diverso solleva `GeminiAudioFormatError` (job-fatal per quel chunk, non silenzioso). Nessuna env dedicata: il ramo è selezionato automaticamente dal `model_key`, non da un content-type esplicito.

Anche il timeout di preview lato client non è più hardcoded per modello: `/api/voices` espone il campo `_gemini.preview_timeout_ms[model_key]` (valorizzato da `ABM_GEMINI_PREVIEW_TIMEOUT_SEC_<KEY>` × 1000), e `static/js/app/*.js` lo legge da lì invece di avere soglie fisse in JS.

### 7.5.3 Modello "non disponibile" e cooldown (`gemini_availability.py`)

Modulo foglia separato dal circuit breaker Cloudflare→Vertex di `tts_backend_state.py` (§7.9): quest'ultimo gestisce il *failover fra backend* dello stesso modello, `gemini_availability.py` gestisce lo stato "il modello stesso non è al momento utilizzabile" (tipicamente `flash38` quando sono caduti API key, Vertex **e** il modello sostituto `flash31`).

| Variabile | Default | Note |
|-----------|---------|------|
| `ABM_GEMINI_UNAVAILABLE_COOLDOWN_SEC` | `900` | Durata del cooldown dopo un errore fatale marcato non disponibile. Scaduto il cooldown, il modello ritorna automaticamente offerto senza intervento admin. File: `gemini_availability.py:cooldown_sec`. |

Stato persistito in JSON (via `gemini_availability.init(data_dir)`), API: `mark_unavailable(model_key, reason, now=None)`, `is_unavailable(model_key, now=None)`, `clear(model_key)`, `snapshot(now=None)`. Un modello entra in cooldown quando la sua entry di catalogo ha `mark_unavailable_on_fatal=True` (solo `flash38` oggi: `flash31` resta `False`, un errore fatale su `flash31` non lo nasconde dal catalogo) e una call fallisce con un errore non recuperabile. `gemini_tts.model_unavailable(model_key)` consulta questo stato per escludere il modello da `offered_model_keys()`.

**Reset manuale**: `GET/POST /admin/api/gemini_model_availability` (`{action: "reset", model_key}`), distinto dall'endpoint `/admin/api/tts_backend` che resetta solo il breaker.

### 7.6 Note operative

- **Requisito**: Gemini Tier 2 o 3 (RPD elevato). Il default `ABM_GEMINI_CHUNK_CHARS=700` privilegia stabilita` acustica e prosodia uniforme sul numero di richieste; un libro medio genera centinaia di chunk e satura rapidamente i 100 RPD/modello del Tier 1.
- Voice ID formato: `gemini:<model_key>:<voice_name>` (es. `gemini:flash31:Zephyr`).
- Modelli supportati: `flash31` (Gemini 3.1 Flash TTS), `flash38` (Gemini 3.8, etichetta UI "PREMIUM+"). `flash25` ritirato il 27/09/2026, rimosso dal catalogo `GEMINI_MODELS`.
- 30 voci prebuilt × 2 modelli = 60 entry per lingua UI. `flash38` è però **disabilitato di default** (§7.11): finché `ABM_FLASH38_ENABLE` non è impostata, le sue 30 voci non compaiono nel catalogo `/api/voices`.
- Chunk max chars: `700` globale, override per lingua via `ABM_GEMINI_MAX_CHUNK_CHARS_<LANG>` (es. `ABM_GEMINI_MAX_CHUNK_CHARS_IT=850`).
- Quality tuning: `ABM_GEMINI_TEMPERATURE=0.75` riduce la deriva metallica, `ABM_GEMINI_INTER_CHUNK_GAP_MS=100` inserisce un micro-silenzio tra chunk consecutivi in PCM, e `ABM_GEMINI_TRIM_TAIL_MS=800` tronca il trailing silence naturale che ogni chunk Gemini porta con se` (la combinazione dei due elimina pause percepibili di "qualche secondo" tra chunk lasciando un boundary acustico naturale).
- Stato utilizzo persistito in `<ABM_DATA_DIR>/gemini_tts_usage.json`, preview cap in `gemini_tts_previews.json` (atomic write tmp+rename).
- **Kill-switch admin** persistito in `<ABM_DATA_DIR>/gemini_admin_state.json` (`{disabled, reason, updated_at}`). Quando `disabled=true`, `gemini_tts.is_available()` ritorna `False`: il pannello Voci PREMIUM scompare dalla UI utente, stime e pagamenti Premium rispondono 503. Toggle via `GET/POST /admin/api/gemini_kill_switch` o dalla pagina `/admin/audit-tts`. Stato ricaricato in `gemini_tts.init()` al boot.
- **Cancel volontario PREMIUM** (`generation_engine.py:2708+`): branch `_CancelledError` calcola `retained_eur` via `cancel_policy.compute_cancel_retention(google_cost, method, paid)` con floor = `provider_cost + fee_PayPal` (solo se metodo `paypal`). Esiti:
  - `retained > 0` → outcome audit `cancelled_partial`, refund parziale = `paid - retained`, MP3 parziale codificato dai `chunk_*.pcm` accumulati, token download creato, email `_send_gemini_cancelled_partial_email` (IT-only) inviata se email registrata e MP3 generato.
  - `retained == 0` → outcome audit `cancelled_refunded`, refund integrale, nessuna email custom (resta path legacy).
  - Refund PayPal → nuovo voucher bonus (codice in email); refund su voucher originale → riaccredito silenzioso.
  - Job campi popolati: `cancel_meta = {paid_eur, retained_eur, refund_eur, progress_pct, partial_audio_delivered}` + `partial_download_url` + `partial_download_token`. Esposti via SSE `/api/progress/<job_id>` (`audiobook_app.py:5671+`) per rendering UI client.
  - Soglia anti-abuso: oltre `ABM_GEMINI_CANCEL_LOCK_PCT` (default 70%) `/api/cancel` ritorna HTTP 409 con `lock_pct`, il client mostra modal informativo invece di cancellare.

### 7.7 Audit log dei costi (`gemini_cost_audit.py`)

Per ogni generazione TTS Premium completata, fallita o cancellata, viene scritto un record JSONL nel file mensile `<ABM_DATA_DIR>/gemini_cost_audit_YYYY-MM.jsonl` (append-only, lock per scrittura).

**Campi record (18 base + 5 condizionali su esito `cancelled_*`):**

| Campo | Descrizione |
|-------|-------------|
| `ts` | Timestamp ISO8601 UTC della scrittura |
| `job_id` | ID job applicativo |
| `client_id` | Cookie client (opaco) |
| `email` | Email associata al pagamento (vuota per free) |
| `language` | Lingua sintesi |
| `model_key` | `flash31` o `flash38` |
| `backend` / `backends` | Backend che ha eseguito piu' chunk (`cloudflare` / `openrouter` / `vertex` / `apikey`) e dettaglio `{backend: chunk}`: con un failover a meta' libro i due dicono cose diverse. Vuoto/`{}` nei record precedenti al 12/10/2026. Anche nella riga live di `/admin/audit-tts`. |
| `voice` | Nome voce |
| `chars_total` | Caratteri sintetizzati |
| `chunks_total` | Numero chunk inviati |
| `audio_seconds_estimated` | Stima ex-ante (rate model+lang) |
| `audio_seconds_actual` | Misurato (bytes PCM / (24000·2)) |
| `google_cost_eur_est` | Costo provider stimato ex-ante (caso peggiore fra i backend abilitati) |
| `google_cost_eur_actual` | Costo provider effettivo (token in/out × tariffa del backend che ha eseguito, IVA dove dovuta) |
| `user_price_eur_charged` | Prezzo addebitato all'utente (quotato sui secondi stimati) |
| `user_price_eur_should_have_been` | Listino sui secondi di audio **reali** (`compute_user_price_eur(audio_seconds_actual)`) |
| `delta_eur` | `should_have_been - charged`: errore di stima della durata in euro |
| `delta_pct` | `delta_eur / should_have_been × 100` (positivo = audio più lungo del quotato) |
| `margin_eur_actual` | `charged - google_cost_eur_actual` |
| `outcome` | `completed` \| `failed_refunded` \| `cancelled_refunded` \| `cancelled_partial` \| `recovered_refunded` |
| `cancel_paid_eur` | (solo `cancelled_*`) Importo pagato dall'utente, copiato da `job["cancel_meta"]["paid_eur"]` |
| `cancel_retained_eur` | (solo `cancelled_*`) Trattenuto = listino dell'audio già prodotto (tariffa €/ora × secondi reali), tetto al pagato (vedi `cancel_policy.compute_cancel_retention`) |
| `cancel_refund_eur` | (solo `cancelled_*`) Refund = `paid - retained` |
| `cancel_progress_pct` | (solo `cancelled_*`) % progresso al momento del cancel |
| `cancel_partial_audio_delivered` | (solo `cancelled_*`) Bool: MP3 parziale consegnato all'utente via token download |

**Retention:** `ABM_COST_AUDIT_KEEP_MONTHS` (default 48 mesi, uso fiscale) per i tre audit di costo, `ABM_AUDIT_KEEP_MONTHS` (default 6) per audit dei judge, leak LLM e code tagliate: `jsonl_audit.purge_all()` (riga 50) gira una volta al giorno nel campionatore del carico (`_load_metrics_sampler`, insieme a `load_metrics.purge()`) e cancella i file mensili oltre la finestra (il mese corrente conta 1). Fino al 2026-10-09 la retention era manuale.

**Parametri di tuning:** `delta_pct_avg` misura l'errore della tabella car/s della lingua (il prezzo è tariffa fissa × secondi stimati, §7.3). "Calcola parametri suggeriti" in `/admin/audit-tts` raggruppa per (modello, lingua, velocità), riporta i **car/s reali** del gruppo accanto al valore di tabella e suggerisce:
- delta > +5% (audio reale più lungo del quotato, prezzo incassato sotto il dovuto): **ridurre** `ABM_GEMINI_CHARS_PER_SEC_<LANG>`;
- delta < −5%: **alzare** `ABM_GEMINI_CHARS_PER_SEC_<LANG>`;
- la tariffa €/ora si ritocca solo per scelta commerciale, non per calibrazione.

Il rate empirico del log (`gemini_tts_rate_log.json`, clampato a [0.75, 1.35] × baseline della lingua) alimenta solo la stima di costo provider. Valori CJK di tabella: `zh` 4.0, `ja` 5.4 (job E0d9F_TgsgtdRSwhm1HIMg, ott 2026: 5.46 reale contro 14.09 stimato), `ko` 6.0 provvisorio senza job reali. Valgono per tutti i modelli Gemini (il rate non dipende dal modello).

**Persistenza job pagati unificata:** dalla v3.13.x, sia i pagamenti per Ottimizzazione testo AI sia quelli per voci Premium sono tracciati in `<ABM_DATA_DIR>/_paid_jobs_done.json` (campo `purpose`: `"llm"` o `"gemini"`). La migrazione del vecchio `_paid_opt_done.json` è automatica all'avvio (backup `.pre_unify_bak`).

### 7.8 Backend Cloudflare — ledger locale del credito e pre-allarme (`tts_backend_state.py`)

Il credito Cloudflare AI Gateway è **prepagato**, è denominato **in dollari** e non è leggibile via API (gli endpoint di fatturazione rispondono 403: il token è deliberatamente ristretto a Workers AI). Il saldo residuo è quindi una **stima**: `ABM_CF_CREDIT_BALANCE_USD` è il saldo che l'admin dichiara dopo ogni ricarica, da cui `tts_backend_state.credit_left_usd()` sottrae la spesa cumulata nel ledger locale (`add_spend()`, chiave globale `_credit` nel file di stato — il credito è unico per l'account, non per modello).

**Tutto il sottosistema ragiona in USD**, la valuta in cui Cloudflare denomina il credito e fattura Workers AI: la cifra del pannello e quella della dashboard del fornitore vanno confrontabili a occhio, senza un cambio di mezzo. Il costo per chiamata era già calcolato nativamente in USD (`_breakdown()` → `total_usd`), quindi il ledger in dollari **toglie** una conversione invece di aggiungerla. `ABM_GEMINI_USD_EUR_RATE` (§7.1) interviene solo per due cose: migrare un ledger vecchio scritto in euro e affiancare l'equivalente in euro nel pannello. **Non entra mai nel confronto che decide un allarme** — saldo, spesa e soglia si confrontano fra loro sempre in USD, così un ritocco del cambio non può far scattare né tacere il pre-allarme.

| Variabile | Default | Descrizione |
|-----------|---------|-------------|
| `ABM_CF_CREDIT_BALANCE_USD` | `0` | Saldo Cloudflare dichiarato dall'admin dopo l'ultima ricarica, **in USD**. `0` (non dichiarato) disabilita il pre-allarme: evita rumore costante su installazioni che non usano Cloudflare o non hanno ancora eseguito la procedura di accensione. |
| `ABM_CF_CREDIT_ALERT_USD` | `5` | Soglia di residuo stimato (USD) sotto cui scatta il pre-allarme sul credito. |
| `ABM_CF_CREDIT_CHECK` | `1` | Interruttore del controllo del credito. `0`/`false`/`no`/`off` spegne **pre-allarme e residuo**, lasciando intatta la contabilità (`add_spend` continua ad accumulare). Da usare quando la **ricarica automatica a soglia** è attiva sul pannello Cloudflare: lì il credito si rialza da solo, il residuo stimato non descrive più nulla di azionabile e l'email diventerebbe rumore periodico su una condizione che il fornitore risolve da sé. |

**`ABM_CF_CREDIT_CHECK=0` non è equivalente a `ABM_CF_CREDIT_BALANCE_USD=0`.** Entrambi producono silenzio, ma per ragioni diverse: il saldo a 0 dice «non so quanto credito ho», l'interruttore dice «non voglio che il credito venga sorvegliato». La differenza conta al primo incidente, davanti a un pannello muto: distingue una configurazione dimenticata da una scelta. A controllo spento il pannello mostra la **spesa cumulata** al posto del residuo, l'email di failover **non allega** il residuo, e `claim_credit_alert()` ritorna `False` **senza consumare** l'allarme — riaccendendo il controllo lo si ritrova ancora armato.

**Nomi precedenti.** `ABM_CF_CREDIT_BALANCE_EUR` / `ABM_CF_CREDIT_ALERT_EUR` sono ancora onorati come ripiego: il valore viene convertito al cambio dichiarato e usato lo stesso, con un avviso a stdout una volta per processo. Il ripiego non è cortesia — un deploy che arrivasse prima dell'aggiornamento dell'unit systemd leggerebbe `0`, e un saldo `0` spegne il pre-allarme in silenzio: l'admin scoprirebbe il credito finito dal failover, cioè proprio dall'evento che il pre-allarme esiste per anticipare. Allo stesso modo un ledger su disco con `spent_eur` viene riconvertito in USD al caricamento (mai buttato: ripartire da 0 speso su un credito già consumato farebbe risalire il residuo e tacere l'allarme fino all'esaurimento vero). La migrazione **non** tocca `_STATE_VERSION`, che governa le voci di modello: cambiarlo renderebbe illeggibile l'intero stato e spegnerebbe Cloudflare su tutti i modelli al primo avvio dopo il deploy.

**API del modulo:** `add_spend(model_key, usd)`, `reset_spend()` (da chiamare alla ricarica: azzera il ledger e riarma l'allarme), `credit_left_usd()`, `credit_spent_usd()` (spesa cumulata, l'unica metà del conto significativa a controllo spento), `credit_balance_usd()` / `declared_balance_usd()` (saldo dichiarato, pure: `0` = residuo non conoscibile), `credit_alert_threshold_usd()`, `credit_check_enabled()`, `usd_eur_rate()` / `to_eur()` (solo display), `credit_alert_pending()`, `claim_credit_alert()`, `mark_credit_alerted()`.

**Il riarmo dell'allarme deve restare raggiungibile senza failover.** `reset_spend()` è l'unica funzione che riporta `alerted` a `False`, e il ciclo normale del credito (residuo sotto soglia → email di pre-allarme → ricarica → topup) avviene con Cloudflare **ancora sano**, cioè senza alcun trip. Il suo unico innesco in console è quindi il pulsante **«Ho ricaricato il credito»** del pannello «Backend TTS» (`POST /admin/api/tts_backend {"action":"topup"}`), abilitato ogni volta che `ABM_GEMINI_BACKEND=cloudflare` e **indipendente da `tripped_at`**. Nella forma precedente era una casella accanto al pulsante di rientro, abilitato solo dopo un trip: l'allarme partiva una volta sola nella vita dell'installazione e il residuo mostrato in console restava sbagliato per sempre (saldo dichiarato rialzato, `spent_usd` che continuava ad accumulare dal ciclo precedente).

**Dove scatta davvero il pre-allarme.** Subito dopo ogni `add_spend()` riuscito, in `gemini_tts._maybe_alert_credit(model_key)` (chiamata da `synthesize()` solo quando il backend che ha eseguito è Cloudflare): è l'unico istante in cui il residuo stimato può essere sceso sotto soglia, e il backend è ancora sano — cioè c'è ancora tempo per ricaricare. La funzione verifica **prima** che un notifier sia registrato e **poi** chiama `claim_credit_alert()`, mai il contrario: senza notifier la `claim` brucerebbe in silenzio l'unica notifica disponibile. Il notifier è registrato in `audiobook_app` (`_on_cf_credit_alert` → `email_service.admin_notify_cf_credit_low`), email **dedicata** e distinta da quella di failover (`admin_notify_tts_backend_switch`), che invece annuncia un guasto già avvenuto. `claim_credit_alert()` resta invocata anche dal notifier di switch, ma **solo** per sopprimere l'email di pre-allarme separata quando lo switch la anticipa: il residuo mostrato nell'email di failover si legge sempre da `credit_left_usd()` (pura) quando c'è un saldo dichiarato e il controllo del credito è acceso, mai dall'esito della claim. Legarlo a quell'esito faceva sparire il numero proprio quando serve di più — credito già sotto soglia significa allarme già consumato, cioè claim `False`.

**Ispezione e consumo dell'allarme sono due funzioni diverse, e la distinzione non e' cosmetica.**

- `credit_alert_pending()` e' **puro**: nessuna mutazione, nessuna scrittura. Ritorna `True` finche' il residuo stimato e' sotto soglia e l'allarme non e' stato consumato. E' la funzione da usare per mostrare lo stato in una pagina admin o in una diagnostica: chiamarla N volte da' sempre lo stesso esito.
- `claim_credit_alert()` **consuma** l'allarme: check-and-set atomico sotto lock, ritorna `True` a **esattamente un** chiamante e persiste il flag. Va chiamata **solo** nel punto in cui l'email parte davvero, esattamente come `trip()`. Chiamarla per ispezione brucia l'unica notifica e nessuno riceve niente.

**Forma del file di stato.** Il file porta un marcatore esplicito `version: 2` al livello superiore; le voci per-modello del breaker stanno dentro `models`, il ledger del credito sotto `_credit`. I file scritti dalle versioni precedenti (forma piatta, senza marcatore) vengono migrati in lettura senza perdere trip. Il marcatore e' l'**unico** criterio di riconoscimento: `version` assente significa forma vecchia, `version` presente ma diversa da `2` significa dato illeggibile e attiva il fail-safe (ogni modello considerato scattato). Non si deduce mai il formato dalla forma dei dati: dedurlo aveva gia' prodotto una perdita silenziosa di trip.

### 7.9 Backend Cloudflare — failover automatico e circuit breaker (`tts_backend_state.py`)

Il passaggio Cloudflare → Vertex e' **automatico e immediato**: quando il backend Cloudflare si rivela non utilizzabile, il modello viene marcato come "scattato" su disco (`<ABM_DATA_DIR>/_tts_backend_state.json`) e da quel momento risolve a Vertex. Il rientro avviene in due modi, entrambi passando da `reset()`, che deve anche invalidare la cache in-process `gemini_tts._BACKEND`, altrimenti il processo vivo continua a servire Vertex: **subito** dal pulsante in console admin, oppure **da solo** quando la sonda di rientro descritta in §7.9.1 ottiene audio valido da Cloudflare. Non esiste half-open sul traffico reale: nessun job viene mai usato per capire se il backend sia guarito.

**Contratto del rientro (`POST /admin/api/tts_backend {"action":"reset"}`).** L'endpoint azzera il trip su disco e fa il **`pop`** della voce di cache di ogni `model_key` noto — mai un valore forzato, nemmeno sul modello target: il backend torna a essere deciso da `_resolve_backend` alla sintesi successiva, cioè dalla configurazione dichiarata e da `id_cloudflare`. Due guardie sull'ingresso, entrambe lato server perché il bottone disabilitato in console è scavalcabile da una chiamata diretta all'API: `model_key` non presente in `GEMINI_MODELS` → **400** (una chiave inventata materializzerebbe per sempre una voce spuria nel file di stato); `ABM_GEMINI_BACKEND != "cloudflare"` → **409** (con quella configurazione la sintesi non userà mai Cloudflare, quindi riarmare il breaker non cambia nulla e la console direbbe il falso). `model_key` è coerciuto a stringa prima di ogni confronto: dal corpo JSON può arrivare una lista o un dict, e un valore unhashable produrrebbe un **500** invece del 400 previsto.

**Contratto del topup (`POST /admin/api/tts_backend {"action":"topup"}`).** Azione **distinta** dal rientro: chiama `tts_backend_state.reset_spend()` e **non tocca il breaker** (nessun `reset()`, nessuna invalidazione di `gemini_tts._BACKEND`) — aver ricaricato il credito non dimostra che la causa del guasto sia stata risolta. Stesse due guardie del rientro, stesso `_log_activity` (`ADMIN_TTS_CREDIT_TOPUP`, con il residuo stimato **prima** dell'azzeramento: una forense sul credito deve poter ritrovare la spesa cancellata). Il campo `topup` dentro `action="reset"` (forma precedente) è stato rimosso e, se valorizzato a vero, è rifiutato con **400** invece di essere ignorato in silenzio: ignorarlo lascerebbe il ledger intatto facendo credere il contrario a chi ha appena ricaricato.

Il job in corso non viene interrotto: prosegue su Vertex **dal chunk corrente**, e il backend viene ricalcolato ad ogni tentativo di retry. All'ingresso di Vertex parte una email immediata all'admin: `trip()` e' un check-and-set atomico sotto lock e ritorna `True` a **esattamente un** chiamante, quindi la notifica non ha bisogno di un secondo meccanismo di deduplica.

| Variabile | Default | Descrizione |
|-----------|---------|-------------|
| `ABM_CF_TRIP_FAILURES` | `3` | Fallimenti consecutivi dopo i quali un errore `retryable` / `rate_limited` fa scattare il breaker. Floor a 1; valore non numerico → default. Un successo azzera il contatore. Il primo 429 di OpenRouter in una chiamata non conta (pausa `ABM_OR_429_PAUSE_SEC`, dalla v3.154.1). Gli errori `backend_down` fanno scattare **subito**, ignorando la soglia; `fatal` e `content_rejected` non fanno scattare nulla (sono difetti della richiesta, non del backend; eccezione i canali Google di `flash38`, §7.9.2). Allo scatto il contatore riparte da zero: il ripiego non eredita i fallimenti del backend abbandonato. Su OpenRouter e' `content_rejected` ogni 400 il cui messaggio contiene `content moderation`, `PROHIBITED_CONTENT`, `SAFETY` o `BLOCKLIST` (`gemini_transport.py:_OR_CONTENT_REJECTED_MARKS`, dal v3.132.4): prima erano `retryable` e tre rifiuti dello stesso chunk spostavano `flash38` su API key (job 8db7VnSUuZTMnsMJPm_Byg, 15/10/2026). Col timeout a 65 s il budget di failover e' 3 x 65 s = ~195 s: allungamento **voluto** (ruling 21/09/2026, vedi `ABM_CF_TIMEOUT_MS`), perche' la soglia serve a distinguere il guasto dalla lentezza, non ad accorciare l'attesa dell'utente. Abbassarla per «far scattare prima il breaker» e' il difetto che ha prodotto gli episodi del 19 e del 21/09/2026. File: `gemini_tts.py:_cf_trip_failures` (376). |
| `ABM_CF_TIMEOUT_MS` | `65000` | Timeout HTTP (ms) delle call verso Workers AI. Floor a 1000; valore non numerico → default. Indipendente dai timeout Vertex (`ABM_GEMINI_HTTP_TIMEOUT_MS*`) perche' la latenza del gateway Cloudflare ha un profilo diverso. **Storia: `60000` fino al 14/09/2026, `25000` fino al 19/09/2026, `45000` fino al 21/09/2026.** I 60 s erano troppi (tre chunk moribondi tenevano fermo un job pagato per 2 min 7 s prima del failover); i 25 s troppo pochi (risposte **riuscite** fra 11,9 s e 22,5 s nel log dell'AI Gateway: 31 timeout in un giorno su un backend sano). Il 21/09/2026 la coda si e' spostata di nuovo — risposte riuscite fra 11,7 s e **44,6 s** — e 45 s tagliavano di nuovo sulle richieste sane: breaker scattato su `flash31` alle 13:07:58 e **sonda di rientro fallita «dopo 45.1s» su poche parole di sintesi**, cioe' latenza indipendente dalla lunghezza del testo. A 65 s il margine sul peggior caso sano osservato e' ~1,5x. **Ruling 21/09/2026:** in questo backend il costo viene prima dell'attesa (Cloudflare e' l'opzione economica, Vertex azzera il margine), quindi il timeout si tara perche' non tagli mai una risposta sana, non perche' faccia scattare presto il failover; l'allungamento del budget (vedi `ABM_CF_TRIP_FAILURES`) e' voluto. In produzione la stessa cifra e' nell'unit systemd. File: `gemini_tts.py:_cf_timeout_ms`. |

#### 7.9.1 Sonda di rientro automatico su Cloudflare

Dopo un trip, un **sorveglianti in background** (`audiobook_app._cf_probe_supervisor`, 18332) sveglia periodicamente `gemini_tts.probe_cloudflare(model_key)` per i modelli con un appuntamento scaduto. La sonda sintetizza **due parole** su Cloudflare, butta via l'audio e, se il backend risponde, riarma il breaker: il modello torna su Cloudflare senza alcun intervento.

**Perche' adesso si puo', e prima no.** L'obiezione storica al rientro automatico — *«un backend caduto per credito esaurito tornerebbe a cadere subito, e ogni caduta costa un job»* — vale solo per un rientro che si misuri con il **traffico vero**. Una sonda in background non ha alcun utente collegato: un tentativo fallito costa una richiesta HTTP rifiutata, non un audiolibro rimandato a meta' su un backend ancora guasto. La sonda non gira **mai** dentro un job, e il rientro avviene fra un job e l'altro.

**Cause di trip sondabili (whitelist `gemini_tts._CF_PROBE_REASONS`).** Solo `<p>_backend_down` e `<p>_consecutive_failures` con `<p>` = `cf`, `or`, `ak`, `vx` (`_TRIP_PREFIX`: Cloudflare, OpenRouter, API key, Vertex), cioe' le uniche **misurate** e quindi ri-misurabili. `cf_backend_down` e' emesso esclusivamente per credito esaurito (HTTP 402 / codice provider 2021) ed e' incluso di proposito: sondarlo costa una richiesta rifiutata e si risolve da solo dopo una ricarica, senza dipendere dalla memoria dell'admin. I trip "virtuali" del fail-safe (`state_file_unreadable`, `state_entry_corrupt`) **non si riarmano mai da soli**: uno stato che non sappiamo leggere non e' una misura, e ripristinarlo in automatico sarebbe esattamente il ripristino silenzioso che il fail-safe esiste per impedire.

**Ammissibilita' ricontrollata a ogni tick, mai congelata allo scatto** (`_cf_probe_eligible`): interruttore acceso, primario configurato sorvegliato (`primary_is_watched`), sue credenziali presenti, modello ospitato da quel backend, modello ancora scattato, causa in whitelist. Se una condizione cade, la sonda viene **disarmata** (`clear_probe`) lasciando il trip in piedi: il rientro torna manuale, e non si continua a bussare su un backend che nessuna sintesi userebbe piu'.

**Esiti di `probe_cloudflare()`** — `"returned"` | `"failed"` | `"deferred"` | `"disarmed"`:

- **`returned`**: audio valido, oppure `content_rejected` (codice 2017 / HTTP 422). Il rifiuto del filtro contenuti arriva solo se il backend **risponde**: contarlo come fallimento rimanderebbe il rientro di ore per il motivo sbagliato. Segue `reset()`, `pop` della cache `_BACKEND` per **ogni** `model_key` noto (mai un valore forzato: `_set_backend(mk, "cloudflare")` scavalcherebbe `_resolve_backend` e inchioderebbe su Cloudflare anche un modello che Cloudflare non ospita) ed email di rientro all'admin.
- **`failed`**: qualunque altro `TransportError`, risposta vuota o eccezione inattesa. Il trip resta, l'intervallo **raddoppia** e l'appuntamento si sposta.
- **`deferred`** (solo con Cloudflare primario, dalla v3.233.0: il ledger e' il suo credito): credito dichiarato sotto la soglia d'allarme. La sonda **non viene eseguita** e l'appuntamento si sposta **senza** raddoppiare e senza contare un fallimento: direbbe solo cio' che gia' sappiamo (il 402 arriverebbe comunque), e far correre il backoff verso il tetto proprio mentre l'admin sta ricaricando renderebbe il rientro piu' lento di quanto serva.
- **`disarmed`**: condizioni di ammissibilita' non soddisfatte.

**Il raddoppio parte da `probe_delay_sec` persistito, non da un contatore di tentativi**: un riavvio del processo nel mezzo di un failover lungo riprende dal ritmo gia' raggiunto invece di ricominciare a bussare ogni mezz'ora. `probe_next_at` e' un **epoch float**, l'unico campo dello stato che sia un istante da confrontare; un valore illeggibile degrada a `0.0` ("scaduto adesso"), cioe' una sonda di troppo che si ri-arma da sola col valore giusto — il difetto opposto, un appuntamento che blocca il rientro per sempre, sarebbe molto peggiore.

**La sonda si paga.** L'audio prodotto e' audio vero: l'esito riuscito passa da `add_spend()` come qualunque sintesi. Un rientro che non toccasse il ledger farebbe divergere in silenzio il residuo stimato dal saldo reale — cioe' proprio il numero su cui si decide se ricaricare.

**Ordine allo scatto: prima si arma, poi si notifica.** L'email di switch annuncia **quando** cadra' la prima sonda leggendolo dallo stato persistito (`tts_backend_state.probe_info`); armare dopo la notifica le farebbe dire "rientro manuale" a ogni failover. Solo il primo chiamante che fa scattare il breaker arma l'appuntamento: con N thread che scoprono l'avaria insieme, ri-armare a ogni scatto rimanderebbe la prima sonda a ogni chiamata.

**Email di rientro** (`email_service.admin_notify_tts_backend_return`): immediata come quella di switch, intestazione verde, riporta sonde fallite e durata del failover in italiano leggibile ("2 ore e 35 minuti"). Non e' cortesia: e' la chiusura esplicita dell'incidente: finche' non arriva, l'admin deve assumere che il servizio giri su Vertex.

**API dello stato:** `schedule_probe(model_key, fra_sec)`, `clear_probe(model_key)`, `probe_due(model_key)`, `probe_info(model_key)` (`next_at` / `delay_sec` / `attempts` / `last_error`), `record_probe_failure(model_key, detail, *, factor=2.0, max_delay_sec=None)`, `defer_probe(model_key)`. Il modulo custodisce l'appuntamento ma non decide se la sonda vada fatta, esattamente come custodisce la soglia di trip senza decidere lo scatto.

| Variabile | Default | Descrizione |
|-----------|---------|-------------|
| `ABM_CF_PROBE_ENABLE` | `1` | Interruttore del rientro automatico. A `0`/`false`/`no`/`off` nessun appuntamento viene armato e una sonda gia' in calendario viene disarmata al primo tick: il rientro torna esclusivamente manuale dalla console. File: `gemini_tts.py:_cf_probe_enabled` (458). |
| `ABM_CF_PROBE_FIRST_SEC` | `900` | Attesa (s) fra lo scatto del breaker e la **prima** sonda. Floor 60. **Era 1800, dimezzato il 21/09/2026**: il prezzo della sonda si e' rivelato molto piu' basso di quanto l'intervallo originale presupponesse (`_CF_PROBE_TEXT` e' una parola, l'addebito una frazione di centesimo, e una sonda fallita per timeout non viene nemmeno registrata dal gateway), mentre ogni mezz'ora in piu' su Vertex e' margine azzerato su tutti i job PREMIUM di quella finestra. File: `gemini_tts.py:_cf_probe_first_sec` (463). |
| `ABM_CF_PROBE_MAX_SEC` | `10800` | Tetto (s) dell'intervallo fra sonde, raggiunto raddoppiando a ogni fallimento (15 min → 30 min → 1 h → 2 h → 3 h). Floor 60. Il tetto esiste perche' senza di esso un guasto lungo porterebbe l'intervallo a giorni, e il rientro arriverebbe molto dopo la riparazione. **Era 21600, dimezzato il 21/09/2026** insieme a `ABM_CF_PROBE_FIRST_SEC`: al tetto vecchio un guasto notturno poteva tenere spento il backend economico fino al mattino dopo pur essendo rientrato da ore; il tetto nuovo costa al massimo otto sonde al giorno. File: `gemini_tts.py:_cf_probe_max_sec` (481). |
| `ABM_CF_PROBE_TIMEOUT_MS` | `15000` (ma mai sotto `ABM_CF_TIMEOUT_MS`) | Timeout (ms) della sola sonda di rientro. Floor 1000 **e pavimento a `_cf_timeout_ms()`**: il valore configurato e' un tetto desiderato, non puo' rendere la sonda piu' severa della produzione. Con il default attuale la sonda usa quindi 65000 (in produzione `ABM_CF_PROBE_TIMEOUT_MS=65000` e' dichiarato anche esplicitamente nell'unit). **Perche' il pavimento:** il 19/09/2026 il breaker di `flash31` non rientrava perche' la sonda a 15 s bocciava un gateway che serviva le stesse richieste in 12–22 s; il raddoppio dell'intervallo (30 min → 6 h) trasformava quel falso negativo in ore di Vertex. Una sonda piu' stretta del traffico vero non misura il backend, misura se stessa. File: `gemini_tts.py:_cf_probe_timeout_ms`. |
| `ABM_CF_PROBE_TICK_SEC` | `60` | Periodo di risveglio del sorvegliante, cioe' la **granularita'** con cui gli appuntamenti vengono onorati (non la loro frequenza). Floor 10. File: `audiobook_app.py:_cf_probe_tick_sec` (18322). |

Il pannello **Backend TTS** della console admin mostra il prossimo appuntamento, le sonde fallite e l'ultimo errore (`GET /admin/api/tts_backend`, campi `probe_enabled`, `probe_next_at`, `probe_in_sec`, `probe_attempts`, `probe_last_error`, `probe_delay_sec`). Il pulsante di rientro resta: e' la via **immediata**, quando l'admin sa gia' che il guasto e' risolto e non vuole aspettare il prossimo appuntamento.

**Lettura fail-safe dello stato.** File **assente** = installazione pulita, nessun modello scattato (trattarlo come scattato disabiliterebbe Cloudflare dal primo avvio e la feature non si accenderebbe mai). File **presente ma illeggibile** = ogni modello e' considerato scattato finche' l'admin non interviene. Una singola voce per-modello corrotta viene materializzata come trip concreto con `reason="state_entry_corrupt"`, limitato a quel modello.

**Sicurezza:** il campo `detail` passato a `trip()` viene persistito su disco e stampato su stdout **senza redazione** — non deve mai contenere header o token.

#### 7.9.2 Catena di `flash38`: API Gemini → Vertex → `flash31` (v3.233.0)

Decisione del 20/12/2026. OpenRouter è fuori dalla catena: instrada sugli stessi due canali Google. Nessuna env nuova obbligatoria: soglia, pausa sul 429 e sonda sono quelle di §7.1 e §7.9.

| Gradino | Canale | Credenziali | Cosa sente l'utente |
|---|---|---|---|
| 1 | API Gemini (`apikey`) | `ABM_GEMINI_API_KEY` | Gemini 3.8 |
| 2 | Vertex, location `global` | `ABM_GCP_PROJECT_ID` + `ABM_GOOGLE_CREDENTIALS_FILE` | Gemini 3.8, stesso modello e stesso listino |
| 3 | `flash31` con la sua catena (Cloudflare per primo) | `ABM_CF_ACCOUNT_ID` + `ABM_CF_API_TOKEN` | Gemini 3.1, stessa voce ma timbro diverso |

Un gradino senza credenziali si salta. `ABM_GEMINI_BACKEND_FLASH38=vertex` scambia i primi due.

- **Scatto immediato** (`ak_backend_down`, `vx_backend_down`): credito o tetto di spesa esauriti e chiave rifiutata sull'API key (401/403/404), credenziali Vertex mancanti, quota giornaliera, 429 con attesa oltre `ABM_GEMINI_RETRY_MAX_WAIT_SEC`.
- **Scatto a soglia** (`ak_consecutive_failures`, `vx_consecutive_failures`, `ABM_CF_TRIP_FAILURES`): 5xx, timeout, 429 che persiste dopo la pausa, 403/404 di Vertex. Una risposta vuota non conta: è un difetto del chunk, va al ripiego di chunk.
- **Sostituzione di modello**: caduti i gradini 1 e 2, `synthesize()` passa ogni chunk a `flash31` (`active_substitute`), per i job in corso e per i nuovi, finché il 3.8 non si riprende. Il risultato porta `model_key=flash31` e `fallback_model=flash31`: costo e consumo sono quelli di `flash31`. Il modello resta in vendita **allo stesso prezzo**. L'inserto gratuito (`free_intro.py`) letto dal sostituto non entra in cache.
- **Stato persistito** in `_tts_backend_state.json`: il trip resta il primo (causa, ora, job), `also_down` elenca gli altri canali caduti, `substitute` il modello sostituto. Un riavvio riparte da lì. Una email per ogni canale caduto.
- **Rientro**: la sonda misura l'API key; con il sostituto attivo prova anche Vertex e resta al primo intervallo (`ABM_CF_PROBE_FIRST_SEC`, 15 min) senza raddoppiare. Se risponde solo Vertex il 3.8 torna lì (esito `partial`, email dedicata) e la sonda continua sull'API key.
- **Caduto anche il sostituto**: job fermo con rimborso e modello nascosto (§7.5.3).

`also_down` vale per tutti i modelli. Per `flash31` corregge un difetto precedente: caduto da Cloudflare su OpenRouter, un guasto anche lì lo faceva girare all'infinito sullo stesso backend; ora passa a Vertex, o ferma il job se Vertex non è configurato.

### 7.10 Backend Cloudflare — costo reale (`gemini_tts.py`)

Il prezzo all'utente è una tariffa fissa €/ora (§7.3) e non dipende dal backend: questi parametri servono alla **contabilità** (costo reale per backend in `actual_cost_breakdown`, ledger del credito, riserva di budget nel caso peggiore fra i backend abilitati).

| Variabile | Default | Descrizione |
|-----------|---------|-------------|
| `ABM_GEMINI_31FLASH_CF_INPUT_USD_PER_MTOK` | `0.75` | Tariffa Cloudflare di listino (USD/1M token input) per `flash31`. Applicabile solo ai modelli con `id_cloudflare` popolato in `GEMINI_MODELS` — oggi solo `flash31`: `flash38` ha `id_cloudflare=None` perché Cloudflare non accetta lo stile (`speechMetadata`) per il 3.8 (verifica 08/10/2026). File: `gemini_tts.py` (`GEMINI_MODELS["flash31"]["cf_input_usd_per_mtok"]`). |
| `ABM_GEMINI_31FLASH_CF_OUTPUT_USD_PER_MTOK` | `12.00` | Tariffa Cloudflare di listino (USD/1M token output) per `flash31`. |
| `ABM_CF_CREDIT_TOPUP_FEE` | `0.05` | Commissione di ricarica del credito AI Gateway, come frazione (`0.05` = 5%) — **non** è il credito: si ricava dalla ricevuta come `(importo pagato − credito accreditato) / credito accreditato`. Il credito si paga comprandolo, non spendendolo: il costo reale per ABM è la tariffa nuda maggiorata di questa commissione (`_cf_effective(rate) = rate * (1 + fee)`). Nessuna IVA su Cloudflare (§7.2.1). File: `gemini_tts.py:_cf_topup_fee`. |

`ABM_GEMINI_CF_SAVING_TO_CUSTOMER_PCT` rimossa il 12/10/2026: il risparmio Cloudflare resta interamente nel margine, il listino non ne dipende.

### 7.10.1 Backend OpenRouter — costo reale (`gemini_tts.py`)

Stessa logica di Cloudflare: listino del rivenditore (= listino Google, verificato per chiamata via `GET /generation` il 12/10/2026: `total_cost` = token × tariffa, nessun ricarico) maggiorato della commissione di ricarica, senza IVA.

| Variabile | Default | Descrizione |
|-----------|---------|-------------|
| `ABM_GEMINI_31FLASH_OR_INPUT_USD_PER_MTOK` | `1.00` | Tariffa OpenRouter input `flash31` (solo Vertex us-central1 dietro OpenRouter: listino Google pieno, il 67% più di Cloudflare — per questo `flash31` usa OpenRouter solo come ripiego). |
| `ABM_GEMINI_31FLASH_OR_OUTPUT_USD_PER_MTOK` | `20.00` | Tariffa OpenRouter output `flash31`. |
| `ABM_OR_CREDIT_TOPUP_FEE` | `0.055` | Commissione sull'acquisto del credito OpenRouter (5,5% via Stripe, minimo 0,80 $; 5% in crypto), come frazione. `_or_effective(rate) = rate * (1 + fee)`. I crediti non usati scadono dopo un anno. File: `gemini_tts.py:_or_topup_fee`. |
| `ABM_OR_CREDIT_VAT_PERCENT` | `5.0` (ricevuta del 16/10/2026) | Tassa (IVA/sales tax, Stripe Tax) sulla ricarica OpenRouter, **in percentuale** di credito + commissione. Nulla fino al 15/10/2026; dal 16/10/2026 addebitata: si ricava dalla ricevuta come `tassa / (credito + service fee) × 100` (100 $ + 5,50 $ → 5,28 $ = `5.0`). Applicata da `_vat_factor("openrouter")` sopra la fee: costo = listino × (1 + fee) × (1 + tassa/100) (110,78 $ per 100 $ di credito). Finisce in `vat_eur_actual` dell'audit, come l'IVA Google; mai nel prezzo utente. Le env `ABM_GEMINI_*_OR_*_USD_PER_MTOK` restano il listino **nudo**: non includervi né la fee né la tassa. File: `gemini_tts.py:or_vat_percent`. |

| `ABM_OR_CREDIT_CHECK_SEC` | `900` | Cadenza (secondi) con cui il sorvegliante della sonda (`_cf_probe_supervisor`) legge il saldo OpenRouter da `GET /api/v1/credits` (`total_credits - total_usage`, timeout 15 s, nessun retry). `0` = sentinella spenta. Letto solo se almeno un modello può girare su OpenRouter (primario o ripiego pronto); mai dal percorso di sintesi. Cadenza in memoria: dopo un riavvio la prima lettura cade al primo giro (≤ `ABM_CF_PROBE_TICK_SEC`). v3.180.0. File: `gemini_tts.py:_or_credit_check_sec` (670). |
| `ABM_OR_CREDIT_ALERT_USD` | `5.0` | Soglia della **sentinella della ricarica automatica** OpenRouter, in USD. OpenRouter ricarica da solo sotto la sua soglia (pannello, sotto i 10 al 05/11/2026): questa va tenuta **più bassa**, così l'email («Saldo OpenRouter … ricarica automatica non avvenuta?») parte solo se la ricarica non è avvenuta (carta rifiutata, 3DS). Una email per discesa, attività `TTS_OR_CREDIT_LOW`; si riarma da sola quando il saldo torna sopra soglia. Stato persistito in `<data_dir>/openrouter_credit.json` (`alerted`, `left_usd`, `checked_at`; documento singolo, nessuna retention), così un deploy non rimanda l'email. Floor 0. v3.180.0. File: `gemini_tts.py:_or_credit_alert_usd` (675), `check_openrouter_credit` (679). |

Il credito OpenRouter **non** passa dal ledger locale di §7.8 (che è denominato in credito Cloudflare): il saldo è leggibile da `GET /api/v1/credits` (aggiornamento in ritardo di qualche minuto) e dalla console, e la sentinella qui sopra lo legge da sola. Un 402 fa scattare il breaker (`or_backend_down`) e il modello cade sul ripiego (Vertex per `flash31`); dalla v3.180.0 il dettaglio del trip (log `TRIP`, `_tts_backend_state.json`, email di switch) porta anche il messaggio di OpenRouter (`HTTP 402 code None: OpenRouter rifiuta per credito (HTTP 402): <messaggio>`): il 402 del 05/11/2026 22:40 (job `cy-r2WcM3ioYtewXxkyAiw`) era arrivato con ~16,70 $ di saldo e la ricarica automatica accesa, rientrato alla prima sonda senza ricarica, e la causa non era ricostruibile. La sonda di rientro è la stessa di Cloudflare (`probe_cloudflare`, nome storico), sul backend primario configurato per il modello. `worst_case_rates` (riserva di budget) include OpenRouter quando è primario o ripiego pronto.

### 7.11 Interruttori per modello PREMIUM (`voice_utils.py`)

Ogni modello PREMIUM ha un proprio interruttore `ABM_<MODELLO>_ENABLE`. **Default abilitato per la maggior parte dei modelli**: la variabile serve solo a spegnere, e va valorizzata esplicitamente a `0` / `false` / `no` / `off` (case-insensitive, spazi ignorati) per nasconderlo. **Eccezione: `flash38`** — è in `_MODEL_DEFAULT_OFF` e ha semantica **invertita**: di default è spento, serve un valore esplicitamente vero (`1`/`true`/`yes`/`on`) per farlo comparire. Motivo: `flash38` è rilasciato spento finché l'utente non ha collaudato la qualità (vedi checklist di prod, §3 del piano).

| Variabile | Default | Modello | Descrizione |
|-----------|---------|---------|-------------|
| `ABM_FLASH31_ENABLE` | *(abilitato)* | `flash31` (Gemini 3.1 Flash TTS) | A `false` il modello sparisce dal catalogo `/api/voices` e dal selettore PREMIUM, e gli ingressi HTTP che lo nominano rispondono `400 {"error_code": "voice_model_disabled"}`. File: `voice_utils.py:premium_model_enabled`, `gemini_tts.py:enabled_model_keys`. |
| `ABM_FLASH38_ENABLE` | *(disabilitato — semantica invertita)* | `flash38` (Gemini 3.8, "PREMIUM+") | Deve valere `1`/`true`/`yes`/`on` perché il modello compaia. Senza questa env (o con un valore diverso da quelli veri) il modello resta nascosto anche se `ABM_GEMINI_API_KEY` e `ABM_GEMINI_BACKEND_FLASH38=apikey` sono già configurate — permette di predisporre l'infrastruttura in produzione senza esporla agli utenti. File: `voice_utils.py:_MODEL_DEFAULT_OFF`, `premium_model_enabled` (75-86). |
| `ABM_S3PRO_ENABLE` | *(disabilitato — semantica invertita)* | `s3pro` (Fish Audio S3 Pro, «ABM TTS (studio)») | Come `flash38`: serve un valore vero perche' le voci `fish:s3pro:` compaiano e gli ingressi HTTP le accettino. Spento in produzione finche' OpenRouter non offre il modello con piu' affidabilita' (dal 15/12/2026 solo `:free`); acceso nelle istanze di collaudo e del catalogo. File: `voice_utils.py:_MODEL_DEFAULT_OFF`, `fish_tts.py:model_enabled`. Vedi §8c. |
| `ABM_SIMBA35_ENABLE` | *(abilitato)* | `simba-3.5` (Speechify) | A `false` `speechify_tts.get_voices()` restituisce `{}`. Non tocca `ABM_SPEECHIFY_API_KEY` né la contabilità. Il motore resta comunque spento finche' `ABM_SIMBA35_RATE_EUR_PER_MCHAR` vale 0 (§8.1). |

`ABM_FLASH25_ENABLE` rimossa con `flash25` (27/09/2026): non più letta da nessun modulo. `ABM_SIMBA32_ENABLE` non piu' letta dal 01/12/2026 (modello sostituito da `simba-3.5`).

Il nome della variabile si ricava dal `model_key` togliendo i caratteri non alfanumerici e maiuscolando: `simba-3.5` → `ABM_SIMBA35_ENABLE` (`voice_utils.premium_model_env_name`).

**Perimetro del gate** — copre esattamente due superfici:

1. **Catalogo voci**: `gemini_tts.get_voices()` salta i modelli spenti, `speechify_tts.get_voices()` ritorna vuoto. Il frontend deriva il selettore modelli dal catalogo (`updModelsPremium`, `static/js/app/*.js`), quindi non serve alcuna modifica lato UI per nascondere un modello.
2. **Ingressi HTTP** (`_premium_model_gate`, `audiobook_app.py`): `/api/preview_audio`, `/api/gemini_estimate`, `/api/combined_estimate`, `/api/paypal_create_order_gemini`, `/api/optimize`, `/api/generate` → `400 voice_model_disabled`. Sull'ordine PayPal il gate sta **prima** della creazione dell'ordine: non si incassa per un modello che `/api/generate` rifiuterebbe.

**Fuori dal gate, di proposito**: sintesi (`synthesize`), `parse_voice_id`, pricing/audit, recovery dei job batch. Un job già registrato o già pagato prosegue e viene consegnato anche se il modello viene spento nel frattempo — spegnere un modello non deve trasformare lavori in corso in rimborsi. Per fermare *tutto* il PREMIUM in modo immediato resta il kill-switch admin (`/admin/api/gemini_kill_switch`, §7.6), che agisce su `is_available()`.

**Applicazione**: le env sono lette a ogni chiamata, ma in produzione vivono nell'unit systemd → il cambio richiede `systemctl restart`. Dopo il restart la cache voci si ricostruisce da sola.

---

---

### 7.12 Trasporto batch sull'API Gemini (`gemini_batch.py`, solo catalogo gratuito)

Dal 05/11/2026. I chunk del libro vanno alla Batch API Gemini prima del giro sincrono: un JSONL caricato per lotto, risposte in un JSONL scaricato, stessa richiesta (`gemini_tts.speech_request_json`), stesso client API key, stessa estrazione e stessi controlli dell'audio del sincrono. I chunk non consegnati (rifiuto `OTHER`, audio muto, lotto fallito o scaduto) li rifa' il giro sincrono con la catena di ripiego di sempre. I batch in volo si persistono nel job e nel descrittore (`gemini_batches`): il recovery li riprende. **Mai in produzione**: `env_utils.batch_transport` ignora l'env con `ABM_BASE_URL` https pubblico (la coda puo' durare ore).

| Variabile / costante | Default | Descrizione | File | Riga |
|---|---|---|---|---|
| `ABM_GEMINI_TRANSPORT` | `run` | `batch` accende il trasporto batch (serve anche `ABM_GEMINI_API_KEY`). Acceso solo in `scripts/run_catalog_local.ps1`. | `gemini_batch.py` | 37 |
| `ABM_GEMINI_BATCH_CHUNKS` | `50` | Chunk per batch (floor 1). ~1,6 MB di risposta per chunk da 380 caratteri: il file del lotto si scarica in memoria. | `gemini_batch.py` | 49 |
| `ABM_GEMINI_BATCH_IN_FLIGHT` | `4` | Batch in volo insieme (floor 1). Un 429 alla creazione (token in coda) con altri batch in volo rimanda il lotto al giro dopo; senza batch in volo il resto del libro va in sincrono. | `gemini_batch.py` | 55 |
| `ABM_GEMINI_BATCH_POLL_S` | `30` | Secondi fra due letture dello stato (floor 5); l'annullamento si controlla ogni 5 s. | `gemini_batch.py` | 60 |
| `ABM_GEMINI_BATCH_TIMEOUT_S` | `165600` (46 h) | Tetto all'attesa: oltre, i batch in volo si cancellano e il resto va in sincrono. Google fa scadere un batch dopo 48 h. | `gemini_batch.py` | 65 |
| `BATCH_BACKEND` | `"apikey-batch"` | Backend dei chunk consegnati dal batch (`gemini_actual.backends`, audit). | `gemini_tts.py` | 1448 |
| `_BATCH_PRICE_FACTOR` | `0.5` | Tariffa batch = meta' del listino API key (`_net_rates`), IVA come l'API key. | `gemini_tts.py` | 1449 |

### 7.13 Inserto iniziale del catalogo gratuito (`catalog_intro.py`)

Dal 05/11/2026 (v3.174.0). Con la cartella impostata, l'M4B a file unico di un libro PCM (Gemini, VoxCPM) comincia con l'inserto letto da Gemini 3.8 ("prodotto con i servizi premium di audiobook maker punto com..."), capitolo a se' ("Introduzione" nella lingua del libro). Variante scelta per lingua, accento (Gemini: `gemini_accent` del job; VoxCPM: regione della voce, es-AR/MX/... -> `419`) e sesso della voce del libro; loudness portata a quella misurata sui primi 180 s del libro, sample rate a quello del libro. Il ramo multi-file (ZIP) non lo mette. **Mai in produzione**: con `ABM_BASE_URL` https pubblico la cartella si ignora.

| Variabile / costante | Default | Descrizione | File | Riga |
|---|---|---|---|---|
| `ABM_CATALOG_INTRO_DIR` | *(vuoto, spento)* | Cartella con `manifest.json` e i PCM s16le 24 kHz mono degli inserti (`abm-free-catalog/intro/`, prodotti da `tools/make_intros.py`; il manifest porta file, sha256, voce, durata e LUFS). Un PCM con sha256 diverso dal manifest non si usa. Impostata solo in `scripts/run_catalog_local.ps1`. | `catalog_intro.py` | 42 |
| `_MISURA_S` | `180` | Secondi di audio del libro su cui si misura la loudness (EBU R128 integrata, `ffmpeg_tools.loudness_lufs`). | `catalog_intro.py` | 34 |
| `_GAIN_MAX_DB` | `12.0` | Correzione massima del volume dell'inserto, in dB. | `catalog_intro.py` | 37 |

### 7.14 Catalogo audiolibri gratuiti (`free_catalog.py`, `catalog_stats.py`)

Dal 05/11/2026 (v3.175.0). In produzione il catalogo sta nel bucket R2 **privato** `ABM_FREE_CATALOG_BUCKET`, letto con le credenziali `ABM_S3_*` di `storage_backend` (il token deve coprire anche quel bucket): `catalog/<lang>.json` letto dal server, file (M4B, anteprime, copertine) con URL relativi `/free-audiobooks/files/<chiave>` serviti con 302 a un URL firmato (decisione utente 05/11/2026, v3.176.0: il dominio dei file su Cloudflare avrebbe richiesto di spostare il DNS del sito). Senza bucket ne' `ABM_FREE_CATALOG_SOURCE` il catalogo e' spento (404). Attribuzione: `utm_source=catalog` sulle CTA delle schede, contatori `web_visit_from_catalog` e `payment_from_catalog` di `metrics_store`, `acquisition_source` negli audit premium.

| Variabile / costante | Default | Descrizione | File | Riga |
|---|---|---|---|---|
| `ABM_FREE_CATALOG_BUCKET` | *(vuoto, spento)* | Bucket R2 privato del catalogo (`catalogo-abm`). Vale solo con R2 attivo (`storage_backend.is_enabled`). | `free_catalog.py` | 81 |
| `ABM_FREE_CATALOG_SOURCE` | *(vuoto)* | Solo sviluppo, vince sul bucket: sorgente di `catalog/<lang>.json`, URL http(s) o percorso locale con il segnaposto `{lang}`. Lingua senza file = nessun libro; file illeggibile o non valido = resta l'ultimo letto (vale anche per il bucket). | `free_catalog.py` | 86 |
| `ABM_FREE_CATALOG_TTL_SEC` | `600` | Durata della cache di un catalogo per lingua, in secondi. | `free_catalog.py` | 269 |
| `MISS_RELOAD_SEC` | `30` | Eta' oltre la quale la copia in memoria si rilegge subito quando una scheda chiesta non c'e': un libro appena pubblicato si apre senza aspettare il TTL. I 404 delle pagine del catalogo escono `no-store`. | `free_catalog.py` | 69 |
| `ABM_FREE_CATALOG_FILES_DIR` | *(vuoto)* | Solo sviluppo: cartella servita su `/free-audiobooks/files/` al posto del bucket. | `free_catalog.py` | 317 |
| `FILE_REDIRECT_MAX_AGE` | `3600` | `Cache-Control` del 302 di un file verso R2, sotto la durata dell'URL firmato (`ABM_S3_PRESIGN_TTL_SEC`, 6 h). Si firmano solo le chiavi `m4b/`, `preview/`, `covers/` scritte da catalog_cli (`_FILE_KEY_RE`). | `free_catalog.py` | 58 |
| `APP_INDEX_MAX_AGE` | `600` | `Cache-Control` (`public, max-age`) di `GET /api/free-catalog/books`, l'elenco leggero per la ricerca dell'app (v3.242.0). L'elenco si ricostruisce dalla stessa cache per lingua (`ABM_FREE_CATALOG_TTL_SEC`): un libro pubblicato sul bucket arriva all'app al massimo dopo TTL + questa durata (l'app tiene l'elenco 10 minuti e lo rilegge col pull-to-refresh). | `free_catalog.py` | 66 |
| `NEW_DAYS` | `3` | Giorni in cui un libro pubblicato resta nello scaffale "Nuovi audiolibri aggiunti al catalogo!" in cima all'indice (da `published_at`; senza libri nuovi lo scaffale non c'e'). | `free_catalog.py` | 58 |
| `SCHEMA_VERSION` | `1` | Versione dello schema del catalogo accettata (contratto con il repo `abm-free-catalog`, copia in `test/fixtures/free_catalog/`). | `free_catalog.py` | 44 |
| `LANGS` | `it en de pt nl es` | Lingue del catalogo (pt e nl non sono lingue del sito). | `free_catalog.py` | 46 |
| `SHARE_PREFIX` | `"fc-"` | Prefisso dei token di condivisione permanenti `/s/fc-<book_id>`. | `free_catalog.py` | 52 |
| `DEFAULT_DAYS` | `30` | Periodo di default di `/admin/audit-catalog`. | `catalog_stats.py` | 21 |
| `MAX_DAYS` | `400` | Periodo massimo di una richiesta di statistiche. | `catalog_stats.py` | 22 |

## 8. Speechify TTS (Simba 3.5, voci PREMIUM multilingue) (`speechify_tts.py`)

Engine TTS PREMIUM a listino per carattere. Dal 01/12/2026 modello fisso `simba-3.5` (`MODEL_ID`, `speechify_tts.py:73`; il 3.2 solo inglese non e' piu' offerto), 48 lingue supportate dall'API (`SUPPORTED_LANGS`). Nessun nome provider esposto nella UI utente. Audio nativo PCM 48000 Hz mono 16-bit. Pagamento come gli altri motori a caratteri (`tts_engines.MULTILINGUAL_CHAR_PRICED`): stesso ramo combinato di `/api/optimize`, stessa "tasca" `job["payment"]`.

**Prezzo scollegato dal costo** (come VoxCPM): `prezzo = caratteri × ABM_SIMBA35_RATE_EUR_PER_MCHAR / 1e6`, **senza fattore lingua** (decisione 01/12/2026): un'ora di cinese (~4,9 car/s) costa all'utente ~1/4 di un'ora d'italiano (~18 car/s), come il costo Speechify, quindi il margine e' uguale in tutte le lingue. Formula comune `pricing_common.char_rate_price`.

**Catalogo voci**: file tracciato `speechify_voices.json` (radice repo), generato da `scripts/speechify_probe.py --catalog` con `speechify_tts.build_catalog`: per lingua al massimo `CATALOG_MAX_PER_GENDER = 6` voci per genere (ordine `_rank`: prima le voci con tag `timbre:` e `style:`, poi con uno dei due, poi `staff_pick_rank`, tag audiolibro, id; dal 01/12/2026 le voci descritte sono 244 su 347) e solo lingue con almeno `CATALOG_MIN_PER_GENDER = 2` voci per genere. Al 01/12/2026: 347 voci in 42 lingue (escluse hu 1F/2M; et e yue non documentate). Riletto a caldo se cambia l'mtime.

**Tratti delle voci** (dal 01/12/2026): campo facoltativo `traits` del record, fino a `CATALOG_MAX_TRAITS = 2` valori presi dai tag `style:` e poi `timbre:` (regex `_TRAIT_RE = ^[a-z][a-z-]{0,31}$`, record con tratti non validi scartato); `get_voices` li espone come lista. La combo voce Simba li mostra accanto al nome (`_speechifyTraitsLabel` in `static/js/app/premium.js`) tradotti con le chiavi `trait_<valore>` di `i18n_data.js` (forma femminile, concordata con «voce») e `trait_<valore>_m` per le voci maschili (solo it/fr/es); chiave mancante → valore inglese. 36 valori distinti al 01/12/2026: un catalogo rigenerato con tratti nuovi fa fallire `test_tratti_simba_tradotti_in_tutte_le_lingue_e_mostrati` finche' non si aggiungono le chiavi.

### 8.1 Configurazione (env)

| Variabile | Descrizione | Default | Sorgente |
|-----------|-------------|---------|----------|
| `ABM_SIMBA35_RATE_EUR_PER_MCHAR` | Listino utente in EUR per milione di caratteri. **A `0` il motore non si offre** (`is_available()` → False): va impostata nell'unit systemd per accenderlo. Negativi → 0. | `0` | `speechify_tts.py` `rate_eur_per_mchar()` (216) |
| `ABM_SIMBA35_COST_USD_PER_MCHAR` | Costo provider USD per milione di caratteri (listino Speechify dal 22/11/2026: 15/12/10 $ Starter/Pro/Scale). Solo contabilita' (`cost_usd`), non tocca il prezzo. | `15` | `speechify_tts.py` `cost_usd_per_mchar()` (223) |
| `ABM_SIMBA35_ENABLE` | Interruttore del modello (default abilitato: serve `false`/`0`/`no`/`off` esplicito per spegnerlo). A `false` le voci spariscono dal catalogo e gli ingressi HTTP che le nominano rispondono `400 voice_model_disabled`. Vedi §7.11. `ABM_SIMBA32_ENABLE` non ha piu' effetto. | *(abilitato)* | `voice_utils.py` `premium_model_enabled()`, `speechify_tts.py` `model_enabled()` |
| `ABM_SPEECHIFY_API_KEY` | API key Speechify. Se vuota l'engine è disabilitato (`is_available()` → False: voci assenti dal catalogo, stime/pagamenti Premium rispondono 503). Solo variabile d'ambiente, mai esposta in UI o log. | *(vuoto)* | `speechify_tts.py` `api_key()` (212) |
| `ABM_SPEECHIFY_MAX_CONCURRENCY` | Concorrenza API **globale** (limite abbonamento): numero massimo di chiamate simultanee verso l'API Speechify su **tutti** i job del processo. Floor a 1. | `3` | `speechify_tts.py` `max_concurrency()` (235) |
| `ABM_SPEECHIFY_PER_JOB_CONCURRENCY` | Chiamate API simultanee per **singolo** job. Floor a 1. Se il gate globale è saturo, il job attende in modo trasparente ("in attesa") senza fallire. | `1` | `speechify_tts.py` `per_job_concurrency()` (240) |
| `ABM_SPEECHIFY_FREE_THRESHOLD_EUR` | Soglia gratuità: sotto questo prezzo la voce PREMIUM è offerta senza pagamento. | `0.50` | `speechify_tts.py` `free_threshold_eur()` (245) |
| `ABM_MAX_SPEECHIFY_TEXT_CHARS` | Cap caratteri testo per job con voce Speechify. Default = `ABM_MAX_GEMINI_TEXT_CHARS` (`800000`). Selezione via `_max_text_chars_for_voice(voice)` quando `voice` inizia per `speechify:`. | `800000` | `audiobook_app.py` `MAX_SPEECHIFY_TEXT_CHARS` (430) |
| `ABM_SPEECHIFY_CHUNK_CHARS` | Cap caratteri **testo** per chunk TTS nelle lingue senza tetto proprio. Clampato a `[200, 1850]` (`SAFE_MAX_CHUNK_CHARS`): l'`input` SSML (testo + tag `build_ssml`) resta sotto il limite hard `2000` caratteri parlati dell'endpoint. Valori non validi → default. Non scavalca i tetti per lingua. | `1800` | `speechify_tts.py` `chunk_max_chars()` (260) |
| `ABM_SPEECHIFY_CHUNK_CHARS_<LANG>` | Cap per lingua (codice ABM maiuscolo: `ZH`, `JA`, `KO`, `IT`…), precedenza su tutto. Stesso clamp. Tetti di codice `_CHUNK_CHARS_BY_LANG`: `zh` 500, `ja` 650, `ko` 700 (prova 01/12/2026: un chunk cinese da 1900 caratteri = 6 min di audio e 31 s di risposta). La lingua e' quella della **voce** (catalogo), in mancanza quella del libro. | *(tabella)* | `speechify_tts.py` `chunk_max_chars()` (260) |

Rimosse il 01/12/2026: `ABM_SPEECHIFY_COST_USD_PER_MCHAR`, `ABM_SPEECHIFY_MARGIN_PERCENT` (prezzo = costo + margine + fee PayPal del 3.2).
| `ABM_SPEECHIFY_USE_STREAM` | Sceglie l'endpoint API: `false` = non-streaming `/v1/audio/speech` (JSON con `audio_data` base64); `true` = streaming `/v1/audio/stream` (corpo audio grezzo). Booleano: `1/true/yes/on`. In streaming `billable_characters_count` non è disponibile → fallback a `len(text)` per il reconcile (il costo è comunque riservato sui caratteri di input). | `false` | `speechify_tts.py` `use_stream_api()` |

**Tasso USD→EUR condiviso con Gemini** (`ABM_GEMINI_USD_EUR_RATE`, `0.86`, alias `speechify_tts.usd_eur_rate`): serve solo alla contabilita' dei costi. Vedi §7.2.

### 8.2 Note operative

- Voice ID formato: `speechify:simba-3.5:<voiceId>` (es. `speechify:simba-3.5:harper_32`, `speechify:simba-3.5:benedetta-agent`). Valido solo se l'id e' nel catalogo (`parse_voice_id`). Nome mostrato = `name` del catalogo (`display_name`).
- Ogni voce Simba 3.5 legge tutte le lingue ma con l'accento della propria: l'UI propone le voci della lingua del libro.
- Misure della prova 01/12/2026 (`billable_characters_count` = codepoint): car/s en 17,6, it 18,2, fr 21,2, de 17,9, ru 14,5, ar 10,8, hi 13,7, zh 4,86, ja 6,7, ko 7,1; a 15 $/Mchar ~0,97 $/ora di audio latino, 0,26 $/ora cinese.
- 13 emozioni (`EMOTIONS`): accettate dall'API ma senza effetto udibile sul 3.5 (prova 01/12/2026). La combo e' stata tolta dall'UI; il backend accetta ancora `speechify_emotion` dai client vecchi.
- Frontend: `audio_cascade.modelliPer` offre `simba-3.5` in ogni lingua per cui `/api/voices` porta voci `speechify:simba-3.5:`; l'accento (riga visibile solo con piu' locali, es. en-US/en-GB) si ricava dai locali delle voci con `_fillPremiumAccents` di `static/js/app/premium.js`, lo stesso popolatore di VoxCPM. Etichetta `lbl_model_simba` = «Simba 3.5»; nello storico account `simba-3.2` resta «Simba 3.2» (`model_simba`), `simba-3.5` usa `model_simba35`.
- Chunk max: default `CHUNK_MAX_CHARS = 1800` (`speechify_tts.py`), tetti CJK e override in §8.1.
- Endpoint API selezionabile via `ABM_SPEECHIFY_USE_STREAM` (default `false` = `/v1/audio/speech`; `true` = `/v1/audio/stream`). In streaming il corpo della risposta è audio WAV grezzo (`audio_format=wav`) e il download viene consumato dentro lo slot del gate per rispettare l'invariante di concorrenza.
- **Invariante concorrenza:** chiamate simultanee verso l'API ≤ `ABM_SPEECHIFY_MAX_CONCURRENCY` su tutti i job del processo; ogni job usa al più `ABM_SPEECHIFY_PER_JOB_CONCURRENCY` slot del gate globale.
- **Retry per chunk** (`speechify_tts.synthesize`, `max_attempts=3`, backoff `2^n` s con cap 30 s, `Retry-After` onorato): un solo livello di retry, dentro `synthesize`, per errori di rete (`Read timed out`, `ConnectionError`, `requests.RequestException`) e 429/5xx. Il wrapper `premium_chunk.generate_chunk_pcm_speechify` (F1d, prima in `tts_split`) fa un solo giro (`max_retries=1`; prima del 2026-10-09 ne faceva 3, cioe' fino a 9 chiamate HTTP per chunk). Un 4xx fatale (`SpeechifyFatalError`, es. SSML invalido) **non** viene ritentato. Solo dopo il fallimento dei 3 tentativi il chunk diventa 1 s di silenzio (a 48 kHz). Timeout HTTP per chiamata: `120` s.
- **Pre-sintesi** (`generation_engine._direct_presynth`, comune ai motori a chunk diretto Speechify e Pocket dal 12/11/2026): tutti i chunk vengono sintetizzati in un pool da `min(PER_JOB, MAX)` worker prima dell'assemblaggio; `progress_current`/`progress_message` ("Synthesizing audio: chunk n/N") avanzano a ogni chunk completato e il contatore resta monotono durante l'assemblaggio. Wrapper di chunk comune `premium_chunk.generate_chunk_pcm_direct`, audit comune `_write_direct_audit`.
- Cancel di un job con voce Speechify → refund **integrale** (`retained_eur=0.0`), nessuna retention parziale né consegna audio parziale (a differenza di Gemini).

---

## 8b. Pocket TTS — modello «ABM TTS (batch)» (worker abm-pocket-worker su VPS) (`pocket_tts.py`, `pocket_catalog.py`)

Motore a chunk diretto come Speechify: una `POST /v1/synthesize` per chunk verso il worker `gfrangiamone/abm-pocket-worker` (VPS a canone fisso, `https://pocketts.audiobook-maker.com`), PCM 16-bit mono a 24 kHz. Voci `pocket:v1:<locale>/<Nome>` = le voci inventate del catalogo VoxCPM, caricate sul worker come stati `.safetensors` calcolati da un taglio di ~10 s del campione. Lingue del worker: it, en, es, fr, de, pt, nl (un modello per lingua, uno caricato alla volta). Per l'utente e' il modello «lento» a prezzo basso: niente gratuita', niente anteprima sul testo del libro, niente voci campionate, niente velocita'. Senza `ABM_POCKET_URL` + `ABM_POCKET_TOKEN` `_premium_model_gate` rifiuta la voce con `pocket_not_configured`.

**Coda per libro** (dal 13/11/2026): il worker serve un libro alla volta. `generation_engine._direct_presynth` apre un `pocket_tts.BookTicket` (id = job di ABM, `PUT /v1/books/<id>`), aspetta il turno interrogando `GET /v1/books/<id>` (pausa = un quarto dell'attesa stimata, fra 15 e 120 s, annullo controllato ogni 5 s), passa il biglietto a ogni chunk (`book`, `book_chars`, `priority` nel payload) e alla fine lo chiude (`DELETE`). Un chunk che torna 423 (libro scavalcato da uno a priorita' piu' alta) aspetta di nuovo il turno dentro lo stesso tentativo; un 404 sul controllo ridichiara il libro. Posizione e stime finiscono in `job["book_queue"]` (`state`, `position` da 1, `wait_s`, `eta_s`, `at`) e, in coda, `progress_message = "Queued for synthesis..."`. La stima di consegna per l'UI (`pocket_breakdown.delivery` in `combined_estimate`) viene da `GET /v1/eta`, timeout 5 s, `None` se il worker non risponde.

**Voci offerte** (`pocket_catalog.py`): le voci del catalogo VoxCPM nelle lingue di `ABM_POCKET_LANGUAGES` che hanno una clip dimostrativa Pocket in `demos.json` dentro `ABM_POCKET_DEMO_DIR` (clip prodotte da `tools/make_demos.py` del worker). Consegnare la cartella accende le voci; senza `demos.json` il modello non compare. Le clip si ascoltano da `/api/voice_demo` come quelle VoxCPM.

**Dal 02/12/2026** il modello «ABM TTS (batch)» lo serve VoxCPM in batch (`ABM_BATCH_ENGINE=voxcpm`, default, vedi sezione VoxCPM): Pocket a pagamento esce da `/api/voices` (`is_offered()` falso) e `_premium_model_gate` rifiuta i libri nuovi (`accepts_new_jobs()`); i job gia' registrati finiscono su Pocket. Con `ABM_BATCH_ENGINE=pocket` torna tutto com'era.

**Due usi**, decisi dalla tariffa:
- `ABM_POCKET_RATE_EUR_PER_MCHAR` > 0 (produzione): a pagamento per tutti, mai gratuito (`free_quota.never_free`: la quota gratuita non si legge ne' si consuma), prezzo = max(tariffa x caratteri, `ABM_POCKET_MIN_PRICE_EUR`); in `/api/voices` (`_pocket.available`) e nel selettore MODELLO.
- `ABM_POCKET_RATE_EUR_PER_MCHAR=0` (istanze locali del catalogo, `scripts/run_catalog_local.ps1`): prezzo zero, soglia `FREE_THRESHOLD_EUR = 0.01`, il modello non si mostra agli utenti; va con `ABM_POCKET_PRIORITY=0` per passare dietro ai libri di produzione.

| Variabile | Descrizione | Default | File |
|---|---|---|---|
| `ABM_POCKET_URL` | Indirizzo del worker (senza `/` finale). Con il token accende il motore. | — | `pocket_tts.py` `base_url()` |
| `ABM_POCKET_TOKEN` | Token Bearer del worker (`POCKET_API_TOKEN` in `/etc/abm-pocket-worker.env` sul VPS). | — | `pocket_tts.py` `api_token()` |
| `ABM_POCKET_MAX_CONCURRENCY` | Chunk in volo verso il worker su tutto il processo (gate `SlotGate`). Il worker regge fino a 128 attese contemporanee. | `32` | `pocket_tts.py` `max_concurrency()` |
| `ABM_POCKET_PER_JOB_CONCURRENCY` | Chunk in volo per singolo job: il worker ha un processo per vCPU (16 sul VPS). | `16` | `pocket_tts.py` `per_job_concurrency()` |
| `ABM_POCKET_ATTEMPTS` | Tentativi per gli errori del chunk sul worker: 429, 5xx del worker (502 chunk fallito, 504 chunk non pronto, corpo JSON con `detail`), risposta senza audio. Backoff 5-10-20-40-60 s. Un 4xx (voce assente sul worker) non si ritenta. Il worker irraggiungibile non consuma tentativi (`ABM_POCKET_OUTAGE_WAIT_S`). | `5` | `pocket_tts.py` `attempts()` |
| `ABM_POCKET_OUTAGE_WAIT_S` | Attesa massima per chunk del worker irraggiungibile (minimo 60 s): errore di rete, 503 (riavvio), 502/504 del proxy Caddy senza corpo JSON. Il chunk ritenta con backoff 5-60 s senza consumare tentativi e controlla l'annullo del job a ogni giro; oltre, `PocketWorkerDown` (sottoclasse di `PocketUnavailable`): job fallito e rimborsato, mai chunk muti. Prima del 18/11/2026 la rete stava nei 5 tentativi (~3 min): un ConnectTimeout piu' lungo lascio' muti 15 chunk di Michael Kohlhaas del catalogo. | `1800` | `pocket_tts.py` `outage_wait_s()` |
| `ABM_POCKET_CHUNK_CHARS` | Cap caratteri per chunk, clampato a `[80, 1000]` (1000 = `POCKET_MAX_CHUNK_CHARS` del worker). | `280` | `pocket_tts.py` `chunk_max_chars()` |
| `ABM_POCKET_RATE_EUR_PER_MCHAR` | Tariffa all'utente in EUR per milione di caratteri, uguale in ogni lingua. `0` = modo catalogo (gratis, modello nascosto). | `11` | `pocket_tts.py` `rate_eur_per_mchar()` |
| `ABM_POCKET_MIN_PRICE_EUR` | Prezzo minimo per libro sul motore a pagamento. | `0.50` | `pocket_tts.py` `min_price_eur()` |
| `ABM_POCKET_PRIORITY` | Priorita' dei libri di questa istanza nella coda del worker (fra -100 e 100): passa avanti la piu' alta. Produzione `10`, catalogo `0`. | `10` | `pocket_tts.py` `priority()` |
| `ABM_POCKET_MAX_QUEUE_WAIT_S` | Attesa massima del turno in coda (minimo 60 s); oltre, `PocketQueueTimeout`: job fallito e rimborsato come a motore spento. | `172800` (48 h) | `pocket_tts.py` `max_queue_wait_s()` |
| `ABM_POCKET_DEMO_DIR` | Cartella delle clip dimostrative Pocket con `demos.json` (`<lingua>-<PAESE>/<Nome>-<clip>.wav`). | `<repo>/pocket_demo` (gitignorata) | `pocket_catalog.py` `demo_dir()` |
| `ABM_POCKET_LANGUAGES` | Lingue offerte, codici a due lettere separati da virgola, dentro quelle del worker. Vuota = tutte. | — (it,en,es,fr,de,pt,nl) | `pocket_catalog.py` `languages()` |

- Timeout HTTP per chiamata `960` s di lettura (`_HTTP_TIMEOUT_S`): il worker tiene il chunk in coda fino a `POCKET_SYNC_TIMEOUT_S` (900). Connessione `30` s (`_CONNECT_TIMEOUT_S`, dal 18/11/2026; prima valevano 960 anche per la connessione).
- Velocita' ed emozione non si applicano: Pocket legge al ritmo della voce.
- Timeout delle chiamate di coda (`PUT/GET/DELETE /v1/books`) `30` s, della stima `/v1/eta` `5` s.
- `cost_usd` sempre 0 (canone fisso del VPS); l'audit (`provider: "pocket"`) registra caratteri e secondi di audio. Sul cancel la trattenuta si calcola su `list_price_eur` dei caratteri gia' letti, senza minimo.
- Voucher: servizio `pocket` (`payment.VOUCHER_SERVICES`), etichetta «ABM TTS (batch)» nelle email e nella console voucher. Lo paga **ogni** voucher (`payment.VOUCHER_ALWAYS_SERVICES`, dal 13/11/2026): e' nei servizi predefiniti (`VOUCHER_DEFAULT_SERVICES`, quindi anche nei buoni degli abbonamenti), `normalize_voucher_services` lo aggiunge sempre, `voucher_covers` lo accetta anche dai voucher ristretti emessi prima e `voucher_services` lo mostra nella console e nelle email.
- Riuso dei chunk dopo un riavvio: `pocket` e' in `chunk_reuse.REUSABLE_ENGINES` (sample rate fisso) e la pre-sintesi salta i chunk riusati.

---

## 8c. Fish Audio S3 Pro — modello «ABM TTS (studio)» (`fish_tts.py`, dal 15/12/2026)

Motore a chunk diretto come Speechify e Pocket. Oggi passa da OpenRouter (`POST /api/v1/audio/speech`, chiave `ABM_OPENROUTER_API_KEY`, stesso adapter di Gemini: `gemini_transport.openrouter_call` con `extra`); l'unico slug instradabile e' `fish-audio/s3-pro:free` (quello a pagamento risponde 404), gratuito durante la promozione, **20 richieste al minuto e 1000 al giorno UTC per account**, senza garanzie di latenza ne' zero data retention. Secondo canale (dal 15/12/2026): l'API diretta di Fish Audio (`POST https://api.fish.audio/v1/tts`, header `model: s3-pro-free` = lo stesso S3 Pro a 0 $ "per prove e sviluppo" sotto un limite d'uso equo non dichiarato, 5 richieste contemporanee per account; chiave `ABM_FISH_API_KEY`), corpo in MessagePack col campione in byte (in JSON il base64 viene rifiutato: `Reference Audio is not valid`), `format: pcm`, `sample_rate: 44100`, velocita' in `prosody.speed` (solo sui modelli a credito: `s3-pro-free` dal 25/12/2026 risponde 400). Senza credito API `s3-pro` risponde 402 e i crediti del piano web non valgono per l'API. Canali attivi in `ABM_FISH_BACKEND` (elenco separato da virgole); ogni chunk va sul canale vivo meno carico (`_take_channel`); un canale a quota finita (`quota_daily`, fino alla mezzanotte UTC) o fuori uso (`backend_down`/`fatal`, per `ABM_FISH_CHANNEL_COOLDOWN_S`) passa il chunk a un altro subito, senza consumare tentativi; con un solo canale vivo si comporta come prima.

**Modello gratuito e, dietro, quello a credito** (dal 20/12/2026, configurazione di produzione: `ABM_FISH_BACKEND=fish`, `ABM_FISH_DIRECT_MODEL=s3-pro-free,s3-pro`). Ogni chunk va prima a `s3-pro-free`; se non risponde (timeout, rete, 5xx), rifiuta (limite d'uso, modello ritirato) o risponde senza audio, lo stesso chunk si rifa' subito su `s3-pro` senza consumare tentativi. Dopo un rifiuto, o dopo 3 guasti di fila, il gratuito resta in pausa per `ABM_FISH_FREE_PAUSE_S`; poi il primo chunk lo riprova. Dal 30/12/2026 il chunk passa a quello a credito anche se il gratuito legge **troppo piano**: l'audio si riceve man mano e, dopo 30 s di tolleranza (`_FREE_SLOW_GRACE_S`), sotto `ABM_FISH_FREE_MIN_SPEED` secondi di audio al secondo la chiamata si chiude e il gratuito resta in pausa per `ABM_FISH_FREE_SLOW_PAUSE_S`. Dal 31/12/2026 chi parte tardi non si confonde con chi legge piano: il passo si giudica dal primo audio (dopo `_PACE_LEAD_S`, 10 s) e **un solo chunk alla volta, la sonda**, aspetta il primo audio fino a `ABM_FISH_FREE_PROBE_S` mentre gli altri, dopo 30 s, vanno avanti a credito. Se la sonda legge a passo buono per un minuto (`_PACE_PROOF_S`, 60 s di lettura dal primo audio; un chunk che finisce prima vale solo se ha almeno 60 s di audio) la pausa finisce subito per tutti. Fino al 01/01/2027 bastavano 10 s, e lo scatto iniziale del gratuito (circa 25 s di audio, poi quasi fermo) sembrava un passo buono (log `legge bene, di nuovo per tutti: primo audio dopo N s, poi N s di audio al secondo`) e per `ABM_FISH_FREE_SLOW_PAUSE_S` gli altri aspettano il doppio di quel ritardo, mai oltre l'attesa della sonda. Finita una pausa, il gratuito lo riprova solo la sonda. Un chunk scaduto mentre un altro legge bene va a credito senza rimettere in pausa il gratuito. Cosi' si paga solo mentre il gratuito e' carico; quanto di un libro ha letto ciascun modello sta in `usage_by_model` dell'audit. Senza un modello a credito pronto dietro (catalogo, credito finito) si aspetta il gratuito fino in fondo. Non fanno passare a quello a pagamento: il 429 di troppe chiamate insieme (`x-fish-error-code: concurrency_exceeded`, limite dell'account comune ai due modelli: si aspetta), la chiave rifiutata (401), il campione rifiutato (400). Un audio di durata implausibile si rifa' una volta sul gratuito (e' lo stesso modello), poi su quello a credito. Se quello a credito e' senza credito (402) esce per `ABM_FISH_CHANNEL_COOLDOWN_S` e il chunk torna al gratuito.

**Ripiego d'emergenza su Drama 3** (dal 22/12/2026, spento finche' `drama3` non sta in `ABM_FISH_DIRECT_MODEL`; `fish_emergency.py`, `drama3_pod.py`): coi canali Fish fuori uso per tutti (credito, chiave, quota, limite che non si sblocca, oppure 3 blocchi di fila falliti per errori di trasporto, `FAILS_TO_DECLARE`) i blocchi dei libri li legge un pod RunPod acceso apposta, con la stessa voce, in pezzi da 700 byte. Il guasto dichiarato vale 30 minuti (`HOLD_S`), poi si riprovano i canali Fish; i blocchi gia' letti restano. Non fanno scattare il ripiego un campione o un testo rifiutato, un audio implausibile, un blocco isolato. Se fallisce anche Drama 3 il libro fallisce col rimborso. Mai per le anteprime e con `ABM_FISH_FREE_ONLY`; le voci campionate degli utenti solo con `ABM_FISH_EMERGENCY_CLONES`. **Licenza**: la III(c) di Drama 3 vieta il servizio TTS per terzi, senza eccezioni per l'emergenza; l'uso e' una scelta dell'utente a suo rischio. Il pod (`drama3_pod.py`): pronto in 4-5 minuti, spento un minuto dopo l'ultima lettura se nessun libro e' in lettura (`ABM_FISH_EMERGENCY_IDLE_S`; con un libro aperto 5 minuti, `IDLE_CLOSE_S`: dentro un libro le attese fra i tentativi arrivano a un minuto) o al tetto di spesa del giorno UTC, eliminazione ritentata finche' RunPod conferma, container che esce da solo dopo 15 minuti senza contatti (`LEASE_S`, copre un riavvio), `stopAt` a 20 minuti rinnovato ogni 5, pulizia all'avvio e ogni 10 minuti (solo i pod `abm-emergency-drama3-` di questo computer). Pod non creato: nuovo tentativo ogni 2 minuti per 20, poi pausa di un'ora; due pod di fila senza letture: pausa di 3 ore. Stato e spesa in `<data_dir>/drama3_emergency.json` (schede chiuse tenute 40 giorni), una riga per pod in `drama3_pod_audit_AAAA-MM.jsonl` (`ABM_COST_AUDIT_KEEP_MONTHS`), email all'admin ad accensione, spegnimento col costo e sospensione. L'audit del libro conta Drama 3 a 1,24 $ per milione di caratteri (GPU piena); avvio e attesa stanno solo nell'audit dei pod.

**Collaudo del ripiego** (dalla v3.241.0): `ABM_FISH_DIRECT_MODEL=drama3`, da solo, manda subito al pod ogni libro dello studio, di tutti gli utenti, senza provare Fish (`fish_tts.emergency_only()`), qualunque sia `ABM_FISH_BACKEND`. Le anteprime restano su Fish con la chiave vera, purche' `ABM_FISH_PREVIEW_MODEL` abbia i suoi modelli: assente, non c'e' anteprima. Le voci campionate dello studio si offrono solo con `ABM_FISH_EMERGENCY_CLONES`; se il pod non puo' leggere (configurazione, sospensione, tetto di spesa) spariscono tutte le voci dello studio. Il costo previsto in stime e margini e' 1,24 $ per milione. Finito il collaudo si torna alla catena intera.

**Ordine in produzione: prima il codice, poi la variabile.** Una versione precedente manderebbe `drama3` a Fish come nome di modello, e Fish lo leggerebbe con `s3-pro` fatturandolo.

**Fine del gratuito**: l'annuncio di Fish (02/12/2026) lo da' disponibile «through December 31, 2026», e l'API serve con `s3-pro`, **fatturando**, ogni nome di modello che non riconosce. Per questo dopo `ABM_FISH_FREE_UNTIL` il motore non manda piu' nomi `-free`: con la catena resta `s3-pro`, col solo gratuito il motore diventa indisponibile invece di spendere senza contarlo. Se Fish proroga, si sposta la data.

**Catalogo: S3 Pro a pagamento mai** (regola dell'utente, 20/12/2026): l'istanza del catalogo gira con `ABM_FISH_FREE_ONLY`. I nomi di modello a pagamento nelle altre variabili si ignorano e la chiamata li rifiuta; prima del primo chunk parte una prova da 5 byte, e si legge solo se entro 4 minuti compare a costo zero nel resoconto dell'account (`GET /v1/billing/usage`, di solito 25-55 s), poi il resoconto si rilegge ogni minuto (`fish_billing.py`: `PROOF_WAIT_S` 240, `CHECK_EVERY_S` 60, `GRACE_S` 180, `STALE_S` 600, `CLOSED_FOR_S` 3600). Prova fallita = canale chiuso per un'ora, e il libro passa a Drama 3 (lo fa la console). Serve almeno una chiave dell'account con lo scope `billing:read`; senza, vale il 31/12/2026 qualunque cosa dica `ABM_FISH_FREE_UNTIL`. Con `ABM_FISH_NO_GAPS` un chunk non letto ferma il libro invece di diventare silenzio.

**Avviso se il gratuito comincia a costare** (dal 01/01/2027, `fish_free_watch.py`, solo senza `ABM_FISH_FREE_ONLY`): un thread confronta ogni 5 minuti (`EVERY_S`) i byte letti da `s3-pro-free` con quelli che il resoconto dell'account riporta a costo zero; senza letture nuove non chiama nulla. Se per due giri di fila (`MISSES_TO_ALERT`) ne manca piu' di meta', o il modello compare con un costo, parte un'email URGENTE all'admin e l'attivita' `FISH_FREE_ALERT`, al massimo una al giorno. I libri proseguono. Serve una chiave con lo scope `billing:read`: senza, un'email dice che il controllo non e' attivo (al massimo ogni 30 giorni; si riprova a ogni avvio). Avvisi gia' mandati in `<data_dir>/fish_free_watch.json`.

**Costo effettivo**: Fish fattura i byte UTF-8 del solo testo (campione e trascrizione no; verificato il 20/12/2026 sul suo resoconto: 1.472 byte contati, 1.472 fatturati). `synthesize` ritorna `usage` = {modello: {calls, chars, bytes, cost_usd}} con tutte le chiamate servite, anche quelle con l'audio scartato; il job le somma in `fish_actual.by_model` e `fish_actual.cost_usd` (sopravvivono al riavvio con `cost_carry`), e l'audit scrive `google_cost_eur_actual` da li', piu' `backend`, `backends` e `usage_by_model` per la pagina `/admin/audit-tts`. La stima prima del libro (`google_cost_eur_est`) usa invece la tariffa a credito per tutto il testo: e' il costo massimo. Le anteprime non appartengono a un job e non entrano nell'audit; il totale esatto per modello e giorno UTC e' in `GET https://api.fish.audio/v1/billing/usage`.

PCM s16le mono a **44,1 kHz** (`SAMPLE_RATE`), da `Content-Type: audio/pcm;rate=44100`; un altro rate si ricampiona con `ffmpeg_tools.pcm_transcode`.

**Voci**: `fish:s3pro:<locale>/<Nome>` = le voci inventate del catalogo VoxCPM con `provenance.corpus == "gemini-voice-design"` (campione disegnato da Gemini 3.8 Flash TTS; 203 su 205 al 15/12/2026). A ogni chiamata il campione intero va in `input_references` come FLAC mono 44,1 kHz in base64 (~1,2 MB, in cache per voce, massimo 16) insieme alla sua trascrizione: la voce di default del modello cambia da una richiesta all'altra. Ascolto in UI = il campione Gemini (`/api/voice_sample` della voce VoxCPM gemella), niente clip; anteprima contestuale e voci campionate nelle note sotto la tabella. `provider.data_collection = "deny"` sempre.

**Testo**: chunk da `ABM_FISH_CHUNK_CHARS` (3000) caratteri a frasi intere; il servizio spezza da se' e condiziona ogni pezzo sul precedente (48.000 caratteri = 57 minuti stabili nel collaudo). Le quadre diventano tonde (`prepare_text`: il modello tace il testo fra quadre, lo prende per una direzione di regia). L'italiano non e' fra le lingue che il modello normalizza: numeri e romani li legge come scritti. Velocita' 0,5-2,0: nativa (`speed`) sui modelli a credito (`s3-pro` non sposta il tono: misurato il 26/12/2026 fra 0,70 e 1,30), sui gratuiti e su Drama 3 (il cui server ricampiona e sposterebbe il tono, dal 26/12/2026) con `ffmpeg_tools.pcm_apply_tempo` sul PCM ricevuto (`_native_speed`), dopo il controllo di durata. Controllo di durata: sotto `caratteri / 45` s (chunk da almeno 200 caratteri) o sopra `caratteri / 2 + 30` s il chunk si rifa'.

**Quota e limiti**: `_direct_presynth` chiama `fish_tts.preflight(chunk da fare)` sul canale `:free`; se le richieste rimaste oggi (`GET /api/v1/key`, `free_model_daily_requests.remaining`, via `gemini_transport.openrouter_free_requests_left`) non bastano, `FishQuotaExhausted` prima di ogni chunk (job fallito e rimborsato); un controllo che fallisce non blocca, e con il canale diretto vivo il controllo non si fa (nessun numero dichiarato). Un 429 `per-day` (`TransportError.kind == "quota_daily"`) spegne il motore fino alla mezzanotte UTC senza altre chiamate. Il limite al minuto si rispetta in anticipo (`ABM_FISH_RPM`, finestra di 60 s su tutto il processo; due istanze con la stessa chiave lo condividono sul provider ma non qui); un 429 al minuto aspetta `Retry-After` (20 s se assente) senza consumare tentativi, fino a `ABM_FISH_LIMITED_WAIT_S`. 402/401/403/404 → `FishUnavailable`; contenuto rifiutato → `FishFatalError` (silenzio di 1 s, `failed_chunks`).

**Listino a byte UTF-8** (dal 20/12/2026, prima a caratteri con un fattore solo per zh e hi): `prezzo = tariffa x byte del testo letto / 1e6` (`pricing_common.char_rate_price`), cioe' la stessa unita' che Fish fattura, quindi circa 2,5 volte il costo in ogni lingua e alfabeto; la lingua scelta nella pagina non conta. Vale per la stima preventiva (`estimate_book_cost`: `bytes_total`, `list_price_eur`, `cost_usd`), per l'ordine, per la trattenuta su un cancel e per l'audit (`price_units`: byte/carattere delle chiamate servite). Un'ora di audio: circa 1,6 EUR in cinese, 1,9 in italiano, 2,1 in giapponese, 2,2 in arabo, 2,9 in russo, 4,8 in tamil (misure in `md_files/STUDIO_COSTI_S3PRO.md`). Gratuito sotto `ABM_FISH_FREE_THRESHOLD_EUR` con la quota gratuita premium; ogni ordine a pagamento costa almeno `ABM_FISH_MIN_COST_EUR`, anche con la quota ancora disponibile (`free_quota.decision`); tetto del libro gratuito `ABM_FISH_FREE_MAX_CHARS`. A tariffa 0 (collaudo e catalogo, che la impostano) tutto e' gratuito, senza tetto ne' minimo. Voucher: servizio `fish` dal 18/12/2026 (`payment.voucher_service_for_voice`, etichetta «ABM TTS (studio)»; non nei predefiniti): i buoni ristretti lo pagano solo se lo elencano, quelli senza elenco si'. Prima era `""` e l'ottimizzazione AI pagata insieme alla lettura Fish non trovava buono che la coprisse. Costo a pagamento per la console del catalogo: `fish_tts.paid_cost_usd_per_mchar()` (15 $).

| Variabile | Descrizione | Default | File |
|---|---|---|---|
| `ABM_FISH_BACKEND` | Canali della sintesi, elenco separato da virgole fra `openrouter` e `fish` (API diretta), in ordine di preferenza a parita' di carico; nomi ignoti scartati, `openrouter` se non ne resta nessuno. Esempio catalogo: `openrouter,fish`. | `openrouter` | `fish_tts.py` `backends()` |
| `ABM_FISH_API_KEY` | Chiavi dell'API diretta di Fish Audio, separate da virgola (una per account): la prima è il canale `fish`, le altre `fish2`, `fish3`…, ciascuno coi suoi `ABM_FISH_DIRECT_CONCURRENCY` posti e la sua quota. `fish` in `ABM_FISH_BACKEND` le include tutte. Mai nei messaggi d'errore. | — | `fish_tts.py` `_direct_keys()`, `_call_direct()` |
| `ABM_FISH_DIRECT_MODEL` | Modelli dell'API diretta (header `model`), elenco separato da virgole in ordine di preferenza. Con `-free` in coda costo zero; `s3-pro` e' a credito (15 $ per milione di byte). Produzione: `s3-pro-free,s3-pro`. Solo `s3-pro-free` (default): mai un costo. `drama3` non va mai a Fish: accende il ripiego d'emergenza dei libri, sempre per ultimo ovunque sia scritto (`emergency_enabled()`); da solo manda ogni libro al pod (collaudo). | `s3-pro-free` | `fish_tts.py` `direct_models()` |
| `ABM_FISH_PREVIEW_MODEL` | Modelli dell'API diretta per le anteprime, stessa forma di `ABM_FISH_DIRECT_MODEL`; `drama3` si ignora (il pod non legge mai anteprime). Un guasto visto da un'anteprima mette in pausa solo il suo modello, non il canale dei libri. | come `ABM_FISH_DIRECT_MODEL` (nessuno, se li' c'e' solo `drama3`) | `fish_tts.py` `direct_models(preview=True)` |
| `ABM_FISH_EMERGENCY_RUNPOD_KEY` | Chiave RunPod con scope Pods in lettura e scrittura, solo per il ripiego. Senza, il ripiego non copre nessuna voce. | — | `drama3_pod.py` `_api_key()` |
| `ABM_FISH_EMERGENCY_BOOT_DIR` | Copia sul server del repo `abm-drama3-worker` (`start.sh`, `boot.sh`, `serve.sh`, `gate.py`, `constraints.txt`), leggibile dal servizio. | — | `drama3_pod.py` `_boot_dir()` |
| `ABM_FISH_EMERGENCY_MAX_USD_DAY` | Tetto di spesa dei pod per giorno UTC, in dollari; raggiunto, il pod si spegne e i libri che lo aspettano falliscono col rimborso. | `5` | `drama3_pod.py` `max_usd_day()` |
| `ABM_FISH_EMERGENCY_CLONES` | Il ripiego legge anche le voci campionate degli utenti (`fish:mine:`). Serve anche `ABM_FISH_CLONES`. Informativa e consenso coprono l'invio a un server temporaneo presso RunPod dalla v3.241.1: accendere solo dopo averla pubblicata; le voci campionate prima hanno il consenso col testo precedente. Il file resta sul disco del pod fino alla sua eliminazione, anche se intanto l'utente cancella la voce. | `0` | `fish_tts.py` `emergency_clones_enabled()` |
| `ABM_FISH_EMERGENCY_IDLE_S` | Secondi senza letture prima di spegnere il pod quando nessun libro e' in lettura. Ogni minuto costa circa 0,045 $, una riaccensione circa 0,20 $ e 4-5 minuti di attesa: da alzare (300) se durante un guasto lungo i libri arrivano di continuo. Fra 10 e 3600. | `60` | `drama3_pod.py` `idle_close_s()` |
| `ABM_FISH_EMERGENCY_IMAGE` | Immagine del pod. | `fishaudio/fish-speech:server-cuda` | `drama3_pod.py` `_create()` |
| `ABM_FISH_EMERGENCY_GPU` | GPU del pod. | `NVIDIA RTX PRO 6000 Blackwell Server Edition` | `drama3_pod.py` `_create()` |
| `ABM_FISH_FREE_UNTIL` | Ultimo giorno (UTC, compreso, `AAAA-MM-GG`) in cui si chiamano i modelli `-free` dell'API diretta; `never` = senza fine. Data illeggibile = default. | `2026-12-31` | `fish_tts.py` `_free_ended()` |
| `ABM_FISH_FREE_ONLY` | Solo modelli gratuiti, con la prova dal resoconto di Fish (catalogo; mai in produzione, dove dietro al gratuito c'e' quello a credito). La stima admin lo dichiara (`free_only`) e la console del catalogo non avvia S3 Pro senza. | spento | `fish_tts.py` `free_only()`, `fish_billing.py` |
| `ABM_FISH_NO_GAPS` | Un chunk che esaurisce i tentativi ferma il job (`FishUnavailable`) invece di diventare 1 s di silenzio in `failed_chunks` (catalogo). | spento | `fish_tts.py` `no_gaps()`, `premium_chunk.py` |
| `ABM_FISH_FREE_PAUSE_S` | Pausa del modello gratuito dopo un rifiuto o 3 guasti di fila, se dietro c'e' quello a credito (minimo 30 s). | `300` | `fish_tts.py` `free_pause_s()` |
| `ABM_FISH_FREE_MIN_SPEED` | Secondi di audio al secondo, per chiamata, sotto i quali il modello gratuito e' troppo lento e il chunk passa a quello a credito, se c'e'. `0` = si aspetta sempre. Misure: gratuito scarico 2-4, carico 0,4 (30/12/2026), a credito 5. Piu' alto = piu' veloce e piu' caro. | `1.5` | `fish_tts.py` `free_min_speed()` |
| `ABM_FISH_FREE_SLOW_PAUSE_S` | Pausa del modello gratuito troppo lento (minimo 60 s); finita, lo riprova un chunk solo, la sonda. | `900` | `fish_tts.py` `free_slow_pause_s()` |
| `ABM_FISH_FREE_ALERT` | Email all'admin se il modello gratuito comincia a essere addebitato, o se la chiave non puo' leggere il resoconto. `0` la spegne. | `1` | `fish_free_watch.py` `enabled()` |
| `ABM_FISH_FREE_PROBE_S` | Secondi che la sonda (un chunk alla volta) aspetta il primo audio del modello gratuito. Gli altri chunk ne aspettano 30, che e' anche il minimo: `30` spegne l'attesa lunga. | `90` | `fish_tts.py` `free_probe_s()` |
| `ABM_FISH_ABANDON_SEC` | Secondi di silenzio della pagina prima di togliere un libro gratuito dello studio senza email (minimo 60, il limite degli altri motori). Un telefono con lo schermo spento chiude il collegamento subito e la sintesi puo' durare minuti: il 30/12/2026 un libro e' stato tolto dopo 85 s, con l'utente di ritorno cinque minuti dopo. Letta a ogni chiamata. | `1800` | `job_liveness.py` `studio_timeout_sec()` |
| `ABM_FISH_DIRECT_CONCURRENCY` | Chiamate in volo sull'API diretta (posti del canale dentro `ABM_FISH_MAX_CONCURRENCY`); il piano a consumo ne concede 5 per account, tutte le chiavi e i modelli insieme. In produzione `4`: il posto libero e' dell'anteprima, che non fa la fila e con 5 libri in volo prenderebbe un 429. | `5` | `fish_tts.py` `direct_concurrency()` |
| `ABM_FISH_CHANNEL_COOLDOWN_S` | Quanto resta fuori un canale fuori uso (401/403/404, 402, campione rifiutato) quando ce n'e' un altro; minimo 60 s. | `900` | `fish_tts.py` `channel_cooldown_s()` |
| `ABM_FISH_OR_MODEL` | Slug del modello su OpenRouter. Con `:free` in coda valgono quota giornaliera, preflight e costo zero. | `fish-audio/s3-pro:free` | `fish_tts.py` `or_model()` |
| `ABM_FISH_CHUNK_CHARS` | Cap caratteri per chunk, clampato a `[500, 10000]`. Fuori dal cap generico `tts_engines.CHUNK_MAX_CHARS` (2000). | `3000` | `fish_tts.py` `chunk_max_chars()` |
| `ABM_FISH_SELFHOSTED_URL` | Base del server Drama 3 in proprio (modello `drama3`, voci `fish:drama3:<ll-CC>/<Nome>`): sull'istanza del catalogo l'inoltro della console, `http://127.0.0.1:5640/drama3`; la chiamata va a `<url>/v1/audio/speech`. **Assente = modello invisibile e rifiutato** (licenza: mai per il servizio; l'unità di produzione non la imposta mai). | — | `fish_tts.py` `selfhosted_url()`, `drama3_available()` |
| `ABM_FISH_SELFHOSTED_TOKEN` | Bearer verso l'URL qui sopra, se l'inoltro ne chiede uno. Mai nei messaggi. | — | `fish_tts.py` `_call_selfhosted()` |
| `ABM_FISH_DRAMA3_CONCURRENCY` | Richieste Drama 3 in volo (gate suo, fuori da `ABM_FISH_MAX_CONCURRENCY`) e chunk in parallelo per libro (`workers_for`); la GPU satura a 64. | `64` | `fish_tts.py` `drama3_concurrency()` |
| `ABM_FISH_DRAMA3_CHUNK_CHARS` | Cap caratteri per chunk Drama 3, clampato a `[300, 700]`: il server genera al più 1600 frame (~74 s). Controllo di durata suo: sotto `caratteri / 30` s, sopra `caratteri / 4 + 30` s o dai 72 s in su (tetto dei token) il chunk si rifà. 503/502/504/429 si aspettano come un limite (20 s, fino a `ABM_FISH_LIMITED_WAIT_S`), 401/403/404 e campione rifiutato sono fatali, niente passaggio ai canali S3 Pro. | `700` | `fish_tts.py` `chunk_max_chars()`, `_check_duration()` |
| `ABM_DRAMA3_ENABLE` | Interruttore generico del modello `drama3` (`voice_utils.premium_model_enabled`): un valore falso lo spegne anche con l'URL. | acceso | `voice_utils.py` |
| `ABM_FISH_MAX_CONCURRENCY` | Chiamate in volo su tutto il processo (`SlotGate`), tutti i canali insieme. I chunk dei libri prendono il posto in ordine di arrivo (`ArrivalLine`, dal 30/12/2026): solo il primo della fila cerca un canale, e un chunk che riprova conserva il suo numero. Prima, con piu' chunk ammessi che posti del canale (8 contro 5), i chunk in attesa venivano scavalcati per ore. Un'attesa oltre `_LONG_WAIT_S` (300 s, costante) scrive nei log `[fish] fila lunga: ...` e un 429 atteso `[fish] limite di chiamate, ...`, al piu' una riga per tipo ogni 300 s. | `8` | `fish_tts.py` `max_concurrency()` |
| `ABM_FISH_PER_JOB_CONCURRENCY` | Chiamate in volo per singolo job. | `8` | `fish_tts.py` `per_job_concurrency()` |
| `ABM_FISH_RPM` | Richieste al minuto su tutto il processo; `0` = nessun limite. Il canale gratuito ne concede 20. | `18` | `fish_tts.py` `rpm_limit()` |
| `ABM_FISH_ATTEMPTS` | Tentativi per gli errori del chunk (rete, 5xx, `Provider returned error`, audio vuoto o di durata implausibile). Backoff 5-10-20-40-60 s. | `5` | `fish_tts.py` `attempts()` |
| `ABM_FISH_LIMITED_WAIT_S` | Attesa massima per chunk di 429 al minuto (minimo 60 s); oltre, `FishUnavailable`. | `1800` | `fish_tts.py` `limited_wait_s()` |
| `ABM_FISH_PREVIEW_TIMEOUT_S` | Tetto dell'anteprima contestuale (`/api/preview_audio`), chiamata compresa (minimo 15 s): timeout HTTP della chiamata e del wrapper della route; il client aspetta 5 s in piu' (`/api/voices` → `_fish.preview_timeout_ms`). | `45` | `fish_tts.py` `preview_timeout_sec()` |
| `ABM_FISH_PREVIEW_CAP` | Anteprime generate per client (cookie `abm_cid` o header mobile, `anon` senza) nella finestra `ABM_FISH_PREVIEW_WINDOW_SEC`, come `ABM_GEMINI_PREVIEW_CAP_PER_DAY`. Le risposte dalla cache del job non contano. `0` = nessun tetto di finestra. | `3` | `fish_tts.py` `preview_cap_limits()` |
| `ABM_FISH_PREVIEW_WINDOW_SEC` | Finestra scorrevole del tetto qui sopra, in secondi. | `300` | `fish_tts.py` `preview_cap_limits()` |
| `ABM_FISH_PREVIEW_CAP_PER_DAY` | Anteprime per client in 24 ore scorrevoli: ogni anteprima consuma una richiesta della quota giornaliera dell'account. `0` = nessun tetto giornaliero. Oltre uno dei due tetti: 429 `preview_cap_exceeded` con `used`, `cap`, `reset_in_seconds` (stessa forma di Gemini). Stato in `<data_dir>/fish_tts_previews.json` (`monthly_ledger.JsonDoc`, finestra di `ratelimit`, client senza colpi nelle 24 ore potati). | `30` | `fish_tts.py` `preview_cap_block()`, `record_preview()` |
| `ABM_FISH_RATE_EUR_PER_MCHAR` | Tariffa all'utente in EUR per milione di **byte UTF-8** del testo letto (il nome e' rimasto quello di prima). `0` = gratuito; un valore illeggibile vale il default. | `32.5` | `fish_tts.py` `rate_eur_per_mchar()` |
| `ABM_FISH_COST_USD_PER_MCHAR` | Tariffa del modello a credito, in dollari per milione di byte UTF-8 (costo previsto nelle stime, audit e margine); i modelli gratuiti costano 0 comunque. | `15` | `fish_tts.py` `paid_cost_usd_per_mchar()` |
| `ABM_FISH_FREE_THRESHOLD_EUR` | Soglia sotto la quale il libro e' gratuito (con la quota gratuita premium). | `0.50` | `fish_tts.py` `free_threshold_eur()` |
| `ABM_FISH_MIN_COST_EUR` | Importo minimo di ogni ordine a pagamento, anche fra la soglia di gratuita' e il minimo stesso; non si applica a tariffa 0. | `1.00` | `fish_tts.py` `min_price_eur()` |
| `ABM_FISH_FREE_MAX_CHARS` | Caratteri latini del libro oltre i quali non e' mai gratuito, divisi per i byte di un carattere della lingua (`_LANG_BYTES_PER_CHAR`: zh e ja 3,0, th 2,9, ru 1,8, ...); ignorato a tariffa 0. | `100000` | `fish_tts.py` `free_max_chars()` |
| `ABM_FISH_CLONES` | Lo studio legge le voci campionate degli utenti (`fish:mine:<token>`). Serve anche `ABM_S3PRO_ENABLE` e `ABM_VOICE_CLONE_ENABLED`; spento, le voci non compaiono nella combo (`/api/voices` `_fish.clones`), `/api/generate` e l'anteprima rispondono 400 `fish_clones_disabled` e il motore le rifiuta. L'informativa privacy nomina il fornitore dello studio dal 21/12/2026; le voci campionate prima hanno il consenso col testo precedente. | `0` | `fish_tts.py` `clones_enabled()`, `clones_offered()` |

- Timeout per chiamata: `max(90 s, 0,05 s x carattere)` (`_TIMEOUT_MIN_S`, `_TIMEOUT_S_PER_CHAR`).
- Anteprima contestuale come Gemini (dal 15/12/2026, `ENGINES["fish"].preview`): estratto del libro da 250-400 caratteri, una sola richiesta (`max_attempts=1`, `preview=True`) fuori dai posti di `ABM_FISH_MAX_CONCURRENCY` e senza attendere `ABM_FISH_RPM` (si conta nella finestra), un 429 la fa fallire subito. Consuma una richiesta della quota del giorno; tetto per client `ABM_FISH_PREVIEW_CAP*` oltre ai limiti IP delle anteprime. Modelli: solo quelli di `ABM_FISH_PREVIEW_MODEL`; col modello a credito dietro, al gratuito vanno due terzi del tempo, cosi' uno che non risponde lascia provare l'altro. Errori: nessun modello risponde (quota, credito, rete, tempo scaduto) → 503 `preview_unavailable` con `can_generate`, vero se il ripiego dei libri e' utilizzabile per la voce (il client invita a provare comunque la generazione); voce o campione mancanti → 503 `unavailable`; altro → 502 `tts_failed` (`fish_tts.preview_error`, `fish_emergency.preview_failure`).
- Voci campionate (dal 15/12/2026, `ABM_FISH_CLONES`): lo stesso record di VoxCPM (`voice_clone.resolve`): riferimento = `sample.wav` della voce (24 kHz, -23 LUFS, eventualmente ripulito) con la frase guidata letta come trascrizione; velocita' del proprietario moltiplicata per quella del libro. Stesse regole d'uso di VoxCPM (`check_use` in `/api/generate` e nel recovery; nell'anteprima 403 `voice_not_authorized` su un altro dispositivo). L'anteprima porta nell'URL l'id della voce (`?voice=fish:mine&clone=vc_...`, `voice_clone.voice_id_for_clone`), mai il token: la query string finisce nei log di accesso di nginx e werkzeug. Una voce nuova creata con lo studio scelto (microfono anche li', `model: "s3pro"` nel commit) ha le clip demo dell'approvazione generate dallo studio (`demo.engine: "fish"` nel record, `voice_clone_demo._demo_fish`, una richiesta per clip, PCM 44,1 kHz): quelle di VoxCPM non dicono come suonera' nello studio. Lo studio fuori servizio (quota del giorno, chiave, `ABM_FISH_CLONES` spento) porta subito a `demo_failed` (l'utente riprova o chiede il rimborso); un rifiuto del contenuto (`FishFatalError`) e' come il campione inutilizzabile di VoxCPM. Nella combo lo studio non fa sentire clip (anteprima contestuale). Dopo l'approvazione VoxCPM genera in background le clip del fast e del batch (`demo_vox_common.wav`/`demo_vox_extra.wav`, stato in `vox_demo` nel record, `voice_clone_demo.start_vox_demos`) senza farle ascoltare all'utente: la voce compare nel fast e nel batch (`fast_ready` e `fast_demo_urls` in `_mine`) e `check_use` la accetta per VoxCPM solo quando ci sono entrambe (prima `voice_not_ready`). La pagina di gestione fa sentire la clip VoxCPM appena c'e'. Dall'area personale (`/?vc=new`) la voce nasce come prima, con le demo VoxCPM. Tag `abm_voice` = `user-voice`, `abm_voice_id` = `fish:mine` (mai il token); audit con `voice_clone_id` e libro contato sulla voce.
- Audit `provider: "fish"`, `model_key: "s3pro"`; tag M4B `abm_model` = «ABM TTS (studio)».
- Riuso dei chunk dopo un riavvio: `fish` e' in `chunk_reuse.REUSABLE_ENGINES` (sample rate fisso): un riavvio non brucia di nuovo la quota del giorno.

---

## 9. Cold Storage S3 (tiering hot/cold)

| Variabile | Descrizione | Default | Sorgente |
|-----------|-------------|---------|----------|
| `ABM_S3_ENDPOINT` | Endpoint S3-compatible (Aruba/R2/B2). Vuoto = tiering disabilitato. | *(vuoto)* | storage_backend.py |
| `ABM_S3_ACCESS_KEY` | Access key ID | *(vuoto)* | storage_backend.py |
| `ABM_S3_SECRET_KEY` | Secret access key | *(vuoto)* | storage_backend.py |
| `ABM_S3_BUCKET` | Nome bucket | *(vuoto)* | storage_backend.py |
| `ABM_S3_REGION` | Region | `us-east-1` | storage_backend.py |
| `ABM_S3_KEY_PREFIX` | Prefisso di namespacing nel bucket | *(vuoto)* | storage_backend.py |
| `ABM_S3_PRESIGN_TTL_SEC` | Validità presigned URL (s) | `21600` (6h) | storage_backend.py |
| `ABM_HOT_WINDOW_SEC` | Finestra calda locale, voci standard (s) | `64800` (18h) | storage_tiering.py |
| `ABM_HOT_WINDOW_GEMINI_SEC` | Finestra calda locale, voci PREMIUM — Gemini, Speechify, VoxCPM (s) | `172800` (48h) | storage_tiering.py |
| `ABM_OFFLOAD_QUIET_SEC` | Finestra di quiete (s): un output senza marker `.generation_complete` i cui file sono stati scritti da meno di N secondi è considerato in conversione e NON viene offloadato (gate anti race mid-write, vedi F1) | `180` | generation_engine.py, audiobook_app.py (`EVICT_REGEN_QUIET_SEC`, vedi F5) |

**Default voluti:** la finestra calda parte uguale alla retention attuale (18h/48h),
così all'inizio i file vivono in locale esattamente come oggi; nessuna eviction
anticipata. Si restringe `ABM_HOT_WINDOW_*` man mano per liberare disco prima.
In prod (drop-in `override.conf`, almeno dal 23/08/2026) valgono `7200` (2 h) e
`21600` (6 h). Restringere e' sicuro solo perche' ogni download segue il cold:
fino alla v3.154.6 il bottone della SPA (`/api/download` zip, mp3, kit, ripiego
MP3) dava 404 dopo la finestra calda (incidente 2026-10-24, 39 libri persi).

**Retention totale (disponibilità utente):** base `ABM_JOB_RETENTION_SEC` (18h) /
`ABM_GEMINI_JOB_RETENTION_SEC` (48h), **indipendente dal cold storage**. Il cold
S3 decide solo *dove* si serve il file (locale durante la finestra calda, presigned
URL dopo), non *quanto* resta disponibile: con S3 attivo o disattivo la finestra è
identica. (Nota storica: fino al 2026-06 esisteva un `COLD_RETENTION_MULTIPLIER=2`
che raddoppiava la retention con S3 attivo; rimosso per disaccoppiare il tiering
dalla durata.) **Unica eccezione**: la protezione no-download per voci PREMIUM
(`GEMINI_NO_DOWNLOAD_RETENTION_MULTIPLIER=2`, audiobook_app.py): un job/token
PREMIUM mai scaricato vive **48h×2 = 96h**; voci standard e PREMIUM già scaricati
non vengono mai estesi. Il testo email di completamento (`retention_h`) mostra la
base (24h/48h prod), non l'estensione no-download (salvaguardia a valle, non promessa).

Con tiering attivo i file vivono in locale solo per la finestra calda; oltre,
sono serviti via redirect dal cold storage fino alla retention totale. Egress
addebitato dal provider (con presigned i byte vanno storage→utente).

**Architettura:** `storage_backend.py` (primitive S3 via boto3, multipart upload
automatico, presigned URL) è l'unico punto provider-specifico; `storage_tiering.py`
contiene la logica caldo/freddo (chiave = path relativo a ABM_DATA_DIR, finestra,
marker `.cloud_uploaded` e `.generation_complete`). Upload async dopo `done`;
evacuazione locale a fine finestra calda solo se l'oggetto è confermato su S3;
delete cold a fine retention totale (escluso per job sotto retention forense).

**Invarianti anti-corruzione cold (post-incidente 2026-06):**
- **F1 — offload gated sul completamento generazione.** Lo sweep `_reconcile_cold_offload` e `_offload_to_cloud` NON caricano un `output*` mentre la conversione M4B è in corso (un m4b mid-write non ha ancora l'atom `moov` finale). Gate: marker `.generation_complete` (scritto a COMPLETE dopo l'assemblaggio) **oppure**, per output pre-marker, nessuna scrittura sui file da almeno `ABM_OFFLOAD_QUIET_SEC`. Il reconcile salta inoltre i job ancora `generating`.
- **F3 — eviction copy-verify by size.** `_evict_hot_local` cancella il file locale solo se `storage_backend.object_size(key) == size(locale)`; un cold troncato (size diversa) esiste ma NON autorizza la cancellazione → ri-upload del locale completo, ri-verifica size, poi delete.
- **F5 — promozione del locale rigenerato dopo l'offload (2026-08).** Se il cold è PIÙ GRANDE del locale, il guard B (nessun overwrite, nessun evict) resta la regola, ma NON si applica quando il file locale è stato scritto DOPO il marker `.cloud_uploaded` (rigenerazione legittima, es. snapshot `.abm` ricostruito da `/api/download?type=abm`), è quiescente da almeno `ABM_OFFLOAD_QUIET_SEC` e supera il check strutturale locale (`_local_output_intact`: zip valido per `.abm`/`.zip`, atom `moov` per `.m4b`). In quel caso il locale è l'autoritativo: re-upload + evict. Senza questa eccezione un `.abm` rigenerato più piccolo di 1 byte bloccava l'eviction per sempre, con una riga di log a ogni sweep da 60s; i mismatch che restano sospetti sono ora loggati una sola volta per (file, coppia di dimensioni).

---

## 10. Versione (`version.py`)

| Parametro | Valore | File | Riga |
|-----------|--------|------|------|
| `__version__` | `"3.13.0"` | `version.py` | 7 |
| `__updated_date__` | Dinamico: `datetime.now().strftime("%Y-%m")` | `version.py` | 10 |

---

## 11. SEO Content (`seo_content.py`)

| Parametro | Valore | File | Riga |
|-----------|--------|------|------|
| `_URL_RE` | Regex compilata per rilevamento URL nel testo | `seo_content.py` | 31 |
| `_CONTENT` | Dict con contenuti SEO visibili per 6 lingue | `seo_content.py` | 43 |

---

## 12. Nuovi moduli (v3.8.0)

### Architettura a moduli

A partire dalla v3.8.0, il codice è distribuito su più file per migliorare la manutenibilità:

| Modulo | Contenuto |
|--------|-----------|
| `audio_utils.py` | Utilities audio: concatenazione MP3, silenzio, cover, podcast RSS, **conversione M4B** (`_convert_mp3_to_m4b`) |
| `tts_split.py` | Splitting testo per TTS, parametri di chunking per motore, piano dei chunk (`_plan_chunks`); dal F1d nessun motore |
| `edge_engine.py` | Generazione chunk MP3 via edge-tts: retry, timeout `ABM_EDGE_TTS_TIMEOUT`, anti-troncamento, anti-drift Multilingual (F1d, prima in `tts_split`); ogni tentativo ed esito va a `edge_health`; `synthesize_preview` per l'anteprima voce (v3.192.6) |
| `edge_health.py` | Foglia: finestra scorrevole di errori edge-tts e allerta admin oltre soglia (`ABM_EDGE_ALERT_*`), notifier registrato da `audiobook_app` → `email_service.admin_notify_edge_tts_degraded` |
| `job_liveness.py` | Foglia: quando un libro in lavorazione e' abbandonato (`is_abandoned`), limite per motore, protezione di email e pagamento (`is_paid`); usato da `cleanup`, `generation_engine`, `recovery` e da `/api/cancel` |
| `slot_gate.py` | Foglia: `SlotGate`, tetto globale di chiamate simultanee verso un servizio esterno con picco e attese; usato da `speechify_tts` (`ABM_SPEECHIFY_MAX_CONCURRENCY`) ed `edge_engine` (`ABM_EDGE_MAX_INFLIGHT`); `ArrivalLine`, fila in ordine di arrivo (`fish_tts`) |
| `premium_chunk.py` | Generazione chunk PCM Gemini/Speechify: pre-split, retry, modello/voce di ripiego, ripiego Edge→PCM, silenzio PCM (F1d, prima in `tts_split`) |
| `email_service.py` | SMTP, digest admin, ricevuta pagamento, buono rimborso |
| `payment.py` | Gestione voucher, PayPal OAuth2/capture, validazione rate-limited |
| `generation_engine.py` | Thread di ottimizzazione LLM e generazione TTS, `configure()`, `run_optimization`, `run_generation` |
| `community_store.py` | JSON store per widget community: news (`news.json`) e feedback utenti (`feedback.json`) su `ABM_DATA_DIR`. Atomic write tmp+rename, lock per file, backup `.bak` |

---

## 13. Community widget (v3.13.0)

Live Stats, News e Feedback aggiungono questi file su `ABM_DATA_DIR`:

| File | Contenuto |
|------|-----------|
| `news.json` | Lista news pubblicate dagli admin (tag, title, body, lang, banner, archived) |
| `news.json.bak` | Backup automatico della versione precedente |
| `feedback.json` | Feedback utenti pubblici (rating 1-5, name, comment, ip_hash) |
| `feedback.json.bak` | Backup automatico della versione precedente |

Gli IP raw degli autori dei feedback non vengono persistiti: viene salvato solo `sha256(salt + ip)[:16]`. Il salt è configurabile via `ABM_IP_SALT` (default fisso). Le statistiche live (`/api/community/stats/today` e `/month`) sono derivate dal log `activity_YYYY-MM.log` esistente, nessun nuovo file.

Endpoint pubblici: `/api/community/stats/today`, `/api/community/stats/month`, `/api/community/news` (GET), `/api/community/feedback` (GET, POST).
Endpoint admin (richiedono `X-Admin-Token` o `?token=...`): `/admin/community` (UI con tab News + Feedback), `/admin/api/news`, `/admin/api/news/<id>`, `/admin/api/news/list`, `/admin/api/feedback/list`, `/admin/api/feedback/<id>`.

Anti-spam feedback (in-memory, no DB): rate-limit `1/h, 5/24h` per IP-hash, honeypot `website` field, sanitize HTML server-side, cap lunghezze (name 80, comment 1000). Notifica email all'admin throttled a 30 min.

---

## 14. Recupero job batch interrotti (`pending_jobs.py`)

I job **batch** (con email registrata) vivono solo in memoria; un riavvio/deploy li perderebbe. Per recuperarli, ogni job batch viene descritto in un file su `ABM_DATA_DIR`:

| File | Contenuto |
|------|-----------|
| `_pending_jobs.json` | Descrittori dei job batch in volo (id, phase `optimize\|generate`, attempts, state, input path, parametri TTS, notify_*, payment). Riusa `community_store.JsonStore`: write atomico tmp+rename, lock per file, backup `.bak`. |
| `_pending_jobs.json.bak` | Backup automatico della versione precedente |

Ciclo di vita del descrittore: **scritto** quando il job diventa batch (`/api/register_email`, submit batch di `/api/optimize`); **finalizzato/rimosso** quando la mail finale parte con successo (`_send_completion_email` e l'email optimize-only in `generation_engine.py`). Al boot, `_recover_orphan_jobs()` (thread one-shot in `_ensure_background_threads`) legge gli orfani, incrementa `attempts` su disco **prima** di rilanciare (crash-safe; solo se l'arresto precedente non è stato pulito, vedi `_clean_shutdown.json`), ricostruisce il job ri-parsando l'input (riusa l'`.abm` ottimizzato se presente, saltando l'LLM) e respawna `run_optimization`/`run_generation`. Oltre `ABM_RECOVER_MAX_ATTEMPTS` tentativi → rimborso secondo policy esistente (voucher → riaccredito silenzioso; PayPal → nuovo voucher in mail) + mail "interrotto" + `state=failed`.

---

### 14.1 Riporto del costo TTS fra un tentativo e l'altro (`cost_carry.py`)

Il costo provider di un job premium si accumula in memoria (`job["gemini_actual"]`, `speechify_actual`, `voxcpm_actual`). Un riavvio azzera quei contatori ma **non** il lavoro fatto: i chunk gia' sintetizzati restano su disco e `chunk_reuse` li riconsegna al tentativo successivo. Senza riporto il job riparte con un libro quasi finito e una contabilita' a zero — console admin con pochi centesimi di costo TTS su un audiolibro da decine di euro, margine percentuale assurdo, e record d'audit nel JSONL con lo stesso buco.

| Elemento | Valore |
|----------|--------|
| File | `<ABM_DATA_DIR>/<job_id>/.cost_carry.json` (write atomico tmp+rename, dentro la work_dir del job) |
| Contenuto | Un totale corrente per motore: `{"gemini": {...}, "speechify": {...}, "voxcpm": {...}}` |
| `ABM_COST_CARRY_EVERY` | Ogni quanti chunk si riscrive il file (default **25**, floor 1). L'ultimo chunk deposita sempre. Per VoxCPM la cadenza e' per capitolo, non per chunk. |
| Ripresa | `cost_carry.resume(work_dir, motore, actual)` una sola volta per tentativo, subito dopo l'inizializzazione dei contatori (`merge` e' una somma, non un idempotente). |
| Cancellazione | Subito dopo `gemini_cost_audit.append_record(rec)` nei tre `_write_*_audit`: da li' la spesa vive nel JSONL, e un ulteriore tentativo non deve sommarla due volte. |
| Fusione | Numeri sommati; stringhe: vince quella del tentativo in corso; liste di numeri sommate posizione per posizione (istogrammi tipo `verifica_rientri`); liste di altro concatenate col riporto davanti (`runpod`, `code_tagliate_dettaglio`). |

Tutto best-effort: un errore di I/O sul riporto non ferma la generazione.

---

## 15. Push FCM (app mobile) (`push_service.py`)

Modulo `push_service.py` — notifiche push Firebase Cloud Messaging (HTTP v1) per l'app mobile.
Disabilitato se `ABM_FCM_CREDENTIALS_FILE` non è impostata; i fallimenti non sono mai bloccanti.

### 15.1 Variabile d'ambiente

| Variabile | Default | Descrizione | File | Riga |
|-----------|---------|-------------|------|------|
| `ABM_FCM_CREDENTIALS_FILE` | *(vuoto)* | Path del service-account JSON Firebase per le notifiche push FCM HTTP v1. Push disabilitate se vuota o file assente (`is_available()` ritorna `False`). | `push_service.py` | 14 |

### 15.2 Costanti interne (`push_service.py`)

| Parametro | Valore | File | Riga | Note |
|-----------|--------|------|------|------|
| `_SEND_RETRIES` | `3` | `push_service.py` | 16 | Tentativi invio push per token; backoff esponenziale `2**attempt` secondi tra tentativi (sleep solo tra retry, non prima del primo). |

### 15.3 Costanti interne (`audiobook_app.py`)

| Parametro | Valore | File | Riga | Note |
|-----------|--------|------|------|------|
| `_MAX_DEVICES_PER_CLIENT` | `5` | `audiobook_app.py` | 1393 | Device FCM massimi per client_id. I token registrati vengono mantenuti ordinati per recency: oltre `_MAX_DEVICES_PER_CLIENT` il più vecchio viene silenziosamente scartato. |
| `_FCM_TOKEN_RE` | `r"^[A-Za-z0-9_:\-\.~%]{10,4096}$"` | `audiobook_app.py` | 1394 | Regex di validazione formato token FCM. Richiesta fallisce con `400` se il token non corrisponde. |
| `_DEVICE_TOKENS_FILE` | `UPLOAD_DIR / "_device_tokens.json"` | `audiobook_app.py` | 1392 | File di persistenza dei token FCM registrati per client. Write atomico (tmp + rename). |
| `_MOBILE_CID_RE` | `r"^[A-Za-z0-9_-]{8,64}$"` | `audiobook_app.py` | 583 | Regex di validazione del `client_id` letto dall'header `X-ABM-Cid`. Il CID mobile è preferito rispetto al cookie `abm_cid` se presente e valido. |

### 15.4 Flusso operativo

- **Registrazione device**: `POST /api/device/register` — il client mobile invia `{fcm_token, job_ids[]}`. Il server valida il token (regex `_FCM_TOKEN_RE`), deduplica per `(token, cid)`, mantiene al massimo `_MAX_DEVICES_PER_CLIENT` entry per client, persiste su `_device_tokens.json`.
- **Identificazione client mobile**: header `X-ABM-Cid` (validato da `_MOBILE_CID_RE` a `audiobook_app.py:583`). Se presente e valido viene preferito al cookie `abm_cid`, così l'app mobile non dipende dalla gestione cookie del browser.
- **Invio notifiche**: `_push_job_event(job_id, event, title)` (`audiobook_app.py:1428`) — chiamata al completamento (`COMPLETE`) o all'errore (`ERROR`) di un job; chiama `push_service.send_push()` per ogni device del client. Token che restituiscono `unregistered` (HTTP 404 FCM) vengono rimossi automaticamente da `_device_tokens.json`.
- **Job del client**: `GET /api/my_jobs` — restituisce la lista dei job correnti associati al client_id (via header `X-ABM-Cid` o cookie), con stato e progresso. Usato dall'app mobile per aggiornare la UI al resume. Finche' il job in memoria e' in lavorazione vale il suo stato: un download token di traduzione, di `.abm` o di una lettura precedente non lo fa risultare `done` (v3.247.1). Con `?account=1` e una sessione account aggiunge gli audiolibri che l'account ha avviato negli ultimi 7 giorni (`MY_JOBS_ACCOUNT_HORIZON_SEC` in `routes_mobile.py`, non configurabile) dal sito o da altri dispositivi, marcati `account_job: true`: l'app li segue e li scarica ma non li annulla. Senza il parametro (sito, app vecchie) la lista resta quella del solo client_id.

---

## 16. Telemetria di carico (`load_metrics.py`)

Modulo foglia (nessun import di moduli di progetto) che alimenta il pannello **Stats** di `/admin/log-activity`.
Campiona lo stato del processo e della macchina ogni `SAMPLE_SEC`, aggrega in bucket da `BUCKET_SEC` e scrive
in append su `ABM_DATA_DIR/load_metrics_YYYY-MM.jsonl` (una riga JSON per bucket chiuso).
Le durate (attesa in coda assembly, encode FFmpeg, durata job) sono in istogrammi logaritmici
`_BINS = (10, 30, 60, 120, 300, 600, 1200)` — 8 bin — da cui i percentili sono stimati per interpolazione lineare.

### 16.1 Variabili d'ambiente

| Variabile | Default | Descrizione | File | Riga |
|-----------|---------|-------------|------|------|
| `ABM_LOAD_METRICS_ENABLED` | `true` | Abilita il campionatore di carico. Se `false` il thread non parte e `/api/admin/load_stats` restituisce i soli bucket già su disco. | `load_metrics.py` | 37 |
| `ABM_LOAD_METRICS_SAMPLE_SEC` | `30` | Periodo di campionamento dei gauge (job in elaborazione, RAM, CPU, swap, disco, coda assembly). | `load_metrics.py` | 39 |
| `ABM_LOAD_METRICS_BUCKET_SEC` | `300` | Ampiezza del bucket di aggregazione (5 minuti): un bucket chiuso = una riga JSONL. | `load_metrics.py` | 40 |
| `ABM_LOAD_METRICS_RETENTION_MONTHS` | `6` (fino al 2026-10-09: 4) | Mesi di file `load_metrics_YYYY-MM.jsonl` conservati; i più vecchi vengono rimossi da `purge()`. | `load_metrics.py` | 41 |
| `ABM_LOAD_METRICS_VOXCPM_RETENTION_DAYS` | `31` | Giorni di conservazione dei gauge della sonda RunPod VoxCPM2 (`vx_run`, `vx_busy`): `purge()` (una volta al giorno) li toglie dalle righe più vecchie riscrivendo il file mensile (tmp + rename); il resto della riga resta per `ABM_LOAD_METRICS_RETENTION_MONTHS`. | `load_metrics.py` | 45 |

### 16.2 API del modulo

`configure(data_dir)` (chiamata in `_ensure_background_threads`), `sample(now=None, **gauges)`, `incr(counter, n=1, now=None)`,
`observe(hist, seconds, premium=False, now=None)`, `flush(now=None)`, `query(window, now=None, global_cap=0, assembly_slots=0)`,
`purge(now=None)`, `reset_for_tests()`.

`query()` accetta le finestre `24h`, `7d`, `28d`, `month` (default `24h` su valore non riconosciuto) e restituisce
`{meta, job, ffmpeg, machine, quality, reliability, voxcpm, timeline}` (`voxcpm.busy_pct` è `null` senza campioni).

### 16.3 Punti di raccolta

| Sorgente | Cosa registra |
|----------|---------------|
| `audiobook_app._load_metrics_sampler` | Thread di campionamento (con supervisore `_load_metrics_supervisor`): job in elaborazione free/premium, job in RAM, slot assembly occupati/in coda, RAM/swap/RSS/CPU/iowait/load/thread/disco letti da `/proc` e `shutil.disk_usage`, età dell'heartbeat del cleanup loop, worker RunPod VoxCPM2 in `running` (`vx_run`, e `vx_busy` 0/1 la cui media pesata sui campioni dà la quota di tempo con almeno un worker al lavoro: oltre il 90% stabile conviene un worker sempre attivo). La sonda è `voxcpm_tts.worker_health()` (GET `/health`, timeout `_HEALTH_TIMEOUT_S` = 5 s, `voxcpm_tts.py` riga 584); endpoint non configurato o sonda fallita = gauge assente, non zero. Fuori da Linux le metriche di macchina mancano e le card corrispondenti leggono zero. |
| `audiobook_app._assembly_metrics_observer` | Osservatore iniettato in `assembly_queue.set_observer()`: attesa in coda (`asm_wait`), durata encode (`enc`), timeout di coda (`asm_timeout`). |
| `audiobook_app._server_busy_response` | Contatore `rej_busy` (job gratuiti rifiutati al raggiungimento di `ABM_MAX_CONCURRENT_GLOBAL`, anche dal blocco atomico di `/api/generate`). `rej_busy_p` resta solo nello storico: dalla v3.154.0 i job PREMIUM non vengono piu' respinti. |
| `generation_engine._set_job_status` | Alla terminazione di una generazione: durata job (`job`), esiti `done`/`err`/`cancel` (varianti `_p` per i premium), chunk TTS falliti. Il premium è deciso da `generation_engine.is_premium_job()`. |
| `audiobook_app` (varie) | `boot` (avvii processo), `cl_restart` (restart del cleanup loop), `memp` (memory pressure rilevata da `_log_memory_stats`). |

Endpoint admin: `GET /api/admin/load_stats?window=24h|7d|28d|month` (richiede autenticazione admin, `403` altrimenti).

---

## IndexNow (`indexnow.py`)
- `ABM_INDEXNOW_KEY` (default vuoto = spento): chiave IndexNow, 8-128 caratteri `a-z A-Z 0-9 -` (valore malformato = spento, avviso una volta). Pubblica per costruzione: servita su `/<chiave>.txt` (`routes_pages.indexnow_key`). Letta a ogni chiamata (`indexnow.py:key`).
- `ABM_INDEXNOW_EVERY_SEC` (default `3600`, `0` = solo al boot): dopo il giro di boot il thread ricontrolla la sitemap ogni tanti secondi e invia solo gli URL nuovi o con `lastmod` cambiato; serve ai libri del catalogo gratuito pubblicati senza deploy (dal 05/11/2026, v3.178.0). `indexnow.py:every_sec`.
- Costanti (`indexnow.py`): `_BOOT_DELAY_SEC` 120 (attesa dopo il boot, oltre la finestra healthz del deploy), `_ATTEMPTS` 3 su 429/5xx con backoff base 5 s, `_TIMEOUT_SEC` 20. Endpoint `https://api.indexnow.org/indexnow`.
- Invio solo con `ABM_BASE_URL` https e host non locale (`is_public_base`). Stato `<ABM_DATA_DIR>/_indexnow_sent.json` = {url: lastmod inviato}, riscritto a ogni invio riuscito con i soli URL della sitemap corrente.

---

## Link store app mobile (pagina /get-app)
- `ABM_PLAY_STORE_URL`: URL Play Store dell'app. Se vuoto, il bottone Play è
  mostrato ma disabilitato. Valore al rilascio:
  `https://play.google.com/store/apps/details?id=it.nextsw.audiobook_maker_mobile`.
- `ABM_APP_STORE_URL`: URL App Store (iOS). Se vuoto, il bottone Apple è mostrato
  ma disabilitato.

---

## Condivisione audiolibro (share app→app)
- `ABM_SHARE_TTL_SEC` (default 86400): durata della disponibilità di una share (24h).
- `ABM_SHARE_MAX_BYTES` (default 524288000 = 500 MB): tetto dimensione file condivisibile (caso upload).
- `ABM_SHARE_UPLOAD_TTL_SEC` (default 3600): validità della presigned PUT URL.

---

## 17. Quota voci standard, riuso output, power user (`free_tts_quota.py`, `output_reuse.py`)

Contromisure all'uso massivo delle voci STANDARD (gratuite) da parte di pochi client, introdotte dopo l'analisi di agosto 2026. Tutte a costo zero per l'utente normale.

### 17.1 Quota mensile di caratteri (`free_tts_quota.py`)

- **Cosa conta**: caratteri dei capitoli selezionati di ogni job avviato da `/api/generate` con voce STANDARD (non Gemini/Speechify). Le voci PREMIUM restano sotto `ABM_FREE_QUOTA_EUR_PER_MONTH`.
- **Identita'**: cookie `abm_cid` (web) o header `X-ABM-Cid` (app); client senza identificativo condividono un unico bucket anonimo. Per l'app l'identificativo e' legato all'**installazione**: `/api/device/register` chiama `free_tts_quota.link_device(sha256(fcm_token)[:16], cid)`, il primo cid che registra quel device resta canonico e i successivi diventano suoi alias (consumo del mese in corso fuso nel bucket canonico). Registro in `ABM_DATA_DIR/_free_tts_quota_ids.json` — `{"devices": {hash: {cid, ts}}, "aliases": {cid: {cid, ts}}}`, retention `_IDS_KEEP_DAYS` (120 giorni, `free_tts_quota.py:35`). Il token push non viene mai scritto: solo il suo digest. Conseguenza: ripulire i dati dell'app **non** azzera il contatore mensile, cosa che cancellare il cookie fa ancora.
- **Chiave email** (dalla v3.154.8): gate e cap contano sulla piu' consumata fra la chiave cid e `mail:<hash>` (`free_tts_quota._quota_keys`/`_worst_usage`; a parita' vince il cid, il retry gia' addebitato su una qualunque delle due passa). L'email e' quella dell'account se la richiesta ha una sessione (`routes_account.current_account_email()`), altrimenti `notify_email` del job: ogni dispositivo loggato pesca dallo stesso contatore invece di avere una quota fresca per cookie. Ticket del 25/10/2026: un secondo dispositivo dello stesso account partiva con la quota intera.
- **Chiave di addebito**: `job_id:gen_epoch+1` → la rigenerazione dello stesso job (altra voce/formato) conta come nuovo libro; il retry dello stesso avvio e' idempotente.
- **Gate**: oltre quota `/api/generate` risponde `402 free_tts_quota_exhausted` (`quota_used_chars`, `quota_limit_chars`, `chars_selected`, `email_required`, `push_ack_possible`), ripristina lo stato del job e logga `QUOTA_BLOCK`. Il frontend apre `#ttsQuotaModal`: l'utente registra un'email (`/api/register_email`) e rimanda `quota_ack=true`; il job parte, la quota viene comunque addebitata (`gated`) e il log riporta `QUOTA_GATE`. **Nessuno sblocco mensile**: il gate si ripresenta a ogni libro oltre quota. Senza SMTP configurato il gate e' impraticabile e il job passa senza marcatura.
- **Ack via push (app mobile)**: l'email del gate non e' un'identita' (non e' verificata da nessuno): il suo ruolo e' garantire la consegna di un job che l'utente non attende a schermo. Nell'app quel ruolo lo copre la notifica, quindi `_push_ack_possible` (`audiobook_app.py:2594`) accetta `quota_ack=true` **senza email** quando: richiesta dall'app (`X-ABM-Platform` + `X-ABM-Cid` validi), `push_service.is_available()`, device registrato da meno di `ABM_QUOTA_DEVICE_MAX_AGE_DAYS`, deroga non spenta da `ABM_FREE_TTS_QUOTA_APP_PUSH_ACK`. Il ramo forza il batch (`email_registered=True`, nessuna `notify_email`): senza quello l'heartbeat ucciderebbe il job a schermo spento e la notifica arriverebbe per un audiolibro mai prodotto. Addebito e log restano quelli del gate (`gated`, `QUOTA_GATE`, nota `quota_gate` ad `abuse_watch`). Il campo `push_ack_possible` del 402 dice all'app quale schermata mostrare al primo rifiuto (notifica o email) senza un secondo giro.
- **Storno**: `generation_engine._set_job_status` storna l'addebito solo su stato `error` (guasto lato server); cancellazione utente e consegna lo lasciano.
- **Riuso**: un avvio servito da `output_reuse` non consuma quota ne' passa dal gate.
- **File**: `ABM_DATA_DIR/_free_tts_quota.json` — `{ "YYYY-MM": { cid: { "chars", "jobs": { key: chars }, "gated": n } } }`, write atomico via `community_store.atomic_write_json`, mesi vecchi potati alla scrittura. `month_table()` alimenta il digest.
- **Env**: `ABM_FREE_TTS_QUOTA_CHARS_PER_MONTH` (default 10M, `0` = off, letta a ogni chiamata).

#### 17.1.1 Tetto duro mensile (cap)

- **Perche'**: il gate email non e' un soffitto. Caso `0e82f064` (settembre 2026): 42,4 Mchars in un mese, 4,2x la quota, con **una sola** email registrata su ~101 passaggi del gate e un solo cid — quindi `stable_identity` per `abuse_watch` e nessun verdetto di abuso possibile. Il gate rallenta, non limita.
- **Cosa fa**: `free_tts_quota.cap_decision()` e' valutata in `/api/generate` **prima** del gate. Oltre il cap la risposta e' `402 free_tts_cap_reached` (`quota_used_chars`, `quota_cap_chars`, `chars_selected`), lo stato del job e' ripristinato, nulla viene consumato, il log riporta `QUOTA_CAP` e parte una nota `quota_block` ad `abuse_watch`. **Nessun ack lo supera**: ne' l'email registrata ne' la push. Le voci PREMIUM restano disponibili.
- **Su cosa e' contato**: due chiavi nello stesso file del mese — l'identita' di quota canonica (cid, con gli alias delle installazioni) **e** `mail:<sha256(ABM_IP_SALT + email)[:16]>`, con l'email dell'account se c'e' sessione, altrimenti quella del gate. Blocca se sfonda una delle due: cancellare il cookie non azzera il contatore (la scappatoia del caso `36e901e8`). L'indirizzo non e' mai scritto in chiaro; le chiavi `mail:` sono escluse da `month_table()` (non sono client).
- **Consumo e storno**: `consume(..., email=...)` somma sulle due chiavi con la stessa chiave di addebito, `refund(..., email=...)` le libera entrambe (il riferimento sul job e' `(cid, chiave, email)`, i descrittori a 2 elementi delle versioni precedenti restano validi). Il consumo avviene se quota **o** cap sono attivi: col solo cap acceso il contatore si riempie comunque, altrimenti il tetto non avrebbe nulla da misurare.
- **Frontend**: `_handleTtsCapReached` in `static/js/app/job_control.js` mostra `tts_cap_msg` (7 lingue) nell'errore di step 3, senza aprire il modale del gate.
- **Env**: `ABM_FREE_TTS_CAP_CHARS_PER_MONTH` (default 25M, `0` = off, letta a ogni chiamata). Deve restare > `ABM_FREE_TTS_QUOTA_CHARS_PER_MONTH`, altrimenti il gate email non viene mai raggiunto.

### 17.2 Riuso dell'output (`output_reuse.py`)

- **Chiave**: sha256 di testo dei capitoli selezionati (in ordine) + voce + rate + formato + `single_file` + flag lettura parentesi tonde/quadre.
- **Indice**: `ABM_DATA_DIR/_output_reuse.json` → `{ key: { client_id, job_id, output_dir, ts } }`, voci piu' vecchie di `_MAX_AGE_SEC` (7 giorni) potate a ogni `record`.
- **Condizioni** (`source_is_reusable`): job sorgente `done`, stesso client, `failed_chunks == 0`, tutti i file referenziati esistenti sotto `output_dir` (un job evicted su cold non e' riusabile).
- **Flusso**: `/api/generate` cerca la chiave prima del gate quota; se trova una sorgente valida avvia `generation_engine.run_reuse` al posto di `run_generation`: hardlink (fallback copia) dei file di output nella nuova `output_N`, snapshot `.abm` escluso, campi `output_*` ribasati, consegna via `_finalize_delivery` come un job normale; salta prenotazione Google e quota. Log `REUSE`. `_finalize_delivery` registra la chiave (`reuse_key`) dopo `COMPLETE`.
- **Env**: `ABM_OUTPUT_REUSE` (default attivo).

### 17.3 Sezione "Power user" nel digest admin

- `audiobook_app._power_users_data` (provider registrato con `email_service.set_power_users_provider`) legge `activity_YYYY-MM.log` del mese corrente (+ precedente a cavallo del mese) e chiama `user_stats.power_users(paths, since=now-24h, min_jobs=ABM_ADMIN_POWER_USER_JOBS_PER_DAY, quota_table=free_tts_quota.month_table())`.
- Riga per client (max 10): avvii free 24h (di cui riusi), premium 24h, gate/rifiuti 24h, libri completati e avvii nel mese, caratteri del mese con % del limite e job oltre quota, IP distinti 24h, piattaforma, lingue (top 3), fonti "grigie" dedotte dal nome file (`user_stats.grey_source`: z-lib / Anna's Archive / libgen).
- Il blocco e' omesso se non ci sono client sopra soglia, se la soglia e' `0` o in caso di errore.

### 17.4 Operazioni nel business log

| Op | Quando |
|----|--------|
| `QUOTA_BLOCK` | `/api/generate` rifiutato per quota esaurita (nessuna email registrata / nessun ack) |
| `QUOTA_GATE` | job oltre quota avviato dopo il gate email |
| `QUOTA_CAP` | `/api/generate` rifiutato per tetto duro mensile raggiunto (nessun ack lo supera) |
| `QUOTA_ABUSE_KILL` | job in corso ucciso dal verdetto abuso (kill attiva) |
| `QUOTA_ABUSE_BLOCK` | 403 pre-claim per cid bloccato dal verdetto abuso |
| `REUSE` | avvio servito con l'output di un job identico (`run_reuse`) |

### 17.5 Inserto iniziale dei libri gratuiti (`free_intro.py`)

Dal 09/11/2026 (v3.188.0); letto da Gemini 3.8 dal 10/11/2026 (v3.191.0). Ogni libro letto da una voce edge-tts per chi non ha un abbonamento pagato comincia con «Questo libro e' stato generato gratuitamente tramite il servizio audiobook maker punto com. Buon ascolto!» nella lingua del libro (voce standard: la sua locale; Multilingual: `_audit_language` del job). Il pagamento di traduzione od ottimizzazione AI non lo toglie (decisione utente 09/11/2026). Abbonamento letto alla richiesta (`routes_account.current_account_is_subscriber`, in `_stash_voice_options` di `/api/generate` e `/api/optimize`), salvato nel job come `gen_subscriber` e nel descrittore di recovery. M4B/MP3: primo capitolo; ZIP/podcast: primo file `000_audiobook-maker.com.mp3` (l'RSS prende il titolo di un file `000_` dal nome). Testi in `i18n/free_intro.json` (30 lingue: it en es fr de pt nl ru uk pl cs zh ja ko ar hi tr sv da nb fi el ro hu he id vi th ca bg); un'altra lingua esce senza inserto. Sintesi con Gemini 3.8 (`gemini_tts.synthesize`, voce `gemini:flash38:<nome>`, direttiva di lingua di `build_accent_directive`, che per questo conosce anche cs sv da nb fi el hu he ca bg: senza, il ceco usciva letto da slovacco), PCM portato a `_LUFS` e codificato MP3 24 kHz mono 48 kbps come gli MP3 di edge (si concatena con `-c copy`). La lettura edge dell'inserto suonava male (decisione utente 10/11/2026) e non resta come ripiego: senza Gemini (non disponibile, modello indisponibile, errore) il libro esce senza inserto e la lingua resta in pausa `_PAUSA_S`. Voce fissa `VOCE` (Orus) in tutte le lingue (decisione utente 10/11/2026); non entra nella chiave della cache, quindi cambiarla richiede di togliere i file in cache. Cache in `ABM_DATA_DIR/_free_intros/<lingua>-<sha1 di modello e testo>.mp3` (+ `.json` con voce e testo): sintesi solo al primo libro della lingua, poi copia; testo o modello cambiati rigenerano e tolgono il file vecchio della lingua. All'avvio il thread `free-intro-refresh` (`start_refresh`) rifa' subito gli inserti in cache superati: al primo avvio del v3.191.0 tutti quelli letti da edge; se Gemini fallisce il vecchio resta su disco ma non e' piu' usato. Esito nel job: `free_intro = {lang, voice, cached}`.

| Variabile / costante | Default | Descrizione | File | Riga |
|---|---|---|---|---|
| `ABM_FREE_INTRO_ENABLE` | `1` | `0` toglie l'inserto da tutti i libri nuovi e spegne il refresh all'avvio (i test lo spengono in `conftest`). | `free_intro.py` | 69 |
| `MODEL_KEY` | `flash38` | Modello Gemini che legge l'inserto; entra nella chiave della cache, quindi cambiarlo rifa' tutti gli inserti all'avvio. | `free_intro.py` | 50 |
| `VOCE` | `Orus` | Voce Gemini dell'inserto in tutte le lingue (decisione utente 10/11/2026). Non entra nella chiave della cache. | `free_intro.py` | 53 |
| `_MP3_BITRATE` | `48k` | Bitrate dell'MP3 dell'inserto, come gli MP3 di edge. | `free_intro.py` | 55 |
| `_LUFS` / `_GAIN_MAX_DB` | `-20.0` / `12.0` | Loudness dell'inserto, quella delle voci edge (misurate fra -20,0 e -21,2 LUFS; Gemini esce 1-4 LU piu' forte), e correzione massima. | `free_intro.py` | 59 |
| `_TENTATIVI` | `2` | `max_attempts` di `gemini_tts.synthesize` per un inserto. | `free_intro.py` | 61 |
| `_PAUSA_S` | `600` | Secondi senza nuove sintesi per una lingua dopo una fallita: un guasto di Gemini non aggiunge una chiamata a ogni libro. | `free_intro.py` | 62 |
| `CHAPTER_TITLE` / `FILE_NAME` | `audiobook-maker.com` / `000_audiobook-maker.com.mp3` | Titolo del capitolo M4B e dell'episodio, nome del file nello ZIP. | `free_intro.py` | 45 |
| `CACHE_DIRNAME` | `_free_intros` | Cartella della cache nel data dir; il `_` la tiene fuori da `cleanup._is_job_dir`. Scrittura con `fileio.atomic_produce`: un MP3 a meta' non entra mai in cache. | `free_intro.py` | 47 |

### 17.6 Frase di chiusura di ogni libro (`book_outro.py`)

Dal 21/12/2026 (v3.239.0). Ogni audiolibro, gratuito o PREMIUM, ZIP compreso, finisce con «Hai ascoltato <titolo> di <autore>, generato con audiobook maker punto com. Visita il nostro sito per generare i tuoi audiolibri preferiti.» nella lingua di lettura (`_audit_language`, poi la locale della voce). Testi in `i18n/book_outro.json` (`with_author` / `no_author`, stesse 30 lingue dell'inserto gratuito); un'altra lingua esce senza frase (decisione utente 21/12/2026: niente traduzione LLM). Grafie per motore in `spoken.<motore>` della lingua (22/12/2026): Edge in italiano legge «òdio buk mèiker punto com..» perche' storpiava «audiobook maker» e non faceva pausa dopo «com.» (col secondo punto 0,9 s, misurati su Elsa, Isabella, Diego e Giuseppe Multilingual); In spagnolo Edge legge «ódiobuk méiker» e in francese «odio bouk mékeur» (scelta dell'utente dopo l'ascolto, 22/12/2026). Il secondo punto c'e' per Edge in tutte le lingue in cui la frase ha un punto dopo «com» (in thailandese una lineetta, pausa di 0,4 s); in zh ja ko hi tr fi hu la frase prosegue dopo «com» e la pausa c'e' gia' a fine frase; gli altri motori leggono il testo normale. Autore assente o segnaposto (`Sconosciuto`, `Unknown`, ...) → variante senza autore; titolo assente → niente frase. Nessun audio in cache: `generation_engine._outro_blocks` aggiunge un capitolo in fondo al piano (`_plan_chunks` con gli stessi parametri, titolo `synthetic_title` non letto, blocchi marcati `outro`), quindi la legge lo stesso motore con la stessa voce, velocita', stile, emozione e accento del libro, dopo i `CHAPTER_SILENCE_SEC` (3 s) di silenzio d'inizio capitolo. L'assemblaggio la incolla all'ultimo capitolo: M4B senza capitolo in piu', ZIP/podcast dentro l'MP3 dell'ultimo capitolo (decisione utente 21/12/2026). I suoi caratteri non entrano nel prezzo (calcolato sul piano del libro) ma entrano in `total_chars` e nei costi reali del job. Solo se il libro generato comprende piu' della meta' dei capitoli del libro intero **e** il suo ultimo capitolo (`covers_book`, decisioni utente 21/12/2026): chi genera un capitolo alla volta, magari cambiando voce, non sente la frase in coda a ogni pezzo, e un libro generato a pezzi la sente solo sulla fine vera. Capitoli e indice dell'ultimo del libro intero da `book_shape`: `job["info"]` (la selezione e' una copia), salvati nel descrittore di recovery come `book_chapters_total` / `book_last_chapter` perche' il recovery rimette nel job la sola selezione; descrittore vecchio su `.abm` o traduzione adottata → totale ignoto → niente frase (nel dubbio una volta di meno). Esito nel job: `book_outro = {lang, chars}`.

| Nome | Default | Effetto | File | Riga |
|---|---|---|---|---|
| `book_outro` (campo di `/api/generate` e `/api/optimize`) | assente | Solo fuori produzione (catalogo gratuito, `declare`): `{"title", "author"}` = i capitoli scelti sono il libro intero, coi nomi della scheda al posto di quelli dell'EPUB; `false` = niente frase. | `book_outro.py` | 55 |
| `ABM_BOOK_OUTRO_ENABLE` | `1` | `0` toglie la frase dai libri nuovi (i test la spengono in `conftest`). | `book_outro.py` | 44 |
| `CHAPTER_TITLE` | `audiobook-maker.com` | Titolo del capitolo della frase nel piano (mai letto, mai nei metadati). | `book_outro.py` | 30 |
| `_PLACEHOLDERS` | `sconosciuto`, `unknown`, `anonimo`, `anonymous` | Autori/titoli dei parser che non si leggono. | `book_outro.py` | 39 |
| `_MAX_FIELD_CHARS` | `200` | Titolo o autore piu' lungo tagliato a parola intera. | `book_outro.py` | 41 |

---

## 18. Moderazione anti-abuso della quota voci standard (`abuse_watch.py`)

Design: `docs/superpowers/specs/2026-09-03-quota-containment-design.md`. Dossier
comportamentale per gruppo (IP /24 hashato con `ABM_IP_SALT`, fallback cid) in
`ABM_DATA_DIR/_abuse_dossiers.json` (retention 60 giorni). Segnali: S1 quota
esaurita, S2 ≥2 cid, S3 ≥`ABM_ABUSE_GATE_DAILY` QUOTA_GATE/24h, S4
≥`ABM_ABUSE_CHARS_DAILY` caratteri/24h. Il giudizio si apre a punteggio ≥2, dove
S4 pesa `ABM_ABUSE_S4_WEIGHT` (default 2) e gli altri 1: **S4 da solo apre il
giudizio**, perché un cid nuovo su un IP mai visto azzera S1, S2 e S3 insieme e
chi ruota IP resterebbe altrimenti invisibile. Superata la soglia il giudizio passa per due
motori in cascata: prima i **giudizi tipizzati** (`semantic_judge`, § 20.3),
poi — solo se quelli non rispondono — il **giudice LLM DeepSeek** (client di
`generation_engine`, timeout 20s, 1 retry). Entrambi fail-open: se tacciono
tutti e due, nessun verdetto. Kill in corsa e 403 pre-claim solo con
`verdict=abuse ∧ confidence ≥ soglia ∧ cid nello scope ∧ job non pagato ∧ voce
standard`. Op di log: `QUOTA_ABUSE_KILL`, `QUOTA_ABUSE_BLOCK`. Ripristino:
`POST /admin/api/abuse/clear/<gruppo>` (header `X-Admin-Token`).

**Guardia di evasione** (`abuse_watch._evasion_features`, applicata in
`set_verdict`): S2 e S4 misurano *volume*, non evasione — un lettore che
converte la propria bibliografia produce caratteri quanto un harvester.
Il verdetto `abuse` viene declassato a `inconclusive` (nessun blocco, gruppo
comunque sotto osservazione) se manca **ogni** traccia di evasione. Dal
14/09/2026 la traccia è la **rotazione di identità**
(`identity_rotation`), non il contatore del gate: superare il gate è l'uso
previsto del gate, cioè consegnare un'email; ad aggirarlo è cambiare
l'identità con cui lo si supera. C'è rotazione quando vale almeno una fra:

- almeno un cid nato entro `_REACTIVE_WINDOW_SEC` (48 h) dopo l'ultimo
  blocco/kill del gruppo (rotazione reattiva, dove come «blocco» conta anche
  il primo `quota_gate`/`quota_block`). Oltre la finestra il blocco non spiega
  più il cookie nuovo: il 06/10/2026 un gruppo con una sola email è stato
  bloccato per un cookie nato nove giorni dopo la quota esaurita di settembre,
  con la quota di ottobre ancora a metà (`_reactive_birth`, usata anche da
  `_born_after_last_block`);
- almeno `_DISPOSABLE_MIN` (2) cid *usa-e-getta*, cioè vissuti meno di
  `_DISPOSABLE_LIFE_SEC` (2 h) e fermi da oltre `_DISPOSABLE_IDLE_SEC` (6 h)
  — è la rotazione preventiva, che elude il gate senza mai toccarlo;
- più di `_STABLE_MAX_EMAILS` (1) email distinte sul gruppo — evadere il
  gate in serie costringe a registrarne di nuove;
- almeno `_ROTATION_MIN_CIDS` (4) cid con vita mediana sotto
  `_ROTATION_MAX_MEDIAN_LIFE_SEC` (24 h) — rotazione lenta, che vive troppo
  a lungo per finire fra gli usa-e-getta.

Senza rotazione il gruppo ha `stable_identity` vero e non è bloccabile, per
quanti gate abbia superato e per quanto volume abbia generato (caso ellehome
del 14/09/2026: 11 libri in 20 giorni, un IP, un cookie longevo, una sola
email, otto `QUOTA_GATE` — bastava il contatore a far cadere la garanzia).
`quota_gate_ever` falso resta una garanzia a sé: chi non ha mai raggiunto il
limite non ha nulla da aggirare.

Un gruppo ripristinato da console porta `cleared_ts`: entro
`_CLEARED_WINDOW_SEC` (30 giorni) può tornare `abuse` solo con confidenza
≥ `_CLEARED_MIN_CONF` (0.95), perché i contatori del dossier sopravvivono al
ripristino e lo rimanderebbero altrimenti in blocco al primo rigiudizio.
Le stesse feature entrano nel payload del giudice (blocco `group` di
`build_prompt`) con una regola esplicita nel `SYSTEM_PROMPT`.

**Copertura dello scope `group`** (`abuse_watch._covered_by_group_scope`):
`set_verdict` congela la lista dei cid attivi al momento del giudizio, quindi
un cookie comparso *dopo* resterebbe fuori per sempre anche con
`scope="group"`, cioè proprio quando il giudice ha stabilito che dietro il
gruppo c'è un attore solo. Un cid il cui primo evento nel dossier è successivo
al verdetto viene quindi bloccato **senza rigiudizio**: è la rotazione che ha
motivato la condanna, l'LLM non ha nulla di nuovo da valutare. Restano fuori i
cid preesistenti e inattivi (l'esclusione voluta di `_GROUP_SCOPE_ACTIVE_SEC`,
vicini di NAT) e i cid mai visti, privi di `first_ts`: chi arriva su quel /24
senza precedenti nel dossier non è rotazione dimostrata. Con `scope="cids"` il
rigiudizio resta, perché il giudice non si è pronunciato sull'intero gruppo.
Motivo: il 07/09/2026 un gruppo in rotazione ha innescato cinque giudizi
identici in 72 minuti, tre dei quali su cookie creati pochi secondi prima.

**Cid che innesca il giudizio** (`abuse_watch.set_verdict`, ramo `scope="cids"`):
il giudice guarda le feature storiche e nomina il cookie con più volume, che
dopo una rotazione è quello **abbandonato**; a generare è il cookie nuovo. Il
cid che ha innescato il giudizio viene quindi aggiunto allo scope, ma solo se
è nato dopo l'ultimo blocco del gruppo (`_born_after_last_block`, lo stesso
criterio di `cids_born_after_last_block`): chi era già su quel /24 prima del
blocco è un vicino di NAT e resta fuori. La guardia di evasione viene prima,
quindi un `abuse` declassato a `inconclusive` non allarga nulla. Motivo: il
07/09/2026 un gruppo ha ruotato da app a web, si è visto condannare il cookie
vecchio e ha completato il libro con quello nuovo.

**Il verdetto segue il cid** (`abuse_watch.is_blocked`, dalla v3.154.8): oltre al
gruppo corrente, un cid nella **lista** (`cids`) di un verdetto `abuse` valido e
sopra soglia di **qualunque** altro gruppo viene rifiutato con 403
(`_blocks_cid(..., group_scope=False)`): cambiare rete o VPN non lo libera. Fuori
dal gruppo di origine non vale invece l'estensione `scope=group` ai cid arrivati
dopo il verdetto (`_covered_by_group_scope`): su una CGNAT mobile puo' essere un
vicino capitato su quel /24, che verrebbe fermato ovunque per tutto il TTL del
verdetto. Quei cid restano fermi sul gruppo condannato e li contengono quota e
cap per email. L'email non si segue, di proposito: quella del gate non e'
verificata e chi la scrive potrebbe far bloccare altri. Le kill in corsa
(`_abuse_apply_verdict`) restano limitate al gruppo giudicato. Motivo: il
25/10/2026 un cid condannato sul suo /24 ha generato un libro intero da un'altra
rete giudicata `clean`.

**Cid con sessione** (`account_email` nella nota, `bucket["account"]`,
`_account_device`): un cid che ha toccato la quota **solo** da loggato e' un
dispositivo dell'account, non un cookie nuovo. Non conta per
`_born_after_last_block` ne' per i segnali di rotazione (nascita dopo il blocco,
usa-e-getta, vite brevi); la sua email entra fra le `emails` del gruppo, cosi' un
secondo account resta `identity_rotation`. Basta un `generate`, `quota_gate` o
`quota_block` senza sessione (`bucket["anon"]`) per perdere l'esenzione per
sempre: altrimenti cookie nuovo, login, job minuscolo e logout darebbero un cid
che genera anonimo sulla quota del cookie senza contare come rotazione. Le
note `email` non tolgono l'esenzione. Al giudice arriva solo `signed_in` per
cid, mai l'indirizzo. Motivo: il ticket del 25/10/2026, dove il secondo
dispositivo dello stesso account risultava «nato dopo il blocco».

**Finestra fra due giudizi** (`_JUDGE_COOLDOWN_SEC`, 300 s): con un verdetto
valido più recente della finestra, `needs_judgement` risponde sempre `False`.
Due job dello stesso gruppo arrivati a pochi secondi l'uno dall'altro
pagavano due chiamate LLM per lo stesso esito — fra il 07 e l'08/09/2026 sei
volte su trentacinque giudizi, due delle quali a due e tre secondi di
distanza. Il dedup della coda (`_queued`) non bastava, perché si chiude a fine
giudizio e la chiamata al giudice può durare meno di tre secondi. Costo: al
più cinque minuti di ritardo sul blocco di un cid che il verdetto non copriva.
Motivo: il 06/09/2026 un utente reale (13 libri in 4 giorni, 2 cid stabili,
modalità batch/email, zero `QUOTA_GATE` in assoluto) è stato bloccato perché
il giudice vedeva solo volume e conteggio cid.

| Variabile | Descrizione | Default | Sorgente |
|---|---|---|---|
| `ABM_ABUSE_KILL_ENABLE` | Interruttore di kill e 403 (`0` = solo giudizio in log e digest). Richiede anche `ABM_ADMIN_EMAIL` non vuoto. Al primo avvio con `1` i verdetti maturati in osservazione vengono azzerati. | `0` | `abuse_watch.kill_enabled` |
| `ABM_ABUSE_LLM_CONFIDENCE` | Soglia minima di confidenza del verdetto per kill e 403. Il giudice emette solo 0.60 (inconclusive) e 0.85/0.90/0.95 (abuse): a `0.9` metà dei veri positivi veniva scartata. | `0.85` | `abuse_watch.confidence_threshold` |
| `ABM_ABUSE_MIN_EVASION` | Probabilità di evasione da cui in su il verdetto tipizzato è `abuse` (motore 1). La `confidence` del verdetto è la probabilità stessa, calibrata, quindi qui la soglia taglia davvero — a differenza di `ABM_ABUSE_LLM_CONFIDENCE`, che filtra un valore autodichiarato dal modello. | `0.80` | `abuse_watch.min_evasion` |
| `ABM_ABUSE_MAX_CLEAN` | Probabilità sotto cui il verdetto tipizzato è `clean`. Fra `MAX_CLEAN` e `MIN_EVASION` il verdetto è `inconclusive` con `confidence` 0: la banda di incertezza non può abilitare la kill per nessun valore di `ABM_ABUSE_LLM_CONFIDENCE`. | `0.20` | `abuse_watch.max_clean` |
| `ABM_ABUSE_MIN_CID` | Probabilità minima perché un singolo cid entri nello scope di un `abuse` tipizzato. Un `abuse` con scope `cids` e nessun cid sopra soglia degrada a `inconclusive`: non è azionabile. | `0.70` | `abuse_watch.min_cid` |
| `ABM_ABUSE_KEEP_HOURS` | Conservazione della work_dir (chunk inclusi) dei job uccisi, per il ripristino con riuso chunk. Floor 1. | `24` | `abuse_watch.keep_hours` |
| `ABM_ABUSE_GATE_DAILY` | Soglia `QUOTA_GATE`/24h del segnale S3. Floor 1. | `5` | `abuse_watch._gate_daily` |
| `ABM_ABUSE_CHARS_DAILY` | Soglia caratteri/24h del segnale S4 (quota mensile / 4). Floor 1. | `2500000` | `abuse_watch._chars_daily` |
| `ABM_ABUSE_S4_WEIGHT` | Peso di S4 nel punteggio che apre il giudizio (soglia 2). A `2` il solo volume basta ad aprire il giudizio — non a decidere: la decisione resta all'LLM. A `1` si torna al criterio «due segnali distinti». Floor 1. | `2` | `abuse_watch._s4_weight` |
| `ABM_ABUSE_VERDICT_TTL_DAYS` | Validità del verdetto persistito. Con kill spenta è forzata a 1 giorno. Floor 1. | `14` | `abuse_watch.verdict_ttl_sec` |
| `ABM_ABUSE_MAX_CIDS_PER_GROUP` | Cap dei cid tracciati per gruppo nel dossier: oltre soglia, evict dei meno attivi di recente (per `last_ts`), mai del cid corrente. Floor 2. | `25` | `abuse_watch._max_cids_per_group` |

---

## 19. Account opzionale e storico (`db.py`, `accounts.py`, `account_page.py`)

Login senza password: magic link `/auth/<token>` + codice a 6 cifre nella stessa email (`i18n/account_emails.json`). Sessione in cookie `abm_session` (HttpOnly, Secure se `ABM_BASE_URL` è https, SameSite=Lax, 90 giorni rolling) o `Authorization: Bearer` (app mobile, con `X-ABM-Cid`). Stato in **SQLite** `ABM_DATA_DIR/abm.db` (WAL, connessione singola, migrazioni per nome): tabelle `accounts`, `auth_codes`, `sessions`, `account_jobs`.

| Costante | Valore | File |
|----------|--------|------|
| Rate limit richiesta codice per IP | 5/min, 30/h (`_ip_rl_check("auth_request")`) → 429 | `audiobook_app.py` |
| Rate limit richiesta codice per email | 3 ogni 10 min (risposta neutra `{ok:true}`) | `accounts.py` |
| Hash di token e codice in DB | sha256; token 32 byte urlsafe | `accounts.py` |
| Rinnovo sessione | se `now - last_seen_at > 3600` | `accounts.py` |
| Storico per pagina | `_ACCT_PER_PAGE = 50` | `audiobook_app.py` |
| Tetto di attesa del POST `/api/account/free_plan` dalla proposta del piano gratuito | `_ACCT_FP_TIMEOUT_MS = 15000`: oltre, l'attesa si interrompe, il modale si chiude senza registrare nulla (toast d'errore solo se l'utente aveva scelto "attiva") e la proposta torna al prossimo accesso | `static/js/app/*.js` |
| Quota del piano gratuito, ripiego del client | `_ACCT_FREE_QUOTA_DEFAULT = 512*1048576`: solo ripiego difensivo se la risposta di `/api/auth/me` o del login non porta `free_quota_bytes`; il valore vero arriva dal server (`accounts.plan_quota_bytes(PLAN_FREE)`, cioe' `ABM_PLAN_FREE_MB`), anche per gli anonimi. Con quota 0 l'invito a fine generazione non compare | `static/js/app/*.js` |
| Fumetto sotto l'icona account | Anonimi: invito ad accedere al massimo una volta al giorno (`_ACCT_NUDGE_KEY = 'abm_acct_nudge_day'`). Loggati con `free_nudge` (proposta del piano gratuito rifiutata o consenso ritirato, nessun regalo attivo, quota gratuita > 0): promemoria al massimo ogni `_ACCT_FREE_NUDGE_DAYS = 7` giorni di calendario locale (`_ACCT_FREE_NUDGE_KEY = 'abm_free_nudge_day'`), contati anche dall'ultima apertura della proposta; il clic apre la proposta, non attiva nulla. Loggati con `archive_nudge` (`near_full`/`full`, §19.1) e senza `free_nudge`: «libreria quasi piena / piena», stessa cadenza di 7 giorni su una data sua (`_ACCT_ARCHIVE_NUDGE_KEY = 'abm_archive_nudge_day'`), il clic porta a `/account#abbonamento`. Tutti si chiudono da soli dopo 20 s; con localStorage bloccato non compaiono | `static/js/app/*.js` |
| Manutenzione | prima a 300 s dal boot, poi ogni 6 h: purge + `abm.db.bak` + copia su R2 `accounts/abm-YYYY-MM-DD.db` (14 conservate) | `audiobook_app.py` |
| Adozione retroattiva | solo `_payments.json` (email+job_id) e `_voice_clones.json` (`owner_email`), alla creazione dell'account | `accounts.py` |
| Notifica forzata | con sessione attiva ogni job (generate/optimize/translate) è in modalità email sull'indirizzo dell'account, esente da heartbeat; `/api/register_email` con altra email → 409 `logged_in_email_forced` | `audiobook_app.py` |
| Log activity | `ACCOUNT_LOGIN`, `ACCOUNT_LOGOUT`, `ACCOUNT_LOGOUT_ALL`, `ACCOUNT_DELETE`, `ACCOUNT_ADOPT` con sid `acct-<hash8>`, mai l'email in chiaro | `audiobook_app.py` |

### 19.1 Abbonamenti mensili (`subscriptions.py`, `billing_paypal.py`, `routes_subscriptions.py`)

Abbonamenti `sub_5`/`sub_10`/`sub_50` con PayPal Subscriptions (`sub_50` dalla v3.245.0; fase 2a, v3.158.0; cambi di piano, email, console admin e momenti di proposta nella fase 2b). Spazio cloud = quota del piano (`ABM_PLAN_SUB5_GB`/`ABM_PLAN_SUB10_GB`/`ABM_PLAN_SUB50_GB`, §19), voucher mensile legato all'account a ogni pagamento confermato. Tabelle `subscriptions`, `subscription_events`, `subscription_payments` in `abm.db` (migrazioni `subscriptions_v1` e `subscriptions_v2`: `replaces`/`replaced_by`/`start_at`/`change_kind` sulle righe, `voucher_due_at`/`kind` sui pagamenti). Webhook `POST /api/billing/paypal/webhook` (unico percorso esente da CSRF); riconciliazione `subscriptions.sweep` nel loop di cleanup. Setup dei plan: `python -m billing_paypal setup`.

**Stati di una riga** (`subscriptions.py:47`): vive (`LIVE`) `activating`, `active`, `past_due`, `cancelled` (al piu' una per account); prossime (`NEXT`) `switching` (passaggio a un piano piu' grande pagato all'approvazione) e `scheduled` (passaggio a uno piu' piccolo o ripresa, parte a fine periodo) (al piu' una per account); chiuse (`CLOSED`) `ended`, `abandoned`, `replaced` (sostituita da un passaggio, cancellata presso PayPal). Indici unici parziali `ux_subscriptions_one_live` e `ux_subscriptions_one_next`.

**Meccanica dei cambi** (verificata in sandbox il 26/10/2026, `_change_shape` a `subscriptions.py:432`): passaggio a un piano piu' grande (ordine di `accounts.SPACE_PLANS`) = nuovo abbonamento con `setup_fee` pari al canone del piano nuovo addebitata all'approvazione e `start_time` un mese dopo la fine del periodo in corso; il pagamento della fee copre da `period_end` a `start_at` e il suo voucher si emette a `period_end` (`voucher_due_at`); lo spazio nuovo vale subito. Passaggio a un piano piu' piccolo e ripresa dopo la disdetta = abbonamento `scheduled` con `start_time` a fine periodo (almeno un'ora da ora), nessun addebito oggi; all'approvazione la riga vecchia si cancella presso PayPal (motivo `plan_change`) e il piano resta ponte fino al primo pagamento. PayPal porta l'addebito alle 10:00 UTC del giorno indicato; `revise` richiede comunque una nuova approvazione, quindi non si usa.

| Variabile / costante | Default | Significato | File:riga |
|---|---|---|---|
| `ABM_SUBSCRIPTIONS_ENABLE` | `0` | Interruttore della vendita: spento, nessun pulsante e `checkout` 404. Webhook e riconciliazione lavorano comunque sugli abbonamenti esistenti. Serve anche `billing_paypal.available()` (credenziali, webhook e almeno un plan configurati). | `subscriptions.py:182` |
| `ABM_PAYPAL_PLAN_SUB5` / `ABM_PAYPAL_PLAN_SUB10` / `ABM_PAYPAL_PLAN_SUB50` | `""` | Id dei plan PayPal (`P-…`) creati da `python -m billing_paypal setup` (crea solo i mancanti, sotto lo stesso product), diversi fra sandbox e live. Un piano senza id non e' in vendita (`billing_paypal.sells`, `subscriptions.plans_for_sale`) e non ferma gli altri. | `billing_paypal.py:30` |
| `ABM_PAYPAL_WEBHOOK_ID` | `""` | Id del webhook registrato nel pannello PayPal: senza, la firma non si verifica e ogni webhook e' 400. | `billing_paypal.py:286` |
| `ABM_SUB5_PRICE_EUR` / `ABM_SUB10_PRICE_EUR` / `ABM_SUB50_PRICE_EUR` | `5` / `10` / `20` (floor 0,5) | Canone mensile mostrato all'utente e usato dal setup dei plan; un pagamento di importo diverso si accetta con email admin `amount_mismatch`. | `subscriptions.py:121` |
| `ABM_SUB5_VOUCHER_EUR` / `ABM_SUB10_VOUCHER_EUR` / `ABM_SUB50_VOUCHER_EUR` | `5` / `10` / `20` | Importo del voucher emesso a ogni periodo pagato (`kind="subscription"`, servizi `VOUCHER_DEFAULT_SERVICES`, spendibile solo dall'account). Le schede lo mettono in evidenza come «buono PREMIUM»; i popup di conferma e le email del buono dicono «comprende solo: voci PREMIUM dei modelli {model} …» con `subscriptions.VOUCHER_MODELS` («ABM TTS, ABM TTS (batch)», `status_for` → `voucher_model`): se cambiano i servizi del buono va cambiato anche quel testo (`sub_voucher_scope`, `subscription_voucher_scope`). | `subscriptions.py:150` |
| `ABM_SUB_VOUCHER_DAYS` | `30` (floor 1) | Validita' del voucher dall'emissione; nessun riporto. | `subscriptions.py:164` |
| `ABM_SUB_PAST_DUE_DAYS` | `10` (floor 0) | Grazia oltre la fine del periodo mentre PayPal ritenta un rinnovo fallito (2 tentativi a 5 giorni, `payment_failure_threshold=1`); con la disdetta chiesta non si applica. | `subscriptions.py:160` |
| `ABM_SUB_RECONCILE_SEC` | `60` (floor 60) | Intervallo minimo fra due giri di riconciliazione (stato remoto, pagamenti e rimborsi persi, disdette da confermare, voucher non emessi). Ogni giro guarda solo le righe con `next_check_at` scaduto: attive al piu' una volta al giorno, in attivazione ogni minuto nella prima ora. Era 900 prima del collaudo sandbox del 26/10/2026, che ha mostrato l'attivazione ferma 10 minuti senza webhook. | `subscriptions.py:172` |
| `ACTIVATING_RECHECK_SEC` / `ACTIVATING_FAST_SEC` | `60` / `3600` | Un abbonamento approvato ma senza pagamento elencato si ricontrolla ogni minuto per un'ora dall'approvazione, poi ogni 10 minuti: PayPal elenca la transazione qualche secondo dopo il ritorno dal checkout. | `subscriptions.py:129` |
| `POKE_MIN_SEC` | `15` | `GET /api/subscription` (polling della pagina in attesa, ogni 5 s per 2 minuti) ricontrolla subito presso PayPal un abbonamento in attivazione, al piu' ogni 15 s per riga (`subscriptions.poke`). | `subscriptions.py:131` |
| `ABM_SUB_CHECKOUT_TTL_SEC` | `10800` (floor 600) | Un checkout non approvato entro questo tempo diventa `abandoned` (misura dell'attrito); il link vecchio resta sorvegliato 7 giorni (`ABANDONED_WATCH_SEC`) e un pagamento tardivo si rimborsa. | `subscriptions.py:168` |
| `SWEEP_BATCH` | `50` | Righe controllate per giro di riconciliazione. | `subscriptions.py:123` |
| `SUB_TERMS_VERSION` | `"2026-10-23"` | Versione delle condizioni accettate al checkout (registrata sulla riga con `withdrawal_waived_at`). | `subscriptions.py:41` |
| `ABM_SUB_VOUCHER_REMIND_DAYS` | `5` (floor 0; `0` = nessun promemoria) | Email di promemoria per un buono dell'abbonamento ancora con saldo che scade entro questi giorni: una per buono (`reminded_at` sul voucher, annotato anche se l'invio fallisce), al piu' una volta al giorno. | `subscriptions.py:1022` |
| `REMINDERS_PER_SWEEP` | `20` | Promemoria inviati al massimo per giro giornaliero; gli altri al giorno dopo. | `subscriptions.py:1012` |
| `ABM_SUB_PROMO_MAX_EUR` | `10` (floor 0; `0` = riga spenta) | Tetto dell'importo sotto cui il modale di pagamento di un loggato senza abbonamento mostra «con l'abbonamento questo libro sarebbe coperto dal buono del mese» (`/api/auth/me` → `sub_promo = {max_eur, services}`, None con la vendita spenta). Solo servizi del buono mensile (`VOUCHER_DEFAULT_SERVICES`: ottimizzazione, traduzione, voci VoxCPM; non le voci clonate), mai a generazione in corso, mai agli anonimi. | `subscriptions.py:1153`, `static/js/app/*.js` |
| Soglie della libreria piena | `near_full` da `ARCHIVE_NEAR_FULL_PCT` (`80`) di `fill_pct`, `full` dal 100% (`archive_status` → `fill_pct`, percentuale a un decimale); mai sul piano in vendita piu' grande (o oltre) ne' con la vendita spenta. L'Area personale mostra la barra in colore d'avviso dall'80% e l'avviso sopra le schede dei piani; la SPA il fumetto (§19). | `subscriptions.py:1223`, `account_page.py:443` |
| Email «libreria quasi piena» | `ARCHIVE_NEAR_FULL_PCT = 80`, `ARCHIVE_WARN_REARM_PCT = 70`, `ARCHIVE_WARN_INTERVAL_SEC = 300`, `ARCHIVE_WARN_PER_SWEEP = 20`, stati `ARCHIVE_WARN_STATUSES` (`active`, `past_due`) | Dentro `sweep`, al piu' ogni 5 minuti, una email nella lingua dell'account (`subscription_space_*` in `i18n/account_emails.json`) a chi ha la libreria oltre l'80% della quota: abbonati senza disdetta chiesta e utenti del piano gratuito (consenso dato, nessun piano pagato o regalato, nessun abbonamento in attivazione); mai ai regalati ne' a chi e' gia' in tolleranza (`archive_over_since`: li' parte l'avviso di rimozione). Conta lo stato, non il passaggio della soglia: al primo giro la riceve anche chi era gia' oltre. Dice le conseguenze dello spazio esaurito e propone al gratuito il piano piu' piccolo, all'abbonato il primo piu' grande del suo con la regola del popup (`_space_offer`); niente proposta sul 10 GB, con il rinnovo non riuscito o la vendita spenta: resta l'invito a liberare spazio. Una per account e piano (`accounts.space_warned_at`/`space_warned_plan`, migrazione `accounts_space_warn_v1`, annotata anche se l'invio fallisce), riarmata sotto il 70% o quando cambia il piano in vigore; con un passaggio di piano in corso si aspetta. Lettura in una query (`accounts.archive_fill_rows`). Log `SUB_SPACE_WARN:free\|sub:offer\|cleanup`. | `subscriptions.py:1082`, `accounts.py:1221`, `email_service.py:1038` |
| `account_jobs.archive_skipped_at` | migrazione `account_jobs_archive_skip_v1` | Annotato da `_archive_sweep` quando un job concluso non entra per quota (una volta; `mark_archived` lo azzera); l'Area personale mostra sulla riga «non salvato nella libreria: spazio esaurito» con il link ai piani. Nessuna email per il singolo job (ad abbonati e gratuiti arriva prima l'email «libreria quasi piena»). | `accounts.py:1281`, `cleanup.py:924` |
| Rate limit checkout e cambio di piano | 10/min, 30/h per IP (`sub_checkout`, condiviso da `/api/subscription/checkout` e `/api/subscription/change`) | | `routes_subscriptions.py` |
| Rate limit webhook | 120/min, 3000/h per IP (`paypal_webhook`) | | `routes_subscriptions.py` |
| Console admin, tab Utenti | `GET /admin/api/accounts/subscription?id=<account>` (righe, pagamenti, eventi), `POST /admin/api/subscriptions/refund` (`{sub_id, payment_id, end_now}`: rimborso presso PayPal, revoca del buono e, con `end_now`, fine immediata del piano), `POST /admin/api/subscriptions/cancel_now`; `accounts_audit` aggiunge `sub_status` per record e `subscriptions` (aggregati: vivi per piano, checkout avviati e abbandonati negli ultimi 30 giorni); `sub=live` tiene solo gli account con un abbonamento vivo (`subscriptions.live_account_ids` → `accounts.admin_list(account_ids=…)`), il filtro della casella «Abbonamenti vivi». | `routes_admin_audit.py`, `subscriptions.py:1384` |

---

## 20. Giudizi semantici tipizzati (`semantic_judge.py`)

Modulo **foglia** (stdlib + `typesafe-sdk`, nessun import dal progetto) che incapsula il servizio di giudizi tipizzati: una richiesta porta piu' domande indipendenti sullo stesso stato, che girano in parallelo lato servizio, e la risposta e' gia' tipizzata — niente parser JSON scritto a mano e niente soglia di severita' nascosta dentro un prompt.

**Invariante di fail-open**: `ask()` non solleva mai e ritorna `None` quando il servizio non e' configurato, e' spento dal kill-switch, non risponde o risponde in modo incompleto. `None` significa **"nessun giudizio"**, mai "approvato": ogni chiamante ripiega sul motore che aveva prima. Disattivare la chiave riporta il comportamento dell'app esattamente a quello precedente all'introduzione del modulo.

| Costante | Valore | Note |
|----------|--------|------|
| `_DEFAULT_TIMEOUT` | `15.0` s | override `ABM_TYPESAFE_TIMEOUT` |
| `_DEFAULT_RETRIES` | `1` | override `ABM_TYPESAFE_RETRIES`; il backoff e' quello della `RetryPolicy` dell'SDK |
| client | singolo, in cache, ricreato solo se la chiave cambia | `reset()` lo scarta (rotazione chiave / test) |
| `last_error()` | `(timestamp, messaggio)` dell'ultimo errore | per la console admin |
| `sdk_import_error()` | messaggio dell'import fallito, vuoto se ok | l'app si avvia anche senza SDK installato |

**Come si legge lo stato reale.** Le `ABM_*` stanno nell'unit systemd e la shell ssh non le eredita, quindi l'unico posto dove verificarle e' il log di avvio. Due righe, subito dopo quella dell'anti-abuso:

```
[startup] Giudizi semantici: on (timeout 15s)
[startup] Modi dei giudizi: sezioni=observe*, output=on, lingua-voce=on, trascrizione=observe*, traduzione=on (* = inerte, il canale e' spento; solo `on` agisce, `observe` misura e basta)
```

La prima riga e' il **canale** (SDK, chiave, kill-switch); con `off` ne dice il motivo. La seconda e' il modo di ogni punto: la chiave da sola non fa agire nessuno, perche' il default e' `observe` ovunque. L'asterisco segnala il caso che altrimenti si legge male — modo `on` ma canale spento, cioe' nessun giudizio nonostante la configurazione dica di si'.

### 20.1 Moderazione commenti community (`community_moderator.py`)

`validate()` ha tre step, in ordine:

1. `_has_url()` — deterministico e gratuito, invariato: un commento con link o email cade qui, senza costo.
2. **Giudizi tipizzati** — cinque domande indipendenti (`spam`, `profanity`, `threat`, `sexual`, `gibberish`) in una sola richiesta, ognuna con la sua soglia `ABM_MODERATION_MIN_*`. Sopra soglia vince il motivo che la supera **di piu'**, e quel motivo finisce in `reason`: l'admin legge perche' un commento e' caduto, non piu' sempre `"spam"`.
3. **Ripiego LLM** — il prompt e il parser JSON preesistenti (`_MODERATION_SYSTEM_PROMPT`, 3 tentativi con backoff `1/2/4` s), usati quando lo step 2 non ha dato un giudizio.

Se entrambi i motori tacciono il commento passa marcato `unvalidated`, come prima.

Valori di `reason`: `url`, `spam`, `profanity`, `threat`, `sexual`, `gibberish`, `llm_error`, `ok`.

### 20.2 Controllo lingua delle traduzioni community (`community_translator.py`)

`_looks_untranslated()` riconosce solo la copia **identica** dell'originale, e con `source_lang` vuoto si spegne del tutto. Il giudizio semantico copre i due buchi:

| Costante | Valore | Perche' |
|----------|--------|---------|
| `_LANG_CHECK_MIN_CHARS` | `25` | sotto, la lingua non e' determinabile («top!», «👌»): lo slot non viene nemmeno chiesto |
| `_LANG_DROP_BELOW` | `0.25` | si scarta solo il caso netto: uno slot vuoto costa all'utente una lingua |
| `_SRC_OVERRIDE_CONF` | `0.80` | confidence minima per sovrascrivere il `source_lang` dichiarato; se manca, la `Choice` lo riempie senza soglia |

Una `Choice` sulla lingua del testo sorgente piu' una `Noul` per ogni slot abbastanza lungo, tutte nella stessa richiesta. Gli slot sotto `_LANG_DROP_BELOW` vengono svuotati e ripescati da `_retry_missing_slots()`; poiche' quel retry verifica solo con il confronto esatto, gli slot **riempiti dal retry** passano una seconda volta dal giudizio (`only=refilled`), altrimenti il testo nella lingua sbagliata rientrerebbe dalla finestra.

### 20.3 Giudizio anti-abuso della quota (`abuse_watch.py`)

`judge()` prova prima i giudizi tipizzati e ripiega sul giudice LLM (prompt +
JSON a mano) quando quelli non rispondono. Il materiale di partenza è lo
stesso per entrambi: le feature del dossier (`_features()`), con i cid sotto
alias `cid_1`, `cid_2`, … perché il modello non veda mai un identificativo
reale.

Una sola richiesta porta tre domande sul gruppo più una per ogni cid:

| Domanda | Tipo | Cosa decide |
|---|---|---|
| `evasion` | `Noul` | probabilità che il gruppo stia **evadendo** la quota (non che consumi molto) → `abuse` / `clean` / `inconclusive` per soglia |
| `scope` | `Choice` (`group`, `cids`) | se il pattern è di tutto il gruppo o solo di alcuni cookie |
| `pattern` | `Choice` (6 valori) | il motivo, su enum chiuso: `reactive_rotation`, `disposable_cookies`, `machine_pace`, `single_voice_language`, `fresh_emails`, `none` |
| `cid::<alias>` | `Noul` | per ogni cid **realmente presente** nel dossier, se è una delle identità usate per evadere |

Tre differenze rispetto al solo motore LLM:

- le soglie di decisione stanno in codice (`ABM_ABUSE_MIN_EVASION`,
  `ABM_ABUSE_MAX_CLEAN`, `ABM_ABUSE_MIN_CID`), non dentro un «be
  conservative» nel prompt: si misurano e si cambiano senza riscrivere il
  testo della richiesta;
- la lista dei cid colpevoli nasce da una domanda per alias esistente, non da
  un array di testo libero in cui il modello poteva nominare `cid_9`
  inesistente;
- nessun parser JSON né fence markdown da ripulire (`_parse_verdict` resta,
  ma serve solo al motore 2).

**Le guardie deterministiche valgono per entrambi i motori**: `set_verdict`
applica la guardia di evasione (§ 18) e il declassamento su
`admin_cleared_recently` a qualunque verdetto arrivi, quindi il falso positivo
del 14/09/2026 resta impossibile anche con probabilità 0.99 dal motore 1.

**Costo**: il motore 1 sostituisce la chiamata LLM, non si aggiunge. Senza
`ABM_TYPESAFE_API_KEY` nell'unit systemd il comportamento è identico a prima.

### 20.4 Riconoscimento delle sezioni del libro (`section_judge.py`)

Il parser separa il testo dell'opera dall'apparato critico (indice, colophon,
bibliografia, note, ringraziamenti) con `epub_to_tts.is_content_chapter`:
circa novanta frasi in **sei** lingue piu' sei soglie tarate a mano. Il TTS
legge in oltre cinquanta lingue: su un EPUB polacco, turco o giapponese
nessuna di quelle frasi corrisponde, e l'utente paga la sintesi della
bibliografia. Nel verso opposto una soglia tarata su prosa italiana scarta in
silenzio un epilogo in versi — e lo scarto e' **definitivo e invisibile**: la
sezione non entra mai in `info.chapters`, quindi non compare nemmeno nella UI.

`section_judge` pone la stessa domanda in forma semantica, che non dipende
dalla lingua: una `Noul` per sezione, tutte in **una sola** richiesta dopo il
ciclo di parsing (mai una richiesta per capitolo). Le euristiche restano dove
sono e decidono da sole quando il modulo tace.

**Cosa viene chiesto.** Non il testo intero — costoso e inutile: per ogni
sezione partono titolo, posizione nel libro, numero di caratteri, un estratto
di `_EXCERPT_CHARS = 400` caratteri e le stesse misure su cui ragionano le
euristiche (righe totali, percentuale di righe corte, percentuale di righe con
cifre), date come **fatti** invece che come soglie: righe corte piu' numeri di
pagina sono il profilo di un indice in qualunque lingua.

Da `_BODY_SAMPLE_FROM_CHARS = 20000` caratteri in su partono anche
`body_excerpts`: `_BODY_SAMPLES = 2` estratti da 400 caratteri presi a 1/3 e
2/3 della sezione, piu' una riga nella domanda che chiede di giudicare da
quelli. Misurato in `recover` il 24/09/2026: due volumi di Karl May avevano
`Inhalt` da 115k e 161k caratteri, sommario in testa e romanzo dopo nello
stesso file; l'estratto iniziale era un indice e uno dei due e' rimasto fuori
a `p=0,42`. La regola e' sulla taglia, non su una lista di titoli «da indice»:
l'apparato vero e' corto per natura e deve valere in ogni lingua.

**Chi viene chiesto** (`_pick`): gli scarti per dimensione decrescente — la
sezione grossa persa in silenzio e' il danno da intercettare — poi solo le
**estremita'** fra i capitoli tenuti (primi 3 e ultimi 5), perche' l'apparato
sta in testa o in coda. Un capitolo tenuto **sotto `ABM_SECTION_MIN_DROP_CHARS`
non si chiede affatto**: la domanda si paga e la risposta non potrebbe
comunque toglierlo dal libro. Misurato sui dieci EPUB di prova: da 0 a 8
domande per libro; in produzione (302 libri, settembre 2026) mediana 5 e cap
saturato su 3 libri prima di passare a 32.

| Variabile | Significato | Default | Codice |
|---|---|:---:|---|
| `ABM_SECTION_JUDGE_MODE` | `off` \| `observe` \| `recover` \| `on`. Un valore ignoto vale il default, **non** `on`: un errore di battitura nell'unit non deve accendere gli scarti. | `observe` | `section_judge.mode` |
| `ABM_SECTION_MIN_RECOVER` | Probabilita' da cui in su una sezione scartata **rientra** nel libro. | `0.55` | `section_judge.min_recover` |
| `ABM_SECTION_MAX_DROP` | Probabilita' sotto cui una sezione tenuta dalle euristiche **esce**. In produzione `0.08`: a `0.12` finivano sotto soglia capitoli veri (un `EPILOGUE` a `p=0.12`). | `0.12` | `section_judge.max_drop` |
| `ABM_SECTION_MAX_DROP_RATIO` | Quota massima di caratteri del libro che gli scarti possono togliere. | `0.25` | `section_judge.max_drop_ratio` |
| `ABM_SECTION_MIN_CHARS` | Sotto questa taglia la sezione non vale una domanda (pagine-immagine, frontespizi vuoti). Vale per i **recuperi**: `Epigraph` (233 char) e `Author's Note` (261) sono corti e sono opera dell'autore. | `200` | `section_judge.min_chars` |
| `ABM_SECTION_MIN_DROP_CHARS` | Sotto questa taglia un capitolo **tenuto** non si scarta e non si chiede. Misurato in `observe`: 121 dei 171 scarti proposti stavano sotto i mille caratteri e valevano 59.000 char in tutto, i 18 sopra i tremila ne valevano 134.000. Le briciole sono occhielli e pagine di apertura: il rischio non vale i secondi risparmiati. | `600` | `section_judge.min_drop_chars` |
| `ABM_SECTION_MAX_KEPT_CHARS` | Sopra questa taglia un capitolo **tenuto** non si chiede: l'apparato sfuggito alle liste e' corto per natura. In produzione `25000`. | `20000` | `section_judge.max_kept_chars` |
| `ABM_SECTION_MAX_QUESTIONS` | Cap di domande per libro. In produzione `32`. | `24` | `section_judge.max_questions` |

**Le due soglie non sono simmetriche di proposito**: recuperare per sbaglio
una pagina di ringraziamenti annoia l'ascoltatore, perdere un epilogo rovina
il libro. Per questo si recupera a `0.55` e si scarta solo sotto `0.12`; la
banda in mezzo non tocca nulla.

**Guardie deterministiche** (`decide`), indipendenti da cosa risponde il
servizio:

- gli scarti consumano un **budget** in caratteri (`max_drop_ratio` del libro)
  e si spendono dal meno probabile in su: un giudizio sbagliato in massa non
  puo' svuotare il libro;
- un capitolo il cui **titolo l'ha scritto il parser** (`synthetic_title`, il
  «Sezione 4» dei file senza intestazione) non si scarta **mai**: misurato in
  `observe`, quelle sezioni prendono `p` mediana 0,58 contro 0,93 delle altre
  e una su tre finisce sotto la soglia di scarto. Il titolo mancante e' un
  fatto del file, non del libro: viaggia come tale anche nella domanda
  (`title_generated`, piu' una riga nel criterio `false`), ma la guardia non
  dipende da come risponde il servizio. Vale in un verso solo: una sezione
  senza titolo si **recupera** normalmente;
- un capitolo tenuto sotto `min_drop_chars` non si scarta (vedi tabella);
- se gli scarti lascerebbero **zero** capitoli, non si scarta niente;
- una sezione gia' tenuta non puo' essere «recuperata» due volte.

**Rollout in quattro modi**, perche' i due errori non pesano uguale:

| Modo | Recuperi | Scarti | Audit |
|---|:---:|:---:|:---:|
| `off` | no | no | no (non chiede niente) |
| `observe` (default) | no | no | si' |
| `recover` | **si'** | no | si' (lo scarto resta una proposta) |
| `on` | si' | **si'** | si' |

`recover` e' il gradino intermedio da cui passare prima di `on`: prende tutto
il valore misurato — in produzione i recuperi valevano 106 sezioni e 1,147
Mchar in un mese, fra cui capitoli singoli da 99k, 83k e 74k caratteri buttati
in silenzio — **senza** la mossa irreversibile. Un recupero sbagliato fa
leggere una pagina di ringraziamenti e l'utente la vede nella lista dei
capitoli; uno scarto sbagliato e' invisibile (la sezione non entra mai in
`info.chapters`) e definitivo. `applies()` e' vero in `recover` e in `on`,
`drops_apply()` solo in `on`; la riga di audit porta `applied` =
`none` \| `recover` \| `recover+drop`, cosi' l'analisi non deve indovinare che
cosa il libro ha davvero ricevuto.

Senza `ABM_TYPESAFE_API_KEY` il modulo e' inerte in qualunque modo. `mode()`
rilegge l'env a ogni chiamata, ma l'env sta **nell'unit systemd**: tornare
indietro richiede `daemon-reload` + `restart`, quindi una finestra senza
generazioni in volo (il restart azzera `jobs{}`; i job batch-orfani rientrano
dal recovery riusando i chunk su disco).

**Audit**: una riga JSONL per libro in
`ABM_DATA_DIR/section_judge_audit_YYYY-MM.jsonl` con modo, lingua, titolo,
durata, sezioni recuperate e scartate e, per ogni sezione interrogata,
`{id, p, was, chars, position, synthetic_title, body_sampled, title}`. La riga porta anche:

- `thresholds`: **tutte** le soglie attive al momento della scrittura. Senza
  di loro due finestre di misura non sono confrontabili — la prima analisi di
  settembre 2026 non poteva distinguere le righe nate con `max_drop=0.12` da
  quelle nate con `0.08`;
- `kept_total`, `dropped_total`, `kept_chars_total`, `dropped_chars_total`: i
  totali del libro, per pesare un recupero contro la sua taglia;
- `picks`: `asked`, `asked_dropped`, `asked_kept`, `skipped_by_cap` (domande
  tagliate da `max_questions`), `drop_below_threshold`, `drop_blocked` (scarti
  fermati dalle guardie), `drop_budget_chars`, `drop_chars`, `recover_chars`.
  Dice se uno scarto l'ha fermato il budget, il pavimento o il verdetto.

E' il dataset con cui tarare le soglie prima di passare a `on` — lo stesso
percorso usato per `ABM_ABUSE_KILL_ENABLE`.

**Fail-open**: `review_and_decide` non solleva mai; `_apply_section_judgement`
in `epub_to_tts` cattura qualunque eccezione e stampa
`[section_judge] giudizio non applicato: …`, lasciando al parser i suoi
capitoli.

### 20.5 Controllo dell'output LLM (`llm_output_judge.py`)

`generation_engine._is_prompt_leak` (riga 1048) confronta l'output con il
system prompt **carattere per carattere**: prefix match sui primi 120 caratteri
e scan a blocchi di 200. Prende l'eco verbatim e nient'altro. Restano fuori la
parafrasi delle istruzioni, il preambolo («Ecco il testo ottimizzato:»), il
rifiuto, e soprattutto il capitolo tornato **riassunto** invece che
ottimizzato: quel testo passa ogni controllo, viene sintetizzato e fatturato,
e l'utente scopre ascoltando che meta' pagina non c'e' piu'.

**Pre-filtro gratuito.** Il giudizio si pone solo quando il rapporto fra
caratteri in uscita e in ingresso e' fuori banda: l'ottimizzazione per il TTS
riscrive ed espande numeri e abbreviazioni, non dimezza. Dentro la banda —
il caso normale — non parte alcuna richiesta e il costo resta zero.

| Variabile | Significato | Default | Codice |
|---|---|:---:|---|
| `ABM_OUTPUT_JUDGE_MODE` | `off` \| `observe` \| `on`. Valore ignoto = default, **non** `on`. | `observe` | `llm_output_judge.mode` |
| `ABM_OUTPUT_MIN_META` | Probabilita' da cui in su l'output contiene qualcosa che non e' il testo (preambolo, scuse, istruzioni, rifiuto). | `0.65` | `llm_output_judge.min_meta` |
| `ABM_OUTPUT_MAX_FAITHFUL` | Probabilita' sotto cui l'output non e' piu' lo stesso passo riscritto (riassunto, tagli, troncamento). | `0.35` | `llm_output_judge.max_faithful` |
| `ABM_OUTPUT_RATIO_LOW` | Sotto questo rapporto out/in l'output e' sospetto corto. | `0.60` | `llm_output_judge.ratio_low` |
| `ABM_OUTPUT_RATIO_HIGH` | Sopra questo rapporto e' sospetto lungo. | `1.80` | `llm_output_judge.ratio_high` |
| `ABM_OUTPUT_MIN_CHARS` | Sotto questa taglia il chunk non si controlla: il rapporto oscilla da solo. | `400` | `llm_output_judge.min_chars` |

Due domande in una sola richiesta, su testa (700 caratteri) e coda (300) di
entrambi i testi — la coda serve, perche' il troncamento sta li':

| Domanda | Tipo | Cosa decide |
|---|---|---|
| `meta` | `Noul` | l'output contiene qualcosa che non e' il passo: preambolo, commento finale, istruzioni ripetute, rifiuto, domanda |
| `faithful` | `Noul` | l'output e' lo stesso passo riscritto per essere letto, senza niente di tolto e senza fermarsi prima della fine |

**Esito.** Un rifiuto entra nello **stesso** ramo del prompt-leak: scarto dei
caratteri gia' in streaming, nuovo tentativo con parametri degradati
(`LLM_LEAK_MAX_RETRIES`) e, se persiste, `_PromptLeakError` — che il chiamante
traduce in fallback al testo **originale non ottimizzato**. Il capitolo arriva
sempre: peggio ottimizzato, mai mutilato. L'asimmetria delle soglie segue da
qui: un falso positivo costa un giro di LLM, un falso negativo consegna un
riassunto.

Nell'audit `llm_leak_audit_YYYY-MM.jsonl` l'`outcome` resta
`prompt_leak_fallback` per l'eco letterale (le righe storiche restano
confrontabili) e diventa `output_rejected_meta` / `output_rejected_unfaithful`
per i rifiuti del nuovo motore. Il modulo scrive anche il proprio
`llm_output_judge_audit_YYYY-MM.jsonl` con probabilita', rapporto e motivo di
ogni chunk **giudicato**, `applied` incluso: e' il dataset per tarare le soglie
prima di passare a `on`.

### 20.6 Lingua del libro contro lingua della voce (`voice_language_guard.py`)

Il reclamo classico — «il libro spagnolo letto con voce italiana» — nasce da
`<dc:language>` sbagliato, frequentissimo sulle traduzioni, oppure da una voce
scelta a mano. Oggi nessuno lo verifica: `detect_book_language` interviene
**solo quando il metadato manca**, e se il metadato c'e' ed e' falso il libro
viene sintetizzato con la fonetica sbagliata. Il costo dell'errore e' l'intero
audiolibro, pagato e inascoltabile.

La domanda semantica («questo testo e' scritto nella lingua che la voce
legge?») risponde in qualunque lingua e non aggiunge liste da mantenere. Una
sola richiesta per job, su un campione preso dal **centro** dei capitoli
scelti: in testa stanno frontespizio, dedica ed esergo, spesso in un'altra
lingua, e campionare l'inizio farebbe suonare l'allarme sul libro giusto.

| Variabile | Significato | Default | Codice |
|---|---|:---:|---|
| `ABM_VOICELANG_MODE` | `off` \| `observe` \| `on`. Valore ignoto = default, **non** `on`. | `observe` | `voice_language_guard.mode` |
| `ABM_VOICELANG_MAX_MATCH` | Probabilita' sotto cui il testo non e' nella lingua della voce. | `0.15` | `voice_language_guard.max_match` |
| `ABM_VOICELANG_MIN_CHARS` | Sotto questa taglia il campione non si giudica. | `600` | `voice_language_guard.min_chars` |
| `ABM_VOICELANG_SAMPLE` | Caratteri del campione inviato. | `1500` | `voice_language_guard.sample_chars` |

Due domande in una sola richiesta:

| Domanda | Tipo | Cosa decide |
|---|---|---|
| `matches` | `Noul` | il corpo del campione e' scritto nella lingua della voce (citazioni, nomi propri e qualche frase straniera non cambiano la lingua di un testo) |
| `language` | `Choice` | quale lingua e': quella della voce, quella dichiarata nei metadati (se diversa) o `other` |

**Soglia bassa di proposito.** Un avviso di troppo ferma qualcuno che aveva
ragione — un saggio italiano pieno di citazioni inglesi resta un libro
italiano — mentre un avviso mancato costa solo la conferma che l'utente
avrebbe dato comunque.

**Non e' un divieto.** L'esito e' un 409 `language_mismatch` che il client
traduce in un avviso con le due lingue nominate; `confirm_language: true` nel
body lo scavalca ed e' l'unico modo di leggere comunque un libro bilingue. Il
flag vale per il job: la domanda non si ripete a ogni generazione.

**Dove sta il controllo.** Tre punti, tutti prima di un addebito:

| Punto | Perche' li' |
|---|---|
| `POST /api/check_language` | Lo chiama il wizard **prima** di aprire il modale di pagamento: nel percorso combinato la cattura PayPal precede `/api/optimize`, e un 409 a cattura avvenuta lascerebbe la scelta fra procedere e una cattura orfana. |
| `/api/generate` | Prima del preflight di pagamento premium: nessun job avviato, nessun pagamento consumato. |
| `/api/optimize` | Prima di ogni consumo di pagamento; sul 409 rilascia il claim `optimizing`, altrimenti il job resterebbe brickato. |

`_language_mismatch_hit` memorizza l'esito sul job (`_lang_check`, chiave =
lingua della voce): il wizard chiede e le route ricontrollano, senza memo lo
stesso libro pagherebbe due o tre giudizi per una sola generazione. Cambiare
la lingua della voce e' l'unico motivo per ridomandare.

**Voci senza lingua nell'id.** Gemini, Speechify e le voci campionate non
portano un locale nell'id: decide il selector del client (`lang` nel body) e,
in sua assenza, il controllo semplicemente non parte — non si tira a
indovinare.

L'audit `voice_language_audit_YYYY-MM.jsonl` registra **ogni** controllo,
passato e non: con le sole segnalazioni si saprebbe quanto spesso il modulo
sbaglia, mai quanto spesso ha ragione a tacere. Ogni riga porta lingua della
voce, lingua dichiarata, lingua indovinata, probabilita', `mismatch` e
`applied`. Come per gli altri giudizi, fail-open: SDK assente, servizio giu' o
qualunque eccezione valgono «nessun giudizio», e il job parte come prima.

### 20.7 Trascrizione del campione voce (`transcript_judge.py`)

Il gate del voice cloning scarta il campione quando il CER fra la frase
guidata e la trascrizione whisper supera `ABM_VOICE_CLONE_MAX_CER` (0.25).
Sopra quella soglia pero' stanno due casi opposti: chi legge **un altro
testo** — da fermare, perche' la frase guidata e' la prova del consenso — e
chi legge **la frase giusta** con un accento marcato, una cadenza regionale o
un microfono mediocre. Il secondo riceve «Transcript does not match» e non ha
modo di capire cosa correggere: ha letto esattamente quello che c'era scritto.

La domanda si pone **solo sopra soglia** (sotto, il campione e' gia'
accettato) e puo' soltanto *recuperare*: giudizio mancante, ambiguo o
negativo lasciano il rifiuto dov'era. Volume minimo — i soli campioni
respinti — e nessuna possibilita' di allentare il gate per un inciampo
tecnico.

| Variabile | Significato | Default | Codice |
|---|---|:---:|---|
| `ABM_TRANSCRIPT_JUDGE_MODE` | `off` \| `observe` \| `on`. Valore ignoto = default, **non** `on`. | `observe` | `transcript_judge.mode` |
| `ABM_TRANSCRIPT_MIN_SAME` | Probabilita' da cui in su e' la stessa frase. | `0.85` | `transcript_judge.min_same` |
| `ABM_TRANSCRIPT_MIN_WHOLE` | Probabilita' da cui in su e' letta per intero. | `0.70` | `transcript_judge.min_whole` |
| `ABM_TRANSCRIPT_MAX_CER` | CER oltre cui non si chiede nulla. | `0.60` | `transcript_judge.max_cer` |
| `ABM_TRANSCRIPT_MIN_CHARS` | Frase piu' corta: nessun giudizio. | `20` | `transcript_judge.min_chars` |

Due domande in una sola richiesta, e servono **entrambe** le risposte:

| Domanda | Tipo | Cosa decide |
|---|---|---|
| `same` | `Noul` | la trascrizione segue la frase guidata parola per parola, e le differenze sono quelle che un trascrittore fa su un accento marcato: omofoni, nomi storpiati, numeri in cifre, punteggiatura |
| `whole` | `Noul` | l'inizio e la fine della frase hanno un corrispondente nella trascrizione: mezza frase letta bene resta mezza frase |

**Soglie asimmetriche.** `same` e' alta perche' qui si scavalca un gate
anti-abuso: il costo di un recupero sbagliato (il campione di una voce
altrui) non e' paragonabile a quello di un recupero mancato (l'utente
rilegge). `whole` e' piu' bassa perche' li' l'incertezza nasce quasi sempre
dalla trascrizione che mangia l'ultima parola, e un campione davvero mozzo
cade comunque sulle misure di durata, che sono deterministiche.

**Quando non si chiede.** Trascrizione vuota (silenzio o audio illeggibile:
non c'e' niente da riconoscere), frase guidata sotto `MIN_CHARS`, CER sopra
`MAX_CER`. Sono tre filtri gratuiti prima di qualunque chiamata.

Il recupero lascia in activity log `VOICE_CLONE_TRANSCRIPT_RESCUED` col CER,
accanto al `VOICE_CLONE_SAMPLE_REJECTED` che avrebbe preso il suo posto.
L'audit `transcript_judge_audit_YYYY-MM.jsonl` registra **ogni** campione
giudicato, recuperato e non, con frase, trascrizione, CER e probabilita': e'
il dataset con cui decidere se accendere `on`, cioe' quante letture corrette
il CER stava buttando via. Fail-close sul recupero: SDK assente, servizio
giu' o qualunque eccezione valgono «nessun recupero», e il rifiuto resta
quello di prima.

### 20.8 Controllo a campione della traduzione (`translation_judge.py`)

Sulla community e' gia' successo (incidente dei commenti non tradotti):
l'LLM, invece di tradurre, ricopia il verbatim sorgente nello slot di
un'altra lingua. Nella traduzione di un libro lo stesso inciampo non lascia
traccia — `call_llm` vede una risposta piena, il chunk si concatena, l'epub
si scrive — e l'utente scopre **pagando** che un capitolo e' rimasto nella
lingua di partenza, o che meta' pagina e' finita in un riassunto.

Il volume qui e' per chunk, quindi il controllo e' **a campione: il primo
chunk di ogni capitolo**. E' il punto dove l'errore si manifesta (un modello
che ricopia lo fa dall'inizio) e costa un giudizio per capitolo, non per
pagina.

| Variabile | Significato | Default | Codice |
|---|---|:---:|---|
| `ABM_TRJUDGE_MODE` | `off` \| `observe` \| `on`. Valore ignoto = default, **non** `on`. | `observe` | `translation_judge.mode` |
| `ABM_TRJUDGE_MIN_TRANSLATED` | Probabilita' sotto cui il testo non e' nella lingua di destinazione. | `0.50` | `translation_judge.min_translated` |
| `ABM_TRJUDGE_MIN_COMPLETE` | Probabilita' sotto cui manca del testo. | `0.35` | `translation_judge.min_complete` |
| `ABM_TRJUDGE_MIN_CHARS` | Chunk piu' corto: nessun giudizio. | `400` | `translation_judge.min_chars` |

**La copia identica non si chiede a nessuno.** `looks_copied` confronta i due
testi normalizzati (spazi, maiuscole) e riconosce anche la copia con la coda
tagliata: e' una certezza, gratis, e non vale una chiamata. La domanda
semantica serve per il resto — la lingua sbagliata, il riassunto, il
preambolo, il capitolo tagliato a meta'. Anche questo ramo resta dietro
`enabled()`: senza SDK, senza chiave o in modo `off` non agisce, o
basterebbe a far ritentare un chunk che prima della sua esistenza passava.

| Domanda | Tipo | Cosa decide |
|---|---|---|
| `translated` | `Noul` | la prosa e' nella lingua di `target_language` (nomi propri, titoli e citazioni possono restare come sono) |
| `complete` | `Noul` | ogni passo del sorgente ha un corrispondente, nello stesso ordine, e la fine del sorgente ha una fine nell'output |

**Soglie asimmetriche.** `MIN_COMPLETE` e' bassa perche' tradurre accorpa
frasi, sposta incisi e cambia paragrafazione, e un giudice prudente lo legge
come «qualcosa manca»: il caso da prendere e' il riassunto, che e' netto.
`MIN_TRANSLATED` sta a meta' strada: un chunk ritentato costa una chiamata,
un capitolo consegnato nella lingua sbagliata costa il libro.

**Cosa succede al sospetto.** Un solo ritentativo dello stesso chunk in
`run_translation`, poi si consegna comunque: il conteggio resta in
`job["tr_suspect_chunks"]` e nell'audit. Meglio un capitolo dubbio di un
libro pagato e perso, e il giudice puo' sbagliare quanto il traduttore.

L'audit `translation_judge_audit_YYYY-MM.jsonl` registra **ogni** chunk
campionato, passato e non, con job, capitolo, tentativo, lingue e
probabilita'. Fail-open come gli altri: SDK assente, servizio giu' o
qualunque eccezione valgono «nessun giudizio», e la traduzione procede come
prima di questo modulo.

---

## Riepilogo

| Categoria | Numero parametri |
|-----------|:---:|
| Variabili d'ambiente (`ABM_*`) | 37 |
| Configurazione Flask | 1 |
| Costanti applicative (`audiobook_app.py`) | 28 |
| Costanti parsing EPUB (`epub_to_tts.py`) | 12 |
| Costanti parsing PDF (`pdf_to_tts.py`) | 8 |
| Gemini TTS (`gemini_tts.py`) | 15 |
| Speechify TTS (`speechify_tts.py`) | 9 |
| Versione (`version.py`) | 2 |
| SEO Content (`seo_content.py`) | 2 |
| Nuovi moduli v3.8.0 | 6 |
| Push FCM app mobile (`push_service.py`) | 5 |
| Telemetria di carico (`load_metrics.py`) | 4 |
| Quota voci standard / riuso / power user | 3 |
| Voci campionate (`voice_clone.py`, `voice_clone_audio.py`, `voxcpm_tts.py`) | 13 |
| Account e storico (`accounts.py`) | 6 |
| Giudizi semantici (`semantic_judge.py`, moderazione, traduzioni, anti-abuso, sezioni del libro, output LLM, lingua libro/voce, trascrizione campione, traduzione a campione) | 37 |
| **Totale** | **185** |

## Activity log su SQLite (`ABM_ACTIVITY_DB`, `ABM_ACTIVITY_LOG_DIR`)

| Variabile | Default | Effetto |
|---|---|---|
| `ABM_ACTIVITY_LOG_DIR` | `SCRIPT_DIR` | Cartella di `activity_YYYY-MM.log` e di `activity.db`. In prod `/opt/audiobook-maker/data/logs` dopo lo spostamento (a servizio fermo, vedi l'addendum della spec `docs/superpowers/specs/2026-09-24-activity-log-db-design.md`). |
| `ABM_ACTIVITY_DB` | `off` | `off`: solo file. `dual`: file piu' copia in `activity.db`, letture dal file. `db`: dedup e letture su `activity.db`, file sempre scritto. Valore ignoto = `off`. Letta a ogni scrittura; il cambio passa dall'unit systemd e da un restart. |

Il file resta il registro completo fino alla fase 4: all'avvio, con `dual` o `db`, un thread
(`activity_log.sync_all`) ricostruisce dal file i mesi del DB che non tornano; finche' non ha
finito, e se il DB non si legge, il modo `db` legge dal file. Ogni scrittura sul DB oltre 50 ms
lascia `[activity_log] scrittura DB lenta` nel log di servizio. Attrezzi:
`python3 scripts/activity_db.py parity|sync|bench --dir <cartella>` (in ssh le ABM_* dell'unit
non ci sono: `--dir` esplicito).

`sync` della CLI ricostruisce i mesi chiusi con una transazione di scrittura su activity.db; se
lo si lancia con l'app accesa e un mese va davvero ricostruito, una scrittura dell'app puo'
superare il busy_timeout: l'app smette di usare il DB (letture dal file) fino al prossimo
restart. Nessuna perdita di dati; meglio lanciarlo a servizio fermo, oppure riavviare dopo.

busy_timeout: `15000` ms sulla connessione che scrive le righe nuove
(`activity_log._WRITER_BUSY_MS`, `activity_log.py` riga 93), `2000` ms (default di
`activity_db.connect`) per tutte le altre, compresa quella di `sync_month`. Il 25/09/2026, al
primo avvio in `dual`, la ricostruzione dei mesi chiusi da parte di `sync_all` ha tenuto il DB
oltre 2 s e una GENERATE e' uscita dal DB con `database is locked`. L'attesa avviene sotto
`_lock`: mentre un mese si ricostruisce anche gli altri `log()` aspettano, fino a 15 s.
`parity` e `bench` sono solo lettura sul DB vivo / su una cartella temporanea.

## Stima del fornitore per la console del catalogo (`/admin/api/estimate`, 18/12/2026)

| Costante | Valore | File | Note |
|---|---|---|---|
| `LLM_COST_WINDOW_DAYS` | 60 | `routes_admin_jobs.py` | giorni dell'audit dell'ottimizzazione (job `completed`) da cui si ricava il costo medio del fornitore LLM per carattere |
| `ESTIMATE_MAX_VOICES` | 8 | `routes_admin_jobs.py` | voci stimate per richiesta |
| `catalog_description.MAX_EXCERPT_CHARS` | 6000 | `catalog_description.py` | inizio del testo letto passato all'LLM per la bozza della presentazione |
| `catalog_description.MAX_CHAPTER_TITLES` | 120 | `catalog_description.py` | titoli dei capitoli elencati nel prompt della presentazione |
| `catalog_description.MAX_CHAPTER_STARTS` / `CHAPTER_START_CHARS` / `CHAPTER_STARTS_TOTAL_CHARS` | 24 / 1500 / 12000 | `catalog_description.py` | inizi dei capitoli che l'apertura non mostra: quanti (a distanza regolare se sono di piu'), caratteri di ciascuno e in tutto |
| `catalog_description.MAX_TOKENS` / `TIMEOUT_S` | 900 / 90 s | `catalog_description.py` | una chiamata sola, `temperature` 0,4; bozza di 120-200 parole |
| `catalog_description.RECORD_EXCERPT_CHARS` | 4000 | `catalog_description.py` | inizio del testo (frontespizio compreso) passato all'LLM per la bozza della scheda di un libro nuovo (`/admin/api/draft_record`) |
| `catalog_description.RECORD_MAX_TOKENS` / `RECORD_TIMEOUT_S` | 700 / 60 s | `catalog_description.py` | una chiamata sola in `json_mode`, `temperature` 0; la risposta passa da `clean_record` (solo le chiavi e i tipi attesi) |

Il cambio EUR/USD e' `pricing_common.usd_eur_rate()` (`ABM_GEMINI_USD_EUR_RATE`). Gemini: `google_cost_eur` della stima convertito in USD; motori a caratteri: `cost_usd`; Fish porta anche `paid_cost_usd` (canale a pagamento, sui byte UTF-8 del testo letto).
