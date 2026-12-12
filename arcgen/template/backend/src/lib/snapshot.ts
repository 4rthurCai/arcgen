/** Three-way merge of complete key/value snapshots with independent, atomic values.
 * Missing keys mean deletion, distinct from any present value including undefined.
 * Values are shared by reference. Use immutable values and a pure equivalence test.
 * Resolve relationships between keys, history, eligibility and persistence in the caller.
 */
export type SnapshotMerge<K, V> =
  | { ok: true; merged: Map<K, V> }
  | { ok: false; conflicts: K[] };

export function mergeSnapshots<K, V>(
  base: ReadonlyMap<K, V>,
  destination: ReadonlyMap<K, V>,
  incoming: ReadonlyMap<K, V>,
  equal: (left: V, right: V) => boolean = Object.is,
): SnapshotMerge<K, V> {
  function same(left: ReadonlyMap<K, V>, right: ReadonlyMap<K, V>, key: K): boolean {
    if (!left.has(key)) return !right.has(key);
    return right.has(key) && equal(left.get(key)!, right.get(key)!);
  }

  const merged = new Map(destination);
  const conflicts: K[] = [];
  // A destination-only addition needs no reconciliation.
  const keys = new Set(base.keys());
  for (const key of incoming.keys()) keys.add(key);
  for (const key of keys) {
    if (same(incoming, base, key) || same(incoming, destination, key)) continue;
    if (!same(destination, base, key)) {
      conflicts.push(key);
    } else if (incoming.has(key)) {
      merged.set(key, incoming.get(key)!);
    } else {
      merged.delete(key);
    }
  }
  return conflicts.length ? { ok: false, conflicts } : { ok: true, merged };
}
