"""Read-only API for documents, statistics and filter vocabularies."""
from __future__ import annotations

import os

from fastapi import HTTPException, Query, Request
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import JSONResponse
from sqlalchemy.orm import sessionmaker

from .coverage import result_scopes
from .repository import (
    filter_options,
    get_document,
    redirected_document_id,
    search_documents,
    statistics,
)
from .schemas import DocumentOut, DocumentSearchResponse
from .search_filters import SearchFilters
from .serialization import document_payload


def register_catalogue_api(app, engine):
    page_size = int(os.getenv("PAGE_SIZE", "50"))
    session_factory = sessionmaker(bind=engine, autoflush=False)

    @app.get("/docs", name="api_docs", include_in_schema=False)
    def docs(request: Request):
        return get_swagger_ui_html(openapi_url=str(request.url_for("schema_api")), title="API · Atlante del Fondo")

    @app.get("/openapi.json", name="schema_api", include_in_schema=False)
    def schema():
        return JSONResponse(app.openapi(), headers={"Cache-Control": "no-store"})

    @app.get("/api/documents", response_model=DocumentSearchResponse)
    def api_documents(
        filters: SearchFilters,
        sort: str = "year_desc",
        limit: int = Query(page_size, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ):
        filters.sort = sort
        with session_factory() as session:
            documents, total = search_documents(
                session,
                filters,
                limit=limit,
                offset=offset,
            )
            scopes = result_scopes(session, documents, filters)
            return {
                "items": [document_payload(document, scopes=scopes[document.id]) for document in documents],
                "total": total,
                "limit": limit,
                "offset": offset,
            }

    @app.get("/api/documents/{document_id}", response_model=DocumentOut)
    def api_document(document_id: str):
        with session_factory() as session:
            document = get_document(session, document_id)
            if document is None and (target := redirected_document_id(session, document_id)):
                document = get_document(session, target)
            if document is None:
                raise HTTPException(status_code=404, detail="Documento non trovato")
            return document_payload(
                document, scopes=result_scopes(session, [document])[document.id],
            )

    @app.get("/api/stats")
    def api_stats(filters: SearchFilters):
        with session_factory() as session:
            return statistics(session, filters)

    @app.get("/api/filters")
    def api_filters(include_municipalities: bool = False):
        with session_factory() as session:
            options = filter_options(
                session, include_municipalities=include_municipalities
            )
            return {
                "fund_types": options["fund_types"],
                "matrices": [matrix.name for matrix in options["matrices"]],
                "parameters": [parameter.code for parameter in options["parameters"]],
                "areas": {
                    area_type: [area.name for area in areas]
                    for area_type, areas in options["areas"].items()
                },
                "area_details": {
                    area_type: [
                        {
                            "name": area.name,
                            "label": area.display_label,
                            "code": area.code,
                            "parent_code": area.parent_code,
                            "historical": area.is_historical,
                        }
                        for area in areas
                    ]
                    for area_type, areas in options["areas"].items()
                },
            }
