"""Typed references to original sources."""
from __future__ import annotations

import json
import re
from urllib.parse import unquote, urlsplit

REFERENCE_LABELS = {
    "pdf": "PDF", "pagina_pubblicazione": "Pagina di pubblicazione",
    "archivio_interno": "Archivio interno",
}
REFERENCE_CHECK = "link_type IN ('pdf', 'pagina_pubblicazione', 'archivio_interno')"
REFERENCE_LIST_PREFIX = "|JSON|"


def encode_reference_list(references):
    pairs = [(ref["label"], ref["target"]) for ref in references]
    # The leading bar was invalid in the legacy syntax, so the marker is unambiguous.
    if any(not label or label.strip() != label or target.strip() != target
           or "|" in label or "|" in target or "::" in label
           or label.lower().startswith(("http://", "https://")) for label, target in pairs):
        return REFERENCE_LIST_PREFIX + json.dumps(pairs, ensure_ascii=False, separators=(",", ":"))
    return " | ".join(f"{label}::{target}" for label, target in pairs)


def decode_reference_list(value):
    if not value.startswith(REFERENCE_LIST_PREFIX):
        return None
    pairs = json.loads(value[len(REFERENCE_LIST_PREFIX):])
    if not isinstance(pairs, list) or not pairs or any(
        not isinstance(pair, list) or len(pair) != 2 or not all(isinstance(item, str) for item in pair)
        for pair in pairs
    ):
        raise ValueError("Elenco di riferimenti non valido")
    return pairs


def external_url(value: str) -> str | None:
    try:
        p = urlsplit(value)
        if (
            p.scheme.lower() in {"http", "https"} and p.hostname
            and p.username is None and p.password is None
            and not any(c.isspace() or ord(c) < 32 for c in value)
            and (p.port is None or 1 <= p.port <= 65535)
        ):
            return value
    except (ValueError, UnicodeError):
        pass
    return None


def classify_reference(value: str) -> str:
    if not external_url(value):
        return "archivio_interno"
    path = unquote(urlsplit(value).path).lower()
    return "pdf" if re.search(r"\.pdf(?:/|$)", path) else "pagina_pubblicazione"

