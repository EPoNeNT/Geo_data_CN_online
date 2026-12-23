"""Offline checks for startup isolation and database resource ownership."""
import importlib
import logging
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import psycopg2
from psycopg2.extras import RealDictCursor

import crawl_caches
import crawl_logs
import generate_data
import runtime_utils as runtime


class StartupTests(unittest.TestCase):
    def test_imports_do_not_validate_secrets_or_configure_process(self):
        modules = ("crawl_caches", "crawl_logs", "crawl_archived_logs", "generate_data",
                   "assign_cities", "cohort_dashboard", "crawl_user_regdates", "notify_series_requests")
        with patch.dict(sys.modules), patch.dict(os.environ, {}, clear=True), \
                patch.object(logging, "basicConfig") as config, \
                patch.object(runtime, "load_project_env") as load, \
                patch.object(runtime, "create_geocaching_session") as session, \
                patch("psycopg2.connect") as connect:
            for name in modules:
                sys.modules.pop(name, None)
            for name in modules:
                importlib.import_module(name)
            for method in (config, load, session, connect):
                method.assert_not_called()

    def test_local_file_preserves_process_values_and_cookie_format(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"DATABASE_URL": "existing"}, clear=True):
            path = Path(tmp) / ".env"
            path.write_text('# local\nDATABASE_URL=file\nGEOCACHING_COOKIE="gspkauth=a=b; other=1"\n',
                            encoding="utf-8-sig")
            with patch.object(runtime, "__file__", str(Path(tmp) / "runtime_utils.py")):
                self.assertTrue(runtime.load_project_env(literal=True))
            self.assertEqual(runtime.require_env("DATABASE_URL"), "existing")
            self.assertEqual(runtime.require_cookie("GEOCACHING_COOKIE"), "gspkauth=a=b")

    def test_log_startup_refreshes_profiles_and_limits_legacy_fallback(self):
        with patch.dict(os.environ, {"DATABASE_URL": "db", "GEOCACHING_COOKIE": "gspkauth=basic",
                                     "LOGBOOK_MAX_PAGES": "23"}, clear=True), \
                patch.object(crawl_logs, "setup_logging"), \
                patch.object(crawl_logs, "NONPREMIUM_COOKIE"), patch.object(crawl_logs, "PREMIUM_COOKIE"), \
                patch.object(crawl_logs, "MAX_LOGBOOK_PAGES"), \
                patch.dict(crawl_logs.PROFILES["premium"]), patch.dict(crawl_logs.PROFILES["nonpremium"]):
            with self.assertRaisesRegex(RuntimeError, "GEOCOOKIE_PREMIUM"):
                crawl_logs.configure_crawler()
            self.assertEqual(crawl_logs.configure_crawler(legacy_premium=True), "db")
            self.assertEqual(crawl_logs.PROFILES["premium"]["COOKIES"], "gspkauth=basic")
            os.environ["GEOCOOKIE_PREMIUM"] = "gspkauth=paid"
            crawl_logs.configure_crawler()
            self.assertEqual(crawl_logs.PROFILES["premium"]["COOKIES"], "gspkauth=paid")
            self.assertEqual(crawl_logs.PROFILES["nonpremium"]["COOKIES"], "gspkauth=basic")
            self.assertEqual(crawl_logs.MAX_LOGBOOK_PAGES, 23)
            with patch.object(crawl_logs, "_cookie_sessions", {}), \
                    patch.object(crawl_logs, "create_geocaching_session", side_effect=[Mock(), Mock()]) as create:
                self.assertIs(crawl_logs.session, crawl_logs.get_session_for_cookie("gspkauth=basic"))
                self.assertIsNot(crawl_logs.session, crawl_logs.get_session_for_cookie("gspkauth=paid"))
                self.assertEqual([c.kwargs["profile"] for c in create.call_args_list], ["nonpremium", "premium"])

    def test_required_settings_checked_before_connect(self):
        with patch.dict(os.environ, {}, clear=True), patch("psycopg2.connect") as connect:
            for module, entry in ((crawl_caches, crawl_caches.run_crawler),
                                  (crawl_logs, crawl_logs.run_logs_crawler),
                                  (generate_data, generate_data.main)):
                with patch.object(module, "setup_logging"), self.assertRaisesRegex(RuntimeError, "DATABASE_URL"):
                    entry()
            connect.assert_not_called()


