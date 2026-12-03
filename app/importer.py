from __future__ import annotations

import argparse
import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from .document_visibility import latest_visibility_event
from .config import settings
from .database import allocate_document_id, build_engine, init_db, lock_catalogue_write, validation_generation
from .document_catalog import is_catalogue_id
from .import_assistance import ReviewDecisions
from .import_reporting import (
    CSVImportError, CSVValidationError, ValidationIssue, ValidationResult, report_paths, write_report,
)
from .document_validation import RowValidator
from .import_validation import finalize_plans, validate_source
from .import_plan import SCALARS, compose_state, difference, digest, snapshot
from .import_reconciliation import batch_document_ids, duplicate_review_current
from .models import (
    Document,
    DocumentArea,
    DocumentLink,
    DocumentOrigin,
    ImportBatch,
    DocumentMatrix,
    DocumentParameter,
    Matrix,
)
from .parameter_vocabulary import vocabulary_for_session
from .repository import (
    get_or_create_matrix,
    get_or_create_parameter,
    redirected_document_id,
    slugify,
)
from .territory import AmbiguousAreaError, territory_index
from .territory_reference import reference_fingerprint


def _value(row: dict[str, str], *keys: str) -> str | None:
    for key in keys:
        value = row.get(key)
        if value is not None and value.strip():
            return value.strip()
    return None


def upsert_document(session: Session, row: dict[str, str]) -> Document:
    """Validate a programmatic row before changing any document or association."""
    lock_catalogue_write(session)
    result = ValidationResult("<record>", vocabulary=vocabulary_for_session(session))
    key = "atlante_import_matrix_names"
    if key not in session.info:
        session.info[key] = dict(
            session.execute(select(Matrix.slug, Matrix.name)).all()
        )
    check = RowValidator(result, territory_index(session), 1, 1, session.info[key])
    legacy_id = _value(row, "id", "identificativo") or ""
    identity = _value(row, "id_catalogo") or (legacy_id if is_catalogue_id(legacy_id) else None)
    if identity and (target := redirected_document_id(session, identity)):
        raise ValueError(f"ID {identity} già accorpato in {target}. Riapri il documento attivo.")
    if identity and (event := latest_visibility_event(session, identity)) and event.withdrawn:
        raise ValueError("Il documento è ritirato. Ripristinalo prima di aggiornarlo.")
    before = snapshot(session.get(Document, identity)) if identity else None
    if identity and before is None:
        raise ValueError("L’ID indicato per l’aggiornamento non esiste nel catalogo.")
    operation = "modifica" if identity else "inserisci"
    normalized = check.validate(
        row | {"id": identity or "", "identificativo": ""}, before=before, operation=operation,
    )
    if result.errors:
        message = "; ".join(issue.message for issue in result.errors)
        if any(issue.code == "ambiguous_territory" for issue in result.errors):
            raise AmbiguousAreaError(message)
        raise ValueError(message)
    state = compose_state(normalized, before, operation=operation)
    return write_document_snapshot(session, identity, state)


def write_document_snapshot(session: Session, identity: str | None, state) -> Document:
    if identity is None:
        document = Document(id=allocate_document_id(session), title=state["titolo"])
        session.add(document)
    else:
        document = session.get(Document, identity)
        if document is None:
            raise ValueError("L’ID del documento non è più presente nel catalogo.")

    for field, attr in SCALARS.items():
        value = state[field] or None
        setattr(document, attr, int(value) if value and field == "anno" else value)

    _write_areas(session, document, state["territori"])
    _write_matrices(session, document, state["matrici"])
    _write_references(document, state["riferimenti"])
    return document


def require_document_revision(session, identity, expected):
    if redirected_document_id(session, identity):
        raise ValueError("L’ID è stato accorpato. Rigenera l’anteprima dal documento attivo.")
    if (event := latest_visibility_event(session, identity)) and event.withdrawn:
        raise ValueError("Il documento è ritirato. Ripristinalo e rigenera l’anteprima.")
    actual = snapshot(session.get(Document, identity))
    if (digest(actual) if actual is not None else None) != expected:
        raise ValueError("Il documento è cambiato. Rigenera l’anteprima.")


