from __future__ import annotations

import argparse
import logging
import signal
import time
from pathlib import Path

from .classifier import CommunityClassifier, load_communities, slugify
from .config import MailboxConfig, Settings
from .extractor import OpenAIInvoiceExtractor
from .imap_client import ImapClient
from .message_parser import ParsedAttachment, ParsedMessage, parse_message
from .processor import InvoiceProcessor
from .storage import ProcessingRepository


LOGGER = logging.getLogger(__name__)


def staging_path(data_dir: Path, mailbox: str, uid: str, index: int,
                 attachment: ParsedAttachment) -> Path:
    folder = data_dir / "incoming" / slugify(mailbox)
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{uid}-{index}-{attachment.safe_filename}"


def process_attachment(*, client: ImapClient, repository: ProcessingRepository,
                       processor: InvoiceProcessor, message: ParsedMessage,
                       attachment: ParsedAttachment, uid: str, index: int,
                       data_dir: Path) -> None:
    mailbox = client.mailbox.email
    prior = repository.find_completed_hash(attachment.sha256)
    same_identity = bool(
        prior is not None
        and prior["mailbox"] == mailbox
        and prior["uidvalidity"] == client.uidvalidity
        and prior["message_uid"] == uid
    )
    if same_identity:
        LOGGER.info("mailbox=%s uid=%s attachment=%s status=already_recorded",
                    mailbox, uid, attachment.original_filename)
        return
    repository.register_downloaded(
        mailbox=mailbox, uidvalidity=client.uidvalidity, uid=uid,
        message_id=message.message_id, sender=message.sender, subject=message.subject,
        received_at=message.received_at, filename=attachment.original_filename,
        digest=attachment.sha256,
    )
    if prior is not None:
        repository.mark_duplicate(mailbox, client.uidvalidity, uid, attachment.sha256, prior)
        LOGGER.info("mailbox=%s uid=%s attachment=%s status=duplicate",
                    mailbox, uid, attachment.original_filename)
        return
    path = staging_path(data_dir, mailbox, uid, index, attachment)
    path.write_bytes(attachment.payload)
    repository.set_status(mailbox, client.uidvalidity, uid, attachment.sha256, "processing")
    result = processor.process(path, attachment.original_filename)
    repository.complete_attachment(mailbox, client.uidvalidity, uid, attachment.sha256, result)
    LOGGER.info("mailbox=%s uid=%s attachment=%s status=%s output=%s confidence=%.2f",
                mailbox, uid, attachment.original_filename, result.status,
                result.destination, result.confidence)


def finish_success(client: ImapClient, repository: ProcessingRepository, uid: str,
                   pdf_count: int) -> None:
    mailbox = client.mailbox.email
    repository.record_message(mailbox, client.uidvalidity, uid, "completed", pdf_count)
    try:
        client.mark_seen(uid)
    except Exception as error:
        incident = f"Clasificación correcta; no se pudo marcar como leído: {error}"
        repository.add_incident(mailbox, client.uidvalidity, uid, incident)
        LOGGER.warning("mailbox=%s uid=%s status=mark_seen_failed error=%s",
                       mailbox, uid, error)
    try:
        client.move(uid, "Procesados")
    except Exception as error:
        incident = f"Clasificación correcta; no se pudo mover a Procesados: {error}"
        repository.add_incident(mailbox, client.uidvalidity, uid, incident)
        LOGGER.warning("mailbox=%s uid=%s status=classified_move_failed error=%s",
                       mailbox, uid, error)


def finish_error(client: ImapClient, repository: ProcessingRepository, uid: str,
                 pdf_count: int, error: Exception) -> None:
    mailbox = client.mailbox.email
    repository.record_message(mailbox, client.uidvalidity, uid, "error", pdf_count, str(error))
    try:
        client.move(uid, "Errores")
    except Exception as move_error:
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
        settings.imap_host, settings.imap_port, settings.imap_use_ssl, mailbox,
        settings.imap_folder, settings.imap_max_retries, settings.imap_retry_delay,
    ) as client:
        LOGGER.info("mailbox=%s status=connected uidvalidity=%s", mailbox.email, client.uidvalidity)
        for uid in client.list_uids():
            if max_emails is not None and examined >= max_emails:
                break
            if repository.is_message_terminal(mailbox.email, client.uidvalidity, uid):
                continue
            raw = client.fetch_message(uid)
            message = parse_message(raw)
            examined += 1
            if dry_run:
                LOGGER.info("mailbox=%s uid=%s status=dry_run pdf_count=%s subject=%r",
                            mailbox.email, uid, len(message.attachments), message.subject)
                for attachment in message.attachments:
                    duplicate = repository.find_completed_hash(attachment.sha256) is not None
                    LOGGER.info("mailbox=%s uid=%s attachment=%s sha256=%s duplicate=%s",
                                mailbox.email, uid, attachment.original_filename,
                                attachment.sha256, duplicate)
                continue
            if not message.attachments:
                repository.record_message(mailbox.email, client.uidvalidity, uid, "ignored", 0)
                LOGGER.info("mailbox=%s uid=%s status=ignored reason=no_pdf", mailbox.email, uid)
                continue
            try:
                for index, attachment in enumerate(message.attachments, 1):
                    try:
                        process_attachment(
                            client=client, repository=repository, processor=processor,
                            message=message, attachment=attachment, uid=uid, index=index,
                            data_dir=settings.data_dir,
                        )
                    except Exception as error:
                        repository.set_status(
                            mailbox.email, client.uidvalidity, uid,
                            attachment.sha256, "error", str(error),
                        )
                        raise
                finish_success(client, repository, uid, len(message.attachments))
            except Exception as error:
                LOGGER.exception("mailbox=%s uid=%s status=error", mailbox.email, uid)
                finish_error(client, repository, uid, len(message.attachments), error)
    return examined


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
              *, dry_run: bool = False, max_emails: int | None = None) -> None:
    for mailbox in selected:
        try:
            process_mailbox(
                settings, mailbox, repository, processor,
                dry_run=dry_run, max_emails=max_emails,
            )
        except Exception:
            LOGGER.exception("mailbox=%s status=mailbox_failed", mailbox.email)


def run(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.max_emails is not None and args.max_emails < 1:
        raise SystemExit("--max-emails debe ser mayor que cero")
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = Settings.from_env()
    selected = settings.selected_mailboxes(args.mailbox)
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    repository = ProcessingRepository(settings.sqlite_path)
    processor = InvoiceProcessor(
        OpenAIInvoiceExtractor(settings.openai_api_key, settings.openai_model),
        CommunityClassifier(load_communities(settings.communities_csv), settings.threshold),
        settings.data_dir,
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
        run_cycle(settings, selected, repository, processor,
                  dry_run=args.dry_run, max_emails=args.max_emails)
        if args.once or args.dry_run:
            break
        for _ in range(settings.poll_interval):
            if not running:
                break
            time.sleep(1)
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
