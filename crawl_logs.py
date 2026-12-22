#!/usr/bin/env python3
"""
Geocache Logs 爬虫 - 适配 Neon 数据库
基于 get_data.py 的逻辑重写
"""
import argparse
import logging
import math
import os
import re
import sys
import time
from collections import defaultdict
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import pandas as pd
import psycopg2
import requests
from psycopg2.extras import execute_batch

from runtime_utils import (
    AuthenticationError,
    AccessChallengeError,
    connect_postgres,
    create_geocaching_session,
    is_login_url,
    looks_like_login_page,
    looks_like_public_geocaching_page,
    minimize_cookie_value,
    require_cookie,
    require_env,
    setup_logging,
)


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)

logger = setup_logging("crawl_logs.log")


DATABASE_URL = require_env("DATABASE_URL")
MAX_RETRIES = 3
MAX_LOGBOOK_PAGES = int(os.getenv("LOGBOOK_MAX_PAGES", "1000"))
FOUND_LOG_TYPE = "Found it"
ATTENDED_LOG_TYPE = "Attended"
SINGLETON_LOG_TYPES = {FOUND_LOG_TYPE, ATTENDED_LOG_TYPE}
FTF_MARKER_RE = re.compile(
    r"[\{\[\(\uFF08]\s*\*?\s*ftf\s*\*?\s*[\}\]\)\uFF09]",
    re.IGNORECASE,
)

NONPREMIUM_COOKIE = require_cookie("GEOCOOKIE_NONPREMIUM", "GEOCACHING_COOKIE")
PREMIUM_COOKIE = require_cookie("GEOCOOKIE_PREMIUM")


session = create_geocaching_session(NONPREMIUM_COOKIE, profile="nonpremium")
_cookie_sessions = {NONPREMIUM_COOKIE: session}


def get_session_for_cookie(cookie: str) -> requests.Session:
    """Reuse a cookie jar per account without mixing Premium and Basic state."""
    cookie = minimize_cookie_value(cookie)
    if cookie not in _cookie_sessions:
        profile = "premium" if cookie == PREMIUM_COOKIE else None
        _cookie_sessions[cookie] = create_geocaching_session(cookie, profile=profile)
    return _cookie_sessions[cookie]


PROFILES = {
    "nonpremium": {
        "COOKIES": NONPREMIUM_COOKIE,
        "page_sleep": 0.4,
    },
    "premium": {
        "COOKIES": PREMIUM_COOKIE,
        "page_sleep": 2.0,
    },
}


def format_date(raw_date: str) -> str:
    """格式化日期为 YYYY-MM-DD 格式。"""
    if not raw_date:
        return raw_date
    try:
        return pd.to_datetime(raw_date).strftime("%Y-%m-%d")
    except Exception:
        return raw_date


def normalize_log_date_for_compare(value) -> str:
    """Normalize DB/API log dates to YYYY-MM-DD when possible."""
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        return value.isoformat()[:10]
    formatted = format_date(str(value))
    return str(formatted)[:10]


def log_date_sort_key(value) -> str:
    """Return a sortable YYYY-MM-DD key; invalid dates sort first."""
    normalized = normalize_log_date_for_compare(value)
    if re.match(r"^\d{4}-\d{2}-\d{2}$", normalized):
        return normalized
    return "0001-01-01"


def normalize_log_id(value) -> Optional[int]:
    """Return a positive numeric LogID, or None when the API value is unusable."""
    try:
        log_id = int(value)
    except (TypeError, ValueError):
        return None
    return log_id if log_id > 0 else None


