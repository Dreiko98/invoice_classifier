from invoice_classifier.config import Settings


def test_dynamic_mailbox_configuration(monkeypatch, tmp_path):
    monkeypatch.setattr("invoice_classifier.config.load_dotenv", lambda: None)
    for key in list(__import__("os").environ):
        if key.startswith("MAILBOX_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("MAILBOX_1_EMAIL", "one@example.com")
    monkeypatch.setenv("MAILBOX_1_PASSWORD", "secret-one")
    monkeypatch.setenv("MAILBOX_4_EMAIL", "four@example.com")
    monkeypatch.setenv("MAILBOX_4_PASSWORD", "secret-four")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    settings = Settings.from_env()
    assert [item.email for item in settings.mailboxes] == ["one@example.com", "four@example.com"]
