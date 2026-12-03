"""Deterministic repair candidates based on the catalogue's own geography."""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from .import_plan import CLEAR
from .territory import AREA_TYPES, AmbiguousAreaError, area_input_value, branch_parents, name_key
from .vocabularies import split_values

_JOIN = re.compile(r"\s+e\s+|\n+", re.IGNORECASE)
_QUALIFIER = re.compile(r"(.+?)\s*\(([A-Za-z]{2})\)")


def _resolve(index, kind, token, parents=()):
    try:
        return index.resolve(kind, token, parents)
    except (AmbiguousAreaError, ValueError):
        return None


def _items(value):
    items = split_values(value)
    # Never repair a list by silently dropping an empty item or a clear marker.
    if value and (not all(p.strip() for p in re.split(r"[;,|]", value))
                  or any(p.upper() == "[SVUOTA]" or "\x00" in p for p in items)):
        return None
    return items


def automatic_area_changes(index, values):
    """Split an explicit list only if every part is an exact, compatible area."""
    if index is None:
        return {}
    changes, regions, provinces = {}, [], []
    for kind in AREA_TYPES:
        field = f"area_{kind}"
        items = _items(values[field])
        if items is None:
            break
        parents = (branch_parents(index, regions, provinces) if kind == "comune" else
                   regions if kind == "provincia" else [])
        resolved, clean = [], []
        for token in items:
            parts = _JOIN.split(token)
            if len(parts) > 1 and not index.exact_matches(kind, token):
                matches = [_resolve(index, kind, part.strip(), parents) for part in parts]
                if all(a is not None and not a.is_historical
                       and not index.uses_historical_overlap(a, parents) for a in matches):
                    if len({a.id for a in matches}) == len(matches):
                        clean.extend(area_input_value(index, a) for a in matches)
                        resolved.extend(matches)
                        continue
            clean.append(token)
            resolved.append(_resolve(index, kind, token, parents))
        if clean != items:
            changes[field] = " | ".join(clean)
        if not all(resolved):
            break
        if kind == "regione":
            regions = [a.id for a in resolved]
        elif kind == "provincia":
            provinces = [a.id for a in resolved]
    return changes


def _similar_name(index, kind, token, parents, other_tokens):
    key = name_key(token)
    if not 4 <= len(key) <= 55 or "\uf001" in token:
        return None
    ranked = []
    others = [name_key(other) for other in other_tokens if other != token]
    for (area_type, _), area in index.by_code.items():
        if area_type != kind or area.is_historical:
            continue
        label = name_key(area.name)
        prefix = label.startswith(key + "-")
        if not prefix and abs(len(label) - len(key)) > 2:
            continue
        if parents and not index.compatible(area, parents):
            continue
        # Don't propose a combined name for one of two names actually listed.
        if prefix and any(other and f"-{other}-" in f"-{label}-" for other in others):
            continue
        score = 1.0 if prefix else SequenceMatcher(None, key, label, autojunk=False).ratio()
        if score >= .88:
            ranked.append((score, area))
    ranked.sort(key=lambda item: (-item[0], item[1].code))
    if ranked and (len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= .05):
        return ranked[0][1]
    return None