def filter_caches_by_radius(caches, center_lat, center_lng, radius_km):
    """Keep cache tuples within the given haversine radius in kilometers."""
    if radius_km <= 0:
        raise ValueError("radius_km must be greater than zero")
    earth_radius_km = 6371.0088
    center_lat_rad = math.radians(center_lat)
    center_lng_rad = math.radians(center_lng)
    selected = []
    for cache in caches:
        lat, lng = cache[1], cache[2]
        if lat is None or lng is None:
            continue
        lat_rad, lng_rad = math.radians(float(lat)), math.radians(float(lng))
        haversine = (math.sin((lat_rad - center_lat_rad) / 2) ** 2
                     + math.cos(center_lat_rad) * math.cos(lat_rad)
                     * math.sin((lng_rad - center_lng_rad) / 2) ** 2)
        distance_km = earth_radius_km * 2 * math.asin(math.sqrt(min(1.0, haversine)))
        if distance_km <= radius_km:
            selected.append(cache)
    return selected


def deduplicate_logs_by_log_id(logs: List[dict]) -> List[dict]:
    """Keep one copy of each API log event without collapsing distinct events."""
    deduped: Dict[int, dict] = {}
    for log in logs:
        log_id = normalize_log_id(log.get("LogID"))
        if log_id is None:
            raise ValueError(f"Missing valid LogID for {log.get('GCCode')}")
        normalized = dict(log)
        normalized["LogID"] = log_id
        deduped.setdefault(log_id, normalized)
    return list(deduped.values())


def select_storage_events(logs: List[dict]) -> List[dict]:
    """Keep all event logs except superseded Found it and Attended observations.

    Those two types are singleton observations per cache/account/type in this
    project. When an API response contains multiple such events, retain the
    most recently visited one, breaking same-day ties by the larger LogID.
    ``logs`` must already have valid, normalized LogID values.
    """
    latest_singletons = {}
    non_singleton_logs = []
    for log in logs:
        key = legacy_log_key(log)
        if not key or key[2] not in SINGLETON_LOG_TYPES:
            non_singleton_logs.append(log)
            continue
        current = latest_singletons.get(key)
        if (
            current is None
            or log_date_sort_key(log["Visited"]) > log_date_sort_key(current["Visited"])
            or (
                log_date_sort_key(log["Visited"]) == log_date_sort_key(current["Visited"])
                and log["LogID"] > current["LogID"]
            )
        ):
            latest_singletons[key] = log
    return non_singleton_logs + list(latest_singletons.values())


def legacy_log_key(log: dict) -> Optional[Tuple[str, str, str]]:
    """Key used only to attach a LogID to records collected before event IDs existed."""
    gc_code = log.get("GCCode") or log.get("gc_code")
    user_guid = log.get("AccountGuid") or log.get("user_guid")
    log_type = log.get("LogType") or log.get("log_type")
    if not gc_code or not user_guid or not log_type:
        return None
    return str(gc_code), str(user_guid), str(log_type)


def legacy_log_matches(existing: dict, incoming: dict) -> bool:
    """Return whether an old ID-less row represents an incoming API event.

    The legacy table has no event identifier, so a match requires its original
    cache/user/type key plus all stored event fields. User name is deliberately
    excluded because account names can change while AccountGuid remains stable.
    """
    if legacy_log_key(existing) != legacy_log_key(incoming):
        return False
    return (
        normalize_log_date_for_compare(existing.get("visited"))
        == normalize_log_date_for_compare(incoming.get("Visited"))
        and bool(existing.get("favorite_point_used"))
        == bool(incoming.get("FavoritePointUsed", False))
        and bool(existing.get("is_ftf"))
        == bool(incoming.get("IsFTF", False))
    )


def is_ftf_log_text(log_content: str) -> bool:
    """Return True when log text contains an FTF marker inside brackets."""
    return bool(FTF_MARKER_RE.search(log_content or ""))


