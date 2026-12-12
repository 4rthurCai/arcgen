"""Page/dialog feedback review follows text and bindings, not ARIA styling."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from arcgen import free_scaffold


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for Node controls')
class FeedbackReviewTest(unittest.TestCase):
    def setUp(self):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('provide cached ARC_TEST_APP_MODULES')
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.app = Path(temporary.name)
        (self.app / 'node_modules').symlink_to(Path(modules).resolve())
        self.pages = self.app / 'frontend/src/pages'
        self.pages.mkdir(parents=True)

    def review(self, *options):
        scanner = Path(__file__).resolve().parents[1] / 'arcgen/jsx_roles.cjs'
        return json.loads(subprocess.check_output(
            ['node', str(scanner), str(self.app), '--review', *options], text=True, timeout=30))['feedback']

    def test_conditional_form_entry_is_evidence_in_the_first_repair_request_only(self):
        from unittest.mock import patch
        from arcgen import agent, config, contract, entry, llm
        from arcgen.requirements import Requirement, Tree

        tree = Tree('R', {'R': Requirement('R', 'Catalog', '', None, scenarios=[
            {'id': 'EDIT', 'steps': [{'When': 'Click "Save", then open the catalog page, click "Edit", '
                'enter the title, and click "Edit".', 'Then': 'The title changes.'}]}])})
        initial = {'passed': 0, 'total': 1, 'exit': 1, 'tests': {'EDIT': {'passed': False}}}
        spec = free_scaffold.spec(tree)
        src = self.pages / 'List.tsx'
        source = """import {Link as Go} from '../lib/router';
function Catalog({active}) {
  if (!active) { return (<Go to="/draft">Edit</Go>); }
  return <span>Active</span>;
}"""
        src.write_text(source)
        with patch.object(config, 'WEB_PROFILE', 'full'), \
                patch.object(agent, '_agent_choice', side_effect=llm.ToolsUnsupported('offline')) as choose:
            agent.run(self.app, spec, tree, initial, {}, lambda: 1000)
            prompt = '\n'.join(m['content'] for m in choose.call_args.args[0])
            self.assertEqual(prompt.count('Form re-entry (EDIT)'), 1)
            self.assertEqual(prompt.count('List.tsx:3 conditionally returns a link'), 1)
            self.assertEqual(src.read_text(), source)

        def review(profile='full'):
            with patch.object(config, 'WEB_PROFILE', profile):
                return contract.check(self.app, spec, tree, reentries=entry.form_reentries(tree))

        plain = contract.check(self.app, spec, tree)
        result = review()
        self.assertIn('two actions in EDIT', result.pop('reentry_review')[0])
        self.assertEqual(result, plain)
        self.assertEqual(review('core-feedback'), plain)
        src.write_text(source.replace('<Go to="/draft">Edit</Go>', '<button>Edit</button>'))
        self.assertIn('returns a button', review()['reentry_review'][0])
        for variant in [
                source.replace('Catalog({active})', 'Catalog({active, Go})'),
                source.replace('to="/draft"', 'to="/draft" {...attrs}'),
                source.replace('>Edit<', '>edit<'),
                source.replace('>Edit<', '>{active ? "Edit" : "Create"}<'),
                source + '\nfunction Other() { if (active) return <button>Edit</button>; return null; }',
                'rows.map(row => { if (row.open) return <button>Edit</button>; return null; });',
                'function List() { function Nested() { if (open) return <button>Edit</button>; return null; }}',
                source.replace('if (!active)', ''),
                source.replace('return <span>Active</span>;', ''),
                source.replace('return (<Go', 'return () => (<Go')]:
            src.write_text(variant)
            result = review()
            self.assertIsNone(result.get('checker_error'))
            self.assertNotIn('reentry_review', result)

    def test_navigation_loading_returns_share_one_optional_repair_note(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from arcgen import config, contract, hook_rules
        from arcgen.hooks import Context
        from arcgen.requirements import Requirement, Tree

        tree = Tree('R', {'R': Requirement('R', 'Travel', '', None)})
        spec = free_scaffold.spec(tree)
        overview = self.pages / 'Atlas.tsx'
        detail = self.pages / 'Detail.tsx'
        overview.write_text("""import {Shelf as Sections} from './Regions';
