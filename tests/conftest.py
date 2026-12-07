"""Shared pytest fixtures. Every data/upload/OAuth path is redirected into tmp_path."""

import os
import sys
from pathlib import Path

import pytest

os.environ["DISABLE_SCHEDULER"] = "1"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app as app_module  # noqa: E402

TRUSTED_ORIGIN = "http://localhost:3000"


@pytest.fixture(autouse=True)
def isolated_paths(tmp_path, monkeypatch):
    """Redirect all persistent paths so tests never touch real user data."""
    for folder in ("uploads", "resumes", "drafts"):
        (tmp_path / folder).mkdir()
    template = tmp_path / "email_template.txt"
    template.write_text("Subject: Hello {{ name }}\n\nBody for {{ company }}", encoding="utf-8")
    monkeypatch.setattr(app_module, "CAMPAIGNS_FILE", str(tmp_path / "campaigns.json"))
    monkeypatch.setattr(app_module, "EMAILS_FILE", str(tmp_path / "emails.json"))
    monkeypatch.setattr(app_module, "UPLOAD_FOLDER", str(tmp_path / "uploads"))
    monkeypatch.setattr(app_module, "RESUME_FOLDER", str(tmp_path / "resumes"))
    monkeypatch.setattr(app_module, "DRAFTS_FOLDER", str(tmp_path / "drafts"))
    monkeypatch.setattr(app_module, "EMAIL_TEMPLATE_FILE", str(template))
    monkeypatch.setattr(app_module, "SCHEDULER_LOCK_FILE", str(tmp_path / "scheduler.lock"))
    monkeypatch.setattr(app_module, "CLIENT_SECRETS_FILE", str(tmp_path / "client_secret.json"))
    monkeypatch.setattr(app_module, "CREDENTIALS_FILE", str(tmp_path / "gmail_credentials.json"))
    app_module.app.config["TESTING"] = True
    yield tmp_path


@pytest.fixture
def client():
    """Flask test client using a trusted localhost Host header."""
    with app_module.app.test_client() as test_client:
        test_client.environ_base["HTTP_HOST"] = "localhost:5001"
        yield test_client


@pytest.fixture
def csrf_headers(client):
    """Headers carrying a trusted Origin and a valid CSRF token."""
    resp = client.get("/api/session", headers={"Origin": TRUSTED_ORIGIN})
    assert resp.status_code == 200
    return {"Origin": TRUSTED_ORIGIN, "X-MailCo-Token": resp.get_json()["token"]}
