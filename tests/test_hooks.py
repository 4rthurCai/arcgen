"""The hook engine (matching, limits, gates, chaining) and each built-in hook rule."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import browse, contract, hook_rules
from arcgen.hooks import Context, Effect, Hook, Hooks
from arcgen.requirements import Requirement, Tree


def state(**fields):
    defaults = dict(free=True, revision=0, dirty=False, latest={}, disputed={}, is_disputed=lambda name: False, passed=lambda: False,
        placeholders=lambda: [], output=Path('.'), spec={'free': True}, tree=None)
    return SimpleNamespace(**{**defaults, **fields})


class EngineTest(unittest.TestCase):
    def test_route_evidence_reaches_edits_and_stop(self):
        for phase in ('build', 'repair'):
            hooks = Hooks(hook_rules.default_hooks(), Context(state(), phase))
            with patch.object(hook_rules.checks, 'route_review', return_value=['draft.ts:3 writes drafts.step']):
                args = {'path':'backend/src/routes/draft.ts'}
                self.assertIn('drafts.step', ' '.join(hooks.after_tool('write_file', args, '10 lines written')[1]))
                self.assertNotIn('drafts.step', ' '.join(hooks.after_tool('edit_file', args, '9 lines written')[1]))
                gate = Hooks([hook for hook in hook_rules.default_hooks() if hook.name == 'route_semantics'], hooks.context)
                self.assertIn('drafts.step', gate.before_stop('finish'))
                self.assertEqual(gate.before_stop('finish'), '')

    def test_hooks_match_event_phase_and_tool_and_respect_limits(self):
        seen = []
        hooks = Hooks([Hook('before_tool', 'shell_only', lambda c, n, a: seen.append(n), tools=('shell',)),
            Hook('before_tool', 'build_only', lambda c, n, a: seen.append('build'), phases=('build',)),
            Hook('turn_end', 'twice', lambda c: Effect(note='again'), limit=2)], Context(state(), 'repair'))
        hooks.before_tool('read_file', {})
        hooks.before_tool('shell', {'command': 'ls'})
        self.assertEqual(seen, ['shell'])
        self.assertEqual([hooks.turn_end() for _ in range(3)], [['again'], ['again'], []])
        self.assertEqual(hooks.counts, {'twice': 2})  # a hook that returns nothing is not counted
        self.assertRaises(ValueError, Hooks, [Hook('on_whatever', 'x', lambda c: None)], Context(state(), 'build'))

    def test_arguments_chain_a_block_stops_later_hooks_and_results_chain(self):
        later = []
        hooks = Hooks([
            Hook('before_tool', 'rewrite', lambda c, n, a: Effect(args={**a, 'timeout': 30})),
            Hook('before_tool', 'inspect', lambda c, n, a: later.append(a['timeout'])),
            Hook('before_tool', 'deny', lambda c, n, a: Effect(block='not this', note='seen') if a.get('bad') else None),
            Hook('before_tool', 'never', lambda c, n, a: later.append('after block')),
            Hook('after_tool', 'append', lambda c, n, a, r: Effect(result=r + ' +1')),
            Hook('after_tool', 'append again', lambda c, n, a, r: Effect(result=r + ' +2', note='checked'))],
            Context(state(), 'build'))
        args, blocked, notes = hooks.before_tool('shell', {'command': 'ls'})
        self.assertEqual((args['timeout'], blocked, later), (30, '', [30, 'after block']))
        args, blocked, notes = hooks.before_tool('shell', {'bad': True})
        self.assertEqual((blocked, notes), ('Blocked by deny: not this', ['seen']))
        self.assertEqual(later, [30, 'after block', 30])
        self.assertEqual(hooks.after_tool('shell', {}, 'ok'), ('ok +1 +2', ['checked']))

    def test_a_failing_gate_blocks_and_a_failing_advisory_hook_is_skipped(self):
        def broken(*args):
            raise RuntimeError('no decision')
        gate = Hooks([Hook('before_tool', 'gate', broken, gate=True)], Context(state(), 'build'))
        self.assertIn('Blocked by gate: gate could not check this call', gate.before_tool('shell', {})[1])
        advisory = Hooks([Hook('before_tool', 'advice', broken), Hook('before_stop', 'stop', broken)], Context(state(), 'build'))
        self.assertEqual(advisory.before_tool('shell', {})[1], '')
        self.assertEqual(advisory.before_stop('finish'), '')


class RuleTest(unittest.TestCase):
    def test_previously_confirmed_wrapper_gets_one_runtime_verification_note(self):
        tree = Tree('R', {'R': Requirement('R', 'Entry', 'Follow the “Queue” link.', None)})
        ctx = Context(state(tree=tree), 'repair')
        with patch.object(contract, 'check', side_effect=[
                {'statuses': {'R:1': 'present'}}, {'statuses': {'R:1': 'unverified'}},
                {'statuses': {'R:1': 'unverified'}}, {'statuses': {'R:1': 'wrong_role'}}]):
            hook_rules.names_baseline(ctx)
            ctx.state.revision += 1
            note = hook_rules.kept_names(ctx).note
            self.assertIn('unverified: "Queue" (role=link)', note)
            self.assertIn('Follow the “Queue” link', note)
            ctx.state.revision += 1
            self.assertIsNone(hook_rules.kept_names(ctx))
            ctx.state.revision += 1
            self.assertIn('wrong_role: "Queue"', hook_rules.kept_names(ctx).note)

    def hooks(self, phase='build', **fields):
        self.state = state(**fields)
        self.context = Context(self.state, phase, budget=1.0)
        return Hooks(hook_rules.default_hooks(), self.context)

    def test_shell_policy_and_tests_after_build(self):
        hooks = self.hooks()
        self.assertIn('Blocked by shell_policy', hooks.before_tool('shell', {'command': 'cat .arcgen/e2e/x.ts'})[1])
        self.assertEqual(hooks.before_tool('shell', {'command': 'npm run build'})[1], '')
        self.assertIn('run after the build', hooks.before_tool('run_tests', {})[1])
        self.assertEqual(self.hooks('repair').before_tool('run_tests', {})[1], '')

    def test_large_files_get_one_size_note(self):
        with TemporaryDirectory() as directory:
            page = Path(directory) / 'Page.tsx'
            page.write_text('x\n' * 450)
            hooks = self.hooks(path=lambda relative: page)
            self.assertIn('450 lines', hooks.after_tool('write_file', {'path': 'Page.tsx'}, 'ok')[1][0])
            self.assertEqual(hooks.after_tool('edit_file', {'path': 'Page.tsx'}, 'ok')[1], [])

    def test_finish_reports_dialog_feedback_even_after_a_name_review(self):
        for phase in ('build', 'repair'):
            hooks = Hooks([h for h in hook_rules.default_hooks() if h.name == 'declared_pairs'],
                Context(state(), phase))
            name = {'problems': {'app': ['Missing button']}}
            copies = {'feedback_review': ['Alerts at Editor.tsx:12 and :35']}
            with patch.object(contract, 'check', side_effect=[name, {**name, **copies}]) as scan:
                first = hooks.before_stop('finish')
                self.assertIn('Missing button', first)
                self.assertIn('not a browser observation', first)
                self.assertIn("Follow the requirement's declared placement", first)
                self.assertIn('do not move or copy them to the entry page', first)
                self.assertEqual(hooks.before_stop('reply'), '')
                hooks.context.state.revision += 1
                note = hooks.before_stop('finish')
                self.assertIn('Editor.tsx:12 and :35', note)
                self.assertNotIn('Missing button', note)
                self.assertEqual(hooks.before_stop('finish'), '')
                self.assertEqual(scan.call_count, 2)

    def test_dialog_feedback_reaches_the_next_request_without_an_extra_scan(self):
        finding = 'Editor.tsx:12 and :35 render the same alert'
        clean = {'statuses': {}}
        copied = {**clean, 'feedback_review': [finding]}
        for initial in (clean, copied):
            hooks = self.hooks('repair')
            with patch.object(contract, 'check', side_effect=[initial, copied, copied]) as scan:
                first = hooks.before_model()
                self.state.revision += 1
                hooks.turn_end()
                second = hooks.before_model()
                self.state.revision += 1
                hooks.turn_end()
                self.assertEqual(hooks.before_model(), [])
                self.assertEqual(first + second, [finding])
                self.assertEqual(bool(first), initial is copied)
                self.assertEqual(scan.call_count, 3)
                self.assertTrue(scan.call_args.kwargs['review_feedback'])  # unused slots can report later issues

    def test_new_feedback_shares_a_bounded_allowance_across_hooks(self):
        first = 'Editor.tsx:12 and :35 render {notice} in page text and dialog text'
        moved = first.replace(':12 and :35', ':20 and :43')
        others = [f'Page{index}.tsx:5 copies a URL query into view after rendering' for index in range(4)]
        hooks = self.hooks('repair')
        current = {'statuses': {}, 'feedback_review': [first]}
        with patch.object(contract, 'check', side_effect=lambda *args, **kwargs: dict(current)) as scan:
            self.assertEqual(hooks.before_model(), [first])
            current['feedback_review'] = [moved, others[0]]
            self.state.revision += 1
            hooks.turn_end()
            self.assertEqual(hooks.before_model(), [others[0]])
            # Stop-time review uses the same allowance as next-turn feedback.
            current['feedback_review'] = [moved, *others[:2]]
            self.state.revision += 1
            self.assertEqual(hook_rules.declared_pairs(hooks.context, 'finish').block, others[1])
            current['feedback_review'] = [moved, *others]
            self.state.revision += 1
            hooks.turn_end()
            self.assertEqual(hooks.before_model(), [others[2]])
            self.state.revision += 1
            hooks.turn_end()
            self.assertFalse(scan.call_args.kwargs['review_feedback'])
            self.assertEqual(hooks.before_model(), [])
            self.assertIsNone(hook_rules.declared_pairs(hooks.context, 'finish'))
            self.assertEqual(len(hooks.context.memory['feedback_review_sent']), 4)
            # A fresh phase may review the same source evidence again.
            fresh = self.hooks('build')
            self.assertEqual(fresh.before_model(), ['\n'.join([moved, *others[:3]])])

    def test_separate_small_batches_use_all_review_slots(self):
        hooks = self.hooks('repair')
        current = {'statuses': {}}
        with patch.object(contract, 'check', side_effect=lambda *args, **kwargs: dict(current)), \
                patch.object(contract, 'named_record_scopes', return_value={'records': {}}):
            keys = ['feedback_review'] * 4 + ['record_review'] * 2 + ['reentry_review', 'empty_read_review']
            for index, key in enumerate(keys):
                finding = f'View{index}.tsx:1 distinct finding'
                current[key] = [finding]
                self.state.revision += 1
                hooks.turn_end()
                self.assertEqual(hooks.before_model(), [finding])
            self.assertEqual(hooks.counts['dialog_feedback'], len(keys))
            self.state.revision += 1
            current['record_review'] = ['Extra.tsx:1 beyond the phase limit']
            hooks.turn_end()
            self.assertEqual(hooks.before_model(), [])

    def test_record_review_and_alert_review_can_arrive_on_different_edits(self):
        hooks = self.hooks('repair')
        record = {'record_review': ['Record summary is anonymous'], 'statuses': {}}
        both = {**record, 'feedback_review': ['Duplicate alert']}
        with patch.object(contract, 'check', side_effect=[record, both, both]):
            self.assertEqual(hooks.before_model(), record['record_review'])
            self.state.revision += 1
            hooks.turn_end()
            self.assertEqual(hooks.before_model(), both['feedback_review'])
            self.state.revision += 1
            hooks.turn_end()
            self.assertEqual(hooks.before_model(), [])

    def test_build_reminder_counts_writes_since_the_last_successful_build(self):
        hooks = self.hooks()
        self.state.revision = 7
        self.assertEqual(hooks.turn_end(), [])
        self.state.revision = 8
        self.assertIn('8 file writes since', hooks.turn_end()[0])
        self.assertEqual(hooks.turn_end(), [])  # once per eight writes
        hooks.after_tool('shell', {'command': 'npm run build'}, 'exit 0\nbuilt')
        for command, result in [('npm run build -w frontend', 'exit 0'),
                                ('npm run build; echo ok', 'exit 0'),
                                ('npm run build 2>&1 | tail -20', 'exit 2')]:
            self.state.revision = 9
            hooks.after_tool('shell', {'command': command}, result)
            self.assertEqual(hooks.context.memory['built_at'], 8)
        hooks.after_tool('shell', {'command': 'npm run build 2>&1 | tail -20'}, 'exit 0\nbuilt')
        self.assertEqual(hooks.context.memory['built_at'], 9)
        self.state.revision = 15
        self.assertEqual(hooks.turn_end(), [])
        self.state.revision = 17
        self.assertIn('8 file writes since', hooks.turn_end()[0])
        probe = browse.report({'results': [{'line': 'expect text Done', 'ok': False, 'error': 'Timeout'}]})
        hooks.after_tool('browse', {}, probe)
        self.state.revision = 23
        hooks.after_tool('browse', {}, 'npm run build failed, so there is nothing to browse')
        self.assertEqual(hooks.turn_end(), [])
        self.state.revision = 25
        self.assertIn('8 file writes since', hooks.turn_end()[0])
        self.assertEqual(self.hooks(free=False, revision=20).turn_end(), [])

    def test_literal_root_build_filters_update_only_build_reminders(self):
        hooks = self.hooks()
        commands = ['npm run build', 'npm run build 2>&1 | tail -20',
            'npm run build 2>&1 | grep -E "warning|compiled" | head -20',
            "npm run build | grep -F 'Literal $value' | tail -n 12",
            'npm run build | head -n10 | tail', 'npm run build | grep compiled',
            "npm run build | grep -- '-f/not-a-file-argument'",
            "npm run build | grep -i -E 'failed; not a command' | head -n 8"]
        for revision, command in enumerate(commands, 1):
            with self.subTest(command=command):
                self.state.revision = revision
                hooks.context.memory['browsed_at'] = revision - 1
                hooks.after_tool('shell', {'command': command}, 'exit 0\nfiltered output')
                self.assertEqual(hooks.context.memory['built_at'], revision)
                self.assertNotIn('browsed_at', hooks.context.memory)
                self.assertNotIn('built', hooks.context.memory)
        self.state.revision += 7
        self.assertEqual(hooks.turn_end(), [])

    def test_auto_test_runs_the_suite_after_untested_edits(self):
        runs = []
        hooks = self.hooks('repair', dirty=True, dispatch=lambda name, args: runs.append(name) or 'passed 3 of 4')
        self.context.remaining = lambda: 1000
        self.context.step = 9
        self.assertEqual(hooks.turn_end(), [])
        self.context.step = 10
        self.assertIn('Automatic full-suite run after your recent edits:\npassed 3 of 4', hooks.turn_end()[0])
        hooks.after_tool('run_tests', {}, 'x')  # a run the session starts itself also counts
        self.context.step = 15
        self.assertEqual(hooks.turn_end(), [])
        self.assertEqual(runs, ['run_tests'])

    def test_build_stop_gates_in_order(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            (out / 'node_modules').mkdir()
            left = ['frontend/src/components/Layout.tsx']
            hooks = self.hooks(output=out, placeholders=lambda: left)
            self.assertIn('still placeholders', hooks.before_stop('finish'))
            self.assertIn('No tool was called', hooks.before_stop('reply'))
            left.clear()
            with patch.object(hook_rules.checks, 'build', return_value=(1, 'TS2304 broken')) as build:
                self.assertIn('TS2304 broken', hooks.before_stop('finish'))
            with patch.object(hook_rules.checks, 'build', return_value=(0, '')), \
                    patch.object(hook_rules.checks, 'smoke', return_value={'ok': False, 'problems': ['GET / -> 500'], 'log': 'boom'}), \
                    patch.object(hook_rules.contract, 'check', return_value={'problems': {'app': ['R:1: missing']}}):
                self.assertIn('GET / -> 500', hooks.before_stop('finish'))
                self.assertIn('GET / -> 500', hooks.before_stop('finish'))
                self.assertIn('R:1: missing', hooks.before_stop('finish'))  # smoke is limited to 2
                with patch.object(hook_rules.seeds, 'missing', return_value=['bob@example.com']), \
                        patch.object(hook_rules.wording, 'shouted', return_value=['"DONE" in Home.tsx: the source writes "Done"']):
                    coverage = hooks.before_stop('finish')
                    self.assertEqual(hooks.before_stop('finish'), '')  # pairs and coverage are each shown once
        self.assertIn("1 records the scenarios' seed prerequisites name", coverage)
        self.assertIn('bob@example.com', coverage)
        self.assertIn('CSS uppercase:\n"DONE" in Home.tsx', coverage)
        self.assertEqual(self.hooks(free=False).before_stop('finish'), '')
        build.assert_called_once()

    def test_an_edit_that_removes_a_declared_name_gets_one_note_with_its_source_passage(self):
        text = 'The menu link "Information management"(role=link) exposes "My Passengers"(role=link) with a table.'
        tree = Tree('R', {'R': Requirement('R', 'Passengers', text, None)})
        ids = list(contract.index(tree))
        present = {'statuses': {cid: 'present' for cid in ids}}
        lost = {'statuses': {ids[0]: 'present', ids[1]: 'missing'}}
        with patch.object(hook_rules.contract, 'check', side_effect=[present, present, lost, lost]) as check:
            hooks = self.hooks('repair', tree=tree)
            hooks.before_model()  # baseline
            self.state.revision = 1
            self.assertEqual(hooks.turn_end(), [])
            self.assertEqual(hooks.turn_end(), [])  # no edit since: not checked again
            self.state.revision = 2
            note = hooks.turn_end()[0]
            self.state.revision = 3
            self.assertEqual(hooks.turn_end(), [])  # still missing, but no longer present before this edit
        self.assertEqual(check.call_count, 4)
        self.assertIn('"My Passengers" (role=link), R: "...The menu link "Information management"', note)
        self.assertIn('dispute it instead of renaming', note)

    def test_repair_stops_after_a_described_fix_or_an_early_finish_continue(self):
        hooks = self.hooks('repair', latest={'tests': {'a': {'passed': False}, 'b': {'passed': True}}})
        self.assertIn('No tool was called', hooks.before_stop('reply'))
        self.context.spent = .4
        self.assertIn('1 tests still fail', hooks.before_stop('finish'))
        self.assertEqual(hooks.before_stop('finish'), '')
        late = self.hooks('repair', latest={'tests': {'a': {'passed': False}}})
        late.context.spent = .6
        self.assertEqual(late.before_stop('finish'), '')

    def test_budget_notice_once_past_three_quarters(self):
        hooks = self.hooks()
        self.context.spent = .7
        self.assertEqual(hooks.before_model(), [])
        self.context.spent = .8
        self.assertIn('About a quarter', hooks.before_model()[0])
        self.assertEqual(hooks.before_model(), [])


if __name__ == '__main__':
    unittest.main()
