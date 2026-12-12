"""Role contracts use original requirements, not generated specs or incidental source strings."""

from pathlib import Path
import unittest

from arcgen import contract, requirements, wording
from arcgen.requirements import Requirement, Tree


def tree_with(text):
    return Tree('ROOT', {'ROOT': Requirement('ROOT', 'App', '', None, children=['FEATURE']),
        'FEATURE': Requirement('FEATURE', 'Feature', text, 'ROOT')})


class RoleContractTest(unittest.TestCase):
    def test_named_options_keep_existing_ids_and_require_option_semantics(self):
        tree = tree_with('An option named "Express" selects delivery. '
                         'Options with accessible names "Air" and "Rail" choose transport. '
                         'An option named "Add destination: <name>" creates a destination. '
                         'A button named "Continue" advances. The "Return" link goes back. '
                         'No option named "Legacy" is offered. '
                         'An option named "Retired" is hidden by default. '
                         'An option named "Disabled" must not appear. '
                         'Options named "Old air" and "Old rail" are hidden. '
                         'An option named "Experimental" might be offered. '
                         'An option named "Custom" is optional. '
                         'An option named "Internal" must remain hidden. '
                         'A delivery option named "Dispatch now" is a button. '
                         'An optional option named "Optional" can be supplied. '
                         'Use a button or option named "Either". '
                         '"Insurance" and "Tracking" options are available.')
        tree.nodes['FEATURE'].scenarios = [{'steps': [
            {'When': 'The user selects the "Insurance" option.'}]}]
        pairs = contract.index(tree)
        self.assertEqual([(cid, p['name'], p['role']) for cid, p in pairs.items()], [
            ('FEATURE:1', 'Continue', 'button'), ('FEATURE:2', 'Return', 'link'),
            ('FEATURE:3', 'Insurance', 'option'), ('FEATURE:4', 'Express', 'option'),
            ('FEATURE:5', 'Air', 'option'), ('FEATURE:6', 'Rail', 'option'),
            ('FEATURE:7', 'Add destination: <name>', 'option')])
        evidence = [{'file': 'Delivery.tsx', 'tag': 'button', 'role': 'button', 'names': ['Express']}]
        self.assertEqual(contract.evaluate_free(tree, evidence)['statuses']['FEATURE:4'], 'wrong_role')
        evidence[0]['role'] = 'option'
        self.assertEqual(contract.evaluate_free(tree, evidence)['statuses']['FEATURE:4'], 'present')
        self.assertIn('option named "Express"', contract.declared_in(tree, pairs['FEATURE:4']))

    def test_same_option_name_retains_each_requirement_owner(self):
        tree = tree_with('An option named "Standard" selects a delivery service. '
                         'An option named "Standard" is repeated in this description.')
        tree.nodes['OTHER'] = Requirement('OTHER', 'Other',
            'An option named "Standard" selects print quality.', 'ROOT')
        tree.nodes['EXPLICIT'] = Requirement('EXPLICIT', 'Explicit',
            '"Standard"(role=option). An option named "Standard" selects size.', 'ROOT')
        pairs = contract.index(tree)
        self.assertEqual([(cid, p['name'], p['role']) for cid, p in pairs.items()], [
            ('EXPLICIT:1', 'Standard', 'option'), ('FEATURE:1', 'Standard', 'option'),
            ('OTHER:1', 'Standard', 'option')])

    def test_explicit_search_roles_do_not_replace_same_name_text_fields(self):
        tree = tree_with('The top field has searchbox role and accessible name “Find”. '
                         'The text box named “Find” is in the picker. A search box named “Filter records” is local. '
                         'The control has button role and the accessible name “Apply”. '
                         'No searchbox named “Legacy” is shown. Use a textbox or searchbox named “Either”.')
        pairs = contract.index(tree)
        self.assertEqual([(p['role'], p['name']) for p in pairs.values()],
                         [('textbox', 'Find'), ('searchbox', 'Filter records'),
                          ('searchbox', 'Find'), ('button', 'Apply')])
        evidence = [{'file': 'Picker.tsx', 'tag': 'input', 'names': ['Find'], 'role': 'textbox'}]
        self.assertEqual(contract.evaluate_free(tree, evidence)['statuses']['FEATURE:3'], 'wrong_role')
        evidence.append({'file': 'Layout.tsx', 'tag': 'input', 'names': ['Find'], 'role': 'searchbox'})
        self.assertEqual(contract.evaluate_free(tree, evidence)['statuses']['FEATURE:3'], 'present')

    def test_quoted_name_before_role_preserves_older_ids_and_skips_alternatives(self):
        tree = tree_with('The overview offers a visible “Work queue” link. '
                         'The `Open` tab returns to the queue. A "Send" button saves the item. '
                         'A dialog named "Review" appears. Do not add a "Ghost" link. '
                         'The "Old" button must not appear. Provide the "Choice" link or button. '
                         'The "Archived" link must be hidden. The "Later" tab should be absent. '
                         'Omit the "Cancel" tab. When there is no selection, show the "Choose" button. '
                         'Do not offer a placeholder, but do show the "Save" button. '
                         'Choose the "Duplicate" menu item. Read the "Limit" text box. '
                         'An input file content in JSON string notation is "the \\"Test\\" link".')
        self.assertEqual([(cid, p['name'], p['role']) for cid, p in contract.index(tree).items()], [
            ('FEATURE:1', 'Review', 'dialog'), ('FEATURE:2', 'Work queue', 'link'),
            ('FEATURE:3', 'Open', 'tab'), ('FEATURE:4', 'Send', 'button'),
            ('FEATURE:5', 'Choose', 'button'), ('FEATURE:6', 'Save', 'button'),
            ('FEATURE:7', 'Duplicate', 'menuitem'), ('FEATURE:8', 'Limit', 'textbox'),
        ])
        for cid, fragment in [('FEATURE:2', '“Work queue” link'), ('FEATURE:3', '`Open` tab')]:
            self.assertIn(fragment, contract.declared_in(tree, contract.index(tree)[cid]))

    def test_quoted_role_declarations_preserve_old_ids_and_literal_names(self):
        tree = tree_with('A dialog named "Options", with combo boxes labeled "From" and "To". '
                         'The ARIA grid role, has the accessible name "Daily Grid". '
                         'A button is named "Edit <id>". No button named "Gone" is shown. '
                         'Provide a link or button named "Alternative". "Old"(role=button). '
                         'A text box labeled "Mixed Case" accepts arbitrary text.')
        tree.nodes['FEATURE'].scenarios = [{'steps': [{'Then': 'There is no dialog named "Removed".'}]}]
        self.assertEqual([(p['role'], p['name']) for p in contract.index(tree).values()],
            [('button', 'Old'), ('dialog', 'Options'), ('combobox', 'From'), ('combobox', 'To'),
             ('grid', 'Daily Grid'), ('button', 'Edit <id>'), ('textbox', 'Mixed Case')])

    def test_named_records_require_a_positive_outcome_in_the_declared_collection(self):
        tree = tree_with('"Review queue"(role=region), "Archive"(role=button).')
        for outcome, expected in [
            ('Saved; Review queue contains exactly those two named records.', {'Review queue': 'S'}),
            ('The "Review queue" lists a named record.', {'Review queue': 'S'}),
            ('Review queue contains exactly 0 named records.', {}),
            ('Review queue can display named records.', {}),
            ('Review queue shows named records if available.', {}),
            ('Archive lists five named records.', {}),
        ]:
            with self.subTest(outcome=outcome):
                tree.nodes['FEATURE'].scenarios = [{'id': 'S', 'steps': [{'Then': outcome}]}]
                self.assertEqual(contract.named_record_scopes(tree), expected)
        tree.nodes['FEATURE'].scenarios = [{'id':'S', 'steps':[{'Then':'Done.',
            'thEn':'Review queue lists a named record.'}]}]
        self.assertEqual(contract.named_record_scopes(tree), {'Review queue':'S'})

    def test_visible_readout_captions_require_a_single_aligned_reference(self):
        tree = tree_with('"Queued"(role=status), "Running"(role=status), "Completion count"(role=status).')
        node = tree.nodes['FEATURE']
        node.images = [{'reference': 'board.png'}]
        evidence = [{'file': 'Panel.tsx', 'line': i, 'names': [name], 'readout': {'group': 10, 'caption': name}}
            for i, name in enumerate(['Queued', 'Running', 'Completion count'], 1)]
        descriptions = {'board.png': {'elements': ["Metrics: 'Queued 4', 'Running 2', 'Finished 10'"]}}
        def findings():
            return contract.caption_problems(tree, descriptions, evidence)
        self.assertIn("shows 'Finished'", findings()[0])
        evidence[-1]['readout']['caption'] = 'Finished'
        self.assertEqual(findings(), [])
        evidence[-1]['readout']['caption'] = 'Completion count'
        node.images.append({'reference': 'summary.png'})
        descriptions['summary.png'] = {'readout_groups': [['Queued', 'Running', 'Completion count']]}
        self.assertEqual(findings(), [])
        node.images.pop()
        evidence[-1]['readout']['group'] = 20
        self.assertEqual(findings(), [])

    def test_extracts_roles_names_unicode_punctuation_and_steps(self):
        tree = tree_with('Use "Create Group"(role=button), "Group list" (role=region), '
            '\u201cTitle\u201d\uff08role=textbox\uff09; plain "not annotated" is ignored.')
        tree.nodes['FEATURE'].scenarios = [{'steps': [{'Then': 'Display "Saved"(role=status).'}]}]
        self.assertEqual([(p['name'], p['role']) for p in contract.extract(tree)],
            [('Create Group', 'button'), ('Group list', 'region'), ('Title', 'textbox'), ('Saved', 'status')])
        self.assertTrue(all(p['requirement'] == 'FEATURE' for p in contract.extract(tree)))

    def test_shared_context_lists_source_states_and_placeholder_items_for_every_module(self):
        tree = tree_with('Each note is a "{title}"(role=region) with "Open {title}"(role=button). The selected '
            'action exposes current=true; Toggle reports expanded=false.')
        tree.nodes['FEATURE'].scenarios = [{'steps': [{'Then': 'Toggle reports expanded=true.'}]}]
        self.assertEqual(contract.state_values(tree), {'current': ['true'], 'expanded': ['false', 'true']})
        self.assertEqual([p['name'] for p in contract.shared_items(tree)], ['{title}'])
        context = contract.shared_context(tree)
        self.assertIn('aria-current: use exactly "true"', context)
        self.assertIn('"{title}"(role=region) from FEATURE: EVERY module', context)
        self.assertEqual(contract.shared_context(tree_with('"Save"(role=button)')), '(none)')

    def test_return_destination_does_not_invent_a_heading_or_truncate_a_multiword_name(self):
        tree = tree_with('"Cancel"(role=button) returns to Recipez without saving. "Save"(role=button) returns to '
            '"Item list"(role=region). Logging out returns to Global navigation, "Global navigation" stays.')
        tree.nodes['FEATURE'].scenarios = [{'steps': [{'Then': 'Recipez list returns with no entry.'}]}]
        tree.nodes['FEATURE'].text += ' Undo returns to In Progress. The page has "Recipez archive"(role=heading).'
        pairs = contract.index(tree)
        self.assertEqual([(p['id'], p['name'], p['role']) for p in pairs.values()], [
            ('FEATURE:1', 'Cancel', 'button'), ('FEATURE:2', 'Save', 'button'),
            ('FEATURE:3', 'Item list', 'region'), ('FEATURE:4', 'Recipez archive', 'heading')])
        self.assertIn('action', wording.names(tree)['Recipez'])
        self.assertIn('action', wording.names(tree)['In Progress'])

    def test_sample_extracts_only_explicitly_labeled_controls(self):
        tree = requirements.load(Path(__file__).resolve().parents[1] / 'input')
        pairs = contract.extract(tree)
        self.assertEqual([(p['requirement'], p['role']) for p in pairs],
                         [('REQ-2','checkbox'), ('REQ-2','button'), ('REQ-3','button'), ('REQ-4','button')])
        self.assertEqual([p['name'] for p in pairs[1:]], ['Next step', 'LOGIN', 'Logout'])

    def test_region_heading_requires_destination_screenshot_and_matching_link(self):
        tree = tree_with('Clicking "Recipes"(role=link) on the page displays "Recipe list"(role=region).')
        node = tree.nodes['FEATURE']
        node.images = [{'page':'recipes', 'reference':'view.png'}]
        evidence = [{'file':'Page.tsx', 'line':8, 'role':'region', 'tag':'section', 'names':['Recipe list']},
            {'file':'Page.tsx', 'line':9, 'role':'heading', 'tag':'h1', 'names':['Recipe list'], 'region_names':['Recipe list']}]
        check = lambda title: contract.title_problems(tree, {'view.png':{'page_heading':title}}, evidence)
        self.assertIn('Page.tsx:9', check('Recipes')[0])
        for title in (None, '', 'A particular recipe'):
            self.assertEqual(check(title), [])
        evidence[1]['names'] = ['Recipes']
        self.assertEqual(check('Recipes'), [])
        evidence[1]['names'] = ['Recipe list']
        node.text += ' The page displays "Recipe list"(role=heading).'
        self.assertEqual(check('Recipes'), [])

    def test_parent_assignment_and_checklist_keep_exact_case(self):
        tree = tree_with('"Create Group"(role=button) and "Create Group"(role=button)')
        self.assertEqual(len(contract.extract(tree)), 2)
        self.assertEqual(len(contract.for_module(tree, {'requirements': ['ROOT']})), 1)
        self.assertIn('"Create Group" (role=button)', contract.checklist(tree, {'requirements': ['FEATURE']}))

    def test_wrong_role_missing_and_dynamic_are_separate(self):
        tree = tree_with('"Create Group"(role=button), "Group list"(role=region), '
            '"Save"(role=button), "{group name}"(role=link)')
        module = {'id': 'groups', 'requirements': ['FEATURE'], 'pages': [{'component': 'GroupPage',
            'ui': {cid: 'groups' for cid in contract.index(tree)}}]}
        evidence = [
            {'file': 'frontend/src/pages/GroupPage.tsx', 'names': [], 'import_path': '../components/groups/Form'},
            {'file': 'frontend/src/components/groups/Form.tsx', 'tag': 'Link', 'role': 'link', 'names': ['Create Group']},
            {'file': 'frontend/src/components/groups/Form.tsx', 'tag': 'button', 'role': 'button', 'names': [], 'dynamic': True},
            {'file': 'frontend/src/components/groups/Form.tsx', 'tag': 'Form', 'role': None, 'names': [], 'prop_names': ['Save']},
            {'file': 'frontend/src/components/groups/Form.tsx', 'tag': 'Link', 'role': 'link', 'names': [], 'dynamic': True},
            # An unrelated module cannot satisfy a missing region.
            {'file': 'frontend/src/components/other/List.tsx', 'tag': 'section', 'role': 'region', 'names': ['Group list']},
        ]
        result = contract.evaluate({'modules': [module]}, tree, evidence)
        self.assertEqual(result['counts'], {'pairs': 4, 'present': 0, 'missing': 1,
            'wrong_role': 1, 'unverified': 2, 'unmapped': 0, 'missing_widgets': 0})
        self.assertEqual(len(result['problems']['groups']), 2)

    def test_shared_layout_names_are_not_duplicated_in_every_module(self):
        tree = tree_with('"Sign in"(role=link)')
        module = {'id': 'groups', 'requirements': ['FEATURE'], 'pages': [{'component': 'GroupPage',
            'ui': {cid: 'groups' for cid in contract.index(tree)}}]}
        result = contract.evaluate({'modules': [module]}, tree, [
            {'file': 'frontend/src/components/Layout.tsx', 'role': 'link', 'names': ['Sign in']}])
        self.assertEqual(result['counts']['present'], 1)

    def test_wrapper_text_and_labels_need_runtime_evidence(self):
        tree = tree_with('A “Review” button. The “Account” textbox. A “Leave” link.')
        evidence = [{'tag': 'Action', 'names': ['Review'], 'wrapper_labels': ['Review'], 'role': None},
                    {'tag': 'Field', 'names': [], 'wrapper_labels': ['Account'], 'role': None},
                    {'file': 'page.tsx', 'tag': 'button', 'names': ['Leave'], 'role': 'button'}]
        self.assertEqual(list(contract.evaluate_free(tree, evidence)['statuses'].values()),
                         ['unverified', 'unverified', 'wrong_role'])
        evidence.append({'tag': 'input', 'names': ['Account'], 'role': 'textbox'})
        self.assertEqual(list(contract.evaluate_free(tree, evidence)['statuses'].values()),
                         ['unverified', 'present', 'wrong_role'])

    def test_literal_options_need_evidence_of_a_rendered_option(self):
        tree = tree_with('The "Local delivery" option selects local service.')
        evidence = [{'tag': 'Chooser', 'names': [], 'option_labels': ['Local delivery']}]
        self.assertEqual(contract.evaluate_free(tree, evidence)['counts']['missing'], 1)
        evidence.append({'tag': 'option', 'role': 'option', 'names': [], 'dynamic': True})
        self.assertEqual(contract.evaluate_free(tree, evidence)['counts']['unverified'], 1)

    def test_free_findings_identify_static_evidence_and_quote_source_placement(self):
        tree = tree_with('Inside the dispatch dialog, the "Ship" button confirms the order. '
                         'The "History" link opens previous shipments.')
        evidence = [{'file': 'page.tsx', 'line': 9, 'tag': 'button', 'role': 'button', 'names': ['History']}]
        report = contract.evaluate_free(tree, evidence)
        missing, wrong = report['problems']['app']
        self.assertIn('no statically resolved JSX name', missing)
        self.assertIn('Source excerpt: Inside the dispatch dialog', missing)
        self.assertIn('wrong_role', wrong)
        self.assertIn('page.tsx:9 <button> role=button', wrong)
        self.assertEqual(report['statuses'], {'FEATURE:1': 'missing', 'FEATURE:2': 'wrong_role'})

    def test_rendered_widget_and_helper_count_only_on_their_host_page(self):
        tree = tree_with('"Group list"(role=region)')
        modules = [{'id': 'groups', 'requirements': ['FEATURE'], 'pages': []},
            {'id': 'home', 'requirements': [], 'pages': [
            {'component': 'HomePage', 'ui': {'FEATURE:1': 'groups'}, 'widgets': [
                {'module': 'groups', 'component': 'GroupListWidget', 'requirements': ['FEATURE']}]},
            {'component': 'OtherPage', 'ui': {'FEATURE:1': 'groups'}, 'widgets': [
                {'module': 'groups', 'component': 'OtherListWidget', 'requirements': ['FEATURE']}]}]}]
        evidence = [{'file': 'frontend/src/pages/HomePage.tsx', 'names': [],
            'import_path': '../components/groups/GroupListWidget'},
            {'file': 'frontend/src/components/groups/GroupListWidget.tsx', 'names': [],
                'import_path': './List'},
            {'file': 'frontend/src/components/groups/List.tsx', 'names': ['Group list'], 'role': 'region'}]
        result = contract.evaluate({'modules': modules}, tree, evidence)
        self.assertEqual(result['counts']['present'], 1)
        self.assertEqual(result['counts']['missing'], 1)
        self.assertEqual(result['counts']['missing_widgets'], 1)
        self.assertIn('OtherPage', result['problems']['groups'][0])
        result = contract.evaluate({'modules': modules}, tree, evidence[1:])
        self.assertEqual(result['counts']['missing'], 2)

    def test_sibling_confirmation_button_does_not_hide_wrong_detail_link(self):
        tree = tree_with('"New Shelf"(role=button), "Edit"(role=button), '
            '"Delete"(role=button), "Cancel"(role=button)')
        pages = [{'component': 'DetailPage', 'ui': {f'FEATURE:{n}': 'groups' for n in [1, 2, 3]}},
            {'component': 'ConfirmPage', 'ui': {'FEATURE:4': 'groups'}}]
        module = {'id': 'groups', 'requirements': ['FEATURE'], 'pages': pages}
        evidence = [{'file': 'frontend/src/pages/DetailPage.tsx', 'tag': 'Link', 'role': 'link', 'names': [name]}
            for name in ['New Shelf', 'Edit', 'Delete']]
        evidence += [{'file': 'frontend/src/pages/ConfirmPage.tsx', 'tag': 'button', 'role': 'button',
            'names': ['New Shelf', 'Edit', 'Delete']},
            {'file': 'frontend/src/pages/ConfirmPage.tsx', 'tag': 'Link', 'role': 'link', 'names': ['Cancel']},
            {'file': 'frontend/src/pages/DetailPage.tsx', 'tag': 'button', 'role': 'button', 'names': ['Cancel']}]
        result = contract.evaluate({'modules': [module]}, tree, evidence)
        self.assertEqual(result['counts']['wrong_role'], 4)
        self.assertEqual(result['counts']['present'], 0)

    def test_lists_and_favorites_on_other_pages_do_not_count(self):
        tree = tree_with('"Page list"(role=region), "Chapter list"(role=region), '
            '"Favorite"(role=button), "Unfavorite"(role=button)')
        module = {'id': 'entries', 'requirements': ['FEATURE'], 'pages': [
            {'component': 'EntryPage', 'ui': {cid: 'entries' for cid in contract.index(tree)}},
            {'component': 'OtherPage', 'ui': {}}]}
        evidence = [{'file': 'frontend/src/pages/EntryPage.tsx', 'role': 'region', 'names': ['Pages']}]
        evidence += [{'file': 'frontend/src/pages/OtherPage.tsx', 'role': p['role'], 'names': [p['name']]}
            for p in contract.index(tree).values()]
        result = contract.evaluate({'modules': [module]}, tree, evidence)
        self.assertEqual(result['counts']['missing'], 4)

    def test_binding_validation_rejects_unmapped_unknown_and_wrong_owner(self):
        tree = tree_with('"Create Group"(role=button)')
        page = {'component': 'HomePage'}
        value = {'modules': [{'id': 'groups', 'requirements': ['FEATURE'], 'pages': []},
            {'id': 'home', 'requirements': [], 'pages': [page]}]}
        self.assertIn('not bound', contract.binding_problems(value, tree)[0])
        page['ui'] = {'FEATURE:1': 'home', 'invented': 'home'}
        errors = ' '.join(contract.binding_problems(value, tree))
        self.assertIn('does not belong', errors)
        self.assertIn('unknown contract', errors)
        page['ui'] = {'FEATURE:1': 'groups'}
        self.assertIn('needs a widget', contract.binding_problems(value, tree)[0])
        page['widgets'] = [{'module': 'groups', 'component': 'CreateWidget', 'requirements': ['FEATURE']}]
        self.assertEqual(contract.binding_problems(value, tree), [])
