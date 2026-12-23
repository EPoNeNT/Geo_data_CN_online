"""First 30 days, find depth and timing of the first find."""
from __future__ import annotations

from datetime import date
from typing import Any, Iterable

from .constants import EARLY_PATHWAY_DEFINITIONS
from .metrics import activity_metrics, filter_rows_by_reg_place, mature_d30_rows, rate


def _early_pathway_groups(rows: list[dict[str, Any]], as_of: date) -> list[dict[str, Any]]:
    mature_d30 = mature_d30_rows(rows, as_of)
    output = []
    for key, label, has_find, has_dnf, has_attended in EARLY_PATHWAY_DEFINITIONS:
        group = [
            row for row in mature_d30
            if (int(row.get("finds_d30") or 0) > 0) == has_find
            and (int(row.get("dnf_d30") or 0) > 0) == has_dnf
            and (int(row.get("attended_d30") or 0) > 0) == has_attended
        ]
        result: dict[str, Any] = {
            "key": key,
            "label": label,
            "groupUsers": len(group),
            "groupShare": rate(len(group), len(mature_d30)),
        }
        result.update(activity_metrics(group, as_of, legacy=True))
        output.append(result)
    return output


def _dnf_within_depth_groups(rows: list[dict[str, Any]], as_of: date) -> list[dict[str, Any]]:
    mature_d30 = mature_d30_rows(rows, as_of)
    definitions = (
        ("finds_1_to_9_no_dnf", "1–9 找，无 DNF", 1, 9, False),
        ("finds_1_to_9_with_dnf", "1–9 找，有 DNF", 1, 9, True),
        ("finds_10_plus_no_dnf", "10+ 找，无 DNF", 10, None, False),
        ("finds_10_plus_with_dnf", "10+ 找，有 DNF", 10, None, True),
    )
    output = []
    for key, label, minimum, maximum, has_dnf in definitions:
        depth_base = [
            row for row in mature_d30
            if int(row.get("finds_d30") or 0) >= minimum
            and (maximum is None or int(row.get("finds_d30") or 0) <= maximum)
        ]
        group = [
            row for row in depth_base
            if (int(row.get("dnf_d30") or 0) > 0) == has_dnf
        ]
        result: dict[str, Any] = {
            "key": key,
            "label": label,
            "groupUsers": len(group),
            "withinDepthShare": rate(len(group), len(depth_base)),
        }
        result.update(activity_metrics(group, as_of, legacy=True))
        output.append(result)
    return output


def _first_find_timing_groups(rows: list[dict[str, Any]], as_of: date) -> list[dict[str, Any]]:
    mature_d30 = mature_d30_rows(rows, as_of)

    def find_delay(row: dict[str, Any]) -> int | None:
        first_find = row.get("first_valid_find")
        registration = row.get("registration_date")
        if not first_find or not registration:
            return None
        return (first_find - registration).days

    definitions = (
        ("day_0", "注册当日首找", lambda delay: delay == 0),
        ("days_1_2", "第 1–2 天首找", lambda delay: delay is not None and 1 <= delay <= 2),
        ("days_3_6", "第 3–6 天首找", lambda delay: delay is not None and 3 <= delay <= 6),
        ("days_7_29", "第 7–29 天首找", lambda delay: delay is not None and 7 <= delay <= 29),
        ("days_30_89", "第 30–89 天首找", lambda delay: delay is not None and 30 <= delay <= 89),
        ("days_90_plus", "第 90 天后首找", lambda delay: delay is not None and delay >= 90),
        ("no_find_record", "截至数据日仍无首找", lambda delay: delay is None),
    )
    output = []
    for key, label, predicate in definitions:
        group = [row for row in mature_d30 if predicate(find_delay(row))]
        result: dict[str, Any] = {
            "key": key,
            "label": label,
            "groupUsers": len(group),
            "groupShare": rate(len(group), len(mature_d30)),
        }
        result.update(activity_metrics(group, as_of, legacy=True))
        output.append(result)
    return output


def analyze_early_pathways(rows: Iterable[dict[str, Any]], as_of: date) -> dict[str, Any]:
    """Compare mutually exclusive first-30-day log-type paths with later activity."""
    valid_rows = [dict(row) for row in rows if not row.get("pre_registration_find")]
    china_rows = filter_rows_by_reg_place(valid_rows, "China")
    recent_rows = [
        row for row in valid_rows
        if row.get("registration_date") and row["registration_date"].year in (2024, 2025)
    ]
    recent_china_rows = filter_rows_by_reg_place(recent_rows, "China")
    return {
        "overall": _early_pathway_groups(valid_rows, as_of),
        "china": _early_pathway_groups(china_rows, as_of),
        "dnfWithinDepth": {
            "overall": _dnf_within_depth_groups(valid_rows, as_of),
            "china": _dnf_within_depth_groups(china_rows, as_of),
            "recentOverall": _dnf_within_depth_groups(recent_rows, as_of),
            "recentChina": _dnf_within_depth_groups(recent_china_rows, as_of),
        },
        "firstFindTiming": {
            "overall": _first_find_timing_groups(valid_rows, as_of),
            "china": _first_find_timing_groups(china_rows, as_of),
        },
    }
