from __future__ import annotations

import hashlib
import hmac
import secrets
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from werkzeug.security import check_password_hash, generate_password_hash


def password_hash(password: str) -> str:
    if len(password) < 12:
        raise ValueError("La contraseña debe tener al menos 12 caracteres")
    return generate_password_hash(password, method="scrypt")


def password_matches(stored_hash: str, password: str) -> bool:
    return check_password_hash(stored_hash, password)


def random_token() -> str:
    return secrets.token_urlsafe(48)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def constant_time_equal(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode(), right.encode())


class SecretBox:
    def __init__(self, key: str) -> None:
        if not key:
            raise ValueError("Se necesita una clave maestra")
        self._fernet = Fernet(key.encode())

    def encrypt(self, value: str) -> str:
        if not value:
            raise ValueError("El secreto no puede estar vacío")
        return self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, value: str) -> str:
        try:
            return self._fernet.decrypt(value.encode()).decode()
        except InvalidToken as error:
            raise ValueError("No se pudo descifrar el secreto con APP_MASTER_KEY") from error


def validate_storage_path(candidate: str | Path, allowed_roots: tuple[Path, ...]) -> Path:
    path = Path(candidate).expanduser().resolve()
    for root in allowed_roots:
        resolved_root = root.resolve()
        if path == resolved_root or resolved_root in path.parents:
            return path
    raise ValueError("La ruta está fuera de los directorios autorizados")
