"""Centralized outbound email header validation, attachment security, and MIME builder.

All email-sending paths (manual compose, legacy compose, manual campaign sending, and
scheduled campaign sending) validate final header values and attachments through this
module immediately before constructing an EmailMessage(policy=email.policy.SMTP).
"""

from __future__ import annotations

import email.policy
import email.utils
import mimetypes
import os
import re
import stat
import unicodedata
import uuid
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any

from jinja2 import TemplateSyntaxError

from backend import config
from backend.templates_engine import (
    TemplateOutputLimitError,
    _SANDBOXED_JINJA_ENV,
    compile_validated_template,
    render_template_bounded,
)


class EmailValidationError(ValueError):
    """Base exception for client-attributable email header or attachment validation errors."""


class HeaderValidationError(EmailValidationError):
    """Raised when an email header, address, or template header value is unsafe or malformed."""


class AttachmentValidationError(EmailValidationError):
    """Raised when an attachment path, filename, extension, or byte size fails validation."""


class AttachmentNotFoundError(AttachmentValidationError, FileNotFoundError):
    """Raised when a requested attachment path does not exist on disk."""


@dataclass(frozen=True)
class PreparedAttachment:
    """Validated attachment payload ready to be added to an outbound EmailMessage."""

    filename: str
    content: bytes
    maintype: str
    subtype: str


# Use policy.SMTP with RFC 5322's 998-octet line limit so Python's 78-char encoded-word
# folder does not insert an extra '=?utf-8?q?_?=' space when folding Unicode subjects.
_SMTP_POLICY = email.policy.SMTP.clone(max_line_length=998)

# RFC 5322 `atext` allowed in unquoted local-part atoms (plus '.' separator checked separately).
_LOCAL_PART_CHARS_RE = re.compile(r"^[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]+$")
_DOMAIN_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
_TLD_LABEL_RE = re.compile(r"^(?:[A-Za-z]{2,63}|xn--[A-Za-z0-9-]{2,59})$")

# Prefix applied to files uploaded via POST /api/compose/upload: compose_<12hex>__<original_name>
_COMPOSE_STORAGE_PREFIX_RE = re.compile(r"^compose_[0-9a-f]{12}__(.+)$")

# Characters forbidden in attachment basenames (filesystem delimiters & MIME quote smuggling).
_FORBIDDEN_FILENAME_CHARS = frozenset({'<', '>', ':', '"', '/', '\\', '|', '?', '*'})

# Windows reserved DOS/Win32 device stems (blocked cross-platform for consistent safety).
_WINDOWS_RESERVED_DEVICE_STEMS = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
        "COM\u00b9",
        "COM\u00b2",
        "COM\u00b3",
        "LPT\u00b9",
        "LPT\u00b2",
        "LPT\u00b3",
    }
)

# Unicode line/paragraph separators that must never appear in single-line headers.
_UNICODE_LINE_BREAKS = frozenset({"\u0085", "\u2028", "\u2029"})


def _format_byte_limit(num_bytes: int) -> str:
    """Format a byte cap into a human-readable B, KB, or MB string without truncating to '0 MB'."""
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        kb = num_bytes / 1024
        return f"{int(kb)} KB" if kb.is_integer() else f"{kb:.1f} KB"
    mb = num_bytes / (1024 * 1024)
    return f"{int(mb)} MB" if mb.is_integer() else f"{mb:.1f} MB"


def is_blank_without_control_chars(val: Any) -> bool:
    """Return True when val is None or horizontal-whitespace-only without CR/LF/NUL controls."""
    if val is None:
        return True
    if not isinstance(val, str):
        return False
    if any(ch in val for ch in ("\r", "\n", "\x00")) or any(ch in _UNICODE_LINE_BREAKS for ch in val):
        return False
    return val.strip(" \t") == ""


def reject_forbidden_header_chars(raw_value: str, *, field_name: str = "Header") -> None:
    """Raise HeaderValidationError if raw_value contains CR, LF, NUL, or control characters.

    Horizontal tab ('\\t') and standard spaces are allowed in single-line text headers; all
    other C0 controls (0x00..0x1F), DEL (0x7F), C1 controls (0x80..0x9F), and Unicode
    line/paragraph separators are strictly rejected rather than silently stripped.
    """
    for ch in raw_value:
        code = ord(ch)
        if ch in ("\r", "\n", "\x00") or ch in _UNICODE_LINE_BREAKS:
            raise HeaderValidationError(
                f"{field_name} contains disallowed line break or NUL characters"
            )
        if (code < 0x20 and ch != "\t") or code == 0x7F or (0x80 <= code <= 0x9F):
            raise HeaderValidationError(f"{field_name} contains disallowed control characters")


