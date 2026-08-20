from __future__ import annotations

import json
import mimetypes
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from .drive_auth import AccessTokenProvider


class GoogleDriveClient:
    def __init__(self, token_provider: AccessTokenProvider):
        self.token_provider = token_provider

    def list_folder(self, folder_id: str) -> list[dict[str, object]]:
        query = urllib.parse.urlencode({
            "q": f"'{folder_id}' in parents and trashed=false",
            "fields": "files(id,name,mimeType,size,modifiedTime)",
            "orderBy": "name", "pageSize": 100,
            "supportsAllDrives": "true", "includeItemsFromAllDrives": "true",
        })
        return list(self._request("GET", f"https://www.googleapis.com/drive/v3/files?{query}")["files"])

    def ensure_folder(self, parent_id: str, name: str) -> tuple[str, bool]:
        for item in self.list_folder(parent_id):
            if item.get("name") == name and item.get("mimeType") == "application/vnd.google-apps.folder":
                return str(item["id"]), False
        payload = json.dumps({"name": name, "mimeType": "application/vnd.google-apps.folder",
                              "parents": [parent_id]}).encode()
        query = urllib.parse.urlencode({"fields": "id,name,parents", "supportsAllDrives": "true"})
        result = self._request("POST", f"https://www.googleapis.com/drive/v3/files?{query}", payload,
                               "application/json; charset=UTF-8")
        return str(result["id"]), True

    def upload(self, folder_id: str, path: Path, *, filename: str | None = None) -> dict[str, object]:
        boundary = "salvest-" + uuid.uuid4().hex
        name = filename or path.name
        metadata = json.dumps({"name": name, "parents": [folder_id]}).encode()
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode()
                + metadata + f"\r\n--{boundary}\r\nContent-Type: {content_type}\r\n\r\n".encode()
                + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode())
        query = urllib.parse.urlencode({"uploadType": "multipart", "supportsAllDrives": "true",
                                        "fields": "id,name,parents,mimeType,size,webViewLink"})
        return self._request("POST", f"https://www.googleapis.com/upload/drive/v3/files?{query}", body,
                             f"multipart/related; boundary={boundary}")

    def get_file(self, file_id: str) -> dict[str, object]:
        query = urllib.parse.urlencode({"fields": "id,name,parents,mimeType,size,trashed,webViewLink",
                                        "supportsAllDrives": "true"})
        return self._request("GET", f"https://www.googleapis.com/drive/v3/files/{file_id}?{query}")

    def available_filename(self, folder_id: str, desired: str) -> str:
        names = {str(item.get("name", "")) for item in self.list_folder(folder_id)}
        if desired not in names:
            return desired
        path = Path(desired)
        index = 2
        while True:
            candidate = f"{path.stem} ({index}){path.suffix}"
            if candidate not in names:
                return candidate
            index += 1

    def _request(self, method: str, url: str, data: bytes | None = None,
                 content_type: str | None = None) -> dict[str, object]:
        headers = {"Authorization": "Bearer " + self.token_provider.access_token()}
        if content_type:
            headers["Content-Type"] = content_type
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"Drive HTTP {error.code}: {error.read().decode()}") from error
