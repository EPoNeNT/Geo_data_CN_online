"""Ordinary logbook collection, account failure limits and batch commits."""
from datetime import datetime
import logging
import math
import time

import psycopg2

from runtime_utils import AccessChallengeError, AuthenticationError, run_db_batch
from .log_api import is_public_logbook_auth_error

logger = logging.getLogger("crawl_logs")
LOG_UPLOAD_THRESHOLD = 2000
MAX_CONSECUTIVE_FAILURES = 5
MAX_PUBLIC_PAGE_RETRIES = 3


class GroupFetcher:
    """Count consecutive failures separately for each account."""

    def __init__(self, group, profile, get_token, fetch_logs):
        self.group = group
        self.cookie = profile["COOKIES"]
        self.page_sleep = profile["page_sleep"]
        self.get_token = get_token
        self.fetch_logs = fetch_logs
        self.token_failures = 0
        self.public_failures = 0
        self.failed = []

    def record_failure(self, code, reason, message):
        self.failed.append(dict(code=code, group=self.group, reason=reason, message=message))

    def collect(self, db, code):
        """Return complete events, including an empty list, or None on failure."""
        retries = public_retries = 0
        while retries <= 1:
            try:
                try:
                    token = self.get_token(code, self.cookie)
                except AuthenticationError as error:
                    if not is_public_logbook_auth_error(error):
                        raise
                    public_retries += 1
                    if public_retries < MAX_PUBLIC_PAGE_RETRIES:
                        logger.warning("游客页 %s，2 秒后重试 (%s/%s)", code, public_retries, MAX_PUBLIC_PAGE_RETRIES)
                        time.sleep(2)
                        continue
                    self.public_failures += 1
                    if self.public_failures >= MAX_CONSECUTIVE_FAILURES:
                        secret = "GEOCOOKIE_PREMIUM" if self.group == "premium" else "GEOCOOKIE_NONPREMIUM"
                        raise AuthenticationError(
                            f"Authentication failure detected: {self.public_failures} consecutive "
                            f"caches returned public logbook page in {self.group} group. "
                            f"Run diagnose_auth.py in the failing environment and replace {secret} if rejected."
                        ) from error
                    self.record_failure(code, "public_logbook_page", str(error))
                    return None

                if not token:
                    self.token_failures += 1
                    if self.token_failures >= MAX_CONSECUTIVE_FAILURES:
                        raise AuthenticationError(
                            f"Authentication failure detected: {self.token_failures} consecutive caches "
                            f"failed to get logbook token in {self.group} group. Cookie may be invalid."
                        )
                    self.record_failure(code, "token_missing", "get_logbook_token returned no token")
                    return None

                self.token_failures = self.public_failures = 0
                events, complete = self.fetch_logs(code, token, self.page_sleep, self.cookie)
                if complete:
                    return events
                if retries:
                    self.record_failure(code, "incomplete_logs", "logbook pages were not fetched completely")
                    return None
                logger.warning("日志未完整获取，%s 将在 1 秒后重试", code)
                time.sleep(1)
            except (AuthenticationError, AccessChallengeError):
                raise
            except (psycopg2.OperationalError, psycopg2.InterfaceError) as error:
                logger.warning("数据库连接出错 %s: %s", code, type(error).__name__)
                if not retries:
                    try:
                        db.reconnect()
                    except Exception:
                        logger.warning("数据库重连失败")
                    time.sleep(2)
            except Exception as error:
                logger.warning("日志采集失败 %s: %s", code, type(error).__name__)
                if not retries:
                    time.sleep(1)
            retries += 1
        return None


def collect_group(db, group_name, caches, today_str, profile, get_token, fetch_logs):
    fetcher = GroupFetcher(group_name, profile, get_token, fetch_logs)
    codes, events = [], []
    success_count = logs_count = 0

    def flush():
        if not codes:
            return 0
        inserted, updated = run_db_batch(db, lambda: db.write_log_batch(events, codes, today_str))
        logger.info("%s batch committed: %s logs, %s inserted, %s updated",
                    group_name, len(events), inserted, updated)
        events.clear()
        codes.clear()
        return inserted + updated

    for index, (code, _) in enumerate(caches, 1):
        logger.info("[%s %s/%s] 处理: %s", group_name, index, len(caches), code)
        rows = fetcher.collect(db, code)
        if rows is None:
            continue
        codes.append(code)
        if rows:
            events.extend(rows)
            success_count += 1
        if len(events) >= LOG_UPLOAD_THRESHOLD:
            logs_count += flush()
    logs_count += flush()
    return {"success_count": success_count, "logs_count": logs_count, "failed_caches": fetcher.failed}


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


def run_groups(db, crawl_cache_group, full, include_archived, missing_log_id_only,
               center_lat, center_lng, radius_km):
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
