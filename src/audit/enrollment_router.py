"""FastAPI router for enrollment threshold notification endpoints.

Endpoints
---------
POST   /enrollment/studies                      – Create/update study enrollment config
GET    /enrollment/studies                      – List all study configs
GET    /enrollment/studies/{study_id}           – Get a single study config
POST   /enrollment/studies/{study_id}/enroll    – Record enrollment update (fires notification if threshold crossed)
POST   /enrollment/studies/{study_id}/reset     – Reset notification flag
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .database import get_db
from .enrollment_service import (
    create_or_update_study_config,
    get_study_config,
    list_study_configs,
    process_enrollment_update,
    reset_threshold_notification,
)
from .schemas import (
    EnrollmentUpdateRequest,
    EnrollmentUpdateResponse,
    StudyEnrollmentConfigCreate,
    StudyEnrollmentConfigResponse,
)

enrollment_router = APIRouter(prefix="/enrollment", tags=["enrollment"])


# ── Dependency helpers ───────────────────────────────────────────────────


def db_session_dependency():
    """Yield a database session (FastAPI dependency)."""
    yield from get_db()


# ── Study Configuration Endpoints ────────────────────────────────────────


@enrollment_router.post(
    "/studies",
    response_model=StudyEnrollmentConfigResponse,
    status_code=201,
    summary="Create or update study enrollment configuration",
)
def create_or_update_config(
    body: StudyEnrollmentConfigCreate,
    db: Session = Depends(db_session_dependency),
):
    """Create or update enrollment threshold configuration for a study.

    If a configuration already exists for the given study_id, it will be
    updated. The default threshold is 80%.
    """
    config = create_or_update_study_config(db, body)
    return config


@enrollment_router.get(
    "/studies",
    response_model=list[StudyEnrollmentConfigResponse],
    summary="List all study enrollment configurations",
)
def list_configs(
    db: Session = Depends(db_session_dependency),
):
    """Return all study enrollment configurations."""
    return list_study_configs(db)


@enrollment_router.get(
    "/studies/{study_id}",
    response_model=StudyEnrollmentConfigResponse,
    summary="Get study enrollment configuration",
)
def get_config(
    study_id: str,
    db: Session = Depends(db_session_dependency),
):
    """Retrieve enrollment configuration for a specific study."""
    config = get_study_config(db, study_id)
    if config is None:
        raise HTTPException(
            status_code=404,
            detail=f"No enrollment configuration found for study {study_id!r}.",
        )
    return config


# ── Enrollment Update Endpoint ───────────────────────────────────────────


@enrollment_router.post(
    "/studies/{study_id}/enroll",
    response_model=EnrollmentUpdateResponse,
    summary="Record enrollment update and check threshold",
)
def update_enrollment(
    study_id: str,
    body: EnrollmentUpdateRequest,
    db: Session = Depends(db_session_dependency),
):
    """Record an enrollment count update for a study.

    If the update causes the enrollment to cross the configured threshold
    percentage, a notification is fired and an audit log entry is created
    automatically.

    The response indicates whether the threshold was crossed and includes
    notification details if applicable.
    """
    try:
        result = process_enrollment_update(db, study_id, body)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return result


# ── Reset Notification Endpoint ──────────────────────────────────────────


@enrollment_router.post(
    "/studies/{study_id}/reset",
    response_model=StudyEnrollmentConfigResponse,
    summary="Reset threshold notification flag",
)
def reset_notification(
    study_id: str,
    db: Session = Depends(db_session_dependency),
):
    """Reset the notification flag for a study so the threshold notification can fire again.

    Useful after adjusting threshold or target enrollment values.
    """
    config = reset_threshold_notification(db, study_id)
    if config is None:
        raise HTTPException(
            status_code=404,
            detail=f"No enrollment configuration found for study {study_id!r}.",
        )
    return config
