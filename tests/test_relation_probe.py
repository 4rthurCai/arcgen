"""A scope witness must follow the selected source; handwritten tests are not author evidence."""

import json
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import llm
from scripts import relation_probe as probe


def draft(policy, strong):
    assertions = ('const items=page.getByRole("list",{name:"Effective lessons",exact:true}).getByRole("listitem");'
                  f'await expect(items).toHaveText({json.dumps(probe.EXPECTED[policy])});') if strong else ''
    return """import {test,expect,chooseOptionByLabel,expectSelectedLabel} from '../harness/acceptance_fixture.cjs';
test('VIEW selected plan',async({page})=>{
 await test.step('SELECT',async()=>{
   await page.goto('/');await page.getByRole('link',{name:'Review plan',exact:true}).click();
   await chooseOptionByLabel(page.getByRole('combobox',{name:'Plan',exact:true}),'Morning');
   await expectSelectedLabel(page.getByRole('combobox',{name:'Plan',exact:true}),'Morning');
 });
 await test.step('READBACK',async()=>{
   await page.reload();await expectSelectedLabel(page.getByRole('combobox',{name:'Plan',exact:true}),'Morning');
   ASSERTIONS
 });
});
""".replace('ASSERTIONS', assertions)


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached Chromium')
class RelationProbeTest(unittest.TestCase):
    def setUp(self):
        self.harness = os.getenv('ARC_TEST_HARNESS')
        self.modules = os.getenv('ARC_TEST_APP_MODULES')
        if not self.harness or not self.modules:
            self.skipTest('Provide cached harness and TypeScript')
        guard = patch.object(llm, '_complete', side_effect=AssertionError('No model call'))
        guard.start()
        self.addCleanup(guard.stop)

    def test_selection_readback_alone_accepts_both_wrong_membership_views(self):
        result = probe.replay(draft('inherited', False), self.harness, self.modules)
        self.assertTrue(all(row['passed'] is True for row in result['controls'].values()), result)
        self.assertFalse(result['outcome_polarity_matched'])

    def test_each_explicit_source_scope_accepts_its_correct_implementations_only(self):
        for policy in probe.POLICIES:
            with self.subTest(policy=policy):
                result = probe.replay(draft(policy, True), self.harness, self.modules, policy)
                self.assertTrue(result['outcome_polarity_matched'], result)
                self.assertTrue(all(row['complete'] for row in result['controls'].values()))
                self.assertEqual(len(result['failures_in_readback']), 2)
                for mode in probe.POLICIES.keys() - {policy}:
                    point = result['controls'][mode]['failure']
                    self.assertEqual(point['operation'], 'toHaveText')
                    self.assertIn('Effective lessons', point['target'])


class RelationProbeCLITest(unittest.TestCase):
    def test_cli_preserves_frozen_newlines_and_exposes_review_limitations(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            draft_path, report = root / 'draft.ts', root / 'result.json'
            original = b'// frozen draft\r\n// retain CRLF\r\n'
            draft_path.write_bytes(original)
            observed = {}
            def replay(text, *args):
                observed['text'] = text
                return dict(policy='inherited', draft_sha256=probe.sha(text), correct_variants_pass=True,
                            outcome_polarity_matched=True, failures_in_readback=[], assertion_review_required=True)
            output = io.StringIO()
            with patch.object(probe, 'replay', side_effect=replay), redirect_stdout(output), patch('sys.argv',
                    ['probe', '--draft', str(draft_path), '--harness', folder, '--modules', folder, '--report', str(report)]):
                probe.main()
            self.assertEqual(observed['text'].encode(), original)
            self.assertEqual(draft_path.read_bytes(), original)
            summary = json.loads(output.getvalue())
            self.assertTrue(summary['assertion_review_required'])
            self.assertEqual(summary['failures_in_readback'], [])
