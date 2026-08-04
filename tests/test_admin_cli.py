from cryptography.fernet import Fernet

from invoice_classifier.admin_cli import run
from invoice_classifier.admin_repository import AdminRepository


def test_historical_file_migration_defaults_to_dry_run(monkeypatch, tmp_path, capsys):
    output = tmp_path / "output"
    output.mkdir()
    source = output / "invoice.pdf"
    source.write_bytes(b"%PDF-test")
    database = tmp_path / "state.sqlite3"
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SQLITE_PATH", str(database))
    monkeypatch.setenv("ALLOWED_STORAGE_ROOTS", str(tmp_path))
    monkeypatch.setenv("APP_MASTER_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("APP_SECRET_KEY", "x" * 40)
    repo = AdminRepository(database)
    with repo.connect() as db:
        db.execute("""INSERT INTO processed_attachments(mailbox,uidvalidity,message_uid,
            original_filename,attachment_sha256,community,output_path,status,processed_at)
            VALUES ('box','1','2','invoice.pdf','hash','CP',?,'classified','2026-08-03')""",
            (str(source),))
    assert run(["migrate-files"]) == 0
    assert source.exists()
    assert "Dry-run" in capsys.readouterr().out
