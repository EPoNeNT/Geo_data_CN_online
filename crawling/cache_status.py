"""Validate missing cache statuses only inside the completed scan area."""
import logging
import random
import re
import time
from typing import Optional

from runtime_utils import looks_like_login_page
from . import cache_api

logger = logging.getLogger(__name__)
CACHE_DELETED_STATUS = 404
ARCHIVED_CHECK_LIMIT = 100  # 潜在归档检查数量上限，超过则跳过（防大量误判）


def _page_marks_cache_archived(text: str) -> bool:
    """检测详情页 HTML 是否明确标记 cache 为已归档。

    基于真实归档页面（GC1036Q / GC1039P / GC10435 / GC9ZYE5）验证的特征：
    归档横幅元素 id="ctl00_ContentBody_archivedMessage" 及其内文案
    "This cache has been archived"；有效 cache 页面（GCW5Y9）不含此元素。

    preview API 对已归档 cache 返回 404，但 404 也可能由其它原因导致
    （如部分仍有效的 cache），因此不能仅凭 API 404 判定归档，
    必须以页面上的归档标记为准。
    """
    return bool(
        re.search(r'id="ctl00_ContentBody_archivedMessage"', text, re.IGNORECASE)
        or re.search(r"This cache has been archived", text, re.IGNORECASE)
        # 锁定（locked）状态与归档等价：横幅元素 ctl00_ContentBody_lockedMessage
        # 及文案 "This cache has been locked, but it is available for viewing."
        or re.search(r'id="ctl00_ContentBody_lockedMessage"', text, re.IGNORECASE)
        or re.search(r"This cache has been locked", text, re.IGNORECASE)
    )


def check_cache_status_via_detail_page(gc_code: str) -> Optional[int]:
    """直接请求 cache 详情页判断状态（preview API 已失效，详情页为唯一可靠来源）。

    返回: 2=已归档, 404=已删除, 0=有效/其它；全部请求失败返回 None。
    判断依据（实测验证）：
      - HTTP 200 + 归档横幅元素 ctl00_ContentBody_archivedMessage → 已归档
      - HTTP 200 + 无横幅 → 有效
      - HTTP 404 → 已删除

    Premium-only cache 在非 premium 登录态下返回受限页（title 为
    "Premium Member Only Cache"，无横幅），不能据此判定为有效，
    需继续尝试 premium cookie。
    """
    urls = [
        f"https://www.geocaching.com/geocache/{gc_code}",
        f"https://www.geocaching.com/seek/cache_details.aspx?wp={gc_code}",
    ]
    # 收集各 cookie 的判定结果，全部尝试完后优先 premium cookie 的结果
    candidates: dict[str, int] = {}
    for url in urls:
        for label, cookie in (("nonpremium", cache_api._RAW_NONPREMIUM_COOKIE), ("premium", cache_api._RAW_PREMIUM_COOKIE)):
            if not cookie:
                continue
            try:
                resp = cache_api.get_session_for_cookie(cookie).get(url, headers={
                    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "referer": "https://www.geocaching.com/play/map",
                    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                }, timeout=15, allow_redirects=True)
                if resp.status_code == 404:
                    candidates[label] = CACHE_DELETED_STATUS
                    continue
                if resp.status_code != 200 or "geocache" not in resp.url:
                    continue
                if looks_like_login_page(resp.url, resp.text):
                    continue
                # Premium-only 受限页：title 为 "…Premium Member Only Cache"，
                # 无真实内容，不能作为"有效"依据（真实页面 title 为 "GCxxxx …"，不受影响）
                if re.search(r"<title>[^<]*Premium Member Only Cache", resp.text, re.IGNORECASE):
                    continue
                if _page_marks_cache_archived(resp.text):
                    return 2
                candidates[label] = 0
            except Exception:
                continue

    # 优先采用 premium cookie 的判定（能访问受限 cache 的真实状态）
    for label in ("premium", "nonpremium"):
        if label in candidates:
            return candidates[label]
    return None


def within_scan(row, bounds):
    if not row or not bounds:
        return True
    lat, lng = row.get("latitude"), row.get("longitude")
    if lat is None or lng is None:
        return True
    return any(south <= lat <= north and west <= lng <= east
               for north, west, south, east in bounds)


def check_missing(db, existing, missing, bounds):
    candidates = [code for code in missing if within_scan(existing.get(code), bounds)]
    logger.info("未出现 %s 个藏点，扫描范围内待核对 %s 个", len(missing), len(candidates))
    if len(candidates) > ARCHIVED_CHECK_LIMIT:
        logger.warning("待核对数量超过 %s，跳过归档检查", ARCHIVED_CHECK_LIMIT)
        return set()

    updates = []
    failed = 0
    for code in candidates:
        row = existing.get(code)
        old = row.get("cache_status") if row else None
        if old == CACHE_DELETED_STATUS:
            continue
        status = check_cache_status_via_detail_page(code)
        if status is None:
            failed += 1
            logger.warning("%s 详情页检查失败，保留原状态", code)
        elif row and status != old and (status in (2, CACHE_DELETED_STATUS)
                                        or old in (2, CACHE_DELETED_STATUS)):
            updates.append((code, status))
            logger.info("%s 状态从 %s 更新为 %s", code, old, status)
        time.sleep(random.uniform(0.5, 1.0))

    if updates:
        db.save_status_batch(updates)
    logger.info("归档检查完成，更新 %s 个，检查失败 %s 个", len(updates), failed)
    return {code for code, _ in updates}
