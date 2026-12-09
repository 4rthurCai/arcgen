"""Local-only repair of a verified fixed app, with private source-authored tests.

The launcher sends the bounded, verified packet over stdin. It contains no
independent grader, scores, old feedback, model history or credentials.
"""

import argparse
import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile

from arcgen import acceptance, agent, browser_check, checks, config, free_scaffold, log, phase_artifacts
from arcgen import pipeline, repair_runtime, requirements, web_profile

ROOTS = ('frontend/src/', 'frontend/public/', 'backend/src/')


def app_files(output, fixed):
    paths = [output / name for name in fixed if not name.startswith(ROOTS) and (output / name).exists()]
    for prefix in ROOTS:
        paths.extend(phase_artifacts._walk(output / prefix))
    files = phase_artifacts._read(output, paths)
    for name, (raw, _) in files.items():
        base = name.lower().removesuffix('-wal').removesuffix('-shm').removesuffix('-journal')
        if base.endswith(('.db', '.sqlite', '.sqlite3')) or raw.startswith(b'SQLite format 3\x00'):
            raise ValueError('Runtime database in cold-repair source')
    return files


def admit(output, packet):
    if (packet.get('schema') != 1 or set(packet) != {
            'schema', 'app', 'runtime', 'own_tests', 'vision', 'provenance'}
            or not isinstance(packet['runtime'], dict)
            or set(packet['runtime']) != {'names', 'starters', 'required'}):
        raise ValueError('Invalid cold-repair input packet')
    private = output / '.arcgen'
    if private.exists() and (not private.is_dir() or private.is_symlink()
            or any(path.name != 'harness' for path in private.iterdir())):
        raise ValueError('Cold repair requires a fresh private workspace')
    runtime = repair_runtime.Runtime.capture(output, **packet['runtime'])
    if phase_artifacts._index(app_files(output, runtime.fixed)) != packet['app']:
        raise ValueError('Cold-repair app differs from the verified archive')
    tests = packet['own_tests']
    if (not isinstance(tests, dict) or not tests or any(
            not isinstance(name, str) or Path(name).name != name or '\\' in name
            or not name.endswith('.spec.ts') or not isinstance(text, str) for name, text in tests.items())):
        raise ValueError('Invalid frozen own suite')
    own = phase_artifacts._index({name: (text.encode(), 0) for name, text in tests.items()})
    if own['sha256'] != packet['provenance']['own_tests']:
        raise ValueError('Frozen own-suite hash differs')
    vision = packet['vision']
    if (vision is not None and not isinstance(vision, str)
            or (hashlib.sha256(vision.encode()).hexdigest() if vision is not None else None)
            != packet['provenance']['vision_sha256']):
        raise ValueError('Frozen vision hash differs')
    return runtime


def list_suite(output, tree):
    target = output / '.arcgen/cold-list.json'
    try:
        with acceptance.on_disk(output, dict(acceptance.suite(output))):
            code, text = acceptance.command(output, ['--list'], target, timeout=60)
            raw = json.loads(target.read_text()) if target.exists() else {}
    finally:
        target.unlink(missing_ok=True)
    rows = list(acceptance.specs(raw))
    source_ids = {scenario['id'] for node in tree.nodes.values() for scenario in node.scenarios}
    listed = []
    for row in rows:
        matches = [sid for sid in source_ids if row['title'] == sid or row['title'].startswith(sid + ' ')]
        if len(matches) != 1 or len(row.get('tests', [])) != 1:
            raise ValueError('Frozen suite has ambiguous source identities or projects')
        listed.append(matches[0])
    if code or raw.get('errors') or not rows or len(set(listed)) != len(listed):
        raise ValueError('Frozen suite did not list uniquely; no repair request admitted')
    record = {'scenarios': len(source_ids), 'listed': len(listed), 'groups': {},
              'unlisted': sorted(source_ids - set(listed)), 'origin': 'frozen-own-suite'}
    (output / '.arcgen/acceptance-generation.json').write_text(json.dumps(record))
    return record


def run(requirements_dir, output, packet):
    if config.SPEC_STAGE or not config.SINGLE_AGENT or web_profile.name({'free': True}) != 'full':
        raise ValueError('Cold repair currently requires the full free single-agent profile')
    runtime = admit(output, packet)
    tree = requirements.load(requirements_dir)
    source = phase_artifacts._index(phase_artifacts._read(requirements_dir,
        [requirements_dir / 'requirements.yaml', *(requirements_dir / name for name in tree.image_references())]))
    if source['sha256'] != packet['provenance']['source']:
        raise ValueError('Cold-repair source differs from the fixed input')
    log.configure(output)
    report = pipeline.Report(output)
    report.data.update(evaluation_stage='cold-repair', repair_input=packet['provenance'],
                       runtime_preserved=False, terminal=False)
    own = acceptance.suite(output)
    own.clear()
    acceptance.REPORTS.pop(str(output.resolve()), None)
    own.update(packet['own_tests'])
    try:
        if packet['vision'] is not None:
            (output / '.arcgen/vision.json').write_text(packet['vision'])
        spec = free_scaffold.spec(tree)
        (output / '.arcgen/spec.json').write_text(json.dumps(spec, ensure_ascii=False))
        code, text = checks.run(['npm', 'ci', '--offline', '--include=dev', '--include=optional',
                                '--no-audit', '--no-fund'], output, timeout=300)
        runtime.verify(output)
        if code:
            raise RuntimeError('Cold-repair dependency installation failed: ' + text[-1500:])
        installed = browser_check.install(output)
        if not installed.get('ok'):
            raise RuntimeError('Cold-repair browser installation failed')
        acceptance.setup(output)
        listed = list_suite(output, tree)
        report.stage('frozen_suite', **listed, harness='candidate', playwright=browser_check.VERSION)
        initial = acceptance.run(output, tree, 'cold-initial', timeout=min(900, pipeline.remaining() - 60))
        runtime.verify(output)
        report.stage('acceptance_initial', **initial)
        if not acceptance.completed_report(initial) or initial['total'] != listed['listed']:
            raise RuntimeError('No complete initial own-suite observation; no repair request admitted')
        checker = agent.Tools(output, spec, tree, initial, pipeline.remaining, runtime=runtime)
        evidence = {'checks': checker.check()}
        # Integrity errors and uncaught execution failures abort this measurement.
        # No scaffold, vision model, author, builder or warm session is invoked.
        repaired = agent.run(output, spec, tree, initial, evidence, pipeline.remaining, runtime=runtime)
        runtime.verify(output)
        report.stage('agent', **repaired)
        final = pipeline._build_and_smoke(output, spec, tree)
        runtime.verify(output)
        report.stage('final', **final)
        files = app_files(output, runtime.fixed)
        archive = output / '.arcgen/cold-app.tar.gz'
        with tarfile.open(archive, 'w:gz') as target:
            for name, (content, mode) in sorted(files.items()):
                member = tarfile.TarInfo(name)
                member.size, member.mode = len(content), mode
                target.addfile(member, io.BytesIO(content))
        report.data.update(app=phase_artifacts._index(files),
            app_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(), runtime_preserved=True, terminal=True)
        return report.data
    finally:
        acceptance.persist(output)  # Only after the last app-session turn, including an aborted one.
        report.save()
        pipeline._cleanup(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('requirements', type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    raw = sys.stdin.buffer.read(80 * 1024 * 1024 + 1)
    if len(raw) > 80 * 1024 * 1024:
        raise ValueError('Cold-repair packet exceeds its size bound')
    run(args.requirements.resolve(), args.output_dir.resolve(), json.loads(raw))


if __name__ == '__main__':
    main()
