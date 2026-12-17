import sys, unittest, tempfile, io, ast
from unittest.mock import patch
from contextlib import redirect_stdout
from pathlib import Path
import tmdb_prepare as m

def info(state='stoppedDL', path='/old'):
    return {'state': state, 'save_path': path}

class Tests(unittest.TestCase):
    def setUp(self):
        self.sleep = patch.object(m.time, 'sleep').start()
        self.clock = patch.object(m.time, 'monotonic', side_effect=range(10000)).start()
        patch.object(m, 'qb_torrent_files', return_value=[]).start()
        self.addCleanup(patch.stopall)

    def test_stop_waits_for_three_stable_reads(self):
        states = [info('downloading'), info(), info('moving'), info(), info(), info()]
        with patch.object(m, 'get_torrent_by_hash', side_effect=states) as get:
            m.wait_torrent_stopped('hash')
            self.assertEqual(get.call_count, 6)

    def test_qb4_and_qb5(self):
        for state in ['pausedDL', 'pausedUP', 'stoppedDL', 'stoppedUP']:
            with self.subTest(state=state), patch.object(m, 'get_torrent_by_hash', return_value=info(state)):
                self.assertEqual(m.wait_torrent_stopped('hash')['state'], state)

    def test_move_requires_path_and_stopped(self):
        states = [info(), info('moving', '/new'), info(path='/new'), info(path='/new'), info(path='/new')]
        with patch.object(m, 'get_torrent_by_hash', side_effect=states) as get:
            m.wait_torrent_stopped('hash', '/new/')
            self.assertEqual(get.call_count, 5)

    def test_error_and_removed(self):
        for state in [info('error'), info('missingFiles'), None]:
            with self.subTest(state=state), patch.object(m, 'get_torrent_by_hash', return_value=state):
                with self.assertRaises(RuntimeError):
                    m.wait_torrent_stopped('hash')

    def test_timeout(self):
        with patch.object(m, 'QB_STATE_TIMEOUT', 4), patch.object(m, 'get_torrent_by_hash', return_value=info('moving')):
            with self.assertRaisesRegex(RuntimeError, 'scaduta'):
                m.wait_torrent_stopped('hash', '/new')

    def test_pause_api_compatibility_and_order(self):
        for ver, method in [('v4.6.7', 'pause'), ('v5.2.3', 'stop')]:
            events = []
            with patch.object(m, 'qb_post', side_effect=lambda p,d: events.append(p)), patch.object(m, 'wait_torrent_stopped', side_effect=lambda h: events.append('confirmed')):
                m.qb_pause('hash', ver)
            self.assertEqual(events, ['/api/v2/torrents/' + method, 'confirmed'])

    def test_move_order(self):
        with tempfile.TemporaryDirectory() as dest:
            events = []
            def wait(h, expected_path=None):
                events.append(('wait', expected_path))
                return info(path='/old')
            with patch.object(m, 'wait_torrent_stopped', side_effect=wait), patch.object(m, 'qb_post', side_effect=lambda p,d: events.append((p, d))), patch.object(m, 'qb_start', side_effect=lambda h,v: events.append(('start', h))):
                self.assertTrue(m.relocate_torrent('hash', dest, '5.0'))
            self.assertEqual([x[0] for x in events], ['wait', '/api/v2/torrents/setLocation', 'wait', 'start'])
            self.assertEqual(events[2], ('wait', dest))

    def test_same_path_no_move(self):
        with tempfile.TemporaryDirectory() as dest, patch.object(m, 'wait_torrent_stopped', return_value=info(path=dest)), patch.object(m, 'qb_post') as post, patch.object(m, 'qb_start') as start:
            self.assertTrue(m.relocate_torrent('hash', dest, '5.0'))
            post.assert_not_called()
            start.assert_called_once()

    def test_failed_move_never_starts(self):
        with tempfile.TemporaryDirectory() as dest, patch.object(m, 'wait_torrent_stopped', side_effect=[info(), RuntimeError('timeout')]), patch.object(m, 'qb_post'), patch.object(m, 'qb_start') as start, redirect_stdout(io.StringIO()):
            self.assertFalse(m.relocate_torrent('hash', dest, '5.0'))
            start.assert_not_called()

    def test_api_error_never_starts(self):
        with tempfile.TemporaryDirectory() as dest, patch.object(m, 'wait_torrent_stopped', return_value=info()), patch.object(m, 'qb_post', side_effect=m.urllib.error.HTTPError('url',409,'Conflict',{},None)), patch.object(m, 'qb_start') as start, redirect_stdout(io.StringIO()):
            self.assertFalse(m.relocate_torrent('hash', dest, '5.0'))
            start.assert_not_called()

    def test_no_start_requested(self):
        with tempfile.TemporaryDirectory() as dest, patch.object(m, 'wait_torrent_stopped', return_value=info()), patch.object(m, 'qb_post'), patch.object(m, 'qb_start') as start:
            self.assertTrue(m.relocate_torrent('hash', dest, '5.0', False))
            start.assert_not_called()

    def test_python38_syntax(self):
        ast.parse(Path(m.__file__).read_text(), feature_version=(3,8))

if __name__ == '__main__':
    unittest.main()
