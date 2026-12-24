"""Shared pytest fixtures. Every data/upload/OAuth path is redirected into tmp_path."""

import os
import sys
from pathlib import Path

import pytest

os.environ["DISABLE_SCHEDULER"] = "1"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app as app_module  # noqa: E402
from backend import config as backend_config  # noqa: E402
from backend.db import register_db_path_access_guard  # noqa: E402

TRUSTED_ORIGIN = "http://localhost:3000"

PATCHED_PATHS = {
    "DATABASE_FILE": "mailco.db",
    "CAMPAIGNS_FILE": "campaigns.json",
    "EMAILS_FILE": "emails.json",
    "UPLOAD_FOLDER": "uploads",
    "RESUME_FOLDER": "resumes",
    "DRAFTS_FOLDER": "drafts",
    "EMAIL_TEMPLATE_FILE": "email_template.txt",
    "SCHEDULER_LOCK_FILE": "scheduler.lock",
    "CLIENT_SECRETS_FILE": "client_secret.json",
    "CREDENTIALS_FILE": "gmail_credentials.json",
}

_PROTECTED_PROD_DB_NORM = os.path.normcase(
    os.path.realpath(backend_config.DEFAULT_PRODUCTION_DATABASE_FILE)
)


def _forbid_production_database_access(resolved_path: str) -> None:
    """Fail immediately if any test attempts to open or touch the default production database."""
    candidate_norm = os.path.normcase(os.path.realpath(resolved_path))
    if candidate_norm == _PROTECTED_PROD_DB_NORM:
        raise AssertionError(
            f"Test attempted to access protected default production database path: {resolved_path}"
        )


def config_module():
    """Return backend.config so tests patch the runtime configuration module."""
    return backend_config


def _loaded_modules():
    return [
        mod
        for name, mod in list(sys.modules.items())
        if mod is not None and (name == "app" or name.startswith("backend"))
    ]


def sym(name):
    """Find a backend function/object by name across backend.* modules."""
    for mod in [backend_config, *_loaded_modules()]:
        if name in vars(mod):
            return vars(mod)[name]
    raise AttributeError(name)


def owner(name):
    """Return the module that defines `name` (so tests patch the real lookup location)."""
    obj = sym(name)
    mod_name = getattr(obj, "__module__", None)
    if callable(obj) and mod_name in sys.modules:
        return sys.modules[mod_name]
    return backend_config


@pytest.fixture(autouse=True)
def isolated_paths(tmp_path, monkeypatch):
    """Redirect all persistent paths on backend.config so tests never touch real user data."""
    for folder in ("uploads", "resumes", "drafts"):
        (tmp_path / folder).mkdir()
    template = tmp_path / "email_template.txt"
    template.write_text("Subject: Hello {{ name }}\n\nBody for {{ company }}", encoding="utf-8")
    for attr, filename in PATCHED_PATHS.items():
        monkeypatch.setattr(backend_config, attr, str(tmp_path / filename))
    monkeypatch.setattr(backend_config, "TESTING", True)
    app_module.app.config["TESTING"] = True
    register_db_path_access_guard(_forbid_production_database_access)
    sym("clear_pending_oauth_states")()
    sym("reset_rate_limiter")()
    yield tmp_path
    register_db_path_access_guard(None)
    sym("clear_pending_oauth_states")()
    sym("reset_rate_limiter")()
    for suffix in ("", "-wal", "-shm", "-journal"):
        prod_artifact = f"{backend_config.DEFAULT_PRODUCTION_DATABASE_FILE}{suffix}"
        assert not os.path.exists(prod_artifact), (
            f"Unexpected production database artifact created during test: {prod_artifact}"
        )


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
