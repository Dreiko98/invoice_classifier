from __future__ import annotations

import argparse
import logging
import signal
import time
import os
import uuid
import hashlib
from io import BytesIO
from pathlib import Path

from .classifier import CommunityClassifier, DatabaseCommunityClassifier, DatabaseSupplierResolver, load_communities, slugify
from .config import MailboxConfig, Settings
from .extractor import EXTRACTOR_VERSION, OpenAIInvoiceExtractor
from .imap_client import ImapClient
from .message_parser import ParsedAttachment, ParsedMessage, parse_message
from .processor import InvoiceProcessor
from .storage import ProcessingRepository
from .admin_repository import AdminRepository
from .app_config import AppConfig
from .security import SecretBox
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from PIL import Image


LOGGER = logging.getLogger(__name__)


def staging_path(data_dir: Path, mailbox: str, uid: str, index: int,
                 attachment: ParsedAttachment) -> Path:
    folder = data_dir / "incoming" / slugify(mailbox)
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{uid}-{index}-{attachment.safe_filename}"


def process_attachment(*, client: ImapClient, repository: ProcessingRepository,
                       processor: InvoiceProcessor, message: ParsedMessage,
                       attachment: ParsedAttachment, uid: str, index: int,
                       data_dir: Path, max_attachment_bytes: int = 25 * 1024 * 1024) -> tuple[str, str | None]:
    mailbox = client.mailbox.email
    prior = repository.find_completed_hash(attachment.sha256)
    if prior is not None and prior["extractor_version"] not in {None, "", EXTRACTOR_VERSION}:
        LOGGER.info("mailbox=%s uid=%s attachment=%s status=version_reprocess old=%s new=%s",
                    mailbox, uid, attachment.original_filename, prior["extractor_version"], EXTRACTOR_VERSION)
        prior = None
    same_identity = bool(
        prior is not None
        and prior["mailbox"] == mailbox
        and prior["uidvalidity"] == client.uidvalidity
        and prior["message_uid"] == uid
    )
    if same_identity:
        LOGGER.info("mailbox=%s uid=%s attachment=%s status=already_recorded",
                    mailbox, uid, attachment.original_filename)
        return prior["status"], prior["community"]
    repository.register_downloaded(
        mailbox=mailbox, uidvalidity=client.uidvalidity, uid=uid,
        message_id=message.message_id, sender=message.sender, subject=message.subject,
        received_at=message.received_at, filename=attachment.original_filename,
        digest=attachment.sha256, document_type=attachment.document_type,
        mime_type=attachment.mime_type, size_bytes=len(attachment.payload),
        origin_type="email_body" if attachment.document_type == "email_body" else "attachment",
    )
    if prior is not None:
        repository.mark_duplicate(mailbox, client.uidvalidity, uid, attachment.sha256, prior)
        LOGGER.info("mailbox=%s uid=%s attachment=%s status=duplicate",
                    mailbox, uid, attachment.original_filename)
        return prior["status"], prior["community"]
    validate_document(attachment, max_attachment_bytes)
    path = staging_path(data_dir, mailbox, uid, index, attachment)
    path.write_bytes(attachment.payload)
    repository.set_status(mailbox, client.uidvalidity, uid, attachment.sha256, "processing")
    context = "\n".join(filter(None, (
        f"Remitente: {message.sender}" if message.sender else "",
        f"Reply-To: {message.reply_to}" if message.reply_to else "",
        f"Destinatario: {message.recipients}" if message.recipients else "",
        f"Asunto: {message.subject}" if message.subject else "",
        f"Adjunto: {attachment.original_filename}",
        "Adjuntos del correo: " + ", ".join(item.original_filename for item in message.attachments),
        message.body_text[:12000],
    )))
    result = processor.process(path, attachment.original_filename, context=context)
    repository.complete_attachment(mailbox, client.uidvalidity, uid, attachment.sha256, result)
    LOGGER.info("mailbox=%s uid=%s attachment=%s status=%s output=%s confidence=%.2f",
                mailbox, uid, attachment.original_filename, result.status,
                result.destination, result.confidence)
    return result.status, result.community