function Atlas({details}) {
  if (!details) return <Spinner />;
  return <main><Sections details={details}/></main>;
}""")
        (self.pages / 'Regions.tsx').write_text("""export function Shelf({details}) {
  return (<section><nav><a href={details.url}>Guide</a></nav></section>);
}""")
        detail.write_text("""function Actions() { return <nav><a href="/help">Help</a></nav>; }
function Detail({busy}) {
  if (busy) return <Loading/>;
  return <Actions/>;
}""")
        with patch.object(config, 'WEB_PROFILE', 'full'):
            before = contract.check(self.app, spec, tree)
            review = contract.check(self.app, spec, tree, review_feedback=True)
            self.assertEqual(len(review.pop('navigation_review')), 2)
            self.assertEqual(before, review)
            ctx = Context(SimpleNamespace(free=True, tree=tree, spec=spec, output=self.app, revision=1), 'repair')
            hook_rules.names_baseline(ctx)
            note = hook_rules.dialog_feedback(ctx).note
            self.assertIn('Atlas.tsx:3 and :4', note)
            self.assertIn('Detail.tsx:3 and :4', note)
            self.assertIn('Wait for access', note)
            self.assertNotIn('navigation_review', contract.check(self.app, spec, tree, review_titles=True))
            self.assertEqual(len(ctx.memory['feedback_review_sent']), 1)
            for page in (overview, detail):
                page.write_text('\n' + page.read_text())
            ctx.state.revision += 1
            hook_rules._names_state(ctx)
            self.assertIsNone(hook_rules.dialog_feedback(ctx))
            overview.unlink()
            (self.pages / 'Next.tsx').write_text('function Next({busy}) { if (busy) return <Skeleton/>; return <nav/> }')
            ctx.state.revision += 1
            hook_rules._names_state(ctx)
            followup = hook_rules.dialog_feedback(ctx).note
            self.assertIn('Next.tsx', followup)
            self.assertNotIn('Detail.tsx', followup)
        with patch.object(config, 'WEB_PROFILE', 'core-feedback'):
            self.assertNotIn('navigation_review', contract.check(self.app, spec, tree, review_feedback=True))

    def test_navigation_review_does_not_guess_ownership_from_names(self):
        from arcgen import contract
        from arcgen.requirements import Requirement, Tree

        tree = Tree('R', {'R': Requirement('R', 'Travel', '', None)})
        spec = free_scaffold.spec(tree)
        (self.pages / 'Regions.tsx').write_text('export function Trail() {return <nav/>}')
        page = self.pages / 'Details.tsx'
        source = """import {Trail} from './Regions';
function Info({busy}) {
  if (busy) return <Spinner/>;
  return <Trail/>;
}"""
        for index, (old, new) in enumerate([
                ('{busy}', '{busy, Trail}'), ('./Regions', './Missing'), ('import {', 'import type {'),
                ('<Spinner/>', '<Notice/>'), ('<Trail/>', '<main>{items.map(() => <Trail/>)}</main>'),
                ('<Trail/>', '<Layout render={() => <Trail/>}/>'), ('<Trail/>', '<main>Trail</main>'),
                ('if (busy) return <Spinner/>;', ''), ('<Trail/>', '<Trail>')]):
            (self.pages / f'Negative{index}.tsx').write_text(source.replace(old, new))
        page.write_text(source)
        for ext in ('.ts', '.jsx'):
            sibling = self.pages / ('Regions' + ext)
            sibling.write_text('export function Trail() {return null}')
            self.assertNotIn('navigation_review', contract.check(self.app, spec, tree, review_feedback=True))
            sibling.unlink()
        finding, = contract.check(self.app, spec, tree, review_feedback=True)['navigation_review']
        self.assertIn('Details.tsx', finding['note'])

    def test_scoped_link_review_is_bounded_and_independent_of_rendered_names(self):
        page = self.pages / 'Folders.tsx'
        rows = """import {useEffect as watch, useState as state} from 'react';
