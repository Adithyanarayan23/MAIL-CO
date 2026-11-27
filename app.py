from flask import Flask, request, jsonify, send_file
from flask_cors import CORS
import pandas as pd
from jinja2 import Template, TemplateError
import smtplib
import time
import random
import os
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
from dotenv import load_dotenv, dotenv_values
from pathlib import Path
import atexit
import copy
import json
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

if os.name == 'nt':
    import msvcrt
else:
    import fcntl
# Removed Gemini imports
# Removed PyPDF2 import
# Removed scraping imports
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
import base64
from email import message_from_bytes
import email.utils

# Load environment variables
load_dotenv()

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16 MB max upload size

ALLOWED_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:3001",
    "http://127.0.0.1:3001",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]
CORS(app, resources={r"/api/*": {"origins": ALLOWED_ORIGINS}})

@app.errorhandler(413)
def request_entity_too_large(error):
    return jsonify({"error": "File too large. Maximum allowed upload size is 16 MB."}), 413

# Configuration
from werkzeug.utils import secure_filename
import re

# Configuration
UPLOAD_FOLDER = 'uploads'
RESUME_FOLDER = 'resumes'
CAMPAIGNS_FILE = 'campaigns.json'
EMAILS_FILE = 'emails.json'
EMAIL_TEMPLATE_FILE = 'email_template.txt'
SCHEDULER_LOCK_FILE = 'scheduler.lock'
SCHEDULER_POLL_INTERVAL_SECONDS = 5
DRAFTS_FOLDER = 'drafts'
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(RESUME_FOLDER, exist_ok=True)
# Removed scraping constants
os.makedirs(DRAFTS_FOLDER, exist_ok=True)

# Email configuration
SENDER_EMAIL = os.getenv("SENDER_EMAIL")
APP_PASSWORD = os.getenv("APP_PASSWORD")
SENDER_NAME = os.getenv("SENDER_NAME", "Adithya Narayan")
_IMPORT_TIME_SENDER_EMAIL = SENDER_EMAIL
_IMPORT_TIME_APP_PASSWORD = APP_PASSWORD
_IMPORT_TIME_SENDER_NAME = SENDER_NAME

def _get_smtp_credentials(default_sender_name="Adithya Narayan"):
    """Retrieve SMTP credentials dynamically from .env / environment while respecting runtime overrides"""
    env_file_vals = dotenv_values(".env") if os.path.exists(".env") else {}

    if SENDER_EMAIL != _IMPORT_TIME_SENDER_EMAIL:
        sender_email = SENDER_EMAIL
    else:
        sender_email = env_file_vals.get("SENDER_EMAIL") or os.getenv("SENDER_EMAIL") or SENDER_EMAIL

    if APP_PASSWORD != _IMPORT_TIME_APP_PASSWORD:
        app_password = APP_PASSWORD
    else:
        app_password = env_file_vals.get("APP_PASSWORD") or os.getenv("APP_PASSWORD") or APP_PASSWORD

    if SENDER_NAME != _IMPORT_TIME_SENDER_NAME:
        sender_name = SENDER_NAME
    else:
        sender_name = env_file_vals.get("SENDER_NAME") or os.getenv("SENDER_NAME") or default_sender_name

    return (
        (sender_email or "").strip() or None,
        (app_password or "").strip() or None,
        (sender_name or "").strip() or default_sender_name,
    )

# Removed Gemini AI configuration
# GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
# if GEMINI_API_KEY:
#     genai.configure(api_key=GEMINI_API_KEY)

# Email sending configuration
DELAY_SECONDS_MIN = 4
DELAY_SECONDS_MAX = 8
BATCH_SIZE = 100
BATCH_BREAK_SECONDS = 300

def _parse_non_negative_int(raw_value, default=3600):
    """Safely parse a non-negative integer setting, falling back to default on invalid values"""
    if raw_value is None or isinstance(raw_value, bool):
        return default
    try:
        parsed = int(str(raw_value).strip())
        return parsed if parsed >= 0 else default
    except (ValueError, TypeError):
        return default

# Scheduled campaign misfire handling configuration:
# Scheduled campaigns overdue within SCHEDULE_MISFIRE_GRACE_SECONDS (default 3600s / 1 hour) execute normally;
# campaigns overdue beyond this grace window are marked 'failed' rather than unexpectedly sending hours late.
SCHEDULE_MISFIRE_GRACE_SECONDS = _parse_non_negative_int(
    os.getenv("SCHEDULE_MISFIRE_GRACE_SECONDS"),
    default=3600,
)
_IMPORT_TIME_MISFIRE_GRACE_SECONDS = SCHEDULE_MISFIRE_GRACE_SECONDS

def _get_misfire_grace_seconds():
    """Retrieve SCHEDULE_MISFIRE_GRACE_SECONDS safely from runtime overrides, environment, or .env"""
    if SCHEDULE_MISFIRE_GRACE_SECONDS != _IMPORT_TIME_MISFIRE_GRACE_SECONDS:
        return _parse_non_negative_int(SCHEDULE_MISFIRE_GRACE_SECONDS, default=3600)
    env_val = os.getenv("SCHEDULE_MISFIRE_GRACE_SECONDS")
    if env_val is not None and str(env_val).strip() != "":
        return _parse_non_negative_int(env_val, default=3600)
    if os.path.exists(".env"):
        dotenv_val = dotenv_values(".env").get("SCHEDULE_MISFIRE_GRACE_SECONDS")
        if dotenv_val is not None and str(dotenv_val).strip() != "":
            return _parse_non_negative_int(dotenv_val, default=3600)
    return _parse_non_negative_int(SCHEDULE_MISFIRE_GRACE_SECONDS, default=3600)

def _utc_now():
    """Return current timezone-aware UTC datetime"""
    return datetime.now(timezone.utc)

def _format_utc_iso(dt):
    """Format a timezone-aware datetime into canonical UTC ISO-8601 string with trailing 'Z'"""
    dt_utc = dt.astimezone(timezone.utc)
    if dt_utc.microsecond:
        return dt_utc.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")

def _validate_timezone_identifier(tz_name):
    """Validate an IANA timezone identifier using Python's zoneinfo database"""
    if not isinstance(tz_name, str):
        raise ValueError("scheduledTimezone must be a valid timezone string")
    cleaned = tz_name.strip()
    if not cleaned or cleaned.startswith("/") or cleaned.startswith("\\") or ".." in cleaned or "\\" in cleaned:
        raise ValueError(f"Invalid timezone identifier: {tz_name}")
    if cleaned.upper() == "UTC":
        return "UTC"
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, KeyError, ValueError, OSError):
        raise ValueError(f"Invalid timezone identifier: {cleaned}")
    return cleaned

def _parse_aware_utc_timestamp(raw_value, field_name="scheduledAt"):
    """Parse an ISO-8601 timestamp requiring an explicit timezone offset/Z and return (dt_utc, original_dt)"""
    if not isinstance(raw_value, str):
        raise ValueError(f"{field_name} must be an ISO-8601 timestamp string")
    cleaned = raw_value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} cannot be empty")
    if "T" not in cleaned and "t" not in cleaned and " " not in cleaned:
        raise ValueError(f"{field_name} must include both date and time with an explicit timezone")

    iso_candidate = cleaned[:-1] + "+00:00" if cleaned.endswith(("Z", "z")) else cleaned
    try:
        parsed_dt = datetime.fromisoformat(iso_candidate)
    except ValueError:
        raise ValueError(f"Invalid ISO-8601 timestamp for {field_name}: {raw_value}")

    if parsed_dt.tzinfo is None or parsed_dt.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware (include explicit UTC offset or 'Z')")

    return parsed_dt.astimezone(timezone.utc), parsed_dt

# Gmail API configuration
SCOPES = ['https://www.googleapis.com/auth/gmail.readonly', 'https://www.googleapis.com/auth/gmail.send', 'https://www.googleapis.com/auth/gmail.modify']
CLIENT_SECRETS_FILE = 'client_secret.json'  # User needs to create this from Google Cloud Console
CREDENTIALS_FILE = 'gmail_credentials.json'

# Shared reentrant lock protecting local JSON read-modify-write operations
STORAGE_LOCK = threading.RLock()

def _atomic_write_json(filepath, data):
    """Atomically write JSON data to filepath using a sibling temporary file and os.replace()"""
    target_path = os.path.abspath(filepath)
    parent_dir = os.path.dirname(target_path) or "."
    os.makedirs(parent_dir, exist_ok=True)

    fd, temp_path = tempfile.mkstemp(
        prefix=f".{os.path.basename(target_path)}.",
        suffix=".tmp",
        dir=parent_dir,
    )
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as tmp_file:
            json.dump(data, tmp_file, indent=2)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(temp_path, target_path)
    except Exception:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
        raise