def finish_success(client: ImapClient, repository: ProcessingRepository, uid: str,
                   pdf_count: int, message: ParsedMessage | None = None,
                   *, destination: str = "Procesados", mark_seen: bool = True,
                   message_status: str = "completed",
                   community_name: str | None = None) -> None:
    mailbox = client.mailbox.email
    repository.record_message(mailbox, client.uidvalidity, uid, message_status, pdf_count, message=message)
    if mark_seen:
        try:
            client.mark_seen(uid)
        except Exception as error:
            incident = f"Clasificación correcta; no se pudo marcar como leído: {error}"
            repository.add_incident(mailbox, client.uidvalidity, uid, incident)
            LOGGER.warning("mailbox=%s uid=%s status=mark_seen_failed error=%s",
                           mailbox, uid, error)
    try:
        client.move(uid, destination)
        repository.record_imap_move(client.mailbox.database_id, mailbox, client.uidvalidity, uid,
                                    destination, True, client.delimiter,
                                    community_name=community_name)
    except Exception as error:
        repository.record_imap_move(client.mailbox.database_id, mailbox, client.uidvalidity, uid,
                                    destination, False, client.delimiter)
        incident = f"Documentos guardados; no se pudo mover a {destination}: {error}"
        repository.add_incident(mailbox, client.uidvalidity, uid, incident)
        LOGGER.warning("mailbox=%s uid=%s status=classified_move_failed error=%s",
                       mailbox, uid, error)


def finish_error(client: ImapClient, repository: ProcessingRepository, uid: str,
                 pdf_count: int, error: Exception, message: ParsedMessage | None = None) -> None:
    mailbox = client.mailbox.email
    repository.record_message(mailbox, client.uidvalidity, uid, "error", pdf_count, str(error), message)
    try:
        destination = "Facturas/Errores"
        client.move(uid, destination)
        repository.record_imap_move(client.mailbox.database_id, mailbox, client.uidvalidity, uid,
                                    destination, True, client.delimiter)
    except Exception as move_error:
        repository.record_imap_move(client.mailbox.database_id, mailbox, client.uidvalidity, uid,
                                    "Facturas/Errores", False, client.delimiter)
        repository.add_incident(
            mailbox, client.uidvalidity, uid, f"No se pudo mover a Errores: {move_error}"
        )
        LOGGER.warning("mailbox=%s uid=%s status=error_move_failed error=%s",
                       mailbox, uid, move_error)


def process_mailbox(settings: Settings, mailbox: MailboxConfig,
                    repository: ProcessingRepository, processor: InvoiceProcessor,
                    *, dry_run: bool, max_emails: int | None) -> int:
    examined = 0
    with ImapClient(
        mailbox.host or settings.imap_host, mailbox.port or settings.imap_port,
        settings.imap_use_ssl if mailbox.use_ssl is None else mailbox.use_ssl, mailbox,
        mailbox.folder or settings.imap_folder, settings.imap_max_retries, settings.imap_retry_delay,
    ) as client:
        repository.record_mailbox_connection(mailbox.database_id, True)
        LOGGER.info("mailbox=%s status=connected uidvalidity=%s", mailbox.email, client.uidvalidity)
        for uid in client.list_uids():
            if max_emails is not None and examined >= max_emails:
                break
            forced = repository.is_message_forced(mailbox.email, client.uidvalidity, uid)
            if not forced and repository.is_message_terminal(mailbox.email, client.uidvalidity, uid):
                continue
            raw = client.fetch_message(uid)
            message = parse_message(raw)
            examined += 1
            if dry_run:
                planned = message.attachments or ((body_as_attachment(message),) if message_preclassification(message) == "invoice_candidate" else ())
                LOGGER.info("mailbox=%s uid=%s status=dry_run document_count=%s subject=%r",
                            mailbox.email, uid, len(planned), message.subject)
                for attachment in planned:
                    duplicate = repository.find_completed_hash(attachment.sha256) is not None
                    LOGGER.info("mailbox=%s uid=%s attachment=%s sha256=%s duplicate=%s",
                                mailbox.email, uid, attachment.original_filename,
                                attachment.sha256, duplicate)
                continue
            preclassification = "invoice_candidate" if forced else message_preclassification(message)
            resolver = getattr(processor, "supplier_resolver", None)
            if (preclassification == "needs_review" and message.attachments and resolver
                    and resolver.resolve("", sender=message.sender or "")):
                preclassification = "invoice_candidate"
            if preclassification == "not_invoice":
                repository.record_message(mailbox.email, client.uidvalidity, uid, "not_invoice", 0,
                                          message=None)
                LOGGER.info("mailbox=%s uid=%s status=not_invoice", mailbox.email, uid)
                continue
            if preclassification == "needs_review":
                repository.record_message(mailbox.email, client.uidvalidity, uid, "needs_review",
                                          len(message.attachments),
                                          "Señales insuficientes para confirmar que sea una factura", message)
                LOGGER.info("mailbox=%s uid=%s status=needs_review reason=ambiguous_message",
                            mailbox.email, uid)
                continue
            attachments = message.attachments or (body_as_attachment(message),)
            repository.record_message(mailbox.email, client.uidvalidity, uid, "invoice_candidate",
                                      len(attachments), message=message)
            try:
                outcomes: list[tuple[str, str | None]] = []
                for index, attachment in enumerate(attachments, 1):
                    try:
                        outcomes.append(process_attachment(
                            client=client, repository=repository, processor=processor,
                            message=message, attachment=attachment, uid=uid, index=index,
                            data_dir=settings.data_dir,
                            max_attachment_bytes=settings.max_attachment_bytes,
                        ))
                    except Exception as error:
                        repository.set_status(
                            mailbox.email, client.uidvalidity, uid,
                            attachment.sha256, "error", str(error),
                        )
                        raise
                communities = {community for status, community in outcomes
                               if status in {"classified", "duplicate"} and community}
                all_classified = all(status in {"classified", "duplicate"} for status, _ in outcomes)
                if all_classified and len(communities) == 1:
                    community = next(iter(communities))
                    finish_success(client, repository, uid, len(attachments), message,
                                   destination=f"Facturas/{repository.community_imap_folder(community)}",
                                   community_name=community)
                else:
                    all_unknown_community = bool(outcomes) and all(status == "unclassified" for status, _ in outcomes)
                    finish_success(client, repository, uid, len(attachments), message,
                                   destination=("Facturas/Sin clasificar" if all_unknown_community
                                                else "Facturas/Pendientes de revisión"), mark_seen=False,
                                   message_status="needs_review")
            except Exception as error:
                LOGGER.exception("mailbox=%s uid=%s status=error", mailbox.email, uid)
                finish_error(client, repository, uid, len(attachments), error, message)
    return examined


