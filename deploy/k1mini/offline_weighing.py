"""Offline QR and RFID authorization and durable weighing for the field screen."""
from datetime import datetime, timezone
from contextlib import closing
import errno
import hashlib
import hmac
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


WEIGHT_TOLERANCE_G = 300


CARD_TTL = 24 * 3600


class CardPending(Exception):
    pass


class CardQueued(Exception):
    pass


def is_card_scan(code):
    # Cloud QR frames (including repeated frames) have their own namespace.
    return (len(code) % 43 != 0 and bool(re.fullmatch(r"[ -~]{1,128}", code))
            and code == code.strip())


class WeightValidationError(ValueError):
    def __init__(self, stage, reason):
        super().__init__(reason)
        self.stage = stage


def read_hardware_config(config_dir):
    config = {}
    for line in (config_dir / "k1mini.conf").read_text().splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip():
            words = shlex.split(value, comments=True)
            config[key.strip()] = words[0] if words else ""
    return config


class Weighing:
    def __init__(self, config, data, release):
        self.last_event_id = None
        self.config = config
        self.data = data
        self.release = release
        self.data.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.cache = data / "qr-snapshot.json"
        self.cards = data / "card-snapshot.json"
        self.reports = data / "card-reports.json"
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

    def _read_cache(self, scope, path):
        try:
            saved = json.loads(path.read_text())
            if saved["scope"] != scope:
                return None
            return saved["snapshot"]
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            return None

    def _save_cache(self, scope, path, snapshot):
        save_pending(path, json.dumps({"scope": scope, "snapshot": snapshot}))

    def _invalidate(self):
        self.cache.unlink(missing_ok=True)
        self.cards.unlink(missing_ok=True)

    @staticmethod
    def _validate_identity(identity):
        return (isinstance(identity["person"], str) and bool(identity["person"].strip())
                and bool(re.fullmatch(r"[0-9a-f-]{36}", identity["user_id"])))

    def refresh(self, card=False):
        kind = "card" if card else "qr"
        path = self.cards if card else self.cache
        with self._cloud_lock:
            origin, token, scope = self._credentials()
            try:
                snapshot = post(origin, f"/api/v2/device/{kind}-snapshot", {}, token,
                                limit=8 * 1024 * 1024)
            except HTTPError as error:
                if error.code in (401, 403):
                    self._invalidate()
                raise
            if snapshot["device_id"] != scope[1] or not all(
                self._validate_identity(badge) and re.fullmatch(r"[0-9a-f]{64}", badge["digest"])
                for badge in snapshot["badges"]
            ):
                raise ValueError("invalid authorization snapshot")
            if card:
                for badge in snapshot["badges"]:
                    badge["cached_at"] = time.time()
            self._save_cache(scope, path, snapshot)

    def refresh_cards(self):
        self.refresh(card=True)
        # A report never starts a weighing cycle, even if approved during reconnect.
        with self._cloud_lock:
            _, _, scope = self._credentials()
            codes = self._read_cache(scope, self.reports) or []
        for code in codes[:32]:
            try:
                self.verify_card(code, report_scope=scope)
            except CardPending:
                continue
            except HTTPError as error:
                if error.code != 403:
                    raise

    def _report(self, scope, code, pending):
        codes = self._read_cache(scope, self.reports) or []
        if pending and code not in codes:
            codes.append(code)
        elif not pending and code in codes:
            codes.remove(code)
        else:
            return
        self._save_cache(scope, self.reports, codes)

    def verify_card(self, code, report_scope=None):
        if not is_card_scan(code):
            raise ValueError("invalid card input")
        return self.verify(code, card=True, report_scope=report_scope)

    def verify(self, code, card=False, report_scope=None):
        kind = "card" if card else "qr"
        path = self.cards if card else self.cache
        with self._cloud_lock:
            origin, token, scope = self._credentials()
            if report_scope is not None and scope != report_scope:
                raise ValueError("device changed")
            digest = (hmac.new(token.encode(), code.encode(), hashlib.sha256).hexdigest()
                      if card else hashlib.sha256(code.encode()).hexdigest())
            try:
                identity = post(origin, f"/api/v2/device/verify-{kind}-session", {"code": code}, token)
            except HTTPError as error:
                if error.code == 401:
                    self._invalidate()
                if error.code == 403:
                    snapshot = self._read_cache(scope, path)
                    if snapshot:
                        snapshot["badges"] = [b for b in snapshot["badges"] if b["digest"] != digest]
                        self._save_cache(scope, path, snapshot)
                    if card:
                        try:
                            reason = json.loads(error.read(4096)).get("error")
                        except (ValueError, AttributeError):
                            reason = None
                        if reason in ("card_pending", "card_denied"):
                            self._report(scope, code, False)
                        if reason == "card_pending":
                            raise CardPending() from None
                if card and (error.code >= 500 or error.code in (404, 429)):
                    self._report(scope, code, True)
                raise
            except (URLError, TimeoutError, ConnectionError) as error:
                reason = error.reason if isinstance(error, URLError) else error
                disconnected = isinstance(reason, (TimeoutError, socket.gaierror, ConnectionError)) or (
                    isinstance(reason, OSError) and reason.errno in {
                        errno.ENETDOWN, errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ECONNREFUSED,
                        errno.ECONNRESET, errno.ETIMEDOUT,
                    })
                if not disconnected or report_scope is not None:
                    raise
                snapshot = self._read_cache(scope, path)
                if snapshot and snapshot["device_id"] == scope[1]:
                    for badge in snapshot["badges"]:
                        if badge["digest"] != digest:
                            continue
                        if card and not 0 <= time.time() - badge["cached_at"] < CARD_TTL:
                            break
                        context = {k: snapshot[k] for k in ("device_id", "station_id", "max_weight_g")}
                        return {**badge, **context, "kind": kind}, "offline"
                if card:
                    self._report(scope, code, True)
                    raise CardQueued() from None
                raise
            if identity.get("device_id") != scope[1] or not self._validate_identity(identity):
                raise ValueError("invalid cloud identity response")
            if card:
                context = {k: identity[k] for k in ("device_id", "station_id", "max_weight_g")}
                snapshot = self._read_cache(scope, path)
                if not snapshot or any(snapshot[k] != v for k, v in context.items()):
                    snapshot = {**context, "badges": []}
                snapshot["badges"] = [b for b in snapshot["badges"] if b["digest"] != digest]
                snapshot["badges"].append(dict(person=identity["person"], user_id=identity["user_id"],
                                               digest=digest, cached_at=time.time()))
                self._save_cache(scope, path, snapshot)
                self._report(scope, code, False)
            return {**identity, "kind": kind}, "online"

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
        return read_hardware_config(self.config)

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
        maximum = identity['max_weight_g']

        def checked_weight(stage, reference=None):
            if cancelled():
                raise WeightValidationError(stage, 'Weighing cancelled')
            try:
                reading = self.presence_grams()
            except (KeyError, OSError, ValueError, subprocess.SubprocessError) as error:
                raise WeightValidationError(stage, f'Scale read failed ({type(error).__name__})') from error
            if not 1000 < reading <= maximum:
                raise WeightValidationError(stage, 'Load removed or outside permitted range')
            if reference is not None and abs(reading - reference) > WEIGHT_TOLERANCE_G:
                raise WeightValidationError(
                    stage, f'Weight changed: locked {reference} g, measured {reading} g')
            return reading

        deadline = time.monotonic() + 25
        recent = []
        while time.monotonic() < deadline:
            recent.append(checked_weight('stabilize'))
            recent = recent[-3:]
            if len(recent) == 3 and max(recent) - min(recent) <= WEIGHT_TOLERANCE_G:
                grams = sorted(recent)[1]
                break
            time.sleep(0.25)
        else:
            raise WeightValidationError('stabilize', 'No stable load above 1 kg')
        weighed_at = timestamp()

        with tempfile.TemporaryDirectory(dir=self.data) as temp:
            photo = Path(temp) / 'capture.jpg'
            checked_weight('before_capture', grams)
            stopped = threading.Event()
            watch_error = None

            def watch_load():
                nonlocal watch_error
                while not stopped.is_set():
                    try:
                        checked_weight('during_capture', grams)
                    except WeightValidationError as error:
                        watch_error = error
                        return
                    except Exception as error:
                        watch_error = WeightValidationError(
                            'during_capture', f'Scale check failed ({type(error).__name__})')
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
            if watcher.is_alive():
                raise WeightValidationError('during_capture', 'Scale check did not finish')
            if watch_error is not None:
                raise watch_error
            for index in range(3):
                checked_weight('after_capture', grams)
                if index < 2:
                    time.sleep(0.25)
            image = photo.read_bytes()
            if not (image.startswith(b'\xff\xd8') and image.endswith(b'\xff\xd9')):
                raise WeightValidationError('capture_image', 'Invalid capture image')
            event = {
                'schema_version': 2, 'event_id': event_id,
                **{key: identity[key] for key in ('device_id', 'station_id', 'user_id')},
                'person_name': identity['person'], 'identity_mode': mode,
                'scanned_at': scanned_at, 'weighed_at': weighed_at,
                'photo_requested_at': requested_at, 'photo_received_at': received_at,
                'weight_g': grams, 'photo_size_bytes': len(image),
                'photo_sha256': hashlib.sha256(image).hexdigest(),
                'identity_revision': 'card-v1' if identity.get('kind') == 'card' else 'qr-v2',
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
