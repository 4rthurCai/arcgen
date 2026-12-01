// Compiler-owned: runs the session's browse steps on a fresh server, locating elements as the graders do (exact role
// names, strict mode), and reports each step, the page's accessibility snapshot and the names the strict guard flags.
const fs = require('node:fs');
const {chromium, expect} = require('@playwright/test');
const {sharedNames, chooseOptionByLabel} = require('./acceptance_fixture.cjs');
const input = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const STEP_MS = 3000;

function locate(page, step) {
  const owner = step.scope ? page.getByRole(step.scope.role,
    step.scope.name === undefined ? {} : {name: step.scope.name, exact: true}) : page;
  if (step.by === 'label') return owner.getByLabel(step.name, {exact: true});
  if (step.by === 'placeholder') return owner.getByPlaceholder(step.name, {exact: true});
  if (step.by === 'text') return owner.getByText(step.name, {exact: true});
  return owner.getByRole(step.by, {name: step.name, exact: true});
}

async function act(page, step) {
  if (step.op === 'reload') return page.reload({waitUntil: 'domcontentloaded'});
  if (step.op === 'goto') return page.goto(step.value, {waitUntil: 'domcontentloaded'});
  if (step.op === 'press') return page.keyboard.press(step.value);
  const target = locate(page, step);
  if (step.op === 'expect-text' || step.op === 'expect-value') {
    const visible = target.filter({visible:true});
    if (step.op === 'expect-value') return expect(visible).toHaveValue(step.value, {timeout:STEP_MS});
    return expect(visible).toHaveText(step.value, {useInnerText:true, timeout:STEP_MS});
  }
  if (step.op === 'click') return target.click();
  if (step.op === 'fill') return target.fill(step.value);
  if (step.op === 'select') return chooseOptionByLabel(target, step.value);
  if (step.op === 'check') return target.check();
  if (step.op === 'observe') return target.isVisible();
  return target.waitFor({state: 'visible'});  // expect
}

function trackRequests(page, origin, currentStep) {
  const byRequest = new WeakMap(), recent = [];
  let lastFailure;
  page.on('request', request => {
    const type = request.resourceType();
    if (!['fetch', 'xhr'].includes(type) && !(type === 'document' && request.method() === 'POST')) return;
    const url = new URL(request.url());
    if (url.origin !== origin) return;
    const entry = {step: currentStep(), method: request.method(), path: url.pathname.slice(0, 160), status: 'pending'};
    byRequest.set(request, entry);
    recent.push(entry);
    if (recent.length > 8) recent.shift();
  });
  function update(request, status) {
    const entry = byRequest.get(request);
    if (!entry) return;
    entry.status = status;
    if (status === 'failed' || status >= 400) lastFailure = entry;
  }
  page.on('response', response => update(response.request(), response.status()));
  page.on('requestfailed', request => update(request, 'failed'));
  return failedStep => {
    if (!failedStep) return lastFailure ? [lastFailure] : [];
    return lastFailure && !recent.includes(lastFailure) ? [lastFailure, ...recent.slice(-7)] : recent;
  };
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
    let stepNumber = 0;
    const requests = trackRequests(page, new URL(input.url).origin, () => stepNumber);
    for (const step of input.steps) {
      stepNumber++;
      try {
        const value = await act(page, step);
        results.push({line: step.line, ok: true, ...(step.op === 'observe' ? {visible: value} : {})});
      } catch (error) {
        results.push({line: step.line, ok: false, error: String(error.message).split('\n').slice(0, 8).join('\n')});
        break;
      }
    }
    const appPage = () => new URL(page.url()).origin === new URL(input.url).origin;
    const snapshot = appPage()
      ? await page.locator('body').ariaSnapshot({timeout: STEP_MS}).catch(e => `(no snapshot: ${e.message})`)
      : '';
    const shared = appPage() ? await sharedNames(page, {recordRegions: input.recordRegions}).catch(() => []) : [];
    const observed = appPage() ? {snapshot, shared} : {snapshot:'(outside the generated app; no page observation)', shared:[]};
    fs.writeFileSync(input.result, JSON.stringify({results, url: page.url(), ...observed,
      requests: requests(results.some(step => !step.ok)), errors: errors.slice(0, 10)}));
  } finally {
    await browser.close();
  }
}
run().catch(error => { console.error(error); process.exit(1); });
