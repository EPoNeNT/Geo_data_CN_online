"""Annual growth and onboarding outcomes."""
from __future__ import annotations

from datetime import date
from typing import Any, Iterable

from .metrics import _cohort_year, _year_summary, activity_metrics, filter_rows_by_reg_place
from .retention import summarize_cohorts


def _behavior_outcome_groups(
    rows: list[dict[str, Any]], classifier: str, as_of: date
) -> list[dict[str, Any]]:
    if classifier == "d7":
        definitions = (
            ("d7_find", "D7 内完成首找", lambda row: int(row.get("finds_d7") or 0) > 0),
            ("no_d7_find", "D7 内未完成首找", lambda row: int(row.get("finds_d7") or 0) == 0),
        )
    elif classifier == "d30_depth":
        definitions = (
            ("no_find", "D30 内 0 找", lambda row: int(row.get("finds_d30") or 0) == 0),
            ("finds_1_to_9", "D30 内 1–9 找", lambda row: 1 <= int(row.get("finds_d30") or 0) < 10),
            ("finds_10_plus", "D30 内 10+ 找", lambda row: int(row.get("finds_d30") or 0) >= 10),
        )
    else:
        raise ValueError(f"Unsupported behavior classifier: {classifier}")

    output = []
    for key, label, predicate in definitions:
        group = [row for row in rows if predicate(row)]
        result: dict[str, Any] = {"key": key, "label": label, "groupUsers": len(group)}
        result.update(activity_metrics(group, as_of, legacy=True, m3_label="D90"))
        output.append(result)
    return output


def analyze_growth_and_onboarding(
    rows: Iterable[dict[str, Any]], as_of: date
) -> dict[str, Any]:
    """Measure observable growth components and early-behavior associations."""
    valid_rows = [dict(row) for row in rows if not row.get("pre_registration_find")]
    summaries = summarize_cohorts(valid_rows, as_of)
    annual = {
        str(year): _year_summary(summaries, year)
        for year in (2024, 2025)
        if any(_cohort_year(row) == year for row in summaries)
    }

    def behavior(subset: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "d7Groups": _behavior_outcome_groups(subset, "d7", as_of),
            "d30DepthGroups": _behavior_outcome_groups(subset, "d30_depth", as_of),
        }

    return {
        "annual": annual,
        "behaviorOutcomes": {
            "overall": behavior(valid_rows),
            "china": behavior(filter_rows_by_reg_place(valid_rows, "China")),
        },
    }
