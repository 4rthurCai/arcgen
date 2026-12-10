"""Offline focus preparation preserves source and never invokes a provider."""

import copy
import json
import unittest
from unittest.mock import patch

from arcgen import acceptance, llm, requirements
from arcgen.requirements import Requirement, Tree
from scripts import author_focus


def source():
    root = Requirement('R', 'Workspace', 'Shared context and prerequisite policy.', None, children=['A', 'B'])
    first = {'id':'A1', 'name':'First case', 'metadata':{17:'typed scenario metadata'}, 'steps':[
        {'id':'SAVE', 'Given':'A draft exists.', 'When':'Save it.',
         'Then':'First outcome remains.', 'THEN':'Second outcome remains.',
         'references':['\\ref[requirement](B)'], 19:'typed step metadata'},
        {'id':'READ', 'Then':'The saved result survives reload.'}]}
    second = {'id':'A2', 'steps':[{'id':'OTHER', 'Then':'Other selected obligation.'}]}
    a = Requirement('A', 'Draft', 'Source description retained in shared context.', 'R', scenarios=[first,second])
    b = Requirement('B', 'Other area', 'Prerequisite area.', 'R', scenarios=[
        {'id':f'B{i}', 'steps':[{'id':'VIEW', 'Then':f'UNSELECTED obligation {i}.'}]} for i in range(8)])
    return Tree('R', {node.id:node for node in [root,a,b]})


class AuthorFocusTest(unittest.TestCase):
    def test_complete_scenarios_keep_ownership_order_references_and_metadata(self):
        tree = source()
        before = copy.deepcopy(tree)
        text, ids = author_focus.focus_source(tree, ['A2','A1'])
        self.assertEqual(ids, ['A1','A2'])
        for value in ('R: Workspace', 'A: Draft', 'Scenario A1', 'Step SAVE', 'Step READ',
                      'First outcome remains.', 'Second outcome remains.',
                      'typed scenario metadata', 'typed step metadata', 'requirement](B)'):
            self.assertIn(value, text)
        self.assertLess(text.index('First outcome'), text.index('Second outcome'))
        self.assertLess(text.index('Scenario A1'), text.index('Scenario A2'))
        self.assertNotIn('UNSELECTED', text)
        self.assertNotIn('Shared context and prerequisite policy.', text)
        self.assertEqual(tree, before)

    def test_missing_ambiguous_or_oversized_source_is_not_partially_prepared(self):
        tree = source()
        for ids in ([], ['A1','A1'], ['unknown']):
            with self.assertRaises(ValueError):
                author_focus.focus_source(tree, ids)
        with self.assertRaisesRegex(ValueError, 'no truncated arm'):
            author_focus.focus_source(tree, ['A1'], limit=100)
        tree.nodes['B'].scenarios.append(copy.deepcopy(tree.nodes['A'].scenarios[0]))
        with self.assertRaisesRegex(ValueError, 'unambiguous'):
            author_focus.focus_source(tree, ['A1'])

    def test_normal_author_boundary_is_captured_without_provider_calls(self):
        tree = source()
        before = copy.deepcopy(tree)
        self.assertIn(('A', ['A']), acceptance.units(tree))
        with patch.object(llm, 'client', side_effect=AssertionError('No provider access')) as provider:
            packet = author_focus.prepare(tree, 'A')
        provider.assert_not_called()
        self.assertEqual(packet['provider_calls'], 0)
        self.assertEqual(packet['scenarios'], ['A1','A2'])
        self.assertIn('UNSELECTED obligation', packet['system'])
        self.assertIn('Shared context and prerequisite policy.', packet['system'])
        self.assertNotIn('UNSELECTED', packet['focus_suffix'])
        self.assertEqual(packet['call']['label'], 'acceptance:A #1')
        self.assertFalse(packet['call']['json_mode'])
        self.assertTrue(packet['call']['thinking'])
        self.assertEqual(packet['hashes']['focus_user'],
                         author_focus.sha(packet['baseline_user'] + packet['focus_suffix']))
        self.assertEqual(packet['source_sha256'], author_focus.sha(requirements.prompt(tree)))
        self.assertEqual(tree, before)
        json.dumps(packet)  # Portable packet: no parser, mock or callback objects.

    def test_unknown_unit_cannot_capture_a_different_assignment(self):
        with patch.object(llm, '_complete') as request:
            with self.assertRaisesRegex(ValueError, 'exact'):
                author_focus.prepare(source(), 'A1')
        request.assert_not_called()
