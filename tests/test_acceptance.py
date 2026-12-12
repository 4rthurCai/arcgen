"""Acceptance coverage and real browser evidence, independent of any paid model."""
import json
import os
import re
import shutil
import time
from contextlib import ExitStack
from concurrent.futures import Future
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, acceptance_drafts, browser_check, checks, contract, free_scaffold, llm, requirements
from arcgen.requirements import Requirement, Tree


class CoverageTest(unittest.TestCase):
    def test_only_the_returning_group_receives_rediscovery_evidence(self):
        source = {'id': 'Root', 'children': [
            {'id': 'Archive', 'scenarios': [{'id': 'RETURN', 'steps': [
                {'When': 'Save the edit, return home and reopen the album.', 'Then': 'The new caption is visible.'}]}]},
            {'id': 'Records', 'scenarios': [{'id': 'EDIT', 'steps': [
                {'When': 'Click "Save", then open the catalog page, click "Edit", enter the title, and click "Edit".',
                 'Then': 'The title is visible.'}]}]},
            {'id': 'Import', 'scenarios': [{'id': 'IMPORT', 'steps': [
                {'When': 'Reload the import page.', 'Then': 'The queue is visible.'}]}]}]}
        received = {}
        def author(system, assignment, label, *args, **kwargs):
            received[label] = (system, assignment)
            raise ValueError('Stop after capturing the assignment')
        with TemporaryDirectory() as folder, patch.object(llm, 'ask_text', side_effect=author):
            out = Path(folder)
            (out / 'requirements.yaml').write_text(json.dumps(source))
            acceptance.generate(requirements.load(out), out, SimpleNamespace(result=lambda: {'ok': True}), workers=1)
        marker = 'rediscover the destination'
        self.assertEqual(set(received), {'acceptance:Archive', 'acceptance:Records', 'acceptance:Import'})
        for system, _ in received.values():
            self.assertNotIn(marker, system)
        self.assertIn(marker, received['acceptance:Archive'][1])
        self.assertIn('without repeating earlier writes', received['acceptance:Archive'][1])
        self.assertNotIn(marker, received['acceptance:Import'][1])
        for group, (system, assignment) in received.items():
            self.assertNotIn('For form re-entry', system)
            self.assertEqual('For form re-entry in EDIT' in assignment, group == 'acceptance:Records')
        self.assertIn('helper add sign-out', received['acceptance:Records'][1])
        self.assertIn('distinguishes it from the prior state', received['acceptance:Records'][1])
        self.assertNotIn(marker, received['acceptance:Records'][1])

    def test_copy_guidance_uses_the_scenario_permission_and_action(self):
        node = Requirement('R', 'Share', '', None)
        node.scenarios = [
            {'id': 'A', 'steps': [{'given': 'Clipboard read and write permission is granted.', 'when': 'Copy the address.'}]},
            {'id': 'B', 'steps': [{'Given': 'Clipboard permission is denied.', 'When': 'Copy the address.'}]},
            {'id': 'C', 'steps': [{'Given': 'The clipboard is empty. The user has permission to move records.',
                                   'When': 'Copy the record to the archive.'}]},
            {'id': 'D', 'steps': [{'Given': 'Clipboard permission is granted.', 'When': 'Paste the body.'}]},
        ]
        self.assertEqual(list(acceptance_drafts.clipboard_copies(node)), ['A'])

    def test_invalid_report_and_lost_app_connection_are_incomplete_measurements(self):
        url = 'http://127.0.0.1:3456'
        refused = 'Error: page.goto: net::ERR_CONNECTION_REFUSED at ' + url + '/next'
        ordinary = 'Expected heading to be visible'
        with TemporaryDirectory() as directory:
            out = Path(directory)
            acceptance.setup(out)
            for message, status, interrupted in ((refused, 23, True), (refused, None, False),
                    (refused.replace('3456/', '34567/'), 23, False), (ordinary, 23, False)):
                raw = {'suites':[{'specs':[{'title':'S-1 next','tests':[{'results':[
                    {'status':'failed','errors':[{'message':message}]}]}]}]}]}
                def run_report(_, extra, target, *args):
                    target.write_text(json.dumps(raw))
                    return 1, ''
                server = SimpleNamespace(url=url, process=SimpleNamespace(poll=lambda: status), log_tail=lambda:'app log')
                with self.subTest(message=message,status=status), patch.object(acceptance, 'command', side_effect=run_report):
                    result = acceptance._report(out, 'probe', [], server, {}, time.monotonic()+10)
                    self.assertEqual('runner_error' in result, interrupted)
                    self.assertEqual(list(result['errors'].values()), [message])
                    self.assertEqual((result['passed'], result['total'],result['server_log']), (0,1,'app log'))
            def cut(_, extra, target, *args):
                target.write_text('{"suites":[')
                return 124, ''
            with patch.object(acceptance, 'command', side_effect=cut):
                result = acceptance._report(out, 'partial', [], server, {}, time.monotonic()+10)
            self.assertIn('Incomplete Playwright JSON report', str(result['runner_error']))
            self.assertEqual(result['tests'], {})

    def test_failed_click_compares_source_role_with_the_observed_page(self):
        step = {'id': 'K', 'When': 'The operator opens the selector and clicks the exact "Ochre" option.'}
        def sources(**extra):
            return contract.clicked_roles([{'id': 'PICK', 'steps': [{**step, **extra}]}])
        point = {'operation':'Click', 'group':'K', 'target':"getByRole('button', {name: 'Ochre', exact: true})"}
        row = {'aria':'- listbox "Palette":\n  - option "Ochre" [selected]', 'failed_operation':point}
        def note(scenario='PICK paint', **fields):
            return acceptance.observed_click_role(sources(), scenario, {**row, **fields})
        self.assertIn('The self-test tried button', note())
        waiting = {**row, 'failed_operation': {**point, 'operation': 'toBeVisible', 'group': 'K The operator clicks Ochre, chooses a shade'}}
        def ready_note(evidence=waiting, message='Expected: visible\nError: element(s) not found'):
            return acceptance.observed_click_role(sources(), 'PICK paint', evidence, message)
        self.assertIn('waited for a visible button', ready_note())
        self.assertIsNone(ready_note(message='Expected: not visible'))
        self.assertIsNone(ready_note({**waiting, 'aria': '- button "Ochre"\n- option "Ochre"'}))
        for group in ('K', 'K Given', 'K Setup: click Ochre', 'K When click Ochre, Then review', 'K Click Ochre yellow'):
            self.assertIsNone(ready_note({**waiting, 'failed_operation': {**waiting['failed_operation'], 'group':group}}))
        self.assertIn('option "Ochre"', note(failed_operation={**point, 'group':'K When: choose a shade'}))
        self.assertIsNone(note('OTHER paint'))
        self.assertIsNone(note(aria=row['aria']+'\n- button "Ochre"'))
        self.assertIsNone(note(aria='- option "Ochre yellow"'))
        for fields in ({'operation':'toBeVisible'}, {'group':'K Given'}, {'group':'Other'},
                {'target':point['target'].replace('true', 'false')}, {'target':'container.'+point['target']}):
            self.assertIsNone(note(failed_operation={**point, **fields}))
        self.assertFalse(sources(Given='The toolbar has a button named "Ochre".'))
        for when in ('Select "Ochre".', 'Never click the "Ochre" button.', 'You may click the "Ochre" button.',
                'Click the "Ochre" button or the "Ochre" option.', 'Click the "Ochre" option (role=button).'):
            self.assertFalse(sources(When=when))

    def test_setup_navigation_and_destination_expectations_use_their_own_source_steps(self):
        source = {'steps':[{'id':'G', 'Given':'Follow the "File a return" link.'},
                           {'id':'V', 'Then':'The intake form retains the order number.'}]}
        point = {'target':"getByRole('link', { name: 'File a return', exact: true })", 'group':'V Then'}
        row = {'setup_link_step':'G', 'failed_operation':point}
        note = acceptance.setup_link_note(source, row)
        self.assertIn('during G Given', note)
        self.assertIn('The intake form retains the order number.', note)
        for other in ({}, {**row, 'setup_link_step':'V'},
                      {**row, 'failed_operation':{**point, 'target':point['target'].replace('true', 'false')}}):
            self.assertIsNone(acceptance.setup_link_note(source, other))
        source['steps'][1]['Then'] = 'The "File a return" link remains visible on the form.'
        self.assertIsNone(acceptance.setup_link_note(source, row))

    def test_failed_browser_install_does_not_spend_model_calls(self):
        failed = Future()
        failed.set_result({'ok': False})
        tree = Tree('R', {'R': Requirement('R', 'Editor', '', None, scenarios=[{'id': 'FLOW'}])})
        with TemporaryDirectory() as directory, patch.object(llm, 'ask_text') as model:
            report = acceptance.generate(tree, Path(directory), failed)
            model.assert_not_called()
            self.assertEqual(report['unlisted'], ['FLOW'])

    def test_external_paste_requires_source_and_a_positive_action(self):
        node = Requirement('R', '', 'The editor pastes text from the external clipboard.', None,
            scenarios=[{'id': sid, 'steps': [{'When': when, 'Given': given}]} for sid, when, given in [
                ('K', 'Paste two lines.', ''), ('M', 'The user pastes text using the cell context menu.', ''),
                ('C', 'The user pastes it.', 'The user copied an existing record.'),
                ('O', 'The user pastes the value or types it manually.', ''),
                ('N', 'The user cancels the paste.', '')]])
        sources = acceptance_drafts.external_pastes(node)
        self.assertEqual(sources, {'K': 'either', 'M': 'menu'})
        self.assertEqual(acceptance_drafts.paste_instructions(sources, ['C']), '')
        node.text = 'Copy records inside this editor.'
        self.assertEqual(acceptance_drafts.external_pastes(node), {})
        node.text = 'The editor does not support the external clipboard.'
        self.assertEqual(acceptance_drafts.external_pastes(node), {})

    def test_anonymous_scenario_and_worker_failures_preserve_verified_coverage(self):
        # The explicit ID on the later node occupies the usual fallback for the first.
        source = {'id': 'Root', 'children': [
            {'id': 'Queue', 'scenarios': [{'name': 'Open queue', 'steps': [{'keyword': 'THEN', 'content': 'Queue is visible.'}]}]},
            {'id': 'Board', 'scenarios': [{'id': 'SCN-Queue-1', 'steps': [{'Then': 'Board is visible.'}]}]}]}
        fixture = "import {test, expect} from '../harness/acceptance_fixture.cjs';"
        ids = {'Queue': 'SCN-Queue-1-2', 'Board': 'SCN-Queue-1'}
        def author(system, assignment, label, validate, **options):
            group = label.split(':')[1]
            sid = ids[group]
            self.assertIn(f'Scenario {sid}:', system)
            self.assertIn(str([sid]), assignment)
            return validate(f"{fixture}\ntest('{sid} opens', async ({{page}}) => {{"
                f"await expect(page.getByText('{group}')).toBeVisible(); }});")
        def listing(out, extra, target, **options):
            test_file, = (out / '.arcgen/e2e').glob('*.spec.ts')
            sid = acceptance.TEST.search(test_file.read_text())[1]
            target.write_text(json.dumps({'suites': [{'specs': [{'title': sid + ' opens'}]}]}))
            return 0, ''
        with TemporaryDirectory() as folder:
            out = Path(folder)
            (out / 'requirements.yaml').write_text(json.dumps(source))
            tree = requirements.load(out)
            self.assertIn('  Then: Queue is visible.', requirements.prompt(tree))
            self.assertEqual(requirements.load(out), tree)
            for failed in (set(), {'Board'}, {'Board', 'Queue'}):
                def prepare(scenarios):
                    if scenarios[0]['id'] in {ids[group] for group in failed}:
                        raise KeyError('synthetic missing field')
                    return {}
                with self.subTest(failed=failed), patch.object(acceptance_drafts, 'sequential_steps', side_effect=prepare), \
                        patch.object(llm, 'ask_text', side_effect=author), patch.object(acceptance, 'command', side_effect=listing):
                    report = acceptance.generate(tree, out, SimpleNamespace(result=lambda: {'ok': True}), workers=2)
                    self.assertEqual(report, json.loads((out / '.arcgen/acceptance-generation.json').read_text()))
                    self.assertEqual((report['scenarios'], report['listed']), (2, 2 - len(failed)))
                    self.assertEqual(set(report.get('unlisted', [])), {ids[group] for group in failed})
                    self.assertEqual(set(acceptance.suite(out)), {g + '.spec.ts' for g in ids if g not in failed})
                    for group in failed:
                        self.assertIn("KeyError: 'synthetic missing field'", report['groups'][group]['worker_error'])

    def test_single_fenced_module_preserves_code_and_declines_ambiguous_wrappers(self):
        code = "test('X test', async () => {\n  // keep spacing and `template`\n});"
        wrapped = '```typescript\n' + code + '\n```'
        for response in [code, wrapped, 'Here are the tests:\n' + wrapped,
                         wrapped + '\nThis covers the scenario.', wrapped.replace('typescript', 'TS'),
                         '```ts\n' + code, code + '\n```']:
            self.assertEqual(acceptance_drafts.module_text(response), code)
        crlf = wrapped.replace('\n', '\r\n')
        self.assertEqual(acceptance_drafts.module_text(crlf), code.replace('\n', '\r\n'))
        for response in [wrapped + '\n' + wrapped, 'setup();\n' + wrapped, wrapped + '\ncleanup();', wrapped + '\nthrow error!',
                         wrapped.replace('typescript', 'python')]:
            self.assertEqual(acceptance_drafts.module_text(response), response)

    def test_caption_before_complete_module_or_marked_cutoff(self):
        code = "test('S opens', async ({page}) => { await expect(page).toHaveTitle('Home'); });"
        marked = code + '\n// end-test S'
        wrapper = "I'll write the acceptance tests for the assigned scenarios.\n```typescript\n"
        self.assertEqual(acceptance_drafts.module_text(wrapper + code + '\n```'), code)
        partial = wrapper + marked + "\ntest('T opens', async ({page}) => {"
        prefix, ids = acceptance.completed_prefix(partial, ['S', 'T'])
        self.assertEqual(ids, ['S'])
        self.assertEqual(acceptance_drafts.module_text(prefix), marked)
        for invalid in (partial, 'setup();\n' + wrapper + marked, wrapper + marked + '\n```\ncleanup();'):
            self.assertEqual(acceptance_drafts.module_text(invalid), invalid)

    def test_fenced_fixture_import_repeated_by_the_test_module(self):
        fixture = "import {test, expect} from '../harness/acceptance_fixture.cjs';"
        code = fixture + "\n\ntest('S opens', async ({page}) => { await expect(page).toHaveTitle('Home'); });"
        prelude = '```ts\n' + fixture + '\n```\n\n'
        module = '```typescript\n' + code + '\n```'
        for ending in [module, module.removesuffix('\n```')]:
            for newline in ['\n', '\r\n']:
                response = (prelude + ending).replace('\n', newline)
                self.assertEqual(acceptance_drafts.module_text(response), code.replace('\n', newline))
        for extra in [prelude.replace(fixture, fixture + '\nsetup();'), prelude.replace('expect', 'other'),
                      prelude.replace('```ts', '```python'), prelude + 'Use the other version instead:\n']:
            self.assertEqual(acceptance_drafts.module_text(extra + module), extra + module)

    def test_short_draft_during_install_requires_a_matcher_call(self):
        head = "test('S board', async ({page}) => { await test.step('STEP open', async () => { "
        cases = {
            "await expect.soft(page.getByText(')')).not.toBeVisible();": True,
            "await expect.poll(() => page.title()).toBe('Board');": True,
            "await expectTextToken(page.getByRole('main'), '42');": True,
            "await expectCopiedText(page.getByRole('button'), '42');": True,
            "await expectSelectedLabel(page.getByRole('combobox'), 'Amber');": True,
            "await expectAcrossReload(page, 'state', async () => {});": False,
            "await expectAcrossReload(page, 'state', async () => { await expect(page).toHaveTitle('Board'); });": True,
            "await readDownloadBytes(download);": False,
            "/* await expectCopiedText(control, '42'); */": False,
            "await expect(page.getByRole('main'));": False,
            "/* await expect(page).toHaveTitle('Board'); */": False,
            """const example = "await expect(page).toHaveTitle('Board')";""": False,
        }
        for action, valid in cases.items():
            with self.subTest(action=action):
                self.assertEqual(acceptance._weak_drafts(head + action + ' }); });', {'S':'STEP'}, None),
                    [] if valid else ['S'])

    def test_direct_draft_validation_and_singleton_stream_recovery(self):
        step = {'id': 'CHECK-1', 'Given': 'A queue is open.', 'When': 'Read its heading.', 'Then': 'Queue is visible.'}
        scenario = {'id': 'FLOW', 'steps': [step]}
        tree = Tree('R', {'R': Requirement('R', 'Queue', '', None, scenarios=[scenario])})
        body = """import {test, expect} from '../harness/acceptance_fixture.cjs';
test('FLOW open', async ({page}) => {
  await test.step('CHECK-1 open', async () => {
    await page.goto('/');
    await expect(page.getByRole('heading', {name:'Queue', exact:true})).toBeVisible();
  });
});"""
        weak = body.replace('CHECK-1 open', 'CHECK-10 open')
        for first in (body, weak, body.replace('await expect(', 'void expect(')):
            for cut in (True, False):
                requests = []
                def model(messages, label, **options):
                    requests.append(options)
                    self.assertIn('Step CHECK-1', messages[0]['content'])
                    if len(requests) == 1 and cut:
                        raise llm.CapacityError('cut', first + '\n// end-test FLOW\n')
                    return SimpleNamespace(finish_reason='stop', message=SimpleNamespace(
                        content=first if len(requests)==1 else body))
                def listing(out, extra, target, **kw):
                    target.write_text(json.dumps({'suites':[{'specs':[{'title':'FLOW open'}]}]}))
                    return 0, ''
                with self.subTest(first=first, cut=cut), TemporaryDirectory() as folder, \
                        patch.object(llm, '_complete', side_effect=model), patch.object(checks, 'run', return_value=(0,'')), \
                        patch.object(acceptance, 'command', side_effect=listing):
                    report = acceptance.generate(tree, Path(folder), SimpleNamespace(result=lambda: {'ok':True}))
                    self.assertEqual(report['listed'], 1)
                    self.assertEqual([r['thinking'] for r in requests], [False] if first == body else [False, True])
                    self.assertEqual(requests[0]['max_tokens'], 8192)
                    if len(requests) > 1:
                        self.assertIsNone(requests[1]['max_tokens'])
        self.assertFalse(acceptance._short_draft_steps([scenario]*4))
        self.assertFalse(acceptance._short_draft_steps([{**scenario, 'steps': [step, step]}]))

    def test_interrupted_group_reassesses_only_the_remaining_scenarios_per_requirement(self):
        def scenario(sid, multi=False):
            steps = [{'id': 'open-'+sid, 'Given': 'The queue is open.', 'When': 'Read its heading.',
                      'Then': 'The heading shows Queue.'}]
            if multi:
                steps.append({**steps[0], 'id':'again-'+sid})
            return {'id':sid, 'steps':steps}

        tree = Tree('R', {'R': Requirement('R','Queue','',None,children=['A','B']),
            'A': Requirement('A','Reading','', 'R',scenarios=[scenario(s) for s in ('A1','A2')]),
            'B': Requirement('B','Opening','', 'R',scenarios=[scenario('B1', True)])})
        def draft(sid, *steps):
            body = '\n'.join(f"await test.step('{step}', async () => {{ "
                "await expect(page.getByRole('heading')).toBeVisible(); });" for step in steps)
            return ("import {test, expect} from '../harness/acceptance_fixture.cjs';\n"
                f"test('{sid} queue', async ({{page}}) => {{ {body} }});\n"
                f"// end-test {sid}\n")
        calls = []
        def model(messages, label, **options):
            calls.append((label, options['thinking']))
            if label == 'acceptance:R #1':
                raise llm.CapacityError('cut', draft('A1','open-A1'))
            if label.startswith('acceptance:A '):
                self.assertIn("scenario IDs: ['A2']", messages[1]['content'])
                return SimpleNamespace(finish_reason='stop', message=SimpleNamespace(
                    content=draft('A2','wrong step' if label.endswith('#1') else 'open-A2')))
            return SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=draft('B1','open-B1','again-B1')))
        def listing(out, extra, target, **kw):
            file, = (out / '.arcgen/e2e').glob('*.spec.ts')
            target.write_text(json.dumps({'suites':[{'specs':[{'title':s+' queue'}
                for s in acceptance.TEST.findall(file.read_text())]}]}))
            return 0, ''
        with TemporaryDirectory() as folder, patch.object(llm, '_complete', side_effect=model), \
                patch.object(acceptance, 'units', return_value=[('R',['R','A','B'])]), \
                patch.object(checks, 'run', return_value=(0,'')), patch.object(acceptance, 'command', side_effect=listing):
            report = acceptance.generate(tree, Path(folder), SimpleNamespace(result=lambda: {'ok':True}))
            self.assertEqual(report['listed'], 3, report)
            self.assertEqual(report['groups']['R']['recovered'], ['A1'])
            self.assertEqual(report['groups']['R']['parts']['A']['first_draft'], 'direct')
            self.assertNotIn('first_draft', report['groups']['R']['parts']['B'])
            self.assertEqual(calls, [('acceptance:R #1',True),('acceptance:A #1',False),
                                     ('acceptance:A #2',True),('acceptance:B #1',True)])

    def test_small_task_output_limit_reuses_only_standalone_tests(self):
        ids = ['A', 'B', 'C', 'D']
        steps = {'Given':'At home', 'When':'Open the board', 'Then':'The board is visible'}
        scenarios = [{'id':s, 'steps':[dict(steps, id='open-'+s)]} for s in ids]
        tree = Tree('R', {'R': Requirement('R','Board','',None,scenarios=scenarios)})
        self.assertEqual(set(acceptance._short_draft_steps(scenarios)), set(ids))
        five = scenarios + [{'id':'E', 'steps':[dict(steps, id='open-E')]}]
        self.assertEqual(set(acceptance._short_draft_steps(five)), set('ABCDE'))
        six = five + [{'id':'F', 'steps':[dict(steps, id='open-F')]}]
        self.assertFalse(acceptance._short_draft_steps(six))
        self.assertEqual(set(acceptance._short_draft_steps(six, small_task=True)), set('ABCDEF'))
        self.assertEqual(set(acceptance._short_draft_steps(scenarios, small_task=True)), set(ids))
        long = dict(scenarios[0], steps=[dict(steps, id='open-A', Given='setup '*900)])
        self.assertFalse(acceptance._short_draft_steps([long, *scenarios[1:]]))
        self.assertFalse(acceptance._short_draft_steps([long, *scenarios[1:]], small_task=True))
        def draft(assigned):
            tests = [f"""test('{s} board', async ({{page}}) => {{
  await test.step('open-{s}', async () => {{ await expect(page.getByRole('main')).toBeVisible(); }});
}});
// end-test {s}
""" for s in assigned]
            return "import {test,expect} from '../harness/acceptance_fixture.cjs';\n" + ''.join(tests)
        def listing(out, extra, target, **kw):
            file, = (out / '.arcgen/e2e').glob('*.spec.ts')
            titles = [s+' board' for s in acceptance.TEST.findall(file.read_text())]
            target.write_text(json.dumps({'suites':[{'specs':[{'title':s} for s in titles]}]}))
            return 0, ''
        for prefix, compiles in [(ids[:3], True), (ids, True), ([], True), (ids[:3], False)]:
            pending = [s for s in ids if not compiles or s not in prefix]
            modes = []
            def model(messages, label, **options):
                modes.append(options['thinking'])
                if len(modes)==1:
                    return SimpleNamespace(finish_reason='length', message=SimpleNamespace(
                        content=draft(prefix)+"test('unfinished"))
                self.assertIn(f'scenario IDs: {pending}\n', messages[1]['content'])
                return SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=draft(pending)))
            with self.subTest(prefix=prefix, compiles=compiles), TemporaryDirectory() as folder, \
                    patch.object(llm, '_complete', side_effect=model), patch.object(acceptance, 'command', side_effect=listing), \
                    patch.object(checks, 'run', return_value=(0,'') if compiles else (1,'missing helper')):
                report = acceptance.generate(tree, Path(folder), SimpleNamespace(result=lambda: {'ok':True}))
                self.assertEqual(report['listed'], len(ids))
                self.assertEqual(modes, [False,True] if pending else [False])
                self.assertEqual(sorted(s for text in acceptance.suite(Path(folder)).values()
                    for s in acceptance.TEST.findall(text)), ids)

    def test_unrepaired_draft_reports_only_the_unverified_scenario(self):
        steps = {'Given':'Start at home', 'When':'Read the heading', 'Then':'Queue is visible'}
        tree = Tree('R', {'R': Requirement('R', 'Queue', '', None, scenarios=[
            {'id':s, 'steps':[{'id':'step-'+s, **steps}]} for s in ('A', 'B')])})
        draft = """import {test, expect} from '../harness/acceptance_fixture.cjs';
test('A open', async ({page}) => {
  await test.step('step-A open', async () => { await expect(page.getByRole('heading')).toHaveText('Queue'); });
});
test('B open', async ({page}) => {
  await test.step('step-B open', async () => { await page.goto('/'); });
});"""
        def listing(out, extra, target, **kw):
            file, = (out / '.arcgen/e2e').glob('*.spec.ts')
            titles = acceptance.TEST.findall(file.read_text())
            target.write_text(json.dumps({'suites':[{'specs':[{'title':s+' open'} for s in titles]}]}))
            return 0, ''
        response = SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=draft))
        with TemporaryDirectory() as folder, patch.object(llm, '_complete', return_value=response) as model, \
                patch.object(acceptance, 'command', side_effect=listing):
            report = acceptance.generate(tree, Path(folder), SimpleNamespace(result=lambda: {'ok':True}))
            self.assertEqual((report['listed'],report['unlisted']), (1,['B']))
            self.assertEqual([c.kwargs['thinking'] for c in model.call_args_list], [False,True])

    def test_cutoff_requires_complete_unique_assigned_marker_lines(self):
        prefix = "code\n// end-test A\r\n"
        ids = ['A', 'B-long']
        for tail in ("test('B-long", "// end-test B-", "// end-test B-longer"):
            self.assertEqual(acceptance.completed_prefix(prefix + tail, ids), (prefix, ['A']))
        terminal = prefix + "more code\n// end-test B-long"
        self.assertEqual(acceptance.completed_prefix(terminal, ids), (terminal, ids))
        for text in ("unmarked", prefix + "// end-test A\n", prefix + "// end-test foreign\n"):
            self.assertIsNone(acceptance.completed_prefix(text, ids))

    def test_nested_cutoffs_keep_disjoint_files_and_report_the_unfinished_case(self):
        tree = Tree('R', {
            'R': Requirement('R', 'Queue', '', None, children=['X'], scenarios=[{'id': s} for s in 'ABCDE']),
            'X': Requirement('X', 'History', '', 'R', scenarios=[{'id': 'F'}])})
        calls = []
        def writer(system, user, label, parse, **kw):
            calls.append(user.split('scenario IDs: ')[1].splitlines()[0])
            sid = next(stream)
            body = ("import {test,expect} from '../harness/acceptance_fixture.cjs';\n"
                + f"test('{sid} read', async ({{page}}) => {{ await expect(page.getByRole('main')).toBeVisible(); }});")
            if sid in 'ABCD':
                raise llm.CapacityError('cut', '' if sid == 'D' else body + f'\n// end-test {sid}\n')
            return parse(body)
        def listing(out, extra, target, **kw):
            file, = (out / '.arcgen/e2e').glob('*.spec.ts')
            titles = acceptance.TEST.findall(file.read_text())
            target.write_text(json.dumps({'suites': [{'specs': [{'title': s + ' read'} for s in titles]}]}))
            return 0, ''
        stream = iter('ABCDEF')
        with TemporaryDirectory() as folder, patch.object(acceptance, 'units', return_value=[('R', ['R', 'X'])]), \
                patch.object(llm, 'ask_text', side_effect=writer), patch.object(checks, 'run', return_value=(0, '')), \
                patch.object(acceptance, 'command', side_effect=listing):
            out = Path(folder)
            result = acceptance.generate(tree, out, SimpleNamespace(result=lambda: {'ok': True}))
            self.assertEqual((result['listed'], result['unlisted']), (5, ['D']))
            files = acceptance.suite(out)
            self.assertEqual([acceptance.TEST.findall(files[name]) for name in sorted(files)], [[s] for s in 'ABCEF'])
            self.assertEqual(calls, [str(list(s)) for s in ('ABCDEF', 'BCDE', 'CD', 'D', 'E', 'F')])

    def test_provider_failure_does_not_trigger_binding_recovery(self):
        scenarios = [{'id': 'A'}, {'id': 'B'}]
        tree = Tree('R', {'R': Requirement('R', 'Items', '', None, scenarios=scenarios)})
        with TemporaryDirectory() as directory, patch.object(llm, '_complete',
                side_effect=llm.ModelError('provider unavailable')) as provider:
            report = acceptance.generate(tree, Path(directory), None)
        self.assertEqual(provider.call_count, 1)
        self.assertEqual(report['listed'], 0)
        self.assertNotIn('parts', report['groups']['R'])

    def test_test_author_keeps_dynamic_contracts_and_static_ids(self):
        tree = Tree('R', {'R': Requirement('R','Items',
            '"Queue"(role=region) contains "Open {title}"(role=button).', None, scenarios=[{'id':'S'}])})
        def capture(system, user, *args, **kwargs):
            self.assertIn('R:1 region "Queue"', system)
            self.assertIn('R:1', user)
            self.assertNotIn('"Queue"', user)
            self.assertIn('Dynamic button "Open {title}"', user)
            self.assertNotIn('R:2', user)
            return 1
        with TemporaryDirectory() as directory, patch.object(llm, 'ask_text', side_effect=capture):
            report = acceptance.generate(tree, Path(directory), None)
            # This prompt-only mock returns a count without validating any file.
            self.assertEqual((report['listed'], report['unlisted']), (0, ['S']))

    def test_incomplete_browser_report_cannot_supply_a_full_result(self):
        tree = Tree('ROOT', {'ROOT': Requirement('ROOT', 'Fixture', '', None)})
        with TemporaryDirectory() as directory, patch.object(acceptance.checks, 'Server'), \
                patch.object(acceptance, 'command', return_value=(0, '')):
            output = Path(directory)
            acceptance.setup(output)
            (output / '.arcgen/acceptance-generation.json').write_text('{"listed": 2}')
            for grep, status, error in [(None, 'passed', '1 of 2'), ('one', 'interrupted', 'did not finish'),
                    ('one', 'passed', None)]:
                raw = {'suites': [{'specs': [{'title': 'one', 'tests': [{'results': [{'status': status}]}]}]}]}
                with self.subTest(grep=grep, status=status), patch.object(acceptance, '_take', return_value=json.dumps(raw)):
                    result = acceptance._execute(output, tree, 'test', grep, False, 10)
                    if error:
                        self.assertIn(error, result['runner_error'])
                    else:
                        self.assertNotIn('runner_error', result)

    def test_unlisted_source_scenarios_are_reported_only_for_full_suites(self):
        raw = {'suites':[{'specs':[{'title':'S1 saved','tests':[{'results':[{'status':'passed'}]}]}]}]}
        with TemporaryDirectory() as directory, patch.object(acceptance, 'command', return_value=(0,'')), \
                patch.object(acceptance, '_take', return_value=json.dumps(raw)):
            out = Path(directory)
            acceptance.setup(out)
            (out / '.arcgen/acceptance-generation.json').write_text(json.dumps(
                {'listed':1, 'scenarios':2, 'unlisted':['S2']}))
            full = acceptance._report(out, 'full', [], None, {}, 60)
            self.assertNotIn('runner_error', full)
            self.assertEqual(full['scenario_coverage'], {'listed':1, 'required':2, 'unlisted':['S2']})
            selected = acceptance._report(out, 'one', ['--grep','S1'], None, {}, 60)
            self.assertNotIn('scenario_coverage', selected)

    def test_source_screenshot_control_facts_reach_test_generator(self):
        tree=Tree('ROOT',{'ROOT':Requirement('ROOT','Choice','Choose a mode.',None,
            images=[{'reference':'reference/choice.png'}],scenarios=[{'id':'FLOW-1'}])})
        facts={'reference/choice.png':{'elements':['Radio group: Fast, Careful']}}
        def model(system,user,label,parse,attempts,**_):
            self.assertIn('Radio group: Fast, Careful',system)
            self.assertNotIn('IMPLEMENTATION_SHOULD_NOT_BE_READ',system)
            return 1
        with TemporaryDirectory() as directory, patch.object(llm,'ask_text',side_effect=model):
            output=Path(directory)
            (output/'frontend').mkdir()
            (output/'frontend/implementation.ts').write_text('IMPLEMENTATION_SHOULD_NOT_BE_READ')
            result=acceptance.generate(tree,output,SimpleNamespace(result=lambda:{'ok':True}),facts)
            self.assertEqual((result['listed'], result['unlisted']), (0, ['FLOW-1']))

    def test_error_dedup_keeps_locator_but_ignores_test_stack_and_ansi(self):
        first="\x1b[31mError: click failed\x1b[39m\nLocator: button Save\n\n  12 | click()\n at first.ts:12"
        second="Error: click failed\nLocator: button Save\n\n  30 | click()\n at second.ts:30"
        self.assertEqual(acceptance.error_key(first),acceptance.error_key(second))
        self.assertNotEqual(acceptance.error_key(first),acceptance.error_key(second.replace('Save','Delete')))

    def test_line_like_user_text_is_not_a_stack_or_context_frame(self):
        for literal in ['at noon', '7 | status', '> 42 | pending', 'at example.ts:30:4']:
            text = f'Expected: "Daily\n{literal}"\nReceived: "Updated\n{literal}"'
            stack = '\n\n  21 | const t = "saved";\n> 22 | expect(t)\n     | ^\n\n    at work (a.ts:22:5)'
            self.assertEqual(acceptance.error_key(text + stack), text)
            self.assertEqual(acceptance.error_key(text + '\n    at runner (node:internal/tasks:12:9)'), text)
            self.assertEqual(acceptance.error_key(text + '\n  12 | still data'), text + '\n  12 | still data')
            table = text + '\n\n  12 | still data'
            self.assertEqual(acceptance.error_key(table + '\n    at run.ts:90:2'), table)

    def test_each_error_contributes_to_group_and_dispute_identity(self):
        def case(name, other, line):
            messages = [f'Error: old\n at earlier.ts:{line}:2', f'{other}\n at later.ts:{line}:3']
            return dict(title=name, tests=[dict(results=[dict(status='failed',
                        errors=[dict(message=m) for m in messages])])])
        raw = dict(suites=[dict(specs=[case('one', 'next', 3), case('two', 'next', 400),
                                      case('three', 'new', 400)])])
        with TemporaryDirectory() as folder, patch.object(acceptance, 'command', return_value=(1, '')), \
                patch.object(acceptance, '_take', return_value=json.dumps(raw)):
            report = acceptance._report(Path(folder), 'full', [], SimpleNamespace(log_tail=lambda: ''), {}, 60)
        one, two, three = (report['tests'][name]['error'] for name in ('one', 'two', 'three'))
        self.assertEqual(one, two)
        self.assertNotEqual(one, three)
        self.assertIn('earlier.ts:3:2', report['errors'][one])
        self.assertEqual(acceptance.assertion_key(report, two), ['Error: old', 'next'])
        self.assertEqual(acceptance.assertion_key(report, three), ['Error: old', 'new'])

    def test_group_validation_repairs_then_drops_without_hiding_coverage(self):
        tree=Tree('ROOT',{'ROOT':Requirement('ROOT','Fixture','',None,children=['A','B']),
            'A':Requirement('A','A','', 'ROOT',scenarios=[{'id':'A-1'}]),
            'B':Requirement('B','B','', 'ROOT',scenarios=[{'id':'B-1'}])})
        def command(output,extra,target,**kw):
            title='A-1 flow' if extra[0]==r'(^|/)A\.spec\.ts$' else 'wrong flow'
            target.write_text(json.dumps({'suites':[{'specs':[{'title':title}]}]}))
            return 0,''
        def model(system,user,label,parse,attempts,**_):
            for i in range(attempts):
                try:
                    return parse("import {test,expect} from '../harness/acceptance_fixture.cjs';")
                except ValueError:
                    if i==attempts-1:raise
        with TemporaryDirectory() as directory, patch.object(acceptance,'command',side_effect=command), \
                patch.object(llm,'ask_text',side_effect=model) as calls:
            out=Path(directory)
            report=acceptance.generate(tree,out,SimpleNamespace(result=lambda:{'ok':True}))
            self.assertEqual(report['scenarios'],2)
            self.assertEqual(report['listed'],1)
            self.assertIn('dropped',report['groups']['B'])
            self.assertFalse((out/'.arcgen/e2e/B.spec.ts').exists())
            self.assertEqual(calls.call_count,2)
            # The suite lives in memory: on disk only while listed or run, so a shell command never reads it.
            self.assertFalse((out/'.arcgen/e2e/A.spec.ts').exists())
            self.assertEqual(list(acceptance.suite(out)),['A.spec.ts'])
            self.assertFalse(list((out/'.arcgen').glob('*-list.json')))
            seen={}
            def run(output,tree,serial,grep,rebuild,timeout):
                seen['during']=(output/'.arcgen/e2e/A.spec.ts').exists()
                seen['locked']=acceptance.shell.LOCK.locked()
                return {'passed':0,'tests':{}}
            with patch.object(acceptance,'_run',side_effect=run):
                acceptance.run(out,tree,'initial')
            self.assertEqual(seen,{'during':True,'locked':True})
            self.assertFalse((out/'.arcgen/e2e/A.spec.ts').exists())
            acceptance.persist(out)
            self.assertIn('acceptance_fixture',(out/'.arcgen/e2e/A.spec.ts').read_text())


    def test_bypass_rejection_names_what_to_remove(self):
        tree=Tree('ROOT',{'ROOT':Requirement('ROOT','Fixture','',None,scenarios=[{'id':'A-1'}])})
        errors=[]
        def model(system,user,label,parse,attempts,**_):
            try:
                parse("import {test} from '../harness/acceptance_fixture.cjs';\ntest.setTimeout(30000);")
            except ValueError as error:
                errors.append(str(error)); raise
        with TemporaryDirectory() as directory, patch.object(llm,'ask_text',side_effect=model):
            acceptance.generate(tree,Path(directory),SimpleNamespace(result=lambda:{'ok':True}))
        self.assertIn("Remove ['test.setTimeout']",errors[0])

    def test_a_repeated_bypass_drops_only_the_offending_test(self):
        tree=Tree('ROOT',{'ROOT':Requirement('ROOT','Fixture','',None,scenarios=[{'id':'A-1'},{'id':'A-2'}])})
        body=("import {test,expect} from '../harness/acceptance_fixture.cjs';\n\n"
              "test('A-1 reads', async ({page}) => {\n  await page.goto('/');\n});\n\n"
              "test('A-2 peeks', async ({page}) => {\n  await page.evaluate(() => 1);\n});\n")
        listed=[]
        def command(output,extra,target,**kw):
            listed.append(Path(output/'.arcgen/e2e/ROOT.spec.ts').read_text())
            target.write_text(json.dumps({'suites':[{'specs':[{'title':'A-1 reads'}]}]}))
            return 0,''
        def model(system,user,label,parse,attempts,**_):
            for i in range(attempts):
                try:
                    return parse(body)
                except ValueError:
                    if i==attempts-1:raise
        with TemporaryDirectory() as directory, patch.object(acceptance,'command',side_effect=command), \
                patch.object(llm,'ask_text',side_effect=model), patch.object(acceptance.log, 'record') as trace:
            report=acceptance.generate(tree,Path(directory),SimpleNamespace(result=lambda:{'ok':True}))
        self.assertEqual(report['groups']['ROOT'],{'scenarios':2,'listed':1,'removed':['A-2']})
        self.assertEqual(report['unlisted'], ['A-2'])
        self.assertNotIn('evaluate',listed[0])
        self.assertIn("test('A-1 reads'",listed[0])
        evidence = [call.kwargs for call in trace.call_args_list if call.args == ('acceptance_validation',)]
        self.assertTrue(any(item['scenarios'] == ['A-2'] and item['stage'] == 'author_policy'
            and 'evaluate' in item['reason'] for item in evidence), evidence)

    def test_bypass_in_shared_code_or_every_test_is_not_stripped(self):
        head="import {test} from '../harness/acceptance_fixture.cjs';\n"
        self.assertIsNone(acceptance.without_bypasses(head+"const peek = (p) => p.evaluate(() => 1);\n"
            "test('A-1 x', async () => {\n  await peek();\n});\n"))
        self.assertIsNone(acceptance.without_bypasses(head+"test('A-1 x', async ({page}) => {\n  await page.evaluate(() => 1);\n});\n"))


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS')=='1','set ARC_NODE_TESTS=1 for Chromium integration')
class UnitTest(unittest.TestCase):
    def test_independent_scenarios_execute_after_an_earlier_failure(self):
        header = "import {test as run, expect} from '../harness/acceptance_fixture.cjs';\n"
        cases = "\n".join(f"run('case {i}', async () => {{ expect({i} % 2).toBe(0); }});"
                          for i in range(1, 5))
        configured = header + "run.describe.configure({mode:'serial'});\n" + cases
        grouped = header + "run.describe.serial('Stock', () => {\n" + cases + "\n});"
        with TemporaryDirectory() as directory:
            out = Path(directory)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            code, message = checks.npm_install(out, waits=())
            self.assertEqual(code, 0, message)
            acceptance.setup(out)
            if harness := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (out / '.arcgen/harness' / name).symlink_to(Path(harness).resolve() / name)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            normalize = lambda text: acceptance_drafts.independent_groups(out, text, None)
            files = {}
            for name, draft, expected in [('configured', configured, configured.replace("'serial'", "'default'")),
                                          ('grouped', grouped, grouped.replace('describe.serial', 'describe'))]:
                files[name + '.spec.ts'] = normalize(draft)
                self.assertEqual(files[name + '.spec.ts'], expected)
            for ambiguous in (configured + '\nlet shared = 0;',
                              configured.replace("mode:'serial'", "mode:'serial', retries:1"),
                              configured.replace("'serial'", "('serial')"),
                              grouped.replace('() => {\n', '() => {\nrun.beforeAll(() => {});\n', 1),
                              grouped.replace('../harness/acceptance_fixture.cjs', '@playwright/test')):
                self.assertEqual(normalize(ambiguous), ambiguous)
            with acceptance.on_disk(out, files):
                target = out / 'independent.json'
                code, evidence = acceptance.command(out, [], target)
                self.assertEqual(code, 1, evidence)
                report = json.loads(target.read_text())
                self.assertEqual(len(report['suites']), 2)
                for group in report['suites']:
                    cases = acceptance.specs({'suites': [group]})
                    self.assertEqual([s['tests'][0]['results'][0]['status'] for s in cases],
                                     ['failed', 'passed', 'failed', 'passed'])

    def test_shared_helper_binds_each_literal_input_from_its_given(self):
        values = {'Incoming': 'café\r\nsourceText(x)', 'Outgoing': 'second\nline'}
        scenarios = [{'id': sid, 'steps': [{'Given': 'Input file content in JSON string notation is '
            + json.dumps(value)}]} for sid, value in values.items()]
        tree = Tree('R', {'R': Requirement('R', 'Review', '', None, scenarios=scenarios)})
        helper = 'function content(id: string) { return sourceText(id); }'
        module = "import {test, sourceText, expect} from '../harness/acceptance_fixture.cjs';\n" + helper + '\n'
        for sid in values:
            module += (f"test('{sid} reviews a file', async ({{page}}) => {{\n"
                f"  await expect(page.getByText(content('{sid}:file'))).toBeVisible();\n"
                f"}});\n// end-test {sid}\n")
        with TemporaryDirectory() as directory:
            out = Path(directory)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            code, message = checks.npm_install(out, waits=())
            self.assertEqual(code, 0, message)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                (out / '.arcgen/harness/node_modules').symlink_to(Path(existing).resolve() / 'node_modules')
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            installed = SimpleNamespace(result=lambda: {'ok': True})
            with patch.object(llm, '_complete', return_value=SimpleNamespace(finish_reason='stop',
                    message=SimpleNamespace(content=module))) as writer:
                report = acceptance.generate(tree, out, installed, workers=1)
            self.assertEqual(report['listed'], 2, report)
            writer.assert_called_once()
            emitted = next(iter(acceptance.suite(out).values()))
            self.assertNotIn('test, sourceText', emitted)
            for value in values.values():
                self.assertIn('content(' + json.dumps(value) + ')', emitted)
            call = "content('Incoming:file');"
            for imp, suffix in [
                ("import {other as sourceText} from '../harness/acceptance_fixture.cjs';", ''),
                ("import {sourceText} from './elsewhere';", ''),
                ("import {sourceText} from '../harness/acceptance_fixture.cjs';", 'const read = sourceText;'),
            ]:
                original = '\n'.join([imp, helper, call, suffix])
                self.assertEqual(acceptance_drafts.source_text_arguments(out, original, None), original)
            for declaration, usage in (
                (helper, call + 'content(idFromPage);'), (helper, 'const alias = content;' + call),
                (helper, 'content(...args);'), ('export ' + helper, call),
                (helper.replace('return', 'if (!id) throw Error(); return'), call),
                (helper.replace('return', 'id = arguments[0]; return'), call),
                (helper.replace('id: string', 'id = "default"'), call),
            ):
                original = declaration + '\n' + usage
                with self.subTest(original=original):
                    self.assertEqual(acceptance_drafts.source_text_arguments(out, original, None), original)
            # A quote in a regex can hide a moved macro from the lexical source compiler.
            ambiguous = module.replace(helper, helper + '\nconst pattern = /"/;') + '\nconst tail = "end";'
            for bad, listed in ((ambiguous, 0), (module.replace("content('Incoming:file')", "content('ABSENT')"), 1)):
                with patch.object(llm, '_complete', return_value=SimpleNamespace(finish_reason='stop',
                        message=SimpleNamespace(content=bad))):
                    result = acceptance.generate(tree, out, installed, workers=1)
                self.assertEqual(result['listed'], listed, result)

    def test_grouped_drafts_keep_setup_and_safe_siblings_on_the_last_attempt(self):
        tree = Tree('R', {'R': Requirement('R', 'Requests', '', None, scenarios=[{'id':'A'}, {'id':'B'}])})
        source = """import {test,expect} from '../harness/acceptance_fixture.cjs';
test.describe('Desk 🗂', () => {
  const label = 'Requests';
  test.beforeEach(async ({page}) => { await page.goto('/'); });
  test.describe('Incoming', () => {
    test('A opens', async ({page}) => { await expect(page.getByRole('heading', {name:label})).toBeVisible(); });
    test('B edits', async ({page}) => { await page.evaluate(() => 1); });
  });
});"""
        with TemporaryDirectory() as directory:
            out = Path(directory)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            code, message = checks.npm_install(out, waits=())
            self.assertEqual(code, 0, message)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                (out / '.arcgen/harness/node_modules').symlink_to(Path(existing).resolve() / 'node_modules')
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            assertion = "await expect(page.getByRole('heading', {name:label})).toBeVisible();"
            for draft, expected in [(source, ['A']), (source.replace(assertion, "await page.goto('/');"), []),
                    (source.replace(assertion, "if (false) { " + assertion + " }"), []),
                    (source.replace("await page.goto('/')", 'await page.evaluate(() => 1)'), []),
                    (source.replace('name:label', 'name:missingBinding'), [])]:
                delivery = SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=draft))
                with self.subTest(expected=expected), patch.object(llm, '_complete', return_value=delivery) as model:
                    report = acceptance.generate(tree, out, SimpleNamespace(result=lambda: {'ok':True}))
                    self.assertEqual(model.call_count, 2)
                    self.assertEqual(report['listed'], len(expected), report)
                    if expected:
                        kept, = acceptance.suite(out).values()
                        self.assertIn("test.describe('Incoming'", kept)
                        self.assertIn("test.beforeEach", kept)
                        self.assertIn("const label = 'Requests';", kept)
                        self.assertNotIn("page.evaluate", kept)
                        self.assertEqual(report['unlisted'], ['B'])

    def test_external_paste_drafts_require_a_reachable_action_and_support_scoped_retry(self):
        scenarios = [{'id': sid, 'steps': [{'When': action}]} for sid, action in [
            ('A', 'Inspect the editor.'), ('B', 'Paste multiple lines using the context menu.')]]
        tree = Tree('R', {'R': Requirement('R', 'Editor', 'Accept text from the external clipboard.', None,
                                             scenarios=scenarios)})
        fixture = "import {test, expect} from '../harness/acceptance_fixture.cjs';\n"
        def body(sid, action):
            return f"test('{sid} editor', async ({{page}}) => {{ {action} await expect(page.getByRole('textbox')).toBeVisible(); }});"
        individual = "await page.getByRole('textbox').fill('example');"
        menu = "page.getByRole('menuitem', {name:'Paste'})"
        fixed = body('B', f"await pasteExternalText(page, 'one\\ntwo', {menu});")
        def author(system, assignment, label, validate, **options):
            self.assertIn('target supports external paste', system)
            if label.endswith('.repair'):
                self.assertIn('pasteExternalText', assignment)
                return validate(fixed)
            return validate(fixture + body('A', '') + '\n' + body('B', individual))
        with TemporaryDirectory() as directory:
            out = Path(directory)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            code, msg = checks.npm_install(out, waits=())
            self.assertEqual(code, 0, msg)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                (out / '.arcgen/harness/node_modules').symlink_to(Path(existing).resolve() / 'node_modules')
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            with patch.object(llm, 'ask_text', side_effect=author):
                report = acceptance.generate(tree, out, SimpleNamespace(result=lambda: {'ok': True}), workers=1)
            self.assertEqual(report['listed'], 2, report)
            self.assertEqual(report['groups']['R']['reused'], ['A'])
            text, = acceptance.suite(out).values()
            self.assertEqual(acceptance_drafts.split(out, text)['externalPastes'], {'B': ['menu']})
            unused = text.replace("await pasteExternalText", "const unused = async () => await pasteExternalText")
            self.assertEqual(acceptance_drafts.split(out, unused)['externalPastes'], {})
            tail = "function last() { return 1; }"
            shortcut = text.replace(", page.getByRole('menuitem', {name:'Paste'})", ', undefined')
            # The exact layout of the generated code is otherwise immaterial.
            shortcut = re.sub(r",\s*page\.getByRole\('menuitem', \{name:'Paste'\}\)", ', undefined', shortcut)
            self.assertEqual(acceptance_drafts.paste_actions(out, shortcut + '\n' + tail, None), {'B': ['shortcut']})

    def test_module_paths_distinguish_ui_text_from_real_dependencies(self):
        fixture = '../harness/acceptance_fixture.cjs'
        header = f"import {{test, expect}} from '{fixture}';\n"
        body = """// import 'comment-only'
test('FLOW reads settings', async ({page}) => {
  await page.getByRole('button', {name: 'Confirm import', exact: true}).click();
  await expect(page.getByText("Read from 'archive'", {exact:true})).toBeVisible();
});"""
        with TemporaryDirectory() as directory:
            out = Path(directory)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            code, msg = checks.npm_install(out, waits=())
            self.assertEqual(code, 0, msg)
            self.assertEqual(acceptance_drafts.module_paths(out, header + body, None), [fixture])
            for statement in ["import 'extra';", "import {x} from 'extra';", "export {x} from 'extra';"]:
                self.assertEqual(acceptance_drafts.module_paths(out, header + body + '\n' + statement, None),
                                 [fixture, 'extra'])
            self.assertEqual(acceptance_drafts.module_paths(out, body, None), [])
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                (out / '.arcgen/harness/node_modules').symlink_to(Path(existing).resolve() / 'node_modules')
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            tree = Tree('R', {'R': Requirement('R', 'Settings', '', None, scenarios=[{'id': 'FLOW'}])})
            reply = SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=header + body))
            with patch.object(llm, '_complete', return_value=reply) as model:
                report = acceptance.generate(tree, out, SimpleNamespace(result=lambda: {'ok':True}), workers=1)
            self.assertEqual(report['listed'], 1, report)
            model.assert_called_once()

    def test_references_follow_the_selected_steps_in_a_group_or_retry(self):
        first = Requirement('A', 'First', '', None, scenarios=[{'id': 'flow', 'steps': [
            {'references': [r'\ref[requirement](B)', r'\ref[image](Shot)', r'\ref[requirement](B)']},
            {'references': [r'\ref[requirement](C)', r'\ref[requirement](missing)']}]},
            {'id': 'independent', 'steps': [{}]}])
        second = Requirement('B', 'Second', '', None, scenarios=[{'id': 'later', 'steps': [
            {'references': [r'\ref[requirement](A)']}]}])
        tree = Tree('A', {n.id: n for n in (first, second, Requirement('C', 'Third', '', None))})
        nodes = [first, second]
        self.assertEqual(acceptance_drafts.reference_context(nodes, ['flow', 'independent', 'later'], tree),
            '\nReferenced requirements by source ID:\nflow step 1 -> B\nflow step 2 -> C\nB -> A')
        self.assertEqual(acceptance_drafts.reference_context(nodes, ['independent'], tree), '')
        self.assertEqual(acceptance_drafts.reference_context(nodes, ['later'], tree), '\nReferenced requirements: A')
        first.dependencies = ['C', 'unknown', 'A', 'C']
        self.assertIn('A -> C (Third)', acceptance_drafts.reference_context(nodes, ['independent'], tree))
        self.assertNotIn('Feature dependencies', acceptance_drafts.reference_context(nodes, ['flow'], tree))

    def test_contract_ranges_end_before_notes_or_dynamic_names(self):
        items = ['R:1', 'R:2', 'R:3', 'R:4 - confirmation', 'R:5', 'Dynamic status "{count}"', 'R:7', 'R:8']
        self.assertEqual(list(acceptance._contract_lines([(f'R:{i}', item) for i, item in enumerate(items, 1)])),
            ['R:1 through R:3', *items[3:]])

    def test_playwright_type_annotations_survive_listing_and_checked_prefix_recovery(self):
        tree = Tree('R', {'R': Requirement('R', 'Board', '', None, scenarios=[{'id': 'FLOW'}])})
        module = """import type {Locator as Target} from 'playwright-core';
import {test, expect} from '../harness/acceptance_fixture.cjs';
type Info = import('playwright/test').TestInfo;
function heading(p: import('playwright').Page): Target { return p.getByRole('heading'); }
async function visible(target: ReturnType<typeof page.locator>) { await expect(target).toBeVisible(); }
test('FLOW shows title', async ({page}) => { await visible(heading(page)); });
// end-test FLOW
"""
        with TemporaryDirectory() as directory:
            out = Path(directory)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            code, msg = checks.npm_install(out, waits=())
            self.assertEqual(code, 0, msg)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                (out / '.arcgen/harness/node_modules').symlink_to(Path(existing).resolve() / 'node_modules')
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            installed = SimpleNamespace(result=lambda: {'ok': True})
            typo = module.replace('async ({page})', 'async ({page: view})').replace(
                'visible(heading(page))', 'visible(view.byRole("heading"))').replace('ReturnType<typeof page.locator>', 'Target')
            with patch.object(llm, '_complete', return_value=SimpleNamespace(
                    finish_reason='stop', message=SimpleNamespace(content=typo))) as writer:
                self.assertEqual(acceptance.generate(tree, out, installed, workers=1)['listed'], 1)
                writer.assert_called_once()
            self.assertIn('view.getByRole("heading")', next(iter(acceptance.suite(out).values())))
            controls = """import {test as run} from '../harness/acceptance_fixture.cjs';
run('preserve', async ({page}) => {
  page.byRole = () => 'custom';
  page.byRole();
});
run('shadow', async ({page}) => {
  const note = 'page.byRole("button")';
  function helper(page) { return page.byRole('button'); }
  await page.byRole('button').click();
});"""
            self.assertEqual(acceptance_drafts.fixture_role_calls(out, controls, installed),
                controls.replace("await page.byRole", "await page.getByRole"))
            default_import = module.replace('import {test, expect}', 'import test, {expect}')
            for finish in ['stop', 'length']:
                answer = SimpleNamespace(finish_reason=finish, message=SimpleNamespace(content=default_import))
                with patch.object(llm, '_complete', return_value=answer) as writer:
                    report = acceptance.generate(tree, out, installed, workers=1)
                self.assertEqual(report['listed'], 1, report)
                self.assertEqual(writer.call_count, 1)
                emitted = next(iter(acceptance.suite(out).values()))
                self.assertIn('type Target = ArcgenPlaywrightTypes.Locator;', emitted)
                self.assertIn('p: ArcgenPlaywrightTypes.Page', emitted)
                self.assertIn('type Info = ArcgenPlaywrightTypes.TestInfo;', emitted)
                self.assertIn("ReturnType<ArcgenPlaywrightTypes.Page['locator']>", emitted)
            standalone_test = "import test from '../harness/acceptance_fixture.cjs';\ntest('FLOW', async () => {});"
            self.assertEqual(acceptance_drafts.fixture_test_import(out, standalone_test, installed),
                standalone_test.replace('import test from', 'import { test } from'))
            for other in (standalone_test.replace("test('FLOW'", "test.test('FLOW'"),
                          standalone_test + "\nconst {expect} = test;",
                          standalone_test + "\nconst raw = test.expect;",
                          standalone_test.replace('../harness/acceptance_fixture.cjs', '@playwright/test'),
                          standalone_test.replace("test('FLOW', async () => {});",
                                                  "function f(test) { test('FLOW', () => {}); }")):
                self.assertEqual(acceptance_drafts.fixture_test_import(out, other, installed), other)
            with acceptance.on_disk(out, {'flow.spec.ts': emitted.replace("p.getByRole('heading')", "p.missingMethod()")}):
                code, msg = checks.run(['node','node_modules/typescript/bin/tsc','--noEmit','--skipLibCheck',
                    '--target','ES2022','--module','Node16','.arcgen/e2e/flow.spec.ts'], out)
                self.assertNotEqual(code, 0)
                self.assertIn("does not exist on type 'Page'", msg)
            for extra in ("await import('@playwright/test');", "await import('playwright');",
                    "import {Page} from 'playwright-core';", "import {Page} from '@playwright/test';",
                    "type X = import('some-package').Page;", "type X = typeof import('@playwright/test');",
                    "type T = import('playwright').TestInfo;", "import type {Page, Unknown} from '@playwright/test';"):
                normalized = acceptance_drafts.browser_types(out, module + extra, installed)
                self.assertIn(extra, normalized)
            malformed = "type X = import('@playwright/test').Page["
            self.assertEqual(acceptance_drafts.browser_types(out, malformed, None), malformed)
            standalone = """import {test} from '../harness/acceptance_fixture.cjs';
type Target = typeof page.locator;
function local(page: {locator: string}) { type Value = typeof page.locator; }
function missing() { return page.locator('main'); }
test('flow', async ({page}) => { await page.goto('/'); });"""
            self.assertEqual(acceptance_drafts.browser_types(out, standalone, None), standalone.replace(
                'type Target = typeof page.locator', "type Target = ArcgenPlaywrightTypes.Page['locator']"))
            unowned = standalone.replace('({page})', '({request})')
            self.assertEqual(acceptance_drafts.browser_types(out, unowned, None), unowned)
            unsafe = module.replace("await visible(heading(page))", "await import('@playwright/test'); await visible(heading(page))")
            answer = SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=unsafe))
            with patch.object(llm, '_complete', return_value=answer):
                rejected = acceptance.generate(tree, out, installed, workers=1)
            self.assertEqual(rejected['listed'], 0, rejected)

    def test_missing_singleton_callback_reuses_second_attempt(self):
        step = {'id': 'STEP', 'Given': 'The draft exists.', 'When': 'Open the draft.',
            'Then': 'Its title is visible.', 'references': [r'\ref[requirement](SETUP)', r'\ref[image](shot)']}
        scenario = {'id': 'FLOW', 'name': 'Read "saved" title', 'steps': [step]}
        tree = Tree('ROOT', {'ROOT': Requirement('ROOT', 'App', '', None, children=['SETUP','READ']),
            'SETUP': Requirement('SETUP', 'Create draft', 'Use the public form.', 'ROOT'),
            'READ': Requirement('READ', 'Read', '', 'ROOT', scenarios=[scenario])})
        stub = "import {test, expect} from '../harness/acceptance_fixture.cjs';\n// end-test FLOW"
        body = "await test.step('STEP Then', async () => {await expect(page.getByRole('heading')).toBeVisible();});"
        with TemporaryDirectory() as directory:
            out = Path(directory)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            code, msg = checks.npm_install(out, waits=())
            self.assertEqual(code, 0, msg)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                (out / '.arcgen/harness/node_modules').symlink_to(Path(existing).resolve() / 'node_modules')
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            for answer, expected in [(body, 1), (acceptance_drafts.callback_module(scenario, body), 1), (stub, 0),
                    ("await test.step('STEP Then', async () => {await expect(true).toBe(true);});", 0),
                    ("await test.step('STEP Then', async () => {});", 0), (body.replace('page.getByRole', 'missing.getByRole'), 0)]:
                calls = []
                def respond(messages, label, **options):
                    calls.append((messages, options['thinking']))
                    return SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=stub if len(calls)==1 else answer))
                with self.subTest(answer=answer), patch.object(llm, '_complete', side_effect=respond):
                    report = acceptance.generate(tree, out, SimpleNamespace(result=lambda: {'ok': True}))
                    self.assertEqual(report['listed'], expected, report)
                    self.assertEqual([thinking for _, thinking in calls], [False, True])
                    first, retry = (messages for messages, _ in calls)
                    self.assertIn('Referenced requirements: SETUP', first[1]['content'])
                    self.assertTrue(retry[0]['content'].startswith(first[0]['content']))
                    self.assertEqual(len(retry), 2)
                    self.assertIn('SETUP (Create draft)', retry[1]['content'])
                    self.assertIn(step['When'], retry[1]['content'])
                    self.assertEqual(report['groups']['READ']['callback_retry'], 'FLOW')
                    if not expected:
                        self.assertEqual(report['unlisted'], ['FLOW'])
                        self.assertFalse(acceptance.suite(out))

    def test_keyboard_entry_uses_real_tab_navigation_only_at_final_source_outcome(self):
        cases = {'NATIVE': '<button>Atlas</button>', 'LINK': '<a href="#">Atlas</a>',
                 'NEGATIVE': '<button tabindex="-1">Atlas</button>', 'DISABLED': '<button disabled tabindex="0">Atlas</button>'}
        scenarios = [{'id': sid, 'steps': [{'id': 'END', 'Given': 'The project Atlas exists.',
            'Then': 'The opening entry is keyboard-accessible.'}]} for sid in cases]
        node = Requirement('R', 'Picker', 'The "Projects"(role=region) shows each "{title}"(role=button) '
            'as a keyboard-accessible entry.', None, scenarios=scenarios)
        keyboard = acceptance_drafts.keyboard_records(node)
        self.assertEqual(set(keyboard), set(cases))
        def body(sid, control):
            html = '<button>Earlier</button><section aria-label="Projects">' + control + '</section>'
            role = 'link' if sid == 'LINK' else 'button'
            return f"""test('{sid}', async ({{page}}) => {{
              await page.setContent({json.dumps(html)});
              await test.step('END Then', async () => {{
                const area = page.getByRole('region', {{name:'Projects',exact:true}});
                const action = area.getByRole('{role}', {{name:'Atlas',exact:true}});
                await expect(action).toBeVisible();
                await expect(action).toHaveAttribute('tabindex');
              }});
            }});\n"""
        original = "import {test,expect} from '../harness/acceptance_fixture.cjs';\n" + ''.join(
            body(sid, control) for sid, control in cases.items())
        with TemporaryDirectory() as directory:
            out = Path(directory)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            code, msg = checks.npm_install(out, waits=())
            self.assertEqual(code, 0, msg)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (out / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name, target_is_directory=True)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            normalize = lambda text: acceptance_drafts.normalize_records(out, text, keyboard=keyboard)
            checked = normalize(original)
            self.assertEqual(checked.count('toBeTabReachable()'), len(cases))
            for other in (original.replace('END Then', 'END Given'), original.replace("name:'Atlas'", "name:'Other'"),
                    original.replace("'tabindex');", "'tabindex', '0');"), original.replace('.toHaveAttribute', '.not.toHaveAttribute'),
                    original.replace("'tabindex');", "'tabindex'); await action.click();")):
                self.assertEqual(normalize(other), other)
            with acceptance.on_disk(out, {'keyboard.spec.ts': checked}):
                result = acceptance._report(out, 'tab', [], SimpleNamespace(log_tail=lambda: ''), {}, time.monotonic() + 60)
            self.assertEqual(set(result['tests']), set(cases), result)
            self.assertEqual({sid for sid, row in result['tests'].items() if row['passed']}, {'NATIVE','LINK'}, result)
            for sid in ('NEGATIVE', 'DISABLED'):
                self.assertIn('Tab navigation did not reach', result['errors'][result['tests'][sid]['error']])

    def test_collection_limit_and_named_member_are_independent(self):
        cases = {'VALID': ['North', 'South'], 'DUPLICATE': ['North', 'North'],
            'ABSENT': ['South'], 'OVER': ['North', 'South', 'East', 'West'], 'LATE': ['North', 'South', 'East', 'West']}
        head = "import {test,expect} from '../harness/acceptance_fixture.cjs';\n"
        def body(sid, names):
            content = '<section aria-label="Activity">' + ''.join(f'<button>{n}</button>' for n in names) + '</section>'
            if sid == 'LATE':
                content = ('<section aria-label="Activity"></section><script>setTimeout(() => {'
                    f'document.body.innerHTML = {json.dumps(content)};'
                    '}, 300)</script>')
            return f"""test('{sid}', async ({{page}}) => {{
              await page.setContent({json.dumps(content)});
              await test.step('SEE Then', async () => {{
                const area = page.getByRole('region', {{name:'Activity',exact:true}});
                const entries = area.getByRole('button');
                await expect(area.getByRole('button', {{name:'North',exact:true}})).toHaveCount(1);
                await expect.poll(() => entries.count()).toBeLessThanOrEqual(3);
              }});
            }});\n"""
        with TemporaryDirectory() as directory:
            out = Path(directory)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            code, msg = checks.npm_install(out, waits=())
            self.assertEqual(code, 0, msg)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (out / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name, target_is_directory=True)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            normalize = lambda text: acceptance_drafts.normalize_records(out, text)
            original = head + ''.join(body(sid, names) for sid, names in cases.items())
            corrected = normalize(original)
            self.assertEqual(corrected, original)
            with acceptance.on_disk(out, {'limits.spec.ts': corrected}):
                result = acceptance._report(out, 'bounds', [], SimpleNamespace(log_tail=lambda: ''), {}, time.monotonic() + 60)
            self.assertEqual({sid for sid, row in result['tests'].items() if row['passed']}, {'VALID'}, result)
            for sid, reason in [('DUPLICATE', 'toHaveCount'), ('ABSENT', 'toHaveCount'),
                    ('OVER', 'toBeLessThanOrEqual'), ('LATE', 'toBeLessThanOrEqual')]:
                self.assertIn(reason, result['errors'][result['tests'][sid]['error']])

    def test_sequential_choices_keep_distinct_actions(self):
        fixture = "import {test,expect} from '../harness/acceptance_fixture.cjs';\n"
        def test(actions):
            return fixture + f"test('FLOW itinerary', async ({{page}}) => {{await test.step('STEP', async () => {{{actions}}});}});"
        with TemporaryDirectory() as directory:
            out = Path(directory)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            if modules := os.getenv('ARC_TEST_APP_MODULES'):
                (out / 'node_modules').symlink_to(Path(modules).resolve())
            else:
                code, msg = checks.npm_install(out, waits=())
                self.assertEqual(code, 0, msg)
            choice = "menu.getByRole('button',{name:'East'}).or(menu.getByRole('button',{name:destination}))"
            prefix = "const destination = `West-${i}`; await "
            self.assertEqual(acceptance_drafts.split(out, test(prefix + choice + '.click();'))['unionActions'],
                {'FLOW': ['STEP']})
            for declaration in ("const destination = 'East'; ", '', "const destination = `${i}t`; "):
                self.assertEqual(acceptance_drafts.split(out, test(declaration + 'await ' + choice + '.click();'))['unionActions'], {})
            for other in (choice.replace("menu.getByRole('button',{name:destination}", "menu.getByRole('link',{name:destination}"),
                    choice.replace('.or(menu.', '.or(sidebar.')):
                self.assertEqual(acceptance_drafts.split(out, test(prefix + other + '.click();'))['unionActions'], {})
            self.assertEqual(acceptance_drafts.split(out, test('await expect(' + choice + ').toBeVisible();'))['unionActions'], {})

    def test_complete_test_bodies_check_runtime_helpers_before_listing(self):
        ids = ['A', 'B', 'C']
        tree = Tree('R', {'R': Requirement('R', 'Board', '', None, scenarios=[{'id': s} for s in ids])})
        head = "import {test,expect} from '../harness/acceptance_fixture.cjs';\n"
        setup = "async function openBoard(page) { await page.goto('/'); }\n"
        def body(sid, helper):
            return (f"test('{sid} board', async ({{page}}) => {{ await {helper}(page); "
                "await expect(page.getByRole('main')).toBeVisible(); });\n")
        with TemporaryDirectory() as folder:
            out = Path(folder)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            code, msg = checks.npm_install(out, waits=())
            self.assertEqual(code, 0, msg)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                (out / '.arcgen/harness/node_modules').symlink_to(Path(existing).resolve() / 'node_modules')
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            for case, expected in [('all', ids), ('localized', ids), ('lookup', ids), ('last', ['A']), ('valid', ids)]:
                requests = []
                def respond(messages, label, **kw):
                    requests.append(label)
                    if len(requests) == 2:
                        if case in ('localized', 'lookup'):
                            self.assertIn("scenario IDs: ['B', 'C']", messages[1]['content'])
                            source = head + ''.join(body(s, 'openBoard') for s in ids[1:])
                        else:
                            self.assertIn('missingBoard', messages[-1]['content'])
                            source = head + setup + ''.join(body(s, 'missingBoard' if case == 'last' and s != 'A'
                                else 'openBoard') for s in ids)
                    else:
                        source = head + setup
                        if case == 'valid':
                            source += "type Doc = TypeOnlyFromAuthor; const hasIt = typeof optionalGlobal !== 'undefined';\n"
                        if case == 'lookup':
                            source += body('A', 'openBoard')
                            for sid in ids[1:]:
                                source += body(sid, 'openBoard').replace("page.getByRole('main')",
                                    "page.getByDisplayValue('Depot')")
                        else:
                            source += ''.join(body(s, 'openBoard' if case == 'valid' or (case == 'localized' and s == 'A')
                                else 'missingBoard') for s in ids)
                        if case in ('localized', 'valid'):
                            source = 'Here are the tests:\n```ts\n' + source + '```\nThese cover the board.'
                    return SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=source))
                with self.subTest(case=case), patch.object(llm, '_complete', side_effect=respond):
                    report = acceptance.generate(tree, out, SimpleNamespace(result=lambda: {'ok': True}))
                    self.assertEqual(len(requests), 1 if case == 'valid' else 2)
                    self.assertEqual(report['listed'], len(expected), report)
                    self.assertEqual([s for src in acceptance.suite(out).values() for s in acceptance.TEST.findall(src)], expected)
                    self.assertNotIn('await missingBoard(', ''.join(acceptance.suite(out).values()))

    def test_reasoned_output_limit_keeps_only_checked_marked_tests_within_two_calls(self):
        ids = list('ABCDE')
        tree = Tree('R', {'R': Requirement('R', 'Board', '', None, scenarios=[{'id': s} for s in ids])})
        fixture = "import {test,expect} from '../harness/acceptance_fixture.cjs';\n"
        helper = "const ready = async page => expect(page.getByRole('heading')).toBeVisible();\n"
        def draft(selected, shared):
            return fixture + (helper if shared else '') + ''.join(
                f"test('{sid} board', async ({{page}}) => {{ await ready(page); }});\n// end-test {sid}\n" for sid in selected)
        with TemporaryDirectory() as folder:
            out = Path(folder)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            code, msg = checks.npm_install(out, waits=())
            self.assertEqual(code, 0, msg)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                (out / '.arcgen/harness/node_modules').symlink_to(Path(existing).resolve() / 'node_modules')
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            for case, expected in [('complete', ids), ('retry', ids), ('twice', ids[:4]),
                    ('unchecked', ids[:3]), ('unmarked', ids), ('final', ids[:2]), ('unbound', ids)]:
                calls = []
                def respond(messages, label, **options):
                    calls.append(messages)
                    self.assertTrue(options['thinking'])
                    if len(calls) == 1:
                        source = draft(ids if case == 'complete' else ids[:3], True)
                        if case == 'final':
                            return SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=''))
                        if case == 'unmarked':
                            source = source.replace('// end-test', '// pending')
                        if case == 'unbound':
                            source = source.replace("page.getByRole('heading')", 'missingPage')
                    elif case in ('unmarked', 'final', 'unbound'):
                        self.assertEqual(messages[:2], calls[0][:2])
                        selected = ids[:2] if case == 'final' else ids
                        source = draft(selected, True)
                        if selected == ids:
                            return SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=source))
                    else:
                        self.assertEqual(messages[0], calls[0][0])
                        self.assertIn("scenario IDs: ['D', 'E']", messages[1]['content'])
                        self.assertIn(helper.strip(), messages[1]['content'])
                        if case == 'retry':
                            return SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=draft(ids[3:], False)))
                        source = draft(['D'], False)
                        if case == 'unchecked':
                            source = source.replace('await ready(page);', '/* await ready(page); */')
                    return SimpleNamespace(finish_reason='length', message=SimpleNamespace(content=source + "test('unfinished"))
                with self.subTest(case=case), patch.object(llm, '_complete', side_effect=respond):
                    result = acceptance.generate(tree, out, SimpleNamespace(result=lambda: {'ok': True}))
                    self.assertEqual(len(calls), 1 if case == 'complete' else 2)
                    self.assertEqual(result['listed'], len(expected), result)
                    self.assertEqual([sid for source in acceptance.suite(out).values() for sid in acceptance.TEST.findall(source)], expected)

    def test_draft_matchers_follow_fixture_imports_and_called_helpers(self):
        cases = {
            'soft': "await check.soft(page.getByRole('main')).not.toBeHidden();",
            'poll': "return check.poll(() => page.title()).toBe('Board');",
            'reverse': "await check('Board').toBe(await page.title());",
            'helper': "await checkBoard(page);",
            'fresh': "await newSession(page, async tab => check(tab.getByRole('main')).toBeVisible());",
            'empty_session': "await newSession(page, async tab => tab.goto('/'));",
            'all': "await Promise.all([check(page.getByRole('main')).toBeVisible()]);",
            'comment': "/* await check(page).toHaveTitle('Board'); */",
            'unused': "const unused = async () => check(page).toHaveTitle('Board');",
            'shadow': "const check = x => ({toBeVisible: async () => {}}); await check(page).toBeVisible();",
            'bare': "await check(page);",
            'returned': "return; await check(page).toHaveTitle('Board');",
            'conditional': "if (false) await check(page).toHaveTitle('Board');",
            'constant_poll': "await check.poll(() => ({ready:true})).toEqual({ready:true});",
        }
        code = ("import {test, expect as check, withFreshSession as newSession} from '../harness/acceptance_fixture.cjs';\n"
            "async function checkBoard(page) { await check(page.getByRole('main')).toBeVisible(); }\n"
            + ''.join(f"test('{sid} reads', async ({{page}}) => {{ await test.step('STEP-{sid}', async () => {{ {body} }}); }});\n"
                for sid, body in cases.items())
            + "test('wrong reads', async ({page}) => { /* await test.step('STEP-wrong') */ await checkBoard(page); });\n")
        with TemporaryDirectory() as directory:
            out = Path(directory)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            status, msg = checks.npm_install(out, waits=())
            self.assertEqual(status, 0, msg)
            parts = acceptance_drafts.split(out, code)
            self.assertIsNotNone(parts)
            self.assertEqual(acceptance._weak_drafts(code, {sid: 'STEP-'+sid for sid in [*cases, 'wrong']}, parts),
                ['empty_session', 'comment', 'unused', 'shadow', 'bare', 'returned', 'conditional', 'constant_poll', 'wrong'])
            row = "getByRole('row', {name: id, exact: true})"
            table = "page.getByRole('table', {name: 'History', exact: true})"
            present = f"await check({table}.{row}).toHaveCount(1);"
            absent = f"await check(page.{row}).toHaveCount(0);"
            stable = 'Then the row stays absent from the current list'
            observations = {
                'conflict': (stable, present + f"await check({table}.getByText(id)).toBeVisible();" + absent),
                'reverse': (stable, absent + present),
                'visible': (stable, present.replace('toHaveCount(1)', 'toBeVisible()') + absent),
                'annotated': (stable, (present + absent).replace('name: id', 'name')
                    .replace('})).toHaveCount', "}).describe('row')).toHaveCount")),
                'navigate': (stable, present + "await page.goBack();" + absent),
                'other-scope': (stable, present + absent.replace('page.', "page.getByRole('main').")),
                'other-record': (stable, present + absent.replace('name: id', "name: 'B'")),
                'transition': ('Then the row eventually disappears', present + absent),
            }
            draft = code.split('async function')[0] + ''.join(
                f"test('{sid} record', async ({{page}}) => {{ const id = 'A', name = id; await test.step('{title}', "
                f"async () => {{ {actions} }}); }});\n" for sid, (title, actions) in observations.items())
            self.assertEqual(acceptance_drafts.split(out, draft)['conflicts'], ['conflict', 'reverse', 'visible', 'annotated'])

    def test_scoped_retry_preserves_verified_tests_order_and_shared_setup(self):
        ids = list('ABCD')
        tree = Tree('R', {'R': Requirement('R', 'Board', '', None, scenarios=[
            {'id': sid, 'steps': [{'id':'open-' + sid, 'Given':'At home', 'When':'Open board',
                'Then':'Board is visible'}]} for sid in ids])})
        fixture = "import {test, expect} from '../harness/acceptance_fixture.cjs';\n"
        setup = "const main = page => page.getByRole('main');\ntest.beforeEach(async ({page}) => { await page.goto('/'); });\n"
        def body(sid, action):
            return (f"test('{sid} board', async ({{page}}) => {{\n"
                f"  await test.step('open-{sid}', async () => {{ {action} }});\n}});\n")
        assertion = 'await expect(main(page)).toBeVisible();'
        with TemporaryDirectory() as folder:
            out = Path(folder)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            code, message = checks.npm_install(out, waits=())
            self.assertEqual(code, 0, message)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                (out / '.arcgen/harness/node_modules').symlink_to(Path(existing).resolve() / 'node_modules')
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            for case, expected in [('fixed', ids), ('conflict', ids), ('partial', list('ABC')), ('missing helper', list('ABC')),
                    ('interrupted retry', list('AC')), ('comment only', ids), ('shared failure', ids)]:
                with self.subTest(case=case):
                    calls = []
                    def respond(messages, label, **options):
                        calls.append(messages)
                        if len(calls) == 1:
                            preamble = setup if case != 'shared failure' else setup.replace("page.getByRole('main')", "page.bySource('unknown:9')")
                            c = '/* ' + assertion + ' */' if case == 'comment only' else assertion
                            source = fixture + preamble + body('A', assertion) + body('B', 'await page.goto("/");') + body('C', c)
                            if case == 'conflict':
                                row = "getByRole('row', {name:'R-7', exact:true})"
                                b = body('B', f"await expect(page.getByRole('table').{row}).toHaveCount(1); "
                                    f"await expect(page.{row}).toHaveCount(0);").replace(
                                    "'open-B'", "'open-B Then R-7 is absent from the queue'")
                                source = fixture + preamble + body('A', assertion) + b + body('C', c) + body('D', assertion)
                        elif case == 'shared failure':
                            self.assertEqual(messages[:2], calls[0])
                            source = fixture + setup + ''.join(body(s, assertion) for s in ids)
                        else:
                            self.assertEqual(len(messages), 2)
                            self.assertEqual(messages[0], calls[0][0])
                            requested = ['B','C','D'] if case == 'comment only' else ['B','D']
                            if case == 'conflict':
                                requested = ['B']
                                self.assertIn('Check each view', messages[1]['content'])
                            self.assertIn(f'scenario IDs: {requested}', messages[1]['content'])
                            self.assertIn(setup.strip(), messages[1]['content'])
                            self.assertNotIn("test('A board'", messages[1]['content'])
                            if case == 'interrupted retry':
                                raise llm.CapacityError('unavailable')
                            source = fixture.replace('test, expect', 'expect,test') + body('B', assertion)
                            if case == 'comment only':
                                source += body('C', assertion)
                            if case not in ('partial', 'conflict'):
                                source += body('D', assertion.replace('main(page)', 'absentHelper(page)') if case == 'missing helper' else assertion)
                        return SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=source))
                    with patch.object(llm, '_complete', side_effect=respond):
                        report = acceptance.generate(tree, out, SimpleNamespace(result=lambda: {'ok':True}))
                    self.assertEqual(len(calls), 2)
                    self.assertEqual(report['listed'], len(expected), report)
                    self.assertEqual(report.get('unlisted', []), [s for s in ids if s not in expected])
                    compiled, = acceptance.suite(out).values()
                    self.assertEqual(acceptance.TEST.findall(compiled), expected)
                    self.assertEqual(compiled.count('test.beforeEach'), 1)
                    self.assertIn(body('A', assertion).strip(), compiled)

    def test_interrupted_suite_keeps_only_independent_listed_tests(self):
        tree = Tree('R', {'R': Requirement('R', 'Shipping', '', None,
            scenarios=[{'id': 'OPEN'}, {'id': 'SAVE'}])})
        head = "import {test,expect} from '../harness/acceptance_fixture.cjs';\n"
        read = "test('OPEN read', async ({page}) => { await expect(page.getByRole('main')).toBeVisible(); });\n"
        write = "test('SAVE submit', async ({page}) => { await page.getByRole('button').click(); });\n"
        installed = SimpleNamespace(result=lambda: {'ok': True})
        with TemporaryDirectory() as directory:
            out = Path(directory)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            code, message = checks.npm_install(out, waits=())
            self.assertEqual(code, 0, message)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                (out / '.arcgen/harness/node_modules').symlink_to(Path(existing).resolve() / 'node_modules')
            else:
                self.assertTrue(browser_check.install(out)['ok'])

            for label, source, reason in (
                ('valid', read, None),
                ('lost helper', read.replace("page.getByRole('main')", 'missingHelper(page)'), 'missingHelper'),
                ('unchecked', '// @ts-nocheck\n' + read, 'suppressed type errors'),
                ('unclosed', read.replace('});', ''), 'Incomplete standalone'),
                ('foreign title', read.replace('OPEN read', 'OTHER read'), 'coverage mismatch'),
                ('extra test', read + write, 'coverage mismatch'),
                ('bypass', read.replace("expect(page.getByRole('main')).toBeVisible()", 'page.evaluate(() => 1)'), 'bypasses'),
                ('wrong binding', read.replace("page.getByRole('main')", "page.bySource('unknown:3')"), 'source ID'),
            ):
                with self.subTest(label=label):
                    requested = []
                    def respond(messages, call, **opts):
                        scope = messages[1]['content'].split('scenario IDs: ')[1].splitlines()[0]
                        requested.append(scope)
                        if '.part' in call:
                            body = write if 'SAVE' in scope else read
                            return SimpleNamespace(message=SimpleNamespace(content=head + body), finish_reason='stop')
                        interrupted = llm.CapacityError('cut')
                        interrupted.partial = head + source + "// end-test OPEN\n" + write[:24]
                        raise interrupted
                    with patch.object(llm, '_complete', side_effect=respond):
                        report = acceptance.generate(tree, out, installed)
                    self.assertEqual(report['listed'], 2, report)
                    details = report['groups']['R']
                    if reason:
                        self.assertIn(reason, details['prefix_rejected'])
                        self.assertEqual(requested[1:], ["['OPEN']", "['SAVE']"])
                    else:
                        self.assertEqual(details['recovered'], ['OPEN'])
                        self.assertEqual(requested[1:], ["['SAVE']"])
                        self.assertLess(min(acceptance.suite(out)), 'R~1.spec.ts')
                    self.assertEqual(len(acceptance.suite(out)), 2)
                    self.assertFalse(list((out / '.arcgen/e2e').iterdir()))
                    acceptance.persist(out)  # the next compilation in this directory must own only its new tests
                    acceptance.persist(out)  # Next generation reuses this output directory.

    def test_capacity_split_keeps_valid_half_with_multiple_fixture_imports(self):
        ids = ['A-1', 'A-2', 'A-3', 'A-4', 'A-5']
        steps = {'Given': 'The board is open.', 'When': 'Read the board.', 'Then': 'The board is visible.'}
        scenarios = [{'id': sid, 'steps': [dict(steps, id='VIEW-' + sid)]} for sid in ids]
        scenarios[-1]['steps'].append(dict(steps, id='REOPEN'))
        tree = Tree('R', {'R': Requirement('R', 'Items', '', None, scenarios=scenarios)})
        with TemporaryDirectory() as directory:
            out = Path(directory)
            acceptance.setup(out)
            harness = out / '.arcgen/harness'
            if existing := os.getenv('ARC_TEST_HARNESS'):
                (harness / 'node_modules').symlink_to(Path(existing).resolve() / 'node_modules', target_is_directory=True)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            calls = []
            def respond(messages, label, **options):
                calls.append(label)
                self.assertEqual(options['slow_retries'], 0)
                short = '.part1' in label
                self.assertEqual(options['thinking'], not short)
                self.assertEqual(options['max_tokens'], 8192 if short else None)
                if '.part' not in label:
                    raise llm.CapacityError('interrupted')
                second = '.part2' in label
                code = ("import {test} from '../harness/acceptance_fixture.cjs';\n"
                    "import {expect} from '../harness/acceptance_fixture.cjs';\n")
                if second:
                    code += "import 'node:fs';\nimport {join} from 'node:path';\n"
                for sid in ids[3:] if second else ids[:3]:
                    code += (f"test('{sid} visit', async ({{page}}) => {{ await test.step('VIEW-{sid}', async () => {{ "
                             "await expect(page.getByRole('main')).toBeVisible(); }); });\n")
                return SimpleNamespace(message=SimpleNamespace(content=code), finish_reason='stop')
            with patch.object(llm, '_complete', side_effect=respond):
                report = acceptance.generate(tree, out, SimpleNamespace(result=lambda: {'ok': True}))
            self.assertEqual(calls, ['acceptance:R #1', 'acceptance:R.part1 #1',
                'acceptance:R.part2 #1', 'acceptance:R.part2 #2'])
            self.assertEqual((report['listed'], report['scenarios']), (3, 5), report)
            self.assertIn('node:fs', report['groups']['R']['parts']['R.part2']['dropped'])
            self.assertIn('node:path', report['groups']['R']['parts']['R.part2']['dropped'])
            self.assertEqual(list(acceptance.suite(out)), ['R~1.spec.ts'])

    def test_invalid_shared_locator_recovers_each_half_independently(self):
        ids = [f'FLOW-{n}' for n in range(8)]
        tree = Tree('R', {'R': Requirement('R', 'Items', '"Save"(role=button)', None,
            scenarios=[{'id': sid} for sid in ids])})
        for invalid_second in (False, True):
            with self.subTest(invalid_second=invalid_second), TemporaryDirectory() as directory:
                out = Path(directory)
                acceptance.setup(out)
                harness = out / '.arcgen/harness'
                if existing := os.getenv('ARC_TEST_HARNESS'):
                    (harness / 'node_modules').symlink_to(Path(existing).resolve() / 'node_modules',
                        target_is_directory=True)
                else:
                    self.assertTrue(browser_check.install(out)['ok'])
                calls = []
                def respond(messages, label, **options):
                    calls.append(label)
                    split = '.part' in label
                    second = '.part2' in label
                    assigned = ids[4:] if second else ids[:4] if split else ids
                    source_id = 'R:1' if split and not (second and invalid_second) else 'missing:1'
                    if split:
                        self.assertIn('Unknown source ID', messages[1]['content'])
                        self.assertEqual(options['slow_retries'], 0)
                    code = ("import {test,expect} from '../harness/acceptance_fixture.cjs';\n"
                        f"const save = page => page.bySource('{source_id}');\n")
                    for sid in assigned:
                        code += f"test('{sid} shows action', async ({{page}}) => {{ await expect(save(page)).toBeVisible(); }});\n"
                    return SimpleNamespace(message=SimpleNamespace(content=code), finish_reason='stop')
                with patch.object(llm, '_complete', side_effect=respond):
                    report = acceptance.generate(tree, out, SimpleNamespace(result=lambda: {'ok': True}))
                self.assertEqual(calls, ['acceptance:R #1', 'acceptance:R #2',
                    'acceptance:R.part1 #1', 'acceptance:R.part2 #1'])
                self.assertEqual(report['scenarios'], 8)
                self.assertEqual(report['listed'], 4 if invalid_second else 8, report)
                expected = ['R~1.spec.ts'] if invalid_second else ['R~1.spec.ts', 'R~2.spec.ts']
                self.assertEqual(sorted(acceptance.suite(out)), expected)
                self.assertFalse(list((out / '.arcgen/e2e').iterdir()))

    def tree(self):
        nodes = {'ROOT': Requirement('ROOT', 'App', '', None, children=['BIG', 'SMALL'])}
        nodes['BIG'] = Requirement('BIG', 'Big', '', 'ROOT', children=[f'BIG.{i}' for i in range(5)])
        for i in range(5):
            nodes[f'BIG.{i}'] = Requirement(f'BIG.{i}', 'Leaf', '', 'BIG',
                scenarios=[{'id': f'B{i}-{j}'} for j in range(3)])
        nodes['SMALL'] = Requirement('SMALL', 'Small', '', 'ROOT', scenarios=[{'id': 'S-1'}])
        return Tree('ROOT', nodes)

    def test_large_group_splits_by_child_and_packs_small_siblings(self):
        units = acceptance.units(self.tree())
        self.assertEqual([name for name, _ in units], ['BIG.0..BIG.1', 'BIG.2..BIG.3', 'BIG.4', 'SMALL'])
        self.assertTrue(all(sum(len(self.tree().nodes[r].scenarios) for r in ids) <= 8 for _, ids in units))

    def test_capacity_error_retries_once_per_requirement(self):
        tree = self.tree()
        def command(output, extra, target, **kw):
            name = extra[0].split('/)')[1].replace('\\', '').removesuffix('.spec.ts$')
            ids = [s['id'] for rid in name.split('..') for s in tree.nodes[rid].scenarios] if '..' not in name else []
            target.write_text(json.dumps({'suites': [{'specs': [{'title': f'{i} flow'} for i in ids]}]}))
            return 0, ''
        def model(system, user, label, parse, attempts, **_):
            if '..' in label:
                raise llm.CapacityError('proxy 502')
            return parse("import {test,expect} from '../harness/acceptance_fixture.cjs';")
        with TemporaryDirectory() as directory, patch.object(acceptance, 'command', side_effect=command), \
                patch.object(llm, 'ask_text', side_effect=model) as calls:
            report = acceptance.generate(tree, Path(directory), SimpleNamespace(result=lambda: {'ok': True}))
        self.assertEqual((report['scenarios'], report['listed']), (16, 16))
        self.assertEqual(sorted(report['groups']['BIG.0..BIG.1']['parts']), ['BIG.0', 'BIG.1'])
        self.assertEqual(calls.call_count, 8)  # 4 units, 2 of them split into 2 single-requirement calls
        # A unit can shrink by owner or by scenario. A single assigned scenario retries in place.
        retries = {call.args[2]: call.kwargs.get('slow_retries') for call in calls.call_args_list}
        self.assertEqual(retries['acceptance:BIG.0..BIG.1'], 0)
        self.assertEqual(retries['acceptance:BIG.0'], 0)
        self.assertEqual(retries['acceptance:SMALL'], 1)


