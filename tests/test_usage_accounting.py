"""Decode real SDK streams through an offline transport; no credentials or model requests."""

import json
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

try:
    import httpx
except ModuleNotFoundError:  # Current SDK releases use httpx2; use the already installed transport.
    import httpx2 as httpx
from openai import OpenAI

from arcgen import agent, llm, request_window


def usage(prompt=100, cached=80, output=25, reasoning=5):
    return {'prompt_tokens': prompt, 'completion_tokens': output, 'total_tokens': prompt + output,
        'prompt_cache_hit_tokens': cached, 'completion_tokens_details': {'reasoning_tokens': reasoning}}


def frame(*, text=None, tool=False, finish=None, reported=None):
    delta = {}
    if text is not None:
        delta['content'] = text
    if tool:
        delta['tool_calls'] = [{'index': 0, 'id': 'fixture-call', 'type': 'function',
            'function': {'name': 'finish', 'arguments': '{"summary":"complete JSON without a finish frame"}'}}]
    return ('data: ' + json.dumps({'id': 'fixture', 'object': 'chat.completion.chunk', 'created': 0,
        'model': llm.MODEL, 'choices': [] if reported is not None else
            [{'index': 0, 'delta': delta, 'finish_reason': finish}], 'usage': reported}) + '\n\n').encode()


class Bytes(httpx.SyncByteStream):
    def __init__(self, chunks):
        self.chunks, self.closed = chunks, False

    def __iter__(self):
        for chunk in self.chunks:
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk

    def close(self):
        self.closed = True