def add_document_origin(session, checksum, row, identity, reviewer, *, record_changes=False):
    normalized = row.normalized() | {"id": identity}
    if reviewer:
        normalized["curatore_importazione"] = reviewer
    if record_changes:
        normalized["modifiche"] = difference(row.before, normalized["scheda"])
    session.add(DocumentOrigin(
        batch_sha256=checksum, sheet=row.sheet or "CSV", line=row.line,
        document_id=identity, original_id=row.original_id,
        raw_json=json.dumps(row.raw, ensure_ascii=False),
        normalized_json=json.dumps(normalized, ensure_ascii=False),
    ))


def _write_areas(session, document, desired):
    index = territory_index(session)
    existing = {(item.area.area_type, item.area.code): item for item in document.area_associations}
    for raw in desired:
        item = dict(raw)
        key = item.pop("type"), item.pop("code")
        association = existing.pop(key, None)
        if association is None:
            area = index.by_code.get(key)
            if not area:
                raise ValueError(f"Territorio non più disponibile: {key}")
            document.area_associations.append(DocumentArea(area=area, **item))
        else:
            for field, value in item.items():
                setattr(association, field, value)
    for association in existing.values():
        document.area_associations.remove(association)


def _write_matrices(session, document, desired):
    existing = {item.matrix.slug: item for item in document.matrix_associations}
    for name, desired_parameters in desired.items():
        association = existing.pop(slugify(name), None)
        if association is None:
            matrix = get_or_create_matrix(session, name)
            with session.no_autoflush:
                association = DocumentMatrix(matrix=matrix)
                document.matrix_associations.append(association)
        pairs = {pair.parameter.code: pair for pair in association.parameters}
        for code in desired_parameters:
            if pairs.pop(code, None) is None:
                parameter = get_or_create_parameter(session, code)
                with session.no_autoflush:
                    association.parameters.append(DocumentParameter(parameter=parameter))
        for pair in pairs.values():
            association.parameters.remove(pair)
    for association in existing.values():
        document.matrix_associations.remove(association)


def _write_references(document, desired):
    def key(kind, label, target):
        return kind, label, target
    existing = {key(ref.link_type, ref.label, ref.target): ref for ref in document.links}
    for raw in desired:
        identity = key(raw["link_type"], raw["label"], raw["target"])
        if existing.pop(identity, None) is None:
            document.links.append(DocumentLink(**raw))
    for ref in existing.values():
        document.links.remove(ref)


def _import_result(result, database_url, report_path, report_csv_path, approved_plan=None):
    """Keep report-file I/O at the command-line boundary."""
    write_report(result, report_path, report_csv_path)
    try:
        count = commit_import(result, database_url, approved_plan=approved_plan)
    except (CSVImportError, CSVValidationError):
        write_report(result, report_path, report_csv_path)
        raise
    try:
        write_report(result, report_path, report_csv_path)
    except OSError as exc:
        raise CSVImportError(
            result,
            f"Importazione completata ({len(result.rows)} documenti), ma rapporto "
            f"finale non aggiornato: {exc}",
        ) from exc
    return count


