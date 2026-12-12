// Local controls for this retained application's public HTTP/UI contract.
// Synthetic records only. No independent cases, scores or database access.
const {randomBytes} = require('node:crypto');
const {join} = require('node:path');
const {strict: assert} = require('node:assert');
const [url, harness] = process.argv.slice(2);
const {chromium} = require(join(harness, 'node_modules/@playwright/test'));
const role = (page, type, name) => page.getByRole(type, {name, exact:true});
const visible = locator => locator.waitFor({state:'visible'});
const id = () => randomBytes(5).toString('hex');

async function fresh(browser) {
  const context = await browser.newContext({baseURL:url, serviceWorkers:'block'});
  context.setDefaultTimeout(5000);
  return context;
}

async function tab(context) {
  const page = await context.newPage();
  const cdp = await context.newCDPSession(page);
  cdp.on('Fetch.requestPaused', ({requestId, request}) => {
    const local = new URL(request.url).origin === url;
    const action = local ? cdp.send('Fetch.continueRequest', {requestId})
      : cdp.send('Fetch.failRequest', {requestId, errorReason:'BlockedByClient'});
    action.catch(() => {}); // The page can close with a request in flight.
  });
  await cdp.send('Fetch.enable', {patterns:[{urlPattern:'*', requestStage:'Request'}]});
  return page;
}

async function seen(locator, timeout = 3500) {
  try {
    await locator.waitFor({state:'visible', timeout});
    return true;
  } catch (error) {
    if (error.name !== 'TimeoutError' || locator.page().isClosed()) throw error;
    return false;
  }
}

async function request(context, path, data) {
  const response = await context.request.fetch(path, {method:data ? 'POST' : 'GET', data, maxRedirects:0});
  assert(response.ok(), path + ' failed with HTTP ' + response.status());
  return response.json();
}

async function signIn(context, user, create = true) {
  const {username, password} = user;
  if (create) await request(context, '/api/auth/register', {
    username, email:username + '@example.test', password, confirm:password, terms:true
  });
  const page = await tab(context);
  try {
    await page.goto('/');
    await role(page, 'link', 'Sign in').click();
    await page.getByLabel('Username or email', {exact:true}).fill(username);
    await page.getByLabel('Password', {exact:true}).fill(password);
    await role(page, 'button', 'Sign in').click();
    await visible(role(page, 'button', 'Account menu'));
    assert.equal((await request(context, '/api/auth/me')).account.username, username);
  } finally { await page.close(); }
}

async function navigate(page, name, title) {
  await page.goto('/');
  const parent = role(page, 'link', name);
  await visible(parent);
  const home = {titleLinks:await role(page, 'link', title).count(),
    collectionLinks:await role(page, 'link', 'Pull requests').count()};
  await parent.click();
  await role(page, 'link', 'Pull requests').click();
  await role(page, 'link', title).click();
  await visible(role(page, 'heading', title));
  const direct = await tab(page.context());
  try {
    const actual = new URL(page.url());
    assert.equal(actual.origin, url);
    assert(!actual.username && !actual.password);
    await direct.goto(actual.href);
    assert.equal(new URL(direct.url()).origin, url);
    return {home, parentAndDirect:await seen(role(direct, 'heading', title))};
  } finally { await direct.close(); }
}

