"""Read and validate the territorial data shipped with the app."""
from __future__ import annotations

import csv
import hashlib
import io
import re
import unicodedata
from dataclasses import dataclass

from .config import PROJECT_DIR

AREA_TYPES = ("regione", "provincia", "comune")
CODE_LENGTH = {"regione": 2, "provincia": 3, "comune": 6}
PARENT_TYPES = {"provincia": "regione", "comune": "provincia"}
REFERENCE_VERSION = "snapshot-allegato"
SEED_DIR = PROJECT_DIR / "seed"


@dataclass(frozen=True)
class TerritoryReference:
    fingerprint: str
    areas: list[dict]
    aliases: list[dict]
    relations: list[dict]


def name_key(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")


def _source_files():
    return [(SEED_DIR / name).read_bytes()
            for name in ("areas.csv", "historical_areas.csv", "area_aliases.csv")]


def _fingerprint(files):
    return hashlib.sha256(b"code-identity-1\0" + b"\0".join(files)).hexdigest()


def reference_fingerprint():
    return _fingerprint(_source_files())


def load_reference() -> TerritoryReference:
    files = _source_files()
    rows, history, aliases = (
        list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))) for raw in files
    )
    areas = {}
    for identity, row in enumerate(rows, 1):
        kind, code = row["area_type"], row["code"]
        if (kind not in CODE_LENGTH or not row["name"].strip()
                or not code.isdigit() or len(code) != CODE_LENGTH[kind]):
            raise ValueError(f"Riferimento territoriale non valido: {row}")
        if (kind, code) in areas:
            raise ValueError(f"Codice duplicato nel riferimento: {kind} {code}")
        areas[kind, code] = _area(identity, row, historical=False)

    relations = []
    for identity, row in enumerate(history, len(rows) + 1):
        kind, code = row["area_type"], row["code"]
        target = areas.get((kind, row["target_code"]))
        if (kind != "provincia" or (kind, code) in areas or not row["name"].strip()
                or not target or target["is_historical"]
                or row["relation_type"] != "partial_overlap" or not row["source"]):
            raise ValueError(f"Riferimento storico non valido: {row}")
        areas[kind, code] = _area(identity, row, historical=True)
        relations.append({
            "source_id": identity, "target_id": target["id"], "relation_type": row["relation_type"],
            "valid_from": int(row["valid_from"]), "valid_to": int(row["valid_to"]), "source": row["source"],
        })

    for row in [*rows, *history]:
        kind, code = row["area_type"], row["code"]
        if kind in PARENT_TYPES:
            parent = areas.get((PARENT_TYPES[kind], row["parent_code"]))
            if parent is None:
                raise ValueError(f"Genitore assente nel riferimento territoriale: {kind} {code}")
            areas[kind, code]["parent_id"] = parent["id"]

    alias_keys = set()
    alias_rows = []
    for row in aliases:
        kind, code = row["area_type"], row["code"]
        if (kind, code) not in areas:
            raise ValueError(f"Alias riferito a un codice assente: {kind} {code}")
        alias = name_key(row["alias"])
        identity = areas[kind, code]["id"]
        key = kind, alias, identity
        if key not in alias_keys:
            alias_keys.add(key)
            alias_rows.append({"area_type": kind, "alias": alias, "area_id": identity})
    ordered_areas = sorted(areas.values(), key=lambda area: AREA_TYPES.index(area["area_type"]))
    return TerritoryReference(_fingerprint(files), ordered_areas, alias_rows, relations)


def _area(identity, row, *, historical):
    return {
        "id": identity, "area_type": row["area_type"], "code": row["code"],
        "name": row["name"], "slug": name_key(row["name"]), "parent_id": None,
        "is_historical": historical,
    }