def message_is_invoice_candidate(message: ParsedMessage) -> bool:
    return message_preclassification(message) == "invoice_candidate"


def message_preclassification(message: ParsedMessage) -> str:
    attachment_names = " ".join(item.original_filename for item in message.attachments)
    context = " ".join(filter(None, (message.subject, message.sender, message.body_text,
                                     attachment_names))).casefold()
    signals = sum(term in context for term in (
        "factura", "invoice", "recibo", "suministro", "vencimiento", "cups",
        "periodo de facturación", "periodo de facturacion", "importe total",
    ))
    document_signal = 2 if message.attachments else 0
    identifier_signal = 1 if __import__("re").search(r"\b(?:[a-z]\d{7,}|es\d{16,}|\d+[,.]\d{2}\s*€)", context) else 0
    score = signals + document_signal + identifier_signal
    if score >= 3:
        return "invoice_candidate"
    if document_signal or signals or identifier_signal:
        return "needs_review"
    return "not_invoice"


def body_as_attachment(message: ParsedMessage) -> ParsedAttachment:
    """Create an auditable PDF representation without embedding unsafe HTML."""
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4
    y = height - 48
    lines = [
        "Factura recibida en el cuerpo del correo", "",
        f"Remitente: {message.sender or ''}", f"Destinatario: {message.recipients or ''}",
        f"Asunto: {message.subject or ''}", f"Fecha: {message.received_at or ''}",
        f"Message-ID: {message.message_id or ''}", "", message.body_text,
    ]
    for block in lines:
        for start in range(0, len(block) or 1, 100):
            if y < 48:
                pdf.showPage()
                y = height - 48
            pdf.drawString(48, y, block[start:start + 100])
            y -= 14
    pdf.save()
    payload = buffer.getvalue()
    digest_source = "\n".join((message.sender or "", message.subject or "", message.body_text)).strip().casefold()
    digest = hashlib.sha256(digest_source.encode()).hexdigest()
    return ParsedAttachment("factura-cuerpo-correo.pdf", "factura-cuerpo-correo.pdf", payload,
                            digest, "application/pdf", "email_body")


