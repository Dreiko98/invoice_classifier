from __future__ import annotations

import imaplib
import logging
import socket
import ssl
import time
import re
import base64
from types import TracebackType

from .config import MailboxConfig


LOGGER = logging.getLogger(__name__)
TRANSIENT_ERRORS = (imaplib.IMAP4.abort, OSError, socket.timeout)


class ImapClient:
    def __init__(self, host: str, port: int, use_ssl: bool, mailbox: MailboxConfig,
                 folder: str = "INBOX", max_retries: int = 3,
                 retry_delay: float = 2.0) -> None:
        self.host = host
        self.port = port
        self.use_ssl = use_ssl
        self.mailbox = mailbox
        self.folder = folder
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self.connection: imaplib.IMAP4 | None = None
        self.uidvalidity = ""
        self.delimiter = "/"

    def __enter__(self) -> "ImapClient":
        self.open()
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 traceback: TracebackType | None) -> None:
        self.close()

    def open(self) -> None:
        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                if self.use_ssl:
                    context = ssl.create_default_context()
                    connection: imaplib.IMAP4 = imaplib.IMAP4_SSL(
                        self.host, self.port, ssl_context=context
                    )
                else:
                    connection = imaplib.IMAP4(self.host, self.port)
                connection.login(self.mailbox.email, self.mailbox.password)
                status, _ = connection.select(self.folder)
                if status != "OK":
                    raise RuntimeError(f"No se pudo seleccionar {self.folder}")
                self.connection = connection
                self.uidvalidity = self._read_uidvalidity()
                self.delimiter = self._read_delimiter()
                return
            except TRANSIENT_ERRORS as error:
                last_error = error
                LOGGER.warning("mailbox=%s conexión IMAP fallida intento=%s/%s",
                               self.mailbox.email, attempt, self.max_retries)
                if attempt < self.max_retries:
                    time.sleep(self.retry_delay * attempt)
        if last_error:
            raise last_error

    def close(self) -> None:
        if self.connection is None:
            return
        try:
            try:
                self.connection.close()
            except imaplib.IMAP4.error:
                pass
            self.connection.logout()
        except (imaplib.IMAP4.error, OSError):
            LOGGER.warning("mailbox=%s no se pudo cerrar limpiamente la sesión IMAP",
                           self.mailbox.email)
        finally:
            self.connection = None

    def _require_connection(self) -> imaplib.IMAP4:
        if self.connection is None:
            raise RuntimeError("La sesión IMAP no está abierta")
        return self.connection

    def _read_uidvalidity(self) -> str:
        response = self._require_connection().response("UIDVALIDITY")[1]
        if not response:
            raise RuntimeError("El servidor IMAP no devolvió UIDVALIDITY")
        value = response[0]
        return value.decode() if isinstance(value, bytes) else str(value)

    def _read_delimiter(self) -> str:
        # Let imaplib emit the RFC-compatible defaults: LIST "" *.
        # Passing two empty Python strings produces ``LIST  `` on IONOS,
        # which the server correctly rejects as a malformed command.
        status, rows = self._require_connection().list()
        if status == "OK" and rows:
            line = rows[0].decode(errors="replace") if isinstance(rows[0], bytes) else str(rows[0])
            match = re.search(r'\([^)]*\)\s+"([^"]+)"', line)
            if match and match.group(1).upper() != "NIL":
                return match.group(1)
        return "/"

    def list_uids(self) -> list[str]:
        status, data = self._require_connection().uid("search", None, "ALL")
        if status != "OK":
            raise RuntimeError("Falló la búsqueda IMAP por UID")
        return [item.decode() for item in data[0].split()]

    def fetch_message(self, uid: str) -> bytes:
        status, payload = self._require_connection().uid("fetch", uid, "(BODY.PEEK[])")
        if status != "OK" or not payload:
            raise RuntimeError(f"No se pudo descargar UID {uid}")
        for item in payload:
            if isinstance(item, tuple) and isinstance(item[1], bytes):
                return item[1]
        raise RuntimeError(f"Respuesta vacía al descargar UID {uid}")

    def mark_seen(self, uid: str) -> None:
        status, _ = self._require_connection().uid("store", uid, "+FLAGS", "(\\Seen)")
        if status != "OK":
            raise RuntimeError(f"No se pudo marcar UID {uid} como leído")

    def find_uid_by_message_id(self, message_id: str) -> str | None:
        escaped = message_id.replace('"', '')[:500]
        status, data = self._require_connection().uid("search", None, "HEADER", "Message-ID", f'"{escaped}"')
        if status != "OK" or not data or not data[0]:
            return None
        values = data[0].split()
        return values[-1].decode() if values else None

    def move(self, uid: str, destination: str) -> None:
        connection = self._require_connection()
        destination = self.ensure_folder(destination)
        capabilities = {
            item.decode().upper() if isinstance(item, bytes) else str(item).upper()
            for item in connection.capabilities
        }
        if "MOVE" in capabilities:
            status, _ = connection.uid("MOVE", uid, destination)
            if status == "OK":
                return
        status, _ = connection.uid("COPY", uid, destination)
        if status != "OK":
            raise RuntimeError(f"No se pudo copiar UID {uid} a {destination}")
        status, _ = connection.uid("store", uid, "+FLAGS", "(\\Deleted)")
        if status != "OK":
            raise RuntimeError(f"No se pudo marcar UID {uid} para borrado")
        connection.expunge()

    def ensure_folder(self, destination: str) -> str:
        parts = [part for part in re.split(r"[/\\]+", destination) if part]
        if not parts:
            raise ValueError("Nombre de carpeta IMAP vacío")
        safe_parts = [re.sub(r"[\x00-\x1f]+", " ", part).strip()[:100] for part in parts]
        connection = self._require_connection()
        wire_path = ""
        for index in range(1, len(safe_parts) + 1):
            path = self.delimiter.join(safe_parts[:index])
            wire_path = _wire_mailbox(path)
            status, _ = connection.create(wire_path)
            if status not in {"OK", "NO"}:
                raise RuntimeError(f"No se pudo asegurar la carpeta {path}")
        return wire_path


def _wire_mailbox(value: str) -> str:
    """Encode an IMAP mailbox as modified UTF-7 and quote it for imaplib."""
    chunks: list[str] = []
    buffered: list[str] = []

    def flush() -> None:
        if not buffered:
            return
        payload = "".join(buffered).encode("utf-16-be")
        chunks.append("&" + base64.b64encode(payload).decode("ascii").rstrip("=").replace("/", ",") + "-")
        buffered.clear()

    for character in value:
        codepoint = ord(character)
        if 0x20 <= codepoint <= 0x7E:
            flush()
            chunks.append("&-" if character == "&" else character)
        else:
            buffered.append(character)
    flush()
    encoded = "".join(chunks).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{encoded}"'


# Nombre anterior conservado como alias para imports externos.
ImapPdfClient = ImapClient
