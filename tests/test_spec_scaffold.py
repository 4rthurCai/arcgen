"""Offline checks of the shared contract and compiler-owned output."""

from copy import deepcopy
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from arcgen import requirements, scaffold, spec
from scripts.dry_scaffold import SAMPLE_SPEC

ROOT = Path(__file__).resolve().parents[1]


class ContractTest(unittest.TestCase):
    def setUp(self):
        self.tree = requirements.load(ROOT / 'input')
        self.spec = deepcopy(SAMPLE_SPEC)

    def test_sample_is_accepted_and_normalized(self):
        self.assertIs(spec.validate(self.spec, self.tree), self.spec)
        self.assertEqual(self.spec['tables'][0]['columns'][0]['type'], 'INTEGER')
        self.assertEqual(self.spec['modules'][1]['endpoints'][0]['method'], 'GET')
        self.assertNotIn('_columns', self.spec)

    def test_contract_reports_all_independent_problems(self):
        self.spec['modules'][1]['requirements'] = ['REQ-2']
        self.spec['modules'][1]['pages'][0].update(route='/', component='HomePage')
        self.spec['tables'][1]['columns'][1]['references'] = 'missing.id'
        self.spec['seed'][1]['rows'][0].pop('email')
        self.spec['modules'][1]['endpoints'][0]['path'] = '/api/health'
        self.spec['modules'][0]['layout'] = False
        with self.assertRaises(ValueError) as caught:
            spec.validate(self.spec, self.tree)
        for expected in ('REQ-3', "page route '/'", "component 'HomePage'", 'references missing missing.id',
                         "missing ['email']", 'GET /api/health', 'exactly one module'):
            self.assertIn(expected, str(caught.exception))
        self.assertNotIn('_columns', self.spec)

    def test_application_can_own_session_storage_and_routes(self):
        self.spec['tables'].append({'name': 'sessions', 'columns': [
            {'name': 'id', 'type': 'INTEGER', 'primaryKey': True},
            {'name': 'token', 'type': 'TEXT', 'unique': True}]})
        self.spec['modules'][1]['endpoints'] += [
            {'method': 'GET', 'path': '/api/session'}, {'method': 'POST', 'path': '/api/logout'}]
        spec.validate(self.spec, self.tree)
        self.assertEqual(scaffold.schema_sql(self.spec).count('CREATE TABLE IF NOT EXISTS "sessions"'), 1)
        self.assertNotIn('backend/src/lib/session.ts', scaffold.owned(self.spec))
        self.assertNotIn('frontend/src/lib/session.tsx', scaffold.owned(self.spec))

    def test_zero_or_two_layouts_rejected(self):
        for count in (0, 2):
            with self.subTest(count=count):
                for module in self.spec['modules']:
                    module['layout'] = bool(count)
                with self.assertRaisesRegex(ValueError, 'exactly one module'):
                    spec.validate(self.spec, self.tree)

    def test_each_contract_problem_rejected_independently(self):
        mutations = [
            lambda s: s['modules'][1].update(requirements=['REQ-2']),
            lambda s: s['modules'][1]['pages'][0].update(route='/'),
            lambda s: s['modules'][1]['pages'][0].update(component='HomePage'),
            lambda s: s['tables'][1]['columns'][1].update(references='users.missing'),
            lambda s: s['seed'][1]['rows'][0].pop('email'),
            lambda s: s['modules'][1]['endpoints'][0].update(path='/api/health'),
        ]
        for index, mutate in enumerate(mutations):
            with self.subTest(index=index):
                value = deepcopy(SAMPLE_SPEC)
                mutate(value)
                with self.assertRaises(ValueError):
                    spec.validate(value, self.tree)

    def test_errors_are_not_truncated(self):
        self.spec['modules'][1]['requirements'] += [f'unknown-{i}' for i in range(45)]
        with self.assertRaises(ValueError) as caught:
            spec.validate(self.spec, self.tree)
        self.assertIn('unknown-44', str(caught.exception))


