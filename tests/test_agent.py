"""Offline repair-loop tests use fake function-calling responses, never paid models."""
import copy
import json
from concurrent.futures import Future
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from arcgen import agent, acceptance, llm, pipeline, repair_runtime, request_window, scaffold
from arcgen.agent_tools import Tools
from arcgen.requirements import Requirement, Tree


def result(passed=0, total=10):
    return {'exit': 0 if passed == total else 1, 'passed':passed, 'total':total,
            'tests':{f'test {i}':{'passed':i < passed} for i in range(total)}}


def turn(name, **args):
    value = {'role':'assistant', 'reasoning_content':'retained reasoning', 'tool_calls':[
        {'id':'call-1', 'type':'function', 'function':{'name':name,'arguments':json.dumps(args)}}]}
    return SimpleNamespace(message=SimpleNamespace(model_dump=lambda **kw:copy.deepcopy(value)))


class ToolsTest(unittest.TestCase):
    def test_requests_advertise_only_available_tools_even_after_reasoning_retry(self):
        for free in (False, True):
            offered = {}
            for building in (True, False):
                messages = [{'role': 'assistant', 'reasoning_content': 'previous reply'}]
                with patch.object(llm, '_complete', side_effect=[llm.ReasoningRejected('unsupported'), turn('finish')]) as model:
                    agent._agent_choice(messages, 'phase', {'free': free}, 500, lambda: 60,
                        SimpleNamespace(building=building, cut_offs=0, prefix_changed=False,
                            reasoning_rejected=False), True)
                first, retry = model.call_args_list
                self.assertEqual(first.args[4], retry.args[4])
                offered[building] = [tool['function']['name'] for tool in first.args[4]]
            build, repair = offered[True], offered[False]
            self.assertEqual(repair[:len(build)], build)
            self.assertEqual(set(repair[len(build):]), {'run_tests', 'dispute_test', 'replay_tests'})
            self.assertTrue(set(build).isdisjoint(repair[len(build):]))
            self.assertIn('finish', build)
            for name in ('shell', 'browse'):
                self.assertEqual(name in build, free)

    def test_placeholder_navigation_feedback_for_app_writes(self):
        path = 'frontend/src/pages/A.tsx'
        anchor = '''<a onClick={e => { e.preventDefault(); update(); }}
            href={ '#'}>Use option</a>'''
        original = 'export default () => <div>' + anchor * 3 + '</div>'
        saved = self.state.write_file(path, original)
        self.assertEqual(saved.count('cancels navigation'), 1)
        self.assertNotIn('cancels navigation', self.state.edit_file(path, '<div>', '<div role="region">'))
        fixed = 'export default () => <button onClick={update}>Use option</button>'
        self.assertNotIn('cancels navigation', self.state.write_file(path, fixed))
        self.assertEqual(sum('cancels navigation' in note for note in
            self.state._after_shell({path: fixed.encode()}, {path: original.encode()})), 1)

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        self.spec = {**scaffold.EMPTY_SPEC, 'modules':[
            {'id':'a','pages':[{'component':'A','route':'/'}]},
            {'id':'b','pages':[{'component':'B','route':'/b'}]}]}
        self.tree = Tree('ROOT', {'ROOT':Requirement('ROOT','Fixture','Source',None,
            scenarios=[{'id':str(i),'steps':[]} for i in range(10)])})
        for path in ['frontend/src/pages/A.tsx','frontend/src/pages/B.tsx','.arcgen/e2e/a.spec.ts']:
            target = self.out / path
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_text('original\noriginal\n')
        for name in ('a', 'b'):
            route = self.out / f'backend/src/routes/{name}.ts'
            route.parent.mkdir(parents=True, exist_ok=True)
            route.write_text('export function register(app, db) {}\n')
        self.state = Tools(self.out,self.spec,self.tree,result(),lambda:1000)
        self.patcher = patch.object(llm,'USAGE',llm.Usage())
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def test_replay_hint_only_for_an_isolated_recovery_on_the_same_revision(self):
        initial = {'exit': 1, 'passed': 0, 'total': 1, 'tests': {'FLOW Choose': {'passed': False}}}
        selected = {'exit': 0, 'passed': 1, 'total': 1, 'tests': {'FLOW Choose': {'passed': True}}}
        with patch.object(acceptance, 'run', return_value=selected):
            for edited in (False, True):
                state = Tools(self.out, self.spec, self.tree, initial, lambda: 1000)
                if edited:
                    state.write_file('frontend/src/pages/A.tsx', 'edited')
                self.assertEqual('passed alone' in state.run_tests('FLOW'), not edited)
                self.assertEqual(state.best_score, 0)

    def test_a_full_run_clearly_below_the_best_is_reverted_at_once(self):
        with patch.object(acceptance, 'run', return_value=result(8)):
            self.state.run_tests(fresh=True)
        self.state.write_file('frontend/src/pages/A.tsx', 'broken edit')
        worse = result(5)
        worse['tests']['test 9'] = {'passed': True}
        with patch.object(acceptance, 'run', return_value=worse):
            message = self.state.run_tests()
        self.assertIn('below the best 8', message)
        self.assertIn('test 5, test 6, test 7', message)  # broke
        self.assertIn('undid these gains: test 9', message)
        self.assertEqual((self.out / 'frontend/src/pages/A.tsx').read_text(), 'original\noriginal\n')
        self.assertEqual((self.state.reverts, self.state.latest['passed'], self.state.dirty), (1, 8, True))
        with patch.object(acceptance, 'run', return_value=result(7)):  # within the margin: kept, not reverted
            self.assertNotIn('restored to the best', str(self.state.run_tests()))
        self.assertEqual(self.state.reverts, 1)

    def test_equal_score_delivery_fix_survives_later_regression(self):
        route = 'backend/src/routes/a.ts'
        (self.out / route).unlink()
        state = Tools(self.out, self.spec, self.tree, result(8), lambda:1000)
        state.write_file(route, 'export function register(app, db) {}\n')
        with patch.object(acceptance, 'run', return_value=result(8)):
            state.run_tests()
        self.assertEqual(state.best_revision, state.revision)
        self.assertEqual(state.best_unfinished, set())
        state.write_file('frontend/src/pages/B.tsx', 'broken')
        with patch.object(acceptance, 'run', return_value=result(4)):
            state.run_tests()
        self.assertEqual(state.reverts, 1)
        self.assertEqual(state.placeholders(), [])
        self.assertTrue((self.out / route).is_file())

    def test_rollback_restores_matching_report_after_intermediate_full_and_subset(self):
        best, intermediate, subset, regressed = result(8), result(7), result(1, 1), result(4)
        with patch.object(acceptance, 'run', side_effect=[best, intermediate, subset, regressed, best]):
            self.state.run_tests(fresh=True)
            best_path = self.state.full_evidence
            self.state.run_tests(fresh=True)
            self.state.run_tests('selected')
            self.state.write_file('frontend/src/pages/A.tsx', 'changed after subset')
            self.state.run_tests(fresh=True)
            snapshot = json.loads(self.state.context_snapshot())
            self.assertEqual(snapshot['latest_full_suite'], {'passed': 8, 'total': 10})
            self.assertEqual(snapshot['full_suite_evidence'], best_path)
            self.assertEqual(json.loads((self.out / best_path).read_text()), best)
            diagnostic = self.out / snapshot['latest_diagnostic_evidence']
            self.assertEqual(json.loads(diagnostic.read_text()), regressed)
            self.assertEqual(snapshot['current_files_test_status'], 'unverified')
            self.assertIsNone(self.state.full_revision)
            self.state.run_tests()
        self.assertEqual(json.loads(self.state.context_snapshot())['current_files_test_status'], 'verified')

    def test_rollback_materializes_an_undigested_initial_checkpoint(self):
        best = result(8)
        state = Tools(self.out, self.spec, self.tree, best, lambda: 1000)
        with patch.object(acceptance, 'run', side_effect=[result(7), result(4)]):
            state.run_tests(fresh=True)
            state.write_file('frontend/src/pages/A.tsx', 'changed after checkpoint')
            state.run_tests(fresh=True)
        self.assertEqual(json.loads((self.out / state.full_evidence).read_text()), best)
        self.assertEqual(json.loads((self.out / state.latest_evidence).read_text())['passed'], 4)

    def test_new_best_report_replaces_previous_checkpoint_evidence(self):
        with patch.object(acceptance, 'run', side_effect=[result(6), result(9), result(8), result(5)]):
            self.state.run_tests(fresh=True)
            old = self.state.best_evidence
            self.state.run_tests(fresh=True)
            new = self.state.best_evidence
            self.state.write_file('frontend/src/pages/A.tsx', 'changed after new best')
            self.state.run_tests(fresh=True)
            self.state.run_tests(fresh=True)
        self.assertNotEqual(old, new)
        self.assertEqual(self.state.full_evidence, new)
        self.assertEqual(json.loads((self.out / new).read_text())['passed'], 9)

    def test_failed_rollback_keeps_current_report_evidence(self):
        with patch.object(acceptance, 'run', return_value=result(8)):
            self.state.run_tests(fresh=True)
        best_path = self.state.best_evidence
        failed = result(4)
        self.state.write_file('frontend/src/pages/A.tsx', 'changed before failed restore')
        self.state.restore_error = {'message': 'cannot restore', 'current_preserved': True}
        with patch.object(acceptance, 'run', return_value=failed), patch.object(self.state, 'restore', return_value=False):
            self.state.run_tests(fresh=True)
        self.assertEqual(self.state.best_evidence, best_path)
        self.assertNotEqual(self.state.full_evidence, best_path)
        self.assertEqual(self.state.full_evidence, self.state.latest_evidence)
        self.assertEqual(json.loads((self.out / self.state.full_evidence).read_text()), failed)

    def test_new_best_spill_failure_cannot_restore_previous_checkpoint_report(self):
        with patch.object(acceptance, 'run', return_value=result(6)):
            self.state.run_tests(fresh=True)
        old = self.state.best_evidence
        with patch.object(acceptance, 'run', return_value=result(9)), \
                patch.object(self.state, 'write_spill', side_effect=OSError('temporary storage failure')):
            with self.assertRaises(OSError):
                self.state.run_tests(fresh=True)
        self.assertIsNone(self.state.best_evidence)
        self.assertIsNone(json.loads(self.state.context_snapshot())['full_suite_evidence'])
        self.state.write_file('frontend/src/pages/A.tsx', 'changed after spill failure')
        with patch.object(acceptance, 'run', return_value=result(5)):
            self.state.run_tests(fresh=True)
        self.assertNotEqual(self.state.full_evidence, old)
        self.assertEqual(json.loads((self.out / self.state.full_evidence).read_text())['passed'], 9)

    def test_lazy_checkpoint_spill_failure_drops_discarded_full_report_link(self):
        state = Tools(self.out, self.spec, self.tree, result(8), lambda: 1000)
        with patch.object(acceptance, 'run', return_value=result(7)):
            state.run_tests(fresh=True)
        state.write_file('frontend/src/pages/A.tsx', 'changed before spill failure')
        with patch.object(acceptance, 'run', return_value=result(4)), \
                patch.object(state, 'write_spill', side_effect=OSError('temporary storage failure')):
            with self.assertRaises(OSError):
                state.run_tests(fresh=True)
        snapshot = json.loads(state.context_snapshot())
        self.assertEqual(snapshot['latest_full_suite']['passed'], 8)
        self.assertIsNone(snapshot['full_suite_evidence'])
        self.assertEqual(snapshot['current_files_test_status'], 'unverified')

    def test_delivery_tie_cannot_trade_missing_files_or_reduce_existing_evidence(self):
        route = 'backend/src/routes/a.ts'
        other = 'backend/src/routes/b.ts'
        body = 'export function register(app, db) {}\n'
        for changed in ('trade', 'more_missing', 'source_lost', 'entry_worse', 'entry_unavailable', 'pass_exchange'):
            with self.subTest(changed=changed):
                (self.out / route).unlink(missing_ok=True)
                (self.out / other).write_text(body)
                initial = {**result(8), 'entry_problems': []}
                initial['tests']['test 0']['verified_source'] = ['visible action']
                state = Tools(self.out, self.spec, self.tree, initial, lambda:1000)
                if changed != 'more_missing':
                    state.write_file(route, body)
                if changed in ('trade', 'more_missing'):
                    (self.out / other).unlink()
                    state.dirty = True
                    state.revision += 1
                candidate = copy.deepcopy(initial)
                if changed == 'source_lost':
                    candidate['tests']['test 0'].pop('verified_source')
                elif changed == 'entry_worse':
                    candidate['entry_problems'] = ['missing action']
                elif changed == 'entry_unavailable':
                    candidate.pop('entry_problems')
                    candidate['entry_unavailable'] = 'browser unavailable'
                elif changed == 'pass_exchange':
                    candidate['tests']['test 0']['passed'] = False
                    candidate['tests']['test 9']['passed'] = True
                with patch.object(acceptance, 'run', return_value=candidate):
                    state.run_tests()
                self.assertEqual(state.best_revision, 0)
                self.assertEqual(state.best_unfinished, {route})

    def test_scope_union_readonly_traversal_symlink_and_lint(self):
        self.state.write_file('frontend/src/pages/B.tsx','cross-module fix')
        for path in ['frontend/src/App.tsx','.arcgen/e2e/a.spec.ts','../escape.ts','/tmp/x.ts',
                     'frontend/src/components/a/../../pages/A.tsx','.env']:
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.state.write_file(path,'bad')
        (self.out/'frontend/src/components').mkdir()
        (self.out/'frontend/src/components/a').symlink_to('/tmp',target_is_directory=True)
        with self.assertRaises(ValueError):
            self.state.write_file('frontend/src/components/a/escape.ts','bad')
        with self.assertRaisesRegex(ValueError,'forbidden'):
            self.state.write_file('frontend/src/pages/A.tsx','new CustomEvent("guess")')
        with self.assertRaises(ValueError):
            self.state.read_file('../scripts/repro_keep.py')
        with self.assertRaisesRegex(ValueError, 'hidden'):
            self.state.read_file('.arcgen/e2e/a.spec.ts')
        self.assertEqual(self.state.search('original', '**/*.spec.ts'), '')
        (self.out/'.arcgen/vision.json').write_text('{"source":"radio"}')
        self.assertIn('radio',self.state.read_file('.arcgen/vision.json'))
        with self.assertRaises(ValueError):
            self.state.write_file('.arcgen/vision.json','changed')

    def test_digits_only_failure_with_source_formatted_status(self):
        self.state.tree = Tree('R', {'R': Requirement('R', '', '', None, children=['A', 'B']),
            'A': Requirement('A', '', 'A numeric "Progress"(role=status).', 'R'),
            'B': Requirement('B', '', '"Progress"(role=status) shows <done> of <total>.', 'R')})
        error = ('Error: expect(locator).toHaveText(expected) failed\n\nLocator: arc-source 52 A:1 status Progress\n'
            + r'Expected pattern: /^\d+$/' + '\nReceived string:  "7 of 11"')
        def digest(message):
            return self.state.digest({'passed': 0, 'total': 1, 'errors': {'1': message},
                'tests': {'s inspect': {'passed': False, 'error': '1'}}})
        self.assertIn('matches the format in B', digest(error))
        for old, new in [('7 of 11', '7 from 11'), ('status Progress', 'status Drafts'),
                         ('A:1', 'A:2'), (r'/^\d+$/', '/^42$/'), (').toHaveText', ').not.toHaveText')]:
            with self.subTest(new=new):
                self.assertNotIn('matches the format', digest(error.replace(old, new)))
        self.assertNotIn('matches the format', digest(error.replace('arc-source 52 A:1', 'arc-locator 52')))

    def test_test_results_come_back_as_a_compact_digest(self):
        notice = 'This build did not import 1 of the modules under src/pages (Profile.tsx).'
        full = {'passed':1, 'total':2, 'page_module_notice':notice, 'errors':{'1':'\x1b[31mError: locator.click: Log in\x1b[39m'}, 'tests':{
            'SCN-1 ok':{'passed':True},
            'SCN-2 login':{'passed':False, 'error':'1', 'url':'/login', 'aria':'x' * 5000,
                'apiErrors':[{'method':'POST', 'status':409, 'url':'http://local/api/associations?record=private'}],
                'steps':[{'title':'Given: anonymous'}, {'title':'When: Click Log in', 'error':{'message':'m'}}]}}}
        with patch.object(acceptance, 'run', return_value=full):
            text = self.state.dispatch('run_tests', {'fresh': True})
        self.assertTrue(text.startswith('passed 1 of 2. Full evidence'))
        self.assertIn('[1] 1 test(s): Error: locator.click: Log in', text)
        self.assertIn(notice, text)
        self.assertIn('HTTP 409 during this group: POST /api/associations', text)
        self.assertNotIn('record=private', text)
        self.assertIn('- SCN-2 login at: When: Click Log in (url /login)', text)
        self.assertIn('Page at failure:\n' + 'x' * 1500 + '\n', text + '\n')  # snapshot kept short
        self.assertNotIn('x' * 1501, text)
        spill = text.split('errors): ')[1].split('\n')[0]
        saved = json.loads((self.out / spill).read_text())
        self.assertEqual(saved['tests']['SCN-2 login']['aria'], 'x' * 5000)
        passing = dict(result(2, 2), page_module_notice=notice)
        self.assertNotIn(notice, self.state.digest(passing))
        for gap in ({'scenario_coverage': {'listed': 2, 'required': 3, 'unlisted': ['S-3']}},
                    {'entry_problems': ['No link to settings']}):
            self.assertIn(notice, self.state.digest({**passing, **gap}))

    def test_write_observations_are_bounded_diagnostics_not_success_or_payloads(self):
        from arcgen.agent_tools import _recent_writes
        writes = [{'method':'POST', 'path':f'/api/items/{i}?private=query#fragment', 'status':200}
                  for i in range(8)]
        writes[-1]['transferFailed'] = True
        full = {'passed':0, 'total':2, 'errors':{'one':'Expected current item to change'}, 'tests':{
            'S first':{'passed':False, 'error':'one', 'recentMutations':writes},
            'T other':{'passed':False, 'error':'one', 'recentMutations':[
                {'method':'DELETE', 'path':'/unrelated', 'status':204}]}}}
        original = copy.deepcopy(full)
        text = self.state.digest(full)
        self.assertIn('HTTP status does not prove persisted state', text)
        self.assertIn('POST /api/items/5 -> 200', text)
        self.assertIn('POST /api/items/7 -> 200 (response transfer failed)', text)
        for omitted in ('/api/items/4', 'private', 'query', 'fragment', '/unrelated'):
            self.assertNotIn(omitted, text)
        compact = self.state.digest(full, inline_limit=1)
        self.assertIn('Last observed write (HTTP status only): POST /api/items/7 -> 200', compact)
        self.assertNotIn('/api/items/6', compact)
        self.assertEqual(full, original)
        invalid = [None, {'method':'GET', 'path':'/read', 'status':200},
            {'method':'POST', 'path':'//foreign/api', 'status':200},
            {'method':'POST', 'path':'/api', 'status':True},
            {'method':'POST', 'path':'/api', 'status':999},
            {'method':'POST', 'path':42, 'status':'failed'}]
        self.assertEqual(_recent_writes({'recentMutations':invalid}), [])
        self.assertEqual(_recent_writes({'recentMutations':{'path':'/api'}}), [])
        self.assertEqual(_recent_writes({'recentMutations':[
            {'method':'PATCH', 'path':'/draft', 'status':'pending'},
            {'method':'DELETE', 'path':'/draft', 'status':'failed'}]}),
            ['PATCH /draft -> pending', 'DELETE /draft -> failed'])

    def test_native_option_click_evidence_keeps_missing_choices_and_custom_popups_distinct(self):
        click = {'operation':'Click', 'target':"getByRole('option', { name: 'Evening', exact: true })"}
        owner = {'operation':'Click', 'target':'arc-source 45 R:1 combobox Delivery'}
        timeout = ('Timeout exceeded.\nCall log:\n  - locator resolved to <option value="E">Evening</option>\n'
                   '  - attempting click action\n    - element is not visible\n')
        def failure(error, prior=owner, action=click):
            return {'passed':False, 'error':error, 'previous_actions':[prior], 'failed_operation':action}
        rows = {'S1':failure('html'),
                'S2':failure('html', {**owner, 'target':'arc-locator 45 combobox Delivery'}), 'S3':failure('absent'),
                'S4':failure('custom'), 'S5':failure('disabled'),
                'S6':failure('html', {**owner, 'target':'arc-source 45 R:1 button Delivery'}),
                'S7':failure('html', action={**click, 'operation':'Expect'})}
        report = {'tests':rows, 'passed':0, 'total':len(rows), 'errors':{'html':timeout,
                  'absent':'Timeout exceeded while waiting for an option', 'custom':timeout.replace('<option ', '<li '),
                  'disabled':timeout.replace('not visible', 'not enabled')}}
        for limit in (20000, 300):
            digest = self.state.digest(report, inline_limit=limit)
            self.assertIn('2 test(s) clicked Delivery, then resolved an HTML option (Evening)', digest)
            self.assertIn('passed 0 of 7', digest)
            self.assertEqual(json.loads((self.out / self.state.latest_evidence).read_text()), report)

    def test_long_locator_leaves_room_for_actual_values_in_repair_evidence(self):
        target = "getByRole('row')." * 60 + "getByRole('cell')"
        error = ('Error: item status\n\nexpect(locator).toContainText(expected) failed\nLocator: ' + target +
                 '\nExpected substring: "open"\nReceived string: "Box A\nOpen"\n\nCall log:\n' + target)
        report = {'tests': {'S inspect': {'passed': False, 'error': '1'}}, 'errors': {'1': error}}
        digest = self.state.digest(report)
        preview = digest.split('[1] 1 test(s): ')[1].split('\n- S inspect')[0]
        self.assertLessEqual(len(preview), 500)
        self.assertIn("getByRole('cell')", preview)
        self.assertIn('Expected substring: "open"\nReceived string: "Box A\nOpen"', preview)
        self.assertEqual(json.loads((self.out / self.state.latest_evidence).read_text())['errors']['1'], error)

        for text in ['short', error.replace('Received string:', 'Timeout:'), error.replace('Call log:', 'Stack:'),
                     error.replace('Box A\nOpen', 'Box A\nReceived: multiple labels'),
                     error.replace(target, 'cell', 1)]:
            report['errors']['1'] = text
            self.assertIn(text[:500], self.state.digest(report))

    def test_case_read_pairs_authored_evidence_with_its_own_source_step(self):
        setup = {'id':'move-1', 'Given':'A register has five places.'}
        change = {'id':'move-10', 'given':'A' * 2400 + ' The batch belongs to North.',
                  'When':'Reduce capacity to three and move four parcels.', 'Then':'The move is rejected.'}
        self.tree.nodes['ROOT'].scenarios = [
            {'id':'R', 'steps':[setup, change]}, {'id':'R2', 'steps':[setup]}]
        row = {'passed':False, 'failed_operation':{'group':'move-10: authored words'}, 'error':'one'}
        full = {'tests':{'R: move':row, 'R2 setup':{'passed':False}},
                'errors':{'one':'The author expected the previous capacity.'}}
        def read():
            self.state.digest(full)
            return self.state.read_file(self.state.latest_evidence, scenario='R')
        actual = read()
        self.assertIn('original_source_step', actual)
        self.assertIn('The move is rejected.', actual)
        self.assertIn('Reduce capacity to three', actual)
        self.assertIn('chars omitted]', actual)
        self.assertIn('The batch belongs to North.', actual)
        self.assertIn('The author expected the previous capacity.', actual)
        self.assertNotIn('five places', actual)
        self.assertIn('five places', self.state.read_file(self.state.latest_evidence, scenario='R2'))
        self.assertEqual(json.loads((self.out / self.state.latest_evidence).read_text()), full)
        row['failed_operation']['group'] = 'helper without an identified step'
        self.assertNotIn('original_source_step', read())
        row.update(passed=True, failed_operation={'group':'move-1'})
        self.assertNotIn('original_source_step', read())

    def test_group_report_reads_follow_its_own_saved_evidence_after_restart(self):
        row = {'passed':False, 'error':'one'}
        original = {'passed':0, 'total':1, 'tests':{'S inspect':row}, 'errors':{'one':'original action failed'}}
        digest = self.state.digest(original, inline_limit=1)
        grouped = digest.split('Full grouped report: ')[1].split()[0]
        raw = self.state.latest_evidence
        self.state.digest({**original, 'errors':{'one':'later action failed'}})
        resumed = Tools(self.out, self.spec, self.tree, {}, lambda: 1000)
        actual = resumed.read_file(grouped, scenario='S')
        self.assertEqual(actual, resumed.read_file(raw, scenario='S'))
        self.assertIn('original action failed', actual)
        self.assertIn('found 0', resumed.dispatch('read_file', {'path':grouped, 'scenario':'groups'}))
        fake = self.state.write_spill((self.out / grouped).read_text().replace(raw, '../private.txt'))
        self.assertIn('Use the full evidence file', resumed.dispatch('read_file', {'path':fake, 'scenario':'S'}))

    def test_read_one_scenario_from_a_saved_full_suite(self):
        full = {'tests': {'S alpha': {'passed': True}, 'S beta': {'passed': False, 'error': 'one'},
                          'S-22: large': {'passed': False, 'error': 'two', 'aria': 'a' * 65000,
                                          'steps': [{'title': 'Visible after refresh'}]}},
                'errors': {'one': 'other error', 'two': 'Element absent'}}
        self.state.digest(full)
        path = self.state.latest_evidence
        resumed = Tools(self.out, self.spec, self.tree, {}, lambda: 1000)
        self.assertIn('found 2', resumed.dispatch('read_file', {'path': path, 'scenario': 'S'}))
        self.assertIn('found 0', resumed.dispatch('read_file', {'path': path, 'scenario': 'S-2'}))
        passed = resumed.read_file(path, scenario='S alpha')
        self.assertIn('"passed": true', passed)
        self.assertNotIn('other error', passed)
        self.assertIn('Use scenario with a saved test evidence path', resumed.dispatch('read_file',
                      {'path': 'frontend/src/pages/A.tsx', 'scenario': 'S'}))
        self.assertIn('other error', resumed.read_file(path))
        offset, pages = 0, []
        while True:
            page = resumed.dispatch('read_file', {'path': str(resumed.output / path), 'scenario': 'S-22', 'offset': offset})
            self.assertLessEqual(len(page), 20000)
            lines = page.splitlines()
            self.assertTrue(lines[0].startswith(f'{offset + 1}: '), lines[0][:120])
            if lines[-1].startswith('Continue this read'):
                offset = int(lines.pop().split('offset=')[1].rstrip('.'))
                self.assertGreater(offset, len(pages))
            else:
                pages.extend(lines)
                break
            pages.extend(lines)
        text = '\n'.join(line.partition(': ')[2] for line in pages)
        self.assertIn('Element absent', text)
        self.assertIn('Visible after refresh', text)
        expected = {'title': 'S-22: large', 'passed': False, 'error': 'two', 'group_error_message': 'Element absent',
                    'steps': [{'title': 'Visible after refresh'}], 'aria': 'a' * 65000}
        segments = [line[i:i+1000] for line in json.dumps(expected, indent=2).splitlines()
                    for i in range(0, max(1, len(line)), 1000)]
        self.assertEqual(pages, [f'{i}: {segment}' for i, segment in enumerate(segments, 1)])
        self.assertNotIn('other error', text)
        self.assertEqual(resumed.spills, 0)
        self.assertEqual(json.loads((self.out / path).read_text()), full)

    def test_case_read_exposes_failure_before_long_history_and_preserves_all_pages(self):
        source = {'id':'save-state', 'Given':'The transfer draft is open.',
                  'When':'Submit the existing draft.', 'Then':'The draft keeps its chosen destination.'}
        self.tree.nodes['ROOT'].scenarios = [{'id':'TRANSFER', 'steps':[source]}]
        row = {'passed':False, 'verified_source':['observation ' + str(i) + ' detail' * 70 for i in range(60)],
               'steps':[{'title':'earlier action ' + str(i), 'details':'event' * 500} for i in range(24)],
               'failed_operation':{'operation':'toHaveValue', 'target':'Destination', 'group':'save-state Then'},
               'error':'changed', 'url':'http://localhost/transfer', 'aria':'- textbox Destination: West',
               'extra_diagnostic':{'active':'existing transfer'}}
        report = {'passed':0, 'total':1, 'tests':{'TRANSFER saved draft':row},
                  'errors':{'changed':'Expected East, received West'}}
        self.state.digest(report)
        path = self.state.latest_evidence
        original = (self.out / path).read_bytes()
        first = self.state.read_file(path, scenario='TRANSFER')
        self.assertIn('The draft keeps its chosen destination.', first)
        self.assertIn('toHaveValue', first)
        self.assertIn('Expected East, received West', first)
        self.assertLess(first.index('Expected East'), first.index('verified_source'))
        offset, pages = 0, []
        while True:
            page = self.state.read_file(path, scenario='TRANSFER', offset=offset)
            self.assertLessEqual(len(page), 20000)
            lines = page.splitlines()
            if not lines[-1].startswith('Continue this read'):
                pages.extend(lines)
                break
            next_offset = int(lines.pop().split('offset=')[1].rstrip('.'))
            self.assertGreater(next_offset, offset)
            offset = next_offset
            pages.extend(lines)
        viewed = json.loads(''.join(line.partition(': ')[2] for line in pages))
        self.assertEqual(viewed, {'title':'TRANSFER saved draft', **row,
            'original_source_step':{'requirement':'ROOT', **source}, 'group_error_message':'Expected East, received West',
            'original_source_requirement':{'id':'ROOT', 'name':'Fixture', 'description':'Source'}})
        self.assertEqual((self.out / path).read_bytes(), original)

    def test_case_read_labels_representative_error_without_replacing_own_observations(self):
        original = {'passed': 0, 'total': 2, 'tests': {
            'FIRST example': {'passed': False, 'error': 'E'},
            'SECOND example': {'passed': False, 'error': 'E',
                'error_message': 'Independent case diagnostic',
                'steps': [{'error': {'message': 'Second case terminal detail'}}]}},
            'errors': {'E': 'Representative message from the first case'}}
        path = self.state.write_spill(json.dumps(original, indent=2))
        before = (self.out / path).read_bytes()
        text = self.state.read_file(path, scenario='SECOND')
        view = json.loads('\n'.join(line.partition(': ')[2] for line in text.splitlines()))
        self.assertEqual(view['group_error_message'], original['errors']['E'])
        self.assertEqual(view['error_message'], 'Independent case diagnostic')
        self.assertEqual(view['steps'], original['tests']['SECOND example']['steps'])
        self.assertEqual((self.out / path).read_bytes(), before)

    def test_case_read_preserves_requirement_control_ownership_and_paginated_prose(self):
        node = self.tree.nodes['ROOT']
        node.text = ('The "New board" dialog has a "Create" button. '
            'The "Board settings" region has an "Apply" button.\n\n'
            + 'Additional source paragraph.\n' * 2400
            + '原文\u0085must\u2028retain\u2029its separators. The original final clause.')
        node.scenarios = [{'id':'BOARD', 'steps':[
            {'id':'OPEN', 'When':'Open a board.'}, {'id':'SAVE', 'When':'Configure it.'}]}]
        self.tree.nodes['OTHER'] = Requirement('OTHER', 'Unrelated', 'Other private obligation.', None)
        row = {'passed':False, 'failed_operation':{'group':'unknown helper',
            'target':'dialog New board button Apply'}, 'error':'missing'}
        report = {'passed':0, 'total':1, 'tests':{'BOARD creates':row},
            'errors':{'missing':'Button not found.'}}
        self.state.digest(report)
        path = self.state.latest_evidence
        before = (self.out / path).read_bytes()
        offset, pages = 0, []
        while True:
            page = self.state.read_file(path, scenario='BOARD', offset=offset)
            self.assertLessEqual(len(page), 20000)
            if offset == 0:
                self.assertIn('Button not found.', page)
                self.assertIn('New board', page)
                self.assertIn('Board settings', page)
            lines = page.splitlines()
            if not lines[-1].startswith('Continue this read'):
                pages.extend(lines)
                break
            next_offset = int(lines.pop().split('offset=')[1].rstrip('.'))
            self.assertGreater(next_offset, offset)
            offset = next_offset
            pages.extend(lines)
        viewed = json.loads(''.join(line.partition(': ')[2] for line in pages))
        self.assertEqual(viewed['original_source_requirement']['description'], node.text)
        self.assertNotIn('original_source_step', viewed)  # Unknown step does not guess a binding.
        self.assertNotIn('Other private obligation.', str(viewed))
        self.assertEqual(viewed['failed_operation'], row['failed_operation'])
        self.assertEqual((self.out / path).read_bytes(), before)
        row['passed'] = True
        self.state.digest(report)
        self.assertNotIn('original_source_requirement', self.state.read_file(self.state.latest_evidence, scenario='BOARD'))

    def test_collision_digest_keeps_page_evidence_available_by_scenario(self):
        headline = 'Error: Strict-mode hazard. Names: Tags (label matches input and section[aria-label])'
        page = '- region "Tags"\n- textbox "Tags"'
        report = {'passed': 0, 'total': 1, 'errors': {'1': headline + '\n    at fixture.js:10'},
                  'tests': {'CASE check tags': {'passed': False, 'error': '1', 'url': '/edit', 'aria': page}}}
        digest = self.state.digest(report)
        self.assertIn(headline, digest)
        self.assertIn('(url /edit)', digest)
        self.assertNotIn('fixture.js', digest)
        self.assertNotIn(page, digest)
        self.assertIn('textbox', self.state.read_file(self.state.latest_evidence, scenario='CASE'))

    def test_digest_shares_only_identical_locations_and_pages(self):
        page = 'Page details ' * 120
        tests = {name: {'passed': False, 'error': group, 'aria': aria, 'url': url,
            'failed_operation': {'group': 'Save changes', 'operation': 'click', 'target': 'Save'}}
            for name, group, url, aria in [('CASE-1 first', '1', '/draft', page),
                ('CASE-2 second', '1', '/draft', page), ('CASE-3 third', '1', '/archive', page),
                ('CASE-4 fourth', '2', '/draft', page), ('CASE-5 fifth', '3', '/draft', page + ' changed')]}
        digest = self.state.digest({'passed':0, 'total':5, 'tests':tests, 'errors':{}})
        self.assertIn('CASE-1 first, CASE-2 second at: Save changes click Save (url /draft)', digest)
        self.assertIn('CASE-3 third at: Save changes click Save (url /archive)', digest)
        self.assertEqual(digest.count('same as group [1]'), 1)
        self.assertEqual(digest.count('Page at failure:\n'), 2)
        saved = json.loads((self.out / self.state.latest_evidence).read_text())
        self.assertEqual(saved['tests'], tests)

    def test_long_failure_page_keeps_distinct_literal_targets_under_their_observed_roles(self):
        page = ('- heading "Inventory"\n' + '  - listitem "Warehouse product"\n' * 150
                + '- menu "Actions":\n  - button "Schedule"\n  - menuitem "Dispatch"\n')
        targets = ["getByRole('menuitem', { name: 'Schedule', exact: true })",
                   "getByRole('button', { name: 'Dispatch', exact: true }).first()"]
        tests = {str(i): {'passed':False, 'aria':page, 'error':str(i),
                          'failed_operation':{'operation':'Click', 'target':target}}
                 for i, target in enumerate(targets)}
        digest = self.state.digest({'passed':0, 'total':2, 'tests':tests, 'errors':{}})
        self.assertIn('scope):\n- button "Schedule"', digest)
        self.assertIn('scope):\n- menuitem "Dispatch"', digest)
        self.assertEqual(digest.count('same as group ['), 1)
        for target in ("getByRole('button', { name: /Dispatch/ })",
                       "getByRole('button', { name: 'Dispatch' }).getByLabel('Quantity')"):
            tests['0']['failed_operation']['target'] = target
            self.assertNotIn('Same name later', self.state.digest({'tests':{'0':tests['0']}}))

    def test_oversized_failures_deliver_ranked_examples_and_both_complete_reports(self):
        tests, errors = {}, {}
        for i in range(45):
            target = f"getByRole('button', {{ name: 'Ship {i}', exact: true }})"
            errors[str(i)] = 'Could not complete checkout ' + 'variant ' * 70
            for j in range(1 if i else 3):
                tests[f'ORDER-{i}-{j} dispatch'] = {'passed':False, 'error':str(i),
                    'failed_operation':{'operation':'Click', 'target':target},
                    'aria':f'- main:\n  - menuitem "Ship {i}"\n' + '  - listitem "Package"\n' * 100}
        summary = self.state.digest({'passed':0, 'total':len(tests), 'tests':tests, 'errors':errors})
        self.assertLess(len(summary), 3700)
        self.assertIn('3 test(s), e.g. ORDER-0-0', summary)
        self.assertIn('- menuitem "Ship 0"', summary)
        self.assertIn('additional error groups', summary)
        details = summary.split('Full grouped report: ')[1].partition(' ')[0]
        self.assertIn('ORDER-44-0 dispatch', (self.out / details).read_text())
        self.assertIn('ORDER-44-0 dispatch', self.state.read_file(self.state.latest_evidence, scenario='ORDER-44-0'))

    def test_revert_keeps_group_index_when_changed_titles_push_report_over_inline_limit(self):
        names = [f'TASK-{i} '+ 'Dispatch with confirmation ' * 24 for i in range(20)]
        failed = {'exit':1, 'passed':0, 'total':len(names), 'tests':{
            name:{'passed':False, 'error':str(i)} for i, name in enumerate(names)}}
        best = {'exit':0, 'passed':len(names), 'total':len(names), 'tests':{
            name:{'passed':True} for name in names}}
        state = Tools(self.out, self.spec, self.tree, best, lambda:1000)
        self.assertNotIn('Full grouped report:', state.digest(failed))
        state.write_file('frontend/src/pages/A.tsx', 'changed before regression')
        message = agent._inline(state, state._revert(failed))
        self.assertIn('below the best 20', message)
        self.assertIn('Full grouped report:', message)
        self.assertIn('[19] 1 test(s), e.g. TASK-19', message)
        self.assertIn(names[-1], state.read_file(state.latest_evidence, scenario='TASK-19'))

    def test_shared_page_exception_precedes_distinct_downstream_failures(self):
        crash = {'route':'/profile', 'message':'TypeError: item is undefined'}
        failed = {'passed':False, 'url':'http://local/profile', 'pageErrors':[crash, crash]}
        tests = {'password':{**failed, 'error':'1'}, 'mailbox':{**failed, 'error':'2'},
            'other':{**failed, 'url':'http://local/elsewhere'}, 'already passed':{**failed, 'passed':True}}
        digest = self.state.digest({'tests':tests})
        self.assertEqual(digest.count('Uncaught page error on /profile in 2 failing test(s)'), 1)
        self.assertLess(digest.index('TypeError: item is undefined'), digest.index('Failures grouped by error'))
        tests['record'] = {**failed, 'url':'http://local/record/11?view=private',
            'pageErrors':[{**crash, 'route':'/record/11'}, {'route':'/record/11', 'message':'Other exception'}]}
        digest = self.state.digest({'tests':tests})
        self.assertIn('2 paths (e.g. /profile, /record/11) in 3 failing test(s)', digest)
        self.assertEqual(digest.count('TypeError: item is undefined'), 1)
        self.assertIn('Uncaught page error on /record/11 in 1 failing test(s): Other exception', digest)

    def test_src_relative_path_gets_an_app_root_hint(self):
        with self.assertRaisesRegex(ValueError, 'frontend/src/components/Layout.tsx'):
            self.state.read_file('src/components/Layout.tsx')

    def test_rejected_mutation_still_visible_across_distinct_failures(self):
        error = {'method':'POST', 'url':'http://shop/api/reservations?session=private', 'status':400,
            'body':json.dumps({'error':'No units available.', 'detail':'private payload'})}
        failed = {'passed':False, 'url':'http://shop/checkout', 'aria':'- alert: No units available.',
            'apiErrors':[error, error]}
        tests = {'CHECK-1':{**failed, 'error':'1'}, 'CHECK-2':{**failed, 'error':'2'},
            'other origin':{**failed, 'url':'http://elsewhere/checkout'},
            'already passed':{**failed, 'passed':True}, 'recovered':{**failed, 'aria':'Done'},
            'read only':{**failed, 'apiErrors':[{**error, 'method':'GET'}]},
            'non-JSON':{**failed, 'apiErrors':[{**error, 'body':'Bad request'}]}}
        digest = self.state.digest({'tests':tests})
        self.assertIn("POST /api/reservations returned HTTP 400 and the page still displayed 'No units available.' in 2 failing scenarios", digest)
        self.assertLess(digest.index('POST /api/reservations'), digest.index('Failures grouped by error'))
        self.assertNotIn('private', digest)
        self.assertNotIn('returned HTTP', self.state.digest({'tests':{'one':failed}}))

    def test_same_failed_operation_links_rejections_on_distinct_records(self):
        def failed(record):
            error = {'method':'POST', 'url':f'http://shop/api/orders/{record}/submit?secret=omit',
                'status':422, 'body':json.dumps({'error':'Select a variant.', 'detail':'private payload'})}
            return {'passed':False, 'url':f'http://shop/orders/{record}', 'error':'E',
                'aria':'- alert: Select a variant.', 'apiErrors':[error, error],
                'failed_operation':{'operation':'Click', 'target':"getByRole('button', {name:'Confirm'})"}}
        first, second, third = [failed(record) for record in ('alpha', 'beta', 'gamma')]
        def digest(rows):
            return self.state.digest({'tests':rows, 'errors':{'E':'Timed out waiting for the next action'}})
        result = digest({'CASE-A':first, 'CASE-B':second, 'CASE-C':third})
        self.assertEqual(result.count('page still displayed'), 1)
        self.assertIn('POST requests to /api/orders/alpha/submit, /api/orders/beta/submit and 1 other endpoint(s)', result)
        self.assertIn('in 3 failing scenarios', result)
        self.assertNotIn('private', result)
        self.assertNotIn('secret=', result)
        for changed in ({**second, 'error':'OTHER'}, {**second, 'failed_operation':{}},
                {**second, 'failed_operation':{'operation':'Click', 'target':'another control'}},
                {**second, 'failed_operation':{'operation':'Fill', 'target':first['failed_operation']['target']}},
                {**second, 'aria':'Recovered'}, {**second, 'passed':True},
                {**second, 'url':'http://other/orders/beta'}):
            with self.subTest(changed=changed):
                self.assertNotIn('returned HTTP', digest({'CASE-A':first, 'CASE-B':changed}))
        self.assertNotIn('returned HTTP', digest({'CASE-A':first}))
        # Exact-endpoint evidence still groups across distinct downstream failures.
        second['apiErrors'] = first['apiErrors']
        second['error'] = 'OTHER'
        self.assertIn('POST /api/orders/alpha/submit returned HTTP', digest({'CASE-A':first, 'CASE-B':second}))

    def test_separate_failure_groups_do_not_hide_a_shared_exact_endpoint(self):
        rows = {}
        for group, endpoints in (('F1', ('z-shared', 'a', 'b')), ('F2', ('z-shared', 'c', 'd'))):
            for endpoint in endpoints:
                rows[group + '-' + endpoint] = {'passed':False, 'url':'http://app/work', 'error':group,
                    'failed_operation':{'operation':'Click', 'target':'next action'}, 'aria':'- alert: Not ready.',
                    'apiErrors':[{'method':'POST', 'url':'http://app/api/' + endpoint, 'status':409,
                                  'body':'{"error":"Not ready."}'}]}
        result = self.state.digest({'tests':rows})
        self.assertEqual(result.count('page still displayed'), 3)
        self.assertIn('POST /api/z-shared returned HTTP 409', result)
        self.assertIn('Check whether the source expects this rejection', result)

    def test_absolute_path_inside_output_is_accepted(self):
        absolute = f'{self.state.output}/frontend/src/pages/A.tsx'
        self.assertIn('original', self.state.read_file(absolute))
        with self.assertRaises(ValueError):
            self.state.read_file(f'{self.state.output}/../escape.ts')

    def test_exact_edit_and_dispatch(self):
        with self.assertRaises(ValueError):
            self.state.edit_file('frontend/src/pages/A.tsx','original','x')
        text = self.state.dispatch('edit_file',{'path':'frontend/src/pages/A.tsx','old':'original\noriginal','new':'fixed'})
        self.assertIn('written',text)
        self.assertIn('fixed',self.state.search('fixed','*.tsx'))
        self.state.write_file('frontend/src/components/a/Nested.tsx','nested match')
        self.assertIn('nested match',self.state.search('nested','frontend/src/**/*.tsx'))
        self.assertIn('Unknown tool',self.state.dispatch('bash',{}))

    def test_bad_tool_fields_report_the_schema_without_executing_or_echoing_values(self):
        path = 'frontend/src/pages/A.tsx'
        before = (self.out / path).read_bytes()
        checkpoint = self.state.revision, self.state.dirty, self.state.serial
        arguments = {'path': path, 'old_string': 'PRIVATE_OLD', 'new_string': 'PRIVATE_NEW'}
        with patch.object(self.state, 'edit_file', wraps=self.state.edit_file) as edit:
            message = self.state.dispatch('edit_file', arguments)
        edit.assert_not_called()
        for phrase in ('Invalid arguments for edit_file', 'old_string', 'new_string',
                       'Missing required fields', 'old', 'new', 'Required: path, old, new'):
            self.assertIn(phrase, message)
        self.assertNotIn('PRIVATE_OLD', message)
        self.assertNotIn('PRIVATE_NEW', message)
        self.assertEqual(arguments, {'path': path, 'old_string': 'PRIVATE_OLD', 'new_string': 'PRIVATE_NEW'})
        self.assertEqual((self.out / path).read_bytes(), before)
        self.assertEqual((self.state.revision, self.state.dirty, self.state.serial), checkpoint)
        self.assertEqual(self.state.calls['edit_file'], 1)

    def test_tool_field_feedback_is_bounded_and_preserves_internal_errors(self):
        arguments = {('field' + str(i) + 'x' * 500): 'PRIVATE_VALUE' for i in range(100)}
        with patch.object(self.state, 'read_file', wraps=self.state.read_file) as read:
            message = self.state.dispatch('read_file', arguments)
        read.assert_not_called()
        self.assertLess(len(message), 1000)
        self.assertIn('92 more', message)
        self.assertIn('Required: path', message)
        self.assertIn('Optional: offset, limit, scenario', message)
        self.assertNotIn('PRIVATE_VALUE', message)
        with patch.object(self.state, 'read_file', side_effect=TypeError('internal control failure')) as read:
            message = self.state.dispatch('read_file', {'path': 'frontend/src/pages/A.tsx'})
        read.assert_called_once_with(path='frontend/src/pages/A.tsx')
        self.assertIn('TypeError: internal control failure', message)
        self.assertNotIn('Invalid arguments', message)

    def test_tool_field_validation_preserves_optional_values_and_empty_edit(self):
        # This is field binding only: no aliases, type coercion or new type gate.
        arguments = {'pattern': 'x', 'path': None, 'glob': '*.tsx'}
        with patch.object(self.state, 'search', return_value='observed') as search:
            self.assertEqual(self.state.dispatch('search', arguments), 'observed')
        search.assert_called_once_with(**arguments)
        path = 'frontend/src/pages/A.tsx'
        self.assertIn('written', self.state.dispatch('edit_file', {'path': path, 'old': 'original\noriginal', 'new': ''}))
        self.assertEqual((self.out / path).read_text(), '\n')
        with patch.object(self.state, 'check', wraps=self.state.check) as check:
            message = self.state.dispatch('check', {'extra': 'PRIVATE_VALUE'})
        check.assert_not_called()
        self.assertIn('Required: (none)', message)
        self.assertIn('Optional: (none)', message)
        # The automatic hook's private flag is accepted by Python but not advertised to the model.
        with patch.object(self.state, 'run_tests', return_value='automatic suite') as run:
            self.assertEqual(self.state.dispatch('run_tests', {'automatic': True}), 'automatic suite')
        run.assert_called_once_with(automatic=True)

    def test_rejected_edits_return_evidence_without_dirtying_source(self):
        path = 'frontend/src/pages/A.tsx'
        target = self.out / path
        before = target.read_bytes()
        state = (self.state.revision, self.state.dirty, self.state.best)
        message = self.state.dispatch('edit_file', {'path': path, 'old': 'original', 'new': 'changed'})
        self.assertIn('found 2 matches', message)
        self.assertIn('1: original', message)
        self.assertEqual(target.read_bytes(), before)
        self.assertEqual((self.state.revision, self.state.dirty, self.state.best), state)
        message = self.state.dispatch('edit_file', {'path': '.arcgen/e2e/a.spec.ts', 'old': 'original', 'new': 'changed'})
        self.assertIn('hidden', message)
        self.assertNotIn('1: original', message)

    def test_search_survives_bad_regex_and_brace_globs(self):
        (self.out/'frontend/src/pages/A.tsx').write_text('await api(x);\n')
        self.assertIn('A.tsx:1', self.state.search('api(', 'frontend/**/*.{ts,tsx}'))  # unbalanced: literal
        self.assertEqual(self.state.search('api', '*.{css,json}'), '')

    def test_search_accepts_a_directory_without_widening_its_scope(self):
        (self.out/'frontend/src/pages/A.tsx').write_text('directory marker')
        other = self.out/'frontend/src/pages-old/A.tsx'
        other.parent.mkdir()
        other.write_text('directory marker')
        for scope in ['frontend/src/pages', './frontend/src/pages/', str(self.out/'frontend/src/pages')]:
            with self.subTest(scope=scope):
                self.assertEqual(self.state.search('directory marker', path=scope),
                                 'frontend/src/pages/A.tsx:1: directory marker')

    def test_explicit_spill_search_points_into_the_readable_report(self):
        body = 'header\n' + 'x' * 999 + 'needle across boundary\n' + 'y' * 1200 + 'needle here'
        path = self.state.write_spill(body)
        relative = self.state.dispatch('search', {'pattern': 'needle', 'glob': path})
        absolute = str(self.out.resolve() / path)
        self.assertEqual(self.state.dispatch('search', {'pattern': 'needle', 'path': absolute}), relative)
        self.assertIn(f'{path}:2:', relative)
        self.assertEqual(self.state.search('needle', '.arcgen/agent/spill'), relative)
        self.assertIn(f'{path}:5:', relative)
        self.assertIn('needle here', self.state.read_file(absolute, offset=4, limit=1))
        self.assertEqual(self.state.search('needle'), '')
        self.assertNotIn('original', self.state.search('original', '.arcgen/**/*'))
        many = self.state.write_spill('needle\n' * 50)
        result = self.state.dispatch('search', {'pattern': 'needle', 'glob': '.arcgen/agent/spill/*.txt'})
        self.assertTrue(result.startswith(many + ':1:'))
        self.assertIn('No matching lines in 2', self.state.search('absent', '.arcgen/agent/spill/*.txt'))
        self.assertIn('No saved files', self.state.search('needle', '.arcgen/agent/spill/099.txt'))
        self.assertEqual(result.count('needle'), 12)
        self.assertIn('Narrow', result)
        self.assertLess(len(result), 4000)

    def test_report_search_names_the_test_without_changing_its_line(self):
        titles = ('CASE-A rejected update', 'CASE-B quote " and : inside\n title',
                  'CASE-C unicode\u2028paragraph\u2029next\u0085line')
        report = {'passed': 0, 'total': len(titles), 'tests': {title: {'passed': False, 'aria': 'x' * 1200 + 'needle', 'error': 'E'}
            for title in titles}, 'errors': {'E': 'needle after all tests'}}
        content = json.dumps(report, ensure_ascii=False, indent=2)
        path = self.state.write_spill(content)
        search = self.state.search('"passed": false', path)
        for title in titles:
            self.assertIn('[test ' + json.dumps(title) + ']', search)
            evidence = self.state.read_file(path, scenario=title)
            self.assertIn('"passed": false', evidence)
            self.assertIn('needle after all tests', evidence)
        for line in search.splitlines():
            location = int(line.split(':', 2)[1])
            self.assertIn('"passed": false', self.state.read_file(path, offset=location - 1, limit=1))
        matched = self.state.search('needle', path).splitlines()
        self.assertEqual(len(matched), len(titles) + 1)
        self.assertIn('[test ', matched[1])
        self.assertNotIn('[test ', matched[-1])
        self.assertIn('[error group "E"; 3 test(s); example "CASE-A rejected update"]', matched[-1])
        location = int(matched[1].split(':', 2)[1])
        self.assertIn('needle', self.state.read_file(path, offset=location - 1, limit=1))
        self.assertEqual((self.out / path).read_text(), content)

    def test_projected_report_keeps_search_and_scenario_navigation_without_raw_frames(self):
        message = 'Expected: needle\nReceived: actual value'
        report = {**result(0,2), 'errors':{'E':message}}
        for row in report['tests'].values():
            row.update(error='E', steps=[{'title':'STEP Then saved value','error':{
                'message':message,'stack':'hidden frame','snippet':'hidden source'}}])
        before = copy.deepcopy(report)
        self.state.digest(report)
        path = self.state.latest_evidence
        search = self.state.search('needle',path)
        self.assertEqual(len(search.splitlines()),1)
        self.assertIn('[error group "E"; 2 test(s); example "test 0"]', search)
        self.assertNotIn('hidden frame',self.state.read_file(path))
        self.assertNotIn('hidden source',self.state.read_file(path,scenario='test 0'))
        self.assertEqual(self.state.search('hidden source',path),'No matching lines in 1 saved file(s). For one test use read_file(path, scenario=ID).')
        for title in report['tests']:
            view = self.state.read_file(path,scenario=title)
            self.assertIn('Expected: needle',view)
            self.assertIn('Received: actual value',view)
            self.assertIn('"group_error": "E"',view)
        self.assertEqual(report,before)

    def test_lazily_restored_checkpoint_uses_the_same_compact_report_view(self):
        initial = result(8)
        initial['errors'] = {'E':'Distinct original assertion'}
        initial['tests']['test 9'].update(error='E',steps=[{'title':'Then verify',
            'error':{'message':'Distinct original assertion','stack':'hidden stack','snippet':'hidden body'}}])
        state = Tools(self.out,self.spec,self.tree,initial,lambda:1000)
        self.assertIsNone(state.best_evidence)
        state.write_file('frontend/src/pages/A.tsx','bad edit')
        with patch.object(acceptance,'run',return_value=result(4)):
            state.run_tests()
        saved = json.loads((self.out/state.best_evidence).read_text())
        self.assertEqual(saved['tests']['test 9']['steps'][0]['error'],{'group_error':'E'})
        self.assertIn('hidden body',json.dumps(initial))
        self.assertIs(state.best_result,initial)
        self.assertEqual(state.best_score,8)

    def test_report_search_does_not_infer_owners_from_ordinary_json(self):
        for body in ('plain "passed": false', json.dumps({'tests': {'case': {'passed': False}}}),
                json.dumps({'tests': {'case': {'passed': False}}}, indent=2),
                json.dumps({'nested': {'tests': {'case': {'passed': False}}}}, indent=2),
                json.dumps({'tests': ['passed', False]}, indent=2)):
            with self.subTest(body=body):
                path = self.state.write_spill(body)
                self.assertNotIn('[test ', self.state.search('passed', path))

    def test_writes_report_typecheck_while_the_build_is_broken(self):
        self.assertNotIn('Typecheck', self.state.write_file('frontend/src/pages/A.tsx','x'))  # build was fine
        self.state.latest = {**result(), 'build_error':'tsc failed'}
        with patch('arcgen.checks.typecheck', side_effect=[{'frontend/src/pages/A.tsx':['A.tsx:1 TS2554 x']}, {}]):
            self.assertIn('still reports 1 errors:\nA.tsx:1 TS2554', self.state.write_file('frontend/src/pages/A.tsx','y'))
            self.assertIn('clean now: run_tests', self.state.write_file('frontend/src/pages/A.tsx','z'))

    def test_spill_verbatim_and_read_range(self):
        source = '\n'.join(f'line{i}: ' + 'x'*40 for i in range(200))
        clipped = self.state.spill(source)
        self.assertLess(len(clipped),4000)
        self.assertEqual((self.out/'.arcgen/agent/spill/001.txt').read_text(),source)
        self.assertEqual(self.state.read_file('.arcgen/agent/spill/001.txt',15,1),'16: line15: ' + 'x'*40)
        self.state.spill('a'*5000+'b'*5000)
        self.assertEqual(self.state.read_file('.arcgen/agent/spill/002.txt',5,1),'6: '+'b'*1000)

    def test_large_spill_read_keeps_original_offsets_and_returns_a_readable_next_range(self):
        chunks = [str(i).zfill(1000) for i in range(60)]
        path = self.state.write_spill(''.join(chunks))
        text = self.state.dispatch('read_file', {'path': path, 'offset': 4, 'limit': 45})
        self.assertEqual(text.splitlines(), [
            '5: ' + chunks[4], 'Omitted lines 6-48. Read the same path with offset=5, limit=19.',
            '49: ' + chunks[48]])
        resumed = Tools(self.out, self.spec, self.tree, {}, lambda: 1000)
        page = resumed.dispatch('read_file', {'path': path, 'offset': 5, 'limit': 19})
        self.assertEqual(page.splitlines(), [f'{i+1}: {chunks[i]}' for i in range(5,24)])
        self.assertEqual(self.state.spills, 1)
        self.assertEqual(resumed.spills, 0)

    def test_long_source_read_pages_exact_requested_lines_without_a_second_file(self):
        path = 'frontend/src/pages/A.tsx'
        lines = [f'// source {i}: ' + '数据x' * 240 for i in range(100)]
        target = self.out / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('\n'.join(lines) + '\n')
        original = target.read_bytes()
        offset, limit, viewed = 7, 70, []
        while True:
            text = self.state.dispatch('read_file', {'path':path, 'offset':offset, 'limit':limit})
            self.assertLessEqual(len(text), 20000)
            page = text.splitlines()
            if not page[-1].startswith('Continue this read'):
                viewed.extend(page)
                break
            notice = page.pop()
            next_offset, remaining = notice.partition('offset=')[2].rstrip('.').split(', limit=')
            self.assertGreater(int(next_offset), offset)
            self.assertEqual(int(next_offset) + int(remaining), 77)
            offset, limit = int(next_offset), int(remaining)
            viewed.extend(page)
        self.assertEqual(viewed, [f'{i+1}: {lines[i]}' for i in range(7,77)])
        self.assertEqual(self.state.spills, 0)
        self.assertEqual(target.read_bytes(), original)

    def test_oversized_physical_source_line_keeps_lossless_spill_fallback(self):
        path = 'frontend/src/pages/A.tsx'
        target = self.out / path
        target.parent.mkdir(parents=True, exist_ok=True)
        source = 'export const example = "' + 'x' * 21000 + '";'
        target.write_text(source)
        result = self.state.dispatch('read_file', {'path':path})
        self.assertTrue(result.startswith('Full result: .arcgen/agent/spill/'))
        saved = result.split()[2]
        self.assertEqual((self.out / saved).read_text(), '1: ' + source)
        self.assertEqual(target.read_text(), source)

    def test_spill_references_survive_overlapping_tool_instances_and_restart(self):
        other = Tools(self.out, self.spec, self.tree, result(), lambda: 1000)
        saved = {}
        for state, body in [(self.state, 'build evidence'), (other, 'initial checks'),
                (self.state, 'more build evidence'), (other, 'repair evidence'),
                (Tools(self.out, self.spec, self.tree, result(), lambda: 1000), 'resumed evidence')]:
            path = state.write_spill(body)
            self.assertNotIn(path, saved)
            saved[path] = body
        for path, body in saved.items():
            self.assertEqual((self.out / path).read_text(), body)

    def test_dispute_cap_and_gate(self):
        self.state.latest = result(9)
        self.state.latest['tests']['test 9']['failed_operation'] = {'operation':'click', 'target':'link Close'}
        self.state.dispute_test('test 9','REQ-1 explicitly requires a button; this generated test instead demands a link.')
        self.assertFalse(self.state.passed())
        self.assertEqual(self.state.completion_reason(), 'disputes_remaining')
        self.assertEqual(self.state.latest['passed'], 9)
        with self.assertRaises(ValueError):
            self.state.dispute_test('test 8','x'*60)
        self.state.latest = result(10)
        self.assertTrue(self.state.passed(), 'an old dispute cannot downgrade an actually passing suite')
        self.state.latest = result(8)
        self.assertEqual(self.state.completion_reason(), '', 'non-disputed failures still require repair')
        self.state.dirty = True
        self.assertFalse(self.state.passed())

    def run_loop(self, responses, test_runner=None):
        with patch.object(llm,'_complete',side_effect=responses), \
                patch.object(acceptance,'run',side_effect=test_runner or (lambda *a,**kw:result())):
            return agent.run(self.out,self.spec,self.tree,result(),{},lambda:1000)

    def test_stall_and_best_restore_deletes_new_files(self):
        page = 'frontend/src/pages/A.tsx'
        def runner(*args,**kw):
            return result(5 if (self.out/page).read_text() == 'better' else 0)
        response = [turn('write_file',path=page,content='better'),turn('run_tests'),
            turn('write_file',path=page,content='worse'),
            turn('write_file',path='frontend/src/components/a/Extra.tsx',content='bad'),
            *[turn('run_tests', fresh=True) for _ in range(3)]]
        report = self.run_loop(response,runner)
        self.assertEqual(report['reason'],'stalled')
        self.assertEqual((report['restored'], report['reverts']), (False, 1))  # reverted when the run fell 5 -> 0
        self.assertEqual(report['after'],5)
        self.assertEqual((self.out/page).read_text(),'better')
        self.assertFalse((self.out/'frontend/src/components/a/Extra.tsx').exists())

    def test_missing_required_route_keeps_stalled_repair_open_until_it_is_written(self):
        path = 'backend/src/routes/a.ts'
        (self.out / path).unlink()
        def runner(*args, **kwargs):
            return result(10 if (self.out / path).is_file() else 0)
        script = [turn('run_tests', fresh=True) for _ in range(3)] + [
            turn('write_file', path=path, content='export function register(app, db) {}\n')]
        report = self.run_loop(script, runner)
        self.assertEqual((report['reason'], report['steps'], report['after']), ('passed', 4, 10))
        self.assertTrue((self.out / path).is_file())

    def test_pending_delivery_gain_resumes_repair_after_prior_stalls(self):
        route, page = 'backend/src/routes/a.ts', 'frontend/src/pages/A.tsx'
        (self.out / route).unlink()
        measured = []
        def runner(*args, **kwargs):
            score = (10 if (self.out / page).read_text() == 'complete' else 8) if (self.out / route).is_file() else 0
            measured.append(score)
            return result(score)
        script = [turn('run_tests', fresh=True) for _ in range(3)] + [
            turn('write_file', path=route, content='export function register(app, db) {}\n'),
            turn('write_file', path=page, content='complete'), turn('run_tests')]
        histories, replies = [], iter(script)
        def respond(messages, *args, **kwargs):
            histories.append(copy.deepcopy(messages))
            return next(replies)
        with patch.object(llm, '_complete', side_effect=respond), \
                patch.object(acceptance, 'run', side_effect=runner):
            report = agent.run(self.out, self.spec, self.tree, result(), {}, lambda: 1000)
        self.assertEqual((report['reason'], report['steps'], report['after']), ('passed', 6, 10))
        self.assertEqual(measured, [0, 0, 0, 8, 10])
        messages = histories[4]
        self.assertTrue(any('Full check before deciding' in str(m.get('content')) and
                            'passed 8 of 10' in str(m.get('content')) for m in messages))

    def test_stall_recheck_does_not_repeat_infrastructure_failure_without_new_edit(self):
        self._stall_infrastructure_retry(raised=False)

    def test_stall_recheck_does_not_abort_on_raised_runner_error(self):
        self._stall_infrastructure_retry(raised=True)

    def _stall_infrastructure_retry(self, raised):
        route, page = 'backend/src/routes/a.ts', 'frontend/src/pages/A.tsx'
        (self.out / route).unlink()
        observed = []
        calls = 0
        def runner(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 4:
                if raised:
                    raise OSError('worker could not start')
                return {**result(), 'runner_error': 'worker interrupted', 'exit': 124}
            return result(10 if (self.out / page).read_text() == 'complete' else
                          8 if (self.out / route).is_file() else 0)
        script = iter([*[turn('run_tests', fresh=True) for _ in range(3)],
            *[turn('read_file', path=page, offset=i) for i in range(8)],
            turn('write_file', path=route, content='export function register(app, db) {}\n'),
            turn('read_file', path=route), turn('run_tests'),
            turn('write_file', path=page, content='complete'), turn('run_tests')])
        def response(*args, **kwargs):
            observed.append(calls)
            return next(script)
        with patch.object(llm, '_complete', side_effect=response), \
                patch.object(acceptance, 'run', side_effect=runner):
            report = agent.run(self.out, self.spec, self.tree, result(), {}, lambda: 1000)
        self.assertEqual((report['reason'], report['after']), ('passed', 10))
        self.assertEqual(observed[12:14], [4, 4])
        self.assertEqual(calls, 6)

    def test_current_stall_is_rechecked_after_later_edit_in_same_turn(self):
        page = 'frontend/src/pages/A.tsx'
        batch = turn('run_tests', fresh=True).message.model_dump()
        edit = turn('write_file', path=page, content='complete').message.model_dump()['tool_calls'][0]
        edit['id'] = 'call-2'
        batch['tool_calls'].append(edit)
        script = [turn('run_tests', fresh=True), turn('run_tests', fresh=True),
                  SimpleNamespace(message=SimpleNamespace(model_dump=lambda **kw: copy.deepcopy(batch)))]
        observed = []
        def runner(*args, **kwargs):
            score = 10 if (self.out / page).read_text() == 'complete' else 0
            observed.append(score)
            return result(score)
        report = self.run_loop(script, runner)
        self.assertEqual((report['reason'], report['steps'], report['after']), ('passed', 3, 10))
        self.assertEqual(observed, [0, 0, 0, 10])

    def test_boundary_check_preserves_fatal_runtime_integrity_errors(self):
        route = 'backend/src/routes/a.ts'
        (self.out / route).unlink()
        script = [turn('run_tests', fresh=True) for _ in range(3)] + [
            turn('write_file', path=route, content='export function register(app, db) {}\n')]
        with patch.object(llm, '_complete', side_effect=script), \
                patch.object(acceptance, 'run', side_effect=[result(), result(), result(),
                    repair_runtime.IntegrityError('historical runtime changed')]) as runner:
            with self.assertRaises(repair_runtime.IntegrityError):
                agent.run(self.out, self.spec, self.tree, result(), {}, lambda: 1000)
        self.assertEqual(runner.call_count, 4)
        self.assertFalse((self.out / '.arcgen/agent.json').exists())

    def test_terminal_failed_review_is_not_immediately_retried_on_same_revision(self):
        page = 'frontend/src/pages/A.tsx'
        original = (self.out / page).read_bytes()
        def respond(messages, label, *args, **kwargs):
            step = int(label.split(':')[1])
            return turn('run_tests', grep='selected') if step == 60 else turn('read_file', path=page, offset=step)
        with patch.object(llm, '_complete', side_effect=respond), \
                patch.object(acceptance, 'run', side_effect=[result(), OSError('worker unavailable')]) as runner:
            report = agent.run(self.out, self.spec, self.tree, result(), {}, lambda: 1000)
        self.assertEqual((report['reason'], report['steps']), ('step_limit', 60))
        self.assertEqual(runner.call_count, 2)
        self.assertEqual(report['self_test']['final']['status'], 'unverified')
        self.assertIsNone(report['after'])
        self.assertEqual((self.out / page).read_bytes(), original)

    def test_full_suite_reuse_requires_a_completed_run_at_the_current_revision(self):
        known = {**result(4), 'exit': 1}
        state = Tools(self.out, self.spec, self.tree, known, lambda: 1000)
        broken = {**result(9), 'exit': 124, 'runner_error': 'interrupted'}
        incomplete = Tools(self.out, self.spec, self.tree, broken, lambda: 1000)
        with patch.object(acceptance, 'run', return_value=known):
            incomplete.run_tests()
            self.assertEqual(incomplete.best_score, known['passed'])
        with patch.object(acceptance, 'run', side_effect=[known, known, known, broken, known, known]) as runner:
            self.assertIn('Reused full suite', state.run_tests())  # initial acceptance is a full run
            state.write_file('frontend/src/pages/A.tsx', 'updated')
            state.run_tests()
            self.assertEqual(runner.call_count, 1)
            state.write_file('frontend/src/pages/A.tsx', 'updated')  # identical write preserves the evidence
            previous = (state.serial, state.stalled, list(state.history), state.full_evidence)
            self.assertIn('Reused full suite', state.run_tests())
            self.assertEqual(previous, (state.serial, state.stalled, state.history, state.full_evidence))
            state.run_tests('selected')
            state.run_tests()  # selected evidence never substitutes for this full run
            state.run_tests(fresh=True)
            state.run_tests()  # retries the runner failure despite no edit
            state.restore()
            state.run_tests()  # test the restored files
            self.assertEqual((runner.call_count, state.reused_suites), (6, 2))

    def test_subset_cannot_claim_full_pass_or_save_snapshot(self):
        with patch.object(acceptance,'run',return_value=result(10)):
            self.state.run_tests('selected')
        self.assertEqual(self.state.best_score,0)

    def test_tied_checkpoint_prefers_a_working_shared_entry(self):
        blocked = {**result(10), 'entry_problems': ['Main navigation does not expose Join']}
        blocked['tests']['test 0']['verified_source'] = ['alternate link']
        good = {**result(10), 'entry_problems': []}
        state = Tools(self.out, self.spec, self.tree, blocked, lambda: 1000)
        self.assertFalse(state.passed())
        path = 'frontend/src/pages/A.tsx'
        with patch.object(acceptance, 'run', side_effect=[good, blocked]):
            state.write_file(path, 'working entry')
            self.assertIn('Kept the improved checkpoint', state.run_tests())
            self.assertTrue(state.passed())
            state.write_file(path, 'missing entry')
            self.assertIn('entry checks regressed', state.run_tests())
            self.assertEqual((self.out / path).read_text(), 'working entry')

    def test_diagnostic_subset_runs_never_count_as_a_stall(self):
        # Keep f822c58ef754 stopped as "stalled" after three subset runs with most of its budget left.
        with patch.object(acceptance,'run',return_value=result(1)):
            for _ in range(5):
                self.state.run_tests('SCN-REQ-3')
        self.assertEqual(self.state.stalled,0)
        with patch.object(acceptance,'run',return_value=result(0)):
            for _ in range(3):
                self.state.run_tests(fresh=True)
        self.assertEqual(self.state.stalled,3)
        self.assertFalse(self.state.passed())

    def test_automatic_runs_and_unwritten_starters_never_end_the_repair_as_stalled(self):
        # Full 12306 2644969590b7: three auto tests at 32/140, a few files apart on a slow endpoint, ended the repair
        # as "stalled" with 0.75 CNY spent while pages were still being written.
        with patch.object(acceptance, 'run', return_value=result(0)):
            for _ in range(4):
                self.state.run_tests(automatic=True, fresh=True)
        self.assertEqual(self.state.stalled, 0)
        with patch.object(acceptance, 'run', return_value=result(4)):
            self.state.run_tests(automatic=True, fresh=True)
        self.assertEqual(self.state.best_score, 4)  # an automatic run still sets the best version
        with patch.object(Tools, 'placeholders', return_value=['frontend/src/App.tsx']):
            report = self.run_loop([turn('run_tests')] * 3 + [turn('write_file', path='frontend/src/pages/A.tsx',
                content='x'), turn('finish', summary='done')] * 2)
        self.assertNotEqual(report['reason'], 'stalled')

    def test_build_failures_are_no_stall_and_parse_errors_show_at_write(self):
        # Lite prestashop f6b133755d03: one JSX slip cost a full run and a third of the stall allowance.
        with patch.object(acceptance,'run',return_value={'passed':0,'tests':{},'build_error':'vite failed'}):
            for _ in range(3):
                self.state.run_tests(fresh=True)
        self.assertEqual(self.state.stalled,0)
        with patch('arcgen.checks.syntax',return_value='Unexpected closing "div" tag'):
            note = self.state.write_file('frontend/src/pages/A.tsx','<section></div>')
        self.assertIn('does not parse',note)
        self.assertIn('closing "div"',note)

    def test_runner_failures_neither_stall_nor_replace_best_and_repair_can_continue(self):
        page = 'frontend/src/pages/A.tsx'
        self.state.best_score = 5
        self.state.stalled = 1
        failed = {**result(9), 'runner_error': 'runner interrupted'}
        with patch.object(acceptance, 'run', return_value=failed):
            for _ in range(3):
                self.state.run_tests(fresh=True)
        self.assertEqual(self.state.stalled, 1)
        self.assertEqual(self.state.best_score, 5)
        self.assertFalse(self.state.passed())
        reports = iter([failed] * 3 + [result(10)])
        report = self.run_loop([turn('run_tests', fresh=True)] * 4, lambda *a, **kw: next(reports))
        self.assertEqual(report['reason'], 'passed')
        self.assertEqual(report['after'], 10)
        self.assertEqual((self.out / page).read_text(), 'original\noriginal\n')

    def test_unbuildable_final_edit_restores_even_with_zero_initial_passes(self):
        page='frontend/src/pages/A.tsx'
        def runner(*a,**kw):
            return {'passed':0,'tests':{},'build_error':'broken'} if (self.out/page).read_text()=='broken' else result()
        report=self.run_loop([turn('write_file',path=page,content='broken'),turn('finish',summary='blocked')],runner)
        self.assertTrue(report['restored'])
        self.assertEqual((self.out/page).read_text(),'original\noriginal\n')

    def test_tools_unsupported_fallback_and_deadline(self):
        report = self.run_loop(llm.ToolsUnsupported('tools rejected'))
        self.assertEqual(report['reason'],'tools_unsupported')
        with patch.object(llm,'_complete') as model:
            report=agent.run(self.out,self.spec,self.tree,result(),{},lambda:0)
        model.assert_not_called()
        self.assertEqual(report['reason'],'deadline')

    def test_first_transport_failure_uses_one_direct_recovery_then_restores_thinking(self):
        for failure in (llm.CapacityError, llm.StreamInterrupted):
            with self.subTest(failure=failure.__name__):
                replies = iter([failure('reply interrupted', partial='unfinished tool arguments'),
                    turn('read_file', path='frontend/src/pages/A.tsx'), turn('run_tests', fresh=True)])
                modes = []
                def model(*args, **kwargs):
                    modes.append(kwargs['thinking'])
                    reply = next(replies)
                    if isinstance(reply, Exception):
                        raise reply
                    return reply
                with patch.object(llm, 'provider_wait') as wait:
                    report = self.run_loop(model, lambda *a, **kw: result(10))
                self.assertEqual(report['reason'], 'passed')
                self.assertEqual(modes, [True, False, True])
                wait.assert_not_called()
                self.assertEqual((self.out / 'frontend/src/pages/A.tsx').read_text(), 'original\noriginal\n')

    def test_context_overflow_compacts_then_continues_and_length_stops_are_bounded(self):
        large = turn('read_file', path='frontend/src/pages/A.tsx')
        dump = large.message.model_dump
        large.message.model_dump = lambda **kw: {**dump(), 'reasoning_content': 'old reasoning ' * 2000}
        report = self.run_loop([large, large, llm.ContextOverflow('context length exceeded'),
            turn('finish', summary='Remaining behavior needs investigation'), turn('finish', summary='Still blocked')])
        self.assertEqual(report['reason'], 'finished')
        self.assertEqual(report['hooks']['failures_remain'], 1)  # an early finish with failures continues once
        self.assertEqual(report['context_recoveries'], 1)
        self.assertEqual(report['compactions'], 1)
        truncated = SimpleNamespace(finish_reason='length', message=SimpleNamespace(
            model_dump=lambda **kw: {'role': 'assistant', 'reasoning_content': 'unfinished'}))
        report = self.run_loop([truncated] * 4)
        self.assertEqual(report['reason'], 'output_limit')
        self.assertEqual(report['truncation_recoveries'], 3)

    def test_a_reply_without_tool_calls_is_nudged_twice(self):
        words = SimpleNamespace(message=SimpleNamespace(model_dump=lambda **kw: {'role':'assistant', 'content':'I would fix Layout.'}))
        seen = []
        def model(messages, *a, **kw):
            seen.append(copy.deepcopy(messages))
            return words if len(seen) < 3 else turn('finish', summary='blocked')
        report = self.run_loop(model)
        self.assertEqual(report['steps'], 4)  # two nudges, then failures_remain asks once more after finish
        self.assertEqual((report['hooks']['describe_without_acting'], report['hooks']['failures_remain']), (2, 1))
        self.assertTrue(any('No tool was called' in str(m.get('content')) for m in seen[1]))
        self.assertEqual(self.run_loop(lambda *a, **kw: words)['reason'], 'model_finished')

    def test_first_message_lists_editable_files_but_no_tests(self):
        seen = []
        def model(messages, *a, **kw):
            seen.append(messages[1]['content'])
            raise llm.ToolsUnsupported('stop')
        self.run_loop(model)
        listing = seen[0].split('Editable files (paths from the app root):\n')[1].split('\nMissing required files')[0]
        self.assertEqual(listing.splitlines(), ['backend/src/routes/a.ts', 'backend/src/routes/b.ts',
            'frontend/src/pages/A.tsx', 'frontend/src/pages/B.tsx'])

    def test_edits_without_a_test_run_get_an_automatic_full_run(self):
        runs = []
        def tests(*args, **kwargs):
            runs.append(kwargs.get('grep') if 'grep' in kwargs else args[3] if len(args) > 3 else None)
            return result(passed=3)
        steps = iter([turn('write_file', path='frontend/src/pages/A.tsx', content=f'v{i}') for i in range(12)]
                     + [turn('finish', summary='done')])
        report = self.run_loop(lambda *a, **kw: next(steps), tests)
        self.assertEqual(len(runs), 2)  # automatic after 10 edit steps, then the final run of the last edits
        self.assertEqual(report['history'][0]['passed'], 3)

    def test_budget_and_step_limit(self):
        def expensive(*a,**kw):
            llm.USAGE.add(SimpleNamespace(prompt_tokens=400000,completion_tokens=0),1)
            return turn('read_file',path='frontend/src/pages/A.tsx')
        self.assertEqual(self.run_loop(expensive)['reason'],'budget')
        llm.USAGE = llm.Usage()
        report = self.run_loop(lambda _, label, *a, **kw: turn('read_file', path='frontend/src/pages/A.tsx',
            offset=int(label.split(':')[1])))
        self.assertEqual(report['reason'],'step_limit')
        self.assertEqual(report['steps'],60)  # 30 + 3 per scenario

    def test_repeated_reads_stop_and_test_the_pending_edit(self):
        path = 'frontend/src/pages/A.tsx'
        replies = [turn('write_file', path=path, content='fixed one flow')] + [turn('read_file', path=path)] * 5
        report = self.run_loop(replies, lambda *a, **kw: result(1))
        self.assertEqual((report['reason'], report['steps'], report['after']), ('repeated_observation', 6, 1))
        self.assertEqual(len(report['history']), 1)

    def test_repair_allowance_accounts_for_missing_coverage_and_prior_spend(self):
        self.assertEqual(agent.build_budget(140), 7)
        for initial, prior, expected in [(result(138, 138), 0, .74), (result(100, 140), 5, 3.40),
                (result(100, 140), 8, 3.40), ({**result(139, 140), 'runner_error': 'timeout'}, 0, 4.90)]:
            allowance, target = agent.repair_budget(140, {**initial, 'exit':int(initial['passed'] < initial['total'])}, prior)
            self.assertAlmostEqual(allowance, expected)
            self.assertAlmostEqual(target, 6.50)
        self.assertAlmostEqual(agent.repair_budget(1, result(0, 1), 8)[0], .035)

    def test_task_size_budgets_and_over_target_repair(self):
        for size, target, build, reserve in [(1, .16, .055, .035), (12, .60, .44, .136),
                (33, 1.44, 1.175, .304), (35, 1.52, 1.245, .32), (64, 3.46, 3.20, .60)]:
            with self.subTest(size=size):
                self.assertAlmostEqual(agent.build_budget(size), build)
                budget, goal = agent.repair_budget(size, {}, prior_cny=20)
                self.assertAlmostEqual(budget, reserve)
                self.assertAlmostEqual(goal, target)
        for getter in (agent.build_budget, lambda n: agent.repair_budget(n, {}, 0)[0],
                lambda n: agent.repair_budget(n, {}, 0)[1], lambda n: agent.repair_budget(n, {}, 20)[0]):
            values = [getter(n) for n in range(160)]
            self.assertEqual(values, sorted(values))

    def test_large_repair_reserve_uses_executed_failures(self):
        def allowance(size, report):
            return agent.repair_budget(size, report, prior_cny=20)[0]

        initial = {**result(57, 100), 'exit':1}
        self.assertAlmostEqual(allowance(100, initial), 3.50)
        partial = {**result(72, 85), 'exit':1, 'scenario_coverage':{'listed':85, 'required':100}}
        self.assertAlmostEqual(allowance(100, partial), .60 + .07 * 13)
        self.assertAlmostEqual(allowance(100, {**result(85, 85), 'exit':0}), .60)
        for broken in ({'runner_error':'incomplete'}, {'server_error':'offline'},
                       {'build_error':'typecheck'}, {'total':101}, {'exit':None}):
            self.assertAlmostEqual(allowance(100, {**initial, **broken}), .60)
        for size in (33, 35, 40):
            self.assertEqual(allowance(size, {**result(1, size), 'exit':1}), allowance(size, {}))
        self.assertLess(allowance(50, {**result(40, 50), 'exit':1}), .60 + .07 * 10)

    def test_large_repair_continues_past_prior_spend_and_stops_on_verified_pass(self):
        self.tree.nodes['ROOT'].scenarios = [{'id':str(i), 'steps':[]} for i in range(100)]
        page = 'frontend/src/pages/A.tsx'
        def respond(messages, label, *args, **kwargs):
            if label == 'agent:1':
                llm.USAGE.add(SimpleNamespace(prompt_tokens=350000, completion_tokens=0), 1)
                return turn('read_file', path=page)
            if label == 'agent:2':
                return turn('write_file', path=page, content='fixed')
            return turn('run_tests')
        def verify(*args, **kwargs):
            self.assertEqual((self.out / page).read_text(), 'fixed')
            return {**result(100, 100), 'exit':0}
        with patch.object(llm, '_complete', side_effect=respond), patch.object(acceptance, 'run', side_effect=verify):
            report = agent.run(self.out, self.spec, self.tree, {**result(57, 100), 'exit':1},
                               {}, lambda:1000, prior_cny=5)
        self.assertEqual((report['reason'], report['after'], report['steps']), ('passed', 100, 3))
        self.assertGreater(report['estimated_cny'], .60)
        self.assertAlmostEqual(report['budget_cny'], 3.50)

    def test_prerequisite_leads_require_observed_failures_at_both_ends(self):
        nodes = {r: Requirement(r, r, '', 'ROOT', scenarios=[{'id':r+'-1'}]) for r in ('ENTRY','EDIT','OPEN','EXIT')}
        self.state.tree.nodes.update(nodes)
        nodes['EDIT'].dependencies = ['ENTRY', 'ENTRY', 'MISSING', 'EXIT']
        nodes['OPEN'].dependencies = ['ENTRY']
        full = {'tests': {r+'-1 scenario': {'passed':r=='EXIT'} for r in nodes}}
        hint = self.state.digest(full)
        self.assertIn('ENTRY (ENTRY-1) is a declared prerequisite of requirements with 2 failing scenario(s)', hint)
        self.assertNotIn('EXIT (EXIT-1)', hint)

    def test_only_recent_full_suite_gains_extend_repair(self):
        page = 'frontend/src/pages/A.tsx'
        for gain_steps, end in [({5}, 60), ({60}, 85), ({60, 85, 110}, 110)]:
            with self.subTest(gain_steps=gain_steps):
                (self.out / page).write_text('original')
                def respond(messages, label, *args, **kwargs):
                    step = int(label.split(':')[1])
                    if step in (61, 86) and step - 1 in gain_steps:
                        expected = sum(gain <= step - 1 for gain in gain_steps)
                        self.assertTrue(any('Full check before deciding' in str(m.get('content')) and
                            f'passed {expected} of 10' in str(m.get('content')) for m in messages))
                    if step in gain_steps:
                        return turn('write_file', path=page, content=f'gain {step}')
                    if step == 6 and 5 in gain_steps:
                        return turn('run_tests')
                    return turn('read_file', path=page, offset=step)
                scores = iter(range(1, len(gain_steps) + 1))
                with patch('arcgen.hook_rules.AUTO_TEST_STEPS', 200):
                    report = self.run_loop(respond, lambda *a, **kw: result(next(scores)))
                self.assertEqual((report['steps'], report['reason']), (end, 'step_limit'))
                self.assertEqual(report['after'], len(gain_steps))
                self.assertEqual(report['step_extensions'], (end - 60) // 25)

    def test_reasoning_preserved_then_removed_after_rejection(self):
        histories = []
        def model(messages,*a,**kw):
            histories.append(copy.deepcopy(messages))
            if len(histories) == 2:
                raise llm.ReasoningRejected('reasoning_content rejected')
            return turn('run_tests')
        self.run_loop(model)
        self.assertIn('reasoning_content', next(m for m in histories[1] if m['role'] == 'assistant'))
        self.assertNotIn('reasoning_content', next(m for m in histories[2] if m['role'] == 'assistant'))
        self.assertTrue(all('reasoning_content' not in m for m in histories[-1]))

    def test_assistant_turn_without_reasoning_keeps_an_empty_field(self):
        histories = []
        def model(messages,*a,**kw):
            histories.append(copy.deepcopy(messages))
            reply = turn('run_tests')
            dump = reply.message.model_dump
            reply.message.model_dump = lambda **kw: {k: v for k, v in dump().items() if k != 'reasoning_content'}
            return reply
        self.run_loop(model)
        self.assertEqual(next(m for m in histories[1] if m['role'] == 'assistant')['reasoning_content'], '')

    def test_repair_resource_snapshots_use_net_request_window_and_preserve_prefix(self):
        now, offline, histories = [1000.0], [0.0], []
        def remaining():
            return 600 - (now[0] - 1000) + offline[0]
        def respond(messages, *args, **kwargs):
            histories.append(copy.deepcopy(messages))
            if len(histories) == 1:
                now[0] += 140
                offline[0] += 100
                return turn('read_file', path='frontend/src/pages/A.tsx')
            now[0] += 20
            return turn('run_tests', fresh=True)
        with patch.object(agent.time, 'monotonic', side_effect=lambda: now[0]), \
                patch.object(llm.network, 'seconds', side_effect=lambda: offline[0]), \
                patch.object(llm, '_complete', side_effect=respond), \
                patch.object(acceptance, 'run', return_value=result()):
            report = agent.run(self.out, self.spec, self.tree, result(), {}, remaining)
        self.assertEqual(report['reason'], 'stalled')
        snapshots = [json.loads(history[-1]['content'].split(': ', 1)[1]) for history in histories]
        self.assertEqual([s['request_window_seconds'] for s in snapshots], [540, 500, 480, 460])
        self.assertNotIn('previous_request_active_seconds', snapshots[0])
        self.assertEqual([s['previous_request_active_seconds'] for s in snapshots[1:]], [40, 20, 20])
        self.assertTrue(all(s['estimated_budget_remaining_cny'] == report['budget_cny'] for s in snapshots))
        for previous, current in zip(histories, histories[1:]):
            self.assertEqual(current[:len(previous)], previous)
        self.assertNotIn('sdk', json.dumps(snapshots).lower())

    def test_repair_resource_snapshot_clamps_exhausted_limits_without_inventing_calls(self):
        note = agent._repair_resource_note(-1, -.0001, 0)
        self.assertEqual(json.loads(note.split(': ', 1)[1]), {
            'request_window_seconds': 0, 'estimated_budget_remaining_cny': 0,
            'previous_request_active_seconds': 0})

    def test_repair_resource_snapshot_accounts_for_failed_request_before_retry(self):
        now, histories = [1000.0], []
        def respond(messages, *args, **kwargs):
            histories.append(copy.deepcopy(messages))
            if len(histories) == 1:
                now[0] += 30
                raise llm.CapacityError('response interrupted')
            return turn('run_tests', fresh=True)
        with patch.object(agent.time, 'monotonic', side_effect=lambda: now[0]), \
                patch.object(llm.network, 'seconds', return_value=0), \
                patch.object(llm, '_complete', side_effect=respond), \
                patch.object(acceptance, 'run', return_value=result(10)):
            report = agent.run(self.out, self.spec, self.tree, result(), {}, lambda: 600 - (now[0] - 1000))
        self.assertEqual((report['reason'], report['steps']), ('passed', 2))
        status = json.loads(histories[1][-1]['content'].split(': ', 1)[1])
        self.assertEqual((status['request_window_seconds'], status['previous_request_active_seconds']), (510, 30))
        self.assertTrue(any('did not arrive' in str(m.get('content')) for m in histories[1]))

    def test_initial_pass_needs_no_model(self):
        with patch.object(llm,'_complete') as model:
            report = agent.run(self.out,self.spec,self.tree,result(10),{},lambda:1000)
        model.assert_not_called()
        self.assertEqual(report['reason'],'passed')

    def test_passing_suite_cannot_complete_with_a_missing_required_route(self):
        path = 'backend/src/routes/a.ts'
        (self.out / path).unlink()
        initial = result(10)
        state = Tools(self.out, self.spec, self.tree, initial, lambda:1000)
        self.assertIn(path, state.placeholders())
        self.assertEqual(state.test_evidence()['final']['passed'], 10)
        self.assertEqual(state.completion_reason(), '')
        with patch.object(llm, '_complete', side_effect=[
                turn('write_file', path=path, content='export function register(app, db) {}\n'),
                turn('run_tests')]) as model, patch.object(acceptance, 'run', return_value=initial):
            report = agent.run(self.out, self.spec, self.tree, initial, {}, lambda:1000)
        self.assertEqual(model.call_count, 2)
        self.assertEqual((report['reason'], report['after']), ('passed', 10))
        self.assertTrue((self.out / path).is_file())

    def test_deadline_keeps_missing_delivery_separate_from_real_test_passes(self):
        path = 'backend/src/routes/a.ts'
        (self.out / path).unlink()
        with patch.object(llm, '_complete') as model:
            report = agent.run(self.out, self.spec, self.tree, result(10), {}, lambda:0)
        model.assert_not_called()
        self.assertEqual(report['reason'], 'deadline')
        self.assertEqual(report['self_test']['final']['passed'], 10)
        self.assertEqual(report['unfinished_files'], [path])

    def test_repeated_finish_reports_incomplete_delivery_without_changing_score(self):
        path = 'backend/src/routes/a.ts'
        (self.out / path).unlink()
        seen = []
        def respond(messages, *args, **kwargs):
            seen.append(copy.deepcopy(messages))
            return turn('finish', summary='No further changes')
        with patch.object(llm, '_complete', side_effect=respond), patch.object(acceptance, 'run') as tests:
            report = agent.run(self.out, self.spec, self.tree, result(10), {}, lambda:1000)
        self.assertEqual(report['reason'], 'delivery_incomplete')
        self.assertEqual(report['after'], 10)
        self.assertEqual(report['unfinished_files'], [path])
        self.assertEqual(report['hooks']['placeholders_left'], 3)
        self.assertIn(path, seen[0][1]['content'].split('Missing required files')[1])
        tests.assert_not_called()

    def test_complete_listed_suite_reports_missing_source_scenarios(self):
        coverage = {'required':12, 'listed':10, 'unlisted':['S-11','S-12']}
        initial = {**result(10), 'scenario_coverage':coverage}
        with patch.object(llm, '_complete') as model:
            report = agent.run(self.out, self.spec, self.tree, initial, {}, lambda: 1000)
        model.assert_not_called()
        self.assertEqual(report['reason'], 'coverage_incomplete')
        self.assertEqual(report['scenario_coverage'], coverage)

    def test_unavailable_entry_records_uncertainty_without_spending_model_turns(self):
        initial = {**result(10), 'entry_unavailable': 'Browser unavailable'}
        with patch.object(llm, '_complete') as model:
            report = agent.run(self.out, self.spec, self.tree, initial, {}, lambda: 1000)
        model.assert_not_called()
        self.assertEqual((report['reason'], report['after']), ('entry_unverified', 10))
        self.assertEqual(report['entry_unavailable'], initial['entry_unavailable'])

    def test_final_tie_restores_verified_entry_but_preserves_a_higher_full_score(self):
        path = 'frontend/src/pages/A.tsx'
        initial = {**result(8), 'entry_problems': []}
        for passed in [8, 9]:
            with self.subTest(passed=passed):
                (self.out / path).write_text('verified')
                candidate = {**result(passed), 'entry_unavailable': 'Browser timeout'}
                candidate['tests']['test 0']['verified_source'] = ['another observation']
                replies = [turn('write_file', path=path, content='changed'), turn('run_tests'),
                    llm.ToolsUnsupported('end scripted run')]
                with patch.object(llm, '_complete', side_effect=replies), \
                        patch.object(acceptance, 'run', side_effect=[candidate, initial]) as runner:
                    report = agent.run(self.out, self.spec, self.tree, initial, {}, lambda: 1000)
                tied = passed == 8
                self.assertEqual(report['restored'], tied)
                self.assertEqual(report['after'], passed)
                self.assertEqual((self.out / path).read_text(), 'verified' if tied else 'changed')
                self.assertEqual(runner.call_count, 2 if tied else 1)


class PruningTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        self.state = Tools(self.out, scaffold.EMPTY_SPEC,
            Tree('ROOT', {'ROOT': Requirement('ROOT', 'Fixture', '', None)}), result(), lambda: 1000)

    def test_rejected_checkpoint_creates_no_archive_or_consumes_a_name(self):
        messages = [{'role': 'system', 'content': 'rules'}, {'role': 'user', 'content': 'requirements'}]
        messages.extend({'role': 'assistant', 'content': 'small'} for _ in range(7))
        before = copy.deepcopy(messages)
        phase = ('repair instructions', messages[2])
        self.state.phase_context = phase
        with patch.object(self.state, 'context_snapshot', return_value='x' * 2000):
            for _ in range(2):
                self.assertFalse(agent.prune(messages, self.state))
                self.assertEqual(messages, before)
                self.assertIs(self.state.phase_context, phase)
                self.assertEqual((self.state.compactions, self.state.spills), (0, 0))
                self.assertFalse((self.out / '.arcgen/agent/spill').exists())

    def test_spill_admission_checks_the_actual_name_after_collisions(self):
        directory = self.out / '.arcgen/agent/spill'
        directory.mkdir(parents=True)
        previous = directory / '999.txt'
        previous.write_text('immutable evidence')
        self.state.spills = 998
        seen = []

        def fits(path):
            seen.append(path)
            return len(path) == len('.arcgen/agent/spill/999.txt')

        self.assertIsNone(self.state.write_spill('new evidence', accept=fits))
        self.assertEqual(seen, ['.arcgen/agent/spill/999.txt', '.arcgen/agent/spill/1000.txt'])
        self.assertEqual(self.state.spills, 998)
        self.assertEqual(previous.read_text(), 'immutable evidence')
        self.assertEqual(list(directory.iterdir()), [previous])
        self.assertEqual(self.state.write_spill('accepted'), '.arcgen/agent/spill/1000.txt')
        self.assertEqual(previous.read_text(), 'immutable evidence')
        self.assertEqual((directory / '1000.txt').read_text(), 'accepted')

    def test_archive_creation_failure_preserves_active_history_and_phase(self):
        messages = [{'role': 'system', 'content': 'rules'}, {'role': 'user', 'content': 'requirements'}]
        messages.extend({'role': 'assistant', 'content': 'large' * 2000} for _ in range(7))
        before = copy.deepcopy(messages)
        phase = ('repair instructions', messages[2])
        self.state.phase_context = phase
        with patch.object(Path, 'open', side_effect=OSError('unavailable storage')):
            with self.assertRaisesRegex(OSError, 'unavailable storage'):
                agent.prune(messages, self.state)
        self.assertEqual(messages, before)
        self.assertIs(self.state.phase_context, phase)
        self.assertEqual((self.state.compactions, self.state.spills), (0, 0))

    def test_warm_handoff_keeps_only_cheap_history_and_excludes_the_unsent_last_reply(self):
        for old, recent, last, horizon, compact in [
                (1800, 2600, 1, 200, False), (1800, 2600, 1, 0, True),
                (1600, 1, 18000, 200, True), (17000, 28000, 1, 200, True)]:
            with self.subTest(old=old, recent=recent, last=last, horizon=horizon):
                history = [{'role':'system','content':'rules'}, {'role':'user','content':'requirements'}]
                for size in [old, *([recent] * 5), last]:
                    history.append({'role':'assistant','content':'a' * size})
                before = copy.deepcopy(history)
                self.assertEqual(agent.prune(history, self.state, warm_horizon=horizon), compact)
                if not compact:
                    self.assertEqual(history, before)

    def test_parallel_work_duration_does_not_override_stage_wall_time(self):
        with TemporaryDirectory() as directory, patch.object(pipeline.time,'monotonic',side_effect=[100,101,101,101]):
            report=pipeline.Report(Path(directory))
            report.stage('acceptance_generation',seconds=50,listed=3)
        self.assertEqual(report.data['stages']['acceptance_generation']['seconds'],1)
        self.assertEqual(report.data['stages']['acceptance_generation']['work_seconds'],50)

    def test_keeps_prefix_and_last_six_turns(self):
        messages = [{'role':'system','content':'fixed'},{'role':'user','content':'fixed'}]
        for i in range(30):
            messages += [turn('write_file',path='x',content='a\nb\nc').message.model_dump(),
                {'role':'tool','tool_call_id':'call-1','content':'huge output'}]
        before = copy.deepcopy(messages)
        self.assertTrue(agent.prune(messages, self.state))
        self.assertEqual(messages[:2],before[:2])
        self.assertEqual(messages[-12:],before[-12:])
        self.assertEqual(len(messages), 15)
        self.assertIn('Earlier exchanges were compacted', messages[2]['content'])
        self.assertEqual(json.loads((self.out / '.arcgen/agent/spill/001.txt').read_text()), before[2:-12])

    def test_old_reasoning_and_edit_bodies_are_archived_and_working_notes_survive(self):
        messages = [{'role':'system','content':'fixed'},{'role':'user','content':'fixed'}]
        for i in range(10):
            messages += [{**calls(('edit_file', {'path':'x', 'old':'a\nb', 'new':'c'})).message.model_dump(),
                'reasoning_content':'long thoughts' * 500}, {'role':'tool','tool_call_id':'call-0','content':'ok'}]
        self.state.remember('The header reads the count from the shared API; fix the writer next.')
        self.assertTrue(agent.prune(messages, self.state))
        archive = json.loads((self.out / '.arcgen/agent/spill/001.txt').read_text())
        self.assertEqual(json.loads(archive[0]['tool_calls'][0]['function']['arguments'])['old'], 'a\nb')
        self.assertEqual(archive[0]['reasoning_content'], 'long thoughts' * 500)
        self.assertIn('fix the writer next', messages[2]['content'])
        self.assertEqual(messages[-2]['reasoning_content'], 'long thoughts' * 500)
        resumed = Tools(self.out, scaffold.EMPTY_SPEC, self.state.tree, result(), lambda: 1000)
        self.assertEqual(resumed.notes, self.state.notes)
        with self.assertRaises(ValueError):
            resumed.remember('x' * 8001)
        self.assertEqual(resumed.notes, self.state.notes)

    def test_checkpoint_keeps_full_suite_evidence_separate_from_diagnostics(self):
        full, subset = result(3), result(1, 1)
        with patch.object(acceptance, 'run', side_effect=[full, subset]):
            self.state.run_tests(fresh=True)
            self.state.run_tests('selected')
        snapshot = json.loads(self.state.context_snapshot())
        self.assertEqual(snapshot['latest_full_suite'], {'passed': 3, 'total': 10})
        self.assertEqual(snapshot['best_full_suite'], {'passed': 3, 'total': 10})
        self.assertTrue(snapshot['diagnostic_subset_since_full_suite'])
        self.assertNotEqual(snapshot['full_suite_evidence'], snapshot['latest_diagnostic_evidence'])
        self.assertEqual(json.loads((self.out / snapshot['full_suite_evidence']).read_text()), full)

    def test_new_compilation_clears_old_notes_but_keeps_archived_evidence(self):
        self.state.remember('A decision from an earlier application.')
        archived = self.state.write_spill('Earlier evidence')
        def compile_app(requirements_dir, output, report):
            fresh = Tools(output, scaffold.EMPTY_SPEC, self.state.tree, result(), lambda: 1000)
            self.assertEqual(fresh.notes, '')
            self.assertEqual((output / archived).read_text(), 'Earlier evidence')
        with patch.object(pipeline, '_run', side_effect=compile_app), patch.object(pipeline.log, 'configure'):
            pipeline.run(Path('unused'), self.out)


def calls(*pairs):
    """One assistant turn with several tool calls, as a fake _complete result."""
    value = {'role':'assistant', 'reasoning_content':'', 'tool_calls':[
        {'id':f'call-{i}', 'type':'function', 'function':{'name':name, 'arguments':json.dumps(args)}}
        for i, (name, args) in enumerate(pairs)]}
    return SimpleNamespace(message=SimpleNamespace(model_dump=lambda **kw:copy.deepcopy(value)))


class SingleAgentBuildTest(unittest.TestCase):
    """One session writes every module file, then the same session repairs (single-agent mode)."""
    def setUp(self):
        from scripts.dry_scaffold import SAMPLE_SPEC
        from arcgen import requirements, spec as specs
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        self.spec = copy.deepcopy(SAMPLE_SPEC)
        self.tree = requirements.load(Path(__file__).resolve().parents[1] / 'input')
        specs.validate(self.spec, self.tree)
        scaffold.write(self.out, self.spec)
        self.targets = sorted({p for m in self.spec['modules'] for p in specs.module_files(m, self.spec)})
        patcher = patch.object(llm, 'USAGE', llm.Usage())
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_foreground_context_uses_final_attempt_while_charging_all_attempts(self):
        for building in (True, False):
            replies = iter([calls(*[('write_file', {'path': path, 'content': 'implemented'})
                for path in self.targets]), calls(('finish', {'summary': 'built'}))] if building else
                [turn('remember', notes='keep source'), turn('remember', notes='continue')])
            def model(*args, **kwargs):
                reply = next(replies, None)
                if reply is None:
                    raise llm.ToolsUnsupported('End of the offline script')
                for _ in range(2):
                    llm.USAGE.add(SimpleNamespace(prompt_tokens=70000, completion_tokens=1,
                        prompt_cache_hit_tokens=65000), 0)
                kwargs['completed_usage'].update(prompt_tokens=70000, cached_prompt_tokens=65000)
                return reply
            with self.subTest(building=building), patch.object(llm, '_complete', side_effect=model), \
                    patch.object(agent, 'BUILD_PRUNE_TOKENS', 120000), \
                    patch.object(agent.config, 'ASSUME_PREFIX_CACHE', True), \
                    patch.object(agent, 'prune', wraps=agent.prune) as prune:
                report = (agent.build(self.out, self.spec, self.tree, {}, lambda: 10000) if building else
                    agent.run(self.out, self.spec, self.tree, result(), {}, lambda: 10000))
            prune.assert_not_called()
            self.assertEqual(report['usage']['prompt_tokens'], 280000)
            self.assertEqual(report['usage']['cached_prompt_tokens'], 260000)
            self.assertEqual(report['assumed_cached_tokens'], 0)
            self.assertAlmostEqual(report['estimated_cny'], agent.cost(report['usage']))
            if building:
                self.assertEqual(report['reason'], 'finished')
                self.assertTrue(report['warm_build_prefix'])
            else:
                self.assertEqual(report['reason'], 'tools_unsupported')

    def test_prune_attempt_cooldown_and_prefix_invalidation_survive_interruption(self):
        for building in (True, False):
            for allow_prune in (True, False):
                step, attempts = 0, []
                def model(*args, **kwargs):
                    nonlocal step
                    step += 1
                    if step == 22:
                        raise llm.CapacityError('offline disconnect')
                    if step == 24:
                        raise llm.ToolsUnsupported('End of the offline script')
                    llm.USAGE.add(SimpleNamespace(prompt_tokens=150, completion_tokens=1), 0)
                    kwargs['completed_usage'].update(prompt_tokens=150, cached_prompt_tokens=None)
                    return turn('remember', notes=f'{step}: ' + 'source decisions ' * 400)
                original = agent.prune
                def prune(*args, **kwargs):
                    changed = original(*args, **kwargs) if allow_prune else False
                    attempts.append((step + 1, changed))
                    return changed
                with self.subTest(building=building, allow_prune=allow_prune), \
                        patch.object(llm, '_complete', side_effect=model), \
                        patch.object(agent.config, 'ASSUME_PREFIX_CACHE', True), \
                        patch.object(agent, 'BUILD_PRUNE_TOKENS', 100), \
                        patch.object(agent, 'REPAIR_PRUNE_TOKENS', 100), \
                        patch.object(agent, 'prune', side_effect=prune):
                    report = (agent.build(self.out, self.spec, self.tree, {}, lambda: 10000) if building else
                        agent.run(self.out, self.spec, self.tree, result(), {}, lambda: 10000))
                self.assertEqual(report['reason'], 'tools_unsupported')
                self.assertEqual(attempts, [(2, False), (22, allow_prune)])
                self.assertEqual(report['compactions'], int(allow_prune))
                self.assertEqual(report['assumed_cached_tokens'], (20 if allow_prune else 21) * 150)
                self.assertEqual(report['usage']['prompt_tokens'], 22 * 150)

    def test_reasoning_history_change_stays_invalidated_after_failed_fallback(self):
        for building in (True, False):
            step = 0
            def model(messages, *args, **kwargs):
                nonlocal step
                step += 1
                if step == 2:
                    self.assertTrue(any(m.get('reasoning_content') for m in messages))
                    raise llm.ReasoningRejected('offline provider rejection')
                if step == 3:
                    self.assertFalse(any('reasoning_content' in m for m in messages))
                    raise llm.CapacityError('offline disconnect after fallback')
                if step >= 4:
                    self.assertFalse(any('reasoning_content' in m for m in messages))
                if step == 6:
                    raise llm.ToolsUnsupported('End of the offline script')
                llm.USAGE.add(SimpleNamespace(prompt_tokens=150, completion_tokens=1), 0)
                kwargs['completed_usage'].update(prompt_tokens=150, cached_prompt_tokens=None)
                return turn('remember', notes=f'{step}: continue from source')
            with self.subTest(building=building), patch.object(llm, '_complete', side_effect=model), \
                    patch.object(agent.config, 'ASSUME_PREFIX_CACHE', True):
                report = (agent.build(self.out, self.spec, self.tree, {}, lambda: 10000) if building else
                    agent.run(self.out, self.spec, self.tree, result(), {}, lambda: 10000))
            self.assertEqual(report['reason'], 'tools_unsupported')
            self.assertEqual(report['usage']['prompt_tokens'], 450)
            self.assertEqual(report['assumed_cached_tokens'], 150)
            if building:
                self.assertFalse(report['keep_reasoning'])

    def test_writes_every_file_then_the_repair_loop_continues_the_session(self):
        body = 'export default function Page() { return <form><input /></form>; }\n'
        writes = [('write_file', {'path':path, 'content':body}) for path in self.targets]
        script = [calls(*writes[:2]), calls(('run_tests', {})), calls(*writes[2:]),
            calls(('check', {})), calls(('finish', {'summary':'done'}))]
        with patch.object(llm, '_complete', side_effect=script), patch.object(acceptance, 'run') as tests, \
                patch.object(Tools, 'check', return_value={'evidence': 'build finding ' * 1000}):
            session = agent.build(self.out, self.spec, self.tree, {}, lambda: 10000)
        tests.assert_not_called()  # tests run after the build, not during it
        self.assertEqual((session['reason'], session['placeholders'], session['files']), ('finished', [], len(self.targets)))
        self.assertTrue(session['messages'][0]['content'].startswith('You are the only engineer'))
        from arcgen import files, requirements
        self.assertNotIn(files.FORMAT, session['messages'][0]['content'])
        self.assertIn(json.dumps(self.spec), session['messages'][0]['content'])  # all UI/URL ownership retained
        self.assertIn(requirements.render(self.tree), session['messages'][1]['content'])
        self.assertEqual(session['prompt_chars'], sum(len(m['content']) for m in session['messages'][:2]))
        page = next(path for path in self.targets if path.endswith('.tsx'))
        # This fixture has no parser installed; the real Vite fallback is covered in test_form_writes.
        self.assertEqual((self.out / page).read_text(), body)
        evidence = {p: p.read_text() for p in (self.out / '.arcgen/agent/spill').glob('*.txt')}
        self.assertTrue(evidence)
        with patch.object(llm, '_complete', return_value=calls(('finish', {'summary':'nothing left'}))):
            agent.run(self.out, self.spec, self.tree, result(0, 2), {}, lambda: 10000, session)
        self.assertTrue(any('The build phase is over' in str(m['content']) for m in session['messages'] if m['role'] == 'user'))
        self.assertTrue(session['messages'][0]['content'].startswith('You are the only engineer'))
        self.assertEqual({p: p.read_text() for p in evidence}, evidence)

    def test_finish_with_placeholders_names_them_and_stops_before_the_reserve(self):
        script = [calls(('finish', {'summary':'early'})), calls(('finish', {'summary':'early again'}))]
        with patch.object(llm, '_complete', side_effect=script + [calls(('finish', {'summary':'x'}))] * 3):
            session = agent.build(self.out, self.spec, self.tree, {}, lambda: 10000)
        nudge = next(m['content'] for m in session['messages'][2:] if m['role'] == 'user')
        self.assertIn('still placeholders', nudge)
        self.assertIn(self.targets[0], nudge)
        self.assertEqual(len(session['placeholders']), len(self.targets))
        self.assertEqual(session['placeholders'][0], 'frontend/src/components/Layout.tsx')  # build order
        with patch.object(llm, '_complete') as model:
            stopped = agent.build(self.out, self.spec, self.tree, {}, lambda: agent.BUILD_RESERVE_SECONDS - 1)
        model.assert_not_called()
        self.assertEqual(stopped['reason'], 'deadline')

    def test_a_cut_off_turn_asks_for_smaller_work_and_later_ones_wait_instead_of_ending_the_build(self):
        # Full ctrip 05c0ee79bd76: one turn cut off twice at ~640 s ended the build with 13 stub modules; full 12306
        # 2644969590b7: three cut-offs in a row on a 1.5-5 tok/s endpoint ended it with App.tsx unwritten.
        cut = llm.CapacityError('build:3: proxy capacity/timeout: stream interrupted')
        writes = [calls(('write_file', {'path': path, 'content': 'implemented'})) for path in self.targets]
        script = [writes[0], cut, cut, cut] + writes[1:] + [calls(('finish', {'summary': 'built'}))]
        with patch.object(llm, '_complete', side_effect=script) as model, \
                patch('arcgen.llm.time.sleep') as sleep:
            session = agent.build(self.out, self.spec, self.tree, {}, lambda: 10000)
        self.assertEqual((session['reason'], session['placeholders']), ('finished', []))
        self.assertEqual(session['cut_off_recoveries'], 3)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [30, 60])
        nudges = [m['content'] for m in session['messages'] if m['role'] == 'user' and 'did not arrive' in m['content']]
        self.assertEqual(len(nudges), 1)  # one request for smaller work per run of cut-offs
        self.assertIn('exactly one file per turn', nudges[0])
        self.assertTrue(all(c.kwargs['slow_retries'] == 0 for c in model.call_args_list))  # no slow retries inside a call
        self.assertEqual([c.kwargs['thinking'] for c in model.call_args_list[:6]], [True, True, False, False, False, True])
        with patch.object(llm, '_complete', side_effect=[cut] * 8), patch('arcgen.llm.time.sleep'):
            stopped = agent.build(self.out, self.spec, self.tree, {}, lambda: 10000)
        self.assertEqual((stopped['reason'], stopped['cut_off_recoveries']), ('model_error', 6))

    def test_unfinished_build_continues_in_place_when_competing_writers_finish(self):
        writers = Future()
        cut = llm.StreamInterrupted('stream ended without a finish reason')
        writes = [calls(('write_file', {'path': path, 'content': 'implemented'})) for path in self.targets]
        script = iter([writes[0], *([cut] * 7), *writes[1:], calls(('finish', {'summary': 'done'}))])
        def model(*args, **kwargs):
            llm.USAGE.add(SimpleNamespace(prompt_tokens=100, completion_tokens=10), 1)
            item = next(script)
            if isinstance(item, Exception):
                raise item
            return item
        def finish_writing(futures, timeout):
            self.assertEqual(futures, [writers])
            self.assertEqual(timeout, 10000 - agent.BUILD_RESERVE_SECONDS)
            self.assertEqual((self.out / self.targets[0]).read_text().strip(), 'implemented')
            if waiting.call_count == 1:
                paused.return_value = timeout  # The wall-clock wait expired while the network was down.
                return set(), {writers}
            writers.set_result(None)
            return {writers}, set()
        with patch.object(llm, '_complete', side_effect=model) as client, patch.object(llm, 'provider_wait'), \
                patch.object(llm.network, 'seconds', return_value=0) as paused, \
                patch.object(agent, 'wait', side_effect=finish_writing) as waiting:
            session = agent.build(self.out, self.spec, self.tree, {}, lambda: 10000, writers)
        self.assertEqual(waiting.call_count, 2)
        self.assertTrue(session['probed_after_writers'])
        self.assertEqual((session['reason'], session['placeholders']), ('finished', []))
        self.assertEqual(session['usage']['prompt_tokens'], 100 * session['steps'])
        self.assertFalse(client.call_args_list[8].kwargs['thinking'])
        self.assertTrue(client.call_args_list[9].kwargs['thinking'])

    def test_post_writer_retry_is_bounded_and_keeps_the_repair_reserve(self):
        cut = llm.CapacityError('stream interrupted')
        for case, failures, calls_made, waited, probed, reason in [
            ('already done', cut, 7, False, False, 'model_error'),
            ('still down', cut, 8, True, True, 'model_error'),
            ('no time', cut, 7, True, False, 'deadline'),
            ('permanent error', llm.ModelError('invalid credentials'), 1, False, False, 'model_error'),
        ]:
            with self.subTest(case=case):
                writers = Future()
                if case == 'already done':
                    writers.set_result(None)
                def drained(futures, timeout):
                    if case == 'no time':
                        return set(), {writers}
                    writers.set_result(None)
                    return {writers}, set()
                with patch.object(llm, '_complete', side_effect=failures) as model, patch.object(llm, 'provider_wait'), \
                        patch.object(agent, 'wait', side_effect=drained) as waiting:
                    session = agent.build(self.out, self.spec, self.tree, {}, lambda: 10000, writers)
                self.assertEqual((model.call_count, waiting.called, session['probed_after_writers'], session['reason']),
                    (calls_made, waited, probed, reason))

    def test_retry_delay_cannot_consume_the_build_reserve(self):
        writers = Future()
        remaining = lambda: agent.BUILD_RESERVE_SECONDS + 25
        with patch.object(llm, '_complete', side_effect=llm.CapacityError('cut off')) as model, \
                patch.object(llm, 'provider_wait') as sleep, patch.object(agent, 'wait') as drain:
            session = agent.build(self.out, self.spec, self.tree, {}, remaining, writers)
        self.assertEqual((session['reason'], session['steps'], session['cut_off_recoveries']), ('deadline', 2, 1))
        sleep.assert_not_called()
        drain.assert_not_called()
        self.assertTrue(all(0 < call.kwargs['timeout']() <= 25 for call in model.call_args_list))

    def test_repair_request_and_reasoning_fallback_respect_the_final_reserve(self):
        available = agent.REPAIR_RESERVE_SECONDS + .5
        def reject(*args, **kwargs):
            nonlocal available
            request_window.check()
            self.assertEqual(kwargs['timeout'](), .5)
            available = agent.REPAIR_RESERVE_SECONDS
            raise llm.ReasoningRejected('provider rejected prior reasoning')

        with patch.object(llm, '_complete', side_effect=reject) as model:
            report = agent.run(self.out, self.spec, self.tree, result(0, 2), {}, lambda: available)
        self.assertEqual(model.call_count, 2)  # The second client entry rejects before admission.
        self.assertEqual(report['reason'], 'deadline')

    def test_closed_admission_stops_build_and_repair_without_cutoff_recovery(self):
        for building in (True, False):
            with self.subTest(building=building), \
                    patch.object(llm, '_complete', side_effect=request_window.Closed), \
                    patch.object(agent.TurnRunner, 'recover_cut_off') as recover:
                stopped = (agent.build(self.out, self.spec, self.tree, {}, lambda: 10000) if building else
                    agent.run(self.out, self.spec, self.tree, result(0, 2), {}, lambda: 10000))
                self.assertEqual(stopped['reason'], 'deadline')
                if building:
                    self.assertEqual(stopped['cut_off_recoveries'], 0)
                recover.assert_not_called()

    def test_build_counts_assumed_cache_and_recovers_a_truncated_turn(self):
        truncated = SimpleNamespace(finish_reason='length', message=SimpleNamespace(
            model_dump=lambda **kw: {'role': 'assistant', 'reasoning_content': 'unfinished'}))
        responses = iter([truncated] + [calls(('write_file', {'path': path, 'content': 'implemented'}))
            for path in self.targets] + [calls(('finish', {'summary': 'built'}))])
        def model(*args, **kwargs):
            llm.USAGE.add(SimpleNamespace(prompt_tokens=100000, completion_tokens=0), 1)
            kwargs['completed_usage'].update(prompt_tokens=100000, cached_prompt_tokens=None)
            return next(responses)
        with patch.object(agent.config, 'ASSUME_PREFIX_CACHE', True), patch.object(llm, '_complete', side_effect=model):
            session = agent.build(self.out, self.spec, self.tree, {}, lambda: 10000)
        self.assertEqual(session['reason'], 'finished')
        self.assertEqual(session['placeholders'], [])
        self.assertEqual(session['truncation_recoveries'], 1)
        self.assertEqual(session['assumed_cached_tokens'], (session['steps'] - 1) * 100000)
        self.assertFalse(session['warm_build_prefix'])
        self.assertLess(session['estimated_cny'], session['budget_cny'])

    def test_build_estimates_only_unreported_cache_and_preserves_reported_usage(self):
        for cached, expected in ((None, 1000), (0, 0), (500, 0)):
            responses = iter([calls(*[('write_file', {'path': path, 'content': 'implemented'})
                for path in self.targets]), calls(('finish', {'summary': 'built'}))])
            def model(*args, **kwargs):
                llm.USAGE.add(SimpleNamespace(prompt_tokens=1000, completion_tokens=0,
                    prompt_cache_hit_tokens=cached), 1, label='build:fixture')
                kwargs['completed_usage'].update(prompt_tokens=1000, cached_prompt_tokens=cached)
                return next(responses)
            with self.subTest(cached=cached), patch.object(agent.config, 'ASSUME_PREFIX_CACHE', True), \
                    patch.object(llm, '_complete', side_effect=model):
                session = agent.build(self.out, self.spec, self.tree, {}, lambda: 10000)
            self.assertEqual((session['reason'], session['steps']), ('finished', 2))
            self.assertEqual(session['assumed_cached_tokens'], expected)
            self.assertEqual(session['usage']['cached_prompt_tokens'], 2 * (cached or 0))

    def test_file_reads_stay_inline(self):
        state = Tools(self.out, self.spec, self.tree, result(), lambda: 1000)
        path = self.targets[0]
        (self.out / path).write_text('const value = 1;\n' * 400)
        self.assertNotIn('spill', state.dispatch('read_file', {'path':path}))
