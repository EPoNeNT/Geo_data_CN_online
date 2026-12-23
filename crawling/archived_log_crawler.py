"""Resumable collection. Only committed complete logbooks may advance the checkpoint."""
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Tuple

import psycopg2

from runtime_utils import AuthenticationError, run_db_batch
from .archived_log_summary import (
    ChangedCacheSummary, count_summary_changes, log_changed_cache_summary,
    merge_changed_cache_summary, summarize_changed_logs_by_cache,
)
from .log_repository import CacheRow, DatabaseManager

logger = logging.getLogger("crawl_logs")
CrawlCache = Tuple[str, Optional[float], Optional[float]]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_state(path: Path, reset_state: bool) -> Dict[str, Any]:
    if reset_state or not path.exists():
        return {
            "version": 1,
            "createdAt": utc_now_iso(),
            "updatedAt": utc_now_iso(),
            "completed": {},
            "failed": {},
            "stats": {
                "success": 0,
                "failed": 0,
                "logsChanged": 0,
            },
        }

    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        backup = path.with_suffix(path.suffix + f".corrupt-{int(time.time())}")
        path.replace(backup)
        logger.warning("Checkpoint state was corrupt and was moved to %s", backup)
        return load_state(path, reset_state=True)

    state.setdefault("version", 1)
    state.setdefault("createdAt", utc_now_iso())
    state.setdefault("updatedAt", utc_now_iso())
    state.setdefault("completed", {})
    state.setdefault("failed", {})
    state.setdefault("stats", {})
    state["stats"].setdefault("success", len(state["completed"]))
    state["stats"].setdefault("failed", len(state["failed"]))
    state["stats"].setdefault("logsChanged", 0)
    return state


def save_state(path: Path, state: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    state["updatedAt"] = utc_now_iso()
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    tmp_path.replace(path)


def append_failed(path: Path, row: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def raise_for_failed_items(failed_count: int) -> None:
    if failed_count:
        raise SystemExit(1)


def filter_group(
    rows: List[CacheRow],
    only: str,
    completed_codes: set[str],
    resume: bool,
    limit: Optional[int] = None,
) -> Tuple[List[CrawlCache], List[CrawlCache]]:
    premium_caches: List[CrawlCache] = []
    nonpremium_caches: List[CrawlCache] = []
    eligible_count = 0

    for code, lat, lng, premium_only in rows:
        if resume and code in completed_codes:
            continue
        if premium_only and only not in {"all", "premium"}:
            continue
        if not premium_only and only not in {"all", "nonpremium"}:
            continue
        if limit is not None and eligible_count >= limit:
            break
        eligible_count += 1
        if premium_only and only in {"all", "premium"}:
            premium_caches.append((code, lat, lng))
        if not premium_only and only in {"all", "nonpremium"}:
            nonpremium_caches.append((code, lat, lng))

    return premium_caches, nonpremium_caches


def flush_batch(
    db: DatabaseManager,
    state: Dict[str, Any],
    state_file: Path,
    pending_logs: List[dict],
    pending_codes: List[str],
    pending_completed: Dict[str, Dict[str, Any]],
    today_str: str,
) -> Tuple[int, ChangedCacheSummary]:
    if not pending_logs and not pending_codes:
        return 0, {}

    def write_batch():
        summary = summarize_changed_logs_by_cache(db, pending_logs) if pending_logs else {}
        counts = db.write_log_batch(pending_logs, pending_codes, today_str)
        return summary, counts

    changed_cache_summary, (inserted, updated) = run_db_batch(db, write_batch)
    changed_logs = inserted + updated
    if pending_logs:
        logger.info(
            "Batch logs upserted: raw %s, inserted %s, updated %s, changed %s",
            len(pending_logs),
            inserted,
            updated,
            changed_logs,
        )
        candidate_changed_logs = count_summary_changes(changed_cache_summary)
        if changed_logs > 0:
            if candidate_changed_logs != changed_logs:
                logger.warning(
                    "Batch changed-log candidate count %s differs from actual changed count %s",
                    candidate_changed_logs,
                    changed_logs,
                )
                log_changed_cache_summary("Batch candidate", changed_cache_summary)
            else:
                log_changed_cache_summary("Batch actual", changed_cache_summary)
        elif candidate_changed_logs > 0:
            logger.info(
                "Batch changed-log candidates %s produced no actual DB changes",
                candidate_changed_logs,
            )

    for code in pending_completed:
        state.get("failed", {}).pop(code, None)
    state["stats"]["failed"] = len(state.get("failed", {}))
    state["completed"].update(pending_completed)
    state["stats"]["success"] = len(state["completed"])
    state["stats"]["logsChanged"] = state["stats"].get("logsChanged", 0) + changed_logs
    save_state(state_file, state)
    if changed_logs <= 0:
        return changed_logs, {}
    return changed_logs, changed_cache_summary


def fetch_with_retries(db, group, cache, args, fetch):
    attempts = max(1, args.cache_retries)
    for attempt in range(1, attempts + 1):
        try:
            return fetch(db, group, *cache), None
        except AuthenticationError:
            raise
        except Exception as error:
            last_error = repr(error)
            logger.warning("日志采集失败 %s (%s/%s): %s", cache[0], attempt, attempts, type(error).__name__)
            if isinstance(error, (psycopg2.OperationalError, psycopg2.InterfaceError)):
                try:
                    db.reconnect()
                except Exception:
                    logger.exception("数据库重连失败")
            if attempt < attempts:
                time.sleep(max(0.0, args.retry_delay))
    return None, dict(code=cache[0], group=group, failedAt=utc_now_iso(),
                      error=last_error, attempts=attempts)


def collect_group(db, group_name, caches, args, state, today_str, fetch):
    pending_logs = []
    pending_completed = {}
    changed_caches = {}
    success = failed = changed = 0
    batch_size = max(1, args.batch_size)

    def flush():
        if not pending_completed:
            return 0
        count, summary = flush_batch(db, state, args.state_file, pending_logs,
                                     list(pending_completed), pending_completed, today_str)
        merge_changed_cache_summary(changed_caches, summary)
        pending_logs.clear()
        pending_completed.clear()
        return count

    for index, cache in enumerate(caches, 1):
        code = cache[0]
        logger.info("[%s %s/%s] 处理: %s", group_name, index, len(caches), code)
        try:
            events, failure = fetch_with_retries(db, group_name, cache, args, fetch)
        except AuthenticationError:
            secret = "GEOCOOKIE_PREMIUM" if group_name == "premium" else "GEOCOOKIE_NONPREMIUM"
            logger.error("Authentication failed in %s group. Run diagnose-auth and check %s.", group_name, secret)
            flush()
            raise
        if failure is not None:
            failed += 1
            state["failed"][code] = failure
            state["stats"]["failed"] = len(state["failed"])
            append_failed(args.failed_file, failure)
            save_state(args.state_file, state)
            continue

        pending_logs.extend(events)
        pending_completed[code] = dict(group=group_name, completedAt=utc_now_iso(), logsFetched=len(events))
        success += 1
        if len(pending_completed) >= batch_size:
            changed += flush()

    changed += flush()
    logger.info("%s 组处理完成: 成功 %s, 失败 %s, changed logs %s", group_name, success, failed, changed)
    log_changed_cache_summary(f"{group_name} group", changed_caches)
    return dict(success_count=success, failed_count=failed, logs_count=changed, changed_caches=changed_caches)