class AcceptanceFixtureTest(unittest.TestCase):
    def test_successful_writes_retain_routes_on_the_actual_failing_page(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_POST(self):
                self.rfile.read(int(self.headers.get('Content-Length', 0)))
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'savedTo':'Current' if self.path.startswith('/api/current')
                                            else 'Other'}).encode())
            def do_GET(self):
                target = 'current' if self.path == '/fixed' else 'previous'
                self.send_response(200)
                self.send_header('Content-Type', 'text/html')
                self.end_headers()
                self.wfile.write(('''<button onclick="save()">Save</button><p role="status">Ready</p>
                <script>async function save(){
                  const r=await fetch('/api/''' + target + '''?private=query#fragment',{
                    method:'POST',headers:{'X-Private':'header-secret'},body:'body-secret'});
                  const data=await r.json();document.querySelector('[role=status]').textContent=data.savedTo;
                }</script>''').encode())
        http = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = Thread(target=http.serve_forever, daemon=True); thread.start()
        server = SimpleNamespace(url=f'http://127.0.0.1:{http.server_port}', log_tail=lambda:'')
        spec = """import {test,expect,withFreshSession} from '../harness/acceptance_fixture.cjs';
async function write(page, path, method='POST') {
  await page.evaluate(async ({path,method}) => {
    await (await fetch(path + '?private=query#fragment', {method,
      headers:{'X-Private':'header-secret'}, ...(method==='GET'?{}:{body:'body-secret'})})).text();
  }, {path,method});
}
for (const mode of ['broken','fixed']) test(mode, async ({page}) => {
  await page.goto('/' + mode);
  await page.getByRole('button',{name:'Save',exact:true}).click();
  await expect(page.getByRole('status')).toHaveText('Current',{timeout:300});
});
test('bounded', async ({page}) => {
  await page.goto('/');
  for (let i=0;i<8;i++) await write(page,'/api/item/'+i);
  await write(page,'/read-only','GET');
  await page.route('http://foreign.invalid/**',route=>route.fulfill({status:200,body:'ok',
    headers:{'Access-Control-Allow-Origin':'*','Access-Control-Allow-Headers':'X-Private'}}));
  await write(page,'http://foreign.invalid/write');
  expect('unchanged').toBe('changed');
});
for (const mode of ['scalar','hazard']) test('secondary '+mode, async ({page}) => {
  await page.goto('/primary');await write(page,'/api/parent');
  await withFreshSession(page,async fresh => {
    await fresh.goto('/secondary');await write(fresh,'/api/child');
    if(mode==='scalar') expect(await fresh.getByRole('status').textContent()).toBe('Saved');
    else await fresh.evaluate(()=>document.body.insertAdjacentHTML('beforeend',
      '<section><a href="/open">Open</a><button>Open</button></section>'));
  });
});
test('foreign final page', async ({page}) => {
  await page.goto('/');await write(page,'/api/local');
  await page.route('http://foreign.invalid/**',route=>route.fulfill({status:200,
    contentType:'text/html',body:'<p>External</p>'}));
  await page.goto('http://foreign.invalid/');
  expect('unchanged').toBe('changed');
});
test('same message different sessions', async ({page}) => {
  await page.goto('/primary');
  async function child(path) {
    await withFreshSession(page,async fresh=>{
      await fresh.goto(path);await write(fresh,'/api'+path);
      expect(await fresh.getByRole('status').textContent()).toBe('Saved');
    });
  }
  try { await child('/caught'); } catch {}
  await child('/failed');
});
for (const helper of [false,true]) test('caught child then primary '+helper, async ({page}) => {
  await page.goto('/primary');await write(page,'/api/parent');
  async function assertStatus(target) { expect(await target.getByRole('status').textContent()).toBe('Saved'); }
  try { await withFreshSession(page,async fresh=>{
    await fresh.goto('/caught');await write(fresh,'/api/caught');
    if (helper) await assertStatus(fresh);
    else expect(await fresh.getByRole('status').textContent()).toBe('Saved');
  }); } catch {}
  if (helper) await assertStatus(page);
  else expect(await page.getByRole('status').textContent()).toBe('Saved');
});
test('child without stack', async ({page}) => {
  await page.goto('/primary');await write(page,'/api/parent');
  await withFreshSession(page,async fresh=>{
    await fresh.goto('/secondary');await write(fresh,'/api/child');
    const error=new Error('Unlocated failure');error.stack=undefined;throw error;
  });
});
test('secondary soft locator', async ({page}) => {
  await page.goto('/primary');await write(page,'/api/parent');
  await withFreshSession(page,async fresh=>{
    await fresh.goto('/secondary');await write(fresh,'/api/child');
    await expect.soft(fresh.getByRole('status')).toHaveText('Saved',{timeout:100});
  });
});
"""
        try:
            with TemporaryDirectory() as directory:
                out = Path(directory); acceptance.setup(out)
                if existing := os.getenv('ARC_TEST_HARNESS'):
                    for name in ('node_modules', 'browsers'):
                        (out / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name)
                else:
                    self.assertTrue(browser_check.install(out)['ok'])
                with acceptance.on_disk(out, {'writes.spec.ts':spec}):
                    report = acceptance._report(out, 'writes', [], server,
                        {'ARC_TEST_URL':server.url}, time.monotonic()+75)
                self.assertEqual((report['passed'],report['total']), (1,11), report)
                failed = report['tests']['broken']
                self.assertEqual(failed['recentMutations'], [
                    {'method':'POST','path':'/api/previous','status':200}])
                self.assertEqual(failed.get('apiErrors'), [])
                self.assertNotIn('recentMutations', report['tests']['fixed'])
                rows = report['tests']['bounded']['recentMutations']
                self.assertEqual([row['path'] for row in rows], [f'/api/item/{i}' for i in range(2,8)])
                reason = report['errors'][report['tests']['bounded']['error']]
                self.assertIn('unchanged', reason)
                self.assertIn('changed', reason)
                for mode in ('scalar','hazard','soft locator'):
                    child = report['tests']['secondary '+mode]
                    self.assertEqual(child['url'],server.url+'/secondary',child)
                    self.assertEqual(child['recentMutations'], [
                        {'method':'POST','path':'/api/child','status':200}])
                self.assertEqual(report['tests']['foreign final page']['recentMutations'], [])
                repeated = report['tests']['same message different sessions']
                self.assertEqual(repeated['url'],server.url+'/failed',repeated)
                self.assertEqual(repeated['recentMutations'], [
                    {'method':'POST','path':'/api/failed','status':200}])
                for title in ('caught child then primary false', 'caught child then primary true', 'child without stack'):
                    primary = report['tests'][title]
                    self.assertEqual(primary['url'],server.url+'/primary',primary)
                    self.assertEqual(primary['recentMutations'], [
                        {'method':'POST','path':'/api/parent','status':200}])
                for row in report['tests'].values():
                    evidence = json.dumps(row.get('recentMutations', []))
                    for private in ('query','fragment','header-secret','body-secret','foreign.invalid'):
                        self.assertNotIn(private, evidence)
        finally:
            http.shutdown();thread.join();http.server_close()

    def test_download_reads_bytes_from_the_clicked_file(self):
        spec = """import {test, expect, readDownloadBytes} from '../harness/acceptance_fixture.cjs';
for (const [title, body] of [['binary', 'AP8NCg=='], ['wrong bytes', 'AP4NCg=='], ['empty', '']]) {
  test(title, async ({page}) => {
    await page.setContent('<a download="sample.bin" href="data:application/octet-stream;base64,' + body + '">Save</a>');
    const [download] = await Promise.all([page.waitForEvent('download'), page.getByRole('link').click()]);
    expect(download.suggestedFilename()).toBe('sample.bin');
    const bytes = await readDownloadBytes(download);
    expect([...bytes]).toEqual(title === 'empty' ? [] : [0, 255, 13, 10]);
  });
}"""
        with TemporaryDirectory() as directory:
            out = Path(directory)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (out / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            with acceptance.on_disk(out, {'download.spec.ts': spec}):
                result = acceptance._report(out, 'download', [], SimpleNamespace(log_tail=lambda: ''),
                                           {}, time.monotonic() + 45)
            self.assertEqual((result['passed'], result['total']), (2, 3), result)
            self.assertTrue(result['tests']['binary']['passed'])
            self.assertTrue(result['tests']['empty']['passed'])
            wrong = result['tests']['wrong bytes']
            self.assertIn('toEqual', result['errors'][wrong['error']])

    def test_site_search_observation_preserves_results_and_local_actions(self):
        spec = """import {test,expect} from '../harness/acceptance_fixture.cjs';
for (const target of ['banner', 'main', 'setup', 'unique']) {
  test(target, async ({page}) => {
    await page.setContent('<header><input type="search" aria-label="Find"></header>'
        + (target === 'unique' ? '' : '<main><input aria-label="Find"></main>'));
    const field = page.getByRole(target === 'main' ? 'main' : 'banner').getByLabel('Find');
    const value = target === 'setup' ? 'different' : 'amber';
    await field.fill(value);
    await expect(field).toHaveValue(value);
  });
}"""
        with TemporaryDirectory() as directory:
            out = Path(directory)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (out / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            bindings = out / '.arcgen/harness/bindings.json'
            check = {'searchOwner':'depot', 'field':'Find', 'query':'amber'}
            bindings.write_text(json.dumps({'scenarios': {key:[check] for key in ('banner','main','setup','unique')}}))
            with acceptance.on_disk(out, {'search.spec.ts': spec}):
                result = acceptance._report(out, 'search', [], SimpleNamespace(log_tail=lambda: ''),
                    {'ARC_SOURCE_BINDINGS':str(bindings)}, time.monotonic() + 45)
            self.assertEqual((result['passed'], result['total']), (4, 4), result)
            self.assertEqual([key for key, row in result['tests'].items() if row.get('path_notes')], ['banner'])

    def test_choose_option_uses_the_active_field(self):
        # Three intentional 3s failures in a single 10s case left almost no
        # room to drive Chromium. Keep the actual fixture timeouts and check
        # each missing option independently, after the same successful setup.
        spec = """import {test,expect,chooseOptionByLabel,expectSelectedLabel} from '../harness/acceptance_fixture.cjs';
for (const variant of ['selection', 'unrelated', 'wrong role']) test(variant, async ({page}) => {
  await page.setContent(`<select aria-label="Warehouse"><option>South</option><option value="2">North</option></select>
    <button role="combobox" aria-label="Destination" aria-expanded="false" aria-controls="choices:1"
      onclick="this.setAttribute('aria-expanded','true');document.querySelector('ul').hidden=false">Pick</button>
    <ul role="listbox" id="choices:1" hidden><li role="option" onclick="document.querySelector('button').firstChild.textContent='North'">North</li></ul>
    <div role="listbox"><span role="option">North</span><span role="option">Unrelated</span></div><output></output>`);
  const native = page.getByLabel('Warehouse'), field = page.getByRole('combobox',{name:'Destination'});
  await page.chooseOptionByLabel(native,'North');
  await expect(native).toHaveValue('2');
  await page.expectSelectedLabel(native,'North');
  await chooseOptionByLabel(field,'North');
  await expectSelectedLabel(field,'North');
  if (variant === 'selection') {
    await expect(page.expectSelectedLabel(field,'South')).rejects.toThrow();
  }
  await page.locator('ul').evaluate(el => el.append(el.firstElementChild.cloneNode(true)));
  await expect(chooseOptionByLabel(field,'North')).rejects.toThrow(/strict mode violation/);
  if (variant === 'unrelated') {
    await expect(chooseOptionByLabel(field,'Unrelated')).rejects.toThrow(/timeout/i);
  }
  if (variant === 'wrong role') {
    await page.locator('ul').evaluate(el => el.setAttribute('role','group'));
    await expect(chooseOptionByLabel(field,'North')).rejects.toThrow(/timeout/i);
  }
});"""
        with TemporaryDirectory() as directory:
            out = Path(directory)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (out / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            with acceptance.on_disk(out, {'selection.spec.ts': spec}):
                result = acceptance._report(out, 'selection', [], SimpleNamespace(log_tail=lambda: ''),
                    {}, time.monotonic() + 50)
            self.assertEqual((result['passed'], result['total']), (3, 3), result)

    def test_header_command_observes_only_the_rendered_collection(self):
        spec = """import {test, expect} from '../harness/acceptance_fixture.cjs';
for (const variant of ['detached','nested','owned','other row','other dialog','duplicate shortcut']) {
  test(variant, async ({page}) => {
    const button = '<button>Arrange Stock</button>';
    const header = variant === 'other row' ? 'Item' : 'Stock';
    const inside = ['nested','duplicate shortcut'].includes(variant) ? button : '';
    const owns = variant === 'owned' ? ' aria-owns="extra"' : '';
    let outside = variant === 'nested' ? '' : button;
    if (variant === 'other dialog') outside = '<dialog open>' + button + '</dialog>';
    await page.setContent('<table aria-label="Inventory"'+owns+'><thead><tr><th>'+header+inside+'</th></tr></thead>'
        + '<tbody><tr><td>Stock</td></tr><tr><td>Count</td></tr></tbody></table><aside id="extra">'+outside+'</aside>');
    const target = variant === 'nested' ? page.getByRole('table') : page.locator('aside');
    await target.getByRole('button',{name:'Arrange Stock',exact:true}).click();
  });
}"""
        cases = ['detached', 'nested', 'owned', 'other', 'duplicate']
        check = {'headerOwner':['table', 'Inventory'], 'role':'button', 'prefix':'Arrange ', 'suffix':''}
        with TemporaryDirectory() as directory:
            out = Path(directory)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (out / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            bindings = out / '.arcgen/harness/bindings.json'
            bindings.write_text(json.dumps({'scenarios': {case: [check] for case in cases}}))
            with acceptance.on_disk(out, {'owner.spec.ts': spec}):
                result = acceptance._report(out, 'owner', [], SimpleNamespace(log_tail=lambda: ''),
                    {'ARC_SOURCE_BINDINGS': str(bindings)}, time.monotonic() + 60)
            self.assertEqual((result['passed'], result['total']), (5, 6), result)
            self.assertIn('activated command was outside', result['errors'][result['tests']['detached']['error']])

    def test_secondary_failure_keeps_its_own_page_after_context_closes(self):
        spec = """import {test, expect} from '../harness/acceptance_fixture.cjs';
for (const mode of ['action', 'assertion', 'read', 'soft', 'caught', 'other-origin']) {
  test(mode, async ({page, browser}) => {
    async function show(p, url, text) {
      await p.route(url, r => r.fulfill({contentType:'text/html', body:'<button>'+text+'</button>'}));
      await p.goto(url);
    }
    await show(page, 'http://app.test/primary', 'Primary action');
    const ctx = await browser.newContext();
    try {
      const tab = await ctx.newPage();
      await show(tab, mode === 'other-origin' ? 'http://other.test/secondary' : 'http://app.test/secondary', 'Secondary action');
      const missing = tab.getByRole('link', {name:'Secondary action'});
      if (mode === 'assertion') await expect(missing).toBeVisible({timeout:150});
      else if (mode === 'read') await missing.innerText({timeout:150});
      else if (mode === 'soft') await expect.soft(missing).toBeVisible({timeout:150});
      else if (mode === 'caught') await missing.click({timeout:150}).catch(() => {});
      else await missing.click({timeout:150});
    } finally { await ctx.close(); }
    if (mode === 'caught') await expect(page.getByText('missing')).toBeVisible({timeout:150});
  });
}"""
        with TemporaryDirectory() as directory:
            out = Path(directory)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (out / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name, target_is_directory=True)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            with acceptance.on_disk(out, {'secondary.spec.ts': spec}):
                result = acceptance._report(out, 'secondary', [], SimpleNamespace(log_tail=lambda: ''),
                    {'ARC_TEST_URL':'http://app.test'}, time.monotonic() + 60)
            self.assertEqual((result['passed'], result['total']), (0, 6), result)
            for title, row in result['tests'].items():
                path = 'primary' if title in ('caught', 'other-origin') else 'secondary'
                self.assertEqual(row['url'], 'http://app.test/' + path, title)
                self.assertIn(path.capitalize() + ' action', row['aria'])

    def test_repeated_actions_on_source_named_records(self):
        description = ('Each revision is a region named Revision <code>. Within "Revision <code>"(role=region) '
                       'use "Inspect"(role=button).')
        tree = Tree('R', {'R': Requirement('R', 'History', description, None),
                          'S': Requirement('S', 'Settings', 'Use "Archive"(role=button).', 'R')})
        records = contract.record_region_actions(tree)
        self.assertEqual(records, [['Revision ', '', [('button', 'Inspect')]]])
        plain = Tree('R', {'R': Requirement('R', 'History', description.split('. ', 1)[1], None)})
        self.assertEqual(contract.record_region_actions(plain), [])
        spec = """import {test} from '../harness/acceptance_fixture.cjs';
const button = '<button>Inspect</button>';
async function show(page, child, action = button) {
  await page.setContent('<section aria-label="Document">' + action + child + '</section>');
}
function revision(value, action = button, body = value) {
  return '<section aria-label="Revision ' + value + '"><p>' + body + '</p>' + action + '</section>';
}
test('scoped records', async ({page}) => {
  await show(page, revision('A12') + revision('B24'));
  await page.getByRole('region', {name:'Revision B24', exact:true}).getByRole('button', {name:'Inspect'}).click();
});
test('ambiguous parent click', async ({page}) => {
  await show(page, revision('A12'));
  await page.getByRole('region', {name:'Document'}).getByRole('button', {name:'Inspect'}).click();
});
test('duplicate inside record', async ({page}) => { await show(page, revision('A12', button + button)); });
test('duplicate on parent', async ({page}) => { await show(page, revision('A12'), button + button); });
test('missing identity', async ({page}) => { await show(page, revision('A12', button, 'B24')); });
test('unexpected role', async ({page}) => { await show(page, revision('A12', '<a href="/">Inspect</a>')); });
test('unrelated action', async ({page}) => {
  const extra = '<button>Archive</button>'; await show(page, revision('A12', extra), extra);
});
test('nested navigation', async ({page}) => { await show(page, '<nav aria-label="Menu">' + button + '</nav>'); });"""
        with TemporaryDirectory() as directory:
            out = Path(directory)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (out / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            bindings = out / '.arcgen/harness/bindings.json'
            bindings.write_text(json.dumps({'recordRegions': records}))
            with acceptance.on_disk(out, {'records.spec.ts': spec}):
                result = acceptance._report(out, 'records', [], SimpleNamespace(log_tail=lambda: ''),
                    {'ARC_SOURCE_BINDINGS': str(bindings)}, time.monotonic() + 70)
            self.assertEqual((result['passed'], result['total']), (1, 8), result)
            self.assertTrue(result['tests']['scoped records']['passed'])
            for name, case in result['tests'].items():
                if not case['passed']:
                    expected = 'strict mode violation' if name == 'ambiguous parent click' else 'a named part of it'
                    self.assertIn(expected, result['errors'][case['error']])

    def test_named_records_distinguish_accessible_names_from_body_text(self):
        spec = """import {test,expectNamedRecordSet,expectRecordSet} from '../harness/acceptance_fixture.cjs';
test.beforeEach(async ({page}) => {
  await page.setContent('<main><span id="label">Queue B</span><ul><li aria-label="Queue A">A 20 Open</li>' +
    '<li aria-labelledby="label">B 10 Edit</li><li aria-label="Queue A">A 30 Archive</li>' +
    '<li hidden aria-label="Queue C">C</li></ul></main>');
});
const names = ['Queue A', 'Queue B', 'Queue A'];
test('ordered', async ({page}) => { await expectNamedRecordSet(page.getByRole('list'), 'listitem', names, {ordered:true}); });
test('unordered', async ({page}) => { await expectNamedRecordSet(page.getByRole('list'), 'listitem', [...names].sort()); });
test('wrong order', async ({page}) => { await expectNamedRecordSet(page.getByRole('list'), 'listitem', [...names].sort(), {ordered:true}); });
test('wrong multiplicity', async ({page}) => { await expectNamedRecordSet(page.getByRole('list'), 'listitem', ['Queue A','Queue B','Queue B']); });
test('unexpected row', async ({page}) => { await expectNamedRecordSet(page.getByRole('list'), 'listitem', names.slice(0,2)); });
test('text contract', async ({page}) => { await expectRecordSet(page.getByRole('list'), s => s.getByRole('listitem'), r => r,
  ['A 20 Open','B 10 Edit','A 30 Archive'], {ordered:true}); });"""
        with TemporaryDirectory() as directory:
            out = Path(directory)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (out / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name, target_is_directory=True)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            with acceptance.on_disk(out, {'names.spec.ts': spec}):
                result = acceptance._report(out, 'names', [], SimpleNamespace(log_tail=lambda: ''), {}, time.monotonic() + 75)
            passed = {name for name, test in result['tests'].items() if test['passed']}
            self.assertEqual(result['total'], 6, result)
            self.assertEqual(passed, {'ordered', 'unordered', 'text contract'}, result['errors'])

    def test_soft_and_polling_assertions_enter_the_app_and_record_only_observed_labels(self):
        spec = """import {test,expect} from '../harness/acceptance_fixture.cjs';
test.beforeEach(async ({page}) => {
  await page.route('http://app.test/**', route => route.fulfill({contentType:'text/html',
    body:'<h1>Ready</h1><button aria-current="page" checked="literal" pressed="custom">Inbox</button>'}));
});
const heading = (page, name) => page.getByRole('heading', {name, exact:true}).describe('arc-source ' + name);
test('soft first assertion', async ({page}) => {
  await expect.soft(heading(page,'Ready')).toBeVisible();
  await expect.soft(heading(page,'Absent')).not.toBeVisible();
});
test('failure continues', async ({page}) => {
  await expect.soft(heading(page,'Missing')).toBeVisible({timeout:150});
  await expect.soft(heading(page,'Ready')).toBeVisible();
});
test('poll first assertion', async ({page}) => {
  await expect.poll(() => page.getByRole('heading').textContent()).toBe('Ready');
});
test('declared state', async ({page}) => {
  const btn = page.getByRole('button').describe('arc-source 4 R:1 button Inbox');
  await expect(btn).toHaveAttribute('current','page');
  await expect(btn).toHaveAttribute('checked','literal');
  await expect(btn).toHaveAttribute('pressed','custom');
  await expect(btn).not.toHaveAttribute('current','true');
});
test('incorrect state', async ({page}) => {
  await expect(page.getByRole('button').describe('arc-source 4 R:1 button Inbox')).toHaveAttribute('current','true',{timeout:100});
});
test('observed state without source owner', async ({page}) => {
  const btn = page.getByRole('button').describe('arc-locator 4 button Inbox');
  await expect(btn).toBeVisible();
  await expect(btn).toHaveAttribute('current','page');
  await expect(btn).toHaveAttribute('checked','literal');
  await expect(btn).toHaveAttribute('pressed','custom');
  await expect(btn).not.toHaveAttribute('current','true');
});
test('observed incorrect state', async ({page}) => {
  await expect(page.getByRole('button').describe('arc-locator 4 button Inbox')).toHaveAttribute('current','true',{timeout:100});
});
async function fragments(page, content) {
  await page.goto('/');
  const span = '<span role="region" aria-label="Match abc">' + content + '</span>';
  await page.setContent('<section aria-label="Record">' + span + span + '</section>');
}
test('matching fragments', async ({page}) => { await fragments(page, 'AbC'); });
test('wrong fragment text', async ({page}) => { await fragments(page, 'def'); });
test('duplicated actions', async ({page}) => { await fragments(page, '<button>abc</button>');
});"""
        with TemporaryDirectory() as directory:
            out = Path(directory)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (out / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name, target_is_directory=True)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            bindings = out / '.arcgen/harness/bindings.json'
            description = ('Search is case-insensitive. Each matching substring is shown as "Match {query}"(role=region) '
                'inside the record, shows only the matched text.')
            tree = Tree('R', {'R': Requirement('R', 'Find', description, None)})
            fragments = contract.repeated_text_fragments(tree)
            self.assertEqual(fragments, [('Match ', '', True)])
            bindings.write_text(json.dumps({'states': {'current': ['page', 'true'], 'checked': ['literal']}, 'fragments': fragments}))
            with acceptance.on_disk(out, {'assertions.spec.ts': spec}):
                result = acceptance._report(out, 'assertions', [], SimpleNamespace(log_tail=lambda: ''),
                    {'ARC_TEST_URL': 'http://app.test', 'ARC_SOURCE_BINDINGS': str(bindings)}, time.monotonic() + 60)
            self.assertEqual((result['total'], result['passed']), (10, 5), result)
            self.assertTrue(result['tests']['matching fragments']['passed'])
            for label in ['wrong fragment text', 'duplicated actions']:
                self.assertIn('twice in one container', result['errors'][result['tests'][label]['error']])
            self.assertTrue(result['tests']['declared state']['passed'])
            self.assertFalse(result['tests']['incorrect state']['passed'])
            self.assertTrue(result['tests']['observed state without source owner']['passed'])
            self.assertEqual(result['tests']['observed state without source owner']['verified_source'],
                ['arc-locator 4 button Inbox'])
            self.assertFalse(result['tests']['observed incorrect state']['passed'])
            self.assertTrue(result['tests']['poll first assertion']['passed'])
            for title, passed in [('soft first assertion', True), ('failure continues', False)]:
                self.assertEqual(result['tests'][title]['passed'], passed)
                self.assertEqual(result['tests'][title]['verified_source'], ['arc-source Ready'])

    def test_source_fields_use_explicit_text_and_value_assertions(self):
        spec = """import {test,expect} from '../harness/acceptance_fixture.cjs';
test.beforeEach(async ({page}) => {
  await page.route('http://app.test/**', route => route.fulfill({contentType:'text/html',
    body:'<textarea aria-label="Memo">old contents</textarea><div contenteditable role="textbox" aria-label="Editor">custom text</div><p role="status" aria-label="Updated">5 minutes ago</p><p>Ready</p>'}));
  await page.goto('/');
});
const memo = page => page.getByRole('textbox', {name:'Memo'}).describe('arc-source 1 R:1 textbox Memo');
test('live value', async ({page}) => {
  await memo(page).fill('start a.b [v1] end');
  await expect(memo(page)).toHaveValue(/A[.]B \\[V1\\]/i);
  await expect(memo(page)).not.toHaveValue(/aXb/);
  await expect(memo(page)).not.toHaveValue(/old contents/);
  await expect(memo(page)).toContainText('old contents');
  await expect(page.getByRole('textbox',{name:'Memo'})).toContainText('old contents');
  const editor = page.getByRole('textbox',{name:'Editor'}).describe('arc-source 2 R:2 textbox Editor');
  await expect(editor).toContainText('custom');
  await expect(editor).toHaveText('custom text');
  await expect(page.getByRole('status',{name:'Updated',exact:true})).toContainText('ago');
  await expect(page.getByText('Ready',{exact:true})).toBeVisible();
});
test('missing persisted value', async ({page}) => {
  await memo(page).fill('incorrect');
  await expect.soft(memo(page)).toHaveValue('old contents', {timeout:150});
  await expect(page.getByRole('textbox',{name:'Editor'}).describe('arc-source Editor')).toBeVisible();
});
test('wrong editable matcher', async ({page}) => {
  await expect(page.getByRole('textbox',{name:'Editor'})).toHaveValue('custom text', {timeout:150});
});
test('wrong native text matcher', async ({page}) => {
  await memo(page).fill('fresh contents');
  await expect(memo(page)).toHaveText('fresh contents', {timeout:150});
});
test('fragment is not standalone text', async ({page}) => {
  await expect(page.getByText('ago',{exact:true})).toBeVisible({timeout:150});
});
for (const [name, lower, upper] of [
  ['combined field text', 'Lower: 20', 'Upper: 40'],
  ['split field text', '<span>Lower:</span> <b>20</b>', '<span>Upper:</span> <b>40</b>'],
  ['longer field value', 'Lower: 200', 'Upper: 40'],
  ['value in wrong field', 'Lower: 40', 'Upper: 20'],
]) {
  test(name, async ({page}) => {
    await page.setContent('<section aria-label="Limits"><div role="region" aria-label="Lower">' + lower +
      '</div><div role="region" aria-label="Upper">' + upper + '</div></section>');
    const limits = page.getByRole('region', {name:'Limits',exact:true});
    // Both wrong displays contain the expected number somewhere in the summary.
    await expect(limits).toContainText('20');
    if (name === 'longer field value') await expect(limits).toContainText('Lower: 20');
    for (const [label, value] of [['Lower', 'Lower: 20'], ['Upper', 'Upper: 40']]) {
      await expect(limits.getByRole('region', {name:label,exact:true})).toHaveText(value, {timeout:150});
    }
  });
}"""
        with TemporaryDirectory() as directory:
            out = Path(directory)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (out / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name, target_is_directory=True)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            with acceptance.on_disk(out, {'fields.spec.ts': spec}):
                result = acceptance._report(out, 'fields', [], SimpleNamespace(log_tail=lambda: ''),
                    {'ARC_TEST_URL': 'http://app.test'}, time.monotonic() + 60)
            self.assertEqual((result['total'], result['passed']), (9, 3), result)
            for title in ('live value', 'combined field text', 'split field text'):
                self.assertTrue(result['tests'][title]['passed'], result['tests'][title])
            failed = result['tests']['missing persisted value']
            self.assertIn('toHaveValue', result['errors'][failed['error']])
            self.assertIn('arc-source Editor', failed['verified_source'])
            for title, message in [('wrong editable matcher', 'Not an input element'),
                                   ('wrong native text matcher', 'old contents'),
                                   ('fragment is not standalone text', 'element(s) not found')]:
                row = result['tests'][title]
                self.assertFalse(row['passed'], row)
                self.assertIn(message, result['errors'][row['error']])
            for title, received in [('longer field value', 'Lower: 200'), ('value in wrong field', 'Lower: 40')]:
                row = result['tests'][title]
                self.assertFalse(row['passed'], row)
                self.assertIn('toHaveText', result['errors'][row['error']])
                self.assertIn(received, result['errors'][row['error']])

    def test_unprintable_rejection_does_not_create_an_observer_exception(self):
        draft = """import {test,expect} from '../harness/acceptance_fixture.cjs';
for (const [name, reason] of [
  ['null prototype', 'Object.create(null)'],
  ['throwing conversion', '({toString(){throw Error("OBSERVER_CONVERSION_FAILED")}})']
]) {
  test(name, async ({page}) => {
    const observed=[];
    page.on('pageerror',error=>observed.push(error.message));
    await page.route('http://app.test/**', route=>route.fulfill({contentType:'text/html',
      body:'<div id="root"><button>Ready</button></div><script>Promise.reject('+reason+')</script>'}));
    await page.goto('/');
    await expect(page.getByRole('button',{name:'Ready',exact:true})).toBeVisible();
    await expect.poll(()=>page.evaluate(()=>window[Symbol.for('arcgen.documentError')].errors.map(e=>e.message)))
      .toEqual(['Unprintable error value']);
    expect(observed.some(message=>/Cannot convert object to primitive value|OBSERVER_CONVERSION_FAILED/.test(message))).toBe(false);
  });
}
"""
        with TemporaryDirectory() as directory:
            out = Path(directory)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (out / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name, target_is_directory=True)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            with acceptance.on_disk(out, {'rejections.spec.ts': draft}):
                result = acceptance._report(out, 'rejections', [], SimpleNamespace(log_tail=lambda: ''),
                    {'ARC_TEST_URL': 'http://app.test'}, time.monotonic() + 30)
            self.assertEqual((result['total'], result['passed']), (2, 2), result)

    def test_empty_app_and_uncaught_error_must_coincide(self):
        root = '<div id="root"></div>'
        failure = '<script>throw new TypeError("view failed")</script>'
        pages = {
            'fatal': root + failure,
            'rejected': root + '<script>Promise.reject(new Error("view failed"))</script>',
            'blank': root,
            'console': root + '<script>console.error("view failed")</script>',
            'usable': '<div id="root"><button>Save</button></div>' + failure,
            'portal': root + '<dialog open>Review changes</dialog>' + failure,
            'text': root + 'Ready' + failure,
            'recovered': root + '<script>setTimeout(() => root.textContent = "Ready", 220)</script>' + failure,
            'old': root + '<script>if (!sessionStorage.seen) {sessionStorage.seen=1; throw Error("old document");}</script>',
            'stale': '<div id="root"><button onclick="root.replaceChildren()">Clear</button></div>' + failure,
            'cleared': root + '<script>setTimeout(() => { const b = document.createElement("button"); '
                'b.textContent = "Clear"; b.onclick = () => root.replaceChildren(); root.append(b); }, 220)</script>' + failure,
            'frame': root + '<iframe src="/fatal" onload="this.remove()"></iframe>',
        }
        class PageHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Type', 'text/html')
                self.end_headers()
                self.wfile.write(('<!doctype html><body>' + pages.get(self.path[1:], '')).encode())
            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(('127.0.0.1', 0), PageHandler) as http, TemporaryDirectory() as directory, ExitStack() as cleanup:
            Thread(target=http.serve_forever, daemon=True).start()
            cleanup.callback(http.shutdown)
            out = Path(directory)
            acceptance.setup(out)
            if existing := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (out / '.arcgen/harness' / name).symlink_to(Path(existing).resolve() / name, target_is_directory=True)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            tests = ["import {test,expect} from '../harness/acceptance_fixture.cjs';"]
            for case in pages:
                action = 'await page.reload();' if case == 'old' else ''
                if case in ('stale', 'cleared'):
                    action = "await page.getByRole('button').click();"
                tests.append(f"""test('{case} destination', async ({{page}}) => {{
                    await page.goto('/{case}'); {action}
                    await expect(page).toHaveURL(new RegExp('/{case}$'));
                }});""")
            with acceptance.on_disk(out, {'destinations.spec.ts':'\n'.join(tests)}):
                result = acceptance._report(out, 'destinations', [], SimpleNamespace(log_tail=lambda: ''),
                    {'ARC_TEST_URL': f'http://127.0.0.1:{http.server_port}',
                     'ARC_TEST_CLOCK': '2026-07-19T00:00:00.000Z'}, time.monotonic() + 90)
            self.assertNotIn('runner_error', result)
            self.assertEqual(result['total'], len(pages))
            failed = {title.split()[0] for title, test in result['tests'].items() if not test['passed']}
            self.assertEqual(failed, {'fatal', 'rejected'}, result['errors'])
            for case in failed:
                test = result['tests'][case + ' destination']
                reason = result['errors'][test['error']]
                self.assertIn('Application root remained empty', reason)
                self.assertIn('view failed', reason)
                self.assertTrue(any(e['route'] == '/' + case and 'view failed' in e['message'] for e in test['pageErrors']))

    def test_click_flow_failure_evidence_and_fixed_rerun(self):
        fixed={'value':False,'duplicate':False,'header':False,'rows':False}
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                if self.path=='/api/save':
                    self.send_response(200 if fixed['value'] else 503)
                    self.end_headers();self.wfile.write(b'fixture backend unavailable');return
                self.send_response(200);self.send_header('Content-Type','text/html');self.end_headers()
                extra=b'<a href="/open">Open</a><button>Open</button>' if fixed['duplicate'] else b''
                header=b'<header><button>Sign in</button></header>' if fixed['header'] else b''
                rows=(b'<div role="row" aria-label="A item"><section aria-label="Unit price">1</section></div>'
                    b'<div role="row" aria-label="B item"><section aria-label="Unit price">2</section></div>'
                    b'<div role="row" aria-label="A item"><section aria-label="Unit price">1</section></div>') if fixed['rows'] else b''
                self.wfile.write(header+rows+b'''<button onclick="save()">Create item</button><div id="items"></div>
                  <script>async function save(){let r=await fetch('/api/save');
                  if(r.ok) document.getElementById('items').innerHTML='<section aria-label="Created item">Saved'''+extra+b'''</section>';
                  else console.error('fixture save failed');}</script>''')
        http=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=Thread(target=http.serve_forever,daemon=True);thread.start()
        server=SimpleNamespace(start=lambda **kw:True,url=f'http://127.0.0.1:{http.server_port}',log_tail=lambda:'fixture server log')
        tree=Tree('ROOT',{'ROOT':Requirement('ROOT','Fixture','',None)})
        try:
            with TemporaryDirectory() as directory, patch('arcgen.checks.Server') as constructor:
                constructor.return_value.__enter__.return_value=server
                out=Path(directory);acceptance.setup(out)
                harness=out/'.arcgen/harness'
                existing=os.getenv('ARC_TEST_HARNESS')
                if existing:
                    for name in ['node_modules','browsers']:
                        (harness/name).symlink_to(Path(existing).resolve()/name,target_is_directory=True)
                else:self.assertTrue(browser_check.install(out)['ok'])
                (out/'.arcgen/e2e/flow.spec.ts').write_text('''
import {test,expect} from '../harness/acceptance_fixture.cjs';
test('FLOW-1 create item',async({page})=>{
  await test.step('Given a fresh workspace',async()=>{await page.goto('/');});
  await test.step('When clicking Create item',async()=>{await page.getByRole('button',{name:'Create item',exact:true}).click();});
  await test.step('Then the created item is visible',async()=>{
    await expect(page.getByRole('region',{name:'Created item',exact:true})).toBeVisible({timeout:300});
  });
});''')
                before=acceptance.run(out,tree,'before',rebuild=False)
                self.assertEqual(before['total'],1,before)
                self.assertEqual(before['passed'],0)
                failed=before['tests']['FLOW-1 create item']
                self.assertIn('Create item',failed['aria'])
                self.assertTrue(any(e.get('status')==503 for e in failed['apiErrors']))
                self.assertIn('fixture save failed',failed['consoleErrors'])
                self.assertIn('Created item',json.dumps(before['errors']))
                self.assertIn('Then the created item',json.dumps(failed['steps']))
                self.assertEqual(failed['url'],server.url+'/')
                self.assertEqual(before['server_log'],'fixture server log')
                fixed['value']=True
                after=acceptance.run(out,tree,'after',rebuild=False)
                self.assertEqual(after['passed'],1,after)
                fixed['duplicate']=True  # a link and a button named Open in one section: graders find two
                hazard=acceptance.run(out,tree,'hazard',rebuild=False)
                self.assertEqual(hazard['passed'],0,hazard)
                self.assertIn('Strict-mode hazard',json.dumps(hazard['errors']))
                self.assertIn('Names: Open',json.dumps(hazard['errors']))
                self.assertEqual(hazard['tests']['FLOW-1 create item']['url'], server.url+'/')
                self.assertIn('link "Open"', hazard['tests']['FLOW-1 create item']['aria'])
                fixed['duplicate']=False;fixed['header']=True  # two exact-name Sign in buttons
                (out/'.arcgen/e2e/flow.spec.ts').write_text((out/'.arcgen/e2e/flow.spec.ts').read_text().replace(
                    "await page.goto('/');","await page.goto('/');await page.evaluate(()=>document.body.insertAdjacentHTML('beforeend','<main><button>Sign in</button></main>'));"))
                header=acceptance.run(out,tree,'header',rebuild=False)
                self.assertIn('Sign in (header and page)',json.dumps(header['errors']))
                fixed['header']=False;fixed['rows']=True  # a widget repeating its host's row (full prestashop REQ-4.1)
                rows=json.dumps(acceptance.run(out,tree,'rows',rebuild=False)['errors'])
                self.assertIn('A item (two items)',rows)
                self.assertNotIn('Unit price',rows)  # one per row is per-item, not a duplicate
                fixed['rows']=False  # a region named like a field on a form the test leaves (full stackoverflow)
                (out/'.arcgen/e2e/flow.spec.ts').write_text((out/'.arcgen/e2e/flow.spec.ts').read_text().replace(
                    "<main><button>Sign in</button></main>","<section aria-label=\"Tags\">x</section><label for=t>Tags</label><input id=t>").replace(
                    "await page.getByRole('button',{name:'Create item',exact:true}).click();",
                    "await page.getByRole('textbox',{name:'Tags',exact:true}).fill('a');"
                    "await page.evaluate(()=>{document.querySelectorAll('section,label,input').forEach(e=>e.remove());"
                    "history.pushState(null,'','/finished');});"
                    "await page.getByRole('button',{name:'Create item',exact:true}).click();"))
                form=acceptance.run(out,tree,'form',rebuild=False)
                self.assertIn('Tags (label matches input and section[aria-label]) (on /)',str(form['errors']))
                observed=form['tests']['FLOW-1 create item']
                self.assertEqual(observed['url'],server.url+'/')
                self.assertIn('textbox "Tags"', observed['aria'])
                tree.nodes['ROOT'].text = ('"Change plan"(role=region) contains "Continue"(role=button). '
                    '"Chooser"(role=dialog) and "Shortcuts"(role=navigation) each offer an item.')
                (out/'.arcgen/e2e/flow.spec.ts').write_text("""
import {test,expect} from '../harness/acceptance_fixture.cjs';
const html = `<header><button>Continue</button></header><section aria-labelledby="title">
  <h2 id="title">Change plan</h2><button onclick="this.textContent='Done'">Continue</button></section>`;
test('SCOPED distinct actions', async ({page}) => {
  await page.setContent(html);
  await page.getByRole('banner').getByRole('button',{name:'Continue'}).click();
  const panel = page.getByRole('region',{name:'Change plan'});
  await panel.getByRole('button',{name:'Continue'}).click();
  await expect(panel.getByRole('button',{name:'Done'})).toBeVisible();
});
test('ROOT ambiguous click', async ({page}) => {
  await page.setContent(html);
  await page.getByRole('button',{name:'Continue', exact:true}).click();
});
test('THREE extra copy', async ({page}) => {
  await page.setContent(html + '<button>Continue</button>');
});
const field = '<label><input type="checkbox">Public</label>';
const action = '<button aria-label="Public">Public</button>';
test('SEPARATE named choices', async ({page}) => {
  await page.setContent('<nav aria-label="Shortcuts">' + action + '</nav><div role="dialog" aria-label="Chooser">' + field + '</div>');
  await page.getByRole('dialog', {name:'Chooser'}).getByRole('checkbox', {name:'Public'}).check();
});
test('SAME field and action', async ({page}) => {
  await page.setContent('<div role="dialog" aria-label="Chooser">' + action + field + '</div>');
});
test('DATA rendered value and option', async ({page}) => {
  await page.setContent('<table><tr><th aria-label="Public">Public</th></tr></table>'
    + '<section hidden aria-label="Public"></section><dialog open>' + field + '</dialog>');
  await page.getByRole('checkbox', {name:'Public'}).check();
});
test('CLOSED earlier collision', async ({page}) => {
  await page.setContent('<main>' + action + field + '</main>');
  await page.getByRole('checkbox', {name:'Public'}).check();
  await page.close();
});""")
                scoped = acceptance.run(out,tree,'scoped',rebuild=False)
                self.assertTrue(scoped['tests']['SCOPED distinct actions']['passed'], scoped)
                self.assertFalse(scoped['tests']['ROOT ambiguous click']['passed'])
                self.assertIn('strict mode violation', str(scoped['errors']))
                self.assertFalse(scoped['tests']['THREE extra copy']['passed'])
                self.assertIn('Continue (header and page)', str(scoped['errors']))
                self.assertTrue(scoped['tests']['SEPARATE named choices']['passed'], scoped)
                self.assertTrue(scoped['tests']['DATA rendered value and option']['passed'], scoped)
                self.assertFalse(scoped['tests']['SAME field and action']['passed'])
                self.assertIn('Public', scoped['errors'][scoped['tests']['SAME field and action']['error']])
                closed = scoped['tests']['CLOSED earlier collision']
                self.assertIn('label matches input and button[aria-label]', scoped['errors'][closed['error']])
                self.assertIn('checkbox "Public"', closed['aria'])
                self.assertEqual(constructor.call_count,7)
        finally:http.shutdown();http.server_close();thread.join()
