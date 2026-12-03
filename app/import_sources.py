"""Read immutable CSV and Excel snapshots without changing the source files."""
from __future__ import annotations

import csv
import io
import warnings
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import date
from functools import lru_cache

from openpyxl.utils.cell import range_boundaries

from .template_contract import CONTRIBUTION_TABLE


@dataclass(frozen=True)
class ExcelCellIssue:
    column: int
    coordinate: str
    code: str
    value: str

    @property
    def message(self):
        if self.code == "excel_cell_error":
            return f"La cella {self.coordinate} contiene l’errore Excel {self.value}."
        return f"La formula nella cella {self.coordinate} non ha un risultato salvato."


@dataclass(frozen=True)
class InputRecord:
    line: int
    line_end: int
    cells: tuple[str, ...]
    sheet: str = ""
    hyperlinks: tuple[tuple[int, str], ...] = ()
    years: tuple[tuple[int, str], ...] = ()
    cell_issues: tuple[ExcelCellIssue, ...] = ()

    @property
    def has_data(self):
        return any(value.strip() for value in self.cells) or bool(self.hyperlinks or self.cell_issues)


class SourceError(ValueError):
    def __init__(self, code, message, line=0, line_end=None, suggestion=None, *, sheet=""):
        self.code, self.line, self.line_end, self.suggestion = code, line, line_end, suggestion
        self.sheet = sheet
        super().__init__(message)


def csv_records(raw, delimiter):
    if delimiter not in {",", ";", "\t"}:
        raise ValueError("Separatore supportato: virgola, punto e virgola o tab")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SourceError("invalid_encoding", "Il file non è UTF-8",
                          raw[:exc.start].count(b"\n") + 1,
                          suggestion="Esportare il CSV in UTF-8, anche con BOM") from exc
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    end = 0
    try:
        for cells in reader:
            line, end = end + 1, reader.line_num
            yield InputRecord(line, end, tuple(cells))
    except csv.Error as exc:
        raise SourceError("malformed_csv", f"Struttura CSV non leggibile: {exc}",
                          end + 1, max(end + 1, reader.line_num),
                          "Controllare le virgolette e il separatore") from exc


@contextmanager
def open_workbook(raw):
    # Normal mode is needed to read the actual targets of Excel hyperlinks.
    from openpyxl import load_workbook

    with ExitStack() as stack:
        try:
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", message="Data Validation extension is not supported")
                values = load_workbook(io.BytesIO(raw), data_only=True, keep_links=False)
                stack.callback(values.close)
                # A read-only second view distinguishes missing formula results from empty input.
                formulas = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
                stack.callback(formulas.close)
        except Exception as exc:
            raise SourceError(
                "malformed_xlsx", "La cartella Excel non è leggibile.",
                suggestion="Apri il file in Excel o LibreOffice e salvalo di nuovo come .xlsx.",
            ) from exc
        yield values, formulas


def xlsx_records(workbook, formulas, *, limits=None):
    sheet_name = "Documenti"
    sheet = next(
        (sheet for sheet in workbook.worksheets if sheet.title.casefold() == sheet_name.casefold()),
        None,
    )
    if sheet is None:
        raise SourceError(
            "missing_sheet", f"Il file Excel deve contenere il foglio {sheet_name}",
            suggestion=f"Copia i dati nel foglio {sheet_name} del template.", sheet=sheet_name,
        )
    header_line = 1
    if (table := sheet.tables.get(CONTRIBUTION_TABLE)) is not None:
        first_column, header_line, _, last_line = range_boundaries(table.ref)
        if first_column != 1 or table.headerRowCount != 1 or not 1 <= header_line < last_line:
            raise SourceError(
                "invalid_contribution_table", "La tabella dei documenti del template non è leggibile.",
                suggestion="Scarica il template e copia i dati nella tabella sotto gli esempi.",
                sheet=sheet.title,
            )
    if limits is not None and (
        sheet.max_row - header_line + 1 > limits[0] or sheet.max_column > limits[1]
    ):
        raise SourceError(
            "xlsx_sheet_too_large", f"Il foglio {sheet_name} supera i limiti del caricamento web.",
            suggestion="Riduci le righe o le colonne prima di ricaricare il file.",
            sheet=sheet.title,
        )
    bounds = dict(min_row=header_line, max_row=sheet.max_row, max_col=sheet.max_column)
    formula_rows = formulas[sheet.title].iter_rows(**bounds)
    for line, row in enumerate(sheet.iter_rows(**bounds), header_line):
        # The streaming view may omit trailing rows on an empty or formatted sheet.
        sources = next(formula_rows, ())
        cells, hyperlinks, years, issues = [], [], [], []
        for column, cell in enumerate(row):
            value = cell.value
            if cell.data_type == "e":
                issues.append(ExcelCellIssue(column, cell.coordinate, "excel_cell_error", str(value)))
            elif value is None and column < len(sources) and sources[column].data_type == "f":
                formula = sources[column].value
                issues.append(ExcelCellIssue(column, cell.coordinate, "formula_no_result",
                                             formula if isinstance(formula, str) else "Formula Excel"))
            if isinstance(value, date):
                years.append((column, str(value.year)))
                value = value.isoformat()
            elif isinstance(value, float) and value.is_integer():
                value = int(value)
            cells.append("" if value is None else str(value))
            if cell.hyperlink and cell.hyperlink.target:
                hyperlinks.append((column, cell.hyperlink.target))
        yield InputRecord(line, line, tuple(cells), sheet.title, tuple(hyperlinks), tuple(years), tuple(issues))


@lru_cache(maxsize=2)
def uploaded_excel_records(raw, limits):
    """Retain only immutable source cells for the two most recent web workbooks."""
    with open_workbook(raw) as (values, formulas):
        return tuple(xlsx_records(values, formulas, limits=limits)), tuple(values.sheetnames)
