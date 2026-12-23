"""History of caches before the first engagement."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Iterable

from .metrics import rate


def analyze_cache_historical_freshness(
    rows: Iterable[dict[str, Any]], as_of: date
) -> dict[str, Any]:
    """Compare first-activity outcomes by history known before that activity."""
    selected = [
        dict(row) for row in rows
        if row.get("reg_place") == "China"
        and not row.get("pre_registration_find")
        and row.get("registration_date")
        and row["registration_date"].year >= 2024
        and row.get("first_engagement_date")
        and int(row.get("first_engagement_cache_count") or 0) == 1
    ]

    def summarize(key: str, label: str, group: list[dict[str, Any]]) -> dict[str, Any]:
        eligible_d30 = [
            row for row in group
            if row["registration_date"] <= as_of - timedelta(days=30)
        ]
        eligible_m3 = [
            row for row in group
            if row["registration_date"] <= as_of - timedelta(days=120)
        ]
        first_day_found = sum(bool(row.get("first_engagement_found")) for row in group)
        first_day_dnf_only = sum(
            bool(row.get("first_engagement_dnf"))
            and not bool(row.get("first_engagement_found"))
            for row in group
        )
        d30_found = sum(int(row.get("finds_d30") or 0) > 0 for row in eligible_d30)
        active_m3 = sum(bool(row.get("active_m3")) for row in eligible_m3)
        return {
            "key": key,
            "label": label,
            "users": len(group),
            "firstDayFound": first_day_found,
            "firstDayFoundRate": rate(first_day_found, len(group)),
            "firstDayDnfOnly": first_day_dnf_only,
            "firstDayDnfOnlyRate": rate(first_day_dnf_only, len(group)),
            "eligibleD30": len(eligible_d30),
            "d30Found": d30_found,
            "d30FoundRate": rate(d30_found, len(eligible_d30)),
            "eligibleM3": len(eligible_m3),
            "activeM3": active_m3,
            "activeM3Rate": rate(active_m3, len(eligible_m3)),
        }

    freshness_definitions = (
        ("within_30", "此前 1–30 天有 Found", lambda days: days is not None and days <= 30),
        ("days_31_180", "此前 31–180 天有 Found", lambda days: days is not None and 31 <= days <= 180),
        ("over_180", "此前超过 180 天有 Found", lambda days: days is not None and days > 180),
        ("no_prior_found", "此前无可观察 Found", lambda days: days is None),
    )

    def days_since_prior_found(row: dict[str, Any]) -> int | None:
        prior = row.get("first_engagement_cache_prior_found")
        if not prior:
            return None
        days = (row["first_engagement_date"] - prior).days
        return days if days >= 1 else None

    freshness_bands = []
    for key, label, predicate in freshness_definitions:
        group = [row for row in selected if predicate(days_since_prior_found(row))]
        freshness_bands.append(summarize(key, label, group))

    age_definitions = (
        ("under_1y", "不足 1 年", 0, 365),
        ("years_1_3", "1–3 年", 365, 365 * 3),
        ("years_3_7", "3–7 年", 365 * 3, 365 * 7),
        ("years_7_plus", "7 年及以上", 365 * 7, None),
    )

    def cache_age_days(row: dict[str, Any]) -> int | None:
        placed = row.get("first_engagement_cache_placed_date")
        if not placed:
            return None
        days = (row["first_engagement_date"] - placed).days
        return days if days >= 0 else None

    age_bands = []
    for key, label, minimum, maximum in age_definitions:
        group = [
            row for row in selected
            if cache_age_days(row) is not None
            and cache_age_days(row) >= minimum
            and (maximum is None or cache_age_days(row) < maximum)
        ]
        age_bands.append(summarize(key, label, group))

    prior_dnf_definitions = (
        ("none", "过去 90 天 0 条 DNF", lambda count: count == 0),
        ("one", "过去 90 天 1 条 DNF", lambda count: count == 1),
        ("two_three", "过去 90 天 2–3 条 DNF", lambda count: 2 <= count <= 3),
        ("four_plus", "过去 90 天 4+ 条 DNF", lambda count: count >= 4),
    )
    prior_dnf_bands = []
    for key, label, predicate in prior_dnf_definitions:
        group = [
            row for row in selected
            if predicate(int(row.get("first_engagement_cache_prior_dnf_90") or 0))
        ]
        prior_dnf_bands.append(summarize(key, label, group))

    return {
        "scope": "reg_place = China；注册年份 >= 2024；首次活动日唯一缓存",
        "users": len(selected),
        "eligibleD30": sum(
            row["registration_date"] <= as_of - timedelta(days=30)
            for row in selected
        ),
        "eligibleM3": sum(
            row["registration_date"] <= as_of - timedelta(days=120)
            for row in selected
        ),
        "freshnessBands": freshness_bands,
        "cacheAgeBands": age_bands,
        "priorDnfBands": prior_dnf_bands,
    }
