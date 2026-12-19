"""Email template read/save routes using shared atomic UTF-8 persistence."""

import logging
import os
import threading

from flask import Blueprint, jsonify, request

from backend import config
from backend.payload_validation import (
    PayloadValidationError,
    bounded_string,
    payload_error_response,
    require_json_object,
)
from backend.storage import atomic_write_text
from backend.templates_engine import _validate_template_source

logger = logging.getLogger(__name__)
bp = Blueprint("templates", __name__)

# Dedicated lock serializing template saves without coupling to STORAGE_LOCK or CREDENTIALS_LOCK.
TEMPLATE_LOCK = threading.Lock()
_TEMPLATE_LOCK_TIMEOUT_SECONDS = 10.0


@bp.route("/api/template", methods=["GET"])
def get_template():
    """Return the current Jinja2 outreach email template text from EMAIL_TEMPLATE_FILE."""
    template_path = config.EMAIL_TEMPLATE_FILE
    try:
        if os.path.exists(template_path):
            with open(template_path, "r", encoding="utf-8") as f:
                content = f.read()
            return jsonify({"success": True, "content": content})
        return jsonify({"success": True, "content": ""})
    except Exception as exc:
        logger.error("Failed to read email template (%s)", type(exc).__name__)
        return jsonify({"error": "Failed to read email template"}), 500


@bp.route("/api/template", methods=["POST"])
def save_template():
    """Validate and atomically overwrite EMAIL_TEMPLATE_FILE without corrupting prior content."""
    try:
        data = require_json_object(
            request,
            max_bytes=int(config.MAX_TEMPLATE_SAVE_JSON_BYTES),
            allowed_keys={"content"},
        )
        if "content" not in data:
            return jsonify({"error": "Template content is required."}), 400
        content = bounded_string(
            data.get("content"),
            field_name="Template content",
            max_bytes=int(config.MAX_TEMPLATE_BYTES),
            allow_empty=True,
            multiline=True,
        )
    except PayloadValidationError as exc:
        return payload_error_response(exc)

    validation_error = _validate_template_source(content)
    if validation_error:
        return jsonify({"error": validation_error}), 400

    template_path = config.EMAIL_TEMPLATE_FILE
    acquired = TEMPLATE_LOCK.acquire(timeout=_TEMPLATE_LOCK_TIMEOUT_SECONDS)
    if not acquired:
        logger.warning("Timed out acquiring template save lock")
        return jsonify({"error": "Template editor is busy. Please try again."}), 503

    try:
        atomic_write_text(template_path, content, encoding="utf-8")
        return jsonify({"success": True})
    except Exception as exc:
        logger.error("Failed to save email template (%s)", type(exc).__name__)
        return jsonify({"error": "Failed to save email template"}), 500
    finally:
        TEMPLATE_LOCK.release()
