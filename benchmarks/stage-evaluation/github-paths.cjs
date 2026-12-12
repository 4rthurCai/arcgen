// Local development only. Use unique public records, real UI actions and fresh reads.
// The host retains these stage observations. No values or test bodies reach repair.
'use strict';
const {isDeepStrictEqual: equal} = require('node:util');
const {origin, chromium, id, visit, register, seed, request, role, link, button, item, text,
  parent, landing, signOut} = require('./github-scopes.cjs');

async function steps(actions) {
  for (const [stage, run] of Object.entries(actions)) {
    try {
      if (await run() === false) return stage;
    } catch (err) {
      if (err.name === 'TimeoutError' || err.message.includes('strict mode violation')) return stage;
      throw err;
    }
  }
  return null;
}

async function list(p, record) {
  await p.goto('/');
  await parent(p, record);
  await link(p, 'Pull requests').click();
  await role(p, 'heading', 'Pull requests').waitFor();
  await link(p, record.owner).waitFor();
}

async function identity(p, record, other) {
  await role(p, 'heading', record.title).waitFor();
  await link(p, record.owner).waitFor();
  await link(p, 'Files changed').click();
  await text(p, record.path).waitFor();
  await text(item(p, record.path), record.lines[0]).waitFor();
  return !(await text(p, other.path).isVisible());
}

function arrival(p, record, other) {
  return steps({
    parent: () => list(p, record),
    discover: () => link(p, record.title).waitFor(),
    click: () => link(p, record.title).click(),
    identity: () => identity(p, record, other)
  });
}

// Save the real destination, then open it without sharing in-memory page state.
async function reopen(p, record, other) {
  const first = await arrival(p, record, other);
  if (first) return first;
  const url = p.url();
  if (new URL(url).origin !== origin) return 'direct';
  const q = await p.context().newPage();
  try {
    const direct = await steps({
      direct: async () => {
        await q.goto(url);
        await role(q, 'heading', record.title).waitFor();
        await link(q, record.owner).waitFor();
        await text(q, record.path).waitFor();
        await text(item(q, record.path), record.lines[0]).waitFor();
        return !(await text(q, other.path).isVisible());
      }
    });
    if (direct) return direct;
  } finally { await q.close(); }
  return (await arrival(p, record, other)) ? 'return' : null;
}

const comments = async (p, record) => {
  const row = await request(p, record.detail);
  if (row.pull.number !== record.number || row.pull.title !== record.title ||
      !record.sha || row.pull.currentCommit !== record.sha || !Array.isArray(row.comments))
    throw Error('Unconfirmed source identity');
  // Relative display times can change between reads.
  return row.comments.map(({relativeTime, ...value}) => value);
};

async function publish(p, record, other, reviewer) {
  const blocked = await arrival(p, record, other);
  if (blocked) return blocked;
  const line = item(p, record.path).getByRole('listitem').filter({has:text(p, record.lines.at(-1))});
  const before = await comments(p, record), neighbor = await comments(p, other);
  if (before.length) return 'unexpected';
  const body = id();
  const failure = await steps({
    line: () => line.waitFor(),
    offer: () => button(line, 'Add comment').click(),
    submit: async () => {
      await p.getByLabel('Comment', {exact:true}).fill(body);
      await button(p, 'Add single comment').click();
      await text(item(p, record.path), body).waitFor();
    },
    reload: async () => {
      await p.reload();
      await link(p, record.owner).waitFor();
      await text(item(p, record.path), body).waitFor();
    },
    saved: async () => {
      const saved = await comments(p, record);
      const c = saved[0];
      return saved.length === 1 && c.body === body && c.state === 'published' && c.author === reviewer &&
        c.commitSha === record.sha && c.path === record.path &&
        c.line === record.lines.length && c.lineText === record.lines.at(-1);
    }
  });
  // Check the sibling even if a mutation was followed by a UI timeout.
  return equal(neighbor, await comments(p, other)) ? failure : 'sibling';
}

