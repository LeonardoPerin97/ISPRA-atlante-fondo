"""Read-only CSV and Excel preflight and catalogue reconciliation."""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from contextlib import ExitStack
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from .database import catalogue_busy, read_only_catalogue, validation_generation
from .document_catalog import LEGACY_UNCLASSIFIED, is_catalogue_id
from .document_validation import RowValidator
from .import_assistance import ImportAssistance, ReviewDecisions
from .import_cells import FIELD_ALIASES, detect_excel_update, read_cells, read_header, report_excel_cells
from .import_duplicates import SKIP_FILE_DUPLICATE
from .import_plan import OPERATIONS, CataloguePreview, compose_state, difference, digest
from .import_reconciliation import batch_document_ids, review_duplicates, review_file_duplicates
from .import_reporting import ValidatedRow, ValidationIssue, ValidationResult
from .import_sources import SourceError, csv_records, open_workbook, uploaded_excel_records, xlsx_records
from .models import Matrix
from .parameter_vocabulary import read_parameter_vocabulary
from .template_contract import DOCUMENT_FIELDS
from .territory import TerritoryIndex
from .territory_reference import load_reference


def _prepare_states(result):
    for row in result.rows:
        after = compose_state(row.data, row.before, operation=row.operation)
        row.data["_state"] = json.dumps(after, ensure_ascii=False)


def _prepare_duplicate_review(result, preview, decisions, territory):
    invalid_lines = {(i.sheet, i.line) for i in result.errors}
    invalid_ids = {i.document_id for i in result.errors if i.document_id}
    excluded = {
        n for n, row in enumerate(result.rows)
        if (row.sheet, row.line) in invalid_lines or row.data["id"] in invalid_ids
    }

    def issue(row, code, message, value=None, *, candidates=None, severity="error"):
        result.issues.append(ValidationIssue(
            severity, code, row.line if row else 0, "duplicati", message, value,
            document_id=row.data["id"] if row else None, sheet=row.sheet if row else "",
            candidates=candidates or [],
        ))

    invalid = excluded.copy()
    result.file_duplicate_cases = review_file_duplicates(result.rows, result.sha256, decisions, issue, excluded)
    (replacements, result.duplicate_cases, result.duplicate_checks,
     result.duplicate_snapshots) = review_duplicates(
        result.rows, preview, result.sha256, decisions, issue, excluded, territory, invalid,
    )
    for n, row in replacements.items():
        result.rows[n] = row


def finalize_plans(result):
    result.plans.clear()
    for row in result.rows:
        after = json.loads(row.data["_state"])
        changes = difference(row.before, after)
        result.plans.append({
            "sheet": row.sheet, "line": row.line, "id_catalogo": row.data["id"] or None,
            "operazione": (
                "gia_importato" if result.repeated else
                "integra_duplicato" if row.operation == "integra_duplicato" else
                "invariato" if not changes and row.before is not None else row.operation
            ),
            "revisione_attesa": digest(row.before) if row.before is not None else None,
            "modifiche": changes if not result.repeated and row.operation != SKIP_FILE_DUPLICATE else {},
            **({"decisione_duplicato": row.duplicate_decision} if row.duplicate_decision else {}),
            **({"decisione_duplicato_file": row.file_duplicate_decision} if row.file_duplicate_decision else {}),
        })

def validate_source(source_path: str | Path, *, delimiter=",", database_url=None,
                    legacy_upsert=False, assisted=False, decisions: ReviewDecisions | None = None,
                    update_existing=False, source_name=None, xlsx_limits=None):
    """Validate a contribution on disk without creating or modifying the catalogue."""
    path = Path(source_path)
    result = ValidationResult(
        str(path.resolve()), delimiter=delimiter, source_format=path.suffix.lower().removeprefix("."),
        source_name=source_name, reviewer=decisions.reviewer if decisions else None,
    )
    if result.source_format not in {"csv", "xlsx"}:
        issue = ("unsupported_format", "Usare un file CSV o XLSX")
    elif update_existing and result.source_format != "xlsx":
        issue = ("xlsx_required_for_update", "--update-existing è riservato ai file Excel di aggiornamento")
    else:
        try:
            raw = path.read_bytes()
        except OSError as exc:
            issue = ("file_unreadable", str(exc))
        else:
            return _validate(
                result, raw, database_url=database_url, assisted=assisted, decisions=decisions,
                update_existing=update_existing, legacy_upsert=legacy_upsert, xlsx_limits=xlsx_limits,
            )
    result.issues.append(ValidationIssue("error", issue[0], 0, "file", issue[1]))
    result.parse_complete = False
    return result


