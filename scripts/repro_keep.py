"""Run fixed Keep interactions from original scenarios against an unchanged local generated app."""

import argparse
import json
from pathlib import Path
import re
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from arcgen import checks, requirements


def scenario_inputs(tree):
    def step(rid, index, field):
        return next(s[field] for s in tree.nodes[rid].scenarios[index]['steps'] if field in s)
    create = step('REQ-2.2', 0, 'When')
    title = re.search(r'isolated (.*?) name and Content', create).group(1)
    content = re.search(r'Content with (.*?), then click Close', create).group(1).replace(' followed by a newline and ', '\n')
    delete = re.search(r'isolated (.*?) note with (.*?)\.', step('REQ-2.4', 1, 'Given')).groups()
    archive = re.search(r'isolated (.*?) with (.*?)\.', step('REQ-2.6', 1, 'Given')).groups()
    search = re.search(r'isolated (.*?) with (.*?), (.*?) with (.*?), and (.*?) with (.*?)\.',
        step('REQ-4.1', 0, 'Given')).groups()
    view = re.search(r'isolated (.*?), (.*?) and (.*?) notes, each with (.*?)\.', step('REQ-5.2', 0, 'Given')).groups()
    return {'create': [title, content], 'delete': delete, 'archive': archive,
        'search': [search[i:i+2] for i in range(0, 6, 2)], 'view': [[v, view[3]] for v in view[:3]]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', type=Path, required=True)
    parser.add_argument('--requirements', type=Path, required=True)
    args = parser.parse_args()
    output = args.app.resolve()
    data = scenario_inputs(requirements.load(args.requirements))
    harness = output / '.arcgen/harness'
    harness.mkdir(parents=True, exist_ok=True)
    incoming, report = harness / 'keep-repro-input.json', output / '.arcgen/keep-repro.json'
    shutil.copyfile(Path(__file__).with_suffix('.cjs'), harness / 'keep-repro.spec.cjs')
    (harness / 'keep-repro.config.cjs').write_text("module.exports={testDir:'.',testMatch:'keep-repro.spec.cjs',"
        "workers:1,retries:0,timeout:10000,reporter:[['json']],use:{headless:true,viewport:{width:1440,height:1000}}};")
    try:
        with checks.Server(output, 'keep-scenarios') as server:
            if not server.start():
                raise RuntimeError(server.log_tail())
            incoming.write_text(json.dumps({**data, 'url': server.url}))
            code, text = checks.run(['node', str(harness / 'node_modules/@playwright/test/cli.js'), 'test',
                '--config', 'keep-repro.config.cjs'], harness, timeout=120,
                env={'PLAYWRIGHT_BROWSERS_PATH': str(harness / 'browsers'),
                    'PLAYWRIGHT_JSON_OUTPUT_NAME': str(report), 'ARC_REPRO_INPUT': str(incoming)})
            (output / '.arcgen/keep-repro.log').write_text(text)
            result = json.loads(report.read_text())
            print(json.dumps({'exit': code, 'stats': result.get('stats'), 'errors': result.get('errors')}, indent=2))
            return code
    finally:
        incoming.unlink(missing_ok=True)


if __name__ == '__main__':
    raise SystemExit(main())
