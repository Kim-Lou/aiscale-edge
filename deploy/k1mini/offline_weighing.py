"""Offline QR authorization and durable weighing for the field screen."""
from datetime import datetime, timezone
from contextlib import closing
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shlex
import socket
import sqlite3
import struct
import subprocess
import tempfile
import threading
import time
from urllib.error import HTTPError, URLError
import uuid

from device_pairing import cloud_origin, post, save_pending
from cycle_journal import CycleJournal, CycleNeedsRecovery


class Weighing:
    def __init__(self, config, data, release):
        self.last_event_id = None
        self.config = config
        self.data = data
        self.release = release
        self.data.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.cache = data / "qr-snapshot.json"
        self.database = data / "weighing.db"
        self.cycle = CycleJournal(data)
        self._cloud_lock = threading.Lock()
        self._serial_lock = threading.Lock()

    def _credentials(self):
        origin = cloud_origin(self.config)
        device = (self.config / "device-id").read_text().strip()
        token = (self.config / "device-token").read_text().strip()
        if not re.fullmatch(r"[a-f0-9]{64}", token):
            raise ValueError("invalid device key")
        scope = [origin, device, hashlib.sha256(token.encode()).hexdigest()]
        return origin, token, scope

    def _read_cache(self, scope):
        try:
            saved = json.loads(self.cache.read_text())
        except (FileNotFoundError, ValueError):
            return None
        return saved["snapshot"] if saved.get("scope") == scope else None

    def _save_cache(self, scope, snapshot):
        save_pending(self.cache, json.dumps({"scope": scope, "snapshot": snapshot}))

    @staticmethod
    def _validate_identity(identity):
        return (isinstance(identity["person"], str) and bool(identity["person"].strip())
                and bool(re.fullmatch(r"[0-9a-f-]{36}", identity["user_id"])))

    def refresh(self):
        with self._cloud_lock:
            origin, token, scope = self._credentials()
            try:
                snapshot = post(origin, "/api/v2/device/qr-snapshot", {}, token, limit=8 * 1024 * 1024)
            except HTTPError as error:
                if error.code in (401, 403):
                    self.cache.unlink(missing_ok=True)
                raise
            if snapshot["device_id"] != scope[1] or not all(
                self._validate_identity(badge) and re.fullmatch(r"[0-9a-f]{64}", badge["digest"])
                for badge in snapshot["badges"]
            ):
                raise ValueError("invalid QR snapshot")
            self._save_cache(scope, snapshot)

    def verify(self, code):
        digest = hashlib.sha256(code.encode()).hexdigest()
        with self._cloud_lock:
            origin, token, scope = self._credentials()
            try:
                identity = post(origin, "/api/v2/device/verify-qr-session", {"code": code}, token)
            except HTTPError as error:
                if error.code == 401:
                    self.cache.unlink(missing_ok=True)
                if error.code == 403:
                    snapshot = self._read_cache(scope)
                    if snapshot:
                        snapshot["badges"] = [b for b in snapshot["badges"] if b["digest"] != digest]
                        self._save_cache(scope, snapshot)
                raise
            except (URLError, TimeoutError) as error:
                reason = error.reason if isinstance(error, URLError) else error
                disconnected = isinstance(reason, (TimeoutError, socket.gaierror)) or (
                    isinstance(reason, OSError) and reason.errno in {
                        errno.ENETDOWN, errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ECONNREFUSED,
                        errno.ECONNRESET, errno.ETIMEDOUT,
                    })
                if not disconnected:
                    raise
                snapshot = self._read_cache(scope)
                if snapshot:
                    for badge in snapshot["badges"]:
                        if badge["digest"] == digest:
                            context = {k: snapshot[k] for k in ("device_id", "station_id", "max_weight_g")}
                            return {**badge, **context}, "offline"
                raise
            if identity.get("device_id") != scope[1] or not self._validate_identity(identity):
                raise ValueError("invalid cloud identity response")
            return identity, "online"

    def sync(self):
        origin, _, _ = self._credentials()
        binary = self.release / "build/aiscale-edge"
        env = dict(os.environ, AISCALE_DEVICE_TOKEN_FILE=str(self.config / "device-token"))
        # Keep a bounded background pass. The SQLite outbox retries the identical event.
        for _ in range(8):
            result = subprocess.run([binary, "sync-once", self.database, origin],
                                    capture_output=True, text=True, timeout=45, env=env)
            if result.returncode:
                raise RuntimeError(result.stderr.strip() or "outbox sync failed")
            if "no pending events" in result.stdout:
                return

    def event_state(self, event_id):
        try:
            with closing(sqlite3.connect(f"file:{self.database}?mode=ro", uri=True)) as connection:
                row = connection.execute("SELECT state FROM outbox WHERE event_id=?", (event_id,)).fetchone()
            return row[0] if row else None
        except sqlite3.Error as error:
            raise RuntimeError("Cannot read event upload state") from error

    def _hardware_config(self):
        config = {}
        for line in (self.config / "k1mini.conf").read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip():
                words = shlex.split(value, comments=True)
                config[key.strip()] = words[0] if words else ""
        return config

    def presence_grams(self):
        settings = self._hardware_config()
        command = [self.release / "build/serial-probe", "weight"] + [
            settings[key] for key in ("SCALE_PORT", "SCALE_BAUD", "SCALE_FORMAT",
                                      "SCALE_UNIT", "SCALE_FUNCTION", "SCALE_START", "SCALE_COUNT")]
        if not all(command):
            raise ValueError("scale is unconfigured")
        with self._serial_lock:
            reading = subprocess.run(command, capture_output=True, text=True, check=True, timeout=4)
        raw = re.fullmatch(r"register_data_hex=([0-9a-fA-F]{8})\s*", reading.stdout)
        if not raw:
            raise ValueError("invalid weight response")
        kg = struct.unpack(">f", bytes.fromhex(raw[1]))[0]
        if not math.isfinite(kg):
            raise ValueError("invalid weight")
        return round(kg * 1000)

    def capture_photo(self, settings, photo):
        helper = settings.get("CAMERA_CAPTURE_HELPER")
        if helper:
            command = Path(helper)
            if not command.is_absolute() or not os.access(command, os.X_OK):
                raise ValueError("Invalid camera capture helper")
            binding = json.loads((self.config / "camera-binding.json").read_text())
            if (settings.get("CAMERA_HOST"), str(settings.get("CAMERA_PORT")),
                    str(settings.get("CAMERA_CHANNEL") or "1"), settings.get("CAMERA_USER") or "admin") != (
                    binding["camera_ip"], str(binding["sdk_port"]), str(binding["channel"]), binding["user"]):
                raise ValueError("Camera configuration does not match binding")
            started = time.time()
            result = subprocess.run([command], capture_output=True, text=True, check=True, timeout=65)
            receipt = re.search(r"^result=ok exit=0 directory=(.+)$", result.stdout, re.M)
            if not receipt:
                raise ValueError("Camera helper returned no successful receipt")
            source = Path(receipt[1]) / "capture.jpg"
            if not source.is_absolute() or source.stat().st_mtime < started - 1:
                raise ValueError("Camera helper returned stale image")
            image = source.read_bytes()
            if not (image.startswith(b"\xff\xd8") and image.endswith(b"\xff\xd9")):
                raise ValueError("Camera helper returned invalid JPEG")
            photo.write_bytes(image)
            return
        sdk = Path(settings.get("HCNET_SDK") or self.release.parent.parent / "sdk") / "MakeAll"
        password_path = self.config / "camera-password"
        with password_path.open() as password:
            if os.fstat(password.fileno()).st_mode & 0o077:
                raise PermissionError("camera password permissions")
            credentials = dict(os.environ, HCNET_LIB_DIR=str(sdk),
                               LD_LIBRARY_PATH=f"{sdk}:{sdk / 'HCNetSDKCom'}",
                               AISCALE_CAMERA_USER=settings.get("CAMERA_USER") or "admin",
                               AISCALE_CAMERA_PASSWORD=password.read().removesuffix("\n"))
        subprocess.run([self.release / "build/hcnet-probe", settings["CAMERA_HOST"], settings["CAMERA_PORT"],
                        settings.get("CAMERA_CHANNEL") or "1", photo],
                       env=credentials, capture_output=True, check=True, timeout=30)

    def _saved_cycle(self, event):
        if not self.database.exists():
            return False
        try:
            with closing(sqlite3.connect(f"file:{self.database}?mode=ro", uri=True, timeout=5)) as db:
                if not db.execute("SELECT 1 FROM sqlite_master WHERE name='outbox'").fetchone():
                    return False
                row = db.execute("SELECT metadata,jpeg FROM outbox WHERE event_id=?", (event['event_id'],)).fetchone()
            if row is None:
                return False
            if json.loads(row[0]) != event or hashlib.sha256(row[1]).hexdigest() != event['photo_sha256']:
                raise CycleNeedsRecovery("Saved event differs from prepared cycle")
            return True
        except sqlite3.Error as error:
            raise CycleNeedsRecovery("Cannot determine local commit status") from error

    def _commit_cycle(self):
        state = self.cycle.read()
        event = json.loads(self.cycle.metadata.read_text())
        photo = self.cycle.photo.read_bytes()
        if (event['event_id'] != state['event_id'] or
                hashlib.sha256(photo).hexdigest() != event['photo_sha256'] or
                len(photo) != event['photo_size_bytes']):
            raise CycleNeedsRecovery("Prepared cycle integrity failure")
        if not self._saved_cycle(event):
            try:
                subprocess.run([self.release / 'build/aiscale-edge', 'enqueue', self.database,
                                self.cycle.metadata, self.cycle.photo],
                               capture_output=True, check=True, timeout=10)
            except (OSError, subprocess.SubprocessError) as error:
                # The child may have committed before its result was lost. Never invent a new ID.
                if not self._saved_cycle(event):
                    raise CycleNeedsRecovery("Local save unresolved; staged cycle retained") from error
            if not self._saved_cycle(event):
                raise CycleNeedsRecovery("Enqueue returned without a durable event")
        self.cycle.write({'state': 'saved', 'event_id': event['event_id']})
        self.last_event_id = event['event_id']
        return event['weight_g']

    def finish_unloaded_cycle(self):
        with self.cycle.locked():
            state = self.cycle.read()
            if state['state'] in {'prepared', 'saved'}:
                self._commit_cycle()
            self.cycle.clear()

    def record(self, identity, mode, scanned_at, cancelled, on_weight=None):
        with self.cycle.locked():
            try:
                state = self.cycle.begin()
                if state['state'] in {'prepared', 'saved'}:
                    # Reuse exact bytes if a caller accidentally retries with a new identity.
                    return self._commit_cycle()
                return self._record_cycle(state['event_id'], identity, mode, scanned_at, cancelled)
            except Exception as error:
                # Once prepared, only reconciliation may proceed; normal scan retries are blocked.
                if self.cycle.read()['state'] in {'prepared', 'saved'}:
                    raise CycleNeedsRecovery('Durable cycle needs reconciliation') from error
                raise

    def _record_cycle(self, event_id, identity, mode, scanned_at, cancelled):
        settings = self._hardware_config()
        deadline = time.monotonic() + 25
        previous, matches = None, 0
        while time.monotonic() < deadline and not cancelled():
            grams = self.presence_grams()
            if not 1000 < grams <= identity['max_weight_g']:
                raise ValueError('Load removed or outside permitted range')
            matches = matches + 1 if grams == previous else 1
            previous = grams
            if matches >= 3:
                break
            time.sleep(0.25)
        else:
            raise ValueError('No stable load above 1 kg')
        weighed_at = timestamp()
        if cancelled():
            raise ValueError('Weighing cancelled')

        with tempfile.TemporaryDirectory(dir=self.data) as temp:
            photo = Path(temp) / 'capture.jpg'
            # Recheck immediately before capture, then monitor throughout the blocking camera request.
            if self.presence_grams() != grams:
                raise ValueError('Load changed before capture')
            stopped, changed = threading.Event(), threading.Event()
            def watch_load():
                while not stopped.is_set():
                    try:
                        if cancelled() or self.presence_grams() != grams:
                            changed.set()
                            return
                    except Exception:
                        changed.set()
                        return
                    stopped.wait(0.25)
            watcher = threading.Thread(target=watch_load, daemon=True)
            watcher.start()
            requested_at = timestamp()
            try:
                self.capture_photo(settings, photo)
            finally:
                stopped.set()
                watcher.join(timeout=5)
            received_at = timestamp()
            if watcher.is_alive() or changed.is_set() or cancelled():
                raise ValueError('Load changed or scale unavailable during capture')
            for index in range(3):
                if self.presence_grams() != grams or cancelled():
                    raise ValueError('Load changed after capture')
                if index < 2:
                    time.sleep(0.25)
            image = photo.read_bytes()
            if not (image.startswith(b'\xff\xd8') and image.endswith(b'\xff\xd9')):
                raise ValueError('Invalid capture image')
            event = {
                'schema_version': 2, 'event_id': event_id,
                **{key: identity[key] for key in ('device_id', 'station_id', 'user_id')},
                'person_name': identity['person'], 'identity_mode': mode,
                'scanned_at': scanned_at, 'weighed_at': weighed_at,
                'photo_requested_at': requested_at, 'photo_received_at': received_at,
                'weight_g': grams, 'photo_size_bytes': len(image),
                'photo_sha256': hashlib.sha256(image).hexdigest(),
                'identity_revision': 'qr-v2',
                'calibration_revision': settings.get('SCALE_CALIBRATION_REVISION') or 'unrecorded',
                'config_revision': hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest(),
            }
            self.cycle.prepare(event, image)
        return self._commit_cycle()


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def normalize_qr_scan(value):
    """Accept one or more identical cloud QR frames from one HID burst."""
    frame = value[:43]
    count, remainder = divmod(len(value), 43)
    if remainder or not re.fullmatch(r"[A-Za-z0-9_-]{43}", frame) or value != frame * count:
        raise ValueError("invalid QR scan")
    return frame
