const {test: base, expect} = require('@playwright/test');
const {buffer} = require('node:stream/consumers');
const {verifyOutcomes, textToken, expectRecordSet: assertRecordSet} = require('./scenario_fixture.cjs');

const {sharedNames} = require('./name_hazards.cjs');

const ACTIONS = ['click', 'dblclick', 'tap', 'hover', 'fill', 'type', 'pressSequentially', 'press', 'check',
  'uncheck', 'setChecked', 'selectOption'];
const bindings = process.env.ARC_SOURCE_BINDINGS ? JSON.parse(
  require('node:fs').readFileSync(process.env.ARC_SOURCE_BINDINGS, 'utf8')) : {};
const scopeBindings = Array.isArray(bindings) ? bindings : bindings.scopes || [];

async function observeScopes(page, verified) {
  // A closed menu proves nothing. Record each binding once per scenario when the real DOM exposes it.
  await Promise.all(scopeBindings.map(async binding => {
    const key = 'source scope ' + JSON.stringify([new URL(page.url()).pathname, ...binding]);
    if (verified.has(key)) return;
    const [outerRole, outerName, role, name] = binding;
    const parent = page.getByRole(outerRole, {name: outerName, exact: true});
    if (await parent.count() !== 1) return;
    const target = parent.getByRole(role, {name, exact: true});
    if (await target.count() === 1 && await target.isVisible()) verified.add(key);
  }));
}
const VERIFIED = Symbol('verifiedSource');
const MUTATIONS = Symbol('recentMutations');
const testPages = new WeakMap();
const clockContexts = new WeakSet();
const BEFORE_ACTION = Symbol.for('arcgen.beforeAction');
const ENTRY_TRACE = Symbol('entryTrace');
const ENTER = Symbol('enterApplication');
const READS = ['count', 'all', 'allTextContents', 'allInnerTexts', 'isVisible', 'isHidden', 'isEnabled',
  'isDisabled', 'isChecked', 'isEditable', 'innerText', 'textContent', 'inputValue', 'getAttribute', 'waitFor'];

// A generated helper can start with a locator on Playwright's initial blank tab. Defer the default
// entry until first use so explicit deep links, routing mocks and clock setup still run first.
function defaultEntry(page) {
  let started;
  const goto = page.goto;
  page.goto = function (...args) {
    // An explicit goto wins even if a feedback observer reads locators before navigation commits.
    delete page[ENTER];
    return goto.apply(this, args);
  };
  const navigated = frame => {
    if (frame === page.mainFrame()) delete page[ENTER];
  };
  page.on('framenavigated', navigated);
  page[ENTER] = () => {
    if (page.url() !== 'about:blank') return;
    return started ??= (async () => {
      if (!await page.evaluate(() => !!document.body?.hasChildNodes()))
        await page.goto('/', {waitUntil: 'domcontentloaded'});
      delete page[ENTER];
    })();
  };
  return () => { page.goto = goto; page.off('framenavigated', navigated); delete page[ENTER]; };
}

// Wraps Locator actions once per worker; each test registers its own check on its page.
function watchActions(page) {
  const proto = Object.getPrototypeOf(page.locator('body'));
  if (proto[BEFORE_ACTION]) return;
  proto[BEFORE_ACTION] = true;
  for (const name of [...ACTIONS, ...READS]) {
    const original = proto[name];
    if (typeof original !== 'function') continue;
    proto[name] = async function (...args) {
      const page = this.page();
      try {
        if (page[ENTER]) await page[ENTER]();
        if (!ACTIONS.includes(name)) return await original.apply(this, args);
        const check = page[BEFORE_ACTION];
        const after = check && await check(this, name, args[0]);
        const record = !args[0]?.trial && page[ENTRY_TRACE]?.begin(this, name);
        const result = await original.apply(this, args);
        if (record) record();
        if (after) after();
        recordLocator(this);
        return result;
      } catch (error) {
        await rememberFailedPage(page, error);
        throw error;
      }
    };
  }
}

// Helpers can close a second user's context in finally, before fixture teardown.
async function rememberFailedPage(page, error) {
  try {
    const state = testPages.get(base.info());
    if (!state) return;
    if (state.failure?.error === error) return;
    state.failure = null;
    const url = page.url();
    if (page === state.primary || new URL(url).origin !== state.origin || page.isClosed()) return;
    const aria = await page.locator('body').ariaSnapshot({timeout: 500});
    if (page.url() === url) state.failure = {error, messages:[error.message, String(error)], url, aria:aria.slice(0, 16000),
      recentMutations:page[MUTATIONS]?.() || []};
  } catch { /* Preserve the original action or assertion error when the page has gone away. */ }
}