def commit_import(result, database_url, *, approved_plan=None, engine=None, on_commit=None, authorize=None):
    """Commit the validated snapshot for both the CLI and the curator interface."""
    if not result.ok:
        raise CSVValidationError(result)
    plans = {(plan["sheet"], plan["line"]): plan for plan in result.plans}
    changed = {key for key, plan in plans.items() if plan["modifiche"]}
    changes = [row for row in result.rows if row.key in changed]
    origins = [row for row in result.rows if row.key in changed or row.duplicate_decision]
    if (result.repeated or not origins) and on_commit is None and authorize is None:
        result.skipped = len(result.rows)
        result.import_status = "committed"
        return 0
    if approved_plan is not None and approved_plan != result.approval_hash:
        raise CSVImportError(result, "Il piano non coincide con i dati correnti: rigenerare l'anteprima.")
    if approved_plan is None and any(row.duplicate_decision or row.file_duplicate_decision for row in origins):
        result.import_status = "awaiting_confirmation"
        raise CSVImportError(result, "Decisione sui duplicati da confermare con --apply-plan.")
    if result.assistance and result.assistance.requires_confirmation and approved_plan is None:
        result.import_status = "awaiting_confirmation"
        raise CSVImportError(result, "Correzioni da confermare: verifica il rapporto e passalo con --apply-plan.")
    if any(row.before is not None for row in changes) and approved_plan is None:
        raise CSVImportError(result, "Aggiornamento da confermare: verifica il rapporto JSON e passalo con --apply-plan.")
    if reference_fingerprint() != result.reference_fingerprint:
        result.issues.append(
            ValidationIssue(
                "error",
                "reference_changed",
                0,
                "reference",
                "Anagrafica cambiata durante la validazione: ripetere l'operazione",
            )
        )
        raise CSVValidationError(result)
    db_engine = engine
    current = None
    saved_ids = {}
    repeated = False
    try:
        if db_engine is None:
            db_engine = build_engine(database_url)
            init_db(db_engine)
        session_factory = sessionmaker(bind=db_engine, autoflush=False)
        with session_factory.begin() as session:
            lock_catalogue_write(session)
            if authorize is not None:
                authorize(session)
            batch = session.get(ImportBatch, result.sha256)
            if batch:
                repeated = True
                saved_ids = batch_document_ids(result.rows, session, result.sha256)
                result.skipped = len(result.rows)
            elif origins:
                vocabulary = vocabulary_for_session(session)
                if (vocabulary.keys != result.vocabulary.keys
                        or vocabulary.terms != result.vocabulary.terms):
                    raise ValueError("Il vocabolario è cambiato: rigenerare l’anteprima")
                if (result.duplicate_checks
                        and (result.catalogue_generation is None
                             or validation_generation(session) != result.catalogue_generation)
                        and not duplicate_review_current(session, result)):
                    raise ValueError("Il catalogo è cambiato durante il controllo duplicati: rigenerare l’anteprima")
                for current in origins:
                    if identity := current.data["id"]:
                        require_document_revision(session, identity, plans[current.key]["revisione_attesa"])
                session.add(ImportBatch(
                    sha256=result.sha256, filename=result.source_name or Path(result.source).name,
                    source_format=result.source_format, row_count=len(result.rows),
                ))
                session.flush()
                result.skipped = len(result.rows) - len(origins)
                for current in changes:
                    document = write_document_snapshot(
                        session, current.data["id"] or None, json.loads(current.data["_state"]),
                    )
                    saved_ids[current.key] = document.id
                    result.updated += int(current.before is not None)
                    result.inserted += int(current.before is None)
                    session.flush()
                for current in origins:
                    result.reconciled += int(current.operation == "integra_duplicato")
                    add_document_origin(
                        session, result.sha256, current,
                        saved_ids.get(current.key, current.data["id"]), result.reviewer,
                        record_changes=result.source_format == "web",
                    )
            else:
                result.skipped = len(result.rows)
            if not repeated:
                for row in result.rows:
                    if plans[row.key]["operazione"] == "invariato":
                        require_document_revision(session, row.data["id"], plans[row.key]["revisione_attesa"])
            if on_commit is not None:
                # The report and editorial transition use the same committed document IDs.
                for row in result.rows:
                    if identity := saved_ids.get(row.key):
                        row.data["id"] = identity
                        plans[row.key]["id_catalogo"] = identity
                result.import_status = "committed"
                on_commit(session, repeated)
    except Exception as exc:
        result.import_status = "failed"
        result.inserted = result.updated = result.reconciled = result.skipped = 0
        original = getattr(exc, "orig", exc)
        message = f"Importazione annullata: {type(exc).__name__}: {original}"
        result.issues.append(
            ValidationIssue(
                "error",
                "database_import_error",
                current.line if current else 0,
                "database",
                message,
                document_id=(current.data["id"] or None) if current else None,
                stage="import",
                sheet=current.sheet if current else "",
            )
        )
        raise CSVImportError(result, message) from exc
    finally:
        if db_engine is not None and engine is None:
            db_engine.dispose()
    for row in result.rows:
        if identity := saved_ids.get(row.key):
            row.data["id"] = identity
            plans[row.key]["id_catalogo"] = identity
    if repeated:
        result.repeated = True
        finalize_plans(result)
    result.import_status = "committed"
    return result.inserted + result.updated