// Exercise an actual role change in one repository only. Keep the UI
// affordance and the result of a valid child-resource write separate.
async function permission(owner, reader, reviewer, a, b) {
  const grants = async () => (await request(owner, a.base + '/access')).access.filter(r =>
    r.kind === 'account' && r.name === reviewer);
  const rows = await grants();
  if (rows.length !== 1 || rows[0].role !== 'Write') throw Error('Unconfirmed role');
  const affordance = async (r, other, expected) => {
    if (await arrival(reader, r, other)) return null;
    const line = item(reader, r.path).getByRole('listitem').filter({has:text(reader, r.lines[0])});
    const action = button(line,'Add comment');
    return (await steps({line: () => line.waitFor(), enabled: async () => {
      if (expected) {
        await action.waitFor();
        return action.isEnabled();
      }
      for (const target of await button(item(reader, r.path), 'Add comment').all()) {
        if (await target.isVisible() && await target.isEnabled()) return false;
      }
      return true;
    }})) === null;
  };
  const enabled = await affordance(a, b, true);
  const old = await comments(owner, a), sibling = await comments(owner, b);
  const post = async (body, previous) => {
    const {account} = await request(reader, '/api/auth/me');
    if (account.username !== reviewer || !equal(previous, await comments(reader, a)))
      throw Error('Unconfirmed current reviewer or record');
    return reader.context().request.post(a.detail + '/comments', {
      data:{path:a.path, line:1, body, mode:'publish'}, maxRedirects:0});
  };
  const body = id();
  const positive = await post(body, old);
  const prior = await comments(owner, a);
  const saved = prior.find(c => c.body === body);
  const writable = positive.ok() && prior.length === old.length + 1 &&
    equal(old, prior.filter(c => c.body !== body)) && saved?.author === reviewer &&
    saved.state === 'published' && saved.line === 1 && saved.path === a.path && saved.commitSha === a.sha;
  const isolated = equal(sibling, await comments(owner, b));
  const change = await owner.context().request.put(a.base + '/access/' + encodeURIComponent(rows[0].id),
    {data:{role:'Read'}, maxRedirects:0});
  const next = await grants();
  if (!change.ok() || next.length !== 1 || next[0].id !== rows[0].id || next[0].role !== 'Read')
    throw Error('Unconfirmed role transition');
  const readOnly = await affordance(a, b, false);
  const otherEnabled = await affordance(b, a, true);
  const response = await post(id(), prior);
  const outcome = response.status() === 403 ? 'denied' : response.ok() ? 'accepted' : 'unexpected';
  return {enabled, readOnly, otherEnabled, writable, outcome,
    unchanged:equal(prior, await comments(owner, a)),
    sibling:isolated && equal(sibling, await comments(owner, b))};
}

// A comparison field at the destination is not evidence of finding the
// prepared entry. Keep the ordinary list route as a separate check.
const entry = scope => link(scope, 'Compare').or(button(scope, 'Compare'));
async function prepared(p, repo) {
  await link(p, repo.owner).waitFor();
  await role(p, 'combobox', 'Base').waitFor();
  await role(p, 'combobox', 'Compare').waitFor();
  await text(p, repo.path).waitFor();
  await p.getByText(repo.message).waitFor();
  const create = button(p, 'Create pull request');
  await create.waitFor();
  for (const [label, value] of [['Base', repo.initial], ['Compare', repo.branch]]) {
    const field = role(p, 'combobox', label);
    if (await field.evaluate(el => el.tagName === 'SELECT')) {
      if (!await field.evaluate((el,v) => el.selectedOptions[0]?.label === v, value)) return false;
    } else if (!await text(field, value).isVisible()) return false;
  }
  return create.isEnabled();
}
async function openings(p, repo) {
  const select = async (label, value) => {
    const field = role(p, 'combobox', label);
    if (await field.evaluate(el => el.tagName === 'SELECT')) {
      await field.selectOption({label:value});
    } else {
      await field.click();
      await role(p, 'option', value).click();
    }
  };
  const standard = await steps({
    list: () => list(p, repo),
    open: () => link(p, 'New pull request').click(),
    select: async () => {
      await link(p, repo.owner).waitFor();
      await select('Base', repo.initial);
      await select('Compare', repo.branch);
      await button(p, 'Compare changes').click();
    },
    ready: () => prepared(p, repo)
  });
  // A broken entry in one location need not block a valid alternate path.
  let named = 'scope';
  for (const location of ['overview', 'repository', 'list']) {
    let scope = p;
    const stop = await steps({
      scope: async () => {
        if (location === 'list') return list(p, repo);
        await p.goto('/');
        if (location === 'repository') return parent(p, repo);
        const rows = p.getByRole('listitem').filter({has:link(p, repo.name)});
        await rows.first().waitFor({timeout:1800});
        // The prepared comparison uses a unique repository name. A duplicate
        // needs an explicit owner. Verify the owner and revision after opening.
        scope = await rows.count() === 1 ? rows : rows.filter({hasText:repo.owner});
        await scope.waitFor({timeout:1600});
      },
      find: () => entry(scope).click({timeout:1000}),
      ready: () => prepared(p, repo)
    });
    if (!stop) { named = null; break; }
    if (stop === 'ready' || named === 'scope') named = stop;
  }
  return {standard, named};
}

