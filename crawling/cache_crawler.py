"""Scan map grids, commit each changed page, then reconcile missing caches."""
from collections import Counter
from contextlib import contextmanager
import logging
import random
import time

from runtime_utils import run_db_batch
from . import cache_api, cache_status
from .cache_parser import changed_fields, process_cache_item
from .cache_repository import DatabaseManager

logger = logging.getLogger(__name__)

PAGE_SIZE = 1000
PAGE_COUNT_LIMIT = 10
PAGE_SLEEP = 4
CACHE_COUNT_RETRY_MAX = 3
CACHE_COUNT_RETRY_DELAY = 10
# Bounds are north, west, south, east. The map endpoint uses a different order.
CRAWL_GRIDS = [
    ("G1 36-55N, 72-137E", (55.0, 72.0, 36.0, 137.0)),
    ("G2 17-36N, 72-120.75E", (36.0, 72.0, 17.0, 120.75)),
    ("G3 17-31.25N, 120.75-137E", (31.25, 120.75, 17.0, 137.0)),
    ("G4 31.25-36N, 120.75-134.96875E", (36.0, 120.75, 31.25, 134.96875)),
]


def backfill_missing_coordinates(db: DatabaseManager) -> int:
    codes = db.missing_coordinate_codes()
    updates = []
    for code in codes:
        detail = cache_api._fetch_detail_page_jsonld(code)
        if detail is None:
            logger.warning("坐标回填失败，保留原记录 %s", code)
        else:
            loc = detail["location"]
            updates.append((round(float(loc["latitude"]), 6), round(float(loc["longitude"]), 6),
                            detail.get("owner_guid") or None, code))
        time.sleep(random.uniform(0.5, 1.0))
    if updates:
        db.save_coordinates(updates)
    logger.info("坐标回填完成，成功更新 %s/%s 个藏点", len(updates), len(codes))
    return len(updates)


class CacheCrawler:
    """Keep per-run state across overlapping grids. The caller owns the connection."""

    def __init__(self, db: DatabaseManager, fetch_page):
        self.db = db
        self.fetch_page = fetch_page
        self.records = {}
        self.seen = set()
        self.new = set()
        self.updated = set()
        self.elapsed = Counter()
        self.counts = Counter()

    @contextmanager
    def measure(self, step):
        start = time.perf_counter()
        try:
            yield
        finally:
            self.elapsed[step] += time.perf_counter() - start
            self.counts[step] += 1

    def read_page(self, name, bounds, skip, total):
        north, west, south, east = bounds
        for retry in range(CACHE_COUNT_RETRY_MAX + 1):
            if retry:
                logger.warning("网格 %s skip=%s 返回空页，%s 秒后重试 (%s/%s)",
                               name, skip, CACHE_COUNT_RETRY_DELAY, retry, CACHE_COUNT_RETRY_MAX)
                time.sleep(CACHE_COUNT_RETRY_DELAY)
            with self.measure("fetch"):
                data = self.fetch_page(north, east, south, west, skip)
            page = (data or {}).get("pageProps", {}).get("searchResults", {})
            # A transient empty response must not replace a known positive total.
            if page.get("total") not in (None, 0):
                total = page["total"]
            if total is not None and total > PAGE_SIZE * PAGE_COUNT_LIMIT:
                raise RuntimeError(f"网格 {name} 总数 {total} 超过 API 上限，请拆分网格后重试")
            if page.get("results"):
                return page["results"], total
        raise RuntimeError(f"网格 {name} skip={skip} 重试 {CACHE_COUNT_RETRY_MAX} 次后仍返回 0 个结果")

    def collect_changes(self, items, bounds):
        north, west, south, east = bounds
        changes = []
        added = 0
        for item in items:
            row = process_cache_item(item, south, north, west, east)
            if not row:
                continue
            code = row["code"]
            self.seen.add(code)
            previous = self.records.get(code)
            if previous is None:
                added += 1
                self.new.add(code)
            else:
                fields = list(changed_fields(previous, row))
                if not fields:
                    continue
                if logger.isEnabledFor(logging.INFO):
                    diff = " | ".join(f"{k}: {previous.get(k)!r} → {row[k]!r}" for k in fields)
                    logger.info("  [更新] %s: %s", code, diff)
                if row["premium_only"]:
                    row["latitude"] = previous.get("latitude")
                    row["longitude"] = previous.get("longitude")
                row["owner_guid"] = cache_api._resolve_owner_guid(previous, row, code)
                self.updated.add(code)
            changes.append(row)
            self.records[code] = row
        return changes, added

    def fill_owner_guids(self, changes):
        attempted = resolved = 0
        for row in changes:
            code = row["code"]
            if code in self.new and not row.get("owner_guid"):
                attempted += 1
                guid = cache_api._extract_owner_guid_from_detail_page(code, row["premium_only"])
                if guid:
                    row["owner_guid"] = guid
                    resolved += 1
        if attempted:
            logger.info("回填 %s/%s 个新藏点的 owner GUID", resolved, attempted)

    def scan_grid(self, name, bounds):
        total = None
        scanned = added = updated = 0
        start = time.perf_counter()
        for index in range(PAGE_COUNT_LIMIT):
            skip = index * PAGE_SIZE
            items, total = self.read_page(name, bounds, skip, total)
            scanned += len(items)
            logger.info("网格 %s skip=%s 获取 %s 个，累计 %s，总数 %s", name, skip, len(items), scanned, total)
            with self.measure("process"):
                changes, new_count = self.collect_changes(items, bounds)
                added += new_count
                updated += len(changes) - new_count
            with self.measure("guid"):
                self.fill_owner_guids(changes)
            with self.measure("upsert"):
                if changes:
                    run_db_batch(self.db, lambda: self.db.upsert_caches_batch(changes))
            if len(items) < PAGE_SIZE or (total is not None and scanned >= total):
                break
            if index + 1 == PAGE_COUNT_LIMIT:
                raise RuntimeError(f"网格 {name} 达到分页上限但仍未爬完，请拆分网格后重试")
            time.sleep(PAGE_SLEEP)
        if total is not None and total < PAGE_SIZE * PAGE_COUNT_LIMIT and scanned != total:
            logger.warning("网格 %s 爬取 %s 与 API total %s 不一致", name, scanned, total)
        logger.info("网格 %s 完成，新增 %s，更新 %s，耗时 %.1fs", name, added, updated, time.perf_counter() - start)

    def run(self, grids):
        with self.measure("load"):
            self.records = self.db.get_existing_caches()
            original = {code for code, row in self.records.items() if row.get("cache_status") != 2}
        bounds_scanned = []
        with self.measure("grids"):
            for name, bounds in grids:
                self.scan_grid(name, bounds)
                bounds_scanned.append(bounds)
                time.sleep(PAGE_SLEEP)

        # Never infer missing caches from a scan that failed partway through.
        with self.measure("archive"):
            self.updated.update(cache_status.check_missing(
                self.db, self.records, original - self.seen, bounds_scanned
            ))
        with self.measure("backfill"):
            backfill_missing_coordinates(self.db)
        logger.info("本轮爬取完成，新增 %s，更新 %s", len(self.new), len(self.updated))
        logger.info("[耗时汇总] %s", " | ".join(
            f"{step}={duration:.1f}s ({self.counts[step]}次)" for step, duration in self.elapsed.items()
        ))
