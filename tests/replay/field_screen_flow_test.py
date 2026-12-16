"""Exercise actual GTK controller methods without display or hardware access."""
import ast
from pathlib import Path
import subprocess
import sys
import types
import unittest
from unittest.mock import Mock
import urllib.error

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'deploy/k1mini'))
from offline_weighing import CardPending, CardQueued, is_card_scan, WeightValidationError, normalize_qr_scan, timestamp
from cycle_journal import CycleNeedsRecovery

module = ast.parse((ROOT / 'deploy/k1mini/field-screen.py').read_text())
controller = next(n for n in module.body if isinstance(n, ast.ClassDef))
callbacks = []
def later(delay, callback, *args):
    callbacks.append((callback, args))
    return 1
class ImmediateThread:
    def __init__(self, target, args=(), **kwargs): self.target,self.args=target,args
    def start(self): self.target(*self.args)

namespace = dict(threading=types.SimpleNamespace(Thread=ImmediateThread), CycleNeedsRecovery=CycleNeedsRecovery, Gtk=types.SimpleNamespace(Window=object),
                 GLib=types.SimpleNamespace(idle_add=lambda f,*a: f(*a), timeout_add=later),
                 WeightValidationError=WeightValidationError,
                 CardPending=CardPending, CardQueued=CardQueued, is_card_scan=is_card_scan,
                 normalize_qr_scan=normalize_qr_scan, timestamp=timestamp,
                 urllib=urllib, subprocess=subprocess, sys=sys, Path=Path)
exec(compile(ast.Module(body=[controller], type_ignores=[]), '<controller>', 'exec'), namespace)
Screen = namespace['FieldScreen']

