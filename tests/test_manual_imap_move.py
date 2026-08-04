from cryptography.fernet import Fernet

from invoice_classifier.admin_repository import AdminRepository
from invoice_classifier.security import SecretBox
from invoice_classifier.webapp import _move_reviewed_message


def test_manual_correction_moves_message_by_message_id(monkeypatch, tmp_path):
    key = Fernet.generate_key().decode()
    secrets = SecretBox(key)
    repo = AdminRepository(tmp_path / "db.sqlite3")
    repo.save_community({"official_name": "CP Uno", "main_address": "Calle 1",
                         "imap_folder_name": "cp-uno-estable", "active": True})
    repo.save_mailbox({"descriptive_name": "Box", "email": "box@example.com",
        "imap_host": "host", "imap_port": 993, "use_ssl": True,
        "username": "box@example.com", "input_folder": "INBOX", "active": True},
        secrets.encrypt("imap-secret"))
    with repo.connect() as db:
        db.execute("""INSERT INTO processed_messages(mailbox,uidvalidity,message_uid,status,pdf_count,
            processed_at,imap_destination) VALUES ('box@example.com','1','2','needs_review',1,
            '2026-08-03','Facturas/Pendientes de revisión')""")

    class FakeImap:
        marked = []
        moved = []
        def __init__(self, *_args): pass
        def __enter__(self): return self
        def __exit__(self, *_args): return None
        def find_uid_by_message_id(self, message_id):
            assert message_id == "<invoice@example>"
            return "99"
        def mark_seen(self, uid): self.marked.append(uid)
        def move(self, uid, folder): self.moved.append((uid, folder))

    monkeypatch.setattr("invoice_classifier.webapp.ImapClient", FakeImap)
    attachment = {"mailbox": "box@example.com", "uidvalidity": "1", "message_uid": "2",
                  "message_id": "<invoice@example>"}
    _move_reviewed_message(repo, secrets, attachment, "CP Uno")
    assert FakeImap.marked == ["99"]
    assert FakeImap.moved == [("99", "Facturas/cp-uno-estable")]
    with repo.connect() as db:
        row = db.execute("SELECT imap_move_status,imap_destination FROM processed_messages").fetchone()
    assert tuple(row) == ("moved", "Facturas/cp-uno-estable")
