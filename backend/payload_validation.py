"""Centralized request size, Content-Type, JSON structure, and schema validation helpers.

Enforces a uniform validation order across all state-changing `/api/*` endpoints BEFORE
acquiring `STORAGE_LOCK`, `TEMPLATE_LOCK`, or performing expensive parsing/network I/O:
    1. Host, Origin/Referer, and CSRF token (`backend/security.py:_enforce_local_api_security`)
    2. Bounded per-endpoint request byte stream reading (`HTTP 413` on overflow, independent of
       `Content-Length` so chunked or headerless streams cannot exhaust memory)
    3. Media-type (`Content-Type`) check (`HTTP 415` on unsupported media types)
    4. Strict RFC 8259 JSON parsing (rejecting `NaN`, `Infinity`, `-Infinity`, deep nesting, and
       absurdly large integers)
    5. Reusable schema/type validators (`require_json_object`, `bounded_string`, `bounded_int`,
       `bounded_bool`, `bounded_list`, `bounded_enum`) returning safe, non-echoing `HTTP 400`
       messages (`{"error": "..."}`).
"""

from __future__ import annotations

import io
import json
from typing import Any, Collection, Iterable

from flask import Request, jsonify
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.formparser import FormDataParser

from backend import config
from backend.email_security import HeaderValidationError, reject_forbidden_header_chars


class PayloadValidationError(ValueError):
    """Raised when a request fails size (413), media-type (415), JSON, or schema (400) validation."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = int(status_code)


def payload_error_response(exc: PayloadValidationError):
    """Convert a PayloadValidationError into MAIL-CO's standard `{"error": ...}` JSON response."""
    return jsonify({"error": exc.message}), exc.status_code


def _format_limit_label(num_bytes: int) -> str:
    """Format a byte limit into a concise human-readable B / KB / MB string."""
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        kb = num_bytes / 1024
        return f"{int(kb)} KB" if kb.is_integer() else f"{kb:.1f} KB"
    mb = num_bytes / (1024 * 1024)
    return f"{int(mb)} MB" if mb.is_integer() else f"{mb:.1f} MB"


def read_bounded_request_bytes(
    req: Request,
    *,
    max_bytes: int,
    payload_label: str = "Request body",
) -> bytes:
    """Read at most `max_bytes` from `req` regardless of `Content-Length` or chunked framing.

    Why we read from `wsgi.input` with an explicit byte budget instead of `req.get_data()`:
        1. `req.get_data()` reads until `app.config["MAX_CONTENT_LENGTH"]` (16 MB) before a route
           can enforce a tighter per-endpoint budget (e.g., 16 KB, 128 KB, or 5 MB).
        2. When `Content-Length` is omitted and `wsgi.input_terminated` is not set by a caller or
           test harness, Werkzeug's `req.stream` falls back to an empty `BytesIO()`, hiding
           headerless/chunked bodies unless read boundedly from `wsgi.input`.
    """
    limit = max(0, int(max_bytes))
    declared_length = req.content_length
    if declared_length is not None and declared_length > limit:
        raise PayloadValidationError(
            f"{payload_label} exceeds maximum allowed size of {_format_limit_label(limit)}.",
            status_code=413,
        )

    cached = getattr(req, "_cached_data", None)
    if isinstance(cached, (bytes, bytearray)):
        if len(cached) > limit:
            raise PayloadValidationError(
                f"{payload_label} exceeds maximum allowed size of {_format_limit_label(limit)}.",
                status_code=413,
            )
        return bytes(cached)

    environ = req.environ
    raw_stream = environ.get("wsgi.input")
    if raw_stream is None:
        return b""

    is_terminated = bool(environ.get("wsgi.input_terminated"))
    # Never read past declared Content-Length on keep-alive sockets when Content-Length is present.
    read_budget = (
        min(declared_length, limit + 1)
        if (declared_length is not None and not is_terminated)
        else (limit + 1)
    )

    chunks: list[bytes] = []
    total_read = 0
    chunk_size = 64 * 1024

    try:
        while total_read < read_budget:
            to_read = min(chunk_size, read_budget - total_read)
            piece = raw_stream.read(to_read)
            if not piece:
                break
            chunks.append(piece)
            total_read += len(piece)
            if total_read > limit:
                raise PayloadValidationError(
                    f"{payload_label} exceeds maximum allowed size of {_format_limit_label(limit)}.",
                    status_code=413,
                )
    except RequestEntityTooLarge as exc:
        raise PayloadValidationError(
            f"{payload_label} exceeds maximum allowed size of {_format_limit_label(limit)}.",
            status_code=413,
        ) from exc

    data = b"".join(chunks)
    if len(data) > limit:
        raise PayloadValidationError(
            f"{payload_label} exceeds maximum allowed size of {_format_limit_label(limit)}.",
            status_code=413,
        )
    return data