class StreamUsageTest(unittest.TestCase):
    def setUp(self):
        self.replies, self.requests = [], []

        def handle(request):
            self.requests.append(json.loads(request.content))
            reply = self.replies[len(self.requests) - 1]
            if isinstance(reply, httpx.Response):
                return reply
            return httpx.Response(200, headers={'content-type': 'text/event-stream'},
                stream=reply)

        client = OpenAI(api_key='fixture-key', base_url='https://fixture.invalid/v1', max_retries=0,
            http_client=httpx.Client(transport=httpx.MockTransport(handle)))
        self.addCleanup(client.close)
        self.gate = Mock()
        self.gate.recovered.return_value = False
        self.record = Mock()
        for target in (patch.object(llm, 'client', return_value=client),
                patch.object(llm, 'USAGE', llm.Usage()), patch.object(llm, '_THREAD', threading.local()),
                patch.object(llm, '_stream', {llm.MODEL: True}), patch.object(llm, 'RATE', llm.RateLimit(0)),
                patch.object(llm, 'network', self.gate), patch.object(llm, 'QUICK_FAILURE_SECONDS', 0),
                patch.object(llm, 'provider_wait'), patch.object(llm.log, 'record', self.record),
                patch.object(llm.log, 'info')):
            target.start()
            self.addCleanup(target.stop)

    def call(self, **options):
        return llm._complete([{'role': 'user', 'content': 'offline accounting control'}], 'build:fixture',
            json_mode=False, tools=[{'type': 'function', 'function': {'name': 'finish'}}], **options)

    def test_completed_request_size_is_separate_from_retry_cost(self):
        self.replies = [Bytes([frame(finish='stop'), frame(reported=usage(70000, 65000))]),
            Bytes([frame(text='done', finish='stop'), frame(reported=usage(70000, 65000))])]
        completed = {'prompt_tokens': 999999}
        self.assertEqual(self.call(completed_usage=completed).message.content, 'done')
        self.assertEqual(completed, {'prompt_tokens': 70000, 'cached_prompt_tokens': 65000,
            'completion_tokens': 25, 'reasoning_tokens': 5})
        self.assertEqual(self.requests[0], self.requests[1])
        self.assertNotIn('completed_usage', self.requests[1])
        self.assertEqual((llm.thread_usage()['prompt_tokens'], llm.thread_usage()['cached_prompt_tokens']),
            (140000, 130000))
        self.assertEqual((llm.usage_summary()['calls'], llm.usage_summary()['failed']), (2, 1))

    def test_option_fallback_returns_its_completed_response_metadata(self):
        self.replies = [httpx.Response(400, json={'error': {'message': 'streaming is unsupported',
            'type': 'invalid_request_error', 'param': 'stream'}}),
            httpx.Response(200, json={'id': 'fixture', 'object': 'chat.completion', 'created': 0,
                'model': llm.MODEL, 'choices': [{'index': 0, 'message': {'role': 'assistant',
                    'content': 'done'}, 'finish_reason': 'stop'}], 'usage': usage(70000, 65000)})]
        completed = {}
        self.assertEqual(self.call(completed_usage=completed).message.content, 'done')
        self.assertTrue(self.requests[0]['stream'])
        self.assertFalse(self.requests[1].get('stream', False))
        self.assertEqual((completed['prompt_tokens'], completed['cached_prompt_tokens']), (70000, 65000))
        self.assertEqual(llm.thread_usage()['prompt_tokens'], 70000)
        self.assertEqual((llm.usage_summary()['calls'], llm.usage_summary()['failed']), (2, 1))

    def test_missing_final_usage_cannot_inherit_an_earlier_attempt(self):
        self.replies = [Bytes([frame(finish='stop'), frame(reported=usage(70000, 65000))]),
            Bytes([frame(text='done', finish='stop')])]
        completed = {'prompt_tokens': 999999, 'cached_prompt_tokens': 999999}
        self.call(completed_usage=completed)
        self.assertTrue(completed and all(value is None for value in completed.values()))
        self.assertEqual(llm.thread_usage()['prompt_tokens'], 70000)
        self.assertEqual(llm.thread_usage()['cached_prompt_tokens'], 65000)

    def test_failed_or_closed_request_clears_completed_metadata(self):
        self.replies = [Bytes([frame(tool=True), frame(reported=usage())])]
        completed = {'prompt_tokens': 999999}
        with self.assertRaises(llm.CapacityError):
            self.call(completed_usage=completed)
        self.assertEqual(completed, {})
        self.assertEqual(llm.thread_usage()['prompt_tokens'], 100)
        completed['prompt_tokens'] = 999999
        with request_window.scope(lambda: 0), self.assertRaises(request_window.Closed):
            self.call(completed_usage=completed)
        self.assertEqual(completed, {})
        self.assertEqual(len(self.requests), 1)

    def reported_failures(self):
        return [call.kwargs for call in self.record.call_args_list if call.args[0] == 'model_failed_usage']

    def test_unfinished_tool_stream_counts_usage_but_keeps_only_partial_text(self):
        self.replies = [Bytes([frame(text='source prefix', tool=True), frame(reported=usage()), b'data: [DONE]\n\n'])]
        with self.assertRaises(llm.CapacityError) as stopped:
            self.call()
        self.assertEqual(stopped.exception.partial, 'source prefix')
        self.assertEqual(len(self.requests), 1)
        self.assertTrue(self.replies[0].closed)
        report = llm.usage_summary()
        self.assertEqual((report['calls'], report['failed'], report['prompt_tokens'],
            report['cached_prompt_tokens'], report['completion_tokens'], report['reasoning_tokens']),
            (1, 1, 100, 80, 25, 5))
        self.assertEqual(report['tokens_by_phase']['build']['calls_without_usage'], 0)
        self.assertEqual(self.reported_failures(), [{'label': 'build:fixture', 'attempt': 1,
            'failure': 'StreamInterrupted', 'prompt_tokens': 100, 'cached_prompt_tokens': 80,
            'completion_tokens': 25, 'reasoning_tokens': 5}])
        self.assertFalse(any(call.args[0] == 'model_call' for call in self.record.call_args_list))

    def test_read_error_after_usage_only_frame_keeps_accounting_without_an_answer(self):
        self.replies = [Bytes([frame(reported=usage()), httpx.ReadError('offline disconnect')])]
        with self.assertRaises(llm.CapacityError) as stopped:
            self.call()
        self.assertEqual(stopped.exception.partial, '')
        self.assertEqual(llm.thread_usage()['prompt_tokens'], 100)
        self.assertEqual(llm.thread_usage()['cached_prompt_tokens'], 80)
        self.assertEqual(llm.usage_summary()['failed'], 1)
        self.assertEqual(len(self.reported_failures()), 1)

    def test_retry_counts_latest_snapshot_once_and_does_not_inherit_usage(self):
        self.replies = [Bytes([frame(reported=usage(output=1, reasoning=0)), frame(reported=usage())]),
            Bytes([frame(reported=usage(60, 0, 10, 0))]), Bytes([frame(text='done', finish='stop')])]
        with patch.object(llm, 'QUICK_FAILURE_SECONDS', 90):
            self.assertEqual(self.call().message.content, 'done')
        report = llm.usage_summary()
        self.assertEqual(len(self.requests), 3)
        self.assertEqual((report['calls'], report['failed'], report['prompt_tokens'], report['cached_prompt_tokens'],
            report['completion_tokens'], report['reasoning_tokens']), (3, 2, 160, 80, 35, 5))
        self.assertEqual(report['tokens_by_phase']['build'], {'calls': 3, 'calls_without_usage': 1,
            'cached_input': 80, 'uncached_input': 80, 'cache_unreported_input': 0, 'output': 35, 'reasoning': 5})
        self.assertEqual([row['attempt'] for row in self.reported_failures()], [1, 2])

    def test_finish_before_trailer_disconnect_counts_once_and_still_returns_the_choice(self):
        self.replies = [Bytes([frame(tool=True, finish='tool_calls'), frame(reported=usage()),
            httpx.ReadError('trailer unavailable')])]
        choice = self.call()
        self.assertEqual(choice.finish_reason, 'tool_calls')
        self.assertEqual(choice.message.tool_calls[0].function.name, 'finish')
        self.assertEqual((llm.usage_summary()['calls'], llm.usage_summary()['failed']), (1, 0))
        self.assertEqual(llm.thread_usage()['completion_tokens'], 25)
        self.assertEqual(self.reported_failures(), [])
        self.assertTrue(self.record.call_args.kwargs['trailer_interrupted'])

    def test_reconnect_replay_keeps_the_failed_attempt_usage(self):
        self.replies = [Bytes([frame(reported=usage())]),
            Bytes([frame(text='done', finish='stop'), frame(reported=usage(50, 0, 8, 0))])]
        self.gate.recovered.return_value = True
        self.assertEqual(self.call().message.content, 'done')
        self.assertEqual((llm.thread_usage()['prompt_tokens'], llm.thread_usage()['completion_tokens']), (150, 33))
        self.assertEqual((llm.usage_summary()['calls'], llm.usage_summary()['failed']), (2, 1))
        self.assertEqual(len(self.reported_failures()), 1)

    def test_zero_usage_and_absent_usage_remain_distinct(self):
        self.replies = [Bytes([frame(reported=usage(0, 0, 0, 0))]), Bytes([])]
        for _ in range(2):
            with self.assertRaises(llm.CapacityError):
                self.call()
        self.assertEqual(llm.usage_summary()['tokens_by_phase']['build'], {'calls': 2, 'calls_without_usage': 1,
            'cached_input': 0, 'uncached_input': 0, 'cache_unreported_input': 0, 'output': 0, 'reasoning': 0})
        self.assertEqual(len(self.reported_failures()), 1)

    def test_empty_finished_response_accounts_once_before_retrying(self):
        self.replies = [Bytes([frame(finish='stop'), frame(reported=usage(30, 0, 1, 0))]),
            Bytes([frame(text='done', finish='stop'), frame(reported=usage())])]
        self.assertEqual(self.call().message.content, 'done')
        self.assertEqual((llm.usage_summary()['calls'], llm.usage_summary()['failed'],
            llm.thread_usage()['prompt_tokens'], llm.thread_usage()['completion_tokens']), (2, 1, 130, 26))
        self.assertEqual(self.reported_failures()[0]['failure'], 'empty_response')

    def test_invalid_cache_metadata_does_not_leak_into_success_or_failed_trace(self):
        self.replies = [Bytes([frame(reported=usage(cached='not a count'))]),
            Bytes([frame(text='done', finish='stop'), frame(reported=usage(cached=250))])]
        with self.assertRaises(llm.CapacityError):
            self.call()
        self.assertEqual(self.call().message.content, 'done')
        rows = [call.kwargs for call in self.record.call_args_list if call.args[0] in
            ('model_call', 'model_failed_usage')]
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row['cached_prompt_tokens'] is None for row in rows))
        self.assertEqual(llm.thread_usage()['cache_unreported_prompt_tokens'], 200)
        self.assertEqual(llm.thread_usage()['cached_prompt_tokens'], 0)

    def test_incomplete_provider_usage_cannot_discount_missing_input(self):
        missing = {'prompt_cache_hit_tokens': 250, 'completion_tokens': 10, 'total_tokens': 10}
        self.replies = [Bytes([frame(text='done', finish='stop'), frame(reported=missing)]),
            Bytes([frame(reported={**missing, 'prompt_tokens': None})])]
        self.assertEqual(self.call().message.content, 'done')
        with self.assertRaises(llm.CapacityError):
            self.call()
        report = llm.usage_summary()
        self.assertEqual((report['calls'], report['prompt_tokens'], report['cached_prompt_tokens'],
            report['completion_tokens']), (2, 0, 0, 20))
        self.assertEqual(report['tokens_by_phase']['build']['uncached_input'], 0)
        self.assertAlmostEqual(agent.cost(report), .00016)
        rows = [call.kwargs for call in self.record.call_args_list if call.args[0] in
            ('model_call', 'model_failed_usage')]
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row['cached_prompt_tokens'] is None for row in rows))

    def test_malformed_usage_fields_cannot_mask_partial_recovery_or_break_a_finished_reply(self):
        cases = [('prompt_tokens', -100, (None, 25, None, 5)),
            ('prompt_tokens', 'unknown', (None, 25, None, 5)),
            ('completion_tokens', -25, (100, None, 80, None)),
            ('completion_tokens', {'bad': 1}, (100, None, 80, None)),
            ('completion_tokens_details', {'reasoning_tokens': 'unknown'}, (100, 25, 80, None)),
            ('completion_tokens_details', {'reasoning_tokens': 50}, (100, 25, 80, None))]
        for field, value, expected in cases:
            with self.subTest(field=field, value=value), patch.object(llm, 'USAGE', llm.Usage()), \
                    patch.object(llm, '_THREAD', threading.local()):
                reported = {**usage(), field: value}
                self.requests.clear()
                self.record.reset_mock()
                self.replies = [Bytes([frame(text='source prefix', tool=True), frame(reported=reported)]),
                    Bytes([frame(text='done', finish='stop'), frame(reported=reported)])]
                with self.assertRaises(llm.CapacityError) as stopped:
                    self.call()
                self.assertEqual(stopped.exception.partial, 'source prefix')
                completed = {}
                self.assertEqual(self.call(completed_usage=completed).message.content, 'done')
                rows = [call.kwargs for call in self.record.call_args_list if call.args[0] in
                    ('model_call', 'model_failed_usage')]
                self.assertEqual(len(rows), 2)
                for row in rows:
                    self.assertEqual(tuple(row[key] for key in ('prompt_tokens', 'completion_tokens',
                        'cached_prompt_tokens', 'reasoning_tokens')), expected)
                self.assertEqual(tuple(completed[key] for key in ('prompt_tokens', 'completion_tokens',
                    'cached_prompt_tokens', 'reasoning_tokens')), expected)
                totals = llm.usage_summary()
                self.assertEqual((totals['calls'], totals['failed']), (2, 1))
                self.assertEqual(tuple(totals[key] for key in ('prompt_tokens', 'completion_tokens',
                    'cached_prompt_tokens', 'reasoning_tokens')), tuple(2 * (n or 0) for n in expected))
                self.assertGreaterEqual(agent.cost(totals), 0)


