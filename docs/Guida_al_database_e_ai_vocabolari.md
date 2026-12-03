# Atlante del Fondo · Database e vocabolari

**Versione 4.0.48**. Per compilare e importare un contributo segui la [guida all’app](Guida_Atlante_del_Fondo.md). Per seguire il passaggio dall’Excel alla transazione consulta la [guida al codice](Guida_al_codice.md#come-entra-un-documento-da-excel).

## File del catalogo e avvio

L’installazione predefinita usa `data/catalogo.sqlite3`. Al primo avvio `init_db()` crea le tabelle SQLAlchemy e popola aree, sinonimi e corrispondenze territoriali dai CSV in `seed/`. Le tabelle dei documenti partono vuote. Nei successivi avvii `DATABASE_URL` può puntare allo stesso file o a un altro catalogo compatibile. Con Docker Compose il percorso è `/app/data/catalogo.sqlite3` nel volume `atlante-catalogo`. [`database.py`](../app/database.py) · [`config.py`](../app/config.py) · [`docker-compose.yml`](../docker-compose.yml)

SQLite usa le chiavi esterne su ogni connessione. All’avvio viene controllata l’integrità dei riferimenti. Lo schema attuale si legge in `models.py`. Un catalogo esistente compatibile può contenere le colonne storiche `documents.publication_month`, `documents.territorial_scale` e `document_areas.scope_role`. Il modello attuale usa i campi documentati qui e ricava la copertura dalle aree collegate. [`models.py`](../app/models.py) · [`database.py`](../app/database.py)

## Le 23 tabelle spiegate una per una

Questa sezione aiuta a leggere il database anche senza familiarità con SQL. Descrive lo schema della versione 4.0.48. Gli esempi di documenti sono dimostrativi. Le corrispondenze territoriali si riferiscono all’anagrafica distribuita con questa versione.

Una **tabella** contiene righe dello stesso tipo, ad esempio documenti o territori. Una **chiave primaria** identifica una riga. Una **chiave esterna** collega una riga a quella di un’altra tabella. Una tabella di associazione permette di collegare più elementi, come uno studio e i suoi comuni.

Per orientarti rapidamente, parti da `documents` per leggere le schede, da `contributions` per ritrovare gli Excel caricati e da `document_origins` per ricostruire da quale file e da quale riga arriva una scheda.

### Territori

#### `areas`

**Risponde alla domanda «Quali territori conosce l’Atlante e dove si trovano?»** Contiene una riga per ciascuna regione, provincia o comune, con nome, tipo, codice territoriale e identificativo interno. `is_historical` indica le aree storiche.

Il campo `parent_id` collega ogni territorio al livello superiore. Per esempio, Frascati rimanda alla provincia di Roma, che rimanda al Lazio. Questo permette di risalire dal comune alla regione quando nell’Excel è indicato soltanto un comune riconosciuto.

`id` è l’identificativo interno usato nei collegamenti del database. `code` è il codice territoriale, conservato come testo per mantenere anche gli zeri iniziali. Entrambi compaiono nell’esempio di `area_relations` più sotto.

#### `area_aliases`

**Conserva i nomi alternativi e le sigle riconosciuti per uno stesso territorio.** Collega la grafia alternativa all’area tramite `area_id`. Per esempio, la sigla `AG` permette di riconoscere Agrigento.

Il caricamento normalizza le grafie. In SQLite potresti quindi leggere un alias in minuscolo o con trattini. Il nome visualizzato dell’area si trova in `areas.name`.

#### `area_relations`

**Registra le corrispondenze tra territori la cui delimitazione è cambiata nel tempo.** Nella versione 4.0.48 contiene una relazione già caricata dall’anagrafica di riferimento.

| Campo | Valore nell’anagrafica distribuita | Significato |
| --- | --- | --- |
| `id` | `1` | Identificativo della relazione. |
| `source_id` | `8027` | Rimanda alla riga di Carbonia-Iglesias in `areas`. |
| `target_id` | `127` | Rimanda alla riga di Sud Sardegna in `areas`. |
| `relation_type` | `partial_overlap` | I territori hanno una sovrapposizione parziale. |
| `valid_from` | `2005` | Anno iniziale riportato nel riferimento storico. |
| `valid_to` | `2016` | Anno finale riportato nel riferimento storico. |
| `source` | Collegamenti alle fonti | Documentazione della corrispondenza territoriale. |

I numeri `8027` e `127` sono gli ID interni delle aree. Aprendo le due righe in `areas`, trovi rispettivamente i codici territoriali `107` e `111`. Gli ID possono dipendere dalla storia del database. La query seguente mostra nomi e codici collegati alla relazione nel catalogo che stai consultando.

```sql
SELECT r.id,
       r.source_id, a.name AS area_origine, a.code AS codice_origine,
       r.target_id, b.name AS area_collegata, b.code AS codice_collegato,
       r.relation_type, r.valid_from, r.valid_to, r.source
FROM area_relations AS r
JOIN areas AS a ON a.id = r.source_id
JOIN areas AS b ON b.id = r.target_id;
```

Immagina di caricare uno studio che indica la provincia storica Carbonia-Iglesias e il comune di Iglesias. Nell’anagrafica distribuita con questa versione, Iglesias è associato a Sud Sardegna. La relazione consente di riconoscere una combinazione plausibile e di segnalare **«Appartenenza storica da verificare»**. Per attribuire con certezza il comune alla provincia storica occorre verificare la fonte dello studio.

La gerarchia ordinaria comune–provincia–regione è descritta da `areas.parent_id`. La sovrapposizione storica è gestita con un controllo specifico. L’attribuzione dello studio all’intero territorio della provincia collegata richiede le aree effettivamente dichiarate e verificate.

#### `document_areas`

**Risponde alla domanda «Quali territori riguarda questo documento?»** Ogni riga collega un documento a un’area, tramite `document_id` e `area_id`. Uno studio che riguarda tre comuni può avere tre associazioni comunali.

`source_label` conserva la denominazione di origine. `needs_review` e `resolution_note` descrivono le associazioni territoriali da verificare. Per trovare le schede relative a Frascati si parte da questa tabella e si leggono le informazioni delle aree in `areas` e dei documenti in `documents`.

### Schede, fonti, matrici e parametri

#### `documents`

**È la scheda principale del documento.** Ogni riga ha un codice stabile come `AF-00001` e contiene titolo, sottotitolo, tipologia, autori, anno, tipo di fondo, sintesi, note, descrizione dell’area e periodo di campionamento.

La scheda riunisce i metadati bibliografici. I collegamenti a territori, matrici, parametri e fonti sono conservati nelle relative tabelle di associazione. Una correzione del titolo modifica questa riga mantenendo lo stesso codice di catalogo.

#### `document_links`

**Conserva i riferimenti per accedere alle fonti del documento.** Ogni riferimento ha un’etichetta (`label`), una destinazione (`target`) e un tipo (`link_type`). `document_id` identifica la scheda a cui appartiene.

Se nella cella `link_documento` inserisci tre URL separati da `|`, l’importazione può creare tre riferimenti associati alla stessa scheda. I tipi previsti comprendono PDF, pagina di pubblicazione e riferimento di archivio interno. Un riferimento di archivio può essere una descrizione testuale.

#### `matrices`

**Contiene le matrici ambientali registrate attraverso i documenti del catalogo.** Una riga può rappresentare, per esempio, Suolo e sottosuolo oppure Acque sotterranee. `name` è il nome visualizzato, `slug` la forma usata per la ricerca.

Una stessa matrice viene riutilizzata da più schede tramite `document_matrices`. I nomi ammessi e i loro sinonimi di base sono definiti anche nel codice dell’applicazione.

#### `document_matrices`

**Indica quali matrici tratta ciascun documento.** Ogni associazione contiene `document_id` e `matrix_id`. Uno studio che esamina suoli e acque sotterranee avrà due associazioni.

Una matrice può essere associata alla scheda anche quando la fonte catalogata lascia imprecisati i parametri analitici.

#### `parameters`

**Contiene i parametri registrati attraverso i documenti del catalogo.** `code` identifica il parametro, per esempio `AS` per arsenico. `name` contiene la sua etichetta.

La presenza di un codice in questa tabella permette di riutilizzare lo stesso parametro in più documenti e matrici. Il vocabolario ammesso dall’importazione comprende anche le voci di base distribuite con l’app e le aggiunte approvate.

#### `document_parameters`

**Indica quale parametro viene trattato in quale matrice di quale documento.** Ogni riga contiene la terna `document_id`, `matrix_id`, `parameter_id`.

Uno studio potrebbe trattare arsenico nel suolo e piombo nelle acque sotterranee. Le due righe conservano questa distinzione. La terna rappresenta l’associazione bibliografica tra studio, matrice e parametro. Le concentrazioni delle singole misure richiederebbero una struttura dedicata.

#### `parameter_definitions`

**Conserva i parametri aggiunti al vocabolario di base e approvati dall’amministratore.** Ogni voce contiene il codice (`code`) e la sua etichetta (`label`). Una nuova definizione può essere registrata dalla pagina Vocabolari prima di essere usata in uno studio.

Il vocabolario di base è distribuito con il codice dell’applicazione. In un catalogo appena creato puoi quindi scegliere i parametri di base anche quando `parameters` e `parameter_definitions` sono ancora vuote. `parameters` registra le voci usate nelle schede, mentre `parameter_definitions` conserva le definizioni aggiunte al registro di base.

#### `parameter_aliases`

**Conserva i sinonimi aggiunti per riconoscere un parametro.** `alias` contiene la grafia registrata, `key` la sua forma normalizzata e `code` il parametro a cui viene ricondotta.

Per esempio, un amministratore può associare una grafia verificata di «Cromo totale» al codice `CR_TOT`. Il codice può appartenere al vocabolario di base oppure alle definizioni aggiunte. Un nuovo sinonimo amplia i modi di riconoscere un parametro già identificato.

### Excel, contributi e provenienza

#### `contributions`

**Rappresenta la pratica aperta con il caricamento di un Excel.** Conserva proprietario, nome del file, stato, revisione, scelte di correzione, nota in bozza, conteggio delle righe e avvisi dell’ultima verifica.

Il campo `workbook` contiene i byte dell’Excel originale. `decisions` conserva le scelte correnti di revisione. `decision_drafts` conserva le bozze delle decisioni editoriali. Le informazioni strutturate sono memorizzate in JSON.

La pratica può essere in bozza, inviata, restituita per correzioni o conclusa. Nel flusso Excel, l’approvazione dell’amministratore rende effettive le operazioni sulle schede del catalogo.

#### `contribution_events`

**È la cronologia della pratica.** Ogni evento è collegato a un contributo e all’account che ha eseguito l’operazione. Conserva azione, data, nota, eventuale riferimento a riga o campo e, quando prevista, un’istantanea della versione.

Per esempio, una pratica può avere eventi di creazione, invio, richiesta di correzioni e pubblicazione. `contributions` descrive lo stato corrente, mentre questa tabella permette di ricostruire il percorso che lo ha prodotto.

#### `import_batches`

**Registra le operazioni di importazione nel catalogo.** Conserva nome del file, formato, numero di righe e data. Per un file, `sha256` è l’impronta digitale calcolata sui suoi byte e permette di riconoscere lo stesso contenuto.

Sono registrate qui anche le modifiche dal browser, con formato `web` e una chiave generata per l’operazione. La pratica di caricamento e revisione si consulta in `contributions`. La provenienza dei dati effettivamente registrati si ricostruisce da `import_batches` e `document_origins`.

#### `document_origins`

**Risponde alla domanda «Da quale file e da quale riga arriva questa scheda?»** Collega un’importazione, il foglio e il numero di riga al documento effettivamente salvato. `raw_json` contiene i dati letti e `normalized_json` quelli convalidati, con le informazioni previste per correzioni e decisioni.

Una scheda può avere più provenienze. Se una riga Excel viene ricondotta a un documento già presente con gli stessi dati, l’Atlante può aggiungere una provenienza lasciando invariato il contenuto della scheda. Questo corrisponde alla dicitura **Riga integrata senza modifiche**. La provenienza consente di ritrovare anche le modifiche effettuate dal browser.

### Accorpamenti e visibilità

#### `document_merges`

**Conserva lo storico degli accorpamenti tra doppioni.** Registra l’ID mantenuto (`kept_id`), l’ID accorpato (`retired_id`), il curatore, la data e un rapporto dettagliato in `report_json`.

Se due schede descrivono lo stesso studio, questa tabella documenta la scelta di riunirle. Lo storico mantiene gli identificativi coinvolti nell’operazione anche in caso di ulteriori accorpamenti.

#### `document_redirects`

**Permette di raggiungere la scheda conservata usando un vecchio ID.** `source_id` è l’identificativo accorpato e `target_id` quello della scheda attiva.

Dopo un accorpamento, un collegamento al vecchio codice continua così a portare alla scheda corretta. Il rapporto dettagliato dell’operazione resta in `document_merges`.

#### `document_visibility_events`

**Registra i ritiri e i ripristini delle schede nel catalogo.** Ogni evento contiene ID del documento, stato di ritiro (`withdrawn`), amministratore, data e motivazione.

L’evento più recente determina la visibilità della scheda. La sequenza degli eventi permette di ricostruire quando e perché uno studio è stato ritirato e successivamente ripristinato.

### Utenti e funzionamento interno

#### `accounts`

**Contiene gli account dell’Atlante.** Conserva nome utente, ruolo, abilitazione, hash per verificare la password e informazioni per gli inviti con scadenza. I ruoli previsti sono Lettore, Contributore e Amministratore.

Contiene anche il numero di tentativi di accesso e l’eventuale blocco temporaneo. `id` permette di collegare un account ai contributi caricati, agli eventi e alle sessioni.

#### `login_sessions`

**Rappresenta le sessioni di accesso all’applicazione.** Collega l’impronta del token di sessione (`token_hash`) all’account, con scadenza (`expires`) e token di protezione dei moduli (`csrf`).

Serve a riconoscere l’utente che ha già eseguito l’accesso mentre passa da una pagina all’altra. Le informazioni della sessione hanno una durata limitata. Le informazioni dell’account sono conservate in `accounts`.

#### `document_id_counter`

**Genera i numeri progressivi dei documenti.** Contiene una sola riga, con `id` uguale a `1` e `last_number` che indica l’ultimo numero assegnato.

Se l’ultimo progressivo è `27`, la successiva nuova scheda può ricevere `AF-00028`. L’incremento avviene nella stessa transazione che crea la scheda e viene confermato insieme al salvataggio. Gli accorpamenti possono lasciare intervalli nella sequenza degli ID attivi.

#### `import_validation_generation`

**Permette di riconoscere un’anteprima basata su dati del catalogo nel frattempo cambiati.** Contiene una sola riga, con `id` uguale a `1` e il contatore `generation`.

Per SQLite, le scritture sulle tabelle rilevanti per la verifica aggiornano questo contatore. Se un altro processo modifica i dati mentre una persona sta controllando un Excel, l’app può invalidare la precedente verifica e controllare nuovamente l’anteprima. L’incremento è confermato o annullato insieme alla scrittura che lo ha causato.

### Un esempio completo di lettura

Per uno studio dimostrativo sui suoli di Frascati, la scheda bibliografica si trova in `documents`. `document_areas` la collega a Frascati in `areas`. `document_matrices` la collega alla matrice Suolo e sottosuolo e `document_parameters` associa i parametri trattati a quella matrice. Le fonti si consultano in `document_links`.

Se lo studio è arrivato da un Excel, `document_origins` permette di risalire al file e alla riga attraverso `import_batches`. Per leggere chi ha caricato il file e come è stata svolta la revisione, si consultano `contributions`, `contribution_events` e gli account collegati.

## Documenti e relazioni

Il documento è il record centrale. Una matrice può avere più parametri nello stesso documento. La chiave esterna composta di `document_parameters` garantisce che ogni parametro sia associato a una matrice di quel documento. Le frecce vanno dal record di riferimento alle righe che lo usano.

```mermaid
flowchart TD
    D["documents"]
    A["areas"]
    M["matrices"]
    P["parameters"]
    DA["document_areas"]
    DM["document_matrices"]
    DP["document_parameters"]
    L["document_links"]
    D --> DA
    A --> DA
    D --> DM
    M --> DM
    DM --> DP
    P --> DP
    D --> L
```

### Campi di documents

| Campo | Tipo nel modello | Significato |
| --- | --- | --- |
| `id` | Stringa, chiave primaria | Codice unico e stabile, per esempio `AF-00001`. È usato in ricerche, collegamenti ed Excel di aggiornamento. |
| `title` | Testo obbligatorio | Titolo del documento. |
| `document_kind` | Stringa facoltativa con valori controllati | Tipologia del documento. Il dato assente è salvato come `NULL`. |
| `fund_type` | Stringa facoltativa con valori controllati | Fondo naturale, antropico o entrambi. |
| `publication_year` | Intero facoltativo | Anno di pubblicazione. L’importazione valida gli anni da 1000 a 2200. |
| `subtitle`, `authors`, `summary`, `notes` | Testi facoltativi | Sottotitolo, autore o ente, sintesi e note. |
| `area_description` | Testo facoltativo | Descrizione libera dell’area, ad esempio un sito o un bacino. |
| `sampling_period` | Stringa facoltativa, fino a 120 caratteri | Periodo di campionamento riportato nella fonte, anche come intervallo di testo. |
| `created_at` | Data e ora | Creazione del record, con valore predefinito in UTC. |

In SQLite, la tabella `import_validation_generation` contiene una riga tecnica che cambia con le scritture sulle tabelle usate per verificare l’Excel. Permette di scartare un’anteprima quando cambiano i dati da cui dipende, anche se la modifica arriva da un altro processo. L’incremento viene confermato o annullato insieme alla scrittura.

Il codice usa il prefisso `AF-` e almeno cinque cifre. `document_id_counter` contiene una sola riga con l’ultimo numero assegnato, inizializzato a zero. `allocate_document_id()` lo incrementa nella stessa transazione che crea la nuova scheda. Il progressivo avanza solo quando il salvataggio riesce. Gli aggiornamenti espliciti usano `id_catalogo` e, quando presente, controllano `revisione` rispetto allo stato corrente. [`database.py`](../app/database.py) · [`import_validation.py`](../app/import_validation.py)

### Tabelle di associazione e dizionari

| Tabella | Chiave | Campi e legami |
| --- | --- | --- |
| `matrices` | `id` | `name` è il nome della matrice. `slug` è univoco e viene usato nelle ricerche. |
| `parameters` | `id` | `code` è univoco. `name` contiene l’etichetta di visualizzazione del parametro già usato nel catalogo. |
| `document_matrices` | `(document_id, matrix_id)` | Collega un documento a ciascuna matrice. La coppia può esistere con l’elenco dei parametri vuoto. |
| `document_parameters` | `(document_id, matrix_id, parameter_id)` | Si collega a `document_matrices` con la coppia `(document_id, matrix_id)` e a `parameters` con `parameter_id`. Lo stesso parametro può essere associato ad altre matrici dello stesso documento. |
| `document_areas` | `(document_id, area_id)` | Collega un’area al documento. `source_label` conserva la denominazione d’origine. `needs_review` e `resolution_note` registrano i casi territoriali da verificare. |
| `document_links` | `id` | `document_id` collega la fonte al documento. `label` è la descrizione del riferimento, `target` la sua destinazione e `link_type` la classe del riferimento. |
| `document_visibility_events` | `id` | Registra i ritiri e i ripristini per ID di catalogo, con amministratore, data e motivazione. L’evento più recente determina la visibilità della scheda. |
| `parameter_definitions` | `code` | Registra un parametro approvato in aggiunta alle voci di base, con la sua `label`. |
| `parameter_aliases` | `key` | Registra una grafia `alias` e il relativo `code`. La chiave è la grafia normalizzata. Il codice può appartenere al vocabolario di base oppure alle definizioni approvate. |

Le voci di base dei parametri sono definite in Python. `parameters` e `matrices` registrano le voci che sono state usate per i documenti. I menu dell’importazione possono quindi mostrare valori già ammessi prima che vengano usati per la prima volta. [`models.py`](../app/models.py) · [`parameter_vocabulary.py`](../app/parameter_vocabulary.py) · [`vocabularies.py`](../app/vocabularies.py)

## Anagrafica territoriale

| Tabella | Chiavi e vincoli | Uso |
| --- | --- | --- |
| `areas` | `id` primario. Coppia `(area_type, code)` univoca. `parent_id` rimanda a `areas.id`. | Regioni, province e comuni. Contiene `name`, `slug`, codice e flag `is_historical`. |
| `area_aliases` | `id` primario. Terna `(area_type, alias, area_id)` univoca. | Nomi alternativi e sigle risolvibili nella stessa anagrafica. |
| `area_relations` | `id` primario. Terna `(source_id, target_id, relation_type)` univoca. | Corrispondenze storiche con `valid_from`, `valid_to` e `source`. La relazione presente nell’anagrafica fornita è `partial_overlap`. |

Il caricatore verifica i tre file di riferimento, controlla i codici e collega i genitori prima di scrivere le righe. I codici correnti dei CSV hanno 2 cifre per le regioni, 3 per le province e 6 per i comuni. Sono stringhe, così gli zeri iniziali fanno parte dell’identificativo. Il riferimento distribuito contiene 20 regioni, 107 province non storiche, 7.899 comuni e una provincia storica. [`territory_reference.py`](../app/territory_reference.py) · [`areas.csv`](../seed/areas.csv) · [`historical_areas.csv`](../seed/historical_areas.csv) · [`area_aliases.csv`](../seed/area_aliases.csv)

`TerritoryIndex.resolve()` usa la gerarchia dichiarata per distinguere gli omonimi. In Excel si usano i nomi. Per distinguere un comune omonimo indica la provincia oppure usa la forma restituita dai menu, come `Castro (075096)`. L’Atlante risolve il codice e memorizza il collegamento all’area. I filtri territoriali usano i codici per selezioni riproducibili. [`territory.py`](../app/territory.py)

### Copertura nei filtri e nella mappa

Un documento contribuisce al conteggio dell’area dichiarata e dei suoi genitori. La copertura verso i livelli inferiori parte dal livello più dettagliato compilato nel documento, per le associazioni verificate. Le associazioni territoriali da verificare contribuiscono ai conteggi diretti e a quelli dei genitori. Ogni area conta una sola volta lo stesso documento.

| Aree dichiarate | Esempio di copertura |
| --- | --- |
| Lazio | Il documento conta per il Lazio e si estende alle province della regione. |
| Lazio e provincia di Roma | La copertura discendente parte dalla provincia di Roma. |
| Lazio, provincia di Roma e Frascati | Il documento riguarda Frascati e conta anche per la provincia di Roma e per il Lazio. |

Le regole si applicano a tutte le tipologie di documento. L’interfaccia cartografica visualizza regioni e province. I comuni sono disponibili nei filtri territoriali. [`coverage.py`](../app/coverage.py) · [`consultation.py`](../app/consultation.py)

## Provenienza e storico

| Tabella | Chiave | Contenuto |
| --- | --- | --- |
| `import_batches` | `sha256` | File, formato, conteggio delle righe lette e data dell’operazione. Per un file, la chiave è lo SHA-256 dei byte. Per una modifica dal browser il formato è `web` e la chiave è generata per quell’operazione. |
| `document_origins` | `(batch_sha256, sheet, line)` | Collega una riga al documento effettivamente salvato. Contiene `raw_json` con i dati letti e `normalized_json` con i valori convalidati. `original_id` conserva un riferimento disponibile nel tracciato storico oppure l’ID del documento modificato dal browser. |
| `document_redirects` | `source_id` | Associa l’ID accorpato a `target_id` del documento attivo. |
| `document_merges` | `id`, con `retired_id` univoco | Audit dell’accorpamento con ID conservato, ID accorpato, curatore indicato, data e `report_json`. |

Nel JSON normalizzato, `scheda` contiene lo stato del documento. Possono comparire `correzioni_importazione`, `decisione_duplicato` e `decisione_duplicato_file`. Le modifiche da browser riportano anche `modifiche` con prima e dopo. Se un documento viene accorpato, le provenienze passano all’ID conservato e il vecchio ID continua a risolvere il dettaglio. [`import_validation.py`](../app/import_validation.py) · [`importer.py`](../app/importer.py) · [`catalogue_merge.py`](../app/catalogue_merge.py)

## Corrispondenza fra Excel e catalogo

Il template di contribuzione ha 20 colonne nel foglio `Documenti` e una riga per documento dalla riga 7. L’app legge il file compilato a partire dalla tabella sotto le descrizioni e i due esempi. Sono richiesti il titolo e almeno una regione, ricavabile anche da una provincia o da un comune riconosciuto. L’ID, il foglio e la riga di provenienza sono gestiti dall’Atlante. Il periodo di campionamento e l’anno di pubblicazione hanno campi distinti. [Template .xlsx](../template/Atlante_Fondo_template.xlsx)

| Colonne del template | Destinazione |
| --- | --- |
| `titolo`, `tipologia_documento`, `anno`, `autore`, `sottotitolo`, `sintesi`, `tipo_fondo` | `documents.title`, `document_kind`, `publication_year`, `authors`, `subtitle`, `summary`, `fund_type` nello stesso ordine. |
| `area_regione`, `area_provincia`, `area_comune` | Collega i nomi ad `areas` e salva una riga in `document_areas` per ogni area risolta. |
| `area_descrizione`, `periodo_campionamento` | `documents.area_description` e `documents.sampling_period`. |
| `matrice_1` e `parametri_matrice_1`, `matrice_2` e `parametri_matrice_2`, `matrice_3` e `parametri_matrice_3` | Una coppia di colonne per matrice e relativi parametri. Alimenta `document_matrices` e `document_parameters`. |
| `link_documento` | Uno o più indirizzi HTTP o HTTPS separati da `\|`. Alimenta `document_links`. |
| `note` | `documents.notes`. |

Per tipo di fondo, territori e parametri puoi separare più voci con `|`. Per il tracciato di aggiornamento `export_catalog()` include `id_catalogo`, `revisione`, `operazione` e `rimuovi_matrici`. Esporta i riferimenti in `link_pdf`, `link_pubblicazione` e `riferimento_archivio`, e aggiunge coppie numerate per le matrici oltre la terza. In genere le fonti sono scritte come `etichetta::destinazione`, separate da `|`. Quando l’etichetta o la destinazione contiene caratteri particolari, l’export scrive un elenco strutturato che inizia con `|JSON|`. Lascia la cella com’è per conservare i riferimenti originali. Se devi modificare i riferimenti di una cella con questo formato, puoi farlo da **Modifica documenti**. Corrispondenze di colonna e compatibilità con contributi precedenti sono definite nel codice. [`template_contract.py`](../app/template_contract.py) · [`import_cells.py`](../app/import_cells.py) · [`export_catalog.py`](../app/export_catalog.py)

## Vocabolari dei documenti

### Tipologia del documento

| Codice nel catalogo | Etichetta nell’app | Esempi di diciture riconosciute |
| --- | --- | --- |
| `studio_locale` | Studio | `studio`, `studio territoriale` |
| `rapporto_tecnico` | Rapporto o relazione tecnica | `rapporto`, `relazione tecnica`, `nota tecnica` |
| `articolo_scientifico` | Articolo scientifico | `articolo` |
| `atto_amministrativo` | Atto amministrativo | `atto`, `atto di approvazione` |
| `dataset` | Dataset | `dataset` |
| `tesi` | Tesi | `tesi` |
| `pagina_web` | Pagina web | `pagina web` |

Nel template Excel lascia vuota la cella quando la tipologia manca. Un valore omesso e le diciture storiche `ND`, `N/D` e `non_classificato` corrispondono a `NULL` nel catalogo. Nelle esportazioni la cella è vuota. `normalize_document_kind()` uniforma maiuscole, spazi e trattini. Il vincolo `CHECK` della tabella `documents` verifica i codici dei valori compilati. [`document_catalog.py`](../app/document_catalog.py)

### Tipo di fondo

| Input | Valore salvato |
| --- | --- |
| `naturale` | `naturale` |
| `antropico` | `antropico` |
| `naturale \| antropico`, anche con l’ordine invertito | `naturale \| antropico` |
| Cella vuota o `ND` | `NULL` |

Il menu in anteprima consente di scegliere una o entrambe le voci. Un documento riferito a entrambi i tipi compare nelle due categorie del grafico. [`document_catalog.py`](../app/document_catalog.py) · [`coverage.py`](../app/coverage.py)

### Matrici

| Nome canonico | Chiave di ricerca | Esempi di alias |
| --- | --- | --- |
| Suolo e sottosuolo | `suolo-e-sottosuolo` | `suolo`, `suoli`, `sottosuolo` |
| Acque sotterranee | `acque-sotterranee` | `acqua sotterranea`, `acque`, `acque di falda` |
| Rocce | `rocce` | `roccia` |
| Acque superficiali | `acque-superficiali` | `acque superficiali` |
| Sedimenti | `sedimenti` | `sedimenti (arenili)` |

`normalize_matrix_name()` risolve gli alias prima di scrivere la matrice. La validazione consente di mantenere una matrice storica già associata al documento che si sta aggiornando. [`vocabularies.py`](../app/vocabularies.py) · [`document_validation.py`](../app/document_validation.py)

### Fonti originali

| `link_type` | Significato | Colonna nell’Excel di aggiornamento |
| --- | --- | --- |
| `pdf` | URL riconosciuto come collegamento a un PDF dal suo percorso. | `link_pdf` |
| `pagina_pubblicazione` | URL alla pagina della pubblicazione. | `link_pubblicazione` |
| `archivio_interno` | Riferimento testuale a una fonte d’archivio. | `riferimento_archivio` |

Nel template di contribuzione `link_documento` accetta più URL separati da `|`. La classificazione distingue i PDF dalle altre fonti web. I riferimenti d’archivio sono gestiti nei tracciati che prevedono il campo dedicato. [`references.py`](../app/references.py) · [`document_validation.py`](../app/document_validation.py)

## Vocabolario dei parametri

Il vocabolario di base comprende **68 elementi** e **18 altre voci analitiche**. La selezione degli elementi include i principali costituenti e gli elementi in traccia documentati nelle mappe e negli studi di riferimento per suoli, rocce, sedimenti e acque. [Atlante geochimico europeo FOREGS](https://www.globalgeochemicalbaselines.eu/content/91/publications-/) · [GEMAS](https://gemas.eurogeosurveys.org/image/GEMAS_handout.pdf) · [Atlante geochimico spagnolo IGME](https://mapas.igme.es/servicios/default.aspx?lang=eng) · [Atlante geochimico del bacino del Clyde](https://nora.nerc.ac.uk/id/eprint/519195/) · [Linee guida ISPRA/SNPA](https://www.isprambiente.gov.it/files2018/pubblicazioni/manuali-linee-guida/MLG_174_18.pdf)

Ogni voce di base ha un nome esteso. Il foglio **Vocabolari** del template riporta i codici, i nomi estesi e i sinonimi del vocabolario di base. In Excel puoi usare il nome esteso o il codice. I codici degli elementi sono salvati in maiuscolo, per esempio `AS` per As e `PB` per Pb. Le voci `CL`, `CR` e `F` rappresentano l’elemento in forma non specificata. [`parameter_catalog.py`](../app/parameter_catalog.py) · [Template Excel](../template/Atlante_Fondo_template.xlsx)

| Codici aggiuntivi | Significato |
| --- | --- |
| `CR_TOT`, `CR_VI`, `CR_III` | Cromo totale, esavalente e trivalente. |
| `CLORURI`, `FLUORURI`, `SO4` | Cloruri, fluoruri e solfati. |
| `NO3`, `NH4`, `PO4`, `HCO3`, `CACO3` | Nitrati, ammonio, fosfato, bicarbonati e carbonato di calcio. |
| `IDROCARBURI_C_LE_12`, `IDROCARBURI_C_GT_12`, `IDROCARBURI_TOT` | Idrocarburi fino a 12 atomi di carbonio, oltre 12 e totali. |
| `SOLVENTI_CLORURATI` | Solventi clorurati. |
| `BTEX` | Benzene / toluene / etilbenzene / xileni. |
| `PFAS` | Sostanze perfluoroalchiliche e polifluoroalchiliche. |
| `PCB` | Policlorobifenili. |

Un alias approvato viene ricondotto al suo codice. Per esempio `Arsenico` diventa `AS`, `CR VI` diventa `CR_VI` e `Solfati` diventa `SO4`. La chiave del sinonimo uniforma maiuscole e spazi. Qualificatori e operatori restano significativi, così `CR`, `CR_TOT` e `CR_VI` identificano voci distinte. Un termine sconosciuto richiede una correzione o la registrazione di una voce verificata. [`parameter_catalog.py`](../app/parameter_catalog.py) · [`document_validation.py`](../app/document_validation.py)

Le correzioni fatte nell’anteprima riguardano il documento e la matrice selezionata. Per registrare un termine o un sinonimo utilizzabile anche nei contributi successivi, apri **Vocabolari**. Per vedere come l’anteprima ordina le proposte per i termini sconosciuti, consulta la [guida ai controlli di importazione](Guida_ai_controlli_di_importazione.md#riconoscere-e-correggere-i-parametri).

### Gestire il vocabolario dei parametri

**Dal browser**, apri **Vocabolari → Parametri analitici**. La ricerca comprende le voci di base e quelle aggiunte al catalogo. Gli elementi già usati nei documenti o associati a un sinonimo approvato restano riconosciuti. L’amministratore può registrare altri parametri se lo studio li documenta. Un nuovo codice con la sua etichetta entra in `parameter_definitions`. Un sinonimo aggiuntivo entra in `parameter_aliases` e può puntare a un codice di base o a un codice aggiunto. Il controllo del prossimo Excel o di un’anteprima già aperta legge le voci salvate. Il parametro appare nel filtro della pagina principale quando è associato a un documento del catalogo. [Istruzioni nell’app](Guida_Atlante_del_Fondo.md#consultare-e-aggiornare-i-vocabolari)

**Da terminale**, con il Python dell’ambiente virtuale, `list` mostra in JSON il vocabolario effettivo per il database selezionato, comprese le aggiunte e i sinonimi. `alias` collega una grafia verificata a un codice già riconosciuto. `add` registra un parametro distinto, con eventuali `--alias` ripetibili.

```bash
python -m app.parameter_admin list
python -m app.parameter_admin --database-url sqlite:///./data/catalogo_prova.sqlite3 alias "Cromo (totale)" CR_TOT
python -m app.parameter_admin --database-url sqlite:///./data/catalogo_prova.sqlite3 add TOC "Carbonio organico totale" --alias "Carbonio organico totale (TOC)"
```

I due esempi di scrittura usano un catalogo di prova. Il comando controlla che il codice esista per `alias`, che un nuovo codice abbia un formato valido e che una grafia identifichi un solo parametro. La ricerca e l’anteprima usano le definizioni del database selezionato insieme alle voci di base. Se un nuovo nome esteso è già registrato per un altro codice, resta valida l’associazione registrata. L’etichetta con il simbolo consente di scegliere la voce di base. Il foglio **Vocabolari** del template è un riferimento distribuito con l’app. [`parameter_admin.py`](../app/parameter_admin.py) · [`parameter_vocabulary.py`](../app/parameter_vocabulary.py)

## Esempi di interrogazioni SQLite

Sostituisci `ID_CATALOGO` con un ID del dettaglio del documento. La prima query mostra le matrici con i relativi parametri, comprese le matrici a cui non è associato alcun parametro.

```sql
SELECT d.id, d.title, m.name AS matrice, p.code AS parametro
FROM documents AS d
JOIN document_matrices AS dm ON dm.document_id = d.id
JOIN matrices AS m ON m.id = dm.matrix_id
LEFT JOIN document_parameters AS dp
    ON dp.document_id = dm.document_id AND dp.matrix_id = dm.matrix_id
LEFT JOIN parameters AS p ON p.id = dp.parameter_id
WHERE d.id = 'ID_CATALOGO'
ORDER BY m.name, p.code;
```

La seconda query risale a file, foglio e riga di ciascuna provenienza. `source_format` consente di identificare anche le modifiche dal browser.

```sql
SELECT b.filename, b.source_format, o.sheet, o.line, b.imported_at
FROM document_origins AS o
JOIN import_batches AS b ON b.sha256 = o.batch_sha256
WHERE o.document_id = 'ID_CATALOGO'
ORDER BY b.imported_at, o.sheet, o.line;
```


## Account e contributi in revisione

| Tabella | Contenuto |
| --- | --- |
| `accounts` | Nome utente, ruolo, abilitazione, credenziale derivata e invito monouso con scadenza. |
| `login_sessions` | Impronta del token di sessione, account, scadenza e token CSRF. |
| `contributions` | Proprietario, file Excel originale, stato, contatori, revisione e scelte correnti. |
| `contribution_events` | Autore e data delle operazioni, note, riferimenti a riga o campo e rapporti delle versioni inviate o pubblicate. |

Le tabelle dei documenti pubblicati vengono aggiornate soltanto quando l’amministratore approva l’intero file. Un catalogo precedente alla versione 4 conserva i documenti già registrati. La gestione degli account avviene sullo stesso database selezionato con `DATABASE_URL`.
