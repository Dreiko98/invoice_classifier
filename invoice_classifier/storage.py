from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from .models import ProcessingResult


FINAL_STATUSES = {"classified", "unclassified", "duplicate"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ProcessingRepository:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.initialize()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        return connection

    def initialize(self) -> None:
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("""CREATE TABLE IF NOT EXISTS processed_messages (
                mailbox TEXT NOT NULL,
                uidvalidity TEXT NOT NULL,
                message_uid TEXT NOT NULL,
                status TEXT NOT NULL,
                pdf_count INTEGER NOT NULL DEFAULT 0,
                error_message TEXT,
                processed_at TEXT NOT NULL,
                PRIMARY KEY (mailbox, uidvalidity, message_uid)
            )""")
            connection.execute("""CREATE TABLE IF NOT EXISTS processed_attachments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mailbox TEXT NOT NULL,
                uidvalidity TEXT NOT NULL,
                message_uid TEXT NOT NULL,
                message_id TEXT,
                sender TEXT,
                subject TEXT,
                received_at TEXT,
                original_filename TEXT,
                attachment_sha256 TEXT NOT NULL,
                community TEXT,
                confidence REAL,
                service_type TEXT,
                provider TEXT,
                amount TEXT,
                final_filename TEXT,
                destination_folder TEXT,
                output_path TEXT,
                status TEXT NOT NULL,
                error_message TEXT,
                processed_at TEXT NOT NULL,
                UNIQUE(mailbox, uidvalidity, message_uid, attachment_sha256)
            )""")
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_attachment_hash ON processed_attachments(attachment_sha256)"
            )
            self._migrate_legacy_log(connection)

    @staticmethod
    def _migrate_legacy_log(connection: sqlite3.Connection) -> None:
        legacy = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='processing_log'"
        ).fetchone()
        if legacy is None:
            return
        columns = {row[1] for row in connection.execute("PRAGMA table_info(processing_log)")}
        required = {"id", "archivo", "fecha_procesado", "comunidad_asignada", "confianza",
                    "carpeta_destino", "archivo_destino", "content_hash"}
        if not required.issubset(columns):
            return
        rows = connection.execute("""SELECT id, archivo, fecha_procesado, comunidad_asignada,
            confianza, carpeta_destino, archivo_destino, content_hash FROM processing_log
            WHERE content_hash IS NOT NULL""").fetchall()
        for row in rows:
            status = "classified" if row["comunidad_asignada"] else "unclassified"
            output = str(Path(row["carpeta_destino"]) / row["archivo_destino"])
            connection.execute("""INSERT OR IGNORE INTO processed_attachments
                (mailbox, uidvalidity, message_uid, original_filename, attachment_sha256,
                 community, confidence, final_filename, destination_folder, output_path,
                 status, processed_at)
                VALUES ('legacy', 'legacy', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (str(row["id"]), row["archivo"], row["content_hash"],
                 row["comunidad_asignada"], row["confianza"], row["archivo_destino"],
                 row["carpeta_destino"], output, status, row["fecha_procesado"]),
            )

    def is_message_terminal(self, mailbox: str, uidvalidity: str, uid: str) -> bool:
        with self.connect() as connection:
            row = connection.execute(
                """SELECT status FROM processed_messages
                   WHERE mailbox=? AND uidvalidity=? AND message_uid=?""",
                (mailbox, uidvalidity, uid),
            ).fetchone()
        return bool(row and row["status"] in {"completed", "ignored", "error"})

    def record_message(self, mailbox: str, uidvalidity: str, uid: str, status: str,
                       pdf_count: int, error: str | None = None) -> None:
        with self.connect() as connection:
            connection.execute("""INSERT INTO processed_messages
                (mailbox, uidvalidity, message_uid, status, pdf_count, error_message, processed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(mailbox, uidvalidity, message_uid) DO UPDATE SET
                status=excluded.status, pdf_count=excluded.pdf_count,
                error_message=excluded.error_message, processed_at=excluded.processed_at""",
                (mailbox, uidvalidity, uid, status, pdf_count, error, utc_now()),
            )

    def register_downloaded(self, *, mailbox: str, uidvalidity: str, uid: str,
                            message_id: str | None, sender: str | None, subject: str | None,
                            received_at: str | None, filename: str, digest: str) -> None:
        with self.connect() as connection:
            connection.execute("""INSERT INTO processed_attachments
                (mailbox, uidvalidity, message_uid, message_id, sender, subject, received_at,
                 original_filename, attachment_sha256, status, processed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'downloaded', ?)
                ON CONFLICT(mailbox, uidvalidity, message_uid, attachment_sha256) DO UPDATE SET
                status='downloaded', error_message=NULL, processed_at=excluded.processed_at""",
                (mailbox, uidvalidity, uid, message_id, sender, subject, received_at,
                 filename, digest, utc_now()),
            )

    def set_status(self, mailbox: str, uidvalidity: str, uid: str, digest: str,
                   status: str, error: str | None = None) -> None:
        with self.connect() as connection:
            connection.execute("""UPDATE processed_attachments SET status=?, error_message=?, processed_at=?
                WHERE mailbox=? AND uidvalidity=? AND message_uid=? AND attachment_sha256=?""",
                (status, error, utc_now(), mailbox, uidvalidity, uid, digest),
            )

    def find_completed_hash(self, digest: str) -> sqlite3.Row | None:
        placeholders = ",".join("?" for _ in FINAL_STATUSES)
        with self.connect() as connection:
            return connection.execute(
                f"""SELECT * FROM processed_attachments WHERE attachment_sha256=?
                    AND status IN ({placeholders}) ORDER BY id LIMIT 1""",
                (digest, *sorted(FINAL_STATUSES)),
            ).fetchone()

    def mark_duplicate(self, mailbox: str, uidvalidity: str, uid: str, digest: str,
                       prior: sqlite3.Row) -> None:
        with self.connect() as connection:
            connection.execute("""UPDATE processed_attachments SET status='duplicate',
                community=?, confidence=?, service_type=?, provider=?, amount=?, final_filename=?,
                destination_folder=?, output_path=?, error_message=NULL, processed_at=?
                WHERE mailbox=? AND uidvalidity=? AND message_uid=? AND attachment_sha256=?""",
                (prior["community"], prior["confidence"], prior["service_type"], prior["provider"],
                 prior["amount"], prior["final_filename"], prior["destination_folder"],
                 prior["output_path"], utc_now(), mailbox, uidvalidity, uid, digest),
            )

    def complete_attachment(self, mailbox: str, uidvalidity: str, uid: str, digest: str,
                            result: ProcessingResult) -> None:
        invoice = result.invoice
        amount = str(invoice.importe) if isinstance(invoice.importe, Decimal) else invoice.importe
        with self.connect() as connection:
            connection.execute("""UPDATE processed_attachments SET
                community=?, confidence=?, service_type=?, provider=?, amount=?, final_filename=?,
                destination_folder=?, output_path=?, status=?, error_message=NULL, processed_at=?
                WHERE mailbox=? AND uidvalidity=? AND message_uid=? AND attachment_sha256=?""",
                (result.community, result.confidence, invoice.tipo_servicio, invoice.proveedor,
                 amount, result.destination.name, str(result.destination.parent),
                 str(result.destination), result.status, utc_now(), mailbox, uidvalidity, uid, digest),
            )

    def add_incident(self, mailbox: str, uidvalidity: str, uid: str, message: str) -> None:
        with self.connect() as connection:
            connection.execute("""UPDATE processed_messages SET error_message = CASE
                WHEN error_message IS NULL THEN ? ELSE error_message || '; ' || ? END
                WHERE mailbox=? AND uidvalidity=? AND message_uid=?""",
                (message, message, mailbox, uidvalidity, uid),
            )


# Alias temporal para consumidores antiguos; el flujo nuevo usa ProcessingRepository.
ProcessingLog = ProcessingRepository
