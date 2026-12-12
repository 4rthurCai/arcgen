// Development control for the retained application's API and public UI.
// No historical fixtures, self-tests, evaluator, files or scores are inputs.
'use strict';
const {randomBytes} = require('node:crypto');
const {join} = require('node:path');
const [origin, harness] = process.argv.slice(2);
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)) throw Error('Local deployment required');
const {chromium} = require(join(harness, 'node_modules/@playwright/test'));
const id = () => 'group' + randomBytes(7).toString('hex');
const role = (p, r, name) => p.getByRole(r, {name, exact:true});
const link = (p, name) => role(p, 'link', name);
const button = (p, name) => role(p, 'button', name);
const text = (p, name) => p.getByText(name, {exact:true});
const item = (p, name) => p.getByRole('listitem').filter({has:text(p, name)});
const overview = url => url.origin === origin && url.pathname === '/api/home';
const homeRead = event => overview(new URL(event.url()));
const paint = p => p.evaluate(() => new Promise(done =>
  requestAnimationFrame(() => requestAnimationFrame(() => done()))));

async function visit(browser, run) {
  const context = await browser.newContext({baseURL:origin, serviceWorkers:'block'});
  try {
    context.setDefaultTimeout(5000);
    await context.route('**/*', route => new URL(route.request().url()).origin === origin
      ? route.continue() : route.abort());
    return await run(await context.newPage());
  } finally { await context.close(); }
}

async function request(p, path, data) {
  const response = await p.context().request.fetch(path, {method:data ? 'POST' : 'GET', data,
    maxRedirects:0, timeout:5000});
  if (!response.ok()) throw Error('Setup or read failed');
  return response.json();
}

async function register(p) {
  const username = id(), email = username + '@example.test', password = id() + 'Tv9!';
  await request(p, '/api/auth/register', {username, email, password, confirm:password, terms:true});
  await p.goto('/');
  await link(p, 'Sign in').click();
  await p.getByLabel('Username or email', {exact:true}).fill(email);
  await p.getByLabel('Password', {exact:true}).fill(password);
  await button(p, 'Sign in').click();
  await text(button(p, 'Account menu'), username).waitFor();
  return username;
}

async function seed(p, reviewer, name, title, depth = 17) {
  const owner = await register(p);
  const base = '/api/repos/' + owner + '/' + name;
  await request(p, '/api/repos', {name, visibility:'public', readme:true});
  const {defaultBranch:initial} = await request(p, base + '/branches');
  await request(p, base + '/access', {subject:reviewer, role:'Write'});
  // Both scopes share titles and numbers. Distinct file contents witness arrival.
  const changes = [];
  for (let n = 0; n < 5; n++) {
    const branch = id(), path = id() + '.txt';
    const lines = Array.from({length:n ? 2 : depth}, id);
    await request(p, base + '/branches', {base:initial, name:branch});
    const {sha} = await request(p, base + '/files', {branch, path, message:id(), content:lines.join('\n')});
    const {pull} = await request(p, base + '/pulls', {base:initial, compare:branch, title:n ? id() : title});
    changes.push({number:pull.number, path, lines, sha, branch});
  }
  const first = changes[0];
  const detail = base + '/pulls/' + first.number;
  return {owner, name, title, detail, base, initial, ...first};
}

async function visible(target) {
  try { await target.waitFor(); return true; }
  catch (error) {
    if (error.name !== 'TimeoutError') throw error;
    return false;
  }
}

async function parent(p, {name, owner}) {
  const search = role(p, 'searchbox', 'Search');
  await search.fill(name);
  await search.press('Enter');
  const row = item(p, owner + '/' + name);
  await row.waitFor();
  await link(row, name).click();
  await link(p, owner).waitFor();
}

