"""Shared dates, weighted summaries and registration-relative activity rates."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Iterable

from .constants import INSIGHT_RATE_FIELDS, MONTH_WINDOWS


def rate(numerator: int, denominator: int) -> float | None:
    return round(numerator * 100 / denominator, 1) if denominator else None


def filter_rows_by_reg_place(rows: Iterable[dict[str, Any]], value: str) -> list[dict[str, Any]]:
    return [row for row in rows if row.get("reg_place") == value]


def quarter_start(value: date) -> date:
    return date(value.year, ((value.month - 1) // 3) * 3 + 1, 1)


def quarter_label(value: date) -> str:
    return f"{value.year} Q{((value.month - 1) // 3) + 1}"


def shift_quarter(value: date, offset: int) -> date:
    month_index = value.year * 12 + value.month - 1 + offset * 3
    year, zero_based_month = divmod(month_index, 12)
    return date(year, zero_based_month + 1, 1)


def _sum_field(rows: Iterable[dict[str, Any]], field: str) -> int:
    return sum(int(row.get(field) or 0) for row in rows)


def _weighted_insight_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {
        "validUsers": _sum_field(rows, "validUsers"),
        "lifecycleEligible": _sum_field(rows, "lifecycleEligible"),
    }
    for output, (numerator, denominator) in INSIGHT_RATE_FIELDS.items():
        numerator_value = _sum_field(rows, numerator)
        denominator_value = _sum_field(rows, denominator)
        result[numerator] = numerator_value
        result[denominator] = denominator_value
        result[output] = rate(numerator_value, denominator_value)

    lifecycle = {
        "zeroInactive": _sum_field(rows, "lifecycleNoFindNoD90"),
        "zeroActive": _sum_field(rows, "lifecycleNoFindD90"),
        "lightInactive": _sum_field(rows, "lifecycleFinds1To9NoD90"),
        "lightActive": _sum_field(rows, "lifecycleFinds1To9D90"),
        "deepInactive": _sum_field(rows, "lifecycleFinds10PlusNoD90"),
        "deepActive": _sum_field(rows, "lifecycleFinds10PlusD90"),
    }
    eligible = result["lifecycleEligible"]
    result.update(lifecycle)
    result["zeroShare"] = rate(lifecycle["zeroInactive"] + lifecycle["zeroActive"], eligible)
    result["lightShare"] = rate(lifecycle["lightInactive"] + lifecycle["lightActive"], eligible)
    result["deepShare"] = rate(lifecycle["deepInactive"] + lifecycle["deepActive"], eligible)
    result["zeroConditionalD90"] = rate(
        lifecycle["zeroActive"], lifecycle["zeroInactive"] + lifecycle["zeroActive"]
    )
    result["lightConditionalD90"] = rate(
        lifecycle["lightActive"], lifecycle["lightInactive"] + lifecycle["lightActive"]
    )
    result["deepConditionalD90"] = rate(
        lifecycle["deepActive"], lifecycle["deepInactive"] + lifecycle["deepActive"]
    )
    return result


def _cohort_year(row: dict[str, Any]) -> int:
    return int(str(row["cohortQuarter"])[:4])


def _year_summary(rows: list[dict[str, Any]], year: int) -> dict[str, Any]:
    return _weighted_insight_summary([row for row in rows if _cohort_year(row) == year])


def _difference_summary(
    overall_rows: list[dict[str, Any]], china_rows: list[dict[str, Any]]
) -> dict[str, Any]:
    fields = {
        "validUsers", "lifecycleEligible",
        *(value for pair in INSIGHT_RATE_FIELDS.values() for value in pair),
        "lifecycleNoFindNoD90", "lifecycleNoFindD90",
        "lifecycleFinds1To9NoD90", "lifecycleFinds1To9D90",
        "lifecycleFinds10PlusNoD90", "lifecycleFinds10PlusD90",
    }
    synthetic = {
        field: _sum_field(overall_rows, field) - _sum_field(china_rows, field)
        for field in fields
    }
    return _weighted_insight_summary([synthetic])


def _relative_change(current: int, previous: int) -> float | None:
    return round((current - previous) * 100 / previous, 1) if previous else None


def mature_d30_rows(rows: Iterable[dict[str, Any]], as_of: date) -> list[dict[str, Any]]:
    cutoff = as_of - timedelta(days=30)
    return [
        row for row in rows
        if not row.get("pre_registration_find")
        and row.get("registration_date")
        and row["registration_date"] <= cutoff
    ]


def activity_counts(rows, as_of, end_day, field, fallback=None):
    """Count users with a full window, including the exact cutoff day."""
    cutoff = as_of - timedelta(days=end_day)
    eligible = active = 0
    for row in rows:
        registered = row.get("registration_date")
        if not registered or registered > cutoff:
            continue
        eligible += 1
        value = row.get(field)
        if value is None and fallback:
            value = row.get(fallback)
        active += int(bool(value))
    return eligible, active, rate(active, eligible)


def activity_metrics(rows, as_of, *, months=("M3", "M6", "M12"), legacy=False,
                     m3_label="M3", include_counts=True):
    """Keep each report's original labels, fallback policy and output fields."""
    result = {}
    for month in months:
        end_day, field, fallback = MONTH_WINDOWS[month]
        eligible, active, pct = activity_counts(rows, as_of, end_day, field, fallback if legacy else None)
        label = m3_label if month == "M3" else month
        result[f"eligible{label}"] = eligible
        if include_counts:
            result[f"active{label}"] = active
        result[f"active{label}Rate"] = pct
    return result
