"""API layer — HTTP controllers/views (FastAPI). thin: parse → service → serialize."""

from .app import app, create_app, serve

__all__ = ["app", "create_app", "serve"]