import {api as load} from '../lib/api';
import {Link as Open} from '../lib/router';
function Folders({member}) {
  const [folders, setFolders] = state([]), controller = new AbortController();
  watch(() => {
    let active = true;
    load('/folders', {signal: controller.signal}).then(reply => {
      if (active && reply.ok) setFolders(reply.data);
    });
    return () => { active = false; };
  }, [member /* comment excluded */ ?.id]);
  return <aside>{folders.map(f => <Open to="/" {...extra} href={'/view/' + f.slug}>Browse</Open>)}</aside>;
}"""
        page.write_text(rows)
        (self.pages / 'Archive.tsx').write_text(rows)
        (self.pages / 'Records.tsx').write_text("""import {useEffect, useState} from 'react';
import {api} from '../lib/api';
import {useSearchParams as locationQuery} from '../lib/router';
function Details() {
  const params = locationQuery();
  const selected = params.get('chapter') ?? '';
  const [item, store] = useState(null);
  useEffect(() => { api('/section/' + selected).then(response => store(response.data)); }, [selected]);
  if (!item) return null;
  return <a href={'/notes/' + item.code}>New note</a>;
}""")
        self.assertEqual(self.review(), [])
        notes = self.review('--read-links')
        self.assertEqual(len(notes), 2, notes)
        self.assertTrue(any(':12 and :13 GET effect depends on member?.id and updates folders' in s for s in notes))
        self.assertTrue(any(':8 and :10 GET effect depends on selected and updates item' in s for s in notes))
        scanner = Path(__file__).resolve().parents[1] / 'arcgen/jsx_roles.cjs'
        def scan(*args):
            return json.loads(subprocess.check_output(['node', str(scanner), str(self.app), *args], text=True))
        self.assertEqual(scan(), scan('--review', '--read-links')['elements'])
        self.assertEqual(page.read_text(), rows)
        (self.pages / 'Archive.tsx').unlink()
        records = self.pages / 'Records.tsx'
        page.write_text(rows + '\n' + records.read_text())
        records.unlink()
        self.assertEqual(len(self.review('--read-links')), 2)

    def test_link_review_declines_shadowed_unknown_and_explicitly_reset_sources(self):
        source = """import {useEffect,useState} from 'react';
import {api} from '../lib/api';
import {Link} from '../lib/router';
function Catalog({account}) {
  const [records, update] = useState([]);
  useEffect(() => {
    api('GET', '/items').then(result => update(result.data));
  }, [account.key]);
  return records.map(row => <Link to={row.href}>View</Link>);
}"""
        changes = [
            ('../lib/api', '../clients/api'), ('../lib/router', '../mock/router'),
            ("'react'", "'other'"), ("'GET'", "'POST'"), ('account.key', 'counter'),
            ("'GET', '/items'", "'/items', {method:'PATCH'}"),
            ("'GET', '/items'", "'/items', {method}"), ("'GET', '/items'", "'/items', {...options}"),
            ("'GET', '/items'", "'/items', {[key]:'get'}"), ("'GET', '/items'", "...args"),
            ("api('GET', '/items')", "const opts = {method:'POST'} as const; api('GET', opts)"),
            ("api('GET'", "update([]); api('GET'"), ('row.href', "'/fixed'"),
            ('{account}', '{account, api}'), ('{account}', '{account, Link}'),
            ('result =>', '(result, update) =>'), ('return records.map', 'return other.map'),
            ('to={row.href}', 'to={((row) => row.href)(other)}'),
            ('to={row.href}', 'to={row.href} href="/"'),
            ('to={row.href}', '{...unknown} to={row.href}'),
            ('to={row.href}', 'href={row.href} {...unknown}'),
            ('useState([])', 'customState([])'), ('useEffect(()', 'customEffect(()'),
        ]
        for i, (old, new) in enumerate(changes):
            self.assertIn(old, source)
            (self.pages / f'Case{i}.tsx').write_text(source.replace(old, new))
        self.assertEqual(self.review('--read-links'), [])

    def test_read_advice_only_uses_the_existing_optional_edit_channel(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from arcgen import config, contract, hook_rules
        from arcgen.hooks import Context
        from arcgen.requirements import Requirement, Tree

        tree = Tree('R', {'R': Requirement('R', 'Catalog', '', None)})
        spec = free_scaffold.spec(tree)
        page = self.pages / 'Catalog.tsx'
        source = """import {useEffect,useState} from 'react';
