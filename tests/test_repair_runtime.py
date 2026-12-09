"""Historical runtime isolation on real files, without model calls or task-specific data."""

import os
from pathlib import Path
import shutil
import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import acceptance, agent, free_scaffold, repair_runtime, shell
from arcgen.agent_tools import Tools
from arcgen.hooks import Context, Hook, Hooks
from arcgen.requirements import Requirement, Tree


class RepairRuntimeTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix='arc-historical-runtime-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.app = self.root / 'app'
        self.app.mkdir()
        self.tree = Tree('R', {'R': Requirement('R', 'Records', '', None,
            scenarios=[{'id': 'EDIT', 'steps': []}])})
        self.spec = free_scaffold.spec(self.tree)
        self.library = 'frontend/src/lib/router.tsx'
        self.absent = 'backend/src/lib/old-optional.ts'
        self.business = 'frontend/src/lib/resource.ts'
        self.page = 'frontend/src/App.tsx'
        self.write(self.library, b'export const oldRouter = 1;\r\n', 0o640)
        self.write('deploy.sh', b'#!/bin/sh\nprintf old\n', 0o755)
        self.write(self.business, b'export const privateHelper = 1;\n')
        self.write(self.page, b'export const App = () => null;\n')
        self.runtime = repair_runtime.Runtime.capture(self.app,
            [self.library, 'deploy.sh', self.absent], {self.page: 'old starter\n'}, [self.page])
        self.initial = {'exit': 1, 'passed': 0, 'total': 1,
            'tests': {'EDIT record': {'passed': False}}}

    def write(self, name, content, mode=0o644):
        path = self.app / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        path.chmod(mode)
        return path

    def state(self):
        return Tools(self.app, self.spec, self.tree, self.initial, lambda: 1000, runtime=self.runtime)

    def inventory(self):
        return {str(path.relative_to(self.app)): (path.read_bytes(), stat.S_IMODE(path.stat().st_mode))
            for path in self.app.rglob('*') if path.is_file()
            and not {'.arcgen', '.scratch'} & set(path.relative_to(self.app).parts)}

    def test_initialization_and_real_noop_preserve_bytes_modes_and_absence(self):
        before = self.inventory()
        state = self.state()
        self.assertTrue(state.shell('pwd').startswith('exit 0'))
        self.assertEqual(before, self.inventory())
        self.assertFalse((self.app / 'backend/src/lib/clock-config.ts').exists())
        self.assertFalse((self.app / self.absent).exists())
        self.assertEqual(set(self.runtime.fixed), state.compiler)
        self.assertEqual(state.snapshot().keys(), {self.business, self.page})

    def test_fixed_edits_deletion_modes_and_created_absent_file_restore(self):
        state = self.state()
        before = self.inventory()
        result = state.shell("printf changed > frontend/src/lib/router.tsx; chmod 600 deploy.sh; "
            "mkdir -p backend/src/lib; printf added > backend/src/lib/old-optional.ts")
        self.assertIn('Restored compiler-owned', result)
        self.assertEqual(before, self.inventory())
        state.shell('rm frontend/src/lib/router.tsx deploy.sh')
        self.assertEqual(before, self.inventory())
        with self.assertRaisesRegex(ValueError, 'Read-only'):
            state.write_file(self.library, 'replacement')
        with self.assertRaisesRegex(ValueError, 'Read-only'):
            state.write_file(self.absent, 'replacement')

    def test_same_bytes_leaf_symlink_is_replaced_without_reading_target(self):
        outside = self.root / 'outside'
        outside.write_bytes((self.app / self.library).read_bytes())
        state = self.state()
        original_read = Path.read_bytes
        def read(path):
            self.assertNotEqual(path, outside)
            return original_read(path)
        with patch.object(Path, 'read_bytes', read):
            result = state.shell('rm frontend/src/lib/router.tsx; ln -s ../../../../outside frontend/src/lib/router.tsx')
        self.assertIn('Restored compiler-owned', result)
        self.assertFalse((self.app / self.library).is_symlink())
        self.assertEqual((self.app / self.library).read_bytes(), outside.read_bytes())

    def test_shell_exception_still_restores_fixed_bytes(self):
        state = self.state()
        def interrupted(*args):
            (self.app / self.library).write_bytes(b'changed')
            raise OSError('command interrupted')
        with patch.object(shell, 'run', interrupted), self.assertRaisesRegex(OSError, 'interrupted'):
            state.shell('pwd')
        self.runtime.verify(self.app)

    def test_directory_and_parent_link_conflicts_fail_without_deleting_unknown_files(self):
        path = self.app / self.library
        path.unlink()
        path.mkdir()
        child = path / 'important'
        child.write_bytes(b'preserve')
        with self.assertRaisesRegex(RuntimeError, 'Directory blocks'):
            self.runtime.restore(self.app)
        self.assertEqual(child.read_bytes(), b'preserve')
        # A failed restoration permanently invalidates this measurement.
        self.runtime = repair_runtime.Runtime(dict(self.runtime.fixed), self.runtime.starters, self.runtime.required)
        shutil.rmtree(path)
        parent = path.parent
        shutil.rmtree(parent)
        outside = self.root / 'outside'
        outside.mkdir()
        protected = outside / 'router.tsx'
        protected.write_bytes(b'outside')
        parent.symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(RuntimeError, 'parent is not a plain directory'):
            self.runtime.restore(self.app)
        self.assertEqual(protected.read_bytes(), b'outside')

    def test_protects_fixed_path_ancestors_and_descendants_but_not_prefix_siblings(self):
        state = self.state()
        for path in (self.absent + '/helper.ts', 'backend/src/lib', self.library + '/helper.ts'):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'Read-only'):
                state.write_file(path, 'export const helper = 1;')
        state.write_file(self.absent + '.helper.ts', 'export const helper = 1;')
        self.runtime.verify(self.app)
        self.assertFalse((self.app / self.absent).exists())

    def test_restore_failure_is_fatal_and_cannot_establish_later_feedback(self):
        state = self.state()
        with self.assertRaises(repair_runtime.IntegrityError):
            state.dispatch('shell', {'command': 'rm frontend/src/lib/router.tsx; '
                'mkdir frontend/src/lib/router.tsx; touch frontend/src/lib/router.tsx/keep'})
        # Even an external fix cannot turn a tainted session back into a valid measurement.
        shutil.rmtree(self.app / self.library)
        original = self.runtime.fixed[self.library]
        self.write(self.library, original.data, original.mode)
        with patch.object(acceptance, 'run') as run:
            for invoke in (lambda: state.dispatch('run_tests', {}), state.run_tests,
                           state.check, lambda: state.browse([]), state.restore):
                with self.assertRaises(repair_runtime.IntegrityError):
                    invoke()
            run.assert_not_called()
        self.assertEqual(state.best_score, 0)

    def test_build_side_effect_invalidates_measurement_before_ranking_feedback(self):
        state = self.state()
        def run(*args, **kwargs):
            self.write(self.library, b'changed by build')
            return {'exit': 0, 'passed': 1, 'total': 1, 'tests': {'EDIT record': {'passed': True}}}
        with patch.object(acceptance, 'run', run), self.assertRaises(repair_runtime.IntegrityError):
            state.run_tests(fresh=True)
        self.assertIsNotNone(self.runtime.fault)
        self.assertEqual(state.best_score, 0)

    def test_repair_loop_does_not_convert_integrity_failure_to_model_error_or_pending_tests(self):
        from tests.test_agent import turn
        reply = turn('shell', command='rm frontend/src/lib/router.tsx; '
            'mkdir frontend/src/lib/router.tsx; touch frontend/src/lib/router.tsx/keep')
        with patch.object(agent, '_agent_choice', return_value=(reply, True, {})) as model, \
                patch.object(acceptance, 'run') as tests, self.assertRaises(repair_runtime.IntegrityError):
            agent.run(self.app, self.spec, self.tree, self.initial, {}, lambda: 1000, runtime=self.runtime)
        self.assertEqual(model.call_count, 1)
        tests.assert_not_called()
        self.assertFalse((self.app / '.arcgen/agent.json').exists())

    def test_automatic_test_hook_cannot_swallow_integrity_failure(self):
        state = self.state()
        hooks = Hooks([Hook('turn_end', 'test-runtime',
            lambda ctx: ctx.state.dispatch('run_tests', {'fresh': True}))], Context(state, 'repair'))
        def run(*args, **kwargs):
            self.write(self.library, b'changed by build')
            return {'exit': 0, 'passed': 1, 'total': 1, 'tests': {'EDIT record': {'passed': True}}}
        with patch.object(acceptance, 'run', run), self.assertRaises(repair_runtime.IntegrityError):
            hooks.turn_end()
        self.assertEqual(state.best_score, 0)

    def test_current_template_name_remains_model_owned_and_rolls_back(self):
        state = self.state()
        before = self.inventory()
        state.write_file(self.business, 'export const privateHelper = 2;\n')
        self.assertTrue(state.restore())
        self.assertEqual(before, self.inventory())
        self.runtime.verify(self.app)

    def test_uses_historical_starters_without_inventing_empty_seed_confirmation(self):
        self.write(self.page, b'old starter\n')
        state = self.state()
        self.assertEqual(state.placeholders(), [self.page])
        self.assertIsNone(state.starters.export())
        self.assertNotIn('backend/src/db/tables/schema.sql', state.placeholders())

    def test_changed_input_and_warm_session_are_rejected(self):
        self.write(self.library, b'changed')
        with self.assertRaisesRegex(RuntimeError, 'Historical runtime changed'):
            self.state()
        with self.assertRaisesRegex(ValueError, 'fresh free-mode'):
            agent.run(self.app, self.spec, self.tree, self.initial, {}, lambda: 1000,
                session={'messages': []}, runtime=self.runtime)

    def test_prompt_uses_existing_inventory_not_new_template_api_promises(self):
        prompt = agent.free_system(self.runtime)
        self.assertIn(self.library, prompt)
        self.assertIn('Actual exports and signatures take precedence', prompt)
        self.assertNotIn('useApiResource<T>', prompt)
        self.assertNotIn('findFilePathConflict(candidate', prompt)
        self.assertNotIn('old-optional', prompt)
        self.assertIn('Use the supplied requirements', prompt)

    def test_invalid_inventory_and_links_are_refused(self):
        for names in (['../outside'], ['.arcgen/fixture.cjs'], ['deploy.sh', 'deploy.sh']):
            with self.assertRaises(ValueError):
                repair_runtime.Runtime.capture(self.app, names, {}, [])
        (self.app / 'alias').symlink_to(self.app / 'deploy.sh')
        with self.assertRaises(ValueError):
            repair_runtime.Runtime.capture(self.app, ['alias'], {}, [])


if __name__ == '__main__':
    unittest.main()
