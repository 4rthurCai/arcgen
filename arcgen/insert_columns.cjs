// Inspect simple literal SQL only. Never execute a generated schema or application module.
const fs = require('node:fs');
const path = require('node:path');

function declarations(sql) {
  // Scan once. A masked string still occupies its token, so a quoted field
  // cannot silently turn its type into a different field name.
  const tokens = /'(?:''|[^'])*'|--[^\n]*|\/\*[\s\S]*?\*\/|\/\*|['"\x60\[\]]/g;
  const parts = [];
  let cursor = 0;
  for (const match of sql.matchAll(tokens)) {
    const token = match[0];
    if (token.length === 1 || token === '/*') return;
    parts.push(sql.slice(cursor, match.index), token[0] === "'" ? '?' : ' ');
    cursor = match.index + token.length;
  }
  const clean = parts.join('') + sql.slice(cursor);
  if (/\*\/|\b(?:alter|drop|trigger|attach|detach)\b/i.test(clean)) return;
  const tables = new Map();
  for (const raw of clean.toLowerCase().split(';')) {
    const statement = raw.trim();
    if (!statement || /^create\s+(?:unique\s+)?index\s+/.test(statement)) continue;
    const create = /^create\s+table\s+(?:if\s+not\s+exists\s+)?([a-z_]\w*)\s*\(([\s\S]+)\)$/.exec(statement);
    if (!create || tables.has(create[1])) return;
    const columns = new Set();
    let depth = 0, start = 0;
    const body = create[2] + ',';
    for (let i = 0; i < body.length; i++) {
      if (body[i] === '(') depth++;
      if (body[i] === ')') {
        depth--;
        if (depth < 0) return;
      }
      if (body[i] !== ',' || depth !== 0) continue;
      const field = body.slice(start, i).trim();
      start = i + 1;
      if (/^(?:constraint\s|primary\s+key\s*\(|foreign\s+key\s*\(|unique\s*\(|check\s*\()/.test(field))
        continue;
      const first = /^([a-z_]\w*)(?:\s|$)/.exec(field);
      if (!first || columns.has(first[1])) return;
      columns.add(first[1]);
    }
    if (depth || !columns.size) return;
    tables.set(create[1], columns);
  }
  return tables;
}

function readTables(schema) {
  const stat = fs.lstatSync(schema);
  if (!stat.isFile() || stat.size > 256 * 1024 || fs.realpathSync(schema) !== schema) return;
  const fd = fs.openSync(schema, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW | fs.constants.O_NONBLOCK);
  try {
    const opened = fs.fstatSync(fd);
    if (!opened.isFile() || opened.dev !== stat.dev || opened.ino !== stat.ino || opened.size !== stat.size) return;
    const bytes = Buffer.alloc(stat.size + 1);
    if (fs.readSync(fd, bytes) !== stat.size) return;
    return declarations(bytes.toString('utf8', 0, stat.size));
  } finally {
    fs.closeSync(fd);
  }
}

module.exports = function insertColumns(root) {
  let tables;
  try { tables = readTables(path.join(root, 'backend/src/db/tables/schema.sql')); }
  catch { return; }
  if (!tables?.size) return;
  return sql => {
    const insert = /^\s*insert\s+(?:or\s+(?:ignore|replace|abort|fail|rollback)\s+)?into\s+([a-z_]\w*)\s*\(([\w,\s]+)\)\s*(?:values|select)\b/i.exec(sql);
    if (!insert) return;
    const known = tables.get(insert[1].toLowerCase());
    if (!known) return;
    const names = insert[2].split(',').map(s => s.trim());
    if (!names.every(name => /^[a-z_]\w*$/i.test(name))) return;
    const missing = names.filter(name => !known.has(name.toLowerCase())
      && !/^(?:rowid|_rowid_|oid)$/i.test(name));
    if (missing.length) return 'INSERT into ' + insert[1].slice(0, 80) + ' names ' +
      missing.slice(0, 3).map(s => s.slice(0, 80)).join(', ') +
      ' absent from its CREATE TABLE in schema.sql. Verify the write on a fresh database, including any migrations.';
  };
};
