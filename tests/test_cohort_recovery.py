"""Offline read failures, reruns and observation boundaries for cohort reports."""
import argparse
from datetime import date, timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

import psycopg2

import cohort_dashboard as dashboard
from cohort import metrics, queries


DAY = date(2024, 2, 29)


def connection():
    db = MagicMock()
    cursor = db.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = []
    cursor.fetchone.return_value = {"sample": 2}
    return db, cursor


class CohortRecovery(unittest.TestCase):
    def test_transient_connect_error(self):
        db, _ = connection()
        with patch.dict(os.environ, DATABASE_CONNECT_RETRIES="2"), patch("runtime_utils.time.sleep") as delay, \
                patch("psycopg2.connect", side_effect=[psycopg2.OperationalError("offline"), db]):
            self.assertEqual(dashboard.fetch_rows("offline", DAY, dashboard.DEFAULT_COHORT_START),
                             ([], {"sample": 2}))
        delay.assert_called_once()
        db.set_session.assert_called_once_with(readonly=True, isolation_level="REPEATABLE READ")
        db.close.assert_called_once()

    def test_session_failure_closes_before_query(self):
        db, _ = connection()
        db.set_session.side_effect = psycopg2.OperationalError("session")
        with patch.object(queries, "connect_postgres", return_value=db):
            with self.assertRaisesRegex(psycopg2.OperationalError, "session"):
                queries.fetch_rows("offline", DAY, dashboard.DEFAULT_COHORT_START)
        db.cursor.assert_not_called()
        db.close.assert_called_once()

    def test_failed_generation_then_clean_rerun(self):
        for stage in ("connect", "users", "quality", "analysis"):
            with self.subTest(stage=stage), TemporaryDirectory() as tmp:
                folder = Path(tmp)
                files = [folder / name for name in ("cohort-dashboard-data.json", "cohort-dashboard.html")]
                for file in files:
                    file.write_bytes(b"previous")
                args = argparse.Namespace(as_of=DAY, cohort_start=dashboard.DEFAULT_COHORT_START, output_dir=folder)
                failed, cursor = connection()
                recovered, _ = connection()
                error = psycopg2.OperationalError(stage)
                if stage == "users":
                    cursor.execute.side_effect = error
                elif stage == "quality":
                    cursor.execute.side_effect = [None, error]
                    cursor.fetchall.return_value = [{"partial": True}]
                attempts = [error if stage == "connect" else failed, recovered]
                with patch.multiple(dashboard, parse_args=lambda: args, setup_logging=lambda *_: None,
                                    require_env=lambda _: "offline", load_project_env=lambda: None), \
                        patch.dict(dashboard.fetch_rows.__globals__, connect_postgres=MagicMock(side_effect=attempts)):
                    analyze = dashboard.analyze_growth_and_onboarding
                    with patch.object(dashboard, "analyze_growth_and_onboarding",
                                      side_effect=error if stage == "analysis" else analyze):
                        with self.assertRaisesRegex(psycopg2.OperationalError, stage):
                            dashboard.main()
                    self.assertEqual([file.read_bytes() for file in files], [b"previous"] * 2)
                    self.assertEqual(failed.close.call_count, int(stage != "connect"))
                    dashboard.main()
                recovered.close.assert_called_once()
                report = json.loads(files[0].read_bytes())
                self.assertEqual(report["quality"], {"sample": 2})
                self.assertEqual(report["cohorts"], [])
                self.assertIn(b"<html", files[1].read_bytes())


class ObservationWindows(unittest.TestCase):
    def test_inclusive_cutoffs(self):
        for month, days in (("M1", 60), ("M2", 90), ("M3", 120), ("M6", 210), ("M12", 390)):
            with self.subTest(month=month):
                rows = [{"registration_date": DAY - timedelta(days=age), "active_" + month.lower(): True}
                        for age in (days, days - 1)]
                result = metrics.activity_metrics(rows + [{}], DAY, months=[month])
                self.assertEqual(result, {"eligible"+month: 1, "active"+month: 1, "active"+month+"Rate": 100.0})
                self.assertIsNone(metrics.activity_metrics([], DAY, months=[month])["active"+month+"Rate"])

    def test_legacy_fallback_only_when_missing(self):
        rows = [{"registration_date": date(2023, 1, 1), "active_d90": True, "active_m3": value}
                for value in (False, None)]
        self.assertEqual(metrics.activity_metrics(rows, DAY)["activeM3"], 0)
        result = metrics.activity_metrics(rows, DAY, months=["M3"], legacy=True, m3_label="D90",
                                          include_counts=False)
        self.assertEqual(result, {"eligibleD90": 2, "activeD90Rate": 50.0})