class DatabaseManager:
    """数据库管理类。"""

    def __init__(self, database_url: str):
        self.database_url = database_url
        self.conn = None
        self.cursor = None

    def connect(self):
        """连接数据库。"""
        self.conn = connect_postgres(
            self.database_url,
            logger=logger,
            connect_timeout=10,
            keepalives=1,
            keepalives_idle=30,
            keepalives_interval=10,
            keepalives_count=5,
        )
        self.cursor = self.conn.cursor()
        self.ensure_logs_schema()
        logger.info("数据库连接成功")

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

    def reconnect(self):
        """重新连接数据库。"""
        logger.info("尝试重新连接数据库...")
        self.close()
        self.connect()
        logger.info("数据库重新连接成功")

    def close(self):
        """关闭数据库连接。"""
        if self.cursor:
            try:
                self.cursor.close()
            except Exception:
                pass
        if self.conn:
            try:
                self.conn.close()
            except Exception:
                pass
        logger.info("数据库连接已关闭")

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

        max_retries = 3
        for attempt in range(max_retries):
            try:
                self.cursor.execute(
                    """
                    UPDATE caches SET logs_crawled_at = %s WHERE code = ANY(%s)
                    """,
                    (crawl_date, codes),
                )
                return
            except psycopg2.OperationalError as e:
                if attempt < max_retries - 1:
                    logger.warning(
                        f"批量更新 logs_crawled_at 失败，尝试重新连接 ({attempt + 1}/{max_retries})..."
                    )
                    self.reconnect()
                else:
                    logger.error(f"批量更新 logs_crawled_at 失败: {e}")
                    raise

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

    @staticmethod
    def _event_fields_match(existing: dict, incoming: dict) -> bool:
        return (
            legacy_log_matches(existing, incoming)
            and existing.get("user_name") == (incoming.get("UserName") or "deleted")
        )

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
        all_api_logs = deduped_logs
        api_ids_by_cache = defaultdict(set)
        for log in all_api_logs:
            api_ids_by_cache[log["GCCode"]].add(log["LogID"])

        deduped_logs = select_storage_events(all_api_logs)

        cache_codes = {log["GCCode"] for log in all_api_logs} | complete_codes
        existing = self.get_existing_logs_for_caches(list(cache_codes))
        existing_ids = {
            row["log_id"] for row in existing if row["log_id"] is not None
        }
        accounts_with_new_ids = {
            (log["GCCode"], log.get("AccountGuid"))
            for log in all_api_logs
            if log["GCCode"] in complete_codes
            and log.get("AccountGuid")
            and log.get("AccountGuid") != "deleted"
            and log["LogID"] not in existing_ids
        }
        stale_row_ids = [
            row["id"]
            for row in existing
            if row["log_id"] is not None
            and (row["gc_code"], row.get("user_guid")) in accounts_with_new_ids
            and row["log_id"] not in api_ids_by_cache[row["gc_code"]]
        ]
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

        existing_by_log_id = {row["log_id"]: row for row in existing if row["log_id"] is not None}
        legacy_by_key = defaultdict(list)
        singleton_by_key = {}
        for row in existing:
            if row["log_id"] is None:
                key = legacy_log_key(row)
                if key:
                    legacy_by_key[key].append(row)
            key = legacy_log_key(row)
            if key and key[2] in SINGLETON_LOG_TYPES:
                current = singleton_by_key.get(key)
                if current is None or log_date_sort_key(row["visited"]) > log_date_sort_key(current["visited"]):
                    singleton_by_key[key] = row

        to_insert, to_update, legacy_backfills = [], [], []
        consumed_legacy_ids = set()
        for log in deduped_logs:
            event_row = existing_by_log_id.get(log["LogID"])
            if event_row is not None:
                if not self._event_fields_match(event_row, log):
                    to_update.append((event_row["id"], log))
                continue

            key = legacy_log_key(log)
            matched_legacy = next(
                (
                    row for row in legacy_by_key.get(key, [])
                    if row["id"] not in consumed_legacy_ids and legacy_log_matches(row, log)
                ),
                None,
            )
            if matched_legacy is not None:
                consumed_legacy_ids.add(matched_legacy["id"])
                legacy_backfills.append((matched_legacy["id"], log))
                matched_legacy.update({
                    "user_name": log.get("UserName") or "deleted",
                    "visited": log["Visited"],
                    "favorite_point_used": bool(log.get("FavoritePointUsed", False)),
                    "is_ftf": bool(log.get("IsFTF", False)),
                    "log_type": log.get("LogType") or "Unknown",
                    "user_guid": log.get("AccountGuid"),
                    "log_id": log["LogID"],
                })
                continue

            singleton_row = singleton_by_key.get(key)
            if singleton_row is not None:
                # The API response is authoritative for a singleton log. Users
                # can edit a Found it or Attended date in either direction, so
                # an older API date must still replace the stored observation.
                to_update.append((singleton_row["id"], log))
                singleton_row.update({
                    "user_name": log.get("UserName") or "deleted",
                    "visited": log["Visited"],
                    "favorite_point_used": bool(log.get("FavoritePointUsed", False)),
                    "is_ftf": bool(log.get("IsFTF", False)),
                    "log_type": log.get("LogType") or "Unknown",
                    "user_guid": log.get("AccountGuid"),
                    "log_id": log["LogID"],
                })
                continue

            to_insert.append(log)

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

        updates = to_update + legacy_backfills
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

    def commit(self):
        """提交事务。"""
        max_retries = 3
        for attempt in range(max_retries):
            try:
                self.conn.commit()
                return
            except psycopg2.OperationalError as e:
                if attempt < max_retries - 1:
                    logger.warning(
                        f"提交事务失败，尝试重新连接 ({attempt + 1}/{max_retries})..."
                    )
                    self.reconnect()
                else:
                    logger.error(f"提交事务失败: {e}")
                    raise


