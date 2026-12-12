// Public UI and application data on one retained build, with synthetic actors.
// This adapter has no grading inputs. Setup, transport or locator faults abort
// the observation instead of silently passing dependent actions.
'use strict';
const {randomBytes} = require('node:crypto');
const {join} = require('node:path');
const [origin, harness] = process.argv.slice(2);
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)) throw Error('Expected local deployment');
const {chromium, expect} = require(join(harness, 'node_modules/@playwright/test'));
const id = () => 'lab' + randomBytes(6).toString('hex');
const role = (p, kind, name) => p.getByRole(kind, {name, exact:true});
const link = (p, name) => role(p, 'link', name);
const button = (p, name) => role(p, 'button', name);
const field = (p, name) => role(p, 'combobox', name);
const label = (p, name) => p.getByLabel(name, {exact:true});
const text = (p, name) => p.getByText(name, {exact:true});
const item = (p, name) => p.getByRole('listitem').filter({has:text(p, name)});
const active = async locator => await locator.isVisible() && await locator.isEnabled();
const disabled = async locator => await locator.isVisible() && await locator.isDisabled();

async function visit(browser, run) {
  const context = await browser.newContext({baseURL:origin, serviceWorkers:'block'});
  try {
    context.setDefaultTimeout(4500);
    await context.route('**/*', route => new URL(route.request().url()).origin === origin
      ? route.continue() : route.abort());
    return await run(await context.newPage());
  } finally { await context.close(); }
}

async function request(p, path, data, method = data ? 'POST' : 'GET') {
  const response = await p.context().request.fetch(path, {method, data, maxRedirects:0, timeout:5000});
  if (!response.ok()) throw Error('Unexpected response');
  return response.json();
}

async function account(p) {
  const username = id(), email = username + '@example.test', password = id() + 'Ts9!';
  await request(p, '/api/auth/register', {username, email, password, confirm:password, terms:true});
  await p.goto('/');
  await link(p, 'Sign in').click();
  await label(p, 'Username or email').fill(email);
  await label(p, 'Password').fill(password);
  await button(p, 'Sign in').click();
  await text(button(p, 'Account menu'), username).waitFor();
  return username;
}

async function repository(p, owner, name, reviewer) {
  await request(p, '/api/repos', {name, visibility:'public', readme:true});
  const base = '/api/repos/' + owner + '/' + name;
  const {defaultBranch:initial} = await request(p, base + '/branches');
  if (!initial) throw Error('Missing default branch');
  if (reviewer) {
    await request(p, base + '/access', {subject:reviewer, role:'Write'});
    await request(p, base + '/branch-protections',
      {pattern:initial, requireApproval:true, requireStatusCheck:false});
  }
  return {owner, name, base, initial};
}

function file(branch, prefix = '') {
  return {branch, path:prefix + id() + '.txt', message:id(), content:id() + '\n' + id()};
}

async function addFiles(p, repo, branch, from, records) {
  await request(p, repo.base + '/branches', {base:from, name:branch});
  for (const record of records) await request(p, repo.base + '/files', record);
}

async function list(p, repo) {
  await p.goto('/');
  const search = role(p, 'searchbox', 'Search');
  await search.fill(repo.name);
  await search.press('Enter');
  await link(item(p, repo.owner + '/' + repo.name), repo.name).click();
  await link(p, repo.owner).waitFor();
  await link(p, 'Pull requests').click();
  await role(p, 'heading', 'Pull requests').waitFor();
}

async function open(p, repo, title) {
  await list(p, repo);
  await link(p, title).click();
  await role(p, 'heading', title).waitFor();
  await link(p, repo.owner).waitFor();
}

const pulls = async (p, repo) => (await request(p, repo.base + '/pulls?state=all')).pulls;
const detail = (p, repo) => request(p, repo.base + '/pulls/' + repo.number);
const code = (p, repo, branch, path) =>
  request(p, repo.base + '/code?' + new URLSearchParams({branch, path}));
const native = box => box.evaluate(node => node.localName === 'select');
async function selected(box, value) {
  if (await native(box)) return await box.inputValue() === value;
  return text(box, value).isVisible();
}
async function choose(p, name, value) {
  const box = field(p, name);
  if (await native(box)) await box.selectOption({label:value});
  else {
    await box.click();
    await role(p, 'option', value).click();
  }
}

