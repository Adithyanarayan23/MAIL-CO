"""Health check route."""

from flask import Blueprint, jsonify

bp = Blueprint("health", __name__)


@bp.route("/api/health", methods=["GET"])
def health():
    """Return HTTP 200 readiness payload confirming the Flask API server is reachable."""
    return jsonify({"status": "ok"})
