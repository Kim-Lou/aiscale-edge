"""Exchange and activate a device credential using the installed Edge configuration."""
import argparse
from datetime import datetime
import fcntl
import getpass
import json
import os
from pathlib import Path
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def post(origin, endpoint, payload, token=None, *, limit=4096):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(origin + endpoint, json.dumps(payload).encode(), headers)
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=10) as response:
        payload = response.read(limit + 1)
        if len(payload) > limit:
            raise ValueError("Cloud response exceeds size limit")
        return json.loads(payload)


def save_pending(path, token):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(token + "\n")
            output.flush()
            os.fsync(output.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    sync_directory(path.parent)


def sync_directory(directory):
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def pair(config, code, allow_loopback_http=False):
    fd = os.open(config / ".pairing.lock", os.O_CREAT | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        exchange_and_activate(config, code, allow_loopback_http)


def cloud_origin(config, allow_loopback_http=False):
    origin = (config / "cloud-url").read_text().strip().rstrip("/")
    url = urllib.parse.urlsplit(origin)
    loopback = allow_loopback_http and url.scheme == "http" and url.hostname in ("127.0.0.1", "::1")
    if (url.scheme != "https" and not loopback) or not url.hostname or url.username or url.password or any(
        (url.path, url.query, url.fragment)
    ):
        raise ValueError("Configure a valid HTTPS Cloud origin")
    return origin


def parse_cloud_time(value):
    """Accept UTC Z receipts on the board's Python 3.8 as well as numeric offsets."""
    parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    if parsed.tzinfo is None:
        raise ValueError("Heartbeat response must include a timezone")
    return parsed


def heartbeat(config, allow_loopback_http=False, *, edge_version=None):
    origin = cloud_origin(config, allow_loopback_http)
    device = (config / "device-id").read_text().strip()
    token = (config / "device-token").read_text().strip()
    if not re.fullmatch(r"[a-f0-9]{64}", token):
        raise ValueError("Invalid device key")
    # The field screen supplies its running version. A preview has no installed version.
    payload = {"edge_version": edge_version} if edge_version else {}
    receipt = post(origin, "/api/v2/device/heartbeat", payload, token)
    if receipt["device_id"] != device or not isinstance(receipt["last_seen_at"], str):
        raise ValueError("Invalid heartbeat response")
    parse_cloud_time(receipt["last_seen_at"])
    return receipt


def exchange_and_activate(config, code, allow_loopback_http):
    origin = cloud_origin(config, allow_loopback_http)
    device = (config / "device-id").read_text().strip()
    pending = config / "device-token.pending"
    if code:
        if not re.fullmatch(r"[a-f0-9]{32}", code):
            raise ValueError("Invalid pairing code format")
        result = post(origin, "/api/v2/device/pair", {"device_id": device, "pairing_code": code})
        token = result["device_token"]
        if result["device_id"] != device or not re.fullmatch(r"[a-f0-9]{64}", token):
            raise ValueError("Invalid pairing response")
        save_pending(pending, token)
    else:
        token = pending.read_text().strip()
    result = post(origin, "/api/v2/device/pair/activate", {"device_id": device}, token)
    if result["device_id"] != device or not result["activated_at"]:
        raise ValueError("Invalid activation response")
    os.replace(pending, config / "device-token")
    sync_directory(config)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--allow-loopback-http", action="store_true")
    args = parser.parse_args()
    try:
        code = "" if args.resume else getpass.getpass("One-time pairing code: ").strip()
        pair(args.config, code, args.allow_loopback_http)
    except urllib.error.HTTPError as error:
        parser.exit(1, f"Cloud rejected pairing (HTTP {error.code}). Check the code or request a new one.\n")
    except (OSError, ValueError, KeyError):
        parser.exit(1, "Pairing incomplete. Retry activation if a pending key was saved.\n")
    print("Device key activated.")


if __name__ == "__main__":
    main()
