"""Structural spec mistakes seen on large inputs are repaired in code instead of losing the run."""

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from arcgen import bindings, page_contract, spec as specs, spec_doctor
from arcgen.requirements import Requirement, Tree


def tree():
    return Tree('ROOT', {
        'ROOT': Requirement('ROOT', 'Q&A', '', None, children=['G1', 'G2']),
        'G1': Requirement('G1', 'Questions', '', 'ROOT', children=['A1', 'A2']),
        'A1': Requirement('A1', 'Ask', 'Click "Ask Question"(role=button).', 'G1'),
        'A2': Requirement('A2', 'List', 'The "Question feed"(role=region) lists questions.', 'G1'),
        'G2': Requirement('G2', 'Detail', '', 'ROOT', children=['B1', 'B2', 'B3']),
        'B1': Requirement('B1', 'Answer', 'Click "Post Your Answer"(role=button).', 'G2'),
        'B2': Requirement('B2', 'Vote', 'Click "Vote up"(role=button) on an answer.', 'G2'),
        'B3': Requirement('B3', 'Accept', 'Click "Accept"(role=button) on an answer.', 'G2')})


def broken():
    """Mistakes taken from the rejected stackoverflow specs, one or two of each kind."""
    return {'title': 'Q&A', 'url_state': [{'param': 'tag', 'writer': 'questions',
            'readers': ['questions', 'ghost', 'questions'], 'meaning': 'selected tag; empty by default'}],
        'auth': {'userTable': 'users', 'loginField': 'login', 'passwordColumn': 'password_hash'},
        'tables': [
            {'name': 'users', 'columns': [{'name': 'id', 'type': 'INTEGER', 'primaryKey': True},
                {'name': 'username', 'type': 'TEXT', 'notNull': True},
                {'name': 'email', 'type': 'TEXT', 'notNull': True},
                {'name': 'password_hash', 'type': 'TEXT', 'notNull': True}]},
            {'name': 'questions', 'columns': [{'name': 'id', 'type': 'INTEGER', 'primaryKey': True},
                {'name': 'title', 'type': 'VARCHAR'}, {'name': 'closed', 'type': 'BOOLEAN'}]},
            {'name': 'question_tags', 'columns': [
                {'name': 'question_id', 'type': 'INTEGER', 'primaryKey': True, 'references': 'questions.id'},
                {'name': 'tag_id', 'type': 'INTEGER', 'primaryKey': True, 'references': 'tags.id'}]}],
        'seed': [{'table': 'users', 'rows': [{'id': 1, 'username': 'helpful', 'password_hash': 'Secret!1',
            'initial_sort': 'votes'}], 'hash': ['password_hash', 'nope']}],
        'modules': [
            {'id': 'shell', 'layout': True, 'requirements': ['A1'],
             'endpoints': [{'method': 'GET', 'path': '/api/session'}, {'method': 'POST', 'path': '/api/login'}],
             'pages': []},
            {'id': 'header_bar', 'layout': True, 'requirements': [], 'pages': []},
            {'id': 'questions', 'requirements': ['A1', 'A2'],
             'endpoints': [{'method': 'post', 'path': '/api/login'}],
             'pages': [{'route': 'questions', 'component': 'questions', 'ui': {'A2:1': 'questions'}}]},
            {'id': 'question_detail', 'requirements': ['B1'],
             'pages': [{'route': '/questions/:id', 'component': 'QuestionPage', 'ui': {'B1:1': 'question_detail'}}]},
            {'id': 'answers', 'requirements': ['B2'],
             'pages': [{'route': '/questions/:id', 'component': 'QuestionPage', 'purpose': 'answers',
                        'ui': {'B2:1': 'answers'}}]}]}