function sameFailure(record, error, file) {
  if (record.error === error) return true;
  if (!record.messages.includes(error.message) || typeof file !== 'string' || !file) return false;
  // Playwright serializes errors and filters its internal frames. Compare all
  // frames in this test file, not just a matcher message or a helper's first
  // frame: a caught child failure can have the same wording as a later failure
  // in the primary session. Missing/boxed stacks cannot confirm that child.
  const escaped = file.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const frame = new RegExp('^\\s*at (?:.*?\\()?'+escaped+':(\\d+):(\\d+)\\)?$');
  const frames = value => typeof value?.stack === 'string' ? value.stack.split('\n')
    .map(line => frame.exec(line)).filter(Boolean).map(match => match[1]+':'+match[2]) : [];
  const captured = frames(record.error), terminal = frames(error);
  return captured.length > 0 && captured.length === terminal.length
    && captured.every((location, index) => location === terminal[index]);
}

function recordLocator(locator) {
  const label = locator.description();
  if (label?.startsWith('arc-source ') || label?.startsWith('arc-locator ')) locator.page()[VERIFIED]?.add(label);
}

function locatorAssertions(assertion, locator, positive = true, soft = false) {
  return new Proxy(assertion, {
    get(assertions, property) {
      const value = Reflect.get(assertions, property);
      if (property === 'not') return locatorAssertions(value, locator, !positive, soft);
      if (typeof property !== 'string' || !property.startsWith('to') || typeof value !== 'function') return value;
      return async (...options) => {
        const page = locator.page();
        if (page[ENTER]) await page[ENTER]();
        const errors = soft ? base.info().errors.length : 0;
        // These states have only an ARIA spelling on native buttons/links.
        // checked and selected can also be HTML attributes, so keep those literal.
        if (property === 'toHaveAttribute' && ['current', 'pressed', 'expanded'].includes(options[0])
            && bindings.states?.[options[0]]?.includes(options[1])
            && /^(?:arc-source \d+ \S+|arc-locator \d+) (?:button|link) /.test(locator.description() || ''))
          options[0] = 'aria-' + options[0];
        let result;
        try {
          result = await value.apply(assertions, options);
        } catch (error) {
          await rememberFailedPage(page, error);
          throw error;
        }
        if (soft && base.info().errors.length > errors) await rememberFailedPage(page, base.info().errors[errors]);
        else if (positive && property === 'toBeVisible' && options[0]?.visible !== false) {
          recordLocator(locator);
          page[ENTRY_TRACE]?.visible(locator);
        }
        return result;
      };
    },
  });
}

// A heading or message is often only asserted, never clicked. Keep Playwright's own matcher, options and errors.
function wrapExpect(target, soft = false) {
  return new Proxy(target, {
    apply(fn, receiver, args) {
      const assertion = Reflect.apply(fn, receiver, args);
      const locator = args[0];
      return typeof locator?.description === 'function' && typeof locator.page === 'function'
        ? locatorAssertions(assertion, locator, true, soft) : assertion;
    },
    get(fn, property, receiver) {
      if (property === 'soft') return soft ? receiver : wrapExpect(fn.soft, true);
      return Reflect.get(fn, property, receiver);
    },
  });
}
// Only a final record assertion is compiled to this probe. Real Tab presses leave focus
// on the target and include positive tab order, shadow roots, inert and disabled controls.
const fixtureExpect = wrapExpect(expect.extend({
  async toBeTabReachable(locator) {
    const deadline = Date.now() + 3000;
    const visited = await locator.evaluateHandle(() => new WeakSet(), undefined, {timeout:3000});
    let pass = false;
    try {
      while (Date.now() < deadline) {
        await locator.page().keyboard.press('Tab');
        const state = await locator.evaluate((el, seen) => {
          let active = el.ownerDocument.activeElement;
          while (active?.shadowRoot?.activeElement) active = active.shadowRoot.activeElement;
          if (active === el && el.ownerDocument.hasFocus()) return 'reached';
          // While tabbing through a frame its containing document sees only the frame.
          if (!active || active.matches('iframe,frame') || !el.ownerDocument.hasFocus()) return 'moving';
          if (seen.has(active)) return 'cycle';
          seen.add(active);
          return 'moving';
        }, visited, {timeout:Math.max(1, deadline - Date.now())});
        if (state === 'reached') { pass = true; break; }
        if (state === 'cycle') break;
      }
    } finally {
      await visited.dispose();
    }
    return {pass, message: () => pass ? 'Tab reached ' + locator : 'Tab navigation did not reach ' + locator};
  }
}));

