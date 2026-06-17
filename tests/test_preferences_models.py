"""Tests for notification preference ORM models."""

from __future__ import annotations

from datetime import datetime, timezone

from src.audit.models import (
    DigestFrequency,
    NotificationChannel,
    NotificationPreference,
    StudySubscription,
)


class TestNotificationPreference:
    """Unit tests for the NotificationPreference ORM model."""

    def test_create_with_defaults(self, db_session):
        """Creating a preference with defaults should persist correctly."""
        pref = NotificationPreference(
            user_id="investigator-1",
        )
        db_session.add(pref)
        db_session.commit()
        db_session.refresh(pref)

        assert pref.id is not None
        assert len(pref.id) == 36
        assert pref.user_id == "investigator-1"
        assert pref.channels == NotificationChannel.EMAIL.value
        assert pref.frequency == DigestFrequency.REALTIME.value
        assert pref.quiet_hours_start is None
        assert pref.quiet_hours_end is None
        assert pref.quiet_hours_timezone == "UTC"
        assert pref.created_at is not None
        assert pref.updated_at is not None

    def test_create_with_all_fields(self, db_session):
        """Creating a preference with all fields should persist correctly."""
        pref = NotificationPreference(
            user_id="investigator-2",
            channels="email,ms_teams,in_app",
            frequency=DigestFrequency.DAILY.value,
            quiet_hours_start="22:00",
            quiet_hours_end="07:00",
            quiet_hours_timezone="America/New_York",
        )
        db_session.add(pref)
        db_session.commit()
        db_session.refresh(pref)

        assert pref.channels == "email,ms_teams,in_app"
        assert pref.frequency == "daily"
        assert pref.quiet_hours_start == "22:00"
        assert pref.quiet_hours_end == "07:00"
        assert pref.quiet_hours_timezone == "America/New_York"

    def test_get_channels_parses_csv(self, db_session):
        """get_channels() should return a list of NotificationChannel enums."""
        pref = NotificationPreference(
            user_id="investigator-3",
            channels="email,ms_teams",
        )
        db_session.add(pref)
        db_session.commit()
        db_session.refresh(pref)

        channels = pref.get_channels()
        assert channels == [NotificationChannel.EMAIL, NotificationChannel.MS_TEAMS]

    def test_set_channels_writes_csv(self, db_session):
        """set_channels() should serialize a list to CSV."""
        pref = NotificationPreference(user_id="investigator-4")
        pref.set_channels([NotificationChannel.IN_APP, NotificationChannel.MS_TEAMS])
        db_session.add(pref)
        db_session.commit()
        db_session.refresh(pref)

        assert pref.channels == "in_app,ms_teams"

    def test_unique_user_id_constraint(self, db_session):
        """Two preferences for the same user_id should violate uniqueness."""
        import sqlalchemy

        pref1 = NotificationPreference(user_id="investigator-dup")
        db_session.add(pref1)
        db_session.commit()

        pref2 = NotificationPreference(user_id="investigator-dup")
        db_session.add(pref2)
        with __import__("pytest").raises(sqlalchemy.exc.IntegrityError):
            db_session.commit()

    def test_repr(self, db_session):
        """__repr__ should return a readable string."""
        pref = NotificationPreference(
            user_id="investigator-repr",
            channels="email,in_app",
            frequency="hourly",
        )
        db_session.add(pref)
        db_session.commit()

        r = repr(pref)
        assert "NotificationPreference" in r
        assert "investigator-repr" in r


class TestStudySubscription:
    """Unit tests for the StudySubscription ORM model."""

    def test_create_subscription(self, db_session):
        """Creating a subscription should persist correctly."""
        sub = StudySubscription(
            user_id="investigator-1",
            study_id="STUDY-100",
        )
        db_session.add(sub)
        db_session.commit()
        db_session.refresh(sub)

        assert sub.id is not None
        assert len(sub.id) == 36
        assert sub.user_id == "investigator-1"
        assert sub.study_id == "STUDY-100"
        assert sub.is_active is True
        assert sub.created_at is not None
        assert sub.updated_at is not None

    def test_inactive_subscription(self, db_session):
        """Subscriptions can be created in an inactive state."""
        sub = StudySubscription(
            user_id="investigator-1",
            study_id="STUDY-200",
            is_active=False,
        )
        db_session.add(sub)
        db_session.commit()
        db_session.refresh(sub)

        assert sub.is_active is False

    def test_unique_user_study_constraint(self, db_session):
        """Two subscriptions for the same (user, study) should violate uniqueness."""
        import sqlalchemy

        sub1 = StudySubscription(user_id="inv-dup", study_id="STUDY-DUP")
        db_session.add(sub1)
        db_session.commit()

        sub2 = StudySubscription(user_id="inv-dup", study_id="STUDY-DUP")
        db_session.add(sub2)
        with __import__("pytest").raises(sqlalchemy.exc.IntegrityError):
            db_session.commit()

    def test_same_user_different_studies(self, db_session):
        """A user should be able to subscribe to multiple studies."""
        for study in ["STUDY-A", "STUDY-B", "STUDY-C"]:
            sub = StudySubscription(user_id="multi-study-user", study_id=study)
            db_session.add(sub)
        db_session.commit()

        count = (
            db_session.query(StudySubscription)
            .filter_by(user_id="multi-study-user")
            .count()
        )
        assert count == 3

    def test_repr(self, db_session):
        """__repr__ should return a readable string."""
        sub = StudySubscription(
            user_id="inv-repr",
            study_id="STUDY-REPR",
            is_active=True,
        )
        db_session.add(sub)
        db_session.commit()

        r = repr(sub)
        assert "StudySubscription" in r
        assert "inv-repr" in r
        assert "STUDY-REPR" in r
