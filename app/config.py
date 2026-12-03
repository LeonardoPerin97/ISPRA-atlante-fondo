from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent


def _require_https():
    value = os.getenv("ATLANTE_REQUIRE_HTTPS", "0")
    if value not in {"0", "1"}:
        raise ValueError("ATLANTE_REQUIRE_HTTPS deve essere 0 oppure 1.")
    return value == "1"


@dataclass(frozen=True, slots=True)
class Settings:
    app_title: str = os.getenv("APP_TITLE", "Atlante del Fondo")
    database_url: str = os.getenv(
        "DATABASE_URL",
        f"sqlite:///{PROJECT_DIR / 'data' / 'catalogo.sqlite3'}",
    )
    require_https: bool = _require_https()


settings = Settings()
