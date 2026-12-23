"""First-cache attributes and recovery after an unsuccessful search."""
from __future__ import annotations

from collections import defaultdict
from statistics import median
from datetime import date, timedelta
from typing import Any, Iterable

from .constants import CACHE_TYPE_LABELS, DT_BUCKETS
from .metrics import rate


def _dt_bucket(value: Any) -> tuple[str, str] | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not 1.0 <= number <= 5.0:
        return None
    for key, label, minimum, maximum in DT_BUCKETS:
        if minimum <= number <= maximum:
            return key, label
    return None


def _cache_type_label(value: Any) -> str:
    try:
        type_id = int(value)
    except (TypeError, ValueError):
        return "未知类型"
    return CACHE_TYPE_LABELS.get(type_id, f"类型 {type_id}")


def _container_type_label(value: Any) -> str:
    if value is None or str(value).strip() == "":
        return "未知容器类型"
    try:
        return f"容器类型 {int(value)}"
    except (TypeError, ValueError):
        return f"容器类型 {value}"


def analyze_cache_attributes(
    rows: Iterable[dict[str, Any]], as_of: date
) -> dict[str, Any]:
    """Compare cache attributes using only unambiguous single-cache dates."""
    valid_rows = [
        dict(row) for row in rows
        if row.get("reg_place") == "China" and not row.get("pre_registration_find")
    ]
    engagement_rows = [row for row in valid_rows if row.get("first_engagement_date")]
    exact_engagement = [
        row for row in engagement_rows
        if int(row.get("first_engagement_cache_count") or 0) == 1
    ]

    def engagement_summary(
        key: str, label: str, selected: list[dict[str, Any]]
    ) -> dict[str, Any]:
        eligible_e30 = [
            row for row in selected
            if row["first_engagement_date"] <= as_of - timedelta(days=30)
        ]
        eligible_em3 = [
            row for row in selected
            if row["first_engagement_date"] <= as_of - timedelta(days=120)
        ]
        found = sum(bool(row.get("first_engagement_found")) for row in selected)
        dnf_without_found = sum(
            bool(row.get("first_engagement_dnf"))
            and not bool(row.get("first_engagement_found"))
            for row in selected
        )
        found_and_dnf = sum(
            bool(row.get("first_engagement_found"))
            and bool(row.get("first_engagement_dnf"))
            for row in selected
        )
        return {
            "key": key,
            "label": label,
            "users": len(selected),
            "found": found,
            "foundRate": rate(found, len(selected)),
            "dnfWithoutFound": dnf_without_found,
            "dnfWithoutFoundRate": rate(dnf_without_found, len(selected)),
            "foundAndDnf": found_and_dnf,
            "foundAndDnfRate": rate(found_and_dnf, len(selected)),
            "eligibleE30": len(eligible_e30),
            "finds10E30": sum(int(row.get("finds_e30") or 0) >= 10 for row in eligible_e30),
            "finds10E30Rate": rate(
                sum(int(row.get("finds_e30") or 0) >= 10 for row in eligible_e30),
                len(eligible_e30),
            ),
            "eligibleEM3": len(eligible_em3),
            "activeEM3": sum(bool(row.get("active_e_m3")) for row in eligible_em3),
            "activeEM3Rate": rate(
                sum(bool(row.get("active_e_m3")) for row in eligible_em3),
                len(eligible_em3),
            ),
        }

    def grouped_summaries(
        selected: list[dict[str, Any]],
        field: str,
        mode: str,
        summarize,
    ) -> tuple[list[dict[str, Any]], int]:
        grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        unknown = 0
        for row in selected:
            value = row.get(field)
            if mode == "dt":
                bucket = _dt_bucket(value)
            elif mode == "cache_type":
                if value is None:
                    bucket = None
                else:
                    bucket = (str(int(value)), _cache_type_label(value))
            else:
                if value is None or str(value).strip() == "":
                    bucket = None
                else:
                    bucket = (str(value), _container_type_label(value))
            if bucket is None:
                unknown += 1
            else:
                grouped[bucket].append(row)
        items = [
            summarize(key, label, group)
            for (key, label), group in grouped.items()
        ]
        if mode != "dt" and any(item["users"] >= 30 for item in items):
            small_keys = {item["key"] for item in items if item["users"] < 30}
            if small_keys:
                small_rows = [
                    row for (key, _), group in grouped.items()
                    if key in small_keys for row in group
                ]
                items = [item for item in items if item["users"] >= 30]
                items.append(summarize("other", "其他", small_rows))
        items.sort(key=lambda item: (-item["users"], item["label"]))
        return items, unknown

    engagement_dimensions: dict[str, list[dict[str, Any]]] = {}
    engagement_unknown: dict[str, int] = {}
    for output, field, mode in (
        ("difficulty", "first_engagement_difficulty", "dt"),
        ("terrain", "first_engagement_terrain", "dt"),
        ("geocacheType", "first_engagement_geocache_type", "cache_type"),
        ("containerType", "first_engagement_container_type", "container_type"),
    ):
        engagement_dimensions[output], engagement_unknown[output] = grouped_summaries(
            exact_engagement, field, mode, engagement_summary
        )

    dnf_rows = [
        row for row in valid_rows
        if row.get("first_valid_dnf")
        and row.get("registration_date")
        and row["registration_date"] <= row["first_valid_dnf"]
        and row["first_valid_dnf"] < row["registration_date"] + timedelta(days=30)
    ]
    newcomer_failure = [
        row for row in dnf_rows
        if not row.get("first_valid_find")
        or row["first_valid_dnf"] <= row["first_valid_find"]
    ]
    exact_dnf = [
        row for row in newcomer_failure
        if int(row.get("first_valid_dnf_cache_count") or 0) == 1
    ]

    def recovery_delay(row: dict[str, Any]) -> int | None:
        recovered = row.get("first_find_on_or_after_dnf")
        first_dnf = row.get("first_valid_dnf")
        if not recovered or not first_dnf:
            return None
        days = (recovered - first_dnf).days
        return days if days >= 0 else None

    def recovery_summary(
        key: str, label: str, selected: list[dict[str, Any]]
    ) -> dict[str, Any]:
        eligible = [
            row for row in selected
            if row["first_valid_dnf"] <= as_of - timedelta(days=30)
        ]
        recovered = [
            row for row in eligible
            if recovery_delay(row) is not None and recovery_delay(row) <= 30
        ]
        same_day = [row for row in recovered if recovery_delay(row) == 0]
        delayed = [row for row in recovered if 1 <= recovery_delay(row) <= 30]
        comparable = [
            row for row in recovered
            if row.get("first_valid_dnf_cache")
            and row.get("first_find_on_or_after_dnf_cache")
        ]
        same_cache = sum(
            row["first_valid_dnf_cache"] == row["first_find_on_or_after_dnf_cache"]
            for row in comparable
        )
        delays = [recovery_delay(row) for row in delayed]
        return {
            "key": key,
            "label": label,
            "users": len(selected),
            "eligibleRecovery30": len(eligible),
            "recoveredWithin30": len(recovered),
            "recoveredWithin30Rate": rate(len(recovered), len(eligible)),
            "sameDayFound": len(same_day),
            "sameDayFoundRate": rate(len(same_day), len(eligible)),
            "recoveredDays1To30": len(delayed),
            "recoveredDays1To30Rate": rate(len(delayed), len(eligible)),
            "medianRecoveryDays1To30": round(float(median(delays)), 1) if delays else None,
            "cacheComparableRecoveries": len(comparable),
            "sameCacheRecoveries": same_cache,
            "sameCacheRecoveryShare": rate(same_cache, len(comparable)),
        }

    recovery_dimensions: dict[str, list[dict[str, Any]]] = {}
    recovery_unknown: dict[str, int] = {}
    for output, field, mode in (
        ("difficulty", "first_valid_dnf_difficulty", "dt"),
        ("terrain", "first_valid_dnf_terrain", "dt"),
        ("geocacheType", "first_valid_dnf_geocache_type", "cache_type"),
        ("containerType", "first_valid_dnf_container_type", "container_type"),
    ):
        recovery_dimensions[output], recovery_unknown[output] = grouped_summaries(
            exact_dnf, field, mode, recovery_summary
        )

    overall_recovery = recovery_summary("all", "全部唯一缓存首 DNF", exact_dnf)

    def period_result(
        key: str,
        label: str,
        predicate,
    ) -> dict[str, Any]:
        period_engagement = [row for row in exact_engagement if predicate(row)]
        period_dnf = [row for row in exact_dnf if predicate(row)]
        period_engagement_dimensions: dict[str, list[dict[str, Any]]] = {}
        period_recovery_dimensions: dict[str, list[dict[str, Any]]] = {}
        for output, engagement_field, recovery_field, mode in (
            ("difficulty", "first_engagement_difficulty", "first_valid_dnf_difficulty", "dt"),
            ("terrain", "first_engagement_terrain", "first_valid_dnf_terrain", "dt"),
            ("geocacheType", "first_engagement_geocache_type", "first_valid_dnf_geocache_type", "cache_type"),
            ("containerType", "first_engagement_container_type", "first_valid_dnf_container_type", "container_type"),
        ):
            period_engagement_dimensions[output], _ = grouped_summaries(
                period_engagement, engagement_field, mode, engagement_summary
            )
            period_recovery_dimensions[output], _ = grouped_summaries(
                period_dnf, recovery_field, mode, recovery_summary
            )
        return {
            "key": key,
            "label": label,
            "firstEngagementUsers": len(period_engagement),
            "firstEngagementSummary": engagement_summary(
                "all", "全部唯一缓存首次活动", period_engagement
            ),
            "firstEngagementDimensions": period_engagement_dimensions,
            "firstDnfUsers": len(period_dnf),
            "firstDnfRecoverySummary": recovery_summary(
                "all", "全部唯一缓存首 DNF", period_dnf
            ),
            "firstDnfRecoveryDimensions": period_recovery_dimensions,
        }

    period_comparisons = {
        "2025_video_wave": period_result(
            "2025_video_wave",
            "2025 高播放视频合并窗口",
            lambda row: date(2025, 8, 6) <= row["registration_date"] <= date(2025, 8, 13),
        ),
        "2025_adjacent": period_result(
            "2025_adjacent",
            "2025 年 5–7 月及 9–11 月",
            lambda row: date(2025, 5, 1) <= row["registration_date"] <= date(2025, 11, 30)
            and row["registration_date"].month != 8,
        ),
    }
    return {
        "scope": "reg_place = China；排除注册前 Found 异常",
        "attribution": "主分析仅使用首次活动日或首次 DNF 日恰有一个缓存的用户",
        "minimumDisplayedCategoricalGroupUsers": 30,
        "firstEngagement": {
            "allEngagementUsers": len(engagement_rows),
            "exactSingleCacheUsers": len(exact_engagement),
            "ambiguousMultiCacheUsers": len(engagement_rows) - len(exact_engagement),
            "dimensions": engagement_dimensions,
            "unknownAttributeUsers": engagement_unknown,
        },
        "firstDnfRecovery": {
            "newcomerFailureUsers": len(newcomer_failure),
            "exactSingleCacheUsers": len(exact_dnf),
            "ambiguousMultiCacheUsers": len(newcomer_failure) - len(exact_dnf),
            **{key: value for key, value in overall_recovery.items() if key not in {"key", "label", "users"}},
            "dimensions": recovery_dimensions,
            "unknownAttributeUsers": recovery_unknown,
        },
        "periodComparisons": period_comparisons,
    }
