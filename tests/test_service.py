"""Tests for the audit trail service layer."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone

from src.audit.models import AuditLogEntry, NotificationEventType
from src.audit.schemas import AuditLogCreateRequest, AuditLogQueryParams
from src.audit.service import (
    create_audit_entry,
    export_csv,
    get_audit_entry_by_id,
    get_notification_timeline,
    purge_expired_records,
    get_retention_info,
    query_audit_entries,
    verify_integrity,
)


# ── Helpers ──────────────────────────────────────────────────────────────


def _make_request(**overrides) -> AuditLogCreateRequest:
    defaults = {
        "notification_id": "notif-svc-001",
        "event_type": NotificationEventType.CREATED,
        "user_id": "user-10",
        "timestamp": datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc),
        "detail": "Test detail",
        "notification_type": "safety_signal",
        "recipient": "monitor@pharma.example.com",
        "study_id": "STUDY-200",
    }
    defaults.update(overrides)
    return AuditLogCreateRequest(**defaults)


def _seed_entries(db_session, count=5, notification_id="notif-seed"):
    """Insert *count* entries spanning the full lifecycle."""
    events = list(NotificationEventType)
    entries = []
    for i in range(count):
        req = _make_request(
            notification_id=notification_id,
            event_type=events[i % len(events)],
            user_id=f"user-{i}",
            timestamp=datetime(2026, 1, 1 + i, 0, 0, 0, tzinfo=timezone.utc),
        )
        entries.append(create_audit_entry(db_session, req))
    return entries


# ── Tests ────────────────────────────────────────────────────────────────


class TestCreateAuditEntry:
    def test_basic_create(self, db_session):
        req = _make_request()
        entry = create_audit_entry(db_session, req)

        assert entry.id is not None
        assert entry.notification_id == "notif-svc-001"
        assert entry.event_type == NotificationEventType.CREATED
        assert entry.integrity_hash != ""

    def test_timestamp_defaults_to_now(self, db_session):
        req = _make_request(timestamp=None)
        entry = create_audit_entry(db_session, req)
        assert entry.timestamp is not None
        # Note: SQLite may strip tzinfo, but utc_timestamp always returns tz-aware
        assert entry.utc_timestamp.tzinfo is not None


class TestQueryAuditEntries:
    def test_pagination(self, db_session):
        _seed_entries(db_session, count=5)

        params = AuditLogQueryParams(page=1, page_size=2)
        entries, total = query_audit_entries(db_session, params)

        assert total == 5
        assert len(entries) == 2

    def test_filter_by_event_type(self, db_session):
        _seed_entries(db_session, count=5)

        params = AuditLogQueryParams(
            event_type=NotificationEventType.CREATED,
            page=1,
            page_size=50,
        )
        entries, total = query_audit_entries(db_session, params)

        assert total >= 1
        assert all(e.event_type == NotificationEventType.CREATED for e in entries)

    def test_filter_by_notification_id(self, db_session):
        _seed_entries(db_session, count=3, notification_id="notif-A")
        _seed_entries(db_session, count=2, notification_id="notif-B")

        params = AuditLogQueryParams(notification_id="notif-A", page=1, page_size=50)
        entries, total = query_audit_entries(db_session, params)

        assert total == 3
        assert all(e.notification_id == "notif-A" for e in entries)

    def test_filter_by_date_range(self, db_session):
        _seed_entries(db_session, count=5)

        params = AuditLogQueryParams(
            start_date=datetime(2026, 1, 2, tzinfo=timezone.utc),
            end_date=datetime(2026, 1, 4, tzinfo=timezone.utc),
            page=1,
            page_size=50,
        )
        entries, total = query_audit_entries(db_session, params)

        assert total == 3  # Jan 2, Jan 3, Jan 4

    def test_filter_by_user_id(self, db_session):
        _seed_entries(db_session, count=5)

        params = AuditLogQueryParams(user_id="user-0", page=1, page_size=50)
        entries, total = query_audit_entries(db_session, params)

        assert total == 1
        assert entries[0].user_id == "user-0"

    def test_filter_by_study_id(self, db_session):
        _seed_entries(db_session, count=3)

        params = AuditLogQueryParams(study_id="STUDY-200", page=1, page_size=50)
        entries, total = query_audit_entries(db_session, params)

        assert total == 3


class TestGetAuditEntryById:
    def test_existing_entry(self, db_session):
        req = _make_request()
        created = create_audit_entry(db_session, req)

        found = get_audit_entry_by_id(db_session, created.id)
        assert found is not None
        assert found.id == created.id

    def test_missing_entry(self, db_session):
        found = get_audit_entry_by_id(db_session, "does-not-exist")
        assert found is None


class TestNotificationTimeline:
    def test_returns_chronological_order(self, db_session):
        entries = _seed_entries(db_session, count=5, notification_id="notif-timeline")
        timeline = get_notification_timeline(db_session, "notif-timeline")

        assert len(timeline) == 5
        timestamps = [e.timestamp for e in timeline]
        assert timestamps == sorted(timestamps)

    def test_empty_timeline(self, db_session):
        timeline = get_notification_timeline(db_session, "notif-nonexistent")
        assert timeline == []


class TestVerifyIntegrity:
    def test_all_entries_valid(self, db_session):
        _seed_entries(db_session, count=3)

        result = verify_integrity(db_session)
        assert result["total_checked"] == 3
        assert result["valid_count"] == 3
        assert result["invalid_count"] == 0
        assert result["invalid_ids"] == []

    def test_detects_tampered_entry(self, db_session):
        _seed_entries(db_session, count=3)

        # Tamper with an entry at the database level
        entry = db_session.query(AuditLogEntry).first()
        entry.user_id = "tampered"
        db_session.flush()

        result = verify_integrity(db_session)
        assert result["invalid_count"] == 1
        assert entry.id in result["invalid_ids"]


class TestExportCSV:
    def test_csv_has_header_and_rows(self, db_session):
        _seed_entries(db_session, count=3)

        csv_str = export_csv(db_session)
        reader = csv.reader(io.StringIO(csv_str))
        rows = list(reader)

        assert rows[0] == [
            "id", "notification_id", "event_type", "user_id", "timestamp",
            "detail", "notification_type", "recipient", "study_id",
            "integrity_hash",
        ]
        assert len(rows) == 4  # header + 3 data rows

    def test_csv_empty_when_no_data(self, db_session):
        csv_str = export_csv(db_session)
        reader = csv.reader(io.StringIO(csv_str))
        rows = list(reader)

        assert len(rows) == 1  # header only

    def test_csv_respects_filters(self, db_session):
        _seed_entries(db_session, count=5, notification_id="notif-csv-A")
        _seed_entries(db_session, count=2, notification_id="notif-csv-B")

        params = AuditLogQueryParams(notification_id="notif-csv-B", page=1, page_size=50)
        csv_str = export_csv(db_session, params)
        reader = csv.reader(io.StringIO(csv_str))
        rows = list(reader)

        assert len(rows) == 3  # header + 2 data rows

    def test_csv_max_rows_limit(self, db_session):
        _seed_entries(db_session, count=5)

        csv_str = export_csv(db_session, max_rows=2)
        reader = csv.reader(io.StringIO(csv_str))
        rows = list(reader)

        assert len(rows) == 3  # header + 2 rows (capped)


class TestRetention:
    def test_retention_info(self, db_session):
        _seed_entries(db_session, count=3)

        info = get_retention_info(db_session, retention_years=7)
        assert info["retention_years"] == 7
        assert info["total_records"] == 3
        assert info["records_beyond_retention"] == 0  # all recent

    def test_purge_removes_old_records(self, db_session):
        # Create entries dated 8+ years ago
        for i in range(3):
            req = _make_request(
                notification_id=f"notif-old-{i}",
                timestamp=datetime(2017, 1, 1 + i, 0, 0, 0, tzinfo=timezone.utc),
            )
            create_audit_entry(db_session, req)

        # Create recent entries
        for i in range(2):
            req = _make_request(
                notification_id=f"notif-recent-{i}",
                timestamp=datetime(2026, 6, 1 + i, 0, 0, 0, tzinfo=timezone.utc),
            )
            create_audit_entry(db_session, req)

        total_before = db_session.query(AuditLogEntry).count()
        assert total_before == 5

        deleted = purge_expired_records(db_session, retention_years=7)
        assert deleted == 3

        total_after = db_session.query(AuditLogEntry).count()
        assert total_after == 2

    def test_purge_no_old_records(self, db_session):
        _seed_entries(db_session, count=3)

        deleted = purge_expired_records(db_session, retention_years=7)
        assert deleted == 0
