"""Run trusted pre-split and current crawlers against fake HTTP and local PostgreSQL."""
import argparse
from collections import Counter
import importlib.util
import logging
import os
from pathlib import Path
from statistics import median
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import psycopg2
from psycopg2.extensions import make_dsn
import requests

from benchmark_certitude import local_cluster

SCHEMA = """CREATE TABLE caches (
    id bigint, name text, code text PRIMARY KEY, premium_only boolean, favorite_points int,
    geocache_type int, container_type int, difficulty numeric(3,1), terrain numeric(3,1),
    cache_status int, latitude numeric(10,6), longitude numeric(10,6), details_url text,
    placed_date date, owner_username text, last_found_date date, trackable_count int,
    region text, country text, attributes jsonb, owner_guid text, city text)"""
GRIDS = [("fixture", (40, 110, 20, 125))]
ITEMS = [
    dict(id=i, code=f"GC{i}", name=f"cache {i}", country="China", cacheStatus=0,
         owner={"username": "new" if i == 2 else "same"}, premiumOnly=i in (3, 4),
         postedCoordinates={} if i in (3, 4) else {"latitude": 31.1234565, "longitude": 120},
         difficulty=2.5, terrain=1, favoritePoints=i, geocacheType=2,
         attributes=[{"isApplicable": True, "id": 7, "name": "test"}])
    for i in range(1, 1051)
] + [dict(code="GCOUT", country="China", postedCoordinates={"latitude": 12, "longitude": 100}),
     dict(code="GCOTHER", country="Japan", premiumOnly=True), {}]


def seed(conn):
    with conn.cursor() as cur:
        cur.execute("TRUNCATE caches")
        cur.execute("""INSERT INTO caches (id, code, name, cache_status, latitude, longitude,
                        owner_username, owner_guid, country, city)
            SELECT i, 'GC'||i, 'old', 0, CASE WHEN i=4 THEN NULL WHEN i=3 THEN 32 ELSE 31 END,
                   120, 'same', 'old-guid', 'China', 'old-city' FROM generate_series(1, 500) i""")
        cur.execute("""INSERT INTO caches(code, cache_status, latitude, longitude, country)
            VALUES ('GCARCH',0,31,120,'China'),('GCDEL',0,32,120,'China'),
                   ('GCFAIL',0,32,120,'China'),('GCFAR',0,10,120,'China')""")
    conn.commit()


def run(module, conn, scenario):
    seed(conn)
    requests_seen = Counter()
    commits = 0
    reconnects = 0
    original_commit = module.DatabaseManager.commit
    original_reconnect = module.DatabaseManager.reconnect

    def commit(db):
        nonlocal commits
        commits += 1
        if scenario == "before_commit" and commits == 1:
            db.conn.close()
            raise psycopg2.InterfaceError("disconnected before commit")
        original_commit(db)
        if scenario == "lost_reply" and commits == 1:
            db.conn.close()
            raise psycopg2.OperationalError("lost acknowledgement")

    def reconnect(db):
        nonlocal reconnects
        reconnects += 1
        original_reconnect(db)

    def get(session, url, **kwargs):
        parsed = urlsplit(url)
        params = parse_qs(parsed.query)
        if parsed.path.endswith("/map.json"):
            skip = int(params["skip"][0])
            requests_seen[skip] += 1
            empty = scenario == "empty_page" and skip == 1000 and requests_seen[skip] == 1
            result = {"total": 0 if empty else len(ITEMS), "results": [] if empty else ITEMS[skip:skip+1000]}
            return SimpleNamespace(status_code=200, json=lambda: {"pageProps": {"searchResults": result}})
        code = params.get("wp", [parsed.path.split("/")[-1]])[0]
        requests_seen[code] += 1
        body = '<a href="/p/?guid=ab12-3456"></a>'
        if code == "GCARCH":
            body = "This cache has been locked"
        if code == "GC4":
            body += '<script type="application/ld+json">{"location":{"latitude":33,"longitude":121}}</script>'
        return SimpleNamespace(url=url, status_code={"GCDEL": 404, "GCFAIL": 503}.get(code, 200), text=body)

    with patch.object(requests.Session, "get", get), patch("time.sleep", lambda _: None), \
            patch.object(module, "CRAWL_GRIDS", GRIDS), patch.object(module, "setup_logging"), \
            patch.object(module.DatabaseManager, "commit", commit), \
            patch.object(module.DatabaseManager, "reconnect", reconnect):
        start = perf_counter()
        module.run_crawler()
        ms = (perf_counter() - start) * 1000
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM caches ORDER BY code")
        rows = {row[2]: row for row in cur.fetchall()}
    conn.commit()
    expected_retries = int(scenario in ("before_commit", "lost_reply"))
    if (reconnects, commits) != (expected_retries, 4 + expected_retries):
        raise AssertionError(f"Unexpected reconnect/commit count: {reconnects}/{commits}")
    if (len(rows), rows["GCARCH"][9], rows["GCDEL"][9], rows["GCFAIL"][9],
        rows["GC1"][20:], rows["GC2"][20], rows["GC3"][10], rows["GC3"][21],
        rows["GC4"][10], rows["GC4"][21], requests_seen["GCFAR"], requests_seen[1000]) != (
        1054, 2, 404, 0, ("old-guid", None), "ab12-3456", 32, "old-city",
        33, None, 0, 1 + (scenario == "empty_page")
    ):
        raise AssertionError(f"Fixture contract failed: {scenario}")
    return ms, rows, requests_seen


def compare(reference, conn, rounds):
    spec = importlib.util.spec_from_file_location("before_split", reference)
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    import crawl_caches as new
    versions = (old, new)
    with conn.cursor() as cur:
        cur.execute(SCHEMA)
    conn.commit()
    _, baseline, _ = run(old, conn, "normal")
    for scenario in ("normal", "empty_page", "before_commit", "lost_reply"):
        timings = [[], []]
        expected = None
        for i in range(rounds):
            for version in (i % 2, 1 - i % 2):
                ms, rows, seen = run(versions[version], conn, scenario)
                if expected is None:
                    expected = seen
                if rows != baseline or seen != expected:
                    raise AssertionError(f"Data or HTTP requests changed: {scenario}")
                timings[version].append(ms)
        print(scenario, "identical rows", len(baseline), "requests", sum(expected.values()),
              "old/new ms", *(round(median(t), 3) for t in timings), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--pg-bin", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=6)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("rounds must be positive")
    logging.disable(logging.CRITICAL)
    with patch.dict(os.environ, PGHOSTADDR="127.0.0.1", GEOCACHING_MAP_VERSION="fixture",
                    GEOCOOKIE_NONPREMIUM="gspkauth=basic", GEOCOOKIE_PREMIUM="gspkauth=paid",
                    GEOCACHING_COOKIE_STATE_KEY="", LOG_TO_FILE="0"), local_cluster(args.pg_bin) as db:
        info = db.info
        os.environ["DATABASE_URL"] = make_dsn(host="127.0.0.1", port=info.port, dbname=info.dbname,
                                               user=info.user, password=info.password)
        compare(args.reference, db, args.rounds)