function visibleTextSample(target) {
  return target.filter({visible:true}).evaluateAll(nodes => nodes.map(node => ({
    raw: node.textContent, visible: node.innerText
  })));
}

// Keep literal DOM whitespace, but require the same text in the rendered projection too.
// Non-HTML nodes without innerText retain the original raw-text behavior.
async function expectExactText(target, wanted) {
  await fixtureExpect(target).toBeVisible();
  const normalized = text => String(text).trim().replace(/\s+/g, ' ');
  await expect.poll(async () => (await visibleTextSample(target)).map(({raw, visible}) => ({
    raw, visible: normalized(typeof visible === 'string' ? visible : raw)
  }))).toEqual([{raw: wanted, visible: normalized(wanted)}]);
  target.page()[VERIFIED]?.add('exact text ' + target.toString() + ' = ' + JSON.stringify(wanted));
}

async function expectTextToken(target, value) {
  const token = String(value);
  if (!token) throw new Error('An independently identifiable value must be nonempty');
  await fixtureExpect(target).toBeVisible();
  const match = expect.stringMatching(textToken(token));
  // Read both projections from one currently visible match. Hidden descendants
  // must not supply a readable ID, and layout gaps must not replace DOM boundaries.
  await expect.poll(() => visibleTextSample(target)).toEqual([{raw: match, visible: match}]);
  target.page()[VERIFIED]?.add('text token ' + target.toString() + ' = ' + JSON.stringify(token));
}

async function expectRecordSet(collection, recordsIn, identityIn, expected, options) {
  if (collection.page()[ENTER]) await collection.page()[ENTER]();
  await assertRecordSet(collection, recordsIn, identityIn, expected, options);
  const label = options?.ordered ? 'record order in ' : 'record identities in ';
  collection.page()[VERIFIED]?.add(label + collection.toString() + ' = ' + JSON.stringify(expected));
}

async function expectNamedRecordSet(collection, role, names, {ordered = false} = {}) {
  if (collection.page()[ENTER]) await collection.page()[ENTER]();
  if (names.length) await expect(collection).toBeVisible();
  else await expect(collection).toHaveCount(1);
  const records = collection.getByRole(role).filter({visible:true});
  await expect(records).toHaveCount(names.length);
  if (ordered) {
    for (const [index, name] of names.entries()) await expect(records.nth(index)).toHaveAccessibleName(name);
  } else {
    const counts = new Map();
    for (const name of names) counts.set(name, (counts.get(name) || 0) + 1);
    for (const [name, count] of counts)
      await expect(collection.getByRole(role, {name, exact:true}).filter({visible:true})).toHaveCount(count);
  }
  collection.page()[VERIFIED]?.add((ordered ? 'record name order in ' : 'record names in ')
    + collection.toString() + ' = ' + JSON.stringify(names));
}

// Start a separate user session against the same server. The scenario owns its entry and assertions.
async function withFreshSession(page, use) {
  const browser = page.context().browser();
  const context = await browser.newContext({baseURL: process.env.ARC_TEST_URL, storageState: {cookies: [], origins: []}});
  try {
    const fresh = await context.newPage();
    context.setDefaultTimeout(3000);
    const info = base.info();
    const pages = testPages.get(info);
    try {
      await monitorTestPage(fresh, () => use(fresh), info, pages);
    } catch (error) {
      await rememberFailedPage(fresh, error);
      throw error;
    }
  } finally {
    await context.close();
  }
}

