from __future__ import annotations

import csv
import json
import re
import unicodedata
from pathlib import Path

from invoice_classifier.drive_auth import UserOAuthProvider
from invoice_classifier.drive_client import GoogleDriveClient


ROOT_FOLDER_ID = "1c2-Vx0yK97hTfxDenm9hM3sc33oel1kH"
CSV_PATH = Path("Comunidades_Salvest_CORREGIDO.csv")


def community_code(value: str) -> str:
    value = value.strip()
    if not value.isdigit():
        raise ValueError(f"Código no numérico: {value}")
    return value.zfill(2) if int(value) < 10 else str(int(value))


def token(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().upper()
    return re.sub(r"[^A-Z0-9]+", "-", normalized).strip("-")


def main() -> None:
    with CSV_PATH.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter=";"))
    if len(rows) != 65:
        raise RuntimeError(f"Se esperaban 65 comunidades y hay {len(rows)}")
    provider = UserOAuthProvider(Path("oauth_client.json"), Path("oauth_token.json"))
    drive = GoogleDriveClient(provider)
    created_communities = created_document_folders = reused = 0
    folders: dict[str, dict[str, str]] = {}
    for row in rows:
        code = community_code(row["Código"])
        if code in {"100", "200"}:
            raise RuntimeError(f"Comunidad excluida presente: {code}")
        folder_name = f"{code} - {row['Comunidad'].strip()}"
        community_id, created = drive.ensure_folder(ROOT_FOLDER_ID, folder_name)
        created_communities += int(created); reused += int(not created)
        document_id, document_created = drive.ensure_folder(community_id, "Doc año en Vigor")
        created_document_folders += int(document_created)
        folders[code] = {"community_id": community_id, "document_id": document_id, "name": folder_name}
    Path("drive_test_folders.json").write_text(json.dumps(folders, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"communities": len(folders), "created_communities": created_communities,
                      "reused_communities": reused, "created_document_folders": created_document_folders}, indent=2))


if __name__ == "__main__":
    main()
