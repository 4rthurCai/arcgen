"""Rendered-text controls for the compiler's build-only whitespace transform."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / 'arcgen/template/frontend/jsx-spacing.ts'
ICON = '<button aria-label="Details"><svg><path d="M0 0"/></svg></button>'
WORD = lambda text: '<span>' + text + '</span>'


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached Node and React')
class JsxSpacingTest(unittest.TestCase):
    def setUp(self):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('provide cached ARC_TEST_APP_MODULES')
        folder = TemporaryDirectory(prefix='arc-jsx-space-')
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name)
        (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        shutil.copyfile(PLUGIN, self.out / 'jsx-spacing.ts')
        self.runner = self.out / 'render.mts'
        self.runner.write_text("""import fs from 'node:fs';
import {createRequire,Module} from 'node:module';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import ts from 'typescript';
import {separate} from './jsx-spacing.ts';
const local=createRequire(import.meta.url);
const cases=JSON.parse(fs.readFileSync(0,'utf8'));
const result=[];
for(const item of cases){
 const source='import React from "react"; export function View({flag,other,next}) {return '+item.jsx+';}';
 const compiled=separate(source);
 const js=ts.transpileModule(compiled,{compilerOptions:{module:ts.ModuleKind.CommonJS,
  jsx:ts.JsxEmit.React,target:ts.ScriptTarget.ES2022,esModuleInterop:true},fileName:'control.tsx'}).outputText;
 const mod=new Module('control');mod.paths=local.resolve.paths('react');mod._compile(js,'control.cjs');
 for(const flag of [false,true,0,NaN,'',0n]){
  for(const other of item.pair?[false,true,0]:[false]){
   let calls=0;
   const html=renderToStaticMarkup(React.createElement(mod.exports.View,{flag,other,next:()=>{calls++;return flag;}}));
   result.push({name:item.name,flag:String(flag),type:typeof flag,other:String(other),calls,html,text:html.replace(/<[^>]*>/g,''),compiled});
  }
 }
}
console.log(JSON.stringify(result));
""")

    def render(self, cases):
        run = subprocess.run(['node', str(self.runner)], cwd=self.out, input=json.dumps(cases),
            text=True, capture_output=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def test_optional_decorations_preserve_values_and_evaluate_conditions_once(self):
        cases = [
            {'name':'tail','jsx':'<div>' + WORD('Parcel-7') + '\n{next() && ' + ICON + '}</div>'},
            {'name':'head','jsx':'<div>{next() && ' + ICON + '}\n' + WORD('Dock') + '</div>'},
            {'name':'middle','jsx':'<div>' + WORD('North') + '\n{next() && ' + ICON + '}\n' + WORD('Dock') + '</div>'},
            {'name':'scalars_middle','jsx':'<div>{"North" + ""}\n{next() && ' + ICON + '}\n{"Dock" + ""}</div>'},
            {'name':'empty','jsx':'<div><span>{""}</span>\n{next() && ' + ICON + '}</div>'},
            {'name':'adjacent','jsx':'<div>' + WORD('North') + '{next() && ' + ICON + '}\n' + WORD('Dock') + '</div>'},
        ]
        for row in self.render(cases):
            with self.subTest(case=row['name'],flag=row['flag']):
                # React 18 renders numeric 0/NaN, but not bigint 0n.
                number = row['type'] == 'number'
                token = row['flag'] if number else ''
                expected = {'tail':'Parcel-7' + (' ' + token if token else ''),
                    'head':(token + ' ' if token else '') + 'Dock',
                    'middle':'North ' + (token + ' ' if token else '') + 'Dock',
                    'scalars_middle':'North ' + (token + ' ' if token else '') + 'Dock',
                    'empty':token,
                    'adjacent':'North' + token + ' Dock'}[row['name']]
                self.assertEqual(row['text'], expected)
                self.assertEqual(row['calls'], 1)
                if row['flag'] == 'true':
                    self.assertIn('<button aria-label="Details">', row['html'])

    def test_multiple_optional_nodes_keep_previous_spacing(self):
        for gap in ('', '\n'):
            case = {'name':'pair','pair':True,'jsx':'<div>' + WORD('North')
                + '\n{flag && ' + ICON + '}' + gap + '{other && ' + ICON + '}\n' + WORD('Dock') + '</div>'}
            for row in self.render([case]):
                if row['flag'] not in ('false','true','0'):
                    continue
                # The driver marks types separately so ignored bigint cannot mimic numeric zero.
                if row.get('type') == 'bigint':
                    continue
                tokens = [('0' if row['flag'] == '0' else ''), ('0' if row['other'] == '0' else '')]
                # This ambiguous group is deliberately unchanged: removing its
                # spare space must not introduce a React Fragment or child array.
                middle = (' ' if gap else '').join(tokens)
                expected = 'North ' + middle + ' Dock'
                self.assertEqual(row['text'], expected, row)

    def test_explicit_text_and_opaque_elements_keep_their_meaning(self):
        examples = {
            'words': ('<div>' + WORD('North') + '\n' + WORD('Dock') + '</div>', 'North Dock'),
            'static_tail': ('<div>' + WORD('Parcel-7') + '\n' + ICON + '</div>', 'Parcel-7'),
            'static_middle': ('<div>' + WORD('North') + '\n' + ICON + '\n' + WORD('Dock') + '</div>', 'North Dock'),
            'static_scalar_middle': ('<div>{"North" + ""}\n' + ICON + '\n{"Dock" + ""}</div>', 'North Dock'),
            'literal_space': ('<div>' + WORD('North') + '{" "}\n{flag && ' + ICON + '}</div>', None),
            'svg_title': ('<div>' + WORD('North') + '\n<svg><title>Dock</title></svg></div>', 'North Dock'),
            'children_prop': ('<div>' + WORD('North') + '\n<span children="Dock"/></div>', 'North Dock'),
            'spread': ('<div>' + WORD('North') + '\n<span {...{children:"Dock"}}/></div>', 'North Dock'),
            'html': ('<div>' + WORD('North') + '\n<span dangerouslySetInnerHTML={{__html:"Dock"}}/></div>', 'North Dock'),
            'textarea': ('<div>' + WORD('North') + '\n<textarea defaultValue="Dock"/></div>', 'North Dock'),
            'text_branch': ('<div>' + WORD('North') + '\n{flag && <span>Dock</span>}</div>', None),
        }
        for row in self.render([{'name':name,'jsx':source} for name,(source,_) in examples.items()]):
            expected = examples[row['name']][1]
            if expected is not None:
                self.assertEqual(row['text'], expected, row)
            elif row['flag'] == 'false':
                self.assertEqual(row['text'], 'North ', row)
            elif row['name'] == 'text_branch' and row['flag'] == 'true':
                self.assertEqual(row['text'], 'North Dock')

    def test_scalar_short_circuits_do_not_acquire_element_spacing(self):
        cases = [{'name':rhs,'jsx':'<span>{"A" + ""}\n{flag && ' + rhs
            + '}\n{"B" + ""}</span>'} for rhs in ('null', 'undefined', "''")]
        for row in self.render(cases):
            token = row['flag'] if row['type'] == 'number' else ''
            self.assertEqual(row['text'], 'A' + token + 'B', row)

    def test_parse_safety_idempotence_and_original_boundaries(self):
        probe = self.out / 'syntax.mts'
        probe.write_text('''import assert from 'node:assert/strict';
import plugin,{separate} from './jsx-spacing.ts';
const boundaries = [
 '<p>\\n<Link to="/">book</Link>\\n.\\n</p>',
 '<tr>\\n<td>1</td>\\n<td>2</td>\\n</tr>',
 '<Card>\\n<A/>\\n<B/>\\n</Card>',
 '<div><span>North</span> <span>Dock</span></div>',
 'const broken = <div><span>North</span>\\n<span>Dock</span></aside>',
];
for (const value of boundaries) assert.equal(separate(value),value);
const plain='<td>\\n<span>North</span>\\n<span>Dock</span>\\n</td>';
assert.equal(separate(plain),plain.replace('</span>','</span>{" "}'));
for (const value of [plain,
 '<div><span>North</span>\\n{flag && <button><svg/></button>}\\n<span>Dock</span></div>',
 '<div><span>North</span>\\n{next(<p><span>One</span>\\n<span>Two</span></p>) && <button/>}</div>',
 '<div><span>North</span>\\r\\n{/* spacer */}{flag && <button/>}\\r\\n<span>Dock</span></div>',
]) assert.equal(separate(separate(value)),separate(value));
assert.equal(plugin().transform(plain,'/src/Note.ts'),null);
assert.equal(plugin().transform(plain,'/node_modules/vendor/Note.tsx'),null);
assert.equal(plugin().transform(plain,'/src/Note.jsx?query').code,separate(plain));
''')
        run = subprocess.run(['node', str(probe)], cwd=self.out, capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        check = subprocess.run([str(self.out / 'node_modules/.bin/tsc'), '--noEmit',
            '--module', 'ESNext', '--moduleResolution', 'Bundler', '--target', 'ES2022',
            '--skipLibCheck', '--esModuleInterop', 'jsx-spacing.ts'],
            cwd=self.out, capture_output=True, text=True, timeout=30)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    def test_production_bundle_preserves_text_and_interactions(self):
        harness = os.getenv('ARC_TEST_HARNESS')
        if not harness:
            self.skipTest('provide cached ARC_TEST_HARNESS')
        fixtures = Path(__file__).parent / 'fixtures/spacing'
        source = (fixtures / 'App.tsx').read_text()
        entry = self.out / 'entry.tsx'
        entry.write_text(source)
        for name in ('jsx-forms.ts', 'jsx-forms.cjs', 'page-modules.ts'):
            shutil.copyfile(PLUGIN.parent / name, self.out / name)
        build = self.out / 'build.mts'
        build.write_text('''import {build} from 'vite';
import react from '@vitejs/plugin-react';
import jsxForms from './jsx-forms.ts';
import jsxSpacing from './jsx-spacing.ts';
import pageModules from './page-modules.ts';
await build({configFile:false,plugins:[jsxForms(),jsxSpacing(),react(),pageModules()],
 define:{'process.env.NODE_ENV':JSON.stringify('production')},
 build:{outDir:'.',emptyOutDir:false,lib:{entry:'entry.tsx',name:'Controls',
  formats:['iife'],fileName:()=>'probe.js'}}});
''')
        result = subprocess.run(['node', str(build)], cwd=self.out,
            capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(entry.read_text(), source)
        result = subprocess.run(['node', str(fixtures / 'probe.cjs'),
            str(self.out / 'probe.js'), str(Path(harness).resolve())], cwd=self.out,
            capture_output=True, text=True, timeout=40)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
