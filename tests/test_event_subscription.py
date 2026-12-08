"""Mount-scoped listener findings are bounded evidence, never a source rewrite or stop gate."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import checks, config, free_scaffold, hook_rules
from arcgen.agent_tools import Tools
from arcgen.hooks import Context
from arcgen.requirements import Requirement, Tree


PANEL = '''import React, {useEffect as effect, useRef as ref} from 'react';
export function Panel(props: {onSave: (value: string) => void, note: string}) {
  const latest = ref({note: props.note, onSave: props.onSave});
  latest.current = {note: props.note, onSave: props.onSave};
  effect(() => {
    const key = (event: KeyboardEvent) => {
      if (event.key === 'F8') props.onSave(latest.current.note);
    };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, []);
  return <input aria-label="Dispatch note" value={props.note} readOnly />;
}
'''


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached TypeScript')
class EventSubscriptionTest(unittest.TestCase):
    def setUp(self):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('provide cached ARC_TEST_APP_MODULES')
        directory = TemporaryDirectory(prefix='arc-listener-review-')
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name)
        (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        (self.out / 'frontend/src').mkdir(parents=True)
        shutil.copy(free_scaffold.TEMPLATE / 'frontend/tsconfig.json', self.out / 'frontend/tsconfig.json')
        self.path = 'frontend/src/Panel.tsx'

    def test_binding_sensitive_evidence_and_valid_counterexamples(self):
        variants = {
            'captured': PANEL,
            'namespace': PANEL.replace('effect(()', 'React.useEffect(()').replace('ref({', 'React.useRef({'),
            'destructured': PANEL.replace('function Panel(props:', 'function Panel({onSave, note}:')
                .replace('props.onSave', 'onSave').replace('props.note', 'note'),
            'callback ref': PANEL.replace('props.onSave(latest.current.note)', 'latest.current.onSave(latest.current.note)'),
            'resubscribe': PANEL.replace('}, []);', '}, [props.onSave]);'),
            'every render': PANEL.replace('}, []);', '});'),
            'initial snapshot': PANEL.replace('  latest.current = {note: props.note, onSave: props.onSave};\n', ''),
            'cleanup only': PANEL.replace("if (event.key === 'F8') props.onSave(latest.current.note);", '')
                .replace("return () => window.removeEventListener('keydown', key);",
                    "return () => {props.onSave(latest.current.note); window.removeEventListener('keydown', key);};"),
            'unused nested': PANEL.replace("if (event.key === 'F8') props.onSave(latest.current.note);",
                'function unused() {props.onSave(latest.current.note); }'),
            'shadowed callback': PANEL.replace('const key = (event: KeyboardEvent)', 'const key = (props: any)'),
            'shadowed window': PANEL.replace('  effect(() => {', '  const window = {addEventListener() {}, removeEventListener() {}};\n  effect(() => {'),
            'custom hook': PANEL.replace("useEffect as effect, ", '').replace('  effect(() => {',
                '  const effect = (fn: any, deps: any) => fn();\n  effect(() => {'),
        }
        for index, (name, content) in enumerate(variants.items()):
            (self.out / f'frontend/src/P{index}.tsx').write_text(content)
        args = ['node', str(Path(checks.__file__).with_name('runtime_names.cjs')), str(self.out), '--listener-review']
        args.extend(f'frontend/src/P{i}.tsx' for i in range(len(variants)))
        result = subprocess.run(args, capture_output=True, text=True, timeout=30, check=True)
        import json
        findings = json.loads(result.stdout)
        self.assertEqual({f['path'] for f in findings}, {f'frontend/src/P{i}.tsx' for i in range(3)}, findings)
        self.assertEqual(len(findings), 3)
        for finding in findings:
            self.assertIn('advisory evidence', finding['message'])
            self.assertIn('record-keyed remounts are valid', finding['message'])
        (self.out / self.path).write_text(PANEL)
        original = (self.out / self.path).read_bytes()
        self.assertEqual(len(checks.listener_review(self.out, self.path, PANEL)), 1)
        self.assertEqual(checks.runtime_names(self.out, [self.path]), '')
        # The unchanged keyed/snapshot implementation may receive advice but must never block finish.
        context = Context(type('State', (), {'output': self.out})(), 'build')
        self.assertIsNone(hook_rules.check_runtime_names_at_stop(context, 'finish'))
        self.assertEqual((self.out / self.path).read_bytes(), original)

    def test_real_record_switch_with_latest_ref_resubscription_and_keyed_remount(self):
        harness = os.getenv('ARC_TEST_HARNESS')
        if not harness:
            self.skipTest('provide cached ARC_TEST_HARNESS and Chromium')
        panel = PANEL.replace('readOnly', 'onChange={e => props.onChange(e.target.value)}')
        desk = '''
import {createRoot} from 'react-dom/client';
function Desk() {
  const [id, setId] = React.useState('North'), [note, setNote] = React.useState('');
  const [rows, setRows] = React.useState({North:'cold', South:'dry'});
  const save = value => setRows(old => ({...old, [id]: value}));
  return <><button onClick={() => setId('South')}>Open South</button><h1>{id}</h1>
    <Panel REMOUNT onSave={save} note={note} onChange={setNote} />
    <output aria-label="Saved notes">{JSON.stringify(rows)}</output></>;
}
createRoot(document.getElementById('root')).render(<Desk />);
'''
        variants = [('captured', panel, ''),
            ('latest', panel.replace('props.onSave(latest.current.note)', 'latest.current.onSave(latest.current.note)'), ''),
            ('subscription', panel.replace('}, []);', '}, [props.onSave]);'), ''),
            ('keyed', panel, 'key={id}')]
        for name, source, key in variants:
            entry = self.out / f'{name}.tsx'
            entry.write_text(source + desk.replace('REMOUNT', key))
            code, result = checks.run([str(self.out / 'node_modules/.bin/esbuild'), str(entry),
                '--bundle', '--platform=browser', '--jsx=automatic', '--outfile=' + str(self.out / f'{name}.js')], self.out)
            self.assertEqual(code, 0, result)
        script = '''
const {chromium, expect} = require(process.argv[2] + '/node_modules/@playwright/test');
(async () => {
  const browser = await chromium.launch({headless: true});
  try {
    for (const name of ['captured','latest','subscription','keyed']) {
      const context = await browser.newContext();
      try {
        const page = await context.newPage();
        await page.setContent('<div id="root"></div>');
        await page.addScriptTag({path: process.argv[1] + '/' + name + '.js'});
        await page.getByLabel('Dispatch note').fill('north check');
        await page.keyboard.press('F8');
        const saved = page.getByLabel('Saved notes');
        await expect(saved).toHaveText(JSON.stringify({North:'north check',South:'dry'}));
        await page.getByRole('button',{name:'Open South',exact:true}).click();
        await expect(page.getByRole('heading')).toHaveText('South');
        await page.getByLabel('Dispatch note').fill('south check');
        await page.keyboard.press('F8');
        await expect(saved).toHaveText(JSON.stringify(name === 'captured'
          ? {North:'south check',South:'dry'} : {North:'north check',South:'south check'}));
      } finally {await context.close();}
    }
  } finally {await browser.close();}
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
        code, result = checks.run(['node', '-e', script, str(self.out), str(Path(harness).resolve())], self.out, timeout=45)
        self.assertEqual(code, 0, result)


class ListenerDeliveryTest(unittest.TestCase):
    def test_write_shell_profile_and_deduplication_do_not_make_advice_a_gate(self):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            tree = Tree('R', {'R': Requirement('R', 'Dispatch', '', None)})
            state = Tools(out, {'free': True}, tree, {}, lambda: 100)
            path = 'frontend/src/Panel.tsx'
            finding = {'path': path, 'key': 'Panel|keydown|props.onSave|latest', 'line': 9, 'message': 'LISTENER_ADVICE'}
            with patch.object(checks, 'syntax', return_value=''), patch.object(checks, 'runtime_names', return_value=''), \
                    patch.object(checks, 'listener_review', return_value=[finding]) as review, \
                    patch.object(config, 'WEB_PROFILE', 'full'):
                self.assertIn('LISTENER_ADVICE', state.write_file(path, PANEL))
                self.assertNotIn('LISTENER_ADVICE', state.write_file(path, PANEL))
                self.assertEqual(review.call_count, 1)
                finding['line'] = 19
                self.assertNotIn('LISTENER_ADVICE', state.write_file(path, '\n' + PANEL))
                before = state.snapshot()
                finding['key'] = 'new callback'
                (out / path).write_text('\n\n' + PANEL)
                self.assertIn('LISTENER_ADVICE', '\n'.join(state._after_shell(before, state.snapshot())))
                with patch.object(config, 'WEB_PROFILE', 'core'):
                    review.reset_mock()
                    self.assertEqual(state._listener_note(path, PANEL), '')
                    review.assert_not_called()
                finding['key'] = 'third callback'
                self.assertIn('LISTENER_ADVICE', state._listener_note(path, PANEL))
                finding['key'] = 'fourth callback'
                review.reset_mock()
                self.assertEqual(state._listener_note(path, PANEL), '')
                review.assert_not_called()
