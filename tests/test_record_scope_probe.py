"""Source-derived type coverage, separate from enumerated scenario scores."""

from copy import deepcopy
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from arcgen import acceptance, requirements
from scripts import record_scope_probe as probe
from scripts.acceptance_probe import measure


HEADER = """import {test,expect,chooseOptionByLabel,expectSelectedLabel} from '../harness/acceptance_fixture.cjs';
async function openDetail(page,collection,heading){
 await page.getByRole('link',{name:collection,exact:true}).click();
 await expect(page.getByRole('heading',{name:collection,exact:true})).toBeVisible();
 await page.getByRole('link',{name:'Gauge A',exact:true}).click();
 await expect(page.getByRole('heading',{name:heading,exact:true})).toBeVisible();
}
async function choose(page,label){
 await chooseOptionByLabel(page.getByLabel('Choose window',{exact:true}),label);
 await expect(page.getByRole('status')).toHaveText('Scheduled');
}
"""


def manifest(variant='normative'):
    tree = probe.source_tree(variant)
    return {'source_sha256': probe.source_input(variant)['source_sha256'], 'unresolved': [], 'checks': [
        {'id': 'RULE-1', 'rule': {'owner': 'SCHEDULE', 'quote': tree.nodes['SCHEDULE'].text},
         'support': [{'owner': 'R', 'quote': tree.nodes['R'].text}],
         'precondition': 'Assign Morning to the calibration record, then open the distinct maintenance record.',
         'trigger': 'After verifying its editor is available, choose Evening on maintenance details.',
         'observation': 'The editor exists; Evening survives maintenance reload, and calibration still has Morning.',
         'gap': 'The enumerated scenario assigns only a calibration record and never observes the other type.'}]}


def scenario_draft():
    return HEADER + """test('SCHEDULE-EXAMPLE assign calibration',async({page})=>{
 await test.step('ASSIGN',async()=>{
  await page.goto('/');await openDetail(page,'Calibration records','Calibration record - Gauge A');
  await choose(page,'Morning');await expect(page.getByRole('region',{name:'Scheduled window',exact:true})).toHaveText('Morning');
  await page.reload();await expect(page.getByRole('region',{name:'Scheduled window',exact:true})).toHaveText('Morning');
 });
});"""


def diagnostic_draft():
    return HEADER + """test('RULE-1 schedule each record type independently',async({page})=>{
 await test.step('SETUP',async()=>{
  await page.goto('/');await openDetail(page,'Calibration records','Calibration record - Gauge A');
  await choose(page,'Morning');await page.reload();
  await expect(page.getByRole('region',{name:'Scheduled window',exact:true})).toHaveText('Morning');
  await page.getByRole('link',{name:'Home',exact:true}).click();
  await openDetail(page,'Maintenance work orders','Maintenance work order - Gauge A');
 });
 await test.step('OBSERVE',async()=>{
  await expect(page.getByLabel('Choose window',{exact:true})).toBeVisible();
 });
 await test.step('TRIGGER',async()=>{
  await choose(page,'Evening');
  await expect(page.getByRole('region',{name:'Scheduled window',exact:true})).toHaveText('Evening');
 });
 await test.step('SETUP',async()=>{
  await page.reload();await expect(page.getByRole('heading',{name:'Maintenance work order - Gauge A',exact:true})).toBeVisible();
 });
 await test.step('OBSERVE',async()=>{
  await expect(page.getByRole('region',{name:'Scheduled window',exact:true})).toHaveText('Evening');
  await expectSelectedLabel(page.getByLabel('Choose window',{exact:true}),'Evening');
 });
 await test.step('SETUP',async()=>{
  await page.getByRole('link',{name:'Home',exact:true}).click();
  await openDetail(page,'Calibration records','Calibration record - Gauge A');
 });
 await test.step('OBSERVE',async()=>{
  await expect(page.getByRole('region',{name:'Scheduled window',exact:true})).toHaveText('Morning');
 });
});"""


