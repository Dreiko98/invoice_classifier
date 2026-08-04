from email.message import EmailMessage

from invoice_classifier.main import body_as_attachment, message_is_invoice_candidate, message_preclassification
from invoice_classifier.main import validate_document
from invoice_classifier.message_parser import parse_message
from invoice_classifier.message_parser import ParsedAttachment
from PIL import Image
from io import BytesIO


def test_html_body_is_sanitized_to_plain_text():
    message = EmailMessage()
    message["Subject"] = "Factura de agua"
    message["Reply-To"] = "billing@example.com"
    message["To"] = "community@example.com"
    message.set_content("<p>Factura <b>número 42</b></p><script>bad()</script>", subtype="html")
    parsed = parse_message(message.as_bytes())
    assert "Factura" in parsed.body_text
    assert "bad()" not in parsed.body_text
    assert parsed.reply_to == "billing@example.com"
    assert parsed.recipients == "community@example.com"


def test_image_attachment_is_supported():
    message = EmailMessage()
    message.set_content("Factura adjunta")
    message.add_attachment(b"image", maintype="image", subtype="png", filename="factura.png")
    parsed = parse_message(message.as_bytes())
    assert parsed.attachments[0].document_type == "image"
    assert parsed.attachments[0].mime_type == "image/png"


def test_message_with_pdf_and_image_keeps_both_documents():
    message = EmailMessage()
    message.set_content("Factura adjunta")
    message.add_attachment(b"%PDF-one", maintype="application", subtype="pdf", filename="invoice.pdf")
    buffer = BytesIO()
    Image.new("RGB", (2, 2), "white").save(buffer, format="PNG")
    message.add_attachment(buffer.getvalue(), maintype="image", subtype="png", filename="page.png")
    parsed = parse_message(message.as_bytes())
    assert [item.document_type for item in parsed.attachments] == ["pdf", "image"]


def test_invoice_body_becomes_deterministic_pdf():
    message = EmailMessage()
    message["From"] = "proveedor@example.com"
    message["To"] = "facturas@example.com"
    message["Subject"] = "Factura 2026-08"
    message.set_content("Factura número F-1. Importe total 123,45 €")
    parsed = parse_message(message.as_bytes())
    assert message_is_invoice_candidate(parsed)
    first = body_as_attachment(parsed)
    second = body_as_attachment(parsed)
    assert first.payload.startswith(b"%PDF")
    assert first.sha256 == second.sha256
    assert first.document_type == "email_body"


def test_non_invoice_without_documents_is_not_candidate():
    message = EmailMessage()
    message["Subject"] = "Reunión de vecinos"
    message.set_content("La reunión será el martes a las 18:00")
    assert not message_is_invoice_candidate(parse_message(message.as_bytes()))


def test_unrelated_pdf_is_ambiguous_not_automatically_processed():
    message = EmailMessage()
    message["Subject"] = "Informe mensual"
    message.set_content("Adjunto el informe solicitado")
    message.add_attachment(b"%PDF-report", maintype="application", subtype="pdf", filename="report.pdf")
    assert message_preclassification(parse_message(message.as_bytes())) == "needs_review"


def test_mime_mismatch_and_excessive_file_are_rejected():
    fake = ParsedAttachment("bad.pdf", "bad.pdf", b"not-a-pdf", "hash")
    try:
        validate_document(fake, 100)
    except ValueError as error:
        assert "firma PDF" in str(error)
    else:
        raise AssertionError("Debe rechazar contenido que no sea PDF")
    large = ParsedAttachment("large.pdf", "large.pdf", b"%PDF" + b"x" * 100, "hash")
    try:
        validate_document(large, 20)
    except ValueError as error:
        assert "demasiado grande" in str(error)
    else:
        raise AssertionError("Debe aplicar el límite")


def test_real_jpeg_content_is_accepted():
    buffer = BytesIO()
    Image.new("RGB", (2, 2), "white").save(buffer, format="JPEG")
    attachment = ParsedAttachment("invoice.jpg", "invoice.jpg", buffer.getvalue(), "hash",
                                  "image/jpeg", "image")
    validate_document(attachment, 10000)
