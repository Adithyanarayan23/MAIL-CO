"""Recipient normalization and hardened in-memory CSV / XLSX spreadsheet parsing.

Provides:
    - `_normalize_recipient_entry` & `_normalize_recipients_list`: header alias mapping,
      per-field length & header-injection validation, and case-insensitive deduplication with
      non-destructive metadata backfilling.
    - `parse_recipient_spreadsheet_bytes`: ephemeral `BytesIO` parser for `.csv` and `.xlsx`
      uploads (zero disk writes, zip-bomb & OOXML verification, streaming row/column/cell caps,
      and campaign-limit guidance when valid recipients exceed `MAX_CAMPAIGN_RECIPIENTS`).
"""

from __future__ import annotations

import csv
import io
import os
import re
import zipfile
from dataclasses import dataclass
from typing import Any

from openpyxl import load_workbook
from openpyxl.worksheet._reader import WorkSheetParser

from backend import config
from backend.email_security import (
    HeaderValidationError,
    reject_forbidden_header_chars,
    validate_email_address,
    validate_header_text,
)
from backend.helpers import (
    _clean_cell_value,
    _normalize_header,
)


class RecipientUploadValidationError(ValueError):
    """Raised when an uploaded recipient file fails type, archive, or spreadsheet bounds checks."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = int(status_code)


@dataclass(frozen=True)
class ParsedRecipientUpload:
    """Structured result of parsing an uploaded recipient `.csv` or `.xlsx` file in memory."""

    recipients: list[dict[str, str]]
    total_rows: int
    valid_rows: int
    invalid_rows: int
    duplicate_rows: int
    blank_rows_skipped: int
    exceeds_campaign_limit: bool
    campaign_recipient_limit: int
    warning: str | None


# Binary magic signatures rejected when disguised as `.csv` (and checked on `.xlsx`).
_ZIP_LOCAL_SIGNATURES = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
_OLE2_LEGACY_XLS_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_PDF_SIGNATURE = b"%PDF-"


def _normalize_recipient_entry(
    entry: Any,
    *,
    strict_email: bool = False,
    enforce_length_limits: bool = True,
) -> dict[str, str] | None:
    """Normalize a raw dict row or plain email string into canonical recipient fields.

    Canonical output keys: 'email', 'name', 'company', 'position', 'industry', 'location'.
    Combines 'first name' + 'last name' automatically when a single full-name column is absent.

    Security & Payload Bounds:
        - Always raises HeaderValidationError if any email or metadata field contains CR/LF,
          NUL, or forbidden control characters (never silently strips line breaks).
        - Enforces per-field maximum lengths (`email <= 254`, `name/company/position/location <= 200`,
          `industry <= 100`) on new uploads and campaign creation (`enforce_length_limits=True`),
          while allowing pre-existing persisted campaigns (`enforce_length_limits=False`) up to
          `config.MAX_LEGACY_RECIPIENT_FIELD_CHARS` so legacy saved campaigns remain sendable.
        - When `strict_email=True`, raises HeaderValidationError on malformed email addresses or
          non-string dict values; when `strict_email=False` (spreadsheet rows), skips rows whose
          email cell is blank or non-email while still failing closed on control-char or length abuse.
    """
    legacy_cap = int(config.MAX_LEGACY_RECIPIENT_FIELD_CHARS)
    max_field_len = int(config.MAX_RECIPIENT_FIELD_CHARS) if enforce_length_limits else legacy_cap
    max_industry_len = (
        int(config.MAX_RECIPIENT_INDUSTRY_CHARS) if enforce_length_limits else legacy_cap
    )
    max_cell_len = max(int(config.MAX_SPREADSHEET_CELL_CHARS), max_field_len)

    if isinstance(entry, dict):
        if len(entry) > int(config.MAX_SPREADSHEET_COLUMNS):
            raise HeaderValidationError(
                f"Recipient entry exceeds maximum of {config.MAX_SPREADSHEET_COLUMNS} fields"
            )
        normalized_map: dict[str, str] = {}
        for k, v in entry.items():
            if not isinstance(k, str):
                if strict_email:
                    raise HeaderValidationError("Recipient field names must be strings")
            norm_k = _normalize_header(k)
            if len(norm_k) > 128:
                raise HeaderValidationError("Recipient field name exceeds maximum length")

            if strict_email and v is not None and not isinstance(v, str):
                raise HeaderValidationError(
                    f"Recipient field '{norm_k or 'value'}' must be a string"
                )

            # Inspect raw strings BEFORE trimming so leading/trailing CR/LF are rejected, not stripped.
            if isinstance(v, str) and v:
                reject_forbidden_header_chars(
                    v,
                    field_name=f"Recipient field '{norm_k or 'value'}'",
                )

            cleaned_v = _clean_cell_value(v)
            if cleaned_v:
                reject_forbidden_header_chars(
                    cleaned_v,
                    field_name=f"Recipient field '{norm_k or 'value'}'",
                )
                if len(cleaned_v) > max_cell_len:
                    raise HeaderValidationError(
                        f"Recipient field '{norm_k or 'value'}' exceeds maximum cell length"
                    )
            if norm_k and cleaned_v and norm_k not in normalized_map:
                normalized_map[norm_k] = cleaned_v

        if not normalized_map:
            if strict_email:
                raise HeaderValidationError("Recipient email is required")
            return None

        def pick(field: str) -> str:
            for alias in config.RECIPIENT_HEADER_ALIASES[field]:
                if normalized_map.get(alias):
                    return normalized_map[alias]
            return ""

        raw_email = pick("email")
        if not raw_email:
            if strict_email:
                raise HeaderValidationError("Recipient email is required")
            return None

        try:
            email_addr = validate_email_address(raw_email, field_name="Recipient email")
        except HeaderValidationError:
            if strict_email:
                raise
            return None

        name_val = pick("name")
        if not name_val:
            first = normalized_map.get("first name", "")
            last = normalized_map.get("last name", "")
            name_val = " ".join(part for part in (first, last) if part)

        return {
            "email": email_addr,
            "name": validate_header_text(
                name_val, field_name="Recipient name", max_length=max_field_len
            ),
            "company": validate_header_text(
                pick("company"), field_name="Recipient company", max_length=max_field_len
            ),
            "position": validate_header_text(
                pick("position"), field_name="Recipient position", max_length=max_field_len
            ),
            "industry": validate_header_text(
                pick("industry"), field_name="Recipient industry", max_length=max_industry_len
            ),
            "location": validate_header_text(
                pick("location"), field_name="Recipient location", max_length=max_field_len
            ),
        }

    if isinstance(entry, str):
        reject_forbidden_header_chars(entry, field_name="Recipient email")
        email_candidate = _clean_cell_value(entry)
        if not email_candidate:
            if strict_email:
                raise HeaderValidationError("Recipient email is required")
            return None
        try:
            email_addr = validate_email_address(email_candidate, field_name="Recipient email")
        except HeaderValidationError:
            if strict_email:
                raise
            return None
        return {
            "email": email_addr,
            "name": "",
            "company": "",
            "position": "",
            "industry": "",
            "location": "",
        }

    if strict_email:
        raise HeaderValidationError("Invalid recipient entry format")
    return None


def _normalize_recipients_list(
    raw_recipients: Any,
    *,
    strict_email: bool = False,
) -> list[dict[str, str]]:
    """Normalize and case-insensitively deduplicate recipients while backfilling blank fields.

    Why non-destructive backfilling is used:
        When a user enters a manual email line and later uploads a CSV containing rich metadata
        for that same address (or vice versa), backfilling empty fields preserves first-seen
        ordering without losing company/role personalization data.
    """
    if not isinstance(raw_recipients, list):
        if strict_email:
            raise HeaderValidationError("Recipients must be a list")
        return []

    by_email: dict[str, dict[str, str]] = {}
    ordered_keys: list[str] = []
    for item in raw_recipients:
        if (
            isinstance(item, str)
            and not item.strip(" \t")
            and "\r" not in item
            and "\n" not in item
            and "\x00" not in item
        ):
            continue
        parsed = _normalize_recipient_entry(item, strict_email=strict_email)
        if not parsed:
            continue
        key = parsed["email"].lower()
        if key not in by_email:
            by_email[key] = parsed
            ordered_keys.append(key)
        else:
            existing = by_email[key]
            for field in ("name", "company", "position", "industry", "location"):
                if not existing[field] and parsed[field]:
                    existing[field] = parsed[field]

    return [by_email[k] for k in ordered_keys]


def _classify_recipient_extension(
    raw_filename: str | None,
    payload: bytes | bytearray | None = None,
) -> str:
    """Validate uploaded filename extension (`.csv` or `.xlsx` ONLY; `.xls` explicitly rejected)."""
    if not isinstance(raw_filename, str) or not raw_filename.strip():
        raise RecipientUploadValidationError("No file selected", 400)
    if any(ch in raw_filename for ch in ("\r", "\n", "\x00")):
        raise RecipientUploadValidationError("Invalid upload filename.", 400)

    basename = raw_filename.replace("\\", "/").split("/")[-1].strip()
    _, ext = os.path.splitext(basename)
    ext_lower = ext.lower()
    if ext_lower == ".xls":
        if isinstance(payload, (bytes, bytearray)) and bytes(payload[:4]).startswith(
            _ZIP_LOCAL_SIGNATURES
        ):
            raise RecipientUploadValidationError(
                "This file appears to be an Excel .xlsx workbook saved with a .xls extension. "
                "Please rename it to .xlsx and re-upload.",
                400,
            )
        raise RecipientUploadValidationError(
            "Legacy .xls binary spreadsheets are not supported. Please save as .xlsx or .csv.",
            400,
        )
    if ext_lower not in (".csv", ".xlsx"):
        raise RecipientUploadValidationError(
            "Unsupported file type. Use CSV (.csv) or Excel (.xlsx) files.",
            400,
        )
    return ext_lower


def _decode_csv_bytes(payload: bytes) -> str:
    """Verify CSV payload is text (no binary signatures / NUL bytes) and decode preserving UTF-8 BOM."""
    if payload.startswith(_ZIP_LOCAL_SIGNATURES):
        raise RecipientUploadValidationError(
            "File content is a ZIP/Excel archive but has a .csv extension. Upload it as .xlsx.",
            400,
        )
    if payload.startswith(_OLE2_LEGACY_XLS_SIGNATURE):
        raise RecipientUploadValidationError(
            "Legacy .xls binary spreadsheet detected. Please save as .xlsx or .csv.",
            400,
        )
    if payload.startswith(_PDF_SIGNATURE):
        raise RecipientUploadValidationError(
            "PDF content cannot be uploaded as a recipient CSV file.",
            400,
        )
    # Reject UTF-16 BOMs or embedded NUL bytes (binary data disguised as .csv).
    if b"\x00" in payload:
        raise RecipientUploadValidationError(
            "Invalid CSV file: binary or NUL bytes detected. Save the file as UTF-8 CSV.",
            400,
        )

    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return payload.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise RecipientUploadValidationError("Unable to decode CSV text encoding.", 400)


def _make_unique_headers(header_cells: list[str], max_cols: int) -> list[str]:
    """Deduplicate raw header labels (matching pandas' `col`, `col.1` convention) up to max_cols."""
    if len(header_cells) > max_cols:
        raise RecipientUploadValidationError(
            f"Spreadsheet exceeds maximum of {max_cols} columns.",
            400,
        )
    max_cell_chars = int(config.MAX_SPREADSHEET_CELL_CHARS)
    seen_counts: dict[str, int] = {}
    headers: list[str] = []
    for idx, raw_col in enumerate(header_cells):
        if len(raw_col) > max_cell_chars:
            raise RecipientUploadValidationError(
                f"Header cell exceeds maximum length of {max_cell_chars} characters.",
                400,
            )
        cleaned = raw_col.strip()
        base = cleaned if cleaned else f"unnamed_{idx}"
        count = seen_counts.get(base, 0)
        seen_counts[base] = count + 1
        headers.append(base if count == 0 else f"{base}.{count}")
    return headers


def _parse_csv_rows_streaming(
    payload: bytes,
) -> tuple[list[dict[str, str]], int, int]:
    """Stream-parse CSV bytes in memory enforcing column, cell, and 5,000 non-blank data row limits.

    Blank-row policy:
        Rows where every cell is empty or horizontal whitespace (`' '` / `'\\t'`) without control
        characters are skipped as blank visual spacer rows and do NOT count toward the 5,000 data
        row cap (though an upper guard of `MAX_RECIPIENT_UPLOAD_ROWS * 5 + 100` physical lines
        prevents infinite blank-line abuse).
    """
    text = _decode_csv_bytes(payload)
    if not text.strip():
        raise RecipientUploadValidationError("Uploaded CSV file contains no data.", 400)

    max_rows = int(config.MAX_RECIPIENT_UPLOAD_ROWS)
    max_cols = int(config.MAX_SPREADSHEET_COLUMNS)
    max_cell_chars = int(config.MAX_SPREADSHEET_CELL_CHARS)
    max_physical_rows = max_rows * 5 + 100

    # Enforce per-field character cap in Python's C csv tokenizer without mutating global limit permanently.
    prev_limit = csv.field_size_limit()
    target_field_limit = max(max_cell_chars * 4, 16_384)

    # newline="" preserves embedded CR/LF inside quoted CSV cells so Step 1.1 header checks catch them!
    sio = io.StringIO(text, newline="")
    reader = csv.reader(sio)

    rows_out: list[dict[str, str]] = []
    data_row_count = 0
    blank_rows_skipped = 0
    physical_rows = 0
    headers: list[str] | None = None

    try:
        csv.field_size_limit(target_field_limit)
        for raw_fields in reader:
            physical_rows += 1
            if physical_rows > max_physical_rows:
                raise RecipientUploadValidationError(
                    f"CSV file exceeds maximum allowed row count ({max_rows} data rows).",
                    400,
                )
            if len(raw_fields) > max_cols:
                raise RecipientUploadValidationError(
                    f"CSV file exceeds maximum of {max_cols} columns.",
                    400,
                )
            for cell in raw_fields:
                if len(cell) > max_cell_chars:
                    raise RecipientUploadValidationError(
                        f"CSV cell exceeds maximum length of {max_cell_chars} characters.",
                        400,
                    )

            is_blank_row = all(
                (not c.strip(" \t")) and ("\r" not in c) and ("\n" not in c) and ("\x00" not in c)
                for c in raw_fields
            )

            if headers is None:
                if is_blank_row:
                    blank_rows_skipped += 1
                    continue
                headers = _make_unique_headers(raw_fields, max_cols)
                continue

            if is_blank_row:
                blank_rows_skipped += 1
                continue

            data_row_count += 1
            if data_row_count > max_rows:
                raise RecipientUploadValidationError(
                    f"Recipient upload exceeds maximum of {max_rows} data rows (header excluded).",
                    400,
                )

            row_dict: dict[str, str] = {}
            for col_idx, cell_val in enumerate(raw_fields):
                col_name = headers[col_idx] if col_idx < len(headers) else f"extra_{col_idx}"
                row_dict[col_name] = cell_val
            rows_out.append(row_dict)
    except RecipientUploadValidationError:
        raise
    except csv.Error as exc:
        if "field larger than field limit" in str(exc).lower():
            raise RecipientUploadValidationError(
                f"CSV cell exceeds maximum length of {max_cell_chars} characters.",
                400,
            ) from exc
        raise RecipientUploadValidationError(
            "Malformed CSV file structure. Verify delimiter and quoting.",
            400,
        ) from exc
    finally:
        try:
            csv.field_size_limit(prev_limit)
        except (TypeError, ValueError, OverflowError):
            pass

    if headers is None:
        raise RecipientUploadValidationError("Uploaded CSV file contains no header row.", 400)

    return rows_out, data_row_count, blank_rows_skipped


_XML_CELL_TAG_RE = re.compile(rb"<(?:[A-Za-z0-9_]+:)?c(?=[\s/>])")
_XML_SHARED_STRING_TAG_RE = re.compile(rb"<(?:[A-Za-z0-9_]+:)?si(?=[\s/>])")


def _inspect_xlsx_zip_archive(payload: bytes) -> None:
    """Verify OOXML ZIP container integrity, actual decompressed byte bounds, DTD/entity bans,
    and XML cell/shared-string bounds BEFORE `openpyxl` / `ElementTree` parses any XML.

    Why streaming decompression is required instead of trusting `ZipInfo.file_size` alone:
        ZIP central-directory and local-file `uncompressed_size` headers are attacker-controlled
        32-bit integers that can be forged (or wrapped modulo 2^32) to report tiny sizes while the
        DEFLATE stream actually expands to tens of megabytes or millions of XML elements.
    """
    if payload.startswith(_OLE2_LEGACY_XLS_SIGNATURE):
        raise RecipientUploadValidationError(
            "Legacy .xls binary spreadsheet detected. Please save as .xlsx or .csv.",
            400,
        )
    if not payload.startswith(_ZIP_LOCAL_SIGNATURES):
        raise RecipientUploadValidationError(
            "Invalid .xlsx file: expected an Excel OpenXML workbook (file is not a valid ZIP archive).",
            400,
        )

    max_members = int(config.MAX_XLSX_ZIP_MEMBERS)
    max_uncompressed = int(config.MAX_XLSX_UNCOMPRESSED_BYTES)
    max_ratio = float(config.MAX_XLSX_COMPRESSION_RATIO)
    max_total_cells = int(config.MAX_XLSX_TOTAL_CELLS)
    max_shared_strings = int(config.MAX_XLSX_SHARED_STRINGS)
    chunk_size = 64 * 1024

    try:
        with zipfile.ZipFile(io.BytesIO(payload), mode="r") as zf:
            infos = zf.infolist()
            if not infos:
                raise RecipientUploadValidationError("Invalid .xlsx archive: archive is empty.", 400)
            if len(infos) > max_members:
                raise RecipientUploadValidationError(
                    f"Excel workbook contains too many internal archive entries (maximum {max_members}).",
                    400,
                )

            total_declared_uncompressed = 0
            total_actual_uncompressed = 0
            total_cell_tags = 0
            total_shared_string_tags = 0
            member_names: set[str] = set()

            for info in infos:
                norm_name = info.filename.replace("\\", "/").lstrip("/")
                if ".." in norm_name.split("/"):
                    raise RecipientUploadValidationError("Invalid .xlsx archive member path.", 400)
                member_names.add(norm_name)

                if info.file_size < 0 or info.compress_size < 0:
                    raise RecipientUploadValidationError("Corrupted .xlsx archive headers.", 400)

                total_declared_uncompressed += info.file_size
                if total_declared_uncompressed > max_uncompressed:
                    raise RecipientUploadValidationError(
                        "Excel workbook uncompressed content exceeds maximum allowed size (25 MB).",
                        400,
                    )

                if info.file_size > 65_536:
                    comp_bytes = max(1, info.compress_size)
                    if (info.file_size / comp_bytes) > max_ratio:
                        raise RecipientUploadValidationError(
                            "Excel workbook rejected due to excessive archive compression ratio.",
                            400,
                        )

                is_xml_part = norm_name.lower().endswith((".xml", ".rels"))
                is_worksheet_xml = "/worksheets/" in f"/{norm_name.lower()}" and is_xml_part
                is_shared_strings_xml = norm_name.lower().endswith("sharedstrings.xml")

                # Stream actual decompressed bytes without relying on declared `info.file_size`.
                # Note: `ZipExtFile` enforces `self._left = zinfo.file_size` and raises `BadZipFile`
                # or truncates when headers are forged unless we also inspect the underlying raw
                # deflate/stored stream when `info.compress_type == ZIP_DEFLATED`!
                entry_actual_bytes = 0
                comp_bytes = max(1, info.compress_size)
                tail = b""

                with zf.open(info, mode="r") as entry_stream:
                    # Override ZipExtFile's forged `_left` cap so forged small `file_size` headers
                    # cannot silently truncate or fail before our actual-decompression limit triggers,
                    # while keeping our own strict `max_uncompressed + 1` read ceiling!
                    remaining_cap = (max_uncompressed - total_actual_uncompressed) + 1
                    if hasattr(entry_stream, "_left") and getattr(entry_stream, "_left", 0) < remaining_cap:
                        # Disable CRC check when header size was forged so we detect the size mismatch
                        # or uncompressed-byte overflow deterministically.
                        entry_stream._expected_crc = None  # type: ignore[attr-defined]
                        entry_stream._left = remaining_cap  # type: ignore[attr-defined]

                    while True:
                        chunk = entry_stream.read(chunk_size)
                        if not chunk:
                            break
                        entry_actual_bytes += len(chunk)
                        total_actual_uncompressed += len(chunk)

                        if total_actual_uncompressed > max_uncompressed:
                            raise RecipientUploadValidationError(
                                "Excel workbook uncompressed content exceeds maximum allowed size (25 MB).",
                                400,
                            )

                        if entry_actual_bytes > 65_536 and (entry_actual_bytes / comp_bytes) > max_ratio:
                            raise RecipientUploadValidationError(
                                "Excel workbook rejected due to excessive archive compression ratio.",
                                400,
                            )

                        if is_xml_part:
                            window = tail + chunk
                            lower_win = window.lower()
                            if b"<!doctype" in lower_win or b"<!entity" in lower_win:
                                raise RecipientUploadValidationError(
                                    "Excel workbook contains disallowed XML DOCTYPE or ENTITY declarations.",
                                    400,
                                )
                            if is_worksheet_xml:
                                # Count `<c` tags only inside `chunk` (using 16-byte prefix from `tail`
                                # for tags split across chunk boundaries without double-counting).
                                scan_slice = tail[-16:] + chunk
                                prefix_len = len(tail[-16:])
                                for m in _XML_CELL_TAG_RE.finditer(scan_slice):
                                    if m.end() > prefix_len:
                                        total_cell_tags += 1
                                if total_cell_tags > max_total_cells:
                                    raise RecipientUploadValidationError(
                                        f"Excel workbook exceeds maximum allowed cell count ({max_total_cells} cells).",
                                        400,
                                    )
                            elif is_shared_strings_xml:
                                scan_slice = tail[-16:] + chunk
                                prefix_len = len(tail[-16:])
                                for m in _XML_SHARED_STRING_TAG_RE.finditer(scan_slice):
                                    if m.end() > prefix_len:
                                        total_shared_string_tags += 1
                                if total_shared_string_tags > max_shared_strings:
                                    raise RecipientUploadValidationError(
                                        f"Excel workbook exceeds maximum shared string table size ({max_shared_strings} entries).",
                                        400,
                                    )
                            tail = chunk[-32:]

                if not info.is_dir() and entry_actual_bytes != info.file_size:
                    raise RecipientUploadValidationError(
                        "Invalid .xlsx archive: forged or mismatched uncompressed entry size.",
                        400,
                    )

            has_content_types = "[Content_Types].xml" in member_names
            has_workbook = any(
                name.endswith("workbook.xml") and "/" in name for name in member_names
            ) or ("xl/workbook.xml" in member_names)
            has_worksheet = any("/worksheets/" in f"/{name}" and name.endswith(".xml") for name in member_names)
            if not (has_content_types and has_workbook and has_worksheet):
                raise RecipientUploadValidationError(
                    "Invalid .xlsx file: missing required Excel OpenXML workbook parts.",
                    400,
                )
    except RecipientUploadValidationError:
        raise
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, OSError, ValueError) as exc:
        raise RecipientUploadValidationError(
            "Corrupted or invalid .xlsx workbook archive.",
            400,
        ) from exc


