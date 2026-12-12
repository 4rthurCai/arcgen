// Review backend computations and Express handlers without importing the server.
const fs = require('node:fs');
const path = require('node:path');
const root = path.resolve(process.argv[2]);
const ts = require(path.join(root, 'node_modules/typescript'));
const routes = [];
const issues = new Set();
const queryNotes = new Set();
const identities = new Map();
const input = process.argv.includes('--source-examples') ? JSON.parse(fs.readFileSync(0, 'utf8')) : {};
const insertColumns = input.queryScope && require('./insert_columns.cjs')(root);
const insertNotes = new Set();
const examples = input.excerpts || [];
const sourceRecords = new Map(Object.entries(input.records || {}));
const fixedChildren = new Map();

// Observe direct, unconditional inserts only. A new parent ID is the entire list
// of bound parameters; the child contents must come entirely from SQL literals.
function recordFixedChild(route, sql, execution, where, handler) {
  if (!sourceRecords.size || route.method === 'get' || !ts.isExpressionStatement(execution.parent)
      || execution.parent.parent !== handler.body || execution.arguments.length !== 1) return;
  const id = execution.arguments[0];
  if (!ts.isPropertyAccessExpression(id) || id.name.text !== 'lastInsertRowid' || !ts.isIdentifier(id.expression)) return;
  if (!route.queries.some(q => q.newParent === id.expression.text)) return;
  if (handler.body.statements.some(s => s.end <= execution.pos && (ts.isReturnStatement(s) || ts.isThrowStatement(s)))) return;
  const insert = /^\s*insert\s+into\s+(\w+)\s*\([\w\s,]+\)\s*values\s*\((.*)\)\s*;?\s*$/is.exec(sql);
  if (!insert) return;
  // Require one flat value list. Skip expressions, multi-row inserts and placeholders in quoted text.
  const scalar = /\s*('(?:''|[^'])*'|\?|null|[-+]?\d+(?:\.\d+)?)\s*(,|$)/iy;
  const tokens = [];
  let field;
  do {
    field = scalar.exec(insert[2]);
    if (!field) return;
    tokens.push(field[1]);
  } while (field[2]);
  if (tokens.filter(t => t === '?').length !== 1) return;
  for (const token of tokens) {
    if (!token.startsWith("'")) continue;
    const value = token.slice(1, -1).replace(/''/g, "'");
    if (!sourceRecords.has(value)) continue;
    if (!fixedChildren.has(value)) fixedChildren.set(value, []);
    fixedChildren.get(value).push({table: insert[1], url: route.url, where});
  }
}

function reviewExcerpt(node, source, file) {
  if (!ts.isPropertyAssignment(node) || !['excerpt', 'snippet'].includes(node.name.text)) return;
  const call = node.initializer;
  if (!ts.isCallExpression(call) || !ts.isPropertyAccessExpression(call.expression)
      || !['slice', 'substring'].includes(call.expression.name.text) || call.arguments.length !== 2) return;
  const [start, end] = call.arguments;
  if (!ts.isNumericLiteral(start) || Number(start.text) !== 0 || !ts.isNumericLiteral(end)) return;
  const receiver = call.expression.expression;
  const field = ts.isPropertyAccessExpression(receiver) ? receiver.name.text : ts.isIdentifier(receiver) ? receiver.text : '';
  const limit = Number(end.text);
  if (!Number.isInteger(limit) || limit <= 0) return;
  const sample = examples.find(({field: key, value}) => key === field &&
    /\p{L}$/u.test(value.slice(0, limit)) && /^\p{L}/u.test(value.slice(limit)));
  if (sample) {
    const line = source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1;
    issues.add(path.relative(root, file) + ':' + line + ': this ' + node.name.text + ' would cut the ' + sample.requirement +
      ' example ' + field + ' inside a word at offset ' + limit + ' of ' + sample.value.length +
      '. If this route supplies that view, keep the first paragraph unless the source sets a shorter length.');
  }
}

function assignedName(expression) {
  let node = expression;
  while (ts.isAsExpression(node.parent) || ts.isParenthesizedExpression(node.parent)
      || ts.isNonNullExpression(node.parent)) node = node.parent;
  return ts.isVariableDeclaration(node.parent) && ts.isIdentifier(node.parent.name) ? node.parent.name.text : null;
}

// An unconditional rejection of a found row. A nested comparison may accept an identical replay.
function alwaysConflicts(branch) {
  const statements = ts.isBlock(branch) ? [...branch.statements] : [branch];
  if (statements.length === 2 && ts.isReturnStatement(statements[1]) && !statements[1].expression) statements.pop();
  if (statements.length !== 1) return false;
  let value = statements[0].expression;
  while (value && ts.isCallExpression(value) && ts.isPropertyAccessExpression(value.expression)) {
    if (value.expression.name.text === 'status' && value.arguments[0]?.text === '409') return true;
    value = value.expression.expression;
  }
  return false;
}