def validate_workbook(raw, filename, engine, *, decisions=None, limits=None):
    """Validate an uploaded XLSX against the running app's database."""
    result = ValidationResult(
        filename, source_format="xlsx", source_name=filename,
        reviewer=decisions.reviewer if decisions else None,
    )
    return _validate(result, raw, engine=engine, assisted=True, decisions=decisions,
                     update_existing=None, xlsx_limits=limits)


def _validate(result, raw, *, database_url=None, engine=None, assisted=False, decisions=None,
              update_existing=False, legacy_upsert=False, xlsx_limits=None):
    excel = result.source_format == "xlsx"
    result.sha256 = hashlib.sha256(raw).hexdigest()
    if decisions and decisions.sha256 != result.sha256:
        result.issues.append(ValidationIssue(
            "error", "review_source_changed", 0, "file",
            "Le decisioni si riferiscono a un altro file o il contributo originale è cambiato",
        ))
        decisions = None
    if assisted or (decisions and (
        decisions.accepted or decisions.manual or not (decisions.duplicates or decisions.file_duplicates)
    )):
        result.assistance = ImportAssistance(result.sha256, decisions)
    try:
        reference = load_reference()
        result.reference_fingerprint = reference.fingerprint
    except (OSError, ValueError, KeyError) as exc:
        reference = None
        result.issues.append(ValidationIssue("error", "invalid_reference", 0, "reference", str(exc)))
    try:
        with ExitStack() as stack:
            sheets = ()
            web_excel = excel and engine is not None and xlsx_limits is not None
            if web_excel:
                records, sheets = uploaded_excel_records(raw, xlsx_limits)
            elif excel:
                workbook, formulas = stack.enter_context(open_workbook(raw))
                records = xlsx_records(workbook, formulas, limits=xlsx_limits)
                sheets = workbook.sheetnames
            else:
                records = csv_records(raw, result.delimiter)
            if update_existing is None:
                update_existing, records = detect_excel_update(records)
            session = stack.enter_context(read_only_catalogue(database_url, engine=engine))
            if web_excel and session is not None:
                result.catalogue_generation = validation_generation(session)
            try:
                result.vocabulary = read_parameter_vocabulary(session=session)
            except ValueError as exc:
                result.issues.append(ValidationIssue(
                    "error", "invalid_parameter_vocabulary", 0, "file",
                    f"Vocabolario parametri non leggibile: {exc}",
                ))
            if session is not None:
                index = TerritoryIndex(session)
                matrices = dict(session.execute(select(Matrix.slug, Matrix.name)).all())
            else:
                index = TerritoryIndex.from_reference(reference) if reference is not None else None
                matrices = {}
            result.database_inspected = session is not None
            preview = CataloguePreview(session, result.sha256)
            result.repeated = preview.repeated
            _read_document_rows(result, records, index, matrices, excel, preview,
                                legacy_upsert, update_existing)
            if decisions and (decisions.duplicates or decisions.file_duplicates) and (not excel or result.update_existing):
                result.issues.append(ValidationIssue(
                    "error", "duplicate_decisions_wrong_mode", 0, "decisioni",
                    "Le decisioni sui duplicati si usano con i nuovi contributi Excel",
                ))
            if result.assistance:
                unused_ids, unused_rows = result.assistance.unused()
                for identity in unused_ids:
                    result.issues.append(ValidationIssue(
                        "error", "review_proposal_changed", 0, "decisioni",
                        "Proposta non più disponibile: rigenerare il rapporto prima di confermare", identity,
                    ))
                for sheet, line in unused_rows:
                    result.issues.append(ValidationIssue(
                        "error", "review_row_not_found", line, "decisioni",
                        "La riga indicata per una correzione manuale non è stata letta", sheet=sheet,
                    ))
            _prepare_states(result)
            for name in sheets:
                if name.casefold() == "esiti":
                    result.issues.append(ValidationIssue(
                        "warning", "legacy_sheet_ignored", 0, "",
                        "Il foglio Esiti del vecchio tracciato viene ignorato.", sheet=name,
                        suggestion="Per i nuovi contributi usa il template scaricabile dall’Atlante.",
                    ))
            if preview.repeated:
                saved_ids = batch_document_ids(result.rows, session, result.sha256)
                for row in result.rows:
                    if identity := saved_ids.get(row.key):
                        row.data["id"] = identity
            elif excel and result.parse_complete and not result.update_existing:
                _prepare_duplicate_review(result, preview, decisions, index)
            finalize_plans(result)
    except SourceError as exc:
        result.parse_complete = False
        result.issues.append(ValidationIssue(
            "error", exc.code, exc.line, "file", str(exc),
            line_end=exc.line_end, suggestion=exc.suggestion, sheet=exc.sheet,
        ))
    except (ValueError, OSError, sqlite3.Error, SQLAlchemyError) as exc:
        logging.getLogger(__name__).exception("Controllo del catalogo interrotto")
        message = ("Il catalogo è temporaneamente occupato." if catalogue_busy(exc)
                   else "Impossibile completare il controllo del catalogo.")
        result.issues.append(ValidationIssue(
            "error", "catalogue_preview_error", 0, "database", message,
            suggestion="Riprova tra poco. Se il problema persiste, contatta chi gestisce il catalogo.",
        ))
    return result


