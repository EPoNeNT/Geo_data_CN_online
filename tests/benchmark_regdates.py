"""Compare a trusted registration crawler with today's code using a read-only source."""
import argparse
from contextlib import closing, contextmanager
import importlib.util
import os
from pathlib import Path
import shutil
from statistics import median
import sys
from time import perf_counter
import uuid

import psycopg2
from psycopg2.extensions import make_dsn
from psycopg2.extras import RealDictCursor, execute_values

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import crawl_user_regdates as current
from benchmark_certitude import local_cluster


@contextmanager
def workspace():
    # Windows initdb uses a restricted token that cannot enter Python 3.13's
    # owner-only TemporaryDirectory. Inherit the project's directory ACL.
    root = Path(__file__).resolve().parents[1] / ".runtime" / ("pg59-" + uuid.uuid4().hex)
    root.mkdir(parents=True)
    try:
        yield root
    finally:
        shutil.rmtree(root)


def compare(label, operation, rounds=6):
    times = [[], []]
    for trial in range(-1, rounds):
        outputs = [None, None]
        for i in (trial % 2, 1 - trial % 2):
            begin = perf_counter()
            outputs[i] = operation(i)
            if trial >= 0:
                times[i].append((perf_counter() - begin) * 1000)
        if outputs[0] != outputs[1]:
            raise AssertionError(label)
    print(label, "old/new median ms", *[round(median(t), 3) for t in times], flush=True)
    return outputs[0]


def snapshot(modules):
    from dotenv import dotenv_values
    url = os.getenv("DATABASE_URL") or dotenv_values(Path(__file__).resolve().parents[1] / ".env")["DATABASE_URL"]
    with closing(psycopg2.connect(url, connect_timeout=12, cursor_factory=RealDictCursor)) as db:
        db.set_session(readonly=True, isolation_level="REPEATABLE READ")
        with db.cursor() as cur:
            cur.execute("SHOW transaction_read_only")
            if cur.fetchone()["transaction_read_only"] != "on":
                raise RuntimeError("Read-only connection required")
            cur.execute("SET LOCAL statement_timeout='75s'")
            cur.execute("""SELECT registration_date, reg_place, fetch_status FROM "user"
                WHERE guid IS NOT NULL AND registration_date IS NOT NULL AND fetch_status='ok'
                AND NULLIF(TRIM(reg_place),'') IS NOT NULL ORDER BY guid LIMIT 500""")
            records = [dict(row, guid=f"g{i:04}", user_name=f"person{i:04}") for i, row in enumerate(cur)]
            if len(records) < 20:
                raise RuntimeError("At least 20 source records are needed")
            print("De-identified data rows", len(records), flush=True)
        def queue(i):
            pending, conflicts = modules[i].get_users_to_fetch(db, False, None)
            return sorted((r["guid"], r["user_name"], r["log_count"]) for r in pending), conflicts
        pending, conflicts = compare("Neon missing-only", queue, 4)
        print("missing-only candidates/conflicts", len(pending), len(conflicts), flush=True)
        for module in modules:
            print("default candidates/conflicts", *map(len, module.get_users_to_fetch(db, True, 500)), flush=True)
    return records


def readback(conn):
    with conn.cursor() as cur:
        cur.execute('SELECT guid, user_name, registration_date, fetch_status, reg_place FROM "user" ORDER BY guid')
        return [dict(r) for r in cur.fetchall()]


def isolated(cluster, modules, records):
    info = cluster.info
    dsn = make_dsn(host="127.0.0.1", port=info.port, user=info.user, dbname=info.dbname, password=info.password)
    db = current.RegistrationDatabase(dsn)
    db.connect()
    try:
        current.ensure_user_table(db.conn)
        with db.conn.cursor() as cur:
            cur.execute("""CREATE TABLE logs(user_guid text, user_name text);
                CREATE TABLE caches(owner_guid text, owner_username text, cache_status integer)""")
            execute_values(cur, "INSERT INTO logs VALUES %s", [(r["guid"], r["user_name"]) for r in records for _ in range(11)])
        db.commit()

        def candidates(i):
            rows, conflicts = modules[i].get_users_to_fetch(db.conn, True, 500)
            return [(r["guid"], r["user_name"], r["log_count"]) for r in rows], conflicts

        rows, conflicts = compare("Local eligible", candidates)
        assert len(rows) == len(records) and not conflicts
        with db.conn.cursor() as cur:
            cur.execute("INSERT INTO logs VALUES ('g0000','alternate')")
        before, after = [m.get_users_to_fetch(db.conn, True, 10) for m in modules]
        assert len(before[0]) == 9 and len(after[0]) == 10 and before[1] == after[1]
        db.conn.rollback()

        def writes(i):
            for start in range(0, len(records), 50):
                modules[i].upsert_results(db.conn, records[start:start+50])
            result = readback(db.conn)
            assert result == records
            return result
        compare("Local upsert and verify", writes)
        with db.conn.cursor() as cur:
            cur.execute("""UPDATE "user" SET reg_place = NULL WHERE guid < 'g0020'""")
        db.commit()
        old_rows, new_rows = [m.get_users_to_fetch(db.conn, True, 500)[0] for m in modules]
        assert not old_rows and len(new_rows) == 20
        assert not current.get_users_to_fetch(db.conn, False, 500)[0]
        current.save_batch(db, [dict(r, place_only=True) for r in records[:20]])
        current.save_batch(db, [dict(records[0], place_only=True, reg_place="different")])
        assert readback(db.conn) == records
        print("Conflict quota 9/10; missing places 0/20; recovered all fields", flush=True)

        for committed in (False, True):
            for i, module in enumerate(modules):
                with db.conn.cursor() as cur:
                    cur.execute('TRUNCATE "user"')
                db.commit()
                actual = db.conn

                class Interrupted:
                    def cursor(self):
                        return actual.cursor()

                    def close(self):
                        actual.close()

                    def commit(self):
                        if committed:
                            actual.commit()
                        actual.close()
                        raise psycopg2.OperationalError("lost connection")

                db.conn = Interrupted()
                if not i:
                    try:
                        module.upsert_results(db.conn, records)
                    except psycopg2.OperationalError:
                        db.reconnect()
                    else:
                        raise AssertionError("Expected legacy failure")
                    assert readback(db.conn) == (records if committed else [])
                else:
                    current.save_batch(db, records)
                    assert readback(db.conn) == records
                print("commit before disconnect", committed, "version", i, "rows", len(readback(db.conn)), flush=True)
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--pg-bin", type=Path, required=True)
    parser.add_argument("--read-only-neon", action="store_true", required=True)
    parser.add_argument("--pages", type=Path, required=True)
    args = parser.parse_args()
    spec = importlib.util.spec_from_file_location("legacy_regdates", args.reference)
    legacy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(legacy)
    versions = [legacy, current]
    pages = [p.read_text(encoding="utf8", errors="replace") for p in args.pages.glob("*.html")]
    if not pages:
        parser.error("Supply saved profile pages")
    def parse(i):
        m = versions[i]
        return [(m.parse_registration_date(p), m.parse_find_count(p)) for p in pages]
    print("Profile pages", len(compare("Local parsing", parse, 30)), flush=True)
    try:
        data = snapshot(versions)
        with local_cluster(args.pg_bin.resolve(), workspace=workspace) as cluster:
            isolated(cluster, versions, data)
    except psycopg2.Error as exc:
        sys.exit(f"{type(exc).__name__} {exc.pgcode}")
