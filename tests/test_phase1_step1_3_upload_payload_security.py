"""Phase 1, Step 1.3 security & boundary tests: ephemeral CSV/XLSX recipient upload security,
headerless/chunked stream limits, XLSX zip-bomb / fake-<dimension> / mismatch checks, golden
normalization parity, centralized API JSON payload validation, Jinja2 rendered-output caps,
secret/recipient log redaction, and pre-mutation storage integrity.

All tests execute offline in isolated `tmp_path` directories with mocked SMTP/Gmail transports.
"""

from __future__ import annotations

import io
import json
import logging
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd
import pytest
from openpyxl import Workbook

from backend import config
from backend.payload_validation import (
    PayloadValidationError,
    bounded_enum,
    bounded_int,
    bounded_list,
    bounded_string,
)
from backend.recipients import _normalize_recipients_list
from backend.storage import save_campaigns, save_emails


def _build_xlsx_bytes(rows: list[list[object]], *, sheet_title: str = "Contacts") -> bytes:
    """Create a valid in-memory .xlsx workbook containing `rows` on the active worksheet."""
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_title
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def _build_multipart_body(boundary: str, field_name: str, filename: str, file_bytes: bytes) -> bytes:
    """Construct raw multipart/form-data bytes manually for exact byte-boundary & chunked tests."""
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
        f"Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
    return head + file_bytes + tail


# ---------------------------------------------------------------------------
# 1. Exact Boundary Tests (5 MB Upload, 5,000 Rows, 2,000 Recipients, 64 KB UTF-8 Template)
# ---------------------------------------------------------------------------


def test_recipient_upload_exact_5mb_accepted_and_5mb_plus_one_rejected_413(
    client, csrf_headers, isolated_paths
):
    """Exact 5,242,880-byte CSV upload succeeds (200); 5,242,881-byte CSV returns 413."""
    five_mb = 5 * 1024 * 1024
    # Build header + rows under 5,000 rows padded to exact 5,242,880 bytes using extra unmapped notes column.
    header = b"email,name,company,notes\n"
    lines: list[bytes] = [header]
    pad_notes = b"N" * 1100
    idx = 0
    current_len = len(header)
    while current_len + 1200 < five_mb and idx < 4800:
        idx += 1
        row = f"u{idx}@example.com,Recruiter {idx},Corp,".encode("ascii") + pad_notes + b"\n"
        lines.append(row)
        current_len += len(row)

    remaining = five_mb - current_len
    assert remaining >= 45
    # Final valid row fills exact remaining bytes to reach 5,242,880 bytes.
    prefix = b"final@example.com,Final,Corp,"
    final_pad_len = remaining - len(prefix) - 1  # -1 for trailing '\n'
    assert 0 <= final_pad_len <= config.MAX_SPREADSHEET_CELL_CHARS
    lines.append(prefix + (b"Z" * final_pad_len) + b"\n")
    exact_5mb_csv = b"".join(lines)
    assert len(exact_5mb_csv) == five_mb

    ok_resp = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(exact_5mb_csv), "exact_5mb.csv")},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert ok_resp.status_code == 200, ok_resp.get_json()
    ok_body = ok_resp.get_json()
    assert ok_body["success"] is True
    assert ok_body["exceedsCampaignLimit"] is True
    assert ok_body["campaignRecipientLimit"] == 2000
    assert "at most 2000 recipients" in ok_body["warning"]

    # 5 MB + 1 byte must be rejected with HTTP 413.
    over_5mb_csv = exact_5mb_csv + b" "
    assert len(over_5mb_csv) == five_mb + 1
    over_resp = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(over_5mb_csv), "over_5mb.csv")},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert over_resp.status_code == 413
    assert "5 MB" in over_resp.get_json()["error"]
    assert list((isolated_paths / "uploads").iterdir()) == []


