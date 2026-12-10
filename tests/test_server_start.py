"""Startup diagnostics distinguish process, transport and HTTP failures."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from arcgen import checks


class ServerStartTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.server = checks.Server(Path(temporary.name))

    def launch(self, health=(200, 'ok'), *, port=True, polls=None):
        now = [0.0]
        process = Mock()
        process.poll = Mock(return_value=None, side_effect=polls)

        def spawn(*args, **kwargs):
            if port:
                kwargs['stdout'].write('Application listening at http://localhost:54321\n')
                kwargs['stdout'].flush()
            return process

        with patch.object(checks.subprocess, 'Popen', side_effect=spawn), \
                patch.object(checks, '_get', return_value=health) as get, \
                patch.object(checks.time, 'monotonic', side_effect=lambda: now[0]), \
                patch.object(checks.time, 'sleep', side_effect=lambda duration: now.__setitem__(0, now[0] + duration)):
            okay = self.server.start(timeout=.2)
        return okay, get.call_args_list

    def test_non_200_response_reports_status_without_response_body(self):
        okay, requests = self.launch((503, 'private HTTP response must not enter diagnostics'))
        self.assertFalse(okay)
        observed = self.server.start_failure
        self.assertEqual((observed['reason'], observed['port'], observed['last_health_status']),
                         ('health_timeout', 54321, 503))
        self.assertIsNone(observed['exit_code'])
        self.assertEqual(observed['health_attempts'], len(requests))
        self.assertGreater(len(requests), 0)
        self.assertTrue(all(call.args[0] == 'http://127.0.0.1:54321/api/health' for call in requests))
        self.assertNotIn('private HTTP', self.server.log_tail())
        self.assertIn('Startup observation:', self.server.log_tail())
        self.assertIn('Application listening', self.server.log_tail())

    def test_transport_error_is_bounded_and_credentials_are_scrubbed(self):
        key = 'sk-' + 'a' * 40
        okay, _ = self.launch((0, 'Connection refused ' + key + ' x' * 300))
        self.assertFalse(okay)
        observed = self.server.start_failure
        self.assertEqual(observed['last_health_status'], 0)
        self.assertIn('Connection refused', observed['last_transport_error'])
        self.assertNotIn(key, self.server.log_tail())
        self.assertLessEqual(len(observed['last_transport_error']), 240)
        self.assertLessEqual(len(self.server.log_tail(80)), 80)
        self.assertEqual(self.server.log_tail(0), '')

    def test_absent_port_and_exited_process_are_not_labelled_http_failures(self):
        okay, requests = self.launch(port=False)
        self.assertFalse(okay)
        self.assertEqual(requests, [])
        self.assertEqual(self.server.start_failure['reason'], 'port_not_reported')
        self.assertIsNone(self.server.start_failure['port'])
        self.assertIsNone(self.server.start_failure['last_health_status'])
        okay, requests = self.launch(polls=[7])
        self.assertFalse(okay)
        self.assertEqual(requests, [])
        self.assertEqual(self.server.start_failure['reason'], 'process_exited')
        self.assertEqual(self.server.start_failure['exit_code'], 7)

    def test_successful_health_response_cannot_hide_immediate_process_exit(self):
        okay, requests = self.launch(polls=[None, 0])
        self.assertFalse(okay)
        self.assertEqual(len(requests), 1)
        self.assertEqual(self.server.start_failure['reason'], 'process_exited_after_health')
        self.assertEqual(self.server.start_failure['exit_code'], 0)
        self.assertEqual(self.server.start_failure['last_health_status'], 200)

    def test_successful_restart_clears_prior_failure_and_leaves_stdout_unchanged(self):
        self.assertFalse(self.launch((503, 'not ready'))[0])
        self.assertTrue(self.launch()[0])
        self.assertIsNone(self.server.start_failure)
        self.assertEqual(self.server.log_tail(), self.server.log_path.read_text())


if __name__ == '__main__':
    unittest.main()
