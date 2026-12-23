"""Offline regression tests for archived crawler resume and failure handling."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import crawl_archived_logs as archive
from crawl_archived_logs import filter_group, get_archived_caches, raise_for_failed_items


class ArchivedResumeTests(unittest.TestCase):
    def test_limit_advances_across_resume_and_account_group_filters(self):
        rows = [
            ("GC1", None, None, False),  # already completed
            ("GC2", None, None, True),   # not eligible in nonpremium mode
            ("GC3", None, None, False),
            ("GC4", None, None, False),
        ]
        premium, ordinary = filter_group(rows, "nonpremium", {"GC1"}, True, limit=1)
        self.assertEqual(premium, [])
        self.assertEqual(ordinary, [("GC3", None, None)])

    def test_limit_applies_after_eligibility_for_all_groups(self):
        rows = [
            ("GC1", None, None, False),
            ("GC2", None, None, True),
            ("GC3", None, None, False),
        ]
        premium, ordinary = filter_group(rows, "all", set(), True, limit=2)
        self.assertEqual(premium, [("GC2", None, None)])
        self.assertEqual(ordinary, [("GC1", None, None)])

    def test_archived_query_does_not_apply_limit_before_resume(self):

        class Cursor:
            query = ""
            params = None

            def execute(self, query, params):
                self.query, self.params = query, params

            def fetchall(self):
                return [("GC1", 1, 2, False)]

        class DB:
            cursor = Cursor()

        db = DB()
        get_archived_caches(db, skip_db_crawled=True, start_after="GC0")
        self.assertNotIn("LIMIT", db.cursor.query.upper())
        self.assertEqual(db.cursor.params, ["GC0"])

    def test_failed_items_produce_nonzero_exit(self):
        raise_for_failed_items(0)
        with self.assertRaises(SystemExit) as raised:
            raise_for_failed_items(1)
        self.assertEqual(raised.exception.code, 1)

    def test_failure_exit_occurs_after_final_state_save(self):
        events = []
        args = SimpleNamespace(state_file=Path("unused"), failed_file=Path("unused"), reset_state=False,
                               no_resume=False, skip_db_crawled=False, start_after=None, only="premium",
                               limit=None, dry_run=False)
        db = Mock()
        self.enterContext(patch.object(archive, "load_project_env", return_value=False))
        self.enterContext(patch.object(archive, "configure_crawler", return_value="offline"))
        self.enterContext(patch.object(archive, "parse_args", return_value=args))
        self.enterContext(patch.object(archive, "DatabaseManager", return_value=db))
        state = {"completed": {"GC1": {}, "GC2": {}}, "failed": {"GC1": {}}}
        self.enterContext(patch.object(archive, "load_state", return_value=state))
        rows = [("GC1", None, None, True), ("GC2", None, None, True)]
        self.enterContext(patch.object(archive, "get_archived_caches", return_value=rows))
        failed = dict(success_count=0, failed_count=1, logs_count=0, changed_caches={})
        group = self.enterContext(patch.object(archive, "crawl_group_resumable", return_value=failed))
        self.enterContext(patch.object(archive, "save_state", side_effect=lambda *_: events.append("save")))
        db.close.side_effect = lambda: events.append("closed")
        with self.assertRaises(SystemExit) as raised:
            archive.main()
        self.assertEqual(raised.exception.code, 1)
        self.assertEqual(group.call_args.args[2], [("GC1", None, None)])
        self.assertEqual(events, ["save", "closed"])


class ArchiveCollectionTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.args = SimpleNamespace(state_file=directory/"state.json", failed_file=directory/"failed.jsonl",
                                    cache_retries=2, retry_delay=0, batch_size=50)
        self.db = Mock()
        self.db.write_log_batch.return_value = (0, 0)
        self.db.get_existing_logs_for_caches.return_value = []
        self.state = archive.load_state(self.args.state_file, False)
        self.enterContext(patch.object(archive, "get_logbook_token", return_value="dummy"))
        self.fetch = self.enterContext(patch.object(archive, "fetch_logs_for_cache_result"))
        self.enterContext(patch("time.sleep"))

    def collect(self, *codes):
        return archive.crawl_group_resumable(self.db, "nonpremium", [(c, None, None) for c in codes],
                                             self.args, self.state, "2026-12-23")

    def test_incomplete_cache_does_not_write_or_advance_checkpoint_then_recovers(self):
        self.fetch.return_value = ([{"LogID": 1}], False)
        self.state["completed"]["GCPREV"] = {"logsFetched": 2}
        result = self.collect("GC1")
        self.assertEqual(result["failed_count"], 1)
        self.assertEqual(self.fetch.call_count, 2)
        self.db.write_log_batch.assert_not_called()
        self.db.commit.assert_not_called()
        saved = archive.load_state(self.args.state_file, False)
        self.assertEqual(saved["completed"], {"GCPREV": {"logsFetched": 2}})
        self.assertIn("incomplete_logs", saved["failed"]["GC1"]["error"])
        self.assertEqual(saved["failed"]["GC1"]["attempts"], 2)
        self.assertEqual(len(self.args.failed_file.read_text().splitlines()), 1)
        self.state = saved
        self.fetch.return_value = ([], True)
        self.collect("GC1")
        self.db.commit.assert_called_once()
        saved = archive.load_state(self.args.state_file, False)
        self.assertFalse(saved["failed"])
        self.assertEqual(saved["stats"]["failed"], 0)
        self.assertEqual(saved["completed"]["GC1"]["logsFetched"], 0)

    def test_retry_discards_partial_rows_before_success(self):
        self.fetch.side_effect = [([{"LogID": 1}], False), ([], True)]
        written = []
        self.db.write_log_batch.side_effect = lambda rows, codes, day: (written.extend(rows) or 0, 0)
        self.assertEqual(self.collect("GC1")["success_count"], 1)
        self.assertEqual(written, [])
        self.assertFalse(self.args.failed_file.exists())
        self.db.commit.assert_called_once()

    def test_auth_failure_flushes_only_prior_successes(self):
        self.fetch.side_effect = [([], True), archive.AuthenticationError("login")]
        with self.assertRaises(archive.AuthenticationError):
            self.collect("GC1", "GC2")
        saved = archive.load_state(self.args.state_file, False)
        self.assertEqual(set(saved["completed"]), {"GC1"})
        self.db.commit.assert_called_once()

    def test_commit_failure_keeps_failed_checkpoint_for_next_run(self):
        self.state["failed"]["GC1"] = {"attempts": 2}
        archive.save_state(self.args.state_file, self.state)
        self.fetch.return_value = ([], True)
        self.db.commit.side_effect = ValueError("write failed")
        with self.assertRaises(ValueError):
            self.collect("GC1")
        self.assertIn("GC1", self.state["failed"])
        self.assertEqual(archive.load_state(self.args.state_file, False), self.state)


if __name__ == "__main__":
    unittest.main()
