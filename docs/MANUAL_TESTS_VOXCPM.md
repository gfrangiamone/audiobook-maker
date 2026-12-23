# Collaudo manuale — VoxCPM2, voci di catalogo

Da eseguire su GPU vera prima del rilascio. La suite automatica parla sempre
con un worker finto: tutto ciò che segue verifica le cose che un doppio non
può dire — come suona la voce, quanto costa davvero un boot, e se il libro
finito ha i capitoli al posto giusto.

**Fuori da questo documento:** registrazione della propria voce, gate di
qualità, recupero via email, cancellazione. Sono del piano 2 e non sono mai
state provate.

## Prerequisiti

- `ABM_VOXCPM_ENDPOINT_ID` e `ABM_VOXCPM_API_KEY` di un endpoint attivo.
- `ABM_VOXCPM_RATE_EUR_PER_MCHAR` e `ABM_VOXCPM_MIN_COST_EUR` ai valori
  commerciali decisi (§13 della spec: si fissano prima del deploy).
- `voxcpm2/voci_inventate/` presente, con `voices.json` e i `.wav`.
- Un EPUB breve: tre o quattro capitoli, meno di 20.000 caratteri. Un libro
  lungo qui non aggiunge informazione e costa GPU.

## 1. Il motore compare, e solo se configurato

1. Avvia l'app, apri il wizard, vai al tab **Voci PREMIUM**.
2. Nel menù MODELLO c'è **VoxCPM2 · La tua voce**. → _atteso: sì_
3. Ferma l'app, svuota `ABM_VOXCPM_ENDPOINT_ID`, riavvia.
4. Il modello **non** compare, e gli altri tre funzionano. → _atteso: sì_
5. Rimetti l'endpoint e riavvia.

## 2. I filtri fanno quello che dicono

1. Scegli VoxCPM2. Compaiono ACCENTO, CARATTERE e il player del campione;
   spariscono istruzioni di stile ed emozione.
2. Cambia ACCENTO: la lista VOCE si restringe a quel locale.
3. Scegli un CARATTERE: la lista VOCE si restringe ancora.
4. Scegli una voce: CARATTERE mostra il carattere di quella voce.
5. Nessuno dei due menù resta mai vuoto. → _atteso: sì_
6. Premi play sul campione: si sente la voce, e il nome che si legge è quello
   della voce scelta.
7. Con il campione in riproduzione, cambia MODELLO (verso Simba o Gemini)
   oppure lascia il tab Voci PREMIUM: il player si ferma subito, non resta a
   suonare invisibile dietro la riga che è sparita. → _atteso: sì_

## 3. Il prezzo detto è il prezzo pagato

Questo è il punto in cui l'incidente del 402 Speechify si ripeterebbe, se
dovesse ripetersi.

1. Con la quota mensile **capiente**, annota il prezzo mostrato nella riga
   costo. → _atteso: gratis o l'importo di listino_
2. Avvia la generazione. Non deve comparire nessuna richiesta di pagamento
   che la stima non avesse annunciato. → _atteso: sì_
3. Esaurisci la quota (o abbassa `ABM_FREE_QUOTA_EUR_PER_MONTH`), ricarica,
   e rileggi la stima.
4. Il modale di pagamento chiede **lo stesso numero** che la riga costo
   mostrava. → _atteso: sì_

## 4. Un libro intero, dal caricamento all'M4B

1. Carica l'EPUB, scegli una voce VoxCPM, lascia la velocità a 0%.
2. Avvia. Il primo messaggio di avanzamento parla di accensione del motore.
   → _atteso: «Accensione del motore vocale, circa tre minuti…»_
3. Annota **quanto passa** prima del primo capitolo pronto. È il cold start:
   se supera i cinque minuti, va segnalato prima del rilascio.
4. A fine generazione scarica l'M4B e aprilo in un lettore con i capitoli.
5. Verifica, ascoltando:
   - la voce è quella del campione, non un'altra;
   - i marcatori di capitolo cadono all'inizio dei capitoli;
   - non ci sono tagli, doppioni o silenzi lunghi fra un chunk e l'altro;
   - il testo letto è tutto il testo, inizio e fine compresi.

## 5. La velocità

1. Rigenera lo stesso libro con la velocità a **−20%** e a **+20%**.
2. La lettura rallenta e accelera, e la voce **non** cambia timbro.
   → _atteso: sì (è `atempo`, non un cambio di frequenza)_
3. La durata dell'M4B si muove nella direzione giusta.

## 6. Il riuso non ricompra

1. Rigenera lo stesso libro, stessa voce, stessi capitoli.
2. I capitoli già fatti si riusano: nessun job nuovo, nessun costo nuovo.
   → _atteso: sì_
3. Cambia il testo di **un solo** capitolo e rigenera: si rifà quel capitolo
   e basta.
4. Il riuso VoxCPM è capitolo-atomico: un capitolo si riusa solo se il suo
   chunk di testa e tutte le sue code sono già su disco. Cancella a mano la
   coda di un capitolo dalla cartella di lavoro e rigenera: quel capitolo
   viene rifatto per intero, non a metà. → _atteso: sì_
   La cartella di lavoro è la directory di upload configurata (`_upload_dir`
   in `generation_engine.py`) seguita dall'id del job, cioè
   `<upload_dir>/<job_id>` (vedi `work_dir = _upload_dir / job_id` in
   `generation_engine.py`, ad es. riga 4492); i chunk VoxCPM ci stanno come
   `chunk_XXXXXX.pcm`.

## 7. L'audit dice la verità

