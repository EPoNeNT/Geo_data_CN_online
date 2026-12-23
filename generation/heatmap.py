"""Heatmap points and per-period grouped queries."""
from typing import Dict, List, Optional

from .constants import (
    EXCLUDE_CACHE_JOIN,
    sql_literal,
)


class HeatmapMixin:
    def generate_heatmap_period_query(
        self,
        time_range: str,
        country_filter: Optional[str] = None,
    ) -> str:
        """Generate SQL query for overview heatmap points."""
        where_clause = f"WHERE {EXCLUDE_CACHE_JOIN}"
        if country_filter:
            where_clause += f" AND c.country = {sql_literal(country_filter)}"

        date_filter = self._heatmap_date_filter(time_range)

        return f"""
        SELECT
          ROUND(c.latitude::numeric, 2)::float8 AS latitude,
          ROUND(c.longitude::numeric, 2)::float8 AS longitude,
          COUNT(*)::int AS count
        FROM logs l
        JOIN caches c ON c.code = l.gc_code
        {where_clause}
          AND c.latitude IS NOT NULL
          AND c.longitude IS NOT NULL
          AND l.visited IS NOT NULL
          AND {date_filter}
        GROUP BY 1, 2
        ORDER BY count DESC, latitude ASC, longitude ASC;
        """

    def generate_heatmap(self, country_filter: Optional[str] = None) -> Dict[str, List[Dict]]:
        """Generate overview heatmap data for recent and YTD find logs."""
        grouped = self._load_heatmap()
        heatmap = {}
        for time_range in ["30d", "ytd"]:
            rows = grouped[time_range]
            if country_filter:
                rows = [r for r in rows if r["country"] == country_filter]
            else:
                # The original all-region query groups by rounded coordinates
                # across all countries, so merge rows sharing a rounded
                # latitude/longitude.
                merged = {}
                for row in rows:
                    key = (row["latitude"], row["longitude"])
                    merged[key] = merged.get(key, 0) + (row["count"] or 0)
                rows = [
                    {"latitude": lat, "longitude": lon, "count": count}
                    for (lat, lon), count in merged.items()
                ]
            rows = sorted(
                rows,
                key=lambda r: (-(r["count"] or 0), r["latitude"], r["longitude"]),
            )
            heatmap[time_range] = [
                {
                    "latitude": row["latitude"],
                    "longitude": row["longitude"],
                    "count": row["count"] or 0,
                }
                for row in rows
            ]
        return heatmap

    def _heatmap_grouped_query(self, time_range: str) -> str:
        """Return the grouped heatmap query covering all countries at once."""
        date_filter = self._heatmap_date_filter(time_range)

        return f"""
        SELECT
          c.country AS country,
          ROUND(c.latitude::numeric, 2)::float8 AS latitude,
          ROUND(c.longitude::numeric, 2)::float8 AS longitude,
          COUNT(*)::int AS count
        FROM logs l
        JOIN caches c ON c.code = l.gc_code
        WHERE {EXCLUDE_CACHE_JOIN}
          AND c.latitude IS NOT NULL
          AND c.longitude IS NOT NULL
          AND l.visited IS NOT NULL
          AND {date_filter}
        GROUP BY 1, 2, 3;
        """

    def _load_heatmap(self) -> Dict[str, List[Dict]]:
        """Load grouped heatmap rows once per run."""
        if self._heatmap_cache is None:
            self._heatmap_cache = {
                trange: self.execute_query(self._heatmap_grouped_query(trange))
                for trange in ("30d", "ytd")
            }
        return self._heatmap_cache

    @staticmethod
    def _heatmap_date_filter(time_range: str) -> str:
        if time_range == "30d":
            date_filter = "l.visited::date >= CURRENT_DATE - INTERVAL '30 day'"
        elif time_range == "ytd":
            date_filter = (
                "l.visited::date >= date_trunc('year', CURRENT_DATE)::date "
                "AND l.visited::date <= CURRENT_DATE"
            )
        else:
            raise ValueError(f"Unknown heatmap time range: {time_range}")
        return date_filter
