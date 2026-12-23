"""Compare trusted log crawler entry points against an isolated PostgreSQL instance."""
import argparse
from contextlib import closing
import importlib.util
import logging
import os
from pathlib import Path
from statistics import median
import sys
import tempfile
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pandas  # Preload native extensions outside the isolated module imports.
import psycopg2
from psycopg2.extensions import make_dsn
import requests

from benchmark_certitude import local_cluster

ROOT = Path(__file__).resolve().parents[1]
TODAY = "2026-12-23"
CODES = ["GC1", "GC2", "GCEMPTY"]
SCHEMA = """CREATE TABLE caches(code text PRIMARY KEY, logs_crawled_at date);
CREATE TABLE logs(id bigserial PRIMARY KEY, gc_code text, user_name text, visited date,
    favorite_point_used boolean, is_ftf boolean, log_type text, user_guid text, log_id bigint)"""


def load(folder):
    modules = {}
    for name in ("crawl_logs", "crawl_archived_logs"):
        spec = importlib.util.spec_from_file_location(name, folder / (name + ".py"))
        module = importlib.util.module_from_spec(spec)
        modules[name] = module
        with patch.dict(sys.modules, modules):
            spec.loader.exec_module(module)
    return tuple(modules.values())


def fixture(base):
    rows = [dict(LogID=base+i, UserName="Alice", AccountGuid="a", LogType="Write note",
                 Visited="2026-01-02", FavoritePointUsed=False) for i in range(1, 101)]
    rows += [rows[0], dict(rows[0], LogID=base+101, LogType="Found it"),
             dict(rows[0], LogID=base+102, LogType="Found it", LogText="[FTF]"),
             dict(rows[0], LogID=base+103, LogType="Attended"),
             dict(rows[0], LogID=base+104, UserName=None, AccountGuid="deleted")]
    return rows


PAGES = {"GC1": fixture(0), "GC2": fixture(1000), "GCEMPTY": []}


def seed(conn):
    with conn.cursor() as cur:
        cur.execute("TRUNCATE logs, caches RESTART IDENTITY")
        cur.execute("INSERT INTO caches(code) SELECT unnest(%s::text[])", (CODES,))
        cur.execute("""INSERT INTO logs(gc_code,user_name,visited,favorite_point_used,is_ftf,log_type,user_guid,log_id)
            VALUES ('GC1','old','2026-01-02',false,false,'Write note','a',NULL),
                   ('GC1','old','2026-01-01',false,false,'Write note','a',2),
                   ('GC1','old','2026-01-01',false,false,'Write note','a',999),
                   ('GC2','other','2026-01-01',false,false,'Write note','b',9999)""")
    conn.commit()


