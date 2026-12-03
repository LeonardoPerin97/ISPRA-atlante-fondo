"""Present the importer's existing decisions as ordinary browser controls."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass, replace
from difflib import SequenceMatcher

from .contribution_policy import BLOCKS_PUBLICATION, BLOCKS_SUBMISSION, EDITORIAL_REVIEW, review_stage
from .document_catalog import (
    ALIASES, DOCUMENT_KIND_LABELS, FUND_TYPES, LEGACY_KIND_ALIASES,
    DocumentKindError, normalize_document_kind,
)
from .import_assistance import MANUAL_FIELDS, ReviewDecisions
from .import_changes import effective_corrections
from .import_duplicates import KEEP_ALL_FILE_ROWS, REUSE, SEPARATE, SKIP_FILE_DUPLICATE
from .import_plan import AREA_FIELDS, AREA_LEVELS, CLEAR, CLEARABLE_FIELDS, SCALARS, digest
from .import_cells import FIELD_ALIASES, field_input_value, link_cell_input
from .import_reporting import ValidationIssue
from .references import REFERENCE_LABELS
from .template_contract import DOCUMENT_FIELDS, matrix_positions
from .territory import area_input_value
from .territory_reference import name_key
from .vocabularies import MATRIX_ALIASES, MATRIX_NAMES, split_values

FIELD_LABELS = {
    "anno": "Anno di pubblicazione",
    "link_documento": "Link alla fonte", "link_pdf": "Link diretto al PDF",
    "link_pubblicazione": "Pagina di pubblicazione", "riferimento_archivio": "Riferimento d’archivio",
    "etichette_link": "Etichette delle fonti",
    "periodo_campionamento": "Periodo di campionamento", "tipo_fondo": "Tipo di fondo",
    "area_regione": "Regioni", "area_provincia": "Province", "area_comune": "Comuni",
    "area_descrizione": "Descrizione dell’area",
    "sottotitolo": "Sottotitolo", "sintesi": "Sintesi", "note": "Note",
    "territori": "Territori",
    "matrici": "Matrici e parametri", "autore": "Autore o ente",
    "copertura_territoriale": "Copertura territoriale", "riferimenti": "Riferimenti",
    "tipologia_documento": "Tipologia del documento", "titolo": "Titolo",
    "rimuovi_matrici": "Matrici da rimuovere",
}
AREA_EDIT = (*(f"area_{kind}" for kind in AREA_LEVELS), "area_descrizione")
DATE_EDIT = ("anno", "periodo_campionamento")
SOURCE_FIELDS = ("link_pdf", "link_pubblicazione", "riferimento_archivio")
EDIT_HEADER = DOCUMENT_FIELDS[:DOCUMENT_FIELDS.index("matrice_1")]
EDIT_FOOTER = ("rimuovi_matrici", "link_documento", *SOURCE_FIELDS, "etichette_link", "note")
CONTRIBUTION_EDIT_FIELDS = set(DOCUMENT_FIELDS) & MANUAL_FIELDS
LEGACY_EDITOR_ALIASES = {
    "anno": FIELD_ALIASES["data"],
    "tipologia_documento": FIELD_ALIASES["tipo_fonte"],
    **{f"area_{kind}": (f"codici_{kind}",) for kind in AREA_LEVELS},
}
CHOICE_ISSUES = {"duplicate_review_required", "duplicate_field_choices_required",
                 "duplicate_invalid_target", "duplicate_target_repeated"}
STATUS_LABELS = {
    "error": "Da correggere", "review": "Da verificare", "ready": "Pronto", "unchanged": "Invariato",
    "excluded": "Escluso",
}
REVIEW_STAGE_LABELS = {
    BLOCKS_PUBLICATION: "Da correggere",
    BLOCKS_SUBMISSION: "Da correggere prima dell’invio",
    EDITORIAL_REVIEW: "Da decidere in redazione",
}


REVIEW_FIELD_GROUPS = (
    ("bibliography", "Bibliografia"), ("territory", "Territorio"),
    ("matrices", "Matrici e parametri"), ("sources", "Fonti"),
)


def in_review_field_group(field, group):
    field = field.rsplit(":", 1)[-1]
    if field in AREA_EDIT or field in {"territori", "copertura_territoriale", "periodo_campionamento"}:
        return group == "territory"
    if field.startswith(("matrice_", "parametri_matrice_")) or field in {"matrici", "rimuovi_matrici", "tipo_fondo"}:
        return group == "matrices"
    if field in (*SOURCE_FIELDS, "link_documento", "etichette_link", "riferimenti"):
        return group == "sources"
    return group == "bibliography"


def field_label(name):
    if name.startswith("parametri_matrice_"):
        return "Parametri della matrice " + name.rsplit("_", 1)[-1]
    return FIELD_LABELS.get(name, name.replace("_", " ").capitalize())


def display_value(value):
    if value is None or value == "" or value == [] or value == {}:
        return "—"
    if isinstance(value, bool):
        return "sì" if value else "no"
    if isinstance(value, dict):
        if {"type", "source_label", "needs_review"} <= value.keys():
            suffix = " (da verificare)" if value["needs_review"] else ""
            return f"{value['type'].capitalize()} · {value['source_label']}{suffix}"
        return "\n".join(f"{field_label(k)}: {display_value(v)}" for k, v in value.items()) or "—"
    if isinstance(value, list):
        return "\n".join(display_value(item) for item in value)
    return str(value)


def display_document_value(value, field):
    if field == "tipologia_documento":
        try:
            kind = normalize_document_kind(value)
        except DocumentKindError:
            return display_value(value)
        return display_value(DOCUMENT_KIND_LABELS.get(kind))
    if field == "riferimenti" and value:
        return "\n".join(
            f"{ref['label']} · {REFERENCE_LABELS.get(ref['link_type'], ref['link_type'])}\n{ref['target']}"
            for ref in value
        )
    return display_value(value)


def correction_original(change, raw=None):
    """Use the source cell, including the legacy columns accepted by the editor."""
    field = change["campo"]
    if raw:
        for alias in (*FIELD_ALIASES.get(field, ()), *LEGACY_EDITOR_ALIASES.get(field, ())):
            value = raw.get(alias, "")
            if value.strip():
                return value
    return change.get("originale", change.get("prima", ""))


def correction_diff(change, raw=None):
    """Mark changed entries or words, preserving the original spelling and separators."""
    is_list = change["campo"] in AREA_FIELDS or change["campo"].startswith("parametri_matrice_")
    pattern = r"[^;,|]+|[;,|]+" if is_list else r"\w+|[^\w\s]+|\s+"
    sides = []
    before = correction_original(change, raw)
    after = "" if change["dopo"] == CLEAR else change["dopo"]
    for value in (before, after):
        pieces = re.findall(pattern, value)
        indexes = [i for i, part in enumerate(pieces)
                   if part.strip() and not (is_list and part[0] in ",;|")]
        sides.append((pieces, indexes))
    keys = [[parts[i].strip() for i in indexes] for parts, indexes in sides]
    same = [set(), set()]
    for left, right, length in SequenceMatcher(None, *keys, autojunk=max(map(len, keys)) > 1000).get_matching_blocks():
        for side, start in enumerate((left, right)):
            same[side].update(sides[side][1][start:start + length])
    if keys[0] == keys[1] and before != after:
        # A separator or whitespace can itself be the only correction.
        raw = ["".join(parts) for parts, _ in sides]
        marked = [[], []]
        for tag, i, j, k, l in SequenceMatcher(None, *raw, autojunk=max(map(len, raw)) > 1000).get_opcodes():
            for result, fragment in zip(marked, (raw[0][i:j], raw[1][k:l])):
                if fragment:
                    result.append((fragment, tag != "equal"))
        return marked
    marked = []
    for n, (parts, indexes) in enumerate(sides):
        changed = set(indexes) - same[n]
        marked.append([(part, i in changed) for i, part in enumerate(parts)])
    return marked


def _data_to_save(row, cases, snapshots):
    """Show the saved snapshot beside the plan, or beside the incoming row while a choice is pending."""
    incoming = json.loads(row.data.get("_state", "{}"))
    pending = [
        candidate for case in cases if case["stato"] == "da_decidere"
        for candidate in case["candidati"]
    ]
    comparisons = []
    for candidate in pending:
        identity = candidate["id_catalogo"]
        comparisons.append((identity, snapshots[identity], "Nel file Excel", candidate["titolo"]))
    if not comparisons:
        comparisons = [(row.data["id"], row.before, "Da salvare", None)]
    return [
        {
            "id": identity, "title": title, "has_catalogue": before is not None,
            "after_label": label, "same_values": before is not None and before == incoming,
            "fields": [(key, (before or {}).get(key), incoming.get(key))
                       for key in dict.fromkeys((*incoming, *(before or {})))
                       if incoming.get(key) or (before or {}).get(key)],
        }
        for identity, before, label, title in comparisons
    ]


def _related_fields(column, positions):
    if column in AREA_FIELDS or column in AREA_EDIT:
        return AREA_EDIT
    if column in DATE_EDIT:
        return DATE_EDIT
    if column == "tipo_fondo":
        return ("tipo_fondo", *(f"matrice_{i}" for i in positions))
    if column in MANUAL_FIELDS and column.startswith(("matrice_", "parametri_matrice_")):
        index = column.rsplit("_", 1)[-1]
        return (f"matrice_{index}", f"parametri_matrice_{index}")
    return (column,) if column in MANUAL_FIELDS else ()


def _excel_field_value(row, field):
    for alias in (*FIELD_ALIASES[field], *LEGACY_EDITOR_ALIASES.get(field, ())):
        raw = link_cell_input(alias, row.raw.get(alias, ""), row.raw.get(f"{alias}_hyperlink"))
        if value := field_input_value(field, raw, excel=bool(row.sheet)):
            return value
    return ""


def editor_vocabulary(index, vocabulary):
    """Provide one set of choices for all editors in the preview."""
    options = {
        "tipologia_documento": list(DOCUMENT_KIND_LABELS.items()),
        "tipo_fondo": [(value, value.capitalize()) for value in FUND_TYPES],
        "matrici": [(name, name) for name in MATRIX_NAMES],
        "parametri": [(term.code, term.label) for term in vocabulary.terms.values()],
    }
    aliases = {
        "tipologia_documento": ALIASES | LEGACY_KIND_ALIASES,
        "matrici": MATRIX_ALIASES,
        "parametri": vocabulary.keys,
    }
    area_values = {area.id: area_input_value(index, area) for area in index.by_id.values()}
    for level in AREA_LEVELS:
        key = f"area_{level}"
        areas = sorted((area for area in index.by_id.values() if area.area_type == level),
                       key=lambda area: (name_key(area.name), area.code))
        options[key] = [
            (area_values[area.id],
             f"{area.name} · {index.by_id[area.parent_id].name}" if area.parent_id else area.name,
             area.code)
            for area in areas
        ]
        aliases[key] = {
            spelling: area_values[identity]
            for (kind, spelling), ids in index.by_name.items() if kind == level and len(ids) == 1
            for identity in ids if spelling != name_key(area_values[identity])
        }
    return {"options": options, "aliases": aliases}


def _row_editors(row, issues, previous, proposals):
    """Render corrections in use immediately and provide the other fields on demand."""
    positions = matrix_positions(row.data.keys() | previous.keys())
    initial = set(previous)
    for issue in issues:
        if issue.severity == "error" and issue.sheet == row.sheet:
            initial.update(_related_fields(issue.column, positions))

    matrix_fields = tuple(name for i in positions for name in (f"matrice_{i}", f"parametri_matrice_{i}"))
    legacy = {field for field in (*EDIT_HEADER, *EDIT_FOOTER)
              if any(alias in row.raw for alias in FIELD_ALIASES[field])}
    available = CONTRIBUTION_EDIT_FIELDS | set(matrix_fields) | legacy
    if legacy.intersection(SOURCE_FIELDS) and "link_documento" not in legacy:
        available.discard("link_documento")
    available |= initial

    accepted = {change["campo"]: change["dopo"] for proposal in proposals if proposal["stato"] == "confermata"
                for change in proposal["modifiche"]}
    inherited = (row.before or {}) if row.operation == "modifica" else {}
    editors, extra, editable = [], [], {}
    for name in (*EDIT_HEADER, *matrix_fields, *EDIT_FOOTER):
        if name not in available:
            continue
        field_id = f"{row.line}:{name}"
        original = _excel_field_value(row, name)
        label = field_label(name)
        value = (row.data.get("anno") or original) if name == "anno" else original
        if not value and name in SCALARS:
            value = inherited.get(name, "")
        value = previous.get(name, accepted.get(name, value))
        if value.upper() == CLEAR and name in CLEARABLE_FIELDS:
            value = ""
        if name in initial:
            editors.append({"key": field_id, "label": label, "name": name, "original": original,
                            "selected": name in previous, "value": value})
        else:
            extra.append((field_id, label, value))
        editable[field_id] = (row.sheet, row.line), name
    return editors, extra, editable


@dataclass(frozen=True)
class PreviewIssue(ValidationIssue):
    delegated: bool = False
    proposals: tuple = ()


def _place_proposals(issues, proposals):
    """Each pending proposal appears with its cell's issue when possible."""
    attached, redundant = defaultdict(list), defaultdict(set)
    other = []
    for proposal in proposals:
        if proposal["stato"] != "da_confermare":
            other.append(proposal)
            continue
        entries = proposal.get("voci_territoriali", ())
        changes = {item["campo"]: item["dopo"] for item in proposal["modifiche"]}
        if entries:
            locations = []
            for entry in entries:
                position = next((
                    i for i, issue in enumerate(issues) if issue.column == entry["campo"]
                    and issue.area_item and issue.area_item[0] == entry["posizione"]
                ), None)
                equivalents = {
                    candidate["code"] for candidate in issues[position].candidates
                    if any(
                        action["modo"] == "usa" and (
                            [candidate.get("valore")] == entry["dopo"]
                            or action["modifiche"].get(entry["campo"]) == changes[entry["campo"]]
                        )
                        for action in candidate.get("azioni", ())
                    )
                } if position is not None else set()
                locations.append((position, equivalents))
            if all(equivalents for _, equivalents in locations):
                continue  # The individual replacements are already offered at their errors.
            position = next((i for i, equivalents in locations if i is not None and not equivalents), None)
            if position is None:
                position = next((i for i, _ in locations if i is not None), None)
            for i, equivalents in locations:
                if equivalents:
                    redundant[i].update(equivalents)
        else:
            position = next((i for i, issue in enumerate(issues)
                             if issue.column in changes and issue.severity == "error"), None)
            if position is not None:
                redundant[position].update(split_values(changes[issues[position].column]))
        if position is None:
            other.append(proposal)
        else:
            attached[position].append(proposal)
    return attached, redundant, other


