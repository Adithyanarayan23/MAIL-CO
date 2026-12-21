"""Sandboxed Jinja2 email templates: AST complexity validation, bounded expression
operators/filters/string methods, save-time validation with sample data, output-size
caps, and Gmail subject-pattern extraction.

Resource-Exhaustion Honesty Note:
    Bounding template UTF-8 source bytes (64 KB), AST node count, loop nesting depth,
    `range()`, binary `+`/`*`/`**`/`%` operators, padding/wrapping filters, `str` methods,
    and rendered output UTF-8 bytes (100 KB) eliminates unbounded memory amplification and
    external template inclusion, **but does not enforce a preemptive wall-clock CPU-time
    interrupt**. Within the bounded iteration budget (e.g., `1000 * 1000` nested loop steps),
    a template can still consume finite CPU time on the request/send thread.
"""

from __future__ import annotations

import operator
import re
from typing import Any, Callable

from jinja2 import TemplateError, TemplateSyntaxError, Undefined, nodes
from jinja2.filters import (
    do_center,
    do_format,
    do_indent,
    do_replace,
    do_truncate,
    do_wordwrap,
)
from jinja2.sandbox import SandboxedEnvironment, SecurityError

from backend import config


class TemplateOutputLimitError(TemplateError):
    """Raised when a Jinja2 template exceeds rendered byte, repetition, AST, or range bounds."""


_PRINTF_WIDTH_RE = re.compile(
    r"%(?:\([^)]*\))?[#0\- +]*(?P<width>\d+|\*)?(?:\.(?P<prec>\d+|\*))?[hlL]?[diouxXeEfFgGcrsab]"
)
_FORMAT_WIDTH_RE = re.compile(
    r"\{[^{}]*:(?:[^{}]*?)(?P<width>\d+)(?:\.(?P<prec>\d+))?[A-Za-z%]?\}"
)

_DISALLOWED_AST_NODES = (
    nodes.Include,
    nodes.Import,
    nodes.FromImport,
    nodes.Extends,
)


def _check_utf8_size(value: Any, *, max_bytes: int, label: str = "Template string") -> Any:
    """Reject intermediate string/bytes values exceeding `max_bytes` UTF-8 bytes."""
    if isinstance(value, str):
        # Quick char-count fast path before UTF-8 encode when ASCII-sized or clearly oversized.
        if len(value) > max_bytes or len(value.encode("utf-8")) > max_bytes:
            raise SecurityError(f"{label} exceeds maximum allowed size of {max_bytes} UTF-8 bytes")
    elif isinstance(value, (bytes, bytearray)):
        if len(value) > max_bytes:
            raise SecurityError(f"{label} exceeds maximum allowed size of {max_bytes} bytes")
    return value


def _validate_printf_format_spec(fmt: str, right: Any, *, max_width: int) -> None:
    """Reject `%` printf width/precision specifiers (`'%10000000s'`) before Python allocates padding."""
    star_ints: list[int] = []
    if isinstance(right, tuple):
        star_ints = [x for x in right if isinstance(x, int) and not isinstance(x, bool)]
    elif isinstance(right, int) and not isinstance(right, bool):
        star_ints = [right]

    for match in _PRINTF_WIDTH_RE.finditer(fmt):
        for group_name in ("width", "prec"):
            token = match.group(group_name)
            if not token:
                continue
            if token == "*":
                if any(abs(v) > max_width for v in star_ints):
                    raise SecurityError("Template printf dynamic width exceeds allowed bounds")
            elif int(token) > max_width:
                raise SecurityError("Template printf width specifier exceeds allowed bounds")


def _validate_brace_format_spec(fmt: str, *, max_width: int) -> None:
    """Reject `str.format` width/precision specifiers (`'{:>10000000}'`) before allocation."""
    for match in _FORMAT_WIDTH_RE.finditer(fmt):
        for group_name in ("width", "prec"):
            token = match.group(group_name)
            if token and int(token) > max_width:
                raise SecurityError("Template format width specifier exceeds allowed bounds")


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


def _require_bounded_width(raw_val: Any, *, max_limit: int, name: str) -> int:
    if isinstance(raw_val, bool) or not isinstance(raw_val, int):
        raise SecurityError(f"{name} must be an integer")
    if raw_val < 0 or raw_val > max_limit:
        raise SecurityError(f"{name} exceeds maximum allowed bound of {max_limit}")
    return raw_val