async function revision(context, username, conflict) {
  const name = 'archive-' + id();
  const title = 'Publish update ' + id();
  const repo = '/api/repos/' + username + '/' + name;
  const api = (path, data) => request(context, repo + path, data);
  await request(context, '/api/repos', {name, visibility:'public', readme:true});
  const compare = 'revision-' + id();
  const path = id() + '.txt';
  const incoming = 'proposal ' + id();
  const local = 'separate edit ' + id();
  const other = conflict ? path : id() + '.txt';
  await api('/branches', {name:compare, base:'main'});
  const first = await api('/files', {branch:compare, path, content:incoming, message:'Prepare revision'});
  const target = await api('/files', {branch:'main', path:other, content:local, message:'Update target'});
  const {pull:{number}} = await api('/pulls', {base:'main', compare, title});
  const detail = '/pulls/' + number;
  let lineage, extra, nextContent, nextSha;
  if (!conflict) {
    const history = async branch => (await api('/commits?branch=' + branch)).commits.map(row => row.sha);
    const [left, right] = await Promise.all([history('main'), history(compare)]);
    const changes = async (ids, paths) => {
      const actualIds = (await api(detail + '/commits')).commits.map(row => row.sha);
      const actualPaths = (await api(detail + '/files')).files.map(row => row.path);
      const same = (a, b) => a.length === b.length && a.every(value => b.includes(value));
      return same(ids, actualIds) && same(paths, actualPaths);
    };
    assert(first.sha && target.sha && first.sha !== target.sha);
    const initialDelta = await changes([first.sha], [path]);
    extra = id() + '.txt';
    nextContent = id();
    const next = await api('/files', {branch:compare, path:extra, content:nextContent, message:'Additional change'});
    assert(next.sha && next.sha !== first.sha);
    nextSha = next.sha;
    assert.equal((await api('/code?' + new URLSearchParams({branch:compare, path:extra}))).file.content, nextContent);
    lineage = {
      targetScoped:left.includes(target.sha) && !left.includes(first.sha),
      sourceScoped:right.includes(first.sha) && !right.includes(target.sha),
      initialDelta,
      current:(await api(detail)).pull.currentCommit === next.sha,
      updatedDelta:await changes([first.sha, next.sha], [path, extra])
    };
  }
  async function snapshot() {
    const read = (branch, file) => api('/code?' + new URLSearchParams({branch, path:file}));
    const [target, separate, base, source, {pull}] = await Promise.all([
      read('main', path), read('main', other), read('main', 'README.md'), read(compare, path), api(detail)
    ]);
    return {target:target.file?.content, separate:separate.file?.content, base:base.file?.content,
      incoming:source.file?.content, sourceHead:source.headCommit, head:target.headCommit,
      status:pull.status, merge:pull.mergedCommit};
  }
  const before = await snapshot();
  assert(before.base && before.head && before.sourceHead && before.status === 'Open');
  assert.equal(before.incoming, incoming);
  assert.equal(before.separate, local);
  assert.equal(before.target, conflict ? local : undefined);
  assert.equal(before.sourceHead, nextSha ?? first.sha);
  const page = await tab(context);
  try {
    const owner = await navigate(page, name, title);
    const visitor = await fresh(context.browser());
    let guest;
    try {
      guest = await navigate(await tab(visitor), name, title);
    } finally { await visitor.close(); }
    const merge = role(page, 'button', 'Merge pull request');
    await visible(merge);
    let response = null;
    if (await merge.isEnabled()) {
      await merge.click();
      const [result] = await Promise.all([
        page.waitForResponse(r => new URL(r.url()).origin === url && new URL(r.url()).pathname === repo + detail + '/status'
          && r.request().method() === 'POST'),
        role(page, 'button', 'Confirm merge').click()
      ]);
      response = result.status();
    }
    await page.reload();
    await visible(role(page, 'heading', title));
    const after = await snapshot();
    await visible(page.getByText(after.status, {exact:true}));
    if (lineage) {
      const file = async branch => (await api('/code?' + new URLSearchParams({branch, path:extra}))).file;
      lineage.newContent = (await file(compare))?.content === nextContent && (await file('main'))?.content === nextContent;
    }
    return {conflict, owner, guest, response, status:after.status, lineage,
      headChanged:before.head !== after.head, headMatchesMerge:!!after.merge && after.head === after.merge,
      incomingIntegrated:after.target === incoming, targetEditPreserved:after.separate === local,
      readmePreserved:after.base === before.base, sourceFileAndHeadPreserved:after.incoming === incoming
        && after.sourceHead === before.sourceHead,
      targetAndStatusUnchanged:after.head === before.head && after.status === before.status
        && after.target === before.target && after.merge === before.merge};
  } finally { await page.close(); }
}

async function discover(context, name, owner) {
  const page = await tab(context);
  try {
    await page.goto('/');
    const search = role(page, 'searchbox', 'Search');
    await search.fill(name);
    await search.press('Enter');
    const metadata = page.getByText(owner + '/' + name, {exact:true});
    if (!await seen(metadata)) return null;
    const row = metadata.locator('xpath=ancestor::*[.//a][1]');
    const link = role(row, 'link', name);
    if (await link.count() !== 1) return null;
    await link.click();
    if (!await seen(role(page, 'link', owner))) return null;
    await page.reload();
    return await seen(role(page, 'link', owner)) ? page.url() : null;
  } finally { await page.close(); }
}

