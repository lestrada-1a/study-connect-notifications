"""SQLAlchemy models for the notification audit trail.

The audit_log table is designed to be append-only (immutable). Records are
never updated or deleted during normal operation. A SHA-256 integrity hash
is computed at insert time so that any tampering can be detected.
"""

from __future__ import annotations

import enum
import hashlib
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Enum,
    Float,
    Index,
    Integer,
    String,
    Text,
    event,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Shared declarative base for all ORM models."""


class NotificationEventType(str, enum.Enum):
    """Lifecycle events tracked for every notification."""

    CREATED = "created"
    SENT = "sent"
    DELIVERED = "delivered"
    READ = "read"
    ACKNOWLEDGED = "acknowledged"
    THRESHOLD_CROSSED = "threshold_crossed"


class AuditLogEntry(Base):
    """Immutable audit-log row for a single notification lifecycle event.

    The ``integrity_hash`` column stores a SHA-256 digest computed over the
    canonical fields so that post-hoc tampering is detectable.  The hash is
    populated automatically via the ``before_insert`` ORM event.
    """

    __tablename__ = "audit_log"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        doc="Unique identifier for this audit entry (UUID v4).",
    )

    notification_id: Mapped[str] = mapped_column(
        String(36),
        nullable=False,
        index=True,
        doc="Identifier of the notification this event belongs to.",
    )

    event_type: Mapped[NotificationEventType] = mapped_column(
        Enum(NotificationEventType, native_enum=False, length=20),
        nullable=False,
        doc="Lifecycle event type.",
    )

    user_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        index=True,
        doc="User who triggered or received this event.",
    )

    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        doc="UTC timestamp when the event occurred (always stored as UTC).",
    )

    @property
    def utc_timestamp(self) -> datetime:
        """Return the timestamp with UTC timezone info, even if the DB dropped it."""
        if self.timestamp is not None and self.timestamp.tzinfo is None:
            return self.timestamp.replace(tzinfo=timezone.utc)
        return self.timestamp

    detail: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        default=None,
        doc="Optional human-readable detail or context for the event.",
    )

    notification_type: Mapped[Optional[str]] = mapped_column(
        String(128),
        nullable=True,
        default=None,
        doc="Category of notification (e.g. enrollment_threshold, safety_signal).",
    )

    recipient: Mapped[Optional[str]] = mapped_column(
        String(256),
        nullable=True,
        default=None,
        doc="Intended recipient (email, user-id, or channel).",
    )

    study_id: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True,
        default=None,
        index=True,
        doc="Clinical study identifier for cross-referencing.",
    )

    integrity_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="",
        doc="SHA-256 hash of canonical fields for tamper detection.",
    )

    # ── table-level indices ──────────────────────────────────────────────
    __table_args__ = (
        Index("ix_audit_log_timestamp", "timestamp"),
        Index("ix_audit_log_event_type", "event_type"),
        Index(
            "ix_audit_log_notification_event",
            "notification_id",
            "event_type",
        ),
    )

    # ── helpers ──────────────────────────────────────────────────────────

    def compute_integrity_hash(self) -> str:
        """Return a SHA-256 hex digest over the canonical audit fields.

        Uses the UTC-normalised timestamp so the hash is stable regardless of
        whether the database backend preserves timezone info (e.g. SQLite does not).
        """
        ts = self.utc_timestamp
        canonical = (
            f"{self.id}|{self.notification_id}|{self.event_type.value}"
            f"|{self.user_id}|{ts.isoformat()}"
            f"|{self.detail or ''}|{self.notification_type or ''}"
            f"|{self.recipient or ''}|{self.study_id or ''}"
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def verify_integrity(self) -> bool:
        """Return ``True`` if the stored hash matches a fresh computation."""
        return self.integrity_hash == self.compute_integrity_hash()

    def __repr__(self) -> str:
        return (
            f"<AuditLogEntry id={self.id!r} notification={self.notification_id!r} "
            f"event={self.event_type.value!r} user={self.user_id!r} "
            f"ts={self.timestamp.isoformat()!r}>"
        )


# ── ORM event: auto-populate integrity hash before INSERT ────────────────

@event.listens_for(AuditLogEntry, "before_insert")
def _set_integrity_hash(mapper, connection, target: AuditLogEntry):  # noqa: ARG001
    """Compute and assign the integrity hash just before the row is persisted."""
    if not target.id:
        target.id = str(uuid.uuid4())
    if target.timestamp is None:
        target.timestamp = datetime.now(timezone.utc)
    target.integrity_hash = target.compute_integrity_hash()


# ── Enrollment threshold models ─────────────────────────────────────────


class StudyEnrollmentConfig(Base):
    """Per-study enrollment threshold configuration.

    Stores the enrollment target, current count, configurable threshold
    percentage, and whether a notification has already been sent for the
    current threshold crossing (to prevent duplicate alerts).
    """

    __tablename__ = "study_enrollment_config"

    study_id: Mapped[str] = mapped_column(
        String(64),
        primary_key=True,
        doc="Clinical study identifier.",
    )

    target_enrollment: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        doc="Target number of enrolled participants.",
    )

    current_enrollment: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        doc="Current number of enrolled participants.",
    )

    threshold_pct: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=80.0,
        doc="Notification threshold as a percentage (default 80%).",
    )

    notification_sent: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        doc="Whether the threshold notification has already been sent.",
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        doc="When this configuration was created.",
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        doc="When this configuration was last updated.",
    )

    def __repr__(self) -> str:
        return (
            f"<StudyEnrollmentConfig study={self.study_id!r} "
            f"enrollment={self.current_enrollment}/{self.target_enrollment} "
            f"threshold={self.threshold_pct}% sent={self.notification_sent}>"
        )
