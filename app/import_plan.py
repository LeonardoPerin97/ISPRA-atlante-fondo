"""Document snapshots used by the import preview, guarded writes and export."""
from __future__ import annotations

import hashlib
import json

from sqlalchemy import select

from .document_visibility import document_withdrawn
from .document_catalog import normalize_document_kind, normalize_fund_type
from .models import Document, DocumentRedirect, ImportBatch
from .repository import get_document, get_documents_by_id
from .template_contract import MATRIX_FIELDS, matrix_positions
from .territory import area_input_value
from .vocabularies import normalize_matrix_name, slugify, split_values

CLEAR = "[SVUOTA]"
OPERATIONS = ("inserisci", "modifica", "sostituisci")
SCALARS = {
    "titolo": "title",
    "tipologia_documento": "document_kind",
    "sottotitolo": "subtitle",
    "tipo_fondo": "fund_type",
    "anno": "publication_year",
    "autore": "authors",
    "note": "notes",
    "sintesi": "summary",
    "area_descrizione": "area_description",
    "periodo_campionamento": "sampling_period",
}
AREA_LEVELS = ("regione", "provincia", "comune")
AREA_FIELDS = {f"area_{kind}" for kind in AREA_LEVELS}
REFERENCE_FIELDS = {
    "link_pdf": "pdf", "link_pubblicazione": "pagina_pubblicazione",
    "riferimento_archivio": "archivio_interno",
}

CLEARABLE_FIELDS = ((SCALARS.keys() - {"titolo"}) | AREA_FIELDS | REFERENCE_FIELDS.keys()
                    | {"link_documento"} | {field for field in MATRIX_FIELDS if field.startswith("parametri_")})


def digest(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    ).encode()).hexdigest()


def sort_areas(items):
    return sorted(items, key=lambda area: (area["type"], area["code"]))


def sort_references(items):
    priority = {value: i for i, value in enumerate(REFERENCE_FIELDS.values())}
    return sorted(items, key=lambda ref: (priority[ref["link_type"]], ref["target"], ref["label"]))


def snapshot(document):
    if document is None:
        return None
    scalars = {key: str(getattr(document, attr) or "") for key, attr in SCALARS.items()}
    scalars["tipologia_documento"] = normalize_document_kind(document.document_kind) or ""
    scalars["tipo_fondo"] = normalize_fund_type(document.fund_type) or ""
    return scalars | {
        "territori": sort_areas([
            {"type": assoc.area.area_type, "code": assoc.area.code,
             "source_label": assoc.source_label or assoc.area.name,
             "needs_review": assoc.needs_review,
             "resolution_note": assoc.resolution_note}
            for assoc in document.area_associations
        ]),
        "matrici": {
            assoc.matrix.name: sorted(pair.parameter.code for pair in assoc.parameters)
            for assoc in document.matrix_associations
        },
        "riferimenti": sort_references([
            {"link_type": ref.link_type, "target": ref.target, "label": ref.label}
            for ref in document.links
        ]),
    }


def area_inputs(state, index):
    items = state["territori"]
    return {
        f"area_{kind}": " | ".join(
            area_input_value(index, index.by_code[kind, area["code"]])
            for area in items if area["type"] == kind
        )
        for kind in AREA_LEVELS
    }


def has_catalogue_region(areas, index):
    """Accept a declared region or an ancestor of a recognized territory."""
    for item in areas:
        area = index.by_code.get((item["type"], item["code"]))
        if area is None:
            continue
        if area.area_type == "regione" or any(
            index.by_id[parent].area_type == "regione" for parent in index.ancestors(area)
        ):
            return True
    return False


def compose_state(row, before=None, *, operation="inserisci"):
    """Compose only the associations the file actually changes."""
    previous = before or {}
    patch = operation == "modifica"
    supplied = set(json.loads(row.get("_supplied", "[]")))
    previous_matrices = previous.get("matrici", {})
    matrices = dict(previous_matrices) if patch else {}
    if "rimuovi_matrici" in supplied:
        remove = {slugify(normalize_matrix_name(name)) for name in split_values(row["rimuovi_matrici"])}
        matrices = {name: codes for name, codes in matrices.items() if slugify(name) not in remove}
    supplied_parameters = set()
    for i in matrix_positions(row):
        name = row.get(f"matrice_{i}", "")
        if not name:
            continue
        name = next((n for n in previous_matrices if slugify(n) == slugify(name)), name)
        if patch and f"parametri_matrice_{i}" not in supplied:
            matrices.setdefault(name, previous_matrices.get(name, []))
            continue
        proposed = split_values(row[f"parametri_matrice_{i}"])
        if name in supplied_parameters:
            proposed = [*matrices[name], *proposed]
        supplied_parameters.add(name)
        matrices[name] = sorted(set(proposed))

    areas = previous.get("territori", []) if "_areas" not in row else json.loads(row["_areas"])
    if patch and "_areas" in row:
        old_areas = {(area["type"], area["code"]): area for area in previous.get("territori", [])}
        for area in areas:
            key = area["type"], area["code"]
            if old := old_areas.get(key):
                area["source_label"] = old["source_label"]
                if f"area_{area['type']}" not in supplied and old["needs_review"]:
                    area["needs_review"] = True
                    area["resolution_note"] = old["resolution_note"]
    refs = json.loads(row.get("_references", "[]"))
    if patch and "link_documento" not in supplied:
        touched = {kind for col, kind in REFERENCE_FIELDS.items() if col in supplied}
        refs.extend(ref for ref in previous.get("riferimenti", []) if ref["link_type"] not in touched)

    return {
        **{key: row[key] for key in SCALARS},
        "territori": sort_areas(areas),
        "matrici": matrices,
        "riferimenti": sort_references(refs),
    }


def difference(before, after):
    previous = before or {}
    return {
        key: {"prima": previous.get(key), "dopo": value}
        for key, value in after.items() if value != previous.get(key)
    }


class CataloguePreview:
    def __init__(self, session, batch_sha256):
        self.session = session
        self.identities = set()
        self.withdrawn = set()
        self.redirects = {}
        self.repeated = False
        if session is None:
            return
        for identity, withdrawn in session.execute(select(Document.id, document_withdrawn(session, Document.id))):
            (self.withdrawn if withdrawn else self.identities).add(identity)
        self.redirects = dict(session.execute(select(
            DocumentRedirect.source_id, DocumentRedirect.target_id,
        )).all())
        if batch_sha256 is not None:
            self.repeated = session.get(ImportBatch, batch_sha256) is not None

    def before(self, identity):
        if identity in self.identities:
            return snapshot(get_document(self.session, identity))
        return None

    def before_many(self, identities):
        active = self.identities.intersection(identities)
        return {document.id: snapshot(document) for document in get_documents_by_id(self.session, active)}
