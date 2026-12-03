"""Distinguish changes in content from routine input normalisation."""
from unicodedata import normalize

from .document_catalog import DocumentKindError, normalize_document_kind, normalize_fund_type
from .import_plan import AREA_FIELDS, CLEAR, REFERENCE_FIELDS
from .vocabularies import normalize_matrix_name, normalize_parameter_code, split_values


def _text(value):
    return " ".join(normalize("NFC", value).split())


def _cell_content(field, value):
    value = value or ""
    if value.strip().upper() == CLEAR:
        return CLEAR  # In updates an empty cell preserves the saved value.
    if field in AREA_FIELDS:
        return frozenset(_text(item).casefold() for item in split_values(value))
    if field.startswith("parametri_matrice_"):
        return frozenset(normalize_parameter_code(_text(item)) for item in split_values(value))
    if field.startswith("matrice_"):
        return normalize_matrix_name(_text(value))
    if field == "tipo_fondo":
        return normalize_fund_type(value) or ""
    if field == "tipologia_documento":
        try:
            return normalize_document_kind(value) or ""
        except DocumentKindError:
            pass
    if field == "rimuovi_matrici":
        return frozenset(normalize_matrix_name(item) for item in split_values(value))
    if field == "etichette_link":
        return tuple(_text(item) for item in split_values(value))
    if field in REFERENCE_FIELDS or field == "link_documento":
        # The validator accepts commas inside a URL.
        return tuple(_text(item) for item in value.split("|") if item.strip())
    return _text(value)


def effective_corrections(entries):
    result = []
    for entry in entries:
        if entry.get("stato") == "automatica" and entry.get("regola") in {
            "separazione_territori_esatti", "parametri_registrati",
        }:
            continue
        changes = [
            change for change in entry.get("modifiche", ())
            if _cell_content(change["campo"], change.get("prima", change.get("originale")))
            != _cell_content(change["campo"], change.get("dopo"))
        ]
        if changes:
            result.append({**entry, "modifiche": changes})
    return result


def document_content(field, value):
    """Compare archived snapshots without counting display labels as territory edits."""
    if field == "territori":
        return frozenset((area["type"], area["code"], area["needs_review"]) for area in (value or ()))
    if isinstance(value, str):
        return _text(value)
    return value
