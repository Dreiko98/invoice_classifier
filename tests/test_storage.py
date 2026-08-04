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


def test_reused_uid_with_different_uidvalidity_is_independent(tmp_path):
    repository = ProcessingRepository(tmp_path / "db.sqlite3")
    repository.register_downloaded(mailbox="one@example.com", uidvalidity="old", uid="42", **META)
    repository.register_downloaded(mailbox="one@example.com", uidvalidity="new", uid="42", **META)
    with repository.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM processed_attachments").fetchone()[0] == 2


def test_duplicate_hash_is_detected_after_completion(tmp_path):
    repository = ProcessingRepository(tmp_path / "db.sqlite3")
    repository.register_downloaded(mailbox="one@example.com", uidvalidity="1", uid="1", **META)
    repository.set_status("one@example.com", "1", "1", "abc", "classified")
    assert repository.find_completed_hash("abc") is not None


def test_image_and_email_body_hashes_use_same_global_deduplication(tmp_path):
    repository = ProcessingRepository(tmp_path / "db.sqlite3")
    for index, (kind, digest) in enumerate((("image", "image-hash"), ("email_body", "body-hash")), 1):
        repository.register_downloaded(mailbox="one@example.com", uidvalidity="1", uid=str(index),
            document_type=kind, mime_type="image/png" if kind == "image" else "application/pdf",
            **{**META, "digest": digest})
        repository.set_status("one@example.com", "1", str(index), digest, "classified")
        assert repository.find_completed_hash(digest) is not None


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


def test_not_invoice_can_be_explicitly_queued_again(tmp_path):
    repository = ProcessingRepository(tmp_path / "db.sqlite3")
    repository.record_message("box@example.com", "10", "20", "not_invoice", 0)
    assert repository.is_message_terminal("box@example.com", "10", "20")
    with repository.connect() as db:
        db.execute("UPDATE processed_messages SET status='reprocess_requested' WHERE mailbox='box@example.com'")
    assert repository.is_message_forced("box@example.com", "10", "20")
    assert not repository.is_message_terminal("box@example.com", "10", "20")
