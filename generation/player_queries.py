"""Individual player and city SQL builders retained for diagnostics."""
from typing import Optional

from .constants import (
    OWNER_USERNAME_FILTER,
    sql_literal,
)


class PlayerQueryMixin:
    def generate_ranking_count_query(
        self,
        ranking_type: str,
        time_range: str,
        previous: bool = False,
        country_filter: Optional[str] = None,
    ) -> str:
        """Generate player count query for rankingStats without leaderboard limits."""
        date_col = "c.placed_date" if ranking_type == "hides" else "l.visited"
        date_condition = self.generate_ranking_stats_date_condition(
            time_range,
            date_col,
            previous=previous,
        )
        cache_join_condition = self.generate_ranking_cache_condition(time_range, join_clause=True)
        cache_where_condition = self.generate_ranking_cache_condition(time_range, join_clause=False)
        country_condition = ""
        if country_filter:
            country_condition = f"AND c.country = {sql_literal(country_filter)}"

        if ranking_type == "finds":
            return f"""
            SELECT COUNT(*)::int AS player_count
            FROM (
              SELECT l.user_name AS name, COUNT(DISTINCT l.gc_code)::int AS score
              FROM logs l
              JOIN caches c ON c.code = l.gc_code
              WHERE l.user_name IS NOT NULL AND l.user_name <> ''
                AND {date_condition}
                AND {cache_join_condition}
                {country_condition}
                AND l.log_type != 'deleted'
              GROUP BY l.user_name
              HAVING COUNT(DISTINCT l.gc_code) > 0
            ) ranked;
            """

        if ranking_type == "ftf":
            return f"""
            SELECT COUNT(*)::int AS player_count
            FROM (
              SELECT l.user_name AS name, COUNT(*)::int AS score
              FROM logs l
              JOIN caches c ON c.code = l.gc_code
              WHERE l.user_name IS NOT NULL AND l.user_name <> ''
                AND l.is_ftf IS TRUE
                AND {date_condition}
                AND {cache_join_condition}
                {country_condition}
                AND l.log_type != 'deleted'
              GROUP BY l.user_name
              HAVING COUNT(*) > 0
            ) ranked;
            """

        if ranking_type == "hides":
            return f"""
            SELECT COUNT(*)::int AS player_count
            FROM (
              SELECT c.owner_username AS name, COUNT(*)::int AS score
              FROM caches c
              WHERE {OWNER_USERNAME_FILTER}
                AND {date_condition}
                AND {cache_where_condition}
                {country_condition}
              GROUP BY c.owner_username
              HAVING COUNT(*) > 0
            ) ranked;
            """

        if ranking_type == "logs":
            return f"""
            SELECT COUNT(*)::int AS player_count
            FROM (
              SELECT c.owner_username AS name, COUNT(l.*)::int AS score
              FROM caches c
              JOIN logs l ON l.gc_code = c.code
              WHERE {OWNER_USERNAME_FILTER}
                AND l.user_name IS NOT NULL
                AND LOWER(l.user_name) <> LOWER(c.owner_username)
                AND {date_condition}
                AND {cache_join_condition}
                {country_condition}
                AND l.log_type != 'deleted'
              GROUP BY c.owner_username
              HAVING COUNT(l.*) > 0
            ) ranked;
            """

        if ranking_type == "favorites":
            return f"""
            SELECT COUNT(*)::int AS player_count
            FROM (
              SELECT c.owner_username AS name, COUNT(l.*)::int AS score
              FROM caches c
              JOIN logs l ON l.gc_code = c.code
              WHERE {OWNER_USERNAME_FILTER}
                AND l.favorite_point_used IS TRUE
                AND {date_condition}
                AND {cache_join_condition}
                {country_condition}
                AND l.log_type != 'deleted'
              GROUP BY c.owner_username
              HAVING COUNT(l.*) > 0
            ) ranked;
            """

        raise ValueError(f"Unknown ranking type: {ranking_type}")

    def generate_ranking_query(
        self,
        ranking_type: str,
        time_range: str,
        is_city_ranking: bool = False,
        limit: int = 30,
        country_filter: Optional[str] = None,
    ) -> str:
        """Generate SQL query for rankings based on type and time range."""
        cache_join_condition = self.generate_ranking_cache_condition(time_range, join_clause=True)
        cache_where_condition = self.generate_ranking_cache_condition(time_range, join_clause=False)
        placed_date_condition = self.generate_ranking_stats_date_condition(time_range, "c.placed_date")
        visited_date_condition = self.generate_ranking_stats_date_condition(time_range, "l.visited")

        country_condition = ""
        if country_filter:
            country_condition = f"AND c.country = {sql_literal(country_filter)}"

        if ranking_type == "hides":
            if is_city_ranking:
                return f"""
                SELECT name, subtitle, COUNT(*)::int AS score
                FROM (
                  SELECT
                    COALESCE(NULLIF(TRIM(c.city), ''), c.country) AS name,
                    c.country AS subtitle
                  FROM caches c
                  WHERE COALESCE(NULLIF(TRIM(c.city), ''), c.country) IS NOT NULL
                    AND {placed_date_condition}
                    AND {cache_where_condition}
                    {country_condition}
                ) AS sub
                GROUP BY name, subtitle
                ORDER BY score DESC, name ASC
                LIMIT {limit};
                """
            else:
                return f"""
                SELECT owner_username AS name, COUNT(*)::int AS score
                FROM caches c
                WHERE {OWNER_USERNAME_FILTER}
                  AND {placed_date_condition}
                  AND {cache_where_condition}
                  {country_condition}
                GROUP BY c.owner_username
                ORDER BY score DESC, c.owner_username ASC
                LIMIT {limit};
                """

        elif ranking_type == "finds":
            if is_city_ranking:
                return f"""
                SELECT name, subtitle, COUNT(*)::int AS score
                FROM (
                  SELECT
                    COALESCE(NULLIF(TRIM(c.city), ''), c.country) AS name,
                    c.country AS subtitle
                  FROM logs l
                  JOIN caches c ON c.code = l.gc_code
                  WHERE COALESCE(NULLIF(TRIM(c.city), ''), c.country) IS NOT NULL
                    AND {visited_date_condition}
                    AND {cache_join_condition}
                    {country_condition}
                    AND l.log_type != 'deleted'
                ) AS sub
                GROUP BY name, subtitle
                ORDER BY score DESC, name ASC
                LIMIT {limit};
                """
            else:
                return f"""
                SELECT user_name AS name, COUNT(DISTINCT gc_code)::int AS score
                FROM logs l
                JOIN caches c ON c.code = l.gc_code
                WHERE l.user_name IS NOT NULL AND l.user_name <> ''
                  AND {visited_date_condition}
                  AND {cache_join_condition}
                  {country_condition}
                  AND l.log_type != 'deleted'
                GROUP BY l.user_name
                ORDER BY score DESC, l.user_name ASC
                LIMIT {limit};
                """

        elif ranking_type == "ftf":
            if is_city_ranking:
                raise ValueError("FTF ranking is only supported for player rankings")

            return f"""
            SELECT l.user_name AS name, COUNT(*)::int AS score
            FROM logs l
            JOIN caches c ON c.code = l.gc_code
            WHERE l.user_name IS NOT NULL AND l.user_name <> ''
              AND l.is_ftf IS TRUE
              AND {visited_date_condition}
              AND {cache_join_condition}
              {country_condition}
              AND l.log_type != 'deleted'
            GROUP BY l.user_name
            ORDER BY score DESC, l.user_name ASC
            LIMIT {limit};
            """

        elif ranking_type == "favorites":
            if is_city_ranking:
                return f"""
                SELECT name, subtitle, COUNT(*)::int AS score
                FROM (
                  SELECT
                    COALESCE(NULLIF(TRIM(c.city), ''), c.country) AS name,
                    c.country AS subtitle
                  FROM logs l
                  JOIN caches c ON c.code = l.gc_code
                  WHERE COALESCE(NULLIF(TRIM(c.city), ''), c.country) IS NOT NULL
                    AND l.favorite_point_used IS TRUE
                    AND {visited_date_condition}
                    AND {cache_join_condition}
                    {country_condition}
                    AND l.log_type != 'deleted'
                ) AS sub
                GROUP BY name, subtitle
                ORDER BY score DESC, name ASC
                LIMIT {limit};
                """
            else:
                return f"""
                SELECT c.owner_username AS name, COUNT(l.*)::int AS score
                FROM caches c
                JOIN logs l ON l.gc_code = c.code
                WHERE {OWNER_USERNAME_FILTER}
                  AND l.favorite_point_used IS TRUE
                  AND {visited_date_condition}
                  AND {cache_join_condition}
                  {country_condition}
                  AND l.log_type != 'deleted'
                GROUP BY c.owner_username
                ORDER BY score DESC, c.owner_username ASC
                LIMIT {limit};
                """

        elif ranking_type == "logs":
            if is_city_ranking:
                return f"""
                SELECT name, subtitle, COUNT(*)::int AS score
                FROM (
                  SELECT
                    COALESCE(NULLIF(TRIM(c.city), ''), c.country) AS name,
                    c.country AS subtitle
                  FROM logs l
                  JOIN caches c ON c.code = l.gc_code
                  WHERE COALESCE(NULLIF(TRIM(c.city), ''), c.country) IS NOT NULL
                    AND {visited_date_condition}
                    AND {cache_join_condition}
                  {country_condition}
                    AND l.log_type != 'deleted'
                ) AS sub
                GROUP BY name, subtitle
                ORDER BY score DESC, name ASC
                LIMIT {limit};
                """
            else:
                return f"""
                SELECT
                  c.owner_username AS name,
                  COUNT(l.*)::int AS score
                FROM caches c
                JOIN logs l ON l.gc_code = c.code
                WHERE {OWNER_USERNAME_FILTER}
                  AND l.user_name IS NOT NULL
                  AND LOWER(l.user_name) <> LOWER(c.owner_username)
                  AND {visited_date_condition}
                  AND {cache_join_condition}
                  {country_condition}
                  AND l.log_type != 'deleted'
                GROUP BY c.owner_username
                ORDER BY score DESC, c.owner_username ASC
                LIMIT {limit};
                """

        raise ValueError(f"Unknown ranking type: {ranking_type}")

    def generate_previous_period_query(
        self,
        ranking_type: str,
        time_range: str,
        is_city_ranking: bool = False,
        limit: int = 999999,
        country_filter: Optional[str] = None,
    ) -> str:
        """Generate SQL query for previous period (for trend calculation).

        Previous period definitions:
        - 30d: Previous 30-60 days
        - ytd: Previous full calendar year
        - active: Same as all, but still using the active-cache scope
        - all: All time up to end of last year (Dec 31)
        """
        date_col = "c.placed_date" if ranking_type == "hides" else "l.visited"
        date_condition = self.generate_ranking_stats_date_condition(
            time_range,
            date_col,
            previous=True,
        )
        date_filter = f"AND {date_condition}"
        cache_join_condition = self.generate_ranking_cache_condition(time_range, join_clause=True)
        cache_where_condition = self.generate_ranking_cache_condition(time_range, join_clause=False)

        country_condition = ""
        if country_filter:
            country_condition = f"AND c.country = {sql_literal(country_filter)}"

        # Reuse the same query structure but with previous period filter
        if ranking_type == "hides":
            if is_city_ranking:
                return f"""
                SELECT name, subtitle, COUNT(*)::int AS score
                FROM (
                  SELECT
                    COALESCE(NULLIF(TRIM(c.city), ''), c.country) AS name,
                    c.country AS subtitle
                  FROM caches c
                  WHERE COALESCE(NULLIF(TRIM(c.city), ''), c.country) IS NOT NULL
                    {date_filter}
                    AND {cache_where_condition}
                    {country_condition}
                ) AS sub
                GROUP BY name, subtitle
                ORDER BY score DESC, name ASC
                LIMIT {limit};
                """
            else:
                return f"""
                SELECT owner_username AS name, COUNT(*)::int AS score
                FROM caches c
                WHERE {OWNER_USERNAME_FILTER}
                  {date_filter}
                  AND {cache_where_condition}
                  {country_condition}
                GROUP BY c.owner_username
                ORDER BY score DESC, c.owner_username ASC
                LIMIT {limit};
                """

        elif ranking_type == "finds":
            if is_city_ranking:
                return f"""
                SELECT name, subtitle, COUNT(*)::int AS score
                FROM (
                  SELECT
                    COALESCE(NULLIF(TRIM(c.city), ''), c.country) AS name,
                    c.country AS subtitle
                  FROM logs l
                  JOIN caches c ON c.code = l.gc_code
                  WHERE COALESCE(NULLIF(TRIM(c.city), ''), c.country) IS NOT NULL
                    {date_filter}
                    AND {cache_join_condition}
                    {country_condition}
                    AND l.log_type != 'deleted'
                ) AS sub
                GROUP BY name, subtitle
                ORDER BY score DESC, name ASC
                LIMIT {limit};
                """
            else:
                return f"""
                SELECT user_name AS name, COUNT(DISTINCT gc_code)::int AS score
                FROM logs l
                JOIN caches c ON c.code = l.gc_code
                WHERE l.user_name IS NOT NULL AND l.user_name <> ''
                  {date_filter}
                  AND {cache_join_condition}
                  {country_condition}
                  AND l.log_type != 'deleted'
                GROUP BY l.user_name
                ORDER BY score DESC, l.user_name ASC
                LIMIT {limit};
                """

        elif ranking_type == "ftf":
            if is_city_ranking:
                raise ValueError("FTF ranking is only supported for player rankings")

            return f"""
            SELECT l.user_name AS name, COUNT(*)::int AS score
            FROM logs l
            JOIN caches c ON c.code = l.gc_code
            WHERE l.user_name IS NOT NULL AND l.user_name <> ''
              AND l.is_ftf IS TRUE
              {date_filter}
              AND {cache_join_condition}
              {country_condition}
              AND l.log_type != 'deleted'
            GROUP BY l.user_name
            ORDER BY score DESC, l.user_name ASC
            LIMIT {limit};
            """

        elif ranking_type == "favorites":
            if is_city_ranking:
                return f"""
                SELECT name, subtitle, COUNT(*)::int AS score
                FROM (
                  SELECT
                    COALESCE(NULLIF(TRIM(c.city), ''), c.country) AS name,
                    c.country AS subtitle
                  FROM logs l
                  JOIN caches c ON c.code = l.gc_code
                  WHERE COALESCE(NULLIF(TRIM(c.city), ''), c.country) IS NOT NULL
                    AND l.favorite_point_used IS TRUE
                    {date_filter}
                    AND {cache_join_condition}
                    {country_condition}
                    AND l.log_type != 'deleted'
                ) AS sub
                GROUP BY name, subtitle
                ORDER BY score DESC, name ASC
                LIMIT {limit};
                """
            else:
                return f"""
                SELECT c.owner_username AS name, COUNT(l.*)::int AS score
                FROM caches c
                JOIN logs l ON l.gc_code = c.code
                WHERE {OWNER_USERNAME_FILTER}
                  AND l.favorite_point_used IS TRUE
                  {date_filter}
                  AND {cache_join_condition}
                  {country_condition}
                  AND l.log_type != 'deleted'
                GROUP BY c.owner_username
                ORDER BY score DESC, c.owner_username ASC
                LIMIT {limit};
                """

        elif ranking_type == "logs":
            if is_city_ranking:
                return f"""
                SELECT name, subtitle, COUNT(*)::int AS score
                FROM (
                  SELECT
                    COALESCE(NULLIF(TRIM(c.city), ''), c.country) AS name,
                    c.country AS subtitle
                  FROM logs l
                  JOIN caches c ON c.code = l.gc_code
                  WHERE COALESCE(NULLIF(TRIM(c.city), ''), c.country) IS NOT NULL
                    {date_filter}
                    AND {cache_join_condition}
                    {country_condition}
                    AND l.log_type != 'deleted'
                ) AS sub
                GROUP BY name, subtitle
                ORDER BY score DESC, name ASC
                LIMIT {limit};
                """
            else:
                return f"""
                SELECT
                  c.owner_username AS name,
                  COUNT(l.*)::int AS score
                FROM caches c
                JOIN logs l ON l.gc_code = c.code
                WHERE {OWNER_USERNAME_FILTER}
                  AND l.user_name IS NOT NULL
                  AND LOWER(l.user_name) <> LOWER(c.owner_username)
                  {date_filter}
                  AND {cache_join_condition}
                  {country_condition}
                  AND l.log_type != 'deleted'
                GROUP BY c.owner_username
                ORDER BY score DESC, c.owner_username ASC
                LIMIT {limit};
                """

        raise ValueError(f"Unknown ranking type: {ranking_type}")
