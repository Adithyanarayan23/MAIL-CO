"""Recipient file upload route (.csv / .xlsx)."""

import logging
import os

import pandas as pd
from flask import Blueprint, jsonify, request
from werkzeug.utils import secure_filename

from backend import config
from backend.email_security import EmailValidationError
from backend.recipients import _normalize_recipients_list

logger = logging.getLogger(__name__)
bp = Blueprint("recipients", __name__)


@bp.route("/api/recipients/upload", methods=["POST"])
def upload_recipients():
    """Accept a CSV or Excel (.xlsx) file upload and return normalized recipients."""
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files["file"]
    if not file or not file.filename or file.filename.strip() == "":
        return jsonify({"error": "No file selected"}), 400

    try:
        filename = secure_filename(file.filename)
        lower_name = filename.lower()
        if not filename or not lower_name.endswith((".csv", ".xlsx")):
            return jsonify({"error": "Unsupported file type. Use CSV or Excel files."}), 400

        filepath = os.path.join(config.UPLOAD_FOLDER, filename)
        file.save(filepath)

        if os.path.getsize(filepath) == 0:
            os.remove(filepath)
            return jsonify({"error": "Uploaded file is empty."}), 400

        # Read CSV or Excel
        try:
            if lower_name.endswith(".csv"):
                df = pd.read_csv(filepath)
            elif lower_name.endswith(".xlsx"):
                df = pd.read_excel(filepath, engine="openpyxl")
            else:
                return jsonify({"error": "Unsupported file type. Use CSV or Excel files."}), 400
        except Exception as exc:
            logger.warning("Error parsing uploaded recipient spreadsheet (%s)", type(exc).__name__)
            return jsonify({"error": "Unable to parse spreadsheet file. Verify CSV/Excel format."}), 400

        # Extract and normalize structured recipients using header alias mapping
        raw_rows = df.to_dict(orient="records")
        recipients = _normalize_recipients_list(raw_rows)

        return jsonify({"success": True, "recipients": recipients, "count": len(recipients)})
    except EmailValidationError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        logger.error("Unexpected recipient upload failure (%s)", type(exc).__name__)
        return jsonify({"error": "Failed to process uploaded recipient file"}), 500
