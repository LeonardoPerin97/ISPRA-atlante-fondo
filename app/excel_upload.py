"""Parse bounded import forms and inspect a single XLSX before reading it."""
from __future__ import annotations

import re
import zlib
from contextlib import asynccontextmanager
from io import BytesIO
from urllib.parse import parse_qsl
from xml.parsers import expat
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException
from openpyxl.utils.cell import range_boundaries
from starlette.datastructures import FormData
from starlette.formparsers import MultiPartException, MultiPartParser

from .template_contract import CONTRIBUTION_HEADER_ROW, MAX_DOCUMENT_COLUMNS

MAX_XLSX_MIB = 8
MAX_XLSX_BYTES = MAX_XLSX_MIB * 1024 * 1024
XLSX_SIZE_ERROR = f"Il file Excel supera il limite di {MAX_XLSX_MIB} MiB."
MAX_EXPANDED = 32 * 1024 * 1024
MAX_FORM_BYTES = 1024 * 1024
SHEET_LIMITS = (5001, MAX_DOCUMENT_COLUMNS)
MAX_WORKSHEET_ROWS = SHEET_LIMITS[0] + CONTRIBUTION_HEADER_ROW - 1
WORKSHEET_ROWS_LABEL = f"{MAX_WORKSHEET_ROWS:,}".replace(",", ".")
MAX_MERGED_CELLS = 10_000


class BodyTooLarge(MultiPartException):
    pass


class UploadError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


async def _bounded_stream(request, limit, *, too_large="Il modulo supera il limite consentito."):
    length = request.headers.get("content-length")
    if length is not None:
        if not re.fullmatch(r"[0-9]{1,18}", length):
            raise MultiPartException("Dimensione della richiesta non valida.")
        if int(length) > limit:
            raise BodyTooLarge(too_large)
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise BodyTooLarge(too_large)
        yield chunk


@asynccontextmanager
async def import_form(request, *, upload=False):
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    try:
        if upload and content_type == "multipart/form-data":
            form = await MultiPartParser(
                request.headers,
                _bounded_stream(request, MAX_XLSX_BYTES + 64 * 1024, too_large=XLSX_SIZE_ERROR),
                max_files=1, max_fields=2,
            ).parse()
        elif not upload and content_type == "application/x-www-form-urlencoded":
            raw = b"".join([chunk async for chunk in _bounded_stream(request, MAX_FORM_BYTES)])
            form = FormData(parse_qsl(raw.decode("utf-8"), keep_blank_values=True, max_num_fields=20_000))
        else:
            raise HTTPException(415, "Formato del modulo non supportato.")
    except BodyTooLarge as exc:
        raise HTTPException(413, exc.message) from exc
    except MultiPartException as exc:
        if exc.message.startswith("Too many files"):
            raise HTTPException(413, "Scegli un solo file Excel per importazione.") from exc
        raise HTTPException(400, "Modulo non leggibile o file mancante.") from exc
    except ValueError as exc:
        raise HTTPException(400, "Modulo non leggibile o file mancante.") from exc
    try:
        yield form
    finally:
        await form.close()


def excel_filename(name):
    basename = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    basename = "".join(c for c in basename if c.isprintable()).strip()
    if not basename.lower().endswith(".xlsx") or len(basename) <= 5:
        raise UploadError("Scegli un file Excel con estensione .xlsx.")
    return basename[:-5][:155] + ".xlsx"


def read_excel_upload(source):
    raw = source.read(MAX_XLSX_BYTES + 1)
    if len(raw) > MAX_XLSX_BYTES:
        raise UploadError(XLSX_SIZE_ERROR, 413)
    inspect_excel(raw)
    return raw


def inspect_excel(raw):
    """Inspect the XLSX container before asking openpyxl to materialize it."""
    try:
        with ZipFile(BytesIO(raw)) as archive:
            members = archive.infolist()
            names = {member.filename for member in members}
            if (not {"[Content_Types].xml", "xl/workbook.xml"} <= names
                    or len(members) != len(names) or any(member.flag_bits & 1 for member in members)):
                raise UploadError("Il file non è un .xlsx valido o contiene parti cifrate.")
            if len(members) > 512 or sum(member.file_size for member in members) > MAX_EXPANDED:
                raise UploadError("Il contenuto Excel decompresso supera il limite consentito.", 413)
            for member in members:
                if member.filename.lower().endswith((".xml", ".rels")):
                    with archive.open(member) as stream:
                        _inspect_xml(stream)
    except (BadZipFile, expat.ExpatError, NotImplementedError, RuntimeError, OSError, zlib.error) as exc:
        raise UploadError("Il file Excel è danneggiato o non leggibile.") from exc


def _inspect_xml(stream):
    parser = expat.ParserCreate(namespace_separator=" ")
    root = None
    merged = 0

    def forbid_dtd(*_):
        raise UploadError("Il file Excel contiene una struttura XML non consentita.")

    def check(name, attrs):
        nonlocal root, merged
        kind = name.rsplit(" ", 1)[-1]
        if root is None:
            root = kind
        if root == "Types" and "macroenabled" in attrs.get("ContentType", "").lower():
            raise UploadError("Scegli un file .xlsx senza macro.")
        if root != "worksheet":
            return
        if kind == "row" and attrs.get("r") and int(attrs["r"]) > MAX_WORKSHEET_ROWS:
            raise UploadError(f"Un foglio supera il limite di {WORKSHEET_ROWS_LABEL} righe.", 413)
        if kind not in {"c", "mergeCell"}:
            return
        ref = attrs.get("ref" if kind == "mergeCell" else "r")
        if not ref:
            return
        try:
            c1, r1, c2, r2 = range_boundaries(ref)
            if not all((c1, r1, c2, r2)):
                raise ValueError(ref)
        except ValueError as exc:
            raise UploadError("Un foglio contiene un riferimento di cella non valido.") from exc
        if r2 > MAX_WORKSHEET_ROWS or c2 > SHEET_LIMITS[1]:
            raise UploadError(f"Un foglio supera il limite di {WORKSHEET_ROWS_LABEL} righe o 120 colonne.", 413)
        if kind == "mergeCell":
            merged += (c2 - c1 + 1) * (r2 - r1 + 1)
            if merged > MAX_MERGED_CELLS:
                raise UploadError("Un foglio contiene troppe celle unite.", 413)

    parser.StartDoctypeDeclHandler = forbid_dtd
    parser.StartElementHandler = check
    try:
        while chunk := stream.read(64 * 1024):
            parser.Parse(chunk, False)
        parser.Parse(b"", True)
    except ValueError as exc:
        if isinstance(exc, UploadError):
            raise
        raise UploadError("Un foglio contiene una struttura non valida.") from exc
