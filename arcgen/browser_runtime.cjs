// Compiler-owned observations, not generated assertions. Read the original role/name bindings.
const fs = require('node:fs');
const {chromium} = require('@playwright/test');
const {fixtures} = require('./browser_fixtures.cjs');
const input = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const expand = (text, name) => text.replace(/\{[^}]+\}/g, name);
const secret = (input.spec.seed || []).find(s => s.table === input.spec.auth?.userTable)?.rows?.[0]?.[input.spec.auth?.passwordColumn];
const clean = text => secret ? String(text).split(secret).join('[seed password]') : String(text);
const settle = async page => {
  // load-state networkidle can already be satisfied after a click. Track the new API activity too.
  const deadline = Date.now() + 3000; let quiet = Date.now();
  while (Date.now() < deadline) {
    if (page.arcPending?.size) quiet = Date.now();
    else if (Date.now() - quiet >= 200) break;
    await page.waitForTimeout(50);
  }
};

async function lookup(page, probe, name, itemName) {
  let root = page, scoped = false;
  if (probe.region) root = root.getByRole('region', {name: probe.region, exact: true});
  if (itemName && probe.item_region && probe.role !== 'region') {
    root = root.getByRole('region', {name: expand(probe.item_region, itemName), exact: true});
    scoped = true;
    if (await root.count() === 1) await root.hover({timeout: 600}).catch(() => {});
  }
  let locator = root.getByRole(probe.role, {name, exact: true});
  let method = 'role';
  if (await locator.count() === 0 && probe.alternative_link && probe.role === 'button') {
    locator = root.getByRole('link', {name, exact: true}); method = 'allowed equivalent link';
  }
  // HTML password inputs have no implicit textbox role; source annotations often use textbox.
  if (await locator.count() === 0 && probe.role === 'textbox') {
    const label = root.getByLabel(name, {exact: true});
    if (await label.count() === 1 && await label.getAttribute('type') === 'password') {
      locator = label; method = 'password label';
    }
  }
  const count = await locator.count();
  let visible = 0, layoutCount = 0;
  for (let i = 0; i < count; i++) {
    if (await locator.nth(i).isVisible()) {
      visible++;
      if (await locator.nth(i).evaluate(el => !el.closest('main,[role="main"]') && !!el.closest(
        'header,nav,footer,[role="banner"],[role="navigation"],[role="contentinfo"]'))) layoutCount++;
    }
  }
  const status = count > 1 ? 'ambiguous' : visible === 1 ? (probe.layout && !layoutCount ? 'misplaced' : 'present') : 'missing';
  return {status, count, visible, method, layout_count: layoutCount, outside_layout: visible - layoutCount, item_scoped: scoped};
}

