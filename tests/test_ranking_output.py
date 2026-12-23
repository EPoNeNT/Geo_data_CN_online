"""Rank output contracts shared by player, city, event, newbie and cache reports."""
import os
import unittest
from unittest.mock import patch

with patch.dict(os.environ, DATABASE_URL="offline", LOG_TO_FILE="0"):
    from generate_data import DataGenerator


class RankingOutputTests(unittest.TestCase):
    def setUp(self):
        self.g = DataGenerator("offline")

    def test_caps_for_large_ties_across_all_reports(self):
        rows = [dict(name=f"user{i:03}", score=1, code=f"GC{i:03}", owner="owner",
                     geocache_type=2, subtitle="Taiwan") for i in reversed(range(130))]
        self.g._player_rows = self.g._newbie_rows = self.g._event_rows = self.g._cache_rows = lambda *args: rows
        player = self.g.generate_rankings(["finds"], ["all"], limit=50)["finds"]["all"]
        city = self.g.generate_rankings(["finds"], ["all"], is_city_ranking=True)["finds"]["all"]
        newbie = self.g.generate_newbie_rankings()["finds"]
        event = self.g.generate_event_rankings()["hosts"]
        cache = self.g.generate_cache_rankings(["logs"], ["all"])["logs"]["all"]
        for board in (player, city, newbie, event, cache):
            expected = 60 if board is city else 100
            self.assertEqual([r["name"] for r in board], [f"user{i:03}" for i in range(expected)])
            self.assertTrue(all((r["rank"], r["trend"], r["trendDelta"]) == (1, "flat", 0) for r in board))
        self.assertEqual(city[0]["subtitle"], "台湾")
        self.assertEqual(cache[0]["code"], "GC000")
        self.assertEqual(cache[0]["owner"], "owner")

    def test_cutoff_ties_and_trends(self):
        current = [dict(name=name, score=n) for name, n in zip("abcdef", (9, 7, 7, 6, 0, None))]
        previous = [dict(name=name, score=n) for name, n in zip("bcda", (9, 0, 8, 7))]
        board = self.g.format_ranked_rows_with_previous_period(current, previous, 2)
        self.assertEqual([(r["name"], r["rank"], r["trend"], r["trendDelta"]) for r in board],
                         [("a", 1, "up", 2), ("b", 2, "down", 1), ("c", 2, "up", None)])
        board = self.g.format_ranked_rows_without_trend_period(current, 50)
        self.assertEqual([r["rank"] for r in board], [1, 2, 2, 4])
        self.assertEqual(self.g.format_ranked_rows_without_trend_period(current, 0), [])

    def test_zero_previous_count_defaults_differ(self):
        self.g._player_rows = self.g._newbie_rows = self.g._event_rows = self.g._cache_rows = lambda *args: []
        self.assertEqual(self.g.generate_ranking_stats(["finds"], ["all"])["finds"]["all"]["playerCountGrowthPct"], 0)
        for stats in (self.g.generate_newbie_ranking_stats()["finds"],
                      self.g.generate_event_ranking_stats()["hosts"],
                      self.g.generate_cache_ranking_stats(["logs"], ["all"])["logs"]["all"]):
            self.assertEqual(stats, {"playerCount": 0, "playerCountGrowthPct": None})
