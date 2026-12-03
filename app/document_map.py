"""Highlight a document's finest territories within their regional context."""
from __future__ import annotations

import json
from functools import cache
from pathlib import Path

from .territory import most_specific_level

GEOMETRY_DIR = Path(__file__).with_name("geometry_data")
MAP_ASPECT_RATIO = 2


@cache
def _shapes(level):
    try:
        return json.loads((GEOMETRY_DIR / f"{level}.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def _view_bounds(shapes):
    left = min(shape["bounds"][0] for shape in shapes)
    top = min(shape["bounds"][1] for shape in shapes)
    right = max(shape["bounds"][2] for shape in shapes)
    bottom = max(shape["bounds"][3] for shape in shapes)
    width = 1.28 * max(right - left, (bottom - top) * MAP_ASPECT_RATIO, 100)
    height = width / MAP_ASPECT_RATIO
    x = (left + right - width) / 2
    y = (top + bottom - height) / 2
    return (x, y, x + width, y + height)


def _context_paths(shapes, frame, excluded):
    x, y, right, bottom = frame
    paths = []
    for code, shape in shapes.items():
        if code in excluded or "year" in shape:
            continue
        left, top, max_x, max_y = shape["bounds"]
        if left < right and max_x > x and top < bottom and max_y > y:
            paths.append(shape["path"])
    return paths


def document_location_map(document):
    associations = document.area_associations
    level = most_specific_level(a.area.area_type for a in associations)
    if level is None:
        return None

    shapes = _shapes(level)
    targets = [a for a in associations if a.area.area_type == level]
    selected = {a.area.code: shapes[a.area.code] for a in targets if a.area.code in shapes}
    missing = [a.area.name for a in targets if a.area.code not in selected]
    if not selected:
        return {"missing": missing}

    region_shapes = _shapes("regione")
    regions = {}
    if level != "regione":
        for association in targets:
            area = association.area
            province = area.parent if level == "comune" else area
            region = province.parent if province is not None else None
            if region and region.area_type == "regione" and region.code in region_shapes:
                regions[region.code] = region.name

    frame = _view_bounds([*selected.values(), *(region_shapes[code] for code in regions)])
    x, y, right, bottom = frame
    context = _context_paths(region_shapes, frame, regions if level != "regione" else selected)
    provinces = _context_paths(_shapes("provincia"), frame, selected) if level != "regione" else []

    return {
        "level": level,
        "view_box": " ".join(f"{value:.2f}" for value in (x, y, right - x, bottom - y)),
        "context": context,
        "regions": [{"code": code, "name": name, "path": region_shapes[code]["path"]}
                    for code, name in sorted(regions.items(), key=lambda item: item[1])],
        "provinces": provinces,
        "areas": [
            {"code": a.area.code, "name": a.area.name, "path": selected[a.area.code]["path"],
             "needs_review": a.needs_review}
            for a in targets if a.area.code in selected
        ],
        "years": sorted({2025} | {shape["year"] for shape in selected.values() if "year" in shape}),
        "missing": missing,
    }
