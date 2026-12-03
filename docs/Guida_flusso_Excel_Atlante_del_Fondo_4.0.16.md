# Guida al flusso di importazione Excel

**Atlante del Fondo · Versione 4.0.16 con account**  
Guida operativa per contributori e amministratori

Il contributore carica il file Excel, corregge i dati nell’anteprima e invia il contributo. L’amministratore può correggere direttamente i dati, restituire la pratica per un nuovo invio oppure respingerla. **I dati entrano nel catalogo pubblico solo quando l’amministratore conferma la pubblicazione.** I controlli e le scelte si fanno per singola riga, mentre la conferma riguarda l’intero contributo.

## Stati della pratica

| Stato | Contributore | Amministratore |
| --- | --- | --- |
| **Bozza** | Corregge il proprio file, salva e può riprendere il lavoro in seguito. Invia per approvazione quando i controlli lo consentono. | Se ha caricato il file personalmente, può correggerlo e pubblicarlo dopo la verifica. |
| **In attesa di approvazione** | Consulta la versione inviata e può confermare il ritiro per tornare in bozza. | Verifica e corregge i dati, decide sui doppioni e sceglie se pubblicare, chiedere correzioni o respingere. |
| **Correzioni richieste** | Legge la richiesta, riprende **la stessa pratica**, corregge e reinvia. | Può aggiungere una precisazione mentre attende il reinvio. |
| **Pubblicato** | Consulta l’esito, le schede interessate e le modifiche rispetto all’ultimo invio. | Consulta l’esito e lo **Storico delle importazioni**. Le schede interessate sono visibili nel catalogo pubblico. |
| **Respinto** | Legge la motivazione, chi ha deciso e quando. Per riproporre il file apre una nuova pratica. | La decisione chiude la pratica. |

Il diagramma segue un file inviato da un contributore.

```mermaid
flowchart TD
    B["Bozza"] -->|Invia per approvazione| A["In attesa di approvazione"]
    A -->|Ritira per correggere| B
    A -->|Richiedi correzioni| C["Correzioni richieste"]
    C -->|Correggi e reinvia| A
    A -->|Approva e pubblica| P["Pubblicato"]
    A -->|Conferma il rifiuto| R["Respinto"]
```

## Caricare e controllare un file

1. **Apri il menu del tuo ruolo.** Il contributore usa **I miei contributi**. L’amministratore usa **Importa e verifica Excel**. L’amministratore può filtrare le pratiche per **Stato** e **Autore del contributo** e vedere quanti contributi sono pubblicati e quanti sono in attesa.
2. **Scarica il template Excel.** Nel modello corrente compila il foglio **Documenti** dalla riga 7. Per ogni nuova scheda servono un titolo e almeno una regione, indicata direttamente o ricavabile da una provincia o da un comune riconosciuto. Per più voci nello stesso campo usa il separatore `|`, per esempio `Frascati | Marino`.
3. **Scegli il file e premi Controlla il file.** Puoi caricare un file `.xlsx` per volta, fino a 8 MiB. Il foglio **Documenti** ammette fino a 5.000 righe di dati e 120 colonne.
4. **Leggi il riepilogo dell’anteprima.** Apri le righe con segnalazioni e controlla il valore del file e le eventuali proposte. Negli elenchi lunghi puoi mostrare solo le righe da correggere. Con **Vai alla riga Excel** digiti il numero di riga del foglio originale e apri il documento nella pagina corretta.

### Correggere e salvare nell’anteprima

- Usa **Modifica i dati** per intervenire sui campi della riga. Per territori e parametri puoi accettare una proposta, cercare un altro valore o togliere una singola voce. Se la cella contiene `Frascat | Marino`, puoi correggere la prima voce in **Frascati** e conservare **Marino**.
- Premi **Salva e verifica** per conservare le scelte e aggiornare il riepilogo di errori, avvisi e doppioni. La sezione **Correzione applicata** affianca **Valore nel file** e **Valore corretto**.
- Se esci con modifiche aperte, puoi salvarle, scartarle o restare nella bozza. Se hai aperto la stessa pratica in due schede, al salvataggio si uniscono le modifiche a campi diversi. Quando le due schede cambiano lo stesso campo, scegli **Valore già salvato** o **Valore di questa scheda**, poi premi **Salva le scelte in bozza** e rileggi l’anteprima.

### Capire quali segnalazioni bloccano il flusso

