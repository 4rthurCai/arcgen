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
    def test_record_opening_is_scoped_and_does_not_invent_an_accessible_name(self):
        record = scenario('ITEM', 'The reader opens the visible "North" map entry.',
                          given='The atlas has a map titled `North`.')
        seeded = scenario('OLD', 'The reader signs in and opens the seeded route entry.',
                          given='The guide includes an accessible route entry.')
        tree = library(record, seeded)
        tree.nodes['R'].text = ''
        self.assertEqual(entry_paths.record_entries(tree), ['ITEM', 'OLD'])
        self.assertEqual(entry_paths.named_entries(tree), {})
        self.assertIn('Record entries (ITEM, OLD)', entry.route_note(tree))
        self.assertIn('no listing permission', entry.route_note(tree))
        self.assertNotIn('contextual shortcuts', entry.route_note(tree))
        self.assertEqual(entry.actions(tree), [])
        self.assertEqual(entry.direct_scenarios(tree), set())
        self.assertEqual(entry.instructions(tree, author=True), '')
        for given in ['A drawer named "North" contains a map.', 'A map named "north" is present.',
                      'No map titled "North" exists.', 'Example: a map titled "North".',
                      'Seed prerequisites:\n{"text": "A map titled `North`."}']:
            record['steps'][0]['Given'] = given
            self.assertEqual(entry_paths.record_entries(library(record)), [], given)
        for action in ['The reader edits and opens the seeded route entry.',
                       'The reader opens the route entry if accessible.',
                       'The reader opens the seeded invoice entry.']:
            seeded['steps'][0]['When'] = action
            self.assertEqual(entry_paths.record_entries(library(seeded)), [], action)

    def test_only_record_author_gets_the_opening_check(self):
        tree = library(scenario('A', 'Open the visible index entry.', given='There is a visible index entry.'))
        tree.nodes['S'] = Requirement('S', 'Reader', '', 'R', scenarios=[scenario('B', 'Close the dialog.')])
        with TemporaryDirectory() as folder, patch.object(acceptance, 'units', return_value=[('F',['F']), ('S',['S'])]), \
                patch.object(llm, 'ask_text', return_value=1) as writer:
            acceptance.generate(tree, Path(folder), None, workers=1)
        calls = {call.args[2]: call.args[:2] for call in writer.call_args_list}
        system, assigned = calls['acceptance:F']
        self.assertIn('Record entry in A', assigned)
        self.assertIn('Do not assume an overview or a route', assigned)
        self.assertNotIn('Record entry in', calls['acceptance:S'][1])
        self.assertEqual(system, calls['acceptance:S'][0])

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

    def test_list_independence_does_not_imply_url_access(self):
        action = 'The reader opens the visible "North" map.'
        outcome = 'The detail view shows the "North" heading, coordinates, and a pin or trail.'
        rule = 'Detail pages and reloads must work independently of earlier list navigation.'
        tree = library(scenario('MAP', action, outcome), scenario('SECOND', action, outcome))
        tree.nodes['R'].text = rule
        tree.nodes['F'].text = 'Support both views; ' + rule
        tree.nodes['S'] = Requirement('S', 'Shelf', '', 'R', scenarios=[scenario('THIRD', action, outcome)])
        self.assertEqual(entry.direct_routes(tree), {})
        self.assertEqual(entry.direct_scenarios(tree), set())
        self.assertEqual(entry.independent_details(tree), {'MAP'})
        self.assertEqual(entry.actions(tree), [])
        source = requirements.prompt(tree)
        with TemporaryDirectory() as folder, patch.object(acceptance, 'units', return_value=[('F',['F']), ('S',['S'])]), \
                patch.object(llm, 'ask_text', return_value=1) as writer:
            acceptance.generate(tree, Path(folder), None, workers=1)
        calls = {call.args[2]: call.args[:2] for call in writer.call_args_list}
        system, assigned = calls['acceptance:F']
        self.assertEqual(system, calls['acceptance:S'][0])
        self.assertIn('withDirectVisit', assigned)
        self.assertIn('List-independent detail in MAP', assigned)
        self.assertIn('Only if the source supports URL access', assigned)
        self.assertNotIn('both entry paths apply', assigned)
        self.assertNotIn('withDirectVisit', calls['acceptance:S'][1])
        self.assertEqual(requirements.prompt(tree), source)
        self.assertIn('a pin or trail', source)
        tree.nodes['R'].text = ROUTES
        self.assertEqual(entry.independent_details(tree), set())
        self.assertEqual(entry.direct_scenarios(tree), {'MAP'})
        tree.nodes['F'].text = ''
        self.assertEqual(entry.direct_scenarios(tree), set())

    def test_shared_titles_do_not_hide_other_parents_or_prerequisites(self):
        def same(sid, scope):
            return scenario(sid, 'Open "Atlas".', 'The Atlas heading and place are visible.',
                            f'The selected collection is {scope}.')
        tree = library(same('A', 'East'), same('B', 'East'), same('C', 'West'))
        self.assertEqual(entry.direct_scenarios(tree), {'A', 'C'})
        tree.nodes['F'].scenarios.extend([scenario('X'), scenario('Y', 'Open "Star".')])
        tree.nodes['OTHER'] = Requirement('OTHER', 'Photos', '', 'R', scenarios=[same('Z', 'East')])
        self.assertEqual(entry.direct_scenarios(tree), {'A', 'X', 'Z'})
        self.assertEqual(entry.actions(tree), [])
        tree = library(scenario('ONE', 'Open "East" and open "Atlas".'),
                       scenario('SPACE', 'Open "East"  and open  "Atlas".'),
                       scenario('TWO', 'Open "West" and open "Atlas".'))
        self.assertEqual(entry.direct_scenarios(tree), {'ONE', 'TWO'})

    def test_direct_only_record_does_not_imply_a_listing(self):
        tree = library(scenario('READ', 'Open the "North" map entry.',
                               given='A map titled "North" exists. The reader has a direct link but no list access.'))
        tree.nodes['R'].text = ''
        advice = entry.route_note(tree)
        self.assertIn('Existence grants no listing permission', advice)
        self.assertNotIn('contextual shortcuts', advice)
        self.assertEqual(entry.actions(tree), [])

    def test_detail_read_requires_explicit_independence_and_a_positive_identity(self):
        rule = 'Detail pages must work independently of prior list navigation.'
        action = 'The reader opens the "Rain or Snow" map.'
        result = 'The map detail displays the title heading.'
        tree = library(scenario('A', action, result))
        tree.nodes['R'].text = ''
        tree.nodes['S'] = Requirement('S', 'Other', rule, 'R', scenarios=[])
        for unrelated in ['', 'Example: ' + rule, 'Maps survive reload.', 'Use directly openable maps.',
                          'Unless offline, ' + rule, rule.replace('must', 'might'), json.dumps(rule)]:
            tree.nodes['F'].text = unrelated
            self.assertEqual(entry.independent_details(tree), set(), unrelated)
        tree.nodes['F'].text = rule
        self.assertEqual(entry.independent_details(tree), {'A'})
        for act in [action + ' Save.', 'Create a map and open the detail.', 'Open an edit dialog.',
                    'Open a new map.', 'Open the map if authorized.', 'Open the map and rename it.']:
            tree.nodes['F'].scenarios = [scenario('A', act, result)]
            self.assertEqual(entry.independent_details(tree), set(), act)
        for outcome in ['The list shows the title heading.', 'The map detail shows a heading or an error.',
                        'The detail may show a heading.', 'The detail shows no heading.',
                        'The detail shows the heading, and a message if unavailable.',
                        'The detail shows a title.', 'The detail displays a heading, and no controls.']:
            tree.nodes['F'].scenarios = [scenario('A', action, outcome)]
            self.assertEqual(entry.independent_details(tree), set(), outcome)

    def test_independent_visits_have_a_shared_limit_and_leave_unrelated_features_alone(self):
        tree = library()
        tree.nodes['R'].text = ''
        for key in ['A', 'B', 'C']:
            tree.nodes[key] = Requirement(key, key, 'Detail views must load without previous list navigation.',
                'R', scenarios=[scenario(key, 'The reader signs in and opens the drawing.',
                                         'The drawing detail view has the drawing heading.')])
        self.assertEqual(entry.independent_details(tree), {'A', 'B'})
        tree.nodes['B'].text = 'Detail views must load after previous list navigation.'
        self.assertEqual(entry.independent_details(tree), {'A', 'C'})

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
        self.assertIn('permits previews', entry.route_note(tree))
        self.assertIn('active records per parent', entry.route_note(tree))
        self.assertIn('listing rights for the current viewer', entry.route_note(tree))
        self.assertIn('check identity at the destination', entry.route_note(tree))
        self.assertIn('Never publish unlisted', entry.route_note(tree))
        self.assertEqual(entry.actions(tree), [])
        for action in ['The writer opens Preview.', OPEN, 'Open Preview.', 'The reader opens Preview if available.']:
            second['steps'][0]['When'] = action
            self.assertNotIn('landing overview', entry.route_note(tree), action)

    def test_visible_first_opening_advice_needs_a_matching_heading_and_return_scope(self):
        back = scenario('BACK', 'The reader returns home, reopens "Gallery", and selects a shelf.')
        sample = scenario('MAP', 'The reader opens the visible "North" map entry.', 'The heading is "North".')
        tree = library(scenario('A', 'The reader opens Gallery.'),
                       scenario('B', 'The reader opens Gallery and selects a shelf.'), back, sample)
        note = entry.instructions(tree)
        self.assertIn('visible openings (MAP)', note)
        self.assertIn('Keep required intermediate steps', note)
        self.assertIn('permits previews', note)
        self.assertEqual(entry.actions(tree), [])
        self.assertNotIn('visible openings', entry.instructions(tree, author=True))
        with patch.dict(sample['steps'][0], Then='The heading is "South".'):
            self.assertNotIn('visible openings', entry.instructions(tree))
        with patch.dict(sample['steps'][0], When='The reader opens the "North" map entry.'):
            self.assertNotIn('visible openings', entry.instructions(tree))
        tree.nodes['F'].scenarios.remove(sample)
        tree.nodes['S'] = Requirement('S', 'Separate gallery', '', 'R', scenarios=[sample])
        self.assertNotIn('visible openings', entry.instructions(tree))
        del tree.nodes['S']
        tree.nodes['F'].scenarios.append(sample)
        tree.nodes['R'].text = ''
        self.assertNotIn('visible openings', entry.instructions(tree))

    def test_author_checks_the_same_opening_and_return_without_requiring_a_home_list(self):
        tree = library(scenario('FIRST', 'The reader opens Preview.'),
                       scenario('SECOND', 'The reader opens Preview and reads an article.'),
                       scenario('BACK', 'The reader returns home and reopens Preview.'))
        tree.nodes['G'] = Requirement('G', 'Other', '', 'R', scenarios=[scenario('OTHER')])
        original = requirements.prompt(tree)
        self.assertEqual(entry.repeated_entries(tree, entry.return_journeys(tree)), [('Preview', 'FIRST', 'BACK')])
        with TemporaryDirectory() as folder, patch.object(acceptance, 'units', return_value=[('F',['F']), ('G',['G'])]), \
                patch.object(llm, 'ask_text', return_value=1) as writer:
            acceptance.generate(tree, Path(folder), None, workers=1)
        received = {call.args[2]: call.args[:2] for call in writer.call_args_list}
        self.assertEqual(set(received), {'acceptance:F', 'acceptance:G'})
        selected = [a for _, a in received.values() if 'Repeated entry in' in a]
        self.assertEqual(len(selected), 1)
        self.assertIn('Repeated entry in FIRST, BACK.', selected[0])
        self.assertIn('When discovery is unspecified', selected[0])
        self.assertIn('Never assume a global list', selected[0])
        self.assertTrue(all('Repeated entry in' not in s for s, _ in received.values()))
        self.assertEqual(requirements.prompt(tree), original)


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
