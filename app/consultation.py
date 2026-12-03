"""HTML routes and view models for the catalogue, dashboard and document pages."""
from __future__ import annotations

from collections import OrderedDict
from math import ceil
from threading import Lock
from urllib.parse import urlencode

from fastapi import HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select

from .coverage import result_region_names, result_scopes
from .database import read_only_catalogue, validation_generation
from .document_map import document_location_map
from .document_visibility import document_withdrawn, latest_visibility_event
from .export_catalog import export_search_results
from .import_history import document_import_origins, local_time
from .models import DocumentOrigin, ImportBatch
from .repository import (
    DocumentFilters,
    filter_options,
    get_document,
    redirected_document_id,
    search_documents,
    statistics,
)
from .search_filters import (
    FILTER_QUERY_FIELDS, BaseSearchFilters, SearchFilters, apply_search_years,
    decode_return_query, encode_return_query,
)
from .territory import territory_index
from .vocabularies import normalize_matrix_name, search_municipalities

MAP_FIELDS = {"regione": "region", "provincia": "province"}
DEFAULT_RESULTS_PAGE_SIZE = 10
MAX_RESULTS_PAGE_SIZE = 200
MATRIX_COLOR_CLASSES = {
    "Suolo e sottosuolo": "matrix-soil",
    "Acque sotterranee": "matrix-water",
    "Rocce": "matrix-rock",
    "Acque superficiali": "matrix-surface-water",
    "Sedimenti": "matrix-sediment",
}


def matrix_color_class(name):
    return MATRIX_COLOR_CLASSES.get(normalize_matrix_name(name), "matrix-other")


def _filter_query_pairs(filters: DocumentFilters, *, page_size=DEFAULT_RESULTS_PAGE_SIZE) -> list[tuple[str, str | int]]:
    """Build repeated query parameters for the dashboard and pagination."""

    pairs: list[tuple[str, str | int]] = []
    if filters.q:
        pairs.append(("q", filters.q))
    if filters.import_sha256:
        pairs.append(("importazione", filters.import_sha256))
    for field_name in FILTER_QUERY_FIELDS:
        pairs.extend((field_name, value) for value in getattr(filters, field_name))
    if filters.year_from is not None:
        pairs.append(("year_from", filters.year_from))
    if filters.year_to is not None:
        pairs.append(("year_to", filters.year_to))
    if filters.sort:
        pairs.append(("sort", filters.sort))
    if page_size != DEFAULT_RESULTS_PAGE_SIZE:
        pairs.append(("page_size", page_size))
    return pairs


def _remove_filter_url(
    pairs: list[tuple[str, str | int]],
    field_name: str,
    value: str | int | None = None,
) -> str:
    """Return a dashboard URL with one selected value removed."""

    filtered_pairs: list[tuple[str, str | int]] = []
    removed = False
    for key, current_value in pairs:
        same_value = value is None or str(current_value) == str(value)
        if key == field_name and same_value and not removed:
            removed = True
            continue
        filtered_pairs.append((key, current_value))
    query_string = urlencode(filtered_pairs, doseq=True)
    return f"/?{query_string}" if query_string else "/"


def _option_label(options: list, value: str) -> str:
    """Resolve a selected slug/code to a human-readable label."""

    for option in options:
        if getattr(option, "slug", None) == value:
            return getattr(option, "display_label", option.name)
        if getattr(option, "name", None) == value:
            return getattr(option, "display_label", option.name)
        if getattr(option, "code", None) == value:
            return getattr(option, "display_label", option.name or option.code)
    return value


def build_active_filter_items(
    filters: DocumentFilters,
    options: dict,
    import_filename: str | None = None,
    *,
    page_size: int = DEFAULT_RESULTS_PAGE_SIZE,
) -> list[dict[str, str]]:
    """Prepare labels and remove links for the active filter chips."""

    items: list[dict[str, str]] = []
    pairs = _filter_query_pairs(filters, page_size=page_size)

    if filters.q:
        items.append(
            {
                "label": f"Parola chiave: {filters.q}",
                "remove_url": _remove_filter_url(pairs, "q"),
            }
        )

    if filters.import_sha256:
        items.append({
            "label": f"Importazione · {import_filename or filters.import_sha256[:12]}",
            "remove_url": _remove_filter_url(pairs, "importazione"),
        })

    option_groups = {
        "fund_type": list(options["fund_types"]),
        "matrix": list(options["matrices"]),
        "parameter": list(options["parameters"]),
        "region": list(options["areas"]["regione"]),
        "province": list(options["areas"]["provincia"]),
        "municipality": list(options["areas"]["comune"]),
    }
    prefixes = {
        "fund_type": "Tipo di fondo",
        "matrix": "Matrice",
        "parameter": "Parametro",
        "region": "Regione",
        "province": "Provincia",
        "municipality": "Comune",
    }

    for field_name in FILTER_QUERY_FIELDS:
        for value in getattr(filters, field_name):
            if field_name == "fund_type":
                label = value.replace("_", " ").capitalize()
            else:
                label = _option_label(option_groups[field_name], value)
            items.append(
                {
                    "label": f"{prefixes[field_name]}: {label}",
                    "remove_url": _remove_filter_url(pairs, field_name, value),
                }
            )

    if filters.year_from is not None:
        items.append(
            {
                "label": f"Anno da: {filters.year_from}",
                "remove_url": _remove_filter_url(pairs, "year_from"),
            }
        )
    if filters.year_to is not None:
        items.append(
            {
                "label": f"Anno a: {filters.year_to}",
                "remove_url": _remove_filter_url(pairs, "year_to"),
            }
        )

    return items


