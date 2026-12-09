"""Request admission with a fake provider and real retry/control flow."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from arcgen import agent, llm, request_window


def reply(text):
    return SimpleNamespace(usage=None, choices=[SimpleNamespace(finish_reason='stop',
        message=SimpleNamespace(content=text))])


class RequestWindowTest(unittest.TestCase):
    def setUp(self):
        self.left = 100
        self.create = Mock(return_value=reply('complete'))
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=self.create)))
        self.gate = Mock()
        self.gate.recovered.return_value = False
        for target in (patch.object(llm, 'client', return_value=client), patch.object(llm, 'RATE'),
                patch.object(llm, 'network', self.gate), patch.object(llm, 'USAGE', llm.Usage()),
                patch.object(llm, '_reasoning', {}), patch.object(llm, '_json_mode', {}),
                patch.object(llm, '_stream', {}), patch.object(llm, 'provider_wait'),
                patch.object(llm.log, 'record'), patch.object(llm.log, 'info')):
            target.start()
            self.addCleanup(target.stop)

    def expire(self, *args, **kwargs):
        self.left = 0

    def agent_choice(self, building):
        return agent._agent_choice([{'role': 'assistant', 'reasoning_content': 'prior'}],
            'build:one' if building else 'agent:one', {'free': True}, 500,
            lambda: self.left, SimpleNamespace(building=building, cut_offs=0,
                prefix_changed=False, reasoning_rejected=False), True)

    def test_agent_checks_its_window_after_network_and_rate_waits(self):
        for building in (True, False):
            for wait in (self.gate.before_request, llm.RATE.wait):
                with self.subTest(building=building, wait=wait):
                    self.left = 12
                    wait.side_effect = self.expire
                    try:
                        with self.assertRaises(request_window.Closed):
                            self.agent_choice(building)
                    finally:
                        wait.side_effect = None
                    self.create.assert_not_called()
                    request_window.check()  # A completed agent call restores its caller's scope.

    def test_agent_idle_timeout_uses_time_left_after_each_wait(self):
        for building in (True, False):
            for after_wait, expected in ((12, 2), (.25, .25)):
                with self.subTest(building=building, after_wait=after_wait):
                    self.left = 30
                    llm.RATE.wait.side_effect = lambda: setattr(self, 'left', after_wait)
                    self.agent_choice(building)
                    self.assertEqual(self.create.call_args.kwargs['timeout'], expected)

    def test_agent_internal_retry_cannot_outlive_the_phase(self):
        for building in (True, False):
            with self.subTest(building=building):
                self.left = 12
                self.create.reset_mock()
                self.create.return_value = reply('')
                llm.provider_wait.side_effect = self.expire
                with self.assertRaises(request_window.Closed):
                    self.agent_choice(building)
                self.create.assert_called_once()

    def test_agent_rejects_known_retry_delay_before_sleeping(self):
        from openai import APIStatusError
        error = APIStatusError('Temporary rate limit', response=SimpleNamespace(status_code=429,
            request=SimpleNamespace(url='https://example.invalid'), headers={'retry-after': '60'}),
            body=None)
        for building in (True, False):
            for left in (1, 60):
                with self.subTest(building=building, left=left):
                    self.left = left
                    self.create.reset_mock()
                    self.create.side_effect = [error, reply('unexpected retry')]
                    llm.provider_wait.reset_mock()
                    llm.provider_wait.side_effect = lambda delay: setattr(self, 'left', self.left - delay)
                    with self.assertRaises(request_window.Closed):
                        self.agent_choice(building)
                    self.create.assert_called_once()
                    llm.provider_wait.assert_not_called()
                    self.assertEqual(self.left, left)

    def test_known_delays_cover_empty_interrupted_and_slow_retries(self):
        from openai import APITimeoutError
        timeout = APITimeoutError(request=SimpleNamespace(url='https://example.invalid'))
        for first in (reply(''), llm.StreamInterrupted('cut', 'complete prefix'), timeout):
            with self.subTest(first=type(first).__name__):
                self.left = .5
                self.create.reset_mock()
                self.create.side_effect = [first, reply('unexpected retry')]
                llm.provider_wait.reset_mock()
                llm.provider_wait.side_effect = lambda delay: setattr(self, 'left', self.left - delay)
                with request_window.scope(lambda: self.left), self.assertRaises(request_window.Closed) as caught:
                    llm._complete([], 'acceptance:retry-wait', slow_retries=1)
                self.create.assert_called_once()
                llm.provider_wait.assert_not_called()
                self.assertEqual(caught.exception.partial, getattr(first, 'partial', ''))

    def test_real_rpm_delay_does_not_consume_the_window_or_a_start(self):
        limit = llm.RateLimit(1)
        limit.starts.append(0)
        clock = [0.0]
        llm.provider_wait.side_effect = lambda delay: clock.__setitem__(0, clock[0] + delay)
        with patch.object(llm, 'RATE', limit), patch.object(llm.time, 'monotonic', side_effect=lambda: clock[0]):
            with request_window.scope(lambda: 1 - clock[0]), self.assertRaises(request_window.Closed):
                llm._complete([], 'acceptance:rpm')
        llm.provider_wait.assert_not_called()
        self.create.assert_not_called()
        self.assertEqual(list(limit.starts), [0])
        self.assertEqual(clock[0], 0)

    def test_rpm_refusal_preserves_stream_prefix_for_normal_and_direct_writers(self):
        for direct in (False, True):
            with self.subTest(direct=direct):
                clock = [0.0]
                limit = llm.RateLimit(1)
                self.create.reset_mock()
                self.create.side_effect = [llm.StreamInterrupted('cut', 'complete prefix'), reply('unexpected retry')]
                llm.provider_wait.reset_mock()
                llm.provider_wait.side_effect = lambda delay: clock.__setitem__(0, clock[0] + delay)
                saved = Mock(return_value='retained')
                with patch.object(llm, 'RATE', limit), patch.object(llm.time, 'monotonic', side_effect=lambda: clock[0]), \
                        patch.object(llm, '_backoff', return_value=1), request_window.scope(lambda: 10 - clock[0]), \
                        self.assertRaises(request_window.Closed) as caught:
                    llm.ask_text('source', 'unit', 'acceptance:rpm-prefix', saved, preserve_partial=True,
                        parse_direct=saved if direct else None)
                self.create.assert_called_once()
                llm.provider_wait.assert_called_once_with(1)
                self.assertEqual(caught.exception.partial, 'complete prefix')
                self.assertEqual(caught.exception.direct_draft, direct)
                saved.assert_called_once_with('complete prefix')
                self.assertEqual(list(limit.starts), [0])

    def test_sufficient_and_unscoped_retry_and_rpm_waits_still_complete(self):
        from openai import APIStatusError
        error = APIStatusError('Temporary rate limit', response=SimpleNamespace(status_code=429,
            request=SimpleNamespace(url='https://example.invalid'), headers={'retry-after': '1'}),
            body=None)
        for scoped in (True, False):
            with self.subTest(scoped=scoped):
                clock = [0.0]
                self.create.reset_mock()
                self.create.side_effect = [error, reply('complete')]
                llm.provider_wait.reset_mock()
                llm.provider_wait.side_effect = lambda delay: clock.__setitem__(0, clock[0] + delay)
                with patch.object(llm, 'RATE', llm.RateLimit(1)), \
                        patch.object(llm.time, 'monotonic', side_effect=lambda: clock[0]), \
                        request_window.scope((lambda: 61 - clock[0]) if scoped else None):
                    result = llm._complete([], 'acceptance:allowed-waits')
                self.assertEqual(result.message.content, 'complete')
                self.assertEqual(self.create.call_count, 2)
                self.assertEqual(llm.provider_wait.call_count, 2)
                self.assertAlmostEqual(clock[0], 60.05)

    def test_agent_completed_response_is_retained_after_window_closes(self):
        def completed(**kwargs):
            self.expire()
            return reply('finished')
        self.create.side_effect = completed
        for building in (True, False):
            with self.subTest(building=building):
                self.left = 12
                choice, kept, _ = self.agent_choice(building)
                self.assertEqual(choice.message.content, 'finished')
                self.assertTrue(kept)
                request_window.check()

    def test_agent_reconnect_replay_keeps_the_same_window(self):
        self.create.side_effect = llm.StreamInterrupted('disconnected')
        def reconnected(_):
            self.expire()
            return True
        self.gate.recovered.side_effect = reconnected
        for building in (True, False):
            with self.subTest(building=building):
                self.left = 12
                self.create.reset_mock()
                with self.assertRaises(request_window.Closed):
                    self.agent_choice(building)
                self.create.assert_called_once()

    def test_agent_compatibility_and_reasoning_fallback_keep_the_window(self):
        from openai import APIStatusError
        for building in (True, False):
            for message in ('reasoning_content required', 'stream unsupported'):
                with self.subTest(building=building, message=message):
                    def rejected(**kwargs):
                        self.expire()
                        raise APIStatusError(message, response=SimpleNamespace(status_code=400,
                            request=SimpleNamespace(url='https://example.invalid/chat/completions'), headers={}),
                            body=None)
                    self.left = 12
                    self.create.reset_mock()
                    self.create.side_effect = rejected
                    llm._stream.clear()
                    with self.assertRaises(request_window.Closed):
                        self.agent_choice(building)
                    self.create.assert_called_once()

    def test_agent_successful_fallback_recomputes_idle_timeout(self):
        from openai import APIStatusError
        for building in (True, False):
            for message in ('reasoning_content required', 'stream unsupported', ''):
                with self.subTest(building=building, message=message):
                    self.left = 30
                    self.create.reset_mock()
                    llm._stream.clear()
                    def request(**kwargs):
                        if self.create.call_count == 1:
                            self.left = 12
                            if not message:
                                return reply('')
                            raise APIStatusError(message, response=SimpleNamespace(status_code=400,
                                request=SimpleNamespace(url='https://example.invalid/chat/completions'), headers={}),
                                body=None)
                        return reply('completed')
                    self.create.side_effect = request
                    choice, kept, _ = self.agent_choice(building)
                    self.assertEqual(choice.message.content, 'completed')
                    self.assertEqual(kept, message != 'reasoning_content required')
                    self.assertEqual([call.kwargs['timeout'] for call in self.create.call_args_list], [20, 2])

    def test_closed_window_makes_no_call_and_scope_restores_default(self):
        with request_window.scope(lambda: 0), self.assertRaises(request_window.Closed):
            llm._complete([], 'acceptance:queued')
        self.create.assert_not_called()
        self.gate.before_request.assert_not_called()
        self.assertEqual(llm.usage_summary()['calls'], 0)
        self.assertEqual(llm._complete([], 'build:next').message.content, 'complete')
        self.create.assert_called_once()

    def test_checks_after_network_and_rate_waits(self):
        for wait in (self.gate.before_request, llm.RATE.wait):
            with self.subTest(wait=wait):
                self.left = 100
                wait.side_effect = self.expire
                try:
                    with request_window.scope(lambda: self.left), self.assertRaises(request_window.Closed):
                        llm._complete([], 'acceptance:wait')
                finally:
                    wait.side_effect = None
                self.create.assert_not_called()

    def test_inflight_complete_response_remains_usable(self):
        def complete(**kwargs):
            self.expire()
            return reply('received')
        self.create.side_effect = complete
        with request_window.scope(lambda: self.left):
            self.assertEqual(llm.ask_text('source', 'unit', 'acceptance:one', str), 'received')
        self.assertEqual(llm.usage_summary()['calls'], 1)

    def test_internal_retry_is_denied_after_backoff(self):
        self.create.return_value = reply('')
        llm.provider_wait.side_effect = self.expire
        with request_window.scope(lambda: self.left), self.assertRaises(request_window.Closed):
            llm._complete([], 'acceptance:retry')
        self.create.assert_called_once()
        self.assertEqual(llm.usage_summary()['failed'], 1)

    def test_validation_retry_is_denied_after_received_response(self):
        def invalid(text):
            self.expire()
            raise ValueError('invalid declaration')
        with request_window.scope(lambda: self.left), self.assertRaises(request_window.Closed):
            llm.ask_text('source', 'unit', 'acceptance:validation', invalid)
        self.create.assert_called_once()

    def test_interrupted_retry_preserves_latest_partial_and_direct_mode(self):
        for direct in (False, True):
            with self.subTest(direct=direct):
                self.left = 100
                self.create.reset_mock()
                self.create.side_effect = llm.StreamInterrupted('cut', 'complete prefix')
                llm.provider_wait.side_effect = self.expire
                with request_window.scope(lambda: self.left), self.assertRaises(request_window.Closed) as caught:
                    llm.ask_text('source', 'unit', 'acceptance:partial', str,
                        parse_direct=str if direct else None)
                self.assertEqual(caught.exception.partial, 'complete prefix')
                self.assertEqual(caught.exception.direct_draft, direct)
                self.create.assert_called_once()

    def test_reasoned_validation_retry_does_not_claim_direct_draft(self):
        def reject(_):
            raise ValueError('first draft invalid')
        self.create.side_effect = [reply('invalid'), llm.StreamInterrupted('cut', 'new prefix')]
        llm.provider_wait.side_effect = self.expire
        with request_window.scope(lambda: self.left), self.assertRaises(request_window.Closed) as caught:
            llm.ask_text('source', 'unit', 'acceptance:retry-mode', str, parse_direct=reject)
        self.assertEqual(self.create.call_count, 2)
        self.assertEqual(caught.exception.partial, 'new prefix')
        self.assertFalse(caught.exception.direct_draft)

    def test_reconnect_replay_cannot_escape_window(self):
        self.create.side_effect = llm.StreamInterrupted('disconnected', 'saved prefix')
        def reconnected(_):
            self.expire()
            return True
        self.gate.recovered.side_effect = reconnected
        with request_window.scope(lambda: self.left), self.assertRaises(request_window.Closed) as caught:
            llm._complete([], 'acceptance:reconnect')
        self.assertEqual(caught.exception.partial, 'saved prefix')
        self.create.assert_called_once()

    def test_option_fallback_preserves_partial_when_its_wait_consumes_window(self):
        from openai import APIStatusError
        request = SimpleNamespace(url='https://example.invalid/chat/completions')
        error = APIStatusError('stream not supported',
            response=SimpleNamespace(status_code=400, request=request, headers={}), body=None)
        self.create.side_effect = [llm.StreamInterrupted('cut', 'saved prefix'), error]
        llm.RATE.wait.side_effect = lambda: self.expire() if llm.RATE.wait.call_count == 3 else None
        with request_window.scope(lambda: self.left), self.assertRaises(request_window.Closed) as caught:
            llm._complete([], 'acceptance:options')
        self.assertEqual(self.create.call_count, 2)
        self.assertEqual(caught.exception.partial, 'saved prefix')

    def test_writer_window_is_thread_local_and_nesting_restores_it(self):
        entered, release = Event(), Event()
        def writer():
            with request_window.scope(lambda: 0):
                with request_window.scope(None):
                    request_window.check()
                entered.set()
                if not release.wait(3):
                    raise RuntimeError('test synchronization timed out')
                with self.assertRaises(request_window.Closed):
                    llm._complete([], 'acceptance:closed')
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(writer)
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(llm._complete([], 'build:concurrent').message.content, 'complete')
            finally:
                release.set()
            future.result()
        self.create.assert_called_once()


if __name__ == '__main__':
    unittest.main()
