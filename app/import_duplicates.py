"""Find catalogue matches and compare two validated document snapshots."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import select

from .document_visibility import document_withdrawn
from .import_plan import SCALARS, sort_references
from .models import Document, DocumentLink, DocumentMatrix, DocumentParameter, Matrix, Parameter
from .parameter_catalog import BASE_VOCABULARY
from .parameter_vocabulary import vocabulary_for_session
from .references import external_url
from .vocabularies import normalize_matrix_name, slugify

REUSE = "riusa_scheda"
SEPARATE = "mantieni_separato"
KEEP_ALL_FILE_ROWS = "tutte"
SKIP_FILE_DUPLICATE = "escludi_duplicato_file"
TITLE_SIMILARITY = 0.82
REASON_LABELS = {
    "stesso_pdf": "Stesso link diretto al PDF",
    "stesso_link": "Stesso link alla fonte",
    "stesso_web_titolo_simile": "Stessa pagina web e titolo simile",
    "titolo_anno": "Stesso titolo e anno",
    "titolo_autore": "Stesso titolo e autore o ente",
    "titolo_pubblicazione": "Stesso titolo e pagina di pubblicazione",
    "titolo_archivio": "Stesso titolo e riferimento d’archivio",
    "titolo_simile_anno": "Titolo simile, stesso anno, stesse matrici e parametri",
    "titolo_simile_autore": "Titolo simile, stesso autore o ente, stesse matrici e parametri",
    "titolo_simile_pubblicazione": "Titolo simile, stessa pagina di pubblicazione, stesse matrici e parametri",
    "titolo_simile_archivio": "Titolo simile, stesso riferimento d’archivio, stesse matrici e parametri",
}


@dataclass(frozen=True)
class DuplicateDecision:
    action: str
    target: str = ""
    fields: dict[str, str] = field(default_factory=dict)
    reason: str = ""


def read_duplicate_decisions(items):
    if not isinstance(items, list):
        raise ValueError("Indicare le decisioni sui duplicati come elenco")
    decisions = {}
    for item in items:
        if not isinstance(item, dict) or item.keys() - {"id", "azione", "id_catalogo", "campi", "motivo"}:
            raise ValueError("Decisione duplicato non valida")
        key, action = item.get("id"), item.get("azione")
        target, fields, reason = item.get("id_catalogo", ""), item.get("campi", {}), item.get("motivo", "")
        if (not isinstance(key, str) or not re.fullmatch(r"DUP-[a-f0-9]{16}", key)
                or action not in (REUSE, SEPARATE) or not isinstance(target, str)
                or not isinstance(fields, dict)
                or any(value not in ("catalogo", "contributo") for value in fields.values())
                or not isinstance(reason, str)):
            raise ValueError("Controllare ID, azione e scelte dei campi nella decisione duplicato")
        if (action == REUSE and not target.strip()) or (action == SEPARATE and (target.strip() or fields)):
            raise ValueError("Quando integri un duplicato, indica il documento e i valori da conservare.")
        if key in decisions:
            raise ValueError(f"Decisione duplicato ripetuta: {key}")
        decisions[key] = DuplicateDecision(action, target.strip(), fields, reason.strip())
    return decisions


def reference_key(kind, target):
    """Only normalize URL parts that do not select a different resource."""
    if kind == "archivio_interno" or not external_url(target):
        return kind, target.strip()
    url = urlsplit(target)
    host = url.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    if url.port and url.port != (443 if url.scheme == "https" else 80):
        host += f":{url.port}"
    # Page fragments can select distinct resources on a publication page.
    return kind, urlunsplit((
        url.scheme, host, url.path or "/", url.query, "" if kind == "pdf" else url.fragment,
    ))


@lru_cache(maxsize=256)
def _title_features(title):
    if len(title) < 12 or len(set(title.split("-"))) < 2:
        return None
    padded = f"-{title}-"
    trigrams = {padded[i:i + 3] for i in range(len(title))}
    numbers = set(re.findall(r"[0-9]+", title))
    return trigrams, numbers


def similar_titles(first, second):
    """Compare titles after normalization for catalogue matching."""
    left, right = _title_features(first), _title_features(second)
    if not left or not right:
        return False
    left_trigrams, left_numbers = left
    right_trigrams, right_numbers = right
    if left_numbers and right_numbers and left_numbers != right_numbers:
        return False
    score = 2 * len(left_trigrams & right_trigrams) / (len(left_trigrams) + len(right_trigrams))
    return score >= TITLE_SIMILARITY


def normalized_matrix_parameters(matrices, vocabulary):
    normalized = defaultdict(set)
    for name, codes in matrices.items():
        normalized[normalize_matrix_name(name)].update(vocabulary.resolve(code) or code.strip().upper() for code in codes)
    return normalized


def _analysis_profile(matrices, vocabulary):
    """Keep each parameter attached to its matrix, including matrices without parameters."""
    normalized = normalized_matrix_parameters(matrices, vocabulary)
    if not any(normalized.values()):
        return ()
    return tuple((name, tuple(sorted(codes))) for name, codes in sorted(normalized.items()))


def snapshot_reference_keys(state):
    return {reference_key(ref["link_type"], ref["target"]) for ref in state["riferimenti"]}


def source_keys(kind, target):
    """Match the exact online address even when two files classify its type differently."""
    keys = {reference_key(kind, target)}
    if kind in {"pagina_pubblicazione", "pdf"} and external_url(target):
        keys.add(reference_key("url", target))
    return keys


def duplicate_reference_keys(state):
    return {key for ref in state["riferimenti"] for key in source_keys(ref["link_type"], ref["target"])}


def online_keys(references):
    # PDF pages may have different viewer fragments. Web pages retain their fragments and query.
    return {key for key in references if key[0] in {"url", "pdf"} and external_url(key[1])}


def link_reason(shared_keys):
    if any(kind == "pdf" for kind, _ in shared_keys):
        return "stesso_pdf"
    if shared_keys:
        return "stesso_link"
    return None


def bibliography_key(title, year, author):
    return slugify(title), str(year or ""), slugify(author or "")


def _reference_evidence(references):
    for kind, target in references:
        if kind == "archivio_interno":
            yield "archivio", target
        elif kind == "pagina_pubblicazione" and external_url(target):
            yield "pubblicazione", target


def _bibliographic_evidence(bibliography, references):
    _, year, author = bibliography
    if year:
        yield "anno", year
    if author:
        yield "autore", author
    yield from _reference_evidence(references)


def _duplicate_reasons(bibliography, references, profile, other_bibliography, other_references, other_profile):
    title, year, author = bibliography
    other_title, other_year, other_author = other_bibliography
    common_references = references.intersection(other_references)
    shared = {detail for detail, _ in _reference_evidence(common_references)}
    if year and year == other_year:
        shared.add("anno")
    if author and author == other_author:
        shared.add("autore")

    signal = link_reason(online_keys(common_references))
    reasons = {signal} if signal else set()
    if title and title == other_title:
        reasons.update(f"titolo_{detail}" for detail in shared)
    else:
        same_analysis = profile and profile == other_profile
        if same_analysis and shared and similar_titles(title, other_title):
            reasons.update(f"titolo_simile_{detail}" for detail in shared)
    return [code for code in REASON_LABELS if code in reasons]


def snapshot_duplicate_reasons(first, second, vocabulary):
    """Apply the catalogue's duplicate criteria to two chosen documents."""
    return _duplicate_reasons(
        bibliography_key(first["titolo"], first["anno"], first["autore"]),
        duplicate_reference_keys(first), _analysis_profile(first["matrici"], vocabulary),
        bibliography_key(second["titolo"], second["anno"], second["autore"]),
        duplicate_reference_keys(second), _analysis_profile(second["matrici"], vocabulary),
    )