import {api} from '../lib/api';
function Catalog({session}) {
  const [entry, setEntry] = useState(null);
  useEffect(() => {
    api('GET', '/entry/' + session.id).then(result => setEntry(result.data));
  }, [session.id]);
  return entry && <a href={entry.target}>Read</a>;
}"""
        page.write_text(source)
        with patch.object(config, 'WEB_PROFILE', 'full'):
            ctx = Context(SimpleNamespace(free=True, tree=tree, spec=spec, output=self.app, revision=1), 'repair')
            hook_rules.names_baseline(ctx)
            self.assertIn('GET effect depends on session.id', hook_rules.dialog_feedback(ctx).note)
            page.write_text('\n' + source)
            ctx.state.revision += 1
            hook_rules._names_state(ctx)
            self.assertIsNone(hook_rules.dialog_feedback(ctx))
            self.assertNotIn('feedback_review', contract.check(self.app, spec, tree, review_titles=True))
        with patch.object(config, 'WEB_PROFILE', 'core-feedback'):
            self.assertNotIn('feedback_review', contract.check(self.app, spec, tree, review_feedback=True))

    def test_plain_text_alerts_and_exclusions(self):
        outside = '{notice && <p>{notice}</p>}'
        inside = '{notice && <span>{notice}</span>}'
        modal = '{open && <Overlay aria-label="Edit delivery">BODY</Overlay>}'
        cases = {
            'plain': (outside, modal.replace('BODY', inside), True),
            'mixed': (outside.replace('<p>', '<div role="alert">').replace('</p>', '</div>'),
                      modal.replace('BODY', inside), True),
            'alerts': ('<p role="alert">{notice}</p>',
                       modal.replace('BODY', '<p role="alert">{notice}</p>'), True),
            'unguarded': ('<p>{notice}</p>', modal.replace('BODY', inside), False),
            'record': ('<h2>{notice}</h2>', modal.replace('BODY', '<h2>{notice}</h2>'), False),
            'exclusive': ('{!open && ' + outside[1:-1] + '}', modal.replace('BODY', inside), False),
            'same_page': (outside, inside, False),
            'two_dialogs': (modal.replace('BODY', outside), modal.replace('BODY', inside), False),
            'different': (outside, modal.replace('BODY', inside.replace('notice', 'other')), False),
            'shadow': (outside, '{open && ((notice) => <Overlay>' + inside + '</Overlay>)(other)}', False),
            'unknown_wrapper': (outside, modal.replace('Overlay', 'Popup').replace('BODY', inside), False),
            'hidden': ('<section hidden>' + outside + '</section>', modal.replace('BODY', inside), False),
            'aria_hidden': (outside, modal.replace('BODY', '<div aria-hidden="true">' + inside + '</div>'), False),
            'css_hidden': ('<div className="hidden">' + outside + '</div>', modal.replace('BODY', inside), False),
            'clipped': ('<div className="sr-only">' + outside + '</div>', modal.replace('BODY', inside), True),
            'responsive': ('<div className="hidden md:block">' + outside + '</div>', modal.replace('BODY', inside), True),
            'conditional': ('<div className={other ? "hidden" : "block"}>' + outside + '</div>',
                            modal.replace('BODY', inside), True),
            'overflow': (outside.replace('<p>', '<p className="overflow-hidden">'), modal.replace('BODY', inside), True),
            'control': (outside.replace('<p>', '<button>').replace('</p>', '</button>'), modal.replace('BODY', inside), False),
            'native': (outside, modal.replace('Overlay', 'dialog').replace('BODY', inside), True),
        }
        for name, (page, dialog, expected) in cases.items():
            with self.subTest(name=name):
                probe = self.pages / 'Probe.tsx'
                probe.write_text('import {ModalDialog as Overlay} from "../lib/dialog";\n'
                    'export function Probe({notice, other, open}) { return <main>' + page + dialog + '</main>; }')
                notes = self.review()
                self.assertEqual(len(notes), int(expected), notes)
                if expected:
                    self.assertIn('render {notice}', notes[0])
                    self.assertIn('unless the source explicitly requests both copies', notes[0])
                    self.assertIn('Repeated record values alone are not an error', notes[0])
        # An optional record title can share this structure. Report a review candidate,
        # never claim that the expression is an error or that either copy must be removed.
        probe.write_text('export function Preview({title, open}) { return <main>'
            '{title && <p>{title}</p>}{open && <dialog>{title && <p>{title}</p>}</dialog></main>; }')
        self.assertIn('If this is feedback', self.review()[0])

    def test_exact_browser_feedback_fails_before_correction(self):
        harness = os.getenv('ARC_TEST_HARNESS')
        if not harness:
            self.skipTest('provide cached ARC_TEST_HARNESS')
        shutil.copytree(free_scaffold.TEMPLATE / 'frontend/src/lib', self.app / 'frontend/src/lib')
        page = self.pages / 'Delivery.tsx'
        original = '''
import {useState} from 'react';
import {ModalDialog} from '../lib/dialog';
export default function Delivery() {
  const [open, setOpen] = useState(false);
  const [notice, setNotice] = useState('');
  return <main>
    <button onClick={() => setOpen(true)}>Edit delivery</button>
    {notice && <p>{notice}</p>}
    {open && <ModalDialog aria-label="Edit delivery" onClose={() => setOpen(false)}>
      <form onSubmit={event => {event.preventDefault(); setNotice('Reference is already in use');}}>
        <label>Reference<input defaultValue="Parcel" /></label>
        {notice && <p>{notice}</p>}
        <button>Save delivery</button>
      </form>
    </ModalDialog>}
  </main>;
}
'''
        entry = self.app / 'entry.tsx'
        entry.write_text("import {createRoot} from 'react-dom/client';\n"
            "import Delivery from './frontend/src/pages/Delivery';\n"
            "createRoot(document.getElementById('root')!).render(<Delivery />);")
        script = '''
const {chromium, expect} = require(process.argv[2] + '/node_modules/@playwright/test');
(async () => {
  const browser = await chromium.launch({headless:true});
  try {
    const page = await browser.newPage();
    await page.setContent('<div id="root"></div>');
    await page.addScriptTag({path:process.argv[1]});
    await page.getByRole('button', {name:'Edit delivery', exact:true}).click();
    await page.getByRole('button', {name:'Save delivery', exact:true}).click();
    const text = page.getByText('Reference is already in use', {exact:true});
    await expect(text).toHaveCount(Number(process.argv[3]));
    if (process.argv[3] === '1') await expect(text).toBeVisible();
    else {
      let ambiguous = false;
      try { await expect(text).toBeVisible({timeout:500}); }
      catch (error) { ambiguous = error.message.includes('strict mode violation'); }
      if (!ambiguous) throw new Error('Expected exact feedback ambiguity');
    }
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
'''
        for fixed in (False, True):
            with self.subTest(fixed=fixed):
                page.write_text(original.replace('{notice && <p>', '{!open && notice && <p>', 1) if fixed else original)
                notes = self.review()
                self.assertEqual(len(notes), int(not fixed), notes)
                bundle = self.app / 'probe.js'
                subprocess.run([str(self.app / 'node_modules/.bin/esbuild'), str(entry),
                    '--bundle', '--platform=browser', '--jsx=automatic', '--outfile=' + str(bundle)],
                    cwd=self.app, check=True, capture_output=True, text=True, timeout=30)
                result = subprocess.run(['node', '-e', script, str(bundle), str(Path(harness).resolve()),
                    '1' if fixed else '2'], cwd=self.app, capture_output=True, text=True, timeout=40)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
