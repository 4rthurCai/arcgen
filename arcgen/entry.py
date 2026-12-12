"""Source-defined entry paths and exact fresh-home actions in named landmarks."""

import json
import re
import shutil
from pathlib import Path

from arcgen import clock, contract, entry_paths, log, requirements, seeds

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


def _home_step(raw):
    """String reference lists annotate a clause without changing the entry state."""
    step = requirements.unambiguous_step(raw)
    if step.keys() - {'id', 'references', 'given', 'when', 'then'}:
        return {}
    refs = step.pop('references', [])
    if not isinstance(refs, list) or any(not isinstance(ref, str) or not ref.strip() for ref in refs):
        return {}
    return {k: str(v).strip() for k, v in step.items()}


def _initial_when(steps):
    """Read one initial action, never search past a transition or unknown clause."""
    if not steps:
        return ''
    step = _home_step(steps[0])
    given, metadata_known = seeds.prose_view(step.get('given', ''))
    if not metadata_known:
        return ''
    given = given.strip()
    start, _, tail = given.partition(';')
    if not HOME.fullmatch(start.strip()) or (tail and not CLOCK_TAIL.fullmatch(tail)):
        return ''
    if step.get('when'):
        return step['when']
    # IDs can keep adjacent keyword clauses separate during DSL normalization.
    # Only a pure Given followed immediately by a When has the same entry state.
    if len(steps) < 2 or step.get('then'):
        return ''
    following = _home_step(steps[1])
    if following.get('given'):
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


_DUAL_ROUTE = re.compile(
    r'\b(?:appl(?:y|ies) to|support(?:s)?|work(?:s)? (?:with|for)) (?:both )?'
    r'direct navigation (?:as well as|and) navigation (?:from|through|via) [^.!?;\n]{1,100}(?=[.!?;]|$)', re.I)


def _navigation_sentences(text):
    for paragraph in re.split(r'\n[ \t]*\n', requirements.ui_passage(text)):
        for sentence in re.split(r'(?<=[.!?;]) ', ' '.join(paragraph.split())):
            if not re.search(r"\?|\b(?:not|never|no|if|unless|except|may|might|optional|example|unsupported)\b|n't\b",
                             sentence, re.I):
                yield sentence


def direct_routes(tree):
    """Explicit dual entry contracts, inherited only by the declaring subtree."""
    routes = {}
    for node in tree.nodes.values():
        for sentence in _navigation_sentences(node.text):
            match = _DUAL_ROUTE.search(sentence)
            if match:
                routes[node.id] = match[0]
                break
    return routes


_DETAIL_RULE = (r'\bdetail (?:pages?|views?) (?:and reloads? )?must (?:work|open|load) '
                r'(?:independently of|without) (?:earlier|prior|previous) list navigation\b')
_INDEPENDENT = re.compile(
    r'\bdirectly openable (?:[\w, -]{1,80} )?pages?\b'
    rf'|{_DETAIL_RULE}'
    r'|\bexisting [\w -]{1,48} pages? (?:can be |are )?opened directly\b', re.I)
_RETURN_OPEN = re.compile(
    r'\breturns? (?:to (?:the )?(?:application )?)?(?:home(?: page)?|landing page)'
    r'(?:, (?:and )?| and |\. (?:then )?)(?P<reopen>re-?opens? (?!(?:(?:a|the) )?(?:closed|archived)\b)\w'
    r'|opens? [^.,;!?]{1,76} again\b)', re.I)
_OTHER_PATH = re.compile(
    r"\b(?:urls?|uri|bookmarks?|address bar|history|deep link|directly|new tab|new window|"
    r"(?:saved|copied|shared) link|signs? out|logs? out|switch(?:es)? accounts?)\b"
    r"|https?://|[`\"]/", re.I)


def return_journeys(tree):
    """A home transition and a subsequent reopening must share an explicit When."""
    found = {}
    for node in tree.nodes.values():
        for scenario in node.scenarios:
            sid = scenario.get('id')
            if not sid:
                continue
            for step in scenario.get('steps') or []:
                action = requirements.unambiguous_step(step).get('when')
                if not isinstance(action, str):
                    continue
                text = ' '.join(requirements.ui_passage(action).split())
                if _OTHER_PATH.search(text):
                    continue
                text = re.sub(r'`[^`]*`|"[^"]*"|“[^”]*”', 'value', text)
                if re.search(r"\b(?:if|unless|example|not|never)\b|n't\b|\?", text, re.I):
                    continue
                if _RETURN_OPEN.search(text):
                    found[sid] = node.id
                    break
    return found


