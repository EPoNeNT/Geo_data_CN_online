"""PostgreSQL operations for cache pages, status checks and coordinate backfill."""
import json
import logging
from typing import Dict, List

from psycopg2.extras import execute_batch

from runtime_utils import PostgresManager, retry_db_operation, run_db_batch

logger = logging.getLogger(__name__)


class DatabaseManager(PostgresManager):
    def get_existing_caches(self) -> Dict[str, dict]:
        """获取已存在的 cache 数据（分批加载避免超时）"""
        batch_size = 2000
        offset = 0
        result = {}

        while True:
            self.cursor.execute("""
                SELECT id, name, code, premium_only, favorite_points,
                       geocache_type, container_type, difficulty, terrain,
                       cache_status, latitude, longitude, details_url,
                       placed_date, owner_username, last_found_date,
                       trackable_count, region, country, attributes, owner_guid
                FROM caches
                ORDER BY code
                LIMIT %s OFFSET %s
            """, (batch_size, offset))

            rows = self.cursor.fetchall()
            if not rows:
                break

            for row in rows:
                result[row[2]] = {
                    'id': row[0], 'name': row[1], 'code': row[2],
                    'premium_only': row[3], 'favorite_points': row[4],
                    'geocache_type': row[5], 'container_type': row[6],
                    'difficulty': row[7], 'terrain': row[8],
                    'cache_status': row[9], 'latitude': row[10],
                    'longitude': row[11], 'details_url': row[12],
                    'placed_date': row[13], 'owner_username': row[14],
                    'last_found_date': row[15], 'trackable_count': row[16],
                    'region': row[17], 'country': row[18], 'attributes': row[19],
                    'owner_guid': row[20],
                }

            offset += batch_size
            logger.info(f"已加载 {len(result)} 条缓存记录...")

        return result

    def upsert_cache(self, cache_data: dict):
        """插入或更新 cache"""
        self.upsert_caches_batch([cache_data])

    def upsert_caches_batch(self, caches: List[dict]):
        """批量插入或更新 cache（分小批次避免超时）"""
        if not caches:
            return

        batch_size = 50  # 减小批次大小
        insert_query = """
            INSERT INTO caches (
                id, name, code, premium_only, favorite_points,
                geocache_type, container_type, difficulty, terrain,
                cache_status, latitude, longitude, details_url,
                placed_date, owner_username, last_found_date,
                trackable_count, region, country, attributes, owner_guid
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (code) DO UPDATE SET
                name = EXCLUDED.name,
                premium_only = EXCLUDED.premium_only,
                favorite_points = EXCLUDED.favorite_points,
                geocache_type = EXCLUDED.geocache_type,
                container_type = EXCLUDED.container_type,
                difficulty = EXCLUDED.difficulty,
                terrain = EXCLUDED.terrain,
                cache_status = EXCLUDED.cache_status,
                city = CASE
                    WHEN caches.latitude IS DISTINCT FROM EXCLUDED.latitude
                      OR caches.longitude IS DISTINCT FROM EXCLUDED.longitude
                      OR caches.country IS DISTINCT FROM EXCLUDED.country
                    THEN NULL ELSE caches.city
                END,
                latitude = EXCLUDED.latitude,
                longitude = EXCLUDED.longitude,
                details_url = EXCLUDED.details_url,
                placed_date = EXCLUDED.placed_date,
                owner_username = EXCLUDED.owner_username,
                last_found_date = EXCLUDED.last_found_date,
                trackable_count = EXCLUDED.trackable_count,
                region = EXCLUDED.region,
                country = EXCLUDED.country,
                attributes = EXCLUDED.attributes,
                owner_guid = EXCLUDED.owner_guid
        """

        # 分批处理
        for i in range(0, len(caches), batch_size):
            batch = caches[i:i + batch_size]
            params = []
            for cache_data in batch:
                params.append((
                    cache_data['id'], cache_data['name'], cache_data['code'],
                    cache_data['premium_only'], cache_data['favorite_points'],
                    cache_data['geocache_type'], cache_data['container_type'],
                    cache_data['difficulty'], cache_data['terrain'],
                    cache_data['cache_status'], cache_data['latitude'],
                    cache_data['longitude'], cache_data['details_url'],
                    cache_data['placed_date'], cache_data['owner_username'],
                    cache_data['last_found_date'], cache_data['trackable_count'],
                    cache_data['region'], cache_data['country'],
                    json.dumps(cache_data['attributes']) if cache_data['attributes'] else None,
                    cache_data.get('owner_guid'),
                ))

            execute_batch(self.cursor, insert_query, params, page_size=25)

    def get_cache_statuses_batch(self, codes: List[str]) -> Dict[str, int]:
        """批量获取缓存状态"""
        if not codes:
            return {}

        # 分批查询，避免单次查询过大
        batch_size = 1000
        result = {}

        for i in range(0, len(codes), batch_size):
            batch_codes = codes[i:i + batch_size]
            placeholders = ','.join(['%s'] * len(batch_codes))

            def read_statuses():
                self.cursor.execute(f"""
                    SELECT code, cache_status FROM caches
                    WHERE code IN ({placeholders})
                """, batch_codes)
                return self.cursor.fetchall()

            result.update(retry_db_operation(self, read_statuses))

        return result

    def save_status_batch(self, updates):
        def write_batch():
            for code, status in updates:
                self.cursor.execute(
                    "UPDATE caches SET cache_status = %s WHERE code = %s", (status, code)
                )

        run_db_batch(self, write_batch)


    def missing_coordinate_codes(self):
        self.cursor.execute("""
            SELECT code FROM caches
            WHERE (latitude IS NULL OR longitude IS NULL)
              AND country IN ('China', 'Hong Kong', 'Macao', 'Taiwan')
            ORDER BY code
        """)
        return [row[0] for row in self.cursor.fetchall()]

    def save_coordinates(self, updates):
        run_db_batch(self, lambda: execute_batch(
            self.cursor,
            "UPDATE caches SET latitude = %s, longitude = %s, city = NULL, "
            "owner_guid = COALESCE(%s, owner_guid) WHERE code = %s "
            "AND (latitude IS NULL OR longitude IS NULL)",
            updates,
        ))
