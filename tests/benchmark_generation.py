"""Compare a trusted pre-split generate_data.py to the working generator, read-only."""
import argparse
from contextlib import closing
import gc
import importlib.util
import inspect
import json
import logging
import os
from pathlib import Path
import pickle
import statistics
import sys
import tempfile
from time import perf_counter
from unittest.mock import patch

import psycopg2
from psycopg2.extras import RealDictCursor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def reference(path):
    spec = importlib.util.spec_from_file_location("before_split", path)
    module = importlib.util.module_from_spec(spec)
    with patch.object(sys, "path", sys.path.copy()):
        spec.loader.exec_module(module)
    module.CHINA_CITIES_FILE = str(ROOT / "china_cities.json")
    return module


def generate(module, output, records, cursor=None):
    calls = 0
    sql_time = 0
    missing = 0
    mismatches = []

    class SnapshotGenerator(module.DataGenerator):
        def execute_query(self, query, params=None):
            nonlocal calls, sql_time
            index = calls
            calls += 1
            if cursor is not None:
                started = perf_counter()
                cursor.execute(query, params)
                rows = [dict(row) for row in cursor.fetchall()]
                sql_time += perf_counter() - started
                # Only this process's own in-memory buffers are deserialized.
                records.append((query, params, pickle.dumps(rows, protocol=5)))
                if calls % 20 == 0:
                    print(f"Captured {calls} queries", flush=True)
                return rows
            if index >= len(records) or (query, params) != records[index][:2]:
                # Report builders can recover from a missing previous period.
                # Keep the mismatch visible even if they catch this exception.
                mismatches.append(index + 1)
                raise AssertionError(f"Query or parameters changed at {index + 1}")
            data = records[index][2]
            return pickle.loads(data)

        def ensure_user_avatar_table(self):
            pass

        def fetch_avatar_url(self, user_name, session=None):
            nonlocal missing
            missing += 1
            return module.DEFAULT_AVATAR_URL, "default"

        def upsert_avatar_cache_entries(self, entries):
            pass

        def get_generated_at(self):
            return "2026-12-23T00:00:00.000Z"

    with patch.object(module, "OUTPUT_DIR", str(output)), patch.object(module, "AVATAR_FETCH_DELAY_SECONDS", 0):
        generator = SnapshotGenerator("offline")
        started = perf_counter()
        generated, failed = generator.generate_all()
        elapsed = perf_counter() - started
    if mismatches:
        raise AssertionError(f"Queries or parameters changed at {mismatches}")
    if failed or calls != len(records) or len(generated) != 5:
        raise AssertionError(f"Unexpected report or query count: {calls}, {generated}, {failed}")
    return elapsed, sql_time, missing


def check_outputs(before, after):
    sizes = {}
    for path in sorted(before.glob("*.json")):
        left = path.read_bytes()
        right = (after / path.name).read_bytes()
        if json.loads(left) != json.loads(right) or left != right:
            raise AssertionError(f"Report differs: {path.name}")
        sizes[path.name] = len(left)
    if len(sizes) != 5 or set(sizes) != {p.name for p in after.glob("*.json")}:
        raise AssertionError("Unexpected output filenames")
    return sizes


def compare(path, dsn):
    with patch.dict(os.environ, DATABASE_URL="offline", LOG_TO_FILE="0"):
        import generate_data as new
        old = reference(path)
        assert Path(new.__file__).resolve() == ROOT / "generate_data.py"
    logging.disable(logging.INFO)
    for name, method in inspect.getmembers(old.DataGenerator, inspect.isfunction):
        if inspect.signature(method) != inspect.signature(getattr(new.DataGenerator, name)):
            raise AssertionError(f"Signature changed: {name}")
    records = []
    with tempfile.TemporaryDirectory() as temp:
        before, after = Path(temp) / "before", Path(temp) / "after"
        with closing(psycopg2.connect(dsn, connect_timeout=10)) as conn:
            conn.set_session(readonly=True, isolation_level="REPEATABLE READ")
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute("SHOW transaction_read_only")
                if cursor.fetchone()["transaction_read_only"] != "on":
                    raise RuntimeError("Cannot guarantee read-only snapshot")
                cursor.execute("SET LOCAL statement_timeout='90s'")
                elapsed, sql_time, missing = generate(old, before, records, cursor)
                print("Capture seconds, SQL/fetch seconds, uncached avatars, queries:",
                      elapsed, sql_time, missing, len(records), flush=True)
        times = [[], []]
        for i in (1, 0, 0, 1, 1, 0):
            gc.collect()
            elapsed, _, fallback = generate((old, new)[i], after, records)
            if fallback != missing:
                raise AssertionError("Avatar fallback count changed")
            sizes = check_outputs(before, after)
            times[i].append(elapsed)
            print(("old", "new")[i], round(elapsed, 3), "s, all reports identical", flush=True)
        print("Bytes:", sizes, "median seconds:", *map(statistics.median, times))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument("--read-only-neon", required=True, action="store_true")
    args = parser.parse_args()
    dsn = os.getenv("DATABASE_URL")
    if not dsn:
        from dotenv import dotenv_values
        dsn = dotenv_values(ROOT / ".env")["DATABASE_URL"]
    try:
        compare(args.reference, dsn)
    except psycopg2.Error as error:
        sys.exit(f"{type(error).__name__}: {error.pgcode}")
