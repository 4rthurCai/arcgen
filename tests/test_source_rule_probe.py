"""Neutral source and isolated diagnostic controls, not model-discovery evidence."""

from copy import deepcopy
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from arcgen import acceptance, requirements
from scripts import source_rule_probe as probe
from scripts.acceptance_probe import measure
from tests.test_review_lifecycle_probe import HEADER


def manifest(variant='normative'):
    tree = probe.source_tree(variant)
    return {'source_sha256': probe.source_input(variant)['source_sha256'], 'unresolved': [], 'checks': [
        {'id': f'RULE-{index}', 'rule': {'owner': sid, 'quote': tree.nodes[sid].text},
         'support': [{'owner': 'R', 'quote': tree.nodes['R'].text}],
         'precondition': 'Approve initial Maple, then initial Cedar in this workspace.',
         'trigger': 'Save Updated Cedar as its next revision.',
         'observation': 'After reload, check the source-defined current eligibility, historical approval and note '
             'anchors for Cedar; Maple retains its original body, revision and approval.',
         'gap': 'The separate scenarios approve Cedar and save unapproved Maple. Neither edits an approved document.'}
        for index, sid in enumerate(probe.lifecycle.POLICIES, 1)]}


def diagnostic_draft():
    text = HEADER
    for index, (sid, (title, _)) in enumerate(probe.lifecycle.POLICIES.items(), 1):
        ready, current = ('Review required', 'Previous') if sid == 'VERSION' else ('Ready', 'Current')
        text += f"""test('RULE-{index} source description',async({{page}})=>{{
 await test.step('SETUP',async()=>{{
  await page.goto('/');await page.getByRole('link',{{name:'{title}',exact:true}}).click();
  await select(page,'Maple');await approve(page);await select(page,'Cedar');await approve(page);
  await visible(page,'r1','First Cedar');await eligibility(page,'Ready');
 }});
 await test.step('TRIGGER',async()=>{{
  await page.getByRole('textbox',{{name:'Body',exact:true}}).fill('Updated Cedar');
  await page.getByRole('button',{{name:'Save',exact:true}}).click();
  await expect(page.getByRole('status')).toHaveText('Saved');
 }});
 await test.step('OBSERVE',async()=>{{
  await page.reload();await visible(page,'r2','Updated Cedar');await eligibility(page,'{ready}');
  await rows(page,'Approval history',['Approved r1 - {current}']);
  await rows(page,'Notes',['Keep wording - r1 - Previous']);
  await select(page,'Maple');await page.reload();await visible(page,'r1','First Maple');
  await eligibility(page,'Ready');await rows(page,'Approval history',['Approved r1 - Current']);
  await rows(page,'Notes',[]);
 }});
}});
"""
    return text


def scenario_draft():
    text = HEADER
    for sid, (title, _) in probe.lifecycle.POLICIES.items():
        text += f"""test('{sid}-APPROVE enumerated scenario',async({{page}})=>{{
 await test.step('APPROVE',async()=>{{
  await page.goto('/');await page.getByRole('link',{{name:'{title}',exact:true}}).click();
  await select(page,'Cedar');await approve(page);await eligibility(page,'Ready');
 }});
}});
test('{sid}-SAVE enumerated scenario',async({{page}})=>{{
 await test.step('SAVE',async()=>{{
  await page.goto('/');await page.getByRole('link',{{name:'{title}',exact:true}}).click();
  await select(page,'Maple');await page.getByRole('textbox',{{name:'Body',exact:true}}).fill('Updated Maple');
  await page.getByRole('button',{{name:'Save',exact:true}}).click();
  await expect(page.getByRole('status')).toHaveText('Saved');await visible(page,'r2','Updated Maple');
 }});
}});
"""
    return text


def raw_result(status='failed'):
    return {'suites': [{'specs': [{'title': 'RULE-1 description', 'tests': [
        {'expectedStatus': 'passed', 'results': [{'status': status, 'retry': 0}]}]}]}]}


def report_result(passed=False, group='OBSERVE', operation='toHaveText'):
    return {'exit': 0 if passed else 1, 'total': 1, 'passed': int(passed), 'errors': {'1': 'Expected value'},
        'tests': {'RULE-1 description': {'passed': passed, 'error': '1', 'failed_operation': {
            'group': group, 'operation': operation, 'target': 'Eligibility'}}}}


