"""Travel Planner — a small self-hosted trip planner and flight tracker.

Users add a flight number and a date; the app keeps departure/arrival times and
terminals up to date using FlightAware AeroAPI (with airframes.io as a fallback).

Refresh is deliberately lazy and adaptive so that a personal AeroAPI plan
($5/month, 10 queries/minute) is not exhausted.
"""

import fcntl
import json
import logging
import os
import re
import secrets
import threading
import time
import uuid
from datetime import datetime, timezone
from functools import wraps
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv("/app/.env", override=False)
load_dotenv(".env", override=False)

from flask import (
    Flask,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)

import alerts
import checkin
import mailer
import mobile
import providers

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("flightstatus.app")

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
DATA_DIR = os.environ.get("DATA_DIR", "/data")
USERS_FILE = os.environ.get("USERS_FILE", "/app/.users")
SECRET_KEY = os.environ.get("SECRET_KEY", "insecure-default-change-me")
PORT = int(os.environ.get("PORT", "8000"))
STORAGE = os.path.join(DATA_DIR, "flights.json")


def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


TTL_FAR = _env_int("REFRESH_FAR_SECONDS", 86400)
TTL_NEAR = _env_int("REFRESH_NEAR_SECONDS", 21600)
TTL_SOON = _env_int("REFRESH_SOON_SECONDS", 7200)
TTL_IMMINENT = _env_int("REFRESH_IMMINENT_SECONDS", 3600)
TTL_ACTIVE = _env_int("REFRESH_ACTIVE_SECONDS", 600)
TTL_CRUISE = _env_int("REFRESH_CRUISE_SECONDS", 1800)
TTL_STALE = _env_int("REFRESH_STALE_SECONDS", 1800)
TTL_UNKNOWN = _env_int("REFRESH_UNKNOWN_SECONDS", 3600)
# >48h out there is no live data, only the airline schedule, and /schedules
# costs roughly four times as much per call as /flights. Schedules also change
# rarely that far ahead, so poll them less often than live flights.
TTL_SCHEDULE = _env_int("REFRESH_SCHEDULE_SECONDS", 259200)
# A lookup that legitimately returns no flight should not be retried every five
# minutes (that would burn the daily budget on a single bad record).
TTL_NOT_FOUND = _env_int("REFRESH_NOT_FOUND_SECONDS", 3600)
AERO_MIN_INTERVAL = _env_int("AEROAPI_MIN_INTERVAL_SECONDS", 7)
AERO_MAX_DAILY = _env_int("AEROAPI_MAX_DAILY_CALLS", 30)
WORKER_INTERVAL = 10
AMTRAK_REFRESH_SECONDS = 1800
AMTRAK_TIMEZONE = ZoneInfo("America/New_York")
STATION_SEARCH_CACHE_SECONDS = 3600
STATION_SEARCH_CACHE_MAX = 256
STATION_SEARCH_MAX_PER_MINUTE = 30

# Consecutive-failure backoff for a single flight (seconds), so one flight that
# keeps erroring cannot spin the worker every tick.
FETCH_BACKOFF_SECONDS = (300, 900, 3600, 10800, 21600)

# Minimum gap between repeated "refresh worker error" tracebacks, so a
# persistent fault cannot emit one log entry per worker tick.
WORKER_ERROR_LOG_INTERVAL = 300

ALERT_LEAD_MINUTES = _env_int("ALERT_LEAD_MINUTES", 120)
ALERT_RETRY_SECONDS = _env_int("ALERT_RETRY_SECONDS", 300)
ALERT_MAX_RETRIES = 5
WORKER_LOCK_FILE = os.path.join(DATA_DIR, ".worker.lock")

IDENT_RE = re.compile(r"^[A-Z0-9]{3,8}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DUPLICATE_FLIGHT_MESSAGE = (
    "This flight number and departure date are already tracked. Each flight can "
    "be tracked once; find the existing flight in its trip or under Unassigned flights."
)

TRIP_ITEM_FIELDS = {
    "hotel": (
        "name", "check_in", "check_out", "address", "confirmation", "phone", "url",
        "notes",
    ),
    "amtrak": (
        "name", "train_number", "service_date", "depart_from", "depart_from_id",
        "arrive_at", "arrive_at_id", "departure_at", "arrival_at",
        "confirmation", "url", "notes",
    ),
    "rental_car": (
        "name", "pickup_at", "return_at", "pickup_location", "return_location",
        "confirmation", "phone", "url", "notes",
    ),
    "activity": (
        "name", "provider", "start_at", "end_at", "location", "confirmation",
        "url", "notes",
    ),
    "restaurant": (
        "name", "reservation_at", "location", "confirmation", "phone", "url",
        "notes",
    ),
    "other": ("name", "start_at", "end_at", "location", "confirmation", "url", "notes"),
    "flight": ("name", "flight_number", "flight_date", "cc"),
}

app = Flask(__name__)
app.secret_key = SECRET_KEY
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
)

STATE_LOCK = threading.RLock()
_rate_lock = threading.Lock()
_last_call_ts = 0.0
_station_search_cache = {}
_station_search_requests = []
_station_search_lock = threading.Lock()


# --------------------------------------------------------------------------- #
# Storage
# --------------------------------------------------------------------------- #
def _empty_store():
    return {"version": 1, "flights": [], "aero_calls": {}, "aero_limit_notified": {}}