def validate_header_text(
    val: Any,
    *,
    field_name: str = "Header",
    max_length: int = 500,
    allow_empty: bool = True,
) -> str:
    """Validate single-line header or template text without silently removing line breaks."""
    if val is None:
        if allow_empty:
            return ""
        raise HeaderValidationError(f"{field_name} is required")
    if not isinstance(val, str):
        raise HeaderValidationError(f"{field_name} must be a string")

    # Check raw string BEFORE trimming so leading/trailing CR/LF are rejected, never stripped.
    reject_forbidden_header_chars(val, field_name=field_name)

    cleaned = val.strip(" \t")
    if not allow_empty and not cleaned:
        raise HeaderValidationError(f"{field_name} is required")
    if len(cleaned) > max_length:
        raise HeaderValidationError(
            f"{field_name} exceeds maximum length of {max_length} characters"
        )
    return cleaned


def validate_email_address(raw_addr: Any, *, field_name: str = "Email address") -> str:
    """Validate a single bare RFC 5321/5322 email address (local@domain.tld).

    Rejects CR/LF/control characters, display-name angle brackets, multi-recipient
    commas/semicolons, quotes, whitespace, and malformed local/domain segments.
    """
    if not isinstance(raw_addr, str):
        raise HeaderValidationError(f"{field_name} is required")

    reject_forbidden_header_chars(raw_addr, field_name=field_name)

    addr = raw_addr.strip(" \t")
    if not addr:
        raise HeaderValidationError(f"{field_name} is required")
    if len(addr) > 254:
        raise HeaderValidationError(f"{field_name} exceeds maximum length of 254 characters")
    if any(ch in addr for ch in (" ", "\t", "<", ">", ",", ";", '"', ":", "\\")):
        raise HeaderValidationError(f"Invalid {field_name.lower()}: must be a single bare address")
    if addr.count("@") != 1:
        raise HeaderValidationError(f"Invalid {field_name.lower()} format")

    local_part, _, domain_part = addr.partition("@")
    if not local_part or len(local_part) > 64:
        raise HeaderValidationError(f"Invalid {field_name.lower()} local part")
    if local_part.startswith(".") or local_part.endswith(".") or ".." in local_part:
        raise HeaderValidationError(f"Invalid {field_name.lower()} local part")
    if not _LOCAL_PART_CHARS_RE.match(local_part):
        raise HeaderValidationError(f"Invalid {field_name.lower()} local part")

    if not domain_part or len(domain_part) > 253 or "." not in domain_part:
        raise HeaderValidationError(f"Invalid {field_name.lower()} domain")
    labels = domain_part.split(".")
    if any(not _DOMAIN_LABEL_RE.match(label) for label in labels):
        raise HeaderValidationError(f"Invalid {field_name.lower()} domain")
    if not _TLD_LABEL_RE.match(labels[-1]):
        raise HeaderValidationError(f"Invalid {field_name.lower()} top-level domain")

    probe = EmailMessage(policy=_SMTP_POLICY)
    try:
        probe["To"] = addr
    except ValueError as exc:
        raise HeaderValidationError(f"Invalid {field_name.lower()}") from exc
    to_header = probe["To"]
    if (
        to_header.defects
        or len(to_header.addresses) != 1
        or to_header.addresses[0].addr_spec != addr
    ):
        raise HeaderValidationError(f"Invalid {field_name.lower()}")

    return addr


