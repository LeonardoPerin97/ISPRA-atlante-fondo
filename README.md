# Atlante del Fondo · v4.0.48

L’Atlante raccoglie studi e documenti sui valori di fondo geochimico. Serve a trovare le fonti disponibili per un territorio, una matrice ambientale o un parametro e a risalire allo studio originale. La pagina principale riunisce filtri, elenco scaricabile in Excel e dashboard. Il catalogo SQLite conserva i documenti, le modifiche confermate dal browser e la provenienza dei contributi Excel.

- [Guida all’app](docs/Guida_Atlante_del_Fondo.md) per consultazione, mappa, template, importazione e gestione dei parametri dal browser.
- [Guida ai controlli di importazione](docs/Guida_ai_controlli_di_importazione.md) con l’elenco degli errori bloccanti e degli avvisi, le scelte richieste, i limiti del file e le regole per proporre correzioni e doppioni.
- [Guida al codice](docs/Guida_al_codice.md) per struttura del progetto, funzioni principali e percorsi di lettura e scrittura.
- [Guida al database e ai vocabolari](docs/Guida_al_database_e_ai_vocabolari.md) per tabelle, relazioni, corrispondenza con Excel e valori ammessi.

## Avviare l’app

Installa **Python 3.12**, estrai lo ZIP e apri un terminale nella cartella del progetto. Per aggiornare un’installazione esistente, segui prima [Aggiornare conservando i dati](#aggiornare-conservando-i-dati). I documenti pubblicati sono consultabili anche senza account.

Se il database non ha ancora un amministratore, esegui `create-admin`. Sostituisci `nomeutente` con il tuo nome di accesso e scegli una password di almeno 12 caratteri. La password si digita al prompt.

**Windows · PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m app.accounts create-admin nomeutente
.\.venv\Scripts\python.exe -m uvicorn app.main:app
```

**Linux e macOS**

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m app.accounts create-admin nomeutente
.venv/bin/python -m uvicorn app.main:app
```

Apri [l’Atlante nel browser](http://127.0.0.1:8000/). Per Docker esegui `docker compose up -d --build`. Se il database è nuovo, crea il primo amministratore con `docker compose exec atlante-fondo python -m app.accounts create-admin nomeutente` nello stesso progetto Compose. Per un servizio condiviso segui le indicazioni per l’accesso HTTPS.

L’installazione locale e Docker usano le stesse versioni delle dipendenze Python. Il Dockerfile fissa l’immagine di base di Python 3.12.16 su Debian Trixie tramite il suo digest. Il profilo di rilascio usa SQLite e un solo processo Uvicorn. Le bozze Excel si recuperano dopo un riavvio. Le anteprime di modifica diretta e accorpamento durano finché sono disponibili nel processo che le ha prodotte.

Il pacchetto installabile contiene codice, template e anagrafiche. Al primo avvio l’app crea `data/catalogo.sqlite3` se il file manca e carica regioni, province e comuni. Ai successivi avvii ritrovi i documenti e lo storico salvati nello stesso file.

### Aggiornare conservando i dati

Il file `catalogo.sqlite3` conserva documenti, codici AF, account, contributi, Excel originali e storico. Tieni il backup separato dallo ZIP installabile e conservalo tra i file riservati.

1. Estrai il nuovo ZIP in una cartella separata. Ferma la vecchia app e copia il suo `data/catalogo.sqlite3` in una posizione di backup. Se la vecchia app usa `DATABASE_URL`, copia il file indicato da quella configurazione.
2. Copia il database nella cartella `data` della nuova installazione, creandola se serve. Puoi anche tenere il database fuori dalla cartella dell’app e impostare `DATABASE_URL` prima dell’avvio, ad esempio `sqlite:///C:/Atlante-dati/catalogo.sqlite3` su Windows o `sqlite:////srv/atlante-dati/catalogo.sqlite3` su Linux.
3. Avvia la nuova versione. Il primo avvio aggiorna lo schema se necessario. Accedi con l’amministratore già presente. Per un catalogo precedente agli account, crea il primo amministratore dopo aver selezionato il database da riusare.

Con Docker Compose, il database è nel volume `atlante-catalogo`. Prima dell’aggiornamento, dalla vecchia installazione esegui `docker compose stop atlante-fondo` e `docker compose cp atlante-fondo:/app/data/catalogo.sqlite3 ./catalogo-backup.sqlite3`. Avvia la nuova build con lo stesso nome di progetto Compose, usando `docker compose -p NOME_PROGETTO up -d --build` se hai cambiato cartella. Compose riutilizza così il volume esistente.

### Consultare il catalogo

L’elenco mostra 10 documenti per pagina. Puoi cambiare il numero in **Documenti per pagina** e raggiungere una pagina specifica con **Vai a pagina**, accanto ai comandi di paginazione sotto la tabella. **Scarica risultati Excel** esporta tutti i documenti della ricerca, comprese le altre pagine. Il filtro **Parametro analitico** mostra nome e sigla, per esempio **Arsenico (As)**. In **Localizzazione**, la mappa inquadra per intero le regioni di riferimento ed evidenzia le aree al livello più specifico registrato.

### Accesso HTTPS tramite proxy

Mantieni la porta di Uvicorn raggiungibile solo dal proxy e configura il certificato sul proxy. Inoltra l’host pubblico e sovrascrivi `X-Forwarded-Proto` con lo schema della connessione ricevuta dal proxy. In Uvicorn limita `FORWARDED_ALLOW_IPS` agli indirizzi del proxy che effettuano il collegamento al backend.

Nell’ambiente del servizio imposta `ATLANTE_REQUIRE_HTTPS=1`. Con Docker Compose puoi impostare entrambe le variabili nel file `.env` accanto a `docker-compose.yml`. Usa l’indirizzo sorgente visto dal container per la connessione del proxy. In locale il valore predefinito `ATLANTE_REQUIRE_HTTPS=0` consente l’accesso da `http://127.0.0.1:8000`.

Verifica dal dominio di prova che **Accedi** apra un indirizzo HTTPS, che il login riesca e che le risposte impostino `Secure`, `HttpOnly` e `SameSite` per entrambi i cookie. `atlante_ingresso` usa `SameSite=Strict`, `atlante_sessione` usa `SameSite=Lax`. Se l’app mostra «Questa installazione richiede HTTPS», controlla lo schema inoltrato e gli indirizzi fidati. [Impostazioni Uvicorn](https://uvicorn.dev/settings/#http) · [Cookie di sessione secondo OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)

`/health` verifica che il processo risponda. `/ready` prova a leggere la tabella dei documenti e risponde con HTTP 503 se la lettura fallisce. Entrambi sono disponibili via HTTP senza account. Docker usa `/ready` per il controllo del container.

## Utenti e permessi

Puoi consultare il catalogo senza registrarti. Per invitare un contributore, accedi come amministratore e apri **Utenti e permessi → Invita una persona**. Sugli schermi più stretti trovi **Utenti e permessi** nel menu **Gestione**. Inserisci il nome utente, seleziona **Contributore** e premi **Verifica invito**. Controlla i dati e premi **Genera invito**. Comunica alla persona il nome utente, la pagina **Attiva il tuo account** (`/attiva`) e il codice monouso valido 48 ore. Dopo aver scelto la password può accedere e aprire **Importa e verifica Excel**. In **Utenti del catalogo** puoi cambiare ruolo o accesso. Usa **Verifica modifiche** per rivedere i valori prima di confermare. Le modifiche revocano le sessioni aperte. Puoi modificare i permessi di un altro account. Deve rimanere almeno un amministratore attivo con password. Per recuperare l’accesso, chi gestisce l’installazione può usare `python -m app.accounts reset-password nomeutente` sul database attivo.

| Ruolo | Operazioni nel browser |
| --- | --- |
| Lettore (anche senza account) | Ricerca, documenti pubblicati, mappa, dashboard e download Excel. |
| Contributore | Anche consultazione dei vocabolari, caricamento, correzione e invio dei propri file, consultazione delle decisioni e nuovo invio dopo una richiesta di correzioni. |
| Amministratore | Anche revisione di tutti i contributi, pubblicazione, modifica dei documenti e dei vocabolari, accorpamento dei doppioni e gestione account. |

## Novità della 4.0.48

Nell’anteprima Excel i parametri affidati all’amministratore sono evidenziati in giallo per il contributore. Quando hai preparato tutte le correzioni di una riga, il suo stato diventa **Correzione da salvare**. **Salva e verifica** aggiorna l’esito. Nella vista affiancata alla mappa, la colonna **Fonte** ha più spazio.

## Novità della 4.0.47

Aprendo una riga da correggere nell’anteprima, trovi il nome della colonna Excel in grassetto accanto a «errore nel campo». L’intera dicitura è in rosso. Per gli avvisi, l’etichetta gialla **Avviso** precede il campo interessato. Sotto compaiono il messaggio e, quando presente, il valore letto dall’Excel.

## Novità della 4.0.46

Nell’anteprima Excel puoi selezionare le proposte, anche su righe diverse, e usare **Annulla** per ripensarci. **Salva e verifica** registra le scelte e aggiorna gli esiti.

## Novità della 4.0.45

L’anteprima Excel indica quante righe richiedono il tuo intervento. Puoi aprire la prima dal riepilogo o selezionare **Da rivedere** nell’elenco. Ogni documento mantiene i propri avvisi e il confronto tra valore nel file e valore corretto.

## Novità della 4.0.43

Sui monitor ampi il menu superiore ha la stessa larghezza in tutte le pagine, così il collegamento **Atlante del Fondo** mantiene la sua posizione quando si apre una scheda o una pagina di gestione.

## Novità della 4.0.42

La colonna `link_documento` del template accetta uno o più URL HTTP o HTTPS separati da `|`. Dopo la pubblicazione, i collegamenti compaiono in **Fonti catalogate** nella stessa scheda.

## Novità della 4.0.41

Nella vista per provincia, la nota sui documenti localizzati e generali compare sotto la mappa.

## Novità della 4.0.40

Sui monitor ampi, le sezioni della home condividono gli stessi margini e una larghezza massima di 1400 pixel. La tabella affiancata alla mappa e la dashboard occupano la stessa larghezza complessiva.

## Novità della 4.0.39

La tabella affiancata alla mappa è più compatta e mantiene tutte e sei le colonne. Tabella e mappa si affiancano dai 1360 pixel di larghezza della finestra.

## Novità della 4.0.38

Dai 1480 pixel di larghezza della finestra, la tabella dei documenti e la mappa dei risultati sono affiancate in due colonne uguali. Nelle finestre più strette la mappa è sotto la tabella.

## Novità della 4.0.37

I riquadri della pubblicazione mostrano solo il conteggio e il nome dell’esito. La pagina **Avvisi** indica riga e colonna quando disponibili. In **Documenti nel file** i riferimenti mostrano solo il numero di riga.

## Novità della 4.0.36

Il riepilogo della pubblicazione mostra tre riquadri per documenti aggiunti, documenti aggiornati e righe integrate come provenienza senza modifiche alla scheda.

## Novità della 4.0.35

Nella cronologia dei contributi pubblicati, **Vedi avvisi** apre i messaggi della verifica archiviata con foglio, riga e colonna, quando disponibili.

## Novità della 4.0.34

Le pagine di gestione aprono direttamente con il titolo della sezione. La pagina **Utenti e permessi** usa lo stesso nome del menu.

## Novità della 4.0.33

L’intestazione raggruppa le funzioni di lavoro e colloca **Utenti e permessi** accanto all’identità dell’utente. Sugli schermi stretti queste voci si aprono da **Gestione**. Il collegamento **Atlante del Fondo** è evidenziato sulla home e il titolo delle schede è più piccolo. La grafia **Savogna d'Isonzo-Sovodnje ob Soči** è corretta anche nel template Excel e nei cataloghi esistenti al primo avvio.

## Novità della 4.0.32

L’introduzione spiega come usare filtri, dashboard ed elenco e occupa la larghezza disponibile. I comandi di paginazione sono più compatti. Il pulsante per scaricare i risultati Excel è allineato a destra.

## Novità della 4.0.31

La home mostra elenco, mappa a tutta larghezza e dashboard in successione. I pulsanti dell’introduzione sono bianchi. Nell’elenco compare l’eventuale sottotitolo sotto il titolo del documento. Gli errori dei filtri per anno appaiono in rosso sotto il campo e i campi restano allineati.

## Novità della 4.0.30

La pagina iniziale presenta il progetto e offre accesso diretto ai filtri e alla dashboard. Sugli schermi larghi la mappa affianca i risultati. Sugli schermi stretti due collegamenti permettono di passare dalla mappa all’elenco e viceversa. Il testo nel piè di pagina ha un colore più scuro.

## Novità della 4.0.29

Il grafico **Documenti per regione** mostra tutte le regioni con almeno un documento nei risultati filtrati.

## Novità della 4.0.28

La ricerca porta all’elenco dei risultati e segnala gli anni non validi accanto al campo. Le schede conservano i filtri e la pagina di ritorno anche dopo la selezione di molti comuni. Su schermi stretti lo stato delle righe Excel ha una riga dedicata. Da **Importa e verifica Excel**, gli amministratori possono aprire direttamente i **Contributi in attesa**.

## Novità della 4.0.26

Il riepilogo di pubblicazione indica quante righe sono state integrate in documenti esistenti. Dal dettaglio di un contributo, **Torna ai contributi** riapre la pagina dell’elenco con i filtri usati per trovare il file.

## Novità della 4.0.25

**Importa e verifica Excel** ha lo stesso nome per contributori e amministratori. L’elenco riunisce contributi e importazioni storiche e mostra i conteggi di pubblicazione quando sono registrati. I rapporti JSON per versione e **Vedi correzioni e doppioni** sono nella cronologia del contributo. La nota di accompagnamento compare quando c’è un destinatario.

## Novità della 4.0.24

L’Excel di aggiornamento conserva le fonti che contengono separatori nelle etichette o nelle destinazioni. La conferma resta valida dopo pubblicazioni che non cambiano i documenti e i doppioni in esame. Per gli Excel con molto testo, apri e salva una riga alla volta anche senza JavaScript. L’export pubblico scrive le righe in gruppi per limitare l’uso di memoria.

## Novità della 4.0.23

La verifica automatica controlla entrambi i file dei requisiti. La prova sulle formule Excel ora imposta il risultato salvato usando la struttura del foglio XML.

In anteprima, **Vai alla riga Excel** accetta anche numeri incollati con spazi o zeri iniziali. Il salto funziona anche aprendo un collegamento alla versione restituita. Le tabelle dell’anteprima usano codici di verifica indipendenti dai testi mostrati. Il catalogo web si avvia anche se è ancora impostata la vecchia variabile `PAGE_SIZE`.

## Importare un Excel

Apri **Importa e verifica Excel** e scarica il [template Excel](template/Atlante_Fondo_template.xlsx). Compila **Documenti** dalla riga 7. Per scrivere più valori nella stessa cella, separali con `|`, per esempio `Frascati | Marino`. Salva il file `.xlsx`, caricalo e premi **Controlla il file**. In anteprima, per regioni, province, comuni e parametri puoi accettare una proposta, cercare una sostituzione o rimuovere una singola voce. Se più comuni richiedono la stessa provincia, puoi aggiungerla con una sola scelta. **Modifica i dati** apre i campi raggruppati in Bibliografia, Territorio, Matrici e parametri e Fonti. Premi **Salva e verifica** nella barra dell’anteprima, rileggi le correzioni e premi **Invia per approvazione**. L’amministratore può chiedere correzioni, respingere il file con una motivazione oppure scegliere **Approva e pubblica nel catalogo**. L’invio conserva una versione consultabile nel rapporto. **Vai ai documenti nell’elenco** apre l’elenco filtrato per l’importazione.

Dopo l’invio, il contributore può scegliere **Ritira per correggere** finché il file è in attesa. Se l’amministratore chiede correzioni, può aggiungere una precisazione alla richiesta. Ogni nuovo invio conserva il suo rapporto nella stessa pratica. In **Elenco dei contributi**, i conteggi mostrano tutti i contributi pubblicati e in attesa per l’autore selezionato. L’amministratore può filtrare per stato e per account che ha caricato il file.

Servono un titolo e almeno una regione. Se la regione è omessa, l’Atlante la ricava da una provincia o da un comune riconosciuto. Alla conferma, a ogni nuovo documento viene assegnato un codice progressivo a partire da `AF-00001`.

## Modificare documenti e confrontare doppioni

Dal menu **Modifica documenti** cerca il documento e seleziona il titolo per aprire il modulo di modifica. **Torna all’elenco** recupera la ricerca e la pagina di partenza. Da questa pagina puoi anche aprire **Doppioni nel catalogo** e confrontare due ID. Il riepilogo mostra i campi uguali o simili e gli indizi di un possibile doppione.

Per togliere un documento dal catalogo pubblico, aprilo in **Modifica documenti** e scegli **Ritira dal catalogo**. Indica il motivo e conferma. Da **Modifica documenti → Ritirati** puoi consultare il documento, leggerne lo storico e scegliere **Ripristina nel catalogo**. Il ripristino riusa lo stesso ID.

## Consultare i vocabolari

Accedi come contributore o amministratore e apri **Vocabolari** nell’intestazione per consultare parametri, classificazioni e territori. Da **Parametri analitici** un amministratore può registrare nuovi parametri e aggiungere sinonimi a quelli esistenti. Se stai correggendo un’importazione, torna all’anteprima e premi **Salva e verifica** dopo la registrazione. [Istruzioni](docs/Guida_Atlante_del_Fondo.md#consultare-e-aggiornare-i-vocabolari)

