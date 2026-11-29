// Review Express handlers without importing the generated server.
const fs = require('node:fs');
const path = require('node:path');
const root = path.resolve(process.argv[2]);
const ts = require(path.join(root, 'node_modules/typescript'));
const routes = [];
const issues = new Set();
const examples = process.argv.includes('--excerpt-examples') ? JSON.parse(fs.readFileSync(0, 'utf8')) : [];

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
  function visit(node) {
    if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression)) {
      const method = node.expression.name.text;
      const [url, ...args] = node.arguments;
      const handler = args.at(-1);
      if (['get', 'post', 'put', 'patch'].includes(method) && url && ts.isStringLiteralLike(url)
          && url.text.startsWith('/') && handler && (ts.isArrowFunction(handler) || ts.isFunctionExpression(handler))) {
        const route = {method, url: url.text, queries: [], rejected: new Set()};
        function collect(child) {
          if (examples.length && method === 'get') reviewExcerpt(child, source, file);
          if (ts.isIfStatement(child) && ts.isIdentifier(child.expression) && alwaysConflicts(child.thenStatement))
            route.rejected.add(child.expression.text);
          if (ts.isCallExpression(child) && ts.isPropertyAccessExpression(child.expression)) {
            const call = child.expression.name.text;
            const arg = child.arguments[0];
            if (arg && call === 'prepare' && ts.isStringLiteralLike(arg)) {
              const line = source.getLineAndCharacterOfPosition(child.getStart(source)).line + 1;
              const execution = child.parent.parent;
              if (ts.isPropertyAccessExpression(child.parent) && ts.isCallExpression(execution)
                  && execution.expression === child.parent) {
                route.queries.push({sql: arg.text.toLowerCase().trim().replace(/\s+/g, ' '),
                  op: child.parent.name.text, variable: assignedName(execution), pos: child.pos,
                  where: path.relative(root, file) + ':' + line});
              }
            }
          }
          ts.forEachChild(child, collect);
        }
        collect(handler.body);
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
process.stdout.write(JSON.stringify([...issues]));
