"""Tests for audit log ORM models and integrity hashing."""

from __future__ import annotations

from datetime import datetime, timezone

from src.audit.models import AuditLogEntry, NotificationEventType


class TestAuditLogEntry:
    """Unit tests for the AuditLogEntry ORM model."""

    def test_create_entry_and_auto_hash(self, db_session):
        """Inserting an entry should auto-compute the integrity hash."""
        entry = AuditLogEntry(
            notification_id="notif-001",
            event_type=NotificationEventType.CREATED,
            user_id="user-42",
            timestamp=datetime(2026, 1, 15, 10, 0, 0, tzinfo=timezone.utc),
            detail="Notification created for enrollment milestone",
            notification_type="enrollment_threshold",
            recipient="investigator@site.example.com",
            study_id="STUDY-100",
        )
        db_session.add(entry)
        db_session.commit()
        db_session.refresh(entry)

        assert entry.id is not None
        assert len(entry.id) == 36  # UUID format
        assert entry.integrity_hash != ""
        assert len(entry.integrity_hash) == 64  # SHA-256 hex

    def test_integrity_hash_is_verifiable(self, db_session):
        """The stored hash should pass verification after round-tripping through the DB."""
        entry = AuditLogEntry(
            notification_id="notif-002",
            event_type=NotificationEventType.SENT,
            user_id="system",
            timestamp=datetime(2026, 1, 15, 10, 5, 0, tzinfo=timezone.utc),
        )
        db_session.add(entry)
        db_session.commit()
        db_session.refresh(entry)

        # Uses utc_timestamp property internally which handles SQLite tz-stripping
        assert entry.verify_integrity() is True

    def test_tampered_entry_fails_verification(self, db_session):
        """Modifying a field after insert should break the integrity check."""
        entry = AuditLogEntry(
            notification_id="notif-003",
            event_type=NotificationEventType.DELIVERED,
            user_id="user-99",
            timestamp=datetime(2026, 2, 1, 8, 0, 0, tzinfo=timezone.utc),
        )
        db_session.add(entry)
        db_session.commit()
        db_session.refresh(entry)

        # Tamper with the user_id directly
        entry.user_id = "tampered-user"
        assert entry.verify_integrity() is False

    def test_all_event_types(self, db_session):
        """All NotificationEventType values should be persistable."""
        for evt in NotificationEventType:
            entry = AuditLogEntry(
                notification_id=f"notif-{evt.value}",
                event_type=evt,
                user_id="user-1",
                timestamp=datetime(2026, 3, 1, 12, 0, 0, tzinfo=timezone.utc),
            )
            db_session.add(entry)

        db_session.commit()

        count = db_session.query(AuditLogEntry).count()
        assert count == len(NotificationEventType)

    def test_optional_fields_default_to_none(self, db_session):
        """Optional fields should default to None when not provided."""
        entry = AuditLogEntry(
            notification_id="notif-minimal",
            event_type=NotificationEventType.READ,
            user_id="user-1",
            timestamp=datetime(2026, 4, 1, 0, 0, 0, tzinfo=timezone.utc),
        )
        db_session.add(entry)
        db_session.commit()
        db_session.refresh(entry)

        assert entry.detail is None
        assert entry.notification_type is None
        assert entry.recipient is None
        assert entry.study_id is None
        # Integrity hash uses utc_timestamp which handles SQLite tz-stripping
        assert entry.verify_integrity() is True

    def test_repr(self, db_session):
        """__repr__ should return a readable string."""
        entry = AuditLogEntry(
            notification_id="notif-repr",
            event_type=NotificationEventType.ACKNOWLEDGED,
            user_id="user-repr",
            timestamp=datetime(2026, 5, 1, 0, 0, 0, tzinfo=timezone.utc),
        )
        db_session.add(entry)
        db_session.commit()
        db_session.refresh(entry)

        r = repr(entry)
        assert "AuditLogEntry" in r
        assert "notif-repr" in r
        assert "acknowledged" in r
