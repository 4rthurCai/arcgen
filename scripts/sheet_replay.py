"""Replay the earlier worksheet controls on a separate disposable deployment."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

import sheet_prepare as prepare
from sheet_prepare import evidence, host, protocol


PREFLIGHT = 'ff497ff1dd84944c164e526e1574b7014db880cb641d4258217219fc9ccda701'
ORIGINAL = 'f49b4ea8005b196d3ebbc0d13574ec5e892fc7b9'
WORKER = Path(__file__).with_name('sheet_replay_child.py')


def before(harness):
    raw = evidence.read(prepare.ROOT, 'preflight.json')
    if evidence.digest(raw) != PREFLIGHT:
        raise ValueError('Unexpected preflight')
    files, packet, baseline = prepare.selected()
    pins = prepare.bind(harness, packet, baseline)
    return files, packet, prepare.validate(json.loads(raw), pins, packet)


def fixture_kit(pins):
    # The retained worker imports holdWrite and the original paste fixture.
    # Running against the current exports would stop before the switch action.
    path = prepare.original.SELECTION
    case = json.loads(prepare.original.checked(path.parent, path.name, prepare.SELECTION_HASH))
    kit = host.ROOT / evidence.relative(case['directory']) / 'kit'
    with patch.object(prepare.arrival_prepare, 'COMPILER', ORIGINAL):
        prepare.arrival_prepare.check_compiler(kit)
    if prepare.source_index(kit / 'requirements', pins['source_files']) != pins['source']:
        raise ValueError('Changed retained requirements')
    return kit


def replay(files, packet, pins, harness):
    # The old diagnostics have their own IDs, unrelated to the 100 source scenarios.
    worker = evidence.digest(evidence.read(WORKER.parent, WORKER.name))
    current = dict(pins, controller={**pins['controller'], WORKER.name: worker})
    if protocol.harness_pin(harness) != pins['harness']:
        raise ValueError('Changed browser harness')
    original = fixture_kit(pins)
    with patch.object(protocol, 'CHILD', WORKER), patch.multiple(host, EXPECTED=5, KIT=original):
        result = protocol.disposable('own', files, packet, current, harness)
    if (fixture_kit(pins) != original or evidence.digest(evidence.read(WORKER.parent, WORKER.name)) != worker
            or protocol.harness_pin(harness) != pins['harness']):
        raise ValueError('Changed replay environment')
    return dict(kind='retained-gesture-replay', fixtures=ORIGINAL, worker=worker, **result)


def run(harness):
    with prepare.workspace(prepare.ROOT.parent):
        files, packet, record = before(harness)
        result = replay(files, packet, record['pins'], harness)
        before(harness)
        return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--harness', type=Path, required=True)
    print(json.dumps(run(parser.parse_args().harness.resolve()), sort_keys=True))