def validate_document(attachment: ParsedAttachment, maximum: int) -> None:
    if len(attachment.payload) > maximum:
        raise ValueError(f"Adjunto demasiado grande ({len(attachment.payload)} bytes; máximo {maximum})")
    if attachment.document_type in {"pdf", "email_body"}:
        if not attachment.payload.startswith(b"%PDF"):
            raise ValueError("El adjunto declara PDF pero su contenido no tiene firma PDF")
        return
    if attachment.document_type == "image":
        try:
            from io import BytesIO
            with Image.open(BytesIO(attachment.payload)) as image:
                image.verify()
        except Exception as error:
            raise ValueError("La imagen adjunta está corrupta o su MIME no coincide") from error
        return
    raise ValueError("Tipo de documento no permitido")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Clasificador multibuzón de facturas")
    parser.add_argument("--dry-run", action="store_true",
                        help="Lista mensajes y PDF sin registrar ni modificar correo o archivos")
    parser.add_argument("--mailbox", help="Procesa únicamente la cuenta indicada")
    parser.add_argument("--max-emails", type=int, help="Máximo de mensajes por buzón y ciclo")
    parser.add_argument("--once", action="store_true", help="Ejecuta un único ciclo y termina")
    return parser


def run_cycle(settings: Settings, selected: tuple[MailboxConfig, ...],
              repository: ProcessingRepository, processor: InvoiceProcessor,
              *, dry_run: bool = False, max_emails: int | None = None) -> int:
    failures = 0
    for mailbox in selected:
        try:
            process_mailbox(
                settings, mailbox, repository, processor,
                dry_run=dry_run, max_emails=max_emails,
            )
        except Exception:
            failures += 1
            if hasattr(repository, "record_mailbox_connection"):
                repository.record_mailbox_connection(mailbox.database_id, False, "Fallo de conexión o procesamiento; consulta los logs")
            LOGGER.exception("mailbox=%s status=mailbox_failed", mailbox.email)
    return failures


def process_reprocess_queue(admin: AdminRepository, repository: ProcessingRepository,
                            processor: InvoiceProcessor) -> None:
    with admin.connect() as db:
        rows = list(db.execute("""SELECT q.id queue_id,pa.*,pm.body_text message_body FROM reprocess_queue q
            JOIN processed_attachments pa ON pa.id=q.attachment_id LEFT JOIN processed_messages pm
            ON pm.mailbox=pa.mailbox AND pm.uidvalidity=pa.uidvalidity AND pm.message_uid=pa.message_uid
            WHERE q.status='pending' ORDER BY q.id LIMIT 20"""))
    for row in rows:
        with admin.connect() as db:
            db.execute("UPDATE reprocess_queue SET status='processing',started_at=CURRENT_TIMESTAMP WHERE id=?", (row["queue_id"],))
        try:
            path = Path(row["output_path"])
            if not path.is_file():
                raise FileNotFoundError(f"No existe el documento archivado: {path}")
            result = processor.process(path, row["original_filename"] or path.name,
                                       context=(row["message_body"] or "")[:12000])
            repository.complete_attachment(row["mailbox"], row["uidvalidity"], row["message_uid"],
                                           row["attachment_sha256"], result)
            with admin.connect() as db:
                db.execute("UPDATE reprocess_queue SET status='completed',finished_at=CURRENT_TIMESTAMP,error_message=NULL WHERE id=?", (row["queue_id"],))
        except Exception as error:
            repository.set_status(row["mailbox"], row["uidvalidity"], row["message_uid"],
                                  row["attachment_sha256"], "error", str(error))
            with admin.connect() as db:
                db.execute("UPDATE reprocess_queue SET status='error',finished_at=CURRENT_TIMESTAMP,error_message=? WHERE id=?",
                           (str(error)[:2000], row["queue_id"]))
            LOGGER.exception("attachment_id=%s status=reprocess_error", row["id"])


