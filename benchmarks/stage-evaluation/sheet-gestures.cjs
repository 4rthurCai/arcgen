// Local UI controls. Independent workbooks, synthetic values, no application or grader internals.
'use strict';
const {randomBytes} = require('node:crypto');
const {join} = require('node:path');
const [origin, harness] = process.argv.slice(2);
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)) throw Error('Local deployment required');
const {chromium} = require(join(harness, 'node_modules/@playwright/test'));
const value = () => 'w' + randomBytes(6).toString('hex');
const role = (p, kind, name) => p.getByRole(kind, {name, exact:true});
const button = (p, name) => role(p, 'button', name);
const grid = p => role(p, 'grid', 'Worksheet grid');
const cell = (p, address) => role(grid(p), 'gridcell', address);
class Blocked extends Error {}
const requireUi = ok => { if (!ok) throw new Blocked(); };

async function edit(p, address, content) {
  await cell(p, address).dblclick();
  const input = role(p, 'textbox', 'Edit ' + address);
  await input.fill(content);
  await input.press('Enter');
  await input.waitFor({state:'hidden'});
  await checked(p, {edited:{[address]:content}});
}

// One render per observation, including the outside cell. Never combine partial matches.
async function read(p, expected, hold = false) {
  const until = performance.now() + (hold ? 800 : 2200);
  let result;
  do {
    result = await grid(p).evaluateAll((grids, expected) => {
      const cells = grids.length === 1 ? [...grids[0].querySelectorAll('[role="gridcell"]')] : [];
      const matches = ([address, text]) => {
        const found = cells.filter(c => c.getAttribute('aria-label') === address);
        return found.length === 1 && found[0].checkVisibility({visibilityProperty:true}) && found[0].innerText === text;
      };
      return Object.fromEntries(Object.entries(expected).map(([k, fields]) =>
        [k, Object.entries(fields).every(matches)]));
    }, expected);
    if (hold) {
      if (!await button(p, 'Redo').isDisabled()) result.target = false;
      if (!Object.values(result).every(Boolean)) break;
    } else if (Object.values(result).every(Boolean)) break;
    await new Promise(resolve => setTimeout(resolve, 60));
  } while (performance.now() < until);
  return result;
}

async function checked(p, expected) {
  requireUi(Object.values(await read(p, expected)).every(Boolean));
}

async function select(p, address) {
  await cell(p, address).click();
  requireUi(await cell(p, address).getAttribute('aria-selected') === 'true');
}

async function menu(p, address, command) {
  await cell(p, address).click({button:'right'});
  await role(p, 'menuitem', command).click();
}

// Confirm one real dispatch at the selected grid. No fallback via a different trigger.
async function key(p, chord, pasteText = null) {
  const isPaste = pasteText !== null;
  const target = grid(p);
  requireUi(await target.evaluate(g => g.contains(document.activeElement) &&
    !document.activeElement.closest('input, textarea, select, [contenteditable=true]')));
  await target.evaluate((g, {chord, pasteText, isPaste}) => {
    window.gestureObserved = false;
    const event = isPaste ? 'paste' : 'keydown';
    function check(e) {
      if (e.isTrusted && g.contains(e.target)) {
        window.gestureObserved = isPaste ? e.clipboardData.getData('text/plain') === pasteText :
          e.ctrlKey && !e.altKey && !e.shiftKey && !e.metaKey && e.key.toLowerCase() === chord.at(-1);
      }
      if (window.gestureObserved) window.removeEventListener(event, check, true);
    }
    window.addEventListener(event, check, true);
  }, {chord, pasteText, isPaste});
  await p.keyboard.press(chord);
  requireUi(await p.evaluate(() => window.gestureObserved));
}

async function paste(p, address, text, method, internal = false) {
  await select(p, address);
  if (!internal) await p.evaluate(text => navigator.clipboard.writeText(text), text);
  await p.waitForFunction(async text => await navigator.clipboard.readText() === text, text);
  if (method === 'native') await key(p, 'ControlOrMeta+v', text);
  else await menu(p, address, 'Paste');
}

async function history(p, guard, command, method, stage) {
  const old = value(), fresh = value();
  await edit(p, 'A1', old);
  await checked(p, {source:{A1:old}, guard});
  if (command !== 'Undo') {
    await button(p, 'Undo').click();
    await checked(p, {source:{A1:''}, guard});
    if (command === 'Branch') requireUi(await button(p, 'Redo').isEnabled());
  }
  const branch = command === 'Branch';
  if (branch) await edit(p, 'A1', fresh);
  const action = branch ? 'Redo' : command;
  await select(p, 'A1');
  stage('command');
  if (branch) requireUi(await button(p, action).isDisabled());
  if (method === 'toolbar') await button(p, action).click();
  else await key(p, action === 'Undo' ? 'Control+z' : 'Control+y');
  if (branch) stage('branch');
  return {target:{A1:branch ? fresh : action === 'Undo' ? '' : old}, guard};
}

