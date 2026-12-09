"""Pin the Flask URL map so refactors cannot silently add, drop, or change routes.

The snapshot below was generated from app.py at commit 6267e0b (pre-Phase B).
"""

import app as app_module

EXPECTED_ROUTES = [
    ("/api/analytics", ("GET", "HEAD", "OPTIONS")),
    ("/api/campaigns", ("GET", "HEAD", "OPTIONS")),
    ("/api/campaigns", ("OPTIONS", "POST")),
    ("/api/campaigns/<int:campaign_id>", ("DELETE", "OPTIONS")),
    ("/api/campaigns/<int:campaign_id>", ("GET", "HEAD", "OPTIONS")),
    ("/api/campaigns/<int:campaign_id>/cancel", ("OPTIONS", "POST")),
    ("/api/campaigns/<int:campaign_id>/send", ("OPTIONS", "POST")),
    ("/api/compose/send", ("OPTIONS", "POST")),
    ("/api/compose/upload", ("OPTIONS", "POST")),
    ("/api/drafts", ("GET", "HEAD", "OPTIONS")),
    ("/api/drafts/<draft_id>", ("DELETE", "OPTIONS")),
    ("/api/email/send", ("OPTIONS", "POST")),
    ("/api/emails", ("GET", "HEAD", "OPTIONS")),
    ("/api/emails/<email_id>/read", ("OPTIONS", "POST")),
    ("/api/emails/<email_id>/star", ("OPTIONS", "POST")),
    ("/api/emails/sync", ("OPTIONS", "POST")),
    ("/api/gmail/auth", ("GET", "HEAD", "OPTIONS")),
    ("/api/gmail/callback", ("GET", "HEAD", "OPTIONS")),
    ("/api/gmail/status", ("GET", "HEAD", "OPTIONS")),
    ("/api/health", ("GET", "HEAD", "OPTIONS")),
    ("/api/recipients/upload", ("OPTIONS", "POST")),
    ("/api/resume", ("GET", "HEAD", "OPTIONS")),
    ("/api/resume/<filename>", ("DELETE", "OPTIONS")),
    ("/api/resume/upload", ("OPTIONS", "POST")),
    ("/api/session", ("GET", "HEAD", "OPTIONS")),
    ("/api/template", ("GET", "HEAD", "OPTIONS")),
    ("/api/template", ("OPTIONS", "POST")),
    ("/static/<path:filename>", ("GET", "HEAD", "OPTIONS")),
]


def test_route_map_unchanged():
    actual = sorted(
        (rule.rule, tuple(sorted(rule.methods))) for rule in app_module.app.url_map.iter_rules()
    )
    assert actual == EXPECTED_ROUTES
