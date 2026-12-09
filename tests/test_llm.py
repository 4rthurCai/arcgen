"""Exercise model repair and usage through a fake chat client, with no network."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from arcgen import files, llm, vision


def response(content, finish='stop'):
    return SimpleNamespace(usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
        choices=[SimpleNamespace(message=SimpleNamespace(content=content), finish_reason=finish)])


class ModelRepairTest(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        for name, value in [('client', self.client), ('USAGE', llm.Usage()),
                            ('_reasoning', {}), ('_json_mode', {})]:
            patcher = patch.object(llm, name, return_value=value) if name == 'client' else patch.object(llm, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for target in (patch.object(llm.log, 'record'), patch.object(llm.time, 'sleep')):
            target.start()
            self.addCleanup(target.stop)

    def test_indivisible_text_retry_spends_its_existing_attempt_without_thinking(self):
        create = self.client.chat.completions.create
        interrupted = llm.StreamInterrupted('incomplete stream')
        create.side_effect = [interrupted, response('finished'), response('next unit')]
        with patch.object(llm, 'QUICK_FAILURE_SECONDS', 0):
            self.assertEqual(llm.ask_text('source', 'one case', 'acceptance', str, slow_retries=1), 'finished')
            llm.ask_text('source', 'another case', 'acceptance', str)
        self.assertEqual([c.kwargs['extra_body']['thinking']['type'] for c in create.call_args_list],
                         ['enabled', 'disabled', 'enabled'])
        self.assertNotIn('reasoning_effort', create.call_args_list[1].kwargs)
        create.reset_mock()
        create.side_effect = interrupted
        with patch.object(llm, 'QUICK_FAILURE_SECONDS', 0), self.assertRaises(llm.CapacityError):
            llm.ask_text('source', 'one case', 'acceptance', str, slow_retries=1)
        self.assertEqual(create.call_count, 2)

    def test_interrupted_text_survives_an_empty_retry_without_joining_responses(self):
        create = self.client.chat.completions.create
        first = 'first complete test\n// end-test FIRST\n'
        second = 'second response only'
        for retry, expected in [(llm.StreamInterrupted('no text'), first),
                                (response(''), first), (llm.StreamInterrupted('cut', second), second)]:
            with self.subTest(retry=retry), patch.object(llm, 'QUICK_FAILURE_SECONDS', 0), \
                    patch.object(llm, 'MAX_RETRIES', 0), self.assertRaises(llm.CapacityError) as caught:
                create.side_effect = [llm.StreamInterrupted('first cut', first), retry]
                llm.ask_text('source', 'one scenario', 'acceptance', str, slow_retries=1)
            self.assertEqual(caught.exception.partial, expected)

    def test_json_repairs_truncation_parse_and_validation_errors(self):
        self.client.chat.completions.create.side_effect = [response('{}', 'length'), response('{broken'),
                                                          response('{}'), response('```json\n{"valid":true}\n```')]
        def validate(value):
            if not value.get('valid'):
                raise ValueError('valid is required')
            return value
        result = llm.ask_json('system', 'user', 'fake', validate, attempts=4)
        self.assertEqual(result, {'valid': True})
        calls = self.client.chat.completions.create.call_args_list
        for call, reason in zip(calls[1:], ['truncated', 'Expecting property', 'valid is required']):
            self.assertIn(reason, call.kwargs['messages'][-1]['content'])
            self.assertEqual(len(call.kwargs['messages']), 4)
        self.assertEqual(llm.usage_summary()['calls'], 4)
        self.assertEqual(llm.usage_summary()['prompt_tokens'], 40)
        self.assertEqual(llm.usage_summary()['completion_tokens'], 20)

    def test_json_repair_sends_the_whole_previous_object(self):
        large = '{"items": [' + ','.join(['"' + 'x' * 90 + '"'] * 400) + ']}'
        self.client.chat.completions.create.side_effect = [response(large), response('{"valid": true}')]
        def validate(value):
            if not value.get('valid'):
                raise ValueError('valid is required')
            return value
        llm.ask_json('system', 'user', 'fake', validate, attempts=2)
        repair = self.client.chat.completions.create.call_args_list[1].kwargs['messages']
        self.assertGreater(len(large), 20000)
        self.assertEqual(repair[2]['content'], large)

    def test_json_exhaustion_and_non_object(self):
        self.client.chat.completions.create.return_value = response('[]')
        with self.assertRaisesRegex(llm.ModelError, 'after 2 attempts.*JSON object'):
            llm.ask_json('system', 'user', 'fake', attempts=2)
        self.assertEqual(self.client.chat.completions.create.call_count, 2)

    def test_text_repairs_truncation_missing_blocks_and_unowned_path(self):
        self.client.chat.completions.create.side_effect = [response('partial', 'length'), response('no blocks'),
            response('=== FILE: wrong.ts\nx\n=== END FILE'), response('=== FILE: good.ts\nvalid\n=== END FILE')]
        result = llm.ask_text('system', 'user', 'fake', files.checked_parse(lambda p: p == 'good.ts'), attempts=4)
        self.assertEqual(result, {'good.ts': 'valid\n'})
        calls = self.client.chat.completions.create.call_args_list
        for call, reason in zip(calls[1:], ['truncated', 'blocks', 'not yours']):
            self.assertIn(reason, call.kwargs['messages'][-1]['content'])
            self.assertNotIn('response_format', call.kwargs)

    def test_text_exhaustion(self):
        self.client.chat.completions.create.return_value = response('missing file blocks')
        with self.assertRaisesRegex(llm.ModelError, 'after 2 attempts'):
            llm.ask_text('system', 'user', 'fake', files.parse_blocks)

    def test_persistent_empty_replies_reach_cut_off_recovery_and_keep_reported_usage(self):
        empty = response('')
        self.client.chat.completions.create.return_value = empty
        for label, tools, attempts in [('build:1', [{'type': 'function'}], 2),
                                       ('acceptance:R', None, llm.MAX_RETRIES + 1)]:
            with self.subTest(label=label), self.assertRaisesRegex(llm.CapacityError, 'empty response'):
                llm._complete([], label, tools=tools)
            self.assertEqual(self.client.chat.completions.create.call_count, attempts)
            self.client.chat.completions.create.reset_mock()
        report = llm.usage_summary()
        self.assertEqual(report['failed_attempts_by_phase'], {
            'build': {'empty_response': 2}, 'acceptance': {'empty_response': llm.MAX_RETRIES + 1}})
        self.assertEqual(report['failed'], report['calls'])
        self.assertEqual(report['completion_tokens'], report['calls'] * 5)


class CachedTokensTest(unittest.TestCase):
    def test_reads_deepseek_and_openai_fields(self):
        self.assertEqual(llm.cached_tokens(SimpleNamespace(prompt_tokens=200, prompt_cache_hit_tokens=64)), 64)
        details = SimpleNamespace(cached_tokens=128)
        self.assertEqual(llm.cached_tokens(SimpleNamespace(prompt_tokens=200, prompt_tokens_details=details)), 128)
        self.assertEqual(llm.cached_tokens(SimpleNamespace(prompt_tokens=200, model_extra={'prompt_cache_hit_tokens': 7})), 7)
        self.assertEqual(llm.cached_tokens(SimpleNamespace(prompt_tokens=10)), 0)


class CapacityTest(unittest.TestCase):
    def test_http2_peer_protocol_error_uses_existing_capacity_recovery(self):
        import json
        from openai import OpenAI
        message = 'stream error: stream ID 17; PROTOCOL_ERROR; received from peer'
        request = SimpleNamespace(url='https://gateway.invalid/chat/completions')
        with OpenAI(api_key='fixture', base_url='https://gateway.invalid') as sdk:
            for detail in ({'message': message}, {'message': message + ' (request id: fixture-17)'},
                           {'type': 'server_error', 'param': None, 'message': message}):
                reply = SimpleNamespace(status_code=400, text=json.dumps({'error': detail}), request=request,
                                        is_closed=False, headers={})
                error = sdk._make_status_error_from_response(reply)
                with self.subTest(detail=detail), patch.object(llm, 'client') as client, \
                        patch.dict(llm._stream, {llm.MODEL: True}):
                    create = client.return_value.chat.completions.create
                    create.side_effect = error
                    with self.assertRaises(llm.CapacityError):
                        llm._complete([{'role': 'user', 'content': 'Continue'}], 'agent:peer', False,
                                      tools=[{'type': 'function'}])
                    self.assertEqual(create.call_count, 1)
                    self.assertTrue(llm._stream[llm.MODEL])

    def test_protocol_error_words_do_not_turn_request_validation_into_retries(self):
        from openai import APIStatusError
        message = 'stream error: stream ID 17; PROTOCOL_ERROR; received from peer'
        request = SimpleNamespace(url='https://gateway.invalid/chat/completions')
        cases = [(400, {'message': message, 'param': 'stream'}),
                 (400, {'message': message, 'param': 'messages'}),
                 (400, {'message': 'Invalid argument: ' + message}),
                 (400, {'message': message + ' was found in the input'}),
                 (400, {'message': message.replace('PROTOCOL_ERROR', 'CANCEL')}),
                 (400, {'message': message.replace('17', 'unknown')}),
                 (400, {'message': message.replace('; received from peer', '')}),
                 (400, {'message': 'stream is not supported'}),
                 (422, {'message': message}), (401, {'message': message}), (400, message)]
        for status, body in cases:
            error = APIStatusError(str(body), response=SimpleNamespace(
                status_code=status, request=request, headers={}), body=body)
            with self.subTest(status=status, body=body):
                self.assertFalse(llm._proxy_connection_reset(error))

    def test_transport_reset_in_gateway_message_uses_bounded_recovery(self):
        import json
        from openai import OpenAI
        message = ('Post "https://provider.invalid/chat/completions": read tcp '
                   '192.0.2.3:50000->192.0.2.4:443: read: connection reset by peer (request id: sample-42)')
        request = SimpleNamespace(url='https://gateway.invalid/chat/completions')
        with OpenAI(api_key='fixture', base_url='https://gateway.invalid') as sdk:
            for detail, outcome in (({'message':message}, True),
                    ({'type':'server_error', 'message':message}, True),
                    ({'type':'invalid_request_error', 'param':'messages', 'message':message}, False),
                    ({'message':'Invalid argument: ' + message}, False),
                    ({'message':message + ' was received in user input'}, False)):
                response = SimpleNamespace(status_code=400, text=json.dumps({'error':detail}), request=request,
                                           is_closed=False, headers={})
                error = sdk._make_status_error_from_response(response)
                with self.subTest(detail=detail):
                    self.assertEqual(llm._proxy_connection_reset(error), outcome)
                    if outcome:
                        with patch.object(llm, 'client') as client:
                            client.return_value.chat.completions.create.side_effect = error
                            with self.assertRaises(llm.CapacityError):
                                llm._complete([], 'agent:reset', False, tools=[{'type':'function'}])
                            self.assertEqual(client.return_value.chat.completions.create.call_count, 1)

    def test_gateway_transport_failure_keeps_streaming_and_the_repair_history(self):
        from openai import APIStatusError
        request = SimpleNamespace(url='https://fixture.invalid/chat/completions')
        reset = 'Post upstream: read tcp local->remote: read: connection reset by peer'
        detail = {'type': 'model_proxy_error', 'message': 'Upstream HTTP 400: ' + reset,
                  'upstream': {'type': 'invalid_request_error', 'message': reset}}
        for body in [detail, {'error': detail}]:
            error = APIStatusError(str(body), response=SimpleNamespace(status_code=400, request=request, headers={}), body=body)
            messages = [{'role': 'user', 'content': 'Continue the current repair'}]
            create = Mock(side_effect=[error, response('recovered')])
            client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
            with patch.object(llm, 'client', return_value=client), patch.dict(llm._stream, {llm.MODEL: True}):
                with self.assertRaises(llm.CapacityError):
                    llm._complete(messages, 'agent:test', False, tools=[{'type':'function'}])
                self.assertEqual(create.call_count, 1)
                self.assertEqual(llm._complete(messages, 'agent:next', False).message.content, 'recovered')
                self.assertTrue(all(call.kwargs['stream'] for call in create.call_args_list))
                self.assertTrue(all(call.kwargs['messages'] == messages for call in create.call_args_list))

    def test_unrelated_upstream_bad_request_does_not_disable_streaming(self):
        from openai import APIStatusError
        request = SimpleNamespace(url='https://fixture.invalid/chat/completions')
        body = {'type':'invalid_request_error', 'message':'Upstream HTTP 400: invalid model'}
        error = APIStatusError(str(body), response=SimpleNamespace(status_code=400, request=request, headers={}), body=body)
        create = Mock(side_effect=error)
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        with patch.object(llm, 'client', return_value=client), patch.dict(llm._stream, {llm.MODEL: True}):
            with self.assertRaises(llm.ModelError) as caught:
                llm._complete([], 'bad-model', False)
            self.assertNotIsInstance(caught.exception, llm.CapacityError)
            self.assertTrue(llm._stream[llm.MODEL])
            self.assertEqual(create.call_count, 1)

    def test_context_overflow_is_not_a_tools_rejection_or_identical_retry(self):
        from openai import APIStatusError
        request = SimpleNamespace(url='https://fixture.invalid/chat/completions')
        for message in ['maximum context length exceeded by messages and tools', 'context_window_exceeded',
                'prompt is too long', 'too many input tokens']:
            error = APIStatusError(message, response=SimpleNamespace(status_code=400, request=request, headers={}), body=None)
            client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=Mock(side_effect=error))))
            with patch.object(llm, 'client', return_value=client), self.assertRaises(llm.ContextOverflow):
                llm._complete([], 'fake-context', False, tools=[{'type': 'function'}])
            self.assertEqual(client.chat.completions.create.call_count, 1)

    def test_tools_and_reasoning_content_rejections_are_distinct(self):
        from openai import APIStatusError
        request = SimpleNamespace(url='https://fixture.invalid/chat/completions')
        for message,kind in [('tools unsupported',llm.ToolsUnsupported),('reasoning_content unsupported',llm.ReasoningRejected)]:
            error = APIStatusError(message,response=SimpleNamespace(status_code=400,request=request,headers={}),body=None)
            client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=Mock(side_effect=error))))
            with patch.object(llm,'client',return_value=client), self.assertRaises(kind):
                llm._complete([], 'fake-tools', False, tools=[{'type':'function'}])
            self.assertEqual(client.chat.completions.create.call_count,1)

    def test_sdk_retries_are_disabled(self):
        with patch.dict('os.environ', {'OPENAI_BASE_URL': 'https://fixture.invalid', 'OPENAI_API_KEY': 'fixture'}), \
                patch.object(llm, 'OpenAI') as constructor:
            llm._client()
        self.assertEqual(constructor.call_args.kwargs['max_retries'], 0)

    def test_slow_502_and_timeout_are_typed_without_identical_retry(self):
        from openai import APIStatusError, APITimeoutError
        request = SimpleNamespace(url='https://fixture.invalid/chat/completions')
        errors = [APIStatusError('proxy capacity', response=SimpleNamespace(status_code=status, request=request, headers={}), body=None)
            for status in [408, 502, 504]] + [APITimeoutError(request=request)]
        for error in errors:
            client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=Mock(side_effect=error))))
            # A slow failure means a size/timeout limit: shrink the request instead of resending it.
            with patch.object(llm, 'client', return_value=client), patch.object(llm, 'QUICK_FAILURE_SECONDS', 0), \
                    patch.object(llm.time, 'sleep') as sleep:
                with self.assertRaises(llm.CapacityError):
                    llm._complete([], 'capacity-test')
            self.assertEqual(client.chat.completions.create.call_count, 1)
            sleep.assert_not_called()

    def test_json_calls_retry_a_cut_off_reply_without_reasoning(self):
        # Full 12306 33f5b9cd8d04: the spec reply was cut off three times (811 s, 707 s, a broken chunk) and the
        # whole run ended with only the template.
        from openai import APIStatusError
        request = SimpleNamespace(url='https://fixture.invalid/chat/completions')
        slow = APIStatusError('proxy', response=SimpleNamespace(status_code=502, request=request, headers={}), body=None)
        answer = SimpleNamespace(usage=None, choices=[SimpleNamespace(finish_reason='stop',
            message=SimpleNamespace(content='{"ok": true}'))])
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=Mock(side_effect=[slow, answer]))))
        with patch.object(llm, 'client', return_value=client), patch.object(llm, 'QUICK_FAILURE_SECONDS', 0), \
                patch.object(llm, '_reasoning', {}), patch.object(llm.time, 'sleep') as sleep:
            self.assertEqual(llm.ask_json('system', 'user', 'spec'), {'ok': True})
        sleep.assert_not_called()  # the reasoning reply is not resent as is
        first, second = (call.kwargs for call in client.chat.completions.create.call_args_list)
        self.assertEqual(first['extra_body'], {'thinking': {'type': 'enabled'}})
        self.assertEqual(second['extra_body'], {'thinking': {'type': 'disabled'}})
        client.chat.completions.create = Mock(side_effect=slow)
        with patch.object(llm, 'client', return_value=client), patch.object(llm, 'QUICK_FAILURE_SECONDS', 0), \
                patch.object(llm, '_reasoning', {}), patch.object(llm.time, 'sleep'), \
                self.assertRaises(llm.ModelError):
            llm.ask_json('system', 'user', 'spec')
        # once with reasoning, then twice without (each resent once): bounded, and a ModelError for the caller
        self.assertEqual(client.chat.completions.create.call_count, 5)

    def test_fast_transient_errors_retry_with_exponential_backoff(self):
        from openai import APIStatusError
        request = SimpleNamespace(url='https://fixture.invalid/chat/completions')
        def failure(status, headers=None):
            return APIStatusError('proxy', response=SimpleNamespace(status_code=status, request=request,
                headers=headers or {}), body=None)
        answer = SimpleNamespace(usage=None, choices=[SimpleNamespace(finish_reason='stop',
            message=SimpleNamespace(content='ok', tool_calls=None))])
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
            create=Mock(side_effect=[failure(502), failure(503), failure(429, {'retry-after': '7'}), answer]))))
        with patch.object(llm, 'client', return_value=client), patch.object(llm.time, 'sleep') as sleep, \
                patch.object(llm.random, 'random', return_value=0.5), patch.object(llm, 'USAGE', llm.Usage()):
            self.assertIs(llm._complete([], 'transient-test'), answer.choices[0])
            failures = llm.usage_summary()['failed_attempts_by_phase']
        # 1 s, 2 s, then the provider's Retry-After (7 s) because it is within the 20 s cap.
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [1.0, 2.0, 7.0])
        self.assertEqual(failures['other'],
            {'http_502': 1, 'http_503': 1, 'http_429': 1})
        # Still failing fast after five retries: callers get a CapacityError and shrink the scope.
        client.chat.completions.create = Mock(side_effect=failure(502))
        with patch.object(llm, 'client', return_value=client), patch.object(llm.time, 'sleep') as sleep, \
                self.assertRaises(llm.CapacityError):
            llm._complete([], 'transient-test')
        self.assertEqual(client.chat.completions.create.call_count, 1 + llm.MAX_RETRIES)
        self.assertTrue(all(0 < c.args[0] <= llm.BACKOFF_MAX for c in sleep.call_args_list))

    def test_empty_response_is_retried_instead_of_ending_the_caller(self):
        empty = SimpleNamespace(usage=None, choices=[SimpleNamespace(finish_reason='stop',
            message=SimpleNamespace(content='', tool_calls=None))])
        answer = SimpleNamespace(usage=None, choices=[SimpleNamespace(finish_reason='tool_calls',
            message=SimpleNamespace(content=None, tool_calls=[{'id': 'call'}]))])
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
            create=Mock(side_effect=[SimpleNamespace(usage=None, choices=[]), empty, answer]))))
        with patch.object(llm, 'client', return_value=client), patch.object(llm.time, 'sleep') as sleep:
            self.assertIs(llm._complete([], 'empty-test'), answer.choices[0])
        self.assertEqual(sleep.call_count, 2)


def chunk(content=None, reasoning=None, calls=None, finish=None, usage=None):
    delta = SimpleNamespace(content=content, reasoning_content=reasoning, tool_calls=calls)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta, finish_reason=finish)] if usage is None else [],
        usage=usage)


class StreamTest(unittest.TestCase):
    def call(self, index, id=None, name=None, arguments=None):
        return SimpleNamespace(index=index, id=id, function=SimpleNamespace(name=name, arguments=arguments))

    def client(self, side_effect):
        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=Mock(side_effect=side_effect))))

    def test_stream_is_assembled_into_the_non_streaming_shape(self):
        usage = SimpleNamespace(prompt_tokens=10, completion_tokens=5, prompt_cache_hit_tokens=4)
        stream = iter([chunk(reasoning='think '), chunk(reasoning='more'), chunk(content='Hel'), chunk(content='lo'),
            chunk(calls=[self.call(0, 'call_a', 'read_file', '{"pa')]), chunk(calls=[self.call(0, arguments='th":1}')]),
            chunk(finish='tool_calls'), chunk(usage=usage)])
        client = self.client([stream])
        with patch.object(llm, 'client', return_value=client), patch.object(llm, '_stream', {'supported': True}):
            choice = llm._complete([], 'stream-test', tools=[{'type': 'function'}])
        self.assertTrue(client.chat.completions.create.call_args.kwargs['stream'])
        self.assertEqual(choice.finish_reason, 'tool_calls')
        message = choice.message.model_dump(exclude_none=True)
        self.assertEqual(message['content'], 'Hello')
        self.assertEqual(message['reasoning_content'], 'think more')
        self.assertEqual(message['tool_calls'][0]['function'], {'name': 'read_file', 'arguments': '{"path":1}'})

    def test_each_call_logs_queueing_apart_from_generation_speed(self):
        # Full 12306 2644969590b7: turns of 1.5-5 tok/s; the trace could not say whether they waited or generated slowly.
        usage = SimpleNamespace(prompt_tokens=100, completion_tokens=40, prompt_cache_hit_tokens=90)
        before = llm.thread_usage()
        clock = iter([0.0, 12.0, 12.5, 14.0])  # request sent, first delta at 12 s, finished at 14 s
        stream = iter([chunk(content='a'), chunk(content='b'), chunk(finish='stop'), chunk(usage=usage)])
        with patch.object(llm, 'client', return_value=self.client([stream])), patch.object(llm, '_stream', {'s': True}), \
                patch.object(llm.time, 'monotonic', side_effect=lambda: next(clock, 14.0)), \
                patch.object(llm.log, 'record') as record, patch.object(llm.log, 'info') as info:
            llm._complete([], 'build:7', json_mode=False)
        call = next(c.kwargs for c in record.call_args_list if c.args[0] == 'model_call')
        self.assertEqual((call['first_token_seconds'], call['received_chars']), (12.0, 2))
        after = llm.thread_usage()
        self.assertEqual(after['first_token_seconds'] - before['first_token_seconds'], 12.0)
        self.assertEqual(after['stream_seconds'] - before['stream_seconds'], 2.0)
        self.assertIn('model build:7 14s (first token 12s) in 100 (cached 90) out 40 (reasoning 0) 20 tok/s stop',
            info.call_args.args[0])

    def test_disconnect_after_a_finish_frame_keeps_the_choice_without_resending(self):
        def stream(finish):
            yield chunk(calls=[self.call(0, 'c', 'read_file', '{"path":"x"}')])
            yield chunk(finish=finish)
            raise OSError('disconnected before usage')

        for finish in ('tool_calls', 'length'):
            client = self.client([stream(finish)])
            with self.subTest(finish=finish), patch.object(llm, 'client', return_value=client), \
                    patch.object(llm, 'USAGE', llm.Usage()), patch.object(llm.log, 'record') as record:
                choice = llm._complete([], 'agent:2', tools=[{'type': 'function'}])
                self.assertEqual(choice.finish_reason, finish)
                self.assertEqual(choice.message.tool_calls[0].function.arguments, '{"path":"x"}')
                client.chat.completions.create.assert_called_once()
                self.assertTrue(record.call_args.kwargs['trailer_interrupted'])
                phase = llm.usage_summary()['tokens_by_phase']['repair']
                self.assertEqual((phase['calls_without_usage'], phase['output']), (1, 0))

    def test_a_failed_stream_says_whether_any_token_arrived(self):
        with patch.object(llm, 'client', return_value=self.client([iter([chunk(content='')])])), \
                patch.object(llm, '_stream', {'s': True}), patch.object(llm, 'QUICK_FAILURE_SECONDS', 0), \
                patch.object(llm.log, 'record'), patch.object(llm.log, 'info') as info, \
                self.assertRaises(llm.CapacityError):
            llm._complete([], 'build:9')
        self.assertIn('model build:9 failed after', info.call_args.args[0])
        self.assertIn('(no token received)', info.call_args.args[0])

    def test_finish_freezes_the_action_but_retains_later_usage(self):
        usage = SimpleNamespace(prompt_tokens=10, completion_tokens=5)
        chunks = [chunk(content='ok', reasoning='plan', calls=[self.call(0, 'one', 'check', '{}')], finish='tool_calls'),
                  chunk(content='extra', calls=[self.call(1, 'two', 'finish', '{}')], finish='length'),
                  chunk(usage=usage)]
        timing = {}
        result = llm._collect(iter(chunks), timing)
        choice, = result.choices
        self.assertEqual((choice.message.content, choice.finish_reason), ('ok', 'tool_calls'))
        self.assertEqual([call.function.name for call in choice.message.tool_calls], ['check'])
        self.assertIs(result.usage, usage)
        self.assertEqual(timing['stream_chars'], {'content': 2, 'reasoning': 4, 'tool_arguments': 2})

    def test_interrupted_choice_keeps_only_text_and_character_counts(self):
        timing = {}
        with self.assertRaises(llm.StreamInterrupted) as caught:
            llm._collect(iter([chunk(content='ok', reasoning='think', calls=[self.call(0, 'one', 'check', '{}')])]), timing)
        self.assertEqual(caught.exception.partial, 'ok')
        self.assertEqual(llm._timing(0, timing)['stream_chars'], {'content': 2, 'reasoning': 5, 'tool_arguments': 2})

    def test_reject_unfinished_non_streaming_tool_calls_and_count_reported_usage(self):
        raw = response('previous text', finish=None)
        raw.choices[0].message.tool_calls = [self.call(0, 'one', 'finish', '{}')]
        with patch.object(llm, 'client', return_value=self.client([raw])), patch.object(llm, 'USAGE', llm.Usage()), \
                patch.object(llm, 'QUICK_FAILURE_SECONDS', 0):
            with self.assertRaises(llm.CapacityError) as caught:
                llm._complete([], 'agent:9', tools=[{'type': 'function'}])
            self.assertEqual(llm.usage_summary()['tokens_by_phase']['repair']['output'], 5)
        self.assertEqual(caught.exception.partial, 'previous text')

    def test_interrupted_stream_retries_fast_and_shrinks_when_slow(self):
        def broken():
            yield chunk(content='partial')
            raise OSError('connection reset')
        good = iter([chunk(content='ok'), chunk(finish='stop')])
        client = self.client([broken(), iter([chunk(content='no finish')]), good])
        with patch.object(llm, 'client', return_value=client), patch.object(llm, '_stream', {'supported': True}), \
                patch.object(llm.time, 'sleep') as sleep:
            self.assertEqual(llm._complete([], 'stream-test').message.content, 'ok')
        self.assertEqual(sleep.call_count, 2)
        client = self.client([broken()])
        with patch.object(llm, 'client', return_value=client), patch.object(llm, '_stream', {'supported': True}), \
                patch.object(llm, 'QUICK_FAILURE_SECONDS', 0), self.assertRaises(llm.CapacityError):
            llm._complete([], 'stream-test')

    def test_provider_without_streaming_falls_back(self):
        from openai import APIStatusError
        request = SimpleNamespace(url='https://fixture.invalid/chat/completions')
        rejected = APIStatusError('stream is not supported', response=SimpleNamespace(status_code=400,
            request=request, headers={}), body=None)
        answer = SimpleNamespace(usage=None, choices=[SimpleNamespace(finish_reason='stop',
            message=SimpleNamespace(content='ok', tool_calls=None))])
        client = self.client([rejected, answer])
        state = {'supported': True}
        with patch.object(llm, 'client', return_value=client), patch.object(llm, '_stream', state):
            self.assertIs(llm._complete([], 'stream-test', json_mode=False), answer.choices[0])
        self.assertFalse(state[llm.MODEL])
        self.assertNotIn('stream', client.chat.completions.create.call_args.kwargs)


class RateLimitTest(unittest.TestCase):
    def test_sliding_window_waits_for_the_oldest_start_to_expire(self):
        clock = {'now': 100.0}
        def sleep(seconds):
            clock['now'] += seconds
        limit = llm.RateLimit(2)
        with patch.object(llm.time, 'monotonic', side_effect=lambda: clock['now']), \
                patch.object(llm.time, 'sleep', side_effect=sleep) as slept:
            limit.wait(); limit.wait()
            self.assertEqual(slept.call_count, 0)
            clock['now'] += 10
            limit.wait()  # third start in the window waits until 60 s after the first
            self.assertAlmostEqual(clock['now'], 160.05)
        self.assertIsNone(llm.RateLimit(0).wait())  # unlimited on the platform


class PerModelTest(unittest.TestCase):
    def test_agent_effort_is_sent_and_a_rejected_effort_falls_back_to_the_default(self):
        from openai import APIStatusError
        request = SimpleNamespace(url='https://fixture.invalid/chat/completions')
        rejected = APIStatusError('unknown reasoning_effort high', response=SimpleNamespace(status_code=400,
            request=request, headers={}), body=None)
        answer = SimpleNamespace(usage=None, choices=[SimpleNamespace(finish_reason='stop',
            message=SimpleNamespace(content='done', tool_calls=None))])
        create = Mock(side_effect=[answer, rejected, answer, answer])
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        with patch.object(llm, 'client', return_value=client), patch.object(llm, '_reasoning', {}), \
                patch.object(llm, '_stream', {}), patch.object(llm, '_json_mode', {}), \
                patch.object(llm, '_effort_rejected', set()):
            llm._complete([{'role': 'user', 'content': 'x'}], 'agent:1', False, effort='max')
            llm._complete([{'role': 'user', 'content': 'x'}], 'agent:2', False, effort='high')
            llm._complete([{'role': 'user', 'content': 'x'}], 'agent:3', False, effort='high')
            self.assertEqual(llm._reasoning, {})  # thinking stays on
        efforts = [call.kwargs['reasoning_effort'] for call in create.call_args_list]
        self.assertEqual(efforts, ['max', 'high', llm.REASONING, llm.REASONING])

    def test_vision_model_and_per_model_reasoning_fallback(self):
        from openai import APIStatusError
        request = SimpleNamespace(url='https://fixture.invalid/chat/completions')
        rejected = APIStatusError('thinking is not supported', response=SimpleNamespace(status_code=400,
            request=request, headers={}), body=None)
        answer = SimpleNamespace(usage=None, choices=[SimpleNamespace(finish_reason='stop',
            message=SimpleNamespace(content='{"ok": 1}', tool_calls=None))])
        create = Mock(side_effect=[rejected, answer, answer])
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        with patch.object(llm, 'client', return_value=client), patch.object(llm, '_reasoning', {}), \
                patch.object(llm, '_stream', {}), patch.object(llm, '_json_mode', {}):
            llm.ask_json('s', 'u', 'vision x', model='vision-model')
            llm.ask_json('s', 'u', 'spec', model='text-model')
            self.assertEqual(llm._reasoning, {('vision-model', True): False})
        models = [call.kwargs['model'] for call in create.call_args_list]
        self.assertEqual(models, ['vision-model', 'vision-model', 'text-model'])
        self.assertNotIn('extra_body', create.call_args_list[1].kwargs)
        self.assertIn('extra_body', create.call_args_list[2].kwargs)  # the text model keeps reasoning

    def test_direct_mode_rejection_does_not_disable_thinking_for_the_same_model(self):
        from openai import APIStatusError
        rejected = APIStatusError('thinking disabled unsupported', response=SimpleNamespace(status_code=400,
            request=SimpleNamespace(url='https://fixture.invalid'), headers={}), body=None)
        create = Mock(side_effect=[rejected, response('direct'), response('repaired')])
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        with patch.object(llm, 'client', return_value=client), patch.object(llm, '_reasoning', {}):
            llm._complete([], 'draft', False, thinking=False)
            llm._complete([], 'repair', False)
        self.assertEqual([c.kwargs.get('extra_body') for c in create.call_args_list],
            [{'thinking': {'type': 'disabled'}}, None, {'thinking': {'type': 'enabled'}}])

    def test_screenshot_summary_preserves_neighbors_duplicates_and_exact_spelling(self):
        elements = ['Sidebar link: My Passengers', 'Sidebar link: My passengers', 'Sidebar link: My Passengers',
            'Status: 09:30', 'sidebar link: "A: B"', 'sidebar link:  C ',
            'Sidebar link: Home']
        descriptions = {'a': {'elements': elements}, 'b': {'elements': ['Sidebar link: Next']}}
        rendered = vision.summary(descriptions, ['a', 'b'])
        self.assertIn('- Sidebar link (each):\n  My Passengers\n  My passengers\n  My Passengers'
            '\n- Status: 09:30\n- sidebar link (each):\n  "A: B"\n   C \n- Sidebar link: Home', rendered)
        self.assertEqual(descriptions['a']['elements'], elements)
        self.assertIn('[b]\nLayout: \nElements:\n- Sidebar link: Next', rendered)
        self.assertEqual(vision._element_lines(['Departure: A', 'Departure: B', 'Departure: C']),
            '- Departure: A\n- Departure: B\n- Departure: C')
        for multiline in ['a\nb', 'b\n', 'x\u2028y']:
            items = [*elements, multiline]
            self.assertEqual(vision._element_lines(items), '\n'.join('- ' + item for item in items))

    def test_vision_turns_thinking_off_and_other_calls_keep_it(self):
        answer = SimpleNamespace(usage=None, choices=[SimpleNamespace(finish_reason='stop',
            message=SimpleNamespace(content='{"elements": []}', tool_calls=None))])
        create = Mock(return_value=answer)
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from PIL import Image
        with TemporaryDirectory() as directory, patch.object(llm, 'client', return_value=client), \
                patch.object(llm, '_reasoning', {}), patch.object(llm, '_stream', {}), patch.object(llm, '_json_mode', {}):
            Image.new('RGB', (4, 4)).save(Path(directory) / 'a.png')
            vision.describe(Path(directory), ['a.png'], Path(directory) / 'cache.json')
            llm.ask_json('s', 'u', 'spec')
        first, second = (call.kwargs for call in create.call_args_list)
        self.assertEqual(first['extra_body'], {'thinking': {'type': 'disabled'}})
        self.assertNotIn('reasoning_effort', first)
        self.assertEqual((second['extra_body'], second['reasoning_effort']), ({'thinking': {'type': 'enabled'}}, 'low'))

    def test_vision_cache_tracks_image_bytes_and_skips_external_references(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from PIL import Image
        with TemporaryDirectory() as directory, patch.object(llm, 'ask_json', side_effect=[{'page': 1}, {'page': 2}]) as model:
            root = Path(directory)
            inputs = root / 'input'
            inputs.mkdir()
            cache = root / 'vision.json'
            shot = inputs / 'ref.png'
            outside = root / 'other.png'
            Image.new('RGB', (3, 3)).save(outside)
            (inputs / 'alias.png').symlink_to(outside)
            Image.new('RGB', (4, 4)).save(shot)
            refs = ['ref.png', 'alias.png', '../other.png', str(outside)]
            for _ in range(2):
                self.assertEqual(vision.describe(inputs, refs, cache), {'ref.png': {'page': 1}})
            Image.new('RGB', (4, 4), 'red').save(shot)
            self.assertEqual(vision.describe(inputs, refs, cache), {'ref.png': {'page': 2}})
            self.assertEqual(model.call_count, 2)


class RateLimitResponseTest(unittest.TestCase):
    def test_429_waits_until_the_quota_window_resets(self):
        from datetime import datetime, timedelta, timezone
        from openai import APIStatusError
        request = SimpleNamespace(url='https://fixture.invalid/chat/completions')
        reset = (datetime.now(timezone.utc) + timedelta(seconds=30)).strftime('%Y-%m-%d %H:%M:%S')
        error = APIStatusError(f'Rate limit exceeded. Limit type: tokens. Limit resets at: {reset} UTC',
            response=SimpleNamespace(status_code=429, request=request, headers={}), body=None)
        self.assertTrue(29 <= llm._backoff(1, error) <= 32)
        # The gateway labels Beijing time (UTC+8) as UTC: a reset 20 s away reads as 8 h 20 s.
        mislabeled = (datetime.now(timezone.utc) + timedelta(hours=8, seconds=20)).strftime('%Y-%m-%d %H:%M:%S')
        shifted = APIStatusError(f'Rate limit exceeded. Limit resets at: {mislabeled} UTC',
            response=SimpleNamespace(status_code=429, request=request, headers={}), body=None)
        self.assertTrue(19 <= llm._backoff(1, shifted) <= 22)
        odd = (datetime.now(timezone.utc) + timedelta(minutes=30)).strftime('%Y-%m-%d %H:%M:%S')
        far = APIStatusError(f'Rate limit exceeded. Limit resets at: {odd} UTC',
            response=SimpleNamespace(status_code=429, request=request, headers={}), body=None)
        self.assertEqual(llm._backoff(1, far), llm.RATE_LIMIT_WAIT)
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=Mock(side_effect=error))))
        with patch.object(llm, 'client', return_value=client), patch.object(llm.time, 'sleep'), \
                patch.object(llm, '_stream', {}), self.assertRaises(llm.ModelError):
            llm._complete([], 'rate-test')
        self.assertEqual(client.chat.completions.create.call_count, 1 + llm.MAX_RETRIES + 3)


class ThreadUsageTest(unittest.TestCase):
    def test_phase_totals_keep_reported_zero_separate_from_unknown_cache(self):
        from concurrent.futures import ThreadPoolExecutor

        usage = llm.Usage()
        with patch.object(llm, 'USAGE', usage), ThreadPoolExecutor(2) as workers:
            rows = [('build:1', SimpleNamespace(prompt_tokens=90, completion_tokens=18,
                prompt_tokens_details={'cached_tokens':60}, completion_tokens_details={'reasoning_tokens':4})),
                ('acceptance:R #1', SimpleNamespace(prompt_tokens=30, completion_tokens=2, prompt_cache_hit_tokens=0)),
                ('agent:1', SimpleNamespace(prompt_tokens=15, completion_tokens=3)), ('build:2', None)]
            list(workers.map(lambda row: usage.add(row[1], 1, failed=row[1] is None, label=row[0]), rows))
            report = llm.usage_summary()
        phases = report['tokens_by_phase']
        self.assertEqual(phases['build'], {'calls':2, 'calls_without_usage':1, 'cached_input':60,
            'uncached_input':30, 'cache_unreported_input':0, 'output':18, 'reasoning':4})
        self.assertEqual(phases['acceptance']['uncached_input'], 30)
        self.assertEqual(phases['repair']['cache_unreported_input'], 15)
        self.assertEqual(report['prompt_tokens'], sum(p[k] for p in phases.values()
            for k in ('cached_input', 'uncached_input', 'cache_unreported_input')))
        self.assertEqual(report['completion_tokens'], sum(p['output'] for p in phases.values()))

    def test_background_calls_do_not_count_for_this_thread(self):
        import threading
        from types import SimpleNamespace
        start = llm.thread_usage()
        usage = SimpleNamespace(prompt_tokens=100, completion_tokens=10)
        worker = threading.Thread(target=lambda: llm.USAGE.add(usage, 1.0))
        worker.start()
        worker.join()
        self.assertEqual(llm.thread_usage()['prompt_tokens'], start['prompt_tokens'])
        llm.USAGE.add(usage, 1.0)
        self.assertEqual(llm.thread_usage()['prompt_tokens'], start['prompt_tokens'] + 100)
