"""City trends, subtitles and detail tables."""
import json
import logging
from typing import Dict, Optional, Tuple

from .constants import (
    ACTIVE_CACHE_WHERE,
    CHINA_CITIES_FILE,
    CITY_NAME_EXPR,
    CITY_RANKING_LIMIT,
    COUNTRY_SUBTITLE_MAP,
    DIRECT_ADMIN_CITY_SUBTITLES,
    DT_VALUES,
    EXCLUDE_CACHE_WHERE,
    PROVINCE_PREFIX_MAP,
    RANKING_TIME_RANGES,
    sql_literal,
)

logger = logging.getLogger(__name__)


CITY_PROVINCE_MAP: Optional[Dict[str, str]] = None


def load_city_province_map() -> Dict[str, str]:
    """Load China city-to-province mapping from the bundled city boundary file."""
    global CITY_PROVINCE_MAP
    if CITY_PROVINCE_MAP is not None:
        return CITY_PROVINCE_MAP

    city_provinces: Dict[str, str] = {}
    try:
        with open(CHINA_CITIES_FILE, "r", encoding="utf-8") as f:
            features = json.load(f).get("features", [])
    except Exception as e:
        logger.warning(f"Failed to load China city province map: {e}")
        CITY_PROVINCE_MAP = city_provinces
        return CITY_PROVINCE_MAP

    for feature in features:
        city_id = str(feature.get("id", ""))
        province_name = PROVINCE_PREFIX_MAP.get(city_id[:2])
        city_name = feature.get("properties", {}).get("name")
        if city_name and province_name:
            city_provinces[str(city_name)] = province_name

    city_provinces.update(DIRECT_ADMIN_CITY_SUBTITLES)
    CITY_PROVINCE_MAP = city_provinces
    return CITY_PROVINCE_MAP


