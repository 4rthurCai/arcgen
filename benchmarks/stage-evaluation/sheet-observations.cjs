// Browser-only observations on a disposable application. No grader or model.
'use strict';
const {join} = require('node:path');
const {randomBytes} = require('node:crypto');
const [origin, harness] = process.argv.slice(2);
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)) throw Error('Local deployment required');
const {chromium, expect} = require(join(harness, 'node_modules/@playwright/test'));
const unique = () => 'v' + randomBytes(5).toString('hex');
const role = (p, kind, name) => p.getByRole(kind, {name, exact:true});
const button = (p, name) => role(p, 'button', name);
const grid = p => role(p, 'grid', 'Worksheet grid');
const cell = (p, address) => role(grid(p), 'gridcell', address);

async function book(context, check) {
  const p = await context.newPage();
  try {
    await p.goto('/');
    await button(p, 'New blank workbook').click();
    await button(p, 'Create').click();
    await grid(p).waitFor();
    return await check(p);
  } finally { await p.close(); }
}

async function edit(p, address, value) {
  await cell(p, address).dblclick();
  const field = role(p, 'textbox', 'Edit ' + address);
  await field.fill(value);
  await field.press('Enter');
  await expect(field).toBeHidden();
  await expect(cell(p, address)).toHaveText(value);
}

// Snapshot every relevant cell together. Never stitch matches from successive renders.
async function matches(p, expected, timeout = 2500) {
  const until = performance.now() + timeout;
  // A successful mutation can replace the grid. Resolve it afresh for
  // every snapshot, including while a previous element is detached.
  do {
    const ok = await grid(p).evaluateAll((grids, expected) => {
      if (grids.length !== 1) return false;
      const cells = [...grids[0].querySelectorAll('[role="gridcell"]')];
      return Object.entries(expected).every(([key, value]) => {
        const matches = cells.filter(el => el.getAttribute('aria-label') === key);
        return matches.length === 1 && matches[0].getClientRects().length > 0 && matches[0].innerText === value;
      });
    }, expected);
    if (ok) return true;
    await new Promise(resolve => setTimeout(resolve, 60));
  } while (performance.now() < until);
  return false;
}

async function readback(p, expected) {
  const immediate = await matches(p, expected);
  await p.reload();
  await grid(p).waitFor();
  return {immediate, reloaded:await matches(p, expected)};
}

async function history(p, action, shortcut) {
  const value = unique(), guard = unique(), address = p.url();
  await edit(p, 'D2', guard);
  await edit(p, 'A1', value);
  if (action === 'Redo') {
    await button(p, 'Undo').click();
    await expect(cell(p, 'A1')).toHaveText('');
  }
  const command = button(p, action);
  await expect(command).toBeEnabled();
  await cell(p, 'A1').click();
  const key = action === 'Undo' ? 'z' : 'y';
  if (shortcut) {
    await expect(grid(p)).toBeFocused();
    await p.evaluate(key => {
      window.receivedHistory = false;
      window.addEventListener('keydown', e => {
        if (e.isTrusted && e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey && e.key.toLowerCase() === key)
          window.receivedHistory = true;
      }, true);
    }, key);
    await p.keyboard.press('Control+' + key);
    if (!await p.evaluate(() => window.receivedHistory)) throw Error('Unverified keystroke');
  } else {
    await command.click();
  }
  const state = await readback(p, {A1:action === 'Undo' ? '' : value, D2:guard});
  return {...state, sameAddress:p.url() === address};
}

async function menu(p, address, action) {
  await cell(p, address).click({button:'right'});
  await role(p, 'menuitem', action).click();
}

async function paste(p, address, value, native) {
  await cell(p, address).click();
  await expect(cell(p, address)).toHaveAttribute('aria-selected', 'true');
  if (value !== null) {
    await p.evaluate(text => navigator.clipboard.writeText(text), value);
    await p.waitForFunction(async text => (await navigator.clipboard.readText()) === text, value);
  }
  if (native) {
    await expect(grid(p)).toBeFocused();
    await grid(p).evaluate((grid, text) => {
      window.receivedPaste = false;
      window.addEventListener('paste', e => {
        window.receivedPaste = e.isTrusted && grid.contains(e.target) && e.clipboardData.getData('text/plain') === text;
      }, {capture:true, once:true});
    }, value);
    await p.keyboard.press('ControlOrMeta+v');
    if (!await p.evaluate(() => window.receivedPaste)) throw Error('Unverified paste');
  } else {
    await menu(p, address, 'Paste');
  }
}

