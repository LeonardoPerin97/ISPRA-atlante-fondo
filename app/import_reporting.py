"""Import diagnostics, reviewed rows and JSON/CSV reports."""
from __future__ import annotations

import csv
import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from sqlalchemy.engine import make_url

from .import_assistance import ImportAssistance
from .import_duplicates import SKIP_FILE_DUPLICATE
from .import_plan import digest
from .parameter_catalog import BASE_VOCABULARY
from .territory_reference import REFERENCE_VERSION


@dataclass(frozen=True)
class ValidationIssue:
    severity: str
    code: str
    line: int
    column: str
    message: str
    value: str | None = None
    suggestion: str | None = None
    document_id: str | None = None
    line_end: int | None = None
    stage: str = "validation"
    sheet: str = ""
    matrix: str | None = None
    candidates: list[dict] = field(default_factory=list)
    area_item: tuple[int, int] | None = None
    parameter_item: tuple[int, int] | None = None
    replacement_values: tuple[str, ...] = ()


@dataclass(frozen=True)
class ValidatedRow:
    line: int
    line_end: int
    data: dict[str, str]
    sheet: str = ""
    original_id: str | None = None
    raw: dict[str, str] = field(default_factory=dict)
    operation: str = "inserisci"
    before: dict | None = None
    corrections: list[dict] = field(default_factory=list)
    duplicate_decision: dict | None = None
    file_duplicate_decision: dict | None = None
    review_lists: dict = field(default_factory=dict)

    @property
    def key(self):
        return self.sheet, self.line

    def normalized(self):
        values = {name: value for name, value in self.data.items() if value and not name.startswith("_")}
        values["riferimenti"] = json.loads(self.data.get("_references", "[]"))
        if "_state" in self.data:
            values["scheda"] = json.loads(self.data["_state"])
        if self.corrections:
            values["correzioni_importazione"] = self.corrections
        if self.duplicate_decision:
            values["decisione_duplicato"] = self.duplicate_decision
        if self.file_duplicate_decision:
            values["decisione_duplicato_file"] = self.file_duplicate_decision
        return values


@dataclass
class ValidationResult:
    source: str
    sha256: str | None = None
    delimiter: str = ","
    reference_fingerprint: str | None = None
    database_inspected: bool = False
    parse_complete: bool = True
    blank_records: int = 0
    rows: list[ValidatedRow] = field(default_factory=list)
    issues: list[ValidationIssue] = field(default_factory=list)
    import_status: str = "not_attempted"
    inserted: int = 0
    updated: int = 0
    skipped: int = 0
    reconciled: int = 0
    vocabulary: object = field(default_factory=lambda: BASE_VOCABULARY)
    plans: list[dict] = field(default_factory=list)
    repeated: bool = False
    assistance: ImportAssistance | None = None
    duplicate_cases: list[dict] = field(default_factory=list)
    file_duplicate_cases: list[dict] = field(default_factory=list)
    duplicate_snapshots: dict[str, dict] = field(default_factory=dict, repr=False)
    duplicate_checks: list[tuple] = field(default_factory=list, repr=False)
    catalogue_generation: int | None = field(default=None, repr=False)
    source_name: str | None = None
    reviewer: str | None = None
    update_existing: bool = False
    source_format: str = "csv"

    @property
    def approval_hash(self):
        # The numbers assigned after confirmation are outside the reviewed plan.
        plans = [
            entry | {"id_catalogo": None} if entry["operazione"] == "inserisci" else entry
            for entry in self.plans
        ]
        plan = {"file": self.sha256, "piano": plans}
        if self.assistance:
            plan.update(riferimento=self.reference_fingerprint, correzioni=self.assistance.applied)
        if self.duplicate_cases:
            plan["catalogo_duplicati"] = [
                case.get("id") or (case["foglio"], case["riga"], case["candidati"])
                for case in self.duplicate_cases
            ]
        return digest(plan)

    @property
    def errors(self):
        return [issue for issue in self.issues if issue.severity == "error"]

    @property
    def warnings(self):
        return [issue for issue in self.issues if issue.severity == "warning"]

    @property
    def ok(self):
        return not self.errors

    @property
    def excluded_duplicates(self):
        return sum(row.operation == SKIP_FILE_DUPLICATE for row in self.rows)

    def payload(self):
        lines = {row.key for row in self.rows}
        by_id = {row.data["id"]: row.key for row in self.rows if row.data["id"]}
        validation_errors = [i for i in self.errors if i.stage == "validation"]
        issue_rows = [
            (i.sheet, i.line) if (i.sheet, i.line) in lines else by_id.get(i.document_id)
            for i in validation_errors
        ]
        bad_lines = {key for key in issue_rows if key in lines}
        global_error = any(key not in lines for key in issue_rows)
        invalid = len(lines) if global_error else len(bad_lines)
        status = (
            "imported"
            if self.import_status == "committed"
            else "import_failed"
            if self.import_status == "failed"
            else "awaiting_confirmation"
            if self.import_status == "awaiting_confirmation"
            else "needs_duplicate_review"
            if validation_errors and all(i.code in {"duplicate_review_required", "file_duplicate_review_required"}
                                         for i in validation_errors)
            else "invalid"
            if validation_errors
            else "valid"
        )
        return {
            "schema_version": 1,
            "status": status,
            "source": {
                "path": self.source if self.source_name is None else None,
                **({"filename": self.source_name} if self.source_name is not None else {}),
                "sha256": self.sha256,
                "format": self.source_format,
                "encoding": "utf-8-sig" if self.source_format == "csv" else None,
                "delimiter": self.delimiter if self.source_format == "csv" else None,
            },
            "reference": {
                "version": REFERENCE_VERSION,
                "fingerprint": self.reference_fingerprint,
                "database_inspected": self.database_inspected,
            },
            "validation": {
                "passed": not validation_errors,
                "parse_complete": self.parse_complete,
                "rows_read": len(self.rows),
                "rows_valid": len(self.rows) - invalid,
                "rows_invalid": invalid,
                "blank_records_ignored": self.blank_records,
                "errors": len(validation_errors),
                "warnings": len(self.warnings),
            },
            "import": {
                "status": self.import_status,
                "inserted": self.inserted,
                "updated": self.updated,
                "committed": self.inserted + self.updated,
                **({"reconciled": self.reconciled} if self.reconciled else {}),
                **({"skipped": self.skipped} if self.skipped else {}),
                **({"excluded_duplicates": self.excluded_duplicates} if self.skipped and self.excluded_duplicates else {}),
            },
            "rows": [
                {"sheet": r.sheet, "line": r.line, "line_end": r.line_end,
                 "id_catalogo": r.data["id"] or None, "id_origine": r.original_id,
                 "titolo": r.data.get("titolo"), "originale": r.raw,
                 "normalizzato": r.normalized()}
                for r in self.rows
            ],
            "issues": [asdict(issue) for issue in self.issues],
            "piano": self.plans,
            "impronta_piano": self.approval_hash,
            **({"assistenza": self.assistance.payload()} if self.assistance else {}),
            **({"duplicati": {
                "casi": self.duplicate_cases,
                "modello_decisioni": {
                    "sha256": self.sha256, "revisore": "", "conferma": [], "manuali": [], "duplicati": [],
                },
            }} if self.duplicate_cases else {}),
            **({"duplicati_nel_file": {
                "casi": self.file_duplicate_cases,
                "modello_decisioni": {"sha256": self.sha256, "duplicati_nel_file": {}},
            }} if self.file_duplicate_cases else {}),
            "parameters_to_review": [
                {"file": self.source_name or self.source, **asdict(issue)}
                for issue in self.issues if issue.code == "unknown_parameter"
            ],
        }