# Helper functions
def load_campaigns():
    with STORAGE_LOCK:
        if os.path.exists(CAMPAIGNS_FILE):
            with open(CAMPAIGNS_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        return []

def save_campaigns(campaigns):
    with STORAGE_LOCK:
        _atomic_write_json(CAMPAIGNS_FILE, campaigns)

def load_emails():
    """Load emails from storage"""
    with STORAGE_LOCK:
        if os.path.exists(EMAILS_FILE):
            with open(EMAILS_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        return {"inbox": [], "sent": [], "drafts": []}

def save_emails(emails_data):
    """Save emails to storage"""
    with STORAGE_LOCK:
        _atomic_write_json(EMAILS_FILE, emails_data)

def get_gmail_service():
    """Get Gmail API service instance, refreshing expired OAuth tokens when possible"""
    creds = None
    if os.path.exists(CREDENTIALS_FILE):
        try:
            creds = Credentials.from_authorized_user_file(CREDENTIALS_FILE, SCOPES)
        except Exception as e:
            print(f"Error loading Gmail credentials file: {type(e).__name__}")
            return None

    if not creds:
        return None

    if not creds.valid:
        if creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                with open(CREDENTIALS_FILE, 'w') as token_file:
                    token_file.write(creds.to_json())
            except Exception as e:
                print(f"Error refreshing Gmail credentials: {type(e).__name__}")
                return None
        else:
            return None

    try:
        service = build('gmail', 'v1', credentials=creds)
        return service
    except Exception as e:
        print(f"Error building Gmail service: {type(e).__name__}")
        return None

def extract_template_subject_pattern():
    """Extract subject pattern from email template"""
    try:
        with open(EMAIL_TEMPLATE_FILE, "r", encoding="utf-8") as f:
            template_content = f.read()
        # Extract subject line (first line after "Subject:")
        if "Subject:" in template_content:
            subject_line = template_content.split("Subject:")[1].split("\n")[0].strip()
            # Remove template variables to create pattern
            # Gmail search doesn't support regex, so we just use the static parts
            clean_subject = re.sub(r'\{\{.*?\}\}', ' ', subject_line)
            # Remove special characters that might confuse search
            clean_subject = re.sub(r'[^\w\s-]', ' ', clean_subject)
            # Remove extra whitespace
            pattern = ' '.join(clean_subject.split())
            return pattern
    except:
        pass
    return "Internship Application"

# AI functions removed
# def extract_text_from_pdf(pdf_path):
#     """Extract text from PDF file"""
#     try:
#         with open(pdf_path, 'rb') as file:
#             pdf_reader = PyPDF2.PdfReader(file)
#             text = ""
#             for page in pdf_reader.pages:
#                 text += page.extract_text()
#             return text
#     except Exception as e:
#         print(f"Error extracting PDF: {e}")
#         return ""

# def extract_resume_metadata_with_gemini(pdf_path):
#     """Extract resume metadata using Gemini AI"""
#     if not GEMINI_API_KEY:
#         return {
#             "name": "Not available",
#             "education": "Not available",
#             "skills": [],
#             "projects": [],
#             "interests": "Not available"
#         }
    
#     try:
#         # Extract text from PDF
#         resume_text = extract_text_from_pdf(pdf_path)
        
#         if not resume_text:
#             return None
        
#         # Use Gemini to extract metadata
#         model = genai.GenerativeModel('gemini-pro')
#         prompt = f"""Extract the following information from this resume text and return as JSON:
# {{
#     "name": "Full name",
#     "education": "College/University, Year, Major/Degree",
#     "skills": ["skill1", "skill2", ...],
#     "projects": ["project1 description", "project2 description", ...],
#     "interests": "Career interests or professional interests"
# }}

# Resume text:
# {resume_text[:3000]}

# Return only valid JSON, no additional text."""
        
#         response = model.generate_content(prompt)
#         result_text = response.text.strip()
        
#         response = model.generate_content(prompt)
#         result_text = response.text.strip()
        
#         # Robust JSON cleaning
#         try:
#             # Find the first '{' and last '}'
#             start_idx = result_text.find('{')
#             end_idx = result_text.rfind('}')
            
#             if start_idx != -1 and end_idx != -1:
#                 json_str = result_text[start_idx:end_idx+1]
#                 metadata = json.loads(json_str)
#             else:
#                 # If no JSON braces found, force empty structure
#                 raise ValueError("No JSON found in response")
                
#             return metadata
#         except Exception as e:
#             print(f"JSON parsing error: {str(e)}\nRaw text: {result_text}")
#             return {
#                 "name": "Extraction Failed",
#                 "education": "Could not extract",
#                 "skills": ["Manual entry required"],
#                 "projects": [],
#                 "interests": "Please upload again or edit manually"
#             }
#     except Exception as e:
#         print(f"Error extracting metadata with Gemini: {e}")
#         return {
#             "name": "Error extracting",
#             "education": "Error extracting",
#             "skills": [],
#             "projects": [],
#             "interests": "Error extracting"
#         }

def _format_file_size(file_size):
    """Format byte count into a consistent user-friendly size string"""
    if file_size < 1024:
        return f"{file_size} B"
    if file_size < 1024 * 1024:
        return f"{file_size / 1024:.1f} KB"
    return f"{file_size / (1024 * 1024):.2f} MB"

def _resolve_safe_resume_path(filename):
    """Resolve a PDF filename strictly inside RESUME_FOLDER, or return None"""
    safe_name = secure_filename(filename or "")
    if not safe_name or not safe_name.lower().endswith('.pdf'):
        return None
    resume_dir = os.path.abspath(RESUME_FOLDER)
    candidate = os.path.abspath(os.path.join(resume_dir, safe_name))
    if not candidate.startswith(resume_dir + os.sep):
        return None
    return candidate

def _list_resume_files():
    """Return full paths of all valid PDF files strictly inside RESUME_FOLDER"""
    resume_dir = os.path.abspath(RESUME_FOLDER)
    if not os.path.isdir(resume_dir):
        return []
    files = []
    for entry in os.listdir(resume_dir):
        if not entry.lower().endswith('.pdf'):
            continue
        full_path = os.path.abspath(os.path.join(resume_dir, entry))
        if full_path.startswith(resume_dir + os.sep) and os.path.isfile(full_path):
            files.append(full_path)
    return files

def _get_active_resume_path():
    """Return full path to the currently active PDF resume, or None"""
    resumes = _list_resume_files()
    if not resumes:
        return None
    return max(resumes, key=os.path.getmtime)

def send_email_smtp(receiver_email, subject, body, attachment_path=None):
    """Send email via SMTP using dynamically loaded credentials"""
    sender_email, app_password, sender_name = _get_smtp_credentials()
    if not sender_email or not app_password:
        raise RuntimeError("Email credentials not configured")

    msg = MIMEMultipart()
    msg["From"] = f"{sender_name} <{sender_email}>"
    msg["To"] = receiver_email
    msg["Subject"] = subject
    msg.attach(MIMEText(body, "plain"))

    if attachment_path is not None:
        if not os.path.isfile(attachment_path):
            raise FileNotFoundError("Requested attachment file was not found")
        with open(attachment_path, "rb") as f:
            part = MIMEBase("application", "octet-stream")
            part.set_payload(f.read())
        encoders.encode_base64(part)
        part.add_header("Content-Disposition", f'attachment; filename="{Path(attachment_path).name}"')
        msg.attach(part)

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(sender_email, app_password)
        server.sendmail(sender_email, receiver_email, msg.as_string())

# API Routes

@app.route('/api/health', methods=['GET'])
def health():
    return jsonify({"status": "ok"})

@app.route('/api/resume/upload', methods=['POST'])
def upload_resume():
    """Upload active PDF resume, replacing any previous active resume"""
    if 'file' not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files['file']
    if not file or not file.filename or file.filename.strip() == '':
        return jsonify({"error": "No file selected"}), 400

    target_path = _resolve_safe_resume_path(file.filename)
    if not target_path:
        return jsonify({"error": "Invalid file type. Only PDF allowed"}), 400

    # Verify PDF magic header bytes (%PDF-) before modifying existing files
    header = file.stream.read(5)
    file.stream.seek(0)
    if header != b'%PDF-':
        return jsonify({"error": "Invalid PDF file content"}), 400

    os.makedirs(RESUME_FOLDER, exist_ok=True)
    temp_path = os.path.abspath(os.path.join(RESUME_FOLDER, f".upload_{int(time.time() * 1000)}.tmp"))
    try:
        file.save(temp_path)
        file_size = os.path.getsize(temp_path)
        if file_size == 0:
            os.remove(temp_path)
            return jsonify({"error": "Uploaded PDF file is empty"}), 400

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

    return jsonify({
        "success": True,
        "name": filename,
        "filename": filename,
        "filepath": os.path.join(RESUME_FOLDER, filename),
        "size": _format_file_size(file_size),
        "uploadedAt": uploaded_at,
        "metadata": None
    })

@app.route('/api/resume', methods=['GET'])
def get_resume():
    """Get current active resume info"""
    active_path = _get_active_resume_path()
    if active_path:
        filename = os.path.basename(active_path)
        file_size = os.path.getsize(active_path)
        uploaded_at = datetime.fromtimestamp(os.path.getmtime(active_path)).isoformat()

        return jsonify({
            "name": filename,
            "filename": filename,
            "filepath": os.path.join(RESUME_FOLDER, filename),
            "size": _format_file_size(file_size),
            "uploadedAt": uploaded_at,
            "metadata": None
        })

    return jsonify({"error": "No resume found"}), 404

@app.route('/api/resume/<filename>', methods=['DELETE'])
def delete_resume(filename):
    """Delete active resume and clear any orphaned resume PDFs"""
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

@app.route('/api/campaigns', methods=['GET'])
def get_campaigns():
    """Get all campaigns"""
    campaigns = load_campaigns()
    return jsonify(campaigns)

@app.route('/api/campaigns', methods=['POST'])
def create_campaign():
    """Create a new draft or scheduled campaign"""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}

    campaign_name = _clean_cell_value(data.get("name"))
    if not campaign_name:
        return jsonify({"error": "Campaign name is required"}), 400

    normalized_recipients = _normalize_recipients_list(data.get("recipients", []))
    if not normalized_recipients:
        return jsonify({"error": "At least one valid recipient email is required"}), 400

    has_scheduled_at = "scheduledAt" in data and data.get("scheduledAt") is not None
    raw_scheduled_tz = data.get("scheduledTimezone") if "scheduledTimezone" in data else None
    has_non_empty_tz = raw_scheduled_tz is not None and (
        not isinstance(raw_scheduled_tz, str) or raw_scheduled_tz.strip() != ""
    )

    if has_non_empty_tz and not has_scheduled_at:
        return jsonify({"error": "scheduledAt is required when scheduledTimezone is provided"}), 400

    is_scheduled = False
    scheduled_at_utc_iso = None
    resolved_timezone = None
    scheduled_created_utc_iso = None

    if has_scheduled_at:
        try:
            scheduled_utc, original_dt = _parse_aware_utc_timestamp(
                data.get("scheduledAt"),
                field_name="scheduledAt",
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        if raw_scheduled_tz is not None:
            try:
                resolved_timezone = _validate_timezone_identifier(raw_scheduled_tz)
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400
        else:
            offset = original_dt.utcoffset()
            resolved_timezone = (
                "UTC"
                if offset is not None and offset.total_seconds() == 0
                else (original_dt.tzname() or "UTC")
            )

        now_utc = _utc_now()
        if scheduled_utc <= now_utc:
            return jsonify({"error": "Scheduled time must be in the future"}), 400

        is_scheduled = True
        scheduled_at_utc_iso = _format_utc_iso(scheduled_utc)
        scheduled_created_utc_iso = _format_utc_iso(now_utc)

    with STORAGE_LOCK:
        campaigns = load_campaigns()
        existing_ids = {c.get("id") for c in campaigns if isinstance(c, dict)}
        campaign_id = int(time.time() * 1000)
        while campaign_id in existing_ids:
            campaign_id += 1

        new_campaign = {
            "id": campaign_id,
            "name": campaign_name,
            "recipients": normalized_recipients,
            "attachResume": bool(data.get("attachResume", False)),
            "status": "scheduled" if is_scheduled else "draft",
            "createdAt": datetime.now().isoformat(),
            "emails": [],
            "stats": {
                "total": len(normalized_recipients),
                "sent": 0,
                "failed": 0,
                "opened": 0,
                "replied": 0
            }
        }

        if is_scheduled:
            new_campaign.update({
                "sendMode": "scheduled",
                "scheduledAt": scheduled_at_utc_iso,
                "scheduledTimezone": resolved_timezone,
                "scheduledCreatedAt": scheduled_created_utc_iso,
                "startedAt": None,
                "completedAt": None,
                "cancelledAt": None,
                "cancelRequested": False,
                "attemptCount": 0,
                "lastError": None,
            })

        campaigns.append(new_campaign)
        save_campaigns(campaigns)

    return jsonify(new_campaign), 201

@app.route('/api/campaigns/<int:campaign_id>', methods=['GET'])
def get_campaign(campaign_id):
    """Get a specific campaign"""
    campaigns = load_campaigns()
    campaign = next((c for c in campaigns if c.get("id") == campaign_id), None)
    if campaign:
        return jsonify(campaign)
    return jsonify({"error": "Campaign not found"}), 404

def _upsert_campaign_recipient_record(campaign, recipient_email, status, resume_attached=False, error_msg=None):
    """Record or update a recipient's delivery outcome without duplicating recipient entries or overwriting 'sent'"""
    emails_log = campaign.setdefault("emails", [])
    target_key = recipient_email.strip().lower()
    now_iso = datetime.now().isoformat()

    existing_idx = None
    for idx, rec in enumerate(emails_log):
        if isinstance(rec, dict) and (rec.get("recipient") or "").strip().lower() == target_key:
            existing_idx = idx
            break

    if existing_idx is not None and emails_log[existing_idx].get("status") == "sent":
        return emails_log[existing_idx]

    record_id = (
        emails_log[existing_idx].get("id")
        if existing_idx is not None and emails_log[existing_idx].get("id") is not None
        else int(time.time() * 1000) + len(emails_log) + 1
    )

    if status == "sent":
        new_record = {
            "id": record_id,
            "recipient": recipient_email,
            "status": "sent",
            "resumeAttached": bool(resume_attached),
            "sentAt": now_iso,
        }
    else:
        new_record = {
            "id": record_id,
            "recipient": recipient_email,
            "status": "failed",
            "error": str(error_msg or "Unknown error"),
            "sentAt": now_iso,
        }

    if existing_idx is not None:
        emails_log[existing_idx] = new_record
    else:
        emails_log.append(new_record)

    return new_record

def _recompute_campaign_delivery_stats(campaign, total_valid_count=None):
    """Recompute sent and failed recipient counts from canonical campaign email records"""
    emails_log = [rec for rec in campaign.get("emails", []) if isinstance(rec, dict)]
    sent_keys = {
        (rec.get("recipient") or "").strip().lower()
        for rec in emails_log
        if rec.get("status") == "sent" and rec.get("recipient")
    }
    failed_keys = {
        (rec.get("recipient") or "").strip().lower()
        for rec in emails_log
        if rec.get("status") == "failed" and rec.get("recipient")
    } - sent_keys

    stats = campaign.setdefault("stats", {"total": 0, "sent": 0, "failed": 0, "opened": 0, "replied": 0})
    if total_valid_count is not None:
        stats["total"] = total_valid_count
    stats["sent"] = len(sent_keys)
    stats["failed"] = len(failed_keys)
    return len(sent_keys), len(failed_keys)

def execute_campaign_send(campaign_id, _claim_token=None, _execution_source="manual"):
    """Shared campaign execution pipeline used by immediate Send Now and the persistent scheduler.

    Returns (response_payload_dict, http_status_code).
    Note on SMTP delivery semantics: each recipient's 'sent' record is persisted to disk
    immediately after send_email_smtp() returns, minimizing (though not eliminating) the
    narrow post-SMTP crash window inherent to non-transactional email protocols.
    """
    sender_email, app_password, sender_name = _get_smtp_credentials()
    template_path = EMAIL_TEMPLATE_FILE

    # Phase 1: Atomically validate preflight requirements and claim campaign under STORAGE_LOCK (no network I/O)
    with STORAGE_LOCK:
        campaigns = load_campaigns()
        campaign = next((c for c in campaigns if c.get("id") == campaign_id), None)
        if not campaign:
            return {"error": "Campaign not found"}, 404

        if campaign.get("status") == "cancelled" or campaign.get("cancelRequested"):
            campaign["status"] = "cancelled"
            campaign["cancelledAt"] = campaign.get("cancelledAt") or _format_utc_iso(_utc_now())
            campaign["cancelRequested"] = False
            campaign["claimToken"] = None
            _recompute_campaign_delivery_stats(campaign)
            save_campaigns(campaigns)
            if _execution_source == "scheduler":
                return {
                    "success": True,
                    "cancelled": True,
                    "status": "cancelled",
                    "sent": 0,
                    "skipped": 0,
                    "failed": campaign.get("stats", {}).get("failed", 0),
                    "campaign": copy.deepcopy(campaign),
                }, 200
            return {"error": "Campaign has been cancelled", "status": "cancelled"}, 409

        if _claim_token is not None:
            if campaign.get("status") != "sending" or campaign.get("claimToken") != _claim_token:
                return {"error": "Campaign execution claim is no longer active"}, 409
        else:
            if campaign.get("status") == "sending":
                return {"error": "Campaign is already currently sending"}, 409

        def _fail_preflight(err_msg, status_code, force_failed_status=False):
            campaign["lastError"] = err_msg
            campaign["claimToken"] = None
            if _execution_source == "scheduler" or force_failed_status:
                campaign["status"] = "failed"
                campaign["failedAt"] = _format_utc_iso(_utc_now())
            save_campaigns(campaigns)
            return {"error": err_msg, "campaign": copy.deepcopy(campaign)}, status_code

        if _execution_source == "scheduler":
            try:
                _parse_aware_utc_timestamp(campaign.get("scheduledAt"), field_name="scheduledAt")
                if campaign.get("scheduledTimezone") is not None:
                    _validate_timezone_identifier(campaign.get("scheduledTimezone"))
            except ValueError as exc:
                return _fail_preflight(f"Invalid scheduling metadata: {exc}", 400, force_failed_status=True)

        if not sender_email or not app_password:
            return _fail_preflight("Email credentials not configured", 500)

        if not os.path.isfile(template_path):
            return _fail_preflight("Email template not found", 500)

        try:
            with open(template_path, "r", encoding="utf-8") as f:
                raw_template = f.read()
            if not raw_template or not raw_template.strip():
                return _fail_preflight("Email template is empty", 500)
            template = Template(raw_template)
        except (OSError, TemplateError) as exc:
            return _fail_preflight(f"Invalid or unreadable email template: {exc}", 500)

        attach_resume_enabled = bool(campaign.get("attachResume", False))
        resume_path = None
        if attach_resume_enabled:
            resume_path = _get_active_resume_path()
            if not resume_path:
                err_msg = (
                    "Resume attachment is enabled for this campaign, but no resume is currently uploaded. "
                    "Please upload a PDF resume in Profile & Resume first."
                )
                return _fail_preflight(err_msg, 400)

        # Normalize & deduplicate campaign recipients while preserving structured fields
        raw_recipients_list = campaign.get("recipients")
        if not isinstance(raw_recipients_list, list):
            raw_recipients_list = []

        valid_recipients = []
        seen_recipient_keys = set()
        for raw_rec in raw_recipients_list:
            parsed = _normalize_recipient_entry(raw_rec)
            if not parsed:
                continue
            key = parsed["email"].lower()
            if key not in seen_recipient_keys:
                seen_recipient_keys.add(key)
                valid_recipients.append(parsed)

        if not valid_recipients:
            return _fail_preflight("Campaign has no valid recipients to send", 400, force_failed_status=True)

        already_sent_keys = {
            (rec.get("recipient") or "").strip().lower()
            for rec in campaign.get("emails", [])
            if isinstance(rec, dict) and rec.get("status") == "sent" and rec.get("recipient")
        }
        pending_recipients = [
            rec for rec in valid_recipients if rec["email"].lower() not in already_sent_keys
        ]
        skipped_count = len(valid_recipients) - len(pending_recipients)

        if not pending_recipients:
            total_sent, total_failed = _recompute_campaign_delivery_stats(campaign, len(valid_recipients))
            campaign["status"] = "completed"
            campaign["completedAt"] = campaign.get("completedAt") or datetime.now().isoformat()
            campaign["partialFailure"] = False
            campaign["lastError"] = None
            campaign["claimToken"] = None
            campaign["cancelRequested"] = False
            save_campaigns(campaigns)
            return {
                "success": True,
                "sent": 0,
                "skipped": skipped_count,
                "failed": total_failed,
                "resumeAttached": bool(campaign.get("resumeAttached", bool(resume_path))),
                "campaign": copy.deepcopy(campaign),
            }, 200

        campaign["status"] = "sending"
        if _claim_token is None:
            campaign["claimToken"] = uuid.uuid4().hex
            campaign["startedAt"] = datetime.now().isoformat()
            campaign["attemptCount"] = int(campaign.get("attemptCount", 0) or 0) + 1
        elif not campaign.get("startedAt"):
            campaign["startedAt"] = datetime.now().isoformat()
        campaign["lastError"] = None
        _recompute_campaign_delivery_stats(campaign, len(valid_recipients))
        save_campaigns(campaigns)

    # Phase 2: Execute SMTP sends OUTSIDE STORAGE_LOCK so locks are never held across network/sleep
    newly_sent_count = 0
    last_error_msg = None
    stopped_by_cancel = False

    for idx, parsed_recipient in enumerate(pending_recipients):
        # Cooperative cancellation check before sending next recipient
        with STORAGE_LOCK:
            campaigns_check = load_campaigns()
            live_campaign = next((c for c in campaigns_check if c.get("id") == campaign_id), None)
            if live_campaign is None:
                return {"error": "Campaign was deleted during execution"}, 404
            if live_campaign.get("cancelRequested") or live_campaign.get("status") == "cancelled":
                stopped_by_cancel = True

        if stopped_by_cancel:
            break

        email_addr = parsed_recipient["email"]
        name = parsed_recipient["name"]
        company = parsed_recipient["company"]
        position = parsed_recipient["position"]
        industry = parsed_recipient["industry"]
        location = parsed_recipient["location"]

        context = {
            "interest": "AI and Web Development",
            "skills": "Python, Machine Learning, and Web Development",
            "resume_attached": bool(resume_path),
        }
        if name:
            context["name"] = name
            context["Name"] = name
        if company:
            context["company_name"] = company
            context["company"] = company
            context["Company"] = company
        if position:
            context["position"] = position
            context["Position"] = position
        if industry:
            context["industry"] = industry
            context["Industry"] = industry
        if location:
            context["location"] = location
            context["Location"] = location

        try:
            rendered = template.render(**context)
            if "\n\n" in rendered:
                subject_line, body = rendered.split("\n\n", 1)
            else:
                parts = rendered.split("\n", 1)
                subject_line = parts[0]
                body = parts[1] if len(parts) > 1 else ""

            subject = subject_line.replace("Subject:", "").strip()

            send_email_smtp(email_addr, subject, body, resume_path)
            newly_sent_count += 1

            # Briefly acquire STORAGE_LOCK to persist recipient success & Sent folder entry
            cancel_requested_during_send = False
            with STORAGE_LOCK:
                campaigns = load_campaigns()
                target_campaign = next((c for c in campaigns if c.get("id") == campaign_id), None)
                if target_campaign is not None:
                    _upsert_campaign_recipient_record(
                        target_campaign,
                        email_addr,
                        status="sent",
                        resume_attached=bool(resume_path),
                    )
                    _recompute_campaign_delivery_stats(target_campaign, len(valid_recipients))
                    cancel_requested_during_send = bool(
                        target_campaign.get("cancelRequested") or target_campaign.get("status") == "cancelled"
                    )
                    save_campaigns(campaigns)

                emails_data = load_emails()
                sent_list = emails_data.setdefault('sent', [])
                sent_email = {
                    'id': int(time.time() * 1000) + len(sent_list) + 1,
                    'subject': subject,
                    'sender': sender_name,
                    'email': email_addr,
                    'body': body,
                    'preview': body[:100] + '...' if len(body) > 100 else body,
                    'time': datetime.now().strftime('%b %d, %Y'),
                    'date': datetime.now().isoformat(),
                    'folder': 'sent',
                    'read': True,
                    'starred': False,
                    'campaign_id': campaign_id
                }
                sent_list.insert(0, sent_email)
                save_emails(emails_data)

            if idx < len(pending_recipients) - 1:
                if cancel_requested_during_send:
                    stopped_by_cancel = True
                    break
                # Throttle only when additional pending recipients remain (outside STORAGE_LOCK)
                wait = random.uniform(DELAY_SECONDS_MIN, DELAY_SECONDS_MAX)
                time.sleep(wait)

        except Exception as e:
            last_error_msg = str(e)
            cancel_requested_during_error = False
            with STORAGE_LOCK:
                campaigns = load_campaigns()
                target_campaign = next((c for c in campaigns if c.get("id") == campaign_id), None)
                if target_campaign is not None:
                    _upsert_campaign_recipient_record(
                        target_campaign,
                        email_addr,
                        status="failed",
                        error_msg=last_error_msg,
                    )
                    _recompute_campaign_delivery_stats(target_campaign, len(valid_recipients))
                    cancel_requested_during_error = bool(
                        target_campaign.get("cancelRequested") or target_campaign.get("status") == "cancelled"
                    )
                    save_campaigns(campaigns)

            if idx < len(pending_recipients) - 1 and cancel_requested_during_error:
                stopped_by_cancel = True
                break

    # Phase 3: Finalize campaign status and statistics under STORAGE_LOCK
    with STORAGE_LOCK:
        campaigns = load_campaigns()
        target_campaign = next((c for c in campaigns if c.get("id") == campaign_id), None)
        if not target_campaign:
            return {"error": "Campaign was deleted during execution"}, 404

        target_campaign["claimToken"] = None
        total_sent, total_failed = _recompute_campaign_delivery_stats(target_campaign, len(valid_recipients))
        target_campaign["resumeAttached"] = bool(resume_path) if total_sent > 0 else False

        is_cancelled = stopped_by_cancel or (
            (target_campaign.get("cancelRequested") or target_campaign.get("status") == "cancelled")
            and (total_sent + total_failed) < len(valid_recipients)
        )

        if is_cancelled:
            target_campaign["status"] = "cancelled"
            target_campaign["cancelledAt"] = target_campaign.get("cancelledAt") or _format_utc_iso(_utc_now())
            target_campaign["cancelRequested"] = False
            target_campaign["partialFailure"] = bool(total_failed > 0)
            save_campaigns(campaigns)
            final_snapshot = copy.deepcopy(target_campaign)
            return {
                "success": True,
                "cancelled": True,
                "status": "cancelled",
                "sent": newly_sent_count,
                "skipped": skipped_count,
                "failed": total_failed,
                "resumeAttached": target_campaign["resumeAttached"],
                "campaign": final_snapshot,
            }, 200

        target_campaign["cancelRequested"] = False

        if total_sent == 0 and total_failed > 0:
            target_campaign["status"] = "failed"
            target_campaign["failedAt"] = _format_utc_iso(_utc_now())
            target_campaign["partialFailure"] = False
            target_campaign["lastError"] = (
                f"Failed to send to all {total_failed} recipient(s). Last error: {last_error_msg}"
            )
            save_campaigns(campaigns)
            return {
                "success": False,
                "error": target_campaign["lastError"],
                "sent": 0,
                "skipped": skipped_count,
                "failed": total_failed,
                "resumeAttached": False,
                "campaign": copy.deepcopy(target_campaign),
            }, 500

        target_campaign["status"] = "completed"
        target_campaign["completedAt"] = datetime.now().isoformat()
        if total_failed > 0:
            target_campaign["partialFailure"] = True
            target_campaign["lastError"] = (
                f"Partial failure: {total_failed} of {len(valid_recipients)} recipient(s) failed. "
                f"Last error: {last_error_msg}"
            )
        else:
            target_campaign["partialFailure"] = False
            target_campaign["lastError"] = None

        save_campaigns(campaigns)
        final_snapshot = copy.deepcopy(target_campaign)

    return {
        "success": True,
        "partialFailure": bool(total_failed > 0),
        "sent": newly_sent_count,
        "skipped": skipped_count,
        "failed": total_failed,
        "resumeAttached": bool(resume_path),
        "campaign": final_snapshot,
    }, 200

@app.route('/api/campaigns/<int:campaign_id>/send', methods=['POST'])
def send_campaign(campaign_id):
    """Send emails immediately for a campaign"""
    result, status_code = execute_campaign_send(campaign_id)
    return jsonify(result), status_code

@app.route('/api/campaigns/<int:campaign_id>/cancel', methods=['POST'])
def cancel_campaign(campaign_id):
    """Cancel a scheduled campaign immediately or request cooperative stop for an in-flight campaign"""
    with STORAGE_LOCK:
        campaigns = load_campaigns()
        campaign = next((c for c in campaigns if c.get("id") == campaign_id), None)
        if not campaign:
            return jsonify({"error": "Campaign not found"}), 404

        current_status = campaign.get("status")

        if current_status == "scheduled":
            campaign["status"] = "cancelled"
            campaign["cancelledAt"] = _format_utc_iso(_utc_now())
            campaign["cancelRequested"] = False
            campaign["claimToken"] = None
            _recompute_campaign_delivery_stats(campaign)
            save_campaigns(campaigns)
            return jsonify({
                "success": True,
                "status": "cancelled",
                "cancelRequested": False,
                "campaign": copy.deepcopy(campaign),
            }), 200

        if current_status == "sending":
            campaign["cancelRequested"] = True
            _recompute_campaign_delivery_stats(campaign)
            save_campaigns(campaigns)
            return jsonify({
                "success": True,
                "status": "sending",
                "cancelRequested": True,
                "message": "Cancellation requested; campaign will stop before sending the next recipient.",
                "campaign": copy.deepcopy(campaign),
            }), 200

        if current_status == "completed":
            return jsonify({
                "error": "Campaign is already completed and cannot be cancelled",
                "status": "completed",
            }), 409

        return jsonify({
            "error": f"Campaign in '{current_status}' status cannot be cancelled",
            "status": current_status,
        }), 409

@app.route('/api/campaigns/<int:campaign_id>', methods=['DELETE'])
def delete_campaign(campaign_id):
    """Delete a campaign"""
    with STORAGE_LOCK:
        campaigns = load_campaigns()
        target = next((c for c in campaigns if c.get("id") == campaign_id), None)
        if target and target.get("status") == "sending":
            return jsonify({
                "error": "Cannot delete a campaign while it is actively sending. Cancel it first."
            }), 409
        campaigns = [c for c in campaigns if c.get("id") != campaign_id]
        save_campaigns(campaigns)
    return jsonify({"success": True})

@app.route('/api/analytics', methods=['GET'])
def get_analytics():
    """Get analytics data"""
    campaigns = load_campaigns()
    
    total_campaigns = len(campaigns)
    total_sent = sum(c.get("stats", {}).get("sent", 0) for c in campaigns)
    total_opened = sum(c.get("stats", {}).get("opened", 0) for c in campaigns)
    total_replied = sum(c.get("stats", {}).get("replied", 0) for c in campaigns)
    
    return jsonify({
        "totalCampaigns": total_campaigns,
        "totalSent": total_sent,
        "totalOpened": total_opened,
        "totalReplied": total_replied,
        "openRate": (total_opened / total_sent * 100) if total_sent > 0 else 0,
        "replyRate": (total_replied / total_sent * 100) if total_sent > 0 else 0
    })

RECIPIENT_HEADER_ALIASES = {
    "email": [
        "email",
        "email address",
        "e-mail",
        "e-mail address",
        "mail",
        "recipient email",
        "contact email",
    ],
    "name": [
        "name",
        "full name",
        "recruiter name",
        "contact name",
        "recipient name",
        "person",
    ],
    "company": [
        "company",
        "company name",
        "organization",
        "organisation",
        "employer",
        "firm",
    ],
    "position": [
        "position",
        "role",
        "job title",
        "title",
        "target role",
        "designation",
    ],
    "industry": [
        "industry",
        "sector",
        "domain",
        "vertical",
    ],
    "location": [
        "location",
        "city",
        "country",
        "address",
        "region",
        "office",
    ],
}

def _clean_cell_value(val):
    """Convert cell/JSON value to clean string, handling NaN/None"""
    if val is None:
        return ""
    try:
        if pd.isna(val):
            return ""
    except Exception:
        pass
    return str(val).strip()

def _normalize_header(col_name):
    """Normalize spreadsheet header by trimming, lowercasing, and collapsing whitespace"""
    if col_name is None:
        return ""
    return " ".join(str(col_name).strip().lower().split())

def _is_valid_recipient_email(email_addr):
    """Validate basic recipient email format and block header injection characters"""
    if not email_addr or "@" not in email_addr:
        return False
    if any(ch in email_addr for ch in ("\r", "\n", " ", "\t")):
        return False
    local_part, _, domain_part = email_addr.partition("@")
    return bool(local_part and domain_part and "." in domain_part)

def _normalize_recipient_entry(entry):
    """Normalize a string or dict recipient into canonical structured dict, or None if invalid"""
    if isinstance(entry, dict):
        normalized_map = {}
        for k, v in entry.items():
            norm_k = _normalize_header(k)
            cleaned_v = _clean_cell_value(v)
            if norm_k and cleaned_v and norm_k not in normalized_map:
                normalized_map[norm_k] = cleaned_v

        def pick(field):
            for alias in RECIPIENT_HEADER_ALIASES[field]:
                if normalized_map.get(alias):
                    return normalized_map[alias]
            return ""

        email_addr = pick("email")
        if not _is_valid_recipient_email(email_addr):
            return None

        name_val = pick("name")
        if not name_val:
            first = normalized_map.get("first name", "")
            last = normalized_map.get("last name", "")
            name_val = " ".join(part for part in (first, last) if part)

        return {
            "email": email_addr,
            "name": name_val,
            "company": pick("company"),
            "position": pick("position"),
            "industry": pick("industry"),
            "location": pick("location"),
        }

    if isinstance(entry, str):
        email_addr = _clean_cell_value(entry)
        if not _is_valid_recipient_email(email_addr):
            return None
        return {
            "email": email_addr,
            "name": "",
            "company": "",
            "position": "",
            "industry": "",
            "location": "",
        }

    return None

def _normalize_recipients_list(raw_recipients):
    """Normalize and deduplicate a list of recipients while preserving field values"""
    if not isinstance(raw_recipients, list):
        return []

    by_email = {}
    ordered_keys = []
    for item in raw_recipients:
        parsed = _normalize_recipient_entry(item)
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

@app.route('/api/recipients/upload', methods=['POST'])
def upload_recipients():
    """Upload recipients CSV/Excel file"""
    if 'file' not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files['file']
    if not file or not file.filename or file.filename.strip() == '':
        return jsonify({"error": "No file selected"}), 400

    try:
        filename = secure_filename(file.filename)
        lower_name = filename.lower()
        if not filename or not lower_name.endswith(('.csv', '.xlsx', '.xls')):
            return jsonify({"error": "Unsupported file type. Use CSV or Excel files."}), 400

        filepath = os.path.join(UPLOAD_FOLDER, filename)
        file.save(filepath)

        if os.path.getsize(filepath) == 0:
            os.remove(filepath)
            return jsonify({"error": "Uploaded file is empty."}), 400

        # Read CSV or Excel
        try:
            if lower_name.endswith('.csv'):
                df = pd.read_csv(filepath)
            elif lower_name.endswith(('.xlsx', '.xls')):
                df = pd.read_excel(filepath, engine='openpyxl')
            else:
                return jsonify({"error": "Unsupported file type. Use CSV or Excel files."}), 400
        except Exception as e:
            return jsonify({"error": f"Error reading file: {str(e)}"}), 400

        # Extract and normalize structured recipients using header alias mapping
        raw_rows = df.to_dict(orient='records')
        recipients = _normalize_recipients_list(raw_rows)

        return jsonify({
            "success": True,
            "recipients": recipients,
            "count": len(recipients)
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# Email scraping functions
# Scraping functions removed

@app.route('/api/template', methods=['GET'])
def get_template():
    """Get email template"""
    template_path = EMAIL_TEMPLATE_FILE
    try:
        if os.path.exists(template_path):
            with open(template_path, 'r', encoding='utf-8') as f:
                content = f.read()
            return jsonify({"success": True, "content": content})
        else:
            return jsonify({"success": True, "content": ""})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/template', methods=['POST'])
def save_template():
    """Save email template"""
    data = request.json or {}
    content = data.get('content', '')
    template_path = EMAIL_TEMPLATE_FILE
    try:
        with open(template_path, 'w', encoding='utf-8') as f:
            f.write(content)
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# Gmail API Routes
@app.route('/api/gmail/auth', methods=['GET'])
def gmail_auth():
    """Initiate Gmail OAuth flow"""
    try:
        if not os.path.exists(CLIENT_SECRETS_FILE):
            error_msg = (
                "Gmail API credentials not found. Please:\n"
                "1. Go to Google Cloud Console\n"
                "2. Enable Gmail API\n"
                "3. Create OAuth 2.0 credentials\n"
                "4. Download as 'client_secret.json'\n"
                f"5. Place it in: {os.path.abspath('.')}"
            )
            return jsonify({"error": error_msg}), 400

        redirect_uri = request.host_url.rstrip('/') + '/api/gmail/callback'

        flow = Flow.from_client_secrets_file(
            CLIENT_SECRETS_FILE,
            scopes=SCOPES,
            redirect_uri=redirect_uri
        )

        authorization_url, state = flow.authorization_url(
            access_type='offline',
            include_granted_scopes='true',
            prompt='consent'  # Force consent screen to get refresh token
        )

        return jsonify({
            "auth_url": authorization_url,
            "state": state
        })
    except FileNotFoundError:
        error_msg = f"File not found: {CLIENT_SECRETS_FILE}. Please add client_secret.json to the project root."
        return jsonify({"error": error_msg}), 400
    except Exception as e:
        return jsonify({"error": f"Failed to initiate Gmail authentication: {str(e)}"}), 500


@app.route('/api/email/send', methods=['POST'])
def send_single_email():
    """Send a single email with optional attachments"""
    try:
        sender_email, app_password, sender_name = _get_smtp_credentials(default_sender_name="MAIL-CO User")

        if not sender_email or not app_password:
            return jsonify({"error": "Email credentials not configured in .env"}), 400

        data = request.form
        to_email = (data.get('to') or '').strip()
        subject = (data.get('subject') or '').strip()
        body = data.get('body') or ''

        if not to_email or not subject:
            return jsonify({"error": "Recipient and Subject are required"}), 400

        if '@' not in to_email or any(ch in to_email for ch in ('\r', '\n')) or any(ch in subject for ch in ('\r', '\n')):
            return jsonify({"error": "Invalid recipient email or subject"}), 400

        # Create message
        msg = MIMEMultipart()
        msg['From'] = f"{sender_name} <{sender_email}>"
        msg['To'] = to_email
        msg['Subject'] = subject
        msg.attach(MIMEText(body, 'plain'))

        # Handle file attachments
        if 'files' in request.files:
            files = request.files.getlist('files')
            for file in files:
                if file and file.filename:
                    filename = secure_filename(file.filename)
                    if not filename:
                        continue
                    part = MIMEBase('application', 'octet-stream')
                    part.set_payload(file.read())
                    encoders.encode_base64(part)
                    part.add_header(
                        'Content-Disposition',
                        f'attachment; filename="{filename}"',
                    )
                    msg.attach(part)

        # Send email via SMTP
        with smtplib.SMTP_SSL('smtp.gmail.com', 465) as server:
            server.login(sender_email, app_password)
            server.send_message(msg)

        # Save to local storage (emails.json) atomically under lock
        with STORAGE_LOCK:
            emails_data = load_emails()
            new_email = {
                "id": f"sent_{int(time.time()*1000)}",
                "sender": "Me",
                "email": to_email,
                "subject": subject,
                "preview": body[:50] + "..." if len(body) > 50 else body,
                "time": datetime.now().strftime("%I:%M %p"),
                "date": datetime.now().isoformat(),
                "read": True,
                "starred": False,
                "folder": "sent",
                "body": body
            }
            emails_data.setdefault('sent', []).insert(0, new_email)
            save_emails(emails_data)

        return jsonify({"success": True, "message": "Email sent successfully"})

    except Exception as e:
        return jsonify({"error": f"Failed to send email: {str(e)}"}), 500

@app.route('/api/gmail/callback', methods=['GET'])
def gmail_callback():
    """Handle Gmail OAuth callback"""
    try:
        code = request.args.get('code')
        state = request.args.get('state')
        error = request.args.get('error')

        if error:
            return jsonify({"error": f"Authorization failed: {error}"}), 400

        if not code:
            return jsonify({"error": "Authorization code not provided"}), 400

        if not os.path.exists(CLIENT_SECRETS_FILE):
            return jsonify({"error": f"File not found: {CLIENT_SECRETS_FILE}"}), 400

        redirect_uri = request.host_url.rstrip('/') + '/api/gmail/callback'

        flow = Flow.from_client_secrets_file(
            CLIENT_SECRETS_FILE,
            scopes=SCOPES,
            state=state,
            redirect_uri=redirect_uri
        )

        flow.fetch_token(code=code)
        creds = flow.credentials

        # Save credentials
        with open(CREDENTIALS_FILE, 'w') as token:
            token.write(creds.to_json())

        # Redirect / notify frontend with success message without exposing tokens
        frontend_url = os.getenv("FRONTEND_URL", request.host_url.replace(':5001', ':3000').rstrip('/'))
        safe_frontend_url = json.dumps(frontend_url)
        return (
            '<html><body><script>'
            f'var targetOrigin = {safe_frontend_url};'
            'if (window.opener) {'
            '  window.opener.postMessage({type: "gmail_connected", success: true}, targetOrigin);'
            '  window.close();'
            '} else {'
            '  window.location.href = targetOrigin;'
            '}'
            '</script><p>Gmail connected successfully! Redirecting...</p></body></html>',
            200
        )
    except Exception as e:
        return jsonify({"error": f"Failed to complete Gmail authentication: {str(e)}"}), 500

@app.route('/api/gmail/status', methods=['GET'])
def gmail_status():
    """Check if Gmail is connected"""
    service = get_gmail_service()
    if service:
        try:
            profile = service.users().getProfile(userId='me').execute()
            return jsonify({
                "connected": True,
                "email": profile.get('emailAddress', '')
            })
        except:
            return jsonify({"connected": False})
    return jsonify({"connected": False})

@app.route('/api/emails/sync', methods=['POST'])
def sync_emails():
    """Fetch emails from Gmail matching template subject"""
    service = get_gmail_service()
    if not service:
        return jsonify({"error": "Gmail not connected"}), 401
    
    try:
        subject_pattern = extract_template_subject_pattern()
        
        # Search for emails with matching subject
        query = f'subject:"{subject_pattern}"'
        
        # Get messages
        results = service.users().messages().list(userId='me', q=query, maxResults=50).execute()
        messages = results.get('messages', [])
        
        new_emails = []
        sent_emails = []
        
        for msg in messages:
            try:
                message = service.users().messages().get(userId='me', id=msg['id'], format='full').execute()
                
                headers = message['payload'].get('headers', [])
                subject = next((h['value'] for h in headers if h['name'] == 'Subject'), '')
                sender = next((h['value'] for h in headers if h['name'] == 'From'), '')
                to = next((h['value'] for h in headers if h['name'] == 'To'), '')
                date = next((h['value'] for h in headers if h['name'] == 'Date'), '')
                
                # Parse date
                try:
                    parsed_date = email.utils.parsedate_to_datetime(date)
                    formatted_date = parsed_date.strftime('%b %d, %Y') if parsed_date else date
                except:
                    formatted_date = date
                
                # Extract body
                body = ''
                if 'parts' in message['payload']:
                    for part in message['payload']['parts']:
                        if part['mimeType'] == 'text/plain':
                            data = part['body']['data']
                            body = base64.urlsafe_b64decode(data).decode('utf-8')
                            break
                elif message['payload'].get('body', {}).get('data'):
                    data = message['payload']['body']['data']
                    body = base64.urlsafe_b64decode(data).decode('utf-8')
                
                # Determine if it's sent or received using Gmail labels
                label_ids = message.get('labelIds', [])
                is_sent = 'SENT' in label_ids
                
                email_obj = {
                    'id': message['id'],
                    'gmail_id': message['id'],
                    'subject': subject,
                    'sender': sender.split('<')[0].strip() if '<' in sender else sender,
                    'email': sender.split('<')[1].split('>')[0] if '<' in sender else sender,
                    'body': body,
                    'preview': body[:100] + '...' if len(body) > 100 else body,
                    'time': formatted_date,
                    'date': date,
                    'folder': 'sent' if is_sent else 'inbox',
                    'read': 'UNREAD' not in message.get('labelIds', []),
                    'starred': 'STARRED' in message.get('labelIds', []),
                    'threadId': message.get('threadId', '')
                }
                
                if is_sent:
                    sent_emails.append(email_obj)
                else:
                    new_emails.append(email_obj)
                    
            except Exception as e:
                print(f"Error processing message {msg['id']}: {e}")
                continue
        
        # Merge with existing emails atomically under lock (avoid holding lock during Gmail network calls)
        with STORAGE_LOCK:
            emails_data = load_emails()
            existing_ids = {e.get('gmail_id') for e in emails_data.get('inbox', []) + emails_data.get('sent', [])}

            for email_obj in new_emails:
                if email_obj['gmail_id'] not in existing_ids:
                    emails_data.setdefault('inbox', []).append(email_obj)
                    existing_ids.add(email_obj['gmail_id'])

            for email_obj in sent_emails:
                if email_obj['gmail_id'] not in existing_ids:
                    emails_data.setdefault('sent', []).append(email_obj)
                    existing_ids.add(email_obj['gmail_id'])

            save_emails(emails_data)
        
        return jsonify({
            "success": True,
            "synced": len(new_emails) + len(sent_emails),
            "inbox": len(new_emails),
            "sent": len(sent_emails)
        })
        
    except HttpError as e:
        return jsonify({"error": f"Gmail API error: {str(e)}"}), 500
    except Exception as e:
        return jsonify({"error": str(e)}), 500

def _normalize_email_record(item, default_folder='inbox'):
    """Ensure email/draft record has safe fields for frontend rendering"""
    if not isinstance(item, dict):
        return None
    normalized = dict(item)
    folder = normalized.get('folder') or default_folder
    normalized['folder'] = folder
    body_text = normalized.get('body') or ''
    normalized['body'] = body_text
    normalized['subject'] = normalized.get('subject') or '(no subject)'
    if not normalized.get('sender'):
        normalized['sender'] = normalized.get('to') or 'Draft' if folder == 'drafts' else 'Unknown'
    if not normalized.get('email'):
        normalized['email'] = normalized.get('to') or ''
    if 'preview' not in normalized or normalized.get('preview') is None:
        normalized['preview'] = (body_text[:100] + '...') if len(body_text) > 100 else body_text
    normalized['read'] = bool(normalized.get('read', folder != 'inbox'))
    normalized['starred'] = bool(normalized.get('starred', False))
    normalized['time'] = normalized.get('time') or ''
    return normalized

def _email_matches_id(email_obj, target_id):
    """Match email by id or gmail_id safely across string and integer IDs"""
    target_str = str(target_id)
    item_id = email_obj.get('id')
    gmail_id = email_obj.get('gmail_id')
    return (item_id is not None and str(item_id) == target_str) or (
        gmail_id is not None and str(gmail_id) == target_str
    )

@app.route('/api/emails', methods=['GET'])
def get_emails():
    """Get emails by folder ('inbox', 'sent', 'drafts', 'starred', or 'all')"""
    folder = (request.args.get('folder') or 'inbox').strip().lower()
    emails_data = load_emails()

    if folder in ('starred', 'all'):
        combined = []
        seen_keys = set()
        for f_name in ('inbox', 'sent', 'drafts'):
            for raw_item in emails_data.get(f_name, []):
                norm_item = _normalize_email_record(raw_item, default_folder=f_name)
                if not norm_item:
                    continue
                if folder == 'starred' and not norm_item.get('starred'):
                    continue
                dedup_key = f"{f_name}:{norm_item.get('gmail_id') or norm_item.get('id')}"
                if dedup_key not in seen_keys:
                    seen_keys.add(dedup_key)
                    combined.append(norm_item)
        return jsonify(combined)

    folder_items = [
        norm_item
        for raw_item in emails_data.get(folder, [])
        for norm_item in (_normalize_email_record(raw_item, default_folder=folder),)
        if norm_item is not None
    ]
    return jsonify(folder_items)

@app.route('/api/emails/<email_id>/star', methods=['POST'])
def toggle_star_email(email_id):
    """Toggle star status of an email"""
    with STORAGE_LOCK:
        emails_data = load_emails()

        # Find email across all folders (string/int safe ID comparison)
        matched_emails = []
        gmail_msg_id = None
        for f in ('inbox', 'sent', 'drafts'):
            for e in emails_data.get(f, []):
                if isinstance(e, dict) and _email_matches_id(e, email_id):
                    matched_emails.append(e)
                    if not gmail_msg_id and e.get('gmail_id'):
                        gmail_msg_id = e.get('gmail_id')

        if not matched_emails:
            return jsonify({"error": "Email not found"}), 404

        new_starred = not bool(matched_emails[0].get('starred', False))
        for e in matched_emails:
            e['starred'] = new_starred

        save_emails(emails_data)

    # Update in Gmail outside STORAGE_LOCK if connected
    service = get_gmail_service()
    if service and gmail_msg_id:
        try:
            if new_starred:
                service.users().messages().modify(
                    userId='me',
                    id=gmail_msg_id,
                    body={'addLabelIds': ['STARRED']}
                ).execute()
            else:
                service.users().messages().modify(
                    userId='me',
                    id=gmail_msg_id,
                    body={'removeLabelIds': ['STARRED']}
                ).execute()
        except Exception:
            pass  # Continue even if Gmail update fails

    return jsonify({"success": True, "starred": new_starred})

@app.route('/api/emails/<email_id>/read', methods=['POST'])
def toggle_read_email(email_id):
    """Toggle or explicitly set read status of an email"""
    payload = request.get_json(silent=True) or {}

    with STORAGE_LOCK:
        emails_data = load_emails()

        matched_emails = []
        gmail_msg_id = None
        for f in ('inbox', 'sent', 'drafts'):
            for e in emails_data.get(f, []):
                if isinstance(e, dict) and _email_matches_id(e, email_id):
                    matched_emails.append(e)
                    if not gmail_msg_id and e.get('gmail_id'):
                        gmail_msg_id = e.get('gmail_id')

        if not matched_emails:
            return jsonify({"error": "Email not found"}), 404

        if isinstance(payload.get('read'), bool):
            new_read = payload['read']
        else:
            new_read = not bool(matched_emails[0].get('read', False))

        for e in matched_emails:
            e['read'] = new_read

        save_emails(emails_data)

    # Sync UNREAD label in Gmail outside STORAGE_LOCK when connected
    service = get_gmail_service()
    if service and gmail_msg_id:
        try:
            if new_read:
                service.users().messages().modify(
                    userId='me',
                    id=gmail_msg_id,
                    body={'removeLabelIds': ['UNREAD']}
                ).execute()
            else:
                service.users().messages().modify(
                    userId='me',
                    id=gmail_msg_id,
                    body={'addLabelIds': ['UNREAD']}
                ).execute()
        except Exception:
            pass  # Continue even if Gmail update fails

    return jsonify({"success": True, "read": new_read})

@app.route('/api/compose/send', methods=['POST'])
def send_composed_email():
    """Send email from compose window"""
    data = request.json or {}
    to = data.get('to', '')
    subject = data.get('subject', '')
    body = data.get('body', '')
    attachments = data.get('attachments', [])  # Array of file paths

    if not to or not subject:
        return jsonify({"error": "To and Subject are required"}), 400

    sender_email, app_password, sender_name = _get_smtp_credentials()
    if not sender_email or not app_password:
        return jsonify({"error": "Email credentials not configured"}), 500

    try:
        # Create email message
        msg = MIMEMultipart()
        msg["From"] = f"{sender_name} <{sender_email}>"
        msg["To"] = to
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))

        # Add attachments
        for attachment_path in attachments:
            if not attachment_path:
                continue
            resolved_path = os.path.abspath(attachment_path)
            allowed_dirs = (os.path.abspath(UPLOAD_FOLDER), os.path.abspath(RESUME_FOLDER))
            if not any(resolved_path.startswith(d + os.sep) for d in allowed_dirs):
                return jsonify({"error": "Invalid attachment path"}), 400
            if os.path.exists(resolved_path) and os.path.isfile(resolved_path):
                with open(resolved_path, "rb") as f:
                    part = MIMEBase("application", "octet-stream")
                    part.set_payload(f.read())
                encoders.encode_base64(part)
                part.add_header("Content-Disposition", f'attachment; filename="{Path(resolved_path).name}"')
                msg.attach(part)

        # Send email (outside STORAGE_LOCK)
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(sender_email, app_password)
            server.sendmail(sender_email, to, msg.as_string())

        # Save to sent folder atomically
        with STORAGE_LOCK:
            emails_data = load_emails()
            sent_email = {
                'id': int(time.time() * 1000),
                'subject': subject,
                'sender': sender_name,
                'email': to,
                'body': body,
                'preview': body[:100] + '...' if len(body) > 100 else body,
                'time': datetime.now().strftime('%b %d, %Y'),
                'date': datetime.now().isoformat(),
                'folder': 'sent',
                'read': True,
                'starred': False
            }
            emails_data.setdefault('sent', []).insert(0, sent_email)
            save_emails(emails_data)

        return jsonify({"success": True, "message": "Email sent successfully"})

    except Exception as e:
        # Save to drafts on failure atomically
        with STORAGE_LOCK:
            emails_data = load_emails()
            draft = {
                'id': int(time.time() * 1000),
                'subject': subject,
                'to': to,
                'body': body,
                'attachments': attachments,
                'time': datetime.now().strftime('%b %d, %Y'),
                'folder': 'drafts',
                'error': str(e)
            }
            emails_data.setdefault('drafts', []).insert(0, draft)
            save_emails(emails_data)

        return jsonify({"error": f"Failed to send email: {str(e)}"}), 500

@app.route('/api/compose/upload', methods=['POST'])
def upload_compose_attachment():
    """Upload attachment for compose window"""
    if 'file' not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files['file']
    if not file or not file.filename or file.filename.strip() == '':
        return jsonify({"error": "No file selected"}), 400

    try:
        filename = secure_filename(file.filename)
        if not filename:
            return jsonify({"error": "Invalid filename"}), 400
        filepath = os.path.join(UPLOAD_FOLDER, f"compose_{int(time.time())}_{filename}")
        file.save(filepath)

        return jsonify({
            "success": True,
            "filepath": filepath,
            "filename": filename
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/drafts', methods=['GET'])
def get_drafts():
    """Get all drafts"""
    emails_data = load_emails()
    return jsonify(emails_data.get('drafts', []))

@app.route('/api/drafts/<draft_id>', methods=['DELETE'])
def delete_draft(draft_id):
    """Delete a draft"""
    with STORAGE_LOCK:
        emails_data = load_emails()
        drafts = emails_data.get('drafts', [])
        emails_data['drafts'] = [d for d in drafts if str(d.get('id')) != str(draft_id)]
        save_emails(emails_data)
    return jsonify({"success": True})


# ==============================================================================
# Persistent Campaign Scheduler, Cross-Process Lock & Recovery
# ==============================================================================

class SchedulerFileLock:
    """Cross-process non-blocking OS lockfile supporting Windows (msvcrt) and POSIX (fcntl)."""

    def __init__(self, filepath):
        self.filepath = os.path.abspath(filepath)
        self._fd = None

    @property
    def is_acquired(self):
        return self._fd is not None

    def acquire(self):
        """Attempt to acquire exclusive non-blocking ownership of the lockfile."""
        if self._fd is not None:
            return True

        parent_dir = os.path.dirname(self.filepath) or "."
        os.makedirs(parent_dir, exist_ok=True)

        fd = None
        try:
            fd = os.open(self.filepath, os.O_RDWR | os.O_CREAT, 0o666)
            if os.name == 'nt':
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._fd = fd
            return True
        except OSError:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            return False

    def release(self):
        """Release the OS lock and close the underlying file descriptor safely."""
        fd = self._fd
        if fd is None:
            return
        self._fd = None
        try:
            if os.name == 'nt':
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                os.close(fd)
            except OSError:
                pass


_SCHEDULER_STATE_LOCK = threading.Lock()
_SCHEDULER_THREAD = None
_SCHEDULER_STOP_EVENT = None
_SCHEDULER_FILE_LOCK = None


def recover_interrupted_campaigns():
    """Mark campaigns stranded in 'sending' state from a previous interrupted process as 'failed'.

    Preserves existing recipient-level send records without automatically resending.
    """
    recovered_ids = []
    now_iso = _format_utc_iso(_utc_now())

    with STORAGE_LOCK:
        campaigns = load_campaigns()
        modified = False
        for campaign in campaigns:
            if not isinstance(campaign, dict):
                continue
            if campaign.get("status") == "sending":
                _recompute_campaign_delivery_stats(campaign)
                campaign["status"] = "failed"
                campaign["failedAt"] = now_iso
                campaign["claimToken"] = None
                campaign["cancelRequested"] = False
                campaign["lastError"] = (
                    "Campaign execution was interrupted before completion (backend stopped or restarted while sending). "
                    "Previously sent recipients were preserved and not automatically resent."
                )
                recovered_ids.append(campaign.get("id"))
                modified = True

        if modified:
            save_campaigns(campaigns)

    return recovered_ids


def _coerce_utc_now(now_utc=None):
    """Normalize optional test timestamp or default to current aware UTC datetime."""
    if now_utc is None:
        return _utc_now()
    if isinstance(now_utc, str):
        parsed_utc, _ = _parse_aware_utc_timestamp(now_utc, field_name="now_utc")
        return parsed_utc
    if isinstance(now_utc, datetime):
        if now_utc.tzinfo is None or now_utc.utcoffset() is None:
            raise ValueError("now_utc datetime must be timezone-aware")
        return now_utc.astimezone(timezone.utc)
    raise TypeError("now_utc must be None, a timezone-aware datetime, or an ISO-8601 string")


def run_scheduler_tick_once(now_utc=None):
    """Deterministically inspect due scheduled campaigns, enforce misfire policy, and execute claimed sends.

    Never holds STORAGE_LOCK across SMTP network calls or inter-recipient delays.
    """
    effective_now = _coerce_utc_now(now_utc)
    effective_now_iso = _format_utc_iso(effective_now)
    grace_seconds = _get_misfire_grace_seconds()

    summary = {
        "claimed": [],
        "completed": [],
        "cancelled": [],
        "failed": [],
        "misfired": [],
    }

    while True:
        claimed_id = None
        claim_token = None

        with STORAGE_LOCK:
            campaigns = load_campaigns()
            dirty = False

            scheduled_candidates = [
                c for c in campaigns
                if isinstance(c, dict) and c.get("status") == "scheduled"
            ]
            scheduled_candidates.sort(key=lambda c: (str(c.get("scheduledAt") or ""), c.get("id") or 0))

            for campaign in scheduled_candidates:
                cid = campaign.get("id")

                if campaign.get("cancelRequested"):
                    campaign["status"] = "cancelled"
                    campaign["cancelledAt"] = campaign.get("cancelledAt") or effective_now_iso
                    campaign["cancelRequested"] = False
                    campaign["claimToken"] = None
                    _recompute_campaign_delivery_stats(campaign)
                    summary["cancelled"].append(cid)
                    dirty = True
                    continue

                try:
                    due_utc, _ = _parse_aware_utc_timestamp(
                        campaign.get("scheduledAt"),
                        field_name="scheduledAt",
                    )
                    if campaign.get("scheduledTimezone") is not None:
                        _validate_timezone_identifier(campaign.get("scheduledTimezone"))
                except ValueError as exc:
                    campaign["status"] = "failed"
                    campaign["failedAt"] = effective_now_iso
                    campaign["claimToken"] = None
                    campaign["lastError"] = f"Invalid scheduling metadata: {exc}"
                    summary["failed"].append(cid)
                    dirty = True
                    continue

                if due_utc > effective_now:
                    continue

                overdue_seconds = (effective_now - due_utc).total_seconds()
                if overdue_seconds > grace_seconds:
                    campaign["status"] = "failed"
                    campaign["failedAt"] = effective_now_iso
                    campaign["misfiredAt"] = effective_now_iso
                    campaign["claimToken"] = None
                    campaign["lastError"] = (
                        f"Scheduled campaign misfired: overdue by {int(overdue_seconds)}s, "
                        f"which exceeds SCHEDULE_MISFIRE_GRACE_SECONDS ({grace_seconds}s)."
                    )
                    summary["misfired"].append(cid)
                    summary["failed"].append(cid)
                    dirty = True
                    continue

                # Atomically claim this due campaign before releasing STORAGE_LOCK
                claim_token = uuid.uuid4().hex
                claimed_id = cid
                campaign["status"] = "sending"
                campaign["claimToken"] = claim_token
                campaign["claimedAt"] = effective_now_iso
                campaign["startedAt"] = datetime.now().isoformat()
                campaign["attemptCount"] = int(campaign.get("attemptCount", 0) or 0) + 1
                campaign["lastError"] = None
                dirty = True
                break

            if dirty:
                save_campaigns(campaigns)

        if claimed_id is None:
            break

        summary["claimed"].append(claimed_id)

        # Execute claimed campaign outside STORAGE_LOCK; isolate unexpected exceptions per campaign
        try:
            result, _status_code = execute_campaign_send(
                claimed_id,
                _claim_token=claim_token,
                _execution_source="scheduler",
            )
            final_campaign = result.get("campaign") if isinstance(result, dict) else None
            final_status = (
                final_campaign.get("status")
                if isinstance(final_campaign, dict)
                else (result.get("status") if isinstance(result, dict) else None)
            )
            if final_status == "completed":
                summary["completed"].append(claimed_id)
            elif final_status == "cancelled":
                summary["cancelled"].append(claimed_id)
            else:
                summary["failed"].append(claimed_id)
        except Exception as exc:
            with STORAGE_LOCK:
                campaigns = load_campaigns()
                target = next((c for c in campaigns if c.get("id") == claimed_id), None)
                if target is not None:
                    target["status"] = "failed"
                    target["failedAt"] = _format_utc_iso(_utc_now())
                    target["claimToken"] = None
                    target["lastError"] = f"Unexpected scheduler execution error: {exc}"
                    save_campaigns(campaigns)
            summary["failed"].append(claimed_id)

    return summary


def should_start_scheduler(debug_mode=False, use_reloader=None):
    """Determine whether the current process should run the background scheduler.

    Prevents starting a duplicate scheduler inside Werkzeug's parent reloader watcher process.
    """
    if app.config.get("TESTING"):
        return False
    if os.getenv("DISABLE_SCHEDULER", "").strip().lower() in ("1", "true", "yes"):
        return False
    if use_reloader is None:
        use_reloader = bool(debug_mode)
    if debug_mode and use_reloader:
        return os.environ.get("WERKZEUG_RUN_MAIN") == "true"
    return True


def is_scheduler_running():
    """Return True if this process currently owns and runs an active scheduler thread."""
    with _SCHEDULER_STATE_LOCK:
        return bool(
            _SCHEDULER_THREAD is not None
            and _SCHEDULER_THREAD.is_alive()
            and _SCHEDULER_FILE_LOCK is not None
            and _SCHEDULER_FILE_LOCK.is_acquired
        )


def start_campaign_scheduler(debug_mode=False, use_reloader=None, poll_interval=None, lock_filepath=None):
    """Start the singleton persistent campaign scheduler if permitted and lock ownership succeeds."""
    global _SCHEDULER_THREAD, _SCHEDULER_STOP_EVENT, _SCHEDULER_FILE_LOCK

    if not should_start_scheduler(debug_mode=debug_mode, use_reloader=use_reloader):
        return False

    effective_interval = (
        SCHEDULER_POLL_INTERVAL_SECONDS
        if poll_interval is None
        else max(0.05, float(poll_interval))
    )
    effective_lock_path = lock_filepath or SCHEDULER_LOCK_FILE

    with _SCHEDULER_STATE_LOCK:
        if _SCHEDULER_THREAD is not None and _SCHEDULER_THREAD.is_alive():
            return False

        file_lock = SchedulerFileLock(effective_lock_path)
        if not file_lock.acquire():
            return False

        try:
            recover_interrupted_campaigns()
        except Exception:
            file_lock.release()
            raise

        stop_event = threading.Event()
        _SCHEDULER_FILE_LOCK = file_lock
        _SCHEDULER_STOP_EVENT = stop_event

        def _scheduler_loop():
            global _SCHEDULER_FILE_LOCK
            try:
                while not stop_event.is_set():
                    try:
                        run_scheduler_tick_once()
                    except Exception as exc:
                        print(f"[Scheduler] Unexpected tick error: {type(exc).__name__}: {exc}")
                    stop_event.wait(effective_interval)
            finally:
                with _SCHEDULER_STATE_LOCK:
                    file_lock.release()
                    if _SCHEDULER_FILE_LOCK is file_lock:
                        _SCHEDULER_FILE_LOCK = None

        scheduler_thread = threading.Thread(
            target=_scheduler_loop,
            name="mailco-campaign-scheduler",
            daemon=True,
        )
        _SCHEDULER_THREAD = scheduler_thread
        scheduler_thread.start()
        return True


def stop_campaign_scheduler(timeout=5.0):
    """Stop the background scheduler thread and release the cross-process lockfile safely."""
    global _SCHEDULER_THREAD, _SCHEDULER_STOP_EVENT, _SCHEDULER_FILE_LOCK

    with _SCHEDULER_STATE_LOCK:
        thread = _SCHEDULER_THREAD
        stop_event = _SCHEDULER_STOP_EVENT
        file_lock = _SCHEDULER_FILE_LOCK
        if stop_event is not None:
            stop_event.set()

    if thread is not None and thread.is_alive() and thread is not threading.current_thread():
        thread.join(timeout=timeout)

    with _SCHEDULER_STATE_LOCK:
        if file_lock is not None:
            file_lock.release()
        if _SCHEDULER_FILE_LOCK is file_lock:
            _SCHEDULER_FILE_LOCK = None
        if _SCHEDULER_THREAD is thread and (thread is None or not thread.is_alive()):
            _SCHEDULER_THREAD = None
            _SCHEDULER_STOP_EVENT = None


atexit.register(stop_campaign_scheduler)

if (
    os.getenv("FLASK_RUN_FROM_CLI", "").strip().lower() == "true"
    or os.getenv("AUTO_START_SCHEDULER", "").strip().lower() in ("1", "true", "yes")
):
    _auto_debug = os.getenv("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")
    start_campaign_scheduler(debug_mode=_auto_debug)

if __name__ == '__main__':
    debug_mode = os.getenv("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")
    start_campaign_scheduler(debug_mode=debug_mode)
    app.run(host="127.0.0.1", debug=debug_mode, port=5001)

