"""Advisory evidence for suspended calls that read overwritten lexical state."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from arcgen import checks


READER = '''export function expand(templates, key) {
  let input = '', offset = 0;
  function load(name) { return read(templates[name]); }
  function read(value) {
    input = value;
    offset = 0;
    const open = input.indexOf('{', offset);
    if (open < 0) return input;
    const close = input.indexOf('}', open);
    const before = input.slice(0, open);
    const name = input.slice(open + 1, close);
    offset = close + 1;
    const child = load(name);
    return before + child + input.slice(offset);
  }
  return load(key);
}
'''


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached TypeScript')
class ReentrantStateTest(unittest.TestCase):
    def setUp(self):
        self.modules = os.getenv('ARC_TEST_APP_MODULES')
        if not self.modules:
            self.skipTest('provide cached ARC_TEST_APP_MODULES')
        self.modules = str(Path(self.modules).resolve())

    def inspect(self, sources):
        script = '''const fs=require('fs'),vm=require('vm');
const ts=require(process.argv[1]+'/typescript');
const review=require(process.argv[2]);
const results=JSON.parse(fs.readFileSync(0,'utf8')).map(([name,text,execute])=>{
  const source=ts.createSourceFile('reader.ts',text,ts.ScriptTarget.Latest,true);
  const issues=review(ts,source);
  let value;
  if(execute) {
    const code=ts.transpileModule(text,{compilerOptions:{module:ts.ModuleKind.CommonJS,
      target:ts.ScriptTarget.ES2022}}).outputText;
    const context={exports:{}};
    vm.runInNewContext(code,context,{timeout:1000});
    value=context.exports.expand({outer:'left {middle} right',middle:'< {leaf} >',leaf:'core'},'outer');
  }
  return [name,{issues,value}];
});
process.stdout.write(JSON.stringify(Object.fromEntries(results)));'''
        result = subprocess.run(['node', '-e', script, self.modules,
            str(Path('arcgen/reentrant_state.cjs').resolve())], input=json.dumps(sources),
            text=True, capture_output=True, timeout=20, check=True)
        return json.loads(result.stdout)

    def test_nested_reader_loses_outer_suffix_and_call_local_or_restored_state_preserves_it(self):
        local = READER.replace("  let input = '', offset = 0;\n", '').replace(
            'input = value;\n    offset = 0;', 'const input = value;\n    let offset = 0;')
        restored = READER.replace('    input = value;',
            '    const previousInput = input, previousOffset = offset;\n    input = value;').replace(
            "    const open =", "    try {\n    const open =").replace(
            '    return before + child + input.slice(offset);',
            '    return before + child + input.slice(offset);\n'
            '    } finally { input = previousInput; offset = previousOffset; }')
        snapshot = READER.replace('    const child = load(name);',
            '    const tail = input.slice(offset);\n    const child = load(name);').replace(
            'return before + child + input.slice(offset);', 'return before + child + tail;')
        found = self.inspect([(name, text, True) for name, text in [
            ('shared', READER), ('local', local), ('restored', restored), ('snapshot', snapshot)]])
        self.assertEqual(found['shared']['value'], 'left < corecorecore')
        self.assertEqual(len(found['shared']['issues']), 1)
        self.assertIn('input, offset', found['shared']['issues'][0]['message'])
        self.assertIn('after returning', found['shared']['issues'][0]['message'])
        for name in ('local', 'restored', 'snapshot'):
            self.assertEqual(found[name]['value'], 'left < core > right', name)
            self.assertEqual(found[name]['issues'], [], name)

    def test_tail_calls_shadowing_nonrecursive_and_accumulated_state_are_not_guessed(self):
        sources = [
            ('acyclic', READER.replace('return read(templates[name]);', 'return templates[name];')),
            ('shadowed call', READER.replace('    const child = load(name);',
                '    function load(name) { return name; }\n    const child = load(name);')),
            ('tail call', '''function outer(){let input='';
                function read(value){input=value; if(value) return load(); return input;}
                function load(){return read('');} return read('x');}'''),
            ('accumulator', '''function outer(){let count=0;
                function visit(n){count+=1;if(n>0)visit(n-1);return count;}return visit(2);}'''),
            ('false branch', '''function outer(){let input='';
                function read(value){input=value;if(false){read('child');const observed=input;}return input;}
                return read('parent');}'''),
            ('after return', '''function outer(){let input='';
                function read(value){input=value;return input;read('child');return input;}return read('parent');}'''),
            ('no continuation read', '''function outer(){let input='';
                function read(value){input=value;const prior=input;if(value)load();return prior;}
                function load(){return read('');}return read('x');}'''),
            ('shadowed state', '''function outer(){let input='';
                function read(value){input=value;const result=load();{let input='local';return input+result;}}
                function load(){return read('');}return read('x');}'''),
            ('replacement before read', '''function outer(){let input='';
                function read(value){input=value;const prior=input;const child=load();input=prior;return input+child;}
                function load(){return read('');}return read('x');}'''),
            ('async', READER.replace('function read(value)', 'async function read(value)')),
            ('invalid', 'function broken( {'),
        ]
        for name, row in self.inspect([(name, text, False) for name, text in sources]).items():
            self.assertEqual(row['issues'], [], name)

    def test_existing_backend_review_reports_bounded_source_locations(self):
        with TemporaryDirectory() as directory:
            app = Path(directory)
            (app / 'node_modules').symlink_to(self.modules)
            folder = app / 'backend/src/lib'
            folder.mkdir(parents=True)
            path = folder / 'reader.ts'
            path.write_text(READER)
            issues = checks.route_review(app)
            self.assertEqual(len(issues), 1, issues)
            self.assertTrue(issues[0].startswith('backend/src/lib/reader.ts:4:'), issues)
            self.assertIn('read resets enclosing state', issues[0])
            self.assertEqual(path.read_text(), READER)
            # A source file with many independent lexical closures remains bounded.
            source = '\n'.join(READER.replace('function expand(', f'function expand{i}(') for i in range(7))
            path.write_text(source)
            self.assertEqual(len(checks.route_review(app)), 4)
