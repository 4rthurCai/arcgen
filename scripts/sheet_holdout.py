#!/usr/bin/env python3
"""One local Sheet generation followed by one external, aggregate-only evaluation on this Mac."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import time

from evaluate import free_port, stop_process, wait_ready

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / 'outputs/sheet-holdout'
KIT = RUN / 'kit'
APP = RUN / 'app'
NODE = Path.home() / '.nvm/versions/node/v24.22.0/bin'
BROWSERS = Path.home() / 'Library/Caches/ms-playwright'
AGENT = '0a300e17f04292e505f73495b040107459bb1fa3'
BENCH = '4ea079aba16900d122b2eb1396eec573fc542f18'
EXPECTED = 100


def save(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
    temp.replace(path)


def data_hash(path):
    with path.open('rb') as src:
        return hashlib.file_digest(src, 'sha256').hexdigest()


def kit_files():
    return {p.relative_to(KIT).as_posix(): data_hash(p) for kind in ('agent', 'requirements', 'grader')
            for p in (KIT / kind).rglob('*') if 'node_modules' not in p.parts and p.is_file()}


def prepare(upstream):
    if (RUN / 'generation.started').exists() or (RUN / 'grading.started').exists():
        raise RuntimeError('This evaluation has already started')
    KIT.mkdir(parents=True, exist_ok=True)
    expected_files = set()
    # Copy only committed bytes. Keep all benchmark tests outside the compiler's input.
    for repo, ref, prefix, target, paths in [
        (ROOT, AGENT, '', 'agent', ['arcgen', 'main.py', 'requirements.txt']),
        (upstream, BENCH, 'arc-bench/sheet/requirements/', 'requirements', ['arc-bench/sheet/requirements']),
        (upstream, BENCH, '', 'grader', ['arc-bench/sheet/tests', 'package.json', 'package-lock.json',
                                        'playwright.config.cjs', 'run-tests.cjs'])]:
        listing = subprocess.check_output(['git', '-C', repo, 'ls-tree', '-r', '-z', ref, '--', *paths])
        for entry in listing.rstrip(b'\0').split(b'\0'):
            meta, name = entry.decode().split('\t', 1)
            mode, kind, sha = meta.split()
            if kind != 'blob' or mode not in ('100644', '100755'):
                raise RuntimeError('Unexpected file type: ' + name)
            raw = subprocess.check_output(['git', '-C', repo, 'cat-file', 'blob', sha])
            dest = KIT / target / name.removeprefix(prefix)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw)
            dest.chmod(0o755 if mode == '100755' else 0o644)
            expected_files.add(dest.relative_to(KIT).as_posix())
    files = kit_files()
    if files.keys() != expected_files:
        raise RuntimeError('The prepared kit contains files outside the pinned Git trees')
    subprocess.run(['npm', 'ci', '--ignore-scripts', '--no-audit', '--no-fund'], cwd=KIT / 'grader',
                   env=environment(), check=True)
    save(KIT / 'manifest.json', dict(agent=AGENT, upstream=BENCH, files=files))
    verify_kit()


def environment():
    env = {k: os.environ[k] for k in ('HOME', 'USER', 'TMPDIR', 'LANG', 'LC_ALL') if k in os.environ}
    env.update(PATH=str(NODE) + ':/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin',
               PYTHONDONTWRITEBYTECODE='1', npm_config_offline='true', CI='1',
               PLAYWRIGHT_BROWSERS_PATH=str(BROWSERS), PLAYWRIGHT_SKIP_BROWSER_GC='1')
    return env


def verify_kit():
    manifest = json.loads((KIT / 'manifest.json').read_text())
    if (manifest['agent'], manifest['upstream']) != (AGENT, BENCH):
        raise RuntimeError('Prepared kit revision mismatch')
    if kit_files() != manifest['files']:
        raise RuntimeError('Prepared release, requirements, or scoring files changed')
    if not (NODE / 'node').is_file() or not (ROOT / '.venv/bin/python').is_file():
        raise RuntimeError('Node 24 or the project Python environment is missing')
    if json.loads((KIT / 'grader/node_modules/@playwright/test/package.json').read_text())['version'] != '1.57.0':
        raise RuntimeError('Scoring requires the upstream Playwright version')


def sandbox(app):
    # The compiler receives only its release, project Python, requirements and writable app directory.
    # Block other archived test copies in /tmp too. The grader runs in a separate process afterwards.
    def sub(path):
        return '(subpath ' + json.dumps(str(path.resolve()), ensure_ascii=False) + ')'
    allows = [ROOT / '.venv', KIT / 'agent', KIT / 'requirements', app]
    keep = ' '.join('(require-not ' + sub(p) + ')' for p in allows)
    blocked = ['(require-all ' + sub(ROOT) + ' ' + keep + ')',
               '(require-all (subpath "/private/tmp") (require-not ' + sub(app) + '))']
    for name in ('.ssh', '.aws', '.codex', '.claude', '.gnupg', 'Downloads', '.Trash'):
        blocked.append(sub(Path.home() / name))
    return ['sandbox-exec', '-p', '(version 1)(allow default)(deny file-read-data file-write* '
            + ' '.join(blocked) + ')(deny file-write* ' + ' '.join(sub(p) for p in allows[:-1]) + ')']


def generate():
    if not (ROOT / '.env').is_file():
        raise RuntimeError('Missing local gateway configuration')
    APP.mkdir(exist_ok=True)
    harness = APP / '.arcgen/harness/browsers'
    harness.mkdir(parents=True, exist_ok=True)
    for folder in BROWSERS.iterdir():
        if folder.name.startswith(('chromium-', 'chromium_headless_shell-', 'ffmpeg-')):
            dest = harness / folder.name
            if not dest.exists():
                dest.symlink_to(folder, target_is_directory=True)
    python = str(ROOT / '.venv/bin/python')
    profile = sandbox(APP)
    subprocess.run([*profile, python, '-c', 'import openai, yaml'], cwd=APP, env=environment(), check=True)
    # Source credentials only in the compiler subprocess. They never enter the parent or grader.
    launch = ['bash', '-c', 'set -ea; source "$1"; shift; : "${OPENAI_API_KEY:?}" "${OPENAI_BASE_URL:?}"; '
              'unset all_proxy ALL_PROXY; export ARC_ASSUME_PREFIX_CACHE=1; '
              'set -C; : > "$1"; shift; exec "$@"', 'sheet', str(ROOT / '.env'),
              str(RUN / 'generation.started'), *profile, python,
              '-u', str(KIT / 'agent/main.py'), str(KIT / 'requirements'), '--output-dir', str(APP)]
    print('Generating Sheet from the requirements. Progress: generation.log', flush=True)
    with (RUN / 'generation.log').open('a') as log:
        subprocess.run(launch, cwd=APP, env=environment(), stdout=log, stderr=subprocess.STDOUT, check=True)
    (RUN / 'generation.done').touch()


def freeze():
    report = json.loads((APP / '.arcgen/report.json').read_text())
    if report['usage']['calls'] <= report['usage']['failed']:
        raise RuntimeError('No model call succeeded. Inspect generation.log before authorizing another generation.')
    own = report['stages'].get('agent', {})
    tar_path = RUN / 'app.tar.gz'
    with tarfile.open(tar_path, 'w:gz') as out:
        for path in sorted(APP.iterdir()):
            if path.name not in {'.arcgen', '.scratch', '.git', 'node_modules'} and not path.name.startswith('.env'):
                out.add(path, arcname=path.name)
    save(RUN / 'frozen.json', dict(agent=AGENT, upstream=BENCH, app_sha256=data_hash(tar_path),
         self_passed=own.get('after'), self_total=own.get('total'), self_listed=report['stages'].get(
             'acceptance_generation', {}).get('listed'), generation_seconds=report['elapsed'], usage=report['usage']))


def score(tests, expected):
    frozen = json.loads((RUN / 'frozen.json').read_text())
    archive = RUN / 'app.tar.gz'
    if data_hash(archive) != frozen['app_sha256']:
        raise RuntimeError('Frozen app hash mismatch')
    with tempfile.TemporaryDirectory(prefix='grade-', dir=RUN) as temporary:
        work = Path(temporary)
        app = work / 'app'
        with tarfile.open(archive) as source:
            source.extractall(app, filter='data')
        port = free_port()
        url = f'http://127.0.0.1:{port}'
        env = environment()
        deploy_env = dict(env, PORT=str(port), DATABASE_URL=str(work / 'store.sqlite'))
        with (RUN / 'deploy.log').open('a') as log:
            server = subprocess.Popen([*sandbox(work), 'bash', 'deploy.sh'], cwd=app, env=deploy_env,
                                      stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            wait_ready(server, url, 300)
            probe = """const {chromium}=require('@playwright/test'); (async()=>{
              const b=await chromium.launch(); try {
                const ctx=await b.newContext({recordVideo:{dir:process.argv[2]}});
                const p=await ctx.newPage(); await p.goto(process.argv[1]+'/api/health',{timeout:10000});
                await ctx.close();
              } finally {await b.close();}
            })().catch(()=>{process.exitCode=1;});"""
            subprocess.run(['node', '-e', probe, url, str(work / 'probe')], cwd=KIT / 'grader',
                           env=env, check=True, timeout=45)
            started = time.monotonic()
            raw = work / 'pw.json'
            env.update(PLAYWRIGHT_JSON_OUTPUT_NAME=str(raw))
            cmd = ['node', 'run-tests.cjs', str(tests), url, '--reporter=json', '--output', str(work / 'artifacts')]
            with (RUN / 'grading.started').open('x'):
                pass
            print('Running the frozen control suite once.', flush=True)
            # JSON and failure artifacts stay in the temporary grader directory.
            result = subprocess.run(cmd, cwd=KIT / 'grader', env=env, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=expected * 20 + 180)
            report = json.loads(raw.read_text())
            stats = report['stats']
            passed, failed = stats['expected'], stats['unexpected']
            if (result.returncode != int(bool(failed)) or report['errors'] or stats['flaky'] or stats['skipped']
                    or passed + failed != expected):
                raise RuntimeError('Incomplete or invalid grader run. No pass rate recorded.')
            summary = dict(frozen, passed=passed, total=expected, pass_percent=100 * passed / expected,
                           grading_seconds=round(time.monotonic() - started, 1))
            save(RUN / 'result.json', summary)
            print(f'Sheet: {passed}/{expected} ({summary["pass_percent"]:.1f}%). Result: {RUN / "result.json"}')
        finally:
            stop_process(server)


def work():
    if (RUN / 'result.json').exists():
        print('Completed result:', RUN / 'result.json')
        return
    verify_kit()
    if not (RUN / 'frozen.json').exists():
        if not (RUN / 'generation.done').exists():
            if (RUN / 'generation.started').exists():
                raise RuntimeError('An earlier generation was interrupted. No second paid run was started.')
            generate()
        freeze()
    if (RUN / 'grading.started').exists():
        raise RuntimeError('Control suite already launched. Inspect run.log. No repeat score was requested.')
    score(KIT / 'grader/arc-bench/sheet/tests', EXPECTED)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == '--prepare':
        prepare(Path(sys.argv[2]).resolve())
        print('Prepared the evaluation kit.')
        return
    if sys.argv[1:2] == ['--worker']:
        # The launching process holds this lock until the worker inherits its open file description.
        os.fstat(int(sys.argv[2]))
        work()
        return
    if sys.argv[1:]:
        raise SystemExit('Usage: sheet_holdout.py')
    if (RUN / 'result.json').exists():
        print('Completed result:', RUN / 'result.json')
        return
    with (RUN / 'run.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('Already running. Progress:', RUN / 'run.log')
            return
        with (RUN / 'run.log').open('a') as log:
            worker = subprocess.Popen([str(ROOT / '.venv/bin/python'), __file__, '--worker', str(lock.fileno())],
                pass_fds=(lock.fileno(),), env=environment(), start_new_session=True,
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            subprocess.Popen(['caffeinate', '-i', '-w', str(worker.pid)], start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        print(f'Sheet worker PID {worker.pid}. Progress: {RUN / "run.log"}')
        print(f'Model progress: {RUN / "generation.log"}')


if __name__ == '__main__':
    main()
