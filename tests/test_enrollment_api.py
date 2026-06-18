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


def _create_study(client, **overrides):
    """Helper to create a study enrollment config."""
    payload = {
        "study_id": "STUDY-300",
        "target_enrollment": 100,
        "threshold_pct": 80.0,
        "current_enrollment": 0,
    }
    payload.update(overrides)
    return client.post("/enrollment/studies", json=payload)


def _enroll(client, study_id="STUDY-300", **overrides):
    """Helper to post an enrollment update."""
    payload = {
        "new_enrollment_count": 50,
        "user_id": "cra-user-1",
        "recipient": "cra@site.example.com",
    }
    payload.update(overrides)
    return client.post(f"/enrollment/studies/{study_id}/enroll", json=payload)


class TestStudyConfigEndpoints:
    def test_create_study_config(self, client):
        resp = _create_study(client)
        assert resp.status_code == 201
        body = resp.json()
        assert body["study_id"] == "STUDY-300"
        assert body["target_enrollment"] == 100
        assert body["threshold_pct"] == 80.0
        assert body["current_enrollment"] == 0
        assert body["notification_sent"] is False

    def test_create_with_custom_threshold(self, client):
        resp = _create_study(client, study_id="STUDY-CUSTOM", threshold_pct=70.0)
        assert resp.status_code == 201
        assert resp.json()["threshold_pct"] == 70.0

    def test_default_threshold_is_80(self, client):
        resp = client.post("/enrollment/studies", json={
            "study_id": "STUDY-DEF",
            "target_enrollment": 200,
        })
        assert resp.status_code == 201
        assert resp.json()["threshold_pct"] == 80.0

    def test_update_existing_config(self, client):
        _create_study(client)
        resp = _create_study(client, target_enrollment=200, threshold_pct=90.0)
        assert resp.status_code == 201
        body = resp.json()
        assert body["target_enrollment"] == 200
        assert body["threshold_pct"] == 90.0

    def test_get_study_config(self, client):
        _create_study(client)
        resp = client.get("/enrollment/studies/STUDY-300")
        assert resp.status_code == 200
        assert resp.json()["study_id"] == "STUDY-300"

    def test_get_study_config_not_found(self, client):
        resp = client.get("/enrollment/studies/NONEXISTENT")
        assert resp.status_code == 404

    def test_list_study_configs_empty(self, client):
        resp = client.get("/enrollment/studies")
        assert resp.status_code == 200
        assert resp.json() == []

    def test_list_study_configs_multiple(self, client):
        for sid in ["STUDY-A", "STUDY-B", "STUDY-C"]:
            _create_study(client, study_id=sid)

        resp = client.get("/enrollment/studies")
        assert resp.status_code == 200
        body = resp.json()
        assert len(body) == 3
        assert [c["study_id"] for c in body] == ["STUDY-A", "STUDY-B", "STUDY-C"]

    def test_invalid_threshold(self, client):
        """Threshold > 100 should be rejected."""
        resp = _create_study(client, threshold_pct=150.0)
        assert resp.status_code == 422

    def test_invalid_target_enrollment(self, client):
        """Target enrollment must be > 0."""
        resp = _create_study(client, target_enrollment=0)
        assert resp.status_code == 422


