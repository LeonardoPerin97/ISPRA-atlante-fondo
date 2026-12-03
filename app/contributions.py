"""Durable Excel contributions and version-checked editorial transitions."""
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import secrets

from sqlalchemy import case, func, literal, select, union_all, update
from sqlalchemy.orm import Session

from .contribution_policy import next_state
from .database import EDITORIAL_CONTINUATIONS, discard_review_bases, read_only_catalogue

from .import_assistance import ReviewDecisions
from .import_validation import validate_workbook
from .excel_upload import SHEET_LIMITS
from .models import Account, Contribution, ContributionEvent, ImportBatch

STATES = {"draft": "Bozza", "pending": "In attesa di approvazione", "returned": "Correzioni richieste",
          "rejected": "Respinto", "published": "Pubblicato", "existing": "File già importato",
          "unchanged": "Verifica conclusa, nessuna modifica"}
ACTIONS = {"created": "Bozza creata", "checked": "Scelte verificate", "submitted": "Inviato per approvazione",
           "returned": "Correzioni richieste", "rejected": "Respinto", "published": "Pubblicato",
           "existing": "File già importato", "withdrawn": "Ritirato per correzioni",
           "clarified": "Precisazione aggiunta"}
LIST_PAGE_SIZE = 25
HISTORY_PAGE_SIZE = 25


class StaleContribution(ValueError):
    pass


def encode(decisions):
    return {"sha256": decisions.sha256, "revisore": decisions.reviewer, "conferma": sorted(decisions.accepted),
            "manuali": [{"foglio": sheet, "riga": line, "campi": fields, "motivo": reason}
                        for (sheet, line), (fields, reason) in sorted(decisions.manual.items())],
            "duplicati": [{"id": key, "azione": d.action, "id_catalogo": d.target, "campi": d.fields,
                           "motivo": d.reason} for key, d in decisions.duplicates.items()],
            "duplicati_nel_file": decisions.file_duplicates}


def validate(raw, filename, engine, decisions=None):
    return validate_workbook(raw, filename, engine, decisions=decisions, limits=SHEET_LIMITS)


OBSOLETE = {"review_proposal_changed", "duplicate_case_changed", "file_duplicate_case_changed"}


def recheck(validate_current, decisions):
    result = validate_current(decisions)
    obsolete = {i.value for i in result.errors if i.code in OBSOLETE}
    if not obsolete:
        return result, decisions, ""
    decisions = replace(decisions, accepted=decisions.accepted - obsolete,
                        duplicates={k:v for k,v in decisions.duplicates.items() if k not in obsolete},
                        file_duplicates={k:v for k,v in decisions.file_duplicates.items() if k not in obsolete})
    return validate_current(decisions), decisions, "Alcune scelte sono cambiate. Rileggi l’anteprima."


def can_edit(item, user):
    return ((item.owner_id == user.id and item.state in {"draft", "returned"})
            or (user.role == "admin" and item.state == "pending"))


def can_withdraw(item, user):
    return user.role == "contributore" and item.owner_id == user.id and item.state == "pending"


def can_clarify(item, user):
    return user.role == "admin" and item.state == "returned"


def can_leave_review_note(item, user):
    return user.role == "contributore" or (item.state == "pending" and item.owner_id != user.id)


def visible(query, user):
    return query if user.role == "admin" else query.where(Contribution.owner_id == user.id)


def find(engine, identity, user):
    with Session(engine) as db:
        return db.scalar(visible(select(Contribution).where(Contribution.id == identity), user))


def original_workbook(engine, identity, user):
    with Session(engine) as db:
        return db.scalar(visible(select(Contribution.workbook).where(Contribution.id == identity), user))


def listing(engine, user, page, *, state="", owner_id=0):
    records = visible(select(
        Contribution.id, Contribution.filename, Account.username.label("author"),
        Contribution.state, Contribution.updated_at, literal(False).label("legacy"),
    ).join(Account, Account.id == Contribution.owner_id), user)
    with read_only_catalogue(engine=engine) as db:
        authors = []
        if user.role == "admin":
            authors = db.execute(select(Account.id, Account.username)
                                 .join(Contribution, Account.id == Contribution.owner_id)
                                 .distinct().order_by(Account.username)).all()
            if owner_id:
                records = records.where(Contribution.owner_id == owner_id)
            else:
                records = union_all(records, _unmatched_imports(db))
        entries = records.subquery()
        counts = db.execute(select(entries.c.state, func.count()).group_by(entries.c.state))
        counts = dict(counts.all())
        query = select(entries)
        if state:
            query = query.where(entries.c.state == state)
        if user.role == "admin":
            query = query.order_by(case((entries.c.state == "pending", 0), else_=1))
        query = query.order_by(entries.c.updated_at.desc(), entries.c.id).offset((page - 1) * LIST_PAGE_SIZE).limit(LIST_PAGE_SIZE + 1)
        rows = db.execute(query).all()
        identities = [row.id for row in rows if not row.legacy and row.state in {"published", "unchanged"}]
        totals = _publication_counts(db, identities)
        return rows, counts, authors, totals


