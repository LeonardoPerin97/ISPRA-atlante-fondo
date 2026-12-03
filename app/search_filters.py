"""Parse the search fields shared by the web catalogue and the read API."""
from __future__ import annotations

from base64 import b64decode, urlsafe_b64encode
from typing import Annotated
from zlib import compress, decompressobj, error as CompressionError

from fastapi import Depends, HTTPException, Query

from .repository import DocumentFilters

FILTER_QUERY_FIELDS = (
    "fund_type",
    "matrix",
    "parameter",
    "municipality",
    "province",
    "region",
)
FilterQuery = Annotated[list[str] | None, Query()]
YEAR_RANGE_MESSAGE = "L’anno finale deve essere uguale o successivo all’anno iniziale."
MAX_RETURN_TOKEN = 16_384
MAX_RETURN_QUERY = 262_144


def parse_optional_year(value: str | None) -> int | None:
    """Convert a year while allowing a blank bound."""

    value = (value or "").strip()
    if not value:
        return None
    if not (value.isascii() and value.isdecimal() and len(value) == 4):
        raise ValueError("Inserisci un anno di quattro cifre.")
    year = int(value)
    if not 1000 <= year <= 2200:
        raise ValueError("Inserisci un anno tra 1000 e 2200.")
    return year


def year_range_error(filters):
    if filters.year_from is not None and filters.year_to is not None and filters.year_from > filters.year_to:
        return YEAR_RANGE_MESSAGE
    return ""


def apply_search_years(filters, year_from, year_to):
    errors = {}
    for field, value in (("year_from", year_from), ("year_to", year_to)):
        try:
            setattr(filters, field, parse_optional_year(value))
        except ValueError as exc:
            errors[field] = str(exc)
    if not errors and (message := year_range_error(filters)):
        errors["year_to"] = message
    return errors


def read_filter_values(
    q: str | None = None,
    fund_type: FilterQuery = None,
    matrix: FilterQuery = None,
    parameter: FilterQuery = None,
    municipality: FilterQuery = None,
    province: FilterQuery = None,
    region: FilterQuery = None,
    importazione: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
) -> DocumentFilters:
    return DocumentFilters(
        q=(q or "").strip() or None,
        fund_type=fund_type or [],
        matrix=matrix or [],
        parameter=parameter or [],
        municipality=municipality or [],
        province=province or [],
        region=region or [],
        import_sha256=importazione,
    )


BaseSearchFilters = Annotated[DocumentFilters, Depends(read_filter_values)]


def read_search_filters(
    filters: BaseSearchFilters, year_from: str | None = None, year_to: str | None = None,
) -> DocumentFilters:
    if errors := apply_search_years(filters, year_from, year_to):
        raise HTTPException(422, next(iter(errors.values())))
    return filters


SearchFilters = Annotated[DocumentFilters, Depends(read_search_filters)]


def encode_return_query(query: str) -> str:
    """Keep ordinary links readable and compress long search queries for document links."""
    if len(query) <= 1024:
        return query
    payload = query.encode("ascii")  # Built by urlencode.
    if len(payload) > MAX_RETURN_QUERY:
        return ""
    token = "~" + urlsafe_b64encode(compress(payload)).decode("ascii").rstrip("=")
    return token if len(token) <= MAX_RETURN_TOKEN else ""


def decode_return_query(token: str) -> str:
    """Accept previous links and safely fall back when a saved search is invalid."""
    if len(token) > MAX_RETURN_TOKEN:
        return ""
    if not token.startswith("~"):
        return token
    try:
        encoded = token[1:]
        data = b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
        decoder = decompressobj()
        payload = decoder.decompress(data, MAX_RETURN_QUERY + 1)
        if decoder.eof and not decoder.unused_data and len(payload) <= MAX_RETURN_QUERY:
            return payload.decode("ascii")
    except (CompressionError, ValueError):
        pass
    return ""
