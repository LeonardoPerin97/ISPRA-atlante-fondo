"""Browse the catalogue vocabularies and register analytical terms."""
from __future__ import annotations

import logging
from typing import Literal

from fastapi import HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from .access_web import authorized_write
from .database import read_only_catalogue, search_text
from .document_catalog import BOTH_FUNDS, DOCUMENT_KIND_LABELS, FUND_TYPES
from .excel_upload import import_form
from .parameter_admin import add_alias, add_parameter
from .parameter_vocabulary import vocabulary_for_session
from .references import REFERENCE_LABELS
from .territory import name_key, territory_index
from .vocabularies import MATRIX_NAMES, slugify
from .web_previews import browser_token

LOG = logging.getLogger(__name__)
TERRITORY_PAGE_SIZE = 25
SECTIONS = {
    "parametri": "Parametri analitici",
    "classificazioni": "Classificazioni",
    "territori": "Territori",
}
LEVELS = {"regione": "Regioni", "provincia": "Province", "comune": "Comuni"}
CLASSIFICATIONS = {
    "Tipologie di documento": tuple(DOCUMENT_KIND_LABELS.items()),
    "Tipi di fondo": tuple((fund, fund.capitalize()) for fund in FUND_TYPES),
    "Matrici": tuple((slugify(name), name) for name in MATRIX_NAMES),
    "Tipi di fonte": tuple(REFERENCE_LABELS.items()),
}
NOTICES = {
    "parametro": "Parametro registrato.",
    "sinonimo": "Sinonimo registrato.",
    "sinonimo_presente": "Il sinonimo è già associato a questo parametro.",
}


def _find_parameters(options, query):
    terms = search_text(query).split()
    if not terms:
        return options
    matches = []
    for option in options:
        text = search_text(" ".join((option["code"], option["label"], *option["aliases"])))
        if all(term in text for term in terms):
            matches.append(option)
    return sorted(matches, key=lambda option: option["code"] != query.upper())


def _find_territories(session, level, query):
    index = territory_index(session)
    key = name_key(query)
    matching_ids = {
        identity for (kind, name), ids in index.by_name.items()
        if key and kind == level and key in name for identity in ids
    }
    matches = []
    for area in index.by_id.values():
        if area.area_type != level:
            continue
        parent = index.by_id.get(area.parent_id)
        parent_name = parent.name if parent else ""
        if not key or area.id in matching_ids or key in area.code or key in name_key(parent_name):
            matches.append({
                "name": area.name, "code": area.code, "parent": parent_name,
                "historical": area.is_historical,
            })
    return sorted(matches, key=lambda area: (name_key(area["name"]), area["code"]))


def register_vocabulary_routes(router, engine, render, require_token):
    def page(request, *, section="parametri", query="", level="regione", number=1,
             notice=None, error=None, values=None, action=None, status=200):
        query = query.strip()
        options, rows = [], []
        if section == "parametri":
            with read_only_catalogue(engine=engine) as session:
                options = vocabulary_for_session(session).options()
            rows = _find_parameters(options, query)
        elif section == "territori":
            with read_only_catalogue(engine=engine) as session:
                rows = _find_territories(session, level, query)
        total = len(rows)
        pages = 1
        if section == "territori":
            pages = max(1, (total + TERRITORY_PAGE_SIZE - 1) // TERRITORY_PAGE_SIZE)
            number = min(number, pages)
            start = (number - 1) * TERRITORY_PAGE_SIZE
            rows = rows[start:start + TERRITORY_PAGE_SIZE]
        token = browser_token(request)
        response = render(
            request, "vocabularies.html", status=status, csrf=token,
            section=section, sections=SECTIONS, classifications=CLASSIFICATIONS, levels=LEVELS,
            combined_funds=BOTH_FUNDS,
            options=options, rows=rows, total=total,
            query=query, level=level, number=number, pages=pages,
            notice=notice, error=error, values=values or {}, action=action,
        )
        return response

    @router.get("/vocabolari", name="vocabulary_home")
    def home(
        request: Request,
        sezione: Literal["parametri", "classificazioni", "territori"] = "parametri",
        q: str = Query("", max_length=200),
        livello: Literal["regione", "provincia", "comune"] = "regione",
        pagina: int = Query(1, ge=1),
        esito: Literal["parametro", "sinonimo", "sinonimo_presente"] | None = None,
    ):
        return page(request, section=sezione, query=q, level=livello, number=pagina,
                    notice=NOTICES.get(esito))

    def save_entry(request, form):
        csrf = require_token(request, form)
        action = form.get("azione")
        if action not in {"parametro", "sinonimo"}:
            raise HTTPException(422, "Operazione sul vocabolario non riconosciuta.")
        values = {field: form.get(field, "").strip()
                  for field in ("codice", "etichetta", "sinonimo")}
        query = form.get("q", "")[:200]
        code, label, alias = values["codice"].upper(), values["etichetta"], values["sinonimo"]
        outcome = action
        try:
            with authorized_write(engine, request, csrf) as session:
                if action == "parametro":
                    add_parameter(session, code, label, (alias,) if alias else ())
                else:
                    existing = vocabulary_for_session(session).resolve(alias)
                    add_alias(session, alias, code)
                    if existing == code:
                        outcome = "sinonimo_presente"
        except ValueError as exc:
            return page(request, query=query, error=str(exc), values=values, action=action, status=422)
        except SQLAlchemyError:
            LOG.exception("Salvataggio del vocabolario non riuscito")
            return page(request, query=query, error="Salvataggio non riuscito. Riprova.",
                        values=values, action=action, status=500)
        url = request.url_for("vocabulary_home").include_query_params(q=code, esito=outcome)
        return RedirectResponse(url, status_code=303, headers={"Cache-Control": "no-store"})

    @router.post("/vocabolari", name="vocabulary_save")
    async def save(request: Request):
        async with import_form(request) as form:
            return await run_in_threadpool(save_entry, request, form)
