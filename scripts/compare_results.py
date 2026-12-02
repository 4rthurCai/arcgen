#!/usr/bin/env python3
"""Compare completed local independent evaluations without running or modifying either app."""

import argparse
import hashlib
import json
from pathlib import Path
import re


ANSI = re.compile(r'\x1b\[[0-9;]*m')


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def case_rows(report):
    rows = {}

    def visit(suite, parents):
        titles = parents + ([suite['title']] if suite.get('title') else [])
        for spec in suite.get('specs', []):
            for test in spec.get('tests', []):
                title = ' > '.join(titles + [spec['title']])
                key = (spec.get('file', suite.get('file')), test.get('projectName', ''), title)
                attempts = test.get('results', [])
                if (not key[0] or key in rows or len(attempts) != 1
                        or test.get('expectedStatus') != 'passed'
                        or test.get('status') not in ('expected', 'unexpected')
                        or attempts[0].get('retry', 0) != 0
                        or attempts[0].get('status') not in ('passed', 'failed', 'timedOut')):
                    raise ValueError('Incomplete, repeated or nonstandard case: ' + title)
                result = attempts[0]
                passed = result['status'] == 'passed'
                if passed != (test['status'] == 'expected'):
                    raise ValueError('Inconsistent case status: ' + title)
                errors = result.get('errors') or ([result['error']] if result.get('error') else [])
                messages = list(dict.fromkeys(ANSI.sub('', e.get('message', str(e))) for e in errors))
                rows[key] = dict(file=key[0], project=key[1], title=title,
                    passed=passed, status=result['status'], errors=[m[:2400] for m in messages[:3]])
        for child in suite.get('suites', []):
            visit(child, titles)

    for suite in report.get('suites', []):
        visit(suite, [])
    return rows


def load_run(directory, expected):
    if expected <= 0:
        raise ValueError('Expected full-suite count must be positive')
    directory = Path(directory).resolve()
    result = read_json(directory / 'result.json')
    frozen = read_json(directory / 'frozen.json')
    manifest = read_json(directory / 'kit/manifest.json')
    for field in ('agent', 'upstream', 'task', 'app_sha256'):
        if not result.get(field) or result[field] != frozen.get(field):
            raise ValueError('Result/frozen mismatch: ' + field)
    for field in ('agent', 'upstream', 'task'):
        if result[field] != manifest.get(field):
            raise ValueError('Result/kit mismatch: ' + field)
    if digest(directory / 'app.tar.gz') != result['app_sha256']:
        raise ValueError('Frozen application archive changed')
    kit = directory / 'kit'
    inputs = {key: value for key, value in manifest['files'].items()
              if key.startswith(('requirements/', 'grader/'))}
    actual = {path.relative_to(kit).as_posix() for prefix in ('requirements', 'grader')
              for path in (kit / prefix).rglob('*') if path.is_file() and 'node_modules' not in path.parts}
    if actual != inputs.keys() or any(not any(key.startswith(prefix + '/') for key in inputs)
                                     for prefix in ('requirements', 'grader')):
        raise ValueError('Requirement or grader file membership differs from manifest')
    for name, expected_hash in inputs.items():
        path = (kit / name).resolve()
        if not path.is_relative_to(kit) or digest(path) != expected_hash:
            raise ValueError('Requirement or grader file changed: ' + name)
    relative = Path(result['evidence'])
    evidence = (directory / relative).resolve()
    if relative.is_absolute() or not evidence.is_relative_to(directory):
        raise ValueError('Evidence must be inside its run directory')
    report = read_json(evidence)
    rows = case_rows(report)
    stats = report['stats']
    passed = sum(row['passed'] for row in rows.values())
    if (len(rows) != expected or report['config'].get('shard') is not None
            or report.get('errors') or stats['flaky'] or stats['skipped']
            or result['total'] != len(rows) or result['passed'] != passed
            or stats['expected'] != passed or stats['unexpected'] != len(rows) - passed
            or abs(result['pass_percent'] - 100 * passed / len(rows)) > 1e-6
            or not result.get('image')):
        raise ValueError('Incomplete report or inconsistent score')
    return dict(path=str(directory), result=result, rows=rows, inputs=inputs)


def describe(run):
    result = run['result']
    usage = result.get('usage') or {}
    return {**{k: result.get(k) for k in ('agent', 'passed', 'total', 'self_passed', 'self_total',
            'self_listed', 'generation_seconds', 'grading_seconds')},
        'path': run['path'], 'input_tokens': usage.get('prompt_tokens'),
        'cached_input_tokens': usage.get('cached_prompt_tokens'),
        'output_tokens': usage.get('completion_tokens'), 'failed_calls': usage.get('failed')}


def compare(before, after):
    for field in ('task', 'upstream', 'image'):
        if before['result'][field] != after['result'][field]:
            raise ValueError('Cannot compare different ' + field)
    if not before['inputs'] or before['inputs'] != after['inputs']:
        raise ValueError('Requirement or grader manifests differ')
    if before['rows'].keys() != after['rows'].keys():
        raise ValueError('Case membership differs; aggregate scores alone are not comparable')
    groups = {name: [] for name in ('gained', 'regressed', 'still_failing', 'still_passing')}
    for key in sorted(before['rows']):
        old, new = before['rows'][key], after['rows'][key]
        group = ('still_passing' if old['passed'] else 'gained') if new['passed'] else (
            'regressed' if old['passed'] else 'still_failing')
        row = {k: new[k] for k in ('file', 'project', 'title')}
        row.update(before_errors=old['errors'], after_errors=new['errors'])
        groups[group].append(row)
    return dict(task=after['result']['task'], upstream=after['result']['upstream'],
        before=describe(before), after=describe(after),
        counts={name: len(rows) for name, rows in groups.items()}, cases=groups)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('before', type=Path)
    parser.add_argument('after', type=Path)
    parser.add_argument('--expected', type=int, required=True,
                        help='Known complete suite size, independent of these result files')
    parser.add_argument('--json', action='store_true', help='Print structured evidence to stdout')
    args = parser.parse_args()
    try:
        comparison = compare(load_run(args.before, args.expected), load_run(args.after, args.expected))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(2, f'Cannot compare: {error}\n')
    if args.json:
        print(json.dumps(comparison, ensure_ascii=False, indent=2))
        return
    old, new = comparison['before'], comparison['after']
    print(f"{comparison['task']}: {old['passed']}/{old['total']} -> {new['passed']}/{new['total']}")
    print(', '.join(f'{key}={value}' for key, value in comparison['counts'].items()))
    for group in ('gained', 'regressed', 'still_failing'):
        for row in comparison['cases'][group]:
            print(f"[{group}] {row['title']}")
    print('Independent outcomes only. Errors describe the first blocked path, not its root cause.')
    print('Use --json for error excerpts, source revisions, self-test totals and measured usage.')


if __name__ == '__main__':
    main()