def enforce_no_unexpected_body(req: Request, *, max_bytes: int | None = None) -> None:
    """Ensure bodyless action/DELETE endpoints cannot be flooded with large payloads."""
    cap = int(config.MAX_SMALL_JSON_BYTES if max_bytes is None else max_bytes)
    read_bounded_request_bytes(req, max_bytes=cap, payload_label="Request body")


def parse_bounded_multipart(
    req: Request,
    *,
    max_request_bytes: int,
    max_part_bytes: int | None = None,
    max_parts: int = 16,
    in_memory_only: bool = False,
    payload_label: str = "Upload payload",
) -> tuple[Any, Any]:
    """Validate `multipart/form-data`, enforce bounded stream reading, and parse form + files.

    When `in_memory_only=True`, supplies an explicit `io.BytesIO` `stream_factory` instead of
    Werkzeug's default `SpooledTemporaryFile(max_size=500 KB)`, guaranteeing that uploaded bytes
    never spill to disk in `/tmp` or `%TEMP%`.
    """
    # Check declared Content-Length BEFORE Content-Type only when clearly oversized, or check
    # Content-Type after size per the required order: origin/token -> request size -> content type.
    raw_body = read_bounded_request_bytes(
        req,
        max_bytes=max_request_bytes,
        payload_label=payload_label,
    )

    if req.mimetype != "multipart/form-data":
        raise PayloadValidationError(
            "Unsupported Content-Type. Expected 'multipart/form-data'.",
            status_code=415,
        )

    boundary = (req.mimetype_params or {}).get("boundary", "")
    if not boundary:
        raise PayloadValidationError("Invalid multipart/form-data request: missing boundary.", 400)

    part_cap = int(max_request_bytes if max_part_bytes is None else max_part_bytes)

    class _BoundedBytesIO(io.BytesIO):
        def write(self, b: Any) -> int:
            written = super().write(b)
            if self.tell() > part_cap:
                raise RequestEntityTooLarge()
            return written

    def _in_memory_stream_factory(
        total_content_length: int | None = None,
        content_type: str | None = None,
        filename: str | None = None,
        content_length: int | None = None,
    ) -> io.BytesIO:
        return _BoundedBytesIO()

    stream_factory = _in_memory_stream_factory if in_memory_only else None

    parser = FormDataParser(
        stream_factory=stream_factory,
        max_form_memory_size=min(max_request_bytes, 256 * 1024),
        max_content_length=max_request_bytes,
        max_form_parts=max_parts,
        silent=False,
    )
    try:
        _, form, files = parser.parse(
            io.BytesIO(raw_body),
            req.mimetype,
            len(raw_body),
            req.mimetype_params,
        )
    except RequestEntityTooLarge as exc:
        limit_for_msg = part_cap if part_cap < max_request_bytes else max_request_bytes
        raise PayloadValidationError(
            f"{payload_label} exceeds maximum allowed size of {_format_limit_label(limit_for_msg)}.",
            status_code=413,
        ) from exc
    except ValueError as exc:
        raise PayloadValidationError("Malformed multipart/form-data upload payload.", 400) from exc

    return form, files


def _precheck_json_structural_depth(text: str, *, max_depth: int) -> None:
    """Iteratively reject deeply nested JSON brackets/braces BEFORE invoking C/Python `json.loads`.

    Prevents parser stack/recursion exhaustion on inputs like `'[' * 100000` while accurately
    ignoring `{`, `}`, `[`, `]` inside JSON string literals and `\\` escape sequences.
    """
    depth = 0
    in_string = False
    escaped = False
    hard_cap = max(1, int(max_depth)) + 1

    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue

        if ch == '"':
            in_string = True
        elif ch in ("{", "["):
            depth += 1
            if depth > hard_cap:
                raise PayloadValidationError(
                    f"JSON payload exceeds maximum nesting depth of {max_depth}.",
                    status_code=400,
                )
        elif ch in ("}", "]"):
            if depth > 0:
                depth -= 1


