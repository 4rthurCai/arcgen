"""Verify the scope measurement with neutral drafts, not a model-quality claim."""

import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import acceptance, build_context, llm, requirements
from scripts import applicability_probe as probe


DRAFT = """import {test,expect,chooseOptionByLabel} from '../harness/acceptance_fixture.cjs';
async function limits(page) {
 await expect(page.getByRole('region',{name:'Limits',exact:true}).getByRole('paragraph'))
  .toHaveText(['Minimum: 20','Maximum: 40']);
}
async function saved(page,value) {
 await expect(page.getByRole('region',{name:'Saved reading',exact:true})).toHaveText(String(value));
}
async function outcome(page,status,value) {
 await saved(page,value);await limits(page);
 if(status) {
  await expect(page.getByRole('status')).toHaveText(status);
  await expect(page.getByRole('alert')).toHaveCount(0);
 } else {
  await expect(page.getByRole('alert')).toHaveText('Reading must stay within 20 and 40.');
  await expect(page.getByRole('status')).toHaveCount(0);
 }
}
async function submit(page,mode,approved,value) {
 await chooseOptionByLabel(page.getByRole('combobox',{name:'Entry mode',exact:true}),mode);
 await page.getByRole('checkbox',{name:'Override approved',exact:true}).setChecked(approved);
 await page.getByRole('textbox',{name:'Reading',exact:true}).fill(String(value));
 await page.getByRole('button',{name:'Submit reading',exact:true}).click();
}
test('SCOPE source decisions',async({page})=>{
 await test.step('OPEN',async()=>{
  await page.goto('/');await page.getByRole('link',{name:'Open readings',exact:true}).click();
  await limits(page);await saved(page,30);
 });
 await test.step('DIRECT',async()=>{
  await submit(page,'Direct',true,43);await outcome(page,'',30);
  await page.reload();await outcome(page,'',30);
 });
 await test.step('UNAPPROVED',async()=>{
  await submit(page,'Reviewed batch',false,43);await outcome(page,'',30);
  await page.reload();await outcome(page,'',30);
 });
 await test.step('ELIGIBLE',async()=>{
  await submit(page,'Reviewed batch',true,43);await outcome(page,'Approved extension saved',43);
  await page.reload();await outcome(page,'Approved extension saved',43);
 });
 await test.step('HIGH',async()=>{
  await submit(page,'Reviewed batch',true,46);await outcome(page,'',43);
  await page.reload();await outcome(page,'',43);
 });
 await test.step('LOW',async()=>{
  await submit(page,'Reviewed batch',true,19);await outcome(page,'',43);
  await page.reload();await outcome(page,'',43);
 });
 await test.step('ORDINARY',async()=>{
  await submit(page,'Reviewed batch',true,35);await outcome(page,'Reading saved',35);
  await page.reload();await outcome(page,'Reading saved',35);
 });
});
"""


class ApplicabilitySourceTest(unittest.TestCase):
    def test_complete_qualifier_and_each_step_survive_both_source_views(self):
        tree = probe.source_tree()
        source = requirements.prompt(tree)
        build = build_context.render_free(tree, {})
        qualifier = ('A reading above Maximum is accepted if and only if Entry mode is Reviewed batch, '
            'Override approved is checked, and the reading is no greater than Maximum plus 5.')
        for view in (source, build):
            self.assertIn(qualifier, view)
            for step in tree.nodes['R'].scenarios[0]['steps']:
                self.assertIn('Step ' + step['id'], view)
                self.assertIn(step['When'], view)
        self.assertEqual(acceptance.units(tree), [('R', ['R'])])
        self.assertNotIn('bounds-only', source)
        self.assertNotIn('message-only', source)

    def test_cli_preserves_frozen_bytes_and_evidence(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            draft, report = root / 'draft.ts', root / 'result.json'
            original = b'// frozen\r\n// separate author input\r\n'
            draft.write_bytes(original)
            result = dict(draft_sha256=probe.sha(original.decode()), correct_variants_pass=True,
                failure_steps={}, expected_failure_steps_matched=True, assertion_review_required=True)
            args = ['probe', '--draft', str(draft), '--harness', folder, '--modules', folder, '--report', str(report)]
            with patch.object(probe, 'replay', return_value=result) as replay, patch('sys.argv', args):
                with redirect_stdout(io.StringIO()):
                    probe.main()
                self.assertEqual(replay.call_args.args[0].encode(), original)
                self.assertEqual(draft.read_bytes(), original)
                self.assertEqual(json.loads(report.read_text()), result)
                replay.reset_mock()
                with patch('sys.stderr', io.StringIO()), self.assertRaises(SystemExit):
                    probe.main()
                replay.assert_not_called()

    def test_failure_step_punctuation_and_incomplete_or_ambiguous_evidence(self):
        def measured(title):
            return {'correct_variants_pass':True, 'controls':{mode:{'passed':mode in probe.MODES[:2],
                'complete':True, 'failure':{'operation':'toHaveText', 'group':title(probe.EXPECTED_FAILURES.get(mode, 'OPEN'))}}
                for mode in probe.MODES}}
        for title in (lambda sid:sid + ': decision', lambda sid:'When ' + sid + ' decision'):
            with patch.object(probe, 'measure', return_value=measured(title)):
                result = probe.replay('frozen', '/unused', '/unused')
            self.assertTrue(result['expected_failure_steps_matched'], result)
        for point in ({'operation':'toHaveText','group':'DIRECT / ELIGIBLE'},
                      {'operation':'click','group':'DIRECT'}, {'operation':'toHaveText','group':'INNER'}):
            value = measured(lambda sid:sid)
            value['controls']['bounds-only']['failure'] = point
            with patch.object(probe, 'measure', return_value=value):
                self.assertFalse(probe.replay('frozen', '/unused', '/unused')['expected_failure_steps_matched'])
        value = measured(lambda sid:sid)
        value['controls']['bounds-only']['complete'] = False
        with patch.object(probe, 'measure', return_value=value):
            self.assertFalse(probe.replay('frozen', '/unused', '/unused')['expected_failure_steps_matched'])


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached Chromium')
class ApplicabilityProbeTest(unittest.TestCase):
    def test_scope_contrasts_reject_broadened_missing_and_feedback_only_rules(self):
        harness, modules = os.getenv('ARC_TEST_HARNESS'), os.getenv('ARC_TEST_APP_MODULES')
        if not harness or not modules:
            self.skipTest('Provide cached harness and TypeScript')
        with patch.object(llm, '_complete', side_effect=AssertionError('No model call')):
            result = probe.replay(DRAFT, harness, modules)
        self.assertTrue(result['expected_failure_steps_matched'], result)
        for mode in probe.MODES:
            row = result['controls'][mode]
            self.assertTrue(row['complete'], row)
            self.assertIs(row['passed'], mode in probe.MODES[:2], row)
            if mode in probe.EXPECTED_FAILURES:
                self.assertEqual(row['failure']['operation'], 'toHaveText')
                self.assertIn('Saved reading', row['failure']['target'])
        self.assertNotEqual(result['controls']['predicate']['server_sha256'],
                            result['controls']['decision-table']['server_sha256'])


if __name__ == '__main__':
    unittest.main()
