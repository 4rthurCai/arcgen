"""Local independent comparisons reject incomplete or noncomparable evidence."""

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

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
