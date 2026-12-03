"""Review and apply the merger of two records that are already in the catalogue."""
from __future__ import annotations

import json
from heapq import nsmallest

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from .database import lock_catalogue_write
from .document_comparison import CompleteDocumentComparison, catalogue_similarity
from .document_visibility import latest_visibility_event
from .import_duplicates import DuplicateCatalogue
from .import_plan import difference, digest, has_catalogue_region, snapshot
from .importer import write_document_snapshot
from .models import (
    Document, DocumentMerge, DocumentOrigin, DocumentRedirect, ImportBatch,
)
from .parameter_vocabulary import vocabulary_for_session
from .repository import get_document, redirected_document_id
from .territory import territory_index


class MergeError(ValueError):
    pass


def merge_candidates(session, limit=50):
    catalogue = DuplicateCatalogue(session)
    pairs = nsmallest(limit + 1, catalogue.pairs(), key=lambda pair: (
        "stesso_pdf" not in pair[2], -len(pair[2]), pair[0], pair[1],
    ))
    more = len(pairs) > limit
    return [
        ((first, catalogue.titles[first]), (second, catalogue.titles[second]), reasons)
        for first, second, reasons in pairs[:limit]
    ], more


class MergeComparison:
    def __init__(self, session, kept, retired):
        self.kept, self.retired = kept, retired
        if not (0 < len(kept) <= 32 and 0 < len(retired) <= 32) or kept == retired:
            raise MergeError("Indica due ID di catalogo distinti.")
        original = {}
        for identity in (kept, retired):
            document = get_document(session, identity)
            if document is None:
                if target := redirected_document_id(session, identity):
                    raise MergeError(f"L’ID {identity} è già stato accorpato. Il documento attivo è {target}.")
                if (event := latest_visibility_event(session, identity)) and event.withdrawn:
                    raise MergeError(f"Il documento {identity} è ritirato. Ripristinalo prima dell’accorpamento.")
                raise MergeError(f"Documento {identity} non trovato.")
            original[identity] = snapshot(document)
        self.original = original
        self.revision = digest([kept, retired, original])
        self.comparison = CompleteDocumentComparison(original[kept], original[retired])
        self.similarity = catalogue_similarity(original[kept], original[retired], vocabulary_for_session(session))
        self.conflicts = self.comparison.conflicts
        self.labels = self.comparison.labels

    def plan(self, session, choices):
        try:
            after = self.comparison.apply(choices)
        except ValueError as exc:
            raise MergeError(str(exc)) from exc
        if not has_catalogue_region(after["territori"], territory_index(session)):
            raise MergeError("Indica almeno una regione nel documento da conservare prima di accorpare.")
        ids = {self.kept, self.retired}
        origin_rows = session.execute(select(
            DocumentOrigin.document_id, DocumentOrigin.batch_sha256, ImportBatch.filename,
            DocumentOrigin.sheet, DocumentOrigin.line,
        ).join(ImportBatch, DocumentOrigin.batch_sha256 == ImportBatch.sha256).where(
            DocumentOrigin.document_id.in_(ids)
        ).order_by(DocumentOrigin.document_id, DocumentOrigin.batch_sha256,
                   DocumentOrigin.sheet, DocumentOrigin.line))
        origins = {identity: [] for identity in ids}
        for identity, checksum, filename, sheet, line in origin_rows:
            origins[identity].append({"sha256": checksum, "file": filename, "foglio": sheet, "riga": line})
        alias_rows = session.execute(select(
            DocumentRedirect.source_id, DocumentRedirect.target_id,
        ).where(DocumentRedirect.target_id.in_(ids)))
        aliases = sorted(tuple(row) for row in alias_rows)
        return {
            "id_conservato": self.kept, "id_accorpato": self.retired,
            "prima": self.original, "dopo": after, "scelte": dict(choices),
            "modifiche": difference(self.original[self.kept], after),
            "provenienze": origins, "id_precedenti": aliases,
        }


def commit_merge(engine, kept, retired, choices, revision, reviewer, *, authorize=None):
    with Session(engine, autoflush=False) as session, session.begin():
        lock_catalogue_write(session)
        if authorize is not None:
            authorize(session)
        plan = MergeComparison(session, kept, retired).plan(session, choices)
        if digest(plan) != revision:
            raise MergeError("Il catalogo è cambiato. Rivedi i documenti e genera una nuova anteprima.")
        write_document_snapshot(session, kept, plan["dopo"])
        session.flush()
        session.execute(update(DocumentOrigin).where(
            DocumentOrigin.document_id == retired,
        ).values(document_id=kept))
        session.execute(update(DocumentRedirect).where(
            DocumentRedirect.target_id == retired,
        ).values(target_id=kept))
        session.execute(delete(Document).where(Document.id == retired))
        session.add(DocumentRedirect(source_id=retired, target_id=kept))
        event = DocumentMerge(
            kept_id=kept, retired_id=retired, reviewer=reviewer,
            report_json=json.dumps(plan, ensure_ascii=False),
        )
        session.add(event)
        session.flush()
        return event.id
