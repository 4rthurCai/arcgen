// Compiler-owned: runs the session's browse steps on a fresh server, locating elements as the graders do (exact role
// names, strict mode), and reports each step, the page's accessibility snapshot and the names the strict guard flags.
const fs = require('node:fs');
const http = require('node:http');
const {chromium, expect} = require('@playwright/test');
const {excerpt} = require('./browse_errors.cjs');
const {pressKey} = require('./browse_keys.cjs');
const {sharedNames, chooseOptionByLabel, expectSelectedLabel, pasteExternalText} = require('./acceptance_fixture.cjs');
const input = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
process.env.ARC_TEST_URL = input.url;
const STEP_MS = 3000;

function itemOwners(page, scope) {
  // A visible wrapper can include hidden descendants in its textContent.
  const child = page.getByText(scope.childText, {exact:true}).filter({visible:true, hasNot:page.locator('*')});
  return page.getByRole(scope.role).filter({visible:true, has:child});
}

function scopeLocator(page, scope) {
  if (scope.childText !== undefined) {
    const owners = itemOwners(page, scope);
    // Recheck uniqueness on every locator resolution, including both ends
    // of a drag. A unique action in two matching rows is still ambiguous.
    return page.locator('body').filter({hasNot:owners.nth(1)}).locator(owners);
  }
  return page.getByRole(scope.role, scope.name === undefined ? {} : {name:scope.name, exact:true});
}

function locate(page, step) {
  const owner = step.scope ? scopeLocator(page, step.scope) : page;
  if (step.op === 'expect-contains') {
    const fragment = new RegExp(step.name.replace(/[.*+?^$(){}|[\]\\]/g, '\\$&'));
    const target = step.by === 'text' ? owner.getByText(fragment) : owner.getByRole(step.by, {name:fragment});
    return target.filter({visible:true});
  }
  if (step.by === 'label') return owner.getByLabel(step.name, {exact: true});
  if (step.by === 'placeholder') return owner.getByPlaceholder(step.name, {exact: true});
  if (step.by === 'text') return owner.getByText(step.name, {exact: true});
  return owner.getByRole(step.by, {name: step.name, exact: true});
}

async function replaceClipboard(page, text) {
  const origin = new URL(input.url).origin;
  if (new URL(page.url()).origin !== origin) throw new Error('Open an application page before clipboard-text.');
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'], {origin});
  // Leave selection and focus untouched. Return only the comparison, never
  // a browser clipboard value. Dispatch the actual gesture in another step.
  const ready = await page.evaluate(async ({origin, text}) => {
    if (location.origin !== origin) return false;
    await navigator.clipboard.writeText(text);
    return location.origin === origin && await navigator.clipboard.readText() === text;
  }, {origin, text}).catch(() => false);
  if (!ready) throw new Error('Could not verify the replacement clipboard text.');
}

