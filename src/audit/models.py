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
    Column,
    DateTime,
    Enum,
    Index,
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


class NotificationChannel(str, enum.Enum):
    """Supported notification delivery channels."""

    EMAIL = "email"
    MS_TEAMS = "ms_teams"
    IN_APP = "in_app"


class DigestFrequency(str, enum.Enum):
    """How often batched/digest notifications are sent."""

    REALTIME = "realtime"
    HOURLY = "hourly"
    DAILY = "daily"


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


class NotificationPreference(Base):
    """Per-user notification preference settings.

    Stores the investigator's preferred delivery channels, digest frequency,
    and an ``updated_at`` timestamp that downstream systems can poll to detect
    changes (acceptance criterion: changes take effect within 1 minute).
    """

    __tablename__ = "notification_preferences"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        doc="Unique identifier for this preference record.",
    )

    user_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        unique=True,
        index=True,
        doc="Investigator / user this preference belongs to.",
    )

    channels: Mapped[str] = mapped_column(
        String(256),
        nullable=False,
        default=NotificationChannel.EMAIL.value,
        doc="Comma-separated list of enabled channels (email, ms_teams, in_app).",
    )

    frequency: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=DigestFrequency.REALTIME.value,
        doc="Digest frequency: realtime, hourly, or daily.",
    )

    quiet_hours_start: Mapped[Optional[str]] = mapped_column(
        String(5),
        nullable=True,
        default=None,
        doc="Start of quiet hours in HH:MM format (24h, UTC).",
    )

    quiet_hours_end: Mapped[Optional[str]] = mapped_column(
        String(5),
        nullable=True,
        default=None,
        doc="End of quiet hours in HH:MM format (24h, UTC).",
    )

    quiet_hours_timezone: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True,
        default="UTC",
        doc="IANA timezone name for interpreting quiet hours.",
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        doc="When the preference record was first created.",
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        doc="Last modification timestamp; polled to enforce <1 min propagation.",
    )

    def get_channels(self) -> list[NotificationChannel]:
        """Return the enabled channels as a list of enum values."""
        return [NotificationChannel(c.strip()) for c in self.channels.split(",") if c.strip()]

    def set_channels(self, channel_list: list[NotificationChannel]) -> None:
        """Set channels from a list of enum values."""
        self.channels = ",".join(c.value for c in channel_list)

    def __repr__(self) -> str:
        return (
            f"<NotificationPreference user={self.user_id!r} "
            f"channels={self.channels!r} freq={self.frequency!r}>"
        )


class StudySubscription(Base):
    """Per-user, per-study notification subscription.

    Allows investigators to subscribe/unsubscribe from notifications for
    specific clinical studies.  An absent row means "not subscribed".
    """

    __tablename__ = "study_subscriptions"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        doc="Unique identifier for this subscription record.",
    )

    user_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        index=True,
        doc="Investigator / user who owns this subscription.",
    )

    study_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
        doc="Clinical study identifier.",
    )

    is_active: Mapped[bool] = mapped_column(
        nullable=False,
        default=True,
        doc="Whether the subscription is currently active.",
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        Index("ix_study_sub_user_study", "user_id", "study_id", unique=True),
    )

    def __repr__(self) -> str:
        return (
            f"<StudySubscription user={self.user_id!r} study={self.study_id!r} "
            f"active={self.is_active!r}>"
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
