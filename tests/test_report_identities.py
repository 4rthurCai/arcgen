"""Saved repair evidence must not attach another source identity's obligations."""

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import acceptance, requirements
from arcgen.agent_tools import Tools, _replay_contract_note, _source_step


class ReportIdentityTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        source = {'id':'ROOT', 'scenarios':[
            {'id':'EDIT', 'steps':[{'id':'SAVE', 'Then':'The preview remains unchanged.'}]},
            {'id':'EDIT:', 'steps':[
                {'id':'SAVE', 'Then':'The draft remains unchanged.'},
                {'id':'SAVE:', 'Then':'The committed version is visible.'}]},
            {'id':'EDIT::', 'steps':[{'id':'SAVE::', 'Then':'The archive is visible.'}]},
            {'id':'LEGACY', 'steps':[
                {'id':'OPEN', 'Given':'The workspace is open.'},
                {'id':'READ', 'Then':'The persisted record is visible.'}]},
            {'id':'SPACES', 'steps':[
                {'id':'OPEN RECORD', 'Then':'The selected record is visible.'},
                {'id':'OTHER', 'Then':'A separate outcome is visible.'}]},
            {'id':'AMBIGUOUS', 'steps':[
                {'id':'SELECT', 'Then':'The first outcome is visible.'},
                {'id':'SELECT ITEM', 'Then':'The second outcome is visible.'}]},
        ]}
        (self.root / 'requirements.yaml').write_text(json.dumps(source))
        self.tree = requirements.load(self.root)
        self.out = self.root / 'app'
        self.out.mkdir()
        self.tools = Tools(self.out, {'free':True, 'modules':[]}, self.tree, {}, lambda:60)

    def save(self, rows):
        report = {'passed':0, 'total':len(rows), 'exit':1, 'tests':rows,
            'errors':{'missing':'Expected the current stored value.'}}
        self.tools.digest(report)
        path = self.tools.latest_evidence
        return path, (self.out / path).read_bytes()

    def test_saved_report_selects_exact_punctuation_and_cites_its_own_step(self):
        rows = {title:{'passed':False, 'error':'missing', 'failed_operation':{'group':group}}
            for title, group in [('EDIT preview', 'SAVE Then'),
                                 ('EDIT: commit', 'SAVE: Then'),
                                 ('EDIT:: archive', 'SAVE:: Then')]}
        path, before = self.save(rows)
        for identity, title, outcome, step in [
            ('EDIT', 'EDIT preview', 'The preview remains unchanged.', 'SAVE'),
            ('EDIT:', 'EDIT: commit', 'The committed version is visible.', 'SAVE:'),
            ('EDIT::', 'EDIT:: archive', 'The archive is visible.', 'SAVE::')]:
            with self.subTest(identity=identity):
                selected = self.tools.read_file(path, scenario=identity)
                self.assertEqual(selected, self.tools.read_file(path, scenario=title))
                self.assertIn('original_source_step', selected)
                self.assertIn(outcome, selected)
                self.assertIn(f'"id": "{step}"', selected)
        self.assertEqual((self.out / path).read_bytes(), before)
        self.assertEqual(json.loads(before)['tests'], rows)

    def test_full_title_never_borrows_another_declared_scenario(self):
        path, before = self.save({'EDIT: commit':{
            'passed':False, 'failed_operation':{'group':'SAVE: Then'}}})
        selected = self.tools.read_file(path, scenario='EDIT: commit')
        self.assertIn('The committed version is visible.', selected)
        self.assertNotIn('The preview remains unchanged.', selected)
        with self.assertRaisesRegex(ValueError, 'found 0'):
            self.tools.read_file(path, scenario='EDIT')
        self.assertEqual((self.out / path).read_bytes(), before)

    def test_one_legacy_separator_resolves_without_stripping_literal_colons(self):
        path, before = self.save({'LEGACY: old report':{
            'passed':False, 'failed_operation':{'group':'READ: Then'}}})
        selected = self.tools.read_file(path, scenario='LEGACY')
        self.assertIn('The persisted record is visible.', selected)
        self.assertEqual((self.out / path).read_bytes(), before)
        self.assertIsNone(_source_step(self.tree, 'LEGACY:: unknown', 'READ: Then'))

    def test_whitespace_step_identity_is_supported_but_prefix_ambiguity_is_not_guessed(self):
        for label in ('OPEN RECORD', 'OPEN RECORD:'):
            step = _source_step(self.tree, 'SPACES inspect', label + ' Then inspect the current value')
            self.assertEqual(step['id'], 'OPEN RECORD')
            self.assertEqual(step['Then'], 'The selected record is visible.')
        for label in ('SELECT ITEM', 'SELECT ITEM:'):
            with self.subTest(label=label):
                self.assertIsNone(_source_step(self.tree, 'AMBIGUOUS inspect', label + ' Then inspect'))
        self.assertIsNone(_source_step(self.tree, 'EDIT: inspect', 'SAVE::: Then inspect'))

    def test_ordered_replay_uses_the_same_literal_step_and_refuses_ambiguous_provenance(self):
        first = {'passed':1, 'total':1, 'exit':0, 'tests':{'EDIT preview':{'passed':True}}}
        row = {'passed':False, 'failed_operation':{'group':'SAVE: Then'}}
        second = {'passed':0, 'total':1, 'exit':1, 'tests':{'EDIT: commit':row}}
        before = copy.deepcopy([first, second])
        note = _replay_contract_note(self.tree, [('EDIT preview',), ('EDIT: commit',)], [first, second])
        self.assertIn('The committed version is visible.', note)
        self.assertNotIn('The draft remains unchanged.', note)
        second['tests'] = {'AMBIGUOUS inspect':{'passed':False,
            'failed_operation':{'group':'SELECT ITEM Then inspect'}}}
        note = _replay_contract_note(self.tree, [('EDIT preview',), ('AMBIGUOUS inspect',)], [first, second])
        self.assertIn('could not be matched', note)
        self.assertNotIn('The first outcome', note)
        self.assertEqual(first, before[0])
        self.assertEqual(row, before[1]['tests']['EDIT: commit'])

    def test_failure_log_keeps_the_reported_identity_literal(self):
        summary = {'passed':0, 'total':3, 'errors':{'missing':'Expected stored value'},
            'tests':{title:{'passed':False, 'error':'missing'}
                for title in ('EDIT preview', 'EDIT: commit', 'EDIT:: archive')}}
        before = copy.deepcopy(summary)
        with patch.object(acceptance.log, 'info') as emit:
            acceptance._show(1, None, summary, 2)
        messages = [call.args[0] for call in emit.call_args_list]
        self.assertTrue(any('3 failing: EDIT, EDIT:, EDIT:: |' in line for line in messages))
        self.assertEqual(summary, before)


if __name__ == '__main__':
    unittest.main()
