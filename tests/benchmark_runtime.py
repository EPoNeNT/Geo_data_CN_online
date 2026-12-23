"""Compare trusted crawler sources against a temporary loopback PostgreSQL cluster."""
import argparse
from contextlib import closing
import importlib
import logging
import os
from pathlib import Path
from statistics import median
import sys
from time import perf_counter
from unittest.mock import patch

import pandas  # Load native extensions once before isolating crawler imports.
import psycopg2
from psycopg2.extensions import make_dsn

from benchmark_certitude import local_cluster

ROOT = Path(__file__).resolve().parents[1]
CODES = [f"GC{i:04}" for i in range(100)]
EVENTS = [dict(LogID=i + 1, GCCode=CODES[i % 100], AccountGuid=f"id{i}",
               UserName=f"user{i}", Visited="2026-01-01", LogType="Found it")
          for i in range(1000)]


def load_version(folder):
    names = ("runtime_utils", "crawl_caches", "crawl_logs")
    with patch.object(sys, "path", [str(folder), *sys.path]), patch.dict(sys.modules), patch.dict(
        os.environ, DATABASE_URL="offline", GEOCOOKIE_NONPREMIUM="gspkauth=test",
        GEOCOOKIE_PREMIUM="gspkauth=test2", LOG_TO_FILE="0", GEOCACHING_COOKIE="",
        GEOCACHING_COOKIE_STATE_KEY="",
    ):
        for name in names:
            sys.modules.pop(name, None)
        modules = [importlib.import_module(name) for name in names]
        for module in modules:
            if Path(module.__file__).resolve().parent != folder:
                raise ValueError(f"Missing reference module: {module.__name__}")
        return modules


def run(conn, version, fault):
    runtime, caches, logs = version
    with conn.cursor() as cur:
        cur.execute("TRUNCATE caches, logs RESTART IDENTITY")
        cur.execute("INSERT INTO caches(code) SELECT unnest(%s::text[])", (CODES,))
    conn.commit()
    info = conn.info
    dsn = make_dsn(host="127.0.0.1", port=info.port, dbname=info.dbname,
                   user=info.user, password=info.password)
    started = perf_counter()
    with closing(caches.DatabaseManager(dsn)) as cache, closing(logs.DatabaseManager(dsn)) as db:
        cache.connect()
        db.connect()
        cache.save_status_batch([(code, 2) for code in CODES])
        original = db.commit
        attempts = 0

        def commit():
            nonlocal attempts
            attempts += 1
            if attempts == 1 and fault == "before_commit":
                db.conn.close()
                raise psycopg2.InterfaceError("simulated disconnect")
            original()
            if attempts == 1 and fault == "after_commit":
                db.conn.close()
                raise psycopg2.OperationalError("simulated lost reply")

        db.commit = commit
        runtime.run_db_batch(db, lambda: db.write_log_batch(EVENTS, CODES, "2026-01-02"))
    elapsed = (perf_counter() - started) * 1000
    with conn.cursor() as cur:
        cur.execute("SELECT code, cache_status, logs_crawled_at::text FROM caches ORDER BY code")
        statuses = cur.fetchall()
        cur.execute("SELECT * FROM logs ORDER BY log_id")
        events = cur.fetchall()
    conn.commit()
    if statuses != [(c, 2, "2026-01-02") for c in CODES] or [r[-1] for r in events] != list(range(1, 1001)):
        raise AssertionError("Incorrect status, checkpoint or log IDs")
    if attempts != (1 if fault == "normal" else 2):
        raise AssertionError("Unexpected replay count")
    return elapsed, (statuses, events)


def compare(reference, bin_dir):
    versions = [load_version(folder) for folder in (reference.resolve(), ROOT)]
    logging.disable(logging.WARNING)
    with local_cluster(bin_dir) as conn:
        with conn.cursor() as cur:
            cur.execute("""CREATE TABLE caches(code text PRIMARY KEY, cache_status integer, logs_crawled_at date);
                CREATE TABLE logs(id bigserial PRIMARY KEY, gc_code text, user_name text,
                visited date, favorite_point_used boolean, is_ftf boolean, log_type text,
                user_guid text, log_id bigint)""")
        conn.commit()
        expected = run(conn, versions[0], "normal")[1]
        for fault in ("normal", "before_commit", "after_commit"):
            reference_rows = None
            times = [[], []]
            for repeat in range(10):
                for i in (repeat % 2, 1 - repeat % 2):
                    ms, data = run(conn, versions[i], fault)
                    # Sequence numbers can advance on rollback. Compare IDs within
                    # each scenario and every business field across scenarios.
                    if reference_rows is None:
                        reference_rows = data
                    if data != reference_rows or data[0] != expected[0] or (
                        [row[1:] for row in data[1]] != [row[1:] for row in expected[1]]
                    ):
                        raise AssertionError(f"Different stored rows: {fault}, version {i}")
                    times[i].append(ms)
            print(f"{fault}: old {median(times[0]):.3f} ms, new {median(times[1]):.3f} ms, rows identical")
            for label, samples in zip(("old", "new"), times):
                print(label, "range (ms)", round(min(samples), 3), round(max(samples), 3))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--pg-bin", type=Path, required=True)
    args = parser.parse_args()
    compare(args.reference, args.pg_bin)
