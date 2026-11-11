"""Completed module files survive malformed, truncated and failed follow-up responses."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import codegen, files, llm, requirements, spec
from scripts.dry_scaffold import SAMPLE_SPEC


def choice(text, finish='stop'):
    return SimpleNamespace(message=SimpleNamespace(content=text), finish_reason=finish)


class PartialOutputTest(unittest.TestCase):
    def test_salvages_safe_complete_blocks_without_touching_bad_paths(self):
        text = ('=== FILE: good.ts\ncomplete\n=== END FILE\n'
            '=== FILE: ../escape.ts\nbad\n=== END FILE\n'
            '=== FILE: denied.ts\nbad\n=== END FILE\n=== FILE: pending.ts\npartial')
        accepted, rejected = files.collect_blocks(text, lambda p: p != 'denied.ts')
        self.assertEqual(accepted, {'good.ts': 'complete\n'})
        self.assertEqual(len(rejected), 3)

    def test_truncated_response_retains_complete_file_and_requests_only_missing(self):
        value = deepcopy(SAMPLE_SPEC)
        module = value['modules'][1]
        paths = spec.module_files(module, value)
        with TemporaryDirectory() as directory:
            output = Path(directory)
            collector = codegen._Collector(value, module, output)
            first = files.format_blocks({paths[0]: 'saved backend'}) + f'\n=== FILE: {paths[1]}\npartial'
            second = files.format_blocks({path: 'completed page' for path in paths[1:]})
            with patch.object(llm, '_complete', side_effect=[choice(first, 'length'), choice(second)]) as call, \
                    patch.object(llm.log, 'record') as trace:
                result = llm.ask_text('system', 'user', 'partial', collector, preserve_partial=True)
            self.assertEqual(set(result), set(paths))
            self.assertEqual((output / paths[0]).read_text(), 'saved backend\n')
            feedback = call.call_args_list[1].args[0][-1]['content']
            self.assertIn('Return only', feedback)
            self.assertNotIn('saved backend', feedback)
            self.assertTrue(any(c.args[0] == 'rejected_response' for c in trace.call_args_list))

    def test_broken_stream_keeps_complete_files_before_shrinking(self):
        # Full prestashop c2dbad5266ca lost two whole modules to streams broken after 8-17 minutes.
        value = deepcopy(SAMPLE_SPEC)
        module = value['modules'][1]
        paths = spec.module_files(module, value)
        broken = llm.CapacityError('stream interrupted')
        broken.partial = files.format_blocks({paths[0]: 'saved before the drop'}) + f'\n=== FILE: {paths[1]}\nhalf'
        with TemporaryDirectory() as directory:
            output = Path(directory)
            collector = codegen._Collector(value, module, output)
            with patch.object(llm, '_complete', side_effect=broken), self.assertRaises(llm.CapacityError):
                llm.ask_text('system', 'user', 'broken', collector, preserve_partial=True)
            self.assertEqual((output / paths[0]).read_text(), 'saved before the drop\n')
            self.assertFalse((output / paths[1]).exists())
            self.assertNotIn(paths[0], collector.missing())

    def test_stream_drop_carries_the_text_received(self):
        def chunks():
            yield SimpleNamespace(usage=None, choices=[SimpleNamespace(finish_reason=None,
                delta=SimpleNamespace(content='=== FILE: a.ts\nx\n=== END FILE\n', tool_calls=None))])
            raise ConnectionError('reset')
        with self.assertRaises(llm.StreamInterrupted) as caught:
            llm._collect(chunks())
        self.assertIn('=== END FILE', caught.exception.partial)

    def test_provider_failure_then_module_retry_reuses_saved_files(self):
        value = deepcopy(SAMPLE_SPEC)
        module = value['modules'][1]
        tree = requirements.load(Path(__file__).resolve().parents[1] / 'input')
        paths = spec.module_files(module, value)
        with TemporaryDirectory() as directory:
            output = Path(directory)
            with patch.object(llm, '_complete', side_effect=[choice(files.format_blocks({paths[0]: 'retained'})),
                    llm.ModelError('request failed')]):
                with self.assertRaises(llm.ModelError):
                    codegen.generate_module(value, module, tree, {}, output)
            self.assertEqual((output / paths[0]).read_text(), 'retained\n')
            with patch.object(llm, '_complete', return_value=choice(files.format_blocks(
                    {path: 'page' for path in paths[1:]}))) as call:
                result = codegen.generate_module(value, module, tree, {}, output)
            self.assertEqual(set(result), set(paths))
            self.assertIn('Return ONLY these missing files', call.call_args.args[0][1]['content'])
            self.assertEqual((output / paths[0]).read_text(), 'retained\n')

    def test_reasoning_usage_is_a_subset_not_extra_completion(self):
        usage = SimpleNamespace(prompt_tokens=20, completion_tokens=30,
            completion_tokens_details=SimpleNamespace(reasoning_tokens=12))
        counter = llm.Usage()
        counter.add(usage, 1)
        self.assertEqual(counter.totals['completion_tokens'], 30)
        self.assertEqual(counter.totals['reasoning_tokens'], 12)
        self.assertEqual(llm.reasoning_tokens(SimpleNamespace()), 0)