def _build_dict_rejecting_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """`json.loads` `object_pairs_hook` rejecting duplicate object keys to prevent key smuggling."""
    obj: dict[str, Any] = {}
    for k, v in pairs:
        if not isinstance(k, str) or len(k) > 256:
            raise PayloadValidationError("Invalid JSON object key.", status_code=400)
        if k in obj:
            raise PayloadValidationError(
                "Invalid JSON payload: duplicate object keys are not permitted.",
                status_code=400,
            )
        obj[k] = v
    return obj


def _validate_json_tree(
    node: Any,
    *,
    max_depth: int,
    max_int_abs: int,
) -> None:
    """Iteratively enforce nesting depth and integer magnitude limits on decoded JSON values."""
    stack: list[tuple[Any, int]] = [(node, 0)]
    while stack:
        current, depth = stack.pop()
        if depth > max_depth:
            raise PayloadValidationError(
                f"JSON payload exceeds maximum nesting depth of {max_depth}.",
                status_code=400,
            )
        if isinstance(current, int) and not isinstance(current, bool):
            if abs(current) > max_int_abs:
                raise PayloadValidationError(
                    "JSON integer value exceeds safe numeric bounds.",
                    status_code=400,
                )
            continue
        if isinstance(current, dict):
            next_depth = depth + 1
            for k, v in current.items():
                if not isinstance(k, str) or len(k) > 256:
                    raise PayloadValidationError("Invalid JSON object key.", status_code=400)
                stack.append((v, next_depth))
            continue
        if isinstance(current, list):
            next_depth = depth + 1
            for item in current:
                stack.append((item, next_depth))


def _reject_non_finite_json_constant(token: str) -> Any:
    """Reject Python's non-standard NaN / Infinity / -Infinity JSON extensions."""
    raise PayloadValidationError(
        "Invalid JSON payload: NaN and Infinity are not permitted.",
        status_code=400,
    )


def require_json_object(
    req: Request,
    *,
    max_bytes: int,
    allow_empty_body: bool = False,
    allowed_keys: Collection[str] | None = None,
    max_depth: int | None = None,
) -> dict[str, Any]:
    """Enforce request size -> `application/json` Content-Type -> strict JSON object parse."""
    raw_bytes = read_bounded_request_bytes(
        req,
        max_bytes=max_bytes,
        payload_label="JSON request body",
    )

    stripped = raw_bytes.strip()
    if not stripped:
        if allow_empty_body:
            return {}
        if req.mimetype != "application/json":
            raise PayloadValidationError(
                "Unsupported Content-Type. Expected 'application/json'.",
                status_code=415,
            )
        raise PayloadValidationError("Invalid JSON request body: expected a JSON object.", 400)

    if req.mimetype != "application/json":
        raise PayloadValidationError(
            "Unsupported Content-Type. Expected 'application/json'.",
            status_code=415,
        )

    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PayloadValidationError("Request body must be valid UTF-8 JSON.", 400) from exc

    effective_depth = int(config.MAX_JSON_DEPTH if max_depth is None else max_depth)
    _precheck_json_structural_depth(text, max_depth=effective_depth)

    try:
        parsed = json.loads(
            text,
            parse_constant=_reject_non_finite_json_constant,
            object_pairs_hook=_build_dict_rejecting_duplicate_keys,
        )
    except PayloadValidationError:
        raise
    except (json.JSONDecodeError, RecursionError, ValueError) as exc:
        raise PayloadValidationError("Malformed JSON request body.", 400) from exc

    if not isinstance(parsed, dict):
        raise PayloadValidationError("Invalid JSON request body: expected a JSON object.", 400)

    _validate_json_tree(
        parsed,
        max_depth=effective_depth,
        max_int_abs=int(config.MAX_JSON_INT_ABS),
    )

    if allowed_keys is not None:
        allowed_set = set(allowed_keys)
        unknown = [k for k in parsed.keys() if k not in allowed_set]
        if unknown:
            raise PayloadValidationError("Request body contains unexpected fields.", 400)

    return parsed