async function file(p, repo, branch) {
  const path = id()+'.txt', message = id(), content = id();
  const {sha} = await request(p, repo.base+'/files', {path, message, branch, content});
  if (!sha) throw Error('Missing revision');
  return {branch, sha, path, message};
}
async function proposal(p, repo, target, source) {
  const title = id();
  const {pull} = await request(p, repo.base+'/pulls', {base:target.branch, compare:source.branch, title});
  return {...repo, title, detail:repo.base+'/pulls/'+pull.number};
}
async function delta(p, record, incoming, excluded) {
  const commits = (await request(p, record.detail+'/commits')).commits;
  const files = (await request(p, record.detail+'/files')).files;
  const current = (await request(p, record.detail)).pull.currentCommit;
  const ui = await steps({
    list: () => list(p, record),
    record: async () => {
      await link(p, record.title).click();
      await role(p, 'heading', record.title).waitFor();
      await link(p, record.owner).waitFor();
    },
    commits: async () => {
      await link(p, 'Commits').click();
      for (const rev of incoming) await text(p, rev.message).waitFor();
      for (const rev of excluded) if (await text(p, rev.message).isVisible()) return false;
    },
    files: async () => {
      await link(p, 'Files changed').click();
      for (const rev of incoming) await text(p, rev.path).waitFor();
      for (const rev of excluded) if (await text(p, rev.path).isVisible()) return false;
    }
  });
  return {current:current === incoming.at(-1).sha, ui,
    commits:equal(commits.map(c=>c.sha).sort(), incoming.map(c=>c.sha).sort()),
    files:equal(files.map(f=>f.path).sort(), incoming.map(f=>f.path).sort())};
}

async function compare(p, owner) {
  const name = id(), base = '/api/repos/'+owner+'/'+name;
  const repo = {owner, name, base};
  await request(p, '/api/repos', {name, visibility:'public', readme:true});
  const {defaultBranch:initial} = await request(p, base+'/branches');
  const branch = id();
  await request(p, base+'/branches', {base:initial, name:branch});
  const right = await file(p, repo, branch);
  const paths = await openings(p, {...repo, initial, ...right});
  const left = await file(p, repo, initial);
  const a = await proposal(p, repo, left, right);
  const b = await proposal(p, repo, right, left);
  const forward = await delta(p, a, [right], [left]);
  const reverse = await delta(p, b, [left], [right]);
  const extra = await file(p, repo, branch);
  if (new Set([right.sha, left.sha, extra.sha]).size !== 3) throw Error('Missing distinct revisions');
  const updated = await delta(p, a, [right, extra], [left]);
  return {...paths, forward, reverse, updated};
}

async function run(browser, owner, reader) {
  const reviewer = await register(reader);
  const name = id(), title = id();
  const a = await seed(owner, reviewer, name, title);
  const b = await visit(browser, q => seed(q, reviewer, name, title, 23));
  if (a.number !== b.number || a.owner === b.owner || a.path === b.path || a.sha === b.sha)
    throw Error('Unconfirmed scoped pair');
  const direction = await compare(owner, a.owner);
  const direct = await visit(browser, async guest => ({
    first:await reopen(guest, a, b), second:await reopen(guest, b, a)
  }));
  const first = await publish(reader, a, b, reviewer);
  const second = await publish(reader, b, a, reviewer);
  const access = await permission(owner, reader, reviewer, a, b);
  // The home layout and a pending sign-out observation are supplemental.
  // They do not grant points and cannot replace an entry or an access check.
  const optional = async fn => {
    try { return await fn(); }
    catch (e) {
      if (e.name === 'TimeoutError' || e.message.includes('strict mode violation')) return null;
      throw e;
    }
  };
  const preview = await optional(() => landing(owner, a, b));
  const signout = await optional(() => signOut(owner));
  return {direction, direct, first, second, access, preview, signout};
}

(async () => {
  const browser = await chromium.launch();
  try {
    const result = await visit(browser, reader => visit(browser, owner => run(browser, owner, reader)));
    process.stdout.write(JSON.stringify(result));
  } finally { await browser.close(); }
})().catch(error => {
  const lines = error.stack?.match(/github-(?:paths|scopes)\.cjs:\d+/g);
  console.error('Incomplete development observation', error.name, lines);
  process.exitCode = 1;
});