def load_store():
    try:
        with open(STORAGE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return _empty_store()
    data.setdefault("flights", [])
    data.setdefault("trips", [])
    data.setdefault("aero_calls", {})
    data.setdefault("aero_limit_notified", {})
    return data


def save_store(store):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = STORAGE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(store, fh, indent=2, sort_keys=True)
    os.replace(tmp, STORAGE)


def _parse_ts(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):
        return None


# --------------------------------------------------------------------------- #
# Refresh scheduling
# --------------------------------------------------------------------------- #
def _is_airborne(data):
    """True once the flight has left the ground.

    AeroAPI sets `actual_off` at wheels-up; fall back to the status string for
    providers that only expose a coarse status.
    """
    if data.get("actual_off"):
        return True
    status = (data.get("status") or "").lower()
    return any(word in status for word in ("en route", "airborne", "in flight"))


def compute_ttl(data, now_ts):
    """Seconds before this flight should be re-queried, or None to stop."""
    if not data:
        return TTL_UNKNOWN
    if data.get("cancelled") or data.get("actual_in"):
        return None
    dep = _parse_ts(data.get("estimated_out") or data.get("scheduled_out"))
    arr = _parse_ts(
        data.get("actual_in") or data.get("estimated_in") or data.get("scheduled_in")
    )
    if dep is None:
        return TTL_UNKNOWN
    if now_ts >= dep - 3600:
        if arr and now_ts >= arr:
            return TTL_STALE
        # On the ground (before departure) gate changes matter, and in the last
        # hour before arrival the arrival gate/landing alert does too. In
        # between, during cruise, only the ETA really moves, so poll slowly.
        if _is_airborne(data) and (arr is None or now_ts < arr - 3600):
            return TTL_CRUISE
        return TTL_ACTIVE
    if now_ts >= dep - 3 * 3600:
        return TTL_IMMINENT
    if now_ts >= dep - 12 * 3600:
        return TTL_SOON
    if now_ts >= dep - 48 * 3600:
        return TTL_NEAR
    if data.get("source") == "schedules":
        # Never let the long schedule interval jump over the live window: wake
        # up by dep-48h even when that is sooner than the full interval.
        return max(300, min(TTL_SCHEDULE, int(dep - 48 * 3600 - now_ts)))
    return TTL_FAR


def compute_final(data, now_ts):
    if not data:
        return False
    if data.get("cancelled") or data.get("actual_in"):
        return True
    # Stop chasing an actual arrival time three hours after the (possibly
    # updated) ETA; otherwise a missing actual_in keeps polling for six hours
    # past the scheduled arrival.
    arrival = _parse_ts(data.get("estimated_in") or data.get("scheduled_in"))
    if arrival and now_ts > arrival + 3 * 3600:
        if not _is_airborne(data) or now_ts > arrival + 12 * 3600:
            return True
    return False


def should_fetch(flight, now_ts):
    if flight.get("refresh_requested"):
        return True
    if flight.get("final"):
        return False
    # Honour failure backoff before anything else, so a flight that keeps
    # raising is not retried on every worker tick.
    if now_ts < float(flight.get("next_fetch_ts") or 0):
        return False
    last_fetched = flight.get("last_fetched_ts") or 0
    if not flight.get("data"):
        return now_ts - (flight.get("last_attempt_ts") or 0) >= TTL_NOT_FOUND
    ttl = compute_ttl(flight["data"], now_ts)
    if ttl is None:
        return False
    return now_ts - last_fetched >= ttl


def _today():
    return datetime.now(timezone.utc).date().isoformat()


def _aero_calls_today(store):
    return int(store.get("aero_calls", {}).get(_today(), 0))


def _respect_rate_limit():
    global _last_call_ts
    with _rate_lock:
        wait = AERO_MIN_INTERVAL - (time.time() - _last_call_ts)
        if wait > 0:
            time.sleep(wait)
        _last_call_ts = time.time()


def _not_found_message(ident, date_str):
    return (
        f"No {ident} flight found departing {date_str}. "
        "Double-check the flight number and the departure date "
        "(a flight's date is the local date at its departure airport)."
    )


def _valid_date(value):
    if not value:
        return True
    if not DATE_RE.match(value):
        return False
    try:
        datetime.strptime(value, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def _trip_owned(store, trip_id, owner):
    return next(
        (
            trip for trip in store.get("trips", [])
            if trip.get("id") == trip_id and trip.get("owner") == owner
        ),
        None,
    )


def _trip_item_payload(payload, current=None):
    """Validate and normalize a typed itinerary item's fields."""
    item_type = str(payload.get("type") or (current or {}).get("type") or "").strip()
    # Keep previously saved Train items editable after the type was renamed.
    if item_type == "train":
        item_type = "amtrak"
    allowed = TRIP_ITEM_FIELDS.get(item_type)
    if not allowed:
        return None, "Choose a supported itinerary item type"
    result = {"type": item_type}
    for field in allowed:
        value = payload.get(field, (current or {}).get(field, ""))
        value = str(value or "").strip()
        max_length = 5000 if field == "notes" else 500
        result[field] = value[:max_length]
    if item_type == "amtrak":
        if not result.get("service_date") and result.get("departure_at"):
            result["service_date"] = result["departure_at"][:10]
        if result.get("service_date") and not _valid_date(result["service_date"]):
            return None, "Enter a valid Amtrak service date (YYYY-MM-DD)"
    if item_type == "flight":
        result["name"] = result.get("flight_number", "")
    if not result.get("name"):
        return None, "Enter a name for this itinerary item"
    url = result.get("url", "")
    if url and not url.lower().startswith(("https://", "http://")):
        return None, "Links must start with http:// or https://"
    if item_type == "flight":
        ident, flight_date, cc, error = _validated_flight_fields(
            {
                "ident": result.get("flight_number"),
                "date": result.get("flight_date"),
                "cc": result.get("cc"),
            }
        )
        if error:
            return None, error
        result.update(
            {
                "name": ident,
                "flight_number": ident,
                "flight_date": flight_date,
                "cc": cc or "",
            }
        )
    return result, None


def _remember_expected_destination(flight, data):
    """Record the arrival airport the flight is planned to use.

    A diversion changes the current destination but not this value, so the UI
    can still show where the flight was supposed to land. Captured once, on the
    first successful lookup, so a later diversion cannot rewrite it.
    """
    if not data or flight.get("expected_destination"):
        return
    destination = data.get("destination")
    if isinstance(destination, dict) and alerts.airport_code(destination):
        flight["expected_destination"] = dict(destination)


def _is_diverted(flight):
    """True when the flight is (or was) headed somewhere other than planned."""
    data = flight.get("data") or {}
    if data.get("diverted"):
        return True
    expected_code = alerts.airport_code(flight.get("expected_destination"))
    current_code = alerts.airport_code(data.get("destination"))
    if not (expected_code and current_code) or expected_code == current_code:
        return False
    # Before departure a destination change is a schedule change, not a
    # diversion.
    return bool(data.get("actual_out"))


def _record_fetch_failure(flight, now_ts):
    """Count a failed fetch and schedule the next attempt with backoff.

    Without this a flight that raises on every attempt is re-fetched on the
    next worker tick (10s), which produces an unbounded error loop.
    """
    fails = int(flight.get("fetch_fail_count") or 0) + 1
    flight["fetch_fail_count"] = fails
    # 5m, 15m, 1h, 3h, then 6h — index clamped to the last entry.
    idx = min(fails - 1, len(FETCH_BACKOFF_SECONDS) - 1)
    delay = FETCH_BACKOFF_SECONDS[idx]
    flight["next_fetch_ts"] = now_ts + delay
    return delay


def perform_fetch(store, flight):
    """Query providers for one flight and update it in place.

    Returns True when the flight's stored state was modified, so the caller
    only rewrites the store when something actually moved.
    """
    use_aero = bool(providers.aero_key())
    if use_aero:
        if _aero_calls_today(store) >= AERO_MAX_DAILY:
            flight["error"] = "Daily AeroAPI limit reached; will resume tomorrow"
            # Clear the manual-refresh flag and record the deferral against
            # last_fetched_ts, so should_fetch() waits out the normal TTL
            # instead of re-checking every 5 minutes and rewriting the store
            # on every worker tick.
            now_ts = time.time()
            flight["last_attempt_ts"] = now_ts
            flight["last_fetched_ts"] = now_ts
            flight["refresh_requested"] = False
            return True
        _respect_rate_limit()
        calls = store.setdefault("aero_calls", {})
        calls[_today()] = calls.get(_today(), 0) + 1

    failed = False
    try:
        data = providers.lookup(flight["ident"], flight["date"])
        flight["data"] = data
        _remember_expected_destination(flight, data)
        if data:
            flight["error"] = None
        else:
            flight["error"] = _not_found_message(flight["ident"], flight["date"])
    except providers.ProviderError as exc:
        # Expected upstream problems (503, rate limit, bad key): a legitimate
        # answer, not a bug, so no traceback. Backoff still applies.
        failed = True
        log.warning("fetch failed for %s: %s", flight.get("ident"), exc)
        flight["error"] = str(exc)
        data = flight.get("data")
    except Exception as exc:  # defensive - unexpected bug in our own code
        failed = True
        log.exception("unexpected error fetching %s", flight.get("ident"))
        flight["error"] = f"Lookup failed: {exc}"
        data = flight.get("data")

    now_ts = time.time()
    flight["last_fetched_ts"] = now_ts
    flight["last_fetched"] = datetime.now(timezone.utc).isoformat()
    flight["last_attempt_ts"] = now_ts
    flight["refresh_requested"] = False
    if failed:
        delay = _record_fetch_failure(flight, now_ts)
        log.info(
            "next attempt for %s in %ss (failure %s)",
            flight.get("ident"),
            delay,
            flight["fetch_fail_count"],
        )
    else:
        flight["fetch_fail_count"] = 0
        flight["next_fetch_ts"] = 0
    if flight.get("data"):
        flight["final"] = compute_final(flight["data"], now_ts)
    return True


def _notify_aero_limit(store, now_ts):
    """Email once per UTC day when the daily AeroAPI allowance is exhausted."""
    if _aero_calls_today(store) < AERO_MAX_DAILY:
        return False
    today = _today()
    notified = store.setdefault("aero_limit_notified", {})
    if notified.get(today):
        return False
    if now_ts < float(store.get("aero_limit_notify_retry_at") or 0):
        return False

    stale = sorted({f.get("ident") for f in store.get("flights", []) if f.get("error")})
    bullets = [f"Calls used: {AERO_MAX_DAILY} of {AERO_MAX_DAILY}"]
    bullets += [f"May be stale: {ident}" for ident in stale]
    footer = (
        "The counter resets at 00:00 UTC and refreshing resumes automatically. "
        "Raise AEROAPI_MAX_DAILY_CALLS in .env for more headroom."
    )
    subject, text, html_body = alerts.render_notice(
        f"AeroAPI daily limit reached ({AERO_MAX_DAILY} calls)",
        [
            f"Travel Planner has used its full AeroAPI allowance for the UTC day {today}.",
        ],
        bullets,
        footer,
    )

    recipient = mailer.default_recipient()
    if not mailer.configured() or not recipient:
        notified[today] = now_ts
        store.pop("aero_limit_notify_retry_at", None)
        log.warning("AeroAPI daily limit reached but alerts are not configured")
        return True

    try:
        mailer.send(recipient, subject, text, html_body)
    except mailer.MailError as exc:
        log.warning("could not send AeroAPI limit notice: %s", exc)
        store["aero_limit_notify_retry_at"] = now_ts + 600
        return True

    notified[today] = now_ts
    store.pop("aero_limit_notify_retry_at", None)
    for day in [d for d in notified if d != today]:
        notified.pop(day, None)
    return True


_worker_lock_handle = None


def _acquire_worker_lock():
    """Cross-process lock so only one gunicorn worker refreshes/sends at a time."""
    global _worker_lock_handle
    os.makedirs(DATA_DIR, exist_ok=True)
    if _worker_lock_handle is None:
        _worker_lock_handle = open(WORKER_LOCK_FILE, "w")
    try:
        fcntl.flock(_worker_lock_handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _amtrak_today():
    """API.SH dates Amtrak service days in US Eastern time."""
    return datetime.now(AMTRAK_TIMEZONE).date().isoformat()


def _amtrak_item_service_date(item):
    return (
        item.get("service_date")
        or (item.get("departure_at") or "")[:10]
    )


def _amtrak_item_runs_today(item, today):
    service_date = _amtrak_item_service_date(item)
    if not _valid_date(service_date):
        return False
    arrival_date = (item.get("arrival_at") or "")[:10] or service_date
    if not _valid_date(arrival_date):
        arrival_date = service_date
    # Long-distance runs can cross midnight. Query only on calendar dates the
    # planned journey spans, using the original Amtrak service date each time.
    return service_date <= today <= max(service_date, arrival_date)


def _normal_station_text(value):
    if not value:
        return ""
    value = str(value).split(" — ", 1)[0].lower()
    return re.sub(r"[^a-z0-9]+", "", value)


def _amtrak_stop_matches(query, station):
    wanted = _normal_station_text(query)
    if not wanted:
        return False
    candidates = [
        _normal_station_text(station.get(key))
        for key in ("name", "facility", "code")
        if station.get(key)
    ]
    combined = _normal_station_text(
        " ".join(str(station.get(key) or "") for key in ("name", "facility", "code"))
    )
    return any(wanted in value or value in wanted for value in candidates) or (
        bool(combined) and wanted in combined
    )


def _amtrak_event_delay(event):
    if not isinstance(event, dict):
        return None
    value = event.get("delay_minutes")
    if value is not None:
        try:
            return int(round(float(value)))
        except (TypeError, ValueError):
            pass
    message = str(event.get("message") or "")
    match = re.search(r"(\d+)\s*(?:minutes?|mins?|mi)?\s*(early|late)", message, re.I)
    if match:
        minutes = int(match.group(1))
        return -minutes if match.group(2).lower() == "early" else minutes
    scheduled = event.get("scheduled")
    actual = event.get("time")
    if scheduled and actual:
        scheduled_ts = _parse_ts(scheduled)
        actual_ts = _parse_ts(actual)
        if scheduled_ts is not None and actual_ts is not None:
            return int(round((actual_ts - scheduled_ts) / 60))
    return None


def _normalise_amtrak_event(event, time_zone=None):
    if not isinstance(event, dict):
        return None
    return {
        "scheduled": event.get("scheduled"),
        "time": event.get("time"),
        "time_type": event.get("time_type"),
        "time_zone": time_zone,
        "status": event.get("status"),
        "message": event.get("message"),
        "delay_minutes": _amtrak_event_delay(event),
    }


def _amtrak_current_location(entry, stops):
    current = entry.get("last_known_location") or {}
    reported_station = current.get("station") or current.get("name") or ""
    if isinstance(reported_station, dict):
        reported_station = (
            reported_station.get("facility")
            or reported_station.get("name")
            or reported_station.get("code")
            or ""
        )
    reported_index = max(
        (
            index for index, stop in enumerate(stops)
            if _amtrak_stop_matches(
                reported_station, stop.get("station") or {}
            )
        ),
        default=-1,
    )

    actual_index = -1
    for index, stop in enumerate(stops):
        for event_name in ("arrival", "departure"):
            event = stop.get(event_name) or {}
            event_status = str(event.get("status") or "").lower()
            if (
                str(event.get("time_type") or "").upper() == "ACTUAL"
                or "arriv" in event_status
                or "depart" in event_status
            ):
                actual_index = index
                break

    if actual_index > reported_index:
        station = stops[actual_index].get("station") or {}
        location = (
            station.get("facility")
            or station.get("name")
            or station.get("code")
            or ""
        )
        if location:
            return location, "stop_times"
    return str(reported_station), "last_known"


def _amtrak_summary_delay(summary):
    match = re.search(
        r"\b(\d+)\s*MIN(?:UTE)?S?\s+(EARLY|LATE)\b",
        str(summary or ""),
        re.I,
    )
    if not match:
        return None
    minutes = int(match.group(1))
    return -minutes if match.group(2).upper() == "EARLY" else minutes


def _normalise_amtrak_status(item, payload, checked_at):
    trains = payload.get("trains") or []
    number = str(item.get("train_number") or "").strip().casefold()
    candidates = []
    for entry in trains:
        train = entry.get("train") or {}
        if (
            str(train.get("number") or "").strip().casefold() == number
            and str(train.get("date") or _amtrak_item_service_date(item))
            == _amtrak_item_service_date(item)
        ):
            candidates.append(entry)
    if not candidates:
        return None

    def route_score(entry):
        train = entry.get("train") or {}
        origin = train.get("origin") or {}
        destination = train.get("destination") or {}
        score = int(_amtrak_stop_matches(item.get("depart_from"), origin))
        score += int(_amtrak_stop_matches(item.get("arrive_at"), destination))
        stops = entry.get("stops") or []
        score += int(any(
            _amtrak_stop_matches(item.get("depart_from"), stop.get("station") or {})
            for stop in stops
        ))
        score += int(any(
            _amtrak_stop_matches(item.get("arrive_at"), stop.get("station") or {})
            for stop in stops
        ))
        return score

    entry = max(candidates, key=route_score)
    train = entry.get("train") or {}
    stops = entry.get("stops") or []
    if not stops:
        return None

    origin_index = next(
        (
            index for index, stop in enumerate(stops)
            if _amtrak_stop_matches(item.get("depart_from"), stop.get("station") or {})
        ),
        0,
    )
    destination_matches = [
        index for index, stop in enumerate(stops)
        if _amtrak_stop_matches(item.get("arrive_at"), stop.get("station") or {})
    ]
    after_origin = [index for index in destination_matches if index > origin_index]
    if after_origin:
        destination_index = after_origin[0]
    elif destination_matches:
        destination_index = destination_matches[0]
    else:
        destination_index = len(stops) - 1
    origin_stop = stops[origin_index]
    destination_stop = stops[destination_index]
    origin_station = origin_stop.get("station") or {}
    destination_station = destination_stop.get("station") or {}
    departure = _normalise_amtrak_event(
        origin_stop.get("departure") or origin_stop.get("arrival"),
        origin_station.get("time_zone"),
    )
    arrival = _normalise_amtrak_event(
        destination_stop.get("arrival") or destination_stop.get("departure"),
        destination_station.get("time_zone"),
    )
    delay = (arrival or {}).get("delay_minutes")
    if delay is None:
        delay = (departure or {}).get("delay_minutes")
    summary = str(entry.get("summary") or "").strip()
    summary_delay = _amtrak_summary_delay(summary)
    summary_lower = summary.lower()
    arrival_status = " ".join(
        str((arrival or {}).get(field) or "")
        for field in ("status", "message")
    ).lower()
    cancelled = "cancel" in summary_lower or any(
        "cancel" in str(
            (stop.get("arrival") or {}).get("status")
            or (stop.get("departure") or {}).get("status")
            or ""
        ).lower()
        for stop in stops
    )
    summary_arrival = re.search(r"\bARRIVED\s+AT\s+([A-Z0-9]+)\b", summary.upper())
    arrival_status = str((arrival or {}).get("status") or "").lower()
    arrived = (
        str((arrival or {}).get("time_type") or "").upper() == "ACTUAL"
        or "arriv" in arrival_status
        or bool(
            summary_arrival
            and destination_station.get("code")
            and summary_arrival.group(1) == destination_station.get("code")
        )
    )
    if cancelled:
        status = "Cancelled"
    elif arrived:
        status = "Arrived"
    elif delay is not None and delay >= 15:
        status = "Delayed"
    elif "delay" in arrival_status or "late" in arrival_status:
        status = "Delayed"
    elif "on time" in arrival_status:
        status = "On time"
    elif delay is not None:
        status = "On time"
    elif summary_delay is not None:
        status = "Delayed" if summary_delay >= 15 else "On time"
    elif "delay" in summary_lower or "late" in summary_lower:
        status = "Delayed"
    elif "on time" in summary_lower or "ontime" in summary_lower:
        status = "On time"
    else:
        status = "In progress"

    def station_summary(stop):
        station = stop.get("station") or {}
        return {
            "name": station.get("facility") or station.get("name") or "",
            "code": station.get("code") or "",
        }

    current_location, current_location_source = _amtrak_current_location(entry, stops)
    return {
        "train_number": str(train.get("number") or item.get("train_number") or ""),
        "route": train.get("route") or "",
        "status": status,
        "summary": summary,
        "summary_delay_minutes": summary_delay,
        "origin": station_summary(origin_stop),
        "destination": station_summary(destination_stop),
        "current_location": current_location,
        "current_location_source": current_location_source,
        "departure": departure,
        "arrival": arrival,
        "delay_minutes": delay,
        "arrived": arrived,
        "cancelled": cancelled,
        "checked_at": checked_at,
    }


def _amtrak_alert_snapshot(status):
    status_category = status.get("status")
    delay = status.get("delay_minutes")
    # A small route-summary delay can coexist with stop-level "On Time" reports;
    # don't email for a sub-15-minute variation.
    if status_category == "Delayed" and delay is not None and 0 < delay < 15:
        status_category = "On time"
    return {
        "status": status_category,
        "delay_minutes": delay,
        "summary_delay_minutes": status.get("summary_delay_minutes"),
        "cancelled": bool(status.get("cancelled")),
    }


def _amtrak_arrived_at_destination(status):
    """Reject legacy false Arrived snapshots that refer to an intermediate stop."""
    if not status.get("arrived"):
        return False
    arrival = status.get("arrival") or {}
    if str(arrival.get("time_type") or "").upper() == "ACTUAL":
        return True
    if "arriv" in str(arrival.get("status") or "").lower():
        return True
    summary_arrival = re.search(
        r"\bARRIVED\s+AT\s+([A-Z0-9]+)\b",
        str(status.get("summary") or "").upper(),
    )
    destination_code = (status.get("destination") or {}).get("code")
    return bool(
        summary_arrival
        and destination_code
        and summary_arrival.group(1) == destination_code
    )


def _amtrak_alert_message(previous, current):
    old_status = previous.get("status") or "Unknown"
    new_status = current.get("status") or "Unknown"
    if current.get("cancelled") and not previous.get("cancelled"):
        return "The train has been cancelled."
    if previous.get("cancelled") and not current.get("cancelled"):
        return "The cancellation is no longer reported."
    if old_status != new_status and new_status in ("Delayed", "On time", "Arrived"):
        return f"Status changed from {old_status} to {new_status}."
    old_delay = previous.get("delay_minutes")
    new_delay = current.get("delay_minutes")
    if (
        new_status == "Delayed"
        and old_delay is not None
        and new_delay is not None
        and abs(new_delay - old_delay) >= 15
    ):
        direction = "increased" if new_delay > old_delay else "decreased"
        return f"The estimated arrival delay {direction} from {old_delay} to {new_delay} minutes."
    return None


def _apply_amtrak_alerts(trip, item, status, now_ts):
    state = item.setdefault(
        "amtrak_alert_state",
        {"ident": f"Amtrak {item.get('train_number') or ''}".strip()},
    )
    snapshot = _amtrak_alert_snapshot(status)
    previous = state.get("snapshot")
    if previous is None:
        state["snapshot"] = snapshot
        return True
    if previous.get("status") == "Arrived" and not _amtrak_arrived_at_destination(status):
        # Re-baseline false "Arrived" snapshots created when an older release
        # treated arrival at any intermediate stop as arrival at the destination.
        state["snapshot"] = snapshot
        return True
    if "summary_delay_minutes" not in previous:
        # Re-baseline snapshots from the older model that mixed the train's
        # run-level summary with the selected destination's arrival estimate.
        state["snapshot"] = snapshot
        return True
    message = _amtrak_alert_message(previous, snapshot)
    if not message or now_ts < _alert_backoff(state, now_ts):
        return False

    train_number = item.get("train_number") or ""
    route = status.get("route") or ""
    subject = f"[Travel Planner] Amtrak {train_number}: {status.get('status') or 'Status update'}"
    bullets = [message]
    if route:
        bullets.append(f"Route: {route}")
    if status.get("current_location"):
        bullets.append(f"Last reported at: {status['current_location']}")
    if status.get("delay_minutes") is not None:
        bullets.append(f"Estimated arrival delay: {status['delay_minutes']} minutes")

    def _push():
        if trip.get("owner"):
            mobile.send_push(
                trip["owner"],
                subject.replace("[Travel Planner] ", ""),
                "\n".join(bullets),
                {"trip_id": trip.get("id"), "item_id": item.get("id")},
            )

    owner_flight = {"owner": trip.get("owner")}
    recipient = _mail_ready(owner_flight)
    if not recipient:
        # Email isn't set up for this user; push still goes out.
        _push()
        state["snapshot"] = snapshot
        state["fail_count"] = 0
        state.pop("retry_at", None)
        return True

    footer = (
        f"Service date: {_amtrak_item_service_date(item)}. "
        "Live status supplied by API.SH."
    )
    rendered = alerts.render_notice(
        subject,
        [f"Amtrak train {train_number} status changed."],
        bullets,
        footer,
    )
    try:
        mailer.send(recipient, *rendered)
    except mailer.MailError as exc:
        log.warning("Amtrak status alert for train %s not sent: %s", train_number, exc)
        _record_failure(state, now_ts)
        return True

    _push()
    state["snapshot"] = snapshot
    state["fail_count"] = 0
    state.pop("retry_at", None)
    return True


def _refresh_amtrak_item(trip, item, now_ts, today, response_cache):
    if not _amtrak_item_runs_today(item, today):
        return False
    old_status = item.get("amtrak_status") or {}
    if old_status.get("arrived") and not _amtrak_arrived_at_destination(old_status):
        # Correct old snapshots where "ARRIVED AT [intermediate stop]" was
        # incorrectly treated as arrival at the user's selected destination.
        item["amtrak_status_next_fetch_ts"] = 0
    elif _amtrak_arrived_at_destination(old_status) or old_status.get("cancelled"):
        return False
    if now_ts < float(item.get("amtrak_status_next_fetch_ts") or 0):
        return False

    train_number = str(item.get("train_number") or "").strip()
    service_date = _amtrak_item_service_date(item)
    if not train_number or not service_date:
        return False
    cache_key = (train_number.casefold(), service_date)
    if cache_key not in response_cache:
        try:
            response_cache[cache_key] = (
                providers.apish_amtrak_status(train_number, service_date),
                None,
            )
        except providers.ProviderError as exc:
            response_cache[cache_key] = (None, str(exc))
    payload, error = response_cache[cache_key]

    checked_at = datetime.now(timezone.utc).isoformat()
    item["amtrak_status_checked_at"] = checked_at
    item["amtrak_status_checked_ts"] = now_ts
    item["amtrak_status_next_fetch_ts"] = now_ts + AMTRAK_REFRESH_SECONDS
    if error:
        item["amtrak_status_error"] = error
        log.warning("Amtrak status lookup failed for train %s: %s", train_number, error)
        return True
    if not payload:
        item["amtrak_status_error"] = "No live status found for this train and service date"
        return True

    status = _normalise_amtrak_status(item, payload, checked_at)
    if not status:
        item["amtrak_status_error"] = "No matching train run or stop data was returned"
        return True
    item["amtrak_status"] = status
    item.pop("amtrak_status_error", None)
    _apply_amtrak_alerts(trip, item, status, now_ts)
    return True


def _worker():
    last_error_log = 0.0
    while True:
        try:
            if _acquire_worker_lock():
                with STATE_LOCK:
                    store = load_store()
                    now_ts = time.time()
                    changed = False
                    today = _today()
                    if store.get("last_prune_date") != today:
                        before = len(store["flights"])
                        store["flights"] = [
                            f for f in store["flights"]
                            if not f.get("final") or f.get("trip_id")
                        ]
                        if len(store["flights"]) != before:
                            changed = True
                        store["last_prune_date"] = today
                        changed = True
                    for flight in store["flights"]:
                        if should_fetch(flight, now_ts):
                            if perform_fetch(store, flight):
                                changed = True
                        if _apply_alerts(flight, now_ts):
                            changed = True
                    if providers.apish_key():
                        amtrak_today = _amtrak_today()
                        amtrak_cache = {}
                        for trip in store.get("trips", []):
                            for item in trip.get("items", []):
                                if item.get("type") in ("amtrak", "train"):
                                    if _refresh_amtrak_item(
                                        trip, item, now_ts, amtrak_today, amtrak_cache
                                    ):
                                        changed = True
                    if _notify_aero_limit(store, now_ts):
                        changed = True
                    if changed:
                        save_store(store)
        except Exception:  # pragma: no cover - keep the worker alive
            # The per-flight backoff above stops a poison flight spinning the
            # worker, but this is the last-ditch net: rate-limit the traceback
            # so a persistent fault cannot fill the log with one entry per tick.
            now = time.time()
            if now - last_error_log >= WORKER_ERROR_LOG_INTERVAL:
                log.exception("refresh worker error")
                last_error_log = now
        time.sleep(WORKER_INTERVAL)


# --------------------------------------------------------------------------- #
# Alerts
# --------------------------------------------------------------------------- #
def resolve_recipient(flight):
    """Email address that should receive alerts for this flight."""
    users = load_users()
    owner = flight.get("owner")
    if owner and owner in users:
        address = users[owner].get("email")
        if address:
            return address
    return mailer.default_recipient()


def _mail_ready(flight):
    if flight.get("alerts_disabled"):
        return None
    if not mailer.configured():
        return None
    return resolve_recipient(flight)


def _send_alert(flight, rendered, push=None):
    """Email an alert and push it to the owner's phones.

    `push` optionally overrides the push content: {"title", "body", "kind", "url"}.
    """
    result = _send_email_alert(flight, rendered)
    # Push once per alert: on "retry" the email will be re-attempted and we would
    # otherwise push a duplicate each time. Push is best-effort and never raises.
    if result != "retry" and not flight.get("alerts_disabled") and flight.get("owner"):
        subject, text, _html = rendered
        push = push or {}
        mobile.send_push(
            flight["owner"],
            push.get("title") or subject.replace("[Travel Planner] ", "", 1),
            push.get("body") or text,
            {
                "flight_id": flight.get("id"),
                "trip_id": flight.get("trip_id"),
                "kind": push.get("kind"),
                "url": push.get("url"),
            },
        )
    return result


def _send_email_alert(flight, rendered):
    subject, text, html_body = rendered
    recipient = _mail_ready(flight)
    if not recipient:
        return "skip"
    cc = flight.get("cc")
    try:
        mailer.send(recipient, subject, text, html_body, cc=cc)
        return "sent"
    except mailer.MailError as exc:
        log.warning("alert for %s not sent: %s", flight.get("ident"), exc)
        return "retry"


def _alert_backoff(state, now_ts):
    """Return the timestamp before which no send should be attempted."""
    return float(state.get("retry_at") or 0)


def _record_failure(state, now_ts):
    state["fail_count"] = int(state.get("fail_count") or 0) + 1
    if state["fail_count"] >= ALERT_MAX_RETRIES:
        state["retry_at"] = now_ts + 86400
        state["fail_count"] = 0
        log.error(
            "giving up on alerts for %s for 24h after repeated send failures",
            state.get("ident"),
        )
    else:
        state["retry_at"] = now_ts + ALERT_RETRY_SECONDS


def _apply_alerts(flight, now_ts):
    """Diff the current data against the last alerted state; email on change."""
    data = flight.get("data")
    if not data:
        return False

    state = flight.setdefault("alerts", {})
    state.setdefault("ident", flight.get("ident"))
    changed = False

    snapshot = alerts.snapshot(data)
    previous = state.get("snapshot")

    if previous is None:
        # First time we have data: remember it without emailing.
        state["snapshot"] = snapshot
        return True

    changes = alerts.build_changes(previous, snapshot, data)
    if changes and now_ts >= _alert_backoff(state, now_ts):
        result = _send_alert(flight, alerts.render_changes(flight, data, changes))
        if result in ("sent", "skip"):
            # "skip" = alerts not configured / no recipient: move on quietly so
            # configuring SMTP later doesn't replay a backlog of old changes.
            state["snapshot"] = snapshot
            state["fail_count"] = 0
            state.pop("retry_at", None)
            changed = True
        elif result == "retry":
            _record_failure(state, now_ts)
            changed = True

    if _apply_reminder(flight, data, state, now_ts):
        changed = True
    if _apply_checkin_reminder(flight, data, state, now_ts):
        changed = True
    return changed


def _apply_checkin_reminder(flight, data, state, now_ts):
    """Email once when the operating carrier's standard check-in window opens."""
    if (
        flight.get("final")
        or data.get("actual_out")
        or data.get("cancelled")
    ):
        return False
    dep_value = data.get("scheduled_out") or data.get("estimated_out")
    dep_ts = _parse_ts(dep_value)
    if not dep_value or dep_ts is None or now_ts >= dep_ts:
        return False

    rule = checkin.policy_for(data, flight.get("ident"))
    reminder_for = f"{dep_value}:{rule.carrier_code}:{rule.hours_before}"
    if state.get("checkin_reminder_for") == reminder_for:
        return False
    opens_ts = dep_ts - rule.hours_before * 3600
    if now_ts < opens_ts or now_ts < _alert_backoff(state, now_ts):
        return False

    opens_at = datetime.fromtimestamp(opens_ts, timezone.utc).isoformat()
    rendered = alerts.render_checkin_reminder(flight, data, rule, opens_at)
    ident = alerts._ident(data, flight.get("ident"))
    dep_s, arr_s = alerts.route(data)
    route_txt = f" ({dep_s} → {arr_s})" if dep_s and arr_s else ""
    dep_local = alerts._fmt_time(dep_value, alerts._tz_of(data, "origin"))
    push = {
        "title": f"Check in now: {ident}",
        "body": (
            f"{rule.carrier_name} online check-in for {ident}{route_txt} should be open. "
            f"Departs {dep_local}."
        ),
        "kind": "checkin",
        "url": rule.url if str(rule.url or "").startswith("https://") else "",
    }
    result = _send_alert(flight, rendered, push)
    if result in ("sent", "skip"):
        state["checkin_reminder_for"] = reminder_for
        state["fail_count"] = 0
        state.pop("retry_at", None)
        return True
    if result == "retry":
        _record_failure(state, now_ts)
        return True
    return False


def _apply_reminder(flight, data, state, now_ts):
    if flight.get("final") or data.get("actual_out") or data.get("cancelled"):
        return False
    dep_value = data.get("estimated_out") or data.get("scheduled_out")
    dep_ts = _parse_ts(dep_value)
    if not dep_value or not dep_ts:
        return False
    if state.get("reminder_for") == dep_value:
        return False
    if now_ts < dep_ts - ALERT_LEAD_MINUTES * 60:
        return False
    if now_ts < _alert_backoff(state, now_ts):
        return False
    result = _send_alert(
        flight, alerts.render_reminder(flight, data, dep_value, now_ts)
    )
    if result == "sent":
        state["reminder_for"] = dep_value
        state["fail_count"] = 0
        state.pop("retry_at", None)
        return True
    if result == "skip":
        return False
    if result == "retry":
        _record_failure(state, now_ts)
        return True
    return False


# --------------------------------------------------------------------------- #
# Auth
# --------------------------------------------------------------------------- #
def load_users():
    """Parse .users — one account per line as username:password[:email]."""
    users = {}
    try:
        with open(USERS_FILE, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or ":" not in line:
                    continue
                username, password, email = (line.split(":", 2) + ["", ""])[:3]
                users[username.strip()] = {
                    "password": password.strip(),
                    "email": email.strip(),
                }
    except FileNotFoundError:
        log.warning("users file %s not found", USERS_FILE)
    return users


def _bearer_token():
    header = request.headers.get("Authorization", "")
    if header[:7].lower() == "bearer ":
        return header[7:].strip()
    return None


def current_user():
    user = session.get("user")
    if user:
        return user
    token = _bearer_token()
    if token:
        user = mobile.verify_token(token)
        # A token must stop working once its account is removed from .users.
        if user and user in load_users():
            return user
    return None


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user():
            if request.path.startswith("/api/"):
                return jsonify({"error": "authentication required"}), 401
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)

    return wrapped


@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        users = load_users()
        account = users.get(username)
        if account and secrets.compare_digest(account["password"], password):
            session["user"] = username
            return redirect(request.args.get("next") or url_for("index"))
        error = "Invalid username or password"
    return render_template("login.html", error=error)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# --------------------------------------------------------------------------- #
# Mobile API: bearer tokens and FCM device registration
# --------------------------------------------------------------------------- #
_LOGIN_WINDOW = 900
_LOGIN_MAX_FAILURES = 8
_login_failures = {}
_login_lock = threading.Lock()


def _client_ip():
    # Behind Cloudflare the real client is in CF-Connecting-IP.
    return (
        request.headers.get("CF-Connecting-IP")
        or (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        or request.remote_addr
        or "?"
    )


def _login_blocked(keys, now):
    with _login_lock:
        for key in keys:
            hits = [t for t in _login_failures.get(key, []) if now - t < _LOGIN_WINDOW]
            _login_failures[key] = hits
            if len(hits) >= _LOGIN_MAX_FAILURES:
                return True
    return False


def _login_failed(keys, now):
    with _login_lock:
        for key in keys:
            _login_failures.setdefault(key, []).append(now)
        if len(_login_failures) > 5000:  # keep memory bounded
            for key in [k for k, v in _login_failures.items() if not v or now - v[-1] > _LOGIN_WINDOW]:
                _login_failures.pop(key, None)


@app.route("/api/token", methods=["POST"])
def api_token_issue():
    body = request.get_json(silent=True) or {}
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    device = str(body.get("device") or "")
    now = time.time()
    keys = (f"ip:{_client_ip()}", f"user:{username.lower()}")
    if _login_blocked(keys, now):
        return jsonify({"error": "too many attempts, try again later"}), 429
    account = load_users().get(username)
    if account and secrets.compare_digest(
        account["password"].encode("utf-8"), password.encode("utf-8")
    ):
        token = mobile.issue_token(username, device)
        return jsonify({"token": token, "user": username})
    _login_failed(keys, now)
    return jsonify({"error": "invalid username or password"}), 401


@app.route("/api/token", methods=["DELETE"])
@login_required
def api_token_revoke():
    token = _bearer_token()
    if token:
        mobile.revoke_token(token)
    return jsonify({"ok": True})


@app.route("/api/devices", methods=["POST"])
@login_required
def api_device_register():
    body = request.get_json(silent=True) or {}
    fcm_token = str(body.get("fcm_token") or "").strip()
    if not fcm_token or len(fcm_token) > 4096:
        return jsonify({"error": "fcm_token required"}), 400
    mobile.register_device(current_user(), fcm_token, str(body.get("name") or ""))
    return jsonify({"ok": True, "push_configured": mobile.configured()})


@app.route("/api/devices", methods=["DELETE"])
@login_required
def api_device_unregister():
    body = request.get_json(silent=True) or {}
    fcm_token = str(body.get("fcm_token") or "").strip()
    if fcm_token:
        mobile.unregister_device(current_user(), fcm_token)
    return jsonify({"ok": True})


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def normalize_ident(raw):
    return re.sub(r"\s+", "", (raw or "").upper())


def public_flight(flight):
    return {
        "id": flight["id"],
        "ident": flight["ident"],
        "date": flight["date"],
        "trip_id": flight.get("trip_id"),
        "added_at": flight.get("added_at"),
        "last_fetched": flight.get("last_fetched"),
        "error": flight.get("error"),
        "final": bool(flight.get("final")),
        "refresh_requested": bool(flight.get("refresh_requested")),
        "data": flight.get("data"),
        "cc": flight.get("cc"),
        "diverted": _is_diverted(flight),
        "expected_destination": flight.get("expected_destination"),
    }


# --------------------------------------------------------------------------- #
# Views
# --------------------------------------------------------------------------- #
@app.route("/")
@login_required
def index():
    return render_template(
        "index.html",
        user=current_user(),
        transitland_configured=bool(providers.transitland_key()),
        apish_configured=bool(providers.apish_key()),
    )


@app.route("/healthz")
def healthz():
    return jsonify({"status": "ok"})


@app.route("/favicon.ico")
def favicon():
    return send_from_directory(
        os.path.join(app.root_path, "static"),
        "favicon.svg",
        mimetype="image/svg+xml",
    )


@app.route("/api/flights")
@login_required
def api_flights():
    with STATE_LOCK:
        store = load_store()
        current = current_user()
        flights = [
            public_flight(f) for f in store["flights"] if f.get("owner") == current
        ]
        calls_today = _aero_calls_today(store)
    flights.sort(key=lambda f: (f["date"], (f.get("data") or {}).get("scheduled_out") or ""))
    return jsonify(
        {
            "flights": flights,
            "now": datetime.now(timezone.utc).isoformat(),
            "aero_configured": bool(providers.aero_key()),
            "airframes_configured": bool(providers.airframes_key()),
            "aero_calls_today": calls_today,
            "aero_max_daily": AERO_MAX_DAILY,
            "alerts_enabled": mailer.configured(),
            "alerts_to": (load_users().get(current_user()) or {}).get("email")
            or mailer.default_recipient(),
            "alerts_lead_minutes": ALERT_LEAD_MINUTES,
        }
    )


@app.route("/api/stations/search")
@login_required
def api_station_search():
    query = (request.args.get("q") or "").strip()
    if len(query) < 2 or len(query) > 100 or not providers.transitland_key():
        return jsonify({"stations": []})

    cache_key = query.casefold()
    now = time.time()
    with _station_search_lock:
        cached = _station_search_cache.get(cache_key)
        if cached and cached[0] > now:
            return jsonify({"stations": cached[1]})
        stale_stations = cached[1] if cached else None
        _station_search_requests[:] = [
            request_ts for request_ts in _station_search_requests
            if request_ts > now - 60
        ]
        if len(_station_search_requests) >= STATION_SEARCH_MAX_PER_MINUTE:
            return jsonify({"error": "Station search rate limit reached", "stations": []}), 429
        _station_search_requests.append(now)

    try:
        stations = providers.transitland_station_search(query, limit=8)
    except providers.ProviderError as exc:
        log.warning("Transitland station search failed: %s", exc)
        if stale_stations is not None:
            return jsonify({"stations": stale_stations, "stale": True})
        return jsonify({"error": str(exc), "stations": []}), 502

    with _station_search_lock:
        if len(_station_search_cache) >= STATION_SEARCH_CACHE_MAX:
            _station_search_cache.pop(next(iter(_station_search_cache)))
        _station_search_cache[cache_key] = (
            time.time() + STATION_SEARCH_CACHE_SECONDS,
            stations,
        )
    return jsonify({"stations": stations})


def _public_trip(trip):
    return {
        "id": trip["id"],
        "name": trip.get("name", ""),
        "destination": trip.get("destination", ""),
        "start_date": trip.get("start_date", ""),
        "end_date": trip.get("end_date", ""),
        "notes": trip.get("notes", ""),
        "items": trip.get("items", []),
        "created_at": trip.get("created_at"),
    }


def _trip_is_archived(trip, today):
    end_date = trip.get("end_date") or ""
    return bool(end_date and _valid_date(end_date) and end_date < today)


@app.route("/api/trips")
@login_required
def api_trips():
    today = _today()
    with STATE_LOCK:
        store = load_store()
        owned = [
            trip for trip in store.get("trips", [])
            if trip.get("owner") == current_user()
        ]
        trips = [_public_trip(trip) for trip in owned if not _trip_is_archived(trip, today)]
        archived = [_public_trip(trip) for trip in owned if _trip_is_archived(trip, today)]
    trips.sort(key=lambda trip: (trip.get("start_date") or "9999", trip["name"].lower()))
    archived.sort(
        key=lambda trip: (trip.get("end_date") or "", trip["name"].lower()),
        reverse=True,
    )
    return jsonify({"trips": trips, "archived_trips": archived})


@app.route("/api/trips", methods=["POST"])
@login_required
def api_add_trip():
    payload = request.get_json(silent=True) or {}
    name = str(payload.get("name") or "").strip()
    destination = str(payload.get("destination") or "").strip()
    start_date = str(payload.get("start_date") or "").strip()
    end_date = str(payload.get("end_date") or "").strip()
    if not name:
        return jsonify({"error": "Enter a trip name"}), 400
    if not _valid_date(start_date) or not _valid_date(end_date):
        return jsonify({"error": "Enter trip dates in YYYY-MM-DD format"}), 400
    if start_date and end_date and end_date < start_date:
        return jsonify({"error": "Trip end date cannot be before its start date"}), 400

    with STATE_LOCK:
        store = load_store()
        trip = {
            "id": uuid.uuid4().hex,
            "owner": current_user(),
            "name": name[:120],
            "destination": destination[:200],
            "start_date": start_date,
            "end_date": end_date,
            "notes": str(payload.get("notes") or "")[:5000],
            "items": [],
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        store.setdefault("trips", []).append(trip)
        save_store(store)
    return jsonify({"trip": {k: v for k, v in trip.items() if k != "owner"}}), 201


@app.route("/api/trips/<trip_id>", methods=["PATCH"])
@login_required
def api_update_trip(trip_id):
    payload = request.get_json(silent=True) or {}
    with STATE_LOCK:
        store = load_store()
        trip = _trip_owned(store, trip_id, current_user())
        if not trip:
            return jsonify({"error": "Trip not found"}), 404
        updated = {
            "name": str(payload.get("name", trip.get("name", "")) or "").strip(),
            "destination": str(
                payload.get("destination", trip.get("destination", "")) or ""
            ).strip(),
            "start_date": str(payload.get("start_date", trip.get("start_date", "")) or "").strip(),
            "end_date": str(payload.get("end_date", trip.get("end_date", "")) or "").strip(),
            "notes": str(payload.get("notes", trip.get("notes", "")) or ""),
        }
        if not updated["name"]:
            return jsonify({"error": "Enter a trip name"}), 400
        if not _valid_date(updated["start_date"]) or not _valid_date(updated["end_date"]):
            return jsonify({"error": "Enter trip dates in YYYY-MM-DD format"}), 400
        if (
            updated["start_date"]
            and updated["end_date"]
            and updated["end_date"] < updated["start_date"]
        ):
            return jsonify({"error": "Trip end date cannot be before its start date"}), 400
        trip.update({key: value[:5000] for key, value in updated.items()})
        trip["name"] = trip["name"][:120]
        trip["destination"] = trip["destination"][:200]
        save_store(store)
        result = {k: v for k, v in trip.items() if k != "owner"}
    return jsonify({"trip": result})


@app.route("/api/trips/<trip_id>", methods=["DELETE"])
@login_required
def api_delete_trip(trip_id):
    with STATE_LOCK:
        store = load_store()
        trip = _trip_owned(store, trip_id, current_user())
        if not trip:
            return jsonify({"error": "Trip not found"}), 404
        store["trips"] = [entry for entry in store.get("trips", []) if entry is not trip]
        # A trip is only a grouping: removing it must not stop a live flight.
        for flight in store.get("flights", []):
            if flight.get("trip_id") == trip_id and flight.get("owner") == current_user():
                flight.pop("trip_id", None)
        save_store(store)
    return jsonify({"ok": True})


@app.route("/api/trips/<trip_id>/items", methods=["POST"])
@login_required
def api_add_trip_item(trip_id):
    payload = request.get_json(silent=True) or {}
    item, error = _trip_item_payload(payload)
    if error:
        return jsonify({"error": error}), 400
    with STATE_LOCK:
        store = load_store()
        trip = _trip_owned(store, trip_id, current_user())
        if not trip:
            return jsonify({"error": "Trip not found"}), 404
        if item["type"] == "flight":
            owner = current_user()
            flight = next(
                (
                    entry for entry in store.get("flights", [])
                    if entry.get("owner") == owner
                    and entry.get("ident") == item["flight_number"]
                    and entry.get("date") == item["flight_date"]
                ),
                None,
            )
            if flight:
                if flight.get("trip_id") not in (None, "", trip_id):
                    return jsonify(
                        {
                            "error": (
                                "This flight is already assigned to another trip. "
                                "Move it from its current trip before adding it here."
                            )
                        }
                    ), 409
                linked_elsewhere = any(
                    other_trip.get("id") != trip_id
                    and any(
                        existing_item.get("linked_flight_id") == flight.get("id")
                        for existing_item in other_trip.get("items", [])
                    )
                    for other_trip in store.get("trips", [])
                )
                if linked_elsewhere:
                    return jsonify(
                        {"error": "This flight is already listed in another trip's itinerary."}
                    ), 409
                if any(
                    existing_item.get("linked_flight_id") == flight.get("id")
                    for existing_item in trip.get("items", [])
                ):
                    return jsonify(
                        {"error": "This flight is already listed in this itinerary."}
                    ), 409
                flight["trip_id"] = trip_id
                if item.get("cc"):
                    flight["cc"] = item["cc"]
            else:
                flight, error, status = _create_tracked_flight(
                    store,
                    owner,
                    item["flight_number"],
                    item["flight_date"],
                    item.get("cc"),
                    trip_id,
                )
                if error:
                    return jsonify({"error": error}), status
            item["linked_flight_id"] = flight["id"]
        item["id"] = uuid.uuid4().hex
        trip.setdefault("items", []).append(item)
        save_store(store)
    return jsonify({"item": item}), 201


@app.route("/api/trips/<trip_id>/items/<item_id>", methods=["PUT", "DELETE"])
@login_required
def api_trip_item(trip_id, item_id):
    with STATE_LOCK:
        store = load_store()
        trip = _trip_owned(store, trip_id, current_user())
        if not trip:
            return jsonify({"error": "Trip not found"}), 404
        items = trip.setdefault("items", [])
        index = next((i for i, item in enumerate(items) if item.get("id") == item_id), None)
        if index is None:
            return jsonify({"error": "Itinerary item not found"}), 404
        if request.method == "DELETE":
            item = items.pop(index)
            linked_id = item.get("linked_flight_id")
            if linked_id:
                store["flights"] = [
                    flight for flight in store.get("flights", [])
                    if not (
                        flight.get("id") == linked_id
                        and flight.get("owner") == current_user()
                        and flight.get("trip_id") == trip_id
                    )
                ]
            save_store(store)
            return jsonify({"ok": True})

        payload = request.get_json(silent=True) or {}
        item, error = _trip_item_payload(payload, current=items[index])
        if error:
            return jsonify({"error": error}), 400
        previous = items[index]
        if item["type"] == "amtrak" and previous.get("type") in ("amtrak", "train"):
            same_run = all(
                item.get(field) == previous.get(field)
                for field in (
                    "train_number",
                    "service_date",
                    "depart_from",
                    "depart_from_id",
                    "arrive_at",
                    "arrive_at_id",
                )
            )
            if same_run:
                for field in (
                    "amtrak_status",
                    "amtrak_status_error",
                    "amtrak_status_checked_at",
                    "amtrak_status_checked_ts",
                    "amtrak_status_next_fetch_ts",
                    "amtrak_alert_state",
                ):
                    if field in previous:
                        item[field] = previous[field]
        if item["type"] == "flight":
            linked_id = previous.get("linked_flight_id")
            if linked_id:
                linked = next(
                    (
                        flight for flight in store.get("flights", [])
                        if flight.get("id") == linked_id
                        and flight.get("owner") == current_user()
                        and flight.get("trip_id") == trip_id
                    ),
                    None,
                )
                if not linked:
                    return jsonify({"error": "Linked flight not found"}), 404
                error, status = _update_tracked_flight(
                    store,
                    linked,
                    item["flight_number"],
                    item["flight_date"],
                    item.get("cc"),
                )
                if error:
                    return jsonify({"error": error}), status
                item["linked_flight_id"] = linked_id
            else:
                linked, error, status = _create_tracked_flight(
                    store,
                    current_user(),
                    item["flight_number"],
                    item["flight_date"],
                    item.get("cc"),
                    trip_id,
                )
                if error:
                    return jsonify({"error": error}), status
                item["linked_flight_id"] = linked["id"]
        elif previous.get("type") == "flight" and previous.get("linked_flight_id"):
            return jsonify(
                {"error": "Remove a tracked flight from the itinerary instead of changing its item type"}
            ), 400
        else:
            item.pop("linked_flight_id", None)
        item["id"] = item_id
        items[index] = item
        save_store(store)
    return jsonify({"item": item})


@app.route("/api/flights/<flight_id>/trip", methods=["POST"])
@login_required
def api_assign_flight_trip(flight_id):
    payload = request.get_json(silent=True) or {}
    trip_id = str(payload.get("trip_id") or "").strip()
    with STATE_LOCK:
        store = load_store()
        flight = next(
            (
                entry for entry in store.get("flights", [])
                if entry.get("id") == flight_id and entry.get("owner") == current_user()
            ),
            None,
        )
        if not flight:
            return jsonify({"error": "Flight not found"}), 404
        if trip_id and not _trip_owned(store, trip_id, current_user()):
            return jsonify({"error": "Trip not found"}), 404
        if trip_id:
            flight["trip_id"] = trip_id
        else:
            flight.pop("trip_id", None)
        save_store(store)
    return jsonify({"ok": True, "trip_id": trip_id or None})


@app.route("/api/test-email", methods=["POST"])
@login_required
def api_test_email():
    if not mailer.configured():
        return (
            jsonify(
                {
                    "error": "SMTP is not configured — set MAIL_HOST, "
                    "MAIL_USERNAME and MAIL_PASSWORD in .env"
                }
            ),
            400,
        )
    recipient = (load_users().get(current_user()) or {}).get("email") or mailer.default_recipient()
    if not recipient:
        return jsonify({"error": "No recipient address configured"}), 400
    try:
        mailer.send(
            recipient,
            "[Travel Planner] test email",
            "This is a test alert from your Travel Planner.\n"
            "If you can read this, email alerts are working.",
            "<p>This is a test alert from your Travel Planner.<br>"
            "If you can read this, email alerts are working.</p>",
        )
    except mailer.MailError as exc:
        return jsonify({"error": str(exc)}), 502
    return jsonify({"ok": True, "to": recipient})


def _validated_flight_fields(payload):
    ident = normalize_ident(payload.get("ident"))
    date_str = str(payload.get("date") or "").strip()
    if not IDENT_RE.match(ident) or not any(c.isdigit() for c in ident):
        return None, None, None, "Enter a flight number such as UA123 or UAL123"
    if not DATE_RE.match(date_str):
        return None, None, None, "Enter a valid date (YYYY-MM-DD)"
    try:
        datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        return None, None, None, "Enter a valid date (YYYY-MM-DD)"
    cc = str(payload.get("cc") or "").strip()[:1000] or None
    if cc:
        recipients = [address.strip() for address in cc.split(",")]
        if len(recipients) > 20 or any(
            not re.fullmatch(r"[^\s@,]+@[^\s@,]+\.[^\s@,]+", address)
            for address in recipients
        ):
            return None, None, None, "Enter valid CC email addresses separated by commas"
    return ident, date_str, cc, None


def _create_tracked_flight(store, owner, ident, date_str, cc, trip_id=None):
    if any(
        flight["ident"] == ident
        and flight["date"] == date_str
        and flight.get("owner") == owner
        for flight in store["flights"]
    ):
        return None, DUPLICATE_FLIGHT_MESSAGE, 409
    if trip_id and not _trip_owned(store, trip_id, owner):
        return None, "Trip not found", 404

    flight = {
        "id": uuid.uuid4().hex,
        "ident": ident,
        "date": date_str,
        "owner": owner,
        "trip_id": trip_id or None,
        "added_at": datetime.now(timezone.utc).isoformat(),
        "last_fetched": None,
        "last_fetched_ts": None,
        "last_attempt_ts": 0,
        "final": False,
        "refresh_requested": True,
        "data": None,
        "error": None,
        "cc": cc,
    }
    if providers.aero_key() and _aero_calls_today(store) < AERO_MAX_DAILY:
        _respect_rate_limit()
        calls = store.setdefault("aero_calls", {})
        calls[_today()] = calls.get(_today(), 0) + 1
        try:
            data = providers.lookup(ident, date_str)
        except providers.ProviderError as exc:
            return None, str(exc), 502
        if not data:
            return None, _not_found_message(ident, date_str), 404
        now_ts = time.time()
        flight["data"] = data
        _remember_expected_destination(flight, data)
        flight["final"] = compute_final(data, now_ts)
        flight["last_fetched"] = datetime.now(timezone.utc).isoformat()
        flight["last_fetched_ts"] = now_ts
        flight["last_attempt_ts"] = now_ts
        flight["refresh_requested"] = False
    store["flights"].append(flight)
    return flight, None, None


@app.route("/api/flights", methods=["POST"])
@login_required
def api_add_flight():
    payload = request.get_json(silent=True) or {}
    ident, date_str, cc, error = _validated_flight_fields(payload)
    if error:
        return jsonify({"error": error}), 400

    trip_id = str(payload.get("trip_id") or "").strip()
    with STATE_LOCK:
        store = load_store()
        flight, error, status = _create_tracked_flight(
            store, current_user(), ident, date_str, cc, trip_id
        )
        if error:
            return jsonify({"error": error}), status
        save_store(store)
        result = public_flight(flight)
    return jsonify({"flight": result}), 201


def _update_tracked_flight(store, flight, ident, date_str, cc):
    owner = flight.get("owner")
    if any(
        entry["id"] != flight["id"]
        and entry["ident"] == ident
        and entry["date"] == date_str
        and entry.get("owner") == owner
        for entry in store["flights"]
    ):
        return DUPLICATE_FLIGHT_MESSAGE, 409

    changed = (flight["ident"], flight["date"]) != (ident, date_str)
    flight["ident"] = ident
    flight["date"] = date_str
    flight["cc"] = cc
    if changed:
        flight.update(
            {
                "data": None,
                "error": None,
                "final": False,
                "refresh_requested": True,
                "last_fetched": None,
                "last_fetched_ts": None,
                "last_attempt_ts": 0,
                "fetch_fail_count": 0,
                "next_fetch_ts": 0,
                "expected_destination": None,
                "alerts": {},
            }
        )
    return None, None


@app.route("/api/flights/<flight_id>", methods=["PATCH"])
@login_required
def api_update_flight(flight_id):
    payload = request.get_json(silent=True) or {}
    ident, date_str, cc, error = _validated_flight_fields(payload)
    if error:
        return jsonify({"error": error}), 400

    with STATE_LOCK:
        store = load_store()
        current = current_user()
        flight = next(
            (
                entry for entry in store["flights"]
                if entry["id"] == flight_id and entry.get("owner") == current
            ),
            None,
        )
        if not flight:
            return jsonify({"error": "Flight not found"}), 404
        error, status = _update_tracked_flight(store, flight, ident, date_str, cc)
        if error:
            return jsonify({"error": error}), status
        save_store(store)
        result = public_flight(flight)
    return jsonify({"flight": result})


@app.route("/api/flights/<flight_id>", methods=["DELETE"])
@login_required
def api_delete_flight(flight_id):
    with STATE_LOCK:
        store = load_store()
        before = len(store["flights"])
        current = current_user()
        store["flights"] = [
            f for f in store["flights"] if not (f["id"] == flight_id and f.get("owner") == current)
        ]
        if len(store["flights"]) == before:
            return jsonify({"error": "Flight not found"}), 404
        save_store(store)
    return jsonify({"ok": True})


@app.route("/api/flights/<flight_id>/refresh", methods=["POST"])
@login_required
def api_refresh_flight(flight_id):
    with STATE_LOCK:
        store = load_store()
        for f in store["flights"]:
            if f["id"] == flight_id:
                if f.get("owner") and f.get("owner") != current_user():
                    return jsonify({"error": "Not authorized"}), 403
                f["refresh_requested"] = True
                f["final"] = False
                save_store(store)
                return jsonify({"ok": True})
    return jsonify({"error": "Flight not found"}), 404


def _start_worker():
    thread = threading.Thread(target=_worker, name="refresh-worker", daemon=True)
    thread.start()
    log.info("refresh worker started (interval %ss)", WORKER_INTERVAL)


_start_worker()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT, debug=False, threaded=True)