def make_headers(cookie: str = "") -> dict:
    """构造请求头。"""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/144.0.0.0 Safari/537.36"
        ),
        "X-Requested-With": "XMLHttpRequest",
    }
    # Preserve the old helper for external diagnostics; crawlers use the jar.
    if cookie:
        headers["Cookie"] = cookie
    return headers


def is_public_logbook_auth_error(error: Exception) -> bool:
    """Return True when token fetch got a public logbook page instead of an authenticated one."""
    return "public logbook page returned" in str(error)


def get_logbook_token(gc_code: str, cookie: str) -> Optional[str]:
    """获取 logbook token。"""
    url = f"https://www.geocaching.com/seek/cache_details.aspx?wp={gc_code}"
    headers = make_headers()
    active_session = get_session_for_cookie(cookie)

    for attempt in range(MAX_RETRIES):
        try:
            resp = active_session.get(url, headers=headers, timeout=15)

            if resp.status_code == 200:
                if looks_like_login_page(resp.url, resp.text):
                    raise AuthenticationError(
                        f"Authentication failed while getting token for {gc_code}: redirected to login page"
                    )
                if looks_like_public_geocaching_page(resp.text):
                    raise AuthenticationError(
                        f"Authentication failed while getting token for {gc_code}: public logbook page returned"
                    )

                match = re.search(r"userToken\s*=\s*['\"](.*?)['\"]", resp.text)
                if match:
                    return match.group(1)

            elif resp.status_code == 403:
                raise AccessChallengeError(
                    f"Access denied while getting token for {gc_code}: HTTP 403; "
                    "check runner network or access challenge with diagnose_auth.py"
                )
            elif resp.status_code == 401:
                if attempt == MAX_RETRIES - 1:
                    raise AuthenticationError(
                        f"Authentication failed while getting token for {gc_code}: HTTP {resp.status_code}"
                    )
                time.sleep(10 * (attempt + 1))

            elif resp.status_code == 429:
                time.sleep(10 * (attempt + 1))

        except (AuthenticationError, AccessChallengeError):
            raise
        except Exception as e:
            logger.error("获取 token 失败 %s: %s", gc_code, type(e).__name__)
            time.sleep(5)

    return None


