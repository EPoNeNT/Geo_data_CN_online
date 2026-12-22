"""Collect Certitude publication/activity lists and retain resumable data in Neon."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import logging
import os
import time
from urllib.parse import urljoin, urlparse

import requests

from certitude_source import parse_checker_html
from certitude_store import CertitudeStore, merge_checker
from certitude_activity import index_activity, needs_detail_retry
from certitude_discovery import index_publications
from runtime_utils import connect_postgres, require_env, setup_logging


COUNTRIES = {"China": "china", "Taiwan": "taiwan", "Hong Kong": "hong-kong", "Macao": "macao"}


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def load_candidates(connection):
    """Use existing project Mystery rows, including archived and unknown statuses."""
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT code, name, owner_username, country, city, cache_status,
                   difficulty, terrain, placed_date, details_url, premium_only,
                   logs_crawled_at, to_jsonb(c)->>'updated_at'
            FROM caches c WHERE geocache_type = 8 ORDER BY code
        """)
        fields = ("code", "name", "owner_username", "country", "city", "cache_status",
                  "difficulty", "terrain", "placed_date", "details_url", "premium_only",
                  "logs_crawled_at", "source_version")
        return [dict(zip(fields, row)) for row in cursor.fetchall()]


class FetchError(RuntimeError):
    def __init__(self, code, *, metadata=None):
        super().__init__(code)
        self.metadata = dict(metadata or {})


