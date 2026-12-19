"""Resume upload, metadata and deletion routes."""

import os
import time
from datetime import datetime

from flask import Blueprint, jsonify, request

from backend import config
from backend.helpers import _format_file_size
from backend.payload_validation import (
    PayloadValidationError,
    bounded_string,
    enforce_no_unexpected_body,
    parse_bounded_multipart,
    payload_error_response,
)
from backend.resume import _get_active_resume_path, _list_resume_files, _resolve_safe_resume_path

bp = Blueprint("resume", __name__)


@bp.route("/api/resume/upload", methods=["POST"])
def upload_resume():
    """Validate and atomically store a new active PDF resume, removing any prior resume PDFs.

    Why normcase comparison is used during cleanup:
        Windows NTFS is case-insensitive; re-uploading 'resume.pdf' over 'RESUME.PDF' writes
        to the same underlying file, so os.path.normcase() prevents deleting the just-saved file.
    """
    try:
        form, files = parse_bounded_multipart(
            request,
            max_request_bytes=int(config.MAX_RESUME_UPLOAD_REQUEST_BYTES),
            max_part_bytes=None,
            max_parts=4,
            in_memory_only=True,
            payload_label="Resume PDF upload",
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

    target_path = _resolve_safe_resume_path(file.filename)
    if not target_path:
        return jsonify({"error": "Invalid file type. Only PDF allowed"}), 400

    # Verify PDF magic header bytes (%PDF-) before modifying existing files
    header = file.stream.read(5)
    file.stream.seek(0)
    if header != b"%PDF-":
        return jsonify({"error": "Invalid PDF file content"}), 400

    os.makedirs(config.RESUME_FOLDER, exist_ok=True)
    temp_path = os.path.abspath(
        os.path.join(config.RESUME_FOLDER, f".upload_{int(time.time() * 1000)}.tmp")
    )
    try:
        file.save(temp_path)
        file_size = os.path.getsize(temp_path)
        if file_size == 0:
            os.remove(temp_path)
            return jsonify({"error": "Uploaded PDF file is empty"}), 400
        if file_size > config.MAX_ATTACHMENT_SIZE_BYTES:
            os.remove(temp_path)
            limit_str = _format_file_size(config.MAX_ATTACHMENT_SIZE_BYTES)
            return (
                jsonify({"error": f"Resume PDF exceeds maximum attachment size of {limit_str}"}),
                400,
            )

        os.replace(temp_path, target_path)
    except Exception:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        raise

    # Enforce single active resume: remove any previous PDF resumes in RESUME_FOLDER
    target_norm = os.path.normcase(target_path)
    for existing_path in _list_resume_files():
        if os.path.normcase(existing_path) != target_norm:
            try:
                os.remove(existing_path)
            except OSError:
                pass

    filename = os.path.basename(target_path)
    file_size = os.path.getsize(target_path)
    uploaded_at = datetime.fromtimestamp(os.path.getmtime(target_path)).isoformat()

    return jsonify(
        {
            "success": True,
            "name": filename,
            "filename": filename,
            "filepath": os.path.join(config.RESUME_FOLDER, filename),
            "size": _format_file_size(file_size),
            "uploadedAt": uploaded_at,
            "metadata": None,
        }
    )


@bp.route("/api/resume", methods=["GET"])
def get_resume():
    """Return metadata (filename, formatted byte size, filesystem uploadedAt) for the active
    PDF resume.
    """
    active_path = _get_active_resume_path()
    if active_path:
        filename = os.path.basename(active_path)
        file_size = os.path.getsize(active_path)
        uploaded_at = datetime.fromtimestamp(os.path.getmtime(active_path)).isoformat()

        return jsonify(
            {
                "name": filename,
                "filename": filename,
                "filepath": os.path.join(config.RESUME_FOLDER, filename),
                "size": _format_file_size(file_size),
                "uploadedAt": uploaded_at,
                "metadata": None,
            }
        )

    return jsonify({"error": "No resume found"}), 404


@bp.route("/api/resume/<filename>", methods=["DELETE"])
def delete_resume(filename: str):
    """Delete the specified PDF resume and purge any remaining orphaned PDFs in RESUME_FOLDER."""
    try:
        enforce_no_unexpected_body(request)
        bounded_string(
            filename,
            field_name="Resume filename",
            max_chars=180,
            allow_empty=False,
        )
    except PayloadValidationError as exc:
        return payload_error_response(exc)

    target_path = _resolve_safe_resume_path(filename)
    if not target_path:
        return jsonify({"error": "Invalid filename"}), 400

    if not os.path.isfile(target_path):
        return jsonify({"error": "File not found"}), 404

    os.remove(target_path)

    # Ensure no older orphaned PDF resumes remain active after deletion
    for remaining_path in _list_resume_files():
        try:
            os.remove(remaining_path)
        except OSError:
            pass

    return jsonify({"success": True})
