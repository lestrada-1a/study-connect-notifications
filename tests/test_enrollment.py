"""Tests for the enrollment threshold notification engine.

Covers:
- EnrollmentThresholdConfig model
- Service layer: create/update config, check_and_notify_threshold, reset
- API endpoints for threshold management and enrollment updates
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from src.audit.models import (
    AuditLogEntry,
    EnrollmentThresholdConfig,
    NotificationEventType,
)
from src.audit.schemas import (
    EnrollmentThresholdCreateRequest,
    EnrollmentUpdateRequest,
)
from src.audit.service import (
    check_and_notify_threshold,
    create_or_update_threshold_config,
    get_threshold_config,
    list_threshold_configs,
    reset_threshold_notification,
)


# ── Helpers ──────────────────────────────────────────────────────────────


def _make_threshold_request(**overrides) -> EnrollmentThresholdCreateRequest:
    defaults = {
        "study_id": "STUDY-100",
        "target_enrollment": 100,
        "current_enrollment": 0,
        "threshold_pct": 80.0,
    }
    defaults.update(overrides)
    return EnrollmentThresholdCreateRequest(**defaults)


def _make_enrollment_update(**overrides) -> EnrollmentUpdateRequest:
    defaults = {
        "current_enrollment": 50,
        "user_id": "user-cra-1",
        "recipient": "cra@site.example.com",
    }
    defaults.update(overrides)
    return EnrollmentUpdateRequest(**defaults)


# ── Model tests ──────────────────────────────────────────────────────────


class TestEnrollmentThresholdConfigModel:
    """Unit tests for the EnrollmentThresholdConfig ORM model."""

    def test_create_config(self, db_session):
        config = EnrollmentThresholdConfig(
            study_id="STUDY-001",
            target_enrollment=200,
            current_enrollment=0,
            threshold_pct=80.0,
        )
        db_session.add(config)
        db_session.commit()
        db_session.refresh(config)

        assert config.study_id == "STUDY-001"
        assert config.target_enrollment == 200
        assert config.current_enrollment == 0
        assert config.threshold_pct == 80.0
        assert config.notification_fired is False
        assert config.created_at is not None
        assert config.updated_at is not None

    def test_default_threshold_is_80(self, db_session):
        config = EnrollmentThresholdConfig(
            study_id="STUDY-002",
            target_enrollment=50,
        )
        db_session.add(config)
        db_session.commit()
        db_session.refresh(config)

        assert config.threshold_pct == 80.0

    def test_repr(self, db_session):
        config = EnrollmentThresholdConfig(
            study_id="STUDY-003",
            target_enrollment=100,
            current_enrollment=42,
            threshold_pct=75.0,
        )
        db_session.add(config)
        db_session.commit()
        db_session.refresh(config)

        r = repr(config)
        assert "EnrollmentThresholdConfig" in r
        assert "STUDY-003" in r
        assert "42/100" in r

    def test_threshold_crossed_event_type_exists(self):
        assert NotificationEventType.THRESHOLD_CROSSED == "threshold_crossed"
        assert NotificationEventType.THRESHOLD_CROSSED.value == "threshold_crossed"


# ── Service layer tests ─────────────────────────────────────────────────


class TestCreateOrUpdateThresholdConfig:
    def test_create_new_config(self, db_session):
        req = _make_threshold_request()
        config = create_or_update_threshold_config(db_session, req)

        assert config.study_id == "STUDY-100"
        assert config.target_enrollment == 100
        assert config.threshold_pct == 80.0
        assert config.notification_fired is False

    def test_update_existing_config(self, db_session):
        req1 = _make_threshold_request()
        create_or_update_threshold_config(db_session, req1)

        req2 = _make_threshold_request(current_enrollment=50)
        config = create_or_update_threshold_config(db_session, req2)

        assert config.current_enrollment == 50
        # Same target and threshold, so notification_fired stays False
        assert config.notification_fired is False

    def test_update_resets_notification_on_target_change(self, db_session):
        req1 = _make_threshold_request()
        config = create_or_update_threshold_config(db_session, req1)

        # Mark as fired manually
        config.notification_fired = True
        db_session.commit()

        # Update with different target
        req2 = _make_threshold_request(target_enrollment=200)
        config = create_or_update_threshold_config(db_session, req2)

        assert config.target_enrollment == 200
        assert config.notification_fired is False  # reset

    def test_update_resets_notification_on_threshold_change(self, db_session):
        req1 = _make_threshold_request()
        config = create_or_update_threshold_config(db_session, req1)

        config.notification_fired = True
        db_session.commit()

        # Update with different threshold
        req2 = _make_threshold_request(threshold_pct=90.0)
        config = create_or_update_threshold_config(db_session, req2)

        assert config.threshold_pct == 90.0
        assert config.notification_fired is False  # reset

    def test_custom_threshold_percentage(self, db_session):
        req = _make_threshold_request(threshold_pct=50.0)
        config = create_or_update_threshold_config(db_session, req)

        assert config.threshold_pct == 50.0


class TestGetThresholdConfig:
    def test_existing(self, db_session):
        req = _make_threshold_request(study_id="STUDY-GET")
        create_or_update_threshold_config(db_session, req)

        config = get_threshold_config(db_session, "STUDY-GET")
        assert config is not None
        assert config.study_id == "STUDY-GET"

    def test_missing(self, db_session):
        config = get_threshold_config(db_session, "STUDY-MISSING")
        assert config is None


class TestListThresholdConfigs:
    def test_empty(self, db_session):
        configs = list_threshold_configs(db_session)
        assert configs == []

    def test_multiple(self, db_session):
        for sid in ["STUDY-A", "STUDY-B", "STUDY-C"]:
            req = _make_threshold_request(study_id=sid)
            create_or_update_threshold_config(db_session, req)

        configs = list_threshold_configs(db_session)
        assert len(configs) == 3
        assert [c.study_id for c in configs] == ["STUDY-A", "STUDY-B", "STUDY-C"]


class TestCheckAndNotifyThreshold:
    def test_below_threshold_no_notification(self, db_session):
        req = _make_threshold_request(target_enrollment=100, threshold_pct=80.0)
        create_or_update_threshold_config(db_session, req)

        update = _make_enrollment_update(current_enrollment=50)
        result = check_and_notify_threshold(db_session, "STUDY-100", update)

        assert result["notification_triggered"] is False
        assert result["audit_entry"] is None
        assert result["percentage_achieved"] == 50.0
        assert result["current_enrollment"] == 50

    def test_at_threshold_fires_notification(self, db_session):
        req = _make_threshold_request(target_enrollment=100, threshold_pct=80.0)
        create_or_update_threshold_config(db_session, req)

        update = _make_enrollment_update(current_enrollment=80)
        result = check_and_notify_threshold(db_session, "STUDY-100", update)

        assert result["notification_triggered"] is True
        assert result["audit_entry"] is not None
        assert result["percentage_achieved"] == 80.0
        assert result["study_id"] == "STUDY-100"
        assert result["current_enrollment"] == 80
        assert result["target_enrollment"] == 100

    def test_above_threshold_fires_notification(self, db_session):
        req = _make_threshold_request(target_enrollment=100, threshold_pct=80.0)
        create_or_update_threshold_config(db_session, req)

        update = _make_enrollment_update(current_enrollment=95)
        result = check_and_notify_threshold(db_session, "STUDY-100", update)

        assert result["notification_triggered"] is True
        assert result["percentage_achieved"] == 95.0

    def test_notification_only_fires_once(self, db_session):
        req = _make_threshold_request(target_enrollment=100, threshold_pct=80.0)
        create_or_update_threshold_config(db_session, req)

        # First crossing
        update1 = _make_enrollment_update(current_enrollment=85)
        result1 = check_and_notify_threshold(db_session, "STUDY-100", update1)
        assert result1["notification_triggered"] is True

        # Second update still above threshold — should NOT fire again
        update2 = _make_enrollment_update(current_enrollment=90)
        result2 = check_and_notify_threshold(db_session, "STUDY-100", update2)
        assert result2["notification_triggered"] is False
        assert result2["audit_entry"] is None

    def test_audit_entry_details(self, db_session):
        req = _make_threshold_request(target_enrollment=100, threshold_pct=80.0)
        create_or_update_threshold_config(db_session, req)

        update = _make_enrollment_update(
            current_enrollment=85,
            user_id="cra-jane",
            recipient="jane@pharma.example.com",
        )
        result = check_and_notify_threshold(db_session, "STUDY-100", update)

        audit = result["audit_entry"]
        assert audit is not None
        assert audit.event_type == NotificationEventType.THRESHOLD_CROSSED
        assert audit.notification_type == "enrollment_threshold"
        assert audit.study_id == "STUDY-100"
        assert audit.user_id == "cra-jane"
        assert audit.recipient == "jane@pharma.example.com"
        assert "85/100" in audit.detail
        assert "85.0%" in audit.detail
        assert audit.integrity_hash != ""
        assert audit.verify_integrity() is True

    def test_missing_config_raises(self, db_session):
        update = _make_enrollment_update(current_enrollment=50)
        with pytest.raises(ValueError, match="No enrollment threshold configuration"):
            check_and_notify_threshold(db_session, "STUDY-NONE", update)

    def test_custom_threshold_percentage(self, db_session):
        req = _make_threshold_request(
            study_id="STUDY-CUSTOM",
            target_enrollment=200,
            threshold_pct=50.0,
        )
        create_or_update_threshold_config(db_session, req)

        # 49% — below threshold
        update1 = _make_enrollment_update(current_enrollment=98)
        result1 = check_and_notify_threshold(db_session, "STUDY-CUSTOM", update1)
        assert result1["notification_triggered"] is False

        # 50% — at threshold
        update2 = _make_enrollment_update(current_enrollment=100)
        result2 = check_and_notify_threshold(db_session, "STUDY-CUSTOM", update2)
        assert result2["notification_triggered"] is True
        assert result2["percentage_achieved"] == 50.0

    def test_100_percent_threshold(self, db_session):
        req = _make_threshold_request(
            study_id="STUDY-FULL",
            target_enrollment=50,
            threshold_pct=100.0,
        )
        create_or_update_threshold_config(db_session, req)

        update = _make_enrollment_update(current_enrollment=50)
        result = check_and_notify_threshold(db_session, "STUDY-FULL", update)
        assert result["notification_triggered"] is True
        assert result["percentage_achieved"] == 100.0

    def test_notification_includes_required_fields(self, db_session):
        """AC3: Notification includes study ID, current enrollment count,
        target, and percentage achieved."""
        req = _make_threshold_request(target_enrollment=100, threshold_pct=80.0)
        create_or_update_threshold_config(db_session, req)

        update = _make_enrollment_update(current_enrollment=82)
        result = check_and_notify_threshold(db_session, "STUDY-100", update)

        assert result["study_id"] == "STUDY-100"
        assert result["current_enrollment"] == 82
        assert result["target_enrollment"] == 100
        assert result["percentage_achieved"] == 82.0
        assert result["notification_triggered"] is True

        # Audit entry detail also contains all required info
        audit = result["audit_entry"]
        assert "STUDY-100" in audit.detail
        assert "82/100" in audit.detail
        assert "82.0%" in audit.detail


class TestResetThresholdNotification:
    def test_reset_allows_re_notification(self, db_session):
        req = _make_threshold_request(target_enrollment=100, threshold_pct=80.0)
        create_or_update_threshold_config(db_session, req)

        # Fire notification
        update1 = _make_enrollment_update(current_enrollment=85)
        result1 = check_and_notify_threshold(db_session, "STUDY-100", update1)
        assert result1["notification_triggered"] is True

        # Reset
        config = reset_threshold_notification(db_session, "STUDY-100")
        assert config.notification_fired is False

        # Fire again
        update2 = _make_enrollment_update(current_enrollment=90)
        result2 = check_and_notify_threshold(db_session, "STUDY-100", update2)
        assert result2["notification_triggered"] is True

    def test_reset_missing_config_raises(self, db_session):
        with pytest.raises(ValueError, match="No enrollment threshold configuration"):
            reset_threshold_notification(db_session, "STUDY-MISSING")


# ── API integration tests ───────────────────────────────────────────────


class TestEnrollmentAPI:
    """Integration tests for enrollment threshold API endpoints."""

    @pytest.fixture()
    def client(self):
        import os
        import tempfile
        from src.audit.database import reset_engine

        reset_engine()

        fd, db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.environ["AUDIT_DATABASE_URL"] = f"sqlite:///{db_path}"

        try:
            from src.audit.app import create_app
            from src.audit.database import init_db
            from src.audit.config import AuditSettings

            settings = AuditSettings()
            init_db(settings)

            app = create_app()

            from fastapi.testclient import TestClient

            with TestClient(app) as tc:
                yield tc
        finally:
            reset_engine()
            os.environ.pop("AUDIT_DATABASE_URL", None)
            if os.path.exists(db_path):
                os.unlink(db_path)

    def test_create_threshold_config(self, client):
        resp = client.post("/audit/enrollment/thresholds", json={
            "study_id": "STUDY-API-1",
            "target_enrollment": 100,
            "threshold_pct": 80.0,
        })
        assert resp.status_code == 201
        data = resp.json()
        assert data["study_id"] == "STUDY-API-1"
        assert data["target_enrollment"] == 100
        assert data["threshold_pct"] == 80.0
        assert data["notification_fired"] is False
        assert data["current_enrollment"] == 0

    def test_create_threshold_default_pct(self, client):
        resp = client.post("/audit/enrollment/thresholds", json={
            "study_id": "STUDY-API-DEF",
            "target_enrollment": 200,
        })
        assert resp.status_code == 201
        assert resp.json()["threshold_pct"] == 80.0

    def test_get_threshold_config(self, client):
        client.post("/audit/enrollment/thresholds", json={
            "study_id": "STUDY-API-2",
            "target_enrollment": 50,
        })
        resp = client.get("/audit/enrollment/thresholds/STUDY-API-2")
        assert resp.status_code == 200
        assert resp.json()["study_id"] == "STUDY-API-2"

    def test_get_threshold_not_found(self, client):
        resp = client.get("/audit/enrollment/thresholds/STUDY-MISSING")
        assert resp.status_code == 404

    def test_list_thresholds(self, client):
        for sid in ["STUDY-L1", "STUDY-L2"]:
            client.post("/audit/enrollment/thresholds", json={
                "study_id": sid,
                "target_enrollment": 100,
            })
        resp = client.get("/audit/enrollment/thresholds")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 2

    def test_enrollment_update_below_threshold(self, client):
        client.post("/audit/enrollment/thresholds", json={
            "study_id": "STUDY-ENR-1",
            "target_enrollment": 100,
            "threshold_pct": 80.0,
        })
        resp = client.post("/audit/enrollment/thresholds/STUDY-ENR-1/enroll", json={
            "current_enrollment": 50,
            "user_id": "user-1",
        })
        assert resp.status_code == 200
        data = resp.json()
        assert data["notification_triggered"] is False
        assert data["percentage_achieved"] == 50.0
        assert data["audit_entry"] is None

    def test_enrollment_update_crosses_threshold(self, client):
        client.post("/audit/enrollment/thresholds", json={
            "study_id": "STUDY-ENR-2",
            "target_enrollment": 100,
            "threshold_pct": 80.0,
        })
        resp = client.post("/audit/enrollment/thresholds/STUDY-ENR-2/enroll", json={
            "current_enrollment": 85,
            "user_id": "cra-user",
            "recipient": "cra@example.com",
        })
        assert resp.status_code == 200
        data = resp.json()
        assert data["notification_triggered"] is True
        assert data["percentage_achieved"] == 85.0
        assert data["study_id"] == "STUDY-ENR-2"
        assert data["current_enrollment"] == 85
        assert data["target_enrollment"] == 100

        # Audit entry should be present
        audit = data["audit_entry"]
        assert audit is not None
        assert audit["event_type"] == "threshold_crossed"
        assert audit["notification_type"] == "enrollment_threshold"
        assert audit["study_id"] == "STUDY-ENR-2"
        assert audit["user_id"] == "cra-user"
        assert audit["recipient"] == "cra@example.com"

    def test_notification_fires_only_once(self, client):
        client.post("/audit/enrollment/thresholds", json={
            "study_id": "STUDY-ENR-3",
            "target_enrollment": 100,
            "threshold_pct": 80.0,
        })
        # First crossing
        resp1 = client.post("/audit/enrollment/thresholds/STUDY-ENR-3/enroll", json={
            "current_enrollment": 80,
            "user_id": "user-1",
        })
        assert resp1.json()["notification_triggered"] is True

        # Second update — should NOT fire again
        resp2 = client.post("/audit/enrollment/thresholds/STUDY-ENR-3/enroll", json={
            "current_enrollment": 90,
            "user_id": "user-1",
        })
        assert resp2.json()["notification_triggered"] is False

    def test_reset_allows_re_notification(self, client):
        client.post("/audit/enrollment/thresholds", json={
            "study_id": "STUDY-ENR-4",
            "target_enrollment": 100,
            "threshold_pct": 80.0,
        })
        # Cross threshold
        client.post("/audit/enrollment/thresholds/STUDY-ENR-4/enroll", json={
            "current_enrollment": 85,
            "user_id": "user-1",
        })
        # Reset
        resp_reset = client.post("/audit/enrollment/thresholds/STUDY-ENR-4/reset")
        assert resp_reset.status_code == 200
        assert resp_reset.json()["notification_fired"] is False

        # Cross again
        resp = client.post("/audit/enrollment/thresholds/STUDY-ENR-4/enroll", json={
            "current_enrollment": 90,
            "user_id": "user-1",
        })
        assert resp.json()["notification_triggered"] is True

    def test_enrollment_update_missing_config(self, client):
        resp = client.post("/audit/enrollment/thresholds/STUDY-NONE/enroll", json={
            "current_enrollment": 50,
            "user_id": "user-1",
        })
        assert resp.status_code == 404

    def test_reset_missing_config(self, client):
        resp = client.post("/audit/enrollment/thresholds/STUDY-NONE/reset")
        assert resp.status_code == 404

    def test_threshold_audit_entries_appear_in_audit_log(self, client):
        """Verify the THRESHOLD_CROSSED audit entry shows up when querying
        the audit log filtered by study_id."""
        client.post("/audit/enrollment/thresholds", json={
            "study_id": "STUDY-AUDIT",
            "target_enrollment": 100,
            "threshold_pct": 80.0,
        })
        client.post("/audit/enrollment/thresholds/STUDY-AUDIT/enroll", json={
            "current_enrollment": 85,
            "user_id": "user-audit",
        })

        resp = client.get("/audit", params={
            "study_id": "STUDY-AUDIT",
            "event_type": "threshold_crossed",
        })
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 1
        assert data["items"][0]["event_type"] == "threshold_crossed"
        assert data["items"][0]["study_id"] == "STUDY-AUDIT"

    def test_update_threshold_config(self, client):
        """Creating with same study_id should update, not duplicate."""
        client.post("/audit/enrollment/thresholds", json={
            "study_id": "STUDY-UPD",
            "target_enrollment": 100,
            "threshold_pct": 80.0,
        })
        resp = client.post("/audit/enrollment/thresholds", json={
            "study_id": "STUDY-UPD",
            "target_enrollment": 200,
            "threshold_pct": 90.0,
        })
        assert resp.status_code == 201
        data = resp.json()
        assert data["target_enrollment"] == 200
        assert data["threshold_pct"] == 90.0

    def test_validation_invalid_threshold_pct(self, client):
        resp = client.post("/audit/enrollment/thresholds", json={
            "study_id": "STUDY-BAD",
            "target_enrollment": 100,
            "threshold_pct": 0.0,
        })
        assert resp.status_code == 422

    def test_validation_negative_enrollment(self, client):
        resp = client.post("/audit/enrollment/thresholds", json={
            "study_id": "STUDY-BAD",
            "target_enrollment": 100,
            "current_enrollment": -1,
        })
        assert resp.status_code == 422

    def test_validation_zero_target(self, client):
        resp = client.post("/audit/enrollment/thresholds", json={
            "study_id": "STUDY-BAD",
            "target_enrollment": 0,
        })
        assert resp.status_code == 422