async function pendingChange(p, repo, next, previous) {
  const released = Promise.withResolvers();
  const ready = Promise.withResolvers();
  const match = url => url.origin === origin && url.pathname === repo.base + '/compare'
    && url.searchParams.get('compare') === next.branch;
  const hold = async route => { ready.resolve(); await released.promise; await route.continue(); };
  await p.route(match, hold);
  let timer;
  try {
    await choose(p, 'Compare', next.branch);
    await Promise.race([ready.promise, new Promise((_, reject) => {
      timer = setTimeout(() => reject(Error('No comparison read')), 4500);
    })]);
    if (!await selected(field(p, 'Compare'), next.branch)) throw Error('Choice not applied');
    const sample = {oldHidden:!await text(p, previous.path).isVisible(),
      actionBlocked:!await active(button(p, 'Create pull request'))};
    released.resolve();
    await text(p, next.path).waitFor();
    return sample;
  } finally {
    clearTimeout(timer);
    released.resolve();
    // The origin filter is context-wide. Only the held read is page-local.
    await p.unrouteAll({behavior:'wait'});
  }
}

async function submit(p, title) {
  await label(p, 'Title').fill(title);
  await button(p, 'Create pull request').click();
  await role(p, 'heading', title).waitFor();
  await p.reload();
  await role(p, 'heading', title).waitFor();
  await text(p, 'Open').waitFor();
}

async function create(p, repo, title, records, alternate) {
  await list(p, repo);
  await link(p, 'New pull request').click();
  for (const row of records) await text(p, row.path).waitFor();
  const result = await pendingChange(p, repo, alternate, records[0]);
  result.fresh = !await text(p, records[0].path).isVisible();
  const submitButton = button(p, 'Create pull request');
  await choose(p, 'Compare', repo.initial);
  await p.getByText(/anything to compare|identical|no differences/i).first().waitFor();
  result.sameBlocked = !await active(submitButton);
  await choose(p, 'Compare', records[0].branch);
  await text(p, records[0].path).waitFor();
  await submitButton.click();
  await label(p, 'Title').fill('   ');
  await submitButton.click();
  await p.getByText(/title is required/i).waitFor();
  result.rejected = await label(p, 'Title').isVisible();
  result.clean = (await pulls(p, repo)).length === 0;
  await submit(p, title);
  const rows = await pulls(p, repo);
  const row = rows.find(r => r.title === title);
  if (!row) throw Error('Created record missing');
  repo.number = row.number;
  result.created = rows.length === 1 && row.author === repo.owner && row.baseBranch === repo.initial
    && row.compareBranch === records[0].branch && await text(p, row.baseBranch).isVisible()
    && await text(p, row.compareBranch).isVisible();
  return result;
}

// The middle branch has its own file. The leaf adds another. Comparing
// against the initial branch must include both, unlike the new default.
async function explicitChoice(p, repo, middle, result) {
  const prior = await detail(p, repo);
  const leaf = file('b' + id());
  await addFiles(p, repo, leaf.branch, middle.branch, [leaf]);
  await request(p, repo.base + '/default-branch', {branch:middle.branch}, 'PUT');
  await list(p, repo);
  await link(p, 'New pull request').click();
  const base = field(p, 'Base');
  await expect.poll(() => selected(base, middle.branch)).toBe(true);
  await choose(p, 'Compare', leaf.branch);
  await text(p, leaf.path).waitFor();
  if (await text(p, middle.path).isVisible()) throw Error('Indistinguishable preview');
  async function compareTo(branch, action) {
    const [sent] = await Promise.all([p.waitForRequest(r => {
      const url = new URL(r.url());
      return r.method() === 'GET' && url.origin === origin && url.pathname === repo.base + '/compare'
        && url.searchParams.get('compare') === leaf.branch && url.searchParams.get('base') === branch;
    }), action()]);
    const response = await sent.response();
    if (!response?.ok() || await response.finished()) throw Error('Comparison failed');
  }
  await compareTo(repo.initial, () => choose(p, 'Base', repo.initial));
  // Wait for evidence specific to the new comparison or the unwanted reset.
  // The leaf file by itself is common to both results.
  await expect.poll(async () => await text(p, middle.path).isVisible() ||
    await selected(base, middle.branch)).toBe(true);
  const current = await selected(base, repo.initial) ? repo.initial : middle.branch;
  await compareTo(current, () => button(p, 'Compare changes').click());
  await text(p, leaf.path).waitFor();
  await button(p, 'Create pull request').click();
  await label(p, 'Title').waitFor();
  result.selected = await selected(base, repo.initial);
  result.preview = await text(p, middle.path).isVisible() && await text(p, leaf.path).isVisible();
  const title = id();
  await submit(p, title);
  const row = (await pulls(p, repo)).find(r => r.title === title);
  result.saved = !!row && row.baseBranch === repo.initial && row.compareBranch === leaf.branch
    && await text(p, repo.initial).isVisible() && await text(p, leaf.branch).isVisible();
  const after = await detail(p, repo);
  result.unrelated = prior.pull.number === after.pull.number && prior.pull.title === after.pull.title
    && prior.pull.baseBranch === after.pull.baseBranch && prior.pull.compareBranch === after.pull.compareBranch
    && prior.pull.currentCommit === after.pull.currentCommit && prior.pull.status === after.pull.status;
}

