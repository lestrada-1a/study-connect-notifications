"""Service layer for enrollment threshold notifications.

Implements the core logic for:
- Configuring per-study enrollment thresholds
- Recording enrollment updates
- Detecting threshold crossings and firing notifications
- Creating audit log entries for each notification event
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import AuditLogEntry, NotificationEventType, StudyEnrollmentConfig
from .schemas import (
    AuditLogCreateRequest,
    EnrollmentUpdateRequest,
    EnrollmentUpdateResponse,
    StudyEnrollmentConfigCreate,
    ThresholdNotification,
)
from .service import create_audit_entry


def create_or_update_study_config(
    db: Session,
    request: StudyEnrollmentConfigCreate,
) -> StudyEnrollmentConfig:
    """Create or update a study enrollment configuration.

    If the study already exists, the target, threshold, and current enrollment
    are updated and the notification_sent flag is reset if the threshold changed.
    """
    existing = db.get(StudyEnrollmentConfig, request.study_id)

    if existing is not None:
        threshold_changed = existing.threshold_pct != request.threshold_pct
        target_changed = existing.target_enrollment != request.target_enrollment
        existing.target_enrollment = request.target_enrollment
        existing.threshold_pct = request.threshold_pct
        existing.current_enrollment = request.current_enrollment
        # Reset notification flag if threshold or target changed so it can fire again
        if threshold_changed or target_changed:
            existing.notification_sent = False
        existing.updated_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(existing)
        return existing

    config = StudyEnrollmentConfig(
        study_id=request.study_id,
        target_enrollment=request.target_enrollment,
        current_enrollment=request.current_enrollment,
        threshold_pct=request.threshold_pct,
        notification_sent=False,
    )
    db.add(config)
    db.commit()
    db.refresh(config)
    return config


def get_study_config(
    db: Session,
    study_id: str,
) -> Optional[StudyEnrollmentConfig]:
    """Return the enrollment configuration for a study, or None."""
    return db.get(StudyEnrollmentConfig, study_id)


def list_study_configs(
    db: Session,
) -> list[StudyEnrollmentConfig]:
    """Return all study enrollment configurations."""
    stmt = select(StudyEnrollmentConfig).order_by(StudyEnrollmentConfig.study_id)
    return list(db.execute(stmt).scalars().all())


def _compute_achieved_pct(current: int, target: int) -> float:
    """Compute the enrollment percentage, guarding against division by zero."""
    if target <= 0:
        return 0.0
    return round((current / target) * 100, 2)


def _build_notification_message(
    study_id: str,
    current: int,
    target: int,
    achieved_pct: float,
    threshold_pct: float,
) -> str:
    """Build a human-readable notification message."""
    return (
        f"Study {study_id} has crossed the {threshold_pct}% enrollment threshold. "
        f"Current enrollment: {current}/{target} ({achieved_pct}% achieved)."
    )


def process_enrollment_update(
    db: Session,
    study_id: str,
    request: EnrollmentUpdateRequest,
) -> EnrollmentUpdateResponse:
    """Process an enrollment count update and fire a threshold notification if needed.

    This is the core engine method. It:
    1. Looks up the study configuration
    2. Updates the current enrollment count
    3. Checks if the threshold has been crossed
    4. If crossed (and not already notified), creates a notification + audit log entry
    5. Returns the result including any notification details

    Raises
    ------
    ValueError
        If no enrollment configuration exists for the given study_id.
    """
    config = db.get(StudyEnrollmentConfig, study_id)
    if config is None:
        raise ValueError(
            f"No enrollment configuration found for study {study_id!r}. "
            f"Create one first via POST /enrollment/studies."
        )

    previous_enrollment = config.current_enrollment
    config.current_enrollment = request.new_enrollment_count
    config.updated_at = datetime.now(timezone.utc)

    achieved_pct = _compute_achieved_pct(
        request.new_enrollment_count, config.target_enrollment
    )

    # Determine if threshold is crossed for the first time
    previous_pct = _compute_achieved_pct(previous_enrollment, config.target_enrollment)
    threshold_crossed = (
        achieved_pct >= config.threshold_pct
        and previous_pct < config.threshold_pct
        and not config.notification_sent
    )

    notification: Optional[ThresholdNotification] = None

    if threshold_crossed:
        notification = _fire_threshold_notification(
            db=db,
            config=config,
            achieved_pct=achieved_pct,
            user_id=request.user_id,
            recipient=request.recipient,
        )

    db.commit()
    db.refresh(config)

    return EnrollmentUpdateResponse(
        study_id=study_id,
        previous_enrollment=previous_enrollment,
        current_enrollment=config.current_enrollment,
        target_enrollment=config.target_enrollment,
        achieved_pct=achieved_pct,
        threshold_pct=config.threshold_pct,
        threshold_crossed=threshold_crossed,
        notification=notification,
    )


def _fire_threshold_notification(
    db: Session,
    config: StudyEnrollmentConfig,
    achieved_pct: float,
    user_id: str,
    recipient: Optional[str],
) -> ThresholdNotification:
    """Create a notification and its corresponding audit log entry.

    Marks the config as notified to prevent duplicate alerts.
    """
    notification_id = str(uuid.uuid4())

    message = _build_notification_message(
        study_id=config.study_id,
        current=config.current_enrollment,
        target=config.target_enrollment,
        achieved_pct=achieved_pct,
        threshold_pct=config.threshold_pct,
    )

    # Create an audit log entry for this notification event
    audit_request = AuditLogCreateRequest(
        notification_id=notification_id,
        event_type=NotificationEventType.THRESHOLD_CROSSED,
        user_id=user_id,
        detail=message,
        notification_type="enrollment_threshold",
        recipient=recipient,
        study_id=config.study_id,
    )
    audit_entry = create_audit_entry(db, audit_request)

    # Mark as notified to prevent duplicates
    config.notification_sent = True

    return ThresholdNotification(
        study_id=config.study_id,
        current_enrollment=config.current_enrollment,
        target_enrollment=config.target_enrollment,
        threshold_pct=config.threshold_pct,
        achieved_pct=achieved_pct,
        notification_id=notification_id,
        audit_entry_id=audit_entry.id,
        message=message,
    )


def reset_threshold_notification(
    db: Session,
    study_id: str,
) -> Optional[StudyEnrollmentConfig]:
    """Reset the notification_sent flag for a study so it can fire again.

    Useful when the threshold or target is adjusted and the CRA wants
    to re-enable notifications.
    """
    config = db.get(StudyEnrollmentConfig, study_id)
    if config is None:
        return None
    config.notification_sent = False
    config.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(config)
    return config
