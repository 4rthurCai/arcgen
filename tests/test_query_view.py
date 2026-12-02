"""A URL default must not hide a deferred view switch from source review."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from arcgen import free_scaffold


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached TypeScript and Chromium')
class QueryViewTest(unittest.TestCase):
    def setUp(self):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('provide cached ARC_TEST_APP_MODULES')
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.app = Path(temporary.name)
        (self.app / 'node_modules').symlink_to(Path(modules).resolve())
        shutil.copytree(free_scaffold.TEMPLATE / 'frontend/src/lib', self.app / 'frontend/src/lib')
        self.pages = self.app / 'frontend/src/pages'
        self.pages.mkdir(parents=True)

    def findings(self):
        scanner = Path(__file__).resolve().parents[1] / 'arcgen/jsx_roles.cjs'
        result = subprocess.check_output(['node', str(scanner), str(self.app), '--review'], text=True, timeout=30)
        return [note for note in json.loads(result)['feedback'] if 'copies a URL query' in note]

    def test_defaults_aliases_and_unrelated_state(self):
        template = '''
import {useSearchParams as query} from '../lib/router';
import {useState as state, useEffect as effect} from 'react';
export default function Editor({fallback}) {
  const params = query();
  DECLARATION
  const [current, setCurrent] = state(selected);
  effect(() => setCurrent(selected), [selected]);
  return <>{current === 'outgoing' ? <form><input /></form> : <div>Incoming</div>}</>;
}
'''
        cases = {
            'direct': ('const selected = params.get("panel");', True),
            'nullish': ('const selected = params.get("panel") ?? "incoming";', True),
            'or': ('const selected = params.get("panel") || "incoming";', True),
            'assertion': ('const selected = ((params.get("panel") ?? "incoming") as string);', True),
            'alias': ('const original = params.get("panel"); const selected = original ?? "incoming";', True),
            'alias_default': ('const original = params.get("panel") ?? "incoming"; const selected = original;', True),
            'variable': ('let selected = params.get("panel") ?? "incoming";', False),
            'dynamic_default': ('const selected = params.get("panel") ?? fallback;', False),
            'unrelated': ('const selected = fallback.get("panel") ?? "incoming";', False),
            'cycle': ('const original = selected; const selected = original;', False),
        }
        probe = self.pages / 'Editor.tsx'
        for name, (declaration, expected) in cases.items():
            with self.subTest(name=name):
                probe.write_text(template.replace('DECLARATION', declaration))
                notes = self.findings()
                self.assertEqual(len(notes), int(expected), notes)
                if expected:
                    self.assertIn('into current after rendering', notes[0])
        base = template.replace('DECLARATION', 'const selected = params.get("panel") ?? "incoming";')
        for name, source in {
            'draft': base.replace("{current === 'outgoing' ? <form><input /></form> : <div>Incoming</div>}",
                                  '<input value={current} onChange={event => setCurrent(event.target.value)} />'),
            'direct_render': base.replace("{current === 'outgoing'", "{selected === 'outgoing'"),
            'wrong_effect': base.replace("useEffect as effect", "useMemo as effect"),
            'shadow_setter': base.replace('() => setCurrent(selected)', '(setCurrent) => setCurrent(selected)'),
            'different_dependency': base.replace('[selected]);', '[fallback]);'),
        }.items():
            with self.subTest(name=name):
                probe.write_text(source)
                self.assertEqual(self.findings(), [])

    def test_navigation_commits_show_the_current_form_and_keep_drafts(self):
        harness = os.getenv('ARC_TEST_HARNESS')
        if not harness:
            self.skipTest('provide cached ARC_TEST_HARNESS')
        source = '''
import {useEffect, useLayoutEffect, useState} from 'react';
import {Link, useSearchParams} from '../lib/router';
export default function Editor() {
  const params = useSearchParams();
  const selected = params.get('panel') ?? 'incoming';
  const [current, setCurrent] = useState(selected);
  useEffect(() => setCurrent(selected), [selected]);
  const [incoming, setIncoming] = useState(''), [outgoing, setOutgoing] = useState('');
  // Observe actual committed DOM before passive effects. This never changes the view or field.
  useLayoutEffect(() => {(window as any).commits.push({
    selected, visible:document.querySelector('section')?.getAttribute('aria-label')
  });});
  return <main>
    <Link to="/editor?panel=incoming">Incoming view</Link>
    <Link to="/editor?panel=outgoing">Outgoing view</Link>
    {current === 'incoming' ? <section aria-label="incoming"><label>Reference
      <input value={incoming} onChange={event => setIncoming(event.currentTarget.value)} />
    </label></section> : <section aria-label="outgoing"><label>Reference
      <input value={outgoing} onChange={event => setOutgoing(event.currentTarget.value)} />
    </label></section>}
  </main>;
}
'''
        entry = self.app / 'entry.tsx'
        entry.write_text("import {createRoot} from 'react-dom/client';\n"
            "import Editor from './frontend/src/pages/Editor';\n"
            "(window as any).commits=[]; createRoot(document.getElementById('root')!).render(<Editor />);")
        script = '''
const {chromium, expect} = require(process.argv[2] + '/node_modules/@playwright/test');
(async () => {
  const browser = await chromium.launch({headless:true});
  try {
    const page = await browser.newPage();
    await page.route('http://dispatch.test/**', route => route.fulfill({contentType:'text/html', body:'<div id="root"></div>'}));
    await page.goto('http://dispatch.test/editor?panel=incoming');
    await page.addScriptTag({path:process.argv[1]});
    const draft = name => page.getByRole('region', {name, exact:true}).getByRole('textbox', {name:'Reference', exact:true});
    await draft('incoming').fill('Parcel arriving');
    await page.getByRole('link', {name:'Outgoing view', exact:true}).click();
    await draft('outgoing').fill('Parcel leaving');
    await page.goBack();
    await expect(draft('incoming')).toHaveValue('Parcel arriving');
    await page.goForward();
    await expect(draft('outgoing')).toHaveValue('Parcel leaving');
    const stale = await page.evaluate(() => window.commits.filter(commit => commit.selected !== commit.visible));
    if (process.argv[3] === 'fixed') expect(stale).toEqual([]);
    else expect(stale.length).toBeGreaterThan(0);
  } finally { await browser.close(); }
})().catch(error => {console.error(error); process.exitCode=1;});
'''
        for fixed in (False, True):
            with self.subTest(fixed=fixed):
                probe = self.pages / 'Editor.tsx'
                probe.write_text(source.replace("{current === 'incoming'", "{selected === 'incoming'") if fixed else source)
                self.assertEqual(len(self.findings()), int(not fixed))
                bundle = self.app / 'probe.js'
                subprocess.run([str(self.app / 'node_modules/.bin/esbuild'), str(entry), '--bundle',
                    '--platform=browser', '--jsx=automatic', '--outfile=' + str(bundle)],
                    cwd=self.app, check=True, capture_output=True, text=True, timeout=30)
                result = subprocess.run(['node', '-e', script, str(bundle), str(Path(harness).resolve()),
                    'fixed' if fixed else 'original'], cwd=self.app, capture_output=True, text=True, timeout=40)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
