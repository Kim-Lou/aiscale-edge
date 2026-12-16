from datetime import datetime
from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'deploy/k1mini'))
import camera_time


class CameraTimeTest(unittest.TestCase):
    def test_refuses_route_via_gateway_or_wrong_interface(self):
        for route in ({'dev': 'wlan0'}, {'dev': 'end1', 'gateway': '192.168.1.1'}):
            with patch('camera_time.subprocess.check_output', return_value=json.dumps([route])):
                with self.assertRaisesRegex(ValueError, 'not directly reachable'):
                    camera_time.route_source('192.168.1.64', 'end1')

    def test_correct_configuration_does_not_write(self):
        time = datetime.now(camera_time.SITE_ZONE).isoformat(timespec='seconds')
        camera = Mock()
        camera.read.side_effect = [
            ET.fromstring(f'<Time><timeMode>NTP</timeMode><timeZone>CST-8:00:00</timeZone>'
                          f'<localTime>{time}</localTime></Time>'),
            ET.fromstring('<NTPServer><ipAddress>192.168.1.250</ipAddress><portNo>123</portNo>'
                          '<synchronizeInterval>5</synchronizeInterval></NTPServer>'),
        ]
        with TemporaryDirectory() as temp, patch('builtins.print'):
            camera_time.configure(camera, '192.168.1.250', Path(temp), True)
            self.assertFalse(list(Path(temp).iterdir()))
        camera.write.assert_not_called()

    def test_change_backs_up_original_and_enables_ntp(self):
        clock = ET.fromstring('<Time><timeMode>manual</timeMode><timeZone>CST-8:00:00</timeZone>'
                              '<localTime>2000-01-01T00:00:00+08:00</localTime></Time>')
        server = ET.fromstring('<NTPServer><hostName>old.local</hostName></NTPServer>')
        camera = Mock()
        camera.read.side_effect = [clock, server, clock, server]
        writes = []
        camera.write.side_effect = lambda path, tree: writes.append((path, ET.tostring(tree)))
        with TemporaryDirectory() as temp, patch('builtins.print'):
            camera_time.configure(camera, '192.168.1.250', Path(temp), True)
            backup, = Path(temp).iterdir()
            self.assertIn('2000-01-01', (backup / 'time.xml').read_text())
        self.assertIn(b'<ipAddress>192.168.1.250</ipAddress>', writes[0][1])
        self.assertIn(b'<timeMode>manual</timeMode>', writes[1][1])
        self.assertIn(b'<timeMode>NTP</timeMode>', writes[2][1])

    def test_default_watermark_uses_channel_name_and_preserves_datetime(self):
        video = ET.fromstring('<VideoInputChannel><name>Camera 01</name></VideoInputChannel>')
        label = ET.fromstring('<channelNameOverlay><enabled>true</enabled><positionX>512</positionX>'
                              '<name /></channelNameOverlay>')
        date = ET.fromstring('<OsdDatetime><enabled>true</enabled><positionX>0</positionX></OsdDatetime>')
        camera = Mock()
        camera.read.side_effect = [video, label, date, video, label, date]
        with TemporaryDirectory() as temp, patch('builtins.print'):
            camera_time.configure_name(camera, 1, 'scale001', Path(temp), True)
            backup, = Path(temp).iterdir()
            self.assertIn('Camera 01', (backup / 'channel.xml').read_text())
        camera.write.assert_called_once_with('/ISAPI/System/Video/inputs/channels/1', video)
        self.assertEqual(video.findtext('name'), 'scale001')

    def test_already_matching_watermark_does_not_write(self):
        camera = Mock()
        camera.read.side_effect = [
            ET.fromstring('<VideoInputChannel><name>scale002</name></VideoInputChannel>'),
            ET.fromstring('<channelNameOverlay><enabled>true</enabled><name/></channelNameOverlay>'),
        ]
        with TemporaryDirectory() as temp, patch('builtins.print'):
            camera_time.configure_name(camera, 1, 'scale002', Path(temp), True)
            self.assertFalse(list(Path(temp).iterdir()))
        camera.write.assert_not_called()
