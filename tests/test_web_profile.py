"""Optional profile groups must leave sources, tools and engineering gates intact."""

import copy
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import agent, build_context, codegen, config, contract, free_scaffold, hook_rules, llm, scaffold, web_profile
from arcgen.agent_tools import Tools, schema
from arcgen.agent_turns import TurnRunner
from arcgen.hooks import Context, Hooks
from arcgen.requirements import Requirement, Tree


class WebProfileTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name).resolve()
        shutil.copytree(free_scaffold.TEMPLATE, self.out, dirs_exist_ok=True)
        self.tree = Tree('R', {'R': Requirement('R', 'Drafts',
            '"Save"(role=button) stores a draft. Reject a duplicate title within the same folder.', None,
            images=[{'reference': 'board.png'}], scenarios=[{'id': 'S', 'steps': [
                {'Given': 'A folder exists.', 'When': 'Save the draft.', 'Then': 'Read its saved title.'}]}])})
        self.spec = free_scaffold.spec(self.tree)
        scaffold.write(self.out, self.spec)
        self.initial = {'exit': 1, 'passed': 0, 'total': 1,
                        'tests': {'S saves': {'passed': False}}, 'errors': {}}
        self.state = Tools(self.out, self.spec, self.tree, self.initial, lambda: 100)
        guard = patch.object(llm, '_complete', side_effect=AssertionError('No model call allowed'))
        guard.start()
        self.addCleanup(guard.stop)

    def test_each_profile_preserves_source_tools_protocol_and_budget_basis(self):
        source = build_context.render_free(self.tree, {'board.png': {'elements': ['A visible folder title']}})
        tool_schema = copy.deepcopy(schema(self.spec))
        budget = (agent.build_budget(100), agent.repair_budget(100, self.initial, .5))
        for name in web_profile.PROFILES:
            with self.subTest(profile=name), patch.object(config, 'WEB_PROFILE', name):
                self.assertEqual(build_context.render_free(self.tree, {'board.png': {'elements': ['A visible folder title']}}), source)
                self.assertEqual(schema(self.spec), tool_schema)
                self.assertEqual((agent.build_budget(100), agent.repair_budget(100, self.initial, .5)), budget)
                system = agent.free_system()
                self.assertIn(codegen.FREE_COMPILER, system)
                self.assertIn(agent.SHELL_RULES, system)
                self.assertIn('ChoiceField', system)
                self.assertIn('ModalDialog', system)
                self.assertIn('3. Write the shared Layout', agent.free_build_rules())
                if name in ('full', 'core-feedback', 'full-early'):
                    self.assertEqual(system, agent.SOLO_FREE)
                    if name != 'full-early':
                        self.assertEqual(agent.free_build_rules(), agent.FREE_BUILD_RULES)
                    else:
                        self.assertTrue(agent.free_build_rules().startswith(agent.FREE_BUILD_RULES))
                else:
                    self.assertLess(len(system), len(agent.SOLO_FREE))
                    self.assertNotIn('record\'s original and final positions', system)
                self.assertEqual(web_profile.name({'free': False}), 'full')
                spec_hooks = {hook.name for hook in TurnRunner(SimpleNamespace(spec={'free': False})).hooks.hooks}
                self.assertTrue({'dialog_feedback', 'edited_routes', 'route_semantics'} <= spec_hooks)
                with patch.object(config, 'SPEC_STAGE', True):
                    self.assertEqual(web_profile.name(), 'full')
        with patch.object(config, 'WEB_PROFILE', 'misspelled'):
            with self.assertRaisesRegex(ValueError, 'ARC_WEB_PROFILE'):
                web_profile.name(self.spec)

    def test_build_and_fresh_repair_select_the_same_profile_without_extra_model_calls(self):
        for name in web_profile.PROFILES:
            with self.subTest(profile=name), patch.object(config, 'WEB_PROFILE', name), \
                    patch.object(llm, 'USAGE', llm.Usage()):
                built = agent.build(self.out, self.spec, self.tree, {}, lambda: 0)
                self.assertEqual(built['web_profile'], name)
                self.assertEqual(built['messages'][0]['content'], agent.free_system() + '\n\n' + agent.free_build_rules())
                # Capture the zero-turn repair's initial context without invoking the model.
                with patch.object(agent, '_inline', side_effect=lambda state, value: str(value)), \
                        patch.object(agent, 'free_system', wraps=agent.free_system) as select:
                    repaired = agent.run(self.out, self.spec, self.tree, self.initial, {}, lambda: 0)
                select.assert_called_once()
                self.assertEqual(repaired['web_profile'], name)
                self.assertEqual(repaired['steps'], 0)
                self.assertEqual(repaired['before'], repaired['after'])

    def test_source_name_tracking_and_tool_gates_survive_optional_feedback_delivery(self):
        wanted = {'names_baseline', 'kept_names', 'dialog_feedback', 'declared_pairs',
                  'edited_routes', 'route_semantics', 'shell_policy', 'tests_after_build'}
        for name in web_profile.PROFILES:
            with self.subTest(profile=name), patch.object(config, 'WEB_PROFILE', name):
                state = Tools(self.out, self.spec, self.tree, self.initial, lambda: 100)
                hooks = Hooks([h for h in hook_rules.default_hooks(self.spec) if h.name in wanted], Context(state, 'build'))
                enabled = web_profile.feedback(self.spec)
                report = {'statuses': {'R:1': 'present'}, 'feedback_review': ['DIALOG_ADVICE'],
                          'record_review': ['RECORD_ADVICE']}
                with patch.object(contract, 'check', side_effect=lambda *a, **kw: copy.deepcopy(report)), \
                        patch.object(contract, 'named_record_scopes', return_value={}), \
                        patch.object(hook_rules.checks, 'route_review', return_value=['ROUTE_ADVICE']) as routes:
                    notes = '\n'.join(hooks.before_model())
                    self.assertEqual('DIALOG_ADVICE' in notes, enabled)
                    self.assertEqual('RECORD_ADVICE' in notes, enabled)
                    report['statuses']['R:1'] = 'missing'
                    state.revision += 1
                    self.assertIn('"Save" (role=button)', '\n'.join(hooks.turn_end()))
                    edit = hooks.after_tool('write_file', {'path': 'backend/src/routes/drafts.ts'}, '10 lines written')
                    self.assertEqual('ROUTE_ADVICE' in '\n'.join(edit[1]), enabled)
                    stop = Hooks([h for h in hooks.hooks if h.name == 'route_semantics'], hooks.context)
                    self.assertEqual('ROUTE_ADVICE' in stop.before_stop('finish'), enabled)
                    self.assertEqual(routes.called, enabled)
                    report['problems'] = {'app': ['SOURCE_NAME_MISSING']}
                    stop = Hooks([h for h in hooks.hooks if h.name == 'declared_pairs'], hooks.context)
                    note = stop.before_stop('finish')
                    self.assertIn('SOURCE_NAME_MISSING', note)
                    self.assertNotIn('DIALOG_ADVICE', note)  # Already delivered once, or disabled.
                self.assertIn('Blocked', hooks.before_tool('shell', {'command': 'cat .arcgen/e2e/case.spec.ts'})[1])
                self.assertIn('Blocked', hooks.before_tool('run_tests', {})[1])

    def test_write_and_shell_keep_runtime_checks_but_toggle_list_order_advice(self):
        # Form normalization needs the installed TypeScript parser; without it
        # collection preserves bytes and Vite applies defaults after installation.
        modules = os.getenv('ARC_TEST_APP_MODULES') if os.getenv('ARC_NODE_TESTS') == '1' else None
        if modules:
            (self.out / 'node_modules').symlink_to(Path(modules).resolve(), target_is_directory=True)
        path = 'frontend/src/pages/Draft.tsx'
        source = 'export default function Draft() { return <form><button>Save</button></form>; }'
        for name in web_profile.PROFILES:
            with self.subTest(profile=name), patch.object(config, 'WEB_PROFILE', name), \
                    patch.object(hook_rules.checks, 'syntax', return_value=''), \
                    patch.object(hook_rules.checks, 'runtime_names', return_value='RUNTIME_CHECK'), \
                    patch.object(hook_rules.checks, 'list_order', return_value='ORDER_ADVICE') as order:
                (self.out / path).unlink(missing_ok=True)
                written = self.state.write_file(path, source)
                self.assertIn('RUNTIME_CHECK', written)
                self.assertEqual('ORDER_ADVICE' in written, web_profile.feedback(self.spec))
                if modules:
                    self.assertIn('noValidate', (self.out / path).read_text())
                else:
                    self.assertEqual((self.out / path).read_text(), source)
                def mutate(*args):
                    (self.out / path).write_text(source.replace('Save</button>', 'Save draft</button>'))
                    return 'exit 0'
                with patch.object(hook_rules.shell, 'run', side_effect=mutate):
                    changed = self.state.shell('change the draft')
                self.assertIn('RUNTIME_CHECK', changed)
                self.assertEqual('ORDER_ADVICE' in changed, web_profile.feedback(self.spec))
                if modules:
                    self.assertIn('noValidate', (self.out / path).read_text())
                else:
                    self.assertEqual((self.out / path).read_text(), source.replace('Save</button>', 'Save draft</button>'))
                self.assertEqual(order.call_count, 2 if web_profile.feedback(self.spec) else 0)
                with self.assertRaises(ValueError):
                    self.state.path('frontend/src/lib/api.ts', write=True)

    def test_check_keeps_type_diagnostics_while_suppressing_route_advice(self):
        for name in web_profile.PROFILES:
            with self.subTest(profile=name), patch.object(config, 'WEB_PROFILE', name), \
                    patch.object(contract, 'check', return_value={'problems': {'app': ['MISSING_SOURCE_NAME']}}), \
                    patch.object(hook_rules.checks, 'typecheck', return_value={'Draft.tsx': ['TYPE_ERROR']}), \
                    patch.object(hook_rules.checks, 'route_review', return_value=['ROUTE_ADVICE']) as routes:
                result = self.state.check()
                self.assertEqual(result['tsc'], {'Draft.tsx': ['TYPE_ERROR']})
                self.assertEqual(result['roles']['problems']['app'], ['MISSING_SOURCE_NAME'])
                self.assertEqual(result['route_review'], ['ROUTE_ADVICE'] if web_profile.feedback(self.spec) else [])
                self.assertEqual(routes.called, web_profile.feedback(self.spec))

    @unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'Requires the cached Node scaffold tools')
    def test_real_jsx_review_retains_exact_names_without_optional_record_advice(self):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('Set ARC_TEST_APP_MODULES; this test never installs dependencies')
        (self.out / 'node_modules').symlink_to(Path(modules).resolve(), target_is_directory=True)
        self.tree.nodes['R'].text = '"Selection"(role=region). A separate toolbar has "Save"(role=button).'
        self.tree.nodes['R'].scenarios[0]['steps'][0]['Then'] = 'Selection contains exactly those two named records.'
        path = self.out / 'frontend/src/pages/Draft.tsx'
        body = '''export function Draft({items}) { return <><button>Save</button>
          <div role="menu"><button>Download</button></div><section aria-label="Selection">
          <div>{items.map(item => <span key={item.id}>{item.label}</span>)}</div>
        </section></>; }'''
        path.write_text(body)
        for name in web_profile.PROFILES:
            with self.subTest(profile=name), patch.object(config, 'WEB_PROFILE', name):
                report = contract.check(self.out, self.spec, self.tree, review_titles=True)
                self.assertFalse(report.get('checker_error'), report)
                self.assertTrue(all(s == 'present' for s in report['statuses'].values()))
                self.assertEqual(bool(report.get('record_review')), web_profile.feedback(self.spec))
                self.assertEqual(bool(report.get('feedback_review')), web_profile.feedback(self.spec))
                path.write_text(body.replace('<button>Save</button>', ''))
                missing = contract.check(self.out, self.spec, self.tree, review_titles=True)
                self.assertIn('missing', missing['statuses'].values())
                path.write_text(body)


if __name__ == '__main__':
    unittest.main()
