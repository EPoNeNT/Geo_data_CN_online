"""Player, newcomer, event and community statistics."""
import logging
from typing import Dict, List, Optional

from .constants import (
    EVENT_CACHE_JOIN,
    EVENT_CACHE_WHERE,
    EVENT_RANKING_TYPES,
    EXCLUDE_CACHE_JOIN,
    EXCLUDE_CACHE_WHERE,
    NEWBIE_RANKING_TYPES,
    NEWBIE_REGISTRATION_FILTER,
    OWNER_USERNAME_FILTER,
    PREVIOUS_NEWBIE_REGISTRATION_FILTER,
    RANKING_LIMIT,
    RANKING_TIME_RANGES,
    sql_literal,
)

logger = logging.getLogger(__name__)


class PlayerRankingMixin:
    def _player_rows(
        self,
        ranking_type: str,
        time_range: str,
        previous: bool,
        is_city_ranking: bool,
        country_filter: Optional[str],
    ) -> List[Dict]:
        rows = self._grouped_rows(
            "player", ranking_type, time_range, previous, is_city_ranking
        )
        rows = self._partition_rows(rows, country_filter)
        if country_filter is None and not is_city_ranking:
            rows = self._merge_all_rows(rows)
        return rows

    def _newbie_rows(
        self, ranking_type: str, previous: bool, country_filter: Optional[str]
    ) -> List[Dict]:
        rows = self._grouped_rows("newbie", ranking_type, previous)
        rows = self._partition_rows(rows, country_filter)
        if country_filter is None:
            rows = self._merge_all_rows(rows)
        return rows

    def _event_rows(
        self, ranking_type: str, previous_year: bool, country_filter: Optional[str]
    ) -> List[Dict]:
        rows = self._grouped_rows("event", ranking_type, previous_year)
        rows = self._partition_rows(rows, country_filter)
        if country_filter is None:
            rows = self._merge_all_rows(rows)
        return rows

    def generate_rankings(
        self,
        ranking_types: List[str],
        time_ranges: List[str],
        is_city_ranking: bool = False,
        limit: int = 30,
        country_filter: Optional[str] = None,
    ) -> Dict:
        """Generate player or city boards, using the same ordering for both periods."""
        def load(kind, period, previous):
            return self._player_rows(kind, period, previous, is_city_ranking, country_filter)

        return self._period_rankings(ranking_types, time_ranges, load, limit, city=is_city_ranking)

    def generate_ranking_stats(
        self,
        ranking_types: List[str],
        time_ranges: List[str],
        country_filter: Optional[str] = None,
    ) -> Dict:
        """Generate player counts and growth percentages for each ranking filter."""
        stats = {}

        for rtype in ranking_types:
            stats[rtype] = {}
            for trange in time_ranges:
                current = self._player_rows(
                    rtype, trange, False, False, country_filter
                )
                previous = self._player_rows(
                    rtype, trange, True, False, country_filter
                )
                stats[rtype][trange] = self._count_stats(current, previous, empty_growth=0)
        return stats

    def generate_rankings_by_region(
        self,
        ranking_types: List[str],
        time_ranges: List[str],
        limit: int,
    ) -> Dict[str, Dict]:
        return self._by_region(self.generate_rankings, ranking_types, time_ranges, limit=limit)

    def generate_ranking_stats_by_region(
        self,
        ranking_types: List[str],
        time_ranges: List[str],
    ) -> Dict[str, Dict]:
        return self._by_region(self.generate_ranking_stats, ranking_types, time_ranges)

    def generate_newbie_ranking_query(
        self,
        ranking_type: str,
        limit: int = RANKING_LIMIT,
        country_filter: Optional[str] = None,
    ) -> str:
        """Generate SQL query for no-time-range newbie rankings."""
        country_condition = ""
        if country_filter:
            country_condition = f"AND c.country = {sql_literal(country_filter)}"

        if ranking_type == "finds":
            return f"""
            SELECT l.user_name AS name, COUNT(DISTINCT l.gc_code)::int AS score
            FROM logs l
            JOIN caches c ON c.code = l.gc_code
            JOIN "user" u ON LOWER(u.user_name) = LOWER(TRIM(l.user_name))
            WHERE l.user_name IS NOT NULL AND l.user_name <> ''
              AND {NEWBIE_REGISTRATION_FILTER}
              AND {EXCLUDE_CACHE_JOIN}
              {country_condition}
              AND l.log_type != 'deleted'
            GROUP BY l.user_name
            ORDER BY score DESC, l.user_name ASC
            LIMIT {limit};
            """

        if ranking_type == "hides":
            return f"""
            SELECT c.owner_username AS name, COUNT(*)::int AS score
            FROM caches c
            JOIN "user" u ON LOWER(u.user_name) = LOWER(TRIM(c.owner_username))
            WHERE {OWNER_USERNAME_FILTER}
              AND {NEWBIE_REGISTRATION_FILTER}
              AND {EXCLUDE_CACHE_WHERE}
              {country_condition}
            GROUP BY c.owner_username
            ORDER BY score DESC, c.owner_username ASC
            LIMIT {limit};
            """

        raise ValueError(f"Unknown newbie ranking type: {ranking_type}")

    def generate_newbie_ranking_count_query(
        self,
        ranking_type: str,
        country_filter: Optional[str] = None,
        previous: bool = False,
    ) -> str:
        """Generate player count query for newbie ranking stats."""
        country_condition = ""
        if country_filter:
            country_condition = f"AND c.country = {sql_literal(country_filter)}"
        registration_filter = (
            PREVIOUS_NEWBIE_REGISTRATION_FILTER
            if previous
            else NEWBIE_REGISTRATION_FILTER
        )

        if ranking_type == "finds":
            return f"""
            SELECT COUNT(*)::int AS player_count
            FROM (
              SELECT l.user_name AS name, COUNT(DISTINCT l.gc_code)::int AS score
              FROM logs l
              JOIN caches c ON c.code = l.gc_code
              JOIN "user" u ON LOWER(u.user_name) = LOWER(TRIM(l.user_name))
              WHERE l.user_name IS NOT NULL AND l.user_name <> ''
                AND {registration_filter}
                AND {EXCLUDE_CACHE_JOIN}
                {country_condition}
                AND l.log_type != 'deleted'
              GROUP BY l.user_name
              HAVING COUNT(DISTINCT l.gc_code) > 0
            ) ranked;
            """

        if ranking_type == "hides":
            return f"""
            SELECT COUNT(*)::int AS player_count
            FROM (
              SELECT c.owner_username AS name, COUNT(*)::int AS score
              FROM caches c
              JOIN "user" u ON LOWER(u.user_name) = LOWER(TRIM(c.owner_username))
              WHERE {OWNER_USERNAME_FILTER}
                AND {registration_filter}
                AND {EXCLUDE_CACHE_WHERE}
                {country_condition}
              GROUP BY c.owner_username
              HAVING COUNT(*) > 0
            ) ranked;
            """

        raise ValueError(f"Unknown newbie ranking type: {ranking_type}")

    def generate_newbie_rankings(
        self,
        limit: int = RANKING_LIMIT,
        country_filter: Optional[str] = None,
    ) -> Dict:
        rankings = {}
        for kind in NEWBIE_RANKING_TYPES:
            rows = self._newbie_rows(kind, False, country_filter)
            rankings[kind] = self._format_board(self._candidates(rows, limit), limit, None)
        return rankings

    def generate_newbie_ranking_stats(
        self,
        country_filter: Optional[str] = None,
    ) -> Dict:
        return {
            kind: self._count_stats(
                self._newbie_rows(kind, False, country_filter),
                self._newbie_rows(kind, True, country_filter),
            )
            for kind in NEWBIE_RANKING_TYPES
        }

    def generate_newbie_rankings_by_region(self, limit: int = RANKING_LIMIT) -> Dict[str, Dict]:
        return self._by_region(self.generate_newbie_rankings, limit=limit)

    def generate_newbie_ranking_stats_by_region(self) -> Dict[str, Dict]:
        return self._by_region(self.generate_newbie_ranking_stats)

    def generate_event_ranking_query(
        self,
        ranking_type: str,
        limit: int = RANKING_LIMIT,
        country_filter: Optional[str] = None,
        previous_year: bool = False,
        previous_year_window: bool = False,
    ) -> str:
        """Generate SQL query for event rankings."""
        country_condition = ""
        if country_filter:
            country_condition = f"AND c.country = {sql_literal(country_filter)}"

        if ranking_type == "hosts":
            date_condition = ""
            if previous_year_window:
                date_condition = (
                    "AND c.placed_date >= date_trunc('year', CURRENT_DATE - INTERVAL '1 year')::date "
                    "AND c.placed_date < date_trunc('year', CURRENT_DATE)::date"
                )
            elif previous_year:
                date_condition = (
                    "AND c.placed_date < date_trunc('year', CURRENT_DATE)::date"
                )
            return f"""
            SELECT c.owner_username AS name, COUNT(DISTINCT c.code)::int AS score
            FROM caches c
            WHERE {OWNER_USERNAME_FILTER}
              AND {EVENT_CACHE_WHERE}
              {country_condition}
              {date_condition}
            GROUP BY c.owner_username
            ORDER BY score DESC, c.owner_username ASC
            LIMIT {limit};
            """

        if ranking_type == "participants":
            date_condition = ""
            if previous_year_window:
                date_condition = (
                    "AND l.visited >= date_trunc('year', CURRENT_DATE - INTERVAL '1 year')::date "
                    "AND l.visited < date_trunc('year', CURRENT_DATE)::date"
                )
            elif previous_year:
                date_condition = (
                    "AND l.visited < date_trunc('year', CURRENT_DATE)::date"
                )
            return f"""
            SELECT l.user_name AS name, COUNT(DISTINCT l.gc_code)::int AS score
            FROM logs l
            JOIN caches c ON c.code = l.gc_code
            WHERE l.user_name IS NOT NULL AND l.user_name <> ''
              AND l.log_type = 'Attended'
              AND l.log_type != 'deleted'
              AND {EVENT_CACHE_JOIN}
              {country_condition}
              {date_condition}
            GROUP BY l.user_name
            ORDER BY score DESC, l.user_name ASC
            LIMIT {limit};
            """

        raise ValueError(f"Unknown event ranking type: {ranking_type}")

    def generate_event_ranking_count_query(
        self,
        ranking_type: str,
        country_filter: Optional[str] = None,
        previous_year: bool = False,
        previous_year_window: bool = False,
    ) -> str:
        """Generate player count query for event ranking stats."""
        ranking_query = self.generate_event_ranking_query(
            ranking_type,
            limit=999999,
            country_filter=country_filter,
            previous_year=previous_year,
            previous_year_window=previous_year_window,
        ).rstrip().rstrip(";")
        return f"""
        SELECT COUNT(*)::int AS player_count
        FROM (
          {ranking_query}
        ) ranked
        WHERE score > 0;
        """

    def generate_event_rankings(
        self,
        limit: int = RANKING_LIMIT,
        country_filter: Optional[str] = None,
    ) -> Dict:
        rankings = {}
        for kind in EVENT_RANKING_TYPES:
            current = self._event_rows(kind, False, country_filter)
            previous = self._event_rows(kind, True, country_filter)
            ranks = self.build_rank_lookup(self._score_filtered(self._sort_rows(previous)))
            rankings[kind] = self._format_board(self._candidates(current, limit), limit, ranks)
        return rankings

    def generate_event_ranking_stats(
        self,
        country_filter: Optional[str] = None,
    ) -> Dict:
        return {
            kind: self._count_stats(
                self._event_rows(kind, False, country_filter),
                self._event_rows(kind, True, country_filter),
            )
            for kind in EVENT_RANKING_TYPES
        }

    def generate_event_rankings_by_region(self, limit: int = RANKING_LIMIT) -> Dict[str, Dict]:
        return self._by_region(self.generate_event_rankings, limit=limit)

    def generate_event_ranking_stats_by_region(self) -> Dict[str, Dict]:
        return self._by_region(self.generate_event_ranking_stats)

    def generate_community_stats(self) -> Dict:
        """Generate community statistics."""
        # Active players (last 30 days)
        active_query = f"""
        SELECT COUNT(DISTINCT l.user_name)::int AS count
        FROM logs l
        JOIN caches c ON c.code = l.gc_code
        WHERE l.visited::date >= CURRENT_DATE - INTERVAL '30 day'
          AND l.log_type != 'deleted'
          AND {EXCLUDE_CACHE_JOIN};
        """
        active_result = self.execute_query(active_query)
        active_players = active_result[0]["count"] if active_result else 0

        # Previous month active players
        prev_active_query = f"""
        SELECT COUNT(DISTINCT l.user_name)::int AS count
        FROM logs l
        JOIN caches c ON c.code = l.gc_code
        WHERE l.visited::date >= CURRENT_DATE - INTERVAL '60 day'
          AND l.visited::date < CURRENT_DATE - INTERVAL '30 day'
          AND l.log_type != 'deleted'
          AND {EXCLUDE_CACHE_JOIN};
        """
        prev_active_result = self.execute_query(prev_active_query)
        prev_active_players = prev_active_result[0]["count"] if prev_active_result else 0

        # Growth calculation
        growth_pct = 0
        if prev_active_players > 0:
            growth_pct = round((active_players - prev_active_players) / prev_active_players * 100, 1)

        # Total caches
        total_query = f"SELECT COUNT(*)::int AS count FROM caches c WHERE {EXCLUDE_CACHE_WHERE};"
        total_result = self.execute_query(total_query)
        total_caches = total_result[0]["count"] if total_result else 0

        # Found cache coverage
        found_query = f"""
        SELECT COUNT(DISTINCT l.gc_code)::int AS total_found
        FROM logs l
        JOIN caches c ON c.code = l.gc_code
        WHERE l.log_type != 'deleted'
          AND {EXCLUDE_CACHE_JOIN};
        """
        found_result = self.execute_query(found_query)
        total_found = found_result[0]["total_found"] if found_result else 0

        coverage_pct = 0
        if total_caches > 0:
            coverage_pct = round(total_found / total_caches * 100, 1)

        return {
            "activePlayers": active_players,
            "activePlayersGrowthPct": growth_pct,
            "totalCaches": total_caches,
            "foundCacheCoveragePct": coverage_pct,
        }

    def generate_player_rankings_json(self) -> Dict:
        """Generate complete player-rankings.json data."""
        logger.info("Generating player-rankings.json...")

        ranking_types = ["finds", "ftf", "hides", "logs", "favorites"]
        time_ranges = RANKING_TIME_RANGES
        rankings_by_region = self.generate_rankings_by_region(
            ranking_types,
            time_ranges,
            limit=RANKING_LIMIT,
        )
        ranking_stats_by_region = self.generate_ranking_stats_by_region(
            ranking_types,
            time_ranges,
        )
        newbie_rankings_by_region = self.generate_newbie_rankings_by_region(limit=RANKING_LIMIT)
        newbie_ranking_stats_by_region = self.generate_newbie_ranking_stats_by_region()
        event_rankings_by_region = self.generate_event_rankings_by_region(limit=RANKING_LIMIT)
        event_ranking_stats_by_region = self.generate_event_ranking_stats_by_region()
        community_stats = self.generate_community_stats()
        self.add_avatar_urls_to_rankings_by_region(rankings_by_region)
        self.add_avatar_urls_to_newbie_rankings_by_region(newbie_rankings_by_region)
        self.add_avatar_urls_to_event_rankings_by_region(event_rankings_by_region)
        rankings = rankings_by_region["all"]
        ranking_stats = ranking_stats_by_region["all"]
        newbie_rankings = newbie_rankings_by_region["all"]
        newbie_ranking_stats = newbie_ranking_stats_by_region["all"]
        event_rankings = event_rankings_by_region["all"]
        event_ranking_stats = event_ranking_stats_by_region["all"]

        return {
            "generatedAt": self.get_generated_at(),
            "rankings": rankings,
            "rankingsByRegion": rankings_by_region,
            "newbieRankings": newbie_rankings,
            "newbieRankingsByRegion": newbie_rankings_by_region,
            "eventRankings": event_rankings,
            "eventRankingsByRegion": event_rankings_by_region,
            "rankingStats": ranking_stats,
            "rankingStatsByRegion": ranking_stats_by_region,
            "newbieRankingStats": newbie_ranking_stats,
            "newbieRankingStatsByRegion": newbie_ranking_stats_by_region,
            "eventRankingStats": event_ranking_stats,
            "eventRankingStatsByRegion": event_ranking_stats_by_region,
            "communityStats": community_stats,
        }