def _editable_lists(row, vocabulary):
    """Include existing values retained by a sparse update when the editor opens."""
    cells = dict(row.review_lists)
    if row.operation == "modifica" and row.before:
        supplied = set(json.loads(row.data["_supplied"]))
        for level in AREA_LEVELS:
            field = f"area_{level}"
            areas = [a for a in row.before["territori"] if a["type"] == level]
            if areas and field not in cells and field not in supplied:
                cells[field] = {
                    "input": " | ".join(a["code"] for a in areas),
                    "recognized": {i: (a["code"], a["source_label"]) for i, a in enumerate(areas, 1)},
                }
        for position in matrix_positions(row.data):
            field = f"parametri_matrice_{position}"
            matrix = row.data.get(f"matrice_{position}")
            if field not in cells and field not in supplied and matrix in row.before["matrici"]:
                codes = row.before["matrici"][matrix]
                cells[field] = {"input": " | ".join(codes), "recognized": {
                    i: (code, vocabulary.terms[code].label if code in vocabulary.terms else code)
                    for i, code in enumerate(codes, 1)
                }}
    return cells


def _parent_options(candidate, child_field):
    """Express each reviewed branch as changes to its parents, never to a child list."""
    options = []
    for action in candidate["azioni"]:
        fields = []
        for entry in action["confronto"]:
            field = entry["campo"]
            if entry["prima"] == entry["dopo"]:
                continue
            if field == child_field:
                return []
            old, new = split_values(entry["prima"]), split_values(entry["dopo"])
            fields.append({"field": field, "label": field_label(field), "before": old, "after": new,
                           "add": [x for x in new if x not in old], "remove": [x for x in old if x not in new]})
        if fields:
            options.append(fields)
    return options