def test_chunked_or_missing_content_length_upload_stops_bounded_with_413(
    client, csrf_headers, isolated_paths
):
    """Streaming upload without Content-Length stops reading as soon as cap is exceeded (413)."""
    max_req = int(config.MAX_RECIPIENT_UPLOAD_REQUEST_BYTES)
    bytes_yielded = {"total": 0}

    class _InfiniteLikeStream:
        """Stream reporting 50 MB if read unboundedly; tracks actual bytes pulled by server."""

        def read(self, size: int = -1) -> bytes:
            chunk_len = 65536 if (size is None or size < 0) else min(size, 65536)
            if bytes_yielded["total"] >= 50 * 1024 * 1024:
                return b""
            bytes_yielded["total"] += chunk_len
            return b"A" * chunk_len

    boundary = "----MailCoChunkedBoundary99"
    environ_overrides = {
        "wsgi.input": _InfiniteLikeStream(),
        "wsgi.input_terminated": True,
        "CONTENT_LENGTH": "",
    }
    headers = dict(
        csrf_headers,
        **{"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    resp = client.open(
        "/api/recipients/upload",
        method="POST",
        headers=headers,
        environ_overrides=environ_overrides,
    )
    assert resp.status_code == 413
    # Must stop within one read chunk past MAX_RECIPIENT_UPLOAD_REQUEST_BYTES (never read 50 MB!).
    assert bytes_yielded["total"] <= max_req + 131_072
    assert list((isolated_paths / "uploads").iterdir()) == []


def test_recipient_upload_exact_5000_rows_accepted_and_5001_rows_rejected(
    client, csrf_headers
):
    """5,000 non-blank data rows (plus header & blank spacer rows) pass; 5,001 data rows fail (400)."""
    lines_5000 = ["email,name,company", "   ,  ,  "]
    lines_5000.extend(f"person{i}@example.com,Name {i},Corp" for i in range(1, 5001))
    lines_5000.append(",,\t")
    csv_5000 = ("\n".join(lines_5000) + "\n").encode("utf-8")

    r_ok = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(csv_5000), "rows_5000.csv")},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_ok.status_code == 200
    data_ok = r_ok.get_json()
    assert data_ok["count"] == 5000
    assert data_ok["totalRows"] == 5000
    assert data_ok["validRows"] == 5000
    assert data_ok["blankRowsSkipped"] == 2
    assert data_ok["exceedsCampaignLimit"] is True
    assert "2000" in data_ok["warning"]

    # 5,001st non-blank data row rejected with 400.
    csv_5001 = csv_5000 + b"person5001@example.com,Extra,Corp\n"
    r_over = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(csv_5001), "rows_5001.csv")},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_over.status_code == 400
    assert "5000" in r_over.get_json()["error"]


def test_campaign_exact_2000_recipients_accepted_and_2001_rejected(
    client, csrf_headers
):
    """POST /api/campaigns accepts 2,000 unique recipients (201) and rejects 2,001 (400)."""
    rec_2000 = [f"r{i}@example.com" for i in range(1, 2001)]
    r_2000 = client.post(
        "/api/campaigns",
        headers=csrf_headers,
        json={"name": "Max 2000 Batch", "recipients": rec_2000, "attachResume": False},
    )
    assert r_2000.status_code == 201, r_2000.get_json()
    assert r_2000.get_json()["stats"]["total"] == 2000

    rec_2001 = [*rec_2000, "r2001@example.com"]
    r_2001 = client.post(
        "/api/campaigns",
        headers=csrf_headers,
        json={"name": "Too Large 2001 Batch", "recipients": rec_2001, "attachResume": False},
    )
    assert r_2001.status_code == 400
    assert "2000" in r_2001.get_json()["error"]


def test_template_exact_65536_utf8_bytes_with_multibyte_chars_accepted_and_65537_rejected(
    client, csrf_headers
):
    """POST /api/template enforces 65,536 UTF-8 bytes (not characters) using multibyte Unicode."""
    prefix = "Subject: Bonjour {{ name }}\n\n"
    prefix_bytes = len(prefix.encode("utf-8"))
    # 'é' is 2 bytes in UTF-8; '🚀' is 4 bytes in UTF-8.
    remaining = 65_536 - prefix_bytes
    two_byte_count = remaining // 2
    filler = ("é" * two_byte_count) + ("a" * (remaining - two_byte_count * 2))
    exact_64kb_tpl = prefix + filler
    assert len(exact_64kb_tpl.encode("utf-8")) == 65_536
    assert len(exact_64kb_tpl) < 65_536  # Character count is ~32.7k, UTF-8 byte count is 65,536!

    r_ok = client.post(
        "/api/template",
        headers=csrf_headers,
        json={"content": exact_64kb_tpl},
    )
    assert r_ok.status_code == 200

    # Adding 1 ASCII byte -> 65,537 UTF-8 bytes (still only ~32.7k chars!) MUST be rejected (400).
    over_64kb_tpl = exact_64kb_tpl + "x"
    assert len(over_64kb_tpl.encode("utf-8")) == 65_537
    assert len(over_64kb_tpl) < 65_536

    r_over = client.post(
        "/api/template",
        headers=csrf_headers,
        json={"content": over_64kb_tpl},
    )
    assert r_over.status_code == 400
    assert "65536" in r_over.get_json()["error"] or "64 KB" in r_over.get_json()["error"]
    # Previous valid template preserved byte-for-byte.
    assert Path(config.EMAIL_TEMPLATE_FILE).read_text(encoding="utf-8") == exact_64kb_tpl


