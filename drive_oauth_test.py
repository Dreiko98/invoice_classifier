from __future__ import annotations

import json
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from invoice_classifier.drive_auth import UserOAuthProvider
from invoice_classifier.drive_client import GoogleDriveClient


FOLDER_ID = "1c2-Vx0yK97hTfxDenm9hM3sc33oel1kH"
REDIRECT_URI = "http://127.0.0.1:8765/"


def authorize(provider: UserOAuthProvider) -> None:
    url, state, verifier = provider.authorization(REDIRECT_URI)
    result: dict[str, str] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            values = parse_qs(urlparse(self.path).query)
            if values.get("state", [""])[0] != state:
                self.send_response(400); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.end_headers()
                self.wfile.write("Este enlace ha caducado. Usa la pestaña de autorización más reciente.".encode())
                return
            elif values.get("error"):
                result["error"] = values["error"][0]
            else:
                result["code"] = values.get("code", [""])[0]
            self.send_response(200); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.end_headers()
            self.wfile.write("Autorización recibida. Ya puedes cerrar esta pestaña.".encode())
        def log_message(self, _format: str, *_args: object) -> None: return

    server = HTTPServer(("127.0.0.1", 8765), Handler); server.timeout = 5
    print("Abre este enlace si el navegador no se inicia:\n" + url, flush=True)
    threading.Thread(target=lambda: webbrowser.open(url), daemon=True).start()
    deadline = time.monotonic() + 900
    while not result and time.monotonic() < deadline:
        server.handle_request()
    server.server_close()
    if not result:
        raise RuntimeError("La autorización OAuth caducó tras quince minutos")
    if result.get("error") or not result.get("code"):
        raise RuntimeError("Autorización rechazada: " + result.get("error", "sin código"))
    provider.exchange_code(result["code"], REDIRECT_URI, verifier)


def main() -> None:
    provider = UserOAuthProvider(Path("oauth_client.json"), Path("oauth_token.json"))
    if not Path("oauth_token.json").exists():
        authorize(provider)
    drive = GoogleDriveClient(provider)
    before = drive.list_folder(FOLDER_ID)
    uploaded = drive.upload(FOLDER_ID, Path("drive_connection_test_20260817.txt"))
    verified = drive.get_file(str(uploaded["id"]))
    after = drive.list_folder(FOLDER_ID)
    print(json.dumps({"before": before, "uploaded": verified, "after": after}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