class CacheAccountingTest(unittest.TestCase):
    def test_invalid_cache_is_unknown_in_global_thread_and_phase_totals(self):
        for bad in (-1, 250, 1.5, True, 'n/a', '0.5', '-1', {'nested': 20}, float('nan'), float('inf')):
            with self.subTest(value=bad), patch.object(llm, 'USAGE', llm.Usage()), \
                    patch.object(llm, '_THREAD', threading.local()):
                value = SimpleNamespace(prompt_tokens=100, completion_tokens=10, prompt_cache_hit_tokens=bad)
                llm.USAGE.add(value, 1, label='agent:1')
                totals = llm.usage_summary()
                for measured in (totals, llm.thread_usage()):
                    self.assertEqual(measured['cached_prompt_tokens'], 0)
                    self.assertEqual(measured['cache_unreported_prompt_tokens'], 100)
                    self.assertAlmostEqual(agent.cost(measured), .00028)
                self.assertEqual(llm.cached_tokens(value), 0)
                self.assertEqual(totals['tokens_by_phase']['repair']['cache_unreported_input'], 100)

    def test_cache_fields_retain_zero_full_and_integer_string_counts(self):
        for reported in (0, 100, '80'):
            for field in ('prompt_cache_hit_tokens', 'prompt_tokens_details', 'model_extra'):
                with self.subTest(reported=reported, field=field), patch.object(llm, 'USAGE', llm.Usage()), \
                        patch.object(llm, '_THREAD', threading.local()):
                    nested = {'cached_tokens': reported} if field == 'prompt_tokens_details' else \
                        {'prompt_cache_hit_tokens': reported} if field == 'model_extra' else reported
                    value = SimpleNamespace(prompt_tokens=100, completion_tokens=10, **{field: nested})
                    llm.USAGE.add(value, 1, label='agent:1')
                    totals = llm.usage_summary()
                    self.assertEqual(totals['cached_prompt_tokens'], int(reported))
                    self.assertEqual(totals['cache_unreported_prompt_tokens'], 0)
                    self.assertEqual(totals['tokens_by_phase']['repair']['uncached_input'], 100 - int(reported))

    def test_prefix_estimate_uses_only_the_completed_request_unknown_input(self):
        with patch.object(llm, 'USAGE', llm.Usage()), patch.object(llm, '_THREAD', threading.local()), \
                patch.object(agent.config, 'ASSUME_PREFIX_CACHE', True):
            worker = threading.Thread(target=lambda: llm.USAGE.add(SimpleNamespace(prompt_tokens=1000), 1))
            worker.start()
            worker.join()
            for prompt, cached in ((80, 0), (100, 75), (30, None)):
                llm.USAGE.add(SimpleNamespace(prompt_tokens=prompt, prompt_cache_hit_tokens=cached), 1)
            after = llm.thread_usage()
            self.assertEqual(after['cache_unreported_prompt_tokens'], 30)
            self.assertEqual(llm.usage_summary()['cache_unreported_prompt_tokens'], 1030)
            completed = {'prompt_tokens': 30, 'cached_prompt_tokens': None}
            self.assertEqual(agent._prefix_estimate(completed, 500, False), 30)
            self.assertEqual(agent._prefix_estimate(completed, 10, False), 10)
            self.assertEqual(agent._prefix_estimate(completed, 0, False), 0)
            self.assertEqual(agent._prefix_estimate(completed, 500, True), 0)
            self.assertEqual(agent._prefix_estimate({**completed, 'history_changed': True}, 500, False), 0)
            self.assertEqual(agent._prefix_estimate({**completed, 'cached_prompt_tokens': 0}, 500, False), 0)
            self.assertEqual(agent._prefix_estimate({**completed, 'cached_prompt_tokens': 20}, 500, False), 0)
            self.assertEqual(agent._prefix_estimate({}, 500, False), 0)
            with patch.object(agent.config, 'ASSUME_PREFIX_CACHE', False):
                self.assertEqual(agent._prefix_estimate(completed, 500, False), 0)


if __name__ == '__main__':
    unittest.main()
