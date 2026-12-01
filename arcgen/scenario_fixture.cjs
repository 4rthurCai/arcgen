const {test, expect} = require('@playwright/test');

function named(container, [role, name]) {
  return container.getByRole(role, {name, exact: true});
}

function textToken(value) {
  const escaped = value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  return new RegExp('(?<![\\p{L}\\p{N}_])' + escaped + '(?![\\p{L}\\p{N}_])', 'u');
}

// Compare one identity per record. The source decides the collection, record boundary and identity field.
async function checkRecordSet(collection, expected, read, message, ordered = false) {
  if (expected.length) await expect(collection).toBeVisible();
  else await expect(collection).toHaveCount(1); // An empty list can have zero height.
  let observed = [];
  const compare = records => ordered ? records : records.sort();
  await expect.poll(async () => {
    observed = await read(collection);
    return compare(observed.map(record => record.ids));
  }, {message}).toEqual(compare(expected.map(id => [id]))).catch(error => {
    const sample = observed.slice(0, 8).map(record => record.text.map(value => value.slice(0, 120)));
    throw new Error(error.message + '\nObserved records: ' + JSON.stringify(sample).slice(0, 1600));
  });
}

async function expectRecordSet(collection, recordsIn, identityIn, expected, {ordered = false} = {}) {
  const normalize = value => String(value).trim().replace(/\s+/g, ' ');
  return checkRecordSet(collection, expected.map(normalize), async scope => {
    const records = await recordsIn(scope).filter({visible: true}).all();
    return Promise.all(records.map(async record => {
      const text = await identityIn(record).filter({visible: true}).allInnerTexts();
      return {ids: text.map(normalize), text};
    }));
  }, ordered ? 'Expected visible record identities in source order'
    : 'Expected one visible identity per record in the source collection', ordered);
}

function tableWithColumns(page, columns) {
  let table = page.getByRole('table').or(page.getByRole('grid'));
  for (const name of columns) table = table.filter({has: named(page, ['columnheader', name])});
  return table;
}

async function checkResultRows(page, {columns, rowIds}) {
  const table = tableWithColumns(page, columns);
  const ids = rowIds.map(id => [id, textToken(id)]);
  return checkRecordSet(table, rowIds, async scope => {
    const observed = [];
    for (const row of await scope.getByRole('row').all()) {
      const cells = row.getByRole('cell').or(row.getByRole('gridcell')).or(row.getByRole('rowheader'));
      const values = await cells.evaluateAll(nodes => nodes.filter(n => !n.closest('thead,tfoot')).map(n => ({
        raw: n.textContent, visible: n.innerText, span: Number(n.getAttribute('aria-colspan') || n.getAttribute('colspan') || 1)
      })));
      if (!values.length) continue;
      const matches = ids.filter(([, pattern]) => values.some(cell => pattern.test(cell.raw) && pattern.test(cell.visible)));
      // A full-width group label or detail line can accompany the records. An ordinary unidentified row counts.
      if (!matches.length && values.length === 1 && values[0].span >= columns.length) continue;
      observed.push({ids: matches.map(([id]) => id).sort(), text: values.map(cell => cell.raw)});
    }
    return observed;
  }, 'Expected each result ID as a separate token in the visible cell text and DOM text of its own row');
}

