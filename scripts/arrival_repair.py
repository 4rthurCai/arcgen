"""One fixed-input local repair. Freeze the source, without scoring or launching any follow-ups."""

import argparse
from contextlib import contextmanager
import fcntl
import json
from pathlib import Path
from unittest.mock import patch

import arrival_prepare as prepare
from final_input import evidence, host
from local_lanes import model_lane
from arrival_prepare import protocol


PREFLIGHT = 'fdb88f5506ce8536fb57682c22647dfa6e6f59bf323b68321c6614eef86fb308'
INPUT = host.ROOT / 'outputs' / f'arrival-repair-github-{prepare.COMPILER[:12]}'
RUN = host.ROOT / 'outputs' / f'arrival-session-github-{prepare.COMPILER[:12]}'


def before(harness):
    raw = evidence.read(INPUT, 'preflight.json')
    if evidence.digest(raw) != PREFLIGHT:
        raise ValueError('Unrecognized preflight')
    files, packet, baseline = prepare.selected()
    pins = prepare.bind(harness, packet, baseline)
    record = prepare.validate(json.loads(raw), pins, packet, baseline)
    return files, packet, record


@contextmanager
def comparison(harness, *, start=False):
    if start:
        RUN.mkdir(exist_ok=True)
    if RUN.resolve() != RUN or (RUN / 'run.lock').is_symlink():
        raise ValueError('Expected plain local experiment paths')
    with (RUN / 'run.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if start and any(p.name != 'run.lock' for p in RUN.iterdir()):
            raise ValueError('This comparison already has evidence. No second repair.')
        with prepare.workspace(RUN), patch.object(host, 'RUN', RUN):
            # KIT and APP still point inside the temporary workspace.
            files, packet, record = before(harness)
            yield files, packet, record
            before(harness)


def receipt():
    names = ('preflight.json', 'kit/manifest.json', 'repair.started', 'repair-probes.jsonl',
             'report.json', 'app.tar.gz', 'frozen.json')
    return dict(launcher=host.data_hash(Path(__file__)),
                files={name: evidence.digest(evidence.read(RUN, name)) for name in names})


def initial_guard(expected):
    observe = protocol.observe_one
    first = True

    def checked(*args):
        nonlocal first
        result = observe(*args)
        if first:
            if evidence.encoded(dict(result, sequence=1)) != evidence.encoded(expected):
                raise ValueError('Initial observations differ from preflight')
            first = False
        return result

    return patch.object(protocol, 'observe_one', checked)


def repair(harness):
    launcher = host.data_hash(Path(__file__))
    with model_lane(RUN.parent, 'repair', blocking=False), comparison(harness, start=True) as inputs:
        files, packet, record = inputs
        pins = record['pins']
        if evidence.digest(evidence.encoded(record)) != PREFLIGHT or pins['limits'] != protocol.LIMITS:
            raise ValueError('Changed preflight serialization or limits')
        host.APP.mkdir()
        (RUN / 'kit').mkdir()
        (RUN / 'kit/manifest.json').write_bytes(evidence.read(host.KIT, 'manifest.json'))
        (RUN / 'preflight.json').write_bytes(evidence.encoded(record))
        print('Starting selected local repair on', packet['app']['sha256'], flush=True)
        try:
            with initial_guard(record['probe']):
                report = protocol.launch('repair', host.APP, files, packet, pins, harness, record['dry']['initial'])
            protocol.freeze(report, packet, pins)
        except BaseException:
            if (RUN / 'repair.started').exists() and host.APP.is_dir():
                host.APP.rename(RUN / 'interrupted')
            raise
        proof = receipt()
        if (proof['launcher'] != launcher or proof['files']['preflight.json'] != PREFLIGHT
                or proof['files']['kit/manifest.json'] != pins['kit']):
            raise ValueError('Launch evidence changed')
        # Publish only after a final check of the kit, controller, harness and input.
        before(harness)
        with (RUN / 'receipt.json').open('xb') as out:
            out.write(evidence.encoded(proof))
        print('Frozen', proof['files']['app.tar.gz'], 'entries', report['entries'],
              'seconds', report['seconds'], 'stop', report['repair']['reason'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['repair'])
    parser.add_argument('--harness', type=Path, required=True)
    repair(parser.parse_args().harness.resolve())
