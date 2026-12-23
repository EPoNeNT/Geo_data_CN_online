"""Offline fault injection at database transaction boundaries."""
import os
from collections import defaultdict
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import psycopg2

with patch.dict(os.environ, {
    "DATABASE_URL": "offline", "GEOCOOKIE_NONPREMIUM": "gspkauth=mock",
    "GEOCOOKIE_PREMIUM": "gspkauth=mock", "LOG_TO_FILE": "0",
}, clear=True), patch.object(Path, "exists", return_value=False):
    import crawl_logs as logs
    import crawl_archived_logs as archived
    import crawl_caches as caches


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.db = logs.DatabaseManager("offline")
        self.db.conn = Mock()
        self.db.cursor = Mock()
        self.db.smart_upsert_logs = Mock(return_value=(1, 0))
        self.db.reconnect = Mock(side_effect=self.reconnect)

    def reconnect(self):
        self.db.conn = Mock()
        self.db.cursor = Mock()

    def crawl(self, events=None):
        with patch.object(logs, "get_logbook_token", return_value="mock"), patch.object(
            logs, "fetch_logs_for_cache_result", return_value=([{"LogID": 1}] if events is None else events, True)
        ):
            return logs.crawl_cache_group(self.db, "nonpremium", [("GC1", 2)], "2026-01-01")

    def test_replays_logs_when_timestamp_write_disconnects(self):
        self.db.cursor.execute.side_effect = psycopg2.OperationalError()
        self.assertEqual(self.crawl()["logs_count"], 1)
        self.assertEqual(self.db.smart_upsert_logs.call_count, 2)
        self.db.cursor.execute.assert_called_once()
        self.db.conn.commit.assert_called_once()

    def test_unknown_commit_reconciles_again_before_returning(self):
        # First commit reached the server, but its acknowledgement was lost.
        del self.db.smart_upsert_logs
        self.db.conn.commit.side_effect = psycopg2.OperationalError()
        event = dict(LogID=1, GCCode="GC1", AccountGuid="guid", UserName="Alice",
                     Visited="2026-01-01", LogType="Found it")
        stored = dict(id=42, log_id=1, gc_code="GC1", user_guid="guid", user_name="Alice",
                      visited="2026-01-01", log_type="Found it")
        self.db.get_existing_logs_for_caches = Mock(side_effect=[[], [stored]])
        with patch("crawling.log_repository.execute_batch") as write:
            self.assertEqual(self.crawl([event])["logs_count"], 0)
        write.assert_called_once()
        self.assertEqual(self.db.get_existing_logs_for_caches.call_count, 2)
        self.db.cursor.execute.assert_called_once()
        self.db.conn.commit.assert_called_once()

    def test_empty_logbook_still_commits_timestamp(self):
        self.crawl([])
        self.db.smart_upsert_logs.assert_not_called()
        self.db.cursor.execute.assert_called_once()
        self.db.conn.commit.assert_called_once()

    def test_archive_checkpoints_only_after_successful_retry(self):
        state = {"completed": {}, "stats": {}}
        self.db.conn.commit.side_effect = psycopg2.OperationalError()
        with patch("crawling.archived_log_crawler.save_state") as save:
            save.side_effect = lambda *_: self.db.conn.commit.assert_called_once()
            archived.flush_batch(self.db, state, Path("unused"), [], ["GC1"], {"GC1": {}}, "2026-01-01")
        save.assert_called_once()
        self.assertEqual(state["stats"]["success"], 1)
        self.db.cursor.execute.assert_called_once()

    def test_cache_page_replays_earlier_chunks(self):
        db = caches.DatabaseManager("offline")
        db.conn, db.cursor, db.reconnect = Mock(), Mock(), Mock()
        rows = [defaultdict(lambda: None, code=f"GC{i}") for i in range(51)]
        with patch("crawling.cache_repository.execute_batch", side_effect=[
            None, psycopg2.OperationalError(), None, None
        ]) as write:
            caches.run_db_batch(db, lambda: db.upsert_caches_batch(rows))
        self.assertEqual([len(c.args[2]) for c in write.call_args_list], [50, 1, 50, 1])
        db.conn.commit.assert_called_once()

    def test_failed_archive_never_advances_checkpoint(self):
        self.db.reconnect.side_effect = None
        self.db.conn.commit.side_effect = psycopg2.InterfaceError()
        state = {"completed": {}, "stats": {}}
        with patch("crawling.archived_log_crawler.save_state") as save, self.assertRaises(psycopg2.InterfaceError):
            archived.flush_batch(self.db, state, Path("unused"), [], ["GC1"], {"GC1": {}}, "2026-01-01")
        save.assert_not_called()
        self.assertEqual(state["completed"], {})
        self.assertEqual(self.db.cursor.execute.call_count, 3)

    def test_status_retry_replays_all_rows(self):
        db = caches.DatabaseManager("offline")
        db.conn = Mock()
        db.cursor = Mock()
        db.reconnect = Mock()
        db.cursor.execute.side_effect = [None, psycopg2.OperationalError(), None, None]
        db.save_status_batch([("GC1", 2), ("GC2", 0)])
        self.assertEqual([call.args[1] for call in db.cursor.execute.call_args_list],
                         [(2, "GC1"), (0, "GC2")] * 2)
        db.conn.commit.assert_called_once()