def _unmatched_imports(db):
    checksum = Contribution.decisions["sha256"].as_string()
    published = select(checksum).where(Contribution.state == "published", checksum.is_not(None))
    imported_at = ImportBatch.imported_at
    if db.get_bind().dialect.name == "postgresql":
        imported_at = func.timezone("UTC", imported_at)
    return select(
        ImportBatch.sha256, ImportBatch.filename, literal(None), literal("published"), imported_at, literal(True),
    ).where(ImportBatch.source_format != "web", ImportBatch.sha256.not_in(published))


def _publication_counts(db, identities):
    if not identities:
        return {}
    totals = ContributionEvent.snapshot["rapporto"]["import"]
    events = db.execute(select(
        ContributionEvent.contribution_id,
        totals["inserted"].as_integer(),
        totals["updated"].as_integer(),
    ).where(ContributionEvent.contribution_id.in_(identities), ContributionEvent.action == "published")
     .order_by(ContributionEvent.id))
    return {identity: (inserted, updated) for identity, inserted, updated in events}


def _events(identity):
    return select(ContributionEvent, Account.username).join(
        Account, Account.id == ContributionEvent.actor_id,
    ).where(ContributionEvent.contribution_id == identity)


def event_details(engine, identity, event_id, action):
    with Session(engine) as db:
        return db.execute(_events(identity).where(
            ContributionEvent.id == event_id, ContributionEvent.action == action,
        )).first()


