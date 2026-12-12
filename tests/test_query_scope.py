"""Advisory query handling review on ordinary collection APIs."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from arcgen import checks, hook_rules
from arcgen.requirements import Requirement, Tree


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1' and os.getenv('ARC_TEST_APP_MODULES'),
                     'uses the installed TypeScript parser')
class QueryScope(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app = Path(temp.name)
        (self.app / 'node_modules').symlink_to(Path(os.environ['ARC_TEST_APP_MODULES']).resolve())
        self.path = self.app / 'backend/src/routes.ts'
        self.path.parent.mkdir(parents=True)

    def review(self, *handlers):
        code = '\n'.join(handlers)
        self.path.write_text(code)
        tree = Tree('CATALOG', {'CATALOG': Requirement('CATALOG', 'Catalog', 'Browse records.', None)})
        notes = checks.route_review(self.app, tree)
        self.assertEqual(self.path.read_text(), code)
        return notes

    def handler(self, *, selected='String(query.query.shelf ?? "") || defaults.primary',
                lookup='db.prepare("SELECT * FROM records WHERE owner = ?").all(who) as Item[]',
                use='', response='shelf, records: rows.map(row => row.title)'):
        return f"""api.get('/catalog', (query, reply) => {{
          const shelf = {selected};
          const rows = {lookup};
          {use}
          return reply.json({{{response}}});
        }});"""

    def test_echo_without_local_data_use_prompts_a_comparison(self):
        notes = self.review(self.handler(), self.handler(selected='query.query.period',
                            response='active: shelf, rows'))
        self.assertEqual(len(notes), 2, notes)
        self.assertIn('routes.ts:2: GET /catalog reads query.shelf', notes[0])
        self.assertIn('query.period', notes[1])
        self.assertIn('If it selects a subset', notes[0])
        self.assertEqual(checks.route_review(self.app), [])

    def test_original_diagnostics_keep_priority(self):
        notes = self.review(self.handler(), """api.get('/editor', (req, res) => {
          db.prepare("UPDATE cards SET active_step = 2 WHERE id = ?").run(req.id);
        });""")
        self.assertEqual(len(notes), 2)
        self.assertIn('writes cards.active_step', notes[0])
        self.assertEqual(checks.route_review(self.app), notes[:1])

    def test_bounded_and_advisory_for_opaque_helpers(self):
        notes = self.review(*(self.handler(use='scope(query);').replace("'/catalog'", f"'/catalog/{i}'")
                              for i in range(6)))
        self.assertEqual(len(notes), 3)
        self.assertTrue(all('check helper filtering' in note for note in notes))

    def test_real_uses_and_ambiguous_references_are_preserved(self):
        self.assertEqual(self.review(
            self.handler(lookup='db.prepare("SELECT * FROM records WHERE shelf = ?").all(shelf)'),
            self.handler(response='shelf, records:rows.filter(r => r.shelf === shelf)'),
            self.handler(response='shelf, records:rows.map(r => choose(shelf,r))'),
            self.handler(use='if (!valid(shelf)) return reply.json({error:true});'),
            self.handler(use='const sort = query.query.shelf;'),
            self.handler(use='processQuery(query.query);'),
            self.handler(use='processQuery(query.query[key]);'),
            self.handler(use="processQuery(query['query'].shelf);"),
            self.handler(use='function nested(shelf) { return shelf; }'),
            self.handler(selected='choose(query.query.shelf)'),
        ), [])

    def test_not_a_query_driven_list(self):
        self.assertEqual(self.review(
            self.handler(lookup='db.prepare("SELECT * FROM records").get()'),
            self.handler(response='shelf, count:rows.length'),
            self.handler(response='rows'),
            self.handler(selected='query.body.shelf'),
            self.handler(selected='other.query.shelf'),
            self.handler().replace('api.get', 'api.post'),
            self.handler().replace('reply.json', 'cache.json'),
            self.handler(lookup='[]', use='for (let rows=db.prepare("SELECT * FROM records").all(); rows.length;) break;'),
        ), [])

    def schema(self, sql):
        path = self.path.parent / 'db/tables/schema.sql'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(sql)
        return path

    def test_writes_in_helpers_and_routes_against_declared_columns(self):
        self.schema("""-- CREATE TABLE products (bogus);
            CREATE TABLE IF NOT EXISTS Products(
              id, label TEXT DEFAULT 'it''s, ; /* ),', price DECIMAL(10, 2),
              /* ignored, extra TEXT */ CHECK (label IN ('a', 'b')), PRIMARY KEY(id));
            CREATE UNIQUE INDEX by_label ON products(label);""")
        notes = self.review(
            'function write() { db.prepare("INSERT INTO PRODUCTS (id,Label,Price,tax) VALUES(?,?,?,?)").run(); }',
            'api.post("/new", (req, res) => db.prepare("INSERT OR IGNORE INTO products (source) SELECT id FROM items").run());',
            'db.prepare("INSERT INTO products (id,price,label) VALUES(?,?,?)");',
            'db.prepare("INSERT INTO products (rowid,_ROWID_,oid) VALUES(?,?,?)");',
            'db.prepare("INSERT INTO other(extra) VALUES(?)");',
            'db.prepare("INSERT INTO products (" + field + ") VALUES(?)");',
            'db.prepare("INSERT INTO products ([extra]) VALUES(?)");')
        self.assertEqual(len(notes), 2, notes)
        self.assertIn('routes.ts:1: INSERT into PRODUCTS names tax absent', notes[0])
        self.assertIn('routes.ts:2: INSERT into products names source absent', notes[1])
        self.assertEqual(checks.route_review(self.app), [])

    def test_skip_unknown_schema_grammar_and_untrusted_paths(self):
        statement = 'db.prepare("INSERT INTO items(tag) VALUES(?)");'
        base = 'CREATE TABLE items(id);'
        for sql in [base + ' ALTER TABLE items ADD tag;', base + ' /* ' * 15000,
                    "CREATE TABLE items(id, 'tag' TEXT);", 'CREATE TABLE items(id, "tag");',
                    base + ' ' * 262144]:
            self.schema(sql)
            self.assertEqual(self.review(statement), [])
        schema = self.schema(base)
        outside = self.app / 'other.sql'
        schema.rename(outside)
        schema.symlink_to(outside)
        self.assertEqual(self.review(statement), [])

    def test_schema_only_edit_can_expose_a_write_and_limits_feedback(self):
        self.path.write_text('\n'.join(f'db.prepare("INSERT INTO items(field{i}) VALUES(?)");' for i in range(7)))
        schema = self.schema('CREATE TABLE items(id);')
        ctx = SimpleNamespace(memory={}, state=SimpleNamespace(output=self.app,
            tree=Tree('A', {'A': Requirement('A', 'Inventory', 'Store items.', None)})))
        args = dict(path=str(schema.relative_to(self.app)))
        edit = hook_rules.edited_routes
        self.assertIsNone(edit(ctx, 'edit_file', args, 'failed'))
        self.assertIsNone(edit(ctx, 'edit_file', dict(path='backend/src/test.sql'), '1 lines written'))
        note = edit(ctx, 'edit_file', args, '1 lines written').note
        self.assertEqual(note.count('absent from its CREATE TABLE'), 3)
        self.assertIsNone(edit(ctx, 'edit_file', args, '1 lines written'))
