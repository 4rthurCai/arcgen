#!/usr/bin/env python3
"""Generate from pinned requirements on this Mac and independently grade the frozen application."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tarfile
import tempfile
import time

from evaluate import free_port, run_command, stop_process, test_results, wait_ready
from holdout_profile import Experiment, PROFILES, compiler_launch, phase_evidence
from local_lanes import model_lane

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / 'outputs/sheet-holdout'
KIT = RUN / 'kit'
APP = RUN / 'app'
NODE = Path.home() / '.nvm/versions/node/v24.22.0/bin'
BROWSERS = Path.home() / 'Library/Caches/ms-playwright'
AGENT = '0a300e17f04292e505f73495b040107459bb1fa3'
BENCH = '4ea079aba16900d122b2eb1396eec573fc542f18'
EXPECTED = 100
TASK = 'sheet'
EXPERIMENT = Experiment()
UPSTREAM = ROOT / 'benchmarks/holdouts/upstream'
LINUX_IMAGE = 'mcr.microsoft.com/playwright:v1.57.0-noble'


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
        (upstream, BENCH, f'arc-bench/{TASK}/requirements/', 'requirements', [f'arc-bench/{TASK}/requirements']),
        (upstream, BENCH, '', 'grader', [f'arc-bench/{TASK}/tests', 'package.json', 'package-lock.json',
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
    EXPERIMENT.verify_release(KIT / 'agent')
    subprocess.run(['npm', 'ci', '--ignore-scripts', '--no-audit', '--no-fund'], cwd=KIT / 'grader',
                   env=environment(), check=True)
    save(KIT / 'manifest.json', dict(agent=AGENT, upstream=BENCH, task=TASK,
                                   experiment=EXPERIMENT.metadata(), files=files))
    verify_kit()


def environment():
    env = {k: os.environ[k] for k in ('HOME', 'USER', 'TMPDIR', 'LANG', 'LC_ALL') if k in os.environ}
    env.update(PATH=str(NODE) + ':/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin',
               PYTHONDONTWRITEBYTECODE='1', npm_config_offline='true', CI='1',
               PLAYWRIGHT_BROWSERS_PATH=str(BROWSERS), PLAYWRIGHT_SKIP_BROWSER_GC='1')
    return env


def verify_kit():
    manifest = json.loads((KIT / 'manifest.json').read_text())
    if (manifest['agent'], manifest['upstream'], manifest.get('task', 'sheet')) != (AGENT, BENCH, TASK):
        raise RuntimeError('Prepared kit revision mismatch')
    if Experiment.from_record(manifest) != EXPERIMENT:
        raise RuntimeError('Prepared kit experiment mismatch')
    if kit_files() != manifest['files']:
        raise RuntimeError('Prepared release, requirements, or scoring files changed')
    EXPERIMENT.verify_release(KIT / 'agent')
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
    launch = compiler_launch(ROOT / '.env', RUN / 'generation.started', [*profile, python,
              '-u', str(KIT / 'agent/main.py'), str(KIT / 'requirements'), '--output-dir', str(APP),
              *EXPERIMENT.compiler_args()], EXPERIMENT)
    print(f'Generating {TASK} from the requirements. Progress: generation.log', flush=True)
    with (RUN / 'generation.log').open('a') as log:
        subprocess.run(launch, cwd=APP, env=environment(), stdout=log, stderr=subprocess.STDOUT, check=True)
    (RUN / 'generation.done').touch()


def freeze():
    report = json.loads((APP / '.arcgen/report.json').read_text())
    if report['usage']['calls'] <= report['usage']['failed']:
        raise RuntimeError('No model call succeeded. Inspect generation.log before authorizing another generation.')
    own = report['stages'].get('agent', {})
    observed = EXPERIMENT.observed_profiles(report)
    tar_path = RUN / 'app.tar.gz'
    with tarfile.open(tar_path, 'w:gz') as out:
        for path in sorted(APP.iterdir()):
            if path.name not in {'.arcgen', '.scratch', '.git', 'node_modules'} and not path.name.startswith('.env'):
                out.add(path, arcname=path.name)
    final = report['stages'].get('build' if EXPERIMENT.build_only else 'final', {})
    save(RUN / 'frozen.json', dict(agent=AGENT, upstream=BENCH, task=TASK, app_sha256=data_hash(tar_path),
         experiment=EXPERIMENT.metadata(), observed_web_profiles=observed,
         web_profile_confirmation='confirmed' if 'modules' in observed else 'unreported',
         phase_artifacts=phase_evidence(APP, report, EXPERIMENT.phase_artifacts),
         build_exit=final.get('build_exit'), smoke_ok=(final.get('smoke') or {}).get('ok'),
         **({'evaluation_stage': 'build-only', 'build_stop_reason': report['stages']['modules'].get('reason', 'checker_error')}
            if EXPERIMENT.build_only else {}),
         self_passed=own.get('after'), self_total=own.get('total'), self_test=own.get('self_test'), self_listed=report['stages'].get(
             'acceptance_generation', {}).get('listed'), generation_seconds=report['elapsed'], usage=report['usage']))


def linux_grader(evidence, port):
    return ['docker', 'run', '--rm', '--pull=never', '--cap-drop', 'ALL',
            '--security-opt', 'no-new-privileges', '--shm-size=512m', '--memory=3g',
            '-v', f'{KIT / "grader"}:/grader:ro', '-v', f'{evidence}:/result',
            '-v', f'{ROOT / "scripts/upstream_grader.cjs"}:/run.cjs:ro',
            '-w', '/grader', '-e', f'APP_PORT={port}', '-e', f'ARC_TASK={TASK}',
            LINUX_IMAGE, 'node', '/run.cjs']


def verify_deployment_socket(server, port):
    """Verify the IPv4 loopback peer belongs to this Mac deployment's process group."""
    host = '127.0.0.1'
    with socket.create_connection((host, port), timeout=5) as client:
        client_port = client.getsockname()[1]
        peer = f'n{host}:{port}->{host}:{client_port}'
        deadline = time.monotonic() + 2
        while server.poll() is None:
            result = subprocess.run(['/usr/sbin/lsof', '-nP', '-a', '-g', str(server.pid),
                f'-iTCP@{host}:{client_port}', '-sTCP:ESTABLISHED', '-Fn'],
                capture_output=True, text=True, timeout=5)
            if result.returncode == 0 and peer in result.stdout.splitlines():
                return
            if result.stderr or result.returncode not in (0, 1):
                raise RuntimeError('Could not inspect deployment socket: ' + result.stderr.strip())
            if time.monotonic() >= deadline:
                break
            time.sleep(0.1)  # Allow the server process to accept the connection.
    raise RuntimeError(f'Could not verify that the deployment serves port {port}. No grade recorded.')


