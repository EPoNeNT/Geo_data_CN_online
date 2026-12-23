#!/usr/bin/env python3
"""Cache crawler command and compatibility imports for local diagnostics."""
import logging
import os
import time
from typing import Optional

from runtime_utils import (
    AuthenticationError, create_geocaching_session, require_env, run_db_batch, setup_logging,
)
from crawling import cache_api
from crawling.cache_api import (
    MAP_PAGE_URL, MAP_VERSION_OVERRIDE, MAX_RETRIES, VERSION, _SESSIONS,
    _extract_owner_guid_from_detail_page, _fetch_detail_page_jsonld, _resolve_owner_guid,
    detect_map_version, normalize_map_version, raw_cookies,
)
from crawling.cache_crawler import (
    CACHE_COUNT_RETRY_DELAY, CACHE_COUNT_RETRY_MAX, CRAWL_GRIDS, PAGE_COUNT_LIMIT,
    PAGE_SIZE, PAGE_SLEEP, CacheCrawler, backfill_missing_coordinates,
)
from crawling.cache_parser import (
    ALLOWED_COUNTRIES, _extract_owner_guid_from_html, cache_metadata_changed,
    normalize_cache_field, normalize_datetime_value, process_cache_item,
)
from crawling.cache_repository import DatabaseManager
from crawling.cache_status import (
    ARCHIVED_CHECK_LIMIT, CACHE_DELETED_STATUS, _page_marks_cache_archived,
    check_cache_status_via_detail_page,
)

logger = logging.getLogger(__name__)
DATABASE_URL = os.getenv("DATABASE_URL")


def __getattr__(name):
    if name == "session":
        return get_session_for_cookie(cache_api.COOKIE)
    if name in {"COOKIE", "PREMIUM_COOKIE", "_RAW_NONPREMIUM_COOKIE", "_RAW_PREMIUM_COOKIE", "_DETECTED_MAP_VERSION"}:
        return getattr(cache_api, name)
    raise AttributeError(name)


def get_session_for_cookie(cookie: str):
    return cache_api.get_session_for_cookie(cookie, create_geocaching_session)


def safe_fetch(max_lat: float, max_lng: float, min_lat: float, min_lng: float, skip: int = 0) -> Optional[dict]:
    return cache_api.fetch_map_page(
        get_session_for_cookie, detect_map_version, max_lat, max_lng, min_lat, min_lng, skip
    )


def run_crawler():
    setup_logging("crawl_caches.log")
    database_url = require_env("DATABASE_URL")
    cache_api.configure_accounts()
    start = time.perf_counter()
    db = DatabaseManager(database_url)
    db.connect()
    try:
        CacheCrawler(db, safe_fetch).run(CRAWL_GRIDS)
        logger.info("全程总计 %.1fs", time.perf_counter() - start)
    finally:
        db.close()


if __name__ == "__main__":
    try:
        run_crawler()
    except Exception:
        logger.exception("crawl_caches failed")
        raise
