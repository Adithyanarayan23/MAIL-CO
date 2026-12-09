"""Sandboxed Jinja2 email templates: rendering environment, save-time
validation with sample data, and Gmail subject-pattern extraction.
"""

import re
from typing import Any

from jinja2 import TemplateError, TemplateSyntaxError, Undefined
from jinja2.sandbox import SandboxedEnvironment, SecurityError

from backend import config

# Shared sandboxed Jinja2 environment. Default Undefined keeps rendering identical to the
# previous jinja2.Template behavior while blocking unsafe attribute access.
_SANDBOXED_JINJA_ENV = SandboxedEnvironment(undefined=Undefined, autoescape=False)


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
    """Return an error message if content is not a valid, renderable template, else None.

    Checks syntax (reporting the exact line number) and trial-renders with sample recipient
    data, with and without a resume attached, to catch sandbox and runtime errors.
    """
    if not isinstance(content, str):
        return "Template content must be a string"
    try:
        template = _SANDBOXED_JINJA_ENV.from_string(content)
    except TemplateSyntaxError as exc:
        return f"Template syntax error on line {exc.lineno}: {exc.message}"
    for resume_attached in (True, False):
        try:
            template.render(**_TEMPLATE_SAMPLE_RECIPIENT, resume_attached=resume_attached)
        except SecurityError as exc:
            return f"Template uses a disallowed operation: {exc}"
        except (TemplateError, TypeError, ValueError, ArithmeticError) as exc:
            return f"Template failed to render with sample data: {exc}"
    return None