class CityRankingMixin:
    def format_city_subtitle(self, city_name: str, country_or_region: Optional[str]) -> str:
        """Format city ranking subtitle as province or Chinese region name."""
        if country_or_region in {"Taiwan", "台湾"}:
            return "台湾"
        if country_or_region in {"Hong Kong", "香港"}:
            return "香港"
        if country_or_region in {"Macao", "澳门"}:
            return "澳门"
        if country_or_region == "China":
            return load_city_province_map().get(city_name, "中国")
        if country_or_region and country_or_region != "None":
            return COUNTRY_SUBTITLE_MAP.get(country_or_region, country_or_region)
        return load_city_province_map().get(city_name, "")

    def generate_cache_trend(self, city_filter: Optional[str] = None) -> Dict:
        """Generate cache trend data with monthly (10 months) and yearly (10 years) views."""

        # Build WHERE clause for city filter
        where_clause = f"WHERE {EXCLUDE_CACHE_WHERE}"
        if city_filter:
            # City filter: match city or country
            where_clause += f" AND COALESCE(NULLIF(TRIM(c.city), ''), c.country) = {sql_literal(city_filter)}"

        # Generate monthly data (last 10 months including current month)
        monthly_query = f"""
        WITH months AS (
          SELECT generate_series(
            date_trunc('month', CURRENT_DATE - INTERVAL '9 month'),
            date_trunc('month', CURRENT_DATE),
            INTERVAL '1 month'
          ) AS month_start
        ),
        counts AS (
          SELECT date_trunc('month', c.placed_date)::date AS month,
                 COUNT(*) FILTER (WHERE c.cache_status != 2)::int AS count,
                 COUNT(*) FILTER (WHERE c.cache_status = 2)::int AS archived
          FROM caches c
          {where_clause}
            AND c.placed_date IS NOT NULL
            AND c.placed_date >= date_trunc('month', CURRENT_DATE - INTERVAL '9 month')
          GROUP BY 1
        )
        SELECT TO_CHAR(months.month_start, 'YYYY-MM') AS label,
               COALESCE(counts.count, 0)::int AS count,
               COALESCE(counts.archived, 0)::int AS archived
        FROM months
        LEFT JOIN counts ON counts.month = months.month_start::date
        ORDER BY months.month_start;
        """

        monthly_results = self.execute_query(monthly_query)
        monthly = [
            {
                "label": row["label"],
                "count": row["count"] or 0,
                "archived": row["archived"] or 0,
            }
            for row in monthly_results
        ]

        # Generate yearly data (last 10 years including current year)
        yearly_query = f"""
        WITH years AS (
          SELECT generate_series(
            EXTRACT(YEAR FROM CURRENT_DATE)::int - 9,
            EXTRACT(YEAR FROM CURRENT_DATE)::int
          ) AS year
        ),
        counts AS (
          SELECT
            EXTRACT(YEAR FROM placed_date)::int AS year,
            COUNT(*) FILTER (WHERE c.cache_status != 2)::int AS count,
            COUNT(*) FILTER (WHERE c.cache_status = 2)::int AS archived
          FROM caches c
          {where_clause}
            AND c.placed_date IS NOT NULL
            AND EXTRACT(YEAR FROM placed_date)::int >= EXTRACT(YEAR FROM CURRENT_DATE)::int - 9
          GROUP BY 1
        )
        SELECT
          years.year::text AS label,
          COALESCE(counts.count, 0)::int AS count,
          COALESCE(counts.archived, 0)::int AS archived
        FROM years
        LEFT JOIN counts USING (year)
        ORDER BY years.year;
        """

        yearly_results = self.execute_query(yearly_query)
        yearly = [
            {
                "label": str(row["label"]),
                "count": row["count"] or 0,
                "archived": row["archived"] or 0,
            }
            for row in yearly_results
        ]

        # Calculate average growth based on yearly data
        avg_growth_pct = 0
        if len(yearly) >= 2:
            first_count = yearly[0]["count"] + yearly[0]["archived"]
            last_count = yearly[-1]["count"] + yearly[-1]["archived"]
            years_span = len(yearly) - 1
            if first_count > 0:
                avg_growth = ((last_count / first_count) ** (1 / years_span) - 1) * 100
                avg_growth_pct = round(avg_growth, 1)

        return {
            "averageGrowthPct": avg_growth_pct,
            "monthly": monthly,
            "yearly": yearly,
        }

    def generate_city_details(self, rankings_data: Dict) -> Dict:
        """Generate city details data for cities in rankings."""
        logger.info("Generating city details...")

        city_details = {}

        # Collect all unique city names from rankings
        city_names = set()
        for rtype in rankings_data.values():
            for time_range_data in rtype.values():
                for entry in time_range_data:
                    city_names.add(entry["name"])

        logger.debug(f"Found {len(city_names)} unique cities to generate details for")

        if not city_names:
            return {}

        monthly_sql, yearly_sql = self._batched_city_trend_queries()
        monthly_rows = self.execute_query(monthly_sql)
        yearly_rows = self.execute_query(yearly_sql)
        dt_counts_sql, dt_top_sql = self._batched_city_dt_queries()
        dt_counts = self.execute_query(dt_counts_sql)
        dt_top = self.execute_query(dt_top_sql)

        monthly_by_city = {}
        for row in monthly_rows:
            monthly_by_city.setdefault(row["city"], []).append(
                {
                    "label": row["label"],
                    "count": row["count"] or 0,
                    "archived": row["archived"] or 0,
                }
            )
        yearly_by_city = {}
        for row in yearly_rows:
            yearly_by_city.setdefault(row["city"], []).append(
                {
                    "label": row["label"],
                    "count": row["count"] or 0,
                    "archived": row["archived"] or 0,
                }
            )

        dt_counts_by_city = {}
        for row in dt_counts:
            dt_counts_by_city.setdefault(row["city"], {})[
                (row["difficulty"], row["terrain"])
            ] = row["count"] or 0
        dt_top_by_city = {}
        for row in dt_top:
            dt_top_by_city.setdefault(row["city"], {}).setdefault(
                (row["difficulty"], row["terrain"]), []
            ).append(
                {
                    "code": row["code"],
                    "name": row["name"],
                    "owner": row["owner"] or "",
                    "favoritePoints": row["favorite_points"] or 0,
                }
            )

        for city_name in city_names:
            monthly = monthly_by_city.get(city_name, [])
            yearly = yearly_by_city.get(city_name, [])

            avg_growth_pct = 0
            if len(yearly) >= 2:
                first_count = yearly[0]["count"] + yearly[0]["archived"]
                last_count = yearly[-1]["count"] + yearly[-1]["archived"]
                years_span = len(yearly) - 1
                if first_count > 0:
                    avg_growth = (
                        (last_count / first_count) ** (1 / years_span) - 1
                    ) * 100
                    avg_growth_pct = round(avg_growth, 1)

            cache_trend = {
                "averageGrowthPct": avg_growth_pct,
                "monthly": monthly,
                "yearly": yearly,
            }

            counts = dt_counts_by_city.get(city_name, {})
            top = dt_top_by_city.get(city_name, {})
            matrix = []
            for i, d in enumerate(DT_VALUES):
                for j, t in enumerate(DT_VALUES):
                    cell = {
                        "row": i,
                        "col": j,
                        "difficulty": d,
                        "terrain": t,
                        "count": counts.get((d, t), 0),
                    }
                    cell_top_caches = top.get((d, t))
                    if cell_top_caches:
                        cell["topCaches"] = cell_top_caches
                    matrix.append(cell)

            city_details[city_name] = {
                "cacheTrend": cache_trend,
                "dtMatrix": matrix,
            }

            logger.debug(f"  Generated details for {city_name}")

        return city_details

    def _batched_city_trend_queries(self) -> Tuple[str, str]:
        """Return monthly and yearly cache-trend queries for all cities."""
        monthly_sql = f"""
        WITH months AS (
          SELECT generate_series(
            date_trunc('month', CURRENT_DATE - INTERVAL '9 month'),
            date_trunc('month', CURRENT_DATE),
            INTERVAL '1 month'
          ) AS month_start
        ),
        counts AS (
          SELECT {CITY_NAME_EXPR} AS city,
                 date_trunc('month', c.placed_date)::date AS month,
                 COUNT(*) FILTER (WHERE c.cache_status != 2)::int AS count,
                 COUNT(*) FILTER (WHERE c.cache_status = 2)::int AS archived
          FROM caches c
          WHERE {EXCLUDE_CACHE_WHERE}
            AND c.placed_date IS NOT NULL
            AND c.placed_date >= date_trunc('month', CURRENT_DATE - INTERVAL '9 month')
          GROUP BY 1, 2
        )
        SELECT
          cities.city AS city,
          TO_CHAR(months.month_start, 'YYYY-MM') AS label,
          COALESCE(counts.count, 0)::int AS count,
          COALESCE(counts.archived, 0)::int AS archived
        FROM months
        CROSS JOIN (
          SELECT DISTINCT {CITY_NAME_EXPR} AS city
          FROM caches c
          WHERE {EXCLUDE_CACHE_WHERE}
        ) cities
        LEFT JOIN counts
          ON counts.city = cities.city AND counts.month = months.month_start::date
        ORDER BY cities.city, months.month_start;
        """

        yearly_sql = f"""
        WITH years AS (
          SELECT generate_series(
            EXTRACT(YEAR FROM CURRENT_DATE)::int - 9,
            EXTRACT(YEAR FROM CURRENT_DATE)::int
          ) AS year
        ),
        counts AS (
          SELECT {CITY_NAME_EXPR} AS city,
                 EXTRACT(YEAR FROM placed_date)::int AS year,
                 COUNT(*) FILTER (WHERE c.cache_status != 2)::int AS count,
                 COUNT(*) FILTER (WHERE c.cache_status = 2)::int AS archived
          FROM caches c
          WHERE {EXCLUDE_CACHE_WHERE}
            AND c.placed_date IS NOT NULL
            AND EXTRACT(YEAR FROM placed_date)::int
              >= EXTRACT(YEAR FROM CURRENT_DATE)::int - 9
          GROUP BY 1, 2
        )
        SELECT
          cities.city AS city,
          years.year::text AS label,
          COALESCE(counts.count, 0)::int AS count,
          COALESCE(counts.archived, 0)::int AS archived
        FROM years
        CROSS JOIN (
          SELECT DISTINCT {CITY_NAME_EXPR} AS city
          FROM caches c
          WHERE {EXCLUDE_CACHE_WHERE}
        ) cities
        LEFT JOIN counts
          ON counts.city = cities.city AND counts.year = years.year
        ORDER BY cities.city, years.year;
        """
        return monthly_sql, yearly_sql

    def _batched_city_dt_queries(self) -> Tuple[str, str]:
        """Return DT matrix count and top-cache queries for all cities."""
        dt_values = ",".join(map(str, DT_VALUES))
        counts_sql = f"""
        SELECT
          {CITY_NAME_EXPR} AS city,
          c.difficulty::float8 AS difficulty,
          c.terrain::float8 AS terrain,
          COUNT(*)::int AS count
        FROM caches c
        WHERE {ACTIVE_CACHE_WHERE}
          AND c.difficulty IN ({dt_values})
          AND c.terrain IN ({dt_values})
        GROUP BY 1, 2, 3;
        """

        top_sql = f"""
        SELECT city, difficulty, terrain, code, name, owner, favorite_points
        FROM (
          SELECT
            {CITY_NAME_EXPR} AS city,
            c.difficulty::float8 AS difficulty,
            c.terrain::float8 AS terrain,
            c.code AS code,
            c.name AS name,
            c.owner_username AS owner,
            COALESCE(c.favorite_points, 0)::int AS favorite_points,
            ROW_NUMBER() OVER (
              PARTITION BY {CITY_NAME_EXPR}, c.difficulty, c.terrain
              ORDER BY COALESCE(c.favorite_points, 0) DESC, c.code ASC
            ) AS rn
          FROM caches c
          WHERE {ACTIVE_CACHE_WHERE}
            AND c.difficulty IN ({dt_values})
            AND c.terrain IN ({dt_values})
        ) ranked
        WHERE rn <= 5
        ORDER BY city, difficulty, terrain, favorite_points DESC, code ASC;
        """
        return counts_sql, top_sql

    def generate_city_rankings_json(self) -> Dict:
        """Generate complete city-rankings.json data."""
        logger.info("Generating city-rankings.json...")

        ranking_types = ["hides", "finds", "favorites"]
        time_ranges = RANKING_TIME_RANGES

        # Generate rankings
        rankings = self.generate_rankings(
            ranking_types, time_ranges, is_city_ranking=True, limit=CITY_RANKING_LIMIT
        )

        # Generate global cache trend and dt matrix
        cache_trend = self.generate_cache_trend()
        dt_matrix = self.generate_dt_matrix(include_top_caches=True)

        # Generate city details for cities in rankings
        city_details = self.generate_city_details(rankings)

        return {
            "generatedAt": self.get_generated_at(),
            "rankings": rankings,
            "cacheTrend": cache_trend,
            "dtMatrix": dt_matrix,
            "cityDetails": city_details,
        }
