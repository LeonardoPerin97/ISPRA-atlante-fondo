"""Plan, confirm and audit corrections without changing the source workbook."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .document_catalog import FUND_CELL_VALUES, normalize_fund_type
from .import_plan import AREA_FIELDS, CLEAR, REFERENCE_FIELDS, SCALARS, digest
from .import_duplicates import KEEP_ALL_FILE_ROWS, DuplicateDecision, read_duplicate_decisions
from .template_contract import MATRIX_FIELDS, matrix_positions
from .territory_assistance import automatic_area_changes, review_area_changes
from .vocabularies import (
    MATRIX_NAMES, normalize_matrix_name, split_values,
)

RULESET = 2
MANUAL_FIELDS = AREA_FIELDS | SCALARS.keys() | REFERENCE_FIELDS.keys() | MATRIX_FIELDS.keys() | {
    "link_documento", "etichette_link", "rimuovi_matrici",
}


@dataclass(frozen=True)
class ReviewDecisions:
    sha256: str
    reviewer: str
    accepted: frozenset[str]
    manual: dict[tuple[str, int], tuple[dict[str, str], str]]
    duplicates: dict[str, DuplicateDecision] = field(default_factory=dict)
    file_duplicates: dict[str, int | str] = field(default_factory=dict)

    @classmethod
    def read(cls, path: str | Path):
        return cls.from_mapping(json.loads(Path(path).read_text(encoding="utf-8-sig")))

    @classmethod
    def from_mapping(cls, data):
        if not isinstance(data, dict) or data.keys() - {
            "sha256", "revisore", "conferma", "manuali", "duplicati", "duplicati_nel_file",
        }:
            raise ValueError("Usare il modello decisioni del rapporto d’importazione")
        checksum = data.get("sha256")
        if not isinstance(checksum, str) or not re.fullmatch(r"[a-f0-9]{64}", checksum):
            raise ValueError("Il file delle decisioni richiede lo sha256 del contributo originale")
        reviewer = data.get("revisore", "")
        accepted = data.get("conferma", [])
        overrides = data.get("manuali", [])
        if (not isinstance(reviewer, str) or not isinstance(accepted, list)
                or any(not isinstance(i, str) or not re.fullmatch(r"C-[a-f0-9]{16}", i) for i in accepted)
                or not isinstance(overrides, list)):
            raise ValueError("Decisioni non valide: controllare revisore, conferma e manuali")
        manual = {}
        for item in overrides:
            if not isinstance(item, dict) or item.keys() != {"foglio", "riga", "campi", "motivo"}:
                raise ValueError("Ogni correzione manuale richiede foglio, riga, campi e motivo")
            sheet, line, fields, reason = (item[k] for k in ("foglio", "riga", "campi", "motivo"))
            if (not isinstance(sheet, str) or not sheet or type(line) is not int or line < 1
                    or not isinstance(fields, dict) or not fields or fields.keys() - MANUAL_FIELDS
                    or any(not isinstance(v, str) or "\x00" in v for v in fields.values())
                    or not isinstance(reason, str) or not reason.strip()):
                raise ValueError("Correzione manuale non valida: indicare campi ammessi, valori testuali e motivo")
            if (sheet, line) in manual:
                raise ValueError(f"Correzione manuale ripetuta: {sheet}, riga {line}")
            manual[sheet, line] = ({k: v.strip() for k, v in fields.items()}, reason.strip())
        file_duplicates = data.get("duplicati_nel_file", {})
        if not isinstance(file_duplicates, dict) or any(
            not isinstance(key, str) or not re.fullmatch(r"DX-[a-f0-9]{16}", key)
            or not (choice == KEEP_ALL_FILE_ROWS or (type(choice) is int and choice > 0))
            for key, choice in file_duplicates.items()
        ):
            raise ValueError("Per ogni doppione nel file indica una riga da importare oppure «tutte».")
        return cls(checksum, reviewer.strip(), frozenset(accepted), manual,
                   read_duplicate_decisions(data.get("duplicati", [])), file_duplicates)


def _parameter_changes(value, vocabulary):
    """Return the canonical list or a proposed list that still needs review."""
    if not value or value.upper() == CLEAR or "\x00" in value:
        return None, None
    items = split_values(value)
    converted, reasons = [], []
    for token in items:
        if code := vocabulary.resolve(token):
            converted.append(code)
            continue
        codes = vocabulary.separated_codes(token)
        if codes:
            converted.extend(codes)
            reasons.append("Verificare che la fonte elenchi i parametri separatamente")
            continue
        candidates = vocabulary.suggestions(token)
        if len(candidates) != 1:
            return None, None
        converted.append(candidates[0]["code"])
        reasons.append("Verificare sulla fonte la corrispondenza con il parametro suggerito")
    if converted == items:
        return None, None
    return " | ".join(converted), ". ".join(dict.fromkeys(reasons)) or None


class ImportAssistance:
    def __init__(self, checksum: str, decisions: ReviewDecisions | None = None):
        self.checksum = checksum
        self.decisions = decisions
        self.entries = []
        self.accepted = set()
        self.manual_seen = set()

    def _entry(self, row, values, changes, rule, reason, state, *, apply_to_input=True, territory_entries=None):
        sheet, line, originals = row
        changes = [
            {"campo": key, "originale": originals.get(key, ""), "prima": values[key], "dopo": new}
            for key, new in sorted(changes.items()) if new != values[key]
        ]
        if not changes:
            return None
        identity = "C-" + digest([RULESET, self.checksum, sheet, line, rule, changes])[:16]
        if state == "da_confermare" and self.decisions and identity in self.decisions.accepted:
            self.accepted.add(identity)
            state = "confermata"
        entry = {
            "id": identity, "foglio": sheet, "riga": line, "regola": rule, "stato": state,
            "motivo": reason, "modifiche": changes,
        }
        if territory_entries:
            entry["voci_territoriali"] = territory_entries
        if self.decisions and state in {"confermata", "manuale"} and self.decisions.reviewer:
            entry["revisore"] = self.decisions.reviewer
        self.entries.append(entry)
        if state == "da_confermare":
            return None
        if apply_to_input:
            values.update({item["campo"]: item["dopo"] for item in changes})
        return entry

    def apply(self, values, originals, index, vocabulary, *, sheet, line, new_document):
        """Apply safe and selected changes to canonical inputs before validation."""
        sheet = sheet or "CSV"
        row = sheet, line, originals
        manual, reason = self.decisions.manual.get((sheet, line), ({}, "")) if self.decisions else ({}, "")
        applied = []

        def add(changes, rule, reason, state, **kwargs):
            if state != "manuale" and changes.keys() & manual.keys():
                return
            if entry := self._entry(row, values, changes, rule, reason, state, **kwargs):
                applied.append(entry)

        if new_document:
            auto = automatic_area_changes(index, values)
            add(auto, "separazione_territori_esatti",
                "Voci distinte già riconosciute nell’anagrafica e coerenti con il ramo", "automatica")
            proposed, rationale, entries = review_area_changes(index, values)
            add(proposed, "territorio_da_verificare", rationale, "da_confermare", territory_entries=entries)
        positions = matrix_positions(values)
        for i in positions:
            field = f"parametri_matrice_{i}"
            if not values[f"matrice_{i}"] or values[f"matrice_{i}"].upper() == CLEAR:
                continue
            corrected, rationale = _parameter_changes(values[field], vocabulary)
            if corrected is not None:
                add({field: corrected}, "parametri_da_verificare" if rationale else "parametri_registrati",
                    rationale or "Codici ricavati da termini o sinonimi già approvati",
                    "da_confermare" if rationale else "automatica",
                    apply_to_input=bool(rationale))  # The strict validator handles registered aliases.
        fund = values["tipo_fondo"]
        matrix = normalize_matrix_name(fund) if fund else None
        if (new_document and fund and fund.upper() != CLEAR
                and normalize_fund_type(fund) not in FUND_CELL_VALUES
                and matrix in MATRIX_NAMES
                and matrix in {normalize_matrix_name(values[f"matrice_{i}"]) for i in positions}):
            add({"tipo_fondo": ""}, "matrice_nel_tipo_fondo",
                f"«{matrix}» è già indicata come matrice. Lasciare il tipo vuoto solo se non documentato.",
                "da_confermare")
        if manual:
            self.manual_seen.add((sheet, line))
            add(manual, "correzione_del_curatore", reason, "manuale")
        return applied

    @property
    def applied(self):
        return [entry for entry in self.entries if entry["stato"] != "da_confermare"]

    @property
    def requires_confirmation(self):
        return any(entry["stato"] in {"confermata", "manuale"} for entry in self.entries)

    def unused(self):
        if not self.decisions:
            return [], []
        return (sorted(self.decisions.accepted - self.accepted),
                sorted(self.decisions.manual.keys() - self.manual_seen))

    def payload(self):
        return {
            "versione_regole": RULESET,
            "riepilogo": {key: sum(entry["stato"] == key for entry in self.entries)
                          for key in ("automatica", "da_confermare", "confermata", "manuale")},
            "correzioni": self.entries,
            "modello_decisioni": {"sha256": self.checksum, "revisore": "", "conferma": [], "manuali": []},
        }
