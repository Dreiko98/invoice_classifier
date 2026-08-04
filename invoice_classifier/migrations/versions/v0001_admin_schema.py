from __future__ import annotations

import sqlite3


VERSION = "0001_admin_schema"


def add_column(connection: sqlite3.Connection, table: str, definition: str) -> None:
    column = definition.split()[0]
    columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        connection.execute(f"ALTER TABLE {table} ADD COLUMN {definition}")


def upgrade(connection: sqlite3.Connection) -> None:
    connection.executescript("""
    CREATE TABLE IF NOT EXISTS processed_messages (
        mailbox TEXT NOT NULL,
        uidvalidity TEXT NOT NULL,
        message_uid TEXT NOT NULL,
        status TEXT NOT NULL,
        pdf_count INTEGER NOT NULL DEFAULT 0,
        error_message TEXT,
        processed_at TEXT NOT NULL,
        PRIMARY KEY (mailbox, uidvalidity, message_uid)
    );
    CREATE TABLE IF NOT EXISTS processed_attachments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        mailbox TEXT NOT NULL,
        uidvalidity TEXT NOT NULL,
        message_uid TEXT NOT NULL,
        message_id TEXT,
        sender TEXT,
        subject TEXT,
        received_at TEXT,
        original_filename TEXT,
        attachment_sha256 TEXT NOT NULL,
        community TEXT,
        confidence REAL,
        service_type TEXT,
        provider TEXT,
        amount TEXT,
        final_filename TEXT,
        destination_folder TEXT,
        output_path TEXT,
        status TEXT NOT NULL,
        error_message TEXT,
        processed_at TEXT NOT NULL,
        UNIQUE(mailbox, uidvalidity, message_uid, attachment_sha256)
    );
    CREATE INDEX IF NOT EXISTS idx_attachment_hash
        ON processed_attachments(attachment_sha256);

    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        display_name TEXT,
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        last_login_at TEXT
    );
    CREATE TABLE IF NOT EXISTS web_sessions (
        token_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        csrf_token TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        expires_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        ip_address TEXT,
        user_agent TEXT
    );
    CREATE TABLE IF NOT EXISTS login_attempts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT,
        ip_address TEXT NOT NULL,
        successful INTEGER NOT NULL,
        attempted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE INDEX IF NOT EXISTS idx_login_attempts_ip_time
        ON login_attempts(ip_address, attempted_at);

    CREATE TABLE IF NOT EXISTS communities (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        official_name TEXT NOT NULL,
        normalized_name TEXT NOT NULL,
        cif TEXT,
        main_address TEXT NOT NULL,
        postal_code TEXT,
        city TEXT,
        province TEXT,
        country TEXT NOT NULL DEFAULT 'España',
        president_name TEXT,
        president_email TEXT,
        president_phone TEXT,
        manager_name TEXT,
        internal_reference TEXT,
        notes TEXT,
        imap_folder_name TEXT,
        active INTEGER NOT NULL DEFAULT 1,
        start_date TEXT,
        end_date TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE INDEX IF NOT EXISTS idx_communities_active ON communities(active);
    CREATE TABLE IF NOT EXISTS community_aliases (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        community_id INTEGER NOT NULL REFERENCES communities(id) ON DELETE CASCADE,
        alias_type TEXT NOT NULL,
        value TEXT NOT NULL,
        normalized_value TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS community_identifiers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        community_id INTEGER NOT NULL REFERENCES communities(id) ON DELETE CASCADE,
        identifier_type TEXT NOT NULL,
        value TEXT NOT NULL,
        normalized_value TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(identifier_type, normalized_value)
    );

    CREATE TABLE IF NOT EXISTS service_types (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        normalized_name TEXT NOT NULL UNIQUE,
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS suppliers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        official_name TEXT NOT NULL,
        normalized_name TEXT NOT NULL,
        cif TEXT,
        main_service_type_id INTEGER REFERENCES service_types(id),
        address TEXT,
        email TEXT,
        phone TEXT,
        website TEXT,
        notes TEXT,
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS supplier_service_types (
        supplier_id INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,
        service_type_id INTEGER NOT NULL REFERENCES service_types(id) ON DELETE CASCADE,
        PRIMARY KEY(supplier_id, service_type_id)
    );
    CREATE TABLE IF NOT EXISTS supplier_aliases (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        supplier_id INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,
        alias_type TEXT NOT NULL,
        value TEXT NOT NULL,
        normalized_value TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS mailboxes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        descriptive_name TEXT NOT NULL,
        email TEXT NOT NULL UNIQUE,
        imap_host TEXT NOT NULL DEFAULT 'imap.ionos.es',
        imap_port INTEGER NOT NULL DEFAULT 993,
        use_ssl INTEGER NOT NULL DEFAULT 1,
        username TEXT NOT NULL,
        encrypted_password TEXT NOT NULL,
        input_folder TEXT NOT NULL DEFAULT 'INBOX',
        active INTEGER NOT NULL DEFAULT 1,
        archived_at TEXT,
        last_connection_at TEXT,
        last_connection_ok INTEGER,
        last_error TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS mailbox_folders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        mailbox_id INTEGER NOT NULL REFERENCES mailboxes(id) ON DELETE CASCADE,
        community_id INTEGER REFERENCES communities(id) ON DELETE SET NULL,
        purpose TEXT NOT NULL,
        folder_name TEXT NOT NULL,
        folder_path TEXT NOT NULL,
        delimiter TEXT,
        created_at TEXT,
        last_verified_at TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        UNIQUE(mailbox_id, purpose, community_id)
    );

    CREATE TABLE IF NOT EXISTS application_settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        value_type TEXT NOT NULL DEFAULT 'string',
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_by INTEGER REFERENCES users(id)
    );
    CREATE TABLE IF NOT EXISTS processing_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_uuid TEXT NOT NULL UNIQUE,
        trigger_type TEXT NOT NULL,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        status TEXT NOT NULL,
        mailboxes_count INTEGER NOT NULL DEFAULT 0,
        messages_reviewed INTEGER NOT NULL DEFAULT 0,
        documents_detected INTEGER NOT NULL DEFAULT 0,
        classified_count INTEGER NOT NULL DEFAULT 0,
        unclassified_count INTEGER NOT NULL DEFAULT 0,
        not_invoice_count INTEGER NOT NULL DEFAULT 0,
        review_count INTEGER NOT NULL DEFAULT 0,
        duplicate_count INTEGER NOT NULL DEFAULT 0,
        error_count INTEGER NOT NULL DEFAULT 0,
        openai_input_tokens INTEGER NOT NULL DEFAULT 0,
        openai_output_tokens INTEGER NOT NULL DEFAULT 0,
        error_message TEXT
    );
    CREATE TABLE IF NOT EXISTS worker_locks (
        name TEXT PRIMARY KEY,
        owner TEXT NOT NULL,
        acquired_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS invoice_documents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        processed_attachment_id INTEGER REFERENCES processed_attachments(id),
        origin_type TEXT NOT NULL,
        original_filename TEXT,
        mime_type TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        normalized_body_hash TEXT,
        size_bytes INTEGER NOT NULL,
        original_path TEXT,
        normalized_pdf_path TEXT,
        status TEXT NOT NULL,
        extractor_version TEXT,
        prompt_version TEXT,
        classifier_version TEXT,
        reprocess_reason TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE INDEX IF NOT EXISTS idx_invoice_documents_hash ON invoice_documents(sha256);
    CREATE TABLE IF NOT EXISTS invoice_extractions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        document_id INTEGER NOT NULL REFERENCES invoice_documents(id) ON DELETE CASCADE,
        provider_text TEXT,
        provider_cif TEXT,
        service_type_text TEXT,
        supply_address TEXT,
        community_name_text TEXT,
        community_cif TEXT,
        postal_code TEXT,
        cups TEXT,
        contract_number TEXT,
        customer_reference TEXT,
        invoice_number TEXT,
        invoice_date TEXT,
        billing_period TEXT,
        amount TEXT,
        currency TEXT,
        raw_json TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS classification_decisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        document_id INTEGER NOT NULL REFERENCES invoice_documents(id) ON DELETE CASCADE,
        community_id INTEGER REFERENCES communities(id),
        supplier_id INTEGER REFERENCES suppliers(id),
        service_type_id INTEGER REFERENCES service_types(id),
        confidence REAL NOT NULL,
        decision TEXT NOT NULL,
        matched_fields_json TEXT,
        reasons_json TEXT,
        automatic INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS manual_reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        document_id INTEGER NOT NULL REFERENCES invoice_documents(id) ON DELETE CASCADE,
        status TEXT NOT NULL DEFAULT 'pending',
        reason TEXT,
        original_decision_json TEXT,
        corrected_fields_json TEXT,
        reviewed_by INTEGER REFERENCES users(id),
        reviewed_at TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS audit_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER REFERENCES users(id),
        action TEXT NOT NULL,
        entity_type TEXT NOT NULL,
        entity_id TEXT,
        old_values_json TEXT,
        new_values_json TEXT,
        ip_address TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE INDEX IF NOT EXISTS idx_documents_status ON invoice_documents(status);
    CREATE INDEX IF NOT EXISTS idx_reviews_status ON manual_reviews(status);
    CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_log(created_at);
    """)

    for name, label in (
        ("agua", "Agua"), ("luz", "Luz"), ("gas", "Gas"),
        ("telecomunicaciones", "Telecomunicaciones"), ("seguros", "Seguros"),
        ("mantenimiento", "Mantenimiento"), ("ascensores", "Ascensores"),
        ("limpieza", "Limpieza"), ("automocion", "Automoción"), ("otros", "Otros"),
    ):
        connection.execute(
            "INSERT OR IGNORE INTO service_types(name, normalized_name) VALUES (?, ?)",
            (label, name),
        )
    defaults = {
        "storage.root": "/app/data",
        "storage.classified_dir": "comunidades",
        "storage.unclassified_dir": "unclassified",
        "storage.temp_dir": "incoming",
        "storage.layout": "community_year_month",
        "storage.filename_pattern": "{year_month}_{service}_{provider}.pdf",
        "storage.enabled": "true",
        "classification.threshold": "0.92",
    }
    for key, value in defaults.items():
        connection.execute(
            "INSERT OR IGNORE INTO application_settings(key, value) VALUES (?, ?)",
            (key, value),
        )

    for table, columns in {
        "processed_messages": [
            "status TEXT", "pdf_count INTEGER NOT NULL DEFAULT 0", "error_message TEXT",
            "processed_at TEXT",
            "mailbox_id INTEGER REFERENCES mailboxes(id)",
            "message_id_header TEXT", "sender TEXT", "reply_to TEXT", "recipients TEXT",
            "subject TEXT", "received_at TEXT", "body_text TEXT", "body_hash TEXT",
            "message_status TEXT NOT NULL DEFAULT 'new'",
            "imap_move_status TEXT NOT NULL DEFAULT 'not_required'",
            "imap_destination TEXT", "run_id INTEGER REFERENCES processing_runs(id)",
        ],
        "processed_attachments": [
            "message_id TEXT", "sender TEXT", "subject TEXT", "received_at TEXT",
            "original_filename TEXT", "community TEXT", "confidence REAL", "service_type TEXT",
            "provider TEXT", "amount TEXT", "final_filename TEXT", "destination_folder TEXT",
            "output_path TEXT", "error_message TEXT", "processed_at TEXT",
            "document_type TEXT NOT NULL DEFAULT 'pdf'", "mime_type TEXT",
            "size_bytes INTEGER", "extractor_version TEXT", "prompt_version TEXT",
            "classifier_version TEXT", "reprocess_reason TEXT",
        ],
    }.items():
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if exists:
            for definition in columns:
                add_column(connection, table, definition)
