from __future__ import annotations

import hashlib
import re
import html
from dataclasses import dataclass
from email import policy
from email.message import Message
from email.parser import BytesParser
from email.utils import parsedate_to_datetime


@dataclass(frozen=True)
class ParsedAttachment:
    original_filename: str
    safe_filename: str
    payload: bytes
    sha256: str
    mime_type: str = "application/pdf"
    document_type: str = "pdf"


@dataclass(frozen=True)
class ParsedMessage:
    message_id: str | None
    sender: str | None
    subject: str | None
    received_at: str | None
    attachments: tuple[ParsedAttachment, ...]
    reply_to: str | None = None
    recipients: str | None = None
    body_text: str = ""


def safe_filename(filename: str | None, index: int, extension: str = ".pdf") -> tuple[str, str]:
    original = str(filename) if filename else f"adjunto-sin-nombre-{index}{extension}"
    basename = original.replace("\\", "/").rsplit("/", 1)[-1]
    sanitized = re.sub(r"[^A-Za-z0-9._-]+", "_", basename).strip("._")
    if not sanitized:
        sanitized = f"adjunto-{index}.pdf"
    if not PathLikeSuffix.has_supported(sanitized):
        sanitized += extension
    return original, sanitized


class PathLikeSuffix:
    SUPPORTED = (".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp")

    @classmethod
    def has_supported(cls, value: str) -> bool:
        return value.casefold().endswith(cls.SUPPORTED)


def is_pdf(part: Message) -> bool:
    filename = part.get_filename()
    return part.get_content_type().lower() == "application/pdf" or bool(
        filename and filename.lower().endswith(".pdf")
    )


def document_kind(part: Message) -> tuple[str, str] | None:
    content_type = part.get_content_type().lower()
    filename = (part.get_filename() or "").casefold()
    if content_type == "application/pdf" or filename.endswith(".pdf"):
        return "pdf", ".pdf"
    image_extensions = {"image/jpeg": ".jpg", "image/png": ".png", "image/tiff": ".tiff", "image/webp": ".webp"}
    if content_type in image_extensions:
        return "image", image_extensions[content_type]
    if filename.endswith((".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp")):
        return "image", ".jpg"
    return None


def html_to_text(value: str) -> str:
    value = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", value)
    value = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", value)
    value = re.sub(r"(?s)<[^>]+>", " ", value)
    return re.sub(r"[ \t]+", " ", html.unescape(value)).strip()


def parse_message(raw: bytes) -> ParsedMessage:
    message = BytesParser(policy=policy.default).parsebytes(raw)
    attachments: list[ParsedAttachment] = []
    plain_parts: list[str] = []
    html_parts: list[str] = []
    for index, part in enumerate(message.walk(), 1):
        if part.is_multipart():
            continue
        disposition = part.get_content_disposition()
        content_type = part.get_content_type().lower()
        if disposition != "attachment" and content_type in {"text/plain", "text/html"}:
            try:
                content = part.get_content()
            except (LookupError, UnicodeDecodeError):
                content = ""
            if isinstance(content, str):
                (plain_parts if content_type == "text/plain" else html_parts).append(content)
            continue
        kind = document_kind(part)
        if not kind:
            continue
        payload = part.get_payload(decode=True)
        if not payload:
            continue
        document_type, extension = kind
        original, safe = safe_filename(part.get_filename(), index, extension)
        attachments.append(ParsedAttachment(
            original, safe, payload, hashlib.sha256(payload).hexdigest(),
            part.get_content_type().lower(), document_type,
        ))
    received = None
    if message.get("Date"):
        try:
            received = parsedate_to_datetime(message["Date"]).isoformat()
        except (TypeError, ValueError, OverflowError):
            received = str(message["Date"])
    body = "\n\n".join(item.strip() for item in plain_parts if item.strip())
    if not body:
        body = "\n\n".join(html_to_text(item) for item in html_parts if item.strip())
    return ParsedMessage(
        message.get("Message-ID"), str(message.get("From")) if message.get("From") else None,
        str(message.get("Subject")) if message.get("Subject") else None, received,
        tuple(attachments), str(message.get("Reply-To")) if message.get("Reply-To") else None,
        str(message.get("To")) if message.get("To") else None, body[:50000],
    )