def _wrap_str_method(target: str, method_name: str) -> Callable[..., Any]:
    """Return a size-bounded wrapper around amplification-prone `str` methods."""

    def _wrapper(*args: Any, **kwargs: Any) -> Any:
        max_out_bytes = int(config.MAX_RENDERED_EMAIL_BYTES)
        max_width = int(config.MAX_TEMPLATE_FILTER_WIDTH)

        if method_name in ("center", "ljust", "rjust", "zfill"):
            if not args:
                raise TypeError(f"str.{method_name}() requires a width argument")
            _require_bounded_width(args[0], max_limit=max_width, name=f"str.{method_name} width")
            result = getattr(target, method_name)(*args, **kwargs)
            return _check_utf8_size(result, max_bytes=max_out_bytes, label=f"str.{method_name} result")

        if method_name in ("format", "format_map"):
            _validate_brace_format_spec(target, max_width=max_width)
            result = getattr(target, method_name)(*args, **kwargs)
            return _check_utf8_size(result, max_bytes=max_out_bytes, label=f"str.{method_name} result")

        if method_name == "replace":
            if len(args) >= 2 and isinstance(args[0], str) and isinstance(args[1], str):
                old_s, new_s = args[0], args[1]
                count_arg = args[2] if len(args) >= 3 else -1
                occurrences = target.count(old_s) if old_s else (len(target) + 1)
                if isinstance(count_arg, int) and not isinstance(count_arg, bool) and count_arg >= 0:
                    occurrences = min(occurrences, count_arg)
                delta = len(new_s.encode("utf-8")) - len(old_s.encode("utf-8"))
                projected = len(target.encode("utf-8")) + max(0, occurrences * delta)
                if projected > max_out_bytes:
                    raise SecurityError("str.replace() result exceeds rendered size limit")
            result = target.replace(*args, **kwargs)
            return _check_utf8_size(result, max_bytes=max_out_bytes, label="str.replace result")

        if method_name == "join":
            if args:
                items = list(args[0])
                max_items = int(config.MAX_TEMPLATE_RANGE_ITEMS)
                if len(items) > max_items:
                    raise SecurityError("str.join() sequence exceeds maximum allowed items")
                sep_bytes = len(target.encode("utf-8"))
                total = 0
                for idx, item in enumerate(items):
                    if not isinstance(item, str):
                        raise TypeError("sequence item: expected str instance")
                    total += len(item.encode("utf-8")) + (sep_bytes if idx > 0 else 0)
                    if total > max_out_bytes:
                        raise SecurityError("str.join() result exceeds rendered size limit")
                return target.join(items)

        if method_name == "expandtabs":
            tabsize = args[0] if args else 8
            _require_bounded_width(tabsize, max_limit=64, name="str.expandtabs tabsize")
            result = target.expandtabs(*args, **kwargs)
            return _check_utf8_size(result, max_bytes=max_out_bytes, label="str.expandtabs result")

        result = getattr(target, method_name)(*args, **kwargs)
        return _check_utf8_size(result, max_bytes=max_out_bytes)

    return _wrapper


def _bounded_filter_center(value: Any, width: Any = 80) -> str:
    max_width = int(config.MAX_TEMPLATE_FILTER_WIDTH)
    max_out = int(config.MAX_RENDERED_EMAIL_BYTES)
    w = _require_bounded_width(width, max_limit=max_width, name="center filter width")
    return _check_utf8_size(do_center(str(value), width=w), max_bytes=max_out, label="center filter")


def _bounded_filter_indent(
    s: Any,
    width: Any = 4,
    first: bool = False,
    blank: bool = False,
) -> str:
    max_width = int(config.MAX_TEMPLATE_FILTER_WIDTH)
    max_out = int(config.MAX_RENDERED_EMAIL_BYTES)
    if isinstance(width, str):
        _check_utf8_size(width, max_bytes=max_width, label="indent filter prefix")
        indent_unit_bytes = len(width.encode("utf-8"))
        safe_width: int | str = width
    else:
        safe_width = _require_bounded_width(width, max_limit=max_width, name="indent filter width")
        indent_unit_bytes = safe_width
    text = str(s)
    line_count = text.count("\n") + 1
    if len(text.encode("utf-8")) + (line_count * indent_unit_bytes) > max_out:
        raise SecurityError("indent filter result exceeds rendered size limit")
    return _check_utf8_size(
        do_indent(text, width=safe_width, first=bool(first), blank=bool(blank)),
        max_bytes=max_out,
        label="indent filter",
    )


