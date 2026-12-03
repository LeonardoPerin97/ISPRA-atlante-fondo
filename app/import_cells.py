"""Adapt original CSV and Excel cells to the catalogue's accepted input fields."""
from itertools import tee

from .import_assistance import MANUAL_FIELDS
from .import_plan import AREA_FIELDS, AREA_LEVELS
from .import_reporting import ValidationIssue
from .import_sources import SourceError
from .template_contract import MATRIX_FIELDS, RETIRED_COLUMNS


FIELD_ALIASES = {
    "id": ("id", "identificativo"),
    "riferimento_riga": ("riferimento_riga",),
    "id_catalogo": ("id_catalogo",),
    "operazione": ("operazione",),
    "revisione": ("revisione",),
    "rimuovi_matrici": ("rimuovi_matrici",),
    "tipo_fonte": ("tipo_fonte",),
    "sintesi": ("sintesi",),
    "area_descrizione": ("area_descrizione",),
    "periodo_campionamento": ("periodo_campionamento",),
    "link_pdf": ("link_pdf",),
    "link_pubblicazione": ("link_pubblicazione",),
    "riferimento_archivio": ("riferimento_archivio",),
    "titolo": ("titolo", "title"),
    "sottotitolo": ("sottotitolo", "subtitle"),
    "tipo_fondo": ("tipo_fondo", "fund_type"),
    "tipologia_documento": ("tipologia_documento", "document_kind"),
    "data": ("data", "date"),
    "anno": ("anno", "data_anno", "publication_year"),
    "autore": ("autore", "autori", "authors"),
    "note": ("note", "notes"),
    "link_documento": ("link_documento", "link", "url"),
    "etichette_link": ("etichette_link", "link_label"),
    "area_regione": ("area_regione", "regioni", "regione"),
    "area_provincia": ("area_provincia", "province", "provincia"),
    "area_comune": ("area_comune", "comuni", "municipality"),
    **{
        f"codici_{kind}": (f"codici_{kind}",)
        for kind in ("regione", "provincia", "comune")
    },
    **MATRIX_FIELDS,
}
KNOWN_HEADERS = {alias for aliases in FIELD_ALIASES.values() for alias in aliases}
BASE_FIELD_ALIASES = {field: aliases for field, aliases in FIELD_ALIASES.items() if field not in MATRIX_FIELDS}
EXCEL_BLANK_FIELDS = AREA_FIELDS | {"anno", "data", *(f"codici_{kind}" for kind in AREA_LEVELS)}


def field_input_value(field, raw, *, excel):
    """Interpret a whole-cell placeholder without changing the raw Excel value."""
    value = raw.strip()
    if excel and field in EXCEL_BLANK_FIELDS and value in {"-", "?"}:
        return ""
    return value


def link_cell_input(header, text, hyperlink):
    if not hyperlink:
        return text
    if header in FIELD_ALIASES["link_documento"] and "|" in text and any(
        part.strip().lower().startswith(("http://", "https://")) for part in text.split("|")
    ):
        # A native Excel hyperlink carries one target. Keep the list written in the cell.
        return text
    return hyperlink


def header_names(cells):
    return [cell.strip().lower() for cell in cells]


def detect_excel_update(records):
    """An empty id_catalogo column is compatible with a new contribution."""
    inspection, records = tee(records)
    header = next(
        (row.cells for row in inspection if row.has_data),
        (),
    )
    columns = header_names(header)
    if "id_catalogo" not in columns:
        return False, records
    index = columns.index("id_catalogo")
    return any(len(row.cells) > index and row.cells[index].strip() for row in inspection), records


_EDITOR_FOR_HEADER = {alias: field for field, aliases in FIELD_ALIASES.items() for alias in aliases}
_EDITOR_FOR_HEADER.update(data="anno", date="anno", tipo_fonte="tipologia_documento")
_EDITOR_FOR_HEADER.update({f"codici_{level}": f"area_{level}" for level in AREA_LEVELS})


