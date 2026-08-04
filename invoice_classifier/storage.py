from __future__ import annotations

import sqlite3
import json
import hashlib
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from .models import ProcessingResult
from .migrations.runner import connect_database, run_migrations
from .classifier import normalize
from .classifier import CLASSIFIER_VERSION
from .extractor import EXTRACTOR_VERSION, PROMPT_VERSION


FINAL_STATUSES = {"classified", "unclassified", "duplicate"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ProcessingRepository:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.initialize()

    def connect(self) -> sqlite3.Connection:
        return connect_database(self.path)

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
        run_migrations(self.path)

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
        return bool(row and row["status"] in {"completed", "ignored", "not_invoice", "needs_review", "error"})

    def is_message_forced(self, mailbox: str, uidvalidity: str, uid: str) -> bool:
        with self.connect() as connection:
            row = connection.execute("""SELECT status FROM processed_messages
                WHERE mailbox=? AND uidvalidity=? AND message_uid=?""",
                (mailbox, uidvalidity, uid)).fetchone()
        return bool(row and row["status"] == "reprocess_requested")

    def record_message(self, mailbox: str, uidvalidity: str, uid: str, status: str,
                       pdf_count: int, error: str | None = None,
                       message: object | None = None) -> None:
        metadata = {
            "message_id": getattr(message, "message_id", None), "sender": getattr(message, "sender", None),
            "reply_to": getattr(message, "reply_to", None), "recipients": getattr(message, "recipients", None),
            "subject": getattr(message, "subject", None), "received_at": getattr(message, "received_at", None),
            "body_text": getattr(message, "body_text", None),
        }
        body_hash = hashlib.sha256((metadata["body_text"] or "").strip().casefold().encode()).hexdigest() if metadata["body_text"] else None
        with self.connect() as connection:
            connection.execute("""INSERT INTO processed_messages
                (mailbox, uidvalidity, message_uid, status, pdf_count, error_message, processed_at,
                 message_id_header,sender,reply_to,recipients,subject,received_at,body_text,body_hash,message_status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?,?,?,?,?,?,?,?,?)
                ON CONFLICT(mailbox, uidvalidity, message_uid) DO UPDATE SET
                status=excluded.status, pdf_count=excluded.pdf_count,
                error_message=excluded.error_message, processed_at=excluded.processed_at,
                message_id_header=excluded.message_id_header,sender=excluded.sender,reply_to=excluded.reply_to,
                recipients=excluded.recipients,subject=excluded.subject,received_at=excluded.received_at,
                body_text=excluded.body_text,body_hash=excluded.body_hash,message_status=excluded.message_status""",
                (mailbox, uidvalidity, uid, status, pdf_count, error, utc_now(),
                 metadata["message_id"],metadata["sender"],metadata["reply_to"],metadata["recipients"],
                 metadata["subject"],metadata["received_at"],metadata["body_text"],body_hash,status),
            )

    def register_downloaded(self, *, mailbox: str, uidvalidity: str, uid: str,
                            message_id: str | None, sender: str | None, subject: str | None,
                            received_at: str | None, filename: str, digest: str,
                            document_type: str = "pdf", mime_type: str = "application/pdf",
                            size_bytes: int | None = None, origin_type: str = "attachment") -> None:
        with self.connect() as connection:
            connection.execute("""INSERT INTO processed_attachments
                (mailbox, uidvalidity, message_uid, message_id, sender, subject, received_at,
                 original_filename, attachment_sha256, status, processed_at,document_type,mime_type,size_bytes,origin_type)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'downloaded', ?,?,?,?,?)
                ON CONFLICT(mailbox, uidvalidity, message_uid, attachment_sha256) DO UPDATE SET
                status='downloaded', error_message=NULL, processed_at=excluded.processed_at""",
                (mailbox, uidvalidity, uid, message_id, sender, subject, received_at,
                 filename, digest, utc_now(), document_type, mime_type, size_bytes, origin_type),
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
            attachment = connection.execute("""SELECT id FROM processed_attachments
                WHERE mailbox=? AND uidvalidity=? AND message_uid=? AND attachment_sha256=?""",
                (mailbox, uidvalidity, uid, digest)).fetchone()
            if not attachment:
                return
            connection.execute("""UPDATE processed_attachments SET invoice_date=?,invoice_number=?,currency=?,
                matched_fields_json=?,classification_reasons_json=?,extractor_version=?,
                prompt_version=?,classifier_version=? WHERE id=?""",
                (invoice.fecha_factura, invoice.numero_factura, invoice.moneda,
                 json.dumps(result.explanation.get("matched_fields", []), ensure_ascii=False),
                 json.dumps(result.explanation, ensure_ascii=False), EXTRACTOR_VERSION,
                 PROMPT_VERSION, CLASSIFIER_VERSION, attachment["id"]))
            document = connection.execute("SELECT id FROM invoice_documents WHERE processed_attachment_id=?",
                                          (attachment["id"],)).fetchone()
            if document:
                document_id = document["id"]
                connection.execute("""UPDATE invoice_documents SET original_path=?,status=?,extractor_version='openai-v1',
                    prompt_version='invoice-structured-v2',classifier_version='database-signals-v1',updated_at=CURRENT_TIMESTAMP
                    WHERE id=?""", (str(result.destination), result.status, document_id))
            else:
                cursor = connection.execute("""INSERT INTO invoice_documents(processed_attachment_id,origin_type,
                    original_filename,mime_type,sha256,size_bytes,original_path,status,extractor_version,prompt_version,classifier_version)
                    SELECT id,origin_type,original_filename,COALESCE(mime_type,'application/pdf'),attachment_sha256,
                    COALESCE(size_bytes,0),output_path,status,'openai-v1','invoice-structured-v2','database-signals-v1'
                    FROM processed_attachments WHERE id=?""", (attachment["id"],))
                document_id = cursor.lastrowid
            raw = {"proveedor": invoice.proveedor, "proveedor_cif": invoice.proveedor_cif,
                   "tipo_servicio": invoice.tipo_servicio, "direccion": invoice.direccion,
                   "comunidad": invoice.nombre_comunidad, "comunidad_cif": invoice.comunidad_cif,
                   "codigo_postal": invoice.codigo_postal, "cups": invoice.cups,
                   "numero_contrato": invoice.numero_contrato, "referencia_cliente": invoice.referencia_cliente,
                   "numero_factura": invoice.numero_factura, "fecha_factura": invoice.fecha_factura,
                   "periodo_facturacion": invoice.periodo_facturacion, "importe": amount, "moneda": invoice.moneda}
            connection.execute("""INSERT INTO invoice_extractions(document_id,provider_text,provider_cif,
                service_type_text,supply_address,community_name_text,community_cif,postal_code,cups,contract_number,
                customer_reference,invoice_number,invoice_date,billing_period,amount,currency,raw_json)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (document_id, invoice.proveedor,
                invoice.proveedor_cif, invoice.tipo_servicio, invoice.direccion, invoice.nombre_comunidad,
                invoice.comunidad_cif, invoice.codigo_postal, invoice.cups, invoice.numero_contrato,
                invoice.referencia_cliente, invoice.numero_factura, invoice.fecha_factura,
                invoice.periodo_facturacion, amount, invoice.moneda, json.dumps(raw, ensure_ascii=False)))
            community_row = connection.execute("SELECT id FROM communities WHERE official_name=?", (result.community,)).fetchone() if result.community else None
            supplier_row = connection.execute("SELECT id FROM suppliers WHERE normalized_name=?", (normalize(invoice.proveedor),)).fetchone()
            service_row = connection.execute("SELECT id FROM service_types WHERE normalized_name=?", (normalize(invoice.tipo_servicio),)).fetchone()
            connection.execute("""INSERT INTO classification_decisions(document_id,community_id,supplier_id,
                service_type_id,confidence,decision,matched_fields_json,reasons_json,automatic)
                VALUES (?,?,?,?,?,?,?,?,1)""", (document_id, community_row[0] if community_row else None,
                supplier_row[0] if supplier_row else None, service_row[0] if service_row else None,
                result.confidence / 100, result.status,
                json.dumps(result.explanation.get("matched_fields", []), ensure_ascii=False),
                json.dumps(result.explanation, ensure_ascii=False)))

    def add_incident(self, mailbox: str, uidvalidity: str, uid: str, message: str) -> None:
        with self.connect() as connection:
            connection.execute("""UPDATE processed_messages SET error_message = CASE
                WHEN error_message IS NULL THEN ? ELSE error_message || '; ' || ? END
                WHERE mailbox=? AND uidvalidity=? AND message_uid=?""",
                (message, message, mailbox, uidvalidity, uid),
            )

    def record_mailbox_connection(self, database_id: int | None, ok: bool,
                                  error: str | None = None) -> None:
        if database_id is None:
            return
        with self.connect() as connection:
            connection.execute("""UPDATE mailboxes SET last_connection_at=?,last_connection_ok=?,
                last_error=?,updated_at=? WHERE id=?""",
                (utc_now(), int(ok), (error or "")[:1000] or None, utc_now(), database_id))

    def community_imap_folder(self, community_name: str) -> str:
        with self.connect() as connection:
            row = connection.execute("SELECT imap_folder_name,official_name FROM communities WHERE official_name=? AND active=1",
                                     (community_name,)).fetchone()
        return (row["imap_folder_name"] if row and row["imap_folder_name"] else
                __import__('invoice_classifier.classifier', fromlist=['slugify']).slugify(community_name))

    def record_imap_move(self, mailbox_id: int | None, mailbox: str, uidvalidity: str, uid: str,
                         destination: str, ok: bool, delimiter: str = "/",
                         community_name: str | None = None) -> None:
        with self.connect() as connection:
            connection.execute("""UPDATE processed_messages SET imap_move_status=?,imap_destination=?
                WHERE mailbox=? AND uidvalidity=? AND message_uid=?""",
                ("moved" if ok else "failed", destination, mailbox, uidvalidity, uid))
            if ok and mailbox_id:
                community_id = None
                if community_name:
                    found = connection.execute("SELECT id FROM communities WHERE official_name=?", (community_name,)).fetchone()
                    community_id = found[0] if found else None
                purpose = "community" if community_id else (
                    "review" if "Pendientes" in destination else "error" if "Errores" in destination else "unclassified")
                connection.execute("DELETE FROM mailbox_folders WHERE mailbox_id=? AND purpose=? AND community_id IS ?",
                                   (mailbox_id, purpose, community_id))
                connection.execute("""INSERT INTO mailbox_folders(mailbox_id,community_id,purpose,folder_name,
                    folder_path,delimiter,created_at,last_verified_at,status) VALUES (?,?,?,?,?,?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,'ready')""",
                    (mailbox_id, community_id, purpose, destination.split(delimiter)[-1], destination, delimiter))


# Alias temporal para consumidores antiguos; el flujo nuevo usa ProcessingRepository.
ProcessingLog = ProcessingRepository
