"""Source-only spelling, scoped browser observations and checkpoint selection."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from arcgen import acceptance, browser_check, contract, free_scaffold, requirements, scenario_checks, source_copy, source_locators, wording
from arcgen.agent_tools import Tools
from arcgen.requirements import Requirement, Tree


def source():
    prose = ('"Account"(role=navigation) contains "My Items"(role=link). '
        '"Quick list"(role=navigation) contains "My items"(role=link). '
        'Information management → My Items. The code reads "(+12)". Choose "Station"(role=button).')
    return Tree('R', {'R': Requirement('R', 'Account', prose, None, scenarios=[{'id': 'S',
        'steps': [{'Given': 'Use the code "(+12)".'}]}])})


def outcome_source():
    tree = source()
    descriptions = [
        ('V', '"Stockroom"(role=dialog) offers storage bins.',
            'Inspect the bin.', 'Stockroom dialog contains a "Bin Z4" button showing "3 available".'),
        ('D', '"Help"(role=dialog) displays its illustration and heading.',
            'Open Help.', 'Help (dialog) displays Guide image/heading.'),
        ('P', '"Options"(role=region) offers "Day pass ($4.50) 2 uses" and "Week pass ($11.00) 7 uses".',
            'Inspect Options.', 'The "Options" region shows Day $4.50/2 uses and Week $11.00/7 uses.'),
        ('Q', '"Location"(role=textbox) has a list headed "Matches" with "Hill (山)"(role=button).',
            'Enter hill in Location, choose Hill (山), then repeat with 山 and choose the same suggestion.',
            'Each query shows Matches and exactly one Hill (山) button; choosing it sets Location to canonical Hill.'),
        ('F', '"Submit revision"(role=button) shows the error "Revision rejected." for an invalid revision.',
            'Click Submit revision, then reload.', 'Revision rejected. appears; the previous revision remains after reload.'),
        ('M', 'Saving the record shows Duplicate entry. for an existing item.',
            'Save and return to the list.', 'Duplicate entry. appears.'),
        ('O', 'Sort controls order "Dispatch"(role=region). The list has listitems named "Parcel {id}".',
            'Click Priority.', 'The displayed order is B9, A2.'),
        ('T', 'Each item code in the table is independently identifiable visible text.',
            'Run the search.', '2 results appear with exactly X17 and X29; Item ID/Lane columns are visible.')]
    for sid, prose, when, then in descriptions:
        tree.nodes['R'].children.append(sid)
        tree.nodes[sid] = Requirement(sid, sid, prose, 'R', scenarios=[{'id':sid, 'steps':[{'When':when, 'Then':then}]}])
    return tree


class SourceCopyTest(unittest.TestCase):
    def test_upload_payload_keeps_exact_bytes_out_of_ui_constants(self):
        payload = 'É,0001\r\n"two, fields","Multi\nline"\r\n'
        given = 'The input file uses UTF-8. Its exact content in JSON string notation is ' + json.dumps(payload) + '.'
        node = Requirement('R', 'Documents', '', None, scenarios=[
            {'id': 'UPLOAD', 'steps': [{'Given': given + ' The page shows "Ready!".'}]}])
        tree = Tree('R', {'R': node})
        values = [value for _, _, value in requirements.file_literals(given)]
        self.assertEqual(values, [payload])
        self.assertEqual(list(requirements.file_literals('The alert shows its exact content in JSON string notation is "OK".')), [])
        self.assertIn(given, requirements.prompt(tree))
        self.assertEqual(set(wording.names(tree)), {'Ready!'})
        entries = source_copy.catalog(tree)
        self.assertEqual([p['name'] for p in entries.values()], ['Ready!'])
        compiled = source_locators.compile_test('sourceText("UPLOAD:file")', entries, {}, file_inputs={'UPLOAD:file': values[0]})
        self.assertEqual(json.loads(compiled).encode(), payload.encode())

    def test_author_index_groups_only_identical_role_spelling_and_parent(self):
        name = 'Open | "稿"'
        button = {'role':'button', 'name':name}
        entries = {'A:1':button, 'B:1':dict(button, requirement='B'),
            'B:2':dict(button, name=name.lower()), 'B:3':dict(button, role='link'),
            'B:1@1':dict(button, scope='B:2'), 'B:1@2':dict(button, scope='C:1'),
            'B:text1':{'name':name}, 'Other ID:1':button, 'C:4':dict(button, role='text')}
        rendered = source_copy.test_index(entries)
        quoted = json.dumps(name, ensure_ascii=False)
        self.assertEqual(rendered.splitlines(), [
            f'A:1 button {quoted} | ["Other ID:1"]', f'B:1 button {quoted}',
            'B:2 button ' + json.dumps(name.lower(), ensure_ascii=False),
            f'B:3 link {quoted}', f'B:1@1 button {quoted} B:2', f'B:1@2 button {quoted} C:1',
            f'B:text1 text {quoted}', f'C:4 text {quoted}'])
        self.assertEqual(source_copy.test_index({}), '')

    def test_image_visibility_uses_the_complete_name_in_its_own_scenario(self):
        tree = source()
        node = tree.nodes['R']
        node.text = 'The header shows a North Star logo. Images expose those names.'
        node.scenarios = [{'id': 'S', 'steps': [{'Then': 'The North Star logo is visible.'}]},
                          {'id': 'T', 'steps': [{'Given': 'The North Star logo is visible.'}]}]
        names = source_locators.named_images(tree)
        self.assertEqual(names, {'S': {'North Star': 'North Star logo'}})
        image = "getByRole('img', {name: 'North Star', exact: true})"
        visible = "await expect(page.getByRole('banner')." + image + ").toBeVisible();"
        case = "test('S homepage', async ({page}) => {\n  " + visible + "\n});"
        def compile_case(body):
            return source_locators.compile_test(body, {}, {}, image_names=names)
        self.assertEqual(compile_case(case), case.replace(image, 'getByRole("img", {name: "North Star logo", exact: true})'))
        for other in [case.replace('S homepage', 'T homepage'), case.replace('toBeVisible', 'not.toBeVisible'),
                      case.replace('img', 'link'), case.replace("'North Star'", '/North Star/'),
                      'async function helper(page) { ' + visible + ' }']:
            self.assertEqual(compile_case(other), other)
        self.assertNotIn('North Star logo', source_locators.compile_test(case,
            {'R:1': {'role': 'img', 'name': 'North Star'}}, {}, image_names=names))
        for extra in [' Its alt text is North Star.', ' It has alt="North Star".',
                      ' It also shows a North Star illustration.']:
            node.text += extra
            node.scenarios[0]['steps'][0]['Then'] = 'The North Star logo and North Star illustration are visible.'
            self.assertEqual(source_locators.named_images(tree), {})
            node.text = node.text.removesuffix(extra)
        node.text = node.text.split(' Images')[0]
        self.assertEqual(source_locators.named_images(tree), {})
        node.text = 'The panel contains "North Star illustration"(role=img).'
        self.assertEqual(source_locators.named_images(tree), {'S': {'North Star': 'North Star illustration'}})
        node.scenarios[0]['steps'][0]['Given'] = 'Use the preview with alternative text "North Star".'
        self.assertEqual(source_locators.named_images(tree), {})

    def test_menu_inspection_needs_the_same_entry_in_the_outcome(self):
        node = Requirement('N', 'Workspace', '', None)
        tree = Tree('N', {'N':node})
        step = {'When':'Open Actions, inspect the menu, then choose Export.', 'Then':'The menu offers Export; Downloads opens.'}
        node.scenarios = [{'id':'action', 'steps':[step]}]
        self.assertEqual(scenario_checks.from_tree(tree), {'action':[{'actionScope':'menu','entry':'Export'}]})
        step['Then'] = 'The menu offers Export history; Downloads opens.'
        self.assertEqual(scenario_checks.from_tree(tree), {})
        step.update(When='If open, inspect the menu, then choose Export.', Then='The menu offers Export.')
        self.assertEqual(scenario_checks.from_tree(tree), {})

    def test_collection_example_requires_a_record_template_roles_and_local_membership(self):
        prose = ('"Incoming"(role=region) contains Cold storage, with a status per bin. '
            'Bin records are uniquely named "Bin {key}". Another bin is "Bin A1"(role=row or group).')
        node = Requirement('N', 'Depot', prose, None)
        tree = Tree('N', {'N':node})
        step = {'Then':'Incoming contains Cold storage with its current temperature.'}
        node.scenarios = [{'id':'bins','steps':[step]}]
        self.assertEqual(scenario_checks.from_tree(tree), {'bins':[{'scope':['region','Incoming'],
            'recordName':'Bin Cold storage','recordRoles':['group','row']}]})
        for change in [prose.replace('Bin A1','Rack A1'), prose.replace('Cold storage,','Dry storage,'),
                       prose + ' Other records are named "Pallet {id}".']:
            node.text = change
            self.assertEqual(scenario_checks.from_tree(tree), {})

    def test_surviving_identity_requires_a_source_record_and_initial_data(self):
        tree = outcome_source()
        node = tree.nodes['T']
        node.text = 'Rows can be selected. Names in records are independently identifiable visible text.'
        step = node.scenarios[0]['steps'][0]
        step.update(Given='The list contains team_blue and team_red.', When='Delete the red team.',
            Then='The red team disappears and team_blue remains visible.')
        self.assertEqual(scenario_checks.from_tree(tree)['T'], [{'remainingRowText':'team_blue'}])
        for text in ('If protected, team_blue remains visible.', 'team_blue remains visible before leaving.',
                     'team_green remains visible.', 'The summary remains visible.'):
            step['Then'] = text
            self.assertNotIn('T', scenario_checks.from_tree(tree))
        step['Then'] = 'team_blue remains visible.'
        node.text += ' "team_blue"(role=button) opens settings.'
        self.assertNotIn('T', scenario_checks.from_tree(tree))

    def test_persisted_value_uses_explicit_transition_and_unique_named_table(self):
        tree = outcome_source()
        node = tree.nodes['T']
        node.text = 'Confirm changes the ticket to closed.'
        tree.nodes['R'].text = 'The "Review queue" table has headers "Number", "State", and "Owner".'
        step = node.scenarios[0]['steps'][0]
        step.update(When='Confirm, then reload.', Then='B9 is closed in Review queue and remains closed after reload.')
        reload = {'reload':True}
        self.assertEqual(scenario_checks.from_tree(tree)['T'], [reload, {'columns':['Number','State','Owner'],
            'rowId':'B9','value':'closed'}])
        for text in ('B9 might be closed in Review queue and remains closed after reload.',
                     'B9 is closed in Review queue and remains open after reload.',
                     'B9 is closed in Other and remains closed after reload.'):
            step['Then'] = text
            self.assertEqual(scenario_checks.from_tree(tree)['T'], [reload])
        step['Then'] = 'B9 is closed in Review queue and remains closed after reload.'
        node.text += ' The "Review queue" table has headers "Number" and "Date".'
        self.assertEqual(scenario_checks.from_tree(tree)['T'], [reload])

    def test_row_value_preserves_source_case_and_needs_the_identified_row(self):
        tree = outcome_source()
        node = tree.nodes['T']
        node.text = 'The table has "Code" and "Priority" columns. A17 is an urgent shipment.'
        step = node.scenarios[0]['steps'][0]
        step.update(When='Inspect the A17 row.', Then='Code and Priority columns are visible; A17 has urgent priority.')
        self.assertEqual(scenario_checks.from_tree(tree)['T'], [{'columns':['Code','Priority'], 'rowId':'A17','value':'urgent'}])
        for change in ('A17 has any priority.', 'A17 has urgent status.', 'A17 has Urgent priority.', 'B42 has urgent priority.'):
            step['Then'] = 'Code and Priority columns are visible; ' + change
            self.assertNotIn('T', scenario_checks.from_tree(tree))

    def test_visible_record_order_requires_role_scope_and_complete_membership(self):
        tree = outcome_source()
        node = tree.nodes['O']
        node.text = '"Dispatch"(role=region). Each parcel article shows its code as independently identifiable visible text.'
        step = node.scenarios[0]['steps'][0]
        step['When'] = 'Click Priority inside Dispatch, then click again.'
        toggle = 'The first order is A2 then B9; the second is B9 then A2, retaining both parcels.'
        direct = 'Dispatch shows exactly B9 then A2 by priority.'
        expected = [{'scope':['region','Dispatch'], 'recordRole':'article', 'visibleOrder':['B9','A2']}]
        for valid in (toggle, direct):
            step['Then'] = valid
            self.assertEqual(scenario_checks.from_tree(tree)['O'], expected)
        for invalid in (direct + ' Then navigate home.', 'If ready, ' + direct, direct.replace('exactly ', ''),
                        direct.replace('Dispatch', 'Archive'), direct.replace('B9', 'A2'),
                        toggle.replace('second is B9', 'second is C3'), toggle.replace('both', 'some')):
            step['Then'] = invalid
            self.assertNotIn('O', scenario_checks.from_tree(tree))
        step['Then'] = toggle
        step['When'] = 'Click on Priority.'
        self.assertNotIn('O', scenario_checks.from_tree(tree))
        step['Then'] = direct
        node.text += ' "Archive"(role=list) is also present.'
        self.assertNotIn('O', scenario_checks.from_tree(tree))
        node.text = '"Dispatch"(role=region) contains visible parcel IDs.'
        self.assertNotIn('O', scenario_checks.from_tree(tree))

    def test_order_needs_explicit_sequence_scope_and_record_identity(self):
        tree = outcome_source()
        node = tree.nodes['O']
        def outcome():
            return scenario_checks.from_tree(tree).get('O')
        check = [{'scope':['region','Dispatch'], 'recordRole':'listitem', 'nameParts':['Parcel ', ''], 'orderedIds':['B9','A2']}]
        self.assertEqual(outcome(), check)
        scope, _, identity = node.text.partition('. ')
        node.text = scope
        tree.nodes['R'].text += ' ' + identity
        self.assertIsNone(outcome())
        step = node.scenarios[0]['steps'][0]
        step['references'] = [r'\ref[requirement](R)']
        self.assertEqual(outcome(), check)
        for text in ['B9 and A2 remain visible.', 'The visible order is B9, B9.',
                     'If priority applies, the visible order is B9, A2.']:
            step['Then'] = text
            self.assertIsNone(outcome())

    def test_order_without_reference_needs_matching_collection_and_complete_membership(self):
        tree = outcome_source()
        node = tree.nodes['O']
        node.text = 'The priority control orders "Dispatch"(role=region).'
        description = ('The dashboard shows "Dispatch"(role=region); the queue contains exactly A2 and B9. '
            'Queue entries are listitems named "Parcel {id}".')
        sibling = Requirement('Queue', 'Queue', description, node.parent)
        tree.nodes[sibling.id] = sibling
        tree.nodes[node.parent].children.append(sibling.id)
        def order():
            return scenario_checks.from_tree(tree).get('O')
        self.assertEqual(order(), [{'scope':['region','Dispatch'], 'recordRole':'listitem',
            'nameParts':['Parcel ', ''], 'orderedIds':['B9','A2']}])
        node.text = node.text.replace('role=region', 'role=listbox')
        sibling.text = description.replace('role=region', 'role=listbox').replace('listitems named', 'options named')
        self.assertEqual(order()[0]['recordRole'], 'option')
        node.text = node.text.replace('role=listbox', 'role=region')
        for wrong in [description.replace('Dispatch', 'Backlog'), description.replace('B9.', 'B90.'),
                description.replace('A2 and B9.', 'A2, B9 and C7.'), description.replace('A2 and B9.', 'A2 and b9.'),
                description.replace('; the queue', '. A separate queue'),
                description.replace('; the queue', '; if the queue'),
                description.replace('queue contains', 'queue never contains'),
                description + ' The page also shows "Backlog"(role=list).',
                description + ' Other rows named "Crate {id}" follow.']:
            with self.subTest(wrong=wrong):
                sibling.text = wrong
                self.assertIsNone(order())
        sibling.text = description
        tree.nodes['Q'].text = description.replace('Parcel {id}', 'Crate {id}')
        self.assertIsNone(order())
        tree.nodes['Q'].text = ''
        sibling.parent = 'Q'
        self.assertIsNone(order())

    def test_only_explicit_landmark_actions_become_checks(self):
        node = Requirement('N', 'Workspace', 'Clicking "Work list"(role=link) in navigation opens a list. '
            'The "Tools"(role=button) opens a menu.', None)
        tree = Tree('N', {'N':node})
        actions = {
            'placed':'Click the Work list navigation link and inspect the list.',
            'explicit':'Tap the Tools button inside the toolbar.',
            'opener':'Click the Tools menu button.',
            'alternative':'Click the Work list navigation link or use search.',
            'destination':'Click the Tools button and open navigation.',
            'different':'Click the Work list archive navigation link.',
        }
        node.scenarios = [{'id': sid, 'steps': [{'When': when}]} for sid, when in actions.items()]
        self.assertEqual(scenario_checks.from_tree(tree), {
            'placed':[{'actionScope':'navigation','control':['link','Work list']}],
            'explicit':[{'actionScope':'toolbar','control':['button','Tools']}]})

    def test_named_action_requires_its_source_placement_and_unambiguous_owner(self):
        node = Requirement('N', 'Review', 'Select "Archive"(role=button) in Review tools to finish.', None)
        owner = Requirement('R', 'Toolbars', 'The "Review tools"(role=toolbar) stays visible.', None)
        tree = Tree('R', {'R':owner, 'N':node})
        node.scenarios = [{'id':'A','steps':[{'When':'Open the record and click Archive in Review tools.'}]}]
        self.assertEqual(scenario_checks.from_tree(tree)['A'],
            [{'actionScope':'toolbar', 'scopeName':'Review tools', 'control':['button','Archive']}])
        owner.text += ' "Review tools"(role=region) lists the tools.'
        self.assertEqual(scenario_checks.from_tree(tree), {})
        owner.text = '"Review tools"(role=toolbar).'
        node.text = 'Select "Archive"(role=button) in Review tools settings to finish.'
        self.assertEqual(scenario_checks.from_tree(tree), {})

    def test_header_action_needs_a_positive_declaration_and_one_table_in_scope(self):
        root = Requirement('R', '', '"Inventory"(role=table).', None)
        node = Requirement('N', '', 'Each column header contains a link named "Arrange <column name>".', 'R')
        node.scenarios = [{'id':'A', 'steps':[{'When':'Arrange the records.', 'Then':'Records are ordered.'}]}]
        tree = Tree('R', {'R': root, 'N': node})
        self.assertEqual(scenario_checks.from_tree(tree), {'A':[{'headerOwner':['table', 'Inventory'], 'headerKind':'column',
            'role':'link', 'prefix':'Arrange ', 'suffix':''}]})
        root.text = ('Open a table named "Inventory". Do not show a table named "Shelves". '
                     'The table named "Vault" must be hidden. The table named "History" may appear.')
        self.assertEqual([(p['role'], p['name']) for p in contract.index(tree).values()
                          if p['role'] == 'table'], [('table', 'Inventory')])
        root.text += ' "Lookup"(role=grid).'
        self.assertEqual(scenario_checks.from_tree(tree), {})
        root.text = '"Inventory"(role=table).'
        node.text = 'If space permits, each column header contains a link named "Arrange <column name>".'
        self.assertEqual(scenario_checks.from_tree(tree), {})

    def test_record_search_requires_its_own_field_and_query(self):
        node = Requirement('N', '', 'Search supplies using the depot "Find stock" field. Searches are scoped to the current depot.', None)
        node.scenarios = [{'id':'A','steps':[{'When':'A clerk searches for `amber`.'}]},
                          {'id':'B','steps':[{'When':'A clerk opens the results.'}]}]
        tree = Tree('N', {'N':node})
        self.assertEqual(scenario_checks.from_tree(tree), {'A':[{'searchOwner':'depot','field':'Find stock','query':'amber'}]})
        original = node.text
        node.text = original.replace('are scoped', 'are not scoped')
        self.assertEqual(scenario_checks.from_tree(tree), {})
        node.text = original
        node.scenarios.append({'id':'G','steps':[{'When':'The clerk searches for "amber" in the site-wide field.'}]})
        self.assertNotIn('G', scenario_checks.from_tree(tree))
        node.text = node.text.replace('using the', 'without using the')
        self.assertEqual(scenario_checks.from_tree(tree), {})
        node.text = 'Searches are scoped to the current depot.'
        self.assertEqual(scenario_checks.from_tree(tree), {})

    def test_checked_landmark_scopes_only_its_immediately_following_source_click(self):
        entries = {'P': {'name':'Review tools','role':'toolbar'}, 'C': {'name':'Archive','role':'button'}}
        outcomes = {'A':[{'actionScope':'toolbar','scopeName':'Review tools','control':['button','Archive']}]}
        check = "  await expect(page.bySource('P')).toBeVisible();\n"
        click = "  await page.getByRole('button', {name:'Archive'}).click();\n"
        chained = 'getByRole("toolbar", {name: "Review tools", exact: true}).getByRole("button"'
        def compile_body(body, sid='A'):
            return source_locators.compile_test("test('" + sid + " review', async ({page}) => {\n" + body + "});",
                entries, {}, outcomes)
        self.assertIn(chained, compile_body(check + click))
        self.assertIn(chained, compile_body(check.replace("bySource('P')", "getByRole('toolbar', {name:'Review tools'})")
            + click.replace("getByRole('button', {name:'Archive'})", "bySource('C')")))
        self.assertNotIn(chained, compile_body(check + click, 'B'))
        self.assertNotIn(chained, compile_body(check + '  await otherStep();\n' + click))
        self.assertNotIn(chained, compile_body(check + click.replace('page.', 'other.')))

    def test_scenario_outcomes_keep_scope_format_and_query_order(self):
        checks = scenario_checks.from_tree(outcome_source())
        self.assertEqual(checks['D'], [{'scope': ['dialog', 'Help'], 'child': [role, 'Guide']} for role in ('img', 'heading')])
        self.assertEqual(checks['P'], [{'scope': ['region', 'Options'], 'text': value}
            for value in ('Day pass ($4.50) 2 uses', 'Week pass ($11.00) 7 uses')])
        self.assertEqual(checks['Q'], [{'field':'Location', 'queries':['hill', '山'], 'choice':['button', 'Hill (山)'],
            'label':'Matches', 'heading':True, 'selected':'Hill'}])
        self.assertEqual(checks['F'], [{'message':'Revision rejected.', 'exact':True, 'after':['button','Submit revision']}, {'reload':True}])
        self.assertEqual(checks['M'], [{'message':'Duplicate entry.', 'exact':False}])
        self.assertEqual(checks['V'], [{'scope':['dialog','Stockroom'], 'child':['button','Bin Z4'], 'displayed':'3 available'}])
        self.assertEqual(checks['T'], [{'columns':['Item ID', 'Lane'], 'rowIds':['X17', 'X29']}])
        tree = outcome_source()
        tree.nodes['V'].scenarios[0]['steps'][0]['Then'] = 'Stockroom dialog shows a selected button displaying "3 available".'
        self.assertNotIn('V', scenario_checks.from_tree(tree))
        tree.nodes['M'].scenarios[0]['steps'][0]['Then'] = 'Duplicate entry. appears in both the dialog and summary.'
        self.assertTrue(scenario_checks.from_tree(tree)['M'][0]['allowRepeatedText'])
        then = '2 results appear with exactly X17 and X29; Options, Filter and Item ID/Size and weight/Lane columns are visible.'
        tree.nodes['T'].scenarios[0]['steps'][0]['Then'] = then
        self.assertEqual(scenario_checks.from_tree(tree)['T'][0]['columns'], ['Size and weight', 'Lane'])
        step = tree.nodes['T'].scenarios[0]['steps'][0]
        step['Then'] = '2 records are shown with exactly 2B and 箱3; "Code / key" and "A, B" columns are visible.'
        self.assertEqual(scenario_checks.from_tree(tree)['T'], [{'columns':['Code / key','A, B'], 'rowIds':['2B','箱3']}])
        tree.nodes['T'].scenarios[0]['steps'][0]['Then'] = 'If ready, ' + then
        self.assertNotIn('T', scenario_checks.from_tree(tree))
        tree.nodes['D'].scenarios[0]['steps'][0]['Then'] = 'The "Help" dialog contains a heading named "Guide".'
        self.assertEqual(scenario_checks.from_tree(tree)['D'], checks['D'][1:])

    def test_ambiguous_optional_and_intermediate_outcomes_are_not_enforced(self):
        tree = outcome_source()
        tree.nodes['V'].scenarios[0]['steps'][0]['Then'] = 'Stockroom dialog may contain a Z4 button showing "3 available".'
        tree.nodes['T'].scenarios[0]['steps'][0]['Then'] = '2 results appear with exactly X17 or X29; Item ID/Lane columns are visible.'
        tree.nodes['O'].scenarios[0]['steps'][0]['Then'] = 'B9 and A2 remain in the dispatch list.'
        tree.nodes['M'].scenarios.clear()
        tree.nodes['D'].scenarios[0]['steps'] += [{'Then': 'The dialog closes.'}]
        tree.nodes['P'].text += ' Another variant is "Day ticket ($4.50) 2 uses".'
        tree.nodes['Q'].scenarios[0]['steps'][0]['Then'] += ' Then navigate to checkout.'
        tree.nodes['F'].text = '"Archive"(role=region) appears when selected.'
        tree.nodes['F'].scenarios[0]['steps'][0]['Then'] = 'Archive appears and contains a list.'
        checks = scenario_checks.from_tree(tree)
        self.assertEqual(set(checks), {'P', 'F'})
        self.assertEqual(checks['F'], [{'reload':True}])
        self.assertEqual([c['text'] for c in checks['P']], ['Week pass ($11.00) 7 uses'])
        tree.nodes['P'].scenarios[0]['steps'][0]['Then'] = 'The "Options" region shows either Day $4.50 or Week $11.00.'
        self.assertEqual(scenario_checks.from_tree(tree), {'F':[{'reload':True}]})
        tree.nodes['F'].text = '"Send {item}"(role=button) shows "Item sent.".'
        tree.nodes['F'].scenarios[0]['steps'] = [{'When': 'Click Send {item}.', 'Then': 'Item sent. appears.'}]
        self.assertEqual(scenario_checks.from_tree(tree)['F'], [{'message':'Item sent.', 'exact':True}])

    def test_location_disambiguates_two_legitimate_spellings(self):
        entries = source_copy.catalog(source())
        compile_test = lambda s: source_locators.compile_test(s, entries, {'S': 'Open My Items.'})
        tail = """getByRole('link', {name:'My items'}).click()"""
        owner = """page.getByRole('navigation', {name:'Account'})."""
        for query in (owner + tail, "await page.getByRole('link', {name:'Information management'}).click(); await page." + tail,
                "page.bySource('R:2@1').click()", "page.getBySource('R:2@1').click()"):
            compiled = compile_test(query)
            self.assertIn('name: "My Items", exact: true', compiled)
            self.assertNotIn('name: "My items"', compiled)
        self.assertIn('name: "Account", exact: true', compile_test("page.bySource('R:2@1')"))
        self.assertIn('name: "Account", exact: true', compile_test("page.bySource('R:2')"))
        with self.assertRaisesRegex(ValueError, 'location requires'):
            compile_test("page.bySource('R:1').bySource('R:4')")
        with self.assertRaisesRegex(ValueError, 'location requires'):
            compile_test("await page.getByRole('link', {name:'Information management'}).click(); await page.bySource('R:4')")
        with self.assertRaisesRegex(ValueError, 'quoted constant ID'):
            compile_test('page.bySource(variable)')
        with self.assertRaisesRegex(ValueError, 'quoted constant ID'):
            compile_test('page.getBySource(variable)')
        with self.assertRaisesRegex(ValueError, 'Ambiguous'):
            compile_test("async function open(menu) { return menu." + tail + "; }")
        self.assertIn('name: "My Items"', compile_test("test('S flow', async ({page}) => {\n  await page." + tail + "\n})"))
        comments = "// page.getBySource('missing')\nconst example = \"sourceText('missing')\";"
        self.assertEqual(compile_test(comments), comments)

    def test_prose_control_lists_supply_named_browser_scopes(self):
        tree = source()
        tree.nodes['R'].text = ('Account menu is a navigation landmark exposing Home, Orders and History links; '
            'the rest are optional. The "Filter" region contains a group named "Trip type".')
        bindings = source_copy.browser_bindings(source_copy.catalog(tree))
        self.assertEqual(set(bindings), {('navigation', 'Account menu', 'link', n) for n in ('Home', 'Orders', 'History')}
            | {('region', 'Filter', 'group', 'Trip type')})

    def test_unannotated_quoted_variant_and_literal_remain_verbatim(self):
        tree = source()
        tree.nodes['R'].text = tree.nodes['R'].text.replace('"My items"(role=link)', '"My items"')
        entries = source_copy.catalog(tree)
        self.assertTrue(any(p.get('role') == 'link' and p['name'] == 'My items' for p in entries.values()))
        query = """test('S flow', async ({page}) => {\n  await page.getByText('+12').click();\n})"""
        compiled = source_locators.compile_test(query, entries, source_locators.scenario_spellings(tree))
        self.assertIn('getByText("(+12)", {exact: true})', compiled)
        self.assertEqual(source_locators.compile_test(query, entries, {}), query)
        with TemporaryDirectory() as folder:
            out = Path(folder)
            path = out / source_copy.APP_PATH
            path.parent.mkdir(parents=True)
            path.write_text(source_copy.app_file(entries))
            self.assertTrue(any('(+12)' in s for s in wording.missing(out, tree)))
            cid = next(k for k, p in entries.items() if p['name'] == '(+12)')
            (path.parent / 'Label.tsx').write_text(f'export const code = uiText["{cid}"];')
            self.assertFalse(any('(+12)' in s for s in wording.missing(out, tree)))

    def test_unresolved_binding_after_retry_only_drops_its_scenario(self):
        tree = source()
        tree.nodes['R'].scenarios.append({'id': 'T', 'steps': []})
        body = ("import {test} from '../harness/acceptance_fixture.cjs';\n"
            "test('S good', async ({page}) => { await page.bySource('R:2@1').click(); });\n"
            "test('T bad', async ({page}) => { await page.bySource('absent').click(); });\n")
        def model(system, user, label, parse, **kwargs):
            with self.assertRaisesRegex(ValueError, 'Unknown source ID'):
                parse(body)
            return parse(body)
        def listing(output, extra, target, **kwargs):
            target.write_text(json.dumps({'suites': [{'specs': [{'title': 'S good'}]}]}))
            return 0, ''
        with TemporaryDirectory() as folder, patch.object(acceptance.llm, 'ask_text', side_effect=model), \
                patch.object(acceptance, 'command', side_effect=listing):
            result = acceptance.generate(tree, Path(folder), SimpleNamespace(result=lambda: {'ok': True}))
        self.assertEqual(result['groups']['R'], {'scenarios': 2, 'listed': 1, 'removed': ['T']})

    def test_completed_flows_outweigh_missing_incidental_observations(self):
        tree = source()
        old = {'passed': 1, 'total': 3, 'tests': {'S flow': {'passed': False, 'verified_source': ['menu']},
            'A': {'passed': True}, 'B': {'passed': False}}}
        new = {'passed': 2, 'total': 3, 'tests': {'S flow': {'passed': False},
            'A': {'passed': True}, 'B': {'passed': True, 'verified_source': ['saved record']}}}
        with TemporaryDirectory() as folder, patch.object(acceptance, 'run', return_value=new):
            out = Path(folder)
            page = out / 'frontend/src/App.tsx'
            page.parent.mkdir(parents=True)
            page.write_text('original')
            state = Tools(out, free_scaffold.spec(tree), tree, old, lambda: 1000)
            state.write_file('frontend/src/App.tsx', 'more flows work')
            state.run_tests('S')
            self.assertEqual(state.best_score, 1)
            self.assertIn('earlier source observations', state.run_tests())
            self.assertEqual((state.best_score, page.read_text()), (2, 'more flows work'))
            tied = {**new, 'tests': {**new['tests'], 'B': {'passed': True}}}
            with patch.object(acceptance, 'run', return_value=tied):
                state.write_file('frontend/src/App.tsx', 'same score with less evidence')
                self.assertIn('previously verified', state.run_tests())
                self.assertEqual(page.read_text(), 'more flows work')


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 to run Chromium mutations')
class SourceBrowserTest(unittest.TestCase):
    def test_production_build_and_mutations(self):
        import shutil
        from arcgen import checks, contract, scaffold

        tree = outcome_source()
        examples = {
            'assets': 'The active inventory contains only asset numbers 7 and 42. The retired inventory is empty.',
            'library': 'The reading queue holds two editions of 预算 and one article titled 预算 / Q2, v2. An archive has its own copies.',
        }
        for sid, statement in examples.items():
            tree.nodes['R'].children.append(sid)
            tree.nodes[sid] = Requirement(sid, sid, statement, 'R', scenarios=[{'id':sid, 'steps':[{'Then':statement}]}])
        tree.nodes['R'].children.append('lots')
        tree.nodes['lots'] = Requirement('lots', 'Lots', '"Pending"(role=region). Each lot article displays its '
            'code as independently identifiable visible text.', 'R', scenarios=[{'id':'lots',
            'steps':[{'Then':'Pending shows exactly K3 then V8 by priority.'}]}])
        tree.nodes['R'].children.append('priority')
        tree.nodes['priority'] = Requirement('priority', 'Queue', 'Each lot has a "Lot" and a "Priority". K3 is urgent.',
            'R', scenarios=[{'id':'priority', 'steps':[{'When':'Inspect the K3 row.',
            'Then':'Lot and Priority headers appear, and K3 has urgent priority.'}]}])
        tree.nodes['R'].children.append('retained')
        tree.nodes['retained'] = Requirement('retained','Queue','Rows are selectable. '
            'Names are independently identifiable visible text in their records.', 'R', scenarios=[{'id':'retained',
            'steps':[{'Given':'Item team_blue is protected.', 'Then':'team_blue remains visible.'}]}])
        tree.nodes['R'].children.append('tools')
        tree.nodes['tools'] = Requirement('tools', 'Editing', 'Clicking "Adjust"(role=button) in the toolbar opens the editor.',
            'R', scenarios=[{'id':'tools', 'steps':[{'When':'Click the Adjust toolbar button.'}]}])
        tree.nodes['R'].children.extend(['exports','stock'])
        tree.nodes['exports'] = Requirement('exports','Exports','', 'R', scenarios=[{'id':'exports','steps':[{
            'When':'Click Actions, inspect the menu, then activate Export.', 'Then':'The menu contains Export; Downloads opens.'}]}])
        tree.nodes['stock'] = Requirement('stock','Storage','"Stock"(role=region) with Frozen, Ready and Dry. '
            'Storage records are uniquely named "Bin <name>". "Bin Ready"(role=group or listitem) is ready.', 'R',
            scenarios=[{'id':'stock','steps':[{'Then':'Stock contains Frozen with a temperature.'}]}])
        spec = free_scaffold.spec(tree)
        entries = spec['source_copy']
        cases = [('menu', "await expect(page.bySource('R:2@1')).toBeVisible(); await page.bySource('R:2@1').click()"),
            ('code', "await expectExactText(page.locator('output'), sourceText('R:text1'))"),
            ('cell', "await expectTextToken(page.getByRole('table', {name:'Harbors'}).getByRole('cell'), 'Q42')"),
            ('picker', "await page.getByRole('button', {name:'From'}).click(); "
                "await page.getByRole('button', {name:'To',exact:true}).click(); await page.bySource('R:5').click()")]
        # Deliberately weak authored tests: only the compiler checks each scenario's detailed postcondition.
        cases.extend((sid, "await expect(page.getByRole('main')).toBeVisible()")
            for sid in ('D', 'P', 'Q', 'T', 'V', 'O', 'lots', 'priority', 'retained'))
        cases.append(('M', "await page.getByRole('button', {name:'Save copy'}).click(); await page.reload()"))
        cases.append(('tools', "await page.getByText('Adjust', {exact:true}).click()"))
        cases.append(('exports', "await page.getByText('Export', {exact:true}).click()"))
        cases.append(('stock', "await expect(page.getByRole('region',{name:'Stock'})).toContainText('Frozen')"))
        cases.append(('F', "await page.getByText('Submit revision', {exact:true}).click(); "
            "await expect(page.getByRole('button', {name:'Try again'})).toBeVisible(); await page.reload()"))
        cases.append(('assets', "for (const [name, ids] of [['Active inventory', [7, 42]], ['Retired inventory', []]]) "
            "await expectRecordSet(page.getByRole('list', {name, exact:true}), scope => scope.getByRole('listitem'), "
            "item => item.getByRole('link'), ids)"))
        cases.append(('library', "await expectRecordSet(page.getByRole('region', {name:'Reading queue',exact:true}), "
            "scope => scope.getByRole('article'), item => item.getByRole('heading'), ['预算', '预算', '预算 / Q2, v2'])"))
        cases.append(('dispatch-order', "await expectRecordSet(page.getByRole('region',{name:'Dispatch'}), "
            "scope => scope.getByRole('listitem'), item => item, ['B9', 'A2'], {ordered:true})"))
        src = "import {test,expect,expectTextToken,expectExactText,expectRecordSet} from '../harness/acceptance_fixture.cjs';\n" + '\n'.join(
            f"test('{case} mutation', async ({{page}}) => {{ await page.goto('/'); {body}; }});" for case, body in cases)
        compiled = source_locators.compile_test(src, entries, {})
        with TemporaryDirectory() as folder:
            out = Path(folder)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            scaffold.write(out, spec)
            acceptance.setup(out)
            harness = out / '.arcgen/harness'
            if existing := os.getenv('ARC_TEST_HARNESS'):
                for name in ('node_modules', 'browsers'):
                    (harness / name).symlink_to(Path(existing).resolve() / name, target_is_directory=True)
            else:
                self.assertTrue(browser_check.install(out)['ok'])
            code, msg = checks.npm_install(out)
            self.assertEqual(code, 0, msg)
            page = out / 'frontend/src/pages/HomePage.tsx'
            happy = '''import {useState} from "react";
import {uiText} from "../lib/source-copy";
export default function HomePage(){
  const [origin, setOrigin] = useState(false);
  const [destination, setDestination] = useState(false);
  const [query, setQuery] = useState('');
  const [rejected, setRejected] = useState(false);
  const [duplicate, setDuplicate] = useState(false);
  return <main>
  <section aria-label="Pending"><article><b>K3</b> Lot K3</article><article>V8</article></section>
  <section aria-label="Ready"><article>K3</article><article>V8</article></section>
  <aside>team_blue</aside><table><tbody><tr><td><span>team_blue</span> (owner)</td></tr></tbody></table>
  <table><thead><tr><th>Lot</th><th>Priority</th></tr></thead><tbody>
    <tr><td>K3</td><td>urgent</td></tr><tr><td>V8</td><td>urgent</td></tr></tbody></table>
  <table><thead><tr><th>Lot</th><th>Priority</th></tr></thead><tbody><tr><td>A4</td><td>urgent</td></tr></tbody></table>
  <section aria-label="Dispatch"><ul>{['B9','A2'].map(id =>
    <li key={id} aria-label={'Parcel ' + id}>{id}</li>)}</ul></section>
  <div role="toolbar" aria-label="Editing"><button><span>Adjust</span></button></div>
  <div role="menu"><a href="#download"><span>Export</span></a></div>
  <section aria-label="Stock"><ul><li aria-label="Bin Frozen">Frozen</li></ul></section>
  <section aria-label="Overflow"><div role="group" aria-label="Bin Frozen">Frozen</div></section>
  <ul aria-label="Active inventory">
    <li aria-label="Batch"><a href="#first">42</a> Quantity 7</li>
    <li aria-label="Batch"><a href="#second">7</a> Quantity 42</li>
  </ul><ul aria-label="Retired inventory"/>
  <section aria-labelledby="reading"><h2 id="reading">Reading queue</h2>
    <article aria-label="Outline"><h2>预算 / Q2, v2</h2></article>
    <article aria-label="Outline"><h2>预算</h2><small>First edition</small></article>
    <article aria-label="Outline"><h2>预算</h2><small>Second edition</small></article></section>
  <section aria-labelledby="archive"><h2 id="archive">Archive</h2>
    <article aria-label="Outline"><h2>预算 / Q2, v2</h2></article></section>
  <button onClick={() => setDuplicate(true)}>Save copy</button>
  {duplicate && <div><p role="alert">Duplicate entry.</p></div>}
  <button onClick={() => setRejected(true)}><span>Submit revision</span></button>
  {rejected && <><p>Revision rejected.</p><button>Try again</button></>}
  <div role="dialog" aria-label="Help"><h2>Guide</h2><img alt="Guide" src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=="/></div>
  <section aria-label="Options"><p>Day pass ($4.50) 2 uses</p><p>Week pass ($11.00) 7 uses</p></section>
  <section role="dialog" aria-label="Stockroom"><button aria-label="Bin Z4">Bin Z4 <b>3 available</b></button></section>
  <label>Location<input value={query} onChange={e => setQuery(e.target.value)}/></label>
  {['hill', '山'].includes(query) && <div><h3>Matches</h3><button onClick={() => setQuery('Hill')}>Hill (山)</button></div>}
  <nav aria-label="Account"><a href="#details">{uiText["R:2"]}</a></nav>
  <nav aria-label="Quick list"><a href="#quick">{uiText["R:4"]}</a></nav>
  <output>{uiText["R:text1"]}</output>
  <table aria-label="Harbors"><tbody><tr><td><span>Q42</span>
    <span>Harbor</span></td></tr></tbody></table>
  <table><thead><tr><th>Item ID</th><th>Lane</th></tr></thead><tbody>
  <tr><td><b>X17</b> <i>North</i></td><td>A</td></tr>
  <tr><td>X29</td><td>B</td></tr>
  <tr><td colSpan={2}>End of list</td></tr></tbody><tfoot><tr><td>Total</td><td>2</td></tr></tfoot></table>
  <aside>X17 X29</aside>
  <button onClick={() => {setOrigin(true); setDestination(false)}}>From</button>
  <button onClick={() => {setOrigin(false); setDestination(true)}}>To</button>
  {origin && <div><button>Station</button></div>}
  {destination && <div><button>Station</button></div>}
</main>}'''
            page.write_text(happy)
            checked = contract.check(out, spec, tree)
            self.assertEqual(checked['statuses']['R:2'], 'present', checked)
            acceptance.suite(out)['mutate.spec.ts'] = compiled
            good = acceptance.run(out, tree, 'good')
            self.assertEqual(good['passed'], len(cases), good)
            for sid in ('D', 'P', 'Q', 'T'):
                self.assertTrue(any(s.startswith('Source outcome') for s in good['tests'][sid+' mutation']['verified_source']))
            for sid, count in [('assets', 2), ('library', 1)]:
                verified = good['tests'][sid + ' mutation']['verified_source']
                self.assertEqual(sum(s.startswith('record identities in ') for s in verified), count)
            self.assertIn('Visible feedback Revision rejected.', good['tests']['F mutation']['verified_source'])
            self.assertEqual(sum(k.startswith('arc-source') for k in good['tests']['menu mutation']['verified_source']), 2)
            self.assertTrue(all(t['verified_source'] for t in good['tests'].values()))
            self.assertTrue(any('source scope' in key for key in good['tests']['cell mutation']['verified_source']))
            page.write_text(happy.replace('R:2"', 'R:tmp"').replace('R:4"', 'R:2"').replace('R:tmp"', 'R:4"')
                .replace('<article><b>K3</b> Lot K3</article>', '<div><b>K3</b> Lot K3</div>')
                .replace('<td>K3</td><td>urgent', '<td>K3</td><td>Urgent')
                .replace('<span>team_blue</span> (owner)', 'team_blue (owner)')
                .replace("['B9','A2']", "['A2','B9']")
                .replace('href="#first">42', 'href="#first">7')
                .replace('Bin Z4 <b>3 available</b></button>', 'Bin Z4</button> <b>3 available</b>')
                .replace('<button><span>Adjust</span></button></div>', '</div><button><span>Adjust</span></button>')
                .replace('<div role="menu"><a href="#download">', '<div><a href="#download">')
                .replace('<li aria-label="Bin Frozen">', '<li>')
                .replace('<h2>预算 / Q2, v2</h2>', '<h2>预算</h2>', 1)
                .replace('{uiText["R:text1"]}', '+12').replace('</span>\n    <span>', '</span><span>')
                .replace('setOrigin(false); setDestination(true)', 'setDestination(true)')
                .replace('alt="Guide"', 'alt=""').replace("['hill', '山']", "['hill']")
                .replace('</b> <i>North', '</b><i>North')
                .replace('<p role="alert">Duplicate entry.</p>', '<p role="alert">Duplicate entry.</p><section><p role="alert">Duplicate entry.</p></section>')
                .replace('<p>Revision rejected.</p>', '<p hidden>Revision rejected.</p>')
                .replace('<button onClick={() => setRejected(true)}>', '<p>Revision rejected.</p><button onClick={() => setRejected(true)}>')
                .replace('Week pass ($11.00) 7 uses</p></section>', 'Week pass ($11) 7 uses</p></section><p>Week pass ($11.00) 7 uses</p>'))
            bad = acceptance.run(out, tree, 'mutated')
            self.assertEqual((bad['passed'], bad['total']), (0, len(cases)), bad)
            shared = Tools._verified(good) & Tools._verified(bad)
            # A click on the button's child still submits. Its stale error must not count as new feedback.
            self.assertFalse(any(key.startswith('Visible feedback') for _, key in shared))
            matched = [key for _, key in shared if key.startswith('Source outcome')]
            self.assertEqual(len(matched), 1, shared)
            self.assertIn('Day pass', matched[0])
            for sid in ('D', 'P', 'Q', 'F', 'M', 'T', 'V'):
                self.assertIn('aria', bad['tests'][sid+' mutation'], bad)
            self.assertIn('matched 2 elements', bad['errors'][bad['tests']['M mutation']['error']])
            self.assertIn('Expected record 1', bad['errors'][bad['tests']['O mutation']['error']])
            self.assertIn('Expected visible article records in Pending', bad['errors'][bad['tests']['lots mutation']['error']])
            self.assertIn('Expected urgent in row K3', bad['errors'][bad['tests']['priority mutation']['error']])
            self.assertIn('independently identifiable text', bad['errors'][bad['tests']['retained mutation']['error']])
            self.assertIn('Expected visible record identities in source order',
                bad['errors'][bad['tests']['dispatch-order mutation']['error']])
            self.assertIn('activate button Adjust inside toolbar', bad['errors'][bad['tests']['tools mutation']['error']])
            self.assertIn('activate Export inside menu', bad['errors'][bad['tests']['exports mutation']['error']])
            self.assertIn('Expected record Bin Frozen in Stock', bad['errors'][bad['tests']['stock mutation']['error']])
            self.assertIn('in the visible cell text', bad['errors'][bad['tests']['T mutation']['error']])
            self.assertIn('X17North', bad['errors'][bad['tests']['T mutation']['error']])
            for sid in examples:
                self.assertIn('one visible identity per record', bad['errors'][bad['tests'][sid+' mutation']['error']])
            self.assertIn('strict mode', json.dumps(bad['errors']))
            tree.nodes['M'].scenarios[0]['steps'][0]['Then'] = 'Duplicate entry. appears in both the dialog and summary.'
            page.write_text(happy.replace('<td>X29</td>', '<td>Other</td>').replace('<b>X17</b>', '<b>X17 X29</b>')
                .replace('<p role="alert">Duplicate entry.</p>',
                    '<div role="dialog"><p>Duplicate entry.</p></div><section aria-label="Summary"><p>Duplicate entry.</p></section>'))
            combined = acceptance.run(out, tree, 'combined', grep='(T|M) mutation')
            self.assertEqual((combined['passed'], combined['total']), (1, 2), combined)
            self.assertTrue(combined['tests']['M mutation']['passed'])
            self.assertIn('in the visible cell text', str(combined['errors']))
            page.write_text(happy.replace('<tr><td>X29</td>', '<tr><td>Y55</td><td>C</td></tr><tr><td>X29</td>')
                .replace('<article><b>K3</b> Lot K3</article><article>V8</article>', '<article>V8</article><article>Lot K3</article>')
                .replace("['B9','A2']", "['B9','A2','C3']"))
            extra = acceptance.run(out, tree, 'extra', grep=r'\b(T|O|lots) mutation')
            self.assertEqual((extra['passed'], extra['total']), (0, 3), extra)
            self.assertIn('Expected visible article records in Pending', extra['errors'][extra['tests']['lots mutation']['error']])
            self.assertIn('Y55', str(extra['errors']))
            self.assertIn('Expected records ["Parcel B9","Parcel A2"]', str(extra['errors']))
