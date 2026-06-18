"""Pydantic schemas for the audit trail REST API.

These schemas handle request validation and response serialisation and are
intentionally decoupled from the SQLAlchemy models so the API surface can
evolve independently of the persistence layer.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from .models import NotificationEventType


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


# ── Enrollment threshold schemas ─────────────────────────────────────────


class EnrollmentThresholdCreateRequest(BaseModel):
    """Payload for creating/updating enrollment threshold configuration."""

    study_id: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="Clinical study identifier.",
    )
    target_enrollment: int = Field(
        ...,
        gt=0,
        description="Target number of participants for the study.",
    )
    current_enrollment: int = Field(
        default=0,
        ge=0,
        description="Current number of enrolled participants.",
    )
    threshold_pct: float = Field(
        default=80.0,
        gt=0.0,
        le=100.0,
        description="Percentage threshold that triggers a notification (default 80%).",
    )


class EnrollmentUpdateRequest(BaseModel):
    """Payload for updating enrollment count for a study."""

    current_enrollment: int = Field(
        ...,
        ge=0,
        description="Updated enrollment count.",
    )
    user_id: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description="User recording the enrollment update.",
    )
    recipient: Optional[str] = Field(
        default=None,
        max_length=256,
        description="Notification recipient (email, user-id, or channel).",
    )


class EnrollmentThresholdResponse(BaseModel):
    """Response schema for enrollment threshold configuration."""

    model_config = ConfigDict(from_attributes=True)

    study_id: str
    target_enrollment: int
    current_enrollment: int
    threshold_pct: float
    notification_fired: bool
    created_at: datetime
    updated_at: datetime


class EnrollmentNotificationResponse(BaseModel):
    """Response returned when an enrollment update is processed."""

    study_id: str
    current_enrollment: int
    target_enrollment: int
    threshold_pct: float
    percentage_achieved: float
    notification_triggered: bool
    audit_entry: Optional[AuditLogResponse] = None
    message: str