class DuplicateCatalogue:
    """One index of catalogue evidence per validation or write transaction."""

    def __init__(self, session=None):
        self.bibliography = {}
        self.titles = {}
        self.references = defaultdict(set)
        self.analyses = {}
        self.by_link = defaultdict(set)
        self.by_title = defaultdict(set)
        self.by_analysis_evidence = defaultdict(set)
        self.vocabulary = BASE_VOCABULARY if session is None else vocabulary_for_session(session)
        if session is not None:
            rows = session.execute(select(Document.id, Document.title, Document.publication_year, Document.authors)
                                   .where(document_withdrawn(session, Document.id).is_(False)))
            for identity, title, year, author in rows:
                self._index_title(identity, title, year, author)
            links = session.execute(select(DocumentLink.document_id, DocumentLink.link_type, DocumentLink.target))
            for identity, kind, target in links:
                if identity in self.titles:
                    self._index_reference(identity, kind, target)
            self._index_analyses(session)

    def _index_title(self, identity, title, year, author):
        bibliography = bibliography_key(title, year, author)
        self.titles[identity] = title
        self.bibliography[identity] = bibliography
        key = bibliography[0]
        if key:
            self.by_title[key].add(identity)

    def _index_reference(self, identity, kind, target):
        keys = source_keys(kind, target)
        self.references[identity].update(keys)
        for key in online_keys(keys):
            self.by_link[key].add(identity)

    def _index_analyses(self, session):
        matrices = defaultdict(lambda: defaultdict(list))
        rows = session.execute(
            select(DocumentMatrix.document_id, Matrix.name, Parameter.code)
            .select_from(DocumentMatrix).join(DocumentMatrix.matrix)
            .outerjoin(DocumentMatrix.parameters).outerjoin(DocumentParameter.parameter)
        )
        for identity, matrix, parameter in rows:
            if identity not in self.titles:
                continue
            codes = matrices[identity][matrix]
            if parameter:
                codes.append(parameter)
        for identity, values in matrices.items():
            if profile := _analysis_profile(values, self.vocabulary):
                self.analyses[identity] = profile
                for evidence in _bibliographic_evidence(self.bibliography[identity], self.references.get(identity, ())):
                    self.by_analysis_evidence[profile, evidence].add(identity)

    def search_evidence(self, state):
        return (
            bibliography_key(state["titolo"], state["anno"], state["autore"]),
            frozenset(duplicate_reference_keys(state)),
            _analysis_profile(state["matrici"], self.vocabulary),
        )

    def matches_evidence(self, evidence):
        return self._matches(*evidence)

    def link_matches(self, state):
        keys = online_keys(duplicate_reference_keys(state))
        identities = {identity for key in keys for identity in self.by_link.get(key, ())}
        return [(identity, [link_reason(keys & self.references[identity])]) for identity in sorted(identities)]

    def pairs(self):
        for identity, bibliography in sorted(self.bibliography.items()):
            matches = self._matches(bibliography, self.references.get(identity, set()),
                                    self.analyses.get(identity, ()), after=identity)
            for other, reasons in matches:
                yield identity, other, reasons

    def _matches(self, bibliography, references, profile, *, after=None):
        candidates = set(self.by_title.get(bibliography[0], ()))
        if profile:
            for evidence in _bibliographic_evidence(bibliography, references):
                candidates.update(self.by_analysis_evidence.get((profile, evidence), ()))
        for ref in references:
            candidates.update(self.by_link.get(ref, ()))

        matches = []
        for identity in candidates:
            if after is not None and identity <= after:
                continue
            reasons = _duplicate_reasons(
                bibliography, references, profile,
                self.bibliography[identity], self.references.get(identity, ()), self.analyses.get(identity),
            )
            if reasons:
                matches.append((identity, reasons))
        return sorted(matches, key=lambda item: ("stesso_pdf" not in item[1], -len(item[1]), item[0]))


