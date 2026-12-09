"""Unfinished argument syntax is bounded evidence, not an executable tool call."""

import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import llm, stream_diagnostics
from tests.test_llm import chunk


class ArgumentDiagnosticTest(unittest.TestCase):
    def counts(self, arguments):
        result = stream_diagnostics.argument_counts(len(arguments), iter(arguments))
        self.assertEqual(sum(result[key] for key in ('objects', 'other_values', 'invalid_json', 'uninspected')),
                         result['slots'])
        return result

    def test_counts_syntax_without_converting_numbers_or_validating_tool_fields(self):
        objects = ['{}', '{"n":' + '9' * 5000 + '}', '{"n":1e999999}', '{"x":1,"x":2}']
        values = ['[]', 'null', '"NaN"']
        result = self.counts(objects + values + ['{"n":NaN}'])
        self.assertEqual(result, dict(slots=8, objects=4, other_values=3, invalid_json=1, uninspected=0))
        self.assertEqual(self.counts(['{"n":Infinity}', '{"n":-Infinity}', '{"n":', '', '{} trailing'])['invalid_json'], 5)

    def test_slot_and_total_character_limits_skip_whole_values(self):
        read = []
        def values():
            for index in range(10):
                read.append(index)
                yield '{}'
        result = stream_diagnostics.argument_counts(10, values())
        self.assertEqual(read, list(range(8)))
        self.assertEqual((result['objects'], result['uninspected']), (8, 2))
        exact = '{"value":"' + '界' * (stream_diagnostics.MAX_CHARACTERS - len('{"value":""}') - 2) + '"}'
        oversized = exact + '   '
        parse = json.loads
        with patch.object(stream_diagnostics.json, 'loads', wraps=parse) as decoder:
            result = self.counts([oversized, exact, '{}', '[]', None])
        self.assertEqual((result['objects'], result['invalid_json'], result['uninspected']), (2, 0, 3))
        self.assertEqual([len(call.args[0]) for call in decoder.call_args_list],
                         [stream_diagnostics.MAX_CHARACTERS - 2, 2])
        self.assertGreater(len(exact.encode('utf-8')), stream_diagnostics.MAX_CHARACTERS)

    def test_resource_and_reader_failures_remain_uninspected(self):
        for error in (RecursionError('parser depth'), MemoryError('private diagnostic payload')):
            with self.subTest(error=type(error).__name__), patch.object(stream_diagnostics.json, 'loads', side_effect=error):
                self.assertEqual(self.counts(['{}'])['uninspected'], 1)
        def interrupted():
            yield '{}'
            raise RuntimeError('private reader failure')
        result = stream_diagnostics.argument_counts(3, interrupted())
        self.assertEqual(result, dict(slots=3, objects=1, other_values=0, invalid_json=0, uninspected=2))

    def test_parser_failure_cannot_replace_the_transport_error_or_partial_source(self):
        timing = {}
        def stream():
            call = SimpleNamespace(index=0, id='fixture', function=SimpleNamespace(name='finish', arguments='{}'))
            yield chunk(content='source prefix', calls=[call])
            raise OSError('original transport failure')
        with patch.object(stream_diagnostics.json, 'loads', side_effect=MemoryError('private parser failure')):
            with self.assertRaisesRegex(llm.StreamInterrupted, 'original transport failure') as stopped:
                llm._collect(stream(), timing)
        self.assertEqual(stopped.exception.partial, 'source prefix')
        self.assertEqual(timing['interrupted_tool_arguments'],
                         dict(slots=1, objects=0, other_values=0, invalid_json=0, uninspected=1))


if __name__ == '__main__':
    unittest.main()
