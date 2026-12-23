"""Candidate changes reported by the archived log collection command."""
from collections import defaultdict
import logging
from typing import Any, Dict, List

from .log_matching import (
    deduplicate_logs_by_log_id, index_events, legacy_log_key, legacy_log_matches, select_storage_events,
)
from .log_parser import FOUND_LOG_TYPE, log_date_sort_key, normalize_log_date_for_compare
from .log_repository import DatabaseManager

logger = logging.getLogger("crawl_logs")
ChangedCacheSummary = Dict[str, Dict[str, Any]]


def summarize_changed_logs_by_cache(
    db: DatabaseManager,
    new_logs: List[dict],
) -> ChangedCacheSummary:
    """Summarize the event-level writes that ``smart_upsert_logs`` will make."""
    if not new_logs:
        return {}

    new_logs = select_storage_events(deduplicate_logs_by_log_id(new_logs))
    gc_codes = list({log["GCCode"] for log in new_logs})
    existing_logs = db.get_existing_logs_for_caches(gc_codes)
    existing_by_log_id, legacy_by_key, singleton_by_key = index_events(existing_logs)

    summary: ChangedCacheSummary = defaultdict(
        lambda: {"raw": 0, "inserted": 0, "updated": 0, "details": []}
    )

    for log in new_logs:
        gc_code = log["GCCode"]
        user_name = log["UserName"]
        key = legacy_log_key(log)
        old_record = existing_by_log_id.get(log["LogID"])
        action = None
        reasons = []

        if old_record is not None:
            if legacy_log_matches(old_record, log) and old_record.get("user_name") == user_name:
                continue
            action = "update"
            reasons = ["event_fields_changed"]
        else:
            legacy_match = next(
                (row for row in legacy_by_key.get(key, []) if legacy_log_matches(row, log)),
                None,
            )
            if legacy_match is not None:
                action = "update"
                reasons = ["legacy_log_id_backfill"]
            else:
                singleton_row = singleton_by_key.get(key)
                if singleton_row is not None:
                    if log_date_sort_key(log["Visited"]) < log_date_sort_key(singleton_row["visited"]):
                        continue
                    action = "update"
                    reasons = ["singleton_latest_event"]
                else:
                    action = "insert"
                    reasons = ["missing"]

        if action == "insert":
            summary[gc_code]["raw"] += 1
            summary[gc_code]["inserted"] += 1
            summary[gc_code]["details"].append(
                {
                    "user": user_name,
                    "action": action,
                    "reasons": reasons,
                    "api": {
                        "visited": normalize_log_date_for_compare(log["Visited"]),
                        "favorite_point_used": bool(log.get("FavoritePointUsed", False)),
                        "is_ftf": bool(log.get("IsFTF", False)),
                        "log_type": log.get("LogType", FOUND_LOG_TYPE),
                    },
                }
            )
        elif action == "update":
            summary[gc_code]["raw"] += 1
            summary[gc_code]["updated"] += 1
            summary[gc_code]["details"].append(
                {
                    "user": user_name,
                    "action": action,
                    "reasons": reasons,
                }
            )

    return dict(summary)


def merge_changed_cache_summary(
    target: ChangedCacheSummary,
    source: ChangedCacheSummary,
) -> None:
    for code, counts in source.items():
        existing = target.setdefault(code, {"raw": 0, "inserted": 0, "updated": 0, "details": []})
        existing["raw"] += counts.get("raw", 0)
        existing["inserted"] += counts.get("inserted", 0)
        existing["updated"] += counts.get("updated", 0)
        existing["details"].extend(counts.get("details", []))


def log_changed_cache_summary(
    prefix: str,
    summary: ChangedCacheSummary,
    detail_limit_per_cache: int = 5,
) -> None:
    if not summary:
        logger.info("%s changed caches: 0", prefix)
        return

    logger.info("%s changed caches: %s", prefix, len(summary))
    for code in sorted(summary):
        counts = summary[code]
        logger.info(
            "%s changed cache: %s raw %s, inserted %s, updated %s",
            prefix,
            code,
            counts.get("raw", 0),
            counts.get("inserted", 0),
            counts.get("updated", 0),
        )
        for detail in counts.get("details", [])[:detail_limit_per_cache]:
            changes = []
            db_record = detail.get("db") or {}
            api_record = detail.get("api") or {}
            for field in detail.get("reasons", []):
                if field == "duplicate_count":
                    changes.append(f"duplicate_count={db_record.get('duplicate_count')}")
                elif field == "missing":
                    changes.append("missing")
                else:
                    changes.append(f"{field}: {db_record.get(field)} -> {api_record.get(field)}")
            logger.info(
                "%s changed log: %s user=%s action=%s changes=%s",
                prefix,
                code,
                detail.get("user"),
                detail.get("action"),
                "; ".join(changes),
            )


def count_summary_changes(summary: ChangedCacheSummary) -> int:
    return sum(
        int(counts.get("inserted", 0)) + int(counts.get("updated", 0))
        for counts in summary.values()
    )
