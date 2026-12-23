"""Shared ranking, period comparison and filtering rules."""
import logging
from typing import Dict, List, Optional, Tuple

from .constants import (
    REGION_COUNTRY_MAP,
)

logger = logging.getLogger(__name__)


def tied_rows(rows, limit=None):
    """Yield 1, 2, 2, 4 ranks and stop at the first lower score after the cutoff."""
    previous = None
    for index, row in enumerate(rows):
        score = row["score"] or 0
        if index == 0 or score != previous:
            if limit is not None and index >= limit:
                break
            rank = index + 1
            previous = score
        yield rank, row


class RankingMixin:
    def calculate_trend(self, current_rank: int, previous_rank: int) -> Tuple[str, Optional[int]]:
        """An absent previous entry is new, with no numeric change."""
        if previous_rank == 0:
            return "up", None
        delta = previous_rank - current_rank
        return ("up" if delta > 0 else "down" if delta < 0 else "flat"), abs(delta)

    def build_rank_lookup(self, rows: List[Dict], key_field: str = "name") -> Dict[str, int]:
        """Map each item to its competition rank in a sorted period."""
        return {row[key_field]: rank for rank, row in tied_rows(rows)}

    @staticmethod
    def _partition_rows(rows: List[Dict], country_filter: Optional[str]) -> List[Dict]:
        """Keep only rows matching the region, or all rows for the all region."""
        if country_filter is None:
            return rows
        return [
            r
            for r in rows
            if r.get("country") == country_filter or r.get("subtitle") == country_filter
        ]

    @staticmethod
    def _merge_all_rows(rows: List[Dict], name_field: str = "name") -> List[Dict]:
        """Merge per-country rows into global rows for the all region."""
        merged = {}
        for row in rows:
            name = row[name_field]
            if name is None:
                continue
            if name in merged:
                merged[name]["score"] = (merged[name]["score"] or 0) + (row["score"] or 0)
            else:
                merged[name] = dict(row)
        return list(merged.values())

    @staticmethod
    def _sort_rows(rows: List[Dict], name_field: str = "name") -> List[Dict]:
        """Sort rows with the same key order the original SQL used."""
        return sorted(rows, key=lambda r: (-(r["score"] or 0), r[name_field]))

    @staticmethod
    def _score_filtered(rows: List[Dict]) -> List[Dict]:
        return [r for r in rows if (r["score"] or 0) > 0]

    def format_ranked_rows_without_trend_period(self, rows: List[Dict], limit: int) -> List[Dict]:
        return self._format_board(self._score_filtered(rows), limit, None)

    def format_ranked_rows_with_previous_period(
        self,
        current_rows: List[Dict],
        previous_rows: List[Dict],
        limit: int,
    ) -> List[Dict]:
        previous = self.build_rank_lookup(self._score_filtered(previous_rows))
        return self._format_board(self._score_filtered(current_rows), limit, previous)

    @staticmethod
    def _by_region(generate, *args, **kwargs):
        boards = {"all": generate(*args, **kwargs)}
        for region, country in REGION_COUNTRY_MAP.items():
            boards[region] = generate(*args, country_filter=country, **kwargs)
        return boards

    def _count_stats(self, current, previous, *, empty_growth=None):
        """Only the main player board uses zero when the previous count is zero."""
        count = len(self._score_filtered(current))
        prior = len(self._score_filtered(previous))
        growth = round((count - prior) / prior * 100, 1) if prior else empty_growth
        return {"playerCount": count, "playerCountGrowthPct": growth}

    def _candidates(self, rows, limit, key="name"):
        """Preserve the two-times-limit ceiling even when all scores tie."""
        return self._score_filtered(self._sort_rows(rows, name_field=key))[:limit * 2]

    def _period_rankings(self, kinds, periods, load, limit, *, key="name", city=False):
        boards = {}
        for kind in kinds:
            boards[kind] = {}
            for period in periods:
                current = self._candidates(load(kind, period, False), limit, key)
                try:
                    previous = self._sort_rows(load(kind, period, True), name_field=key)
                    ranks = self.build_rank_lookup(self._score_filtered(previous), key_field=key)
                except Exception as error:
                    logger.warning("Previous period unavailable for %s/%s: %s", kind, period, error)
                    ranks = {}
                boards[kind][period] = self._format_board(current, limit, ranks, key=key, city=city)
        return boards

    def _format_board(self, rows, limit, previous, *, key="name", city=False):
        """None means no trend period. An empty lookup means all entries are new."""
        entries = []
        for rank, row in tied_rows(rows, limit):
            entry = {"rank": rank}
            if key == "code":
                entry["code"] = row["code"]
            entry["name"] = row["name"]
            if key == "code":
                entry["owner"] = row["owner"]
                entry["typeLabel"] = self.format_cache_type_label(row.get("geocache_type"))
                entry["geocacheType"] = row.get("geocache_type")
            entry["score"] = row["score"] or 0
            if city:
                entry["subtitle"] = self.format_city_subtitle(row["name"], row.get("subtitle", ""))
            trend = ("flat", 0) if previous is None else self.calculate_trend(rank, previous.get(row[key], 0))
            entry["trend"], entry["trendDelta"] = trend
            entries.append(entry)
        return entries