def _read_document_rows(result, records, index, matrices, excel, preview,
                        legacy_upsert, update_existing):
    headers = None
    current_template = False
    retired_headers = set()
    ids = {}
    result.update_existing = bool(update_existing)
    try:
        for record in records:
            line, end, sheet = record.line, record.line_end, record.sheet
            cells = record.cells
            if not record.has_data:
                result.blank_records += 1
                continue
            if headers is None:
                headers, retired_headers = read_header(record, result.issues, excel=excel, update_existing=update_existing)
                current_template = excel and set(headers) == set(DOCUMENT_FIELDS)
                continue
            adapted = read_cells(record, headers, retired_headers)
            if adapted is None:
                result.blank_records += 1
                continue
            raw_row, row = adapted
            legacy_id = next((row[a].strip() for a in FIELD_ALIASES["id"] if row.get(a, "").strip()), None)
            local_reference = row.get("riferimento_riga", "").strip()
            original_id = local_reference or legacy_id
            supplied_id = row.get("id_catalogo", "").strip()
            catalogue_id = supplied_id if not excel or update_existing else ""
            legacy_target = (
                legacy_id if not excel and legacy_upsert and "id_catalogo" not in headers
                and legacy_id and legacy_id.startswith("AF-") else ""
            )
            identity = catalogue_id or legacy_target
            row.pop("identificativo", None)
            row["id"] = identity
            if excel and not update_existing:
                row.pop("id_catalogo", None)
            check = RowValidator(result, index, line, end, matrices, sheet, web_links_only=current_template)
            if record.cell_issues:
                decisions = result.assistance.decisions if result.assistance else None
                report_excel_cells(record, headers, check, decisions)
            if excel and not update_existing and supplied_id:
                check.issue(
                    "id_catalogo", "catalogue_id_in_contribution",
                    "L’Atlante assegna l’ID ai nuovi documenti. Per aggiornarli usa un file Excel di aggiornamento.",
                    supplied_id,
                )
            if update_existing and not catalogue_id:
                check.issue("id_catalogo", "update_target_required", "Indica l’ID del documento esportato.")
            if excel and local_reference and legacy_id and local_reference != legacy_id:
                check.issue("riferimento_riga", "conflicting_row_reference",
                            "Usare un solo riferimento locale coerente per la riga", local_reference)
            if (not sheet and len(cells) != len(headers)) or (
                sheet and any(cell.strip() for cell in cells[len(headers):])
            ):
                check.issue("file" if sheet else "csv", "row_width",
                            "Numero di celle diverso dall'intestazione",
                            suggestion="Controllare le intestazioni e i separatori")
            if not preview.repeated and identity in preview.redirects:
                check.issue("id_catalogo", "retired_catalogue_id",
                            "ID già accorpato. Esporta il documento attivo prima di modificarlo.",
                            identity, suggestion=f"ID attivo: {preview.redirects[identity]}")
            exists = identity in preview.identities
            requested = row.get("operazione", "").strip().lower()
            explicit_update = bool(update_existing or identity)
            operation = requested or (
                "modifica" if update_existing or catalogue_id else
                "sostituisci" if legacy_target else "inserisci"
            )
            if operation not in OPERATIONS:
                check.issue("operazione", "invalid_import_operation", "Usare inserisci, modifica o sostituisci", requested)
                operation = "inserisci"
            before = preview.before(identity) if exists and operation != "inserisci" else None
            if not preview.repeated:
                if operation != "inserisci" and not explicit_update:
                    check.issue(
                        "id_catalogo", "explicit_catalogue_id_required",
                        "Per aggiornare, usa un export con id_catalogo compilato." if excel else
                        "Per aggiornare indicare id_catalogo (o --legacy-upsert per il CSV storico)",
                        identity,
                    )
                if operation == "inserisci" and explicit_update:
                    check.issue("id_catalogo", "existing_document_requires_update",
                                "ID già in uso o riservato a un aggiornamento esplicito", identity)
                if operation != "inserisci" and is_catalogue_id(identity) and not exists:
                    if identity in preview.withdrawn:
                        check.issue("id_catalogo", "withdrawn_catalogue_id",
                                    "Il documento è ritirato. Ripristinalo dal catalogo prima di aggiornarlo.", identity)
                    else:
                        check.issue("id_catalogo", "unknown_catalogue_id",
                                    "L’ID indicato per l’aggiornamento non esiste nel catalogo.", identity,
                                    suggestion="Verifica l’ID o esporta di nuovo il documento dal catalogo attivo.")
                revision = row.get("revisione", "").strip()
                if revision:
                    matches = before is not None and (
                        revision == digest(before) or (
                            not before["tipologia_documento"]
                            and revision == digest(before | {"tipologia_documento": LEGACY_UNCLASSIFIED})
                        )
                    )
                    if not matches:
                        check.issue("revisione", "stale_catalogue_revision",
                                    "Il documento è cambiato. Genera un nuovo file di aggiornamento.", revision)
            normalized = check.validate(
                row, before=before, operation=operation, original=raw_row,
                new_document=operation == "inserisci",
            )
            result.rows.append(ValidatedRow(line, end, normalized, sheet, original_id, raw_row,
                                            operation, before, corrections=check.corrections,
                                            review_lists=check.review_lists))
            identity = normalized["id"]
            if identity:
                if identity in ids:
                    first = ids[identity]
                    if not any(i.code == "duplicate_id" and i.line == first for i in result.issues):
                        result.issues.append(ValidationIssue(
                            "error", "duplicate_id", first, "id_catalogo",
                            f"ID ripetuto anche alla riga {line}", identity,
                            document_id=identity, sheet=sheet,
                        ))
                    check.issue("id_catalogo", "duplicate_id", f"ID già presente alla riga {first}", identity)
                else:
                    ids[identity] = line
    except SourceError as exc:
        result.parse_complete = False
        result.issues.append(ValidationIssue(
            "error", exc.code, exc.line, "file" if exc.code != "malformed_csv" else "csv", str(exc),
            line_end=exc.line_end, suggestion=exc.suggestion,
            sheet=exc.sheet,
        ))
    if result.parse_complete and not result.rows:
        code, column, message = (
            ("empty_file", "header", "Il file non contiene un’intestazione")
            if headers is None else ("empty_catalogue", "file", "Il file non contiene documenti")
        )
        result.issues.append(ValidationIssue(
            "error", code, 0, column, message, sheet="Documenti" if excel else "",
            suggestion="Compila almeno una riga nel foglio Documenti del template." if excel else None,
        ))


def validate_csv(csv_path: str | Path, *, delimiter=",", database_url=None):
    return validate_source(csv_path, delimiter=delimiter, database_url=database_url)
