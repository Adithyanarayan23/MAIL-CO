"""Campaign routes: CRUD, analytics, Send Now and cancellation."""

import copy
import time
from datetime import datetime, timedelta

from flask import Blueprint, jsonify, request

from backend import config
from backend.campaigns.sender import execute_campaign_send
from backend.campaigns.service import _recompute_campaign_delivery_stats
from backend.email_security import (
    EmailValidationError,
    is_blank_without_control_chars,
    validate_header_text,
)
from backend.helpers import (
    _clean_cell_value,
    _format_utc_iso,
    _parse_aware_utc_timestamp,
    _utc_now,
    _validate_timezone_identifier,
)
from backend.payload_validation import (
    PayloadValidationError,
    bounded_bool,
    bounded_int,
    bounded_list,
    bounded_string,
    enforce_no_unexpected_body,
    payload_error_response,
    require_json_object,
)
from backend.recipients import _normalize_recipients_list
from backend.storage import STORAGE_LOCK, load_campaigns, save_campaigns

bp = Blueprint("campaigns", __name__)


@bp.route("/api/campaigns", methods=["GET"])
def get_campaigns():
    """Return the full list of persisted campaigns as JSON."""
    campaigns = load_campaigns()
    return jsonify(campaigns)


@bp.route("/api/campaigns", methods=["POST"])
def create_campaign():
    """Create and persist a new draft campaign or future scheduled campaign.

    Inputs (JSON body):
        - name (str, required): Non-empty campaign display name.
        - recipients (list, required): Structured recipient dicts or email strings.
        - attachResume (bool, optional): Whether to attach the active PDF resume at send time.
        - scheduledAt (str, optional): Timezone-aware ISO-8601 future timestamp.
        - scheduledTimezone (str, optional): Valid IANA timezone identifier for UI display.

    Returns:
        HTTP 201 with created campaign object, or HTTP 400 on validation errors.
    """
    try:
        data = require_json_object(
            request,
            max_bytes=int(config.MAX_CAMPAIGN_CREATE_JSON_BYTES),
            allowed_keys={
                "name",
                "recipients",
                "attachResume",
                "scheduledAt",
                "scheduledTimezone",
            },
        )
    except PayloadValidationError as exc:
        return payload_error_response(exc)

    raw_name = data.get("name")
    if is_blank_without_control_chars(raw_name):
        return jsonify({"error": "Campaign name is required"}), 400
    try:
        campaign_name = validate_header_text(
            _clean_cell_value(raw_name) if isinstance(raw_name, str) else raw_name,
            field_name="Campaign name",
            max_length=int(config.MAX_CAMPAIGN_NAME_CHARS),
            allow_empty=False,
        )
        attach_resume = bounded_bool(
            data.get("attachResume"),
            field_name="attachResume",
            default=False,
        )
        raw_recipients = bounded_list(
            data.get("recipients", []),
            field_name="Recipients",
            min_items=1,
            max_items=int(config.MAX_CAMPAIGN_RECIPIENTS) * 2,
        )
    except PayloadValidationError as exc:
        return payload_error_response(exc)
    except EmailValidationError as exc:
        return jsonify({"error": str(exc)}), 400

    try:
        normalized_recipients = _normalize_recipients_list(
            raw_recipients,
            strict_email=True,
        )
    except EmailValidationError as exc:
        return jsonify({"error": str(exc)}), 400

    if not normalized_recipients:
        return jsonify({"error": "At least one valid recipient email is required"}), 400
    max_campaign_recipients = int(config.MAX_CAMPAIGN_RECIPIENTS)
    if len(normalized_recipients) > max_campaign_recipients:
        return (
            jsonify(
                {
                    "error": (
                        f"Campaign exceeds maximum limit of {max_campaign_recipients} unique "
                        f"recipients ({len(normalized_recipients)} provided)."
                    )
                }
            ),
            400,
        )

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
            raw_sched_str = bounded_string(
                data.get("scheduledAt"),
                field_name="scheduledAt",
                max_chars=64,
                allow_empty=False,
            )
            scheduled_utc, original_dt = _parse_aware_utc_timestamp(
                raw_sched_str,
                field_name="scheduledAt",
            )
        except PayloadValidationError as exc:
            return payload_error_response(exc)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        if raw_scheduled_tz is not None:
            try:
                tz_str = bounded_string(
                    raw_scheduled_tz,
                    field_name="scheduledTimezone",
                    max_chars=64,
                    allow_empty=False,
                )
                resolved_timezone = _validate_timezone_identifier(tz_str)
            except PayloadValidationError as exc:
                return payload_error_response(exc)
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
        max_horizon_days = int(config.MAX_SCHEDULE_HORIZON_DAYS)
        if scheduled_utc > now_utc + timedelta(days=max_horizon_days):
            return (
                jsonify(
                    {
                        "error": (
                            f"Scheduled time cannot be more than {max_horizon_days} days "
                            "in the future"
                        )
                    }
                ),
                400,
            )

        is_scheduled = True
        scheduled_at_utc_iso = _format_utc_iso(scheduled_utc)
        scheduled_created_utc_iso = _format_utc_iso(now_utc)

    # Hold STORAGE_LOCK across load -> unique ID generation -> append -> save so concurrent
    # POST /api/campaigns requests cannot collide on the same millisecond timestamp ID
    # or overwrite each other's newly created campaigns.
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
            "attachResume": attach_resume,
            "status": "scheduled" if is_scheduled else "draft",
            "createdAt": datetime.now().isoformat(),
            "emails": [],
            "stats": {
                "total": len(normalized_recipients),
                "sent": 0,
                "failed": 0,
                "opened": 0,
                "replied": 0,
            },
        }

        if is_scheduled:
            new_campaign.update(
                {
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
                }
            )

        campaigns.append(new_campaign)
        save_campaigns(campaigns)

    return jsonify(new_campaign), 201