async function issueLinks(context, owner, name, parent) {
  const title = 'Discussion ' + id();
  const {issue} = await request(context, '/api/repos/' + owner + '/' + name + '/issues', {title});
  const page = await tab(context);
  try {
    const reached = () => seen(role(page, 'heading', title), 2500);
    await page.goto('/');
    const link = role(page, 'link', title);
    const listed = await seen(link);
    if (listed) await link.click();
    const home = listed ? await reached() : null;
    await page.goto(parent);
    await role(page, 'link', 'Issues').click();
    const detail = role(page, 'link', title);
    if (!await seen(detail)) return {home, number:false, title:false};
    const listUrl = page.url();
    await detail.click();
    const byTitle = await reached();
    await page.goto(listUrl);
    await visible(detail);
    const number = page.getByText('#' + issue.number, {exact:true});
    if (!await seen(number)) return {home, number:false, title:byTitle};
    await number.click();
    return {home, number:await reached(), title:byTitle};
  } finally { await page.close(); }
}

async function ownership(contexts, first, second) {
  const name = 'parallel-' + id();
  await request(contexts[0], '/api/repos', {name, visibility:'private', readme:true});
  await request(contexts[2], '/api/repos', {name, visibility:'public', readme:true});
  const viewer = await fresh(contexts[0].browser());
  try {
    const read = (context, owner) => context.request.get('/api/repos/' + owner.username + '/' + name, {maxRedirects:0});
    assert.equal((await read(contexts[0], first)).status(), 200);
    const page = await tab(viewer);
    await page.goto('/');
    const publicLink = role(page, 'link', name);
    await visible(publicLink);
    await publicLink.click();
    const publicParent = await seen(role(page, 'link', second.username));
    const left = await discover(contexts[0], name, first.username);
    const right = await discover(contexts[0], name, second.username);
    const searchBoth = !!left && !!right && left !== right;
    const privateUrl = left ?? new URL('/repo/' + first.username + '/' + name, url).href;
    const issues = await issueLinks(contexts[0], first.username, name, privateUrl);
    return {privateUrl, access:{publicParent, searchBoth, issues, privateAsGuest:(await read(viewer, first)).status(),
      privateAsOtherOwner:(await read(contexts[2], first)).status()}};
  } finally { await viewer.close(); }
}

async function signOut(contexts, privateUrl, owner) {
  const sessions = async () => Promise.all(contexts.map(async c => {
    const response = await c.request.get('/api/auth/me', {maxRedirects:0});
    return response.status();
  }));
  const before = await sessions();
  assert.deepEqual(before, [200, 200, 200]);
  const page = await tab(contexts[0]);
  try {
    await page.goto(privateUrl);
    await visible(role(page, 'link', owner));
    await role(page, 'button', 'Account menu').click();
    await role(page, 'link', 'Sign out').click();
    await role(page, 'button', 'Cancel').click();
    await visible(role(page, 'link', owner));
    const cancelled = page.url() === privateUrl && (await sessions()).every(status => status === 200);
    await role(page, 'button', 'Account menu').click();
    await role(page, 'link', 'Sign out').click();
    await role(page, 'button', 'Confirm sign out').click();
    await visible(role(page, 'link', 'Sign in'));
    const [current, sameAccount, otherAccount] = await sessions();
    const denied = async navigate => {
      await navigate();
      const api = '/api/repos/' + new URL(privateUrl).pathname.split('/').slice(-2).join('/') + '/code';
      const response = await contexts[0].request.get(api, {maxRedirects:0});
      const rejected = await seen(page.getByText(/^(Access denied|Repository not found|Sign in to GitHub)$/));
      return [401,403,404].includes(response.status()) && rejected && !(await role(page, 'link', owner).isVisible());
    };
    const back = await denied(() => page.goBack());
    const direct = await denied(() => page.goto(privateUrl));
    return {before, cancelled, back, direct, reload:await denied(() => page.reload()), current, sameAccount, otherAccount};
  } finally { await page.close(); }
}

(async () => {
  const browser = await chromium.launch();
  const contexts = [];
  try {
    for (let i = 0; i < 3; i++) {
      const context = await fresh(browser);
      contexts.push(context);
    }
    const user = () => ({username:'author-' + id(), password:'Aa1!' + id() + id()});
    const owner = user();
    await signIn(contexts[0], owner);
    const clean = await revision(contexts[0], owner.username, false);
    const collision = await revision(contexts[0], owner.username, true);
    await signIn(contexts[1], owner, false);
    const second = user();
    await signIn(contexts[2], second);
    const {access, privateUrl} = await ownership(contexts, owner, second);
    console.log(JSON.stringify({clean, collision, access, logout:await signOut(contexts, privateUrl, owner.username)}));
  } finally {
    await Promise.allSettled(contexts.map(c => c.close()));
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
