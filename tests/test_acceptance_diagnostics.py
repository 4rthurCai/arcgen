"""Author evidence must explain candidate rejection without changing recovery."""

import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, acceptance_diagnostics, llm, log
from arcgen.agent_tools import Tools
from arcgen.requirements import Requirement, Tree


HEADER = "import {test, expect} from '../harness/acceptance_fixture.cjs';\n"


class DiagnosticBoundsTest(unittest.TestCase):
    def test_diagnostics_are_bounded_redacted_and_identify_only_assigned_ids(self):
        secret = 'temporary-credential-placeholder'
        long_id = 'assigned-' + 'x' * 200
        assigned = [long_id, *[f'S-{i}' for i in range(10)]]
        with patch.dict(os.environ, OPENAI_API_KEY=secret), patch.object(log, 'record') as trace:
            notes = acceptance_diagnostics.ValidationNotes('group-' + secret + 'x' * 200, assigned, limit=2)
            for _ in range(3):
                notes.record('source_binding', 'candidate-1', [*assigned, secret], secret + '\ud800' + 'x' * 900)
            notes.record('source_binding', 'candidate-2\ud800', [long_id], 'invalid source ID')
            for i in range(10):
                notes.record('source_binding', f'candidate-{i + 3}', assigned, 'another failure')
        events = trace.call_args_list
        self.assertEqual([call.args[0] for call in events],
            ['acceptance_validation', 'acceptance_validation', 'acceptance_validation_limit'])
        first = events[0].kwargs
        self.assertEqual(first['candidate_sha256'], hashlib.sha256(b'candidate-1').hexdigest())
        self.assertEqual((first['unassigned_count'], first['omitted_scenario_count']), (1, 3))
        self.assertTrue(first['scenario_labels_shortened'])
        self.assertTrue(all(len(sid) <= 160 for sid in first['scenarios']))
        self.assertLessEqual(len(first['reason']), 600)
        serialized = json.dumps([call.kwargs for call in events], ensure_ascii=False).encode('utf-8')
        self.assertNotIn(secret.encode(), serialized)
        self.assertNotIn(b'candidate-1', serialized)


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for real draft listing')
class AuthorEvidenceTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix='arc-author-evidence-')
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached application and harness dependencies')
        (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        acceptance.setup(self.out)
        (self.out / '.arcgen/harness/node_modules').symlink_to(Path(harness).resolve() / 'node_modules')
        self.addCleanup(lambda: acceptance.SUITES.pop(str(self.out.resolve()), None))

    def test_rejected_candidates_are_distinct_from_final_coverage_and_trace_failure_is_nonfatal(self):
        for bad_kind, expected_stage in [('binding', 'source_binding'), ('assertion', 'source_assertion'),
                                         ('value', 'draft_validation')]:
            snapshots = []
            for repaired, broken_trace in ((False, False), (False, True), (True, False)):
                with self.subTest(kind=bad_kind, repaired=repaired, broken_trace=broken_trace):
                    steps = bad_kind == 'assertion'
                    scenarios = [{'id': sid, **({'steps': [{'id': 'STEP-' + sid,
                        'Given': 'The workspace is open.', 'When': 'Read the workspace.',
                        'Then': 'Its main area is visible.'}]} if steps else {})} for sid in ('A', 'B')]
                    tree = Tree('R', {'R': Requirement('R', 'Workspace', '', None, scenarios=scenarios)})
                    def declaration(sid, bad=False):
                        check = "await expect(page.getByRole('main')).toBeVisible();"
                        if bad:
                            check = {'binding': "await expect(page.bySource('unknown:3')).toBeVisible();",
                                'assertion': "await page.goto('/');",
                                'value': "await expect(Promise.resolve(page.getByRole('main'))).toBeVisible();"}[bad_kind]
                        if steps:
                            check = f"await test.step('STEP-{sid}', async () => {{ {check} }});"
                        return f"test('{sid} reads', async ({{page}}) => {{\n  {check}\n}});\n"
                    first = HEADER + declaration('A') + declaration('B', True)
                    second = HEADER + (declaration('A') if steps else '') + declaration('B', not repaired)
                    replies = iter([first, second])
                    def response(*args, **kwargs):
                        return SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=next(replies)))
                    events = []
                    def record(event, **fields):
                        if event.startswith('acceptance_validation'):
                            if broken_trace:
                                raise OSError('simulated full trace volume')
                            events.append(fields)
                    with patch.object(llm, '_complete', side_effect=response) as model, \
                            patch.object(log, 'record', side_effect=record):
                        report = acceptance.generate(tree, self.out, SimpleNamespace(result=lambda:{'ok': True}), workers=1)
                    self.assertEqual(model.call_count, 2)
                    self.assertEqual(report['listed'], 2 if repaired else 1, report)
                    self.assertEqual(report.get('unlisted', []), [] if repaired else ['B'])
                    if not broken_trace:
                        self.assertTrue(any(event.get('stage') == expected_stage and event['scenarios'] == ['B']
                            for event in events), events)
                    source = '\n'.join(acceptance.suite(self.out).values())
                    self.assertIn(declaration('A'), source)
                    if not repaired:
                        snapshots.append(source)
                    state = Tools(self.out, {'free': True}, tree, {'passed':0, 'total':0, 'tests':{}}, lambda:1000)
                    for path in ('.arcgen/trace.jsonl', '.arcgen/acceptance-generation.json'):
                        with self.assertRaisesRegex(ValueError, 'hidden'):
                            state.read_file(path)
            self.assertEqual(snapshots[0], snapshots[1])


if __name__ == '__main__':
    unittest.main()