# ---------------------------------------------------------------------------
# 2. XLSX Zip Bomb, Archive Limits, Fake <dimension>, Mismatches & CSV Edge Cases
# ---------------------------------------------------------------------------


def test_xlsx_zip_bomb_member_count_compression_ratio_and_corrupt_zip_rejected(
    client, csrf_headers
):
    """Zip bombs (uncompressed size & ratio), excessive ZIP members, missing OOXML parts, and corrupt zips fail 400."""
    # 1. Small compressed ZIP with huge uncompressed XML (> 25 MB uncompressed / > 100x ratio)
    bomb_buf = io.BytesIO()
    with zipfile.ZipFile(bomb_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/workbook.xml", "<workbook/>")
        zf.writestr("xl/worksheets/sheet1.xml", "A" * (26 * 1024 * 1024))
    bomb_bytes = bomb_buf.getvalue()
    assert len(bomb_bytes) < 200_000  # Tiny compressed payload

    r_bomb = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(bomb_bytes), "bomb.xlsx")},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_bomb.status_code == 400

    # 2. Compression-ratio bomb under 25 MB uncompressed (e.g., 5 MB of '0' compressed to ~6 KB -> >800:1 ratio)
    ratio_buf = io.BytesIO()
    with zipfile.ZipFile(ratio_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/workbook.xml", "<workbook/>")
        zf.writestr("xl/worksheets/sheet1.xml", "0" * (5 * 1024 * 1024))
    r_ratio = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(ratio_buf.getvalue()), "ratio_bomb.xlsx")},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_ratio.status_code == 400
    assert "compression ratio" in r_ratio.get_json()["error"].lower()

    # 3. Excessive ZIP member count (> 64 entries)
    many_buf = io.BytesIO()
    with zipfile.ZipFile(many_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx in range(70):
            zf.writestr(f"xl/extra_{idx}.xml", "<x/>")
    r_many = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(many_buf.getvalue()), "many_members.xlsx")},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_many.status_code == 400
    assert "entries" in r_many.get_json()["error"].lower()

    # 4. Valid ZIP missing OOXML parts (not an Excel workbook)
    plain_zip_buf = io.BytesIO()
    with zipfile.ZipFile(plain_zip_buf, "w") as zf:
        zf.writestr("hello.txt", "not an xlsx")
    r_plain_zip = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(plain_zip_buf.getvalue()), "plain.xlsx")},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_plain_zip.status_code == 400
    assert "openxml" in r_plain_zip.get_json()["error"].lower()

    # 5. Truncated / corrupt ZIP bytes with PK signature
    corrupt_zip = b"PK\x03\x04\x14\x00\x00\x00corrupted-bytes-not-valid-zip"
    r_corrupt = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(corrupt_zip), "corrupt.xlsx")},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_corrupt.status_code == 400


def test_xlsx_fake_dimension_and_second_sheet_ignored_safely(client, csrf_headers):
    """A worksheet declaring `<dimension ref='A1:XFD1048576'/>` streams only real rows; sheet 2 is ignored."""
    wb = Workbook()
    ws1 = wb.active
    ws1.title = "ActiveSheet"
    ws1.append(["Email", "Name", "Company"])
    ws1.append(["alice@stripe.com", "Alice", "Stripe"])
    ws2 = wb.create_sheet("IgnoredSecondSheet")
    ws2.append(["Email", "Name"])
    for i in range(10):
        ws2.append([f"ignored{i}@other.com", f"Ignored {i}"])
    raw_buf = io.BytesIO()
    wb.save(raw_buf)
    wb.close()

    # Rewrite sheet1.xml's <dimension ref="..."/> to A1:XFD1048576 (1,048,576 rows x 16,384 cols).
    tampered_buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw_buf.getvalue()), "r") as zin, zipfile.ZipFile(
        tampered_buf, "w", compression=zipfile.ZIP_DEFLATED
    ) as zout:
        for item in zin.infolist():
            content = zin.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                xml_txt = content.decode("utf-8")
                assert 'dimension ref="' in xml_txt
                import re

                xml_txt = re.sub(
                    r'<dimension ref="[^"]+"\s*/>',
                    '<dimension ref="A1:XFD1048576"/>',
                    xml_txt,
                )
                content = xml_txt.encode("utf-8")
            zout.writestr(item, content)

    resp = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(tampered_buf.getvalue()), "fake_dimension.xlsx")},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert body["count"] == 1
    assert body["recipients"][0]["email"] == "alice@stripe.com"


