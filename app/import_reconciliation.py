"""Prepare reviewed duplicate decisions before the catalogue's write plan."""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import replace

from sqlalchemy import select

from .import_duplicates import (
    KEEP_ALL_FILE_ROWS, REASON_LABELS, REUSE, SKIP_FILE_DUPLICATE,
    DuplicateCatalogue, DuplicateComparison, bibliography_key, duplicate_reference_keys, online_keys,
)
from .import_plan import digest, has_catalogue_region, snapshot
from .models import DocumentOrigin
from .repository import get_documents_by_id


def _file_groups(rows, invalid):
    """Group direct matches. A row with two links can belong to two separate groups."""
    exact, linked = defaultdict(list), defaultdict(list)
    fingerprints = {}
    bibliography = defaultdict(list)
    for n, row in enumerate(rows):
        if row.operation != "inserisci":
            continue
        state = json.loads(row.data["_state"])
        for key in online_keys(duplicate_reference_keys(state)):
            linked[row.sheet, key].append(n)
        if n not in invalid:
            key = bibliography_key(state["titolo"], state.get("anno"), state.get("autore"))
            if all(key):
                bibliography[row.sheet, key].append(n)
            for area in state["territori"]:
                area.pop("source_label", None)
            fingerprints[n] = digest(state)
            exact[row.sheet, fingerprints[n]].append(n)

    groups = defaultdict(set)
    for (_, (_, url)), positions in linked.items():
        if len(positions) > 1:
            groups[tuple(positions)].add(url)
    # Identical rows with an online link are already covered by their link group.
    linked_rows = {n for positions in groups for n in positions}
    for positions in exact.values():
        if len(positions) > 1 and positions[0] not in linked_rows:
            groups.setdefault(tuple(positions), set())
    for positions, urls in sorted(groups.items()):
        same_data = positions[0] in fingerprints and all(
            fingerprints.get(n) == fingerprints[positions[0]] for n in positions)
        yield positions, sorted(urls), same_data, False
    for positions in bibliography.values():
        if len(positions) > 1 and tuple(positions) not in groups:
            yield positions, [], False, True


def review_file_duplicates(rows, checksum, decisions, issue, excluded):
    invalid = excluded.copy()
    cases, accepted = [], []
    kept, skipped = set(), set()
    choices = decisions.file_duplicates if decisions else {}
    for positions, urls, same_data, optional in _file_groups(rows, invalid):
        first = rows[positions[0]]
        lines = [rows[n].line for n in positions]
        if same_data:
            fingerprint = digest(json.loads(first.data["_state"]))
        else:
            fingerprint = digest([urls, [digest(json.loads(rows[n].data["_state"])) for n in positions]])
        identity = "DX-" + digest([checksum, first.sheet, lines, fingerprint])[:16]
        locked = any(n in invalid for n in positions)
        choice = choices.get(identity)
        if locked or choice not in (*lines, KEEP_ALL_FILE_ROWS):
            choice = None
        case = {"id": identity, "foglio": first.sheet, "righe": lines, "titolo": first.data["titolo"],
                "facoltativo": optional, "scelta": choice, "link": urls, "da_correggere": locked,
                "titoli": [rows[n].data["titolo"] for n in positions]}
        cases.append(case)
        if choice is None:
            if optional:
                for n in positions:
                    issue(rows[n], "file_bibliographic_match",
                          "Titolo, anno e autore coincidono con altre righe del file. Puoi conservarle tutte o scegliere quale importare.",
                          identity, severity="warning")
                continue
            if not locked:
                for n in positions:
                    issue(rows[n], "file_duplicate_review_required",
                          "Possibile doppione nello stesso file. Scegli quali righe importare.", identity)
            excluded.update(positions)
            continue
        retained = set(positions) if choice == KEEP_ALL_FILE_ROWS else {positions[lines.index(choice)]}
        kept.update(retained)
        skipped.update(set(positions) - retained)
        accepted.append((min(retained), case))

    conflicts = kept & skipped
    if conflicts:
        for n in sorted(conflicts):
            issue(rows[n], "file_duplicate_conflict",
                  "Le scelte sui link condivisi conservano e scartano la stessa riga. Rivedi i gruppi indicati.")
        excluded.update(kept | skipped)
    else:
        for n in skipped:
            rows[n] = replace(rows[n], operation=SKIP_FILE_DUPLICATE)
        excluded.update(skipped)
        for n, case in accepted:
            audit = {"id": case["id"], "foglio": case["foglio"], "righe": case["righe"], "conserva": case["scelta"]}
            previous = rows[n].file_duplicate_decision
            if previous:
                audit = {**previous, "altre_scelte": [*previous.get("altre_scelte", []), audit]}
            rows[n] = replace(rows[n], file_duplicate_decision=audit)

    for identity in sorted(choices.keys() - {case["id"] for case in cases if not case["da_correggere"]}):
        issue(None, "file_duplicate_case_changed",
              "Il gruppo di possibili doppioni è cambiato. Verifica le righe aggiornate.", identity)
    return cases


