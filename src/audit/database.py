"""Database engine and session management.

Provides a ``get_db`` dependency for FastAPI that yields a scoped session
and ensures proper cleanup.
"""

from __future__ import annotations

from collections.abc import Generator
from typing import Optional

from sqlalchemy import create_engine, Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import AuditSettings, get_settings
from .models import Base

_engine: Optional[Engine] = None
_SessionLocal: Optional[sessionmaker] = None


def get_engine(settings: Optional[AuditSettings] = None) -> Engine:
    """Return (and cache) the global SQLAlchemy engine."""
    global _engine
    if _engine is None:
        settings = settings or get_settings()
        connect_args = {}
        if settings.database_url.startswith("sqlite"):
            connect_args["check_same_thread"] = False
        _engine = create_engine(
            settings.database_url,
            connect_args=connect_args,
            echo=False,
        )
    return _engine


def get_session_factory(settings: Optional[AuditSettings] = None) -> sessionmaker:
    """Return (and cache) the global session factory."""
    global _SessionLocal
    if _SessionLocal is None:
        engine = get_engine(settings)
        _SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    return _SessionLocal


def init_db(settings: Optional[AuditSettings] = None) -> None:
    """Create all tables if they don't already exist."""
    engine = get_engine(settings)
    Base.metadata.create_all(bind=engine)


def get_db(settings: Optional[AuditSettings] = None) -> Generator[Session, None, None]:
    """FastAPI dependency that yields a database session."""
    factory = get_session_factory(settings)
    session = factory()
    try:
        yield session
    finally:
        session.close()


def reset_engine() -> None:
    """Reset cached engine and session factory (primarily for testing)."""
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionLocal = None
