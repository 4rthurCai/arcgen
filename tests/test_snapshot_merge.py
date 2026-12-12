"""Three-way merge controls for compiler-owned immutable key/value snapshots."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from arcgen import build_context, free_scaffold, scaffold
from arcgen.agent_tools import Tools
from arcgen.requirements import Requirement, Tree


MODULE = 'backend/src/lib/snapshot.ts'


class SnapshotTest(unittest.TestCase):
    def test_only_relevant_builds_receive_the_helper_contract(self):
        root = Requirement('D', 'Documents', 'Merge changes between versions and report conflicts.', None)
        tree = Tree('D', {'D': root})
        hint = 'mergeSnapshots('
        self.assertIn(hint, build_context.render_free(tree, {}))
        self.assertNotIn(hint, build_context.revision_context(tree, snapshot_helper=False))
        root.text = 'Display versions and highlight scheduling conflicts. Merge cells.'
        self.assertNotIn(hint, build_context.render_free(tree, {}))
        with TemporaryDirectory() as temp:
            app = Path(temp)
            shutil.copytree(free_scaffold.TEMPLATE, app, dirs_exist_ok=True)
            spec = free_scaffold.spec(tree)
            scaffold.write(app, spec)
            tools = Tools(app, spec, tree, {}, lambda: 600)
            self.assertEqual(tools.path(MODULE).read_bytes(), (free_scaffold.TEMPLATE / MODULE).read_bytes())
            with self.assertRaisesRegex(ValueError, 'Read-only'):
                tools.path(MODULE, write=True)

    @unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1' and os.getenv('ARC_TEST_APP_MODULES'),
                         'uses the installed TypeScript compiler')
    def test_exhaustive_scalar_states_and_multi_key_conflicts(self):
        with TemporaryDirectory() as temp:
            app = Path(temp)
            shutil.copytree(free_scaffold.TEMPLATE, app, dirs_exist_ok=True)
            (app / 'node_modules').symlink_to(Path(os.environ['ARC_TEST_APP_MODULES']).resolve())
            scaffold.write(app, free_scaffold.spec(Tree('D', {'D': Requirement('D', 'Documents', '', None)})))
            (app / 'backend/src/routes/demo.ts').write_text("""
import { mergeSnapshots } from '../lib/snapshot.js';
export function reconcile(a: Map<string, string>, b: Map<string, string>, c: Map<string, string>) {
  const result = mergeSnapshots(a, b, c);
  return result.ok === false ? result.conflicts : result.merged;
}
""")
            build = subprocess.run(['node', 'node_modules/typescript/bin/tsc', '-p', 'backend/tsconfig.json'],
                                   cwd=app, capture_output=True, text=True, timeout=40)
            self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
            probe = subprocess.run(['node', '--input-type=module', '-e', """
import assert from 'node:assert/strict';
import {mergeSnapshots} from './backend/dist/lib/snapshot.js';
const missing = Symbol();
const states = [missing, undefined, null, false, '', 0, -0, NaN, 'old', 'new'];
const map = v => new Map(v === missing ? [] : [['x', v]]);
for (const a of states) for (const b of states) for (const c of states) {
  const inputs = [map(a), map(b), map(c)];
  const result = mergeSnapshots(...inputs);
  const left = !Object.is(a, b), right = !Object.is(a, c);
  if (left && right && !Object.is(b, c)) {
    assert.deepEqual(result, {ok:false, conflicts:['x']});
  } else {
    assert.deepEqual(result, {ok:true, merged:map(left ? b : c)});
    assert(!inputs.includes(result.merged));
  }
  assert.deepEqual(inputs, [map(a), map(b), map(c)]);
}
const src = new Map([['a', 1], ['b', 2], ['obsolete', 0]]);
const dst = new Map([['a', 3], ['b', 2], ['local', 4]]);
const incoming = new Map([['a', 1], ['b', 5], ['obsolete', 0], ['__proto__', 6]]);
assert.deepEqual(mergeSnapshots(src,dst,incoming).merged,
  new Map([['a',3],['b',5],['local',4],['__proto__',6]]));
incoming.delete('a');
incoming.set('local', 7);
assert.deepEqual(mergeSnapshots(src,dst,incoming), {ok:false, conflicts:['a','local']});
const value = {n:1};
const result = mergeSnapshots(new Map(), map(value), map({n:1}), (a,b) => a.n === b.n);
assert.equal(result.merged.get('x'), value);
"""], cwd=app, capture_output=True, text=True, timeout=20)
            self.assertEqual(probe.returncode, 0, probe.stdout + probe.stderr)