def _named_parts(index, kind, token, parents):
    """Read explicit qualifiers or a unique sequence of registered names."""
    parts = _JOIN.split(token)
    if len(parts) > 1 or _QUALIFIER.fullmatch(token):
        result = []
        for part in parts:
            qualifier = _QUALIFIER.fullmatch(part)
            if qualifier and kind == "comune":
                prov = _resolve(index, "provincia", qualifier[2])
                match = _resolve(index, kind, qualifier[1], [prov.id]) if prov else None
            else:
                match = _resolve(index, kind, part, parents) or _resolve(index, kind, part)
            if match is None or match.is_historical:
                break
            result.append(match)
        else:
            return result
    # A missing separator is less clear than "e": it always needs review.
    words = token.split()
    if kind != "comune" or not 2 <= len(words) <= 16 or len(token) > 200:
        return []
    # Only a unique complete reading is useful. Two paths already prove ambiguity.
    paths = {len(words): [()]}
    for start in reversed(range(len(words))):
        readings = []
        for end in range(start + 1, len(words) + 1):
            if not paths[end]:
                continue
            name = " ".join(words[start:end])
            matches = [area for area in index.exact_matches(kind, name)
                       if not area.is_historical and (not parents or index.compatible(area, parents))]
            for area in matches:
                readings.extend((area, *tail) for tail in paths[end])
                if len(readings) > 1:
                    break
            if len(readings) > 1:
                break
        paths[start] = readings[:2]
    if len(paths[0]) == 1:
        sequence = paths[0][0]
        if len(sequence) > 1 and len({area.id for area in sequence}) == len(sequence):
            return list(sequence)
    return []


def _distinct_municipalities(index, value, parents):
    parts = _named_parts(index, "comune", value, parents)
    return parts if len({area.id for area in parts}) == len(parts) else []


def municipality_replacements(index, value, parents):
    if index.exact_matches("comune", value):
        return ()
    parts = _distinct_municipalities(index, value, parents)
    if parents and any(not index.compatible(area, parents) for area in parts):
        return ()
    return tuple(area_input_value(index, area) for area in parts)


def administrative_parts(index, kind, value, parents=()):
    """Split a combined region or province only when each name resolves in context."""
    if index.exact_matches(kind, value):
        return []
    label = re.sub(r"^(?:intera|intara|tutta)\s+", "", value, flags=re.I) if kind == "regione" else value
    parts = re.split(r"[-–—]", label)
    if len(parts) == 1 and label == value:
        return []
    areas = [_resolve(index, kind, part.strip(), parents) for part in parts]
    return areas if all(areas) and len({area.id for area in areas}) == len(areas) else []


def review_area_changes(index, values):
    """Propose a coordinated change to one row. Never infer the study scope."""
    if index is None:
        return {}, "", []
    fields = {kind: _items(values[f"area_{kind}"]) for kind in AREA_TYPES}
    if any(items is None for items in fields.values()):
        return {}, "", []
    regions, provinces, changes, reasons, entries = [], [], {}, [], []
    for kind in AREA_TYPES:
        items = fields[kind]
        field = f"area_{kind}"
        clean, resolved = [], []
        parents = (branch_parents(index, regions, provinces) if kind == "comune" else
                   regions if kind == "provincia" else [])
        for position, token in enumerate(items, 1):
            source = {"campo": field, "posizione": position, "totale": len(items), "prima": token}
            area = _resolve(index, kind, token, parents)
            if area is not None:
                clean.append(token)
                resolved.append(area)
                continue
            exact = index.exact_matches(kind, token)
            matches = exact if len(exact) == 1 else []
            reason = "Verificare il nome proposto nell’anagrafica"
            if not exact:
                if kind in {"regione", "provincia"}:
                    matches = administrative_parts(index, kind, token, parents)
                    reason = "Verificare quali territori sono effettivamente dichiarati"
                elif kind == "comune":
                    matches = _named_parts(index, kind, token, parents)
                    if matches:
                        reason = "Verificare la separazione dei comuni indicati nella cella"
                    elif (prov := _resolve(index, "provincia", token, regions)) and prov.id in provinces:
                        reasons.append("Verificare se la sigla provinciale ripetuta va rimossa dal campo comune")
                        entries.append(dict(source, dopo=[]))
                        continue
                if not matches and (near := _similar_name(index, kind, token, parents, items)):
                    matches = [near]
            if not matches:
                clean.append(token)
                resolved.append(None)
                continue

            names = [area_input_value(index, match) for match in matches]
            compatible = [match if not parents or index.compatible(match, parents) else None
                          for match in matches]
            if not all(compatible):
                # Keep the choice about incompatible parents in the row diagnostics.
                if len(matches) > 1 or not _QUALIFIER.fullmatch(token):
                    clean.append(token)
                    resolved.append(None)
                    continue
                reason += ". Verificare il ramo di ogni territorio dopo la separazione"
            clean.extend(names)
            resolved.extend(compatible)
            if names != [token]:
                reasons.append(reason)
                entries.append(dict(source, dopo=names))
        if clean != items:
            fields[kind] = clean
            changes[field] = " | ".join(clean)
        if not all(resolved):
            break
        if kind == "regione":
            regions = [a.id for a in resolved]
        elif kind == "provincia":
            provinces = [a.id for a in resolved]
    return changes, ". ".join(dict.fromkeys(reasons)) + ("." if reasons else ""), entries


