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
    IntegrityCheckResponse,
    RetentionPolicyInfo,
)
from .service import (
    create_audit_entry,
    export_csv,
    get_audit_entry_by_id,
    get_notification_timeline,
    get_retention_info,
    purge_expired_records,
    query_audit_entries,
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
