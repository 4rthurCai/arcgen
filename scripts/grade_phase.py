#!/usr/bin/env python3
"""Independently grade one captured build phase after its generation has ended. No model calls."""

import argparse
import fcntl
from pathlib import Path

from holdout_profile import Experiment
import phase_input
import sheet_holdout as runner


def run(source, label, *, prepare_only=False):
    source = source.resolve()
    frozen = phase_input.document(source, 'frozen.json')
    if frozen.get('task') not in ('github', 'sheet') or frozen.get('upstream') != runner.BENCH:
        raise ValueError('Phase source must use the pinned local task and grader')
    revision = frozen.get('agent', '')
    if len(revision) != 40 or any(c not in '0123456789abcdef' for c in revision):
        raise ValueError('Expected the full compiler commit')
    selection = Experiment.from_record(frozen)
    if not selection.phase_artifacts or label not in phase_input.BOUNDARIES:
        raise ValueError('Expected an explicitly captured phase')
    if not (source / 'generation.done').is_file():
        raise ValueError('Generation has not ended; no phase scoring started')
    info = frozen.get('phase_artifacts', {}).get('boundaries', {}).get(label, {})
    sha = info.get('archive_sha256', '')
    if info.get('status') != 'captured' or len(sha) != 64 or any(c not in '0123456789abcdef' for c in sha):
        raise ValueError('Requested phase is unavailable; no final-app fallback')
    location = phase_input.relative(frozen.get('phase_artifacts', {}).get('directory'))
    if len(location.parts) != 3 or location.parts[:2] != ('.arcgen', 'phase-artifacts'):
        raise ValueError('Missing exact phase attempt directory')
    attempt = location.name
    if len(attempt) != 32 or any(c not in '0123456789abcdef' for c in attempt):
        raise ValueError('Expected the recorder attempt identifier')
    manifest_sha = phase_input.digest(phase_input.read(source / 'app',
        (location / label / 'manifest.json').as_posix(), 8 * 1024 * 1024))
    runner.AGENT, runner.TASK, runner.EXPERIMENT = revision, frozen['task'], selection
    runner.RUN = runner.ROOT / 'outputs' / f'phase-{runner.TASK}-{revision[:12]}{selection.suffix()}-{label}-{attempt}-{manifest_sha[:12]}'
    runner.KIT, runner.APP = runner.RUN / 'kit', runner.RUN / 'app'
    runner.RUN.mkdir(parents=True, exist_ok=True)
    with (runner.RUN / 'run.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('Phase scoring is already running:', runner.RUN)
            return
        if not (runner.KIT / 'manifest.json').exists():
            runner.prepare(runner.UPSTREAM)
        else:
            runner.verify_kit()
        archive, summary = phase_input.validate(source, label, runner.KIT)
        if summary['phase_manifest_sha256'] != manifest_sha or summary['source_attempt'] != attempt:
            raise ValueError('Selected phase changed during preparation')
        target = runner.RUN / 'phase-input'
        phase_input.stage(target, archive, summary)
        if prepare_only:
            print('Validated phase scoring input:', target)
            return
        if (runner.RUN / 'result.json').exists():
            saved = phase_input.document(runner.RUN, 'result.json')
            if any(saved.get(k) != summary[k] for k in ('phase', 'source_attempt', 'phase_manifest_sha256', 'phase_provenance')):
                raise ValueError('Saved result belongs to a different phase')
        # Reuse the unchanged isolated deployment and strict Linux result validation.
        # A frozen input bypasses every generation path and never loads .env.
        runner.work(diagnostic=True, frozen_run=target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', type=Path, required=True, help='Completed generation directory')
    parser.add_argument('--phase', choices=phase_input.BOUNDARIES, required=True)
    parser.add_argument('--prepare-only', action='store_true', help='Validate/stage evidence without deploying or grading')
    args = parser.parse_args()
    run(args.run, args.phase, prepare_only=args.prepare_only)


if __name__ == '__main__':
    main()