function inspect(file) {
  const source = ts.createSourceFile(file, fs.readFileSync(file, 'utf8'), ts.ScriptTarget.Latest, true);
  for (const issue of require('./reentrant_state.cjs')(ts, source))
    issues.add(path.relative(root, file) + ':' + issue.line + ': ' + issue.message);
  for (const issue of require('./permission_review.cjs')(ts, source, input.permissions || [], input.editKeys)) {
    const name = path.relative(root, file);
    const note = name + ':' + issue.line + ': ' + issue.message;
    issues.add(note);
    if (input.editKeys) identities.set(note, require('node:crypto').createHash('sha256')
      .update(JSON.stringify([name, issue.identity])).digest('hex'));
  }
  // Include helper functions outside route bodies. Many writes are delegated.
  function reviewWrite(node, method) {
    if (!insertColumns || method !== 'prepare' || insertNotes.size >= 3 || source.parseDiagnostics.length ||
        node.arguments.length !== 1 || !ts.isStringLiteralLike(node.arguments[0])) return;
    const message = insertColumns(node.arguments[0].text);
    if (message) {
      const line = source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1;
      insertNotes.add(path.relative(root, file) + ':' + line + ': ' + message);
    }
  }
  function visit(node) {
    if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression)) {
      const method = node.expression.name.text;
      reviewWrite(node, method);
      const [url, ...args] = node.arguments;
      const handler = args.at(-1);
      if (['get', 'post', 'put', 'patch'].includes(method) && url && ts.isStringLiteralLike(url)
          && url.text.startsWith('/') && handler && (ts.isArrowFunction(handler) || ts.isFunctionExpression(handler))) {
        const route = {method, url: url.text, queries: [], rejected: new Set()};
        const lists = new Set();
        function collect(child) {
          if (examples.length && method === 'get') reviewExcerpt(child, source, file);
          if (ts.isIfStatement(child) && ts.isIdentifier(child.expression) && alwaysConflicts(child.thenStatement))
            route.rejected.add(child.expression.text);
          if (ts.isCallExpression(child) && ts.isPropertyAccessExpression(child.expression)) {
            const call = child.expression.name.text;
            reviewWrite(child, call);
            const arg = child.arguments[0];
            if (arg && call === 'prepare' && ts.isStringLiteralLike(arg)) {
              const line = source.getLineAndCharacterOfPosition(child.getStart(source)).line + 1;
              const execution = child.parent.parent;
              if (ts.isPropertyAccessExpression(child.parent) && ts.isCallExpression(execution)
                  && execution.expression === child.parent) {
                const where = path.relative(root, file) + ':' + line;
                const sql = arg.text.toLowerCase().trim().replace(/\s+/g, ' ');
                const declaration = execution.parent;
                if (input.queryScope && method === 'get' && child.parent.name.text === 'all' && /^select\s/.test(sql)) {
                  let value = execution;
                  while (ts.isAsExpression(value.parent) || ts.isParenthesizedExpression(value.parent))
                    value = value.parent;
                  if (ts.isVariableDeclaration(value.parent) && value.parent.initializer === value
                      && ts.isVariableStatement(value.parent.parent.parent)
                      && value.parent.parent.parent.parent === handler.body && ts.isIdentifier(value.parent.name))
                    lists.add(value.parent.name.text);
                }
                const newParent = ts.isVariableDeclaration(declaration) && ts.isIdentifier(declaration.name) &&
                  declaration.initializer === execution && (declaration.parent.flags & ts.NodeFlags.Const) &&
                  declaration.parent.parent.parent === handler.body && /^insert\s+into\b/.test(sql) &&
                  child.parent.name.text === 'run' ? declaration.name.text : null;
                route.queries.push({sql, op: child.parent.name.text, variable: assignedName(execution),
                  newParent, pos: child.pos, where});
                if (child.parent.name.text === 'run')
                  recordFixedChild(route, arg.text, execution, where, handler);
              }
            }
          }
          ts.forEachChild(child, collect);
        }
        collect(handler.body);
        if (lists.size && queryNotes.size < 3 && !source.parseDiagnostics.length) {
          for (const {key, name, declaration} of require('./query_scope.cjs')(ts, handler, lists)) {
            const line = source.getLineAndCharacterOfPosition(declaration.getStart(source)).line + 1;
            queryNotes.add(path.relative(root, file) + ':' + line + ': GET ' + route.url.slice(0, 100) +
              ' reads query.' + key.slice(0, 50) + ' but the local ' + name.slice(0, 50) +
              ' is only echoed in JSON. If it selects a subset, check helper filtering and compare the returned ' +
              'records across two scopes. Preserve intentional client-side filtering.');
          }
        }
        routes.push(route);
        return;
      }
    }
    ts.forEachChild(node, visit);
  }
  visit(source);
}

