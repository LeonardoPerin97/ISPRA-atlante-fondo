"""Regression tests for search, territory review and Excel round trips."""
from copy import deepcopy
from io import BytesIO
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from xml.etree import ElementTree
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from sqlalchemy import CheckConstraint, DefaultClause, MetaData, delete, inspect, select
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from app.catalogue_merge import MergeComparison, commit_merge, merge_candidates
from app.coverage import result_region_names, result_scopes
from app.database import build_engine, init_db
from app.document_map import document_location_map
from app.document_catalog import DOCUMENT_KIND_LABELS, KIND_CHECK_NAME, LEGACY_UNCLASSIFIED
from app.document_edit import initial_values, validate_edit
from app.excel_upload import SHEET_LIMITS, inspect_excel
from app.export_catalog import export_catalog
from app.import_assistance import ReviewDecisions
from app.import_duplicates import snapshot_duplicate_reasons
from app.import_history import document_edits, document_import_origins, import_history_page, import_report
from app.import_plan import digest, snapshot
from app.import_preview import correction_diff, decisions_from_form, review_view
from app.import_reporting import CSVImportError, CSVValidationError, write_report
from app.import_validation import validate_source, validate_workbook
from app.importer import commit_import, upsert_document, write_document_snapshot
from app.models import Area, AreaAlias, Base, Document, DocumentParameter, Parameter, ParameterAlias, ParameterDefinition
from app.parameter_catalog import BASE_VOCABULARY, alias_key
from app.parameter_vocabulary import vocabulary_for_session
from app.repository import DocumentFilters, get_document, redirected_document_id, search_documents, statistics
from app.serialization import document_payload
from app.template_contract import CONTRIBUTION_HEADER_ROW, DOCUMENT_FIELDS, EXPORT_FIELDS
from app.territory import territory_index
from app.territory_assistance import municipality_replacements
from app.territory_reference import name_key
from app.vocabularies import search_municipalities, suggest_areas


def xlsx(*rows, fields=DOCUMENT_FIELDS):
    book = Workbook()
    sheet = book.active
    sheet.title = "Documenti"
    sheet.append(list(fields))
    for row in rows:
        sheet.append([row.get(field) for field in fields])
    with BytesIO() as buffer:
        book.save(buffer)
        book.close()
        return buffer.getvalue()


