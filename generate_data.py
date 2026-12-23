#!/usr/bin/env python3
"""Generate Geo Data static reports. Run with python generate_data.py."""
import logging
import os
import sys
from datetime import datetime, timezone
from typing import Dict

# Local diagnostic scripts also load this file directly via importlib.
if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from runtime_utils import require_env, setup_logging
from static_publication import REPORTS, publish_json_reports
from generation.avatars import AvatarMixin, is_real_avatar_url
from generation.city_rankings import CityRankingMixin, load_city_province_map
from generation.database import DatabaseMixin
from generation.overview import OverviewMixin
from generation.heatmap import HeatmapMixin
from generation.ranking_utils import RankingMixin
from generation.ranking_queries import RankingQueryMixin
from generation.player_queries import PlayerQueryMixin
from generation.player_rankings import PlayerRankingMixin
from generation.cache_rankings import CacheRankingMixin

# Re-export the original constants for local tools importing generate_data.
from generation.constants import (
    ACTIVE_CACHE_JOIN,
    ACTIVE_CACHE_WHERE,
    AVATAR_FETCH_DELAY_SECONDS,
    AVATAR_MAX_RETRIES,
    AVATAR_PROFILE_URL,
    AVATAR_REQUEST_TIMEOUT_SECONDS,
    AVATAR_STREAM_MAX_BYTES,
    AVATAR_UPSERT_BATCH_SIZE,
    AVATAR_URL_PATTERNS,
    CACHE_NOT_DELETED_JOIN,
    CACHE_NOT_DELETED_WHERE,
    CACHE_RANKING_ENTRY_FILTER,
    CACHE_TYPE_FILTERS,
    CACHE_TYPE_LABELS,
    CHINA_CITIES_FILE,
    CITY_NAME_EXPR,
    CITY_NAME_WHERE,
    CITY_RANKING_LIMIT,
    COUNTRY_SUBTITLE_MAP,
    DEFAULT_AVATAR_URL,
    DIRECT_ADMIN_CITY_SUBTITLES,
    DT_VALUES,
    EVENT_CACHE_JOIN,
    EVENT_CACHE_TYPES,
    EVENT_CACHE_WHERE,
    EVENT_RANKING_TYPES,
    EXCLUDED_CACHE_TYPES,
    EXCLUDE_CACHE_JOIN,
    EXCLUDE_CACHE_WHERE,
    NEWBIE_RANKING_TYPES,
    NEWBIE_REGISTRATION_FILTER,
    OWNER_USERNAME_FILTER,
    PREVIOUS_NEWBIE_REGISTRATION_FILTER,
    PROJECT_ROOT,
    PROVINCE_PREFIX_MAP,
    RANKING_LIMIT,
    RANKING_LOG_TYPE_CONDITION,
    RANKING_TIME_RANGES,
    REAL_AVATAR_URL_PATTERN,
    REGIONS,
    REGION_COUNTRY_MAP,
    sql_literal,
)

logger = logging.getLogger(__name__)
DATABASE_URL = os.getenv("DATABASE_URL")
OUTPUT_DIR = "public/data"


class DataGenerator(
    DatabaseMixin,
    AvatarMixin,
    OverviewMixin,
    HeatmapMixin,
    RankingMixin,
    RankingQueryMixin,
    PlayerQueryMixin,
    PlayerRankingMixin,
    CacheRankingMixin,
    CityRankingMixin,
):
    """One database connection and one set of query caches per generation run."""

    def __init__(self, database_url: str):
        super().__init__(database_url)
        self._grouped_cache = {}
        self._heatmap_cache = None
        self._generation_timestamp = None
        self.avatar_upsert_batch_size = AVATAR_UPSERT_BATCH_SIZE
        self.avatar_fetch_delay_seconds = AVATAR_FETCH_DELAY_SECONDS

    def ensure_output_dir(self):
        """Ensure output directory exists."""
        os.makedirs(OUTPUT_DIR, exist_ok=True)

    def get_generated_at(self) -> str:
        """Get current timestamp in ISO format."""
        if self._generation_timestamp is not None:
            return self._generation_timestamp
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

    def generate_timestamp_json(self) -> Dict:
        """Generate timestamp file."""
        return {
            "generatedAt": self.get_generated_at(),
            "version": "1.0.0",
        }

    def generate_all(self):
        """Generate and publish all JSON data files as one validated batch."""
        self.ensure_output_dir()

        files_to_generate = [
            (name, getattr(self, method)) for name, method in REPORTS.items() if method
        ]

        self._generation_timestamp = self.get_generated_at()
        try:
            for filename, _ in files_to_generate:
                logger.info(f"Generating {filename}...")
            publish_json_reports(OUTPUT_DIR, files_to_generate, managed=True)
        finally:
            self._generation_timestamp = None
        generated_files = [filename for filename, _ in files_to_generate]
        for filename in generated_files:
            logger.info(f"Successfully generated {filename}")
        return generated_files, []


def main():
    """Main entry point."""
    setup_logging("generate_data.log")
    logger.info("=" * 70)
    logger.info("Starting data generation process")
    logger.info(f"Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    logger.info("=" * 70)

    generator = DataGenerator(require_env("DATABASE_URL"))

    try:
        generator.connect()

        generated, failed = generator.generate_all()

        logger.info("=" * 70)
        logger.info("Generation Complete!")
        logger.info(f"Successful: {len(generated)} files - {', '.join(generated)}")
        if failed:
            logger.warning(f"Failed: {len(failed)} files - {', '.join(failed)}")
            raise RuntimeError(f"Failed to generate files: {', '.join(failed)}")
        else:
            logger.info("All files generated successfully!")
        logger.info("=" * 70)

    except Exception:
        logger.exception("Data generation failed")
        raise
    finally:
        generator.close()


if __name__ == "__main__":
    main()