def _list_review(row, issues, visible_issues, vocabulary):
    """Keep each occurrence in the same slot, including repeated and empty entries."""
    cells = _editable_lists(row, vocabulary)
    indexed = defaultdict(dict)
    handled = defaultdict(list)
    for number, issue in enumerate(issues):
        if issue.column not in cells:
            continue
        slot = issue.area_item or issue.parameter_item
        if slot:
            indexed[issue.column][slot[0]] = number
            handled[issue.column].append(number)
        elif issue.code == "empty_list_item" and issue.column in AREA_FIELDS:
            handled[issue.column].append(number)

    models, groups, contexts = {}, [], {}
    for field in sorted(cells, key=lambda name: AREA_EDIT.index(name) if name in AREA_FIELDS
                        else len(AREA_EDIT) + int(name.rsplit("_", 1)[1])):
        cell = cells[field]
        is_area = field in AREA_FIELDS
        matrix_slot = field.rsplit("_", 1)[-1]
        matrix = row.data.get(f"matrice_{matrix_slot}") or f"Matrice {matrix_slot}"
        model = {"field": field, "title": field_label(field) if is_area else f"Parametri · {matrix}", "items": []}
        branches = {}
        file_tokens = {x.strip() for x in re.split(r"[;,|]", _excel_field_value(row, field))}
        position = 0
        for raw in re.split(r"[;,|]", cell["input"]) if cell["input"] else ():
            raw = raw.strip()
            item = {"raw": raw}
            if raw not in file_tokens:
                item["draft"] = True
            model["items"].append(item)
            if not raw:
                item["problem" if is_area else "warning"] = "Voce vuota fra i separatori."
                continue
            position += 1
            if position in cell["recognized"]:
                item["value"], item["label"] = cell["recognized"][position]
                continue
            if position not in indexed[field]:
                # Parameters can be present before their matrix has been chosen.
                code = vocabulary.resolve(raw) if not is_area else None
                if code:
                    item.update(value=code, label=vocabulary.terms[code].label)
                else:
                    item["problem"] = "Voce da verificare."
                continue
            number = indexed[field][position]
            issue = issues[number]
            if is_area and len(issue.candidates) == 1 and issue.candidates[0].get("solo_contesto"):
                candidate = issue.candidates[0]
                alternatives = _parent_options(candidate, field)
                if alternatives:
                    identity = digest([field, alternatives])
                    context = contexts.setdefault(identity, {"field": field, "label": field_label(field),
                        "options": alternatives, "members": [], "columns": []})
                    if not context["columns"]:
                        context["columns"] = [{"field": f["field"], "label": f["label"],
                            "column": worksheet_column(replace(issue, column=f["field"]), row).column or f["field"],
                            "original": _excel_field_value(row, f["field"])} for f in alternatives[0]]
                    context["members"].append({"value": candidate["valore"], "label": candidate["nome"],
                                               "slot": len(model["items"]) - 1})
                    item.update(value=candidate["valore"], label=candidate["nome"])
                    continue
            item["problem"] = issue.message
            if visible_issues[number].delegated:
                item["delegated"] = True
            options = []
            if issue.replacement_values:
                options.append([
                    (value, value if is_area else vocabulary.terms[value].label)
                    for value in issue.replacement_values
                ])
            else:
                for candidate in issue.candidates:
                    if not is_area or candidate.get("stesso_ramo"):
                        options.append([(candidate.get("valore", candidate["code"]), candidate["label"])])
            item["options"] = options
            if is_area:
                coordinated = [c for c in visible_issues[number].candidates
                               if not c.get("stesso_ramo") and c.get("azioni")]
                if coordinated:
                    branches[len(model["items"]) - 1] = coordinated
        if handled[field] and any(i.get("problem") for i in model["items"]):
            groups.append({"key": f"{row.line}:{field}", "model": model, "branches": branches,
                           "column": visible_issues[handled[field][0]].column,
                           "fallback": [visible_issues[n] for n in handled[field]]})
        else:
            models[field] = model
    assigned = {n for numbers in handled.values() for n in numbers}
    return models, groups, list(contexts.values()), [issue for n, issue in enumerate(visible_issues) if n not in assigned]


