"""Integration tests for the enrollment threshold notification API endpoints."""

from __future__ import annotations

import os
import tempfile

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client():
    """Provide a TestClient backed by a temporary file-based SQLite database."""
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

        with TestClient(app) as tc:
            yield tc
    finally:
        reset_engine()
        os.environ.pop("AUDIT_DATABASE_URL", None)
        if os.path.exists(db_path):
            os.unlink(db_path)


def _register_study(client, study_id="STUDY-001", target=100, current=0, threshold=80.0):
    """Helper to register a study."""
    resp = client.post("/enrollment/studies", json={
        "study_id": study_id,
        "target_enrollment": target,
        "current_enrollment": current,
        "threshold_pct": threshold,
    })
    return resp


# ── Registration endpoints ───────────────────────────────────────────────


class TestRegisterStudyEndpoint:
    def test_register_returns_201(self, client):
        resp = _register_study(client)
        assert resp.status_code == 201
        data = resp.json()
        assert data["study_id"] == "STUDY-001"
        assert data["target_enrollment"] == 100
        assert data["current_enrollment"] == 0
        assert data["threshold_pct"] == 80.0
        assert data["threshold_notified"] is False
        assert data["enrollment_pct"] == 0.0

    def test_register_with_custom_threshold(self, client):
        resp = _register_study(client, study_id="STUDY-CUSTOM", threshold=90.0)
        assert resp.status_code == 201
        assert resp.json()["threshold_pct"] == 90.0

    def test_register_with_initial_enrollment(self, client):
        resp = _register_study(client, study_id="STUDY-INIT", current=50)
        assert resp.status_code == 201
        assert resp.json()["current_enrollment"] == 50
        assert resp.json()["enrollment_pct"] == 50.0

    def test_register_updates_existing(self, client):
        _register_study(client, study_id="STUDY-UPD", target=100)
        resp = _register_study(client, study_id="STUDY-UPD", target=200, current=50)
        assert resp.status_code == 201
        data = resp.json()
        assert data["target_enrollment"] == 200
        assert data["current_enrollment"] == 50

    def test_register_invalid_target_zero(self, client):
        resp = client.post("/enrollment/studies", json={
            "study_id": "STUDY-BAD",
            "target_enrollment": 0,
        })
        assert resp.status_code == 422

    def test_register_invalid_threshold(self, client):
        resp = client.post("/enrollment/studies", json={
            "study_id": "STUDY-BAD",
            "target_enrollment": 100,
            "threshold_pct": 101.0,
        })
        assert resp.status_code == 422

    def test_register_missing_required_fields(self, client):
        resp = client.post("/enrollment/studies", json={})
        assert resp.status_code == 422


# ── List / Get endpoints ────────────────────────────────────────────────


class TestListStudiesEndpoint:
    def test_empty_list(self, client):
        resp = client.get("/enrollment/studies")
        assert resp.status_code == 200
        assert resp.json() == []

    def test_list_multiple(self, client):
        _register_study(client, "STUDY-A")
        _register_study(client, "STUDY-B")
        resp = client.get("/enrollment/studies")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 2


class TestGetStudyEndpoint:
    def test_get_existing(self, client):
        _register_study(client, "STUDY-GET")
        resp = client.get("/enrollment/studies/STUDY-GET")
        assert resp.status_code == 200
        assert resp.json()["study_id"] == "STUDY-GET"

    def test_get_not_found(self, client):
        resp = client.get("/enrollment/studies/STUDY-NOPE")
        assert resp.status_code == 404


# ── Enrollment update endpoints ──────────────────────────────────────────