async function act(page, step) {
  if (step.op === 'clipboard-text') return replaceClipboard(page, step.value);
  if (step.op === 'reload') return page.reload({waitUntil: 'domcontentloaded'});
  if (step.op === 'goto') return page.goto(step.value, {waitUntil: 'domcontentloaded'});
  if (step.op === 'press') return pressKey(page, step.value);
  if (step.op === 'paste') return pasteExternalText(page, step.value, null, step.key);
  if (step.op === 'expect-hidden') {
    const visible = locate(page, {...step, scope:undefined}).filter({visible:true});
    if (!step.scope) return expect(visible).toHaveCount(0, {timeout:STEP_MS});
    const owner = scopeLocator(page, step.scope);
    await owner.waitFor({state:'attached', timeout:STEP_MS});
    // A missing owner can never establish that the child disappeared from that owner.
    await owner.filter({hasNot:visible}).waitFor({state:'attached', timeout:STEP_MS});
    return owner.waitFor({state:'attached', timeout:STEP_MS});
  }
  const target = locate(page, step);
  if (step.op === 'observe-href') {
    // Take one sample even during a held read. Never follow or echo an unknown
    // destination. Compare the browser's resolved href, including query and hash.
    const origin = new URL(input.url).origin;
    const expected = new URL(step.value, origin);
    if (expected.origin !== origin) throw new Error('Expected an application path.');
    return target.filter({visible:true}).evaluateAll((links, href) => {
      if (!links.length) return 'hidden or absent';
      if (links.length > 1) throw new Error('Multiple visible links match. Scope the observation to one link.');
      const link = links[0];
      if (!(link instanceof HTMLAnchorElement) || !link.hasAttribute('href')) return 'no native anchor href';
      return link.href === href ? 'href matches' : 'href differs';
    }, expected.href);
  }
  if (step.op === 'upload') {
    const {scenario, name, type, text} = step.file;
    return target.setInputFiles({name, mimeType:type, buffer:Buffer.from(text ?? input.files[scenario], 'utf8')});
  }
  if (step.op === 'expect-selected-label') return expectSelectedLabel(target, step.value);
  if (step.op === 'expect-text' || step.op === 'expect-value' || step.op === 'expect-aria-selected') {
    const visible = target.filter({visible:true});
    if (step.op === 'expect-aria-selected') return expect(visible).toHaveAttribute('aria-selected', step.value, {timeout:STEP_MS});
    if (step.op === 'expect-value') return expect(visible).toHaveValue(step.value, {timeout:STEP_MS});
    return expect(visible).toHaveText(step.value, {useInnerText:true, timeout:STEP_MS});
  }
  if (step.op === 'click') return target.click();
  if (step.op === 'dblclick') return target.dblclick();
  if (step.op === 'right-click') return target.click({button:'right'});
  if (step.op === 'drag') return target.dragTo(locate(page, {...step.destination, scope:step.scope}));
  if (step.op === 'fill') return target.fill(step.value);
  if (step.op === 'select') return chooseOptionByLabel(target, step.value);
  if (step.op === 'check') return target.check();
  if (step.op === 'uncheck') return target.uncheck();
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
    if (status === 'failed' && typeof entry.status === 'number') entry.transferFailed = true;
    else entry.status = status;
    if (status === 'failed' || status >= 400) lastFailure = entry;
  }
  page.on('response', response => update(response.request(), response.status()));
  page.on('requestfailed', request => update(request, 'failed'));
  return {
    status: request => byRequest.get(request)?.status ?? 'pending',
    report(failedStep) {
      if (!failedStep) return lastFailure ? [lastFailure] : [];
      return lastFailure && !recent.includes(lastFailure) ? [lastFailure, ...recent.slice(-7)] : recent;
    },
  };
}

// One observation on either side of an actual click. Compare decoded pairs,
// without publishing query keys, values or hrefs, or inferring scope policy.
function querySubset(before, after, origin) {
  if (before === after || before.length > 4096 || after.length > 4096) return;
  if (!URL.canParse(before) || !URL.canParse(after)) return;
  const a = new URL(before), b = new URL(after);
  if (a.origin !== origin || b.origin !== origin || a.pathname !== b.pathname || a.hash !== b.hash ||
      a.username || a.password || b.username || b.password) return;
  const left = new Map(a.searchParams), right = new Map(b.searchParams);
  if (!right.size || right.size >= left.size || left.size !== a.searchParams.size ||
      right.size !== b.searchParams.size) return;
  for (const [key, value] of left) if (!key || !value) return;
  for (const [key, value] of right) if (left.get(key) !== value) return;
  return {kept:right.size, omitted:left.size - right.size};
}

async function controlReads(page, origin, steps, tracker) {
  const urls = new Set(steps.filter(step => step.op === 'hold-get').map(step => {
    const url = new URL(step.path, origin);
    if (url.origin !== origin) throw new Error('A held GET must belong to the generated application.');
    return url.href;
  }));
  let held;
  // Keep this handler installed until the isolated browser closes. Removing the last route while
  // a request is resuming can cause Chromium to send it before a simulated error is delivered.
  if (urls.size) await page.route(url => urls.has(url.href), async route => {
    const request = route.request();
    if (request.url() !== held?.url || request.method() !== 'GET'
        || !['fetch', 'xhr'].includes(request.resourceType())) return route.fallback();
    held.requests.push(request);
    const status = await held.decision.promise;
    if (status === 'cancel') return route.abort();
    if (status) return route.fulfill({status, contentType:'application/json', body:'{}'});
    return route.fallback();
  });
  return {
    async step(step) {
      if (step.op === 'hold-get') {
        if (held) throw new Error('Release the previous GET before holding another.');
        held = {url:new URL(step.path, origin).href, requests:[], decision:Promise.withResolvers()};
        return;
      }
      if (!held) throw new Error('Use hold-get before waiting for or releasing a read.');
      await expect.poll(() => held.requests.length, {timeout: STEP_MS, message: 'No matching application GET observed.'}).toBeGreaterThan(0);
      if (step.op === 'release-get') {
        const requests = held.requests;
        held.decision.resolve(step.status);
        held = undefined;
        await expect.poll(() => requests.map(tracker.status), {timeout:STEP_MS,
          message:'Waiting for the released GET response.'}).not.toContain('pending');
        if (step.status && requests.some(request => tracker.status(request) !== step.status))
          throw new Error('The browser did not receive the requested HTTP error.');
        // The status is sampled at release, before UI or body completion is guaranteed.
        return {count:requests.length, statuses:requests.slice(0, 3).map(tracker.status),
          simulated:!!step.status};
      }
    },
    cancel: () => held?.decision.resolve('cancel'),
  };
}

