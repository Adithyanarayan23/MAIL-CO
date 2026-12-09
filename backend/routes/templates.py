"""Email template read/save routes."""

import os

from flask import Blueprint, jsonify, request

from backend import config
from backend.templates_engine import _validate_template_source

bp = Blueprint("templates", __name__)


@bp.route("/api/template", methods=["GET"])
def get_template():
    """Return the current Jinja2 outreach email template text from EMAIL_TEMPLATE_FILE."""
    template_path = config.EMAIL_TEMPLATE_FILE
    try:
        if os.path.exists(template_path):
            with open(template_path, "r", encoding="utf-8") as f:
                content = f.read()
            return jsonify({"success": True, "content": content})
        else:
            return jsonify({"success": True, "content": ""})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@bp.route("/api/template", methods=["POST"])
def save_template():
    """Overwrite EMAIL_TEMPLATE_FILE with updated Jinja2 template text from the editor."""
    data = request.json or {}
    content = data.get("content", "")
    template_path = config.EMAIL_TEMPLATE_FILE
    validation_error = _validate_template_source(content)
    if validation_error:
        return jsonify({"error": validation_error}), 400
    try:
        with open(template_path, "w", encoding="utf-8") as f:
            f.write(content)
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
