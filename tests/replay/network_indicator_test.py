from pathlib import Path
import sys,tempfile,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'deploy/k1mini'))
from network_indicator import choose,classify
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
 def test_generic_usb_requires_mapping(self):
  with tempfile.TemporaryDirectory() as t:
   root=Path(t);device=root/'usb0/device';device.mkdir(parents=True)
   (device/'idVendor').write_text('1234');(device/'idProduct').write_text('5678')
   self.assertIsNone(classify('usb0','ethernet',{},root))
   self.assertEqual(classify('usb0','ethernet',{'usb:1234:5678':'4G'},root),'4G')
   self.assertEqual(classify('usb0','ethernet',{'usb:1234:5678':'LAN'},root),'LAN')
if __name__=='__main__':unittest.main()