def build_validated_from_header(sender_name: Any, sender_email: Any) -> tuple[str, str]:
    """Validate sender display name and email and construct an RFC-compliant From header.

    Uses email.utils.formataddr so Unicode display names and names containing commas are
    properly quoted/RFC-2047-encoded without allowing multi-address or CR/LF injection.

    Returns:
        Tuple of (formatted_from_header, validated_sender_email).
    """
    clean_email = validate_email_address(sender_email, field_name="Sender email")
    clean_name = validate_header_text(
        "" if sender_name is None else sender_name,
        field_name="Sender display name",
        max_length=200,
        allow_empty=True,
    )

    formatted_from = (
        email.utils.formataddr((clean_name, clean_email)) if clean_name else clean_email
    )

    probe = EmailMessage(policy=_SMTP_POLICY)
    try:
        probe["From"] = formatted_from
    except ValueError as exc:
        raise HeaderValidationError("Invalid From header configuration") from exc
    from_header = probe["From"]
    if (
        from_header.defects
        or len(from_header.addresses) != 1
        or from_header.addresses[0].addr_spec != clean_email
    ):
        raise HeaderValidationError("Invalid From header configuration")

    return formatted_from, clean_email


def validate_subject_header(
    raw_subject: Any,
    *,
    require_non_empty: bool = True,
    max_length: int | None = None,
) -> str:
    """Validate a Subject header value, rejecting CR/LF/control characters without stripping."""
    effective_max = int(
        config.MAX_EMAIL_SUBJECT_CHARS if max_length is None else max_length
    )
    # Enforce RFC 5322 hard line-length ceiling (998) even if caller passes a custom max_length.
    effective_max = min(effective_max, 998)
    return validate_header_text(
        raw_subject,
        field_name="Subject",
        max_length=effective_max,
        allow_empty=not require_non_empty,
    )


def _strip_subject_prefix(subject_line: str) -> str:
    """Remove an optional leading 'Subject:' prefix and horizontal leading spaces only."""
    trimmed_left = subject_line.lstrip(" \t")
    if trimmed_left[:8].lower() == "subject:":
        return trimmed_left[8:].lstrip(" \t")
    return subject_line


def _inject_subject_body_sentinel(normalized_source: str, sentinel: str) -> tuple[str, bool]:
    """Insert a unique boundary sentinel after the structural Subject line in normalized_source.

    Locates the Subject header line (skipping leading Jinja2 declarations like `{% set ... %}`
    or `{# comments #}` or blank lines) and replaces the blank-line separator (`\\n\\n`, or single
    `\\n` fallback) immediately following that Subject line with `sentinel`. Because the entire
    template still compiles as ONE Jinja2 AST, top-level `{% set %}` and `{% macro %}` bindings
    remain in scope in the body while any `\\r` or `\\n` emitted inside Subject remains trapped
    before `sentinel` and fails `validate_subject_header()`.
    """
    subject_match = re.search(r"(?im)^[ \t]*subject:", normalized_source)
    search_from = subject_match.start() if subject_match else 0
    has_static_preamble = search_from > 0

    sep_double = normalized_source.find("\n\n", search_from)
    if sep_double != -1:
        injected = (
            normalized_source[:sep_double]
            + sentinel
            + normalized_source[sep_double + 2 :]
        )
        return injected, has_static_preamble

    sep_single = normalized_source.find("\n", search_from)
    if sep_single != -1:
        injected = (
            normalized_source[:sep_single]
            + sentinel
            + normalized_source[sep_single + 1 :]
        )
        return injected, has_static_preamble

    return normalized_source + sentinel, has_static_preamble