def _write_area(index, entries, target, position=None):
    label = area_input_value(index, target)
    if position is None:
        if not any(index.exact_matches(target.area_type, value) == [target] for value in entries):
            entries.append(label)
    else:
        entries[position] = label


def _other_parents(index, fields, target, ancestors):
    """Suggest deleting an incompatible parent only if no other listed child supports it."""
    removed = {}
    supported = {target.id}
    for level in reversed(AREA_TYPES):
        matches = [index.exact_matches(level, value) for value in fields.get(level, ())]
        parent = ancestors.get(level)
        if parent:
            has_parent = any(
                candidate.id == parent.id or index.compatible(target, [candidate.id])
                for group in matches for candidate in group
            )
            if not has_parent:
                for i, group in enumerate(matches):
                    if len(group) != 1:
                        continue
                    candidate = group[0]
                    if not any(index.compatible(index.by_id[child], [candidate.id]) for child in supported):
                        removed[level, i] = candidate.name
        supported.update(candidate.id for i, group in enumerate(matches) if (level, i) not in removed
                         for candidate in group)
        if parent:
            supported.add(parent.id)
    return removed


def _territory_action(before, after, mode, removed, *, clear_removed):
    comparison = [
        {"campo": f"area_{level}", "prima": " | ".join(before[level]), "dopo": " | ".join(after[level])}
        for level in AREA_TYPES if level in after and (before[level] or after[level])
    ]
    changes = {item["campo"]: item["dopo"] or (CLEAR if clear_removed else "")
               for item in comparison if item["prima"] != item["dopo"]}
    if not changes:
        return None
    return {"modo": mode, "modifiche": changes, "confronto": comparison, "aree_incompatibili": removed}


def _candidate_actions(index, values, kind, position, area, *, clear_removed):
    """Build explicitly reviewed alternatives from the current row."""
    before = {level: items for level in AREA_TYPES
              if (items := _items(values[f"area_{level}"])) is not None}
    ancestors = {index.by_id[i].area_type: index.by_id[i] for i in index.ancestors(area)}
    if ({kind, area.area_type} | ancestors.keys()) - before.keys():
        return []
    fields = {level: entries.copy() for level, entries in before.items()}
    if position >= len(fields[kind]):
        return []
    if area.area_type == kind:
        if index.exact_matches(kind, fields[kind][position]) != [area]:
            _write_area(index, fields[kind], area, position)
    else:
        fields[kind].pop(position)
        _write_area(index, fields[area.area_type], area)
    conflicts = _other_parents(index, fields, area, ancestors)
    without_conflicts = {
        level: [value for i, value in enumerate(entries) if (level, i) not in conflicts]
        for level, entries in fields.items()
    }
    for level, parent in ancestors.items():
        for current in (fields, without_conflicts):
            _write_area(index, current[level], parent)

    if conflicts:
        names = list(dict.fromkeys(conflicts.values()))
        alternatives = [("sostituisci", without_conflicts), ("mantieni", fields)]
    else:
        names, alternatives = [], [("usa", fields)]
    actions = [
        _territory_action(before, current, mode, names, clear_removed=clear_removed)
        for mode, current in alternatives
    ]
    return [action for action in actions if action]


