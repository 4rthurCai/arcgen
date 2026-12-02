"""Static review must not relocate runtime controls to the entry page."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from arcgen import contract, free_scaffold
from arcgen.agent_tools import Tools
from arcgen import hook_rules
from arcgen.hooks import Context, Hooks
from arcgen.requirements import Requirement, Tree


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for browser evidence')
class StaticReviewTest(unittest.TestCase):
    def test_later_file_findings_reach_the_same_phase(self):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('provide cached ARC_TEST_APP_MODULES')
        with TemporaryDirectory() as directory:
            app = Path(directory)
            (app / 'node_modules').symlink_to(Path(modules).resolve())
            pages = app / 'frontend/src/pages'
            pages.mkdir(parents=True)
            menu = pages / 'Menu.tsx'
            menu.write_text('export function Menu() { return <div role="menu"><button>Export</button></div>; }')
            tree = Tree('ROOT', {'ROOT': Requirement('ROOT', 'Dispatch', '', None)})
            session = Tools(app, {'free': True}, tree, {}, lambda: 1000)
            hooks = Hooks([hook for hook in hook_rules.default_hooks()
                if hook.name in ('names_baseline', 'kept_names', 'dialog_feedback')], Context(session, 'build'))
            first = hooks.before_model()
            self.assertEqual(len(first), 1)
            self.assertIn('plain button directly inside an ARIA menu', first[0])
            query = pages / 'Editor.tsx'
            query.write_text('''
import {useState, useEffect} from 'react';
import {useSearchParams} from '../lib/router';
export function Editor() {
  const params = useSearchParams();
  const selected = params.get('panel') ?? 'incoming';
  const [panel, setPanel] = useState(selected);
  useEffect(() => setPanel(selected), [selected]);
  return <>{panel === 'incoming' ? <form><input /></form> : <div>Outgoing</div>}</>;
}
''')
            session.revision += 1
            hooks.turn_end()
            second = hooks.before_model()
            self.assertEqual(len(second), 1)
            self.assertIn('Editor.tsx:8 copies a URL query', second[0])
            # Moving either unchanged defect does not spend another review slot.
            for path in (menu, query):
                path.write_text('\n\n' + path.read_text())
            session.revision += 1
            hooks.turn_end()
            self.assertEqual(hooks.before_model(), [])

    def test_helper_navigation_tabs_and_known_picker_keep_their_source_location(self):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        harness = os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached ARC_TEST_APP_MODULES and ARC_TEST_HARNESS')
        with TemporaryDirectory() as directory:
            app = Path(directory)
            (app / 'node_modules').symlink_to(Path(modules).resolve())
            shutil.copytree(free_scaffold.TEMPLATE / 'frontend/src/lib', app / 'frontend/src/lib')
            pages = app / 'frontend/src/pages'
            pages.mkdir(parents=True)
            (pages / 'Dispatch.tsx').write_text('''
import {ChoiceField as Picker} from '../lib/choice';
function Shadow({Picker}) { return <Picker role="combobox" options={['Counterfeit option']} />; }
export default function Dispatch() {
  const link = (title: string, href: string) => <a href={href}>{title}</a>;
  return <section aria-label="Dispatch workspace">
    <nav>{link('Catalog', '/catalog')}{link('History', '/history')}</nav>
    <div role="tablist">{(['Incoming', 'Outgoing'] as const).map(tab =>
      <button key={tab} role="tab">{tab}</button>)}</div>
    <Picker aria-label="Service" native required options={['Local delivery', 'Express delivery']} />
    <button>Activity</button>
  </section>;
}
''')
            entry = app / 'entry.tsx'
            entry.write_text('''
import {createRoot} from 'react-dom/client';
import Dispatch from './frontend/src/pages/Dispatch';
createRoot(document.getElementById('root')!).render(<Dispatch />);
''')
            scanner = Path(__file__).resolve().parents[1] / 'arcgen/jsx_roles.cjs'
            evidence = json.loads(subprocess.check_output(['node', str(scanner), str(app)], text=True, timeout=30))
            picker = next(e for e in evidence if e['tag'] == 'Picker' and 'Service' in e['names'])
            self.assertEqual(picker['role'], 'combobox')
            self.assertEqual(picker['option_labels'], ['Local delivery', 'Express delivery'])
            shadow = next(e for e in evidence if e['tag'] == 'Picker' and e is not picker)
            self.assertNotIn('option_labels', shadow)
            tree = Tree('ROOT', {'ROOT': Requirement('ROOT', 'Dispatch',
                'In the dispatch workspace, a "Catalog" link opens the catalog. '
                'The "Incoming" tab selects incoming shipments. '
                'The "Local delivery" option selects the local service. '
                'The "Activity" link opens the event history. '
                'The "Export" button downloads the selected records. '
                'The "Counterfeit option" option is required.', None)})
            report = contract.evaluate_free(tree, evidence)
            self.assertEqual(list(report['statuses'].values()),
                ['missing', 'missing', 'unverified', 'wrong_role', 'missing', 'missing'])
            self.assertIn('Source excerpt: In the dispatch workspace', report['problems']['app'][0])
            # Exact runtime controls exist on the intended surface despite unresolved static names.
            bundle = app / 'probe.js'
            subprocess.run([str(app / 'node_modules/.bin/esbuild'), str(entry),
                '--bundle', '--platform=browser', '--jsx=automatic', '--outfile=' + str(bundle)],
                cwd=app, check=True, capture_output=True, text=True, timeout=30)
            script = '''
const {chromium, expect} = require(process.argv[2] + '/node_modules/@playwright/test');
(async () => {
  const browser = await chromium.launch({headless:true});
  try {
    const page = await browser.newPage();
    await page.setContent('<div id="root"></div>');
    await page.addScriptTag({path:process.argv[1]});
    const workspace = page.getByRole('region', {name:'Dispatch workspace', exact:true});
    await expect(workspace.getByRole('link', {name:'Catalog', exact:true})).toBeVisible();
    await expect(workspace.getByRole('tab', {name:'Incoming', exact:true})).toBeVisible();
    await expect(workspace.getByRole('combobox', {name:'Service', exact:true})).toBeVisible();
    await expect(workspace.getByRole('option', {name:'Local delivery', exact:true})).toHaveCount(1);
    await expect(workspace.getByRole('link', {name:'Activity', exact:true})).toHaveCount(0);
    await expect(workspace.getByRole('button', {name:'Export', exact:true})).toHaveCount(0);
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
'''
            browser = subprocess.run(['node', '-e', script, str(bundle), str(Path(harness).resolve())],
                cwd=app, capture_output=True, text=True, timeout=40)
            self.assertEqual(browser.returncode, 0, browser.stdout + browser.stderr)