class CatalogueWorkflows(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.database_url = f"sqlite:///{self.path / 'catalogo.sqlite3'}"
        self.engine = build_engine(self.database_url)
        self.addCleanup(self.engine.dispose)
        init_db(self.engine)

    def commit(self, result):
        self.assertTrue(result.ok, result.errors)
        commit_import(result, None, approved_plan=result.approval_hash, engine=self.engine)
        return result.plans[0]["id_catalogo"]

    def test_excel_errors_block_until_the_affected_fields_are_corrected(self):
        raw = xlsx({"title": "#REF!", "authors": "#N/A", "area_regione": "Lazio"},
                   fields=("title", "authors", "area_regione"))
        result = validate_workbook(raw, "errori.xlsx", self.engine)
        errors = [issue for issue in result.errors if issue.code == "excel_cell_error"]
        self.assertEqual([(i.sheet, i.line, i.column) for i in errors],
                         [("Documenti", 2, "titolo"), ("Documenti", 2, "autore")])
        self.assertIn("A2", errors[0].message)
        with self.assertRaises(CSVValidationError):
            commit_import(result, None, engine=self.engine)
        edits = ReviewDecisions(result.sha256, "", frozenset(), {
            ("Documenti", 2): ({"titolo": "Suoli del Lazio", "autore": "Gruppo di studio"}, "Verificato"),
        })
        corrected = validate_workbook(raw, "errori.xlsx", self.engine, decisions=edits)
        identity = self.commit(corrected)
        with Session(self.engine) as session:
            self.assertEqual(get_document(session, identity).title, "Suoli del Lazio")
        self.assertEqual(corrected.rows[0].raw["title"], "#REF!")

    def test_empty_excel_sheet_reports_missing_header(self):
        book = Workbook()
        book.active.title = "Documenti"
        with BytesIO() as buffer:
            book.save(buffer)
            book.close()
            result = validate_workbook(buffer.getvalue(), "vuoto.xlsx", self.engine)
        self.assertEqual([issue.code for issue in result.errors], ["empty_file"])

    def test_formulas_with_and_without_saved_results(self):
        raw = xlsx({"titolo": "Studio", "area_regione": "Lazio", "anno": "=2000+21",
                    "note": '="Testo"'}, fields=("titolo", "area_regione", "anno", "note"))
        # Excel writes a cached result alongside the formula. openpyxl writes only the formula.
        output = BytesIO()
        with ZipFile(BytesIO(raw)) as source, ZipFile(output, "w") as target:
            for member in source.infolist():
                data = source.read(member)
                if member.filename == "xl/worksheets/sheet1.xml":
                    namespaces = {"sheet": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
                    sheet = ElementTree.fromstring(data)
                    cached = sheet.find(".//sheet:c[sheet:f='2000+21']/sheet:v", namespaces)
                    self.assertIsNotNone(cached)
                    cached.text = "2021"
                    data = ElementTree.tostring(sheet, encoding="utf-8")
                target.writestr(member, data)
        result = validate_workbook(output.getvalue(), "formule.xlsx", self.engine)
        self.assertTrue(result.ok, result.errors)
        warnings = [i for i in result.warnings if i.code == "formula_no_result"]
        self.assertEqual([(i.column, i.line) for i in warnings], [("note", 2)])
        self.assertIn("D2", warnings[0].message)
        self.assertEqual(result.rows[0].data["anno"], "2021")

    def test_document_ids_are_assigned_in_row_order_and_restored_on_replay(self):
        raw = xlsx(
            {"id": "A01", "titolo": "Studio alfa", "area_regione": "Lazio"},
            {"id": "B02", "titolo": "Studio beta", "area_regione": "Campania"},
            fields=(*DOCUMENT_FIELDS, "id"),
        )
        result = validate_workbook(raw, "contributo.xlsx", self.engine)
        replay = validate_workbook(raw, "stessa-copia.xlsx", self.engine)
        approval = result.approval_hash
        self.assertEqual([plan["id_catalogo"] for plan in result.plans], [None, None])
        self.assertEqual(self.commit(result), "AF-00001")
        self.assertEqual(result.approval_hash, approval)
        self.assertEqual(self.commit(replay), "AF-00001")
        self.assertTrue(replay.repeated)
        self.assertEqual(replay.inserted, 0)
        for saved in (result, replay):
            payload = saved.payload()
            self.assertEqual([plan["id_catalogo"] for plan in payload["piano"]], ["AF-00001", "AF-00002"])
            self.assertEqual([row["id_catalogo"] for row in payload["rows"]], ["AF-00001", "AF-00002"])
        origins = import_report(self.engine, result.sha256)["provenienze"]
        self.assertEqual([origin["normalizzato"]["id"] for origin in origins], ["AF-00001", "AF-00002"])
        self.assertEqual([row.original_id for row in result.rows], ["A01", "B02"])

    def test_failed_import_leaves_the_numbers_available(self):
        with self.engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TRIGGER reject_test_row BEFORE INSERT ON documents "
                "WHEN NEW.title = 'Scrittura rifiutata' BEGIN SELECT RAISE(ABORT, 'test'); END"
            )
        raw = xlsx(
            {"titolo": "Prima riga", "area_regione": "Lazio"},
            {"titolo": "Scrittura rifiutata", "area_regione": "Campania"},
        )
        result = validate_workbook(raw, "contributo.xlsx", self.engine)
        with self.assertRaises(CSVImportError):
            self.commit(result)
        self.assertEqual([plan["id_catalogo"] for plan in result.plans], [None, None])
        self.assertIsNone(import_report(self.engine, result.sha256))
        with Session(self.engine) as session:
            self.assertEqual(session.scalars(select(Document.id)).all(), [])
        followup = validate_workbook(
            xlsx({"titolo": "Documento salvato", "area_regione": "Lazio"}), "nuovo.xlsx", self.engine,
        )
        self.assertEqual(self.commit(followup), "AF-00001")

    def test_duplicate_history_follows_original_file_through_later_merges(self):
        from app.import_duplicates import DuplicateDecision, REUSE, SEPARATE

        def row(title, url):
            return {"titolo": title, "area_regione": "Lazio", "link_documento": "https://example.org/" + url}

        def merge(kept, retired):
            with Session(self.engine) as session:
                comparison = MergeComparison(session, kept, retired)
                fields = dict.fromkeys(comparison.conflicts, "catalogo")
                revision = digest(comparison.plan(session, fields))
            return commit_merge(self.engine, kept, retired, fields, revision, "Ada")

        first = validate_workbook(xlsx(row("Primo", "a"), row("Secondo", "b")), "primo.xlsx", self.engine)
        self.commit(first)
        raw = xlsx(row("Altra descrizione", "a"), row("Nuova scheda", "b"))
        result = validate_workbook(raw, "secondo.xlsx", self.engine)
        reuse, separate = result.duplicate_cases
        target = reuse["candidati"][0]
        choices = ReviewDecisions(result.sha256, "Ada", frozenset(), {}, {
            reuse["id"]: DuplicateDecision(REUSE, target["id_catalogo"], dict.fromkeys(target["conflitti"], "catalogo")),
            separate["id"]: DuplicateDecision(SEPARATE),
        })
        self.commit(validate_workbook(raw, "secondo.xlsx", self.engine, decisions=choices))
        history = import_history_page(self.engine, result.sha256, "", 1)
        self.assertEqual((history["row_count"], history["integrated_count"], history["merge_count"]), (2, 1, 0))
        self.assertEqual([r["decisione"]["azione"] for r in history["rows"]], [REUSE, SEPARATE])
        third = validate_workbook(xlsx(row("Archivio", "c")), "terzo.xlsx", self.engine)
        self.commit(third)
        m1 = merge("AF-00002", "AF-00003")
        m2 = merge("AF-00004", "AF-00002")
        for batch, expected in ((first.sha256, [m2, m1]), (result.sha256, [m2, m1]), (third.sha256, [m2])):
            events = import_history_page(self.engine, batch, "accorpamenti", 1)
            self.assertEqual([event.id for event in events["merges"]], expected)
        historic_row = import_history_page(self.engine, result.sha256, "importazione", 1)["rows"][1]
        self.assertEqual((historic_row["id_importato"], historic_row["id_catalogo"]), ("AF-00003", "AF-00004"))

    def test_accorpamento_does_not_reuse_the_retired_code(self):
        source = self.path / "origine.csv"
        source.write_text(
            "id,titolo,area_regione\nPRIMO,Primo documento,Lazio\nSECONDO,Secondo documento,Lazio\n",
            encoding="utf-8",
        )
        result = validate_source(source, database_url=self.database_url)
        self.commit(result)
        self.assertEqual([row.original_id for row in result.rows], ["PRIMO", "SECONDO"])
        kept, retired = [plan["id_catalogo"] for plan in result.plans]
        self.assertEqual((kept, retired), ("AF-00001", "AF-00002"))
        with Session(self.engine) as session:
            comparison = MergeComparison(session, kept, retired)
            choices = dict.fromkeys(comparison.conflicts, "catalogo")
            revision = digest(comparison.plan(session, choices))
        commit_merge(self.engine, kept, retired, choices, revision, "")

        init_db(self.engine)
        followup = validate_workbook(
            xlsx({"titolo": "Terzo documento", "area_regione": "Lazio"}), "nuovo.xlsx", self.engine,
        )
        self.assertEqual(self.commit(followup), "AF-00003")
        with Session(self.engine) as session:
            self.assertIsNone(get_document(session, retired))
            self.assertEqual(redirected_document_id(session, retired), kept)
        replay = validate_source(source, database_url=self.database_url)
        self.assertTrue(replay.repeated)
        self.assertEqual([plan["id_catalogo"] for plan in replay.plans], [kept, kept])

    def test_parameter_names_work_in_excel_and_preserve_registered_spellings(self):
        names = {
            "LI": "Litio", "W": "Tungsteno", "PO4": "Fosfato",
            "BTEX": "Benzene / toluene / etilbenzene / xileni",
            "PFAS": "Sostanze perfluoroalchiliche e polifluoroalchiliche",
            "PCB": "Policlorobifenili", "IDROCARBURI_C_LE_12": "Idrocarburi leggeri",
        }
        for code, name in names.items():
            self.assertEqual(BASE_VOCABULARY.resolve(name), code)
        # Use both a descriptive label and the name without a symbol.
        labels = names | {"BTEX": BASE_VOCABULARY.terms["BTEX"].label}
        workbook = xlsx({"titolo": "Analisi dei suoli", "area_regione": "Lazio",
                         "matrice_1": "Suolo e sottosuolo",
                         "parametri_matrice_1": " | ".join(labels.values())})
        result = validate_workbook(workbook, "nomi-estesi.xlsx", self.engine)
        identity = self.commit(result)
        with Session(self.engine) as session:
            docs, total = search_documents(session, DocumentFilters(parameter=["Policlorobifenili"]))
            self.assertEqual(total, 1)
            self.assertEqual(docs[0].id, identity)
        # These spellings could be in an existing database from before the expansion.
        with Session(self.engine) as session, session.begin():
            session.add(ParameterDefinition(code="LI_TOT", label="Litio"))
            session.add(ParameterAlias(key=alias_key("Litio (Li)"), alias="Litio (Li)", code="LI_TOT"))
        with Session(self.engine) as session:
            vocab = vocabulary_for_session(session)
            self.assertEqual(vocab.resolve("Litio"), "LI_TOT")
            self.assertEqual(vocab.resolve("Litio (Li)"), "LI_TOT")
            self.assertEqual(vocab.resolve(vocab.terms["LI"].label), "LI")

    def test_geochemical_register_keeps_only_documented_or_approved_legacy_terms(self):
        sample = {"titolo": "Studio delle rocce", "area_regione": "Lazio", "matrice_1": "Rocce"}
        initial = validate_workbook(xlsx(sample | {"parametri_matrice_1": "Elio"}), "elio.xlsx", self.engine)
        self.assertIn("unknown_parameter", {issue.code for issue in initial.errors})
        self.assertIsNone(BASE_VOCABULARY.resolve("Oganesson"))
        self.assertIsNone(BASE_VOCABULARY.resolve("Tecnezio"))
        result = validate_workbook(xlsx(sample | {"parametri_matrice_1": "As | Nd | U"}), "studio.xlsx", self.engine)
        identity = self.commit(result)
        with Session(self.engine) as session, session.begin():
            document = get_document(session, identity)
            # Simulate a parameter saved before the starter register was narrowed.
            document.matrix_associations[0].parameters.append(
                DocumentParameter(parameter=Parameter(code="HE", name="He")))
            session.add(ParameterAlias(key=alias_key("Neon di prova"), alias="Neon di prova", code="NE"))
        with Session(self.engine) as session:
            vocab = vocabulary_for_session(session)
            self.assertEqual(vocab.resolve("Elio"), "HE")
            self.assertEqual(vocab.resolve("Neon di prova"), "NE")
            self.assertIsNone(vocab.resolve("Argon"))
            documents, total = search_documents(session, DocumentFilters(parameter=["Elio"]))
            self.assertEqual(total, 1)
            self.assertEqual(documents[0].id, identity)

    def test_guided_workbook_imports_only_rows_under_the_examples(self):
        template = Path(__file__).resolve().parents[1] / "template" / "Atlante_Fondo_template.xlsx"
        original = template.read_bytes()
        inspect_excel(original)
        empty = validate_workbook(original, template.name, self.engine, limits=SHEET_LIMITS)
        self.assertEqual([issue.code for issue in empty.errors], ["empty_catalogue"])

        with BytesIO(original) as source, BytesIO() as output:
            book = load_workbook(source)
            options = {row["code"]: (row["label"], " · ".join(row["aliases"]) or None)
                       for row in BASE_VOCABULARY.options()}
            vocabulary = {code: (label, aliases)
                          for field, code, label, aliases in book["Vocabolari"].iter_rows(
                              min_col=1, max_col=4, values_only=True) if field == "Parametro"}
            self.assertEqual(len(options), 86)
            self.assertEqual(vocabulary, options)
            self.assertTrue(all(label.casefold() != code.casefold()
                                for code, (label, _) in vocabulary.items()))
            sheet = book["Documenti"]
            header = tuple(cell.value for cell in sheet[CONTRIBUTION_HEADER_ROW])
            self.assertEqual(header, DOCUMENT_FIELDS)
            first = CONTRIBUTION_HEADER_ROW + 1
            last = CONTRIBUTION_HEADER_ROW + SHEET_LIMITS[0] - 1
            type_menu = next(
                rule for rule in sheet.data_validations.dataValidation if f"C{first}" in rule
            )
            self.assertTrue(type_menu.allowBlank)
            self.assertEqual(type_menu.formula1.strip('"').split(","), list(DOCUMENT_KIND_LABELS.values()))
            for row, title in ((first, "Primo contributo"), (last, "Ultimo contributo")):
                sheet.cell(row, 1, title)
                sheet.cell(row, header.index("area_regione") + 1, "Lazio")
            sheet.cell(last, 3, "ND")
            web_url, pdf_url = "https://example.org/studio", "https://example.org/allegato.pdf"
            link_list = f"{web_url} | {pdf_url}"
            links = sheet.cell(first, header.index("link_documento") + 1, link_list)
            links.hyperlink = web_url
            single = sheet.cell(last, header.index("link_documento") + 1, "Pagina della fonte")
            single.hyperlink = "https://example.org/fonte"
            book.save(output)
            book.close()
            raw = output.getvalue()
        inspect_excel(raw)
        result = validate_workbook(raw, "contributi.xlsx", self.engine, limits=SHEET_LIMITS)
        self.assertEqual([(row.line, row.data["titolo"]) for row in result.rows],
                         [(first, "Primo contributo"), (last, "Ultimo contributo")])
        self.assertEqual([row.data["tipologia_documento"] for row in result.rows], ["", ""])
        review_row = review_view(result, ReviewDecisions(result.sha256, "", frozenset(), {})).rows[0]
        self.assertIn((f"{first}:link_documento", "Link alla fonte", link_list), review_row["extra_editors"])
        identity = self.commit(result)
        with Session(self.engine) as session:
            self.assertEqual(session.scalars(select(Document.document_kind)).all(), [None, None])
            self.assertEqual({(link.link_type, link.target) for link in get_document(session, identity).links},
                             {("pagina_pubblicazione", web_url), ("pdf", pdf_url)})
            self.assertEqual([link.target for link in get_document(session, "AF-00002").links],
                             ["https://example.org/fonte"])

    def test_contribution_template_reports_each_invalid_link(self):
        data = {"titolo": "Contributo con link da correggere", "area_regione": "Lazio",
                "link_documento": "https://example.org/studio | allegato.pdf | file:///tmp/allegato.pdf |"}
        result = validate_workbook(xlsx(data, fields=DOCUMENT_FIELDS), "contributo.xlsx", self.engine)
        errors = [issue for issue in result.errors if issue.column == "link_documento"]
        self.assertEqual([issue.code for issue in errors], ["empty_link_item", "invalid_url", "invalid_url"])
        self.assertEqual([issue.value for issue in errors[1:]], ["allegato.pdf", "file:///tmp/allegato.pdf"])

    def test_existing_catalogue_keeps_document_ids_and_origins_when_kind_becomes_optional(self):
        previous = build_engine(f"sqlite:///{self.path / 'precedente.sqlite3'}")
        self.addCleanup(previous.dispose)
        schema = MetaData()
        for table in Base.metadata.sorted_tables:
            table.to_metadata(schema)
        documents = schema.tables["documents"]
        documents.c.document_kind.nullable = False
        documents.c.document_kind.server_default = DefaultClause(LEGACY_UNCLASSIFIED)
        documents.constraints.remove(next(c for c in documents.constraints if c.name == KIND_CHECK_NAME))
        previous_kinds = ", ".join(map(repr, (*DOCUMENT_KIND_LABELS, LEGACY_UNCLASSIFIED)))
        documents.append_constraint(CheckConstraint(f"document_kind IN ({previous_kinds})", name=KIND_CHECK_NAME))
        with previous.begin() as connection:
            schema.create_all(connection)
            connection.execute(schema.tables["document_id_counter"].insert().values(id=1, last_number=1))
            connection.execute(documents.insert().values(id="AF-00001", title="Documento precedente"))
            connection.execute(schema.tables["import_batches"].insert().values(
                sha256="0" * 64, filename="precedente.xlsx", source_format="xlsx", row_count=1,
            ))
            connection.execute(schema.tables["document_origins"].insert().values(
                batch_sha256="0" * 64, sheet="Documenti", line=7, document_id="AF-00001",
                raw_json="{}", normalized_json="{}",
            ))

        init_db(previous)
        init_db(previous)
        with Session(previous) as session:
            document = get_document(session, "AF-00001")
            self.assertIsNone(document.document_kind)
            self.assertIsNone(document_payload(document)["document_kind_label"])
            self.assertEqual([origin.filename for origin in document_import_origins(session, document.id)],
                             ["precedente.xlsx"])
        with previous.connect() as connection:
            self.assertEqual(connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one(), 1)
            self.assertEqual(connection.exec_driver_sql("PRAGMA foreign_key_check").all(), [])

    def territory_choices(self, *, title, region, province=None, municipality):
        raw = xlsx({
            "titolo": title, "tipologia_documento": "dataset", "anno": 2020,
            "area_regione": region, "area_provincia": province, "area_comune": municipality,
        })
        result = validate_workbook(raw, "territori.xlsx", self.engine)
        self.assertFalse(result.ok)
        previous = ReviewDecisions(result.sha256, "", frozenset(), {})
        view = review_view(result, previous)
        return raw, result, previous, view

    def apply_area(self, raw, result, previous, action_id):
        decisions = decisions_from_form(FormData({"territorio": action_id}), result, previous)
        return self.commit(validate_workbook(raw, "territori.xlsx", self.engine, decisions=decisions))

    def test_incompatible_region_requires_an_explicit_choice(self):
        for mode, expected_lazio in (("Rimosse Lazio", False), ("Mantenute Lazio", True)):
            raw, result, previous, view = self.territory_choices(
                title=f"Intervento {mode}", region="Lazio", municipality="Milano",
            )
            self.assertEqual(len(view.territory_choices), 2)
            with self.assertRaises(ValueError):
                decisions_from_form(FormData({"territorio": "inventato"}), result, previous)
            choice = next(key for key, info in view.territory_choices.items() if mode in info[2])
            identity = self.apply_area(raw, result, previous, choice)
            with Session(self.engine) as session:
                docs, _ = search_documents(session, DocumentFilters(q=mode, municipality=["058091"]))
                self.assertEqual(docs, [])
                coverage = statistics(session, DocumentFilters(q=mode))["area_counts"]
                self.assertEqual(any(area["code"] == "12" for area in coverage["regione"]), expected_lazio)
                docs, _ = search_documents(session, DocumentFilters(q=mode, municipality=["015146"]))
                self.assertEqual([d.id for d in docs], [identity])

    def test_staged_territory_choices_save_multiple_rows_and_reject_conflicting_alternatives(self):
        raw = xlsx(*({"titolo": title, "area_regione": "Lazio", "area_comune": "Milano"}
                     for title in ("Prima relazione", "Seconda relazione")))
        initial = validate_workbook(raw, "territori.xlsx", self.engine)
        previous = ReviewDecisions(initial.sha256, "", frozenset(), {})
        choices = review_view(initial, previous).territory_choices
        selected = [("territorio", key) for key, (_, _, reason) in choices.items() if "Rimosse Lazio" in reason]
        self.assertEqual(len(selected), 2)
        decisions = decisions_from_form(FormData(selected), initial, previous)
        self.assertEqual(sorted(decisions.manual), [("Documenti", 2), ("Documenti", 3)])
        self.assertTrue(validate_workbook(raw, "territori.xlsx", self.engine, decisions=decisions).ok)
        conflict = next(key for key, (row, _, reason) in choices.items()
                        if row == ("Documenti", 2) and "Mantenute Lazio" in reason)
        with self.assertRaisesRegex(ValueError, "Riga 2"):
            decisions_from_form(FormData(selected + [("territorio", conflict)]), initial, previous)
        cancelled = decisions_from_form(FormData(selected[1:]), initial, previous)
        self.assertEqual(set(cancelled.manual), {("Documenti", 3)})

    def test_shared_province_edit_preserves_independent_municipal_corrections(self):
        raw, initial, previous, view = self.territory_choices(
            title="Ambiti abruzzesi", region="Abruzzo", province="Pescara",
            municipality="Francavilla al mare | Torrevecchia Teatina | Ripa Teatina | Moscufo",
        )
        row = view.rows[0]
        group, = row["contexts"]
        self.assertEqual([item["field"] for item in group["columns"]], ["area_provincia"])
        self.assertEqual([item["slot"] for item in group["members"]], [0, 1, 2])
        self.assertEqual([[item["add"] for item in option] for option in group["options"]], [[["Chieti"]]])
        self.assertFalse(row["list_groups"])
        self.assertEqual(len(row["list_models"]["area_comune"]["items"]), 4)
        fields = {"area_provincia": "Pescara | Chieti",
                  "area_comune": "Collecorvino | Torrevecchia Teatina | Ripa Teatina | Moscufo"}
        form = FormData([part for key, value in fields.items()
                         for part in [("manuale", "2:" + key), ("valore:2:" + key, value)]])
        decisions = decisions_from_form(form, initial, previous)
        checked = validate_workbook(raw, "territori.xlsx", self.engine, decisions=decisions)
        self.assertFalse(review_view(checked, decisions).rows[0]["contexts"])
        identity = self.commit(checked)
        with Session(self.engine) as session:
            places = snapshot(get_document(session, identity))["territori"]
            self.assertEqual({p["source_label"] for p in places if p["type"] == "provincia"}, {"Pescara", "Chieti"})
            self.assertEqual({p["source_label"] for p in places if p["type"] == "comune"},
                             set(fields["area_comune"].split(" | ")))

    def test_splits_each_region_or_province_and_protects_an_official_compound(self):
        raw = xlsx({"titolo": "Due regioni", "area_regione": "MOLISE-ABRUZZO | Lazio"},
                   {"titolo": "Due province", "area_regione": "Abruzzo", "area_provincia": "Pescara-Chieti"},
                   {"titolo": "Nome composto", "area_regione": "Emilia-Romagna"})
        checked = validate_workbook(raw, "elenchi.xlsx", self.engine)
        previous = ReviewDecisions(checked.sha256, "", frozenset(), {})
        rows = review_view(checked, previous).rows
        for row, names in zip(rows, (["Molise", "Abruzzo"], ["Pescara", "Chieti"])):
            group, = row["list_groups"]
            option, = group["model"]["items"][0]["options"]
            self.assertEqual([name for name, _ in option], names)
            self.assertFalse(row["contexts"])
        self.assertEqual(rows[0]["list_groups"][0]["model"]["items"][1]["value"], "Lazio")
        self.assertFalse(rows[2]["list_groups"])
        self.assertEqual(rows[2]["list_models"]["area_regione"]["items"][0]["value"], "Emilia-Romagna")
        self.assertEqual([key.split(":")[1] for key in rows[0]["field_order"]], list(DOCUMENT_FIELDS))

    def test_correction_diff_marks_changed_entries_and_separator_only_edits(self):
        def marked(field, before, after):
            sides = correction_diff({"campo": field, "prima": before, "dopo": after})
            self.assertEqual(["".join(part for part, _ in side) for side in sides], [before, after])
            return ["".join(part for part, flag in side if flag).strip() for side in sides]
        for original in ("  Studio  ", ""):
            sides = correction_diff({"campo": "titolo", "originale": original, "prima": "Studio", "dopo": "Atlante"})
            self.assertEqual(["".join(part for part, _ in side) for side in sides], [original, "Atlante"])
        legacy = {"campo": "anno", "originale": "", "prima": "", "dopo": "2016"}
        left, _ = correction_diff(legacy, {"data": "2016-2018"})
        self.assertEqual("".join(part for part, _ in left), "2016-2018")
        self.assertEqual(marked("area_provincia", "Pescara", "Pescara | Chieti"), ["", "Chieti"])
        self.assertEqual(marked("parametri_matrice_1", "AS||PB", "AS|PB"), ["|", ""])
        self.assertEqual(marked("titolo", "Studio del suolo", "Studio del sottosuolo"), ["suolo", "sottosuolo"])

    def test_import_history_counts_content_changes_only(self):
        common = {"matrice_1": "Rocce", "parametri_matrice_1": "AS, PB"}
        workbook = xlsx(
            common | {"titolo": "Separazione automatica", "area_regione": "Lazio e Umbria",
                      "parametri_matrice_1": "Arsenico, Piombo"},
            common | {"titolo": "Separazione manuale", "area_regione": "Lazio, Umbria"},
            common | {"titolo": "Titolo da precisare", "area_regione": "Lazio, Umbria",
                      "parametri_matrice_1": "Arsenico; Piombo"},
        )
        first = validate_workbook(workbook, "correzioni.xlsx", self.engine)
        manual = {
            ("Documenti", 3): ({"area_regione": "Lazio | Umbria", "parametri_matrice_1": "AS | PB"}, "Impaginazione"),
            ("Documenti", 4): ({"titolo": "Titolo verificato", "parametri_matrice_1": "AS | PB"}, "Verifica"),
        }
        reviewed = validate_workbook(workbook, "correzioni.xlsx", self.engine,
            decisions=ReviewDecisions(first.sha256, "", frozenset(), manual))
        self.commit(reviewed)
        provenance = import_report(self.engine, reviewed.sha256)["provenienze"]
        self.assertTrue(all(entry["normalizzato"]["correzioni_importazione"] for entry in provenance))
        # Ask for a past/out-of-range page to exercise clamping after filtering.
        history = import_history_page(self.engine, reviewed.sha256, "importazione", 3)
        self.assertEqual((history["row_count"], history["first"], history["last"]), (1, 1, 1))
        row, = history["rows"]
        self.assertEqual(row["riga"], 4)
        entry, = row["correzioni"]
        self.assertEqual([change["campo"] for change in entry["modifiche"]], ["titolo"])

    def test_conflicting_province_and_independently_supported_branch(self):
        _, result, _, view = self.territory_choices(
            title="Cassino", region="Lazio", province="Roma", municipality="Cassino",
        )
        self.assertEqual(len(view.territory_choices), 2)
        self.assertFalse(any(entry["regola"] == "territorio_da_verificare"
                             for entry in result.assistance.entries))
        raw, result, previous, view = self.territory_choices(
            title="Milano e Frascati", region="Lazio", province="Roma", municipality="Milano | Frascati",
        )
        self.assertEqual(len(view.territory_choices), 1)
        identity = self.apply_area(raw, result, previous, next(iter(view.territory_choices)))
        with Session(self.engine) as session:
            detail = document_payload(get_document(session, identity))
        areas = {area["code"]: area["role"] for area in detail["area_details"]}
        self.assertEqual(areas["058039"], "ambito")
        self.assertEqual(areas["015146"], "ambito")
        self.assertEqual(areas["12"], "contesto")

    def test_municipality_proposals_target_each_incorrect_entry_in_the_list(self):
        raw, initial, previous, view = self.territory_choices(
            title="Elenco di comuni con due refusi", region="Lazio", province="Roma",
            municipality="Genzano di Roma | Frascat | Marino | Grottaferata",
        )
        issues = [issue for issue in view.rows[0]["issues"] if issue.area_item]
        self.assertEqual([(i.value, i.area_item, i.candidates[0]["code"]) for i in issues],
                         [("Frascat", (2, 4), "058039"), ("Grottaferata", (4, 4), "058046")])
        write_report(initial, self.path / "rapporto.json", self.path / "rapporto.csv")
        self.assertEqual(view.rows[0]["proposals"], [])
        self.assertTrue(all(not issue.proposals for issue in issues))
        proposal = next(p for p in initial.assistance.entries if p.get("voci_territoriali"))
        self.assertEqual([(v["posizione"], v["prima"], v["dopo"]) for v in proposal["voci_territoriali"]],
                         [(2, "Frascat", ["Frascati"]), (4, "Grottaferata", ["Grottaferrata"])])

        first = issues[0].candidates[0]["azioni"][0]["choice"]
        decisions = decisions_from_form(FormData({"territorio": first}), initial, previous)
        revised = validate_workbook(raw, "territori.xlsx", self.engine, decisions=decisions)
        unresolved = [i for i in review_view(revised, decisions).rows[0]["issues"] if i.area_item]
        self.assertEqual([(i.value, i.area_item) for i in unresolved], [("Grottaferata", (4, 4))])

        second = unresolved[0].candidates[0]["azioni"][0]["choice"]
        partly_corrected = decisions.manual["Documenti", 2][0]["area_comune"]
        form = FormData({"territorio": second, "manuale": "2:area_comune", "valore:2:area_comune": partly_corrected})
        checked = decisions_from_form(form, revised, decisions)
        identity = self.commit(validate_workbook(raw, "territori.xlsx", self.engine, decisions=checked))
        with Session(self.engine) as session:
            doc = snapshot(get_document(session, identity))
        self.assertEqual({a["source_label"] for a in doc["territori"] if a["type"] == "comune"},
                         {"Genzano di Roma", "Frascati", "Marino", "Grottaferrata"})

    def test_proposal_without_individual_candidate_is_attached_to_the_cell(self):
        raw, initial, before, view = self.territory_choices(
            title="Comuni citati senza separatore", region="Lazio", province="Roma",
            municipality="Frascati Marino",
        )
        issue, = (issue for issue in view.rows[0]["issues"] if issue.area_item)
        proposal, = issue.proposals
        self.assertEqual(view.rows[0]["proposals"], [])
        self.assertEqual(proposal["voci_territoriali"][0]["dopo"], ["Frascati", "Marino"])
        decisions = decisions_from_form(FormData({"applica_proposta": proposal["id"]}), initial, before)
        self.commit(validate_workbook(raw, "territori.xlsx", self.engine, decisions=decisions))

    def test_combined_municipalities_propose_adding_the_missing_province(self):
        raw, result, previous, view = self.territory_choices(
            title="Studio tra Caserta e Napoli", region="Campania", province="CE",
            municipality="Castel Volturno | Villa Literno (CE) e Giugliano in Campania (NA)",
        )
        issue, = (issue for issue in view.rows[0]["issues"] if issue.area_item)
        self.assertEqual(issue.area_item, (2, 2))
        self.assertEqual(issue.message, "Comuni riconosciuti. Manca la provincia di Napoli per Giugliano in Campania.")
        candidate, = issue.candidates
        action, = candidate["azioni"]
        self.assertEqual(action["etichetta"], "Separa i comuni e aggiungi Napoli")
        self.assertEqual(action["bozza"], {
            "comuni": ["Villa Literno", "Giugliano in Campania"],
            "province": [{"valore": "Napoli", "comuni": ["Giugliano in Campania"]}],
        })
        self.assertEqual(action["modifiche"], {
            "area_provincia": "CE | Napoli",
            "area_comune": "Castel Volturno | Villa Literno | Giugliano in Campania",
        })
        identity = self.apply_area(raw, result, previous, action["choice"])
        with Session(self.engine) as session:
            places = snapshot(get_document(session, identity))["territori"]
        self.assertEqual({p["code"] for p in places if p["type"] == "provincia"}, {"061", "063"})
        self.assertEqual({p["source_label"] for p in places if p["type"] == "comune"},
                         {"Castel Volturno", "Villa Literno", "Giugliano in Campania"})

    def test_single_occurrence_review_survives_partial_rechecks_and_preserves_other_lists(self):
        base = {"titolo": "Voci del contributo", "area_provincia": "Roma",
                "area_comune": "Genzano di Roma | Frascati Marino Albano Laziale",
                "matrice_1": "Rocce", "parametri_matrice_1": "PB | Arsenicco | CR VI e AS | Arsenicco",
                "matrice_2": "Acque sotterranee", "parametri_matrice_2": "CR_TOT"}
        raw = xlsx(base)
        initial = validate_workbook(raw, "voci.xlsx", self.engine)
        previous = ReviewDecisions(initial.sha256, "", frozenset(), {})
        row = review_view(initial, previous).rows[0]
        cells = {g["model"]["field"]: g["model"]["items"] for g in row["list_groups"]}
        self.assertEqual(cells["area_comune"][1]["options"], [
            [(name, name) for name in ("Frascati", "Marino", "Albano Laziale")],
        ])
        self.assertEqual([i["raw"] for i in cells["parametri_matrice_1"]],
                         ["PB", "Arsenicco", "CR VI e AS", "Arsenicco"])
        self.assertEqual([v for v, _ in cells["parametri_matrice_1"][2]["options"][0]], ["CR_VI", "AS"])
        self.assertEqual(row["list_models"]["parametri_matrice_2"]["title"], "Parametri · Acque sotterranee")
        self.assertEqual([i.parameter_item for i in row["issues"] if i.parameter_item], [(2, 4), (3, 4), (4, 4)])
        fields = {"area_comune": "Genzano di Roma | Frascati | Marino | Albano Laziale",
                  "parametri_matrice_1": "PB | Arsenicco | CR VI e AS | CU"}
        def form():
            return FormData([(key, val) for field, value in fields.items()
                             for key, val in (("manuale", f"2:{field}"), (f"valore:2:{field}", value))])
        edits = decisions_from_form(form(), initial, previous)
        partial = validate_workbook(raw, "voci.xlsx", self.engine, decisions=edits)
        self.assertFalse(partial.ok)
        group, = review_view(partial, edits).rows[0]["list_groups"]
        self.assertEqual([i["raw"] for i in group["model"]["items"] if i.get("problem")], ["Arsenicco", "CR VI e AS"])
        self.assertEqual(len(group["model"]["items"][2]["options"][0]), 2)
        with Session(self.engine) as session:
            self.assertEqual(session.scalars(select(Document)).all(), [])
        fields["parametri_matrice_1"] = "PB | CR_VI | AS | CU"
        checked = decisions_from_form(form(), partial, edits)
        ready = validate_workbook(raw, "voci.xlsx", self.engine, decisions=checked)
        self.assertEqual(ready.rows[0].raw["area_comune"], base["area_comune"])
        identity = self.commit(ready)
        with Session(self.engine) as session:
            state = snapshot(get_document(session, identity))
        self.assertEqual(state["matrici"], {"Acque sotterranee": ["CR_TOT"], "Rocce": ["AS", "CR_VI", "CU", "PB"]})
        self.assertEqual({a["source_label"] for a in state["territori"] if a["type"] == "comune"},
                         {"Genzano di Roma", "Frascati", "Marino", "Albano Laziale"})

    def test_list_review_keeps_empty_positions_and_qualified_municipal_choices(self):
        raw = xlsx({"titolo": "Lista mista", "area_comune": "Albano Laziale | | Castro | Frascat"})
        result = validate_workbook(raw, "territori.xlsx", self.engine)
        view = review_view(result, ReviewDecisions(result.sha256, "", frozenset(), {}))
        group, = view.rows[0]["list_groups"]
        compound, empty, homonym, typo = group["model"]["items"]
        self.assertEqual(compound["value"], "Albano Laziale")
        self.assertEqual(empty["raw"], "")
        self.assertTrue(empty["problem"])
        options = [option[0][0] for option in homonym["options"]]
        self.assertIn("Castro (075096)", options)
        self.assertGreater(len(set(options)), 1)
        self.assertTrue(all(" / " in option[0][1] for option in homonym["options"]))
        self.assertEqual(typo["options"][0][0][0], "Frascati")

    def test_space_separation_requires_one_complete_reading(self):
        labels = ("Uno", "Due Tre", "Uno Due", "Tre")
        names = {label: SimpleNamespace(id=i, name=label, area_type="comune", is_historical=False)
                 for i, label in enumerate(labels)}
        index = SimpleNamespace(exact_matches=lambda kind, name: [names[name]] if name in names else [])
        self.assertEqual(municipality_replacements(index, "Uno Due Tre", []), ())
        self.assertEqual(municipality_replacements(index, "Uno Due", []), ())
        del names["Uno Due"]
        self.assertEqual(municipality_replacements(index, "Uno Due Tre", []), ("Uno", "Due Tre"))

    def test_sparse_update_lists_start_from_the_catalogue_until_explicitly_cleared(self):
        identity = self.commit(validate_workbook(xlsx({
            "titolo": "Valori da integrare", "area_comune": "Frascati | Marino",
            "matrice_1": "Rocce", "parametri_matrice_1": "AS | PB",
        }), "base.xlsx", self.engine))
        raw = xlsx({"id_catalogo": identity, "operazione": "modifica", "matrice_1": "Rocce"},
                   fields=EXPORT_FIELDS)
        result = validate_workbook(raw, "aggiornamento.xlsx", self.engine)
        previous = ReviewDecisions(result.sha256, "", frozenset(), {})
        lists = review_view(result, previous).rows[0]["list_models"]
        self.assertEqual([i["value"] for i in lists["parametri_matrice_1"]["items"]], ["AS", "PB"])
        self.assertEqual({i["label"] for i in lists["area_comune"]["items"]}, {"Frascati", "Marino"})
        field = "2:parametri_matrice_1"
        edits = decisions_from_form(FormData({"manuale": field, f"valore:{field}": "[SVUOTA]"}), result, previous)
        checked = validate_workbook(raw, "aggiornamento.xlsx", self.engine, decisions=edits)
        self.assertEqual(self.commit(checked), identity)
        with Session(self.engine) as session:
            doc = snapshot(get_document(session, identity))
            self.assertEqual(doc["matrici"], {"Rocce": []})
            self.assertEqual({a["source_label"] for a in doc["territori"]}, {"Frascati", "Marino"})

    def test_finest_territorial_level_drives_search_and_map(self):
        base = {"tipologia_documento": "dataset", "area_regione": "Lazio"}
        source = xlsx(base | {"titolo": "Regionale"},
                      base | {"titolo": "Provinciale", "area_provincia": "Roma"},
                      base | {"titolo": "Comunale", "area_provincia": "Roma", "area_comune": "Frascati | Marino"})
        self.commit(validate_workbook(source, "territori.xlsx", self.engine))
        with Session(self.engine) as session:
            docs, _ = search_documents(session, DocumentFilters(municipality=["058091"]))
            self.assertEqual({doc.title for doc in docs}, {"Regionale", "Provinciale"})
            docs, _ = search_documents(session, DocumentFilters(province=["056"]))
            self.assertEqual({doc.title for doc in docs}, {"Regionale"})
            counts = statistics(session, DocumentFilters())["area_counts"]
            provinces = {row["code"]: row for row in counts["provincia"]}
            for code, total, local in (("058", 3, 2), ("056", 1, 0)):
                row = provinces[code]
                self.assertEqual((row["count"], row["direct"], row["inherited"]), (total, local, 1))
            docs, _ = search_documents(session, DocumentFilters())
            maps = {doc.title: document_location_map(doc) for doc in docs}
            for title, level, codes in (
                ("Regionale", "regione", {"12"}),
                ("Provinciale", "provincia", {"058"}),
                ("Comunale", "comune", {"058039", "058057"}),
            ):
                location_map = maps[title]
                self.assertEqual(location_map["level"], level)
                self.assertEqual({area["code"] for area in location_map["areas"]}, codes)
                self.assertFalse(location_map["missing"])
            for title in ("Provinciale", "Comunale"):
                self.assertEqual([region["code"] for region in maps[title]["regions"]], ["12"])
                self.assertEqual(maps[title]["view_box"], maps["Regionale"]["view_box"])

    def test_region_is_required_and_can_be_derived_from_a_municipality(self):
        regionless = xlsx({"titolo": "Dati geochimici"}, fields=("titolo",))
        result = validate_workbook(regionless, "senza-regione.xlsx", self.engine)
        self.assertEqual([(issue.code, issue.column) for issue in result.errors],
                         [("missing_region", "area_regione")])

        localized = xlsx({"titolo": "Dati geochimici", "area_comune": "Frascati"},
                         fields=("titolo", "area_comune"))
        identity = self.commit(validate_workbook(localized, "localizzato.xlsx", self.engine))
        update = xlsx({"id_catalogo": identity, "area_comune": "[SVUOTA]"}, fields=EXPORT_FIELDS)
        result = validate_workbook(update, "aggiornamento.xlsx", self.engine)
        self.assertEqual([issue.code for issue in result.errors], ["missing_region"])

        with Session(self.engine) as session:
            doc = get_document(session, identity)
            before = snapshot(doc)
            index = territory_index(session)
            initial = initial_values(before, index)
            edited = deepcopy(initial)
            edited.fields["area_comune"] = ""
            result = validate_edit(session, doc, before, initial, edited, index)
        self.assertEqual([issue.code for issue in result.errors], ["missing_region"])

    def test_excel_preview_distinguishes_an_invalid_region_from_blank_fields(self):
        raw = xlsx(
            {"titolo": "Studio con refuso", "area_regione": "intara toscana", "provincia": " - ", "comuni": "-"},
            {"titolo": "Studio con provincia", "area_regione": "-", "provincia": "Firenze", "comuni": "?"},
            {"titolo": "Studio senza regione", "area_regione": "?", "provincia": "-", "comuni": "-"},
            fields=("titolo", "area_regione", "provincia", "comuni"),
        )
        result = validate_workbook(raw, "segnaposto.xlsx", self.engine)
        self.assertEqual([(i.line, i.code, i.column) for i in result.errors], [
            (2, "unknown_or_incompatible_territory", "area_regione"),
            (4, "missing_region", "area_regione"),
        ])
        self.assertEqual(result.rows[0].raw["comuni"], "-")
        decisions = ReviewDecisions(result.sha256, "", frozenset(), {})
        view = review_view(result, decisions)
        invalid, ready, _ = view.rows
        edits = {editor["name"]: editor["value"] for editor in invalid["editors"]}
        self.assertEqual((edits["area_regione"], edits["area_provincia"], edits["area_comune"]),
                         ("intara toscana", "", ""))
        self.assertEqual(ready["status_code"], "ready")
        self.assertIn(("3:area_comune", "Comuni", ""), ready["extra_editors"])
        self.assertNotIn("area_comune", ready["list_models"])

        form = FormData({"manuale": "2:area_regione", "valore:2:area_regione": "Toscana"})
        decisions = decisions_from_form(form, result, decisions)
        rechecked = validate_workbook(raw, "segnaposto.xlsx", self.engine, decisions=decisions)
        self.assertEqual([(i.line, i.code) for i in rechecked.errors], [(4, "missing_region")])
        self.assertEqual(review_view(rechecked, decisions).rows[0]["status_code"], "ready")

    def test_schema_and_exports_use_the_current_fields(self):
        fields = (*DOCUMENT_FIELDS, "tipo_fonte", "data", "mese", "scala_territoriale", "codici_comune")
        raw = xlsx({"titolo": "Studio con tracciato storico", "tipo_fonte": "studio",
                    "data": "aprile-2020", "mese": "maggio", "scala_territoriale": "provinciale",
                    "codici_comune": "058039"}, fields=fields)
        result = validate_workbook(raw, "vecchio.xlsx", self.engine)
        identity = self.commit(result)
        with Session(self.engine) as session:
            state = snapshot(get_document(session, identity))
        self.assertEqual((state["anno"], state["tipologia_documento"]), ("2020", "studio_locale"))
        self.assertEqual([(area["type"], area["source_label"]) for area in state["territori"]],
                         [("comune", "Frascati")])
        self.assertFalse({"mese", "scala_territoriale", "tipo_fonte"} & state.keys())
        schema = inspect(self.engine)
        self.assertFalse({"publication_month", "territorial_scale"}
                         & {column["name"] for column in schema.get_columns("documents")})
        self.assertNotIn("scope_role", {column["name"] for column in schema.get_columns("document_areas")})
        exported = self.path / "aggiornamento.xlsx"
        export_catalog(exported, self.database_url, [identity])
        with exported.open("rb") as source:
            book = load_workbook(source, read_only=True)
            headers, row = list(book["Documenti"].values)
            book.close()
        values = dict(zip(headers, row))
        self.assertFalse({"codici_comune", "tipo_fonte", "mese", "scala_territoriale"} & values.keys())
        self.assertEqual(values["area_comune"], "Frascati")

    def test_savogna_name_is_repaired_in_existing_catalogues(self):
        corrected = "Savogna d'Isonzo-Sovodnje ob Soči"
        previous = "Savogna d'Isonzo-Sovodnje ob So?i"
        document_id = self.commit(validate_workbook(
            xlsx({"titolo": "Campionamento a Savogna", "area_comune": previous}),
            "vecchio-template.xlsx", self.engine,
        ))
        with Session(self.engine) as db, db.begin():
            area = db.scalar(select(Area).where(Area.code == "031022", Area.area_type == "comune"))
            self.assertEqual(area.name, corrected)
            area_id = area.id
            area.name, area.slug = previous, name_key(previous)
            db.execute(delete(AreaAlias).where(AreaAlias.area_id == area_id, AreaAlias.alias == name_key(previous)))

        init_db(self.engine)
        init_db(self.engine)
        with Session(self.engine) as db:
            index = territory_index(db)
            for spelling in (corrected, previous):
                area = index.resolve("comune", spelling)
                self.assertEqual((area.id, area.name, area.slug), (area_id, corrected, name_key(corrected)))
            document = get_document(db, document_id)
            self.assertIn(area_id, [association.area_id for association in document.area_associations])
            for spelling in ("Sovodnje ob Soči", "Sovodnje ob Soci"):
                items = search_municipalities(db, spelling)["items"]
                self.assertEqual([(item["code"], item["name"]) for item in items], [("031022", corrected)])

    def test_territorial_suggestions_use_the_selected_branch(self):
        with Session(self.engine) as session:
            towns = search_municipalities(session, "Castro", regions=("16",), provinces=("075",))
            self.assertEqual([town["code"] for town in towns["items"]], ["075096"])
            towns = search_municipalities(session, "Roma", regions=("12",), provinces=("058",), limit=1)
            self.assertEqual(towns["items"][0]["code"], "058091")
            self.assertEqual(search_municipalities(session, "Milano", regions=("12",))["total"], 0)
            choices = suggest_areas(session, "comune", "Castro", regions="Puglia", provinces="Lecce")
            self.assertEqual([item["value"] for item in choices["items"]], ["Castro (075096)"])
            choices = suggest_areas(session, "comune", "Castro", regions="Puglia | Lombardia", provinces="Lecce")
            self.assertIn("Castro (016065)", {item["value"] for item in choices["items"]})
            choices = suggest_areas(session, "comune", "Roma", regions="Lazio", provinces="Lecce")
            self.assertTrue(choices["scope_incomplete"])

    def test_results_region_names_include_regions_of_municipalities(self):
        source = xlsx({"titolo": "Rilievi in più province", "tipologia_documento": "dataset",
                       "area_comune": "Frascati | Genzano di Roma | Lecce"})
        identity = self.commit(validate_workbook(source, "rilievi.xlsx", self.engine))
        with Session(self.engine) as session:
            index = territory_index(session)
            documents = [get_document(session, identity)]
            scopes = result_scopes(session, documents)
            self.assertEqual(result_region_names(index, scopes)[identity], ["Lazio", "Puglia"])

            filters = DocumentFilters(municipality=["058039"])
            scopes = result_scopes(session, documents, filters)
            self.assertEqual(result_region_names(index, scopes)[identity], ["Lazio"])

    def test_keyword_search_folds_accents_and_preserves_like_literals(self):
        result = validate_workbook(xlsx({
            "titolo": "Rilievi a FORLÌ", "anno": 2022, "autore": "Università",
            "note": "Campione A_B al 5%", "tipologia_documento": "dataset", "area_regione": "Emilia-Romagna",
        }), "forli.xlsx", self.engine)
        identity = self.commit(result)
        with Session(self.engine) as session:
            for query in ("Forli", "Forlì", "FORLÌ", "UNIVERSITA Forli", "A_B 5%"):
                with self.subTest(query=query):
                    docs, _ = search_documents(session, DocumentFilters(q=query))
                    self.assertEqual([doc.id for doc in docs], [identity])
            docs, _ = search_documents(session, DocumentFilters(q="F_rli"))
            self.assertEqual(docs, [])

    def test_review_totals_count_documents_with_issues(self):
        complete = {
            "tipologia_documento": "dataset", "anno": 2022, "tipo_fondo": "naturale",
            "area_regione": "Lazio", "matrice_1": "Rocce", "link_documento": "https://example.org/rocce.pdf",
        }
        raw = xlsx(
            complete | {"titolo": "Documento completo"},
            {"titolo": "Documento con avvisi", "tipologia_documento": "dataset", "area_regione": "Lazio"},
            complete | {"titolo": "Documento con due errori", "anno": "ignoto",
                        "area_comune": "Territorio inventato", "link_documento": None},
        )
        result = validate_workbook(raw, "riepilogo.xlsx", self.engine)
        self.assertGreaterEqual(len(result.errors), 2)
        self.assertGreater(len(result.warnings), 2)
        view = review_view(result, ReviewDecisions(result.sha256, "", frozenset(), {}))
        self.assertEqual((len(view.rows), view.ready, view.warnings, view.blocking, view.duplicates),
                         (3, 2, 2, 1, 0))
        self.assertEqual([row["line"] for row in view.rows], [2, 3, 4])
        self.assertTrue(all(row["save_data"] for row in view.rows))

    def test_editing_a_ready_document_rechecks_the_source_for_duplicates(self):
        pdf = "https://example.org/relazione.pdf"
        catalogue = validate_workbook(xlsx({"titolo": "Relazione già catalogata", "link_documento": pdf,
                                            "area_regione": "Lazio"}),
                                      "catalogo.xlsx", self.engine)
        self.commit(catalogue)

        source = xlsx({"titolo": "Titolo nel contributo", "note": "Testo originario", "area_regione": "Lazio"})
        initial = validate_workbook(source, "contributo.xlsx", self.engine)
        empty = ReviewDecisions(initial.sha256, "", frozenset(), {})
        view = review_view(initial, empty)
        self.assertTrue(initial.ok)
        self.assertEqual(view.rows[0]["status"], "Pronto")
        self.assertIn(("2:titolo", "Titolo", "Titolo nel contributo"), view.rows[0]["extra_editors"])

        changes = {"titolo": "Nuovo titolo verificato", "autore": "Ente autore",
                   "note": "Testo riveduto", "link_documento": pdf}
        form = [(key, value) for field, value in changes.items()
                for key, value in (("manuale", f"2:{field}"), (f"valore:2:{field}", value))]
        edits = decisions_from_form(FormData(form), initial, empty)
        checked = validate_workbook(source, "contributo.xlsx", self.engine, decisions=edits)
        self.assertEqual([issue.code for issue in checked.errors], ["duplicate_review_required"])
        self.assertEqual(checked.rows[0].raw["note"], "Testo originario")
        case_id = checked.duplicate_cases[0]["id"]

        selections = decisions_from_form(FormData([*form, (f"doppione:{case_id}", "mantieni_separato")]), checked, edits)
        ready = validate_workbook(source, "contributo.xlsx", self.engine, decisions=selections)
        identity = self.commit(ready)
        with Session(self.engine) as session:
            doc = snapshot(get_document(session, identity))
        self.assertEqual({field: doc[field] for field in ("titolo", "autore", "note")},
                         {field: changes[field] for field in ("titolo", "autore", "note")})
        self.assertEqual(doc["riferimenti"][0]["target"], pdf)

    def test_duplicate_review_shows_catalogue_values_even_with_no_changes(self):
        existing = {
            "titolo": "Rapporto sui valori di fondo", "anno": 2022, "tipologia_documento": "dataset",
            "tipo_fondo": "naturale", "matrice_1": "Rocce", "link_documento": "https://example.org/fondo.pdf",
            "note": "Nota nel catalogo", "area_regione": "Lazio",
        }
        identity = self.commit(validate_workbook(xlsx(existing), "origine.xlsx", self.engine))
        source = xlsx(existing | {"note": "Nota proposta"})
        result = validate_workbook(source, "contributo.xlsx", self.engine)
        undecided = ReviewDecisions(result.sha256, "", frozenset(), {})
        view = review_view(result, undecided)
        self.assertEqual((view.pending_duplicates, view.blocking, view.ready), (1, 0, 0))
        row = view.rows[0]
        self.assertEqual(row["status"], "Da verificare")
        self.assertEqual(row["save_data"][0]["after_label"], "Nel file Excel")
        self.assertIn(("note", "Nota nel catalogo", "Nota proposta"), row["save_data"][0]["fields"])

        case = result.duplicate_cases[0]["id"]
        form = FormData({f"doppione:{case}": "scheda:0", f"scelta:{case}:0:note": "catalogo"})
        decisions = decisions_from_form(form, result, undecided)
        verified = validate_workbook(source, "contributo.xlsx", self.engine, decisions=decisions)
        after = review_view(verified, decisions)
        self.assertEqual((after.pending_duplicates, after.duplicates, after.ready), (0, 1, 1))
        self.assertEqual(verified.plans[0]["modifiche"], {})
        self.assertTrue(after.rows[0]["save_data"][0]["same_values"])
        self.assertEqual(after.rows[0]["save_data"][0]["id"], identity)
        self.assertIn(("note", "Nota nel catalogo", "Nota nel catalogo"), after.rows[0]["save_data"][0]["fields"])
        self.assertEqual(self.commit(verified), identity)
        self.assertEqual((verified.inserted, verified.reconciled), (0, 1))
        new = validate_workbook(
            xlsx({"titolo": "Nuova fonte", "area_regione": "Lazio"}), "nuovo.xlsx", self.engine,
        )
        self.assertEqual(self.commit(new), "AF-00002")

    def test_possible_duplicates_use_bibliography_links_and_parameters_by_matrix(self):
        fields = (*DOCUMENT_FIELDS, "link_pdf", "link_pubblicazione", "riferimento_archivio")
        title = "Studio del fondo geochimico dei suoli di Roma"
        similar = "Studio sui valori di fondo geochimico dei suoli di Roma"
        pdf = "https://example.org/studio.pdf"
        page = "https://example.org/studi/fondo"
        series = "https://example.org/studi/rapporti"
        archive = "Cartella 14, studio Roma"
        matrices = {"matrice_1": "Rocce", "parametri_matrice_1": "AS | PB",
                    "matrice_2": "Suolo e sottosuolo", "parametri_matrice_2": "ZN"}
        base_rows = [
            matrices | {"titolo": title, "anno": 2022, "autore": "Città di Roma", "link_pdf": pdf,
                        "link_pubblicazione": page, "riferimento_archivio": archive},
            {"titolo": "Atlante Lazio", "anno": 2021},
            {"titolo": "Rapporto sullo stato del fondo geochimico 2023", "link_documento": series},
            {"titolo": "Rapporto tecnico sui suoli industriali", "anno": 2017, "matrice_1": "Rocce"},
        ]
        geography = {"area_regione": "Lazio"}
        reference = validate_workbook(xlsx(*(geography | row for row in base_rows), fields=fields),
                                      "catalogo.xlsx", self.engine)
        self.commit(reference)

        reordered = {"matrice_1": "Suolo", "parametri_matrice_1": "zinco",
                     "matrice_2": "Rocce", "parametri_matrice_2": "piombo | arsenico"}
        cases = [
            ({"titolo": "Dati ambientali del Lazio", "link_documento": pdf + "#page=3"}, "stesso_pdf"),
            ({"titolo": similar, "link_documento": page}, "stesso_link"),
            ({"titolo": "Documento sulle acque", "link_documento": page}, "stesso_link"),
            ({"titolo": "ÀTLANTE Lazio!", "anno": 2021}, "titolo_anno"),
            ({"titolo": title, "link_documento": page}, "titolo_pubblicazione"),
            ({"titolo": title, "riferimento_archivio": archive}, "titolo_archivio"),
            ({"titolo": title}, None),
            (reordered | {"titolo": similar, "anno": 2022}, "titolo_simile_anno"),
            (reordered | {"titolo": similar, "autore": "CITTA di ROMA"}, "titolo_simile_autore"),
            (reordered | {"titolo": similar, "riferimento_archivio": archive}, "titolo_simile_archivio"),
            (reordered | {"titolo": similar}, None),
            (matrices | {"titolo": similar, "anno": 2022,
                         "parametri_matrice_1": "ZN", "parametri_matrice_2": "AS | PB"}, None),
            (matrices | {"titolo": similar, "anno": 2022, "parametri_matrice_2": None}, None),
            ({"titolo": "Rapporto tecnico sui suoli industriali italiani", "anno": 2017, "matrice_1": "Rocce"}, None),
            ({"titolo": "Rapporto sullo stato del fondo geochimico 2024", "link_documento": series}, "stesso_link"),
        ]
        for row, signal in cases:
            with self.subTest(row=row):
                result = validate_workbook(xlsx(geography | row, fields=fields), "candidato.xlsx", self.engine)
                reasons = [reason for case in result.duplicate_cases
                           for candidate in case["candidati"] for reason in candidate["segnali"]]
                if signal:
                    self.assertEqual({issue.code for issue in result.errors}, {"duplicate_review_required"})
                    expected = ["stesso_link", signal] if signal == "titolo_pubblicazione" else [signal]
                    self.assertEqual(reasons, expected)
                else:
                    self.assertTrue(result.ok, result.errors)
                    self.assertEqual(reasons, [])

    def test_shared_url_is_visible_before_row_errors_are_fixed(self):
        page = "https://example.org/pagina?id=5"
        existing = {"titolo":"Atlante", "area_regione":"Lazio", "link_pdf":page}
        other = {"titolo":"Nota diversa", "area_regione":"Umbria", "link_documento":page, "anno":"2016-2018"}
        self.commit(validate_workbook(xlsx(existing, fields=("titolo","area_regione","link_pdf")),
                                      "in-catalogo.xlsx", self.engine))
        result = validate_workbook(xlsx(other), "altro.xlsx", self.engine)
        case, = result.duplicate_cases
        self.assertEqual(case["stato"], "da_correggere")
        self.assertEqual(case["candidati"][0]["segnali"], ["stesso_link"])
        view = review_view(result, ReviewDecisions(result.sha256, "", frozenset(), {}))
        self.assertEqual((view.duplicates, view.blocking), (1, 1))
        self.assertFalse(result.ok)
        for url in (page, page + "9"):
            corrected = validate_workbook(xlsx(other | {"anno":2021, "link_documento":url}), "corretto.xlsx", self.engine)
            self.assertEqual(bool(corrected.duplicate_cases), url == page)
        with Session(self.engine) as session, session.begin():
            second = upsert_document(session, other | {"anno":"2021"}).id
        with Session(self.engine) as session:
            (a,b,reasons), = merge_candidates(session)[0]
            self.assertEqual(set((a[0], b[0])), {"AF-00001", second})
            self.assertIn("stesso_link", reasons)
            self.assertIn("stesso_link",MergeComparison(session,a[0],b[0]).similarity["reasons"])

    def test_rows_sharing_an_address_can_be_kept_or_excluded(self):
        url = "https://example.org/r/studio"
        first = {"titolo":"Studio geochimico", "area_regione":"Lazio", "link_documento":url}
        other = {"titolo":"Relazione distinta", "area_regione":"Umbria", "link_documento":url}
        raw = xlsx(first, other, other | {"link_documento":url + "/altro"})
        result = validate_workbook(raw,"due.xlsx",self.engine)
        group, = result.file_duplicate_cases
        self.assertEqual(group["righe"], [2,3])
        self.assertEqual(group["link"], [url])
        for choice, expected in ((2,1), ("tutte",0)):
            selected = ReviewDecisions(result.sha256, "", frozenset(), {}, file_duplicates={group["id"]: choice})
            checked = validate_workbook(raw,"due.xlsx",self.engine,decisions=selected)
            self.assertTrue(checked.ok, checked.errors)
            self.assertEqual(checked.excluded_duplicates, expected)
        locked = validate_workbook(xlsx(first, other | {"anno":"2016-2018"}),"errato.xlsx",self.engine)
        self.assertTrue(locked.file_duplicate_cases[0]["da_correggere"])
        self.assertFalse(locked.ok)

    def test_overlapping_file_links_do_not_merge_unrelated_rows(self):
        a, b = "https://example.org/alfa", "https://example.org/beta"
        fields = ("titolo","area_regione","link_documento")
        rows = [{"titolo":title,"area_regione":"Lazio","link_documento":link}
                for title,link in (("A",a),("B",f"{a} | {b}"),("C",b))]
        raw = xlsx(*rows,fields=fields)
        result = validate_workbook(raw,"piu-fonti.xlsx",self.engine)
        first, second = result.file_duplicate_cases
        self.assertEqual((first["righe"],second["righe"]),([2,3],[3,4]))
        for left,right,conflict in ((2,4,False),(2,3,True)):
            choices = ReviewDecisions(result.sha256, "", frozenset(), {},
                                      file_duplicates={first["id"]:left,second["id"]:right})
            checked = validate_workbook(raw,"piu-fonti.xlsx",self.engine,decisions=choices)
            self.assertEqual("file_duplicate_conflict" in [i.code for i in checked.errors], conflict)
            if not conflict:
                self.assertTrue(checked.ok, checked.errors)
                self.assertEqual(checked.excluded_duplicates,1)

    def test_file_duplicates_compare_territory_codes_and_keep_original_spelling(self):
        common = {"titolo": "Studio dei suoli", "anno": 2020}
        rows = [common | {"area_regione": value} for value in ("Lazio", "LAZIO", "12", "Umbria")]
        raw = xlsx(*rows)
        result = validate_workbook(raw, "aree.xlsx", self.engine)
        case, = result.file_duplicate_cases
        self.assertEqual(case["righe"], [2, 3, 4])
        self.assertFalse(result.ok)
        choices = ReviewDecisions(result.sha256, "", frozenset(), {}, file_duplicates={case["id"]: 3})
        reviewed = validate_workbook(raw, "aree.xlsx", self.engine, decisions=choices)
        self.commit(reviewed)
        self.assertEqual((reviewed.inserted, reviewed.excluded_duplicates), (2, 2))
        origin = import_report(self.engine, reviewed.sha256)["provenienze"][0]
        self.assertEqual(origin["originale"]["area_regione"], "LAZIO")

    def test_identical_documents_in_one_file_require_a_choice(self):
        document = {"titolo": "Rapporto geochimico", "tipologia_documento": "dataset", "anno": 2021, "area_regione": "Lazio"}
        source = xlsx(document | {"riferimento_riga": "A"},
                      document | {"anno": 2022},
                      document | {"riferimento_riga": "B"},
                      fields=(*DOCUMENT_FIELDS, "riferimento_riga"))
        initial = validate_workbook(source, "contributo.xlsx", self.engine)
        empty = ReviewDecisions(initial.sha256, "", frozenset(), {})
        view = review_view(initial, empty)
        self.assertFalse(initial.ok)
        self.assertEqual((view.pending_duplicates, view.duplicates, view.ready, view.blocking), (2, 2, 1, 0))
        case, = view.file_duplicate_cases
        self.assertEqual(case["righe"], [2, 4])
        key = f"doppione-file:{case['id']}"
        with self.assertRaises(ValueError):
            decisions_from_form(FormData({key: "3"}), initial, empty)

        choices = decisions_from_form(FormData({key: "4"}), initial, empty)
        checked = validate_workbook(source, "contributo.xlsx", self.engine, decisions=choices)
        view = review_view(checked, choices)
        self.assertEqual([row["status"] for row in view.rows], ["Escluso", "Pronto", "Pronto"])
        self.assertEqual((view.pending_duplicates, view.ready), (0, 2))
        with self.assertRaises(CSVImportError):
            commit_import(checked, None, engine=self.engine)
        self.commit(checked)
        self.assertEqual((checked.inserted, checked.excluded_duplicates, checked.skipped), (2, 1, 1))
        self.assertEqual([plan["id_catalogo"] for plan in checked.plans], [None, "AF-00001", "AF-00002"])
        provenance = import_report(self.engine, checked.sha256)["provenienze"]
        self.assertEqual([entry["riga"] for entry in provenance], [3, 4])
        decision = provenance[1]["normalizzato"]["decisione_duplicato_file"]
        self.assertEqual((decision["righe"], decision["conserva"]), ([2, 4], 4))
        history = import_history_page(self.engine, checked.sha256, "", 1)
        self.assertEqual((history["row_count"], history["integrated_count"]), (1, 0))
        self.assertEqual(history["rows"][0]["gruppi"], [decision])
        replay = validate_workbook(source, "rinominato.xlsx", self.engine)
        self.assertTrue(replay.repeated)
        self.assertEqual([plan["id_catalogo"] for plan in replay.plans], [None, "AF-00001", "AF-00002"])

    def test_manual_duplicate_comparison_reports_fields_and_catalogue_evidence(self):
        base = {
            "titolo": "Studio del fondo geochimico dei suoli di Roma",
            "autore": "Città di Roma", "anno": "2022", "area_regione": "Lazio", "area_provincia": "Roma",
            "matrice_1": "Rocce", "parametri_matrice_1": "AS | PB",
            "matrice_2": "Suolo e sottosuolo", "parametri_matrice_2": "ZN",
            "link_documento": "https://example.org/rapporto.pdf",
        }
        related = base | {
            "titolo": "Studio sui valori di fondo geochimico dei suoli di Roma",
            "autore": "Citta di Roma", "area_provincia": "Roma | Latina",
            "matrice_1": "Suolo e sottosuolo", "parametri_matrice_1": "zinco",
            "matrice_2": "Rocce", "parametri_matrice_2": "PB | AS",
            "link_documento": base["link_documento"] + "#page=3 | https://example.org/scheda",
        }
        unrelated = base | {
            "titolo": "Registro delle precipitazioni",
            "link_documento": "https://example.org/precipitazioni.pdf",
        }
        with Session(self.engine) as session, session.begin():
            first_id, second_id, third_id = (
                upsert_document(session, row).id for row in (base, related, unrelated)
            )

        with Session(self.engine) as session:
            match = MergeComparison(session, first_id, second_id).similarity
            self.assertEqual(set(match["equal"]), {"anno", "autore", "matrici"})
            self.assertEqual(set(match["similar"]), {"titolo", "territori", "riferimenti"})
            self.assertEqual(match["compared"], 6)
            (first, second, reasons), = merge_candidates(session)[0]
            self.assertEqual((first[0], second[0]), (first_id, second_id))
            self.assertEqual(reasons, ["stesso_pdf", "titolo_simile_anno", "titolo_simile_autore"])
            self.assertEqual(match["reasons"], reasons)
            self.assertEqual(match, MergeComparison(session, second_id, first_id).similarity)

            no_match = MergeComparison(session, first_id, third_id).similarity
            self.assertEqual(set(no_match["equal"]), {"anno", "autore", "territori", "matrici"})
            self.assertEqual(no_match["compared"], 6)
            self.assertEqual(no_match["reasons"], [])

    def test_merge_candidates_match_exhaustive_comparison_order_and_limit(self):
        title = "Studio del fondo geochimico dei suoli di Roma"
        similar = "Studio sui valori di fondo geochimico dei suoli di Roma"
        rocks = {"matrice_1": "Rocce", "parametri_matrice_1": "AS"}
        soils = {"matrice_1": "Suolo", "parametri_matrice_1": "AS"}
        page = "https://example.org/studi/fondo"
        pdf = "https://example.org/studi/fondo.pdf"
        archive = "Cartella 14, studio Roma"
        rows = [
            rocks | {"titolo": title, "anno": "2022", "autore": "Città di Roma",
                     "link_pubblicazione": page+"#studio", "link_pdf": pdf+"#page=1",
                     "riferimento_archivio": archive},
            rocks | {"titolo": similar, "anno": "2022"},
            rocks | {"titolo": similar, "autore": "Citta di Roma"},
            rocks | {"titolo": similar, "riferimento_archivio": archive},
            rocks | {"titolo": similar, "link_pubblicazione": page+"#studio"},
            rocks | {"titolo": similar, "link_pubblicazione": page+"#allegato"},
            soils | {"titolo": similar, "anno": "2022"},
            soils | {"titolo": title, "anno": "2022"},
            {"titolo": "Relazione finale", "link_pdf": pdf+"#page=2"},
            {"titolo": "Scheda tecnica", "link_documento": page+"#studio"},
        ]
        with Session(self.engine) as session, session.begin():
            identities = [upsert_document(session, {"area_regione": "Lazio"} | row).id for row in rows]

        with Session(self.engine) as session:
            documents = [(identity, snapshot(get_document(session, identity))) for identity in identities]
            vocabulary = vocabulary_for_session(session)
            expected = []
            for (first, left), (second, right) in combinations(documents, 2):
                reasons = snapshot_duplicate_reasons(left, right, vocabulary)
                if reasons:
                    expected.append(((first, left["titolo"]), (second, right["titolo"]), reasons))
            expected.sort(key=lambda pair: ("stesso_pdf" not in pair[2], -len(pair[2]), pair[0][0], pair[1][0]))
            self.assertEqual(merge_candidates(session), (expected, False))
            self.assertEqual(merge_candidates(session, 3), (expected[:3], True))
            from_first = {second[0]: reasons for first, second, reasons in expected if first[0] == identities[0]}
            self.assertIn("titolo_simile_anno", from_first[identities[1]])
            self.assertIn("titolo_simile_autore", from_first[identities[2]])
            self.assertIn("titolo_simile_archivio", from_first[identities[3]])
            self.assertNotIn(identities[5], from_first)
            self.assertNotIn(identities[6], from_first)
            self.assertIn("titolo_anno", from_first[identities[7]])
            self.assertIn("stesso_pdf", from_first[identities[8]])
            self.assertIn("stesso_link", from_first[identities[9]])

    def test_identical_rows_can_be_kept_with_an_explicit_choice(self):
        document = {"titolo": "Rapporto identico", "tipologia_documento": "dataset", "anno": 2020, "area_regione": "Lazio"}
        source = xlsx(document, document)
        initial = validate_workbook(source, "contributo.xlsx", self.engine)
        empty = ReviewDecisions(initial.sha256, "", frozenset(), {})
        case, = initial.file_duplicate_cases
        choices = decisions_from_form(FormData({f"doppione-file:{case['id']}": "tutte"}), initial, empty)
        checked = validate_workbook(source, "contributo.xlsx", self.engine, decisions=choices)
        self.commit(checked)
        self.assertEqual((checked.inserted, checked.excluded_duplicates), (2, 0))

        copy_source = xlsx(document | {"riferimento_riga": "C"}, document | {"riferimento_riga": "D"},
                           fields=(*DOCUMENT_FIELDS, "riferimento_riga"))
        copy = validate_workbook(copy_source, "copia.xlsx", self.engine)
        self.assertEqual(copy.duplicate_cases, [])
        case, = copy.file_duplicate_cases
        empty = ReviewDecisions(copy.sha256, "", frozenset(), {})
        choices = decisions_from_form(FormData({f"doppione-file:{case['id']}": "3"}), copy, empty)
        checked = validate_workbook(copy_source, "copia.xlsx", self.engine, decisions=choices)
        self.assertEqual([(error.code, error.line) for error in checked.errors],
                         [("duplicate_review_required", 3)])
        catalogue_case, = checked.duplicate_cases
        self.assertEqual(len(catalogue_case["candidati"]), 2)

    def test_parameter_change_invalidates_the_duplicate_review_at_save(self):
        existing = {"titolo": "Rapporto finale discarica dell’Inviolata", "anno": 2023, "area_regione": "Lazio",
                    "matrice_1": "Rocce", "parametri_matrice_1": "AS"}
        identity = self.commit(validate_workbook(xlsx(existing), "origine.xlsx", self.engine))
        incoming = xlsx(existing | {"titolo": "Rapporto finale della discarica dell’Inviolata",
                                    "parametri_matrice_1": "PB"})
        before_change = validate_workbook(incoming, "nuovo.xlsx", self.engine)
        self.assertEqual(before_change.duplicate_cases, [])
        with Session(self.engine) as session, session.begin():
            current = snapshot(get_document(session, identity))
            write_document_snapshot(session, identity, current | {"matrici": {"Rocce": ["PB"]}})
        with self.assertRaisesRegex(CSVImportError, "Il catalogo è cambiato durante il controllo duplicati"):
            self.commit(before_change)
        after_change = validate_workbook(incoming, "nuovo.xlsx", self.engine)
        self.assertEqual(after_change.duplicate_cases[0]["candidati"][0]["segnali"], ["titolo_simile_anno"])

    def test_browser_edit_and_excel_roundtrip_keep_all_matrices_and_origins(self):
        result = validate_workbook(xlsx({
            "riferimento_riga": "Studio A", "titolo": "Studio di fondo", "anno": 2019,
            "tipologia_documento": "studio", "area_regione": "Puglia", "area_provincia": "Lecce",
            "matrice_1": "Rocce", "parametri_matrice_1": "AS", "link_documento": "https://example.org/fonte.pdf",
        }, fields=(*DOCUMENT_FIELDS, "riferimento_riga")), "contributo.xlsx", self.engine)
        identity = self.commit(result)
        old_export = self.path / "tracciato-tre.xlsx"
        export_catalog(old_export, self.database_url, [identity])
        with Session(self.engine) as session:
            doc = get_document(session, identity)
            before = snapshot(doc)
            index = territory_index(session)
            initial = initial_values(before, index)
            edited = deepcopy(initial)
            edited.fields["area_comune"] = "Castro (075096)"
            edited.fields["tipologia_documento"] = ""
            for matrix in edited.matrices:
                matrix.update(selected=True, parameters="AS | PB")
            result = validate_edit(session, doc, before, initial, edited, index)
        self.assertEqual(self.commit(result), identity)
        with Session(self.engine) as session:
            document = get_document(session, identity)
            self.assertIsNone(document.document_kind)
            state_after_edit = snapshot(document)
            self.assertEqual(len(state_after_edit["matrici"]), 5)
            origins = document_import_origins(session, identity)
            self.assertTrue(all(origin.uploader is None for origin in origins))
            self.assertEqual([(o.filename, o.sheet, o.line, o.original_id) for o in origins],
                             [("contributo.xlsx", "Documenti", 2, "Studio A")])
            self.assertEqual(len(document_edits(session, identity, offset=0, limit=25)), 1)

        stale = validate_workbook(old_export.read_bytes(), old_export.name, self.engine)
        self.assertIn("stale_catalogue_revision", {issue.code for issue in stale.errors})
        technical = self.path / "correzioni.xlsx"
        export_catalog(technical, self.database_url, [identity])
        same = validate_workbook(technical.read_bytes(), technical.name, self.engine)
        self.assertTrue(same.ok, same.errors)
        self.assertEqual(same.plans[0]["modifiche"], {})
        book = load_workbook(technical)
        sheet = book["Documenti"]
        columns = {cell.value: cell.column for cell in sheet[1]}
        self.assertIsNone(sheet.cell(2, columns["tipologia_documento"]).value)
        self.assertEqual(set(columns) - set(EXPORT_FIELDS),
                         {"matrice_4", "matrice_5", "parametri_matrice_4", "parametri_matrice_5"})
        fifth = sheet.cell(2, columns["matrice_5"]).value
        sheet.cell(2, columns["parametri_matrice_5"], "[SVUOTA]")
        book.save(technical)
        book.close()
        revised = validate_workbook(technical.read_bytes(), technical.name, self.engine)
        self.assertEqual(self.commit(revised), identity)
        with Session(self.engine) as session:
            state = snapshot(get_document(session, identity))
            self.assertEqual(state["matrici"], state_after_edit["matrici"] | {fifth: []})
            self.assertEqual(state["riferimenti"], state_after_edit["riferimenti"])
            self.assertEqual(state["territori"], state_after_edit["territori"])
            self.assertEqual([o.filename for o in document_import_origins(session, identity)],
                             ["contributo.xlsx", "correzioni.xlsx"])
