#!/usr/bin/env python3
"""Log crawler command, account configuration and public diagnostic helpers."""
import argparse
import logging
import os
from typing import Dict, List, Optional, Tuple

import requests

from runtime_utils import (
    AuthenticationError, AccessChallengeError, create_geocaching_session,
    looks_like_public_geocaching_page, looks_like_login_page, is_login_url,
    minimize_cookie_value, optional_cookie, require_cookie, require_env, setup_logging,
)
from crawling.log_api import fetch_pages, is_public_logbook_auth_error, make_headers, request_token
from crawling.log_crawler import collect_group, filter_caches_by_radius, run_groups
from crawling.log_matching import (
    deduplicate_logs_by_log_id, legacy_log_key, legacy_log_matches, select_storage_events,
)
from crawling.log_parser import (
    ATTENDED_LOG_TYPE, FOUND_LOG_TYPE, FTF_MARKER_RE, SINGLETON_LOG_TYPES, format_date,
    is_ftf_log_text, log_date_sort_key, normalize_log_date_for_compare, normalize_log_id,
)
from crawling.log_repository import DatabaseManager

logger = logging.getLogger("crawl_logs")
DATABASE_URL = os.getenv("DATABASE_URL")
MAX_RETRIES = 3
MAX_LOGBOOK_PAGES = int(os.getenv("LOGBOOK_MAX_PAGES", "1000"))
NONPREMIUM_COOKIE = optional_cookie("GEOCOOKIE_NONPREMIUM", "GEOCACHING_COOKIE")
PREMIUM_COOKIE = optional_cookie("GEOCOOKIE_PREMIUM")


_cookie_sessions = {}


def __getattr__(name):
    if name == "session":
        return get_session_for_cookie(NONPREMIUM_COOKIE)
    raise AttributeError(name)


def get_session_for_cookie(cookie: str) -> requests.Session:
    """Reuse a cookie jar per account without mixing Premium and Basic state."""
    cookie = minimize_cookie_value(cookie)
    if cookie not in _cookie_sessions:
        profile = "nonpremium" if cookie == NONPREMIUM_COOKIE else "premium" if cookie == PREMIUM_COOKIE else None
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


def configure_crawler(*, legacy_premium=False):
    """Validate at startup. Only the archive command accepts a legacy Premium fallback."""
    global NONPREMIUM_COOKIE, PREMIUM_COOKIE, MAX_LOGBOOK_PAGES
    setup_logging("crawl_logs.log")
    database_url = require_env("DATABASE_URL")
    ordinary = require_cookie("GEOCOOKIE_NONPREMIUM", "GEOCACHING_COOKIE")
    premium_names = ("GEOCOOKIE_PREMIUM", "GEOCACHING_COOKIE") if legacy_premium else ("GEOCOOKIE_PREMIUM",)
    premium = require_cookie(*premium_names)
    MAX_LOGBOOK_PAGES = int(os.getenv("LOGBOOK_MAX_PAGES", "1000"))
    NONPREMIUM_COOKIE, PREMIUM_COOKIE = ordinary, premium
    PROFILES["nonpremium"]["COOKIES"] = ordinary
    PROFILES["premium"]["COOKIES"] = premium
    return database_url


def get_logbook_token(gc_code: str, cookie: str) -> Optional[str]:
    return request_token(gc_code, get_session_for_cookie(cookie), MAX_RETRIES)


def fetch_logs_for_cache_result(
    gc_code: str,
    token: str,
    page_sleep: float,
    cookie: str,
    accepted_log_types: Optional[set] = None,
) -> Tuple[List[dict], bool]:
    """Fetch every log event for one cache unless a caller explicitly filters."""
    return fetch_pages(gc_code, token, page_sleep, get_session_for_cookie(cookie),
                       MAX_LOGBOOK_PAGES, accepted_log_types)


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
    return collect_group(db, group_name, caches, today_str, PROFILES[group_name],
                         get_logbook_token, fetch_logs_for_cache_result)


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

    database_url = configure_crawler()
    db = DatabaseManager(database_url)
    db.connect()

    try:
        run_groups(db, crawl_cache_group, full, include_archived, missing_log_id_only,
                   center_lat, center_lng, radius_km)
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
