# 📧 MAIL-CO: Local Cold Email Outreach Platform

MAIL-CO is a privacy-focused cold email outreach application that runs locally on your machine. It allows you to manage outreach campaigns, personalize templates, attach resumes, and track replies directly with your Gmail account.

## ✨ Features

- **🏠 100% Local**: Your data stays on your computer.
- **📩 Gmail Integration**: Send emails using your own Gmail account via App Passwords.
- **🔄 Smart Inbox**: Syncs your Gmail inbox to show replies relevant to your outreach campaigns.
- **📄 Resume Attachment**: Upload your PDF resume once, and automatically attach it to campaign emails.
- **✍️ Dynamic Templates**: Personalize email templates using Jinja2 syntax (e.g., `{{ company_name }}`, `{{ position }}`).
- **📊 Campaign Management**: Create campaigns, upload CSV/Excel recipient lists, and track outreach metrics.
- **⏰ Scheduled Campaigns**: Send campaigns immediately or schedule them for a future date, time, and timezone—executed automatically by the backend scheduler even if the browser is closed, with cancellation support. *(Note on DST transitions: nonexistent spring-forward gap times are rejected, and ambiguous fall-back repeated-hour times resolve to the first occurrence.)*
- **⭐ Starred & Drafts**: Manage important conversations directly from the app.

---

## 🚀 Getting Started

### Prerequisites

