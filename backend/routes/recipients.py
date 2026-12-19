"""Ephemeral, bounded in-memory recipient file upload route (.csv / .xlsx ONLY)."""

from __future__ import annotations

import logging

from flask import Blueprint, jsonify, request

from backend import config
from backend.email_security import EmailValidationError
from backend.payload_validation import (
    PayloadValidationError,
    parse_bounded_multipart,
    payload_error_response,
)
from backend.recipients import (
    RecipientUploadValidationError,
    parse_recipient_spreadsheet_bytes,
)

logger = logging.getLogger(__name__)
bp = Blueprint("recipients", __name__)


@bp.route("/api/recipients/upload", methods=["POST"])
def upload_recipients():
    """Accept a `.csv` or `.xlsx` file upload, parse ephemerally in memory, and return recipients.

    Security & Ephemeral Processing Guarantees:
        - Enforces per-request stream cap (`MAX_RECIPIENT_UPLOAD_REQUEST_BYTES`) and per-file
          cap (`MAX_RECIPIENT_UPLOAD_BYTES` = 5 MB) via `BytesIO` without ever writing uploaded
          spreadsheets to `uploads/` or OS temp files, even when `Content-Length` is omitted or
          chunked.
        - Validates extension + binary/OOXML content signatures, ZIP resource bounds, and
          streaming row (`<= 5,000`), column (`<= 64`), and cell (`<= 2,000` chars) limits.
        - Preserves `{"success": True, "recipients": [...], "count": N}` and adds row breakdown
          counts (`totalRows`, `validRows`, `invalidRows`, `duplicateRows`, `blankRowsSkipped`,
          `campaignRecipientLimit`, `exceedsCampaignLimit`, `warning`).
        - Never logs raw recipient addresses, filenames, or file contents.
    """
    try:
        form, files = parse_bounded_multipart(
            request,
            max_request_bytes=int(config.MAX_RECIPIENT_UPLOAD_REQUEST_BYTES),
            max_part_bytes=int(config.MAX_RECIPIENT_UPLOAD_BYTES),
            max_parts=4,
            in_memory_only=True,
            payload_label="Recipient file upload",
        )
    except PayloadValidationError as exc:
        return payload_error_response(exc)

    if "file" in form:
        return jsonify({"error": "Invalid file upload payload"}), 400

    if "file" not in files:
        return jsonify({"error": "No file provided"}), 400

    file = files["file"]
    if not file or not file.filename or file.filename.strip() == "":
        return jsonify({"error": "No file selected"}), 400

    try:
        max_file_bytes = int(config.MAX_RECIPIENT_UPLOAD_BYTES)
        raw_bytes = file.stream.read(max_file_bytes + 1)
        if len(raw_bytes) > max_file_bytes:
            return (
                jsonify({"error": "Recipient upload exceeds maximum allowed file size of 5 MB."}),
                413,
            )

        parsed = parse_recipient_spreadsheet_bytes(raw_bytes, file.filename)

        response_body: dict[str, object] = {
            "success": True,
            "recipients": parsed.recipients,
            "count": len(parsed.recipients),
            "totalRows": parsed.total_rows,
            "validRows": parsed.valid_rows,
            "invalidRows": parsed.invalid_rows,
            "duplicateRows": parsed.duplicate_rows,
            "blankRowsSkipped": parsed.blank_rows_skipped,
            "campaignRecipientLimit": parsed.campaign_recipient_limit,
            "exceedsCampaignLimit": parsed.exceeds_campaign_limit,
        }
        if parsed.warning:
            response_body["warning"] = parsed.warning

        return jsonify(response_body)
    except RecipientUploadValidationError as exc:
        return jsonify({"error": exc.message}), exc.status_code
    except EmailValidationError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        logger.error("Unexpected recipient upload failure (%s)", type(exc).__name__)
        return jsonify({"error": "Failed to process uploaded recipient file"}), 500
