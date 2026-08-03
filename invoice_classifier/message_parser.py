from __future__ import annotations

import hashlib
import re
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


@dataclass(frozen=True)
class ParsedMessage:
    message_id: str | None
    sender: str | None
    subject: str | None
    received_at: str | None
    attachments: tuple[ParsedAttachment, ...]


def safe_filename(filename: str | None, index: int) -> tuple[str, str]:
    original = str(filename) if filename else f"adjunto-sin-nombre-{index}.pdf"
    basename = original.replace("\\", "/").rsplit("/", 1)[-1]
    sanitized = re.sub(r"[^A-Za-z0-9._-]+", "_", basename).strip("._")
    if not sanitized:
        sanitized = f"adjunto-{index}.pdf"
    if not sanitized.lower().endswith(".pdf"):
        sanitized += ".pdf"
    return original, sanitized


def is_pdf(part: Message) -> bool:
    filename = part.get_filename()
    return part.get_content_type().lower() == "application/pdf" or bool(
        filename and filename.lower().endswith(".pdf")
    )


def parse_message(raw: bytes) -> ParsedMessage:
    message = BytesParser(policy=policy.default).parsebytes(raw)
    attachments: list[ParsedAttachment] = []
    for index, part in enumerate(message.walk(), 1):
        if part.is_multipart() or not is_pdf(part):
            continue
        payload = part.get_payload(decode=True)
        if not payload:
            continue
        original, safe = safe_filename(part.get_filename(), index)
        attachments.append(ParsedAttachment(
            original, safe, payload, hashlib.sha256(payload).hexdigest()
        ))
    received = None
    if message.get("Date"):
        try:
            received = parsedate_to_datetime(message["Date"]).isoformat()
        except (TypeError, ValueError, OverflowError):
            received = str(message["Date"])
    return ParsedMessage(
        message.get("Message-ID"), str(message.get("From")) if message.get("From") else None,
        str(message.get("Subject")) if message.get("Subject") else None, received,
        tuple(attachments),
    )
