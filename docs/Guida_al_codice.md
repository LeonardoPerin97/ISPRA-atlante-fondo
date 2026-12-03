# Atlante del Fondo · Guida al codice

**Versione 4.0.48**. Per avvio e uso quotidiano, consulta il [README](../README.md) e la [guida all’app](Guida_Atlante_del_Fondo.md). Le tabelle, i campi Excel e i valori ammessi sono descritti nella [guida al database e ai vocabolari](Guida_al_database_e_ai_vocabolari.md).

## Organizzazione del progetto

L’Atlante è un’app Python. FastAPI riceve le richieste HTTP, Jinja genera le pagine HTML e SQLAlchemy accede al catalogo. Il browser usa JavaScript per i filtri, la mappa e i controlli dell’anteprima. OpenPyXL legge i contributi e genera gli Excel esportati.

| Percorso | Contenuto |
| --- | --- |
| [`app/`](../app/) | Applicazione web, regole di ricerca, validazione, importazione, modifica e accorpamento. |
| [`app/templates/`](../app/templates/) | Pagine Jinja e sezioni riusate per filtri, elenco, dashboard e anteprima. |
| [`app/static/`](../app/static/) | Stili, JavaScript e geometrie cartografiche di regioni e province. |
| [`app/geometry_data/`](../app/geometry_data/) | Confini di comuni, province e regioni per la mappa di dettaglio. |
| [`seed/`](../seed/) | Anagrafica territoriale, sinonimi e corrispondenze storiche distribuiti con l’app. |
| [`template/`](../template/) | Template Excel scaricato da **Importa e verifica Excel**. |
| [`data/`](../data/) | Posizione predefinita del catalogo SQLite creato all’avvio. |
| [`tests/`](../tests/) | Prove di regressione con cataloghi temporanei. |

```mermaid
flowchart TD
    B["Browser"]
    B --> R["Ricerca e consultazione"]
    B --> E["Importazione e modifica"]
    R --> Q["Query del catalogo"]
    E --> P["Validazione e anteprima"]
    P --> C["Conferma"]
    Q --> D["Catalogo SQL"]
    C --> D
```

## Avvio e configurazione

Uvicorn carica `app.main:app`. `create_app()` in `app/factory.py` prepara il motore SQLAlchemy, inizializza il catalogo con `init_db()`, configura i template e monta i file statici. Registra account, consultazione e importazione con `register_access()`, `register_consultation()` e `register_imports()`. Il gruppo delle importazioni registra anche modifica dei documenti, accorpamento dei doppioni e gestione dei vocabolari. `create_app(db_engine=...)` accetta un motore già costruito. Il modulo crea `app` al caricamento, quindi per avviare le rotte su un catalogo di prova imposta `DATABASE_URL` prima di caricare `app.main`. [`main.py`](../app/main.py) · [`database.py`](../app/database.py)

| Variabile | Predefinito | Uso |
| --- | --- | --- |
| `DATABASE_URL` | File SQLite `data/catalogo.sqlite3` nella cartella del progetto | Seleziona il catalogo all’avvio e nei comandi che usano la configurazione dell’app. |
| `APP_TITLE` | `Atlante del Fondo` | Titolo impostato nell’app FastAPI. |
| `ATLANTE_REQUIRE_HTTPS` | `0` | Imposta `1` per richiedere HTTPS sulle pagine e sui moduli dell’app. `/health` e `/ready` rimangono disponibili via HTTP. |
| `FORWARDED_ALLOW_IPS` | Loopback | Impostazione Uvicorn. Specifica gli indirizzi dei proxy fidati nell’installazione HTTPS. |

Le variabili sono lette quando viene caricato `config.py`. In Docker Compose il file SQLite si trova in `/app/data/catalogo.sqlite3` nel volume `atlante-catalogo`. [`config.py`](../app/config.py) · [`docker-compose.yml`](../docker-compose.yml)

Quando apre un catalogo compatibile che richiede una tipologia, `init_db()` rende facoltativo il campo e converte il vecchio codice delle tipologie mancanti in `NULL`. Su SQLite sostituisce la tabella `documents` in una transazione, conserva indici, chiavi e righe collegate e controlla le chiavi esterne prima di confermare. [`database.py`](../app/database.py)

## Come funziona una ricerca