class TestUpdateEnrollmentEndpoint:
    def test_update_below_threshold(self, client):
        _register_study(client, "STUDY-UE1")
        resp = client.put(
            "/enrollment/studies/STUDY-UE1/enrollment",
            json={"current_enrollment": 50},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["notification_fired"] is False
        assert data["enrollment_pct"] == 50.0

    def test_update_crosses_threshold_fires_notification(self, client):
        _register_study(client, "STUDY-UE2")
        resp = client.put(
            "/enrollment/studies/STUDY-UE2/enrollment",
            json={"current_enrollment": 80},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["notification_fired"] is True
        assert data["enrollment_pct"] == 80.0
        assert data["audit_entry_id"] is not None
        assert "THRESHOLD CROSSED" in data["detail"]

    def test_notification_includes_required_info(self, client):
        """Verify notification includes study ID, enrollment count, target, and %."""
        _register_study(client, "STUDY-UE3", target=200)
        resp = client.put(
            "/enrollment/studies/STUDY-UE3/enrollment",
            json={"current_enrollment": 170},
        )
        data = resp.json()
        assert data["notification_fired"] is True
        assert data["study_id"] == "STUDY-UE3"
        assert data["current_enrollment"] == 170
        assert data["target_enrollment"] == 200
        assert data["enrollment_pct"] == 85.0
        # Detail should mention key info
        assert "STUDY-UE3" in data["detail"]
        assert "170/200" in data["detail"]
        assert "85.0%" in data["detail"]

    def test_no_duplicate_notification(self, client):
        _register_study(client, "STUDY-UE4")
        r1 = client.put(
            "/enrollment/studies/STUDY-UE4/enrollment",
            json={"current_enrollment": 80},
        )
        assert r1.json()["notification_fired"] is True

        r2 = client.put(
            "/enrollment/studies/STUDY-UE4/enrollment",
            json={"current_enrollment": 90},
        )
        assert r2.json()["notification_fired"] is False

    def test_notification_resets_on_drop(self, client):
        _register_study(client, "STUDY-UE5")
        # Cross threshold
        client.put(
            "/enrollment/studies/STUDY-UE5/enrollment",
            json={"current_enrollment": 85},
        )
        # Drop below
        client.put(
            "/enrollment/studies/STUDY-UE5/enrollment",
            json={"current_enrollment": 70},
        )
        # Cross again
        r = client.put(
            "/enrollment/studies/STUDY-UE5/enrollment",
            json={"current_enrollment": 82},
        )
        assert r.json()["notification_fired"] is True

    def test_update_nonexistent_study(self, client):
        resp = client.put(
            "/enrollment/studies/STUDY-NOPE/enrollment",
            json={"current_enrollment": 50},
        )
        assert resp.status_code == 404

    def test_update_with_user_id(self, client):
        _register_study(client, "STUDY-UE6")
        resp = client.put(
            "/enrollment/studies/STUDY-UE6/enrollment?user_id=cra-42",
            json={"current_enrollment": 85},
        )
        data = resp.json()
        assert data["notification_fired"] is True

        # Verify the audit entry used the correct user_id
        audit_resp = client.get(f"/audit/{data['audit_entry_id']}")
        assert audit_resp.status_code == 200
        assert audit_resp.json()["user_id"] == "cra-42"

    def test_audit_entry_has_correct_fields(self, client):
        _register_study(client, "STUDY-UE7")
        resp = client.put(
            "/enrollment/studies/STUDY-UE7/enrollment?user_id=test-user",
            json={"current_enrollment": 80},
        )
        data = resp.json()
        assert data["notification_fired"] is True

        audit_resp = client.get(f"/audit/{data['audit_entry_id']}")
        audit = audit_resp.json()
        assert audit["event_type"] == "threshold_crossed"
        assert audit["notification_type"] == "enrollment_threshold"
        assert audit["study_id"] == "STUDY-UE7"
        assert audit["notification_id"] == "threshold-STUDY-UE7"
        assert "THRESHOLD CROSSED" in audit["detail"]


# ── Threshold config update endpoints ────────────────────────────────────


class TestUpdateThresholdEndpoint:
    def test_update_threshold(self, client):
        _register_study(client, "STUDY-THR1")
        resp = client.put(
            "/enrollment/studies/STUDY-THR1/threshold",
            json={"threshold_pct": 90.0},
        )
        assert resp.status_code == 200
        assert resp.json()["threshold_pct"] == 90.0

    def test_update_threshold_resets_notification(self, client):
        _register_study(client, "STUDY-THR2")
        # Cross threshold
        client.put(
            "/enrollment/studies/STUDY-THR2/enrollment",
            json={"current_enrollment": 85},
        )
        # Raise threshold above current enrollment
        resp = client.put(
            "/enrollment/studies/STUDY-THR2/threshold",
            json={"threshold_pct": 90.0},
        )
        assert resp.json()["threshold_notified"] is False

    def test_update_threshold_not_found(self, client):
        resp = client.put(
            "/enrollment/studies/STUDY-NOPE/threshold",
            json={"threshold_pct": 90.0},
        )
        assert resp.status_code == 404

    def test_update_threshold_invalid(self, client):
        _register_study(client, "STUDY-THR3")
        resp = client.put(
            "/enrollment/studies/STUDY-THR3/threshold",
            json={"threshold_pct": 0.0},
        )
        assert resp.status_code == 422
