from decimal import Decimal
from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace

from invoice_classifier import main
from invoice_classifier.config import MailboxConfig
from invoice_classifier.models import InvoiceData, ProcessingResult
from invoice_classifier.storage import ProcessingRepository


def raw_message(names):
    message = EmailMessage()
    message["Subject"] = "Facturas adjuntas"
    message.set_content("Se adjuntan facturas de suministro")
    for name in names:
        message.add_attachment(b"%PDF-valid-" + name.encode(), maintype="application", subtype="pdf", filename=name)
    return message.as_bytes()


class FakeClient:
    raw = b""
    moved = []
    seen = []

    def __init__(self, *_args):
        self.mailbox = MailboxConfig("box@example.com", "secret")
        self.uidvalidity = "100"
        self.delimiter = "/"

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def list_uids(self):
        return ["1"]

    def fetch_message(self, _uid):
        return self.raw

    def mark_seen(self, uid):
        self.seen.append(uid)

    def move(self, uid, folder):
        self.moved.append((uid, folder))


class Processor:
    supplier_resolver = None

    def __init__(self, communities):
        self.communities = iter(communities)

    def process(self, path, _name, *, context=""):
        community = next(self.communities)
        invoice = InvoiceData("Proveedor", "agua", "Calle", Decimal("1"), "2026-08-01")
        return ProcessingResult(Path(path), "classified" if community else "unclassified",
                                invoice, community, 99 if community else 10)


def settings(tmp_path):
    return SimpleNamespace(imap_host="host", imap_port=993, imap_use_ssl=True,
        imap_folder="INBOX", imap_max_retries=1, imap_retry_delay=0,
        data_dir=tmp_path, max_attachment_bytes=10000)


def run_policy(monkeypatch, tmp_path, communities):
    FakeClient.raw = raw_message([f"factura-{index}.pdf" for index in range(len(communities))])
    FakeClient.moved, FakeClient.seen = [], []
    monkeypatch.setattr(main, "ImapClient", FakeClient)
    repository = ProcessingRepository(tmp_path / "db.sqlite3")
    main.process_mailbox(settings(tmp_path), MailboxConfig("box@example.com", "secret"),
                         repository, Processor(communities), dry_run=False, max_emails=None)
    return repository


def test_multiple_documents_same_community_move_and_mark_seen(monkeypatch, tmp_path):
    run_policy(monkeypatch, tmp_path, ["CP Uno", "CP Uno"])
    assert FakeClient.seen == ["1"]
    assert FakeClient.moved == [("1", "Facturas/cp-uno")]


def test_documents_from_different_communities_go_to_review_unseen(monkeypatch, tmp_path):
    repository = run_policy(monkeypatch, tmp_path, ["CP Uno", "CP Dos"])
    assert FakeClient.seen == []
    assert FakeClient.moved == [("1", "Facturas/Pendientes de revisión")]
    with repository.connect() as db:
        assert db.execute("SELECT status FROM processed_messages").fetchone()[0] == "needs_review"


def test_unknown_community_goes_to_unclassified_folder_unseen(monkeypatch, tmp_path):
    run_policy(monkeypatch, tmp_path, [None])
    assert FakeClient.seen == []
    assert FakeClient.moved == [("1", "Facturas/Sin clasificar")]


def test_corrupt_pdf_is_recorded_as_error_and_moved_to_errors(monkeypatch, tmp_path):
    message = EmailMessage()
    message["Subject"] = "Factura adjunta"
    message.set_content("Factura de suministro")
    message.add_attachment(b"not-really-pdf", maintype="application", subtype="pdf", filename="factura.pdf")
    FakeClient.raw, FakeClient.moved, FakeClient.seen = message.as_bytes(), [], []
    monkeypatch.setattr(main, "ImapClient", FakeClient)
    repository = ProcessingRepository(tmp_path / "db.sqlite3")
    main.process_mailbox(settings(tmp_path), MailboxConfig("box@example.com", "secret"),
                         repository, Processor(["CP Uno"]), dry_run=False, max_emails=None)
    assert FakeClient.moved == [("1", "Facturas/Errores")]
    assert FakeClient.seen == []
    with repository.connect() as db:
        assert db.execute("SELECT status FROM processed_attachments").fetchone()[0] == "error"
