"""Prepare or verify the fixed-app comparison. This entry never runs repair or scoring."""

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch

import final_repair as protocol
from arrival_controls import summary
from final_input import evidence, host
from followup_repair import LIMITS
from github_observations import SELECTION, comparison_input
from arcgen import llm


COMPILER = '188162bb5bf01e8565c0cad4a906eb7dfa721262'
STAGE = 'retained-arrival-repair'
ADAPTER = SELECTION.with_suffix('.cjs')
# Canonical digest of the synthetic observations on the original archive.
# Used only to establish the input, never to assess a repaired application.
OBSERVED = '3d2d323cecbed49f047502242d140d4369df82c41fc02d2b105550b9cbccf2cd'
SELECTED = 'b5ee04934769f1d711827916ad0ea53663d8550a699765591012486b2e4d4337'
ADAPTER_HASH = 'af2d6694b4388f0dc17e91224fe05244dca175dcd30770f65dce31af11dc3d94'
EMPTY_USAGE = dict(llm.Usage().totals, tokens_by_phase={}, failed_attempts_by_phase={})


def selected():
    data = evidence.read(SELECTION.parent, SELECTION.name)
    if evidence.digest(data) != SELECTED or host.data_hash(ADAPTER) != ADAPTER_HASH:
        raise ValueError('Selected input or adapter changed')
    return comparison_input(json.loads(data))


def check_compiler(kit):
    release = kit / 'agent'
    entries = subprocess.check_output(['git', '-C', host.ROOT, 'ls-tree', '-r', '-z', COMPILER,
                                       '--', 'arcgen', 'main.py', 'requirements.txt'])
    names = set()
    for row in entries.decode().rstrip('\0').split('\0'):
        meta, name = row.split('\t', 1)
        mode, kind, sha = meta.split()
        data = evidence.read(release, name)
        header = f'blob {len(data)}\0'.encode()
        if (kind != 'blob' or mode not in ('100644', '100755')
                or (release / name).stat().st_mode != int(mode, 8)
                or hashlib.sha1(header + data).hexdigest() != sha):
            raise ValueError('Compiler differs from selected Git tree')
        names.add(name)
    if names != {str(p.relative_to(release)) for p in release.rglob('*') if p.is_file()}:
        raise ValueError('Unexpected compiler files')


def bind(harness, packet, baseline):
    pins = protocol.bind(harness, packet, baseline)
    check_compiler(host.KIT)
    prior = baseline['frozen']['pins']
    for name, expected in prior['controller'].items():
        root = SELECTION.parent if name.startswith('github-') else Path(__file__).parent
        if evidence.digest(evidence.read(root, name)) != expected:
            raise ValueError('Changed previous controller')
        pins['controller'][name] = expected
    for path in [Path(__file__), Path(__file__).with_name('arrival_controls.py'),
                 Path(__file__).with_name('github_observations.py')]:
        pins['controller'][path.name] = host.data_hash(path)
    if (pins['controller'][SELECTION.name] != SELECTED or pins['adapter'] != ADAPTER_HASH
            or pins['harness'] != prior['harness']
            or pins['controller']['upstream_grader.cjs'] != baseline['scoring']['wrapper']):
        raise ValueError('Comparison environment changed')
    return pins


def validate(record, pins, packet, baseline):
    """Check the observations separately from the retained test replay."""
    dry, own, probe = record['dry'], record['own'], record['probe']
    if (set(record) != {'pins', 'dry', 'own', 'probe'}
            or evidence.encoded(record['pins']) != evidence.encoded(pins)
            or dry['dry'] is not True or type(dry['entries']) is not int or dry['entries'] != 0
            or type(dry['probes']) is not int or dry['probes'] != 1
            or evidence.encoded(dry['usage']) != evidence.encoded(EMPTY_USAGE)
            or dry['app'] != packet['app']):
        raise ValueError('Unexpected dry-run identity, usage or probe count')
    app = packet['app']['sha256']
    before = baseline['retained_own']
    protocol.regressions(before, own['tests'])
    if own['app'] != app or own['tests'] != before:
        raise ValueError('Retained self-test replay differs from the prior audit')
    if (set(probe) != {'sequence', 'app', 'raw', 'report'}
            or type(probe['sequence']) is not int or probe['sequence'] != 1 or probe['app'] != app
            or evidence.digest(evidence.encoded(probe['raw'])) != OBSERVED):
        raise ValueError('Synthetic observations differ from the selected input')
    report = summary(probe['raw'])
    if any(evidence.encoded(r) != evidence.encoded(report) for r in (probe['report'], dry['initial'])):
        raise ValueError('Synthetic report differs from observed facts')
    return record


def measure(files, packet, baseline, pins, harness):
    dry = protocol.disposable('dry', files, packet, pins, harness)
    lines = evidence.read(host.RUN, 'dry-probes.jsonl').splitlines()
    if len(lines) != 1:
        raise ValueError('Expected a single dry observation')
    probe = json.loads(lines[0])
    if evidence.digest(evidence.encoded(probe['raw'])) != OBSERVED:
        raise ValueError('Synthetic input changed before replay')
    own = protocol.disposable('own', files, packet, pins, harness)
    return validate(dict(pins=pins, dry=dry, own=own, probe=probe), pins, packet, baseline)


@contextmanager
def workspace(root):
    # Rebuild the kit from committed bytes. A previous local manifest cannot
    # nominate a different compiler. Only the verified record survives.
    with TemporaryDirectory(dir=root, prefix='attempt-') as temp:
        stage = Path(temp)
        with patch.multiple(host, RUN=stage, KIT=stage / 'kit', APP=stage / 'app',
                            TASK='github', AGENT=COMPILER), patch.multiple(
                protocol, STAGE=STAGE, SELECTION=SELECTION, ADAPTER=ADAPTER, summary=summary, LIMITS=LIMITS):
            host.prepare(host.UPSTREAM)
            path = host.KIT / 'manifest.json'
            path.write_bytes(evidence.encoded(evidence.document(host.KIT, path.name)))
            yield


def run(mode, harness):
    if mode not in ('prepare', 'verify'):
        raise ValueError('Only prepare and verify are supported')
    root = host.ROOT / 'outputs' / f'arrival-repair-github-{COMPILER[:12]}'
    if mode == 'prepare':
        root.mkdir(exist_ok=True)
    if root.resolve() != root:
        raise ValueError('Expected a plain comparison directory')
    with (root / 'run.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = root / 'preflight.json'
        if any(p.name not in ('preflight.json', 'run.lock') for p in root.iterdir()):
            raise ValueError('Unexpected evidence or later operation in this directory')
        files, packet, baseline = selected()
        with workspace(root):
            pins = bind(harness, packet, baseline)
            fresh = mode == 'prepare' and not path.exists()
            if fresh:
                record = measure(files, packet, baseline, pins, harness)
            else:
                record = evidence.document(root, path.name)
            _, current, prior = selected()
            validate(record, bind(harness, current, prior), current, prior)
            if fresh:
                stage = host.RUN / path.name
                stage.write_bytes(evidence.encoded(record))
                stage.replace(path)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('prepare', 'verify'))
    parser.add_argument('--harness', type=Path, required=True)
    args = parser.parse_args()
    record = run(args.mode, args.harness.resolve())
    report, own = record['dry']['initial'], record['own']['tests']
    print('Verified input', record['probe']['app'], 'local diagnostics', report['passed'], '/', report['total'],
          'retained self-tests', sum(own.values()), '/', len(own), 'model entries', record['dry']['entries'])


if __name__ == '__main__':
    main()