def review_duplicates(rows, preview, checksum, decisions, issue, excluded, territory, invalid):
    """Return the decisions and the resulting rows, with all writes still pending."""
    index = DuplicateCatalogue(preview.session)
    cases, used, accepted = [], set(), {}
    choices = decisions.duplicates if decisions else {}
    matching_rows, checks = [], []
    needed = set()
    for position, row in enumerate(rows):
        locked = position in invalid
        if row.operation != "inserisci" or (position in excluded and not locked):
            continue
        incoming = json.loads(row.data["_state"])
        if locked:
            matches = index.link_matches(incoming)
        else:
            evidence = index.search_evidence(incoming)
            matches = index.matches_evidence(evidence)
            checks.append((evidence, matches))
        if matches:
            matching_rows.append((position, incoming, matches))
            if not locked:
                needed.update(identity for identity, _ in matches)

    snapshots = preview.before_many(needed)
    for position, incoming, matches in matching_rows:
        row = rows[position]
        if position in invalid:
            cases.append({"foglio": row.sheet, "riga": row.line, "titolo": incoming["titolo"],
                          "stato": "da_correggere", "candidati": [
                              {"id_catalogo": identity, "titolo": index.titles[identity], "segnali": reasons}
                              for identity, reasons in matches]})
            continue
        comparisons, candidates = {}, []
        for identity, reasons in matches:
            before = snapshots.get(identity)
            if before is None:
                issue(row, "duplicate_target_unavailable", "Il documento candidato non è più disponibile", identity)
                continue
            comparison = comparisons[identity] = DuplicateComparison(before, incoming)
            candidates.append({
                "id_catalogo": identity, "titolo": before["titolo"], "anno": before["anno"],
                "autore": before["autore"], "segnali": reasons, "revisione": digest(before),
                "riferimenti": before["riferimenti"], "integrazioni": comparison.additions,
                "conflitti": comparison.conflicts,
            })
        if not candidates:
            continue
        case_id = "DUP-" + digest([
            checksum, row.sheet, row.line, incoming,
            [[c["id_catalogo"], c["revisione"], c["segnali"]] for c in candidates],
        ])[:16]
        case = {
            "id": case_id, "foglio": row.sheet, "riga": row.line, "titolo": incoming["titolo"],
            "stato": "da_decidere", "candidati": candidates,
        }
        cases.append(case)
        choice = choices.get(case_id)
        if choice is None:
            labels = [
                {"code": c["id_catalogo"],
                 "label": c["titolo"] + " · " + ", ".join(REASON_LABELS[r] for r in c["segnali"])}
                for c in candidates
            ]
            issue(row, "duplicate_review_required", "Possibile doppione. Scegli se integrare il documento nel catalogo.",
                  case_id, candidates=labels)
            continue
        used.add(case_id)
        audit = {"id": case_id, "azione": choice.action, "candidati": [c["id_catalogo"] for c in candidates]}
        if decisions.reviewer:
            audit["revisore"] = decisions.reviewer
        if choice.reason:
            audit["motivo"] = choice.reason
        if choice.action != REUSE:
            accepted[position] = (row, None, incoming, case, audit)
            continue
        if choice.target not in comparisons:
            issue(row, "duplicate_invalid_target", "Seleziona uno dei documenti candidati.", choice.target)
            continue
        comparison = comparisons[choice.target]
        missing = comparison.conflicts.keys() - choice.fields.keys()
        extra = choice.fields.keys() - comparison.conflicts.keys()
        if missing or extra:
            details = []
            if missing:
                details.append("mancano: " + ", ".join(sorted(missing)))
            if extra:
                details.append("non richiesti: " + ", ".join(sorted(extra)))
            issue(row, "duplicate_field_choices_required",
                  "Scegliere catalogo o contributo per ogni campo in conflitto (" + "; ".join(details) + ")",
                  case_id)
            continue
        state = comparison.apply(choice.fields)
        if not has_catalogue_region(state["territori"], territory):
            issue(row, "duplicate_region_required", "Scegli la copertura territoriale che include una regione.", case_id)
            continue
        audit.update(id_catalogo=choice.target, campi=choice.fields, integrazioni=sorted(comparison.additions))
        accepted[position] = (row, choice.target, state, case, audit)

    for identity in sorted(choices.keys() - used):
        issue(None, "duplicate_case_changed",
              "Il caso duplicato è cambiato o non è disponibile: rigenerare l’anteprima", identity)

    counts = Counter(target for _, target, _, _, _ in accepted.values() if target)
    replacements = {}
    for position, (row, target, state, case, audit) in accepted.items():
        if target and counts[target] > 1:
            issue(row, "duplicate_target_repeated",
                  "Più righe aggiornano lo stesso documento. Riuniscile in una riga o caricale in file separati.", target)
            continue
        case.update(stato="decisione_pronta", decisione=audit)
        data = {**row.data, "_state": json.dumps(state, ensure_ascii=False)}
        if target:
            data["id"] = target
            replacements[position] = replace(row, data=data, before=snapshots[target],
                                             operation="integra_duplicato", duplicate_decision=audit)
        else:
            replacements[position] = replace(row, data=data, duplicate_decision=audit)
    return replacements, cases, checks, snapshots


def duplicate_review_current(session, result):
    """Confirm the same candidates and field values under the catalogue write lock."""
    index = DuplicateCatalogue(session)
    if any(index.matches_evidence(evidence) != matches for evidence, matches in result.duplicate_checks):
        return False
    documents = get_documents_by_id(session, result.duplicate_snapshots)
    return {document.id: snapshot(document) for document in documents} == result.duplicate_snapshots


def batch_document_ids(rows, session, checksum):
    """Find the saved identities by source row, including reused catalogue IDs."""
    origins = session.execute(
        select(DocumentOrigin.sheet, DocumentOrigin.line, DocumentOrigin.document_id)
        .where(DocumentOrigin.batch_sha256 == checksum)
    )
    ids = {(sheet, line): identity for sheet, line, identity in origins}
    return {
        row.key: identity for row in rows
        if (identity := ids.get((row.sheet or "CSV", row.line)))
    }
