"""SQLite connection lifecycle, locking, and atomic transaction helpers."""
import sqlite3
import threading
from contextlib import contextmanager
from app.core.config import settings


class DatabaseManager:
    """Thread-safe SQLite manager with WAL, foreign keys, and explicit BEGIN IMMEDIATE transactions."""

    def __init__(self, db_path: str | None = None):
        self._db_path = db_path or settings.db_path
        self._lock = threading.RLock()
        self._conn = self._connect(self._db_path)

    def _connect(self, path: str) -> sqlite3.Connection:
        timeout_s = max(1.0, settings.sqlite_busy_timeout_ms / 1000.0)
        conn = sqlite3.connect(
            path,
            check_same_thread=False,
            timeout=timeout_s,
            isolation_level=None,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(f"PRAGMA busy_timeout = {settings.sqlite_busy_timeout_ms}")
        if path != ":memory:" and not path.startswith("file::memory:"):
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    @property
    def conn(self) -> sqlite3.Connection:
        return self._conn

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    def fetchone(self, sql: str, *args) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, args).fetchone()

    def fetchall(self, sql: str, *args) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, args).fetchall()

    @contextmanager
    def transaction(self):
        """Execute a block inside an atomic BEGIN IMMEDIATE transaction."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                try:
                    self._conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            else:
                self._conn.execute("COMMIT")

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None


db_manager = DatabaseManager()
