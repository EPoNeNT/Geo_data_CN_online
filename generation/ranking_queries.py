"""Grouped SQL used by the report generator."""
from typing import Dict, List

from .constants import (
    ACTIVE_CACHE_JOIN,
    ACTIVE_CACHE_WHERE,
    CACHE_RANKING_ENTRY_FILTER,
    CITY_NAME_EXPR,
    CITY_NAME_WHERE,
    EVENT_CACHE_JOIN,
    EVENT_CACHE_WHERE,
    EXCLUDE_CACHE_JOIN,
    EXCLUDE_CACHE_WHERE,
    NEWBIE_REGISTRATION_FILTER,
    OWNER_USERNAME_FILTER,
    PREVIOUS_NEWBIE_REGISTRATION_FILTER,
    RANKING_LOG_TYPE_CONDITION,
)


class RankingQueryMixin:
    def _player_grouped_sql(
        self,
        ranking_type: str,
        time_range: str,
        previous: bool,
        is_city_ranking: bool,
    ) -> str:
        """Return one query covering all countries for a player ranking."""
        date_col = "c.placed_date" if ranking_type == "hides" else "l.visited"
        date_condition = self.generate_ranking_stats_date_condition(
            time_range,
            date_col,
            previous=previous,
        )
        cache_join_condition = self.generate_ranking_cache_condition(time_range, join_clause=True)
        cache_where_condition = self.generate_ranking_cache_condition(time_range, join_clause=False)

        if is_city_ranking:
            city_where = f"WHERE {CITY_NAME_WHERE}"
            city_group = f"GROUP BY {CITY_NAME_EXPR}, c.country"
        else:
            city_where = "WHERE"
            city_group = ""

        if ranking_type == "hides":
            if is_city_ranking:
                return f"""
                SELECT {CITY_NAME_EXPR} AS name, c.country AS subtitle, COUNT(*)::int AS score
                FROM caches c
                {city_where}
                  AND {date_condition}
                  AND {cache_where_condition}
                {city_group};
                """
            return f"""
            SELECT c.owner_username AS name, c.country AS country, COUNT(*)::int AS score
            FROM caches c
            WHERE {OWNER_USERNAME_FILTER}
              AND {date_condition}
              AND {cache_where_condition}
            GROUP BY c.owner_username, c.country;
            """

        if ranking_type == "finds":
            if is_city_ranking:
                return f"""
                SELECT {CITY_NAME_EXPR} AS name, c.country AS subtitle, COUNT(*)::int AS score
                FROM logs l
                JOIN caches c ON c.code = l.gc_code
                {city_where}
                  AND {date_condition}
                  AND {cache_join_condition}
                  AND {RANKING_LOG_TYPE_CONDITION}
                {city_group};
                """
            return f"""
            SELECT l.user_name AS name, c.country AS country,
                   COUNT(DISTINCT l.gc_code)::int AS score
            FROM logs l
            JOIN caches c ON c.code = l.gc_code
            WHERE l.user_name IS NOT NULL AND l.user_name <> ''
              AND {date_condition}
              AND {cache_join_condition}
              AND {RANKING_LOG_TYPE_CONDITION}
            GROUP BY l.user_name, c.country;
            """

        if ranking_type == "ftf":
            if is_city_ranking:
                raise ValueError("FTF ranking is only supported for player rankings")
            return f"""
            SELECT l.user_name AS name, c.country AS country, COUNT(*)::int AS score
            FROM logs l
            JOIN caches c ON c.code = l.gc_code
            WHERE l.user_name IS NOT NULL AND l.user_name <> ''
              AND l.is_ftf IS TRUE
              AND {date_condition}
              AND {cache_join_condition}
              AND {RANKING_LOG_TYPE_CONDITION}
            GROUP BY l.user_name, c.country;
            """

        if ranking_type not in ("favorites", "logs"):
            raise ValueError(f"Unknown ranking type: {ranking_type}")

        if is_city_ranking:
            favorite_join = (
                "AND l.favorite_point_used IS TRUE"
                if ranking_type == "favorites"
                else ""
            )
            return f"""
            SELECT {CITY_NAME_EXPR} AS name, c.country AS subtitle, COUNT(*)::int AS score
            FROM logs l
            JOIN caches c ON c.code = l.gc_code
            {city_where}
              {favorite_join}
              AND {date_condition}
              AND {cache_join_condition}
              AND {RANKING_LOG_TYPE_CONDITION}
            {city_group};
            """
        if ranking_type == "favorites":
            return f"""
            SELECT c.owner_username AS name, c.country AS country, COUNT(l.*)::int AS score
            FROM caches c
            JOIN logs l ON l.gc_code = c.code
            WHERE {OWNER_USERNAME_FILTER}
              AND l.favorite_point_used IS TRUE
              AND {date_condition}
              AND {cache_join_condition}
              AND {RANKING_LOG_TYPE_CONDITION}
            GROUP BY c.owner_username, c.country;
            """
        return f"""
        SELECT c.owner_username AS name, c.country AS country, COUNT(l.*)::int AS score
        FROM caches c
        JOIN logs l ON l.gc_code = c.code
        WHERE {OWNER_USERNAME_FILTER}
          AND l.user_name IS NOT NULL
          AND LOWER(l.user_name) <> LOWER(c.owner_username)
          AND {date_condition}
          AND {cache_join_condition}
          AND {RANKING_LOG_TYPE_CONDITION}
        GROUP BY c.owner_username, c.country;
        """

    def _cache_grouped_sql(
        self,
        ranking_type: str,
        time_range: str,
        previous: bool,
    ) -> str:
        """Return one query covering all countries and cache types."""
        date_condition = self.generate_ranking_stats_date_condition(
            time_range,
            "l.visited",
            previous=previous,
        )
        cache_condition = self.generate_ranking_cache_condition(time_range, join_clause=True)
        favorite_condition = (
            "AND l.favorite_point_used IS TRUE"
            if ranking_type == "favorites"
            else ""
        )
        return f"""
        SELECT
          c.code,
          c.name,
          c.owner_username AS owner,
          c.geocache_type AS geocache_type,
          c.country AS country,
          COUNT(l.*)::int AS score
        FROM caches c
        JOIN logs l ON l.gc_code = c.code
        WHERE {CACHE_RANKING_ENTRY_FILTER}
          {favorite_condition}
          AND {date_condition}
          AND {cache_condition}
          AND {RANKING_LOG_TYPE_CONDITION}
        GROUP BY c.code, c.name, c.owner_username, c.geocache_type, c.country;
        """

    def _newbie_grouped_sql(self, ranking_type: str, previous: bool) -> str:
        """Return one query covering all countries for a newbie ranking."""
        registration_filter = (
            PREVIOUS_NEWBIE_REGISTRATION_FILTER
            if previous
            else NEWBIE_REGISTRATION_FILTER
        )
        if ranking_type == "finds":
            return f"""
            SELECT l.user_name AS name, c.country AS country,
                   COUNT(DISTINCT l.gc_code)::int AS score
            FROM logs l
            JOIN caches c ON c.code = l.gc_code
            JOIN "user" u ON LOWER(u.user_name) = LOWER(TRIM(l.user_name))
            WHERE l.user_name IS NOT NULL AND l.user_name <> ''
              AND {registration_filter}
              AND {EXCLUDE_CACHE_JOIN}
              AND {RANKING_LOG_TYPE_CONDITION}
            GROUP BY l.user_name, c.country;
            """
        if ranking_type == "hides":
            return f"""
            SELECT c.owner_username AS name, c.country AS country, COUNT(*)::int AS score
            FROM caches c
            JOIN "user" u ON LOWER(u.user_name) = LOWER(TRIM(c.owner_username))
            WHERE {OWNER_USERNAME_FILTER}
              AND {registration_filter}
              AND {EXCLUDE_CACHE_WHERE}
            GROUP BY c.owner_username, c.country;
            """
        raise ValueError(f"Unknown newbie ranking type: {ranking_type}")

    def _event_grouped_sql(self, ranking_type: str, previous_year: bool) -> str:
        """Return one query covering all countries for an event ranking."""
        if ranking_type == "hosts":
            date_condition = (
                "AND c.placed_date < date_trunc('year', CURRENT_DATE)::date"
                if previous_year
                else ""
            )
            return f"""
            SELECT c.owner_username AS name, c.country AS country,
                   COUNT(DISTINCT c.code)::int AS score
            FROM caches c
            WHERE {OWNER_USERNAME_FILTER}
              AND {EVENT_CACHE_WHERE}
              {date_condition}
            GROUP BY c.owner_username, c.country;
            """
        if ranking_type == "participants":
            date_condition = (
                "AND l.visited < date_trunc('year', CURRENT_DATE)::date"
                if previous_year
                else ""
            )
            return f"""
            SELECT l.user_name AS name, c.country AS country,
                   COUNT(DISTINCT l.gc_code)::int AS score
            FROM logs l
            JOIN caches c ON c.code = l.gc_code
            WHERE l.user_name IS NOT NULL AND l.user_name <> ''
              AND l.log_type = 'Attended'
              AND l.log_type != 'deleted'
              AND {EVENT_CACHE_JOIN}
              {date_condition}
            GROUP BY l.user_name, c.country;
            """
        raise ValueError(f"Unknown event ranking type: {ranking_type}")

    def _grouped_rows(self, family: str, *key_parts) -> List[Dict]:
        """Load and cache grouped rows for a ranking family key."""
        key = (family,) + tuple(key_parts)
        if key not in self._grouped_cache:
            family_name = key[0]
            if family_name == "player":
                _, ranking_type, time_range, previous, is_city = key
                sql = self._player_grouped_sql(
                    ranking_type, time_range, previous, is_city
                )
            elif family_name == "cache":
                _, ranking_type, time_range, previous = key
                sql = self._cache_grouped_sql(ranking_type, time_range, previous)
            elif family_name == "newbie":
                _, ranking_type, previous = key
                sql = self._newbie_grouped_sql(ranking_type, previous)
            elif family_name == "event":
                _, ranking_type, previous_year = key
                sql = self._event_grouped_sql(ranking_type, previous_year)
            else:
                raise ValueError(f"Unknown grouped family: {family_name}")
            self._grouped_cache[key] = self.execute_query(sql)
        return self._grouped_cache[key]

    def generate_ranking_stats_date_condition(
        self,
        time_range: str,
        date_col: str,
        previous: bool = False,
    ) -> str:
        """Generate date condition for rankingStats counts."""
        if not previous:
            if time_range == "30d":
                return f"{date_col} >= CURRENT_DATE - INTERVAL '30 day'"
            if time_range == "ytd":
                return f"{date_col} >= date_trunc('year', CURRENT_DATE)::date"
            if time_range == "active":
                return "TRUE"
            if time_range == "all":
                return "TRUE"
            raise ValueError(f"Unknown time range: {time_range}")

        if time_range == "30d":
            return (
                f"{date_col} >= CURRENT_DATE - INTERVAL '60 day' "
                f"AND {date_col} < CURRENT_DATE - INTERVAL '30 day'"
            )
        if time_range == "ytd":
            return (
                f"{date_col} >= date_trunc('year', CURRENT_DATE - INTERVAL '1 year')::date "
                f"AND {date_col} < date_trunc('year', CURRENT_DATE)::date"
            )
        if time_range in {"active", "all"}:
            return f"{date_col} < date_trunc('year', CURRENT_DATE)::date"
        raise ValueError(f"Unknown time range: {time_range}")

    def generate_ranking_cache_condition(self, time_range: str, join_clause: bool = True) -> str:
        """Return cache scope filter for ranking time ranges."""
        if time_range in {"30d", "ytd", "active"}:
            return ACTIVE_CACHE_JOIN if join_clause else ACTIVE_CACHE_WHERE
        if time_range == "all":
            return EXCLUDE_CACHE_JOIN if join_clause else EXCLUDE_CACHE_WHERE
        raise ValueError(f"Unknown time range: {time_range}")
