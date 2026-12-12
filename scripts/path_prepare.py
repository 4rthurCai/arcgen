"""Prepare and verify one fixed-app GitHub input without invoking a model or grader."""

import argparse
from contextlib import contextmanager
import fcntl
import json
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch

import arrival_audit
import arrival_prepare as prior
import arrival_repair
import scoped_regression
from arrival_prepare import protocol
from final_controls import fields, flags, require
from final_input import evidence, host
from path_controls import optional, summary


COMPILER = '615908ab6bc95b32720c44cd6673a69171dbc190'
STAGE = 'retained-path-repair'
ROOT = host.ROOT / 'outputs' / f'path-preflight-github-{COMPILER[:12]}'
ADAPTER = prior.SELECTION.with_name('github-paths.cjs')
RECEIPT = 'ac0454c53bf9a1a590fcde032a00e0d50b11ec544e6ba516558c13bab5d21bf2'
ARCHIVE = '8905664d1cc14d501431005f530da53049413dfb27b43d3c6f0f329f3c584ddc'
APP = 'bed99cfd20503b25a7876990316858e9ee76d57c9ea1537decf9479b11a63310'
SCOPES = '2a09f02a778a7886fe208c0aef12bdbd0589d355336d2b101a01b254daa4084e'
ADAPTER_HASH = '14ca786115fb431fbdd4bd59fbc5a5bbf46f49e7954831e5fbd945bb2eba2350'
CONTROLS = '72a9f2ad01a1d3b0e280f3934f2ff87b06bc0eb6944fc3ea849e526e054a6e2d'
# Only the original input is subject to this fingerprint.
OBSERVED = 'cfef9ed992de418e4529af08058e37651b14ab599e2944a97ebb6127624488a7'


def digest(value):
    return evidence.digest(evidence.encoded(value))


def behavior(raw):
    # The sealed preflight retains both optional snapshots. Their timing and
    # layout do not decide whether a fresh probe reproduces the same input.
    return digest({k: v for k, v in raw.items() if k not in ('preview', 'signout')})


def selected(packet, record):
    files, report, proof = arrival_audit.frozen_result(packet, record)
    index = evidence.index(files)
    if (evidence.digest(evidence.read(arrival_repair.RUN, 'receipt.json')) != RECEIPT
            or proof['files']['app.tar.gz'] != ARCHIVE or index != report['app'] or index['sha256'] != APP
            or any(index['files'].get(k) != packet['app']['files'].get(k) for k in packet['runtime']['names'])):
        raise ValueError('Unexpected previous repair or historical runtime')
    provenance = dict(packet['provenance'], origin=prior.STAGE, repair_compiler=prior.COMPILER,
                      previous_app_sha256=packet['provenance']['app_sha256'], app_sha256=ARCHIVE)
    manifest = evidence.document(host.KIT, 'manifest.json')
    inputs = {k: v for k, v in manifest['files'].items() if k.startswith(('requirements/', 'grader/'))}
    return files, dict(packet, app=index, provenance=provenance), dict(inputs=inputs, pins=record['pins'])


def bind(harness, packet, baseline):
    pins = protocol.bind(harness, packet, baseline)
    prior.check_compiler(host.KIT)
    old = baseline['pins']
    history = dict(final=scoped_regression.ORIGINAL, followup=old['controller']['github-followup.cjs'],
                   observations=old['adapter'], scopes=SCOPES)
    expected = old['controller'] | {'github-' + k + '.cjs': v for k, v in history.items()}
    expected.update({'github-paths.cjs': ADAPTER_HASH, 'path_controls.py': CONTROLS})
    for name, sha in expected.items():
        directory = ADAPTER.parent if name.startswith('github-') else Path(__file__).parent
        if evidence.digest(evidence.read(directory, name)) != sha:
            raise ValueError('Changed path comparison dependency')
        pins['controller'][name] = sha
    for module in ('path_prepare', 'arrival_audit', 'arrival_repair', 'scoped_regression'):
        name = module + '.py'
        pins['controller'][name] = evidence.digest(evidence.read(Path(__file__).parent, name))
    versions = [subprocess.check_output([binary, '--version'], env=host.environment(), text=True).strip()
                for binary in ('node', host.ROOT / '.venv/bin/python')]
    if (pins['harness'] != old['harness'] or pins['adapter'] != ADAPTER_HASH
            or versions != ['v24.22.0', 'Python 3.12.9']):
        raise ValueError('Changed path comparison environment')
    return dict(pins, receipt=RECEIPT, archive=ARCHIVE, app=APP, runtime=digest(packet['runtime']),
                versions=versions, history=history)


