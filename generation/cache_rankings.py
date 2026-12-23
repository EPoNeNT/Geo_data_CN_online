"""Cache rankings by period, type and region."""
import logging
from typing import Dict, List, Optional

from .constants import (
    CACHE_RANKING_ENTRY_FILTER,
    CACHE_TYPE_FILTERS,
    CACHE_TYPE_LABELS,
    RANKING_LIMIT,
    RANKING_TIME_RANGES,
    REGION_COUNTRY_MAP,
    sql_literal,
)

logger = logging.getLogger(__name__)


class CacheRankingMixin:
    def _cache_rows(
        self,
        ranking_type: str,
        time_range: str,
        previous: bool,
        country_filter: Optional[str],
        cache_type_filter: Optional[int],
    ) -> List[Dict]:
        rows = self._grouped_rows("cache", ranking_type, time_range, previous)
        rows = self._partition_rows(rows, country_filter)
        if cache_type_filter is not None:
            rows = [r for r in rows if r.get("geocache_type") == cache_type_filter]
        return rows

    def generate_cache_ranking_query(
        self,
        ranking_type: str,
        time_range: str,
        previous: bool = False,
        limit: int = 999999,
        country_filter: Optional[str] = None,
        cache_type_filter: Optional[int] = None,
    ) -> str:
        """Generate SQL query for cache rankings."""
        date_condition = self.generate_ranking_stats_date_condition(
            time_range,
            "l.visited",
            previous=previous,
        )
        cache_condition = self.generate_ranking_cache_condition(time_range, join_clause=True)
        country_condition = ""
        if country_filter:
            country_condition = f"AND c.country = {sql_literal(country_filter)}"
        cache_type_condition = ""
        if cache_type_filter is not None:
            cache_type_condition = f"AND c.geocache_type = {int(cache_type_filter)}"

        favorite_condition = ""
        if ranking_type == "favorites":
            favorite_condition = "AND l.favorite_point_used IS TRUE"
        elif ranking_type != "logs":
            raise ValueError(f"Unknown cache ranking type: {ranking_type}")

        return f"""
        SELECT
          c.code,
          c.name,
          c.owner_username AS owner,
          c.geocache_type AS geocache_type,
          COUNT(l.*)::int AS score
        FROM caches c
        JOIN logs l ON l.gc_code = c.code
        WHERE {CACHE_RANKING_ENTRY_FILTER}
          {favorite_condition}
          AND {date_condition}
          AND {cache_condition}
          {cache_type_condition}
          {country_condition}
          AND l.log_type != 'deleted'
        GROUP BY c.code, c.name, c.owner_username, c.geocache_type
        ORDER BY score DESC, c.code ASC
        LIMIT {limit};
        """

    def format_cache_type_label(self, geocache_type: Optional[int]) -> str:
        """Format raw geocache_type as a cache ranking type label."""
        if geocache_type is None:
            return "Unknown"
        try:
            type_id = int(geocache_type)
        except (TypeError, ValueError):
            return "Unknown"
        return CACHE_TYPE_LABELS.get(type_id, f"Type {type_id}")

    def generate_cache_ranking_count_query(
        self,
        ranking_type: str,
        time_range: str,
        previous: bool = False,
        country_filter: Optional[str] = None,
        cache_type_filter: Optional[int] = None,
    ) -> str:
        """Generate cache count query for cache ranking stats without leaderboard limits."""
        date_condition = self.generate_ranking_stats_date_condition(
            time_range,
            "l.visited",
            previous=previous,
        )
        cache_condition = self.generate_ranking_cache_condition(time_range, join_clause=True)
        country_condition = ""
        if country_filter:
            country_condition = f"AND c.country = {sql_literal(country_filter)}"
        cache_type_condition = ""
        if cache_type_filter is not None:
            cache_type_condition = f"AND c.geocache_type = {int(cache_type_filter)}"

        favorite_condition = ""
        if ranking_type == "favorites":
            favorite_condition = "AND l.favorite_point_used IS TRUE"
        elif ranking_type != "logs":
            raise ValueError(f"Unknown cache ranking type: {ranking_type}")

        return f"""
        SELECT COUNT(*)::int AS player_count
        FROM (
          SELECT c.code, COUNT(l.*)::int AS score
          FROM caches c
          JOIN logs l ON l.gc_code = c.code
          WHERE {CACHE_RANKING_ENTRY_FILTER}
            {favorite_condition}
            AND {date_condition}
            AND {cache_condition}
            {cache_type_condition}
            {country_condition}
            AND l.log_type != 'deleted'
          GROUP BY c.code
          HAVING COUNT(l.*) > 0
        ) ranked;
        """

    def generate_cache_rankings(
        self,
        ranking_types: List[str],
        time_ranges: List[str],
        limit: int = RANKING_LIMIT,
        country_filter: Optional[str] = None,
        cache_type_filter: Optional[int] = None,
    ) -> Dict:
        """Identify caches by GC code even when several have the same name."""
        def load(kind, period, previous):
            return self._cache_rows(kind, period, previous, country_filter, cache_type_filter)

        return self._period_rankings(ranking_types, time_ranges, load, limit, key="code")

    def generate_cache_ranking_stats(
        self,
        ranking_types: List[str],
        time_ranges: List[str],
        country_filter: Optional[str] = None,
        cache_type_filter: Optional[int] = None,
    ) -> Dict:
        """Generate cache counts and growth percentages for each cache ranking filter."""
        stats = {}

        for rtype in ranking_types:
            stats[rtype] = {}
            for trange in time_ranges:
                current = self._cache_rows(
                    rtype, trange, False, country_filter, cache_type_filter
                )
                previous = self._cache_rows(
                    rtype, trange, True, country_filter, cache_type_filter
                )
                stats[rtype][trange] = self._count_stats(current, previous)
        return stats

    def generate_cache_rankings_by_region(
        self,
        ranking_types: List[str],
        time_ranges: List[str],
        limit: int,
    ) -> Dict[str, Dict]:
        return self._by_region(self.generate_cache_rankings, ranking_types, time_ranges, limit=limit)

    def generate_cache_ranking_stats_by_region(
        self,
        ranking_types: List[str],
        time_ranges: List[str],
    ) -> Dict[str, Dict]:
        return self._by_region(self.generate_cache_ranking_stats, ranking_types, time_ranges)

    def generate_cache_rankings_by_cache_type(
        self,
        ranking_types: List[str],
        time_ranges: List[str],
        limit: int,
    ) -> Dict[str, Dict]:
        """Generate cache rankings for all supported cache type filters."""
        rankings_by_cache_type = {}
        for cache_type_key, cache_type_id in CACHE_TYPE_FILTERS.items():
            rankings_by_cache_type[cache_type_key] = self.generate_cache_rankings(
                ranking_types,
                time_ranges,
                limit=limit,
                cache_type_filter=cache_type_id,
            )
        return rankings_by_cache_type

    def generate_cache_ranking_stats_by_cache_type(
        self,
        ranking_types: List[str],
        time_ranges: List[str],
    ) -> Dict[str, Dict]:
        """Generate cache ranking stats for all supported cache type filters."""
        stats_by_cache_type = {}
        for cache_type_key, cache_type_id in CACHE_TYPE_FILTERS.items():
            stats_by_cache_type[cache_type_key] = self.generate_cache_ranking_stats(
                ranking_types,
                time_ranges,
                cache_type_filter=cache_type_id,
            )
        return stats_by_cache_type

    def generate_cache_rankings_by_region_and_cache_type(
        self,
        ranking_types: List[str],
        time_ranges: List[str],
        limit: int,
        rankings_by_region: Dict[str, Dict],
        rankings_by_cache_type: Dict[str, Dict],
    ) -> Dict[str, Dict]:
        """Generate cache rankings for combined region and cache type filters."""
        rankings_by_region_and_cache_type = {
            "all": rankings_by_cache_type,
        }
        for region_key, country in REGION_COUNTRY_MAP.items():
            rankings_by_region_and_cache_type[region_key] = {
                "all": rankings_by_region[region_key],
            }
            for cache_type_key, cache_type_id in CACHE_TYPE_FILTERS.items():
                if cache_type_key == "all":
                    continue
                rankings_by_region_and_cache_type[region_key][cache_type_key] = self.generate_cache_rankings(
                    ranking_types,
                    time_ranges,
                    limit=limit,
                    country_filter=country,
                    cache_type_filter=cache_type_id,
                )
        return rankings_by_region_and_cache_type

    def generate_cache_ranking_stats_by_region_and_cache_type(
        self,
        ranking_types: List[str],
        time_ranges: List[str],
        ranking_stats_by_region: Dict[str, Dict],
        ranking_stats_by_cache_type: Dict[str, Dict],
    ) -> Dict[str, Dict]:
        """Generate cache ranking stats for combined region and cache type filters."""
        stats_by_region_and_cache_type = {
            "all": ranking_stats_by_cache_type,
        }
        for region_key, country in REGION_COUNTRY_MAP.items():
            stats_by_region_and_cache_type[region_key] = {
                "all": ranking_stats_by_region[region_key],
            }
            for cache_type_key, cache_type_id in CACHE_TYPE_FILTERS.items():
                if cache_type_key == "all":
                    continue
                stats_by_region_and_cache_type[region_key][cache_type_key] = self.generate_cache_ranking_stats(
                    ranking_types,
                    time_ranges,
                    country_filter=country,
                    cache_type_filter=cache_type_id,
                )
        return stats_by_region_and_cache_type

    def generate_cache_rankings_json(self) -> Dict:
        """Generate complete cache-rankings.json data."""
        logger.info("Generating cache-rankings.json...")

        ranking_types = ["logs", "favorites"]
        time_ranges = RANKING_TIME_RANGES
        rankings_by_region = self.generate_cache_rankings_by_region(
            ranking_types,
            time_ranges,
            limit=RANKING_LIMIT,
        )
        ranking_stats_by_region = self.generate_cache_ranking_stats_by_region(
            ranking_types,
            time_ranges,
        )
        rankings_by_cache_type = self.generate_cache_rankings_by_cache_type(
            ranking_types,
            time_ranges,
            limit=RANKING_LIMIT,
        )
        ranking_stats_by_cache_type = self.generate_cache_ranking_stats_by_cache_type(
            ranking_types,
            time_ranges,
        )
        rankings_by_region_and_cache_type = self.generate_cache_rankings_by_region_and_cache_type(
            ranking_types,
            time_ranges,
            limit=RANKING_LIMIT,
            rankings_by_region=rankings_by_region,
            rankings_by_cache_type=rankings_by_cache_type,
        )
        ranking_stats_by_region_and_cache_type = self.generate_cache_ranking_stats_by_region_and_cache_type(
            ranking_types,
            time_ranges,
            ranking_stats_by_region=ranking_stats_by_region,
            ranking_stats_by_cache_type=ranking_stats_by_cache_type,
        )

        return {
            "generatedAt": self.get_generated_at(),
            "rankings": rankings_by_region["all"],
            "rankingsByRegion": rankings_by_region,
            "rankingsByCacheType": rankings_by_cache_type,
            "rankingsByRegionAndCacheType": rankings_by_region_and_cache_type,
            "rankingStats": ranking_stats_by_region["all"],
            "rankingStatsByRegion": ranking_stats_by_region,
            "rankingStatsByCacheType": ranking_stats_by_cache_type,
            "rankingStatsByRegionAndCacheType": ranking_stats_by_region_and_cache_type,
        }
