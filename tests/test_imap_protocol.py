from invoice_classifier.config import MailboxConfig
from invoice_classifier.imap_client import ImapClient


class Connection:
    capabilities = (b"IMAP4rev1",)

    def __init__(self):
        self.calls = []
        self.create_status = "OK"

    def uid(self, *args):
        self.calls.append(args)
        if args[0] == "fetch":
            return "OK", [(b"header", b"message")]
        if args[0] == "search":
            return "OK", [b"12"]
        return "OK", []

    def list(self, *args):
        self.calls.append(("list", *args))
        return "OK", [b'(\\HasNoChildren) "." ""']

    def create(self, folder):
        self.calls.append(("create", folder))
        return self.create_status, []

    def expunge(self):
        self.calls.append(("expunge",))


def client_with_connection():
    client = ImapClient("host", 993, True, MailboxConfig("a@example.com", "secret"))
    client.connection = Connection()
    return client


def test_fetch_uses_body_peek_and_message_id_search():
    client = client_with_connection()
    assert client.fetch_message("1") == b"message"
    assert client.connection.calls[0] == ("fetch", "1", "(BODY.PEEK[])")
    assert client.find_uid_by_message_id("<one@example>") == "12"


def test_delimiter_discovery_uses_rfc_compatible_list_defaults():
    client = client_with_connection()
    assert client._read_delimiter() == "."
    assert ("list",) in client.connection.calls


def test_dot_delimiter_creates_hierarchy_and_moves_safely():
    client = client_with_connection()
    client.delimiter = "."
    client.move("7", "Facturas/Comunidad Á")
    assert ("create", '"Facturas"') in client.connection.calls
    assert ("create", '"Facturas.Comunidad &AME-"') in client.connection.calls
    assert ("COPY", "7", '"Facturas.Comunidad &AME-"') in client.connection.calls
    assert ("store", "7", "+FLAGS", "(\\Deleted)") in client.connection.calls
    assert ("expunge",) in client.connection.calls


def test_existing_folder_is_accepted():
    client = client_with_connection()
    client.connection.create_status = "NO"
    assert client.ensure_folder("Facturas/Existente") == '"Facturas/Existente"'


def test_folder_with_spaces_and_accents_is_quoted_and_modified_utf7_encoded():
    client = client_with_connection()
    destination = client.ensure_folder("Facturas/Pendientes de revisión")
    assert destination == '"Facturas/Pendientes de revisi&APM-n"'
    assert ("create", '"Facturas/Pendientes de revisi&APM-n"') in client.connection.calls
