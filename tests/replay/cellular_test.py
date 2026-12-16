import argparse
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'deploy/k1mini'))
import cellular


class CellularTest(unittest.TestCase):
    def test_selects_only_the_supported_usb_device_and_at_interface(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            device = root / '7-1'
            device.mkdir()
            (device / 'idVendor').write_text('2c7c\n')
            (device / 'idProduct').write_text('6005\n')
            at = root / '7-1:1.3'
            at.mkdir()
            (at / 'bInterfaceNumber').write_text('03\n')
            (at / 'ttyUSB2').mkdir()
            (at / 'driver').symlink_to(root / 'option')
            net = root / '7-1:1.0'
            (net / 'net' / 'enx001122334455').mkdir(parents=True)
            (net / 'driver').symlink_to(root / 'cdc_ether')
            (root / 'ttyUSB0').mkdir()
            self.assertEqual(cellular.hardware(root), (Path('/dev/ttyUSB2'), 'enx001122334455'))
            (at / 'bInterfaceNumber').write_text('04\n')
            with self.assertRaisesRegex(RuntimeError, 'AT interface 03'):
                cellular.hardware(root)

    def test_context_is_changed_before_enabling_automatic_dial(self):
        replies = {
            'ATI': 'ATI\r\nEC200A\r\nOK\r\n',
            'AT+QCFG="usbnet"': '+QCFG: "usbnet",1',
            'AT+CGDCONT?': '+CGDCONT: 1,"IPV4V6","old.apn","0.0.0.0",0,0',
            'AT+QNETDEVCTL?': '+QNETDEVCTL: 3,1,1,1',
        }
        with patch('cellular.at', side_effect=lambda fd, command: replies.get(command, 'OK')) as at:
            with patch('builtins.print'):
                cellular.modem(1, True, '')
            writes = [call.args[1] for call in at.call_args_list if call.args[1].startswith(
                ('AT+CGDCONT=', 'AT+QNETDEVCTL='))]
            self.assertEqual(writes, ['AT+QNETDEVCTL=0', 'AT+CGDCONT=1,"IPV4V6",""', 'AT+QNETDEVCTL=3,1,1'])

    def test_apn_cannot_add_at_commands(self):
        self.assertEqual(cellular.apn_value('private.example'), 'private.example')
        self.assertEqual(cellular.apn_value(''), '')
        with self.assertRaises(argparse.ArgumentTypeError):
            cellular.apn_value('example"\rAT+CFUN=1,1')
