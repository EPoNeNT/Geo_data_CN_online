"""Map pagination requests, version detection and cache detail requests."""
import logging
import os
import re
import time
from typing import Optional

import requests

from runtime_utils import (
    AuthenticationError, create_geocaching_session, is_login_url, looks_like_login_page,
    minimize_cookie_value, optional_cookie, require_cookie,
)
from .cache_parser import _extract_owner_guid_from_html, parse_coordinates

logger = logging.getLogger(__name__)
COOKIE = optional_cookie("GEOCOOKIE_NONPREMIUM", "GEOCACHING_COOKIE")
PREMIUM_COOKIE = optional_cookie("GEOCOOKIE_PREMIUM")


def raw_cookies():
    ordinary = os.getenv("GEOCOOKIE_NONPREMIUM") or os.getenv("GEOCACHING_COOKIE") or ""
    premium = os.getenv("GEOCOOKIE_PREMIUM") or ""
    return tuple(value.strip().strip('"').strip("'") for value in (ordinary, premium))


_RAW_NONPREMIUM_COOKIE, _RAW_PREMIUM_COOKIE = raw_cookies()
VERSION = "20260403.2.3046"
MAP_VERSION_OVERRIDE = os.environ.get("GEOCACHING_MAP_VERSION")
MAP_PAGE_URL = (
    "https://www.geocaching.com/play/map?"
    "undefined=&lat=22.557646164617534&lng=113.98289150000005&"
    "mlat=22.55679369907677&mlng=113.99826049804688&zoom=12&r=10&"
    "box=22.689418753538202%2C113.7689208984375%2C22.42594516815436%2C114.19670104980469&"
    "st=N+22%C2%B0+33.459%27+E+113%C2%B0+58.973%27&ot=coords"
)
MAX_RETRIES = 3
_DETECTED_MAP_VERSION = None

# Keep a separate cookie jar for each account.  The global alias is retained for
# diagnostic compatibility with callers that inspect ``session``.
_SESSIONS = {}


def get_session_for_cookie(cookie: str, factory=create_geocaching_session):
    normalized = minimize_cookie_value(cookie or "")
    if normalized not in _SESSIONS:
        profile = "nonpremium" if normalized == COOKIE else None
        _SESSIONS[normalized] = factory(normalized, profile=profile)
    return _SESSIONS[normalized]


def configure_accounts():
    global COOKIE, PREMIUM_COOKIE, _RAW_NONPREMIUM_COOKIE, _RAW_PREMIUM_COOKIE
    COOKIE = require_cookie("GEOCOOKIE_NONPREMIUM", "GEOCACHING_COOKIE")
    PREMIUM_COOKIE = optional_cookie("GEOCOOKIE_PREMIUM")
    _RAW_NONPREMIUM_COOKIE, _RAW_PREMIUM_COOKIE = raw_cookies()


def normalize_map_version(raw_version: Optional[str]) -> Optional[str]:
    """标准化地图版本号，兼容 release- 前缀。"""
    if not raw_version:
        return None

    version = str(raw_version).strip().strip('"').strip("'")
    if version.startswith("release-"):
        version = version[len("release-"):]
    return version or None


def detect_map_version(force_refresh: bool = False) -> str:
    """自动检测 geocaching 地图页使用的 release 版本。"""
    global _DETECTED_MAP_VERSION

    override_version = normalize_map_version(MAP_VERSION_OVERRIDE)
    if override_version:
        return override_version

    if _DETECTED_MAP_VERSION and not force_refresh:
        return _DETECTED_MAP_VERSION

    headers = {
        "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
        "accept-language": "zh-CN,zh;q=0.9,en;q=0.8",
        "cache-control": "no-cache",
        "pragma": "no-cache",
        "sec-ch-ua": '"Chromium";v="146", "Not-A.Brand";v="24", "Google Chrome";v="146"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-fetch-dest": "document",
        "sec-fetch-mode": "navigate",
        "sec-fetch-site": "none",
        "sec-fetch-user": "?1",
        "upgrade-insecure-requests": "1",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36",
    }

    try:
        response = get_session_for_cookie(COOKIE).get(MAP_PAGE_URL, headers=headers, timeout=20)
    except requests.RequestException as exc:
        raise RuntimeError(
            f"Failed to fetch map page while detecting map version: network error: {exc}"
        ) from exc

    try:
        response.raise_for_status()
    except requests.HTTPError as exc:
        if response.status_code in {401, 403}:
            raise AuthenticationError(
                f"Authentication failed while detecting map version: HTTP {response.status_code}"
            ) from exc
        raise RuntimeError(
            f"Failed to fetch map page while detecting map version: HTTP {response.status_code}"
        ) from exc

    page_text = response.text

    if looks_like_login_page(response.url, page_text):
        raise AuthenticationError(
            "Authentication failed while detecting map version: redirected to login page"
        )

    patterns = [
        r"/_next/data/release-([^/]+)/en/play/map\.json",
        r'"buildId":"(release-[^"]+)"',
        r'"buildId":"([^"]+)"',
        r"sentry-release=release-([0-9.]+)",
        r"release-([0-9]{8}\.[0-9]+\.[0-9]+)",
    ]

    for pattern in patterns:
        match = re.search(pattern, page_text)
        if match:
            version = normalize_map_version(match.group(1))
            if version:
                _DETECTED_MAP_VERSION = version
                logger.info(f"自动检测到地图版本: {version}")
                return version

    raise RuntimeError("Map page structure changed: buildId not found in map page response")


