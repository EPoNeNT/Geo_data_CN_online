"""Database queries and event-level log writes. The caller commits the full batch."""
import logging
from typing import Any, List, Optional, Tuple

from psycopg2.extras import execute_batch

from runtime_utils import PostgresManager
from .log_matching import (
    deduplicate_logs_by_log_id, event_fields_match, plan_writes, select_storage_events, stale_event_ids,
)
from .log_parser import normalize_log_id

logger = logging.getLogger(__name__)
CacheRow = Tuple[str, Optional[float], Optional[float], bool]


class DatabaseManager(PostgresManager):
    def _on_connect(self):
        self.ensure_logs_schema()

    def ensure_logs_schema(self):
        """Migrate legacy cache/user rows to event-level LogID storage."""
        self.cursor.execute(
            """
            ALTER TABLE logs
            ADD COLUMN IF NOT EXISTS log_type TEXT NOT NULL DEFAULT 'Found it'
            """
        )
        self.cursor.execute(
            """
            ALTER TABLE logs
            ADD COLUMN IF NOT EXISTS user_guid TEXT
            """
        )
        self.cursor.execute(
            """
            ALTER TABLE logs
            ADD COLUMN IF NOT EXISTS log_id BIGINT
            """
        )
        # The two legacy constraints collapse multiple event logs from the same
        # account. LogID is now the authoritative event identity.
        self.cursor.execute("DROP INDEX IF EXISTS logs_gc_user_guid_unique")
        self.cursor.execute(
            "ALTER TABLE logs DROP CONSTRAINT IF EXISTS logs_gc_code_user_name_visited_key"
        )
        self.cursor.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS logs_log_id_unique
            ON logs(log_id) WHERE log_id IS NOT NULL
            """
        )
        self.cursor.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS logs_gc_user_guid_find_attend_unique
            ON logs(gc_code, user_guid, log_type)
            WHERE user_guid IS NOT NULL
              AND user_guid <> 'deleted'
              AND log_type IN ('Found it', 'Attended')
            """
        )
        self.conn.commit()

    def get_all_caches_to_crawl(
        self,
        full: bool = False,
        include_archived: bool = False,
        missing_log_id_only: bool = False,
    ) -> List[Tuple[str, Optional[float], Optional[float], bool, Optional[int]]]:
        """Return incremental, monthly-stale, full, or ID-less-log caches."""
        status_filter = (
            "COALESCE(c.cache_status, 0) <> 404"
            if (full and include_archived) or missing_log_id_only
            else "COALESCE(c.cache_status, 0) NOT IN (2, 404)"
        )
        stale_filter = (
            "AND (c.last_found_date IS NULL OR "
            "c.last_found_date < CURRENT_DATE - INTERVAL '1 month')"
            if full and not include_archived and not missing_log_id_only
            else ""
        )
        missing_log_id_filter = (
            "AND EXISTS ("
            "SELECT 1 FROM logs l "
            "WHERE l.gc_code = c.code AND l.log_id IS NULL"
            ")"
            if missing_log_id_only
            else ""
        )
        self.cursor.execute(
            f"""
            SELECT c.code, c.latitude, c.longitude, c.premium_only,
                   c.geocache_type, c.logs_crawled_at, c.last_found_date, c.placed_date
            FROM caches c
            WHERE {status_filter}
              {stale_filter}
              {missing_log_id_filter}
            ORDER BY c.code
            """
        )

        results = []
        for row in self.cursor.fetchall():
            code, lat, lng, premium_only, geocache_type, logs_crawled_at, last_found_date, placed_date = row

            if full or missing_log_id_only:
                results.append((code, lat, lng, bool(premium_only), geocache_type))
                continue

            logs_crawled_date = (
                logs_crawled_at.date() if hasattr(logs_crawled_at, 'date') else logs_crawled_at
            )
            last_found_cmp = (
                last_found_date.date() if hasattr(last_found_date, 'date') else last_found_date
            )
            placed_cmp = (
                placed_date.date() if hasattr(placed_date, 'date') else placed_date
            )

            # 从未爬取过
            if logs_crawled_at is None:
                results.append((code, lat, lng, bool(premium_only), geocache_type))
            # 有新的 find 日志（last_found >= 上次爬取时间）
            elif last_found_date is not None and last_found_cmp >= logs_crawled_date:
                results.append((code, lat, lng, bool(premium_only), geocache_type))
            # last_found <= placed_date 且是真实日期（排除 0001-01-01 这种"无 find"默认值）
            elif (last_found_date is not None and placed_date is not None
                  and last_found_cmp <= placed_cmp
                  and last_found_cmp.year > 1):
                results.append((code, lat, lng, bool(premium_only), geocache_type))
        return results

    def batch_update_logs_crawled_at(self, codes: List[str], crawl_date: str):
        """批量更新 logs_crawled_at。"""
        if not codes:
            return

        self.cursor.execute(
            "UPDATE caches SET logs_crawled_at = %s WHERE code = ANY(%s)",
            (crawl_date, codes),
        )

    def get_existing_logs_for_caches(self, gc_codes: List[str]) -> List[dict]:
        """Load event rows and ID-less legacy rows for the incoming cache batch."""
        if not gc_codes:
            return []
        self.cursor.execute(
            """
            SELECT id, gc_code, user_name, visited, favorite_point_used, is_ftf,
                   log_type, user_guid, log_id
            FROM logs
            WHERE gc_code = ANY(%s)
            """,
            (gc_codes,),
        )
        return [
            {
                "id": row[0], "gc_code": row[1], "user_name": row[2],
                "visited": row[3], "favorite_point_used": row[4],
                "is_ftf": row[5], "log_type": row[6], "user_guid": row[7],
                "log_id": row[8],
            }
            for row in self.cursor.fetchall()
        ]

    _event_fields_match = staticmethod(event_fields_match)

    @staticmethod
    def _log_values(log: dict) -> Tuple:
        return (
            log["GCCode"], log.get("UserName") or "deleted", log["Visited"],
            bool(log.get("FavoritePointUsed", False)), bool(log.get("IsFTF", False)),
            log.get("LogType") or "Unknown", log.get("AccountGuid"),
            normalize_log_id(log.get("LogID")),
        )

    def smart_upsert_logs(
        self,
        new_logs: List[dict],
        complete_cache_codes: Optional[set] = None,
    ) -> Tuple[int, int]:
        """Reconcile complete API events by LogID and backfill legacy rows.

        ID-less rows are matched by ``(gc_code, user_guid, log_type)`` and all
        stored event fields. For Found it and Attended, the project keeps one
        row per cache/account/type using the current API result. When a complete
        cache logbook contains a new LogID for an account, stored LogIDs for the
        same cache/account that disappeared from the API are removed first.
        """
        if not new_logs:
            return 0, 0
        deduped_logs = deduplicate_logs_by_log_id(new_logs)
        if len(deduped_logs) != len(new_logs):
            logger.info("Deduplicated %s rows to %s LogID events", len(new_logs), len(deduped_logs))

        complete_codes = set(complete_cache_codes or [])
        cache_codes = {log["GCCode"] for log in deduped_logs} | complete_codes
        existing = self.get_existing_logs_for_caches(list(cache_codes))
        stale_row_ids = stale_event_ids(deduped_logs, complete_codes, existing)
        if stale_row_ids:
            self.cursor.execute(
                "DELETE FROM logs WHERE id = ANY(%s)",
                (stale_row_ids,),
            )
            logger.info(
                "Deleted %s stored log events absent from complete API results",
                self.cursor.rowcount,
            )
            stale_row_id_set = set(stale_row_ids)
            existing = [row for row in existing if row["id"] not in stale_row_id_set]

        to_insert, updates = plan_writes(select_storage_events(deduped_logs), existing)
        if to_insert:
            execute_batch(
                self.cursor,
                """
                INSERT INTO logs (gc_code, user_name, visited, favorite_point_used, is_ftf, log_type, user_guid, log_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (log_id) WHERE log_id IS NOT NULL DO UPDATE
                SET gc_code = EXCLUDED.gc_code,
                    user_name = EXCLUDED.user_name,
                    visited = EXCLUDED.visited,
                    favorite_point_used = EXCLUDED.favorite_point_used,
                    is_ftf = EXCLUDED.is_ftf,
                    log_type = EXCLUDED.log_type,
                    user_guid = EXCLUDED.user_guid
                """,
                [self._log_values(log) for log in to_insert],
            )

        if updates:
            execute_batch(
                self.cursor,
                """
                UPDATE logs
                SET gc_code = %s, user_name = %s, visited = %s, favorite_point_used = %s,
                    is_ftf = %s, log_type = %s, user_guid = %s, log_id = %s
                WHERE id = %s
                """,
                [self._log_values(log) + (row_id,) for row_id, log in updates],
            )
        return len(to_insert), len(updates)

    def write_log_batch(self, logs, codes, today):
        """Write both parts of a batch on the current connection."""
        counts = self.smart_upsert_logs(logs, complete_cache_codes=set(codes)) if logs else (0, 0)
        self.batch_update_logs_crawled_at(codes, today)
        return counts


def get_archived_caches(
    db: DatabaseManager,
    skip_db_crawled: bool = False,
    start_after: Optional[str] = None,
) -> List[CacheRow]:
    query = """
        SELECT code, latitude, longitude, premium_only
        FROM caches
        WHERE cache_status = 2
    """
    params: List[Any] = []

    if skip_db_crawled:
        query += " AND logs_crawled_at IS NULL"
    if start_after:
        query += " AND code > %s"
        params.append(start_after.upper())

    query += " ORDER BY code"

    db.cursor.execute(query, params)
    return [
        (code, lat, lng, bool(premium_only))
        for code, lat, lng, premium_only in db.cursor.fetchall()
    ]
