"""Avatar cache, profile reads and ranking enrichment."""
import logging
import os
import time
from typing import Any, Dict, List, Optional, Tuple

import requests

from runtime_utils import looks_like_login_page, minimize_cookie_value

from .constants import (
    AVATAR_MAX_RETRIES,
    AVATAR_PROFILE_URL,
    AVATAR_REQUEST_TIMEOUT_SECONDS,
    AVATAR_STREAM_MAX_BYTES,
    AVATAR_URL_PATTERNS,
    DEFAULT_AVATAR_URL,
    REAL_AVATAR_URL_PATTERN,
)

logger = logging.getLogger(__name__)


def is_real_avatar_url(value: Optional[str]) -> bool:
    """Return True only for real Geocaching square avatar image URLs."""
    return bool(value and REAL_AVATAR_URL_PATTERN.match(value))


class AvatarMixin:
    def ensure_user_avatar_table(self):
        """Ensure the user avatar cache table exists."""
        query = """
        CREATE TABLE IF NOT EXISTS user_avatars (
          user_name TEXT PRIMARY KEY,
          avatar_url TEXT NOT NULL,
          avatar_status TEXT NOT NULL DEFAULT 'real',
          checked_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        ALTER TABLE user_avatars
          ADD COLUMN IF NOT EXISTS avatar_status TEXT NOT NULL DEFAULT 'real';
        ALTER TABLE user_avatars
          ADD COLUMN IF NOT EXISTS checked_at TIMESTAMPTZ NOT NULL DEFAULT NOW();
        ALTER TABLE user_avatars
          DROP COLUMN IF EXISTS created_at,
          DROP COLUMN IF EXISTS updated_at;
        """
        self.execute_write(query)

    def get_avatar_cache_entries(self, user_names: List[str]) -> Dict[str, Dict[str, Any]]:
        """Return cached real/default avatar entries for the given users."""
        unique_names = sorted({name for name in user_names if name})
        if not unique_names:
            return {}

        self.ensure_user_avatar_table()
        query = """
        SELECT
          user_name,
          avatar_url,
          COALESCE(avatar_status, 'real') AS avatar_status,
          checked_at
        FROM user_avatars
        WHERE user_name = ANY(%s);
        """
        rows = self.execute_query(query, (unique_names,))
        return {
            row["user_name"]: {
                "avatar_url": row["avatar_url"],
                "avatar_status": row.get("avatar_status") or "real",
                "checked_at": row.get("checked_at"),
            }
            for row in rows
        }

    def get_cached_avatar_urls(self, user_names: List[str]) -> Dict[str, str]:
        """Return avatar URLs already stored for the given users."""
        entries = self.get_avatar_cache_entries(user_names)
        return {
            user_name: (
                entry["avatar_url"]
                if entry.get("avatar_status") == "real"
                else DEFAULT_AVATAR_URL
            )
            for user_name, entry in entries.items()
            if (
                entry.get("avatar_status") == "real"
                and is_real_avatar_url(entry.get("avatar_url"))
            ) or entry.get("avatar_status") == "default"
        }

    def upsert_avatar_cache_entries(self, avatar_entries: Dict[str, Tuple[str, str]]):
        """Store fetched avatar results in the cache table in batches."""
        rows = []
        for user_name, value in avatar_entries.items():
            avatar_url, avatar_status = value
            if avatar_status == "real" and is_real_avatar_url(avatar_url):
                rows.append((user_name, avatar_url, avatar_status))
            elif avatar_status == "default":
                rows.append((user_name, DEFAULT_AVATAR_URL, avatar_status))
            else:
                continue

        if not rows:
            return

        rows.sort()

        self.ensure_user_avatar_table()
        self.ensure_live_connection()
        query = """
        INSERT INTO user_avatars (user_name, avatar_url, avatar_status, checked_at)
        VALUES (%s, %s, %s, NOW())
        ON CONFLICT (user_name) DO UPDATE
        SET avatar_url = EXCLUDED.avatar_url,
            avatar_status = EXCLUDED.avatar_status,
            checked_at = NOW();
        """
        try:
            batch_size = max(1, self.avatar_upsert_batch_size)
            for start in range(0, len(rows), batch_size):
                self.cursor.executemany(query, rows[start:start + batch_size])
            self.conn.commit()
        except Exception as e:
            if self.conn:
                self.conn.rollback()
            logger.error(f"Avatar cache upsert failed: {e}")
            raise

    def upsert_avatar_urls(self, avatar_urls: Dict[str, str]):
        """Store fetched real avatar URLs in the cache table."""
        self.upsert_avatar_cache_entries(
            {
                user_name: (avatar_url, "real")
                for user_name, avatar_url in avatar_urls.items()
                if is_real_avatar_url(avatar_url)
            }
        )

    def build_avatar_session(self) -> requests.Session:
        """Create a requests session for avatar profile pages."""
        session = requests.Session()
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/144.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
        }
        cookie = (
            os.getenv("GEOCOOKIE_PREMIUM")
            or os.getenv("GEOCOOKIE_NONPREMIUM")
        )
        if cookie:
            headers["Cookie"] = minimize_cookie_value(cookie)
        session.headers.update(headers)
        return session

    def parse_avatar_url(self, html: str) -> str:
        """Extract an avatar URL from a Geocaching profile page."""
        for pattern in AVATAR_URL_PATTERNS:
            match = pattern.search(html or "")
            if match:
                return match.group(1) if match.groups() else match.group(0)
        return DEFAULT_AVATAR_URL

    def fetch_avatar_url(self, user_name: str, session: Optional[requests.Session] = None) -> Tuple[str, str]:
        """Fetch one user's avatar URL from their Geocaching profile.

        Streams only the first ~100 KB — the avatar URL is in the page header.
        """
        active_session = session or self.build_avatar_session()

        for attempt in range(AVATAR_MAX_RETRIES):
            response = None
            try:
                if attempt > 0:
                    time.sleep(2)

                logger.info(
                    f"Avatar request start for {user_name} "
                    f"(attempt {attempt + 1}/{AVATAR_MAX_RETRIES})"
                )
                response = active_session.get(
                    AVATAR_PROFILE_URL,
                    params={"u": user_name},
                    timeout=AVATAR_REQUEST_TIMEOUT_SECONDS,
                    stream=True,
                )

                if response.status_code == 200:
                    accumulated = b""
                    try:
                        for chunk in response.iter_content(chunk_size=8192):
                            if chunk:
                                accumulated += chunk
                                if len(accumulated) >= AVATAR_STREAM_MAX_BYTES:
                                    break
                    finally:
                        response.close()

                    html = accumulated.decode("utf-8", errors="replace")
                    if looks_like_login_page(response.url, html):
                        logger.warning(f"Avatar request for {user_name} returned a login page")
                        continue

                    avatar_url = self.parse_avatar_url(html)
                    result = "real" if is_real_avatar_url(avatar_url) else "default"
                    logger.info(
                        f"Avatar request finished for {user_name} "
                        f"(attempt {attempt + 1}/{AVATAR_MAX_RETRIES}, result={result})"
                    )
                    return (avatar_url, result)

                logger.warning(
                    f"Avatar request for {user_name} returned HTTP {response.status_code}"
                )
            except Exception as e:
                logger.warning(f"Avatar request for {user_name} failed: {e}")
            finally:
                if response is not None:
                    response.close()

        return (DEFAULT_AVATAR_URL, "failed")

    def resolve_avatar_urls(self, user_names: List[str]) -> Dict[str, str]:
        """Load cached avatar URLs and fetch missing users."""
        unique_names = sorted({name for name in user_names if name})
        if not unique_names:
            return {}

        cache_entries = self.get_avatar_cache_entries(unique_names)
        cached_urls = {}
        real_cached_count = 0
        default_cached_count = 0
        for name, entry in cache_entries.items():
            avatar_status = entry.get("avatar_status")
            avatar_url = entry.get("avatar_url")
            if avatar_status == "real" and is_real_avatar_url(avatar_url):
                cached_urls[name] = avatar_url
                real_cached_count += 1
            elif avatar_status == "default":
                cached_urls[name] = DEFAULT_AVATAR_URL
                default_cached_count += 1
        missing_names = [
            name
            for name in unique_names
            if name not in cached_urls
        ]

        logger.info(
            "Avatar cache status: "
            f"{real_cached_count} real cached, "
            f"{default_cached_count} default cached, "
            f"{len(missing_names)} uncached/invalid, "
            f"{len(unique_names)} total unique users"
        )

        fetched_urls: Dict[str, str] = {}
        fetched_entries: Dict[str, Tuple[str, str]] = {}
        pending_entries: Dict[str, Tuple[str, str]] = {}
        if missing_names:
            logger.info(f"Fetching avatars for {len(missing_names)} uncached users...")
            with self.build_avatar_session() as session:
                for index, name in enumerate(missing_names, start=1):
                    started_at = time.monotonic()
                    logger.info(f"Fetching avatar {index}/{len(missing_names)}: {name}")
                    fetch_result = self.fetch_avatar_url(name, session=session)
                    if isinstance(fetch_result, tuple):
                        avatar_url, avatar_status = fetch_result
                    else:
                        avatar_url = fetch_result
                        avatar_status = "real" if is_real_avatar_url(avatar_url) else "default"
                    fetched_urls[name] = avatar_url
                    fetched_entries[name] = (avatar_url, avatar_status)
                    pending_entries[name] = (avatar_url, avatar_status)
                    elapsed = time.monotonic() - started_at
                    logger.info(
                        f"Finished avatar {index}/{len(missing_names)}: {name} "
                        f"result={avatar_status} elapsed={elapsed:.1f}s"
                    )
                    if len(pending_entries) >= max(1, self.avatar_upsert_batch_size):
                        self.upsert_avatar_cache_entries(pending_entries)
                        pending_entries = {}
                    if index < len(missing_names) and self.avatar_fetch_delay_seconds > 0:
                        time.sleep(self.avatar_fetch_delay_seconds)

            self.upsert_avatar_cache_entries(pending_entries)
            real_count = sum(1 for _, status in fetched_entries.values() if status == "real")
            default_count = sum(1 for _, status in fetched_entries.values() if status == "default")
            failed_count = sum(1 for _, status in fetched_entries.values() if status == "failed")
            logger.info(
                f"Avatar fetch completed: {real_count} real URLs, "
                f"{default_count} default fallbacks, {failed_count} failed requests"
            )

        return {name: cached_urls.get(name) or fetched_urls.get(name, DEFAULT_AVATAR_URL) for name in unique_names}

    def add_avatar_urls_to_rankings(self, rankings: Dict) -> Dict:
        self._attach_avatars(entries for periods in rankings.values() for entries in periods.values())
        return rankings

    def add_avatar_urls_to_rankings_by_region(self, rankings_by_region: Dict[str, Dict]) -> Dict[str, Dict]:
        self._attach_avatars(entries for region in rankings_by_region.values()
                             for periods in region.values() for entries in periods.values())
        return rankings_by_region

    def add_avatar_urls_to_newbie_rankings_by_region(self, rankings_by_region: Dict[str, Dict]) -> Dict[str, Dict]:
        self._attach_avatars(entries for region in rankings_by_region.values() for entries in region.values())
        return rankings_by_region

    def add_avatar_urls_to_event_rankings_by_region(self, rankings_by_region: Dict[str, Dict]) -> Dict[str, Dict]:
        """Attach avatarUrl to every event ranking entry in every region."""
        return self.add_avatar_urls_to_newbie_rankings_by_region(rankings_by_region)

    def _attach_avatars(self, boards):
        entries = [entry for board in boards for entry in board]
        urls = self.resolve_avatar_urls([entry["name"] for entry in entries if entry.get("name")])
        for entry in entries:
            entry["avatarUrl"] = urls.get(entry.get("name"), DEFAULT_AVATAR_URL)
