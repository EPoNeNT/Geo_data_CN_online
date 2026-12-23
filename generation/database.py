"""Database connection lifecycle and query execution."""
import logging
from typing import Dict, List

from psycopg2.extras import RealDictCursor

from runtime_utils import connect_postgres

logger = logging.getLogger(__name__)


class DatabaseMixin:
    def connect(self):
        """Connect to database."""
        self.conn = connect_postgres(
            self.database_url,
            logger=logger,
            connect_timeout=10,
            cursor_factory=RealDictCursor,
        )
        self.cursor = self.conn.cursor()
        logger.info("Database connection established")

    def close(self):
        """Close database connection."""
        if self.cursor:
            self.cursor.close()
        if self.conn:
            self.conn.close()
        logger.info("Database connection closed")

    def execute_query(self, query: str, params: tuple = None) -> List[Dict]:
        """Execute a query and return results as list of dicts."""
        try:
            self.cursor.execute(query, params)
            return [dict(row) for row in self.cursor.fetchall()]
        except Exception as e:
            logger.error(f"Query execution failed: {e}")
            raise

    def execute_write(self, query: str, params: tuple = None):
        """Execute a write query and commit it."""
        try:
            self.cursor.execute(query, params)
            self.conn.commit()
        except Exception as e:
            if self.conn:
                self.conn.rollback()
            logger.error(f"Write execution failed: {e}")
            raise

    def ensure_live_connection(self):
        """Reconnect before avatar cache writes if the database connection went idle."""
        try:
            if not self.conn or self.conn.closed:
                self.connect()
                return

            self.conn.rollback()
            self.cursor.execute("SELECT 1")
            self.cursor.fetchone()
        except Exception as e:
            logger.warning(f"Database connection stale before avatar cache write, reconnecting: {e}")
            try:
                if self.cursor:
                    self.cursor.close()
            except Exception:
                pass
            try:
                if self.conn:
                    self.conn.close()
            except Exception:
                pass
            self.conn = None
            self.cursor = None
            self.connect()
