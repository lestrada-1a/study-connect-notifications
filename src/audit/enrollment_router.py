"""FastAPI router for the enrollment threshold notification engine.

Endpoints
---------
POST   /enrollment/studies                          – Register a study for enrollment tracking
GET    /enrollment/studies                          – List all tracked studies
GET    /enrollment/studies/{study_id}               – Get enrollment status for a study
PUT    /enrollment/studies/{study_id}/enrollment    – Update enrollment count (triggers threshold check)
PUT    /enrollment/studies/{study_id}/threshold      – Update threshold configuration
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from .config import get_settings
from .database import get_db
from .schemas import (
    EnrollmentUpdateRequest,
    StudyEnrollmentCreateRequest,
    StudyEnrollmentResponse,
    ThresholdConfigUpdateRequest,
    ThresholdNotificationResponse,
)
from .service import (
    get_study_enrollment,
    list_study_enrollments,
    register_study,
    update_enrollment_count,
    update_threshold_config,
)

enrollment_router = APIRouter(prefix="/enrollment", tags=["enrollment"])


# ── Dependency helpers ───────────────────────────────────────────────────


def db_session_dependency():
    """Yield a database session (FastAPI dependency)."""
    yield from get_db()


def _study_enrollment_to_response(study) -> StudyEnrollmentResponse:
    """Convert a StudyEnrollment ORM instance to a response schema."""
    return StudyEnrollmentResponse(
        study_id=study.study_id,
        target_enrollment=study.target_enrollment,
        current_enrollment=study.current_enrollment,
        threshold_pct=study.threshold_pct,
        threshold_notified=study.threshold_notified,
        updated_at=study.updated_at,
        enrollment_pct=round(study.enrollment_pct(), 2),
    )


# ── Endpoints ────────────────────────────────────────────────────────────


@enrollment_router.post(
    "/studies",
    response_model=StudyEnrollmentResponse,
    status_code=201,
    summary="Register a study for enrollment tracking",
)
def register_study_endpoint(
    body: StudyEnrollmentCreateRequest,
    db: Session = Depends(db_session_dependency),
):
    """Register a new study or update an existing study's enrollment configuration.

    The threshold percentage defaults to the system-wide setting (80%) but can
    be overridden per study.
    """
    settings = get_settings()
    threshold = body.threshold_pct if body.threshold_pct != 80.0 else settings.default_threshold_pct
    study = register_study(
        db,
        study_id=body.study_id,
        target_enrollment=body.target_enrollment,
        current_enrollment=body.current_enrollment,
        threshold_pct=body.threshold_pct,
    )
    return _study_enrollment_to_response(study)


@enrollment_router.get(
    "/studies",
    response_model=list[StudyEnrollmentResponse],
    summary="List all tracked studies",
)
def list_studies_endpoint(
    db: Session = Depends(db_session_dependency),
):
    """Return all studies currently being tracked for enrollment thresholds."""
    studies = list_study_enrollments(db)
    return [_study_enrollment_to_response(s) for s in studies]


@enrollment_router.get(
    "/studies/{study_id}",
    response_model=StudyEnrollmentResponse,
    summary="Get enrollment status for a study",
)
def get_study_endpoint(
    study_id: str,
    db: Session = Depends(db_session_dependency),
):
    """Return the current enrollment status and threshold configuration."""
    study = get_study_enrollment(db, study_id)
    if study is None:
        raise HTTPException(
            status_code=404,
            detail=f"Study {study_id!r} not found.",
        )
    return _study_enrollment_to_response(study)


@enrollment_router.put(
    "/studies/{study_id}/enrollment",
    response_model=ThresholdNotificationResponse,
    summary="Update enrollment count",
)
def update_enrollment_endpoint(
    study_id: str,
    body: EnrollmentUpdateRequest,
    user_id: Optional[str] = Query(
        default="system",
        description="User performing the update (for audit trail).",
    ),
    db: Session = Depends(db_session_dependency),
):
    """Update the current enrollment count for a study.

    If the enrollment crosses the configured threshold, a notification is
    automatically fired and an audit log entry is created. The notification
    includes the study ID, current enrollment count, target, and percentage
    achieved.
    """
    result = update_enrollment_count(
        db,
        study_id=study_id,
        new_enrollment=body.current_enrollment,
        user_id=user_id,
    )
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return ThresholdNotificationResponse(**result)


@enrollment_router.put(
    "/studies/{study_id}/threshold",
    response_model=StudyEnrollmentResponse,
    summary="Update threshold configuration",
)
def update_threshold_endpoint(
    study_id: str,
    body: ThresholdConfigUpdateRequest,
    db: Session = Depends(db_session_dependency),
):
    """Update the notification threshold percentage for a study.

    If the new threshold is above the current enrollment percentage, the
    notification flag is reset so it can fire again when re-crossed.
    """
    study = update_threshold_config(db, study_id, body.threshold_pct)
    if study is None:
        raise HTTPException(
            status_code=404,
            detail=f"Study {study_id!r} not found.",
        )
    return _study_enrollment_to_response(study)
