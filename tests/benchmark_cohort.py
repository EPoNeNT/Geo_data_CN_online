"""Compare the former history aggregation to the current query in one read-only snapshot."""
import argparse
from contextlib import closing
from pathlib import Path
from statistics import median
import sys

import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cohort_dashboard import DEFAULT_COHORT_START, build_cohort_query, require_env


OLD_HISTORY = """    first_engagement_cache_history AS (
      SELECT
        fel.guid,
        c.placed_date::date AS first_engagement_cache_placed_date,
        MAX(h.visited::date) FILTER (
          WHERE h.log_type = 'Found it'
            AND COALESCE(h.log_type, '') <> 'deleted'
            AND h.visited IS NOT NULL
            AND h.visited::date < fel.first_engagement_date
        ) AS first_engagement_cache_prior_found,
        COUNT(*) FILTER (
          WHERE h.log_type = 'Didn''t find it'
            AND COALESCE(h.log_type, '') <> 'deleted'
            AND h.visited IS NOT NULL
            AND h.visited::date >= fel.first_engagement_date - INTERVAL '90 days'
            AND h.visited::date < fel.first_engagement_date
        )::int AS first_engagement_cache_prior_dnf_90
      FROM first_engagement_locations fel
      JOIN caches c ON c.code = fel.first_engagement_cache
      LEFT JOIN logs h ON h.gc_code = fel.first_engagement_cache
      WHERE fel.first_engagement_cache_count = 1
      GROUP BY fel.guid, c.placed_date, fel.first_engagement_date
    )
"""


def queries():
    current = build_cohort_query()
    start = current.index("    prior_activity AS MATERIALIZED (")
    end = current.index("    SELECT\n      b.cohort_month", start)
    return current[:start] + OLD_HISTORY + current[end:], current


def run():
    statements = queries()
    with closing(psycopg2.connect(require_env("DATABASE_URL"), connect_timeout=10)) as db:
        db.set_session(readonly=True, isolation_level="REPEATABLE READ")
        with db.cursor() as cursor:
            cursor.execute("SELECT current_date, current_setting('transaction_read_only')")
            today, mode = cursor.fetchone()
            if mode != "on":
                raise RuntimeError("Read-only transaction required")
            cursor.execute("SET LOCAL statement_timeout='75s'")
            params = dict(as_of=today, cohort_start=DEFAULT_COHORT_START)
            timings = [[], []]
            for index in (0, 1, 1, 0, 0, 1):
                cursor.execute("EXPLAIN (ANALYZE, BUFFERS, TIMING OFF, FORMAT JSON) " +
                               statements[index], params)
                result = cursor.fetchone()[0][0]
                timings[index].append(result["Execution Time"])
                print(("old", "new")[index], timings[index][-1], "ms, temp blocks written:",
                      result["Plan"]["Temp Written Blocks"], flush=True)
            cursor.execute(statements[0], params)
            old_rows = cursor.fetchall()
            cursor.execute(statements[1], params)
            if old_rows != cursor.fetchall():
                raise AssertionError("Result rows differ")
            print(today, "identical rows:", len(old_rows), "median ms (old, new):", *map(median, timings))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--read-only-neon", action="store_true", required=True)
    parser.parse_args()
    try:
        run()
    except psycopg2.Error as error:
        sys.exit(f"{type(error).__name__}: {error.pgcode}")