@dataclass
class ReviewView:
    rows: list[dict]
    file_issues: list[ValidationIssue]
    file_duplicate_cases: list[dict]
    editable: dict
    territory_choices: dict
    ready: int
    ready_to_send: int
    stages: dict[str, int]
    blocking: int
    warnings: int
    duplicates: int
    pending_duplicates: int
    pending_proposals: int
    file_blocking: bool

    @property
    def file_block_message(self):
        errors = [issue for issue in self.file_issues if issue.severity == "error"]
        header_codes = {"missing_header", "unknown_header", "empty_header", "duplicate_header",
                        "invalid_excel_header", "invalid_contribution_table"}
        if errors and all(i.code in header_codes for i in errors):
            names = list(dict.fromkeys(i.column for i in errors if i.column not in {"header", "file"}))
            detail = ", ".join(f"«{name}»" for name in names)
            return ("Importazione bloccata da un errore nell’intestazione"
                    + (f" ({detail})." if detail else "."))
        if errors and errors[0].column in {"database", "reference"}:
            return "Importazione in attesa del controllo del catalogo."
        return "Importazione bloccata da un problema del file."


def review_view(result, decisions, *, admin=None, detail_lines=None):
    issues, proposals, cases = defaultdict(list), defaultdict(list), defaultdict(list)
    file_cases = defaultdict(list)
    for case in result.file_duplicate_cases:
        for line in case["righe"]:
            file_cases[case["foglio"], line].append(case)
    rows_by_position = {(row.sheet, row.line): row for row in result.rows}
    keys_by_id = {row.data["id"]: (row.sheet, row.line) for row in result.rows if row.data["id"]}
    file_issues = []
    error_codes = defaultdict(list)
    for issue in result.issues:
        if issue.stage != "validation":
            continue
        key = issue.sheet, issue.line
        if key not in rows_by_position:
            key = keys_by_id.get(issue.document_id)
        if issue.severity == "error":
            error_codes[key].append(issue.code)
        if issue.code in {"duplicate_review_required", "duplicate_field_choices_required", "file_duplicate_review_required"}:
            continue
        if key in rows_by_position:
            issues[key].append(issue)
        else:
            file_issues.append(issue)
    for item in result.assistance.entries if result.assistance else []:
        if item["stato"] != "automatica":
            proposals[item["foglio"], item["riga"]].append(item)
    for case in result.duplicate_cases:
        cases[case["foglio"], case["riga"]].append(case)

    plans = {(plan["sheet"], plan["line"]): plan for plan in result.plans}
    rows, editable, territory_choices = [], {}, {}
    file_blocking = any(issue.severity == "error" for issue in file_issues)
    for row in result.rows:
        key = row.sheet, row.line
        previous, _ = decisions.manual.get(key, ({}, ""))
        pending = any(case["stato"] == "da_decidere" for case in cases[key])
        waiting_for_rows = any(case["da_correggere"] for case in file_cases[key])
        file_pending = any(case["scelta"] is None and not case["da_correggere"] and not case.get("facoltativo") for case in file_cases[key])
        errors = any(issue.severity == "error" and issue.code not in CHOICE_ISSUES for issue in issues[key])
        warnings = sum(issue.severity == "warning" for issue in issues[key])
        choices = any(p["stato"] == "da_confermare" for p in proposals[key])
        plan = plans.get(key, {})
        if errors:
            status = "error"
        elif row.operation == SKIP_FILE_DUPLICATE:
            status = "excluded"
        elif pending or file_pending or waiting_for_rows or choices or file_blocking or not plan:
            status = "review"
        elif plan.get("operazione") == "invariato":
            status = "unchanged"
        else:
            status = "ready"
        duplicate_choice = ""
        if cases[key] and cases[key][0]["stato"] == "decisione_pronta":
            choice = decisions.duplicates[cases[key][0]["id"]]
            duplicate_choice = (
                f"Integra in {choice.target}" if choice.action == REUSE else "Aggiungi come documento distinto"
            )
        stage = review_stage(error_codes[key], admin) if admin is not None else ""
        needs_review = stage != EDITORIAL_REVIEW and bool(stage or errors or pending or file_pending or choices)
        if stage == EDITORIAL_REVIEW:
            label, tone = "Verifica dell’amministratore", "review"
        elif status == "error":
            label, tone = "Da correggere", "error"
        elif pending or file_pending:
            label, tone = "Doppione da decidere", "review"
        elif choices:
            label, tone = "Proposta da verificare", "review"
        elif waiting_for_rows and status == "review":
            label, tone = "In attesa delle altre righe", "review"
        elif file_blocking and status == "review":
            label, tone = "In attesa del controllo del file", "unchanged"
        else:
            label, tone = STATUS_LABELS[status], status
        summary = {
            "sheet": row.sheet, "line": row.line, "title": row.data.get("titolo") or "Titolo mancante",
            "operation": row.operation, "cases": cases[key], "file_duplicate_cases": file_cases[key],
            "stage": stage, "status": REVIEW_STAGE_LABELS.get(stage, STATUS_LABELS[status]), "status_code": status,
            "warnings": warnings, "pending_duplicate": pending, "pending_proposal": choices,
            "pending_file_duplicate": file_pending, "duplicate_choice": duplicate_choice,
            "attention": needs_review, "label": label, "tone": tone,
            "problem_fields": list(dict.fromkeys(field_label(issue.column) for issue in issues[key]
                                                  if issue.severity == "error" and issue.column
                                                  and issue.code not in CHOICE_ISSUES)),
        }
        rows.append(summary)
        if detail_lines is not None and row.line not in detail_lines:
            continue
        editors, extra_editors, row_fields = _row_editors(row, issues[key], previous, proposals[key])
        editable.update(row_fields)
        attached, redundant, other_proposals = _place_proposals(issues[key], proposals[key])
        row_issues, correction_fields = [], {}
        for position, issue in enumerate(issues[key]):
            candidates = []
            for item in issue.candidates:
                if item["code"] in redundant[position] and not (
                    issue.column == "area_comune" and item.get("azioni") and not item.get("stesso_ramo")
                ):
                    continue
                actions = []
                for action in item.get("azioni", ()):
                    identity = digest([key, issue.column, issue.area_item, issue.value, item["code"], action])[:24]
                    note = f"Ramo scelto dall’anagrafica · {item['label']}"
                    if action["aree_incompatibili"]:
                        verb = "Rimosse" if action["modo"] == "sostituisci" else "Mantenute"
                        note += f" · {verb} {', '.join(action['aree_incompatibili'])}"
                    territory_choices[identity] = key, action["modifiche"], note
                    actions.append(dict(action, choice=identity))
                item = dict(item, azioni=actions) if actions else item
                candidates.append(item)
            severity = "review" if issue.code in CHOICE_ISSUES else issue.severity
            visible_issue = worksheet_column(replace(issue, candidates=candidates, severity=severity), row)
            delegated = admin is False and issue.code == "unknown_parameter"
            row_issues.append(PreviewIssue(**vars(visible_issue), delegated=delegated, proposals=tuple(attached[position])))
            field_id = f"{row.line}:{issue.column}"
            if severity == "error" and field_id in row_fields:
                correction_fields[visible_issue.column] = field_id
        lists, list_groups, contexts, standard_issues = _list_review(row, issues[key], row_issues, result.vocabulary)
        originals = defaultdict(list)
        for proposal in effective_corrections(e for e in row.corrections if e.get("stato") != "da_confermare"):
            for change in proposal["modifiche"]:
                field = change["campo"]
                group = ("matrici" if field.startswith(("matrice_", "parametri_matrice_")) else
                         "territori" if field in AREA_FIELDS and field != "area_descrizione" else
                         "riferimenti" if field in SOURCE_FIELDS or field == "link_documento" else field)
                originals[group].append((field_label(field), correction_original(change, row.raw)))
        summary.update({
            "original_values": originals,
            "raw": row.raw,
            "operation": row.operation, "list_models": lists, "list_groups": list_groups,
            "contexts": contexts, "field_order": list(row_fields),
            "standard_issues": standard_issues,
            "issues": row_issues, "correction_fields": correction_fields,
            "proposals": other_proposals, "cases": cases[key],
            "file_duplicate_cases": file_cases[key], "pending_file_duplicate": file_pending,
            "editors": editors, "extra_editors": extra_editors, "has_manual_edits": bool(previous),
            "existing_matrices": sorted((row.before or {}).get("matrici", {})),
            "update_changes": plan.get("modifiche", {}) if result.update_existing and not errors else {},
            "save_data": _data_to_save(row, cases[key], result.duplicate_snapshots),
        })
    rows.sort(key=lambda row: row["line"])
    return ReviewView(
        rows=rows, file_issues=file_issues, file_duplicate_cases=result.file_duplicate_cases,
        editable=editable, territory_choices=territory_choices,
        ready=sum(row["status_code"] == "ready" for row in rows),
        ready_to_send=0 if file_blocking else sum(
            row["stage"] != BLOCKS_SUBMISSION and row["status_code"] != "excluded" for row in rows
        ),
        stages={stage: sum(row["stage"] == stage for row in rows) for stage in (
            (BLOCKS_PUBLICATION,) if admin else (BLOCKS_SUBMISSION, EDITORIAL_REVIEW)
        )},
        blocking=sum(row["status_code"] == "error" for row in rows),
        warnings=sum(bool(row["warnings"]) for row in rows),
        duplicates=sum(bool(row["cases"] or row["file_duplicate_cases"]) for row in rows),
        pending_duplicates=sum(row["pending_duplicate"] or row["pending_file_duplicate"] for row in rows),
        pending_proposals=sum(row["pending_proposal"] for row in rows),
        file_blocking=file_blocking,
    )


