"""Host-only local navigation comparison. The CLI lists original tests without executing them."""

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from compare_results import case_rows, load_run
from final_input import evidence, host
from probe_final import deployment

# Identities come from the two completed independent reports. No assertion,
# scenario input or expected application content is copied into the agent.
REFERENCES = {
    'final-repair-github-fd2ff68f7c6d': '194633e4f2426ff6436e985d112d6c9a64264c38616ab5c404f75e2b12dbd63a',
    'followup-repair-github-243f9e401e6f': '45627584ac790bc14e397cc0a13a055951d700e838332a8a07a0d961559d6d3b',
}
GRADER = '087db795659ccad6564b26296c0e2ed47078b3e5447e5797330e9a8388dc023f'
MEMBERS = 'bc0dcf0bfe9b6f37cf19e9b7dbcb62e51702bdb1d05db3dd3e83f31a94cdbed1'
# These three shared misses had already reached the parent. Their navigation
# timing is tracked separately, outside the historical home/login group.
PARENT = {('REQ-2.2.2.spec.ts', 9), ('REQ-2.2.2.spec.ts', 31), ('REQ-2.3.spec.ts', 20)}
TESTS = 'arc-bench/github/tests'


def cases(report, *, listing=False):
    if report.get('errors') or report['config'].get('shard') is not None:
        raise ValueError('Incomplete Playwright report')
    rows = {}

    def visit(suite):
        for spec in suite.get('specs', []):
            key = (spec['file'], spec['line'], spec['title'])
            if key in rows or len(spec['tests']) != 1:
                raise ValueError('Unexpected test identity or multiplicity')
            test = spec['tests'][0]
            if test['projectName'] != 'chromium' or len(test['results']) != (0 if listing else 1):
                raise ValueError('Unexpected browser or attempt count')
            if listing:
                rows[key] = 'listed'
                continue
            attempt = test['results'][0]
            message = (attempt.get('error') or {}).get('message', '')
            status = attempt['status']
            rows[key] = ('navigation' if status == 'failed' and 'Could not find a visible navigation target' in message
                         else status)
        for child in suite.get('suites', []):
            visit(child)

    for suite in report['suites']:
        visit(suite)
    if not listing and len(case_rows(report)) != len(rows):
        raise ValueError('Ambiguous Playwright membership')
    return rows


def selection():
    groups = []
    for name, sha in REFERENCES.items():
        root = host.ROOT / 'outputs' / name
        run = load_run(root, 100)
        grader = {k.removeprefix('grader/'): v for k, v in run['inputs'].items() if k.startswith('grader/')}
        data = evidence.read(root, run['result']['evidence'])
        if evidence.digest(data) != sha or evidence.digest(evidence.encoded(grader)) != GRADER:
            raise ValueError('Changed reference or grader')
        groups.append({k for k, status in cases(json.loads(data)).items() if status == 'navigation'})
    shared = set.intersection(*groups)
    chosen = sorted(k for k in shared if k[:2] not in PARENT)
    if (len(shared) != 26 or len({k[:2] for k in chosen}) != 23
            or evidence.digest(evidence.encoded(chosen)) != MEMBERS):
        raise ValueError('Historical navigation selection changed')
    return chosen, grader


def verify(report, chosen, code, *, listing=False):
    rows = cases(report, listing=listing)
    if sorted(rows) != chosen:
        raise ValueError('Different tests executed')
    if listing:
        if code:
            raise ValueError('Listing failed')
        return len(rows)
    passed = sum(status == 'passed' for status in rows.values())
    stats = report['stats']
    if (code != int(passed != len(rows)) or stats['expected'] != passed
            or stats['unexpected'] != len(rows) - passed or stats['flaky'] or stats['skipped']):
        raise ValueError('Incomplete or inconsistent case outcomes')
    return dict(selection=MEMBERS, grader=GRADER, total=len(rows), passed=passed,
                navigation=sum(status == 'navigation' for status in rows.values()),
                outcomes=[rows[key] for key in chosen])


def original(root, chosen, grader, url=None):
    # The same file:line selectors drive listing and replay. Never add a parent
    # search, wait, alternative locator, retry or timeout to a test.
    def check():
        for name, sha in grader.items():
            if evidence.digest(evidence.read(root, name)) != sha:
                raise ValueError('Original grader bytes changed')
        if evidence.document(root / 'node_modules/@playwright/test', 'package.json')['version'] != '1.57.0':
            raise ValueError('Unexpected Playwright version')

    check()
    env = dict(host.environment(), ARC_BENCH_TEST_DIR=str(root / TESTS),
               ARC_BENCH_BASE_URL=url or 'http://127.0.0.1')
    args = ['node', 'node_modules/@playwright/test/cli.js', 'test', '--config', 'playwright.config.cjs',
            '--reporter=json', *(['--list'] if url is None else []), *[f'{f}:{n}' for f, n, _ in chosen]]
    result = subprocess.run(args, env=env, cwd=root, capture_output=True, timeout=295)
    check()
    return verify(json.loads(result.stdout), chosen, result.returncode, listing=url is None)


def compare_frozen(files, packet):
    """Called by the host only after it has verified a changed archive and its receipt."""
    app = evidence.index(files)
    if app != packet['app']:
        raise ValueError('Unexpected application bytes')
    with TemporaryDirectory(dir=host.ROOT / 'outputs') as temp:
        root, chosen, grader = prepare(Path(temp))
        with deployment(files, packet) as url:
            return dict(app=app['sha256'], **original(root, chosen, grader, url))


def prepare(root):
    chosen, grader = selection()
    for name, sha in grader.items():
        raw = evidence.read(host.UPSTREAM, name)
        if evidence.digest(raw) != sha:
            raise ValueError('Upstream test files differ from the historical input')
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    subprocess.run(['npm', 'ci', '--offline', '--ignore-scripts', '--no-audit', '--no-fund'],
                   cwd=root, env=host.environment(), check=True, timeout=120)
    return root, chosen, grader


if __name__ == '__main__':
    with TemporaryDirectory(dir=host.ROOT / 'outputs') as temp:
        count = original(*prepare(Path(temp)))
        print('Verified original selection', MEMBERS, 'listed', count, 'executed', 0)
