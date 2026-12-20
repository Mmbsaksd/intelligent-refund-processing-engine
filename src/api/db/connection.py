# db/connection.py
import sqlite3
from backend_config import settings


def get_db_connection() -> sqlite3.Connection:
    busy_ms = int(settings.SQLITE_BUSY_TIMEOUT_MS)
    conn = sqlite3.connect(settings.DB_PATH, timeout=busy_ms / 1000.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute(f"PRAGMA busy_timeout={busy_ms};")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn
