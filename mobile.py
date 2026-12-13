"""Mobile-client support: bearer API tokens, FCM device registry, push sending.

State lives in its own file (DATA_DIR/mobile.json), guarded by an fcntl lock, so
it never races with the main flights.json store or the refresh worker.
"""

import fcntl
import hashlib
import json
import logging
import os
import secrets
import threading
import time

import requests

log = logging.getLogger("flightstatus.mobile")

DATA_DIR = os.environ.get("DATA_DIR", "/data")
STATE_PATH = os.path.join(DATA_DIR, "mobile.json")
LOCK_PATH = os.path.join(DATA_DIR, ".mobile.lock")
FCM_KEY_FILE = os.environ.get("FCM_SERVICE_ACCOUNT", "/app/.fcm-service-account.json")
FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
MAX_TOKENS_PER_USER = 10
MAX_DEVICES_PER_USER = 10
LAST_USED_WRITE_INTERVAL = 3600

# --------------------------------------------------------------------------- #
# State file (separate from flights.json)
# --------------------------------------------------------------------------- #
_proc_lock = threading.Lock()


class _Locked:
    """Process- and thread-safe read-modify-write of mobile.json."""

    def __enter__(self):
        os.makedirs(DATA_DIR, exist_ok=True)
        _proc_lock.acquire()
        self._fh = open(LOCK_PATH, "a+")
        fcntl.flock(self._fh, fcntl.LOCK_EX)
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as fh:
                self.state = json.load(fh)
        except (FileNotFoundError, json.JSONDecodeError):
            self.state = {}
        self.state.setdefault("tokens", [])
        self.state.setdefault("devices", [])
        self.dirty = False
        return self

    def save(self):
        self.dirty = True

    def __exit__(self, *exc):
        try:
            if self.dirty and exc[0] is None:
                tmp = STATE_PATH + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(self.state, fh, indent=2, sort_keys=True)
                os.chmod(tmp, 0o600)
                os.replace(tmp, STATE_PATH)
        finally:
            fcntl.flock(self._fh, fcntl.LOCK_UN)
            self._fh.close()
            _proc_lock.release()
        return False


def _hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
# Bearer tokens
# --------------------------------------------------------------------------- #
def issue_token(username, device_name=""):
    """Create a token for `username`. The plaintext is returned once, never stored."""
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with _Locked() as s:
        mine = [t for t in s.state["tokens"] if t["user"] == username]
        if len(mine) >= MAX_TOKENS_PER_USER:
            oldest = min(mine, key=lambda t: t.get("last_used", t["created"]))
            s.state["tokens"].remove(oldest)
        s.state["tokens"].append(
            {
                "hash": _hash(token),
                "user": username,
                "device": (device_name or "")[:80],
                "created": now,
                "last_used": now,
            }
        )
        s.save()
    return token


def verify_token(token):
    """Return the username for a valid token, else None."""
    if not token:
        return None
    digest = _hash(token)
    now = int(time.time())
    # Read without the write path first; only take a write when last_used is stale.
    with _Locked() as s:
        for rec in s.state["tokens"]:
            if secrets.compare_digest(rec["hash"], digest):
                if now - rec.get("last_used", 0) > LAST_USED_WRITE_INTERVAL:
                    rec["last_used"] = now
                    s.save()
                return rec["user"]
    return None


def revoke_token(token):
    digest = _hash(token)
    with _Locked() as s:
        before = len(s.state["tokens"])
        s.state["tokens"] = [
            t for t in s.state["tokens"] if not secrets.compare_digest(t["hash"], digest)
        ]
        if len(s.state["tokens"]) != before:
            s.save()
            return True
    return False


# --------------------------------------------------------------------------- #
# FCM device registry
# --------------------------------------------------------------------------- #
def register_device(username, fcm_token, name=""):
    now = int(time.time())
    with _Locked() as s:
        # A token belongs to one user at a time (phone handed over / re-login).
        s.state["devices"] = [d for d in s.state["devices"] if d["token"] != fcm_token]
        mine = [d for d in s.state["devices"] if d["user"] == username]
        if len(mine) >= MAX_DEVICES_PER_USER:
            s.state["devices"].remove(min(mine, key=lambda d: d["added"]))
        s.state["devices"].append(
            {"token": fcm_token, "user": username, "name": (name or "")[:80], "added": now}
        )
        s.save()


def unregister_device(username, fcm_token):
    with _Locked() as s:
        before = len(s.state["devices"])
        s.state["devices"] = [
            d
            for d in s.state["devices"]
            if not (d["token"] == fcm_token and d["user"] == username)
        ]
        if len(s.state["devices"]) != before:
            s.save()


def _devices_for(username):
    with _Locked() as s:
        return [d["token"] for d in s.state["devices"] if d["user"] == username]


def _drop_devices(tokens):
    if not tokens:
        return
    dead = set(tokens)
    with _Locked() as s:
        s.state["devices"] = [d for d in s.state["devices"] if d["token"] not in dead]
        s.save()


# --------------------------------------------------------------------------- #
# FCM HTTP v1
# --------------------------------------------------------------------------- #
_creds_lock = threading.Lock()
_creds = None
_project_id = None


def configured():
    return os.path.isfile(FCM_KEY_FILE)


def _access_token():
    global _creds, _project_id
    from google.auth.transport.requests import Request
    from google.oauth2 import service_account

    with _creds_lock:
        if _creds is None:
            _creds = service_account.Credentials.from_service_account_file(
                FCM_KEY_FILE, scopes=[FCM_SCOPE]
            )
            _project_id = _creds.project_id
        if not _creds.valid:
            _creds.refresh(Request())
        return _creds.token, _project_id


def send_push(username, title, body, data=None):
    """Best-effort push to every device of `username`. Never raises.

    Returns the number of devices the message was accepted for.
    """
    if not configured():
        return 0
    tokens = _devices_for(username)
    if not tokens:
        return 0
    try:
        access, project = _access_token()
    except Exception as exc:  # noqa: BLE001 - never let push break alerting
        log.warning("FCM auth failed: %s", exc)
        return 0

    url = f"https://fcm.googleapis.com/v1/projects/{project}/messages:send"
    headers = {"Authorization": f"Bearer {access}"}
    payload_data = {k: str(v) for k, v in (data or {}).items() if v is not None}
    # Data-only: the app builds the notification itself (icon, tap-to-open-trip).
    payload_data["title"] = title[:200]
    payload_data["body"] = body[:1000]
    sent, dead = 0, []
    for token in tokens:
        message = {
            "message": {
                "token": token,
                "data": payload_data,
                "android": {"priority": "HIGH"},
            }
        }
        try:
            resp = requests.post(url, headers=headers, json=message, timeout=10)
        except requests.RequestException as exc:
            log.warning("FCM request failed: %s", exc)
            continue
        if resp.status_code == 200:
            sent += 1
        elif resp.status_code == 404 and "UNREGISTERED" in resp.text:
            dead.append(token)
        else:
            log.warning("FCM send failed (%s): %s", resp.status_code, resp.text[:200])
    _drop_devices(dead)
    return sent
