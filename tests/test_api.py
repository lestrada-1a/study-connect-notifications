"""Integration tests for the FastAPI audit trail endpoints."""

from __future__ import annotations

import csv
import io
import os
import tempfile

import pytest
from fastapi.testclient import TestClient

from src.audit.models import NotificationEventType


# ── Fixtures ─────────────────────────────────────────────────────────────


@pytest.fixture()
def client():
    """Provide a TestClient backed by a temporary file-based SQLite database.

    We set the ``AUDIT_DATABASE_URL`` env-var *before* importing the app
    factory so the global engine points at our temp database.
    """
    from src.audit.database import reset_engine

    # Reset any cached engine from previous tests
    reset_engine()

    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.environ["AUDIT_DATABASE_URL"] = f"sqlite:///{db_path}"

    try:
        # Re-import after setting env var so settings pick it up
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


def _post_event(client, **overrides):
    """Helper to POST a valid audit event, with overridable fields."""
    payload = {
        "notification_id": "notif-api-001",
        "event_type": "created",
        "user_id": "user-50",
        "detail": "API test event",
        "notification_type": "enrollment_threshold",
        "recipient": "cra@site.example.com",
        "study_id": "STUDY-300",
    }
    payload.update(overrides)
    return client.post("/audit", json=payload)


# ── Tests ────────────────────────────────────────────────────────────────


class TestRecordEvent:
    def test_create_returns_201(self, client):
        resp = _post_event(client)
        assert resp.status_code == 201

        body = resp.json()
        assert body["notification_id"] == "notif-api-001"
        assert body["event_type"] == "created"
        assert body["integrity_hash"] != ""

    def test_create_all_event_types(self, client):
        for evt in NotificationEventType:
            resp = _post_event(
                client,
                event_type=evt.value,
                notification_id=f"notif-{evt.value}",
            )
            assert resp.status_code == 201
            assert resp.json()["event_type"] == evt.value

    def test_create_minimal_payload(self, client):
        resp = client.post("/audit", json={
            "notification_id": "notif-minimal",
            "event_type": "sent",
            "user_id": "sys",
        })
        assert resp.status_code == 201

    def test_create_invalid_event_type(self, client):
        resp = client.post("/audit", json={
            "notification_id": "notif-x",
            "event_type": "invalid_type",
            "user_id": "u",
        })
        assert resp.status_code == 422

    def test_create_missing_required_fields(self, client):
        resp = client.post("/audit", json={})
        assert resp.status_code == 422


class TestListEntries:
    def test_empty_list(self, client):
        resp = client.get("/audit")
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 0
        assert body["items"] == []

    def test_pagination(self, client):
        for i in range(5):
            _post_event(client, notification_id=f"notif-page-{i}")

        resp = client.get("/audit", params={"page": 1, "page_size": 2})
        body = resp.json()
        assert body["total"] == 5
        assert len(body["items"]) == 2
        assert body["page"] == 1
        assert body["page_size"] == 2

    def test_filter_by_event_type(self, client):
        _post_event(client, event_type="created", notification_id="n1")
        _post_event(client, event_type="sent", notification_id="n2")

        resp = client.get("/audit", params={"event_type": "created"})
        body = resp.json()
        assert body["total"] == 1
        assert body["items"][0]["event_type"] == "created"

    def test_filter_by_user_id(self, client):
        _post_event(client, user_id="alice", notification_id="n1")
        _post_event(client, user_id="bob", notification_id="n2")

        resp = client.get("/audit", params={"user_id": "alice"})
        body = resp.json()
        assert body["total"] == 1
        assert body["items"][0]["user_id"] == "alice"

    def test_filter_by_study_id(self, client):
        _post_event(client, study_id="S1", notification_id="n1")
        _post_event(client, study_id="S2", notification_id="n2")

        resp = client.get("/audit", params={"study_id": "S1"})
        body = resp.json()
        assert body["total"] == 1
        assert body["items"][0]["study_id"] == "S1"


class TestGetSingleEntry:
    def test_existing(self, client):
        post_resp = _post_event(client)
        entry_id = post_resp.json()["id"]

        resp = client.get(f"/audit/{entry_id}")
        assert resp.status_code == 200
        assert resp.json()["id"] == entry_id

    def test_not_found(self, client):
        resp = client.get("/audit/nonexistent-id")
        assert resp.status_code == 404


class TestNotificationTimeline:
    def test_timeline_order(self, client):
        for evt in ["created", "sent", "delivered", "read", "acknowledged"]:
            _post_event(
                client,
                notification_id="notif-tl",
                event_type=evt,
            )

        resp = client.get("/audit/notification/notif-tl/timeline")
        assert resp.status_code == 200
        items = resp.json()
        assert len(items) == 5

    def test_timeline_not_found(self, client):
        resp = client.get("/audit/notification/nonexistent/timeline")
        assert resp.status_code == 404


class TestCSVExport:
    def test_csv_download(self, client):
        _post_event(client, notification_id="csv-1")
        _post_event(client, notification_id="csv-2")

        resp = client.get("/audit/export/csv")
        assert resp.status_code == 200
        assert "text/csv" in resp.headers["content-type"]
        assert "attachment" in resp.headers.get("content-disposition", "")

        reader = csv.reader(io.StringIO(resp.text))
        rows = list(reader)
        assert len(rows) == 3  # header + 2

    def test_csv_empty(self, client):
        resp = client.get("/audit/export/csv")
        reader = csv.reader(io.StringIO(resp.text))
        rows = list(reader)
        assert len(rows) == 1  # header only

    def test_csv_with_filter(self, client):
        _post_event(client, notification_id="csv-a", study_id="S1")
        _post_event(client, notification_id="csv-b", study_id="S2")

        resp = client.get("/audit/export/csv", params={"study_id": "S1"})
        reader = csv.reader(io.StringIO(resp.text))
        rows = list(reader)
        assert len(rows) == 2  # header + 1


class TestIntegrityVerification:
    def test_all_valid(self, client):
        _post_event(client)
        _post_event(client, notification_id="n2")

        resp = client.get("/audit/integrity/verify")
        assert resp.status_code == 200
        body = resp.json()
        assert body["total_checked"] == 2
        assert body["valid_count"] == 2
        assert body["invalid_count"] == 0


class TestRetentionInfo:
    def test_retention_info(self, client):
        _post_event(client)

        resp = client.get("/audit/retention/info")
        assert resp.status_code == 200
        body = resp.json()
        assert body["retention_years"] == 7
        assert body["total_records"] == 1

    def test_purge_endpoint(self, client):
        _post_event(client)

        resp = client.post("/audit/retention/purge")
        assert resp.status_code == 200
        body = resp.json()
        assert body["deleted_count"] == 0  # all entries are recent
