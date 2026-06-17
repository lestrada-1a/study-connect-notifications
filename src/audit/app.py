"""FastAPI application factory for the notification audit trail service."""

from __future__ import annotations

from fastapi import FastAPI

from .config import get_settings
from .database import init_db
from .preferences_router import router as preferences_router
from .router import router


def create_app() -> FastAPI:
    """Build and return the configured FastAPI application."""
    settings = get_settings()

    app = FastAPI(
        title=settings.api_title,
        version=settings.api_version,
        description=(
            "Immutable audit trail for notification delivery lifecycle events. "
            "Supports GxP compliance with tamper-evident logging, CSV export, "
            "and configurable retention policies."
        ),
    )

    # Initialise the database on startup
    @app.on_event("startup")
    def _startup():
        init_db(settings)

    app.include_router(router)
    app.include_router(preferences_router)

    return app


# Default app instance for ``uvicorn src.audit.app:app``
app = create_app()
