"""Excel upload, persistent personal drafts and atomic editorial approval."""
import json
import logging
import re
from urllib.parse import quote, urlunsplit

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from openpyxl.xml.constants import MAX_ROW
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData, UploadFile

from . import contributions as work
from .access_web import AccessError, authorized_write, guard_form, require_current_session
from .catalogue_merge_web import register_merge_routes
from .config import PROJECT_DIR
from .contribution_comparison import compare_contribution, reviewed_field_changes
from .contribution_policy import EDITORIAL_REVIEW, can_send, review_stage
from .contribution_review import REVIEW_PAGE_SIZE, ReviewFormError, prepare_review, publish_contribution, review_is_paged
from .database import catalogue_busy
from .document_edit_web import register_document_edit_routes
from .excel_upload import MAX_XLSX_MIB, UploadError, excel_filename, import_form, read_excel_upload
from .import_assistance import ReviewDecisions
from .import_duplicates import REASON_LABELS
from .import_history import import_history_page, import_report, import_results_url, local_time, publication_totals, saved_import
from .import_preview import (
    REVIEW_FIELD_GROUPS, REVIEW_STAGE_LABELS, correction_diff, correction_original, display_document_value,
    display_value, editor_vocabulary, field_label, in_review_field_group, review_view,
)
from .import_preview_cache import ImportPreviewCache
from .import_reporting import CSVImportError, CSVValidationError
from .territory import territory_index
from .vocabulary_web import register_vocabulary_routes
from .web_previews import CATALOGUE_MANAGEMENT_PATH, catalogue_management_path, same_token

DECISION_CONFIRMATION = {
    "returned": ("Richiesta di correzioni da confermare",
                 "Rileggi l’anteprima aggiornata e premi Richiedi correzioni per inviare la richiesta."),
    "rejected": ("Rifiuto da confermare",
                 "Rileggi l’anteprima aggiornata e premi Conferma rifiuto definitivo per chiudere la pratica."),
}

LOG = logging.getLogger(__name__)
PRIVATE_HEADERS = {"Cache-Control":"no-store", "Referrer-Policy":"same-origin", "X-Content-Type-Options":"nosniff",
                   "X-Frame-Options":"DENY"}


def mentioned_row(location, note=""):
    text = (location or "").strip()
    if re.fullmatch(r"[0-9]{1,6}", text):
        return int(text) or None
    if not re.search(r"\brig(?:a|he)\b", text, re.I):
        text = note or ""
    matches = list(re.finditer(r"\briga\s+(?:excel\s+)?(?:n[.°]?\s*)?(\d{1,6})\b", text, re.I))
    if len(matches) != 1 or re.search(r"\brighe\b", text, re.I):
        return None
    match = matches[0]
    if re.match(r"\s*(?:[-–—/,;]|e|a|alla|o)\s*(?:riga\s+)?\d", text[match.end():], re.I):
        return None
    return int(match[1]) or None


def requested_excel_row(raw):
    if raw is None:
        return None
    value = raw.strip().lstrip("0")
    if value.isascii() and value.isdecimal() and len(value) <= len(str(MAX_ROW)):
        row = int(value)
        if row <= MAX_ROW:
            return row
    raise ValueError("Indica un numero di riga Excel valido.")


MAX_LIST_PAGE = (2**63 - 1) // work.LIST_PAGE_SIZE + 1


class ContributionNavigation:
    """Carry the originating list view in links, independently for each browser tab."""

    def __init__(self, request, filters=None):
        self.request = request
        if filters is None:
            filters = {key: request.query_params.get("elenco_" + key, "") for key in ("stato", "autore", "pagina")}
        self.filters = {}
        state = filters.get("stato")
        if state in work.STATES:
            self.filters["stato"] = state
        for key, minimum, maximum in (("autore", 1, 2**63 - 1), ("pagina", 2, MAX_LIST_PAGE)):
            raw = str(filters.get(key, ""))
            if key == "autore" and request.state.user.role != "admin":
                continue
            if re.fullmatch(r"[0-9]{1,19}", raw) and minimum <= int(raw) <= maximum:
                self.filters[key] = int(raw)
        self.params = {"elenco_" + key: value for key, value in self.filters.items()}

    def detail(self, route, **path):
        return self.request.url_for(route, **path).include_query_params(**self.params)

    @property
    def current(self):
        return self.request.url.replace(query="").include_query_params(**self.params)

    @property
    def back(self):
        return self.request.url_for("import_home").include_query_params(**self.filters).replace(fragment="elenco-contributi")


