from __future__ import annotations

import argparse
import getpass
import os
import shutil
import csv
from pathlib import Path

from .admin_repository import AdminRepository
from .app_config import AppConfig, generate_master_key
from .classifier import slugify
from .config import Settings
from .imap_client import ImapClient
from .main import load_mailboxes
from .security import SecretBox, validate_storage_path


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description="Administración del clasificador")
    commands = root.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("create-admin", help="Crea o actualiza el administrador")
    admin.add_argument("--username")
    commands.add_parser("generate-master-key", help="Genera una APP_MASTER_KEY")
    commands.add_parser("import-mailboxes-from-env", help="Importa buzones y cifra sus claves")
    communities = commands.add_parser("import-communities", help="Importa el CSV heredado")
    communities.add_argument("--csv", default=None)
    test = commands.add_parser("test-mailbox", help="Prueba un buzón configurado")
    test.add_argument("email", nargs="?")
    test.add_argument("--mailbox-id", type=int)
    commands.add_parser("sync-imap-folders", help="Crea carpetas de comunidades")
    migrate = commands.add_parser("migrate-files", help="Organiza el histórico por año/mes")
    migrate.add_argument("--run", action="store_true", help="Aplica cambios; por defecto dry-run")
    return root


def run(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "generate-master-key":
        print(generate_master_key())
        return 0
    config = AppConfig.from_env()
    repo = AdminRepository(config.database_path)
    box = SecretBox(config.master_key)
    if args.command == "create-admin":
        username = args.username or config.admin_username or input("Usuario: ").strip()
        password = config.admin_password or getpass.getpass("Contraseña: ")
        repo.create_admin(username, password)
        print(f"Administrador {username!r} creado o actualizado.")
        return 0
    if args.command == "import-mailboxes-from-env":
        legacy = Settings.from_env()
        count = 0
        for mailbox in legacy.mailboxes:
            with repo.connect() as db:
                existing = db.execute("SELECT id FROM mailboxes WHERE email=?", (mailbox.email.casefold(),)).fetchone()
            repo.save_mailbox({"descriptive_name": mailbox.email, "email": mailbox.email,
                "imap_host": legacy.imap_host, "imap_port": legacy.imap_port,
                "use_ssl": legacy.imap_use_ssl, "username": mailbox.email,
                "input_folder": legacy.imap_folder, "active": True}, box.encrypt(mailbox.password),
                existing["id"] if existing else None)
            count += 1
        print(f"Importados {count} buzones. No se han mostrado contraseñas.")
        return 0
    if args.command == "import-communities":
        legacy = Settings.from_env()
        path = Path(args.csv) if args.csv else legacy.communities_csv
        count = 0
        with path.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                with repo.connect() as db:
                    existing = db.execute("SELECT id FROM communities WHERE official_name=?",
                                          (row["nombre_comunidad"],)).fetchone()
                repo.save_community({"official_name": row["nombre_comunidad"], "cif": row.get("cif_ficticio"),
                    "main_address": row["direccion"], "country": "España", "active": True},
                    existing["id"] if existing else None)
                count += 1
        print(f"Importadas {count} comunidades desde {path}.")
        return 0
    if args.command == "migrate-files":
        with repo.connect() as db:
            rows = list(db.execute("SELECT id,output_path,processed_at,community FROM processed_attachments WHERE status='classified' AND output_path IS NOT NULL"))
        for row in rows:
            old = Path(row["output_path"])
            if not old.is_file():
                continue
            root = validate_storage_path(old, config.allowed_storage_roots)
            date = (row["processed_at"] or "0000-00")[:7].split("-")
            target = old.parent / date[0] / date[1] / old.name
            print(f"{old} -> {target}")
            if args.run:
                target.parent.mkdir(parents=True, exist_ok=True)
                target = Path(str(target)) if not target.exists() else target.with_name(target.stem + "_migrated" + target.suffix)
                shutil.move(root, target)
                with repo.connect() as db:
                    db.execute("UPDATE processed_attachments SET output_path=?,destination_folder=? WHERE id=?", (str(target), str(target.parent), row["id"]))
        print("Migración aplicada." if args.run else "Dry-run: no se ha movido ningún archivo.")
        return 0
    settings = Settings.from_env()
    requested_email = getattr(args, "email", None)
    if getattr(args, "mailbox_id", None):
        row = repo.row("mailboxes", args.mailbox_id)
        if not row or not row["active"]:
            raise SystemExit("El buzón indicado no existe o está inactivo")
        requested_email = row["email"]
    mailboxes = load_mailboxes(settings, repo, requested_email)
    if args.command == "test-mailbox":
        mailbox = mailboxes[0]
        with ImapClient(mailbox.host or settings.imap_host, mailbox.port or settings.imap_port,
                        settings.imap_use_ssl if mailbox.use_ssl is None else mailbox.use_ssl,
                        mailbox, mailbox.folder or "INBOX", 1, 0) as client:
            print(f"Conexión correcta: {mailbox.email}; UIDVALIDITY={client.uidvalidity}")
        return 0
    if args.command == "sync-imap-folders":
        communities = repo.list_rows("communities", active_only=True)
        for mailbox in mailboxes:
            if mailbox.database_id is None:
                raise SystemExit("Importa primero los buzones en SQLite con import-mailboxes-from-env")
            with ImapClient(mailbox.host or settings.imap_host, mailbox.port or settings.imap_port,
                            settings.imap_use_ssl if mailbox.use_ssl is None else mailbox.use_ssl,
                            mailbox, mailbox.folder or "INBOX", settings.imap_max_retries,
                            settings.imap_retry_delay) as client:
                for community in communities:
                    folder_name = community["imap_folder_name"] or slugify(community["official_name"])
                    path = client.ensure_folder(f"Facturas/{folder_name}")
                    with repo.connect() as db:
                        db.execute("DELETE FROM mailbox_folders WHERE mailbox_id=? AND community_id=? AND purpose='community'",
                                   (mailbox.database_id, community["id"]))
                        db.execute("""INSERT INTO mailbox_folders(mailbox_id,community_id,purpose,folder_name,
                            folder_path,delimiter,created_at,last_verified_at,status)
                            VALUES (?,?,'community',?,?,?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,'ready')""",
                            (mailbox.database_id, community["id"], folder_name, path, client.delimiter))
                for purpose, fixed in (("unclassified", "Facturas/Sin clasificar"),
                                       ("error", "Facturas/Errores"),
                                       ("review", "Facturas/Pendientes de revisión")):
                    path = client.ensure_folder(fixed)
                    with repo.connect() as db:
                        db.execute("DELETE FROM mailbox_folders WHERE mailbox_id=? AND purpose=? AND community_id IS NULL",
                                   (mailbox.database_id, purpose))
                        db.execute("""INSERT INTO mailbox_folders(mailbox_id,community_id,purpose,folder_name,
                            folder_path,delimiter,created_at,last_verified_at,status)
                            VALUES (?,NULL,?,?,?,?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,'ready')""",
                            (mailbox.database_id, purpose, fixed.rsplit('/',1)[-1], path, client.delimiter))
            print(f"Carpetas sincronizadas: {mailbox.email}")
        return 0
    return 2