def _read_approval(path):
    if path is None:
        return None
    report = json.loads(Path(path).read_text(encoding="utf-8"))
    if (not isinstance(report, dict) or not isinstance(report.get("validation"), dict)
            or not report["validation"].get("passed") or not report.get("impronta_piano")):
        raise ValueError("Il rapporto da confermare non contiene un piano valido")
    return report["impronta_piano"]


def import_file(
    csv_path: str | Path,
    database_url: str | None = None,
    *,
    delimiter: str = ",",
    report_path: str | Path | None = None,
    report_csv_path: str | Path | None = None,
    plan_path: str | Path | None = None,
    legacy_upsert: bool = False,
    assisted: bool = False,
    decisions_path: str | Path | None = None,
    update_existing: bool = False,
) -> int:
    url = database_url or settings.database_url
    report, report_csv = report_paths(csv_path, report_path, report_csv_path, url)
    decisions = _read_decisions(decisions_path, report, report_csv)
    approved = _read_approval(plan_path)
    result = validate_source(
        csv_path, delimiter=delimiter, database_url=url, legacy_upsert=legacy_upsert,
        assisted=assisted, decisions=decisions, update_existing=update_existing,
    )
    return _import_result(result, url, report, report_csv, approved)


# Kept for integrations using the original V2 import entry point.
import_csv = import_file


def _read_decisions(path, report, report_csv):
    if path is None:
        return None
    if Path(path).resolve() in {report, report_csv}:
        raise ValueError("Scrivere il rapporto in un file distinto da quello delle decisioni")
    return ReviewDecisions.read(path)