_LITERAL = re.compile(r'`[^`]*`|"[^"]*"|“[^”]*”')
_CHANGE_CONTEXT = re.compile(
    r"\b(?:signs?[- ]?out|logs?[- ]?out|(?:fresh|new|another|different|second) (?:browser|session|context|"
    r"user|account|visitor|tab|window)|switch(?:es)? (?:accounts?|users?)|if|unless|example|not|never|or)\b"
    r"|n't\b|\?", re.I)
_FORM_RETURN = re.compile(
    r'\b(?:clicks?|activates?|taps?) (\x00\d+\x00)[.,;] (?:the (\w+) )?(?:and )?then (?:re-?)?opens? '
    r'(?:the )?[\w -]{1,60} (?:page|form|dialog|screen), (?:clicks?|activates?|taps?) (\x00\d+\x00), '
    r'(?:enters?|fills?|types?) [^.;!?]{1,320}?, (?:and )?(?:clicks?|activates?|taps?) (\x00\d+\x00)(?=[.,;]|$)', re.I)


def _repeated_control(action):
    """Separate literal values from verbs. Require a repeated action around data entry."""
    if not isinstance(action, str) or '\x00' in action:
        return
    text = ' '.join(requirements.ui_passage(action).split())
    if _OTHER_PATH.search(text):
        return
    literals = {}

    def mask(match):
        key = f'\x00{len(literals)}\x00'
        literals[key] = match[0][1:-1]
        return key

    masked = _LITERAL.sub(mask, text)
    if _CHANGE_CONTEXT.search(masked) or any(mark in masked for mark in '"“”`'):
        return
    if match := _FORM_RETURN.search(masked):
        if actor := match[2]:
            # A different actor can require a separate browser. Abstain on an
            # ambiguous subject rather than carrying the first state forward.
            previous = masked[:match.start()].rsplit('. ', 1)[-1]
            if not previous.casefold().startswith(f'the {actor} '.casefold()) or re.search(
                    r'\bthe\b', previous[4:], re.I):
                return
        first, opener, later = (literals[match[i]] for i in (1, 3, 4))
        if (first != opener == later and 0 < len(opener) <= 80
                and not any(_CHANGE_CONTEXT.search(label) for label in (first, opener))):
            return opener


def form_reentries(tree):
    """Same-step re-entry suggestions only. No inferred role, URL, logout or state change."""
    found = {}
    for node in tree.nodes.values():
        for scenario in node.scenarios:
            if not (sid := scenario.get('id')):
                continue
            for step in scenario.get('steps') or []:
                if name := _repeated_control(requirements.unambiguous_step(step).get('when')):
                    found[sid] = name
                    break
    return found


def repeated_entries(tree, journeys, routes=None):
    """Pair an opening and a home return, without asserting what home lists."""
    if not journeys:
        return []
    if routes is None:
        routes = direct_routes(tree)
    return entry_paths.frequent_returns(tree, routes, journeys, _RETURN_OPEN) if routes else []


