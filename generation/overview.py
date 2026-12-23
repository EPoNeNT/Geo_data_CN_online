"""Summary metrics, yearly series and difficulty/terrain matrices."""
import logging
from typing import Dict, List, Optional, Tuple

from .constants import (
    ACTIVE_CACHE_WHERE,
    DT_VALUES,
    EXCLUDED_CACHE_TYPES,
    EXCLUDE_CACHE_WHERE,
    REGIONS,
    REGION_COUNTRY_MAP,
    sql_literal,
)

logger = logging.getLogger(__name__)


class OverviewMixin:
    def generate_summary_metrics(self, country_filter: Optional[str] = None) -> Dict:
        """Generate summary metrics for a region or overall."""
        if country_filter:
            country_value = sql_literal(country_filter)
            cache_where = f"WHERE {EXCLUDE_CACHE_WHERE} AND c.country = {country_value}"
            log_where = (
                f"WHERE COALESCE(c2.cache_status, 0) != 404 "
                f"AND c2.geocache_type NOT IN ({EXCLUDED_CACHE_TYPES}) "
                f"AND c2.country = {country_value} "
                f"AND l.log_type != 'deleted'"
            )
        else:
            cache_where = f"WHERE {EXCLUDE_CACHE_WHERE}"
            log_where = (
                f"WHERE COALESCE(c2.cache_status, 0) != 404 "
                f"AND c2.geocache_type NOT IN ({EXCLUDED_CACHE_TYPES}) "
                f"AND l.log_type != 'deleted'"
            )

        query = f"""
        WITH cache_scope AS (
          SELECT * FROM caches c
          {cache_where}
        ),
        log_scope AS (
          SELECT l.*
          FROM logs l
          JOIN caches c2 ON c2.code = l.gc_code
          {log_where}
        )
        SELECT
          (SELECT COUNT(*)::int FROM cache_scope) AS total_caches,
          (SELECT COUNT(DISTINCT owner_username)::int FROM cache_scope
           WHERE owner_username IS NOT NULL AND owner_username <> '') AS total_owners,
          (SELECT COUNT(DISTINCT user_name)::int FROM log_scope
           WHERE user_name IS NOT NULL AND user_name <> '') AS total_finders,
          (SELECT COUNT(*)::int FROM log_scope) AS total_logs;
        """

        result = self.execute_query(query)
        if result:
            row = result[0]
            return {
                "totalCaches": row["total_caches"] or 0,
                "totalFinders": row["total_finders"] or 0,
                "totalOwners": row["total_owners"] or 0,
                "totalLogs": row["total_logs"] or 0,
            }
        return {"totalCaches": 0, "totalFinders": 0, "totalOwners": 0, "totalLogs": 0}

    def generate_active_cache_count(self, country_filter: Optional[str] = None) -> int:
        """Generate active cache count for region distribution cards."""
        where_clause = f"WHERE {ACTIVE_CACHE_WHERE}"
        if country_filter:
            where_clause += f" AND c.country = {sql_literal(country_filter)}"

        result = self.execute_query(f"SELECT COUNT(*)::int AS count FROM caches c {where_clause};")
        return result[0]["count"] if result else 0

    def generate_yearly_trend(self, country_filter: Optional[str] = None) -> List[Dict]:
        """Generate yearly trend data."""
        where_clause = f"WHERE {EXCLUDE_CACHE_WHERE}"
        if country_filter:
            where_clause += f" AND c.country = {sql_literal(country_filter)}"

        query = f"""
        WITH years AS (
          SELECT generate_series(
            COALESCE(
              (SELECT MIN(EXTRACT(YEAR FROM placed_date)::int) FROM caches c WHERE placed_date IS NOT NULL AND {EXCLUDE_CACHE_WHERE}),
              EXTRACT(YEAR FROM CURRENT_DATE)::int
            ),
            EXTRACT(YEAR FROM CURRENT_DATE)::int
          ) AS year
        ),
        counts AS (
          SELECT
            EXTRACT(YEAR FROM placed_date)::int AS year,
            COUNT(*) FILTER (WHERE c.cache_status != 2)::int AS total,
            COUNT(*) FILTER (
              -- Compare calendar dates so Feb 29 ends at Feb 28 in non-leap years.
              WHERE (EXTRACT(MONTH FROM placed_date), EXTRACT(DAY FROM placed_date))
                 <= (EXTRACT(MONTH FROM CURRENT_DATE), EXTRACT(DAY FROM CURRENT_DATE))
            )::int AS ytd_cache,
            COUNT(*) FILTER (WHERE c.cache_status = 2)::int AS archived
          FROM caches c
          {where_clause}
          AND placed_date IS NOT NULL
          GROUP BY 1
        )
        SELECT
          years.year::text AS year,
          COALESCE(counts.total, 0)::int AS total,
          COALESCE(counts.ytd_cache, 0)::int AS ytdCache,
          COALESCE(counts.archived, 0)::int AS archived
        FROM years
        LEFT JOIN counts USING (year)
        ORDER BY years.year;
        """

        results = self.execute_query(query)
        return [
            {
                "year": str(row["year"]),
                "total": row["total"] or 0,
                "ytdCache": row["ytdcache"] or 0,
                "archived": row["archived"] or 0,
            }
            for row in results
        ]

    def generate_dt_top_caches_query(
        self,
        country_filter: Optional[str] = None,
        city_filter: Optional[str] = None,
    ) -> str:
        """Generate SQL query for top caches in each D/T matrix cell."""
        where_clause = f"WHERE {ACTIVE_CACHE_WHERE}"
        if country_filter:
            where_clause += f" AND c.country = {sql_literal(country_filter)}"
        if city_filter:
            where_clause += f" AND COALESCE(NULLIF(TRIM(c.city), ''), c.country) = {sql_literal(city_filter)}"

        return f"""
        SELECT
          difficulty,
          terrain,
          code,
          name,
          owner,
          favorite_points
        FROM (
          SELECT
            c.difficulty::float8 AS difficulty,
            c.terrain::float8 AS terrain,
            c.code AS code,
            COALESCE(NULLIF(TRIM(c.name), ''), c.code) AS name,
            COALESCE(NULLIF(TRIM(c.owner_username), ''), '未知') AS owner,
            COALESCE(c.favorite_points, 0)::int AS favorite_points,
            ROW_NUMBER() OVER (
              PARTITION BY c.difficulty, c.terrain
              ORDER BY COALESCE(c.favorite_points, 0) DESC, c.code ASC
            ) AS rn
          FROM caches c
          {where_clause}
            AND c.difficulty IN ({','.join(map(str, DT_VALUES))})
            AND c.terrain IN ({','.join(map(str, DT_VALUES))})
        ) ranked
        WHERE rn <= 5
        ORDER BY difficulty, terrain, favorite_points DESC, code ASC;
        """

    def generate_dt_matrix(
        self,
        country_filter: Optional[str] = None,
        city_filter: Optional[str] = None,
        include_top_caches: bool = False,
    ) -> List[Dict]:
        """Generate Difficulty/Terrain matrix (9x9 = 81 elements)."""
        where_clause = f"WHERE {ACTIVE_CACHE_WHERE}"
        if country_filter:
            where_clause += f" AND c.country = {sql_literal(country_filter)}"
        if city_filter:
            where_clause += f" AND COALESCE(NULLIF(TRIM(c.city), ''), c.country) = {sql_literal(city_filter)}"

        query = f"""
        SELECT
          c.difficulty::float8 AS difficulty,
          c.terrain::float8 AS terrain,
          COUNT(*)::int AS count
        FROM caches c
        {where_clause}
        AND c.difficulty IN ({','.join(map(str, DT_VALUES))})
          AND c.terrain IN ({','.join(map(str, DT_VALUES))})
        GROUP BY c.difficulty, c.terrain
        ORDER BY c.difficulty, c.terrain;
        """

        results = self.execute_query(query)

        # Create full 81-element matrix
        matrix = {}
        for row in results:
            key = (row["difficulty"], row["terrain"])
            matrix[key] = row["count"] or 0

        top_caches = {}
        if include_top_caches:
            top_cache_results = self.execute_query(
                self.generate_dt_top_caches_query(country_filter, city_filter)
            )
            for row in top_cache_results:
                key = (row["difficulty"], row["terrain"])
                top_caches.setdefault(key, []).append(
                    {
                        "code": row["code"],
                        "name": row["name"] or row["code"],
                        "owner": row["owner"] or "未知",
                        "favoritePoints": row["favorite_points"] or 0,
                    }
                )

        output = []
        for i, d in enumerate(DT_VALUES):
            for j, t in enumerate(DT_VALUES):
                cell = {
                    "row": i,
                    "col": j,
                    "difficulty": d,
                    "terrain": t,
                    "count": matrix.get((d, t), 0),
                }
                cell_top_caches = top_caches.get((d, t))
                if cell_top_caches:
                    cell["topCaches"] = cell_top_caches
                output.append(cell)

        return output

    def generate_regions_data(self) -> Tuple[List[Dict], Dict]:
        """Generate regions list and region scopes."""
        regions_list = []
        region_scopes = {}

        for region in REGIONS:
            key = region["key"]
            country = REGION_COUNTRY_MAP[key]

            metrics = self.generate_summary_metrics(country)
            yearly_trend = self.generate_yearly_trend(country)
            heatmap = self.generate_heatmap(country)
            dt_matrix = self.generate_dt_matrix(country, include_top_caches=True)

            total_caches = self.generate_active_cache_count(country)

            # Calculate percentage (will be updated after getting total)
            regions_list.append({
                "key": key,
                "name": region["name"],
                "totalCaches": total_caches,
                "percentage": 0,  # Will be calculated
            })

            region_scopes[key] = {
                "metrics": metrics,
                "yearlyTrend": yearly_trend,
                "heatmap": heatmap,
                "dtMatrix": dt_matrix,
            }

        # Calculate total and percentages
        total_all = sum(r["totalCaches"] for r in regions_list)
        for r in regions_list:
            r["percentage"] = round(r["totalCaches"] / total_all * 100, 1) if total_all > 0 else 0

        return regions_list, region_scopes

    def generate_overview_json(self) -> Dict:
        """Generate complete overview.json data."""
        logger.info("Generating overview.json...")

        summary = {
            "metrics": self.generate_summary_metrics(),
            "yearlyTrend": self.generate_yearly_trend(),
            "heatmap": self.generate_heatmap(),
            "dtMatrix": self.generate_dt_matrix(include_top_caches=True),
        }

        regions_list, region_scopes = self.generate_regions_data()

        return {
            "generatedAt": self.get_generated_at(),
            "summary": summary,
            "regions": regions_list,
            "regionScopes": region_scopes,
        }
