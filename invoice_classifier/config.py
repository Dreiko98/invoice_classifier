from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


def env_bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class MailboxConfig:
    email: str
    password: str
    host: str | None = None
    port: int | None = None
    use_ssl: bool | None = None
    folder: str | None = None
    database_id: int | None = None


@dataclass(frozen=True)
class Settings:
    imap_host: str
    imap_port: int
    imap_use_ssl: bool
    imap_folder: str
    imap_max_retries: int
    imap_retry_delay: float
    poll_interval: int
    mailboxes: tuple[MailboxConfig, ...]
    openai_api_key: str
    openai_model: str
    threshold: float
    communities_csv: Path
    data_dir: Path
    sqlite_path: Path
    max_attachment_bytes: int

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        data_dir = Path(os.getenv("DATA_DIR", "data"))
        indexes = sorted({
            int(match.group(1))
            for key in os.environ
            if (match := re.fullmatch(r"MAILBOX_(\d+)_EMAIL", key))
        })
        mailboxes = tuple(
            MailboxConfig(
                email=os.getenv(f"MAILBOX_{index}_EMAIL", "").strip(),
                password=os.getenv(f"MAILBOX_{index}_PASSWORD", ""),
            )
            for index in indexes
            if os.getenv(f"MAILBOX_{index}_EMAIL", "").strip()
        )
        settings = cls(
            imap_host=os.getenv("IMAP_HOST", "imap.ionos.es"),
            imap_port=int(os.getenv("IMAP_PORT", "993")),
            imap_use_ssl=env_bool("IMAP_USE_SSL", True),
            imap_folder=os.getenv("IMAP_FOLDER", "INBOX"),
            imap_max_retries=int(os.getenv("IMAP_MAX_RETRIES", "3")),
            imap_retry_delay=float(os.getenv("IMAP_RETRY_DELAY_SECONDS", "2")),
            poll_interval=int(os.getenv("POLL_INTERVAL_SECONDS", "90")),
            mailboxes=mailboxes,
            openai_api_key=os.getenv("OPENAI_API_KEY", ""),
            openai_model=os.getenv("OPENAI_MODEL", "gpt-5.6-luna"),
            threshold=float(os.getenv("CLASSIFICATION_THRESHOLD", "92")),
            communities_csv=Path(os.getenv("COMMUNITIES_CSV", "assets/comunidades.csv")),
            data_dir=data_dir,
            sqlite_path=Path(os.getenv("SQLITE_PATH", str(data_dir / "processing.sqlite3"))),
            max_attachment_bytes=int(os.getenv("MAX_ATTACHMENT_BYTES", str(25 * 1024 * 1024))),
        )
        settings.validate(require_mailboxes=False)
        return settings

    def validate(self, *, require_mailboxes: bool = True) -> None:
        if require_mailboxes and not self.mailboxes:
            raise RuntimeError("No hay buzones MAILBOX_N_EMAIL configurados")
        missing = [mailbox.email for mailbox in self.mailboxes if not mailbox.password]
        if missing:
            raise RuntimeError(f"Falta contraseña para {', '.join(missing)}")
        if not self.openai_api_key:
            raise RuntimeError("Falta OPENAI_API_KEY")
        if not 0 <= self.threshold <= 100:
            raise ValueError("CLASSIFICATION_THRESHOLD debe estar entre 0 y 100")
        if not 1 <= self.imap_max_retries <= 10:
            raise ValueError("IMAP_MAX_RETRIES debe estar entre 1 y 10")
        if self.imap_retry_delay < 0:
            raise ValueError("IMAP_RETRY_DELAY_SECONDS no puede ser negativo")
        if self.poll_interval < 60 or self.poll_interval > 3600:
            raise ValueError("POLL_INTERVAL_SECONDS debe estar entre 60 y 3600")
        if self.max_attachment_bytes < 1024 or self.max_attachment_bytes > 100 * 1024 * 1024:
            raise ValueError("MAX_ATTACHMENT_BYTES debe estar entre 1 KiB y 100 MiB")

    def selected_mailboxes(self, requested: str | None) -> tuple[MailboxConfig, ...]:
        if requested is None:
            return self.mailboxes
        selected = tuple(item for item in self.mailboxes if item.email.casefold() == requested.casefold())
        if not selected:
            raise ValueError(f"El buzón {requested} no está configurado")
        return selected
