"""Fault injection at the local commit boundary and physical-load checks; no live hardware."""
from pathlib import Path
from contextlib import closing
import sys,tempfile,unittest,json,sqlite3,subprocess,threading
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'deploy/k1mini'))
from offline_weighing import Weighing
from cycle_journal import CycleNeedsRecovery

class CycleTest(unittest.TestCase):
 def setUp(self):
  temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
  self.w=Weighing(self.root,self.root/'data',self.root)
  self.identity=dict(device_id='scale002',station_id='station',user_id='user',person='Tester',max_weight_g=100000)
  self.weight=4900;self.captures=0;self.enqueues=0
  self.w._hardware_config=lambda:{}
  self.w.presence_grams=lambda:self.weight
  self.w.capture_photo=self.photo
 def photo(self,settings,path):
  self.captures+=1;path.write_bytes(b'\xff\xd8fixture\xff\xd9')
 def enqueue(self,args,**kwargs):
  self.enqueues+=1
  metadata=Path(args[3]).read_text();event=json.loads(metadata);photo=Path(args[4]).read_bytes()
  with closing(sqlite3.connect(self.w.database)) as db, db:
   db.execute('create table if not exists outbox(event_id text primary key,metadata text,jpeg blob)')
   db.execute('insert or ignore into outbox values (?,?,?)',(event['event_id'],metadata,photo))
  return subprocess.CompletedProcess(args,0)
 def record(self):return self.w.record(self.identity,'online','2026-12-12T00:00:00Z',lambda:False)
 def test_saved_cycle_reuses_id_after_restart(self):
  with patch('offline_weighing.subprocess.run',side_effect=self.enqueue),patch('offline_weighing.time.sleep'):
   self.assertEqual(self.record(),4900);original=self.w.last_event_id
   restarted=Weighing(self.root,self.root/'data',self.root)
   self.assertEqual(restarted.record(self.identity,'online','later',lambda:False),4900)
   self.assertEqual(restarted.last_event_id,original)
   self.assertEqual((self.enqueues,self.captures),(1,1))
   restarted.finish_unloaded_cycle()
   self.assertEqual(restarted.cycle.read()['state'],'idle')
   self.record();self.assertNotEqual(self.w.last_event_id,original)
 def test_timeout_after_commit_reconciles_without_duplicate(self):
  def commit_then_timeout(args,**kwargs):
   self.enqueue(args,**kwargs);raise subprocess.TimeoutExpired(args,10)
  with patch('offline_weighing.subprocess.run',side_effect=commit_then_timeout),patch('offline_weighing.time.sleep'):
   self.assertEqual(self.record(),4900)
  self.assertEqual(self.w.cycle.read()['state'],'saved')
 def test_timeout_before_commit_retains_exact_prepared_event(self):
  with patch('offline_weighing.subprocess.run',side_effect=subprocess.TimeoutExpired(['enqueue'],10)),patch('offline_weighing.time.sleep'):
   with self.assertRaises(CycleNeedsRecovery):self.record()
  old=self.w.cycle.read()['event_id'];prepared=self.w.cycle.metadata.read_bytes()
  restarted=Weighing(self.root,self.root/'data',self.root)
  with patch('offline_weighing.subprocess.run',side_effect=self.enqueue):restarted.finish_unloaded_cycle()
  with closing(sqlite3.connect(self.w.database)) as db, db:
   rows=db.execute('select event_id,metadata from outbox').fetchall()
  self.assertEqual(rows,[(old,prepared.decode())]);self.assertEqual(self.captures,1)
 def test_small_variation_uses_fixed_median_and_saves(self):
  initial = iter((4750, 4900, 5050))
  self.w.presence_grams = lambda: next(initial, self.weight)
  def photo(settings, path):
   self.photo(settings, path)
   self.weight = 5200
  self.w.capture_photo = photo
  with patch('offline_weighing.subprocess.run', side_effect=self.enqueue), patch('offline_weighing.time.sleep'):
   self.assertEqual(self.record(), 4900)
  self.assertEqual((self.enqueues, self.captures), (1, 1))

 def test_nearby_weight_over_maximum_is_rejected(self):
  self.identity['max_weight_g'] = 4900
  def photo(settings, path):
   self.photo(settings, path)
   self.weight = 4901
  self.w.capture_photo = photo
  with patch('offline_weighing.time.sleep'):
   with self.assertRaisesRegex(ValueError, 'outside permitted range'):
    self.record()
  self.assertFalse(self.w.database.exists())

 def test_below_threshold_never_captures(self):
  self.weight=1000
  with self.assertRaises(ValueError):self.record()
  self.assertEqual(self.captures,0);self.assertFalse(self.w.database.exists())
 def test_removed_during_capture_is_not_saved_even_if_replaced(self):
  observed=threading.Event()
  def read():
   if self.weight==0:observed.set()
   return self.weight
  def photo(settings,path):
   self.weight=0
   self.assertTrue(observed.wait(2))
   self.weight=4900;self.photo(settings,path)
  self.w.presence_grams=read;self.w.capture_photo=photo
  with patch('offline_weighing.time.sleep'):
   with self.assertRaises(ValueError):self.record()
  self.assertFalse(self.w.database.exists())
 def test_changed_after_capture_is_not_saved(self):
  def photo(settings,path):self.photo(settings,path);self.weight=5201
  self.w.capture_photo=photo
  with patch('offline_weighing.time.sleep'):
   with self.assertRaises(ValueError):self.record()
  self.assertFalse(self.w.database.exists())
 def test_second_process_cannot_start_overlapping_cycle(self):
  other=Weighing(self.root,self.root/'data',self.root)
  with self.w.cycle.locked():
   with self.assertRaises(BlockingIOError):other.record(self.identity,'online','now',lambda:False)
 def test_corrupt_prepared_image_blocks_reset(self):
  with patch('offline_weighing.subprocess.run',side_effect=subprocess.TimeoutExpired(['enqueue'],10)),patch('offline_weighing.time.sleep'):
   with self.assertRaises(CycleNeedsRecovery):self.record()
  self.w.cycle.photo.write_bytes(b'corrupt')
  with self.assertRaises(CycleNeedsRecovery):self.w.finish_unloaded_cycle()
  self.assertEqual(self.w.cycle.read()['state'],'prepared')
 def test_failed_journal_write_never_enqueues(self):
  with patch.object(self.w.cycle,'atomic',side_effect=OSError('disk full')),patch('offline_weighing.subprocess.run') as run:
   with self.assertRaises(OSError):self.record()
   run.assert_not_called()

if __name__=='__main__':unittest.main()
