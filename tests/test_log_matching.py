"""Offline contracts for event identity and legacy rows."""
import unittest

from crawl_logs import (
    deduplicate_logs_by_log_id, is_ftf_log_text, legacy_log_matches,
    normalize_log_id, select_storage_events,
)


def event(log_id, kind="Write note", date="2025-01-01", user="u"):
    return dict(LogID=log_id, GCCode="GC1", AccountGuid=user, LogType=kind,
                Visited=date, FavoritePointUsed=False, IsFTF=False)


class LogMatchingTests(unittest.TestCase):
    def test_distinct_same_day_non_singletons_survive(self):
        a, b = event(1), event(2)
        rows = deduplicate_logs_by_log_id([a, b, event("1")])
        self.assertEqual(select_storage_events(rows), [a, b])

    def test_singletons_use_date_then_id_per_account_and_type(self):
        rows = [event(1, "Found it"), event(2, "Found it"), event(3, "Found it", "2025-02-01"),
                event(4, "Found it", user="v"), event(5, "Attended"), event(6, "Attended")]
        for order in (rows, rows[::-1]):
            self.assertEqual({3, 4, 6}, {row["LogID"] for row in select_storage_events(order)})

    def test_missing_ids_rejected_and_normalized(self):
        self.assertIsNone(normalize_log_id(None))
        self.assertIsNone(normalize_log_id(0))
        self.assertEqual(12, normalize_log_id("12"))
        with self.assertRaises(ValueError):
            deduplicate_logs_by_log_id([event(None)])

    def test_legacy_match_ignores_rename_but_requires_date_flags_and_guid(self):
        old = dict(gc_code="GC1", user_guid="u", user_name="old", log_type="Found it",
                   visited="2025-01-01", favorite_point_used=False, is_ftf=False)
        new = dict(event(1, "Found it"), UserName="new")
        self.assertTrue(legacy_log_matches(old, new))
        for change in (dict(Visited="2025-01-02"), dict(IsFTF=True), dict(FavoritePointUsed=True),
                       dict(AccountGuid="v"), dict(LogType="Attended")):
            self.assertFalse(legacy_log_matches(old, new | change))

    def test_ftf_markers(self):
        self.assertTrue(is_ftf_log_text("Great find [FTF]"))
        self.assertTrue(is_ftf_log_text("Congrats (ftf)"))
        self.assertFalse(is_ftf_log_text("first to find"))