def score(tests, expected, *, diagnostic=False, frozen_run=None):
    source = frozen_run or RUN
    frozen = json.loads((source / 'frozen.json').read_text())
    archive = source / 'app.tar.gz'
    if (frozen['agent'], frozen['upstream']) != (AGENT, BENCH) or data_hash(archive) != frozen['app_sha256']:
        raise RuntimeError('Frozen app hash mismatch')
    if Experiment.from_record(frozen) != EXPERIMENT:
        raise RuntimeError('Frozen app experiment mismatch')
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
            verify_deployment_socket(server, port)
            probe = """const {chromium}=require('@playwright/test'); (async()=>{
              const b=await chromium.launch(); try {
                const ctx=await b.newContext({recordVideo:{dir:process.argv[2]}});
                const p=await ctx.newPage(); await p.goto(process.argv[1]+'/api/health',{timeout:10000});
                await ctx.close();
              } finally {await b.close();}
            })().catch(()=>{process.exitCode=1;});"""
            started = time.monotonic()
            # Keep incomplete attempts available for diagnosis and never grade stale test output.
            evidence = Path(tempfile.mkdtemp(prefix='evaluation-', dir=RUN)) if diagnostic else work
            raw = evidence / 'independent.json'
            env.update(PLAYWRIGHT_JSON_OUTPUT_NAME=str(raw))
            if diagnostic:
                cmd = linux_grader(evidence, port)
            else:
                subprocess.run(['node', '-e', probe, url, str(work / 'probe')], cwd=KIT / 'grader',
                               env=env, check=True, timeout=45)
                cmd = ['node', 'run-tests.cjs', str(tests), url, '--reporter=json', '--output', str(work / 'artifacts')]
            if not diagnostic:
                (RUN / 'grading.started').touch(exist_ok=False)
            print('Running the frozen control suite once.', flush=True)
            with (evidence / 'grading.log').open('w') as log:
                code = run_command(cmd, KIT / 'grader', env, log, expected * 20 + 180)
            if not raw.is_file():
                if diagnostic:
                    raise RuntimeError(f'Grader exited with status {code} before producing a report. See {log.name}')
                raise RuntimeError(f'Grader exited with status {code} before producing a report.')
            report = json.loads(raw.read_text())
            stats = report['stats']
            passed, failed = stats['expected'], stats['unexpected']
            cases = test_results(report)
            if (code != int(bool(failed)) or report['errors'] or stats['flaky'] or stats['skipped']
                    or passed + failed != expected or len(cases) != expected
                    or any(r['status'] not in {'passed', 'failed', 'timedOut'} for r in cases)
                    or len({(r['file'], r['project'], r['title']) for r in cases}) != expected
                    or passed != sum(r['passed'] for r in cases)):
                raise RuntimeError('Incomplete or invalid grader run. No pass rate recorded.')
            summary = dict(frozen, passed=passed, total=expected, pass_percent=100 * passed / expected,
                           grading_seconds=round(time.monotonic() - started, 1))
            if diagnostic:
                summary.update(task=TASK, image=LINUX_IMAGE, evidence=str(raw.relative_to(RUN)))
            save(RUN / 'result.json', summary)
            print(f'{TASK}: {passed}/{expected} ({summary["pass_percent"]:.1f}%). Result: {RUN / "result.json"}')
        finally:
            stop_process(server)