| Segnalazione | Quando la vedi | Cosa fare |
| --- | --- | --- |
| **Da correggere prima dell’invio** | Nell’anteprima del contributore. | Correggi il problema, per esempio un titolo mancante. Premi **Salva e verifica** prima di inviare. |
| **Da decidere in redazione** | Nell’anteprima del contributore. | Puoi inviare e spiegare il dubbio nella nota. L’amministratore dovrà risolvere la questione prima di pubblicare, per esempio un parametro sconosciuto o un doppione che richiede una scelta. |
| **Blocca la pubblicazione** | Nell’anteprima dell’amministratore. | Risolvi la segnalazione e ripeti la verifica prima di confermare. |
| **Avviso** | Nell’anteprima di entrambi i ruoli. | Controlla il caso segnalato. Un avviso da solo consente l’invio e la pubblicazione. |

### Gestire i doppioni

| Caso | Come funziona | Chi decide |
| --- | --- | --- |
| **Righe dello stesso Excel** | Uno stesso link alla fonte basta per segnalare un possibile doppione, anche con titoli diversi. L’app segnala anche le righe con dati identici. Puoi scegliere quale riga tenere o selezionare **Mantieni tutte le righe**. | Il contributore può intervenire in bozza. Se lascia aperta una scelta obbligatoria, l’amministratore la risolve prima di pubblicare. |
| **Coincidenza bibliografica nello stesso Excel** | Titolo, anno e autore o ente coincidenti possono produrre un avviso anche quando le righe differiscono per altri dati, ad esempio le note. La decisione su questo avviso è facoltativa. | Chi verifica il file può confrontare le fonti e decidere se tenere le righe distinte. |
| **Riga che corrisponde a una scheda già in catalogo** | Lo stesso link basta per proporre la corrispondenza. **Confronta i dati con il catalogo** affianca i valori ricevuti e quelli già pubblicati. | L’amministratore sceglie **Mantieni come documento distinto** o **Integra nel documento**. Per integrare sceglie i valori da conservare e l’operazione usa l’ID della scheda esistente. |

## Inviare e riprendere un contributo

1. Scrivi una **Nota per l’amministratore**, se utile. Puoi segnalare un parametro da verificare, indicare una fonte o spiegare una scelta relativa a un doppione.
2. Premi **Salva e verifica**, rileggi l’anteprima, poi seleziona **Invia per approvazione**. La pratica passa **In attesa di approvazione** e la cronologia conserva il rapporto di quell’invio.
3. Se ti accorgi di un errore mentre la pratica è in attesa, scegli **Ritira per correggere** e conferma. Rientri nella stessa bozza e ritrovi le scelte salvate e il rapporto precedente.
4. Se l’amministratore restituisce il contributo, leggi la motivazione e apri **Modifiche alla restituzione**. Se la richiesta indica una riga precisa, usa il collegamento **Apri la riga**. Dopo le modifiche, premi di nuovo **Salva e verifica** e **Invia per approvazione**. Il ciclo può ripetersi e ogni invio conserva il proprio rapporto.

## Esaminare e decidere come amministratore

Apri il file in **Importa e verifica Excel**. Leggi la nota del contributore, controlla le righe da correggere e le scelte sui doppioni. Se correggi un campo, premi **Salva e verifica**. Le correzioni riguardano i dati della pratica. L’Excel originale resta scaricabile.

| Azione | Come usarla | Effetto |
| --- | --- | --- |
| **Salva bozza della decisione** | Scrivi il **Motivo della decisione**, indica eventualmente **Riga e campo** e salva per riprendere il lavoro in seguito. | La pratica resta in attesa. Solo l’amministratore che ha scritto la bozza vede il testo privato. |
| **Approva e pubblica nel catalogo** | Risolvi i blocchi e rileggi l’anteprima. Per accompagnare la pubblicazione puoi usare il campo **Nota per il contributore**. | Il catalogo applica le operazioni approvate. Puoi pubblicare direttamente anche dopo aver corretto personalmente i dati. |
| **Richiedi correzioni** | Scrivi il motivo e, se utile, una posizione come **Riga 53, Comuni**. | Il contributore legge la motivazione e ritrova nella pratica le correzioni già salvate dall’amministratore. Può modificare e reinviare. Finché la pratica attende correzioni puoi usare **Aggiungi una precisazione**. |
| **Respingi e chiudi la pratica** | Scrivi il motivo e seleziona **Conferma rifiuto definitivo**. | La pratica si chiude. Il contributore trova sotto il nome del file la motivazione, l’autore della decisione e la data. |