async function clipboard(p, cut, replace, native) {
  const source = unique(), guard = unique();
  await edit(p, 'A1', source);
  await edit(p, 'D2', guard);
  if (cut) {
    await menu(p, 'A1', 'Cut');
    await p.waitForFunction(async text => (await navigator.clipboard.readText()) === text, source);
  }
  const [a, b, c, d] = [unique(), unique(), unique(), unique()];
  const payload = replace ? a + '\t' + b + '\n' + c + '\t' + d : null;
  await paste(p, 'B1', payload, native);
  const expected = replace ? {A1:source, B1:a, C1:b, B2:c, C2:d, D2:guard} : {A1:'', B1:source, D2:guard};
  const state = await readback(p, expected);
  const moved = await matches(p, {A1:'', B1:source}, 350);
  return {...state, moved};
}

async function atomic(p) {
  await edit(p, 'A1', '12');
  await edit(p, 'A2', '34');
  await cell(p, 'A2').click();
  await button(p, 'Data').click();
  await role(p, 'menuitem', 'Data validation').click();
  const dialog = role(p, 'dialog', 'Data validation');
  await role(dialog, 'combobox', 'Rule type').click();
  await role(p, 'option', 'Number range').click();
  await role(dialog, 'textbox', 'Minimum').fill('0');
  await role(dialog, 'textbox', 'Maximum').fill('100');
  await button(dialog, 'Save').click();
  await expect(dialog).toBeHidden();
  const original = {A1:'12', A2:'34'}, updated = {A1:'55', A2:'100'};
  async function invalid(value) {
    const feedback = p.getByText('Please enter a number from 0 to 100', {exact:true});
    await expect(feedback).toBeHidden();
    await paste(p, 'A1', value, true);
    await feedback.waitFor();
    return readback(p, original);
  }
  const rejected = {above:await invalid('55\n120'), below:await invalid('73\n-1')};
  await paste(p, 'A1', '55\n100', true);
  const accepted = await matches(p, updated);
  if (!accepted) return {rejected, accepted, undo:null, redo:null};
  await button(p, 'Undo').click();
  const undo = await matches(p, original);
  if (!undo) return {rejected, accepted, undo, redo:null};
  await button(p, 'Redo').click();
  return {rejected, accepted, undo, redo:await readback(p, updated)};
}

async function run() {
  const browser = await chromium.launch();
  try {
    const context = await browser.newContext({baseURL:origin, serviceWorkers:'block'});
    try {
      await context.grantPermissions(['clipboard-read', 'clipboard-write'], {origin});
      await context.route('**/*', r => new URL(r.request().url()).origin === origin ? r.continue() : r.abort());
      context.setDefaultTimeout(4000);
      const check = f => book(context, f);
      const results = {browser:browser.version()};
      for (const action of ['Undo', 'Redo']) {
        results[action] = {toolbar:await check(p => history(p, action, false)),
          shortcut:await check(p => history(p, action, true))};
      }
      results.external = await check(p => clipboard(p, false, true, true));
      results.externalMenu = await check(p => clipboard(p, false, true, false));
      results.internal = await check(p => clipboard(p, true, false, false));
      results.replacedKey = await check(p => clipboard(p, true, true, true));
      results.replacedMenu = await check(p => clipboard(p, true, true, false));
      results.atomic = await check(atomic);
      process.stdout.write(JSON.stringify(results));
    } finally { await context.close(); }
  } finally { await browser.close(); }
}

run().catch(error => {
  const line = /sheet-observations\.cjs:(\d+)/.exec(error.stack || '')?.[1];
  console.error('Incomplete local gesture at adapter line ' + (line || 'unknown'));
  process.exitCode = 1;
});