def report_excel_cells(record, headers, check, decisions):
    manual = decisions.manual.get((record.sheet, record.line), ({}, ""))[0] if decisions else {}
    for issue in record.cell_issues:
        header = headers[issue.column] if issue.column < len(headers) else ""
        if header in RETIRED_COLUMNS:
            continue
        field = _EDITOR_FOR_HEADER.get(header, header)
        if field in manual and manual[field] != issue.value:
            continue
        editable = field in MANUAL_FIELDS
        advice = "Ricalcola e salva il file Excel, poi ricaricalo."
        if editable:
            advice += " Puoi anche correggere il campo in «Modifica i dati»."
        check.issue(field or "file", issue.code, issue.message, issue.value,
                    warning=issue.code == "formula_no_result" and editable and field != "titolo",
                    suggestion=advice)


def read_header(record, issues, *, excel, update_existing):
    line, sheet = record.line, record.sheet
    if record.cell_issues:
        problem = record.cell_issues[0]
        raise SourceError("invalid_excel_header", problem.message, line, sheet=sheet,
                          suggestion="Scrivi il nome della colonna nell’intestazione e ricarica il file.")
    cells = list(record.cells)
    if sheet:
        while cells and not cells[-1].strip():
            cells.pop()
    headers = header_names(cells)
    retired_headers = RETIRED_COLUMNS.intersection(headers)
    for header in dict.fromkeys(headers):
        if not header:
            info = ("empty_header", "header", "Intestazione vuota",
                    "Compila l’intestazione oppure rimuovi la colonna vuota.")
        elif headers.count(header) > 1:
            info = ("duplicate_header", header, "Intestazione ripetuta",
                    "Riunisci i dati sotto un’unica intestazione.")
        elif header in retired_headers:
            issues.append(ValidationIssue(
                "warning", "legacy_column_ignored", line, header,
                "Questa colonna del vecchio tracciato viene ignorata.", sheet=sheet,
                suggestion="Per i nuovi contributi usa il template scaricabile dall’Atlante.",
            ))
            continue
        elif header not in KNOWN_HEADERS:
            info = ("unknown_header", header, "Intestazione non riconosciuta",
                    "Usa il nome della colonna previsto dal template.")
        else:
            continue
        issues.append(ValidationIssue(
            "error", info[0], line, info[1], info[2], header, sheet=sheet,
            suggestion=info[3],
        ))
    required_fields = (
        ("id_catalogo",) if update_existing else
        () if not excel and "id_catalogo" in headers else
        ("titolo",)
    )
    for required in required_fields:
        if not set(FIELD_ALIASES[required]) & set(headers):
            issues.append(ValidationIssue(
                "error", "missing_header", line, required,
                "Intestazione obbligatoria assente", sheet=sheet,
                suggestion=f"Aggiungi la colonna {required} e compila i valori richiesti.",
            ))
    return headers, retired_headers


def read_cells(record, headers, retired_headers):
    """Return original cells and interpreted input, or None for an ignored legacy row."""
    cells = record.cells
    raw_row = {name: value for name, value in zip(headers, cells)
               if name not in retired_headers}
    if (retired_headers and not any(value.strip() for value in raw_row.values())
            and all(i.column < len(headers) and headers[i.column] in retired_headers for i in record.cell_issues)
            and not any(value.strip() for value in cells[len(headers):])
            and all(j < len(headers) and headers[j] in retired_headers for j, _ in record.hyperlinks)):
        return None
    row = dict(raw_row)
    for j, target in record.hyperlinks:
        header = headers[j] if j < len(headers) else ""
        if header in {
            "link_documento", "link", "url", "link_pdf", "link_pubblicazione",
            "riferimento_archivio",
        }:
            raw_row[header + "_hyperlink"] = target
            row[header] = link_cell_input(header, row.get(header, ""), target)
    for j, year in record.years:
        if j < len(headers) and headers[j] in (*FIELD_ALIASES["anno"], *FIELD_ALIASES["data"]):
            row[headers[j]] = year
    return raw_row, row
