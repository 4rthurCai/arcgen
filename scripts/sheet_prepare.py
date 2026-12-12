"""Dry preparation of a fixed Sheet repair. Never admit a model call or invoke grading."""

import argparse
from contextlib import contextmanager
import fcntl
import json
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch

import arrival_prepare
import final_repair as protocol
import sheet_observations as original
from final_input import evidence, host, requirements
from sheet_controls import summary


COMPILER = 'ea6e0c49d2523f9558d2f573fde2ff7ef77f295f'
STAGE = 'retained-gesture-repair'
LIMITS = dict(estimated_cny=1.0, seconds=3000, entries=32)
ROOT = host.ROOT / 'outputs' / f'gesture-preflight-sheet-{COMPILER[:12]}'
ADAPTER = original.SELECTION.with_name('sheet-gestures.cjs')
SELECTION_HASH = '328b4378be4669834f03fe999df6ac56ad8ee2daf4a83e98635e3d6d4ce417a9'
ADAPTER_HASH = '0b7f47daa94b6df0e833cc932f5257c992266b5e0a20635c9498a9d477dc16f1'
CONTROLS = 'a2d17505ccd456aaacda4491c5db291952b42c6d9521bf9212f91c6b6c80f91c'
HISTORICAL = 'a2a3695736444a930e048e1f8cdfdb3138fc52c62d0a17b82a6640c965e2e05c'
HARNESS = '89dd2b5784499bd75bbb25028206079a087f7e534b30ee76ad48e0ee03aa2050'
# Only for the unchanged input. A repaired application is evaluated on its actual observations.
OBSERVED = '1911057e16168a15fc7e68d3263e7a4569a6c56885745238b114d2971dbaced1'


def digest(value):
    return evidence.digest(evidence.encoded(value))


def source_index(source, expected):
    # Some supplied images are not referenced in the DSL. Bind the whole
    # public directory and separately reproduce the worker's consumed files.
    supplied = [str(p.relative_to(source)) for p in source.rglob('*') if p.is_file()]
    full = evidence.disk_index(source, supplied)['files']
    if digest({k: v['sha256'] for k, v in full.items()}) != expected:
        raise ValueError('Prepared requirements differ from the frozen input')
    names = ['requirements.yaml', *requirements.load(source).image_references()]
    if not set(names).issubset(full):
        raise ValueError('Missing referenced requirements file')
    return digest({k: full[k] for k in names})


def selected():
    selection = original.SELECTION
    case = json.loads(original.checked(selection.parent, selection.name, SELECTION_HASH))
    files, packet = original.retained(case)
    manifest = evidence.document(host.ROOT / case['independent'] / 'kit', 'manifest.json')
    inputs = {k: v for k, v in manifest['files'].items() if k.startswith(('requirements/', 'grader/'))}
    provenance = packet['provenance']
    provenance['source'] = source_index(host.KIT / 'requirements', provenance['source_files'])
    return files, packet, dict(inputs=inputs)


def bind(harness, packet, baseline):
    pins = protocol.bind(harness, packet, baseline)
    with patch.object(arrival_prepare, 'COMPILER', COMPILER):
        arrival_prepare.check_compiler(host.KIT)
    old = original.SELECTION.with_suffix('.cjs')
    for path in [old, Path(__file__), *(Path(__file__).with_name(k + '.py') for k in
                 ('sheet_observations', 'sheet_controls', 'arrival_prepare'))]:
        pins['controller'][path.name] = evidence.digest(evidence.read(path.parent, path.name))
    env = host.environment()
    versions = [subprocess.check_output([command, '--version'], env=env, text=True).strip()
                for command in ('node', host.ROOT / '.venv/bin/python')]
    if (versions != ['v24.22.0', 'Python 3.12.9'] or pins['controller']['sheet_controls.py'] != CONTROLS
            or pins['adapter'] != ADAPTER_HASH or pins['harness'] != HARNESS
            or pins['controller'][old.name] != HISTORICAL
            or pins['controller'][original.SELECTION.name] != SELECTION_HASH):
        raise ValueError('Changed gesture input, adapter or browser environment')
    pins.update(versions=versions, source=packet['provenance']['source'], source_files=packet['provenance']['source_files'],
                runtime=digest(packet['runtime']),
                app=packet['app']['sha256'])
    return pins