- **Python 3.8+**: [Download Here](https://www.python.org/downloads/)
- **Node.js & npm**: [Download Here](https://nodejs.org/en/download/)

### 1. Installation

Clone the repository and install dependencies:

```bash
git clone https://github.com/Adithyanarayan23/MAIL-CO.git
cd MAIL-CO

# Install Backend requirements
pip install -r requirements.txt

# Install Frontend dependencies
npm install
```

### 2. Configuration (`.env`)

1. Copy `.env.example` to `.env`:
   ```bash
   cp .env.example .env
   # Or on Windows PowerShell:
   # Copy-Item .env.example .env
   ```
2. Open `.env` and fill in your details:
   ```ini
   SENDER_EMAIL=your.email@gmail.com
   APP_PASSWORD=xxxx xxxx xxxx xxxx
   SENDER_NAME=Adithya Narayan
   ```

   **🔍 How to get a Gmail App Password:**
   1. Go to your [Google Account Security](https://myaccount.google.com/security) settings.
   2. Enable **2-Step Verification**.
   3. Search for **App passwords**.
   4. Create a new app password named **MAIL-CO**.
   5. Copy the 16-character code into your `.env` file.

### 3. Google OAuth Setup (For Inbox Sync)

To sync your inbox and read replies, place a `client_secret.json` file from Google Cloud in the project root:

1. Go to the [Google Cloud Console](https://console.cloud.google.com/).
2. Create a **New Project** and enable the **Gmail API**.
3. Go to **Credentials** → **Create Credentials** → **OAuth Client ID** (Web application or Desktop app) and add `http://localhost:5001/api/gmail/callback` to Authorized Redirect URIs.
4. Download the JSON file, rename it to `client_secret.json`, and place it in the root folder of this project.

### 4. Running the App

Open two terminals:

**Terminal 1 (Backend):**
```bash
python app.py
```

**Terminal 2 (Frontend):**
```bash
npm run dev
```

The app will open at `http://localhost:3000`.

---

## 📁 Project Layout

```text
MAIL-CO/
├── app.py                     # Thin Flask entry point & scheduler startup
├── backend/
│   ├── __init__.py            # create_app() factory & blueprint registration
│   ├── config.py              # .env loading, runtime credentials & path constants
│   ├── security.py            # Host/Origin checks, CSRF token & JSON error handlers
│   ├── storage.py             # Thread-locked atomic JSON persistence
│   ├── helpers.py             # UTC/IANA timezone, cell & header validation helpers
│   ├── mailer.py              # Outbound Gmail SMTP SSL delivery
│   ├── templates_engine.py    # Sandboxed Jinja2 environment & save-time validation
│   ├── resume.py              # Single active PDF resume path & file helpers
│   ├── recipients.py          # Recipient alias normalization & deduplication
│   ├── gmail_service.py       # OAuth PKCE state store & Gmail v1 API client builder
│   ├── campaigns/
│   │   ├── service.py         # Per-recipient delivery records & campaign stats
│   │   ├── sender.py          # Shared campaign send pipeline (execute_campaign_send)
│   │   └── scheduler.py       # File lock, crash recovery & background scheduler loop
│   └── routes/
│       ├── campaigns.py       # /api/campaigns/* & /api/analytics
│       ├── compose.py         # /api/email/send & /api/compose/*
│       ├── emails.py          # /api/emails/* & /api/drafts/*
│       ├── gmail.py           # /api/gmail/*
│       ├── health.py          # /api/health
│       ├── recipients.py      # /api/recipients/upload
│       ├── resume.py          # /api/resume/*
│       └── templates.py       # /api/template
├── docs/
│   ├── FRONTEND_ARCHITECTURE.md   # Frontend architecture, hooks & UI audit
│   ├── BACKEND_ARCHITECTURE.md    # Flask factory, pipelines & backend audit
│   ├── API_REFERENCE.md           # All /api/* endpoints, payloads & status codes
│   ├── STORAGE.md                 # Atomic JSON locking & Phase 2 SQLite plan
│   ├── SECURITY.md                # Host/Origin/CSRF, OAuth PKCE & Phase 1 matrix
│   ├── BACKGROUND_SENDING_DESIGN.md # Approved SQLite + single-worker send design
│   └── ROADMAP.md                 # Phases 0–8 roadmap & Phase 1–2 execution plans
├── frontend/                  # Modularized React frontend (Vite) — see frontend/README.md
│   ├── main.jsx               # Vite DOM bootstrap entry point
│   ├── App.jsx                # Top-level MailCo coordinator
│   ├── constants/             # Navigation & IANA timezone catalogs
│   ├── services/              # Centralized CSRF API client & refresh controller
│   ├── utils/                 # Timezone/DST, status, email & recipient helpers
│   ├── hooks/                 # Domain state & lifecycle hooks
│   ├── components/            # Shared layout, campaign & email UI components
│   └── pages/                 # Top-level page views
├── index.html                 # Root HTML shell loading /frontend/main.jsx
├── email_template.txt         # User-editable Jinja2 outreach template
├── requirements.txt           # Pinned backend runtime dependencies
├── requirements-dev.txt       # Pinned test/lint dependencies (pytest, ruff, black)
└── tests/                     # Backend pytest suite + frontend suites (see tests/frontend/README.md)
```

---

## 📚 Architecture & Testing Documentation

- **Frontend Architecture & Audit**: [docs/FRONTEND_ARCHITECTURE.md](docs/FRONTEND_ARCHITECTURE.md) · [frontend/README.md](frontend/README.md)
- **Backend Architecture & Audit**: [docs/BACKEND_ARCHITECTURE.md](docs/BACKEND_ARCHITECTURE.md) · [backend/README.md](backend/README.md)
- **REST API Reference**: [docs/API_REFERENCE.md](docs/API_REFERENCE.md)
- **Storage & Locking**: [docs/STORAGE.md](docs/STORAGE.md)
- **Security Controls & Phase 1 Readiness**: [docs/SECURITY.md](docs/SECURITY.md)
- **Approved Background Sending Design (Phase 2)**: [docs/BACKGROUND_SENDING_DESIGN.md](docs/BACKGROUND_SENDING_DESIGN.md)
- **Engineering Roadmap (Phases 0–8)**: [docs/ROADMAP.md](docs/ROADMAP.md)
- **Test Suites (Backend & Frontend)**: [tests/README.md](tests/README.md) · [tests/frontend/README.md](tests/frontend/README.md)
