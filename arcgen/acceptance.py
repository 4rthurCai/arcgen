"""Requirement-only UI scenarios, immutable to the repair agent, with failure evidence."""

import base64
import json
import re
import shutil
import time
from pathlib import Path

from arcgen import checks, contract, llm, log, requirements, vision
from arcgen.parallel import parallel_map

PROMPT = '''Write executable Playwright acceptance tests from the source scenarios, not app implementation.
Return only TypeScript. Import {test, expect} from '../harness/acceptance_fixture.cjs'; no other imports.
Exactly one test per assigned scenario, title starts with its scenario ID and a space. Execute EVERY
Given/When/Then, including UI-created prerequisites, via real browser actions; use test.step with the source
step ID and Given/When/Then text. Helpers stay in this file. Start each test with page.goto('/').
Use unique suffixes for UI-created entities. Existing Given accounts/data are already seeded by the app.
Use exact source names with getByRole/getByLabel/getByPlaceholder({exact:true}); resolve dynamic names
from the scenario data, scope item controls inside the named item. status/alert/region/dialog names require
aria-label; assert the source's literal ARIA states. Do not guess selectors, labels, paths or seed values.
Use reference screenshot facts for control types omitted from prose (radio choices versus selects).
Explicit requirement role/name markers take priority over screenshot decoration. Do not copy decorative
asterisks/colons into labels or impose a control type unsupported by either source.
Do not invent requirements beyond the source; do not weaken source assertions to accommodate an app.
Each test has 10 seconds, one worker, zero retries, fresh browser context; database is fresh per suite.
Clock from source is installed by the fixture. Shared database means each test must create its own mutable
prerequisites via UI, not depend on another test. No API requests, fetch, evaluate, app source reads, require,
fixed sleeps, skip/fixme/only/fail, timeout overrides, or swallowed assertion failures.
'''


def setup(output):
    harness, e2e = output / '.arcgen/harness', output / '.arcgen/e2e'
    harness.mkdir(parents=True, exist_ok=True)
    e2e.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(Path(__file__).with_name('acceptance_fixture.cjs'), harness / 'acceptance_fixture.cjs')
    (harness / 'acceptance.config.cjs').write_text("module.exports = {testDir:'../e2e', timeout:10000, "
        "workers:1, retries:0, fullyParallel:false, reporter:'json', "
        "use:{baseURL:process.env.ARC_TEST_URL, headless:true}, outputDir:'../test-results'};\n")


def command(output, extra, target, env=None, timeout=600):
    harness = output / '.arcgen/harness'
    target.unlink(missing_ok=True)
    return checks.run(['node', str(harness / 'node_modules/@playwright/test/cli.js'), 'test',
        '--config', str(harness / 'acceptance.config.cjs'), *extra], output, timeout=timeout,
        env={'PLAYWRIGHT_BROWSERS_PATH': str(harness / 'browsers'),
            'PLAYWRIGHT_JSON_OUTPUT_NAME': str(target), **(env or {})})


def specs(report):
    for suite in report.get('suites', []):
        yield from suite.get('specs', [])
        yield from specs(suite)


def error_key(message):
    clean = re.sub(r'\x1b\[[0-9;]*m', '', message)
    return re.split(r'\n\s*(?:>?\s*\d+\s*\||at )', clean, maxsplit=1)[0].strip()


