const {test, expect} = require('@playwright/test');

function named(container, [role, name]) {
  return container.getByRole(role, {name, exact: true});
}

async function checkOutcome(page, check) {
  if (check.scope) {
    const parent = named(page, check.scope);
    await expect(parent).toBeVisible();
    if (check.child) await expect(named(parent, check.child)).toBeVisible();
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

async function watchFeedback(page, checks, use, verified, beforeAction) {
  const states = checks.map(check => {
    // A partial string passed to getByText ignores case. Preserve the spelling while allowing surrounding text.
    const literal = check.message.replace(/[.*+?^$\\{}()|[\]]/g, '\\$&').replace(/\s+/g, '\\s+');
    const text = check.exact ? check.message : new RegExp(literal);
    return {
      target: page.getByText(text, {exact: check.exact}).filter({visible: true}).first(),
      trigger: check.after && named(page, check.after),
      key: 'Visible feedback ' + check.message,
      generation: 0,
      active: false,
    };
  });
  const observe = state => {
    state.active = true;
    const generation = state.generation;
    // A Playwright visibility wait follows the page across navigation and ends with the test context.
    void state.target.waitFor({state: 'visible', timeout: 0}).then(() => {
      if (state.generation === generation) verified.add(state.key);
    }, () => {});
  };
  for (const state of states) if (!state.trigger) observe(state);
  const sample = async () => {
    await Promise.all(states.map(async state => {
      if (state.active && !verified.has(state.key) && await state.target.isVisible().catch(() => false)) verified.add(state.key);
    }));
  };
  // A reload or click can remove a short-lived message before the poller's next tick.
  const previous = page[beforeAction];
  page[beforeAction] = async (locator, action, key) => {
    await sample();
    await previous();
    const armed = [];
    const activates = action === 'click' || action === 'tap' || (action === 'press' && ['Enter', 'Space', ' '].includes(key));
    if (activates && states.some(state => state.trigger)) {
      // Native locator actions wait for a target that is still rendering. A click on a child also activates the button.
      await locator.first().waitFor({state: 'attached'});
      const ancestors = locator.locator('xpath=ancestor-or-self::*');
      for (const state of states) {
        if (!state.trigger || !await ancestors.and(state.trigger).count()) continue;
        state.generation++;
        state.active = false;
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
  try { await use(); }
  finally {
    page[beforeAction] = previous;
    for (const [method, original] of originals) page[method] = original;
  }
}

async function verifyOutcomes(page, checks, use, info, verified, beforeAction) {
  const messages = checks.filter(c => c.message);
  if (messages.length) await watchFeedback(page, messages, use, verified, beforeAction);
  else await use();
  if (info.status !== 'passed') return;
  for (const check of checks) {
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

module.exports = {verifyOutcomes};
