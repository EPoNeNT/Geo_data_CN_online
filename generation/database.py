"""Database connection lifecycle and query execution."""
import logging
from typing import Dict, List

from psycopg2.extras import RealDictCursor

from runtime_utils import PostgresManager

logger = logging.getLogger(__name__)


class DatabaseMixin(PostgresManager):
    connection_options = {"cursor_factory": RealDictCursor}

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
        if self.conn is None or self.conn.closed:
            self.reconnect()
            return
        try:
            self.conn.rollback()
            self.cursor.execute("SELECT 1")
            self.cursor.fetchone()
        except Exception as error:
            logger.warning("Reconnecting before avatar cache write (%s)", type(error).__name__)
            self.reconnect()
