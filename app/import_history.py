"""Queries for saved imports and their original and normalized rows."""
from __future__ import annotations

import json
from collections import deque
from datetime import timezone
from urllib.parse import urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import JSON, cast, func, or_, select, true, type_coerce
from sqlalchemy.orm import Session

from .database import read_only_catalogue
from .import_changes import effective_corrections
from .import_duplicates import REUSE
from .models import Account, Contribution, DocumentMerge, DocumentOrigin, ImportBatch


def utc(value):
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def local_time(value):
    try:
        return utc(value).astimezone(ZoneInfo("Europe/Rome")).strftime("%d/%m/%Y %H:%M")
    except ZoneInfoNotFoundError:
        return utc(value).strftime("%d/%m/%Y %H:%M UTC")


def saved_import(engine, checksum):
    with Session(engine) as session:
        return session.scalar(select(ImportBatch).where(
            ImportBatch.sha256 == checksum, ImportBatch.source_format != "web",
        ))


def document_edits(session, identity, *, offset, limit):
    rows = session.execute(
        select(ImportBatch, DocumentOrigin.normalized_json)
        .join(DocumentOrigin, DocumentOrigin.batch_sha256 == ImportBatch.sha256)
        .where(ImportBatch.source_format == "web", DocumentOrigin.document_id == identity)
        .order_by(ImportBatch.imported_at.desc(), ImportBatch.sha256)
        .offset(offset)
        .limit(limit)
    )
    return [(batch, json.loads(saved).get("modifiche", {})) for batch, saved in rows]


def document_import_origins(session, identity):
    # A re-upload of an already imported file has state "existing".
    uploader = (
        select(Account.username)
        .join(Contribution, Contribution.owner_id == Account.id)
        .where(Contribution.state == "published", Contribution.decisions["sha256"].as_string() == ImportBatch.sha256)
        .order_by(Contribution.updated_at, Contribution.id)
        .limit(1)
        .correlate(ImportBatch)
        .scalar_subquery()
    )
    return session.execute(
        select(ImportBatch.filename, ImportBatch.imported_at, ImportBatch.sha256,
               DocumentOrigin.sheet, DocumentOrigin.line, DocumentOrigin.original_id, uploader.label("uploader"))
        .join(DocumentOrigin, DocumentOrigin.batch_sha256 == ImportBatch.sha256)
        .where(DocumentOrigin.document_id == identity, ImportBatch.source_format != "web")
        .order_by(ImportBatch.imported_at, ImportBatch.sha256, DocumentOrigin.sheet, DocumentOrigin.line)
    ).all()


def import_report(engine, checksum):
    with Session(engine) as session:
        batch = session.get(ImportBatch, checksum)
        if batch is None:
            return None
        origins = session.scalars(
            select(DocumentOrigin).where(DocumentOrigin.batch_sha256 == checksum)
            .order_by(DocumentOrigin.sheet, DocumentOrigin.line)
        ).all()
        return {
            "file": batch.filename, "sha256": batch.sha256, "formato": batch.source_format,
            "importato_il": utc(batch.imported_at).isoformat(), "righe_lette": batch.row_count,
            "provenienze": [{
                "foglio": origin.sheet, "riga": origin.line, "id_catalogo": origin.document_id,
                "id_origine": origin.original_id, "originale": json.loads(origin.raw_json),
                "normalizzato": json.loads(origin.normalized_json),
            } for origin in origins],
        }


def publication_totals(report):
    if not report:
        return {}
    totals = report["import"]
    integrated = totals.get("reconciled", 0)
    without_changes = integrated
    if integrated and totals.get("updated") != 0:
        plans = [row for row in report.get("piano", ()) if row.get("operazione") == "integra_duplicato"]
        # Older reports may record a total without the per-row changes.
        without_changes = None
        if len(plans) == integrated and all("modifiche" in row for row in plans):
            without_changes = sum(not row["modifiche"] for row in plans)
    return totals | {"integrated_without_changes": without_changes}


