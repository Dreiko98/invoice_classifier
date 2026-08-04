from invoice_classifier.admin_repository import AdminRepository
from invoice_classifier.config import MailboxConfig
from invoice_classifier.main import load_mailboxes, process_reprocess_queue
from invoice_classifier.security import SecretBox
from invoice_classifier.storage import ProcessingRepository
from invoice_classifier.models import InvoiceData, ProcessingResult
from cryptography.fernet import Fernet
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace


def test_worker_lease_prevents_concurrent_cycle(tmp_path):
    repo = AdminRepository(tmp_path / "db.sqlite3")
    assert repo.acquire_lock("invoice-worker", "one", 600)
    assert not repo.acquire_lock("invoice-worker", "two", 600)
    repo.release_lock("invoice-worker", "one")
    assert repo.acquire_lock("invoice-worker", "two", 600)


def test_manual_request_is_persistent_and_claimed_once(tmp_path):
    repo = AdminRepository(tmp_path / "db.sqlite3")
    user_id = repo.create_admin("admin", "very-secure-password")
    assert repo.request_processing(user_id)
    assert not repo.request_processing(user_id)
    assert repo.has_processing_request()
    request_id = repo.claim_processing_request()
    assert request_id is not None
    assert repo.claim_processing_request() is None
    repo.finish_processing_request(request_id, "completed", None)
    assert not repo.has_processing_request()


def test_inactive_database_mailbox_is_not_loaded(monkeypatch, tmp_path):
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("APP_MASTER_KEY", key)
    repo = AdminRepository(tmp_path / "db.sqlite3")
    box = SecretBox(key)
    common = {"imap_host": "host", "imap_port": 993, "use_ssl": True,
              "input_folder": "INBOX"}
    repo.save_mailbox({**common, "descriptive_name": "Active", "email": "active@example.com",
        "username": "active@example.com", "active": True}, box.encrypt("one"))
    repo.save_mailbox({**common, "descriptive_name": "Inactive", "email": "inactive@example.com",
        "username": "inactive@example.com", "active": False}, box.encrypt("two"))
    loaded = load_mailboxes(SimpleNamespace(mailboxes=()), repo)
    assert [item.email for item in loaded] == ["active@example.com"]


def test_reprocess_queue_runs_once(tmp_path):
    processing = ProcessingRepository(tmp_path / "db.sqlite3")
    admin = AdminRepository(tmp_path / "db.sqlite3")
    source = tmp_path / "invoice.pdf"
    source.write_bytes(b"%PDF-test")
    processing.register_downloaded(mailbox="box@example.com", uidvalidity="1", uid="2",
        message_id=None, sender=None, subject="Factura", received_at=None,
        filename="invoice.pdf", digest="queue-hash")
    with processing.connect() as db:
        attachment_id = db.execute("SELECT id FROM processed_attachments").fetchone()[0]
        db.execute("UPDATE processed_attachments SET output_path=?,status='needs_review' WHERE id=?",
                   (str(source), attachment_id))
        db.execute("INSERT INTO reprocess_queue(attachment_id,reason) VALUES (?,'test')", (attachment_id,))

    class Processor:
        def process(self, path, _name, *, context=""):
            return ProcessingResult(Path(path), "classified",
                InvoiceData("Provider", "agua", "Address", Decimal("1"), "2026-08-01"),
                "Community", 99)

    process_reprocess_queue(admin, processing, Processor())
    with admin.connect() as db:
        assert db.execute("SELECT status FROM reprocess_queue").fetchone()[0] == "completed"


def test_configured_imap_folder_survives_community_rename(tmp_path):
    admin = AdminRepository(tmp_path / "db.sqlite3")
    row_id = admin.save_community({"official_name": "Nombre antiguo", "main_address": "Calle 1",
                                   "imap_folder_name": "carpeta-estable", "active": True})
    admin.save_community({"official_name": "Nombre nuevo", "main_address": "Calle 1",
                          "imap_folder_name": "carpeta-estable", "active": True}, row_id)
    processing = ProcessingRepository(tmp_path / "db.sqlite3")
    assert processing.community_imap_folder("Nombre nuevo") == "carpeta-estable"
