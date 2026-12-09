"""One configured form must not suppress normalization of its sibling forms."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from arcgen import free_scaffold


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses Chromium and cached dependencies')
class FormValidationTest(unittest.TestCase):
    def test_ast_preserves_explicit_attributes_and_non_jsx_text(self):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('provide cached ARC_TEST_APP_MODULES')
        with TemporaryDirectory() as temporary:
            app = Path(temporary)
            (app / 'node_modules').symlink_to(Path(modules).resolve())
            for name in ('jsx-forms.ts', 'jsx-forms.cjs'):
                shutil.copyfile(free_scaffold.TEMPLATE / 'frontend' / name, app / name)
            probe = app / 'probe.mjs'
            probe.write_text(r'''
import assert from 'node:assert/strict';
import plugin, {normalizeForms} from './jsx-forms.ts';
for (const attribute of ['noValidate', 'noValidate={false}', 'noValidate={enabled}']) {
  const source = '<><form ' + attribute + ' /><form onSubmit={send}/></>';
  const expected = source.replace('<form onSubmit', '<form noValidate onSubmit');
  assert.equal(normalizeForms(source), expected);
  assert.equal(normalizeForms(expected), expected);
}
const source = `// noValidate should not turn literal examples into forms.
const example = '<form>'; const pattern = /<form>/;
const App = () => <><form onSubmit={event => {
  if (/}/.test('}')) event.preventDefault();
  const text = "<form noValidate>";
  /* An apostrophe ' and brace } are comment text. */
}} noValidate={false} /><form/><Form/><formula/></>;`;
assert.equal(normalizeForms(source), source.replace('<form/>', '<form noValidate/>'));
const handler = '<form title="noValidate" data-noValidate="true" '
  + 'onSubmit={event => check({noValidate:true, nested:{value:1}})} />';
assert.equal(normalizeForms(handler), handler.replace('<form ', '<form noValidate '));
assert.equal(normalizeForms('<form {...props}/>'), '<form noValidate {...props}/>');
const malformed = 'const App = () => <form onSubmit={event =>';
assert.equal(normalizeForms(malformed), malformed);
assert.equal(plugin().transform('<form/>', '/app/Page.ts'), null);
assert.equal(plugin().transform('<form/>', '/app/node_modules/vendor/Page.tsx'), null);
assert.equal(plugin().transform('<form/>', '/app/Page.jsx?query').code, '<form noValidate/>');
for (const [attributes, textbox] of [
  ['type="PASSWORD"', true],
  ['type={"password"}', true],
  ['type={((shown ? "password" : "text") as string)}', true],
  ['type={shown ? "password" : nested ? "email" : "url"}', true],
  ['type={shown ? "password" : "tel"}', true],
  ['type={shown ? "password" : "checkbox"}', false],
  ['type={shown ? "password" : "search"}', false],
  ['type={shown ? "password" : "number"}', false],
  ['type={shown ? "password" : unknown}', false],
  ['type={choose("password")}', false],
  ['type={"text"} title="password"', false],
  ['type="password" title="role=note"', true],
  ['type="password" role={undefined}', false],
  ['type="password" {...props}', false],
  ['{...props} type="password"', true],
  ['type={shown ? "password" : "text"} list="choices"', false],
  ['{...props} type={shown ? "password" : "text"}', false],
  ['type="password" list="choices"', true],
]) {
  const source = 'const Input = () => <input ' + attributes + '/>';
  const expected = textbox ? source.replace('<input ', '<input role="textbox" ') : source;
  assert.equal(normalizeForms(source), expected, attributes);
  assert.equal(normalizeForms(expected), expected, attributes);
}
const examples = `const literal = '<input type="password" />';
const template = \`<form><input type="password" /></form>\`;
// <input type="password" />
const App = () => <pre>{literal}{template}{'<form>'}</pre>;`;
assert.equal(normalizeForms(examples), examples);
''')
            result = subprocess.run(['node', str(probe)], cwd=app, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_mixed_forms_reach_application_validation(self):
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached ARC_TEST_APP_MODULES and ARC_TEST_HARNESS')
        source = '''
import {useState} from 'react';
import {createRoot} from 'react-dom/client';
function Dispatch() {
  const [message, setMessage] = useState('');
  const [preference, setPreference] = useState('');
  const [native, setNative] = useState('Not submitted');
  return <main>
    <form noValidate onSubmit={event => {event.preventDefault(); setPreference('Saved preferences');}}>
      <input aria-label="Preference" required /><button>Save preferences</button>
    </form>
    <form onSubmit={event => {event.preventDefault();
      const address = String(new FormData(event.currentTarget).get('address'));
      setMessage(!address ? 'Address is required' : !address.includes('@') ? 'Address is invalid' : 'Saved dispatch');
    }}>
      <label>Address<input name="address" type="email" required /></label><button>Save dispatch</button>
    </form>
    <form noValidate={false} onSubmit={event => {event.preventDefault(); setNative('Submitted');}}>
      <input aria-label="Native field" required /><button>Submit native</button>
    </form>
    <output aria-label="Preference result">{preference}</output>
    <output aria-label="Dispatch result">{message}</output>
    <output aria-label="Native result">{native}</output>
  </main>;
}
createRoot(document.getElementById('root')!).render(<Dispatch />);
'''
        script = '''
const {chromium, expect} = require(process.argv[2] + '/node_modules/@playwright/test');
(async () => {
  const browser = await chromium.launch({headless:true});
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.setContent('<div id="root"></div>');
    await page.addScriptTag({path:process.argv[1]});
    if (errors.length) throw new Error(errors.join('\\n'));
    const click = name => page.getByRole('button', {name, exact:true}).click();
    const status = name => page.getByRole('status', {name, exact:true});
    const result = status('Dispatch result');
    await click('Save preferences');
    await expect(status('Preference result')).toHaveText('Saved preferences');
    await click('Save dispatch');
    await expect(result).toHaveText(process.argv[3] === 'fixed' ? 'Address is required' : '');
    await page.getByRole('textbox', {name:'Address', exact:true}).fill('invalid');
    await click('Save dispatch');
    await expect(result).toHaveText(process.argv[3] === 'fixed' ? 'Address is invalid' : '');
    await page.getByRole('textbox', {name:'Address', exact:true}).fill('parcel@example.test');
    await click('Save dispatch');
    await expect(result).toHaveText('Saved dispatch');
    await click('Submit native');
    await expect(status('Native result')).toHaveText('Not submitted');
    await page.getByRole('textbox', {name:'Native field', exact:true}).fill('Parcel');
    await click('Submit native');
    await expect(status('Native result')).toHaveText('Submitted');
  } finally { await browser.close(); }
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
        with TemporaryDirectory() as temporary:
            app = Path(temporary)
            (app / 'node_modules').symlink_to(Path(modules).resolve())
            for name in ('jsx-forms.ts', 'jsx-forms.cjs'):
                shutil.copyfile(free_scaffold.TEMPLATE / 'frontend' / name, app / name)
            # Use the real production Vite transform for the candidate rendering.
            build = app / 'build.mjs'
            build.write_text('''
import {build} from 'vite';
import jsxForms from './jsx-forms.ts';
await build({configFile:false, plugins:[jsxForms()], esbuild:{jsx:'automatic'},
  define:{'process.env.NODE_ENV':JSON.stringify('production')},
  build:{outDir:'.', emptyOutDir:false, lib:{entry:'entry.tsx', name:'Dispatch',
    formats:['iife'], fileName:() => 'probe.js'}}});
''')
            for mode in ('original', 'fixed'):
                with self.subTest(mode=mode):
                    entry = app / 'entry.tsx'
                    entry.write_text(source)
                    bundle = app / 'probe.js'
                    command = ['node', str(build)] if mode == 'fixed' else [
                        str(app / 'node_modules/.bin/esbuild'), str(entry), '--bundle',
                        '--platform=browser', '--jsx=automatic', '--outfile=' + str(bundle)]
                    subprocess.run(command,
                        cwd=app, capture_output=True, text=True, check=True, timeout=30)
                    self.assertEqual(entry.read_text(), source)
                    result = subprocess.run(['node', '-e', script, str(bundle), str(Path(harness).resolve()), mode],
                        cwd=app, capture_output=True, text=True, timeout=40)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
