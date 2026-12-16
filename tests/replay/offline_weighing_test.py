import errno
import json
import os
import subprocess
import types
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy/k1mini"))
from offline_weighing import Weighing, normalize_qr_scan


class OfflineWeighingTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "cloud-url").write_text("https://example.test")
        (self.root / "device-id").write_text("edge-1")
        (self.root / "device-token").write_text("1" * 64)
        self.edge = Weighing(self.root, self.root / "data", self.root)
        self.code = "test-code"
        self.badge = {"digest": hashlib.sha256(self.code.encode()).hexdigest(),
                      "person": "Bench operator", "user_id": "d3a9013f-2de5-44cd-a8ec-189199ec03bc"}
        self.snapshot = {"device_id": "edge-1", "station_id": "site-1", "max_weight_g": 50000,
                         "badges": [self.badge]}
        self.offline = URLError(OSError(errno.ENETUNREACH, "offline"))

    def refresh(self, snapshot):
        with patch("offline_weighing.post", return_value=snapshot):
            self.edge.refresh()

    def test_bound_capture_success_failure_and_stale_image(self):
        helper = self.root / "capture-helper"
        helper.write_text("#!/bin/sh\nexit 0\n")
        helper.chmod(0o700)
        binding = {"camera_ip":"192.168.1.64", "sdk_port":8000, "channel":1, "user":"admin"}
        (self.root / "camera-binding.json").write_text(json.dumps(binding))
        settings = {"CAMERA_CAPTURE_HELPER":str(helper), "CAMERA_HOST":"192.168.1.64",
                    "CAMERA_PORT":"8000", "CAMERA_CHANNEL":"1", "CAMERA_USER":"admin"}
        capture = self.root / "new-capture"
        capture.mkdir()
        source = capture / "capture.jpg"
        source.write_bytes(b"\xff\xd8test\xff\xd9")
        target = self.root / "result.jpg"
        result = types.SimpleNamespace(stdout=f"result=ok exit=0 directory={capture}\n")
        with patch("offline_weighing.subprocess.run", return_value=result):
            self.edge.capture_photo(settings, target)
            self.assertEqual(target.read_bytes(),source.read_bytes())
            os.utime(source,(1,1))
            with self.assertRaisesRegex(ValueError,"stale"):
                self.edge.capture_photo(settings, self.root / "stale.jpg")
        self.assertFalse((self.root / "stale.jpg").exists())
        with patch("offline_weighing.subprocess.run", side_effect=subprocess.TimeoutExpired([helper],65)):
            with self.assertRaises(subprocess.TimeoutExpired):
                self.edge.capture_photo(settings, self.root / "failed.jpg")
        self.assertFalse((self.root / "failed.jpg").exists())
        with patch("offline_weighing.subprocess.run") as run:
            with self.assertRaisesRegex(ValueError,"binding"):
                self.edge.capture_photo({**settings,"CAMERA_HOST":"192.168.1.65"},target)
            run.assert_not_called()

    def test_hid_duplicate_cloud_qr(self):
        code = "A" * 42 + "_"
        self.assertEqual(normalize_qr_scan(code), code)
        for count in (2, 3, 11):
            self.assertEqual(normalize_qr_scan(code * count), code)
        for invalid in (code + "B" * 43, code + code[:-1], "", "!" + code[1:]):
            with self.assertRaises(ValueError):
                normalize_qr_scan(invalid)

    def test_offline_restart_and_revocation(self):
        self.refresh(self.snapshot)
        restarted = Weighing(self.root, self.root / "data", self.root)
        with patch("offline_weighing.post", side_effect=self.offline):
            identity, mode = restarted.verify(self.code)
            self.assertEqual((identity["user_id"], mode), (self.badge["user_id"], "offline"))
            with self.assertRaises(URLError):
                restarted.verify("another-code")
        with patch("offline_weighing.post", return_value={**self.snapshot, "badges": []}):
            restarted.refresh()
        with patch("offline_weighing.post", side_effect=self.offline):
            with self.assertRaises(URLError):
                restarted.verify(self.code)

    def test_online_qr_grant_is_available_without_any_network_after_restart(self):
        context = {k: v for k, v in self.snapshot.items() if k != "badges"}
        identity = {**context, "person": self.badge["person"], "user_id": self.badge["user_id"]}
        with patch("offline_weighing.post", return_value=identity):
            self.assertEqual(self.edge.verify(self.code)[1], "online")
        self.assertNotIn(self.code, self.edge.cache.read_text())
        restarted = Weighing(self.root, self.root / "data", self.root)
        with patch("offline_weighing.post", side_effect=AssertionError("unexpected HTTP")):
            self.assertEqual(restarted.verify(self.code), ({**identity, "kind": "qr"}, "offline"))

    def test_bad_refresh_does_not_replace_last_good_snapshot(self):
        self.refresh(self.snapshot)
        for invalid in (None, {**self.snapshot, "badges": {}}, {**self.snapshot, "station_id": ""},
                        {**self.snapshot, "max_weight_g": 0}, {**self.snapshot, "device_id": "edge-2"},
                        {**self.snapshot, "badges": [None]}):
            with self.assertRaises(ValueError):
                self.refresh(invalid)
        with HTTPError("", 503, "", {}, None) as unavailable, patch("offline_weighing.post", side_effect=unavailable):
            with self.assertRaises(HTTPError):
                self.edge.refresh()
        with patch("offline_weighing.post", side_effect=AssertionError("unexpected HTTP")):
            self.assertEqual(self.edge.verify(self.code)[1], "offline")

    def test_unsuccessful_sync_or_lookup_never_erases_grants(self):
        self.refresh(self.snapshot)
        with patch("offline_weighing.post", return_value=self.snapshot):
            self.edge.refresh(card=True)
        files = [self.edge.cache, self.edge.cards]
        before = [path.read_bytes() for path in files]
        for status in (401, 403, 503):
            for request in (self.edge.refresh, self.edge.refresh_cards, lambda: self.edge.verify("unknown"),
                            lambda: self.edge.verify_card("unknown")):
                with HTTPError("", status, "", {}, None) as denied, patch("offline_weighing.post", side_effect=denied):
                    with self.assertRaises(HTTPError):
                        request()
                self.assertEqual([path.read_bytes() for path in files], before)
        with patch("offline_weighing.post", side_effect=AssertionError("unexpected HTTP")):
            self.assertEqual(self.edge.verify(self.code)[1], "offline")

    def test_single_grant_does_not_erase_other_operators_when_limits_change(self):
        self.refresh(self.snapshot)
        before = self.edge.cache.read_bytes()
        single = {**self.snapshot, **self.badge, "max_weight_g": 200000}
        with patch("offline_weighing.post", return_value=single):
            self.assertEqual(self.edge.verify("second")[1], "online")
        self.assertEqual(self.edge.cache.read_bytes(), before)
        self.assertEqual(self.edge.verify(self.code)[0]["max_weight_g"], 50000)

    def test_full_refresh_and_credential_rotation(self):
        self.refresh(self.snapshot)
        self.refresh({**self.snapshot, "badges": []})
        with patch("offline_weighing.post", side_effect=self.offline):
            with self.assertRaises(URLError):
                self.edge.verify(self.code)
        self.refresh(self.snapshot)
        (self.root / "device-token").write_text("2" * 64)
        with patch("offline_weighing.post", side_effect=self.offline):
            with self.assertRaises(URLError):
                self.edge.verify(self.code)


if __name__ == "__main__":
    unittest.main()
