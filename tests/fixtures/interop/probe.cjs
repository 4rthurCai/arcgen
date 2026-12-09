const assert = require('node:assert/strict');
const {chromium} = require(require.resolve('playwright', {paths: [process.argv[3]]}));
(async () => {
  const browser = await chromium.launch({headless: true});
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(process.argv[2]);
    const values = {
      'Literal example': 'document.querySelector(".row")',
      'API help': 'The MutationObserver API records changes.',
      'Expression help': 'Use document.querySelector() for a query.',
      'Tagged help': 'new CustomEvent("sample")',
      'Pattern': 'MutationObserver|dispatchEvent',
    };
    for (const [label, text] of Object.entries(values))
      assert.equal(await page.locator(`[aria-label="${label}"]`).textContent(), text);
    const guide = await page.request.get(process.argv[2] + '/guide.txt');
    assert.equal(guide.status(), 200);
    assert.equal(await guide.text(), 'MutationObserver and document.querySelector()\n');
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