class TestEnrollmentUpdateEndpoints:
    def test_update_below_threshold(self, client):
        _create_study(client)
        resp = _enroll(client, new_enrollment_count=50)
        assert resp.status_code == 200
        body = resp.json()
        assert body["threshold_crossed"] is False
        assert body["notification"] is None
        assert body["achieved_pct"] == 50.0

    def test_update_crosses_threshold(self, client):
        _create_study(client, target_enrollment=100, threshold_pct=80.0)
        resp = _enroll(client, new_enrollment_count=80)
        assert resp.status_code == 200
        body = resp.json()
        assert body["threshold_crossed"] is True
        assert body["notification"] is not None

        notif = body["notification"]
        assert notif["study_id"] == "STUDY-300"
        assert notif["current_enrollment"] == 80
        assert notif["target_enrollment"] == 100
        assert notif["threshold_pct"] == 80.0
        assert notif["achieved_pct"] == 80.0
        assert "STUDY-300" in notif["message"]

    def test_notification_creates_audit_entry(self, client):
        """Crossing threshold should create an audit log entry."""
        _create_study(client)
        resp = _enroll(client, new_enrollment_count=80)
        body = resp.json()

        # Check audit entry was created
        audit_id = body["notification"]["audit_entry_id"]
        audit_resp = client.get(f"/audit/{audit_id}")
        assert audit_resp.status_code == 200
        audit_body = audit_resp.json()
        assert audit_body["event_type"] == "threshold_crossed"
        assert audit_body["notification_type"] == "enrollment_threshold"
        assert audit_body["study_id"] == "STUDY-300"

    def test_duplicate_notification_not_sent(self, client):
        _create_study(client)
        resp1 = _enroll(client, new_enrollment_count=80)
        assert resp1.json()["threshold_crossed"] is True

        resp2 = _enroll(client, new_enrollment_count=90)
        assert resp2.json()["threshold_crossed"] is False
        assert resp2.json()["notification"] is None

    def test_update_nonexistent_study(self, client):
        resp = _enroll(client, study_id="NONEXISTENT", new_enrollment_count=50)
        assert resp.status_code == 404

    def test_response_includes_previous_enrollment(self, client):
        _create_study(client, current_enrollment=30)
        resp = _enroll(client, new_enrollment_count=50)
        body = resp.json()
        assert body["previous_enrollment"] == 30
        assert body["current_enrollment"] == 50

    def test_notification_message_includes_all_fields(self, client):
        """Notification message must include study ID, count, target, and %."""
        _create_study(client, target_enrollment=200)
        resp = _enroll(client, new_enrollment_count=160)
        body = resp.json()
        msg = body["notification"]["message"]
        assert "STUDY-300" in msg
        assert "160" in msg
        assert "200" in msg
        assert "80.0%" in msg

    def test_audit_entry_integrity(self, client):
        """Audit entry created by notification should pass integrity check."""
        _create_study(client)
        _enroll(client, new_enrollment_count=85)

        resp = client.get("/audit/integrity/verify")
        body = resp.json()
        assert body["invalid_count"] == 0

    def test_audit_entries_filterable_by_study(self, client):
        """Threshold audit entries should be filterable by study_id."""
        _create_study(client, study_id="STUDY-X", target_enrollment=100)
        _create_study(client, study_id="STUDY-Y", target_enrollment=100)

        _enroll(client, study_id="STUDY-X", new_enrollment_count=80)
        _enroll(client, study_id="STUDY-Y", new_enrollment_count=80)

        resp = client.get("/audit", params={"study_id": "STUDY-X"})
        body = resp.json()
        assert body["total"] == 1
        assert body["items"][0]["study_id"] == "STUDY-X"


class TestResetNotificationEndpoint:
    def test_reset_notification(self, client):
        _create_study(client)
        _enroll(client, new_enrollment_count=80)

        resp = client.post("/enrollment/studies/STUDY-300/reset")
        assert resp.status_code == 200
        assert resp.json()["notification_sent"] is False

    def test_reset_nonexistent_study(self, client):
        resp = client.post("/enrollment/studies/NONEXISTENT/reset")
        assert resp.status_code == 404

    def test_reset_allows_re_notification(self, client):
        """After reset, dropping below and crossing again should re-notify."""
        _create_study(client)

        # First crossing
        resp1 = _enroll(client, new_enrollment_count=85)
        assert resp1.json()["threshold_crossed"] is True

        # Reset
        client.post("/enrollment/studies/STUDY-300/reset")

        # Drop below
        _enroll(client, new_enrollment_count=70)

        # Cross again
        resp2 = _enroll(client, new_enrollment_count=82)
        assert resp2.json()["threshold_crossed"] is True
        assert resp2.json()["notification"] is not None