def completed(diagnostic, frozen_run=None):
    result = RUN / 'result.json'
    if not result.exists():
        return False
    if diagnostic:
        summary = json.loads(result.read_text())
        pinned = (summary.get('agent'), summary.get('upstream'), summary.get('task'), summary.get('image'))
        if pinned != (AGENT, BENCH, TASK, LINUX_IMAGE):
            raise RuntimeError('Saved result belongs to a different release or grader')
        if Experiment.from_record(summary) != EXPERIMENT:
            raise RuntimeError('Saved result belongs to a different experiment')
        if frozen_run and summary.get('app_sha256') != json.loads((frozen_run / 'frozen.json').read_text())['app_sha256']:
            raise RuntimeError('Saved result belongs to a different frozen app')
    return True


def work(diagnostic=False, frozen_run=None):
    if completed(diagnostic, frozen_run):
        print('Completed result:', RUN / 'result.json')
        return
    if diagnostic and not (KIT / 'manifest.json').exists():
        prepare(UPSTREAM)
    else:
        verify_kit()
    if diagnostic:
        subprocess.run(['docker', 'image', 'inspect', LINUX_IMAGE], env=environment(),
                       stdout=subprocess.DEVNULL, check=True)
    if frozen_run is None and not (RUN / 'frozen.json').exists():
        if not (RUN / 'generation.done').exists():
            if (RUN / 'generation.started').exists():
                raise RuntimeError('An earlier generation was interrupted. No second paid run was started.')
            lane = 'build-only' if EXPERIMENT.build_only else 'generation'
            print(f'Waiting for the {lane} lane.', flush=True)
            with model_lane(RUN.parent, lane):
                verify_kit()
                generate()
        freeze()
    if not diagnostic and (RUN / 'grading.started').exists():
        raise RuntimeError('Control suite already launched. Inspect run.log. No repeat score was requested.')
    score(KIT / 'grader' / 'arc-bench' / TASK / 'tests', EXPECTED, diagnostic=diagnostic, frozen_run=frozen_run)


