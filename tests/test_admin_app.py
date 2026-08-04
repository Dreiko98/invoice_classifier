import re
import sqlite3
from pathlib import Path

from cryptography.fernet import Fernet

from invoice_classifier.app_config import AppConfig
from invoice_classifier.security import SecretBox, password_hash, password_matches, validate_storage_path
from invoice_classifier.webapp import create_app
from invoice_classifier.webapp import _validate_storage_values


def config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        database_path=tmp_path / "state.sqlite3", data_dir=tmp_path,
        allowed_storage_roots=(tmp_path.resolve(),), master_key=Fernet.generate_key().decode(),
        secret_key="x" * 40, session_hours=12, secure_cookies=False,
        web_host="127.0.0.1", web_port=8080,
        admin_username="admin", admin_password="very-secure-password",
    )


def login(client):
    page = client.get("/login")
    token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    response = client.post("/login", data={"csrf_token": token, "username": "admin", "password": "very-secure-password"})
    assert response.status_code == 302
    page = client.get("/")
    token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data)
    assert token
    return token.group(1).decode(), response


def test_password_hash_and_encrypted_secret_are_not_plaintext():
    hashed = password_hash("a-long-admin-password")
    assert "a-long-admin-password" not in hashed
    assert password_matches(hashed, "a-long-admin-password")
    key = Fernet.generate_key().decode()
    encrypted = SecretBox(key).encrypt("imap-password")
    assert "imap-password" not in encrypted
    assert SecretBox(key).decrypt(encrypted) == "imap-password"


def test_storage_path_rejects_escape(tmp_path):
    assert validate_storage_path(tmp_path / "invoices", (tmp_path,)).parent == tmp_path.resolve()
    try:
        validate_storage_path(tmp_path / ".." / "outside", (tmp_path,))
    except ValueError:
        pass
    else:
        raise AssertionError("Una ruta externa no debe aceptarse")
    try:
        _validate_storage_values({"storage.classified_dir": "../etc", "storage.unclassified_dir": "u",
            "storage.temp_dir": "t", "storage.layout": "flat",
            "storage.filename_pattern": "{year_month}_{service}_{provider}.pdf"})
    except ValueError:
        pass
    else:
        raise AssertionError("Los subdirectorios no pueden escapar de la raíz")


def test_login_cookie_csrf_and_community_crud(tmp_path):
    app = create_app(config(tmp_path))
    app.config["TESTING"] = True
    client = app.test_client()
    assert client.get("/").status_code == 302
    csrf, response = login(client)
    cookie = response.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie
    assert client.post("/communities/new", data={}).status_code == 400
    response = client.post("/communities/new", data={
        "csrf_token": csrf, "official_name": "CP Test", "main_address": "Calle Uno 1",
        "country": "España", "active": "1",
    })
    assert response.status_code == 302
    page = client.get("/communities")
    assert b"CP Test" in page.data
    with sqlite3.connect(tmp_path / "state.sqlite3") as db:
        assert db.execute("SELECT COUNT(*) FROM audit_log WHERE entity_type='community'").fetchone()[0] == 1


def test_secretary_navigation_hides_technical_sections(tmp_path):
    app = create_app(config(tmp_path))
    app.config["TESTING"] = True
    client = app.test_client()
    login(client)
    page = client.get("/")
    assert page.status_code == 200
    assert b"Todo est\xc3\xa1 al d\xc3\xada" in page.data
    assert b"Carpeta de destino" in page.data
    assert b"Correos" in page.data
    for technical_label in (b"Buzones", b"Servicios", b"Historial", b"Ejecuciones"):
        assert technical_label not in page.data


def test_review_link_only_appears_when_human_attention_is_required(tmp_path):
    app = create_app(config(tmp_path))
    app.config["TESTING"] = True
    client = app.test_client()
    login(client)
    assert b"Revisar (" not in client.get("/").data
    repository = app.extensions["admin_repository"]
    with repository.connect() as db:
        db.execute("""INSERT INTO processed_messages(mailbox,uidvalidity,message_uid,status,pdf_count,processed_at)
            VALUES ('box@example.com','1','7','needs_review',1,CURRENT_TIMESTAMP)""")
    page = client.get("/")
    assert b"Revisar (1)" in page.data
    assert b"factura que necesita" in page.data


