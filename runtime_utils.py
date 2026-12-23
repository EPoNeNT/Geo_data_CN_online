#!/usr/bin/env python3
"""Runtime helpers for GitHub Actions-friendly scripts."""

import logging
import os
import re
import sys
import time
from collections import OrderedDict
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Iterable


class AuthenticationError(RuntimeError):
    """Raised when a request clearly indicates the session is not authenticated."""


class AccessChallengeError(RuntimeError):
    """Raised when access is denied without evidence that credentials expired."""


def create_geocaching_session(cookie: str, *, profile: str | None = None):
    """Keep account cookies through redirects and accept server-side rotation."""
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry

    session = None
    if profile in {"nonpremium", "premium"}:
        from geocaching_auth_state import build_state_session
        session = build_state_session(cookie, profile=profile)
    if session is None:
        session = requests.Session()
        for name, value in parse_cookie_fields(minimize_cookie_value(cookie)).items():
            session.cookies.set(name, value, domain=".geocaching.com", path="/", secure=True)
    retries = Retry(total=5, backoff_factor=1, status_forcelist=[500, 502, 503, 504])
    session.mount("https://", HTTPAdapter(max_retries=retries))
    return session


def looks_like_public_geocaching_page(text: str) -> bool:
    """Recognize guest state without treating a signed-in short page as public."""
    compact = re.sub(r"\s+", "", text or "")
    if '"isAuthenticated":false' in compact:
        return True
    if re.search(r"userInfo\s*=\s*\{\s*ID\s*:\s*0\s*\}", text or ""):
        return True
    if '"isAuthenticated":true' in compact:
        return False
    match = re.search(
        r'"pageInfo"\s*:\s*\{\s*"idx"\s*:\s*1,\s*"size"\s*:\s*(\d+),\s*"totalRows"\s*:\s*(\d+)',
        text or "",
    )
    return bool(match and int(match.group(1)) <= 5 and int(match.group(2)) > int(match.group(1)))


def load_env_file(path: str | Path) -> None:
    """Load an explicit local file without overriding the process environment."""
    for raw in Path(path).read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                value = value[1:-1]
            if key.strip():
                os.environ.setdefault(key.strip(), value)


def load_project_env(*, literal=False) -> bool:
    """Read only the project file for commands that support local configuration."""
    path = Path(__file__).resolve().with_name(".env")
    if not path.is_file():
        return False
    if literal:
        load_env_file(path)
        return True
    try:
        from dotenv import load_dotenv
    except ImportError:
        # Keep python-dotenv optional on Actions runners.
        return False
    return load_dotenv(path, override=False)


def require_env(name: str) -> str:
    """Read a required environment variable or fail fast."""
    value = os.environ.get(name)
    if value is None or not value.strip():
        raise RuntimeError(f"Missing required env var: {name}")
    return value


def normalize_cookie_value(value: str | None) -> str:
    """Normalize cookie values from .env files and GitHub Secrets."""
    cookie = (value or "").strip()
    if len(cookie) >= 2 and cookie[0] == cookie[-1] and cookie[0] in {"'", '"'}:
        cookie = cookie[1:-1].strip()
    if cookie[:7].lower() == "cookie:":
        cookie = cookie[7:].strip()
    if len(cookie) >= 2 and cookie[0] == cookie[-1] and cookie[0] in {"'", '"'}:
        cookie = cookie[1:-1].strip()
    return cookie


def parse_cookie_fields(cookie: str) -> OrderedDict[str, str]:
    """Parse a Cookie header into ordered name/value fields."""
    parsed: OrderedDict[str, str] = OrderedDict()
    normalized = normalize_cookie_value(cookie)
    if not normalized:
        return parsed

    simple = SimpleCookie()
    try:
        simple.load(normalized)
    except Exception:
        simple = SimpleCookie()

    if simple:
        for key, morsel in simple.items():
            parsed[key] = morsel.value
        return parsed

    for part in normalized.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        key, value = part.split("=", 1)
        parsed[key.strip()] = value.strip()
    return parsed


def minimize_cookie_value(
    value: str | None,
    required_fields: Iterable[str] = ("gspkauth",),
) -> str:
    """Keep only the cookie fields required by Geocaching authenticated requests."""
    fields = parse_cookie_fields(value or "")
    if not fields:
        return ""

    required = [name for name in required_fields if name in fields]
    if not required:
        return normalize_cookie_value(value)
    return "; ".join(f"{name}={fields[name]}" for name in required)


def optional_cookie(
    *names: str,
    required_fields: Iterable[str] = ("gspkauth",),
) -> str:
    """Return the first configured cookie, minimized to required fields."""
    for name in names:
        value = minimize_cookie_value(os.getenv(name), required_fields=required_fields)
        if value:
            return value
    return ""


def require_cookie(
    *names: str,
    required_fields: Iterable[str] = ("gspkauth",),
) -> str:
    """Read a required cookie from one of several env vars, then minimize it."""
    value = optional_cookie(*names, required_fields=required_fields)
    if not value:
        joined = ", ".join(names)
        raise RuntimeError(f"Missing required cookie env var: {joined}")
    return value