class BoundedFetcher:
    """Rate-limited reads with bounded redirects, response size, and retries."""
    def __init__(self, delay=1.5, retries=3, timeout=30, max_bytes=16 * 1024 * 1024,
                 *, startup_retry_delay=0):
        if delay < 0 or retries < 1 or timeout <= 0 or max_bytes < 1 or startup_retry_delay < 0:
            raise ValueError("invalid_request_configuration")
        self.delay, self.retries, self.timeout, self.max_bytes = delay, retries, timeout, max_bytes
        self.startup_retry_delay = startup_retry_delay
        self.last_request = None
        self.last_response_headers = {}
        self._certitude_denial = None

    def get(self, session, url, allowed_hosts):
        return self._request(session, url, allowed_hosts, method="GET")

    def post(self, session, url, allowed_hosts, data):
        parsed = urlparse(url)
        if (parsed.scheme != "https" or parsed.hostname not in ("certitudes.org", "www.certitudes.org")
                or parsed.path != "/" or parsed.username or parsed.password
                or parsed.hostname not in allowed_hosts):
            raise FetchError("untrusted_source_url")
        return self._request(session, url, allowed_hosts, method="POST", data=data)

    def _request(self, session, url, allowed_hosts, method="GET", data=None):
        self.last_response_headers = {}
        if (urlparse(url).hostname in ("certitudes.org", "www.certitudes.org")
                and self._certitude_denial is not None):
            code, metadata = self._certitude_denial
            raise FetchError(code, metadata={**metadata, "requestSuppressed": True})
        startup_delay = 0
        if (self.last_request is None and method == "GET"
                and url in ("https://certitudes.org/", "https://www.certitudes.org/")):
            startup_delay = self.startup_retry_delay
        for attempt in range(self.retries + bool(startup_delay)):
            try:
                current = url
                current_method, current_data = method, data
                for _ in range(6):
                    parsed = urlparse(current)
                    if parsed.scheme not in ("https", "http") or parsed.hostname not in allowed_hosts or parsed.username or parsed.password:
                        raise FetchError("untrusted_source_url")
                    if current_method == "POST" and (
                            parsed.scheme != "https" or parsed.hostname not in ("certitudes.org", "www.certitudes.org")
                            or parsed.path != "/"):
                        raise FetchError("untrusted_source_url")
                    if self.last_request is not None:
                        time.sleep(max(0, self.delay - (time.monotonic() - self.last_request)))
                    self.last_request = time.monotonic()
                    headers = {"Accept-Language": "en-US,en;q=0.8"}
                    if parsed.hostname in ("certitudes.org", "www.certitudes.org"):
                        headers["User-Agent"] = "Mozilla/5.0 (compatible; public-read research)"
                    with session.request(current_method, current, data=current_data, timeout=self.timeout,
                                         allow_redirects=False, stream=True,
                                         headers=headers) as response:
                        if response.status_code in (301, 302, 303, 307, 308):
                            if not response.headers.get("Location"):
                                raise FetchError("redirect_missing_location")
                            current = urljoin(current, response.headers["Location"])
                            if current_method == "POST" and response.status_code in (301, 302, 303):
                                current_method, current_data = "GET", None
                            continue
                        if response.status_code != 200:
                            metadata = {
                                "status": response.status_code, "server": response.headers.get("Server"),
                                "contentType": response.headers.get("Content-Type"),
                                "challenge": response.headers.get("cf-mitigated") == "challenge",
                                "host": parsed.hostname, "path": parsed.path, "scheme": parsed.scheme}
                            metadata["retryAfterSeconds"] = _retry_after_seconds(response.headers.get("Retry-After"))
                            raise FetchError("http_" + str(response.status_code), metadata=metadata)
                        if "html" not in response.headers.get("Content-Type", "").lower():
                            raise FetchError("non_html_source")
                        chunks, size = [], 0
                        for chunk in response.iter_content(65536):
                            size += len(chunk)
                            if size > self.max_bytes:
                                raise FetchError("response_too_large")
                            chunks.append(chunk)
                        # Both sites serve UTF-8; Requests otherwise defaults HTML to Latin-1.
                        text = b"".join(chunks).decode("utf-8-sig", errors="strict")
                        self.last_response_headers = {key: response.headers[key] for key in
                                                      ("Date", "Cache-Control", "Age", "Expires")
                                                      if key in response.headers}
                        return text, current
                raise FetchError("too_many_redirects")
            except (requests.RequestException, FetchError, UnicodeError) as exc:
                code = str(exc) if isinstance(exc, FetchError) else "request_" + type(exc).__name__.lower()
                metadata = getattr(exc, "metadata", {})
                if (code in ("http_403", "http_429")
                        and metadata.get("host") in ("certitudes.org", "www.certitudes.org")):
                    retry_after = metadata.get("retryAfterSeconds") or 0
                    wait = max(min(300, 30 * 2 ** attempt), retry_after)
                    if attempt + 1 < self.retries and not metadata.get("challenge") and wait <= 300:
                        logging.getLogger(__name__).warning(
                            "Certitude access denied: code=%s attempt=%s/%s cooldown_seconds=%s response=%r",
                            code, attempt + 1, self.retries, wait, metadata)
                        time.sleep(wait)
                        continue
                    if (attempt + 1 == self.retries and startup_delay and not metadata.get("challenge")
                            and retry_after <= startup_delay):
                        logging.getLogger(__name__).warning(
                            "Certitude startup request failed: code=%s; retrying once after %s seconds response=%r",
                            code, startup_delay, metadata)
                        time.sleep(startup_delay)
                        continue
                    self._certitude_denial = (code, dict(metadata))
                    logging.getLogger(__name__).warning(
                        "Certitude access remains denied: code=%s; suppressing further site requests for this run response=%r",
                        code, metadata)
                    raise FetchError(code, metadata=metadata) from None
                if (attempt + 1 >= self.retries
                        or code in ("untrusted_source_url", "non_html_source", "response_too_large",
                                    "http_401", "http_403", "http_404")):
                    raise FetchError(code, metadata=getattr(exc, "metadata", None)) from None
                time.sleep(min(30, 2 ** attempt))
        raise FetchError("request_failed")


def _retry_after_seconds(value):
    """Parse the server's delay without retaining arbitrary response text."""
    if not value:
        return None
    try:
        seconds = int(value)
        return max(0, seconds)
    except (ValueError, TypeError):
        try:
            retry_at = parsedate_to_datetime(value)
            if retry_at.tzinfo is None:
                return None
            return max(0, int((retry_at - datetime.now(timezone.utc)).total_seconds()) + 1)
        except (ValueError, TypeError, OverflowError):
            return None