def build_filter_choices(options: dict) -> dict[str, list[dict[str, str]]]:
    """Prepare compact, labelled choices for the dashboard multiselects."""

    return {
        "fund_type": [
            {"value": value, "label": value.replace("_", " ").capitalize()}
            for value in options["fund_types"]
        ],
        "matrix": [
            {"value": item.slug, "label": item.name} for item in options["matrices"]
        ],
        "parameter": [
            {"value": item.code, "label": item.display_label}
            for item in options["parameters"]
        ],
        "region": [
            {"value": item.code, "label": item.display_label}
            for item in options["areas"]["regione"]
        ],
        "province": [
            {"value": item.code, "label": item.display_label, "region_code": item.region_code}
            for item in options["areas"]["provincia"]
        ],
        "municipality": [
            {"value": item.code, "label": item.display_label,
             "parent_code": item.parent_code, "region_code": item.region_code}
            for item in options["areas"]["comune"]
        ],
    }


def register_consultation(app, templates, engine):
    templates.env.filters["import_time"] = local_time
    templates.env.filters["matrix_color"] = matrix_color_class
    dashboard_counts = OrderedDict()
    counts_lock = Lock()

    def counts_for(session, filters):
        generation = validation_generation(session)
        values = tuple(tuple(sorted(getattr(filters, field))) for field in FILTER_QUERY_FIELDS)
        key = (generation, filters.q, filters.import_sha256, filters.year_from, filters.year_to, values)
        filter_size = len(filters.q or "") + sum(len(value) + 1 for group in values for value in group)
        cacheable = generation is not None and filter_size <= 4096
        if not cacheable:
            return statistics(session, filters)
        with counts_lock:
            if key in dashboard_counts:
                dashboard_counts.move_to_end(key)
                return dashboard_counts[key]
        stats = statistics(session, filters)
        with counts_lock:
            dashboard_counts[key] = stats
            dashboard_counts.move_to_end(key)
            if len(dashboard_counts) > 16:
                dashboard_counts.popitem(last=False)
        return stats

    @app.get("/filtri/comuni", include_in_schema=False)
    def filter_municipalities(
        q: str = Query("", max_length=120),
        limit: int = Query(50, ge=1, le=100),
        offset: int = Query(0, ge=0, le=100000),
        region: list[str] | None = Query(None, max_length=20),
        province: list[str] | None = Query(None, max_length=120),
    ):
        with read_only_catalogue(engine=engine) as session:
            return search_municipalities(
                session, q, limit=limit, offset=offset, regions=region or (), provinces=province or (),
            )

    @app.get("/documenti/risultati.xlsx", name="export_results", include_in_schema=False)
    def export_results(filters: SearchFilters, sort: str = "year_desc"):
        filters.sort = sort
        with read_only_catalogue(engine=engine) as session:
            data = export_search_results(session, filters)
        return Response(
            data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="atlante-risultati.xlsx"'},
        )

    @app.get("/", response_class=HTMLResponse, name="dashboard")
    def dashboard(
        request: Request,
        filters: BaseSearchFilters,
        year_from: str | None = None,
        year_to: str | None = None,
        sort: str = "year_desc",
        page: int = Query(1, ge=1),
        page_size: int = Query(DEFAULT_RESULTS_PAGE_SIZE, ge=1, le=MAX_RESULTS_PAGE_SIZE),
    ):
        filters.sort = sort
        year_errors = apply_search_years(filters, year_from, year_to)
        year_values = {"year_from": year_from or "", "year_to": year_to or ""}
        custom_page_size = page_size != DEFAULT_RESULTS_PAGE_SIZE
        reset_url = f"/?page_size={page_size}" if custom_page_size else "/"
        with read_only_catalogue(engine=engine) as session:
            if year_errors:
                options = filter_options(session, include_municipalities=False, selected_municipalities=filters.municipality)
                return templates.TemplateResponse(request=request, name="index.html", status_code=422, context={
                    "filters": filters, "filter_choices": build_filter_choices(options),
                    "year_errors": year_errors, "year_values": year_values,
                    "active_filters": build_active_filter_items(filters, options, page_size=page_size),
                    "page_size": page_size, "custom_page_size": custom_page_size, "reset_url": reset_url,
                })
            stats = counts_for(session, filters)
            pages = max(1, ceil(stats["total"] / page_size))
            page = min(page, pages)
            documents, total = search_documents(
                session,
                filters,
                limit=page_size,
                offset=(page - 1) * page_size,
                total=stats["total"],
            )
            import_filename = None
            if filters.import_sha256:
                visible_origin = select(DocumentOrigin.document_id).where(
                    DocumentOrigin.batch_sha256 == filters.import_sha256,
                    document_withdrawn(session, DocumentOrigin.document_id).is_(False),
                ).exists()
                import_filename = session.scalar(select(ImportBatch.filename).where(
                    ImportBatch.sha256 == filters.import_sha256, visible_origin,
                ))
            index = territory_index(session)
            map_counts = {
                level: [
                    {"code": row["code"], "label": index.label(index.by_code[level, row["code"]]),
                     "count": row["count"], "direct": row["direct"], "inherited": row["inherited"]}
                    for row in stats["area_counts"][level]
                ]
                for level in MAP_FIELDS
            }
            context = {
                "documents": documents,
                "result_regions": result_region_names(index, result_scopes(session, documents, filters)),
                "total": total,
                "stats": stats,
                "map_counts": map_counts,
                "options": filter_options(
                    session,
                    include_municipalities=False,
                    selected_municipalities=filters.municipality,
                ),
                "filters": filters,
                "page": page,
                "pages": pages,
                "page_size": page_size,
                "max_page_size": MAX_RESULTS_PAGE_SIZE,
            }

        context["filter_query_pairs"] = _filter_query_pairs(filters)
        context["query_string"] = urlencode(context["filter_query_pairs"])
        result_pairs = _filter_query_pairs(filters, page_size=page_size)
        context["results_query_pairs"] = result_pairs
        context["results_query"] = urlencode(result_pairs)
        back_query = urlencode([*result_pairs, ("page", page)]) if page > 1 else context["results_query"]
        context["return_token"] = encode_return_query(back_query)
        context["custom_page_size"] = custom_page_size
        context["reset_url"] = reset_url
        context["year_errors"] = year_errors
        context["year_values"] = year_values
        context["filter_choices"] = build_filter_choices(context["options"])
        context["map_active_filters"] = {level: getattr(filters, field) for level, field in MAP_FIELDS.items()}
        context["map_selected_labels"] = {
            level: {item["value"]: item["label"] for item in context["filter_choices"][field]
                    if item["value"] in getattr(filters, field)}
            for level, field in MAP_FIELDS.items()
        }
        municipality_choices = context["filter_choices"]["municipality"]
        known_codes = {choice["value"] for choice in municipality_choices}
        municipality_choices.extend(
            {"value": code, "label": code}
            for code in filters.municipality
            if code not in known_codes
        )
        context["active_filters"] = build_active_filter_items(
            filters,
            context["options"],
            import_filename,
            page_size=page_size,
        )
        return templates.TemplateResponse(
            request=request,
            name="index.html",
            context=context,
        )

    @app.get("/documents/{document_id}", response_class=HTMLResponse)
    def document_detail(
        request: Request, document_id: str, ritorno: str = "",
        salvata: bool = False, visibilita: str = Query("", pattern=r"^(ritirato|ripristinato)?$"),
    ):
        admin = request.state.user is not None and request.state.user.role == "admin"
        back_query = decode_return_query(ritorno)
        if not back_query:
            ritorno = ""
        with read_only_catalogue(engine=engine) as session:
            document = get_document(session, document_id, include_withdrawn=admin)
            if document is None:
                target = redirected_document_id(session, document_id)
                if target and (admin or get_document(session, target) is not None):
                    url = request.url_for("document_detail", document_id=target)
                    return RedirectResponse(url.include_query_params(ritorno=ritorno) if ritorno else url)
                raise HTTPException(status_code=404, detail="Documento non trovato")
            event = latest_visibility_event(session, document.id) if admin else None
            withdrawn = bool(event and event.withdrawn)
            return templates.TemplateResponse(
                request=request,
                name="document_detail.html",
                context={"document": document,
                         "location_map": document_location_map(document),
                         "origins": document_import_origins(session, document.id) if admin else [],
                         "back_url": "/?" + back_query + "#elenco-documenti" if back_query else "/",
                         "ritorno": ritorno, "saved": admin and salvata, "withdrawn": withdrawn,
                         "visibility_event": event, "restored": admin and visibilita == "ripristinato" and not withdrawn,
                         "just_withdrawn": admin and visibilita == "ritirato" and withdrawn},
            )