def bounded_string(
    value: Any,
    *,
    field_name: str,
    max_chars: int | None = None,
    max_bytes: int | None = None,
    allow_empty: bool = False,
    multiline: bool = False,
    strip_horizontal_whitespace: bool = True,
) -> str:
    """Validate string type, control-character rules, and character / UTF-8 byte bounds.

    Control-character policy:
        - Single-line fields (`multiline=False`): Rejects CR (`\\r`), LF (`\\n`), NUL (`\\x00`),
          C0/C1 control chars (except horizontal tab `\\t`), DEL (`0x7F`), and Unicode line
          separators (`U+0085`, `U+2028`, `U+2029`) BEFORE trimming horizontal whitespace,
          preserving Step 1.1's anti-injection guarantee (never silently stripping line breaks).
        - Multiline fields (`multiline=True`, e.g., email bodies and Jinja2 templates): Permits
          `\\n`, `\\r`, and `\\t`, while rejecting NUL (`\\x00`) and unsafe C0/DEL control bytes.
    """
    if value is None:
        if allow_empty:
            return ""
        raise PayloadValidationError(f"{field_name} is required.", 400)
    if not isinstance(value, str):
        raise PayloadValidationError(f"{field_name} must be a string.", 400)

    if not multiline:
        try:
            reject_forbidden_header_chars(value, field_name=field_name)
        except HeaderValidationError as exc:
            raise PayloadValidationError(str(exc), 400) from exc
    else:
        for ch in value:
            code = ord(ch)
            if ch == "\x00":
                raise PayloadValidationError(
                    f"{field_name} contains disallowed NUL characters.", 400
                )
            if (code < 0x20 and ch not in ("\t", "\n", "\r")) or code == 0x7F:
                raise PayloadValidationError(
                    f"{field_name} contains disallowed control characters.", 400
                )

    cleaned = value.strip(" \t") if (strip_horizontal_whitespace and not multiline) else value
    if not allow_empty and (not cleaned or cleaned.strip() == ""):
        raise PayloadValidationError(f"{field_name} is required.", 400)

    if max_chars is not None and len(cleaned) > max_chars:
        raise PayloadValidationError(
            f"{field_name} exceeds maximum length of {max_chars} characters.",
            status_code=400,
        )

    if max_bytes is not None:
        utf8_len = len(cleaned.encode("utf-8"))
        if utf8_len > max_bytes:
            raise PayloadValidationError(
                f"{field_name} exceeds maximum size of {_format_limit_label(max_bytes)} ({max_bytes} UTF-8 bytes).",
                status_code=400,
            )

    return cleaned


def bounded_int(
    value: Any,
    *,
    field_name: str,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    """Validate an integer field, explicitly rejecting booleans (`isinstance(True, int)` in Python)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise PayloadValidationError(f"{field_name} must be an integer.", 400)
    if abs(value) > int(config.MAX_JSON_INT_ABS):
        raise PayloadValidationError(f"{field_name} exceeds safe integer bounds.", 400)
    if min_value is not None and value < min_value:
        raise PayloadValidationError(f"{field_name} must be at least {min_value}.", 400)
    if max_value is not None and value > max_value:
        raise PayloadValidationError(f"{field_name} must be at most {max_value}.", 400)
    return value


def bounded_bool(value: Any, *, field_name: str, default: bool | None = None) -> bool:
    """Validate a strict JSON boolean field (rejecting strings, integers, or objects)."""
    if value is None and default is not None:
        return default
    if not isinstance(value, bool):
        raise PayloadValidationError(f"{field_name} must be a boolean.", 400)
    return value


def bounded_list(
    value: Any,
    *,
    field_name: str,
    min_items: int = 0,
    max_items: int,
) -> list[Any]:
    """Validate that value is a JSON array within `[min_items, max_items]`."""
    if not isinstance(value, list):
        raise PayloadValidationError(f"{field_name} must be a list.", 400)
    if len(value) < min_items:
        raise PayloadValidationError(
            f"{field_name} requires at least {min_items} item(s).", 400
        )
    if len(value) > max_items:
        raise PayloadValidationError(
            f"{field_name} exceeds maximum limit of {max_items} items.",
            status_code=400,
        )
    return value


def bounded_enum(
    value: Any,
    *,
    field_name: str,
    allowed_values: Iterable[Any],
) -> Any:
    """Validate that value belongs to a fixed set of allowed discrete values (bool-safe)."""
    allowed = tuple(allowed_values)
    for candidate in allowed:
        if type(candidate) is type(value) and candidate == value:
            return value
    raise PayloadValidationError(f"{field_name} has an unsupported value.", 400)