def validate(record, pins, packet):
    if set(record) != {'pins', 'dry', 'probe'} or digest(record['pins']) != digest(pins):
        raise ValueError('Changed preflight identity')
    dry, probe = record['dry'], record['probe']
    if (set(probe) != {'sequence', 'app', 'raw', 'report'}
            or type(probe['sequence']) is not int or probe['sequence'] != 1
            or probe['app'] != packet['app']['sha256'] or digest(probe['raw']) != OBSERVED):
        raise ValueError('Unexpected observations for the original application')
    report = summary(probe['raw'])
    seconds = dry.get('seconds')
    if (type(seconds) not in (float, int) or not math.isfinite(seconds) or seconds < 0
            or digest(dry) != digest(dict(dry=True, app=packet['app'], entries=0, probes=1,
                usage=arrival_prepare.EMPTY_USAGE, seconds=seconds, initial=report))
            or digest(probe['report']) != digest(report)):
        raise ValueError('Expected a single dry observation with matching outcomes and zero usage')
    return record


@contextmanager
def workspace(root):
    with TemporaryDirectory(dir=root, prefix='prepare-') as temp:
        stage = Path(temp)
        with patch.multiple(host, RUN=stage, KIT=stage / 'kit', APP=stage / 'app',
                            TASK='sheet', AGENT=COMPILER), patch.multiple(
                protocol, STAGE=STAGE, SELECTION=original.SELECTION,
                ADAPTER=ADAPTER, summary=summary, LIMITS=LIMITS):
            host.prepare(host.UPSTREAM)
            manifest = host.KIT / 'manifest.json'
            manifest.write_bytes(evidence.encoded(evidence.document(host.KIT, manifest.name)))
            yield


def run(mode, harness):
    if mode not in ('prepare', 'verify'):
        raise ValueError('Only prepare and verify are supported')
    if ROOT.resolve() != ROOT or (ROOT / 'run.lock').is_symlink():
        raise ValueError('Expected a plain experiment directory')
    if mode == 'prepare':
        ROOT.mkdir(exist_ok=True)
    with (ROOT / 'run.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = ROOT / 'preflight.json'
        if path.is_symlink() or any(p.name not in ('preflight.json', 'run.lock') for p in ROOT.iterdir()):
            raise ValueError('Unexpected preflight files')
        with workspace(ROOT):
            files, packet, baseline = selected()
            pins = bind(harness, packet, baseline)
            fresh = mode == 'prepare' and not path.exists()
            if fresh:
                dry = protocol.disposable('dry', files, packet, pins, harness)
                lines = evidence.read(host.RUN, 'dry-probes.jsonl').splitlines()
                if len(lines) != 1:
                    raise ValueError('Missing or repeated observations')
                record = dict(pins=pins, dry=dry, probe=json.loads(lines[0]))
            else:
                record = evidence.document(ROOT, path.name)
            _, current, baseline = selected()
            validate(record, bind(harness, current, baseline), current)
            if fresh:
                staged = host.RUN / path.name
                staged.write_bytes(evidence.encoded(record))
                staged.replace(path)
            return record


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('prepare', 'verify'))
    parser.add_argument('--harness', required=True, type=Path)
    args = parser.parse_args()
    record = run(args.mode, args.harness.resolve())
    report = record['dry']['initial']
    print('Verified preflight', digest(record), 'local gestures', report['passed'], '/', report['total'],
          'model entries', record['dry']['entries'], 'failed', ', '.join(report['errors']))