def fetch_logs_for_cache_result(
    gc_code: str,
    token: str,
    page_sleep: float,
    cookie: str,
    accepted_log_types: Optional[set] = None,
) -> Tuple[List[dict], bool]:
    """Fetch every log event for one cache unless a caller explicitly filters."""

    logs = []
    current_idx = 1
    num_per_page = 100
    max_retries = 3

    headers = make_headers()
    active_session = get_session_for_cookie(cookie)
    headers["Referer"] = f"https://www.geocaching.com/seek/geocache_logs.aspx?code={gc_code}"

    for _ in range(MAX_LOGBOOK_PAGES):
        url = (
            "https://www.geocaching.com/seek/geocache.logbook?"
            f"tkn={token}&idx={current_idx}&num={num_per_page}"
            "&sp=false&sf=false&showOwnerOnly=false&decrypt=false"
        )

        success = False
        data = None
        for attempt in range(max_retries):
            try:
                resp = active_session.get(url, headers=headers, timeout=20)
                if resp.status_code == 401 or is_login_url(resp.url):
                    raise AuthenticationError(f"Authentication failed while fetching logs for {gc_code}")
                if resp.status_code == 403:
                    raise AccessChallengeError(f"Access denied while fetching logs for {gc_code}: HTTP 403")
                if resp.status_code == 200:
                    try:
                        body = resp.json()
                    except ValueError:
                        if looks_like_login_page(resp.url, resp.text):
                            raise AuthenticationError(f"Login HTML returned while fetching logs for {gc_code}")
                        raise
                    if (
                        not isinstance(body, dict)
                        or not isinstance(body.get("data"), list)
                        or body.get("success") is False
                        or str(body.get("status", "")).lower() in {"error", "fail", "failed", "false"}
                    ):
                        logger.warning("Invalid logbook response for %s; not marking as crawled", gc_code)
                        continue
                    data = body["data"]
                    page_info = body.get("pageInfo") or {}
                    if isinstance(page_info, dict):
                        page_size = page_info.get("size")
                        total_rows = page_info.get("totalRows")
                        if (
                            isinstance(page_size, int) and isinstance(total_rows, int)
                            and page_size <= 5 and total_rows > page_size
                            and len(data) <= page_size
                        ):
                            raise AuthenticationError(
                                f"Public logbook response for {gc_code}; not marking as crawled"
                            )
                    success = True
                    break
                logger.warning(
                    f"获取 logs 失败 {gc_code}: 状态码 {resp.status_code}，重试中({attempt + 1})..."
                )
            except (
                requests.exceptions.SSLError,
                requests.exceptions.ConnectionError,
            ) as e:
                logger.warning(f"网络异常: {gc_code} {type(e).__name__}，正在进行第 {attempt + 1} 次重试...")
                time.sleep(2)
            except (requests.RequestException, ValueError) as e:
                logger.warning(f"Failed to fetch logs for {gc_code}: {type(e).__name__}; retrying ({attempt + 1})...")
                time.sleep(2)

        if not success:
            logger.error(
                f"获取 logs 失败 {gc_code}: 在重试 {max_retries} 次后依然无法连接服务器"
            )
            return logs, False

        if not data:
            return logs, True

        for item in data:
            log_type = item.get("LogType")
            if accepted_log_types is not None and log_type not in accepted_log_types:
                continue

            log_id = normalize_log_id(item.get("LogID"))
            if log_id is None:
                logger.error("Logbook row has no usable LogID: cache=%s type=%s", gc_code, log_type)
                return logs, False

            # LogText is read only for the existing FTF marker heuristic and is
            # intentionally omitted from the returned record and database.
            log_content = item.get("LogText", "")
            logs.append(
                {
                    "GCCode": gc_code,
                    "UserName": item.get("UserName") or "deleted",
                    "Visited": format_date(item.get("Visited", "")),
                    "FavoritePointUsed": item.get("FavoritePointUsed", False),
                    "IsFTF": log_type == FOUND_LOG_TYPE and is_ftf_log_text(log_content),
                    "LogType": log_type or "Unknown",
                    "AccountGuid": item.get("AccountGuid"),
                    "LogID": log_id,
                }
            )

        if len(data) < num_per_page:
            return logs, True

        current_idx += 1
        time.sleep(page_sleep)

    logger.error(f"Failed to fetch logs for {gc_code}: exceeded max pages {MAX_LOGBOOK_PAGES}; not marking as crawled")
    return logs, False


