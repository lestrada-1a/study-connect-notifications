"""Application configuration using pydantic-settings.

All values can be overridden via environment variables prefixed with
``AUDIT_`` (e.g. ``AUDIT_DATABASE_URL``).
"""

from __future__ import annotations

from pydantic_settings import BaseSettings


class AuditSettings(BaseSettings):
    """Configuration for the notification audit trail service."""

    model_config = {"env_prefix": "AUDIT_"}

    # ── Database ─────────────────────────────────────────────────────────
    database_url: str = "sqlite:///./audit_trail.db"

    # ── Retention ────────────────────────────────────────────────────────
    retention_years: int = 7

    # ── CSV export ───────────────────────────────────────────────────────
    csv_max_rows: int = 500_000

    # ── Enrollment thresholds ────────────────────────────────────────────
    default_threshold_pct: float = 80.0

    # ── API ──────────────────────────────────────────────────────────────
    api_title: str = "Notification Audit Trail"
    api_version: str = "1.0.0"


def get_settings() -> AuditSettings:
    """Return a cached settings instance."""
    return AuditSettings()
