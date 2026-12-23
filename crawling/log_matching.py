"""Event identity, historical row matching and complete-logbook reconciliation."""
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from .log_parser import (
    SINGLETON_LOG_TYPES, log_date_sort_key, normalize_log_date_for_compare, normalize_log_id,
)


def deduplicate_logs_by_log_id(logs: List[dict]) -> List[dict]:
    """Keep one copy of each API log event without collapsing distinct events."""
    deduped: Dict[int, dict] = {}
    for log in logs:
        log_id = normalize_log_id(log.get("LogID"))
        if log_id is None:
            raise ValueError(f"Missing valid LogID for {log.get('GCCode')}")
        normalized = dict(log)
        normalized["LogID"] = log_id
        deduped.setdefault(log_id, normalized)
    return list(deduped.values())


def select_storage_events(logs: List[dict]) -> List[dict]:
    """Keep all event logs except superseded Found it and Attended observations.

    Those two types are singleton observations per cache/account/type in this
    project. When an API response contains multiple such events, retain the
    most recently visited one, breaking same-day ties by the larger LogID.
    ``logs`` must already have valid, normalized LogID values.
    """
    latest_singletons = {}
    non_singleton_logs = []
    for log in logs:
        key = legacy_log_key(log)
        if not key or key[2] not in SINGLETON_LOG_TYPES:
            non_singleton_logs.append(log)
            continue
        current = latest_singletons.get(key)
        if current is None or (log_date_sort_key(log["Visited"]), log["LogID"]) > (
            log_date_sort_key(current["Visited"]), current["LogID"]
        ):
            latest_singletons[key] = log
    return non_singleton_logs + list(latest_singletons.values())


def legacy_log_key(log: dict) -> Optional[Tuple[str, str, str]]:
    """Key used only to attach a LogID to records collected before event IDs existed."""
    gc_code = log.get("GCCode") or log.get("gc_code")
    user_guid = log.get("AccountGuid") or log.get("user_guid")
    log_type = log.get("LogType") or log.get("log_type")
    if not gc_code or not user_guid or not log_type:
        return None
    return str(gc_code), str(user_guid), str(log_type)


def legacy_log_matches(existing: dict, incoming: dict) -> bool:
    """Return whether an old ID-less row represents an incoming API event.

    The legacy table has no event identifier, so a match requires its original
    cache/user/type key plus all stored event fields. User name is deliberately
    excluded because account names can change while AccountGuid remains stable.
    """
    if legacy_log_key(existing) != legacy_log_key(incoming):
        return False
    return (
        normalize_log_date_for_compare(existing.get("visited"))
        == normalize_log_date_for_compare(incoming.get("Visited"))
        and bool(existing.get("favorite_point_used"))
        == bool(incoming.get("FavoritePointUsed", False))
        and bool(existing.get("is_ftf"))
        == bool(incoming.get("IsFTF", False))
    )


def stale_event_ids(all_api_logs, complete_codes, existing):
    """Only a complete cache with new events for the same account may remove old IDs."""
    api_ids_by_cache = defaultdict(set)
    for log in all_api_logs:
        api_ids_by_cache[log["GCCode"]].add(log["LogID"])
    existing_ids = {
        row["log_id"] for row in existing if row["log_id"] is not None
    }
    accounts_with_new_ids = {
        (log["GCCode"], log.get("AccountGuid"))
        for log in all_api_logs
        if log["GCCode"] in complete_codes
        and log.get("AccountGuid")
        and log.get("AccountGuid") != "deleted"
        and log["LogID"] not in existing_ids
    }
    return [
        row["id"]
        for row in existing
        if row["log_id"] is not None
        and (row["gc_code"], row.get("user_guid")) in accounts_with_new_ids
        and row["log_id"] not in api_ids_by_cache[row["gc_code"]]
    ]


def index_events(existing):
    """Build the event, missing-ID and singleton indexes used by writes and diagnostics."""
    by_id = {}
    legacy = defaultdict(list)
    singletons = {}
    for row in existing:
        if row.get("log_id") is not None:
            by_id[row["log_id"]] = row
        key = legacy_log_key(row)
        if not key:
            continue
        if row.get("log_id") is None:
            legacy[key].append(row)
        if key[2] in SINGLETON_LOG_TYPES:
            current = singletons.get(key)
            if current is None or log_date_sort_key(row["visited"]) > log_date_sort_key(current["visited"]):
                singletons[key] = row
    return by_id, legacy, singletons


def event_fields_match(existing, incoming):
    return (
        legacy_log_matches(existing, incoming)
        and existing.get("user_name") == (incoming.get("UserName") or "deleted")
    )


def plan_writes(deduped_logs, existing):
    """Match each selected event once, applying legacy ID backfills last."""
    existing_by_log_id, legacy_by_key, singleton_by_key = index_events(existing)
    to_insert, to_update, legacy_backfills = [], [], []
    consumed_legacy_ids = set()
    for log in deduped_logs:
        event_row = existing_by_log_id.get(log["LogID"])
        if event_row is not None:
            if not event_fields_match(event_row, log):
                to_update.append((event_row["id"], log))
            continue

        key = legacy_log_key(log)
        matched_legacy = next(
            (
                row for row in legacy_by_key.get(key, [])
                if row["id"] not in consumed_legacy_ids and legacy_log_matches(row, log)
            ),
            None,
        )
        if matched_legacy is not None:
            consumed_legacy_ids.add(matched_legacy["id"])
            legacy_backfills.append((matched_legacy["id"], log))
            continue

        singleton_row = singleton_by_key.get(key)
        if singleton_row is not None:
            # The API response is authoritative for a singleton log. Users
            # can edit a Found it or Attended date in either direction, so
            # an older API date must still replace the stored observation.
            to_update.append((singleton_row["id"], log))
            continue

        to_insert.append(log)
    return to_insert, to_update + legacy_backfills
