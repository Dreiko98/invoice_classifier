from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from .classifier import normalize
from .migrations.runner import connect_database, run_migrations
from .security import password_hash, token_hash


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class AdminRepository:
    def __init__(self, path: Path) -> None:
        self.path = path
        run_migrations(path)

    def connect(self) -> sqlite3.Connection:
        return connect_database(self.path)

    def create_admin(self, username: str, password: str, display_name: str = "Administrador") -> int:
        username = username.strip().casefold()
        if not username:
            raise ValueError("El usuario es obligatorio")
        hashed = password_hash(password)
        with self.connect() as db:
            cursor = db.execute(
                """INSERT INTO users(username,password_hash,display_name) VALUES (?,?,?)
                   ON CONFLICT(username) DO UPDATE SET password_hash=excluded.password_hash,
                   display_name=excluded.display_name,active=1,updated_at=CURRENT_TIMESTAMP""",
                (username, hashed, display_name.strip()),
            )
            row = db.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()
            return int(row["id"] if row else cursor.lastrowid)

    def user_by_username(self, username: str) -> sqlite3.Row | None:
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM users WHERE username=? AND active=1", (username.strip().casefold(),)
            ).fetchone()

    def login_is_limited(self, ip: str, *, minutes: int = 15, maximum: int = 5) -> bool:
        since = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
        with self.connect() as db:
            count = db.execute(
                "SELECT COUNT(*) FROM login_attempts WHERE ip_address=? AND successful=0 AND attempted_at>=?",
                (ip, since),
            ).fetchone()[0]
        return count >= maximum

    def record_login(self, username: str, ip: str, successful: bool) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO login_attempts(username,ip_address,successful,attempted_at) VALUES (?,?,?,?)",
                (username[:200], ip[:100], int(successful), utc_now()),
            )
            if successful:
                db.execute("UPDATE users SET last_login_at=? WHERE username=?", (utc_now(), username))

    def create_session(self, raw_token: str, user_id: int, csrf: str, hours: int,
                       ip: str, user_agent: str) -> None:
        expires = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()
        with self.connect() as db:
            db.execute(
                """INSERT INTO web_sessions(token_hash,user_id,csrf_token,expires_at,ip_address,user_agent)
                   VALUES (?,?,?,?,?,?)""",
                (token_hash(raw_token), user_id, csrf, expires, ip[:100], user_agent[:500]),
            )

    def get_session(self, raw_token: str) -> sqlite3.Row | None:
        with self.connect() as db:
            row = db.execute(
                """SELECT s.*,u.username,u.display_name FROM web_sessions s JOIN users u ON u.id=s.user_id
                   WHERE s.token_hash=? AND s.expires_at>? AND u.active=1""",
                (token_hash(raw_token), utc_now()),
            ).fetchone()
            if row:
                db.execute("UPDATE web_sessions SET last_seen_at=? WHERE token_hash=?", (utc_now(), token_hash(raw_token)))
            return row

    def delete_session(self, raw_token: str) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM web_sessions WHERE token_hash=?", (token_hash(raw_token),))

    def list_rows(self, table: str, *, search: str = "", active_only: bool = False) -> list[sqlite3.Row]:
        allowed = {"communities": ("official_name", "main_address"), "suppliers": ("official_name", "cif"),
                   "mailboxes": ("descriptive_name", "email"), "service_types": ("name", "normalized_name")}
        if table not in allowed:
            raise ValueError("Tabla no permitida")
        clauses, params = [], []
        if search:
            fields = allowed[table]
            clauses.append("(" + " OR ".join(f"{field} LIKE ?" for field in fields) + ")")
            params.extend([f"%{search}%"] * len(fields))
        if active_only:
            clauses.append("active=1")
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self.connect() as db:
            return list(db.execute(f"SELECT * FROM {table}{where} ORDER BY 1 DESC", params))

    def row(self, table: str, row_id: int) -> sqlite3.Row | None:
        if table not in {"communities", "suppliers", "mailboxes", "processed_attachments"}:
            raise ValueError("Tabla no permitida")
        with self.connect() as db:
            return db.execute(f"SELECT * FROM {table} WHERE id=?", (row_id,)).fetchone()

    def save_community(self, values: dict[str, Any], row_id: int | None = None) -> int:
        fields = ("official_name", "cif", "main_address", "postal_code", "city", "province", "country",
                  "president_name", "president_email", "president_phone", "manager_name", "internal_reference",
                  "notes", "imap_folder_name", "active", "start_date", "end_date")
        data = {field: values.get(field) or None for field in fields}
        if not data["official_name"] or not data["main_address"]:
            raise ValueError("Nombre oficial y dirección son obligatorios")
        data["country"] = data["country"] or "España"
        data["active"] = 1 if values.get("active") else 0
        data["normalized_name"] = normalize(str(data["official_name"]))
        with self.connect() as db:
            if row_id:
                assignments = ",".join(f"{field}=?" for field in (*fields, "normalized_name"))
                db.execute(f"UPDATE communities SET {assignments},updated_at=? WHERE id=?",
                           (*[data[f] for f in fields], data["normalized_name"], utc_now(), row_id))
                result = row_id
            else:
                columns = (*fields, "normalized_name")
                cursor = db.execute(f"INSERT INTO communities({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                                    tuple(data[f] for f in columns))
                result = int(cursor.lastrowid)
        return result

    def save_supplier(self, values: dict[str, Any], row_id: int | None = None) -> int:
        fields = ("official_name", "cif", "main_service_type_id", "address", "email", "phone", "website", "notes", "active")
        data = {field: values.get(field) or None for field in fields}
        if not data["official_name"]:
            raise ValueError("El nombre oficial es obligatorio")
        data["active"] = 1 if values.get("active") else 0
        data["normalized_name"] = normalize(str(data["official_name"]))
        with self.connect() as db:
            if row_id:
                assignments = ",".join(f"{field}=?" for field in (*fields, "normalized_name"))
                db.execute(f"UPDATE suppliers SET {assignments},updated_at=? WHERE id=?",
                           (*[data[f] for f in fields], data["normalized_name"], utc_now(), row_id))
                result = row_id
            else:
                columns = (*fields, "normalized_name")
                cursor = db.execute(f"INSERT INTO suppliers({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                                    tuple(data[f] for f in columns))
                result = int(cursor.lastrowid)
            if "service_type_ids" in values:
                db.execute("DELETE FROM supplier_service_types WHERE supplier_id=?", (result,))
                for service_id in values.get("service_type_ids", []):
                    db.execute("INSERT OR IGNORE INTO supplier_service_types(supplier_id,service_type_id) VALUES (?,?)",
                               (result, int(service_id)))
            return result

    def supplier_service_ids(self, supplier_id: int) -> set[int]:
        with self.connect() as db:
            return {row[0] for row in db.execute("SELECT service_type_id FROM supplier_service_types WHERE supplier_id=?", (supplier_id,))}

    def save_service_type(self, name: str, row_id: int | None = None) -> int:
        name = name.strip()
        if not name:
            raise ValueError("El nombre es obligatorio")
        with self.connect() as db:
            if row_id:
                db.execute("UPDATE service_types SET name=?,normalized_name=? WHERE id=?",
                           (name, normalize(name), row_id))
                return row_id
            cursor = db.execute("INSERT INTO service_types(name,normalized_name) VALUES (?,?)",
                                (name, normalize(name)))
            return int(cursor.lastrowid)

    def save_mailbox(self, values: dict[str, Any], encrypted_password: str | None,
                     row_id: int | None = None) -> int:
        with self.connect() as db:
            existing = db.execute("SELECT encrypted_password FROM mailboxes WHERE id=?", (row_id,)).fetchone() if row_id else None
            password = encrypted_password or (existing[0] if existing else None)
            if not password:
                raise ValueError("La contraseña es obligatoria")
            data = (
                values.get("descriptive_name", "").strip(), values.get("email", "").strip().casefold(),
                values.get("imap_host", "imap.ionos.es").strip(), int(values.get("imap_port", 993)),
                1 if values.get("use_ssl") else 0, values.get("username", "").strip(), password,
                values.get("input_folder", "INBOX").strip(), 1 if values.get("active") else 0,
            )
            if not data[0] or not data[1] or not data[5]:
                raise ValueError("Nombre, correo y usuario son obligatorios")
            if row_id:
                db.execute("""UPDATE mailboxes SET descriptive_name=?,email=?,imap_host=?,imap_port=?,use_ssl=?,
                    username=?,encrypted_password=?,input_folder=?,active=?,updated_at=CURRENT_TIMESTAMP WHERE id=?""", (*data, row_id))
                return row_id
            cursor = db.execute("""INSERT INTO mailboxes(descriptive_name,email,imap_host,imap_port,use_ssl,username,
                encrypted_password,input_folder,active) VALUES (?,?,?,?,?,?,?,?,?)""", data)
            return int(cursor.lastrowid)

    def archive(self, table: str, row_id: int) -> None:
        if table not in {"communities", "suppliers", "mailboxes"}:
            raise ValueError("Entidad no permitida")
        with self.connect() as db:
            db.execute(f"UPDATE {table} SET active=0,updated_at=CURRENT_TIMESTAMP WHERE id=?", (row_id,))

    def related_values(self, table: str, owner_field: str, owner_id: int) -> list[sqlite3.Row]:
        allowed = {("community_aliases", "community_id"), ("community_identifiers", "community_id"),
                   ("supplier_aliases", "supplier_id")}
        if (table, owner_field) not in allowed:
            raise ValueError("Relación no permitida")
        with self.connect() as db:
            return list(db.execute(f"SELECT * FROM {table} WHERE {owner_field}=? ORDER BY id", (owner_id,)))

    def add_related_value(self, table: str, owner_field: str, owner_id: int,
                          value_type: str, value: str) -> int:
        allowed = {("community_aliases", "community_id", "alias_type"),
                   ("community_identifiers", "community_id", "identifier_type"),
                   ("supplier_aliases", "supplier_id", "alias_type")}
        type_field = next((item[2] for item in allowed if item[:2] == (table, owner_field)), None)
        value = value.strip()
        if not type_field or not value:
            raise ValueError("Tipo o valor no válido")
        with self.connect() as db:
            cursor = db.execute(f"INSERT INTO {table}({owner_field},{type_field},value,normalized_value) VALUES (?,?,?,?)",
                                (owner_id, value_type[:50], value, normalize(value)))
            return int(cursor.lastrowid)

    def delete_related_value(self, table: str, row_id: int) -> None:
        if table not in {"community_aliases", "community_identifiers", "supplier_aliases"}:
            raise ValueError("Relación no permitida")
        with self.connect() as db:
            db.execute(f"DELETE FROM {table} WHERE id=?", (row_id,))

    def community_folder_status(self, community_id: int) -> list[sqlite3.Row]:
        with self.connect() as db:
            return list(db.execute("""SELECT f.*,m.descriptive_name,m.email FROM mailbox_folders f
                JOIN mailboxes m ON m.id=f.mailbox_id WHERE f.community_id=? ORDER BY m.descriptive_name""",
                (community_id,)))

    def audit(self, user_id: int | None, action: str, entity: str, entity_id: Any,
              old: Any = None, new: Any = None, ip: str | None = None) -> None:
        with self.connect() as db:
            db.execute("""INSERT INTO audit_log(user_id,action,entity_type,entity_id,old_values_json,new_values_json,ip_address)
                VALUES (?,?,?,?,?,?,?)""", (user_id, action, entity, str(entity_id),
                json.dumps(old, ensure_ascii=False, default=str) if old is not None else None,
                json.dumps(new, ensure_ascii=False, default=str) if new is not None else None, ip))

    def dashboard(self) -> dict[str, Any]:
        today = datetime.now(timezone.utc).date().isoformat()
        with self.connect() as db:
            scalar = lambda sql, args=(): db.execute(sql, args).fetchone()[0]
            last = db.execute("SELECT * FROM processing_runs ORDER BY id DESC LIMIT 1").fetchone()
            return {
                "last_run": last,
                "mailboxes": scalar("SELECT COUNT(*) FROM mailboxes WHERE active=1"),
                "communities": scalar("SELECT COUNT(*) FROM communities WHERE active=1"),
                "suppliers": scalar("SELECT COUNT(*) FROM suppliers WHERE active=1"),
                "processed_today": scalar("SELECT COUNT(*) FROM processed_messages WHERE processed_at LIKE ?", (today + "%",)),
                "classified_today": scalar("SELECT COUNT(*) FROM processed_attachments WHERE status='classified' AND processed_at LIKE ?", (today + "%",)),
                "reviews": scalar("SELECT COUNT(*) FROM processed_attachments WHERE status IN ('unclassified','needs_review')")
                           + scalar("SELECT COUNT(*) FROM processed_messages WHERE status='needs_review'"),
                "errors": scalar("SELECT COUNT(*) FROM processed_attachments WHERE status='error' AND processed_at>=datetime('now','-7 days')"),
                "mailbox_rows": list(db.execute("SELECT * FROM mailboxes ORDER BY descriptive_name")),
            }

    def attention_count(self) -> int:
        """Return only finished items that require a human decision."""
        with self.connect() as db:
            attachment_count = db.execute(
                "SELECT COUNT(*) FROM processed_attachments "
                "WHERE status IN ('unclassified','needs_review','error')"
            ).fetchone()[0]
            message_count = db.execute(
                """SELECT COUNT(*) FROM processed_messages pm WHERE pm.status='needs_review'
                   AND NOT EXISTS (SELECT 1 FROM processed_attachments pa
                       WHERE pa.mailbox=pm.mailbox AND pa.uidvalidity=pm.uidvalidity
                       AND pa.message_uid=pm.message_uid)"""
            ).fetchone()[0]
        return int(attachment_count) + int(message_count)

    def history(self, filters: dict[str, str]) -> list[sqlite3.Row]:
        allowed = {"mailbox", "community", "provider", "service_type", "status", "original_filename", "sender", "subject", "attachment_sha256", "message_uid"}
        clauses, params = [], []
        for field in allowed:
            value = filters.get(field, "").strip()
            if value:
                clauses.append(f"{field} LIKE ?")
                params.append(f"%{value}%")
        date = filters.get("date", "").strip()
        if date:
            clauses.append("processed_at LIKE ?")
            params.append(date + "%")
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self.connect() as db:
            return list(db.execute(f"SELECT * FROM processed_attachments{where} ORDER BY processed_at DESC LIMIT 500", params))

    def acquire_lock(self, name: str, owner: str, seconds: int = 600) -> bool:
        now = datetime.now(timezone.utc)
        expires = (now + timedelta(seconds=seconds)).isoformat()
        with self.connect() as db:
            db.execute("DELETE FROM worker_locks WHERE expires_at<=?", (now.isoformat(),))
            current = db.execute("SELECT owner FROM worker_locks WHERE name=?", (name,)).fetchone()
            if current and current["owner"] == owner:
                db.execute("UPDATE worker_locks SET expires_at=? WHERE name=? AND owner=?",
                           (expires, name, owner))
                return True
            try:
                db.execute("INSERT INTO worker_locks(name,owner,acquired_at,expires_at) VALUES (?,?,?,?)",
                           (name, owner, now.isoformat(), expires))
                return True
            except sqlite3.IntegrityError:
                return False

    def release_lock(self, name: str, owner: str) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM worker_locks WHERE name=? AND owner=?", (name, owner))

    def start_run(self, trigger: str, mailboxes_count: int = 0) -> tuple[int, str]:
        run_uuid = str(uuid.uuid4())
        with self.connect() as db:
            cursor = db.execute("""INSERT INTO processing_runs(run_uuid,trigger_type,started_at,status,mailboxes_count)
                VALUES (?,?,?,'running',?)""", (run_uuid, trigger, utc_now(), mailboxes_count))
            return int(cursor.lastrowid), run_uuid

    def request_processing(self, user_id: int) -> bool:
        with self.connect() as db:
            try:
                db.execute("INSERT INTO processing_requests(requested_by) VALUES (?)", (user_id,))
                return True
            except sqlite3.IntegrityError:
                return False

    def has_processing_request(self) -> bool:
        with self.connect() as db:
            return bool(db.execute("SELECT 1 FROM processing_requests WHERE status='pending' LIMIT 1").fetchone())

    def claim_processing_request(self) -> int | None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT id FROM processing_requests WHERE status='pending' ORDER BY id LIMIT 1").fetchone()
            if not row:
                return None
            db.execute("UPDATE processing_requests SET status='claimed',claimed_at=CURRENT_TIMESTAMP WHERE id=?",
                       (row["id"],))
            return int(row["id"])

    def finish_processing_request(self, request_id: int, status: str, run_id: int | None,
                                  error: str | None = None) -> None:
        with self.connect() as db:
            db.execute("""UPDATE processing_requests SET status=?,finished_at=CURRENT_TIMESTAMP,
                run_id=?,error_message=? WHERE id=?""", (status, run_id, error, request_id))

    def finish_run(self, run_id: int, status: str, error: str | None = None,
                   extra_errors: int = 0, input_tokens: int = 0,
                   output_tokens: int = 0) -> None:
        with self.connect() as db:
            run = db.execute("SELECT started_at FROM processing_runs WHERE id=?", (run_id,)).fetchone()
            since = run["started_at"] if run else utc_now()
            counts = {row["status"]: row["total"] for row in db.execute(
                "SELECT status,COUNT(*) total FROM processed_attachments WHERE processed_at>=? GROUP BY status", (since,))}
            messages = db.execute("SELECT COUNT(*) FROM processed_messages WHERE processed_at>=?", (since,)).fetchone()[0]
            db.execute("""UPDATE processing_runs SET finished_at=?,status=?,error_message=?,messages_reviewed=?,
                documents_detected=?,classified_count=?,unclassified_count=?,not_invoice_count=?,review_count=?,
                duplicate_count=?,error_count=?,openai_input_tokens=?,openai_output_tokens=? WHERE id=?""",
                (utc_now(), status, error, messages, sum(counts.values()), counts.get("classified", 0),
                 counts.get("unclassified", 0), counts.get("not_invoice", 0), counts.get("needs_review", 0),
                 counts.get("duplicate", 0), counts.get("error", 0) + extra_errors,
                 input_tokens, output_tokens, run_id))
