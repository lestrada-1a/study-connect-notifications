"""Tests for the enrollment threshold notification service layer."""

from __future__ import annotations

from datetime import datetime, timezone

from src.audit.models import (
    AuditLogEntry,
    NotificationEventType,
    StudyEnrollment,
)
from src.audit.service import (
    get_study_enrollment,
    list_study_enrollments,
    register_study,
    update_enrollment_count,
    update_threshold_config,
)


# ── Registration tests ───────────────────────────────────────────────────


class TestRegisterStudy:
    def test_register_new_study(self, db_session):
        study = register_study(
            db_session,
            study_id="STUDY-001",
            target_enrollment=100,
            current_enrollment=0,
            threshold_pct=80.0,
        )
        assert study.study_id == "STUDY-001"
        assert study.target_enrollment == 100
        assert study.current_enrollment == 0
        assert study.threshold_pct == 80.0
        assert study.threshold_notified is False
        assert study.updated_at is not None

    def test_register_with_custom_threshold(self, db_session):
        study = register_study(
            db_session,
            study_id="STUDY-002",
            target_enrollment=200,
            threshold_pct=90.0,
        )
        assert study.threshold_pct == 90.0

    def test_register_with_initial_enrollment(self, db_session):
        study = register_study(
            db_session,
            study_id="STUDY-003",
            target_enrollment=50,
            current_enrollment=25,
        )
        assert study.current_enrollment == 25
        assert study.enrollment_pct() == 50.0

    def test_register_updates_existing_study(self, db_session):
        register_study(
            db_session,
            study_id="STUDY-004",
            target_enrollment=100,
            current_enrollment=10,
        )
        updated = register_study(
            db_session,
            study_id="STUDY-004",
            target_enrollment=200,
            current_enrollment=50,
            threshold_pct=75.0,
        )
        assert updated.target_enrollment == 200
        assert updated.current_enrollment == 50
        assert updated.threshold_pct == 75.0

    def test_default_threshold_is_80(self, db_session):
        study = register_study(
            db_session,
            study_id="STUDY-005",
            target_enrollment=100,
        )
        assert study.threshold_pct == 80.0


# ── Get / List tests ────────────────────────────────────────────────────


class TestGetStudyEnrollment:
    def test_get_existing(self, db_session):
        register_study(db_session, "STUDY-GET", target_enrollment=100)
        study = get_study_enrollment(db_session, "STUDY-GET")
        assert study is not None
        assert study.study_id == "STUDY-GET"

    def test_get_missing(self, db_session):
        study = get_study_enrollment(db_session, "STUDY-NOPE")
        assert study is None


class TestListStudyEnrollments:
    def test_list_empty(self, db_session):
        studies = list_study_enrollments(db_session)
        assert studies == []

    def test_list_multiple(self, db_session):
        register_study(db_session, "STUDY-A", target_enrollment=100)
        register_study(db_session, "STUDY-B", target_enrollment=200)
        register_study(db_session, "STUDY-C", target_enrollment=300)
        studies = list_study_enrollments(db_session)
        assert len(studies) == 3
        # Should be ordered by study_id
        assert [s.study_id for s in studies] == ["STUDY-A", "STUDY-B", "STUDY-C"]


# ── Enrollment update & threshold crossing tests ────────────────────────