// Start from the actual destination without the originating tab's SPA or history state.
// The same browser context retains cookies and origin storage, unlike withFreshSession.
async function withDirectVisit(page, use) {
  const info = base.info();
  const pages = testPages.get(info);
  const target = new URL(page.url());
  const sameApp = url => /^https?:$/.test(url.protocol) && url.origin === pages?.origin
    && !url.username && !url.password;
  if (!sameApp(target)) throw new Error('Direct visit requires an open application page.');
  const direct = await page.context().newPage();
  try {
    // Check each main-document hop before dispatch, including HTTP redirects.
    // This bounds this helper's navigation, not arbitrary application traffic.
    const client = await direct.context().newCDPSession(direct);
    const {frameTree} = await client.send('Page.getFrameTree');
    client.on('Fetch.requestPaused', ({requestId, frameId, request}) => {
      const blocked = frameId === frameTree.frame.id && !sameApp(new URL(request.url));
      const action = blocked ? client.send('Fetch.failRequest', {requestId, errorReason:'BlockedByClient'})
        : client.send('Fetch.continueRequest', {requestId});
      action.catch(() => {}); // Closing the tab detaches its session.
    });
    await client.send('Fetch.enable', {patterns:[{resourceType:'Document', requestStage:'Request'}]});
    await monitorTestPage(direct, async () => {
      await direct.goto(target.href, {waitUntil:'domcontentloaded', timeout:3000});
      if (!sameApp(new URL(direct.url()))) throw new Error('Direct visit left the application.');
      await use(direct);
    }, info, pages);
  } catch (error) {
    await rememberFailedPage(direct, error);
    throw error;
  } finally {
    await direct.close();
  }
}

async function expectAcrossReload(page, label, assertState) {
  await base.step('Before reload: ' + label, assertState);
  await page.reload();
  await base.step('After reload: ' + label, assertState);
  page[VERIFIED]?.add('Same state across reload: ' + label);
}

// Keep the error in the document that produced it. A reload, a child frame, or an error
// from a different SPA location cannot establish that the final main document crashed.
function watchDocumentErrors() {
  if (window !== window.top) return;
  const empty = () => {
    const root = document.getElementById('root');
    if (!root?.matches('div') || root.parentNode !== document.body || root.childElementCount || root.textContent.trim())
      return false;
    if (root.matches('[role],[aria-label],[aria-labelledby],[contenteditable]') || root.shadowRoot) return false;
    // A modal portal, a drawable element, or text outside the root can be the active UI.
    const inert = node => node === root || node.nodeType === Node.COMMENT_NODE
      || (node.nodeType === Node.TEXT_NODE && !node.textContent.trim())
      || (node.nodeType === Node.ELEMENT_NODE && node.matches('script,style,link,template,noscript'));
    return [...document.body.childNodes].every(inert);
  };
  const state = window[Symbol.for('arcgen.documentError')] = {empty, errors: []};
  let recovery;
  const record = value => {
    const href = location.href;
    let message;
    try { message = String(value).slice(0, 500); } catch { message = 'Unprintable error value'; }
    const observed = {origin: location.origin, route: location.pathname, message};
    if (state.errors.length < 12 && !state.errors.some(error => error.route === observed.route && error.message === observed.message))
      state.errors.push(observed);
    // React can unmount the root during the same task. Ignore earlier exceptions on a working page.
    queueMicrotask(() => {
      if (href !== location.href || !empty()) return;
      state.failure = {href, message: observed.message};
      recovery?.disconnect();
      recovery = new MutationObserver(() => {
        if (href === location.href && empty()) return;
        delete state.failure;
        recovery.disconnect();
      });
      recovery.observe(document.documentElement, {childList: true, subtree: true, characterData: true, attributes: true});
    });
  };
  window.addEventListener('error', e => { if (e.isTrusted && e instanceof ErrorEvent) record(e.error ?? e.message); });
  window.addEventListener('unhandledrejection', e => { if (e.isTrusted) record(e.reason); });
}

function emptyAppAfterError(origin) {
  const state = window[Symbol.for('arcgen.documentError')];
  return location.origin === origin && state?.failure?.href === location.href && state.empty() ? state.failure : null;
}

async function crashedDestination(page, origin) {
  const sample = () => page.evaluate(emptyAppAfterError, origin).catch(() => null);
  const first = await sample();
  if (!first) return '';
  // Only an empty document with an uncaught error pays this wait. Allow a boundary or redirect to recover.
  await new Promise(resolve => setTimeout(resolve, 1000));
  const last = await sample();
  return last && first.href === last.href && first.message === last.message
    ? 'Application root remained empty after an uncaught error on ' + new URL(last.href).pathname + ': ' + last.message : '';
}

