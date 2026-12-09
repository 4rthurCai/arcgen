"""Real SQLite startup/restart controls; no model, browser or benchmark fixtures."""

import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import unittest

from arcgen import checks, free_scaffold


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for Node integration')
class DatabaseInitializationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dependencies = TemporaryDirectory(prefix='arc-db-dependencies-')
        cls.addClassCleanup(cls.dependencies.cleanup)
        if cached := os.getenv('ARC_TEST_APP_MODULES'):
            cls.modules = Path(cached).resolve()
        else:
            install = Path(cls.dependencies.name)
            shutil.copytree(free_scaffold.TEMPLATE, install, dirs_exist_ok=True)
            code, message = checks.npm_install(install, waits=())
            if code:
                raise AssertionError(message)
            cls.modules = install / 'node_modules'

    def setUp(self):
        directory = TemporaryDirectory(prefix='arc-db-startup-')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.database = self.root / 'app.db'
        self.tables = self.root / 'db/tables'
        self.tables.mkdir(parents=True)
        (self.root / 'lib').mkdir()
        (self.root / 'node_modules').symlink_to(self.modules, target_is_directory=True)
        (self.root / 'package.json').write_text('{"type":"module"}')
        for name in ('db/initialize.ts', 'lib/util.ts'):
            shutil.copyfile(free_scaffold.TEMPLATE / 'backend/src' / name, self.root / name)
        self.node(r'''
import ts from 'typescript';
import fs from 'node:fs';
for (const file of ['db/initialize.ts', 'lib/util.ts']) {
  const result = ts.transpileModule(fs.readFileSync(file, 'utf8'), {
    compilerOptions: {module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022}
  });
  fs.writeFileSync(file.replace(/\.ts$/, '.js'), result.outputText);
}
''')
        self.schema('CREATE TABLE IF NOT EXISTS records (id INTEGER PRIMARY KEY, title TEXT);')
        self.seed([{'table': 'records', 'rows': [{'id': 1, 'title': 'Cedar'}, {'id': 2, 'title': 'Maple'}]}])
        (self.root / 'start.mjs').write_text('''
import Database from 'better-sqlite3';
import {initializeDatabase} from './db/initialize.js';
const db = new Database(process.argv[2]);
try { initializeDatabase(db); } finally { db.close(); }
''')

    def node(self, source):
        result = subprocess.run(['node', '--input-type=module', '-e', source], cwd=self.root,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def schema(self, source):
        (self.tables / 'schema.sql').write_text(source)

    def seed(self, value):
        (self.tables / 'seed.json').write_text(json.dumps(value))

    def start(self, success=True, database=None):
        result = subprocess.run(['node', 'start.mjs', str(database or self.database)], cwd=self.root,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result

    def sql(self, statement, parameters=()):
        with sqlite3.connect(self.database) as db:
            return db.execute(statement, parameters).fetchall()

    def test_restart_preserves_deleted_and_changed_records(self):
        self.start()
        self.assertEqual(self.sql('SELECT id,title FROM records ORDER BY id'), [(1, 'Cedar'), (2, 'Maple')])
        self.sql('DELETE FROM records WHERE id=1')
        self.sql("UPDATE records SET title='Changed' WHERE id=2")
        self.start()
        self.assertEqual(self.sql('SELECT id,title FROM records ORDER BY id'), [(2, 'Changed')])
        self.sql('DELETE FROM records')
        self.seed([{'table': 'records', 'rows': [{'id': 3, 'title': 'Later seed edit'}]}])
        self.schema((self.tables / 'schema.sql').read_text() +
                    '\nCREATE TABLE IF NOT EXISTS additions (id INTEGER PRIMARY KEY);')
        self.start()
        self.assertEqual(self.sql('SELECT * FROM records'), [])
        self.assertEqual(self.sql('SELECT * FROM additions'), [])
        # A separate database still receives its own initial data.
        fresh = self.root / 'fresh.db'
        self.start(database=fresh)
        with sqlite3.connect(fresh) as db:
            self.assertEqual(db.execute('SELECT * FROM records').fetchall(), [(3, 'Later seed edit')])

    def test_failed_import_rolls_back_and_can_retry(self):
        seeds = [{'table': 'records', 'rows': [{'id': 1, 'title': 'Cedar'}]},
                 {'table': 'missing_table', 'rows': [{'id': 2}]}]
        self.seed(seeds)
        self.assertIn('missing_table', self.start(success=False).stderr)
        self.assertEqual(self.sql('SELECT * FROM records'), [])
        self.seed(seeds[:1])
        self.start()
        self.assertEqual(self.sql('SELECT * FROM records'), [(1, 'Cedar')])
        self.sql('DELETE FROM records')
        self.start()
        self.assertEqual(self.sql('SELECT * FROM records'), [])

    def test_absent_or_malformed_seed_does_not_finish_initialization(self):
        path = self.tables / 'seed.json'
        path.unlink()
        self.start()
        self.assertEqual(self.sql('SELECT * FROM records'), [])
        path.write_text('{')
        self.start(success=False)
        self.seed([{'table': 'records', 'rows': [{'id': 4, 'title': 'Available later'}]}])
        self.start()
        self.assertEqual(self.sql('SELECT * FROM records'), [(4, 'Available later')])

    def test_empty_initial_dataset_is_a_completed_initialization(self):
        self.seed([])
        self.start()
        self.seed([{'table': 'records', 'rows': [{'id': 1, 'title': 'Changed configuration'}]}])
        self.start()
        self.assertEqual(self.sql('SELECT * FROM records'), [])

    def test_order_conversions_hashing_and_conflict_policy_are_preserved(self):
        self.schema('''
CREATE TABLE IF NOT EXISTS parents (id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS children (id INTEGER PRIMARY KEY, parent INTEGER REFERENCES parents(id),
  enabled INTEGER, details TEXT, password TEXT);
''')
        self.seed([{'table': 'parents', 'rows': [{'id': 1}]},
                   {'table': 'children', 'hash': ['password'], 'rows': [
                       {'id': 2, 'parent': 1, 'enabled': True, 'details': {'tags': ['a', 'b']}, 'password': 'sample'},
                       {'id': 2, 'parent': 1, 'enabled': False, 'details': None, 'password': 'ignored'}]}])
        self.start()
        before = self.sql('SELECT enabled,details,password FROM children')
        self.assertEqual(before[0][:2], (1, '{"tags":["a","b"]}'))
        self.assertTrue(before[0][2].startswith('scrypt$'))
        self.node('''
import assert from 'node:assert/strict';
import Database from 'better-sqlite3';
import {verifyPassword} from './lib/util.js';
const db = new Database('app.db');
try { assert(verifyPassword('sample', db.prepare('SELECT password FROM children').get().password)); }
finally { db.close(); }
''')
        self.start()
        self.assertEqual(self.sql('SELECT enabled,details,password FROM children'), before)

    def test_valid_forward_and_cyclic_references_commit_as_one_graph(self):
        self.schema('''
CREATE TABLE IF NOT EXISTS folders (id TEXT PRIMARY KEY, parent TEXT REFERENCES folders(id));
CREATE TABLE IF NOT EXISTS notebooks (id TEXT PRIMARY KEY, first_entry TEXT NOT NULL REFERENCES entries(id));
CREATE TABLE IF NOT EXISTS entries (id TEXT PRIMARY KEY, notebook TEXT NOT NULL REFERENCES notebooks(id));
''')
        self.seed([
            {'table': 'folders', 'rows': [{'id': 'leaf', 'parent': 'root'}, {'id': 'root'}]},
            {'table': 'entries', 'rows': [{'id': 'opening', 'notebook': 'notes'}]},
            {'table': 'notebooks', 'rows': [{'id': 'notes', 'first_entry': 'opening'}]},
        ])
        self.node('''
import assert from 'node:assert/strict';
import Database from 'better-sqlite3';
import {initializeDatabase} from './db/initialize.js';
const db = new Database('app.db');
try {
  initializeDatabase(db);
  assert.equal(db.pragma('foreign_keys', {simple:true}), 1);
  assert.equal(db.pragma('defer_foreign_keys', {simple:true}), 0);
  assert.equal(db.inTransaction, false);
  assert.deepEqual(db.pragma('foreign_key_check'), []);
  assert.equal(db.prepare('SELECT count(*) AS n FROM __arcgen_seed_state').get().n, 1);
  // Ordinary application writes must still fail at the statement, inside a new transaction too.
  const insert = db.prepare('INSERT INTO folders (id,parent) VALUES (?,?)');
  assert.throws(() => insert.run('orphan', 'absent'), {code:'SQLITE_CONSTRAINT_FOREIGNKEY'});
  db.transaction(() => {
    assert.throws(() => insert.run('another', 'absent'), {code:'SQLITE_CONSTRAINT_FOREIGNKEY'});
  })();
} finally { db.close(); }
''')
        self.assertEqual(self.sql('SELECT id,parent FROM folders ORDER BY rowid'), [('leaf', 'root'), ('root', None)])
        self.assertEqual(self.sql('SELECT id,notebook FROM entries'), [('opening', 'notes')])
        self.assertEqual(self.sql('SELECT id,first_entry FROM notebooks'), [('notes', 'opening')])
        self.sql("UPDATE folders SET parent=NULL WHERE id='leaf'")
        self.sql("DELETE FROM folders WHERE id='root'")
        self.start()
        self.assertEqual(self.sql('SELECT id,parent FROM folders'), [('leaf', None)])

    def test_invalid_final_reference_rolls_back_marker_and_retries_same_connection(self):
        self.schema('CREATE TABLE IF NOT EXISTS folders (id TEXT PRIMARY KEY, parent TEXT REFERENCES folders(id));')
        self.seed([{'table': 'folders', 'rows': [{'id': 'ok'}, {'id': 'leaf', 'parent': 'absent'}]}])
        self.node('''
import assert from 'node:assert/strict';
import {writeFileSync} from 'node:fs';
import Database from 'better-sqlite3';
import {initializeDatabase} from './db/initialize.js';
const db = new Database('app.db');
try {
  assert.throws(() => initializeDatabase(db), {code:'SQLITE_CONSTRAINT_FOREIGNKEY'});
  assert.equal(db.inTransaction, false);
  assert.equal(db.pragma('foreign_keys', {simple:true}), 1);
  assert.equal(db.pragma('defer_foreign_keys', {simple:true}), 0);
  assert.deepEqual(db.prepare('SELECT * FROM folders').all(), []);
  assert.equal(db.prepare("SELECT 1 FROM sqlite_master WHERE name='__arcgen_seed_state'").get(), undefined);
  assert.throws(() => db.prepare("INSERT INTO folders VALUES ('orphan','absent')").run(),
    {code:'SQLITE_CONSTRAINT_FOREIGNKEY'});
  writeFileSync('db/tables/seed.json', JSON.stringify([{table:'folders', rows:[
    {id:'leaf', parent:'root'}, {id:'root'}]}]));
  initializeDatabase(db);
  assert.deepEqual(db.prepare('SELECT * FROM folders ORDER BY rowid').all(),
    [{id:'leaf', parent:'root'}, {id:'root', parent:null}]);
  assert.equal(db.prepare('SELECT count(*) AS n FROM __arcgen_seed_state').get().n, 1);
  assert.deepEqual(db.pragma('foreign_key_check'), []);
  assert.equal(db.pragma('defer_foreign_keys', {simple:true}), 0);
} finally { db.close(); }
''')

    def test_nested_initialization_preserves_outer_transaction_policy(self):
        self.schema('CREATE TABLE IF NOT EXISTS folders (id TEXT PRIMARY KEY, parent TEXT REFERENCES folders(id));')
        self.seed([{'table': 'folders', 'rows': [{'id': 'leaf', 'parent': 'root'}, {'id': 'root'}]}])
        self.node('''
import assert from 'node:assert/strict';
import Database from 'better-sqlite3';
import {initializeDatabase} from './db/initialize.js';
const db = new Database('app.db');
try {
  db.pragma('foreign_keys = ON');
  db.transaction(() => {
    assert.throws(() => initializeDatabase(db), {code:'SQLITE_CONSTRAINT_FOREIGNKEY'});
    assert.equal(db.inTransaction, true);
    assert.equal(db.pragma('defer_foreign_keys', {simple:true}), 0);
    assert.deepEqual(db.prepare('SELECT * FROM folders').all(), []);
    assert.equal(db.prepare("SELECT 1 FROM sqlite_master WHERE name='__arcgen_seed_state'").get(), undefined);
  })();
  // A caller which explicitly defers its own outer transaction retains that choice.
  db.transaction(() => {
    db.pragma('defer_foreign_keys = ON');
    initializeDatabase(db);
    assert.equal(db.pragma('defer_foreign_keys', {simple:true}), 1);
  })();
  assert.equal(db.pragma('defer_foreign_keys', {simple:true}), 0);
  assert.deepEqual(db.pragma('foreign_key_check'), []);
} finally { db.close(); }
''')

    def test_concurrent_startups_import_only_once_without_business_unique_keys(self):
        self.schema('CREATE TABLE IF NOT EXISTS records (title TEXT);')
        self.seed([{'table': 'records', 'rows': [{'title': 'One initial record'}]}])
        processes = [subprocess.Popen(['node', 'start.mjs', str(self.database)], cwd=self.root,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
        try:
            for process in processes:
                stdout, stderr = process.communicate(timeout=30)
                self.assertEqual(process.returncode, 0, stdout + stderr)
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        self.assertEqual(self.sql('SELECT title FROM records'), [('One initial record',)])

    def test_literal_identifiers_and_values_survive_initialization_and_restart(self):
        self.schema('''CREATE TABLE IF NOT EXISTS "account.preferences" (
  "display name" TEXT, "quoted""name" TEXT, "__proto__" TEXT, "has-flag" INTEGER,
  "detail.json" TEXT, "secret phrase" TEXT, "nullable" TEXT);
CREATE TABLE IF NOT EXISTS "a""b" ("first""last" TEXT);''')
        self.seed([
            {'table': 'account.preferences', 'hash': ['secret phrase'], 'rows': [{
                'display name': 'Cedar', 'quoted"name': 'Quoted', '__proto__': 'Ordinary column',
                'has-flag': True, 'detail.json': {'tags': ['a', 'b']},
                'secret phrase': 'Local sample', 'nullable': None}]},
            {'table': 'a"b', 'rows': [{'first"last': 'Second table'}]},
        ])
        self.start()
        rows = self.sql('SELECT * FROM "account.preferences"')
        self.assertEqual(rows[0][:5], ('Cedar', 'Quoted', 'Ordinary column', 1, '{"tags":["a","b"]}'))
        self.assertTrue(rows[0][5].startswith('scrypt$'))
        self.assertIsNone(rows[0][6])
        self.assertEqual(self.sql('SELECT * FROM "a""b"'), [('Second table',)])
        self.sql('UPDATE "account.preferences" SET "__proto__" = ?', ('User edit',))
        self.start()
        after = self.sql('SELECT * FROM "account.preferences"')[0]
        self.assertEqual(after[:3], ('Cedar', 'Quoted', 'User edit'))
        self.assertEqual(after[3:], rows[0][3:])

    def test_unknown_or_nul_identifier_rolls_back_without_an_initialization_marker(self):
        valid = {'table': 'records', 'rows': [{'id': 1, 'title': 'Cedar'}]}
        for wrong in ({'table': 'records', 'rows': [{'missing field': 'Value'}]},
                      {'table': 'records\x00suffix', 'rows': [{'title': 'Value'}]}):
            with self.subTest(wrong=wrong):
                self.seed([valid, wrong])
                self.start(success=False)
                self.assertEqual(self.sql('SELECT * FROM records'), [])
                self.assertEqual(self.sql("SELECT name FROM sqlite_master WHERE name='__arcgen_seed_state'"), [])
        self.seed([valid])
        self.start()
        self.assertEqual(self.sql('SELECT * FROM records'), [(1, 'Cedar')])
