"""Offline benchmark for avatar upsert sorting and batching."""
import os
import random
import statistics
import sys
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with patch.dict(os.environ, {"DATABASE_URL": "offline", "LOG_TO_FILE": "0"}):
    import generate_data


class FakeCursor:
    def __init__(self):
        self.rows = []
        self.batch_count = 0

    def executemany(self, _query, rows):
        self.batch_count += 1
        self.rows.extend(rows)


class FakeConnection:
    def commit(self):
        pass

    def rollback(self):
        pass


def benchmark(count, repetitions=5):
    entries = [(f"user-{i:05d}", (f"https://img.geocaching.com/user/square250/{i}.jpg", "real")) for i in range(count)]
    random.Random(9173 + count).shuffle(entries)
    entries = dict(entries)
    batch_size = max(1, generate_data.AVATAR_UPSERT_BATCH_SIZE)
    expected = sorted((name, value[0], value[1]) for name, value in entries.items())
    def run(method):
        cursor = FakeCursor()
        generator = generate_data.DataGenerator("offline")
        generator.cursor = cursor
        generator.conn = FakeConnection()
        generator.ensure_user_avatar_table = lambda: None
        generator.ensure_live_connection = lambda: None
        started = time.perf_counter()
        if method == "new":
            generator.upsert_avatar_cache_entries(entries)
        else:
            rows = []
            for name, (url, status) in entries.items():
                if status == "real" and generate_data.is_real_avatar_url(url):
                    rows.append((name, url, status))
                elif status == "default":
                    rows.append((name, generate_data.DEFAULT_AVATAR_URL, status))
            generator.ensure_user_avatar_table()
            generator.ensure_live_connection()
            for start in range(0, len(rows), batch_size):
                cursor.executemany("offline", sorted(rows)[start:start + batch_size])
            generator.conn.commit()
        elapsed = time.perf_counter() - started
        assert cursor.rows == expected
        return elapsed, cursor.batch_count
    new_runs, old_runs = [], []
    for i in range(repetitions):
        methods = [("old", old_runs), ("new", new_runs)]
        for method, samples in methods[::1 if i % 2 else -1]:
            samples.append(run(method))
    assert all(n == (count + batch_size - 1) // batch_size for _, n in new_runs + old_runs)
    new_median = statistics.median(duration for duration, _ in new_runs)
    old_median = statistics.median(duration for duration, _ in old_runs)
    print(f"{count}: new median={new_median:.6f}s, old median={old_median:.6f}s, batches={new_runs[0][1]}, rows/order identical")


if __name__ == "__main__":
    benchmark(100)
    benchmark(10000)
