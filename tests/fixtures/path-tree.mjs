import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';

const [file, mode] = process.argv.slice(2);
const {findFilePathConflict: conflict, InvalidFilePathError} = await import(pathToFileURL(file));

if (mode === 'examples') {
  assert.equal(conflict('folder/item', []), null);
  assert.deepEqual(conflict('folder/item', ['folder/item']), {kind: 'same', path: 'folder/item'});
  assert.deepEqual(conflict('folder/item', ['folder']), {kind: 'ancestor', path: 'folder'});
  assert.deepEqual(conflict('folder', ['folder/item']), {kind: 'descendant', path: 'folder/item'});
  assert.equal(conflict('folder', ['folders', 'folder-old/item', 'folder_1/item']), null);
  for (const [a, b] of [['rates_2026', 'ratesX2026'], ['50% off', '50 percent off'],
    ['Report', 'report'], ['\u00e9', 'e\u0301'], ['x%2Fy', 'x/y'], ['x\\y', 'x/y']]) {
    assert.equal(conflict(a, [b, b + '/item']), null, `${a} is literal`);
    assert.deepEqual(conflict(a, [a + '/item']), {kind: 'descendant', path: a + '/item'});
    assert.deepEqual(conflict(a + '/item', [a]), {kind: 'ancestor', path: a});
  }
  for (const path of [' ', ' a ', '.hidden', 'a..b', '\\', 'x%00y', 'emoji-\u{1f680}', '__proto__', 'constructor']) {
    assert.deepEqual(conflict(path, [path]), {kind: 'same', path});
  }
  const input = Object.freeze(['folder/item', 'peer']);
  assert.deepEqual(conflict('folder', input), {kind: 'descendant', path: 'folder/item'});
  assert.deepEqual(input, ['folder/item', 'peer']);
  assert.deepEqual(conflict('folder', new Set(input)), {kind: 'descendant', path: 'folder/item'});
} else if (mode === 'oracle') {
  // Independent representation: store each existing leaf in a segment trie,
  // then walk candidate segments. No string prefix matching in the oracle.
  const node = () => ({children: new Map(), leaf: null});
  function expected(candidate, existing) {
    const root = node();
    let current = root;
    for (const segment of existing.split('/')) {
      if (!current.children.has(segment)) current.children.set(segment, node());
      current = current.children.get(segment);
    }
    current.leaf = existing;
    current = root;
    for (const segment of candidate.split('/')) {
      if (current.leaf !== null) return {kind: 'ancestor', path: current.leaf};
      current = current.children.get(segment);
      if (!current) return null;
    }
    if (current.leaf !== null) return {kind: 'same', path: current.leaf};
    while (current.leaf === null) current = current.children.values().next().value;
    return {kind: 'descendant', path: current.leaf};
  }
  const alphabet = ['a', 'aa', 'a_', 'a%', '\u00e9', 'e\u0301'];
  const paths = [...alphabet];
  for (const a of alphabet) for (const b of alphabet) {
    paths.push(`${a}/${b}`);
    for (const c of alphabet) paths.push(`${a}/${b}/${c}`);
  }
  let comparisons = 0;
  for (const a of paths) for (const b of paths) {
    assert.deepEqual(conflict(a, [b]), expected(a, b));
    comparisons++;
  }
  for (let index = 0; index < paths.length; index++) {
    const candidates = [paths[(index + 1) % paths.length], paths[index], 'a', paths[(index + 7) % paths.length]];
    const before = [...candidates];
    const want = candidates.map(path => expected(paths[index], path)).find(Boolean) ?? null;
    assert.deepEqual(conflict(paths[index], candidates), want);
    assert.deepEqual(candidates, before);
  }
  function* stopAfterConflict() {
    yield 'other';
    yield 'a';
    throw new Error('Entries after a conflict must not be visited');
  }
  assert.deepEqual(conflict('a/item', stopAfterConflict()), {kind: 'ancestor', path: 'a'});
  console.log(`${comparisons} pairwise segment-trie comparisons and ${paths.length} ordered collections passed`);
} else if (mode === 'validation') {
  const invalid = ['', '/', '/a', 'a/', 'a//b', '.', '..', 'a/./b', 'a/../b', 'a\0b', null, 0, {}, ['a']];
  for (const path of invalid) {
    assert.throws(() => conflict(path, []), InvalidFilePathError);
    assert.throws(() => conflict('candidate', [path]), InvalidFilePathError);
  }
  assert.throws(() => conflict('candidate', ['unrelated', 'bad//path']), InvalidFilePathError);
  assert.deepEqual(conflict('candidate', ['candidate', 'bad//path']), {kind: 'same', path: 'candidate'});
  assert.equal(conflict('literal%2Fpart', ['literal/part']), null);
  assert.equal(conflict('a\\..\\b', ['b']), null);
  for (const paths of ['notes', new String('notes')]) {
    assert.throws(() => conflict('notes', paths), /collection of paths/);
    assert.throws(() => conflict('n/private', paths), /collection of paths/);
  }
} else if (mode === 'database') {
  const require = createRequire(pathToFileURL(file));
  const Database = require('better-sqlite3');
  const db = new Database(':memory:');
  try {
    db.exec(`CREATE TABLE files(space TEXT, path TEXT, body TEXT, PRIMARY KEY(space,path));
      CREATE TABLE changes(id INTEGER PRIMARY KEY, space TEXT, path TEXT);
      CREATE TABLE spaces(name TEXT PRIMARY KEY, head INTEGER);
      INSERT INTO spaces VALUES ('one', 0), ('two', 0);`);
    const insert = db.transaction((space, path, body, editing = false, fail = false) => {
      const names = db.prepare('SELECT path FROM files WHERE space=? ORDER BY path').pluck().all(space);
      const found = conflict(path, names);
      if (found && !(editing && found.kind === 'same')) throw new Error('Conflict');
      if (editing && !names.includes(path)) throw new Error('Missing edit target');
      db.prepare('INSERT OR REPLACE INTO files VALUES (?, ?, ?)').run(space, path, body);
      const id = db.prepare('INSERT INTO changes(space,path) VALUES (?,?)').run(space, path).lastInsertRowid;
      db.prepare('UPDATE spaces SET head=? WHERE name=?').run(id, space);
      if (fail) throw new Error('Simulated write failure');
    });
    const snapshot = () => ({files: db.prepare('SELECT * FROM files ORDER BY space,path').all(),
      changes: db.prepare('SELECT * FROM changes ORDER BY id').all(),
      spaces: db.prepare('SELECT * FROM spaces ORDER BY name').all()});
    insert('one', 'archive/item.txt', 'kept child');
    insert('one', 'record', 'kept parent');
    for (const path of ['archive', 'record/item.txt', 'record']) {
      const before = snapshot();
      assert.throws(() => insert('one', path, 'rejected'), /Conflict/);
      assert.deepEqual(snapshot(), before);
    }
    insert('one', 'archive-old', 'near prefix');
    insert('one', 'ratesX2026/item.txt', 'different directory');
    insert('one', 'rates_2026', 'literal underscore');
    insert('one', '50 percent/item.txt', 'different name');
    insert('one', '50%', 'literal percent');
    insert('two', 'archive', 'another namespace');
    insert('two', 'record/item.txt', 'another namespace');
    const otherBefore = db.prepare('SELECT * FROM files WHERE space=? ORDER BY path').all('two');
    insert('one', 'record', 'updated', true);
    assert.equal(db.prepare('SELECT body FROM files WHERE space=? AND path=?').pluck().get('one', 'record'), 'updated');
    assert.deepEqual(db.prepare('SELECT * FROM files WHERE space=? ORDER BY path').all('two'), otherBefore);
    const before = snapshot();
    assert.throws(() => insert('one', 'record', 'rolled back', true, true), /Simulated write failure/);
    assert.deepEqual(snapshot(), before);
  } finally { db.close(); }
} else { throw new Error(`Unknown control ${mode}`); }
