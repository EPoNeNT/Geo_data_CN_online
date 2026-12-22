"""Check the dashboard's actual history CTE with integer calendar days in SQLite."""
from contextlib import closing
import sqlite3
import unittest

from cohort_dashboard import build_cohort_query


class CohortHistoryTests(unittest.TestCase):
    def test_counts_exclude_same_day_and_include_day_90(self):
        query = build_cohort_query()
        history = query[query.index("    prior_activity AS MATERIALIZED ("):
                        query.index("    SELECT\n      b.cohort_month")]
        history = history.replace("::date", "").replace("::int", "").replace("AS MATERIALIZED", "AS")
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript("""
                CREATE TABLE first_engagement_locations (
                    guid TEXT, first_engagement_cache TEXT, first_engagement_date INTEGER
                );
                CREATE TABLE caches (code TEXT, placed_date INTEGER);
                CREATE TABLE logs (gc_code TEXT, visited INTEGER, log_type TEXT);
                INSERT INTO caches VALUES ('A', 1), ('B', 2);
                INSERT INTO first_engagement_locations VALUES
                    ('u1','A',100), ('u2','A',101), ('u3','B',100), ('multi',NULL,100);
                INSERT INTO logs VALUES
                    ('A',3,'Found it'), ('A',100,'Found it'), ('A',101,'Found it'),
                    ('A',9,'Didn''t find it'), ('A',10,'Didn''t find it'),
                    ('A',99,'Didn''t find it'), ('A',100,'Didn''t find it'),
                    ('A',98,'Attended'), ('A',98,'deleted'), ('A',NULL,'Found it');
            """)
            rows = db.execute("WITH " + history + """
                SELECT guid, first_engagement_cache_placed_date,
                       first_engagement_cache_prior_found, first_engagement_cache_prior_dnf_90
                FROM first_engagement_cache_history ORDER BY guid
            """).fetchall()
        self.assertEqual(rows, [("u1", 1, 3, 2), ("u2", 1, 100, 2), ("u3", 2, None, 0)])