def env_flag(name: str, default: bool = False) -> bool:
    """Parse a boolean environment flag."""
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def setup_logging(log_filename: str) -> logging.Logger:
    """Configure stdout-first logging and optional file logging."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace", line_buffering=True)

    handlers = [logging.StreamHandler(sys.stdout)]
    if env_flag("LOG_TO_FILE", default=False):
        handlers.insert(0, logging.FileHandler(log_filename, encoding="utf-8"))

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
        handlers=handlers,
        force=True,
    )
    return logging.getLogger(__name__)


POSTGRES_KEEPALIVES = dict(keepalives=1, keepalives_idle=30, keepalives_interval=10, keepalives_count=5)


class PostgresManager:
    """Own one connection and cursor. Subclasses choose setup and transaction boundaries."""

    connection_options = POSTGRES_KEEPALIVES

    def __init__(self, database_url: str):
        self.database_url = database_url
        self.conn = None
        self.cursor = None

    def connect(self):
        if self.conn is not None or self.cursor is not None:
            self.close()
        self.conn = connect_postgres(
            self.database_url, logger=logging.getLogger(type(self).__module__),
            connect_timeout=10, **self.connection_options,
        )
        try:
            self.cursor = self.conn.cursor()
            self._on_connect()
        except BaseException:
            self.close()
            raise

    def _on_connect(self):
        """Run any required setup on every fresh connection."""

    def reconnect(self):
        self.close()
        self.connect()

    def close(self):
        cursor, conn = self.cursor, self.conn
        self.cursor = self.conn = None
        for resource in (cursor, conn):
            if resource is not None:
                try:
                    resource.close()
                except Exception as error:
                    logging.warning("Database cleanup failed (%s)", type(error).__name__)

    def commit(self):
        self.conn.commit()


def run_db_batch(db, write_batch):
    """Replay all idempotent writes after disconnect, including uncertain commits.

    The callback must read current database state on each attempt and leave
    committing, checkpointing and other external effects to its caller.
    """
    def transaction():
        result = write_batch()
        db.commit()
        return result

    return retry_db_operation(db, transaction)


def retry_db_operation(db, operation):
    """Retry only a read or a complete, explicitly replayable transaction."""
    import psycopg2

    for attempt in range(1, 4):
        try:
            return operation()
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            if attempt == 3:
                raise
            logging.warning("Database operation interrupted. Reconnecting (%s/3)", attempt + 1)
            db.reconnect()


def connect_postgres(database_url: str, logger: logging.Logger | None = None, **kwargs):
    """Connect to Postgres with retries for transient CI/Neon network failures."""
    import psycopg2

    attempts = int(os.getenv("DATABASE_CONNECT_RETRIES", "5"))
    initial_delay = float(os.getenv("DATABASE_CONNECT_RETRY_DELAY_SECONDS", "5"))
    max_delay = float(os.getenv("DATABASE_CONNECT_RETRY_MAX_DELAY_SECONDS", "60"))

    if "connect_timeout" not in kwargs:
        kwargs["connect_timeout"] = int(os.getenv("DATABASE_CONNECT_TIMEOUT", "10"))
    elif os.getenv("DATABASE_CONNECT_TIMEOUT"):
        kwargs["connect_timeout"] = int(os.getenv("DATABASE_CONNECT_TIMEOUT", "10"))

    attempts = max(1, attempts)
    for attempt in range(1, attempts + 1):
        try:
            return psycopg2.connect(database_url, **kwargs)
        except psycopg2.OperationalError as exc:
            if attempt >= attempts:
                if logger:
                    logger.error("Database connection failed after %s attempts: %s", attempts, exc)
                raise

            delay = min(max_delay, initial_delay * (2 ** (attempt - 1)))
            if logger:
                logger.warning(
                    "Database connection attempt %s/%s failed: %s; retrying in %.1fs",
                    attempt,
                    attempts,
                    exc,
                    delay,
                )
            time.sleep(delay)


def is_login_url(url: str) -> bool:
    """Heuristic check for login-related redirects."""
    if not url:
        return False

    lowered = url.lower()
    markers = (
        "/account/signin",
        "/login",
        "signin?",
        "returnurl=",
        "next-auth",
    )
    return any(marker in lowered for marker in markers)


def looks_like_login_page(url: str, text: str) -> bool:
    """Heuristic check for HTML responses that are actually login pages."""
    if is_login_url(url):
        return True

    lowered = (text or "").lower()
    markers = (
        "<title>log in",
        "<title>sign in",
        "create your free account",
        "sign in to continue",
    )
    if any(marker in lowered for marker in markers):
        return True
    # Sign-in links and NextAuth assets also appear on ordinary content pages.
    return bool(re.search(r'<form\b[^>]*action=[\'"][^\'"]*/account/signin', lowered))