def render_validated_campaign_template(
    raw_template: str,
    compiled_template: Any,
    context: dict[str, Any],
    *,
    max_subject_length: int | None = None,
) -> tuple[str, str]:
    """Render a campaign Jinja2 template into (validated_subject, body) safely.

    Preserves full single-template Jinja2 scoping (`{% set %}`, `{% macro %}`, cross-block
    conditionals) while preventing CR/LF or `\\n\\n` Subject-to-body breakout via a per-call
    random boundary sentinel and pre/post control-character validation.
    """
    for key, val in context.items():
        if isinstance(val, str):
            reject_forbidden_header_chars(val, field_name=f"Template variable '{key}'")

    normalized_source = raw_template.replace("\r\n", "\n")
    sentinel = f"__MAILCO_HDR_SEP_{uuid.uuid4().hex}__"
    sentinel_source, has_static_preamble = _inject_subject_body_sentinel(
        normalized_source, sentinel
    )

    subject_section = ""
    body = ""
    used_sentinel = False
    max_rendered_bytes = int(config.MAX_RENDERED_EMAIL_BYTES)
    sentinel_bytes = len(sentinel.encode("utf-8"))
    try:
        sentinel_tpl = compile_validated_template(sentinel_source)
        rendered_with_sentinel = render_template_bounded(
            sentinel_tpl,
            context,
            max_utf8_bytes=max_rendered_bytes,
            extra_allowance_bytes=sentinel_bytes,
        )
        if rendered_with_sentinel.count(sentinel) == 1:
            subject_section, body = rendered_with_sentinel.split(sentinel, 1)
            used_sentinel = True
    except TemplateSyntaxError:
        used_sentinel = False
    except TemplateOutputLimitError as exc:
        raise HeaderValidationError(str(exc)) from exc

    if not used_sentinel:
        try:
            rendered = render_template_bounded(
                compiled_template,
                context,
                max_utf8_bytes=max_rendered_bytes,
            )
        except TemplateOutputLimitError as exc:
            raise HeaderValidationError(str(exc)) from exc
        if "\n\n" in rendered:
            subject_section, body = rendered.split("\n\n", 1)
        elif "\r\n\r\n" in rendered:
            subject_section, body = rendered.split("\r\n\r\n", 1)
        else:
            parts = rendered.split("\n", 1)
            subject_section = parts[0]
            body = parts[1] if len(parts) > 1 else ""

    # When the template file had static `{% set ... %}` / `{# ... #}` / blank lines above
    # `Subject:`, drop only leading whitespace-only lines before `Subject:`; any non-blank text
    # or any newline inside/after the `Subject:` line stays intact and is rejected below.
    if has_static_preamble and "\n" in subject_section:
        lines = subject_section.split("\n")
        while len(lines) > 1 and lines[0].strip(" \t") == "":
            lines.pop(0)
        subject_section = "\n".join(lines)

    subject_candidate = _strip_subject_prefix(subject_section)
    validated_subject = validate_subject_header(
        subject_candidate,
        require_non_empty=True,
        max_length=max_subject_length,
    )
    if "\x00" in body:
        raise HeaderValidationError("Email body contains disallowed NUL characters")
    for ch in body:
        code = ord(ch)
        if (code < 0x20 and ch not in ("\t", "\n", "\r")) or code == 0x7F:
            raise HeaderValidationError("Email body contains disallowed control characters")
    total_out_bytes = len(validated_subject.encode("utf-8")) + len(body.encode("utf-8"))
    if total_out_bytes > max_rendered_bytes:
        raise HeaderValidationError(
            f"Rendered email output exceeds maximum allowed size of {max_rendered_bytes} UTF-8 bytes"
        )
    if len(body.encode("utf-8")) > int(config.MAX_EMAIL_BODY_BYTES):
        raise HeaderValidationError(
            f"Email body exceeds maximum size of {_format_byte_limit(int(config.MAX_EMAIL_BODY_BYTES))}"
        )
    return validated_subject, body


def extract_display_attachment_filename(stored_filename: str) -> str:
    """Recover the readable user filename from a collision-safe compose_<hex>__<name> path."""
    match = _COMPOSE_STORAGE_PREFIX_RE.match(stored_filename)
    if match:
        return match.group(1)
    return stored_filename


def validate_attachment_filename(raw_filename: Any) -> str:
    """Validate an attachment filename, preserving Unicode while enforcing allowlisted extensions."""
    if not isinstance(raw_filename, str):
        raise AttachmentValidationError("Attachment filename is required")

    reject_forbidden_header_chars(raw_filename, field_name="Attachment filename")

    stripped_raw = raw_filename.strip(" \t")
    if not stripped_raw or stripped_raw.endswith(("/", "\\")):
        raise AttachmentValidationError("Invalid attachment filename")

    basename = stripped_raw.replace("\\", "/").split("/")[-1].strip(" \t")
    basename = unicodedata.normalize("NFC", basename)

    if not basename or basename in (".", "..") or basename.startswith(".") or basename.endswith("."):
        raise AttachmentValidationError("Invalid attachment filename")
    if len(basename) > 180:
        raise AttachmentValidationError(
            "Attachment filename exceeds maximum length of 180 characters"
        )
    if any(ch in _FORBIDDEN_FILENAME_CHARS for ch in basename):
        raise AttachmentValidationError("Attachment filename contains disallowed characters")

    stem, ext = os.path.splitext(basename)
    clean_stem = stem.strip(" .")
    if not clean_stem:
        raise AttachmentValidationError("Invalid attachment filename")

    # Block Windows DOS/Win32 device names (e.g., CON.pdf, NUL.txt, COM1.pdf, AUX.doc.pdf).
    primary_device_token = basename.split(".", 1)[0].strip(" ").upper()
    if primary_device_token in _WINDOWS_RESERVED_DEVICE_STEMS:
        raise AttachmentValidationError("Attachment filename uses a reserved system device name")

    ext_lower = ext.lower()
    allowed_exts = config.ALLOWED_ATTACHMENT_EXTENSIONS
    if not ext_lower or ext_lower not in allowed_exts:
        safe_ext_label = ext_lower[:16] if re.match(r"^\.[a-z0-9_-]+$", ext_lower) else "<disallowed>"
        raise AttachmentValidationError(
            f"Unsupported attachment file extension '{safe_ext_label}'"
        )

    return basename


