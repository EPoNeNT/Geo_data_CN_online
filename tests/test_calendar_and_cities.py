"""Exercise production calendar and city SQL with offline SQLite fixtures."""
from collections import defaultdict
import os
import re
import sqlite3
import unittest
from unittest.mock import Mock, patch

with patch.dict(os.environ, {
    "DATABASE_URL": "offline", "GEOCOOKIE_NONPREMIUM": "gspkauth=test", "LOG_TO_FILE": "0",
}), patch.dict("sys.modules", {"dotenv": None}):
    import assign_cities
    import crawl_caches
    import generate_data


class CalendarTests(unittest.TestCase):
    def test_calendar_cutoff(self):
        generator = generate_data.DataGenerator("offline")
        generator.execute_query = Mock(return_value=[])
        generator.generate_yearly_trend()
        sql = generator.execute_query.call_args.args[0]
        predicate = sql.split("AS total,", 1)[1].split(")::int AS ytd_cache", 1)[0].split("WHERE", 1)[1]
        # Translate PostgreSQL EXTRACT only, leaving the production comparison intact.
        predicate = re.sub(
            r"EXTRACT\((MONTH|DAY) FROM (placed_date|CURRENT_DATE)\)",
            lambda m: "strftime('%s', %s)" % ("%m" if m[1] == "MONTH" else "%d", m[2]),
            predicate,
        ).replace("CURRENT_DATE", ":today")
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        for today, placed, expected in [
            ("2026-04-14", "2024-04-14", 1), ("2026-04-14", "2024-04-15", 0),
            ("2024-04-14", "2023-04-15", 0), ("2024-02-29", "2023-02-28", 1),
            ("2024-02-29", "2023-03-01", 0), ("2024-02-29", "2020-02-29", 1),
            ("2025-02-28", "2024-02-29", 0), ("2025-12-31", "2024-12-31", 1),
        ]:
            with self.subTest(today=today, placed=placed):
                actual = conn.execute(f"SELECT {predicate} FROM (SELECT :placed AS placed_date)",
                                      dict(today=today, placed=placed)).fetchone()[0]
                self.assertEqual(actual, expected)


class CityTests(unittest.TestCase):
    def setUp(self):
        self.db = crawl_caches.DatabaseManager("offline")
        self.db.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.db.conn.close)
        self.db.cursor = self.db.conn.cursor()
        self.db.cursor.execute("""CREATE TABLE caches (
            id, name, code UNIQUE, premium_only, favorite_points, geocache_type, container_type,
            difficulty, terrain, cache_status, latitude, longitude, details_url, placed_date,
            owner_username, last_found_date, trackable_count, region, country, attributes,
            owner_guid, city)""")
        self.db.cursor.execute("""INSERT INTO caches(code, latitude, longitude, country, city)
                                  VALUES ('GC1', 31, 120, 'China', 'old')""")
        batch = patch("crawling.cache_repository.execute_batch", side_effect=lambda cursor, sql, rows, **kw:
                             cursor.executemany(sql.replace("%s", "?"), rows))
        batch.start()
        self.addCleanup(batch.stop)

    def city(self):
        return self.db.cursor.execute("SELECT city FROM caches WHERE code='GC1'").fetchone()[0]

    def test_location_changes_invalidate_city_but_metadata_does_not(self):
        for change in (dict(name="renamed"), dict(latitude=32), dict(longitude=121),
                       dict(country="Hong Kong")):
            with self.subTest(change=change):
                self.db.cursor.execute("UPDATE caches SET city='old', latitude=31, longitude=120, country='China'")
                row = defaultdict(lambda: None, code="GC1", latitude=31, longitude=120, country="China")
                row.update(change)
                self.db.upsert_cache(row)
                self.assertEqual(self.city(), "old" if "name" in change else None)

    def test_coordinate_backfill_invalidates_old_city(self):
        self.db.cursor.execute("UPDATE caches SET latitude=NULL")
        detail = {"location": {"latitude": 32, "longitude": 120}}
        with patch("crawling.cache_api._fetch_detail_page_jsonld", return_value=detail), patch.object(
            crawl_caches.time, "sleep"
        ):
            crawl_caches.backfill_missing_coordinates(self.db)
        self.assertIsNone(self.city())

    def test_assignment_skips_already_assigned_rows(self):
        # Stand in for the PostGIS lookup while retaining the real update conditions.
        sql = assign_cities.CITY_UPDATE_SQL
        sql = sql[:sql.index("ELSE (")] + "ELSE 'new' " + sql[sql.index("END\nWHERE"):]
        self.db.cursor.execute("UPDATE caches SET country='Taiwan'")
        self.assertEqual(self.db.cursor.execute(sql).rowcount, 0)
        self.db.cursor.execute("UPDATE caches SET city=NULL")
        self.assertEqual(self.db.cursor.execute(sql).rowcount, 1)
        self.assertEqual(self.city(), "new")
        self.assertEqual(self.db.cursor.execute(sql).rowcount, 0)
