"""One territorial scope rule for search, badges and cartographic counts."""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from .document_catalog import (
    DOCUMENT_KINDS, DOCUMENT_KIND_LABELS, FUND_TYPES, fund_type_values,
    normalize_document_kind,
)
from .models import Area, Document, DocumentArea, DocumentMatrix, Matrix
from .territory import AREA_TYPES, most_specific_level, territory_index

SCOPE_LABELS = {
    "regione": "Regione",
    "provincia": "Provincia",
    "comune": "Comune",
}


def selected_scope_ids(index, filters):
    """OR within a level, intersection down a single administrative branch."""
    if not filters:
        return None
    selected = None
    for level, field in (("regione", "region"), ("provincia", "province"),
                         ("comune", "municipality")):
        values = getattr(filters, field)
        if not values:
            continue
        current = {index.by_code[level, code].id for code in values
                   if (level, code) in index.by_code}
        if selected is not None:
            current = {identity for identity in current
                       if index.ancestors(index.by_id[identity]) & selected}
        selected = current
    return selected


def _has_areas(identities, *, verified=False):
    statement = select(DocumentArea.document_id).where(
        DocumentArea.document_id == Document.id, DocumentArea.area_id.in_(identities)
    )
    if verified:
        statement = statement.where(DocumentArea.needs_review.is_(False))
    return statement.exists()


def area_filter(session, filters):
    index = territory_index(session)
    selected = selected_scope_ids(index, filters)
    if selected is None:
        return None
    direct, ancestors = set(selected), set()
    for identity in selected:
        direct.update(index.descendants(identity))
        ancestors.update(index.ancestors(index.by_id[identity]))
    inherited = []
    for i, level in enumerate(AREA_TYPES[:-1]):
        candidates = {identity for identity in ancestors - direct
                      if index.by_id[identity].area_type == level}
        if candidates:
            finer = select(DocumentArea.document_id).join(Area).where(
                DocumentArea.document_id == Document.id, Area.area_type.in_(AREA_TYPES[i + 1:]),
            ).exists()
            inherited.append(and_(_has_areas(candidates, verified=True), ~finer))
    return or_(_has_areas(direct), *inherited)


def result_scopes(session, documents, filters=None):
    index = territory_index(session)
    selected = selected_scope_ids(index, filters)
    rows = {}
    for document in documents:
        scopes = []
        identities = {a.area_id for a in document.area_associations}
        finest = most_specific_level(a.area.area_type for a in document.area_associations)
        for association in document.area_associations:
            area = association.area
            identity = area.id
            is_scope = area.area_type == finest
            inherited = (
                selected is not None and is_scope and not association.needs_review
                and bool(selected & index.descendants(identity))
            )
            if selected is not None and not inherited and not (
                identity in selected or selected & index.ancestors(area)
            ):
                continue
            if identities & index.descendants(identity):
                continue  # The detail still shows the administrative context.
            scopes.append({"type": area.area_type, "code": area.code, "name": area.name,
                           "label": SCOPE_LABELS[area.area_type], "inherited": inherited,
                           "role": "ambito" if is_scope else "contesto",
                           "needs_review": association.needs_review})
        rows[document.id] = sorted(scopes, key=lambda s: (s["inherited"], s["type"], s["name"]))
    return rows


def result_region_names(index, scopes):
    """List each region once, including ancestors of provinces and municipalities."""
    result = {}
    for document_id, areas in scopes.items():
        identities = set()
        for scope in areas:
            area = index.by_code[scope["type"], scope["code"]]
            identities.add(area.id)
            identities.update(index.ancestors(area))
        result[document_id] = sorted(
            index.label(index.by_id[identity]) for identity in identities
            if index.by_id[identity].area_type == "regione"
        )
    return result


