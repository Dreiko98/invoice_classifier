from invoice_classifier.storage import ProcessingRepository
import sqlite3


META = dict(message_id="<one@example>", sender="sender@example.com", subject="Factura",
            received_at="2026-08-03T10:00:00+00:00", filename="factura.pdf", digest="abc")


def test_same_uid_in_two_mailboxes_is_independent(tmp_path):
    repository = ProcessingRepository(tmp_path / "db.sqlite3")
    repository.register_downloaded(mailbox="one@example.com", uidvalidity="1", uid="42", **META)
    repository.register_downloaded(mailbox="two@example.com", uidvalidity="1", uid="42", **META)
    with repository.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM processed_attachments").fetchone()[0] == 2


def test_duplicate_hash_is_detected_after_completion(tmp_path):
    repository = ProcessingRepository(tmp_path / "db.sqlite3")
    repository.register_downloaded(mailbox="one@example.com", uidvalidity="1", uid="1", **META)
    repository.set_status("one@example.com", "1", "1", "abc", "classified")
    assert repository.find_completed_hash("abc") is not None


def test_legacy_hashes_are_migrated_for_deduplication(tmp_path):
    path = tmp_path / "db.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("""CREATE TABLE processing_log (
            id INTEGER PRIMARY KEY, archivo TEXT, fecha_procesado TEXT,
            comunidad_asignada TEXT, confianza REAL, carpeta_destino TEXT,
            archivo_destino TEXT, content_hash TEXT)""")
        connection.execute("INSERT INTO processing_log VALUES (1, ?, ?, ?, ?, ?, ?, ?)",
                           ("old.pdf", "2026-08-03", "Community", 99.0,
                            "/data/community", "final.pdf", "legacy-hash"))
    repository = ProcessingRepository(path)
    assert repository.find_completed_hash("legacy-hash") is not None
