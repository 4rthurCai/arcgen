const assert = require('node:assert/strict');
const {chromium, expect} = require(process.argv[3] + '/node_modules/@playwright/test');

(async () => {
  const browser = await chromium.launch({headless: true});
  try {
    const page = await browser.newPage(), errors = [];
    page.setDefaultTimeout(5000);
    page.on('pageerror', error => errors.push(error.message));
    await page.setContent('<div id="root"></div><div id="keyed"></div><div id="alternative"></div>');
    await page.addScriptTag({path: process.argv[2]});
    const status = name => page.getByRole('status', {name, exact: true});
    const button = name => page.getByRole('button', {name, exact: true});
    const raw = async (name, expected) => assert.equal(await status(name).textContent(), expected, name);
    await expect(button('Cycle')).toBeVisible();
    await page.getByRole('textbox', {name: 'Draft', exact: true}).fill('Uncommitted');
    await page.getByRole('textbox', {name: 'Other draft', exact: true}).fill('Retained');
    await page.getByRole('textbox', {name: 'Editable word', exact: true}).fill('Dock');
    // Text is exact DOM content, not a whitespace-normalizing Playwright matcher.
    for (const state of ['false', 'true', 'zero', 'false']) {
      const number = state === 'zero';
      await raw('Trailing decoration', 'Parcel-7' + (number ? ' 0' : ''));
      await raw('Leading decoration', (number ? '0 ' : '') + 'Dock');
      await raw('Middle decoration', number ? 'North 0 Dock' : 'North Dock');
      await raw('Words', 'North Dock');
      await raw('Explicit space', number ? 'North 0' : 'North ');
      await raw('Scalar values', number ? 'A0B' : 'AB');
      await raw('Static icon', 'Parcel-7');
      await raw('Ref text', 'North Dock');
      await raw('Editable text', 'North Dock');
      await expect(page.getByRole('textbox', {name: 'Draft', exact: true})).toHaveValue('Uncommitted');
      await expect(page.getByRole('textbox', {name: 'Other draft', exact: true})).toHaveValue('Retained');
      if (state === 'true') {
        await button('Details').click();
        await raw('Detail result', 'North Dock');
        await button('Counter').click();
        await raw('Count', '1');
      } else await expect(button('Details')).toHaveCount(0);
      await button('Cycle').click();
    }
    for (const owner of ['keyed', 'alternative']) {
      const retained = await page.evaluate(owner => {
        window.paintSpacingControls(false);
        const region = document.getElementById(owner);
        const a = region.querySelector('[data-record="a"]'), b = region.querySelector('[data-record="b"]');
        a.focus();
        window.paintSpacingControls(true);
        return {first: region.querySelector('[data-record="a"]') === a,
          second: region.querySelector('[data-record="b"]') === b, focused: document.activeElement === a};
      }, owner);
      assert.deepEqual(retained, {first: true, second: true, focused: true}, owner);
    }
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})().catch(error => {console.error(error); process.exitCode = 1;});