def _discovery_note(tree, routes):
    # These are design options. Neither a valid URL nor a return journey
    # establishes a listing permission, a root locator or a fresh session.
    independent = {}
    for node in tree.nodes.values():
        for sentence in _navigation_sentences(node.text):
            if match := _INDEPENDENT.search(sentence):
                independent.setdefault(match[0].casefold(), node.id)
    note = ''
    extra = [rid for rid in dict.fromkeys(independent.values()) if rid not in routes]
    if extra:
        note += (f'\nIndependent opening ({", ".join(extra[:3])}). Resolve the record without prior list '
                 'state through the specified entry. Support its real URL where direct access is required. '
                 'Verify access for the current viewer. This does not imply listing.')
    if repeated := form_reentries(tree):
        note += (f'\nForm re-entry ({", ".join(list(repeated)[:3])}). Check any required feedback before '
                 'leaving. Keep the entry in its intended view, then verify the later same-named action for '
                 'that actor. Preserve access rules. Avoid adding a logout or reset.')
    if entries := entry_paths.named_entries(tree):
        labels = ', '.join(f'{sid} {json.dumps(name, ensure_ascii=False)}' for sid, name in list(entries.items())[:3])
        note += (f'\nNamed entries ({labels}). Follow the opening action in its stated scope as that actor. '
                 'A same-named field at the destination does not provide an entry. Preserve other required paths.')
        note += (' Where an overview already lists accessible parents and the source permits it, consider '
                 'contextual shortcuts next to each parent for those entries. Link to the actual record or '
                 'prepared state. Scope actions by permission. Keep normal discovery and never pick a default parent.')
    if records := entry_paths.record_entries(tree):
        note += (f'\nRecord entries ({", ".join(records[:3])}). Use the stated path and verify the owner '
                 'and content on arrival. Existence grants no listing permission. Where a list is provided, '
                 'make the actual title or identifying data usable to open the record.')
    journeys = return_journeys(tree)
    if journeys:
        note += (f'\nReturn home and reopen ({", ".join(list(journeys)[:3])}). Repeat the specified path '
                 'as that actor. Rediscover the same collection or record and verify any saved change.')
        if samples := repeated_entries(tree, journeys, routes):
            examples = ', '.join(f'{json.dumps(label, ensure_ascii=False)} ({start}, {end})'
                                 for label, start, end in samples)
            note += (f' Repeated first opens with home re-entry include {examples}. Preserve specified search '
                     'and parent paths. If the source permits previews on a landing overview of parents, '
                     'consider a live, scrollable list of active records per parent. Reuse the named '
                     'collection link for the full list, with exact title links and owner alongside. '
                     'Keep older active items reachable beyond recent updates. Respect specified order and '
                     'listing rights for the current viewer on every account change. Never publish unlisted '
                     'records or assume a default collection. After sign-in where required, verify discovery, '
                     'click and check identity at the destination.')
            scopes = {journeys[end] for _, _, end in samples}
            if titles := entry_paths.arrival_titles(tree, visible_in=scopes):
                note += (f' For visible openings ({", ".join(list(titles)[:3])}), use browse from the stated '
                         'start as the authorized viewer. Keep required intermediate steps and filters. '
                         'Check where the record first appears. Where a title link is offered, expect it '
                         'within its owner, click it and expect the matching heading. Verify the owner separately.')
    return note


def _detail_rules(tree):
    return {node.id for node in tree.nodes.values() if any(
        re.fullmatch(_DETAIL_RULE + r'[.!;]?', sentence, re.I)
        for sentence in _navigation_sentences(node.text))}


def independent_details(tree):
    """Sample list independence separately. It need not imply independent URL access."""
    details = _detail_rules(tree)
    if not details:
        return set()
    routes = direct_routes(tree)
    checked, selected = set(), set()
    for node in tree.nodes.values():
        if len(checked) >= 2:
            break
        if not node.scenarios:
            continue
        lineage = tree.lineage(node.id)
        # Repeated declarations on child pages do not multiply visits.
        scope = next((rid for rid in lineage if rid in details), None)
        if not scope or scope in checked or any(rid in routes for rid in lineage):
            continue
        for scenario in node.scenarios:
            if scenario.get('id') and entry_paths.direct_destination(scenario, independent_detail=True):
                checked.add(scope)
                selected.add(scenario['id'])
                break
    return selected


def direct_scenarios(tree):
    """Sample distinct destinations and sign-in paths under the closest dual-entry clause."""
    samples = {rid: {} for rid in direct_routes(tree)}
    if not samples:
        return set()
    details = _detail_rules(tree)
    for node in tree.nodes.values():
        if not node.scenarios:
            continue
        lineage = tree.lineage(node.id)
        owner = next((rid for rid in reversed(lineage) if rid in samples), None)
        if not owner:
            continue
        for scenario in node.scenarios:
            key = entry_paths.direct_destination(scenario)
            # An independent detail can require a heading even when a later
            # display clause gives a choice. Keep it under the existing cap.
            if not key and details.intersection(lineage):
                key = entry_paths.direct_destination(scenario, independent_detail=True)
            if scenario.get('id') and key:
                scope = entry_paths.opening_scope(scenario)
                samples[owner].setdefault((node.id, key, scope), scenario['id'])
    selected = set()
    for candidates in samples.values():
        # Prefer different source owners, then distinct destinations and login
        # paths. Use remaining slots for alternative paths or preconditions.
        owners, actions = {}, {}
        for (node_id, key, _), sid in candidates.items():
            owners.setdefault(node_id, sid)
            actions.setdefault((node_id, key), sid)
        ranked = dict.fromkeys([*owners.values(), *actions.values(), *candidates.values()])
        selected.update(list(ranked)[:3])
    return selected