class CSVValidationError(ValueError):
    def __init__(self, result: ValidationResult):
        self.result = result
        super().__init__(
            f"File non valido: {len(result.errors)} errori; nessun documento importato"
        )


class CSVImportError(ValueError):
    def __init__(self, result: ValidationResult, message: str):
        self.result = result
        super().__init__(message)


def _atomic_report(path: Path, writer):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8-sig" if path.suffix.lower() == ".csv" else "utf-8",
            newline="",
            dir=path.parent,
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            writer(handle)
        os.replace(temporary, path)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def report_paths(csv_path, report_path=None, report_csv_path=None, database_url=None):
    source = Path(csv_path).resolve()
    report = (
        Path(report_path).resolve()
        if report_path
        else source.with_name(source.stem + ".validation.json")
    )
    report_csv = Path(report_csv_path).resolve() if report_csv_path else None
    forbidden = {source}
    if database_url:
        url = make_url(database_url)
        if (
            url.get_backend_name() == "sqlite"
            and url.database
            and url.database != ":memory:"
        ):
            forbidden.add(Path(url.database).resolve())
    for target, suffix in ((report, ".json"), (report_csv, ".csv")):
        if target is not None and (
            target in forbidden or target.suffix.lower() != suffix
        ):
            raise ValueError(
                f"Percorso del rapporto non valido: usare un file {suffix} "
                "distinto dal file sorgente e dal database"
            )
    return report, report_csv


def write_report(result, report_path, report_csv_path=None):
    _atomic_report(
        Path(report_path),
        lambda handle: json.dump(
            result.payload(), handle, ensure_ascii=False, indent=2
        ),
    )
    if report_csv_path:

        def write_csv(handle):
            names = [
                "severity",
                "stage",
                "sheet",
                "line",
                "line_end",
                "document_id",
                "column",
                "code",
                "value",
                "message",
                "suggestion",
                "matrix",
                "candidates",
            ]
            if result.assistance:
                names += ["id_correzione", "stato_correzione", "valore_corretto", "revisore"]
            writer = csv.DictWriter(handle, fieldnames=names, delimiter=";")
            writer.writeheader()

            def emit(values):
                # Keep diagnostics as text when opened in spreadsheet software.
                for key, value in values.items():
                    if isinstance(value, str) and value.lstrip().startswith(
                        ("=", "+", "-", "@")
                    ):
                        values[key] = "'" + value
                writer.writerow(values)

            for issue in result.issues:
                values = asdict(issue)
                values.pop("area_item")
                values.pop("parameter_item")
                values.pop("replacement_values")
                values["candidates"] = json.dumps(values["candidates"], ensure_ascii=False)
                emit(values)
            if result.assistance:
                for entry in result.assistance.entries:
                    for change in entry["modifiche"]:
                        emit({
                            "severity": "correzione", "stage": "assistenza",
                            "sheet": entry["foglio"], "line": entry["riga"], "column": change["campo"],
                            "code": entry["regola"], "value": change["originale"],
                            "message": entry["motivo"], "id_correzione": entry["id"],
                            "stato_correzione": entry["stato"], "valore_corretto": change["dopo"],
                            "revisore": entry.get("revisore", ""),
                        })

        _atomic_report(Path(report_csv_path), write_csv)
