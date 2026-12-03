"""Application setup for the web catalogue and editorial work."""
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.gzip import GZipMiddleware

from .access_web import access_guard, register_access
from .config import settings
from .consultation import register_consultation
from .database import build_engine, init_db
from .import_web import register_imports
from .models import Document
from .territory import AmbiguousAreaError

APP_DIR = Path(__file__).resolve().parent


def create_app(db_engine=None) -> FastAPI:
    engine = db_engine or build_engine()
    init_db(engine)

    app = FastAPI(
        title=settings.app_title,
        description="Catalogo ricercabile di studi e documenti sui valori di fondo.",
        version="4.0.48", docs_url=None, redoc_url=None, openapi_url=None,
        dependencies=[Depends(access_guard(engine, require_https=settings.require_https))],
    )
    app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=6)
    app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
    templates = Jinja2Templates(directory=APP_DIR / "templates")

    @app.middleware("http")
    async def private_pages(request: Request, call_next):
        response = await call_next(request)
        if not request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.exception_handler(AmbiguousAreaError)
    def invalid_filter(request: Request, exc: ValueError):
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.get("/health", include_in_schema=False)
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready", include_in_schema=False)
    def ready():
        try:
            with engine.connect() as connection:
                connection.execute(select(Document.id).limit(1)).first()
        except SQLAlchemyError:
            return JSONResponse(status_code=503, content={"status": "not_ready"})
        return {"status": "ready"}

    register_access(app, templates, engine)
    register_consultation(app, templates, engine)
    register_imports(app, templates, engine)
    return app