async function checkOutcome(page, check) {
  if (check.rowIds) return checkResultRows(page, check);
  if (check.remainingRowText) {
    const identity = page.getByRole('row').getByText(check.remainingRowText, {exact: true}).filter({visible: true});
    await expect(identity.first(), 'Expected independently identifiable text in a remaining row: ' + check.remainingRowText).toBeVisible();
    return;
  }
  if (check.rowId) {
    const table = tableWithColumns(page, check.columns);
    const row = table.getByRole('row').filter({has: page.getByText(textToken(check.rowId))});
    await expect(row, 'Expected ' + check.value + ' in row ' + check.rowId).toContainText(textToken(check.value), {useInnerText: true});
    return;
  }
  if (check.visibleOrder) {
    const scope = named(page, check.scope);
    const records = scope.getByRole(check.recordRole);
    const ids = check.visibleOrder;
    const message = 'Expected visible ' + check.recordRole + ' records in ' + check.scope[1] + ' in order ' + JSON.stringify(ids);
    await expect(scope).toBeVisible();
    await expect(records, message).toHaveCount(ids.length);
    for (const [index, id] of ids.entries()) {
      await expect(records.nth(index), message).toContainText(textToken(id), {useInnerText: true});
    }
    return;
  }
  if (check.orderedIds) {
    const scope = named(page, check.scope);
    await expect(scope).toBeVisible();
    const [prefix, suffix] = check.nameParts;
    const names = check.orderedIds.map(id => prefix + id + suffix);
    // Count unexpected identities too. A table header can share the role without the record-name template.
    const pattern = '^' + check.nameParts.map(part => part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('.+') + '$';
    const records = scope.getByRole(check.recordRole, {name: new RegExp(pattern, 'u')});
    await expect(records, 'Expected records ' + JSON.stringify(names) + ' in ' + check.scope[1]).toHaveCount(names.length);
    for (const [position, name] of names.entries()) {
      await expect(records.nth(position), 'Expected record ' + (position + 1) + ' of '
        + JSON.stringify(names) + ' in ' + check.scope[1]).toHaveAccessibleName(name);
    }
    return;
  }
  if (check.scope) {
    const parent = named(page, check.scope);
    await expect(parent).toBeVisible();
    if (check.recordName) {
      const options = {name: check.recordName, exact: true};
      const target = check.recordRoles.map(role => parent.getByRole(role, options)).reduce((all, item) => all.or(item));
      await expect(target, 'Expected record ' + check.recordName + ' in ' + check.scope[1]).toBeVisible();
    } else if (check.displayed) {
      const [role, name] = check.child;
      const control = parent.getByRole(role, {name: textToken(name)});
      await expect(control).toBeVisible();
      await expect(control).toContainText(textToken(check.displayed), {useInnerText: true});
    } else if (check.child) await expect(named(parent, check.child)).toBeVisible();
    else await expect(parent).toContainText(check.text);
    return;
  }
  // Replay only a repeatable selector specified by the source, on the same field after selection.
  const input = named(page, ['textbox', check.field]);
  const label = check.heading ? named(page, ['heading', check.label])
    : page.getByText(check.label, {exact: true}).filter({visible: true}).first();
  const choice = named(page, check.choice);
  for (const query of check.queries) {
    await test.step('Select suggestion for ' + JSON.stringify(query), async () => {
      await input.fill(query);
      await expect(label).toBeVisible();
      await expect(choice).toHaveCount(1);
      await choice.click();
      await expect(input).toHaveValue(check.selected);
    });
  }
}

function activates(action, key) {
  return ['click', 'dblclick', 'tap'].includes(action) || (action === 'press' && ['Enter', 'Space', ' '].includes(key));
}

function scopeEvidence(check) {
  return 'Source action: activate ' + (check.entry || check.control.join(' ')) + ' inside ' + check.actionScope
    + (check.scopeName ? ' "' + check.scopeName + '"' : '');
}

async function detachedHeaderCommand(page, ancestors, check) {
  const escape = text => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const pattern = new RegExp('^' + escape(check.prefix) + '(.+)' + escape(check.suffix) + '$');
  const command = ancestors.and(page.getByRole(check.role, {name: pattern}));
  if (await command.count() !== 1) return;
  // For complex computed names the browser role match alone cannot identify the header value.
  const data = await command.evaluate(el => {
    if (el.hasAttribute('aria-labelledby') || el.closest('table,[role=table],[role=grid],dialog,[role=dialog],[role=alertdialog]'))
      return null;
    const ids = [];
    for (let parent = el; parent; parent = parent.parentElement) if (parent.id) ids.push(parent.id);
    return {name: (el.getAttribute('aria-label') || el.textContent || '').trim().replace(/\s+/g, ' '), ids};
  });
  const match = data && pattern.exec(data.name);
  if (!match) return;
  const owner = named(page, check.headerOwner).filter({visible: true});
  if (await owner.count() !== 1 || await named(owner, [check.role, data.name]).count()) return;
  const hasHeader = await owner.evaluate((el, {value, ids, kind, columns}) => {
    if (ids.length && [el, ...el.querySelectorAll('[aria-owns]')].some(node =>
      (node.getAttribute('aria-owns') || '').split(/\s+/).some(id => ids.includes(id)))) return false;
    const matches = cell => cell.getClientRects().length && cell.innerText?.trim().replace(/\s+/g, ' ') === value;
    const header = kind === 'row' ? 'th[scope=row],[role=rowheader]' : kind === 'column'
      ? 'th:not([scope=row]),[role=columnheader]' : 'th,[role=columnheader],[role=rowheader]';
    if ([...el.querySelectorAll(header)].some(matches)) return true;
    // Some grids render the source's column headings in ordinary data cells.
    if (!columns?.includes(value)) return false;
    for (const row of el.querySelectorAll('tr,[role=row]')) {
      const cells = [...row.querySelectorAll('td,[role=gridcell],[role=cell]')]
        .filter(cell => cell.getClientRects().length).map(cell => cell.innerText?.trim());
      const start = cells.indexOf(columns[0]);
      if (start >= 0 && columns.every((column, i) => cells[start + i] === column)) return true;
    }
    return false;
  }, {value: match[1], ids: data.ids, kind:check.headerKind, columns:check.columnNames});
  if (hasHeader) return 'The source places ' + JSON.stringify(data.name) + ' on its header. The visible '
    + check.headerOwner.join(' ') + ' contains ' + JSON.stringify(match[1]) + ' but has no such '
    + check.role + '. The activated command was outside it.';
}

async function watchLandmarkActions(page, checks, use, verified, beforeAction) {
  const previous = page[beforeAction];
  page[beforeAction] = async (locator, action, key) => {
    const after = await previous(locator, action, key);
    if (action === 'fill') {
      for (const check of checks.filter(c => c.searchOwner && c.query === key)) {
        const fields = area => named(area, ['searchbox', check.field]).or(named(area, ['textbox', check.field]))
          .filter({visible:true});
        const top = fields(page.getByRole('banner'));
        const local = fields(page.getByRole('main'));
        const found = await Promise.all([locator.and(top).count(), local.count(), local.and(top).count()])
          .catch(() => []);
        if (found[0] === 1 && found[1] === 1 && found[2] === 0) {
          return () => {
            after?.();
            const note = 'Filled the site-wide ' + JSON.stringify(check.field) + ' field while a distinct field '
              + 'with that name was visible in the main content. Check the path to the ' + check.searchOwner
              + ' search before changing the app.';
            const annotations = test.info().annotations;
            if (!annotations.some(a => a.type === 'source-path' && a.description === note))
              annotations.push({type:'source-path', description:note});
          };
        }
      }
    }
    if (!activates(action, key) || key?.trial || !checks.some(c => c.actionScope || c.headerOwner)) return after;
    await locator.first().waitFor({state: 'attached'});
    const ancestors = locator.locator('xpath=ancestor-or-self::*');
    const matches = [];
    let misplaced;
    for (const check of checks) {
      if (check.searchOwner) continue;
      if (check.headerOwner) {
        misplaced ||= await detachedHeaderCommand(page, ancestors, check);
        continue;
      }
      const owner = check.scopeName ? named(page, [check.actionScope, check.scopeName]) : page.getByRole(check.actionScope);
      const scoped = check.entry
        ? ['button', 'link', 'menuitem', 'menuitemcheckbox', 'menuitemradio'].map(role => named(owner, [role, check.entry]))
            .reduce((all, item) => all.or(item))
        : named(owner, check.control);
      if (await ancestors.and(scoped).count()) matches.push(scopeEvidence(check));
    }
    return () => {
      after?.();
      if (misplaced) throw new Error(misplaced);
      for (const label of matches) verified.add(label);
    };
  };
  try { await use(); } finally { page[beforeAction] = previous; }
}

async function watchFeedback(page, checks, use, verified, beforeAction) {
  const states = checks.map(check => {
    // A partial string passed to getByText ignores case. Preserve the spelling while allowing surrounding text.
    const literal = check.message.replace(/[.*+?^$\\{}()|[\]]/g, '\\$&').replace(/\s+/g, '\\s+');
    const text = check.exact ? check.message : new RegExp(literal);
    return {
      target: page.getByText(text, {exact: check.exact}).filter({visible: true}).first(),
      exactText: !check.allowRepeatedText && page.getByText(check.message, {exact: true}),
      duplicates: 0,
      trigger: check.after && named(page, check.after),
      key: 'Visible feedback ' + check.message,
      generation: 0,
      active: false,
    };
  });
  const sampleState = async state => {
    if (!state.active) return;
    const generation = state.generation;
    const count = state.exactText ? await state.exactText.count() : 0;
    const ambiguous = count > 1 && await state.exactText.filter({visible: true}).count() > 0;
    const visible = !ambiguous && await state.target.isVisible();
    if (state.generation !== generation) return;
    if (ambiguous) {
      state.duplicates = count;
      verified.delete(state.key);
    } else if (!state.duplicates && visible) verified.add(state.key);
  };
  const observe = state => {
    state.active = true;
    const generation = state.generation;
    // A Playwright visibility wait follows the page across navigation and ends with the test context.
    void state.target.waitFor({state: 'visible', timeout: 0}).then(() => {
      if (state.generation === generation) return sampleState(state);
    }).catch(() => {}); // A page can close while the background observer is running.
  };
  for (const state of states) if (!state.trigger) observe(state);
  const sample = async () => {
    if (!page.isClosed()) await Promise.all(states.map(sampleState));
  };
  // A reload or click can remove a short-lived message before the poller's next tick.
  const previous = page[beforeAction];
  page[beforeAction] = async (locator, action, key) => {
    await sample();
    await previous();
    const armed = [];
    if (activates(action, key) && states.some(state => state.trigger)) {
      // Native locator actions wait for a target that is still rendering. A click on a child also activates the button.
      await locator.first().waitFor({state: 'attached'});
      const ancestors = locator.locator('xpath=ancestor-or-self::*');
      for (const state of states) {
        if (!state.trigger || !await ancestors.and(state.trigger).count()) continue;
        state.generation++;
        state.active = false;
        state.duplicates = 0;
        verified.delete(state.key);
        // An error already on the page cannot prove that this submission produced it.
        if (!await state.target.isVisible()) armed.push(state);
      }
    }
    return () => armed.forEach(observe);
  };
  const methods = ['goto', 'reload', 'goBack', 'goForward'];
  const originals = new Map(methods.map(method => [method, page[method]]));
  for (const [method, original] of originals) {
    page[method] = async function (...args) { await sample(); return original.apply(this, args); };
  }
  try {
    await use();
    await sample();
    return states.find(state => state.duplicates);
  }
  finally {
    page[beforeAction] = previous;
    for (const [method, original] of originals) page[method] = original;
  }
}

async function verifyOutcomes(page, checks, use, info, verified, beforeAction) {
  if (checks.some(c => c.reload)) {
    // Navigation Timing distinguishes a real browser reload from an SPA redraw or another goto.
    const appOrigin = new URL(process.env.ARC_TEST_URL).origin;
    await page.context().exposeBinding('__arcgenReload', ({frame, page: owner}) => {
      if (frame === owner.mainFrame() && new URL(frame.url()).origin === appOrigin)
        verified.add('Source action: browser reload');
    });
    await page.context().addInitScript(origin => {
      if (window !== window.top || location.origin !== origin) return;
      // Playwright's virtual clock replaces performance.getEntriesByType. The browser
      // still delivers native navigation entries to PerformanceObserver under that clock.
      const observer = new PerformanceObserver(list => {
        if (list.getEntries().some(entry => entry.type === 'reload')) void window.__arcgenReload();
        observer.disconnect();
      });
      observer.observe({type: 'navigation', buffered: true});
    }, appOrigin);
  }
  const messages = checks.filter(c => c.message);
  const actions = checks.filter(c => c.actionScope || c.headerOwner || c.searchOwner);
  const run = actions.length ? () => watchLandmarkActions(page, actions, use, verified, beforeAction) : use;
  let ambiguous;
  if (messages.length) ambiguous = await watchFeedback(page, messages, run, verified, beforeAction);
  else await run();
  if (info.status !== 'passed') return;
  if (ambiguous) throw new Error(ambiguous.key + ' matched ' + ambiguous.duplicates
    + ' elements by exact text. Render the feedback once in the active surface.');
  for (const check of checks) {
    if (check.headerOwner || check.searchOwner) continue; // Observed during the relevant action.
    if (check.actionScope) {
      if (!verified.has(scopeEvidence(check))) throw new Error(scopeEvidence(check) +
        '. Check the control\'s accessible role and landmark placement, and that the test activated it there.');
      continue;
    }
    if (check.reload) {
      await expect.poll(() => verified.has('Source action: browser reload'),
        {message: 'The source requires a browser reload during this scenario'}).toBe(true);
      continue;
    }
    if (check.message) {
      await expect.poll(() => verified.has('Visible feedback ' + check.message),
        {message: 'Expected visible feedback' + (check.after ? ' after ' + check.after.join(' ') : ' during the scenario')
          + ': ' + check.message}).toBe(true);
      continue;
    }
    const label = 'Source outcome ' + JSON.stringify(check);
    await test.step(label, () => checkOutcome(page, check));
    verified.add(label);
  }
}

module.exports = {verifyOutcomes, textToken, expectRecordSet};
