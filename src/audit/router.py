"""FastAPI router for the notification audit trail REST API.

Endpoints
---------
POST   /audit                  – Record a new audit event
GET    /audit                  – Query / list audit entries (paginated)
GET    /audit/{entry_id}       – Get a single audit entry by ID
GET    /audit/notification/{notification_id}/timeline
                               – Full chronological timeline for one notification
GET    /audit/export/csv       – Export matching entries as CSV download
GET    /audit/integrity/verify – Verify integrity hashes
GET    /audit/retention/info   – Retention policy information
POST   /audit/retention/purge  – Purge records beyond retention period
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from .config import AuditSettings, get_settings
from .database import get_db
from .models import NotificationEventType
from .schemas import (
    AuditLogCreateRequest,
    AuditLogListResponse,
    AuditLogQueryParams,
    AuditLogResponse,
    EnrollmentNotificationResponse,
    EnrollmentThresholdCreateRequest,
    EnrollmentThresholdResponse,
    EnrollmentUpdateRequest,
    IntegrityCheckResponse,
    RetentionPolicyInfo,
)
from .service import (
    check_and_notify_threshold,
    create_audit_entry,
    create_or_update_threshold_config,
    export_csv,
    get_audit_entry_by_id,
    get_notification_timeline,
    get_retention_info,
    get_threshold_config,
    list_threshold_configs,
    purge_expired_records,
    query_audit_entries,
    reset_threshold_notification,
    verify_integrity,
)

router = APIRouter(prefix="/audit", tags=["audit"])


# ── Dependency helpers ───────────────────────────────────────────────────


def db_session_dependency():
    """Yield a database session (FastAPI dependency)."""
    yield from get_db()


def _build_query_params(
    notification_id: Optional[str] = Query(None),
    event_type: Optional[NotificationEventType] = Query(None),
    user_id: Optional[str] = Query(None),
    study_id: Optional[str] = Query(None),
    start_date: Optional[datetime] = Query(None),
    end_date: Optional[datetime] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=1000),
) -> AuditLogQueryParams:
    """Build query params from request query string (with API-level validation)."""
    return AuditLogQueryParams(
        notification_id=notification_id,
        event_type=event_type,
        user_id=user_id,
        study_id=study_id,
        start_date=start_date,
        end_date=end_date,
        page=page,
        page_size=page_size,
    )


# ── Endpoints ────────────────────────────────────────────────────────────


@router.post(
    "",
    response_model=AuditLogResponse,
    status_code=201,
    summary="Record a notification audit event",
)
def record_event(
    body: AuditLogCreateRequest,
    db: Session = Depends(db_session_dependency),
):
    """Append an immutable audit-log entry for a notification lifecycle event."""
    entry = create_audit_entry(db, body)
    return entry


@router.get(
    "",
    response_model=AuditLogListResponse,
    summary="Query audit log entries",
)
def list_entries(
    params: AuditLogQueryParams = Depends(_build_query_params),
    db: Session = Depends(db_session_dependency),
):
    """Return a paginated, filterable list of audit-log entries."""
    entries, total = query_audit_entries(db, params)
    return AuditLogListResponse(
        total=total,
        page=params.page,
        page_size=params.page_size,
        items=entries,
    )


@router.get(
    "/export/csv",
    summary="Export audit log as CSV",
    responses={200: {"content": {"text/csv": {}}}},
)
def export_csv_endpoint(
    params: AuditLogQueryParams = Depends(_build_query_params),
    db: Session = Depends(db_session_dependency),
    settings: AuditSettings = Depends(get_settings),
):
    """Download matching audit-log entries as a CSV file."""
    csv_content = export_csv(db, params, max_rows=settings.csv_max_rows)

    def _iter():
        yield csv_content

    return StreamingResponse(
        _iter(),
        media_type="text/csv",
        headers={
            "Content-Disposition": "attachment; filename=audit_log_export.csv",
        },
    )


@router.get(
    "/integrity/verify",
    response_model=IntegrityCheckResponse,
    summary="Verify audit log integrity",
)
def verify_integrity_endpoint(
    params: AuditLogQueryParams = Depends(_build_query_params),
    db: Session = Depends(db_session_dependency),
):
    """Check the SHA-256 integrity hash of each matching entry."""
    result = verify_integrity(db, params)
    return result


@router.get(
    "/retention/info",
    response_model=RetentionPolicyInfo,
    summary="Retention policy information",
)
def retention_info(
    db: Session = Depends(db_session_dependency),
    settings: AuditSettings = Depends(get_settings),
):
    """Return information about the current data-retention policy."""
    info = get_retention_info(db, retention_years=settings.retention_years)
    return info


@router.post(
    "/retention/purge",
    summary="Purge records beyond retention period",
    response_model=dict,
)
def purge_records(
    db: Session = Depends(db_session_dependency),
    settings: AuditSettings = Depends(get_settings),
):
    """Delete audit entries older than the configured retention period.

    ⚠️ This is a destructive operation intended for scheduled maintenance only.
    """
    deleted = purge_expired_records(db, retention_years=settings.retention_years)
    return {"deleted_count": deleted}


@router.get(
    "/notification/{notification_id}/timeline",
    response_model=list[AuditLogResponse],
    summary="Notification event timeline",
)
def notification_timeline(
    notification_id: str,
    db: Session = Depends(db_session_dependency),
):
    """Return every audit event for a specific notification in chronological order."""
    entries = get_notification_timeline(db, notification_id)
    if not entries:
        raise HTTPException(
            status_code=404,
            detail=f"No audit entries found for notification {notification_id!r}.",
        )
    return entries


# ── Enrollment threshold endpoints ───────────────────────────────────────


@router.post(
    "/enrollment/thresholds",
    response_model=EnrollmentThresholdResponse,
    status_code=201,
    summary="Create or update enrollment threshold configuration",
    tags=["enrollment"],
)
def create_threshold(
    body: EnrollmentThresholdCreateRequest,
    db: Session = Depends(db_session_dependency),
):
    """Create or update an enrollment threshold configuration for a study.

    If a configuration already exists for the given study_id it is updated.
    The default threshold is 80 %.
    """
    config = create_or_update_threshold_config(db, body)
    return config


@router.get(
    "/enrollment/thresholds",
    response_model=list[EnrollmentThresholdResponse],
    summary="List all enrollment threshold configurations",
    tags=["enrollment"],
)
def list_thresholds(
    db: Session = Depends(db_session_dependency),
):
    """Return all enrollment threshold configurations."""
    return list_threshold_configs(db)


@router.get(
    "/enrollment/thresholds/{study_id}",
    response_model=EnrollmentThresholdResponse,
    summary="Get enrollment threshold configuration for a study",
    tags=["enrollment"],
)
def get_threshold(
    study_id: str,
    db: Session = Depends(db_session_dependency),
):
    """Return the enrollment threshold configuration for a specific study."""
    config = get_threshold_config(db, study_id)
    if config is None:
        raise HTTPException(
            status_code=404,
            detail=f"No enrollment threshold configuration found for study {study_id!r}.",
        )
    return config


@router.post(
    "/enrollment/thresholds/{study_id}/enroll",
    response_model=EnrollmentNotificationResponse,
    summary="Update enrollment and check threshold",
    tags=["enrollment"],
)
def update_enrollment(
    study_id: str,
    body: EnrollmentUpdateRequest,
    db: Session = Depends(db_session_dependency),
):
    """Update the current enrollment count for a study and check whether
    the configured threshold has been crossed.

    If the threshold is crossed for the first time, a ``THRESHOLD_CROSSED``
    audit-log entry is created automatically and ``notification_triggered``
    is set to ``true`` in the response.
    """
    try:
        result = check_and_notify_threshold(db, study_id, body)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return result


@router.post(
    "/enrollment/thresholds/{study_id}/reset",
    response_model=EnrollmentThresholdResponse,
    summary="Reset threshold notification flag",
    tags=["enrollment"],
)
def reset_threshold(
    study_id: str,
    db: Session = Depends(db_session_dependency),
):
    """Reset the notification-fired flag so the threshold can fire again.

    Useful after enrollment targets are revised.
    """
    try:
        config = reset_threshold_notification(db, study_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return config


@router.get(
    "/{entry_id}",
    response_model=AuditLogResponse,
    summary="Get a single audit entry",
)
def get_entry(
    entry_id: str,
    db: Session = Depends(db_session_dependency),
):
    """Retrieve a single audit-log entry by its unique ID."""
    entry = get_audit_entry_by_id(db, entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Audit entry not found.")
    return entry