// Keep "no action here", missing position and unavailable version evidence distinct.
async function annotate(p, repo, record, line) {
  const row = item(p, record.path).getByRole('listitem').filter({has:text(p, record.content.split('\n')[line - 1])});
  await row.waitFor();
  const control = button(row, 'Add comment');
  const result = {offered:await active(control), published:null, retained:null, outdated:null,
    position:null, originalVersion:null};
  const body = id();
  if (result.offered) {
    await control.click();
    await label(p, 'Comment').fill(body);
    await button(p, 'Add single comment').click();
    await text(p, body).waitFor();
    await p.reload();
    await text(p, record.path).waitFor();
    const saved = (await detail(p, repo)).comments.filter(c => c.body === body);
    result.published = await text(item(p, record.path), body).isVisible() && saved.length === 1
      && saved[0].path === record.path && saved[0].line === line;
  }
  return {record, line, body, result};
}

async function checkAnnotation(p, data, anchor, note) {
  const {record, line, body, result} = note;
  if (!result.offered) return;
  const comment = item(p, record.path).getByRole('listitem').filter({has:text(p, body)});
  result.retained = await text(item(p, record.path), body).isVisible();
  result.outdated = result.retained && await comment.getByText(/\boutdated\b/i).isVisible();
  const matches = data.comments.filter(c => c.body === body);
  result.position = matches.length === 1 && matches[0].path === record.path && matches[0].line === line;
  if (matches.length === 1 && matches[0].commitSha != null) result.originalVersion = matches[0].commitSha === anchor;
}

async function reviewRequest(p, repo, reviewer, other, summary, facts) {
  await p.reload();
  await text(p, summary).waitFor();
  facts.after = await active(button(p, 'Merge pull request'));
  await button(p, 'Reviewers').click();
  const search = role(p, 'textbox', 'Search');
  await search.fill(reviewer.slice(0, 3)); // All three actors share this search prefix.
  const option = name => role(p, 'option', name);
  await option(reviewer).waitFor();
  facts.authorOffered = await active(option(repo.owner));
  facts.readerOffered = await active(option(other.owner));
  facts.reviewerOffered = await active(option(reviewer));
  await search.fill(reviewer);
  await option(reviewer).click();
  const remove = button(p, 'Remove ' + reviewer);
  await remove.waitFor();
  await p.reload();
  await remove.waitFor();
  facts.requested = (await detail(p, repo)).reviewers.includes(reviewer);
  facts.otherClear = !(await detail(p, other)).reviewers.length;
  await remove.click();
  await remove.waitFor({state:'hidden'});
  await p.reload();
  await role(p, 'heading', repo.title).waitFor();
  const data = await detail(p, repo);
  facts.removed = !await remove.isVisible() && !data.reviewers.includes(reviewer);
  facts.retained = await text(p, summary).isVisible() && data.reviews.filter(r =>
    r.reviewer === reviewer && r.summary === summary && !r.stale && r.decision === 'Approve').length === 1;
}