def test_format_mismatches_nul_csv_and_legacy_xls_rejected(client, csrf_headers):
    """XLSX renamed to .csv, CSV renamed to .xlsx, CSV with NUL bytes, and .xls are all rejected (400)."""
    valid_xlsx = _build_xlsx_bytes([["email", "name"], ["a@b.com", "Alice"]])
    valid_csv = b"email,name\na@b.com,Alice\n"

    # XLSX renamed to .csv
    r_xlsx_as_csv = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(valid_xlsx), "renamed.csv")},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_xlsx_as_csv.status_code == 400
    assert ".xlsx" in r_xlsx_as_csv.get_json()["error"]

    # CSV renamed to .xlsx
    r_csv_as_xlsx = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(valid_csv), "renamed.xlsx")},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_csv_as_xlsx.status_code == 400

    # CSV containing NUL byte
    r_nul = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(b"email,name\na@b.com,Al\x00ice\n"), "nul.csv")},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_nul.status_code == 400
    assert "NUL" in r_nul.get_json()["error"] or "binary" in r_nul.get_json()["error"].lower()

    # Legacy .xls (both by extension and OLE2 signature disguised as .csv/.xlsx)
    ole2_bytes = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64
    for fname in ("legacy.xls", "ole2.csv", "ole2.xlsx"):
        r_xls = client.post(
            "/api/recipients/upload",
            data={"file": (io.BytesIO(ole2_bytes), fname)},
            headers=csrf_headers,
            content_type="multipart/form-data",
        )
        assert r_xls.status_code == 400


def test_unicode_bom_csv_formula_xlsx_wide_rows_huge_cells_and_blank_rows(
    client, csrf_headers
):
    """UTF-8 BOM + Unicode names work; formula cells do not leak raw formulas; wide/huge rows fail 400."""
    # 1. UTF-8 BOM + Unicode names/companies + blank rows
    bom_csv = (
        "\ufeffEmail Address,Full Name,Company Name,Role,Sector,City\n"
        "   ,   ,   ,   ,   ,   \n"
        "elena@societe.fr,Éléna Müller-Lefèvre,Société Générale,Ingénieure IA,Finance,Paris\n"
        "kenji@tokyo.jp,佐藤 健二,株式会社東京テック,ML Researcher,AI,東京\n"
    ).encode("utf-8")
    r_bom = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(bom_csv), "unicode_bom.csv")},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_bom.status_code == 200
    bom_data = r_bom.get_json()
    assert bom_data["count"] == 2
    assert bom_data["blankRowsSkipped"] == 1
    assert bom_data["recipients"][0]["name"] == "Éléna Müller-Lefèvre"
    assert bom_data["recipients"][1]["company"] == "株式会社東京テック"

    # 2. XLSX with Excel formula cell (`=HYPERLINK(...)` / `=1+1` without cached value) -> data_only=True yields empty, never raw formula text
    xlsx_formula = _build_xlsx_bytes(
        [
            ["email", "name", "company"],
            ["dev@linear.app", "=CONCATENATE(\"Al\",\"ex\")", "Linear"],
        ]
    )
    r_formula = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(xlsx_formula), "formula.xlsx")},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_formula.status_code == 200
    rec_f = r_formula.get_json()["recipients"][0]
    assert rec_f["email"] == "dev@linear.app"
    assert "=CONCATENATE" not in rec_f["name"]

    # 3. Very wide row (> 64 columns) rejected on both CSV and XLSX
    wide_headers = [f"col{i}" for i in range(65)]
    wide_headers[0] = "email"
    wide_row = ["a@b.com"] + ["x"] * 64
    wide_csv = (",".join(wide_headers) + "\n" + ",".join(wide_row) + "\n").encode("utf-8")
    assert (
        client.post(
            "/api/recipients/upload",
            data={"file": (io.BytesIO(wide_csv), "wide.csv")},
            headers=csrf_headers,
            content_type="multipart/form-data",
        ).status_code
        == 400
    )
    wide_xlsx = _build_xlsx_bytes([wide_headers, wide_row])
    assert (
        client.post(
            "/api/recipients/upload",
            data={"file": (io.BytesIO(wide_xlsx), "wide.xlsx")},
            headers=csrf_headers,
            content_type="multipart/form-data",
        ).status_code
        == 400
    )

    # 4. Huge cell (> 2,000 characters) rejected on both CSV and XLSX
    huge_val = "X" * 2001
    huge_csv = f"email,company\na@b.com,{huge_val}\n".encode("utf-8")
    assert (
        client.post(
            "/api/recipients/upload",
            data={"file": (io.BytesIO(huge_csv), "huge.csv")},
            headers=csrf_headers,
            content_type="multipart/form-data",
        ).status_code
        == 400
    )
    huge_xlsx = _build_xlsx_bytes([["email", "company"], ["a@b.com", huge_val]])
    assert (
        client.post(
            "/api/recipients/upload",
            data={"file": (io.BytesIO(huge_xlsx), "huge.xlsx")},
            headers=csrf_headers,
            content_type="multipart/form-data",
        ).status_code
        == 400
    )