def _bounded_filter_wordwrap(
    environment: Any,
    s: Any,
    width: Any = 79,
    break_long_words: bool = True,
    wrapstring: str | None = None,
    break_on_hyphens: bool = True,
) -> str:
    max_width = int(config.MAX_TEMPLATE_FILTER_WIDTH)
    max_out = int(config.MAX_RENDERED_EMAIL_BYTES)
    w = _require_bounded_width(width, max_limit=max_width, name="wordwrap filter width")
    if w < 1:
        raise SecurityError("wordwrap filter width must be >= 1")
    if wrapstring is not None:
        if not isinstance(wrapstring, str):
            raise SecurityError("wordwrap wrapstring must be a string")
        _check_utf8_size(wrapstring, max_bytes=256, label="wordwrap wrapstring")
    res = do_wordwrap(
        environment,
        str(s),
        width=w,
        break_long_words=bool(break_long_words),
        wrapstring=wrapstring,
        break_on_hyphens=bool(break_on_hyphens),
    )
    return _check_utf8_size(res, max_bytes=max_out, label="wordwrap filter")


def _bounded_filter_truncate(
    environment: Any,
    s: Any,
    length: Any = 255,
    killwords: bool = False,
    end: str = "...",
    leeway: Any = None,
) -> str:
    max_out = int(config.MAX_RENDERED_EMAIL_BYTES)
    length_int = _require_bounded_width(length, max_limit=max_out, name="truncate filter length")
    if not isinstance(end, str) or len(end.encode("utf-8")) > 256:
        raise SecurityError("truncate filter end marker exceeds allowed size")
    leeway_int = (
        None
        if leeway is None
        else _require_bounded_width(leeway, max_limit=1024, name="truncate filter leeway")
    )
    res = do_truncate(
        environment,
        str(s),
        length=length_int,
        killwords=bool(killwords),
        end=end,
        leeway=leeway_int,
    )
    return _check_utf8_size(res, max_bytes=max_out, label="truncate filter")


def _bounded_filter_format(value: Any, *args: Any, **kwargs: Any) -> str:
    max_width = int(config.MAX_TEMPLATE_FILTER_WIDTH)
    max_out = int(config.MAX_RENDERED_EMAIL_BYTES)
    fmt = str(value)
    _validate_printf_format_spec(fmt, args if args else kwargs, max_width=max_width)
    _validate_brace_format_spec(fmt, max_width=max_width)
    res = do_format(fmt, *args, **kwargs)
    return _check_utf8_size(res, max_bytes=max_out, label="format filter")


def _bounded_filter_replace(
    environment: Any, s: Any, old: Any, new: Any, count: Any = None
) -> str:
    max_out = int(config.MAX_RENDERED_EMAIL_BYTES)
    target = str(s)
    old_s = str(old)
    new_s = str(new)
    _check_utf8_size(target, max_bytes=max_out, label="replace input")
    _check_utf8_size(new_s, max_bytes=max_out, label="replace replacement")
    occurrences = target.count(old_s) if old_s else (len(target) + 1)
    if count is not None:
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise SecurityError("replace filter count must be a non-negative integer")
        occurrences = min(occurrences, count)
    delta = len(new_s.encode("utf-8")) - len(old_s.encode("utf-8"))
    if len(target.encode("utf-8")) + max(0, occurrences * delta) > max_out:
        raise SecurityError("replace filter result exceeds rendered size limit")
    res = do_replace(environment, target, old_s, new_s, count)
    return _check_utf8_size(res, max_bytes=max_out, label="replace filter")


_INTERCEPTED_STR_METHODS = frozenset(
    {"center", "ljust", "rjust", "zfill", "format", "format_map", "replace", "join", "expandtabs"}
)


class _BoundedSandboxedEnvironment(SandboxedEnvironment):
    """Sandboxed Jinja2 environment intercepting memory-amplifying operators, filters, and methods."""

    intercepted_binops = frozenset({"+", "*", "**", "%"})

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.globals["range"] = _bounded_range
        self.filters["center"] = _bounded_filter_center
        self.filters["indent"] = _bounded_filter_indent
        self.filters["wordwrap"] = _bounded_filter_wordwrap
        self.filters["truncate"] = _bounded_filter_truncate
        self.filters["format"] = _bounded_filter_format
        self.filters["replace"] = _bounded_filter_replace

    def getattr(self, obj: Any, attribute: str) -> Any:
        if isinstance(obj, str) and attribute in _INTERCEPTED_STR_METHODS:
            if not self.is_safe_attribute(obj, attribute, getattr(obj, attribute)):
                return self.unsafe_undefined(obj, attribute)
            return _wrap_str_method(obj, attribute)
        return super().getattr(obj, attribute)

    def call_binop(self, context: Any, op: str, left: Any, right: Any) -> Any:
        max_out_bytes = int(config.MAX_RENDERED_EMAIL_BYTES)
        max_items = int(config.MAX_TEMPLATE_RANGE_ITEMS)
        max_width = int(config.MAX_TEMPLATE_FILTER_WIDTH)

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
            return _check_utf8_size(operator.mul(left, right), max_bytes=max_out_bytes)

        if op == "+":
            if isinstance(left, str) and isinstance(right, str):
                if len(left.encode("utf-8")) + len(right.encode("utf-8")) > max_out_bytes:
                    raise SecurityError("Template string concatenation exceeds rendered size limit")
            elif isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
                if len(left) + len(right) > max_items:
                    raise SecurityError("Template sequence concatenation exceeds maximum allowed items")
            return _check_utf8_size(operator.add(left, right), max_bytes=max_out_bytes)

        if op == "**":
            if (
                isinstance(left, (int, float))
                and isinstance(right, (int, float))
                and abs(right) > 64
            ):
                raise SecurityError("Template exponentiation exceeds safe numeric bounds")
            return operator.pow(left, right)

        if op == "%":
            if isinstance(left, str):
                _validate_printf_format_spec(left, right, max_width=max_width)
                res = operator.mod(left, right)
                return _check_utf8_size(res, max_bytes=max_out_bytes, label="Template printf result")
            return operator.mod(left, right)

        return super().call_binop(context, op, left, right)