class DuplicateComparison:
    """Keep existing values by default; show additions and competing values."""

    def __init__(self, existing, incoming, *, catalogue_merge=False):
        self.existing = existing
        self.additions = {}
        self.conflicts = {}
        self._add_patch = {}
        self._replace_patches = {}

        def propose(key, old, new, patch, *, can_add):
            if old == new:
                return
            detail = {"catalogo": old, "contributo": new}
            if can_add:
                self.additions[key] = detail
                self._add_patch.update(patch)
            else:
                self.conflicts[key] = detail
                self._replace_patches[key] = patch

        for key in SCALARS:
            if catalogue_merge and key == "area_descrizione":
                continue
            old, new = existing[key], incoming[key]
            if not new:
                continue
            propose(key, old, new, {key: new}, can_add=not old)

        def scope(state):
            keys = ("territori", "area_descrizione") if catalogue_merge else ("territori",)
            return {key: state[key] for key in keys}

        def area_keys(items):
            return [(a["type"], a["code"], a["needs_review"]) for a in items]

        old_scope, new_scope = scope(existing), scope(incoming)
        # Formatting of the source area label is tracked by provenance.
        different_scope = new_scope["territori"] and area_keys(new_scope["territori"]) != area_keys(old_scope["territori"])
        if different_scope:
            propose("copertura_territoriale", old_scope, new_scope, new_scope, can_add=not any(old_scope.values()))
        elif catalogue_merge and new_scope["area_descrizione"]:
            propose("area_descrizione", old_scope["area_descrizione"], new_scope["area_descrizione"],
                    {"area_descrizione": new_scope["area_descrizione"]}, can_add=not old_scope["area_descrizione"])

        if catalogue_merge:
            # Full catalogue merges handle matrices and references separately.
            return

        old_matrices = existing["matrici"]
        new_matrices = incoming["matrici"]
        if any(name not in old_matrices or set(codes).difference(old_matrices[name])
               for name, codes in new_matrices.items()):
            propose("matrici", old_matrices, new_matrices, {"matrici": new_matrices}, can_add=not old_matrices)

        old_refs = existing["riferimenti"]
        known = {reference_key(ref["link_type"], ref["target"]) for ref in old_refs}
        merged_refs = list(old_refs)
        reclassified = False
        for ref in incoming["riferimenti"]:
            key = reference_key(ref["link_type"], ref["target"])
            if key not in known:
                for previous in old_refs:
                    if previous["link_type"] != ref["link_type"] and (
                        reference_key(ref["link_type"], previous["target"]) == key
                    ):
                        reclassified = True
                        if previous in merged_refs:
                            merged_refs.remove(previous)
                merged_refs.append(ref)
                known.add(key)
        merged_refs = sort_references(merged_refs)
        propose("riferimenti", old_refs, merged_refs, {"riferimenti": merged_refs}, can_add=not reclassified)

    def apply(self, choices):
        state = self.existing | self._add_patch
        for key, source in choices.items():
            if source == "contributo":
                state.update(self._replace_patches[key])
        return state
