"""Fault injection at the local commit boundary and physical-load checks; no live hardware."""
from pathlib import Path
from contextlib import closing
import errno,sys,tempfile,unittest,json,sqlite3,subprocess,threading
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'deploy/k1mini'))
from offline_weighing import Weighing, WeightValidationError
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
 def assert_fault(self,code,stage):
  with patch('offline_weighing.time.sleep'),patch('offline_weighing.subprocess.run') as enqueue:
   with self.assertRaises(WeightValidationError) as caught:self.record()
   self.assertEqual((caught.exception.code,caught.exception.stage),(code,stage))
   enqueue.assert_not_called()
  self.assertFalse(self.w.database.exists())
  self.assertEqual(self.w.cycle.read()['state'],'active')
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
  self.weight = 4901
  self.assert_fault('over_limit','stabilize')
  self.assertEqual(self.captures,0)
  owner=threading.current_thread()
  self.weight=4900
  def read():return self.weight if threading.current_thread() is owner else 4900
  def photo(settings,path):self.photo(settings,path);self.weight=4901
  self.w.presence_grams=read;self.w.capture_photo=photo
  self.assert_fault('over_limit','after_capture')

 def test_below_threshold_never_captures(self):
  for grams in (999,1000):
   self.weight=grams
   with self.subTest(grams=grams):self.assert_fault('load_missing','stabilize')
  self.assertEqual(self.captures,0)
 def test_unstable_weight_times_out_at_25_seconds(self):
  with patch('offline_weighing.time.monotonic',side_effect=[0,0,0.25,0.5,24.99,25]), \
       patch.object(self.w,'presence_grams',side_effect=[4900,5201,4900,5201]) as read:
   self.assert_fault('unstable','stabilize')
   self.assertEqual(read.call_count,4)
  self.assertEqual(self.captures,0)
 def test_scale_read_failure_does_not_start_capture(self):
  with patch.object(self.w,'presence_grams',side_effect=subprocess.TimeoutExpired(['serial-probe'],4)):
   self.assert_fault('scale_read','stabilize')
  self.assertEqual(self.captures,0)
 def test_changed_before_capture_is_not_saved(self):
  with patch.object(self.w,'presence_grams',side_effect=[4900,4900,4900,4599]):
   self.assert_fault('weight_changed','before_capture')
  self.assertEqual(self.captures,0)
 def test_removed_during_capture_is_not_saved_even_if_replaced(self):
  observed=threading.Event()
  def read():
   reading=self.weight
   if reading==0:observed.set()
   return reading
  def photo(settings,path):
   self.weight=0
   self.assertTrue(observed.wait(2))
   self.weight=4900;self.photo(settings,path)
  self.w.presence_grams=read;self.w.capture_photo=photo
  self.assert_fault('load_missing','during_capture')
 def test_changed_during_capture_is_not_saved(self):
  owner=threading.current_thread()
  observed=threading.Event()
  def read():
   if threading.current_thread() is owner:return 4900
   observed.set()
   return 5201
  def photo(settings,path):
   self.assertTrue(observed.wait(2))
   self.photo(settings,path)
  self.w.presence_grams=read;self.w.capture_photo=photo
  self.assert_fault('weight_changed','during_capture')
 def test_changed_after_capture_is_not_saved(self):
  owner=threading.current_thread()
  def read():return self.weight if threading.current_thread() is owner else 4900
  def photo(settings,path):self.photo(settings,path);self.weight=5201
  self.w.presence_grams=read;self.w.capture_photo=photo
  self.assert_fault('weight_changed','after_capture')
 def test_capture_failures_have_specific_codes(self):
  for failure,code in ((OSError('camera unavailable'),'capture_failed'),
                       (subprocess.TimeoutExpired(['capture'],65),'capture_timeout')):
   with self.subTest(code=code),patch.object(self.w,'capture_photo',side_effect=failure):
    self.assert_fault(code,'capture')
 def test_invalid_or_missing_photo_is_not_saved(self):
  for image in (b'not a jpeg',None):
   with self.subTest(image=image):
    def photo(settings,path):
     if image is not None:path.write_bytes(image)
    self.w.capture_photo=photo
    self.assert_fault('invalid_photo','capture_image')
 def test_photo_disk_full_is_not_reported_as_camera_failure(self):
  error=OSError(errno.ENOSPC,'disk full')
  with patch.object(self.w,'capture_photo',side_effect=error),patch('offline_weighing.time.sleep'):
   with self.assertRaises(OSError) as caught:self.record()
   self.assertEqual(caught.exception.errno,errno.ENOSPC)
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
