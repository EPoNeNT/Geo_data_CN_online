import os
import unittest
from unittest.mock import patch


with patch.dict(os.environ, {"DATABASE_URL": "offline", "LOG_TO_FILE": "0"}):
    import generate_data


class FakeCursor:
    def __init__(self):
        self.batches = []

    def executemany(self, query, rows):
        self.batches.append(list(rows))


class FakeConnection:
    def __init__(self):
        self.commits = 0

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass


class AvatarBatchTests(unittest.TestCase):
    def test_sorted_rows_split_into_stable_batches(self):
        old_size = generate_data.AVATAR_UPSERT_BATCH_SIZE
        generate_data.AVATAR_UPSERT_BATCH_SIZE = 3
        try:
            generator = generate_data.DataGenerator("offline")
            generator.cursor = FakeCursor()
            generator.conn = FakeConnection()
            generator.ensure_user_avatar_table = lambda: None
            generator.ensure_live_connection = lambda: None
            entries = {f"u{i}": (f"https://img.geocaching.com/user/square250/{i}.jpg", "real") for i in (4, 1, 3, 0, 2)}
            generator.upsert_avatar_cache_entries(entries)
            self.assertEqual([len(batch) for batch in generator.cursor.batches], [3, 2])
            self.assertEqual([row[0] for batch in generator.cursor.batches for row in batch],
                             ["u0", "u1", "u2", "u3", "u4"])
        finally:
            generate_data.AVATAR_UPSERT_BATCH_SIZE = old_size
