from __future__ import annotations

import importlib
import pkgutil
import sqlite3
import fcntl
from pathlib import Path

from . import versions


def connect_database(path: Path, *, autocommit: bool = False) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=30, isolation_level=None if autocommit else "")
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=30000")
    connection.execute("PRAGMA foreign_keys=ON")
    try:
        connection.execute("PRAGMA journal_mode=WAL")
    except sqlite3.OperationalError as error:
        # Otro proceso puede estar activando WAL en el primer arranque.
        if "locked" not in str(error).casefold():
            connection.close()
            raise
    return connection


def run_migrations(path: Path) -> list[str]:
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".migrate.lock")
    with lock_path.open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            return _run_migrations_locked(path)
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _run_migrations_locked(path: Path) -> list[str]:
    applied_now: list[str] = []
    with connect_database(path) as connection:
        connection.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        applied = {row[0] for row in connection.execute("SELECT version FROM schema_migrations")}
        modules = sorted(
            item.name for item in pkgutil.iter_modules(versions.__path__)
            if item.name.startswith("v")
        )
        for name in modules:
            module = importlib.import_module(f"{versions.__name__}.{name}")
            version = module.VERSION
            if version in applied:
                continue
            module.upgrade(connection)
            connection.execute("INSERT OR IGNORE INTO schema_migrations(version) VALUES (?)", (version,))
            applied_now.append(version)
    return applied_now