def timeline_page(engine, identity, page, *, actions=()):
    with read_only_catalogue(engine=engine) as db:
        query = _events(identity)
        ordered = query.order_by(ContributionEvent.id.desc())
        if page == 1:
            entries = db.execute(ordered.limit(HISTORY_PAGE_SIZE + 1)).all()
            if len(entries) <= HISTORY_PAGE_SIZE:
                latest = {event.action: (event, actor) for event, actor in reversed(entries)
                          if event.action in actions}
                return entries, latest, 1, 1
        count = db.scalar(select(func.count()).select_from(ContributionEvent).where(
            ContributionEvent.contribution_id == identity,
        ))
        pages = max(1, (count + HISTORY_PAGE_SIZE - 1) // HISTORY_PAGE_SIZE)
        if page == 1:
            entries = entries[:HISTORY_PAGE_SIZE]
        else:
            page = min(page, pages)
            entries = db.execute(ordered.offset((page - 1) * HISTORY_PAGE_SIZE).limit(HISTORY_PAGE_SIZE)).all()
        latest = {}
        if actions:
            last_ids = select(func.max(ContributionEvent.id)).where(
                ContributionEvent.contribution_id == identity, ContributionEvent.action.in_(actions),
            ).group_by(ContributionEvent.action)
            latest = {event.action: (event, actor) for event, actor in
                      db.execute(query.where(ContributionEvent.id.in_(last_ids)))}
        return entries, latest, page, pages


def start(db, user, filename, raw, result):
    decisions = ReviewDecisions(result.sha256, "", frozenset(), {})
    state = "existing" if result.repeated else "draft"
    identity = secrets.token_urlsafe(24)
    revision = secrets.token_urlsafe(18)
    db.add(Contribution(id=identity, owner_id=user.id, filename=filename, workbook=raw, state=state,
                        revision=revision, decisions=encode(decisions),
                        row_count=len(result.rows), warnings=len(result.warnings)))
    db.flush()
    db.add(ContributionEvent(contribution_id=identity, actor_id=user.id,
                             action="existing" if result.repeated else "created"))
    return identity, revision


def decision_draft(record, user):
    return (record.decision_drafts or {}).get(str(user.id), {}) if user.role == "admin" and record.state == "pending" else {}


def revision_base(engine, identity, revision):
    """Recover a rendered revision only within the current editing phase."""
    with Session(engine) as db:
        boundary = db.scalar(select(func.max(ContributionEvent.id)).where(
            ContributionEvent.contribution_id == identity, ContributionEvent.action.not_in(EDITORIAL_CONTINUATIONS)))
        query = select(ContributionEvent.snapshot["base"]).where(
            ContributionEvent.contribution_id == identity, ContributionEvent.id > (boundary or 0),
            ContributionEvent.action.in_(EDITORIAL_CONTINUATIONS),
            ContributionEvent.snapshot["base"]["revision"].as_string() == revision)
        return db.scalar(query.limit(1))


def transition(db, original, user, action, decisions=None, result=None, *, note="", location="",
               snapshot=None, draft_note=None, editorial_draft=None, field_changes=None,
               catalogue_changed=True):
    state = next_state(original.state, action, catalogue_changed=catalogue_changed)
    changes = {
        "state": state, "revision": secrets.token_urlsafe(18),
        "updated_at": datetime.now(timezone.utc).replace(tzinfo=None),
    }
    if draft_note is not None:
        changes["draft_note"] = draft_note
    elif action in {"submitted", "published", "returned", "rejected", "existing", "withdrawn"}:
        changes["draft_note"] = ""
    if action in EDITORIAL_CONTINUATIONS:
        snapshot = {"base": {"revision": original.revision, "decisions": original.decisions,
                             "note": original.draft_note, "private": original.decision_drafts or {}}}
        if field_changes:
            snapshot["campi_modificati"] = field_changes
        if editorial_draft is not None:
            private = dict(original.decision_drafts or {})
            if any(editorial_draft.values()):
                private[str(user.id)] = editorial_draft
            else:
                private.pop(str(user.id), None)
            changes["decision_drafts"] = private or None
    elif state != original.state:
        changes["decision_drafts"] = None
    if result is not None:
        changes.update(decisions=encode(decisions), row_count=len(result.rows), warnings=len(result.warnings))
    outcome = db.execute(update(Contribution).where(
        Contribution.id == original.id, Contribution.revision == original.revision,
        Contribution.state == original.state).values(**changes))
    if outcome.rowcount != 1:
        raise StaleContribution("Il contributo è cambiato. Riapri la versione corrente.")
    if state != original.state:
        discard_review_bases(db.connection(), original.id)
    if snapshot is None and action in {"submitted", "returned", "rejected", "published"}:
        snapshot = {"decisioni": changes["decisions"], "impronta": result.approval_hash}
        if action in {"submitted", "returned"}:
            snapshot["rapporto"] = result.payload()
    db.add(ContributionEvent(contribution_id=original.id, actor_id=user.id, action=action, note=note,
                             location=location, snapshot=snapshot))
    return changes["revision"]


@dataclass
class Preview:
    id: str
    filename: str
    revision: str
    result: object
    decisions: ReviewDecisions
    notice: str
    failed: bool

def field_authors(engine, identity, end_event):
    """Use only recorded edits made after the submission being compared."""
    with Session(engine) as db:
        start = db.scalar(select(func.max(ContributionEvent.id)).where(
            ContributionEvent.contribution_id == identity, ContributionEvent.action == "submitted",
            ContributionEvent.id < end_event))
        if start is None:
            return {}
        entries = db.execute(select(ContributionEvent.snapshot["campi_modificati"], Account.username)
            .join(Account, Account.id == ContributionEvent.actor_id)
            .where(ContributionEvent.contribution_id == identity, ContributionEvent.action == "checked",
                   ContributionEvent.id > start, ContributionEvent.id < end_event)
            .order_by(ContributionEvent.id))
        authors = {}
        for changes, username in entries:
            for sheet, line, field, signature in changes or ():
                authors[sheet, line, field] = signature, username
        return authors


def version_report(engine, identity, event_id=None, *, action=None, before=None):
    with Session(engine) as db:
        q = select(ContributionEvent.snapshot).where(ContributionEvent.contribution_id == identity,
                ContributionEvent.action.in_(("submitted", "published", "returned", "withdrawn")))
        if event_id is not None:
            q = q.where(ContributionEvent.id == event_id)
        if before is not None:
            q = q.where(ContributionEvent.id < before)
        if action is not None:
            q = q.where(ContributionEvent.action == action)
        snapshot = db.scalar(q.order_by(ContributionEvent.id.desc()).limit(1))
    return snapshot.get("rapporto") if snapshot else None
