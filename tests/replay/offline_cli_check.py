"""Exercise cached scans, stalled upload and replay using TEMP data and loopback only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from email.parser import BytesParser
from email.policy import default
from functools import partial
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from threading import Event, Thread
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy/k1mini"))
from device_pairing import cloud_origin
from offline_weighing import Weighing, timestamp

TOKEN = "a" * 64
CARD = "00123TEST"
QR = "Q" * 43
# One gray pixel, baseline JPEG with zero DC and EOB. No SDK or image library needed.
JPEG = (bytes.fromhex("ffd8 ffdb 0043 00") + b"\x01" * 64
        + bytes.fromhex("ffc0 000b 08 0001 0001 01 01 11 00 ffc4 0026 00 01") + bytes(16)
        + bytes.fromhex("10 01") + bytes(16) + bytes.fromhex("ffda 0008 01 01 00 00 3f 00 3f ffd9"))


class Receiver(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.connection.settimeout(5)
        assert self.path == "/api/v2/weighing-events"
        assert self.headers["Authorization"] == "Bearer " + TOKEN
        header = f'Content-Type: {self.headers["Content-Type"]}\r\n\r\n'.encode()
        body = self.rfile.read(int(self.headers["Content-Length"]))
        message = BytesParser(policy=default).parsebytes(header + body)
        fields = {part.get_param("name", header="content-disposition"): part.get_payload(decode=True)
                  for part in message.iter_parts()}
        event_id = json.loads(fields["metadata"])["event_id"]
        record_id = self.server.receipts.setdefault(event_id, str(uuid.uuid4()))
        self.server.attempts.append(fields)
        if len(self.server.attempts) == 1:
            # Simulate a committed upload with a stalled, then lost, receipt.
            self.server.uploading.set()
            self.server.timed_out = not self.server.release.wait(8)
            self.close_connection = True
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(dict(status="committed", event_id=event_id,
                                         record_id=record_id)).encode())


def seed_cache(edge):
    context = dict(device_id="test-only", station_id="test", max_weight_g=100000)
    badge = dict(person="Test", user_id=str(uuid.uuid4()))
    card_digest = hmac.new(TOKEN.encode(), CARD.encode(), hashlib.sha256).hexdigest()
    qr_digest = hashlib.sha256(QR.encode()).hexdigest()
    for card, digest in [(True, card_digest), (False, qr_digest)]:
        snapshot = dict(context, badges=[dict(badge, digest=digest)])
        with patch("offline_weighing.post", return_value=snapshot):
            edge.refresh(card=card)


def weigh(edge, credentials, grams):
    identity, mode = credentials
    assert mode == "offline"
    edge._hardware_config = lambda: {}
    edge.presence_grams = lambda: grams
    edge.capture_photo = lambda settings, path: path.write_bytes(JPEG)
    assert edge.record(identity, mode, timestamp(), lambda: False) == grams
    edge.finish_unloaded_cycle()
    assert edge.event_state(edge.last_event_id) == "pending"
    return edge.last_event_id


def check(root, server):
    (root / "device-token").write_text(TOKEN)
    (root / "device-id").write_text("test-only")
    (root / "cloud-url").write_text(f"http://127.0.0.1:{server.server_port}")
    data = root / "data"
    seed_cache(Weighing(root, data, root))
    edge = Weighing(root, data, root)
    with patch("offline_weighing.post", side_effect=AssertionError("Unexpected online verification")) as post:
        first = weigh(edge, edge.verify_card(CARD), 4900)
        with ThreadPoolExecutor(max_workers=1) as pool:
            upload = pool.submit(edge.sync)
            try:
                assert server.uploading.wait(5), "first upload did not start"
                second = weigh(edge, edge.verify(QR), 7200)
                assert first != second and not upload.done()
                assert edge.event_state(first) == "pending"
            finally:
                server.release.set()
            try:
                upload.result(timeout=5)
            except RuntimeError:
                pass  # No receipt. Keep the original event for retry.
            else:
                raise AssertionError("missing receipt was accepted")
        post.assert_not_called()
    assert not server.timed_out, "weighing waited for network recovery"
    restarted = Weighing(root, data, root)
    assert all(restarted.event_state(key) == "pending" for key in (first, second))
    restarted.sync()
    restarted.sync()
    assert set(server.receipts) == {first, second}
    assert len(server.attempts) == 3 and server.attempts[0] == server.attempts[1]
    with closing(sqlite3.connect(edge.database)) as db:
        rows = db.execute("SELECT event_id, state, jpeg FROM outbox ORDER BY id").fetchall()
        assert rows == [(first, "synced", JPEG), (second, "synced", JPEG)]
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    for fields, expected in zip(server.attempts[1:], [(first, "card-v1", 4900), (second, "qr-v2", 7200)]):
        meta = json.loads(fields["metadata"])
        assert (meta["event_id"], meta["identity_revision"], meta["weight_g"]) == expected
        assert meta["identity_mode"] == "offline" and fields["image"] == JPEG


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="aiscale-offline-") as tmp, HTTPServer(("127.0.0.1", 0), Receiver) as server:
        root = Path(tmp)
        (root / "build").mkdir()
        (root / "build/aiscale-edge").symlink_to(Path(sys.argv[1]).resolve(strict=True))
        server.uploading, server.release = Event(), Event()
        server.receipts, server.attempts = {}, []
        worker = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        worker.start()
        try:
            with patch("offline_weighing.cloud_origin", partial(cloud_origin, allow_loopback_http=True)):
                check(root, server)
        finally:
            server.release.set()
            server.shutdown()
            worker.join(timeout=2)
    print("PASS: offline RFID + QR, concurrent local save during stalled upload, lost receipt, restart and replay.")
