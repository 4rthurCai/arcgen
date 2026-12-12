// Exercise the same gesture on a canvas, unrelated controls and native editors.
const assert = require('node:assert/strict');
const {pressKey} = require('../arcgen/browse_keys.cjs');
const {chromium, expect} = require(process.argv[2] + '/node_modules/@playwright/test');
const {pasteExternalText} = require(process.argv[2] + '/acceptance_fixture.cjs');
const origin = process.env.ARC_TEST_URL = 'http://127.0.0.1:54902';

(async () => {
  const browser = await chromium.launch({headless:true});
  try {
    const page = await browser.newPage();
    await page.route('**/*', route => route.fulfill({contentType:'text/html', body:
      '<button>Rotate</button><button>Canvas</button><button>Draft</button><output>0</output>' +
      '<input><textarea></textarea><div contenteditable="true"></div>'}));
    await page.goto(origin);
    await page.evaluate(() => {
      const [turn, canvas] = document.getElementsByTagName('button');
      const output = document.getElementsByTagName('output')[0];
      function rotate() { output.value = String((Number(output.value) + 90) % 360); }
      turn.onclick = rotate;
      document.addEventListener('keydown', e => {
        if (e.target !== canvas || e.isComposing || e.defaultPrevented || e.repeat) return;
        if (e.ctrlKey && e.shiftKey && !e.altKey && !e.metaKey && e.key.toLowerCase() === 'k') {
          e.preventDefault();
          rotate();
        }
      });
    });
    const button = name => page.getByRole('button', {name});
    const angle = page.getByRole('status');
    await button('Draft').focus();
    const missed = await pressKey(page, 'Control+Shift+k');
    await expect(angle).toHaveText('0');
    assert.deepEqual(missed.chord, {modifiers:['Control','Shift'], contentEditable:false, composing:false, repeat:false});
    await button('Canvas').focus();
    for (const key of ['Meta+Shift+k', 'Control+k']) {
      const other = await pressKey(page, key);
      assert.deepEqual(other.chord.modifiers, key.split('+').slice(0,-1));
      await expect(angle).toHaveText('0');
    }
    const matched = await pressKey(page, 'Control+Shift+k');
    assert.equal(matched.prevented, true);
    await expect(angle).toHaveText('90');
    await button('Rotate').click();
    await expect(angle).toHaveText('180');
    for (const tag of ['input','textarea','div']) {
      const target = page.locator(tag);
      await target.focus();
      await page.keyboard.type('Draft');
      const read = value => tag === 'div' ? expect(target).toHaveText(value) : expect(target).toHaveValue(value);
      await read('Draft');
      const ignored = await pressKey(page, 'Control+Shift+k');
      assert.equal(ignored.prevented, false);
      assert.equal(ignored.chord.contentEditable, tag === 'div');
      await read('Draft');
      const undo = await pressKey(page, 'ControlOrMeta+z');
      assert.equal(undo.prevented, false);
      await read('');
      await expect(angle).toHaveText('180');
    }
    // Check delivery of the host's literal paste chord separately from other gestures.
    await page.locator('textarea').focus();
    await page.evaluate(() => {
      window.trustedPastes = 0;
      window.addEventListener('paste', event => { if (event.isTrusted) window.trustedPastes++; });
    });
    const hostPaste = process.platform === 'darwin' ? 'Meta+v' : 'Control+v';
    await pasteExternalText(page, 'Native text', null, hostPaste);
    await expect(page.locator('textarea')).toHaveValue('Native text');
    assert.equal(await page.evaluate(() => window.trustedPastes), 1);
    // Verify the explicit gesture itself independently of host paste support.
    await button('Canvas').focus();
    await page.evaluate(() => {
      window.observed = [];
      window.addEventListener('keydown', e => {
        if (e.isTrusted && e.key.toLowerCase() === 'v') {
          e.preventDefault();
          window.observed.push([e.ctrlKey,e.metaKey,e.shiftKey]);
        }
      });
    });
    await pasteExternalText(page, 'Draft', null, 'Control+Shift+v');
    await pasteExternalText(page, 'Draft', null, 'Meta+v');
    await assert.rejects(pasteExternalText(page, 'Other', null, 'Control+k'));
    await assert.rejects(pasteExternalText(page, 'Other', button('Rotate'), 'Control+v'));
    assert.deepEqual(await page.evaluate(() => window.observed), [[true,false,true],[false,true,false]]);
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()), 'Draft');
    await expect(angle).toHaveText('180');
    console.log(JSON.stringify(missed));
  } finally { await browser.close(); }
})().catch(err => { console.error(err); process.exitCode = 1; });
