"""DSL normalization must preserve source scope and fail on ambiguous identities."""

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from arcgen import acceptance_drafts, build_context, requirement_ids, requirements
from arcgen.agent_tools import _source_step


class RequirementFidelityTest(unittest.TestCase):
    def load(self, document):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'requirements.yaml').write_text(json.dumps(document))
            return requirements.load(root)

    def reference_tree(self, references, *, keyword=False):
        step = {'keyword': 'When', 'content': 'Open the draft.'} if keyword else {'When': 'Open the draft.'}
        return self.load({'id': 'ROOT', 'children': [
            {'id': 'ACCESS', 'name': 'Entry'}, {'id': 'ALTERNATE', 'name': 'Other setup'},
            {'id': 'EDITOR', 'dependencies': ['ALTERNATE'], 'scenarios': [
                {'id': 'OPEN', 'steps': [dict(step, references=references)]}]}]})

    def test_numeric_dependencies_reach_both_builders_and_author_context(self):
        tree = self.load({'id': 0, 'name': 'Root', 'children': [
            {'id': -7, 'name': 'Prerequisite'},
            {'id': 8, 'dependencies': [0, -7, '-7', 'external', 0, ' exact '],
             'scenarios': [{'id': 'CHECK', 'steps': [{'When': 'Open the record.'}]}]}]})
        self.assertEqual(tree.nodes['8'].dependencies, ['0', '-7', '-7', 'external', '0', ' exact '])
        before = copy.deepcopy(tree)
        for prompt in (requirements.prompt(tree), requirements.prompt(tree, ['8']),
                       build_context.render_free(tree, {}), build_context.render({'modules': []}, tree, {})):
            self.assertIn('Depends on: 0, -7, -7, external, 0,  exact ', prompt)
        self.assertEqual(acceptance_drafts.setup_dependencies(tree.nodes['8'], tree), ('0', '-7'))
        context = acceptance_drafts.reference_context([tree.nodes['8']], ['CHECK'], tree)
        self.assertIn('0 (Root)', context)
        self.assertIn('-7 (Prerequisite)', context)
        self.assertEqual(tree, before)

    def test_empty_or_missing_dependency_containers_remain_empty(self):
        for node in ({}, {'dependencies': None}, {'dependencies': []}):
            with self.subTest(node=node):
                tree = self.load(node)
                self.assertEqual(tree.nodes[tree.root].dependencies, [])
                self.assertNotIn('Depends on:', requirements.prompt(tree))

    def test_malformed_dependencies_report_the_source_path(self):
        for value in (7, '7', False, {}, 1.5):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError,
                    r'root.children\[0\].dependencies must be a list of requirement IDs'):
                self.load({'children': [{'dependencies': value}]})
        for value in (None, '', False, True, 1.5, {}, []):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError,
                    r'Dependency ID at root.children\[0\].dependencies\[1\] must be a nonempty string or integer'):
                self.load({'children': [{'dependencies': ['valid', value]}]})

    def test_scalar_and_list_references_reach_author_assignment_without_changing_source(self):
        ref = r'\ref[requirement](ACCESS)'
        for value in (ref, [ref], [{ref: 'extension'}, ref, 7, None, ref]):
            for keyword in (False, True):
                with self.subTest(value=value, keyword=keyword):
                    tree = self.reference_tree(value, keyword=keyword)
                    before = copy.deepcopy(tree)
                    context = acceptance_drafts.reference_context([tree.nodes['EDITOR']], ['OPEN'], tree)
                    self.assertEqual(context, '\nReferenced requirements: ACCESS')
                    for prompt in (requirements.prompt(tree), build_context.render_free(tree, {})):
                        line = next(line for line in prompt.splitlines() if line.startswith('  References: '))
                        self.assertEqual(json.loads(line.removeprefix('  References: ')), value)
                    self.assertEqual(tree, before)

    def test_opaque_reference_values_remain_source_data_without_becoming_links(self):
        ref = r'\ref[requirement](ACCESS)'
        opaque = [7, 1.5, True, None, {ref: 'extension'}, {'target': ref}, [ref], 'See ' + ref,
                  r'\ref[requirement](missing)', r'\ref[image](ACCESS)']
        for value in opaque:
            # A nested list and a mapping are extension data, never a reference string.
            values = [[value]] if isinstance(value, list) else [value, [value]]
            for raw in values:
                for keyword in (False, True):
                    with self.subTest(raw=raw, keyword=keyword):
                        tree = self.reference_tree(raw, keyword=keyword)
                        node = tree.nodes['EDITOR']
                        self.assertEqual(acceptance_drafts.referenced_requirements(node.scenarios[0]['steps'][0], tree), [])
                        context = acceptance_drafts.reference_context([node], ['OPEN'], tree)
                        self.assertIn('EDITOR -> ALTERNATE (Other setup)', context)
                        self.assertNotIn('ACCESS', context)
                        line = next(line for line in requirements.prompt(tree).splitlines()
                                    if line.startswith('  References: '))
                        self.assertEqual(json.loads(line.removeprefix('  References: ')), raw)

    def test_step_references_keep_types_order_and_scope_in_both_builder_inputs(self):
        refs = [r'\ref[requirement](ACCESS)', r'\ref[image](BOARD)',
                r'\ref[appendix](retention)', {'kind': 'policy', 'target': 'audit'}]
        document = {'id': 'ROOT', 'description': 'A shared rule.', 'children': [
            {'id': 'ACCESS', 'description': 'Members enter through the lobby.'},
            {'id': 'EDITOR', 'dependencies': ['ACCESS'], 'description': {'text': 'The editor.', 'image': [
                {'id': 'BOARD', 'reference': 'board.png', 'page': 'Editor'}]}, 'scenarios': [
                {'id': 'EDIT', 'steps': [
                    {'id': 'OPEN', 'Given': 'An editor can open a draft.', 'When': 'Open it.', 'references': refs},
                    {'id': 'SAVE', 'When': 'Save it.', 'Then': 'Saved is visible.', 'references': []}]}]}]}
        tree = self.load(document)
        before = copy.deepcopy(tree)
        for prompt in (requirements.prompt(tree), requirements.prompt(tree, ['EDITOR']),
                       build_context.render_free(tree, {}), build_context.render({'modules': []}, tree, {})):
            first = prompt.split('  Step OPEN\n', 1)[1].split('  Step SAVE\n', 1)[0]
            line = next(line for line in first.splitlines() if line.startswith('  References: '))
            self.assertEqual(json.loads(line.removeprefix('  References: ')), refs)
            self.assertIn('Depends on: ACCESS', prompt)
            self.assertIn('Reference image BOARD: board.png (page: Editor)', prompt)
            self.assertNotIn('retention', prompt.split('  Step SAVE\n', 1)[1])
        self.assertEqual(tree, before)

    def test_keyword_boundaries_and_uninterpreted_fields_remain_in_source_order(self):
        steps = [
            {'id': 'SETUP', 'keyword': 'Given', 'content': 'A queue exists.', 'references': 'setup reference'},
            {'id': 'RULE', 'keyword': 'Background', 'content': 'A separate background fact.', 'scope': 'workspace'},
            {'keyword': 'And', 'content': 'A continuation whose role is unknown.'},
            {'id': 'OPEN', 'When': 'Open the queue.', 'references': [r'\ref[image](QUEUE)']},
            {'keyword': 'Then', 'content': 'The queue is visible.'},
            {'id': 'EXT', 'note': 'An extension field remains available.', 'references': {'kind': 'example'}},
        ]
        tree = self.load({'id': 'R', 'scenarios': [{'id': 'S', 'steps': steps}]})
        prompt = requirements.prompt(tree)
        fragments = ['A queue exists.', 'A separate background fact.',
            'A continuation whose role is unknown.', 'Open the queue.', 'The queue is visible.',
            'An extension field remains available.']
        self.assertEqual([prompt.index(text) for text in fragments], sorted(prompt.index(text) for text in fragments))
        retained = [json.loads(line.removeprefix('  Uninterpreted fields: ')) for line in prompt.splitlines()
                    if line.startswith('  Uninterpreted fields: ')]
        self.assertIn({'keyword': 'Background', 'content': 'A separate background fact.', 'scope': 'workspace'}, retained)
        self.assertIn({'keyword': 'And', 'content': 'A continuation whose role is unknown.'}, retained)
        self.assertIn({'note': 'An extension field remains available.'}, retained)
        refs = [json.loads(line.removeprefix('  References: ')) for line in prompt.splitlines()
                if line.startswith('  References: ')]
        self.assertEqual(refs, ['setup reference', [r'\ref[image](QUEUE)'], {'kind': 'example'}])

    def test_step_extensions_do_not_hide_canonical_clauses(self):
        tree = self.load({'id': 'R', 'scenarios': [{'id': 'S', 'steps': [
            {'Given': 'A record exists.', 'When': 'Save it.', 'Then': 'It is saved.', 'policy': {'scope':'record'}}]}]})
        prompt = requirements.prompt(tree)
        self.assertIn('  Given: A record exists.\n  When: Save it.\n  Then: It is saved.', prompt)
        self.assertIn('  Uninterpreted fields: {"policy": {"scope": "record"}}', prompt)

    def test_keyword_metadata_does_not_expand_to_following_clauses(self):
        for metadata in ({'references': ['ACCESS']}, {'id': 'SETUP'}, {'scope': 'workspace'}):
            with self.subTest(metadata=metadata):
                tree = self.load({'id': 'R', 'scenarios': [{'id': 'S', 'steps': [
                    dict(keyword='Given', content='Open the desk.', **metadata),
                    {'keyword': 'When', 'content': 'Save an unrelated form.'},
                    {'keyword': 'Then', 'content': 'Saved is visible.'}]}]})
                steps = tree.nodes['R'].scenarios[0]['steps']
                self.assertEqual(len(steps), 2)
                self.assertEqual(steps[0]['Given'], 'Open the desk.')
                self.assertNotIn('When', steps[0])
                self.assertEqual(steps[1]['When'], 'Save an unrelated form.')
                self.assertEqual(steps[1]['Then'], 'Saved is visible.')
                rendered = requirements.prompt(tree)
                first = rendered.split('  Step ' + steps[1]['id'], 1)[0]
                self.assertNotIn('Save an unrelated form.', first)
                if 'references' in metadata:
                    self.assertIn('  References: ["ACCESS"]', first)

    def test_anonymous_step_ids_reserve_explicit_ids_after_new_boundaries(self):
        tree = self.load({'id': 'R', 'scenarios': [{'id': 'S', 'steps': [
            {'keyword': 'Given', 'content': 'A desk exists.', 'references': ['ACCESS']},
            {'keyword': 'When', 'content': 'Open the desk.'},
            {'id': 'S-step-2', 'Then': 'The desk appears.'}]}]})
        steps = tree.nodes['R'].scenarios[0]['steps']
        self.assertEqual([step['id'] for step in steps], ['S-step-1', 'S-step-2-2', 'S-step-2'])

    def test_numeric_step_ids_survive_rendering_and_evidence_lookup_in_both_formats(self):
        for keyword in (False, True):
            with self.subTest(keyword=keyword):
                steps = [dict(id=i, keyword='Then', content=f'Record {i} is visible.') if keyword else
                         dict(id=i, Then=f'Record {i} is visible.') for i in (0, 7)]
                steps[0]['references'] = [7, '7', {'target': 0}]
                tree = self.load({'id': 'R', 'scenarios': [{'id': 'S', 'steps': steps}]})
                self.assertEqual([s['id'] for s in tree.nodes['R'].scenarios[0]['steps']], ['0', '7'])
                self.assertIn('  Step 0\n', requirements.prompt(tree))
                for i in (0, 7):
                    self.assertEqual(_source_step(tree, 'S scenario', f'{i}: check')['Then'], f'Record {i} is visible.')
                self.assertEqual(tree.nodes['R'].scenarios[0]['steps'][0]['references'], [7, '7', {'target': 0}])

    def test_normalized_step_collisions_report_both_source_positions(self):
        for pair in ((7, '7'), ('same', 'same'), (0, '0')):
            for keyword in (False, True):
                with self.subTest(pair=pair, keyword=keyword):
                    steps = [dict(id=i, keyword='Then', content='Visible.') if keyword else
                             dict(id=i, Then='Visible.') for i in pair]
                    with self.assertRaises(ValueError) as error:
                        self.load({'id': 'R', 'scenarios': [{'id': 'S', 'steps': steps}]})
                    self.assertIn('Duplicate step ID', str(error.exception))
                    self.assertIn('root.scenarios[0].steps[1]', str(error.exception))
                    self.assertIn('first declared at root.scenarios[0].steps[0]', str(error.exception))

    def test_step_identity_scope_is_the_scenario_and_invalid_types_have_locations(self):
        tree = self.load({'id': 'R', 'scenarios': [
            {'id': 'A', 'steps': [{'id': 0, 'Then': 'First result.'}]},
            {'id': 'B', 'steps': [{'id': '0', 'Then': 'Second result.'}]}]})
        self.assertEqual(_source_step(tree, 'A scenario', '0')['Then'], 'First result.')
        self.assertEqual(_source_step(tree, 'B scenario', '0')['Then'], 'Second result.')
        for value in ([], {}, True, False, 0.5):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError,
                    r'Step ID at root.scenarios\[0\].steps\[0\] must be a string or integer'):
                self.load({'scenarios': [{'steps': [{'id': value, 'keyword': 'Then', 'content': 'Visible.'}]}]})

    def test_duplicate_requirement_ids_report_both_locations_before_building_tree(self):
        for document in ({'id': 'R', 'children': [{'id': 'X'}, {'id': 'X'}]},
                         {'id': 'R', 'children': [{'id': 'R'}]}):
            with self.subTest(document=document):
                with self.assertRaisesRegex(ValueError, 'Duplicate requirement ID.*first declared at'):
                    self.load(document)

    def test_anonymous_requirement_ids_reserve_later_explicit_ids(self):
        tree = self.load({'id': 'ROOT', 'children': [
            {'description': 'Anonymous record.'}, {'id': 'REQ-2', 'description': 'Explicit record.'}]})
        self.assertEqual(len(tree.nodes), 3)
        self.assertEqual(tree.nodes['REQ-2'].text, 'Explicit record.')
        self.assertEqual(len(set(tree.nodes['ROOT'].children)), 2)
        prompt = requirements.prompt(tree)
        self.assertIn('Anonymous record.', prompt)
        self.assertIn('Explicit record.', prompt)

    def test_scenario_ids_use_a_separate_namespace_and_reject_duplicates(self):
        tree = self.load({'id': 'S', 'scenarios': [{'id': 'S'}, {}], 'children': [
            {'id': 'C', 'scenarios': [{'id': 'SCN-S-2'}]}]})
        ids = [s['id'] for n in tree.nodes.values() for s in n.scenarios]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn('SCN-S-2', ids)
        with self.assertRaises(ValueError) as error:
            self.load({'id': 'R', 'scenarios': [{'id': 'CASE'}], 'children': [
                {'id': 'C', 'scenarios': [{'id': 'CASE'}]}]})
        self.assertIn('Duplicate scenario ID', str(error.exception))
        self.assertIn('root.children[0].scenarios[0]', str(error.exception))
        self.assertIn('first declared at root.scenarios[0]', str(error.exception))

    def test_cycles_and_non_object_members_are_reported_instead_of_disappearing(self):
        cyclic = {'children': []}
        cyclic['children'].append(cyclic)
        with self.assertRaisesRegex(ValueError, 'Cyclic requirement tree at root.children'):
            requirement_ids.source_ids(cyclic)
        for document, location in [({'id': 'R', 'children': ['lost requirement']}, 'root.children'),
                                   ({'id': 'R', 'scenarios': [{'steps': ['lost clause']}]}, 'root.scenarios[0].steps')]:
            with self.subTest(location=location):
                with self.assertRaises(ValueError) as error:
                    self.load(document)
                self.assertIn(location, str(error.exception))

    def test_scalar_ids_normalize_consistently_before_collision_checks(self):
        tree = self.load({'id': 0, 'scenarios': [{'id': 0}], 'children': [{'id': 4}]})
        self.assertEqual(tree.root, '0')
        self.assertEqual(tree.nodes['0'].scenarios[0]['id'], '0')
        self.assertEqual(tree.nodes['4'].parent, '0')
        with self.assertRaisesRegex(ValueError, 'Duplicate requirement ID'):
            self.load({'id': 4, 'children': [{'id': '4'}]})
        with self.assertRaisesRegex(ValueError, 'ID at root must be a string or integer'):
            self.load({'id': {'invalid': True}})

    def test_untrackable_scenario_ids_are_reported_at_the_source_location(self):
        for sid in ('CASE one', 'CASE\n1', 'CASE\u00a01', '   '):
            with self.subTest(sid=sid):
                with self.assertRaises(ValueError) as error:
                    self.load({'id': 'R', 'scenarios': [{'id': sid}]})
                self.assertIn('root.scenarios[0]', str(error.exception))
                self.assertIn('must not contain whitespace', str(error.exception))


if __name__ == '__main__':
    unittest.main()
