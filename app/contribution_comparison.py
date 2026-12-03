"""Compare a submitted version with a later snapshot of the contribution."""
from collections import defaultdict

from .import_changes import document_content
from .import_plan import digest
from .import_duplicates import REUSE, SEPARATE, SKIP_FILE_DUPLICATE

PAGE_SIZE = 25


def _row_key(row):
    return row.get("sheet", ""), row["line"]


def _states(report):
    unresolved = defaultdict(lambda: defaultdict(list))
    for issue in report.get("issues", ()):
        if issue["code"] == "unknown_parameter" and issue.get("matrix") and issue.get("value"):
            unresolved[_row_key(issue)][issue["matrix"]].append(f"{issue['value']} (da verificare)")
    for row in report["rows"]:
        state = row.get("normalizzato", {}).get("scheda")
        if state is None:
            continue
        if missing := unresolved.get(_row_key(row)):
            matrices = dict(state.get("matrici", {}))
            for matrix, values in missing.items():
                matrices[matrix] = matrices.get(matrix, []) + values
            state = state | {"matrici": matrices}
        yield _row_key(row), (row, state)


def _signature(field, value):
    value = document_content(field, value)
    return digest(sorted(value) if isinstance(value, frozenset) else value)


def reviewed_field_changes(before, after):
    """Fingerprint the changed, effective fields, including unresolved parameter names."""
    def states(result):
        return dict(_states({"rows": [{"sheet": r.sheet, "line": r.line, "normalizzato": r.normalized()}
                                      for r in result.rows],
                             "issues": [vars(i) for i in result.errors if i.code == "unknown_parameter"]}))
    previous = states(before)
    changes = []
    for key, (_, new) in states(after).items():
        if key not in previous:
            continue
        old = previous[key][1]
        for field in old.keys() | new.keys():
            if document_content(field, old.get(field)) != document_content(field, new.get(field)):
                changes.append([*key, field, _signature(field, new.get(field))])
    return changes


def compare_contribution(submitted, target, page, *, published=False, authors=None):
    if not submitted or not target:
        return None
    before_rows = dict(_states(submitted))
    before_plans = {_row_key(plan): plan for plan in submitted.get("piano", ())}
    after_plans = {_row_key(plan): plan for plan in target.get("piano", ())}
    rows = []
    for key, (row, after) in _states(target):
        if key not in before_rows:
            continue
        original, before = before_rows[key]
        first = before_plans.get(key, {})
        final = after_plans.get(key, {})
        excluded = final.get("operazione") == SKIP_FILE_DUPLICATE
        fields, decisions = [], []
        if excluded:
            if first.get("operazione") != SKIP_FILE_DUPLICATE:
                decisions.append("Riga esclusa come doppione nello stesso file.")
        else:
            for field in dict.fromkeys((*before, *after)):
                old, new = before.get(field), after.get(field)
                if document_content(field, old) != document_content(field, new):
                    fields.append((field, old, new))
            duplicate = final.get("decisione_duplicato") or {}
            if duplicate and duplicate != first.get("decisione_duplicato"):
                if duplicate["azione"] == REUSE:
                    verb = "Riga integrata nel" if published else "Integrazione proposta nel"
                    decisions.append(f"{verb} documento {duplicate['id_catalogo']}.")
                elif duplicate["azione"] == SEPARATE:
                    decisions.append("Riga pubblicata come documento distinto." if published else "Documento distinto proposto.")
            if final.get("decisione_duplicato_file") and final["decisione_duplicato_file"] != first.get("decisione_duplicato_file"):
                decisions.append("Riga conservata dopo il controllo dei doppioni nel file.")
            elif first.get("operazione") == SKIP_FILE_DUPLICATE:
                decisions.append("Riga reinclusa e pubblicata." if published else "Riga reinclusa.")
        if fields or decisions:
            rows.append({"sheet": key[0], "line": key[1], "id": row.get("id_catalogo") if not excluded else None,
                         "title": row.get("titolo") or original.get("titolo"),
                         "fields": fields, "decisions": decisions,
                         "authors": {field: entry[1] for field, _, new in fields
                                     if (entry := (authors or {}).get((*key, field)))
                                     and entry[0] == _signature(field, new)}})
    total = len(rows)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, pages)
    start = (page - 1) * PAGE_SIZE
    return {"rows": rows[start:start+PAGE_SIZE], "total": total, "page": page, "pages": pages}