def _guess_mime_maintype_subtype(filename: str) -> tuple[str, str]:
    """Guess MIME (maintype, subtype) safely from filename, defaulting to application/octet-stream."""
    guessed, _ = mimetypes.guess_type(filename)
    if guessed and "/" in guessed:
        maintype, subtype = guessed.split("/", 1)
        if maintype and subtype:
            return maintype, subtype
    return "application", "octet-stream"


def _strip_windows_extended_prefix(path_str: str) -> str:
    """Normalize Win32 extended-length `\\\\?\\` paths so commonpath comparisons never diverge."""
    if os.name == "nt":
        if path_str.startswith("\\\\?\\UNC\\"):
            return "\\\\" + path_str[8:]
        if path_str.startswith("\\\\?\\"):
            return path_str[4:]
    return path_str


def _canonical_realpath(path_str: str) -> str:
    """Resolve symlinks, NTFS junctions/reparse points, and 8.3 short names into a canonical path."""
    return _strip_windows_extended_prefix(os.path.realpath(path_str))


def _is_realpath_strictly_inside(target_real: str, allowed_roots: tuple[str, ...]) -> bool:
    """Return True iff target_real resides strictly inside at least one allowed_roots directory."""
    norm_target = os.path.normcase(_strip_windows_extended_prefix(target_real))
    for root_dir in allowed_roots:
        if not root_dir:
            continue
        norm_root = os.path.normcase(_canonical_realpath(root_dir))
        try:
            common = os.path.commonpath([norm_root, norm_target])
        except ValueError:
            continue
        if common == norm_root and norm_target != norm_root:
            return True
    return False


def store_unique_uploaded_attachment(
    file_storage: Any, *, upload_folder: str | None = None
) -> tuple[str, str]:
    """Validate and save an uploaded compose attachment under a collision-safe, readable Unicode name."""
    if file_storage is None or not getattr(file_storage, "filename", None):
        raise AttachmentValidationError("No file selected")

    display_name = validate_attachment_filename(file_storage.filename)
    max_file_bytes = config.MAX_ATTACHMENT_SIZE_BYTES

    stream = file_storage.stream
    payload = stream.read(max_file_bytes + 1)
    if len(payload) > max_file_bytes:
        raise AttachmentValidationError(
            f"Attachment '{display_name}' exceeds maximum file size of {_format_byte_limit(max_file_bytes)}"
        )

    target_folder = upload_folder or config.UPLOAD_FOLDER
    real_folder = _canonical_realpath(target_folder)
    os.makedirs(real_folder, exist_ok=True)

    for _ in range(5):
        token = uuid.uuid4().hex[:12]
        stored_name = f"compose_{token}__{display_name}"
        candidate_real = _canonical_realpath(os.path.join(real_folder, stored_name))
        if not _is_realpath_strictly_inside(candidate_real, (real_folder,)):
            raise AttachmentValidationError("Invalid attachment storage path")
        try:
            fd = os.open(
                candidate_real,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                0o600,
            )
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as out_file:
            out_file.write(payload)
        returned_path = os.path.join(target_folder, stored_name)
        return returned_path, display_name

    raise RuntimeError("Could not allocate a unique filename for uploaded attachment")


