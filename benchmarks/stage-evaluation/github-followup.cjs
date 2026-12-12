// Local UI controls for a single retained app. Only finite observations leave this process.
'use strict';
const {randomBytes} = require('node:crypto');
const {join} = require('node:path');
const [origin, harness] = process.argv.slice(2);
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)) throw Error('Expected local deployment');
const {chromium} = require(join(harness, 'node_modules/@playwright/test'));
const id = () => 'lab' + randomBytes(5).toString('hex');
const password = () => randomBytes(10).toString('hex') + 'Bt4!';
const role = (p, kind, name) => p.getByRole(kind, {name, exact:true});
const link = (p, name) => role(p, 'link', name);
const button = (p, name) => role(p, 'button', name);
const heading = (p, name) => role(p, 'heading', name);
const label = (p, name) => p.getByLabel(name, {exact:true});
const text = (p, name) => p.getByText(name, {exact:true});

async function visit(browser, run) {
  const context = await browser.newContext({baseURL:origin, serviceWorkers:'block'});
  try {
    context.setDefaultTimeout(3500);
    await context.route('**/*', route => new URL(route.request().url()).origin === origin
      ? route.continue() : route.abort());
    return await run(await context.newPage());
  } finally { await context.close(); }
}

async function seen(locator, timeout = 2500, state = 'visible') {
  try {
    await locator.waitFor({state, timeout});
    return true;
  } catch (error) {
    if (error.name !== 'TimeoutError' || locator.page().isClosed()) throw error;
    return false;
  }
}

async function create(p, path, data) {
  const response = await p.context().request.post(path, {data, maxRedirects:0});
  if (!response.ok()) throw Error('Setup failed');
  return response.json();
}

async function login(p, username, password) {
  await label(p, 'Username or email').fill(username + '@example.test');
  await label(p, 'Password').fill(password);
  const [result] = await Promise.all([
    p.waitForResponse(r => r.url() === origin + '/api/auth/login' && r.request().method() === 'POST'),
    button(p, 'Sign in').click()
  ]);
  return result.ok() && await seen(label(p, 'Username or email'), 2500, 'hidden')
    && await seen(text(button(p, 'Account menu'), username));
}

async function account(p) {
  const username = id(), current = password();
  await create(p, '/api/auth/register', {
    username, email:username + '@example.test', password:current, confirm:current, terms:true
  });
  await p.goto('/');
  await link(p, 'Sign in').waitFor();
  const access = p.url();
  await link(p, 'Sign in').click();
  await label(p, 'Username or email').waitFor();
  const form = p.url();
  if (!await login(p, username, current)) throw Error('Initial sign-in failed');
  return {username, current, access, form};
}

async function change(p, valid) {
  const {username, current, access, form} = await account(p);
  const next = password();
  await button(p, 'Account menu').click();
  await link(p, 'Settings').click();
  await link(p, 'Password and authentication').click();
  if (valid) await label(p, 'Current password').fill(current);
  await label(p, 'New password').fill(next);
  await label(p, 'Confirm password').fill(next);
  await button(p, 'Update password').click();
  const feedback = await seen(text(p, valid ? 'Password updated' : 'Current password is required'));
  // Revisit the actual page that offered sign-in. Wait for the session to settle
  // so a transient guest header cannot stand in for the published entry.
  const session = p.waitForResponse(r => r.url() === origin + '/api/auth/me');
  await p.goto(access);
  await (await session).finished();
  const menu = button(p, 'Account menu');
  const entry = link(p, 'Sign in');
  const active = await seen(text(menu, username), 1200);
  if (active && !await entry.isVisible()) await menu.click();
  const offered = await seen(entry);
  // Directly reopening a known form is only a countercheck. It cannot pass re-entry.
  if (offered) await entry.click();
  else await p.goto(form);
  const submitted = await seen(label(p, 'Username or email')) && await login(p, username, valid ? next : current);
  return {feedback, active, offered, submitted};
}

async function fixture(p) {
  const {username} = await account(p);
  const name = id(), restricted = id(), term = id(), title = 'Discussion ' + id(), review = 'Change ' + id();
  const outside = {branch:'main', path:id() + '.txt', content:term + ' ' + id()};
  const base = '/api/repos/' + username + '/';
  const post = (path, data) => create(p, base + name + path, data);
  await create(p, '/api/repos', {name, visibility:'public', readme:true});
  await create(p, '/api/repos', {name:restricted, visibility:'private', readme:true});
  const neighbor = id();
  await create(p, '/api/repos', {name:neighbor, visibility:'public', readme:true});
  await create(p, base + neighbor + '/files', {...outside, message:'Independent revision'});
  const {issue} = await post('/issues', {title});
  const branch = id();
  await post('/branches', {name:branch, base:'main'});
  const files = [];
  for (const scope of [branch, 'main']) {
    const file = {branch:scope, path:id() + '.txt', content:term + ' ' + id()};
    await post('/files', {...file, message:'Add file ' + id()});
    files.push(file);
  }
  await post('/pulls', {base:'main', compare:branch, title:review});
  const privatePath = base + restricted;
  const owner = (await p.context().request.get(privatePath, {maxRedirects:0})).status();
  return {name, username, title, review, term, files, outside, number:issue.number, privatePath, restricted, owner};
}

