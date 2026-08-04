import sqlite3
from concurrent.futures import ThreadPoolExecutor

from invoice_classifier.migrations.runner import run_migrations


def test_migrations_create_fresh_database_and_are_idempotent(tmp_path):
    path = tmp_path / "fresh.sqlite3"
    assert run_migrations(path) == ["0001_admin_schema", "0002_review_fields",
                                    "0003_reprocess_queue", "0004_backfill_documents",
                                    "0005_processing_requests", "0006_seed_historical_suppliers"]
    assert run_migrations(path) == []
    with sqlite3.connect(path) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"users", "communities", "mailboxes", "processed_attachments", "audit_log"} <= tables


def test_migration_preserves_legacy_attachment(tmp_path):
    path = tmp_path / "existing.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE processed_attachments(id INTEGER PRIMARY KEY,mailbox TEXT,
            uidvalidity TEXT,message_uid TEXT,attachment_sha256 TEXT,status TEXT,processed_at TEXT)""")
        db.execute("INSERT INTO processed_attachments VALUES (1,'old','1','2','hash','classified','2026-01-01')")
    run_migrations(path)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT attachment_sha256 FROM processed_attachments WHERE id=1").fetchone()[0] == "hash"


def test_concurrent_migration_start_is_serialized(tmp_path):
    path = tmp_path / "concurrent.sqlite3"
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: run_migrations(path), range(4)))
    assert sum(len(item) for item in results) == 6
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 6
