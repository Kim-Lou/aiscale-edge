from pathlib import Path
import sys,tempfile,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'deploy/k1mini'))
from unittest.mock import patch
from network_indicator import cellular_status, choose, classify, device_connectivity
class NetworkTest(unittest.TestCase):
 def test_priority_and_camera_exclusion(self):
  with tempfile.TemporaryDirectory() as t:
   root=Path(t)
   devices=[('camera','ethernet','connected'),('lan','ethernet','connected'),('wifi','wifi','connected'),('modem','ethernet','connected')]
   routes=[{'dst':'default','dev':x} for x in ('lan','wifi','modem')]
   mapping={'modem':'4G'}
   self.assertEqual(choose(devices,routes,mapping,root),'LAN')
   self.assertEqual(choose(devices,routes[1:],mapping,root),'WIFI')
   self.assertEqual(choose(devices,routes[2:],mapping,root),'4G')
   self.assertIsNone(choose(devices,[],mapping,root))
 def test_kernel_route_takes_precedence_over_link_type(self):
  devices = [('wifi', 'wifi', 'connected'), ('modem', 'ethernet', 'connected')]
  routes = [{'dst': '1.1.1.1', 'dev': 'modem'}, {'dst': '2606:4700:4700::1111', 'dev': 'wifi'}]
  self.assertEqual(choose(devices, routes, {'modem': '4G'}), '4G')
  self.assertEqual(choose(devices, routes[1:], {'modem': '4G'}), 'WIFI')
 def test_cellular_status_takes_only_the_modem_connectivity(self):
  devices = [('wifi', 'wifi', 'connected'), ('modem', 'gsm', 'connected')]
  with tempfile.TemporaryDirectory() as temp:
   root = Path(temp)
   with patch('network_indicator.network_devices', return_value=devices), patch(
       'network_indicator.device_connectivity', return_value='unknown') as check:
    self.assertEqual(cellular_status(root, root), 'unknown')
    check.assert_called_once_with('modem', root)

 def test_usb_modem_without_network_interface_displays_offline(self):
  with tempfile.TemporaryDirectory() as temp:
   root = Path(temp)
   device = root / '7-1'
   device.mkdir()
   (device / 'idVendor').write_text('2c7c')
   (device / 'idProduct').write_text('6005')
   with patch('network_indicator.network_devices', return_value=[('wifi', 'wifi', 'connected')]):
    self.assertEqual(cellular_status(root, root), 'offline')
    (device / 'idProduct').unlink()
    self.assertIsNone(cellular_status(root, root))

 def test_https_probe_is_bound_to_modem(self):
  with patch('network_indicator.cloud_origin', return_value='https://cloud.example'), patch(
      'network_indicator.subprocess.run') as run:
   self.assertEqual(device_connectivity('modem', Path('/unused')), 'online')
   args = run.call_args.args[0]
   self.assertEqual(args[args.index('--interface') + 1], 'if!modem')
   self.assertEqual(args[args.index('--noproxy') + 1], '*')
   self.assertEqual(args[args.index('--connect-timeout') + 1], '4')
   self.assertEqual(args[args.index('--max-time') + 1], '8')
   self.assertEqual(run.call_args.kwargs['timeout'], 9)
   self.assertEqual(run.call_args.kwargs['env']['RES_OPTIONS'], 'timeout:1 attempts:2')
 def test_generic_usb_requires_mapping(self):
  with tempfile.TemporaryDirectory() as t:
   root=Path(t);device=root/'usb0/device';device.mkdir(parents=True)
   (device/'idVendor').write_text('1234');(device/'idProduct').write_text('5678')
   self.assertIsNone(classify('usb0','ethernet',{},root))
   self.assertEqual(classify('usb0','ethernet',{'usb:1234:5678':'4G'},root),'4G')
   self.assertEqual(classify('usb0','ethernet',{'usb:1234:5678':'LAN'},root),'LAN')
if __name__=='__main__':unittest.main()