async function run() {
  const origin = new URL(input.url).origin;
  const belongsToApp = url => {
    try { return new URL(url, origin).origin === origin; } catch { return false; }
  };
  // Only the fresh deployment connects directly. Redirects, popups and subresources
  // for other HTTP origins reach this local refusal instead of another application.
  const refusal = http.createServer((req, res) => { res.writeHead(403); res.end(); });
  refusal.on('connect', (req, socket) => socket.destroy());
  await new Promise((ready, reject) => refusal.once('error', reject).listen(0, '127.0.0.1', ready));
  let browser, reads, response;
  const results = [], errors = [], nameObservations = [], seenNames = new Set();
  try {
    browser = await chromium.launch({headless:true, args:[
      '--proxy-server=http://127.0.0.1:' + refusal.address().port,
      '--proxy-bypass-list=<-loopback>;' + origin
    ]});
    const page = await (await browser.newContext({baseURL: input.url})).newPage();
    const appPage = () => belongsToApp(page.url());
    const boundary = 'This step leaves the generated application. Browse a route served by the app.';
    let leftApp = false, navigation = 0;
    page.on('framenavigated', frame => {
      if (frame !== page.mainFrame()) return;
      navigation++;
      if (!belongsToApp(frame.url())) leftApp = true;
    });
    page.setDefaultTimeout(STEP_MS);
    if (input.clock) await page.clock.install({time: new Date(input.clock)});
    page.on('console', message => {
      if (appPage() && belongsToApp(message.location().url) && message.type() === 'error') errors.push(message.text());
    });
    page.on('pageerror', error => { if (appPage()) errors.push(String(error)); });
    let stepNumber = 0, arrival;
    const trace = input.arrivals?.length && require('./entry_trace.cjs')
      .traceEntry(page, origin, input.arrivals, observation => { arrival = observation; });
    let pathObservation, rowObservation;
    const queryObservations = [];
    const visibilityChanges = [];
    let miss, linkClick, failedArrival;
    async function scan(beforeStep) {
      const pathGaps = pathObservation ? undefined : [];
      const rowLinks = rowObservation ? undefined : [];
      const names = await sharedNames(page, {recordRegions: input.recordRegions, pathGaps, rowLinks},
        trace && beforeStep ? trace.opening() : undefined).catch(() => []);
      if (pathGaps?.length && !leftApp && appPage()) pathObservation = {beforeStep, anchors:pathGaps};
      if (rowLinks?.length && !leftApp && appPage()) rowObservation = {beforeStep, anchors:rowLinks};
      return names;
    }
    const requests = trackRequests(page, origin, () => stepNumber);
    reads = await controlReads(page, origin, input.steps, requests);
    const keyEvents = [];
    for (const step of input.steps) {
      stepNumber++;
      const startedOn = navigation;
      // Only passive checks can extend a completed link click. A subsequent
      // action, even one that fails to dispatch, starts a different transition.
      if (step.op !== 'observe' && step.op !== 'observe-href' && !step.op.startsWith('expect'))
        linkClick = undefined;
      try {
        if (leftApp || (step.op === 'goto' && !belongsToApp(step.value))) throw new Error(boundary);
        // Keep bounded evidence from views a successful journey later leaves.
        // Do not insert a scan before immediate observations, assertions or
        // held-network controls; these retain their original sampling order.
        if (appPage() && nameObservations.length < 3 && seenNames.size < 8 &&
            ['goto', 'reload', 'click', 'dblclick', 'right-click', 'fill', 'select',
             'check', 'uncheck', 'drag', 'upload', 'paste', 'press'].includes(step.op)) {
          const names = await scan(stepNumber);
          // Scanning awaits browser work; navigation may have crossed the
          // boundary meanwhile. Never dispatch the pending action there.
          if (leftApp || !appPage()) throw new Error(boundary);
          const fresh = [...new Set(names.map(name => name.slice(0, 240)))].filter(name => !seenNames.has(name))
            .slice(0, 8 - seenNames.size);
          if (fresh.length) {
            fresh.forEach(name => seenNames.add(name));
            nameObservations.push({step: stepNumber, names: fresh});
          }
        }
        let value;
        if (step.op === 'hold-write' || step.op === 'hold-response') {
          response = await require('./browse_write.cjs').holdResponse(page, origin, step, STEP_MS);
        } else if (step.op === 'wait-write' || step.op === 'wait-response') {
          value = await response.wait();
        } else if (step.op === 'release-write' || step.op === 'release-response') {
          value = await response.release();
          response = undefined;
        } else if (['hold-get', 'wait-get', 'release-get'].includes(step.op)) {
          value = await reads.step(step);
        } else {
          if (step.scope?.childText !== undefined) {
            const count = await itemOwners(page, step.scope).count();
            if (leftApp || !appPage()) throw new Error(boundary);
            if (count > 1) throw new Error(`Ambiguous item: ${count} visible containers have that child text.`);
          }
          const before = step.op === 'click' && step.by === 'link' && page.url();
          let record;
          if (trace && !step.op.startsWith('expect') && !step.op.startsWith('observe')) {
            if (step.by && appPage()) record = trace.begin(locate(page, step), step.op);
            else trace.interrupt();
          }
          value = await act(page, step);
          if (trace && !leftApp && appPage()) {
            record?.();
            if (step.op === 'expect' && step.by === 'heading') trace.visible(locate(page, step));
          }
          if (before && !leftApp && appPage()) {
            linkClick = {step:stepNumber, before, changedAtClick:page.url() !== before};
            const delta = querySubset(before, page.url(), origin);
            // Retain the first and latest samples. An intentional reset can
            // precede a different link in the same journey.
            if (delta) queryObservations[Math.min(1, queryObservations.length)] = {step:stepNumber, ...delta};
          }
        }
        if (leftApp) throw new Error(boundary);
        // Use only the caller's consecutive samples. No extra DOM read or
        // wait. A matching role and name can refer to a replacement node.
        if (step.op === 'expect' && miss && visibilityChanges.length < 3 &&
            miss.navigation === navigation && miss.step.by === step.by && miss.step.name === step.name &&
            miss.step.scope?.role === step.scope?.role && miss.step.scope?.name === step.scope?.name &&
            miss.step.scope?.childText === step.scope?.childText) {
          visibilityChanges.push({step:stepNumber, elapsedMs:Math.round(performance.now() - miss.at)});
        }
        miss = step.op === 'observe' && value === false && startedOn === navigation
          ? {step, navigation, at:performance.now()} : undefined;
        if (step.op === 'press' && value) {
          keyEvents.push({step:stepNumber, ...value});
          if (keyEvents.length > 3) keyEvents.shift();
        }
        results.push({line: step.line, ok: true, ...(step.op === 'observe' ? {visible: value} : {}),
          ...(step.op === 'observe-href' ? {href:value} : {}),
          ...(step.op === 'release-get' ? {reads:value} : {}),
          ...(['wait-response','release-response','wait-write','release-write'].includes(step.op)
              ? {response:value} : {})});
      } catch (error) {
        if (linkClick && !leftApp && appPage()) {
          failedArrival = {click:linkClick.step, check:stepNumber, changedAtClick:linkClick.changedAtClick,
            changedAtFailure:page.url() !== linkClick.before};
        }
        const message = leftApp ? boundary : String(error.message).replace(/\x1b\[[0-9;]*m/g, '');
        results.push({line: step.line, ok: false, error: excerpt(message)});
        break;
      }
    }
    const snapshot = !leftApp && appPage()
      ? await page.locator('body').ariaSnapshot({timeout: STEP_MS}).catch(e => `(no snapshot: ${e.message})`)
      : '';
    const shared = !leftApp && appPage() ? await scan(null) : [];
    const local = !leftApp && appPage();
    const observed = local ? {snapshot, shared} : {snapshot:'(outside the generated app; no page observation)', shared:[]};
    fs.writeFileSync(input.result, JSON.stringify({results, url: local ? page.url() : '', ...observed,
      ...(nameObservations.length ? {nameObservations} : {}),
      ...(local && arrival ? {arrival} : {}),
      ...(local && pathObservation ? {pathObservation} : {}),
      ...(local && rowObservation ? {rowObservation} : {}),
      ...(local && queryObservations.length ? {queryObservations} : {}),
      ...(local && visibilityChanges.length ? {visibilityChanges} : {}),
      ...(local && failedArrival ? {failedArrival} : {}),
      ...(local && keyEvents.length && results.some(step => !step.ok) ? {keyEvents} : {}),
      requests: requests.report(results.some(step => !step.ok)), errors: errors.slice(0, 10)}));
  } finally {
    reads?.cancel();
    try { await browser?.close(); } finally { refusal.close(); }
  }
}
run().catch(error => { console.error(error); process.exit(1); });
