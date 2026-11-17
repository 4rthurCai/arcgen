// Compiler-owned: runs the session's browse steps on a fresh server, locating elements as the graders do (exact role
// names, strict mode), and reports each step, the page's accessibility snapshot and the names the strict guard flags.
const fs = require('node:fs');
const {chromium} = require('@playwright/test');
const {sharedNames} = require('./acceptance_fixture.cjs');
const input = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const STEP_MS = 3000;

function locate(page, step) {
  if (step.by === 'label') return page.getByLabel(step.name, {exact: true});
  if (step.by === 'placeholder') return page.getByPlaceholder(step.name, {exact: true});
  if (step.by === 'text') return page.getByText(step.name, {exact: true});
  return page.getByRole(step.by, {name: step.name, exact: true});
}

async function act(page, step) {
  if (step.op === 'goto') return page.goto(step.value);
  if (step.op === 'press') return page.keyboard.press(step.value);
  const target = locate(page, step);
  if (step.op === 'click') return target.click();
  if (step.op === 'fill') return target.fill(step.value);
  if (step.op === 'select') return target.selectOption({label: step.value});
  if (step.op === 'check') return target.check();
  return target.waitFor({state: 'visible'});  // expect
}

async function run() {
  const browser = await chromium.launch({headless: true});
  const results = [], errors = [];
  try {
    const page = await (await browser.newContext({baseURL: input.url})).newPage();
    page.setDefaultTimeout(STEP_MS);
    if (input.clock) await page.clock.install({time: new Date(input.clock)});
    page.on('console', message => { if (message.type() === 'error') errors.push(message.text()); });
    page.on('pageerror', error => errors.push(String(error)));
    for (const step of input.steps) {
      try {
        await act(page, step);
        await page.waitForLoadState('networkidle', {timeout: STEP_MS}).catch(() => {});
        results.push({line: step.line, ok: true});
      } catch (error) {
        results.push({line: step.line, ok: false, error: String(error.message).split('\n').slice(0, 8).join('\n')});
        break;
      }
    }
    const snapshot = await page.locator('body').ariaSnapshot({timeout: STEP_MS}).catch(e => `(no snapshot: ${e.message})`);
    const shared = await sharedNames(page).catch(() => []);
    fs.writeFileSync(input.result, JSON.stringify({results, url: page.url(), snapshot, shared, errors: errors.slice(0, 10)}));
  } finally {
    await browser.close();
  }
}
run().catch(error => { console.error(error); process.exit(1); });
