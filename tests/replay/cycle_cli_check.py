"""Exercise the real installed enqueue binary with a lost-success response in a TEMP database."""
from pathlib import Path
import sys, tempfile, subprocess, sqlite3
from contextlib import closing
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'deploy/k1mini'))
from offline_weighing import Weighing
binary=Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory(prefix='aiscale-cycle-check-') as directory:
 root=Path(directory);(root/'build').mkdir();(root/'build/aiscale-edge').symlink_to(binary)
 w=Weighing(root,root/'data',root)
 w._hardware_config=lambda:{};w.presence_grams=lambda:4900
 w.capture_photo=lambda settings,path:path.write_bytes(b'\xff\xd8fixture\xff\xd9')
 actual_run=subprocess.run
 def lose_result(args,**kwargs):
  actual_run(args,**kwargs)
  raise subprocess.TimeoutExpired(args,10)
 identity=dict(device_id='test-only',station_id='test',user_id='test',person='test',max_weight_g=100000)
 with patch('offline_weighing.subprocess.run',side_effect=lose_result),patch('offline_weighing.time.sleep'):
  assert w.record(identity,'online','2026-12-12T00:00:00Z',lambda:False)==4900
 event_id=w.last_event_id
 restarted=Weighing(root,root/'data',root)
 assert restarted.record(identity,'online','later',lambda:False)==4900
 assert restarted.last_event_id==event_id
 actual_run([str(binary),'enqueue',str(w.database),str(w.cycle.metadata),str(w.cycle.photo)],check=True,capture_output=True)
 with closing(sqlite3.connect(w.database)) as db:
  assert db.execute('select count(*) from outbox').fetchone()[0]==1
  assert db.execute('pragma integrity_check').fetchone()[0]=='ok'
 restarted.finish_unloaded_cycle()
 assert restarted.cycle.read()['state']=='idle'
 print('PASS: real SQLite enqueue, lost response, restart and duplicate replay produce exactly one local event; TEMP data only.')
