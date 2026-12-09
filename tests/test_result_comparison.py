"""Local independent comparisons reject incomplete or noncomparable evidence."""

import copy
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import compare_results as compare


def write(path, value):
    path.write_text(json.dumps(value))


class ResultComparisonTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def fixture(self, name, passing):
        path = self.root / name
        path.mkdir()
        (path / 'app.tar.gz').write_bytes(name.encode())
        data = dict(agent=name, upstream='pinned', task='demo', image='fixed-browser',
                    app_sha256=compare.digest(path / 'app.tar.gz'))
        write(path / 'frozen.json', data)
        data.update(passed=len(passing), total=4, pass_percent=25 * len(passing), evidence='evidence.json')
        write(path / 'result.json', data)
        hashes = {}
        for file, text in {'requirements/requirements.yaml': 'same source', 'grader/test.ts': 'same tests'}.items():
            target = path / 'kit' / file
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
            hashes[file] = compare.digest(target)
        write(path / 'kit/manifest.json', dict(agent=name, upstream='pinned', task='demo', files=hashes))
        specs = []
        for number in range(4):
            passed = number in passing
            specs.append(dict(title=f'Case {number}', file='flows.spec.ts', tests=[dict(
                expectedStatus='passed', projectName='browser', status='expected' if passed else 'unexpected',
                results=[dict(status='passed' if passed else 'timedOut', errors=[] if passed else [
                    dict(message='Timeout'), dict(message="\x1b[31mWaiting for 'Save'\x1b[39m")])])]))
        report = dict(config=dict(shard=None), suites=[dict(title='file', suites=[dict(title='group', specs=specs)])], errors=[],
                      stats=dict(expected=len(passing), unexpected=4-len(passing), flaky=0, skipped=0))
        write(path / 'evidence.json', report)
        return path

    def change(self, path, file, edit):
        value = compare.read_json(path / file)
        edit(value)
        write(path / file, value)

    def phase_fixture(self, name, passing, phase='before-feedback', profile='full'):
        path = self.fixture(name, passing)
        source = path / 'phase-input'
        source.mkdir()
        (path / 'app.tar.gz').rename(source / 'app.tar.gz')
        frozen = compare.read_json(path / 'frozen.json')
        experiment = dict(web_profile=profile, phase_artifacts=True)
        frozen.update(experiment=experiment, phase=phase, source_attempt='a' * 32,
            phase_manifest_sha256='b' * 64,
            phase_provenance={k:'c' * 64 for k in ('source','compiler','config','own_tests')},
            runtime_config={'WEB_PROFILE':profile, 'REQUESTED_WEB_PROFILE':profile},
            self_passed=None if phase == 'before-feedback' else 4,
            usage={'prompt_tokens':120, 'cached_prompt_tokens':100, 'completion_tokens':20},
            compilation_total={'generation_seconds':50, 'usage':{'prompt_tokens':300}})
        write(source / 'frozen.json', frozen)
        (path / 'frozen.json').unlink()
        self.change(path, 'kit/manifest.json', lambda r: r.update(experiment=experiment))
        self.change(path, 'result.json', lambda r: r.update(frozen))
        return path

    def test_phase_inputs_compare_by_case_and_keep_stage_profile_and_usage_basis(self):
        before = self.phase_fixture('first', {0,1})
        after = self.phase_fixture('repaired', {1,2}, 'after-repair', 'core-guidance')
        result = compare.compare(compare.load_run(before,4), compare.load_run(after,4))
        self.assertEqual(result['counts'], dict(gained=1, regressed=1, still_failing=1, still_passing=1))
        self.assertEqual(result['before']['phase'], 'before-feedback')
        self.assertIsNone(result['before']['self_passed'])
        self.assertEqual(result['after']['phase'], 'after-repair')
        self.assertEqual(result['after']['experiment']['web_profile'], 'core-guidance')
        self.assertEqual(result['after']['effective_web_profile'], 'core-guidance')
        self.assertEqual(result['after']['input_tokens'], 120)
        self.assertEqual(result['after']['compilation_total']['usage']['prompt_tokens'], 300)
        self.assertEqual(Path(result['before']['frozen_path']), before.resolve() / 'phase-input')

    def test_build_only_grade_keeps_its_label_and_uses_the_same_case_outcomes(self):
        before = self.fixture('generated', {0, 1})
        selected = compare.Experiment(build_only=True).metadata()
        for name in ('result.json', 'frozen.json'):
            self.change(before, name, lambda r: r.update(experiment=selected,
                evaluation_stage='build-only', build_stop_reason='finished'))
        self.change(before, 'kit/manifest.json', lambda r: r.update(experiment=selected))
        after = self.fixture('repaired', {0, 1, 2})
        result = compare.compare(compare.load_run(before, 4), compare.load_run(after, 4))
        self.assertEqual(result['before']['phase'], 'build-only')
        self.assertEqual(result['before']['build_stop_reason'], 'finished')
        self.assertEqual(result['after']['phase'], 'final')
        self.assertEqual(result['counts'], dict(gained=1, regressed=0, still_failing=1, still_passing=2))

    def test_phase_identity_is_checked_even_when_application_bytes_match(self):
        mutations = [lambda r: r.update(source_attempt='d' * 32),
                     lambda r: r.update(phase='after-repair'),
                     lambda r: r.update(phase_manifest_sha256='e' * 64),
                     lambda r: r['phase_provenance'].update(own_tests='f' * 64),
                     lambda r: r['runtime_config'].update(WEB_PROFILE='core'),
                     lambda r: r['usage'].update(prompt_tokens=1),
                     lambda r: r.pop('phase'), lambda r: r.pop('source_attempt')]
        for i, mutate in enumerate(mutations):
            path = self.phase_fixture(str(i), {0,1})
            self.change(path, 'result.json', mutate)
            with self.subTest(mutation=i), self.assertRaisesRegex(ValueError, 'phase identity|metadata mismatch'):
                compare.load_run(path,4)

    def test_phase_input_has_no_final_archive_fallback(self):
        path = self.phase_fixture('missing', {0,1})
        for name in ('frozen.json','app.tar.gz'):
            (path / 'phase-input' / name).rename(path / name)
        with self.assertRaises(FileNotFoundError):
            compare.load_run(path,4)

    def test_incomplete_or_invalid_phase_basis_cannot_validate_itself(self):
        mutations = [lambda r:r.pop('phase'), lambda r:r.update(phase='unknown'),
            lambda r:r.update(source_attempt=12345678901234567890123456789012),
            lambda r:r.update(phase_manifest_sha256=''),
            lambda r:r['phase_provenance'].pop('own_tests')]
        for i, mutate in enumerate(mutations):
            path = self.phase_fixture(f'basis-{i}', {0,1})
            self.change(path,'phase-input/frozen.json',mutate)
            self.change(path,'result.json',mutate)
            with self.subTest(mutation=i), self.assertRaisesRegex(ValueError, 'phase identity'):
                compare.load_run(path,4)

    def test_external_frozen_regrade_requires_explicit_matching_input(self):
        path = self.fixture('external', {0,1})
        source = self.root / 'original'
        source.mkdir()
        for name in ('frozen.json','app.tar.gz'):
            (path / name).rename(source / name)
        with self.assertRaises(FileNotFoundError):
            compare.load_run(path,4)
        actual = compare.load_run(path,4,frozen_directory=source)
        self.assertEqual(compare.describe(actual)['phase'], 'final')
        output = io.StringIO()
        with patch.object(sys, 'argv', ['compare_results.py',str(path),str(path),'--expected','4',
                '--before-frozen',str(source),'--after-frozen',str(source),'--json']), redirect_stdout(output):
            compare.main()
        self.assertEqual(json.loads(output.getvalue())['counts']['still_passing'],2)
        (source / 'app.tar.gz').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'archive changed'):
            compare.load_run(path,4,frozen_directory=source)

    def test_phase_kit_experiment_and_complete_report_still_must_agree(self):
        path = self.phase_fixture('kit', {0,1})
        self.change(path,'kit/manifest.json',lambda r:r['experiment'].update(web_profile='core'))
        with self.assertRaisesRegex(ValueError, 'experiment mismatch'):
            compare.load_run(path,4)
        path = self.phase_fixture('report', {0,1})
        self.change(path,'evidence.json',lambda r:r['suites'][0]['suites'][0]['specs'].pop())
        with self.assertRaisesRegex(ValueError, 'Incomplete report'):
            compare.load_run(path,4)

    def test_matches_cases_not_aggregate_scores_and_preserves_both_errors(self):
        before = self.fixture('old', {0, 1})
        after = self.fixture('new', {1, 2})
        result = compare.compare(compare.load_run(before, 4), compare.load_run(after, 4))
        self.assertEqual(result['counts'], dict(gained=1, regressed=1, still_failing=1, still_passing=1))
        self.assertEqual(result['cases']['regressed'][0]['title'], 'file > group > Case 0')
        self.assertEqual(result['cases']['regressed'][0]['after_errors'], ['Timeout', "Waiting for 'Save'"])
        self.assertEqual(result['cases']['gained'][0]['title'], 'file > group > Case 2')
        self.assertIsNone(result['after']['input_tokens'])
        self.assertEqual(result['cases']['still_failing'][0]['before_errors'], ['Timeout', "Waiting for 'Save'"])

    def test_rejects_mismatched_inputs_and_same_count_different_cases(self):
        old = compare.load_run(self.fixture('old', {0, 1}), 4)
        new = compare.load_run(self.fixture('new', {0, 1}), 4)
        for field in ('task', 'upstream', 'image'):
            other = copy.deepcopy(new)
            other['result'][field] = 'different'
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'different'):
                compare.compare(old, other)
        other = copy.deepcopy(new)
        other['inputs']['grader/test.ts'] = 'different'
        with self.assertRaisesRegex(ValueError, 'manifests differ'):
            compare.compare(old, other)
        key = next(iter(new['rows']))
        new['rows'][('other.ts', key[1], key[2])] = new['rows'].pop(key)
        with self.assertRaisesRegex(ValueError, 'membership differs'):
            compare.compare(old, new)

    def test_rejects_incomplete_duplicate_retry_and_expected_failure_results(self):
        def tests(report):
            return report['suites'][0]['suites'][0]['specs']
        mutations = [
            lambda r: r['errors'].append({'message': 'runner crashed'}),
            lambda r: tests(r).pop(),
            lambda r: tests(r).append(copy.deepcopy(tests(r)[0])),
            lambda r: tests(r)[0]['tests'][0]['results'].clear(),
            lambda r: tests(r)[0]['tests'][0]['results'].append({'status': 'passed'}),
            lambda r: tests(r)[0]['tests'][0]['results'][0].update(retry=1),
            lambda r: tests(r)[0]['tests'][0].update(expectedStatus='failed'),
            lambda r: tests(r)[0]['tests'][0].update(status='skipped'),
            lambda r: r['stats'].update(flaky=1),
            lambda r: r['stats'].update(expected=3),
            lambda r: r['config'].update(shard={'current': 1, 'total': 2}),
        ]
        for i, mutate in enumerate(mutations):
            path = self.fixture(str(i), {0, 1})
            self.change(path, 'evidence.json', mutate)
            with self.subTest(mutation=i), self.assertRaises(ValueError):
                compare.load_run(path, 4)

    def test_rejects_changed_archive_manifest_source_and_stale_summary(self):
        path = self.fixture('archive', {0, 1})
        (path / 'app.tar.gz').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'archive changed'):
            compare.load_run(path, 4)
        path = self.fixture('source', {0, 1})
        (path / 'kit/grader/test.ts').write_text('weakened test')
        with self.assertRaisesRegex(ValueError, 'file changed'):
            compare.load_run(path, 4)
        path = self.fixture('summary', {0, 1})
        self.change(path, 'result.json', lambda r: r.update(passed=4, pass_percent=100))
        with self.assertRaisesRegex(ValueError, 'inconsistent score'):
            compare.load_run(path, 4)
        path = self.fixture('revision', {0, 1})
        self.change(path, 'kit/manifest.json', lambda r: r.update(agent='unrelated'))
        with self.assertRaisesRegex(ValueError, 'Result/kit mismatch'):
            compare.load_run(path, 4)

    def test_rejects_outside_evidence_path(self):
        path = self.fixture('outside', {0, 1})
        self.change(path, 'result.json', lambda r: r.update(evidence='../other/evidence.json'))
        with self.assertRaisesRegex(ValueError, 'inside its run'):
            compare.load_run(path, 4)

    def test_rejects_unregistered_input_and_missing_input_tree(self):
        for prefix in ('requirements', 'grader'):
            path = self.fixture(prefix, {0, 1})
            (path / 'kit' / prefix / 'extra.ts').write_text('new data')
            with self.subTest(prefix=prefix), self.assertRaisesRegex(ValueError, 'membership differs'):
                compare.load_run(path, 4)
        path = self.fixture('empty', {0, 1})
        (path / 'kit/requirements/requirements.yaml').unlink()
        self.change(path, 'kit/manifest.json', lambda r: r['files'].pop('requirements/requirements.yaml'))
        with self.assertRaisesRegex(ValueError, 'membership differs'):
            compare.load_run(path, 4)

    def test_rejects_consistently_reduced_denominator_against_known_suite_size(self):
        path = self.fixture('reduced', {0, 1})
        def remove(report):
            report['suites'][0]['suites'][0]['specs'].pop(0)
            report['stats']['expected'] = 1
        self.change(path, 'evidence.json', remove)
        self.change(path, 'result.json', lambda r: r.update(passed=1, total=3, pass_percent=100/3))
        with self.assertRaisesRegex(ValueError, 'Incomplete report'):
            compare.load_run(path, 4)


if __name__ == '__main__':
    unittest.main()
