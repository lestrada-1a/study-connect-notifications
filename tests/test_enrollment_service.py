"""Tests for the enrollment threshold notification service layer."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from src.audit.enrollment_service import (
    create_or_update_study_config,
    get_study_config,
    list_study_configs,
    process_enrollment_update,
    reset_threshold_notification,
)
from src.audit.models import AuditLogEntry, NotificationEventType, StudyEnrollmentConfig
from src.audit.schemas import (
    EnrollmentUpdateRequest,
    StudyEnrollmentConfigCreate,
)


def _make_config_request(**overrides) -> StudyEnrollmentConfigCreate:
    """Build a valid StudyEnrollmentConfigCreate with overridable defaults."""
    defaults = {
        "study_id": "STUDY-100",
        "target_enrollment": 100,
        "threshold_pct": 80.0,
        "current_enrollment": 0,
    }
    defaults.update(overrides)
    return StudyEnrollmentConfigCreate(**defaults)


def _make_enrollment_update(**overrides) -> EnrollmentUpdateRequest:
    """Build a valid EnrollmentUpdateRequest with overridable defaults."""
    defaults = {
        "new_enrollment_count": 50,
        "user_id": "cra-user-1",
        "recipient": "cra@site.example.com",
    }
    defaults.update(overrides)
    return EnrollmentUpdateRequest(**defaults)


class TestCreateOrUpdateStudyConfig:
    def test_create_new_config(self, db_session):
        """Creating a new study config should persist it correctly."""
        req = _make_config_request()
        config = create_or_update_study_config(db_session, req)

        assert config.study_id == "STUDY-100"
        assert config.target_enrollment == 100
        assert config.threshold_pct == 80.0
        assert config.current_enrollment == 0
        assert config.notification_sent is False
        assert config.created_at is not None

    def test_create_with_custom_threshold(self, db_session):
        """Should allow configurable threshold per study."""
        req = _make_config_request(study_id="STUDY-CUSTOM", threshold_pct=70.0)
        config = create_or_update_study_config(db_session, req)

        assert config.threshold_pct == 70.0

    def test_create_with_default_threshold(self, db_session):
        """Default threshold should be 80%."""
        req = StudyEnrollmentConfigCreate(
            study_id="STUDY-DEFAULT",
            target_enrollment=200,
        )
        config = create_or_update_study_config(db_session, req)

        assert config.threshold_pct == 80.0

    def test_update_existing_config(self, db_session):
        """Updating an existing config should modify it in place."""
        req1 = _make_config_request()
        create_or_update_study_config(db_session, req1)

        req2 = _make_config_request(target_enrollment=200, threshold_pct=90.0)
        config = create_or_update_study_config(db_session, req2)

        assert config.target_enrollment == 200
        assert config.threshold_pct == 90.0
        # notification_sent should be reset since threshold changed
        assert config.notification_sent is False

    def test_update_resets_notification_on_threshold_change(self, db_session):
        """Changing the threshold should reset the notification_sent flag."""
        req = _make_config_request()
        config = create_or_update_study_config(db_session, req)
        # Simulate that notification was already sent
        config.notification_sent = True
        db_session.commit()

        # Update with different threshold
        req2 = _make_config_request(threshold_pct=90.0)
        config = create_or_update_study_config(db_session, req2)
        assert config.notification_sent is False

    def test_update_preserves_notification_if_threshold_same(self, db_session):
        """Keeping the same threshold and target should not reset notification_sent."""
        req = _make_config_request()
        config = create_or_update_study_config(db_session, req)
        config.notification_sent = True
        db_session.commit()

        # Update with same threshold and target but different current_enrollment
        req2 = _make_config_request(current_enrollment=50)
        config = create_or_update_study_config(db_session, req2)
        assert config.notification_sent is True


class TestGetStudyConfig:
    def test_existing(self, db_session):
        req = _make_config_request()
        create_or_update_study_config(db_session, req)

        config = get_study_config(db_session, "STUDY-100")
        assert config is not None
        assert config.study_id == "STUDY-100"

    def test_missing(self, db_session):
        config = get_study_config(db_session, "NONEXISTENT")
        assert config is None


class TestListStudyConfigs:
    def test_empty(self, db_session):
        configs = list_study_configs(db_session)
        assert configs == []

    def test_multiple(self, db_session):
        for sid in ["STUDY-A", "STUDY-B", "STUDY-C"]:
            create_or_update_study_config(
                db_session, _make_config_request(study_id=sid)
            )

        configs = list_study_configs(db_session)
        assert len(configs) == 3
        assert [c.study_id for c in configs] == ["STUDY-A", "STUDY-B", "STUDY-C"]


class TestProcessEnrollmentUpdate:
    def test_below_threshold_no_notification(self, db_session):
        """Enrollment below threshold should not fire a notification."""
        create_or_update_study_config(
            db_session, _make_config_request(target_enrollment=100, threshold_pct=80.0)
        )

        result = process_enrollment_update(
            db_session,
            "STUDY-100",
            _make_enrollment_update(new_enrollment_count=50),
        )

        assert result.threshold_crossed is False
        assert result.notification is None
        assert result.achieved_pct == 50.0

    def test_at_threshold_fires_notification(self, db_session):
        """Enrollment exactly at threshold should fire a notification."""
        create_or_update_study_config(
            db_session, _make_config_request(target_enrollment=100, threshold_pct=80.0)
        )

        result = process_enrollment_update(
            db_session,
            "STUDY-100",
            _make_enrollment_update(new_enrollment_count=80),
        )

        assert result.threshold_crossed is True
        assert result.notification is not None
        assert result.notification.study_id == "STUDY-100"
        assert result.notification.current_enrollment == 80
        assert result.notification.target_enrollment == 100
        assert result.notification.threshold_pct == 80.0
        assert result.notification.achieved_pct == 80.0
        assert "STUDY-100" in result.notification.message
        assert "80.0%" in result.notification.message

    def test_above_threshold_fires_notification(self, db_session):
        """Enrollment above threshold should fire a notification."""
        create_or_update_study_config(
            db_session, _make_config_request(target_enrollment=100, threshold_pct=80.0)
        )

        result = process_enrollment_update(
            db_session,
            "STUDY-100",
            _make_enrollment_update(new_enrollment_count=85),
        )

        assert result.threshold_crossed is True
        assert result.notification is not None
        assert result.notification.achieved_pct == 85.0

    def test_notification_creates_audit_entry(self, db_session):
        """Crossing threshold should create an audit log entry."""
        create_or_update_study_config(
            db_session, _make_config_request(target_enrollment=100, threshold_pct=80.0)
        )

        result = process_enrollment_update(
            db_session,
            "STUDY-100",
            _make_enrollment_update(new_enrollment_count=80),
        )

        # Verify audit log entry exists
        audit_entry = db_session.get(AuditLogEntry, result.notification.audit_entry_id)
        assert audit_entry is not None
        assert audit_entry.event_type == NotificationEventType.THRESHOLD_CROSSED
        assert audit_entry.notification_type == "enrollment_threshold"
        assert audit_entry.study_id == "STUDY-100"
        assert audit_entry.notification_id == result.notification.notification_id
        assert audit_entry.verify_integrity() is True

    def test_notification_includes_required_fields(self, db_session):
        """Notification should include study ID, enrollment count, target, and %."""
        create_or_update_study_config(
            db_session, _make_config_request(target_enrollment=200, threshold_pct=80.0)
        )

        result = process_enrollment_update(
            db_session,
            "STUDY-100",
            _make_enrollment_update(new_enrollment_count=160),
        )

        notif = result.notification
        assert notif is not None
        assert notif.study_id == "STUDY-100"
        assert notif.current_enrollment == 160
        assert notif.target_enrollment == 200
        assert notif.achieved_pct == 80.0
        # Message should contain all required info
        assert "STUDY-100" in notif.message
        assert "160" in notif.message
        assert "200" in notif.message

    def test_duplicate_notification_not_sent(self, db_session):
        """Once notified, further updates above threshold should not re-notify."""
        create_or_update_study_config(
            db_session, _make_config_request(target_enrollment=100, threshold_pct=80.0)
        )

        # First crossing
        result1 = process_enrollment_update(
            db_session,
            "STUDY-100",
            _make_enrollment_update(new_enrollment_count=80),
        )
        assert result1.threshold_crossed is True

        # Second update still above threshold
        result2 = process_enrollment_update(
            db_session,
            "STUDY-100",
            _make_enrollment_update(new_enrollment_count=90),
        )
        assert result2.threshold_crossed is False
        assert result2.notification is None

    def test_no_config_raises_error(self, db_session):
        """Updating enrollment for a non-existent study should raise ValueError."""
        with pytest.raises(ValueError, match="No enrollment configuration found"):
            process_enrollment_update(
                db_session,
                "NONEXISTENT",
                _make_enrollment_update(new_enrollment_count=80),
            )

    def test_custom_threshold(self, db_session):
        """Configurable threshold per study should work correctly."""
        create_or_update_study_config(
            db_session, _make_config_request(target_enrollment=100, threshold_pct=50.0)
        )

        # 49% - no notification
        result1 = process_enrollment_update(
            db_session,
            "STUDY-100",
            _make_enrollment_update(new_enrollment_count=49),
        )
        assert result1.threshold_crossed is False

        # 50% - notification fires
        result2 = process_enrollment_update(
            db_session,
            "STUDY-100",
            _make_enrollment_update(new_enrollment_count=50),
        )
        assert result2.threshold_crossed is True
        assert result2.notification is not None

    def test_response_includes_previous_enrollment(self, db_session):
        """Response should include the previous enrollment count."""
        create_or_update_study_config(
            db_session,
            _make_config_request(target_enrollment=100, current_enrollment=30),
        )

        result = process_enrollment_update(
            db_session,
            "STUDY-100",
            _make_enrollment_update(new_enrollment_count=50),
        )

        assert result.previous_enrollment == 30
        assert result.current_enrollment == 50

    def test_jump_over_threshold(self, db_session):
        """A single large enrollment jump that crosses the threshold should notify."""
        create_or_update_study_config(
            db_session,
            _make_config_request(
                target_enrollment=100, threshold_pct=80.0, current_enrollment=10
            ),
        )

        result = process_enrollment_update(
            db_session,
            "STUDY-100",
            _make_enrollment_update(new_enrollment_count=95),
        )

        assert result.threshold_crossed is True
        assert result.notification is not None
        assert result.notification.achieved_pct == 95.0


class TestResetThresholdNotification:
    def test_reset_after_notification(self, db_session):
        """Resetting should allow the notification to fire again."""
        create_or_update_study_config(
            db_session, _make_config_request(target_enrollment=100, threshold_pct=80.0)
        )

        # Trigger notification
        process_enrollment_update(
            db_session,
            "STUDY-100",
            _make_enrollment_update(new_enrollment_count=80),
        )

        # Reset
        config = reset_threshold_notification(db_session, "STUDY-100")
        assert config is not None
        assert config.notification_sent is False

    def test_reset_nonexistent_study(self, db_session):
        result = reset_threshold_notification(db_session, "NONEXISTENT")
        assert result is None

    def test_reset_allows_re_notification(self, db_session):
        """After reset, dropping below and crossing again should re-notify."""
        create_or_update_study_config(
            db_session, _make_config_request(target_enrollment=100, threshold_pct=80.0)
        )

        # First crossing
        result1 = process_enrollment_update(
            db_session,
            "STUDY-100",
            _make_enrollment_update(new_enrollment_count=85),
        )
        assert result1.threshold_crossed is True

        # Reset notification
        reset_threshold_notification(db_session, "STUDY-100")

        # Drop below threshold
        process_enrollment_update(
            db_session,
            "STUDY-100",
            _make_enrollment_update(new_enrollment_count=70),
        )

        # Cross again
        result2 = process_enrollment_update(
            db_session,
            "STUDY-100",
            _make_enrollment_update(new_enrollment_count=82),
        )
        assert result2.threshold_crossed is True
        assert result2.notification is not None