def fetch_logs_for_cache(
    gc_code: str,
    token: str,
    page_sleep: float,
    cookie: str,
    accepted_log_types: Optional[set] = None,
) -> List[dict]:
    """Fetch logs for one cache. Kept for diagnostics and older callers."""
    logs, _ = fetch_logs_for_cache_result(
        gc_code,
        token,
        page_sleep,
        cookie,
        accepted_log_types=accepted_log_types,
    )
    return logs


def crawl_cache_group(
    db: DatabaseManager,
    group_name: str,
    caches: List[Tuple[str, Optional[int]]],
    today_str: str,
) -> Dict[str, int]:
    """按指定配置爬取一组 cache。"""
    cfg = PROFILES[group_name]
    cookie = cfg["COOKIES"]
    page_sleep = cfg["page_sleep"]

    success_count = 0
    logs_count = 0
    crawled_codes = []
    all_logs = []
    failed_caches = []
    LOG_UPLOAD_THRESHOLD = 2000

    consecutive_token_failures = 0
    MAX_CONSECUTIVE_TOKEN_FAILURES = 5
    MAX_PUBLIC_PAGE_RETRIES = 3
    consecutive_public_page_failures = 0
    MAX_CONSECUTIVE_PUBLIC_PAGE_FAILURES = 5

    logger.info(f"开始处理 {group_name} 组，共 {len(caches)} 个 cache")

    for i, (code, _geocache_type) in enumerate(caches):
        logger.info(f"[{group_name} {i + 1}/{len(caches)}] 处理: {code}")

        retry_count = 0
        max_retries = 1
        public_page_retries = 0
        success = False

        while retry_count <= max_retries and not success:
            try:
                try:
                    token = get_logbook_token(code, cookie)
                except AuthenticationError as e:
                    if not is_public_logbook_auth_error(e):
                        raise

                    public_page_retries += 1
                    if public_page_retries < MAX_PUBLIC_PAGE_RETRIES:
                        logger.warning(
                            f"  返回游客页，2 秒后重试: {code} "
                            f"({public_page_retries}/{MAX_PUBLIC_PAGE_RETRIES})"
                        )
                        time.sleep(2)
                        continue

                    consecutive_public_page_failures += 1
                    logger.error(
                        f"  返回游客页，已重试 {MAX_PUBLIC_PAGE_RETRIES} 次，跳过: {code} "
                        f"(连续 {consecutive_public_page_failures}/{MAX_CONSECUTIVE_PUBLIC_PAGE_FAILURES})"
                    )
                    if consecutive_public_page_failures >= MAX_CONSECUTIVE_PUBLIC_PAGE_FAILURES:
                        secret = "GEOCOOKIE_PREMIUM" if group_name == "premium" else "GEOCOOKIE_NONPREMIUM"
                        raise AuthenticationError(
                            f"Authentication failure detected: {consecutive_public_page_failures} consecutive "
                            f"caches returned public logbook page in {group_name} group. "
                            f"Run diagnose_auth.py in the failing environment and replace {secret} if rejected."
                        )
                    failed_caches.append(
                        {
                            "code": code,
                            "group": group_name,
                            "reason": "public_logbook_page",
                            "message": str(e),
                        }
                    )
                    break

                if not token:
                    consecutive_token_failures += 1
                    logger.warning(f"  无法获取 token (连续失败 {consecutive_token_failures}/{MAX_CONSECUTIVE_TOKEN_FAILURES})")

                    if consecutive_token_failures >= MAX_CONSECUTIVE_TOKEN_FAILURES:
                        raise AuthenticationError(
                            f"Authentication failure detected: {MAX_CONSECUTIVE_TOKEN_FAILURES} consecutive caches "
                            f"failed to get logbook token in {group_name} group. Cookie may be invalid."
                        )
                    failed_caches.append(
                        {
                            "code": code,
                            "group": group_name,
                            "reason": "token_missing",
                            "message": "get_logbook_token returned no token",
                        }
                    )
                    break

                consecutive_token_failures = 0
                consecutive_public_page_failures = 0

                cache_logs, crawl_complete = fetch_logs_for_cache_result(
                    code,
                    token,
                    page_sleep,
                    cookie,
                )

                if not crawl_complete:
                    retry_count += 1
                    if retry_count <= max_retries:
                        logger.warning(f"  logs 未完整获取，{code} 将在 1 秒后重试...")
                        time.sleep(1)
                        continue
                    logger.error(f"  logs 未完整获取，跳过更新 logs_crawled_at: {code}")
                    failed_caches.append(
                        {
                            "code": code,
                            "group": group_name,
                            "reason": "incomplete_logs",
                            "message": "logbook pages were not fetched completely",
                        }
                    )
                    break

                if cache_logs:
                    all_logs.extend(cache_logs)
                    logger.info(f"  获取 {len(cache_logs)} 条 logs")
                    success_count += 1
                else:
                    logger.info("  无 logs 数据")

                crawled_codes.append(code)
                success = True

            except (AuthenticationError, AccessChallengeError):
                raise
            except (psycopg2.OperationalError, psycopg2.InterfaceError) as e:
                retry_count += 1
                if retry_count <= max_retries:
                    logger.warning(f"  数据库连接出错: {e}，尝试重新连接...")
                    try:
                        db.reconnect()
                    except Exception:
                        pass
                    time.sleep(2)
                else:
                    logger.error(f"  数据库连接出错，重试次数已用完: {e}")
            except Exception as e:
                retry_count += 1
                if retry_count <= max_retries:
                    logger.warning(f"  出错: {e}，1 秒后重试...")
                    time.sleep(1)
                else:
                    logger.error(f"  出错: {e}，重试次数已用完")

        if len(all_logs) >= LOG_UPLOAD_THRESHOLD:
            if all_logs:
                inserted, updated = db.smart_upsert_logs(
                    all_logs,
                    complete_cache_codes=set(crawled_codes),
                )
                logs_count += (inserted + updated)
                logger.info(f"{group_name} 组处理 {len(all_logs)} 条原始 logs: 新增 {inserted} 条, 更新 {updated} 条 (净增 {inserted+updated} 条)")
                all_logs = []
            db.batch_update_logs_crawled_at(crawled_codes, today_str)
            crawled_codes = []
            db.commit()

    if all_logs:
        inserted, updated = db.smart_upsert_logs(
            all_logs,
            complete_cache_codes=set(crawled_codes),
        )
        logs_count += (inserted + updated)
        logger.info(f"{group_name} 组处理 {len(all_logs)} 条原始 logs: 新增 {inserted} 条, 更新 {updated} 条 (净增 {inserted+updated} 条)")
    if crawled_codes:
        db.batch_update_logs_crawled_at(crawled_codes, today_str)

    db.commit()

    logger.info(f"{group_name} 组处理完成: {success_count}个cache, 新增 logs {logs_count}")
    return {
        "success_count": success_count,
        "logs_count": logs_count,
        "failed_caches": failed_caches,
    }


