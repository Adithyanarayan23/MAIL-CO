"""MAIL-CO entry point. Run with `python app.py` or `flask --app app run`."""

import os

from backend import create_app
from backend.campaigns.scheduler import start_campaign_scheduler

app = create_app()

if os.getenv("FLASK_RUN_FROM_CLI", "").strip().lower() == "true" or os.getenv(
    "AUTO_START_SCHEDULER", ""
).strip().lower() in ("1", "true", "yes"):
    _auto_debug = os.getenv("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")
    start_campaign_scheduler(debug_mode=_auto_debug)

if __name__ == "__main__":
    debug_mode = os.getenv("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")
    start_campaign_scheduler(debug_mode=debug_mode)
    app.run(host="127.0.0.1", debug=debug_mode, port=5001)
