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

async function request(context, path, data) {
  const response = await context.request.fetch(path, {method:data ? 'POST' : 'GET', data});
  assert(response.ok(), path + ' failed with HTTP ' + response.status());
  return response.json();
}

async function signIn(context, user, create = true) {
  const {username, password} = user;
  if (create) await request(context, '/api/auth/register', {
    username, email:username + '@example.test', password, confirm:password, terms:true
  });
  await request(context, '/api/auth/login', {identifier:username, password});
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
  const direct = await page.context().newPage();
  try {
    const actual = new URL(page.url());
    assert.equal(actual.origin, url);
    assert(!actual.username && !actual.password);
    await direct.goto(actual.href);
    assert.equal(new URL(direct.url()).origin, url);
    await visible(role(direct, 'heading', title));
  } finally { await direct.close(); }
  return {home, parentAndDirect:true};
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
  await api('/files', {branch:compare, path, content:incoming, message:'Prepare revision'});
  await api('/files', {branch:'main', path:other, content:local, message:'Update target'});
  const {pull:{number}} = await api('/pulls', {base:'main', compare, title});
  const detail = '/pulls/' + number;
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
  const page = await context.newPage();
  try {
    const owner = await navigate(page, name, title);
    const visitor = await context.browser().newContext({baseURL:url});
    visitor.setDefaultTimeout(5000);
    let guest;
    try {
      guest = await navigate(await visitor.newPage(), name, title);
    } finally { await visitor.close(); }
    const merge = role(page, 'button', 'Merge pull request');
    await visible(merge);
    let response = null;
    if (await merge.isEnabled()) {
      await merge.click();
      const [result] = await Promise.all([
        page.waitForResponse(r => new URL(r.url()).pathname === repo + detail + '/status'
          && r.request().method() === 'POST'),
        role(page, 'button', 'Confirm merge').click()
      ]);
      response = result.status();
    }
    await page.reload();
    await visible(role(page, 'heading', title));
    const after = await snapshot();
    await visible(page.getByText(after.status, {exact:true}));
    return {conflict, owner, guest, response, status:after.status,
      headChanged:before.head !== after.head, headMatchesMerge:!!after.merge && after.head === after.merge,
      incomingIntegrated:after.target === incoming, targetEditPreserved:after.separate === local,
      readmePreserved:after.base === before.base, sourceFileAndHeadPreserved:after.incoming === incoming
        && after.sourceHead === before.sourceHead,
      targetAndStatusUnchanged:after.head === before.head && after.status === before.status
        && after.target === before.target && after.merge === before.merge};
  } finally { await page.close(); }
}

async function ownership(contexts, first, second) {
  const name = 'parallel-' + id();
  await request(contexts[0], '/api/repos', {name, visibility:'private', readme:true});
  await request(contexts[2], '/api/repos', {name, visibility:'public', readme:true});
  const viewer = await contexts[0].browser().newContext({baseURL:url});
  viewer.setDefaultTimeout(5000);
  try {
    const read = (context, owner) => context.request.get('/api/repos/' + owner.username + '/' + name);
    assert.equal((await read(contexts[0], first)).status(), 200);
    const page = await viewer.newPage();
    await page.goto('/');
    const publicLink = role(page, 'link', name);
    await visible(publicLink);
    await publicLink.click();
    await visible(role(page, 'link', second.username));
    return {publicParent:true, privateAsGuest:(await read(viewer, first)).status(),
      privateAsOtherOwner:(await read(contexts[2], first)).status()};
  } finally { await viewer.close(); }
}

async function signOut(contexts) {
  const sessions = async () => Promise.all(contexts.map(async c => {
    const response = await c.request.get('/api/auth/me');
    return response.status();
  }));
  const before = await sessions();
  assert.deepEqual(before, [200, 200, 200]);
  const page = await contexts[0].newPage();
  try {
    await page.goto('/');
    await role(page, 'button', 'Account menu').click();
    await role(page, 'link', 'Sign out').click();
    await role(page, 'button', 'Confirm sign out').click();
    await visible(role(page, 'link', 'Sign in'));
    const [current, sameAccount, otherAccount] = await sessions();
    return {before, current, sameAccount, otherAccount};
  } finally { await page.close(); }
}

(async () => {
  const browser = await chromium.launch();
  const contexts = [];
  try {
    for (let i = 0; i < 3; i++) {
      const context = await browser.newContext({baseURL:url});
      context.setDefaultTimeout(5000);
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
    const access = await ownership(contexts, owner, second);
    console.log(JSON.stringify({clean, collision, access, logout:await signOut(contexts)}));
  } finally {
    await Promise.allSettled(contexts.map(c => c.close()));
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
