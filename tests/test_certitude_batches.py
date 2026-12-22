"""Fault injection for write batches and many-to-many audit links."""
import json
import unittest
from unittest.mock import MagicMock, Mock, patch

import psycopg2

from certitude_store import CertitudeStore
from crawl_certitude import _index_audit_links, _save_audit_link_result


class StoreBatchTests(unittest.TestCase):
    def test_multiple_checkers_and_checkpoint_commit_once(self):
        conn = MagicMock(closed=False)
        store = CertitudeStore(conn)
        with patch("certitude_store.execute_batch") as bulk:
            with store.batch():
                for cid in ("A", "B", "C"):
                    store.save_checker({"checkerId": cid})
                store.save_activity_scan("region", {"page": 2})
                conn.cursor.assert_not_called()
            bulk.assert_called_once()
            self.assertEqual([p[0] for p in bulk.call_args.args[2]], ["A", "B", "C"])
        self.assertIn("activity_scans", conn.cursor().execute.call_args.args[0])
        conn.commit.assert_called_once()

    def test_invalid_record_discards_entire_buffer(self):
        conn = MagicMock()
        store = CertitudeStore(conn)
        with self.assertRaises(ValueError), store.batch():
            store.save_checker({"checkerId": "A"})
            store.save_activity_scan("region", [])
        conn.cursor.assert_not_called()
        store.save_activity_scan("region", {})
        conn.cursor().execute.assert_called_once()

    def test_checkpoint_failure_rolls_back_page(self):
        conn = MagicMock(closed=False)
        store = CertitudeStore(conn)
        conn.cursor().execute.side_effect = [None, psycopg2.IntegrityError()]
        with self.assertRaises(psycopg2.IntegrityError), store.batch():
            store.save_checker({"checkerId": "A"})
            store.save_activity_scan("region", {"page": 2})
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()

    def test_disconnect_replays_frozen_parameters_including_checkpoint(self):
        for stage in ("checkpoint", "commit"):
            with self.subTest(stage=stage):
                first, second = MagicMock(), MagicMock()
                if stage == "checkpoint":
                    first.cursor().execute.side_effect = [None, psycopg2.InterfaceError()]
                else:
                    first.commit.side_effect = psycopg2.OperationalError()
                store = CertitudeStore(first, lambda: second)
                audit = {"status": "linked"}
                with store.batch():
                    store.save_usage_audit("GC1", audit)
                    audit["status"] = "later"
                    store.save_activity_scan("test", {"attempted": 1})
                self.assertEqual(first.cursor().execute.call_args_list, second.cursor().execute.call_args_list)
                self.assertEqual(second.cursor().execute.call_count, 2)
                saved = json.loads(second.cursor().execute.call_args_list[0].args[1][1])
                self.assertEqual(saved["usageAudit"]["status"], "linked")
                first.close.assert_called_once()
                second.commit.assert_called_once()

    def test_shared_and_repeated_links_write_each_matching_cache_once(self):
        audits = {"A": {"links": [{"sourceUrl": "x"}, {"sourceUrl": "x"}, {"sourceUrl": "y"}]},
                  "B": {"links": [{"sourceUrl": "x"}]}, "C": {"links": []}}
        store = Mock()
        index = _index_audit_links(audits)
        _save_audit_link_result(store, index, "x", "now", checker={"checkerId": "a"})
        self.assertEqual([call.args[0] for call in store.save_usage_audit.call_args_list], ["A", "B"])
        self.assertEqual([row.get("checkerId") for row in audits["A"]["links"]], ["a", "a", None])
        _save_audit_link_result(store, index, "y", "later", error="timeout")
        self.assertEqual(audits["A"]["links"][2]["errorCode"], "timeout")
        self.assertEqual(audits["A"]["links"][0]["checkerId"], "a")
        _save_audit_link_result(store, index, "missing", "later")
        self.assertEqual(store.save_usage_audit.call_count, 3)