async function transfer(p, guard, kind, method, stage) {
  const source = value(), prior = value(), a = value(), b = value(), c = value();
  await edit(p, 'A1', source);
  await edit(p, 'C1', prior);
  const start = {source:{A1:source}, target:{C1:prior}, guard};
  await checked(p, start);
  if (kind !== 'external') {
    stage('cut');
    await select(p, 'A1');
    await menu(p, 'A1', 'Cut');
    await p.waitForFunction(async text => await navigator.clipboard.readText() === text, source);
    await checked(p, start);
  }
  stage('paste');
  const internal = kind === 'move';
  await paste(p, 'B1', internal ? source : a + '\t\n' + b + '\t' + c, method, internal);
  return {source:{A1:internal ? '' : source}, guard,
    target:internal ? {B1:source, C1:prior, B2:'', C2:''} : {B1:a, C1:'', B2:b, C2:c}};
}

async function batch(p, guard, bound, stage, facts) {
  await edit(p, 'A1', '17');
  await edit(p, 'A2', '42');
  const initial = {target:{A1:'17', A2:'42'}, guard};
  await select(p, 'A2');
  await button(p, 'Data').click();
  await role(p, 'menuitem', 'Data validation').click();
  const dialog = role(p, 'dialog', 'Data validation');
  await role(dialog, 'combobox', 'Rule type').click();
  await role(p, 'option', 'Number range').click();
  await role(dialog, 'textbox', 'Minimum').fill('0');
  await role(dialog, 'textbox', 'Maximum').fill('100');
  await button(dialog, 'Save').click();
  await dialog.waitFor({state:'hidden'});
  await checked(p, initial);
  const feedback = p.getByText('Please enter a number from 0 to 100', {exact:true});
  requireUi(!await feedback.isVisible());
  stage('paste');
  const limit = {below:'-2', lower:'0', upper:'100', above:'102', history:'68'}[bound];
  await paste(p, 'A1', '63\n' + limit, 'native');
  if (bound === 'above' || bound === 'below') {
    stage('feedback');
    try { await feedback.waitFor(); facts.feedback = true; }
    catch (error) {
      if (error.name !== 'TimeoutError') throw error;
      facts.feedback = false;
    }
    return initial;
  }
  const updated = {target:{A1:'63', A2:limit}, guard};
  if (bound === 'history') {
    stage('batch');
    await checked(p, updated);
    stage('undo');
    await button(p, 'Undo').click();
    await checked(p, initial);
    stage('redo');
    await button(p, 'Redo').click();
  }
  return updated;
}

async function book(context, check) {
  const p = await context.newPage();
  const facts = {};
  let phase = 'setup';
  try {
    await p.goto('/');
    await button(p, 'New blank workbook').click();
    await button(p, 'Create').click();
    await grid(p).waitFor();
    const guard = {D3:value()};
    await edit(p, 'D3', guard.D3);
    const expected = await check(p, guard, name => { phase = name; }, facts);
    facts.live = await read(p, expected, phase === 'branch');
    phase = 'refresh';
    await p.reload();
    await grid(p).waitFor();
    return {...facts, reloaded:await read(p, expected)};
  } catch (error) {
    if (error instanceof Blocked || error.name === 'TimeoutError' || error.message.includes('strict mode violation'))
      return {...facts, blocked:phase};
    throw error;
  } finally { await p.close(); }
}

async function run() {
  const browser = await chromium.launch();
  try {
    const context = await browser.newContext({baseURL:origin, serviceWorkers:'block'});
    try {
      await context.grantPermissions(['clipboard-read', 'clipboard-write'], {origin});
      await context.route('**/*', r => new URL(r.request().url()).origin === origin ? r.continue() : r.abort());
      context.setDefaultTimeout(3500);
      const rows = {};
      for (const command of ['Undo', 'Redo', 'Branch']) {
        for (const method of command === 'Branch' ? ['key'] : ['toolbar','key'])
          rows[command.toLowerCase() + '_' + method] =
            await book(context, (p,g,s) => history(p,g,command,method,s));
      }
      for (const kind of ['external','move','replaced']) {
        for (const method of ['native','menu'])
          rows[kind + '_' + method] = await book(context, (p,g,s) => transfer(p,g,kind,method,s));
      }
      for (const bound of ['below','lower','upper','above','history'])
        rows['batch_' + bound] = await book(context, (p,g,s,f) => batch(p,g,bound,s,f));
      process.stdout.write(JSON.stringify({browser:browser.version(), rows}));
    } finally { await context.close(); }
  } finally { await browser.close(); }
}

run().catch(error => {
  const line = /sheet-gestures\.cjs:(\d+)/.exec(error.stack || '')?.[1];
  console.error('Incomplete local gesture at adapter line ' + (line || 'unknown'));
  process.exitCode = 1;
});
