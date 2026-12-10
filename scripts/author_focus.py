#!/usr/bin/env python3
"""Prepare a source-only author assignment comparison without any model request.

Capture the ordinary author's first _complete boundary for one existing unit.
Both arms retain its exact shared system message and options; focus only appends
a rendered excerpt of assigned scenarios. This is experiment preparation, not a
production prompt change, semantic validator, model runner or benchmark score.
"""

import argparse
import copy
from dataclasses import replace
import hashlib
import inspect
import json
from pathlib import Path
import sys
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from arcgen import acceptance, config, llm, requirements


MAX_FOCUS_CHARS = 32000
INTRO = ('\n\nAssigned source scenarios (rendered excerpt; no new requirements):\n'
         'Requirement descriptions, prerequisite context and screenshot facts remain in the shared source.\n')


def sha(text):
    return hashlib.sha256(text.encode('utf-8') if isinstance(text, str) else text).hexdigest()


def compiler_identity():
    root = Path(__file__).resolve().parents[1]
    names = subprocess.check_output(['git', 'ls-files', '-z', '--cached', '--others',
        '--exclude-standard', '--', 'arcgen', 'main.py', 'requirements.txt'], cwd=root).decode().split('\0')
    return {'revision':subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip(),
            'files':{name:sha((root / name).read_bytes()) for name in sorted(set(names)) if name}}


def focus_source(tree, selected, limit=MAX_FOCUS_CHARS):
    """Repeat complete assigned scenarios in source order, never clip an obligation."""
    selected = list(selected)
    if not selected or len(set(selected)) != len(selected):
        raise ValueError('Select distinct scenario identities')
    owners, seen = [], []
    nodes = {}
    for rid, node in tree.nodes.items():
        scenarios = [scenario for scenario in node.scenarios if scenario.get('id') in selected]
        seen.extend(scenario['id'] for scenario in scenarios)
        if scenarios:
            owners.append(rid)
        # This is a scenario excerpt, not a replacement requirement tree. Preserve
        # identities/parents and all scenario fields; full context stays in system.
        nodes[rid] = replace(node, text='', images=[], scenarios=scenarios,
                             dependencies=[], extra={}, description_extra={})
    if len(seen) != len(selected) or set(seen) != set(selected):
        raise ValueError('Every selected scenario must have one unambiguous source owner')
    excerpt = requirements.render(requirements.Tree(tree.root, nodes), owners)
    suffix = INTRO + excerpt
    if len(suffix) > limit:
        raise ValueError(f'Complete focus excerpt exceeds {limit} characters; no truncated arm prepared')
    return suffix, seen


def prepare(tree, unit_name, descriptions=None):
    units = [unit for unit in acceptance.units(tree) if unit[0] == unit_name]
    if len(units) != 1:
        raise ValueError('Select one exact, existing ordinary author unit')
    unit = units[0]
    selected = [scenario['id'] for rid in unit[1] for scenario in tree.nodes[rid].scenarios]
    suffix, ordered = focus_source(tree, selected)
    calls = []
    complete_signature = inspect.signature(llm._complete)

    class Captured(Exception):
        pass

    def capture(*args, **kwargs):
        bound = complete_signature.bind(*args, **kwargs)
        bound.apply_defaults()
        calls.append(copy.deepcopy(bound.arguments))
        raise Captured('Offline request captured; no provider invocation')

    with TemporaryDirectory(prefix='arc-focus-prepare-') as directory:
        out = Path(directory)
        acceptance.setup(out)
        try:
            with patch.object(acceptance, 'units', return_value=[unit]), \
                    patch.object(llm, '_complete', side_effect=capture):
                acceptance.generate(tree, out, SimpleNamespace(result=lambda: {'ok':True}),
                                    descriptions=descriptions, workers=1)
        finally:
            acceptance.SUITES.pop(str(out.resolve()), None)
            acceptance.REPORTS.pop(str(out.resolve()), None)
    if len(calls) != 1:
        raise ValueError(f'Expected one initial model boundary, captured {len(calls)}')
    call = calls[0]
    messages = call.pop('messages')
    if [message.get('role') for message in messages] != ['system', 'user']:
        raise ValueError('Expected the normal initial two-message author request')
    system, user = (message['content'] for message in messages)
    return {
        'kind':'offline-author-focus-packet', 'provider_calls':0,
        'boundary':'llm._complete input; final SDK options must be recorded on execution',
        'unit':unit_name, 'owners':unit[1], 'scenarios':ordered,
        'source_sha256':sha(requirements.prompt(tree)),
        'system':system, 'baseline_user':user, 'focus_suffix':suffix,
        'call':call,
        'defaults':{'model':config.MODEL, 'reasoning':llm.REASONING,
                    'max_output_tokens':llm.MAX_OUTPUT_TOKENS, 'stream':llm.STREAM},
        'hashes':{'system':sha(system), 'baseline_user':sha(user),
                  'focus_user':sha(user + suffix), 'focus_suffix':sha(suffix)},
        'comparison':'Focus changes assignment length, position and repetition jointly; '
                     'one pair does not prove a causal mechanism, generalization or app score gain.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('requirements', type=Path)
    parser.add_argument('--unit', required=True)
    parser.add_argument('--vision', type=Path, help='Existing source screenshot descriptions only')
    parser.add_argument('--packet', required=True, type=Path)
    args = parser.parse_args()
    compiler = compiler_identity()
    yaml_path = args.requirements / 'requirements.yaml'
    yaml_bytes = yaml_path.read_bytes()
    tree = requirements.load(args.requirements)
    vision_bytes = args.vision.read_bytes() if args.vision else None
    vision = json.loads(vision_bytes) if vision_bytes is not None else None
    packet = prepare(tree, args.unit, vision)
    if compiler_identity() != compiler:
        raise ValueError('Compiler changed during preparation')
    if yaml_path.read_bytes() != yaml_bytes:
        raise ValueError('Requirements changed during preparation')
    packet['compiler'] = compiler
    packet['source_inputs'] = {
        'requirements':{'path':str(args.requirements.resolve()),
                        'yaml_sha256':sha(yaml_bytes)},
        'vision':{'path':str(args.vision.resolve()), 'sha256':sha(vision_bytes),
                  'source_only_provenance':'unverified; review before any provider execution'} if args.vision else None}
    packet['preparer_sha256'] = sha(Path(__file__).read_text())
    args.packet.parent.mkdir(parents=True, exist_ok=True)
    with args.packet.open('x') as stream:
        json.dump(packet, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    print(json.dumps({'packet':str(args.packet), 'scenarios':packet['scenarios'],
                      'focus_chars':len(packet['focus_suffix']), 'provider_calls':0}))


if __name__ == '__main__':
    main()