@bp.route("/api/campaigns/<int:campaign_id>", methods=["GET"])
def get_campaign(campaign_id: int):
    """Return a single campaign by numeric ID, or HTTP 404 if not found."""
    campaigns = load_campaigns()
    campaign = next((c for c in campaigns if c.get("id") == campaign_id), None)
    if campaign:
        return jsonify(campaign)
    return jsonify({"error": "Campaign not found"}), 404


@bp.route("/api/campaigns/<int:campaign_id>", methods=["DELETE"])
def delete_campaign(campaign_id: int):
    """Delete a campaign by ID unless it is actively sending (returns HTTP 409 if sending)."""
    try:
        bounded_int(campaign_id, field_name="campaign_id", min_value=1)
        enforce_no_unexpected_body(request)
    except PayloadValidationError as exc:
        return payload_error_response(exc)

    with STORAGE_LOCK:
        campaigns = load_campaigns()
        target = next((c for c in campaigns if c.get("id") == campaign_id), None)
        if target and target.get("status") == "sending":
            return (
                jsonify(
                    {
                        "error": (
                            "Cannot delete a campaign while it is actively sending. "
                            "Cancel it first."
                        )
                    }
                ),
                409,
            )
        campaigns = [c for c in campaigns if c.get("id") != campaign_id]
        save_campaigns(campaigns)
    return jsonify({"success": True})


@bp.route("/api/analytics", methods=["GET"])
def get_analytics():
    """Aggregate and return overall campaign totals and open/reply percentage rates."""
    campaigns = load_campaigns()

    total_campaigns = len(campaigns)
    total_sent = sum(c.get("stats", {}).get("sent", 0) for c in campaigns)
    total_opened = sum(c.get("stats", {}).get("opened", 0) for c in campaigns)
    total_replied = sum(c.get("stats", {}).get("replied", 0) for c in campaigns)

    return jsonify(
        {
            "totalCampaigns": total_campaigns,
            "totalSent": total_sent,
            "totalOpened": total_opened,
            "totalReplied": total_replied,
            "openRate": (total_opened / total_sent * 100) if total_sent > 0 else 0,
            "replyRate": (total_replied / total_sent * 100) if total_sent > 0 else 0,
        }
    )


@bp.route("/api/campaigns/<int:campaign_id>/send", methods=["POST"])
def send_campaign(campaign_id: int):
    """Trigger immediate synchronous campaign execution via the shared execute_campaign_send
    pipeline.
    """
    try:
        bounded_int(campaign_id, field_name="campaign_id", min_value=1)
        enforce_no_unexpected_body(request)
    except PayloadValidationError as exc:
        return payload_error_response(exc)

    result, status_code = execute_campaign_send(campaign_id)
    return jsonify(result), status_code


@bp.route("/api/campaigns/<int:campaign_id>/cancel", methods=["POST"])
def cancel_campaign(campaign_id: int):
    """Cancel a 'scheduled' campaign immediately or request cooperative stop on a 'sending'
    campaign.

    Returns:
        - HTTP 200 with status='cancelled' if campaign was 'scheduled'.
        - HTTP 200 with status='sending' and cancelRequested=True if campaign is actively sending.
        - HTTP 404 if campaign does not exist.
        - HTTP 409 Conflict if campaign is already 'completed', 'cancelled', 'failed', or 'draft'.
    """
    try:
        bounded_int(campaign_id, field_name="campaign_id", min_value=1)
        enforce_no_unexpected_body(request)
    except PayloadValidationError as exc:
        return payload_error_response(exc)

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
            return (
                jsonify(
                    {
                        "success": True,
                        "status": "cancelled",
                        "cancelRequested": False,
                        "campaign": copy.deepcopy(campaign),
                    }
                ),
                200,
            )

        if current_status == "sending":
            campaign["cancelRequested"] = True
            _recompute_campaign_delivery_stats(campaign)
            save_campaigns(campaigns)
            return (
                jsonify(
                    {
                        "success": True,
                        "status": "sending",
                        "cancelRequested": True,
                        "message": (
                            "Cancellation requested; campaign will stop before sending "
                            "the next recipient."
                        ),
                        "campaign": copy.deepcopy(campaign),
                    }
                ),
                200,
            )

        if current_status == "completed":
            return (
                jsonify(
                    {
                        "error": "Campaign is already completed and cannot be cancelled",
                        "status": "completed",
                    }
                ),
                409,
            )

        return (
            jsonify(
                {
                    "error": f"Campaign in '{current_status}' status cannot be cancelled",
                    "status": current_status,
                }
            ),
            409,
        )
