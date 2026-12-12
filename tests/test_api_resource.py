"""Scoped reads through React and real gated HTTP, without provider requests."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from arcgen import codegen, free_scaffold, scaffold
from arcgen.agent_tools import Tools
from arcgen.requirements import Requirement, Tree

HELPER = 'frontend/src/lib/resource.ts'


class ApiResourceContractTest(unittest.TestCase):
    def test_optional_helper_is_fixed_and_available_without_a_source_classifier(self):
        tree = Tree('R', {'R': Requirement('R', 'Documents', 'Store entered text.', None)})
        for spec, prompt in [(free_scaffold.spec(tree), codegen.FREE_COMPILER),
                             (scaffold.EMPTY_SPEC, codegen.CONVENTIONS)]:
            with self.subTest(free=bool(spec.get('free'))), TemporaryDirectory() as directory:
                root = Path(directory)
                shutil.copytree(free_scaffold.TEMPLATE, root, dirs_exist_ok=True)
                scaffold.write(root, spec)
                tools = Tools(root, spec, tree, {}, lambda: 1000)
                original = (free_scaffold.TEMPLATE / HELPER).read_bytes()
                self.assertEqual(tools.path(HELPER).read_bytes(), original)
                with self.assertRaisesRegex(ValueError, 'Read-only'):
                    tools.path(HELPER, write=True)
                self.assertEqual(prompt.count('src/lib/resource.ts:'), 1)
                self.assertIn('"clear" for', prompt)
                if spec.get('free'):
                    self.assertIn('Restored compiler-owned files', tools.shell('rm ' + HELPER))
                    self.assertEqual(tools.path(HELPER).read_bytes(), original)


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'set ARC_NODE_TESTS=1 for browser controls')
class ApiResourceBrowserTest(unittest.TestCase):
    def probe(self, mode):
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached ARC_TEST_APP_MODULES and ARC_TEST_HARNESS')
        with TemporaryDirectory(prefix='arc-scoped-read-') as directory:
            root = Path(directory)
            (root / 'node_modules').symlink_to(Path(modules).resolve())
            for name in ['api.ts', 'resource.ts', 'router.tsx']:
                source = free_scaffold.TEMPLATE / 'frontend/src/lib' / name
                if source.exists():
                    shutil.copyfile(source, root / name)
            fixture = Path(__file__).parent / 'fixtures/api-client/resource.cjs'
            shutil.copyfile(fixture, root / 'probe.cjs')
            result = subprocess.run(['node', str(root / 'probe.cjs'), str(Path(harness).resolve()), mode],
                cwd=root, capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return json.loads(result.stdout)

    def test_retained_state_bug_is_observable_before_a_changed_read_finishes(self):
        result = self.probe('baseline')
        self.assertEqual(result, {'pending': 'Amber', 'disabled': 'Amber', 'requests': 2})

    def test_url_identity_and_disabled_transitions_exclude_prior_data_on_first_render(self):
        self.assertEqual(self.probe('scopes'), {'mode':'scopes'})

    def test_superseded_success_and_denial_cannot_publish_even_when_transport_ignores_abort(self):
        self.assertEqual(self.probe('races'), {'mode':'races'})

    def test_refresh_and_peer_mutations_preserve_the_current_scope_and_local_draft(self):
        self.assertEqual(self.probe('refresh'), {'mode':'refresh'})

    def test_clear_refresh_hides_old_authorization_on_first_render_and_preserves_draft(self):
        self.assertEqual(self.probe('access'), {'mode':'access'})

    def test_http_and_transport_failures_clear_data_and_allow_explicit_recovery(self):
        self.assertEqual(self.probe('failures'), {'mode':'failures'})

    def test_successful_empty_and_scalar_results_finish_loading(self):
        self.assertEqual(self.probe('values'), {'mode':'values'})

    def test_unmount_and_disable_cancel_real_http_requests(self):
        self.assertEqual(self.probe('unmount'), {'mode':'unmount'})

    def test_development_strict_effect_replay_uses_only_the_active_read(self):
        self.assertEqual(self.probe('strict'), {'mode':'strict'})

    def test_relative_reads_follow_navigation_without_caller_subscription_or_stale_replies(self):
        self.assertEqual(self.probe('nav-relative'), {'mode':'nav-relative'})

    def test_fixed_document_base_keeps_the_same_read_across_navigation(self):
        self.assertEqual(self.probe('nav-base'), {'mode':'nav-base'})

    def test_absolute_read_paths_do_not_refresh_for_unrelated_routes(self):
        self.assertEqual(self.probe('nav-absolute'), {'mode':'nav-absolute'})

    def test_real_frontend_imports_typecheck_with_nullable_generic_results(self):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('provide cached ARC_TEST_APP_MODULES')
        with TemporaryDirectory(prefix='arc-resource-types-') as directory:
            root = Path(directory)
            shutil.copytree(free_scaffold.TEMPLATE, root, dirs_exist_ok=True)
            (root / 'node_modules').symlink_to(Path(modules).resolve())
            tree = Tree('R', {'R': Requirement('R', 'Documents', '', None)})
            scaffold.write(root, free_scaffold.spec(tree))
            (root / 'frontend/src/ResourceExample.tsx').write_text('''
import {useApiResource, type ApiResource} from './lib/resource';
export function ResourceExample({url, account}: {url:string|null; account:string|number}) {
  const text: ApiResource<string> = useApiResource<string>(url, account);
  const count = useApiResource<number>(null);
  const gated = useApiResource<boolean>(url, account, "clear");
  const visible: boolean | null = gated.data;
  // @ts-expect-error unknown refresh policy
  useApiResource<boolean>(url, account, 'unknown');
  const value: string | null = text.data;
  return <><button disabled={text.loading} onClick={text.reload}>Refresh</button>
    <span>{value === null ? text.error : value.toUpperCase()}</span>
    <span>{count.data === null ? 'Pending' : count.data.toFixed(2)}</span></>;
}''')
            result = subprocess.run(['node', 'node_modules/typescript/bin/tsc', '--noEmit',
                '-p', 'frontend/tsconfig.json', '--strictNullChecks'], cwd=root,
                capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
