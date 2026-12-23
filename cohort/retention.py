"""Quarter comparisons, lifecycle and retention by registration cohort."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Iterable

from .constants import MONTH_WINDOWS
from .metrics import quarter_label, quarter_start, rate, shift_quarter


def _quarter_rows(
    rows: Iterable[dict[str, Any]], quarter_start_date: date
) -> list[dict[str, Any]]:
    end = shift_quarter(quarter_start_date, 1)
    selected = []
    for source in rows:
        registration = source.get("registration_date")
        if (
            not registration
            or not (quarter_start_date <= registration < end)
            or source.get("pre_registration_find")
        ):
            continue
        row = dict(source)
        row.setdefault("cohort_month", date(registration.year, registration.month, 1))
        for key, default in (
            ("finds_d7", 0), ("finds_d30", 0), ("finds_d90", 0),
            ("active_d30", False), ("active_d90", False),
            ("active_last30", False), ("has_engagement", False),
            ("first_valid_find", None), ("last_engagement", None),
        ):
            row.setdefault(key, default)
        selected.append(row)
    return selected


def _quarter_comparison_item(
    rows: list[dict[str, Any]], quarter_start_date: date, as_of: date
) -> dict[str, Any]:
    total = len(rows)
    month_counts: dict[str, int] = defaultdict(int)
    day_counts: dict[str, int] = defaultdict(int)
    for row in rows:
        registration = row["registration_date"]
        month_counts[f"{registration.year:04d}-{registration.month:02d}"] += 1
        day_counts[registration.isoformat()] += 1
    summary = summarize_cohorts(rows, as_of)
    metrics = dict(summary[0]) if summary else {}
    china_users = sum(row.get("reg_place") == "China" for row in rows)
    no_find_users = sum(row.get("first_valid_find") is None for row in rows)
    peak_month = max(month_counts.values(), default=0)
    peak_day = max(day_counts.values(), default=0)
    return {
        "quarter": quarter_label(quarter_start_date),
        "totalValidUsers": total,
        "chinaUsers": china_users,
        "chinaShare": rate(china_users, total),
        "noFindUsers": no_find_users,
        "noFindShare": rate(no_find_users, total),
        "peakMonthShare": rate(peak_month, total),
        "peakDayShare": rate(peak_day, total),
        "metrics": metrics,
    }


def analyze_focus_quarter(rows: Iterable[dict[str, Any]], quarter_start_date: date, as_of: date) -> dict[str, Any]:
    """Return raw, reproducible diagnostics for one registration quarter."""
    source_rows = list(rows)
    selected = _quarter_rows(source_rows, quarter_start_date)
    def aggregate(subset):
        summary = summarize_cohorts(subset, as_of)
        out = {key: value for key, value in (summary[0].items() if summary else [])}
        return out
    place_counts = defaultdict(int)
    month_counts = defaultdict(int)
    day_counts = defaultdict(int)
    for row in selected:
        place_counts[row.get("reg_place") or "未标注"] += 1
        registration = row["registration_date"]
        month_counts[f"{registration.year:04d}-{registration.month:02d}"] += 1
        day_counts[registration.isoformat()] += 1
    return {"quarter": quarter_label(quarter_start_date), "quarterStart": quarter_start_date.isoformat(),
            "totalValidUsers": len(selected),
            "registrationMonthCounts": dict(sorted(month_counts.items())),
            "registrationDayCounts": dict(sorted(day_counts.items())),
            "regPlaceCounts": dict(sorted(place_counts.items())),
            "cohorts": {"overall": aggregate(selected), "china": aggregate([r for r in selected if r.get("reg_place") == "China"]), "nonChina": aggregate([r for r in selected if r.get("reg_place") != "China"])},
            "comparisonQuarters": [
                _quarter_comparison_item(
                    _quarter_rows(source_rows, shift_quarter(quarter_start_date, offset)),
                    shift_quarter(quarter_start_date, offset),
                    as_of,
                )
                for offset in (-1, 0, 1)
            ]}


def _new_summary(cohort_quarter: date) -> dict[str, Any]:
    return {
        "cohortQuarter": quarter_label(cohort_quarter),
        "cohortQuarterStart": cohort_quarter.isoformat(),
        "observedUsers": 0,
        "validUsers": 0,
        "excludedPreRegistrationFind": 0,
        "eligibleD7": 0,
        "firstFindD7": 0,
        "eligibleD30": 0,
        "firstFindD30": 0,
        "finds10D30": 0,
        "eligibleD90": 0,
        "firstFindD90": 0,
        "finds10D90": 0,
        "eligibleActiveD30": 0,
        "activeD30": 0,
        "eligibleActiveD90": 0,
        "activeD90": 0,
        "eligibleActiveM1": 0, "activeM1": 0,
        "eligibleActiveM2": 0, "activeM2": 0,
        "eligibleActiveM3": 0, "activeM3": 0,
        "eligibleActiveM6": 0, "activeM6": 0,
        "eligibleActiveM12": 0, "activeM12": 0,
        "activeLast30": 0,
        "eligibleChurn30": 0,
        "churn30": 0,
        "lifecycleEligible": 0,
        "lifecycleNoFindNoD90": 0, "lifecycleNoFindD90": 0,
        "lifecycleFinds1To9NoD90": 0, "lifecycleFinds1To9D90": 0,
        "lifecycleFinds10PlusNoD90": 0, "lifecycleFinds10PlusD90": 0,
    }


def summarize_cohorts(rows: Iterable[dict[str, Any]], as_of: date) -> list[dict[str, Any]]:
    """Aggregate user rows into reproducible, maturity-aware cohort metrics."""
    summaries: dict[date, dict[str, Any]] = {}
    for row in rows:
        cohort_quarter = quarter_start(row["cohort_month"])
        summary = summaries.setdefault(cohort_quarter, _new_summary(cohort_quarter))
        summary["observedUsers"] += 1
        if row["pre_registration_find"]:
            summary["excludedPreRegistrationFind"] += 1
            continue

        summary["validUsers"] += 1
        registration_date = row["registration_date"]

        if registration_date <= as_of - timedelta(days=7):
            summary["eligibleD7"] += 1
            summary["firstFindD7"] += int(row["first_valid_find"] is not None and row["finds_d7"] > 0)
        if registration_date <= as_of - timedelta(days=30):
            summary["eligibleD30"] += 1
            summary["firstFindD30"] += int(row["first_valid_find"] is not None and row["finds_d30"] > 0)
            summary["finds10D30"] += int((row["finds_d30"] or 0) >= 10)
        if registration_date <= as_of - timedelta(days=90):
            summary["eligibleD90"] += 1
            summary["firstFindD90"] += int(row["first_valid_find"] is not None and row["finds_d90"] > 0)
            summary["finds10D90"] += int((row["finds_d90"] or 0) >= 10)
        if registration_date <= as_of - timedelta(days=60):
            summary["eligibleActiveD30"] += 1
            summary["activeD30"] += int(bool(row["active_d30"]))
        if registration_date <= as_of - timedelta(days=120):
            summary["eligibleActiveD90"] += 1
            summary["activeD90"] += int(bool(row["active_d90"]))
            summary["lifecycleEligible"] += 1
            finds = row.get("finds_d90") or 0
            bucket = "NoFind" if finds == 0 else ("Finds1To9" if finds < 10 else "Finds10Plus")
            suffix = "D90" if row.get("active_d90") else "NoD90"
            summary[f"lifecycle{bucket}{suffix}"] += 1
        for label, (end_day, source_field, fallback_field) in MONTH_WINDOWS.items():
            if registration_date <= as_of - timedelta(days=end_day):
                summary[f"eligibleActive{label}"] += 1
                value = row.get(source_field)
                if value is None and fallback_field:
                    value = row.get(fallback_field)
                summary[f"active{label}"] += int(bool(value))
        summary["activeLast30"] += int(bool(row.get("active_last30")))
        if registration_date <= as_of - timedelta(days=30) and row["has_engagement"]:
            summary["eligibleChurn30"] += 1
            last_engagement = row["last_engagement"]
            summary["churn30"] += int(last_engagement is not None and last_engagement <= as_of - timedelta(days=30))

    output = []
    metric_pairs = {
        "firstFindD7Rate": ("firstFindD7", "eligibleD7"),
        "firstFindD30Rate": ("firstFindD30", "eligibleD30"),
        "finds10D30Rate": ("finds10D30", "eligibleD30"),
        "firstFindD90Rate": ("firstFindD90", "eligibleD90"),
        "finds10D90Rate": ("finds10D90", "eligibleD90"),
        "activeD30Rate": ("activeD30", "eligibleActiveD30"),
        "activeD90Rate": ("activeD90", "eligibleActiveD90"),
        "activeM1Rate": ("activeM1", "eligibleActiveM1"),
        "activeM2Rate": ("activeM2", "eligibleActiveM2"),
        "activeM3Rate": ("activeM3", "eligibleActiveM3"),
        "activeM6Rate": ("activeM6", "eligibleActiveM6"),
        "activeM12Rate": ("activeM12", "eligibleActiveM12"),
        "activeLast30Rate": ("activeLast30", "validUsers"),
        "churn30Rate": ("churn30", "eligibleChurn30"),
    }
    for cohort_month in sorted(summaries):
        summary = summaries[cohort_month]
        for field, (numerator, denominator) in metric_pairs.items():
            summary[field] = rate(summary[numerator], summary[denominator])
        for numerator, denominator in (
            ("firstFindD7", "eligibleD7"),
            ("firstFindD30", "eligibleD30"),
            ("finds10D30", "eligibleD30"),
            ("firstFindD90", "eligibleD90"),
            ("finds10D90", "eligibleD90"),
            ("activeD30", "eligibleActiveD30"),
            ("activeD90", "eligibleActiveD90"),
            ("activeLast30", "validUsers"),
            ("churn30", "eligibleChurn30"),
        ):
                summary[f"{numerator}Display"] = (
                summary[numerator] if summary[denominator] else None
            )
        for field in ("lifecycleNoFindNoD90", "lifecycleNoFindD90", "lifecycleFinds1To9NoD90", "lifecycleFinds1To9D90", "lifecycleFinds10PlusNoD90", "lifecycleFinds10PlusD90"):
            summary[f"{field}Rate"] = rate(summary[field], summary["lifecycleEligible"])
        output.append(summary)
    return output
