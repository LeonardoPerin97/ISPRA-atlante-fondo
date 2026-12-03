"""Controlled classifications shared by the catalogue and importer."""
from __future__ import annotations

import re


def is_catalogue_id(identity: str) -> bool:
    return identity != "AF-00000" and bool(re.fullmatch(r"AF-(?:[0-9]{5}|[1-9][0-9]{5,18})", identity))


DOCUMENT_KIND_LABELS = {
    "studio_locale": "Studio",
    "rapporto_tecnico": "Rapporto o relazione tecnica",
    "articolo_scientifico": "Articolo scientifico",
    "atto_amministrativo": "Atto amministrativo",
    "dataset": "Dataset",
    "tesi": "Tesi",
    "pagina_web": "Pagina web",
}
DOCUMENT_KINDS = tuple(DOCUMENT_KIND_LABELS)
LEGACY_UNCLASSIFIED = "non_classificato"
STUDY_KINDS = frozenset({"studio_locale", "rapporto_tecnico", "articolo_scientifico"})
TERRITORY_ROLES = {
    kind: "area_di_studio" if kind in STUDY_KINDS else "territorio_di_riferimento"
    for kind in DOCUMENT_KINDS
}
KIND_CHECK_NAME = "ck_documents_document_kind"
KIND_CHECK_SQL = "document_kind IN (" + ", ".join(
    f"'{kind}'" for kind in DOCUMENT_KINDS
) + ")"
LEGACY_KINDS = {
    "atto_di_approvazione": "atto_amministrativo",
    "allegato": None,
    "metodologico": None,
    "fonte_generale": None,
    "cartografia": None,
    "capitolo_libro": None,
}
ALIASES = {
    "": None, "nd": None, "n/d": None, LEGACY_UNCLASSIFIED: None,
    "non_specificato": None, "non_indicato": None,
    "tipo_di_fonte_non_specificato": None,
    "da_classificare": None, "locale": "studio_locale",
    "studio": "studio_locale", "studio_territoriale": "studio_locale",
    "generale": None, "rapporto": "rapporto_tecnico",
    "relazione_tecnica": "rapporto_tecnico", "relazione": "rapporto_tecnico",
    "nota_tecnica": "rapporto_tecnico", "rapporto_o_relazione_tecnica": "rapporto_tecnico",
    "articolo": "articolo_scientifico", "atto": "atto_amministrativo",
    "atto_approvazione": "atto_amministrativo", "linee_guida": None,
    "documento_metodologico": None,
    **LEGACY_KINDS,
}
LEGACY_KIND_ALIASES = {"collaborazione_diretta_al_lavoro": None}

FUND_TYPES = ("naturale", "antropico")
BOTH_FUNDS = " | ".join(FUND_TYPES)
LEGACY_BOTH_FUNDS = "naturale_e_antropico"
FUND_CELL_VALUES = (*FUND_TYPES, BOTH_FUNDS)
FUND_CHECK_SQL = "fund_type IN (" + ", ".join(repr(value) for value in FUND_CELL_VALUES) + ")"


class DocumentKindError(ValueError):
    pass

def key(value: str | None) -> str:
    return re.sub(r"[\s-]+", "_", (value or "").strip().casefold())

def normalize_document_kind(value: str | None) -> str | None:
    raw = key(value)
    code = ALIASES.get(raw, raw)
    if code is not None and code not in DOCUMENT_KIND_LABELS:
        raise DocumentKindError(
            "Tipologia documentale non riconosciuta. Usare una voce del vocabolario."
        )
    return code


def normalize_legacy_document_kind(value: str) -> str | None:
    if re.match(r"studio\s*/\s*rapporto\b", value.strip(), flags=re.IGNORECASE):
        return "rapporto_tecnico"
    raw = key(value)
    return normalize_document_kind(LEGACY_KIND_ALIASES.get(raw, raw))


def compatible_kind(canonical: str | None, legacy: str | None) -> str | None:
    if canonical == legacy or canonical is None or legacy is None:
        return canonical or legacy
    if "studio_locale" in {canonical, legacy} and canonical in STUDY_KINDS and legacy in STUDY_KINDS:
        return legacy if canonical == "studio_locale" else canonical
    return None


def document_kind_options() -> list[dict[str, str]]:
    return [{"code": kind, "label": label} for kind, label in DOCUMENT_KIND_LABELS.items()]


def normalize_fund_type(value: str | None) -> str | None:
    raw = (value or "").strip().casefold()
    if not raw:
        return None
    normalized = re.sub(r"[^a-z]+", " ", raw).strip()
    if normalized in {"nd", "n d", "non specificato", "tipo di fondo non specificato"}:
        return None
    terms = set(normalized.split()) - {"e", "fondo"}
    if terms == set(FUND_TYPES):
        return BOTH_FUNDS
    if normalized in FUND_TYPES or normalized.removeprefix("fondo ") in FUND_TYPES:
        return normalized.removeprefix("fondo ")
    return raw


def fund_type_values(value: str | None) -> tuple[str, ...]:
    normalized = normalize_fund_type(value)
    if normalized == BOTH_FUNDS:
        return FUND_TYPES
    if normalized in FUND_TYPES:
        return (normalized,)
    return ()