def generate(tree, output, installed, descriptions=None):
    started = time.monotonic()
    setup(output)
    groups = tree.nodes[tree.root].children or [tree.root]
    # A root may itself have scenarios; include them without duplicating its descendants.
    if tree.nodes[tree.root].scenarios and groups != [tree.root]:
        groups = [tree.root, *groups]
    source = requirements.render(tree)
    system = PROMPT + '\nFull source (reference/prerequisite context):\n' + source
    system += '\nSource screenshot facts (independent of generated app):\n' + vision.summary(descriptions or {}, tree.image_references())

    def one(group):
        nodes = [n for n in tree.nodes.values() if n.id == group or
            (group != tree.root and group in tree.lineage(n.id))]
        ids = [s['id'] for n in nodes for s in n.scenarios]
        if not ids:
            return {'scenarios': 0, 'listed': 0}
        path = output / '.arcgen/e2e' / (re.sub(r'[^\w.-]', '_', group) + '.spec.ts')

        def validate(text):
            text = re.sub(r'^```(?:typescript|ts)?\s*|\s*```$', '', text.strip())
            forbidden = r'\b(?:require|fetch|eval)\s*\(|\.(?:request|evaluate|waitForTimeout|setTimeout)\b|test\.(?:skip|fixme|only|fail|setTimeout)\b'
            imports = re.findall(r'\bfrom\s+[\'\"]([^\'\"]+)', text)
            if re.search(forbidden, text) or imports != ['../harness/acceptance_fixture.cjs']:
                raise ValueError('Use only the fixture import and real UI actions; no test bypasses or API shortcuts')
            path.write_text(text + '\n')
            if not installed.result().get('ok'):
                raise ValueError('Playwright unavailable')
            target = output / '.arcgen' / f'{path.stem}-list.json'
            code, error = command(output, [path.name, '--list'], target, timeout=60)
            listed = list(specs(json.loads(target.read_text()))) if target.exists() else []
            titles = [s['title'].split(' ', 1)[0] for s in listed]
            if code or sorted(titles) != sorted(ids):
                raise ValueError(f'--list failed or scenario coverage mismatch: expected {ids}, got {titles}. {error[-4000:]}')
            return len(listed)

        try:
            pairs = [p for p in contract.index(tree).values() if p['requirement'] in {n.id for n in nodes}]
            count = llm.ask_text(system, f'Assigned group {group}; scenario IDs: {ids}\nExact contracts:\n'
                + json.dumps(pairs, ensure_ascii=False), f'acceptance:{group}', validate, attempts=2)
            return {'scenarios': len(ids), 'listed': count}
        except Exception as error:  # invalid groups must not block deployment
            path.unlink(missing_ok=True)
            return {'scenarios': len(ids), 'listed': 0, 'dropped': str(error)}

    result = dict(zip(groups, parallel_map(one, groups)))
    report = {'groups': result, 'scenarios': sum(v['scenarios'] for v in result.values()),
        'listed': sum(v['listed'] for v in result.values()), 'seconds': round(time.monotonic() - started, 1)}
    (output / '.arcgen/acceptance-generation.json').write_text(json.dumps(report, indent=2))
    return report


def run(output, tree, serial, grep=None, rebuild=True, timeout=600):
    deadline = time.monotonic() + timeout
    if rebuild:
        code, text = checks.build(output, timeout=max(1,deadline-time.monotonic()))
        if code:
            return {'passed': 0, 'tests': {}, 'build_error': text}
    target = output / '.arcgen' / f'acceptance-{serial}.json'
    clocks = re.findall(r'shared clock (\d{4}-\d{2}-\d{2}T[\d:]+Z)', requirements.render(tree))
    with checks.Server(output, f'acceptance-{serial}') as server:
        if not server.start(timeout=max(1,min(30,deadline-time.monotonic()))):
            return {'passed': 0, 'tests': {}, 'server_error': server.log_tail()}
        code, text = command(output, ['--grep', grep] if grep else [], target,
            {'ARC_TEST_URL': server.url, 'ARC_TEST_CLOCK': clocks[0] if clocks else ''}, max(1,deadline-time.monotonic()))
        raw = json.loads(target.read_text()) if target.exists() else {}
        result, errors = {}, {}
        for spec in specs(raw):
            test = spec['tests'][0]
            last = (test.get('results') or [{}])[-1]
            entry = {'passed': last.get('status') == 'passed'}
            if not entry['passed']:
                message = '\n'.join(e.get('message', '') for e in last.get('errors', []))
                key = next((k for k,v in errors.items() if error_key(v) == error_key(message)), str(len(errors)+1))
                errors.setdefault(key, message)  # raw report retains each test's full stack/code frame
                entry.update(error=key, steps=last.get('steps', []))
                for attachment in last.get('attachments', []):
                    if attachment['name'] == 'failure-evidence':
                        entry.update(json.loads(base64.b64decode(attachment['body'])))
            result[spec['title']] = entry
        summary = {'passed': sum(t['passed'] for t in result.values()), 'total': len(result),
            'tests': result, 'errors': errors, 'exit': code, 'server_log': server.log_tail() if code else ''}
        if raw.get('errors') or not result:
            summary['runner_error'] = raw.get('errors') or text[-4000:] or 'No tests executed'
        log.record('acceptance', serial=serial, grep=grep, passed=summary['passed'], total=len(result))
        return summary
