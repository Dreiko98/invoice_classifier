from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


DRIVE_SCOPE = "https://www.googleapis.com/auth/drive"


class AccessTokenProvider(Protocol):
    """Authentication boundary; a delegated provider can replace OAuth later."""

    def access_token(self) -> str: ...


@dataclass
class UserOAuthProvider:
    client_file: Path
    token_file: Path

    def access_token(self) -> str:
        token = self._load_token()
        if token.get("access_token") and float(token.get("expires_at", 0)) > time.time() + 60:
            return str(token["access_token"])
        if not token.get("refresh_token"):
            raise RuntimeError("Falta autorización inicial de Google Drive")
        refreshed = self._token_request({
            "client_id": self._client()["client_id"],
            "client_secret": self._client()["client_secret"],
            "refresh_token": token["refresh_token"],
            "grant_type": "refresh_token",
        })
        refreshed["refresh_token"] = token["refresh_token"]
        self._save_token(refreshed)
        return str(refreshed["access_token"])

    def authorization(self, redirect_uri: str) -> tuple[str, str, str]:
        client = self._client()
        verifier = secrets.token_urlsafe(64)
        challenge = urllib.parse.quote_from_bytes(
            __import__("base64").urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
        )
        state = secrets.token_urlsafe(32)
        query = urllib.parse.urlencode({
            "client_id": client["client_id"], "redirect_uri": redirect_uri,
            "response_type": "code", "scope": DRIVE_SCOPE,
            "access_type": "offline", "prompt": "consent", "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256",
        })
        return "https://accounts.google.com/o/oauth2/v2/auth?" + query, state, verifier

    def exchange_code(self, code: str, redirect_uri: str, verifier: str) -> None:
        client = self._client()
        token = self._token_request({
            "client_id": client["client_id"], "client_secret": client["client_secret"],
            "code": code, "code_verifier": verifier, "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        })
        if not token.get("refresh_token"):
            raise RuntimeError("Google no devolvió refresh_token")
        self._save_token(token)

    def _client(self) -> dict[str, str]:
        data = json.loads(self.client_file.read_text(encoding="utf-8"))
        client = data.get("installed")
        if not isinstance(client, dict):
            raise RuntimeError("oauth_client.json no es un cliente OAuth de escritorio")
        return client

    def _load_token(self) -> dict[str, object]:
        if not self.token_file.exists():
            return {}
        return json.loads(self.token_file.read_text(encoding="utf-8"))

    def _save_token(self, token: dict[str, object]) -> None:
        token["expires_at"] = time.time() + int(token.get("expires_in", 3600))
        self.token_file.write_text(json.dumps(token, indent=2), encoding="utf-8")
        os.chmod(self.token_file, 0o600)

    @staticmethod
    def _token_request(fields: dict[str, object]) -> dict[str, object]:
        request = urllib.request.Request(
            "https://oauth2.googleapis.com/token",
            data=urllib.parse.urlencode(fields).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"OAuth HTTP {error.code}: {error.read().decode()}") from error