async function revision(p, q, repo, reviewer, other, records, foreign) {
  const facts = {before:await disabled(button(p, 'Merge pull request'))};
  const anchor = (await code(p, repo, records[0].branch, records[0].path)).headCommit;
  const original = await detail(q, repo);
  if (!anchor || original.pull.currentCommit !== anchor || repo.number !== other.number)
    throw Error('Invalid comparison setup');
  await open(q, repo, repo.title);
  await link(q, 'Commits').click();
  await q.getByText(records[0].message, {exact:false}).first().waitFor();
  await link(q, 'Files changed').click();
  await text(q, records[1].path).waitFor();
  facts.read = await text(q, records[0].path).isVisible() && !await text(q, foreign.path).isVisible();
  const first = await annotate(q, repo, records[0], 1);
  const later = await annotate(q, repo, records[1], 2);
  const summary = id();
  await button(q, 'Review changes').click();
  await role(q, 'radio', 'Approve').check();
  await label(q, 'Review summary').fill(summary);
  await button(q, 'Submit review').click();
  await text(q, summary).waitFor();
  await reviewRequest(p, repo, reviewer, other, summary, facts);
  const extra = file(records[0].branch);
  await request(p, repo.base + '/files', extra);
  const latest = await code(p, repo, extra.branch, extra.path);
  if (!latest.headCommit || latest.headCommit === anchor || latest.file?.content !== extra.content)
    throw Error('Missing new revision');
  await q.reload();
  await text(q, extra.path).waitFor();
  await link(q, 'Conversation').click();
  await text(q, summary).waitFor();
  const data = await detail(q, repo);
  facts.stale = data.pull.currentCommit === latest.headCommit && data.reviews.some(r =>
    r.reviewer === reviewer && r.summary === summary && r.stale) && await text(item(q, summary), 'Stale').isVisible();
  await link(q, 'Files changed').click();
  await text(q, extra.path).waitFor();
  for (const note of [first, later]) await checkAnnotation(q, data, anchor, note);
  await p.reload();
  await text(p, summary).waitFor();
  facts.blocked = await disabled(button(p, 'Merge pull request')) && !data.mergeState.eligible;
  await open(q, other, repo.title);
  await link(q, 'Files changed').click();
  await text(q, foreign.path).waitFor();
  const control = await detail(q, other);
  facts.isolated = !await text(q, records[0].path).isVisible() && !await text(q, summary).isVisible()
    && !await text(q, first.body).isVisible() && !await text(q, later.body).isVisible()
    && !control.comments.length && !control.reviewers.length && !control.reviews.length
    && control.pull.author === other.owner && control.pull.currentCommit === other.head;
  return {revision:facts, first:first.result, later:later.result};
}

