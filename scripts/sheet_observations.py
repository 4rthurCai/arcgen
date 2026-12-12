"""Reproduce local, source-derived gestures on a discarded copy of a verified Sheet archive."""

import argparse
import json
from pathlib import Path

from compare_results import load_run
from final_input import archive_files, evidence, host
from final_repair import harness_pin
from probe_final import observe

SELECTION = host.ROOT / 'benchmarks/stage-evaluation/sheet-observations.json'


def checked(root, name, digest):
    raw = evidence.read(root, name)
    if evidence.digest(raw) != digest:
        raise ValueError('Changed Sheet evidence ' + name)
    return raw


def retained(case):
    if case['schema'] != 1 or case['origin'] != 'sheet-calibration':
        raise ValueError('Expected the selected Sheet calibration')
    folder = host.ROOT / evidence.relative(case['directory'])
    frozen = folder / 'independent-input'
    run = host.ROOT / evidence.relative(case['independent'])
    verified = json.loads(checked(frozen, 'verified.json', case['verification_sha256']))
    checked(frozen, 'frozen.json', verified['frozen_sha256'])
    checked(run, 'kit/manifest.json', verified['grader_manifest_sha256'])
    result = json.loads(checked(run, 'result.json', case['result_sha256']))
    checked(run, result['evidence'], case['detail_sha256'])
    baseline = load_run(run, host.EXPECTED, frozen_directory=frozen)
    origin = baseline['frozen']['calibration_origin']
    if (result != baseline['result'] or result['task'] != 'sheet'
            or result['upstream'] != host.BENCH or result['app_sha256'] != verified['archive_sha256']
            or verified['score_directory'] != case['independent'] or origin['directory'] != case['directory']):
        raise ValueError('Inconsistent Sheet input')
    calibration = json.loads(checked(folder, 'packet.json', origin['packet_sha256']))
    source = {k.removeprefix('requirements/'): value for k, value in baseline['inputs'].items()
              if k.startswith('requirements/')}
    if not source or source != calibration['source_files']:
        raise ValueError('Public source differs from independent input')
    for name, digest in source.items():
        checked(folder / 'kit/requirements', name, digest)

    runtime = calibration['runtime']
    files = archive_files(checked(frozen, 'app.tar.gz', result['app_sha256']), runtime)
    app = evidence.index(files)
    if (app['sha256'] != origin['final_source_index_sha256']
            or calibration['app']['sha256'] != origin['original_source_index_sha256']
            or any(app['files'].get(k) != calibration['app']['files'].get(k) for k in runtime['names'])):
        raise ValueError('Sheet archive or runtime changed')
    # Admit with the calibration's original gesture files. Deployment only
    # verifies their digest. Nothing writes them to the app or executes them.
    suite = calibration['suite']
    digest = evidence.index({k: (v.encode(), 0) for k, v in suite.items()})['sha256']
    packet = dict(schema=1, runtime=runtime, app=app, own_tests=suite, vision=None,
                  provenance=dict(own_tests=digest, vision_sha256=None, app_sha256=result['app_sha256'],
                                  source_files=evidence.digest(evidence.encoded(source))))
    return files, packet


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--harness', type=Path, required=True)
    args = parser.parse_args()
    selection = evidence.read(SELECTION.parent, SELECTION.name)
    files, packet = retained(json.loads(selection))
    adapter = SELECTION.with_suffix('.cjs')
    harness = args.harness.resolve()
    digest, modules = host.data_hash(adapter), harness_pin(harness)
    raw = observe(files, packet, adapter, digest, harness)
    if modules != harness_pin(harness) or selection != evidence.read(SELECTION.parent, SELECTION.name):
        raise ValueError('Sheet control environment changed')
    print(json.dumps(dict(kind='local-development-control', app=packet['app']['sha256'],
                          selection=evidence.digest(selection), source_files=packet['provenance']['source_files'],
                          harness=modules, adapter=digest, observations=raw), indent=2))


if __name__ == '__main__':
    main()
