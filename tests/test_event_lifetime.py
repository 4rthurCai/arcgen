"""Neutral React event lifetime controls; no model calls or benchmark fixtures."""

import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from arcgen import acceptance, browser_check, checks, free_scaffold


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses pinned TypeScript and Chromium')
class EventLifetimeTest(unittest.TestCase):
    def test_symbol_scoped_diagnostics_and_browser_control(self):
        with TemporaryDirectory(prefix='arc-event-lifetime-') as directory:
            out = Path(directory)
            shutil.copytree(free_scaffold.TEMPLATE, out, dirs_exist_ok=True)
            if dependencies := os.getenv('ARC_TEST_APP_DEPS'):
                (out / 'node_modules').symlink_to(Path(dependencies).resolve(), target_is_directory=True)
            else:
                code, text = checks.npm_install(out, waits=())
                self.assertEqual(code, 0, text)
            source = out / 'frontend/src/Probe.tsx'
            source.parent.mkdir(parents=True, exist_ok=True)
            (out / 'frontend/tsconfig.json').write_text(json.dumps({
                'compilerOptions': {'jsx': 'react-jsx', 'esModuleInterop': True, 'skipLibCheck': True},
                'files': ['src/Probe.tsx']}))
            source.write_text("""import React, {useState as state} from 'react';
export function Controls() {
  const [value, change] = state(''), [enabled, toggle] = React.useState(false);
  function delayed(e: React.ChangeEvent<HTMLInputElement>) {
    change(previous => previous + e.currentTarget.value);
  }
  return <>
    <input onChange={delayed} />
    <input onChange={e => toggle(previous => !previous && e.currentTarget.checked)} />
    <input onChange={e => {const value = e.currentTarget.value; change(previous => previous + value);}} />
    <input onChange={e => toggle(e.currentTarget.checked)} />
    <input onChange={e => change(e => e + 'safe shadow')} />
    <input onChange={e => {const change = (fn: () => string) => fn(); change(() => e.currentTarget.value);}} />
    <input onChange={e => change(previous => e.currentTarget?.value ?? previous)} />
    <input onChange={e => change(previous => e.currentTarget ? e.currentTarget.value : previous)} />
    <input onChange={e => change(previous => {if (!e.currentTarget) return previous; return e.currentTarget.value;})} />
    <input onChange={e => change(previous => e.currentTarget !== null ? e.currentTarget.value : previous)} />
    <input onChange={e => change(previous => e.currentTarget === null ? previous : e.currentTarget.value)} />
    <input onChange={e => change(previous => e.currentTarget && e.currentTarget.value)} />
    <x-dispatch onChange={(e: {currentTarget: {value: string}}) => change(previous => previous + e.currentTarget.value)} />
  </>;
}
function Custom({onChange}: {onChange: (e: {currentTarget: {value: string}}) => void}) { return null; }
export function StableCustomValue() {
  const [value, change] = state('');
  return <Custom onChange={e => change(previous => previous + e.currentTarget.value)} />;
}
export function LocalHook() {
  const state = () => ['', (fn: () => string) => fn()] as const;
  const [value, change] = state();
  return <input onChange={e => change(() => e.currentTarget.value)} />;
}
""")
            note = checks.runtime_names(out, ['frontend/src/Probe.tsx'])
            self.assertEqual(note.count('A React state updater'), 2, note)
            self.assertIn('Probe.tsx:5 ', note)
            self.assertIn('Probe.tsx:9 ', note)
            self.assertNotIn('Cannot find', note)
            # Namespace imports, casts and a differently named setter still refer to React useState.
            source.write_text("""import * as React from 'react';
export function Cast() {
  const [value, update] = React.useState('');
  return <input onChange={e => update(before => before + (e.currentTarget as HTMLInputElement).value)} />;
}""")
            self.assertIn('A React state updater', checks.runtime_names(out))
            source.write_text(source.read_text().replace(
                'e => update(before => before + (e.currentTarget as HTMLInputElement).value)',
                'e => {const value = e.currentTarget.value; update(before => before + value);}'))
            self.assertEqual(checks.runtime_names(out), '')

            source.write_text("""import {useState} from 'react';
export function UnrelatedGuard() {
  const [value, update] = useState('');
  return <input onChange={e => update(before => e.target ? e.currentTarget.value : before)} />;
}""")
            self.assertEqual(checks.runtime_names(out).count('A React state updater'), 1)

            # Queue two updates: React must run the second callback after the event handler.
            source.write_text("""import React, {useState} from 'react';
import {createRoot} from 'react-dom/client';
function Form() {
  const [flags, setFlags] = useState<boolean[]>([]);
  const unsafe = new URLSearchParams(location.search).has('unsafe');
  return <><label>Dispatch<input type="checkbox" checked={flags.at(-1) ?? false} onChange={event => {
    const checked = event.currentTarget.checked;
    setFlags(previous => [...previous]);
    if (unsafe) setFlags(previous => [...previous, event.currentTarget.checked]);
    else setFlags(previous => [...previous, checked]);
  }} /></label><output>{String(flags.at(-1) ?? false)}</output></>;
}
createRoot(document.getElementById('root')!).render(<Form />);
""")
            self.assertEqual(checks.runtime_names(out).count('A React state updater'), 1)
            code, text = checks.run([str(out / 'node_modules/.bin/esbuild'), str(source), '--bundle',
                '--define:process.env.NODE_ENV="production"', '--outfile=probe.js'], out)
            self.assertEqual(code, 0, text)
            (out / 'index.html').write_text('<div id="root"></div><script src="probe.js"></script>')
            if existing := os.getenv('ARC_TEST_HARNESS'):
                harness = Path(existing).resolve()
            else:
                acceptance.setup(out)
                self.assertTrue(browser_check.install(out)['ok'])
                harness = out / '.arcgen/harness'
            probe = out / 'probe.cjs'
            probe.write_text("""const {chromium, expect} = require(process.argv[2] + '/node_modules/@playwright/test');
(async () => {
  const browser = await chromium.launch({headless:true});
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(process.argv[3]);
    const box = page.getByRole('checkbox', {name:'Dispatch',exact:true});
    await box.check();
    await expect(page.getByRole('status')).toHaveText('true');
    await box.uncheck();
    await expect(page.getByRole('status')).toHaveText('false');
    if (errors.length) throw new Error('Captured-value control threw: ' + errors.join('; '));
    await page.goto(process.argv[3] + '?unsafe=1');
    const error = page.waitForEvent('pageerror', {timeout:3000});
    await page.getByRole('checkbox', {name:'Dispatch',exact:true}).click();
    const failure = (await error).message;
    if (!/null.*checked|checked.*null/i.test(failure)) throw new Error('Unexpected failure: ' + failure);
    console.log(JSON.stringify({capturedValuePassed:true, deferredReadFailed:true}));
  } finally {await browser.close();}
})().catch(error => {console.error(error);process.exitCode=1;});
""")
            code, text = checks.run(['node', str(probe), str(harness), (out / 'index.html').as_uri()], out,
                timeout=30, env={'PLAYWRIGHT_BROWSERS_PATH': str(harness / 'browsers')})
            self.assertEqual(code, 0, text)
            self.assertIn('"deferredReadFailed":true', text)
