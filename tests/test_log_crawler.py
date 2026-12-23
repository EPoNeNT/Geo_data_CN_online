"""Account routing, partial logbook protection and ordinary crawler retries."""
import unittest
from unittest.mock import Mock, call, patch

import crawl_logs as logs
from crawling import log_crawler


class LogCrawlerTests(unittest.TestCase):
    def setUp(self):
        self.db = Mock()
        self.db.write_log_batch.return_value = (0, 0)
        self.token = self.enterContext(patch.object(logs, "get_logbook_token", return_value="dummy"))
        self.fetch = self.enterContext(patch.object(logs, "fetch_logs_for_cache_result"))
        self.enterContext(patch("time.sleep"))
        self.writes = []

        def write(rows, codes, day):
            self.writes.append((list(rows), list(codes), day))
            return len(rows), 0

        self.db.write_log_batch.side_effect = write

    def collect(self, *codes):
        return logs.crawl_cache_group(self.db, "nonpremium", [(c, 2) for c in codes], "2026-12-23")

    def test_only_complete_caches_enter_batch(self):
        self.fetch.side_effect = [([{"LogID": 1}], False), ([{"LogID": 2}], False),
                                  ([], True), ([{"LogID": 3}], True)]
        stats = self.collect("GC1", "GC2", "GC3")
        self.assertEqual(self.writes, [([{"LogID": 3}], ["GC2", "GC3"], "2026-12-23")])
        self.assertEqual(stats["failed_caches"][0]["reason"], "incomplete_logs")
        self.assertEqual(stats["success_count"], 1)

    def test_batch_threshold_keeps_complete_logbooks_together(self):
        self.enterContext(patch.object(log_crawler, "LOG_UPLOAD_THRESHOLD", 2))
        self.fetch.side_effect = [([1], True), ([2, 3], True), ([4], True)]
        self.assertEqual(self.collect("GC1", "GC2", "GC3")["logs_count"], 4)
        self.assertEqual([rows for rows, _, _ in self.writes], [[1, 2, 3], [4]])
        self.assertEqual(self.db.commit.call_count, 2)

    def test_five_consecutive_guest_pages_abort_after_bounded_retries(self):
        self.token.side_effect = logs.AuthenticationError("public logbook page returned")
        with self.assertRaisesRegex(logs.AuthenticationError, "GEOCOOKIE_NONPREMIUM"):
            self.collect("GC1", "GC2", "GC3", "GC4", "GC5", "GC6")
        self.assertEqual(self.token.call_count, 15)
        self.fetch.assert_not_called()
        self.db.commit.assert_not_called()

    def test_valid_token_resets_missing_token_counter(self):
        self.token.side_effect = [None] * 4 + ["ok"] + [None] * 4
        self.fetch.return_value = ([], True)
        stats = self.collect(*(f"GC{i}" for i in range(9)))
        self.assertEqual(len(stats["failed_caches"]), 8)
        self.assertEqual(self.writes, [([], ["GC4"], "2026-12-23")])

    def test_radius_scope_and_account_order(self):
        self.db.get_all_caches_to_crawl.return_value = [
            ("GC1", 30, 120, False, 2), ("GC2", 30, 120, True, 6),
            ("GCFAR", 40, 120, False, 2), ("GCUNKNOWN", None, None, True, 2),
        ]
        self.fetch.return_value = ([], True)
        with patch.dict(logs.PROFILES["premium"], COOKIES="premium-test"), \
                patch.dict(logs.PROFILES["nonpremium"], COOKIES="ordinary-test"):
            log_crawler.run_groups(self.db, logs.crawl_cache_group, False, False, False, 30, 120, 10)
        self.db.get_all_caches_to_crawl.assert_called_once_with(
            full=True, include_archived=True, missing_log_id_only=False)
        self.assertEqual(self.token.call_args_list, [call("GC2", "premium-test"), call("GC1", "ordinary-test")])
        self.assertEqual([codes for _, codes, _ in self.writes], [["GC2"], ["GC1"]])
