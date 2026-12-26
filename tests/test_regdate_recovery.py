"""Offline registration progress and replay tests."""
from datetime import date
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import psycopg2

import crawl_user_regdates as reg
from tests.test_regdate_http import FakeResponse, FakeSession


ARGS = SimpleNamespace(timeout=2, max_retries=2, batch_size=50, delay=0, dry_run=False,
                       limit=500, min_logs=10, missing_only=False)
ROW = {"guid": "g1", "user_name": "Test"}
READY = dict(ROW, fetch_status="ok", registration_date=date(2020, 1, 1))
PROFILE = '<span id="lblMemberSinceDate">Joined 2020-01-01</span>'
COUNTRY = '<span class="small">by Someone | GC123 | China</span>'


class Recovery(unittest.TestCase):
    def test_country_failure_retains_date_then_retries_only_country(self):
        session = FakeSession([FakeResponse(PROFILE), FakeResponse("unknown"), FakeResponse("unknown")])
        result, login = reg.collect_user(session, ROW, ARGS)
        self.assertFalse(login)
        self.assertEqual(result["registration_date"], "2020-01-01")
        self.assertEqual(result["fetch_status"], "ok")
        self.assertIsNone(result["reg_place"])
        session = FakeSession([FakeResponse(COUNTRY)])
        next_result, _ = reg.collect_user(session, result, ARGS)
        self.assertTrue(next_result["place_only"])
        self.assertEqual(next_result["reg_place"], "China")
        self.assertEqual(len(session.calls), 1)
        self.assertIn("nearest.aspx", session.calls[0][0])

    def test_explicit_zero_skips_nearest(self):
        session = FakeSession([FakeResponse(PROFILE + " profile-stats 0 finds")])
        self.assertEqual(reg.collect_user(session, ROW, ARGS)[0]["reg_place"], "no find record")

    def test_existing_place_preserved_when_repairing_registration(self):
        for place in ("private", "no find record", "China"):
            session = FakeSession([FakeResponse(PROFILE)])
            result, _ = reg.collect_user(session, dict(ROW, reg_place=place), ARGS)
            self.assertIsNone(result["reg_place"])
            self.assertEqual(len(session.calls), 1)

    def test_login_limit_flushes_progress_and_stops(self):
        session = FakeSession([FakeResponse(PROFILE), FakeResponse("Sign in to continue")])
        db = MagicMock()
        with patch.object(reg, "upsert_results", side_effect=lambda _, batch: saved.extend(batch)):
            saved = []
            with self.assertRaises(reg.RegistrationAuthError):
                reg.crawl_users(db, session, [ROW, READY], ARGS, 1)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["fetch_status"], "ok")
        self.assertIsNone(saved[0]["reg_place"])

    def test_profile_login_fails_even_below_stop_threshold(self):
        session = FakeSession([FakeResponse(status_code=401)])
        with patch.object(reg, "save_batch") as save:
            with self.assertRaises(reg.RegistrationAuthError):
                reg.crawl_users(MagicMock(), session, [ROW], ARGS, 20)
        save.assert_called_once()

    def test_transient_error_reuses_results_and_stops_after_three_attempts(self):
        for error, attempts in [(psycopg2.OperationalError, 3), (psycopg2.InterfaceError, 3),
                                (psycopg2.IntegrityError, 1)]:
            db = MagicMock()
            with patch.object(reg, "upsert_results", side_effect=error) as upsert:
                with self.assertRaises(error):
                    reg.save_batch(db, [READY])
            self.assertEqual(upsert.call_count, attempts)
            self.assertEqual(db.reconnect.call_count, attempts - 1)

    def test_no_auth_is_failure_only_when_work_is_pending(self):
        with patch.multiple(reg, parse_args=lambda: ARGS, setup_logging=lambda *_: None,
                            load_project_env=lambda: None, require_env=lambda _: "offline",
                            ensure_user_table=lambda _: None), patch.object(reg, "RegistrationDatabase") as db, \
                patch.object(reg, "build_authenticated_session", return_value=None) as auth, \
                patch.object(reg, "get_users_to_fetch", side_effect=[([], []), ([ROW], [])]):
            reg.main()
            auth.assert_not_called()
            with self.assertRaises(reg.RegistrationAuthError):
                reg.main()
            self.assertEqual(db.return_value.close.call_count, 2)