def run(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.max_emails is not None and args.max_emails < 1:
        raise SystemExit("--max-emails debe ser mayor que cero")
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = Settings.from_env()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    repository = ProcessingRepository(settings.sqlite_path)
    admin = AdminRepository(settings.sqlite_path)
    selected = load_mailboxes(settings, admin, args.mailbox)
    ensure_legacy_communities(admin, settings.communities_csv)
    db_communities = admin.list_rows("communities", active_only=True)
    community_classifier = DatabaseCommunityClassifier(settings.sqlite_path, settings.threshold) if db_communities else CommunityClassifier(load_communities(settings.communities_csv), settings.threshold)
    with admin.connect() as db:
        app_values = {row["key"]: row["value"] for row in db.execute("SELECT key,value FROM application_settings")}
    configured_root = Path(app_values.get("storage.root", str(settings.data_dir)))
    if not configured_root.is_absolute() or not configured_root.exists():
        configured_root = settings.data_dir
    processor = InvoiceProcessor(
        OpenAIInvoiceExtractor(settings.openai_api_key, settings.openai_model),
        community_classifier, configured_root, DatabaseSupplierResolver(settings.sqlite_path),
        classified_dir=app_values.get("storage.classified_dir", "comunidades"),
        unclassified_dir=app_values.get("storage.unclassified_dir", "unclassified"),
        layout=app_values.get("storage.layout", "community_year_month"),
        filename_pattern=app_values.get("storage.filename_pattern", "{year_month}_{service}_{provider}.pdf"),
        archive_enabled=app_values.get("storage.enabled", "true").casefold() == "true",
    )
    running = True

    def stop(*_: object) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    LOGGER.info("status=started mailboxes=%s polling=%s dry_run=%s",
                len(selected), settings.poll_interval, args.dry_run)
    while running:
        owner = f"worker:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        if not admin.acquire_lock("invoice-worker", owner, max(settings.poll_interval * 2, 600)):
            LOGGER.warning("status=cycle_skipped reason=worker_locked")
        else:
            request_id = admin.claim_processing_request()
            trigger = "manual" if request_id else os.getenv("WORKER_TRIGGER", "scheduled")
            run_id, run_uuid = admin.start_run(trigger, len(selected))
            LOGGER.info("run_id=%s status=cycle_started mailboxes=%s", run_uuid, len(selected))
            extractor = processor.extractor
            input_before = int(getattr(extractor, "input_tokens", 0))
            output_before = int(getattr(extractor, "output_tokens", 0))
            try:
                if not args.dry_run:
                    process_reprocess_queue(admin, repository, processor)
                failures = run_cycle(settings, selected, repository, processor,
                                     dry_run=args.dry_run, max_emails=args.max_emails)
                run_status = "partial" if failures else "completed"
                admin.finish_run(run_id, run_status,
                                 extra_errors=failures,
                                 input_tokens=int(getattr(extractor, "input_tokens", 0)) - input_before,
                                 output_tokens=int(getattr(extractor, "output_tokens", 0)) - output_before)
                if request_id:
                    admin.finish_processing_request(request_id, run_status, run_id)
                LOGGER.info("run_id=%s status=%s", run_uuid, run_status)
            except Exception as error:
                admin.finish_run(run_id, "error", str(error))
                if request_id:
                    admin.finish_processing_request(request_id, "error", run_id, str(error))
                raise
            finally:
                admin.release_lock("invoice-worker", owner)
        if args.once or args.dry_run:
            break
        for _ in range(settings.poll_interval):
            if not running:
                break
            if admin.has_processing_request():
                break
            time.sleep(1)
    return 0


def load_mailboxes(settings: Settings, admin: AdminRepository,
                   requested: str | None = None) -> tuple[MailboxConfig, ...]:
    """Prefer database mailboxes; retain `.env` as a safe migration fallback."""
    dynamic: list[MailboxConfig] = []
    master_key = os.getenv("APP_MASTER_KEY", "").strip()
    if master_key:
        secret_box = SecretBox(master_key)
        for row in admin.list_rows("mailboxes", active_only=True):
            dynamic.append(MailboxConfig(
                email=row["email"], password=secret_box.decrypt(row["encrypted_password"]),
                host=row["imap_host"], port=row["imap_port"], use_ssl=bool(row["use_ssl"]),
                folder=row["input_folder"], database_id=row["id"],
            ))
    available = tuple(dynamic) or settings.mailboxes
    if not available:
        raise RuntimeError("No hay buzones activos en SQLite ni MAILBOX_N_EMAIL en .env")
    if requested:
        available = tuple(item for item in available if item.email.casefold() == requested.casefold())
        if not available:
            raise ValueError(f"El buzón {requested} no está configurado o está inactivo")
    return available


def ensure_legacy_communities(admin: AdminRepository, csv_path: Path) -> None:
    if admin.list_rows("communities") or not csv_path.is_file():
        return
    import csv
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            admin.save_community({"official_name": row["nombre_comunidad"],
                "cif": row.get("cif_ficticio"), "main_address": row["direccion"],
                "country": "España", "active": True})


if __name__ == "__main__":
    raise SystemExit(run())
