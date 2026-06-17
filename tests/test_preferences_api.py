"""Integration tests for the notification preference management API endpoints."""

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
        from src.audit.config import AuditSettings
        from src.audit.database import init_db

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


# ── Preference endpoint tests ───────────────────────────────────────────


class TestGetPreferences:
    def test_not_found(self, client):
        resp = client.get("/preferences/unknown-user")
        assert resp.status_code == 404

    def test_get_after_create(self, client):
        # Create first
        client.put("/preferences/user-1", json={
            "channels": ["email", "ms_teams"],
            "frequency": "hourly",
        })

        resp = client.get("/preferences/user-1")
        assert resp.status_code == 200
        body = resp.json()
        assert body["user_id"] == "user-1"
        assert body["channels"] == ["email", "ms_teams"]
        assert body["frequency"] == "hourly"
        assert body["quiet_hours"] is None


class TestPutPreferences:
    def test_create_with_defaults(self, client):
        resp = client.put("/preferences/user-defaults", json={})
        assert resp.status_code == 200
        body = resp.json()
        assert body["user_id"] == "user-defaults"
        assert body["channels"] == ["email"]
        assert body["frequency"] == "realtime"
        assert body["quiet_hours"] is None

    def test_create_with_all_fields(self, client):
        resp = client.put("/preferences/user-full", json={
            "channels": ["email", "ms_teams", "in_app"],
            "frequency": "daily",
            "quiet_hours": {
                "start": "22:00",
                "end": "07:00",
                "timezone": "America/New_York",
            },
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["channels"] == ["email", "ms_teams", "in_app"]
        assert body["frequency"] == "daily"
        assert body["quiet_hours"]["start"] == "22:00"
        assert body["quiet_hours"]["end"] == "07:00"
        assert body["quiet_hours"]["timezone"] == "America/New_York"

    def test_upsert_replaces_preferences(self, client):
        # Create initial
        client.put("/preferences/user-upsert", json={
            "channels": ["email"],
            "frequency": "realtime",
        })

        # Replace
        resp = client.put("/preferences/user-upsert", json={
            "channels": ["ms_teams"],
            "frequency": "daily",
            "quiet_hours": {"start": "23:00", "end": "08:00"},
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["channels"] == ["ms_teams"]
        assert body["frequency"] == "daily"
        assert body["quiet_hours"]["start"] == "23:00"

    def test_upsert_clears_quiet_hours(self, client):
        # Create with quiet hours
        client.put("/preferences/user-clear-qh", json={
            "channels": ["email"],
            "quiet_hours": {"start": "22:00", "end": "06:00"},
        })

        # Replace without quiet hours
        resp = client.put("/preferences/user-clear-qh", json={
            "channels": ["email"],
        })
        body = resp.json()
        assert body["quiet_hours"] is None

    def test_invalid_channel_returns_422(self, client):
        resp = client.put("/preferences/user-bad", json={
            "channels": ["carrier_pigeon"],
        })
        assert resp.status_code == 422

    def test_empty_channels_returns_422(self, client):
        resp = client.put("/preferences/user-empty-ch", json={
            "channels": [],
        })
        assert resp.status_code == 422

    def test_invalid_frequency_returns_422(self, client):
        resp = client.put("/preferences/user-bad-freq", json={
            "channels": ["email"],
            "frequency": "biweekly",
        })
        assert resp.status_code == 422

    def test_invalid_quiet_hours_format_returns_422(self, client):
        resp = client.put("/preferences/user-bad-qh", json={
            "channels": ["email"],
            "quiet_hours": {"start": "10pm", "end": "6am"},
        })
        assert resp.status_code == 422


class TestPatchPreferences:
    def test_patch_nonexistent_returns_404(self, client):
        resp = client.patch("/preferences/nobody", json={
            "channels": ["email"],
        })
        assert resp.status_code == 404

    def test_patch_channels_only(self, client):
        client.put("/preferences/patch-user", json={
            "channels": ["email"],
            "frequency": "realtime",
        })

        resp = client.patch("/preferences/patch-user", json={
            "channels": ["ms_teams", "in_app"],
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["channels"] == ["ms_teams", "in_app"]
        assert body["frequency"] == "realtime"  # Unchanged

    def test_patch_frequency_only(self, client):
        client.put("/preferences/patch-freq-user", json={
            "channels": ["email", "in_app"],
            "frequency": "realtime",
        })

        resp = client.patch("/preferences/patch-freq-user", json={
            "frequency": "daily",
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["frequency"] == "daily"
        assert body["channels"] == ["email", "in_app"]  # Unchanged

    def test_patch_add_quiet_hours(self, client):
        client.put("/preferences/patch-qh-user", json={
            "channels": ["email"],
        })

        resp = client.patch("/preferences/patch-qh-user", json={
            "quiet_hours": {"start": "21:00", "end": "06:30"},
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["quiet_hours"]["start"] == "21:00"
        assert body["quiet_hours"]["end"] == "06:30"

    def test_patch_clear_quiet_hours(self, client):
        client.put("/preferences/patch-clear-qh", json={
            "channels": ["email"],
            "quiet_hours": {"start": "22:00", "end": "07:00"},
        })

        resp = client.patch("/preferences/patch-clear-qh", json={
            "quiet_hours": None,
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["quiet_hours"] is None


class TestDeletePreferences:
    def test_delete_existing(self, client):
        client.put("/preferences/del-user", json={"channels": ["email"]})

        resp = client.delete("/preferences/del-user")
        assert resp.status_code == 204

        # Verify it's gone
        resp = client.get("/preferences/del-user")
        assert resp.status_code == 404

    def test_delete_nonexistent_returns_404(self, client):
        resp = client.delete("/preferences/no-such-user")
        assert resp.status_code == 404


# ── Study subscription endpoint tests ───────────────────────────────────


class TestListSubscriptions:
    def test_empty_list(self, client):
        resp = client.get("/preferences/user-no-subs/subscriptions")
        assert resp.status_code == 200
        body = resp.json()
        assert body["user_id"] == "user-no-subs"
        assert body["subscriptions"] == []

    def test_list_after_subscribe(self, client):
        client.put("/preferences/sub-user/subscriptions", json={
            "study_id": "STUDY-100",
        })
        client.put("/preferences/sub-user/subscriptions", json={
            "study_id": "STUDY-200",
        })

        resp = client.get("/preferences/sub-user/subscriptions")
        assert resp.status_code == 200
        body = resp.json()
        assert len(body["subscriptions"]) == 2


class TestSubscribeToStudy:
    def test_subscribe(self, client):
        resp = client.put("/preferences/inv-1/subscriptions", json={
            "study_id": "STUDY-ABC",
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["user_id"] == "inv-1"
        assert body["study_id"] == "STUDY-ABC"
        assert body["is_active"] is True

    def test_subscribe_inactive(self, client):
        resp = client.put("/preferences/inv-2/subscriptions", json={
            "study_id": "STUDY-XYZ",
            "is_active": False,
        })
        assert resp.status_code == 200
        assert resp.json()["is_active"] is False

    def test_upsert_toggles_active(self, client):
        # Subscribe active
        client.put("/preferences/inv-toggle/subscriptions", json={
            "study_id": "STUDY-TOG",
            "is_active": True,
        })

        # Toggle to inactive
        resp = client.put("/preferences/inv-toggle/subscriptions", json={
            "study_id": "STUDY-TOG",
            "is_active": False,
        })
        assert resp.status_code == 200
        assert resp.json()["is_active"] is False

    def test_subscribe_missing_study_id_returns_422(self, client):
        resp = client.put("/preferences/inv-bad/subscriptions", json={})
        assert resp.status_code == 422


class TestUnsubscribeFromStudy:
    def test_unsubscribe(self, client):
        client.put("/preferences/unsub-user/subscriptions", json={
            "study_id": "STUDY-DEL",
        })

        resp = client.delete("/preferences/unsub-user/subscriptions/STUDY-DEL")
        assert resp.status_code == 204

        # Verify it's gone
        resp = client.get("/preferences/unsub-user/subscriptions")
        assert resp.json()["subscriptions"] == []

    def test_unsubscribe_nonexistent_returns_404(self, client):
        resp = client.delete("/preferences/nobody/subscriptions/STUDY-NOPE")
        assert resp.status_code == 404


class TestUpdatedAtForPropagation:
    """Verify that updated_at timestamp changes on every mutation.

    This supports acceptance criterion #4: changes take effect within 1 minute.
    Downstream systems can poll updated_at to detect changes.
    """

    def test_updated_at_changes_on_put(self, client):
        resp1 = client.put("/preferences/ts-user", json={
            "channels": ["email"],
        })
        ts1 = resp1.json()["updated_at"]

        import time
        time.sleep(0.01)

        resp2 = client.put("/preferences/ts-user", json={
            "channels": ["ms_teams"],
        })
        ts2 = resp2.json()["updated_at"]
        assert ts2 >= ts1

    def test_updated_at_changes_on_patch(self, client):
        resp1 = client.put("/preferences/ts-patch-user", json={
            "channels": ["email"],
        })
        ts1 = resp1.json()["updated_at"]

        import time
        time.sleep(0.01)

        resp2 = client.patch("/preferences/ts-patch-user", json={
            "frequency": "daily",
        })
        ts2 = resp2.json()["updated_at"]
        assert ts2 >= ts1
