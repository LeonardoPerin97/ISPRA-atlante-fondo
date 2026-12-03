"""Session-bound previews for direct document edits and catalogue merges."""
from __future__ import annotations

import secrets
from threading import Lock
from time import monotonic

from .excel_upload import UploadError

PREVIEW_LIMIT = 16
CATALOGUE_MANAGEMENT_PATH = "/gestione-catalogo"


def catalogue_management_path(request):
    return request.scope.get("root_path", "").rstrip("/") + CATALOGUE_MANAGEMENT_PATH


def browser_token(request):
    return request.state.csrf


def same_token(expected, value):
    return (
        isinstance(expected, str) and bool(expected) and isinstance(value, str) and bool(value)
        and secrets.compare_digest(expected.encode(), value.encode())
    )


class PreviewStore:
    """Bound the lifetime and number of unfinished previews held by one process."""

    def __init__(self):
        self.entries = {}
        self.lock = Lock()

    @staticmethod
    def _busy(draft):
        lock = getattr(draft, "lock", None)
        return lock is not None and lock.locked()

    def _expire(self):
        now = monotonic()
        for browser, draft in list(self.entries.items()):
            if draft.expires <= now and not self._busy(draft):
                del self.entries[browser]

    def get(self, browser, identity):
        if not isinstance(identity, str):
            return None
        with self.lock:
            self._expire()
            draft = self.entries.get((browser, identity))
            return draft if draft and draft.expires > monotonic() else None

    def put(self, browser, draft):
        with self.lock:
            self._expire()
            if len(self.entries) >= PREVIEW_LIMIT:
                oldest = min(
                    (key for key, entry in self.entries.items() if not self._busy(entry)),
                    key=lambda key: self.entries[key].expires, default=None,
                )
                if oldest is None:
                    raise UploadError("Ci sono troppe anteprime in uso. Riprova tra poco.", 503)
                del self.entries[oldest]
            self.entries[browser, draft.id] = draft

    def consume(self, browser, draft):
        with self.lock:
            if self.entries.get((browser, draft.id)) is not draft or draft.expires <= monotonic():
                return False
            del self.entries[browser, draft.id]
            return True
