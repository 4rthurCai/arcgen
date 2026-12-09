// Pure, exact line comparison. Callers own file/revision identity and persistence.
export type LineChunk = { kind: 'equal' | 'insert' | 'delete'; lines: string[] };
export type LineDiff = { chunks: LineChunk[]; additions: number; deletions: number };

// Combined input sizes and cumulative search work/traceback storage per call.
export const DIFF_LIMITS = Object.freeze({ codeUnits: 4_000_000, lines: 100_000,
  traceCells: 1_000_000, work: 8_000_000 });

export class DiffLimitError extends Error {
  constructor(limit: keyof typeof DIFF_LIMITS) {
    super(`Line diff exceeds ${limit} limit (${DIFF_LIMITS[limit]})`);
    this.name = 'DiffLimitError';
  }
}

function splitLines(text: string, remaining: number): string[] {
  const lines: string[] = [];
  for (let start = 0; start < text.length;) {
    if (lines.length >= remaining) throw new DiffLimitError('lines');
    const newline = text.indexOf('\n', start);
    const end = newline < 0 ? text.length : newline + 1;
    lines.push(text.slice(start, end));
    start = end;
  }
  return lines;
}

function append(chunks: LineChunk[], kind: LineChunk['kind'], lines: string[]): void {
  if (!lines.length) return;
  const last = chunks[chunks.length - 1];
  if (last?.kind === kind) {
    for (const line of lines) last.lines.push(line);
  } else chunks.push({ kind, lines });
}

// x immediately after an insertion/deletion, excluding paths outside the grid.
function predecessors(previous: Int32Array, index: number, k: number, n: number, m: number): [number, number] {
  let insert = index < previous.length ? previous[index] : -1;
  let remove = index > 0 && previous[index - 1] >= 0 ? previous[index - 1] + 1 : -1;
  if (insert >= 0 && (insert - k < 1 || insert - k > m)) insert = -1;
  if (remove > n) remove = -1;
  return [insert, remove];
}

function middle(a: string[], b: string[], left: Uint32Array, right: Uint32Array,
                start: number, endA: number, endB: number): LineChunk[] {
  const n = endA - start, m = endB - start;
  if (!n) return m ? [{ kind: 'insert', lines: b.slice(start, endB) }] : [];
  if (!m) return [{ kind: 'delete', lines: a.slice(start, endA) }];
  const shared = new Set(left.subarray(start, endA));
  if (!right.subarray(start, endB).some(id => shared.has(id))) {
    return [{ kind: 'delete', lines: a.slice(start, endA) },
      { kind: 'insert', lines: b.slice(start, endB) }];
  }

  // Myers shortest insert/delete path. Compact depth d holds d+1 diagonals;
  // we never clone an input-length frontier for each depth. Traceback is bounded.
  const trace: Int32Array[] = [];
  let cells = 0, work = 0;
  for (let depth = 0; depth <= n + m; depth++) {
    cells += depth + 1;
    if (cells > DIFF_LIMITS.traceCells) throw new DiffLimitError('traceCells');
    const current = new Int32Array(depth + 1).fill(-1);
    const previous = trace[depth - 1];
    trace.push(current);
    for (let index = 0; index <= depth; index++) {
      if (++work > DIFF_LIMITS.work) throw new DiffLimitError('work');
      const k = 2 * index - depth;
      const [insert, remove] = depth ? predecessors(previous, index, k, n, m) : [0, -1];
      let x = Math.max(insert, remove);
      if (x < 0) continue;
      let y = x - k;
      while (x < n && y < m) {
        if (++work > DIFF_LIMITS.work) throw new DiffLimitError('work');
        if (left[start + x] !== right[start + y]) break;
        x++; y++;
      }
      current[index] = x;
      if (x !== n || y !== m) continue;

      const reversed: LineChunk[] = [];
      for (let d = depth; d > 0; d--) {
        const diagonal = x - y, i = (diagonal + d) / 2;
        const [down, across] = predecessors(trace[d - 1], i, diagonal, n, m);
        const inserted = down >= across;
        const previousX = inserted ? down : across - 1;
        const previousY = previousX - (diagonal + (inserted ? 1 : -1));
        const snakeX = previousX + (inserted ? 0 : 1);
        append(reversed, 'equal', a.slice(start + snakeX, start + x));
        append(reversed, inserted ? 'insert' : 'delete',
          [inserted ? b[start + previousY] : a[start + previousX]]);
        x = previousX; y = previousY;
      }
      append(reversed, 'equal', a.slice(start, start + x));
      // Reverse chunks, not lines: adjacent edit chunks were discovered backwards.
      for (const chunk of reversed) {
        if (chunk.kind !== 'equal') chunk.lines.reverse();
      }
      return reversed.reverse();
    }
  }
  throw new Error('Line diff search did not reach its endpoint');
}

/** Exact shortest whole-line insert/delete script, with counts from that script.
 * Lines end at LF and INCLUDE their terminator, including CR in CRLF. Empty text
 * has zero lines; a final LF adds no phantom line. Whitespace, blank/repeated
 * lines and Unicode remain literal, so an EOL-only change is a replacement.
 * Several shortest scripts may exist; chunks are not persistent line identities.
 * File absence, renames, revisions, permissions and storage belong to the caller.
 * Throws DiffLimitError when a public DIFF_LIMITS bound is exceeded, never returns
 * an approximate diff. Limits concern this comparison, not application policy.
 */
export function diffLines(base: string, compare: string): LineDiff {
  if (typeof base !== 'string' || typeof compare !== 'string') throw new TypeError('Line diff requires two strings');
  if (base.length + compare.length > DIFF_LIMITS.codeUnits) throw new DiffLimitError('codeUnits');
  const a = splitLines(base, DIFF_LIMITS.lines);
  const b = splitLines(compare, DIFF_LIMITS.lines - a.length);
  // Intern exact strings once so the search compares constant-size identities,
  // not repeated scans of long, almost equal lines.
  const ids = new Map<string, number>();
  const encode = (lines: string[]) => Uint32Array.from(lines, line => {
    let id = ids.get(line);
    if (id === undefined) { id = ids.size; ids.set(line, id); }
    return id;
  });
  const left = encode(a), right = encode(b);
  let start = 0, endA = a.length, endB = b.length;
  while (start < endA && start < endB && left[start] === right[start]) start++;
  while (endA > start && endB > start && left[endA - 1] === right[endB - 1]) { endA--; endB--; }
  const chunks: LineChunk[] = [];
  append(chunks, 'equal', a.slice(0, start));
  for (const chunk of middle(a, b, left, right, start, endA, endB)) append(chunks, chunk.kind, chunk.lines);
  append(chunks, 'equal', a.slice(endA));
  let additions = 0, deletions = 0;
  for (const chunk of chunks) {
    if (chunk.kind === 'insert') additions += chunk.lines.length;
    if (chunk.kind === 'delete') deletions += chunk.lines.length;
  }
  return { chunks, additions, deletions };
}
