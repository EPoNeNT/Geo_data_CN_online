"""Normalize dates and event fields without retaining log text."""
import re
from typing import Optional

import pandas as pd

FOUND_LOG_TYPE = "Found it"
ATTENDED_LOG_TYPE = "Attended"
SINGLETON_LOG_TYPES = {FOUND_LOG_TYPE, ATTENDED_LOG_TYPE}
FTF_MARKER_RE = re.compile(
    r"[\{\[\(\uFF08]\s*\*?\s*ftf\s*\*?\s*[\}\]\)\uFF09]",
    re.IGNORECASE,
)


def format_date(raw_date: str) -> str:
    """格式化日期为 YYYY-MM-DD 格式。"""
    if not raw_date:
        return raw_date
    try:
        return pd.to_datetime(raw_date).strftime("%Y-%m-%d")
    except Exception:
        return raw_date


def normalize_log_date_for_compare(value) -> str:
    """Normalize DB/API log dates to YYYY-MM-DD when possible."""
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        return value.isoformat()[:10]
    formatted = format_date(str(value))
    return str(formatted)[:10]


def log_date_sort_key(value) -> str:
    """Return a sortable YYYY-MM-DD key; invalid dates sort first."""
    normalized = normalize_log_date_for_compare(value)
    if re.match(r"^\d{4}-\d{2}-\d{2}$", normalized):
        return normalized
    return "0001-01-01"


def normalize_log_id(value) -> Optional[int]:
    """Return a positive numeric LogID, or None when the API value is unusable."""
    try:
        log_id = int(value)
    except (TypeError, ValueError):
        return None
    return log_id if log_id > 0 else None


def is_ftf_log_text(log_content: str) -> bool:
    """Return True when log text contains an FTF marker inside brackets."""
    return bool(FTF_MARKER_RE.search(log_content or ""))


def parse_log_item(gc_code, item):
    log_id = normalize_log_id(item.get("LogID"))
    if log_id is None:
        return None
    kind = item.get("LogType")
    return {
        "GCCode": gc_code,
        "UserName": item.get("UserName") or "deleted",
        "Visited": format_date(item.get("Visited", "")),
        "FavoritePointUsed": item.get("FavoritePointUsed", False),
        "IsFTF": kind == FOUND_LOG_TYPE and is_ftf_log_text(item.get("LogText", "")),
        "LogType": kind or "Unknown",
        "AccountGuid": item.get("AccountGuid"),
        "LogID": log_id,
    }
