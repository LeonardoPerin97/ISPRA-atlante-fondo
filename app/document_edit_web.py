"""Review and save individual catalogue edits from the browser."""
from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass, field
from math import ceil
from threading import Lock
from time import monotonic
from typing import Literal

from fastapi import HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import QueryParams

from .access_web import AccessError, authorized_write, require_current_session
from .database import catalogue_busy, read_only_catalogue
from .document_catalog import FUND_TYPES, document_kind_options
from .document_edit import EditValues, LONG_FIELDS, describe_changes, initial_values, submitted_values, validate_edit
from .document_visibility import latest_visibility_event, visibility_history
from .excel_upload import UploadError, import_form
from .import_history import document_edits
from .import_plan import digest, snapshot
from .import_reporting import CSVImportError, CSVValidationError, ValidationResult
from .importer import commit_import
from .models import DocumentVisibilityEvent
from .references import REFERENCE_LABELS
from .repository import DocumentFilters, get_document, redirected_document_id, search_documents
from .search_filters import MAX_RETURN_TOKEN
from .territory import territory_index
from .vocabularies import suggest_areas
from .web_previews import PreviewStore, browser_token, same_token

LOG = logging.getLogger(__name__)
DOCUMENT_PAGE_SIZE = 25
HISTORY_PAGE_SIZE = 25


@dataclass
class EditDraft:
    id: str
    document_id: str
    ritorno: str
    elenco: str
    result: ValidationResult
    values: EditValues
    changes: dict
    expires: float = field(default_factory=lambda: monotonic() + 3600)
    lock: Lock = field(default_factory=Lock)

    @property
    def revision(self):
        return self.result.plans[0]["revisione_attesa"]


def _edit_list_return(request, elenco):
    if not elenco:
        return None
    params = QueryParams(elenco)
    try:
        page = int(params.get("pagina", "1"))
    except ValueError:
        page = 1
    return request.url_for("document_edit_list").include_query_params(
        q=params.get("q", "")[:200], pagina=max(1, min(page, 1_000_000)),
    )