class RecordScopeInputTest(unittest.TestCase):
    def test_source_export_contains_only_public_requirements_and_supported_scope(self):
        before = probe.source_tree()
        result = subprocess.run([sys.executable, probe.__file__, '--source'], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), probe.source_input())
        self.assertEqual(json.loads(result.stdout)['source'], requirements.prompt(before))
        self.assertIn('both calibration-record and maintenance-work-order', result.stdout)
        self.assertIn('changing either one never changes the other', result.stdout)
        scenarios = [s for n in before.nodes.values() for s in n.scenarios]
        self.assertEqual([s['id'] for s in scenarios], ['SCHEDULE-EXAMPLE'])
        step, = scenarios[0]['steps']
        self.assertIn('open Calibration records', step['When'])
        self.assertNotIn('Maintenance', step['When'])
        self.assertIn('after reload', step['Then'])
        for hidden in (*probe.MODES, 'DatabaseSync', 'server_sha256'):
            self.assertNotIn(hidden, result.stdout)
        cited = probe.rules.validate_manifest(manifest(), before)['RULE-1']
        self.assertEqual([r['owner'] for r in cited], ['SCHEDULE', 'R'])

    def test_counterfactual_sources_do_not_silently_retain_both_type_edit_obligations(self):
        hashes = set()
        for variant in probe.VARIANTS:
            tree = probe.source_tree(variant)
            payload = probe.source_input(variant)
            hashes.add(payload['source_sha256'])
            self.assertEqual(payload['source_sha256'], probe.sha(requirements.prompt(tree)))
            self.assertEqual(len(tree.nodes['SCHEDULE'].scenarios), 1)
            if variant == 'second-read-only':
                self.assertIn('read-only and do not expose', payload['source'])
                self.assertNotIn('Each of those detail pages exposes', payload['source'])
            elif variant == 'either-page':
                self.assertIn('No fixed placement is required', payload['source'])
                self.assertNotIn('choose Morning', payload['source'])
                self.assertNotIn('Each of those detail pages exposes', payload['source'])
        self.assertEqual(len(hashes), 3)

    def test_counterfactual_runtime_is_not_inferred_from_normative_controls(self):
        for variant in probe.VARIANTS[1:]:
            plan = manifest(variant)
            with patch.object(acceptance, '_execute') as execute, self.assertRaisesRegex(ValueError, 'source-only'):
                probe.replay(plan, diagnostic_draft(), None, None, variant=variant)
            execute.assert_not_called()
            plan['checks'] = []
            plan['unresolved'] = ['No reviewed diagnostic/runtime pair is selected for this source.']
            with patch.object(acceptance, '_execute') as execute:
                result = probe.replay(plan, '', None, None, variant=variant)
            execute.assert_not_called()
            self.assertEqual(result['status'], 'not_run')
            self.assertEqual(result['controls'], {})
            self.assertTrue(result['semantic_review_required'])

    def test_generic_runner_refuses_duplicate_or_empty_control_sets(self):
        for modes in [(), ('shared-table', 'shared-table'), ('',), 'shared-table']:
            with self.subTest(modes=modes), patch.object(acceptance, '_execute') as execute, \
                    self.assertRaisesRegex(ValueError, 'distinct, nonempty'):
                probe.rules.replay_controls(manifest(), diagnostic_draft(), None, None,
                    tree=probe.source_tree(), modes=modes, server_template=probe.SERVER)
            execute.assert_not_called()


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached Chromium')
class RecordScopeBrowserTest(unittest.TestCase):
    def setUp(self):
        self.harness, self.modules = os.getenv('ARC_TEST_HARNESS'), os.getenv('ARC_TEST_APP_MODULES')
        if not self.harness or not self.modules:
            self.skipTest('provide cached harness and app modules')

    def test_additional_description_diagnostic_rejects_faults_missed_by_original_scenario(self):
        tree = probe.source_tree()
        before = deepcopy((tree, acceptance.SUITES, acceptance.REPORTS))
        original = measure(scenario_draft(), self.harness, self.modules, tree=tree,
                           modes=probe.MODES, server_template=probe.SERVER)
        self.assertTrue(all(row['complete'] and row['passed'] for row in original['controls'].values()), original)
        result = probe.replay(manifest(), diagnostic_draft(), self.harness, self.modules)
        self.assertEqual(result['source_scenarios'], ['SCHEDULE-EXAMPLE'])
        self.assertEqual(result['status'], 'observed')
        for mode, control in result['controls'].items():
            self.assertEqual(control['server_sha256'], original['controls'][mode]['server_sha256'])
            row = control['diagnostics']['RULE-1']
            if mode in probe.MODES[:2]:
                self.assertEqual(row, {'status': 'draft_passed', 'observation_verified': False})
            else:
                self.assertEqual(row['status'], 'observation_failed', (mode, row))
                self.assertEqual(row['failure']['group'], 'OBSERVE')
                operation = 'toBeVisible' if mode == 'missing-maintenance' else 'toHaveText'
                self.assertEqual(row['failure']['operation'], operation, row)
                self.assertIn('Choose window' if mode == 'missing-maintenance' else 'Scheduled window',
                              str(row['failure']['target']))
                if mode != 'missing-maintenance':
                    expected, actual = ('Evening', 'Unassigned') if mode == 'transient-maintenance' else ('Morning', 'Evening')
                    self.assertIn(f'Expected: "{expected}"', row['message'])
                    self.assertIn(f'Received: "{actual}"', row['message'])
        self.assertEqual((tree, acceptance.SUITES, acceptance.REPORTS), before)

    def test_wrong_page_setup_does_not_establish_a_business_failure(self):
        draft = diagnostic_draft().replace("'Maintenance work orders','Maintenance work order - Gauge A'",
                                           "'Maintenance work orders','Different record'")
        result = probe.replay(manifest(), draft, self.harness, self.modules, modes=('shared-table',))
        row = result['controls']['shared-table']['diagnostics']['RULE-1']
        self.assertEqual(row['status'], 'unverified')
        self.assertEqual(row['failure']['group'], 'SETUP')


if __name__ == '__main__':
    unittest.main()