# ---------------------------------------------------------------------------
# 3. Golden-File Parity, Zero Disk Writes & Log/Error Redaction
# ---------------------------------------------------------------------------


def test_golden_csv_and_xlsx_match_reference_pandas_normalization_and_dedupe(
    client, csrf_headers
):
    """Golden CSV and XLSX inputs produce identical normalized & backfilled output to reference pandas."""
    golden_rows = [
        ["Contact Email", "First Name", "Last Name", "Organisation", "Job Title", "Domain", "Office"],
        ["SARAH@Stripe.com", "Sarah", "", "", "Engineering Manager", "", "San Francisco"],
        ["not-an-email-row", "Skip", "Me", "Nowhere", "", "", ""],
        ["sarah@stripe.com", "", "Connor", "Stripe", "EM", "Fintech", ""],
        ["alex@vercel.com", "Alex", "Rivera", "Vercel", "Staff Engineer", "Cloud", "Remote"],
        ["", "BlankEmail", "Row", "Acme", "", "", ""],
    ]

    # Reference pre-Step-1.3 pandas -> _normalize_recipients_list pipeline
    df_ref = pd.DataFrame(golden_rows[1:], columns=golden_rows[0])
    expected_recipients = _normalize_recipients_list(df_ref.to_dict(orient="records"))

    csv_buf = io.StringIO()
    pd.DataFrame(golden_rows[1:], columns=golden_rows[0]).to_csv(csv_buf, index=False)
    r_csv = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(csv_buf.getvalue().encode("utf-8")), "golden.csv")},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_csv.status_code == 200
    assert r_csv.get_json()["recipients"] == expected_recipients
    assert r_csv.get_json()["count"] == 2
    assert r_csv.get_json()["duplicateRows"] == 1
    assert r_csv.get_json()["invalidRows"] == 2

    xlsx_bytes = _build_xlsx_bytes(golden_rows)
    r_xlsx = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(xlsx_bytes), "golden.xlsx")},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_xlsx.status_code == 200
    assert r_xlsx.get_json()["recipients"] == expected_recipients


def test_ephemeral_upload_writes_zero_files_and_preserves_legacy_uploads_files(
    client, csrf_headers, isolated_paths, monkeypatch
):
    """No files are written to uploads/ (or left as temps) on success, failure, or parser crash,
    and any pre-existing legacy file in uploads/ is untouched.
    """
    uploads_dir = isolated_paths / "uploads"
    legacy_file = uploads_dir / "legacy_contacts_from_v0.csv"
    legacy_file.write_text("email\nlegacy@old.com\n", encoding="utf-8")

    def _snapshot_tree(root: Path) -> dict[str, bytes]:
        return {
            str(p.relative_to(root)): p.read_bytes()
            for p in sorted(root.rglob("*"))
            if p.is_file()
        }

    before_snap = _snapshot_tree(isolated_paths)

    # 1. Successful CSV & XLSX uploads
    assert (
        client.post(
            "/api/recipients/upload",
            data={"file": (io.BytesIO(b"email,name\nu1@a.com,U1\n"), "new_upload.csv")},
            headers=csrf_headers,
            content_type="multipart/form-data",
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/recipients/upload",
            data={
                "file": (
                    io.BytesIO(_build_xlsx_bytes([["email"], ["u2@a.com"]])),
                    "new_upload.xlsx",
                )
            },
            headers=csrf_headers,
            content_type="multipart/form-data",
        ).status_code
        == 200
    )

    # 2. Validation failure upload
    assert (
        client.post(
            "/api/recipients/upload",
            data={"file": (io.BytesIO(b"bad\x00binary"), "bad.csv")},
            headers=csrf_headers,
            content_type="multipart/form-data",
        ).status_code
        == 400
    )

    # 3. Injected unexpected parser exception (500)
    monkeypatch.setattr(
        "backend.routes.recipients.parse_recipient_spreadsheet_bytes",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("Injected parser crash")),
    )
    r_crash = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(b"email\nu3@a.com\n"), "crash.csv")},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_crash.status_code == 500
    assert "Injected parser crash" not in r_crash.get_data(as_text=True)

    after_snap = _snapshot_tree(isolated_paths)
    assert after_snap == before_snap
    assert legacy_file.exists()


