from __future__ import annotations

import tempfile
import shutil
import json
import hashlib
import hmac
from datetime import datetime
from functools import wraps
from pathlib import Path
from typing import Any, Callable, TypeVar

from flask import Flask, abort, flash, g, redirect, render_template, request, send_file, url_for

from .admin_repository import AdminRepository
from .app_config import AppConfig
from .imap_client import ImapClient
from .config import MailboxConfig
from .security import SecretBox, constant_time_equal, password_matches, random_token, validate_storage_path
from .classifier import normalize, slugify
from .processor import InvoiceProcessor


F = TypeVar("F", bound=Callable[..., Any])
SESSION_COOKIE = "invoice_admin_session"


def create_app(config: AppConfig | None = None) -> Flask:
    settings = config or AppConfig.from_env()
    repository = AdminRepository(settings.database_path)
    secrets = SecretBox(settings.master_key)
    with repository.connect() as db:
        stored_root = db.execute("SELECT value FROM application_settings WHERE key='storage.root'").fetchone()
        try:
            validate_storage_path(stored_root[0] if stored_root else settings.data_dir,
                                  settings.allowed_storage_roots)
        except ValueError:
            db.execute("UPDATE application_settings SET value=?,updated_at=CURRENT_TIMESTAMP WHERE key='storage.root'",
                       (str(settings.data_dir),))
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.update(
        SECRET_KEY=settings.secret_key,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=settings.secure_cookies,
        MAX_CONTENT_LENGTH=2 * 1024 * 1024,
    )
    app.extensions["admin_repository"] = repository
    app.extensions["app_settings"] = settings
    app.extensions["secret_box"] = secrets

    if settings.admin_username and settings.admin_password and not repository.user_by_username(settings.admin_username):
        repository.create_admin(settings.admin_username, settings.admin_password)

    @app.before_request
    def load_identity() -> None:
        g.user = None
        g.auth_session = None
        token = request.cookies.get(SESSION_COOKIE)
        if token:
            row = repository.get_session(token)
            if row:
                g.user, g.auth_session = row, row
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.endpoint == "login":
            if not constant_time_equal(request.form.get("csrf_token", ""), login_csrf(settings)):
                abort(400, "Token CSRF no válido")
        elif request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            if not g.auth_session:
                abort(401)
            supplied = request.form.get("csrf_token", "") or request.headers.get("X-CSRF-Token", "")
            if not constant_time_equal(supplied, g.auth_session["csrf_token"]):
                abort(400, "Token CSRF no válido")

    @app.context_processor
    def template_globals() -> dict[str, Any]:
        return {
            "csrf_token": g.auth_session["csrf_token"] if g.auth_session else login_csrf(settings),
            "attention_count": repository.attention_count() if g.user else 0,
        }

    @app.after_request
    def security_headers(response: Any) -> Any:
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("Content-Security-Policy", "default-src 'self'; style-src 'self'; img-src 'self' data:; frame-src 'self'; form-action 'self'; base-uri 'self'")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        return response

    def login_required(function: F) -> F:
        @wraps(function)
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            if not g.user:
                return redirect(url_for("login", next=request.path))
            return function(*args, **kwargs)
        return wrapped  # type: ignore[return-value]

    @app.get("/health")
    def health() -> tuple[dict[str, str], int]:
        try:
            with repository.connect() as db:
                db.execute("SELECT 1")
            return {"status": "ok"}, 200
        except Exception:
            return {"status": "error"}, 503

    @app.route("/login", methods=["GET", "POST"])
    def login() -> Any:
        if g.user:
            return redirect(url_for("dashboard"))
        if request.method == "POST":
            ip = request.remote_addr or "unknown"
            username = request.form.get("username", "").strip().casefold()
            if repository.login_is_limited(ip):
                flash("Demasiados intentos. Espera 15 minutos.", "error")
                return render_template("login.html"), 429
            user = repository.user_by_username(username)
            success = bool(user and password_matches(user["password_hash"], request.form.get("password", "")))
            repository.record_login(username, ip, success)
            if success and user:
                token, csrf = random_token(), random_token()
                repository.create_session(token, user["id"], csrf, settings.session_hours, ip,
                                          request.user_agent.string)
                target = request.args.get("next", "")
                if not target.startswith("/") or target.startswith("//"):
                    target = url_for("dashboard")
                response = redirect(target)
                response.set_cookie(SESSION_COOKIE, token, max_age=settings.session_hours * 3600,
                                    httponly=True, samesite="Lax", secure=settings.secure_cookies)
                return response
            flash("Usuario o contraseña incorrectos.", "error")
        return render_template("login.html")

    @app.post("/logout")
    @login_required
    def logout() -> Any:
        token = request.cookies.get(SESSION_COOKIE)
        if token:
            repository.delete_session(token)
        response = redirect(url_for("login"))
        response.delete_cookie(SESSION_COOKIE)
        return response

    @app.get("/")
    @login_required
    def dashboard() -> Any:
        return render_template("dashboard.html", metrics=repository.dashboard())

    @app.get("/runs")
    @login_required
    def runs() -> Any:
        with repository.connect() as db:
            rows = list(db.execute("SELECT * FROM processing_runs ORDER BY id DESC LIMIT 200"))
        return render_template("runs.html", rows=rows)

    @app.post("/run")
    @login_required
    def run_worker() -> Any:
        if not repository.request_processing(g.user["user_id"]):
            flash("Ya hay una ejecución manual solicitada.", "error")
            return redirect(url_for("dashboard"))
        repository.audit(g.user["user_id"], "manual_run", "worker", "invoice-worker", ip=request.remote_addr)
        flash("Ciclo solicitado. El worker lo iniciará en unos segundos.", "success")
        return redirect(url_for("dashboard"))

    @app.get("/communities")
    @login_required
    def communities() -> Any:
        return render_template("list.html", title="Comunidades", entity="community",
                               rows=repository.list_rows("communities", search=request.args.get("q", "")))

    @app.route("/communities/new", methods=["GET", "POST"])
    @app.route("/communities/<int:row_id>/edit", methods=["GET", "POST"])
    @login_required
    def community_form(row_id: int | None = None) -> Any:
        row = repository.row("communities", row_id) if row_id else None
        if request.method == "POST":
            try:
                result = repository.save_community(request.form.to_dict(), row_id)
                repository.audit(g.user["user_id"], "update" if row_id else "create", "community", result,
                                 new={k: v for k, v in request.form.items() if k != "csrf_token"}, ip=request.remote_addr)
                flash("Comunidad guardada.", "success")
                return redirect(url_for("communities"))
            except (ValueError, Exception) as error:
                flash(str(error), "error")
        return render_template("community_form.html", row=row,
            aliases=repository.related_values("community_aliases", "community_id", row_id) if row_id else [],
            identifiers=repository.related_values("community_identifiers", "community_id", row_id) if row_id else [],
            folder_status=repository.community_folder_status(row_id) if row_id else [])

    @app.get("/suppliers")
    @login_required
    def suppliers() -> Any:
        return render_template("list.html", title="Proveedores", entity="supplier",
                               rows=repository.list_rows("suppliers", search=request.args.get("q", "")))

    @app.route("/service-types", methods=["GET", "POST"])
    @login_required
    def service_types() -> Any:
        if request.method == "POST":
            try:
                result = repository.save_service_type(request.form.get("name", ""))
                repository.audit(g.user["user_id"], "create", "service_type", result,
                                 new={"name": request.form.get("name")}, ip=request.remote_addr)
                flash("Tipo de servicio añadido.", "success")
            except Exception as error:
                flash(str(error), "error")
            return redirect(url_for("service_types"))
        return render_template("service_types.html", rows=repository.list_rows("service_types"))

    @app.route("/suppliers/new", methods=["GET", "POST"])
    @app.route("/suppliers/<int:row_id>/edit", methods=["GET", "POST"])
    @login_required
    def supplier_form(row_id: int | None = None) -> Any:
        row = repository.row("suppliers", row_id) if row_id else None
        if request.method == "POST":
            try:
                values = request.form.to_dict()
                values["service_type_ids"] = request.form.getlist("service_type_ids")
                result = repository.save_supplier(values, row_id)
                repository.audit(g.user["user_id"], "update" if row_id else "create", "supplier", result,
                                 new={k: v for k, v in request.form.items() if k != "csrf_token"}, ip=request.remote_addr)
                flash("Proveedor guardado.", "success")
                return redirect(url_for("suppliers"))
            except Exception as error:
                flash(str(error), "error")
        return render_template("supplier_form.html", row=row,
                               service_types=repository.list_rows("service_types", active_only=True),
                               aliases=repository.related_values("supplier_aliases", "supplier_id", row_id) if row_id else [],
                               selected_service_ids=repository.supplier_service_ids(row_id) if row_id else set())

    @app.post("/<entity>/<int:row_id>/related")
    @login_required
    def add_related(entity: str, row_id: int) -> Any:
        mapping = {
            "community-alias": ("community_aliases", "community_id", "community_form"),
            "community-identifier": ("community_identifiers", "community_id", "community_form"),
            "supplier-alias": ("supplier_aliases", "supplier_id", "supplier_form"),
        }
        if entity not in mapping:
            abort(404)
        table, owner, endpoint = mapping[entity]
        try:
            related_id = repository.add_related_value(table, owner, row_id,
                request.form.get("value_type", "otro"), request.form.get("value", ""))
            repository.audit(g.user["user_id"], "create", entity, related_id, new={"value": request.form.get("value")}, ip=request.remote_addr)
            flash("Dato alternativo añadido.", "success")
        except Exception as error:
            flash(str(error), "error")
        return redirect(url_for(endpoint, row_id=row_id))

    @app.post("/<entity>/<int:owner_id>/related/<int:related_id>/delete")
    @login_required
    def delete_related(entity: str, owner_id: int, related_id: int) -> Any:
        mapping = {"community-alias": ("community_aliases", "community_form"),
                   "community-identifier": ("community_identifiers", "community_form"),
                   "supplier-alias": ("supplier_aliases", "supplier_form")}
        if entity not in mapping:
            abort(404)
        repository.delete_related_value(mapping[entity][0], related_id)
        repository.audit(g.user["user_id"], "delete", entity, related_id, ip=request.remote_addr)
        flash("Dato alternativo eliminado.", "success")
        return redirect(url_for(mapping[entity][1], row_id=owner_id))

    @app.get("/mailboxes")
    @login_required
    def mailboxes() -> Any:
        return render_template("mailboxes.html",
                               rows=repository.list_rows("mailboxes", search=request.args.get("q", "")))

    @app.route("/mailboxes/new", methods=["GET", "POST"])
    @app.route("/mailboxes/<int:row_id>/edit", methods=["GET", "POST"])
    @login_required
    def mailbox_form(row_id: int | None = None) -> Any:
        row = repository.row("mailboxes", row_id) if row_id else None
        if request.method == "POST":
            try:
                encrypted = secrets.encrypt(request.form["password"]) if request.form.get("password") else None
                values = request.form.to_dict()
                values.setdefault("imap_host", row["imap_host"] if row else "imap.ionos.es")
                values.setdefault("imap_port", str(row["imap_port"] if row else 993))
                values.setdefault("input_folder", row["input_folder"] if row else "INBOX")
                values.setdefault("username", values.get("email", ""))
                values["use_ssl"] = "1"
                result = repository.save_mailbox(values, encrypted, row_id)
                safe_values = {k: v for k, v in request.form.items() if k not in {"password", "csrf_token"}}
                repository.audit(g.user["user_id"], "update" if row_id else "create", "mailbox", result,
                                 new=safe_values, ip=request.remote_addr)
                flash("Buzón guardado.", "success")
                return redirect(url_for("mailboxes"))
            except Exception as error:
                flash(str(error), "error")
        return render_template("mailbox_form.html", row=row)

    @app.post("/mailboxes/<int:row_id>/test")
    @login_required
    def test_mailbox(row_id: int) -> Any:
        row = repository.row("mailboxes", row_id)
        if not row:
            abort(404)
        try:
            mailbox = MailboxConfig(row["email"], secrets.decrypt(row["encrypted_password"]))
            with ImapClient(row["imap_host"], row["imap_port"], bool(row["use_ssl"]), mailbox,
                            row["input_folder"], 1, 0):
                pass
            with repository.connect() as db:
                db.execute("UPDATE mailboxes SET last_connection_at=CURRENT_TIMESTAMP,last_connection_ok=1,last_error=NULL WHERE id=?", (row_id,))
            flash("Conexión correcta.", "success")
        except Exception as error:
            with repository.connect() as db:
                db.execute("UPDATE mailboxes SET last_connection_at=CURRENT_TIMESTAMP,last_connection_ok=0,last_error=? WHERE id=?",
                           (str(error)[:1000], row_id))
            flash(f"No se pudo conectar: {error}", "error")
        return redirect(url_for("mailboxes"))

    @app.post("/<entity>/<int:row_id>/archive")
    @login_required
    def archive(entity: str, row_id: int) -> Any:
        mapping = {"community": ("communities", "communities"), "supplier": ("suppliers", "suppliers"), "mailbox": ("mailboxes", "mailboxes")}
        if entity not in mapping:
            abort(404)
        table, endpoint = mapping[entity]
        repository.archive(table, row_id)
        repository.audit(g.user["user_id"], "archive", entity, row_id, ip=request.remote_addr)
        flash("Elemento archivado; se conserva el histórico.", "success")
        return redirect(url_for(endpoint))

    @app.route("/storage", methods=["GET", "POST"])
    @login_required
    def storage() -> Any:
        keys = ("storage.root", "storage.classified_dir", "storage.unclassified_dir", "storage.temp_dir",
                "storage.layout", "storage.filename_pattern", "storage.enabled")
        if request.method == "POST":
            try:
                root = validate_storage_path(request.form.get("storage.root", ""), settings.allowed_storage_roots)
                root.mkdir(parents=True, exist_ok=True)
                values = {key: request.form.get(key, "") for key in keys}
                _validate_storage_values(values)
                values["storage.root"] = str(root)
                values["storage.enabled"] = "true" if request.form.get("storage.enabled") else "false"
                with repository.connect() as db:
                    for key, value in values.items():
                        db.execute("""INSERT INTO application_settings(key,value,updated_by) VALUES (?,?,?)
                            ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP""",
                                   (key, value, g.user["user_id"]))
                repository.audit(g.user["user_id"], "update", "storage", "settings", new=values, ip=request.remote_addr)
                flash("Configuración guardada.", "success")
            except Exception as error:
                flash(str(error), "error")
        with repository.connect() as db:
            current = {row["key"]: row["value"] for row in db.execute("SELECT key,value FROM application_settings")}
        return render_template("storage.html", values=current, roots=settings.allowed_storage_roots)

    @app.post("/storage/test")
    @login_required
    def storage_test() -> Any:
        try:
            root = validate_storage_path(request.form.get("storage.root", ""), settings.allowed_storage_roots)
            root.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(prefix="invoice-write-test-", dir=root, delete=True) as handle:
                handle.write(b"ok")
                handle.flush()
            flash("La carpeta existe y permite escritura.", "success")
        except Exception as error:
            flash(f"La carpeta no es válida: {error}", "error")
        return redirect(url_for("storage"))

    @app.get("/history")
    @login_required
    def history() -> Any:
        return render_template("history.html", rows=repository.history(request.args.to_dict()), filters=request.args)

    @app.get("/history/<int:row_id>")
    @login_required
    def history_detail(row_id: int) -> Any:
        row = repository.row("processed_attachments", row_id)
        if not row:
            abort(404)
        with repository.connect() as db:
            extraction = db.execute("""SELECT e.* FROM invoice_extractions e JOIN invoice_documents d ON d.id=e.document_id
                WHERE d.processed_attachment_id=? ORDER BY e.id DESC LIMIT 1""", (row_id,)).fetchone()
            decision = db.execute("""SELECT c.* FROM classification_decisions c JOIN invoice_documents d ON d.id=c.document_id
                WHERE d.processed_attachment_id=? ORDER BY c.id DESC LIMIT 1""", (row_id,)).fetchone()
            message = db.execute("""SELECT * FROM processed_messages WHERE mailbox=? AND uidvalidity=? AND message_uid=?""",
                                 (row["mailbox"], row["uidvalidity"], row["message_uid"])).fetchone()
        return render_template("history_detail.html", row=row, extraction=extraction,
                               decision=decision, message=message)

    @app.get("/documents/<int:row_id>/download")
    @login_required
    def download(row_id: int) -> Any:
        row = repository.row("processed_attachments", row_id)
        if not row or not row["output_path"]:
            abort(404)
        path = validate_storage_path(row["output_path"], settings.allowed_storage_roots)
        if not path.is_file():
            abort(404)
        return send_file(path, as_attachment=True, download_name=row["final_filename"] or path.name)

    @app.get("/documents/<int:row_id>/preview")
    @login_required
    def preview(row_id: int) -> Any:
        row = repository.row("processed_attachments", row_id)
        if not row or not row["output_path"]:
            abort(404)
        path = validate_storage_path(row["output_path"], settings.allowed_storage_roots)
        if not path.is_file():
            abort(404)
        return send_file(path, as_attachment=False, conditional=True)

    @app.get("/reviews")
    @login_required
    def reviews() -> Any:
        with repository.connect() as db:
            rows = list(db.execute("""SELECT pa.*,pm.body_text AS message_body,pm.recipients AS message_recipients,
                pm.reply_to AS message_reply_to FROM processed_attachments pa LEFT JOIN processed_messages pm
                ON pm.mailbox=pa.mailbox AND pm.uidvalidity=pa.uidvalidity AND pm.message_uid=pa.message_uid
                WHERE pa.status IN ('unclassified','error','needs_review') ORDER BY pa.processed_at DESC"""))
            discarded = list(db.execute("""SELECT * FROM processed_messages
                WHERE status='not_invoice' ORDER BY processed_at DESC LIMIT 200"""))
            ambiguous_messages = list(db.execute("""SELECT * FROM processed_messages pm
                WHERE pm.status='needs_review' AND NOT EXISTS (
                    SELECT 1 FROM processed_attachments pa WHERE pa.mailbox=pm.mailbox
                    AND pa.uidvalidity=pm.uidvalidity AND pa.message_uid=pm.message_uid)
                ORDER BY pm.processed_at DESC LIMIT 200"""))
        return render_template("reviews.html", rows=rows,
            communities=repository.list_rows("communities", active_only=True),
            suppliers=repository.list_rows("suppliers", active_only=True),
            service_types=repository.list_rows("service_types", active_only=True), discarded=discarded,
            ambiguous_messages=ambiguous_messages)

    @app.post("/reviews/reprocess-message")
    @login_required
    def reprocess_message() -> Any:
        identity = (request.form.get("mailbox", ""), request.form.get("uidvalidity", ""),
                    request.form.get("message_uid", ""))
        with repository.connect() as db:
            db.execute("""UPDATE processed_messages SET status='reprocess_requested',
                message_status='invoice_candidate',processed_at=CURRENT_TIMESTAMP
                WHERE mailbox=? AND uidvalidity=? AND message_uid=? AND status IN ('not_invoice','needs_review')""", identity)
        repository.audit(g.user["user_id"], "request_reprocess", "message", ":".join(identity), ip=request.remote_addr)
        flash("El correo se revisará de nuevo en el próximo ciclo.", "success")
        return redirect(url_for("reviews"))

    @app.post("/reviews/<int:row_id>/confirm")
    @login_required
    def confirm_review(row_id: int) -> Any:
        row = repository.row("processed_attachments", row_id)
        community = repository.row("communities", int(request.form.get("community_id", 0)))
        supplier = repository.row("suppliers", int(request.form.get("supplier_id", 0))) if request.form.get("supplier_id") else None
        if not row or not community or not supplier or not row["output_path"]:
            abort(404)
        review_owner = f"review:{g.user['user_id']}:{row_id}:{random_token()[:8]}"
        if not repository.acquire_lock("invoice-worker", review_owner, 300):
            flash("El bot está procesando. Espera a que termine antes de confirmar.", "error")
            return redirect(url_for("reviews"))
        target = Path(row["output_path"])
        old_path = target
        database_updated = False
        try:
            old_path = validate_storage_path(row["output_path"], settings.allowed_storage_roots)
            invoice_date = request.form.get("invoice_date", "")
            parsed_date = datetime.strptime(invoice_date, "%Y-%m-%d")
            service = request.form.get("service_type", "otros")
            provider_name = supplier["official_name"]
            with repository.connect() as db:
                service_row = db.execute("SELECT id FROM service_types WHERE normalized_name=? AND active=1",
                    (normalize(service),)).fetchone()
            root = _storage_root(repository, settings)
            if _storage_enabled(repository):
                folder, filename = _review_destination(repository, root, community["official_name"],
                                                       parsed_date, service, provider_name, old_path.suffix)
                folder.mkdir(parents=True, exist_ok=True)
                target = InvoiceProcessor.available_path(folder / filename)
                shutil.move(old_path, target)
            else:
                target = old_path
            automatic = {key: row[key] for key in row.keys()}
            with repository.connect() as db:
                db.execute("""UPDATE processed_attachments SET community=?,community_id=?,provider=?,supplier_id=?,
                    service_type=?,service_type_id=?,amount=?,invoice_date=?,invoice_number=?,final_filename=?,destination_folder=?,
                    output_path=?,status='classified',automatic_result_json=COALESCE(automatic_result_json,?),
                    reviewed_by=?,reviewed_at=CURRENT_TIMESTAMP,processed_at=CURRENT_TIMESTAMP WHERE id=?""",
                    (community["official_name"], community["id"], provider_name,
                     supplier["id"], service, service_row[0] if service_row else None,
                     request.form.get("amount") or None, invoice_date,
                     request.form.get("invoice_number") or None, target.name, str(target.parent),
                     str(target), json.dumps(automatic, ensure_ascii=False, default=str), g.user["user_id"], row_id))
                db.execute("""INSERT INTO invoice_documents(processed_attachment_id,origin_type,original_filename,
                    mime_type,sha256,size_bytes,original_path,status) SELECT id,origin_type,original_filename,
                    COALESCE(mime_type,'application/pdf'),attachment_sha256,COALESCE(size_bytes,0),?,'classified'
                    FROM processed_attachments pa WHERE pa.id=? AND NOT EXISTS(
                        SELECT 1 FROM invoice_documents d WHERE d.processed_attachment_id=pa.id)""",
                    (str(target), row_id))
                document = db.execute("SELECT id FROM invoice_documents WHERE processed_attachment_id=?", (row_id,)).fetchone()
                db.execute("UPDATE invoice_documents SET original_path=?,status='classified',updated_at=CURRENT_TIMESTAMP WHERE id=?",
                           (str(target), document["id"]))
                corrected = {"community_id": community["id"], "supplier_id": supplier["id"],
                    "service_type": service, "invoice_date": invoice_date,
                    "invoice_number": request.form.get("invoice_number") or None,
                    "amount": request.form.get("amount") or None}
                db.execute("""INSERT INTO manual_reviews(document_id,status,reason,original_decision_json,
                    corrected_fields_json,reviewed_by,reviewed_at) VALUES (?,'confirmed','Corrección manual',?,?,?,CURRENT_TIMESTAMP)""",
                    (document["id"], json.dumps(automatic, default=str),
                     json.dumps(corrected, ensure_ascii=False), g.user["user_id"]))
                db.execute("""INSERT INTO invoice_extractions(document_id,provider_text,service_type_text,
                    invoice_number,invoice_date,amount,currency,raw_json) VALUES (?,?,?,?,?,?,?,?)""",
                    (document["id"], provider_name, service, corrected["invoice_number"], invoice_date,
                     corrected["amount"], row["currency"] or "EUR",
                     json.dumps({"manual_correction": corrected}, ensure_ascii=False)))
                db.execute("""INSERT INTO classification_decisions(document_id,community_id,supplier_id,
                    service_type_id,confidence,decision,matched_fields_json,reasons_json,automatic)
                    VALUES (?,?,?,?,1.0,'classified','[]',?,0)""",
                    (document["id"], community["id"], supplier["id"],
                     service_row[0] if service_row else None,
                     json.dumps({"reason": "Corrección manual", "reviewed_by": g.user["user_id"]})))
                extracted = db.execute("""SELECT e.supply_address,e.provider_text FROM invoice_extractions e
                    JOIN invoice_documents d ON d.id=e.document_id WHERE d.processed_attachment_id=?
                    ORDER BY e.id DESC LIMIT 1""", (row_id,)).fetchone()
            database_updated = True
            if extracted and request.form.get("save_address_alias") and extracted["supply_address"]:
                repository.add_related_value("community_aliases", "community_id", community["id"],
                                             "address", extracted["supply_address"])
            if extracted and supplier and request.form.get("save_supplier_alias") and extracted["provider_text"]:
                repository.add_related_value("supplier_aliases", "supplier_id", supplier["id"],
                                             "detected_text", extracted["provider_text"])
            repository.audit(g.user["user_id"], "confirm_classification", "document", row_id,
                             old=automatic, new={"output_path": str(target), "community_id": community["id"]}, ip=request.remote_addr)
            flash("Clasificación confirmada y documento archivado.", "success")
            try:
                _move_reviewed_message(repository, secrets, row, community["official_name"])
            except Exception as imap_error:
                with repository.connect() as db:
                    incident = f"Clasificación manual correcta; movimiento IMAP pendiente: {imap_error}"
                    db.execute("""UPDATE processed_messages SET error_message=CASE WHEN error_message IS NULL
                        THEN ? ELSE error_message || '; ' || ? END WHERE mailbox=? AND uidvalidity=? AND message_uid=?""",
                        (incident, incident, row["mailbox"], row["uidvalidity"], row["message_uid"]))
                    db.execute("""UPDATE processed_messages SET imap_move_status='failed'
                        WHERE mailbox=? AND uidvalidity=? AND message_uid=?""",
                        (row["mailbox"], row["uidvalidity"], row["message_uid"]))
                flash("El archivo está clasificado, pero el correo no pudo moverse; queda registrada la incidencia.", "error")
        except Exception as error:
            if not database_updated and target != old_path and target.exists() and not old_path.exists():
                old_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(target, old_path)
            flash(f"No se pudo confirmar: {error}", "error")
        finally:
            repository.release_lock("invoice-worker", review_owner)
        return redirect(url_for("reviews"))

    @app.post("/reviews/<int:row_id>/reprocess")
    @login_required
    def reprocess_review(row_id: int) -> Any:
        with repository.connect() as db:
            db.execute("""UPDATE processed_attachments SET status='needs_review',reprocess_reason=?,
                extractor_version=NULL,prompt_version=NULL,classifier_version=NULL WHERE id=?""",
                       (request.form.get("reason") or "Solicitado desde la interfaz", row_id))
            db.execute("""INSERT OR IGNORE INTO reprocess_queue(attachment_id,requested_by,reason)
                VALUES (?,?,?)""", (row_id, g.user["user_id"],
                request.form.get("reason") or "Solicitado desde la interfaz"))
        repository.audit(g.user["user_id"], "request_reprocess", "document", row_id, ip=request.remote_addr)
        flash("Documento marcado para reprocesado en un próximo ciclo.", "success")
        return redirect(url_for("reviews"))

    @app.post("/reviews/<int:row_id>/not-invoice")
    @login_required
    def not_invoice(row_id: int) -> Any:
        with repository.connect() as db:
            db.execute("UPDATE processed_attachments SET status='not_invoice',processed_at=CURRENT_TIMESTAMP WHERE id=?", (row_id,))
        repository.audit(g.user["user_id"], "mark_not_invoice", "document", row_id, ip=request.remote_addr)
        flash("Documento marcado como no factura.", "success")
        return redirect(url_for("reviews"))

    return app


