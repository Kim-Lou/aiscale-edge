"""Reader input, authorization cache and deferred card reports, without hardware."""
from io import BytesIO
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy/k1mini"))
from offline_weighing import CardPending, CardQueued, Weighing, is_card_scan


def denial(reason):
    return HTTPError("", 403, "", {}, BytesIO(json.dumps({"error": reason}).encode()))


class Cards(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "device-token").write_text("a" * 64)
        (self.root / "device-id").write_text("scale001")
        (self.root / "cloud-url").write_text("https://example.test")
        self.code = "00Ab1234"
        self.context = dict(device_id="scale001", station_id="site", max_weight_g=100000)
        self.identity = dict(person="Tester", user_id="d3a9013f-2de5-44cd-a8ec-189199ec03bc")
        digest = hmac.new(b"a"*64, self.code.encode(), hashlib.sha256).hexdigest()
        self.snapshot = dict(self.context, badges=[dict(self.identity, digest=digest)])
        self.edge = self.restart()
        self.lost = URLError(TimeoutError())

    def restart(self):
        return Weighing(self.root, self.root / "data", self.root)

    def test_grant_survives_long_outage_restart_and_clock_reset_but_stays_device_specific(self):
        with patch("offline_weighing.post", return_value=self.snapshot):
            self.edge.refresh_cards()
        self.assertNotIn(self.code, self.edge.cards.read_text())
        self.edge = self.restart()
        with patch("offline_weighing.post", side_effect=AssertionError("unexpected HTTP")) as post:
            for now in (0, self.snapshot["badges"][0]["cached_at"] + 90 * 86400):
                with patch("offline_weighing.time.time", return_value=now):
                    identity, mode = self.edge.verify_card(self.code)
                    self.assertEqual((identity["kind"], mode), ("card", "offline"))
                    self.assertEqual(identity["user_id"], self.identity["user_id"])
            post.assert_not_called()
        with patch("offline_weighing.post", side_effect=self.lost):
            with self.assertRaises(CardQueued):
                self.edge.verify_card(self.code.lower())
            (self.root / "device-id").write_text("scale002")
            with self.assertRaises(CardQueued):
                self.edge.verify_card(self.code)
            (self.root / "device-id").write_text("scale001")
            (self.root / "device-token").write_text("c" * 64)
            with self.assertRaises(CardQueued):
                self.edge.verify_card(self.code)

    def test_stalled_refresh_cannot_block_local_card_or_qr(self):
        qr = "A" * 43
        qr_snapshot = dict(self.context, badges=[dict(self.identity, digest=hashlib.sha256(qr.encode()).hexdigest())])
        with patch("offline_weighing.post", side_effect=[self.snapshot, qr_snapshot]):
            self.edge.refresh_cards()
            self.edge.refresh()
        self.edge = self.restart()
        started, release = threading.Event(), threading.Event()

        def stalled(*args, **kwargs):
            started.set()
            if not release.wait(5):
                raise AssertionError("local checks failed to finish")
            raise self.lost

        with patch("offline_weighing.post", side_effect=stalled) as post, ThreadPoolExecutor(3) as pool:
            refresh = pool.submit(self.edge.refresh_cards)
            try:
                self.assertTrue(started.wait(2))
                card_check = pool.submit(self.edge.verify_card, self.code)
                qr_check = pool.submit(self.edge.verify, qr)
                self.assertEqual(card_check.result(timeout=1)[1], "offline")
                self.assertEqual(qr_check.result(timeout=1)[1], "offline")
                self.assertEqual(post.call_count, 1)
            finally:
                release.set()
            with self.assertRaises(URLError):
                refresh.result(timeout=2)

    def test_replayed_report_reaches_cloud_even_after_snapshot_grant(self):
        with patch("offline_weighing.post", side_effect=self.lost):
            with self.assertRaises(CardQueued):
                self.edge.verify_card(self.code)
        with patch("offline_weighing.post", side_effect=[self.snapshot, denial("card_denied")]) as post:
            self.edge.refresh_cards()
            self.assertEqual(post.call_count, 2)
            self.assertNotIn(self.code, self.edge.reports.read_text())
        # A report acknowledgement cannot replace the device's latest full list.
        with patch("offline_weighing.post", side_effect=AssertionError("unexpected HTTP")):
            self.assertEqual(self.edge.verify_card(self.code)[1], "offline")

    def test_cloud_disabled_card_remains_usable_until_successful_local_revocation(self):
        with patch("offline_weighing.post", return_value=self.snapshot):
            self.edge.refresh_cards()
        before = self.edge.cards.read_bytes()
        for status in (401, 403, 503):
            with HTTPError("", status, "", {}, None) as error, patch("offline_weighing.post", side_effect=error):
                with self.assertRaises(HTTPError):
                    self.edge.refresh_cards()
            self.assertEqual(before, self.edge.cards.read_bytes())
        with patch("offline_weighing.post", return_value=dict(self.context, badges=[])), \
             patch("offline_weighing.save_pending", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                self.edge.refresh_cards()
        self.edge = self.restart()
        with patch("offline_weighing.post", side_effect=AssertionError("unexpected HTTP")):
            self.assertEqual(self.edge.verify_card(self.code)[1], "offline")
        with patch("offline_weighing.post", return_value=dict(self.context, badges=[])):
            self.edge.refresh_cards()
        self.edge = self.restart()
        with patch("offline_weighing.post", side_effect=self.lost):
            with self.assertRaises(CardQueued):
                self.edge.verify_card(self.code)

    def test_unknown_card_lookup_never_blocks_an_authorized_card(self):
        with patch("offline_weighing.post", return_value=self.snapshot):
            self.edge.refresh_cards()
        started, release = threading.Event(), threading.Event()

        def stalled(*args):
            started.set()
            if not release.wait(5):
                raise AssertionError("local check waited for the server")
            raise self.lost

        with patch("offline_weighing.post", side_effect=stalled) as post, ThreadPoolExecutor(2) as pool:
            unknown = pool.submit(self.edge.verify_card, "unknown-A")
            try:
                self.assertTrue(started.wait(2))
                card = pool.submit(self.edge.verify_card, self.code)
                self.assertEqual(card.result(timeout=1)[1], "offline")
                with self.assertRaises(CardQueued):
                    pool.submit(self.edge.verify_card, "unknown-B").result(timeout=1)
                self.assertEqual(post.call_count, 1)
            finally:
                release.set()
            with self.assertRaises(CardQueued):
                unknown.result(timeout=2)
        self.assertCountEqual(json.loads(self.edge.reports.read_text())["snapshot"], ["unknown-A", "unknown-B"])

    def test_unknown_reports_deduplicate_and_replay_without_weighing(self):
        with patch("offline_weighing.post", side_effect=self.lost):
            for _ in range(2):
                with self.assertRaises(CardQueued):
                    self.edge.verify_card(self.code)
        self.assertEqual(self.edge.reports.stat().st_mode & 0o777, 0o600)
        self.edge = self.restart()
        with patch("offline_weighing.post", side_effect=[
                dict(self.context,badges=[]),denial("card_pending")]) as post:
            self.edge.refresh_cards()
            self.assertEqual(post.call_count,2)
            self.assertEqual(post.call_args.args[2], {"code":self.code})
        self.assertNotIn(self.code,self.edge.reports.read_text())
        self.assertFalse(self.edge.database.exists())
        with patch("offline_weighing.post", side_effect=denial("card_pending")):
            with self.assertRaises(CardPending):
                self.edge.verify_card(self.code)

    def test_online_then_offline_and_revocation(self):
        with patch("offline_weighing.post",return_value={**self.context,**self.identity}):
            self.assertEqual(self.edge.verify_card(self.code)[1],"online")
        with patch("offline_weighing.post",side_effect=self.lost):
            self.assertEqual(self.edge.verify_card(self.code)[1],"offline")
        with patch("offline_weighing.post",return_value=dict(self.context,badges=[])):
            self.edge.refresh_cards()
        with patch("offline_weighing.post",side_effect=self.lost):
            with self.assertRaises(CardQueued):
                self.edge.verify_card(self.code)

    def test_frame_namespace(self):
        self.assertTrue(is_card_scan("000123"))
        for code in ["A"*43, "B"*86, "", "12\n", "x"*129]:
            self.assertFalse(is_card_scan(code))