def run_logs_crawler(
    full: bool = False,
    include_archived: bool = False,
    missing_log_id_only: bool = False,
    center_lat: Optional[float] = None,
    center_lng: Optional[float] = None,
    radius_km: Optional[float] = None,
):
    """Run incremental, monthly-stale, full, or ID-less-log refreshes."""
    radius_args = (center_lat, center_lng, radius_km)
    if any(value is not None for value in radius_args) and not all(
        value is not None for value in radius_args
    ):
        raise ValueError("radius arguments must be provided together")
    if radius_km is not None and radius_km <= 0:
        raise ValueError("radius_km must be greater than zero")

    db = DatabaseManager(DATABASE_URL)
    db.connect()

    try:
        if radius_km is not None:
            refresh_scope = f"半径全量（含归档，{radius_km:g} km）"
        elif missing_log_id_only:
            refresh_scope = "缺失 LogID 定向"
        elif include_archived:
            refresh_scope = "全量（含归档）"
        else:
            refresh_scope = "月度久未发现" if full else "增量"
        logger.info("加载%s cache 列表...", refresh_scope)
        caches = db.get_all_caches_to_crawl(
            full=full or radius_km is not None,
            include_archived=include_archived or radius_km is not None,
            missing_log_id_only=missing_log_id_only,
        )
        if radius_km is not None:
            caches = filter_caches_by_radius(caches, center_lat, center_lng, radius_km)
        premium_caches = [
            (code, geocache_type)
            for code, _lat, _lng, premium_only, geocache_type in caches
            if premium_only
        ]
        nonpremium_caches = [
            (code, geocache_type)
            for code, _lat, _lng, premium_only, geocache_type in caches
            if not premium_only
        ]
        logger.info(
            f"需要处理 {len(caches)} 个 cache，其中 premium {len(premium_caches)} 个，"
            f"nonpremium {len(nonpremium_caches)} 个"
        )

        today_str = datetime.now().strftime("%Y-%m-%d")
        premium_stats = crawl_cache_group(db, "premium", premium_caches, today_str)
        nonpremium_stats = crawl_cache_group(db, "nonpremium", nonpremium_caches, today_str)
        failed_caches = (
            premium_stats.get("failed_caches", [])
            + nonpremium_stats.get("failed_caches", [])
        )

        logger.info("=" * 50)
        logger.info(
            "Logs 爬取完成! "
            f"总计: {premium_stats['success_count'] + nonpremium_stats['success_count']}个cache, "
            f"总新增 logs: {premium_stats['logs_count'] + nonpremium_stats['logs_count']}"
        )
        logger.info(
            f"分组统计: premium {premium_stats['success_count']}个cache / logs {premium_stats['logs_count']}, "
            f"nonpremium {nonpremium_stats['success_count']}个cache / logs {nonpremium_stats['logs_count']}"
        )
        if failed_caches:
            logger.warning(f"Failed caches: {len(failed_caches)}")
            for item in failed_caches:
                logger.warning(
                    "Failed cache "
                    f"group={item.get('group')} code={item.get('code')} "
                    f"reason={item.get('reason')} message={item.get('message')}"
                )
        else:
            logger.info("Failed caches: 0")
        logger.info("=" * 50)

    except Exception:
        logger.exception("Logs 爬虫运行出错")
        raise
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Crawl Geocaching logbook events.")
    refresh_group = parser.add_mutually_exclusive_group()
    refresh_group.add_argument(
        "--full",
        action="store_true",
        help="Recrawl every non-deleted cache, including archived caches.",
    )
    refresh_group.add_argument(
        "--full-active",
        action="store_true",
        help="Recrawl active caches with no last found date or one older than a month.",
    )
    refresh_group.add_argument(
        "--missing-log-id",
        action="store_true",
        help="Recrawl only caches that currently contain logs without a LogID.",
    )
    parser.add_argument("--center-lat", type=float)
    parser.add_argument("--center-lng", type=float)
    parser.add_argument("--radius-km", type=float)
    args = parser.parse_args()
    radius_args = (args.center_lat, args.center_lng, args.radius_km)
    if any(v is not None for v in radius_args) and not all(v is not None for v in radius_args):
        parser.error("radius arguments must be provided together")
    if args.radius_km is not None and args.radius_km <= 0:
        parser.error("--radius-km must be greater than zero")
    if args.radius_km is not None and (args.full or args.full_active or args.missing_log_id):
        parser.error("radius mode cannot be combined with another refresh mode")
    try:
        run_logs_crawler(
            full=args.full or args.full_active,
            include_archived=args.full,
            missing_log_id_only=args.missing_log_id,
            center_lat=args.center_lat,
            center_lng=args.center_lng,
            radius_km=args.radius_km,
        )
    except Exception:
        logger.exception("crawl_logs failed")
        raise
