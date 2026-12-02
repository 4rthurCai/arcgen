const {test: base, expect} = require('@playwright/test');
const {buffer} = require('node:stream/consumers');
const {verifyOutcomes, textToken, expectRecordSet: assertRecordSet} = require('./scenario_fixture.cjs');

// Inspect rendered controls at action boundaries as well as on the final page.
const SCOPES = 'section,nav,header,footer,main,aside,form,article,li,tr,[role=region],[role=dialog],' +
  '[role=navigation],[role=banner],[role=row],[role=listitem]';

async function sharedNames(page, {areas: declaredAreas = [], fragments = [], recordRegions = []} = {}) {
  return page.evaluate(({scopes, declaredAreas, fragments, recordRegions}) => {
    const clean = text => (text || '').trim().replace(/\s+/g, ' ');
    const byScope = new Map();
    for (const element of document.querySelectorAll('a[href],button,[role=link],[role=button]')) {
      if (!element.getClientRects().length) continue;
      const name = clean(element.getAttribute('aria-label') || element.textContent);
      if (!name) continue;
      const scope = element.parentElement ? element.parentElement.closest(scopes) : null;
      const names = byScope.get(scope) || new Map();
      byScope.set(scope, names);
      const roles = names.get(name) || new Set();
      names.set(name, roles);
      roles.add(element.matches('[role=button],button') ? 'button' : 'link');
    }
    const found = [];
    byScope.forEach(names => names.forEach((roles, name) => { if (roles.size > 1) found.push(name); }));
    // Compare header and page actions in their declared scopes.
    const chrome = 'header,[role=banner],nav,[role=navigation]';
    const places = new Map();
    for (const element of document.querySelectorAll('a[href],button,[role=link],[role=button]')) {
      if (!element.getClientRects().length) continue;
      const name = clean(element.getAttribute('aria-label') || element.textContent).toLowerCase();
      if (!name) continue;
      const key = (element.matches('[role=button],button') ? 'button:' : 'link:') + name;
      const where = places.get(key) || [];
      places.set(key, where);
      where.push(element);
    }
    // A page-root lookup is ambiguous, but the two scoped actions can both be valid.
    let sourceAreas;
    function hasSeparateOwner(control, other) {
      if (!declaredAreas.length) return false;
      if (!sourceAreas) {
        const declared = new Set(declaredAreas.map(pair => JSON.stringify(pair)));
        sourceAreas = new Map();
        for (const area of document.querySelectorAll('[aria-label],[aria-labelledby]')) {
          const role = area.getAttribute('role') || ({SECTION:'region', FORM:'form', DIALOG:'dialog', NAV:'navigation'})[area.tagName];
          const ids = area.getAttribute('aria-labelledby');
          const name = clean(ids ? ids.split(/\s+/).map(id => document.getElementById(id)?.textContent).join(' ')
            : area.getAttribute('aria-label'));
          const key = JSON.stringify([role, name]);
          if (declared.has(key) && area.getClientRects().length)
            sourceAreas.set(key, sourceAreas.has(key) ? null : area);
        }
      }
      return [...sourceAreas.values()].some(area => area?.contains(control) && !area.contains(other));
    }
    places.forEach((where, key) => {
      const body = where.filter(el => !el.closest(chrome));
      if (!body.length || body.length === where.length) return;
      if (where.length === 2 && hasSeparateOwner(body[0], where.find(el => el !== body[0]))) return;
      found.push(key.replace(/^\w+:/, '') + ' (header and page)');
    });
    const containers = [...document.querySelectorAll('[aria-label]')].filter(e => !e.matches('input,textarea,select'));
    for (const field of document.querySelectorAll('input,textarea,select')) {
      if (!field.getClientRects().length) continue;
      const label = clean(field.getAttribute('aria-label') || (field.labels && field.labels[0] && field.labels[0].textContent));
      if (!label) continue;
      const conflict = containers.find(other => {
        if (clean(other.getAttribute('aria-label')) !== label) return false;
        if (!other.getClientRects().length || other.closest('[inert],[aria-hidden="true"]')
            || getComputedStyle(other).visibility !== 'visible') return false;
        // A data cell or header can legitimately share a value with a filter
        // option outside the table. Role-scoped actions still locate both.
        if (other.matches('th,td,[role=rowheader],[role=columnheader],[role=gridcell],[role=cell]')
            && !other.contains(field) && !other.matches('button,a[href],[role=button],[role=link]')) return false;
        // e.g. a sidebar button and a checkbox in a dialog can share an item name.
        return !(other.matches('button,a[href],[role=button],[role=link]') &&
          hasSeparateOwner(field, other) && hasSeparateOwner(other, field));
      });
      if (conflict) found.push(`${label} (label matches ${field.localName} and ${conflict.localName}[aria-label])`);
    }
    // Compare repeated records within a collection.
    const items = '[role=row][aria-label],[role=listitem][aria-label],[role=article][aria-label],article[aria-label],' +
      'tr[aria-label],li[aria-label]';
    const role = element => element.getAttribute('role') || ({TR: 'row', LI: 'listitem'})[element.tagName] || 'article';
    const collections = 'table,ul,ol,menu,dialog,[role=table],[role=grid],[role=treegrid],[role=list],[role=feed],' +
      'section[aria-label],section[aria-labelledby],[role=region],[role=dialog]';
    const seen = new Map();
    for (const element of document.querySelectorAll(items)) {
      if (!element.getClientRects().length) continue;
      const key = JSON.stringify([role(element), clean(element.getAttribute('aria-label')), clean(element.innerText)]);
      const owner = element.parentElement?.closest(collections);
      const names = seen.get(owner) || new Set();
      if (names.has(key)) found.push(clean(element.getAttribute('aria-label')) + ' (two items)');
      names.add(key);
      seen.set(owner, names);
    }
    const named = items + ',[role=region][aria-label],section[aria-label],[role=dialog][aria-label]';
    const containersOf = new Map();
    function matchingFragment(el) {
      const controls = 'a,button,input,select,textarea,[tabindex],[contenteditable],[onclick]';
      if (!fragments.length || el.matches(controls) || el.querySelector(controls + ',[role]')) return false;
      const text = clean(el.innerText);
      const label = clean(el.getAttribute('aria-label'));
      return text && fragments.some(([prefix, suffix, insensitive]) => {
        if (!label.startsWith(prefix) || !label.endsWith(suffix)) return false;
        const value = label.slice(prefix.length, label.length - suffix.length);
        return insensitive ? value.toLowerCase() === text.toLowerCase() : value === text;
      });
    }
    for (const element of document.querySelectorAll('[role=region][aria-label],section[aria-label],[role=status][aria-label]')) {
      if (!element.getClientRects().length) continue;
      const owner = element.parentElement ? element.parentElement.closest(named) : null;
      const names = containersOf.get(owner) || new Map();
      containersOf.set(owner, names);
      const key = (element.getAttribute('role') || 'region') + ':' + clean(element.getAttribute('aria-label')).toLowerCase();
      const prior = names.get(key);
      if (prior && !(owner && key.startsWith('region:') && matchingFragment(prior) && matchingFragment(element)))
        found.push(clean(element.getAttribute('aria-label')) + ' (twice in one container)');
      names.set(key, element);
    }
    // Controls repeated within nested named areas may require independent scopes.
    const areas = 'nav[aria-label],[role=navigation][aria-label],section[aria-label],[role=region][aria-label],' +
      '[role=dialog][aria-label],form[aria-label]';
    // Independently identifiable records can offer the same action as their parent.
    // Require the source's naming pattern and the actual record value on screen.
    function sourceRecordAction(owner, element) {
      if (!recordRegions.length || !owner.matches('section:not([role]),[role=region]')) return false;
      const label = clean(owner.getAttribute('aria-label'));
      const role = element.getAttribute('role') || (element.tagName === 'BUTTON' ? 'button' : 'link');
      const name = clean(element.getAttribute('aria-label') || element.textContent);
      return recordRegions.some(([prefix, suffix, actions]) => {
        if (!label.startsWith(prefix) || !label.endsWith(suffix)) return false;
        const identity = label.slice(prefix.length, label.length - suffix.length);
        return identity && actions.some(([r, n]) => r === role && n === name)
          && owner.innerText?.split('\n').some(line => clean(line) === identity);
      });
    }
    for (const area of document.querySelectorAll(areas)) {
      if (!area.getClientRects().length) continue;
      const ownersByName = new Map();
      for (const element of area.querySelectorAll('a[href],button,[role=link],[role=button]')) {
        if (!element.getClientRects().length) continue;
        const name = clean(element.getAttribute('aria-label') || element.textContent).toLowerCase();
        if (!name) continue;
        const owner = element.parentElement.closest(areas);
        const owners = ownersByName.get(name) || new Map();
        // Keep the one eligible control, or null when the owner has duplicate controls.
        owners.set(owner, owners.has(owner) ? null : element);
        ownersByName.set(name, owners);
      }
      for (const [name, owners] of ownersByName) {
        if (!owners.has(area) || owners.size === 1) continue;
        if ([...owners].every(([owner, el]) => el && (owner === area || sourceRecordAction(owner, el)))) continue;
        found.push(`${name} (in ${clean(area.getAttribute('aria-label'))} and a named part of it)`);
      }
    }
    return [...new Set(found)];
  }, {scopes: SCOPES, declaredAreas, fragments, recordRegions});
}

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
const testPages = new WeakMap();
const BEFORE_ACTION = Symbol.for('arcgen.beforeAction');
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
        const result = await original.apply(this, args);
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
    state.failure = null;
    const url = page.url();
    if (page === state.primary || new URL(url).origin !== state.origin || page.isClosed()) return;
    const aria = await page.locator('body').ariaSnapshot({timeout: 500});
    if (page.url() === url) state.failure = {messages:[error.message, String(error)], url, aria:aria.slice(0, 16000)};
  } catch { /* Preserve the original action or assertion error when the page has gone away. */ }
}