def collect(connection, *, store=None, activity_page_limit=100, publication_page_limit=100, fetcher=None, logger=None):
    if store is None:
        store = CertitudeStore(connection)
    store.ensure_schema()
    candidates = load_candidates(store.connection)
    checkers = store.load_checkers()
    usage_audits = store.load_usage_audits()
    audit_index = _index_audit_links(usage_audits)
    candidate_codes = {row["code"] for row in candidates}
    fetcher = fetcher or BoundedFetcher()
    if logger:
        logger.info("Certitude publication discovery started: candidates=%s page_limit=%s",
                    len(candidates), publication_page_limit)
    publication_result = index_publications(store, fetcher, candidates, checkers, page_limit=publication_page_limit,
                                            logger=logger, session_factory=requests.Session)
    if logger:
        logger.info("Certitude index stage started: candidates=%s page_limit=%s", len(candidates), activity_page_limit)
    activity_result = index_activity(store, fetcher, candidates, checkers, page_limit=activity_page_limit,
                                     logger=logger, session_factory=requests.Session)
    sources = {}
    for cid, record in checkers.items():
        parent = record.get("cacheCode") or record.get("activity", {}).get("expectedCacheCode")
        if parent and parent not in candidate_codes:
            continue
        if record.get("sourceUrl") and needs_detail_retry(record):
            sources.setdefault(record["sourceUrl"], set()).add(cid)
    by_source = {record.get("sourceUrl"): cid for cid, record in checkers.items() if record.get("sourceUrl")}
    for code, audit in usage_audits.items():
        if code not in candidate_codes or audit.get("lastValidStatus") != "linked":
            continue
        for link in audit.get("links", []):
            source = link.get("sourceUrl")
            if not source:
                continue
            cid = link.get("checkerId") or by_source.get(source)
            if cid in checkers and not needs_detail_retry(checkers[cid]):
                continue
            sources.setdefault(source, set()).update([cid] if cid in checkers else [])
    source_session = requests.Session()
    source_session.headers.update({"User-Agent": "Mozilla/5.0 (compatible; public-read research)"})
    fetched_ids = set()
    valid_reads = 0
    if logger:
        logger.info("Certitude detail stage started: pending_unique_urls=%s retained_checkers=%s",
                    len(sources), len(checkers))
    detail_processed = detail_failed = detail_skipped = 0
    for source_url, known_ids in sorted(sources.items()):
        detail_processed += 1
        if known_ids and known_ids.issubset(fetched_ids):
            detail_skipped += 1
            if logger and (detail_processed % 25 == 0 or detail_processed == len(sources)):
                logger.info("Certitude detail progress: processed=%s successful=%s failed=%s skipped_aliases=%s",
                            detail_processed, valid_reads, detail_failed, detail_skipped)
            continue
        now = utc_now()
        fresh = None
        try:
            html, actual_url = fetcher.get(source_session, source_url, {"www.certitudes.org", "certitudes.org"})
            fresh = parse_checker_html(html, actual_url, utc_now())
            cid = fresh["checkerId"]
            if fresh.get("cacheCode") not in candidate_codes:
                fresh["mappingStatus"] = "pending"
            if known_ids and cid not in known_ids:
                raise FetchError("checker_identity_changed")
            if cid in fetched_ids:
                detail_skipped += 1
                if logger and (detail_processed % 25 == 0 or detail_processed == len(sources)):
                    logger.info("Certitude detail progress: processed=%s successful=%s failed=%s skipped_aliases=%s",
                                detail_processed, valid_reads, detail_failed, detail_skipped)
                continue
            previous = checkers.get(cid)
            merged = merge_checker(previous, fresh, last_attempt_at=now,
                                   freshness_hours=float(os.getenv("CERTITUDE_FRESHNESS_HOURS", "48")))
            merged.get("crawl", {}).pop("errorResponse", None)
            activity = merged.setdefault("activity", {})
            complete_read = (fresh.get("counterObservedAt") is not None and
                             fresh.get("solverListCoverage") == "complete" and
                             fresh.get("solverListObservedAt") is not None)
            activity["pending"] = not complete_read
            if complete_read:
                activity["detailStartedAt"] = now
                activity["detailObservedAt"] = fresh["solverListObservedAt"]
            snapshot = None
            if fresh.get("counterObservedAt"):
                snapshot = {key: fresh.get(key) for key in ("checkerId", "successCount", "failureCount", "publicSolverCount", "solverListCoverage", "solverListObservedAt", "latestActivityAt")}
                snapshot["observedAt"] = fresh["counterObservedAt"]
            with store.batch():
                store.save_checker(merged, snapshot=snapshot)
                _save_audit_link_result(store, audit_index, source_url, now, checker=merged)
            checkers[cid] = merged
            fetched_ids.add(cid)
            valid_reads += 1
        except (FetchError, ValueError) as exc:
            detail_failed += 1
            error = str(exc) if isinstance(exc, FetchError) else "checker_parse_failed"
            if logger:
                parsed_source = urlparse(source_url)
                logger.warning("Checker refresh failed: ids=%r source=%s://%s%s error=%s response=%r",
                               sorted(known_ids), parsed_source.scheme, parsed_source.hostname,
                               parsed_source.path, error, getattr(exc, "metadata", {}))
            # Keep failed, previously discovered but unverified links visible in storage.
            with store.batch():
                for cid in known_ids:
                    if cid in checkers:
                        failed = merge_checker(checkers[cid], None, last_attempt_at=now, error_code=error,
                                               freshness_hours=float(os.getenv("CERTITUDE_FRESHNESS_HOURS", "48")))
                        failed.setdefault("activity", {})["pending"] = True
                        if getattr(exc, "metadata", None):
                            failed.setdefault("crawl", {})["errorResponse"] = dict(exc.metadata)
                        store.save_checker(failed)
                        checkers[cid] = failed
                _save_audit_link_result(store, audit_index, source_url, now, error=error)
        if logger and (detail_processed % 25 == 0 or detail_processed == len(sources)):
            logger.info("Certitude detail progress: processed=%s successful=%s failed=%s skipped_aliases=%s",
                        detail_processed, valid_reads, detail_failed, detail_skipped)
    source_session.close()
    if logger:
        logger.info("Certitude collection: candidates=%s publication_pages=%s publication_queued=%s publication_partial_regions=%s index_pages=%s queued=%s skipped=%s partial_regions=%s checker_reads=%s retained=%s",
                    len(candidates), publication_result["pages"],
                    publication_result["queued"], len(publication_result["partialRegions"]), activity_result["pages"],
                    activity_result["queued"], activity_result["skipped"],
                    len(activity_result["partialRegions"]), valid_reads, len(checkers))
    if publication_result["failedRegions"] or activity_result["failedRegions"]:
        raise RuntimeError("certitude_dashboard_scan_failed; previous scan boundaries retained")
    if sources and not valid_reads and not any(c.get("mappingStatus") == "verified" for c in checkers.values()):
        raise RuntimeError("no_valid_checker_observation; previous publication retained")