async function run() {
  const data = fixtures(input), browser = await chromium.launch({headless: true});
  const anonymous = await browser.newContext({baseURL: input.url});
  const signed = await browser.newContext({baseURL: input.url});
  const auth = await data.authenticate(signed).catch(error => ({ok: false, reason: clean(error.message)}));
  const contexts = [['anonymous', anonymous], ...(auth.ok ? [['authenticated', signed]] : [])];
  const records = [], routes = [], observations = [], problems = {}, evidenceCounts = {}, mergedNames = new Set();
  // A seeded display name in the shell must be the exact text of one element (tests use exact getByText).
  const account = (input.spec.seed || []).find(s => s.table === input.spec.auth?.userTable)?.rows?.[0] || {};
  const displayNames = [...new Set(Object.entries(account).filter(([key, value]) =>
    /^(?:name|nickname|display_?name|full_?name)$/i.test(key) && typeof value === 'string' && value.trim()
    && value !== account[input.spec.auth?.loginField]).map(([, value]) => value.trim()))];
  const add = (owner, message) => { if (owner) (problems[owner] ||= []).push(clean(message)); };
  try {
    if (input.spec.auth && !auth.ok && auth.owner) add(auth.owner,
      `Browser seed-account login failed: ${auth.reason}. Verify your login API and compiler-owned /api/session.`);
    // Create only simple missing route fixtures through public application APIs, never SQL inserts.
    for (const page of input.pages) {
      for (const probe of page.probes) {
        if (probe.item_region && probe.table) await data.create(probe.table, auth.ok ? signed : anonymous);
      }
      for (let attempt = 0; attempt < 3; attempt++) {
        const target = data.resolve(page.route);
        if (!target.missing || !await data.create(target.missing, auth.ok ? signed : anonymous)) break;
      }
    }
    for (const definition of input.pages) {
      const target = data.resolve(definition.route);
      if (target.skip) { routes.push({page: definition.component, route: definition.route, skipped: target.skip}); continue; }
      const pageRecords = new Map(), pageEvidence = [], failures = {};
      for (const [state, context] of contexts) {
        const page = await context.newPage(), consoleErrors = [], apiErrors = [], pending = [];
        page.arcPending = new Set();
        page.on('request', r => { if (new URL(r.url()).pathname.startsWith('/api/')) page.arcPending.add(r); });
        page.on('requestfinished', r => page.arcPending.delete(r));
        page.on('requestfailed', r => page.arcPending.delete(r));
        page.on('console', m => { if (m.type() === 'error') consoleErrors.push(clean(m.text()).slice(0, 600)); });
        page.on('pageerror', e => consoleErrors.push(clean(e.message).slice(0, 600)));
        page.on('requestfailed', r => { if (new URL(r.url()).pathname.startsWith('/api/'))
          apiErrors.push({path: new URL(r.url()).pathname, error: r.failure()?.errorText}); });
        page.on('response', response => {
          const url = new URL(response.url());
          if (url.pathname.startsWith('/api/') && response.status() >= 400) pending.push((async () => {
            apiErrors.push({path: url.pathname, status: response.status(), body: clean(await response.text().catch(() => '')).slice(0, 700)});
          })());
        });
        page.on('dialog', dialog => dialog.dismiss());
        let navigationError;
        try { await page.goto(target.url, {waitUntil: 'domcontentloaded', timeout: 10000}); await settle(page); }
        catch (error) { navigationError = clean(error.message).slice(0, 600); }
        const view = {page: definition.component, route: target.url, state, url: page.url(), console: consoleErrors,
          api_errors: apiErrors, navigation_error: navigationError};
        view.snapshot = clean(await page.locator('body').ariaSnapshot({timeout: 1500}).catch(() => '')).slice(0, 5000);
        if (state === 'authenticated') for (const shown of displayNames) {
          const shell = page.locator('header, nav, [role="banner"], [role="navigation"]');
          if (await shell.getByText(shown).count().catch(() => 0)
              && !await page.getByText(shown, {exact: true}).count().catch(() => 0)) mergedNames.add(shown);
        }
        const unresolved = [];
        async function observe(probe, name, itemName, phase='initial') {
          const key = `${probe.id}\n${name}\n${itemName || ''}`;
          if (!pageRecords.has(key)) pageRecords.set(key, {id: probe.id, name, role: probe.role,
            owner: probe.owner, item: itemName, page: definition.component, route: target.url, states: []});
          const row = pageRecords.get(key);
          const result = await lookup(page, probe, name, itemName);
          // Dynamic rows not displayed in this filtered view are coverage gaps, not missing controls.
          if (itemName && result.status === 'missing' && await page.getByText(itemName, {exact: false}).count() === 0)
            result.status = 'not_displayed';
          row.states.push({state, phase, ...result});
          if (phase === 'initial' && result.status === 'missing') unresolved.push({probe, name, itemName, row});
        }
        for (const probe of definition.probes) {
          const published = Object.values(target.selected).some(r => r.is_draft === 0 || r.status === 'published');
          if (published && probe.draft_only && !probe.layout) {
            pageRecords.set(`${probe.id}\nskipped`, {id: probe.id, name: probe.name, role: probe.role,
              owner: probe.owner, page: definition.component, route: target.url, states: [],
              skip: 'draft-specific obligation; selected fixture is published'});
            continue;
          }
          if (probe.name.includes('{') || probe.item_region && probe.role !== 'region') {
            const resolved = data.names(probe, target.selected);
            if (resolved.skip) {
              const key = `${probe.id}\nskipped`;
              pageRecords.set(key, {id: probe.id, name: probe.name, role: probe.role, owner: probe.owner,
                page: definition.component, route: target.url, states: [], skip: resolved.skip});
            } else for (const name of resolved.names) await observe(probe, expand(probe.name, name), name);
          } else await observe(probe, probe.name);
        }
        // Exercise declared non-destructive UI affordances only, to reveal menus/dialogs/toggle variants.
        // Never click arbitrary Save/Delete buttons or change the compiler's bindings to make a check pass.
        const openers = page.locator('button[aria-haspopup="menu"],button[aria-haspopup="dialog"],button[aria-pressed="false"]');
        const count = Math.min(await openers.count(), 4);
        for (let i = 0; i < count && unresolved.length; i++) {
          await page.goto(target.url, {waitUntil: 'domcontentloaded', timeout: 10000}); await settle(page);
          const opener = openers.nth(i);
          if (await opener.count() === 0) continue;
          const label = (await opener.getAttribute('aria-label') || await opener.innerText()).slice(0, 120);
          const pressed = await opener.getAttribute('aria-pressed');
          await opener.click({timeout: 1000}).catch(() => {}); await settle(page);
          if (new URL(page.url()).pathname === new URL(target.url, input.url).pathname) {
            for (const item of unresolved) await observe(item.probe, item.name, item.itemName, `after ${label}`);
          }
          if (pressed === 'false' && await page.locator('button[aria-pressed="true"]').count() === 1) {
            await page.locator('button[aria-pressed="true"]').click({timeout: 1000}).catch(() => {}); await settle(page);
          }
        }
        await Promise.allSettled(pending);
        view.console = [...new Set(consoleErrors)].slice(0, 12); view.api_errors = apiErrors.slice(0, 15);
        pageEvidence.push(view); observations.push(view); await page.close();
      }
      for (const row of pageRecords.values()) {
        const bad = row.states.find(s => ['ambiguous','misplaced'].includes(s.status));
        if (row.skip) row.status = 'unverified';
        else if (bad) row.status = bad.status;
        else if (row.states.some(s => s.status === 'present')) row.status = 'present';
        else if (row.states.every(s => s.status === 'not_displayed') || input.spec.auth && !auth.ok) row.status = 'unverified';
        else if (['status','alert','menuitem','dialog'].includes(row.role)) {
          row.status = 'unverified'; row.skip = 'requires an interaction not reached by the bounded probe';
        } else row.status = 'missing';
        records.push(row);
        const layoutOwner = input.spec.modules.find(m => m.layout)?.id;
        row.repair_owner = bad?.status === 'ambiguous' && row.owner === layoutOwner
          && bad.layout_count === 1 && bad.outside_layout > 0 ? definition.owner : row.owner;
        if (['missing','ambiguous','misplaced'].includes(row.status)) (failures[row.repair_owner] ||= []).push(
          `${row.status}: ${JSON.stringify(row.name)} role=${row.role}${row.item ? ` inside item ${JSON.stringify(row.item)}` : ''}; ${JSON.stringify(row.states)}`);
      }
      for (const [owner, issues] of Object.entries(failures)) {
        const withEvidence = (evidenceCounts[owner] || 0) < 2;
        evidenceCounts[owner] = (evidenceCounts[owner] || 0) + 1;
        add(owner, `${definition.component} ${target.url}:\n${issues.join('\n')}\n` +
          'Fix controls in your own source. If Layout already has the control, remove the duplicate from your page source. Never mutate another module DOM with querySelector/MutationObserver/CSS to hide it, add dummy controls, or show conditional results permanently.\n' +
          (withEvidence ? pageEvidence.map(v => `${v.state} ${v.url}\nARIA:\n${v.snapshot}\nConsole: ${JSON.stringify(v.console)}\nAPI: ${JSON.stringify(v.api_errors)}`).join('\n') : 'Same checker; other page evidence is in the browser report.'));
      }
      for (const view of pageEvidence) {
        if (view.navigation_error || view.console.some(e => !e.includes('Failed to load resource'))) add(definition.owner,
          `Browser exception on ${view.route} (${view.state}): ${view.navigation_error || view.console.join('\n')}\nARIA:\n${view.snapshot}\nAPI: ${JSON.stringify(view.api_errors)}`);
      }
      routes.push({page: definition.component, route: target.url, states: contexts.map(c => c[0])});
    }
    const shellOwner = input.spec.modules.find(m => m.layout)?.id;
    for (const shown of mergedNames) add(shellOwner, `The signed-in user's name ${JSON.stringify(shown)} appears in the ` +
      'header/navigation only merged with other text (an initial, icon glyph or label in the same element), so exact ' +
      'text matching cannot find it. Render it as the whole text of its own element, e.g. <span>{user.name}</span>, ' +
      'and move initials/icons into sibling elements.');
    return {counts: {checks: records.length, ...Object.fromEntries(['present','missing','ambiguous','misplaced','unverified']
      .map(status => [status, records.filter(r => r.status === status).length])),
      routes: routes.filter(r => !r.skipped).length, skipped_routes: routes.filter(r => r.skipped).length},
      auth, fixtures: data.notes, merged_names: [...mergedNames], records, routes, observations, problems};
  } finally { data.close(); await browser.close(); }
}
run().then(result => fs.writeFileSync(input.result, JSON.stringify(result, null, 2))).catch(error => {
  console.error(clean(error.stack)); process.exitCode = 1;
});
