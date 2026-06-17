"""Tests for notification preference service layer."""

from __future__ import annotations

from datetime import datetime, timezone

from src.audit.models import (
    DigestFrequency,
    NotificationChannel,
    NotificationPreference,
)
from src.audit.schemas import (
    NotificationPreferenceCreate,
    NotificationPreferenceUpdate,
    QuietHoursConfig,
    StudySubscriptionCreate,
)
from src.audit.service import (
    delete_study_subscription,
    delete_user_preferences,
    get_user_preferences,
    get_user_subscriptions,
    patch_user_preferences,
    upsert_study_subscription,
    upsert_user_preferences,
)


class TestGetUserPreferences:
    def test_returns_none_when_no_preferences(self, db_session):
        result = get_user_preferences(db_session, "nonexistent-user")
        assert result is None

    def test_returns_existing_preferences(self, db_session):
        pref = NotificationPreference(user_id="existing-user", channels="email")
        db_session.add(pref)
        db_session.commit()

        result = get_user_preferences(db_session, "existing-user")
        assert result is not None
        assert result.user_id == "existing-user"


class TestUpsertUserPreferences:
    def test_create_new_preferences(self, db_session):
        request = NotificationPreferenceCreate(
            channels=[NotificationChannel.EMAIL, NotificationChannel.MS_TEAMS],
            frequency=DigestFrequency.HOURLY,
        )
        pref = upsert_user_preferences(db_session, "new-user", request)

        assert pref.user_id == "new-user"
        assert pref.channels == "email,ms_teams"
        assert pref.frequency == "hourly"
        assert pref.quiet_hours_start is None

    def test_create_with_quiet_hours(self, db_session):
        request = NotificationPreferenceCreate(
            channels=[NotificationChannel.IN_APP],
            frequency=DigestFrequency.DAILY,
            quiet_hours=QuietHoursConfig(
                start="22:00",
                end="07:00",
                timezone="Europe/London",
            ),
        )
        pref = upsert_user_preferences(db_session, "quiet-user", request)

        assert pref.quiet_hours_start == "22:00"
        assert pref.quiet_hours_end == "07:00"
        assert pref.quiet_hours_timezone == "Europe/London"

    def test_update_existing_preferences(self, db_session):
        # Create initial preferences
        request1 = NotificationPreferenceCreate(
            channels=[NotificationChannel.EMAIL],
            frequency=DigestFrequency.REALTIME,
        )
        pref1 = upsert_user_preferences(db_session, "update-user", request1)
        original_id = pref1.id

        # Update with new preferences
        request2 = NotificationPreferenceCreate(
            channels=[NotificationChannel.MS_TEAMS, NotificationChannel.IN_APP],
            frequency=DigestFrequency.DAILY,
            quiet_hours=QuietHoursConfig(start="23:00", end="08:00"),
        )
        pref2 = upsert_user_preferences(db_session, "update-user", request2)

        assert pref2.id == original_id  # Same record, updated in place
        assert pref2.channels == "ms_teams,in_app"
        assert pref2.frequency == "daily"
        assert pref2.quiet_hours_start == "23:00"

    def test_upsert_clears_quiet_hours_when_none(self, db_session):
        # Create with quiet hours
        request1 = NotificationPreferenceCreate(
            channels=[NotificationChannel.EMAIL],
            quiet_hours=QuietHoursConfig(start="22:00", end="06:00"),
        )
        upsert_user_preferences(db_session, "clear-qh-user", request1)

        # Update without quiet hours
        request2 = NotificationPreferenceCreate(
            channels=[NotificationChannel.EMAIL],
        )
        pref = upsert_user_preferences(db_session, "clear-qh-user", request2)

        assert pref.quiet_hours_start is None
        assert pref.quiet_hours_end is None

    def test_updated_at_is_refreshed(self, db_session):
        request = NotificationPreferenceCreate(
            channels=[NotificationChannel.EMAIL],
        )
        pref = upsert_user_preferences(db_session, "ts-user", request)
        first_updated = pref.updated_at

        # Upsert again
        import time
        time.sleep(0.01)
        pref2 = upsert_user_preferences(db_session, "ts-user", request)
        assert pref2.updated_at >= first_updated