// Observe routing, not business success. Never read payloads, headers or query strings.
function trackMutations(page, origin) {
  const entries = [], byRequest = new WeakMap();
  const sameOrigin = () => {
    try { return !!origin && new URL(page.url()).origin === origin; } catch { return false; }
  };
  const request = value => {
    if (!sameOrigin() || !['POST', 'PUT', 'PATCH', 'DELETE'].includes(value.method())
      || !['fetch', 'xhr', 'document'].includes(value.resourceType())) return;
    let url;
    try { url = new URL(value.url()); } catch { return; }
    if (url.origin !== origin) return;
    const entry = {method:value.method(), path:url.pathname.slice(0,160), status:'pending'};
    byRequest.set(value, entry);
    entries.push(entry);
    if (entries.length > 6) entries.shift();
  };
  const response = value => {
    const entry = byRequest.get(value.request());
    if (entry) entry.status = value.status();
  };
  const failed = value => {
    const entry = byRequest.get(value);
    if (!entry) return;
    if (typeof entry.status === 'number') entry.transferFailed = true;
    else entry.status = 'failed';
  };
  page.on('request',request); page.on('response',response); page.on('requestfailed',failed);
  return {
    snapshot:() => sameOrigin() ? entries.map(entry => ({...entry})) : [],
    stop:() => {page.off('request',request);page.off('response',response);page.off('requestfailed',failed);},
  };
}

async function monitorTestPage(page, use, info, pages) {
  // Both call forms operate on the supplied locator, including its original scope.
  page.chooseOptionByLabel ??= chooseOptionByLabel;
  page.expectSelectedLabel ??= expectSelectedLabel;
  const {origin, verified} = pages;
  const sid = info.title.split(/\s+/)[0];
  const title = Object.hasOwn(bindings.arrivals || {}, sid) && bindings.arrivals[sid];
  if (page === pages.primary && title) {
    page[ENTRY_TRACE] = require('./entry_trace.cjs').traceEntry(page, origin, [title], sample => {
      info.annotations.push({type:'entry-observation', description:JSON.stringify(sample)});
    });
  }
  const mutations = trackMutations(page, origin);
  page[MUTATIONS] = mutations.snapshot;
  try {
    if (origin) await page.addInitScript(watchDocumentErrors);
    const earlier = new Map();
    let firstConflict;
    page[VERIFIED] = verified;
    watchActions(page);
    page[BEFORE_ACTION] = async () => {
      await observeScopes(page, verified);
      const names = await sharedNames(page, bindings, page[ENTRY_TRACE]?.opening()).catch(() => []);
      const path = (() => { try { return new URL(page.url()).pathname; } catch { return page.url(); } })();
      for (const name of names) if (!earlier.has(name)) earlier.set(name, path);
      if (names.length && !firstConflict) {
        const url = page.url();
        const aria = await page.locator('body').ariaSnapshot({timeout:500}).catch(String);
        firstConflict = {url, aria:page.url() === url ? aria.slice(0,16000) : '',
          recentMutations:page.url() === url ? mutations.snapshot() : []};
      }
    };
    const consoleErrors = [], pageErrors = [], apiErrors = [], pending = [];
    page.on('pageerror', error => {
      consoleErrors.push(String(error));
      const route = new URL(page.url()).pathname;
      const message = String(error).slice(0, 500);
      if (pageErrors.length < 12 && !pageErrors.some(e => e.route === route && e.message === message))
        pageErrors.push({route, message});
    });
    page.on('console', m => { if (m.type() === 'error') consoleErrors.push(m.text()); });
    const localRequest = r => !origin || new URL(r.url()).origin === origin;
    page.on('requestfailed', r => {
      if (localRequest(r)) apiErrors.push({url:r.url(), error:r.failure()?.errorText});
    });
    page.on('response', r => {
      if (r.status() >= 400 && localRequest(r)) pending.push(r.text().catch(String).then(body =>
        apiErrors.push({url:r.url(), method:r.request().method(), status:r.status(), body:body.slice(0,2000)})));
    });
    // Playwright installs the clock for all tabs in a context. A new direct
    // visit must not rewind the originating tab's clock or reset its timers.
    if (process.env.ARC_TEST_CLOCK && !clockContexts.has(page.context())) {
      await page.clock.install({time:new Date(process.env.ARC_TEST_CLOCK)});
      clockContexts.add(page.context());
    }
    try { await use(); } catch (error) {
      await rememberFailedPage(page, error);
      throw error;
    }
    page[BEFORE_ACTION] = null;
    if (!page.isClosed()) await observeScopes(page, verified);
    if (page === pages.primary && verified.size) await info.attach('verified-source', {contentType:'application/json',
      body:JSON.stringify([...verified].sort())});
    let fixtureError = '', earlierConflict;
    if (info.status === 'passed') {
      const final = page.isClosed() ? [] : await sharedNames(page, bindings).catch(() => []);
      const shared = [...final, ...[...earlier].filter(([name]) => !final.includes(name))
        .map(([name, path]) => `${name} (on ${path})`)];
      if (shared.length) {
        fixtureError = 'Strict-mode hazard. Names: ' + shared.slice(0, 5).join(' | ') +
          '. Check the controls in their source-defined scopes. Preserve separately required actions.';
        if (!final.length) earlierConflict = firstConflict;
      } else if (origin && pageErrors.length && !page.isClosed()) fixtureError = await crashedDestination(page, origin);
    }
    if (page !== pages.primary) {
      if (fixtureError) {
        const error = new Error(fixtureError);
        if (earlierConflict) pages.failure = {...earlierConflict, error, messages:[error.message, String(error)]};
        else await rememberFailedPage(page, error);
        throw error;
      }
      return;
    }
    if (info.status !== 'passed' || fixtureError) {
      const failed = pages.failure;
      const observed = failed && info.errors.filter(error => sameFailure(failed, error, info.file)).length === 1
        ? failed : earlierConflict;
      if (!observed && pending.length)
        await Promise.race([Promise.allSettled(pending), new Promise(r => setTimeout(r, 1000))]);
      const aria = observed ? observed.aria : await page.locator('body').ariaSnapshot({timeout:1500}).catch(String);
      const documentErrors = !observed && origin ? await page.evaluate(expected =>
        location.origin === expected ? window[Symbol.for('arcgen.documentError')]?.errors || [] : [], origin).catch(() => []) : [];
      await info.attach('failure-evidence', {contentType:'application/json', body:JSON.stringify({
        url:observed ? observed.url : page.url(), aria:aria.slice(0,16000),
        recentMutations:observed ? observed.recentMutations || [] : mutations.snapshot(),
        ...(observed ? {} : {consoleErrors:[...new Set(consoleErrors)], pageErrors, documentErrors, apiErrors})})});
    }
    if (fixtureError) throw new Error(fixtureError);
  } finally {
    page[ENTRY_TRACE]?.stop();
    delete page[ENTRY_TRACE];
    mutations.stop();
    delete page[MUTATIONS];
  }
}

