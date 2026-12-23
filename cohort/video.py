"""Video publication windows, conversion funnels and DNF recovery."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Iterable

from .constants import VIDEO_PUBLICATIONS
from .metrics import activity_counts, activity_metrics, rate


def _video_behavior_summary(rows: list[dict[str, Any]], as_of: date) -> dict[str, Any]:
    total = len(rows)

    def share(count: int) -> float | None:
        return rate(count, total)

    eligible_m3, active_m3, active_m3_rate = activity_counts(rows, as_of, 120, "active_m3")
    eligible_m6, active_m6, active_m6_rate = activity_counts(rows, as_of, 210, "active_m6")
    eligible_m12, active_m12, active_m12_rate = activity_counts(rows, as_of, 390, "active_m12")
    found = [row for row in rows if int(row.get("finds_d30") or 0) > 0]
    dnf = [row for row in rows if int(row.get("dnf_d30") or 0) > 0]
    first_find_d2 = sum(
        bool(row.get("first_valid_find"))
        and 0 <= (row["first_valid_find"] - row["registration_date"]).days <= 2
        for row in rows
    )
    return {
        "users": total,
        "firstFindD2Rate": share(first_find_d2),
        "firstFindD7Rate": share(sum(int(row.get("finds_d7") or 0) > 0 for row in rows)),
        "firstFindD30Rate": share(len(found)),
        "finds10D30Rate": share(sum(int(row.get("finds_d30") or 0) >= 10 for row in rows)),
        "dnfD30Rate": share(len(dnf)),
        "noFoundOrDnfRate": share(sum(
            int(row.get("finds_d30") or 0) == 0 and int(row.get("dnf_d30") or 0) == 0
            for row in rows
        )),
        "dnfOnlyRate": share(sum(
            int(row.get("finds_d30") or 0) == 0 and int(row.get("dnf_d30") or 0) > 0
            for row in rows
        )),
        "foundOnlyRate": share(sum(
            int(row.get("finds_d30") or 0) > 0 and int(row.get("dnf_d30") or 0) == 0
            for row in rows
        )),
        "foundDnfRate": share(sum(
            int(row.get("finds_d30") or 0) > 0 and int(row.get("dnf_d30") or 0) > 0
            for row in rows
        )),
        "eligibleM3": eligible_m3,
        "activeM3": active_m3,
        "activeM3Rate": active_m3_rate,
        "eligibleM6": eligible_m6,
        "activeM6": active_m6,
        "activeM6Rate": active_m6_rate,
        "eligibleM12": eligible_m12,
        "activeM12": active_m12,
        "activeM12Rate": active_m12_rate,
    }


def _video_conversion_funnel(rows: list[dict[str, Any]], as_of: date) -> dict[str, Any]:
    """Build a nested D30 conversion funnel and later activity by find depth."""
    eligible = [
        row for row in rows
        if row.get("registration_date")
        and row["registration_date"] <= as_of - timedelta(days=30)
    ]
    stage_definitions = (
        ("any_action", "D30内有Found、DNF或Attended", lambda row: (
            int(row.get("finds_d30") or 0)
            + int(row.get("dnf_d30") or 0)
            + int(row.get("attended_d30") or 0)
        ) > 0),
        ("found_1_plus", "D30内至少1找", lambda row: int(row.get("finds_d30") or 0) >= 1),
        ("found_3_plus", "D30内至少3找", lambda row: int(row.get("finds_d30") or 0) >= 3),
        ("found_5_plus", "D30内至少5找", lambda row: int(row.get("finds_d30") or 0) >= 5),
        ("found_10_plus", "D30内至少10找", lambda row: int(row.get("finds_d30") or 0) >= 10),
    )
    stages = []
    prior_count = len(eligible)
    for key, label, predicate in stage_definitions:
        count = sum(predicate(row) for row in eligible)
        stages.append({
            "key": key,
            "label": label,
            "users": count,
            "cohortRate": rate(count, len(eligible)),
            "priorStepRate": rate(count, prior_count),
        })
        prior_count = count

    depth_definitions = (
        ("finds_0", "0找", 0, 0),
        ("finds_1_2", "1–2找", 1, 2),
        ("finds_3_4", "3–4找", 3, 4),
        ("finds_5_9", "5–9找", 5, 9),
        ("finds_10_plus", "10+找", 10, None),
    )
    depth_groups = []
    for key, label, minimum, maximum in depth_definitions:
        selected = [
            row for row in eligible
            if int(row.get("finds_d30") or 0) >= minimum
            and (maximum is None or int(row.get("finds_d30") or 0) <= maximum)
        ]
        result: dict[str, Any] = {
            "key": key,
            "label": label,
            "users": len(selected),
            "cohortShare": rate(len(selected), len(eligible)),
        }
        result.update(activity_metrics(selected, as_of))
        depth_groups.append(result)
    return {
        "registeredUsers": len(rows),
        "eligibleD30": len(eligible),
        "stages": stages,
        "findDepthRetention": depth_groups,
    }


def _first_dnf_recovery_summary(rows: list[dict[str, Any]], as_of: date) -> dict[str, Any]:
    """Describe recovery after a first DNF recorded in the first 30 days."""
    dnf_rows = [
        row for row in rows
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
    found_before_dnf = [
        row for row in dnf_rows
        if row.get("first_valid_find")
        and row["first_valid_find"] < row["first_valid_dnf"]
    ]

    def delay(row: dict[str, Any]) -> int | None:
        recovered = row.get("first_find_on_or_after_dnf")
        first_dnf = row.get("first_valid_dnf")
        if not recovered or not first_dnf:
            return None
        value = (recovered - first_dnf).days
        return value if value >= 0 else None

    bucket_definitions = (
        ("same_day", "同日有Found（顺序未知）", lambda value: value == 0),
        ("days_1_7", "1–7天恢复", lambda value: value is not None and 1 <= value <= 7),
        ("days_8_30", "8–30天恢复", lambda value: value is not None and 8 <= value <= 30),
        ("days_31_90", "31–90天恢复", lambda value: value is not None and 31 <= value <= 90),
        ("after_90", "90天后恢复", lambda value: value is not None and value > 90),
        ("no_observed_recovery", "截至数据日未观察到恢复", lambda value: value is None),
    )
    recovery_buckets = []
    for key, label, predicate in bucket_definitions:
        selected = [row for row in newcomer_failure if predicate(delay(row))]
        bucket: dict[str, Any] = {
            "key": key,
            "label": label,
            "users": len(selected),
            "share": rate(len(selected), len(newcomer_failure)),
        }
        bucket.update(activity_metrics(selected, as_of, include_counts=False))
        recovery_buckets.append(bucket)

    eligible_30 = [
        row for row in newcomer_failure
        if row["first_valid_dnf"] <= as_of - timedelta(days=30)
    ]
    eligible_90 = [
        row for row in newcomer_failure
        if row["first_valid_dnf"] <= as_of - timedelta(days=90)
    ]
    recovered_30 = sum(delay(row) is not None and delay(row) <= 30 for row in eligible_30)
    recovered_90 = sum(delay(row) is not None and delay(row) <= 90 for row in eligible_90)
    recovered_rows = [row for row in newcomer_failure if delay(row) is not None]
    comparable_cache_rows = [
        row for row in recovered_rows
        if row.get("first_valid_dnf_cache")
        and row.get("first_find_on_or_after_dnf_cache")
    ]
    same_cache = sum(
        row["first_valid_dnf_cache"] == row["first_find_on_or_after_dnf_cache"]
        for row in comparable_cache_rows
    )
    return {
        "dnfUsers": len(dnf_rows),
        "newcomerFailureUsers": len(newcomer_failure),
        "newcomerFailureShareOfDnf": rate(len(newcomer_failure), len(dnf_rows)),
        "foundBeforeDnfUsers": len(found_before_dnf),
        "eligibleRecovery30": len(eligible_30),
        "recoveredWithin30": recovered_30,
        "recoveredWithin30Rate": rate(recovered_30, len(eligible_30)),
        "eligibleRecovery90": len(eligible_90),
        "recoveredWithin90": recovered_90,
        "recoveredWithin90Rate": rate(recovered_90, len(eligible_90)),
        "cacheComparableRecoveries": len(comparable_cache_rows),
        "sameCacheRecoveries": same_cache,
        "differentCacheRecoveries": len(comparable_cache_rows) - same_cache,
        "sameCacheRecoveryShare": rate(same_cache, len(comparable_cache_rows)),
        "recoveryBuckets": recovery_buckets,
    }


def analyze_video_influx(rows: Iterable[dict[str, Any]], as_of: date) -> dict[str, Any]:
    """Compare known Bilibili exposure periods with observed registration cohorts."""
    valid_rows = [dict(row) for row in rows if not row.get("pre_registration_find")]

    def first_find_spread(selected: list[dict[str, Any]]) -> dict[str, Any]:
        cache_counts: dict[str, int] = defaultdict(int)
        city_counts: dict[str, int] = defaultdict(int)
        for row in selected:
            cache_code = row.get("first_valid_find_cache")
            city = row.get("first_valid_find_city")
            if cache_code:
                cache_counts[str(cache_code)] += 1
            if city:
                city_counts[str(city)] += 1
        cache_users = sum(cache_counts.values())
        city_users = sum(city_counts.values())
        max_cache = max(cache_counts.values(), default=0)
        max_city = max(city_counts.values(), default=0)
        return {
            "uniqueCaches": len(cache_counts),
            "uniqueCities": len(city_counts),
            "maxSameCacheUsers": max_cache,
            "maxSameCacheShare": rate(max_cache, cache_users),
            "maxSameCityUsers": max_city,
            "maxSameCityShare": rate(max_city, city_users),
        }
    specs = (
        ("2022_same30", "2022 历史同期30天", date(2022, 6, 14), date(2022, 7, 13)),
        ("2023_pre30", "2023 发布前30天", date(2023, 5, 15), date(2023, 6, 13)),
        ("2023_wave", "2023 发布后0–6天", date(2023, 6, 14), date(2023, 6, 20)),
        ("2023_tail", "2023 发布后7–29天", date(2023, 6, 21), date(2023, 7, 13)),
        ("2024_same30", "2024 历史同期30天", date(2024, 6, 14), date(2024, 7, 13)),
        ("2023_aug", "2023年8月", date(2023, 8, 1), date(2023, 8, 31)),
        ("2024_aug", "2024年8月", date(2024, 8, 1), date(2024, 8, 31)),
        ("2025_july", "2025年7月", date(2025, 7, 1), date(2025, 7, 31)),
        ("2025_aug", "2025年8月", date(2025, 8, 1), date(2025, 8, 31)),
        ("2025_pre8", "2025 主视频前8天 7月29日–8月5日", date(2025, 7, 29), date(2025, 8, 5)),
        ("2025_wave1", "2025 两条高播放视频合并窗口 8月6–13日", date(2025, 8, 6), date(2025, 8, 13)),
        ("2025_main_before_followup", "主视频发布至第二条发布前 8月6–8日", date(2025, 8, 6), date(2025, 8, 8)),
        ("2025_followup_overlap", "第二条高播放视频发布后 8月9–13日", date(2025, 8, 9), date(2025, 8, 13)),
        ("2025_middle", "高播放视频长尾 8月14–25日", date(2025, 8, 14), date(2025, 8, 25)),
        ("2025_wave2", "8月26日低播放相关视频后0–6天", date(2025, 8, 26), date(2025, 9, 1)),
        ("2025_sep2_followup", "9月2日后续视频后0–6天", date(2025, 9, 2), date(2025, 9, 8)),
        ("2025_sep26_followup", "9月26日后续视频后0–6天", date(2025, 9, 26), date(2025, 10, 2)),
        ("2025_oct25_followup", "10月25日后续视频后0–6天", date(2025, 10, 25), date(2025, 10, 31)),
        ("2025_nov27_followup", "11月27日后续视频后0–6天", date(2025, 11, 27), date(2025, 12, 3)),
        ("2025_september", "2025年9月", date(2025, 9, 1), date(2025, 9, 30)),
    )
    periods: dict[str, Any] = {}
    for key, label, start, end in specs:
        selected = [row for row in valid_rows if start <= row["registration_date"] <= end]
        china = [row for row in selected if row.get("reg_place") == "China"]
        periods[key] = {
            "label": label,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "allUsers": len(selected),
            "chinaUsers": len(china),
            "chinaShare": rate(len(china), len(selected)),
            "chinaBehavior": _video_behavior_summary(china, as_of),
            "chinaFirstFindSpread": first_find_spread(china),
            "chinaConversionFunnel": _video_conversion_funnel(china, as_of),
            "chinaFirstDnfRecovery": _first_dnf_recovery_summary(china, as_of),
        }

    adjacent_2025 = [
        row for row in valid_rows
        if date(2025, 5, 1) <= row["registration_date"] <= date(2025, 11, 30)
        and row["registration_date"].month != 8
    ]
    adjacent_2025_china = [row for row in adjacent_2025 if row.get("reg_place") == "China"]
    periods["2025_adjacent"] = {
        "label": "2025年5–7月及9–11月",
        "start": "2025-05-01",
        "end": "2025-11-30（不含8月）",
        "allUsers": len(adjacent_2025),
        "chinaUsers": len(adjacent_2025_china),
        "chinaShare": rate(len(adjacent_2025_china), len(adjacent_2025)),
        "chinaBehavior": _video_behavior_summary(adjacent_2025_china, as_of),
        "chinaFirstFindSpread": first_find_spread(adjacent_2025_china),
        "chinaConversionFunnel": _video_conversion_funnel(adjacent_2025_china, as_of),
        "chinaFirstDnfRecovery": _first_dnf_recovery_summary(adjacent_2025_china, as_of),
    }

    def daily_peaks(start: date, end: date, limit: int) -> list[dict[str, Any]]:
        counts: dict[date, list[int]] = defaultdict(lambda: [0, 0])
        for row in valid_rows:
            registration = row.get("registration_date")
            if registration and start <= registration <= end:
                counts[registration][0] += 1
                counts[registration][1] += int(row.get("reg_place") == "China")
        ordered = sorted(counts.items(), key=lambda item: (-item[1][0], item[0]))[:limit]
        return [
            {"date": day.isoformat(), "allUsers": values[0], "chinaUsers": values[1],
             "chinaShare": rate(values[1], values[0])}
            for day, values in ordered
        ]

    pre = periods["2023_pre30"]
    post_2023_all = periods["2023_wave"]["allUsers"] + periods["2023_tail"]["allUsers"]
    post_2023_china = periods["2023_wave"]["chinaUsers"] + periods["2023_tail"]["chinaUsers"]
    august_2025 = periods["2025_aug"]
    adjacent_all = (periods["2025_july"]["allUsers"] + periods["2025_september"]["allUsers"]) / 2
    adjacent_china = (periods["2025_july"]["chinaUsers"] + periods["2025_september"]["chinaUsers"]) / 2
    historical_aug_all = (periods["2023_aug"]["allUsers"] + periods["2024_aug"]["allUsers"]) / 2
    historical_aug_china = (periods["2023_aug"]["chinaUsers"] + periods["2024_aug"]["chinaUsers"]) / 2
    videos = [dict(item) for item in VIDEO_PUBLICATIONS]
    video_responses = []
    prior_publish_date: date | None = None
    for video in videos:
        publish_date = date.fromisoformat(video["publishedAt"][:10])
        pre_start = publish_date - timedelta(days=7)
        pre_end = publish_date - timedelta(days=1)
        post_end = publish_date + timedelta(days=6)
        pre_rows = [row for row in valid_rows if pre_start <= row["registration_date"] <= pre_end]
        post_rows = [row for row in valid_rows if publish_date <= row["registration_date"] <= post_end]
        same_day_rows = [row for row in valid_rows if row["registration_date"] == publish_date]
        pre_china = sum(row.get("reg_place") == "China" for row in pre_rows)
        post_china = sum(row.get("reg_place") == "China" for row in post_rows)
        same_day_china = sum(row.get("reg_place") == "China" for row in same_day_rows)
        video_responses.append({
            "bvid": video["bvid"],
            "publishedDate": publish_date.isoformat(),
            "pre7Start": pre_start.isoformat(),
            "pre7End": pre_end.isoformat(),
            "post7End": post_end.isoformat(),
            "pre7AllUsers": len(pre_rows),
            "post7AllUsers": len(post_rows),
            "postVsPreRatio": round(len(post_rows) / len(pre_rows), 1) if pre_rows else None,
            "pre7ChinaUsers": pre_china,
            "post7ChinaUsers": post_china,
            "post7ChinaShare": rate(post_china, len(post_rows)),
            "sameDayAllUsers": len(same_day_rows),
            "sameDayChinaUsers": same_day_china,
            "overlapsPriorVideo": bool(
                prior_publish_date and (publish_date - prior_publish_date).days <= 6
            ),
        })
        prior_publish_date = publish_date

    return {
        "events": {
            "2023": {"knownPublishDate": "2023-06-14", "reportedViews": "95万"},
            "2025": {
                "knownPublishDates": [item["publishedAt"] for item in videos if item["publishedAt"].startswith("2025-")],
                "reportedViews": "426.1万、146.2万及后续低播放相关视频",
                "exactPublishDatesKnown": True,
            },
        },
        "videos": videos,
        "videoResponses": video_responses,
        "periods": periods,
        "dailyPeaks": {
            "2023": daily_peaks(date(2023, 6, 1), date(2023, 7, 13), 10),
            "2025": daily_peaks(date(2025, 8, 1), date(2025, 8, 31), 12),
        },
        "excess": {
            "2023VsPrior30All": post_2023_all - pre["allUsers"],
            "2023VsPrior30China": post_2023_china - pre["chinaUsers"],
            "2025VsAdjacentMonthsAll": round(august_2025["allUsers"] - adjacent_all),
            "2025VsAdjacentMonthsChina": round(august_2025["chinaUsers"] - adjacent_china),
            "2025VsHistoricalAugustAll": round(august_2025["allUsers"] - historical_aug_all),
            "2025VsHistoricalAugustChina": round(august_2025["chinaUsers"] - historical_aug_china),
        },
    }
