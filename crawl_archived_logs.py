#!/usr/bin/env python3
"""Command for resumable logbook collection of archived caches."""
import argparse
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from runtime_utils import load_project_env
from crawl_logs import (
    AuthenticationError, PROFILES, configure_crawler, fetch_logs_for_cache,
    fetch_logs_for_cache_result, get_logbook_token, logger,
)
from crawling.archived_log_crawler import (
    CrawlCache, append_failed, collect_group, filter_group, flush_batch, load_state,
    raise_for_failed_items, save_state, utc_now_iso,
)
from crawling.archived_log_summary import (
    ChangedCacheSummary, count_summary_changes, log_changed_cache_summary,
    merge_changed_cache_summary, summarize_changed_logs_by_cache,
)
from crawling.log_repository import CacheRow, DatabaseManager, get_archived_caches

DEFAULT_STATE_FILE = Path(__file__).with_name("crawl_archived_logs_state.json")
DEFAULT_FAILED_FILE = Path(__file__).with_name("crawl_archived_logs_failed.jsonl")


def parse_args() -> argparse.Namespace:
    def nonnegative_int(value: str) -> int:
        parsed = int(value)
        if parsed < 0:
            raise argparse.ArgumentTypeError("must be zero or greater")
        return parsed

    parser = argparse.ArgumentParser(
        description="Crawl logs for archived caches with retries, batching, and resume state."
    )
    parser.add_argument(
        "--limit",
        type=nonnegative_int,
        default=None,
        help="Optional maximum number of archived caches to crawl after filtering.",
    )
    parser.add_argument(
        "--only",
        choices=["all", "premium", "nonpremium"],
        default="all",
        help="Restrict the run to one cache group.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=50,
        help="Flush logs, logs_crawled_at, and checkpoint every N successfully crawled caches.",
    )
    parser.add_argument(
        "--cache-retries",
        type=int,
        default=3,
        help="Outer retry count for each cache. crawl_logs.py still performs its own request retries.",
    )
    parser.add_argument(
        "--retry-delay",
        type=float,
        default=5.0,
        help="Seconds to sleep between per-cache retry attempts.",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=DEFAULT_STATE_FILE,
        help="Checkpoint JSON file used for resume.",
    )
    parser.add_argument(
        "--failed-file",
        type=Path,
        default=DEFAULT_FAILED_FILE,
        help="JSONL file for caches that fail after all retries.",
    )
    parser.add_argument(
        "--reset-state",
        action="store_true",
        help="Ignore and overwrite the existing checkpoint state.",
    )
    parser.add_argument(
        "--no-resume",
        action="store_true",
        help="Do not skip completed codes from the checkpoint.",
    )
    parser.add_argument(
        "--skip-db-crawled",
        action="store_true",
        help="Skip archived caches whose logs_crawled_at is already set in Neon.",
    )
    parser.add_argument(
        "--start-after",
        default=None,
        help="Skip ordered cache codes through this code, useful for manual resume.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Only print cache counts and resume information without crawling.",
    )
    return parser.parse_args()


def crawl_one_cache(
    db: DatabaseManager,
    group_name: str,
    code: str,
    _old_lat: Optional[float],
    _old_lng: Optional[float],
) -> List[dict]:
    cfg = PROFILES[group_name]
    cookie = cfg["COOKIES"]
    page_sleep = cfg["page_sleep"]

    token = get_logbook_token(code, cookie)
    if not token:
        raise RuntimeError("missing_logbook_token")

    logs, complete = fetch_logs_for_cache_result(code, token, page_sleep, cookie)
    if not complete:
        raise RuntimeError("incomplete_logs")
    return logs


def crawl_group_resumable(
    db: DatabaseManager,
    group_name: str,
    caches: List[CrawlCache],
    args: argparse.Namespace,
    state: Dict[str, Any],
    today_str: str,
) -> Dict[str, int]:
    return collect_group(db, group_name, caches, args, state, today_str, crawl_one_cache)


def main() -> None:
    local_env = load_project_env(literal=True)
    args = parse_args()
    database_url = configure_crawler(legacy_premium=local_env)
    state = load_state(args.state_file, reset_state=args.reset_state)
    resume = not args.no_resume
    # A failed forced refresh must be retried even if an older checkpoint exists.
    completed_codes = set(state["completed"]).difference(state["failed"])

    db = DatabaseManager(database_url)
    db.connect()

    try:
        archived_caches = get_archived_caches(
            db,
            skip_db_crawled=args.skip_db_crawled,
            start_after=args.start_after,
        )
        premium_caches, nonpremium_caches = filter_group(
            archived_caches,
            args.only,
            completed_codes,
            resume=resume,
            limit=args.limit,
        )

        logger.info(
            "Archived logs run: selected %s, completed in state %s, premium todo %s, nonpremium todo %s",
            len(archived_caches),
            len(completed_codes),
            len(premium_caches),
            len(nonpremium_caches),
        )
        logger.info("State file: %s", args.state_file)
        logger.info("Failed file: %s", args.failed_file)

        if args.dry_run:
            save_state(args.state_file, state)
            return

        today_str = datetime.now().strftime("%Y-%m-%d")
        total_success = 0
        total_failed = 0
        total_changed_logs = 0
        total_changed_caches: ChangedCacheSummary = {}

        for group, caches in (("premium", premium_caches), ("nonpremium", nonpremium_caches)):
            if args.only not in ("all", group):
                continue
            stats = crawl_group_resumable(db, group, caches, args, state, today_str)
            total_success += stats["success_count"]
            total_failed += stats["failed_count"]
            total_changed_logs += stats["logs_count"]
            merge_changed_cache_summary(total_changed_caches, stats["changed_caches"])

        save_state(args.state_file, state)
        logger.info(
            "Archived logs run completed: success %s, failed %s, changed logs %s",
            total_success,
            total_failed,
            total_changed_logs,
        )
        log_changed_cache_summary("Archived logs run total", total_changed_caches)
        raise_for_failed_items(total_failed)
    finally:
        db.close()


if __name__ == "__main__":
    main()
