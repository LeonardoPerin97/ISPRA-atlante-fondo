"""Serialisation for the catalogue HTTP API."""
from collections import defaultdict
from typing import Any

from .document_catalog import TERRITORY_ROLES, fund_type_values, normalize_document_kind
from .models import Document
from .territory import most_specific_level


def document_payload(document: Document, *, scopes=()) -> dict[str, Any]:
    matrices: dict[str, list[dict]] = defaultdict(list)
    for association in document.matrix_associations:
        for parameter_association in association.parameters:
            matrices[association.matrix.name].append(
                {"code": parameter_association.parameter.code,
                 "label": parameter_association.parameter.name or parameter_association.parameter.code}
            )
        matrices.setdefault(association.matrix.name, [])

    areas: dict[str, list[str]] = defaultdict(list)
    for association in document.area_associations:
        areas[association.area.area_type].append(association.area.name)

    kind = normalize_document_kind(document.document_kind)
    fund_types = fund_type_values(document.fund_type)
    finest = most_specific_level(areas)
    return {
        "id": document.id,
        "title": document.title,
        "document_kind": kind,
        "document_kind_label": document.document_kind_label,
        "territory_role": TERRITORY_ROLES.get(kind, "da_verificare"),
        "coverage_note": (
            "Ogni documento è contato una volta per area, anche nei territori che comprende un suo ambito verificato."
        ),
        "subtitle": document.subtitle,
        "fund_type": " | ".join(fund_types) or None,
        "fund_types": fund_types,
        "publication_year": document.publication_year,
        "authors": document.authors,
        "notes": document.notes,
        "summary": document.summary,
        "area_description": document.area_description,
        "sampling_period": document.sampling_period,
        "area_scopes": list(scopes),
        "matrices": [
            {"name": name, "parameters": sorted({pair["code"] for pair in parameters}),
             "parameter_details": sorted(parameters, key=lambda pair: pair["code"])}
            for name, parameters in sorted(matrices.items())
        ],
        "areas": {area_type: sorted(set(names)) for area_type, names in areas.items()},
        "area_details": [
            {
                "type": association.area.area_type,
                "name": association.area.name,
                "code": association.area.code,
                "historical": association.area.is_historical,
                "source_label": association.source_label or association.area.name,
                "needs_review": association.needs_review,
                "role": "ambito" if association.area.area_type == finest else "contesto",
                "contributes_to_local_coverage": (
                    not association.needs_review and association.area.area_type == finest
                ),
                "resolution_note": association.resolution_note,
            }
            for association in document.area_associations
        ],
        "links": [
            {"label": link.label, "url": link.href, "target": link.target,
             "link_type": link.link_type, "type_label": link.type_label}
            for link in document.links
        ],
    }
