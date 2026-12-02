import errno
import json
import os
import ssl
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from openai import OpenAI

from arcgen import llm, pipeline, reconnect
from arcgen.agent_turns import TurnRunner
from arcgen.hooks import Context, Hooks


class NetworkTests(unittest.TestCase):
    def test_classify_connection_failures_and_sanitize_probe(self):
        with patch.dict(os.environ, OPENAI_BASE_URL='https://example.invalid/model?private=1'), \
                patch.object(reconnect, 'build_opener') as opener:
            probe = opener.return_value.open
            for failure, expected in [
                (URLError(OSError(errno.ENETUNREACH, 'network down')), False),
                (URLError(ssl.SSLError('certificate')), True),
                (HTTPError('fixture', 401, 'unauthorized', {}, None), True),
            ]:
                probe.side_effect = failure
                self.assertEqual(reconnect.gateway_reachable(), expected)
            request = probe.call_args.args[0]
            self.assertEqual((request.full_url, request.method, request.data, request.header_items()),
                ('https://example.invalid/', 'HEAD', None, []))

    def test_writers_share_one_outage_and_deadline_excludes_it_once(self):
        gate = reconnect.NetworkWait()
        waiting, online = threading.Event(), threading.Event()
        with patch.dict(os.environ, ARC_WAIT_FOR_NETWORK='1'), patch.object(llm, 'network', gate), \
                patch.object(reconnect, 'POLL_SECONDS', 0), patch.object(reconnect, 'gateway_reachable') as probe, \
                patch.object(reconnect.time, 'monotonic', return_value=200) as clock, \
                patch.object(pipeline, '_START', 100), ThreadPoolExecutor(max_workers=3) as pool:
            def connectivity():
                if probe.call_count == 1:
                    return False
                waiting.set()
                return online.wait(3)
            probe.side_effect = connectivity
            generation = gate.before_request()
            first = pool.submit(gate.recovered, generation)
            try:
                self.assertTrue(waiting.wait(2))
                second = pool.submit(gate.recovered, generation)
                third = pool.submit(gate.before_request)
                clock.return_value = 20000
                self.assertEqual(pipeline.remaining(), pipeline.DEADLINE_SECONDS - 100)
            finally:
                online.set()
            self.assertTrue(first.result())
            self.assertTrue(second.result())
            self.assertEqual(third.result(), 1)
            self.assertEqual(probe.call_count, 2)
            self.assertEqual(gate.seconds(), 19800)
            clock.return_value += 10
            self.assertEqual(pipeline.remaining(), pipeline.DEADLINE_SECONDS - 110)

    def test_platform_default_does_not_probe(self):
        gate = reconnect.NetworkWait()
        with patch.dict(os.environ, ARC_WAIT_FOR_NETWORK='0'), patch.object(reconnect, 'gateway_reachable') as probe:
            self.assertFalse(gate.recovered(gate.before_request()))
            probe.assert_not_called()

    def test_repeated_disconnect_during_same_request_returns_partial_with_a_bound(self):
        with patch.object(llm, 'client') as client, patch.object(llm, 'network') as gate:
            gate.recovered.return_value = True
            create = client.return_value.chat.completions.create
            create.side_effect = llm.StreamInterrupted('connection dropped', 'complete text prefix')
            with self.assertRaises(llm.CapacityError) as failure:
                llm._complete([], 'build:fixture')
            self.assertEqual(failure.exception.partial, 'complete text prefix')
            self.assertEqual(create.call_count, 1 + llm.MAX_RECONNECT_REPLAYS)

    @unittest.skipUnless(os.getenv('ARC_LOOPBACK_TESTS') == '1', 'requires a local listening socket')
    def test_real_sdk_resumes_interrupted_tool_turn(self):
        requests, heads = [], []
        paused = threading.Event()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_HEAD(self):
                heads.append((self.path, self.headers.get('Authorization')))
                self.send_error(405)

            def do_POST(self):
                requests.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                first = len(requests) == 1
                if first:
                    self.server.server_close()  # Refuse new connections before interrupting the stream.
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.end_headers()
                function = dict(name='remember', arguments='{"note":"unfinished' if first else '{"note":"saved"}')
                delta = dict(role='assistant', tool_calls=[dict(id='write', index=0, type='function', function=function)])
                frame = dict(id='fixture', model='fixture', created=1, object='chat.completion.chunk',
                    choices=[dict(index=0, delta=delta, finish_reason=None if first else 'tool_calls')])
                self.wfile.write(('data: ' + json.dumps(frame) + '\n\n').encode())

        first = HTTPServer(('127.0.0.1', 0), Handler)
        address = first.server_address
        def serve():
            with first:
                first.timeout = 5
                first.handle_request()
            if not paused.wait(5):
                return
            with HTTPServer(address, Handler) as again:
                again.timeout = 5
                again.handle_request()  # Unauthenticated readiness probe
                again.handle_request()  # The original model turn

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{address[1]}/v1'
        def notify(message):
            if 'Holding the current requests' in message:
                paused.set()
        gate = reconnect.NetworkWait()
        with patch.dict(os.environ, OPENAI_BASE_URL=base, ARC_WAIT_FOR_NETWORK='1', no_proxy='127.0.0.1'), \
                OpenAI(api_key='fixture', base_url=base, max_retries=0, timeout=3) as client, \
                patch.object(llm, 'client', return_value=client), patch.object(llm, 'network', gate), \
                patch.object(reconnect, 'POLL_SECONDS', .1), patch.object(reconnect.log, 'info', side_effect=notify), \
                patch.dict(llm._stream, {llm.MODEL: True}), patch.object(llm, 'USAGE', llm.Usage()):
            messages = [dict(role='user', content='remember the previous observation')]
            state = Mock(serial=0, revision=0)
            state.dispatch.return_value = 'saved'
            runner = TurnRunner(state, building=True, hooks=Hooks([], Context(state, 'build')))
            # Fail promptly if a regression prevents recovery.
            reachable = reconnect.gateway_reachable
            probes = 0
            def limited_probe():
                nonlocal probes
                probes += 1
                self.assertLess(probes, 30)
                return reachable()
            with patch.object(reconnect, 'gateway_reachable', side_effect=limited_probe):
                choice = llm._complete(messages, 'build:fixture', False, tools=[{'type':'function',
                    'function':{'name':'remember', 'parameters':{'type':'object'}}}])
                runner.apply(choice, messages, True, 1)
            state.dispatch.assert_called_once_with('remember', {'note':'saved'})
            self.assertEqual(llm.usage_summary()['failed'], 1)
        thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(gate.recoveries, 1)
        self.assertEqual(heads, [('/', None)])
        self.assertEqual(len(requests), 2)
        self.assertEqual(*requests)
