import importlib.util
import pathlib
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

TOOLS = pathlib.Path(__file__).resolve().parents[1] / 'real-room-verification' / 'tools'
if not TOOLS.exists():
    TOOLS = pathlib.Path(__file__).resolve().parents[1] / 'tools'
spec = importlib.util.spec_from_file_location('record_room', TOOLS / 'record_room.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

class RecorderTests(unittest.TestCase):
    def test_private_unique_takes(self):
        with tempfile.TemporaryDirectory() as root:
            a, b = m.new_take(pathlib.Path(root)), m.new_take(pathlib.Path(root))
            self.assertNotEqual(a, b)
            self.assertEqual(a.stat().st_mode & 0o777, 0o700)
            (a / 'marker').write_text('keep')
            self.assertEqual((a / 'marker').read_text(), 'keep')

    def test_exact_pairing_reports_unmatched_and_duplicates(self):
        r = m.pairing_report([10, 20, 20, 30], [10, 20, 40])
        self.assertEqual(r['exact_pairs'], 1)
        self.assertEqual(r['unpaired_rgb'], 3)
        self.assertEqual(r['unpaired_depth'], 2)
        self.assertEqual(r['duplicate_rgb_stamps'], 1)

    def test_gap_estimate_does_not_claim_actual_sensor_loss(self):
        r = m.timing_report([0, 33333333, 100000000], 30)
        self.assertEqual(r['estimated_missing_intervals'], 1)
        self.assertEqual(r['non_increasing_stamps'], 0)
        self.assertEqual(m.timing_report([4, 4, 3], 30)['non_increasing_stamps'], 2)

    def test_guard_rejects_pid_reuse(self):
        self.assertFalse(m.same_process({'pid': 1, 'process_start': 'impossible'}))

    def test_humble_bag_command_uses_positional_topics(self):
        command = m.bag_command(pathlib.Path('/tmp/take'), pathlib.Path('/tmp/qos'), ['/tf'])
        self.assertNotIn('--topics', command)
        self.assertEqual(command[-1], '/tf')

    def test_topic_contract(self):
        topics = m.record_topics('/camera/camera/')
        self.assertIn('/tf', topics)
        self.assertIn('/tf_static', topics)
        self.assertIn('/camera/camera/aligned_depth_to_color/camera_info', topics)
        self.assertNotIn('/camera/camera/depth/image_rect_raw', topics)


    def test_export_finishes_before_ready_is_reported(self):
        with tempfile.TemporaryDirectory() as root:
            take = m.new_take(pathlib.Path(root))
            args = SimpleNamespace(namespace='/camera/camera', fps=30, seconds=1, export=True)
            topics = m.record_topics(args.namespace)
            class Child:
                pid = 123
                def poll(self): return 0
                def wait(self, **kwargs): return 0
            def spawn(*args, **kwargs):
                (take/'bag').mkdir()
                (take/'bag'/'capture_0.db3').touch()
                child = Child()
                child.calls = 0
                def poll():
                    child.calls += 1
                    return None if child.calls <= 2 else 0
                child.poll = poll
                return child
            def export(*args):
                state = m.json.loads((take/'take.json').read_text())
                self.assertEqual(state['status'], 'exporting')
            with patch.object(m.subprocess, 'check_output', return_value='\n'.join(topics)), \
                 patch.object(m.subprocess, 'Popen', side_effect=spawn), \
                 patch.object(m, 'verify', return_value={'ok': True}), \
                 patch.object(m, 'export_video', side_effect=export), \
                 patch.object(m.signal, 'signal'):
                m.record(take, args)
            self.assertEqual(m.json.loads((take/'take.json').read_text())['status'], 'ready')

    def test_verifier_rejects_incomplete_bag(self):
        with tempfile.TemporaryDirectory() as root:
            with patch.object(m, 'bag_messages', return_value=iter([])):
                result = m.verify(pathlib.Path(root), '/camera/camera', 30)
            self.assertFalse(result['ok'])
            self.assertIn('Missing recorded topic: /tf_static', result['errors'])

if __name__ == '__main__': unittest.main()
