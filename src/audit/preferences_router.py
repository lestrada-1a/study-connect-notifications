"""FastAPI router for notification preference management.

Endpoints
---------
GET    /preferences/{user_id}                    – Get user preferences
PUT    /preferences/{user_id}                    – Create or replace preferences
PATCH  /preferences/{user_id}                    – Partially update preferences
DELETE /preferences/{user_id}                    – Delete preferences
GET    /preferences/{user_id}/subscriptions      – List study subscriptions
PUT    /preferences/{user_id}/subscriptions      – Subscribe to a study
DELETE /preferences/{user_id}/subscriptions/{study_id} – Unsubscribe from a study
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .database import get_db
from .schemas import (
    NotificationPreferenceCreate,
    NotificationPreferenceResponse,
    NotificationPreferenceUpdate,
    QuietHoursConfig,
    StudySubscriptionCreate,
    StudySubscriptionListResponse,
    StudySubscriptionResponse,
)
from .service import (
    delete_study_subscription,
    delete_user_preferences,
    get_user_preferences,
    get_user_subscriptions,
    patch_user_preferences,
    upsert_study_subscription,
    upsert_user_preferences,
)

router = APIRouter(prefix="/preferences", tags=["preferences"])


# ── Dependency helpers ───────────────────────────────────────────────────


def db_session_dependency():
    """Yield a database session (FastAPI dependency)."""
    yield from get_db()


# ── Serialisation helpers ────────────────────────────────────────────────


def _preference_to_response(pref) -> NotificationPreferenceResponse:
    """Convert a NotificationPreference ORM instance to a response schema."""
    channels = pref.get_channels()
    quiet_hours = None
    if pref.quiet_hours_start is not None and pref.quiet_hours_end is not None:
        quiet_hours = QuietHoursConfig(
            start=pref.quiet_hours_start,
            end=pref.quiet_hours_end,
            timezone=pref.quiet_hours_timezone or "UTC",
        )
    return NotificationPreferenceResponse(
        id=pref.id,
        user_id=pref.user_id,
        channels=channels,
        frequency=pref.frequency,
        quiet_hours=quiet_hours,
        created_at=pref.created_at,
        updated_at=pref.updated_at,
    )


# ── Preference endpoints ────────────────────────────────────────────────


@router.get(
    "/{user_id}",
    response_model=NotificationPreferenceResponse,
    summary="Get notification preferences for a user",
)
def get_preferences(
    user_id: str,
    db: Session = Depends(db_session_dependency),
):
    """Retrieve the current notification preferences for the given user."""
    pref = get_user_preferences(db, user_id)
    if pref is None:
        raise HTTPException(
            status_code=404,
            detail=f"No notification preferences found for user {user_id!r}.",
        )
    return _preference_to_response(pref)


@router.put(
    "/{user_id}",
    response_model=NotificationPreferenceResponse,
    status_code=200,
    summary="Create or replace notification preferences",
)
def put_preferences(
    user_id: str,
    body: NotificationPreferenceCreate,
    db: Session = Depends(db_session_dependency),
):
    """Create or fully replace notification preferences for a user.

    This is an idempotent upsert – calling it multiple times with the same
    payload produces the same result.  The ``updated_at`` timestamp is always
    refreshed so downstream systems can detect the change promptly.
    """
    pref = upsert_user_preferences(db, user_id, body)
    return _preference_to_response(pref)


@router.patch(
    "/{user_id}",
    response_model=NotificationPreferenceResponse,
    summary="Partially update notification preferences",
)
def patch_preferences(
    user_id: str,
    body: NotificationPreferenceUpdate,
    db: Session = Depends(db_session_dependency),
):
    """Update only the provided fields of a user's notification preferences.

    Returns 404 if no preferences have been created for the user yet.
    """
    pref = patch_user_preferences(db, user_id, body)
    if pref is None:
        raise HTTPException(
            status_code=404,
            detail=f"No notification preferences found for user {user_id!r}. "
            f"Use PUT to create preferences first.",
        )
    return _preference_to_response(pref)


@router.delete(
    "/{user_id}",
    status_code=204,
    summary="Delete notification preferences",
)
def delete_preferences(
    user_id: str,
    db: Session = Depends(db_session_dependency),
):
    """Remove all notification preferences for a user (resets to defaults)."""
    deleted = delete_user_preferences(db, user_id)
    if not deleted:
        raise HTTPException(
            status_code=404,
            detail=f"No notification preferences found for user {user_id!r}.",
        )
    return None


# ── Study subscription endpoints ─────────────────────────────────────────


@router.get(
    "/{user_id}/subscriptions",
    response_model=StudySubscriptionListResponse,
    summary="List study subscriptions",
)
def list_subscriptions(
    user_id: str,
    db: Session = Depends(db_session_dependency),
):
    """Return all study subscriptions for the given user."""
    subs = get_user_subscriptions(db, user_id)
    return StudySubscriptionListResponse(
        user_id=user_id,
        subscriptions=subs,
    )


@router.put(
    "/{user_id}/subscriptions",
    response_model=StudySubscriptionResponse,
    status_code=200,
    summary="Subscribe to a study",
)
def subscribe_to_study(
    user_id: str,
    body: StudySubscriptionCreate,
    db: Session = Depends(db_session_dependency),
):
    """Subscribe (or update subscription) to a clinical study's notifications.

    Idempotent – if the subscription already exists, its ``is_active`` flag
    is updated to match the request.
    """
    sub = upsert_study_subscription(db, user_id, body)
    return sub


@router.delete(
    "/{user_id}/subscriptions/{study_id}",
    status_code=204,
    summary="Unsubscribe from a study",
)
def unsubscribe_from_study(
    user_id: str,
    study_id: str,
    db: Session = Depends(db_session_dependency),
):
    """Remove a study subscription entirely."""
    deleted = delete_study_subscription(db, user_id, study_id)
    if not deleted:
        raise HTTPException(
            status_code=404,
            detail=f"No subscription found for user {user_id!r} "
            f"and study {study_id!r}.",
        )
    return None
