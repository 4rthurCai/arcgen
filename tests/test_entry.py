"""Shared entry contracts come from explicit home-page actions and named landmarks."""
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from arcgen import acceptance, agent, browser_check, build_context, entry, free_scaffold, llm, requirements
from arcgen.requirements import Requirement, Tree


def source_tree(directory, steps):
    source = {'id': 'ROOT', 'description': {'text': 'A navigation landmark named Main navigation.'},
              'scenarios': [{'id': 'OPEN', 'steps': steps}]}
    (directory / 'requirements.yaml').write_text(json.dumps(source))
    return requirements.load(directory)


class EntryTest(unittest.TestCase):
    def test_form_reentry_preserves_the_stated_browser_without_inventing_a_route(self):
        action = ('The editor clicks "Save". The editor then opens the catalog page, clicks "Edit", '
                  'enters `value? or example` in "Caption", and clicks "Edit".')
        alternate = ('Tap "Reserve", then open the ticket dialog, activate "Confirm", '
                     'fill in the seat number, tap "Confirm".')
        root = Requirement('R', 'Catalog', '', None, scenarios=[
            {'id': 'EDIT', 'steps': [{'Given': 'A fresh browser session.', 'wHen': action}]},
            {'id': 'SEAT', 'steps': [{'when': alternate}]}])
        tree = Tree('R', {'R': root})
        self.assertEqual(entry.form_reentries(tree), {'EDIT': 'Edit', 'SEAT': 'Confirm'})
        note = entry.route_note(tree)
        self.assertIn('Form re-entry (EDIT, SEAT)', note)
        self.assertIn('entry in its intended view', note)
        self.assertNotIn('value?', note)
        self.assertNotIn('home', note)
        self.assertIn(note, build_context.render_free(tree, {}))
        self.assertEqual(entry.instructions(tree, author=True), '')
        self.assertEqual(entry.return_journeys(tree), {})
        self.assertEqual(entry.actions(tree), [])
        for other in ['If allowed, ', 'Switch accounts. ', 'Sign out. ', 'In a new browser session, ',
                      'A different user takes over. ', 'Click "Log out". ', 'Example: ']:
            self.assertIsNone(entry._repeated_control(other + action), other)
        for steps in [
                [{'When': action.replace('The editor then', 'The reviewer then')}],
                [{'When': action.replace('The editor clicks', 'The reviewer clicks')}],
                [{'When': action.replace('and clicks "Edit"', 'and clicks "edit"')}],
                [{'When': action.replace('enters', 'views')}],
                [{'When': action.replace('clicks "Save"', 'clicks "Sign-out"')}],
                [{'When': action.replace('clicks "Save"', 'clicks "Edit"')}],
                [{'When': action.replace('then opens', 'never opens')}],
                [{'When': action.split(', enters')[0]}, {'When': 'Enter text and click "Edit".'}],
                [{'When': 'The file content in JSON string notation is ' + json.dumps(action)}],
                [{'When': '`' + alternate + '`'}],
                [{'When': action, 'when': alternate}], [{'Then': action}], [{'When': [action]}],
                [{'When': 'Open the form and view the saved title.'}]]:
            root.scenarios = [{'id': 'NO', 'steps': steps}]
            self.assertEqual(entry.form_reentries(tree), {}, steps)
            self.assertEqual(entry.route_note(tree), '')

    def test_independent_opening_does_not_imply_a_public_listing(self):
        root = Requirement('R', 'Maps', '', None)
        tree = Tree('R', {'R': root})
        text = 'Members use directly openable shelf, atlas, and map pages.'
        for source in [text, 'Detail pages and reloads must work independently of earlier list navigation.',
                       'Existing atlas pages can be opened directly.']:
            root.text = source
            self.assertIn('Independent opening (R)', entry.route_note(tree))
            self.assertIn('current viewer', entry.route_note(tree))
            self.assertNotIn('landing overview', entry.route_note(tree))
            self.assertEqual(entry.direct_routes(tree), {})
            self.assertEqual(entry.instructions(tree, author=True), '')
            self.assertEqual(entry.actions(tree), [])
        for source in ['Example: ' + text, 'If supported, ' + text, 'Never use directly openable map pages.',
                       'The file content in JSON string notation is ' + json.dumps(text),
                       'Existing accounts are opened directly at the counter.', 'The map survives reload.']:
            root.text = source
            self.assertEqual(entry.route_note(tree), '', source)

    def test_return_journeys_preserve_actor_and_target_without_inventing_home_actions(self):
        dual = 'Support direct navigation as well as navigation from a collection.'
        root = Requirement('R', 'Library', '', None)
        folder = Requirement('F', 'Shelves', dual, 'R')
        item = Requirement('I', 'Atlas', '', 'R')
        tree = Tree('R', {n.id:n for n in (root, folder, item)})
        for key, action in (
            ('RENAMED', 'Save a new name, return home, reopen the renamed link.'),
            ('SAME', 'The member returns to the application home page, and opens the same atlas again.'),
            ('LIST', 'The reader returns home, reopens `Maps`, and filters the list.')):
            item.scenarios.append({'id': key, 'steps': [{'wHen': action}]})
        self.assertEqual(entry.return_journeys(tree), {'RENAMED': 'I', 'SAME': 'I', 'LIST': 'I'})
        self.assertNotIn('landing overview', entry.route_note(tree))
        item.parent = 'F'
        # A common ancestor alone does not justify adding a landing summary.
        self.assertNotIn('landing overview', entry.route_note(tree))
        self.assertIn('RENAMED, SAME, LIST', build_context.render_free(tree, {}))
        self.assertEqual(entry.direct_scenarios(tree), set())
        self.assertEqual(entry.actions(tree), [])
        self.assertEqual(entry.instructions(tree, author=True), '')

    def test_return_journey_ignores_instructions_in_data_and_other_transitions(self):
        root = Requirement('R', 'Atlas', '', None)
        tree = Tree('R', {'R': root})
        action = 'Return home, reopen the collection.'
        for steps in [
            [{'Given': action}], [{'Then': action}], [{'When': action, 'WHEN': 'Close the map.'}],
            [{'When': 'Return home.'}, {'When': 'Reopen the collection.'}],
            [{'When': 'Return home and sign out if needed. Reopen the form.'}],
            [{'When': 'Return home and reopen the closed ticket.'}],
            [{'When': 'Return home and reopen the atlas using its saved URL.'}],
            [{'When': 'Return home, reopen `/library/star`.'}],
            [{'When': 'Return home and reopen the map from a bookmark.'}],
            [{'When': 'Return home and reopen the map from browser\nhistory.'}],
            [{'When': 'Enter "' + action + '" in the text area.'}],
            [{'When': 'Unless offline, ' + action}], [{'When': 'Reload the collection.'}],
            [{'When': 'Return home and click Reopen.'}]]:
            root.scenarios = [{'id': 'X', 'steps': steps}]
            self.assertEqual(entry.return_journeys(tree), {}, steps)
            self.assertEqual(entry.route_note(tree), '')

    def test_repeated_home_journeys_do_not_create_new_home_actions(self):
        tree = Tree('R', {'R': Requirement('R', 'Guides', 'The same title can appear in separate collections.', None)})
        cases = tree.nodes['R'].scenarios
        for key in ('CATALOG', 'GUIDE'):
            cases.append({'id': key, 'steps': [{'Given': 'The visitor starts at the home page.',
                                                'When': 'Open the collection.', 'Then': 'A heading is visible.'}]})
        for author in (True, False):
            self.assertIn('promised visible on arrival', entry.instructions(tree, author=author))
        self.assertEqual(entry.actions(tree), [])
        self.assertEqual(entry.direct_scenarios(tree), set())
        cases.pop()
        self.assertEqual(entry.instructions(tree), '')

    def test_ambiguous_first_step_never_certifies_a_fresh_home_action(self):
        action = 'Activate Help within Main navigation.'
        with TemporaryDirectory() as directory:
            for extra in [{'giVEN':'The user already selected a project.'}, {'WHEN':'Sign out.'}]:
                tree = source_tree(Path(directory), [{'id':'A', 'Given':'Start on the home page.',
                                                       'When':action, **extra}])
                self.assertEqual(entry.actions(tree), [])

    def test_two_entry_contract_scopes_descendants_and_avoids_layout_assertions(self):
        rule = 'These constraints apply to direct navigation as well as navigation from a folder.'
        root = Requirement('R', 'Workspace', '', None)
        action = {'When':'The visitor opens the report.', 'Then':'The page displays the report heading.'}
        area = Requirement('A', 'Reports', rule, 'R', scenarios=[{'id':'WRITE', 'steps':[
            {**action, 'When':'The user saves a draft and opens the report.'}]}])
        detail = Requirement('B', 'Detail', '', 'A', scenarios=[{'id':sid, 'steps':[action]} for sid in ('OPEN', 'NEXT')])
        other = Requirement('C', 'Settings', '', 'R', scenarios=[{'id':'CONFIGURE', 'steps':[action]}])
        tree = Tree('R', {n.id:n for n in (root, area, detail, other)})
        self.assertEqual(entry.direct_scenarios(tree), {'OPEN'})
        self.assertIn('no previous page state', entry.instructions(tree))
        self.assertIn('Follow the stated discovery path', entry.instructions(tree))
        self.assertIn('does not grant listing permission', entry.instructions(tree))
        self.assertIn('while unrelated content loads', entry.instructions(tree))
        self.assertIn('observe then expect on the same link', entry.instructions(tree))
        self.assertIn('Wait for access checks', entry.instructions(tree))
        self.assertEqual(entry.instructions(tree, author=True), '')
        self.assertEqual(entry.actions(tree), [])
        for excluded in [rule.replace('apply', 'do not apply'), 'Example: ' + rule, rule[:-1] + '?',
                         'The file content in JSON string notation is ' + json.dumps(rule)]:
            area.text = excluded
            self.assertEqual(entry.direct_scenarios(tree), set(), excluded)
            self.assertEqual(entry.route_note(tree), '')

    def test_alternative_activation_is_scoped_advice_only(self):
        root = Requirement('ROOT', 'Library', '', None)
        item = Requirement('BOOKS', 'Catalog', '', 'ROOT')
        tree = Tree('ROOT', {'ROOT': root, 'BOOKS': item})
        rule = 'Activating the thumbnail or caption opens the preview dialog.'
        for text in [rule, 'Tapping the author or portrait navigates to the profile page.',
                     'Each row has a code and a date, and clicking the code or date opens the receipt details.']:
            item.text = text
            self.assertIn('alternate activation in BOOKS', entry.instructions(tree))
            self.assertEqual(entry.instructions(tree, author=True), '')
            self.assertEqual(entry.actions(tree), [])
            self.assertEqual(entry.direct_routes(tree), {})
        for text in ['Example: ' + rule, 'If allowed, ' + rule, rule[:-1] + '?',
                     'The file content in JSON string notation is ' + json.dumps(rule),
                     'Clicking the icon opens a dialog. Select a date or day.',
                     'Selecting yes or no opens the next page.', rule.replace(' or ', '\n\nor ')]:
            item.text = text
            self.assertEqual(entry.instructions(tree), '')

    def test_revision_readback_requires_related_terms_in_one_source_passage(self):
        root = Requirement('R', 'Drafts', 'Merge changes between versions and report conflicts.', None)
        tree = Tree('R', {'R':root})
        self.assertIn('destination-only', build_context.revision_context(tree))
        root.scenarios = [{'id':'APPLY', 'steps':[{'Then':'Merged is visible.'}]},
                          {'id':'VIEW', 'steps':[{'Then':'The heading is visible.'}]}]
        self.assertEqual(build_context.merge_scenarios(tree), {'APPLY'})
        root.text = 'Merge cells. Versions may change. Display scheduling conflicts.'
        tree.nodes['F'] = Requirement('F', 'Time', 'Report scheduling conflicts.', 'R')
        self.assertEqual(build_context.revision_context(tree), '')

    def test_incoming_changes_and_line_totals_keep_distinct_source_conditions(self):
        rule = 'Merge changes between versions and report conflicts.'
        root = Requirement('R', 'Drafts', rule, None)
        tree = Tree('R', {'R': root})
        note = build_context.revision_context(tree)
        self.assertIn('empty incoming set', note)
        self.assertNotIn('blank lines', note)
        totals = 'Show an aggregate diff with additions/deletions.'
        root.text = rule + ' ' + totals
        self.assertIn('blank lines', build_context.revision_context(tree, snapshot_helper=False))
        for text in [totals, rule + ' Show additions and deletions. Files open separately.',
                     rule + ' Do not show diff additions and deletions.']:
            root.text = text
            self.assertNotIn('blank lines', build_context.revision_context(tree))

    def test_version_dependent_decisions_check_the_final_write_without_a_refresh(self):
        basic = 'A new snapshot marks notes stale and keeps the original location'
        rule = basic + ' while rechecking publication eligibility.'
        folder = Requirement('F', 'Folder', basic + '.', None)
        draft = Requirement('D', 'Draft', rule, 'F')
        tree = Tree('F', {'F': folder, 'D': draft})
        for verb in ['rechecking', 'rechecks', 'recalculates', 're-evaluates', 'recomputed']:
            draft.text = rule.replace('rechecking', verb).replace('publication ', 'publication\n')
            note = build_context.revision_context(tree, snapshot_helper=False)
            self.assertIn('retained history in D', note)
            self.assertIn('both the first and a later item', note)
            self.assertIn('atomically with that write', note)
            self.assertIn('without an intervening', note)
            self.assertEqual(build_context.render_free(tree, {}).count(note), 1)
            self.assertNotIn('mergeSnapshots', note)
        for text in [rule.replace('while', '. The editor is'), rule.replace('while', 'without'),
                     rule.replace('rechecking', 'displaying'), rule.replace('new', 'saved'),
                     'Example: ' + rule, json.dumps(rule), rule[:-1] + '?']:
            draft.text = text
            note = build_context.revision_context(tree)
            self.assertIn('retained history in F', note)
            self.assertNotIn('atomically with that write', note, text)

    def test_retained_history_is_independent_of_merge_and_does_not_invent_a_helper(self):
        rule = ('On a new version, older annotations become outdated while the archive '
                'retains their original paragraph positions.')
        root = Requirement('D', 'Documents', rule, None)
        tree = Tree('D', {'D':root})
        note = build_context.revision_context(tree)
        self.assertIn('retained history in D', note)
        self.assertNotIn('mergeSnapshots', note)
        self.assertEqual(build_context.merge_scenarios(tree), set())
        self.assertEqual(build_context.render_free(tree, {}).count(note), 1)
        root.text += '\n\nMerge changes between versions and report conflicts.'
        self.assertIn(note, build_context.revision_context(tree, snapshot_helper=False))
        self.assertIn('mergeSnapshots', build_context.revision_context(tree))
        for text in ['Example: ' + rule, 'Never ' + rule, rule.replace('outdated', 'current'),
                     rule.replace('while', '. Meanwhile'), rule.replace('older', '\n\nolder'),
                     rule.replace('version', 'month'), rule.replace('retains', 'discards'),
                     rule.replace('original', 'new'), rule[:-1] + '?', json.dumps(rule)]:
            root.text = text
            self.assertEqual(build_context.revision_context(tree), '', text)

    def test_unavailable_browser_is_distinct_from_clean_and_inapplicable(self):
        tree = requirements.load(Path(__file__).parent / 'fixtures/ctrip-home-entry')
        with TemporaryDirectory() as directory:
            out = Path(directory)
            self.assertEqual(entry.probe(out, '/', None), {})
            self.assertIn('entry_unavailable', entry.probe(out, '/', tree))
            (out / '.arcgen/harness/node_modules/@playwright/test').mkdir(parents=True)
            with patch('arcgen.checks.run', side_effect=[(124, 'timeout'), (0, '{}'), (0, '[]')]) as runner:
                self.assertIn('entry_unavailable', entry.probe(out, '/', tree, timeout=0))
                self.assertIn('entry_unavailable', entry.probe(out, '/', tree))
                self.assertIn('entry_unavailable', entry.probe(out, '/', tree))
                self.assertEqual(entry.probe(out, '/', tree), {'entry_problems': []})
                self.assertEqual(runner.call_count, 3)

    def test_prose_scopes_preserve_the_exact_independent_entry(self):
        root = Requirement('R', 'Home', 'The header is a navigation landmark named Main navigation.', None)
        given = 'The visitor is signed out on the homepage; the benchmark clock is 2030-05-01 UTC.'
        rows = [('Open', given, 'Activate Check in within Main navigation.'),
            ('Join', 'Start on the home page.', 'Click "Join"(role=link) inside "Main navigation".'),
            ('Other', given, 'Activate Check in within Side navigation.'),
            ('Later', given + ' A record has been opened.', 'Activate Details within Main navigation.'),
            ('More', given[:-1] + ' and Account is open.', 'Click Account in Main navigation.'),
            ('Maybe', given, 'If available, click Details within Main navigation.'),
            ('Signed', 'The user is signed in on the homepage.', 'Click Account in Main navigation.')]
        child = Requirement('F', 'Membership', 'A combined Check in and Join link is visible.', 'R',
            scenarios=[{'id': sid, 'steps': [{'Given': g, 'When': w}]} for sid, g, w in rows])
        tree = Tree('R', {'R': root, 'F': child})
        self.assertEqual([(x['source'], x['name'], x['roles']) for x in entry.actions(tree)],
            [('Open', 'Check in', ['link', 'button']), ('Join', 'Join', ['link'])])

    def test_equivalent_home_starts_and_separate_clauses_keep_the_entry(self):
        action = 'Activate "Help"(role=link) within Main navigation.'
        given = 'The visitor starts at the application home page in a fresh unauthenticated browser session.'
        forms = [[{'id': 'OPEN', 'Given': 'Start on the home page.', 'When': action}],
            [{'id': 'OPEN', 'Given': given, 'When': action}],
            [{'id': 'START', 'Given': given}, {'id': 'OPEN', 'When': action}],
            [{'id': 'START', 'keyword': 'Given', 'content': given},
             {'id': 'OPEN', 'keyword': 'When', 'content': action}],
            [{'Given': given, 'When': action, 'references': ['Queue']}],
            [{'Given': given, 'references': [r'\ref[image](HOME)']}, {'When': action}],
            [{'Given': given}, {'When': action, 'references': ['Queue']}],
            [{'keyword': 'Given', 'content': given, 'references': []},
             {'keyword': 'When', 'content': action, 'references': [r'\ref[requirement](A)']}]]
        with TemporaryDirectory() as directory:
            expected = None
            for steps in forms:
                with self.subTest(steps=steps):
                    tree = source_tree(Path(directory), steps)
                    source = requirements.prompt(tree)
                    targets = entry.actions(tree)
                    self.assertEqual(targets, [{'scope': ['navigation', 'Main navigation'],
                        'name': 'Help', 'roles': ['link'], 'source': 'OPEN'}])
                    instruction = entry.instructions(tree)
                    if expected is None:
                        expected = instruction
                    self.assertEqual(instruction, expected)
                    self.assertEqual(requirements.prompt(tree), source)

    def test_opaque_or_conflicting_references_do_not_authorize_home_inference(self):
        given = {'Given': 'Start on the home page.'}
        action = {'When': 'Activate Help within Main navigation.'}
        with TemporaryDirectory() as folder:
            for extra in [{'references': r} for r in [None, 'Queue', [False], [' '], [{'condition':'active'}]]] + [
                    {'references': ['Queue'], 'condition': 'only if signed in'},
                    {'references': ['Queue'], 'REFERENCES': ['Other']}]:
                for steps in [[given | action | extra], [given | extra, action], [given, action | extra]]:
                    with self.subTest(steps=steps):
                        self.assertEqual(entry.actions(source_tree(Path(folder), steps)), [])

    def test_initial_repair_retains_landmark_and_name_once(self):
        steps = [{'Given': 'Start on the homepage.', 'references': ['Queue']},
                 {'When': 'Click "Help"(role=link) within Main navigation.'}]
        with TemporaryDirectory() as folder:
            root = Path(folder)
            tree = source_tree(root, steps)
            note = entry.instructions(tree)
            self.assertIn("navigation 'Main navigation', 'Help' (link)", note)
            build = build_context.render_free(tree, {})
            initial = {'passed':0, 'total':1, 'exit':1, 'tests':{'OPEN':{'passed':False}}}
            for session in (None, {'messages':[{'role':'system','content':'Build'}, {'role':'user','content':build}]}):
                with self.subTest(fresh=session is None), patch.object(
                        agent, '_agent_choice', side_effect=llm.ToolsUnsupported('offline')) as choose:
                    agent.run(root, free_scaffold.spec(tree), tree, initial, {}, lambda:1000, session)
                    self.assertEqual(choose.call_count, 1)
                    self.assertEqual(sum(m['content'].count(note) for m in choose.call_args.args[0]), 1)

    def test_split_entry_does_not_skip_changed_state_or_conditions(self):
        given = 'Start on the home page.'
        action = {'id': 'OPEN', 'When': 'Activate Help within Main navigation.'}
        starts = [
            {'Given': 'The visitor starts at the application home page in a fresh authenticated browser session.'},
            {'Given': 'The visitor starts at the home page and signs in.'},
            {'Given': 'The user is signed in on the homepage.'},
            {'Given': given, 'When': 'Open another page.'},
            {'Given': given, 'Then': 'The account page opens.'},
            {'Given': given, 'condition': 'Only after signing in'},
        ]
        cases = [[start, action] for start in starts] + [
            [dict(action, Given=given, condition='When authenticated')],
            [{'Given': given}, {}, action],
            [{'Given': given}, {'When': 'Sign in.'}, action],
            [{'Given': given}, dict(action, Given='The account page is open.')],
            [{'Given': given}, dict(action, condition='When authenticated')],
            [{'Given': given}, {'When': 'If available, activate Help within Main navigation.'}],
            [{'Given': given}, {'When': 'Activate Help within Other navigation.'}],
        ]
        with TemporaryDirectory() as directory:
            for steps in cases:
                with self.subTest(steps=steps):
                    self.assertEqual(entry.actions(source_tree(Path(directory), steps)), [])


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for Chromium integration')
class EntryBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = TemporaryDirectory()
        cls.addClassCleanup(scratch.cleanup)
        cls.output = Path(scratch.name)
        acceptance.setup(cls.output)
        if existing := os.getenv('ARC_TEST_HARNESS'):
            for name in ('node_modules', 'browsers'):
                (cls.output / '.arcgen/harness' / name).symlink_to(Path(existing) / name, target_is_directory=True)
        elif not browser_check.install(cls.output)['ok']:
            raise RuntimeError('Could not install Chromium for the entry regression tests')

    def test_archived_signed_out_navigation(self):
        fixtures = Path(__file__).resolve().parent / 'fixtures/ctrip-home-entry'
        tree = requirements.load(fixtures)
        self.assertEqual([t['name'] for t in entry.actions(tree)], ['Log in', 'Register'])
        for run, missing in [('75ba40767c76', []), ('aecb36d83b68', ['SCN-REQ-1.2-01'])]:
            with self.subTest(run=run):
                issues = entry.probe(self.output, (fixtures / f'{run}.html').as_uri(), tree)['entry_problems']
                self.assertEqual([issue.split(':', 1)[0] for issue in issues], missing, issues)

    def test_seed_metadata_preserves_literal_home_action_and_later_precondition(self):
        given = 'Start on the home page.\nSeed prerequisites:\n- inventory: []'
        steps = [{'Given':given, 'When':'Activate "Seed prerequisites"(role=link) within Main navigation.'}]
        tree = source_tree(self.output, steps)
        page = self.output / 'seed-entry.html'
        for label, count in [('Seed prerequisites', 0), ('Guide prerequisites', 1)]:
            with self.subTest(label=label):
                page.write_text('<nav aria-label="Main navigation"><a href="/setup">' + label + '</a></nav>')
                result = entry.probe(self.output, page.as_uri(), tree)
                self.assertEqual(len(result['entry_problems']), count, result)
        steps[0]['Given'] += '\nThe visitor has signed in and opened the editor.'
        conditional = source_tree(self.output, steps)
        self.assertEqual(entry.actions(conditional), [])
        self.assertEqual(entry.probe(self.output, page.as_uri(), conditional), {})

    def test_browser_requires_the_scoped_name_and_the_declared_navigation_role(self):
        root = Requirement('R', 'Arrival', 'A navigation landmark named Main navigation. '
            'Check in navigation opens the arrival form.', None, scenarios=[{'id': 'Arrival', 'steps': [
                {'Given': 'Start on the homepage.', 'When': 'Activate Check in within Main navigation.'}]}])
        tree = Tree('R', {'R': root})
        page = self.output / 'index.html'
        html = ('<a href="/outside">Check in</a><nav aria-label="Main navigation">'
            '<a href="/combined">Check in and Join</a>{}</nav>')
        page.write_text(html.format('<button>Check in</button>'))
        findings = entry.probe(self.output, page.as_uri(), tree)['entry_problems']
        self.assertEqual(len(findings), 1)
        self.assertIn('link named exactly "Check in", found 0', findings[0])
        self.assertIn('Check in and Join', findings[0])
        page.write_text(html.format('<a href="/arrival">Check in</a>'))
        self.assertEqual(entry.probe(self.output, page.as_uri(), tree), {'entry_problems': []})

    def test_equivalent_source_forms_check_the_same_real_home_controls(self):
        given = 'The visitor starts at the application home page in a fresh unauthenticated browser session.'
        action = 'Activate "Help"(role=link) within Main navigation.'
        page = self.output / 'entry.html'
        for steps in [[{'Given': given, 'When': action}], [{'Given': given}, {'When': action}],
                      [{'Given': given}, {'When': action, 'references': ['Queue']}]]:
            tree = source_tree(self.output, steps)
            for controls, count in [('<a href="/help">Help</a>', 1),
                                    ('<button>Help</button>', 0),
                                    ('<a href="/help">Help</a><a href="/other">Help</a>', 2)]:
                with self.subTest(steps=steps, count=count):
                    page.write_text('<a href="/outside">Help</a><nav aria-label="Main navigation">'
                                    + controls + '</nav>')
                    result = entry.probe(self.output, page.as_uri(), tree)
                    self.assertIn('entry_problems', result)
                    if count == 1:
                        self.assertEqual(result['entry_problems'], [])
                    else:
                        self.assertEqual(len(result['entry_problems']), 1)
                        self.assertIn('link named exactly "Help", found ' + str(count), result['entry_problems'][0])
