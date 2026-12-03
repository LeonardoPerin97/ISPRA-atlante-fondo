"""Vocabulary normalisation, catalogue options and municipality lookup."""
from __future__ import annotations

import re
import unicodedata
from types import SimpleNamespace
from collections.abc import Sequence
from typing import Any

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session, aliased

from .document_catalog import FUND_TYPES
from .document_visibility import document_withdrawn
from .models import Area, AreaAlias, DocumentParameter, Matrix, Parameter
from .parameter_catalog import BASE_VOCABULARY, display_parameter_label, parameter_filter_label
from .parameter_vocabulary import vocabulary_for_session
from .territory import AmbiguousAreaError, area_input_token, area_input_value, branch_parents, name_key, territory_index

MONTHS = {
    "gen": 1,
    "gennaio": 1,
    "feb": 2,
    "febbraio": 2,
    "mar": 3,
    "marzo": 3,
    "apr": 4,
    "aprile": 4,
    "mag": 5,
    "maggio": 5,
    "giu": 6,
    "giugno": 6,
    "lug": 7,
    "luglio": 7,
    "ago": 8,
    "agosto": 8,
    "set": 9,
    "sett": 9,
    "settembre": 9,
    "ott": 10,
    "ottobre": 10,
    "nov": 11,
    "novembre": 11,
    "dic": 12,
    "dicembre": 12,
}

AREA_TYPES = ("comune", "provincia", "regione")

MATRIX_ALIASES = {
    "suolo": "Suolo e sottosuolo",
    "suoli": "Suolo e sottosuolo",
    "sottosuolo": "Suolo e sottosuolo",
    "suolo e sottosuolo": "Suolo e sottosuolo",
    "acqua sotterranea": "Acque sotterranee",
    "acque sotterranee": "Acque sotterranee",
    "acque": "Acque sotterranee",
    "acque di falda": "Acque sotterranee",
    "roccia": "Rocce",
    "rocce": "Rocce",
    "acque superficiali": "Acque superficiali",
    "sedimenti": "Sedimenti",
    "sedimenti arenili": "Sedimenti",
}
MATRIX_NAMES = tuple(dict.fromkeys(MATRIX_ALIASES.values()))