def _stringify_xlsx_cell(val: Any) -> str:
    """Convert an openpyxl cell value into a clean string without leaking `'None'`."""
    if val is None:
        return ""
    if isinstance(val, str):
        return val
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return str(val)


def _parse_xlsx_rows_streaming(
    payload: bytes,
) -> tuple[list[dict[str, str]], int, int]:
    """Stream-parse the first/active `.xlsx` worksheet via `WorkSheetParser` without trusting `<dimension>`.

    Why we iterate `WorkSheetParser.parse()` directly on the read-only worksheet XML stream:
        1. `ReadOnlyWorksheet._cells_by_row()` trusts `<dimension ref="A1:XFD1048576"/>` and row `r`
           attributes, synthesizing millions of empty Python tuples if a crafted sheet declares a
           fake `<dimension>` or sparse `<row r="99999999">`.
        2. `WorkSheetParser.parse()` streams `<row>` elements via `iterparse()` + `element.clear()`,
           ignoring `<dimension>` completely and yielding only physically present XML `<c>` cells!
        3. Using `data_only=True` reads cached formula values (or empty if uncached) rather than
           raw Excel formula expressions (`=CMD|...`), and only the first/active sheet is opened.
    """
    _inspect_xlsx_zip_archive(payload)

    max_rows = int(config.MAX_RECIPIENT_UPLOAD_ROWS)
    max_cols = int(config.MAX_SPREADSHEET_COLUMNS)
    max_cell_chars = int(config.MAX_SPREADSHEET_CELL_CHARS)
    max_physical_rows = max_rows * 5 + 100

    wb = None
    try:
        wb = load_workbook(
            io.BytesIO(payload),
            read_only=True,
            data_only=True,
            keep_links=False,
        )
        if not wb.worksheets:
            raise RecipientUploadValidationError("Excel workbook contains no worksheets.", 400)

        ws = wb.active if wb.active is not None else wb.worksheets[0]
        # Explicitly clear any untrusted `<dimension>` bounds parsed on worksheet init.
        if hasattr(ws, "reset_dimensions"):
            ws.reset_dimensions()

        rows_out: list[dict[str, str]] = []
        data_row_count = 0
        blank_rows_skipped = 0
        physical_rows = 0
        headers_by_col: dict[int, str] | None = None

        with ws._get_source() as xml_src:
            ws_parser = WorkSheetParser(
                xml_src,
                ws._shared_strings,
                data_only=True,
                epoch=wb.epoch,
                date_formats=wb._date_formats,
                timedelta_formats=wb._timedelta_formats,
            )

            for _, parsed_cells in ws_parser.parse():
                physical_rows += 1
                if physical_rows > max_physical_rows:
                    raise RecipientUploadValidationError(
                        f"Excel worksheet exceeds maximum allowed row count ({max_rows} data rows).",
                        400,
                    )

                if len(parsed_cells) > max_cols:
                    raise RecipientUploadValidationError(
                        f"Excel worksheet exceeds maximum of {max_cols} columns.",
                        400,
                    )

                col_map: dict[int, str] = {}
                for cell_dict in parsed_cells:
                    col_idx = int(cell_dict.get("column") or 0)
                    if col_idx < 1 or col_idx > max_cols:
                        raise RecipientUploadValidationError(
                            f"Excel worksheet exceeds maximum of {max_cols} columns.",
                            400,
                        )
                    str_val = _stringify_xlsx_cell(cell_dict.get("value"))
                    if len(str_val) > max_cell_chars:
                        raise RecipientUploadValidationError(
                            f"Excel cell exceeds maximum length of {max_cell_chars} characters.",
                            400,
                        )
                    col_map[col_idx] = str_val

                is_blank_row = all(
                    (not v.strip(" \t")) and ("\r" not in v) and ("\n" not in v) and ("\x00" not in v)
                    for v in col_map.values()
                )

                if headers_by_col is None:
                    if is_blank_row:
                        blank_rows_skipped += 1
                        continue
                    max_header_col = max(col_map.keys()) if col_map else 0
                    ordered_header_cells = [col_map.get(c, "") for c in range(1, max_header_col + 1)]
                    deduped_headers = _make_unique_headers(ordered_header_cells, max_cols)
                    headers_by_col = {idx + 1: name for idx, name in enumerate(deduped_headers)}
                    continue

                if is_blank_row:
                    blank_rows_skipped += 1
                    continue

                data_row_count += 1
                if data_row_count > max_rows:
                    raise RecipientUploadValidationError(
                        f"Recipient upload exceeds maximum of {max_rows} data rows (header excluded).",
                        400,
                    )

                row_dict: dict[str, str] = {}
                for col_idx, cell_str in col_map.items():
                    col_name = headers_by_col.get(col_idx, f"extra_{col_idx}")
                    row_dict[col_name] = cell_str
                rows_out.append(row_dict)

        if headers_by_col is None:
            raise RecipientUploadValidationError("Uploaded Excel worksheet contains no data.", 400)

        return rows_out, data_row_count, blank_rows_skipped
    except RecipientUploadValidationError:
        raise
    except Exception as exc:
        raise RecipientUploadValidationError(
            "Unable to parse Excel (.xlsx) file. Verify the workbook is not corrupted or password-protected.",
            400,
        ) from exc
    finally:
        if wb is not None:
            try:
                wb.close()
            except Exception:
                pass