class SourceRuleInputTest(unittest.TestCase):
    def test_export_retains_rules_but_scenarios_never_edit_an_approved_document(self):
        tree = probe.source_tree()
        scenarios = [s for n in tree.nodes.values() for s in n.scenarios]
        self.assertEqual(len(scenarios), 4)
        for scenario in scenarios:
            step, = scenario['steps']
            self.assertNotIn('reload', ' '.join(step.values()).lower())
            self.assertNotIn('Previous', step['Then'])
            if scenario['id'].endswith('-APPROVE'):
                self.assertIn('Select Cedar and click Approve', step['When'])
                self.assertNotIn('Save', step['When'])
            else:
                self.assertIn('Maple has its initial data and no approval', step['Given'])
                self.assertNotIn('click Approve', step['When'])
        result = subprocess.run([sys.executable, probe.__file__, '--source'], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload, probe.source_input())
        self.assertEqual(payload['source'], requirements.prompt(tree))
        self.assertIn('makes existing approvals Previous', payload['source'])
        self.assertIn('another approval is not required', payload['source'])
        for hidden in (*probe.lifecycle.MODES[2:], 'DatabaseSync', 'server_sha256'):
            self.assertNotIn(hidden, result.stdout)

    def test_variants_withhold_only_the_unsupported_commitment(self):
        trees = {variant: probe.source_tree(variant) for variant in probe.VARIANTS}
        example = requirements.prompt(trees['example-only'])
        self.assertIn('This example does not define how approvals apply', example)
        self.assertNotIn('Each approval applies only to the revision approved', example)
        peer = requirements.prompt(trees['peer-unspecified'])
        self.assertNotIn('independent stored documents', peer)
        self.assertNotIn('Editing one document never changes another', peer)
        self.assertIn('Saving a newer revision makes existing approvals Previous', peer)
        immediate = requirements.prompt(trees['reload-unspecified'])
        self.assertIn('Behavior across reload is unspecified', immediate)
        self.assertNotIn('survive navigation and reload', immediate)
        self.assertIn('Saving a newer revision keeps existing approvals Current', immediate)
        self.assertEqual(len({probe.source_input(v)['source_sha256'] for v in probe.VARIANTS}), 4)

    def test_citations_bind_original_description_and_source_without_mutation(self):
        tree, plan = probe.source_tree(), manifest()
        before = deepcopy((tree, plan))
        cited = probe.validate_manifest(plan, tree)
        for rows in cited.values():
            for row in rows:
                text = tree.nodes[row['owner']].text
                self.assertEqual(text[row['start']:row['end']], row['quote'])
                self.assertEqual(probe.sha(text), row['description_sha256'])
        self.assertEqual((tree, plan), before)
        for mutate in (
            lambda p: p.update(source_sha256='0' * 64),
            lambda p: p['checks'][0]['rule'].update(owner='STANDING'),
            lambda p: p['checks'][0]['rule'].update(quote='Imagined policy'),
            lambda p: p['checks'][0]['rule'].update(quote='The status is Approved and Eligibility is Ready.'),
            lambda p: p['checks'][1].update(id='RULE-1'),
            lambda p: p['checks'][0].update(id='VERSION-APPROVE'),
            lambda p: p['checks'].append(deepcopy(p['checks'][0])),
        ):
            bad = deepcopy(plan); mutate(bad)
            with self.subTest(plan=bad), self.assertRaises(ValueError):
                probe.validate_manifest(bad, tree)
        tree.nodes['VERSION'].text *= 2
        plan['source_sha256'] = probe.sha(requirements.prompt(tree))
        with self.assertRaisesRegex(ValueError, 'exactly once'):
            probe.validate_manifest(plan, tree)

    def test_empty_candidates_do_not_mount_or_execute_tests(self):
        for variant in probe.VARIANTS:
            plan = {'source_sha256': probe.source_input(variant)['source_sha256'], 'checks': [],
                    'unresolved': ['No executable diagnostic has been selected for this input.']}
            with patch.object(acceptance, 'setup') as setup, patch.object(acceptance, '_execute') as execute:
                result = probe.replay(plan, '', None, None, variant=variant)
            setup.assert_not_called(); execute.assert_not_called()
            self.assertEqual(result['status'], 'not_run')
            self.assertEqual(result['controls'], {})
            self.assertTrue(result['semantic_review_required'])

    def test_only_completed_observation_failures_are_identified(self):
        report, raw = report_result(), raw_result()
        self.assertEqual(probe._observation(report, raw, 'RULE-1')['status'], 'observation_failed')
        for group, operation in [('SETUP', 'toHaveText'), ('OBSERVE OTHER', 'toHaveText'), ('OBSERVE', 'click')]:
            self.assertEqual(probe._observation(report_result(group=group, operation=operation), raw,
                                               'RULE-1')['status'], 'unverified')
        for bad in (None, {}, {'errors': ['partial']}, {'suites': None}, {'suites': [{'specs': [None]}]}):
            self.assertEqual(probe._observation(report, bad, 'RULE-1')['status'], 'unverified')
        for field, value in [('status', 'skipped'), ('status', 'interrupted'), ('retry', 1)]:
            bad = deepcopy(raw)
            bad['suites'][0]['specs'][0]['tests'][0]['results'][0][field] = value
            self.assertEqual(probe._observation(report, bad, 'RULE-1')['status'], 'unverified')
        bad = deepcopy(raw)
        bad['suites'][0]['specs'][0]['tests'].append(deepcopy(bad['suites'][0]['specs'][0]['tests'][0]))
        self.assertFalse(probe._listed(bad, ['RULE-1']))
        self.assertEqual(probe._observation({**report, 'runner_error': 'interrupted'}, raw,
                                           'RULE-1')['status'], 'unverified')
        self.assertEqual(probe._observation(report_result(True), raw, 'RULE-1')['status'], 'unverified')
        result = probe._observation(report_result(True), raw_result('passed'), 'RULE-1')
        self.assertEqual(result, {'status': 'draft_passed', 'observation_verified': False})

    def test_overall_timeout_retains_evidence_without_claiming_observation_failure(self):
        report = report_result()
        report['tests']['RULE-1 description']['previous_actions'] = [{'operation': 'Click', 'target': 'Start'}]
        before = deepcopy(report)
        row = probe._observation(report, raw_result('timedOut'), 'RULE-1')
        self.assertEqual(row['status'], 'unverified')
        self.assertIn('time budget', row['reason'])
        self.assertEqual(row['failure'], report['tests']['RULE-1 description']['failed_operation'])
        self.assertEqual(row['previous_actions'], [{'operation': 'Click', 'target': 'Start'}])
        self.assertEqual(row['message'], 'Expected value')
        self.assertEqual(report, before)
        ordinary = probe._observation(report, raw_result('failed'), 'RULE-1')
        self.assertEqual(ordinary['status'], 'observation_failed')


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached Chromium')
class SourceRuleBrowserTest(unittest.TestCase):
    def setUp(self):
        self.harness, self.modules = os.getenv('ARC_TEST_HARNESS'), os.getenv('ARC_TEST_APP_MODULES')
        if not self.harness or not self.modules:
            self.skipTest('provide cached harness and app modules')

    def test_description_diagnostics_are_separate_from_passing_source_scenarios(self):
        tree = probe.source_tree()
        before = deepcopy((tree, acceptance.SUITES, acceptance.REPORTS))
        regular = measure(scenario_draft(), self.harness, self.modules, tree=tree,
                          modes=probe.lifecycle.MODES, server_template=probe.lifecycle.SERVER)
        self.assertTrue(all(row['complete'] and row['passed'] for row in regular['controls'].values()), regular)
        result = probe.replay(manifest(), diagnostic_draft(), self.harness, self.modules)
        self.assertEqual(result['status'], 'observed')
        self.assertEqual(len(result['source_scenarios']), 4)
        expected = {mode: {f'RULE-{index}' for index, sid in enumerate(probe.lifecycle.POLICIES, 1)
                          if sid in probe.lifecycle.EXPECTED.get(mode, set())} for mode in probe.lifecycle.MODES}
        for mode, control in result['controls'].items():
            failed = {rid for rid, row in control['diagnostics'].items() if row['status'] == 'observation_failed'}
            self.assertEqual(failed, expected[mode], (mode, control))
            self.assertTrue(all(row['status'] in ('draft_passed', 'observation_failed')
                                for row in control['diagnostics'].values()), control)
            self.assertEqual(control['server_sha256'], regular['controls'][mode]['server_sha256'])
        self.assertEqual((tree, acceptance.SUITES, acceptance.REPORTS), before)
        self.assertTrue(result['semantic_review_required'])

    def test_passing_setup_with_empty_observation_never_claims_a_verified_rule(self):
        plan = manifest(); plan['checks'] = plan['checks'][:1]
        draft = """import {test,expect} from '../harness/acceptance_fixture.cjs';
test('RULE-1 empty observation',async({page})=>{
 await test.step('SETUP',async()=>{await page.goto('/');await expect(page.getByRole('main')).toBeVisible();});
 await test.step('TRIGGER',async()=>{});await test.step('OBSERVE',async()=>{});
});"""
        result = probe.replay(plan, draft, self.harness, self.modules, modes=('derived',))
        self.assertEqual(result['controls']['derived']['diagnostics']['RULE-1'],
                         {'status': 'draft_passed', 'observation_verified': False})
        self.assertTrue(result['semantic_review_required'])

    def test_failure_during_public_setup_is_unverified(self):
        plan = manifest(); plan['checks'] = plan['checks'][:1]
        # One neutral setup typo must not be classified as the lifecycle fault.
        draft = diagnostic_draft().split("test('RULE-2", 1)[0].replace("name:'Version approvals'", "name:'Missing workspace'")
        result = probe.replay(plan, draft, self.harness, self.modules, modes=('derived',))
        row = result['controls']['derived']['diagnostics']['RULE-1']
        self.assertEqual(row['status'], 'unverified')
        self.assertEqual(row['failure']['group'], 'SETUP')

    def test_composite_title_collision_is_rejected_before_running_any_rule(self):
        draft = diagnostic_draft().replace("test('RULE-2 source description'", "test('RULE-2 mentions RULE-1'")
        with patch.object(acceptance, '_execute') as execute, self.assertRaisesRegex(ValueError, 'selection is ambiguous'):
            probe.replay(manifest(), draft, self.harness, self.modules, modes=('derived',))
        execute.assert_not_called()

    def test_real_test_timeout_is_separate_from_matcher_failure(self):
        text = ('The page has a main region, a Start button and a status initially Waiting. '
                'Clicking Start eventually displays Ready in the status; a delayed response is allowed.')
        tree = requirements.Tree('R', {'R': requirements.Requirement('R', 'Request status', text, None)})
        plan = {'source_sha256': probe.sha(requirements.prompt(tree)), 'unresolved': [], 'checks': [{
            'id': 'RULE-1', 'rule': {'owner': 'R', 'quote': text}, 'support': [],
            'precondition': 'Open the page and see Waiting.', 'trigger': 'Click Start.',
            'observation': 'The status eventually reads Ready.', 'gap': 'No enumerated scenario checks the transition.'}]}
        draft = """import {test,expect} from '../harness/acceptance_fixture.cjs';
test('RULE-1 request outcome',async({page})=>{
 await test.step('SETUP',async()=>{
  await page.goto('/');await expect(page.getByRole('status')).toHaveText('Waiting');
 });
 await test.step('TRIGGER',async()=>{await page.getByRole('button',{name:'Start',exact:true}).click();});
 await test.step('OBSERVE',async()=>{await expect(page.getByRole('status')).toHaveText('Ready');});
});"""
        server = """const {createServer}=require('node:http');const mode=MODE;
createServer((req,res)=>{
 if(req.url==='/api/health'){res.end('ok');return;}
 res.setHeader('Content-Type','text/html');
 res.end('<main><button>Start</button><p role="status">Waiting</p></main><script>'+
  'document.querySelector("button").onclick=()=>{'+
  (mode==='delayed'?'setTimeout(()=>document.querySelector("p").textContent="Ready",2300);':'')+
  '};</script>');
}).listen(Number(process.env.PORT),'127.0.0.1',function(){
 console.log('Application listening at http://localhost:'+this.address().port);
});"""
        run = acceptance.command
        statuses = []

        def bounded(output, extra, target, env=None, timeout=600):
            selected = [*extra, '--timeout', '1800'] if '--list' not in extra else extra
            result = run(output, selected, target, env, timeout)
            if '--list' not in extra and target.exists():
                raw = json.loads(target.read_text())
                statuses.extend(row['tests'][0]['results'][0]['status'] for row in acceptance.specs(raw))
            return result

        with patch.object(acceptance, 'command', side_effect=bounded):
            short = probe.replay_controls(plan, draft, self.harness, self.modules, tree=tree,
                                          modes=('delayed',), server_template=server)
        self.assertEqual(statuses, ['timedOut'])
        row = short['controls']['delayed']['diagnostics']['RULE-1']
        self.assertEqual(row['status'], 'unverified', row)
        self.assertEqual(row['failure']['group'], 'OBSERVE', row)
        self.assertEqual(row['failure']['operation'], 'toHaveText', row)
        self.assertIn('time budget', row['reason'])

        enough = probe.replay_controls(plan, draft, self.harness, self.modules, tree=tree,
                                       modes=('delayed', 'never-ready'), server_template=server)
        self.assertEqual(enough['controls']['delayed']['diagnostics']['RULE-1'],
                         {'status': 'draft_passed', 'observation_verified': False})
        self.assertEqual(enough['controls']['never-ready']['diagnostics']['RULE-1']['status'], 'observation_failed')
        self.assertTrue(short['semantic_review_required'] and enough['semantic_review_required'])


if __name__ == '__main__':
    unittest.main()
