"""Compare full snapshots for merging catalogue duplicates."""
from __future__ import annotations

from collections import defaultdict

from .import_duplicates import (
    DuplicateComparison, normalized_matrix_parameters, reference_key, similar_titles,
    snapshot_duplicate_reasons, snapshot_reference_keys,
)
from .import_plan import SCALARS, digest, sort_references
from .references import REFERENCE_LABELS
from .vocabularies import slugify


def _comparable_fields(state, vocabulary):
    matrices = normalized_matrix_parameters(state["matrici"], vocabulary)
    return {
        **{field: slugify(state[field]) or state[field].strip() for field in SCALARS},
        "territori": {(area["type"], area["code"]) for area in state["territori"]},
        "matrici": {(name, None) for name in matrices}
        | {(name, code) for name, codes in matrices.items() for code in codes},
        "riferimenti": snapshot_reference_keys(state),
    }


def catalogue_similarity(first, second, vocabulary):
    """Count each populated field once, keeping similarity distinct from duplicate evidence."""
    left = _comparable_fields(first, vocabulary)
    right = _comparable_fields(second, vocabulary)
    equal, similar = [], []
    compared = 0
    for field, value in left.items():
        other = right[field]
        if not value or not other:
            continue
        compared += 1
        if value == other:
            equal.append(field)
        elif (
            (field in {"titolo", "sottotitolo"} and similar_titles(value, other))
            or (isinstance(value, set) and not value.isdisjoint(other))
        ):
            similar.append(field)
    return {
        "equal": equal, "similar": similar, "compared": compared,
        "reasons": snapshot_duplicate_reasons(first, second, vocabulary),
    }


def _refs(state):
    groups = defaultdict(dict)
    for ref in state["riferimenti"]:
        # Keep anchors and query parameters: they may identify a different page or PDF excerpt.
        target = reference_key("pagina_pubblicazione", ref["target"])[1]
        groups[target].setdefault(ref["link_type"], ref)
    return groups


class CompleteDocumentComparison:
    def __init__(self, old, new):
        self.metadata = DuplicateComparison(old, new, catalogue_merge=True)
        self.conflicts = dict(self.metadata.conflicts)
        self.labels = {}
        self.matrices = dict(old["matrici"])
        for name, codes in new["matrici"].items():
            self.matrices[name] = sorted(set(self.matrices.get(name, ())).union(codes))

        self.refs = _refs(old)
        self.reference_choices = {}
        for target, incoming in _refs(new).items():
            previous = self.refs.get(target)
            if previous is None:
                self.refs[target] = incoming
            elif previous.keys() != incoming.keys():
                key = f"riferimenti.{digest(target)}"
                self.reference_choices[key] = (target, previous, incoming)
                self.conflicts[key] = {
                    "catalogo": [REFERENCE_LABELS[kind] for kind in previous],
                    "contributo": [REFERENCE_LABELS[kind] for kind in incoming],
                }
                self.labels[key] = f"Tipo del riferimento · {target}"

    def apply(self, choices):
        if choices.keys() != self.conflicts.keys() or any(
            side not in {"catalogo", "contributo"} for side in choices.values()
        ):
            raise ValueError("Scegli quale valore conservare per ogni differenza.")
        metadata_choices = {key: choices[key] for key in self.metadata.conflicts}
        after = self.metadata.apply(metadata_choices)
        refs = dict(self.refs)
        for key, (target, old, new) in self.reference_choices.items():
            refs[target] = new if choices[key] == "contributo" else old
        after["matrici"] = self.matrices
        after["riferimenti"] = sort_references([
            ref for kinds in refs.values() for ref in kinds.values()
        ])
        return after
