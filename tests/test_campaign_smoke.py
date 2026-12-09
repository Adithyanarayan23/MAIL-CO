"""Behavior smoke tests for the campaign pipeline (SMTP fully mocked, data in tmp_path)."""

import smtplib
from datetime import datetime, timedelta, timezone
from unittest import mock

import pytest
from conftest import owner, sym


@pytest.fixture
def fake_smtp(monkeypatch):
    """Mock SMTP transport, credentials, and throttling sleeps."""
    cfg = owner("SENDER_EMAIL")
    monkeypatch.setattr(cfg, "SENDER_EMAIL", "me@example.com")
    monkeypatch.setattr(cfg, "APP_PASSWORD", "app-password")
    monkeypatch.setattr("time.sleep", lambda *_: None)
    smtp_cls = mock.MagicMock()
    monkeypatch.setattr(smtplib, "SMTP_SSL", smtp_cls)
    return smtp_cls.return_value.__enter__.return_value


def _create(client, headers, **extra):
    payload = {
        "name": "Smoke",
        "recipients": [
            {"email": "a@example.com", "name": "Ann", "company": "Acme"},
            "b@example.com",
            "c@example.com",
        ],
    }
    payload.update(extra)
    resp = client.post("/api/campaigns", json=payload, headers=headers)
    assert resp.status_code == 201, resp.get_json()
    return resp.get_json()


def test_draft_campaign_send_now(client, csrf_headers, fake_smtp):
    campaign = _create(client, csrf_headers)
    assert campaign["status"] == "draft"
    resp = client.post(f"/api/campaigns/{campaign['id']}/send", headers=csrf_headers)
    assert resp.status_code == 200, resp.get_json()
    assert fake_smtp.sendmail.call_count == 3
    stored = client.get(f"/api/campaigns/{campaign['id']}").get_json()
    assert stored["status"] == "completed"
    assert stored["stats"]["sent"] == 3
    sent = client.get("/api/emails?folder=sent").get_json()
    assert len(sent) == 3


def test_scheduled_campaign_cancel(client, csrf_headers):
    future = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    campaign = _create(client, csrf_headers, scheduledAt=future, scheduledTimezone="UTC")
    assert campaign["status"] == "scheduled"
    resp = client.post(f"/api/campaigns/{campaign['id']}/cancel", headers=csrf_headers)
    assert resp.status_code == 200
    stored = client.get(f"/api/campaigns/{campaign['id']}").get_json()
    assert stored["status"] == "cancelled"


def test_scheduler_tick_fires_due_campaign(client, csrf_headers, fake_smtp):
    due = datetime.now(timezone.utc) + timedelta(minutes=5)
    campaign = _create(client, csrf_headers, scheduledAt=due.isoformat(), scheduledTimezone="UTC")
    summary = sym("run_scheduler_tick_once")(now_utc=due + timedelta(seconds=10))
    assert campaign["id"] in summary["claimed"]
    assert fake_smtp.sendmail.call_count == 3
    stored = client.get(f"/api/campaigns/{campaign['id']}").get_json()
    assert stored["status"] == "completed"


def test_delete_campaign(client, csrf_headers):
    campaign = _create(client, csrf_headers)
    assert (
        client.delete(f"/api/campaigns/{campaign['id']}", headers=csrf_headers).status_code == 200
    )
    assert client.get(f"/api/campaigns/{campaign['id']}").status_code == 404
