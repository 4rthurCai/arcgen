"""Optional deterministic Chromium checks; installation and checker failures never block deployment."""

import json
import shutil
import time
from pathlib import Path

from arcgen import browser_data, checks, log

VERSION = '1.64.1'


def install(output: Path, timeout=180) -> dict:
    started = time.monotonic()
    harness = output / '.arcgen/harness'
    harness.mkdir(parents=True, exist_ok=True)
    (harness / 'package.json').write_text(json.dumps({'private': True,
        'devDependencies': {'@playwright/test': VERSION}}), encoding='utf-8')
    env = {'PLAYWRIGHT_BROWSERS_PATH': str(harness / 'browsers')}
    commands = [['npm', 'install', '--ignore-scripts', '--no-audit', '--no-fund'],
        ['node', str(harness / 'node_modules/@playwright/test/cli.js'), 'install', 'chromium']]
    for command in commands:
        code, text = checks.run(command, harness, timeout=timeout, env=env)
        if code:
            return {'ok': False, 'seconds': round(time.monotonic() - started, 1), 'error': text[-2000:]}
    return {'ok': True, 'seconds': round(time.monotonic() - started, 1)}


def execute(output: Path, manifest: dict, url: str, database: Path | None, label='browser', timeout=300) -> dict:
    """Run compiler-owned JS, never model-written tests. Used by the fixture test too."""
    harness = output / '.arcgen/harness'
    for name in ['browser_runtime.cjs', 'browser_fixtures.cjs']:
        shutil.copyfile(Path(__file__).with_name(name), harness / name)
    incoming, outgoing = harness / f'{label}-input.json', output / '.arcgen' / f'{label}.json'
    incoming.write_text(json.dumps({**manifest, 'url': url, 'database': str(database) if database else None,
        'output': str(output), 'result': str(outgoing)}), encoding='utf-8')
    try:
        code, text = checks.run(['node', str(harness / 'browser_runtime.cjs'), str(incoming)], output,
            timeout=timeout, env={'PLAYWRIGHT_BROWSERS_PATH': str(harness / 'browsers')})
        if code:
            return {'checker_error': text[-2000:], 'counts': {}, 'problems': {}, 'skipped': True}
        return json.loads(outgoing.read_text())
    finally:
        incoming.unlink(missing_ok=True)  # includes the fictional account's plaintext seed password


def check(output, spec, tree, label='browser', timeout=300):
    with checks.Server(output, label) as server:
        if not server.start():
            return {'checker_error': 'browser server did not start', 'log': server.log_tail(),
                'counts': {}, 'problems': {}, 'skipped': True}
        result = execute(output, browser_data.manifest(spec, tree), server.url, server.database, label, timeout)
        log.info(f'browser check: {result.get("counts", {})}')
        return result
