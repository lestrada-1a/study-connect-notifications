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

from .models import AuditLogEntry, NotificationEventType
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