def parse_recipient_spreadsheet_bytes(
    payload: bytes,
    filename: str | None,
) -> ParsedRecipientUpload:
    """Validate and parse an uploaded `.csv` or `.xlsx` payload completely in memory (`BytesIO`)."""
    ext = _classify_recipient_extension(filename, payload)

    if not isinstance(payload, (bytes, bytearray)) or len(payload) == 0:
        raise RecipientUploadValidationError("Uploaded file is empty.", 400)

    max_file_bytes = int(config.MAX_RECIPIENT_UPLOAD_BYTES)
    if len(payload) > max_file_bytes:
        raise RecipientUploadValidationError(
            "Recipient upload exceeds maximum allowed file size of 5 MB.",
            413,
        )

    if ext == ".csv":
        raw_rows, data_row_count, blank_rows_skipped = _parse_csv_rows_streaming(bytes(payload))
    else:
        raw_rows, data_row_count, blank_rows_skipped = _parse_xlsx_rows_streaming(bytes(payload))

    # Normalize, count valid / invalid / duplicate rows, and deduplicate with backfilling.
    by_email: dict[str, dict[str, str]] = {}
    ordered_keys: list[str] = []
    valid_rows = 0
    invalid_rows = 0
    duplicate_rows = 0

    for row in raw_rows:
        parsed = _normalize_recipient_entry(row, strict_email=False)
        if parsed is None:
            invalid_rows += 1
            continue
        valid_rows += 1
        key = parsed["email"].lower()
        if key not in by_email:
            by_email[key] = parsed
            ordered_keys.append(key)
        else:
            duplicate_rows += 1
            existing = by_email[key]
            for field in ("name", "company", "position", "industry", "location"):
                if not existing[field] and parsed[field]:
                    existing[field] = parsed[field]

    deduped_recipients = [by_email[k] for k in ordered_keys]
    campaign_cap = int(config.MAX_CAMPAIGN_RECIPIENTS)
    exceeds_cap = len(deduped_recipients) > campaign_cap

    warning_msg: str | None = None
    if exceeds_cap:
        warning_msg = (
            f"Parsed {data_row_count} data rows ({valid_rows} valid, {invalid_rows} invalid, "
            f"{duplicate_rows} duplicates -> {len(deduped_recipients)} unique recipients). "
            f"Note: a campaign can contain at most {campaign_cap} recipients; reduce the list "
            f"to {campaign_cap} or fewer before creating the campaign."
        )

    return ParsedRecipientUpload(
        recipients=deduped_recipients,
        total_rows=data_row_count,
        valid_rows=valid_rows,
        invalid_rows=invalid_rows,
        duplicate_rows=duplicate_rows,
        blank_rows_skipped=blank_rows_skipped,
        exceeds_campaign_limit=exceeds_cap,
        campaign_recipient_limit=campaign_cap,
        warning=warning_msg,
    )