// If the destination is wrong, never dispatch a follow-up mutation there.
async function journey(p, record, sibling, reviewer) {
  const {owner, name, title, path, detail, lines} = record;
  const facts = {parent:null, list:null, found:null, clicked:null, arrived:null, file:null,
    lastLine:null, action:null, submitted:null, saved:null};
  async function stage(name, attempt) {
    try {
      facts[name] = (await attempt()) !== false;
    } catch (error) {
      if (error.name !== 'TimeoutError' && !error.message.includes('strict mode violation')) throw error;
      facts[name] = false;
    }
    return facts[name];
  }
  await p.goto('/');
  if (!await stage('parent', () => parent(p, record))) return facts;
  if (!await stage('list', async () => {
    await link(p, 'Pull requests').click();
    await role(p, 'heading', 'Pull requests').waitFor();
  })) return facts;
  const target = link(p, title);
  if (!await stage('found', () => target.waitFor())) return facts;
  if (!await stage('clicked', () => target.click())) return facts;
  if (!await stage('arrived', async () => {
    await role(p, 'heading', title).waitFor();
    await link(p, owner).waitFor();
  })) return facts;
  if (!await stage('file', async () => {
    await link(p, 'Files changed').click();
    await text(p, path).waitFor();
    return !await text(p, sibling.path).isVisible();
  })) return facts;
  const last = item(p, path).getByRole('listitem').filter({has:text(p, lines.at(-1))});
  if (!await stage('lastLine', () => last.waitFor())) return facts;
  const body = id();
  if (!await stage('action', async () => {
    await button(last, 'Add comment').click();
    await p.getByLabel('Comment', {exact:true}).fill(body);
  })) return facts;
  if (!await stage('submitted', async () => {
    await button(p, 'Add single comment').click();
    await text(p, body).waitFor();
  })) return facts;
  await p.reload();
  const saved = (await request(p, detail)).comments.filter(c => c.body === body);
  const elsewhere = (await request(p, sibling.detail)).comments.some(c => c.body === body);
  await stage('saved', async () => {
    await text(item(p, path), body).waitFor();
    return saved.length === 1 && saved[0].author === reviewer && saved[0].state === 'published' &&
      saved[0].path === path && saved[0].line === lines.length && !elsewhere;
  });
  return facts;
}

async function landing(p, a, b) {
  const [response] = await Promise.all([p.waitForResponse(async r =>
    homeRead(r) && r.ok() && (await r.json()).account?.username === a.owner), p.goto('/')]);
  if (await response.finished()) throw Error('Missing overview');
  await text(button(p, 'Account menu'), a.owner).waitFor();
  await paint(p);
  const rows = await p.getByRole('listitem').filter({visible:true, has:link(p, a.name)}).allInnerTexts();
  const distinguishable = [a,b].every(r => rows.filter(s => s.includes(r.owner)).length === 1)
    && !rows.some(s => s.includes(a.owner) && s.includes(b.owner));
  const titles = link(p, a.title).filter({visible:true});
  return {distinguishable:rows.length === 2 ? distinguishable : null, titleLinks:await titles.count()};
}

async function signOut(p) {
  const name = id();
  await request(p, '/api/repos', {name, visibility:'private', readme:true});
  await p.goto('/');
  const prior = link(p, name);
  if (!await visible(prior)) return null; // No prior home link to track.
  const release = Promise.withResolvers();
  const hold = async route => { await release.promise; await route.continue(); };
  await p.route(overview, hold);
  let pending;
  try {
    await button(p, 'Account menu').click();
    await link(p, 'Sign out').click();
    const [sent] = await Promise.all([p.waitForRequest(homeRead), button(p, 'Confirm sign out').click()]);
    await button(p, 'Account menu').waitFor({state:'hidden'});
    pending = await prior.isVisible();
    release.resolve();
    const response = await sent.response();
    if (!response?.ok()) throw Error('Missing viewer refresh');
    const data = await response.json();
    if (!Array.isArray(data.repositories)) throw Error('Unknown viewer response');
    await paint(p);
    return {pending, after:await prior.isVisible(), inData:data.repositories.some(r => r.name === name)};
  } finally {
    release.resolve();
    await p.unroute(overview, hold);
  }
}

async function run(browser, p, reader) {
  const reviewer = await register(reader);
  const name = id(), title = id();
  const a = await seed(p, reviewer, name, title);
  const b = await visit(browser, q => seed(q, reviewer, name, title));
  if (a.number !== b.number || a.owner === b.owner || a.path === b.path) throw Error('Invalid comparison');
  return {overview:await landing(p, a, b), first:await journey(reader, a, b, reviewer),
    second:await journey(reader, b, a, reviewer), signOut:await signOut(p)};
}

module.exports = {origin, chromium, id, visit, register, seed, request, role, link, button, item, text,
  parent, landing, signOut};

if (require.main === module) (async () => {
  const browser = await chromium.launch();
  try {
    const result = await visit(browser, reader => visit(browser, p => run(browser, p, reader)));
    process.stdout.write(JSON.stringify(result));
  } finally { await browser.close(); }
})().catch(error => {
  const line = /github-scopes\.cjs:(\d+)/.exec(error.stack || '')?.[1];
  console.error('Incomplete scoped observation at ' + (line || 'setup'));
  process.exitCode = 1;
});
