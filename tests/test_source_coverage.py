"""Seed prerequisites merged across scenarios, and source names checked against the app's code without a model."""

import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from arcgen import build_context, hook_rules, requirements, seeds, wording
from arcgen.agent_tools import Tools
from arcgen.hooks import Context
from arcgen.requirements import Requirement, Tree

GIVEN_A = '''An account exists.
Seed prerequisites (prepared before this scenario):
- account directory: {"accounts": [{"username": "alice", "email": "alice@example.com", "password": "Pass1!"}]}
- catalog: {"items": [{"code": "SKU-1", "title": "Blue Mug", "price": 5}]}
'''
GIVEN_B = '''Seed prerequisites (prepared before this scenario):
- account directory: {"accounts": [{"username": "bob", "email": "bob@example.com"}, {"username": "alice", "verified": true}]}
- catalog: {"items": [{"code": "SKU-1", "title": "Blue Mug", "price": 6}]}
Other prose after the list.
'''


def tree():
    scenarios = [{'id': 'S1', 'steps': [{'Given': GIVEN_A, 'When': 'Click Checkout Now and open the Order History page.',
        'Then': '"Order placed" appears, then "Done" and "Close".'}]}, {'id': 'S2', 'steps': [{'Given': GIVEN_B, 'When': 'Select Express.',
        'Then': 'The "Save"(role=button) control is shown.'}]}]
    return Tree('ROOT', {'ROOT': Requirement('ROOT', 'Shop', 'A small shop.', None, scenarios=scenarios)})