function recordLocator(locator) {
  const label = locator.description();
  if (label?.startsWith('arc-source ')) locator.page()[VERIFIED]?.add(label);
}

// The same source textbox can be a native field or a contenteditable element.
// Use the current value of native fields, including textareas edited after mount.
async function containsFieldText(assertions, locator, text, options = {}) {
  const timeout = options.timeout ?? 3000;
  const start = Date.now();
  const native = await locator.evaluate(el => el.matches('input, textarea'), undefined, {timeout})
    .catch(() => false);
  const remaining = timeout ? Math.max(1, timeout - (Date.now() - start)) : 0;
  if (!native) return assertions.toContainText(text, {...options, timeout: remaining});
  const words = text.trim().split(/\s+/).map(word => word.replace(/[.*+?^{}$()|[\]\\]/g, '\\$&'));
  const fragment = new RegExp(words.join('\\s+'), options.ignoreCase ? 'iu' : 'u');
  return assertions.toHaveValue(fragment, {timeout: remaining});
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
        const fieldText = property === 'toContainText' && typeof options[0] === 'string' && options[0].trim()
          && !options[1]?.useInnerText && /^arc-source \d+ \S+ (?:textbox|searchbox) /.test(locator.description() || '');
        const errors = soft ? base.info().errors.length : 0;
        // These states have only an ARIA spelling on native buttons/links.
        // checked and selected can also be HTML attributes, so keep those literal.
        if (property === 'toHaveAttribute' && ['current', 'pressed', 'expanded'].includes(options[0])
            && bindings.states?.[options[0]]?.includes(options[1])
            && /^arc-source \d+ \S+ (?:button|link) /.test(locator.description() || ''))
          options[0] = 'aria-' + options[0];
        let result;
        try {
          result = fieldText ? await containsFieldText(assertions, locator, ...options) : await value.apply(assertions, options);
        } catch (error) {
          await rememberFailedPage(page, error);
          throw error;
        }
        if (soft && base.info().errors.length > errors) await rememberFailedPage(page, base.info().errors[errors]);
        else if (positive && property === 'toBeVisible' && options[0]?.visible !== false) recordLocator(locator);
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

// Poll until the *visible container's raw DOM text* has the required form. A child span or a CSS gap alone
// does not establish a word boundary in its containing cell.
async function expectExactText(target, wanted) {
  await fixtureExpect(target).toBeVisible();
  await expect.poll(() => target.textContent()).toBe(wanted);
  target.page()[VERIFIED]?.add('exact text ' + target.toString() + ' = ' + JSON.stringify(wanted));
}

async function expectTextToken(target, value) {
  const token = String(value);
  if (!token) throw new Error('An independently identifiable value must be nonempty');
  await fixtureExpect(target).toBeVisible();
  await expect.poll(() => target.textContent()).toMatch(textToken(token));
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

// A raw count can return zero while a destination is mounting, or return old
// rows while a submission is being handled. Observe only browser activity;
// the count itself always comes from the source-defined accessibility roles.
async function captureNamedCount(collection, roles, prefix) {
  const page = collection.page();
  const name = new RegExp('^' + prefix.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '.+');
  const records = roles.map(role => collection.getByRole(role, {name})).reduce((a, b) => a.or(b));
  const origin = new URL(page.url()).origin;
  async function sample() {
    // Persistent background requests or an absent collection make this measurement
    // inconclusive. Preserve the original comparison on both sides in that case.
    const deadline = Date.now() + 1500;
    let previous;
    do {
      const requests = (await page.requests()).filter(request => ['xhr', 'fetch'].includes(request.resourceType())
        && new URL(request.url()).origin === origin);
      if (await collection.count() === 1 && !requests.some(r => r.timing().responseEnd < 0 && !r.failure())) {
        const count = await records.count();
        const last = requests.at(-1);
        if (previous && previous.count === count && previous.last === last) return count;
        previous = {count, last};
      } else previous = undefined;
      await new Promise(resolve => setTimeout(resolve, 60));
    } while (Date.now() < deadline);
    return undefined;
  }
  const before = await sample();
  return async (originalAfter, originalBefore) => {
    const after = before === undefined ? undefined : await sample();
    if (after === undefined || (before === 0 && after === 0)) expect(originalAfter).toBe(originalBefore);
    else expect(after, 'Record count changed in ' + collection).toBe(before);
  };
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
      if (!pages.failure?.messages.includes(error.message)) await rememberFailedPage(fresh, error);
      throw error;
    }
  } finally {
    await context.close();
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
  const state = window[Symbol.for('arcgen.documentError')] = {empty};
  let recovery;
  const record = value => {
    const href = location.href;
    // React can unmount the root during the same task. Ignore earlier exceptions on a working page.
    queueMicrotask(() => {
      if (href !== location.href || !empty()) return;
      state.failure = {href, message: String(value).slice(0, 500)};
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

async function monitorTestPage(page, use, info, pages) {
  // Both call forms operate on the supplied locator, including its original scope.
  page.chooseOptionByLabel ??= chooseOptionByLabel;
  page.expectSelectedLabel ??= expectSelectedLabel;
  const {origin, verified} = pages;
  if (origin) await page.addInitScript(watchDocumentErrors);
  const earlier = new Map();
  let firstConflict;
  page[VERIFIED] = verified;
  watchActions(page);
  page[BEFORE_ACTION] = async () => {
    await observeScopes(page, verified);
    const names = await sharedNames(page, bindings).catch(() => []);
    const path = (() => { try { return new URL(page.url()).pathname; } catch { return page.url(); } })();
    for (const name of names) if (!earlier.has(name)) earlier.set(name, path);
    if (names.length && !firstConflict) {
      const url = page.url();
      const aria = await page.locator('body').ariaSnapshot({timeout:500}).catch(String);
      firstConflict = {url, aria:page.url() === url ? aria.slice(0,16000) : ''};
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
  page.on('requestfailed', r => apiErrors.push({url:r.url(), error:r.failure()?.errorText}));
  page.on('response', r => {
    if (r.status() >= 400) pending.push(r.text().catch(String).then(body =>
      apiErrors.push({url:r.url(), method:r.request().method(), status:r.status(), body:body.slice(0,2000)})));
  });
  if (process.env.ARC_TEST_CLOCK) await page.clock.install({time:new Date(process.env.ARC_TEST_CLOCK)});
  await use();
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
      if (earlierConflict) pages.failure = {...earlierConflict, messages:[error.message, String(error)]};
      throw error;
    }
    return;
  }
  if (info.status !== 'passed' || fixtureError) {
    const failed = pages.failure;
    const observed = failed && info.errors.some(error => failed.messages.includes(error.message)) ? failed : earlierConflict;
    if (!observed && pending.length)
      await Promise.race([Promise.allSettled(pending), new Promise(r => setTimeout(r, 1000))]);
    const aria = observed ? observed.aria : await page.locator('body').ariaSnapshot({timeout:1500}).catch(String);
    await info.attach('failure-evidence', {contentType:'application/json', body:JSON.stringify({
      url:observed ? observed.url : page.url(), aria:aria.slice(0,16000),
      ...(observed ? {} : {consoleErrors:[...new Set(consoleErrors)], pageErrors, apiErrors})})});
  }
  if (fixtureError) throw new Error(fixtureError);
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
async function pasteExternalText(page, text, menuItem) {
  if (typeof text !== 'string') throw new Error('Paste requires a text payload.');
  await grantTextClipboard(page);
  await page.evaluate(value => navigator.clipboard.writeText(value), text);
  if (menuItem) await menuItem.click();
  else await page.keyboard.press('ControlOrMeta+v');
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
  expectNamedRecordSet, expectAcrossReload, withFreshSession, captureNamedCount, readDownloadBytes};