class SpecDoctorTest(unittest.TestCase):
    def setUp(self):
        self.tree = tree()
        self.original = broken()
        self.value, self.notes = spec_doctor.repair(self.original, self.tree)
        self.modules = {module['id']: module for module in self.value['modules']}

    def test_broken_spec_is_rejected_but_repaired_spec_passes(self):
        with self.assertRaises(ValueError):
            specs.validate(broken(), self.tree)
        page_contract.normalize(self.value, self.tree)
        specs.validate(self.value, self.tree, bindings=False, strict=False)
        bindings.autobind(self.value, self.tree)
        specs.validate(self.value, self.tree, strict=False)  # bindings and widgets included
        self.assertEqual(self.original, broken())  # the input is not modified

    def test_tables_seed_and_auth(self):
        tables = {table['name']: {c['name']: c for c in table['columns']} for table in self.value['tables']}
        self.assertEqual([c for c, column in tables['question_tags'].items() if column.get('primaryKey')], ['id'])
        self.assertTrue(tables['question_tags']['tag_id']['notNull'])
        self.assertNotIn('references', tables['question_tags']['tag_id'])
        self.assertEqual(tables['question_tags']['question_id']['references'], 'questions.id')
        self.assertEqual((tables['questions']['title']['type'], tables['questions']['closed']['type']), ('TEXT', 'INTEGER'))
        self.assertNotIn('notNull', tables['users']['email'])
        self.assertEqual(self.value['seed'][0]['rows'][0], {'id': 1, 'username': 'helpful', 'password_hash': 'Secret!1'})
        self.assertEqual(self.value['seed'][0]['hash'], ['password_hash'])
        self.assertEqual(self.value['auth']['loginField'], 'username')

    def test_ownership_endpoints_and_layout(self):
        self.assertEqual(self.modules['questions']['requirements'], ['A1', 'A2'])  # features claim before layout
        self.assertEqual(self.modules['shell']['requirements'], [])
        self.assertEqual(self.modules['shell']['endpoints'], [])
        self.assertEqual(self.modules['questions']['endpoints'], [{'method': 'POST', 'path': '/api/login'}])
        self.assertEqual([m['id'] for m in self.value['modules'] if m['layout']], ['shell'])
        self.assertEqual(self.modules['question_detail']['requirements'], ['B1', 'B3'])  # nearest siblings
        self.assertEqual(self.value['url_state'][0]['readers'], ['questions'])

    def test_second_page_owner_becomes_a_widget(self):
        self.assertEqual(self.modules['answers']['pages'], [])
        page = self.modules['question_detail']['pages'][0]
        self.assertEqual(page['ui'], {'B1:1': 'question_detail', 'B2:1': 'answers'})
        self.assertEqual([(w['component'], w['module'], w['requirements']) for w in page['widgets']],
                         [('QuestionWidget', 'answers', ['B2'])])
        listing = self.modules['questions']['pages'][0]
        self.assertEqual((listing['route'], listing['component']), ('/questions', 'QuestionsPage'))
        self.assertTrue(any('became widget QuestionWidget' in note for note in self.notes))

    def test_widget_only_module_ui_is_bound_where_its_widget_renders(self):
        self.value['modules'][4]['requirements'].append('B3')  # answers also owns Accept, still unbound
        self.value['modules'][3]['requirements'].remove('B3')
        page_contract.normalize(self.value, self.tree)
        bindings.autobind(self.value, self.tree)
        page = self.modules['question_detail']['pages'][0]
        self.assertEqual(page['ui']['B3:1'], 'answers')
        self.assertEqual([(w['component'], w['requirements']) for w in page['widgets']],
                         [('QuestionWidget', ['B2', 'B3'])])

    def test_generate_uses_the_doctor_after_one_model_repair(self):
        calls = []

        def fake_ask_json(system, user, label, validate=None, attempts=3):
            for _ in range(attempts):
                calls.append(label)
                try:
                    return validate(broken())
                except ValueError:
                    continue
            raise AssertionError('never accepted')

        with patch('arcgen.llm.ask_json', side_effect=fake_ask_json), patch('arcgen.log.record') as record:
            value = specs.generate(self.tree, 'text', '')
        self.assertEqual(calls.count('spec structure'), 2)
        self.assertNotIn('_doctor', value)
        specs.validate(value, self.tree, strict=False)
        events = [call.args[0] for call in record.call_args_list]
        self.assertEqual(events.count('spec_candidate'), 2)
        self.assertIn('doctor', events)

    def test_spec_is_built_in_two_calls_on_one_data_model(self):
        from arcgen import requirements
        from scripts.dry_scaffold import ROOT, SAMPLE_SPEC
        tree = requirements.load(ROOT / 'input')
        users = []

        def fake_ask_json(system, user, label, validate=None, attempts=3):
            users.append((label, user))
            value = json.loads(json.dumps(SAMPLE_SPEC))
            if label == 'spec structure':
                value['tables'] = [{'name': 'ignored', 'columns': []}]  # a repeated data model is not used
            return validate(value)

        with patch('arcgen.llm.ask_json', side_effect=fake_ask_json), patch('arcgen.log.record'):
            value = specs.generate(tree, 'text', '')
        (first, data_user), (second, structure_user) = users
        self.assertEqual((first, second), ('spec data', 'spec structure'))
        self.assertTrue(structure_user.startswith(data_user[:-len(specs.DATA_STEP)]))  # shared cached prefix
        rows = sum(len(seed['rows']) for seed in SAMPLE_SPEC['seed'])
        self.assertIn('"rows":' + str(len(SAMPLE_SPEC['seed'][0]['rows'])), structure_user)  # counts, not rows
        self.assertEqual([t['name'] for t in value['tables']], [t['name'] for t in SAMPLE_SPEC['tables']])
        self.assertEqual(sum(len(seed['rows']) for seed in value['seed']), rows)

    def test_valid_spec_needs_no_fix(self):
        from arcgen import requirements
        from scripts.dry_scaffold import ROOT, SAMPLE_SPEC
        value, notes = spec_doctor.repair(SAMPLE_SPEC, requirements.load(ROOT / 'input'))
        self.assertEqual(notes, [])

    def test_unrepairable_spec_returns_the_model_error(self):
        value = broken()
        value['modules'] = []
        with self.assertRaisesRegex(ValueError, 'exactly one module'), patch('arcgen.log.record'):
            specs._repaired(deepcopy(value), self.tree, ValueError('Contract problems:\n- exactly one module'))


if __name__ == '__main__':
    unittest.main()
