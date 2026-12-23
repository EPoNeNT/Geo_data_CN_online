"""Read user rows and quality totals from one consistent PostgreSQL snapshot."""
from __future__ import annotations

from datetime import date
import logging
from typing import Any

from psycopg2.extras import RealDictCursor

from runtime_utils import connect_postgres
from .constants import GREATER_CHINA_COUNTRIES, MULTI_CITY_LABEL, PLAYER_ENGAGEMENT_LOG_TYPES

LOGGER = logging.getLogger(__name__)


def sql_literal(value: str) -> str:
    """Quote a fixed SQL string literal without relying on Python repr()."""
    return "'" + value.replace("'", "''") + "'"


def build_cohort_query() -> str:
    """Return the user-level metric query for the fixed Greater China scope."""
    countries = ", ".join(sql_literal(country) for country in GREATER_CHINA_COUNTRIES)
    engagement_types = ", ".join(sql_literal(log_type) for log_type in PLAYER_ENGAGEMENT_LOG_TYPES)
    return f"""
    WITH params AS (
      SELECT %(as_of)s::date AS as_of
    ),
    scoped_log_users AS (
      SELECT DISTINCT l.user_guid AS guid
      FROM logs l
      JOIN caches c ON c.code = l.gc_code
      WHERE c.country IN ({countries})
        AND l.user_guid IS NOT NULL
        AND TRIM(l.user_guid) <> ''
        AND l.user_guid <> 'deleted'
        AND COALESCE(l.log_type, '') <> 'deleted'
    ),
    base AS (
      SELECT
        u.guid,
        u.reg_place,
        u.registration_date,
        date_trunc('month', u.registration_date)::date AS cohort_month
      FROM "user" u
      JOIN scoped_log_users slu ON slu.guid = u.guid
      JOIN params p ON TRUE
      WHERE u.registration_date IS NOT NULL
        AND u.registration_date >= %(cohort_start)s::date
        AND u.registration_date <= p.as_of
    ),
    scoped_events AS (
      SELECT b.guid, b.registration_date, l.visited::date AS visited,
             l.log_type, l.gc_code, c.city, c.difficulty, c.terrain,
             c.geocache_type, c.container_type
      FROM base b
      JOIN logs l ON l.user_guid = b.guid
      JOIN caches c ON c.code = l.gc_code
      JOIN params p ON TRUE
      WHERE c.country IN ({countries})
        AND COALESCE(l.log_type, '') <> 'deleted'
        AND l.visited IS NOT NULL
        AND l.visited::date <= p.as_of
    ),
    first_dnf_dates AS (
      SELECT e.guid, MIN(e.visited) AS first_valid_dnf
      FROM scoped_events e
      WHERE e.log_type = 'Didn''t find it'
        AND e.visited >= e.registration_date
      GROUP BY e.guid
    ),
    first_dnf AS (
      SELECT
        d.guid,
        d.first_valid_dnf,
        COUNT(DISTINCT e.gc_code)::int AS first_valid_dnf_cache_count,
        (ARRAY_AGG(e.gc_code ORDER BY e.gc_code))[1] AS first_valid_dnf_cache,
        (ARRAY_AGG(e.difficulty ORDER BY e.gc_code))[1] AS first_valid_dnf_difficulty,
        (ARRAY_AGG(e.terrain ORDER BY e.gc_code))[1] AS first_valid_dnf_terrain,
        (ARRAY_AGG(e.geocache_type ORDER BY e.gc_code))[1] AS first_valid_dnf_geocache_type,
        (ARRAY_AGG(e.container_type ORDER BY e.gc_code))[1] AS first_valid_dnf_container_type
      FROM first_dnf_dates d
      JOIN scoped_events e
        ON e.guid = d.guid
       AND e.visited = d.first_valid_dnf
       AND e.log_type = 'Didn''t find it'
      GROUP BY d.guid, d.first_valid_dnf
    ),
    first_engagement_dates AS (
      SELECT e.guid, MIN(e.visited) AS first_engagement_date
      FROM scoped_events e
      WHERE e.log_type IN ({engagement_types})
        AND e.visited >= e.registration_date
      GROUP BY e.guid
    ),
    first_engagement_locations AS (
      SELECT
        d.guid,
        d.first_engagement_date,
        CASE
          WHEN COUNT(DISTINCT NULLIF(TRIM(e.city), '')) > 1 THEN {sql_literal(MULTI_CITY_LABEL)}
          ELSE MIN(NULLIF(TRIM(e.city), ''))
        END AS first_engagement_city,
        COUNT(DISTINCT e.gc_code)::int AS first_engagement_cache_count,
        CASE WHEN COUNT(DISTINCT e.gc_code) = 1 THEN MIN(e.gc_code) END
          AS first_engagement_cache,
        CASE WHEN COUNT(DISTINCT e.gc_code) = 1 THEN MIN(e.difficulty) END
          AS first_engagement_difficulty,
        CASE WHEN COUNT(DISTINCT e.gc_code) = 1 THEN MIN(e.terrain) END
          AS first_engagement_terrain,
        CASE WHEN COUNT(DISTINCT e.gc_code) = 1 THEN MIN(e.geocache_type) END
          AS first_engagement_geocache_type,
        CASE WHEN COUNT(DISTINCT e.gc_code) = 1 THEN MIN(e.container_type) END
          AS first_engagement_container_type
      FROM first_engagement_dates d
      JOIN scoped_events e
        ON e.guid = d.guid
       AND e.visited = d.first_engagement_date
       AND e.log_type IN ({engagement_types})
      GROUP BY d.guid, d.first_engagement_date
    ),
    prior_activity AS MATERIALIZED (
      SELECT fel.guid, fel.first_engagement_cache,
        MAX(h.visited::date) FILTER (WHERE h.log_type = 'Found it') AS first_engagement_cache_prior_found,
        COUNT(*) FILTER (WHERE h.log_type = 'Didn''t find it')::int AS first_engagement_cache_prior_dnf_90
      FROM first_engagement_locations fel
      LEFT JOIN logs h ON h.gc_code = fel.first_engagement_cache
        AND h.log_type IN ('Found it', 'Didn''t find it') AND h.visited IS NOT NULL
        -- Keep the time window per log type. A separate range predicate can
        -- trigger a date-index scan for each player instead of one hash join.
        AND CASE h.log_type
              WHEN 'Found it' THEN h.visited::date < fel.first_engagement_date
              WHEN 'Didn''t find it' THEN h.visited::date < fel.first_engagement_date
                AND h.visited::date >= fel.first_engagement_date - 90
            END
      WHERE fel.first_engagement_cache IS NOT NULL
      GROUP BY fel.guid, fel.first_engagement_cache
    ),
    first_engagement_cache_history AS (
      SELECT a.*, c.placed_date::date AS first_engagement_cache_placed_date
      FROM prior_activity a
      JOIN caches c ON c.code = a.first_engagement_cache
    )
    SELECT
      b.cohort_month,
      b.registration_date,
      b.reg_place,
      fel.first_engagement_date,
      fel.first_engagement_city,
      fel.first_engagement_cache_count,
      fel.first_engagement_cache,
      fel.first_engagement_difficulty,
      fel.first_engagement_terrain,
      fel.first_engagement_geocache_type,
      fel.first_engagement_container_type,
      feh.first_engagement_cache_placed_date,
      feh.first_engagement_cache_prior_found,
      feh.first_engagement_cache_prior_dnf_90,
      BOOL_OR(
        e.log_type = 'Found it'
        AND e.visited = fel.first_engagement_date
      ) AS first_engagement_found,
      BOOL_OR(
        e.log_type = 'Didn''t find it'
        AND e.visited = fel.first_engagement_date
      ) AS first_engagement_dnf,
      BOOL_OR(
        e.log_type = 'Attended'
        AND e.visited = fel.first_engagement_date
      ) AS first_engagement_attended,
      BOOL_OR(e.log_type = 'Found it' AND e.visited < b.registration_date)
        AS pre_registration_find,
      MIN(e.visited) FILTER (
        WHERE e.log_type = 'Found it'
          AND e.visited >= b.registration_date
      ) AS first_valid_find,
      (ARRAY_AGG(e.gc_code ORDER BY e.visited, e.gc_code) FILTER (
        WHERE e.log_type = 'Found it'
          AND e.visited >= b.registration_date
      ))[1] AS first_valid_find_cache,
      (ARRAY_AGG(e.city ORDER BY e.visited, e.gc_code) FILTER (
        WHERE e.log_type = 'Found it'
          AND e.visited >= b.registration_date
      ))[1] AS first_valid_find_city,
      fd.first_valid_dnf,
      fd.first_valid_dnf_cache,
      fd.first_valid_dnf_cache_count,
      fd.first_valid_dnf_difficulty,
      fd.first_valid_dnf_terrain,
      fd.first_valid_dnf_geocache_type,
      fd.first_valid_dnf_container_type,
      MIN(e.visited) FILTER (
        WHERE e.log_type = 'Found it'
          AND fd.first_valid_dnf IS NOT NULL
          AND e.visited >= fd.first_valid_dnf
      ) AS first_find_on_or_after_dnf,
      (ARRAY_AGG(e.gc_code ORDER BY e.visited, e.gc_code) FILTER (
        WHERE e.log_type = 'Found it'
          AND fd.first_valid_dnf IS NOT NULL
          AND e.visited >= fd.first_valid_dnf
      ))[1] AS first_find_on_or_after_dnf_cache,
      COUNT(*) FILTER (
        WHERE e.log_type = 'Found it'
          AND e.visited >= b.registration_date
          AND e.visited < b.registration_date + INTERVAL '7 days'
      )::int AS finds_d7,
      COUNT(*) FILTER (
        WHERE e.log_type = 'Found it'
          AND e.visited >= b.registration_date
          AND e.visited < b.registration_date + INTERVAL '30 days'
      )::int AS finds_d30,
      COUNT(*) FILTER (
        WHERE e.log_type = 'Didn''t find it'
          AND e.visited >= b.registration_date
          AND e.visited < b.registration_date + INTERVAL '30 days'
      )::int AS dnf_d30,
      COUNT(*) FILTER (
        WHERE e.log_type = 'Attended'
          AND e.visited >= b.registration_date
          AND e.visited < b.registration_date + INTERVAL '30 days'
      )::int AS attended_d30,
      COUNT(DISTINCT e.visited) FILTER (
        WHERE e.log_type = 'Found it'
          AND e.visited >= b.registration_date
          AND e.visited < b.registration_date + INTERVAL '30 days'
      )::int AS find_days_d30,
      COUNT(DISTINCT e.visited) FILTER (
        WHERE e.log_type IN ({engagement_types})
          AND e.visited >= b.registration_date
          AND e.visited < b.registration_date + INTERVAL '30 days'
      )::int AS engagement_days_d30,
      COUNT(*) FILTER (
        WHERE e.log_type = 'Found it'
          AND e.visited >= fel.first_engagement_date
          AND e.visited < fel.first_engagement_date + INTERVAL '30 days'
      )::int AS finds_e30,
      COUNT(*) FILTER (
        WHERE e.log_type = 'Didn''t find it'
          AND e.visited >= fel.first_engagement_date
          AND e.visited < fel.first_engagement_date + INTERVAL '30 days'
      )::int AS dnf_e30,
      COUNT(*) FILTER (
        WHERE e.log_type = 'Attended'
          AND e.visited >= fel.first_engagement_date
          AND e.visited < fel.first_engagement_date + INTERVAL '30 days'
      )::int AS attended_e30,
      COUNT(*) FILTER (
        WHERE e.log_type = 'Found it'
          AND e.visited >= b.registration_date
          AND e.visited < b.registration_date + INTERVAL '90 days'
      )::int AS finds_d90,
      BOOL_OR(
        e.log_type IN ({engagement_types})
        AND e.visited >= b.registration_date + INTERVAL '30 days'
        AND e.visited < b.registration_date + INTERVAL '60 days'
      ) AS active_d30,
      BOOL_OR(
        e.log_type IN ({engagement_types})
        AND e.visited >= b.registration_date + INTERVAL '90 days'
        AND e.visited < b.registration_date + INTERVAL '120 days'
      ) AS active_d90,
      BOOL_OR(
        e.log_type IN ({engagement_types})
        AND e.visited >= b.registration_date + INTERVAL '30 days'
        AND e.visited < b.registration_date + INTERVAL '60 days'
      ) AS active_m1,
      BOOL_OR(
        e.log_type IN ({engagement_types})
        AND e.visited >= b.registration_date + INTERVAL '60 days'
        AND e.visited < b.registration_date + INTERVAL '90 days'
      ) AS active_m2,
      BOOL_OR(
        e.log_type IN ({engagement_types})
        AND e.visited >= b.registration_date + INTERVAL '90 days'
        AND e.visited < b.registration_date + INTERVAL '120 days'
      ) AS active_m3,
      BOOL_OR(
        e.log_type IN ({engagement_types})
        AND e.visited >= b.registration_date + INTERVAL '180 days'
        AND e.visited < b.registration_date + INTERVAL '210 days'
      ) AS active_m6,
      BOOL_OR(
        e.log_type IN ({engagement_types})
        AND e.visited >= b.registration_date + INTERVAL '360 days'
        AND e.visited < b.registration_date + INTERVAL '390 days'
      ) AS active_m12,
      BOOL_OR(
        e.log_type IN ({engagement_types})
        AND e.visited >= fel.first_engagement_date + INTERVAL '30 days'
        AND e.visited < fel.first_engagement_date + INTERVAL '60 days'
      ) AS active_e_m1,
      BOOL_OR(
        e.log_type IN ({engagement_types})
        AND e.visited >= fel.first_engagement_date + INTERVAL '90 days'
        AND e.visited < fel.first_engagement_date + INTERVAL '120 days'
      ) AS active_e_m3,
      BOOL_OR(
        e.log_type IN ({engagement_types})
        AND e.visited >= fel.first_engagement_date + INTERVAL '180 days'
        AND e.visited < fel.first_engagement_date + INTERVAL '210 days'
      ) AS active_e_m6,
      BOOL_OR(
        e.log_type IN ({engagement_types})
        AND e.visited >= fel.first_engagement_date + INTERVAL '360 days'
        AND e.visited < fel.first_engagement_date + INTERVAL '390 days'
      ) AS active_e_m12,
      BOOL_OR(
        e.log_type IN ({engagement_types})
        AND e.visited >= b.registration_date
        AND e.visited > p.as_of - INTERVAL '30 days'
        AND e.visited <= p.as_of
      ) AS active_last30,
      BOOL_OR(
        e.log_type IN ({engagement_types})
        AND e.visited >= b.registration_date
      ) AS has_engagement,
      MAX(e.visited) FILTER (
        WHERE e.log_type IN ({engagement_types})
          AND e.visited >= b.registration_date
      ) AS last_engagement
    FROM base b
    JOIN params p ON TRUE
    LEFT JOIN scoped_events e ON e.guid = b.guid
    LEFT JOIN first_dnf fd ON fd.guid = b.guid
    LEFT JOIN first_engagement_locations fel ON fel.guid = b.guid
    LEFT JOIN first_engagement_cache_history feh ON feh.guid = b.guid
    GROUP BY b.guid, b.reg_place, b.cohort_month, b.registration_date,
             fd.first_valid_dnf, fd.first_valid_dnf_cache,
             fd.first_valid_dnf_cache_count, fd.first_valid_dnf_difficulty,
             fd.first_valid_dnf_terrain, fd.first_valid_dnf_geocache_type,
             fd.first_valid_dnf_container_type,
             fel.first_engagement_date, fel.first_engagement_city,
             fel.first_engagement_cache_count, fel.first_engagement_cache,
             fel.first_engagement_difficulty, fel.first_engagement_terrain,
             fel.first_engagement_geocache_type, fel.first_engagement_container_type,
             feh.first_engagement_cache_placed_date,
             feh.first_engagement_cache_prior_found,
             feh.first_engagement_cache_prior_dnf_90
    ORDER BY b.cohort_month, b.guid;
    """