def _print_result(result, report_path, report_csv_path):
    def brief(value):
        clean = "".join(c if c.isprintable() else " " for c in str(value))
        return clean if len(clean) <= 100 else clean[:97] + "…"

    print(
        f"Righe: {len(result.rows)}; errori: {len(result.errors)}; "
        f"avvisi: {len(result.warnings)}"
    )
    for issue in result.errors[:20]:
        position = (f"{issue.sheet + ', ' if issue.sheet else ''}riga {issue.line}"
                    if issue.line else "file/configurazione")
        candidates = ", ".join(f"{item['code']} ({item['label']})" for item in issue.candidates)
        detail = (f" · {brief(issue.matrix)}: {brief(issue.value)}" if issue.matrix else
                  f" · {brief(issue.value)}" if issue.value is not None else "")
        hint = f" · possibili corrispondenze: {candidates}" if candidates else ""
        print(f"- {position}, {issue.column}: {issue.message}{detail}{hint}")
    if len(result.errors) > 20:
        print("Gli ulteriori errori sono riportati nel rapporto completo.")
    if result.duplicate_cases:
        print(f"Casi di possibili doppioni: {len(result.duplicate_cases)}. "
              "Il rapporto JSON mostra candidati, integrazioni e conflitti.")
    if result.file_duplicate_cases:
        print(f"Gruppi di possibili doppioni nel file: {len(result.file_duplicate_cases)}. "
              "Il rapporto JSON indica le righe e le opzioni di importazione.")
    if result.assistance:
        entries = result.assistance.entries
        print(f"Assistenza: {len(result.assistance.applied)} correzioni nella vista validata, "
              f"{sum(e['stato'] == 'da_confermare' for e in entries)} proposte da confermare.")
        for entry in entries[:20]:
            summary = "; ".join(
                f"{m['campo']}: «{brief(m['prima'])}» → «{brief(m['dopo'])}»" for m in entry["modifiche"]
            )
            print(f"- {entry['id']} · {entry['foglio']}, riga {entry['riga']} · "
                  f"{entry['stato']}: {summary}")
    print(f"Rapporto JSON: {report_path}")
    if report_csv_path:
        print(f"Rapporto CSV: {report_csv_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Valida e importa il catalogo da CSV o Excel")
    parser.add_argument("files", type=Path, nargs="+")
    parser.add_argument("--database-url")
    parser.add_argument("--validate-only", action="store_true",
                        help="Genera un rapporto per file senza modificare il catalogo")
    parser.add_argument("--delimiter", choices=[",", ";", "tab"], default=",",
                        help="Separatore dei soli file CSV")
    parser.add_argument("--report", type=Path, help="Rapporto JSON per un singolo file")
    parser.add_argument("--report-csv", type=Path, help="Rapporto CSV aggiuntivo per un singolo file")
    parser.add_argument("--apply-plan", type=Path, help="Conferma un piano JSON già verificato")
    parser.add_argument("--update-existing", action="store_true",
                        help="Aggiorna documenti già in catalogo a partire da un file Excel di aggiornamento")
    parser.add_argument("--assist", action="store_true",
                        help="Correggi i casi certi e proponi gli altri nel rapporto")
    parser.add_argument("--decisions", type=Path,
                        help="Applica alla validazione le scelte di revisione di un singolo file")
    parser.add_argument("--legacy-upsert", action="store_true",
                        help="Consenti sostituzioni per codice AF nella colonna id dei CSV storici")
    args = parser.parse_args()
    if len(args.files) > 1 and not args.validate_only:
        parser.error("Importare un solo file per volta. Per controllarne più di uno usare --validate-only.")
    if len(args.files) > 1 and (args.report or args.report_csv or args.apply_plan or args.decisions):
        parser.error("Rapporti con percorso esplicito, piani e decisioni richiedono un solo file")
    if args.validate_only and args.apply_plan:
        parser.error("--validate-only e --apply-plan sono operazioni distinte")
    try:
        approved = _read_approval(args.apply_plan)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    url = args.database_url or settings.database_url
    status = 0
    for path in args.files:
        print(f"File: {path}")
        try:
            report, report_csv = report_paths(path, args.report, args.report_csv, url)
            decisions = _read_decisions(args.decisions, report, report_csv)
        except (ValueError, OSError) as exc:
            print(exc)
            status = max(status, 2)
            continue
        result = validate_source(
            path, delimiter="\t" if args.delimiter == "tab" else args.delimiter,
            database_url=url, legacy_upsert=args.legacy_upsert, assisted=args.assist, decisions=decisions,
            update_existing=args.update_existing,
        )
        if args.validate_only:
            write_report(result, report, report_csv)
            _print_result(result, report, report_csv)
            print("Sola validazione: database non modificato")
            if not result.ok:
                status = max(status, 2)
            continue
        try:
            _import_result(result, url, report, report_csv, approved)
        except CSVValidationError as exc:
            print(exc)
            status = max(status, 2)
        except CSVImportError as exc:
            print(exc)
            status = max(status, 1)
        else:
            print(f"Nuove: {result.inserted}; aggiornate: {result.updated}; "
                  f"riconciliate: {result.reconciled}; già importate: {result.skipped}")
        _print_result(result, report, report_csv)
    if status:
        raise SystemExit(status)


if __name__ == "__main__":
    main()
