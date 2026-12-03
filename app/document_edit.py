"""Validate a browser edit against a catalogue snapshot."""
from __future__ import annotations

import json
import secrets
from collections import Counter
from dataclasses import dataclass

from sqlalchemy import select

from .document_catalog import DOCUMENT_KIND_LABELS, FUND_TYPES, fund_type_values, normalize_document_kind
from .import_plan import AREA_LEVELS, CLEAR, SCALARS, area_inputs, compose_state, sort_references
from .document_validation import RowValidator
from .import_reporting import ValidatedRow, ValidationResult
from .import_validation import finalize_plans
from .models import Matrix
from .parameter_vocabulary import vocabulary_for_session
from .references import REFERENCE_LABELS, classify_reference
from .territory_reference import reference_fingerprint
from .vocabularies import MATRIX_NAMES

LONG_FIELDS = {"sintesi", "note", "area_descrizione"}
EDITABLE_SCALARS = tuple(field for field in SCALARS if field != "tipo_fondo")
FORM_FIELDS = (*EDITABLE_SCALARS, *(f"area_{kind}" for kind in AREA_LEVELS))


@dataclass
class EditValues:
    fields: dict[str, str]
    funds: list[str]
    matrices: list[dict]
    references: list[dict]


def initial_values(state, index):
    fields = {key: state[key] for key in EDITABLE_SCALARS}
    fields.update(area_inputs(state, index))
    matrices = [
        {"name": name, "selected": name in state["matrici"],
         "parameters": " | ".join(state["matrici"].get(name, ()))}
        for name in (*MATRIX_NAMES, *(name for name in state["matrici"] if name not in MATRIX_NAMES))
    ]
    references = [dict(ref) for ref in state["riferimenti"]]
    references.append({"link_type": "auto", "target": "", "label": ""})
    return EditValues(fields, list(fund_type_values(state["tipo_fondo"])), matrices, references)


def submitted_values(form, initial):
    fields = {key: form.get(key, "").strip() for key in FORM_FIELDS}
    funds = list(dict.fromkeys(form.getlist("tipo_fondo")))
    matrices = [
        {"name": item["name"], "selected": form.get(f"matrice_{i}") == "1",
         "parameters": form.get(f"parametri_matrice_{i}", "").strip()}
        for i, item in enumerate(initial.matrices, 1)
    ]
    types, labels, targets = (form.getlist(f"fonte_{name}") for name in ("tipo", "etichetta", "destinazione"))
    if not len(types) == len(labels) == len(targets) == len(initial.references):
        raise ValueError("Riferimenti incompleti. Ricarica il modulo del documento.")
    refs = [
        {"link_type": kind, "label": label.strip(), "target": target.strip()}
        for kind, label, target in zip(types, labels, targets)
    ]
    return EditValues(fields, funds, matrices, refs)


def _patch(initial, edited):
    patch = {
        key: value or CLEAR for key, value in edited.fields.items() if value != initial.fields[key]
    }
    if edited.funds != initial.funds:
        patch["tipo_fondo"] = " | ".join(edited.funds) or CLEAR
    return patch


def _matrix_patch(initial, edited):
    patch, removed = {}, []
    for i, (old, new) in enumerate(zip(initial.matrices, edited.matrices), 1):
        name = new["name"]
        if new["selected"] and new != old:
            patch[f"matrice_{i}"] = name
            patch[f"parametri_matrice_{i}"] = new["parameters"] or CLEAR
        elif old["selected"] and not new["selected"]:
            removed.append(name)
    if removed:
        patch["rimuovi_matrici"] = " | ".join(removed)
    return patch


def _references(check, initial, edited):
    seen = Counter(ref["target"] for ref in edited.references if ref["target"])
    result = []
    for old, new in zip(initial.references, edited.references):
        target = new["target"]
        if not target:
            if not old["target"] and new["label"]:
                check.issue("riferimenti", "missing_reference_target", "Indicare il link o il riferimento della nuova fonte.")
            continue
        if old == new:
            result.append(old)
            continue
        kind = new["link_type"]
        if kind == "auto":
            kind = "pdf" if classify_reference(target) == "pdf" else "pagina_pubblicazione"
        if kind not in REFERENCE_LABELS:
            check.issue("riferimenti", "invalid_reference_type", "Scegliere un tipo di fonte valido.")
            continue
        label = new["label"] or REFERENCE_LABELS[kind]
        check.check_reference("riferimenti", target, kind, label)
        if seen[target] > 1 and target != old["target"]:
            check.issue("riferimenti", "duplicate_link", "La fonte è già presente nel documento.", target)
        result.append({"link_type": kind, "label": label, "target": target})
    return sort_references(result)


def validate_edit(session, document, before, initial, edited, index):
    result = ValidationResult(
        "Documento", sha256=secrets.token_hex(32), source_name=f"Modifica dal browser · {document.id}",
        source_format="web", reference_fingerprint=reference_fingerprint(), database_inspected=True,
        vocabulary=vocabulary_for_session(session),
    )
    patch = _patch(initial, edited)
    patch.update(_matrix_patch(initial, edited), id=document.id)
    if not edited.fields["titolo"]:
        patch.pop("titolo", None)
    matrices = dict(session.execute(select(Matrix.slug, Matrix.name)).all())
    check = RowValidator(result, index, 1, 1, matrices, "Documento")
    if not edited.fields["titolo"]:
        check.issue("titolo", "required_value", "Titolo obbligatorio")
    if set(edited.funds) - set(FUND_TYPES):
        check.issue("tipo_fondo", "invalid_fund_type", "Scegliere Naturale e/o Antropico.")
    row = check.validate(patch, before=before, operation="modifica", check_links=False)
    references = _references(check, initial, edited)
    if not references:
        check.issue("riferimenti", "missing_link", "Nessun riferimento alla fonte indicato", warning=True)
    after = compose_state(row, before, operation="modifica")
    after["riferimenti"] = references
    row["_references"] = json.dumps(references, ensure_ascii=False)
    row["_state"] = json.dumps(after, ensure_ascii=False)
    raw = patch | ({"riferimenti": edited.references} if references != before["riferimenti"] else {})
    result.rows.append(ValidatedRow(
        1, 1, row, sheet="Documento", original_id=document.id, raw=raw,
        before=before, operation="modifica",
    ))
    finalize_plans(result)
    return result


def describe_changes(changes, index):
    def display(field, value):
        if field == "tipologia_documento":
            return DOCUMENT_KIND_LABELS.get(normalize_document_kind(value))
        if field == "tipo_fondo":
            return " e ".join(fund_type_values(value)).capitalize() or value
        if field == "territori":
            labels = []
            for item in value:
                area = index.by_code.get((item["type"], item["code"]))
                label = index.label(area) if area else item["code"]
                suffix = " (da verificare)" if item["needs_review"] else ""
                labels.append(f"{item['type'].capitalize()} · {label}{suffix}")
            return labels
        if field == "riferimenti":
            return [f"{item['label']} · {REFERENCE_LABELS[item['link_type']]} · {item['target']}" for item in value]
        return value

    return {
        field: {phase: display(field, value) for phase, value in values.items()}
        for field, values in changes.items()
    }
