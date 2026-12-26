"""Compare URL lookup and optional isolated PostgreSQL page writes."""
import argparse
from contextlib import closing, contextmanager, nullcontext
import json
from pathlib import Path
import secrets
import socket
from statistics import median
import subprocess
import sys
import tempfile
from time import perf_counter

import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from certitude_store import CertitudeStore
from crawl_certitude import _index_audit_links, _save_audit_link_result

STAMP = "2026-12-01T00:00:00Z"


def compare(run, repeats=5):
    timings = [[], []]
    for i in range(repeats):
        for new in (i % 2, 1 - i % 2):
            elapsed, data = run(new)
            timings[new].append(elapsed)
            if not i and not new:
                reference = data
            elif data != reference:
                raise AssertionError("Stored values differ")
    print("Old/new median ms:", *(round(1000 * median(t), 3) for t in timings), flush=True)


class AuditSink:
    def __init__(self):
        self.saved = []

    def save_usage_audit(self, code, record):
        self.saved.append((code, json.dumps(record)))


def lookup(new):
    records = {str(i): {"links": [{"sourceUrl": str(i % 2000)}]} for i in range(5000)}
    sink = AuditSink()
    start = perf_counter()
    if new:
        index = _index_audit_links(records)
    for i in range(2000):
        url = str(i)
        if new:
            _save_audit_link_result(sink, index, url, STAMP, error="retry")
        else:
            for code, audit in records.items():
                changed = False
                for link in audit.get("links", []):
                    if link.get("sourceUrl") == url:
                        link.update(lastAttemptAt=STAMP, errorCode="retry")
                        changed = True
                if changed:
                    sink.save_usage_audit(code, audit)
    return perf_counter() - start, sink.saved


@contextmanager
def local_cluster(bin_dir, *, workspace=tempfile.TemporaryDirectory):
    """Start a fresh loopback-only server. Never use the project's DATABASE_URL."""
    with workspace() as temp:
        root = Path(temp)
        password = secrets.token_hex(24)
        password_file = root / "password"
        password_file.write_text(password, encoding="ascii")
        data = root / "db"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        suffix = ".exe" if sys.platform == "win32" else ""
        subprocess.run([bin_dir / ("initdb" + suffix), "-D", data, "-U", "bench", "-E", "UTF8",
                        "--locale=C", "--auth=scram-sha-256", "--pwfile", password_file],
                       check=True, stdout=subprocess.DEVNULL)
        password_file.unlink()
        ctl = [bin_dir / ("pg_ctl" + suffix), "-D", data, "-w"]
        subprocess.run(ctl + ["-l", root / "log", "-o", f"-h 127.0.0.1 -p {port}", "start"], check=True)
        try:
            with closing(psycopg2.connect(dbname="postgres", user="bench", host="127.0.0.1",
                                          port=port, password=password, connect_timeout=5)) as db:
                yield db
        finally:
            subprocess.run(ctl + ["-m", "fast", "stop"], check=True)


def page_writes(db, new):
    with db.cursor() as cur:
        cur.execute("TRUNCATE certitude_activity_scans, certitude_snapshots, certitude_checkers")
    db.commit()
    store = CertitudeStore(db)
    commits = 0

    def commit():
        nonlocal commits
        db.commit()
        commits += 1

    store.commit = commit
    start = perf_counter()
    for page in range(50):
        with store.batch() if new else nullcontext():
            for row in range(20):
                store.save_checker({"checkerId": str(20 * page + row), "crawl": {"lastAttemptAt": STAMP}})
            store.save_activity_scan("test", {"page": page, "lastAttemptAt": STAMP})
    elapsed = perf_counter() - start
    assert commits == (50 if new else 1050)
    with db.cursor() as cur:
        cur.execute("SELECT * FROM certitude_checkers ORDER BY checker_id")
        rows = cur.fetchall()
        assert len(rows) == 1000
        cur.execute("SELECT * FROM certitude_activity_scans")
        return elapsed, (rows, cur.fetchall())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", type=Path, help="Directory containing initdb, pg_ctl and postgres")
    args = parser.parse_args()
    if args.pg_bin:
        with local_cluster(args.pg_bin.resolve()) as connection:
            CertitudeStore(connection).ensure_schema()
            print("50 pages of 20 records and one checkpoint each. Commits: 1050 -> 50")
            compare(lambda new: page_writes(connection, new))
    print("5000 audits, 2000 URLs, index construction included")
    compare(lookup)