class ConnectionTests(unittest.TestCase):
    def test_setup_failure_closes_partial_connection_and_preserves_error(self):
        for cls in (crawl_logs.DatabaseManager, crawl_caches.DatabaseManager, generate_data.DataGenerator):
            db = cls("offline")
            conn = Mock()
            conn.cursor.side_effect = ValueError("cursor failed")
            with patch("psycopg2.connect", return_value=conn), self.assertRaisesRegex(ValueError, "cursor failed"):
                db.connect()
            db.close()
            conn.close.assert_called_once()
            self.assertIsNone(db.conn)
            self.assertIsNone(db.cursor)

    def test_schema_failure_with_broken_cursor_and_repeated_close(self):
        db = crawl_logs.DatabaseManager("offline")
        conn = Mock()
        cur = conn.cursor.return_value
        cur.execute.side_effect = ValueError("schema failed")
        cur.close.side_effect = psycopg2.InterfaceError("closed")
        with patch("psycopg2.connect", return_value=conn), self.assertLogs(level="WARNING"), \
                self.assertRaisesRegex(ValueError, "schema failed"):
            db.connect()
        db.close()
        cur.close.assert_called_once()
        conn.close.assert_called_once()
        conn.commit.assert_not_called()

    def test_reconnect_repeats_schema_setup_and_keeps_options(self):
        db = crawl_logs.DatabaseManager("offline")
        first, second = Mock(), Mock()
        with patch("psycopg2.connect", side_effect=[first, second]) as connect, \
                patch.dict(os.environ, DATABASE_CONNECT_TIMEOUT="21"):
            db.connect()
            db.reconnect()
            db.close()
        self.assertEqual(connect.call_count, 2)
        for call in connect.call_args_list:
            self.assertEqual(call.kwargs, dict(connect_timeout=21, **runtime.POSTGRES_KEEPALIVES))
        for conn in (first, second):
            conn.commit.assert_called_once()
            conn.cursor.return_value.close.assert_called_once()
            conn.close.assert_called_once()

    def test_stale_generator_retains_dict_cursor(self):
        db = generate_data.DataGenerator("offline")
        stale = db.conn = Mock(closed=False)
        db.cursor = Mock()
        db.cursor.execute.side_effect = psycopg2.InterfaceError()
        with patch("psycopg2.connect") as connect, self.assertLogs(level="WARNING"):
            db.ensure_live_connection()
        self.assertIs(connect.call_args.kwargs["cursor_factory"], RealDictCursor)
        stale.close.assert_called_once()
        self.assertIs(db.conn, connect.return_value)
        db.close()

    def test_read_retries_only_connection_failures(self):
        db = crawl_caches.DatabaseManager("offline")
        db.cursor = Mock()
        db.cursor.execute.side_effect = [psycopg2.InterfaceError(), None, psycopg2.IntegrityError()]
        db.cursor.fetchall.return_value = [("GC1", 2)]
        with patch.object(db, "reconnect") as reconnect, self.assertLogs(level="WARNING"):
            self.assertEqual(db.get_cache_statuses_batch(["GC1"]), {"GC1": 2})
            with self.assertRaises(psycopg2.IntegrityError):
                db.get_cache_statuses_batch(["GC1"])
            reconnect.assert_called_once()

    def test_connection_retry_backoff_is_capped(self):
        with patch.dict(os.environ, DATABASE_CONNECT_RETRIES="3", DATABASE_CONNECT_RETRY_DELAY_SECONDS="2",
                        DATABASE_CONNECT_RETRY_MAX_DELAY_SECONDS="3"), \
                patch("psycopg2.connect", side_effect=psycopg2.OperationalError()) as connect, \
                patch.object(runtime.time, "sleep") as sleep, self.assertRaises(psycopg2.OperationalError):
            runtime.connect_postgres("offline")
        self.assertEqual(connect.call_count, 3)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [2, 3])
