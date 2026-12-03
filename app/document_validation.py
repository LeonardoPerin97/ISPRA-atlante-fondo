"""Catalogue validation rules shared by imports and direct document edits."""
from __future__ import annotations

import ipaddress
import json
import re
from collections.abc import Callable
from urllib.parse import urlsplit

from .document_catalog import (
    FUND_CELL_VALUES, DocumentKindError, compatible_kind, is_catalogue_id,
    normalize_document_kind, normalize_fund_type, normalize_legacy_document_kind,
)
from .import_cells import BASE_FIELD_ALIASES, field_input_value
from .import_plan import AREA_FIELDS, AREA_LEVELS, CLEAR, CLEARABLE_FIELDS, SCALARS, area_inputs, has_catalogue_region
from .import_reporting import ValidationIssue
from .references import REFERENCE_LABELS, classify_reference, decode_reference_list, external_url
from .template_contract import matrix_field_aliases, matrix_positions
from .territory import AmbiguousAreaError, area_input_value, branch_parents
from .territory_assistance import administrative_parts, municipality_replacements, territory_diagnostic
from .vocabularies import MATRIX_NAMES, normalize_matrix_name, parse_month, slugify, split_values


def parse_publication_year(values: dict[str, str], error: Callable):
    """Keep the year, including when it is supplied in a legacy date column."""
    year = values.get("anno", "")
    raw_date = values.get("data", "")
    if raw_date:
        parts = re.split(r"\s*[-/]\s*", raw_date)
        if len(parts) == 1:
            date_year = raw_date
        elif len(parts) == 2 and re.fullmatch(r"[0-9]{4}", parts[0]) and parse_month(parts[1]):
            date_year = parts[0]
        elif len(parts) == 2 and parse_month(parts[0]) and re.fullmatch(r"[0-9]{2,4}", parts[1]):
            date_year = "20" + parts[1] if len(parts[1]) == 2 else parts[1]
        else:
            error("anno", "invalid_date", "Indica l’anno di pubblicazione con quattro cifre.", raw_date)
            return None
        if year and year != date_year:
            error("anno", "conflicting_date", "Le colonne indicano due anni diversi. Scegli l’anno di pubblicazione.", year)
        year = year or date_year
    if year:
        if not re.fullmatch(r"[0-9]{4}", year):
            error("anno", "invalid_year", "Anno non valido: usare quattro cifre", year)
        elif not 1000 <= int(year) <= 2200:
            error("anno", "year_out_of_range", "Anno fuori intervallo: 1000–2200", year)
        else:
            return int(year)
    return None


