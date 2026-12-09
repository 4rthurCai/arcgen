import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';

const { diffLines, DiffLimitError, DIFF_LIMITS } = await import(pathToFileURL(process.argv[2]).href);
const { compareText } = await import(new URL('../routes/comparison.js', pathToFileURL(process.argv[2])));
const caseName = process.argv[3];

// Independent tokenization: split on LF, then restore real separators, omitting
// only the phantom trailing part. Do not share the production scanner or IDs.
function lines(text) {
  if (!text) return [];
  const parts = text.split('\n');
  const last = parts.pop();
  return [...parts.map(part => part + '\n'), ...(last ? [last] : [])];
}

// Deliberately simple LCS dynamic programming, used only on tiny inputs. This
// oracle has no Myers frontier, traceback, shared-prefix or shared-suffix logic.
function minimum(a, b) {
  const table = Array.from({ length: a.length + 1 }, () => Array(b.length + 1).fill(0));
  for (let i = 1; i <= a.length; i++) for (let j = 1; j <= b.length; j++) {
    table[i][j] = a[i - 1] === b[j - 1] ? table[i - 1][j - 1] + 1
      : Math.max(table[i - 1][j], table[i][j - 1]);
  }
  return { additions: b.length - table[a.length][b.length], deletions: a.length - table[a.length][b.length] };
}

function verify(a, b, expected = minimum(lines(a), lines(b))) {
  const result = diffLines(a, b);
  assert.deepEqual({ additions: result.additions, deletions: result.deletions }, expected, JSON.stringify({ a, b }));
  const before = [], after = [];
  let inserted = 0, deleted = 0, previous;
  for (const chunk of result.chunks) {
    assert(['equal', 'insert', 'delete'].includes(chunk.kind));
    assert(chunk.lines.length > 0);
    assert.notEqual(previous, chunk.kind, 'adjacent chunks must be coalesced');
    for (const line of chunk.lines) {
      assert.equal(typeof line, 'string');
      assert(line.length > 0, 'a real blank line contains its separator');
      assert.deepEqual(lines(line), [line], 'chunks contain individual physical lines');
      if (chunk.kind !== 'insert') before.push(line);
      if (chunk.kind !== 'delete') after.push(line);
    }
    if (chunk.kind === 'insert') inserted += chunk.lines.length;
    if (chunk.kind === 'delete') deleted += chunk.lines.length;
    previous = chunk.kind;
  }
  assert.deepEqual(before, lines(a));
  assert.deepEqual(after, lines(b));
  assert.deepEqual({ additions: inserted, deletions: deleted }, expected);
  return result;
}

if (caseName === 'examples') {
  for (const [a, b, additions, deletions] of [
    ['', '', 0, 0], ['', '\n', 1, 0], ['\n', '', 0, 1],
    ['Pine\nCedar\n', 'Oak\nPine\nCedar\n', 1, 0],
    ['North\nNorth\nSouth\n', 'North\nSouth\n', 0, 1],
    ['One\nTwo\nThree', 'One\nChanged\nThree', 1, 1],
    ['One\nTwo\nThree', '', 0, 3], ['', 'One\n\nThree', 3, 0],
    ['Line', 'Line\n', 1, 1], ['Line\r\n', 'Line\n', 1, 1],
    ['A\rB', 'A\nB', 2, 1], [' A\n', 'A\n', 1, 1],
    ['\t\n\n', '\n\t\n', 1, 1], ['é\n', 'e\u0301\n', 1, 1],
    ['雪\n🐈\n', '雪\n🐈\n\n', 1, 0], ['\0\n', '\0\n', 0, 0],
    ['first\nsame\nlast', 'same\nfirst\nlast', 1, 1],
  ]) verify(a, b, { additions, deletions });
  assert.deepEqual(compareText('top\nbottom', 'top\ncenter\nbottom'), diffLines('top\nbottom', 'top\ncenter\nbottom'));
  for (const value of [null, undefined, 1, {}, ['A']]) {
    assert.throws(() => diffLines(value, ''), TypeError);
    assert.throws(() => diffLines('', value), TypeError);
  }
} else if (caseName === 'oracle') {
  const texts = new Set(['']);
  let level = [''];
  for (let size = 1; size <= 5; size++) {
    level = level.flatMap(prefix => ['x\n', 'y\n', '\n'].map(line => prefix + line));
    for (const text of level) { texts.add(text); texts.add(text.slice(0, -1)); }
  }
  const values = [...texts];
  let count = 0;
  for (const a of values) for (const b of values) { verify(a, b); count++; }
  // Deterministic mixed content also exercises overlapping prefixes/suffixes,
  // repeated lines, CRLF, partial last lines and Unicode at varied lengths.
  let state = 7829;
  function next() { state = (Math.imul(state, 1664525) + 1013904223) >>> 0; return state; }
  const atoms = ['x\n', 'y\n', '\n', '雪\r\n', '  \n', '\0\n'];
  function text() {
    const n = next() % 18;
    let value = Array.from({ length: n }, () => atoms[next() % atoms.length]).join('');
    if (next() % 2) value = value.replace(/\n$/, '');
    return value;
  }
  for (let i = 0; i < 2000; i++) { verify(text(), text()); count++; }
  console.log(`Verified ${count} comparisons against independent LCS and reconstruction`);
} else if (caseName === 'large') {
  const original = Array.from({ length: 12000 }, (_, i) => `record-${i}\n`);
  verify(original.join(''), original.join(''), { additions: 0, deletions: 0 });
  const changed = original.slice();
  changed[20] = 'replacement\n';
  changed.splice(7000, 0, 'new line\n');
  changed.splice(10000, 1);
  verify(original.join(''), changed.join(''), { additions: 2, deletions: 2 });
  verify('a\n'.repeat(22000), 'b\n'.repeat(22000), { additions: 22000, deletions: 22000 });
  verify('', '\n'.repeat(DIFF_LIMITS.lines), { additions: DIFF_LIMITS.lines, deletions: 0 });
  // Byte-heavy lines need constant-size comparisons within the path search.
  const long = 'q'.repeat(6000);
  verify(`${long}a\n${long}b\n`, `${long}c\n${long}a\n${long}b\n`, { additions: 1, deletions: 0 });
} else if (caseName === 'limits') {
  function limited(a, b, name) {
    assert.throws(() => diffLines(a, b), error => error instanceof DiffLimitError && error.message.includes(name));
  }
  limited('x'.repeat(DIFF_LIMITS.codeUnits), 'y', 'codeUnits');
  limited('\n'.repeat(DIFF_LIMITS.lines), '\n', 'lines');
  limited('\n'.repeat(DIFF_LIMITS.lines + 1), '', 'lines');
  const distinct = Array.from({ length: 1700 }, (_, i) => `L${i}\n`);
  limited(distinct.join(''), distinct.slice().reverse().join(''), 'traceCells');
  const repeated = Array.from({ length: 25000 }, (_, i) => i % 2 ? 'b\n' : 'a\n');
  const interrupted = repeated.map((line, i) => i % 41 ? line : 'X\n');
  limited(repeated.join('') + 'L', interrupted.join('') + 'R', 'work');
  verify('u'.repeat(DIFF_LIMITS.codeUnits), '', { additions: 0, deletions: 1 });
  // Failed calls retain no global search state and never yield a partial result.
  verify('small\ntext\n', 'small\nnew\ntext\n', { additions: 1, deletions: 0 });
  assert(Object.isFrozen(DIFF_LIMITS));
} else throw new Error(`Unknown case ${caseName}`);
