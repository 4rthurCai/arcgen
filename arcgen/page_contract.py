"""Deterministic shared-control ownership and explicit URL state between modules."""

import re
from arcgen import contract, navigation


def equivalent_ids(tree, module):
    owned = {(p['name'], p['role']) for p in contract.for_module(tree, module)}
    return {cid for cid, p in contract.index(tree).items() if (p['name'], p['role']) in owned}


def normalize(spec, tree):
    navigation.normalize(spec, tree)
    layout = next((m['id'] for m in spec.get('modules', []) if m.get('layout')), None)
    pairs = contract.index(tree)
    navigation_ids = set(spec.get('layout_ui', []))
    for host in spec.get('modules', []):
        for page in host.get('pages') or []:
            ui = page.get('ui')
            if not isinstance(ui, dict):
                continue
            groups = {}
            for cid, owner in ui.items():
                if cid in pairs:
                    groups.setdefault((pairs[cid]['name'], pairs[cid]['role']), []).append(cid)
            for ids in groups.values():
                owners = {ui[cid] for cid in ids if isinstance(ui[cid], str)}
                if layout not in owners or len(owners) < 2 or navigation_ids.intersection(ids):
                    continue
                features = owners - {layout}
                # Do not guess between multiple business owners when the feature owner is ambiguous.
                if len(features) == 1:
                    feature = next(iter(features))
                    ui.update({cid: feature for cid in ids})
                    navigation_ids.difference_update(ids)
    spec['layout_ui'] = sorted(navigation_ids)


def url_problems(spec):
    state = spec.setdefault('url_state', [])
    if not isinstance(state, list):
        return ['url_state must be a list of {param, writer, readers, meaning}']
    modules = {m['id'] for m in spec['modules']}
    problems, seen = [], set()
    for entry in state:
        if not isinstance(entry, dict):
            problems.append('each url_state entry must be an object')
            continue
        param = entry.get('param')
        if not isinstance(param, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*', param) or param in seen:
            problems.append(f'url_state param {param!r} must be a unique query parameter identifier')
        if isinstance(param, str):
            seen.add(param)
        if not isinstance(entry.get('writer'), str) or entry['writer'] not in modules:
            problems.append(f'url_state {param!r} has an unknown writer')
        readers = entry.get('readers')
        if (not isinstance(readers, list) or not readers or any(not isinstance(r, str) or r not in modules for r in readers)
                or len(readers) != len(set(r for r in readers if isinstance(r, str)))):
            problems.append(f'url_state {param!r} needs unique existing reader modules')
        if not isinstance(entry.get('meaning'), str) or not entry['meaning'].strip():
            problems.append(f'url_state {param!r} needs a meaning including values/defaults')
    return problems


def drop_invalid_url_state(spec):
    """Fallback only: keep the valid url_state entries instead of failing the whole spec."""
    state = spec.get('url_state')
    kept = []
    for entry in state if isinstance(state, list) else []:
        if not url_problems({**spec, 'url_state': kept + [entry]}):
            kept.append(entry)
    spec['url_state'] = kept