const test = base.extend({
  evidence: [async ({page}, use, info) => {
    const origin = process.env.ARC_TEST_URL && new URL(process.env.ARC_TEST_URL).origin;
    const pages = {primary:page, origin, verified:new Set()};
    testPages.set(info, pages);
    await monitorTestPage(page, use, info, pages);
  }, {auto:true, timeout:5000}],
  // The evidence fixture starts first and tears down last, so a source assertion failure retains the page.
  sourceOutcomes: [async ({page, evidence}, use, info) => {
    const checks = bindings.scenarios?.[info.title.split(/\s+/)[0]] || [];
    await verifyOutcomes(page, checks, async () => {
      const endEntry = defaultEntry(page);
      try { await use(); } finally { endEntry(); }
    }, info, page[VERIFIED], BEFORE_ACTION);
  }, {auto: true, timeout: 10000}]
});
// Use the owning field for both native selection and a linked ARIA popup.
async function chooseOptionByLabel(field, label) {
  const page = field.page();
  if (page[ENTER]) await page[ENTER]();
  const type = await field.evaluate(el => el.localName === 'select' ? 'native' : el.getAttribute('role'));
  if (type === 'native') {
    await field.selectOption({label});
    return;
  }
  if (type !== 'combobox') throw new Error('Selection requires a select element or a combobox.');
  const options = {name:label, exact:true};
  let choice = field.getByRole('listbox').getByRole('option', options);
  // A modal listbox can hide its trigger from the accessibility tree while open.
  const handle = await field.elementHandle();
  try {
    if (await handle.getAttribute('aria-expanded') !== 'true') await field.click();
    const readPopup = el => el.isConnected ? {
      expanded:el.getAttribute('aria-expanded'),
      linked:['aria-controls','aria-owns'].flatMap(attr => (el.getAttribute(attr) || '').split(/\s+/)
        .filter(Boolean).map(id => '#' + CSS.escape(id))).join(','),
    } : null;
    let owner;
    await expect.poll(async () => {
      owner = await handle.evaluate(readPopup) ?? await field.evaluate(readPopup);
      return owner?.expanded;
    }).toBe('true');
    if (owner.linked) {
      const frame = await handle.ownerFrame();
      if (!frame) throw new Error('The combobox was detached before its popup opened.');
      const popup = frame.locator(owner.linked).and(frame.getByRole('listbox'));
      choice = choice.or(popup.getByRole('option', options));
    }
  } finally { await handle.dispose(); }
  await choice.filter({visible:true}).click();
}

