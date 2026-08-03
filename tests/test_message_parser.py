from email.message import EmailMessage

from invoice_classifier.message_parser import parse_message


def message_bytes(attachments):
    message = EmailMessage()
    message["From"] = "proveedor@example.com"
    message["To"] = "facturas@example.com"
    message["Subject"] = "Facturas"
    message.set_content("Adjuntos")
    for payload, filename in attachments:
        kwargs = {"maintype": "application", "subtype": "pdf"}
        if filename is not None:
            kwargs["filename"] = filename
        message.add_attachment(payload, **kwargs)
    return message.as_bytes()


def test_message_with_one_pdf():
    parsed = parse_message(message_bytes([(b"%PDF-one", "factura.pdf")]))
    assert len(parsed.attachments) == 1
    assert parsed.attachments[0].original_filename == "factura.pdf"


def test_message_with_multiple_pdfs():
    parsed = parse_message(message_bytes([(b"one", "a.pdf"), (b"two", "b.pdf")]))
    assert [item.original_filename for item in parsed.attachments] == ["a.pdf", "b.pdf"]


def test_message_without_pdf():
    message = EmailMessage()
    message.set_content("Sin adjuntos")
    assert parse_message(message.as_bytes()).attachments == ()


def test_special_filename_is_preserved_and_sanitized():
    attachment = parse_message(message_bytes([(b"one", "Facturación Nº 1 (julio).pdf")])).attachments[0]
    assert attachment.original_filename == "Facturación Nº 1 (julio).pdf"
    assert attachment.safe_filename.endswith(".pdf")
    assert "/" not in attachment.safe_filename


def test_unnamed_pdf_gets_deterministic_name():
    attachment = parse_message(message_bytes([(b"one", None)])).attachments[0]
    assert attachment.original_filename.startswith("adjunto-sin-nombre-")
    assert attachment.original_filename.endswith(".pdf")
