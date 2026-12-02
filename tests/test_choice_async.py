"""An internal select mirror must not erase asynchronously loaded application state."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from arcgen import free_scaffold


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses Chromium with cached dependencies')
class ChoiceAsyncTest(unittest.TestCase):
    def test_async_choices_keep_loaded_defaults_and_real_clear_options(self):
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached ARC_TEST_APP_MODULES and ARC_TEST_HARNESS')
        with TemporaryDirectory() as temporary:
            app = Path(temporary)
            (app / 'node_modules').symlink_to(Path(modules).resolve())
            shutil.copytree(free_scaffold.TEMPLATE / 'frontend/src/lib', app / 'lib')
            entry = app / 'entry.tsx'
            entry.write_text('''
import {useState} from 'react';
import {createRoot} from 'react-dom/client';
import {ChoiceField} from './lib/choice';
function Dispatch() {
  const kind = location.hash.slice(1);
  const [options, setOptions] = useState<string[]>([]);
  const [value, setValue] = useState('');
  const [changes, setChanges] = useState(0);
  const [saved, setSaved] = useState('');
  const [loaded, setLoaded] = useState(false);
  const choices = options.map(value => ({value, label: value || 'Unassigned'}));
  const change = (next: string) => {setChanges(count => count + 1); setValue(next);};
  const picker = kind === 'native' ? <select aria-label="Warehouse" name="warehouse" value={value}
    onChange={event => change(event.currentTarget.value)}>
    <option value="" disabled>Select warehouse</option>
    {choices.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
  </select> : <ChoiceField aria-label="Warehouse" name="warehouse" placeholder="Select warehouse"
    options={choices} value={kind === 'uncontrolled' ? undefined : value}
    defaultValue={kind === 'uncontrolled' ? 'North' : undefined}
    onValueChange={change} required={kind === 'required' || kind === 'native-required'}
    native={kind === 'native-required'} form={kind === 'external' ? 'dispatch' : undefined} />;
  return <main>
    <button onClick={() => {void Promise.resolve().then(() => {
      setOptions(['North', 'South', '']); setValue('North'); setLoaded(true);
    });}}>Load warehouses</button>
    <button onClick={() => setValue('')}>Clear from parent</button>
    <button onClick={() => setValue('North')}>Set from parent</button>
    <button onClick={() => setOptions(['South', ''])}>Remove current option</button>
    <form id="dispatch" onSubmit={event => {event.preventDefault();
      setSaved(JSON.stringify({state:value, field:new FormData(event.currentTarget).get('warehouse')}));
    }}>
      {kind === 'external' || kind === 'outside' ? null : picker}
      <button>Save dispatch</button><button type="reset">Reset dispatch</button>
    </form>
    {kind === 'external' || kind === 'outside' ? picker : null}
    <output aria-label="Loaded">{String(loaded)}</output>
    <output aria-label="Changes">{changes}</output>
    <output aria-label="Saved">{saved}</output>
  </main>;
}
createRoot(document.getElementById('root')!).render(<Dispatch />);
''')
            bundle = app / 'probe.js'
            subprocess.run([str(app / 'node_modules/.bin/esbuild'), str(entry), '--bundle',
                '--platform=browser', '--jsx=automatic', '--outfile=' + str(bundle)],
                cwd=app, capture_output=True, text=True, check=True, timeout=30)
            script = '''
const {chromium, expect} = require(process.argv[2] + '/node_modules/@playwright/test');
(async () => {
  const browser = await chromium.launch({headless:true});
  try {
    for (const kind of ['controlled', 'uncontrolled', 'external', 'outside', 'native', 'native-required', 'required']) {
      const page = await browser.newPage();
      try {
        await page.setContent('<div id="root"></div>');
        await page.evaluate(kind => {location.hash = kind;}, kind);
        await page.addScriptTag({path:process.argv[1]});
        const click = name => page.getByRole('button', {name, exact:true}).click();
        const field = page.getByRole('combobox', {name:'Warehouse', exact:true});
        const status = name => page.getByRole('status', {name, exact:true});
        const native = kind === 'native' || kind === 'native-required';
        if (kind === 'required') await expect(field).toHaveAttribute('aria-required','true');
        const label = async value => {
          if (native) await expect(field).toHaveValue(value);
          else await expect(field).toHaveText(new RegExp('^' + (value || 'Unassigned')));
        };
        const choose = async value => {
          if (native) await field.selectOption(value);
          else {
            await field.click();
            await page.getByRole('option', {name:value || 'Unassigned', exact:true}).click();
          }
        };
        const saved = async (state, value) => {
          await click('Save dispatch');
          await expect(status('Saved')).toHaveText(JSON.stringify({state, field:kind === 'outside' ? null : value}));
        };
        await click('Load warehouses');
        await expect(status('Loaded')).toHaveText('true');
        await label('North');
        await saved('North', 'North');
        await expect(status('Changes')).toHaveText('0');
        await choose('South');
        await label('South');
        await saved('South', 'South');
        await expect(status('Changes')).toHaveText('1');
        if (native) continue; // Native required validation is covered by the full form integration.
        await choose(''); // Empty business values remain genuine selectable options, encoded as ":".
        await label('');
        await saved('', '');
        await expect(status('Changes')).toHaveText('2');
        if (kind === 'uncontrolled') {
          await click('Reset dispatch');
          await label('North');
          await saved('North', 'North');
          await expect(status('Changes')).toHaveText('3');
        } else {
          await click('Set from parent');
          await label('North');
          await expect(status('Changes')).toHaveText('2');
          await click('Clear from parent');
          await label('');
          await saved('', '');
          await expect(status('Changes')).toHaveText('2');
          await click('Set from parent');
          await click('Remove current option');
          await expect(field).toContainText('Select warehouse');
          await saved('North', null); // An unavailable value is not a successful form control.
          await expect(status('Changes')).toHaveText('2');
          await choose('South');
          await saved('South', 'South');
          if (kind !== 'outside') {
            await click('Reset dispatch');
            await label('');
            await saved('', '');
            await expect(status('Changes')).toHaveText('4');
          }
        }
      } finally { await page.close(); }
    }
  } finally { await browser.close(); }
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
            result = subprocess.run(['node', '-e', script, str(bundle), str(Path(harness).resolve())],
                cwd=app, capture_output=True, text=True, timeout=80)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
