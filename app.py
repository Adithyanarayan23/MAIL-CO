"""MAIL-CO entry point. Run with `python app.py` or `flask --app app run`."""

import os

from backend import config, create_app
from backend.campaigns.scheduler import start_campaign_scheduler
from backend.storage import cleanup_stale_temp_files

app = create_app()


def _should_run_startup_maintenance(debug_mode: bool) -> bool:
    """Return True only in the active request-serving worker process (never reloader watcher or tests)."""
    if config.TESTING:
        return False
    if debug_mode and os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        return False
    return True


if os.getenv("FLASK_RUN_FROM_CLI", "").strip().lower() == "true" or os.getenv(
    "AUTO_START_SCHEDULER", ""
).strip().lower() in ("1", "true", "yes"):
    _auto_debug = os.getenv("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")
    if _should_run_startup_maintenance(_auto_debug):
        cleanup_stale_temp_files()
    start_campaign_scheduler(debug_mode=_auto_debug)

if __name__ == "__main__":
    debug_mode = os.getenv("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")
    if _should_run_startup_maintenance(debug_mode):
        cleanup_stale_temp_files()
    start_campaign_scheduler(debug_mode=debug_mode)
    app.run(host="127.0.0.1", debug=debug_mode, port=5001)
