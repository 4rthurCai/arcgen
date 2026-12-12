// Inspect rendered controls at action boundaries as well as on the final page.
const SCOPE_TAGS = ['section','nav','header','footer','main','aside','form','article','li','tr'];
const SCOPE_ROLES = ['region','dialog','navigation','banner','row','listitem'];
const SCOPES = [...SCOPE_TAGS, ...SCOPE_ROLES.map(role => `[role=${role}]`)].join(',');
// A body sentinel lets otherwise unscoped controls share their document scope.
const NEAREST_SCOPE = 'xpath=ancestor::*[' + [...SCOPE_TAGS, 'body'].map(tag => `self::${tag}`)
  .concat(SCOPE_ROLES.map(role => `@role="${role}"`)).join(' or ') + '][1]';
const RECORD_ITEMS = '[role=row][aria-label],[role=listitem][aria-label],[role=article][aria-label],article[aria-label],' +
  'tr[aria-label],li[aria-label]';
const NAMED_SCOPES = RECORD_ITEMS + ',[role=region][aria-label],section[aria-label],[role=dialog][aria-label]';
const REPEATED_AREAS = '[role=region][aria-label],section[aria-label],[role=status][aria-label]';

async function sharedNames(page, {areas: declaredAreas = [], fragments = [], recordRegions = [], pathGaps, rowLinks} = {}, opening) {
  const sample = await page.evaluate(({scopes, items, named, repeatedAreas, declaredAreas, recordRegions, inspectPaths, inspectRows, titles}) => {
    const clean = text => (text || '').trim().replace(/\s+/g, ' ');
    function nameHints(element, includeText = false) {
      const labels = (element.getAttribute('aria-labelledby') || '').split(/\s+/)
        .filter(Boolean).map(id => document.getElementById(id)).filter(Boolean);
      return new Set([labels.map(label => label.textContent).join(' '), element.getAttribute('aria-label'),
        ...(includeText ? [element.textContent] : [])].map(clean).filter(Boolean));
    }
    const byScope = new Map();
    const found = [];
    // Collect hints for same-scope and header/page actions. Neither becomes a
    // finding until the public role engine confirms the actual roles and names.
    const chrome = 'header,[role=banner],nav,[role=navigation]';
    const places = new Map();
    const gaps = [];
    // Compare only sibling rows on this page. Keep the text and href in the
    // document, reporting just the positions of the first differing pair.
    const lists = new Map(), pair = [];
    function compareRow(element, position) {
      const row = element.closest('li,tr,[role=listitem],[role=row]');
      if (!row?.parentElement || row.matches('[aria-label],[aria-labelledby]') ||
          row.querySelectorAll('a[href]').length !== 1 || element.matches('[aria-label],[aria-labelledby]')) return;
      const text = clean(row.innerText), title = clean(element.innerText);
      if (!text || !title || text.length > 320) return;
      const owner = row.parentElement;
      if (!lists.has(owner)) lists.set(owner, new Map());
      const key = JSON.stringify([text, title]);
      const previous = lists.get(owner).get(key);
      if (!previous) lists.get(owner).set(key, {href:element.href, position});
      else if (previous.href !== element.href) pair.push(previous.position, position);
    }
    let anchor = 0;
    for (const element of document.querySelectorAll('a[href],button,[role=link],[role=button]')) {
      // Browse can observe incomplete destinations during this same scan. Keep
      // only one-based DOM positions and never fetch an observed link.
      const link = (inspectPaths || inspectRows) && element.matches('a[href]');
      if (link) anchor++;
      if (!element.getClientRects().length || getComputedStyle(element).visibility !== 'visible'
          || element.closest('[aria-hidden="true"]')) continue;
      const role = element.getAttribute('role') || (element.tagName === 'BUTTON' ? 'button' : 'link');
      if (!['link', 'button'].includes(role)) continue;
      if (link && role === 'link' && element instanceof HTMLAnchorElement &&
          !element.hasAttribute('download') && /^https?:$/.test(element.protocol) &&
          element.origin === location.origin && !element.closest('[inert]')) {
        if (inspectPaths && gaps.length < 3 && /[^/]\/\/+[^/]/.test(element.pathname)) gaps.push(anchor);
        if (inspectRows && !pair.length && anchor <= 160) compareRow(element, anchor);
      }
      // These are lookup hints, not an implementation of accessible-name computation.
      // Retain fallbacks: an IDREF can name an image through alt, for example.
      // Only the public role engine decides which hints are actual names below.
      const hints = nameHints(element, true);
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
    const containersOf = new Map();
    const areaCandidates = new Map();
    for (const element of document.querySelectorAll(repeatedAreas)) {
      if (!element.getClientRects().length) continue;
      const owner = element.parentElement ? element.parentElement.closest(named) : null;
      const names = containersOf.get(owner) || new Set();
      containersOf.set(owner, names);
      for (const name of nameHints(element)) {
        const pair = [element.getAttribute('role') || 'region', name];
        const key = JSON.stringify(pair);
        if (names.has(key)) areaCandidates.set(key, pair);
        names.add(key);
      }
    }
    const nested = [];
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
        nested.push(`${name} (in ${clean(area.getAttribute('aria-label'))} and a named part of it)`);
      }
    }
    // Reuse this instant's visible control hints. No extra wait or DOM scan.
    const hints = titles?.map(title => Math.min(2, places.get(JSON.stringify(['link', title]))?.length || 0));
    return {gaps, pair, hints, found, nested, headerCandidates, sameScopeCandidates: [...sameScopeCandidates], areaCandidates:[...areaCandidates.values()]};
  }, {scopes:SCOPES, items:RECORD_ITEMS, named:NAMED_SCOPES, repeatedAreas:REPEATED_AREAS,
    declaredAreas, recordRegions, inspectPaths:Array.isArray(pathGaps), inspectRows:Array.isArray(rowLinks),
    titles:opening?.titles});
  if (opening && sample.hints) opening.record(sample.hints);
  if (Array.isArray(pathGaps)) pathGaps.push(...sample.gaps);
  if (Array.isArray(rowLinks)) rowLinks.push(...sample.pair);
  const local = await Promise.all(sample.sameScopeCandidates.map(async name => {
    try {
      // Resolve both roles and intersect their nearest owners in one locator
      // query, so an earlier link observation cannot outlive its role/name.
      const links = page.getByRole('link', {name, exact:true}).locator(NEAREST_SCOPE);
      const buttons = page.getByRole('button', {name, exact:true}).locator(NEAREST_SCOPE);
      return await links.and(buttons).count() ? name : null;
    } catch { return null; } // Missing role evidence is not a positive finding.
  }));
  const areas = await Promise.all(sample.areaCandidates.map(async ([role, name]) => {
    const collision = await page.getByRole(role, {name, exact:true}).evaluateAll((matches, {role, name, named, repeatedAreas, fragments}) => {
      const clean = text => (text || '').trim().replace(/\s+/g, ' ');
      function matchingFragment(el) {
        const controls = 'a,button,input,select,textarea,[tabindex],[contenteditable],[onclick]';
        if (!fragments.length || el.matches(controls) || el.querySelector(controls + ',[role]')) return false;
        const text = clean(el.innerText);
        // The role engine has established this effective name; an overridden
        // aria-label cannot authorize a source-fragment exception.
        return text && fragments.some(([prefix, suffix, insensitive]) => {
          if (!name.startsWith(prefix) || !name.endsWith(suffix)) return false;
          const value = name.slice(prefix.length, name.length - suffix.length);
          return insensitive ? value.toLowerCase() === text.toLowerCase() : value === text;
        });
      }
      const owners = new Map();
      for (const element of matches) {
        if (!element.matches(repeatedAreas)) continue;
        const owner = element.parentElement?.closest(named) || null;
        const prior = owners.get(owner);
        if (prior && !(owner && role === 'region' && matchingFragment(prior) && matchingFragment(element))) return true;
        owners.set(owner, element);
      }
      return false;
    }, {role, name, named:NAMED_SCOPES, repeatedAreas:REPEATED_AREAS, fragments}).catch(() => false);
    return collision ? name + ' (twice in one container)' : null;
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
  return [...new Set([...local.filter(Boolean), ...sample.found, ...areas.filter(Boolean), ...sample.nested, ...confirmed.filter(Boolean)])];
}

module.exports = {sharedNames};
