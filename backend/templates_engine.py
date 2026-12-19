"""Sandboxed Jinja2 email templates: bounded rendering environment, save-time
validation with sample data, output-size caps, and Gmail subject-pattern extraction.
"""

from __future__ import annotations

import operator
import re
from typing import Any

from jinja2 import TemplateError, TemplateSyntaxError, Undefined
from jinja2.sandbox import SandboxedEnvironment, SecurityError

from backend import config


class TemplateOutputLimitError(TemplateError):
    """Raised when a Jinja2 template exceeds rendered byte, repetition, or range bounds."""


def _bounded_range(*args: Any) -> range:
    """Bounded replacement for Jinja2's `range()` capping total iterations at MAX_TEMPLATE_RANGE_ITEMS."""
    if not (1 <= len(args) <= 3):
        raise TypeError("range() expects 1 to 3 integer arguments")
    int_args: list[int] = []
    for arg in args:
        if isinstance(arg, bool) or not isinstance(arg, int):
            raise TypeError("range() arguments must be integers")
        int_args.append(arg)
    rng = range(*int_args)
    max_items = int(config.MAX_TEMPLATE_RANGE_ITEMS)
    if len(rng) > max_items:
        raise SecurityError(f"range() exceeds maximum allowed length of {max_items}")
    return rng


class _BoundedSandboxedEnvironment(SandboxedEnvironment):
    """Sandboxed Jinja2 environment intercepting large `*`, `+`, and `**` memory amplifications."""

    intercepted_binops = frozenset({"+", "*", "**"})

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.globals["range"] = _bounded_range

    def call_binop(self, context: Any, op: str, left: Any, right: Any) -> Any:
        max_out_bytes = int(config.MAX_RENDERED_EMAIL_BYTES)
        max_items = int(config.MAX_TEMPLATE_RANGE_ITEMS)

        if op == "*":
            if isinstance(left, (str, bytes)) and isinstance(right, int) and not isinstance(right, bool):
                if right > 0:
                    unit_bytes = len(left.encode("utf-8")) if isinstance(left, str) else len(left)
                    if unit_bytes * right > max_out_bytes:
                        raise SecurityError("Template string repetition exceeds rendered size limit")
            elif isinstance(right, (str, bytes)) and isinstance(left, int) and not isinstance(left, bool):
                if left > 0:
                    unit_bytes = len(right.encode("utf-8")) if isinstance(right, str) else len(right)
                    if unit_bytes * left > max_out_bytes:
                        raise SecurityError("Template string repetition exceeds rendered size limit")
            elif isinstance(left, (list, tuple)) and isinstance(right, int) and not isinstance(right, bool):
                if right > 0 and len(left) * right > max_items:
                    raise SecurityError("Template sequence repetition exceeds maximum allowed items")
            elif isinstance(right, (list, tuple)) and isinstance(left, int) and not isinstance(left, bool):
                if left > 0 and len(right) * left > max_items:
                    raise SecurityError("Template sequence repetition exceeds maximum allowed items")
            return operator.mul(left, right)

        if op == "+":
            if isinstance(left, str) and isinstance(right, str):
                if len(left.encode("utf-8")) + len(right.encode("utf-8")) > max_out_bytes:
                    raise SecurityError("Template string concatenation exceeds rendered size limit")
            elif isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
                if len(left) + len(right) > max_items:
                    raise SecurityError("Template sequence concatenation exceeds maximum allowed items")
            return operator.add(left, right)

        if op == "**":
            if (
                isinstance(left, (int, float))
                and isinstance(right, (int, float))
                and abs(right) > 64
            ):
                raise SecurityError("Template exponentiation exceeds safe numeric bounds")
            return operator.pow(left, right)

        return super().call_binop(context, op, left, right)


# Shared sandboxed Jinja2 environment. Default Undefined keeps rendering identical to the
# previous jinja2.Template behavior while blocking unsafe attribute access and memory bombs.
_SANDBOXED_JINJA_ENV = _BoundedSandboxedEnvironment(undefined=Undefined, autoescape=False)


