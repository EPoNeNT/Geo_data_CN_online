"""Logbook token requests, page validation and complete pagination."""
import logging
import re
import time

import requests

from runtime_utils import (
    AccessChallengeError, AuthenticationError, is_login_url, looks_like_login_page,
    looks_like_public_geocaching_page,
)
from .log_parser import parse_log_item

logger = logging.getLogger("crawl_logs")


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


def request_token(gc_code, active_session, max_retries):
    """获取 logbook token。"""
    url = f"https://www.geocaching.com/seek/cache_details.aspx?wp={gc_code}"
    headers = make_headers()

    for attempt in range(max_retries):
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
                if attempt == max_retries - 1:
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


def request_page(active_session, url, headers, gc_code):
    max_retries = 3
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
                return data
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
    logger.error("获取 logs 失败 %s: 在重试 %s 次后依然无法连接服务器", gc_code, max_retries)
    return None


def fetch_pages(gc_code, token, page_sleep, active_session, max_pages, accepted_log_types):
    """Fetch every log event for one cache unless a caller explicitly filters."""

    logs = []
    current_idx = 1
    num_per_page = 100

    headers = make_headers()
    headers["Referer"] = f"https://www.geocaching.com/seek/geocache_logs.aspx?code={gc_code}"

    for _ in range(max_pages):
        url = (
            "https://www.geocaching.com/seek/geocache.logbook?"
            f"tkn={token}&idx={current_idx}&num={num_per_page}"
            "&sp=false&sf=false&showOwnerOnly=false&decrypt=false"
        )
        data = request_page(active_session, url, headers, gc_code)
        if data is None:
            return logs, False
        if not data:
            return logs, True

        for item in data:
            log_type = item.get("LogType")
            if accepted_log_types is not None and log_type not in accepted_log_types:
                continue
            event = parse_log_item(gc_code, item)
            if event is None:
                logger.error("Logbook row has no usable LogID: cache=%s type=%s", gc_code, log_type)
                return logs, False
            logs.append(event)

        if len(data) < num_per_page:
            return logs, True

        current_idx += 1
        time.sleep(page_sleep)

    logger.error(f"Failed to fetch logs for {gc_code}: exceeded max pages {max_pages}; not marking as crawled")
    return logs, False
