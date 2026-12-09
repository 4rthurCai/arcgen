"""Exact controls explicitly activated from a fresh home page in a named landmark."""

import json
import re
import shutil
from pathlib import Path

from arcgen import clock, contract, log, requirements, seeds

HOME = re.compile(r'(?:(?:the |a |an )?(?:visitor|user) '
    r'(?:is (?:signed out |logged out )?(?:on|at)|(?:starts|begins) (?:on|at)) '
    r'|(?:start|begin) (?:on|at) )(?:the )?(?:application )?(?:home ?page|landing page)'
    r'(?: in a (?:fresh|new) (?:unauthenticated|signed-out|logged-out) browser (?:session|context))?\.?', re.I)
ACTION = (r'(?:Activate|Click|Tap) ("[^"\n]+"|[\w][\w -]{0,60}?)(?:\s*\(role=(link|button|menuitem|tab)\))? '
    r'(?:within|inside|in) (?:the )?')
LANDMARK = re.compile(r'\b(navigation|toolbar|menu|dialog) landmark named\s+'
    r'(?:"([^"\n]+)"|([\w][\w -]*))', re.I)
CLOCK_TAIL = re.compile(r'\s*(?:the )?(?:benchmark |requirement )?clock is \d{4}-\d{2}-\d{2}'
    r'(?:[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?(?:Z|[+-]\d{2}:\d{2}| [\w/+:-]+)?\.?', re.I)


def _initial_when(steps):
    """Read one initial action, never search past a transition or unknown clause."""
    if not steps:
        return ''
    step = {k: str(v).strip() for k, v in requirements.step_items(steps[0])}
    given, metadata_known = seeds.prose_view(step.get('given', ''))
    if not metadata_known:
        return ''
    given = given.strip()
    start, _, tail = given.partition(';')
    if not HOME.fullmatch(start.strip()) or (tail and not CLOCK_TAIL.fullmatch(tail)):
        return ''
    if step.keys() - {'id', 'given', 'when', 'then'}:
        return ''
    if step.get('when'):
        return step['when']
    # IDs can keep adjacent keyword clauses separate during DSL normalization.
    # Only a pure Given followed immediately by a When has the same entry state.
    if len(steps) < 2 or step.get('then'):
        return ''
    following = {k: str(v).strip() for k, v in requirements.step_items(steps[1])}
    if following.get('given') or following.keys() - {'id', 'given', 'when', 'then'}:
        return ''
    return following.get('when', '')


def actions(tree):
    found = {}
    for node in tree.nodes.values():
        if not node.scenarios:
            continue
        text = '\n'.join(tree.nodes[rid].text for rid in tree.lineage(node.id))
        owners = {name: role.lower() for name, role in contract.PAIR.findall(text)
            if role.lower() in {'navigation', 'toolbar', 'menu', 'dialog'}}
        owners.update({(m[2] or m[3]).strip(): m[1].lower() for m in LANDMARK.finditer(text)})
        if not owners:
            continue
        scopes = '|'.join(re.escape(s) for s in sorted(owners, key=len, reverse=True))
        action = re.compile(ACTION + rf'("?)(?P<owner>{scopes})\3[.!]?', re.I)
        for scenario in node.scenarios:
            m = action.fullmatch(_initial_when(scenario.get('steps') or []))
            if not m:
                continue
            name, owner = m[1].strip('"'), m['owner']
            if owner not in owners or (not m[1].startswith('"') and re.search(r'\b(?:then|or|if|unless)\b', name, re.I)):
                continue
            roles = ('link', 'button')
            if m[2]:
                roles = (m[2].lower(),)
            elif owners[owner] == 'navigation' and re.search(
                    rf'(?<!\w){re.escape(name)} navigation (?:opens|leads to)\b', text, re.I):
                roles = ('link',)
            found.setdefault((owner, name, roles), {'scope': [owners[owner], owner], 'name': name,
                'roles': list(roles), 'source': scenario.get('id') or node.id})
    return list(found.values())


def instructions(tree):
    targets = actions(tree)
    home_starts = sum(
        bool(re.match(r'^(?:the |a )?(?:user|visitor) (?:starts|begins) (?:on|at) (?:the )?'
                      r'(?:application )?(?:home ?page|landing page)\b', str(value), re.I))
        for node in tree.nodes.values() for scenario in node.scenarios
        for step in (scenario.get('steps') or [])[:1] for key, value in requirements.step_items(step) if key == 'given')
    journey = (f'\n{home_starts} scenarios start at the home page. Exercise a shared path from / into the requested '
               'feature as the specified visitor. Follow documented navigation or search to find existing records. A direct URL only verifies '
               'the destination. Verify signed-in entry separately when required.' if home_starts > 1 else '')
    if not targets:
        return journey
    return (journey + '\nSource actions available directly on the fresh home page. Each needs its own exact accessible name '
        'inside the given landmark. Use links for page navigation.\n' + '\n'.join(
            f"- {t['source']}: {t['scope'][0]} {t['scope'][1]!r}, {t['name']!r} ({' or '.join(t['roles'])})"
            for t in targets))


def probe(output, url, tree, timeout=12):
    from arcgen import checks
    targets = actions(tree) if tree is not None else []
    harness = output / '.arcgen/harness'
    if not targets:
        return {}
    if timeout < 1:
        return {'entry_unavailable': 'No time left for the home-page check'}
    if not (harness / 'node_modules/@playwright/test').is_dir():
        return {'entry_unavailable': 'Playwright is unavailable for the home-page check'}
    runner = 'entry_probe.cjs'
    try:
        shutil.copyfile(Path(__file__).with_name(runner), harness / runner)
    except OSError as error:
        return {'entry_unavailable': f'Could not prepare the home-page check: {error}'}
    stated = clock.extract(tree) or {}
    code, result = checks.run(['node', str(harness / runner), url, json.dumps(targets), stated.get('start', '')],
        output, timeout=timeout, env={'PLAYWRIGHT_BROWSERS_PATH': str(harness / 'browsers')})
    if not code:
        try:
            # checks.run appends stderr, which can include Node warnings after the JSON.
            findings, _ = json.JSONDecoder().raw_decode(result.lstrip())
            if isinstance(findings, list) and all(isinstance(item, str) for item in findings):
                return {'entry_problems': findings}
        except ValueError:
            pass
    reason = log.one_line(result[-350:]) if code else 'Invalid browser report'
    log.info('Entry probe unavailable: ' + reason)
    return {'entry_unavailable': reason or f'Browser exited with code {code}'}
