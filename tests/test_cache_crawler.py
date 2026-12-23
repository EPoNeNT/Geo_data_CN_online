"""Offline regression tests for map pagination, failed scans and status safeguards."""
import os
import unittest
from unittest.mock import Mock, call, patch

import psycopg2

import crawl_caches
from crawling import cache_api, cache_crawler, cache_status
from crawling.cache_parser import parse_coordinates
from runtime_utils import AuthenticationError

BOUNDS = (40, 110, 20, 125)
ITEM = dict(code="GC1", country="China", premiumOnly=True)


def page(total, *items):
    return {"pageProps": {"searchResults": {"results": list(items), "total": total}}}


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.db = Mock()
        self.db.get_existing_caches.return_value = {"GCOLD": {"cache_status": 0}}
        self.db.missing_coordinate_codes.return_value = []
        self.fetch = Mock()
        self.crawler = cache_crawler.CacheCrawler(self.db, self.fetch)
        self.sleep = self.enterContext(patch("time.sleep"))
        self.lookup = self.enterContext(patch.object(cache_api, "_extract_owner_guid_from_detail_page",
                                                     return_value="guid"))
        self.status = self.enterContext(patch.object(cache_status, "check_cache_status_via_detail_page",
                                                     return_value=2))

    def test_empty_page_retries_same_offset_without_losing_previous_total(self):
        self.enterContext(patch.object(cache_crawler, "PAGE_SIZE", 1))
        self.fetch.side_effect = [page(2, ITEM), page(0), None, page(0, ITEM)]
        self.crawler.run([("grid", BOUNDS)])
        self.assertEqual(self.fetch.call_args_list, [call(40, 125, 20, 110, i) for i in (0, 1, 1, 1)])
        self.db.upsert_caches_batch.assert_called_once()
        self.lookup.assert_called_once_with("GC1", True)
        self.db.save_status_batch.assert_called_once_with([("GCOLD", 2)])
        self.assertEqual(self.sleep.call_args_list.count(call(10)), 2)

    def test_later_grid_failure_closes_database_and_skips_reconciliation(self):
        self.fetch.side_effect = [page(1, ITEM)] + [None] * 4
        with patch.dict(os.environ, DATABASE_URL="offline", GEOCOOKIE_NONPREMIUM="gspkauth=mock"), \
                patch.object(crawl_caches, "DatabaseManager", return_value=self.db), \
                patch.object(crawl_caches, "setup_logging"), patch.object(cache_api, "configure_accounts"), \
                patch.object(crawl_caches, "safe_fetch", self.fetch), \
                patch.object(crawl_caches, "CRAWL_GRIDS", [("first", BOUNDS), ("second", BOUNDS)]), \
                self.assertRaisesRegex(RuntimeError, "second"):
            crawl_caches.run_crawler()
        self.assertEqual(self.fetch.call_count, 5)
        self.db.commit.assert_called_once()
        self.status.assert_not_called()
        self.db.missing_coordinate_codes.assert_not_called()
        self.db.close.assert_called_once()

    def test_over_limit_stops_before_page_write(self):
        self.fetch.return_value = page(10001, ITEM)
        with self.assertRaisesRegex(RuntimeError, "10001"):
            self.crawler.run([("grid", BOUNDS)])
        self.db.upsert_caches_batch.assert_not_called()
        self.status.assert_not_called()

    def test_retry_over_limit_stops_before_processing_or_reconciliation(self):
        self.fetch.side_effect = [page(0), page(10001, ITEM)]
        with self.assertRaisesRegex(RuntimeError, "10001"):
            self.crawler.run([("grid", BOUNDS), ("next", BOUNDS)])
        self.assertEqual(self.fetch.call_count, 2)
        self.lookup.assert_not_called()
        self.db.upsert_caches_batch.assert_not_called()
        self.db.commit.assert_not_called()
        self.status.assert_not_called()
        self.db.missing_coordinate_codes.assert_not_called()

    def test_empty_retry_reporting_over_limit_stops_immediately(self):
        self.fetch.side_effect = [None, page(0), page(10001), page(1, ITEM)]
        with self.assertRaisesRegex(RuntimeError, "10001"):
            self.crawler.read_page("grid", BOUNDS, 1000, 9000)
        self.assertEqual(self.fetch.call_count, 3)

    def test_retry_at_exact_limit_is_allowed(self):
        self.fetch.side_effect = [page(0), page(10000, ITEM)]
        self.assertEqual(self.crawler.read_page("grid", BOUNDS, 0, None), ([ITEM], 10000))

    def test_page_cap_without_total_aborts_before_status_changes(self):
        self.enterContext(patch.object(cache_crawler, "PAGE_SIZE", 1))
        self.fetch.return_value = page(None, ITEM)
        with self.assertRaisesRegex(RuntimeError, "分页上限"):
            self.crawler.run([("grid", BOUNDS)])
        self.assertEqual(self.fetch.call_count, 10)
        self.status.assert_not_called()

    def test_exhausted_commit_retries_do_not_repeat_http_or_check_missing(self):
        self.fetch.return_value = page(1, ITEM)
        self.db.commit.side_effect = psycopg2.OperationalError()
        with self.assertRaises(psycopg2.OperationalError):
            self.crawler.run([("grid", BOUNDS)])
        self.assertEqual(self.db.upsert_caches_batch.call_count, 3)
        self.assertEqual(self.db.reconnect.call_count, 2)
        self.lookup.assert_called_once()
        self.fetch.assert_called_once()
        self.status.assert_not_called()
        self.db.missing_coordinate_codes.assert_not_called()

    def test_auth_failure_does_not_trigger_empty_page_retry(self):
        self.fetch.side_effect = AuthenticationError("login")
        with self.assertRaises(AuthenticationError):
            self.crawler.run([("grid", BOUNDS)])
        self.fetch.assert_called_once()
        self.status.assert_not_called()

    def test_archive_guard_and_uncertain_status(self):
        existing = {str(i): {"cache_status": 0} for i in range(101)}
        cache_status.check_missing(self.db, existing, set(existing), [BOUNDS])
        self.status.assert_not_called()
        existing["0"].update(latitude=1, longitude=120)
        existing["1"]["cache_status"] = 404
        self.status.return_value = None
        cache_status.check_missing(self.db, existing, {"0", "1", "2"}, [BOUNDS])
        self.status.assert_called_once_with("2")
        self.db.save_status_batch.assert_not_called()

    def test_map_version_refresh_and_rate_limit(self):
        session = Mock()
        session.get.side_effect = [Mock(status_code=404), Mock(status_code=429),
                                   Mock(status_code=200, json=lambda: page(1, ITEM))]
        version = Mock(side_effect=["old", "new"])
        with patch.object(cache_api, "MAP_VERSION_OVERRIDE", None):
            data = cache_api.fetch_map_page(lambda _: session, version, *BOUNDS)
        self.assertEqual(data, page(1, ITEM))
        self.assertEqual(version.call_args_list, [call(), call(force_refresh=True)])
        self.assertIn("release-new", session.get.call_args.args[0])
        self.sleep.assert_called_once_with(60)

    def test_detail_parser_supports_legacy_coordinates(self):
        html = '<a href="/p/?guid=abc-123"></a><script>var lat=31.2, lng=120.5</script>'
        data = parse_coordinates(html)
        self.assertEqual(data["location"], {"latitude": 31.2, "longitude": 120.5})
        self.assertEqual(data["owner_guid"], "abc-123")
