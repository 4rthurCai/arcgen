"""Separate fixed-input comparison. The original controller and its pinned files stay unchanged."""

import argparse
from contextlib import contextmanager
import fcntl
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch

import final_repair as original
from final_input import evidence, host
from followup_input import SELECTION, fixed_followup
from followup_controls import summary


COMPILER = '243f9e401e6f648e79c14a81b6e6543db4854f3d'
STAGE = 'retained-followup-repair'
LIMITS = dict(estimated_cny=1.65, seconds=4800, entries=72)
ADAPTER = SELECTION.with_suffix('.cjs')


def verified_replay(path, packet, baseline):
    preflight = evidence.document(path, 'preflight.json')
    own = preflight['own']
    before = baseline['retained_own']
    original.regressions(before, own['tests'])
    if own['app'] != packet['app']['sha256'] or own['tests'] != before:
        raise ValueError('Same-app retained replay differs from prior audit')
    records = evidence.read(path, 'dry-probes.jsonl').splitlines()
    if len(records) != 1:
        raise ValueError('Expected one dry observation')
    probe = json.loads(records[0])
    if (probe['sequence'] != 1 or probe['app'] != packet['app']['sha256']
            or summary(probe['raw']) != probe['report'] or probe['report'] != preflight['dry']['initial']):
        raise ValueError('Preflight does not match local observation')


def check_grader(baseline, marker):
    previous = baseline['scoring']
    if any(marker.get(key) != previous[key] for key in ('wrapper', 'image')):
        raise ValueError('Independent grader differs from original')


def verify_marker(run, baseline):
    marker = evidence.document(run, 'grading.started')
    check_grader(baseline, marker)
    if marker['archive'] != evidence.document(run, 'frozen.json')['app_sha256']:
        raise ValueError('Independent evaluation used a different archive')


@contextmanager
def preflight_attempt(run, mode, packet, baseline):
    if mode == 'prepare' and not (run / 'preflight.json').exists():
        if any((run / name).exists() for name in ('repair.started', 'frozen.json', 'grading.started')):
            raise ValueError('Cannot prepare over a started repair')
        # The shared kit stays pinned. Attempts get private logs and a fresh
        # server. Publish the admission file last, only after an exact replay.
        with TemporaryDirectory(dir=run, prefix='attempt-') as temp:
            attempt = Path(temp)
            with patch.object(host, 'RUN', attempt):
                yield
            verified_replay(attempt, packet, baseline)
            for name in ('dry.log', 'own.log', 'dry-probes.jsonl', 'preflight.json'):
                (attempt / name).replace(run / name)
    else:
        verified_replay(run, packet, baseline)
        yield


@contextmanager
def comparison(root, mode):
    # Reuse the frozen protocol in this single-command process. Keep the old
    # selection, adapter, runner and stage independently runnable and hashable.
    bind, finish, score = original.bind, original.finish, host.score
    run = root / 'outputs' / f'followup-repair-github-{COMPILER[:12]}'
    run.mkdir(exist_ok=True)
    with (run / 'run.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        case = evidence.document(SELECTION.parent, SELECTION.name)
        fixed = fixed_followup(case)
        _, packet, baseline = fixed

        def selected(actual):
            if actual != case:
                raise ValueError('Follow-up selection changed')
            return fixed

        def bound(harness, packet, baseline):
            pins = bind(harness, packet, baseline)
            files = [Path(__file__), Path(__file__).with_name('followup_input.py'),
                     Path(__file__).with_name('followup_controls.py'), SELECTION.parent / case['predecessor']]
            pins['controller'].update({p.name: host.data_hash(p) for p in files})
            if pins['controller']['upstream_grader.cjs'] != baseline['scoring']['wrapper']:
                raise ValueError('Scoring wrapper changed')
            if (run / 'grading.started').exists() or (run / 'result.json').exists():
                verify_marker(run, baseline)
            return pins

        def guarded_score(*args, **kwargs):
            verify_marker(run, baseline)
            return score(*args, **kwargs)

        def guarded_finish(packet, pins, baseline, harness, preflight):
            if not (run / 'grading.started').exists() and evidence.document(run, 'report.json')['app'] != packet['app']:
                image = subprocess.check_output(['docker', 'image', 'inspect', '--format={{.Id}}', host.LINUX_IMAGE],
                                                text=True, timeout=30, env=host.environment()).strip()
                check_grader(baseline, dict(image=image, wrapper=pins['controller']['upstream_grader.cjs']))
            return finish(packet, pins, baseline, harness, preflight)

        with patch.multiple(host, TASK='github', AGENT=COMPILER, RUN=run, KIT=run / 'kit',
                            APP=run / 'app', score=guarded_score), patch.multiple(
                original, STAGE=STAGE, SELECTION=SELECTION, ADAPTER=ADAPTER, LIMITS=LIMITS,
                fixed_final=selected, bind=bound, summary=summary, finish=guarded_finish):
            with preflight_attempt(run, mode, packet, baseline):
                yield


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['prepare', 'repair', 'finish'])
    parser.add_argument('--harness', type=Path, required=True)
    args = parser.parse_args()
    with comparison(host.ROOT, args.mode):
        original.run(args.mode, args.harness.resolve())


if __name__ == '__main__':
    main()