def fetch_map_page(session_for_cookie, detect_map_version, max_lat: float, max_lng: float, min_lat: float, min_lng: float, skip: int = 0) -> Optional[dict]:
    """安全地获取 API 数据"""
    box_str = f"{max_lat},{min_lng},{min_lat},{max_lng}"

    headers = {
        "accept": "*/*",
        "referer": "https://www.geocaching.com/play/map",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36",
        "x-nextjs-data": "1"
    }

    version = detect_map_version()
    refresh_attempted = False

    for attempt in range(MAX_RETRIES):
        try:
            base_url = f"https://www.geocaching.com/_next/data/release-{version}/en/play/map.json"
            full_url = f"{base_url}?box={box_str}&skip={skip}"
            response = session_for_cookie(COOKIE).get(full_url, headers=headers, timeout=25)

            if response.status_code == 200:
                data = response.json()
                redirect_url = data.get("pageProps", {}).get("__N_REDIRECT")
                if redirect_url:
                    if is_login_url(redirect_url):
                        raise AuthenticationError(
                            f"Authentication failed: map API redirected to login page: {redirect_url}"
                        )
                    logger.warning(f"[Redirect] 地图接口返回重定向: {redirect_url}")
                    time.sleep(1)
                    continue
                return data
            elif response.status_code == 404 and not refresh_attempted and not MAP_VERSION_OVERRIDE:
                logger.warning(f"[404 Not Found] 地图版本 {version} 可能已失效，尝试重新检测...")
                version = detect_map_version(force_refresh=True)
                refresh_attempted = True
                continue
            elif response.status_code == 403:
                if attempt == MAX_RETRIES - 1:
                    raise AuthenticationError(
                        "Authentication failed: map API returned HTTP 403 after retries"
                    )
                logger.warning(f"[403 Forbidden] Cookie可能失效。等待{attempt + 1}秒...")
                time.sleep(1)
            elif response.status_code == 429:
                logger.warning("[429 Too Many Requests] 触发限流。休眠...")
                time.sleep(60)
            else:
                logger.warning(f"[Error {response.status_code}] 正在重试...")
                time.sleep(1)
        except AuthenticationError:
            raise
        except Exception as e:
            logger.error(f"[网络异常] {e}. 正在重试 ({attempt + 1}/{MAX_RETRIES})...")
            time.sleep(1)

    return None


def _extract_owner_guid_from_detail_page(code: str, premium_only: bool = False) -> Optional[str]:
    """请求详情页并提取 owner GUID。premium 缓存优先用 premium cookie。"""
    urls = [
        f"https://www.geocaching.com/seek/cache_details.aspx?wp={code}",
        f"https://www.geocaching.com/geocache/{code}",
    ]
    if premium_only:
        cookie_order = [("premium", _RAW_PREMIUM_COOKIE), ("nonpremium", _RAW_NONPREMIUM_COOKIE)]
    else:
        cookie_order = [("nonpremium", _RAW_NONPREMIUM_COOKIE), ("premium", _RAW_PREMIUM_COOKIE)]

    for url in urls:
        for _label, cookie in cookie_order:
            if not cookie:
                continue
            try:
                resp = get_session_for_cookie(cookie).get(url, headers={
                    "accept": "text/html,application/xhtml+xml",
                    "referer": "https://www.geocaching.com/play/map",
                    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                }, timeout=10, allow_redirects=True)
                if resp.status_code != 200:
                    continue
                guid = _extract_owner_guid_from_html(resp.text)
                if guid:
                    return guid
            except Exception:
                continue
    return None


def _resolve_owner_guid(existing: dict, latest: dict, code: str) -> Optional[str]:
    """Preserve a known GUID unless the owner changed; then resolve the new one."""
    if latest.get('owner_username') == existing.get('owner_username'):
        return existing.get('owner_guid')
    return _extract_owner_guid_from_detail_page(code, latest.get('premium_only', False))


def _fetch_detail_page_jsonld(code: str) -> Optional[dict]:
    """访问缓存详情页并提取坐标和 owner GUID。依次尝试 nonpremium / premium cookie。"""
    urls = [
        f"https://www.geocaching.com/geocache/{code}",
        f"https://www.geocaching.com/seek/cache_details.aspx?wp={code}",
    ]
    cookies = [
        ("nonpremium", _RAW_NONPREMIUM_COOKIE),
        ("premium", _RAW_PREMIUM_COOKIE),
    ]

    for url in urls:
        for label, cookie in cookies:
            if not cookie:
                continue
            headers = {
                "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                "accept-language": "zh-CN,zh;q=0.9,en;q=0.8",
                "referer": "https://www.geocaching.com/play/map",
                "sec-ch-ua": '"Chromium";v="146", "Not-A.Brand";v="24", "Google Chrome";v="146"',
                "sec-ch-ua-mobile": "?0",
                "sec-ch-ua-platform": '"Windows"',
                "sec-fetch-dest": "document",
                "sec-fetch-mode": "navigate",
                "sec-fetch-site": "same-origin",
                "sec-fetch-user": "?1",
                "upgrade-insecure-requests": "1",
                "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36",
            }

            try:
                resp = get_session_for_cookie(cookie).get(url, headers=headers, timeout=15, allow_redirects=True)
                if resp.status_code == 404:
                    return None
                if resp.status_code != 200:
                    continue
                if looks_like_login_page(resp.url, resp.text):
                    continue
                details = parse_coordinates(resp.text)
                if details is not None:
                    return details
            except Exception:
                continue
    return None
