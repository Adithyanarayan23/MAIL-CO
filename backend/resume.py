"""Single active PDF resume storage with safe path resolution."""

import os

from werkzeug.utils import secure_filename

from backend import config


def _resolve_safe_resume_path(filename: str | None) -> str | None:
    """Sanitize filename, require a .pdf extension, and verify path stays inside RESUME_FOLDER."""
    safe_name = secure_filename(filename or "")
    if not safe_name or not safe_name.lower().endswith(".pdf"):
        return None
    resume_dir = os.path.abspath(config.RESUME_FOLDER)
    candidate = os.path.abspath(os.path.join(resume_dir, safe_name))
    if not candidate.startswith(resume_dir + os.sep):
        return None
    return candidate


def _list_resume_files() -> list[str]:
    """Return absolute paths of all valid .pdf files strictly contained in RESUME_FOLDER."""
    resume_dir = os.path.abspath(config.RESUME_FOLDER)
    if not os.path.isdir(resume_dir):
        return []
    files = []
    for entry in os.listdir(resume_dir):
        if not entry.lower().endswith(".pdf"):
            continue
        full_path = os.path.abspath(os.path.join(resume_dir, entry))
        if full_path.startswith(resume_dir + os.sep) and os.path.isfile(full_path):
            files.append(full_path)
    return files


def _get_active_resume_path() -> str | None:
    """Return the absolute path to the newest active PDF resume in RESUME_FOLDER, or None."""
    resumes = _list_resume_files()
    if not resumes:
        return None
    return max(resumes, key=os.path.getmtime)
