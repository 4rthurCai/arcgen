"""Discovery hints must preserve the difference between a field, an entry and a destination."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import acceptance, agent, config, contract, entry, entry_paths, free_scaffold, hook_rules, llm, requirements
from arcgen.hooks import Context
from arcgen.requirements import Requirement, Tree

ROUTES = 'Support direct navigation as well as navigation from a shelf.'
GIVEN = 'The shelf has a valid "Preview" entry.'
OPEN = 'The reader signs in, opens the "Preview" page.'
END = 'The page displays the report heading.'


def scenario(sid, action=OPEN, result=END, given=GIVEN):
    return {'id': sid, 'steps': [{'Given': given, 'When': action, 'Then': result}]}


def library(*scenarios):
    root = Requirement('R', 'Library', ROUTES, None)
    folder = Requirement('F', 'Folder', '', 'R', scenarios=list(scenarios))
    return Tree('R', {'R': root, 'F': folder})


class SourcePaths(unittest.TestCase):
    def test_separate_keyword_steps_and_combined_steps_agree_without_changing_source(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            pieces = [dict(keyword=k, id=k, content=v) for k, v in scenario('A')['steps'][0].items()]
            for steps in [pieces, [{'Then': END, 'when': OPEN, 'Given': GIVEN}],
                          [{'given': GIVEN}, {'When': OPEN, 'references':['reference']}, {'THEN': END}]]:
                doc = {'id':'R', 'description':{'text':ROUTES}, 'scenarios':[{'id':'A','steps':steps}]}
                (path/'requirements.yaml').write_text(json.dumps(doc))
                tree = requirements.load(path)
                original = requirements.prompt(tree)
                self.assertEqual(entry_paths.named_entries(tree), {'A':'Preview'})
                self.assertEqual(entry.direct_scenarios(tree), {'A'})
                self.assertEqual(entry.actions(tree), [])
                self.assertIn('Named entries', entry.instructions(tree))
                self.assertEqual(requirements.prompt(tree), original)

    def test_unrecognized_boundary_or_second_transition_abstains(self):
        given, when, then = {'given': GIVEN}, {'When': OPEN}, {'THEN': END}
        for steps in ([given, then, when], [given, when, when, then], [given, {}, when, then],
                      [{**given, 'unless':'locked'}, when, then], [given, {**when, 'WHEN':OPEN}, then],
                      [given, {'id':'orphan'}, when, then], [given, when, then, {'When':'Save'}]):
            tree = library({'id':'A', 'steps':steps})
            self.assertEqual(entry.direct_scenarios(tree), set(), steps)
            self.assertEqual(entry_paths.named_entries(tree), {}, steps)

    def test_quoted_entry_needs_an_explicit_matching_open_in_the_same_scenario(self):
        for given in ['No shelf has a "Preview" entry.', 'The shelf has a "Preview" field.',
                      'Example: ' + GIVEN, GIVEN.replace('Preview', 'preview'), 'If a shelf has a "Preview" entry.',
                      'Seed prerequisites:\n{"description": "The shelf has a `Preview` entry."}',
                      'The file content in JSON string notation is ' + json.dumps(GIVEN)]:
            self.assertEqual(entry_paths.named_entries(library(scenario('A', given=given))), {}, given)
        for action in ['The reader selects "Preview".', 'The reader edits a draft, opens "Preview".',
                       'Open "Preview" if allowed.', 'The reader opens "Preview settings".']:
            self.assertEqual(entry_paths.named_entries(library(scenario('A', action))), {}, action)
        self.assertEqual(entry_paths.named_entries(library(scenario('A', 'Open `Preview`.'))), {'A':'Preview'})
        action = OPEN.replace('Preview', 'Print  copy')
        for label in ('Print  copy', 'Print copy'):
            tree = library(scenario('A', action, given=GIVEN.replace('Preview', label)))
            self.assertEqual(entry_paths.named_entries(tree), {'A':'Print  copy'} if '  ' in label else {})

    def test_author_receives_only_the_assigned_reminder(self):
        tree = library(scenario('A'))
        tree.nodes['S'] = Requirement('S', 'Sidebar', '', 'R', scenarios=[scenario('B', 'Close the dialog.')])
        with TemporaryDirectory() as folder, patch.object(acceptance, 'units', return_value=[('F',['F']), ('S',['S'])]), \
                patch.object(llm, 'ask_text', return_value=1) as writer:
            acceptance.generate(tree, Path(folder), None, workers=1)
        self.assertEqual(writer.call_count, 2)
        calls = {call.args[2]: call.args[:2] for call in writer.call_args_list}
        system, assigned = calls['acceptance:F']
        self.assertEqual(system, calls['acceptance:S'][0])
        for term in ('Named entry in A', 'withDirectVisit'):
            self.assertIn(term, assigned)
            self.assertNotIn(term, calls['acceptance:S'][1])

    def test_direct_samples_keep_different_targets_and_sign_in_paths_but_remain_bounded(self):
        tree = library(scenario('FIRST'), scenario('DUPLICATE'), scenario('GUEST', 'Open the "Preview" page.'),
                       scenario('OTHER', 'The reader opens "Change requests".'), scenario('LIMIT', 'Visit Shelf.'))
        self.assertEqual(entry.direct_scenarios(tree), {'FIRST', 'GUEST', 'OTHER'})
        for action in ['The visitor opens the form and types a name.', 'Save, then open the report.',
                       'The editor clicks "Save", and opens the report.',
                       'The editor opens a report, deletes it, and opens its folder.', 'Open the report if available.']:
            self.assertFalse(entry.direct_scenarios(library(scenario('A', action))), action)
        for outcome in ['No detail page is displayed.', 'The heading is missing.',
                        'The page title is unavailable.', 'A forbidden error heading is visible.']:
            self.assertFalse(entry.direct_scenarios(library(scenario('A', result=outcome))), outcome)

    def test_reopening_needs_repeated_wording_under_one_requirement_and_actor(self):
        back = scenario('BACK', 'The reader returns home, reopens "Preview", and selects a shelf.')
        first = scenario('FIRST', 'The reader opens Preview.')
        tree = library(first, back)
        second = scenario('SECOND', 'The reader opens the "Preview" page, then selects a shelf.')
        tree.nodes['S'] = Requirement('S', 'Other', '', 'R', scenarios=[second])
        self.assertNotIn('landing overview', entry.route_note(tree))
        tree.nodes['S'].scenarios.clear()
        tree.nodes['F'].scenarios.append(second)
        self.assertIn('"Preview" (FIRST, BACK)', entry.route_note(tree))
        self.assertIn('Never publish unlisted', entry.route_note(tree))
        self.assertEqual(entry.actions(tree), [])
        for action in ['The writer opens Preview.', OPEN, 'Open Preview.', 'The reader opens Preview if available.']:
            second['steps'][0]['When'] = action
            self.assertNotIn('landing overview', entry.route_note(tree), action)


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached TypeScript')
class EntryFieldReview(unittest.TestCase):
    def test_existing_scans_only_one_advisory_no_change_to_coverage_or_core(self):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('provide cached ARC_TEST_APP_MODULES')
        tree = library(scenario('A'))
        spec = free_scaffold.spec(tree)
        with TemporaryDirectory() as directory, patch.object(config, 'WEB_PROFILE', 'full'):
            root = Path(directory)
            (root/'node_modules').symlink_to(Path(modules).resolve())
            file = root/'frontend/src/Form.tsx'
            file.parent.mkdir(parents=True)
            src = 'export function View(){return <main><select aria-label="Preview"/>{EXTRA}</main>}'
            file.write_text(src.replace('{EXTRA}', ''))
            def scan():
                return contract.check(root, spec, tree, openings=entry_paths.named_entries(tree))
            before = contract.check(root, spec, tree)
            after = scan()
            self.assertIn('Form.tsx:1', after.pop('opening_review')[0])
            self.assertEqual(after, before)
            for phase in ('build', 'repair'):
                ctx = Context(SimpleNamespace(free=True, tree=tree, spec=spec, output=root, revision=0), phase)
                hook_rules.names_baseline(ctx)
                self.assertIn('A opens a same-named entry', hook_rules.dialog_feedback(ctx).note)
                self.assertIsNone(hook_rules.dialog_feedback(ctx))
            initial = {'passed':0, 'total':1, 'exit':1, 'tests':{'A':{'passed':False}}}
            with patch.object(agent, '_agent_choice', side_effect=llm.ToolsUnsupported('offline')) as choose:
                agent.run(root, spec, tree, initial, {}, lambda:1000)
            prompt = '\n'.join(m['content'] for m in choose.call_args.args[0])
            self.assertEqual(prompt.count('Form.tsx:1 renders a combobox'), 1)
            with patch.object(config, 'WEB_PROFILE', 'core'):
                self.assertNotIn('opening_review', scan())
            for extra in ['<a href="/view">Preview</a>', '<button>Preview</button>', '<input aria-label="Preview"/>']:
                file.write_text(src.replace('{EXTRA}', extra))
                self.assertNotIn('opening_review', scan(), extra)