class SeedsTest(unittest.TestCase):
    def test_repeated_prose_round_trips_with_each_scenario_clause_and_exact_spelling(self):
        words = 'The "Desk"(role=region) shows (+86), Café and 桌. ' * 4
        variant = words.replace('Desk', 'desk')
        header = 'Scenario LONG: ' + words
        source = (header + '\r\n' + words + '\r\n  Given: ' + words + '\n  When: ' + variant
            + '\n  Then: ' + words + '\n' + header + '\n  Then: ' + words)
        compact = requirements._share_prose(source)
        self.assertLess(len(compact), len(source))
        self.assertIn('  Given: [[line:1]]\n', compact)
        self.assertIn('  When: ' + variant + '\n', compact)
        self.assertEqual(compact.count(header), 2)
        body = compact.split('\n\n', 1)[1].replace(words + ' [[line:1]]', words, 1)
        self.assertEqual(body.replace('[[line:1]]', words), source)
        for unchanged in (source + ' [[line:1]]', words, 'x' * 96 + '\n' + 'x' * 96):
            self.assertEqual(requirements._share_prose(unchanged), unchanged)

    def test_prompt_references_round_trip_and_preserve_conflicting_values(self):
        original = json.dumps({'note': '记录 Blue / green (+1)' * 14, 'valid': True}, ensure_ascii=False)
        variant = original.replace('true', 'false')
        block = 'Seed prerequisites:\r\n- records: ' + original
        source = (f'First. {block}\r\n- alternatives: {variant}\r\n'
            f'Second. {block}\r\nOther prose\r\n- outside seed block: {original}\r\nThird. {block}\r\n')
        compact = seeds.share_repeated(source)
        legend, body = compact.split('\n\n', 1)
        values = dict(line.split(' = ', 1) for line in legend.splitlines()[1:])
        self.assertEqual(list(values.values()), [original])
        self.assertEqual(re.sub(r'\[\[seed:\d+\]\]', lambda m: values[m[0]], body), source)
        self.assertIn('- alternatives: ' + variant, body)
        self.assertIn('- outside seed block: ' + original, body)
        for unchanged in (block, source + 'Literal [[seed:1]]', source.replace(original, '{' + 'x' * 180 + '}')):
            self.assertEqual(seeds.share_repeated(unchanged), unchanged)

    def test_small_frequent_seed_preserves_each_scenario_binding(self):
        value = '{"label": "Open (+1)", "enabled": false}'
        block = 'Seed prerequisites:\n- filter: ' + value + '\n'
        variant = block.replace('false', 'true')
        original = block + variant + block * 5
        compact = seeds.share_repeated(original)
        legend, body = compact.split('\n\n', 1)
        self.assertIn('[[seed:1]] = ' + value, legend)
        self.assertEqual(body.count('- filter: [[seed:1]]'), 6)
        self.assertEqual(body.replace('[[seed:1]]', value), original)
        self.assertEqual(seeds.share_repeated(block * 2), block * 2)

    def test_datasets_merge_by_record_identity_and_disagreements_are_listed(self):
        merged, conflicts = seeds.extract(tree())
        accounts = merged['account directory']['accounts']
        self.assertEqual([a['username'] for a in accounts], ['alice', 'bob'])
        self.assertTrue(accounts[0]['verified'])  # the second scenario's fields join the first's record
        self.assertEqual(conflicts, [{'path': 'catalog.items[0].price', 'values': [5, 6]}])
        self.assertEqual(seeds.identities(merged), ['alice', 'alice@example.com', 'bob', 'bob@example.com', 'SKU-1', 'Blue Mug'])
        text = seeds.render(tree())
        self.assertIn('"username":"bob"', text)
        self.assertIn('catalog.items[0].price: [5, 6]', text)
        self.assertIn(text, build_context.render_free(tree(), {}))

    def test_repeated_dataset_names_retain_records_and_conflicts_in_source_order(self):
        given = ('Seed prerequisites:\n'
            '- supplies: [{"name":"Canvas","quantity":2}]\n'
            '- supplies: [{"name":"Brush","quantity":3}]\n'
            '- supplies: [{"name":"Canvas","quantity":5,"ready":true}]\n'
            '- limits: {"max":4}\n- limits: {"max":9}\n')
        t = Tree('R', {'R': Requirement('R', 'Studio', '', None, scenarios=[
            {'id':'S', 'steps':[{'id':'P', 'Given':given}]}])})
        merged, conflicts = seeds.extract(t)
        self.assertEqual(merged, {'supplies': [{'name':'Canvas','quantity':2,'ready':True},
            {'name':'Brush','quantity':3}], 'limits': {'max':4}})
        self.assertEqual(conflicts, [{'path':'supplies[0].quantity', 'values':[2,5]},
                                    {'path':'limits.max', 'values':[4,9]}])
        local_conflicts = []
        self.assertEqual(seeds.in_given(given, conflicts=local_conflicts), merged)
        self.assertEqual(local_conflicts, conflicts)
        self.assertEqual(requirements.existing_record_values(t), {'Canvas':'S', 'Brush':'S'})
        rendered = build_context.render_free(t, {})
        self.assertIn(given.strip(), rendered)
        self.assertIn('supplies[0].quantity: [2, 5]', rendered)
        self.assertIn('limits.max: [4, 9]', rendered)

    def test_repeated_dataset_conflict_paths_use_the_complete_startup_collection(self):
        t = Tree('R', {'R': Requirement('R', 'Studio', '', None, scenarios=[
            {'id':'A', 'steps':[{'Given':'Seed prerequisites:\n- items: [{"name":"Canvas","count":1}]\n'}]},
            {'id':'B', 'steps':[{'Given':'Seed prerequisites:\n- items: [{"name":"Brush","count":2}]\n'
                '- items: [{"name":"Brush","count":3}]\n'}]}])})
        merged, conflicts = seeds.extract(t)
        self.assertEqual([r['name'] for r in merged['items']], ['Canvas','Brush'])
        self.assertEqual(conflicts, [{'path':'items[1].count', 'values':[2,3]}])

    def test_merged_repeated_dataset_cannot_point_to_one_partial_declaration(self):
        first = [{'id':1, 'name':'Canvas', 'notes':'texture ' * 80}]
        second = [{'id':2, 'name':'Brush', 'notes':'handle ' * 80}]
        given = 'Seed prerequisites:\n- supplies: ' + json.dumps(first) + '\n- supplies: ' + json.dumps(second)
        t = Tree('R', {'R': Requirement('R', 'Studio', '', None, scenarios=[
            {'id':'S', 'steps':[{'id':'P', 'Given':given}]}])})
        refs = {}
        requirements.prompt(t, seed_refs=refs)
        text = seeds.render(t, seed_refs=refs)
        self.assertNotIn('Given in P', text)
        self.assertIn('"name":"Canvas"', text)
        self.assertIn('"name":"Brush"', text)

    def test_startup_references_resolve_only_to_complete_named_datasets(self):
        t = tree()
        first, second = [s['steps'][0] for s in t.nodes['ROOT'].scenarios]
        shared = {"rows": [{"id": 1, "caption": 'Café (+1) ' * 66}, {"id": 2, "enabled": False}]}
        single = [{"id": 5, "notes": 'one entry ' * 65}]
        first.update(id='P-1', Given=first['Given'] + '- shared: ' + json.dumps(shared)
            + '\n- single: ' + json.dumps(single) + '\n')
        second.update(id='P-2', Given='Another seed list.\nSeed prerequisites:\n- shared: ' + json.dumps(shared)
            + '\n\n' + second['Given'])
        refs = {}
        source = requirements.prompt(t, seed_refs=refs)
        text = seeds.render(t, seed_refs=refs)
        self.assertIn('[[seed:1]] = ' + json.dumps(shared), source)
        self.assertIn('- "shared": [[seed:1]]', text)
        self.assertIn('- "single": Given in P-1', text)
        self.assertIn('"username":"bob"', text)
        self.assertIn('catalog.items[0].price: [5, 6]', text)
        self.assertIn(text, build_context.render_free(t, {}))

        # Duplicated IDs, conflicting duplicate dataset names and literal marker collisions.
        second['id'] = 'P-1'
        self.assertNotIn('Given in P-1', seeds.render(t, seed_refs=refs))
        second['id'] = 'P-2'
        first['Given'] += '- single: ' + json.dumps(single) + '\n'
        self.assertNotIn('Given in P-1', seeds.render(t, seed_refs=refs))
        t.nodes['ROOT'].text += ' Literal [[seed:1]].'
        requirements.prompt(t, seed_refs=refs)
        self.assertEqual(refs, {})

    def test_startup_step_must_be_present_in_rendered_source(self):
        t = tree()
        a, b = [s['steps'][0] for s in t.nodes['ROOT'].scenarios]
        data = 'Seed prerequisites:\n- directory: ' + json.dumps(['record' * 110])
        a.update({'id': 'one', 'Given': '', 'given': data})
        b.update({'Given': data})
        # A blank clause no longer masks the following lowercase Given.
        first = requirements.render(t).split('  Step one\n', 1)[1].split('Scenario S2:', 1)[0]
        self.assertIn('  Given: ' + data, first)
        self.assertIn('- "directory": Given in one', seeds.render(t, seed_refs={}))
        del a['given']  # Now only the step without an ID has the dataset.
        self.assertEqual(seeds.render(t, seed_refs={}), seeds.render(t))
        a.update({'id': 2, 'Given': data})
        b['id'] = '2'  # Both step headers print the same ID.
        self.assertEqual(seeds.render(t, seed_refs={}), seeds.render(t))

    def test_identities_missing_from_every_backend_file_are_reported(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            (out / 'backend/src/db/tables').mkdir(parents=True)
            (out / 'backend/src/db/tables/seed.json').write_text('[{"table": "users", "rows": [{"username": "alice", '
                '"email": "alice@example.com"}]}]')
            (out / 'backend/src/routes').mkdir()
            (out / 'backend/src/routes/items.ts').write_text('const defaults = [{ code: "SKU-1", title: "Blue Mug" }];')
            self.assertEqual(seeds.missing(out, tree()), ['bob', 'bob@example.com'])


class WordingTest(unittest.TestCase):
    def test_source_text_examples_do_not_block_a_dynamic_message(self):
        node = Requirement('R', 'Supply order',
            'Enter "invalid-quantity". The visible message for these limits is "Allowed between 2 and 9". '
            'After saving, show "Changes saved".', None)
        source = Tree('R', {'R':node})
        with TemporaryDirectory() as directory:
            out = Path(directory)
            path = out / 'frontend/src/Order.tsx'
            path.parent.mkdir(parents=True)
            path.write_text('export const limits = (low, high) => `Allowed between ${low} and ${high}`;')
            tools = Tools(out, {'free':True, 'modules':[]}, source, {}, lambda:60)
            review = tools.check()['source_text_review']
            self.assertIn('rendered page', review[0])
            self.assertIn('"Changes saved" (quoted)', review)
            self.assertIsNone(hook_rules.source_coverage(Context(tools, 'build'), 'finish'))
            path.write_text(path.read_text() + '\nexport const Notice = () => <p>CHANGES SAVED</p>;')
            warning = hook_rules.source_coverage(Context(tools, 'build'), 'finish').block
            self.assertIn('CHANGES SAVED', warning)
            self.assertNotIn('invalid-quantity', warning)
            self.assertNotIn('Allowed between 2 and 9', warning)

    def test_quoted_and_action_names_absent_from_the_code_are_listed_without_seed_data(self):
        names = wording.names(tree())
        self.assertEqual(names['Order placed'], {'quoted'})
        self.assertNotIn(' and ', names)  # the text between two quoted names
        self.assertIn('action', names['Checkout Now'])
        self.assertIn('Order History', names)
        self.assertNotIn('Save', names)  # declared pairs are checked with their roles elsewhere
        self.assertFalse(any('alice' in name for name in names))  # seed JSON is data, not interface wording
        with TemporaryDirectory() as directory:
            out = Path(directory)
            (out / 'frontend/src/pages').mkdir(parents=True)
            (out / 'frontend/src/pages/Cart.tsx').write_text('<button>Checkout Now</button><h1>Order History</h1>')
            missing = wording.missing(out, tree())
        self.assertEqual(missing, ['"Express" (action)', '"Close" (quoted)', '"Done" (quoted)', '"Order placed" (quoted)'])

    def test_markup_capitals_of_a_mixed_case_source_name_are_listed(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            (out / 'frontend/src/pages').mkdir(parents=True)
            (out / 'frontend/src/pages/Home.tsx').write_text(
                '<section aria-label="Save"><h2 className="uppercase">\n  ORDER PLACED\n</h2><b>DONE</b><i>Close</i>'
                '<p>FILTER BY</p></section>')
            shouted = wording.shouted(out, tree())
        self.assertEqual(shouted, ['"ORDER PLACED" in frontend/src/pages/Home.tsx: the source writes "Order placed"',
            '"DONE" in frontend/src/pages/Home.tsx: the source writes "Done"'])


if __name__ == '__main__':
    unittest.main()