def build_quality_query() -> str:
    countries = ", ".join(sql_literal(country) for country in GREATER_CHINA_COUNTRIES)
    return f"""
    WITH scoped_log_users AS (
      SELECT DISTINCT l.user_guid AS guid
      FROM logs l
      JOIN caches c ON c.code = l.gc_code
      WHERE c.country IN ({countries})
        AND l.user_guid IS NOT NULL
        AND TRIM(l.user_guid) <> ''
        AND l.user_guid <> 'deleted'
        AND COALESCE(l.log_type, '') <> 'deleted'
    )
    SELECT
      (SELECT COUNT(*)::int FROM scoped_log_users) AS scope_log_users,
      COUNT(*) FILTER (WHERE u.guid IS NOT NULL)::int AS user_dimension_matched,
      COUNT(*) FILTER (WHERE u.registration_date IS NOT NULL)::int AS registration_known,
      COUNT(*) FILTER (WHERE u.registration_date IS NULL)::int AS registration_missing,
      (SELECT COUNT(*)::int FROM caches c
       WHERE c.country IN ({countries}) AND c.logs_crawled_at IS NULL) AS caches_without_completed_logs
    FROM scoped_log_users slu
    LEFT JOIN "user" u ON u.guid = slu.guid;
    """


def fetch_rows(
    database_url: str, as_of: date, cohort_start: date
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Read dashboard inputs without modifying the database."""
    conn = connect_postgres(
        database_url,
        logger=LOGGER,
        connect_timeout=10,
        cursor_factory=RealDictCursor,
    )
    try:
        conn.set_session(readonly=True, isolation_level="REPEATABLE READ")
        with conn.cursor() as cursor:
            cursor.execute(
                build_cohort_query(), {"as_of": as_of, "cohort_start": cohort_start}
            )
            rows = [dict(row) for row in cursor.fetchall()]
            cursor.execute(build_quality_query())
            quality = dict(cursor.fetchone())
    finally:
        conn.close()
    return rows, quality
