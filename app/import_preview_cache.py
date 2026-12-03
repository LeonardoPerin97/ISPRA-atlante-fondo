"""Reuse recent, read-only previews while their validation inputs are current."""
from collections import OrderedDict
from threading import Lock
from time import monotonic

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .database import validation_generation
from .territory_reference import reference_fingerprint


class ImportPreviewCache:
    def __init__(self, engine):
        self.engine = engine
        self.entries = OrderedDict()
        self.lock = Lock()

    def get(self, identity, revision):
        key = identity, revision
        with self.lock:
            entry = self.entries.get(key)
            if entry is None:
                return None
            expires, result = entry
            if monotonic() >= expires:
                del self.entries[key]
                return None
            self.entries.move_to_end(key)
        try:
            with Session(self.engine) as session:
                if validation_generation(session) != result.catalogue_generation:
                    return None
            if reference_fingerprint() == result.reference_fingerprint:
                return result
        except (SQLAlchemyError, OSError):
            # A fresh validation will surface catalogue or reference errors.
            return None

    def put(self, identity, revision, result):
        if (result.catalogue_generation is None or not result.reference_fingerprint
                or any(issue.code == "catalogue_preview_error" for issue in result.errors)):
            return
        # Large duplicate clusters can make an otherwise short preview expensive to retain.
        if sum(len(case["candidati"]) for case in result.duplicate_cases) > 1000:
            return
        key = identity, revision
        with self.lock:
            self.entries[key] = (monotonic() + 45, result)
            self.entries.move_to_end(key)
            while len(self.entries) > 2:
                self.entries.popitem(last=False)
