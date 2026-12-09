"""Known helper imports must respect actual lexical bindings and printed examples."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from arcgen import codegen, files, free_scaffold, imports
from arcgen.agent_tools import Tools
from arcgen.requirements import Requirement, Tree


PAGE = 'frontend/src/pages/Panel.tsx'


class MissingImportFallbackTest(unittest.TestCase):
    def test_no_parser_does_not_rewrite_code_or_examples(self):
        body = 'const text = `useState(1)`; export default () => useState(text);'
        with TemporaryDirectory() as directory:
            self.assertEqual(imports.add_missing_lib_imports(PAGE, body, Path(directory)), body)


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached TypeScript, esbuild and React')
class MissingImportsTest(unittest.TestCase):
    def setUp(self):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('provide cached ARC_TEST_APP_MODULES')
        temporary = TemporaryDirectory(prefix='arc-missing-imports-')
        self.addCleanup(temporary.cleanup)
        self.out = Path(temporary.name)
        (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        self.put('frontend/src/lib/api.ts', 'export const api = () => "Shared calculation";')
        self.put('frontend/src/lib/router.tsx', 'export const Link = ({children}) => <span>{children}</span>;')
        self.put('frontend/src/lib/source-copy.ts', 'export const uiText = {heading:"Arrival"};')
        shutil.copyfile(free_scaffold.TEMPLATE / 'frontend/tsconfig.json', self.out / 'frontend/tsconfig.json')
        tree = Tree('R', {'R': Requirement('R', 'Control', '', None)})
        self.spec = free_scaffold.spec(tree)
        self.tools = Tools(self.out, self.spec, tree, {}, lambda: 1000)

    def put(self, path, body):
        target = self.out / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body)

    def fix(self, body, path=PAGE):
        return imports.add_missing_lib_imports(path, body, self.out)

    def typecheck(self):
        run = subprocess.run([str(self.out / 'node_modules/.bin/tsc'), '--noEmit', '-p', 'frontend/tsconfig.json'],
            cwd=self.out, capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def render(self, path=PAGE):
        self.put('probe.tsx', 'import React from "react"; import {renderToStaticMarkup} from "react-dom/server"; '
            + 'import Panel from ' + json.dumps('./' + path) + '; console.log(JSON.stringify(renderToStaticMarkup(<Panel/>)));')
        result = subprocess.run([str(self.out / 'node_modules/.bin/esbuild'), 'probe.tsx', '--bundle',
            '--platform=node', '--format=cjs', '--jsx=automatic', '--log-level=error', '--outfile=probe.cjs'],
            cwd=self.out, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        run = subprocess.run(['node', str(self.out / 'probe.cjs')], capture_output=True, text=True, timeout=20)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def test_printed_imports_and_calls_remain_literal_through_real_writers(self):
        body = '''const example = `Sample:
import { useMemo } from "react";
useState(1)`;
export default function Panel() { return <pre>{example}</pre>; }
'''
        for writer in ('tools', 'collector'):
            with self.subTest(writer=writer):
                if writer == 'tools':
                    self.tools.write_file(PAGE, body)
                else:
                    module = {'id': 'panel', 'pages': [{'component': 'Panel', 'route': '/'}]}
                    codegen._Collector(self.spec, module, self.out, required_paths=[PAGE])(files.format_blocks({PAGE: body}))
                self.assertEqual((self.out / PAGE).read_text(), body)
                self.typecheck()
                self.assertEqual(self.render(), '<pre>Sample:\nimport { useMemo } from &quot;react&quot;;\nuseState(1)</pre>')

    def test_unrelated_local_hook_does_not_hide_the_components_missing_import(self):
        body = '''function unrelated() { const useState = () => ['Local']; return useState()[0]; }
export default function Panel() { const [value] = useState('Ready'); return <span>{value + ' ' + unrelated()}</span>; }
'''
        self.tools.write_file(PAGE, body)
        written = (self.out / PAGE).read_text()
        self.assertTrue(written.startswith(body))
        self.assertIn('import { useState } from "react";', written)
        self.assertEqual(self.fix(written), written)
        self.typecheck()
        self.assertEqual(self.render(), '<span>Ready Local</span>')

    def test_destructured_and_parameter_bindings_do_not_get_conflicting_imports(self):
        body = '''const {api} = {api: () => 'Local calculation'};
function inner({useState}: {useState: () => string}) { return useState(); }
export default function Panel() { return api() + ' ' + inner({useState: () => 'Parameter'}); }
'''
        self.tools.write_file(PAGE, body)
        self.assertEqual((self.out / PAGE).read_text(), body)
        self.typecheck()
        self.assertEqual(self.render(), 'Local calculation Parameter')

    def test_positive_helpers_do_not_merge_into_a_different_business_module(self):
        business = 'export const banner = "Feature"; export const api = () => "Wrong module";'
        self.put('frontend/src/features/lib/api.ts', business)
        body = '''import {banner} from '../features/lib/api';
export default function Panel() { return <Link>{banner + ' ' + api() + ' ' + uiText['heading']}</Link>; }
'''
        self.tools.write_file(PAGE, body)
        written = (self.out / PAGE).read_text()
        self.assertTrue(written.startswith(body))
        self.assertIn('import { api } from "../lib/api";', written)
        self.typecheck()
        self.assertEqual(self.render(), '<span>Feature Shared calculation Arrival</span>')

    def test_named_import_merge_preserves_aliases_comments_trailing_comma_and_directives(self):
        body = '''"use client";
import React, {useMemo as memo, /* retained import comment */} from 'react';
export default function Panel() { const [value] = useState(memo(() => 'Ready', [])); return <span>{value}</span>; }
// trailing explanation'''
        self.tools.write_file(PAGE, body)
        written = (self.out / PAGE).read_text()
        self.assertTrue(written.startswith('"use client";'))
        self.assertIn('useMemo as memo, useState, /* retained import comment */', written)
        self.assertTrue(written.endswith('// trailing explanation'))
        self.assertEqual(self.fix(written), written)
        self.typecheck()
        self.assertEqual(self.render(), '<span>Ready</span>')

    def test_ambient_globals_and_same_batch_declarations_stay_bound(self):
        body = 'export default function Panel() { return api(); }\n'
        declaration = 'export {}; declare global { function api(): string; }\n'
        self.put('frontend/src/global.d.ts', declaration)
        self.assertEqual(self.fix(body), body)
        (self.out / 'frontend/src/global.d.ts').unlink()
        module = {'id': 'panel', 'pages': []}
        path = 'frontend/src/components/panel/Panel.tsx'
        declaration_path = 'frontend/src/components/panel/global.d.ts'
        codegen._Collector(self.spec, module, self.out, required=False)(files.format_blocks({
            path: body, declaration_path: declaration}))
        self.assertEqual((self.out / path).read_text(), body)
        self.typecheck()

    def test_scripts_keep_their_existing_global_scope(self):
        body = "const sharedHeading = 'Parcel'; function preview() { return api(); }\n"
        self.put('frontend/src/Reader.ts', 'export const heading = sharedHeading;')
        self.put('frontend/src/Globals.ts', body)
        self.assertEqual(self.fix(body, 'frontend/src/Globals.ts'), body)
        self.put('frontend/src/global.d.ts', 'declare function api(): string;')
        self.typecheck()

    def test_types_properties_mutations_and_malformed_source_remain_untouched(self):
        bodies = [
            'import type {useState} from "react"; export const state = () => useState(0);',
            'type api = string; export const read = () => api();',
            'interface Link {} export const view = () => <Link/>;',
            'export const data = {api(){return 1}}; export const read = () => data.api();',
            'export const view = (Widgets, props) => <Widgets.Link>{props.api()}</Widgets.Link>;',
            'export const read = () => api(); api = replacement;',
            'export const read = () => api(); ({api} = source);',
            'export const read = () => api(); [api = fallback] = source;',
            'export const read = () => api(); ({value: api, ...uiText} = source);',
            'export const read = () => api(); api++;',
            'export const read = () => api(); for (api of values) api();',
            'export const broken = () => <Link',
        ]
        for body in bodies:
            with self.subTest(body=body):
                self.assertEqual(self.fix(body), body)
        body = '#!/usr/bin/env node\n"use client";\nexport const read = () => api(); // no final newline'
        fixed = self.fix(body)
        self.assertTrue(fixed.startswith(body + '\nimport '))
        self.assertEqual(self.fix(fixed), fixed)
