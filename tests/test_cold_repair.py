"""Separate repair lifecycle and evidence; no model request or independent benchmark."""

from contextlib import ExitStack
import copy
import fcntl
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import acceptance, agent, browser_check, checks, cold_repair, config, free_scaffold, llm
from arcgen import phase_artifacts, pipeline, requirements, scaffold, vision

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from local_lanes import model_lane
import final_input
import repair_holdout as runner


class RetainedInputTest(unittest.TestCase):
    def test_retained_suite_binds_exact_bytes_and_file_membership(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            folder = root / 'app/.arcgen/e2e'
            folder.mkdir(parents=True)
            spec = folder / 'check.spec.ts'
            spec.write_bytes(b'first\r\n')
            vision = folder.parent / 'vision.json'
            vision.write_bytes(b'{}')
            selection = {'own_tests':runner.phase_input.index({spec.name:(spec.read_bytes(), 0)})['sha256'],
                         'vision_sha256':runner.phase_input.digest(vision.read_bytes())}
            self.assertEqual(final_input.retained_suite(root, selection), ({spec.name:'first\r\n'}, '{}'))
            for path, raw in [(spec, b'first\n'), (vision, b'null'), (folder / 'more.spec.ts', b'')]:
                original = path.read_bytes() if path.exists() else None
                path.write_bytes(raw)
                with self.assertRaises(ValueError):
                    final_input.retained_suite(root, selection)
                if original is None:
                    path.unlink()
                else:
                    path.write_bytes(original)

    def test_retained_archive_directory_support_is_explicit_and_checked(self):
        runtime = {'names':['deploy.sh']}
        def archive(*entries):
            result = io.BytesIO()
            with tarfile.open(fileobj=result, mode='w:gz') as target:
                for name, kind in entries:
                    info = tarfile.TarInfo(name)
                    info.type, info.mode = kind, 0o755
                    target.addfile(info)
            return result.getvalue()
        parent, file = ('frontend/src', tarfile.DIRTYPE), ('frontend/src/app.ts', tarfile.REGTYPE)
        valid = archive(parent, file)
        with self.assertRaises(ValueError):
            runner.archive_files(valid, runtime)
        self.assertEqual(runner.archive_files(valid, runtime, directories=True), {file[0]:(b'', 0o755)})
        for extra in [parent, file, ('unrelated', tarfile.DIRTYPE), ('frontend/src/.env', tarfile.REGTYPE),
                      ('frontend/src/user.db', tarfile.REGTYPE), ('frontend/src/link', tarfile.SYMTYPE),
                      ('frontend/src/app.ts/extra', tarfile.REGTYPE), ('frontend/src/../x', tarfile.REGTYPE)]:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                runner.archive_files(archive(parent, file, extra), runtime, directories=True)


class ColdRepairTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix='arc-cold-control-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.input, self.app, self.run = self.root / 'input', self.root / 'app', self.root / 'run'
        self.input.mkdir()
        self.run.mkdir()
        (self.input / 'requirements.yaml').write_text(json.dumps({'id': 'ROOT', 'name': 'Receipt',
            'scenarios': [{'id': 'READ', 'steps': [{'id': 'VIEW', 'When': 'Open /.',
                'Then': 'The Receipt heading is visible.'}]}]}))
        tree = requirements.load(self.input)
        shutil.copytree(free_scaffold.TEMPLATE, self.app)
        self.spec = free_scaffold.spec(tree)
        scaffold.write(self.app, self.spec)
        (self.app / 'frontend/src/pages/HomePage.tsx').write_text('export default () => <h1>Receipt</h1>;\n')
        shutil.rmtree(self.app / '.arcgen', ignore_errors=True)
        tests = {'receipt.spec.ts': "import { test, expect } from '../harness/acceptance_fixture.cjs';\n"
            "test('READ Receipt', async ({page}) => {await page.goto('/'); "
            "await expect(page.getByRole('heading', {name:'Receipt',exact:true})).toBeVisible();});\n"}
        names = sorted(free_scaffold.fixed(free_scaffold.owned(self.spec)))
        source = phase_artifacts._index(phase_artifacts._read(self.input, [self.input / 'requirements.yaml']))
        own = phase_artifacts._index({name: (text.encode(), 0) for name, text in tests.items()})
        self.packet = dict(schema=1, app=phase_artifacts._index(cold_repair.app_files(self.app, names)),
            runtime=dict(names=names, starters=free_scaffold.STARTERS, required=sorted(free_scaffold.REQUIRED_STARTERS)),
            own_tests=tests, vision=None, provenance=dict(source=source['sha256'], own_tests=own['sha256'],
                vision_sha256=None, origin_compiler='a' * 40, app_sha256='b' * 64))
        self.case = dict(id='neutral-case', task='github', grade_run='baseline',
            independent_baseline={'passed': 4, 'total': 100})
        self.addCleanup(acceptance.SUITES.pop, str(self.app), None)
        self.addCleanup(acceptance.REPORTS.pop, str(self.app), None)

    def patches(self, stack):
        for name, value in dict(SPEC_STAGE=False, SINGLE_AGENT=True, WEB_PROFILE='full').items():
            stack.enter_context(patch.object(config, name, value))
        stack.enter_context(patch.object(llm, 'USAGE', llm.Usage()))
        stack.enter_context(patch.object(cold_repair.log, 'configure',
            side_effect=lambda output: (output / '.arcgen').mkdir(exist_ok=True)))
        stack.enter_context(patch.object(pipeline, '_cleanup'))
        stack.enter_context(patch.object(pipeline, 'remaining', return_value=3600))
        stack.enter_context(patch.object(llm, '_complete', side_effect=AssertionError('No model calls')))
        for module, name in ((scaffold, 'write'), (vision, 'describe'), (agent, 'build'), (acceptance, 'generate')):
            stack.enter_context(patch.object(module, name, side_effect=AssertionError('Forbidden cold stage: ' + name)))

    def execute(self, initial=None, *, changed=False, corrupt=False):
        initial = initial or {'exit': 1, 'passed': 0, 'total': 1, 'tests': {'READ Receipt': {'passed': False}}}
        def listing(output, arguments, target, **kwargs):
            self.assertEqual(arguments, ['--list'])
            self.assertEqual((output / '.arcgen/e2e/receipt.spec.ts').read_text(), self.packet['own_tests']['receipt.spec.ts'])
            target.write_text(json.dumps({'suites': [{'specs': [{'title': 'READ Receipt', 'tests': [{}]}]}]}))
            return 0, ''
        def repair(output, spec, tree, feedback, evidence, remaining, **kwargs):
            self.assertEqual(feedback, initial)
            self.assertIsNotNone(kwargs.get('runtime'))
            self.assertFalse(list((output / '.arcgen/e2e').glob('*.spec.ts')))
            self.assertEqual(acceptance.suite(output), self.packet['own_tests'])
            self.assertFalse((output / '.arcgen/agent/notes.txt').exists())
            if changed:
                (output / 'frontend/src/pages/HomePage.tsx').write_text('export default () => <h1>Saved receipt</h1>;\n')
            return dict(reason='passed', web_profile='full', before=feedback['passed'], after=1, total=1,
                self_test={'final': {'status': 'verified', 'passed': 1, 'total': 1}})
        def install(command, output, **kwargs):
            self.assertEqual(command[:3], ['npm', 'ci', '--offline'])
            if corrupt:
                (output / 'package-lock.json').write_text('{}')
            return 0, ''
        with ExitStack() as stack:
            self.patches(stack)
            stack.enter_context(patch.object(checks, 'run', side_effect=install))
            stack.enter_context(patch.object(browser_check, 'install', return_value={'ok': True}))
            stack.enter_context(patch.object(acceptance, 'command', side_effect=listing))
            stack.enter_context(patch.object(acceptance, 'run', return_value=initial))
            stack.enter_context(patch.object(agent.Tools, 'check', return_value={}))
            model = stack.enter_context(patch.object(agent, 'run', side_effect=repair))
            stack.enter_context(patch.object(pipeline, '_build_and_smoke', return_value={'build_exit': 0, 'smoke': {'ok': True}}))
            result = cold_repair.run(self.input, self.app, self.packet)
        self.assertEqual(model.call_count, 1)
        return result

    def host(self, stack):
        for name, value in dict(RUN=self.run, APP=self.app, AGENT='c' * 40, TASK='github').items():
            stack.enter_context(patch.object(runner.host, name, value))

    def test_fixed_suite_is_private_during_cold_repair_and_archived_only_after(self):
        report = self.execute()
        self.assertEqual(report['evaluation_stage'], 'cold-repair')
        self.assertTrue(report['runtime_preserved'] and report['terminal'])
        self.assertEqual(report['app'], self.packet['app'])
        self.assertFalse({'modules', 'build', 'acceptance_generation'} & report['stages'].keys())
        self.assertEqual((self.app / '.arcgen/e2e/receipt.spec.ts').read_text(), self.packet['own_tests']['receipt.spec.ts'])
        with ExitStack() as stack:
            self.host(stack)
            frozen = runner.freeze(self.case, self.packet)
            self.assertTrue(frozen['unchanged'])
            self.assertEqual(frozen, runner.verified_frozen(self.case, self.packet))
            self.assertNotIn('passed', frozen)  # Own counts are not the independent score.

    def test_incomplete_initial_feedback_stops_before_paid_repair(self):
        for problem in ('runner_error', 'server_error', 'build_error'):
            with self.subTest(problem=problem):
                shutil.rmtree(self.app / '.arcgen', ignore_errors=True)
                with self.assertRaisesRegex(RuntimeError, 'No complete initial'):
                    self.execute({'passed': 0, 'total': 0, 'tests': {}, problem: 'unavailable'})
                report = json.loads((self.app / '.arcgen/report.json').read_text())
                self.assertFalse(report['terminal'])
                self.assertNotIn('agent', report['stages'])
                self.assertFalse((self.app / '.arcgen/cold-app.tar.gz').exists())

    def test_dependency_install_cannot_change_the_old_lockfile(self):
        with self.assertRaisesRegex(RuntimeError, 'Historical runtime changed'):
            self.execute(corrupt=True)
        self.assertFalse(json.loads((self.app / '.arcgen/report.json').read_text())['terminal'])

    def test_wrong_inputs_and_stale_private_state_fail_before_install(self):
        changed = copy.deepcopy(self.packet)
        changed['own_tests']['receipt.spec.ts'] += '\n// changed'
        with self.assertRaisesRegex(ValueError, 'own-suite hash'):
            cold_repair.admit(self.app, changed)
        (self.app / '.arcgen').mkdir(exist_ok=True)
        (self.app / '.arcgen/report.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'fresh private'):
            cold_repair.admit(self.app, self.packet)

    def test_frozen_resume_requires_archive_bytes_and_computed_unchanged_state(self):
        self.execute(changed=True)
        with ExitStack() as stack:
            self.host(stack)
            frozen = runner.freeze(self.case, self.packet)
            self.assertFalse(frozen['unchanged'])
            frozen['unchanged'] = True
            runner.host.save(self.run / 'frozen.json', frozen)
            with self.assertRaisesRegex(ValueError, 'unchanged claim'):
                runner.verified_frozen(self.case, self.packet)
            (self.run / 'app.tar.gz').unlink()
            with self.assertRaises(FileNotFoundError):
                runner.verified_frozen(self.case, self.packet)

    def test_nonterminal_or_wrong_stage_report_cannot_freeze(self):
        self.execute()
        path = self.app / '.arcgen/report.json'
        original = json.loads(path.read_text())
        with ExitStack() as stack:
            self.host(stack)
            for field, value in (('terminal', False), ('runtime_preserved', False), ('evaluation_stage', 'build-only')):
                path.write_text(json.dumps({**original, field: value}))
                with self.assertRaisesRegex(ValueError, 'No verified terminal'):
                    runner.freeze(self.case, self.packet)
                self.assertFalse((self.run / 'frozen.json').exists())

    def test_completed_result_is_validated_and_missing_comparison_is_rebuilt_without_rerun(self):
        self.execute()
        with ExitStack() as stack:
            self.host(stack)
            frozen = runner.freeze(self.case, self.packet)
            (self.run / 'result.json').write_text('{}')
            stack.enter_context(patch.object(runner, 'fixed_input', return_value=(b'', self.packet, {'baseline': True})))
            stack.enter_context(patch.object(runner, 'prepare'))
            repair = stack.enter_context(patch.object(runner, 'repair'))
            grade = stack.enter_context(patch.object(runner.host, 'score'))
            with patch.object(runner, 'load_run', side_effect=ValueError('Incomplete report')):
                with self.assertRaisesRegex(ValueError, 'Incomplete report'):
                    runner.work(self.case)
            with patch.object(runner, 'load_run', return_value={'frozen': frozen}) as load, \
                    patch.object(runner, 'compare', return_value={'counts': {'gained': 1}}):
                runner.work(self.case)
                load.assert_called_once_with(self.run, 100)
            self.assertTrue((self.run / 'comparison.json').exists())
            repair.assert_not_called()
            grade.assert_not_called()

    def test_interrupted_paid_marker_never_restarts_repair(self):
        with ExitStack() as stack:
            self.host(stack)
            stack.enter_context(patch.object(runner, 'fixed_input', return_value=(b'', self.packet, {})))
            stack.enter_context(patch.object(runner, 'prepare'))
            repair = stack.enter_context(patch.object(runner, 'repair'))
            (self.run / 'repair.started').touch()
            with self.assertRaisesRegex(RuntimeError, 'interrupted'):
                runner.work(self.case)
            repair.assert_not_called()

    @unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'cached Node/Chromium control is opt-in')
    def test_actual_receipt_app_lists_and_runs_frozen_suite_with_fresh_database(self):
        modules = Path(os.environ['ARC_TEST_APP_MODULES'])
        harness = Path(os.environ['ARC_TEST_HARNESS'])
        run = checks.run
        def install(command, output, **kwargs):
            if command[:2] == ['npm', 'ci']:
                (output / 'node_modules').symlink_to(modules, target_is_directory=True)
                return 0, ''
            return run(command, output, **kwargs)
        def browser(output):
            target = output / '.arcgen/harness'
            target.mkdir(parents=True, exist_ok=True)
            for name in ('node_modules', 'browsers'):
                (target / name).symlink_to(harness / name, target_is_directory=True)
            return {'ok': True}
        def repair(output, spec, tree, initial, evidence, remaining, **kwargs):
            self.assertEqual((initial['passed'], initial['total']), (1, 1))
            self.assertFalse(list((output / '.arcgen/e2e').glob('*.spec.ts')))
            return dict(reason='passed', web_profile='full', before=1, after=1, total=1)
        with ExitStack() as stack:
            self.patches(stack)
            stack.enter_context(patch.object(checks, 'run', side_effect=install))
            stack.enter_context(patch.object(browser_check, 'install', side_effect=browser))
            stack.enter_context(patch.object(agent, 'run', side_effect=repair))
            report = cold_repair.run(self.input, self.app, self.packet)
        self.assertEqual(report['stages']['final']['build_exit'], 0)
        self.assertTrue(report['terminal'])
        self.assertEqual(report['usage']['calls'], 0)


class LocalLaneTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix='arc-local-lanes-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_old_exclusive_worker_blocks_both_new_lanes(self):
        with (self.root / '.local-generation.lock').open('a') as old:
            fcntl.flock(old, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for lane in ('generation', 'repair'):
                with self.assertRaises(BlockingIOError), model_lane(self.root, lane, blocking=False):
                    self.fail('Must not overlap legacy generation')

    def test_independent_lanes_can_overlap_but_one_lane_cannot_duplicate(self):
        with model_lane(self.root, 'generation', blocking=False), model_lane(self.root, 'repair', blocking=False):
            for lane in ('generation', 'repair'):
                with self.assertRaises(BlockingIOError), model_lane(self.root, lane, blocking=False):
                    self.fail('Duplicate lane')
            with (self.root / '.local-generation.lock').open('a') as old:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(old, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with model_lane(self.root, 'repair', blocking=False):
            pass

    def test_build_only_can_overlap_legacy_but_not_another_build_only(self):
        with (self.root / '.local-generation.lock').open('a') as old:
            fcntl.flock(old, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with model_lane(self.root, 'build-only', blocking=False):
                with self.assertRaises(BlockingIOError), model_lane(self.root, 'build-only', blocking=False):
                    self.fail('Duplicate build-only measurement')
                for lane in ('generation', 'repair'):
                    with self.assertRaises(BlockingIOError), model_lane(self.root, lane, blocking=False):
                        self.fail('Legacy exclusion must remain intact')
        with model_lane(self.root, 'build-only', blocking=False):
            pass

    def test_build_only_can_overlap_new_lanes_and_releases_on_error(self):
        with model_lane(self.root, 'generation', blocking=False), model_lane(self.root, 'repair', blocking=False):
            with self.assertRaisesRegex(RuntimeError, 'probe'):
                with model_lane(self.root, 'build-only', blocking=False):
                    raise RuntimeError('probe')
            with model_lane(self.root, 'build-only', blocking=False):
                pass


if __name__ == '__main__':
    unittest.main()