def _storage_root(repository: AdminRepository, settings: AppConfig) -> Path:
    with repository.connect() as db:
        row = db.execute("SELECT value FROM application_settings WHERE key='storage.root'").fetchone()
    return validate_storage_path(row[0] if row else settings.data_dir, settings.allowed_storage_roots)


def _storage_enabled(repository: AdminRepository) -> bool:
    with repository.connect() as db:
        row = db.execute("SELECT value FROM application_settings WHERE key='storage.enabled'").fetchone()
    return not row or row[0].casefold() == "true"


def _review_destination(repository: AdminRepository, root: Path, community: str,
                        invoice_date: datetime, service: str, provider: str,
                        suffix: str) -> tuple[Path, str]:
    with repository.connect() as db:
        values = {row["key"]: row["value"] for row in db.execute(
            "SELECT key,value FROM application_settings WHERE key LIKE 'storage.%'")}
    slug = slugify(community)
    year, month, year_month = f"{invoice_date.year:04d}", f"{invoice_date.month:02d}", f"{invoice_date:%Y-%m}"
    layout = values.get("storage.layout", "community_year_month")
    parts = {"community_year_month": (slug, year, month), "community_year": (slug, year),
             "year_month_community": (year, month, slug), "flat": (slug,)}[layout]
    folder = root / Path(values.get("storage.classified_dir", "comunidades")).name / Path(*parts)
    pattern = values.get("storage.filename_pattern", "{year_month}_{service}_{provider}.pdf")
    filename = Path(pattern.format(year_month=year_month, year=year, month=month,
                                   service=slugify(service), provider=slugify(provider))).name
    if suffix.casefold() != ".pdf" and Path(filename).suffix.casefold() == ".pdf":
        filename = str(Path(filename).with_suffix(suffix.casefold()))
    return folder, filename