1. **Parametri della richiesta.** `read_search_filters()` legge parola chiave, multiselezioni, intervallo di anni e filtro per importazione e costruisce un `DocumentFilters`. Le selezioni territoriali possono usare i codici dell’anagrafica. I nomi univoci vengono convertiti per mantenere utilizzabili i collegamenti che li usano. [`search_filters.py`](../app/search_filters.py) · [`territory.py`](../app/territory.py)
2. **Insieme dei documenti.** `_filtered_document_ids()` costruisce la query di base. Ciascuna parola della ricerca deve comparire in almeno uno dei campi interrogati. Il confronto sulle connessioni SQLite ignora maiuscole e accenti. Il filtro analitico cerca matrice e parametro sulla stessa associazione. Il filtro geografico risolve gli incroci tra livelli con `area_filter()`. [`repository.py`](../app/repository.py) · [`coverage.py`](../app/coverage.py) · [`database.py`](../app/database.py)
3. **Elenco e dashboard.** `search_documents()` applica ordinamento e paginazione e carica le associazioni dei documenti mostrati. `statistics()` parte dalla stessa query di base per calcolare gli indicatori sull’intero insieme filtrato. `result_scopes()` e `result_region_names()` ricavano le regioni per l’elenco, compresi i genitori delle aree più dettagliate. [`repository.py`](../app/repository.py) · [`coverage.py`](../app/coverage.py)
4. **Presentazione e navigazione.** `dashboard()` passa a Jinja il numero di risultati, le statistiche e la pagina corrente. L’URL accetta `page_size` da 1 a 200, con 10 come valore predefinito. **Vai a pagina** usa `page` e mantiene filtri, ordinamento e dimensione. `filter-navigation.js` aggiorna le sezioni della pagina e porta all’inizio dell’elenco quando cambia la pagina o il numero di documenti per pagina. `map.js` usa i codici dell’anagrafica per associare conteggi e geometrie e rimanda le selezioni ai filtri. `ritorno` conserva filtri, ordinamento, pagina e dimensione per **Torna alla ricerca**. [`consultation.py`](../app/consultation.py) · [`index.html`](../app/templates/index.html) · [`map.js`](../app/static/map.js) · [`filter-navigation.js`](../app/static/filter-navigation.js)
5. **Etichette dei parametri.** `filter_options()` ricava per il filtro HTML il nome e la sigla, mantenendo il codice come valore inviato nella ricerca. Per i parametri aggiunti al catalogo usa l’etichetta registrata. [`vocabularies.py`](../app/vocabularies.py) · [`parameter_catalog.py`](../app/parameter_catalog.py)

### Pagine di consultazione e ricerche territoriali

| Rotta GET | Risposta |
| --- | --- |
| `/` | Pagina con filtri, elenco e dashboard. Accetta anche `sort`, `page` e `page_size`. |
| `/documents/{document_id}` | Dettaglio HTML con bibliografia, territori, mappa delle aree, matrici, parametri, fonti e provenienze. |
| `/documenti/risultati.xlsx` | Excel di consultazione con tutti i risultati della ricerca. |
| `/filtri/comuni` | Ricerca di comuni per il filtro del catalogo. |
| `/gestione-catalogo/schede/territori/{level}` | Suggerimenti territoriali nella modifica dei documenti, riservati agli amministratori. |
| `/health` | Controllo che il processo risponda, senza interrogare il database. |
| `/ready` | Lettura della tabella dei documenti. Risposta HTTP 503 se la lettura fallisce. |

L’API pubblica di lettura è sospesa. Le rotte e i modelli sono conservati in [catalog_api.py](../app/catalog_api.py), [schemas.py](../app/schemas.py) e [serialization.py](../app/serialization.py). Solo la registrazione delle rotte archiviate legge `PAGE_SIZE`. La paginazione web usa il parametro `page_size` nell’URL. Una futura riattivazione deve definire anche i permessi per le rotte dell’API.

### Geometrie del documento

`document_location_map()` evidenzia le aree al livello più specifico registrato e include nell’inquadratura i confini completi delle regioni di riferimento, ricavate dalle relazioni tra i territori. I file in `app/geometry_data/` contengono un tracciato SVG e il rettangolo che lo racchiude per ogni codice. Il server legge i file locali e invia solo i tracciati usati nella scheda. [`document_map.py`](../app/document_map.py) · [`document_detail.html`](../app/templates/document_detail.html)

