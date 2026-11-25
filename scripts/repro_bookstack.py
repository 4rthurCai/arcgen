"""Reproduce original BookStack login, publish, read and reopen-editor scenarios without model calls."""
import argparse
import json
from pathlib import Path
import re
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from arcgen import checks, requirements, seeds


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app',type=Path,required=True)
    parser.add_argument('--requirements',type=Path,required=True)
    args=parser.parse_args();out=args.app.resolve()
    tree=requirements.load(args.requirements)
    def step(rid,field):
        return next(s[field] for s in tree.nodes[rid].scenarios[0]['steps'] if field in s)
    account=next(json.loads(s) for s in re.findall(r'\{[^\n]+\}',step('REQ-2.2','Given')) if 'password' in s)
    datasets, _ = seeds.extract(tree)
    shelf = datasets.get('bootstrap shelf') if 'REQ-4.1' in tree.nodes else None
    given=step('REQ-6.1','Given');when=step('REQ-6.1','When')
    book=re.search(r'UI-created isolated (.*?) and',given).group(1)
    page=re.search(r'; isolated (.*?) does not exist',given).group(1)
    body=re.search(r'Write your page content here\.\.\. with (.*?), then Save Page',when).group(1)
    clocks=re.findall(r'shared clock (\d{4}-\d{2}-\d{2}T[\d:]+Z)',requirements.render(tree))
    harness=out/'.arcgen/harness';harness.mkdir(exist_ok=True)
    incoming=harness/'bookstack-repro-input.json';report=out/'.arcgen/bookstack-repro.json'
    shutil.copyfile(Path(__file__).with_suffix('.cjs'),harness/'bookstack-repro.spec.cjs')
    (harness/'repro.config.cjs').write_text("module.exports={testDir:'.',testMatch:'bookstack-repro.spec.cjs',workers:1,retries:0,timeout:10000,reporter:[['json']],use:{headless:true}};")
    try:
        with checks.Server(out,'scenario-repro') as server:
            if not server.start():raise RuntimeError(server.log_tail())
            incoming.write_text(json.dumps({'url':server.url,'account':account,'book':book,'page':page,'body':body,
                                            'shelf':shelf,'clock':clocks[0] if clocks else None}))
            code,text=checks.run(['node',str(harness/'node_modules/@playwright/test/cli.js'),'test','--config','repro.config.cjs'],harness,timeout=90,
                env={'PLAYWRIGHT_BROWSERS_PATH':str(harness/'browsers'),'PLAYWRIGHT_JSON_OUTPUT_NAME':str(report),'ARC_REPRO_INPUT':str(incoming)})
            (out/'.arcgen/bookstack-repro.log').write_text(text)
            result=json.loads(report.read_text())
            print(json.dumps({'exit':code,'stats':result.get('stats'),'errors':result.get('errors')},indent=2))
            return code
    finally:incoming.unlink(missing_ok=True)


if __name__=='__main__':raise SystemExit(main())
