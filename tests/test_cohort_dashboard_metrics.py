"""Regression checks for the standalone Greater China cohort dashboard."""

import re
import unittest
from datetime import date

import cohort_dashboard


class CohortDashboardMetricsTests(unittest.TestCase):
    def test_query_exposes_first_engagement_city_and_preserves_same_day_multi_city(self):
        query = cohort_dashboard.build_cohort_query()

        self.assertIn("first_engagement_date", query)
        self.assertIn("first_engagement_city", query)
        # Same-day events must be resolved from the complete date tie, not a
        # cache/log ordering chosen by ARRAY_AGG or DISTINCT ON.
        self.assertRegex(query, r"同日多城市|same.?day.*multi.?city|COUNT\s*\(DISTINCT[^\n]*city")

    def test_city_cohorts_use_exclusive_groups_and_mature_denominators(self):
        rows = [
            {
                "registration_date": date(2025, 1, 1), "reg_place": "China",
                "pre_registration_find": False, "first_engagement_date": date(2025, 1, 2),
                "first_engagement_city": "Beijing", "finds_d30": 1,
                "active_d30": True, "active_m3": True,
            },
            {
                "registration_date": date(2025, 1, 1), "reg_place": "China",
                "pre_registration_find": False, "first_engagement_date": date(2025, 1, 2),
                "first_engagement_city": "Shanghai", "finds_d30": 0,
                "active_d30": False, "active_m3": True,
            },
            {
                "registration_date": date(2025, 1, 1), "reg_place": "China",
                "pre_registration_find": False, "first_engagement_date": date(2025, 1, 2),
                "first_engagement_city": "同日多城市", "active_d30": True, "active_m3": False,
            },
            {
                "registration_date": date(2025, 1, 1), "reg_place": "China",
                "pre_registration_find": False, "first_engagement_date": date(2025, 1, 2),
                "first_engagement_city": None, "active_d30": False, "active_m3": False,
            },
            {
                "registration_date": date(2025, 1, 1), "reg_place": "China",
                "pre_registration_find": False, "first_engagement_date": None,
                "first_engagement_city": None, "active_d30": False, "active_m3": False,
            },
            {
                "registration_date": date(2025, 1, 1), "reg_place": "Hong Kong",
                "pre_registration_find": False, "first_engagement_date": date(2025, 1, 2),
                "first_engagement_city": "Hong Kong", "active_d30": True, "active_m3": True,
            },
            {
                "registration_date": date(2025, 1, 1), "reg_place": "China",
                "pre_registration_find": True, "first_engagement_date": date(2025, 1, 2),
                "first_engagement_city": "Beijing", "active_d30": True, "active_m3": True,
            },
        ]

        analysis = cohort_dashboard.analyze_city_cohorts(rows, date(2026, 9, 10))
        self.assertEqual(analysis["totalValidUsers"], 5)
        self.assertEqual(sum(group["groupUsers"] for group in analysis["groups"]), 5)
        groups = {group["group"]: group for group in analysis["groups"]}
        self.assertEqual(groups["Beijing"]["groupUsers"], 1)
        self.assertEqual(groups["Shanghai"]["groupUsers"], 1)
        self.assertEqual(groups["同日多城市"]["groupUsers"], 1)
        self.assertEqual(groups["未知城市"]["groupUsers"], 1)
        self.assertEqual(groups["注册后无有效活动"]["groupUsers"], 1)
        self.assertEqual(groups["Beijing"]["eligibleD30"], 1)
        self.assertEqual(groups["Beijing"]["firstFindD30Rate"], 100.0)
        self.assertEqual(groups["Beijing"]["eligibleM3"], 1)
        self.assertEqual(groups["Beijing"]["activeM3Rate"], 100.0)

    def test_html_contains_first_engagement_city_section_and_disclaimer(self):
        city_analysis = {"totalValidUsers": 0, "groups": []}
        if hasattr(cohort_dashboard, "_city_cohort_html"):
            rendered = cohort_dashboard._city_cohort_html(city_analysis)
        else:
            rendered = cohort_dashboard.build_html(
                [], {}, date(2026, 9, 10), [], city_analysis=city_analysis
            )
        self.assertIn("首次有效活动城市比较", rendered)
        self.assertIn("不代表居住城市", rendered)
        self.assertIn("未知城市", rendered)
        self.assertIn("首日仅 DNF 无 Found：首次活动日有 DNF、但没有 Found it", rendered)
        self.assertIn("E30 有 Found：首次活动日起第 0–29 天至少有 1 条 Found it", rendered)

    def test_query_uses_guid_and_all_four_greater_china_countries(self):
        query = cohort_dashboard.build_cohort_query()

        self.assertIn("l.user_guid", query)
        self.assertIn("u.guid", query)
        for country in cohort_dashboard.GREATER_CHINA_COUNTRIES:
            self.assertIn(country, query)
        self.assertIn("'Didn''t find it'", query)
        self.assertNotIn('"Didn\'t find it"', query)
        for field in ("active_m1", "active_m2", "active_m3", "active_m6", "active_m12"):
            self.assertIn(field, query)
        for field in ("dnf_d30", "attended_d30"):
            self.assertIn(field, query)
        for field in ("find_days_d30", "engagement_days_d30"):
            self.assertIn(field, query)
        for field in (
            "first_engagement_cache_placed_date",
            "first_engagement_cache_prior_found",
            "first_engagement_cache_prior_dnf_90",
        ):
            self.assertIn(field, query)
        for field in (
            "first_valid_find_cache", "first_valid_find_city", "first_valid_dnf",
            "first_valid_dnf_cache", "first_find_on_or_after_dnf",
            "first_find_on_or_after_dnf_cache",
        ):
            self.assertIn(field, query)

    def test_summary_observes_windows_and_excludes_invalid_registration_order(self):
        rows = [
            {
                "cohort_month": date(2026, 1, 1),
                "registration_date": date(2026, 1, 1),
                "pre_registration_find": False,
                "first_valid_find": date(2026, 1, 2),
                "finds_d7": 2,
                "finds_d30": 11,
                "finds_d90": 12,
                "active_d30": True,
                "active_d90": True,
                "has_engagement": True,
                "last_engagement": date(2026, 1, 20),
            },
            {
                "cohort_month": date(2026, 1, 1),
                "registration_date": date(2026, 1, 2),
                "pre_registration_find": False,
                "first_valid_find": None,
                "finds_d7": 0,
                "finds_d30": 0,
                "finds_d90": 0,
                "active_d30": False,
                "active_d90": False,
                "has_engagement": True,
                "last_engagement": date(2026, 2, 1),
            },
            {
                "cohort_month": date(2026, 1, 1),
                "registration_date": date(2026, 1, 3),
                "pre_registration_find": True,
                "first_valid_find": None,
                "finds_d7": 0,
                "finds_d30": 0,
                "finds_d90": 0,
                "active_d30": False,
                "active_d90": False,
                "has_engagement": True,
                "last_engagement": date(2026, 1, 3),
            },
        ]

        summary = cohort_dashboard.summarize_cohorts(rows, date(2026, 6, 1))
        january = summary[0]

        self.assertEqual(january["validUsers"], 2)
        self.assertEqual(january["excludedPreRegistrationFind"], 1)
        self.assertEqual(january["eligibleD7"], 2)
        self.assertEqual(january["firstFindD7"], 1)
        self.assertEqual(january["finds10D30"], 1)
        self.assertEqual(january["activeD30"], 1)
        self.assertEqual(january["churn30"], 2)
        self.assertEqual(january["firstFindD7Rate"], 50.0)

    def test_summary_groups_registration_months_into_a_calendar_quarter(self):
        rows = [
            {
                "cohort_month": date(2026, 1, 1),
                "registration_date": date(2026, 1, 1),
                "pre_registration_find": False,
                "first_valid_find": date(2026, 1, 2),
                "finds_d7": 1, "finds_d30": 1, "finds_d90": 1,
                "active_d30": False, "active_d90": False,
                "has_engagement": True, "last_engagement": date(2026, 1, 2),
            },
            {
                "cohort_month": date(2026, 3, 1),
                "registration_date": date(2026, 3, 1),
                "pre_registration_find": False,
                "first_valid_find": None,
                "finds_d7": 0, "finds_d30": 0, "finds_d90": 0,
                "active_d30": False, "active_d90": False,
                "has_engagement": False, "last_engagement": None,
            },
        ]

        summary = cohort_dashboard.summarize_cohorts(rows, date(2026, 9, 10))

        self.assertEqual(len(summary), 1)
        self.assertEqual(summary[0]["cohortQuarter"], "2026 Q1")
        self.assertEqual(summary[0]["validUsers"], 2)

    def test_count_chart_uses_user_count_axis_and_count_tooltip(self):
        chart = cohort_dashboard._chart(
            "示例人数图",
            "示例说明。",
            [("firstFindD7", "D7 首次找寻人数", "#2563eb")],
            [{"cohortQuarter": "2026 Q1", "firstFindD7": 1234}],
            value_mode="count",
        )

        self.assertIn("1,234 人", chart)
        self.assertIn("D7 首次找寻人数: 1,234 人", chart)

    def test_unmatured_windows_are_hidden_in_count_charts(self):
        rows = [{
            "cohort_month": date(2026, 9, 1),
            "registration_date": date(2026, 9, 8),
            "pre_registration_find": False,
            "first_valid_find": date(2026, 9, 8),
            "finds_d7": 1, "finds_d30": 1, "finds_d90": 1,
            "active_d30": False, "active_d90": False,
            "has_engagement": True, "last_engagement": date(2026, 9, 8),
        }]

        summary = cohort_dashboard.summarize_cohorts(rows, date(2026, 9, 10))[0]

        self.assertIsNone(summary["firstFindD7Display"])
        self.assertIsNone(summary["firstFindD90Display"])

    def test_auto_scaled_percent_chart_uses_a_tighter_ceiling(self):
        chart = cohort_dashboard._chart(
            "示例比例图",
            "示例说明。",
            [("finds10D90Rate", "D90 达 10 找", "#dc2626")],
            [{"cohortQuarter": "2026 Q1", "finds10D90Rate": 16.6}],
            auto_percent_axis=True,
        )

        self.assertIn(">20.0%</text>", chart)
        self.assertNotIn(">100%</text>", chart)

    def test_summary_includes_current_30_day_activity(self):
        rows = [{
            "cohort_month": date(2026, 1, 1),
            "registration_date": date(2026, 1, 1),
            "pre_registration_find": False,
            "first_valid_find": date(2026, 1, 2),
            "finds_d7": 1, "finds_d30": 1, "finds_d90": 1,
            "active_d30": True, "active_d90": True, "active_last30": True,
            "has_engagement": True, "last_engagement": date(2026, 9, 9),
        }]

        summary = cohort_dashboard.summarize_cohorts(rows, date(2026, 9, 10))[0]

        self.assertEqual(summary["activeLast30"], 1)
        self.assertEqual(summary["activeLast30Rate"], 100.0)

    def test_overlaid_bar_chart_uses_count_axis_and_stage_tooltips(self):
        chart = cohort_dashboard._overlaid_bar_chart(
            "示例人数图", "示例说明。",
            [
                ("validUsers", "注册人数", "#475569"),
                ("activeD30Display", "D30 留存人数", "#0f766e"),
            ],
            [
                {"cohortQuarter": "2026 Q1", "validUsers": 100, "activeD30Display": 50},
                {"cohortQuarter": "2026 Q2", "validUsers": 80, "activeD30Display": 40},
            ],
        )

        self.assertIn("注册人数: 100 人", chart)
        self.assertIn("D30 留存人数: 50 人", chart)
        self.assertIn(">120 人</text>", chart)

    def test_lifecycle_matrix_covers_mature_users_and_excludes_immature_users(self):
        as_of = date(2026, 9, 10)
        rows = []
        for finds_d90, active_d90 in ((0, False), (0, True), (5, False), (5, True), (12, False), (12, True)):
            rows.append({
                "cohort_month": date(2025, 1, 1), "registration_date": date(2025, 1, 1),
                "pre_registration_find": False,
                "first_valid_find": date(2025, 1, 2) if finds_d90 else None,
                "finds_d7": 0, "finds_d30": finds_d90, "finds_d90": finds_d90,
                "active_d30": active_d90, "active_d90": active_d90,
                "active_last30": active_d90,
                "has_engagement": bool(finds_d90 or active_d90),
                "last_engagement": date(2025, 4, 5) if finds_d90 or active_d90 else None,
            })
        rows.append({
            "cohort_month": date(2026, 9, 1), "registration_date": date(2026, 6, 1),
            "pre_registration_find": False, "first_valid_find": None,
            "finds_d7": 0, "finds_d30": 0, "finds_d90": 12,
            "active_d30": True, "active_d90": True, "active_last30": True,
            "has_engagement": False, "last_engagement": None,
        })

        summary = cohort_dashboard.summarize_cohorts(rows, as_of)[0]

        lifecycle_fields = (
            "lifecycleNoFindNoD90",
            "lifecycleNoFindD90",
            "lifecycleFinds1To9NoD90",
            "lifecycleFinds1To9D90",
            "lifecycleFinds10PlusNoD90",
            "lifecycleFinds10PlusD90",
        )
        self.assertEqual(summary["lifecycleEligible"], 6)
        self.assertEqual(sum(summary[field] for field in lifecycle_fields), 6)
        for field in lifecycle_fields:
            self.assertEqual(summary[field], 1)
            self.assertEqual(summary[f"{field}Rate"], 16.7)

    def test_filter_rows_by_reg_place_requires_exact_china_match(self):
        rows = [{"reg_place": value} for value in ("China", None, "Hong Kong", "china")]

        filtered = cohort_dashboard.filter_rows_by_reg_place(rows, "China")

        self.assertEqual(filtered, [{"reg_place": "China"}])

    def test_rendering_includes_overall_and_china_analysis_sections(self):
        rows = [{
            "cohort_month": date(2025, 1, 1), "registration_date": date(2025, 1, 1),
            "pre_registration_find": False, "first_valid_find": date(2025, 1, 2),
            "finds_d7": 1, "finds_d30": 1, "finds_d90": 1,
            "active_d30": True, "active_d90": True, "active_last30": False,
            "has_engagement": True, "last_engagement": date(2025, 4, 5),
        }]
        cohorts = cohort_dashboard.summarize_cohorts(rows, date(2026, 9, 10))
        quality = {"registration_known": 1, "scope_log_users": 1}

        html = cohort_dashboard.build_html(cohorts, quality, date(2026, 9, 10), cohorts)

        self.assertEqual(html.count("首次找寻转化"), 2)
        self.assertGreaterEqual(html.count("生命周期"), 2)
        self.assertIn("reg_place = China", html)

    def test_china_section_renders_china_cohort_values_and_real_stacked_bars(self):
        as_of = date(2026, 9, 10)
        base = {
            "cohort_month": date(2025, 1, 1), "registration_date": date(2025, 1, 1),
            "pre_registration_find": False, "finds_d30": 0, "finds_d90": 0,
            "active_d30": False, "active_d90": False, "active_last30": False,
            "has_engagement": False, "last_engagement": None,
        }
        overall_rows = [dict(base, first_valid_find=date(2025, 1, 2), finds_d7=1)]
        china_rows = [dict(base, first_valid_find=None, finds_d7=0)]
        overall = cohort_dashboard.summarize_cohorts(overall_rows, as_of)
        china = cohort_dashboard.summarize_cohorts(china_rows, as_of)

        rendered = cohort_dashboard.build_html(
            overall,
            {"registration_known": 1, "scope_log_users": 1},
            as_of,
            china,
        )
        china_section = rendered.split("<h2>reg_place = China</h2>", 1)[1]

        self.assertIn("D7 首次找寻: 0.0% (2025 Q1)", china_section)
        self.assertGreaterEqual(rendered.count('class="lifecycle-stack"'), 4)
        self.assertIn("0 找，D90 不活跃: 1 人", rendered)

    def test_focus_quarter_analysis_counts_valid_users_and_splits_reg_place(self):
        as_of = date(2025, 12, 31)
        rows = [
            {"registration_date": date(2025, 7, 2), "reg_place": "China",
             "pre_registration_find": False, "first_valid_find": date(2025, 7, 3),
             "finds_d7": 2, "finds_d30": 2, "finds_d90": 12,
             "active_d30": True, "active_d90": True, "active_last30": True,
             "has_engagement": True, "last_engagement": date(2025, 10, 1)},
            {"registration_date": date(2025, 8, 5), "reg_place": "China",
             "pre_registration_find": False, "first_valid_find": None,
             "finds_d7": 0, "finds_d30": 0, "finds_d90": 0,
             "active_d30": False, "active_d90": False, "active_last30": False,
             "has_engagement": False, "last_engagement": None},
            {"registration_date": date(2025, 9, 9), "reg_place": "United States",
             "pre_registration_find": False, "first_valid_find": date(2025, 9, 10),
             "finds_d7": 1, "finds_d30": 1, "finds_d90": 1,
             "active_d30": False, "active_d90": False, "active_last30": False,
             "has_engagement": True, "last_engagement": date(2025, 9, 10)},
            {"registration_date": date(2025, 9, 20), "reg_place": None,
             "pre_registration_find": False, "first_valid_find": None,
             "finds_d7": 0, "finds_d30": 0, "finds_d90": 0,
             "active_d30": False, "active_d90": False, "active_last30": False,
             "has_engagement": False, "last_engagement": None},
            {"registration_date": date(2025, 7, 1), "reg_place": "China",
             "pre_registration_find": True, "first_valid_find": None,
             "finds_d7": 0, "finds_d30": 0, "finds_d90": 0,
             "active_d30": False, "active_d90": False, "active_last30": False,
             "has_engagement": False, "last_engagement": None},
        ]

        analysis = cohort_dashboard.analyze_focus_quarter(rows, date(2025, 7, 1), as_of)

        self.assertEqual(analysis["totalValidUsers"], 4)
        self.assertEqual(analysis["registrationMonthCounts"], {"2025-07": 1, "2025-08": 1, "2025-09": 2})
        self.assertEqual(analysis["registrationDayCounts"]["2025-09-09"], 1)
        self.assertEqual(analysis["registrationDayCounts"]["2025-09-20"], 1)
        self.assertEqual(analysis["regPlaceCounts"]["China"], 2)
        self.assertEqual(sum(analysis["regPlaceCounts"].values()), 4)
        self.assertEqual(sum(analysis["registrationMonthCounts"].values()), 4)
        self.assertEqual(sum(analysis["registrationDayCounts"].values()), 4)
        self.assertEqual(analysis["cohorts"]["china"]["firstFindD7"], 1)
        self.assertEqual(analysis["cohorts"]["china"]["finds10D90"], 1)
        self.assertEqual(analysis["cohorts"]["nonChina"]["firstFindD7"], 1)
        self.assertEqual(analysis["cohorts"]["nonChina"]["finds10D90"], 0)

    def test_build_html_renders_dynamic_focus_data_insights(self):
        focus = {
            "totalValidUsers": 37,
            "registrationMonthCounts": {"2025-07": 12, "2025-08": 15, "2025-09": 10},
            "regPlaceCounts": {"China": 20, "United States": 17},
            "cohorts": {
                "overall": {"firstFindD7Rate": 42.5, "finds10D90Rate": 18.0},
                "china": {"firstFindD7Rate": 55.0, "finds10D90Rate": 25.0},
                "nonChina": {"firstFindD7Rate": 27.3, "finds10D90Rate": 9.0},
            },
        }
        rendered = cohort_dashboard.build_html([], {}, date(2026, 9, 10), [], focus)

        self.assertIn("数据洞察", rendered)
        self.assertIn("2025 Q3 专项诊断", rendered)
        self.assertIn("37", rendered)
        self.assertIn("42.5%", rendered)
        self.assertIn("55.0%", rendered)
        self.assertIn("27.3%", rendered)

    def test_focus_quarter_analysis_compares_adjacent_quarters(self):
        as_of = date(2026, 9, 10)
        base = {
            "pre_registration_find": False,
            "finds_d7": 0, "finds_d30": 0, "finds_d90": 0,
            "active_d30": False, "active_d90": False, "active_last30": False,
            "has_engagement": False, "last_engagement": None,
        }
        rows = [
            dict(base, registration_date=date(2025, 4, 1), reg_place="China",
                 first_valid_find=date(2025, 4, 2), finds_d7=1, finds_d30=1, finds_d90=1),
            dict(base, registration_date=date(2025, 7, 1), reg_place="China",
                 first_valid_find=date(2025, 7, 2), finds_d7=1, finds_d30=1, finds_d90=1),
            dict(base, registration_date=date(2025, 8, 1), reg_place="no find record + DNF in China",
                 first_valid_find=None),
            dict(base, registration_date=date(2025, 10, 1), reg_place="Taiwan",
                 first_valid_find=None),
        ]

        analysis = cohort_dashboard.analyze_focus_quarter(rows, date(2025, 7, 1), as_of)
        comparison = analysis["comparisonQuarters"]

        self.assertEqual([item["quarter"] for item in comparison], ["2025 Q2", "2025 Q3", "2025 Q4"])
        self.assertEqual([item["totalValidUsers"] for item in comparison], [1, 2, 1])
        self.assertEqual(comparison[1]["noFindUsers"], 1)
        self.assertEqual(comparison[1]["chinaUsers"], 1)
        self.assertEqual(comparison[1]["peakMonthShare"], 50.0)

    def test_html_renders_adjacent_quarter_comparison(self):
        focus = {
            "quarter": "2025 Q3",
            "totalValidUsers": 20,
            "registrationMonthCounts": {"2025-08": 20},
            "registrationDayCounts": {"2025-08-06": 20},
            "regPlaceCounts": {"China": 10},
            "cohorts": {},
            "comparisonQuarters": [
                {"quarter": "2025 Q2", "totalValidUsers": 10, "chinaUsers": 2,
                 "chinaShare": 20.0, "noFindUsers": 1, "noFindShare": 10.0,
                 "peakMonthShare": 40.0, "peakDayShare": 5.0, "metrics": {}},
                {"quarter": "2025 Q3", "totalValidUsers": 20, "chinaUsers": 10,
                 "chinaShare": 50.0, "noFindUsers": 8, "noFindShare": 40.0,
                 "peakMonthShare": 100.0, "peakDayShare": 100.0, "metrics": {}},
                {"quarter": "2025 Q4", "totalValidUsers": 12, "chinaUsers": 3,
                 "chinaShare": 25.0, "noFindUsers": 2, "noFindShare": 16.7,
                 "peakMonthShare": 50.0, "peakDayShare": 8.3, "metrics": {}},
            ],
        }

        rendered = cohort_dashboard.build_html([], {}, date(2026, 9, 10), [], focus)

        self.assertIn("相邻季度对照", rendered)
        self.assertIn("无首找", rendered)
        self.assertIn("100.0%", rendered)
        self.assertIn("结构信号", rendered)
        self.assertIn("百分点", rendered)

    def test_summary_builds_fixed_window_retention_curve(self):
        row = {
            "cohort_month": date(2025, 1, 1), "registration_date": date(2025, 1, 1),
            "pre_registration_find": False, "first_valid_find": date(2025, 1, 2),
            "finds_d7": 1, "finds_d30": 1, "finds_d90": 1,
            "active_d30": True, "active_d90": True, "active_last30": False,
            "active_m1": True, "active_m2": False, "active_m3": True,
            "active_m6": True, "active_m12": False,
            "has_engagement": True, "last_engagement": date(2025, 7, 2),
        }

        summary = cohort_dashboard.summarize_cohorts([row], date(2026, 9, 10))[0]

        self.assertEqual(summary["activeM1Rate"], 100.0)
        self.assertEqual(summary["activeM2Rate"], 0.0)
        self.assertEqual(summary["activeM3Rate"], 100.0)
        self.assertEqual(summary["activeM6Rate"], 100.0)
        self.assertEqual(summary["activeM12Rate"], 0.0)
        self.assertEqual(summary["eligibleActiveM12"], 1)

    def test_retention_curve_is_added_for_overall_and_china(self):
        row = {
            "cohort_month": date(2025, 1, 1), "registration_date": date(2025, 1, 1),
            "pre_registration_find": False, "first_valid_find": date(2025, 1, 2),
            "finds_d7": 1, "finds_d30": 1, "finds_d90": 1,
            "active_d30": True, "active_d90": True, "active_last30": False,
            "active_m1": True, "active_m2": True, "active_m3": True,
            "active_m6": False, "active_m12": False,
            "has_engagement": True, "last_engagement": date(2025, 4, 2),
        }
        cohorts = cohort_dashboard.summarize_cohorts([row], date(2026, 9, 10))

        rendered = cohort_dashboard.build_html(
            cohorts, {"registration_known": 1, "scope_log_users": 1},
            date(2026, 9, 10), cohorts,
        )

        self.assertEqual(rendered.count("固定窗口留存曲线"), 2)
        self.assertIn("M12（第 360–389 天）", rendered)
        self.assertIn("固定窗口留存洞察", rendered)
        self.assertIn("独立窗口", rendered)

    def test_growth_analysis_links_early_behavior_to_later_activity(self):
        as_of = date(2026, 9, 10)
        base = {
            "cohort_month": date(2025, 1, 1), "registration_date": date(2025, 1, 1),
            "pre_registration_find": False, "first_valid_find": None,
            "finds_d7": 0, "finds_d30": 0, "finds_d90": 0,
            "active_d30": False, "active_d90": False, "active_last30": False,
            "active_m1": False, "active_m2": False, "active_m3": False,
            "active_m6": False, "active_m12": False,
            "has_engagement": False, "last_engagement": None,
        }
        rows = [
            dict(base, reg_place="China", first_valid_find=date(2025, 1, 2),
                 finds_d7=1, finds_d30=12, finds_d90=15,
                 active_d90=True, active_m3=True, active_m6=True, active_m12=True),
            dict(base, reg_place="Taiwan", first_valid_find=date(2025, 1, 20),
                 finds_d30=3, finds_d90=3, active_d90=False),
            dict(base, reg_place="no find record", first_valid_find=None),
        ]

        analysis = cohort_dashboard.analyze_growth_and_onboarding(rows, as_of)
        overall = analysis["behaviorOutcomes"]["overall"]
        d7 = {item["key"]: item for item in overall["d7Groups"]}
        depth = {item["key"]: item for item in overall["d30DepthGroups"]}

        self.assertEqual(d7["d7_find"]["activeD90Rate"], 100.0)
        self.assertEqual(d7["no_d7_find"]["activeD90Rate"], 0.0)
        self.assertEqual(depth["finds_10_plus"]["activeM12Rate"], 100.0)
        self.assertEqual(depth["no_find"]["activeM12Rate"], 0.0)
        self.assertEqual(analysis["annual"]["2025"]["validUsers"], 3)

    def test_html_adds_growth_conclusions_and_onboarding_guidance(self):
        growth = {
            "annual": {
                "2024": {"validUsers": 100, "firstFindD7Rate": 40.0, "activeM1Rate": 10.0},
                "2025": {"validUsers": 150, "firstFindD7Rate": 50.0, "activeM1Rate": 15.0},
            },
            "behaviorOutcomes": {
                "overall": {
                    "d7Groups": [
                        {"key": "d7_find", "label": "D7 内完成首找", "eligibleD90": 50,
                         "activeD90Rate": 20.0, "activeM6Rate": 12.0, "activeM12Rate": 8.0},
                        {"key": "no_d7_find", "label": "D7 内未完成首找", "eligibleD90": 50,
                         "activeD90Rate": 5.0, "activeM6Rate": 2.0, "activeM12Rate": 1.0},
                    ],
                    "d30DepthGroups": [],
                },
                "china": {"d7Groups": [], "d30DepthGroups": []},
            },
        }

        rendered = cohort_dashboard.build_html(
            [], {}, date(2026, 9, 10), [], None, growth,
        )

        self.assertIn("结论与行动建议", rendered)
        self.assertIn("增长由什么构成", rendered)
        self.assertIn("新用户引导优先级", rendered)
        self.assertIn("D7 内完成首找", rendered)

    def test_growth_guidance_does_not_overstate_flat_d7_association(self):
        growth = {
            "annual": {},
            "behaviorOutcomes": {
                "overall": {
                    "d7Groups": [
                        {"key": "d7_find", "label": "D7 内完成首找",
                         "activeD90Rate": 7.1},
                        {"key": "no_d7_find", "label": "D7 内未完成首找",
                         "activeD90Rate": 6.9},
                    ],
                    "d30DepthGroups": [
                        {"key": "no_find", "label": "D30 内 0 找",
                         "activeM12Rate": 3.4},
                        {"key": "finds_1_to_9", "label": "D30 内 1–9 找",
                         "activeM12Rate": 2.7},
                        {"key": "finds_10_plus", "label": "D30 内 10+ 找",
                         "activeM12Rate": 18.6},
                    ],
                },
                "china": {"d7Groups": [], "d30DepthGroups": []},
            },
        }

        rendered = cohort_dashboard.build_html(
            [], {}, date(2026, 9, 10), [], None, growth,
        )

        self.assertIn("不能把 D7 首找当作独立留存杠杆", rendered)
        self.assertIn("优先验证 D30 深度", rendered)

    def test_early_pathways_are_mutually_exclusive_and_measure_retention(self):
        as_of = date(2026, 9, 10)
        base = {
            "registration_date": date(2025, 1, 1),
            "pre_registration_find": False,
            "finds_d30": 0, "dnf_d30": 0, "attended_d30": 0,
            "active_m3": False, "active_m6": False, "active_m12": False,
        }
        rows = [
            dict(base),
            dict(base, dnf_d30=1, active_m3=True),
            dict(base, attended_d30=1, active_m6=True),
            dict(base, finds_d30=2, dnf_d30=1, attended_d30=1,
                 active_m3=True, active_m6=True, active_m12=True),
        ]

        analysis = cohort_dashboard.analyze_early_pathways(rows, as_of)
        groups = {item["key"]: item for item in analysis["overall"]}

        self.assertEqual(sum(item["groupUsers"] for item in groups.values()), 4)
        self.assertEqual(groups["none"]["groupUsers"], 1)
        self.assertEqual(groups["dnf_only"]["activeM3Rate"], 100.0)
        self.assertEqual(groups["attended_only"]["activeM6Rate"], 100.0)
        self.assertEqual(groups["found_dnf_attended"]["activeM12Rate"], 100.0)

    def test_dnf_comparison_is_stratified_by_find_depth(self):
        as_of = date(2026, 9, 10)
        base = {
            "registration_date": date(2025, 1, 1),
            "pre_registration_find": False,
            "finds_d30": 1, "dnf_d30": 0, "attended_d30": 0,
            "active_m3": False, "active_m6": False, "active_m12": False,
        }
        rows = [
            dict(base),
            dict(base, dnf_d30=1, active_m12=True),
            dict(base, finds_d30=12),
            dict(base, finds_d30=12, dnf_d30=2, active_m12=True),
        ]

        analysis = cohort_dashboard.analyze_early_pathways(rows, as_of)
        groups = {
            item["key"]: item
            for item in analysis["dnfWithinDepth"]["overall"]
        }

        self.assertEqual(groups["finds_1_to_9_no_dnf"]["groupUsers"], 1)
        self.assertEqual(groups["finds_1_to_9_with_dnf"]["activeM12Rate"], 100.0)
        self.assertEqual(groups["finds_10_plus_no_dnf"]["groupUsers"], 1)
        self.assertEqual(groups["finds_10_plus_with_dnf"]["activeM12Rate"], 100.0)

    def test_dnf_depth_comparison_has_recent_2024_2025_cohorts(self):
        as_of = date(2026, 9, 10)
        base = {
            "pre_registration_find": False,
            "finds_d30": 3, "dnf_d30": 0, "attended_d30": 0,
            "active_m3": False, "active_m6": False, "active_m12": False,
        }
        rows = [
            dict(base, registration_date=date(2023, 1, 1)),
            dict(base, registration_date=date(2024, 1, 1), dnf_d30=1,
                 active_m12=True),
            dict(base, registration_date=date(2025, 1, 1), dnf_d30=1,
                 active_m12=True),
        ]

        analysis = cohort_dashboard.analyze_early_pathways(rows, as_of)
        recent = {
            item["key"]: item
            for item in analysis["dnfWithinDepth"]["recentOverall"]
        }

        self.assertEqual(recent["finds_1_to_9_no_dnf"]["groupUsers"], 0)
        self.assertEqual(recent["finds_1_to_9_with_dnf"]["groupUsers"], 2)
        self.assertEqual(recent["finds_1_to_9_with_dnf"]["activeM12Rate"], 100.0)

    def test_first_find_timing_buckets_are_mutually_exclusive(self):
        as_of = date(2026, 9, 10)
        base = {
            "registration_date": date(2025, 1, 1),
            "pre_registration_find": False,
            "first_valid_find": None,
            "finds_d30": 0, "dnf_d30": 0, "attended_d30": 0,
            "active_m3": False, "active_m6": False, "active_m12": False,
        }
        rows = [
            dict(base, first_valid_find=date(2025, 1, 1), finds_d30=1),
            dict(base, first_valid_find=date(2025, 1, 3), finds_d30=1),
            dict(base, first_valid_find=date(2025, 1, 6), finds_d30=1),
            dict(base, first_valid_find=date(2025, 1, 20), finds_d30=1),
            dict(base, first_valid_find=date(2025, 2, 10)),
            dict(base),
        ]

        analysis = cohort_dashboard.analyze_early_pathways(rows, as_of)
        groups = {
            item["key"]: item
            for item in analysis["firstFindTiming"]["overall"]
        }

        self.assertEqual(sum(item["groupUsers"] for item in groups.values()), 6)
        self.assertEqual(groups["day_0"]["groupUsers"], 1)
        self.assertEqual(groups["days_1_2"]["groupUsers"], 1)
        self.assertEqual(groups["days_3_6"]["groupUsers"], 1)
        self.assertEqual(groups["days_7_29"]["groupUsers"], 1)
        self.assertEqual(groups["days_30_89"]["groupUsers"], 1)
        self.assertEqual(groups["days_90_plus"]["groupUsers"], 0)
        self.assertEqual(groups["no_find_record"]["groupUsers"], 1)

    def test_html_turns_first_find_timing_into_guidance(self):
        timing = [
            {"key": "day_0", "label": "注册当日首找", "groupUsers": 100,
             "eligibleM12": 100, "activeM12Rate": 3.0},
            {"key": "days_3_6", "label": "第 3–6 天首找", "groupUsers": 100,
             "eligibleM12": 100, "activeM12Rate": 6.0},
            {"key": "no_find_record", "label": "截至数据日仍无首找", "groupUsers": 100,
             "eligibleM12": 100, "activeM12Rate": 0.5},
        ]
        pathways = {
            "overall": [], "china": [], "dnfWithinDepth": {},
            "firstFindTiming": {"overall": timing, "china": []},
        }

        rendered = cohort_dashboard.build_html(
            [], {}, date(2026, 9, 10), [], None, None, pathways,
        )

        self.assertIn("第 3–7 天重点引导", rendered)
        self.assertIn("不要把注册当日首找设为唯一目标", rendered)

    def test_html_adds_early_pathway_analysis_without_replacing_existing_sections(self):
        pathways = {
            "overall": [{"key": "found_only", "label": "仅找到", "groupUsers": 10,
                         "eligibleM3": 10, "activeM3Rate": 20.0,
                         "eligibleM6": 10, "activeM6Rate": 10.0,
                         "eligibleM12": 10, "activeM12Rate": 5.0}],
            "china": [],
        }

        rendered = cohort_dashboard.build_html(
            [], {}, date(2026, 9, 10), [], None, None, pathways,
        )

        self.assertIn("注册后 30 天行为路径", rendered)
        self.assertIn("仅找到", rendered)
        self.assertIn("Found it、Didn't find it 与 Attended", rendered)

    def test_video_influx_analysis_separates_volume_from_china_retention(self):
        as_of = date(2026, 9, 10)
        base = {
            "pre_registration_find": False, "first_valid_find": None,
            "finds_d7": 0, "finds_d30": 0, "finds_d90": 0,
            "dnf_d30": 0, "attended_d30": 0,
            "active_m3": False, "active_m6": False, "active_m12": False,
        }
        rows = [
            dict(base, registration_date=date(2023, 6, 16), reg_place="China",
                 first_valid_find=date(2023, 6, 18), finds_d7=1, finds_d30=1,
                 finds_d90=1, active_m12=True,
                 first_valid_find_cache="GC1", first_valid_find_city="杭州"),
            dict(base, registration_date=date(2023, 6, 16), reg_place="Taiwan"),
            dict(base, registration_date=date(2023, 6, 17), reg_place="China",
                 pre_registration_find=True),
        ]

        analysis = cohort_dashboard.analyze_video_influx(rows, as_of)
        wave = analysis["periods"]["2023_wave"]

        self.assertEqual(wave["allUsers"], 2)
        self.assertEqual(wave["chinaUsers"], 1)
        self.assertEqual(wave["chinaShare"], 50.0)
        self.assertEqual(wave["chinaBehavior"]["firstFindD7Rate"], 100.0)
        self.assertEqual(wave["chinaBehavior"]["eligibleM12"], 1)
        self.assertEqual(wave["chinaBehavior"]["activeM12Rate"], 100.0)
        self.assertEqual(wave["chinaFirstFindSpread"]["uniqueCaches"], 1)
        self.assertEqual(wave["chinaFirstFindSpread"]["uniqueCities"], 1)

    def test_video_china_conversion_funnel_is_nested_and_uses_mature_d30_users(self):
        as_of = date(2025, 10, 1)
        base = {
            "pre_registration_find": False, "reg_place": "China",
            "first_valid_find": None, "finds_d7": 0, "finds_d30": 0,
            "finds_d90": 0, "dnf_d30": 0, "attended_d30": 0,
            "active_m3": False, "active_m6": False, "active_m12": False,
        }
        rows = [
            dict(base, registration_date=date(2025, 8, 6)),
            dict(base, registration_date=date(2025, 8, 7), dnf_d30=1),
            dict(base, registration_date=date(2025, 8, 8), finds_d30=1),
            dict(base, registration_date=date(2025, 8, 9), finds_d30=3),
            dict(base, registration_date=date(2025, 8, 10), finds_d30=5),
            dict(base, registration_date=date(2025, 8, 11), finds_d30=10),
            dict(base, registration_date=date(2025, 9, 20), finds_d30=10),
        ]

        funnel = cohort_dashboard._video_conversion_funnel(rows, as_of)
        stages = {item["key"]: item for item in funnel["stages"]}

        self.assertEqual(funnel["registeredUsers"], 7)
        self.assertEqual(funnel["eligibleD30"], 6)
        self.assertEqual(stages["any_action"]["users"], 5)
        self.assertEqual(stages["found_1_plus"]["users"], 4)
        self.assertEqual(stages["found_3_plus"]["users"], 3)
        self.assertEqual(stages["found_5_plus"]["users"], 2)
        self.assertEqual(stages["found_10_plus"]["users"], 1)
        self.assertEqual(stages["found_10_plus"]["cohortRate"], 16.7)

    def test_first_dnf_recovery_separates_newcomer_failure_from_post_success_dnf(self):
        as_of = date(2026, 9, 10)
        base = {
            "registration_date": date(2025, 8, 6),
            "first_valid_find": None, "first_valid_dnf": None,
            "first_valid_dnf_cache": None, "first_find_on_or_after_dnf": None,
            "first_find_on_or_after_dnf_cache": None,
            "active_m3": False, "active_m6": False, "active_m12": False,
        }
        rows = [
            dict(base, first_valid_find=date(2025, 8, 7),
                 first_valid_dnf=date(2025, 8, 7), first_valid_dnf_cache="GC1",
                 first_find_on_or_after_dnf=date(2025, 8, 7),
                 first_find_on_or_after_dnf_cache="GC1"),
            dict(base, first_valid_find=date(2025, 8, 10),
                 first_valid_dnf=date(2025, 8, 7), first_valid_dnf_cache="GC2",
                 first_find_on_or_after_dnf=date(2025, 8, 10),
                 first_find_on_or_after_dnf_cache="GC3"),
            dict(base, first_valid_dnf=date(2025, 8, 7), first_valid_dnf_cache="GC4"),
            dict(base, first_valid_find=date(2025, 8, 6),
                 first_valid_dnf=date(2025, 8, 8), first_valid_dnf_cache="GC5",
                 first_find_on_or_after_dnf=date(2025, 8, 12),
                 first_find_on_or_after_dnf_cache="GC6"),
        ]

        summary = cohort_dashboard._first_dnf_recovery_summary(rows, as_of)
        buckets = {item["key"]: item for item in summary["recoveryBuckets"]}

        self.assertEqual(summary["dnfUsers"], 4)
        self.assertEqual(summary["newcomerFailureUsers"], 3)
        self.assertEqual(summary["foundBeforeDnfUsers"], 1)
        self.assertEqual(summary["recoveredWithin30"], 2)
        self.assertEqual(summary["recoveredWithin30Rate"], 66.7)
        self.assertEqual(summary["sameCacheRecoveries"], 1)
        self.assertEqual(summary["differentCacheRecoveries"], 1)
        self.assertEqual(buckets["same_day"]["users"], 1)
        self.assertEqual(buckets["days_1_7"]["users"], 1)
        self.assertEqual(buckets["no_observed_recovery"]["users"], 1)

    def test_video_influx_uses_verified_2025_publication_dates(self):
        analysis = cohort_dashboard.analyze_video_influx([], date(2026, 9, 10))
        videos = {item["bvid"]: item for item in analysis["videos"]}

        self.assertEqual(videos["BV1wZ4RzjE2P"]["publishedAt"], "2025-08-06 11:00:00")
        self.assertEqual(videos["BV1B1ttzYEv2"]["publishedAt"], "2025-08-09 19:32:31")
        self.assertEqual(videos["BV1yMSMBXEJy"]["publishedAt"], "2025-11-27 19:00:00")
        self.assertTrue(analysis["events"]["2025"]["exactPublishDatesKnown"])

    def test_video_response_windows_keep_overlapping_publications_explicit(self):
        base = {
            "pre_registration_find": False, "first_valid_find": None,
            "finds_d7": 0, "finds_d30": 0, "finds_d90": 0,
            "dnf_d30": 0, "attended_d30": 0,
            "active_m3": False, "active_m6": False, "active_m12": False,
        }
        rows = [
            dict(base, registration_date=date(2025, 8, 5), reg_place="China"),
            dict(base, registration_date=date(2025, 8, 6), reg_place="China"),
            dict(base, registration_date=date(2025, 8, 9), reg_place="China"),
        ]

        analysis = cohort_dashboard.analyze_video_influx(rows, date(2026, 9, 10))
        responses = {item["bvid"]: item for item in analysis["videoResponses"]}

        self.assertEqual(responses["BV1wZ4RzjE2P"]["pre7AllUsers"], 1)
        self.assertEqual(responses["BV1wZ4RzjE2P"]["post7AllUsers"], 2)
        self.assertFalse(responses["BV1wZ4RzjE2P"]["overlapsPriorVideo"])
        self.assertTrue(responses["BV1B1ttzYEv2"]["overlapsPriorVideo"])

    def test_video_influx_html_states_event_evidence_and_attribution_limit(self):
        video = {
            "periods": {
                "2023_pre30": {"label": "发布前30天", "allUsers": 10,
                               "chinaUsers": 2, "chinaShare": 20.0,
                               "chinaBehavior": {}},
                "2023_wave": {"label": "发布后0–6天", "allUsers": 50,
                              "chinaUsers": 30, "chinaShare": 60.0,
                              "chinaBehavior": {"firstFindD7Rate": 50.0,
                                                "finds10D30Rate": 2.0,
                                                "dnfD30Rate": 20.0,
                                                "activeM3Rate": 4.0,
                                                "activeM6Rate": 3.0,
                                                "eligibleM12": 30,
                                                "activeM12Rate": 2.0}},
            },
            "dailyPeaks": {"2023": [{"date": "2023-06-16", "allUsers": 20,
                                      "chinaUsers": 12}]},
        }

        rendered = cohort_dashboard.build_html(
            [], {}, date(2026, 9, 10), [], None, None, None, video,
        )

        self.assertIn("B站视频与用户涌入事件对照", rendered)
        self.assertIn("2023-06-16", rendered)
        self.assertIn("数据上高度吻合", rendered)
        self.assertIn("不能单凭时间重合证明因果", rendered)

    def test_video_influx_html_lists_verified_video_timeline(self):
        video = cohort_dashboard.analyze_video_influx([], date(2026, 9, 10))
        rendered = cohort_dashboard.build_html(
            [], {}, date(2026, 9, 10), [], None, None, None, video,
        )

        self.assertIn("这片树林，藏着全东莞仅有的两个宝藏", rendered)
        self.assertIn("BV1wZ4RzjE2P", rendered)
        self.assertIn("2025-08-09 19:32:31", rendered)
        self.assertIn("传播窗口重叠", rendered)

    def test_video_influx_html_adds_conversion_funnel_and_dnf_recovery(self):
        video = cohort_dashboard.analyze_video_influx([], date(2026, 9, 10))
        rendered = cohort_dashboard.build_html(
            [], {}, date(2026, 9, 10), [], None, None, None, video,
        )

        self.assertIn("China视频用户30天转化漏斗", rendered)
        self.assertIn("首次DNF后的恢复路径", rendered)
        self.assertIn("同日有Found（顺序未知）", rendered)

    def test_pathway_narrative_distinguishes_dnf_only_from_found_with_dnf(self):
        pathways = {
            "overall": [
                {"key": "dnf_only", "label": "仅 DNF", "groupUsers": 100,
                 "groupShare": 10.0, "eligibleM12": 100, "activeM12Rate": 1.0},
                {"key": "found_only", "label": "仅找到", "groupUsers": 700,
                 "groupShare": 70.0, "eligibleM12": 700, "activeM12Rate": 3.0},
                {"key": "found_dnf", "label": "找到 + DNF", "groupUsers": 200,
                 "groupShare": 20.0, "eligibleM12": 200, "activeM12Rate": 9.0},
            ],
            "china": [],
        }

        rendered = cohort_dashboard.build_html(
            [], {}, date(2026, 9, 10), [], None, None, pathways,
        )

        self.assertIn("DNF 本身不能被统一解释为流失信号", rendered)
        self.assertIn("仅 DNF 路径应优先提供失败救援", rendered)

    def test_city_query_exposes_first_engagement_baseline_metrics(self):
        query = cohort_dashboard.build_cohort_query()

        for field in (
            "first_engagement_found", "first_engagement_dnf",
            "first_engagement_attended", "finds_e30", "active_e_m1",
            "active_e_m3", "active_e_m6", "active_e_m12",
        ):
            self.assertIn(field, query)

    def test_cache_attribute_query_exposes_unambiguous_cache_fields(self):
        query = cohort_dashboard.build_cohort_query()

        for field in (
            "first_engagement_cache_count", "first_engagement_difficulty",
            "first_engagement_terrain", "first_engagement_geocache_type",
            "first_engagement_container_type", "first_valid_dnf_cache_count",
            "first_valid_dnf_difficulty", "first_valid_dnf_terrain",
            "first_valid_dnf_geocache_type", "first_valid_dnf_container_type",
        ):
            self.assertIn(field, query)

    def test_cache_attribute_analysis_excludes_ambiguous_days_and_invalid_dt(self):
        as_of = date(2026, 9, 10)
        base = {
            "registration_date": date(2025, 1, 1), "reg_place": "China",
            "pre_registration_find": False,
            "first_engagement_date": date(2025, 1, 2),
            "first_engagement_cache_count": 1,
            "first_engagement_found": False, "first_engagement_dnf": False,
            "first_engagement_attended": False,
            "first_engagement_difficulty": 1.5,
            "first_engagement_terrain": 1.5,
            "first_engagement_geocache_type": 2,
            "first_engagement_container_type": 2,
            "finds_e30": 0, "active_e_m3": False,
            "first_valid_find": None, "first_valid_find_cache": None,
            "first_valid_dnf": None, "first_valid_dnf_cache": None,
            "first_valid_dnf_cache_count": None,
            "first_valid_dnf_difficulty": None,
            "first_valid_dnf_terrain": None,
            "first_valid_dnf_geocache_type": None,
            "first_valid_dnf_container_type": None,
            "first_find_on_or_after_dnf": None,
            "first_find_on_or_after_dnf_cache": None,
        }
        rows = [
            dict(base, first_engagement_found=True, finds_e30=10,
                 active_e_m3=True),
            dict(base, first_engagement_dnf=True,
                 first_valid_dnf=date(2025, 1, 2),
                 first_valid_dnf_cache="GCDNF", first_valid_dnf_cache_count=1,
                 first_valid_dnf_difficulty=1.5, first_valid_dnf_terrain=2.0,
                 first_valid_dnf_geocache_type=2,
                 first_valid_dnf_container_type=2,
                 first_valid_find=date(2025, 1, 7),
                 first_valid_find_cache="GCFIND",
                 first_find_on_or_after_dnf=date(2025, 1, 7),
                 first_find_on_or_after_dnf_cache="GCFIND"),
            dict(base, first_engagement_cache_count=2,
                 first_engagement_dnf=True,
                 first_valid_dnf=date(2025, 1, 2),
                 first_valid_dnf_cache="GCMULTI", first_valid_dnf_cache_count=2),
            dict(base, first_engagement_difficulty=0.0,
                 first_engagement_terrain=0.0,
                 first_engagement_geocache_type=8,
                 first_engagement_container_type=8,
                 first_engagement_dnf=True,
                 first_valid_dnf=date(2025, 1, 2),
                 first_valid_dnf_cache="GCZERO", first_valid_dnf_cache_count=1,
                 first_valid_dnf_difficulty=0.0, first_valid_dnf_terrain=0.0,
                 first_valid_dnf_geocache_type=8,
                 first_valid_dnf_container_type=8),
        ]

        analysis = cohort_dashboard.analyze_cache_attributes(rows, as_of)
        engagement = analysis["firstEngagement"]
        recovery = analysis["firstDnfRecovery"]
        difficulty = {item["key"]: item for item in engagement["dimensions"]["difficulty"]}
        cache_types = {item["key"]: item for item in engagement["dimensions"]["geocacheType"]}

        self.assertEqual(engagement["allEngagementUsers"], 4)
        self.assertEqual(engagement["exactSingleCacheUsers"], 3)
        self.assertEqual(engagement["ambiguousMultiCacheUsers"], 1)
        self.assertEqual(difficulty["1.0_1.5"]["users"], 2)
        self.assertNotIn("invalid", difficulty)
        self.assertEqual(cache_types["8"]["users"], 1)
        self.assertEqual(recovery["newcomerFailureUsers"], 3)
        self.assertEqual(recovery["exactSingleCacheUsers"], 2)
        self.assertEqual(recovery["eligibleRecovery30"], 2)
        self.assertEqual(recovery["recoveredWithin30"], 1)
        self.assertEqual(recovery["recoveredWithin30Rate"], 50.0)
        self.assertEqual(recovery["sameDayFound"], 0)
        self.assertEqual(recovery["recoveredDays1To30"], 1)
        self.assertEqual(recovery["recoveredDays1To30Rate"], 50.0)

    def test_cache_attribute_html_states_single_cache_boundary_and_observational_limit(self):
        analysis = cohort_dashboard.analyze_cache_attributes([], date(2026, 9, 10))
        rendered = cohort_dashboard.build_html(
            [], {}, date(2026, 9, 10), [], None, None, None, None, None,
            analysis,
        )

        self.assertIn("缓存属性与新手成功、失败恢复", rendered)
        self.assertIn("当天唯一缓存", rendered)
        self.assertIn("上报日志结果", rendered)
        self.assertIn("不能解释为真实成功概率", rendered)
        self.assertIn("首日 Found：首次活动日至少有 1 条 Found it", rendered)
        self.assertIn("1–30 天后续恢复：首次 DNF 后第 1–30 天", rendered)

    def test_cache_attribute_analysis_keeps_video_period_sensitivity(self):
        base = {
            "reg_place": "China", "pre_registration_find": False,
            "first_engagement_cache_count": 1,
            "first_engagement_found": True, "first_engagement_dnf": False,
            "first_engagement_attended": False,
            "first_engagement_difficulty": 1.5,
            "first_engagement_terrain": 1.5,
            "first_engagement_geocache_type": 2,
            "first_engagement_container_type": 2,
            "finds_e30": 1, "active_e_m3": False,
            "first_valid_find": date(2025, 8, 7),
            "first_valid_find_cache": "GCFIND",
            "first_valid_dnf": None, "first_valid_dnf_cache": None,
            "first_valid_dnf_cache_count": None,
            "first_valid_dnf_difficulty": None,
            "first_valid_dnf_terrain": None,
            "first_valid_dnf_geocache_type": None,
            "first_valid_dnf_container_type": None,
            "first_find_on_or_after_dnf": None,
            "first_find_on_or_after_dnf_cache": None,
        }
        rows = [
            dict(base, registration_date=date(2025, 8, 6),
                 first_engagement_date=date(2025, 8, 7)),
            dict(base, registration_date=date(2025, 7, 1),
                 first_engagement_date=date(2025, 7, 2)),
        ]

        analysis = cohort_dashboard.analyze_cache_attributes(
            rows, date(2026, 9, 10)
        )

        self.assertEqual(
            analysis["periodComparisons"]["2025_video_wave"]["firstEngagementUsers"], 1
        )
        self.assertEqual(
            analysis["periodComparisons"]["2025_adjacent"]["firstEngagementUsers"], 1
        )

    def test_city_cohorts_use_first_engagement_date_for_maturity_and_metrics(self):
        as_of = date(2026, 9, 10)
        rows = [
            {
                "registration_date": date(2023, 1, 1), "reg_place": "China",
                "pre_registration_find": False,
                "first_engagement_date": date(2026, 8, 20),
                "first_engagement_city": "Beijing",
                "first_engagement_found": True, "first_engagement_dnf": False,
                "first_engagement_attended": False, "finds_e30": 10,
                "active_e_m3": True, "active_e_m1": True,
            },
            {
                "registration_date": date(2026, 1, 1), "reg_place": "China",
                "pre_registration_find": False,
                "first_engagement_date": date(2025, 1, 1),
                "first_engagement_city": "Beijing",
                "first_engagement_found": False, "first_engagement_dnf": True,
                "first_engagement_attended": False, "finds_e30": 0,
                "active_e_m3": False, "active_e_m1": False,
            },
        ]

        analysis = cohort_dashboard.analyze_city_cohorts(rows, as_of)
        group = next(item for item in analysis["groups"] if item["group"] == "Beijing")

        self.assertEqual(group["eligibleE30"], 1)
        self.assertEqual(group["foundE30"], 0)
        self.assertEqual(group["foundE30Rate"], 0.0)
        self.assertEqual(group["finds10E30"], 0)
        self.assertEqual(group["finds10E30Rate"], 0.0)
        self.assertEqual(group["eligibleEM3"], 1)
        self.assertEqual(group["activeEM3"], 0)
        self.assertEqual(group["activeEM3Rate"], 0.0)
        self.assertEqual(group["firstDayFoundRate"], 50.0)
        self.assertEqual(group["firstDayDnfRate"], 50.0)
        self.assertEqual(group["firstDayDnfWithoutFoundRate"], 50.0)

    def test_city_analysis_has_year_and_video_window_comparisons_with_top_labels(self):
        rows = [
            {
                "registration_date": date(year, 1, 1), "reg_place": "China",
                "pre_registration_find": False,
                "first_engagement_date": date(year, 1, 2),
                "first_engagement_city": city,
                "first_engagement_found": True, "finds_e30": 1,
                "active_e_m3": False,
            }
            for year, city in ((2023, "Beijing"), (2024, "Shanghai"),
                               (2025, "Guangzhou"), (2026, "Shenzhen"))
        ]
        rows.extend(
            dict(rows[0], first_engagement_city=city)
            for city in ("Chengdu", "Hangzhou")
        )
        analysis = cohort_dashboard.analyze_city_cohorts(rows, date(2026, 9, 10))

        year_comparisons = analysis["yearComparisons"]
        year_items = list(year_comparisons.values()) if isinstance(year_comparisons, dict) else year_comparisons
        years = {str(item.get("key", item.get("year"))) for item in year_items}
        self.assertEqual(years, {"2023", "2024", "2025", "2026"})
        for item in year_items:
            self.assertIn("totalUsers", item)
            self.assertIn("groups", item)
        self.assertIn("2025_video_wave", analysis["eventComparisons"])
        self.assertIn("2025_adjacent", analysis["eventComparisons"])
        self.assertEqual(analysis["eventComparisons"]["2025_video_wave"]["start"], "2025-08-06")
        self.assertEqual(analysis["eventComparisons"]["2025_video_wave"]["end"], "2025-08-13")
        self.assertEqual(len(analysis["displayCityLabels"]), 6)

    def test_city_html_adds_deep_insight_sections_and_attribution_limit(self):
        analysis = {"totalValidUsers": 0, "groups": [], "yearComparisons": {},
                    "eventComparisons": {}, "displayCityLabels": []}
        rendered = cohort_dashboard._city_cohort_html(analysis)

        self.assertIn("首次活动后转化与留存", rendered)
        self.assertIn("注册年份稳健性", rendered)
        self.assertIn("2025 视频窗口城市构成", rendered)
        self.assertIn("事后行为归属", rendered)
        self.assertIn("因果效果", rendered)

    def test_each_svg_chart_adds_metric_explanations_below_chart(self):
        chart = cohort_dashboard._chart(
            "首次找寻转化",
            "测试图表",
            [
                ("firstFindD7Rate", "D7 首次找寻", "#2563eb"),
                ("activeD90Rate", "D90 留存", "#0f766e"),
            ],
            [{"cohortQuarter": "2025 Q1", "firstFindD7Rate": 50.0,
              "activeD90Rate": 10.0}],
        )

        self.assertIn("指标说明", chart)
        self.assertIn("注册日起第 0–6 天", chart)
        self.assertIn("只有 Found it 算首找", chart)
        self.assertIn("只有 DNF、Attended 或其他记录，都不算首找", chart)
        self.assertIn("第 90–119 天", chart)
        self.assertIn("成熟用户", chart)

    def test_report_places_metric_definitions_below_relevant_charts(self):
        rendered = cohort_dashboard.build_html([], {}, date(2026, 9, 10), [])

        self.assertNotIn("指标释义速查", rendered)
        self.assertIn("指标说明", rendered)
        self.assertIn("注册日起第 0–6 天", rendered)
        self.assertIn("Found it", rendered)
        self.assertIn("Didn't find it", rendered)
        self.assertIn("Attended", rendered)
        self.assertIn("成熟用户", rendered)
        self.assertIn("0 找，D90 活跃", rendered)
        self.assertIn("它不表示前 90 天完全没有 DNF 或 Attended", rendered)
        self.assertIn("只有 DNF、Attended 或其他记录，都不算首找", rendered)

    def test_engagement_cadence_controls_find_depth_and_uses_mature_windows(self):
        as_of = date(2026, 9, 21)
        base = {
            "registration_date": date(2024, 1, 1), "reg_place": "China",
            "pre_registration_find": False, "engagement_days_d30": 1,
            "active_m3": False, "active_m6": False, "active_m12": False,
        }
        rows = [
            dict(base, finds_d30=2, find_days_d30=1),
            dict(base, finds_d30=2, find_days_d30=2, active_m3=True),
            dict(base, finds_d30=5, find_days_d30=1),
            dict(base, finds_d30=5, find_days_d30=3, active_m3=True),
            dict(base, reg_place="Hong Kong", finds_d30=5, find_days_d30=3,
                 active_m3=True),
            dict(base, pre_registration_find=True, finds_d30=5,
                 find_days_d30=3, active_m3=True),
            dict(base, registration_date=date(2026, 9, 10), finds_d30=2,
                 find_days_d30=2, active_m3=True),
        ]

        analysis = cohort_dashboard.analyze_engagement_cadence(rows, as_of)

        self.assertEqual(analysis["eligibleD30Users"], 4)
        groups = {
            (item["depthKey"], item["cadenceKey"]): item
            for item in analysis["recentDepthCadence"]
        }
        self.assertEqual(groups[("finds_1_2", "single_day")]["users"], 1)
        self.assertEqual(groups[("finds_1_2", "multi_day")]["activeM3Rate"], 100.0)
        self.assertEqual(groups[("finds_3_9", "single_day")]["activeM3Rate"], 0.0)
        self.assertEqual(groups[("finds_3_9", "multi_day")]["activeM3Rate"], 100.0)

    def test_report_adds_local_cadence_definition_and_data_acquisition_plan(self):
        cadence = cohort_dashboard.analyze_engagement_cadence([], date(2026, 9, 21))
        rendered = cohort_dashboard.build_html(
            [], {}, date(2026, 9, 21), [], cadence_analysis=cadence,
        )

        self.assertIn("新增数据获取优先级", rendered)
        self.assertIn("现有数据库可直接聚合", rendered)
        self.assertIn("需要新增采集或实验埋点", rendered)
        self.assertIn("多日找寻节奏与后续活跃", rendered)
        self.assertIn("找寻日是第 0–29 天内至少有一条 Found it 的不同自然日", rendered)

    def test_cache_freshness_uses_only_pre_activity_history_and_mature_windows(self):
        as_of = date(2026, 9, 21)
        base = {
            "registration_date": date(2025, 1, 1),
            "reg_place": "China",
            "pre_registration_find": False,
            "first_engagement_date": date(2025, 1, 10),
            "first_engagement_cache_count": 1,
            "first_engagement_cache_placed_date": date(2020, 1, 1),
            "first_engagement_cache_prior_dnf_90": 0,
            "finds_d30": 1,
            "active_m3": False,
        }
        rows = [
            dict(base, first_engagement_cache_prior_found=date(2025, 1, 1),
                 first_engagement_found=True, first_engagement_dnf=False,
                 active_m3=True),
            dict(base, first_engagement_cache_prior_found=date(2024, 6, 1),
                 first_engagement_found=False, first_engagement_dnf=True,
                 finds_d30=0),
            dict(base, first_engagement_cache_prior_found=None,
                 first_engagement_found=False, first_engagement_dnf=True,
                 finds_d30=0),
            dict(base, reg_place="Hong Kong",
                 first_engagement_cache_prior_found=date(2025, 1, 1),
                 first_engagement_found=True, first_engagement_dnf=False),
            dict(base, first_engagement_cache_count=2,
                 first_engagement_cache_prior_found=date(2025, 1, 1),
                 first_engagement_found=True, first_engagement_dnf=False),
        ]

        analysis = cohort_dashboard.analyze_cache_historical_freshness(rows, as_of)

        self.assertEqual(analysis["users"], 3)
        bands = {item["key"]: item for item in analysis["freshnessBands"]}
        self.assertEqual(bands["within_30"]["users"], 1)
        self.assertEqual(bands["within_30"]["firstDayFoundRate"], 100.0)
        self.assertEqual(bands["over_180"]["firstDayDnfOnlyRate"], 100.0)
        self.assertEqual(bands["no_prior_found"]["d30FoundRate"], 0.0)
        self.assertEqual(bands["within_30"]["eligibleM3"], 1)

        rendered = cohort_dashboard.build_html(
            [], {}, as_of, [], cache_freshness_analysis=analysis,
        )
        self.assertIn("首次活动缓存的历史新鲜度", rendered)
        self.assertIn("不会使用活动日之后的日志", rendered)
        self.assertIn("不使用当前", rendered)
        self.assertIn("此前无可观察 Found", rendered)

    def test_main_trend_uses_china_years_without_skipping_intermediate_years(self):
        def cohort(year, users):
            row = cohort_dashboard._new_summary(date(year, 1, 1))
            row.update({
                "validUsers": users,
                "eligibleD7": users, "firstFindD7": users // 2,
                "eligibleD30": users, "firstFindD30": users // 2,
                "finds10D30": users // 10,
                "eligibleD90": users, "firstFindD90": users // 2,
                "finds10D90": users // 10,
                "eligibleActiveD30": users, "activeD30": users // 10,
                "eligibleActiveD90": users, "activeD90": users // 10,
                "lifecycleEligible": users,
            })
            if year == 2026:
                row["eligibleD7"] = users - 1
                row["eligibleD30"] = users - 2
                row["eligibleD90"] = users - 3
                row["eligibleActiveD30"] = users - 2
                row["eligibleActiveD90"] = users - 3
            pairs = {
                "firstFindD7Rate": ("firstFindD7", "eligibleD7"),
                "firstFindD30Rate": ("firstFindD30", "eligibleD30"),
                "finds10D30Rate": ("finds10D30", "eligibleD30"),
                "firstFindD90Rate": ("firstFindD90", "eligibleD90"),
                "finds10D90Rate": ("finds10D90", "eligibleD90"),
                "activeD30Rate": ("activeD30", "eligibleActiveD30"),
                "activeD90Rate": ("activeD90", "eligibleActiveD90"),
            }
            for field, (numerator, denominator) in pairs.items():
                row[field] = cohort_dashboard.rate(row[numerator], row[denominator])
            for field in (
                "activeM1Rate", "activeM2Rate", "activeM3Rate",
                "activeM6Rate", "activeM12Rate", "activeLast30Rate",
            ):
                row[field] = 0.0
            for field in (
                "firstFindD7", "firstFindD30", "finds10D30",
                "firstFindD90", "finds10D90", "activeD30", "activeD90",
                "activeLast30",
            ):
                row[f"{field}Display"] = row[field]
            for field in (
                "lifecycleNoFindNoD90", "lifecycleNoFindD90",
                "lifecycleFinds1To9NoD90", "lifecycleFinds1To9D90",
                "lifecycleFinds10PlusNoD90", "lifecycleFinds10PlusD90",
            ):
                row[f"{field}Rate"] = 0.0
            return row

        years = list(range(2017, 2027))
        china = [cohort(year, 100 + year - 2017) for year in years]
        rendered = cohort_dashboard.build_html(
            china, {}, date(2026, 9, 10), china,
        )

        self.assertIn("China 分析归属用户逐年趋势", rendered)
        for year in years[:-1]:
            self.assertIn(f">{year}<", rendered)
        self.assertIn("2026 YTD", rendered)
        self.assertIn("注册日期位于该自然年", rendered)
        self.assertIn("全量与非 China 辅助对照", rendered)
        trend = re.search(
            r'<h3>China 分析归属用户逐年趋势</h3>(.*?)</section>',
            rendered,
            re.S,
        ).group(1)
        row_2017 = re.search(r'<tr><td>2017</td>(.*?)</tr>', trend, re.S).group(1)
        row_2026 = re.search(r'<tr><td>2026 YTD</td>(.*?)</tr>', trend, re.S).group(1)
        self.assertNotIn("(n=", row_2017)
        self.assertIn("(n=", row_2026)
        self.assertIn('class="yearly-trend-chart"', trend)
        self.assertIn("China 年度激活与活跃趋势", trend)
        self.assertIn("D90 达10找", trend)
        self.assertIn("2026 YTD", trend)
        self.assertIn("虚线连接 2026 YTD", trend)
        self.assertNotIn("指标释义速查", rendered)
        self.assertIn(
            "0 找后 D90 活跃：注册后第 0–89 天没有 Found it，但第 90–119 天至少有 1 条 Found it、DNF 或 Attended",
            rendered,
        )
        self.assertIn(
            "这里的“后”表示先按前 90 天 Found it 数量分组，再计算该组在第 90–119 天的活跃率",
            rendered,
        )


if __name__ == "__main__":
    unittest.main()
