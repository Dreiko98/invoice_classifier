from __future__ import annotations

import sqlite3


VERSION = "0003_reprocess_queue"


def upgrade(connection: sqlite3.Connection) -> None:
    connection.executescript("""
    CREATE TABLE IF NOT EXISTS reprocess_queue (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        attachment_id INTEGER NOT NULL REFERENCES processed_attachments(id),
        requested_by INTEGER REFERENCES users(id),
        reason TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        started_at TEXT,
        finished_at TEXT,
        error_message TEXT
    );
    CREATE UNIQUE INDEX IF NOT EXISTS idx_reprocess_one_pending
        ON reprocess_queue(attachment_id) WHERE status IN ('pending','processing');
    """)
