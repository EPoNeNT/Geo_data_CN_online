"""City attribution and first-engagement outcomes."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Iterable

from .constants import (
    CITY_COHORT_TOP_N, MULTI_CITY_LABEL, NO_POST_REGISTRATION_ACTIVITY_LABEL,
    PLAYER_ENGAGEMENT_LOG_TYPES, UNKNOWN_CITY_LABEL,
)
from .metrics import activity_metrics, rate


def _city_group_summary(
    label: str,
    rows: list[dict[str, Any]],
    total_valid_users: int,
    as_of: date,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "group": label,
        "city": label,
        "groupUsers": len(rows),
        "groupShare": rate(len(rows), total_valid_users),
    }
    engagement_rows = [row for row in rows if row.get("first_engagement_date")]
    result["firstDayFound"] = sum(bool(row.get("first_engagement_found")) for row in engagement_rows)
    result["firstDayDnf"] = sum(bool(row.get("first_engagement_dnf")) for row in engagement_rows)
    result["firstDayAttended"] = sum(bool(row.get("first_engagement_attended")) for row in engagement_rows)
    result["firstDayDnfWithoutFound"] = sum(
        bool(row.get("first_engagement_dnf")) and not bool(row.get("first_engagement_found"))
        for row in engagement_rows
    )
    result["firstDayFoundAndDnf"] = sum(
        bool(row.get("first_engagement_found")) and bool(row.get("first_engagement_dnf"))
        for row in engagement_rows
    )
    for field in ("firstDayFound", "firstDayDnf", "firstDayAttended"):
        result[f"{field}Rate"] = rate(result[field], len(engagement_rows))
    for field in ("firstDayDnfWithoutFound", "firstDayFoundAndDnf"):
        result[f"{field}Rate"] = rate(result[field], len(engagement_rows))

    eligible_e30 = [
        row for row in engagement_rows
        if row["first_engagement_date"] <= as_of - timedelta(days=30)
    ]
    found_e30 = sum(int(row.get("finds_e30") or 0) > 0 for row in eligible_e30)
    finds10_e30 = sum(int(row.get("finds_e30") or 0) >= 10 for row in eligible_e30)
    result.update({
        "eligibleE30": len(eligible_e30),
        "foundE30": found_e30,
        "foundE30Rate": rate(found_e30, len(eligible_e30)),
        "finds10E30": finds10_e30,
        "finds10E30Rate": rate(finds10_e30, len(eligible_e30)),
        "e30Depth": [
            {
                "key": key,
                "label": depth_label,
                "users": sum(
                    minimum <= int(row.get("finds_e30") or 0)
                    and (maximum is None or int(row.get("finds_e30") or 0) <= maximum)
                    for row in eligible_e30
                ),
            }
            for key, depth_label, minimum, maximum in (
                ("finds_0", "0找", 0, 0),
                ("finds_1_2", "1–2找", 1, 2),
                ("finds_3_9", "3–9找", 3, 9),
                ("finds_10_plus", "10+找", 10, None),
            )
        ],
    })
    for depth in result["e30Depth"]:
        depth["share"] = rate(depth["users"], len(eligible_e30))

    for metric, end_day, source_field in (
        ("EM1", 60, "active_e_m1"),
        ("EM3", 120, "active_e_m3"),
        ("EM6", 210, "active_e_m6"),
        ("EM12", 390, "active_e_m12"),
    ):
        eligible = [
            row for row in engagement_rows
            if row["first_engagement_date"] <= as_of - timedelta(days=end_day)
        ]
        active = sum(bool(row.get(source_field)) for row in eligible)
        result[f"eligible{metric}"] = len(eligible)
        result[f"active{metric}"] = active
        result[f"active{metric}Rate"] = rate(active, len(eligible))

    for metric, end_day, predicate in (
        ("FirstFindD7", 7, lambda row: int(row.get("finds_d7") or 0) > 0),
        ("FirstFindD30", 30, lambda row: int(row.get("finds_d30") or 0) > 0),
        ("Finds10D30", 30, lambda row: int(row.get("finds_d30") or 0) >= 10),
        ("FirstFindD90", 90, lambda row: int(row.get("finds_d90") or 0) > 0),
        ("Finds10D90", 90, lambda row: int(row.get("finds_d90") or 0) >= 10),
    ):
        eligible = [
            row for row in rows
            if row.get("registration_date")
            and row["registration_date"] <= as_of - timedelta(days=end_day)
        ]
        count = sum(bool(predicate(row)) for row in eligible)
        result[f"eligible{metric.removeprefix('FirstFind').removeprefix('Finds10')}"] = len(eligible)
        result[metric[0].lower() + metric[1:]] = count
        result[metric[0].lower() + metric[1:] + "Rate"] = rate(count, len(eligible))

    result.update(activity_metrics(rows, as_of, months=("M1", "M3", "M6", "M12"), legacy=True))
    return result


def analyze_city_cohorts(rows: Iterable[dict[str, Any]], as_of: date) -> dict[str, Any]:
    """Compare China users by their first post-registration engagement city."""
    valid_rows = [
        dict(row) for row in rows
        if row.get("reg_place") == "China" and not row.get("pre_registration_find")
    ]
    def city_label(row: dict[str, Any]) -> str:
        if not row.get("first_engagement_date"):
            return NO_POST_REGISTRATION_ACTIVITY_LABEL
        city = str(row.get("first_engagement_city") or "").strip()
        return city or UNKNOWN_CITY_LABEL

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in valid_rows:
        grouped[city_label(row)].append(row)

    special_labels = {
        MULTI_CITY_LABEL,
        UNKNOWN_CITY_LABEL,
        NO_POST_REGISTRATION_ACTIVITY_LABEL,
    }
    concrete_labels = sorted(
        (label for label in grouped if label not in special_labels),
        key=lambda label: (-len(grouped[label]), label),
    )
    top_labels = concrete_labels[:CITY_COHORT_TOP_N]
    remaining_rows = [
        row for label in concrete_labels[CITY_COHORT_TOP_N:] for row in grouped[label]
    ]
    display_groups = [
        _city_group_summary(label, grouped[label], len(valid_rows), as_of)
        for label in top_labels
    ]
    if remaining_rows:
        display_groups.append(
            _city_group_summary("其他城市", remaining_rows, len(valid_rows), as_of)
        )
    display_groups.extend(
        _city_group_summary(label, grouped[label], len(valid_rows), as_of)
        for label in (MULTI_CITY_LABEL, UNKNOWN_CITY_LABEL, NO_POST_REGISTRATION_ACTIVITY_LABEL)
        if grouped.get(label)
    )

    all_groups = [
        _city_group_summary(label, grouped[label], len(valid_rows), as_of)
        for label in sorted(grouped, key=lambda label: (-len(grouped[label]), label))
    ]
    exact_city_users = sum(
        len(grouped[label]) for label in concrete_labels
    )
    comparison_labels = concrete_labels[:6]

    def period_summary(
        key: str,
        label: str,
        selected: list[dict[str, Any]],
        start: str,
        end: str,
    ) -> dict[str, Any]:
        period_groups = [
            _city_group_summary(
                city,
                [row for row in selected if city_label(row) == city],
                len(selected),
                as_of,
            )
            for city in comparison_labels
        ]
        return {
            "key": key,
            "label": label,
            "start": start,
            "end": end,
            "totalUsers": len(selected),
            "summary": _city_group_summary(label, selected, len(selected), as_of),
            "groups": period_groups,
        }

    year_comparisons = [
        period_summary(
            str(year),
            f"{year} 年",
            [row for row in valid_rows if row["registration_date"].year == year],
            f"{year}-01-01",
            min(as_of, date(year, 12, 31)).isoformat(),
        )
        for year in (2023, 2024, 2025, 2026)
    ]
    video_rows = [
        row for row in valid_rows
        if date(2025, 8, 6) <= row["registration_date"] <= date(2025, 8, 13)
    ]
    adjacent_rows = [
        row for row in valid_rows
        if date(2025, 5, 1) <= row["registration_date"] <= date(2025, 11, 30)
        and row["registration_date"].month != 8
    ]
    event_comparisons = {
        "2025_video_wave": period_summary(
            "2025_video_wave", "2025 高播放视频合并窗口", video_rows,
            "2025-08-06", "2025-08-13",
        ),
        "2025_adjacent": period_summary(
            "2025_adjacent", "2025 年 5–7 月及 9–11 月", adjacent_rows,
            "2025-05-01", "2025-11-30（不含8月）",
        ),
    }
    return {
        "scope": "reg_place = China",
        "attribution": "注册后首次有效活动所在城市",
        "validLogTypes": list(PLAYER_ENGAGEMENT_LOG_TYPES),
        "totalValidUsers": len(valid_rows),
        "exactCityUsers": exact_city_users,
        "exactCityCoverage": rate(exact_city_users, len(valid_rows)),
        "uniqueExactCities": len(concrete_labels),
        "topN": CITY_COHORT_TOP_N,
        "displayCityLabels": comparison_labels,
        "groups": display_groups,
        "allGroups": all_groups,
        "yearComparisons": year_comparisons,
        "eventComparisons": event_comparisons,
    }
