"""Compare a trusted pre-split cohort dashboard with the current report, read-only."""
import argparse
from contextlib import closing, ExitStack
from datetime import datetime, timezone
import gc
import importlib.util
import inspect
import json
import os
from pathlib import Path
from statistics import median
import sys
import tempfile
from time import perf_counter
import tracemalloc
from unittest.mock import patch

import psycopg2
from psycopg2.extras import RealDictCursor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import cohort_dashboard as current


def reference(path):
    spec = importlib.util.spec_from_file_location("before_cohort_split", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name, func in inspect.getmembers(module, inspect.isfunction):
        if func.__module__ == module.__name__ and inspect.signature(func) != inspect.signature(getattr(current, name)):
            raise AssertionError(f"Report interface changed: {name}")
    return module


def snapshot(old, dsn):
    versions = (old, current)
    statements = [(m.build_cohort_query(), m.build_quality_query()) for m in versions]
    if statements[0] != statements[1] or old.DEFAULT_COHORT_START != current.DEFAULT_COHORT_START:
        raise AssertionError("Query or date scope changed")
    with closing(psycopg2.connect(dsn, connect_timeout=12, cursor_factory=RealDictCursor)) as db:
        db.set_session(readonly=True, isolation_level="REPEATABLE READ")
        with db.cursor() as cur:
            cur.execute("SELECT current_date AS today, current_setting('transaction_read_only') AS mode")
            settings = cur.fetchone()
            if settings["mode"] != "on":
                raise RuntimeError("Read-only transaction required")
            cur.execute("SET LOCAL statement_timeout='90s'")
            start, today = old.DEFAULT_COHORT_START, settings["today"]
            print("Same SQL, read-only snapshot", start, today, flush=True)
            for index, (query, quality_query) in enumerate(statements):
                begin = perf_counter()
                cur.execute(query, {"as_of": today, "cohort_start": start})
                rows = [dict(row) for row in cur.fetchall()]
                cur.execute(quality_query)
                quality = dict(cur.fetchone())
                print(("old", "new")[index], "fetch seconds", round(perf_counter()-begin, 3),
                      "rows", len(rows), "quality fields", len(quality), flush=True)
                if index == 0:
                    expected = rows, quality
                elif expected != (rows, quality):
                    raise AssertionError("User rows or quality totals changed")
    if not rows:
        raise AssertionError("Empty database result")
    return today, expected


class FixedTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 1, 1, tzinfo=timezone.utc).astimezone(tz)


def generate(module, inputs, today, folder, memory=False):
    args = argparse.Namespace(as_of=today, cohort_start=module.DEFAULT_COHORT_START, output_dir=folder)
    timings = {"analysis": 0.0, "html": 0.0}

    running = False

    def timed(func, key):
        def invoke(*args, **kwargs):
            nonlocal running
            if running:
                return func(*args, **kwargs)
            running = True
            start = perf_counter()
            try:
                return func(*args, **kwargs)
            finally:
                timings[key] += perf_counter()-start
                running = False
        return invoke

    with ExitStack() as stack:
        stack.enter_context(patch.multiple(
            module, parse_args=lambda: args, fetch_rows=lambda *_: inputs, datetime=FixedTime,
            setup_logging=lambda *_: None, load_project_env=lambda: None, require_env=lambda _: "offline",
        ))
        for name in ("summarize_cohorts", "filter_rows_by_reg_place", "analyze_focus_quarter",
                     "analyze_growth_and_onboarding", "analyze_early_pathways", "analyze_video_influx",
                     "analyze_city_cohorts", "analyze_cache_attributes", "analyze_engagement_cadence",
                     "analyze_cache_historical_freshness", "build_html"):
            func = getattr(module, name)
            # A pre-split analysis can call another instrumented function internally.
            # Only measure outer dashboard calls to avoid double counting.
            stack.enter_context(patch.object(module, name, timed(func, "html" if name == "build_html" else "analysis")))
        gc.collect()
        if memory:
            tracemalloc.start()
        try:
            start = perf_counter()
            module.main()
            timings["total"] = perf_counter()-start
            if memory:
                timings["peak"] = tracemalloc.get_traced_memory()[1] / 1048576
        finally:
            if memory:
                tracemalloc.stop()
    files = tuple((folder/name).read_bytes() for name in ("cohort-dashboard-data.json", "cohort-dashboard.html"))
    return timings, files


def compare(old, today, inputs, rounds):
    versions = (old, current)
    results = [[], []]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        baseline = None
        for i, module in enumerate(versions):
            stats, files = generate(module, inputs, today, root/f"warm{i}")
            if i == 0:
                baseline = files
                report = json.loads(files[0])
                print("Quarters overall/China", len(report["cohorts"]), len(report["chinaCohorts"]),
                      "JSON/HTML bytes", *map(len, files), flush=True)
            elif files != baseline:
                raise AssertionError("Warmup output differs")
        for trial in range(rounds+1):
            for i in (trial % 2, 1-trial % 2):
                memory = trial == rounds
                stats, files = generate(versions[i], inputs, today, root/f"{trial}-{i}", memory)
                if files != baseline:
                    raise AssertionError("JSON or HTML bytes differ")
                if memory:
                    print(("old", "new")[i], "peak Python MiB", round(stats["peak"], 3), flush=True)
                else:
                    results[i].append(stats)
                    print(("old", "new")[i], "seconds", round(stats["total"], 3), "identical", flush=True)
        for key in ("analysis", "html", "total"):
            print(key, "old/new median seconds", *(round(median(r[key] for r in group), 5) for group in results))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--read-only-neon", action="store_true", required=True)
    parser.add_argument("--rounds", type=int, default=6)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("rounds must be positive")
    before = reference(args.reference)
    url = os.getenv("DATABASE_URL")
    if not url:
        from dotenv import dotenv_values
        url = dotenv_values(ROOT / ".env")["DATABASE_URL"]
    try:
        day, inputs = snapshot(before, url)
    except psycopg2.Error as exc:
        sys.exit(f"{type(exc).__name__}: {exc.pgcode}")
    compare(before, day, inputs, args.rounds)