1. Apri `/admin/audit-premium`.
2. I job VoxCPM ci sono, con `provider: voxcpm`. → _atteso: sì_
3. Il costo scritto corrisponde ai caratteri letti.
4. Cerca `AUDIT WARNING` nel log: non deve essercene nessuno per un libro
   sopra soglia. → _atteso: nessuno_
5. Nel filtro MODELLO della tab Audit TTS c'è la voce **VoxCPM v2
   (PREMIUM)**: selezionandola la tabella mostra solo i job di questo
   motore. → _atteso: sì_
6. Nel record JSONL del job compare `gpu_seconds`, coerente con la durata
   osservata della sintesi. → _atteso: sì_

## 7bis. La barra si muove mentre il libro si legge

Serve un libro da almeno tre capitoli e un endpoint senza worker caldi (la
prima generazione della giornata va benissimo: l'avvio del motore è proprio
quel che si vuole vedere dichiarato).

1. Avvia una generazione con una voce PREMIUM e resta sulla pagina.
2. **Nei primi due minuti** il messaggio deve dire «Sintesi vocale: 0 di N
   capitoli (preparazione del motore vocale)». È il caricamento del motore
   sulla GPU: prima di questo lavoro la barra qui restava muta.
3. Poi il messaggio passa al conteggio delle frasi — «Sintesi vocale: 0 di N
   capitoli (12 di 210 frasi)» — e il primo numero **cresce a scatti**, non
   con continuità: il worker chiude i chunk a ondate, e ogni ondata è uno
   scatto. Due o tre scatti per capitolo sono il comportamento atteso.
4. Il numero delle frasi **non deve mai arretrare**, nemmeno quando un
   capitolo viene rifatto.
5. Verso la fine di ogni capitolo il messaggio diventa «(rifinitura e
   consegna)»: sono i giri di rigenerazione delle code tagliate e l'upload.
6. A sintesi finita la barra deve stare al 90% come nelle generazioni
   precedenti: questo lavoro cambia il ritmo, non il punto d'arrivo.

Se la barra resta ferma per l'intera sintesi e il libro esce comunque
completo, il canale ascolta ma non riceve nulla: guarda `ABM_VOXCPM_PROGRESS`
nell'unit systemd (a `0` spegne solo l'**ascolto** lato ABM, non impedisce al
worker di pubblicare) e la versione dell'immagine sul worker, che deve essere
almeno quella del 2026-09-07.

Se invece un job resta `IN_PROGRESS` ben oltre la fine della generazione,
cerca nel log del worker l'avviso `avanzamento: il thread non e' terminato
entro il timeout` (lo stampa `chiudi()` in `handler.py`) e spegni
`VOXCPM_PROGRESS_MIN_S` sull'endpoint: è il solo interruttore che ferma
davvero le POST di avanzamento, ed è un cambio di template sull'endpoint
RunPod, non una riga nell'unit systemd.

## 7ter. «ABM TTS (batch)» su VoxCPM (dal 03/12/2026)

Il modello batch legge le voci del fast in un batch RunPod `/batch` per
libro. Prerequisiti: `ABM_BATCH_ENGINE=voxcpm` (o assente), R2 acceso,
`ABM_VOXCPM_BATCH_RATE_EUR_PER_MCHAR` maggiore di zero. Un buono admin
basta: il batch non è mai gratuito.

1. Nel menù MODELLO il batch non c'è: con **ABM TTS** e un libro a pagamento
   la card del costo offre «Risparmia con batch (€…)», e da lì «Torna ad ABM
   TTS (€…)». Nei due sensi resta scelta la voce ascoltata, e le clip suonano
   uguali. Con così pochi capitoli che il batch non costa meno, la card torna
   da sola ad ABM TTS. → _atteso: sì_
2. Una voce campionata pronta compare nel gruppo «Le tue voci» anche nel
   batch. → _atteso: sì_
3. La stima dice 11 €/M caratteri, minimo 0,50 €, mai «gratis»; la riga di
   consegna, senza batch conclusi in `_voxcpm_batch_stats.json`, dice
   «qualche ora, al massimo circa un giorno». → _atteso: sì_
4. Avvia con il buono un libro breve. La riga di stato dice «Sintesi in
   corso: N parti su M pronte», con N che cresce (prima «In coda per la
   sintesi…» se gli 8 posti batch sono occupati). → _atteso: sì_
5. Nel log: `VoxCPM: batch <id> con M lotti`; nel record di audit
   `transport: batch`, `batch_queue_seconds`, `batch_seconds`. → _atteso: sì_
6. Il libro arriva intero e il buono risulta speso; dopo il primo batch la
   stima di consegna di un nuovo libro mostra un tempo. → _atteso: sì_
7. Riavvio a batch in corso (`systemctl restart`): il job riparte, riprende
   lo stesso id batch (log: nessun nuovo `batch <id>`), non si ripaga.
   → _atteso: sì_
8. Annullamento durante il batch: il job si ferma, il buono si riaccredita,
   il batch su RunPod risulta `CANCELLED`. → _atteso: sì_
9. Rollback: `ABM_BATCH_ENGINE=pocket` e riavvio. La variante batch torna alle
   voci Pocket; un batch VoxCPM già partito finisce comunque. → _atteso: sì_

## 8. Cosa fare se qualcosa non torna

Prima di toccare il codice, guarda il log del worker su RunPod: la
tassonomia degli errori (§9.4) distingue un motore compromesso — che si
ritenta — da una coda satura, che non si ritenta. I due si assomigliano nel
messaggio e non nella cura.