def _hierarchical_area_counts(session: Session, id_select):
    index = territory_index(session)
    counts = {level: {} for level in AREA_TYPES}
    direct = defaultdict(set)
    inheritable = defaultdict(set)
    by_document = defaultdict(list)
    rows = session.execute(
        select(DocumentArea.document_id, DocumentArea.area_id, DocumentArea.needs_review)
        .where(DocumentArea.document_id.in_(id_select))
    )
    for document_id, area_id, pending in rows:
        by_document[document_id].append((area_id, pending))
        direct[area_id].add(document_id)
        for ancestor in index.ancestors(index.by_id[area_id]):
            direct[ancestor].add(document_id)
    for document_id, areas in by_document.items():
        finest = most_specific_level(index.by_id[aid].area_type for aid, _ in areas)
        for area_id, pending in areas:
            if not pending and index.by_id[area_id].area_type == finest:
                inheritable[area_id].add(document_id)

    counted_documents = {level: set() for level in AREA_TYPES}
    inherited_by_parent = {None: set()}
    counted_parents = {level: set() for level in AREA_TYPES}
    for area in index.by_id.values():
        parent, level = area.parent_id, area.area_type
        if parent not in inherited_by_parent:
            inherited_by_parent[parent] = set().union(
                *(inheritable.get(ancestor, ()) for ancestor in index.ancestors(area))
            )
        own = direct.get(area.id, frozenset())
        inherited = inherited_by_parent[parent]
        inherited_only = len(inherited) - len(own & inherited)
        if own or inherited_only:
            counts[level][area.id] = {
                "count": len(own) + inherited_only,
                "direct": len(own),
                "inherited": inherited_only,
            }
            counted_documents[level].update(own)
            if parent not in counted_parents[level]:
                counted_documents[level].update(inherited)
                counted_parents[level].add(parent)
    return counts, {
        "rule": "all_documents_by_territorial_scope",
        "counted_documents": len(set().union(*counted_documents.values())),
        "counted_documents_by_level": {
            level: len(documents) for level, documents in counted_documents.items()
        },
    }


def statistics_for_query(session: Session, ids) -> dict[str, Any]:
    filtered_ids = ids.subquery()
    id_select = select(filtered_ids.c.id)

    total = session.scalar(select(func.count()).select_from(filtered_ids)) or 0

    fund_rows = session.execute(
        select(Document.fund_type, func.count())
        .where(Document.id.in_(id_select))
        .group_by(Document.fund_type)
        .order_by(Document.fund_type)
    )
    fund_counts = Counter()
    for value, count in fund_rows:
        for fund in fund_type_values(value):
            fund_counts[fund] += count

    matrix_rows = session.execute(
        select(Matrix.name, func.count(func.distinct(Document.id)))
        .select_from(Document)
        .join(DocumentMatrix, DocumentMatrix.document_id == Document.id)
        .join(Matrix, Matrix.id == DocumentMatrix.matrix_id)
        .where(Document.id.in_(id_select))
        .group_by(Matrix.name)
        .order_by(Matrix.name)
    ).all()

    kind_rows = Counter()
    for kind, count in session.execute(
        select(Document.document_kind, func.count())
        .where(Document.id.in_(id_select))
        .group_by(Document.document_kind)
    ):
        if normalized := normalize_document_kind(kind):
            kind_rows[normalized] += count
    hierarchical_counts, coverage = _hierarchical_area_counts(session, id_select)
    areas_by_id = territory_index(session).by_id

    def area_rows(area_type: str):
        rows = [
            {
                "label": areas_by_id[area_id].name,
                "code": areas_by_id[area_id].code,
                "historical": areas_by_id[area_id].is_historical,
                **counts,
            }
            for area_id, counts in hierarchical_counts[area_type].items()
        ]
        return sorted(rows, key=lambda row: (-row["count"], row["label"], row["code"]))

    area_counts = {level: area_rows(level) for level in AREA_TYPES}

    year_rows = session.execute(
        select(Document.publication_year, func.count())
        .where(
            Document.id.in_(id_select),
            Document.publication_year.is_not(None),
        )
        .group_by(Document.publication_year)
        .order_by(Document.publication_year)
    ).all()

    return {
        "total": int(total),
        "document_kinds": [
            {
                "code": kind,
                "label": DOCUMENT_KIND_LABELS[kind],
                "count": int(kind_rows.get(kind, 0)),
            }
            for kind in DOCUMENT_KINDS
        ],
        "territorial_coverage": coverage,
        "fund_types": [
            {"label": kind, "count": fund_counts[kind]}
            for kind in FUND_TYPES if fund_counts[kind]
        ],
        "matrices": [
            {"label": label, "count": int(count)} for label, count in matrix_rows
        ],
        "regions": [
            {"label": row["label"], "count": row["count"]} for row in area_counts["regione"]
        ],
        "area_counts": area_counts,
        "years": [{"label": year, "count": int(count)} for year, count in year_rows],
    }