def register_document_edit_routes(router, engine, render, redirect, require_token):
    drafts = PreviewStore()

    @router.get("/schede/territori/{level}", name="edit_territory_suggestions")
    def edit_territory_suggestions(
        level: Literal["regione", "provincia", "comune"],
        q: str = Query("", max_length=120),
        regioni: str = Query("", max_length=3000),
        province: str = Query("", max_length=4000),
    ):
        with read_only_catalogue(engine=engine) as session:
            return suggest_areas(session, level, q, regions=regioni, provinces=province)

    @router.get("/schede", name="document_edit_list")
    def edit_list(
        request: Request, q: str = Query("", max_length=200),
        pagina: int = Query(1, ge=1, le=1_000_000), salvata: bool = False,
        ritirati: bool = False,
    ):
        query = q.strip()
        with read_only_catalogue(engine=engine) as session:
            documents, total = search_documents(
                session, DocumentFilters(q=query, sort="title_asc"), limit=DOCUMENT_PAGE_SIZE,
                offset=(pagina - 1) * DOCUMENT_PAGE_SIZE, withdrawn=ritirati,
            )
        return render(
            request, "document_edit_list.html", documents=documents, query=query,
            total=total, page=pagina, pages=max(1, ceil(total / DOCUMENT_PAGE_SIZE)), saved=salvata,
            withdrawn=ritirati,
        )

    def form_page(request, document, ritorno, elenco, *, values, revision, issues=(), notice=None, status=200):
        token = browser_token(request)
        labels = {
            key: label
            for i, item in enumerate(values.matrices, 1)
            for key, label in (
                (f"matrice_{i}", item["name"]),
                (f"parametri_matrice_{i}", f"Parametri · {item['name']}"),
            )
        }
        response = render(
            request, "document_edit.html", status=status, document_id=document.id, title=document.title,
            ritorno=ritorno, elenco=elenco, list_back=_edit_list_return(request, elenco),
            values=values, revision=revision, csrf=token, issues=issues, notice=notice, severity="error" if status >= 400 else "status",
            long_fields=LONG_FIELDS, kinds=document_kind_options(), funds=FUND_TYPES,
            reference_types={"auto": "Riconosci dal link", **REFERENCE_LABELS}, issue_labels=labels,
        )
        return response

    def active_draft(request, document_id, draft_id):
        draft = drafts.get(browser_token(request), draft_id)
        if draft and draft.document_id == document_id:
            return draft
        return None

    def preview_page(request, draft, *, notice=None, status=200):
        if draft.result.import_status == "failed" and notice is None:
            notice = "Riapri la modifica e controlla i dati attuali prima di riprovare."
            status = 409
        return render(
            request, "document_edit.html", status=status, document_id=draft.document_id,
            title=draft.result.rows[0].before["titolo"], ritorno=draft.ritorno, draft=draft,
            elenco=draft.elenco, list_back=_edit_list_return(request, draft.elenco),
            csrf=browser_token(request), issues=draft.result.warnings, notice=notice, severity="error" if status >= 400 else "status",
        )

    def expired_page(request, document_id):
        with read_only_catalogue(engine=engine) as db:
            document = current_document(db, document_id, include_withdrawn=True)
            return render(request, "edit_expired.html", status=409, document=document)

    def current_document(session, identity, *, include_withdrawn=False):
        document = get_document(session, identity, include_withdrawn=include_withdrawn)
        if document is None:
            if target := redirected_document_id(session, identity):
                raise HTTPException(409, f"Il documento è stato accorpato nel documento {target}.")
            if (event := latest_visibility_event(session, identity)) and event.withdrawn:
                raise AccessError(409, "Il documento è ritirato. Ripristinalo prima di modificarlo.")
            raise HTTPException(404, "Documento non trovato.")
        return document

    @router.get("/schede/{document_id}/modifica", name="document_edit")
    def edit(
        request: Request, document_id: str, ritorno: str = Query("", max_length=MAX_RETURN_TOKEN),
        bozza: str = Query("", max_length=64), elenco: str = Query("", max_length=4096),
    ):
        with read_only_catalogue(engine=engine) as session:
            document = current_document(session, document_id)
            before = snapshot(document)
            revision = digest(before)
            values = initial_values(before, territory_index(session))
            notice = None
            if bozza:
                draft = active_draft(request, document_id, bozza)
                if draft and draft.revision == revision:
                    values = draft.values
                    ritorno, elenco = draft.ritorno, draft.elenco
                else:
                    notice = "L’anteprima non è più disponibile. Qui trovi i dati attuali del documento."
            return form_page(request, document, ritorno, elenco, values=values, revision=revision, notice=notice)

    def prepare(request, document_id, form):
        browser = require_token(request, form)
        ritorno = form.get("ritorno", "")[:MAX_RETURN_TOKEN]
        elenco = form.get("elenco", "")[:4096]
        with read_only_catalogue(engine=engine) as session:
            document = current_document(session, document_id)
            before = snapshot(document)
            revision = digest(before)
            index = territory_index(session)
            initial = initial_values(before, index)
            if not same_token(revision, form.get("revisione")):
                return form_page(
                    request, document, ritorno, elenco, values=initial, revision=revision, status=409,
                    notice="Il documento è cambiato mentre lo modificavi. Il modulo mostra i dati attuali.",
                )
            try:
                values = submitted_values(form, initial)
            except ValueError as exc:
                return form_page(
                    request, document, ritorno, elenco, values=initial, revision=revision, status=422,
                    notice=str(exc),
                )
            result = validate_edit(session, document, before, initial, values, index)
            result.reviewer = request.state.user.username
            changes = result.plans[0]["modifiche"]
            if not result.ok or not changes:
                return form_page(
                    request, document, ritorno, elenco, values=values, revision=revision, issues=result.issues,
                    status=422 if not result.ok else 200,
                    notice="Non ci sono modifiche da salvare." if result.ok else None,
                )
            draft = EditDraft(
                id=secrets.token_urlsafe(24), document_id=document_id, ritorno=ritorno, elenco=elenco,
                result=result, values=values, changes=describe_changes(changes, index),
            )
            try:
                drafts.put(browser, draft)
            except UploadError as exc:
                return form_page(
                    request, document, ritorno, elenco, values=values, revision=revision,
                    notice=str(exc), status=exc.status,
                )
        return redirect(request, "document_edit_review", document_id=document_id, draft_id=draft.id)

    @router.post("/schede/{document_id}/modifica", name="document_edit_preview")
    async def check(request: Request, document_id: str):
        async with import_form(request) as form:
            return await run_in_threadpool(prepare, request, document_id, form)

    @router.get("/schede/{document_id}/modifica/anteprima/{draft_id}", name="document_edit_review")
    def review(request: Request, document_id: str, draft_id: str):
        draft = active_draft(request, document_id, draft_id)
        if not draft:
            return expired_page(request, document_id)
        return preview_page(request, draft)

    def save(request, document_id, draft_id, form):
        browser = require_token(request, form)
        draft = active_draft(request, document_id, draft_id)
        if not draft:
            return expired_page(request, document_id)
        with draft.lock:
            if active_draft(request, document_id, draft_id) is not draft:
                return expired_page(request, document_id)
            approval = draft.result.approval_hash
            if not draft.result.ok or not same_token(approval, form.get("impronta")):
                return preview_page(request, draft, status=409, notice="Controlla di nuovo l’anteprima.")
            try:
                commit_import(draft.result, None, approved_plan=approval, engine=engine,
                              authorize=lambda db: require_current_session(db, request, browser))
            except (CSVImportError, CSVValidationError) as exc:
                if isinstance(exc.__cause__, AccessError):
                    raise exc.__cause__
                if isinstance(exc.__cause__, ValueError) or isinstance(exc, CSVValidationError):
                    message = "I dati di riferimento o il documento sono cambiati. Riapri la modifica e controlla i dati attuali."
                    status = 409
                else:
                    LOG.exception("Modifica del documento %s annullata", document_id)
                    message = "Il salvataggio è fallito. Riapri la modifica per riprovare."
                    status = 503
                return preview_page(request, draft, status=status, notice=message)
            drafts.consume(browser, draft)
        if list_back := _edit_list_return(request, draft.elenco):
            return RedirectResponse(list_back.include_query_params(salvata=1), status_code=303)
        url = request.url_for("document_detail", document_id=document_id)
        return RedirectResponse(url.include_query_params(ritorno=draft.ritorno, salvata=1), status_code=303)

    @router.post("/schede/{document_id}/modifica/anteprima/{draft_id}", name="document_edit_confirm")
    async def confirm(request: Request, document_id: str, draft_id: str):
        async with import_form(request) as form:
            return await run_in_threadpool(save, request, document_id, draft_id, form)

    def visibility_revision(document, event):
        return digest([document.id, snapshot(document), event.id if event else None])

    def visibility_page(request, document, event, *, notice=None, status=200):
        return render(
            request, "document_visibility.html", status=status, document=document,
            withdrawn=bool(event and event.withdrawn), csrf=browser_token(request),
            revision=visibility_revision(document, event), notice=notice, stale=status == 409,
        )

    @router.get("/schede/{document_id}/visibilita", name="document_visibility_review")
    def review_visibility(request: Request, document_id: str):
        with read_only_catalogue(engine=engine) as session:
            document = current_document(session, document_id, include_withdrawn=True)
            return visibility_page(request, document, latest_visibility_event(session, document_id))

    def save_visibility(request, document_id, form):
        csrf = require_token(request, form)
        reason = form.get("motivo", "").strip()
        with authorized_write(engine, request, csrf) as session:
            document = current_document(session, document_id, include_withdrawn=True)
            event = latest_visibility_event(session, document_id)
            if not same_token(visibility_revision(document, event), form.get("revisione")):
                return visibility_page(request, document, event, status=409,
                                       notice="Il documento è cambiato. Riaprilo e verifica lo stato attuale.")
            withdraw = not (event and event.withdrawn)
            if (withdraw and not reason) or len(reason) > 2000:
                notice = ("Indica il motivo del ritiro." if not reason
                          else "Usa fino a 2.000 caratteri per la motivazione.")
                return visibility_page(request, document, event, notice=notice, status=422)
            session.add(DocumentVisibilityEvent(
                document_id=document_id, withdrawn=withdraw, reviewer=request.state.user.username, reason=reason,
            ))
        url = request.url_for("document_detail", document_id=document_id).include_query_params(
            visibilita="ritirato" if withdraw else "ripristinato",
        )
        return RedirectResponse(url, status_code=303)

    @router.post("/schede/{document_id}/visibilita", name="document_visibility_save")
    async def confirm_visibility(request: Request, document_id: str):
        async with import_form(request) as form:
            try:
                return await run_in_threadpool(save_visibility, request, document_id, form)
            except SQLAlchemyError as exc:
                if not catalogue_busy(exc):
                    LOG.exception("Salvataggio della visibilità del documento %s non riuscito", document_id)
                raise AccessError(503, "Salvataggio non riuscito. Riapri il documento e riprova.") from exc

    @router.get("/schede/{document_id}/storico-modifiche", name="document_edit_history")
    def history(
        request: Request, document_id: str, ritorno: str = Query("", max_length=MAX_RETURN_TOKEN),
        pagina: int = Query(1, ge=1, le=1_000_000),
        pagina_stato: int = Query(1, ge=1, le=1_000_000),
    ):
        with read_only_catalogue(engine=engine) as session:
            document = current_document(session, document_id, include_withdrawn=True)
            index = territory_index(session)
            rows = document_edits(
                session, document_id, offset=(pagina - 1) * HISTORY_PAGE_SIZE, limit=HISTORY_PAGE_SIZE + 1,
            )
            visibility = visibility_history(
                session, document_id, offset=(pagina_stato - 1) * HISTORY_PAGE_SIZE, limit=HISTORY_PAGE_SIZE + 1,
            )
            return render(
                request, "document_edit_history.html", document_id=document_id, title=document.title,
                ritorno=ritorno, pagina=pagina, has_next=len(rows) > HISTORY_PAGE_SIZE,
                visibility=visibility[:HISTORY_PAGE_SIZE], pagina_stato=pagina_stato,
                more_visibility=len(visibility) > HISTORY_PAGE_SIZE,
                entries=[(batch, describe_changes(changes, index)) for batch, changes in rows[:HISTORY_PAGE_SIZE]],
            )