@contextmanager
def workspace(root):
    # Leave the earlier controller untouched whenever it checks its own pins.
    observe = protocol.observe_one

    def checked(*args):
        scopes = ADAPTER.with_name('github-scopes.cjs')
        if host.data_hash(scopes) != SCOPES:
            raise ValueError('Changed shared observation helpers')
        result = observe(*args)
        if host.data_hash(scopes) != SCOPES:
            raise ValueError('Changed shared observation helpers')
        return result

    with patch.multiple(prior, COMPILER=COMPILER, STAGE=STAGE, ADAPTER=ADAPTER, summary=summary), \
            patch.object(protocol, 'observe_one', checked), prior.workspace(root):
        yield


def historical(history):
    fields(history, 'app checks journeys')
    require(history['app'] == APP)
    groups = dict(final='entry visibility issue history comparison revision integration conflict session',
                  followup='visibility parent title number standard selected saved rejected',
                  observations='preview creation selection scope options request decision first later unchanged advanced')
    checks = history['checks']
    flags(checks, ' '.join(group + '.' + k for group, names in groups.items() for k in names.split()))
    require({k for k, passed in checks.items() if not passed} == {'final.comparison', 'final.session'})
    paths = history['journeys']
    fields(paths, 'first_blocked overview sign_out')
    require(paths['first_blocked'] == dict(first='lastLine', second='lastLine'))
    optional(paths['overview'], paths['sign_out'])


def validate(record, pins, packet):
    fields(record, 'pins probe dry history')
    require(digest(record['pins']) == digest(pins))
    historical(record['history'])
    dry, probe = record['dry'], record['probe']
    fields(probe, 'sequence app raw report')
    if (type(probe['sequence']) is not int or probe['sequence'] != 1 or probe['app'] != APP
            or packet['app']['sha256'] != APP or behavior(probe['raw']) != OBSERVED):
        raise ValueError('Unexpected path observations for fixed input')
    report = summary(probe['raw'])
    seconds = dry.get('seconds')
    if (type(seconds) not in (float, int) or not math.isfinite(seconds) or seconds < 0
            or digest(dry) != digest(dict(dry=True, app=packet['app'], entries=0, probes=1,
                                         usage=prior.EMPTY_USAGE, seconds=seconds, initial=report))
            or digest(probe['report']) != digest(report)):
        raise ValueError('Unverified dry run or changed repair feedback')
    return record


def measure(files, packet, pins, harness):
    dry = protocol.disposable('dry', files, packet, pins, harness)
    lines = evidence.read(host.RUN, 'dry-probes.jsonl').splitlines()
    if len(lines) != 1:
        raise ValueError('Expected exactly one dry observation')
    probe = json.loads(lines[0])
    if behavior(probe['raw']) != OBSERVED:
        raise ValueError('Unexpected initial observation')
    print('Initial diagnostic verified. Replaying earlier controls on separate deployments.', flush=True)
    history = scoped_regression.measure(files, packet, harness, pins['history'])
    return dict(pins=pins, dry=dry, probe=probe, history=history)


def run(mode, harness):
    if mode not in ('prepare', 'verify'):
        raise ValueError('Only prepare and verify are supported')
    if ROOT.resolve() != ROOT or (ROOT / 'run.lock').is_symlink():
        raise ValueError('Expected a plain directory and lock')
    if mode == 'prepare':
        ROOT.mkdir(exist_ok=True)
    with (ROOT / 'run.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = ROOT / 'preflight.json'
        if path.is_symlink() or any(p.name not in ('preflight.json', 'run.lock') for p in ROOT.iterdir()):
            raise ValueError('Unexpected preflight files')
        fresh = mode == 'prepare' and not path.exists()
        with arrival_repair.comparison(harness) as (_, previous, old):
            files, packet, baseline = selected(previous, old)
            with workspace(ROOT):
                pins = bind(harness, packet, baseline)
                record = measure(files, packet, pins, harness) if fresh else evidence.document(ROOT, path.name)
                validate(record, bind(harness, packet, baseline), packet)
            _, current, source = selected(previous, old)
            require(digest(current) == digest(packet) and digest(source) == digest(baseline))
        if fresh:
            with TemporaryDirectory(dir=ROOT) as temp:
                staged = Path(temp) / path.name
                staged.write_bytes(evidence.encoded(record))
                staged.replace(path)
        return record


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('prepare', 'verify'))
    parser.add_argument('--harness', required=True, type=Path)
    args = parser.parse_args()
    result = run(args.mode, args.harness.resolve())
    report = result['dry']['initial']
    print('Preflight', digest(result), 'local paths', report['passed'], '/', report['total'],
          'model entries', result['dry']['entries'], 'earlier checks', sum(result['history']['checks'].values()),
          '/', len(result['history']['checks']), 'failed', ', '.join(report['errors']))
