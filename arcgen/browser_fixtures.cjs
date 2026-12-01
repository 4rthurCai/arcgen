// Small deterministic API fixtures, real seeded identities, and route parameter resolution.
const path = require('node:path');
const singular = word => word.toLowerCase().replace(/ies$/, 'y').replace(/ves$/, 'f').replace(/(?<!s)s$/, '');
const same = (a, b) => singular(a.replace(/[_-]/g, '')) === singular(b.replace(/[_-]/g, ''));

function fixtures(input) {
  const {spec} = input;
  const tables = spec.tables || [], notes = [], created = new Set(), attempted = new Set();
  let db;
  if (input.database) {
    const Database = require(require.resolve('better-sqlite3', {paths: [input.output]}));
    db = new Database(input.database, {readonly: true});
  }
  function rows(table) {
    if (!tables.some(t => t.name === table) || !/^[a-z][a-z0-9_]*$/.test(table)) return [];
    if (db) return db.prepare(`SELECT * FROM "${table}"`).all();
    return (input.rows || {})[table] || [];
  }
  function tableFor(word) {
    return tables.find(t => same(t.name, word))?.name;
  }
  function resolve(route) {
    const segments = route.split('/'), selected = {};
    for (let i = 0; i < segments.length; i++) {
      if (!segments[i].startsWith(':')) continue;
      const param = segments[i].slice(1);
      const table = tableFor(param.replace(/_?id$/i, '')) || tableFor(segments[i - 1] || '');
      if (!table) return {skip: `unknown table for ${param}`, route};
      let candidates = rows(table);
      for (const column of tables.find(t => t.name === table).columns || []) {
        const parent = column.references?.split('.')[0];
        if (selected[parent]) candidates = candidates.filter(r => r[column.name] === selected[parent].id);
      }
      const row = candidates[0];
      if (!row) return {missing: table, route, skip: `no suitable row in ${table}`};
      selected[table] = row;
      segments[i] = encodeURIComponent(String(row.id));
    }
    return {url: segments.join('/'), selected};
  }
  async function authenticate(context) {
    if (!spec.auth) return {ok: false, reason: 'application has no auth'};
    const auth = spec.auth;
    const account = (spec.seed || []).find(s => s.table === auth.userTable)?.rows?.[0];
    const password = account?.[auth.passwordColumn];
    if (!account || typeof password !== 'string' || password.startsWith('scrypt$'))
      return {ok: false, reason: 'no plaintext seed account'};
    const declaredEndpoints = spec.modules.flatMap(m => (m.endpoints || []).map(e => ({...e, owner: m.id})));
    const endpoints = declaredEndpoints.filter(e => e.method.toUpperCase() === 'POST'
      && /(?:login|sign[-_]?in|authenticate)(?:\/|$)/i.test(e.path));
    if (!endpoints.length) return {ok: false, reason: 'no declared sign-in endpoint to probe'};
    const protectedPaths = [];
    const options = {timeout: 8000, maxRedirects: 0};
    for (const e of declaredEndpoints.filter(e => e.method.toUpperCase() === 'GET' && e.auth === 'user'
        && !e.path.includes(':')).slice(0, 3)) {
      if ([401, 403].includes((await context.request.get(e.path, options)).status()))
        protectedPaths.push(e.path);
    }
    if (!protectedPaths.length) return {ok: false, reason: 'no declared read with verifiable guest and signed-in access'};
    for (const e of endpoints) {
      const login = account[auth.loginField];
      const body = {...Object.fromEntries(Object.entries(account).filter(([k]) => !/password|hash/i.test(k))),
        login, identifier: login, password, remember: false, rememberMe: false};
      if (!body.username) body.username = login;
      if (!body.email) body.email = login;
      const declared = typeof e.body === 'object' ? Object.keys(e.body || {})
        : [...String(e.body || '').matchAll(/["']?([A-Za-z_][\w]*)["']?\??\s*:/g)].map(m => m[1]);
      for (const key of declared) {
        if (/password|passwd|pwd/i.test(key)) body[key] = password;
        else if (/user|email|login|identifier|identity|account|credential/i.test(key)) body[key] = account[key] ?? login;
      }
      const response = await context.request.post(e.path, {...options, data: body});
      if (response.ok() || [301, 302, 303, 307, 308].includes(response.status())) {
        for (const path of protectedPaths)
          if ((await context.request.get(path, options)).ok())
            return {ok: true, owner: e.owner, verifiedAccess: path};
      }
      notes.push({kind: 'login', endpoint: e.path, status: response.status(), owner: e.owner});
    }
    if (notes.length && notes.every(note => [401, 403].includes(note.status)))
      return {ok: false, reason: 'seed sign-in rejected', owner: endpoints[0].owner};
    return {ok: false, reason: 'no verified change in access after seed sign-in'};
  }
  async function create(table, context, chain = new Set()) {
    if (rows(table).length) return true;
    if (attempted.has(table) || chain.has(table) || table === spec.auth?.userTable) return false;
    chain.add(table);
    const schema = tables.find(t => t.name === table);
    if (!schema) return false;
    const endpoints = spec.modules.flatMap(m => m.endpoints || []).filter(e => e.method.toUpperCase() === 'POST'
      && (same(e.path.split('/').at(-1), table) || /\/(?:new|create)$/.test(e.path) && same(e.path.split('/').at(-2), table)));
    const endpoint = endpoints[0];
    if (!endpoint) return false;
    for (const column of schema.columns) {
      if (column.references) await create(column.references.split('.')[0], context, new Set(chain));
    }
    const target = resolve(endpoint.path);
    if (target.skip) return false;
    const data = {};
    for (const column of schema.columns) {
      if (column.primaryKey || /password|hash/i.test(column.name)) continue;
      const declared = new RegExp(`\\b${column.name}\\b`).test(String(endpoint.body || ''));
      if (!declared && (!column.notNull || column.default !== undefined)) continue;
      if (column.references) {
        const parent = column.references.split('.')[0];
        if (!column.notNull && !target.selected[parent]) continue;
        const id = (target.selected[parent] || rows(parent)[0])?.id;
        if (id === undefined && column.notNull) return false;
        data[column.name] = id ?? null;
      } else if (/INT|REAL/.test(column.type)) data[column.name] = /(?:active|enabled)/.test(column.name) ? 1 : 0;
      else if (/(?:name|title)$/.test(column.name)) data[column.name] = `Browser probe ${table}`;
      else if (/^(?:content|body|description)$/.test(column.name) && declared) data[column.name] = 'Browser probe content';
      else if (column.default !== undefined) continue;
      else if (/date|_at$/.test(column.name)) data[column.name] = '2026-01-01T12:00:00Z';
      else if (/tags|_ids$/.test(column.name)) data[column.name] = [];
      else data[column.name] = 'Browser probe content';
    }
    attempted.add(table);
    const response = await context.request.post(target.url, {data, timeout: 8000});
    const ok = response.ok() && rows(table).length > 0;
    notes.push({kind: 'fixture', table, endpoint: target.url, status: response.status(), ok});
    if (ok) created.add(table);
    return ok;
  }
  function names(probe, selected) {
    if (!probe.table) return {skip: 'dynamic source table is ambiguous'};
    let data = rows(probe.table);
    const schema = tables.find(t => t.name === probe.table);
    // Restrict children by the route's parent, and parent names by the route's child reference.
    for (const column of schema.columns || []) {
      const parent = column.references?.split('.')[0];
      if (selected[parent]) data = data.filter(r => r[column.name] === selected[parent].id);
    }
    for (const [table, row] of Object.entries(selected)) {
      for (const c of tables.find(t => t.name === table).columns || []) {
        if (c.references?.split('.')[0] === probe.table) data = data.filter(r => r.id === row[c.name]);
      }
    }
    const names = [];
    for (const row of data) {
      let name = row.name ?? row.title;
      if (!name) {
        const type = row.item_type ?? row.entity_type ?? row.type;
        const id = row.item_id ?? row.entity_id;
        const related = typeof type === 'string' && tableFor(type);
        const entity = related && rows(related).find(r => r.id === id);
        name = entity?.name ?? entity?.title;
      }
      if (typeof name === 'string' && name) names.push(name);
    }
    return names.length ? {names: [...new Set(names)]} : {skip: 'no named seed/fixture rows for this list'};
  }
  return {rows, resolve, authenticate, create, names, notes, close: () => db?.close()};
}
module.exports = {fixtures};
