import importlib.util
from pathlib import Path
import tempfile,unittest,json,os
from unittest.mock import patch,Mock
P=Path(__file__).resolve().parents[2]/'deploy/k1mini/security/harden.py'
spec=importlib.util.spec_from_file_location('hardening',P);h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
class HardeningTest(unittest.TestCase):
 def test_mask_local_unit_preserves_file_before_mask(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);local=root/'units';backup=root/'backup';local.mkdir();backup.mkdir()
   name='vendor.timer';(local/name).write_text('[Timer]\nOnBootSec=5\n')
   def command(args,*unused):
    if args==['systemctl','mask',name]:
     self.assertFalse((local/name).exists())
     self.assertEqual((backup/name).read_text(),'[Timer]\nOnBootSec=5\n')
   with patch.object(h,'run',side_effect=command) as run:
    h.mask_service(name,local,backup)
    self.assertEqual(run.call_args_list[0].args[0],['systemctl','stop',name])
 def test_vendor_unit_is_not_removed(self):
  with tempfile.TemporaryDirectory() as d,patch.object(h,'run') as run:
   root=Path(d);h.mask_service('vendor.service',root,root)
   self.assertEqual(run.call_args_list[-1].args[0],['systemctl','mask','vendor.service'])
 def test_rollback_without_pending_does_not_touch_system(self):
  with tempfile.TemporaryDirectory() as d,patch.object(h,'STATE',Path(d)),patch.object(h,'run') as run:
   h.rollback();run.assert_not_called()
 def test_rollback_only_own_rules_and_restores_original_services(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);(root/'pending').write_text('pending')
   (root/'services.json').write_text(json.dumps({'ftp.service':{'enabled':'enabled','active':'active'},'rpc.service':{'enabled':'masked','active':'inactive'}}))
   files=[root/x for x in ('ssh','rules','unit')]
   for p in files:p.write_text('new')
   with patch.object(h,'STATE',root),patch.object(h,'RULES',files[1]),patch.object(h,'UNIT',files[2]),patch.object(h,'run') as run:
    h.rollback()
    calls=[c.args[0] for c in run.call_args_list]
    self.assertIn(['nft','delete','table','inet','aiscale_guard'],calls)
    self.assertNotIn(['nft','flush','ruleset'],calls)
    self.assertIn(['systemctl','enable','ftp.service'],calls)
    self.assertNotIn(['systemctl','unmask','rpc.service'],calls)
    self.assertFalse((root/'pending').exists())
if __name__=='__main__':unittest.main()
