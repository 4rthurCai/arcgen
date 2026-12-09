"""No-model controls for experiment identity, isolation and detached launch arguments."""

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from holdout_profile import Experiment, PROFILES, compiler_launch, phase_evidence
import sheet_holdout as runner


class HoldoutProfileTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="profile's space ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.revision = 'a' * 40
        for key, value in dict(ROOT=self.root, RUN=self.root / 'run', KIT=self.root / 'run/kit',
                               APP=self.root / 'run/app', TASK='sheet', AGENT=self.revision,
                               EXPERIMENT=Experiment()).items():
            guard = patch.object(runner, key, value)
            guard.start()
            self.addCleanup(guard.stop)

    def test_profiles_have_distinct_stable_identities_and_legacy_defaults(self):
        selections = [Experiment(name, capture) for name in PROFILES for capture in (False, True)]
        self.assertEqual(len({value.suffix() for value in selections}), 2 * len(PROFILES))
        self.assertEqual(Experiment().suffix(), '')
        self.assertEqual(Experiment.from_record({'old': 'metadata'}), Experiment())
        for value in selections:
            self.assertEqual(Experiment.from_record({'experiment': value.metadata()}), value)
        for value in (None, [], {'web_profile': 'unknown'}, {'phase_artifacts': 'false'},
                      {'phase_artifacts': 1}, {'undeclared': 'option'}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                Experiment.from_record({'experiment': value})

    def test_work_selects_separate_lane_only_for_build_only(self):
        for build_only in (False, True):
            with self.subTest(build_only=build_only), \
                    patch.object(runner, 'EXPERIMENT', Experiment(build_only=build_only)), \
                    patch.object(runner, 'completed', return_value=False), \
                    patch.object(runner, 'verify_kit'), \
                    patch.object(runner, 'model_lane') as lane, \
                    patch.object(runner, 'generate') as generate, \
                    patch.object(runner, 'freeze'), \
                    patch.object(runner, 'score') as score, redirect_stdout(io.StringIO()):
                runner.work()
                lane.assert_called_once_with(runner.RUN.parent, 'build-only' if build_only else 'generation')
                generate.assert_called_once()
                score.assert_called_once()

    def test_build_only_identity_is_explicit_and_requires_a_compatible_compiler(self):
        selected = Experiment('full', False, True)
        self.assertEqual(selected.suffix(), '-full-build-only')
        self.assertEqual(selected.compiler_args(), ['--build-only'])
        self.assertEqual(Experiment().compiler_args(), [])
        self.assertNotIn('build_only', Experiment().metadata())
        self.assertEqual(Experiment.from_record({'experiment': selected.metadata()}), selected)
        for record in ({'build_only': 1}, {'build_only': 'true'}, {'web_profile': 'full-early', 'build_only': True}):
            with self.assertRaises(ValueError):
                Experiment.from_record({'experiment': record})
        with self.assertRaisesRegex(RuntimeError, 'does not support build-only'):
            selected.verify_release(self.root)
        (self.root / 'main.py').write_text("parser.add_argument('--build-only')\n")
        selected.verify_release(self.root)
        path, call = self.launch(['--task', 'github', *selected.worker_args()])
        self.assertEqual(path.name, 'upstream-linux-github-' + self.revision[:12] + selected.suffix())
        arguments = call.args[0][2:]
        self.assertIn('--build-only', arguments)
        self.assertEqual(self.launch(arguments, worker=True), (path, selected))

    def test_build_only_freeze_uses_build_result_and_never_invents_a_self_score(self):
        runner.APP.mkdir(parents=True)
        (runner.APP / '.arcgen').mkdir()
        (runner.APP / 'package.json').write_text('{}')
        report = {'evaluation_stage': 'build-only', 'usage': {'calls': 2, 'failed': 0}, 'elapsed': 8,
            'stages': {'modules': {'web_profile': 'full', 'reason': 'step_limit'},
                       'build': {'build_exit': 1, 'smoke': {}}}}
        runner.save(runner.APP / '.arcgen/report.json', report)
        selected = Experiment(build_only=True)
        with patch.object(runner, 'EXPERIMENT', selected):
            runner.freeze()
        frozen = json.loads((runner.RUN / 'frozen.json').read_text())
        self.assertEqual(frozen['evaluation_stage'], 'build-only')
        self.assertEqual(frozen['build_stop_reason'], 'step_limit')
        self.assertEqual(frozen['build_exit'], 1)
        for key in ('self_passed', 'self_total', 'self_test', 'self_listed'):
            self.assertIsNone(frozen[key])
        for unexpected in ('acceptance_generation', 'acceptance_initial', 'agent', 'final'):
            with self.subTest(unexpected=unexpected), self.assertRaisesRegex(RuntimeError, 'isolated build-only'):
                selected.observed_profiles({**report, 'stages': {**report['stages'], unexpected: {}}})
        with self.assertRaisesRegex(RuntimeError, 'isolated build-only'):
            selected.observed_profiles({key: value for key, value in report.items() if key != 'evaluation_stage'})
        for stages in ({'vision': {'described': 1}}, {'modules': {'reason': 'finished'}},
                       {'build': {'build_exit': 0}}, {'modules': {'reason': 'finished'}, 'build': {'build_exit': True}}):
            with self.subTest(stages=stages), self.assertRaisesRegex(RuntimeError, 'no terminal build evidence'):
                selected.observed_profiles({**report, 'stages': stages})
        selected.observed_profiles({**report, 'stages': {
            'modules': {'checker_error': 'Builder attempt failed'}, 'build': {'build_exit': 1}}})

    def test_child_flags_override_configuration_without_exposing_credentials_or_relaunching(self):
        local_config = self.root / 'fixture.env'
        local_config.write_text('OPENAI_API_KEY=test-only\nOPENAI_BASE_URL=https://unit.invalid\n'
            'ARC_WEB_PROFILE=core\nARC_PHASE_ARTIFACTS=1\nARC_SPEC=1\nARC_SINGLE_AGENT=0\n'
            'all_proxy=unused\nALL_PROXY=unused\n')
        probe = '''import json, os, sys
assert os.environ['OPENAI_API_KEY'] == 'test-only'
assert os.environ['OPENAI_BASE_URL'] == 'https://unit.invalid'
assert 'all_proxy' not in os.environ and 'ALL_PROXY' not in os.environ
print(json.dumps({k: os.environ[k] for k in ('ARC_WEB_PROFILE', 'ARC_PHASE_ARTIFACTS',
    'ARC_SPEC', 'ARC_SINGLE_AGENT', 'ARC_ASSUME_PREFIX_CACHE', 'ARC_WAIT_FOR_NETWORK')}))
print(sys.argv[1])
'''
        probe_path = self.root / 'probe.py'
        probe_path.write_text(probe)
        literal = 'argument $(touch unwanted) `false` ; untouched'
        for selection in (Experiment(), Experiment('core-guidance', True), Experiment('core-feedback')):
            marker = self.root / (selection.web_profile + '.started')
            command = compiler_launch(local_config, marker, [sys.executable, str(probe_path), literal], selection)
            result = subprocess.run(command, capture_output=True, text=True, env={'PATH': os.defpath}, check=True)
            output, argument = result.stdout.splitlines()
            observed = json.loads(output)
            self.assertEqual(observed['ARC_WEB_PROFILE'], selection.web_profile)
            self.assertEqual(observed['ARC_PHASE_ARTIFACTS'], str(int(selection.phase_artifacts)))
            self.assertEqual(observed['ARC_SPEC'], '1' if selection == Experiment() else '0')
            self.assertEqual(observed['ARC_SINGLE_AGENT'], '0' if selection == Experiment() else '1')
            self.assertEqual(observed['ARC_ASSUME_PREFIX_CACHE'], '1')
            self.assertEqual(observed['ARC_WAIT_FOR_NETWORK'], '1')
            self.assertEqual(argument, literal)
            self.assertNotIn('test-only', result.stdout + result.stderr + repr(command))
            duplicate = subprocess.run(command, capture_output=True, text=True, env={'PATH': os.defpath})
            self.assertNotEqual(duplicate.returncode, 0)
            self.assertEqual(duplicate.stdout, '')

    def test_parent_and_grader_environment_excludes_model_and_experiment_settings(self):
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'test-only', 'OPENAI_BASE_URL': 'https://unit.invalid',
                                    'ARC_WEB_PROFILE': 'core', 'ARC_PHASE_ARTIFACTS': '1'}, clear=True):
            env = runner.environment()
        self.assertFalse(any(key.startswith(('ARC_', 'OPENAI_')) for key in env))
        self.assertNotIn('test-only', repr(env))

    def test_prepared_kit_rejects_another_profile_and_missing_capability(self):
        runner.KIT.mkdir(parents=True)
        manifest = dict(agent=self.revision, upstream=runner.BENCH, task='sheet', files={})
        runner.save(runner.KIT / 'manifest.json', manifest)
        with patch.object(runner, 'EXPERIMENT', Experiment('core-guidance')):
            with self.assertRaisesRegex(RuntimeError, 'experiment mismatch'):
                runner.verify_kit()
        with self.assertRaisesRegex(RuntimeError, 'does not support'):
            Experiment('core', True).verify_release(runner.KIT / 'agent')
        agent = runner.KIT / 'agent/arcgen'
        agent.mkdir(parents=True)
        (agent / 'web_profile.py').write_text('')
        (agent / 'phase_artifacts.py').write_text('')
        Experiment('core', True).verify_release(runner.KIT / 'agent')

    def launch(self, arguments, *, worker=False):
        with patch.object(sys, 'argv', ['sheet_holdout.py', *arguments]), \
                patch.object(runner.subprocess, 'check_output', return_value=self.revision + '\n'), \
                patch.object(runner.subprocess, 'Popen', return_value=SimpleNamespace(pid=123)) as spawn, \
                patch.object(runner, 'completed', return_value=False), \
                patch.object(runner, 'work') as work, patch.object(runner.os, 'fstat'), \
                redirect_stdout(io.StringIO()):
            runner.main()
            if worker:
                work.assert_called_once()
                spawn.assert_not_called()
                return runner.RUN, runner.EXPERIMENT
            work.assert_not_called()
            return runner.RUN, spawn.call_args

    def test_detached_worker_retains_explicit_flags_and_default_paths(self):
        for selection in (Experiment(), Experiment('full', True), Experiment('core-guidance', True)):
            path, call = self.launch(['--task', 'github', '--revision', self.revision, *selection.worker_args()])
            self.assertEqual(path.name, 'upstream-linux-github-' + self.revision[:12] + selection.suffix())
            args = call.args[0][2:]
            self.assertIn('--web-profile', args)
            self.assertEqual(args[args.index('--web-profile') + 1], selection.web_profile)
            self.assertEqual('--phase-artifacts' in args, selection.phase_artifacts)
            self.assertFalse(any(key.startswith(('ARC_', 'OPENAI_')) for key in call.kwargs['env']))
            self.assertEqual(self.launch(args, worker=True), (path, selection))

    def frozen(self, selection):
        source = self.root / 'source'
        source.mkdir(exist_ok=True)
        (source / 'app.tar.gz').write_bytes(b'frozen app placeholder')
        record = dict(agent=self.revision, upstream=runner.BENCH, task='sheet',
                      app_sha256=runner.data_hash(source / 'app.tar.gz'), experiment=selection.metadata())
        runner.save(source / 'frozen.json', record)
        return source, record

    def test_frozen_scoring_inherits_identity_and_cannot_override_it(self):
        selection = Experiment('core-feedback', True)
        source, record = self.frozen(selection)
        path, call = self.launch(['--task', 'sheet', '--frozen', str(source)])
        self.assertEqual(path.name, 'upstream-linux-sheet-' + self.revision[:12] + selection.suffix()
                         + '-' + record['app_sha256'][:12])
        args = call.args[0][2:]
        self.assertNotIn('--web-profile', args)
        self.assertEqual(self.launch(args, worker=True), (path, selection))
        with patch.object(runner, 'EXPERIMENT', Experiment()), self.assertRaisesRegex(RuntimeError, 'experiment mismatch'):
            runner.score(None, 100, diagnostic=True, frozen_run=source)
        for arguments in (['--web-profile', 'core'], ['--phase-artifacts'], ['--build-only'],
                          ['--task', 'sheet', '--build-only', '--web-profile', 'full-early'],
                          ['--task', 'sheet', '--frozen', str(source), '--build-only'],
                          ['--task', 'sheet', '--frozen', str(source), '--web-profile', 'full']):
            with patch.object(sys, 'argv', ['sheet_holdout.py', *arguments]), \
                    patch.object(runner.subprocess, 'Popen', side_effect=AssertionError('No worker allowed')), \
                    redirect_stdout(io.StringIO()), patch('sys.stderr', io.StringIO()), self.assertRaises(SystemExit):
                runner.main()

    def test_saved_results_cannot_satisfy_a_different_experiment(self):
        runner.RUN.mkdir()
        runner.save(runner.RUN / 'result.json', dict(agent=self.revision, upstream=runner.BENCH,
            task='sheet', image=runner.LINUX_IMAGE, experiment=Experiment('core').metadata()))
        with self.assertRaisesRegex(RuntimeError, 'different experiment'):
            runner.completed(True)
        with patch.object(runner, 'EXPERIMENT', Experiment('core')):
            self.assertTrue(runner.completed(True))

    def test_frozen_record_keeps_observed_profile_and_phase_location(self):
        runner.APP.mkdir(parents=True)
        (runner.APP / '.arcgen').mkdir()
        (runner.APP / 'package.json').write_text('{}')
        selection = Experiment('core-guidance', True)
        report = {'usage': {'calls': 4, 'failed': 0}, 'elapsed': 8,
                  'phase_artifacts': '.arcgen/phase-artifacts/attempt',
                  'stages': {'modules': {'web_profile': 'core-guidance'},
                             'agent': {'web_profile': 'core-guidance', 'after': 1, 'total': 2},
                             'final': {'build_exit': 0, 'smoke': {'ok': True}}}}
        runner.save(runner.APP / '.arcgen/report.json', report)
        with patch.object(runner, 'EXPERIMENT', selection):
            runner.freeze()
        frozen = json.loads((runner.RUN / 'frozen.json').read_text())
        self.assertEqual(frozen['experiment'], selection.metadata())
        self.assertEqual(frozen['observed_web_profiles'], {'modules': 'core-guidance', 'agent': 'core-guidance'})
        self.assertEqual(frozen['web_profile_confirmation'], 'confirmed')
        self.assertEqual(frozen['phase_artifacts']['directory'], report['phase_artifacts'])
        self.assertEqual(frozen['phase_artifacts']['status'], 'absent')
        self.assertEqual((frozen['self_passed'], frozen['self_total']), (1, 2))
        own = report['stages']['agent']
        own.update(after=None, total=None, self_test={
            'final': {'status': 'unverified', 'passed': None, 'total': None, 'reason': 'deadline', 'revision': 3},
            'last_complete': {'passed': 1, 'total': 2, 'revision': 1},
            'best_checkpoint': {'passed': 1, 'total': 2, 'revision': 1}})
        runner.save(runner.APP / '.arcgen/report.json', report)
        with patch.object(runner, 'EXPERIMENT', selection):
            runner.freeze()
        unverified = json.loads((runner.RUN / 'frozen.json').read_text())
        self.assertIsNone(unverified['self_passed'])
        self.assertIsNone(unverified['self_total'])
        self.assertEqual(unverified['self_test'], own['self_test'])
        for wrong in ({'modules': {}}, {'modules': {'web_profile': 'full'}}):
            with self.subTest(stages=wrong), self.assertRaises(RuntimeError):
                selection.observed_profiles({'stages': wrong})
        self.assertEqual(Experiment().observed_profiles({'stages': {'modules': {}}}), {})

    def test_phase_availability_needs_real_manifests_and_matching_archives(self):
        app = self.root / 'app'
        relative = '.arcgen/phase-artifacts/attempt'
        report = {'phase_artifacts': relative}
        self.assertEqual(phase_evidence(app, {}, True)['status'], 'absent')
        self.assertEqual(phase_evidence(app, report, False)['status'], 'not_requested')
        for label in ('before-feedback', 'after-repair'):
            folder = app / relative / label
            folder.mkdir(parents=True)
            (folder / 'app.tar.gz').write_bytes(b'archive placeholder')
            record = {'boundary': label, 'status': 'captured', 'build_exit': 1, 'smoke_ok': False,
                      'archive_sha256': runner.data_hash(folder / 'app.tar.gz')}
            runner.save(folder / 'manifest.json', record)
            evidence = phase_evidence(app, report, True)
            self.assertEqual(evidence['status'], 'partial' if label == 'before-feedback' else 'complete')
            self.assertEqual(evidence['boundaries'][label]['build_exit'], 1)
            self.assertFalse(evidence['boundaries'][label]['smoke_ok'])
        (folder / 'app.tar.gz').write_bytes(b'changed')
        self.assertEqual(phase_evidence(app, report, True)['status'], 'invalid')
        for label in ('before-feedback', 'after-repair'):
            runner.save(app / relative / label / 'manifest.json', {'boundary': label, 'status': 'unavailable'})
        self.assertEqual(phase_evidence(app, report, True)['status'], 'unavailable')
        manifest = app / relative / 'after-repair/manifest.json'
        manifest.write_text('malformed')
        self.assertEqual(phase_evidence(app, report, True)['status'], 'invalid')
        manifest.unlink()
        manifest.symlink_to(app / relative / 'before-feedback/manifest.json')
        self.assertEqual(phase_evidence(app, report, True)['status'], 'invalid')
        manifest.unlink()
        os.mkfifo(manifest)
        self.assertEqual(phase_evidence(app, report, True)['status'], 'invalid')
        manifest.unlink()
        runner.save(manifest, {'boundary': 'after-repair', 'status': 'captured', 'archive_sha256': 'unused'})
        archive = manifest.with_name('app.tar.gz')
        archive.unlink()
        os.mkfifo(archive)
        self.assertEqual(phase_evidence(app, report, True)['status'], 'invalid')
        for path in ('../private', '/tmp/elsewhere', '.arcgen/phase-artifacts/../elsewhere'):
            self.assertEqual(phase_evidence(app, {'phase_artifacts': path}, True)['status'], 'invalid')


if __name__ == '__main__':
    unittest.main()
