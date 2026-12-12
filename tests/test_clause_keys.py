"""Equivalent clause spellings must keep every source value and its owner."""

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import yaml

from arcgen import acceptance, acceptance_drafts, build_context, llm, requirements, seeds
from arcgen.agent_tools import _scenario_evidence


class ClauseKeysTest(unittest.TestCase):
    def load(self, steps):
        document = {'id': 'ROOT', 'children': [
            {'id': 'EDITOR', 'scenarios': [{'id': 'EDIT', 'steps': steps}]},
            {'id': 'OTHER', 'description': 'An unrelated page.'}]}
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'requirements.yaml').write_text(yaml.safe_dump(document, sort_keys=False))
            return requirements.load(root)

    def views(self, tree):
        return [requirements.render(tree), requirements.prompt(tree),
                requirements.prompt(tree, include_extensions=False),
                requirements.prompt(tree, ['EDITOR']), build_context.render_free(tree, {}),
                build_context.render({'modules': []}, tree, {})]

    def test_seed_collisions_keep_all_clauses_but_no_single_setup_inference(self):
        tree = self.load([{'id':'OPEN',
            'gIvEn':'Seed prerequisites:\n- records: [{"id":1,"title":"Archive","age":2}]',
            'GIVEN':'Seed prerequisites:\n- records: [{"id":1,"age":3},{"id":2,"title":"Revised"}]',
            'given':'An existing card named "Other title".', 'wHEn':'Select each card in turn.', 'then':'Done.'}])
        before = copy.deepcopy(tree)
        merged, conflicts = seeds.extract(tree)
        self.assertEqual(merged['records'], [{'id':1, 'title':'Archive', 'age':2}, {'id':2, 'title':'Revised'}])
        self.assertEqual(conflicts, [{'path':'records[0].age', 'values':[2, 3]}])
        self.assertEqual(requirements.existing_record_values(tree),
                         {'Archive':'EDIT', 'Revised':'EDIT', 'Other title':'EDIT'})
        scenarios = tree.nodes['EDITOR'].scenarios
        self.assertEqual(acceptance._short_draft_steps(scenarios), {})
        self.assertEqual(acceptance_drafts.sequential_steps(scenarios), {})
        self.assertEqual(tree, before)

    def test_example_in_sibling_given_cannot_be_a_unique_seed_pointer(self):
        dataset = 'Seed prerequisites:\n- records: ' + json.dumps([{'text':'a' * 550}])
        step = {'id':'START', 'giVEN':dataset}
        self.assertIn('Given in START', seeds.render(self.load([step]), seed_refs={}))
        step['Given'] = 'Seed prerequisites (only if accepted):\n- records: []'
        text = seeds.render(self.load([step]), seed_refs={})
        self.assertNotIn('Given in START', text)
        self.assertIn('a' * 550, text)

    def test_clipboard_evidence_keeps_permission_denials_and_ignores_seed_text(self):
        base = {'id':'COPY', 'gIVEn':'Clipboard permission is granted.', 'WhEN':'Copy the current row.'}
        for extra, expected in [({'Given':'The editor is ready.'}, ['EDIT']),
                                ({'Given':'Clipboard permission is denied.'}, []),
                                ({'gIVEn':'Seed prerequisites:\n- labels: ["Clipboard permission"]'}, [])]:
            node = self.load([{**base, **extra}]).nodes['EDITOR']
            self.assertEqual(list(acceptance_drafts.clipboard_copies(node)), expected)

    def test_clause_case_variants_reach_every_view_once_without_changing_source(self):
        values = ['The editor is open.', 'Save the draft.', 'Saved is visible.']
        for keys in [('Given', 'When', 'Then'), ('given', 'when', 'then'), ('GIVEN', 'wHeN', 'THEN')]:
            with self.subTest(keys=keys):
                tree = self.load([dict(id='SAVE', **dict(zip(keys, values)))])
                before = copy.deepcopy(tree)
                for text in self.views(tree):
                    owned = text.split('  Step SAVE\n', 1)[1].split('### OTHER:', 1)[0]
                    for role, value in zip(['Given', 'When', 'Then'], values):
                        self.assertIn(f'  {role}: {value}\n', owned)
                        self.assertEqual(owned.count(value), 1)
                    self.assertNotIn('Uninterpreted fields', owned)
                self.assertEqual(requirements.scenario_counts(tree),
                                 {'scenarios': 1, 'clauses': 3, 'scenarios_without_clauses': 0})
                self.assertEqual(tree, before)

    def test_same_role_keys_retain_both_values_in_source_order_and_owner(self):
        tree = self.load([
            {'id': 'FIRST', 'Then': 'First outcome.', 'GIVEN': 'A separate condition.',
             'THEN': 'Second outcome.', 'then': 'Third outcome.', 'When': 'A later action.'},
            {'id': 'SECOND', 'Then': 'Unrelated outcome.'}])
        before = copy.deepcopy(tree)
        expected = ['Then: First outcome.', 'Given: A separate condition.', 'Then: Second outcome.',
                    'Then: Third outcome.', 'When: A later action.']
        for text in self.views(tree):
            first, second = text.split('  Step FIRST\n', 1)[1].split('  Step SECOND\n', 1)
            offsets = [first.index(value) for value in expected]
            self.assertEqual(offsets, sorted(offsets))
            for value in expected:
                self.assertEqual(first.count(value), 1)
                self.assertNotIn(value, second)
            self.assertNotIn('Uninterpreted fields', first)
        self.assertEqual(requirements.scenario_counts(tree),
                         {'scenarios': 1, 'clauses': 6, 'scenarios_without_clauses': 0})
        self.assertEqual(tree, before)

    def test_opaque_keys_nested_clauses_and_empty_values_remain_uninterpreted(self):
        opaque = {True: 'Boolean metadata.', 17: 'Number metadata.', b'Given': 'Bytes metadata.',
                  ' Given ': 'Spaced metadata.', 'metadata': {'THEN': 'Nested metadata.'},
                  'Given': '', 'WHEN': None, 'then': False}
        tree = self.load([{'id': 'EMPTY', **opaque}])
        before = copy.deepcopy(tree)
        for text in self.views(tree):
            self.assertNotIn('  Given:', text)
            self.assertNotIn('  When:', text)
            self.assertNotIn('  Then:', text)
            if 'Uninterpreted fields (YAML):' in text:
                line = next(line for line in text.splitlines() if 'Uninterpreted fields (YAML):' in line)
                self.assertEqual(yaml.safe_load(json.loads(line.split('(YAML): ', 1)[1])), opaque)
        rule_view = requirements.prompt(tree, include_extensions=False)
        self.assertNotIn('metadata', rule_view)
        self.assertEqual(requirements.scenario_counts(tree),
                         {'scenarios': 1, 'clauses': 0, 'scenarios_without_clauses': 1})
        self.assertEqual(tree, before)

    def test_repair_case_evidence_retains_colliding_clauses_and_source_order(self):
        first = 'Saved title remains Cedar.'
        second = 'Previous memo remains Maple.'
        tree = self.load([{'id':'SAVE', 'Then':first, 'GIVEN':'The editor is open.',
                          'THEN':second, 'then':'x' * 1000 + ' Keep this ending.'},
                         {'id':'OTHER', 'Then':'Do not attach this unrelated step.'}])
        before = copy.deepcopy(tree)
        report = {'tests':{'EDIT save':{'passed':False, 'failed_operation':{'group':'SAVE Then inspect'},
                                      'error':'e'}}, 'errors':{'e':'Assertion failed'}}
        content = json.dumps(report)
        evidence = json.loads(_scenario_evidence(content, 'EDIT', tree))
        source = evidence['original_source_step']
        self.assertEqual(list(source), ['requirement', 'id', 'Then', 'GIVEN', 'THEN', 'then'])
        self.assertEqual((source['Then'], source['THEN']), (first, second))
        self.assertIn('chars omitted]', source['then'])
        self.assertTrue(source['then'].endswith(' Keep this ending.'))
        self.assertNotIn('unrelated step', json.dumps(source))
        self.assertEqual(evidence['group_error_message'], 'Assertion failed')
        self.assertEqual(tree, before)
        self.assertEqual(json.loads(content), report)

    def test_unique_repair_clauses_keep_canonical_keys_without_treating_metadata_as_clauses(self):
        tree = self.load([{'id':'SAVE', 'gIvEn':'The editor is open.', 'WHEN':'Save.', 'then':'Saved.',
                          17:'Opaque.', 'metadata':{'THEN':'Nested metadata.'}}])
        report = {'tests':{'EDIT save':{'passed':False}}}
        source = json.loads(_scenario_evidence(json.dumps(report), 'EDIT', tree))['original_source_step']
        self.assertEqual(source, {'requirement':'EDITOR', 'id':'SAVE',
                                 'Given':'The editor is open.', 'When':'Save.', 'Then':'Saved.'})

    def test_actual_author_guidance_uses_mixed_case_clauses_but_not_extensions(self):
        for enabled in (True, False):
            with self.subTest(enabled=enabled), TemporaryDirectory() as directory:
                source = 'Download the document using the roving tabindex controls.'
                step = {'GIVEN': 'A document exists.', 'wHeN': source if enabled else 'Open the document.',
                        'THEN': 'The document is available.', 'metadata': source}
                tree = self.load([step])
                with patch.object(llm, 'ask_text', side_effect=RuntimeError('offline author boundary')) as author, \
                        patch.object(acceptance_drafts, 'keyboard_records', return_value={}) as keyboard:
                    acceptance.generate(tree, Path(directory), SimpleNamespace(result=lambda: {'ok': True}), workers=1)
                self.assertTrue(author.called)
                system = author.call_args.args[0]
                self.assertIn('  Given: A document exists.', system)
                self.assertIn('  Then: The document is available.', system)
                self.assertEqual('Capture const [download] = await Promise.all' in system, enabled)
                self.assertEqual(keyboard.called, not enabled)


if __name__ == '__main__':
    unittest.main()
