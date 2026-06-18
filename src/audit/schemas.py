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


class StudyEnrollmentConfigCreate(BaseModel):
    """Payload for creating or updating a study enrollment configuration."""

    study_id: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="Clinical study identifier.",
    )
    target_enrollment: int = Field(
        ...,
        gt=0,
        description="Target number of enrolled participants.",
    )
    threshold_pct: float = Field(
        default=80.0,
        gt=0.0,
        le=100.0,
        description="Notification threshold percentage (default 80%).",
    )
    current_enrollment: int = Field(
        default=0,
        ge=0,
        description="Current enrollment count (default 0).",
    )


class StudyEnrollmentConfigResponse(BaseModel):
    """Response for a study enrollment configuration."""

    model_config = ConfigDict(from_attributes=True)

    study_id: str
    target_enrollment: int
    current_enrollment: int
    threshold_pct: float
    notification_sent: bool
    created_at: datetime
    updated_at: datetime


class EnrollmentUpdateRequest(BaseModel):
    """Payload for recording an enrollment update."""

    new_enrollment_count: int = Field(
        ...,
        ge=0,
        description="Updated enrollment count for the study.",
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


class ThresholdNotification(BaseModel):
    """Details of a threshold crossing notification."""

    study_id: str = Field(..., description="Clinical study identifier.")
    current_enrollment: int = Field(
        ..., description="Current enrollment count at time of notification."
    )
    target_enrollment: int = Field(
        ..., description="Target enrollment for the study."
    )
    threshold_pct: float = Field(
        ..., description="Configured threshold percentage."
    )
    achieved_pct: float = Field(
        ..., description="Actual percentage achieved."
    )
    notification_id: str = Field(
        ..., description="ID of the generated notification."
    )
    audit_entry_id: str = Field(
        ..., description="ID of the audit log entry created."
    )
    message: str = Field(
        ..., description="Human-readable notification message."
    )


class EnrollmentUpdateResponse(BaseModel):
    """Response after processing an enrollment update."""

    study_id: str
    previous_enrollment: int
    current_enrollment: int
    target_enrollment: int
    achieved_pct: float
    threshold_pct: float
    threshold_crossed: bool
    notification: Optional[ThresholdNotification] = None
