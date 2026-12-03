"""Optional review of duplicate records already present in the catalogue."""
from __future__ import annotations

import json
import logging
import secrets
from dataclasses import dataclass, field
from threading import Lock
from time import monotonic

from fastapi import HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .access_web import require_current_session
from .catalogue_merge import MergeComparison, MergeError, commit_merge, merge_candidates
from .database import read_only_catalogue
from .excel_upload import UploadError, import_form
from .import_duplicates import REASON_LABELS
from .import_history import utc
from .import_plan import digest
from .models import DocumentMerge
from .web_previews import PreviewStore, browser_token, same_token

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class MergeDraft:
    comparison: MergeComparison
    plan: dict
    revision: str
    id: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    expires: float = field(default_factory=lambda: monotonic() + 30 * 60)
    lock: Lock = field(default_factory=Lock)


def register_merge_routes(router, engine, render, redirect, require_token, download):
    drafts = PreviewStore()

    def merge_page(request, name, **context):
        token = browser_token(request)
        response = render(request, name, csrf=token, **context)
        return response

    def index_page(request, *, error=None, status=200):
        with read_only_catalogue(engine=engine) as db:
            pairs, more = merge_candidates(db)
            history = db.scalars(
                select(DocumentMerge).order_by(DocumentMerge.id.desc()).limit(25)
            ).all()
        return merge_page(request, "catalogue_merge_home.html", status=status,
                          pairs=pairs, more=more, reason_labels=REASON_LABELS, history=history, error=error)

    def comparison_page(request, comparison, *, selected=None, error=None, status=200,
                        plan=None, draft=None):
        return merge_page(
            request, "catalogue_merge_review.html", status=status,
            comparison=comparison, selected=selected or {}, error=error,
            plan=plan, draft=draft, reason_labels=REASON_LABELS,
        )

    @router.get("/doppioni", name="merge_home")
    def index(request: Request):
        return index_page(request)

    @router.get("/doppioni/confronta", name="merge_compare")
    def compare(request: Request, conserva: str = Query(max_length=32), accorpa: str = Query(max_length=32)):
        try:
            with read_only_catalogue(engine=engine) as db:
                comparison = MergeComparison(db, conserva.strip(), accorpa.strip())
        except MergeError as exc:
            return index_page(request, error=str(exc), status=400)
        return comparison_page(request, comparison)

    def prepare(request, form):
        browser = require_token(request, form)
        try:
            with read_only_catalogue(engine=engine) as db:
                comparison = MergeComparison(
                    db, form.get("conserva", "").strip(), form.get("accorpa", "").strip(),
                )
                if not same_token(comparison.revision, form.get("confronto")):
                    return comparison_page(
                        request, comparison, status=409,
                        error="I documenti sono cambiati. Controlla di nuovo le differenze.",
                    )
                choices = {}
                for index, key in enumerate(comparison.conflicts):
                    values = form.getlist(f"scelta_{index}")
                    if len(values) == 1 and values[0] in {"catalogo", "contributo"}:
                        choices[key] = values[0]
                try:
                    plan = comparison.plan(db, choices)
                except MergeError as exc:
                    return comparison_page(
                        request, comparison, selected=choices, error=str(exc), status=422,
                    )
            draft = MergeDraft(comparison, plan, digest(plan))
            drafts.put(browser, draft)
        except (MergeError, UploadError) as exc:
            return index_page(request, error=str(exc), status=getattr(exc, "status", 400))
        return comparison_page(request, comparison, selected=choices, plan=plan, draft=draft)

    @router.post("/doppioni/anteprima", name="merge_preview")
    async def preview(request: Request):
        async with import_form(request) as form:
            return await run_in_threadpool(prepare, request, form)

    def apply(request, form):
        browser = require_token(request, form)
        draft = drafts.get(browser, form.get("anteprima"))
        if not draft:
            return index_page(
                request, status=409,
                error="Anteprima scaduta o già utilizzata. Generane una nuova prima di confermare.",
            )
        if form.getlist("verificato") != ["si"]:
            return index_page(request, status=422, error="Verifica il risultato prima di confermare l’accorpamento.")
        with draft.lock:
            if drafts.get(browser, draft.id) is not draft:
                return index_page(request, status=409, error="Genera una nuova anteprima prima di confermare.")
            comparison, choices = draft.comparison, draft.plan["scelte"]
            try:
                event_id = commit_merge(
                    engine, comparison.kept, comparison.retired, choices, draft.revision, request.state.user.username,
                    authorize=lambda db: require_current_session(db, request, browser),
                )
            except MergeError as exc:
                drafts.consume(browser, draft)
                return index_page(request, status=409, error=f"Accorpamento annullato. {exc}")
            except SQLAlchemyError:
                LOG.exception("Errore nel salvataggio dell’accorpamento")
                return comparison_page(
                    request, comparison, selected=choices, plan=draft.plan, draft=draft, status=503,
                    error="Salvataggio temporaneamente non riuscito. Puoi confermare di nuovo questa anteprima.",
                )
            drafts.consume(browser, draft)
        return redirect(request, "merge_event", event_id=event_id)

    @router.post("/doppioni/conferma", name="merge_confirm")
    async def confirm(request: Request):
        async with import_form(request) as form:
            return await run_in_threadpool(apply, request, form)

    def event(db, event_id):
        entry = db.get(DocumentMerge, event_id) if 0 < event_id < 2**31 else None
        if entry is None:
            raise HTTPException(404, "Accorpamento non trovato.")
        return entry

    @router.get("/doppioni/storico/{event_id}", name="merge_event")
    def event_page(request: Request, event_id: int):
        with Session(engine) as db:
            entry = event(db, event_id)
            return merge_page(
                request, "catalogue_merge_event.html", event=entry, plan=json.loads(entry.report_json),
            )

    @router.get("/doppioni/storico/{event_id}/rapporto", name="merge_report")
    def report(event_id: int):
        with Session(engine) as db:
            entry = event(db, event_id)
            return download({
                **json.loads(entry.report_json),
                "operazione": entry.id, "utente": entry.reviewer,
                "confermato_il": utc(entry.merged_at).isoformat(),
            }, filename=f"rapporto-accorpamento-{entry.id}.json")