def worksheet_column(issue, row):
    if issue.sheet != row.sheet:
        return issue
    aliases = (*FIELD_ALIASES.get(issue.column, ()), *LEGACY_EDITOR_ALIASES.get(issue.column, ()))
    present = [alias for alias in aliases if alias in row.raw]
    if issue.code == "missing_link":
        present.extend(column for column in SOURCE_FIELDS if column in row.raw)
        return replace(
            issue, column=" / ".join(present),
            suggestion="Aggiungi un link alla fonte o un riferimento di archivio, se disponibile.",
        )
    if not present:
        return replace(issue, column="") if issue.severity == "warning" else issue
    column = next((alias for alias in present if row.raw[alias].strip()), present[0])
    return replace(issue, column=column)


def decisions_from_form(form, result, previous, *, detail_lines=None):
    """Validate browser choices against the last server-generated preview."""
    view = review_view(result, previous, detail_lines=detail_lines)
    # Controls absent from a partial preview carry forward their last verified decision.
    manuals = {key: dict(fields) for key, (fields, _) in previous.manual.items()}
    reasons = {key: reason for key, (_, reason) in previous.manual.items()}
    patch_rows = {row.key for row in result.rows if row.operation == "modifica"}
    selected = set(form.getlist("manuale"))
    if form.get("campi_testuali") == "1":
        for row in view.rows:
            if "editors" not in row:
                continue
            fields = [(e["key"], e["value"]) for e in row["editors"]]
            fields.extend((key, value) for key, _, value in row["extra_editors"])
            selected.update(key for key, initial in fields if f"valore:{key}" in form
                            and form.get(f"valore:{key}") != initial)
    for field_id in selected:
        if field_id not in view.editable:
            raise ValueError("Una correzione non appartiene all’anteprima corrente.")
        key, name = view.editable[field_id]
        value = form.get(f"valore:{field_id}")
        if not isinstance(value, str) or len(value) > 32_767:
            raise ValueError("Valore della correzione non valido.")
        # The marker records an explicit edit, including removing the last character.
        if not value.strip() and key in patch_rows and name in CLEARABLE_FIELDS:
            value = CLEAR
        manuals.setdefault(key, {})[name] = value
    branches = defaultdict(dict)
    branch_reasons = defaultdict(list)
    for territory in dict.fromkeys(form.getlist("territorio")):
        if territory not in view.territory_choices:
            raise ValueError("Il territorio scelto non appartiene all’anteprima corrente.")
        key, changes, reason = view.territory_choices[territory]
        if branches[key].keys() & changes.keys():
            raise ValueError(f"Riga {key[1]}: scegli una sola alternativa per gli stessi campi territoriali.")
        branches[key].update(changes)
        branch_reasons[key].append(reason)
    for key, changes in branches.items():
        row_edits = manuals.setdefault(key, {})
        prior_fields = previous.manual.get(key, ({}, ""))[0]
        if (AREA_FIELDS & prior_fields.keys()) - row_edits.keys():
            raise ValueError("Verifica i campi territoriali modificati a mano, poi scegli il ramo aggiornato.")
        for name, value in row_edits.items():
            if name not in AREA_FIELDS:
                continue
            original = next(
                (editor["value"] for row in view.rows if (row["sheet"], row["line"]) == key
                 for editor in row["editors"] if editor["name"] == name),
                None,
            )
            if ("" if value == CLEAR else value.strip()) != original:
                raise ValueError("Verifica i campi territoriali modificati a mano, poi scegli il ramo aggiornato.")
        row_edits.update(changes)
        reasons[key] = " · ".join(dict.fromkeys(branch_reasons[key]))
    proposed = {p["id"]: p for p in result.assistance.entries if p["stato"] in {"da_confermare", "confermata"}} \
        if result.assistance else {}
    accepted = (previous.accepted & proposed.keys()) | set(form.getlist("proposta"))
    if proposal := form.get("applica_proposta"):
        accepted.add(proposal)
    if accepted - proposed.keys():
        raise ValueError("Una proposta non appartiene all’anteprima corrente.")
    # An explicitly edited field takes precedence over the proposal for it.
    accepted = [identity for identity in sorted(accepted) if not (
        {m["campo"] for m in proposed[identity]["modifiche"]}
        & manuals.get((proposed[identity]["foglio"], proposed[identity]["riga"]), {}).keys()
    )]
    duplicates = []
    for case in result.duplicate_cases:
        if case["stato"] == "da_correggere":
            continue
        identity = case["id"]
        target = form.get(f"doppione:{identity}", "")
        if not target:
            continue
        reason = form.get(f"motivo:{identity}", "")
        if not isinstance(reason, str) or len(reason) > 1500:
            raise ValueError("Motivazione del doppione non valida.")
        decision = {"id": identity, "motivo": reason}
        if target == SEPARATE:
            duplicates.append(decision | {"azione": SEPARATE})
            continue
        for n, candidate in enumerate(case["candidati"]):
            if target == f"scheda:{n}":
                fields = {key: value for key in candidate["conflitti"]
                          if (value := form.get(f"scelta:{identity}:{n}:{key}", ""))}
                duplicates.append(decision | {
                    "azione": REUSE, "id_catalogo": candidate["id_catalogo"], "campi": fields,
                })
                break
        else:
            raise ValueError("Seleziona uno dei documenti candidati.")
    file_duplicates = {}
    for case in result.file_duplicate_cases:
        identity = case["id"]
        selected = form.get(f"doppione-file:{identity}", "")
        if not selected:
            continue
        choices = {str(line): line for line in case["righe"]}
        choices[KEEP_ALL_FILE_ROWS] = KEEP_ALL_FILE_ROWS
        if not isinstance(selected, str) or selected not in choices:
            raise ValueError("Scegli una delle righe indicate per il doppione nel file.")
        file_duplicates[identity] = choices[selected]
    parsed = ReviewDecisions.from_mapping({
        "sha256": result.sha256, "conferma": accepted, "duplicati": duplicates,
        "duplicati_nel_file": file_duplicates,
        "manuali": [
            {"foglio": sheet, "riga": line, "campi": fields,
             "motivo": reasons.get((sheet, line), "Correzione inserita dal browser.")}
            for (sheet, line), fields in sorted(manuals.items())
        ],
    })
    retained = {k: v for k, v in previous.duplicates.items() if f"doppione:{k}" not in form}
    retained_file = {k: v for k, v in previous.file_duplicates.items() if f"doppione-file:{k}" not in form}
    return replace(parsed, duplicates=retained | parsed.duplicates, file_duplicates=retained_file | parsed.file_duplicates)