def validate_template_ast(source: str) -> nodes.Template:
    """Parse `source` and enforce AST node-count, loop-depth, and external-tag restrictions.

    Iteratively traverses the Jinja2 AST (no Python call-stack recursion) to reject:
        - External loader directives: `{% include %}`, `{% import %}`, `{% from ... import %}`,
          and `{% extends %}` (no legitimate single-file outreach template uses multi-file loading).
        - Excessive AST size (`> config.MAX_TEMPLATE_AST_NODES`, default 1,500 nodes).
        - Excessive `{% for %}` loop nesting (`> config.MAX_TEMPLATE_LOOP_DEPTH`, default 3 levels).
    Preserves `{% set %}`, `{% if %}`, bounded `{% for %}` (`<= 3` deep), and in-file `{% macro %}`.
    """
    ast = _SANDBOXED_JINJA_ENV.parse(source)
    max_nodes = int(config.MAX_TEMPLATE_AST_NODES)
    max_loop_depth = int(config.MAX_TEMPLATE_LOOP_DEPTH)

    total_nodes = 0
    stack: list[tuple[nodes.Node, int]] = [(ast, 0)]
    while stack:
        node, loop_depth = stack.pop()
        total_nodes += 1
        if total_nodes > max_nodes:
            raise SecurityError(
                f"Template exceeds maximum complexity of {max_nodes} syntax nodes"
            )
        if isinstance(node, _DISALLOWED_AST_NODES):
            tag_name = type(node).__name__.lower()
            raise SecurityError(
                f"Template directive '{tag_name}' is not permitted in single-file email templates"
            )
        next_loop_depth = loop_depth + (1 if isinstance(node, nodes.For) else 0)
        if next_loop_depth > max_loop_depth:
            raise SecurityError(
                f"Template exceeds maximum loop nesting depth of {max_loop_depth}"
            )
        for child in node.iter_child_nodes():
            stack.append((child, next_loop_depth))

    return ast


# Shared sandboxed Jinja2 environment. Default Undefined keeps rendering identical to the
# previous jinja2.Template behavior while blocking unsafe attribute access and memory bombs.
_SANDBOXED_JINJA_ENV = _BoundedSandboxedEnvironment(undefined=Undefined, autoescape=False)


def compile_validated_template(source: str) -> Any:
    """Validate `source` AST complexity/directives and compile into a sandboxed Jinja2 Template."""
    ast = validate_template_ast(source)
    code = _SANDBOXED_JINJA_ENV.compile(ast)
    return _SANDBOXED_JINJA_ENV.template_class.from_code(
        _SANDBOXED_JINJA_ENV, code, _SANDBOXED_JINJA_ENV.globals, None
    )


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
        3. Jinja2 syntax and AST complexity validation (`<= 1,500` nodes, `<= 3` nested `for` loops,
           no `include` / `import` / `from` / `extends`).
        4. Bounded trial rendering (`render_template_bounded`) with sample recipient data, with
           and without a resume attached, catching sandbox violations, intermediate string/filter
           amplification, and output-size amplification.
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
        template = compile_validated_template(content)
    except TemplateSyntaxError as exc:
        return f"Template syntax error on line {exc.lineno}: {exc.message}"
    except SecurityError as exc:
        return str(exc) or "Template uses a disallowed or resource-excessive operation"
    except RecursionError:
        return "Template exceeds maximum allowed nesting depth"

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
        except (
            TemplateError,
            TypeError,
            ValueError,
            ArithmeticError,
            OverflowError,
            RecursionError,
        ):
            return "Template failed to render with sample data"
    return None