async function expectSelectedLabel(field, label) {
  await fixtureExpect(field).toBeVisible();
  const tag = await field.evaluate(el => el.localName);
  if (tag === 'select') {
    await expect.poll(() => field.evaluate(el => Array.from(el.selectedOptions, option => option.label))).toContain(label);
  } else if (tag === 'input') {
    await fixtureExpect(field).toHaveValue(label);
  } else {
    // A select-only button exposes its selection as text. Exclude its option list,
    // including options that remain mounted while closed.
    await expect.poll(() => field.evaluate(el => {
      const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      const parts = [];
      while (walker.nextNode()) {
        const node = walker.currentNode;
        if (node.parentElement.closest('[role=listbox],[role=option],[aria-hidden=true]')) continue;
        const range = document.createRange();
        range.selectNodeContents(node);
        if (range.getClientRects().length && getComputedStyle(node.parentElement).visibility === 'visible')
          parts.push(node.textContent);
      }
      return parts.join('').replace(/\s+/g, ' ').trim();
    })).toBe(label);
  }
}

async function readDownloadBytes(download) {
  return buffer(await download.createReadStream());
}

async function grantTextClipboard(page) {
  const origin = new URL(process.env.ARC_TEST_URL).origin;
  if (new URL(page.url()).origin !== origin) throw new Error('Clipboard access requires an open application page.');
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'], {origin});
  return origin;
}

// Supply external input through Chromium's clipboard. The application still handles
// the real keyboard shortcut or the click on its own visible paste command.
async function pasteExternalText(page, text, menuItem, key) {
  if (typeof text !== 'string') throw new Error('Paste requires a text payload.');
  if (key !== undefined && (menuItem != null || typeof key !== 'string' ||
      !/^(?:(?:Control|Meta)\+(?:Shift\+)?|Shift\+(?:Control|Meta)\+)v$/.test(key)))
    throw new Error('For literal keyboard paste omit the menu locator and pass Control or Meta, optional Shift and v.');
  await grantTextClipboard(page);
  await page.evaluate(value => navigator.clipboard.writeText(value), text);
  if (menuItem) await menuItem.click();
  else await page.keyboard.press(key ?? 'ControlOrMeta+v');
}

async function expectCopiedText(control, expected) {
  if (typeof expected !== 'string') throw new Error('Copy requires the expected plain text.');
  const page = control.page();
  const origin = await grantTextClipboard(page);
  // An earlier successful copy must not satisfy this click. Keep clipboard contents out of reports.
  const ready = await page.evaluate(async value => {
    if (await navigator.clipboard.readText() !== value) return true;
    await navigator.clipboard.writeText(value === '' ? ' ' : '');
    return await navigator.clipboard.readText() !== value;
  }, expected);
  if (!ready) throw new Error('Could not establish a distinct clipboard value before clicking Copy.');
  await control.click();
  await expect.poll(() => page.evaluate(async ({origin, expected}) =>
    location.origin === origin && await navigator.clipboard.readText() === expected, {origin, expected}),
    {message: 'The copy action should put the expected text on the clipboard.'}).toBe(true);
}

module.exports = {test, expect: fixtureExpect, chooseOptionByLabel, expectSelectedLabel, pasteExternalText, expectCopiedText, sharedNames, expectExactText, expectTextToken, expectRecordSet,
  expectNamedRecordSet, expectAcrossReload, withFreshSession, withDirectVisit, readDownloadBytes};
