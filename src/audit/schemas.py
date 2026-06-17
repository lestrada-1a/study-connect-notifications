"""Pydantic schemas for the audit trail REST API.

These schemas handle request validation and response serialisation and are
intentionally decoupled from the SQLAlchemy models so the API surface can
evolve independently of the persistence layer.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from .models import DigestFrequency, NotificationChannel, NotificationEventType


# ── Request schemas ──────────────────────────────────────────────────────


class AuditLogCreateRequest(BaseModel):
    """Payload accepted when recording a new audit event."""

    notification_id: str = Field(
        ...,
        min_length=1,
        max_length=36,
        description="Identifier of the notification.",
    )
    event_type: NotificationEventType = Field(
        ...,
        description="Lifecycle event being recorded.",
    )
    user_id: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description="User who triggered or received this event.",
    )
    timestamp: Optional[datetime] = Field(
        default=None,
        description="UTC timestamp; server will default to now if omitted.",
    )
    detail: Optional[str] = Field(
        default=None,
        max_length=2000,
        description="Optional detail or context.",
    )
    notification_type: Optional[str] = Field(
        default=None,
        max_length=128,
        description="Category of notification.",
    )
    recipient: Optional[str] = Field(
        default=None,
        max_length=256,
        description="Intended recipient.",
    )
    study_id: Optional[str] = Field(
        default=None,
        max_length=64,
        description="Clinical study identifier.",
    )


# ── Response schemas ─────────────────────────────────────────────────────


class AuditLogResponse(BaseModel):
    """Single audit-log entry returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    notification_id: str
    event_type: NotificationEventType
    user_id: str
    timestamp: datetime
    detail: Optional[str] = None
    notification_type: Optional[str] = None
    recipient: Optional[str] = None
    study_id: Optional[str] = None
    integrity_hash: str


class AuditLogListResponse(BaseModel):
    """Paginated list of audit-log entries."""

    total: int = Field(..., description="Total matching records.")
    page: int = Field(..., description="Current page (1-based).")
    page_size: int = Field(..., description="Records per page.")
    items: list[AuditLogResponse]


class AuditLogQueryParams(BaseModel):
    """Query parameters for filtering audit log entries."""

    notification_id: Optional[str] = None
    event_type: Optional[NotificationEventType] = None
    user_id: Optional[str] = None
    study_id: Optional[str] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=50, ge=1)


class IntegrityCheckResponse(BaseModel):
    """Result of verifying audit-log integrity."""

    total_checked: int
    valid_count: int
    invalid_count: int
    invalid_ids: list[str] = Field(
        default_factory=list,
        description="IDs of entries whose integrity hash does not match.",
    )


class RetentionPolicyInfo(BaseModel):
    """Information about the current retention policy."""

    retention_years: int
    earliest_retained_date: datetime
    total_records: int
    records_beyond_retention: int


# ── Notification preference schemas ──────────────────────────────────────


class QuietHoursConfig(BaseModel):
    """Quiet hours window during which notifications are suppressed."""

    start: str = Field(
        ...,
        pattern=r"^\d{2}:\d{2}$",
        description="Start time in HH:MM format (24h).",
        examples=["22:00"],
    )
    end: str = Field(
        ...,
        pattern=r"^\d{2}:\d{2}$",
        description="End time in HH:MM format (24h).",
        examples=["07:00"],
    )
    timezone: str = Field(
        default="UTC",
        max_length=64,
        description="IANA timezone name (e.g. 'America/New_York').",
    )


class NotificationPreferenceCreate(BaseModel):
    """Payload for creating or fully replacing a user's notification preferences."""

    channels: list[NotificationChannel] = Field(
        default=[NotificationChannel.EMAIL],
        min_length=1,
        description="One or more delivery channels.",
    )
    frequency: DigestFrequency = Field(
        default=DigestFrequency.REALTIME,
        description="Digest / batching frequency.",
    )
    quiet_hours: Optional[QuietHoursConfig] = Field(
        default=None,
        description="Optional quiet-hours window.",
    )


class NotificationPreferenceUpdate(BaseModel):
    """Payload for partially updating notification preferences."""

    channels: Optional[list[NotificationChannel]] = Field(
        default=None,
        min_length=1,
        description="One or more delivery channels.",
    )
    frequency: Optional[DigestFrequency] = Field(
        default=None,
        description="Digest / batching frequency.",
    )
    quiet_hours: Optional[QuietHoursConfig] = Field(
        default=None,
        description="Quiet-hours window (set to null to clear).",
    )


class NotificationPreferenceResponse(BaseModel):
    """A user's current notification preferences."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    channels: list[NotificationChannel]
    frequency: DigestFrequency
    quiet_hours: Optional[QuietHoursConfig] = None
    created_at: datetime
    updated_at: datetime


class StudySubscriptionCreate(BaseModel):
    """Payload for subscribing to a study's notifications."""

    study_id: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="Clinical study identifier to subscribe to.",
    )
    is_active: bool = Field(
        default=True,
        description="Whether the subscription is active.",
    )


class StudySubscriptionResponse(BaseModel):
    """A single study subscription record."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    study_id: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


class StudySubscriptionListResponse(BaseModel):
    """List of study subscriptions for a user."""

    user_id: str
    subscriptions: list[StudySubscriptionResponse]
