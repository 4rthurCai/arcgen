"""Early feedback is bounded source evidence, never a repair checkpoint or a new task oracle."""

from concurrent.futures import Future
import copy
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from arcgen import acceptance, agent, build_probe, config, free_scaffold, hook_rules, llm, scaffold
from arcgen.agent_tools import Tools
from arcgen.hooks import Context, Hook
from arcgen.requirements import Requirement, Tree


def tree():
    return Tree('R', {'R': Requirement('R', 'Create records',
        '"Create"(role=button) opens "Workspace"(role=grid). '
        'The Name textbox is required only in the named-creation flow.', None,
        scenarios=[{'id': sid, 'steps': []} for sid in ('CREATE', 'REQUIRED', 'PREFILLED')])})


def outcome():
    return {'exit': 1, 'passed': 1, 'total': 2, '_app_origin': 'http://127.0.0.1:34123', 'tests': {
        'CREATE hidden author title': {'passed': False, 'error': '1', 'url': 'http://127.0.0.1:34123/new?token=QUERY',
            'failed_operation': {'operation': 'toBeVisible', 'target': 'getByRole("grid", {name: "Workspace", exact: true})'},
            'aria': '- button "Create"\n- alert: Name is required',
            'apiErrors': [{'url': 'http://127.0.0.1:34123/api/create?token=QUERY', 'method': 'POST', 'status': 400,
                           'body': 'PRIVATE BODY'}]},
        'REQUIRED checks rejection': {'passed': True}}, 'errors': {'1': 'PRIVATE CODEFRAME'}}


def finished(value):
    future = Future()
    future.set_result(value)
    return future


class BuildProbeTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.output = Path(temp.name).resolve()
        self.tree = tree()
        self.generated = {'listed': 3, 'scenarios': 3}
        self.future = finished(self.generated)
        self.capture = Mock(return_value={'status': 'not_requested'})
        self.state = SimpleNamespace(output=self.output, tree=self.tree, revision=4, placeholders=lambda: [])
        self.memory = {'browsed_at': 4}
        guard = patch.object(llm, '_complete', side_effect=AssertionError('No paid call'))
        guard.start()
        self.addCleanup(guard.stop)

    def test_selection_is_source_ordered_and_refuses_inconsistent_coverage(self):
        self.assertEqual(build_probe.selection(self.tree, self.generated), ['CREATE', 'REQUIRED'])
        self.assertEqual(build_probe.selection(self.tree, dict(self.generated, listed=2, unlisted=['CREATE'])),
                         ['REQUIRED', 'PREFILLED'])
        for data in ({}, dict(self.generated, listed=2), dict(self.generated, unlisted=['UNKNOWN']),
                     dict(self.generated, listed=1, unlisted=['CREATE', 'CREATE']),
                     dict(self.generated, unlisted='CREATE')):
            self.assertEqual(build_probe.selection(self.tree, data), [])

    def test_waits_for_current_browse_finished_writers_starters_and_budget_without_waiting(self):
        probe = build_probe.Probe(Future(), self.capture)
        with patch.object(acceptance, 'probe') as run:
            self.assertIsNone(probe.maybe_run(self.state, self.memory, 10, lambda: 300))
            probe.future = self.future
            for memory, seconds, placeholders in (({}, 300, []), ({'browsed_at': 3}, 300, []),
                                                  (self.memory, 119, []), (self.memory, 300, ['starter'])):
                self.state.placeholders = lambda: placeholders
                self.assertIsNone(probe.maybe_run(self.state, memory, 10, lambda: seconds))
            run.assert_not_called()
            self.capture.assert_not_called()
        self.assertEqual(probe.report['status'], 'not_attempted')

    def test_shell_invalidates_browser_build_evidence_even_without_source_changes(self):
        context = Context(self.state, 'build')
        hook_rules.track_build(context, 'browse', {}, 'Fresh database; steps run until the first failure:\nFAIL')
        self.assertEqual(context.memory['browsed_at'], self.state.revision)
        hook_rules.track_build(context, 'shell', {'command': 'npm run build'}, 'exit 0\n')
        self.assertNotIn('browsed_at', context.memory)
        self.assertEqual(context.memory['built_at'], self.state.revision)

    def test_confirmed_root_build_can_probe_without_a_browse_call(self):
        context = Context(self.state, 'build')
        self.state._shell_built_revision = self.state.revision
        hook_rules.track_build(context, 'shell', {'command': 'npm run build'}, 'exit 0\n')
        probe = build_probe.Probe(self.future, self.capture)
        with patch.object(acceptance, 'probe', return_value=outcome()) as run:
            note = probe.maybe_run(self.state, context.memory, 10, lambda: 300)
        self.assertIn('Early source-scenario diagnostic', note or '')
        run.assert_called_once_with(self.output, self.tree, ['CREATE', 'REQUIRED'], timeout=60)
        self.assertNotIn('browsed_at', context.memory)

    def test_root_readiness_expires_on_shell_source_revision_or_failed_browse(self):
        for invalidator in ('shell', 'revision', 'browse'):
            with self.subTest(invalidator=invalidator):
                context = Context(self.state, 'build')
                self.state._shell_built_revision = self.state.revision
                hook_rules.track_build(context, 'shell', {'command': 'npm run build'}, 'exit 0\n')
                if invalidator == 'revision':
                    self.state.revision += 1
                else:
                    hook_rules.track_build(context, invalidator, {'command': 'ls'}, 'exit 0\n' if invalidator == 'shell' else 'Build failed')
                probe = build_probe.Probe(self.future, self.capture)
                with patch.object(acceptance, 'probe') as run:
                    self.assertIsNone(probe.maybe_run(self.state, context.memory, 11, lambda: 300))
                    run.assert_not_called()
        context = Context(self.state, 'build')
        hook_rules.track_build(context, 'browse', {}, 'Fresh database; steps run until the first failure:\nFAIL')
        hook_rules.track_build(context, 'browse', {}, 'Build failed')
        self.assertNotIn('browsed_at', context.memory)

    def test_root_build_result_without_stable_source_evidence_is_not_ready(self):
        for stamp in (None, self.state.revision - 1):
            self.state._shell_built_revision = stamp
            context = Context(self.state, 'build')
            hook_rules.track_build(context, 'shell', {'command': 'npm run build'}, 'exit 0\n')
            with patch.object(acceptance, 'probe') as run:
                probe = build_probe.Probe(self.future, self.capture)
                self.assertIsNone(probe.maybe_run(self.state, context.memory, 10, lambda: 300))
                run.assert_not_called()

    def test_prelisting_and_execution_share_deadline_and_failed_listing_is_removed(self):
        acceptance.setup(self.output)
        acceptance.suite(self.output)['flow.spec.ts'] = 'TEST SOURCE'
        elapsed = [0.0]
        listing_seconds = [61]
        def listing(output, extra, target, env=None, timeout=None):
            self.assertLessEqual(timeout, 10)
            target.write_text(json.dumps({'suites': [{'specs': [
                {'title': 'CREATE default', 'tests': [{}]}, {'title': 'REQUIRED rejects', 'tests': [{}]}]}]}))
            elapsed[0] += listing_seconds[0]
            return 0, ''
        try:
            with patch.object(acceptance, 'command', side_effect=listing), \
                    patch.object(acceptance.time, 'monotonic', side_effect=lambda: elapsed[0]), \
                    patch.object(acceptance, '_execute') as execute:
                result = acceptance.probe(self.output, self.tree, ['CREATE', 'REQUIRED'])
            execute.assert_not_called()
            self.assertIn('deadline', result['runner_error'])
            self.assertFalse(list((self.output / '.arcgen/e2e').glob('*')))
            self.assertFalse(list((self.output / '.arcgen').glob('acceptance-build-probe*.json')))
            elapsed[0], listing_seconds[0] = 0, 0
            def start(timeout):
                elapsed[0] = 61
                return True
            with patch.object(acceptance, 'command', side_effect=listing), \
                    patch.object(acceptance.time, 'monotonic', side_effect=lambda: elapsed[0]), \
                    patch.object(acceptance.checks, 'Server') as server, patch.object(acceptance, '_report') as execute:
                server.return_value.__enter__.return_value = SimpleNamespace(start=start, url='http://127.0.0.1:34123')
                result = acceptance.probe(self.output, self.tree, ['CREATE', 'REQUIRED'])
            execute.assert_not_called()
            self.assertIn('deadline', result['runner_error'])
        finally:
            acceptance.SUITES.pop(str(self.output.resolve()), None)
            acceptance.REPORTS.pop(str(self.output.resolve()), None)

    def test_once_only_capture_precedes_run_and_feedback_does_not_mutate_score_state(self):
        probe = build_probe.Probe(self.future, self.capture)
        before = vars(self.state).copy()
        def run(output, source, ids, timeout):
            self.capture.assert_called_once_with({'trigger': 'build-probe', 'build_step': 10, 'source_revision': 4})
            self.assertEqual((ids, timeout), (['CREATE', 'REQUIRED'], 60))
            return outcome()
        with patch.object(acceptance, 'probe', side_effect=run) as execute:
            note = probe.maybe_run(self.state, self.memory, 10, lambda: 300)
            self.assertIn('subset, not a full-suite score', note)
            self.assertIn('Workspace', note)
            self.assertIn('Name is required', note)
            self.state.revision += 1
            self.assertIsNone(probe.maybe_run(self.state, {'browsed_at': 5}, 12, lambda: 300))
        execute.assert_called_once()
        self.state.revision -= 1
        self.assertEqual(vars(self.state), before)
        self.assertTrue(probe.report['feedback_enqueued'])
        self.assertFalse(probe.report['feedback_response_received'])

    def test_missing_capture_writer_error_timeout_and_all_pass_do_not_claim_feedback(self):
        cases = [('capture', {'status': 'unavailable'}, outcome(), 'unavailable'),
                 ('timeout', {'status': 'not_requested'}, {'runner_error': 'PRIVATE STACK', 'tests': {}}, 'unverified'),
                 ('passed', {'status': 'not_requested'}, {'exit': 0, 'passed': 2, 'total': 2,
                    'tests': {'CREATE yes': {'passed': True}, 'REQUIRED yes': {'passed': True}}}, 'completed')]
        for kind, capture, result, expected in cases:
            with self.subTest(kind=kind), patch.object(acceptance, 'probe', return_value=result) as run:
                probe = build_probe.Probe(self.future, Mock(return_value=capture))
                self.assertIsNone(probe.maybe_run(self.state, self.memory, 10, lambda: 300))
                self.assertEqual(probe.report['status'], expected)
                self.assertFalse(probe.report['feedback_enqueued'])
                self.assertNotIn('PRIVATE', json.dumps(probe.report))
                self.assertEqual(run.call_count, int(kind != 'capture'))
        failed = Future()
        failed.set_exception(RuntimeError('PRIVATE WRITER'))
        probe = build_probe.Probe(failed, self.capture)
        self.assertIsNone(probe.maybe_run(self.state, self.memory, 1, lambda: 300))
        self.assertNotIn('PRIVATE', json.dumps(probe.report))
        self.capture.assert_not_called()

    def test_only_observed_same_origin_page_and_public_controls_enter_feedback(self):
        result = outcome()
        row = result['tests']['CREATE hidden author title']
        row['steps'] = [{'source': 'PRIVATE TEST CODE'}]
        row['previous_actions'] = [{'target': 'locator("PRIVATE SELECTOR").filter({hasText: "PRIVATE DATA"})'}]
        row['apiErrors'] += [{'url': 'http://127.0.0.1:34124/private', 'method': 'POST', 'status': 400},
                             {'url': 'https://remote.invalid/private', 'method': 'POST', 'status': 400}]
        note = build_probe.evidence(self.tree, result, ['CREATE'])
        for secret in ('PRIVATE', 'hidden author title', 'QUERY', '34124', 'remote.invalid'):
            self.assertNotIn(secret, note)
        self.assertIn('/api/create', note)
        for destination in ('https://remote.invalid/private', 'http://127.0.0.1:34124/private',
                            'http://user:password@127.0.0.1:34123/private'):
            row['url'] = destination
            row['aria'] = '- text: OFF_ORIGIN_CONTENT'
            note = build_probe.evidence(self.tree, result, ['CREATE'])
            self.assertNotIn('OFF_ORIGIN', note)
            self.assertNotIn('page_path', note)
            self.assertNotIn('app_requests', note)

    def test_page_errors_need_event_origin_and_are_bounded_scrubbed_and_distinct(self):
        result = outcome()
        row = result['tests']['CREATE hidden author title']
        origin = 'http://127.0.0.1:34123'
        error = {'origin': origin, 'route': '/editor?token=PRIVATE_QUERY',
                 'message': 'TypeError: missing rows\nhttps://user:PRIVATE_CREDENTIAL@host.invalid/?key=PRIVATE_KEY /api?hidden=PRIVATE_RELATIVE\x00'}
        row['documentErrors'] = [dict(error, origin='https://remote.invalid'),
                             dict(error, origin=origin + '/path'),
                             {'route': '/', 'message': 'PRIVATE_UNATTRIBUTED'}, error, error,
                             dict(error, message='RangeError: ' + 'x' * 1000),
                             dict(error, message='PRIVATE_THIRD')]
        row['consoleErrors'] = ['PRIVATE_CONSOLE_ONLY']
        row['pageErrors'] = [dict(error, message='PRIVATE_UNATTRIBUTED_FRAME')]
        note = build_probe.evidence(self.tree, result, ['CREATE'])
        self.assertNotIn('PRIVATE', note)
        errors = json.loads(note)[0]['page_errors']
        self.assertEqual(len(errors), 2)
        self.assertEqual(errors[0]['path'], '/editor')
        self.assertIn('TypeError: missing rows', errors[0]['message'])
        self.assertLessEqual(len(errors[1]['message']), 400)
        self.assertNotIn('\n', errors[0]['message'])

    def test_agent_dispatches_early_feedback_in_next_normal_turn_only_when_enabled(self):
        def turn(name, **args):
            value = {'role': 'assistant', 'tool_calls': [{'id': 'call', 'type': 'function',
                'function': {'name': name, 'arguments': json.dumps(args)}}]}
            return SimpleNamespace(message=SimpleNamespace(model_dump=lambda **kw: copy.deepcopy(value)))
        shutil.copytree(free_scaffold.TEMPLATE, self.output, dirs_exist_ok=True)
        spec = free_scaffold.spec(self.tree)
        scaffold.write(self.output, spec)
        for profile, operation in ((profile, op) for profile in ('full', 'full-early') for op in ('browse', 'shell')):
            with self.subTest(profile=profile, operation=operation), patch.object(config, 'WEB_PROFILE', profile), \
                    patch.object(agent.Tools, 'placeholders', return_value=[]), \
                    patch.object(agent.Tools, 'browse', return_value='Fresh database; steps run until the first failure:\nFAIL'), \
                    patch.object(hook_rules, 'default_hooks', return_value=[
                        Hook('after_tool', 'track_build', hook_rules.track_build, tools=('shell', 'browse'))]), \
                    patch('arcgen.agent_tools.shell.run', return_value='exit 0\n'), \
                    patch.object(acceptance, 'probe', return_value=outcome()) as run, \
                    patch.object(llm, '_complete', side_effect=[turn(operation, **({'steps':'goto /'} if operation == 'browse' else {'command':'npm run build'})),
                        turn('finish', summary='done')]) as choice:
                session = agent.build(self.output, spec, self.tree, {}, lambda: 3000, self.future, self.capture)
            self.assertEqual(choice.call_count, 2)
            self.assertEqual(run.call_count, int(profile == 'full-early'))
            if profile == 'full-early':
                self.assertTrue(session['early_probe']['feedback_response_received'])
                self.assertEqual(session['early_probe']['step'], 1)
            else:
                self.assertNotIn('early_probe', session)


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached Chromium')
class BuildProbeBrowserTest(unittest.TestCase):
    def test_runtime_errors_come_from_the_main_document_not_console_or_frames(self):
        harness = Path(os.environ['ARC_TEST_HARNESS']).resolve()
        with TemporaryDirectory(prefix='arc-early-runtime-') as folder:
            output = Path(folder)
            acceptance.setup(output)
            for name in ('node_modules', 'browsers'):
                (output / '.arcgen/harness' / name).symlink_to(harness / name)
            server = output / 'backend/dist/server.js'
            server.parent.mkdir(parents=True)
            source = tree()
            acceptance.suite(output)['startup.spec.ts'] = """import {test,expect} from '../harness/acceptance_fixture.cjs';
test('CREATE from landing',async({page})=>{await page.goto('/');await expect(page.getByRole('button',{name:'Create',exact:true})).toBeVisible();});
test('REQUIRED from another entry',async({page})=>{await page.goto('/entry');await expect(page.getByRole('button',{name:'Create',exact:true})).toBeVisible();});
"""
            app = r"""const {createServer}=require('node:http');
const mode=MODE;
createServer((req,res)=>{
 if(req.url==='/api/health')return res.end('OK');
 if(req.url==='/api/entry'){res.setHeader('Content-Type','application/json');return res.end('{"rows":["Create"]}');}
 res.setHeader('Content-Type','text/html');
 if(req.url==='/frame-error')return res.end('<script>throw Error("CHILD_FRAME_ONLY")</script>');
 if(mode==='frame')return res.end('<div id="root"></div><iframe src="/frame-error" onload="this.remove()"></iframe>');
 res.end('<div id="root"></div><script>fetch("/api/entry").then(r=>r.json()).then(data=>{'+
  (mode==='console'?'console.error("CONSOLE_ONLY");':'')+
  'const rows=data.'+(mode==='crash'?'missing':'rows')+';rows.map(name=>{const b=document.createElement("button");b.textContent=name;document.getElementById("root").append(b);});});</script>');
}).listen(process.env.PORT,'127.0.0.1',function(){console.log('Application listening at http://localhost:'+this.address().port)});
"""
            try:
                for mode in ('healthy', 'console', 'crash', 'frame'):
                    with self.subTest(mode=mode):
                        server.write_text(app.replace('MODE', json.dumps(mode)))
                        result = acceptance.probe(output, source, ['CREATE', 'REQUIRED'], timeout=30)
                        self.assertTrue(acceptance.completed_report(result), result)
                        self.assertEqual((result['passed'], result['total']), (2 if mode in ('healthy', 'console') else 0, 2))
                        note = build_probe.evidence(source, result, ['CREATE', 'REQUIRED'])
                        if mode == 'crash':
                            self.assertIn('TypeError:', note)
                            for row in result['tests'].values():
                                self.assertTrue(row['documentErrors'])
                                self.assertEqual(row['documentErrors'][0]['origin'], result['_app_origin'])
                        if mode == 'frame':
                            self.assertTrue(all(any('CHILD_FRAME_ONLY' in error['message'] for error in row['pageErrors'])
                                for row in result['tests'].values()))
                            self.assertTrue(all(not row['documentErrors'] for row in result['tests'].values()))
                        self.assertNotIn('CONSOLE_ONLY', note)
                        self.assertNotIn('CHILD_FRAME_ONLY', note)
                        self.assertFalse(list((output / '.arcgen/e2e').glob('*')))
            finally:
                acceptance.SUITES.pop(str(output.resolve()), None)
                acceptance.REPORTS.pop(str(output.resolve()), None)

    def test_default_create_required_field_prefill_and_exact_subset_isolation(self):
        harness = Path(os.environ['ARC_TEST_HARNESS']).resolve()
        with TemporaryDirectory(prefix='arc-early-probe-') as folder:
            output = Path(folder)
            acceptance.setup(output)
            for name in ('node_modules', 'browsers'):
                (output / '.arcgen/harness' / name).symlink_to(harness / name)
            server = output / 'backend/dist/server.js'
            server.parent.mkdir(parents=True)
            source = tree()
            draft = """import {test, expect} from '../harness/acceptance_fixture.cjs';
test('CREATE accepts default', async ({page}) => {
  await page.goto('/'); await page.getByRole('button', {name:'Create',exact:true}).click();
  await expect(page.getByRole('grid',{name:'Workspace',exact:true})).toBeVisible();
});
test('REQUIRED rejects missing name', async ({page}) => {
  await page.goto('/named'); await page.getByRole('button', {name:'Create',exact:true}).click();
  await expect(page.getByRole('alert')).toHaveText('Name is required');
});
test('PREFILLED keeps given default', async ({page}) => {
  await page.goto('/prefilled'); await expect(page.getByRole('textbox',{name:'Name',exact:true})).toHaveValue('Given title');
  await page.getByRole('button', {name:'Create',exact:true}).click();
  await expect(page.getByRole('grid',{name:'Workspace',exact:true})).toBeVisible();
});
"""
            acceptance.suite(output)['flow.spec.ts'] = draft
            app = r"""const {createServer}=require('node:http');
createServer(async(req,res)=>{
 const u=new URL(req.url,'http://localhost');
 if(u.pathname==='/api/health') return res.end('OK');
 const editor='<div role="grid" aria-label="Workspace">New record</div>';
 let body='';
 if(req.method==='POST') {
   const chunks=[];for await(const part of req)chunks.push(part);
   const data=new URLSearchParams(Buffer.concat(chunks).toString());
   if(!data.get('name') && (BROKEN || data.get('named'))){res.statusCode=400;body='<p role="alert">Name is required</p>';}
   else {res.writeHead(303,{Location:'/editor'});return res.end();}
 }
 if(!body) body=u.pathname==='/editor'?editor:'<form method="post" action="/api/create"><label>Name<input name="name" value="'+(u.pathname==='/prefilled'?'Given title':'')+'"></label>'+(u.pathname==='/named'?'<input type="hidden" name="named" value="yes">':'')+'<button>Create</button></form>';
 res.setHeader('Content-Type','text/html');res.end('<main>'+body+'</main>');
}).listen(process.env.PORT,'127.0.0.1',function(){console.log('Application listening at http://localhost:'+this.address().port)});
"""
            try:
                for broken in (True, False):
                    server.write_text(app.replace('BROKEN', str(broken).lower()))
                    result = acceptance.probe(output, source, ['CREATE', 'REQUIRED'], timeout=20)
                    self.assertTrue(acceptance.completed_report(result), result)
                    self.assertEqual((result['total'], result['passed']), (2, 1 if broken else 2))
                    if broken:
                        note = build_probe.evidence(source, result, ['CREATE', 'REQUIRED'])
                        self.assertIn('Name is required', note)
                        self.assertIn('400', note)
                        self.assertNotIn('await page', note)
                    self.assertFalse(list((output / '.arcgen/e2e').glob('*')))
                    self.assertFalse(list((output / '.arcgen').glob('acceptance-build-probe*.json')))
                    self.assertEqual(acceptance.suite(output)['flow.spec.ts'], draft)
                full = acceptance.run(output, source, 'normal-initial', rebuild=False, timeout=30)
                self.assertEqual((full['total'], full['passed']), (3, 3))
                # An ID in someone else's title/describe must not execute an extra scenario.
                acceptance.suite(output)['collision.spec.ts'] = """import {test,expect} from '../harness/acceptance_fixture.cjs';
test.describe('CREATE mentioned here',()=>{test('EXTRA unrelated',async()=>{expect(1).toBe(2)});});"""
                with patch.object(acceptance, '_execute', side_effect=AssertionError('Must not execute collision')):
                    collision = acceptance.probe(output, source, ['CREATE', 'REQUIRED'], timeout=10)
                    self.assertIn('not verified', collision['runner_error'])
            finally:
                acceptance.SUITES.pop(str(output.resolve()), None)
                acceptance.REPORTS.pop(str(output.resolve()), None)
