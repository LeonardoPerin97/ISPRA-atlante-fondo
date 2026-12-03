"""ASGI entry point for the catalogue."""
from .factory import create_app

app = create_app()
