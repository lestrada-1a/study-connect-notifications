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


class StudyEnrollmentCreateRequest(BaseModel):
    """Payload to register or update a study's enrollment configuration."""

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
        description="Notification threshold percentage (0–100, default 80).",
    )


class StudyEnrollmentResponse(BaseModel):
    """Response for a study enrollment record."""

    model_config = ConfigDict(from_attributes=True)

    study_id: str
    target_enrollment: int
    current_enrollment: int
    threshold_pct: float
    threshold_notified: bool
    updated_at: Optional[datetime] = None
    enrollment_pct: float = Field(
        description="Computed enrollment percentage.",
    )


class EnrollmentUpdateRequest(BaseModel):
    """Payload to update a study's current enrollment count."""

    current_enrollment: int = Field(
        ...,
        ge=0,
        description="Updated enrollment count.",
    )


class ThresholdNotificationResponse(BaseModel):
    """Response when a threshold crossing is detected and notification fired."""

    study_id: str
    current_enrollment: int
    target_enrollment: int
    threshold_pct: float
    enrollment_pct: float = Field(
        description="Actual enrollment percentage achieved.",
    )
    notification_fired: bool = Field(
        description="Whether a new notification was triggered.",
    )
    detail: str = Field(
        description="Human-readable description of the notification event.",
    )
    audit_entry_id: Optional[str] = Field(
        default=None,
        description="ID of the audit log entry created (if notification fired).",
    )


class ThresholdConfigUpdateRequest(BaseModel):
    """Payload to update a study's threshold configuration."""

    threshold_pct: float = Field(
        ...,
        gt=0.0,
        le=100.0,
        description="New notification threshold percentage.",
    )