def test_no_raw_recipient_data_filenames_or_file_contents_in_logs_or_error_responses(
    client, csrf_headers, caplog, monkeypatch
):
    """Sentinel emails, names, filenames, and cell contents never appear in logs or error payloads."""
    caplog.set_level(logging.DEBUG)
    sentinel_email = "secret.ceo.9911@stealth-target.io"
    sentinel_name = "CONFIDENTIAL_RECIPIENT_NAME_8822"
    sentinel_filename = "SUPER_SECRET_FILENAME_7733.csv"
    sentinel_cell = "SENSITIVE_CELL_PAYLOAD_6644"

    # 1. Malformed / CR-LF injected upload carrying sentinels
    bad_csv = f'email,name,notes\n{sentinel_email},"{sentinel_name}\r\nBcc:x",{sentinel_cell}\n'.encode(
        "utf-8"
    )
    r_bad_up = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(bad_csv), sentinel_filename)},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_bad_up.status_code == 400

    # 2. Invalid campaign payload carrying sentinels
    r_bad_camp = client.post(
        "/api/campaigns",
        headers=csrf_headers,
        json={
            "name": "Valid Campaign",
            "recipients": [{"email": sentinel_email, "name": sentinel_name, "extra": sentinel_cell}],
            "unexpectedField": sentinel_cell,
        },
    )
    assert r_bad_camp.status_code == 400

    # 3. Unexpected exception inside recipient parser whose exception string embeds sentinels
    monkeypatch.setattr(
        "backend.routes.recipients.parse_recipient_spreadsheet_bytes",
        lambda *a, **kw: (_ for _ in ()).throw(
            RuntimeError(f"Crash on {sentinel_filename} row {sentinel_email} {sentinel_cell}")
        ),
    )
    r_err_up = client.post(
        "/api/recipients/upload",
        data={"file": (io.BytesIO(b"email\na@b.co\n"), sentinel_filename)},
        headers=csrf_headers,
        content_type="multipart/form-data",
    )
    assert r_err_up.status_code == 500

    combined = "\n".join(
        [
            r_bad_up.get_data(as_text=True),
            r_bad_camp.get_data(as_text=True),
            r_err_up.get_data(as_text=True),
            caplog.text,
        ]
    )
    for sentinel in (sentinel_email, sentinel_name, sentinel_filename, sentinel_cell):
        assert sentinel not in combined, f"Sentinel leaked: {sentinel}"


# ---------------------------------------------------------------------------
# 4. Centralized JSON Type Confusion, Content-Type (415), Schedule & Helper Unit Tests
# ---------------------------------------------------------------------------


def test_payload_validation_helpers_unit_contracts():
    """Verify bounded_string, bounded_int, bounded_list, and bounded_enum reject type confusion."""
    # bounded_int rejects booleans and huge ints
    assert bounded_int(42, field_name="count", min_value=0, max_value=100) == 42
    with pytest.raises(PayloadValidationError):
        bounded_int(True, field_name="count")
    with pytest.raises(PayloadValidationError):
        bounded_int(False, field_name="count")
    with pytest.raises(PayloadValidationError):
        bounded_int(10**20, field_name="count")

    # bounded_enum is type-strict (1 != True, 0 != False)
    assert bounded_enum("draft", field_name="mode", allowed_values=("draft", "scheduled")) == "draft"
    with pytest.raises(PayloadValidationError):
        bounded_enum(True, field_name="num_enum", allowed_values=(1, 2))

    # bounded_list enforces list type and bounds
    assert bounded_list(["a"], field_name="items", min_items=1, max_items=2) == ["a"]
    with pytest.raises(PayloadValidationError):
        bounded_list("not-a-list", field_name="items", max_items=5)

    # bounded_string enforces UTF-8 byte length vs character length
    with pytest.raises(PayloadValidationError):
        bounded_string("🚀" * 3, field_name="emoji", max_bytes=10)  # 12 UTF-8 bytes > 10


