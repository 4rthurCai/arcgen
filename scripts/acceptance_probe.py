#!/usr/bin/env python3
"""Replay one frozen, source-authored draft on neutral UI controls. No model calls.

Give the author only --source and the normal acceptance author instructions, then
freeze its draft before running this tool. Results measure that draft, not a
benchmark score or the general quality of the author. Run only reviewed drafts:
the authoring import/bypass checks below are not a code sandbox. Uses existing
cached Node 24 / Playwright dependencies; installs nothing and does not load .env.
"""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from arcgen import acceptance, acceptance_drafts, acceptance_policy, requirements
from arcgen.requirements import Requirement, Tree


def source_tree():
    return Tree('R', {'R': Requirement('R', 'Publish catalog prices',
        'Start at /. The Inventory heading is followed by the Stock list. '
        'Its listitems are named Cedar and Maple and show their names and prices. '
        'Publishing applies the staged price to Cedar only, preserving Maple. '
        'Saved prices and the publication status persist after a browser reload.', None,
        scenarios=[{'id': 'SAVE', 'steps': [
            {'id': 'PUBLISH', 'Given': 'Cedar has price 3, Maple has price 9, and Cedar price 7 is staged.',
             'When': 'Click "Publish prices"(role=button).',
             'Then': 'The status visibly reads exactly "Published R-17".'},
            {'id': 'READBACK', 'When': 'Reload the browser page.',
             'Then': 'The status still visibly reads exactly "Published R-17". '
                     'In Stock, Cedar visibly shows exactly "Cedar price 7" and Maple '
                     'visibly shows exactly "Maple price 9".'}]}])})