def _index_audit_links(audits):
    """Keep references to all matching links, including aliases and shared URLs."""
    index = {}
    for code, audit in audits.items():
        for link in audit.get("links", []):
            source = link.get("sourceUrl")
            if source:
                index.setdefault(source, {}).setdefault(code, (audit, []))[1].append(link)
    return index


def _save_audit_link_result(store, index, source_url, attempted_at, *, checker=None, error=None):
    """Update each affected audit once without changing description observation times."""
    for code, (audit, links) in index.get(source_url, {}).items():
        for link in links:
            link.update(lastAttemptAt=attempted_at, errorCode=error)
            if checker is not None:
                link.update(checkerId=checker["checkerId"], mappingStatus=checker.get("mappingStatus"))
        store.save_usage_audit(code, audit)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--activity-page-limit", type=int, default=os.getenv("CERTITUDE_ACTIVITY_PAGE_LIMIT", "100"),
                        help="Maximum activity pages per region (at least 1; default 100)")
    parser.add_argument("--publication-page-limit", type=int, default=os.getenv("CERTITUDE_PUBLICATION_PAGE_LIMIT", "100"),
                        help="Maximum publication pages per region (0 means unlimited; default 100)")
    args = parser.parse_args()
    if args.activity_page_limit < 1:
        parser.error("--activity-page-limit must be at least 1")
    if args.publication_page_limit < 0:
        parser.error("--publication-page-limit must be nonnegative (0 means unlimited)")
    fetcher = BoundedFetcher(
        delay=float(os.getenv("CERTITUDE_REQUEST_DELAY_SECONDS", "1.5")),
        retries=int(os.getenv("CERTITUDE_MAX_RETRIES", "3")),
        timeout=float(os.getenv("CERTITUDE_REQUEST_TIMEOUT_SECONDS", "30")),
        startup_retry_delay=int(os.getenv("CERTITUDE_STARTUP_RETRY_DELAY_SECONDS", "600")),
    )
    logger = setup_logging("crawl_certitude.log")
    def connect():
        return connect_postgres(require_env("DATABASE_URL"), logger=logger)

    store = CertitudeStore(connect(), connection_factory=connect)
    try:
        collect(store.connection, store=store, activity_page_limit=args.activity_page_limit,
                publication_page_limit=args.publication_page_limit, logger=logger,
                fetcher=fetcher)
    finally:
        store.connection.close()


if __name__ == "__main__":
    main()