## Caricamento diretto dell’amministratore

1. Apri **Importa e verifica Excel**, seleziona il file e premi **Controlla il file**.
2. Verifica, correggi e salva con **Salva e verifica**. Puoi riprendere la tua bozza in seguito.
3. A verifica conclusa, premi **Approva e pubblica nel catalogo**. Il percorso parte dalla tua bozza e arriva direttamente alla pubblicazione.

### Aggiornare schede già pubblicate

Per intervenire su schede esistenti usa l’Excel di aggiornamento riservato agli amministratori. Dalla cartella del progetto, con il Python dell’ambiente virtuale, esegui il comando sostituendo `ID_CATALOGO` con l’ID della scheda.

```bash
python -m app.export_catalog correzioni.xlsx --id ID_CATALOGO
```

Il file contiene `id_catalogo` e `revisione`. Caricalo da **Importa e verifica Excel** e apri **Modifiche da salvare nel catalogo** per verificare il prima e il dopo.

- In modalità `modifica`, le celle vuote conservano i valori già pubblicati. Usa `[SVUOTA]` per cancellare un valore facoltativo nei campi che lo ammettono.
- In modalità `sostituisci`, compila tutti i dati della scheda.
- Se la scheda è cambiata da quando hai generato il file, crea un Excel di aggiornamento più recente prima di riprovare.

| Altro esito | Significato |
| --- | --- |
| **File già importato** | L’app riconosce un file identico a uno importato in precedenza, anche se il nome è cambiato. |
| **Verifica conclusa, nessuna modifica** | La conferma è terminata senza aggiungere, aggiornare o integrare schede. La pratica permette di ritrovare le schede verificate senza modifiche, quando disponibili. |

## Quando il contributore vede le modifiche dell’amministratore

| Momento | Cosa si vede nella pratica |
| --- | --- |
| **Durante la revisione** | Il contributore può consultare il rapporto della versione inviata. In cronologia può vedere l’attività di verifica. Il confronto dei valori compare alla restituzione o alla pubblicazione. |
| **Alla restituzione** | **Modifiche alla restituzione** confronta l’invio ricevuto prima di quella decisione con i dati restituiti. Accanto al valore modificato compare chi lo ha salvato, quando l’attribuzione è disponibile. In alto compare chi ha restituito la pratica. |
| **Alla pubblicazione** | **Modifiche prima della pubblicazione** confronta **l’ultimo invio** del contributore con la versione pubblicata. Mostra i campi cambiati e le decisioni sui doppioni. Anche qui l’autore compare accanto al valore modificato, quando l’attribuzione è disponibile. |

Per le modifiche storiche di cui manca l’attribuzione, il confronto mostra **Autore della modifica non registrato**.

### Esempio di correzione e reinvio

1. Il contributore invia alla riga 53 un documento dal titolo **Indagine sui suoli**.
2. Un’amministratrice cambia il titolo in **Indagine sui suoli del Lazio** e preme **Salva e verifica**.
3. Un altro amministratore restituisce la pratica. Nel campo **Riga e campo** indica **Riga 53, Comuni** e nel motivo chiede di verificare il comune. Il contributore vede il titolo prima e dopo, chi lo ha corretto e chi ha restituito la pratica. Dal messaggio può aprire la riga 53.
4. Il contributore corregge il comune, conserva il titolo aggiornato e reinvia. L’amministratore pubblica i dati così come sono stati reinviati.
5. Il titolo ora coincide con quello dell’ultimo invio. Per risalire alla modifica amministrativa, il contributore apre la **Cronologia del contributo** e sceglie **Vedi i dati alla restituzione** accanto a quella decisione.

## Dove trovare il file originale e i rapporti

| Dove | Cosa trovi |
| --- | --- |
| **Cronologia del contributo** | L’Excel originale, le azioni con utente e data, **Rapporto di questa versione** per i singoli invii e la pubblicazione, **Vedi i dati alla restituzione** per ogni richiesta di correzioni. |
| **Storico delle importazioni**, lato amministratore | **Vedi correzioni e doppioni** per consultare le correzioni di contenuto, le integrazioni nelle schede esistenti e le scelte sui doppioni nello stesso file. Le normalizzazioni di formato, come il cambio di separatore, sono escluse dal conteggio delle correzioni di contenuto. |
| **Provenienza delle importazioni**, nella scheda del catalogo | Il file, il foglio, il numero di riga, la data e l’account che ha caricato l’Excel, quando registrato. |