def login_csrf(settings: AppConfig) -> str:
    material = f"{request.remote_addr or ''}|{request.user_agent.string}".encode()
    return hmac.new(settings.secret_key.encode(), material, hashlib.sha256).hexdigest()


def _validate_storage_values(values: dict[str, str]) -> None:
    for key in ("storage.classified_dir", "storage.unclassified_dir", "storage.temp_dir"):
        value = values.get(key, "").strip()
        if not value or value in {".", ".."} or Path(value).name != value or "/" in value or "\\" in value:
            raise ValueError("Los subdirectorios deben ser nombres simples, sin ../ ni separadores")
    if values.get("storage.layout") not in {"community_year_month", "community_year", "year_month_community", "flat"}:
        raise ValueError("Estructura temporal no válida")
    pattern = values.get("storage.filename_pattern", "")
    if not pattern or Path(pattern).name != pattern or "/" in pattern or "\\" in pattern:
        raise ValueError("La convención de nombres no puede contener rutas")
    try:
        pattern.format(year_month="2026-08", year="2026", month="08", service="agua", provider="proveedor")
    except (KeyError, ValueError) as error:
        raise ValueError("La convención contiene un campo no permitido") from error


def _move_reviewed_message(repository: AdminRepository, secrets: SecretBox, attachment: Any,
                           community_name: str) -> None:
    with repository.connect() as db:
        mailbox = db.execute("SELECT * FROM mailboxes WHERE email=? AND active=1", (attachment["mailbox"],)).fetchone()
        message = db.execute("SELECT * FROM processed_messages WHERE mailbox=? AND uidvalidity=? AND message_uid=?",
                             (attachment["mailbox"], attachment["uidvalidity"], attachment["message_uid"])).fetchone()
        community = db.execute("SELECT imap_folder_name FROM communities WHERE official_name=?", (community_name,)).fetchone()
    if not mailbox or not message or not attachment["message_id"]:
        return
    source = message["imap_destination"] or mailbox["input_folder"]
    config = MailboxConfig(mailbox["email"], secrets.decrypt(mailbox["encrypted_password"]),
                           mailbox["imap_host"], mailbox["imap_port"], bool(mailbox["use_ssl"]),
                           source, mailbox["id"])
    with ImapClient(mailbox["imap_host"], mailbox["imap_port"], bool(mailbox["use_ssl"]), config,
                    source, 2, 1) as client:
        uid = client.find_uid_by_message_id(attachment["message_id"])
        if not uid:
            raise RuntimeError("No se encontró el Message-ID en la carpeta de revisión")
        destination = f"Facturas/{community['imap_folder_name'] if community and community['imap_folder_name'] else slugify(community_name)}"
        client.mark_seen(uid)
        client.move(uid, destination)
    with repository.connect() as db:
        db.execute("""UPDATE processed_messages SET imap_move_status='moved',imap_destination=?,error_message=NULL
            WHERE mailbox=? AND uidvalidity=? AND message_uid=?""",
            (destination, attachment["mailbox"], attachment["uidvalidity"], attachment["message_uid"]))


def run_web() -> None:
    config = AppConfig.from_env()
    create_app(config).run(host=config.web_host, port=config.web_port)


if __name__ == "__main__":
    run_web()