def prepare_stream_attachments(file_storages: list[Any]) -> list[PreparedAttachment]:
    """Validate multipart FileStorage attachments against count, extension, filename, and size caps."""
    active_files = [
        f
        for f in (file_storages or [])
        if f is not None and getattr(f, "filename", None) is not None and f.filename != ""
    ]
    max_count = config.MAX_ATTACHMENTS_COUNT
    if len(active_files) > max_count:
        raise AttachmentValidationError(
            f"Too many attachments (maximum {max_count} files allowed)"
        )

    max_file_bytes = config.MAX_ATTACHMENT_SIZE_BYTES
    max_total_bytes = config.MAX_TOTAL_ATTACHMENTS_BYTES
    total_bytes = 0
    prepared: list[PreparedAttachment] = []

    for file_obj in active_files:
        display_name = validate_attachment_filename(file_obj.filename)
        payload = file_obj.read(max_file_bytes + 1)
        if len(payload) > max_file_bytes:
            raise AttachmentValidationError(
                f"Attachment '{display_name}' exceeds maximum file size of {_format_byte_limit(max_file_bytes)}"
            )
        total_bytes += len(payload)
        if total_bytes > max_total_bytes:
            raise AttachmentValidationError(
                f"Total attachment size exceeds maximum limit of {_format_byte_limit(max_total_bytes)}"
            )
        maintype, subtype = _guess_mime_maintype_subtype(display_name)
        prepared.append(
            PreparedAttachment(
                filename=display_name,
                content=payload,
                maintype=maintype,
                subtype=subtype,
            )
        )

    return prepared


def prepare_path_attachments(
    file_paths: Any,
    *,
    allowed_roots: tuple[str, ...],
) -> list[PreparedAttachment]:
    """Resolve, open, and verify filesystem attachment paths with TOCTOU-hardened descriptor checks.

    Security guarantees:
        - Blocks Win32 device namespaces (`\\\\.\\`, `\\\\?\\`), Windows reserved device names,
          `../` traversal, POSIX symlinks, Windows NTFS junctions/reparse points, and 8.3 alias
          escapes via `_canonical_realpath()` + `os.path.commonpath()`.
        - Opens the descriptor with `O_RDONLY | O_NOFOLLOW` (where supported), verifies
          `stat.S_ISREG(fstat.st_mode)` on the open fd, and re-verifies post-open `realpath`
          containment + `os.path.samestat()` before reading from that exact descriptor.
        - Raises AttachmentNotFoundError (HTTP 400) if missing; never sends without the attachment.
    """
    if file_paths is None:
        return []
    if not isinstance(file_paths, list):
        raise AttachmentValidationError("Attachments must be a list of file paths")

    max_count = config.MAX_ATTACHMENTS_COUNT
    if len(file_paths) > max_count:
        raise AttachmentValidationError(
            f"Too many attachments (maximum {max_count} files allowed)"
        )

    max_file_bytes = config.MAX_ATTACHMENT_SIZE_BYTES
    max_total_bytes = config.MAX_TOTAL_ATTACHMENTS_BYTES
    total_bytes = 0
    prepared: list[PreparedAttachment] = []

    open_flags = (
        os.O_RDONLY
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )

    for raw_path in file_paths:
        if not isinstance(raw_path, str) or not raw_path.strip(" \t"):
            raise AttachmentValidationError("Invalid attachment path")
        reject_forbidden_header_chars(raw_path, field_name="Attachment path")

        trimmed_path = raw_path.strip(" \t")
        if trimmed_path.startswith(("\\\\.\\", "\\\\?\\", "//./", "//?/")):
            raise AttachmentValidationError("Invalid attachment path")

        target_real = _canonical_realpath(trimmed_path)
        if not _is_realpath_strictly_inside(target_real, allowed_roots):
            raise AttachmentValidationError(
                "Invalid attachment path: file must reside inside an allowed upload folder"
            )

        stored_basename = os.path.basename(target_real)
        # Validate basename early (blocks CON.pdf / NUL.pdf before os.open touches Win32 devices).
        if not os.path.exists(target_real):
            raise AttachmentNotFoundError("Requested attachment file was not found")
        if os.path.isdir(target_real):
            raise AttachmentNotFoundError("Requested attachment file was not found")

        display_name = validate_attachment_filename(
            extract_display_attachment_filename(stored_basename)
        )

        try:
            fd = os.open(target_real, open_flags)
        except FileNotFoundError as exc:
            raise AttachmentNotFoundError("Requested attachment file was not found") from exc
        except OSError as exc:
            raise AttachmentValidationError("Unable to access attachment file") from exc

        try:
            fd_stat = os.fstat(fd)
            if not stat.S_ISREG(fd_stat.st_mode):
                raise AttachmentNotFoundError("Requested attachment file was not found")

            # Re-verify canonical realpath containment and inode/device identity while fd is open
            # so a path swapped between pre-check and os.open cannot escape allowed_roots.
            post_open_real = _canonical_realpath(trimmed_path)
            if not _is_realpath_strictly_inside(post_open_real, allowed_roots):
                raise AttachmentValidationError(
                    "Invalid attachment path: file must reside inside an allowed upload folder"
                )
            try:
                path_stat = os.stat(post_open_real)
            except OSError as exc:
                raise AttachmentNotFoundError("Requested attachment file was not found") from exc
            if fd_stat.st_ino != 0 and path_stat.st_ino != 0 and not os.path.samestat(fd_stat, path_stat):
                raise AttachmentValidationError("Attachment file changed during validation")

            if fd_stat.st_size > max_file_bytes:
                raise AttachmentValidationError(
                    f"Attachment '{display_name}' exceeds maximum file size of {_format_byte_limit(max_file_bytes)}"
                )

            with os.fdopen(fd, "rb") as f:
                fd = -1  # Ownership transferred to context manager
                payload = f.read(max_file_bytes + 1)
        finally:
            if fd != -1:
                try:
                    os.close(fd)
                except OSError:
                    pass

        if len(payload) > max_file_bytes:
            raise AttachmentValidationError(
                f"Attachment '{display_name}' exceeds maximum file size of {_format_byte_limit(max_file_bytes)}"
            )

        total_bytes += len(payload)
        if total_bytes > max_total_bytes:
            raise AttachmentValidationError(
                f"Total attachment size exceeds maximum limit of {_format_byte_limit(max_total_bytes)}"
            )

        maintype, subtype = _guess_mime_maintype_subtype(display_name)
        prepared.append(
            PreparedAttachment(
                filename=display_name,
                content=payload,
                maintype=maintype,
                subtype=subtype,
            )
        )

    return prepared