def _recorded_merge(checksum, dialect):
    """Match the file's provenance on either side at the time of the merge."""
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import JSONB
        sources = cast(DocumentMerge.report_json, JSONB)["provenienze"]
        needle = [{"sha256": checksum}]
        return or_(sources[DocumentMerge.kept_id].contains(needle),
                   sources[DocumentMerge.retired_id].contains(needle))
    sides = func.json_each(DocumentMerge.report_json, "$.provenienze").table_valued("value")
    origins = func.json_each(sides.c.value).table_valued("value")
    return (select(1).select_from(sides.join(origins, true()))
            .where(func.json_extract(origins.c.value, "$.sha256") == checksum)
            .correlate(DocumentMerge).exists())


def import_history_page(engine, checksum, section, page, *, include_merges=True):
    """Count and page effective changes, including reports saved by previous versions."""
    if not include_merges:
        section = "importazione"
    page_size = 25
    with read_only_catalogue(engine=engine) as session:
        batch = session.get(ImportBatch, checksum)
        if batch is None:
            return None
        dialect = engine.dialect.name
        normalized = (cast if dialect == "postgresql" else type_coerce)(DocumentOrigin.normalized_json, JSON)
        relevant = (DocumentOrigin.batch_sha256 == checksum, or_(
            normalized["correzioni_importazione"].as_string().is_not(None),
            normalized["decisione_duplicato"].as_string().is_not(None),
            normalized["decisione_duplicato_file"].as_string().is_not(None)))
        query = (select(DocumentOrigin).where(*relevant)
                 .order_by(DocumentOrigin.sheet, DocumentOrigin.line).execution_options(yield_per=64))
        start = (page - 1) * page_size
        row_count = integrated_count = 0
        selected, last_rows = [], deque(maxlen=page_size)
        for origin in session.scalars(query):
            saved = json.loads(origin.normalized_json)
            corrections = effective_corrections(saved.get("correzioni_importazione") or ())
            decision = saved.get("decisione_duplicato") or {}
            file_choice = saved.get("decisione_duplicato_file") or {}
            if not (corrections or decision or file_choice):
                continue
            row_count += 1
            integrated_count += decision.get("azione") == REUSE
            if section != "accorpamenti":
                entry = (origin, saved, corrections, decision, file_choice)
                if start < row_count <= start + page_size:
                    selected.append(entry)
                last_rows.append(entry)
        merge_count = 0
        if include_merges:
            related_merge = _recorded_merge(checksum, dialect)
            merge_count = session.scalar(select(func.count()).select_from(DocumentMerge).where(related_merge))
        if not section:
            section = "accorpamenti" if merge_count and not row_count else "importazione"
        total = merge_count if section == "accorpamenti" else row_count
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages)
        offset = (page - 1) * page_size
        rows, merges = [], []
        if section == "accorpamenti":
            merges = session.execute(select(
                DocumentMerge.id, DocumentMerge.kept_id, DocumentMerge.retired_id,
                DocumentMerge.merged_at, DocumentMerge.reviewer
            ).where(related_merge).order_by(DocumentMerge.id.desc()).offset(offset).limit(page_size)).all()
        else:
            if offset != start:
                selected = list(last_rows)[-(total-offset):]
            for origin, saved, corrections, decision, file_choice in selected:
                rows.append({
                    "foglio": origin.sheet, "riga": origin.line, "id_catalogo": origin.document_id,
                    "id_importato": saved.get("id") or origin.document_id, "originale": json.loads(origin.raw_json),
                    "correzioni": corrections, "decisione": decision,
                    "gruppi": [file_choice, *file_choice.get("altre_scelte", [])] if file_choice else [],
                })
        return dict(filename=batch.filename, rows=rows, merges=merges, row_count=row_count,
                    integrated_count=integrated_count, merge_count=merge_count, section=section,
                    pagina=page, pages=pages, first=offset+1 if total else 0,
                    last=min(offset+page_size, total), total=total)


def import_results_url(checksum):
    return "/?" + urlencode({"importazione": checksum}) + "#elenco-documenti"

