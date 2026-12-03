"""Merge two edits based on the same revision without overwriting independent fields."""
from dataclasses import replace

from .import_plan import CLEAR, digest
from .import_preview import field_label


def _slots(decisions, notes):
    values = {("note", name): value for name, value in notes.items() if value}
    for (sheet, line), (fields, _) in decisions.manual.items():
        values.update({("cell", sheet, line, name): value for name, value in fields.items()})
    values.update({("proposal", identity): True for identity in decisions.accepted})
    values.update({("duplicate", key): value for key, value in decisions.duplicates.items()})
    values.update({("group", key): value for key, value in decisions.file_duplicates.items()})
    return values


NOTE_LABELS = {"note": "Nota di accompagnamento", "location": "Riga e campo", "reason": "Motivo della decisione"}


def _describe(key, value, proposals, cases):
    kind, identity, *_ = key
    if kind == "note":
        return NOTE_LABELS[identity], value or "Vuoto"
    if kind == "cell":
        _, sheet, line, name = key
        shown = "Valore del file o della proposta" if value is None else "Campo vuoto" if value in ("", CLEAR) else value
        return f"{sheet} · Riga {line} · {field_label(name)}", shown
    if kind == "proposal":
        prop = proposals.get(identity, {})
        label = f"Riga {prop.get('riga', '—')} · Proposta"
        if value:
            return label, " · ".join(f"{field_label(c['campo'])}: {c['dopo']}" for c in prop.get("modifiche", ()))
        return label, "Proposta non applicata"
    case = cases.get(identity, {})
    if kind == "group":
        lines = case.get("righe", ())
        label = "Doppione tra le righe " + ", ".join(map(str, lines[:8]))
        return label, "Mantieni tutte" if value == "tutte" else f"Mantieni la riga {value}" if value else "Da decidere"
    label = f"Riga {case.get('riga', '—')} · Doppione nel catalogo"
    if not value:
        return label, "Da decidere"
    fields = [f"{field_label(name)}: {choice}" for name, choice in value.fields.items()]
    return label, " · ".join(x for x in (value.target or "Documento distinto", *fields, value.reason) if x)


def merge_edits(base, mine, saved, base_notes, mine_notes, saved_notes, results, choices):
    """Resolve only overlapping edits. A proposal and its affected cells are one choice."""
    before, local, current = (_slots(d, n) for d, n in
                              ((base, base_notes), (mine, mine_notes), (saved, saved_notes)))
    keys = before.keys() | local.keys() | current.keys()
    touched = {k for k in keys if before.get(k) != local.get(k) or before.get(k) != current.get(k)}
    proposals, cases = {}, {}
    for result in results:
        if result.assistance:
            proposals.update({p["id"]: p for p in result.assistance.entries})
        cases.update({c["id"]: c for c in (*result.file_duplicate_cases, *result.duplicate_cases) if "id" in c})

    related = {key: {key} for key in touched}
    for key in touched:
        if key[0] != "proposal" or key[1] not in proposals:
            continue
        p = proposals[key[1]]
        for change in p["modifiche"]:
            cell = ("cell", p["foglio"], p["riga"], change["campo"])
            if cell in touched:
                related[key].add(cell)
                related[cell].add(key)

    merged, conflicts = dict(current), []
    mine_rows = set()
    while touched:
        group = {touched.pop()}
        pending = list(group)
        while pending:
            neighbours = related[pending.pop()] & touched
            group.update(neighbours)
            pending.extend(neighbours)
            touched.difference_update(neighbours)
        ordered = sorted(group)
        old, actual, typed = ([mapping.get(k) for k in ordered] for mapping in (before, current, local))
        if typed == old or typed == actual:
            continue
        if actual != old:
            token = digest(ordered)
            choice = choices.get("conflitto:" + token)
            if choice not in {"mine", "saved"}:
                conflicts.append({"token": token,
                                  "saved": [_describe(k, current.get(k), proposals, cases) for k in ordered],
                                  "mine": [_describe(k, local.get(k), proposals, cases) for k in ordered]})
                continue
            if choice == "saved":
                continue
        for k in ordered:
            if k in local:
                merged[k] = local[k]
            else:
                merged.pop(k, None)
            if k[0] == "cell":
                mine_rows.add((k[1], k[2]))

    manual, accepted, duplicates, groups, notes = {}, set(), {}, {}, {}
    for key, value in merged.items():
        kind, ident, *rest = key
        if kind == "cell":
            line, field = rest
            row = ident, line
            source = mine.manual if row in mine_rows and row in mine.manual else saved.manual
            fields, _ = manual.setdefault(row, ({}, source[row][1]))
            fields[field] = value
        elif kind == "proposal":
            accepted.add(ident)
        elif kind == "group":
            groups[ident] = value
        elif kind == "duplicate":
            duplicates[ident] = value
        else:
            notes[ident] = value
    return replace(saved, manual=manual, accepted=frozenset(accepted),
                   duplicates=duplicates, file_duplicates=groups), notes, sorted(conflicts, key=lambda c: c["mine"][0][0])