class TestPatchUserPreferences:
    def test_returns_none_when_no_preferences(self, db_session):
        request = NotificationPreferenceUpdate(
            channels=[NotificationChannel.MS_TEAMS],
        )
        result = patch_user_preferences(db_session, "nonexistent", request)
        assert result is None

    def test_patch_channels_only(self, db_session):
        # Create initial
        create_req = NotificationPreferenceCreate(
            channels=[NotificationChannel.EMAIL],
            frequency=DigestFrequency.REALTIME,
        )
        upsert_user_preferences(db_session, "patch-user", create_req)

        # Patch channels only
        patch_req = NotificationPreferenceUpdate(
            channels=[NotificationChannel.MS_TEAMS, NotificationChannel.IN_APP],
        )
        pref = patch_user_preferences(db_session, "patch-user", patch_req)

        assert pref.channels == "ms_teams,in_app"
        assert pref.frequency == "realtime"  # Unchanged

    def test_patch_frequency_only(self, db_session):
        create_req = NotificationPreferenceCreate(
            channels=[NotificationChannel.EMAIL, NotificationChannel.IN_APP],
            frequency=DigestFrequency.REALTIME,
        )
        upsert_user_preferences(db_session, "patch-freq-user", create_req)

        patch_req = NotificationPreferenceUpdate(frequency=DigestFrequency.DAILY)
        pref = patch_user_preferences(db_session, "patch-freq-user", patch_req)

        assert pref.frequency == "daily"
        assert pref.channels == "email,in_app"  # Unchanged

    def test_patch_add_quiet_hours(self, db_session):
        create_req = NotificationPreferenceCreate(
            channels=[NotificationChannel.EMAIL],
        )
        upsert_user_preferences(db_session, "patch-qh-user", create_req)

        patch_req = NotificationPreferenceUpdate(
            quiet_hours=QuietHoursConfig(start="21:00", end="06:30"),
        )
        pref = patch_user_preferences(db_session, "patch-qh-user", patch_req)

        assert pref.quiet_hours_start == "21:00"
        assert pref.quiet_hours_end == "06:30"


class TestDeleteUserPreferences:
    def test_delete_existing(self, db_session):
        create_req = NotificationPreferenceCreate(
            channels=[NotificationChannel.EMAIL],
        )
        upsert_user_preferences(db_session, "del-user", create_req)

        result = delete_user_preferences(db_session, "del-user")
        assert result is True

        # Verify it's gone
        assert get_user_preferences(db_session, "del-user") is None

    def test_delete_nonexistent(self, db_session):
        result = delete_user_preferences(db_session, "no-such-user")
        assert result is False


class TestStudySubscriptions:
    def test_get_empty_subscriptions(self, db_session):
        subs = get_user_subscriptions(db_session, "no-subs-user")
        assert subs == []

    def test_create_subscription(self, db_session):
        request = StudySubscriptionCreate(study_id="STUDY-100")
        sub = upsert_study_subscription(db_session, "sub-user", request)

        assert sub.user_id == "sub-user"
        assert sub.study_id == "STUDY-100"
        assert sub.is_active is True

    def test_create_inactive_subscription(self, db_session):
        request = StudySubscriptionCreate(study_id="STUDY-200", is_active=False)
        sub = upsert_study_subscription(db_session, "sub-user-2", request)
        assert sub.is_active is False

    def test_update_existing_subscription(self, db_session):
        # Create active
        req1 = StudySubscriptionCreate(study_id="STUDY-300", is_active=True)
        sub1 = upsert_study_subscription(db_session, "toggle-user", req1)
        original_id = sub1.id

        # Update to inactive
        req2 = StudySubscriptionCreate(study_id="STUDY-300", is_active=False)
        sub2 = upsert_study_subscription(db_session, "toggle-user", req2)

        assert sub2.id == original_id
        assert sub2.is_active is False

    def test_multiple_subscriptions(self, db_session):
        for study in ["S1", "S2", "S3"]:
            req = StudySubscriptionCreate(study_id=study)
            upsert_study_subscription(db_session, "multi-user", req)

        subs = get_user_subscriptions(db_session, "multi-user")
        assert len(subs) == 3
        # Ordered alphabetically by study_id
        assert [s.study_id for s in subs] == ["S1", "S2", "S3"]

    def test_delete_subscription(self, db_session):
        req = StudySubscriptionCreate(study_id="STUDY-DEL")
        upsert_study_subscription(db_session, "del-sub-user", req)

        result = delete_study_subscription(db_session, "del-sub-user", "STUDY-DEL")
        assert result is True

        subs = get_user_subscriptions(db_session, "del-sub-user")
        assert subs == []

    def test_delete_nonexistent_subscription(self, db_session):
        result = delete_study_subscription(db_session, "nobody", "STUDY-NOPE")
        assert result is False
