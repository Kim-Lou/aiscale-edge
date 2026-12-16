"""Reader input, authorization cache and deferred card reports, without hardware."""
from io import BytesIO
import hashlib
import hmac
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy/k1mini"))
from offline_weighing import CardPending, CardQueued, Weighing, is_card_scan, CARD_TTL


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

    def test_authorized_card_expiry_device_scope_and_denial(self):
        with patch("offline_weighing.post", return_value=self.snapshot):
            self.edge.refresh_cards()
        self.assertNotIn(self.code, self.edge.cards.read_text())
        self.edge = self.restart()
        with patch("offline_weighing.post", side_effect=self.lost):
            identity, mode = self.edge.verify_card(self.code)
            self.assertEqual((identity["kind"],mode), ("card","offline"))
            with self.assertRaises(CardQueued):
                self.edge.verify_card(self.code.lower())
            with patch("offline_weighing.time.time", return_value=self.snapshot["badges"][0]["cached_at"]+CARD_TTL):
                with self.assertRaises(CardQueued):
                    self.edge.verify_card(self.code)
            (self.root / "device-id").write_text("scale002")
            with self.assertRaises(CardQueued):
                self.edge.verify_card(self.code)
        (self.root / "device-id").write_text("scale001")
        with patch("offline_weighing.post", side_effect=denial("card_denied")):
            with self.assertRaises(HTTPError):
                self.edge.verify_card(self.code)
        with patch("offline_weighing.post", side_effect=self.lost):
            with self.assertRaises(CardQueued):
                self.edge.verify_card(self.code)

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