def build_validated_email_message(
    *,
    sender_name: Any,
    sender_email: Any,
    recipient_email: Any,
    subject: Any,
    body: Any,
    attachments: list[PreparedAttachment] | None = None,
    require_non_empty_subject: bool = False,
    max_subject_length: int | None = None,
) -> tuple[EmailMessage, str, str]:
    """Validate all final header values and build an EmailMessage with email.policy.SMTP.

    Validates From, To, Subject, body NUL-safety, and attachment filenames immediately
    before constructing the MIME message, using EmailMessage(policy=email.policy.SMTP)
    for RFC 2047 header encoding, UTF-8 multiline body preservation, RFC 2231 Unicode
    attachment filenames, and policy-level header defect verification.

    Returns:
        Tuple of (email_message, validated_sender_email, validated_recipient_email).
    """
    formatted_from, clean_sender_email = build_validated_from_header(sender_name, sender_email)
    clean_to = validate_email_address(recipient_email, field_name="Recipient email")
    clean_subject = validate_subject_header(
        subject,
        require_non_empty=require_non_empty_subject,
        max_length=max_subject_length,
    )

    body_text = "" if body is None else str(body)
    if "\x00" in body_text:
        raise HeaderValidationError("Email body contains disallowed NUL characters")
    for ch in body_text:
        code = ord(ch)
        if (code < 0x20 and ch not in ("\t", "\n", "\r")) or code == 0x7F:
            raise HeaderValidationError("Email body contains disallowed control characters")
    max_body_bytes = int(config.MAX_EMAIL_BODY_BYTES)
    if len(body_text.encode("utf-8")) > max_body_bytes:
        raise HeaderValidationError(
            f"Email body exceeds maximum size of {_format_byte_limit(max_body_bytes)}"
        )

    msg = EmailMessage(policy=_SMTP_POLICY)
    msg["From"] = formatted_from
    msg["To"] = clean_to
    msg["Subject"] = clean_subject
    msg.set_content(body_text, subtype="plain", charset="utf-8")

    for att in attachments or []:
        safe_filename = validate_attachment_filename(att.filename)
        msg.add_attachment(
            att.content,
            maintype=att.maintype,
            subtype=att.subtype,
            filename=safe_filename,
        )

    if msg.defects:
        raise HeaderValidationError("Constructed MIME message failed RFC policy validation")

    return msg, clean_sender_email, clean_to
