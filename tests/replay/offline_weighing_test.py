import errno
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
        with patch("offline_weighing.post", side_effect=HTTPError("", 403, "", {}, None)):
            with self.assertRaises(HTTPError):
                restarted.verify(self.code)
        with patch("offline_weighing.post", side_effect=self.offline):
            with self.assertRaises(URLError):
                restarted.verify(self.code)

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