def test_mailbox_password_is_encrypted_by_web(tmp_path):
    cfg = config(tmp_path)
    app = create_app(cfg)
    app.config["TESTING"] = True
    client = app.test_client()
    csrf, _ = login(client)
    response = client.post("/mailboxes/new", data={
        "csrf_token": csrf, "descriptive_name": "Facturas", "email": "box@example.com",
        "imap_host": "imap.example.com", "imap_port": "993", "use_ssl": "1",
        "username": "box@example.com", "password": "plain-secret", "input_folder": "INBOX",
        "active": "1",
    })
    assert response.status_code == 302
    with sqlite3.connect(cfg.database_path) as db:
        encrypted = db.execute("SELECT encrypted_password FROM mailboxes").fetchone()[0]
    assert "plain-secret" not in encrypted
    assert SecretBox(cfg.master_key).decrypt(encrypted) == "plain-secret"


def test_simple_ionos_mailbox_form_supplies_technical_defaults(tmp_path):
    cfg = config(tmp_path)
    app = create_app(cfg)
    app.config["TESTING"] = True
    client = app.test_client()
    csrf, _ = login(client)
    response = client.post("/mailboxes/new", data={
        "csrf_token": csrf, "descriptive_name": "Facturas 1",
        "email": "facturas@example.com", "password": "plain-secret", "active": "1",
    })
    assert response.status_code == 302
    with sqlite3.connect(cfg.database_path) as db:
        row = db.execute("SELECT imap_host,imap_port,use_ssl,username,input_folder FROM mailboxes").fetchone()
    assert row == ("imap.ionos.es", 993, 1, "facturas@example.com", "INBOX")


def test_mailbox_connection_test_is_simulated(monkeypatch, tmp_path):
    cfg = config(tmp_path)
    app = create_app(cfg)
    app.config["TESTING"] = True
    client = app.test_client()
    csrf, _ = login(client)
    client.post("/mailboxes/new", data={"csrf_token": csrf, "descriptive_name": "Box",
        "email": "box@example.com", "imap_host": "imap.example.com", "imap_port": "993",
        "use_ssl": "1", "username": "box@example.com", "password": "plain-secret",
        "input_folder": "INBOX", "active": "1"})
    with sqlite3.connect(cfg.database_path) as db:
        mailbox_id = db.execute("SELECT id FROM mailboxes").fetchone()[0]

    class FakeImap:
        def __init__(self, *_args): pass
        def __enter__(self): return self
        def __exit__(self, *_args): return None

    monkeypatch.setattr("invoice_classifier.webapp.ImapClient", FakeImap)
    assert client.post(f"/mailboxes/{mailbox_id}/test", data={"csrf_token": csrf}).status_code == 302
    with sqlite3.connect(cfg.database_path) as db:
        assert db.execute("SELECT last_connection_ok FROM mailboxes WHERE id=?", (mailbox_id,)).fetchone()[0] == 1


def test_bad_login_logout_and_security_headers(tmp_path):
    app = create_app(config(tmp_path))
    app.config["TESTING"] = True
    client = app.test_client()
    page = client.get("/login")
    csrf = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    bad = client.post("/login", data={"csrf_token": csrf, "username": "admin", "password": "wrong"})
    assert bad.status_code == 200 and b"incorrectos" in bad.data
    csrf, _ = login(client)
    response = client.post("/logout", data={"csrf_token": csrf})
    assert response.status_code == 302
    assert client.get("/").status_code == 302
    assert page.headers["X-Content-Type-Options"] == "nosniff"


def test_login_next_does_not_allow_external_redirect(tmp_path):
    app = create_app(config(tmp_path))
    app.config["TESTING"] = True
    client = app.test_client()
    page = client.get("/login?next=//evil.example")
    csrf = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    response = client.post("/login?next=//evil.example", data={"csrf_token": csrf,
        "username": "admin", "password": "very-secure-password"})
    assert response.headers["Location"] == "/"


