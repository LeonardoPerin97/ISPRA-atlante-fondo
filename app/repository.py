"""Catalogue queries; compatibility exports for the original V2 callers."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import batched

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from .coverage import area_filter, statistics_for_query
from .database import search_text
from .document_visibility import document_withdrawn
from .document_catalog import BOTH_FUNDS, FUND_TYPES, LEGACY_BOTH_FUNDS, fund_type_values
from .parameter_vocabulary import vocabulary_for_session
from .models import (
    Area, Document, DocumentArea, DocumentMatrix, DocumentParameter, DocumentRedirect,
    DocumentOrigin, Matrix, Parameter,
)
from .serialization import document_payload as document_payload
from .territory import canonicalize_territorial_filters, territory_index
from .vocabularies import (
    FILTER_FIELDS, normalize_filter_values, normalize_matrix_name,
    parameter_search_codes, slugify,
    parse_month as parse_month, split_values as split_values,
    get_or_create_matrix as get_or_create_matrix,
    get_or_create_parameter as get_or_create_parameter,
    sync_parameter_display_names as sync_parameter_display_names,
    filter_options as filter_options, search_municipalities as search_municipalities,
)

_LATIN_ACCENTS = "àáâãäåçèéêëìíîïñòóôõöùúûüýÿ"
_LATIN_ACCENTS += _LATIN_ACCENTS.upper()


def _search_column(session, column):
    if session.get_bind().dialect.name == "sqlite":
        return func.atlante_search_text(column)
    return func.translate(func.lower(column), _LATIN_ACCENTS, search_text(_LATIN_ACCENTS))


@dataclass(slots=True)
class DocumentFilters:
    q: str | None = None
    fund_type: list[str] = field(default_factory=list)
    matrix: list[str] = field(default_factory=list)
    parameter: list[str] = field(default_factory=list)
    municipality: list[str] = field(default_factory=list)
    province: list[str] = field(default_factory=list)
    region: list[str] = field(default_factory=list)
    year_from: int | None = None
    year_to: int | None = None
    sort: str = "year_desc"
    import_sha256: str | None = None

    def __post_init__(self) -> None:
        for field_name in FILTER_FIELDS:
            setattr(
                self,
                field_name,
                normalize_filter_values(getattr(self, field_name)),
            )
        self.fund_type = list(dict.fromkeys(
            kind for value in self.fund_type for kind in (fund_type_values(value) or (value,))
        ))


def get_or_create_area(
    session: Session,
    area_type: str,
    name: str,
    *,
    parent: Area | None = None,
    code: str | None = None,
    parents: Sequence[Area] = (),
) -> Area:
    index = territory_index(session)
    parent_ids = [area.id for area in parents] or ([parent.id] if parent else [])
    area = index.resolve(area_type, code or name, parent_ids)
    if area is None:
        raise ValueError(f"Territorio assente o gerarchia incoerente: {name or code}")
    if code and name:
        named = index.resolve(area_type, name, list(index.ancestors(area)))
        if named is None or named.id != area.id:
            raise ValueError(f"Nome e codice territoriali discordanti: {name} / {code}")
    # The reference determines hierarchy. Document metadata never reparents it.
    return area


def _filtered_document_ids(session: Session, filters: DocumentFilters, *, withdrawn: bool = False):
    canonicalize_territorial_filters(session, filters)
    conditions = [document_withdrawn(session, Document.id).is_(withdrawn)]
    if filters.import_sha256:
        conditions.append(
            select(DocumentOrigin.document_id).where(
                DocumentOrigin.document_id == Document.id,
                DocumentOrigin.batch_sha256 == filters.import_sha256,
            ).exists()
        )
    if filters.q:
        # Ogni parola deve comparire nel documento, anche in campi diversi.
        # Escaping di % e _ per non interpretare l'input come wildcard SQL.
        for term in filters.q.split():
            escaped = (
                search_text(term)
                .replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            if not escaped:
                continue
            query = f"%{escaped}%"

            def contains(column):
                return _search_column(session, column).like(query, escape="\\")

            conditions.append(
                or_(
                    contains(Document.id),
                    contains(Document.title),
                    contains(Document.subtitle),
                    contains(Document.authors),
                    contains(Document.summary),
                    contains(Document.area_description),
                    contains(Document.notes),
                    select(DocumentArea.document_id)
                    .join(Area, Area.id == DocumentArea.area_id)
                    .where(
                        DocumentArea.document_id == Document.id,
                        contains(Area.name),
                    )
                    .exists(),
                    select(DocumentMatrix.document_id)
                    .join(Matrix, Matrix.id == DocumentMatrix.matrix_id)
                    .where(
                        DocumentMatrix.document_id == Document.id,
                        contains(Matrix.name),
                    )
                    .exists(),
                    select(DocumentParameter.document_id)
                    .join(Parameter, Parameter.id == DocumentParameter.parameter_id)
                    .where(
                        DocumentParameter.document_id == Document.id,
                        or_(
                            contains(Parameter.code),
                            contains(Parameter.name),
                        ),
                    )
                    .exists(),
                )
            )

    if filters.fund_type:
        selected_funds = tuple(kind for kind in filters.fund_type if kind in FUND_TYPES)
        fund_values = (*selected_funds, BOTH_FUNDS, LEGACY_BOTH_FUNDS) if selected_funds else ()
        conditions.append(Document.fund_type.in_(fund_values))

    if filters.year_from is not None:
        conditions.append(Document.publication_year >= filters.year_from)
    if filters.year_to is not None:
        conditions.append(Document.publication_year <= filters.year_to)

    matrix_slugs = [slugify(normalize_matrix_name(value)) for value in filters.matrix]
    if filters.parameter:
        vocab = vocabulary_for_session(session)
        filters.parameter = list(dict.fromkeys(
            vocab.resolve(value) or value.strip().upper() for value in filters.parameter
        ))
    parameter_codes = parameter_search_codes(session, filters.parameter)

    if parameter_codes:
        analytical = (
            select(DocumentParameter.document_id)
            .join(Matrix, Matrix.id == DocumentParameter.matrix_id)
            .join(Parameter, Parameter.id == DocumentParameter.parameter_id)
            .where(DocumentParameter.document_id == Document.id)
        )
        if matrix_slugs:
            analytical = analytical.where(Matrix.slug.in_(matrix_slugs))
        analytical = analytical.where(Parameter.code.in_(parameter_codes))
        conditions.append(analytical.exists())
    elif matrix_slugs:
        conditions.append(
            select(DocumentMatrix.document_id)
            .join(Matrix, Matrix.id == DocumentMatrix.matrix_id)
            .where(DocumentMatrix.document_id == Document.id, Matrix.slug.in_(matrix_slugs))
            .exists()
        )

    geography = area_filter(session, filters)
    if geography is not None:
        conditions.append(geography)

    return select(Document.id).where(*conditions)


def search_documents(
    session: Session,
    filters: DocumentFilters,
    *,
    limit: int | None = 50,
    offset: int = 0,
    withdrawn: bool = False,
    total: int | None = None,
) -> tuple[list[Document], int]:
    filtered_ids = _filtered_document_ids(session, filters, withdrawn=withdrawn)
    if total is None:
        total = session.scalar(select(func.count()).select_from(filtered_ids.subquery())) or 0
    statement = _ordered_documents(filtered_ids, filters.sort).limit(limit).offset(offset)
    documents = list(session.scalars(statement).unique().all())
    return documents, int(total)


def document_export_batches(session: Session, filters: DocumentFilters, *, size: int = 250):
    filtered_ids = _filtered_document_ids(session, filters)
    total = session.scalar(select(func.count()).select_from(filtered_ids.subquery()))
    statement = _ordered_documents(filtered_ids, filters.sort).execution_options(yield_per=size)
    return total, session.scalars(statement).partitions()


def _ordered_documents(filtered_ids, sort):
    sort_map = {
        "title_asc": (Document.title.asc(), Document.id.asc()),
        "title_desc": (Document.title.desc(), Document.id.asc()),
        "year_asc": (
            Document.publication_year.asc().nullslast(),
            Document.title.asc(),
            Document.id.asc(),
        ),
        "year_desc": (
            Document.publication_year.desc().nullslast(),
            Document.title.asc(),
            Document.id.asc(),
        ),
        "id_asc": (func.length(Document.id).asc(), Document.id.asc()),
    }

    return _document_query().where(Document.id.in_(filtered_ids)).order_by(
        *sort_map.get(sort, sort_map["year_desc"]),
    )


def _document_query():
    return select(Document).options(
        selectinload(Document.matrix_associations).selectinload(DocumentMatrix.matrix),
        selectinload(Document.matrix_associations)
        .selectinload(DocumentMatrix.parameters)
        .selectinload(DocumentParameter.parameter),
        selectinload(Document.area_associations).selectinload(DocumentArea.area),
        selectinload(Document.links),
    )


def get_document(session: Session, document_id: str, *, include_withdrawn: bool = False) -> Document | None:
    statement = _document_query().where(Document.id == document_id)
    if not include_withdrawn:
        statement = statement.where(document_withdrawn(session, Document.id).is_(False))
    return session.scalar(statement)


def get_documents_by_id(session: Session, identities):
    """Read the same document relationships in batches within SQLite's parameter limit."""
    for batch in batched(sorted(set(identities)), 500):
        statement = _document_query().where(
            Document.id.in_(batch), document_withdrawn(session, Document.id).is_(False),
        )
        yield from session.scalars(statement)


def redirected_document_id(session: Session, document_id: str) -> str | None:
    return session.scalar(select(DocumentRedirect.target_id).where(DocumentRedirect.source_id == document_id))

def statistics(session: Session, filters: DocumentFilters):
    return statistics_for_query(session, _filtered_document_ids(session, filters))