def slugify(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    without_accents = "".join(
        char for char in normalized if not unicodedata.combining(char)
    )
    return re.sub(r"[^a-z0-9]+", "-", without_accents.lower()).strip("-")


def split_values(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in re.split(r"[;,|]", value) if item.strip()]


FILTER_FIELDS = (
    "fund_type",
    "matrix",
    "parameter",
    "municipality",
    "province",
    "region",
)


def normalize_filter_values(
    values: str | Sequence[str] | None,
) -> list[str]:
    """Accept repeated query parameters and comma-separated values."""

    raw_values = [values] if isinstance(values, str) else (values or [])
    normalized: list[str] = []
    seen: set[str] = set()
    for raw_value in raw_values:
        for value in split_values(raw_value):
            if value not in seen:
                normalized.append(value)
                seen.add(value)
    return normalized


def normalize_matrix_name(value: str) -> str:
    cleaned = slugify(value).replace("-", " ")
    return MATRIX_ALIASES.get(cleaned, value.strip())


def normalize_parameter_code(value: str) -> str:
    return BASE_VOCABULARY.resolve(value) or value.strip().upper()


def parameter_search_codes(session, values):
    if not values:
        return []
    vocab = vocabulary_for_session(session)
    wanted = {vocab.resolve(value) or value.strip().upper() for value in values}
    # Old custom values can remain in a historical catalogue. A newly
    # approved synonym makes them searchable without creating a new entry.
    return sorted(wanted | {
        code for code in session.scalars(select(Parameter.code))
        if (vocab.resolve(code) or code.upper()) in wanted
    })


def parse_month(value: Any) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip().lower().replace(".", "")
    if text.isdigit():
        month = int(text)
        return month if 1 <= month <= 12 else None
    return MONTHS.get(text)


def get_or_create_matrix(session: Session, name: str) -> Matrix:
    canonical_name = normalize_matrix_name(name)
    matrix_slug = slugify(canonical_name)
    matrix = session.scalar(select(Matrix).where(Matrix.slug == matrix_slug))
    if matrix is None:
        matrix = Matrix(name=canonical_name, slug=matrix_slug)
        session.add(matrix)
        session.flush()
    elif normalize_matrix_name(matrix.name).casefold() != canonical_name.casefold():
        raise ValueError(
            f"Chiave della matrice condivisa da nomi diversi: {matrix.name}"
        )
    return matrix


def get_or_create_parameter(session: Session, code: str) -> Parameter:
    vocab = vocabulary_for_session(session)
    normalized_code = vocab.resolve(code)
    if not normalized_code:
        raise ValueError(f"Parametro da verificare: {code}")
    display_name = vocab.terms[normalized_code].display
    parameter = session.scalar(
        select(Parameter).where(Parameter.code == normalized_code)
    )
    if parameter is None:
        parameter = Parameter(code=normalized_code, name=display_name)
        session.add(parameter)
        session.flush()
    elif not parameter.name or parameter.name == parameter.code:
        # Refresh labels created by older versions, while preserving a
        # manually curated label that differs from the canonical code.
        parameter.name = display_name
    return parameter


def sync_parameter_display_names(session: Session) -> None:
    """Backfill labels for parameters imported before display names existed."""
    for parameter in session.scalars(select(Parameter)).all():
        if not parameter.name or parameter.name == parameter.code:
            parameter.name = display_parameter_label(parameter.code)


def filter_options(
    session: Session,
    *,
    include_municipalities: bool = True,
    selected_municipalities: Sequence[str] = (),
) -> dict[str, Any]:
    matrices = [SimpleNamespace(name=name, slug=slugify(name)) for name in MATRIX_NAMES]
    vocab = vocabulary_for_session(session)
    by_code = {}
    visible_use = select(DocumentParameter.parameter_id).where(
        DocumentParameter.parameter_id == Parameter.id,
        document_withdrawn(session, DocumentParameter.document_id).is_(False),
    ).exists()
    for parameter in session.scalars(select(Parameter).where(visible_use).order_by(Parameter.code)):
        code = vocab.resolve(parameter.code) or parameter.code
        term = vocab.terms.get(code)
        by_code[code] = SimpleNamespace(
            code=code, name=term.display if term else parameter.name,
            display_label=parameter_filter_label(code, term.label if term else parameter.name),
        )
    parameters = [by_code[code] for code in sorted(by_code)]
    areas: dict[str, list[Area]] = {}
    index = territory_index(session)
    for area_type in AREA_TYPES:
        areas[area_type] = sorted(
            (area for area in index.by_id.values() if area.area_type == area_type
             and (area_type != "comune" or include_municipalities
                  or area.code in selected_municipalities)),
            key=lambda area: (area.name, area.code),
        )
        for area in areas[area_type]:
            area.display_label = index.label(area)
            parent = index.by_id.get(area.parent_id)
            area.parent_code = parent.code if parent else None
            region = next(
                (index.by_id[i] for i in index.ancestors(area) if index.by_id[i].area_type == "regione"),
                None,
            )
            area.region_code = region.code if region else None
    return {
        "matrices": matrices,
        "parameters": parameters,
        "areas": areas,
        "fund_types": FUND_TYPES,
    }


def search_municipalities(
    session: Session, query: str = "", *, limit: int = 50, offset: int = 0,
    regions=(), provinces=(),
) -> dict[str, Any]:
    """Bounded, accent-insensitive lookup without loading the territory index."""
    parent = aliased(Area)
    region = aliased(Area)
    homonyms = (
        select(Area.slug, func.count(Area.id).label("count"))
        .where(Area.area_type == "comune")
        .group_by(Area.slug)
        .subquery()
    )
    statement = (
        select(Area, parent.name, parent.code, region.code, homonyms.c.count)
        .outerjoin(parent, parent.id == Area.parent_id)
        .outerjoin(region, region.id == parent.parent_id)
        .join(homonyms, homonyms.c.slug == Area.slug)
        .where(Area.area_type == "comune")
    )
    if regions:
        statement = statement.where(region.code.in_(regions))
    if provinces:
        statement = statement.where(parent.code.in_(provinces))
    # Each word can match the municipality, its province or its code.
    # Normalized slugs are already part of the territorial reference.
    aliases = (
        session.execute(
            select(AreaAlias.area_id, AreaAlias.alias).where(
                AreaAlias.area_type == "comune"
            )
        ).all()
        if query.strip()
        else []
    )
    for term in query.strip().split():
        key = name_key(term)
        if not key:
            statement = statement.where(Area.id == -1)
            break
        statement = statement.where(
            or_(
                Area.slug.contains(key, autoescape=True),
                Area.code.contains(key, autoescape=True),
                parent.slug.contains(key, autoescape=True),
                parent.code == key,
                Area.id.in_(
                    [identity for identity, alias in aliases if key in name_key(alias)]
                ),
            )
        )
    total = session.scalar(select(func.count()).select_from(statement.subquery())) or 0
    if query_key := name_key(query):
        rank = case(
            (or_(Area.slug == query_key, Area.code == query_key), 0),
            (Area.slug.startswith(query_key, autoescape=True), 1),
            else_=2,
        )
        statement = statement.order_by(rank)
    rows = session.execute(statement.order_by(Area.name, Area.code).limit(limit).offset(offset)).all()
    items = []
    for area, parent_name, parent_code, region_code, homonym_count in rows:
        label = (
            f"{area.name} ({parent_name}, {area.code})"
            if homonym_count > 1
            else area.name
        )
        items.append(
            {
                "code": area.code,
                "name": area.name,
                "label": label,
                "parent_code": parent_code,
                "region_code": region_code,
                "province": parent_name,
                "historical": area.is_historical,
            }
        )
    return {"items": items, "total": int(total), "limit": limit, "offset": offset}


def suggest_areas(session, kind, query, *, regions="", provinces="", limit=15):
    """Use the editor's actual hierarchy rules to narrow suggestions."""
    index = territory_index(session)

    def resolve(level, raw, parents=()):
        return [
            index.resolve(level, area_input_token(index, level, token), parents)
            for token in split_values(raw)
        ]

    try:
        region_areas = resolve("regione", regions) if kind != "regione" else []
        region_ids = [area.id for area in region_areas if area]
        province_areas = resolve("provincia", provinces, region_ids) if kind == "comune" else []
    except (AmbiguousAreaError, ValueError):
        return {"items": [], "scope_incomplete": True}
    if None in region_areas or None in province_areas:
        return {"items": [], "scope_incomplete": True}
    parents = region_ids
    if kind == "comune":
        parents = branch_parents(index, region_ids, [area.id for area in province_areas])

    terms = [name_key(word) for word in query.split() if name_key(word)]
    matches = None
    for term in terms:
        matched = {
            identity for (area_type, label), identities in index.by_name.items()
            if area_type == kind and term in label for identity in identities
        }
        matched.update(area.id for (level, code), area in index.by_code.items() if level == kind and term in code)
        matches = matched if matches is None else (matches & matched)
    areas = (area for (level, _), area in index.by_code.items()
             if level == kind and (matches is None or area.id in matches)
             and (not parents or index.compatible(area, parents)))
    normalized = name_key(query)
    ranked = sorted(areas, key=lambda a: (
        name_key(a.name) != normalized and a.code != normalized,
        not name_key(a.name).startswith(normalized), a.name, a.code,
    ))
    items = []
    for area in ranked[:limit]:
        parent = index.by_id.get(area.parent_id)
        label = f"{area.name} · {parent.name}" if parent else area.name
        if parent and len(index.exact_matches(kind, area.name)) > 1:
            label += f" ({area.code})"
        if parents and index.uses_historical_overlap(area, parents):
            label += " · ambito storico da verificare"
        items.append({"label": label, "value": area_input_value(index, area)})
    return {"items": items, "scope_incomplete": False}
