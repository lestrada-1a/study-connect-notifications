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

from .models import (
    AuditLogEntry,
    NotificationChannel,
    NotificationEventType,
    NotificationPreference,
    StudySubscription,
)
from .schemas import (
    AuditLogCreateRequest,
    AuditLogQueryParams,
    NotificationPreferenceCreate,
    NotificationPreferenceUpdate,
    StudySubscriptionCreate,
)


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


# ── Notification preference operations ───────────────────────────────────


def get_user_preferences(
    db: Session,
    user_id: str,
) -> Optional[NotificationPreference]:
    """Return the notification preferences for *user_id*, or ``None``."""
    stmt = select(NotificationPreference).where(
        NotificationPreference.user_id == user_id,
    )
    return db.execute(stmt).scalars().first()


def upsert_user_preferences(
    db: Session,
    user_id: str,
    request: NotificationPreferenceCreate,
) -> NotificationPreference:
    """Create or fully replace notification preferences for *user_id*.

    If a record already exists it is updated in-place; otherwise a new row is
    inserted.  The ``updated_at`` column is always refreshed so that downstream
    systems can detect the change within 1 minute.
    """
    pref = get_user_preferences(db, user_id)
    channels_csv = ",".join(c.value for c in request.channels)

    if pref is None:
        pref = NotificationPreference(
            user_id=user_id,
            channels=channels_csv,
            frequency=request.frequency.value,
        )
        db.add(pref)
    else:
        pref.channels = channels_csv
        pref.frequency = request.frequency.value

    if request.quiet_hours is not None:
        pref.quiet_hours_start = request.quiet_hours.start
        pref.quiet_hours_end = request.quiet_hours.end
        pref.quiet_hours_timezone = request.quiet_hours.timezone
    else:
        pref.quiet_hours_start = None
        pref.quiet_hours_end = None
        pref.quiet_hours_timezone = "UTC"

    # Force updated_at refresh for SQLite (which ignores onupdate for same-txn)
    pref.updated_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(pref)
    return pref


def patch_user_preferences(
    db: Session,
    user_id: str,
    request: NotificationPreferenceUpdate,
) -> Optional[NotificationPreference]:
    """Partially update notification preferences for *user_id*.

    Returns the updated record, or ``None`` if no preferences exist yet.
    Only fields present (not ``None``) in the request are changed.
    """
    pref = get_user_preferences(db, user_id)
    if pref is None:
        return None

    if request.channels is not None:
        pref.channels = ",".join(c.value for c in request.channels)

    if request.frequency is not None:
        pref.frequency = request.frequency.value

    # quiet_hours requires special handling: we need to distinguish between
    # "not provided" (keep existing) and "explicitly null" (clear).
    # Pydantic will set it to None if the key is absent *or* explicitly null.
    # We use model_fields_set to differentiate.
    if "quiet_hours" in request.model_fields_set:
        if request.quiet_hours is not None:
            pref.quiet_hours_start = request.quiet_hours.start
            pref.quiet_hours_end = request.quiet_hours.end
            pref.quiet_hours_timezone = request.quiet_hours.timezone
        else:
            pref.quiet_hours_start = None
            pref.quiet_hours_end = None
            pref.quiet_hours_timezone = "UTC"

    pref.updated_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(pref)
    return pref


def delete_user_preferences(
    db: Session,
    user_id: str,
) -> bool:
    """Delete notification preferences for *user_id*.

    Returns ``True`` if a record was deleted, ``False`` if none existed.
    """
    pref = get_user_preferences(db, user_id)
    if pref is None:
        return False
    db.delete(pref)
    db.commit()
    return True


# ── Study subscription operations ────────────────────────────────────────


def get_user_subscriptions(
    db: Session,
    user_id: str,
) -> list[StudySubscription]:
    """Return all study subscriptions for *user_id*."""
    stmt = (
        select(StudySubscription)
        .where(StudySubscription.user_id == user_id)
        .order_by(StudySubscription.study_id.asc())
    )
    return list(db.execute(stmt).scalars().all())


def upsert_study_subscription(
    db: Session,
    user_id: str,
    request: StudySubscriptionCreate,
) -> StudySubscription:
    """Subscribe (or update) a user's subscription to a study.

    If a subscription already exists for the (user, study) pair, its
    ``is_active`` flag is updated.  Otherwise a new row is inserted.
    """
    stmt = select(StudySubscription).where(
        StudySubscription.user_id == user_id,
        StudySubscription.study_id == request.study_id,
    )
    sub = db.execute(stmt).scalars().first()

    if sub is None:
        sub = StudySubscription(
            user_id=user_id,
            study_id=request.study_id,
            is_active=request.is_active,
        )
        db.add(sub)
    else:
        sub.is_active = request.is_active
        sub.updated_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(sub)
    return sub


def delete_study_subscription(
    db: Session,
    user_id: str,
    study_id: str,
) -> bool:
    """Remove a study subscription.

    Returns ``True`` if a record was deleted, ``False`` if none existed.
    """
    stmt = select(StudySubscription).where(
        StudySubscription.user_id == user_id,
        StudySubscription.study_id == study_id,
    )
    sub = db.execute(stmt).scalars().first()
    if sub is None:
        return False
    db.delete(sub)
    db.commit()
    return True
