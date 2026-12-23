"""Notification tests use mocked SMTP and PostgreSQL connections."""
import os
import unittest
from unittest.mock import MagicMock, patch

import notify_series_requests as mail


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, DATABASE_URL="offline", NOTIFY_PASSWORD="offline",
                                    NOTIFY_RECEIVER="admin@example.invalid", NOTIFY_SENDER="sender@example.invalid"))
        self.conn = MagicMock()
        self.cur = self.conn.cursor.return_value.__enter__.return_value
        self.smtp = self.enterContext(patch.object(mail.smtplib, "SMTP_SSL"))
        self.server = self.smtp.return_value.__enter__.return_value
        self.enterContext(patch.object(mail, "connect_postgres", return_value=self.conn))
        self.args = self.enterContext(patch.object(mail, "parse_args")).return_value
        self.args.decision_request_id = None

    def test_admin_waits_then_checks_pending_and_marks_only_after_acceptance(self):
        events = []
        self.cur.execute.side_effect = lambda sql, *args: events.append(sql.split()[0])
        self.server.send_message.side_effect = lambda msg: events.append("SEND")
        self.conn.commit.side_effect = lambda: events.append("COMMIT")
        self.cur.description = [(name,) for name in
            ("id", "status", "actor", "target_series", "target_city", "proposed_series",
             "proposed_city", "note", "item_count")]
        self.cur.fetchall.side_effect = [[(1, "pending", "A", "S", "C", None, None, "", 2)], []]
        mail.main()
        self.assertEqual(events, ["SET", "SELECT", "SELECT", "SEND", "UPDATE", "COMMIT"])
        lock = self.cur.execute.call_args_list[1]
        self.assertIn("pg_advisory_xact_lock", lock.args[0])
        self.assertEqual(lock.args[1], ("admin",))
        self.smtp.assert_called_once_with("smtp.gmail.com", 465, timeout=30)
        mail.main()
        self.server.send_message.assert_called_once()

    def test_decision_failure_can_retry_without_marking_or_resending_in_same_run(self):
        self.args.decision_request_id = 42
        row = dict(id=42, status="applied", contact_email="user@example.invalid",
                   proposed_series=None, proposed_city=None, target_city="C", target_series="S")
        self.enterContext(patch.object(mail, "ensure_decision_notification_schema"))
        self.enterContext(patch.object(mail, "get_pending_decision_notification", return_value=row))
        self.server.send_message.side_effect = [TimeoutError(), None]
        with self.assertRaises(TimeoutError):
            mail.main()
        self.conn.commit.assert_not_called()
        self.conn.close.assert_called_once()
        self.assertEqual(self.cur.execute.call_args.args[1], ("decision:42",))
        mail.main()
        self.assertEqual(self.server.send_message.call_count, 2)
        self.assertIn("decision_notified_at = NOW()", self.cur.execute.call_args.args[0])
        self.conn.commit.assert_called_once()

    def test_commit_failure_does_not_retry_smtp_in_same_run(self):
        self.enterContext(patch.object(mail, "get_unnotified_requests", return_value=[{"id": 1}]))
        self.enterContext(patch.object(mail, "build_email_body", return_value="body"))
        self.conn.commit.side_effect = ConnectionError()
        with self.assertRaises(ConnectionError):
            mail.main()
        self.server.send_message.assert_called_once()
        self.conn.close.assert_called_once()