async function discover(p, f) {
  await p.goto('/');
  const input = role(p, 'searchbox', 'Search');
  await input.fill(f.name);
  await input.press('Enter');
  await text(p, f.username + '/' + f.name).waitFor();
  await link(p, f.name).click();
  await link(p, f.username).waitFor();
  return p.url();
}

async function repository(p, f) {
  await p.goto(f.parent);
  await link(p, f.username).waitFor();
}

async function issues(p, f) {
  const reached = () => seen(heading(p, f.title));
  await p.goto('/');
  const published = link(p, f.title);
  let home = null;
  if (await seen(published)) {
    await published.click();
    home = await reached();
  }
  async function activate(byTitle) {
    await repository(p, f);
    await link(p, 'Issues').click();
    const target = byTitle ? text(p, f.title) : text(p, '#' + f.number);
    if (!await seen(target)) return false;
    await target.click();
    return reached();
  }
  return {home, title:await activate(true), number:await activate(false)};
}

async function review(p, f) {
  await repository(p, f);
  await link(p, 'Pull requests').click();
  await link(p, f.review).click();
  const parent = await seen(heading(p, f.review));
  if (!parent) return {parent, direct:false, reload:false};
  const address = new URL(p.url());
  if (address.origin !== origin || address.username || address.password) throw Error('Unexpected target');
  const tab = await p.context().newPage();
  try {
    await tab.goto(address.href);
    const direct = await seen(heading(tab, f.review));
    await tab.reload();
    return {parent, direct, reload:await seen(heading(tab, f.review))};
  } finally { await tab.close(); }
}

async function search(p, f, selected) {
  const [file, other] = selected ? f.files : [...f.files].reverse();
  await repository(p, f);
  const branch = button(p, 'Branch main');
  await branch.waitFor();
  if (selected) {
    await branch.click();
    await role(p, 'option', file.branch).click();
  }
  await link(p, file.path).waitFor();
  const input = role(p, 'searchbox', 'Search');
  await input.fill(f.term);
  await input.press('Enter');
  const desired = link(p, file.path), sibling = link(p, other.path);
  const matches = async () => await seen(desired) && await seen(text(p, file.content));
  const outside = async () => await link(p, f.outside.path).isVisible() || await text(p, f.outside.content).isVisible();
  const initial = await matches();
  const foreign = await outside();
  await link(p, 'Code').click();
  // The previous result can still be mounted while its replacement is pending.
  await p.reload();
  await input.waitFor();
  const query = await input.inputValue() === f.term;
  const result = await matches();
  const switched = !result && await sibling.isVisible() && await text(p, other.content).isVisible();
  const crossed = foreign || await outside();
  let opened = false;
  if (result) {
    await desired.click();
    opened = await seen(button(p, 'Branch ' + file.branch)) && await seen(text(p, file.content));
    if (opened) {
      await p.reload();
      opened = await seen(link(p, file.path)) && await seen(text(p, file.content));
    }
  }
  return {initial, query, result, switched, opened, crossed};
}

async function main() {
  const browser = await chromium.launch();
  try {
    const f = await visit(browser, fixture);
    const guest = await visit(browser, async p => {
      const status = (await p.context().request.get(f.privatePath, {maxRedirects:0})).status();
      f.parent = await discover(p, f);
      const access = {owner:f.owner, guest:status};
      return {access, issues:await issues(p, f), review:await review(p, f),
        standard:await search(p, f, false), selected:await search(p, f, true)};
    });
    const saved = await visit(browser, p => change(p, true));
    const rejected = await visit(browser, p => change(p, false));
    process.stdout.write(JSON.stringify({...guest, saved, rejected}));
  } finally { await browser.close(); }
}

main().catch(error => {
  // Do not print browser errors or form values. Report only the local adapter frame.
  const line = /github-followup\.cjs:(\d+)/.exec(error.stack || '')?.[1];
  console.error('Incomplete local observation at adapter line ' + (line || 'unknown'));
  process.exitCode = 1;
});