def snapshot(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT code, logs_crawled_at::text FROM caches ORDER BY code")
        caches = cur.fetchall()
        cur.execute("SELECT * FROM logs ORDER BY log_id NULLS LAST")
        rows = cur.fetchall()
    conn.commit()
    return caches, rows


def run(conn, modules, archived, fault, directory):
    logs, archive = modules
    seed(conn)
    original_rows = snapshot(conn)[1] if fault == "incomplete" else None
    info = conn.info
    dsn = make_dsn(host="127.0.0.1", port=info.port, user=info.user, dbname=info.dbname, password=info.password)
    args = SimpleNamespace(state_file=directory/"state.json", failed_file=directory/"failed.jsonl",
                           cache_retries=2, retry_delay=0, batch_size=3)
    state = archive.load_state(args.state_file, True)
    calls = []
    attempts = 0

    def get(session, url, **kwargs):
        params = parse_qs(urlsplit(url).query)
        if "wp" in params:
            code = params["wp"][0]
            calls.append((code, 0))
            return SimpleNamespace(status_code=200, url=url, text=f"userToken = '{code}'")
        code, idx = params["tkn"][0], int(params["idx"][0])
        calls.append((code, idx))
        page = PAGES[code][(idx-1)*100:idx*100]
        if fault == "incomplete" and code == "GC1" and idx == 2:
            page = [{"LogID": None}]
        return SimpleNamespace(status_code=200, url=url, json=lambda: {"data": page})

    with closing(logs.DatabaseManager(dsn)) as db, patch.object(requests.Session, "get", get), \
            patch("time.sleep", lambda _: None):
        db.connect()
        original = db.commit

        def commit():
            nonlocal attempts
            attempts += 1
            if attempts == 1 and fault == "before_commit":
                db.conn.close()
                raise psycopg2.InterfaceError("disconnected")
            original()
            if attempts == 1 and fault == "lost_reply":
                db.conn.close()
                raise psycopg2.OperationalError("reply lost")

        db.commit = commit

        def collect():
            if archived:
                return archive.crawl_group_resumable(db, "premium", [(c, None, None) for c in CODES],
                                                     args, state, TODAY)
            return logs.crawl_cache_group(db, "nonpremium", [(c, 2) for c in CODES], TODAY)

        started = perf_counter()
        result = collect()
        elapsed = (perf_counter()-started)*1000
        caches, rows = snapshot(conn)
        if attempts != 1 + int(fault in ("before_commit", "lost_reply")):
            raise AssertionError("Unexpected transaction replay count")
        checkpoint = None
        if archived:
            saved = archive.load_state(args.state_file, False)
            if saved != state:
                raise AssertionError("Checkpoint was not saved completely")
            checkpoint = ({code: (v["group"], v["logsFetched"]) for code, v in saved["completed"].items()},
                          sorted(saved["failed"]), saved["stats"])
        if fault == "normal":
            repeat = collect()
            if snapshot(conn) != (caches, rows) or repeat["logs_count"]:
                raise AssertionError("Repeated collection was not idempotent")
        if fault == "incomplete" and dict(caches)["GC1"] is None:
            if [r for r in rows if r[1] == "GC1"] != [r for r in original_rows if r[1] == "GC1"]:
                raise AssertionError("Incomplete logbook changed earlier events")
            if calls.count(("GC1", 2)) != 2 or dict(caches)["GC2"] != TODAY:
                raise AssertionError("Unexpected retries or lost successful cache")
            if archived:
                todo, _ = archive.filter_group([(c, None, None, True) for c in CODES],
                                                "premium", set(saved["completed"]), True)
                if todo != [("GC1", None, None)] or set(saved["failed"]) != {"GC1"}:
                    raise AssertionError("Incorrect resume set")
                fault = "recovered"
                archive.crawl_group_resumable(db, "premium", todo, args, saved, TODAY)
                recovered = archive.load_state(args.state_file, False)
                if recovered["failed"] or recovered["stats"]["failed"] or len(recovered["completed"]) != 3:
                    raise AssertionError("Failed entry was not cleared on recovery")
    return elapsed, (caches, rows, result, checkpoint, calls)


def compare(reference, conn, rounds, directory):
    versions = (load(reference), load(ROOT))
    with conn.cursor() as cur:
        cur.execute(SCHEMA)
    conn.commit()
    _, (caches, rows, *_) = run(conn, versions[0], False, "normal", directory)
    if caches != [(code, TODAY) for code in CODES] or len(rows) != 207:
        raise AssertionError("Invalid fixture")
    if rows[0][0] != 1 or rows[1][0] != 2 or not any(r[5] and r[8] == 102 for r in rows):
        raise AssertionError("Legacy backfill, LogID update or FTF changed")
    for archived in (False, True):
        for fault in ("normal", "before_commit", "lost_reply"):
            times = [[], []]
            expected = None
            for i in range(rounds):
                for index in (i % 2, 1-i % 2):
                    elapsed, output = run(conn, versions[index], archived, fault, directory)
                    if expected is None:
                        expected = output
                    if output != expected or output[0] != caches or [r[1:] for r in output[1]] != [r[1:] for r in rows]:
                        raise AssertionError(f"Data, requests or checkpoint changed: {archived} {fault}")
                    times[index].append(elapsed)
            print("archive" if archived else "ordinary", fault, "identical, old/new ms",
                  *(round(median(t), 3) for t in times), flush=True)
    for index, modules in enumerate(versions):
        for archived in (False, True):
            _, (dates, _, _, checkpoint, _) = run(conn, modules, archived, "incomplete", directory)
            if (dict(dates)["GC1"] is not None) != (archived and index == 0):
                raise AssertionError("Unexpected incomplete logbook behavior")
            if archived and index == 0 and "GC1" not in checkpoint[0]:
                raise AssertionError("Expected the pre-fix checkpoint behavior")
    recovered_dates, recovered_rows = snapshot(conn)
    if recovered_dates != caches or [r[1:] for r in recovered_rows] != [r[1:] for r in rows]:
        raise AssertionError("Resume did not restore the complete dataset")
    print("Incomplete page: old archive marked complete, new archive preserved rows and resumed successfully")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--pg-bin", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=6)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("rounds must be positive")
    logging.disable(logging.CRITICAL)
    with patch.dict(os.environ, DATABASE_URL="offline", PGHOSTADDR="127.0.0.1", LOGBOOK_MAX_PAGES="5",
                    GEOCOOKIE_NONPREMIUM="gspkauth=basic", GEOCOOKIE_PREMIUM="gspkauth=paid",
                    GEOCACHING_COOKIE_STATE_KEY="", LOG_TO_FILE="0"), \
            tempfile.TemporaryDirectory() as temp, local_cluster(args.pg_bin) as db:
        compare(args.reference, db, args.rounds, Path(temp))