// Confirm after a second actor writes, without refreshing the open dialog.
// No detail read between the write and confirmation, since even a GET can
// itself refresh a decision. A separate unchanged source checks the happy path.
async function confirm(p, q, owner, reviewer, advance) {
  const repo = await repository(p, owner, id(), reviewer);
  const record = file(id()), later = file(record.branch);
  await addFiles(p, repo, record.branch, repo.initial, [record]);
  const title = id();
  const {pull} = await request(p, repo.base + '/pulls', {title, base:repo.initial, compare:record.branch});
  repo.number = pull.number;
  await open(p, repo, title);
  const merge = button(p, 'Merge pull request');
  const initiallyBlocked = await disabled(merge);
  const path = repo.base + '/pulls/' + repo.number;
  const summary = id();
  await request(q, path + '/reviews', {decision:'Approve', summary});
  await p.reload();
  await text(p, summary).waitFor();
  const approved = await active(merge);
  await merge.click();
  await button(p, 'Confirm merge').waitFor();
  const before = await code(p, repo, repo.initial, record.path);
  const reviewed = await code(q, repo, record.branch, record.path);
  if (!before.headCommit || before.file || !reviewed.headCommit || reviewed.file?.content !== record.content)
    throw Error('Unexpected initial contents');
  let refreshed = false;
  const observeRead = r => {
    const url = new URL(r.url());
    if (r.method() === 'POST' && url.pathname === path + '/status') p.off('request', observeRead);
    if (r.method() === 'GET' && (url.pathname === path || url.pathname.startsWith(path + '/'))) refreshed = true;
  };
  p.on('request', observeRead);
  if (advance) await request(q, repo.base + '/files', later);
  const source = await code(q, repo, record.branch, later.path);
  if (!source.headCommit || (source.headCommit !== reviewed.headCommit) !== advance ||
      (advance ? source.file?.content !== later.content : !!source.file)) throw Error('Wrong source revision');
  const [sent] = await Promise.all([
    p.waitForRequest(r => r.url() === origin + path + '/status' && r.method() === 'POST'),
    button(p, 'Confirm merge').click()
  ]);
  if (refreshed) throw Error('Unexpected refresh');
  const reply = await sent.response();
  if (!reply || await reply.finished()) throw Error('Missing confirmation response');
  const reason = [400, 409, 422].includes(reply.status()) && (await reply.json()).error;
  const approvalDenied = reason === 'Review required by branch protection';
  const feedback = approvalDenied && await text(p, reason).first().waitFor().then(() => true, error => {
    if (error.name === 'TimeoutError' && !p.isClosed()) return false;
    throw error;
  });
  const target = await code(p, repo, repo.initial, record.path);
  const next = await code(p, repo, repo.initial, later.path);
  const again = await code(q, repo, record.branch, later.path);
  const original = await code(q, repo, record.branch, record.path);
  const data = await detail(p, repo);
  const history = await request(p, repo.base + '/commits?' + new URLSearchParams({branch:repo.initial}));
  const commits = history.commits.filter(c => c.sha === target.headCommit);
  const parents = commits.length === 1 ? commits[0].parents : null;
  const mergeRecorded = !!target.headCommit && target.headCommit !== before.headCommit
    && target.headCommit !== source.headCommit && target.headCommit === next.headCommit
    && target.headCommit === data.pull.mergedCommit && Array.isArray(parents)
    && parents.length === 2 && parents.includes(before.headCommit) && parents.includes(source.headCommit);
  await p.reload();
  await role(p, 'heading', title).waitFor();
  return {initiallyBlocked, approved, status:reply.status(), approvalDenied, feedback, mergeRecorded,
    visible:await text(p, data.pull.status).isVisible(), open:data.pull.status === 'Open',
    merged:data.pull.status === 'Merged', targetUnchanged:before.headCommit === target.headCommit
      && before.headCommit === next.headCommit && !target.file && !next.file && !data.pull.mergedCommit,
    firstIntegrated:target.file?.content === record.content, laterIntegrated:next.file?.content === later.content,
    sourcePreserved:again.headCommit === source.headCommit && again.file?.content === source.file?.content
      && original.headCommit === source.headCommit && original.file?.content === record.content};
}

async function run(browser, p, q) {
  const owner = await account(p), reviewer = await account(q), title = id();
  const repo = await repository(p, owner, id(), reviewer);
  repo.title = title;
  const branch = 'a' + id(), records = [file(branch, 'a'), file(branch, 'z')], alternate = file('z' + id());
  await addFiles(p, repo, branch, repo.initial, records);
  await addFiles(p, repo, alternate.branch, repo.initial, [alternate]);
  const foreign = file(branch);
  const other = await visit(browser, async reader => {
    const sibling = await repository(reader, await account(reader), repo.name);
    await addFiles(reader, sibling, branch, sibling.initial, [foreign]);
    const {pull} = await request(reader, sibling.base + '/pulls', {title, base:sibling.initial, compare:branch});
    sibling.number = pull.number;
    sibling.head = (await code(reader, sibling, branch, foreign.path)).headCommit;
    return sibling;
  });
  const selection = await create(p, repo, title, records, alternate);
  const history = await revision(p, q, repo, reviewer, other, records, foreign);
  await explicitChoice(p, repo, alternate, selection);
  const unchanged = await confirm(p, q, owner, reviewer, false);
  const advanced = await confirm(p, q, owner, reviewer, true);
  return {selection, ...history, unchanged, advanced};
}

(async () => {
  const browser = await chromium.launch();
  try {
    const facts = await visit(browser, p => visit(browser, q => run(browser, p, q)));
    process.stdout.write(JSON.stringify(facts));
  } finally { await browser.close(); }
})().catch(error => {
  const location = error.stack?.match(/github-observations\.cjs:\d+/);
  console.error('Incomplete local observation', location?.[0] || 'during setup');
  process.exitCode = 1;
});
