"""Reconstruct a pinned final application for local diagnostics, without grading or model calls.

The original freeze attests to app bytes. Suite and vision hashes are retrospective.
This has no build phase identity and is deliberately outside repair_holdout.select.
"""

import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import phase_input as evidence
from repair_holdout import archive_files, load_run, runtime_inventory
import sheet_holdout as host

sys.path.insert(0, str(host.ROOT))
from arcgen import requirements


def retained_suite(source, selection):
    folder = source / 'app/.arcgen/e2e'
    names = sorted(path.name for path in folder.glob('*.spec.ts'))
    if not names or len(names) > evidence.MAX_FILES:
        raise ValueError('Expected retained test files')
    files, remaining = {}, evidence.MAX_BYTES
    for name in names:
        raw = evidence.read(folder, name, remaining)
        files[name] = raw, 0
        remaining -= len(raw)
    vision = evidence.read(source, 'app/.arcgen/vision.json') if selection['vision_sha256'] is not None else None
    if (evidence.index(files)['sha256'] != selection['own_tests']
            or (evidence.digest(vision) if vision is not None else None) != selection['vision_sha256']):
        raise ValueError('Retained suite or vision changed after selection')
    return ({name: raw.decode() for name, (raw, _) in files.items()},
            vision.decode() if vision is not None else None)


def historical_inputs(kit, digest):
    raw = evidence.read(kit, 'manifest.json')
    if evidence.digest(raw) != digest:
        raise ValueError('Retained kit manifest changed')
    # Import only pinned bytes in an empty tree. Never copy grader files, caches or extra modules.
    with TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        for name, expected in json.loads(raw)['files'].items():
            if not name.startswith(('agent/', 'requirements/')):
                continue
            data = evidence.read(kit, name)
            if evidence.digest(data) != expected:
                raise ValueError('Retained compiler or source changed')
            path = root / evidence.relative(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            path.chmod(0o644)
        inputs = root / 'requirements'
        names = ['requirements.yaml', *requirements.load(inputs).image_references()]
        return runtime_inventory(root / 'agent', inputs), evidence.disk_index(inputs, names)['sha256']


def fixed_final(case):
    if case['schema'] != 1 or case['origin'] != 'retained-final':
        raise ValueError('Expected a retained final selection')
    source = host.ROOT / evidence.relative(case['source_run'])
    reports = case['reports']
    for name, digest in reports.items():
        if evidence.digest(evidence.read(source, name)) != digest:
            raise ValueError('Baseline evidence changed after selection')
    if set(reports) != {'frozen.json', 'result.json', evidence.document(source, 'result.json')['evidence']}:
        raise ValueError('Incomplete or unexpected retained evidence')
    baseline = load_run(source, host.EXPECTED)
    result = baseline['result']
    if ('phase' in result or 'evaluation_stage' in result
            or result['agent'] != case['source_compiler'] or result['task'] != case['task']
            or result['upstream'] != host.BENCH or result['image'] != host.LINUX_IMAGE
            or result['app_sha256'] != case['app_sha256']
            or {k: result[k] for k in ('passed', 'total')} != case['independent_baseline']):
        raise ValueError('Final application baseline differs from selection')
    archive = evidence.read(source, 'app.tar.gz')
    if evidence.digest(archive) != case['app_sha256']:
        raise ValueError('Final application archive changed')
    tests, vision = retained_suite(source, case['selection'])
    runtime, source_hash = historical_inputs(source / 'kit', case['kit_sha256'])
    files = archive_files(archive, runtime, directories=True)
    provenance = dict(origin='retained-final', origin_compiler=result['agent'], source=source_hash,
        app_sha256=case['app_sha256'], own_tests=case['selection']['own_tests'],
        vision_sha256=case['selection']['vision_sha256'], suite_binding='at-selection')
    packet = dict(schema=1, runtime=runtime, app=evidence.index(files), own_tests=tests,
                  vision=vision, provenance=provenance)
    return archive, packet, baseline


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('selection', type=Path)
    path = parser.parse_args().selection.absolute()
    _, packet, _ = fixed_final(evidence.document(path.parent, path.name))
    print(json.dumps(dict(provenance=packet['provenance'], files=len(packet['app']['files']),
                          suite_files=len(packet['own_tests']), packet_sha256=evidence.digest(evidence.encoded(packet)))))
