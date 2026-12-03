"""Resolve territories by code, keeping homonyms and historical units distinct."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Area, AreaAlias, AreaRelation
from .territory_reference import AREA_TYPES, CODE_LENGTH, TerritoryReference, load_reference, name_key


class AmbiguousAreaError(ValueError):
    """A label identifies multiple territories; a code/context is required."""


class TerritoryIndex:
    def __init__(self, session: Session):
        self._build(
            session.scalars(select(Area)),
            session.scalars(select(AreaAlias)),
            session.scalars(select(AreaRelation)),
        )

    @classmethod
    def from_reference(cls, reference: TerritoryReference | None = None) -> "TerritoryIndex":
        """Use the bundled territorial data without opening a database."""
        reference = reference or load_reference()
        index = cls.__new__(cls)
        index._build(
            (Area(**row) for row in reference.areas),
            (AreaAlias(**row) for row in reference.aliases),
            (AreaRelation(**row) for row in reference.relations),
        )
        return index

    def _build(self, areas, aliases, relations):
        self.by_id = {area.id: area for area in areas}
        self.children: dict[int, set[int]] = defaultdict(set)
        self._descendants: dict[int, set[int]] = {}
        for area in self.by_id.values():
            if area.parent_id is not None:
                self.children[area.parent_id].add(area.id)
        self.by_code = {
            (area.area_type, area.code): area for area in self.by_id.values()
        }
        self.by_name: dict[tuple[str, str], set[int]] = defaultdict(set)
        self.related: dict[int, set[int]] = defaultdict(set)
        for area in self.by_id.values():
            self.by_name[area.area_type, name_key(area.name)].add(area.id)
        for alias in aliases:
            self.by_name[alias.area_type, name_key(alias.alias)].add(alias.area_id)
        for relation in relations:
            # Partial overlap permits co-declaration, with a review flag. It
            # never proves historical membership or creates implied coverage.
            if relation.relation_type == "partial_overlap":
                self.related[relation.source_id].add(relation.target_id)

    def ancestors(self, area: Area) -> set[int]:
        found = set()
        current = area.parent_id
        while current is not None:
            if current in found or current == area.id:
                raise ValueError("Ciclo nella gerarchia territoriale")
            found.add(current)
            parent = self.by_id.get(current)
            if parent is None:
                raise ValueError(f"Genitore territoriale assente: {current}")
            current = parent.parent_id
        return found

    def descendants(self, identity: int) -> set[int]:
        if identity not in self._descendants:
            found = set()
            stack = list(self.children.get(identity, ()))
            while stack:
                child = stack.pop()
                if child not in found:
                    found.add(child)
                    stack.extend(self.children.get(child, ()))
            self._descendants[identity] = found
        return self._descendants[identity]

    def compatible(self, area: Area, parents: Sequence[int]) -> bool:
        ancestors = self.ancestors(area)
        return any(
            parent in ancestors or bool(self.related.get(parent, set()) & ancestors)
            for parent in parents
        )

    def uses_historical_overlap(self, area: Area, parents: Sequence[int]) -> bool:
        ancestors = self.ancestors(area)
        return not bool(ancestors & set(parents)) and any(
            self.related.get(parent, set()) & ancestors for parent in parents
        )

    def label(self, area: Area) -> str:
        homonyms = self.by_name[area.area_type, name_key(area.name)]
        if len(homonyms) > 1:
            parent = self.by_id.get(area.parent_id)
            context = f"{parent.name}, " if parent else ""
            return f"{area.name} ({context}{area.code})"
        return area.name

    def exact_matches(self, area_type: str, value: str) -> list[Area]:
        """Look up a code or a registered name, independently of the selected branch."""
        raw = area_input_token(self, area_type, value.strip())
        code = raw.zfill(CODE_LENGTH[area_type]) if raw.isdigit() else raw.upper()
        coded = self.by_code.get((area_type, code))
        if coded is not None:
            return [coded]
        return sorted(
            (self.by_id[i] for i in self.by_name.get((area_type, name_key(raw)), ())),
            key=lambda area: area.code,
        )

    def resolve(
        self,
        area_type: str,
        value: str,
        parents: Sequence[int] = (),
        *,
        validate_code_parent: bool = True,
    ) -> Area | None:
        if area_type not in CODE_LENGTH:
            raise ValueError(f"Tipo territoriale non valido: {area_type}")
        raw = area_input_token(self, area_type, value.strip())
        code = raw.zfill(CODE_LENGTH[area_type]) if raw.isdigit() else raw.upper()
        coded = self.by_code.get((area_type, code))
        if coded is not None:
            if parents and validate_code_parent and not self.compatible(coded, parents):
                raise ValueError(
                    f"Gerarchia incoerente per {coded.name} ({coded.code})"
                )
            return coded
        candidates = self.exact_matches(area_type, raw)
        if parents:
            candidates = [area for area in candidates if self.compatible(area, parents)]
        if len(candidates) > 1:
            choices = "; ".join(
                self.label(a) for a in sorted(candidates, key=lambda a: a.code)
            )
            raise AmbiguousAreaError(
                f"Territorio ambiguo: {value}. Specificare il codice o un territorio "
                f"superiore coerente. Corrispondenze: {choices}"
            )
        return candidates[0] if candidates else None


def territory_index(session: Session) -> TerritoryIndex:
    key = "atlante_territory_index"
    if key not in session.info:
        session.info[key] = TerritoryIndex(session)
    return session.info[key]


def area_input_value(index, area):
    """Keep selected homonyms editable as names with a stable code."""
    matches = index.exact_matches(area.area_type, area.name)
    return area.name if matches == [area] else f"{area.name} ({area.code})"


def area_input_token(index, kind, value):
    match = re.fullmatch(r"(.+)\s+\((\d+)\)", value)
    if match and (area := index.by_code.get((kind, match[2]))):
        if area.id in index.by_name.get((kind, name_key(match[1])), ()):
            return area.code
    return value


def branch_parents(index, regions, provinces):
    """For communes, use declared provinces plus regions with no such province."""
    return [*provinces, *(region for region in regions if not any(
        region in index.ancestors(index.by_id[province]) for province in provinces
    ))]


def most_specific_level(levels):
    declared = set(levels)
    return next((level for level in reversed(AREA_TYPES) if level in declared), None)


def canonicalize_territorial_filters(session: Session, filters) -> None:
    """Keep old unambiguous name URLs usable; new selections use stable codes."""
    index = territory_index(session)
    selected: dict[str, list[int]] = {}
    for area_type, field in (
        ("regione", "region"),
        ("provincia", "province"),
        ("comune", "municipality"),
    ):
        parents = (
            branch_parents(index, selected.get("region", []), selected.get("province", []))
            if area_type == "comune"
            else selected.get("region", [])
            if area_type == "provincia"
            else []
        )
        codes = []
        selected[field] = []
        for value in getattr(filters, field):
            area = index.resolve(area_type, value, parents, validate_code_parent=False)
            # Preserve unknown values so the filter returns no matches instead
            # of silently disappearing.
            codes.append(area.code if area else value)
            if area:
                selected[field].append(area.id)
        setattr(filters, field, list(dict.fromkeys(codes)))
