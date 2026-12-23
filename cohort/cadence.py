"""Participation cadence and later activity."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Iterable

from .metrics import activity_metrics, rate


def _cadence_activity_summary(
    rows: list[dict[str, Any]], as_of: date
) -> dict[str, Any]:
    return {"users": len(rows), **activity_metrics(rows, as_of)}


def analyze_engagement_cadence(
    rows: Iterable[dict[str, Any]], as_of: date
) -> dict[str, Any]:
    """Compare single-day and multi-day finding while controlling D30 depth."""
    eligible = [
        dict(row) for row in rows
        if row.get("reg_place") == "China"
        and not row.get("pre_registration_find")
        and row.get("registration_date")
        and row["registration_date"] <= as_of - timedelta(days=30)
    ]

    def period_label(row: dict[str, Any]) -> str:
        year = row["registration_date"].year
        if year <= 2020:
            return "2017–2020"
        if year <= 2023:
            return "2021–2023"
        if year <= 2025:
            return "2024–2025"
        return f"{as_of.year} YTD"

    period_trends = []
    labels = ("2017–2020", "2021–2023", "2024–2025", f"{as_of.year} YTD")
    for label in labels:
        selected = [row for row in eligible if period_label(row) == label]
        finders = [row for row in selected if int(row.get("finds_d30") or 0) > 0]
        multi_day = [row for row in finders if int(row.get("find_days_d30") or 0) >= 2]
        four_plus_days = [row for row in finders if int(row.get("find_days_d30") or 0) >= 4]
        period_trends.append({
            "period": label,
            "eligibleD30": len(selected),
            "findersD30": len(finders),
            "finderRate": rate(len(finders), len(selected)),
            "multiDayFinders": len(multi_day),
            "multiDayShareAmongFinders": rate(len(multi_day), len(finders)),
            "fourPlusDayFinders": len(four_plus_days),
            "fourPlusDayShareAmongFinders": rate(len(four_plus_days), len(finders)),
            "finds3PlusUsers": sum(int(row.get("finds_d30") or 0) >= 3 for row in selected),
            "finds3PlusRate": rate(
                sum(int(row.get("finds_d30") or 0) >= 3 for row in selected), len(selected)
            ),
            "finds10PlusUsers": sum(int(row.get("finds_d30") or 0) >= 10 for row in selected),
            "finds10PlusRate": rate(
                sum(int(row.get("finds_d30") or 0) >= 10 for row in selected), len(selected)
            ),
        })

    recent = [row for row in eligible if row["registration_date"].year >= 2024]
    depth_definitions = (
        ("finds_1_2", "1–2 找", lambda row: 1 <= int(row.get("finds_d30") or 0) <= 2),
        ("finds_3_9", "3–9 找", lambda row: 3 <= int(row.get("finds_d30") or 0) <= 9),
        ("finds_10_plus", "10+ 找", lambda row: int(row.get("finds_d30") or 0) >= 10),
    )
    cadence_definitions = (
        ("single_day", "1 个找寻日", lambda row: int(row.get("find_days_d30") or 0) == 1),
        ("multi_day", "2+ 个找寻日", lambda row: int(row.get("find_days_d30") or 0) >= 2),
    )
    depth_cadence = []
    for depth_key, depth_label, depth_predicate in depth_definitions:
        depth_rows = [row for row in recent if depth_predicate(row)]
        for cadence_key, cadence_label, cadence_predicate in cadence_definitions:
            selected = [row for row in depth_rows if cadence_predicate(row)]
            summary = _cadence_activity_summary(selected, as_of)
            summary.update({
                "depthKey": depth_key,
                "depthLabel": depth_label,
                "cadenceKey": cadence_key,
                "cadenceLabel": cadence_label,
                "depthUsers": len(depth_rows),
                "shareWithinDepth": rate(len(selected), len(depth_rows)),
            })
            depth_cadence.append(summary)

    return {
        "scope": "reg_place = China",
        "eligibleD30Users": len(eligible),
        "recentStartYear": 2024,
        "recentEligibleD30Users": len(recent),
        "periodTrends": period_trends,
        "recentDepthCadence": depth_cadence,
    }