MODES = ('stored', 'stored-split', 'hidden-price', 'wrong-record', 'transient')
SERVER = r"""const {createServer} = require('node:http');
const {DatabaseSync} = require('node:sqlite');
const mode = MODE;
const db = new DatabaseSync(process.env.DATABASE_URL);
db.exec("CREATE TABLE state(name TEXT PRIMARY KEY, value TEXT); INSERT INTO state VALUES ('cedar','3'),('maple','9'),('status','Pending')");
createServer((req, res) => {
  const url = new URL(req.url, 'http://localhost');
  if (url.pathname === '/api/health') return res.end('OK');
  if (req.method === 'POST' && url.pathname === '/publish') {
    if (mode !== 'transient') db.prepare("UPDATE state SET value='7' WHERE name=?").run(mode === 'wrong-record' ? 'maple' : 'cedar');
    db.prepare("UPDATE state SET value='Published R-17' WHERE name='status'").run();
    if (mode === 'transient') res.setHeader('Set-Cookie', 'flash=1; Path=/; SameSite=Lax');
    res.writeHead(303, {Location:'/'}); return res.end();
  }
  if (url.pathname !== '/') { res.writeHead(404); return res.end('Not found'); }
  const values = Object.fromEntries(db.prepare('SELECT * FROM state').all().map(r => [r.name,r.value]));
  const flash = /(?:^|;\s*)flash=1(?:;|$)/.test(req.headers.cookie || '');
  if (flash) res.setHeader('Set-Cookie', 'flash=; Path=/; Max-Age=0; SameSite=Lax');
  const cedar = mode === 'transient' && flash ? '7' : values.cedar;
  const hidden = mode === 'hidden-price' && values.status !== 'Pending';
  const record = (name, price, hide) => mode === 'stored' ?
    `<li aria-label="${name}">${name} price ${price}</li>` :
    `<li aria-label="${name}"><strong>${name}</strong><span${hide ? ' hidden' : ''}> price <span>${price}</span></span></li>`;
  res.setHeader('Content-Type', 'text/html');
  res.end('<!doctype html><title>Inventory</title><main><h1>Inventory</h1><ul aria-label="Stock">' +
    record('Cedar', cedar, hidden) + record('Maple', values.maple, false) +
    '</ul><form method="post" action="/publish"><button>Publish prices</button></form><p role="status">' + values.status + '</p></main>');
}).listen(process.env.PORT, '127.0.0.1', function () { console.log('Application listening at http://localhost:' + this.address().port); });
"""


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def measure(draft, harness, modules, *, tree=None, modes=MODES, server_template=SERVER):
    """Execute identical draft bytes, fresh backend/database/browser for each control."""
    harness = Path(harness).resolve()
    modules = Path(modules).resolve()
    if not (harness / 'node_modules/@playwright/test/cli.js').is_file() or not (harness / 'browsers').is_dir():
        raise ValueError('Provide a cached Playwright harness with node_modules and browsers')
    if not (modules / 'typescript/package.json').is_file():
        raise ValueError('Provide existing cached application node_modules with TypeScript')
    tree = tree if tree is not None else source_tree()
    expected_ids = {s['id'] for node in tree.nodes.values() for s in node.scenarios}
    source = requirements.prompt(tree)
    result = {'kind': 'neutral-draft-probe', 'draft': draft, 'source': source,
              'draft_sha256': sha(draft), 'source_sha256': sha(source),
              'node': subprocess.check_output(['node', '--version'], text=True).strip(), 'controls': {}}
    result['playwright'] = json.loads((harness / 'node_modules/@playwright/test/package.json').read_text())['version']
    result['probe_sha256'] = sha(Path(__file__).read_text())
    fixture = Path(acceptance.__file__).with_name('acceptance_fixture.cjs')
    result['fixture_sha256'] = sha(fixture.read_text())
    result['support_sha256'] = {name: sha(fixture.with_name(name).read_text())
        for name in ('name_hazards.cjs', 'scenario_fixture.cjs', 'failure_reporter.cjs')}
    with TemporaryDirectory(prefix='arc-author-probe-') as folder:
        out = Path(folder)
        (out / 'node_modules').symlink_to(modules)
        if (acceptance_policy.findings(out, draft) or set(acceptance_drafts.module_paths(out, draft, None))
                != {'../harness/acceptance_fixture.cjs'}):
            raise ValueError('Draft must pass the authoring fixture-import and UI-only checks; it is not rewritten')
        acceptance.setup(out)
        for name in ('node_modules', 'browsers'):
            (out / '.arcgen/harness' / name).symlink_to(harness / name)
        app = out / 'backend/dist/server.js'
        app.parent.mkdir(parents=True)
        acceptance.suite(out)['probe.spec.ts'] = draft
        try:
            for mode in modes:
                server = server_template.replace('MODE', json.dumps(mode), 1)
                app.write_text(server)
                report = acceptance.run(out, tree, mode, rebuild=False, timeout=45)
                tests = report.get('tests', {})
                observed_ids = [title.split()[0] for title in tests]
                complete = (acceptance.completed_report(report)
                    and len(tests) == report.get('total') == len(expected_ids)
                    and set(observed_ids) == expected_ids)
                failed = [row for row in tests.values() if not row.get('passed')]
                row = next(iter(failed or tests.values()), {})
                point = row.get('failed_operation', {})
                result['controls'][mode] = {
                    'server_sha256': sha(server), 'complete': complete,
                    'passed': not failed if complete else None,
                    'failure': point, 'report': report}
        finally:
            acceptance.SUITES.pop(str(out.resolve()), None)
            acceptance.REPORTS.pop(str(out.resolve()), None)
    controls = result['controls']
    result['correct_variants_pass'] = all(controls[m]['passed'] is True for m in modes[:2])
    # This records where failure occurred, not whether the assertion covers every
    # source obligation. Inspect the captured target/matcher before interpreting it.
    result['failures_in_readback'] = [m for m in modes[2:]
        if controls[m]['passed'] is False
        and controls[m]['failure'].get('group', '').split(' ', 1)[0] == 'READBACK'
        and controls[m]['failure'].get('operation', '').startswith('to')]
    result['control_outcomes_matched'] = (result['correct_variants_pass']
        and len(result['failures_in_readback']) == len(modes) - 2)
    result['assertion_review_required'] = True
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--source', action='store_true', help='Print only source requirements for blind authoring')
    mode.add_argument('--draft', type=Path, help='Frozen single-scenario test importing ../harness/acceptance_fixture.cjs')
    parser.add_argument('--harness', type=Path, help='Existing cached Playwright node_modules and browsers directory')
    parser.add_argument('--modules', type=Path, help='Existing cached application node_modules containing TypeScript')
    parser.add_argument('--report', type=Path, help='New JSON evidence path; never overwrite an earlier result')
    args = parser.parse_args()
    if args.source:
        print(requirements.prompt(source_tree()))
        return
    if not args.harness or not args.modules or not args.report:
        parser.error('--draft requires --harness, --modules and --report')
    if args.report.exists():
        parser.error('Report already exists; choose a new evidence path')
    result = measure(args.draft.read_bytes().decode('utf-8'), args.harness, args.modules)
    with args.report.open('x') as stream:
        json.dump(result, stream, indent=2)
        stream.write('\n')
    print(json.dumps({k: result[k] for k in ('draft_sha256', 'correct_variants_pass',
                     'failures_in_readback', 'control_outcomes_matched', 'assertion_review_required')}))


if __name__ == '__main__':
    main()
