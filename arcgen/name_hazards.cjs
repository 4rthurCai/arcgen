// Inspect rendered controls at action boundaries as well as on the final page.
const SCOPE_TAGS = ['section','nav','header','footer','main','aside','form','article','li','tr'];
const SCOPE_ROLES = ['region','dialog','navigation','banner','row','listitem'];
const SCOPES = [...SCOPE_TAGS, ...SCOPE_ROLES.map(role => `[role=${role}]`)].join(',');
// A body sentinel lets otherwise unscoped controls share their document scope.
const NEAREST_SCOPE = 'xpath=ancestor::*[' + [...SCOPE_TAGS, 'body'].map(tag => `self::${tag}`)
  .concat(SCOPE_ROLES.map(role => `@role="${role}"`)).join(' or ') + '][1]';

async function sharedNames(page, {areas: declaredAreas = [], fragments = [], recordRegions = []} = {}) {
  const sample = await page.evaluate(({scopes, declaredAreas, fragments, recordRegions}) => {
    const clean = text => (text || '').trim().replace(/\s+/g, ' ');
    const byScope = new Map();
    const found = [];
    // Collect hints for same-scope and header/page actions. Neither becomes a
    // finding until the public role engine confirms the actual roles and names.
    const chrome = 'header,[role=banner],nav,[role=navigation]';
    const places = new Map();
    for (const element of document.querySelectorAll('a[href],button,[role=link],[role=button]')) {
      if (!element.getClientRects().length || getComputedStyle(element).visibility !== 'visible'
          || element.closest('[aria-hidden="true"]')) continue;
      const role = element.getAttribute('role') || (element.tagName === 'BUTTON' ? 'button' : 'link');
      if (!['link', 'button'].includes(role)) continue;
      // These are lookup hints, not an implementation of accessible-name computation.
      // Retain fallbacks: an IDREF can name an image through alt, for example.
      // Only the public role engine decides which hints are actual names below.
      const labels = (element.getAttribute('aria-labelledby') || '').split(/\s+/)
        .filter(Boolean).map(id => document.getElementById(id)).filter(Boolean);
      const hints = new Set([labels.map(label => label.textContent).join(' '),
        element.getAttribute('aria-label'), element.textContent].map(clean).filter(Boolean));
      const scope = element.parentElement?.closest(scopes) || null;
      const names = byScope.get(scope) || new Map();
      byScope.set(scope, names);
      for (const name of hints) {
        const roles = names.get(name) || new Set();
        names.set(name, roles);
        roles.add(role);
        const key = JSON.stringify([role, name]);
        const where = places.get(key) || [];
        places.set(key, where);
        where.push(element);
      }
    }
    const sameScopeCandidates = new Set();
    byScope.forEach(names => names.forEach((roles, name) => { if (roles.size > 1) sameScopeCandidates.add(name); }));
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
    const headerCandidates = [];
    places.forEach((where, key) => {
      const body = where.filter(el => !el.closest(chrome));
      if (!body.length || body.length === where.length) return;
      headerCandidates.push(JSON.parse(key));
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
    return {found, headerCandidates, sameScopeCandidates: [...sameScopeCandidates]};
  }, {scopes: SCOPES, declaredAreas, fragments, recordRegions});
  const local = await Promise.all(sample.sameScopeCandidates.map(async name => {
    try {
      // Resolve both roles and intersect their nearest owners in one locator
      // query, so an earlier link observation cannot outlive its role/name.
      const links = page.getByRole('link', {name, exact:true}).locator(NEAREST_SCOPE);
      const buttons = page.getByRole('button', {name, exact:true}).locator(NEAREST_SCOPE);
      return await links.and(buttons).count() ? name : null;
    } catch { return null; } // Missing role evidence is not a positive finding.
  }));
  const confirmed = await Promise.all(sample.headerCandidates.map(async ([role, name]) => {
    const collision = await page.getByRole(role, {name, exact:true}).evaluateAll((matches, declaredAreas) => {
      const chrome = 'header,[role=banner],nav,[role=navigation]';
      const body = matches.filter(el => !el.closest(chrome));
      if (!body.length || body.length === matches.length) return false;
      if (matches.length === 2 && declaredAreas.length) {
        const clean = text => (text || '').trim().replace(/\s+/g, ' ');
        const declared = new Set(declaredAreas.map(pair => JSON.stringify(pair)));
        const areas = new Map();
        for (const area of document.querySelectorAll('[aria-label],[aria-labelledby]')) {
          const role = area.getAttribute('role') || ({SECTION:'region', FORM:'form', DIALOG:'dialog', NAV:'navigation'})[area.tagName];
          const ids = area.getAttribute('aria-labelledby');
          const label = clean(ids ? ids.split(/\s+/).map(id => document.getElementById(id)?.textContent).join(' ')
            : area.getAttribute('aria-label'));
          const key = JSON.stringify([role, label]);
          if (declared.has(key) && area.getClientRects().length)
            areas.set(key, areas.has(key) ? null : area);
        }
        const other = matches.find(el => el !== body[0]);
        if ([...areas.values()].some(area => area?.contains(body[0]) && !area.contains(other))) return false;
      }
      return true;
    }, declaredAreas).catch(() => false); // An unavailable confirmation must not discard other observations.
    return collision ? name + ' (header and page)' : null;
  }));
  return [...new Set([...local.filter(Boolean), ...sample.found, ...confirmed.filter(Boolean)])];
}

module.exports = {sharedNames};
