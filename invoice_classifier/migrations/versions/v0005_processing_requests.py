from __future__ import annotations

import sqlite3


VERSION = "0005_processing_requests"


def upgrade(connection: sqlite3.Connection) -> None:
    connection.executescript("""
    CREATE TABLE IF NOT EXISTS processing_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        requested_by INTEGER REFERENCES users(id),
        status TEXT NOT NULL DEFAULT 'pending',
        requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        claimed_at TEXT,
        finished_at TEXT,
        run_id INTEGER REFERENCES processing_runs(id),
        error_message TEXT
    );
    CREATE UNIQUE INDEX IF NOT EXISTS idx_one_pending_processing_request
        ON processing_requests(status) WHERE status='pending';
    """)
