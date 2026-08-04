from __future__ import annotations

import sqlite3

from .v0001_admin_schema import add_column


VERSION = "0002_review_fields"


def upgrade(connection: sqlite3.Connection) -> None:
    for definition in (
        "origin_type TEXT NOT NULL DEFAULT 'attachment'",
        "invoice_date TEXT", "invoice_number TEXT", "currency TEXT",
        "community_id INTEGER REFERENCES communities(id)",
        "supplier_id INTEGER REFERENCES suppliers(id)",
        "service_type_id INTEGER REFERENCES service_types(id)",
        "matched_fields_json TEXT", "classification_reasons_json TEXT",
        "automatic_result_json TEXT", "reviewed_by INTEGER REFERENCES users(id)",
        "reviewed_at TEXT",
    ):
        add_column(connection, "processed_attachments", definition)