function walk(dir) {
  for (const entry of fs.readdirSync(dir, {withFileTypes: true})) {
    const file = path.join(dir, entry.name);
    if (entry.isDirectory()) walk(file);
    else if (entry.isFile() && /\.[jt]s$/.test(file)) inspect(file);
  }
}
walk(path.join(root, 'backend/src'));

// A literal invalidation with no predicate or just an account key is worth
// checking only when the source explicitly limits normal logout to one session.
if (input.localSignOut) {
  const {requirement, text} = input.localSignOut;
  for (const route of routes) {
    if (route.method !== 'post' || !/\/(?:sign|log)[-_]?out\/?$/i.test(route.url)) continue;
    const broad = /^(?:delete from (?:\w+_)?sessions?|update (?:\w+_)?sessions? set (?:(?:is_?)?active\s*=\s*(?:0|false)|revoked\s*=\s*(?:1|true)))(?: where (?:account|user|member)(?:_?id)?\s*=\s*\?)?;?$/;
    const write = route.queries.find(q => q.op === 'run' && broad.test(q.sql));
    if (write) issues.add(write.where + ': Source ' + requirement + ' "' + text + '". POST ' + route.url +
      ' contains a session invalidation ' + (write.sql.includes(' where ') ? 'filtered only by account' : 'without a WHERE clause') +
      '. Verify the affected rows, including called helpers. Check that a second session of the same account ' +
      'and an unrelated account stay signed in. Keep separately required account-wide revocation paths.');
  }
}

for (const [value, writes] of fixedChildren) {
  for (const first of writes) {
    const other = writes.find(w => w.url !== first.url && w.table !== first.table);
    if (!other) continue;
    issues.add(first.where + ' and ' + other.where + ': new rows in ' + first.table + ' and ' +
      other.table + ' both store the same literal from ' + sourceRecords.get(value) +
      '. Each INSERT binds only a new row ID. Try a different input through creation, confirmation and reload. ' +
      'If the result describes the current record, derive its contents from that record. Preserve specified defaults.');
    break;
  }
}

const owners = new Map();
for (const route of routes.filter(r => r.method === 'get')) {
  for (const {sql, op, where} of route.queries) {
    const read = /^select\b[^;]*?\bfrom (\w+) where (?:\w+\.)?((?:owner|account|user|tenant)(?:_?id)?)\s*=\s*\?/.exec(sql);
    if (read && op === 'all') {
      if (!owners.has(read[1])) owners.set(read[1], new Set());
      owners.get(read[1]).add(read[2]);
    }
    const write = /^update (\w+) set (.+?)(?: where |;|$)/.exec(sql);
    if (write && op === 'run') {
      for (const assignment of write[2].split(',')) {
        const column = /^\s*((?:(?:active|current|workflow)_?)?(?:step|phase|stage)(?:_?(?:id|index))?)\s*=/.exec(assignment);
        if (column) issues.add(where + ': GET ' + route.url + ' writes ' + write[1] + '.' + column[1]
          + '. Check fresh entry and reload against the source. If an explicit action advances the flow, persist the transition in that action and keep its entry control reachable after loading.');
      }
    }
  }
}
for (const route of routes.filter(r => r.method === 'post' && r.rejected.size)) {
  for (const insert of route.queries) {
    const table = /^insert(?: or \w+)? into (\w+)\s*\(([^)]+)\)/.exec(insert.sql);
    if (!table || insert.op !== 'run' || !owners.has(table[1])) continue;
    const columns = table[2].split(',').map(c => c.trim());
    for (const {sql, op, pos, variable, where} of route.queries) {
      if (op !== 'get' || pos >= insert.pos || !route.rejected.has(variable)) continue;
      const lookup = /^select\b[^;]*?\bfrom (\w+) where (\w+\s*=\s*\?(?: and \w+\s*=\s*\?)*)(?: limit 1)?;?$/.exec(sql);
      if (!lookup || lookup[1] !== table[1]) continue;
      const fields = lookup[2].split(' and ').map(predicate => predicate.split('=')[0].trim());
      for (const owner of owners.get(table[1])) {
        if (!columns.includes(owner) || !fields.some(f => f !== owner && columns.includes(f))) continue;
        const scope = fields.includes(owner) ? ' within ' + owner : ' without ' + owner;
        issues.add(where + ': POST ' + route.url + ' looks up ' + fields.join(', ') + scope
          + ' and rejects every match with 409. Reads and inserts use ' + owner + '. Check lookup and constraint scope. '
          + 'Replay identical setup and a conflicting payload. If the source permits reuse, return the matching record '
          + 'only when the defining values agree. Preserve required duplicate errors and global identities.');
      }
    }
  }
}
const messages = [...issues, ...insertNotes, ...queryNotes];
process.stdout.write(JSON.stringify(input.editKeys ? {messages, keys:Object.fromEntries(identities)} : messages));
