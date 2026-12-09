"""Measure revision provenance separately from equal content, without model calls."""

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import acceptance, build_context, llm, requirements
from scripts import provenance_probe as probe
from scripts.acceptance_probe import measure


def draft(strong):
    details = """await expect(revision).toHaveText(id);
    await expect(history.getByRole('listitem')).toHaveText(rows);
    for(const name of rows) await expect(history.getByRole('listitem',{name,exact:true})).toHaveCount(1);"""
    return """import {test,expect,chooseOptionByLabel,expectSelectedLabel} from '../harness/acceptance_fixture.cjs';
test('ORIGIN preserve starting revision',async({page})=>{
 const plan=page.getByRole('combobox',{name:'Plan',exact:true});
 const revision=page.getByRole('region',{name:'Current revision',exact:true});
 const lesson=page.getByRole('region',{name:'Current lesson',exact:true});
 const history=page.getByRole('list',{name:'Revision history',exact:true});
 let advanced;
 async function inspect(id,title,rows){
   await expect(lesson).toHaveText(title);
   DETAILS
 }
 async function select(name){
   await chooseOptionByLabel(plan,name);
   await expect(page.getByRole('heading',{name:'Plan '+name,exact:true})).toBeVisible();
 }
 async function choose(name){
   await select(name);await page.reload();await expectSelectedLabel(plan,name);
 }
 await test.step('CREATE',async()=>{
   await page.goto('/');await page.getByRole('link',{name:'Manage plans',exact:true}).click();
   await select('Morning');
   await page.getByRole('textbox',{name:'New plan',exact:true}).fill('Afternoon');
   await page.getByRole('button',{name:'Create plan',exact:true}).click();
   await expectSelectedLabel(plan,'Morning');
 });
 await test.step('READBACK',async()=>{
   await choose('Afternoon');await inspect('v2','Practice',['v2 Practice','v1 Intro']);
 });
 await test.step('SOURCE',async()=>{
   await choose('Morning');await inspect('v2','Practice',['v2 Practice','v1 Intro']);
   await page.getByRole('textbox',{name:'Next lesson',exact:true}).fill('Fieldwork');
   await page.getByRole('button',{name:'Advance plan',exact:true}).click();
   await expect(lesson).toHaveText('Fieldwork');
   DISTINCT
   advanced=await revision.innerText();
   await inspect(advanced,'Fieldwork',[advanced+' Fieldwork','v2 Practice','v1 Intro']);
 });
 await test.step('INDEPENDENCE',async()=>{
   await choose('Afternoon');await inspect('v2','Practice',['v2 Practice','v1 Intro']);
   await choose('Morning');await inspect(advanced,'Fieldwork',[advanced+' Fieldwork','v2 Practice','v1 Intro']);
 });
});
""".replace('DETAILS', details if strong else '').replace('DISTINCT',
        "await expect(revision).not.toHaveText(/^(v1|v2|v3)$/);" if strong else '')


class ProvenanceSourceTest(unittest.TestCase):
    def test_creation_identity_scope_and_independence_remain_source_clauses(self):
        tree = probe.source_tree()
        source = requirements.prompt(tree)
        for view in (source, build_context.render_free(tree, {})):
            self.assertIn('Distinct revisions can have the same lesson.', view)
            self.assertIn("the selected plan's existing revision, including that revision's history", view)
            self.assertIn('later advancement of either plan does not move the other.', view)
            for step in tree.nodes['R'].scenarios[0]['steps']:
                self.assertIn('Step ' + step['id'], view)
                self.assertIn(step['When'], view)
        self.assertEqual(acceptance.units(tree), [('R', ['R'])])
        for mode in probe.MODES:
            self.assertNotIn(mode, source)

    def test_cli_freezes_bytes_and_keeps_failure_attribution_separate(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            file, report = root / 'draft.ts', root / 'result.json'
            original = b'// frozen\r\n// retain exact bytes\r\n'
            file.write_bytes(original)
            result = dict(draft_sha256=probe.sha(original.decode()), correct_variants_pass=True,
                outcome_polarity_matched=True, expected_failure_steps=probe.EXPECTED_FAILURES,
                assertion_review_required=True)
            args = ['probe', '--draft', str(file), '--harness', folder, '--modules', folder, '--report', str(report)]
            with patch.object(probe, 'replay', return_value=result) as replay, patch('sys.argv', args):
                with redirect_stdout(io.StringIO()):
                    probe.main()
                self.assertEqual(replay.call_args.args[0].encode(), original)
                self.assertEqual(file.read_bytes(), original)
                self.assertEqual(json.loads(report.read_text()), result)
                replay.reset_mock()
                with patch('sys.stderr', io.StringIO()), self.assertRaises(SystemExit):
                    probe.main()
                replay.assert_not_called()


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached Chromium')
class ProvenanceProbeTest(unittest.TestCase):
    def setUp(self):
        self.harness, self.modules = os.getenv('ARC_TEST_HARNESS'), os.getenv('ARC_TEST_APP_MODULES')
        if not self.harness or not self.modules:
            self.skipTest('Provide cached harness and TypeScript')
        guard = patch.object(llm, '_complete', side_effect=AssertionError('No model call'))
        guard.start()
        self.addCleanup(guard.stop)

    def test_content_observations_miss_equal_content_provenance_faults(self):
        result = probe.replay(draft(False), self.harness, self.modules)
        for mode, row in result['controls'].items():
            self.assertTrue(row['complete'], row)
            self.assertIs(row['passed'], mode not in ('linked-head', 'missing-projection'), row)
        self.assertEqual(result['controls']['linked-head']['failure']['group'], 'INDEPENDENCE')
        self.assertEqual(result['controls']['missing-projection']['failure']['group'], 'READBACK')
        self.assertIn('Current lesson', result['controls']['missing-projection']['failure']['target'])
        self.assertFalse(result['outcome_polarity_matched'])

    def test_source_observations_distinguish_identity_history_and_later_independence(self):
        result = probe.replay(draft(True), self.harness, self.modules)
        self.assertTrue(result['outcome_polarity_matched'], result)
        for mode, row in result['controls'].items():
            self.assertTrue(row['complete'], row)
            self.assertIs(row['passed'], mode in probe.MODES[:2], row)
            if mode in probe.EXPECTED_FAILURES:
                point = row['failure']
                self.assertEqual(point['group'], probe.EXPECTED_FAILURES[mode])
                self.assertEqual(point['operation'], 'toHaveText')
                self.assertIn('Revision history' if mode == 'local-history' else
                    'Current lesson' if mode in ('linked-head', 'missing-projection') else 'Current revision', point['target'])
        self.assertNotEqual(result['controls']['derived']['server_sha256'],
                            result['controls']['materialized']['server_sha256'])

    def test_identity_and_history_alone_miss_unavailable_inherited_content(self):
        # Source advancement still checks its new lesson; only the reusable
        # current-content readback is removed from this otherwise complete draft.
        without_current_readback = draft(True).replace('await expect(lesson).toHaveText(title);', '')
        result = measure(without_current_readback, self.harness, self.modules, tree=probe.source_tree(),
                         modes=('derived', 'materialized', 'missing-projection'), server_template=probe.SERVER)
        self.assertTrue(all(row['complete'] and row['passed'] for row in result['controls'].values()), result)
        self.assertTrue(result['assertion_review_required'])


if __name__ == '__main__':
    unittest.main()
