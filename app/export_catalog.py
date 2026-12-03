"""Export search results or catalogue entries for spreadsheet corrections."""
from __future__ import annotations

import argparse
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet._write_only import WriteOnlyWorksheet

from .config import settings
from .coverage import result_scopes
from .database import read_only_catalogue
from .import_plan import CataloguePreview, REFERENCE_FIELDS, SCALARS, area_inputs, digest
from .references import encode_reference_list
from .repository import document_export_batches
from .template_contract import CONTRIBUTION_MATRIX_COUNT, MAX_MATRIX_COUNT, export_fields
from .territory import territory_index


def _cell_value(cell, value, *, clean=False):
    if clean and isinstance(value, str):
        value = ILLEGAL_CHARACTERS_RE.sub("", value)
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"  # Preserve IDs and prevent formulas in exported metadata.


def _write_row(sheet, position, values):
    for column, value in enumerate(values, 1):
        _cell_value(sheet.cell(position, column), value)


def _result_values(document, areas):
    primary = next((link for link in document.links if link.href), None)
    matrices = []
    for item in document.matrix_associations:
        codes = ", ".join(sorted(pair.parameter.code for pair in item.parameters))
        matrices.append(f"{item.matrix.name} ({codes})" if codes else item.matrix.name)
    scopes = (
        f"{scope['label']} · {scope['name']}"
        + (" (da verificare)" if scope["needs_review"] else "")
        + (" (da ambito più ampio)" if scope["inherited"] else "")
        for scope in areas
    )
    references = "\n".join(
        f"{link.label} · {link.target}" for link in document.links if link is not primary
    )
    return (
        document.id, document.title, document.subtitle, document.authors,
        document.publication_year, document.document_kind_label, document.fund_type_label,
        "\n".join(sorted(matrices)), "\n".join(scopes), primary.href if primary else None, references,
    )


class ResultsWorksheet(WriteOnlyWorksheet):
    # Preserve worksheet dimensions for readers that open Excel files lazily.
    def calculate_dimension(self):
        return self.auto_filter.ref


def export_search_results(session, filters):
    headings = ("ID", "Titolo", "Sottotitolo", "Autore o ente", "Anno",
                "Tipologia", "Tipo di fondo", "Matrici e parametri", "Territori",
                "Link alla fonte", "Altri riferimenti")
    widths = (30, 58, 38, 32, 10, 29, 22, 40, 54, 46, 38)
    total, batches = document_export_batches(session, filters)
    workbook = Workbook(write_only=True)
    sheet = ResultsWorksheet(workbook, "Risultati")
    workbook._add_sheet(sheet)
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(headings))}{total + 1}"
    sheet.freeze_panes = "C2"
    heading_font = Font(bold=True, color="FFFFFF")
    heading_fill = PatternFill("solid", fgColor="294D45")
    header = []
    for column, (label, width) in enumerate(zip(headings, widths), 1):
        sheet.column_dimensions[get_column_letter(column)].width = width
        cell = WriteOnlyCell(sheet, label)
        cell.font = heading_font
        cell.fill = heading_fill
        header.append(cell)
    sheet.append(header)
    body_alignment = Alignment(vertical="top", wrap_text=True)
    source_font = Font(color="176D60", underline="single")
    try:
        for documents in batches:
            scopes = result_scopes(session, documents, filters)
            for document in documents:
                values = _result_values(document, scopes[document.id])
                cells = []
                for value in values:
                    cell = WriteOnlyCell(sheet)
                    _cell_value(cell, value, clean=True)
                    cell.alignment = body_alignment
                    cells.append(cell)
                if url := values[9]:
                    cells[9].hyperlink = url
                    cells[9].font = source_font
                sheet.append(cells)
        with BytesIO() as buffer:
            workbook.save(buffer)
            return buffer.getvalue()
    finally:
        # Discard the writer's temporary XML on an interrupted export.
        writer = sheet._writer
        if writer is not None and Path(writer.out).is_file():
            try:
                if not sheet.closed:
                    sheet.close()
            finally:
                writer.cleanup()
        workbook.close()


def export_catalog(destination, database_url, ids=()):
    destination = Path(destination)
    if destination.suffix.lower() != ".xlsx":
        raise ValueError("Indicare un percorso .xlsx")
    if destination.exists():
        raise ValueError("Il file di esportazione esiste già")
    workbook = Workbook()
    document_sheet = workbook.active
    document_sheet.title = "Documenti"
    document_sheet.freeze_panes = "A2"
    try:
        with read_only_catalogue(database_url) as session:
            if session is None:
                raise ValueError("Avvia l’Atlante per creare il catalogo prima di esportare.")
            preview = CataloguePreview(session, None)
            index = territory_index(session)
            identities = sorted(set(ids) if ids else preview.identities)
            missing = set(identities) - preview.identities
            if missing:
                raise ValueError(f"ID assenti: {', '.join(sorted(missing))}")
            states = [(identity, preview.before(identity)) for identity in identities]
            matrix_count = max((len(state["matrici"]) for _, state in states), default=0)
            if matrix_count > MAX_MATRIX_COUNT:
                raise ValueError(f"Il tracciato Documenti ammette fino a {MAX_MATRIX_COUNT} matrici per documento")
            fields = export_fields(max(CONTRIBUTION_MATRIX_COUNT, matrix_count))
            _write_row(document_sheet, 1, fields)
            for position, (identity, state) in enumerate(states, 2):
                row = {key: state[key] for key in SCALARS}
                row.update(area_inputs(state, index))
                row.update(id_catalogo=identity, operazione="modifica", revisione=digest(state))
                for i, (matrix, codes) in enumerate(sorted(state["matrici"].items()), 1):
                    row[f"matrice_{i}"] = matrix
                    row[f"parametri_matrice_{i}"] = " | ".join(codes)
                for column, kind in REFERENCE_FIELDS.items():
                    row[column] = encode_reference_list(
                        [ref for ref in state["riferimenti"] if ref["link_type"] == kind]
                    )
                    if len(row[column]) > 32_767:
                        raise ValueError(f"La cella {column} del documento {identity} supera il limite di Excel.")
                _write_row(document_sheet, position, (row.get(key, "") for key in fields))
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("xb") as handle:
            workbook.save(handle)
        return len(identities)
    finally:
        workbook.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--database-url", default=settings.database_url)
    parser.add_argument("--id", action="append", default=[], help="Seleziona uno o più documenti")
    args = parser.parse_args()
    try:
        count = export_catalog(args.output, args.database_url, args.id)
    except (ValueError, OSError) as exc:
        parser.exit(2, f"{exc}\n")
    print(f"Documenti esportati: {count}")


if __name__ == "__main__":
    main()