class FlowTest(unittest.TestCase):
    def setUp(self):
        callbacks.clear()
        self.s = object.__new__(Screen)
        self.s.scan_generation = 1
        self.s.stage = 'checking'
        self.s.english = True
        self.s.person = ''
        self.s.reading = ''
        self.s.has_load = True
        self.s.empty_samples = self.s.loaded_samples = 0
        self.s.cycle_needs_clear = False
        self.s.scan_buffer = ''
        self.s.presence_pending = False
        self.s.poll_presence = Mock()
        self.s.current_event_id = None
        self.s.weight = Mock()
        self.s.prompt = Mock()
        self.s.weighing = Mock()
        self.s.weighing.verify.return_value = ({'person':'Test'}, 'online')
        self.s.weighing.record.return_value = 72800
        self.s.weighing.last_event_id = 'this-event'
        self.s.background_sync = Mock()

    def test_network_checkmark_requires_online(self):
        self.s.network_label = Mock()
        for state, expected in [('online', 'WIFI ✓'), ('local', 'WIFI ×'), ('portal', 'WIFI ×'), ('unknown', 'WIFI ?')]:
            self.s.finish_network(state, 'WIFI')
            self.s.network_label.set_text.assert_called_with(expected)

    def test_inserted_cellular_status_overrides_wifi_badge(self):
        self.s.network_label = Mock()
        self.s.finish_network('online', 'WIFI', 'offline')
        self.s.network_label.set_text.assert_called_with('4G ×')
        self.s.network_label.set_tooltip_text.assert_called_with('4G: offline; system uplink: WIFI')
        self.assertEqual(self.s.network_state, 'online')
        self.s.finish_network('online', 'WIFI', 'online')
        self.s.network_label.set_text.assert_called_with('4G ✓')
        self.s.finish_network('online', 'WIFI')
        self.s.network_label.set_text.assert_called_with('WIFI ✓')

    def test_language_changes_prompt_not_workflow(self):
        self.s.instruction = 'ACCESS DENIED\nSCAN AGAIN'
        self.s.english = False
        self.assertEqual(self.s.localized_instruction(), '身份无效\n请重新扫码')
        self.assertEqual(self.s.instruction, 'ACCESS DENIED\nSCAN AGAIN')
        self.s.english = True
        self.assertEqual(self.s.localized_instruction(), self.s.instruction)

    def test_unknown_card_with_or_without_load_never_weighs(self):
        for loaded, error, message in [(False, CardPending, 'PENDING APPROVAL'),
                                       (True, CardQueued, 'OFFLINE / QUEUED')]:
            self.s.has_load = loaded
            self.s.stage = 'ready' if loaded else 'idle'
            self.s.scan_buffer = '00123'
            self.s.weighing.verify_card.side_effect = error
            self.s.submit_scan()
            self.assertEqual(self.s.instruction, message)
        self.s.weighing.record.assert_not_called()
        self.s.weighing.verify.assert_not_called()

    def test_authorized_card_requires_load_and_records_once(self):
        self.s.weighing.verify_card.return_value = ({"person":"Tester","kind":"card"}, "offline")
        for loaded in (False, True):
            self.s.has_load = loaded
            self.s.stage = 'ready' if loaded else 'idle'
            self.s.scan_buffer = '000123'
            self.s.submit_scan()
            if not loaded:
                self.s.weighing.record.assert_not_called()
        self.s.weighing.record.assert_called_once()
        self.s.weighing.verify_card.assert_called_with('000123')
        self.assertEqual(self.s.instruction, 'SUCCESS')

    def test_invalid_never_reads_scale_or_captures(self):
        self.s.verify_scan('bad\x00', 1)
        self.s.weighing.verify.assert_not_called()
        self.s.weighing.record.assert_not_called()
        self.assertEqual((self.s.stage,self.s.instruction), ('invalid','ACCESS DENIED\nSCAN AGAIN'))

    def test_rejected_or_failed_identity_never_records(self):
        for error in (urllib.error.HTTPError('',403,'',{},None), OSError('offline')):
            with self.subTest(error=error):
                self.s.weighing.verify.side_effect = error
                self.s.verify_scan('A'*43,1)
                self.s.weighing.record.assert_not_called()
                self.assertEqual(self.s.instruction,'ACCESS DENIED\nSCAN AGAIN')

    def test_cancelled_verification_never_records(self):
        self.s.verify_scan('A'*43,0)
        self.s.weighing.record.assert_not_called()

    def test_duplicate_burst_success_means_local_save(self):
        def record(*args):
            self.assertEqual(self.s.stage,'weighing')
            self.assertEqual(self.s.reading,'')
            self.assertEqual(len(args),4)  # No live-weight callback before local save.
            return 72800
        self.s.weighing.record.side_effect=record
        self.s.verify_scan('A'*43*5,1)
        self.s.weighing.verify.assert_called_once_with('A'*43)
        self.s.weighing.record.assert_called_once()
        self.assertEqual((self.s.stage,self.s.instruction,self.s.reading), ('success','SUCCESS','72.8'))
        self.s.background_sync.assert_called_once()
        self.assertEqual(len(callbacks),1)
        callback,args=callbacks.pop(); callback(*args)
        self.assertEqual((self.s.instruction,self.s.reading),("REMOVE BIN","72.8"))

    def test_upload_and_refresh_failures_do_not_undo_local_success(self):
        self.s.stage='success'
        self.s.display('72.8','SUCCESS')
        self.s.sync_pending=True
        self.s.weighing.sync.side_effect=OSError('offline')
        self.s.weighing.refresh.side_effect=OSError('offline')
        self.s.sync_weighing()
        self.s.weighing.sync.assert_called_once()
        self.s.weighing.refresh.assert_called_once()
        self.assertEqual((self.s.instruction,self.s.reading),('SUCCESS','72.8'))
        self.assertFalse(self.s.sync_pending)

    def test_local_save_failure_never_displays_weight(self):
        self.s.weighing.record.side_effect=subprocess.CalledProcessError(1,['aiscale-edge','enqueue'])
        self.s.verify_scan('A'*43,1)
        self.assertEqual((self.s.instruction,self.s.reading),('ERROR',''))
        self.s.background_sync.assert_not_called()

    def test_capture_failure_does_not_show_done_or_upload(self):
        self.s.weighing.record.side_effect=OSError('camera down')
        self.s.verify_scan('A'*43,1)
        self.assertEqual(self.s.instruction,'ERROR')
        self.s.background_sync.assert_not_called()
        self.assertEqual(len(callbacks),1)

    def test_empty_scale_and_loaded_scale(self):
        self.s.stage='idle'
        self.s.presence_finished(1,0)
        self.assertEqual(self.s.instruction,'PLACE BIN')
        for _ in range(3): self.s.presence_finished(1,72800)
        self.assertEqual(self.s.instruction,'SCAN OR TAP CARD')
        self.assertEqual(self.s.reading,'')
        self.s.presence_finished(1,0)
        self.assertEqual(self.s.instruction,'PLACE BIN')
        self.s.weighing.record.assert_not_called()

    def test_bin_threshold_is_strictly_above_one_kg(self):
        self.s.stage='idle'
        for grams in (0,800,1000):
            self.s.presence_finished(1,grams)
            self.assertEqual(self.s.instruction,'PLACE BIN')
            self.assertFalse(self.s.has_load)
        for _ in range(3): self.s.presence_finished(1,1001)
        self.assertEqual(self.s.instruction,'SCAN OR TAP CARD')
        self.assertTrue(self.s.has_load)

    def test_three_second_failure_recovers_without_recording(self):
        self.s.weighing_failed(1,'INVALID')
        callback,args=callbacks.pop()
        callback(*args)
        self.assertEqual(self.s.instruction,'SCAN OR TAP CARD')
        self.s.weighing.record.assert_not_called()
        self.s.stage='checking'
        self.s.retry_ready(1)
        self.assertEqual(self.s.stage,'checking')

    def test_stale_presence_cannot_change_weighing(self):
        self.s.stage='weighing'
        self.s.presence_finished(1,0)
        self.assertEqual(self.s.stage,'weighing')

    def test_success_resets_only_at_or_below_one_kg(self):
        self.s.stage='success'
        self.s.cycle_needs_clear=True
        self.s.reset=Mock()
        self.s.presence_finished(1,1001)
        self.s.reset.assert_not_called()
        self.s.presence_finished(1,None)
        self.s.reset.assert_not_called()
        self.s.presence_finished(1,1000)
        self.s.reset.assert_not_called()
        self.s.presence_finished(1,None)
        for _ in range(3): self.s.presence_finished(1,1000)
        self.s.reset.assert_called_once()

    def test_ready_and_checking_never_render_weight(self):
        # Even an accidentally retained reading cannot bypass the rendering gate.
        class Widget:
            def get_allocated_width(self): return 1024
            def get_allocated_height(self): return 600
        for stage in ('ready','checking','weighing','invalid'):
            self.s.stage=stage
            self.s.reading='72.8'
            self.s.instruction='SCAN OR TAP CARD' if stage=='ready' else 'VERIFYING' if stage=='checking' else 'INVALID'
            values=[]
            widget=Widget()
            def layout(value):
                values.append(value)
                raise StopIteration
            widget.create_pango_layout=layout
            with self.assertRaises(StopIteration):
                self.s.draw_weight(widget,Mock())
            self.assertEqual(values,[self.s.instruction])

    def test_restart_while_loaded_blocks_scan_until_confirmed_empty(self):
        self.s.stage='recovering'; self.s.cycle_needs_clear=True
        self.s.display('', 'REMOVE BIN')
        for _ in range(4): self.s.presence_finished(1,4900)
        self.s.scan_buffer='A'*43
        self.s.submit_scan()
        self.s.weighing.verify.assert_not_called()
        self.s.scan_buffer=''
        for _ in range(3): self.s.presence_finished(1,0)
        self.s.weighing.finish_unloaded_cycle.assert_called_once()
        self.assertEqual(self.s.stage,'idle')

    def test_pending_save_failure_blocks_next_round(self):
        self.s.stage='recovering'; self.s.cycle_needs_clear=True
        self.s.weighing.finish_unloaded_cycle.side_effect=OSError('disk full')
        for _ in range(3): self.s.presence_finished(1,0)
        self.assertEqual((self.s.stage,self.s.instruction),('recovering','SAVE ERROR'))
        self.assertTrue(self.s.cycle_needs_clear)

    def test_unknown_commit_cannot_enter_normal_retry(self):
        self.s.weighing.record.side_effect=CycleNeedsRecovery('unknown')
        self.s.verify_scan('A'*43,1)
        self.assertEqual((self.s.stage,self.s.instruction),('recovering','SAVE ERROR'))
        self.s.retry_ready(1)
        self.assertEqual(self.s.stage,'recovering')

    def test_old_remove_prompt_cannot_override_next_round(self):
        self.s.stage='idle'
        self.s.scan_generation=2
        self.s.display('','PLACE BIN')
        self.s.prompt_remove_bin(1)
        self.assertEqual(self.s.instruction,'PLACE BIN')

if __name__=='__main__': unittest.main()