class TestUpdateEnrollmentCount:
    def test_update_below_threshold(self, db_session):
        register_study(db_session, "STUDY-100", target_enrollment=100)
        result = update_enrollment_count(db_session, "STUDY-100", new_enrollment=50)

        assert result["study_id"] == "STUDY-100"
        assert result["current_enrollment"] == 50
        assert result["target_enrollment"] == 100
        assert result["enrollment_pct"] == 50.0
        assert result["notification_fired"] is False
        assert result["audit_entry_id"] is None

    def test_update_crosses_threshold_fires_notification(self, db_session):
        register_study(db_session, "STUDY-101", target_enrollment=100)
        result = update_enrollment_count(
            db_session,
            "STUDY-101",
            new_enrollment=80,
            user_id="cra-user",
        )

        assert result["notification_fired"] is True
        assert result["enrollment_pct"] == 80.0
        assert result["audit_entry_id"] is not None
        assert "THRESHOLD CROSSED" in result["detail"]
        assert "STUDY-101" in result["detail"]
        assert "80/100" in result["detail"]
        assert "80.0%" in result["detail"]

    def test_threshold_crossing_creates_audit_entry(self, db_session):
        register_study(db_session, "STUDY-102", target_enrollment=100)
        result = update_enrollment_count(
            db_session,
            "STUDY-102",
            new_enrollment=85,
            user_id="cra-42",
        )

        # Verify audit log entry was created
        audit_entry = db_session.get(AuditLogEntry, result["audit_entry_id"])
        assert audit_entry is not None
        assert audit_entry.event_type == NotificationEventType.THRESHOLD_CROSSED
        assert audit_entry.notification_type == "enrollment_threshold"
        assert audit_entry.study_id == "STUDY-102"
        assert audit_entry.user_id == "cra-42"
        assert audit_entry.notification_id == "threshold-STUDY-102"
        assert "THRESHOLD CROSSED" in audit_entry.detail
        assert "85/100" in audit_entry.detail

    def test_no_duplicate_notification(self, db_session):
        register_study(db_session, "STUDY-103", target_enrollment=100)

        # First crossing fires notification
        r1 = update_enrollment_count(db_session, "STUDY-103", new_enrollment=80)
        assert r1["notification_fired"] is True

        # Subsequent updates above threshold do NOT fire again
        r2 = update_enrollment_count(db_session, "STUDY-103", new_enrollment=90)
        assert r2["notification_fired"] is False
        assert r2["audit_entry_id"] is None

    def test_notification_resets_when_drops_below(self, db_session):
        register_study(db_session, "STUDY-104", target_enrollment=100)

        # Cross threshold
        r1 = update_enrollment_count(db_session, "STUDY-104", new_enrollment=85)
        assert r1["notification_fired"] is True

        # Drop below threshold - notification flag should reset
        r2 = update_enrollment_count(db_session, "STUDY-104", new_enrollment=70)
        assert r2["notification_fired"] is False

        # Cross threshold again - should fire again
        r3 = update_enrollment_count(db_session, "STUDY-104", new_enrollment=82)
        assert r3["notification_fired"] is True

    def test_exact_threshold_fires(self, db_session):
        register_study(db_session, "STUDY-105", target_enrollment=100, threshold_pct=80.0)
        result = update_enrollment_count(db_session, "STUDY-105", new_enrollment=80)
        assert result["notification_fired"] is True
        assert result["enrollment_pct"] == 80.0

    def test_above_100_percent(self, db_session):
        register_study(db_session, "STUDY-106", target_enrollment=100)
        result = update_enrollment_count(db_session, "STUDY-106", new_enrollment=120)
        assert result["notification_fired"] is True
        assert result["enrollment_pct"] == 120.0

    def test_update_nonexistent_study_returns_error(self, db_session):
        result = update_enrollment_count(db_session, "STUDY-NOPE", new_enrollment=50)
        assert "error" in result

    def test_notification_detail_includes_required_fields(self, db_session):
        """Verify notification includes study ID, enrollment count, target, and %."""
        register_study(db_session, "STUDY-107", target_enrollment=200)
        result = update_enrollment_count(db_session, "STUDY-107", new_enrollment=170)

        assert result["notification_fired"] is True
        detail = result["detail"]
        assert "STUDY-107" in detail
        assert "170/200" in detail
        assert "85.0%" in detail
        assert str(result["threshold_pct"]) in detail or "80.0" in detail

    def test_custom_threshold_respected(self, db_session):
        register_study(db_session, "STUDY-108", target_enrollment=100, threshold_pct=50.0)

        # 49% should not fire
        r1 = update_enrollment_count(db_session, "STUDY-108", new_enrollment=49)
        assert r1["notification_fired"] is False

        # 50% should fire
        r2 = update_enrollment_count(db_session, "STUDY-108", new_enrollment=50)
        assert r2["notification_fired"] is True


# ── Threshold config update tests ────────────────────────────────────────


class TestUpdateThresholdConfig:
    def test_update_threshold(self, db_session):
        register_study(db_session, "STUDY-THR-1", target_enrollment=100)
        study = update_threshold_config(db_session, "STUDY-THR-1", threshold_pct=90.0)
        assert study is not None
        assert study.threshold_pct == 90.0

    def test_update_threshold_resets_notification_flag(self, db_session):
        register_study(db_session, "STUDY-THR-2", target_enrollment=100)
        # Cross threshold
        update_enrollment_count(db_session, "STUDY-THR-2", new_enrollment=85)
        study = get_study_enrollment(db_session, "STUDY-THR-2")
        assert study.threshold_notified is True

        # Raise threshold above current enrollment - should reset flag
        updated = update_threshold_config(db_session, "STUDY-THR-2", threshold_pct=90.0)
        assert updated.threshold_notified is False

    def test_update_threshold_keeps_flag_if_still_crossed(self, db_session):
        register_study(db_session, "STUDY-THR-3", target_enrollment=100)
        # Cross threshold at 80%
        update_enrollment_count(db_session, "STUDY-THR-3", new_enrollment=85)
        study = get_study_enrollment(db_session, "STUDY-THR-3")
        assert study.threshold_notified is True

        # Lower threshold - still crossed, flag should stay
        updated = update_threshold_config(db_session, "STUDY-THR-3", threshold_pct=70.0)
        assert updated.threshold_notified is True

    def test_update_threshold_nonexistent_returns_none(self, db_session):
        result = update_threshold_config(db_session, "STUDY-NOPE", threshold_pct=90.0)
        assert result is None


# ── Model-level tests ────────────────────────────────────────────────────


class TestStudyEnrollmentModel:
    def test_enrollment_pct_calculation(self, db_session):
        study = StudyEnrollment(
            study_id="STUDY-PCT-1",
            target_enrollment=200,
            current_enrollment=150,
        )
        assert study.enrollment_pct() == 75.0

    def test_enrollment_pct_zero_target(self, db_session):
        study = StudyEnrollment(
            study_id="STUDY-PCT-2",
            target_enrollment=0,
            current_enrollment=10,
        )
        assert study.enrollment_pct() == 0.0

    def test_has_crossed_threshold(self, db_session):
        study = StudyEnrollment(
            study_id="STUDY-CROSS-1",
            target_enrollment=100,
            current_enrollment=80,
            threshold_pct=80.0,
        )
        assert study.has_crossed_threshold() is True

    def test_has_not_crossed_threshold(self, db_session):
        study = StudyEnrollment(
            study_id="STUDY-CROSS-2",
            target_enrollment=100,
            current_enrollment=79,
            threshold_pct=80.0,
        )
        assert study.has_crossed_threshold() is False

    def test_repr(self, db_session):
        study = StudyEnrollment(
            study_id="STUDY-REPR",
            target_enrollment=100,
            current_enrollment=50,
            threshold_pct=80.0,
            threshold_notified=False,
        )
        r = repr(study)
        assert "StudyEnrollment" in r
        assert "STUDY-REPR" in r
        assert "50/100" in r