def test_json_type_confusion_415_nan_deep_nesting_oversized_fields_and_schedule_horizon(
    client, csrf_headers
):
    """State-changing JSON endpoints enforce 415 on wrong Content-Type and 400 on malformed/confused JSON."""
    # 1. Wrong Content-Type -> 415 Unsupported Media Type
    r_415 = client.post(
        "/api/campaigns",
        data="name=Test",
        headers=dict(csrf_headers, **{"Content-Type": "text/plain"}),
    )
    assert r_415.status_code == 415

    # 2. Non-object JSON roots (list, string, null, number) -> 400 across JSON endpoints
    for endpoint in ("/api/campaigns", "/api/template", "/api/compose/send", "/api/emails/1/read"):
        for raw_json in ('["list"]', '"string"', "null", "123"):
            resp = client.post(
                endpoint,
                data=raw_json,
                headers=dict(csrf_headers, **{"Content-Type": "application/json"}),
            )
            assert resp.status_code == 400, f"{endpoint} accepted {raw_json}"

    # 3. Non-standard JSON NaN / Infinity -> 400
    for non_finite in ('{"content": NaN}', '{"content": Infinity}', '{"content": -Infinity}'):
        resp = client.post(
            "/api/template",
            data=non_finite,
            headers=dict(csrf_headers, **{"Content-Type": "application/json"}),
        )
        assert resp.status_code == 400

    # 4. Absurdly large integer & excessive nesting depth (> 16) -> 400
    deep: object = "leaf"
    for _ in range(20):
        deep = {"nested": deep}
    assert (
        client.post("/api/campaigns", headers=csrf_headers, json=deep).status_code == 400
    )
    huge_int_json = '{"name": "Test", "recipients": ["a@b.com"], "extra": ' + ("9" * 40) + "}"
    assert (
        client.post(
            "/api/campaigns",
            data=huge_int_json,
            headers=dict(csrf_headers, **{"Content-Type": "application/json"}),
        ).status_code
        == 400
    )

    # 5. Bool/int confusion on boolean fields (`attachResume: 1`, `read: 1` or `read: "true"`) -> 400
    assert (
        client.post(
            "/api/campaigns",
            headers=csrf_headers,
            json={"name": "Camp", "recipients": ["a@b.com"], "attachResume": 1},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/emails/101/read",
            headers=csrf_headers,
            json={"read": 1},
        ).status_code
        == 400
    )

    # 6. Oversized campaign name (> 120 chars), subject (> 200 chars), recipient field (> 200 chars), industry (> 100 chars)
    assert (
        client.post(
            "/api/campaigns",
            headers=csrf_headers,
            json={"name": "N" * 121, "recipients": ["a@b.com"]},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/campaigns",
            headers=csrf_headers,
            json={
                "name": "Valid Name",
                "recipients": [{"email": "a@b.com", "company": "C" * 201}],
            },
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/campaigns",
            headers=csrf_headers,
            json={
                "name": "Valid Name",
                "recipients": [{"email": "a@b.com", "industry": "I" * 101}],
            },
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/compose/send",
            headers=csrf_headers,
            json={"to": "a@b.com", "subject": "S" * 201, "body": "Hi"},
        ).status_code
        == 400
    )

    # 7. Schedule horizon (> 365 days in the future) & invalid timezone -> 400
    too_far = (datetime.now(timezone.utc) + timedelta(days=366)).strftime("%Y-%m-%dT%H:%M:%SZ")
    r_horizon = client.post(
        "/api/campaigns",
        headers=csrf_headers,
        json={
            "name": "Two Years Out",
            "recipients": ["a@b.com"],
            "scheduledAt": too_far,
            "scheduledTimezone": "UTC",
        },
    )
    assert r_horizon.status_code == 400
    assert "365 days" in r_horizon.get_json()["error"]

    near_future = (datetime.now(timezone.utc) + timedelta(days=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    r_bad_tz = client.post(
        "/api/campaigns",
        headers=csrf_headers,
        json={
            "name": "Bad TZ",
            "recipients": ["a@b.com"],
            "scheduledAt": near_future,
            "scheduledTimezone": "Mars/Phobos",
        },
    )
    assert r_bad_tz.status_code == 400


# ---------------------------------------------------------------------------
# 5. Hostile Jinja2 Rendered-Output Amplification & Pre-Mutation Storage Safety
# ---------------------------------------------------------------------------


def test_hostile_template_amplification_blocked_on_save_and_send_preserving_previous_template(
    client, csrf_headers, monkeypatch
):
    """Jinja2 string repetition (`'a' * 10**9`), huge `range()`, and loop output bombs fail safely."""
    tpl_path = Path(config.EMAIL_TEMPLATE_FILE)
    good_template = "Subject: Hello {{ name }}\n\nWelcome to {{ company }}!"
    assert (
        client.post("/api/template", headers=csrf_headers, json={"content": good_template}).status_code
        == 200
    )
    good_bytes = tpl_path.read_bytes()

    hostile_templates = [
        "Subject: Hi\n\n{{ 'a' * (10 ** 9) }}",
        "Subject: Hi\n\n{% for i in range(100000) %}x{% endfor %}",
        "Subject: Hi\n\n{% set chunk = 'X' * 2000 %}{% for i in range(200) %}{{ chunk }}{% endfor %}",
    ]
    for hostile in hostile_templates:
        resp = client.post("/api/template", headers=csrf_headers, json={"content": hostile})
        assert resp.status_code == 400, f"Hostile template was not blocked: {hostile}"
        assert tpl_path.read_bytes() == good_bytes

    # Also verify send-time enforcement if email_template.txt on disk was manually edited to amplify
    # using a recipient variable (`company * 1000`): recipient fails validation without OOM or SMTP call.
    tpl_path.write_text(
        "Subject: Hello {{ name }}\n\n{% for i in range(800) %}{{ company }}{% endfor %}",
        encoding="utf-8",
    )
    monkeypatch.setattr(config, "SENDER_EMAIL", "sender@example.com")
    monkeypatch.setattr(config, "APP_PASSWORD", "app-pass-1234")
    sent_calls: list[str] = []
    monkeypatch.setattr(
        "backend.campaigns.sender.send_email_smtp",
        lambda *a, **kw: sent_calls.append("called"),
    )

    c_resp = client.post(
        "/api/campaigns",
        headers=csrf_headers,
        json={
            "name": "Send Cap Check",
            "recipients": [{"email": "big@corp.com", "name": "Big", "company": "C" * 200}],
        },
    )
    assert c_resp.status_code == 201
    cid = c_resp.get_json()["id"]

    send_resp = client.post(f"/api/campaigns/{cid}/send", headers=csrf_headers)
    assert send_resp.status_code == 400
    assert sent_calls == []


def test_failed_requests_validate_before_storage_mutation_leaving_json_byte_identical(
    client, csrf_headers, monkeypatch
):
    """Invalid requests fail before touching STORAGE_LOCK or modifying campaigns.json / emails.json."""
    save_campaigns(
        [
            {
                "id": 1001,
                "name": "Existing Campaign",
                "status": "draft",
                "recipients": [{"email": "keep@example.com", "name": "Keep"}],
                "emails": [],
                "stats": {"total": 1, "sent": 0, "failed": 0, "opened": 0, "replied": 0},
            }
        ]
    )
    save_emails(
        {
            "inbox": [{"id": "in_1", "subject": "Keep Inbox", "read": False, "starred": False}],
            "sent": [],
            "drafts": [{"id": "dr_1", "subject": "Keep Draft"}],
        }
    )

    campaigns_path = Path(config.CAMPAIGNS_FILE)
    emails_path = Path(config.EMAILS_FILE)
    before_campaigns_bytes = campaigns_path.read_bytes()
    before_emails_bytes = emails_path.read_bytes()

    # Spy on _StorageReentrantLock.__enter__ to prove invalid requests fail BEFORE acquiring STORAGE_LOCK!
    lock_acquisitions = {"count": 0}
    from backend import storage as storage_mod

    real_enter = storage_mod._StorageReentrantLock.__enter__

    def _counted_enter(self):
        lock_acquisitions["count"] += 1
        return real_enter(self)

    monkeypatch.setattr(storage_mod._StorageReentrantLock, "__enter__", _counted_enter)

    # Trigger invalid requests across state-changing endpoints
    assert (
        client.post(
            "/api/campaigns",
            headers=csrf_headers,
            json={"name": "Bad", "recipients": [], "attachResume": "not-a-bool"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/emails/in_1/read",
            headers=csrf_headers,
            json={"read": "not-a-bool"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/compose/send",
            headers=csrf_headers,
            json={"to": "bad-email", "subject": "Hi", "body": "x" * 200_000},
        ).status_code
        == 400
    )
    assert (
        client.delete(
            "/api/campaigns/1001",
            data=b"X" * (config.MAX_SMALL_JSON_BYTES + 10),
            headers=csrf_headers,
        ).status_code
        == 413
    )

    assert lock_acquisitions["count"] == 0
    assert campaigns_path.read_bytes() == before_campaigns_bytes
    assert emails_path.read_bytes() == before_emails_bytes
