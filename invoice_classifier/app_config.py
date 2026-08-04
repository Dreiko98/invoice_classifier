from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from cryptography.fernet import Fernet
from dotenv import load_dotenv


@dataclass(frozen=True)
class AppConfig:
    database_path: Path
    data_dir: Path
    allowed_storage_roots: tuple[Path, ...]
    master_key: str
    secret_key: str
    session_hours: int
    secure_cookies: bool
    web_host: str
    web_port: int
    admin_username: str | None
    admin_password: str | None

    @classmethod
    def from_env(cls, *, require_master_key: bool = True) -> "AppConfig":
        load_dotenv()
        data_dir = Path(os.getenv("DATA_DIR", "data")).resolve()
        database_path = Path(
            os.getenv("SQLITE_PATH", str(data_dir / "processing.sqlite3"))
        ).resolve()
        raw_roots = os.getenv("ALLOWED_STORAGE_ROOTS", str(data_dir))
        roots = tuple(
            Path(item.strip()).resolve() for item in raw_roots.split(os.pathsep) if item.strip()
        ) or (data_dir,)
        master_key = os.getenv("APP_MASTER_KEY", "").strip()
        if require_master_key and not master_key:
            raise RuntimeError("Falta APP_MASTER_KEY; genera una clave Fernet y guárdala en .env")
        if master_key:
            try:
                Fernet(master_key.encode())
            except (ValueError, TypeError) as error:
                raise RuntimeError("APP_MASTER_KEY no es una clave Fernet válida") from error
        secret = os.getenv("APP_SECRET_KEY", "").strip()
        if require_master_key and len(secret) < 32:
            raise RuntimeError("APP_SECRET_KEY debe contener al menos 32 caracteres aleatorios")
        return cls(
            database_path=database_path,
            data_dir=data_dir,
            allowed_storage_roots=roots,
            master_key=master_key,
            secret_key=secret,
            session_hours=max(1, int(os.getenv("SESSION_HOURS", "12"))),
            secure_cookies=os.getenv("COOKIE_SECURE", "false").lower() in {"1", "true", "yes"},
            web_host=os.getenv("WEB_HOST", "0.0.0.0"),
            web_port=int(os.getenv("WEB_PORT", "8080")),
            admin_username=os.getenv("INITIAL_ADMIN_USERNAME") or None,
            admin_password=os.getenv("INITIAL_ADMIN_PASSWORD") or None,
        )


def generate_master_key() -> str:
    return Fernet.generate_key().decode()
