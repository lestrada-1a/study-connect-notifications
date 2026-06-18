"""Core service layer for audit-log operations.

All business logic lives here so that it can be re-used from API endpoints,
CLI tools, or background workers without duplicating code.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from typing import Optional, Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import AuditLogEntry, NotificationEventType, StudyEnrollment
from .schemas import AuditLogCreateRequest, AuditLogQueryParams


# ── Write operations ─────────────────────────────────────────────────────


def create_audit_entry(
    db: Session,
    request: AuditLogCreateRequest,
) -> AuditLogEntry:
    """Persist a new **immutable** audit-log entry.

    The integrity hash is auto-computed by the ORM ``before_insert`` event
    defined in :pymod:`models`.
    """
    ts = request.timestamp
    if ts is not None and ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    entry = AuditLogEntry(
        notification_id=request.notification_id,
        event_type=request.event_type,
        user_id=request.user_id,
        timestamp=ts or datetime.now(timezone.utc),
        detail=request.detail,
        notification_type=request.notification_type,
        recipient=request.recipient,
        study_id=request.study_id,
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry


# ── Read / query operations ──────────────────────────────────────────────


def _apply_filters(
    stmt,
    params: AuditLogQueryParams,
):
    """Apply optional filter criteria to a SELECT statement."""
    if params.notification_id:
        stmt = stmt.where(
            AuditLogEntry.notification_id == params.notification_id,
        )
    if params.event_type:
        stmt = stmt.where(AuditLogEntry.event_type == params.event_type)
    if params.user_id:
        stmt = stmt.where(AuditLogEntry.user_id == params.user_id)
    if params.study_id:
        stmt = stmt.where(AuditLogEntry.study_id == params.study_id)
    if params.start_date:
        stmt = stmt.where(AuditLogEntry.timestamp >= params.start_date)
    if params.end_date:
        stmt = stmt.where(AuditLogEntry.timestamp <= params.end_date)
    return stmt


def query_audit_entries(
    db: Session,
    params: AuditLogQueryParams,
) -> tuple[list[AuditLogEntry], int]:
    """Return a **(page, total)** tuple of audit-log entries matching *params*."""
    # Total count
    count_stmt = select(func.count()).select_from(AuditLogEntry)
    count_stmt = _apply_filters(count_stmt, params)
    total: int = db.execute(count_stmt).scalar_one()

    # Data page
    data_stmt = (
        select(AuditLogEntry)
        .order_by(AuditLogEntry.timestamp.desc())
    )
    data_stmt = _apply_filters(data_stmt, params)
    data_stmt = data_stmt.offset((params.page - 1) * params.page_size).limit(
        params.page_size,
    )
    entries = list(db.execute(data_stmt).scalars().all())
    return entries, total


def get_audit_entry_by_id(
    db: Session,
    entry_id: str,
) -> Optional[AuditLogEntry]:
    """Return a single audit-log entry or ``None``."""
    return db.get(AuditLogEntry, entry_id)


def get_notification_timeline(
    db: Session,
    notification_id: str,
) -> list[AuditLogEntry]:
    """Return every event for a notification ordered chronologically."""
    stmt = (
        select(AuditLogEntry)
        .where(AuditLogEntry.notification_id == notification_id)
        .order_by(AuditLogEntry.timestamp.asc())
    )
    return list(db.execute(stmt).scalars().all())


# ── Integrity verification ───────────────────────────────────────────────


def verify_integrity(
    db: Session,
    params: Optional[AuditLogQueryParams] = None,
) -> dict:
    """Verify the integrity hash of matching entries.

    Returns a dict with ``total_checked``, ``valid_count``, ``invalid_count``,
    and ``invalid_ids``.
    """
    if params is None:
        params = AuditLogQueryParams(page=1, page_size=100_000)

    stmt = select(AuditLogEntry)
    stmt = _apply_filters(stmt, params)
    entries = db.execute(stmt).scalars().all()

    invalid_ids: list[str] = []
    for entry in entries:
        if not entry.verify_integrity():
            invalid_ids.append(entry.id)

    total = len(list(entries)) if not isinstance(entries, list) else len(entries)
    return {
        "total_checked": total,
        "valid_count": total - len(invalid_ids),
        "invalid_count": len(invalid_ids),
        "invalid_ids": invalid_ids,
    }


# ── CSV export ───────────────────────────────────────────────────────────

CSV_COLUMNS = [
    "id",
    "notification_id",
    "event_type",
    "user_id",
    "timestamp",
    "detail",
    "notification_type",
    "recipient",
    "study_id",
    "integrity_hash",
]


def export_csv(
    db: Session,
    params: Optional[AuditLogQueryParams] = None,
    max_rows: int = 500_000,
) -> str:
    """Export matching audit-log entries as a CSV string.

    Parameters
    ----------
    db:
        Active database session.
    params:
        Optional filter criteria.  Defaults to *all* entries.
    max_rows:
        Safety cap to avoid unbounded exports.

    Returns
    -------
    str
        CSV-formatted string including a header row.
    """
    if params is None:
        params = AuditLogQueryParams(page=1, page_size=max_rows)
    else:
        params = params.model_copy(update={"page": 1, "page_size": max_rows})

    stmt = (
        select(AuditLogEntry)
        .order_by(AuditLogEntry.timestamp.asc())
    )
    stmt = _apply_filters(stmt, params)
    stmt = stmt.limit(max_rows)
    entries = db.execute(stmt).scalars().all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(CSV_COLUMNS)
    for entry in entries:
        writer.writerow([
            entry.id,
            entry.notification_id,
            entry.event_type.value,
            entry.user_id,
            entry.timestamp.isoformat(),
            entry.detail or "",
            entry.notification_type or "",
            entry.recipient or "",
            entry.study_id or "",
            entry.integrity_hash,
        ])
    return buf.getvalue()


# ── Retention policy ─────────────────────────────────────────────────────


def get_retention_info(
    db: Session,
    retention_years: int = 7,
) -> dict:
    """Return information about the retention policy and record counts.

    Returns
    -------
    dict
        Contains ``retention_years``, ``earliest_retained_date``,
        ``total_records``, and ``records_beyond_retention``.
    """
    from dateutil.relativedelta import relativedelta

    cutoff = datetime.now(timezone.utc) - relativedelta(years=retention_years)

    total: int = db.execute(
        select(func.count()).select_from(AuditLogEntry),
    ).scalar_one()

    beyond: int = db.execute(
        select(func.count())
        .select_from(AuditLogEntry)
        .where(AuditLogEntry.timestamp < cutoff),
    ).scalar_one()

    return {
        "retention_years": retention_years,
        "earliest_retained_date": cutoff,
        "total_records": total,
        "records_beyond_retention": beyond,
    }



# ── Enrollment threshold operations ──────────────────────────────────────


def register_study(
    db: Session,
    study_id: str,
    target_enrollment: int,
    current_enrollment: int = 0,
    threshold_pct: float = 80.0,
) -> "StudyEnrollment":
    """Register a new study or update an existing one for enrollment tracking.

    If the study already exists, its configuration is updated.
    """
    study = db.get(StudyEnrollment, study_id)
    if study is None:
        study = StudyEnrollment(
            study_id=study_id,
            target_enrollment=target_enrollment,
            current_enrollment=current_enrollment,
            threshold_pct=threshold_pct,
            threshold_notified=False,
            updated_at=datetime.now(timezone.utc),
        )
        db.add(study)
    else:
        study.target_enrollment = target_enrollment
        study.current_enrollment = current_enrollment
        study.threshold_pct = threshold_pct
        study.updated_at = datetime.now(timezone.utc)
        # Reset notification flag if enrollment dropped below threshold
        if not study.has_crossed_threshold():
            study.threshold_notified = False
    db.commit()
    db.refresh(study)
    return study


def get_study_enrollment(
    db: Session,
    study_id: str,
) -> Optional["StudyEnrollment"]:
    """Return the enrollment record for a study, or None."""
    return db.get(StudyEnrollment, study_id)


def list_study_enrollments(
    db: Session,
) -> list["StudyEnrollment"]:
    """Return all tracked study enrollment records."""
    stmt = select(StudyEnrollment).order_by(StudyEnrollment.study_id)
    return list(db.execute(stmt).scalars().all())


def update_enrollment_count(
    db: Session,
    study_id: str,
    new_enrollment: int,
    user_id: str = "system",
) -> dict:
    """Update the enrollment count for a study and check threshold.

    Returns a dict with threshold crossing information and, if the threshold
    was newly crossed, creates an audit log entry for the notification event.
    """
    study = db.get(StudyEnrollment, study_id)
    if study is None:
        return {"error": f"Study {study_id!r} not found."}

    study.current_enrollment = new_enrollment
    study.updated_at = datetime.now(timezone.utc)

    pct = study.enrollment_pct()
    crossed = study.has_crossed_threshold()
    notification_fired = False
    audit_entry_id = None
    detail = (
        f"Study {study_id} enrollment updated to {new_enrollment}/{study.target_enrollment} "
        f"({pct:.1f}%). Threshold is {study.threshold_pct}%."
    )

    if crossed and not study.threshold_notified:
        # Fire the threshold notification
        study.threshold_notified = True
        notification_fired = True
        detail = (
            f"THRESHOLD CROSSED: Study {study_id} has reached "
            f"{new_enrollment}/{study.target_enrollment} ({pct:.1f}%) enrollment, "
            f"crossing the {study.threshold_pct}% threshold."
        )

        # Create audit log entry for the notification event
        audit_request = AuditLogCreateRequest(
            notification_id=f"threshold-{study_id}",
            event_type=NotificationEventType.THRESHOLD_CROSSED,
            user_id=user_id,
            detail=detail,
            notification_type="enrollment_threshold",
            recipient=user_id,
            study_id=study_id,
        )
        audit_entry = create_audit_entry(db, audit_request)
        audit_entry_id = audit_entry.id
    else:
        db.commit()

    # Reset notification if enrollment drops back below threshold
    if not crossed and study.threshold_notified:
        study.threshold_notified = False
        db.commit()
        db.refresh(study)

    return {
        "study_id": study_id,
        "current_enrollment": new_enrollment,
        "target_enrollment": study.target_enrollment,
        "threshold_pct": study.threshold_pct,
        "enrollment_pct": round(pct, 2),
        "notification_fired": notification_fired,
        "detail": detail,
        "audit_entry_id": audit_entry_id,
    }


def update_threshold_config(
    db: Session,
    study_id: str,
    threshold_pct: float,
) -> Optional["StudyEnrollment"]:
    """Update the threshold percentage for a study.

    Resets the notification flag if the new threshold is above the current
    enrollment percentage (so the notification can fire again when crossed).
    """
    study = db.get(StudyEnrollment, study_id)
    if study is None:
        return None

    study.threshold_pct = threshold_pct
    study.updated_at = datetime.now(timezone.utc)

    # Reset notification flag if enrollment is now below the new threshold
    if not study.has_crossed_threshold():
        study.threshold_notified = False

    db.commit()
    db.refresh(study)
    return study


def purge_expired_records(
    db: Session,
    retention_years: int = 7,
) -> int:
    """Delete audit entries older than the retention period.

    This is the **only** sanctioned delete path and should be invoked by a
    scheduled job (e.g. cron or Celery beat) — never by end-users directly.

    Returns the number of rows deleted.
    """
    from dateutil.relativedelta import relativedelta

    cutoff = datetime.now(timezone.utc) - relativedelta(years=retention_years)

    result = db.execute(
        AuditLogEntry.__table__.delete().where(
            AuditLogEntry.timestamp < cutoff,
        ),
    )
    db.commit()
    return result.rowcount  # type: ignore[return-value]
