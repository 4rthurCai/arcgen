"""Opt-in Node integration: npm install, typecheck, build and smoke; never calls a model."""

import os
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from arcgen import checks


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 to run Node integration')
class NodeScaffoldTest(unittest.TestCase):
    def test_health_uses_the_port_reported_after_bind(self):
        source = """const fs = require('node:fs'), http = require('node:http');
const prefix = 'Application listening at http://localhost:';
if (process.env.PORT !== '0') throw new Error('Expected kernel port selection');
const server = http.createServer((req, res) => {
  fs.appendFileSync(process.env.DATABASE_URL + '.hits', req.url + '\\n');
  res.end(String(process.pid));
}).listen(0, '127.0.0.1', () => {
  process.stdout.write(prefix + FOREIGN);
  setTimeout(() => {
    console.log(' (another service)');
    console.log(prefix + '99999');
    process.stdout.write(prefix.slice(0, 12));
    setTimeout(() => console.log(prefix.slice(12) + server.address().port), 200);
  }, 240);
});"""
        with TemporaryDirectory() as directory:
            out = Path(directory)
            entry = out / 'backend/dist/server.js'
            entry.parent.mkdir(parents=True)
            with checks.Server(out, 'first') as first, checks.Server(out, 'second') as second:
                entry.write_text(source.replace('FOREIGN', '0'))
                self.assertTrue(first.start(5), first.log_tail())
                entry.write_text(source.replace('FOREIGN', str(first.port)))
                self.assertTrue(second.start(5), second.log_tail())
                self.assertNotEqual(first.url, second.url)
                self.assertEqual(checks._get(second.url), (200, str(second.process.pid)))
                self.assertEqual(Path(str(first.database) + '.hits').read_text(), '/api/health\n')
            entry.write_text("console.error('Cannot initialize database'); process.exit(1)")
            with checks.Server(out, 'first') as failed:
                self.assertFalse(failed.start(5))
                self.assertEqual(failed.port, 0)
                self.assertIn('Cannot initialize database', failed.log_tail())

    def test_dry_scaffold(self):
        with TemporaryDirectory(prefix='arc-dry-test-') as temporary:
            result = subprocess.run([sys.executable, 'scripts/dry_scaffold.py', str(Path(temporary) / 'app')],
                cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=600)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            app = Path(temporary) / 'app'
            # Check the actual Vite graph, including an asynchronously imported page.
            probe_app = Path(temporary) / 'pages-probe'
            pages = probe_app / 'src/pages'
            pages.mkdir(parents=True)
            (probe_app / 'node_modules').symlink_to(app / 'node_modules', target_is_directory=True)
            for name in ('vite.config.ts', 'page-modules.ts', 'jsx-spacing.ts', 'jsx-forms.ts', 'jsx-forms.cjs', 'package.json'):
                shutil.copy2(app / 'frontend' / name, probe_app / name)
            (probe_app / 'index.html').write_text('<script type="module" src="/src/main.ts"></script>')
            entry = probe_app / 'src/main.ts'
            entry.write_text('import "./pages/Queue"; document.onclick = () => import("./pages/Detail");')
            for name in ('Queue', 'Detail', 'Dispatch', 'Queue.spec'):
                (pages / f'{name}.tsx').write_text(f'document.title = "{name}";')
            def warnings():
                build = subprocess.run(['npm', 'run', 'build'], cwd=probe_app, capture_output=True, text=True)
                self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
                return [line for line in (build.stdout + build.stderr).splitlines() if '[plugin page-modules]' in line]
            missing = warnings()
            self.assertEqual(len(missing), 1, missing)
            self.assertIn('1 of the modules under src/pages (Dispatch.tsx)', missing[0])
            entry.write_text(entry.read_text() + '\nimport "./pages/Dispatch";')
            self.assertEqual(warnings(), [])
            subprocess.run(['node', '--input-type=module', '-e', """
import assert from 'node:assert/strict';
import {once} from 'node:events';
import {createServer} from 'node:http';
import {api} from './frontend/src/lib/api.ts';
const nativeFetch = globalThis.fetch;
const requests = [];
globalThis.fetch = async (path, options) => {
  requests.push(new Request(new URL(path, 'http://localhost'), options));
  return new Response('{}');
};
const upload = new FormData();
upload.append('file', new Blob(['AB']), 'input.txt');
await api('/upload', {method:'POST', body:upload});
assert.match(requests[0].headers.get('content-type'), /^multipart\\/form-data; boundary=/);
assert.equal(await (await requests[0].formData()).get('file').text(), 'AB');
await api('/text', {method:'POST', body:'a,b', headers:{'content-type':'text/csv', Accept:'text/plain'}});
assert.equal(requests[1].headers.get('Content-Type'), 'text/csv');
assert.equal(requests[1].headers.get('Accept'), 'text/plain');
assert.equal(await requests[1].text(), 'a,b');
await api('POST', '/record', {id: 42});
assert.equal(requests[2].headers.get('Content-Type'), 'application/json');
assert.deepEqual(await requests[2].json(), {id:42});
globalThis.fetch = nativeFetch;
const server = createServer();
server.listen(0, '127.0.0.1');
await once(server, 'listening');
try {
  const base = 'http://127.0.0.1:' + server.address().port;
  const controller = new AbortController();
  const received = once(server, 'request');
  const obsolete = api(base + '/old', {signal:controller.signal});
  const [request, pending] = await received;
  assert.equal(request.url, '/old');
  server.once('request', (req, res) => res.end(JSON.stringify(req.url)));
  assert.equal((await api('GET', base + '/current')).data, '/current');
  const rejected = assert.rejects(obsolete, {name:'AbortError'});
  controller.abort();
  pending.end('"obsolete"');
  await rejected;
} finally {
  server.closeAllConnections();
  server.close();
}
"""], cwd=app, check=True, timeout=30)
            fixture = app / 'frontend/src/pages/RoleProbePage.tsx'
            fixture.write_text('''
import { Link as NavLink } from "../lib/router";
import { useSearchParams as readQuery } from "../lib/router";
import { useEffect as effect, useState as state } from "react";
import { ModalDialog as Overlay } from "../lib/dialog";
import { ChoiceField as Picker } from "../lib/choice";
function Panels() {
  const params = readQuery();
  const selected = params.get("panel");
  const [panel, setPanel] = state(selected);
  const [draft, setDraft] = state(selected);
  effect(() => { if (selected) setPanel(selected); }, [selected]);
  effect(() => setDraft(selected), [selected]);
  return <>{panel === "incoming" && <form><input value={draft} /></form>}</>;
}
function Custom({Overlay}) { return <Overlay aria-label="Shadowed surface" />; }
const example = "Comment-only name";
function LabeledField({label, options}) { return <label>{label}<select>
  {options.map(item => <option key={item.value}>{item.label}</option>)}</select></label>; }
function Link({children}) { return <span>{children}</span>; }
export default function Probe({marked}) { return <>
  {/* <button>Comment-only name</button> */}
  <NavLink to="/">Create Group</NavLink>
  <Link>Read-only title</Link>
  <Link><button>Nested action</button></Link>
  <Link>{marked ? "Marked title" : "Default title"}</Link>
  <div role="menu"><button role={marked ? "menuitem" : undefined}>Move</button></div>
  <LabeledField label="Reference code" options={[{label: "Local delivery", value: "local"}]} />
  <button>{marked ? "Remove mark" : "Mark item"}</button>
  <section aria-label={"Entry list"} />
  <label htmlFor="entry"><span>Entry </span>title</label><input id="entry" />
  <h2 id="dialog-title">Confirm removal</h2>
  <div role="dialog" aria-labelledby="dialog-title" />
  <Overlay aria-label="Review changes" />
  <label htmlFor="dock">Receiving dock</label><Picker id="dock" options={["North", "South"]} />
  <Overlay role="alertdialog" aria-label="Discard changes" />
  <div aria-hidden="true"><button>Invisible action</button></div>
  <div role="status">Text-only notice</div>
  <div role="status" aria-label="Named notice">Named notice</div>
  <div><span>Ready</span><span role="status" aria-label="Pending">2</span>
    {marked && <b>Updated</b>}
    <strong>Shipped</strong><span role="status" aria-label="Dispatched">4</span>
    <span aria-hidden="true">Internal</span><span role="status" aria-label="Internal total">1</span></div>
</>; }
''')
            scanner = Path(__file__).resolve().parents[1] / 'arcgen/jsx_roles.cjs'
            scanned = subprocess.run(['node', str(scanner), str(app)], capture_output=True, text=True, timeout=30)
            self.assertEqual(scanned.returncode, 0, scanned.stderr)
            evidence = [e for e in json.loads(scanned.stdout) if e['file'].endswith('RoleProbePage.tsx')]
            def roles(name):
                return {e['role'] for e in evidence if name in e['names']}
            self.assertIn('link', roles('Create Group'))
            self.assertEqual(roles('Review changes'), {'dialog'})
            self.assertEqual([e['role'] for e in evidence if e['tag'] == 'Picker' and 'Receiving dock' in e['names']], ['combobox'])
            self.assertEqual(roles('Discard changes'), {'alertdialog'})
            self.assertNotIn('dialog', roles('Shadowed surface'))
            self.assertNotIn('button', roles('Create Group'))
            self.assertNotIn('link', roles('Read-only title'))
            self.assertEqual([e.get('wrapper_labels', []) for e in evidence if e['tag'] == 'Link'],
                             [['Read-only title'], [], ['Marked title', 'Default title']])
            self.assertEqual(next(e['wrapper_labels'] for e in evidence if e['tag'] == 'LabeledField'),
                             ['Reference code'])
            self.assertEqual(next(e['option_labels'] for e in evidence if e['tag'] == 'LabeledField'),
                             ['Local delivery'])
            self.assertIn('button', roles('Mark item'))
            self.assertIn('button', roles('Remove mark'))
            self.assertIn('region', roles('Entry list'))
            self.assertIn('textbox', roles('Entry title'))
            self.assertIn('dialog', roles('Confirm removal'))
            self.assertFalse(roles('Comment-only name'))
            self.assertFalse(roles('Invisible action'))
            # Playwright gives status elements no name from their text, so only aria-label counts.
            self.assertFalse(roles('Text-only notice'))
            self.assertIn('status', roles('Named notice'))
            review = subprocess.check_output(['node', str(scanner), str(app), '--review'], text=True)
            query_notes = [line for line in json.loads(review)['feedback'] if 'copies a URL query' in line]
            self.assertEqual(len(query_notes), 1)
            self.assertIn('into panel after rendering', query_notes[0])
            def menu_findings(report):
                return [line for line in json.loads(report)['feedback']
                        if 'RoleProbePage.tsx' in line and 'ARIA menu' in line]
            self.assertEqual(len(menu_findings(review)), 1)
            fixture.write_text(fixture.read_text().replace('marked ? "menuitem" : undefined',
                                                           'marked ? "menuitem" : "menuitemcheckbox"'))
            self.assertEqual(menu_findings(subprocess.check_output(
                ['node', str(scanner), str(app), '--review'], text=True)), [])
            captions = {e['names'][0]: e['readout'] for e in json.loads(review)['elements']
                        if e['file'].endswith('RoleProbePage.tsx') and e.get('readout')}
            self.assertEqual({key: v['caption'] for key, v in captions.items()}, {'Pending':'Ready','Dispatched':'Shipped'})
            self.assertEqual(captions['Pending']['group'], captions['Dispatched']['group'])
            # An actual parsed sibling button must not conceal a wrong-role Link on this page.
            (app / 'frontend/src/pages/SiblingPage.tsx').write_text(
                'export default function SiblingPage() { return <button>Create Group</button>; }')
            from arcgen import contract
            from arcgen.requirements import Requirement, Tree
            tree = Tree('FEATURE', {'FEATURE': Requirement('FEATURE', 'Groups',
                '"Create Group"(role=button)', None)})
            value = {'modules': [{'id': 'groups', 'requirements': ['FEATURE'], 'pages': [
                {'component': 'RoleProbePage', 'ui': {'FEATURE:1': 'groups'}},
                {'component': 'SiblingPage', 'ui': {}}]}]}
            checked = contract.check(app, value, tree)
            self.assertIsNone(checked['checker_error'])
            self.assertEqual(checked['counts']['wrong_role'], 1)
            self.assertEqual(checked['counts']['present'], 0)
            # Keep the generated page out of the build. The source reviewer only needs its JSX.
            archive = app.parent / 'archived-feedback'
            pages = archive / 'frontend/src/pages'
            shutil.copytree(Path(__file__).parent / 'fixtures/submission-50-feedback', pages)
            (archive / 'node_modules').symlink_to(app / 'node_modules', target_is_directory=True)
            (pages / 'CurrentProbe.tsx').write_text("""import {Link as Navigate} from '../lib/router';
export function Menu({route, props, external, flag, mode}: {route:string, props:object, external:string, flag:boolean, mode:'page'}) { return <>
  <a aria-current={route === '/queue' ? "page" : undefined}/>
  <Navigate aria-current={route === 'home' ? 'true' : undefined} to="/" />
  <a aria-current='step' {...props}/>
  <a {...props} aria-current={'step'}/>
  <a aria-current={external}/>
  <a aria-current={route === '/profile'}/>
  <a aria-current={false && 'location'}/>
  <a aria-current={route ? (external ? 'page' : undefined) : null}/>
  <Badge aria-current="location"/>
  <a aria-current={flag}/>
  <a aria-current={mode}/>
</>; }""")
            file = 'frontend/src/pages/CurrentProbe.tsx'
            for wanted, lines in [('page', ['4', '6', '8', '12']), ('true', ['3', '6', '10', '13'])]:
                state_tree = Tree('R', {'R': Requirement('R', 'Navigation', 'selected uses current=' + wanted, None)})
                review = contract.check(archive, {'free': True}, state_tree, review_current=True)
                self.assertIsNone(review['checker_error'])
                self.assertEqual([m.split(':')[1] for m in review['aria_current'][file]], lines)
            (archive / file).unlink()
            page = pages / 'PassengersPage.tsx'
            original = page.read_text()
            def review():
                report = contract.check(archive, {'free': True}, tree, review_titles=True)
                self.assertIsNone(report['checker_error'])
                return report.get('feedback_review', [])
            findings = review()
            self.assertEqual(len(findings), 1)
            self.assertIn('PassengersPage.tsx:5 and :10', findings[0])
            modal = original.replace('<div role="dialog"', '<Overlay').replace(
                '</form>\n          </div>', '</form>\n          </Overlay>')
            page.write_text('import {ModalDialog as Overlay} from "../lib/dialog";\n' + modal)
            self.assertTrue(any('page alert and a dialog alert' in note for note in review()))
            page.write_text(original)
            from arcgen import hook_rules
            from arcgen.agent_tools import Tools
            from arcgen.hooks import Context, Hooks
            session = Tools(archive, {'free': True}, tree, {}, lambda: 10000)
            hooks = Hooks(hook_rules.default_hooks(), Context(session, 'repair'))
            self.assertEqual(hooks.before_model(), findings)
            self.assertEqual(hooks.before_model(), [])
            record_page = pages / 'Selection.tsx'
            record_tree = Tree('R', {'R': Requirement('R', 'Selection',
                '"Selection"(role=region)', None, scenarios=[{'id': 'S', 'steps': [
                    {'Then': 'Selection contains exactly those two named records.'}]}])})
            def record_feedback(body, owner='Region name="Selection"'):
                record_page.write_text('export function Items({items}) { return <' + owner + '>' + body
                    + '</' + owner.split()[0] + '>; }')
                report = contract.check(archive, {'free': True}, record_tree, review_titles=True)
                self.assertIsNone(report['checker_error'])
                return report.get('record_review', [])
            mapping = 'items.map(item => <span key={item.id}>{item.label}</span>)'
            body = '<div className="row">{items.length === 0 ? <span>Empty</span> : ' + mapping + '}</div>'
            self.assertEqual(len(record_feedback(body)), 1)
            self.assertEqual(len(record_feedback(body, 'section aria-label="Selection"')), 1)
            self.assertFalse(record_feedback(body, 'section aria-label="Other"'))
            self.assertFalse(record_feedback(body.replace('<span key=', '<span role="group" aria-label={item.label} key=')))
            self.assertFalse(record_feedback(body.replace('<span key=', '<span {...item.props} key=')))
            self.assertFalse(record_feedback('<article aria-label="Named record">' + body + '</article>'))
            self.assertFalse(record_feedback('<span>Results</span>' + body))
            record_tree.nodes['R'].scenarios[0]['steps'][0]['Then'] = 'Selection displays the chosen labels.'
            self.assertFalse(record_feedback(body))
            record_page.unlink()
            page.write_text(original.replace('{error &&', '{!addOpen && error &&', 1))
            self.assertEqual(review(), [])  # Different active surfaces legitimately use the same message.
            page.write_text(original.replace('<form>', '<form hidden>'))
            self.assertEqual(review(), [])
            page.write_text(original.replace('{error}</div>', '{summary}</div>', 1))
            self.assertEqual(review(), [])
            # A mismatched JSX tag fails vite's esbuild transform; the repair loop hears it at write time.
            from arcgen import checks
            shutil.copyfile(app / 'frontend/tsconfig.json', archive / 'frontend/tsconfig.json')
            relative = 'frontend/src/pages/ContactPage.tsx'
            broken_contact = '''type Metadata = DeclaredElsewhere;
export function Contact({value}) {
  const display = String(value);
  if (typeof optionalGlobal === 'undefined') console.log(display);
  return <section>{formatDisplay(value)}</section>;
}'''
            result = session.write_file(relative, broken_contact)
            self.assertIn("Cannot find name 'formatDisplay'", result)
            self.assertNotIn('DeclaredElsewhere', result)
            self.assertNotIn('optionalGlobal', result)
            # An interrupted build can also leave this error for the first repair turn.
            inherited = Tools(archive, {'free': True}, tree, {}, lambda: 10000)
            runtime_hook = [h for h in hook_rules.default_hooks() if h.name == 'inherited_runtime_names']
            followup = Hooks(runtime_hook, Context(inherited, 'repair'))
            self.assertIn("Cannot find name 'formatDisplay'", '\n'.join(followup.before_model()))
            self.assertEqual(followup.before_model(), [])
            stop_hook = [h for h in hook_rules.default_hooks() if h.name == 'check_runtime_names_at_stop']
            stopping = Hooks(stop_hook, Context(inherited, 'repair'))
            self.assertIn("Cannot find name 'formatDisplay'", stopping.before_stop('finish'))
            fixed_note = session.edit_file(relative, 'formatDisplay(value)', 'display')
            self.assertNotIn('Runtime source checks', fixed_note)
            result = session.shell("sed -i.bak 's/{display}/{wrongDisplay}/' " + relative)
            self.assertIn("Cannot find name 'wrongDisplay'", result)
            sort_path = 'frontend/src/pages/ListPage.tsx'
            def sort_review(expression, display, prelude=''):
                source = f'''function List({{items, mode}}) {{
  const ordered = {expression};
  {prelude}
  return <ul>{{{display}.map(item => <li>{{item.name}}</li>)}}</ul>;
}}'''
                (app / sort_path).write_text(source)
                return checks.list_order(app, sort_path, source)
            copied = 'mode ? [...items].sort(compare) : items'
            self.assertIn('JSX at line 4 renders items.map()', sort_review(copied, 'items'))
            self.assertIn('sorted result is unused', sort_review('items.toSorted(compare)', 'items'))
            self.assertEqual(sort_review(copied, 'ordered'), '')
            self.assertEqual(sort_review('items.sort(compare)', 'items'), '')
            self.assertEqual(sort_review(copied, 'items', 'onExport(() => ordered);'), '')
            self.assertEqual(sort_review(copied, 'others', 'if (mode) { const items = local; return <ul>{items.map(render)}</ul>; }'), '')
            (app / 'frontend/src/pages/BrokenPage.tsx').write_text(
                'export default function BrokenPage() { return <section><p>x</p></div>; }')
            self.assertIn('does not match', checks.syntax(app, 'frontend/src/pages/BrokenPage.tsx'))
            self.assertEqual(checks.syntax(app, 'frontend/src/pages/SiblingPage.tsx'), '')
            # The build puts back the space JSX drops between elements on separate lines, in text elements only.
            probe = app / 'frontend/spacing-probe.mts'
            probe.write_text('import { separate } from "./jsx-spacing.ts";\nconsole.log(JSON.stringify([\n'
                '  separate(`<td>\\n  <span>G1</span>\\n  <span>Shanghai</span>\\n</td>`),\n'
                '  separate(`<p>\\n  <Link to="/">book</Link>\\n  .\\n</p>`),\n'
                '  separate(`<tr>\\n  <td>1</td>\\n  <td>2</td>\\n</tr>`),\n'
                '  separate(`<Card>\\n  <A />\\n  <B />\\n</Card>`)]));\n')
            spaced = subprocess.run(['node', str(probe)], capture_output=True, text=True, timeout=30)
            self.assertEqual(spaced.returncode, 0, spaced.stderr)
            cell, sentence, row, card = json.loads(spaced.stdout)
            self.assertEqual(cell, '<td>\n  <span>G1</span>{" "}\n  <span>Shanghai</span>\n</td>')
            self.assertNotIn('{" "}', sentence + row + card)
            route = app / 'backend/src/routes/workflow-probe.ts'
            route.write_text("""
router.get('/drafts', (req, res) => {
  db.prepare('SELECT * FROM drafts WHERE owner_id = ?').all(req.user);
  db.prepare('UPDATE drafts SET visits = visits + 1 WHERE owner_id = ?').run(req.user);
  db.prepare('UPDATE drafts SET current_step = 2 WHERE owner_id = ?').run(req.user);
});
router.post('/drafts', (req, res) => {
  const exists = db.prepare('SELECT * FROM drafts WHERE reference = ?').get(req.body.ref);
  if (exists) return res.status(409).end();
  db.prepare('INSERT INTO drafts (owner_id,reference,title) VALUES (?,?,?)').run(req.user, req.body.ref, req.body.title);
});
""")
            findings = [s for s in checks.route_review(app) if route.name in s]
            self.assertEqual(len(findings), 2, findings)
            self.assertIn('drafts.current_step', findings[0])
            self.assertIn('reference without owner_id', findings[1])
            scoped = route.read_text().replace("  db.prepare('UPDATE drafts SET current_step", """
});
router.post('/drafts/advance', (req, res) => {
  db.prepare('UPDATE drafts SET current_step""").replace(
                "WHERE reference = ?').get(req.body.ref)", "WHERE owner_id = ? AND reference = ?').get(req.user, req.body.ref)")
            route.write_text(scoped)
            replay = [s for s in checks.route_review(app) if route.name in s]
            self.assertEqual(len(replay), 1, replay)
            self.assertIn('rejects every match', replay[0])
            route.write_text(scoped.replace('if (exists) return res.status(409).end();', """
  if (exists) {
    if (exists.title === req.body.title) return res.json(exists);
    return res.status(409).end();
  }"""))
            self.assertFalse([s for s in checks.route_review(app) if route.name in s])
            preview = "router.get('/changes', (req, res) => res.json({excerpt: row.body.slice(0, 8)}));"
            route.write_text(preview)
            description = 'The activity shows an excerpt. The sample revision body is: Resume processing after review.'
            example = Tree('R', {'R': Requirement('R', 'Revision', description, None)})
            state = Tools(app, {'free': True}, example, {}, lambda: 10000)
            ctx = Context(state, 'build')
            args = {'path': str(route.relative_to(app))}
            notice = hook_rules.edited_routes(ctx, 'write_file', args, '1 lines written')
            self.assertIn('offset 8 of 31', notice.note)
            self.assertIsNone(hook_rules.edited_routes(ctx, 'write_file', args, '1 lines written'))
            self.assertFalse(hook_rules.route_semantics(ctx, 'finish'))
            for permitted in [preview.replace('0, 8', '0, 6'), preview.replace('row.body', 'row.description'),
                              preview.replace('excerpt:', 'recordIds:'), preview.replace('slice(0, 8)', 'trim()'),
                              preview.replace('0, 8', '0, userLimit')]:
                route.write_text(permitted)
                self.assertFalse(checks.route_review(app, example), permitted)
            route.write_text(preview)
            example.nodes['R'].scenarios = [{'steps': [{'Then': 'The excerpt is limited to eight characters.'}]}]
            self.assertFalse(checks.route_review(app, example))
            fixture = {'id': 'previous-dispatch', 'steps': [{'Given':
                'An existing dispatch is titled "Quarry shipment". There is no existing file "absent.txt".'}]}
            example = Tree('R', {'R': Requirement('R', 'Dispatch', '', None, scenarios=[fixture])})
            from arcgen.requirements import existing_record_values
            self.assertEqual(existing_record_values(example), {'Quarry shipment': 'previous-dispatch'})
            routes = """router.post('/drafts', (req, res) => {
  const created = db.prepare('INSERT INTO drafts (owner) VALUES (?)').run(req.user);
  db.prepare("INSERT INTO lines (parent,title,amount) VALUES (?, 'Quarry shipment', 12)").run(created.lastInsertRowid);
});
router.post('/invoices', (req, res) => {
  const created = db.prepare('INSERT INTO invoices (owner) VALUES (?)').run(req.user);
  db.prepare("INSERT INTO entries (parent,title,amount) VALUES (?, 'Quarry shipment', 3)").run(created.lastInsertRowid);
});"""
            route.write_text(routes)
            findings = checks.route_review(app, example)
            self.assertEqual(len(findings), 1, findings)
            self.assertIn('previous-dispatch', findings[0])
            self.assertNotIn('Quarry shipment', findings[0])
            second = 'db.prepare("INSERT INTO entries'
            for control in (
                routes.replace("?, 'Quarry shipment', 3)", "?, ?, 3)").replace(
                    '3)").run(created.lastInsertRowid)', '3)").run(created.lastInsertRowid, req.body.title)'),
                routes.replace(second, 'if (req.body.useTemplate) ' + second),
                routes.replace(second, 'return;\n  ' + second),
                routes.replace('const created = db.prepare(\'INSERT INTO invoices',
                               'if (req.body.other) { const created = db.prepare(\'INSERT INTO invoices')
                      .replace(second, '}\n  ' + second),
            ):
                route.write_text(control)
                self.assertFalse(checks.route_review(app, example))
            # Replay minimal handlers from the two generated sites with the shipped scanner.
            archive = app.parent / 'archived-routes'
            samples = Path(__file__).parent / 'fixtures/submission-48-routes'
            shutil.copytree(samples, archive / 'backend/src/routes')
            (archive / 'node_modules').symlink_to(app / 'node_modules', target_is_directory=True)
            issues = checks.route_review(archive)
            self.assertEqual(len(issues), 2, issues)
            self.assertTrue(any('checkout.ts:' in s and 'writes checkout_states.stage' in s for s in issues), issues)
            self.assertTrue(any('passengers.ts:' in s and 'id_number without user_id' in s for s in issues), issues)