def main():
    global RUN, KIT, APP, AGENT, TASK, EXPERIMENT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--task', choices=('github', 'sheet'), help='Use the local Linux grader and retain failure evidence')
    parser.add_argument('--revision', help='Compiler commit for --task (default: HEAD or the frozen release)')
    parser.add_argument('--frozen', type=Path, metavar='RUN', help='Grade a previously frozen run without model calls')
    parser.add_argument('--prepare', type=Path, metavar='UPSTREAM', help='Only prepare the pinned kit')
    parser.add_argument('--worker', type=int, help=argparse.SUPPRESS)
    parser.add_argument('--keep-awake', action='store_true', help='Keep the Mac awake while this worker runs')
    parser.add_argument('--web-profile', choices=PROFILES, help='Explicit free-mode experiment profile (default: full)')
    parser.add_argument('--phase-artifacts', action='store_true', help='Save before/after repair source in free single-agent mode')
    parser.add_argument('--build-only', action='store_true', help='Grade generation without authoring self-tests or entering repair')
    args = parser.parse_args()
    if args.frozen and (not args.task or args.prepare):
        parser.error('--frozen requires --task and is separate from --prepare')
    if (args.web_profile is not None or args.phase_artifacts or args.build_only) and (not args.task or args.frozen):
        parser.error('Experiment selections require --task and cannot override --frozen provenance')
    if args.build_only and args.web_profile == 'full-early':
        parser.error('--build-only cannot use the acceptance-feedback profile full-early')
    EXPERIMENT = Experiment(args.web_profile or 'full', args.phase_artifacts, args.build_only)
    if args.task:
        TASK = args.task
        revision = args.revision or 'HEAD'
        suffix = ''
        if args.frozen:
            args.frozen = args.frozen.resolve()
            frozen = json.loads((args.frozen / 'frozen.json').read_text())
            EXPERIMENT = Experiment.from_record(frozen)
            provenance = frozen
            if 'task' not in provenance:
                source_info = args.frozen / 'source.json'
                provenance = json.loads((source_info if source_info.exists() else
                                          args.frozen / 'kit/manifest.json').read_text())
                if (provenance.get('agent', provenance.get('compiler')), provenance.get('upstream')) != (
                        frozen['agent'], frozen['upstream']):
                    parser.error('Frozen metadata and preparation records disagree')
            # The original aggregate-only Sheet kit identifies the task in its full file manifest.
            source_task = provenance.get('task') or (
                'sheet' if any(p.startswith('grader/arc-bench/sheet/tests/') for p in provenance.get('files', {})) else None)
            if source_task != TASK or frozen['upstream'] != BENCH:
                parser.error('Frozen app task or upstream revision mismatch')
            revision = args.revision or frozen['agent']
            suffix = '-' + frozen['app_sha256'][:12]
        AGENT = subprocess.check_output(['git', '-C', ROOT, 'rev-parse', '--verify', '--end-of-options',
                                         revision + '^{commit}'], text=True).strip()
        if args.frozen and (frozen['agent'] != AGENT or data_hash(args.frozen / 'app.tar.gz') != frozen['app_sha256']):
            parser.error('Frozen app revision or archive hash mismatch')
        RUN = ROOT / 'outputs' / f'upstream-linux-{TASK}-{AGENT[:12]}{EXPERIMENT.suffix()}{suffix}'
        KIT, APP = RUN / 'kit', RUN / 'app'
    elif args.revision:
        parser.error('--revision requires --task')
    RUN.mkdir(parents=True, exist_ok=True)
    if args.prepare:
        prepare(args.prepare.resolve())
        print('Prepared the evaluation kit.')
        return
    if args.worker is not None:
        # The launching process holds this lock until the worker inherits its open file description.
        os.fstat(args.worker)
        work(bool(args.task), args.frozen)
        return
    if completed(bool(args.task), args.frozen):
        print('Completed result:', RUN / 'result.json')
        return
    with (RUN / 'run.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('Already running. Progress:', RUN / 'run.log')
            return
        with (RUN / 'run.log').open('a') as log:
            scope = ['--task', TASK, '--revision', AGENT] if args.task else []
            if args.frozen:
                scope.extend(['--frozen', str(args.frozen)])
            elif args.task:
                scope.extend(EXPERIMENT.worker_args())
            worker = subprocess.Popen([str(ROOT / '.venv/bin/python'), __file__, *scope, '--worker', str(lock.fileno())],
                pass_fds=(lock.fileno(),), env=environment(), start_new_session=True,
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            if args.keep_awake:
                subprocess.Popen(['caffeinate', '-i', '-w', str(worker.pid)], start_new_session=True,
                                 stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        print(f'{TASK} worker PID {worker.pid}. Progress: {RUN / "run.log"}')
        if args.frozen:
            print(f'Grading frozen app: {args.frozen / "app.tar.gz"}')
        else:
            print(f'Model progress: {RUN / "generation.log"}')


if __name__ == '__main__':
    main()
