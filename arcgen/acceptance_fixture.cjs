const {test: base, expect} = require('@playwright/test');

// Graders use strict locators and may accept a link or a button where the source allows either: a link and a
// button sharing a name in one section, or a field whose label equals a container's aria-label (getByLabel
// matches both), fail them even when this suite passes (Lite stackoverflow REQ-1.1). Checked on every passing page.
const SCOPES = 'section,nav,header,footer,main,aside,form,article,li,tr,[role=region],[role=dialog],' +
  '[role=navigation],[role=banner],[role=row],[role=listitem]';

async function sharedNames(page) {
  return page.evaluate((scopes) => {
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
    // A header/navigation control and a page control with one role and name: graders that locate without a scope
    // (case-insensitively) find both, e.g. a header "Sign in" beside the sign-in form's submit (Lite prestashop).
    const chrome = 'header,[role=banner],nav,[role=navigation]';
    const places = new Map();
    for (const element of document.querySelectorAll('a[href],button,[role=link],[role=button]')) {
      if (!element.getClientRects().length) continue;
      const name = clean(element.getAttribute('aria-label') || element.textContent).toLowerCase();
      if (!name) continue;
      const key = (element.matches('[role=button],button') ? 'button:' : 'link:') + name;
      const where = places.get(key) || new Set();
      places.set(key, where);
      where.add(element.closest(chrome) ? 'chrome' : 'page');
    }
    places.forEach((where, key) => { if (where.size > 1) found.push(key.replace(/^\w+:/, '') + ' (header and page)'); });
    const containers = [...document.querySelectorAll('[aria-label]')].filter(e => !e.matches('input,textarea,select'));
    for (const field of document.querySelectorAll('input,textarea,select')) {
      if (!field.getClientRects().length) continue;
      const label = clean(field.getAttribute('aria-label') || (field.labels && field.labels[0] && field.labels[0].textContent));
      if (label && containers.some(other => clean(other.getAttribute('aria-label')) === label)) found.push(label);
    }
    // A second copy of a named item, or of a named region inside one container: a widget repeating its host page's
    // cart rows (each with its own Unit price) failed REQ-4.1 on full prestashop a6f40fcfa311 while this suite passed.
    const items = '[role=row][aria-label],[role=listitem][aria-label],[role=article][aria-label],article[aria-label],' +
      'tr[aria-label],li[aria-label]';
    const role = element => element.getAttribute('role') || ({TR: 'row', LI: 'listitem'})[element.tagName] || 'article';
    const seen = new Set();
    for (const element of document.querySelectorAll(items)) {
      if (!element.getClientRects().length) continue;
      const key = role(element) + ':' + clean(element.getAttribute('aria-label')).toLowerCase();
      if (seen.has(key)) found.push(clean(element.getAttribute('aria-label')) + ' (two items)');
      seen.add(key);
    }
    const named = items + ',[role=region][aria-label],section[aria-label],[role=dialog][aria-label]';
    const containersOf = new Map();
    for (const element of document.querySelectorAll('[role=region][aria-label],section[aria-label],[role=status][aria-label]')) {
      if (!element.getClientRects().length) continue;
      const owner = element.parentElement ? element.parentElement.closest(named) : null;
      const names = containersOf.get(owner) || new Set();
      containersOf.set(owner, names);
      const key = (element.getAttribute('role') || 'region') + ':' + clean(element.getAttribute('aria-label')).toLowerCase();
      if (names.has(key)) found.push(clean(element.getAttribute('aria-label')) + ' (twice in one container)');
      names.add(key);
    }
    return [...new Set(found)];
  }, SCOPES);
}

const test = base.extend({
  evidence: [async ({page}, use, info) => {
    const consoleErrors = [], apiErrors = [], pending = [];
    page.on('pageerror', e => consoleErrors.push(String(e)));
    page.on('console', m => { if (m.type() === 'error') consoleErrors.push(m.text()); });
    page.on('requestfailed', r => apiErrors.push({url:r.url(), error:r.failure()?.errorText}));
    page.on('response', r => {
      if (r.status() >= 400) pending.push(r.text().catch(String).then(body =>
        apiErrors.push({url:r.url(), status:r.status(), body:body.slice(0,2000)})));
    });
    if (process.env.ARC_TEST_CLOCK) await page.clock.install({time:new Date(process.env.ARC_TEST_CLOCK)});
    await use();
    if (info.status === 'passed' && !page.isClosed()) {
      const shared = await sharedNames(page).catch(() => []);
      if (shared.length) throw new Error('Strict-mode hazard on the final page: a link and a button share a name in one ' +
        'section, a header control repeats a page control, a field label equals a container aria-label, two items ' +
        'share a name, or one container holds two regions with one name. Graders locating by role and name find ' +
        'two elements. Keep one element per name. Names: ' + shared.slice(0, 5).join(' | '));
    }
    if (info.status !== 'passed') {
      await Promise.race([Promise.allSettled(pending), new Promise(r => setTimeout(r, 1000))]);
      const aria = await page.locator('body').ariaSnapshot({timeout:1500}).catch(String);
      await info.attach('failure-evidence', {contentType:'application/json', body:JSON.stringify({
        url:page.url(), aria:aria.slice(0,16000), consoleErrors:[...new Set(consoleErrors)], apiErrors})});
    }
  }, {auto:true, timeout:5000}]
});
module.exports = {test, expect};