class RowValidator:
    def __init__(self, result, index, line, line_end, matrices, sheet="", *, web_links_only=False):
        self.result, self.index = result, index
        self.line, self.line_end = line, line_end
        self.values = {}
        self.matrices = matrices
        self.sheet = sheet
        self.web_links_only = web_links_only
        self.before = None
        self.patch = False
        self.corrections = []
        self.review_lists = {}

    def issue(
        self, column, code, message, value=None, *, warning=False, suggestion=None,
        matrix=None, candidates=None, area_item=None, parameter_item=None, replacement_values=(),
    ):
        if (self.result.assistance and code == "invalid_year" and value
                and re.fullmatch(r"\s*\d{4}\s*[-–—]\s*\d{4}\s*", value)):
            suggestion = (
                "Verificare l’anno di pubblicazione. Spostare l’intervallo nel periodo di "
                "campionamento solo se la fonte lo conferma."
            )
        self.result.issues.append(
            ValidationIssue(
                severity="warning" if warning else "error",
                code=code,
                line=self.line,
                line_end=self.line_end,
                column=column,
                value=value,
                message=message,
                suggestion=suggestion,
                document_id=self.values.get("id") or None,
                sheet=self.sheet,
                matrix=matrix,
                candidates=candidates or [],
                area_item=area_item,
                parameter_item=parameter_item, replacement_values=replacement_values,
            )
        )

    def canonicalize(self, row, aliases_by_field, manual=()):
        excel = self.result.source_format == "xlsx"
        for canonical, aliases in aliases_by_field.items():
            found = [
                (key, value) for key in aliases
                if (value := field_input_value(canonical, row.get(key, ""), excel=excel))
            ]
            self.values[canonical] = found[0][1] if found else ""
            comparable = (
                normalize_fund_type
                if canonical == "tipo_fondo"
                else normalize_matrix_name
                if canonical.startswith("matrice_")
                else str
            )
            comparable_values = set()
            for _, value in found:
                if canonical == "tipologia_documento":
                    try:
                        value = normalize_document_kind(value)
                    except DocumentKindError:
                        pass  # The field check reports invalid values cumulatively.
                comparable_values.add(comparable(value))
            if len(comparable_values) > 1 and canonical not in manual:
                self.issue(
                    canonical,
                    "conflicting_aliases",
                    "Colonne alternative con valori discordanti: "
                    + ", ".join(key for key, _ in found),
                    " | ".join(value for _, value in found),
                )
        for column, value in row.items():
            if "\x00" in value:
                self.issue(
                    column,
                    "nul_character",
                    "La cella contiene un carattere NUL non ammesso",
                    value,
                )

    def list_values(self, field_name, *, territorial=False):
        raw = self.values[field_name]
        if raw and (territorial or field_name.startswith("parametri_matrice_")):
            self.review_lists[field_name] = {"input": raw, "recognized": {}}
        items = split_values(raw)
        if raw and any(not part.strip() for part in re.split(r"[;,|]", raw)):
            self.issue(
                field_name,
                "empty_list_item",
                "La lista contiene elementi vuoti fra i separatori",
                raw,
                warning=not territorial,
            )
        return items

    def fields(self):
        identity, title = self.values["id"], self.values["titolo"]
        if identity and not is_catalogue_id(identity):
            self.issue(
                "id_catalogo",
                "invalid_id",
                "Usa il codice AF riportato sul documento, per esempio AF-00001.",
                identity,
            )
        if not title:
            self.issue("titolo", "required_value", "Titolo obbligatorio")
        kind = self.values["tipologia_documento"]
        old_kind = self.values.pop("tipo_fonte", "")
        try:
            new_code = normalize_document_kind(kind)
            if old_kind:
                try:
                    old_code = normalize_legacy_document_kind(old_kind)
                except DocumentKindError:
                    self.issue("tipologia_documento", "legacy_kind_unrecognised",
                               "Tipo di fonte storico da riclassificare", old_kind,
                               warning=not bool(kind))
                else:
                    agreed = compatible_kind(new_code, old_code)
                    if agreed is None and new_code is not None and old_code is not None:
                        self.issue("tipologia_documento", "conflicting_document_kind",
                                   "Tipologia e tipo di fonte sono discordanti",
                                   f"{kind} | {old_kind}",
                                   suggestion="Indicare una sola tipologia dopo la verifica")
                    else:
                        new_code = agreed
            self.values["tipologia_documento"] = new_code or ""
        except DocumentKindError as exc:
            self.issue("tipologia_documento", "invalid_document_kind", str(exc), kind)
        if not self.values["tipologia_documento"]:
            self.issue(
                "tipologia_documento", "missing_document_kind",
                "Tipologia del documento non indicata",
                kind or old_kind or None, warning=True,
                suggestion="Indicare la tipologia dopo aver verificato la fonte",
            )
        if len(self.values["periodo_campionamento"]) > 120:
            self.issue("periodo_campionamento", "sampling_period_too_long",
                       "Periodo di campionamento oltre 120 caratteri")
        fund = normalize_fund_type(self.values["tipo_fondo"])
        if fund and fund not in FUND_CELL_VALUES and (not self.patch or fund != self.before["tipo_fondo"]):
            self.issue(
                "tipo_fondo",
                "invalid_fund_type",
                "Tipo di fondo non riconosciuto. Usa naturale, antropico o naturale | antropico.",
                self.values["tipo_fondo"],
            )
        self.values["tipo_fondo"] = fund or ""
        has_date = bool(self.values["data"] or self.values["anno"])
        year = parse_publication_year(self.values, self.issue)
        self.values["anno"] = str(year) if year else ""
        self.values.pop("data", None)
        if not year and not has_date:
            self.issue(
                "anno",
                "missing_date",
                "Anno di pubblicazione non indicato",
                warning=True,
            )
        if not fund:
            self.issue(
                "tipo_fondo",
                "missing_fund_type",
                "Tipo di fondo non indicato",
                warning=True,
            )

    def matrix_fields(self):
        seen = set()
        existing_names = {slugify(name) for name in (self.before or {}).get("matrici", {})}
        for position in self.matrix_positions:
            column = f"matrice_{position}"
            parameter_column = f"parametri_matrice_{position}"
            raw = self.values[column]
            parameters = self.list_values(parameter_column)
            if not raw:
                if parameters:
                    self.issue(
                        parameter_column,
                        "parameters_without_matrix",
                        "Parametri presenti senza la matrice corrispondente",
                        self.values[parameter_column],
                    )
                continue
            name = normalize_matrix_name(raw)
            key = slugify(name)
            if name not in MATRIX_NAMES and key not in existing_names:
                self.issue(
                    column,
                    "invalid_matrix",
                    "Matrice non presente nel vocabolario. Scegli una voce del template.",
                    raw,
                )
            previous = self.matrices.get(key)
            if (
                previous
                and normalize_matrix_name(previous).casefold() != name.casefold()
            ):
                self.issue(
                    column,
                    "matrix_key_collision",
                    f"Chiave della matrice condivisa da nomi diversi: {previous}",
                    raw,
                )
            else:
                self.matrices[key] = name
            if key in seen:
                self.issue(
                    column,
                    "duplicate_matrix",
                    "La stessa matrice è ripetuta: i parametri verranno riuniti",
                    raw,
                    warning=True,
                )
            seen.add(key)
            normalized = []
            for index, value in enumerate(parameters, 1):
                code = self.result.vocabulary.resolve(value)
                if code is None and self.before and any(
                    slugify(matrix) == key and value in pairs
                    for matrix, pairs in self.before["matrici"].items()
                ):
                    code = value  # Preserve an already associated historical value.
                if code is None and len(value) > 80:
                    self.issue(
                        parameter_column,
                        "parameter_too_long",
                        "Codice del parametro non riconosciuto e oltre 80 caratteri",
                        value, parameter_item=(index, len(parameters)), matrix=name,
                    )
                    continue
                if code is None:
                    candidates = self.result.vocabulary.suggestions(value)
                    suggestion = "Correggere la cella o registrare un sinonimo / nuovo parametro"
                    separated = self.result.vocabulary.separated_codes(value)
                    if separated:
                        candidates = [
                            {"code": code, "label": self.result.vocabulary.terms[code].label}
                            for code in separated
                        ]
                        suggestion = "Verificare sulla fonte la separazione in " + " | ".join(separated)
                    self.issue(
                        parameter_column, "unknown_parameter",
                        "Parametro da verificare prima dell'importazione", value,
                        suggestion=suggestion,
                        matrix=name, candidates=candidates, parameter_item=(index, len(parameters)),
                        replacement_values=separated,
                    )
                    continue
                term = self.result.vocabulary.terms.get(code)
                self.review_lists[parameter_column]["recognized"][index] = (code, term.label if term else code)
                if code in normalized:
                    self.issue(
                        parameter_column,
                        "duplicate_parameter",
                        "Parametro ripetuto: "
                        "sarà conservato una sola volta per matrice",
                        value,
                        warning=True,
                    )
                    continue
                normalized.append(code)
            self.values[column] = name
            self.values[parameter_column] = "; ".join(normalized)
        if not seen and not (self.patch and self.before["matrici"]):
            self.issue(
                "matrice_1", "missing_matrix", "Nessuna matrice indicata", warning=True
            )

    def _territory_diagnostic(self, kind, value, parents, inputs, position):
        if not self.result.assistance:
            return "Territorio assente nel riferimento o incoerente con il contesto", []
        return territory_diagnostic(
            self.index, kind, value, parents, inputs, position, clear_removed=self.patch,
        )

    def read_legacy_area_codes(self):
        """Use old code columns when needed to read a contribution already compiled."""
        for kind in AREA_LEVELS:
            column = f"area_{kind}"
            raw_codes = self.values.pop(f"codici_{kind}")
            if not raw_codes:
                continue
            value = self.values[column]
            if not value:
                self.values[column] = raw_codes
                continue
            items = [item.strip() for item in re.split(r"[;,|]", value)]
            names, codes = list(items), split_values(raw_codes)
            if self.index is not None and all(items) and len(names) == len(codes):
                for i, (name, code) in enumerate(zip(names, codes)):
                    matches = self.index.exact_matches(kind, name)
                    coded = self.index.exact_matches(kind, code)
                    if len(matches) > 1 and len(coded) == 1 and coded[0] in matches:
                        names[i] = area_input_value(self.index, coded[0])
                if names != items:
                    self.values[column] = " | ".join(names)

    def territory_fields(self):
        regions, provinces = [], []
        resolved = {}
        inputs = {key: self.values[key] for key in AREA_FIELDS}
        for kind in AREA_LEVELS:
            column = f"area_{kind}"
            entries = self.list_values(column, territorial=True)
            if self.index is None:
                continue
            current = set()
            parents = (branch_parents(self.index, regions, provinces) if kind == "comune" else
                       regions if kind == "provincia" else [])
            for position, value in enumerate(entries):
                args = (kind, value, parents, inputs, position)
                area_item = (position + 1, len(entries))
                try:
                    area = self.index.resolve(kind, value, parents)
                except (AmbiguousAreaError, ValueError) as exc:
                    code = "ambiguous_territory" if isinstance(exc, AmbiguousAreaError) else "incompatible_territory"
                    self.issue(column, code, str(exc), value,
                               candidates=self._territory_diagnostic(*args)[1], area_item=area_item)
                    continue
                if area is None:
                    message, candidates = self._territory_diagnostic(*args)
                    if kind == "comune":
                        parts = municipality_replacements(self.index, value, parents)
                    else:
                        parts = tuple(area_input_value(self.index, a)
                                      for a in administrative_parts(self.index, kind, value, parents))
                    self.issue(column, "unknown_or_incompatible_territory", message, value,
                               candidates=candidates, area_item=area_item, replacement_values=parts)
                    continue
                official = area_input_value(self.index, area)
                parent = self.index.by_id.get(area.parent_id)
                self.review_lists[column]["recognized"][position + 1] = (
                    official, f"{area.name} · {parent.name}" if official != area.name and parent else area.name,
                )
                historical = self.index.uses_historical_overlap(area, parents)
                if historical:
                    self.issue(column, "historical_context",
                               "Appartenenza storica da verificare: le aree si sovrappongono solo in parte.",
                               value, warning=True)
                if area.id in current:
                    self.issue(column, "duplicate_territory",
                               "Territorio ripetuto. Verrà conservato una sola volta.", value, warning=True)
                current.add(area.id)
                resolved.setdefault(area.id, {
                    "type": kind, "code": area.code,
                    "source_label": area.name if value.isdecimal() else value,
                    "needs_review": historical,
                    "resolution_note": "Appartenenza storica parzialmente sovrapposta: da verificare."
                    if historical else None,
                })
            if kind == "regione":
                regions = sorted(current)
            elif kind == "provincia":
                provinces = sorted(current)
        areas = list(resolved.values())
        if self.index is not None:
            self.values["_areas"] = json.dumps(areas, ensure_ascii=False)
        return areas

    def check_reference(self, column, target, kind, label):
        if "\x00" in target or "\x00" in label:
            self.issue(column, "nul_character", "Il riferimento contiene un carattere NUL non ammesso.")
        if kind != "archivio_interno" and not _valid_web_url(target):
            self.issue(column, "invalid_url",
                       "URL non valido: usare un indirizzo assoluto HTTP/HTTPS, "
                       "senza spazi o credenziali", target)
        if kind == "archivio_interno" and (not target or external_url(target)):
            self.issue(column, "invalid_archive_reference",
                       "Indicare un riferimento interno; gli indirizzi web hanno campi dedicati",
                       target)
        if len(label) > 100:
            self.issue("etichette_link", "link_label_too_long",
                       "Etichetta del riferimento oltre 100 caratteri", label)

    def link_fields(self):
        references = []
        seen = {}
        legacy = []
        labels = self.list_values("etichette_link")
        columns = {
            "link_documento": None,
            "link_pdf": "pdf",
            "link_pubblicazione": "pagina_pubblicazione",
            "riferimento_archivio": "archivio_interno",
        }
        for column, declared in columns.items():
            raw = self.values[column]
            web_links_only = column == "link_documento" and self.web_links_only
            try:
                encoded = decode_reference_list(raw) if declared else None
            except ValueError:
                self.issue(column, "invalid_reference_list", "L’elenco dei riferimenti esportati non è leggibile.",
                           suggestion="Esporta una nuova copia del documento oppure inserisci il riferimento dal browser.")
                continue
            if encoded is not None:
                parts = encoded
            else:
                elements = [part.strip() for part in raw.split("|")]
                if raw and "" in elements:
                    self.issue(column, "empty_link_item",
                               "La lista dei riferimenti contiene elementi vuoti", raw)
                parts = [(None, part) for part in elements if part]
            if column == "link_documento" and labels and len(labels) != len(parts):
                self.issue("etichette_link", "link_label_count",
                           "Il numero di etichette deve coincidere con il numero di link",
                           self.values["etichette_link"])
            for position, (inline, target) in enumerate(parts):
                if web_links_only and not _valid_web_url(target):
                    self.issue(
                        column, "invalid_url", "Ogni link deve essere un indirizzo completo HTTP o HTTPS.",
                        target, suggestion="Separa i link della stessa cella con |.",
                    )
                    continue
                if encoded is None and "::" in target and not target.lower().startswith(("http://", "https://")):
                    inline, target = (part.strip() for part in target.split("::", 1))
                separate = labels[position] if column == "link_documento" and position < len(labels) else None
                if inline and separate and inline != separate:
                    self.issue("etichette_link", "conflicting_link_label",
                               "Etichetta discordante da quella contenuta nel link", separate)
                kind = declared or classify_reference(target)
                if (not declared and kind == "archivio_interno"
                        and not target.lower().startswith(("file:", chr(92) * 2, "in cartella locale"))):
                    self.issue(column, "invalid_url",
                               "Usare un indirizzo assoluto HTTP/HTTPS o il campo riferimento_archivio", target)
                label = inline if encoded is not None else (
                    inline or separate or ("Fonte" if not declared else REFERENCE_LABELS[kind])
                )
                self.check_reference(column, target, kind, label)
                if target in seen:
                    self.issue(column, "duplicate_link",
                               "Riferimento ripetuto: sarà conservato una sola volta",
                               target, warning=seen[target] == kind)
                    continue
                seen[target] = kind
                references.append({"label": label, "target": target, "link_type": kind})
                if column == "link_documento":
                    legacy.append(f"{label}::{target}")
        if not references and not (self.patch and self.before["riferimenti"]):
            self.issue("link_documento", "missing_link", "Nessun riferimento alla fonte indicato", warning=True)
        self.values["link_documento"] = "|".join(legacy)
        self.values["etichette_link"] = ""
        self.values["_references"] = json.dumps(references, ensure_ascii=False)

    def validate(self, row, *, before=None, operation="inserisci", original=None,
                 new_document=False, check_links=True):
        decisions = self.result.assistance.decisions if self.result.assistance else None
        manual, _ = decisions.manual.get((self.sheet or "CSV", self.line), ({}, "")) if decisions else ({}, "")
        self.matrix_positions = matrix_positions(row.keys() | manual.keys())
        fields = BASE_FIELD_ALIASES.copy()
        for position in self.matrix_positions:
            fields.update(matrix_field_aliases(position))
        self.canonicalize(row, fields, manual)
        self.read_legacy_area_codes()
        if self.result.assistance and original is not None:
            originals = {
                field: next((original[a] for a in aliases if original.get(a, "").strip()), "")
                for field, aliases in fields.items()
            }
            for field in AREA_FIELDS:
                originals[field] = originals[field] or self.values[field]
            self.corrections = self.result.assistance.apply(
                self.values, originals, self.index, self.result.vocabulary,
                sheet=self.sheet, line=self.line, new_document=new_document,
            )
        if "anno" in manual:
            self.values["data"] = ""
        if "tipologia_documento" in manual:
            self.values["tipo_fonte"] = ""
        self.before = before
        supplied = {field for field, value in self.values.items() if value}
        cleared = {field for field in supplied if self.values[field].upper() == CLEAR}
        for column in cleared:
            if operation != "modifica" or column not in CLEARABLE_FIELDS:
                self.issue(column, "invalid_clear", "Usare [SVUOTA] solo sui campi modificabili",
                           self.values[column])
            self.values[column] = ""
        patch = operation == "modifica" and before is not None
        self.patch = patch
        areas_touched = True
        if patch:
            if "titolo" in manual:
                supplied.add("titolo")  # A cleared title must reach the required-field check.
            for field in SCALARS.keys() - supplied:
                if (field == "anno" and "data" in supplied
                        or field == "tipologia_documento" and "tipo_fonte" in supplied):
                    continue
                self.values[field] = before[field]
            areas_touched = bool(AREA_FIELDS & supplied)
            if areas_touched:
                for field, value in area_inputs(before, self.index).items():
                    if field not in supplied:
                        self.values[field] = value
        if self.values["rimuovi_matrici"]:
            names = {slugify(name) for name in (before or {}).get("matrici", {})}
            new = {slugify(normalize_matrix_name(self.values[f"matrice_{i}"])) for i in self.matrix_positions}
            for name in self.list_values("rimuovi_matrici"):
                slug = slugify(normalize_matrix_name(name))
                if not patch or slug not in names or slug in new:
                    self.issue("rimuovi_matrici", "invalid_matrix_removal",
                               "Indicare una matrice già presente, senza ridefinirla nella riga", name)
        self.fields()
        self.matrix_fields()
        areas = self.territory_fields() if areas_touched else before["territori"]
        if (
            self.index is not None
            and not self.result.repeated
            and not self.values["area_regione"]
            and not has_catalogue_region(areas, self.index)
        ):
            self.issue(
                "area_regione", "missing_region", "Indicare almeno una regione.",
                suggestion="Aggiungi una regione oppure una provincia o un comune riconosciuto.",
            )
        if check_links:
            self.link_fields()
        self.values["_supplied"] = json.dumps(sorted(supplied))
        return self.values


def _valid_web_url(value):
    if not external_url(value):
        return False
    try:
        host = urlsplit(value).hostname or ""
        if ":" in host or re.fullmatch(r"[0-9]+(?:\.[0-9]+){3}", host):
            ipaddress.ip_address(host)
        else:
            name = host.encode("idna").decode("ascii").rstrip(".")
            if len(name) > 253 or any(
                not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                for label in name.split(".")
            ):
                return False
    except (ValueError, UnicodeError):
        return False
    return True
