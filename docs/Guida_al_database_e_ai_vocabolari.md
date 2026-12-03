# Atlante del Fondo · Database e vocabolari

**Versione 4.0.48**. Per compilare e importare un contributo segui la [guida all’app](Guida_Atlante_del_Fondo.md). Per seguire il passaggio dall’Excel alla transazione consulta la [guida al codice](Guida_al_codice.md#come-entra-un-documento-da-excel).

## File del catalogo e avvio

L’installazione predefinita usa `data/catalogo.sqlite3`. Al primo avvio `init_db()` crea le tabelle SQLAlchemy e popola aree, sinonimi e corrispondenze territoriali dai CSV in `seed/`. Le tabelle dei documenti partono vuote. Nei successivi avvii `DATABASE_URL` può puntare allo stesso file o a un altro catalogo compatibile. Con Docker Compose il percorso è `/app/data/catalogo.sqlite3` nel volume `atlante-catalogo`. [`database.py`](../app/database.py) · [`config.py`](../app/config.py) · [`docker-compose.yml`](../docker-compose.yml)

SQLite usa le chiavi esterne su ogni connessione. All’avvio viene controllata l’integrità dei riferimenti. Lo schema attuale si legge in `models.py`. Un catalogo esistente compatibile può contenere le colonne storiche `documents.publication_month`, `documents.territorial_scale` e `document_areas.scope_role`. Il modello attuale usa i campi documentati qui e ricava la copertura dalle aree collegate. [`models.py`](../app/models.py) · [`database.py`](../app/database.py)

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
