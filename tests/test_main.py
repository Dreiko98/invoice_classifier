from invoice_classifier.config import MailboxConfig
from invoice_classifier.message_parser import ParsedAttachment, ParsedMessage
from invoice_classifier.storage import ProcessingRepository
from email.message import EmailMessage
from types import SimpleNamespace
from invoice_classifier import main
from invoice_classifier.models import InvoiceData, ProcessingResult
from decimal import Decimal
from pathlib import Path


def test_failure_in_one_mailbox_does_not_stop_another(monkeypatch):
    called = []

    def fake_process(_settings, mailbox, _repository, _processor, **_kwargs):
        called.append(mailbox.email)
        if mailbox.email == "bad@example.com":
            raise ConnectionError("fallo esperado")
        return 1

    monkeypatch.setattr(main, "process_mailbox", fake_process)
    mailboxes = (MailboxConfig("bad@example.com", "secret"),
                 MailboxConfig("good@example.com", "secret"))
    main.run_cycle(object(), mailboxes, object(), object())  # type: ignore[arg-type]
    assert called == ["bad@example.com", "good@example.com"]


def test_duplicate_pdf_does_not_call_processor(tmp_path):
    repository = ProcessingRepository(tmp_path / "db.sqlite3")
    metadata = dict(message_id=None, sender=None, subject=None, received_at=None,
                    filename="original.pdf", digest="same-hash")
    repository.register_downloaded(
        mailbox="first@example.com", uidvalidity="1", uid="1", **metadata
    )
    repository.set_status("first@example.com", "1", "1", "same-hash", "classified")

    class Client:
        mailbox = MailboxConfig("second@example.com", "secret")
        uidvalidity = "2"

    class Processor:
        def process(self, *_args):
            raise AssertionError("Un duplicado no debe llegar al pipeline")

    attachment = ParsedAttachment("reenviada.pdf", "reenviada.pdf", b"same", "same-hash")
    message = ParsedMessage(None, None, None, None, (attachment,))
    main.process_attachment(
        client=Client(), repository=repository, processor=Processor(),  # type: ignore[arg-type]
        message=message, attachment=attachment, uid="99", index=1, data_dir=tmp_path,
    )
    with repository.connect() as connection:
        row = connection.execute(
            "SELECT status FROM processed_attachments WHERE mailbox='second@example.com'"
        ).fetchone()
    assert row["status"] == "duplicate"


def test_dry_run_does_not_mutate_mail_or_repository(monkeypatch, tmp_path):
    message = EmailMessage()
    message["Subject"] = "Dry run"
    message.set_content("Factura")
    message.add_attachment(b"pdf", maintype="application", subtype="pdf", filename="one.pdf")

    class FakeImapClient:
        marked = False
        moved = False

        def __init__(self, *_args):
            self.mailbox = MailboxConfig("one@example.com", "secret")
            self.uidvalidity = "100"

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def list_uids(self):
            return ["1"]

        def fetch_message(self, _uid):
            return message.as_bytes()

        def mark_seen(self, _uid):
            type(self).marked = True

        def move(self, _uid, _folder):
            type(self).moved = True

    monkeypatch.setattr(main, "ImapClient", FakeImapClient)
    repository = ProcessingRepository(tmp_path / "db.sqlite3")
    settings = SimpleNamespace(
        imap_host="host", imap_port=993, imap_use_ssl=True, imap_folder="INBOX",
        imap_max_retries=1, imap_retry_delay=0, data_dir=tmp_path,
    )
    client = FakeImapClient()
    main.process_mailbox(settings, client.mailbox, repository, object(),
                         dry_run=True, max_emails=None)  # type: ignore[arg-type]
    with repository.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM processed_messages").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM processed_attachments").fetchone()[0] == 0
    assert not FakeImapClient.marked
    assert not FakeImapClient.moved
    assert not list(tmp_path.rglob("*.pdf"))


def test_changed_extractor_version_allows_controlled_reprocess(tmp_path):
    repository = ProcessingRepository(tmp_path / "db.sqlite3")
    metadata = dict(message_id=None, sender=None, subject=None, received_at=None,
                    filename="old.pdf", digest="version-hash")
    repository.register_downloaded(mailbox="first@example.com", uidvalidity="1", uid="1", **metadata)
    repository.set_status("first@example.com", "1", "1", "version-hash", "classified")
    with repository.connect() as db:
        db.execute("UPDATE processed_attachments SET extractor_version='old-v0' WHERE mailbox='first@example.com'")

    class Client:
        mailbox = MailboxConfig("second@example.com", "secret")
        uidvalidity = "2"

    class Processor:
        calls = 0

        def process(self, path, _name, *, context=""):
            self.calls += 1
            return ProcessingResult(Path(path), "classified",
                InvoiceData("Provider", "agua", "Address", Decimal("1"), "2026-08-01"),
                "Community", 99)

    processor = Processor()
    attachment = ParsedAttachment("new.pdf", "new.pdf", b"%PDF-new", "version-hash")
    main.process_attachment(client=Client(), repository=repository, processor=processor,
        message=ParsedMessage(None, None, "Factura", None, (attachment,)), attachment=attachment,
        uid="2", index=1, data_dir=tmp_path)
    assert processor.calls == 1