I tracciati derivano dai confini statistici generalizzati ISTAT del 1° gennaio 2025. Per nove comuni di codici precedenti è stato usato lo strato comunale 2023, per Carbonia-Iglesias lo strato provinciale 2016. Le geometrie sono state semplificate in WGS 84 / UTM zona 32N con tolleranze di 40 m per i comuni, 80 m per le province e 160 m per le regioni e convertite in tracciati arrotondati a 10 m. [Dati ISTAT](https://www.istat.it/notizia/confini-delle-unita-amministrative-a-fini-statistici-al-1-gennaio-2018-2/) · [Licenza CC BY 4.0](https://creativecommons.org/licenses/by/4.0/deed.it)

Nella consultazione il conteggio delle statistiche determina il numero di pagine e alimenta l’elenco. Su SQLite l’app riusa le statistiche per un massimo di 16 combinazioni di filtri per processo, a parità di versione del catalogo. La chiave esclude pagina, dimensione della pagina e ordinamento. La lettura dei documenti resta limitata alla pagina richiesta. L’export pubblico usa lo stesso filtro e ordinamento, legge i documenti in gruppi di 250 e scrive il foglio man mano.

## Come entra un documento da Excel

Il caricamento web conserva in memoria le celle originali degli ultimi due workbook letti, entro i limiti del caricamento. Le celle sono immutabili. Ogni verifica usa le decisioni, le regole e il catalogo applicabili. Su SQLite l’app conserva inoltre fino a due risultati di anteprima per 45 secondi, per revisione della pratica. Può riusarli per navigare o preparare nuove correzioni se l’impronta del riferimento territoriale e il contatore della validazione sono ancora attuali. Modifiche a catalogo, vocabolari, anagrafica o provenienze aggiornano il contatore nella stessa transazione. L’invio e la conferma di pubblicazione eseguono una nuova validazione con le celle originali e i controlli transazionali. Su PostgreSQL il riuso riguarda le celle originali. Il confronto dei doppioni usa una lettura in gruppi degli ID candidati, con gli stessi dati del singolo documento.

### Caricamento e validazione

Il download serve il [template .xlsx](../template/Atlante_Fondo_template.xlsx). I menu a scelta singola di tipologia e matrici usano la convalida dati di Excel. Per i campi che accettano più valori, chi compila scrive le voci separate da `|`. Dopo il salvataggio, si carica il file compilato.

| Fase | Funzioni e dati |
| --- | --- |
| Ricezione del file | Il POST `/gestione-catalogo/importazioni` usa `import_form()` e `read_excel_upload()`. Accetta un solo `.xlsx` fino a 8 MiB, con un limite di 5.000 righe di dati e 120 colonne. Il controllo dell’archivio consente fino a 5.006 righe fisiche per foglio, comprese le righe iniziali del template. [`excel_upload.py`](../app/excel_upload.py) · [`import_web.py`](../app/import_web.py) |
| Lettura delle celle | `xlsx_records()` usa l’intestazione della tabella `AtlanteDocumenti` quando è presente. Nel template parte dalla riga 6 e salta descrizioni ed esempi. Negli altri file legge l’intestazione in riga 1. I record conservano i numeri di riga originali, i valori e i collegamenti. Una seconda lettura in streaming individua le formule senza un risultato salvato. Gli errori Excel conservano la coordinata della cella. [`import_sources.py`](../app/import_sources.py) · [`template_contract.py`](../app/template_contract.py) |
| Controlli | `validate_workbook()` coordina la lettura dei byte e il confronto con il catalogo. `import_cells.py` interpreta intestazioni e celle. `RowValidator.validate()` verifica i campi e risolve aree, matrici e parametri. Usa `ValidationIssue` per indicare gravità, posizione, colonna, valore e indicazioni quando disponibili. Le righe vuote vengono ignorate. [Celle](../app/import_cells.py) · [Regole sui documenti](../app/document_validation.py) · [Validazione delle importazioni](../app/import_validation.py) |
| Proposte | `ImportAssistance.apply()` applica le normalizzazioni certe e prepara le proposte che richiedono una scelta. `territory_diagnostic()` verifica le province di appartenenza delle singole voci territoriali. Per una voce che contiene più comuni riconosciuti, `import-list-review.js` applica in bozza la separazione e le aggiunte provinciali pertinenti. L’annullamento conserva le altre correzioni e le province condivise da più proposte attive. [`import_assistance.py`](../app/import_assistance.py) · [`territory_assistance.py`](../app/territory_assistance.py) · [`import-list-review.js`](../app/static/import-list-review.js) |
| Piano | `CataloguePreview` legge gli stati esistenti. `compose_state()` costruisce i dati da salvare, `difference()` calcola le variazioni e `finalize_plans()` produce il piano per foglio e riga. Per un nuovo documento `id_catalogo` viene valorizzato nel rapporto a salvataggio concluso. [`import_plan.py`](../app/import_plan.py) · [`import_validation.py`](../app/import_validation.py) |

Il modulo [import_reporting.py](../app/import_reporting.py) contiene i tipi delle segnalazioni e delle righe, il risultato della validazione e la scrittura dei rapporti JSON e CSV. La rappresentazione che attraversa queste fasi è `ValidationResult`. Ogni `ValidatedRow` contiene riga di provenienza, dati letti, dati normalizzati, operazione e stato precedente quando applicabile. Il risultato raccoglie righe, segnalazioni, piani e contatori. Il catalogo viene consultato in lettura durante i controlli. Il browser riconosce un file di aggiornamento quando almeno una riga valorizza `id_catalogo`. Per CLI si usa `--update-existing`. [`import_validation.py`](../app/import_validation.py) · [`database.py`](../app/database.py)

I casi applicati ai dati e ai file, i limiti, le scelte richieste, le soglie e gli esempi di calcolo sono descritti nella [guida ai controlli di importazione](Guida_ai_controlli_di_importazione.md).

### Diagnostica del caricamento Excel

`RowValidator.issue()` emette `error` come gravità predefinita e usa `warning` quando il controllo lo prevede. `ValidationResult.ok` richiede che l’elenco degli errori sia vuoto. Per i doppioni, i controlli producono errori fino al completamento della decisione, che `review_view()` presenta con lo stato **Da verificare**. Gli avvisi possono accompagnare un documento **Pronto**. [`document_validation.py`](../app/document_validation.py) · [`import_preview.py`](../app/import_preview.py)

La tabella riporta i codici per risalire dalla segnalazione alla regola. I dettagli operativi e gli esempi sono nella guida ai controlli.

| Controllo | Codici nel risultato | Gravità |
| --- | --- | --- |
| Errori nativi Excel e intestazioni con formule prive di risultato | `excel_cell_error`, `invalid_excel_header` | Errore |
| Formula senza risultato salvato | `formula_no_result` | Errore per il titolo e i campi tecnici, avviso per gli altri campi modificabili |
| Titolo | `required_value` | Errore |
| Tipologia, fondo e campionamento | `invalid_document_kind`, `invalid_fund_type`, `sampling_period_too_long` | Errore |
| Anno e data storica | `invalid_date`, `conflicting_date`, `invalid_year`, `year_out_of_range` | Errore |
| Colonne alternative e caratteri | `conflicting_aliases`, `conflicting_document_kind`, `nul_character` | Errore |
| Tipo di fonte storico sconosciuto | `legacy_kind_unrecognised` | Avviso con tipologia vuota, errore con tipologia compilata |
| Matrici | `parameters_without_matrix`, `invalid_matrix`, `matrix_key_collision` | Errore |
| Parametri | `unknown_parameter`, `parameter_too_long` | Errore |
| Territori | `ambiguous_territory`, `incompatible_territory`, `unknown_or_incompatible_territory` | Errore |
| Voci vuote nelle liste | `empty_list_item` | Errore per le liste territoriali, avviso per le altre liste controllate |
| Fonti e link | `invalid_url`, `invalid_archive_reference`, `empty_link_item`, `invalid_reference_list`, `link_label_too_long`, `link_label_count`, `conflicting_link_label` | Errore |
| Fonte ripetuta | `duplicate_link` | Avviso per lo stesso tipo, errore per tipi diversi |
| Dati mancanti | `missing_document_kind`, `missing_date`, `missing_fund_type`, `missing_matrix`, `missing_link` | Avviso |
| Regione assente | `missing_region` | Errore se la regione è vuota e non è ricavabile dalle altre aree |
| Contesto territoriale storico | `historical_context` | Avviso alle condizioni documentate nella guida ai controlli |
| Voci ripetute | `duplicate_matrix`, `duplicate_parameter`, `duplicate_territory` | Avviso |
| Elementi storici ignorati | `legacy_column_ignored`, `legacy_sheet_ignored` | Avviso |
| Intestazioni e righe | `empty_header`, `duplicate_header`, `unknown_header`, `missing_header`, `row_width`, `empty_file`, `empty_catalogue` | Errore |
| Lettura Excel | `malformed_xlsx`, `missing_sheet`, `invalid_contribution_table`, `xlsx_sheet_too_large` | Errore |
| ID negli aggiornamenti | `catalogue_id_in_contribution`, `update_target_required`, `invalid_id`, `conflicting_row_reference`, `retired_catalogue_id`, `explicit_catalogue_id_required`, `existing_document_requires_update`, `unknown_catalogue_id`, `duplicate_id` | Errore |
| Operazioni di aggiornamento | `invalid_import_operation`, `stale_catalogue_revision`, `invalid_clear`, `invalid_matrix_removal` | Errore |
| Decisioni sui doppioni | `duplicate_review_required`, `file_duplicate_review_required`, `file_duplicate_conflict`, `duplicate_field_choices_required`, `duplicate_invalid_target`, `duplicate_target_repeated`, `duplicate_target_unavailable` | Errore fino alla risoluzione della scelta |
| Decisioni superate o incoerenti | `review_source_changed`, `review_proposal_changed`, `review_row_not_found`, `duplicate_case_changed`, `file_duplicate_case_changed`, `duplicate_decisions_wrong_mode` | Errore |
| Riferimenti e catalogo | `invalid_reference`, `invalid_parameter_vocabulary`, `catalogue_preview_error`, `reference_changed`, `database_import_error` | Errore |

Il caricamento può essere interrotto prima di creare un `ValidationResult`. `UploadError` e gli errori del modulo HTTP coprono file mancanti o multipli, estensione, dimensioni, macro, struttura del contenitore Excel e modulo non leggibile. I limiti del contenitore si applicano a tutti i fogli. Il controllo della sessione e del token CSRF protegge il modulo. La revisione identifica la versione della bozza visualizzata. [`excel_upload.py`](../app/excel_upload.py) · [`import_web.py`](../app/import_web.py)

I controlli condivisi con il terminale possono produrre anche `unsupported_format`, `xlsx_required_for_update`, `file_unreadable`, `invalid_encoding` e `malformed_csv`. Questi codici riguardano il comando di importazione e la lettura del CSV. [`import_sources.py`](../app/import_sources.py) · [`import_validation.py`](../app/import_validation.py)

### Doppioni e revisione dell’anteprima

1. `review_file_duplicates()` raggruppa le righe con un link condiviso o con dati validi identici. La scelta determina se mantenere una sola riga o tutte. [`import_reconciliation.py`](../app/import_reconciliation.py)
2. `review_duplicates()` confronta le nuove righe da importare con il catalogo. `DuplicateCatalogue` indicizza titoli, bibliografia, fonti e profili di matrici e parametri. `DuplicateComparison` propone integrazioni e rende esplicite le differenze per cui serve scegliere un valore. [`import_duplicates.py`](../app/import_duplicates.py) · [Regole di corrispondenza](Guida_Atlante_del_Fondo.md#possibili-doppioni)
3. `review_view()` prepara le righe con stato, errori, avvisi, confronto dei doppioni ed editor dei campi. Le proposte pertinenti vengono collocate accanto alla segnalazione. `decisions_from_form()` verifica identificativi di campi e proposte rispetto all’anteprima corrente e raccoglie le scelte in `ReviewDecisions`. [`import_preview.py`](../app/import_preview.py)

Le bozze Excel appartengono a un account. Il file originale, le decisioni e la revisione persistono nel database. Ogni transizione verifica la versione e registra l’evento. Ogni invio conserva una copia del rapporto. Quando la pratica cambia fase, il salvataggio rimuove le basi temporanee usate per risolvere conflitti di modifica. Il primo avvio rimuove anche le basi delle fasi già concluse. La cronologia legge gli eventi a pagine e carica a parte i riferimenti utili al riepilogo. Le pagine di consultazione e i rapporti archiviati usano i metadati della pratica. Il download o una nuova validazione leggono il file originale. La pagina del contributo pubblicato confronta il rapporto dell’ultimo invio con quello del salvataggio nel catalogo. Un autore può ritirare un contributo in attesa e riportarlo in bozza. L’evento di ritiro conserva il rapporto della bozza riaperta. La cronologia lo confronta con l’invio precedente all’evento e attribuisce i valori ai revisori registrati. Se l’amministratore tenta una decisione da un’anteprima superata, la motivazione resta privata fino alla nuova conferma. La pratica respinta collega il rapporto all’evento di ultimo invio. Un amministratore può aggiungere una precisazione finché il contributo è in correzione. Entrambe le azioni conservano le scelte salvate e aggiungono un evento alla cronologia. La pubblicazione aggiorna la pratica e i documenti nella stessa transazione. Le anteprime della modifica diretta e dell’accorpamento usano ancora `PreviewStore` nel processo. [Contributi](../app/contributions.py) · [Importazione web](../app/import_web.py)

`import-review.js` gestisce l’apertura delle righe, i campi modificati e il ritorno alla riga verificata. `import-edit-fields.js` costruisce i menu a partire dai valori restituiti dalla rotta `/gestione-catalogo/importazioni/{draft_id}/vocabolari`. Per regioni, province, comuni e parametri, `RowValidator` conserva il testo effettivamente controllato con le corrispondenze delle singole occorrenze. `_list_review()` prepara le proposte per ciascuna posizione, comprese le divisioni in più voci. `import-list-review.js` mantiene le scelte in ordine, ricostruisce il valore del campo e consente di annullare ciascuna modifica fino alla verifica. L’editor e la cella con errore condividono le stesse occorrenze. Quando il nome identifica univocamente un territorio e la correzione riguarda solo i suoi livelli superiori, `_list_review()` raggruppa le occorrenze che hanno le stesse alternative. `import-parent-review.js` applica le aggiunte o rimozioni alle liste correnti. [Correzioni condivise di province e regioni](../app/static/import-parent-review.js). Le ricerche leggono l’anagrafica e il vocabolario del catalogo. Il server applica i normali controlli al valore ricomposto. [Editor delle singole voci](../app/static/import-list-review.js) · [`import-review.js`](../app/static/import-review.js) · [`import-edit-fields.js`](../app/static/import-edit-fields.js) · [`import_review_fragments.html`](../app/templates/import_review_fragments.html)

### Verifica e salvataggio

**Salva e verifica**, nella barra che resta visibile durante la revisione, invia il modulo a `/gestione-catalogo/importazioni/{draft_id}/rivalida`. `handle()` rilegge il file originale con le decisioni del browser e aggiorna l’anteprima. Il POST a `/gestione-catalogo/importazioni/{draft_id}/conferma` confronta revisione della pagina e impronta del piano visualizzato con il risultato della nuova validazione. Se il piano o i casi di doppione in esame sono cambiati, l’app torna alla revisione con un messaggio di riconferma. Una pubblicazione estranea al piano mantiene valida la conferma. Le anteprime grandi per numero di righe o dimensione dei campi inviano i dati di una riga aperta alla volta. `contribution_review.py` riconcilia le scelte e gestisce la pubblicazione. `contribution_policy.py` definisce gli stati di partenza e di arrivo e i codici delle segnalazioni usati nei conteggi. L’interfaccia associa i codici ai testi. [Controller web](../app/import_web.py) · [Revisione](../app/contribution_review.py) · [Transizioni](../app/contribution_policy.py)

`commit_import()` usa un’unica transazione. Acquisisce il blocco di scrittura e verifica importazioni già registrate, vocabolario dei parametri, candidati al confronto dei doppioni, anche quando il confronto precedente era vuoto, e revisione dei documenti interessati. `write_document_snapshot()` salva il documento e aggiorna le associazioni. Per le nuove schede, `allocate_document_id()` assegna il codice AF nella stessa transazione. `add_document_origin()` registra i dati letti e normalizzati. Uno stesso file è riconosciuto tramite SHA-256 e le provenienze permettono di ritrovare i codici assegnati. [`importer.py`](../app/importer.py) · [`database.py`](../app/database.py)

## Vocabolari nel browser

`register_vocabulary_routes()` registra il GET e il POST di `/gestione-catalogo/vocabolari`. Il GET legge i parametri con `vocabulary_for_session()` e le aree con `territory_index()`. Le classificazioni riusano le costanti dei rispettivi vocabolari. Il template mostra i parametri in un’unica pagina. I territori sono divisi in pagine di 25 voci e la ricerca viene conservata quando si cambia pagina. [`vocabulary_web.py`](../app/vocabulary_web.py) · [`vocabularies.html`](../app/templates/vocabularies.html)

Il POST richiede il ruolo amministratore e il token CSRF associato alla sessione autenticata. Sotto blocco di scrittura, `add_parameter()` e `add_alias()` condividono con il terminale i controlli sul formato del codice e sull’univocità dei termini. Il salvataggio del parametro e del suo eventuale sinonimo avviene in un’unica transazione. Al successivo controllo o alla conferma di un’anteprima Excel, la validazione legge il vocabolario aggiornato dal catalogo. [`parameter_admin.py`](../app/parameter_admin.py) · [`parameter_vocabulary.py`](../app/parameter_vocabulary.py)

## Modifica, accorpamento ed esportazione

| Funzione | Percorso nel codice |
| --- | --- |
| **Modifica documenti** | `/gestione-catalogo/schede` usa `search_documents()` per mostrare l’elenco paginato con accesso alla modifica del singolo documento e ai doppioni. Il percorso di modifica dall’elenco conserva ricerca e pagina durante l’anteprima e il salvataggio. [Rotte di modifica](../app/document_edit_web.py) |
| **Modifica documento** | `document_edit_web.py` apre lo stato corrente e verifica la revisione del modulo. `validate_edit()` calcola una modifica parziale riusando `RowValidator` e la costruzione degli stati. Alla conferma usa `commit_import()` e registra il prima e il dopo nello storico delle modifiche da browser. [`document_edit_web.py`](../app/document_edit_web.py) · [`document_edit.py`](../app/document_edit.py) |
| **Doppioni nel catalogo** | `merge_candidates()` trova coppie già registrate. `catalogue_similarity()` conta le corrispondenze e usa gli stessi criteri dell’indice per motivare l’esito del confronto manuale. `commit_merge()` ricalcola il piano sotto blocco di scrittura, trasferisce le provenienze all’ID conservato e registra il reindirizzamento dell’ID accorpato. [`catalogue_merge_web.py`](../app/catalogue_merge_web.py) · [`catalogue_merge.py`](../app/catalogue_merge.py) · [`document_comparison.py`](../app/document_comparison.py) |
| **Esportazione dei risultati** | `export_search_results()` legge i documenti che corrispondono alla ricerca e le relative aree in gruppi. Genera un foglio `Risultati` da consultare e condividere. [`export_catalog.py`](../app/export_catalog.py) |
| **Excel per aggiornare documenti** | `export_catalog()` scrive il foglio `Documenti` con ID, revisione e dati correnti. Se necessario aggiunge coppie numerate per tutte le matrici del documento. [`export_catalog.py`](../app/export_catalog.py) · [`template_contract.py`](../app/template_contract.py) |
| **Storico** | `listing()` recupera in un unico elenco i contributi e, per gli amministratori, le importazioni senza una pratica web. `document_import_origins()` legge le provenienze. `document_edits()` recupera le variazioni registrate dal browser. [`import_history.py`](../app/import_history.py) |

## Controllare il progetto

Esegui i comandi dalla cartella del progetto con il Python dell’ambiente virtuale. Nel primo esempio, sostituisci `contributo.xlsx` con il percorso del file da controllare.

```bash
python -m app.importer contributo.xlsx --validate-only --assist
python -m app.export_catalog --help
python -m app.parameter_admin --help
python -m unittest discover -s tests -v
```

Il primo comando scrive un rapporto `contributo.validation.json` accanto all’Excel. Controlla `issues` per i problemi di riga e `piano` per le scritture calcolate. `--report` permette di scegliere dove scrivere il JSON. La validazione da terminale supporta anche CSV UTF-8, con separatore impostabile tramite `--delimiter`. [`importer.py`](../app/importer.py) · [`import_validation.py`](../app/import_validation.py)

Le prove di regressione costruiscono cataloghi temporanei. `test_finest_territorial_level_drives_search_and_map` verifica l’accordo tra ricerca e conteggi territoriali. `test_identical_documents_in_one_file_require_a_choice` copre il controllo delle righe ripetute. `test_browser_edit_and_excel_roundtrip_keep_all_matrices_and_origins` verifica modifica, export, reimportazione e provenienze. [`test_catalogue_workflows.py`](../tests/test_catalogue_workflows.py)

Le prove nel browser usano un server locale e un catalogo temporaneo per ogni scenario. Coprono lo svuotamento di un campo, la coerenza tra filtro ed Excel scaricato, le intestazioni errate, la scadenza del modulo e la ripresa dopo un blocco del database. Per eseguirle, installa Playwright nell’ambiente di sviluppo.

```bash
python -m pip install playwright
python -m playwright install chromium
python -m unittest discover -s tests -p "browser_*.py" -v
```

### Dove intervenire

| Intervento | Punto di partenza e dipendenze |
| --- | --- |
| Cambiare un’etichetta o la disposizione di una schermata | Parti dal template in `app/templates/`. Verifica i dati passati dalla relativa rotta e i selettori usati dal JavaScript. |
| Aggiungere o cambiare un filtro | Segui `read_search_filters()`, `DocumentFilters` e `_filtered_document_ids()`. Controlla l’aggiornamento dell’elenco, dell’export dei risultati e della dashboard con la stessa selezione. |
| Cambiare un campo Excel | Parti da `template_contract.py` e dal foglio `Documenti`. Verifica nella stessa modifica gli alias di intestazione, `RowValidator`, la costruzione dello stato e il tracciato di aggiornamento. |
| Cambiare una regola di riconoscimento territoriale | Esamina prima `TerritoryIndex.resolve()` e `territory_assistance.py`. Usa i casi con omonimi, province incompatibili e comuni nella stessa cella per verificare la correzione. |
| Registrare un parametro o un sinonimo | Usa **Vocabolari** nell’app o i comandi da terminale descritti nella [guida al database e ai vocabolari](Guida_al_database_e_ai_vocabolari.md#gestire-il-vocabolario-dei-parametri). |


## Account e revisione editoriale

`access_guard()` controlla ogni rotta applicativa prima del gestore. Il catalogo e l’esportazione dei risultati sono pubblici. Contributori e amministratori possono consultare i vocabolari. Contributi, file originali, rapporti e gestione sono protetti in base al ruolo. Le sessioni hanno durata di 12 ore e il database conserva l’impronta del token. `guard_form()` verifica il token CSRF per le operazioni di scrittura. Il login usa scrypt. All’interno della transazione le scritture web rileggono sessione, account, ruolo e token CSRF dopo aver acquisito il blocco, condiviso con le operazioni che revocano la sessione. I comandi da terminale accedono al database con i permessi del processo. I limiti di accesso sono controllati anche sui download del file originale e del rapporto e sulle operazioni amministrative. [Autenticazione](../app/accounts.py) · [Permessi web](../app/access_web.py)

Inviti e modifiche dei permessi passano per una conferma legata alla sessione e ai dati mostrati. Al salvataggio l’app ricontrolla i permessi e i dati sotto blocco di scrittura. Un amministratore non può disabilitare il proprio account o cambiarne il ruolo.

Per eseguire anche i test HTTP installa le dipendenze di sviluppo con `python -m pip install -r requirements-dev.txt`. Le prove comprendono accessi per ruolo e proprietario, riavvio durante la revisione, inviti, revoca delle sessioni, doppia approvazione e decisioni su file o cataloghi cambiati.

Entrambi i file dei requisiti fissano le versioni dirette e transitive per Python 3.12. Per aggiornare una dipendenza, rivedi anche le sue dipendenze transitive e verifica l’installazione con `python -m pip check`. Il workflow GitHub Actions esegue queste verifiche, i test HTTP e browser, una prova dell’immagine Docker e `pip-audit` sui requisiti fissati. Il pacchetto usa SQLite. I percorsi SQL per PostgreSQL richiedono un driver e un collaudo separato prima dell’uso. [Workflow](../.github/workflows/verifica.yml) · [Installazioni ripetibili con pip](https://pip.pypa.io/en/stable/topics/repeatable-installs/)
