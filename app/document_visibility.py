"""Shared visibility predicate and the administrative record of status changes."""
from sqlalchemy import false, func, select

from .models import DocumentVisibilityEvent


def document_withdrawn(session, document_id):
    if session.info.get("visibility_events_available") is False:
        return false()  # A read-only preflight can use a catalogue from before this feature.
    latest = (select(DocumentVisibilityEvent.withdrawn)
              .where(DocumentVisibilityEvent.document_id == document_id)
              .order_by(DocumentVisibilityEvent.id.desc()).limit(1)
              .correlate_except(DocumentVisibilityEvent).scalar_subquery())
    return func.coalesce(latest, false())


def visibility_history(session, document_id, *, offset=0, limit=1):
    return list(session.scalars(select(DocumentVisibilityEvent)
                                .where(DocumentVisibilityEvent.document_id == document_id)
                                .order_by(DocumentVisibilityEvent.id.desc()).offset(offset).limit(limit)))


def latest_visibility_event(session, document_id):
    events = visibility_history(session, document_id)
    return events[0] if events else None
