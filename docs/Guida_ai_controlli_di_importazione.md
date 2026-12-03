# Atlante del Fondo · Controlli e correzioni dell’importazione Excel

Questa guida descrive i controlli applicati durante l’importazione dal browser, gli errori bloccanti, gli avvisi, le proposte di correzione e le decisioni sui doppioni. Le tabelle comprendono il template corrente, i contributi storici supportati e gli Excel di aggiornamento. Per caricare un file o preparare un aggiornamento, consulta la [guida all’app](Guida_Atlante_del_Fondo.md#importare-un-file).

## Leggere l’anteprima

Dopo **Controlla il file**, apri il documento interessato. Nel template corrente le righe da importare iniziano alla riga 7. La segnalazione usa il numero di riga del foglio e, quando disponibili, indica la colonna e il valore letto. Per comuni e parametri, ogni voce da correggere mostra il testo letto e la sua posizione nella cella. Il titolo del gruppo dei parametri indica la matrice.

| Segnalazione o stato | Che cosa significa | Come procedere |
| --- | --- | --- |
| **Errore bloccante** e **Da correggere** | Almeno un dato impedisce il salvataggio. Un solo errore blocca l’intero Excel. | Correggi la riga o il file e ripeti il controllo. |
| **Avviso** | Il documento è caricabile se gli altri controlli e le scelte richieste sono completati. | Verifica il dato sulla fonte. Puoi confermare con gli avvisi presenti. |
| **Da verificare** | Il documento richiede una decisione, una proposta da controllare o la risoluzione di un problema generale del file. | Completa le scelte indicate e premi **Salva e verifica**. |
| **Pronto** | Il documento supera i controlli e può avere avvisi. | Rileggi i campi in **Modifica i dati** e conferma quando il file è pronto. |
| **Invariato** | Un aggiornamento produce gli stessi valori già in catalogo. | Verifica che il documento sia quello desiderato. |
| **Escluso** | Hai scelto un’altra riga fra i doppioni dello stesso file. | Controlla le righe conservate nel gruppo. |

Il riepilogo conta i documenti, anche quando una riga ha più segnalazioni. Un documento può essere contato sia fra i pronti sia fra quelli con avvisi. I problemi generali compaiono in **Controlli del file** e possono tenere in sospeso tutti i documenti.

Per un problema nella struttura del file, come un’intestazione obbligatoria mancante, correggi il foglio Excel e ricaricalo. Per regioni, province, comuni e parametri puoi intervenire sulla singola voce. Per gli altri campi apri **Modifica i dati** o usa la proposta indicata.

## Errori bloccanti nei dati

Per salvare un documento servono il **titolo** e almeno una **regione**. La regione può essere ricavata da una provincia o da un comune riconosciuto. Per ogni nuovo documento salvato l’Atlante genera un codice progressivo, a partire da `AF-00001`.

| Campo o caso | Quando blocca | Come risolvere |
| --- | --- | --- |
| Titolo | Il titolo manca nei dati da salvare. | Inserisci il titolo riportato nella fonte. |
| Regione assente | Il campo Regione è vuoto e le altre aree compilate non permettono di ricavarla. | Indica almeno una regione oppure una provincia o un comune riconosciuto. |
| Tipologia del documento | Il valore compilato è sconosciuto. | Scegli una voce del vocabolario oppure lascia vuoto il campo se il dato manca. |
| Anno | Il valore ha un formato diverso da quattro cifre oppure è fuori dall’intervallo **1000–2200**. | Indica l’anno di pubblicazione. Un intervallo può appartenere al periodo di campionamento, da verificare sulla fonte. |
| Data dei vecchi contributi | Il campo `data` è illeggibile oppure indica un anno diverso da quello di `anno`. | Riporta un solo anno di pubblicazione coerente nei campi presenti. |
| Periodo di campionamento | Il testo supera **120 caratteri**. | Riassumi le date o il periodo nella cella. |
| Tipo di fondo | Il valore compilato è fuori vocabolario. | Usa `naturale`, `antropico` o `naturale \| antropico`. |
| Territorio sconosciuto | Un nome o codice di regione, provincia o comune resta irrisolto. Comprende refusi e più comuni letti come un’unica voce. | Applica la corrispondenza proposta o correggi il campo. Separa le voci con `\|`. |
| Territorio ambiguo | Un nome identifica più aree e il contesto non basta a scegliere. | Seleziona il territorio con la provincia corretta oppure usa il nome qualificato proposto dall’anagrafica. |
| Gerarchia territoriale incompatibile | Un comune è incompatibile con la provincia o la regione dichiarata, oppure una provincia con la regione. | Verifica tutti i territori coinvolti e scegli il ramo coerente con la fonte. |
| Lista territoriale con voci vuote | Sono presenti separatori consecutivi, iniziali o finali, per esempio `Frascati \| \| Marino`. | Elimina le voci vuote e conserva i comuni effettivamente dichiarati. |
| Matrice fuori vocabolario | La matrice compilata è sconosciuta. Durante un aggiornamento sono accettati anche i nomi storici già associati al documento. | Usa una matrice disponibile nel menu o verifica il documento esistente. |
| Chiave di matrice in conflitto | Due nomi diversi producono la stessa chiave interna nel catalogo. | Controlla i nomi delle matrici coinvolte e la loro registrazione nel catalogo. |
| Parametri senza matrice | Una colonna `parametri_matrice_n` contiene voci e la corrispondente `matrice_n` è vuota. | Associa la matrice riportata nella fonte o correggi l’elenco. |
| Parametro sconosciuto | Una voce resta irrisolta dopo la ricerca tra codici, etichette e sinonimi. | Correggi il valore o registra il parametro o un suo sinonimo da **Vocabolari**, poi ripeti il controllo. |
| Parametro sconosciuto troppo lungo | La voce irrisolta supera **80 caratteri**. | Verifica se la cella contiene un elenco da separare o una descrizione da sostituire con un codice. |
| Link del template corrente | La cella contiene un URL non valido oppure un elemento vuoto fra i separatori. | Inserisci URL HTTP o HTTPS completi, con un dominio valido, senza spazi o credenziali. Separa gli URL con `\|`. |
| Colonne alternative discordanti | Due colonne riconosciute come lo stesso dato contengono valori incompatibili. | Allinea i valori nell’Excel oppure correggi il campo nell’anteprima. |
| Tipologie discordanti nei contributi storici | `tipologia_documento` e `tipo_fonte` indicano classificazioni riconosciute ma incompatibili. | Scegli la tipologia corretta sulla fonte. |
| Vecchio `tipo_fonte` sconosciuto con tipologia compilata | La colonna storica contiene una dicitura sconosciuta mentre `tipologia_documento` è compilata. | Correggi o rimuovi la dicitura storica incoerente. |
| Carattere NUL | Una cella contiene il carattere di controllo NUL. | Riscrivi o ripulisci la cella nel file e ricarica l’Excel. |

### Fonti nei tracciati storici e di aggiornamento

I contributi supportati possono contenere `link_pdf`, `link_pubblicazione`, `riferimento_archivio` e `etichette_link`. A questi campi si applicano anche i controlli seguenti.

| Caso | Quando blocca | Come risolvere |
| --- | --- | --- |
| URL non valido | Un link destinato al web è privo di schema o dominio valido, contiene spazi o credenziali, oppure usa una porta non valida. | Incolla l’URL completo della fonte. |
| Riferimento d’archivio | Un riferimento interno contiene un URL web che va indicato tra i link. | Sposta l’indirizzo nel campo web appropriato. |
| Lista di link con una voce vuota | Un separatore `\|` è iniziale, finale o ripetuto. | Correggi i separatori dell’elenco. |
| Numero di etichette | Le etichette separate sono presenti in un numero diverso dai link di `link_documento`. | Associa un’etichetta a ciascun link. |
| Etichette discordanti | L’etichetta incorporata nel riferimento e quella nella colonna separata differiscono. | Riporta un’etichetta coerente. |
| Etichetta troppo lunga | L’etichetta supera **100 caratteri**. | Riduci l’etichetta. |
| Elenco di riferimenti illeggibile | Una cella tecnica esportata con prefisso `\|JSON\|` è stata alterata e il formato non è più riconoscibile. | Esporta una nuova copia del documento oppure modifica i riferimenti dal browser. |
| Destinazione ripetuta con tipi diversi | La stessa destinazione è dichiarata, per esempio, sia come PDF sia come pagina di pubblicazione. | Scegli il tipo di fonte appropriato e correggi le occorrenze discordanti. |

## Errori negli Excel di aggiornamento

Usa il file generato con `app.export_catalog` per aggiornare i documenti tramite ID. Se la colonna `id_catalogo` contiene almeno un ID, il controllo tratta l’intero Excel come un file di aggiornamento.

| Caso | Quando blocca | Come risolvere |
| --- | --- | --- |
| ID mancante | Una riga del file di aggiornamento ha `id_catalogo` vuoto. | Compila l’ID esportato del documento. |
| ID non valido | L’identificativo ha un formato diverso dal codice AF progressivo. | Usa il codice esportato dall’Atlante, per esempio `AF-00001`. |
| ID inesistente | L’ID da modificare o sostituire è assente dal catalogo attivo. | Esporta il documento dal catalogo che stai usando. |
| ID accorpato | L’ID è stato ritirato dopo un accorpamento. | Usa il documento attivo indicato nella segnalazione. |
| ID ripetuto nel file | Più righe usano lo stesso ID di catalogo. | Riunisci le modifiche del documento in una riga. |
| Operazione e ID incoerenti | Un inserimento usa un ID esistente o un ID riservato all’aggiornamento, oppure una modifica o sostituzione richiede un ID esplicito. | Usa il tracciato e l’operazione previsti per il documento. |
| Operazione sconosciuta | Il valore di `operazione` è diverso da `inserisci`, `modifica` o `sostituisci`. | Scegli un’operazione ammessa. |
| Revisione superata | Il documento è cambiato rispetto alla revisione contenuta nell’Excel. | Genera un nuovo file di aggiornamento e riporta le modifiche da applicare. |
| Svuotamento non ammesso | `[SVUOTA]` è usato fuori dall’operazione `modifica` oppure su un campo che non lo ammette, come il titolo. | Usa il comando sui soli campi facoltativi modificabili. |
| Rimozione di matrice incoerente | `rimuovi_matrici` indica una matrice assente, usa un’operazione diversa da `modifica` oppure elenca una matrice ridefinita nella stessa riga. | Indica una matrice già associata e lascia vuota la coppia che la ridefinisce. |
| Riferimenti locali discordanti | Nei contributi storici `riferimento_riga` e il vecchio `id` sono entrambi compilati e diversi. | Usa un riferimento locale coerente per la riga. |

Per `operazione=modifica`, una cella vuota conserva il dato già presente in catalogo. Per cancellare un dato facoltativo scrivi `[SVUOTA]` nel campo ammesso. Nel browser, svuota il campo in **Modifica i dati** e premi **Salva e verifica**. **Modifiche da salvare nel catalogo** mostra il valore precedente e indica **Campo svuotato**. Questo vale anche per la tipologia del documento. Per un nuovo documento, la tipologia vuota viene salvata come dato assente.

## Avvisi che permettono l’importazione

Gli avvisi seguenti consentono il salvataggio quando il file supera gli altri controlli e le scelte richieste sono state verificate.

| Caso | Che cosa succede |
| --- | --- |
| Tipologia del documento assente | Il valore resta assente nel catalogo, salvato come `NULL`. |
| Anno assente | L’anno resta senza valore. |
| Tipo di fondo assente | Il tipo di fondo resta senza valore. |
| Nessuna matrice indicata | Il documento può essere importato con l’elenco delle matrici vuoto. |
| Fonte assente | Il documento può essere importato con l’elenco delle fonti vuoto. |
| Matrice ripetuta | I parametri delle occorrenze della stessa matrice vengono riuniti. |
| Parametro ripetuto | Il parametro viene conservato una volta per matrice. |
| Territorio ripetuto | Il territorio viene conservato una volta. |
| Riferimento ripetuto con lo stesso tipo | La destinazione viene conservata una volta. |
| Lista non territoriale con una voce vuota | L’Atlante segnala le voci vuote nei parametri, nelle etichette e in `rimuovi_matrici`. I valori presenti restano soggetti ai controlli del campo. Per esempio, `AS \| \| PB` produce un avviso se matrice e parametri sono validi. |
| Sovrapposizione territoriale storica | Un’area è risolta tramite una sovrapposizione parziale ammessa dall’anagrafica. L’associazione viene salvata con l’indicazione **Da verificare**. |
| Vecchio `tipo_fonte` sconosciuto con tipologia vuota | La dicitura storica viene segnalata e la tipologia rimane assente. |
| Colonne dismesse del vecchio tracciato | Le colonne `mese`, `data_mese`, `publication_month`, `scala_territoriale`, `ambiti_dichiarati`, `allegato_di`, `approvato_da`, `aggiorna` e `correlato_a` vengono segnalate e ignorate. |
| Foglio Esiti di un vecchio file | Il foglio viene segnalato e ignorato. |

Nelle celle Excel di regione, provincia, comune e anno, un singolo `-` o `?` vale come cella vuota.

Una matrice indicata può avere i parametri vuoti. Sottotitolo, autore, sintesi, periodo di campionamento, descrizione dell’area e note sono facoltativi e la loro assenza, da sola, consente l’importazione.

## Scelte da verificare prima della conferma

| Caso | Decisione o azione richiesta |
| --- | --- |
| Righe con gli stessi dati o un link condiviso nel file | Scegli la riga da importare oppure **Mantieni tutte le righe**. |
| Possibile doppione nel catalogo | Cerca il titolo **Possibile doppione** su sfondo giallo. Scegli **Mantieni come documento distinto** oppure **Integra nel documento**. |
| Dati discordanti durante un’integrazione | L’etichetta **Valori diversi** segnala i campi da confrontare. In **Valore da conservare** scegli per ogni campo tra il dato in catalogo e quello nel contributo. |
| Documento candidato non più disponibile | Ripeti il controllo e scegli un candidato dell’anteprima corrente. |
| Più righe da integrare nello stesso documento | Riunisci i contributi in una riga oppure caricali in file separati, verificando il risultato di ciascuno. |
| Correzione proposta per un dato errato | Applica la proposta o correggi direttamente il valore, poi verifica l’esito. |
| Modifiche manuali o decisioni appena cambiate | Premi **Salva e verifica** per ricalcolare l’anteprima. |
| Proposta o caso di doppione cambiato | Rivedi le scelte nell’anteprima aggiornata. Una decisione precedente può diventare superata dopo una modifica dei dati. |

Per i doppioni il controllo richiede una decisione anche quando i dati del documento sono validi. Una scelta incompleta continua a impedire la conferma. Un file identico a uno già importato viene riconosciuto tramite la sua impronta e apre **File già importato**, da cui ritrovare i documenti.

## Problemi del file e limiti tecnici

Alcuni problemi vengono rilevati prima di aprire l’anteprima. Gli altri compaiono in **Controlli del file**. Un messaggio sopra i conteggi segnala quando un problema generale blocca l’intero file, anche con zero righe errate.

| Problema | Come procedere |
| --- | --- |
| Nessun file, più file o estensione diversa da `.xlsx` | Scegli un solo file Excel supportato. |
| File danneggiato, cifrato, con macro o con una struttura interna non valida | Aprilo e salvalo come cartella `.xlsx` leggibile, usando il template corrente per i dati. |
| Foglio Documenti mancante | Copia i dati nel foglio **Documenti** del template. |
| Tabella del template non leggibile | Scarica il template e copia i contributi nella tabella sotto gli esempi. |
| Intestazione vuota, ripetuta o sconosciuta | Usa le intestazioni del template o i nomi alternativi supportati. Le colonne vuote intermedie vanno rimosse o intestate. |
| Intestazione obbligatoria mancante | Per un nuovo contributo serve la colonna del titolo. Per un aggiornamento serve `id_catalogo`. |
| Dati oltre l’ultima intestazione | Aggiungi l’intestazione appropriata o sposta i valori sotto le colonne corrette. |
| File senza intestazioni o senza documenti | Compila almeno una riga caricabile. Le descrizioni, gli esempi e le righe vuote vengono esclusi dalla lettura del template. |
| Dimensioni oltre i limiti | Riduci righe, colonne o contenuto del file rispettando le soglie sotto riportate. |

### Soglie del caricamento web

| Controllo | Limite |
| --- | --- |
| File per importazione | **1** |
| Dimensione del file caricato | **8 MiB**, pari a 8.388.608 byte |
| Righe di Documenti lette dal caricamento | **5.000 righe di dati** oltre all’intestazione |
| Colonne | **120** per foglio |
| Ultima riga fisica ammessa | **5.006** per foglio, comprese le righe iniziali del template |
| Contenuto decompresso della cartella Excel | **32 MiB** |
| Componenti interni della cartella Excel | **512** |
| Celle complessivamente coperte da intervalli uniti | **10.000** per foglio |

I limiti considerano anche le celle formattate salvate nel file. Nel template corrente le righe 1–6 precedono i dati. Nei contributi con intestazione in riga 1, il controllo del foglio ammette l’intestazione più 5.000 righe di dati. Sono rifiutati anche archivi con componenti duplicati o cifrati, riferimenti di cella non validi e dichiarazioni XML non ammesse.

L’app legge il risultato della formula salvato nel file. Se il risultato manca, l’anteprima indica la cella. Nel titolo e nei campi tecnici questo impedisce la conferma. Negli altri campi modificabili compare un avviso e continuano ad applicarsi le regole del campo, compreso il requisito territoriale. Ricalcola e salva il file in Excel oppure inserisci il valore corretto nell’anteprima, se il campo è modificabile. Un errore Excel come `#REF!` o `#N/A` in una colonna utilizzata blocca sempre l’importazione fino alla correzione.

## Problemi dell’anteprima e del salvataggio

| Caso | Che cosa fare |
| --- | --- |
| Anagrafica territoriale o vocabolario dei parametri illeggibile | Correggi la configurazione o i dati del catalogo e ripeti il controllo. |
| Catalogo non leggibile o piano di importazione non preparabile | Verifica il catalogo attivo e riapri l’importazione dopo aver risolto il problema. |
| Decisioni riferite a un altro file o a una riga assente | Riapri l’anteprima del file corretto e reinserisci le scelte. |
| Decisioni sui doppioni usate in un flusso incompatibile | Rivedi il contributo nel suo flusso. Il confronto dei nuovi contributi Excel usa le decisioni sui doppioni. |
| Anteprima o modulo scaduto | Accedi di nuovo e riapri il file da **Importa e verifica Excel**. Le scelte salvate restano nel database. |
| Pagina superata | Usa l’anteprima corrente prima di confermare. |
| Documento, anagrafica, vocabolario o confronto dei doppioni cambiato durante il controllo | Ripeti la verifica e rileggi il risultato aggiornato. |
| Catalogo temporaneamente occupato | La bozza resta disponibile. Attendi, premi **Salva e verifica** e conferma di nuovo. |
| Salvataggio fallito | Le scritture dell’importazione vengono annullate. Premi **Salva e verifica** e riprova dopo aver risolto la causa indicata. |

Il controllo e le correzioni in anteprima preparano i dati da salvare. La scrittura nel catalogo avviene dopo **Approva e pubblica nel catalogo**, in un’unica transazione per il file.

## Riconoscere e correggere i territori

L’app separa le aree della cella e cerca ogni voce nell’anagrafica al livello compilato. Per esempio, in `area_comune` cerca un comune. Il confronto uniforma maiuscole, accenti e separatori e usa nomi ufficiali, nomi alternativi e codici presenti nell’anagrafica. Per elencare più voci nel template usa `|`.

1. **Nome o codice riconosciuto.** L’app usa la corrispondenza quando è univoca e coerente con le province e le regioni indicate. Per un omonimo mostra le alternative con il loro percorso territoriale. Per esempio, `Castro` si risolve come comune della provincia di Lecce se quella provincia è indicata.
2. **Territorio riconosciuto in un’altra provincia o a un altro livello.** L’anteprima mostra quali campi cambierebbero. Se la proposta implica un conflitto con altre aree dichiarate, **Sostituisci** rimuove le aree indicate nell’opzione e **Mantieni anche** le conserva insieme al territorio scelto. Apri il confronto per verificare le modifiche prima di applicarle.
3. **Possibile refuso.** L’app cerca nomi ufficiali simili dello stesso livello, compatibili con il contesto territoriale. Considera grafie normalizzate da 4 a 55 caratteri. Per i refusi la differenza di lunghezza rispetto al nome ufficiale può essere di due caratteri al massimo. La soglia è **88%**. Se più candidati raggiungono la soglia, propone il primo solo se supera il secondo di almeno **5 punti percentuali**.

Per i nomi composti l’app considera anche un testo che coincide con una parte iniziale del nome ufficiale delimitata da un separatore. Assegna 100 a questa corrispondenza se è compatibile con le aree dichiarate e il completamento rispetta le altre voci della cella. Anche in questo caso vale il distacco di 5 punti quando più candidati raggiungono la soglia.

Il contesto restringe il confronto ai rami pertinenti. Il distacco richiesto evita un suggerimento univoco quando le prime due alternative hanno punteggi vicini. Se la proposta manca o la fonte indica un altro territorio, apri la ricerca accanto alla singola regione, provincia o comune.

Con provincia di **Roma** e una cella che contiene `Genzano di Roma | Frascat | Marino | Grottaferata`, i due refusi compaiono separatamente. Puoi applicare la proposta per una voce e controllare l’altra nella stessa anteprima.

| Posizione | Valore letto | Proposta |
| --- | --- | --- |
| Voce 2 di 4 | Frascat | Frascati |
| Voce 4 di 4 | Grottaferata | Grottaferrata |

### Comuni scritti senza separatore

L’app cerca prima il nome completo della voce. Un nome composto riconosciuto, come `Albano Laziale`, identifica un comune.

Per un testo scritto con soli spazi fra i nomi, l’app verifica se esiste un’unica divisione completa in comuni distinti, con nomi registrati e compatibili con le province o regioni dichiarate. Il controllo esamina fino a 16 parole e 200 caratteri. Con provincia Roma, `Frascati Marino Albano Laziale` può dare **Separa in Frascati, Marino e Albano Laziale**. Controlla i nomi sulla fonte e scegli la proposta. I comuni saranno inseriti nella bozza nella posizione della voce originaria.

Se la divisione è ambigua puoi cercare più comuni, selezionarli nell’ordine in cui compaiono nella fonte e premere **Sostituisci la voce**. Quando i nomi sono uniti da **e** o da un ritorno a capo, l’app può già separarli in fase di lettura se ciascuna parte identifica con certezza un territorio coerente.

Se più comuni uniti da **e** o da un ritorno a capo sono riconosciuti con certezza, l’anteprima indica le province mancanti all’interno delle regioni già coperte dalle province dichiarate. Con **Caserta** come provincia e `Villa Literno (CE) e Giugliano in Campania (NA)` come singola voce, l’avviso indica che manca **Napoli** per **Giugliano in Campania**. **Separa i comuni e aggiungi Napoli** modifica quella voce e aggiunge Napoli accanto a Caserta in bozza. Puoi applicare la proposta prima o dopo le correzioni delle altre voci. **Annulla** ripristina la voce e rimuove le province aggiunte esclusivamente per quella proposta. Premi **Salva e verifica** dopo aver preparato le correzioni.

### Applicare una proposta o modificare il campo

Per regioni, province, comuni e parametri il conteggio distingue le voci riconosciute da quelle da correggere. Aprendo la riga, la dicitura rossa «errore nel campo» è seguita dal nome della colonna Excel in grassetto. Un parametro sconosciuto che il contributore può lasciare alla verifica dell’amministratore è evidenziato in giallo. La riga mostra **Correzione da salvare** quando hai preparato tutte le correzioni richieste. Per ogni occorrenza puoi leggere **Valore nel file** e confrontarlo con la **Proposta**. Le occorrenze ripetute si correggono singolarmente. Il conteggio del campo segue le scelte in bozza. I totali dei documenti in alto si aggiornano dopo la verifica dell’intero file.

| Comando | Effetto |
| --- | --- |
| **Sostituisci con…** o **Separa in…** | Sostituisce una singola voce con uno o più valori proposti, nella stessa posizione. Ad esempio, per `MOLISE-ABRUZZO` puoi scegliere **Separa in Molise e Abruzzo**. Un nome ufficiale composto viene cercato per intero prima di valutarne la divisione. |
| **Cerca…** | Apre la ricerca nel registro del campo. Scegli uno o più risultati, poi premi **Sostituisci la voce**. **Chiudi** scarta la selezione ancora aperta. |
| **Rimuovi questa voce** e **Annulla** | Rimuovono o ripristinano la singola occorrenza nella bozza. |
| **Modifica i dati** | Apre tutti i campi nell’ordine del template. Negli elenchi puoi cliccare un nome per sostituirlo, usare la × per rimuoverlo o aggiungere voci con la ricerca. I campi modificati vengono inclusi nella verifica. |
| **Apri Vocabolari** | Apre la gestione dei parametri in una nuova scheda. Dopo aver registrato un termine o un sinonimo, torna all’anteprima e ripeti la verifica. |
| **Salva e verifica** | Il pulsante nella barra dell’anteprima resta visibile durante lo scorrimento e ricalcola errori, avvisi e doppioni. Sotto **Modifica i dati**, apri **Correzione applicata**. Il rosso barrato indica la parte rimossa, il verde la parte aggiunta. |

**Comuni corretti, provincia da completare.** Se il file indica Pescara e comprende anche Francavilla al Mare, Torrevecchia Teatina e Ripa Teatina, i tre nomi sono riconosciuti. Il problema riguarda `area_provincia`. Quando altri comuni della riga appartengono a Pescara, **Aggiungi Chieti** conserva Pescara e copre tutti e tre i comuni con un’unica scelta. Se correggi un comune a mano, la proposta resta disponibile per gli altri interessati. Puoi annullarla prima della verifica. La stessa regola raggruppa più province riconosciute che richiedono la stessa regione.

**Annulla** resta disponibile anche dopo una modifica manuale a uno dei campi coinvolti. Se una provincia o una regione serve a più proposte attive, l’annullamento di una conserva l’area per le altre. Quando una correzione o un annullamento tocca un campo con una selezione aperta, l’app ti riporta a quella selezione. Puoi applicarla o chiuderla prima di continuare.

Quando il registro ammette più interpretazioni, come un nome presente a livelli diversi, controlla i campi coinvolti nella singola alternativa territoriale. Seleziona l’alternativa desiderata. **Annulla** la ritira e **Salva e verifica** controlla e registra le scelte.

## Riconoscere e correggere i parametri

L’app cerca il valore tra codici, etichette e sinonimi registrati. Uniforma maiuscole e spazi, preservando i qualificatori analitici. Per esempio, associa `Arsenico` ad `AS` e `CR VI` a `CR_VI`. Cromo totale e cromo esavalente identificano due parametri distinti.

Per un valore sconosciuto, calcola la somiglianza con le grafie registrate. Tiene il punteggio più alto per ciascun codice e mostra fino a **tre candidati** che raggiungono il **62%**, a partire dal più simile. Con il vocabolario di base, `Arsenicco` produce **Arsenico (`AS`)** al 94,1% e **Selenio (`SE`)** al 62,5%. Ogni candidato è una scelta esplicita per quella posizione. Confronta nome e codice con la fonte prima di sostituire il valore. Con **Cerca un altro parametro** puoi cercare per codice, nome o sinonimo tra le voci registrate. Per esempio, puoi correggere la seconda occorrenza di un refuso anche se la prima richiede ancora una verifica.

L’app può proporre anche di separare termini. Per esempio, se la fonte elenca due parametri distinti, `CR VI e AS` può diventare `CR_VI | AS`. Se il termine è un sinonimo da conservare o identifica un nuovo parametro, usa **Apri Vocabolari**. Dopo averlo registrato, torna all’anteprima e premi **Salva e verifica**. [Come registrare voci e sinonimi](Guida_Atlante_del_Fondo.md#consultare-e-aggiornare-i-vocabolari)

## Calcolare la somiglianza tra grafie

Per i refusi territoriali e analitici, il calcolo usa `SequenceMatcher` di Python. Cerca il blocco consecutivo di caratteri uguali più lungo e ripete il confronto sulle parti che lo precedono e lo seguono. Conta i caratteri condivisi nei blocchi trovati, rispettando l’ordine in cui compaiono nelle due grafie.

```text
Punteggio (%) = 100 × (2 × caratteri corrispondenti) / (lunghezza A + lunghezza B)
```

| Grafia nel file | Grafia di riferimento | Caratteri corrispondenti | Calcolo |
| --- | --- | --- | --- |
| `Frascat` | `Frascati` | 7 nel blocco `frascat` | 100 × 14 / 15 = **93,3%** |
| `Grottaferata` | `Grottaferrata` | 12 nei blocchi `grottafer` e `ata` | 100 × 24 / 25 = **96%** |

## Individuare i possibili doppioni

L’Atlante controlla il file già importato tramite la sua impronta SHA-256. Se i byte coincidono, apre l’importazione precedente anche quando il file ha un altro nome. Durante la revisione, segnala le righe con lo stesso indirizzo alla fonte e le righe valide con dati identici. Il link condiviso compare anche sulle righe con errori. Per decidere, correggi i dati e verifica le scelte. Puoi indicare quale riga tenere o scegliere **Mantieni tutte le righe**.

Per confrontare i nuovi documenti validi con il catalogo, basta una delle seguenti combinazioni.

| Segnale | Condizione per mostrare il candidato |
| --- | --- |
| Stesso PDF | Stesso collegamento diretto al PDF, anche con titoli diversi. |
| Stessa pagina web | Basta lo stesso indirizzo completo della pagina, anche se gli altri dati differiscono. Due pagine diverse dello stesso sito restano distinte. |
| Stesso titolo | Titolo uguale dopo la normalizzazione e almeno un dato in comune tra anno, autore o ente, pagina di pubblicazione e riferimento d’archivio. |
| Titolo simile | Almeno un dato in comune tra quelli della riga precedente e stesse matrici con gli stessi parametri per ciascuna matrice. Occorre almeno un parametro. |

### Calcolare la somiglianza tra titoli

Il confronto tra titoli normalizza maiuscole, accenti e punteggiatura. Per calcolare il punteggio serve che ciascun titolo normalizzato abbia almeno **12 caratteri** e **due parole distinte**. Quando entrambi contengono numeri, devono avere lo stesso insieme di numeri.

L’Atlante aggiunge un separatore all’inizio e alla fine del testo normalizzato e forma un insieme di sequenze di tre caratteri, chiamate **trigrammi**. Il punteggio usa solo le sequenze distinte.

```text
Punteggio (%) = 100 × (2 × trigrammi in comune) / (trigrammi di A + trigrammi di B)
```

Per esempio, *Valori di fondo dei suoli del Lazio* e *Valori di fondo dei suoli nel Lazio* hanno 32 trigrammi in comune, su 33 e 35 rispettivamente. Il punteggio è **94,1%** e supera la soglia dell’**82%**. La proposta di doppione richiede anche gli altri dati previsti dalla regola applicabile.

Apri il documento candidato e apri **Confronta i dati con il catalogo** nel riquadro del possibile doppione. Scegli **Mantieni come documento distinto** oppure **Integra nel documento**. In caso di integrazione, indica quale valore conservare quando i dati differiscono. L’aggiornamento usa l’ID del documento in catalogo.

## Verificare le scelte e salvare

Per regioni, province, comuni e parametri puoi raccogliere più correzioni nella bozza e annullarle singolarmente. Se ripristini tutti i valori e le scelte già verificati, la barra torna allo stato precedente. Per verificare nuove correzioni, premi **Salva e verifica** e rileggi le differenze in **Correzione applicata**.

**Approva e pubblica nel catalogo** diventa disponibile quando tutti gli errori bloccanti sono risolti e le scelte richieste sono complete. L’Atlante ricontrolla il piano prima del salvataggio e, se è cambiato, riapre la revisione. Il salvataggio avviene in un’unica transazione. Lo **Storico delle importazioni** permette di risalire al file, al foglio, alla riga e ai dati letti e normalizzati, con le correzioni e le decisioni registrate.

| Controllo | Dove trovarlo nel codice |
| --- | --- |
| Validazione e scelta dei campi nell’anteprima | [`import_validation.py`](../app/import_validation.py) · [`import_preview.py`](../app/import_preview.py) |
| Proposte territoriali e analitiche | [`territory_assistance.py`](../app/territory_assistance.py) · [`parameter_catalog.py`](../app/parameter_catalog.py) · [`import_assistance.py`](../app/import_assistance.py) |
| Confronto e gestione dei doppioni | [`import_duplicates.py`](../app/import_duplicates.py) · [`import_reconciliation.py`](../app/import_reconciliation.py) |
| Codici delle segnalazioni e gravità | [Guida al codice](Guida_al_codice.md#diagnostica-del-caricamento-excel) |

Un contributore può inviare alla revisione anche un parametro sconosciuto o un possibile doppione e allegare una nota. Questi controlli restano bloccanti per la pubblicazione. Soltanto l’amministratore può arricchire il vocabolario o integrare un documento esistente.
