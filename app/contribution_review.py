"""Prepare editorial choices and publish a reviewed contribution atomically."""
from dataclasses import dataclass, replace

from . import contributions as work
from .access_web import AccessError
from .contribution_merge import merge_edits
from .excel_upload import MAX_FORM_BYTES
from .import_assistance import ReviewDecisions
from .import_preview import decisions_from_form
from .import_reporting import ValidationResult
from .importer import commit_import
from .web_previews import same_token

REVIEW_PAGE_SIZE = 25


def review_is_paged(result, decisions):
    if len(result.rows) > REVIEW_PAGE_SIZE:
        return True
    # URL encoding can triple the text size. Leave room for control names and review choices.
    budget = MAX_FORM_BYTES // 2
    for row in result.rows:
        manual, reason = decisions.manual.get(row.key, ({}, ""))
        inherited = (row.before or {}) if row.operation == "modifica" else {}
        values = (*row.raw.values(), *manual.values(), *inherited.values(), reason)
        budget -= sum(3 * len(value.encode("utf-8")) + 64 for value in values if isinstance(value, str))
        if budget <= 0:
            return True
    return False


class ReviewFormError(ValueError):
    def __init__(self, message, *, recover, conflicts=()):
        super().__init__(message)
        self.recover = recover
        self.conflicts = conflicts


@dataclass(frozen=True)
class PreparedReview:
    result: ValidationResult
    decisions: ReviewDecisions
    notice: str
    note: str
    editorial: dict | None
    line: int
    page: int
    attention: bool


def prepare_review(record, user, form, base, old, current, validate, note):
    saved_private = work.decision_draft(record, user)
    base_private = base["private"].get(str(user.id), {}) if base else saved_private
    editorial = None
    if "bozza_posizione" in form or "bozza_motivo" in form:
        if user.role != "admin" or record.state != "pending":
            raise AccessError(403, "La motivazione in bozza è riservata alla revisione amministrativa.")
        editorial = {"location": form.get("bozza_posizione", base_private.get("location", "")).strip(),
                     "reason": form.get("bozza_motivo", base_private.get("reason", "")).strip()}
        if len(editorial["location"]) > 160 or len(editorial["reason"]) > 2000:
            raise ReviewFormError("Usa fino a 160 caratteri per la posizione e 2.000 per il motivo.", recover=True)
    starting = ReviewDecisions.from_mapping(base["decisions"]) if base else old
    initial = validate(starting) if starting != old else current
    try:
        line = int(form.get("riga_aperta", 0))
        page = max(1, int(form.get("pagina", 1)))
        attention = form.get("segnalate") == "1"
        detail_lines = {line} if review_is_paged(initial, starting) else None
        proposed = decisions_from_form(form, initial, starting, detail_lines=detail_lines)
    except ValueError as exc:
        raise ReviewFormError(str(exc), recover=base is not None) from exc
    if user.role != "admin":
        if any(key.startswith("doppione:") for key in form.keys()):
            raise AccessError(403, "La decisione sui doppioni con il catalogo spetta all’amministratore.")
        proposed = replace(proposed, duplicates=starting.duplicates)
    if base:
        proposed, notes, conflicts = merge_edits(
            starting, proposed, old, {"note": base["note"], **base_private},
            {"note": note, **(base_private if editorial is None else editorial)},
            {"note": record.draft_note, **saved_private}, (initial, current),
            form if same_token(record.revision, form.get("confrontata")) else {})
        if conflicts:
            raise ReviewFormError("", recover=True, conflicts=conflicts)
        note = notes.pop("note", "")
        editorial = notes if user.role == "admin" and record.state == "pending" else None
    if proposed == old and not any(i.code in work.OBSOLETE for i in current.errors):
        result, decisions, notice = current, old, ""
    else:
        result, decisions, notice = work.recheck(validate, proposed)
    return PreparedReview(result, decisions, notice, note, editorial, line, page, attention)


def publish_contribution(engine, record, user, decisions, result, note, *, authorize):
    result.reviewer = user.username

    def publish(db, repeated):
        work.transition(
            db, record, user, "existing" if repeated else "published", decisions, result, note=note,
            catalogue_changed=bool(result.inserted or result.updated or result.reconciled),
            snapshot={"decisioni": work.encode(decisions), "impronta": result.approval_hash,
                      "rapporto": result.payload()},
        )

    commit_import(result, None, approved_plan=result.approval_hash, engine=engine,
                  on_commit=publish, authorize=authorize)