def render_template_bounded(
    compiled_template: Any,
    context: dict[str, Any],
    *,
    max_utf8_bytes: int | None = None,
    extra_allowance_bytes: int = 0,
) -> str:
    """Incrementally render `compiled_template` via `.generate()`, aborting immediately if output
    exceeds `max_utf8_bytes` (default `config.MAX_RENDERED_EMAIL_BYTES`) in UTF-8 bytes.
    """
    base_cap = int(
        config.MAX_RENDERED_EMAIL_BYTES if max_utf8_bytes is None else max_utf8_bytes
    )
    byte_cap = max(1, base_cap + max(0, int(extra_allowance_bytes)))

    pieces: list[str] = []
    total_utf8_bytes = 0
    for chunk in compiled_template.generate(**context):
        text_chunk = chunk if isinstance(chunk, str) else str(chunk)
        total_utf8_bytes += len(text_chunk.encode("utf-8"))
        if total_utf8_bytes > byte_cap:
            raise TemplateOutputLimitError(
                f"Rendered email output exceeds maximum allowed size of {base_cap} UTF-8 bytes"
            )
        pieces.append(text_chunk)
    return "".join(pieces)


def extract_template_subject_pattern() -> str:
    """Extract static keywords from the template's Subject line for Gmail inbox reply matching.

    Gmail's search syntax does not evaluate Jinja2 variables, so {{ ... }} placeholders and
    punctuation are stripped to leave the literal subject stem (falling back to 'Internship
    Application').
    """
    try:
        with open(config.EMAIL_TEMPLATE_FILE, "r", encoding="utf-8") as f:
            template_content = f.read()
        # Extract subject line (first line after "Subject:")
        if "Subject:" in template_content:
            subject_line = template_content.split("Subject:")[1].split("\n")[0].strip()
            # Remove template variables to create pattern
            # Gmail search doesn't support regex, so we just use the static parts
            clean_subject = re.sub(r"\{\{.*?\}\}", " ", subject_line)
            # Remove special characters that might confuse search
            clean_subject = re.sub(r"[^\w\s-]", " ", clean_subject)
            # Remove extra whitespace
            pattern = " ".join(clean_subject.split())
            return pattern
    except OSError:
        pass
    return "Internship Application"


_TEMPLATE_SAMPLE_RECIPIENT = {
    "interest": "AI and Web Development",
    "skills": "Python, Machine Learning, and Web Development",
    "name": "Sample Name",
    "Name": "Sample Name",
    "company_name": "Sample Company",
    "company": "Sample Company",
    "Company": "Sample Company",
    "position": "Sample Position",
    "Position": "Sample Position",
    "industry": "Sample Industry",
    "Industry": "Sample Industry",
    "location": "Sample Location",
    "Location": "Sample Location",
}


def _validate_template_source(content: Any) -> str | None:
    """Return an error message if content is not a valid, bounded, renderable template, else None.

    Enforces:
        1. String type and non-NUL / safe control-character content.
        2. Maximum UTF-8 template source size (`config.MAX_TEMPLATE_BYTES` = 65,536 bytes).
        3. Jinja2 syntax validation (reporting exact line numbers).
        4. Bounded trial rendering (`render_template_bounded`) with sample recipient data, with
           and without a resume attached, catching sandbox violations and output-size amplification.
    """
    if not isinstance(content, str):
        return "Template content must be a string"
    if "\x00" in content:
        return "Template content contains disallowed NUL characters"
    for ch in content:
        code = ord(ch)
        if (code < 0x20 and ch not in ("\t", "\n", "\r")) or code == 0x7F:
            return "Template content contains disallowed control characters"

    max_tpl_bytes = int(config.MAX_TEMPLATE_BYTES)
    if len(content.encode("utf-8")) > max_tpl_bytes:
        return f"Template exceeds maximum allowed size of 64 KB ({max_tpl_bytes} UTF-8 bytes)"

    try:
        template = _SANDBOXED_JINJA_ENV.from_string(content)
    except TemplateSyntaxError as exc:
        return f"Template syntax error on line {exc.lineno}: {exc.message}"
    for resume_attached in (True, False):
        render_ctx = dict(_TEMPLATE_SAMPLE_RECIPIENT, resume_attached=resume_attached)
        try:
            render_template_bounded(template, render_ctx)
        except TemplateOutputLimitError:
            return (
                "Template rendered output exceeds maximum allowed size of "
                f"{int(config.MAX_RENDERED_EMAIL_BYTES) // 1024} KB"
            )
        except SecurityError:
            return "Template uses a disallowed or resource-excessive operation"
        except (TemplateError, TypeError, ValueError, ArithmeticError, OverflowError):
            return "Template failed to render with sample data"
    return None