def test_manual_run_creates_request_for_separate_worker(tmp_path):
    cfg = config(tmp_path)
    app = create_app(cfg)
    app.config["TESTING"] = True
    client = app.test_client()
    csrf, _ = login(client)
    assert client.post("/run", data={"csrf_token": csrf}).status_code == 302
    with sqlite3.connect(cfg.database_path) as db:
        assert db.execute("SELECT status FROM processing_requests").fetchone()[0] == "pending"


def test_edit_archive_alias_and_identifier(tmp_path):
    cfg = config(tmp_path)
    app = create_app(cfg)
    app.config["TESTING"] = True
    client = app.test_client()
    csrf, _ = login(client)
    client.post("/communities/new", data={"csrf_token": csrf, "official_name": "Original",
        "main_address": "Calle 1", "active": "1"})
    with sqlite3.connect(cfg.database_path) as db:
        row_id = db.execute("SELECT id FROM communities WHERE official_name='Original'").fetchone()[0]
    assert client.post(f"/community-alias/{row_id}/related", data={"csrf_token": csrf,
        "value_type": "address", "value": "Alias 2"}).status_code == 302
    assert client.post(f"/community-identifier/{row_id}/related", data={"csrf_token": csrf,
        "value_type": "cups", "value": "ES123"}).status_code == 302
    client.post(f"/communities/{row_id}/edit", data={"csrf_token": csrf, "official_name": "Editada",
        "main_address": "Calle 1", "active": "1"})
    client.post(f"/community/{row_id}/archive", data={"csrf_token": csrf})
    with sqlite3.connect(cfg.database_path) as db:
        assert db.execute("SELECT official_name,active FROM communities WHERE id=?", (row_id,)).fetchone() == ("Editada", 0)
        assert db.execute("SELECT COUNT(*) FROM community_aliases WHERE community_id=?", (row_id,)).fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM community_identifiers WHERE community_id=?", (row_id,)).fetchone()[0] == 1


def test_manual_review_moves_file_and_audits_without_openai(tmp_path):
    cfg = config(tmp_path)
    app = create_app(cfg)
    app.config["TESTING"] = True
    repo = app.extensions["admin_repository"]
    community_id = repo.save_community({"official_name": "CP Manual", "main_address": "Calle 1", "active": True})
    service = next(row for row in repo.list_rows("service_types") if row["normalized_name"] == "agua")
    supplier_id = repo.save_supplier({"official_name": "Proveedor", "main_service_type_id": service["id"],
                                      "service_type_ids": [service["id"]], "active": True})
    original = tmp_path / "unclassified" / "invoice.pdf"
    original.parent.mkdir()
    original.write_bytes(b"%PDF-manual")
    with repo.connect() as db:
        cursor = db.execute("""INSERT INTO processed_attachments(mailbox,uidvalidity,message_uid,
            original_filename,attachment_sha256,output_path,status,processed_at)
            VALUES ('box@example.com','1','2','invoice.pdf','manual-hash',?,'unclassified','2026-08-03')""",
            (str(original),))
        attachment_id = cursor.lastrowid
    client = app.test_client()
    csrf, _ = login(client)
    response = client.post(f"/reviews/{attachment_id}/confirm", data={"csrf_token": csrf,
        "community_id": str(community_id), "supplier_id": str(supplier_id), "service_type": "agua",
        "invoice_date": "2026-08-01", "invoice_number": "F-1", "amount": "12.34"})
    assert response.status_code == 302
    with repo.connect() as db:
        row = db.execute("SELECT * FROM processed_attachments WHERE id=?", (attachment_id,)).fetchone()
        assert row["status"] == "classified" and row["reviewed_by"] is not None
        assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action='confirm_classification'").fetchone()[0] == 1
    assert Path(row["output_path"]).is_file()
    assert not original.exists()
