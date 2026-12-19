"""MAIL-CO backend package.

create_app() builds the Flask application, creates runtime folders and registers every
blueprint. Importing this package has no side effects: no threads, no folders.
"""

import os
from pathlib import Path

from flask import Flask
from flask_cors import CORS

from backend import config
from backend.routes.campaigns import bp as campaigns_bp
from backend.routes.compose import bp as compose_bp
from backend.routes.emails import bp as emails_bp
from backend.routes.gmail import bp as gmail_bp
from backend.routes.health import bp as health_bp
from backend.routes.recipients import bp as recipients_bp
from backend.routes.resume import bp as resume_bp
from backend.routes.templates import bp as templates_bp
from backend.security import ALLOWED_ORIGINS, install_oauth_log_redaction_filter
from backend.security import bp as security_bp

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def create_app() -> Flask:
    """Create the Flask app, ensure runtime folders exist and register all blueprints."""
    app = Flask("app", root_path=str(PROJECT_ROOT))
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16 MB max upload size
    install_oauth_log_redaction_filter(app)
    CORS(
        app,
        resources={r"/api/*": {"origins": ALLOWED_ORIGINS}},
        allow_headers=["Content-Type", "X-MailCo-Token"],
    )
    for folder in (config.UPLOAD_FOLDER, config.RESUME_FOLDER, config.DRAFTS_FOLDER):
        os.makedirs(folder, exist_ok=True)
    app.register_blueprint(security_bp)
    app.register_blueprint(health_bp)
    app.register_blueprint(compose_bp)
    app.register_blueprint(campaigns_bp)
    app.register_blueprint(recipients_bp)
    app.register_blueprint(templates_bp)
    app.register_blueprint(resume_bp)
    app.register_blueprint(gmail_bp)
    app.register_blueprint(emails_bp)
    return app