def route_note(tree):
    routes = direct_routes(tree)
    note = ''
    if routes:
        examples = ' / '.join(f'{rid}: {text}' for rid, text in list(routes.items())[:3])
        note = (f'\nTwo entry paths are specified ({examples}). Keep parent navigation and support opening '
                'the same destination by URL with no previous page state. Follow the stated discovery path. '
                'For required listings verify each link opens the intended record. Direct access alone '
                'does not grant listing permission. Share URL construction across views, including every '
                'owner type. Keep known, permitted navigation usable while unrelated content loads. '
                'For sibling views, share the authorized parent shell for the same viewer and scope. '
                'Invalidate it on access changes. '
                'Where browse is available, open the parent and use observe then expect on the same link. '
                'Wait for access checks before showing restricted controls or records. On viewer or parent '
                'change hide prior links immediately, including while the replacement read is pending. '
                'Check named links in their specified scopes, even beside same-named headings. '
                'Never guess a default owner or hardcode example links.')
    return note + _discovery_note(tree, routes) + _activation_note(tree)


_ACTIVATION = re.compile(
    r'\b(?:clicking|selecting|activating|tapping)\s+[^.,;?!]{1,56}?\s+or\s+[^.,;?!]{1,56}?\s+'
    r'(?:opens|displays|navigates to|takes (?:the )?user to)\s+[^.,;?!]{0,60}\b(?:page|view|details?|dialog)\b', re.I)


_ROW_FIELDS = re.compile(r'\b(?:each|every) (?:row|card|item|record|result|entry) '
                         r'(?:displays|shows|includes|contains|lists|has) (.{1,200})$', re.I)
_FIELD_ACTION = re.compile(r'(?:clicking|tapping|activating) (?:the |its )?([a-z][a-z0-9_]{0,39}) '
                           r'or (?:the |its )?([a-z][a-z0-9_]{0,39}) (?=opens |displays |navigates |takes )', re.I)


def row_actions(tree):
    """Only compare fields explicitly listed together and activated in the same sentence."""
    actions, ambiguous = {}, set()
    for node in tree.nodes.values():
        for sentence in _navigation_sentences(node.text):
            match = _ACTIVATION.search(sentence)
            if not match or not (fields := _FIELD_ACTION.match(match[0])):
                continue
            listed = _ROW_FIELDS.search(sentence[:match.start()])
            if not listed or re.search(r'\b(?:either|or|instead|alternatively)\b', listed[1], re.I):
                continue
            labels = set(re.findall(r'\b[a-z][a-z0-9_]{0,39}\b', listed[1].lower()))
            pair = tuple(sorted(field.lower() for field in fields.groups()))
            if pair[0] == pair[1] or not labels.issuperset(pair) or pair in ambiguous:
                continue
            # Extra words can distinguish a summary from the full row. They only
            # rank candidate locations and never establish UI ownership.
            labels.difference_update((*pair, 'the', 'its', 'a', 'an', 'and'))
            declaration = (match[0], sorted(labels))
            if pair in actions:
                owner, *prior = actions[pair]
                if owner not in tree.lineage(node.id) or tuple(prior) != declaration:
                    ambiguous.add(pair)
                    del actions[pair]
                    continue
            # A conflict must not free a slot for a pair whose earlier owner was skipped.
            if len(actions) + len(ambiguous) < 8 or pair in actions:
                actions[pair] = (node.id, *declaration)
    return actions


def _activation_note(tree):
    """Point to an alternative activation clause without turning prose into locators."""
    for node in tree.nodes.values():
        for sentence in _navigation_sentences(node.text):
            if not _ACTIVATION.search(sentence):
                continue
            return (f'\nReview alternate activation in {node.id}. Where distinct fields each open the same view, '
                    'make both operable and verify the same record through each. Preserve individual accessible '
                    'names. Do not duplicate controls for alternate wording or mutually exclusive states.')
    return ''


def instructions(tree, *, author=False):
    targets = actions(tree)
    home_starts = sum(
        any(re.match(r'^(?:the |a )?(?:user|visitor) (?:starts|begins) (?:on|at) (?:the )?'
                     r'(?:application )?(?:home ?page|landing page)\b', value, re.I) for value in seeds.givens(step))
        for node in tree.nodes.values() for scenario in node.scenarios
        for step in (scenario.get('steps') or [])[:1])
    journey = (f'\n{home_starts} scenarios start at the home page. From / follow documented navigation or search '
               'as the specified visitor. Verify signed-in entry separately when required. For same-titled records, '
               'check any distinguishing field promised visible on arrival. A direct URL only verifies the destination.'
               if home_starts > 1 else '')
    if not author:
        journey += route_note(tree)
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