def register_imports(app, templates, engine):
    router = APIRouter(prefix=CATALOGUE_MANAGEMENT_PATH, include_in_schema=False)
    previews = ImportPreviewCache(engine)
    templates.env.filters.update(correction_diff=correction_diff, correction_original=correction_original, import_field=field_label, import_value=display_value,
                                 import_document_value=display_document_value, import_time=local_time)
    templates.env.tests["review_field_group"] = in_review_field_group
    templates.env.globals.update(
        review_field_groups=REVIEW_FIELD_GROUPS,
        contribution_states=work.STATES, contribution_actions=work.ACTIONS, mentioned_row=mentioned_row,
        review_stage=review_stage, review_stage_labels=REVIEW_STAGE_LABELS, editorial_review_stage=EDITORIAL_REVIEW,
    )

    def render(request, name, *, status=200, **context):
        return templates.TemplateResponse(request=request, name=name, context=context, status_code=status, headers=PRIVATE_HEADERS)

    def redirect(request, route, **params):
        return RedirectResponse(request.url_for(route, **params), status_code=303, headers=PRIVATE_HEADERS)

    def render_contribution(request, name, *, list_filters=None, **context):
        navigation = ContributionNavigation(request, list_filters)
        return render(request, name, navigation=navigation, **context)

    def preview_url(request, identity):
        return ContributionNavigation(request).detail("import_preview", draft_id=identity)

    def redirect_to_preview(request, identity):
        return RedirectResponse(preview_url(request, identity), status_code=303, headers=PRIVATE_HEADERS)

    def download(data, filename="rapporto-importazione.json"):
        return Response(
            json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
            media_type="application/json",
            headers=PRIVATE_HEADERS | {"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    def lookup(request, identity):
        record = work.find(engine, identity, request.state.user)
        if not record:
            raise AccessError(404, "Questo contributo non è disponibile.")
        return record

    def workbook(request, record):
        original = work.original_workbook(engine, record.id, request.state.user)
        if original is None:
            raise AccessError(404, "L’Excel originale non è disponibile.")
        return original

    def home(request, page=1, *, error=None, status=200, state="", owner_id=0):
        user = request.state.user
        owner_id = owner_id if user.role == "admin" else 0
        records, counts, authors, totals = work.listing(engine, user, page, state=state, owner_id=owner_id)
        return render_contribution(request, "import_home.html", list_filters=dict(stato=state, autore=owner_id, pagina=page),
                      csrf=request.state.csrf, error=error, status=status,
                      max_file_mib=MAX_XLSX_MIB, records=records[:work.LIST_PAGE_SIZE], more=len(records) > work.LIST_PAGE_SIZE,
                      page=page, state=state, owner_id=owner_id, counts=counts, authors=authors, totals=totals)

    @router.get("/importazioni", name="import_home")
    def index(
        request: Request, pagina: int = Query(1, ge=1, le=MAX_LIST_PAGE),
        stato: str = Query("", pattern=r"^(?:" + "|".join(work.STATES) + r")?$"),
        autore: int = Query(0, ge=0, le=2**63 - 1),
    ):
        return home(request, pagina, state=stato, owner_id=autore)

    @router.get("/importazioni/template", name="import_template")
    def template():
        return FileResponse(PROJECT_DIR/"template"/"Atlante_Fondo_template.xlsx", filename="Atlante_Fondo_template.xlsx")

    def stage(request, form):
        csrf = guard_form(request, form)
        files = form.getlist("file")
        if len(files) != 1 or not isinstance(files[0], UploadFile):
            raise UploadError("Scegli un solo file Excel supportato.")
        filename, raw = excel_filename(files[0].filename), read_excel_upload(files[0].file)
        result = work.validate(raw, filename, engine)
        if result.update_existing and request.state.user.role != "admin":
            raise UploadError("Per proporre nuovi documenti usa il template dei contributi. Gli aggiornamenti con ID di catalogo sono riservati agli amministratori.", 403)
        with authorized_write(engine, request, csrf) as db:
            identity, revision = work.start(db, request.state.user, filename, raw, result)
        if not result.repeated:
            previews.put(identity, revision, result)
        return redirect_to_preview(request, identity)

    @router.post("/importazioni", name="import_upload")
    async def upload(request: Request):
        try:
            async with import_form(request, upload=True) as form:
                return await run_in_threadpool(stage, request, form)
        except (UploadError, HTTPException) as exc:
            return await run_in_threadpool(home, request, error=str(exc) if isinstance(exc, UploadError) else exc.detail,
                                           status=exc.status if isinstance(exc, UploadError) else exc.status_code)
        except SQLAlchemyError as exc:
            if not catalogue_busy(exc):
                raise
            return await run_in_threadpool(home, request, error="Il catalogo è temporaneamente occupato. Riprova tra poco.", status=409)

    def archived_comparison(record, event, page):
        target = work.version_report(engine, record.id, event.id, action=event.action)
        if target:
            submitted = work.version_report(engine, record.id, action="submitted", before=event.id)
            return compare_contribution(submitted, target, page,
                                        authors=work.field_authors(engine, record.id, event.id))

    def review_snapshot(request, draft_id, event_id, page, action):
        record = lookup(request, draft_id)
        item = work.event_details(engine, record.id, event_id, action)
        if item is None:
            raise AccessError(404, "Versione del contributo non disponibile.")
        event, author = item
        return render_contribution(request, "contribution_review_snapshot.html", record=record, comparison_event=event,
                      author=author, comparison=archived_comparison(record, event, page))

    @router.get("/importazioni/{draft_id}/restituzioni/{event_id}", name="return_comparison")
    def review_return(request: Request, draft_id: str, event_id: int, pagina_modifiche: int = Query(1, ge=1)):
        return review_snapshot(request, draft_id, event_id, pagina_modifiche, "returned")

    @router.get("/importazioni/{draft_id}/ritiri/{event_id}", name="withdrawal_comparison")
    def review_withdrawal(request: Request, draft_id: str, event_id: int, pagina_modifiche: int = Query(1, ge=1)):
        return review_snapshot(request, draft_id, event_id, pagina_modifiche, "withdrawn")

    def show(request, record, *, notice="", severity="status", failed=False, status=200, comparison_page=1,
             page=1, attention=False, line=0, id_page=1, jump=None, pending_decision="", history_page=1):
        user = request.state.user
        editable = work.can_edit(record, user)
        feedback_actions = {
            "returned": ("returned", "clarified"), "pending": ("submitted",), "rejected": ("rejected",),
            "published": ("published",), "unchanged": ("published",),
        }.get(record.state, ())
        summary_actions = set(feedback_actions)
        if editable:
            summary_actions.add("created")
        if record.state == "draft":
            summary_actions.add("withdrawn")
        if record.state in {"rejected", "published", "unchanged"}:
            summary_actions.add("submitted")
        events, latest, history_page, history_pages = work.timeline_page(
            engine, record.id, history_page, actions=summary_actions,
        )
        # The summary stays the same on every page of the timeline.
        feedback = max((latest[action] for action in feedback_actions if action in latest),
                       key=lambda item: item[0].id, default=None)
        context = dict(record=record, events=events, history_page=history_page, history_pages=history_pages,
                       history_start=(history_page - 1) * work.HISTORY_PAGE_SIZE + 1,
                       editorial_draft=work.decision_draft(record, user), csrf=request.state.csrf,
                       notice=notice, severity="error" if status >= 400 else severity, feedback=feedback,
                       can_withdraw=work.can_withdraw(record, user), can_clarify=work.can_clarify(record, user))
        if user.role == "admin" and record.state == "pending" and pending_decision in DECISION_CONFIRMATION:
            context.update(pending_decision=pending_decision, decision_confirmation=DECISION_CONFIRMATION[pending_decision])
        context["uploader"] = latest.get("created", (None, ""))[1]
        context["withdrawal_event"] = latest.get("withdrawn", (None, ""))[0]
        latest_return, return_author = latest.get("returned", (None, ""))
        if latest_return:
            context.update(return_comparison=archived_comparison(record, latest_return, comparison_page),
                           return_event=latest_return, return_author=return_author)
        context["can_open_request"] = editable or record.state == "returned"
        if not editable:
            if record.state == "rejected":
                context["last_submission"] = latest.get("submitted", (None, ""))[0]
            if jump is not None and record.state == "returned" and latest_return:
                archived = work.version_report(engine, record.id, latest_return.id, action="returned")
                context["archived_row"] = next((r for r in (archived or {}).get("rows", ()) if r["line"] == jump), None)
                if not context["archived_row"]:
                    context.update(notice="Riga non disponibile nella versione restituita.", severity="warning")
            report = work.version_report(engine, record.id, action="published") if record.state in {"published", "unchanged"} else None
            comparison = None
            if report and "submitted" in latest and "published" in latest:
                submitted = work.version_report(engine, record.id, latest["submitted"][0].id, action="submitted")
                publication = latest["published"][0]
                comparison = compare_contribution(submitted, report, comparison_page, published=True,
                                                  authors=work.field_authors(engine, record.id, publication.id))
            unchanged = list(dict.fromkeys(plan["id_catalogo"] for plan in (report or {}).get("piano", ())
                                           if plan.get("operazione") == "invariato" and plan.get("id_catalogo")))
            id_pages = max(1, (len(unchanged) + REVIEW_PAGE_SIZE - 1) // REVIEW_PAGE_SIZE)
            id_page = min(id_page, id_pages)
            return render_contribution(request, "contribution_detail.html", **context, status=status, comparison=comparison,
                          totals=publication_totals(report),
                          unchanged_ids=unchanged[(id_page-1)*REVIEW_PAGE_SIZE:id_page*REVIEW_PAGE_SIZE],
                          unchanged_total=len(unchanged), id_page=id_page, id_pages=id_pages,
                          results_url=import_results_url(record.decisions["sha256"]))
        decisions = ReviewDecisions.from_mapping(record.decisions)
        result = None if failed else previews.get(record.id, record.revision)
        if result is None:
            result = work.validate(workbook(request, record), record.filename, engine, decisions)
            previews.put(record.id, record.revision, result)
        draft = work.Preview(record.id, record.filename, record.revision, result, decisions, notice, failed)
        admin = user.role == "admin"
        paged = review_is_paged(result, decisions)
        if jump is not None:
            actual = next((r for r in result.rows if r.line == jump), None)
            if actual is None:
                context.update(notice="Questa riga Excel non contiene un documento del contributo.", severity="warning")
            else:
                line, attention = actual.line, False
                page = sorted(r.line for r in result.rows).index(line) // REVIEW_PAGE_SIZE + 1
                context["jump_line"] = line
        view = review_view(result, decisions, admin=admin, detail_lines={line} if paged else None)
        to_review = [r for r in view.rows if r["attention"]]
        filtered = [r for r in view.rows if r["attention"] or r["line"] == line] if attention else view.rows
        pages = max(1, (len(filtered) + REVIEW_PAGE_SIZE - 1) // REVIEW_PAGE_SIZE)
        page = min(page, pages)
        visible = filtered[(page - 1) * REVIEW_PAGE_SIZE:page * REVIEW_PAGE_SIZE]
        shown_lines = {r["line"] for r in visible}
        if not paged:
            # Keep local editors in the form when switching views, even with unsaved edits.
            visible = view.rows
        lines = {row["line"] for row in visible}
        groups = [case for case in view.file_duplicate_cases if not lines.isdisjoint(case["righe"])]
        return render_contribution(request, "import_preview.html", **context, draft=draft, status=status,
                      show_submission_note=work.can_leave_review_note(record, user),
                      has_shown_group=any(not shown_lines.isdisjoint(c["righe"]) for c in groups),
                      to_review=to_review, shown_lines=shown_lines, pending_lines={r["line"] for r in to_review},
                      paged=paged, page=page, pages=pages, attention=attention, line=line,
                      visible=visible, visible_lines=lines, visible_groups=groups, view=view, reason_labels=REASON_LABELS,
                      can_confirm=(result.ok if admin else can_send(result)) and not failed,
                      editorial_errors=not result.ok and can_send(result))

    @router.get("/importazioni/{draft_id}", name="import_preview")
    def preview(request: Request, draft_id: str, verifica: str = "", pagina_modifiche: int = Query(1, ge=1),
                pagina: int = Query(1, ge=1), segnalate: bool = False, riga: int = Query(0, ge=0),
                pagina_schede: int = Query(1, ge=1), vai_riga: str | None = None,
                decisione_da_confermare: str = "", pagina_cronologia: int = Query(1, ge=1)):
        notices = {"riunita":"Modifiche riunite e salvate in bozza. Controlla il risultato prima di proseguire.",
                   "salvata":"Scelte salvate. Controlla l’anteprima aggiornata.",
                   "cambiata":"Alcune scelte sono cambiate. Rileggi l’anteprima.",
                   "da_riconfermare":"L’anteprima è cambiata. Controlla i dati aggiornati prima di confermare di nuovo.",
                   "ritirato":"Contributo ritirato. Puoi correggerlo e inviarlo di nuovo.",
                   "precisazione":"Precisazione aggiunta alla richiesta di correzioni."}
        notice, severity = notices.get(verifica, ""), "warning" if verifica in {"cambiata", "da_riconfermare"} else "status"
        try:
            jump = requested_excel_row(vai_riga)
        except ValueError as exc:
            jump, notice, severity = None, str(exc), "warning"
        return show(request, lookup(request, draft_id), notice=notice, comparison_page=pagina_modifiche,
                    page=pagina, attention=segnalate, line=riga, id_page=pagina_schede, jump=jump,
                    pending_decision=decisione_da_confermare, history_page=pagina_cronologia, severity=severity)

    @router.get("/importazioni/{draft_id}/vocabolari", name="import_editor_vocabulary")
    def vocab(request: Request, draft_id: str):
        lookup(request, draft_id)
        from .parameter_vocabulary import vocabulary_for_session
        with Session(engine) as db:
            return JSONResponse(editor_vocabulary(territory_index(db), vocabulary_for_session(db)), headers=PRIVATE_HEADERS)

    def recovery_page(request, record, form, notice="", conflicts=()):
        inputs = [(k, v) for k, v in form.multi_items() if k != "confrontata" and not k.startswith("conflitto:")]
        recovery = []
        names = {"nota": "Nota", "posizione": "Riga e campo", "bozza_motivo": "Motivo della decisione",
                 "bozza_posizione": "Riga e campo"}
        selected = set(form.getlist("manuale"))
        for k, v in inputs:
            if k in names and v:
                recovery.append((names[k], v))
            elif k.startswith("valore:") and (k[7:] in selected or form.get("campi_testuali")):
                line, sep, name = k[7:].partition(":")
                if sep and line.isdecimal():
                    recovery.append((f"Riga {line} · {field_label(name)}", v))
            elif k.startswith(("doppione:", "doppione-file:", "scelta:", "motivo:")) and v:
                recovery.append(("Scelta sul doppione", v))
        response = render_contribution(request, "contribution_conflict.html", record=record, conflicts=conflicts,
                          inputs=inputs, recovery=recovery, notice=notice, status=409,
                          decision_confirmation=DECISION_CONFIRMATION.get(form.get("decisione_da_confermare")))
        response.headers["X-Review-Conflict"] = "1"
        return response

    def handle(request, identity, form, action):
        csrf = guard_form(request, form)
        record = lookup(request, identity)
        user = request.state.user
        stale = not same_token(record.revision, form.get("revisione"))
        pending_decision = action if stale and action in DECISION_CONFIRMATION else ""
        if action == "decision_draft" or pending_decision:
            if user.role != "admin":
                raise AccessError(403, "La decisione è riservata agli amministratori.")
            form = FormData([(k, v) for k, v in form.multi_items()
                             if k not in {"nota", "posizione", "decisione_da_confermare"}] +
                            [("bozza_motivo", form.get("nota", "")), ("bozza_posizione", form.get("posizione", "")),
                             ("decisione_da_confermare", pending_decision)])
            action = "check"
        base = None
        if stale:
            if action not in {"check", "confirm"}:
                return show(request, record, notice="La pagina era superata. Controlla la versione corrente.", status=409)
            if work.can_edit(record, user):
                base = work.revision_base(engine, identity, form.get("revisione", ""))
            if not base:
                return recovery_page(request, record, form, "La fase di revisione è cambiata o la versione di partenza non è disponibile. Puoi copiare i valori digitati prima di aprire la pratica corrente.")
            action = "check"
        raw = None

        def validate(decisions):
            nonlocal raw
            if raw is None:
                raw = workbook(request, record)
            return work.validate(raw, record.filename, engine, decisions)

        if action == "withdrawn":
            if not work.can_withdraw(record, user):
                raise AccessError(403, "Puoi ritirare solo un tuo contributo in attesa di approvazione.")
            result = validate(ReviewDecisions.from_mapping(record.decisions))
            snapshot = None
            unavailable = {"catalogue_preview_error", "invalid_reference", "invalid_parameter_vocabulary"}
            if result.parse_complete and result.rows and not any(issue.code in unavailable for issue in result.errors):
                snapshot = {"rapporto": result.payload()}
            with authorized_write(engine, request, csrf) as db:
                work.transition(db, record, user, "withdrawn", snapshot=snapshot)
            target = preview_url(request, identity).include_query_params(verifica="ritirato")
            return RedirectResponse(target, status_code=303, headers=PRIVATE_HEADERS)
        location, note = form.get("posizione", "").strip(), form.get("nota", "").strip()
        if action in {"check", "confirm"}:
            if not work.can_leave_review_note(record, user):
                note = ""
            elif "nota" not in form:
                note = base["note"] if base else record.draft_note
        if len(location)>160 or len(note)>2000:
            return show(request, record, notice="Usa fino a 160 caratteri per la posizione e 2.000 per la nota.", status=422)
        if action == "clarified":
            if not work.can_clarify(record, user):
                raise AccessError(403, "Puoi aggiungere una precisazione finché il contributo attende correzioni.")
            if not note:
                return show(request, record, notice="Scrivi la precisazione prima di inviarla.", status=422)
            with authorized_write(engine, request, csrf) as db:
                work.transition(db, record, user, "clarified", note=note, location=location)
            target = preview_url(request, identity).include_query_params(verifica="precisazione")
            return RedirectResponse(target, status_code=303, headers=PRIVATE_HEADERS)
        if not work.can_edit(record, user):
            raise AccessError(403, "Il contributo è in sola lettura in questa fase.")
        old = ReviewDecisions.from_mapping(record.decisions)
        current = previews.get(record.id, record.revision) if action == "check" else None
        if current is None:
            current = validate(old)
        if action in {"returned", "rejected"}:
            if user.role != "admin" or record.state != "pending":
                raise AccessError(403, "La decisione richiede un contributo in attesa e un amministratore.")
            if not note:
                return show(request, record, notice="Indica il motivo della decisione.", status=422)
            if record.draft_note:
                note += "\n\nNota per il contributore · " + record.draft_note
            with authorized_write(engine, request, csrf) as db:
                work.transition(db, record, user, action, old, current, note=note, location=location)
            return redirect_to_preview(request, identity)
        try:
            review = prepare_review(record, user, form, base, old, current, validate, note)
        except ReviewFormError as exc:
            if exc.recover:
                return recovery_page(request, record, form, str(exc), conflicts=exc.conflicts)
            return show(request, record, notice=str(exc), status=422)
        result, decisions, notice = review.result, review.decisions, review.notice
        note = review.note if work.can_leave_review_note(record, user) else ""
        checked = (decisions == old and same_token(result.approval_hash, form.get("impronta")) and not notice)
        eligible = result.ok if user.role == "admin" else can_send(result)
        if action != "confirm" or not checked or not eligible:
            changes = (reviewed_field_changes(current, result)
                       if user.role == "admin" and record.state == "pending" and decisions != old else None)
            with authorized_write(engine, request, csrf) as db:
                revision = work.transition(db, record, user, "checked", decisions, result,
                                           draft_note=note, editorial_draft=review.editorial, field_changes=changes)
            previews.put(identity, revision, result)
            if action == "check" and request.headers.get("x-review-save") == "1":
                return JSONResponse({"revision": revision, "changed": bool(notice or stale)}, headers=PRIVATE_HEADERS)
            target = preview_url(request, identity).include_query_params(
                pagina=review.page, segnalate=int(review.attention), riga=review.line)
            pending_decision = form.get("decisione_da_confermare", "")
            if user.role == "admin" and record.state == "pending" and pending_decision in DECISION_CONFIRMATION:
                target = target.include_query_params(decisione_da_confermare=pending_decision)
                if notice:
                    target = target.include_query_params(verifica="cambiata")
                target = target.replace(fragment="decisione-contributo")
            else:
                verification = "cambiata" if notice else "riunita" if stale else "salvata"
                if action == "confirm" and not checked and not notice:
                    verification = "da_riconfermare"
                target = target.include_query_params(verifica=verification)
            return RedirectResponse(target, status_code=303, headers=PRIVATE_HEADERS)
        if user.role != "admin":
            with authorized_write(engine, request, csrf) as db:
                work.transition(db, record, user, "submitted", decisions, result, note=note)
            return redirect_to_preview(request, identity)
        try:
            publish_contribution(engine, record, user, decisions, result, note,
                                 authorize=lambda db: require_current_session(db, request, csrf))
        except (CSVImportError, CSVValidationError) as exc:
            cause = exc.__cause__
            if isinstance(cause, (AccessError, work.StaleContribution)):
                raise cause
            LOG.exception("Pubblicazione interrotta per %s", identity)
            message = ("Il catalogo è temporaneamente occupato. Riprova tra poco." if catalogue_busy(cause or exc)
                       else "Pubblicazione annullata. Verifica di nuovo i dati e il confronto con il catalogo.")
            return show(request, record, notice=message, failed=True, status=409)
        return redirect_to_preview(request, identity)

    async def process(request, identity, action):
        try:
            async with import_form(request) as form:
                if action == "decision":
                    action = form.get("decisione", "")
                    if action not in {"returned", "rejected", "decision_draft"}:
                        raise AccessError(422, "Seleziona una decisione disponibile.")
                try:
                    return await run_in_threadpool(handle, request, identity, form, action)
                except work.StaleContribution:
                    if action not in {"check", "confirm", "decision_draft", "returned", "rejected"}:
                        raise
                    try:
                        return await run_in_threadpool(handle, request, identity, form, action)
                    except work.StaleContribution:
                        return await run_in_threadpool(recovery_page, request, lookup(request, identity), form,
                                                       "La pratica è stata modificata di nuovo. Conserva i valori digitati e riapri la versione corrente.")
        except HTTPException as exc:
            if exc.status_code != 413:
                raise
            return await run_in_threadpool(
                show, request, lookup(request, identity), status=413, severity="warning",
                notice="Il modulo è troppo grande. Usa Indietro per recuperare il testo digitato. "
                       "Apri e salva una riga alla volta oppure riduci la lunghezza dei campi.",
            )
        except work.StaleContribution:
            return await run_in_threadpool(show, request, lookup(request, identity), notice="Il contributo è già cambiato. Rileggi la versione corrente.", status=409)
        except SQLAlchemyError as exc:
            if not catalogue_busy(exc):
                raise
            return await run_in_threadpool(show, request, lookup(request, identity), notice="Il catalogo è temporaneamente occupato. Riprova tra poco.", failed=True, status=409)

    @router.post("/importazioni/{draft_id}/rivalida", name="import_recheck")
    async def revalidate(request: Request, draft_id: str):
        return await process(request, draft_id, "check")

    @router.post("/importazioni/{draft_id}/conferma", name="import_confirm")
    async def confirm(request: Request, draft_id: str):
        return await process(request, draft_id, "confirm")

    @router.post("/importazioni/{draft_id}/decisione", name="contribution_review")
    async def decision(request: Request, draft_id: str):
        return await process(request, draft_id, "decision")

    @router.get("/importazioni/{draft_id}/ritira", name="contribution_withdraw_review")
    def withdraw_review(request: Request, draft_id: str):
        record = lookup(request, draft_id)
        if not work.can_withdraw(record, request.state.user):
            return show(request, record, notice="Puoi ritirare solo un tuo contributo in attesa di approvazione.", status=409)
        return render_contribution(request, "contribution_withdraw.html", record=record, csrf=request.state.csrf)

    @router.post("/importazioni/{draft_id}/ritira", name="contribution_withdraw")
    async def withdraw(request: Request, draft_id: str):
        return await process(request, draft_id, "withdrawn")

    @router.post("/importazioni/{draft_id}/precisazione", name="contribution_clarify")
    async def clarify(request: Request, draft_id: str):
        return await process(request, draft_id, "clarified")

    @router.get("/importazioni/{draft_id}/originale", name="contribution_file")
    def original(request: Request, draft_id: str):
        record = lookup(request, draft_id)
        return Response(workbook(request, record), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers=PRIVATE_HEADERS | {"Content-Disposition": "attachment; filename*=UTF-8''" + quote(record.filename, safe="")})

    @router.get("/importazioni/{draft_id}/rapporto", name="import_preview_report")
    def report(request: Request, draft_id: str, versione: int | None = Query(None, ge=1)):
        record = lookup(request, draft_id)
        if versione or record.state in {"pending", "published", "unchanged", "rejected"}:
            action = "submitted" if record.state == "rejected" and versione is None else None
            archived = work.version_report(engine, record.id, versione, action=action)
            if archived:
                return download(archived)
            if versione or action == "submitted":
                raise AccessError(404, "Il rapporto di questa versione non è disponibile.")
        decisions = ReviewDecisions.from_mapping(record.decisions)
        result = previews.get(record.id, record.revision)
        if result is None:
            result = work.validate(workbook(request, record), record.filename, engine, decisions)
        return download(result.payload())

    @router.get("/importazioni/{draft_id}/avvisi", name="contribution_warnings")
    def warnings(request: Request, draft_id: str, pagina: int = Query(1, ge=1)):
        record = lookup(request, draft_id)
        if record.state not in {"published", "unchanged"}:
            raise AccessError(404, "La verifica del contributo non è conclusa.")
        report = work.version_report(engine, record.id, action="published")
        issues = (report or {}).get("issues")
        archived_warnings = [issue for issue in (issues or ()) if issue.get("severity") == "warning"]
        total = len(archived_warnings)
        page_size = work.HISTORY_PAGE_SIZE
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(pagina, pages)
        start = (page - 1) * page_size
        return render_contribution(
            request, "contribution_warnings.html", record=record, available=issues is not None,
            warnings=archived_warnings[start:start + page_size], total=total, page=page, pages=pages,
            back_url=preview_url(request, draft_id).replace(fragment="cronologia-contributo"),
        )

    @router.get("/importazioni/{draft_id}/correzioni", name="contribution_corrections")
    def corrections(request: Request, draft_id: str, pagina: int = Query(1, ge=1),
                    sezione: str = Query("", pattern="^(importazione|accorpamenti)?$")):
        record = lookup(request, draft_id)
        if record.state != "published":
            raise AccessError(404, "Il contributo non è stato pubblicato.")
        admin = request.state.user.role == "admin"
        details = import_history_page(engine, record.decisions["sha256"], sezione, pagina, include_merges=admin)
        if details is None:
            raise AccessError(404, "Importazione non trovata.")
        return render_contribution(request, "import_correction_history.html", **details, show_merge_history=admin,
                      back_url=preview_url(request, draft_id), back_label="Torna al contributo")

    @router.get("/storico/{checksum}", name="archived_import")
    def archived_import(request: Request, checksum: str):
        batch = saved_import(engine, checksum) if len(checksum) == 64 else None
        if batch is None:
            raise AccessError(404, "Importazione non trovata.")
        return render_contribution(request, "import_batch_detail.html", batch=batch, results_url=import_results_url(checksum))

    @router.get("/storico/{checksum}/rapporto", name="import_history_report")
    def history(request: Request, checksum: str, vista: str = "json", pagina: int = Query(1, ge=1),
                sezione: str = Query("", pattern="^(importazione|accorpamenti)?$")):
        if vista == "correzioni":
            details = import_history_page(engine, checksum, sezione, pagina)
            if details is not None:
                return render_contribution(request, "import_correction_history.html", **details, show_merge_history=True,
                              back_url=ContributionNavigation(request).detail("archived_import", checksum=checksum), back_label="Torna all’importazione")
        else:
            result = import_report(engine, checksum) if len(checksum) == 64 else None
            if result is not None:
                return download(result)
        raise AccessError(404, "Importazione non trovata.")

    register_merge_routes(router, engine, render, redirect, guard_form, download)
    register_document_edit_routes(router, engine, render, redirect, guard_form)
    register_vocabulary_routes(router, engine, render, guard_form)
    app.include_router(router)

    @app.api_route("/curatela/{subpath:path}", methods=["GET", "POST"], include_in_schema=False)
    async def redirect_legacy_management(request: Request, subpath: str):
        path = f"{catalogue_management_path(request)}/{quote(subpath)}"
        return RedirectResponse(urlunsplit(("", "", path, request.url.query, "")), status_code=308, headers=PRIVATE_HEADERS)
