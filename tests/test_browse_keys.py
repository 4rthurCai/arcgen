"""Clipboard routing evidence must preserve native and application-owned keyboard behavior."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from arcgen import acceptance, browse


class BrowseKeyReportTest(unittest.TestCase):
    def test_report_distinguishes_event_observation_from_clipboard_success(self):
        report = browse.report({'results': [{'line': 'expect text Saved', 'ok': False, 'error': 'timeout'}],
            'keyEvents': [dict(step=3, before='button', after='button', prevented=True,
                clipboard={'action': 'copy', 'events': []}),
                dict(step=5, before='textarea', after='textarea', prevented=False,
                    clipboard={'action': 'paste', 'events': [dict(type='paste', prevented=False, formats=['text/plain'])]})]})
        self.assertIn('default action canceled', report)
        self.assertIn('no trusted native clipboard event observed', report)
        self.assertIn('formats observed: text/plain', report)
        self.assertIn('not a copy/paste success check', report)


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached Chromium')
class BrowseKeysBrowserTest(unittest.TestCase):
    def test_shortcuts_and_native_edits_on_distinct_surfaces(self):
        harness = os.getenv('ARC_TEST_HARNESS')
        if not harness:
            self.skipTest('provide cached ARC_TEST_HARNESS')
        with TemporaryDirectory() as directory:
            acceptance.setup(Path(directory))
            root = Path(directory) / '.arcgen/harness'
            (root / 'node_modules').symlink_to(Path(harness).resolve() / 'node_modules')
            result = subprocess.run(['node', str(Path(__file__).with_name('shortcut_routing.cjs')), str(root)],
                                    capture_output=True, text=True, timeout=40)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            sample = json.loads(result.stdout)
            self.assertEqual(sample['before'], 'button')
            self.assertFalse(sample['prevented'])
            self.assertNotIn('Draft', result.stdout)
            report = browse.report({'results':[{'line':'expect text Rotated', 'ok':False, 'error':'timeout'}],
                                    'keyEvents':[dict(step=2, **sample)]})
            self.assertIn('Observed modifiers: Control+Shift', report)
            self.assertIn('Verify the command outcome separately', report)

    def test_observer_keeps_native_clipboard_and_custom_handlers_unchanged(self):
        harness = os.getenv('ARC_TEST_HARNESS')
        if not harness:
            self.skipTest('provide cached ARC_TEST_HARNESS')
        script = r'''
const assert = require('node:assert/strict');
const {chromium, expect} = require(process.argv[2] + '/node_modules/@playwright/test');
const {pressKey} = require(process.argv[1]);
(async () => {
  const browser = await chromium.launch({headless:true});
  const rows = [];
  try {
    const context = await browser.newContext({permissions:['clipboard-read','clipboard-write']});
    const origin = 'http://127.0.0.1:57719';
    await context.route(origin + '/**', route => route.fulfill({contentType:'text/html',
      body:'<button id="copy">Copy dispatch</button><textarea aria-label="Draft"></textarea>'}));
    const page = await context.newPage();
    for (const mode of ['blocked','native','api']) {
      await page.goto(origin);
      await page.evaluate(mode => {
        const button = document.getElementById('copy');
        button.onkeydown = event => {
          if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 'c') return;
          if (mode !== 'native') event.preventDefault();
          if (mode === 'api') window.saved = navigator.clipboard.writeText('Dispatch 27');
          // Synthetic events must not appear as evidence of the native browser command.
          button.dispatchEvent(new ClipboardEvent('copy', {bubbles:true}));
        };
        button.oncopy = event => {
          if (!event.isTrusted || mode !== 'native') return;
          event.preventDefault(); event.clipboardData.setData('text/plain','Dispatch 27');
        };
      }, mode);
      await page.evaluate(() => navigator.clipboard.writeText('Previous contents'));
      await page.getByRole('button').focus();
      const result = await pressKey(page, 'ControlOrMeta+c');
      assert.equal(result.prevented, mode !== 'native');
      assert.equal(result.clipboard.action, 'copy');
      assert.deepEqual(result.clipboard.events.map(e => [e.type,e.prevented]), mode === 'native' ? [['copy',true]] : []);
      await page.evaluate(() => window.saved);
      const actual = await page.evaluate(() => navigator.clipboard.readText());
      assert.equal(actual, mode === 'blocked' ? 'Previous contents' : 'Dispatch 27');
      assert(!JSON.stringify(result).includes('Dispatch 27'));
      rows.push({mode,result});
    }
    await page.getByLabel('Draft').focus();
    const paste = await pressKey(page, 'ControlOrMeta+v');
    await expect(page.getByLabel('Draft')).toHaveValue('Dispatch 27');
    assert.equal(paste.clipboard.events.length, 1);
    assert.deepEqual(paste.clipboard.events[0], {type:'paste',prevented:false,formats:['text/plain']});
    await page.getByLabel('Draft').selectText();
    const cut = await pressKey(page, 'ControlOrMeta+x');
    await expect(page.getByLabel('Draft')).toHaveValue('');
    assert.deepEqual(cut.clipboard.events.map(e => [e.type,e.prevented]), [['cut',false]]);
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()), 'Dispatch 27');
    assert.equal(await pressKey(page, 'a'), undefined);
    await expect(page.getByLabel('Draft')).toHaveValue('a');
    await page.getByRole('button').focus();
    await page.evaluate(() => {document.getElementById('copy').onclick = () => document.querySelector('textarea').focus();});
    const enter = await pressKey(page, 'Enter');
    assert.equal(enter.before, 'button'); assert.equal(enter.after, 'textarea');
    assert(!('clipboard' in enter));
    rows.push({paste,cut,enter});
    await context.close();
  } finally {await browser.close();}
  console.log(JSON.stringify(rows));
})().catch(error => {console.error(error); process.exitCode=1;});
'''
        result = subprocess.run(['node', '-e', script,
            str(Path(browse.__file__).with_name('browse_keys.cjs')), str(Path(harness).resolve())],
            capture_output=True, text=True, timeout=40)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(json.loads(result.stdout)), 4)