def _municipality_conflict(index, value, parents, values, position, *, clear_removed):
    parts = _distinct_municipalities(index, value, parents)
    if len(parts) < 2:
        return None
    outside = [area for area in parts if not index.compatible(area, parents)]
    if not outside:
        return None

    missing = {area.parent_id: index.by_id[area.parent_id] for area in outside}
    declared = [index.by_id[parent] for parent in parents]
    restricted_regions = {area.parent_id for area in declared if area.area_type == "provincia"}
    if any(province.parent_id not in restricted_regions for province in missing.values()):
        labels = ", ".join(f"{area.name} ({missing[area.parent_id].name})" for area in outside)
        return f"Comuni riconosciuti. Verifica la copertura territoriale dichiarata per {labels}.", []

    provinces = ", ".join(province.name for province in missing.values())
    towns = ", ".join(area.name for area in outside)
    omission = "Manca la provincia di" if len(missing) == 1 else "Mancano le province di"
    message = f"Comuni riconosciuti. {omission} {provinces} per {towns}."
    before = {level: _items(values[f"area_{level}"]) for level in ("provincia", "comune")}
    if any(entries is None for entries in before.values()):
        return message, []
    after = {level: entries.copy() for level, entries in before.items()}
    replacements = [area_input_value(index, area) for area in parts]
    after["comune"][position:position + 1] = replacements
    for province in missing.values():
        _write_area(index, after["provincia"], province)
    action = _territory_action(before, after, "usa", [], clear_removed=clear_removed)
    draft = {
        "comuni": replacements,
        "province": [
            {"valore": area_input_value(index, province),
             "comuni": [value for area, value in zip(parts, replacements) if area.parent_id == province.id]}
            for province in missing.values()
        ],
    }
    return message, [{
        "code": " + ".join(area.code for area in parts),
        "label": ", ".join(area.name for area in parts),
        "tipo": "comune",
        "stesso_ramo": False,
        "azioni": [dict(action, bozza=draft, etichetta=f"Separa i comuni e aggiungi {provinces}")],
    }]


def territory_diagnostic(index, kind, value, parents, values, position, *, clear_removed):
    known = index.exact_matches(kind, value)
    other = [] if known or value.isdigit() else [
        a for level in AREA_TYPES if level != kind for a in index.exact_matches(level, value)
    ]
    if not known and not other and kind == "comune" and parents and _JOIN.search(value):
        conflict = _municipality_conflict(index, value, parents, values, position, clear_removed=clear_removed)
        if conflict is not None:
            return conflict
    compatible = [area for area in known if index.compatible(area, parents)] if parents else known
    if known and not compatible:
        message = "Territorio riconosciuto, ma fuori dai rami dichiarati"
    elif other:
        message = f"Valore non riconosciuto come {kind}; esiste nell’anagrafica a un altro livello"
    else:
        message = f"Valore non riconosciuto come {kind}"
    choices = compatible or known or other
    if not choices and not value.isdigit():
        near = _similar_name(index, kind, value, parents, split_values(values[f"area_{kind}"]))
        if near:
            choices = [near]
    candidates = []
    for area in choices:
        path = [area.name]
        parent_id = area.parent_id
        while parent_id is not None:
            parent = index.by_id[parent_id]
            path.append(parent.name)
            parent_id = parent.parent_id
        candidates.append({
            "code": area.code, "label": " / ".join(path), "tipo": area.area_type,
            "stesso_ramo": area.area_type == kind and (not parents or index.compatible(area, parents)),
            "solo_contesto": known == [area] and bool(parents) and not compatible,
            "nome": area.name,
            "valore": area_input_value(index, area),
            "azioni": _candidate_actions(index, values, kind, position, area, clear_removed=clear_removed),
        })
    return message, candidates
