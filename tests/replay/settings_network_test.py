from pathlib import Path
import sys, tempfile, unittest
from unittest.mock import patch
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'deploy/k1mini'))
from device_pairing import parse_cloud_time, heartbeat
from wifi_settings import saved_wifi, connect_wifi
from mouse_presence import mouse_present
from display_preferences import load_english

class SettingsNetworkTest(unittest.TestCase):
    def test_new_release_defaults_english_and_keeps_manual_choice(self):
        with tempfile.TemporaryDirectory() as d:
            pref=Path(d)/'display-language'
            self.assertTrue(load_english(pref, 'release-a'))
            pref.write_text('zh')
            self.assertFalse(load_english(pref, 'release-a'))
            self.assertTrue(load_english(pref, 'release-b'))
            self.assertEqual(pref.read_text(), 'en')
            pref.unlink()
            self.assertTrue(load_english(pref, 'release-b'))

    def test_mouse_hotplug_excludes_touch_scanner_and_stale_entries(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); inputs=root/'input'; db=root/'udev'
            inputs.mkdir(); db.mkdir()
            event=inputs/'event3'; event.mkdir(); (event/'dev').write_text('13:67')
            record=db/'c13:67'
            record.write_text('E:ID_INPUT_KEYBOARD=1\n')
            self.assertFalse(mouse_present(inputs,db))
            record.write_text('E:ID_INPUT_MOUSE=1\n')
            self.assertTrue(mouse_present(inputs,db))
            record.write_text('E:ID_INPUT_MOUSE=1\nE:ID_INPUT_TOUCHSCREEN=1\n')
            self.assertFalse(mouse_present(inputs,db))
            record.write_text('E:ID_INPUT_MOUSE=1\nE:ID_INPUT_TOUCHPAD=1\n')
            self.assertFalse(mouse_present(inputs,db))
            record.write_text('E:ID_INPUT_MOUSE=1\n')
            (event/'dev').unlink(); event.rmdir()
            self.assertFalse(mouse_present(inputs,db))

    def test_utc_and_offset_receipts(self):
        self.assertEqual(parse_cloud_time('2026-12-10T08:33:53.663Z'),
                         parse_cloud_time('2026-12-10T16:33:53.663+08:00'))
        for value in ('bad', '2026-12-10T08:33:53'):
            with self.assertRaises(ValueError): parse_cloud_time(value)

    def test_cloud_accepts_z_but_checks_device(self):
        with tempfile.TemporaryDirectory() as d:
            config = Path(d)
            for name, value in [('cloud-url','https://example.test'),('device-id','scale002'),('device-token','a'*64)]:
                (config/name).write_text(value)
            receipt = {'device_id':'scale002','last_seen_at':'2026-12-10T08:33:53.663Z'}
            with patch('device_pairing.post', return_value=receipt) as post:
                self.assertEqual(heartbeat(config), receipt)
                post.assert_called_once_with('https://example.test', '/api/v2/device/heartbeat', {}, 'a'*64)
                self.assertEqual(heartbeat(config, edge_version='1.3.31'), receipt)
                post.assert_called_with('https://example.test', '/api/v2/device/heartbeat',
                                        {'edge_version': '1.3.31'}, 'a'*64)
                receipt['edge_version']='1.3.31'
                self.assertEqual(heartbeat(config, edge_version='1.3.31'), receipt)
                receipt['device_id']='scale001'
                with self.assertRaises(ValueError): heartbeat(config, edge_version='1.3.31')

    def test_only_wifi_profiles_and_preserve_colons(self):
        result = SimpleNamespace(stdout='wifi-id:802-11-wireless:Office: WiFi\nlan-id:802-3-ethernet:Camera\n')
        with patch('wifi_settings.subprocess.run',return_value=result):
            self.assertEqual(saved_wifi(),[('wifi-id','Office: WiFi')])

    def test_cannot_activate_non_wifi_profile(self):
        with patch('wifi_settings.saved_wifi',return_value=[('wifi-id','WiFi')]), patch('wifi_settings.subprocess.run') as run:
            with self.assertRaises(ValueError): connect_wifi('lan-id')
            run.assert_not_called()
            connect_wifi('wifi-id')
            self.assertEqual(run.call_args.args[0],['nmcli','--wait','30','connection','up','uuid','wifi-id'])

if __name__ == '__main__': unittest.main()