class ScaffoldTest(unittest.TestCase):
    def setUp(self):
        self.spec = spec.validate(deepcopy(SAMPLE_SPEC), requirements.load(ROOT / 'input'))

    def test_route_state_parameters_are_optional_in_compiled_pages(self):
        page = self.spec['modules'][1]['pages'][0]
        page['route'] = '/documents/:id/:step'
        for value, expected in [(None, ''), (['id'], ' stateParams: ["id"],'),
                                ([], ' stateParams: [],'), ('id', '')]:
            with self.subTest(value=value):
                page['stateParams'] = value
                self.assertIn(f'path: "/documents/:id/:step",{expected} render:', scaffold.app_tsx(self.spec))

    def test_schema_executes_with_declared_tables_defaults_and_foreign_keys(self):
        self.spec['tables'][1]['columns'] += [
            {'name': 'reviewer_id', 'type': 'INTEGER', 'references': 'users.id'},
            {'name': 'label', 'type': 'TEXT', 'default': "it's fine"},
        ]
        sql = scaffold.schema_sql(self.spec)
        self.assertIn('PRIMARY KEY AUTOINCREMENT', sql)
        self.assertIn('ON DELETE CASCADE', sql)
        self.assertIn('ON DELETE SET NULL', sql)
        with sqlite3.connect(':memory:') as db:
            db.execute('PRAGMA foreign_keys=ON')
            db.executescript(sql)
            db.execute("INSERT INTO users (username,email,password_hash) VALUES ('sample','test@example.com','hash')")
            row = db.execute('SELECT id,agreed,created_at FROM users').fetchone()
            self.assertEqual(row[:2], (1, 0))
            self.assertTrue(row[2])
            db.execute('INSERT INTO notes (owner_id,reviewer_id) VALUES (1,1)')
            self.assertEqual(db.execute('SELECT label FROM notes').fetchone()[0], "it's fine")
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='sessions'").fetchone())
        self.spec['auth'] = None
        self.assertNotIn('"sessions"', scaffold.schema_sql(self.spec))
        self.assertNotIn('registerSessionRoutes', scaffold.register_ts(self.spec))
        self.assertNotIn('SessionProvider', scaffold.app_tsx(self.spec))

    def test_seed_order_satisfies_foreign_keys(self):
        seeds = json.loads(scaffold.seed_json(self.spec))
        self.assertEqual([seed['table'] for seed in seeds], ['users', 'notes'])
        with sqlite3.connect(':memory:') as db:
            db.execute('PRAGMA foreign_keys=ON')
            db.executescript(scaffold.schema_sql(self.spec))
            for seed in seeds:
                for row in seed['rows']:
                    columns = ','.join(f'"{key}"' for key in row)
                    placeholders = ','.join('?' for _ in row)
                    db.execute(f'INSERT INTO "{seed["table"]}" ({columns}) VALUES ({placeholders})', tuple(row.values()))
            self.assertEqual(db.execute('SELECT owner_id FROM notes').fetchone()[0], 1)

    def test_output_registers_all_pages_modules_and_hides_password(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            scaffold.write(root, self.spec)
            register = (root / 'backend/src/api/register.ts').read_text()
            app = (root / 'frontend/src/App.tsx').read_text()
            for module in self.spec['modules']:
                self.assertIn(f'register_{module["id"]}(app, db);', register)
                for page in module['pages']:
                    self.assertIn(f'import {page["component"]} from "./pages/{page["component"]}";', app)
                    self.assertIn(f'path: "{page["route"]}"', app)
                    self.assertTrue((root / f'frontend/src/pages/{page["component"]}.tsx').exists())
            self.assertNotIn('registerSessionRoutes', register)
            self.assertNotIn('SessionProvider', app)
            self.assertIn('<Layout><Router', app)
            self.assertNotIn('password_hash', (root / 'frontend/src/lib/types.ts').read_text())
            self.assertIn('password_hash: string', (root / 'backend/src/lib/types.ts').read_text())
